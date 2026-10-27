"""Trusted, manual supplied-export publication. No vendor or model requests."""
import asyncio
from datetime import datetime,timezone
import hashlib
import os
from pathlib import Path
import shutil
import signal
import threading
import time
import uuid

from psycopg.types.json import Jsonb

from peritus.operations import job_archive
from peritus.operations.boundary import check as check_boundary
from peritus.operations.evaluation_cache import cache_path,verify_copy
from peritus.research import historical,run
from peritus.research.evaluate import durable,fsync_dir
from peritus.research.files import canonical,checksum,write_json
from peritus.research.finalists import disclose
from peritus.research.job_fence import singleton
from peritus.research.jobs import read_json
from peritus.research.sandbox import command

FILES=('export.tar.gz','request.json','source.tar.gz','manifest.json','acceptance.json','rounds.jsonl.gz')


def directory(settings,export_hash):
    if not historical.HASH.fullmatch(export_hash):raise ValueError('Invalid export checksum')
    return cache_path(settings.data_dir,'evaluation/history/'+export_hash,('evaluation/history',))


def identity(path):return {'sha256':checksum(path),'byte_size':path.stat().st_size}


def verify_publication(row):
    report=row['report'];provided=report.get('supplied_history',{})
    if (set(row['files'])!=set(FILES) or report.get('scope')!='supplied_exposed_development'
        or any(report.get(k) is not False for k in ('capture_seven_day_gate','native_sol_seven_day_gate','execution_ready','qualification_eligible','trading_authorized'))
        or provided.get('version')!=historical.VERSION or provided.get('export_sha256')!=row['export_hash']
        or provided.get('provenance',{}).get('license_sha256')!=row['license_hash']
        or provided.get('provenance',{}).get('chain_evidence_review_sha256')!=row['chain_review_hash']
        or row['files']['export.tar.gz']['sha256']!=row['export_hash']
        or row['files']['source.tar.gz']['sha256']!=row['source_hash']
        or row['files']['acceptance.json']['sha256']!=hashlib.sha256(canonical(report)+b'\n').hexdigest()):
        raise ValueError('Original historical acceptance identity or scope changed')
    for name,metadata in row['files'].items():
        maximum=128*1024**2 if name=='manifest.json' else 32*1024**2 if name in ('request.json','source.tar.gz','acceptance.json') else historical.MAX_COMPRESSED
        if (set(metadata)!={'sha256','byte_size'} or not historical.HASH.fullmatch(metadata['sha256'])
            or type(metadata['byte_size']) is not int or not 1<=metadata['byte_size']<=maximum):
            raise ValueError('Original historical file identity rejected')


async def delivery(conn,settings,row):
    verify_publication(row);base=directory(settings,row['export_hash'])
    for name,metadata in row['files'].items():
        relative=str((base/name).relative_to(settings.data_dir))
        prior=await (await conn.execute('SELECT * FROM historical_artifact WHERE export_hash=%s AND name=%s',(row['export_hash'],name))).fetchone()
        if prior:
            if prior['relative_path']!=relative or any(prior[k]!=metadata[k] for k in ('sha256','byte_size')):
                raise ValueError('Historical delivery differs from original packet')
            if (base/name).exists() or (base/name).is_symlink():verify_copy(settings.data_dir,relative,metadata,('evaluation/history',))
            elif prior['verified_remote_at'] is None or prior['remote_key']!=job_archive.PREFIX+metadata['sha256']:
                raise ValueError('Original historical bytes missing without verified archive')
            continue
        verify_copy(settings.data_dir,relative,metadata,('evaluation/history',))
        run.check_resources(settings)
        if shutil.disk_usage(settings.data_dir).free<settings.policy['collection']['local_disk_floor_bytes']+metadata['byte_size']:
            raise RuntimeError('Historical transport waits for protected disk headroom')
        task=asyncio.create_task(asyncio.to_thread(job_archive.stage,settings,relative,metadata))
        try:await asyncio.shield(task)
        finally:
            while not task.done():
                try:await asyncio.shield(task)
                except asyncio.CancelledError:continue
                except Exception:break
            if not task.cancelled():task.exception()
        await conn.execute('''INSERT INTO historical_artifact(export_hash,name,sha256,byte_size,relative_path,stage_path)
            VALUES(%s,%s,%s,%s,%s,%s)''',(row['export_hash'],name,metadata['sha256'],metadata['byte_size'],relative,'job-archive/objects/'+metadata['sha256']))


def copy_original(source,target,expected,settings,stopped):
    source=Path(source)
    if source.is_symlink() or not source.is_file() or not 1<=source.stat().st_size<=historical.MAX_COMPRESSED:
        raise ValueError('Supplied export path or size rejected')
    size=0;digest=hashlib.sha256();deadline=time.monotonic()+600
    with source.open('rb') as original,target.open('xb') as output:
        while chunk:=original.read(1024**2):
            if stopped.is_set() or time.monotonic()>deadline:raise RuntimeError('Supplied copy interrupted or timed out')
            run.check_resources(settings)
            size+=len(chunk)
            if size>historical.MAX_COMPRESSED:raise ValueError('Growing supplied export refused')
            digest.update(chunk);output.write(chunk)
        output.flush();os.fsync(output.fileno())
    if digest.hexdigest()!=expected:raise ValueError('Supplied export checksum differs from accepted original')


async def joined_thread(function,*args,stopped=None,**kwargs):
    task=asyncio.create_task(asyncio.to_thread(function,*args,**kwargs))
    try:return await asyncio.shield(task)
    except BaseException:
        if stopped:stopped.set()
        raise
    finally:
        while not task.done():
            try:await asyncio.shield(task)
            except asyncio.CancelledError:continue
            except Exception:break
        if not task.cancelled():task.exception()


async def admission(guard,settings):
    run.check_resources(settings)
    row=await (await guard.execute('''SELECT c.research_running,s.state,s.updated_at FROM control c
        LEFT JOIN service_status s ON s.name='snapshot_collector' WHERE c.singleton''')).fetchone()
    if (not row or row['research_running'] is not True or row['state']!='observing'
        or row['updated_at'] is None or (datetime.now(timezone.utc)-row['updated_at']).total_seconds()>150):
        raise RuntimeError('Supplied export waits for enabled research and healthy collection')


async def wait_worker(task,guard,settings):
    while True:
        done,_=await asyncio.wait({task},timeout=2)
        await admission(guard,settings)
        if done:return task.result()


async def accept(pool,settings,source,export_hash,license_hash,chain_review_hash):
    """Requires deliberate hashes, evaluator boundary and research control.

    Existing receipts are recovered before parsing the caller's copy, checking
    current code or computing again. Missing verified copies need hydration.
    """
    base=directory(settings,export_hash)
    async with singleton(settings.database_dsn) as guard:
        if guard is None:return {'state':'waiting','reason':'research_or_retention_active','trading_authorized':False}
        conn=guard.connection
        row=await (await guard.execute('SELECT * FROM historical_export WHERE export_hash=%s',(export_hash,))).fetchone()
        if row:
            if (row['license_hash'],row['chain_review_hash'])!=(license_hash,chain_review_hash):raise ValueError('Original export approvals changed')
            await delivery(conn,settings,row)
            return result(row,True)
        if check_boundary(settings)['state']!='passed':raise RuntimeError('Supplied export requires evaluator boundary preflight')
        control=await (await guard.execute('SELECT research_running FROM control WHERE singleton')).fetchone()
        if not control or control['research_running'] is not True:raise RuntimeError('Supplied export requires deliberate research enablement')
        await admission(guard,settings)
        # Protect enough space for one bounded output and durable original;
        # worker and transport perform their own continuing admission checks.
        size=Path(source).stat().st_size
        if shutil.disk_usage(settings.data_dir).free<settings.policy['collection']['local_disk_floor_bytes']+size+historical.MAX_COMPRESSED:
            raise RuntimeError('Supplied export waits for protected disk headroom')
        # Staging is private and never merges with an earlier failed attempt.
        parent=base.parent
        missing=[p for p in (parent,*parent.parents) if p!=settings.data_dir and p.is_relative_to(settings.data_dir) and not p.exists()]
        for path in reversed(missing):path.mkdir(mode=0o700);fsync_dir(path.parent)
        staging=parent/('.staging-'+uuid.uuid4().hex);staging.mkdir(mode=0o700)
        worker=staging/'input';output=staging/'output';worker.mkdir(mode=0o700);output.mkdir(mode=0o700)
        stopped=threading.Event()
        await joined_thread(copy_original,source,worker/'export.tar.gz',export_hash,settings,stopped,stopped=stopped)
        now=datetime.now(timezone.utc)
        value=await joined_thread(historical.header,worker/'export.tar.gz',now=now,license_hash=license_hash,chain_review_hash=chain_review_hash)
        # The existing disclosure guard rejects reserved validation/shadow;
        # a failed audit cannot restore these exposed dates to untouched.
        async with conn.transaction():await disclose(conn,historical.stamp(value['begins_at']),historical.stamp(value['ends_at']))
        source_hash=await joined_thread(run.source_bundle,settings.config_file.parent.parent,worker/'source.tar.gz')
        request={'version':'supplied_export_request_v1','export_sha256':export_hash,'license_sha256':license_hash,
            'chain_review_sha256':chain_review_hash,'now':now.isoformat(),'source_hash':source_hash}
        write_json(worker/'request.json',request)
        await admission(guard,settings)
        async with run.pinned_kernel(settings.config_file.parent.parent,worker/'source.tar.gz',source_hash,staging) as frozen:
            process=await asyncio.create_subprocess_exec(*command(frozen,worker,output,'peritus.research.historical'),
                env={'PATH':'/usr/bin','LANG':'C.UTF-8'},stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL,start_new_session=True)
            task=asyncio.create_task(process.wait())
            try:
                async with asyncio.timeout(600):await wait_worker(task,guard,settings)
                if process.returncode!=0:raise ValueError('Supplied history failed isolated native audit')
            finally:
                if process.returncode is None:os.killpg(process.pid,signal.SIGKILL);await process.wait()
                if not task.done():task.cancel()
        manifest=read_json(output/'manifest.json',historical.MAX_HEADER)
        dataset_hash=manifest.get('dataset_hash');body=manifest.copy();body.pop('dataset_hash',None)
        if dataset_hash!=hashlib.sha256(canonical(body)).hexdigest() or manifest.get('source_hash')!=source_hash:
            raise ValueError('Historical worker manifest identity rejected')
        report=read_json(output/'acceptance.json',2*1024**2)
        if report!=manifest['acceptance']:raise ValueError('Historical worker report differs from manifest')
        if checksum(output/'rounds.jsonl.gz')!=manifest['rounds_sha256']:raise ValueError('Historical worker rounds checksum rejected')
        for name in ('export.tar.gz','request.json','source.tar.gz'):os.replace(worker/name,staging/name)
        for name in ('manifest.json','acceptance.json','rounds.jsonl.gz'):os.replace(output/name,staging/name)
        worker.rmdir();output.rmdir()
        files={name:identity(staging/name) for name in FILES}
        row={'export_hash':export_hash,'license_hash':license_hash,'chain_review_hash':chain_review_hash,'source_hash':source_hash,
            'dataset_hash':dataset_hash,'begins_at':historical.stamp(value['begins_at']),'ends_at':historical.stamp(value['ends_at']),
            'report':report,'files':files}
        verify_publication(row)
        durable(staging)
        for name in FILES:(staging/name).chmod(0o400)
        fsync_dir(staging)
        if base.exists():os.replace(base,parent/('.uncommitted-'+uuid.uuid4().hex))
        os.replace(staging,base);fsync_dir(parent)
        async with conn.transaction():
            await guard.execute('''INSERT INTO historical_export(export_hash,license_hash,chain_review_hash,source_hash,dataset_hash,begins_at,ends_at,report,files)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(export_hash,license_hash,chain_review_hash,source_hash,dataset_hash,
                row['begins_at'],row['ends_at'],Jsonb(report),Jsonb(files)))
        # Publication commits before delivery. Failure/restart reuses this
        # original verdict rather than rerunning the source or data audit.
        await delivery(conn,settings,row)
        return result(row,False)



def result(row,deduplicated):
    return {'export_sha256':row['export_hash'],'state':row['report']['supplied_history']['state'],
        'deduplicated':deduplicated,'dataset_hash':row['dataset_hash'],'report':row['report'],
        'qualification_eligible':False,'trading_authorized':False}


def restore_plan(conn,export_hash,name):
    if name not in FILES or not historical.HASH.fullmatch(export_hash):raise ValueError('Unknown historical packet file')
    publication=conn.execute('SELECT * FROM historical_export WHERE export_hash=%s',(export_hash,)).fetchone()
    if not publication:raise ValueError('No original supplied-export acceptance')
    verify_publication(publication)
    row=conn.execute('SELECT * FROM historical_artifact WHERE export_hash=%s AND name=%s',(export_hash,name)).fetchone()
    expected=publication['files'][name];relative='evaluation/history/'+export_hash+'/'+name
    if (not row or row['relative_path']!=relative or any(row[k]!=expected[k] for k in ('sha256','byte_size'))
        or row['remote_key']!=job_archive.PREFIX+expected['sha256'] or row['verified_remote_at'] is None):
        raise ValueError('No verified original historical archive')
    return {k:row[k] for k in ('sha256','byte_size','remote_key','verified_remote_at')}|{'relative_path':relative}


async def research_inputs(conn,settings,export_hash,destination,source_hash):
    """Reuse original audited bytes for counted retrospective diagnostics.

    It uses the ordinary research publisher/trial registry and fixed comparators.
    It cannot supply the native batch's chronological development/validation gate.
    """
    await admission(conn,settings)
    base=directory(settings,export_hash)
    row=await (await conn.execute('SELECT * FROM historical_export WHERE export_hash=%s',(export_hash,))).fetchone()
    if not row:raise ValueError('Unknown original supplied export')
    verify_publication(row)
    archives=await (await conn.execute('SELECT * FROM historical_artifact WHERE export_hash=%s',(export_hash,))).fetchall()
    if ({a['name'] for a in archives}!=set(FILES) or any(a['verified_remote_at'] is None
        or a['remote_key']!=job_archive.PREFIX+row['files'][a['name']]['sha256']
        or any(a[k]!=row['files'][a['name']][k] for k in ('sha256','byte_size')) for a in archives)):
        raise ValueError('Retrospective research waits for the complete verified original export archive')
    for name in ('manifest.json','acceptance.json','source.tar.gz','rounds.jsonl.gz'):
        verify_copy(settings.data_dir,str((base/name).relative_to(settings.data_dir)),row['files'][name],('evaluation/history',))
    manifest=read_json(base/'manifest.json',historical.MAX_HEADER);body=manifest.copy();body.pop('dataset_hash',None)
    if (manifest.get('dataset_hash')!=row['dataset_hash'] or hashlib.sha256(canonical(body)).hexdigest()!=row['dataset_hash']
        or manifest.get('acceptance')!=row['report']):raise ValueError('Original supplied manifest differs from its immutable publication')
    from peritus.research.evaluate import audit_compatible
    async with run.pinned_kernel(settings.config_file.parent.parent,base/'source.tar.gz',row['source_hash'],destination.parent) as frozen:
        audit_compatible(settings.config_file.parent.parent,frozen)
    run.check_resources(settings)
    if shutil.disk_usage(settings.data_dir).free<settings.policy['collection']['local_disk_floor_bytes']+row['files']['rounds.jsonl.gz']['byte_size']:
        raise RuntimeError('Retrospective research waits for protected copy headroom')
    stopped=threading.Event()
    await joined_thread(copy_original,base/'rounds.jsonl.gz',destination/'rounds.jsonl.gz',row['files']['rounds.jsonl.gz']['sha256'],settings,stopped,stopped=stopped)
    manifest['supplied_acceptance']={'export_sha256':export_hash,'original_dataset_hash':row['dataset_hash'],
        'original_source_hash':row['source_hash'],'original_manifest_sha256':row['files']['manifest.json']['sha256']}
    manifest['source_hash']=source_hash;manifest.pop('dataset_hash')
    manifest['dataset_hash']=hashlib.sha256(canonical(manifest)).hexdigest()
    write_json(destination/'manifest.json',manifest)
    return manifest
