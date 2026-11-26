import asyncio
import copy
from datetime import datetime,timedelta,timezone
import importlib
import json
from pathlib import Path
import uuid

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.research.files import checksum
from peritus.research.finalists import commit,abandon,disclose
from peritus.research.evaluate import evaluate,assign,start_attempt
from test_finalists import evidence
from test_study import study_spec

coordinator=importlib.import_module('peritus.research.evaluate')


async def past_commitment(settings,stage='holdout',*,age_days=35,idea_file=None,legacy_round=False):
    """Simulate already elapsed prospective capture in peritus_test only.

    Table-owner fixture setup backdates a commitment with its insertion trigger
    disabled in this transaction. Production has no clock override or bypass.
    Every later assignment, attempt and release uses the real enabled guards.
    """
    now=datetime.now(timezone.utc)-timedelta(days=age_days)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert conn.info.dbname=='peritus_test'
            registrations=None
            if legacy_round:
                # Seed a pre082 immutable overlapping history. New admission
                # cannot create a second round one day later; old reservations
                # must nevertheless keep blocking disclosure after upgrade.
                from peritus.engine.study import reference_specs
                from peritus.research.registry import load_idea,register_idea,register_variant,create_batch
                from peritus.research.policy import load_policy
                idea=await register_idea(conn,load_idea(settings.config_file.parent,idea_file))
                policy=load_policy(settings.config_file.parent)
                batch=await create_batch(conn,idea,(now+timedelta(days=1)).date(),policy,now,calendar_version='fixed_v1')
                registrations={}
                await conn.execute('ALTER TABLE strategy_trial DISABLE TRIGGER shared_research_trial')
                for role,spec in reference_specs(study_spec()).items():
                    variant=await register_variant(conn,idea,spec.model_dump(),spec.digest)
                    await conn.execute('INSERT INTO strategy_trial(batch_id,variant_id) VALUES(%s,%s)',(batch['id'],variant))
                    registrations[role]={'idea_id':idea,'variant_id':variant,'batch_id':batch['id'],'policy_hash':policy.digest}
                await conn.execute('ALTER TABLE strategy_trial ENABLE TRIGGER shared_research_trial')
                await conn.execute('ALTER TABLE research_run DISABLE TRIGGER research_run_shared_round')
            # Freeze the real bundle before publishing the completed fixture.
            # Its immutable row/artifact and display copy retain one identity.
            facts=await evidence(conn,settings,study_spec(),now=now,idea_file=idea_file,real_source=True,registrations=registrations)
            if legacy_round:
                await conn.execute('SET CONSTRAINTS ALL IMMEDIATE')
                await conn.execute('ALTER TABLE research_run ENABLE TRIGGER research_run_shared_round')
                assert (await (await conn.execute('SELECT research_round_guards_intact() AS intact')).fetchone())['intact']
            identity=facts['run_id']
            assert conn.info.dbname=='peritus_test'
            source_hash=facts['source_hash']
            table='finalist_commitment' if stage=='holdout' else 'validation_commitment'
            begins=facts['batch']['validation_end' if stage=='holdout' else 'development_end']
            ends=facts['batch']['holdout_end' if stage=='holdout' else 'validation_end']
            commitment=uuid.uuid4()
            await conn.execute(sql.SQL('ALTER TABLE {} DISABLE TRIGGER {}').format(sql.Identifier(table),sql.Identifier(table+'_guard')))
            await conn.execute(sql.SQL('''INSERT INTO {}(id,batch_id,variant_id,source_run_id,config_hash,source_hash,
                policy_hash,relative_path,begins_at,ends_at,committed_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''').format(sql.Identifier(table)),
                (commitment,facts['batch_id'],facts['variant_id'],identity,facts['spec'].digest,source_hash,
                 facts['batch']['policy_hash'],str(facts['source'].relative_to(settings.data_dir)),begins,ends,begins-timedelta(days=1)))
            await conn.execute(sql.SQL('ALTER TABLE {} ENABLE TRIGGER {}').format(sql.Identifier(table),sql.Identifier(table+'_guard')))
    return facts|{'commitment_id':commitment,'begins_at':begins,'ends_at':ends,'stage':stage}


def local_settings(settings):
    policy=copy.deepcopy(settings.policy);policy['collection']['local_disk_floor_bytes']=1024**2
    return settings.model_copy(update={'policy':policy})


@pytest.fixture
def private_settings(settings,monkeypatch):
    # Exercise coordinator data/identity/SQL/sandbox behavior; actual deployed
    # accounts are deliberately absent and separately tested by the preflight.
    monkeypatch.setattr(coordinator,'check_boundary',lambda _: {'state':'passed'})
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("INSERT INTO service_status(name,state,summary) VALUES('snapshot_collector','observing','fixture')")
    return local_settings(settings)


async def add_native(settings,facts,*,fresh_graduations=False):
    from peritus.data.segments import Segments,register
    from peritus.data.snapshots import decode_batches,policy_record
    from peritus.data.solana import Decoder
    from test_execution import program_response
    native=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())
    decoder=Decoder(Path('config'));now=facts['begins_at']
    if fresh_graduations:
        # Relative fixture age keeps entry mechanics inside the current seven
        # day universe; fixed October fixture ages intentionally remain default.
        for market in native['markets']:market['graduated_at']=(now-timedelta(days=1)).isoformat()
    states=decode_batches(native['markets'],native['batches'],decoder,now.isoformat())
    candidates=[{k:s.get(k) for k in ('pool','mint','quote_mint','valid','error','available_at','base_reserve','quote_reserve')}|
        {'graduated_at':market['graduated_at']} for s,market in zip(states,native['markets'],strict=True)]
    payload={'due_at':now.isoformat(),'decided_at':now.isoformat(),'policy':policy_record(settings)|{'name':'sol-physical-quote-depth-v1'},
        'markets':native['markets'],'batches':native['batches'],'marks_body':native['marks_body'],
        'candidates':candidates,'program_state':program_response(native)}
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for market in native['markets']:
                await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,verification_state,verified_graduation_at,
                    verified_slot,pool,quote_mint) VALUES(%s,'fixture',%s,%s,'verified',%s,1,%s,%s) ON CONFLICT DO NOTHING''',
                    (market['mint'],now,now,market['graduated_at'],market['pool'],market['quote_mint']))
            await conn.execute("INSERT INTO service_status(name,state,summary) VALUES('snapshot_collector','observing','fixture') ON CONFLICT(name) DO UPDATE SET updated_at=now()")
        segment=Segments(settings.data_dir,source='helius_snapshot');segment.append(payload,now)
        await register(pool,settings.data_dir,segment.seal(),decoder)


@pytest.mark.asyncio
@pytest.mark.parametrize('stage',['validation','holdout'])
async def test_private_native_period_publishes_once_with_all_artifacts_and_consumes_dates(private_settings,stage):
    settings=private_settings;facts=await past_commitment(settings,stage);await add_native(settings,facts)
    result=await evaluate(settings,facts['commitment_id'],stage)
    assert result['outcome']=='insufficient_evidence' and not result['deduplicated']
    repeated=await evaluate(settings,facts['commitment_id'],stage)
    assert repeated['run_id']==result['run_id'] and repeated['deduplicated']
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            run=await (await conn.execute('SELECT * FROM evaluation_run')).fetchone()
            attempts=await (await conn.execute('SELECT * FROM evaluation_attempt')).fetchall()
            artifacts=await (await conn.execute('SELECT * FROM evaluation_artifact')).fetchall()
            release=await (await conn.execute('SELECT * FROM evaluation_release')).fetchone()
            disclosed=await (await conn.execute("SELECT * FROM research_disclosure WHERE kind='released_evaluation'")).fetchone()
            assert len(attempts)==1 and attempts[0]['state']=='completed' and len(artifacts)==8
            assert release['variant_id']==facts['variant_id'] and release['source_hash']==facts['source_hash']
            assert disclosed['begins_at']==facts['begins_at'] and disclosed['ends_at']==facts['ends_at']
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==3
            await disclose(conn,facts['begins_at'],facts['ends_at'])
    assert run['dataset_hash'] and (settings.data_dir/run['relative_path']).stat().st_mode&0o077==0
    catalog=json.loads((settings.data_dir/run['relative_path']/'catalog.json').read_text())
    assert 'selected_pools' not in catalog['records'][0] and len(catalog['records'][0]['selected_pools_sha256'])==64
    for artifact in artifacts:
        path=settings.data_dir/artifact['relative_path'];assert checksum(path)==artifact['sha256']
    with pytest.raises(ValueError,match='relabeled abandoned'):
        async with make_pool(settings.database_dsn) as pool:
            async with pool.connection() as conn:await abandon(conn,facts['commitment_id'],stage=stage)


@pytest.mark.asyncio
async def test_technical_retry_keeps_original_catalog_dataset_and_visible_failure(private_settings,monkeypatch):
    settings=private_settings;facts=await past_commitment(settings);await add_native(settings,facts)
    original=coordinator.compute
    async def fail(*_,**__):raise RuntimeError('synthetic worker failure')
    monkeypatch.setattr(coordinator,'compute',fail)
    with pytest.raises(RuntimeError,match='synthetic worker'):await evaluate(settings,facts['commitment_id'])
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            before=await (await conn.execute('SELECT * FROM evaluation_run')).fetchone()
            assert (await (await conn.execute('SELECT state FROM evaluation_attempt')).fetchone())['state']=='technical_failure'
            assert (await (await conn.execute('SELECT count(*) AS n FROM evaluation_release')).fetchone())['n']==0
            # A later mutable source-catalog change must not enter the frozen
            # assignment. The auditor on retry reads the original private packet.
            await conn.execute("UPDATE snapshot_round SET selected_pools=ARRAY['later_mutation']")
    monkeypatch.setattr(coordinator,'compute',original)
    await evaluate(settings,facts['commitment_id'])
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            after=await (await conn.execute('SELECT * FROM evaluation_run')).fetchone()
            assert after==before
            attempts=await (await conn.execute('SELECT * FROM evaluation_attempt ORDER BY ordinal')).fetchall()
            assert [a['state'] for a in attempts]==['technical_failure','completed']
            assert attempts[0]['error_type']=='RuntimeError'


@pytest.mark.asyncio
async def test_audit_failure_keeps_the_first_native_catalog_before_dataset_freeze(private_settings,monkeypatch):
    settings=private_settings;facts=await past_commitment(settings);await add_native(settings,facts)
    original=coordinator.freeze_period
    def interrupted(*_,**__):raise RuntimeError('fixture interrupted audit')
    monkeypatch.setattr(coordinator,'freeze_period',interrupted)
    with pytest.raises(RuntimeError,match='interrupted audit'):await evaluate(settings,facts['commitment_id'])
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            before=await (await conn.execute('SELECT * FROM evaluation_run')).fetchone()
            assert before['dataset_hash'] is None
            await conn.execute("UPDATE snapshot_round SET selected_pools=ARRAY['new_catalog_must_not_be_used']")
    monkeypatch.setattr(coordinator,'freeze_period',original)
    await evaluate(settings,facts['commitment_id'])
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            after=await (await conn.execute('SELECT * FROM evaluation_run')).fetchone()
            assert after['catalog_sha256']==before['catalog_sha256'] and after['dataset_hash'] is not None
            assert [r['state'] for r in await (await conn.execute('SELECT state FROM evaluation_attempt ORDER BY ordinal')).fetchall()]==['technical_failure','completed']


@pytest.mark.asyncio
async def test_prospective_validation_reservation_is_exact_and_blocks_development_exports(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            facts=await evidence(conn,settings)
            result=await commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],facts['run_id'],stage='validation')
        with pytest.raises(psycopg.errors.RaiseException,match='reserved finalist'):
            async with pool.connection() as conn:await disclose(conn,facts['batch']['development_end'],facts['batch']['validation_end'])
        async with pool.connection() as conn:
            await abandon(conn,uuid.UUID(result['id']),stage='validation')
            await disclose(conn,facts['batch']['development_end'],facts['batch']['validation_end'])
        with pytest.raises(psycopg.errors.RaiseException,match='append-only'):
            async with pool.connection() as conn:await conn.execute("UPDATE validation_commitment SET source_hash=repeat('a',64)")


@pytest.mark.asyncio
async def test_future_period_and_unverified_native_boundary_do_not_start_compute(settings,monkeypatch):
    monkeypatch.setattr(coordinator,'check_boundary',lambda _: {'state':'blocked'})
    with pytest.raises(RuntimeError,match='preflight'):await evaluate(settings,uuid.uuid4())
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            facts=await evidence(conn,settings)
            result=await commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],facts['run_id'])
        with pytest.raises(ValueError,match='not closed'):await assign(pool,settings,uuid.UUID(result['id']),'holdout')
        async with pool.connection() as conn:assert (await (await conn.execute('SELECT count(*) AS n FROM evaluation_attempt')).fetchone())['n']==0


@pytest.mark.asyncio
async def test_interrupted_attempt_is_retained_and_no_new_assignment_is_selected(private_settings):
    settings=private_settings;facts=await past_commitment(settings)
    async with make_pool(settings.database_dsn) as pool:
        row,_,_=await assign(pool,settings,facts['commitment_id'],'holdout')
        async with pool.connection() as conn:await start_attempt(conn,row['id'])
    await evaluate(settings,facts['commitment_id'])
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            attempts=await (await conn.execute('SELECT * FROM evaluation_attempt ORDER BY ordinal')).fetchall()
            assert [(a['state'],a['error_type']) for a in attempts]==[('technical_failure','InterruptedAttempt'),('completed',None)]
            assert (await (await conn.execute('SELECT count(*) AS n FROM evaluation_run')).fetchone())['n']==1


@pytest.mark.asyncio
async def test_lost_small_assignment_packet_restores_from_sql_without_recataloging(private_settings):
    settings=private_settings;facts=await past_commitment(settings);await add_native(settings,facts)
    async with make_pool(settings.database_dsn) as pool:
        before,_,_=await assign(pool,settings,facts['commitment_id'],'holdout')
        base=settings.data_dir/before['relative_path']
        identity=checksum(base/'catalog.json')
        (base/'catalog.json').unlink();(base/'spec.json').unlink()
        async with pool.connection() as conn:await conn.execute("UPDATE snapshot_round SET selected_pools=ARRAY['must_not_recatalog']")
        after,_,_=await assign(pool,settings,facts['commitment_id'],'holdout')
        assert before==after and checksum(base/'catalog.json')==identity
    await evaluate(settings,facts['commitment_id'])


@pytest.mark.asyncio
async def test_release_copy_failure_repairs_delivery_without_reexecuting_or_reopening_dates(private_settings,monkeypatch):
    settings=private_settings;facts=await past_commitment(settings)
    original=coordinator.shutil.copyfile
    def fail_publication(source,target,*args,**kwargs):
        if target.parent.name.startswith('.publish-'):raise OSError('fixture disk interruption')
        return original(source,target,*args,**kwargs)
    monkeypatch.setattr(coordinator.shutil,'copyfile',fail_publication)
    with pytest.raises(OSError,match='disk interruption'):await evaluate(settings,facts['commitment_id'])
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM evaluation_release')).fetchone())['n']==1
            assert (await (await conn.execute("SELECT count(*) AS n FROM research_disclosure WHERE kind='released_evaluation'")).fetchone())['n']==1
            assert (await (await conn.execute('SELECT count(*) AS n FROM evaluation_artifact')).fetchone())['n']==0
    async def forbidden(*_,**__):raise AssertionError('Completed evaluation must not execute twice')
    monkeypatch.setattr(coordinator,'compute',forbidden)
    monkeypatch.setattr(coordinator.shutil,'copyfile',original)
    repaired=await evaluate(settings,facts['commitment_id'])
    assert repaired['deduplicated']
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM evaluation_attempt')).fetchone())['n']==1
            assert (await (await conn.execute('SELECT count(*) AS n FROM evaluation_artifact')).fetchone())['n']==8


@pytest.mark.asyncio
async def test_assignment_attempt_result_and_release_remain_immutable_in_sql(private_settings):
    settings=private_settings;facts=await past_commitment(settings)
    await evaluate(settings,facts['commitment_id'])
    statements=["UPDATE evaluation_run SET dataset_hash=repeat('a',64)",
        "UPDATE evaluation_attempt SET state='running'",'DELETE FROM evaluation_attempt',
        "UPDATE evaluation_release SET summary='{}'",'TRUNCATE evaluation_release CASCADE',
        "UPDATE evaluation_artifact SET sha256=repeat('a',64)"]
    async with make_pool(settings.database_dsn) as pool:
        for statement in statements:
            with pytest.raises(psycopg.errors.RaiseException,match='immutable|append-only'):
                async with pool.connection() as conn:await conn.execute(statement)
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT * FROM evaluation_run')).fetchone()
        with pytest.raises(psycopg.errors.RaiseException,match='retry only'):
            async with pool.connection() as conn:
                await conn.execute("INSERT INTO evaluation_attempt(id,run_id,ordinal,state) VALUES(%s,%s,2,'running')",(uuid.uuid4(),row['id']))


@pytest.mark.asyncio
async def test_other_unfinished_reserved_period_blocks_disclosure_until_consumed(private_settings,tmp_path):
    from peritus.research.registry import load_idea
    settings=private_settings
    own=await past_commitment(settings,age_days=25)
    idea=load_idea(Path('config')).model_copy(update={'mechanism_key':'Independent overlapping reserved period'})
    idea_file=tmp_path/'peer_idea.json';idea_file.write_text(idea.model_dump_json())
    with pytest.raises((ValueError,psycopg.errors.RaiseException),match='weekly step|seven-day step'):
        await past_commitment(settings,age_days=24,idea_file=idea_file)
    peer=await past_commitment(settings,age_days=24,idea_file=idea_file,legacy_round=True)
    assert own['ends_at']<datetime.now(timezone.utc)<peer['ends_at']
    with pytest.raises(psycopg.errors.RaiseException,match='overlapping reservation'):
        await evaluate(settings,own['commitment_id'])
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT state FROM evaluation_attempt')).fetchone())['state']=='completed'
            assert (await (await conn.execute('SELECT count(*) AS n FROM evaluation_release')).fetchone())['n']==0
            await abandon(conn,peer['commitment_id'])
    result=await evaluate(settings,own['commitment_id'])
    assert result['outcome']=='insufficient_evidence'
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM evaluation_attempt')).fetchone())['n']==1


def test_released_evaluation_reports_are_authenticated_checksum_checked_and_archiveable(client,private_settings,monkeypatch):
    from test_auth import login
    from peritus.operations import cos
    settings=private_settings
    async def prepare():
        facts=await past_commitment(settings)
        return await evaluate(settings,facts['commitment_id'])
    result=asyncio.run(prepare());identity=result['run_id']
    url=f'/evaluation-reports/{identity}/report.json'
    assert client.get(url,follow_redirects=False).status_code==303
    login(client)
    report=client.get(url)
    assert report.status_code==200 and report.json()['qualification_eligible'] is False
    assert client.get(f'/evaluation-reports/{identity}/rounds.jsonl.gz').status_code==404
    assert 'Chronological evaluations' in client.get('/research').text
    data=client.get('/api/status').json()
    assert data['evaluations'][0]['artifacts']==8 and data['strategy_library']['qualified']==0
    uploads=[]
    def uploaded(_,key,path,expected):
        assert path.is_relative_to(settings.data_dir/'research/evaluations')
        assert checksum(path)==expected;uploads.append(key)
    monkeypatch.setattr(cos,'put_file_verified',uploaded)
    async def archive():
        async with make_pool(settings.database_dsn) as pool:
            assert await cos.archive_evaluations(pool,settings,20)==8
            assert await cos.archive_evaluations(pool,settings,20)==0
    asyncio.run(archive());assert len(uploads)==8
    path=settings.data_dir/'research/evaluations'/identity/'report.json'
    path.chmod(0o600);path.write_text('{}')
    assert client.get(url).status_code==503
