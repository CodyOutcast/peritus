import asyncio
from datetime import datetime,timedelta,timezone
from pathlib import Path
import re
import uuid

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.engine.study import reference_specs
from peritus.research.dataset import catalog
from peritus.research.files import checksum
from peritus.research.finalists import commit,abandon,disclose,window_lock,WINDOW_LOCK
from peritus.research.registry import prepare
from peritus.research.spec import ReplaySpec,StudySpec,ScreenSpec
from test_auth import login


async def evidence(conn,settings,spec=None,now=None,state='completed',idea_file=None,summary=None,real_source=False,registrations=None):
    """Synthetic registered evidence only; no market calls or trading."""
    spec=spec or ReplaySpec.model_validate_json(Path('tests/fixtures/legacy_momentum_replay.json').read_text())
    specs=reference_specs(spec) if isinstance(spec,StudySpec) else {'candidate':spec}
    if registrations is None:
        registrations={role:await prepare(conn,settings,s,idea_file=idea_file,now=now) for role,s in specs.items()}
    registration=registrations['candidate'];identity=uuid.uuid4()
    from peritus.research.registry import original_spec
    spec=await original_spec(conn,registration,spec)
    relative=f'research/runs/{identity}'
    folder=settings.data_dir/relative/'input';folder.mkdir(parents=True)
    source=folder/'source.tar.gz';source.write_bytes(b'fixture frozen source, never executed')
    if real_source:
        from peritus.research.run import source_bundle
        source.unlink();source_bundle(settings.config_file.parent.parent,source)
    source_hash=checksum(source)
    await conn.execute('''INSERT INTO research_run(id,identity_hash,kind,state,search_family,config_hash,
        source_hash,dataset_hash,relative_path,config,variant_id,batch_id)
        VALUES(%s,%s,%s,'running',%s,%s,%s,%s,%s,%s,%s,%s)''',
        (identity,identity.hex*2,getattr(spec,'kind','factor_screen'),spec.name,spec.digest,source_hash,'d'*64,relative,
         Jsonb(spec.model_dump()),registration['variant_id'],registration['batch_id']))
    for role,reference in registrations.items():
        if role!='candidate':
            await conn.execute('INSERT INTO research_run_reference VALUES(%s,%s,%s)',
                (identity,role,reference['variant_id']))
    for name in ('manifest.json','spec.json','source.tar.gz','rounds.jsonl.gz','acceptance.json','report.json','decisions.jsonl.gz'):
        path=source if name=='source.tar.gz' else folder/name
        if path!=source:path.write_text('{}')
        await conn.execute('''INSERT INTO research_artifact(run_id,name,relative_path,sha256,byte_size)
            VALUES(%s,%s,%s,%s,%s)''',(identity,name,str(path.relative_to(settings.data_dir)),checksum(path),path.stat().st_size))
    await conn.execute("UPDATE research_run SET state=%s,outcome='insufficient_evidence',summary=%s,finished_at=now() WHERE id=%s",(state,Jsonb(summary or {}),identity))
    batch=await (await conn.execute('SELECT * FROM research_batch WHERE id=%s',(registration['batch_id'],))).fetchone()
    return registration|{'run_id':identity,'batch':batch,'source':source,'source_hash':source_hash,'registrations':registrations,'spec':spec}


async def insert(conn,facts,**changes):
    values={'id':uuid.uuid4(),'batch_id':facts['batch_id'],'variant_id':facts['variant_id'],
        'source_run_id':facts['run_id'],'config_hash':facts['spec'].digest,'source_hash':facts['source_hash'],
        'policy_hash':facts['batch']['policy_hash'],'relative_path':str(facts['source'].relative_to(facts['source'].parents[4])),
        'begins_at':facts['batch']['validation_end'],'ends_at':facts['batch']['holdout_end']}|changes
    await conn.execute(sql.SQL('INSERT INTO finalist_commitment({}) VALUES({})').format(
        sql.SQL(',').join(map(sql.Identifier,values)),sql.SQL(',').join(sql.Placeholder() for _ in values)),tuple(values.values()))


@pytest.mark.asyncio
async def test_commitment_binds_counted_completed_source_and_cannot_change_or_qualify(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:facts=await evidence(conn,settings)
        async with pool.connection() as conn:
            first=await commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],facts['run_id'])
        async with pool.connection() as conn:
            again=await commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],facts['run_id'])
            assert again==first|{'deduplicated':True}
            row=await (await conn.execute('SELECT * FROM finalist_commitment')).fetchone()
            assert row['source_hash']==facts['source_hash'] and row['config_hash']==facts['spec'].digest
            assert row['begins_at']==facts['batch']['validation_end'] and row['ends_at']==facts['batch']['holdout_end']
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==1
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_run')).fetchone())['n']==1
            assert facts['batch']['scope']=='plan_only'
        with pytest.raises(ValueError,match='immutable finalist'):
            async with pool.connection() as conn:await commit(conn,settings.data_dir,facts['batch_id'],uuid.uuid4(),facts['run_id'])
        for statement in ("UPDATE finalist_commitment SET ends_at=ends_at+interval '1 day'",
                          'DELETE FROM finalist_commitment','TRUNCATE finalist_commitment CASCADE'):
            with pytest.raises(psycopg.errors.RaiseException,match='append-only'):
                async with pool.connection() as conn:await conn.execute(statement)


@pytest.mark.asyncio
@pytest.mark.parametrize('field,value', [('config_hash','a'*64),('source_hash','b'*64),('policy_hash','c'*64),
    ('relative_path','research/other/source.tar.gz'),('begins_at',timedelta(minutes=1)),('ends_at',timedelta(days=1))])
async def test_database_rejects_identity_or_calendar_changes(settings,field,value):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:facts=await evidence(conn,settings)
        if isinstance(value,timedelta):value=facts['batch']['validation_end' if field=='begins_at' else 'holdout_end']+value
        with pytest.raises(psycopg.errors.RaiseException,match='counted, computed|exact future'):
            async with pool.connection() as conn:await insert(conn,facts,**{field:value})


@pytest.mark.asyncio
@pytest.mark.parametrize('reason',['failed','screen','already_started','corrupt_source'])
async def test_uncomputed_nonexecution_late_and_corrupt_candidates_are_rejected(settings,reason):
    spec=ScreenSpec.model_validate_json(Path('config/research/momentum_screen.json').read_text()) if reason=='screen' else None
    now=datetime.now(timezone.utc)-timedelta(days=23) if reason=='already_started' else None
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            facts=await evidence(conn,settings,spec,now,'technical_failure' if reason=='failed' else 'completed')
        if reason=='corrupt_source':facts['source'].write_bytes(b'corrupt')
        with pytest.raises((ValueError,psycopg.errors.RaiseException),match='counted, computed|exact future|checksum'):
            async with pool.connection() as conn:await commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],facts['run_id'])


@pytest.mark.asyncio
async def test_counted_neighbor_can_be_committed_without_relabeling_but_fixed_reference_cannot(settings):
    spec=StudySpec.model_validate_json(Path('tests/fixtures/legacy_momentum_stability.json').read_text())
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:facts=await evidence(conn,settings,spec)
        with pytest.raises(psycopg.errors.RaiseException,match='counted, computed'):
            async with pool.connection() as conn:
                await commit(conn,settings.data_dir,facts['batch_id'],facts['registrations']['uniform_top_n']['variant_id'],facts['run_id'])
        neighbor=facts['registrations']['shorter_lookback']['variant_id']
        async with pool.connection() as conn:
            await commit(conn,settings.data_dir,facts['batch_id'],neighbor,facts['run_id'])
            row=await (await conn.execute('SELECT c.config_hash,v.config FROM finalist_commitment c JOIN strategy_variant v ON v.id=c.variant_id')).fetchone()
            assert row['config']['selection_role']=='shorter_lookback' and row['config']['lookback_minutes']==10
            assert row['config_hash']==reference_specs(spec)['shorter_lookback'].digest
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==5


@pytest.mark.asyncio
async def test_disclosed_dates_block_commitment_and_adjacent_endpoints_do_not(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            facts=await evidence(conn,settings)
            begin=facts['batch']['validation_end'];end=facts['batch']['holdout_end']
            await disclose(conn,begin-timedelta(hours=1),begin)
            await disclose(conn,end,end+timedelta(hours=1))
        # The development range is inclusive at its last sample. One microsecond
        # into the reserved period is still a disclosure, however short.
        async with pool.connection() as conn:await disclose(conn,begin,begin+timedelta(microseconds=1))
        with pytest.raises(psycopg.errors.RaiseException,match='Previously disclosed'):
            async with pool.connection() as conn:await commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],facts['run_id'])
        for statement in ('DELETE FROM research_disclosure','TRUNCATE research_disclosure',
                          "UPDATE research_disclosure SET ends_at=ends_at-interval '1 hour'"):
            with pytest.raises(psycopg.errors.RaiseException,match='append-only'):
                async with pool.connection() as conn:await conn.execute(statement)


@pytest.mark.asyncio
@pytest.mark.parametrize('first',['commit','disclosure'])
async def test_concurrent_window_claims_have_exactly_one_winner(settings,first):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:facts=await evidence(conn,settings)
        async def operation(conn,kind):
            if kind=='commit':return await insert(conn,facts)
            return await disclose(conn,facts['batch']['validation_end'],facts['batch']['holdout_end'])
        async with pool.connection() as winner:
            await winner.execute('SELECT pg_advisory_xact_lock(%s)',(WINDOW_LOCK,))
            waiting=asyncio.Event()
            async def contender():
                async with pool.connection() as loser:
                    waiting.set()
                    await operation(loser,'disclosure' if first=='commit' else 'commit')
            task=asyncio.create_task(contender());await waiting.wait()
            try:
                await operation(winner,first)
                await winner.commit()
                with pytest.raises(psycopg.errors.RaiseException,match='reserved finalist|Previously disclosed'):
                    await asyncio.wait_for(task,3)
            finally:
                if not task.done():task.cancel()
        async with pool.connection() as conn:
            counts=await (await conn.execute('SELECT (SELECT count(*) FROM finalist_commitment)+(SELECT count(*) FROM research_disclosure) AS n')).fetchone()
            assert counts['n']==1


@pytest.mark.asyncio
async def test_catalog_blocks_reserved_data_before_export_and_abandonment_consumes_whole_window(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            facts=await evidence(conn,settings)
            reservation=await commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],facts['run_id'])
            begin=facts['batch']['validation_end'];end=facts['batch']['holdout_end']
            # A minimal native catalog proves enforcement happens before export
            # or decoding, even if auditing the underlying bytes would later fail.
            identity=uuid.uuid4();due=begin+timedelta(hours=2)
            await conn.execute('''INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,first_received,last_received)
                VALUES(%s,'raw',%s,%s,2,1,%s,%s)''',(identity,'raw/fixture.gz','a'*64,due,due))
            await conn.execute('INSERT INTO snapshot_round VALUES(%s,%s,%s,%s,ARRAY[]::text[],0,0)',(identity,due,'fixture',due))
        with pytest.raises(psycopg.errors.RaiseException,match='reserved finalist'):
            await catalog(pool,1,due+timedelta(minutes=5))
        async with pool.connection() as conn:
            with pytest.raises(psycopg.errors.RaiseException,match='entire committed window'):
                async with conn.transaction():
                    await conn.execute('''INSERT INTO research_disclosure(id,begins_at,ends_at,kind,commitment_id,disclosed_at) VALUES(%s,%s,%s,'abandoned_finalist',%s,now())''',
                        (uuid.uuid4(),begin,end-timedelta(seconds=1),reservation['id']))
            result=await abandon(conn,uuid.UUID(reservation['id']))
            assert result['window_consumed'] and not result['deduplicated']
        async with pool.connection() as conn:assert (await abandon(conn,uuid.UUID(reservation['id'])))['deduplicated']
        rows,_=await catalog(pool,1,due+timedelta(minutes=5))
        assert len(rows)==1
        async with pool.connection() as conn:
            consumed=await (await conn.execute("SELECT * FROM research_disclosure WHERE kind='abandoned_finalist'")).fetchone()
            assert consumed['begins_at']==begin and consumed['ends_at']==end
            assert (await (await conn.execute('SELECT count(*) AS n FROM finalist_commitment')).fetchone())['n']==1


@pytest.mark.asyncio
async def test_catalog_disclosure_survives_failed_read_and_releases_session_lock(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            async with window_lock(conn):
                async with conn.transaction():
                    now=datetime.now(timezone.utc)
                    await disclose(conn,now-timedelta(hours=1),now)
                with pytest.raises(psycopg.errors.UndefinedTable):
                    async with conn.transaction():await conn.execute('SELECT * FROM fixture_missing_table')
            async with pool.connection() as checker:
                assert checker.info.backend_pid!=conn.info.backend_pid
                assert (await (await checker.execute('SELECT count(*) AS n FROM research_disclosure')).fetchone())['n']==1
                row=await (await checker.execute('SELECT pg_try_advisory_lock(%s) AS locked',(WINDOW_LOCK,))).fetchone()
                assert row['locked']
                await checker.execute('SELECT pg_advisory_unlock(%s)',(WINDOW_LOCK,))


@pytest.mark.asyncio
async def test_abandonment_cannot_relabel_consumed_dates_for_another_idea(settings,tmp_path):
    from peritus.research.registry import load_idea
    now=datetime.now(timezone.utc)
    idea=load_idea(Path('config')).model_copy(update={'mechanism_key':'Cosmetic rename to attempt a fresh holdout'})
    alternate=tmp_path/'alternate_idea.json';alternate.write_text(idea.model_dump_json())
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            first=await evidence(conn,settings,now=now)
            committed=await commit(conn,settings.data_dir,first['batch_id'],first['variant_id'],first['run_id'])
            await abandon(conn,uuid.UUID(committed['id']))
            reused=await evidence(conn,settings,now=now,idea_file=alternate)
            assert reused['variant_id']==first['variant_id'] and reused['batch_id']==first['batch_id']
            # A genuinely different counted configuration still cannot relabel
            # the old consumed dates as untouched under another idea name.
            changed=first['spec'].model_copy(update={'top_n':2 if first['spec'].top_n!=2 else 1})
            second=await evidence(conn,settings,spec=changed,now=now,idea_file=alternate)
            assert first['idea_id']!=second['idea_id']
            assert first['batch']['validation_end']==second['batch']['validation_end']
        with pytest.raises(psycopg.errors.RaiseException,match='Previously disclosed or consumed'):
            async with pool.connection() as conn:await commit(conn,settings.data_dir,second['batch_id'],second['variant_id'],second['run_id'])


@pytest.mark.asyncio
async def test_stale_transaction_snapshots_cannot_bypass_disclosure_guards(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:facts=await evidence(conn,settings)
        for operation in ('commit','disclosure'):
            with pytest.raises(psycopg.errors.RaiseException,match='read committed isolation'):
                async with pool.connection() as conn:
                    await conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
                    if operation=='commit':await insert(conn,facts)
                    else:await disclose(conn,facts['batch']['validation_end'],facts['batch']['holdout_end'])


def test_model_metadata_permissions_and_abandonment_authority_are_separate(database):
    # The database owner has implicit membership in this built-in role. Give it
    # the exact agent grants only within this rolled-back peritus_test transaction;
    # no superuser/CREATEROLE access or deployed identity changes are needed.
    role='pg_database_owner'
    with psycopg.connect(database) as conn:
        try:
            conn.execute(sql.SQL('GRANT USAGE ON SCHEMA public TO {}').format(sql.Identifier(role)))
            permissions=Path('deploy/permissions.sql').read_text()
            grants=re.findall(r'GRANT SELECT ON [^;]+ TO peritus_agent,peritus_research;',permissions)
            assert len(grants)==1
            conn.execute(grants[0].replace('peritus_agent,peritus_research',role))
            conn.execute(sql.SQL('SET LOCAL ROLE {}').format(sql.Identifier(role)))
            assert conn.execute('SELECT count(*) FROM strategy_variant').fetchone()[0]==0
            for table in ('snapshot_round','artifact','research_artifact','market','pool_tracking'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(sql.SQL('SELECT * FROM {}').format(sql.Identifier(table)))
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute("INSERT INTO research_disclosure(id,begins_at,ends_at,kind) VALUES(gen_random_uuid(),now(),now()+interval '1 day','development_catalog')")
            conn.execute('RESET ROLE')
            conn.execute(sql.SQL('GRANT INSERT ON research_disclosure TO {}').format(sql.Identifier(role)))
            conn.execute(sql.SQL('SET LOCAL ROLE {}').format(sql.Identifier(role)))
            with pytest.raises(psycopg.errors.RaiseException,match='Only the evaluator or owner'):
                with conn.transaction():conn.execute("INSERT INTO research_disclosure(id,begins_at,ends_at,kind,commitment_id) VALUES(gen_random_uuid(),now(),now()+interval '1 day','abandoned_finalist',gen_random_uuid())")
        finally:conn.rollback()


def test_dashboard_reservations_are_authenticated_and_cannot_qualify(client):
    assert client.get('/api/status').status_code==401
    login(client)
    data=client.get('/api/status').json()
    assert data['strategy_library']['finalists']==[] and data['strategy_library']['qualified']==0
    page=client.get('/research')
    assert 'Finalist reservations' in page.text and 'RESERVATION ONLY' in page.text
    assert data['control']['execution_mode']=='disabled' and float(data['control']['authorized_capital'])==0
