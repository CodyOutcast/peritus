import asyncio
from contextlib import asynccontextmanager
from datetime import datetime,timedelta,timezone
import io
from pathlib import Path
import shutil
import subprocess
import threading
from types import SimpleNamespace

import psycopg
from psycopg.rows import dict_row
from pydantic import SecretStr
import pytest

from peritus.db import make_pool
from peritus.operations import cos,hydrate,job_archive
from peritus.research import jobs
from peritus.research.files import checksum
from test_capture_boundary import ROLE,install_grants
from test_research_jobs import queued,job_settings,forbidden,rows


@pytest.fixture
def archive_settings(job_settings):
    return job_settings.model_copy(update={'cos_bucket':'fixture','cos_region':'fixture',
        'cos_secret_id':SecretStr('fixture-only'),'cos_secret_key':SecretStr('fixture-only')})


class Store:
    def __init__(self):self.objects={};self.puts=[];self.fault=None;self.multipart=[]
    def put_object(self,**request):
        assert request['ServerSideEncryption']=='AES256'
        body=request['Body'];body=body.read() if hasattr(body,'read') else body
        self.objects[request['Key']]=body;self.puts.append(request['Key'])
    def upload_file(self,**request):
        assert request.pop('MAXThread')==1 and request.pop('PartSize')==8 and request.pop('EnableMD5') is True
        self.multipart.append(request['Key']);source=Path(request.pop('LocalFilePath'))
        self.put_object(Body=source.read_bytes(),**request)
    def get_object(self,**request):
        body=self.objects[request['Key']]
        if self.fault=='oversize':body+=b'overrun'
        if self.fault=='truncate':body=body[:-1]
        if self.fault=='checksum':body=b'x'*len(body)
        return {'Body':type('Body',(),{'get_raw_stream':lambda _:io.BytesIO(body)})()}


@pytest.fixture
def store(monkeypatch):
    value=Store();monkeypatch.setattr(cos,'client',lambda _:value);monkeypatch.setattr(hydrate,'client',lambda _:value)
    return value


def archives(settings):
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        return conn.execute('SELECT * FROM research_job_archive ORDER BY created_at,phase,name').fetchall()


@pytest.mark.asyncio
async def test_source_assignment_inputs_and_sealed_output_register_private_once_and_deduplicate_verified_objects(archive_settings,store):
    settings=archive_settings;identity,_,_=await queued(settings)
    assert len(archives(settings))==1 and archives(settings)[0]['phase']=='source'
    receipt=await jobs.work(settings,identity);evidence=archives(settings)
    assert len(evidence)==9 and {row['phase'] for row in evidence}=={'source','assignment','input','output'}
    for row in evidence:
        target=settings.data_dir/row['stage_path']
        assert checksum(target)==row['sha256'] and target.stat().st_mode&0o777==0o440
        assert target.parent.stat().st_mode&0o2777==0o2750
    async with make_pool(settings.database_dsn) as pool:
        assert await job_archive.archive_pending(pool,settings,20)==9
        assert await job_archive.archive_pending(pool,settings,20)==0
    assert len(store.puts)==len({row['sha256'] for row in evidence})
    assert all(row['verified_remote_at'] and row['remote_key']==job_archive.PREFIX+row['sha256'] for row in archives(settings))
    assert await jobs.work(settings,identity)==receipt and len(archives(settings))==9


@pytest.mark.asyncio
async def test_verified_shared_archive_registers_without_duplicate_transport(archive_settings,store,monkeypatch):
    from test_research_jobs import distinct_job
    settings=archive_settings;first,_,_=await queued(settings)
    await jobs.work(settings,first)
    async with make_pool(settings.database_dsn) as pool:
        assert await job_archive.archive_pending(pool,settings,20)==9
    old={r['sha256'] for r in archives(settings)}
    # Simulate retention of remote-verified transport bytes only.
    for row in archives(settings):
        (settings.data_dir/row['stage_path']).unlink(missing_ok=True)
    original=job_archive.stage
    def stage_new(settings,relative,identity):
        assert identity['sha256'] not in old, 'Shared verified content must not be recopied'
        return original(settings,relative,identity)
    monkeypatch.setattr(job_archive,'stage',stage_new)
    second=await distinct_job(settings)
    assert (await jobs.work(settings,second))['state']=='completed'
    shared=[r for r in archives(settings) if r['job_id']==second and r['sha256'] in old]
    assert shared and all(not (settings.data_dir/r['stage_path']).exists() for r in shared)
    async with make_pool(settings.database_dsn) as pool:
        await job_archive.archive_pending(pool,settings,20)
    assert all(r['verified_remote_at'] for r in archives(settings))


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['oversize','truncate','checksum'])
async def test_failed_readback_preserves_attempt_and_never_records_verification(archive_settings,store,fault):
    settings=archive_settings;await queued(settings);store.fault=fault
    async with make_pool(settings.database_dsn) as pool:
        with pytest.raises(ValueError,match='length|checksum'):await job_archive.archive_pending(pool,settings,1)
        row=archives(settings)[0]
        assert row['upload_attempts']==1 and row['verified_remote_at'] is None and row['remote_key'] is None
        store.fault=None;assert await job_archive.archive_pending(pool,settings,1)==1
    assert archives(settings)[0]['upload_attempts']==2


@pytest.mark.asyncio
async def test_cancelled_upload_joins_thread_keeps_unknown_attempt_and_releases_session_lock(archive_settings,store,monkeypatch):
    settings=archive_settings;await queued(settings);started=threading.Event();release=threading.Event();original=job_archive.upload
    def blocked(*args):
        started.set()
        if not release.wait(3):raise AssertionError('Upload release timed out')
        return original(*args)
    with monkeypatch.context() as patch:
        patch.setattr(job_archive,'upload',blocked)
        async with make_pool(settings.database_dsn) as pool:
            task=asyncio.create_task(job_archive.archive_pending(pool,settings,1))
            assert await asyncio.to_thread(started.wait,2)
            task.cancel();await asyncio.sleep(.01);assert not task.done();release.set()
            with pytest.raises(asyncio.CancelledError):await task
            assert archives(settings)[0]['upload_attempts']==1 and archives(settings)[0]['verified_remote_at'] is None
    async with make_pool(settings.database_dsn) as pool:assert await job_archive.archive_pending(pool,settings,1)==1


@pytest.mark.asyncio
async def test_db_and_total_private_file_loss_restore_exact_pending_result_without_compute(archive_settings,store,monkeypatch,tmp_path):
    settings=archive_settings;identity,_,_=await queued(settings)
    async def failed(*args):raise RuntimeError('Synthetic pending publication')
    with monkeypatch.context() as patch:
        patch.setattr(jobs,'publish',failed)
        with pytest.raises(RuntimeError):await jobs.work(settings,identity)
    async with make_pool(settings.database_dsn) as pool:assert await job_archive.archive_pending(pool,settings,20)==9
    original=rows(settings);dump=tmp_path/'job-archive.dump'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    for relative in ('research/jobs','research/requests','job-archive/objects'):
        shutil.rmtree(settings.data_dir/relative)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    fresh=settings.model_copy(update={'data_dir':tmp_path/'fresh'});fresh.data_dir.mkdir()
    research=fresh.data_dir/'research';research.mkdir();research.chmod(0o2750)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        for item in archives(settings):
            plan=job_archive.restore_plan(conn,identity,item['phase'],item['name'])
            anchor='research/requests' if item['phase']=='source' else 'research/jobs'
            assert hydrate.restore_file(fresh,plan,(anchor,),private=True,private_root=anchor)
            assert (fresh.data_dir/plan['relative_path']).stat().st_mode&0o077==0
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0];conn.execute(sql)
    assert research.stat().st_mode&0o2777==0o2750
    monkeypatch.setattr(jobs.run,'compute',forbidden);monkeypatch.setattr(jobs,'catalog',forbidden);monkeypatch.setattr(jobs,'audit_input',forbidden)
    result=await jobs.work(fresh,identity)
    assert result['state']=='completed' and rows(fresh)['research_run_job'][0]['attempt']==1
    assert rows(fresh)['research_job_assignment']==original['research_job_assignment'] and rows(fresh)['research_job_result']==original['research_job_result']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['missing_verification','corrupt_existing','wrong_remote','parent_symlink'])
async def test_restore_rejects_unverified_corrupt_or_escaping_source(archive_settings,store,tmp_path,fault):
    settings=archive_settings;identity,_,_=await queued(settings)
    async with make_pool(settings.database_dsn) as pool:
        if fault!='missing_verification':await job_archive.archive_pending(pool,settings,1)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        if fault=='missing_verification':
            with pytest.raises(ValueError,match='verified'):job_archive.restore_plan(conn,identity,'source','source.tar.gz')
            return
        plan=job_archive.restore_plan(conn,identity,'source','source.tar.gz')
    if fault=='corrupt_existing':
        target=settings.data_dir/plan['relative_path'];target.chmod(0o600);target.write_bytes(b'preserve corrupt original')
        with pytest.raises(ValueError,match='preserve'):hydrate.restore_file(settings,plan,('research/requests',),private=True,private_root='research/requests')
        assert target.read_bytes()==b'preserve corrupt original'
    elif fault=='wrong_remote':
        with psycopg.connect(settings.database_dsn) as conn:
            with pytest.raises((psycopg.errors.CheckViolation,psycopg.errors.RaiseException)):
                conn.execute('UPDATE research_job_archive SET remote_key=%s',(job_archive.PREFIX+'0'*64,))
    else:
        target=settings.data_dir/'research/requests';shutil.rmtree(target);outside=tmp_path/'outside';outside.mkdir();target.symlink_to(outside,target_is_directory=True)
        with pytest.raises(ValueError):hydrate.restore_file(settings,plan,('research/requests',),private=True,private_root='research/requests')


@pytest.mark.asyncio
async def test_verified_bulk_pruning_preserves_manifests_receipts_and_completed_lookup(archive_settings,store,monkeypatch):
    settings=archive_settings;identity,_,_=await queued(settings);receipt=await jobs.work(settings,identity)
    now=datetime.now(timezone.utc)+timedelta(days=40)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert await job_archive.prune(conn,settings,now)==0
        assert await job_archive.archive_pending(pool,settings,20)==9
        async with pool.connection() as conn:assert await job_archive.prune(conn,settings,now)>2
    evidence=archives(settings)
    for row in evidence:
        if row['phase']=='input' and row['name']=='rounds.jsonl.gz' or row['phase']=='output' and row['name']=='decisions.jsonl.gz':
            assert row['original_pruned_at'] and not (settings.data_dir/row['relative_path']).exists()
        else:assert (settings.data_dir/row['relative_path']).exists()
    monkeypatch.setattr(jobs.run,'compute',forbidden);monkeypatch.setattr(jobs,'audit_input',forbidden)
    assert await jobs.work(settings,identity)==receipt


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_check'])
def test_private_archive_metadata_denies_stale_table_and_column_grants(settings,identity):
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            conn.execute(f'GRANT ALL ON research_job_archive TO {ROLE}')
            conn.execute(f'GRANT SELECT(relative_path),UPDATE(sha256) ON research_job_archive TO {ROLE}')
            install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
            for query in ('SELECT relative_path FROM research_job_archive','INSERT INTO research_job_archive DEFAULT VALUES',
                'UPDATE research_job_archive SET sha256=sha256'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(query)
        finally:conn.rollback()


def test_root_job_hydration_refuses_before_loading_any_credentials(monkeypatch):
    monkeypatch.setattr(hydrate.os,'geteuid',lambda:1000);monkeypatch.setattr(hydrate,'load_settings',forbidden)
    with pytest.raises(PermissionError):hydrate.hydrate_job('not-used','source','source.tar.gz')
    compile(hydrate.DB_CODE,'hydration-helper','exec')


@pytest.mark.asyncio
async def test_collector_can_verify_delivery_but_cannot_read_private_evidence_or_change_identity(archive_settings,store):
    settings=archive_settings;await queued(settings)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        install_grants(conn,'peritus_collector');conn.execute(f'SET LOCAL ROLE {ROLE}')
        for statement in ('SELECT * FROM research_job_assignment','SELECT * FROM research_job_result',
            'INSERT INTO research_job_archive DEFAULT VALUES','UPDATE research_job_archive SET sha256=sha256'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(statement)
    async with make_pool(settings.database_dsn) as pool:
        class Collector:
            @asynccontextmanager
            async def connection(self):
                async with pool.connection() as conn:
                    await conn.execute(f'SET ROLE {ROLE}');await conn.commit()
                    try:yield conn
                    finally:await conn.rollback();await conn.execute('RESET ROLE');await conn.commit()
        assert await job_archive.archive_pending(Collector(),settings,1)==1
    assert archives(settings)[0]['verified_remote_at']


@pytest.mark.asyncio
async def test_global_archive_keeps_bounded_private_job_progress(archive_settings,store):
    settings=archive_settings;await queued(settings)
    async with make_pool(settings.database_dsn) as pool:assert await cos.archive_pending(pool,settings,1)==1
    assert archives(settings)[0]['verified_remote_at']


def test_large_file_uses_bounded_single_worker_multipart_and_full_length_readback(settings,store):
    original=settings.data_dir/'large.jsonl.gz';original.write_bytes(b'bounded-part-test'*(600000))
    identity={'sha256':checksum(original),'byte_size':original.stat().st_size}
    job_archive.stage(settings,'large.jsonl.gz',identity)
    row=identity|{'stage_path':'job-archive/objects/'+identity['sha256']}
    job_archive.upload(settings,row)
    assert store.multipart==[job_archive.PREFIX+identity['sha256']]
    assert store.objects[store.multipart[0]]==original.read_bytes()


@pytest.mark.asyncio
async def test_input_growth_stops_before_three_copy_budget_is_exhausted_and_never_accepts_partial_dataset(archive_settings,monkeypatch):
    settings=archive_settings;identity,_,_=await queued(settings);audit=jobs.audit_input
    def limited(*args):
        with monkeypatch.context() as patch:
            available=settings.policy['collection']['local_disk_floor_bytes']+jobs.PACKET_HEADROOM+3*1024**2
            patch.setattr(jobs.shutil,'disk_usage',lambda _:SimpleNamespace(free=available))
            def growing(root,records,gaps,directory,decoder,source_hash,**kwargs):
                (directory/'rounds.jsonl.gz').write_bytes(b'x'*(2*1024**2))
                kwargs['progress'](1)
                raise AssertionError('Oversized partial input must stop before acceptance')
            patch.setattr(jobs,'freeze',growing)
            return audit(*args)
    with monkeypatch.context() as patch:
        patch.setattr(jobs,'audit_input',limited)
        wait=await jobs.work(settings,identity)
    assert wait['state']=='waiting' and wait['reason']=='original_input_build_headroom_unavailable'
    stored=rows(settings)
    assert not stored['research_job_assignment'] and not stored['research_run']
    assert stored['research_run_job'][0]['attempt']==0 and len(archives(settings))==1
    root=settings.data_dir/'research/jobs'/str(identity)
    assert not (root/'input').exists() and not list(root.glob('.input-*'))
    original=(root/'catalog.json').read_bytes()
    monkeypatch.setattr(jobs,'catalog',forbidden)
    assert (await jobs.work(settings,identity))['state']=='completed'
    assert rows(settings)['research_run_job'][0]['attempt']==1
    assert (root/'catalog.json').read_bytes()==original
    assert len(rows(settings)['research_job_assignment'][0]['catalog']['records'])==1
