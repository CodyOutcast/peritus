"""Append-only idea/configuration memory and bounded research-batch reservations."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import unicodedata
import uuid

from psycopg.types.json import Jsonb
from pydantic import BaseModel,ConfigDict,Field

from peritus.research.files import canonical
from peritus.research.policy import load_policy,split_plan

NAMESPACE=uuid.UUID('685e8f51-6774-4fd1-88fa-0bf99f2e9fb6')


def normalized(value):
    value=unicodedata.normalize('NFKC',value).casefold()
    return ' '.join(''.join(c if c.isalnum() else ' ' for c in value).split())


class IdeaSpec(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    title: str=Field(min_length=5,max_length=200)
    mechanism_key: str=Field(min_length=5,max_length=120)
    feature_family: str=Field(pattern=r'^[a-z][a-z0-9_]{1,63}$')
    universe: str=Field(pattern=r'^[a-z][a-z0-9_]{1,63}$')
    mechanism: str=Field(min_length=30,max_length=4000)
    falsifier: str=Field(min_length=30,max_length=4000)

    @property
    def digest(self):
        # Stable mechanism key, never display title or parameter configuration.
        return hashlib.sha256(canonical({'key':normalized(self.mechanism_key),
            'feature_family':self.feature_family,'universe':self.universe})).hexdigest()


def load_idea(config,path=None):
    return IdeaSpec.model_validate_json((path or config/'research/momentum_idea.json').read_text())


async def register_idea(conn,idea):
    identity=uuid.uuid5(NAMESPACE,idea.digest)
    await conn.execute('''INSERT INTO alpha_idea(id,dedup_hash,mechanism_key,title,feature_family,universe,mechanism,falsifier)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(dedup_hash) DO NOTHING''',
        (identity,idea.digest,normalized(idea.mechanism_key),idea.title,idea.feature_family,idea.universe,idea.mechanism,idea.falsifier))
    return identity


async def register_variant(conn,idea_id,config,config_hash,legacy=False):
    calculated=hashlib.sha256(json.dumps(config,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if calculated!=config_hash:raise ValueError('Variant configuration hash mismatch')
    identity=uuid.uuid5(idea_id,config_hash)
    await conn.execute('''INSERT INTO strategy_variant(id,idea_id,config_hash,config,legacy) VALUES(%s,%s,%s,%s,%s)
        ON CONFLICT(idea_id,config_hash) DO NOTHING''',(identity,idea_id,config_hash,Jsonb(config),legacy))
    return identity


async def create_batch(conn,idea_id,start,policy,now=None,*,calendar_version=None,development_windows=None,program_id=None):
    now=now or datetime.now(timezone.utc);plan=split_plan(start,policy)
    calendar_version=calendar_version or ('prospective_v2' if policy.version=='sol-sqn-v2' else 'fixed_v1')
    if program_id is not None and development_windows is None:
        assigned_program=await (await conn.execute('SELECT (research_effective_program(%s)).policy AS policy',(program_id,))).fetchone()
        development_windows=assigned_program['policy'].get('development_windows')
    if development_windows is not None:
        from peritus.research.calendar import windows,serialized
        assigned=windows(development_windows,336)
        if assigned[0]['begins_at']!=plan['starts_at']:raise ValueError('Development begins at its first actual selected day')
        development_windows=serialized(assigned)
        plan.update(development_end=assigned[-1]['ends_at'],validation_end=assigned[-1]['ends_at']+timedelta(days=7),
            holdout_end=assigned[-1]['ends_at']+timedelta(days=10))
        if program_id is not None and len(assigned)==1:development_windows=None
    await conn.execute('SELECT pg_advisory_xact_lock(71933508)')
    existing=await (await conn.execute('SELECT * FROM research_batch WHERE idea_id=%s AND starts_at=%s AND program_id IS NOT DISTINCT FROM %s',
        (idea_id,plan['starts_at'],program_id))).fetchone()
    if existing:
        if existing['policy_hash']!=policy.digest:raise ValueError('Existing batch policy is immutable')
        if existing['calendar_version']!=calendar_version:raise ValueError('Existing batch calendar is immutable')
        if development_windows is not None and existing.get('development_windows')!=development_windows:
            raise ValueError('Existing development selection is immutable')
        return existing
    if calendar_version=='fixed_v1' and plan['validation_end']<=now:raise ValueError('New holdout must begin in the future')
    prior=await (await conn.execute('SELECT * FROM research_batch WHERE idea_id=%s ORDER BY starts_at DESC LIMIT 1',(idea_id,))).fetchone()
    if program_id is None and prior and plan['starts_at']<prior['starts_at']+timedelta(days=policy.minimum_batch_step_days):
        raise ValueError('New batch cannot reset a search budget inside the weekly step')
    overlap=await (await conn.execute('''SELECT 1 FROM research_batch WHERE idea_id=%s
        AND validation_end<%s AND holdout_end>%s''',(idea_id,plan['holdout_end'],plan['validation_end']))).fetchone()
    if overlap and calendar_version=='fixed_v1':raise ValueError('Holdout overlaps an earlier consumed or reserved batch')
    identity=uuid.uuid5(idea_id,plan['starts_at'].isoformat()+policy.digest+(str(program_id) if program_id else ''))
    await conn.execute('''INSERT INTO research_batch(id,idea_id,starts_at,development_end,validation_end,holdout_end,policy_hash,policy,calendar_version,development_windows,program_id)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(identity,idea_id,plan['starts_at'],plan['development_end'],
        plan['validation_end'],plan['holdout_end'],policy.digest,Jsonb(policy.model_dump()),calendar_version,
        Jsonb(development_windows) if development_windows is not None else None,program_id))
    return await (await conn.execute('SELECT * FROM research_batch WHERE id=%s',(identity,))).fetchone()


async def prepare(conn,settings,spec,idea_file=None,now=None):
    now=now or datetime.now(timezone.utc);config=settings.config_file.parent
    idea=load_idea(config,idea_file);policy=load_policy(config)
    if idea_file is None and spec.name!='liquidity_age_residual_momentum_v1':
        raise ValueError('A different research program requires an explicit idea specification')
    if idea_file is None and spec.feature not in ('momentum','residual_momentum'):
        raise ValueError('A non-baseline primitive requires an explicit hypothesis specification')
    # Serialize canonical lookup and trial admission under the original fence.
    # A proposed label never creates a trusted calculation or a new allowance.
    await conn.execute('SELECT pg_advisory_xact_lock(71933508)')
    idea_id=uuid.uuid5(NAMESPACE,idea.digest)
    from peritus.research.program import active
    program=await active(conn)
    batch=await (await conn.execute('SELECT * FROM research_batch WHERE idea_id=%s AND program_id IS NOT DISTINCT FROM %s ORDER BY starts_at DESC LIMIT 1',
        (idea_id,program['id'] if program else None))).fetchone()
    native_v2=policy.version=='sol-sqn-v2' and getattr(spec,'cost_model',None) in ('native_sol_rank_budget_v2','independent_native_round_trips_v1')
    if batch is None:
        first=await (await conn.execute('SELECT min(due_at) AS first FROM snapshot_round')).fetchone()
        first=(first['first'] or now).astimezone(timezone.utc)
        # Start the nominal validation calendar at the first complete UTC day.
        start=(first+timedelta(days=bool(first.time()!=datetime.min.time()))).date()
        # Prefer the deliberate startup's audited development interval. Missing
        # history remains a planned/waiting batch; it cannot pass the freeze gate.
        if native_v2:
            ready=await (await conn.execute("SELECT details,updated_at,state FROM service_status WHERE name='collection_integrity'")).fetchone()
            if ready and ready['state']=='ready' and timedelta(0)<=now-ready['updated_at']<timedelta(minutes=5) and ready['details'].get('development_data_ready'):
                start=datetime.fromisoformat(ready['details']['development_begins_at']).date()
        if program:start=program['development_begins_at'].date()
        begins=datetime.combine(start,datetime.min.time(),tzinfo=timezone.utc)
    else:
        if batch['policy_hash']!=policy.digest:raise ValueError('Active batch policy differs; explicitly plan a fresh versioned batch')
        begins=batch['starts_at']
    original=await (await conn.execute('''SELECT v.id AS variant_id,v.idea_id,b.id AS batch_id,b.policy_hash
        FROM strategy_trial t JOIN strategy_variant v ON v.id=t.variant_id JOIN research_batch b ON b.id=t.batch_id
        WHERE b.starts_at=%s AND b.policy_hash=%s AND b.program_id IS NOT DISTINCT FROM %s AND NOT v.legacy
          AND research_calculation_hash_v1(v.config)=research_calculation_hash_v1(%s)
        ORDER BY t.reserved_at,b.id,v.id LIMIT 1''',(begins,policy.digest,program['id'] if program else None,Jsonb(spec.model_dump())))).fetchone()
    if original:
        await conn.execute('SELECT reserve_research_round_trial(%s,%s)',(original['batch_id'],original['variant_id']))
        return dict(original)
    # New admissible observations may produce another evidence record/round,
    # but unchanged reviewed math keeps its original permanent variant/lineage.
    known=await (await conn.execute('''SELECT v.id,v.idea_id,v.config FROM strategy_variant v
        JOIN strategy_trial t ON t.variant_id=v.id WHERE NOT v.legacy
          AND research_calculation_hash_v1(v.config)=research_calculation_hash_v1(%s)
        ORDER BY t.reserved_at,v.id LIMIT 1''',(Jsonb(spec.model_dump()),))).fetchone()
    if known:
        if known['idea_id']!=idea_id:batch=None
        idea_id=known['idea_id'];spec=type(spec).model_validate(known['config'])
        start=begins.date()
    else:
        await register_idea(conn,idea)
    if batch is None:
        scope=await (await conn.execute('SELECT development_windows FROM research_batch WHERE starts_at=%s ORDER BY created_at LIMIT 1',(begins,))).fetchone()
        selected=scope['development_windows'] if scope else None
        if native_v2 and not scope:
            ready=await (await conn.execute("SELECT details FROM service_status WHERE name='collection_integrity' AND state='ready' AND updated_at>now()-interval '5 minutes'")).fetchone()
            if ready and ready['details'].get('development_begins_at')==begins.isoformat():
                selected=(ready['details'].get('history_exception') or {}).get('evidence_windows')
        batch=await create_batch(conn,idea_id,start,policy,now,calendar_version='prospective_v2' if native_v2 else 'fixed_v1',
            development_windows=(program['policy'].get('development_windows') if program else selected),program_id=program['id'] if program else None)
    variant=known['id'] if known else await register_variant(conn,idea_id,spec.model_dump(),spec.digest)
    prior=await (await conn.execute('SELECT 1 FROM strategy_trial WHERE batch_id=%s AND variant_id=%s',(batch['id'],variant))).fetchone()
    if not prior:
        native_v2=policy.version=='sol-sqn-v2' and getattr(spec,'cost_model',None) in ('native_sol_rank_budget_v2','independent_native_round_trips_v1')
        if native_v2:
            frozen=await (await conn.execute('SELECT 1 FROM finalist_commitment WHERE batch_id=%s',(batch['id'],))).fetchone()
            if frozen and not batch.get('program_id'):raise ValueError('Finalist is frozen; no further batch configurations')
            if batch['calendar_version']=='prospective_v2':
                validation=await (await conn.execute('SELECT 1 FROM validation_commitment WHERE batch_id=%s',(batch['id'],))).fetchone()
                if validation and not batch.get('program_id'):
                    from peritus.research.calendar import batch_windows
                    await batch_windows(conn,batch['id'],'calibration')
        elif now>=batch['validation_end']:raise ValueError('Final calibration is closed; plan a fresh batch for new configurations')
        count=await (await conn.execute('SELECT count(*) AS n FROM strategy_trial WHERE batch_id=%s',(batch['id'],))).fetchone()
        if not batch.get('program_id') and count['n']>=min(spec.maximum_trials,policy.maximum_trials,batch['policy']['maximum_trials']):
            raise ValueError('Research configuration allowance exhausted')
    await conn.execute('INSERT INTO strategy_trial(batch_id,variant_id) VALUES(%s,%s) ON CONFLICT DO NOTHING',(batch['id'],variant))
    # New trials bind in the SQL trigger. An old immutable trial may be reused
    # prospectively without rewriting it; reserve its shared allowance before
    # any new compute/source/job can use it.
    await conn.execute('SELECT reserve_research_round_trial(%s,%s)',(batch['id'],variant))
    return {'idea_id':idea_id,'variant_id':variant,'batch_id':batch['id'],'policy_hash':policy.digest}


async def reserve_experiment(conn, program_id, registrations, *, edge_proof=None):
    """Count original trials together across families and follow-ups."""
    trials=list(registrations)
    root=trials[0]
    if edge_proof is not None:
        root=await (await conn.execute("""SELECT batch_id,variant_id FROM research_run
            WHERE id=%s AND state='completed' AND kind='factor_screen'
              AND config->>'cost_model'='independent_native_round_trips_v1'""",(edge_proof['run_id'],))).fetchone()
        if root is None:
            raise ValueError('Experiment requires its original counted edge screen')
        trials.append(root)
        # Older grounded jobs already reserved their books but have no experiment membership.
        historical=await (await conn.execute("""SELECT DISTINCT j.batch_id,j.variant_id,v.config FROM research_tool_call a
            JOIN research_tool_call p ON p.id::text=a.request->>'proposal_id'
            JOIN research_run screen ON screen.id::text=p.result#>>'{data,research_plan,original_edge_screen,run_id}'
            JOIN research_run_job j ON j.id::text=a.result#>>'{data,job_id}'
            JOIN research_batch b ON b.id=j.batch_id AND b.program_id=%s
            JOIN strategy_variant v ON v.id=j.variant_id
            WHERE a.action='admit_experiment' AND a.result#>>'{data,state}' IN ('queued','reused_job')
              AND a.result#>'{data,experiment_allowance}' IS NULL
              AND screen.variant_id=%s AND v.config->>'kind'='replay_study'""",(program_id,root['variant_id']))).fetchall()
        if historical:
            from peritus.engine.study import reference_specs
            from peritus.research.spec import StudySpec
            for trial in historical:
                trials.append(trial)
                for role,reference in reference_specs(StudySpec.model_validate(trial['config'])).items():
                    if role=='candidate':
                        continue
                    original=await (await conn.execute("""SELECT t.batch_id,t.variant_id FROM research_round_trial t
                        JOIN research_batch b ON b.id=t.batch_id
                        WHERE b.program_id=%s AND t.calculation_hash=research_calculation_hash_v1(%s)
                        ORDER BY t.batch_id,t.variant_id LIMIT 1""",(program_id,Jsonb(reference.model_dump())))).fetchone()
                    if original is None:
                        raise ValueError('Original study comparison is missing from the program trial ledger')
                    trials.append(original)
    row=await (await conn.execute('SELECT reserve_program_experiment_trials(%s,%s,%s::uuid[],%s::uuid[]) AS used',
        (program_id,root['variant_id'],[t['batch_id'] for t in trials],[t['variant_id'] for t in trials]))).fetchone()
    return {'root_variant_id':str(root['variant_id']),'counted_configurations':row['used']}


async def original_spec(conn,registration,spec):
    """Use the immutable original after canonical reuse, including its hash/name."""
    row=await (await conn.execute('SELECT config FROM strategy_variant WHERE id=%s',(registration['variant_id'],))).fetchone()
    return type(spec).model_validate(row['config'])


async def seed_history(conn,settings):
    """Attach original facts; never relabel a legacy report as a modern pass."""
    config=settings.config_file.parent;idea=load_idea(config);policy=load_policy(config)
    idea_id=await register_idea(conn,idea)
    rows=await (await conn.execute("SELECT * FROM research_run WHERE search_family='liquidity_age_residual_momentum_v1' AND variant_id IS NULL ORDER BY created_at")).fetchall()
    for row in rows:
        legacy=row['config'].get('direction')!='long_only' or row['config'].get('maximum_trials',20)>10
        variant=await register_variant(conn,idea_id,row['config'],row['config_hash'],legacy)
        await conn.execute('UPDATE research_run SET variant_id=%s WHERE id=%s',(variant,row['id']))
    return idea_id


async def library(conn,limit=100):
    # Development screens and simulated books cannot certify a strategy. No
    # agent label, gross return or past success grants current eligibility.
    return await (await conn.execute('''SELECT v.id,v.idea_id,v.config_hash,v.config,v.legacy,i.title,i.mechanism_key,
        i.feature_family,i.universe,r.id AS latest_run,r.kind,r.state,r.outcome,r.finished_at,r.summary,
        CASE WHEN r.variant_id=v.id THEN 'candidate' ELSE v.config->>'selection_role' END AS evidence_role,
        CASE WHEN v.legacy THEN 'legacy_research'
             WHEN r.id IS NULL THEN 'untested'
             WHEN r.state='technical_failure' THEN 'technical_failure'
             ELSE 'research_only' END AS eligibility
        FROM strategy_variant v JOIN alpha_idea i ON i.id=v.idea_id
        LEFT JOIN LATERAL(SELECT run.* FROM research_run run WHERE run.variant_id=v.id OR EXISTS(
            SELECT FROM research_run_reference ref WHERE ref.run_id=run.id AND ref.variant_id=v.id)
            ORDER BY run.created_at DESC LIMIT 1) r ON true
        ORDER BY i.created_at,v.created_at LIMIT %s''',(limit,))).fetchall()
