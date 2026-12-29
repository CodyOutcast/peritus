import copy
from datetime import datetime,timedelta,timezone
import subprocess

import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.db import make_pool
from peritus.operations import integrity,integrity_task
from peritus.research.job_fence import singleton,CAPTURE_CACHE_LOCK
from test_capture_boundary import ROLE,install_grants
from test_private_evaluation import add_native


@pytest.fixture
def audit_settings(settings):
    policy=copy.deepcopy(settings.policy);policy['collection']['local_disk_floor_bytes']=1024**2
    return settings.model_copy(update={'policy':policy})


@pytest.mark.asyncio
async def test_real_native_replay_is_bounded_private_deduplicated_and_recoverable(audit_settings,tmp_path):
    settings=audit_settings
    now=datetime.now(timezone.utc).replace(hour=12,minute=0,second=0,microsecond=0)-timedelta(days=1)
    await add_native(settings,{'begins_at':now})
    first=await integrity_task.inspect(settings)
    assert first['checked_this_run']==1 and not first['development_data_ready']
    day=next(d for d in first['days'] if d['date']==now.date().isoformat())
    assert day['audited']==day['passed']==1 and day['missing_minutes']==1439
    assert not day['archive_verified'] and not day['accepted']
    assert (await integrity_task.inspect(settings))['checked_this_run']==0
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM research_disclosure').fetchone()['n']==0
        assert conn.execute('SELECT count(*) AS n FROM research_run').fetchone()['n']==0
        assert conn.execute('SELECT count(*) AS n FROM collection_audit').fetchone()['n']==1
        assert conn.execute('SELECT outcome FROM collection_audit').fetchone()['outcome']=='passed'
        original=conn.execute("SELECT relative_path FROM artifact WHERE kind='raw_snapshot'").fetchone()['relative_path']
        utc_hash=conn.execute('SELECT collection_round_identity(round_id) AS hash FROM collection_audit').fetchone()['hash']
        conn.execute("SET LOCAL timezone='Asia/Shanghai'")
        assert conn.execute('SELECT collection_round_identity(round_id) AS hash FROM collection_audit').fetchone()['hash']==utc_hash
        audit=conn.execute('SELECT * FROM collection_audit').fetchone()
        for change in ({'input_hash':'c'*64},{'selected_observations':audit['selected_observations']+1}):
            candidate=audit|change
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():
                    conn.execute('''INSERT INTO collection_audit(round_id,auditor_hash,input_hash,outcome,observations,
                        selected_observations,invalid_selected,unreviewed_selected,missing_mark)
                        VALUES(%(round_id)s,%(auditor_hash)s,%(input_hash)s,%(outcome)s,%(observations)s,
                          %(selected_observations)s,%(invalid_selected)s,%(unreviewed_selected)s,%(missing_mark)s)''',candidate)
    # Restore actual audit evidence and prove repeated scheduling does not
    # export, recatalog or reinterpret an already checked original round.
    dump=tmp_path/'integrity.dump'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=20)
    (settings.data_dir/original).unlink()
    assert (await integrity_task.inspect(settings))['checked_this_run']==0
    # Initial audit + verified archive permits later exact hydration. Consumption
    # still rechecks every byte; audit does not invent a replacement cache.
    with psycopg.connect(settings.database_dsn) as conn:
        for statement in ('DELETE FROM collection_audit','TRUNCATE collection_audit',
            "UPDATE collection_audit SET outcome='passed'"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)


@pytest.mark.asyncio
async def test_corrupt_or_changed_provenance_is_never_usable_and_restore_retries_original(audit_settings,monkeypatch):
    settings=audit_settings;now=datetime.now(timezone.utc)-timedelta(days=1)
    now=now.replace(second=0,microsecond=0)
    await add_native(settings,{'begins_at':now})
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        artifact=conn.execute("SELECT * FROM artifact WHERE kind='raw_snapshot'").fetchone()
    path=settings.data_dir/artifact['relative_path'];original=path.read_bytes();path.write_bytes(b'corrupt fixture')
    first=await integrity_task.inspect(settings)
    row=next(d for d in first['days'] if d['date']==now.date().isoformat())
    assert row['integrity_failures']==1 and row['passed']==0 and not row['accepted']
    path.write_bytes(original)
    # Original retry time is respected; changed metadata causes a fresh audit
    # identity rather than rewriting the failed immutable diagnostic.
    assert (await integrity_task.inspect(settings))['checked_this_run']==0
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("UPDATE artifact SET row_count=row_count+1 WHERE kind='raw_snapshot'")
    assert (await integrity_task.inspect(settings))['checked_this_run']==1
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM collection_audit').fetchone()['n']==2
        conn.execute("UPDATE artifact SET row_count=row_count-1 WHERE kind='raw_snapshot'")
    recovered=await integrity_task.inspect(settings)
    assert recovered['checked_this_run']==1
    assert next(d for d in recovered['days'] if d['date']==now.date().isoformat())['passed']==1
    # Corrupt derived bytes cannot be admitted even when their metadata hash is
    # changed to match: the actual native/Parquet replay must still succeed.
    import hashlib
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        derived=conn.execute("SELECT * FROM artifact WHERE kind='pool_snapshots'").fetchone()
        bad=b'labeled invalid parquet'
        (settings.data_dir/derived['relative_path']).write_bytes(bad)
        conn.execute('UPDATE artifact SET sha256=%s,byte_size=%s WHERE id=%s',
            (hashlib.sha256(bad).hexdigest(),len(bad),derived['id']))
    damaged=await integrity_task.inspect(settings)
    assert damaged['checked_this_run']==1 and damaged['integrity_failure_rounds']==1


@pytest.mark.asyncio
async def test_resource_refusal_and_busy_worker_cannot_publish_false_readiness(audit_settings,monkeypatch):
    settings=audit_settings
    async with singleton(settings.database_dsn,key=CAPTURE_CACHE_LOCK):
        assert (await integrity_task.inspect(settings))['state']=='busy'
    def refused(*args):raise RuntimeError('Labeled resource pressure')
    monkeypatch.setattr(integrity_task,'check_resources',refused)
    with pytest.raises(RuntimeError):await integrity_task.inspect(settings)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute("SELECT state,details FROM service_status WHERE name='collection_integrity'").fetchone()
        assert row['state']=='unavailable' and row['details']['development_data_ready'] is False


@pytest.mark.asyncio
async def test_native_audit_refreshes_while_research_owns_its_serial_fence(audit_settings):
    settings=audit_settings
    await add_native(settings,{'begins_at':datetime.now(timezone.utc).replace(second=0,microsecond=0)-timedelta(minutes=5)})
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("INSERT INTO service_status(name,state,summary,updated_at) VALUES('collection_integrity','waiting','labeled stale audit',now()-interval '301 seconds')")
    async with singleton(settings.database_dsn) as research:
        assert research is not None
        report=await integrity_task.inspect(settings)
        assert report['checked_this_run']==1
        await research.check()
        # Existing research admission remains exclusive, independent of audit.
        async with singleton(settings.database_dsn) as other:assert other is None
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT updated_at>now()-interval '5 seconds' FROM service_status WHERE name='collection_integrity'").fetchone()==(True,)


@pytest.mark.asyncio
@pytest.mark.parametrize('pruned_kind',['raw_snapshot','pool_snapshots'])
async def test_archived_cache_does_not_starve_local_audits_or_create_corruption_verdicts(audit_settings,monkeypatch,pruned_kind):
    settings=audit_settings
    old=datetime.now(timezone.utc).replace(hour=12,minute=0,second=0,microsecond=0)-timedelta(days=2)
    await add_native(settings,{'begins_at':old})
    await add_native(settings,{'begins_at':old+timedelta(days=1)})
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        artifact=conn.execute('SELECT * FROM artifact WHERE kind=%s ORDER BY first_received LIMIT 1',(pruned_kind,)).fetchone()
        conn.execute("UPDATE artifact SET remote_key='peritus/'||relative_path,verified_remote_at=now(),local_pruned_at=now() WHERE id=%s",(artifact['id'],))
    path=settings.data_dir/artifact['relative_path'];original=path.read_bytes();path.unlink()
    monkeypatch.setattr(integrity,'BATCH',1)
    first=await integrity_task.inspect(settings)
    assert first['checked_this_run']==1 and first['integrity_failure_rounds']==0
    assert next(d for d in first['days'] if d['date']==old.date().isoformat())['audited']==0
    assert (await integrity_task.inspect(settings))['checked_this_run']==0
    path.write_bytes(original)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('UPDATE artifact SET local_pruned_at=NULL WHERE id=%s',(artifact['id'],))
    restored=await integrity_task.inspect(settings)
    assert restored['checked_this_run']==1 and restored['integrity_failure_rounds']==0
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT count(*),bool_and(outcome='passed') FROM collection_audit").fetchone()==(2,True)


@pytest.mark.asyncio
async def test_slow_catalog_read_keeps_fence_responsive_and_timeout_scoped(audit_settings,monkeypatch):
    """A whole-window read may outlast a fence probe without cancelling it."""
    real_records=integrity_task.records
    real_readiness=integrity.readiness
    checked=[]
    async def readiness(conn,version):
        assert (await (await conn.execute('SHOW statement_timeout')).fetchone())['statement_timeout']=='1min'
        assert (await (await conn.execute('SHOW transaction_read_only')).fetchone())['transaction_read_only']=='on'
        checked.append(True)
        return await real_readiness(conn,version)
    monkeypatch.setattr(integrity,'readiness',readiness)
    async def slow_records(conn,version):
        assert (await (await conn.execute('SHOW statement_timeout')).fetchone())['statement_timeout']=='30s'
        assert (await (await conn.execute('SHOW transaction_read_only')).fetchone())['transaction_read_only']=='on'
        await conn.execute('SELECT pg_sleep(2.5)')
        return await real_records(conn,version)
    monkeypatch.setattr(integrity_task,'records',slow_records)
    report=await integrity_task.inspect(audit_settings)
    assert checked==[True] and report['checked_this_run']==0 and not report['development_data_ready']
    async with make_pool(audit_settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert (await (await conn.execute('SHOW statement_timeout')).fetchone())['statement_timeout']=='5s'
            assert (await (await conn.execute('SHOW transaction_read_only')).fetchone())['transaction_read_only']=='off'


@pytest.mark.asyncio
async def test_catalog_query_failure_publishes_unavailable_without_new_audits(audit_settings,monkeypatch):
    async def failed(conn,version):
        await conn.execute("SET LOCAL statement_timeout='10ms'")
        await conn.execute('SELECT pg_sleep(0.1)')
    monkeypatch.setattr(integrity_task,'records',failed)
    with pytest.raises(psycopg.errors.QueryCanceled):
        await integrity_task.inspect(audit_settings)
    with psycopg.connect(audit_settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute("SELECT state,details FROM service_status WHERE name='collection_integrity'").fetchone()
        assert row['state']=='unavailable' and not row['details']['development_data_ready']
        assert conn.execute('SELECT count(*) AS n FROM collection_audit').fetchone()['n']==0


@pytest.mark.asyncio
async def test_actual_evaluator_grants_only_and_stale_column_grants_are_removed(audit_settings,monkeypatch):
    settings=audit_settings
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        install_grants(conn,'peritus_evaluator')
    connect=psycopg.AsyncConnection.connect
    async def restricted(*args,**kwargs):
        connection=await connect(*args,**kwargs)
        await connection.execute(f'SET ROLE {ROLE}');await connection.commit()
        return connection
    monkeypatch.setattr(psycopg.AsyncConnection,'connect',restricted)
    assert not (await integrity_task.inspect(settings))['development_data_ready']
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute(f'GRANT SELECT(input_hash),INSERT(round_id),UPDATE(outcome) ON collection_audit TO {ROLE}')
        install_grants(conn,'peritus_agent');conn.execute(f'SET LOCAL ROLE {ROLE}')
        for sql in ('SELECT * FROM collection_audit',"SELECT collection_round_identity('00000000-0000-0000-0000-000000000000')",
            'INSERT INTO collection_audit DEFAULT VALUES',"UPDATE collection_audit SET outcome='passed'"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(sql)


def seed_calendar(conn,begin,days,version):
    """Labeled SQL mechanics only: not real native data/profit acceptance."""
    conn.execute('''INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,first_received,remote_key,verified_remote_at)
        SELECT md5(t::text)::uuid,'raw_snapshot','fixture/'||t::text,repeat('0',64),0,1,t,'peritus/fixture/'||t::text,now()
        FROM generate_series(%s::timestamptz,%s::timestamptz-interval '1 minute',interval '1 minute') t''',
        (begin,begin+timedelta(days=days)))
    conn.execute('''INSERT INTO snapshot_round(id,due_at,decided_at,policy_version,selected_pools,candidate_count,refreshed_count)
        SELECT id,first_received,first_received,%s,'{}',0,0 FROM artifact''',('a'*64,))
    conn.execute('''INSERT INTO collection_audit(round_id,auditor_hash,input_hash,outcome,observations,
        selected_observations,invalid_selected,unreviewed_selected,missing_mark)
        SELECT id,%s,collection_round_identity(id),'passed',1,0,0,0,true FROM snapshot_round''',(version,))


@pytest.mark.asyncio
async def test_fourteen_actual_complete_days_gate_missing_minutes_archive_gap_and_provenance(settings):
    now=datetime.now(timezone.utc);end=now.replace(hour=0,minute=0,second=0,microsecond=0)
    begin=end-timedelta(days=14);version='b'*64
    with psycopg.connect(settings.database_dsn) as conn:
        seed_calendar(conn,begin,14,version)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            report=await integrity.readiness(conn,version,now)
            assert report['development_data_ready'] and len(report['development_dates'])==14
            assert report['development_begins_at']==begin.isoformat() and report['development_ends_at']==end.isoformat()
            assert report['research_enabled'] is False and report['trading_authorized'] is False
            # USD marks are context, not a native-SOL history requirement.
            assert all(d['missing_usd_marks']==1440 for d in report['days'][-14:])
            target=(await (await conn.execute('SELECT id FROM snapshot_round ORDER BY due_at LIMIT 1')).fetchone())['id']
            await conn.execute("UPDATE artifact SET remote_key='peritus/wrong-original' WHERE id=%s",(target,))
        async with pool.connection() as conn:
            assert not (await integrity.readiness(conn,version,now))['development_data_ready']
            await conn.execute("UPDATE artifact SET remote_key='peritus/'||relative_path WHERE id=%s",(target,))
            await conn.execute('UPDATE artifact SET verified_remote_at=NULL WHERE id=%s',(target,))
        async with pool.connection() as conn:
            report=await integrity.readiness(conn,version,now)
            assert not report['development_data_ready'] and 'archive_unverified' in report['days'][-14]['blockers']
            await conn.execute("UPDATE artifact SET verified_remote_at=now(),row_count=2 WHERE id=%s",(target,))
        async with pool.connection() as conn:
            report=await integrity.readiness(conn,version,now)
            assert not report['development_data_ready'] and report['days'][-14]['passed']==1439
            await conn.execute('UPDATE artifact SET row_count=1 WHERE id=%s',(target,))
            await conn.execute("INSERT INTO coverage_gap(source,started_at,ended_at,reason) VALUES('pumpportal',%s,%s,'labeled unresolved gap')",
                (begin+timedelta(hours=1),begin+timedelta(hours=2)))
        async with pool.connection() as conn:
            report=await integrity.readiness(conn,version,now)
            assert not report['development_data_ready'] and 'unrecovered_coverage_gap' in report['days'][-14]['blockers']
            await conn.execute('UPDATE coverage_gap SET recovered_at=now()')
            # Future data cannot fill a missing actual minute, and changing the
            # nominal number of elapsed days cannot repair one missing audit.
            await conn.execute('UPDATE snapshot_round SET due_at=due_at+interval \'30 seconds\' WHERE id=%s',(target,))
        async with pool.connection() as conn:
            report=await integrity.readiness(conn,version,now)
            assert not report['development_data_ready'] and 'missing_or_invalid_minutes' in report['days'][-14]['blockers']


def test_readiness_ui_uses_stored_evidence_and_cannot_promote_stale_data(client,settings,monkeypatch):
    from psycopg.types.json import Jsonb
    from test_auth import login
    def forbidden(*args,**kwargs):raise AssertionError('Page loads cannot audit native data')
    monkeypatch.setattr(integrity,'inspect',forbidden)
    monkeypatch.setattr(integrity_task,'inspect',forbidden)
    assert client.get('/api/status').status_code==401
    assert login(client).status_code==303
    assert client.get('/api/status').json()['data_readiness']['state']=='unavailable'
    today=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    dates=[(today-timedelta(days=i)).date().isoformat() for i in range(14,0,-1)]
    report={'accepted_dates':dates,'development_dates':dates,'days':[],
        'development_begins_at':(today-timedelta(days=14)).isoformat(),'development_ends_at':today.isoformat(),
        'auditor_hash':client.app.state.research_identities[1],
        'development_data_ready':True,'research_enabled':False,'trading_authorized':False}
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("INSERT INTO service_status(name,state,summary,details) VALUES('collection_integrity','ready','Labeled UI projection fixture',%s)",
            (Jsonb(report),))
    assert client.get('/api/status').json()['data_readiness']['development_data_ready'] is True
    assert dates[0] in client.get('/').text
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("UPDATE service_status SET details=jsonb_set(details,'{auditor_hash}',to_jsonb(repeat('0',64))) WHERE name='collection_integrity'")
    changed=client.get('/api/status').json()
    assert not changed['data_readiness']['development_data_ready']
    assert changed['lifecycle'][0]['state']=='research_paused'
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(report),))
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("UPDATE service_status SET state='waiting' WHERE name='collection_integrity'")
    assert not client.get('/api/status').json()['data_readiness']['development_data_ready']
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("UPDATE service_status SET state='ready' WHERE name='collection_integrity'")
        conn.execute("UPDATE service_status SET updated_at=now()-interval '301 seconds' WHERE name='collection_integrity'")
    stale=client.get('/api/status').json()['data_readiness']
    assert stale['stale'] and not stale['development_data_ready']
    assert stale['research_enabled'] is False and stale['trading_authorized'] is False


@pytest.mark.asyncio
async def test_private_integrity_does_not_disclose_reserved_validation_or_offer_it_as_development(settings):
    from test_private_evaluation import past_commitment
    from peritus.research.finalists import abandon
    facts=await past_commitment(settings,stage='validation',age_days=22)
    now=datetime.now(timezone.utc);end=now.replace(hour=0,minute=0,second=0,microsecond=0)
    version='b'*64
    with psycopg.connect(settings.database_dsn) as conn:
        seed_calendar(conn,end-timedelta(days=14),14,version)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            report=await integrity.readiness(conn,version,now)
            assert len(report['accepted_dates'])==14 and not report['development_data_ready']
            assert any('reserved_untouched_period' in day['development_blockers'] for day in report['days'])
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_disclosure')).fetchone())['n']==0
            await abandon(conn,facts['commitment_id'],stage='validation')
        async with pool.connection() as conn:
            report=await integrity.readiness(conn,version,now)
            assert report['development_data_ready'] and len(report['development_dates'])==14
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_disclosure')).fetchone())['n']==1
