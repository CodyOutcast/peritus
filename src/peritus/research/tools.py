"""Fixed trusted research calls behind typed model requests.

No SQL/path/shell or execution action is accepted from model data. Run submission
queues an immutable request; a separate serial coordinator will execute it.
"""
import asyncio
from datetime import datetime,timedelta,timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
import uuid

from psycopg.types.json import Jsonb

from peritus.research import registry,run,model_protocol
from peritus.research.files import canonical,checksum
from peritus.research.spec import DepthProtocol,ReplaySpec,StudySpec,ScreenSpec,EdgeScreenSpec,OpportunityPolicy
from peritus.research.tool_contracts import TOOL_REQUEST

NAMESPACE=uuid.UUID('6997d899-c689-451f-ac48-e5b1f244717d')
MAX_RESULT=48000


class ToolError(ValueError):
    pass


class ContextTooLarge(ToolError):
    def __init__(self,size):
        self.size=size
        super().__init__('Planner context exceeds tool result bound')


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def json_value(value):
    if isinstance(value,dict):return {key:json_value(child) for key,child in value.items()}
    if isinstance(value,(list,tuple)):return [json_value(child) for child in value]
    if isinstance(value,(uuid.UUID,datetime)):return value.isoformat() if isinstance(value,datetime) else str(value)
    return value


def book_view(value):
    fields=('account_currency','config_hash','initial_cash_account','ending_cash_account','ending_liquidation_nav_account',
        'modeled_net_pnl_account','maximum_drawdown_bps','maximum_drawdown_fraction','counts','trade_statistics',
        'costs_account','gross_turnover_reference_account','entry_drawdown_latched','token_allocation_bps','normalization',
        'maximum_held_and_reserved_slots','terminal_stranded_mints')
    return {key:value[key] for key in fields if key in value}


def configuration(settings,request):
    config=settings.config_file.parent/'research'
    model,file=(ReplaySpec,'momentum_replay.json') if request.analysis in ('portfolio_replay','edge_screen') else (StudySpec,'momentum_stability.json')
    if request.analysis=='replay_depth_match':model,file=StudySpec,'momentum_study.json'
    base=model.model_validate_json((config/file).read_text());changes=request.parameters.model_dump()
    if request.analysis=='replay_depth_match':
        changes.update(study_version='matched_depth_replay_v1',depth_protocol=DepthProtocol().model_dump())
    changes['warmup_minutes']=max(base.warmup_minutes,request.parameters.lookback_minutes+(5 if isinstance(base,StudySpec) or request.analysis=='edge_screen' else 0))
    if request.action=='propose_experiment':
        reviewed=json.loads((config/'feature_review.json').read_text())['primitives'][request.parameters.feature]
        changes.update(name='reviewed_'+request.parameters.feature+'_development_v1',
            mechanism='Reviewed causal primitive: '+reviewed+'. The linked original hypothesis card declares the proposed explanation and prediction.')
    values=base.model_dump()|changes
    if request.analysis=='edge_screen':
        values={k:v for k,v in values.items() if k in ScreenSpec.model_fields}
        values['minimum_complete_decisions']=100
        values.setdefault('opportunity_policy',OpportunityPolicy().model_dump())
        return EdgeScreenSpec.model_validate(values)
    return model.model_validate(values)


def frozen_source(settings):
    """Content-addressed private reviewed source, pinned before queue admission."""
    root=settings.data_dir/'research/requests';root.mkdir(parents=True,exist_ok=True,mode=0o700)
    if root.is_symlink() or not root.resolve().is_relative_to(settings.data_dir.resolve()):raise ToolError('Unsafe research source directory')
    with tempfile.TemporaryDirectory(prefix='.freeze-',dir=root) as scratch:
        source=Path(scratch)/'source.tar.gz';identity=run.source_bundle(settings.config_file.parent.parent,source)
        if source.stat().st_size>32*1024**2:raise ToolError('Frozen research source exceeds bound')
        target=root/identity
        target.mkdir(exist_ok=True,mode=0o700)
        if target.is_symlink():raise ToolError('Unsafe research source destination')
        path=target/'source.tar.gz'
        if path.exists():
            if path.is_symlink() or checksum(path)!=identity:raise ToolError('Frozen research source changed')
        else:
            os.chmod(source,0o400)
            with source.open('rb') as stream:os.fsync(stream.fileno())
            os.replace(source,path)
            for directory in (target,root):
                descriptor=os.open(directory,os.O_DIRECTORY)
                try:os.fsync(descriptor)
                finally:os.close(descriptor)
    return identity,str(path.relative_to(settings.data_dir))


async def published_run(conn,run_id):
    row=await (await conn.execute("SELECT * FROM research_run WHERE id=%s AND state='completed' AND kind IN ('factor_screen','portfolio_replay','replay_study')",(run_id,))).fetchone()
    if row is None:raise ToolError('Published development run unavailable')
    return row


async def report(conn,settings,run_id):
    row=await published_run(conn,run_id)
    artifact=await (await conn.execute("SELECT * FROM research_artifact WHERE run_id=%s AND name='report.json'",(run_id,))).fetchone()
    if artifact is None:raise ToolError('Published report unavailable')
    def read():
        original=settings.data_dir/artifact['relative_path'];path=original.resolve()
        base=settings.data_dir/'research/runs';root=base/str(run_id)
        if (base.is_symlink() or root.is_symlink() or original.is_symlink() or not path.is_relative_to(root.resolve())
            or not root.resolve().is_relative_to(settings.data_dir.resolve()) or not path.is_file() or artifact['byte_size']>16*1024**2):
            raise ToolError('Published report path or bound rejected')
        if path.stat().st_size!=artifact['byte_size'] or checksum(path)!=artifact['sha256']:
            raise ToolError('Published report checksum failed')
        def invalid(_):raise ToolError('Nonfinite published report')
        def unique(pairs):
            result={}
            for key,value in pairs:
                if key in result:raise ToolError('Duplicate published report field')
                result[key]=value
            return result
        value=json.loads(path.read_text(),parse_constant=invalid,object_pairs_hook=unique)
        if (any(value.get(field)!=row[field] for field in ('kind','config_hash','source_hash','dataset_hash'))
            or value.get('trading_authorized') is not False or value.get('execution_pnl') is not None
            or (row['kind']!='factor_screen' and value.get('qualification_eligible') is not False)):
            raise ToolError('Published report identity or scope rejected')
        return value
    return row,await asyncio.to_thread(read),artifact['sha256']


async def published_projection(conn,settings,request):
    """One original public-report curator for owned analysis and shared memory."""
    row,value,report_hash=await report(conn,settings,request.run_id);summary=value['summary'];data={}
    if row['kind']=='factor_screen':
        if request.section!='summary' or request.case!='baseline' or request.role!='candidate':raise ToolError('Section unavailable for gross factor diagnostic')
        data=summary
    else:
        if row['kind']=='portfolio_replay' and (request.case!='baseline' or request.role!='candidate'
            or request.section in ('comparisons','robustness')):raise ToolError('Requested reference or stress unavailable for a single book')
        metrics=summary if row['kind']=='portfolio_replay' else summary['cases'][request.case]['books'].get(request.role,{}).get('summary')
        if metrics is None:raise ToolError('Requested role unavailable')
        if request.section=='summary':
            diagnostic=summary if row['kind']=='portfolio_replay' else summary.get('full_cohort_factor_diagnostic',{}).get('summary',{})
            data=book_view(metrics)|{'numeric_gate':summary.get('numeric_gate') if request.role=='candidate' else None,
                'sample':{key:diagnostic.get(key) for key in ('decision_counts','complete_decisions','sample_funnel','depth_matching')},
                'insufficient_reasons':summary.get('insufficient_reasons',[])}
        elif request.section=='comparisons':data={'comparisons':summary.get('cases',{}).get(request.case,{}).get('comparisons'),
            'scope':'budget_matched_diagnostic_not_exact_exposure_acceptance'}
        elif request.section=='robustness':data={'cases':{name:{'candidate':book_view(case['books']['candidate']['summary']),
            'treatment_exercised':case['books']['candidate']['treatment_exercised']} for name,case in summary.get('cases',{}).items()},
            'insufficient_reasons':summary.get('insufficient_reasons',[]),'parameter_stability':summary.get('parameter_stability')}
        else:
            attribution=metrics.get('attribution',{});data={key:attribution.get(key) for key in (
                'creator_identity_basis','creator_identity_complete','unknown_creator_buys','net_contribution_account')}
            for group in ('by_mint','by_pool_coin_creator'):
                values=attribution.get(group,{})
                data[group]={key:values.get(key) for key in ('concentration','remove_top_positive_contributors')}
    return {'run_id':request.run_id,'kind':row['kind'],'outcome':row['outcome'],'section':request.section,
        'case':request.case,'role':request.role,
        'report_sha256':report_hash,'config_hash':row['config_hash'],'source_hash':row['source_hash'],
        'dataset_hash':row['dataset_hash'],'evidence':data,'scope':'published_development_only'}


async def execute(conn,settings,call_id,request,*,idea_scope=None,engineering_hash=None,graph_task_id=None,
                  experiment_trials=None,edge_proof=None):
    action=request.action
    if action=='prepare_deep_search':
        from peritus.research.search_contract import prepare
        return await prepare(conn,settings,call_id,request,graph_task_id)
    if action=='read_research_memory':
        from peritus.research.memory import retrieve
        draft_read=graph_task_id is not None and call_id==uuid.uuid5(graph_task_id,'draft/memory') and request.note_id is None
        return await retrieve(conn,request.query,request.limit,note_id=request.note_id,
            draft_baseline=idea_scope if draft_read else None,draft_task=graph_task_id if draft_read else None)|{'memory_call_id':str(call_id)}
    if action=='propose_hypothesis':
        from peritus.research.memory import propose
        return await propose(conn,settings,call_id,request,idea_scope,graph_task_id)
    if action=='read_memory_evidence':
        from peritus.research.memory import evidence
        return await evidence(conn,settings,request,graph_task_id)
    if action=='read_signal_similarity':
        from peritus.research.memory import signal_similarity
        return await signal_similarity(conn,settings,request,graph_task_id)
    if action=='read_hypothesis_card':
        from peritus.research.memory import read_card
        return await read_card(conn,request,graph_task_id)
    if action=='propose_experiment':
        from peritus.research.discovery import propose
        return await propose(conn,settings,call_id,request,graph_task_id)
    if action=='read_research_context':
        from peritus.research.context import research_context
        return await research_context(conn,settings)
    if action=='read_review_packet':
        from peritus.research.context import review_packet
        return await review_packet(conn,settings,request.run_id)
    if action=='retain_web_sources':
        row=await (await conn.execute("SELECT * FROM research_web_operation WHERE id=%s AND state='completed'",(request.operation_id,))).fetchone()
        if not row or digest(row['result'])!=row['result_hash'] or hashlib.sha256(bytes(row['response'])).hexdigest()!=row['response_hash']:
            raise ToolError('Original web evidence unavailable or corrupt')
        ids=[];value=row['result']
        for source in value['sources']:
            reference=await cache_reference(conn,source['url'],source['title'] if len(source['title'])>=3 else 'Untitled source',
                'Untrusted '+source['content_kind']+'; inspect original retrieval/source before relying on a claim.',
                source['content'].encode(),retrieved_at=datetime.fromisoformat(value['retrieved_at']))
            ids.append({'source_id':reference,'url':source['url'],'content_kind':source['content_kind'],
                'truncated':source['truncated'],'retrieved_at':value['retrieved_at'],'response_sha256':value['response_sha256']})
        return {'sources':ids,'scope':'untrusted_cached_sources','claim_accepted':False}
    if action=='search_catalog':
        rows=await (await conn.execute('''SELECT v.id AS variant_id,v.idea_id,v.config_hash,v.legacy,i.title,i.mechanism_key,
            v.config->>'kind' AS kind,(SELECT count(*) FROM strategy_trial t WHERE t.variant_id=v.id) AS counted_batches
            FROM strategy_variant v JOIN alpha_idea i ON i.id=v.idea_id
            WHERE (i.title ILIKE %s OR i.mechanism_key ILIKE %s) AND (%s::uuid IS NULL OR i.id=%s)
            ORDER BY v.created_at DESC,v.id LIMIT %s''',
            ('%'+request.query+'%','%'+request.query+'%',idea_scope,idea_scope,request.limit))).fetchall()
        return {'candidates':rows,'catalog_only':True}
    if action=='read_candidate':
        row=await (await conn.execute('''SELECT v.id AS variant_id,v.idea_id,v.config_hash,v.config,v.legacy,
            i.title,i.mechanism,i.falsifier FROM strategy_variant v JOIN alpha_idea i ON i.id=v.idea_id WHERE v.id=%s''',(request.variant_id,))).fetchone()
        if row is None:raise ToolError('Unknown candidate')
        trials=await (await conn.execute('''SELECT t.batch_id,b.policy_hash,b.starts_at,b.development_end,b.calendar_version,
            CASE WHEN b.calendar_version='fixed_v1' THEN b.validation_end ELSE validation.ends_at END AS validation_end,
            CASE WHEN b.calendar_version='fixed_v1' THEN b.development_end ELSE validation.begins_at END AS validation_begins_at,
            CASE WHEN b.calendar_version='fixed_v1' THEN b.holdout_end ELSE finalist.ends_at END AS holdout_end,
            validation.committed_at AS validation_frozen_at,b.policy->>'maximum_trials' AS maximum_trials,
            (SELECT count(*) FROM strategy_trial x WHERE x.batch_id=b.id) AS used_trials
            FROM strategy_trial t JOIN research_batch b ON b.id=t.batch_id
            LEFT JOIN validation_commitment validation ON validation.batch_id=b.id
            LEFT JOIN finalist_commitment finalist ON finalist.batch_id=b.id
            WHERE t.variant_id=%s ORDER BY b.starts_at DESC LIMIT 10''',(request.variant_id,))).fetchall()
        return dict(row)|{'trials':trials,'eligibility':'legacy_research' if row['legacy'] else 'research_only'}
    if action=='register_candidate':
        from peritus.research.program import active
        if await active(conn):raise ToolError('Program trials require grounded serial admission')
        spec=configuration(settings,request)
        result=await registry.prepare(conn,settings,spec)
        spec=await registry.original_spec(conn,result,spec)
        # All mandatory study references/neighbors reserve atomically too.
        if isinstance(spec,StudySpec):
            from peritus.engine.study import reference_specs
            for role,reference in reference_specs(spec).items():
                if role!='candidate':await registry.prepare(conn,settings,reference)
        return result|{'config_hash':spec.digest,'configuration':spec.model_dump(),'eligibility':'research_only'}
    if action=='submit_run':
        row=await (await conn.execute('''SELECT v.config,v.config_hash,b.starts_at,b.development_end,b.validation_end,b.calendar_version,b.program_id
            FROM strategy_variant v JOIN strategy_trial t ON t.variant_id=v.id JOIN research_batch b ON b.id=t.batch_id
            WHERE v.id=%s AND b.id=%s AND NOT v.legacy''',(request.variant_id,request.batch_id))).fetchone()
        if row is None:raise ToolError('Run requires a counted candidate in its original batch')
        if row['config'].get('kind') not in ('portfolio_replay','replay_study','factor_screen'):raise ToolError('Run requires a registered reviewed configuration')
        spec={'replay_study':StudySpec,'portfolio_replay':ReplaySpec,'factor_screen':EdgeScreenSpec}[row['config']['kind']].model_validate(row['config'])
        if isinstance(spec,EdgeScreenSpec):
            if request.period!='development':raise ToolError('Edge diagnostics are development-only')
        elif spec.cost_model!='native_sol_rank_budget_v2':raise ToolError('Run requires current SOL accounting')
        if isinstance(spec,StudySpec) and spec.selection_role!='candidate':raise ToolError('Reference configurations cannot become free independent candidate runs')
        experiment=None
        if row['program_id']:
            if not experiment_trials or request.period!='development':
                raise ToolError('Program jobs require grounded serial admission on the assigned development dates')
            if not isinstance(spec,EdgeScreenSpec) and spec.feature!='depth_deficit_avoidance' and not edge_proof:
                raise ToolError('Program study requires an original positive matching edge screen')
            experiment=await registry.reserve_experiment(conn,row['program_id'],experiment_trials,edge_proof=edge_proof)
        from peritus.research.historical_acceptance import joined_thread
        source_hash,source_path=await joined_thread(frozen_source,settings)
        identity=uuid.uuid5(NAMESPACE,canonical([str(request.variant_id),str(request.batch_id),request.period,source_hash]).decode())
        from peritus.research.calendar import batch_windows
        assigned=await batch_windows(conn,request.batch_id,request.period)
        end=assigned[-1]['ends_at'];ready=end+timedelta(minutes=2)
        created=await (await conn.execute('''INSERT INTO research_run_job(id,variant_id,batch_id,period,config_hash,source_hash,source_path,
            begins_at,ends_at,ready_at,engineering_hash) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id''',
            (identity,request.variant_id,request.batch_id,request.period,row['config_hash'],source_hash,source_path,row['starts_at'],end,ready,engineering_hash))).fetchone()
        from peritus.operations.job_archive import register
        await register(conn,settings,identity,'source',('source.tar.gz',))
        job=await (await conn.execute('''SELECT id AS job_id,state,ready_at,begins_at,ends_at,source_hash,config_hash,run_id,
            attempt FROM research_run_job WHERE id=%s''',(identity,))).fetchone()
        result=dict(job)|{'new_job_created':created is not None,'compute_started_by_tool':False,
            'evidence_windows':assigned,'observed_days':14 if request.period=='development' else 21}
        if experiment is not None:
            result['experiment_allowance']=experiment
        return result
    if action=='read_job':
        row=await (await conn.execute('''SELECT id AS job_id,variant_id,batch_id,period,config_hash,source_hash,begins_at,ends_at,
            ready_at,state,attempt,run_id,error_code,finished_at FROM research_run_job WHERE id=%s''',(request.job_id,))).fetchone()
        if row is None:raise ToolError('Unknown research job')
        sealed=await (await conn.execute('SELECT 1 FROM research_job_result WHERE job_id=%s',(request.job_id,))).fetchone()
        archive=await (await conn.execute('''SELECT count(*) AS registered_files,
            count(*) FILTER(WHERE verified_remote_at IS NOT NULL) AS verified_remote_files
            FROM research_job_archive WHERE job_id=%s''',(request.job_id,))).fetchone()
        from peritus.research.calendar import batch_windows
        assigned=await batch_windows(conn,row['batch_id'],row['period'])
        return dict(row)|{'phase':'publication_pending' if sealed and row['state']=='running' else row['state'],'archive':dict(archive),
            'evidence_windows':assigned,'observed_days':14 if row['period']=='development' else 21}
    if action=='read_run':return await published_projection(conn,settings,request)
    if action=='record_note':
        identity=uuid.uuid5(call_id,'note')
        await conn.execute('INSERT INTO research_note(id,tool_call_id,idea_id,variant_id,run_id,kind,text) VALUES(%s,%s,%s,%s,%s,%s,%s)',
            (identity,call_id,request.idea_id,request.variant_id,request.run_id,request.kind,request.text))
        return {'note_id':identity,'scope':'untrusted_research_note'}
    if action=='read_notes':
        rows=await (await conn.execute('''SELECT id AS note_id,idea_id,variant_id,run_id,kind,text,created_at FROM research_note
            WHERE idea_id=%s AND text ILIKE %s AND (%s::uuid IS NULL OR variant_id=%s)
              AND (%s::text IS NULL OR kind=%s)
              AND (%s::uuid IS NULL OR id=%s)
            ORDER BY created_at DESC,id LIMIT %s''',(request.idea_id,'%'+request.query+'%',request.variant_id,request.variant_id,
                request.kind,request.kind,request.note_id,request.note_id,request.limit))).fetchall()
        return {'notes':rows,'scope':'untrusted_research_notes'}
    if action=='propose_advancement':
        row,value,report_hash=await report(conn,settings,request.run_id)
        if row['kind']=='factor_screen' and request.stage!='retire':raise ToolError('A gross screen cannot propose financial advancement')
        identity=uuid.uuid5(call_id,'advancement')
        await conn.execute('INSERT INTO research_advancement_proposal(id,tool_call_id,run_id,stage,rationale,report_sha256) VALUES(%s,%s,%s,%s,%s,%s)',
            (identity,call_id,request.run_id,request.stage,request.rationale,report_hash))
        return {'proposal_id':identity,'scope':'proposal_only','stage':request.stage,'gate_verdict_written':False,'report_sha256':report_hash}
    if action=='read_source':
        row=await (await conn.execute('SELECT id,url,title,claim,excerpt,sha256,retrieved_at,content FROM research_source_reference WHERE id=%s',
            (request.source_id,))).fetchone()
        if row is None:raise ToolError('Registered source unavailable')
        if hashlib.sha256(bytes(row['content'])).hexdigest()!=row['sha256']:raise ToolError('Source cache checksum failed')
        text=await asyncio.to_thread(model_protocol.release_text,bytes(row['content']))
        excerpt=text[request.offset:request.offset+request.limit]
        return {key:value for key,value in row.items() if key not in ('content','excerpt')}|{
            'excerpt':excerpt,'offset':request.offset,'characters_returned':len(excerpt),'has_more':request.offset+len(excerpt)<len(text),
            'scope':'untrusted_source_text','claim_accepted':False}
    raise ToolError('Unsupported fixed research action')


async def call(pool,settings,call_id,payload,*,cycle_id=None):
    """Caller is a trusted fixed coordinator; model identities cannot call SQL."""
    if not isinstance(call_id,uuid.UUID):raise ToolError('Tool call identity must be a UUID')
    raw=canonical(payload)
    if len(raw)>16384:raise ToolError('Research tool request exceeds bound')
    request=TOOL_REQUEST.validate_json(raw,strict=True);request_value=request.model_dump(mode='json');request_hash=digest(request_value)
    async with pool.connection() as conn:
        idea_scope=None;engineering_hash=None
        if cycle_id is not None:
            admitted=await (await conn.execute('SELECT research_graph_admitted(%s) AS admitted',(str(cycle_id),))).fetchone()
            if not admitted or not admitted['admitted']:raise ToolError('Research graph admission or owner lost')
            task=await (await conn.execute('SELECT idea_id,source_hash FROM research_graph_task WHERE id=%s',(str(cycle_id),))).fetchone()
            idea_scope=task['idea_id'];engineering_hash=task['source_hash'];await scope_request(conn,request,idea_scope)
        lock=int.from_bytes(call_id.bytes[:4],signed=True)
        await conn.execute('SELECT pg_advisory_xact_lock(71933533,%s)',(lock,))
        previous=await (await conn.execute('SELECT * FROM research_tool_call WHERE id=%s',(call_id,))).fetchone()
        if previous:
            if previous['graph_task_id']!=(str(cycle_id) if cycle_id else None):raise ToolError('Tool call belongs to another task')
            if previous['request_hash']!=request_hash or previous['request']!=request_value:raise ToolError('Tool call request is immutable')
            if digest(previous['result'])!=previous['result_hash']:raise ToolError('Tool result checksum failed')
            return previous['result']
        if cycle_id is not None and request.action in ('register_candidate','submit_run'):
            raise ToolError('Model experiments require grounded proposal and trusted serial admission')
        data=await execute(conn,settings,call_id,request,idea_scope=idea_scope,engineering_hash=engineering_hash,graph_task_id=cycle_id)
        result={'action':request.action,'data':json_value(data),'as_of':datetime.now(timezone.utc).isoformat(),
            'trading_authorized':False,'qualification_eligible':False}
        size=len(canonical(result))
        if size>MAX_RESULT:
            if request.action=='read_research_context':raise ContextTooLarge(size)
            raise ToolError('Tool result exceeds compact-context bound; request a narrower section')
        await conn.execute('INSERT INTO research_tool_call(id,action,request,request_hash,result,result_hash,graph_task_id) VALUES(%s,%s,%s,%s,%s,%s,%s)',
            (call_id,request.action,Jsonb(request_value),request_hash,Jsonb(result),digest(result),str(cycle_id) if cycle_id else None))
        return result


async def scope_request(conn,request,idea_id):
    """Model-selected IDs can read/write only this task's idea and published evidence."""
    if request.action in ('record_note','read_notes') and request.idea_id!=idea_id:raise ToolError('Note outside task scope')
    if request.action in ('read_candidate','submit_run'):
        row=await (await conn.execute('SELECT idea_id FROM strategy_variant WHERE id=%s',(request.variant_id,))).fetchone()
    elif request.action in ('read_run','read_review_packet','propose_advancement'):
        row=await (await conn.execute('SELECT v.idea_id FROM research_run r JOIN strategy_variant v ON v.id=r.variant_id WHERE r.id=%s',(request.run_id,))).fetchone()
    elif request.action=='read_job':
        row=await (await conn.execute('SELECT v.idea_id FROM research_run_job j JOIN strategy_variant v ON v.id=j.variant_id WHERE j.id=%s',(request.job_id,))).fetchone()
    elif request.action=='retain_web_sources':
        row=await (await conn.execute('SELECT t.idea_id FROM research_web_operation w JOIN research_graph_task t ON t.id=w.graph_task_id WHERE w.id=%s',(request.operation_id,))).fetchone()
    else:return
    if not row or row['idea_id']!=idea_id:raise ToolError('Evidence outside task scope')


async def cache_reference(conn,url,title,claim,content,*,retrieved_at=None):
    """Trusted ingestion only; not an exposed model action and performs no I/O."""
    parsed=urlsplit(url)
    if (parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
        or parsed.port not in (None,443) or len(url)>2048):raise ToolError('Source URL must be an HTTPS reference without credentials/query')
    if not isinstance(content,bytes) or len(content)>2*1024**2:raise ToolError('Source content exceeds bound')
    text=model_protocol.release_text(content);excerpt=text.encode()[:16384].decode('utf-8',errors='ignore')
    identity=uuid.uuid5(NAMESPACE,url+hashlib.sha256(content).hexdigest())
    await conn.execute('''INSERT INTO research_source_reference(id,url,title,claim,excerpt,sha256,content,retrieved_at)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(url,sha256) DO NOTHING''',
        (identity,url,title,claim,excerpt,hashlib.sha256(content).hexdigest(),content,retrieved_at or datetime.now(timezone.utc)))
    return identity
