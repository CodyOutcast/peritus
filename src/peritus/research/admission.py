"""Serial trusted admission of grounded opportunities; no model/provider I/O."""
from datetime import datetime,timedelta,timezone
import hashlib
import uuid

import psycopg
from psycopg.types.json import Jsonb

from peritus.research import graph_spec,registry
from peritus.research.files import canonical
from peritus.research.discovery import digest,PENDING,MAX_PENDING,signal_definition,repeatability
from peritus.research.spec import StudySpec
from peritus.research.policy import load_policy

ACTION='admit_experiment'


class DevelopmentNotReady(ValueError):
    pass


class OriginalEvidenceUnavailable(ValueError):
    pass


async def readiness(conn,source,auditor):
    # Keep all three independent gates, but obtain one coherent statement
    # snapshot instead of three round trips while the disk is busy.
    row=await (await conn.execute('''SELECT research_graph_health() AS value,
        research_enable_blockers(%s,%s) AS blockers,
        research_round_guards_intact() AS guards''',(source,auditor))).fetchone()
    value=row['value']
    value['expected_auditor_hash']=auditor
    reasons=graph_spec.ready(value,source)
    stored=row['blockers']
    reasons=list(dict.fromkeys([*reasons,*stored]))
    if not row['guards']:
        reasons.append('research_discovery_guards_unavailable')
    return value,reasons


async def enforce(conn,settings,source,auditor):
    from peritus.research.run import check_resources
    _,reasons=await readiness(conn,source,auditor)
    if reasons:raise RuntimeError('Research source/data/control admission stopped')
    check_resources(settings)


async def unfinished(conn):
    from peritus.research.job_fence import RETRYABLE
    return await (await conn.execute('''SELECT id FROM research_run_job WHERE state IN ('queued','running')
        OR (state='technical_failure' AND attempt<2 AND error_code=ANY(%s)) ORDER BY created_at,id LIMIT 1''',
        (list(RETRYABLE),))).fetchone()


async def bind_plan(conn,run_id,plan_id,plan_hash):
    admitted=await (await conn.execute('''SELECT a.* FROM research_tool_call a JOIN research_run_job j
        ON j.id::text=a.result->'data'->>'job_id' WHERE a.action='admit_experiment'
          AND a.result->'data'->>'state' IN ('queued','reused_job') AND j.run_id=%s
        ORDER BY a.created_at,a.id LIMIT 1''',(run_id,))).fetchone()
    if admitted is None:return
    if digest(admitted['result'])!=admitted['result_hash']:raise ValueError('Original grounded admission changed')
    job_id=admitted['result']['data']['job_id']
    request={'action':'bind_experiment_plan','job_id':job_id}
    result={'action':'bind_experiment_plan','data':{'job_id':job_id,'run_id':str(run_id),
        'admission_id':str(admitted['id']),'admission_result_hash':admitted['result_hash'],
        'plan_id':str(plan_id),'plan_result_hash':plan_hash},'qualification_eligible':False,'trading_authorized':False}
    identity=uuid.uuid5(uuid.UUID(job_id),'bind_experiment_plan')
    old=await (await conn.execute('SELECT * FROM research_tool_call WHERE id=%s',(identity,))).fetchone()
    if old:
        if (old['request']!=request or old['request_hash']!=digest(request) or old['result']!=result
            or old['result_hash']!=digest(result)):raise ValueError('Original grounded plan binding changed')
        return
    await conn.execute('''INSERT INTO research_tool_call(id,action,request,request_hash,result,result_hash)
        VALUES(%s,%s,%s,%s,%s,%s)''',(identity,request['action'],Jsonb(request),digest(request),Jsonb(result),digest(result)))


async def pending(conn,source):
    return await (await conn.execute('''SELECT p.* FROM research_tool_call p WHERE p.action='propose_experiment'
        AND p.result->'data'->>'proposal_id'=p.id::text AND p.result->'data'->>'engineering_hash'=%s
        AND p.result->'data'->>'state'=ANY(%s) AND NOT EXISTS(SELECT FROM research_tool_call a
          WHERE a.action='admit_experiment' AND a.request->>'proposal_id'=p.id::text)
        ORDER BY p.created_at,p.id LIMIT %s''',(source,list(PENDING),MAX_PENDING))).fetchall()


async def progress(conn):
    # Count distinct new candidate opportunities, never their mandatory books,
    # retries or a request which merely recovered an existing job.
    return (await (await conn.execute('SELECT research_discovery_order() AS value')).fetchone())['value']


async def receipt(conn,proposal,value):
    request={'action':ACTION,'proposal_id':str(proposal['id'])}
    result={'action':ACTION,'data':value,'qualification_eligible':False,'trading_authorized':False}
    if len(canonical(result))>65536:raise ValueError('Experiment admission exceeds permanent receipt bound')
    await conn.execute('''INSERT INTO research_tool_call(id,action,request,request_hash,result,result_hash)
        VALUES(%s,%s,%s,%s,%s,%s)''',(uuid.uuid5(proposal['id'],ACTION),ACTION,Jsonb(request),digest(request),Jsonb(result),digest(result)))
    return value


async def review(conn,settings,proposal):
    """Revalidate original evidence; optional model diagnostics cannot skip this."""
    from peritus.research import learning,memory,similarity,tools
    from peritus.research.tool_contracts import TOOL_REQUEST
    if digest(proposal['result'])!=proposal['result_hash'] or digest(proposal['request'])!=proposal['request_hash']:
        raise ValueError('Original proposal receipt changed')
    value=proposal['result']['data'];request=TOOL_REQUEST.validate_json(canonical(proposal['request']),strict=True)
    note,body,_=await memory.card_receipt(conn,request.memory_call_id,request.hypothesis_card_id,proposal['graph_task_id'])
    if hashlib.sha256(note['text'].encode()).hexdigest()!=value['hypothesis_card_hash']:
        raise ValueError('Original hypothesis card changed')
    spec=tools.configuration(settings,request)
    if spec.model_dump()!=value['configuration'] or spec.digest!=value['config_hash']:
        raise ValueError('Original reviewed experiment configuration changed')
    if body['hypothesis']['horizon_minutes']!=spec.horizon_minutes or any(v is None for v in value['declared_input_bindings']):
        raise ValueError('Original prediction or causal capture inputs unavailable')
    follow_up=learning.follow_up(await learning.related(conn,spec),body,request,value['calculation_hash'])
    if follow_up['blockers']:raise ValueError('; '.join(follow_up['blockers']))
    proof=[]
    if value['purpose']=='improvement':
        if not body['hypothesis']['development_run_ids']:raise ValueError('Original improvement evidence missing')
        for identity in body['hypothesis']['development_run_ids']:
            try:
                scope=await similarity.published(conn,settings,uuid.UUID(identity))
                _,report,_=await tools.report(conn,settings,uuid.UUID(identity))
            except (ValueError,OSError):raise OriginalEvidenceUnavailable('Original development evidence requires recovery') from None
            if report['kind']=='factor_screen':raise ValueError('Gross screen cannot justify improvement')
            proof.append(repeatability(report,scope,load_policy(settings.config_file.parent)))
    # Measured novelty is possible only for an already observed candidate
    # signal. Never perform an uncounted preview of a newly proposed signal.
    known=await (await conn.execute('''SELECT r.id,r.config FROM research_run r
        WHERE r.state='completed' AND r.kind IN ('factor_screen','portfolio_replay','replay_study')
          AND research_reviewed_signal_lineage(r.config->>'feature')=%s
        ORDER BY r.finished_at DESC,r.id LIMIT 4''',(value['family_key'],))).fetchall()
    # First canonical identity, then measured novelty. An original candidate is
    # not hidden by many newer unrelated configurations in the bounded menu.
    from peritus.research.historical_acceptance import joined_thread
    current_source,_=await joined_thread(tools.frozen_source,settings)
    from peritus.research import screening
    health=(await (await conn.execute('SELECT research_graph_health() AS value')).fetchone())['value']
    edge_proof=await screening.evidence(conn,settings,request,spec,health,proposal['graph_task_id'],source_hash=current_source)
    if edge_proof is not None and edge_proof!=value['research_plan'].get('original_edge_screen'):
        raise ValueError('Original edge screen evidence or program changed')
    if edge_proof is not None and edge_proof['run_id'] not in body['hypothesis']['development_run_ids']:
        raise ValueError('Original edge screen must be cited in the grounded card')
    duplicate=await (await conn.execute('''SELECT r.id FROM research_run r WHERE r.state='completed'
        AND r.kind IN ('factor_screen','portfolio_replay','replay_study') AND r.source_hash=%s
        AND research_calculation_hash_v1(r.config)=%s ORDER BY r.finished_at DESC,r.id LIMIT 1''',
        (current_source,value['calculation_hash']))).fetchone()
    if duplicate:
        return spec,body,proof,[{'state':'original_calculation_evidence_available','run_id':str(duplicate['id']),
            'source_hash':current_source,'actual_input_identity_requires_serial_worker':True,'fresh_family_allowance':False}],current_source,follow_up,edge_proof
    definition=signal_definition(spec.model_dump())
    clauses=' AND '.join("r.config->'"+name+"' IS NOT DISTINCT FROM %s::jsonb" for name in definition)
    original=await (await conn.execute("""SELECT r.id FROM research_run r WHERE r.state='completed'
        AND r.kind IN ('factor_screen','portfolio_replay','replay_study') AND """+clauses+
        ' ORDER BY r.finished_at DESC,r.id LIMIT 1',tuple(Jsonb(definition[name]) for name in definition))).fetchone()
    pairs=[]
    if original:
        pairs=[(original['id'],row['id']) for row in known if row['id']!=original['id']][:4]
    if request.comparison_call_id is not None:
        saved=await (await conn.execute("SELECT result,result_hash FROM research_tool_call WHERE id=%s AND action='read_signal_similarity'",
            (request.comparison_call_id,))).fetchone()
        if saved is None or digest(saved['result'])!=saved['result_hash']:raise ValueError('Original signal comparison unavailable')
        identities=saved['result']['data'].get('originals',[])
        if len(identities)!=2:raise ValueError('Original signal comparison identities unavailable')
        pair=tuple(uuid.UUID(row['run_id']) for row in identities)
        if pair not in pairs:pairs.insert(0,pair)
    comparisons=[]
    for left,right in pairs[:5]:
        # Unavailable/protected signals do not prove originality. Do not fall
        # through to private evaluation or invent a measurement for a new signal.
        try:measured=await similarity.compare_published(conn,settings,left,right)
        except ValueError as exc:
            comparisons.append({'left_run_id':str(left),'right_run_id':str(right),'state':'unavailable_development',
                'reason_type':type(exc).__name__,'independence_established':False});continue
        comparisons.append(measured)
    if any(row.get('incremental_prediction_required') for row in comparisons) and len(request.incremental_prediction.strip())<30:
        raise ValueError('Measured redundant signal requires an explicit incremental prediction')
    return spec,body,proof,comparisons,current_source,follow_up,edge_proof


def development_window(health,latest,*,now=None):
    """One calendar decision for trusted context and actual serial admission."""
    from peritus.research.dataset import stamp
    data=health['data'];current=stamp(data['development_begins_at'])
    if data.get('program_id'):
        end=stamp(data['development_ends_at'])
        if end>(now or datetime.now(timezone.utc))-timedelta(minutes=2):
            raise DevelopmentNotReady('Program development observations are not settled')
        return {'begins_at':current,'ends_at':end,'advances_round':True,'program_id':data['program_id']}
    begins=current
    if latest and current<latest['starts_at']+timedelta(days=7):begins=latest['starts_at']
    if begins>current or begins+timedelta(days=14)>(now or datetime.now(timezone.utc))-timedelta(minutes=2):
        raise DevelopmentNotReady('Declared round awaits its actual observed development scope')
    ends=latest['development_end'] if latest and begins==latest['starts_at'] else begins+timedelta(days=14)
    exception=data.get('history_exception') or {}
    if begins==current and exception.get('version')=='audited_good_days_v3':
        ends=stamp(data['development_ends_at'])
        if ends>(now or datetime.now(timezone.utc))-timedelta(minutes=2):
            raise DevelopmentNotReady('Selected development days are not settled')
    if latest and begins>latest['starts_at']:
        dates=data.get('development_dates')
        if dates is None:
            # Historical pure calendar callers have a continuous scope.
            new_days=max(0,int((ends-max(begins,latest['development_end'])).total_seconds()/86400))
        else:new_days=sum(stamp(day+'T00:00:00+00:00')>=latest['development_end'] for day in dates)
        if new_days<7:raise DevelopmentNotReady('Next round needs seven genuinely new audited days')
    return {'begins_at':begins,'ends_at':ends,
        'advances_round':latest is None or begins>latest['starts_at']}


async def target_batch(conn,settings,health):
    """Continue the permanent round, or advance on actual weekly/new data."""
    latest=await (await conn.execute('SELECT starts_at,development_end FROM research_round ORDER BY starts_at DESC LIMIT 1')).fetchone()
    begins=development_window(health,latest)['begins_at']
    idea=await registry.register_idea(conn,registry.load_idea(settings.config_file.parent))
    exception=health['data'].get('history_exception') or {}
    selected=exception.get('evidence_windows') if begins.isoformat()==health['data']['development_begins_at'] and exception.get('version')=='audited_good_days_v3' else None
    batch=await registry.create_batch(conn,idea,begins.date(),load_policy(settings.config_file.parent),
        calendar_version='prospective_v2',development_windows=selected,program_id=health['data'].get('program_id'))
    newest=await (await conn.execute('SELECT id FROM research_batch WHERE idea_id=%s ORDER BY starts_at DESC LIMIT 1',(idea,))).fetchone()
    if not batch.get('program_id') and newest['id']!=batch['id']:raise ValueError('Original registry anchor cannot move backward to another allowance')
    return batch


async def one(guard,settings):
    """Called only with the existing serial worker fence, after original jobs."""
    from peritus.operations.integrity import auditor_hash
    from peritus.research import jobs,tools
    from peritus.research.run import check_resources
    from peritus.research.tool_contracts import SubmitRun
    check_resources(settings);await guard.check();conn=guard.connection
    source=graph_spec.identity(settings.config_file.parent.parent)
    health,reasons=await readiness(conn,source,auditor_hash(settings.config_file.parent.parent))
    if reasons:return {'state':'waiting','reason':'discovery_not_admitted','reasons':reasons,'trading_authorized':False}
    from peritus.research.program import ensure,policy
    program=await ensure(conn,settings,source,health['expected_auditor_hash'])
    if program is None and policy(settings.config_file.parent) and await (
            await conn.execute('SELECT 1 FROM research_program_end LIMIT 1')).fetchone():
        # A closed split cannot fall through to legacy round admission.
        return {'state':'waiting','reason':'awaiting_next_development_window','trading_authorized':False}
    if program and health['data'].get('program_id')!=str(program['id']):
        return {'state':'waiting','reason':'program_development_audit_pending','trading_authorized':False}
    # A queued future request/recoverable failure retains priority too.
    original=await unfinished(conn)
    if original:return {'state':'waiting','reason':'original_job_first','job_id':str(original['id']),'trading_authorized':False}
    async with conn.transaction():
        await conn.execute('SELECT pg_advisory_xact_lock(71933508)')
        await conn.execute('SELECT pg_advisory_xact_lock(71933509)')
        if not (await (await conn.execute('SELECT research_round_guards_intact() AS value')).fetchone())['value']:
            raise ValueError('Discovery admission requires original shared guards')
        queue=await pending(conn,source);order=await progress(conn)
        queue.sort(key=lambda p:p['result']['data']['purpose']!=order['preferred_purpose'])
        for proposal in queue:
            value=proposal['result']['data']
            base={'version':'grounded_experiment_admission_v1','proposal_id':str(proposal['id']),
                'proposal_result_hash':proposal['result_hash'],'engineering_hash':source,'policy_hash':value['policy_hash'],
                'auditor_hash':health['expected_auditor_hash'],
                'calculation_hash':value['calculation_hash'],'hypothesis_card_id':value['hypothesis_card_id'],
                'hypothesis_card_hash':value['hypothesis_card_hash'],'purpose':value['purpose'],
                'preferred_purpose':order['preferred_purpose'],'new_opportunity':False,
                'trading_authorized':False,'qualification_eligible':False}
            try:
                async with conn.transaction():
                    if value['policy_hash']!=load_policy(settings.config_file.parent).digest:raise ValueError('Original policy no longer current')
                    spec,body,proof,comparisons,current_source,follow_up,edge_proof=await review(conn,settings,proposal)
                    batch=await target_batch(conn,settings,health)
                    from peritus.research.calendar import development_batches
                    window={'begins_at':batch['starts_at'],'ends_at':batch['development_end']}
                    batches=await development_batches(conn,window,health,value['policy_hash'])
                    if batch['id'] not in batches:raise ValueError('Assigned development dates differ from reviewed sample')
                    # A source/name refresh is not a recovery of an exhausted
                    # unchanged failed calculation on the same observations.
                    failed=await (await conn.execute('''SELECT j.id FROM research_run_job j JOIN strategy_variant v ON v.id=j.variant_id
                        WHERE j.batch_id=ANY(%s) AND j.period='development'
                          AND research_calculation_hash_v1(v.config)=%s AND j.state='technical_failure'
                          AND (j.attempt>=2 OR j.error_code<>ALL(%s)) LIMIT 1''',
                        (batches,value['calculation_hash'],list(jobs.RETRYABLE)))).fetchone()
                    if failed:raise ValueError('Unchanged failed calculation requires original recovery or new admissible observations')
                    rejected=await (await conn.execute('''SELECT r.id FROM research_run r
                        WHERE r.batch_id=ANY(%s) AND r.state='completed'
                          AND r.kind IN ('portfolio_replay','replay_study') AND research_calculation_hash_v1(r.config)=%s
                          AND (r.summary->'replay'->'numeric_gate'->>'outcome' IN ('rejected','insufficient_evidence')
                            OR r.summary->'study'->'numeric_gate'->>'outcome' IN ('rejected','insufficient_evidence'))
                          AND r.source_hash<>%s LIMIT 1''',
                        (batches,value['calculation_hash'],current_source))).fetchone()
                    if rejected:raise ValueError('Unchanged failed development requires new admissible observations or evidence addressing its original failure')
                    idea_file=settings.config_file.parent/'research/momentum_idea.json'
                    registration=await registry.prepare(conn,settings,spec,idea_file)
                    spec=await registry.original_spec(conn,registration,spec)
                    registrations=[registration]
                    if isinstance(spec,StudySpec):
                        from peritus.engine.study import reference_specs
                        for role,reference in reference_specs(spec).items():
                            if role!='candidate':registrations.append(await registry.prepare(conn,settings,reference,idea_file))
                    if any(item['batch_id'] not in batches for item in registrations):
                        # Registering a genuinely new mechanism can create a sibling
                        # batch in this transaction. Verify its exact calendar too.
                        batches=await development_batches(conn,window,health,value['policy_hash'])
                        if any(item['batch_id'] not in batches for item in registrations):
                            raise ValueError('Calculation registration escaped assigned development days')
                    # The source-owned anchor owns lineage/registry identity;
                    # the original grounded card owns the distinct prediction.
                    submitted=await tools.execute(conn,settings,uuid.uuid4(),SubmitRun(action='submit_run',
                        variant_id=registration['variant_id'],batch_id=registration['batch_id']),engineering_hash=source,
                        experiment_trials=registrations,edge_proof=edge_proof)
                    binding=await (await conn.execute('SELECT * FROM research_round_trial WHERE batch_id=%s AND variant_id=%s',
                        (registration['batch_id'],registration['variant_id']))).fetchone()
                    result=base|{'state':'queued' if submitted['new_job_created'] else 'reused_job','job_id':str(submitted['job_id']),
                        'new_opportunity':submitted['new_job_created'],'variant_id':str(registration['variant_id']),'batch_id':str(registration['batch_id']),
                        'round_id':str(binding['round_id']),'family_key':binding['family_key'],
                        'configuration':spec.model_dump(),'config_hash':spec.digest,'source_hash':submitted['source_hash'],
                        'evidence_windows':tools.json_value(submitted['evidence_windows']),
                        'grounded_hypothesis':body,'original_improvement_evidence':proof,'signal_comparisons':comparisons,
                        'follow_up_review':follow_up,
                        'signal_review':'original_development_only' if comparisons else 'no_observed_candidate_signal_conservative_lineage',
                        'incremental_prediction':value['incremental_prediction'],'unresolved_question':value['unresolved_question'],
                        'fallback_other_purpose':value['purpose']!=order['preferred_purpose']}
                    if 'experiment_allowance' in submitted:
                        result['experiment_allowance']=submitted['experiment_allowance']
                    await receipt(conn,proposal,result)
                return result
            except (DevelopmentNotReady,OriginalEvidenceUnavailable) as exc:
                return {'state':'waiting','reason':'actual_development_scope_unsettled' if isinstance(exc,DevelopmentNotReady)
                    else 'original_development_evidence_unavailable','proposal_id':str(proposal['id']),'trading_authorized':False}
            except (ValueError,psycopg.errors.RaiseException) as exc:
                # Roll back reservations/jobs from this candidate together.
                # Keep a permanent reason and consider the other worthwhile side.
                current=(await (await conn.execute('SELECT research_graph_health() AS value')).fetchone())['value']
                current['expected_auditor_hash']=health['expected_auditor_hash']
                if graph_spec.ready(current,source):
                    return {'state':'waiting','reason':'discovery_admission_stopped','trading_authorized':False}
                await receipt(conn,proposal,base|{'state':'blocked','reason':str(exc)[:400]})
        return {'state':'waiting','reason':'no_worthwhile_admissible_opportunity','trading_authorized':False}
