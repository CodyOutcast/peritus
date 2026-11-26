"""A pre-freeze, once-only winner from the complete counted study population.

This is trusted evaluation, not model-provided metrics. It cannot qualify a
strategy or replace prospective validation, quote-shadow or funded admission.
"""
import hashlib

from psycopg.types.json import Jsonb

from peritus.research.calendar import batch_windows,serialized
from peritus.research.files import canonical
from peritus.research.gates import assess,choose_configuration,development_coverage
from peritus.research.policy import ResearchPolicy
from peritus.research.spec import StudySpec


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def candidate(report,spec,policy,*,coverage_complete):
    if not isinstance(spec,StudySpec) or spec.study_version!='matched_replay_stability_v2':return None
    books=report['summary']['cases']['baseline']['books']
    roles=('candidate','shorter_lookback','longer_lookback')
    if not all(role in books for role in roles):return None
    if report['summary'].get('parameter_stability',{}).get('cases',{}).get('baseline',{}).get('formation_cohorts_equal') is not True:
        return None
    from peritus.engine.study import reference_specs
    expected=reference_specs(spec)
    if any(books[role]['config_hash']!=expected[role].digest for role in roles):
        raise ValueError('Plateau configuration differs from its registered study')
    center=books['candidate'];metrics=center['summary']
    return {'config_hash':center['config_hash'],'sqn':metrics['trade_statistics']['sqn'],
        'neighbor_sqns':[books[role]['summary']['trade_statistics']['sqn'] for role in roles[1:]],
        'gate':assess(metrics,'development',policy,coverage_complete=coverage_complete and
            not metrics.get('counts',{}).get('unresolved_evidence_boundary',0),config_hash=center['config_hash'])}


def decide(trials,records,policy,*,maximum_trials=None):
    """All originals are retained; no latest/best-repeat result cherry-picking."""
    if not 1<=len(trials)<=(maximum_trials or policy.maximum_trials) or len({t['variant_id'] for t in trials})!=len(trials):
        raise ValueError('Complete original counted population required')
    centers={t['variant_id']:t for t in trials if t['kind']=='replay_study' and t['role']=='candidate'
        and t['study_version']=='matched_replay_stability_v2'}
    pending=[];incomparable=[];eligible=[];considered=[]
    for identity,trial in sorted(centers.items()):
        originals=[r for r in records if r['variant_id']==identity]
        if not originals or any(r['state']=='pending' for r in originals):
            pending.append(identity);continue
        completed=[r for r in originals if r['state']=='completed']
        if len(completed)>1:
            # Distinct immutable reruns cannot be searched for a favorable score.
            incomparable.append('multiple_original_results_for_'+identity)
        for record in originals:
            item={key:record.get(key) for key in ('variant_id','run_id','job_id','state','error_code','outcome','report_hash','source_hash','dataset_hash','comparison_hash','candidate')}
            considered.append(item)
        if len(completed)!=1:continue
        record=completed[0];selection=record['candidate']
        if (record['outcome']!='exploratory_only' or selection is None):continue
        if selection['config_hash']!=trial['config_hash']:raise ValueError('Candidate differs from counted trial identity')
        if choose_configuration([selection],policy) is not None:eligible.append(record)
    if pending:return {'state':'waiting','reason':'counted_studies_unfinished','pending_variants':pending,'activation':False,'trading_authorized':False}
    # Even a numerically failed completed study belongs to the same comparison
    # population. A different source/dataset/budget cannot silently disappear.
    comparisons={r['comparison_hash'] for r in records if r['state']=='completed'}
    if len(comparisons)>1:incomparable.append('studies_have_different_original_evidence_or_budgets')
    winner=choose_configuration([r['candidate'] for r in eligible],policy,maximum_trials=maximum_trials) if not incomparable else None
    selected=next((r for r in eligible if r['candidate']['config_hash']==winner),None)
    return {'version':'counted_batch_selection_v1','state':'recorded',
        'outcome':'incomparable_evidence' if incomparable else 'selected' if winner else 'no_robust_candidate',
        'winner_variant_id':selected['variant_id'] if selected else None,'winner_run_id':selected['run_id'] if selected else None,
        'winner_config_hash':winner,'policy_hash':policy.digest,'trials':trials,'considered':considered,
        'reasons':sorted(set(incomparable)) if incomparable else ([] if winner else ['no_complete_passing_robust_plateau']),
        'qualification_eligible':False,'activation':False,'trading_authorized':False}


async def collect(conn,settings,batch_id,period):
    from peritus.research.qualification import original_run,comparison_risk_manifest
    batch=await (await conn.execute('SELECT * FROM research_batch WHERE id=%s',(batch_id,))).fetchone()
    if not batch or batch['calendar_version']!='prospective_v2':raise ValueError('Batch selection requires actual prospective dates')
    policy=ResearchPolicy.model_validate(batch['policy']);expected=serialized(await batch_windows(conn,batch_id,period))
    trials=await (await conn.execute('''SELECT v.id::text AS variant_id,v.config_hash,v.config->>'kind' AS kind,
      coalesce(v.config->>'selection_role','candidate') AS role,v.config->>'study_version' AS study_version
      FROM strategy_trial t JOIN strategy_variant v ON v.id=t.variant_id WHERE t.batch_id=%s ORDER BY v.id''',(batch_id,))).fetchall()
    records=[]
    for trial in trials:
        if trial['kind']!='replay_study' or trial['role']!='candidate' or trial['study_version']!='matched_replay_stability_v2':continue
        unassigned=await (await conn.execute('''SELECT id,state,attempt,error_code FROM research_run_job
          WHERE batch_id=%s AND variant_id=%s AND period=%s AND run_id IS NULL ORDER BY created_at,id''',
          (batch_id,trial['variant_id'],period))).fetchall()
        for job in unassigned:
            state='pending'
            if job['state']=='cancelled':state='cancelled'
            elif job['state']=='technical_failure' and (job['attempt']>=2 or job['error_code'] not in ('Interrupted','WorkerFailure','ResourcePreempted')):
                state='technical_failure'
            records.append({'variant_id':trial['variant_id'],'run_id':None,'job_id':str(job['id']),'state':state,'error_code':job['error_code']})
        runs=await (await conn.execute('''SELECT r.id,r.state,r.summary,j.period,j.state AS job_state,j.attempt,j.error_code
          FROM research_run r LEFT JOIN research_run_job j ON j.run_id=r.id WHERE r.batch_id=%s AND r.variant_id=%s
          AND r.kind='replay_study' ORDER BY r.created_at,r.id''',(batch_id,trial['variant_id']))).fetchall()
        for run in runs:
            if run['period'] is not None and run['period']!=period:continue
            if run['summary'].get('data',{}).get('evidence_windows')!=expected:
                if run['state']=='completed':continue
                if run['period'] is None:continue
            record={'variant_id':trial['variant_id'],'run_id':str(run['id']),'state':'pending'}
            if run['state']=='technical_failure' and (run['attempt'] is None or run['attempt']>=2 or run['error_code'] not in ('Interrupted','WorkerFailure','ResourcePreempted')):
                record['state']='technical_failure'
            elif run['state']=='completed':
                row,report,manifest,spec,report_hash=await original_run(conn,settings,run['id'],trial['config_hash'])
                if manifest['acceptance'].get('evidence_windows')!=expected:raise ValueError('Study includes intervening or unassigned evidence')
                budget=comparison_risk_manifest(spec)
                comparison={'source_hash':row['source_hash'],'dataset_hash':row['dataset_hash'],'policy_hash':policy.digest,
                    'evidence_windows':expected,'risk_cost_budget':budget}
                record.update(state='completed',report_hash=report_hash,source_hash=row['source_hash'],dataset_hash=row['dataset_hash'],
                    outcome=report['outcome'],comparison_hash=digest(comparison),candidate=candidate(report,spec,policy,
                        coverage_complete=development_coverage(manifest['acceptance'],policy)))
            records.append(record)
    return batch,policy,trials,records


async def freeze(conn,settings,batch_id,period):
    if period not in ('development','calibration'):raise ValueError('Unknown batch selection period')
    # Same order as counted registration and disclosure/freeze operations.
    await conn.execute('SELECT pg_advisory_xact_lock(71933508)')
    await conn.execute('SELECT pg_advisory_xact_lock(71933509)')
    old=await (await conn.execute('SELECT * FROM research_batch_selection WHERE batch_id=%s AND period=%s',(batch_id,period))).fetchone()
    if old:return verify(old)
    batch,policy,trials,records=await collect(conn,settings,batch_id,period)
    decision=decide(trials,records,policy,maximum_trials=1000 if batch.get('program_id') else None)
    if decision['state']=='waiting':return decision
    value={**decision,'batch_id':str(batch_id),'period':period,'evidence_windows':serialized(await batch_windows(conn,batch_id,period))}
    row=await (await conn.execute('''INSERT INTO research_batch_selection(batch_id,period,policy_hash,trials,decision,decision_hash,
      winner_variant_id,winner_run_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (batch_id,period,policy.digest,Jsonb(trials),Jsonb(value),digest(value),value['winner_variant_id'],value['winner_run_id']))).fetchone()
    return verify(row)


def verify(row):
    value=row['decision']
    if (digest(value)!=row['decision_hash'] or value['batch_id']!=str(row['batch_id']) or value['period']!=row['period']
        or value['trials']!=row['trials'] or value['policy_hash']!=row['policy_hash']
        or value['winner_variant_id']!=(str(row['winner_variant_id']) if row['winner_variant_id'] else None)
        or value['winner_run_id']!=(str(row['winner_run_id']) if row['winner_run_id'] else None)
        or value['qualification_eligible'] is not False or value['activation'] is not False or value['trading_authorized'] is not False):
        raise ValueError('Original counted batch selection identity changed')
    return value|{'decision_hash':row['decision_hash'],'recorded_at':row['created_at'].isoformat()}


async def selected_before_commitment(conn,commitment,period):
    row=await (await conn.execute('SELECT * FROM research_batch_selection WHERE batch_id=%s AND period=%s',(commitment['batch_id'],period))).fetchone()
    if row is None:return None
    value=verify(row)
    if row['created_at']>commitment['committed_at']:return None
    return {'decision_hash':row['decision_hash'],'period':period,'winner_variant_id':value['winner_variant_id'],
        'winner_run_id':value['winner_run_id'],'selected':value['outcome']=='selected'
            and value['winner_variant_id']==str(commitment['variant_id']) and value['winner_run_id']==str(commitment['source_run_id'])}
