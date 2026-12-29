import asyncio
import copy
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import subprocess
import threading
import uuid

import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.db import make_pool
from peritus.research import jobs,tools
from peritus.research.files import checksum
from peritus.research.registry import prepare
from peritus.research.spec import ReplaySpec,StudySpec
from peritus.research.job_fence import singleton,LOCK
from test_private_evaluation import add_native
from test_capture_boundary import install_grants,ROLE


@pytest.fixture
def job_settings(settings,monkeypatch):
    # Real SQL/source/native-audit/sandbox paths; deployed OS identities are
    # absent here and independently tested by boundary preflight regressions.
    policy=copy.deepcopy(settings.policy);policy['collection']['local_disk_floor_bytes']=1024**2
    monkeypatch.setattr(jobs,'check_boundary',lambda _: {'state':'passed'})
    return settings.model_copy(update={'policy':policy})


async def queued(settings,*,period='development',study=False):
    model,name=(StudySpec,'momentum_stability.json') if study else (ReplaySpec,'momentum_replay.json')
    spec=model.model_validate_json((Path('config/research')/name).read_text())
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            if period=='calibration':
                # Existing recovery cases retain the historical contiguous-v1
                # contract. The prospective calendar has its own passed-stage
                # and noncontiguous recovery fixtures.
                from peritus.research.registry import load_idea,register_idea,create_batch
                from peritus.research.policy import load_policy
                planned=datetime.now(timezone.utc)-timedelta(days=25)
                idea=await register_idea(conn,load_idea(Path('config')))
                await create_batch(conn,idea,(planned+timedelta(days=1)).date(),load_policy(),planned,calendar_version='fixed_v1')
            candidate=await prepare(conn,settings,spec,now=datetime.now(timezone.utc)-timedelta(days=25))
            if study:
                from peritus.engine.study import reference_specs
                for role,reference in reference_specs(spec).items():
                    if role!='candidate':await prepare(conn,settings,reference)
            batch=await (await conn.execute('SELECT * FROM research_batch WHERE id=%s',(candidate['batch_id'],))).fetchone()
        await add_native(settings,{'begins_at':batch['starts_at']+timedelta(minutes=1)})
        value=await tools.call(pool,settings,uuid.uuid4(),{'action':'submit_run','variant_id':str(candidate['variant_id']),
            'batch_id':str(candidate['batch_id']),'period':period})
    return uuid.UUID(value['data']['job_id']),candidate,batch


def rows(settings):
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        return {table:conn.execute('SELECT * FROM '+table).fetchall() for table in (
            'research_run_job','research_job_assignment','research_job_result','research_run','research_artifact','strategy_trial')}


def forbidden(*args,**kwargs):raise AssertionError('Recovery must reuse original evidence without new catalog/audit/compute')


@pytest.mark.asyncio
async def test_fresh_atomic_publication_checks_full_staged_hash_and_recovery_rechecks_destination(job_settings,monkeypatch):
    settings=job_settings
    identity,_,_=await queued(settings)
    original=jobs.verify_files;checked=[]
    def observe(directory,expected):
        checked.append(Path(directory))
        return original(directory,expected)
    monkeypatch.setattr(jobs,'verify_files',observe)
    receipt=await jobs.work(settings,identity)
    assert receipt['state']=='completed'
    with psycopg.connect(settings.database_dsn) as conn:
        facts=conn.execute("""SELECT details FROM activity_log WHERE service='research_job'
            AND details->>'job_id'=%s AND details ? 'stage_ms'""",(str(identity),)).fetchone()[0]
    assert facts['attempt']==1 and facts['outcome']=='completed'
    assert facts['elapsed_ms']==sum(facts['stage_ms'].values())
    assert {'catalog','prepare_packet','verify_packet','engine','seal','publish','cleanup'}<=facts['stage_ms'].keys()
    assert min(facts[key] for key in ('catalog_bytes','input_bytes','output_bytes'))>0
    destination=settings.data_dir/'research/runs'/receipt['run_id']
    assert any(p.name=='input' and '.job-publish-' in str(p) for p in checked)
    assert destination/'input' not in checked
    checked.clear()
    from peritus.research.job_fence import singleton
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        job=await jobs.load_job(guard.connection,identity)
        assignment=await jobs.publication_assignment(guard,settings,job)
        result=await (await guard.execute('SELECT * FROM research_job_result WHERE job_id=%s',(identity,))).fetchone()
        assert (await jobs.publish(pool,guard,settings,job,assignment,result))['state']=='completed'
    assert destination/'input' in checked


@pytest.mark.asyncio
async def test_native_audit_defers_input_preflight_and_can_run_during_packet_build_and_compute(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings)
    from peritus.research.job_fence import CAPTURE_CACHE_LOCK
    async with await psycopg.AsyncConnection.connect(settings.database_dsn,autocommit=True) as probe:
        await probe.execute('SELECT pg_advisory_lock(%s)',(CAPTURE_CACHE_LOCK,))
        result=await jobs.work(settings,identity)
        assert result['state']=='waiting' and result['reason']=='native_capture_audit_active'
        with psycopg.connect(settings.database_dsn) as conn:
            status=conn.execute("SELECT details FROM service_status WHERE name='research_job'").fetchone()[0]
        assert result['attempt']==0 and 'engine' not in status['timing']['stage_ms'] and 'timing' not in result
        assert rows(settings)['research_run_job'][0]['attempt']==0
        await probe.execute('SELECT pg_advisory_unlock(%s)',(CAPTURE_CACHE_LOCK,))
        build=jobs.audit_input
        observed=[]

        def audit_input(*args):
            with psycopg.connect(settings.database_dsn,autocommit=True) as native:
                assert not native.execute('SELECT pg_try_advisory_lock(%s)',(LOCK,)).fetchone()[0]
                assert native.execute('SELECT pg_try_advisory_lock(%s)',(CAPTURE_CACHE_LOCK,)).fetchone()[0]
                observed.append('build')
                return build(*args)

        original=jobs.run.isolated
        async def isolated(*args,**kwargs):
            if kwargs.get('kind')=='portfolio_replay':
                held=(await (await probe.execute('SELECT pg_try_advisory_lock(%s)',(CAPTURE_CACHE_LOCK,))).fetchone())[0]
                assert held;observed.append('compute')
                await probe.execute('SELECT pg_advisory_unlock(%s)',(CAPTURE_CACHE_LOCK,))
            return await original(*args,**kwargs)
        monkeypatch.setattr(jobs,'audit_input',audit_input)
        monkeypatch.setattr(jobs.run,'isolated',isolated)
        assert (await jobs.work(settings,identity))['state']=='completed'
        assert observed==['build','compute'] and rows(settings)['research_run_job'][0]['attempt']==1


@pytest.mark.asyncio
async def test_audit_at_publication_preserves_complete_output_and_original_attempt(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings)
    from peritus.research.job_fence import CAPTURE_CACHE_LOCK
    async with await psycopg.AsyncConnection.connect(settings.database_dsn,autocommit=True) as probe:
        original=jobs.run.compute
        async def complete_then_audit(*args,**kwargs):
            await original(*args,**kwargs)
            await probe.execute('SELECT pg_advisory_lock(%s)',(CAPTURE_CACHE_LOCK,))
        monkeypatch.setattr(jobs.run,'compute',complete_then_audit)
        result=await jobs.work(settings,identity)
        assert result['reason']=='native_capture_audit_active'
        before=rows(settings);job=before['research_run_job'][0]
        assert job['attempt']==1 and job['run_id'] and not before['research_job_result']
        await probe.execute('SELECT pg_advisory_unlock(%s)',(CAPTURE_CACHE_LOCK,))
        monkeypatch.setattr(jobs.run,'compute',forbidden)
        assert (await jobs.work(settings,identity))['state']=='completed'
        assert rows(settings)['research_run_job'][0]['attempt']==1


@pytest.mark.asyncio
async def test_packet_failure_releases_the_shared_audit_fence(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings)
    from peritus.research.job_fence import CAPTURE_CACHE_LOCK
    async def failure(*args,**kwargs):raise RuntimeError('Labeled preparation failure')
    monkeypatch.setattr(jobs,'inputs',failure)
    with pytest.raises(RuntimeError,match='Labeled preparation failure'):await jobs.work(settings,identity)
    with psycopg.connect(settings.database_dsn,autocommit=True) as probe:
        assert probe.execute('SELECT pg_try_advisory_lock(%s)',(CAPTURE_CACHE_LOCK,)).fetchone()[0]
        probe.execute('SELECT pg_advisory_unlock(%s)',(CAPTURE_CACHE_LOCK,))
    assert rows(settings)['research_run_job'][0]['attempt']==1


@pytest.mark.asyncio
@pytest.mark.parametrize('period',['development','calibration'])
@pytest.mark.parametrize('study',[False,True])
async def test_queued_job_runs_its_original_source_and_publishes_one_anchored_research_only_result(job_settings,monkeypatch,period,study):
    settings=job_settings;identity,_,batch=await queued(settings,period=period,study=study)
    result=await jobs.work(settings,identity)
    assert result['state']=='completed' and result['outcome']=='insufficient_evidence'
    assert not result['trading_authorized'] and not result['qualification_eligible']
    stored=rows(settings);job=stored['research_run_job'][0];assignment=stored['research_job_assignment'][0]
    assert job['attempt']==1 and len(stored['research_run'])==len(stored['research_job_result'])==1
    assert len(stored['research_artifact'])==7 and len(stored['strategy_trial'])==(5 if study else 1)
    assert job['begins_at']==batch['starts_at'] and job['ends_at']==batch['development_end' if period=='development' else 'validation_end']
    assert len(assignment['catalog']['records'])==1 and assignment['inputs']['source.tar.gz']['sha256']==job['source_hash']
    with monkeypatch.context() as patch:
        patch.setattr(jobs,'catalog',forbidden);patch.setattr(jobs,'audit_input',forbidden);patch.setattr(jobs.run,'compute',forbidden)
        assert await jobs.work(settings,identity)==result
    for artifact in stored['research_artifact']:
        assert checksum(settings.data_dir/artifact['relative_path'])==artifact['sha256']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        control=conn.execute('SELECT * FROM control').fetchone()
        assert control['execution_mode']=='disabled' and control['authorized_capital']==0


@pytest.mark.asyncio
async def test_technical_retry_reuses_one_catalog_input_packet_and_run_despite_later_arriving_data(job_settings,monkeypatch):
    settings=job_settings;identity,_,batch=await queued(settings)
    async def failed(*args,**kwargs):raise RuntimeError('Synthetic interrupted compute')
    with monkeypatch.context() as patch:
        patch.setattr(jobs.run,'compute',failed)
        with pytest.raises(RuntimeError):await jobs.work(settings,identity)
    first=rows(settings);original=first['research_job_assignment'][0]
    await add_native(settings,{'begins_at':batch['starts_at']+timedelta(minutes=2)})
    monkeypatch.setattr(jobs,'catalog',forbidden);monkeypatch.setattr(jobs,'audit_input',forbidden)
    result=await jobs.work(settings,identity);after=rows(settings)
    assert result['state']=='completed' and after['research_run_job'][0]['attempt']==2
    assert after['research_job_assignment'][0]==original and len(original['catalog']['records'])==1
    assert first['research_run'][0]['id']==after['research_run'][0]['id'] and len(after['research_run'])==1


@pytest.mark.asyncio
@pytest.mark.parametrize('sealed',[False,True])
async def test_complete_output_or_sealed_result_recovers_publication_without_another_attempt_or_compute(job_settings,monkeypatch,sealed):
    settings=job_settings;identity,_,_=await queued(settings)
    async def failed(*args,**kwargs):raise RuntimeError('Synthetic crash at result publication boundary')
    with monkeypatch.context() as patch:
        patch.setattr(jobs,'publish' if sealed else 'seal',failed)
        with pytest.raises(RuntimeError):await jobs.work(settings,identity)
    first=rows(settings);assert first['research_run_job'][0]['state']=='running'
    assert len(first['research_job_result'])==int(sealed)
    monkeypatch.setattr(jobs.run,'compute',forbidden);monkeypatch.setattr(jobs,'catalog',forbidden);monkeypatch.setattr(jobs,'audit_input',forbidden)
    original_publish=jobs.publish
    async def checked_publish(*args,**kwargs):
        from peritus.research.job_fence import CAPTURE_CACHE_LOCK
        async with await psycopg.AsyncConnection.connect(settings.database_dsn,autocommit=True) as probe:
            assert (await (await probe.execute('SELECT pg_try_advisory_lock(%s)',(CAPTURE_CACHE_LOCK,))).fetchone())[0]
            assert not (await (await probe.execute('SELECT pg_try_advisory_lock(%s)',(LOCK,))).fetchone())[0]
            return await original_publish(*args,**kwargs)
    monkeypatch.setattr(jobs,'publish',checked_publish)
    result=await jobs.work(settings,identity);after=rows(settings)
    assert result['state']=='completed' and after['research_run_job'][0]['attempt']==1
    assert len(after['research_run'])==len(after['research_job_result'])==1


@pytest.mark.asyncio
async def test_two_technical_attempts_exhaust_without_changing_original_inputs(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings);calls=[]
    async def failed(*args,**kwargs):calls.append(1);raise RuntimeError('Synthetic worker interruption')
    monkeypatch.setattr(jobs.run,'compute',failed)
    for _ in range(2):
        with pytest.raises(RuntimeError):await jobs.work(settings,identity)
    assert (await jobs.work(settings,identity))['reason']=='exhausted_or_invalid_evidence'
    stored=rows(settings)
    assert len(calls)==2 and stored['research_run_job'][0]['attempt']==2 and len(stored['research_job_assignment'])==1
    assert len(stored['research_run'])==1 and not stored['research_job_result']
    from peritus.research.context import research_context
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:context=await research_context(conn,settings)
    failure=context['backlog']['recent_development_jobs'][0]
    assert failure['job_id']==str(identity) and failure['state']=='technical_failure'
    assert failure['attempt']==2 and failure['error_code']=='WorkerFailure'


async def distinct_job(settings):
    spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text()).model_copy(
        update={'lookback_minutes':30})
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            candidate=await prepare(conn,settings,spec,now=datetime.now(timezone.utc)-timedelta(days=25))
        value=await tools.call(pool,settings,uuid.uuid4(),{'action':'submit_run',
            'variant_id':str(candidate['variant_id']),'batch_id':str(candidate['batch_id'])})
    return uuid.UUID(value['data']['job_id'])


@pytest.mark.asyncio
async def test_missing_native_cache_waits_before_first_execution_attempt_and_resumes_same_assignment(job_settings):
    settings=job_settings;identity,_,_=await queued(settings)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        source=conn.execute("SELECT relative_path FROM artifact WHERE kind='raw_snapshot' LIMIT 1").fetchone()['relative_path']
    file=settings.data_dir/source;original=file.read_bytes();file.unlink()
    waiting=await jobs.work(settings,identity)
    assert waiting['reason']=='original_input_cache_unavailable' and waiting['missing_artifacts']==1
    stored=rows(settings);catalog=(settings.data_dir/'research/jobs'/str(identity)/'catalog.json').read_bytes()
    assert not stored['research_job_assignment']
    assert stored['research_run_job'][0]['state']=='queued' and stored['research_run_job'][0]['attempt']==0
    assert not stored['research_run'] and len(stored['strategy_trial'])==1
    file.write_bytes(original)
    assert (await jobs.work(settings,identity))['state']=='completed'
    after=rows(settings)
    assert after['research_run_job'][0]['attempt']==1
    assert (settings.data_dir/'research/jobs'/str(identity)/'catalog.json').read_bytes()==catalog


@pytest.mark.asyncio
async def test_disk_pressure_mid_preparation_waits_without_an_attempt(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings)
    required=jobs.shutil.disk_usage(settings.data_dir).free+2**30
    def short_on_space(*args):
        raise jobs.ResourceUnavailable('original_input_build_headroom_unavailable',required)
    with monkeypatch.context() as patch:
        patch.setattr(jobs,'audit_input',short_on_space)
        waiting=await jobs.work(settings,identity)
        assert waiting['reason']=='original_input_build_headroom_unavailable'
        assert waiting['required_free_bytes']==required and waiting['attempt']==0
    stored=rows(settings)
    assert stored['research_run_job'][0]['state']=='queued'
    assert not stored['research_job_assignment'] and not stored['research_run']
    assert (await jobs.work(settings,identity))==waiting
    disk=jobs.shutil.disk_usage
    monkeypatch.setattr(jobs.shutil,'disk_usage',lambda path: disk(path)._replace(free=required+2**30))
    assert (await jobs.work(settings,identity))['state']=='completed'
    assert rows(settings)['research_run_job'][0]['attempt']==1


@pytest.mark.asyncio
async def test_reviewed_cache_wait_recovery_binds_existing_catalog_before_db_registration(job_settings,monkeypatch,tmp_path):
    from peritus.research import admission
    from peritus.operations.integrity import auditor_hash
    from test_frozen_source import project_copy
    settings=job_settings;identity,_,_=await queued(settings)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as c:
        relative=c.execute("SELECT relative_path FROM artifact WHERE kind='raw_snapshot' LIMIT 1").fetchone()['relative_path']
    file=settings.data_dir/relative;original=file.read_bytes();file.unlink()
    assert (await jobs.work(settings,identity))['reason']=='original_input_cache_unavailable'
    stored=rows(settings);job=stored['research_run_job'][0]
    assert job['attempt']==0 and not stored['research_job_assignment']
    catalog_file=settings.data_dir/'research/jobs'/str(identity)/'catalog.json'
    catalog=catalog_file.read_bytes();catalog_hash=jobs.digest(json.loads(catalog))
    project=project_copy(tmp_path/'recovery-runtime')
    (project/'.venv').symlink_to(Path.cwd()/'.venv',target_is_directory=True)
    entry=dict(job_id=str(identity),engineering_hash='1'*64,source_hash=job['source_hash'],
        config_hash=job['config_hash'],catalog_hash=catalog_hash,auditor_hash=auditor_hash(project),
        reason='Labeled exact original queued job orchestration recovery fixture; no resets or new data.')
    (project/'config/research/job_recoveries.json').write_text(json.dumps({'version':'reviewed_original_job_recoveries_v1','jobs':[entry]}))
    settings=settings.model_copy(update={'config_file':project/'config/application.toml'})
    load=jobs.load_job
    async def labeled_job(*args,**kwargs):
        return (await load(*args,**kwargs))|{'engineering_hash':'1'*64}
    async def fixture_admission(*args,**kwargs):pass
    monkeypatch.setattr(jobs,'load_job',labeled_job)
    monkeypatch.setattr(admission,'enforce',fixture_admission)
    # Original identity disagreement refuses recovery before consuming an
    # attempt. Restoring the exact catalog permits the ordinary worker.
    value=json.loads(catalog);value['config_hash']='f'*64;catalog_file.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='catalog|scope|checksum'):await jobs.work(settings,identity)
    assert rows(settings)['research_run_job'][0]['attempt']==0
    catalog_file.write_bytes(catalog);file.write_bytes(original)
    assert (await jobs.work(settings,identity))['state']=='completed'
    after=rows(settings)
    assert after['research_run_job'][0]['attempt']==1 and len(after['strategy_trial'])==1
    assert after['research_job_assignment'][0]['catalog_hash']==catalog_hash
    assert catalog_file.read_bytes()==catalog


@pytest.mark.asyncio
@pytest.mark.parametrize('projection_change',[False,True,'quality_policy'])
async def test_verified_completed_packet_reuses_exact_native_inputs_after_cache_eviction_without_reauditing(job_settings,monkeypatch,tmp_path,projection_change):
    settings=job_settings
    if projection_change=='quality_policy':
        from test_frozen_source import project_copy
        legacy=project_copy(tmp_path/'legacy-quality-runtime')
        (legacy/'.venv').symlink_to(Path.cwd()/'.venv',target_is_directory=True)
        (legacy/'config/research/historical_quality_policy.json').unlink()
        settings=settings.model_copy(update={'config_file':legacy/'config/application.toml'})
    first,_,_=await queued(settings)
    assert (await jobs.work(settings,first))['state']=='completed'
    before=rows(settings);old=before['research_job_assignment'][0]
    for record in old['catalog']['records']:
        for item in [record['raw'],*record['derived']]:(settings.data_dir/item['relative_path']).unlink()
    if projection_change=='quality_policy':settings=job_settings
    elif projection_change:
        from test_frozen_source import project_copy
        project=project_copy(tmp_path/'projection-runtime')
        (project/'.venv').symlink_to(Path.cwd()/'.venv',target_is_directory=True)
        for name in ('receipts.py','reconciliation.py','verification.py'):
            file=project/'src/peritus/data'/name
            file.write_text(file.read_text()+'\n# Labeled capture projection fixture; no native reader change.\n')
        settings=settings.model_copy(update={'config_file':project/'config/application.toml'})
    second=await distinct_job(settings)
    monkeypatch.setattr(jobs,'audit_input',forbidden)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_evaluator')
    connect=psycopg.AsyncConnection.connect
    async def restricted(*args,**kwargs):
        connection=await connect(*args,**kwargs)
        await connection.execute(f'SET ROLE {ROLE}');await connection.commit()
        return connection
    observed=[]
    original_reuse=jobs.packet_reuse
    async with await connect(settings.database_dsn,autocommit=True) as audit:
        from peritus.research.job_fence import CAPTURE_CACHE_LOCK
        async def verified_reuse(*args,plan_only,**kwargs):
            held=(await (await audit.execute('SELECT pg_try_advisory_lock(%s)',(CAPTURE_CACHE_LOCK,))).fetchone())[0]
            assert held is (not plan_only)
            if held:await audit.execute('SELECT pg_advisory_unlock(%s)',(CAPTURE_CACHE_LOCK,))
            observed.append(plan_only)
            return await original_reuse(*args,plan_only=plan_only,**kwargs)
        monkeypatch.setattr(jobs,'packet_reuse',verified_reuse)
        with monkeypatch.context() as permissions:
            permissions.setattr(psycopg.AsyncConnection,'connect',restricted)
            assert (await jobs.work(settings,second))['state']=='completed'
    assert observed==[True,False]
    after=rows(settings);new=next(row for row in after['research_job_assignment'] if row['job_id']==second)
    assert new['inputs']['rounds.jsonl.gz']==old['inputs']['rounds.jsonl.gz']
    assert (new['dataset_hash']==old['dataset_hash']) is (not projection_change)
    if projection_change=='quality_policy':
        old_manifest=json.loads((settings.data_dir/'research/jobs'/str(first)/'input/manifest.json').read_text())
        new_manifest=json.loads((settings.data_dir/'research/jobs'/str(second)/'input/manifest.json').read_text())
        assert 'historical_quality' not in old_manifest['acceptance']
        from peritus.research.historical_quality import configured_version
        assert new_manifest['acceptance']['historical_quality']['version']==configured_version(settings.config_file.parent.parent)
        assert new_manifest['coverage_gaps']==old_manifest['coverage_gaps']
        assert new_manifest['acceptance']['native_sol_seven_day_gate']==old_manifest['acceptance']['native_sol_seven_day_gate']
    assert next(row for row in after['research_run_job'] if row['id']==second)['attempt']==1
    assert next(row for row in after['research_run_job'] if row['id']==first)==before['research_run_job'][0]
    assert len(after['strategy_trial'])==2
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        receipt=conn.execute("SELECT text FROM research_note WHERE text LIKE '%verified_original_input_reuse_v1%'").fetchone()
        data=json.loads(receipt['text'])
        assert data['original_job_id']==str(first) and data['job_id']==str(second)
        assert data['native_dependencies_unchanged'] and not data['financial_acceptance'] and not data['new_observations']


@pytest.mark.asyncio
@pytest.mark.parametrize('change',['additional_round','native_source'])
async def test_cached_packet_cannot_replace_changed_observations_or_native_auditor(job_settings,monkeypatch,tmp_path,change):
    settings=job_settings;first,_,batch=await queued(settings)
    assert (await jobs.work(settings,first))['state']=='completed'
    original=rows(settings)['research_job_assignment'][0]
    if change=='additional_round':await add_native(settings,{'begins_at':batch['starts_at']+timedelta(minutes=2)})
    else:
        from test_frozen_source import project_copy
        project=project_copy(tmp_path/'changed-runtime');(project/'.venv').symlink_to(Path.cwd()/'.venv',target_is_directory=True)
        native=project/'src/peritus/data/solana.py';native.write_text(native.read_text()+'\n# Labeled changed native auditor fixture.\n')
        settings=settings.model_copy(update={'config_file':project/'config/application.toml'})
    for record in original['catalog']['records']:
        for item in [record['raw'],*record['derived']]:(settings.data_dir/item['relative_path']).unlink()
    second=await distinct_job(settings)
    result=await jobs.work(settings,second)
    assert result['reason']=='original_input_cache_unavailable'
    after=rows(settings);job=next(row for row in after['research_run_job'] if row['id']==second)
    assert job['attempt']==0 and job['state']=='queued' and len(after['research_job_result'])==1


@pytest.mark.asyncio
async def test_packet_verification_yields_to_supervision_and_releases_catalog_before_manifest(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings)
    entered=asyncio.Event();proceed=asyncio.Event();assignments=[]
    original_assignment=jobs.original_assignment;isolated=jobs.run.isolated
    async def assigned(*args,**kwargs):
        value=await original_assignment(*args,**kwargs);assignments.append(value);return value
    async def slow_verification(*args,**kwargs):
        assert assignments and all('catalog' not in row for row in assignments)
        entered.set()
        await asyncio.wait_for(proceed.wait(),3)
        return await isolated(*args,**kwargs)
    monkeypatch.setattr(jobs,'original_assignment',assigned)
    monkeypatch.setattr(jobs.run,'isolated',slow_verification)
    task=asyncio.create_task(jobs.work(settings,identity))
    try:
        await asyncio.wait_for(entered.wait(),3)
        from peritus.research.job_fence import CAPTURE_CACHE_LOCK
        async with await psycopg.AsyncConnection.connect(settings.database_dsn,autocommit=True) as probe:
            assert (await (await probe.execute('SELECT pg_try_advisory_lock(%s)',(CAPTURE_CACHE_LOCK,))).fetchone())[0]
            assert not (await (await probe.execute('SELECT pg_try_advisory_lock(%s)',(LOCK,))).fetchone())[0]
        await asyncio.sleep(.05)
    finally:proceed.set()
    result=await task
    assert result['state']=='completed'
    stored=rows(settings)
    assert stored['research_run_job'][0]['attempt']==1
    assert stored['research_job_assignment'][0]['catalog']['records']
    assert len(stored['strategy_trial'])==1


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['source','input','sealed_output'])
async def test_corrupt_original_source_input_or_sealed_output_never_refreshes_or_recomputes(job_settings,monkeypatch,fault):
    settings=job_settings;identity,_,_=await queued(settings)
    async def failed(*args,**kwargs):raise RuntimeError('Synthetic stop before compute or publication')
    if fault!='source':
        with monkeypatch.context() as patch:
            patch.setattr(jobs.run if fault=='input' else jobs,'compute' if fault=='input' else 'publish',failed)
            with pytest.raises(RuntimeError):await jobs.work(settings,identity)
    stored=rows(settings);job=stored['research_run_job'][0]
    relative=job['source_path'] if fault=='source' else 'research/jobs/'+str(identity)+('/input/rounds.jsonl.gz' if fault=='input' else '/attempts/1/output/report.json')
    damaged=settings.data_dir/relative;damaged.chmod(0o600);damaged.write_bytes(b'corrupted original bytes')
    monkeypatch.setattr(jobs.run,'compute',forbidden);monkeypatch.setattr(jobs,'catalog',forbidden)
    with pytest.raises(ValueError):await jobs.work(settings,identity)
    assert rows(settings)['research_run_job'][0]['state']!='completed'
    if fault!='sealed_output':
        assert (await jobs.work(settings,identity))['reason']=='exhausted_or_invalid_evidence'


@pytest.mark.asyncio
async def test_missing_compact_input_is_recovered_only_against_original_hashes(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings)
    async def failed(*args,**kwargs):raise RuntimeError('Synthetic first compute interruption')
    with monkeypatch.context() as patch:
        patch.setattr(jobs.run,'compute',failed)
        with pytest.raises(RuntimeError):await jobs.work(settings,identity)
    before=rows(settings);packet=before['research_job_assignment'][0]
    compact=settings.data_dir/'research/jobs'/str(identity)/'input/rounds.jsonl.gz';compact.unlink()
    monkeypatch.setattr(jobs,'catalog',forbidden)
    result=await jobs.work(settings,identity)
    assert result['state']=='completed' and checksum(compact)==packet['inputs']['rounds.jsonl.gz']['sha256']
    assert rows(settings)['research_job_assignment'][0]==packet


@pytest.mark.asyncio
async def test_sealed_result_survives_actual_dump_restore_and_publication_never_recomputes(job_settings,monkeypatch,tmp_path):
    settings=job_settings;identity,_,_=await queued(settings)
    async def failed(*args,**kwargs):raise RuntimeError('Synthetic pending publication')
    with monkeypatch.context() as patch:
        patch.setattr(jobs,'publish',failed)
        with pytest.raises(RuntimeError):await jobs.work(settings,identity)
    before=rows(settings);dump=tmp_path/'job.dump'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    monkeypatch.setattr(jobs.run,'compute',forbidden);monkeypatch.setattr(jobs,'catalog',forbidden);monkeypatch.setattr(jobs,'audit_input',forbidden)
    assert (await jobs.work(settings,identity))['state']=='completed'
    after=rows(settings)
    assert after['research_job_assignment']==before['research_job_assignment'] and after['research_job_result']==before['research_job_result']
    assert after['research_run_job'][0]['attempt']==1
    with psycopg.connect(settings.database_dsn) as conn:
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0];conn.execute(sql)
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():conn.execute('ALTER TABLE research_job_result DISABLE TRIGGER research_job_result_guard');conn.execute(sql)


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_collector','peritus_check'])
def test_private_assignments_and_sealed_outputs_revoke_stale_table_and_column_privileges(settings,identity):
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            for table,column in (('research_job_assignment','catalog'),('research_job_result','report')):
                conn.execute(f'GRANT SELECT,INSERT,UPDATE ON {table} TO {ROLE}')
                conn.execute(f'GRANT SELECT({column}),UPDATE({column}) ON {table} TO {ROLE}')
            install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
            for table,column in (('research_job_assignment','catalog'),('research_job_result','report')):
                for query in (f'SELECT {column} FROM {table}',f'UPDATE {table} SET {column}={column}',f'INSERT INTO {table} DEFAULT VALUES'):
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        with conn.transaction():conn.execute(query)
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_original_catalog_input_and_sealed_result_are_permanent_and_cannot_become_financial_authority(job_settings,monkeypatch):
    from psycopg.types.json import Jsonb
    settings=job_settings;identity,_,_=await queued(settings);original=jobs.seal
    async def inspected(guard,settings,job,spec,manifest,output):
        report=jobs.read_json(output/'report.json');metadata=jobs.file_map(output,jobs.run.OUTPUTS)
        for change in ({'trading_authorized':True},{'qualification_eligible':True},{'source_hash':'a'*64},{'execution_pnl':0}):
            changed=report|change
            with pytest.raises(psycopg.errors.RaiseException):
                async with guard.connection.transaction():
                    await guard.connection.execute('INSERT INTO research_job_result(job_id,run_id,report,report_hash,outputs,ordinal) VALUES(%s,%s,%s,%s,%s,%s)',
                        (identity,job['run_id'],Jsonb(changed),jobs.digest(changed),Jsonb(metadata),job['attempt']))
        return await original(guard,settings,job,spec,manifest,output)
    async def pending(*args):raise RuntimeError('Synthetic pending publication')
    with monkeypatch.context() as patch:
        patch.setattr(jobs,'seal',inspected);patch.setattr(jobs,'publish',pending)
        with pytest.raises(RuntimeError):await jobs.work(settings,identity)
    with psycopg.connect(settings.database_dsn) as conn:
        for statement in ("UPDATE research_run_job SET state='technical_failure',error_code='WorkerFailure'",
            "UPDATE research_job_assignment SET catalog='{}'",'DELETE FROM research_job_assignment',
            'TRUNCATE research_job_result CASCADE',"UPDATE research_job_result SET report='{}'"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)


def terminate_guard(settings):
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.info.dbname=='peritus_test'
        locked=conn.execute('''SELECT l.pid FROM pg_locks l JOIN pg_database d ON d.oid=l.database
            WHERE d.datname='peritus_test' AND l.locktype='advisory' AND l.classid=0 AND l.objid=%s
            AND l.objsubid=1 AND l.granted''',(LOCK,)).fetchall()
        assert len(locked)==1
        assert conn.execute('SELECT pg_terminate_backend(%s) AS killed',(locked[0]['pid'],)).fetchone()['killed']


@pytest.mark.asyncio
async def test_guard_connection_loss_during_original_input_audit_stops_thread_without_publication(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings);entered=threading.Event();exited=threading.Event()
    def blocked(settings,job,assignment,spec,frozen,staging,stopped):
        entered.set()
        try:
            if not stopped.wait(3):raise AssertionError('Fence loss did not stop native audit')
            raise RuntimeError('Audit stopped after fence loss')
        finally:exited.set()
    monkeypatch.setattr(jobs,'audit_input',blocked)
    task=asyncio.create_task(jobs.work(settings,identity))
    assert await asyncio.to_thread(entered.wait,2)
    terminate_guard(settings)
    with pytest.raises(asyncio.CancelledError):await asyncio.wait_for(task,3)
    stored=rows(settings)
    assert exited.is_set() and stored['research_run_job'][0]['state']=='queued'
    assert stored['research_run_job'][0]['attempt']==0 and not stored['research_job_assignment']
    assert not stored['research_run'] and not stored['research_artifact']
    async with singleton(settings.database_dsn) as guard:assert guard is not None


@pytest.mark.asyncio
@pytest.mark.parametrize('phase',['packet','replay'])
async def test_actual_compute_child_is_killed_on_guard_backend_loss_before_publication(job_settings,monkeypatch,tmp_path,phase):
    from test_frozen_source import project_copy
    project=project_copy(tmp_path/'runtime');(project/'.venv').symlink_to(Path.cwd()/'.venv',target_is_directory=True)
    engine=project/'src/peritus/engine/replay.py';engine.write_text('import time\ntime.sleep(5)\n'+engine.read_text())
    settings=job_settings.model_copy(update={'config_file':project/'config/application.toml'})
    identity,_,_=await queued(settings);entered=asyncio.Event();children=[];spawn=asyncio.create_subprocess_exec
    async def watched_spawn(*args,**kwargs):
        process=await spawn(*args,**kwargs);children.append(process)
        if ('peritus.research.packet' if phase=='packet' else 'peritus.engine.replay') in args:entered.set()
        return process
    monkeypatch.setattr(jobs.run.asyncio,'create_subprocess_exec',watched_spawn)
    task=asyncio.create_task(jobs.work(settings,identity))
    try:
        await asyncio.wait_for(entered.wait(),10)
        terminate_guard(settings)
        with pytest.raises(asyncio.CancelledError):await asyncio.wait_for(task,3)
    finally:
        if not task.done():task.cancel()
        await asyncio.gather(task,return_exceptions=True)
    stored=rows(settings)
    assert len(children)==(1 if phase=='packet' else 2) and all(child.returncode is not None for child in children)
    assert stored['research_run_job'][0]['state']==('queued' if phase=='packet' else 'running')
    assert stored['research_run_job'][0]['attempt']==(0 if phase=='packet' else 1)
    assert bool(stored['research_run'])==(phase=='replay')
    if phase=='replay':assert stored['research_run'][0]['state']=='running'
    assert not stored['research_job_result'] and not stored['research_artifact']
    async with singleton(settings.database_dsn) as guard:assert guard is not None


@pytest.mark.asyncio
async def test_publication_backend_loss_rolls_back_all_artifacts_and_reuses_sealed_result(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings);entered=asyncio.Event()
    execute=psycopg.AsyncConnection.execute
    async def interrupted(self,query,*args,**kwargs):
        value=await execute(self,query,*args,**kwargs)
        if isinstance(query,str) and query.startswith('INSERT INTO research_artifact('):
            entered.set();await asyncio.Event().wait()
        return value
    with monkeypatch.context() as patch:
        patch.setattr(psycopg.AsyncConnection,'execute',interrupted)
        task=asyncio.create_task(jobs.work(settings,identity))
        try:
            await asyncio.wait_for(entered.wait(),10)
            terminate_guard(settings)
            with pytest.raises((asyncio.CancelledError,psycopg.OperationalError)):await asyncio.wait_for(task,3)
        finally:
            if not task.done():task.cancel()
            await asyncio.gather(task,return_exceptions=True)
    stored=rows(settings)
    assert stored['research_run_job'][0]['state']=='running' and stored['research_run'][0]['state']=='running'
    assert len(stored['research_job_result'])==1 and not stored['research_artifact']
    monkeypatch.setattr(jobs.run,'compute',forbidden);monkeypatch.setattr(jobs,'catalog',forbidden)
    assert (await jobs.work(settings,identity))['state']=='completed'
    assert rows(settings)['research_run_job'][0]['attempt']==1


@pytest.mark.asyncio
async def test_surviving_catalog_file_is_adopted_after_assignment_insert_interruption(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings);execute=psycopg.AsyncConnection.execute
    async def interrupted(self,query,*args,**kwargs):
        if isinstance(query,str) and 'INSERT INTO research_job_assignment(' in query:raise OSError('Synthetic assignment insert interruption')
        return await execute(self,query,*args,**kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(psycopg.AsyncConnection,'execute',interrupted)
        with pytest.raises(OSError):await jobs.work(settings,identity)
    original=settings.data_dir/'research/jobs'/str(identity)/'catalog.json';identity_hash=checksum(original)
    assert not rows(settings)['research_job_assignment']
    monkeypatch.setattr(jobs,'catalog',forbidden)
    assert (await jobs.work(settings,identity))['state']=='completed' and checksum(original)==identity_hash


@pytest.mark.asyncio
async def test_independent_research_fence_excludes_worker_until_released(job_settings):
    settings=job_settings;identity,_,_=await queued(settings)
    async with singleton(settings.database_dsn) as first:
        assert first is not None
        assert (await jobs.work(settings,identity))=={'state':'waiting','reason':'research_or_retention_active'}
        assert rows(settings)['research_run_job'][0]['attempt']==0
    assert (await jobs.work(settings,identity))['state']=='completed'


@pytest.mark.asyncio
async def test_expected_sql_refusal_does_not_lose_fence_during_rollback_but_backend_loss_still_cancels(settings):
    # Hold the expected failed transaction across multiple watchdog ticks.
    # Its advisory lock survives SQL rejection; terminating that backend does
    # not. Exercise both while the foreground is deliberately idle in INERROR.
    for terminate in (False,True):
        async def owner():
            async with singleton(settings.database_dsn) as guard:
                with pytest.raises(psycopg.errors.DivisionByZero):
                    async with guard.connection.transaction():
                        try:await guard.connection.execute('SELECT 1/0')
                        except psycopg.errors.DivisionByZero:
                            await asyncio.sleep(.6)
                            assert not guard.lost
                            if terminate:
                                terminate_guard(settings)
                                await asyncio.Event().wait()
                            raise
                await guard.check()
                assert not guard.lost
        if terminate:
            with pytest.raises(asyncio.CancelledError):await asyncio.wait_for(owner(),3)
        else:await asyncio.wait_for(owner(),3)


@pytest.mark.asyncio
async def test_busy_catalog_connection_is_supervised_without_false_loss(settings):
    async with singleton(settings.database_dsn,statement_timeout=10000) as guard:
        observed=[]
        async def scope(conn):
            observed.append(conn.info.backend_pid)
            await conn.execute('SELECT 1')
        guard.scope_check=scope
        await guard.execute('SELECT pg_sleep(2.5)')
        assert not guard.lost
        assert guard.observer.info.backend_pid in observed
        assert guard.connection.info.backend_pid in observed
        await guard.check()


@pytest.mark.asyncio
async def test_backend_loss_during_busy_catalog_write_still_cancels_owner(settings):
    entered=asyncio.Event()
    async def owner():
        async with singleton(settings.database_dsn,statement_timeout=10000) as guard:
            entered.set()
            try:await guard.execute('SELECT pg_sleep(8)')
            except psycopg.OperationalError:
                # The independent watchdog must cancel even if foreground SQL
                # notices the dead socket before the next watchdog tick.
                await asyncio.Event().wait()
    task=asyncio.create_task(owner())
    await entered.wait();await asyncio.sleep(.3);terminate_guard(settings)
    with pytest.raises(asyncio.CancelledError):await asyncio.wait_for(task,3)


@pytest.mark.asyncio
async def test_worker_uses_actual_evaluator_permissions_without_table_owner_rights(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_evaluator')
    connect=psycopg.AsyncConnection.connect
    async def restricted(*args,**kwargs):
        connection=await connect(*args,**kwargs)
        await connection.execute(f'SET ROLE {ROLE}');await connection.commit()
        return connection
    monkeypatch.setattr(psycopg.AsyncConnection,'connect',restricted)
    assert (await jobs.work(settings,identity))['state']=='completed'


@pytest.mark.asyncio
async def test_completed_output_priority_prevents_manual_research_overwriting_unfinished_job(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings)
    async def failed(*args):raise RuntimeError('Synthetic pending delivery')
    with monkeypatch.context() as patch:
        patch.setattr(jobs,'publish',failed)
        with pytest.raises(RuntimeError):await jobs.work(settings,identity)
    monkeypatch.setattr(jobs.run,'catalog',forbidden)
    assert await jobs.run.replay(settings)=={'skipped':'queued_job_recovery_required'}
    async with make_pool(settings.database_dsn) as pool:
        value=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_job','job_id':str(identity)})
        assert value['data']['phase']=='publication_pending'


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['catalog_hash','result_hash','publication_symlink'])
async def test_corrupt_catalog_sealed_identity_or_published_path_does_not_trigger_compute(job_settings,monkeypatch,tmp_path,fault):
    settings=job_settings;identity,_,_=await queued(settings)
    async def failed(*args):raise RuntimeError('Synthetic pending publication')
    with monkeypatch.context() as patch:
        patch.setattr(jobs,'publish',failed)
        with pytest.raises(RuntimeError):await jobs.work(settings,identity)
    if fault=='publication_symlink':
        run_id=rows(settings)['research_run_job'][0]['run_id']
        destination=settings.data_dir/'research/runs'/str(run_id);destination.parent.mkdir(exist_ok=True)
        outside=tmp_path/'outside';outside.mkdir();destination.symlink_to(outside,target_is_directory=True)
    else:
        table,trigger,column=('research_job_assignment','research_job_assignment_guard','catalog_hash') if fault=='catalog_hash' else (
            'research_job_result','research_job_result_permanent','report_hash')
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.info.dbname=='peritus_test';conn.execute(f'ALTER TABLE {table} DISABLE TRIGGER {trigger}')
            try:conn.execute(f'UPDATE {table} SET {column}=%s',('0'*64,))
            finally:conn.execute(f'ALTER TABLE {table} ENABLE TRIGGER {trigger}')
    monkeypatch.setattr(jobs.run,'compute',forbidden);monkeypatch.setattr(jobs,'catalog',forbidden)
    with pytest.raises(ValueError):await jobs.work(settings,identity)
    assert rows(settings)['research_run_job'][0]['state']=='running'


@pytest.mark.asyncio
async def test_future_window_and_unhealthy_capture_do_not_consume_an_attempt(job_settings):
    from test_research_tools import registration
    settings=job_settings
    async with make_pool(settings.database_dsn) as pool:
        candidate=(await tools.call(pool,settings,uuid.uuid4(),registration()))['data']
        request=await tools.call(pool,settings,uuid.uuid4(),{'action':'submit_run','variant_id':candidate['variant_id'],'batch_id':candidate['batch_id']})
    identity=uuid.UUID(request['data']['job_id'])
    assert (await jobs.work(settings,identity))['reason']=='anchored_period_unsettled'
    assert rows(settings)['research_run_job'][0]['attempt']==0


@pytest.mark.asyncio
async def test_unhealthy_capture_and_unfinished_assigned_job_take_priority_over_new_work(job_settings,monkeypatch):
    settings=job_settings;identity,_,_=await queued(settings)
    with psycopg.connect(settings.database_dsn) as conn:conn.execute("UPDATE service_status SET state='unavailable' WHERE name='snapshot_collector'")
    wait=await jobs.work(settings,identity)
    assert wait['state']=='waiting' and wait['reason']=='live_capture_unhealthy'
    assert rows(settings)['research_run_job'][0]['attempt']==0
    with psycopg.connect(settings.database_dsn) as conn:conn.execute("UPDATE service_status SET state='observing',updated_at=now() WHERE name='snapshot_collector'")
    async def failed(*args,**kwargs):raise RuntimeError('Synthetic interrupted original task')
    with monkeypatch.context() as patch:
        patch.setattr(jobs.run,'compute',failed)
        with pytest.raises(RuntimeError):await jobs.work(settings,identity)
    async with make_pool(settings.database_dsn) as pool:
        from test_research_tools import registration
        candidate=(await tools.call(pool,settings,uuid.uuid4(),registration(top_n=2)))['data']
        new=await tools.call(pool,settings,uuid.uuid4(),{'action':'submit_run','variant_id':candidate['variant_id'],'batch_id':candidate['batch_id']})
    assert (await jobs.work(settings))['job_id']==str(identity)
    stored=rows(settings)['research_run_job']
    assert next(row for row in stored if str(row['id'])==new['data']['job_id'])['state']=='queued'


@pytest.mark.asyncio
async def test_private_service_umask_keeps_original_packet_private_and_published_development_group_readable(job_settings):
    settings=job_settings;identity,_,_=await queued(settings)
    original_mask=os.umask(0o077)
    try:result=await jobs.work(settings,identity)
    finally:os.umask(original_mask)
    private=settings.data_dir/'research/jobs'/str(identity)
    assert private.stat().st_mode&0o077==0 and (private/'input').stat().st_mode&0o077==0
    published=settings.data_dir/'research/runs'/result['run_id']
    for value in (published.parent,published,published/'input',published/'output'):
        assert value.stat().st_mode&0o2777==0o2750
    for artifact in rows(settings)['research_artifact']:
        assert (settings.data_dir/artifact['relative_path']).stat().st_mode&0o777==0o440


@pytest.mark.asyncio
async def test_verified_reuse_runs_below_old_three_copy_estimate_without_reauditing(job_settings,monkeypatch):
    from types import SimpleNamespace
    settings=job_settings;first,_,_=await queued(settings)
    assert (await jobs.work(settings,first))['state']=='completed'
    before=rows(settings);old=before['research_job_assignment'][0]
    original=settings.data_dir/'research/jobs'/str(first)/'input/rounds.jsonl.gz'
    size=original.stat().st_size
    for record in old['catalog']['records']:
        for item in [record['raw'],*record['derived']]:(settings.data_dir/item['relative_path']).unlink()
    second=await distinct_job(settings)
    monkeypatch.setattr(jobs,'audit_input',forbidden)
    free=settings.policy['collection']['local_disk_floor_bytes']+jobs.PACKET_HEADROOM+2*size
    monkeypatch.setattr(jobs.shutil,'disk_usage',lambda _:SimpleNamespace(free=free))
    assert (await jobs.work(settings,second))['state']=='completed'
    shared=settings.data_dir/'research/jobs'/str(second)/'input/rounds.jsonl.gz'
    assert shared.stat().st_ino==original.stat().st_ino
    after=rows(settings)
    assert len(after['strategy_trial'])==2
    assert all(row['attempt']==1 for row in after['research_run_job'])


def test_edge_decisions_can_be_sealed_and_verified_above_the_ordinary_limit(tmp_path):
    from peritus.research.evaluate import file_map
    from peritus.research.sandbox import command, decision_file_limit, DEFAULT_FILE_LIMIT, EDGE_DECISIONS_LIMIT

    edge={'kind':'factor_screen','cost_model':'independent_native_round_trips_v1'}
    name='decisions.jsonl.gz'
    artifact=tmp_path/name
    with artifact.open('wb') as stream:
        stream.truncate(DEFAULT_FILE_LIMIT+1)
    with pytest.raises(ValueError,match='bounded size'):
        file_map(tmp_path,[name])
    limit=decision_file_limit(edge)
    assert limit==EDGE_DECISIONS_LIMIT
    metadata=file_map(tmp_path,[name],decision_limit=limit)
    jobs.job_file_verifier({'config':edge})(tmp_path,metadata)
    constrained=command(tmp_path,tmp_path,tmp_path,file_limit=limit)
    assert f'--fsize={limit}' in constrained and '--cpu=600' in constrained
    with pytest.raises(ValueError,match='Unapproved compute file limit'):
        command(tmp_path,tmp_path,tmp_path,'peritus.engine.study',file_limit=limit)
    with artifact.open('wb') as stream:
        stream.truncate(limit+1)
    with pytest.raises(ValueError,match='bounded size'):
        jobs.job_file_verifier({'config':edge})(tmp_path,metadata)


@pytest.mark.asyncio
async def test_large_edge_decisions_publish_and_remain_readable(job_settings,monkeypatch):
    from peritus.research import similarity
    from peritus.research.sandbox import DEFAULT_FILE_LIMIT
    from peritus.research.spec import EdgeScreenSpec,ScreenSpec

    settings=job_settings
    base=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    spec=EdgeScreenSpec.model_validate(base.model_dump(include=set(ScreenSpec.model_fields))|{
        'minimum_complete_decisions':100})
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            candidate=await prepare(conn,settings,spec,now=datetime.now(timezone.utc)-timedelta(days=25))
            batch=await (await conn.execute('SELECT * FROM research_batch WHERE id=%s',(candidate['batch_id'],))).fetchone()
        await add_native(settings,{'begins_at':batch['starts_at']+timedelta(minutes=1)})
        value=await tools.call(pool,settings,uuid.uuid4(),{'action':'submit_run',
            'variant_id':str(candidate['variant_id']),'batch_id':str(candidate['batch_id']),'period':'development'})
        compute=jobs.run.compute
        async def with_gzip_padding(project,input_dir,output_dir,*args,**kwargs):
            await compute(project,input_dir,output_dir,*args,**kwargs)
            # Legal gzip padding increases the artifact size without changing the synthetic decisions.
            with (output_dir/'decisions.jsonl.gz').open('ab') as stream:
                stream.truncate(DEFAULT_FILE_LIMIT+1)
        monkeypatch.setattr(jobs.run,'compute',with_gzip_padding)
        result=await jobs.work(settings,uuid.UUID(value['data']['job_id']))
        assert result['state']=='completed'
        async with pool.connection() as conn:
            original=await similarity.published(conn,settings,uuid.UUID(result['run_id']))
        assert original['path'].stat().st_size==DEFAULT_FILE_LIMIT+1
        assert original['expanded_limit']==similarity.MAX_EDGE_EXPANDED
        assert list(similarity.observations(original['path'],original['kind'],original['lookback'],
            original['begins'],original['ends'],expanded_limit=original['expanded_limit']))==[]


@pytest.mark.parametrize('exc,cause',[(jobs.run.IsolatedChildExit(-9),'child_signal'),
    (jobs.run.IsolatedChildExit(2),'child_exit'),(TimeoutError('sensitive stderr'),'timeout'),
    (ValueError('sensitive path'),'invalid_evidence'),(asyncio.CancelledError(),'interrupted'),
    (jobs.run.IsolatedOutputLimitExceeded(),'output_limit')])
def test_bounded_job_diagnostics_reconcile_without_child_text(monkeypatch,exc,cause):
    ticks=iter([10,20,29,34])
    monkeypatch.setattr(jobs.time,'monotonic_ns',lambda:next(ticks)*1_000_000)
    timing=jobs.JobTiming()
    timing.enter('engine')
    timing.failed(exc)
    timing.enter('cleanup')
    result=timing.summary()
    assert 'sensitive' not in json.dumps(result) and result['cause']==cause
    assert result['stopped_during']=='engine' and result['elapsed_ms']==24
    assert result['stage_ms']=={'preflight':10,'engine':9,'cleanup':5}


@pytest.mark.asyncio
@pytest.mark.parametrize('code',[jobs.errno.ENOSPC,jobs.errno.EDQUOT])
async def test_storage_race_before_binding_preserves_execution_attempt(job_settings,monkeypatch,code):
    identity,_,_=await queued(job_settings)
    def fail(*args):raise OSError(code,'synthetic storage race')
    with monkeypatch.context() as patch:
        patch.setattr(jobs,'audit_input',fail)
        receipt=await jobs.work(job_settings,identity)
        assert receipt['reason']=='preparation_storage_unavailable' and receipt['attempt']==0
        assert rows(job_settings)['research_run_job'][0]['state']=='queued'
    assert (await jobs.work(job_settings,identity))['state']=='completed'
    assert rows(job_settings)['research_run_job'][0]['attempt']==1
