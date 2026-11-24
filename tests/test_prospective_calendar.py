"""Labeled calendar mechanics. Synthetic passing metrics are not alpha evidence."""
from datetime import datetime,timedelta,timezone
import json
import subprocess
from pathlib import Path
import uuid

import psycopg
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.research import registry,tools,jobs
from peritus.research.calendar import batch_windows,serialized,future_window
from peritus.research.dataset import catalog,freeze
from peritus.research.evaluation_spec import EvaluationSpec
from peritus.research.evaluate import load_commitment
from peritus.research.finalists import commit,disclose
from peritus.research.gates import assess
from peritus.research.policy import load_policy
from peritus.research.spec import ReplaySpec
from test_finalists import evidence
from test_private_evaluation import add_native,local_settings
from test_sol_policy import evidence as numeric_metrics


def native_spec():return ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())


def data_evidence(assigned):
    hours=sum((w['ends_at']-w['begins_at']).total_seconds()/3600 for w in assigned)
    return {'fixture_only':True,'integrity':'passed','evidence_windows':serialized(assigned),
        'native_sol_seven_day_gate':True,'capture_seven_day_gate':True,'observed_hours':hours,
        'rounds':int(hours*60),'expected_rounds':int(hours*60),'missing_rounds':0,'unverified_remote_artifacts':0,'unresolved_gap_count':0}


async def source_facts(conn,settings,start,assigned=None,real_source=False):
    policy=load_policy();idea=await registry.register_idea(conn,registry.load_idea(Path('config')))
    batch=await registry.create_batch(conn,idea,start,policy)
    assigned=assigned or await batch_windows(conn,batch['id'],'development')
    return await evidence(conn,settings,native_spec(),summary={'replay':numeric_metrics(),'data':data_evidence(assigned)},real_source=real_source)


@pytest.mark.asyncio
@pytest.mark.parametrize('days_ago',[14,45])
async def test_first_or_delayed_start_freezes_seven_actual_future_days_without_backdating(settings,days_ago):
    now=datetime.now(timezone.utc);start=(now-timedelta(days=days_ago)).date()
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            facts=await source_facts(conn,settings,start)
            assert facts['batch']['calendar_version']=='prospective_v2'
            result=await commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],facts['run_id'],stage='validation')
        async with pool.connection() as conn:
            row,spec=await load_commitment(conn,uuid.UUID(result['id']),'validation')
            assert row['begins_at']==future_window(now,7)['begins_at']
            assert row['committed_at']<row['begins_at'] and row['begins_at']>facts['batch']['development_end']
            assert spec.version=='chronological_execution_v2' and spec.begins_at==row['begins_at']
            assert spec.ends_at==row['ends_at']==row['begins_at']+timedelta(days=7)
            assert spec.validation_frozen_at==row['committed_at']
            repeated=await commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],facts['run_id'],stage='validation')
            assert repeated==result|{'deduplicated':True}
        with pytest.raises(psycopg.errors.RaiseException,match='reserved'):
            async with pool.connection() as conn:await disclose(conn,row['begins_at'],row['ends_at'])
        with pytest.raises(ValueError,match='passing actual validation'):
            async with pool.connection() as conn:await batch_windows(conn,facts['batch_id'],'calibration')
        with pytest.raises(psycopg.errors.RaiseException,match='passing actual validation'):
            async with pool.connection() as conn:
                changed=native_spec().model_copy(update={'top_n':5})
                variant=await registry.register_variant(conn,facts['idea_id'],changed.model_dump(),changed.digest)
                await conn.execute('INSERT INTO strategy_trial(batch_id,variant_id) VALUES(%s,%s)',(facts['batch_id'],variant))
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1
        with pytest.raises(ValueError,match='passing actual validation'):
            async with pool.connection() as conn:
                await registry.prepare(conn,settings,native_spec().model_copy(update={'top_n':4}))
        from peritus.research.evaluate import assign
        with pytest.raises(ValueError,match='not closed'):
            await assign(pool,settings,uuid.UUID(result['id']),'validation')


@pytest.mark.asyncio
async def test_insufficient_or_disclosed_development_cannot_freeze_or_backdate_validation(settings):
    now=datetime.now(timezone.utc);start=(now-timedelta(days=20)).date()
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            policy=load_policy();idea=await registry.register_idea(conn,registry.load_idea(Path('config')))
            batch=await registry.create_batch(conn,idea,start,policy)
            assigned=await batch_windows(conn,batch['id'],'development')
            facts=await evidence(conn,settings,native_spec(),summary={'replay':numeric_metrics()|{'trade_statistics':
                {'n':99,'mints':20,'sqn':4.,'utc_trade_days':14,'positive_trade_day_fraction':.8}},'data':data_evidence(assigned)})
        with pytest.raises(ValueError,match='passing trusted'):
            async with pool.connection() as conn:await commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],facts['run_id'],stage='validation')
        async with pool.connection() as conn:
            good=await source_facts(conn,settings,start)
            future=future_window(now,7)
            # Previously exposed future dates cannot be reserved as untouched.
            await disclose(conn,future['begins_at'],future['ends_at'])
        with pytest.raises(psycopg.errors.RaiseException,match='disclosed'):
            async with pool.connection() as conn:await commit(conn,settings.data_dir,good['batch_id'],good['variant_id'],good['run_id'],stage='validation')
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM validation_commitment')).fetchone())['n']==0


async def elapsed_validation(pool,settings,real_source=False):
    """Seed an already elapsed freeze only inside the serialized fixture DB.

    SQL clock guards have no runtime clock override. The real guard is tested
    above; this table-owner fixture is not accepted validation performance.
    """
    now=datetime.now(timezone.utc);day=now.replace(hour=0,minute=0,second=0,microsecond=0)
    async with pool.connection() as conn:
        facts=await source_facts(conn,settings,(day-timedelta(days=30)).date(),real_source=real_source)
        begin=day-timedelta(days=9);end=begin+timedelta(days=7);identity=uuid.uuid4()
        gate=assess(numeric_metrics(),'development',load_policy(),coverage_complete=True,config_hash=facts['spec'].digest)
        assert conn.info.dbname=='peritus_test'
        await conn.execute('ALTER TABLE validation_commitment DISABLE TRIGGER validation_commitment_guard')
        await conn.execute('''INSERT INTO validation_commitment(id,batch_id,variant_id,source_run_id,config_hash,
            source_hash,policy_hash,relative_path,begins_at,ends_at,committed_at,numeric_gate)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (identity,facts['batch_id'],facts['variant_id'],facts['run_id'],facts['spec'].digest,facts['source_hash'],
                facts['batch']['policy_hash'],str(facts['source'].relative_to(settings.data_dir)),begin,end,begin-timedelta(hours=12),Jsonb(gate)))
        await conn.execute('ALTER TABLE validation_commitment ENABLE TRIGGER validation_commitment_guard')
    return facts|{'commitment_id':identity,'begins_at':begin,'ends_at':end}


async def released_validation(pool,facts):
    async with pool.connection() as conn:
        row,spec=await load_commitment(conn,facts['commitment_id'],'validation')
        run_id=uuid.uuid4();attempt=uuid.uuid4()
        await conn.execute('''INSERT INTO evaluation_run(id,validation_id,spec,spec_hash,source_hash,catalog_sha256,
            catalog_byte_size,catalog,relative_path) VALUES(%s,%s,%s,%s,%s,%s,2,'{}',%s)''',
            (run_id,row['id'],Jsonb(spec.model_dump(mode='json')),spec.digest,spec.source_hash,'d'*64,'evaluation/runs/'+str(run_id)))
        await conn.execute("INSERT INTO evaluation_attempt(id,run_id,ordinal,state) VALUES(%s,%s,1,'running')",(attempt,run_id))
        gate=assess(numeric_metrics(),'validation',load_policy(),coverage_complete=True,
            config_hash=facts['spec'].digest,evidence_begins_at=spec.begins_at.isoformat(),evidence_ends_at=spec.ends_at.isoformat())
        summary={'fixture_only':True,'numeric_gate':gate,'coverage':{'complete':True}}
        # A synthetic result is deliberately not produced by a financial worker.
        # This fixture tests calendar admission; real private-worker validation
        # and report arithmetic remain enabled and independently covered.
        assert conn.info.dbname=='peritus_test'
        await conn.execute('ALTER TABLE evaluation_attempt DISABLE TRIGGER evaluation_attempt_guard')
        await conn.execute("UPDATE evaluation_attempt SET state='completed',finished_at=now(),result=%s WHERE id=%s",
            (Jsonb({'outcome':'exploratory_only','summary':summary}),attempt))
        await conn.execute('ALTER TABLE evaluation_attempt ENABLE TRIGGER evaluation_attempt_guard')
        await conn.execute('''INSERT INTO evaluation_release(run_id,attempt_id,batch_id,variant_id,stage,source_hash,
            config_hash,outcome,summary) VALUES(%s,%s,%s,%s,'validation',%s,%s,'exploratory_only',%s)''',
            (run_id,attempt,facts['batch_id'],facts['variant_id'],spec.source_hash,facts['spec'].digest,Jsonb(summary)))


@pytest.mark.asyncio
async def test_actual_14_plus_7_catalog_job_and_export_exclude_gap_and_recover_original(settings,monkeypatch,tmp_path):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        facts=await elapsed_validation(pool,settings)
        async with pool.connection() as conn:
            with pytest.raises(ValueError,match='passing actual validation'):
                async with conn.transaction():await batch_windows(conn,facts['batch_id'],'calibration')
        await released_validation(pool,facts)
        async with pool.connection() as conn:assigned=await batch_windows(conn,facts['batch_id'],'calibration')
        assert [w['ends_at']-w['begins_at'] for w in assigned]==[timedelta(days=14),timedelta(days=7)]
        assert assigned[1]['begins_at']>assigned[0]['ends_at']
        for when in (assigned[0]['begins_at']+timedelta(minutes=1),assigned[0]['ends_at']+timedelta(days=1),assigned[1]['begins_at']+timedelta(minutes=1)):
            await add_native(settings,{'begins_at':when})
        records,gaps=await catalog(pool,504,evidence_windows=assigned)
        assert len(records)==2 and all(any(w['begins_at']<=r['due_at']<w['ends_at'] for w in assigned) for r in records)
        assert all('selected_pools' not in r and len(r['selected_pools_sha256'])==64 for r in records)
        async with pool.connection() as conn:
            disclosed=await (await conn.execute("SELECT begins_at,ends_at FROM research_disclosure WHERE kind='development_catalog' ORDER BY begins_at")).fetchall()
            assert [{'begins_at':r['begins_at'],'ends_at':r['ends_at']} for r in disclosed]==assigned
        result=await tools.call(pool,settings,uuid.uuid4(),{'action':'submit_run','batch_id':str(facts['batch_id']),
            'variant_id':str(facts['variant_id']),'period':'calibration'})
        job=result['data'];assert job['observed_days']==21
        assert job['evidence_windows']==serialized(assigned) and job['ends_at']==assigned[1]['ends_at'].isoformat()
    monkeypatch.setattr(jobs,'check_boundary',lambda _: {'state':'passed'})
    async def interrupted(*args):raise RuntimeError('Labeled sealed publication interruption')
    with monkeypatch.context() as patch:
        patch.setattr(jobs,'publish',interrupted)
        with pytest.raises(RuntimeError,match='sealed publication'):await jobs.work(settings,uuid.UUID(job['job_id']))
    dump=tmp_path/'calibration.dump'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    async def forbidden(*args,**kwargs):raise AssertionError('Original job must recover without recatalog/audit/compute')
    monkeypatch.setattr(jobs,'catalog',forbidden);monkeypatch.setattr(jobs.run,'compute',forbidden)
    receipt=await jobs.work(settings,uuid.UUID(job['job_id']))
    assert receipt['state']=='completed' and receipt['outcome']=='insufficient_evidence'
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assignment=await (await conn.execute('SELECT * FROM research_job_assignment')).fetchone()
            assert len(assignment['catalog']['records'])==2
            assert assignment['catalog']['evidence_windows']==serialized(assigned)
            run=await (await conn.execute('SELECT * FROM research_run WHERE id=%s',(uuid.UUID(receipt['run_id']),))).fetchone()
            assert run['summary']['data']['expected_rounds']==21*1440
            assert run['summary']['data']['missing_rounds']==21*1440-2
            assert run['summary']['data']['evidence_windows']==serialized(assigned)
    assert await jobs.work(settings,uuid.UUID(job['job_id']))==receipt
    # The seeded passing validation is explicitly synthetic, not a complete
    # financial packet eligible for full-host acceptance. Actual v2 private
    # evaluation packets exercise the complete restore checker below.


def test_v1_evaluation_shape_remains_byte_identical_and_v2_uses_actual_validation():
    from test_evaluation import window
    legacy=window();value=legacy.model_dump(mode='json')
    assert 'validation_begins_at' not in value and 'validation_frozen_at' not in value
    assert EvaluationSpec.model_validate(value).digest==legacy.digest
    start=datetime(2026,11,15,tzinfo=timezone.utc)
    modern=EvaluationSpec.model_validate(value|{'source_spec':native_spec().model_dump(),'version':'chronological_execution_v2',
        'validation_begins_at':start,'validation_frozen_at':start-timedelta(hours=1),
        'forward_shadow_start':start+timedelta(days=10),'finalist_frozen_at':start+timedelta(days=9)})
    assert modern.validation_end==start+timedelta(days=7) and modern.begins_at==start+timedelta(days=10)


@pytest.mark.asyncio
async def test_prospective_neighbor_freeze_keeps_original_study_source_and_counted_binding(settings):
    from peritus.research.spec import StudySpec
    spec=StudySpec.model_validate_json(Path('config/research/momentum_stability.json').read_text())
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            idea=await registry.register_idea(conn,registry.load_idea(Path('config')))
            batch=await registry.create_batch(conn,idea,(datetime.now(timezone.utc)-timedelta(days=20)).date(),load_policy())
            assigned=await batch_windows(conn,batch['id'],'development')
            summary={'data':data_evidence(assigned),'study':{'cases':{'baseline':{'books':{
                role:{'summary':numeric_metrics()} for role in ('candidate','shorter_lookback','longer_lookback')}}}}}
            facts=await evidence(conn,settings,spec,summary=summary)
            neighbor=facts['registrations']['shorter_lookback']['variant_id']
            result=await commit(conn,settings.data_dir,facts['batch_id'],neighbor,facts['run_id'],stage='validation')
        async with pool.connection() as conn:
            row,period=await load_commitment(conn,uuid.UUID(result['id']),'validation')
            assert period.candidate_role=='shorter_lookback'
            assert period.source_spec==spec and period.source_run_id==facts['run_id']
            assert period.bindings()['candidate'].digest==row['config_hash']
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==5


@pytest.mark.asyncio
async def test_complete_labeled_calibration_freezes_three_future_days_and_rejects_contiguous_gap_input(settings):
    async with make_pool(settings.database_dsn) as pool:
        facts=await elapsed_validation(pool,settings);await released_validation(pool,facts)
        async with pool.connection() as conn:
            assigned=await batch_windows(conn,facts['batch_id'],'calibration')
            bad=[{'begins_at':assigned[0]['begins_at'],'ends_at':assigned[0]['begins_at']+timedelta(days=21)}]
            wrong=await source_facts(conn,settings,facts['batch']['starts_at'].date(),bad)
        with pytest.raises(ValueError,match='exact observed'):
            async with pool.connection() as conn:await commit(conn,settings.data_dir,wrong['batch_id'],wrong['variant_id'],wrong['run_id'])
        async with pool.connection() as conn:
            calibrated=await source_facts(conn,settings,facts['batch']['starts_at'].date(),assigned)
            final=await commit(conn,settings.data_dir,calibrated['batch_id'],calibrated['variant_id'],calibrated['run_id'])
        async with pool.connection() as conn:
            row,spec=await load_commitment(conn,uuid.UUID(final['id']),'holdout')
            assert spec.validation_end==facts['ends_at']
            assert spec.begins_at>spec.finalist_frozen_at>=spec.validation_end
            assert spec.ends_at-spec.begins_at==timedelta(days=3)
            assert row['numeric_gate']['qualification_eligible'] is False
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1


def test_gap_resets_features_without_invented_decisions_deposits_or_erasing_failed_inventory():
    from copy import deepcopy
    from peritus.engine.replay import evaluate
    from test_replay import rounds,START
    from test_sol_policy import spec
    first=rounds(minutes=120);later=deepcopy(first);offset=timedelta(days=3)
    for rows,shift in ((first,timedelta(0)),(later,offset)):
        begin=START+shift;end=begin+timedelta(minutes=120)
        for row in rows:
            for field in ('due_at','available_at'):row[field]=(datetime.fromisoformat(row[field])+shift).isoformat()
            for point in row['observations']:
                point['available_at']=row['available_at']
                point['graduated_at']=(datetime.fromisoformat(point['graduated_at'])+shift).isoformat()
            row['evidence_window']={'begins_at':begin.isoformat(),'ends_at':end.isoformat()}
    events=[];result=evaluate(first+later,spec(),events.append)
    gap_begin=START+timedelta(minutes=120);gap_end=START+offset
    for event in events:
        clock=event.get('decision_at',event.get('at'))
        if clock:assert not gap_begin<=datetime.fromisoformat(clock)<gap_end
    assert not result['counts'].get('unresolved_evidence_boundary')
    # An unresolved token must refuse a segmented replay before it can be
    # valued or sold after unobserved time; no boundary deposit/sale hides it.
    damaged=deepcopy(first)
    for row in damaged[50:]:row['observations']=[]
    with pytest.raises(ValueError,match='Unresolved inventory cannot cross'):
        evaluate(damaged+later,spec(horizon_minutes=60),lambda _:None)


@pytest.mark.asyncio
async def test_actual_v2_private_worker_and_restore_keep_dates_and_deny_incomplete_validation(settings,monkeypatch,tmp_path):
    import importlib
    coordinator=importlib.import_module('peritus.research.evaluate')
    settings=local_settings(settings)
    monkeypatch.setattr(coordinator,'check_boundary',lambda _: {'state':'passed'})
    async with make_pool(settings.database_dsn) as pool:
        facts=await elapsed_validation(pool,settings,real_source=True)
    await add_native(settings,{'begins_at':facts['begins_at']+timedelta(minutes=1)})
    result=await coordinator.evaluate(settings,facts['commitment_id'],'validation')
    assert result['outcome']=='insufficient_evidence'
    dump=tmp_path/'actual-calendar.dump'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    def forbidden(*args,**kwargs):raise AssertionError('Restored period cannot recatalog or recompute')
    monkeypatch.setattr(coordinator,'assigned_catalog',forbidden);monkeypatch.setattr(coordinator,'compute',forbidden)
    restored=await coordinator.evaluate(settings,facts['commitment_id'],'validation')
    assert restored['run_id']==result['run_id'] and restored['deduplicated']
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            row,spec=await load_commitment(conn,facts['commitment_id'],'validation')
            assert spec.begins_at==facts['begins_at'] and spec.ends_at==facts['ends_at']
        with pytest.raises(ValueError,match='passing actual validation'):
            async with pool.connection() as conn:await batch_windows(conn,facts['batch_id'],'calibration')
    with psycopg.connect(settings.database_dsn) as conn:
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0]
        conn.execute(sql)
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():
                conn.execute('ALTER TABLE evaluation_run DISABLE TRIGGER evaluation_actual_calendar');conn.execute(sql)
