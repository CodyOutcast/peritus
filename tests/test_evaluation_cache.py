"""Released evidence survives eviction and DB/cache loss without new computation."""
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.db import make_pool
from peritus.operations import cos,hydrate
from peritus.operations.evaluation_cache import BULK,restore_plan
from peritus.operations.maintenance import evaluation_cache
from test_private_evaluation import private_settings,past_commitment,evaluate,coordinator,add_native


class MemoryArchive:
    def __init__(self):self.objects={}
    def put(self,settings,key,path,expected):
        body=path.read_bytes();assert hashlib.sha256(body).hexdigest()==expected
        self.objects[key]=body
    def get_object(self,*,Bucket,Key):
        return {'Body':type('Body',(),{'get_raw_stream':lambda _:io.BytesIO(self.objects[Key])})()}


async def prepare(settings,monkeypatch,*,archive=True):
    facts=await past_commitment(settings);result=await evaluate(settings,facts['commitment_id'])
    store=MemoryArchive();monkeypatch.setattr(cos,'put_file_verified',store.put)
    monkeypatch.setattr(hydrate,'client',lambda _:store)
    async with make_pool(settings.database_dsn) as pool:
        if archive:assert await cos.archive_evaluations(pool,settings,20)==8
        async with pool.connection() as conn:
            run=await (await conn.execute('SELECT * FROM evaluation_run')).fetchone()
            attempt=await (await conn.execute('SELECT * FROM evaluation_attempt')).fetchone()
    return facts,result,store,run,attempt


def bulk_paths(settings,run,attempt):
    base=settings.data_dir/run['relative_path']
    return [settings.data_dir/f"research/evaluations/{run['id']}/{name}" for name in BULK]+[
        base/'input/rounds.jsonl.gz',base/f"attempts/{attempt['ordinal']}/output/decisions.jsonl.gz"]


async def retain(settings,now=None):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            await conn.execute('SELECT pg_advisory_xact_lock(71933506)')
            return await evaluation_cache(conn,settings,now or datetime.now(timezone.utc)+timedelta(days=40))


def forbidden_compute(*_,**__):raise AssertionError('An already completed result must never recompute')


@pytest.mark.asyncio
async def test_entire_archive_required_then_bulk_eviction_preserves_small_evidence_and_deduplicates(private_settings,monkeypatch):
    settings=private_settings
    facts,result,store,run,attempt=await prepare(settings,monkeypatch,archive=False)
    paths=bulk_paths(settings,run,attempt)
    assert await retain(settings)==0 and all(path.is_file() for path in paths)
    async with make_pool(settings.database_dsn) as pool:
        assert await cos.archive_evaluations(pool,settings,7)==7
        assert await retain(settings)==0 and all(path.is_file() for path in paths)
        assert await cos.archive_evaluations(pool,settings,7)==1
    assert await retain(settings)==4 and all(not path.exists() for path in paths)
    assert await retain(settings)==0
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        artifacts=conn.execute('SELECT * FROM evaluation_artifact').fetchall()
        assert len(artifacts)==8
        assert all(a['local_pruned_at'] and a['private_pruned_at'] for a in artifacts if a['name'] in BULK)
        assert all((settings.data_dir/a['relative_path']).is_file() for a in artifacts if a['name'] not in BULK)
        assert conn.execute('SELECT * FROM evaluation_run').fetchone()==run
        assert conn.execute('SELECT * FROM evaluation_attempt').fetchone()==attempt
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==3
    monkeypatch.setattr(coordinator,'compute',forbidden_compute)
    repeated=await evaluate(settings,facts['commitment_id'])
    assert repeated==result|{'deduplicated':True}
    # Intentional bulk absence is different from lost/corrupt small evidence.
    report=settings.data_dir/f"research/evaluations/{run['id']}/report.json"
    report.unlink()
    with pytest.raises(ValueError,match='hydration'):await evaluate(settings,facts['commitment_id'])
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        plan=restore_plan(conn,run['id'],'report.json')
    assert hydrate.restore_file(settings,plan,('research/evaluations',))
    assert (await evaluate(settings,facts['commitment_id']))['deduplicated']


@pytest.mark.asyncio
async def test_delivery_pending_private_packet_stays_pinned_until_original_result_publishes(private_settings,monkeypatch):
    settings=private_settings;facts=await past_commitment(settings)
    copy=coordinator.shutil.copyfile
    def fail_publication(source,target,*args,**kwargs):
        if '.publish-' in str(target):raise OSError('synthetic publication failure')
        return copy(source,target,*args,**kwargs)
    monkeypatch.setattr(coordinator.shutil,'copyfile',fail_publication)
    with pytest.raises(OSError,match='publication failure'):await evaluate(settings,facts['commitment_id'])
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        run=conn.execute('SELECT * FROM evaluation_run').fetchone()
        attempt=conn.execute('SELECT * FROM evaluation_attempt').fetchone()
        assert attempt['state']=='completed'
        assert conn.execute('SELECT count(*) AS n FROM evaluation_release').fetchone()['n']==1
        assert conn.execute('SELECT count(*) AS n FROM evaluation_artifact').fetchone()['n']==0
    assert await retain(settings)==0
    assert all(path.is_file() for path in bulk_paths(settings,run,attempt)[2:])
    monkeypatch.setattr(coordinator.shutil,'copyfile',copy)
    monkeypatch.setattr(coordinator,'compute',forbidden_compute)
    assert (await evaluate(settings,facts['commitment_id']))['deduplicated']


@pytest.mark.asyncio
@pytest.mark.parametrize('recovery',['missing','changed_audit','corrupt_survivor'])
async def test_unfinished_retry_reconstructs_only_exact_frozen_inputs_without_recataloging(private_settings,monkeypatch,recovery):
    settings=private_settings;facts=await past_commitment(settings);await add_native(settings,facts)
    original=coordinator.compute
    async def failure(*_,**__):raise RuntimeError('synthetic pre-result failure')
    monkeypatch.setattr(coordinator,'compute',failure)
    with pytest.raises(RuntimeError,match='pre-result'):await evaluate(settings,facts['commitment_id'])
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        run=conn.execute('SELECT * FROM evaluation_run').fetchone()
        conn.execute("UPDATE snapshot_round SET selected_pools=ARRAY['later_improvement_must_not_enter']")
    inputs=settings.data_dir/run['relative_path']/'input'
    original_bytes=(inputs/'rounds.jsonl.gz').read_bytes();(inputs/'rounds.jsonl.gz').unlink()
    if recovery=='changed_audit':
        freeze=coordinator.freeze_period
        def changed(*args,**kwargs):
            result=freeze(*args,**kwargs)
            (args[5]/'rounds.jsonl.gz').write_bytes(b'changed hypothetical auditor')
            return result
        monkeypatch.setattr(coordinator,'freeze_period',changed)
    elif recovery=='corrupt_survivor':(inputs/'manifest.json').write_bytes(b'corrupt existing evidence')
    monkeypatch.setattr(coordinator,'compute',original if recovery=='missing' else forbidden_compute)
    if recovery=='missing':
        assert (await evaluate(settings,facts['commitment_id']))['outcome']=='insufficient_evidence'
        assert (inputs/'rounds.jsonl.gz').read_bytes()==original_bytes
    else:
        with pytest.raises(ValueError,match='artifact changed|integrity'):await evaluate(settings,facts['commitment_id'])
        assert not (inputs/'rounds.jsonl.gz').exists()
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT * FROM evaluation_run').fetchone()==run
        states=[r['state'] for r in conn.execute('SELECT state FROM evaluation_attempt ORDER BY ordinal').fetchall()]
        assert states==['technical_failure','completed' if recovery=='missing' else 'technical_failure']


@pytest.mark.asyncio
async def test_cache_integrity_checked_before_any_packet_deletion_and_pins_and_batch_bound_work(private_settings,monkeypatch):
    settings=private_settings
    facts,result,store,run,attempt=await prepare(settings,monkeypatch)
    paths=bulk_paths(settings,run,attempt);saved=paths[-1].read_bytes();paths[-1].write_bytes(b'corrupt')
    with pytest.raises(ValueError,match='integrity'):await retain(settings)
    assert all(path.exists() for path in paths)
    paths[-1].write_bytes(saved)
    future=datetime.now(timezone.utc)+timedelta(days=40)
    os.utime(paths[0],(future.timestamp(),future.timestamp()))
    assert await retain(settings,future)==3 and paths[0].exists()
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute("SELECT * FROM evaluation_artifact WHERE name='rounds.jsonl.gz'").fetchone()
        assert row['local_pruned_at'] is None and row['private_pruned_at']
    assert await retain(settings,future+timedelta(days=2))==1
    # Hydration restores bytes and clears only the selected presence flag.
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        for private in (False,True):
            plan=restore_plan(conn,run['id'],'rounds.jsonl.gz',private)
            assert hydrate.restore_file(settings,plan,('evaluation/runs',) if private else ('research/evaluations',),private=private)
            column='private_pruned_at' if private else 'local_pruned_at'
            conn.execute(f"UPDATE evaluation_artifact SET {column}=NULL WHERE name='rounds.jsonl.gz'")
    bounded=settings.model_copy(deep=True);bounded.policy['storage']['prune_batch_files']=1
    assert await retain(bounded,future)==1
    assert await retain(bounded,future)==1


@pytest.mark.asyncio
async def test_hydration_requires_registered_archive_canonical_paths_and_private_modes(private_settings,monkeypatch,tmp_path):
    settings=private_settings
    facts,result,store,run,attempt=await prepare(settings,monkeypatch,archive=False)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        with pytest.raises(ValueError,match='verified archive'):restore_plan(conn,run['id'],'report.json')
        with pytest.raises(ValueError):restore_plan(conn,uuid.uuid4(),'report.json')
        with pytest.raises(ValueError):restore_plan(conn,run['id'],'../../secret')
    async with make_pool(settings.database_dsn) as pool:await cos.archive_evaluations(pool,settings,20)
    fresh=settings.model_copy(update={'data_dir':tmp_path/'empty_host'});fresh.data_dir.mkdir()
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        plan=restore_plan(conn,run['id'],'report.json',True)
        assert plan['relative_path']==f"evaluation/runs/{run['id']}/attempts/1/output/report.json"
        assert hydrate.restore_file(fresh,plan,('evaluation/runs',),private=True)
        path=fresh.data_dir/plan['relative_path']
        assert path.stat().st_mode&0o777==0o400
        assert all(parent.stat().st_mode&0o077==0 for parent in path.parents if parent!=fresh.data_dir and parent.is_relative_to(fresh.data_dir))
        public=restore_plan(conn,run['id'],'report.json')
        assert hydrate.restore_file(fresh,public,('research/evaluations',))
        assert (fresh.data_dir/public['relative_path']).read_bytes()==path.read_bytes()
        # A registered object must match the permanent identity, not an arbitrary
        # key whose verification timestamp happens to be present.
        conn.execute("UPDATE evaluation_artifact SET remote_key='peritus/wrong' WHERE name='report.json'")
        with pytest.raises(ValueError,match='verified archive'):restore_plan(conn,run['id'],'report.json')
        conn.rollback()
    alias=fresh.data_dir/'evaluation/alias';alias.symlink_to(fresh.data_dir/'research',target_is_directory=True)
    with pytest.raises(ValueError,match='symlink|escapes'):
        hydrate.restore_file(fresh,plan|{'relative_path':'evaluation/alias/new.json'},('evaluation/runs',),private=True)


@pytest.mark.asyncio
async def test_verified_db_dump_and_archived_files_restore_released_identity_without_recompute(private_settings,monkeypatch,tmp_path):
    settings=private_settings
    facts,result,store,run,attempt=await prepare(settings,monkeypatch)
    assert await retain(settings)==4
    dump=tmp_path/'released.dump'
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'  # Only authorized destructive DB.
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],check=True,capture_output=True,timeout=20)
    digest=hashlib.sha256(dump.read_bytes()).hexdigest()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    assert hashlib.sha256(dump.read_bytes()).hexdigest()==digest
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],check=True,capture_output=True,timeout=20)
    fresh=settings.model_copy(update={'data_dir':tmp_path/'replacement_host'});fresh.data_dir.mkdir()
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        # Exercise the actual prepared operator restore assertions too.
        restore_sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0]
        conn.execute(restore_sql)
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():
                conn.execute('ALTER TABLE evaluation_attempt DISABLE TRIGGER evaluation_attempt_guard')
                conn.execute(restore_sql)
        assert conn.execute('SELECT * FROM evaluation_run').fetchone()==run
        assert conn.execute('SELECT * FROM evaluation_attempt').fetchone()==attempt
        assert conn.execute("SELECT count(*) AS n FROM research_disclosure WHERE kind='released_evaluation'").fetchone()['n']==1
        assert conn.execute("SELECT authorized_capital,execution_mode FROM control").fetchone()=={'authorized_capital':0,'execution_mode':'disabled'}
        artifacts=conn.execute('SELECT name FROM evaluation_artifact ORDER BY name').fetchall()
        for private in (False,True):
            for artifact in artifacts:
                plan=restore_plan(conn,run['id'],artifact['name'],private)
                assert hydrate.restore_file(fresh,plan,('evaluation/runs',) if private else ('research/evaluations',),private=private)
                column='private_pruned_at' if private else 'local_pruned_at'
                conn.execute(f'UPDATE evaluation_artifact SET {column}=NULL WHERE run_id=%s AND name=%s',(run['id'],artifact['name']))
    monkeypatch.setattr(coordinator,'compute',forbidden_compute)
    repeated=await evaluate(fresh,facts['commitment_id'])
    assert repeated==result|{'deduplicated':True}
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM evaluation_attempt').fetchone()['n']==1
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==3
        with pytest.raises(psycopg.errors.RaiseException,match='immutable'):
            with conn.transaction():conn.execute("UPDATE evaluation_artifact SET sha256=repeat('0',64)")
        with pytest.raises(psycopg.errors.RaiseException):
            with conn.transaction():conn.execute('DELETE FROM evaluation_release')


def test_hydration_child_holds_research_lock_until_parent_finishes(database):
    # Execute the actual helper protocol against peritus_test, as this test's
    # owner. Never spawn runuser/postgres or connect to production in tests.
    with psycopg.connect(database) as conn:assert conn.info.dbname=='peritus_test'
    code=hydrate.DB_CODE.replace(repr('dbname=peritus user=postgres host=/var/run/postgresql'),repr(database))
    child=subprocess.Popen([sys.executable,'-c',code],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        assert json.loads(child.stdout.readline())=={'locked':True}
        with psycopg.connect(database) as conn:
            assert conn.execute('SELECT pg_try_advisory_lock(71933506)').fetchone()==(False,)
        child.stdin.write(json.dumps({'id':str(uuid.uuid4()),'name':None,'action':'lookup'})+'\n');child.stdin.flush()
        assert json.loads(child.stdout.readline()) is None
        child.stdin.close();assert child.wait(timeout=5)==0
        with psycopg.connect(database) as conn:
            assert conn.execute('SELECT pg_try_advisory_lock(71933506)').fetchone()==(True,)
    finally:
        if child.poll() is None:child.kill();child.wait(timeout=5)
        child.stdout.close();child.stderr.close()


def test_recovered_private_directory_rejects_aliases_and_seals_all_new_parents(tmp_path):
    root=tmp_path/'empty';root.mkdir()
    directory=coordinator.private_directory(root,'evaluation/runs/fixture')
    assert all(p.stat().st_mode&0o077==0 for p in (directory,*directory.parents)
        if p!=root and p.is_relative_to(root))
    directory.rmdir();directory.symlink_to(root/'evaluation/runs',target_is_directory=True)
    with pytest.raises(ValueError,match='symlink|escapes'):
        coordinator.private_directory(root,'evaluation/runs/fixture')


def test_root_hydration_marks_presence_only_after_verified_transfer(settings,monkeypatch):
    body=b'archived';key='peritus/research/objects/'+hashlib.sha256(body).hexdigest();store=MemoryArchive();store.objects[key]=body
    row={'sha256':hashlib.sha256(body).hexdigest(),'byte_size':len(body),'remote_key':key,
        'verified_remote_at':datetime.now(timezone.utc),'relative_path':'research/evaluations/fixture/report.json'}
    events=[]
    @contextmanager
    def session():
        events.append('lock')
        def request(identity,name,action,**kwargs):events.append(action);return row
        try:yield request
        finally:events.append('unlock')
    monkeypatch.setattr(hydrate,'database_session',session);monkeypatch.setattr(hydrate.os,'geteuid',lambda:0)
    monkeypatch.setattr(hydrate,'load_settings',lambda _:settings);monkeypatch.setattr(hydrate,'client',lambda _:store)
    monkeypatch.setattr(hydrate.pwd,'getpwnam',lambda _:type('User',(),{'pw_uid':os.getuid()})())
    monkeypatch.setattr(hydrate.grp,'getgrnam',lambda _:type('Group',(),{'gr_gid':os.getgid()})())
    result=hydrate.hydrate(uuid.uuid4(),'report.json',evaluation=True)
    assert result['restored'] and events==['lock','lookup','restored','unlock']
    (settings.data_dir/row['relative_path']).chmod(0o600)
    (settings.data_dir/row['relative_path']).write_bytes(b'broken')
    events.clear()
    with pytest.raises(ValueError,match='preserve'):hydrate.hydrate(uuid.uuid4(),'report.json',evaluation=True)
    assert events==['lock','lookup','unlock']


@pytest.mark.parametrize('size_change',[-1,1])
def test_remote_length_mismatch_leaves_no_published_copy_or_partial(settings,monkeypatch,size_change):
    body=b'archived';key='peritus/research/objects/'+hashlib.sha256(body).hexdigest();store=MemoryArchive();store.objects[key]=body
    row={'sha256':hashlib.sha256(body).hexdigest(),'byte_size':len(body)+size_change,'remote_key':key,
        'verified_remote_at':datetime.now(timezone.utc),'relative_path':'evaluation/runs/fixture/input/rounds.jsonl.gz'}
    monkeypatch.setattr(hydrate,'client',lambda _:store)
    with pytest.raises(ValueError,match='length'):hydrate.restore_file(settings,row,('evaluation/runs',),private=True)
    path=settings.data_dir/row['relative_path']
    assert not path.exists() and not list(path.parent.glob('.hydrate-*'))
