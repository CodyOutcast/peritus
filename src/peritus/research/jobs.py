"""Serial original-input research jobs. Trusted evaluator only; no model I/O."""
import asyncio
import errno
from datetime import datetime,timezone
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import tempfile
import threading
import time
import uuid

import psycopg
from psycopg.types.json import Jsonb

from peritus.data.solana import Decoder
from peritus.db import make_pool
from peritus.operations.boundary import check as check_boundary
from peritus.operations.records import issue,resolve,status
from peritus.operations.job_archive import register as archive_register
from peritus.operations.resources import ResourceUnavailable
from peritus.research import run
from peritus.research.dataset import freeze,stamp
from peritus.research.catalog import catalog
from peritus.research.evaluate import audit_compatible,durable,file_map,verify_files,fsync_dir
from peritus.research.files import canonical,checksum,write_json
from peritus.research.sandbox import DEFAULT_FILE_LIMIT,decision_file_limit
from peritus.research.job_fence import singleton,compute_lookahead,RETRYABLE,CAPTURE_CACHE_LOCK
from peritus.research.policy import load_policy
from peritus.research.spec import ReplaySpec,StudySpec,EdgeScreenSpec
from peritus.research.tools import json_value
from peritus.research.calendar import batch_windows,windows
from peritus.research.revalidation_spec import RevalidationSpec

CATALOG_LIMIT=128*1024**2
MANIFEST_LIMIT=64*1024**2  # Same bound as the existing original-input file map.
PACKET_HEADROOM=768*1024**2  # bounded source/manifest/output copies and DB/filesystem overhead
DEVELOPMENT_PACKET_ESTIMATE=2**31
INVALID=(ValueError,KeyError,psycopg.errors.CheckViolation,psycopg.errors.RaiseException,psycopg.errors.ForeignKeyViolation)


def job_spec(job):
    if job['period']=='revalidation':return RevalidationSpec.model_validate(job['revalidation_spec'])
    return {'replay_study':StudySpec,'portfolio_replay':ReplaySpec,'factor_screen':EdgeScreenSpec}[job['config']['kind']].model_validate(job['config'])


async def input_lock(guard):
    """Bulk packet I/O yields to the native audit; compute never holds this lock."""
    return (await (await guard.execute('SELECT pg_try_advisory_lock(%s) AS held',
        (CAPTURE_CACHE_LOCK,))).fetchone())['held']


async def input_unlock(guard):
    # Cleanup releases this session's lock even after admission was revoked.
    # It grants no data/control authority and never updates a stale job.
    async with asyncio.timeout(2):
        await guard.connection.rollback()
        await guard.connection.execute('SELECT pg_advisory_unlock(%s)',(CAPTURE_CACHE_LOCK,))


async def audit_wait(pool,settings,job,timing):
    value={'state':'waiting','reason':'native_capture_audit_active','job_id':str(job['id']),
        'attempt':job['attempt'],'trading_authorized':False}
    await status(pool,'research_job','waiting','Native capture audit finishes before bulk packet verification.',value|{'timing':timing})
    return value


def specification_hash(spec):
    return spec.strategy_config_hash if isinstance(spec,RevalidationSpec) else spec.digest


def validate_output(report,spec,manifest,source_hash):
    if isinstance(spec,RevalidationSpec):
        from peritus.engine.evaluation import validate_report
        from peritus.engine.money import account_scope
        with account_scope('SOL'):validate_report(report,spec,manifest)
    else:run.validate_report(report,spec,manifest,source_hash,spec.kind)


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def reusable_packet_required_free(settings,source,target_parent):
    """Budget actual immutable sharing, retaining output/transport headroom.

    Sharing was already implemented; counting three input copies could refuse
    a zero-copy reuse. Mutable, differently owned or cross-device originals
    retain the conservative three-copy allowance. The disk floor is unchanged.
    """
    info=source.stat();parent=target_parent.stat()
    shared=(not source.is_symlink() and source.is_file() and not info.st_mode&0o222
        and info.st_uid==os.geteuid() and info.st_gid==parent.st_gid and info.st_dev==parent.st_dev)
    return settings.policy['collection']['local_disk_floor_bytes']+PACKET_HEADROOM+(1 if shared else 3)*info.st_size


def share_packet(source,target):
    """Reuse immutable bytes inside the same trusted storage identity only."""
    info=source.stat()
    if source.is_symlink() or not source.is_file():raise ValueError('Original packet must be a regular file')
    compatible=not info.st_mode&0o222 and info.st_uid==os.geteuid() and info.st_gid==target.parent.stat().st_gid
    if compatible:
        try:os.link(source,target,follow_symlinks=False)
        except OSError as exc:
            if exc.errno!=errno.EXDEV:raise
            shutil.copyfile(source,target)
    else:shutil.copyfile(source,target)
    target.chmod(0o440)


def catalog_scope(job,value):
    if (value.get('version')!=('queued_revalidation_catalog_v1' if job['period']=='revalidation' else
            'queued_development_catalog_v2' if job['calendar_version']=='prospective_v2' else 'queued_development_catalog_v1') or value.get('job_id')!=str(job['id'])
        or value.get('source_hash')!=job['source_hash'] or value.get('config_hash')!=job['config_hash']
        or value.get('period')!=job['period'] or stamp(value['begins_at'])!=job['begins_at'] or stamp(value['ends_at'])!=job['ends_at']):
        raise ValueError('Original job catalog checksum or scope changed')
    assigned=windows(value['evidence_windows'],336 if job['period']=='development' else 504) if value['version']=='queued_development_catalog_v2' else None
    if assigned and (assigned[0]['begins_at']!=job['begins_at'] or assigned[-1]['ends_at']!=job['ends_at']):
        raise ValueError('Original catalog intervals differ from the job')
    start=job_spec(job).warmup_start if job['period']=='revalidation' else job['begins_at']
    return start,assigned


def catalog_record(job,record,start,assigned):
    if not start<=stamp(record['due_at'])<job['ends_at'] or stamp(record['decided_at'])>=job['ends_at']:
        raise ValueError('Original catalog escapes its anchored period')
    if assigned and not any(
        w['begins_at']<=stamp(record['due_at'])<w['ends_at'] and stamp(record['decided_at'])<w['ends_at']
        for w in assigned):
        raise ValueError('Original catalog includes an intervening gap')


def validate_assignment(job,row):
    value=row['catalog']
    from peritus.research.packet import packet_measure
    if packet_measure(value)!=(row['catalog_hash'],row['catalog_byte_size']):
        raise ValueError('Original job catalog checksum or scope changed')
    start,assigned=catalog_scope(job,value)
    for record in value['records']:
        catalog_record(job,record,start,assigned)


def validate_catalog_file(file,job,row):
    from peritus.research.catalog_stream import measure,NoncanonicalOrder
    # The sorted records key precedes source_hash/version, so prebind only
    # the already established period during record streaming. Full header is
    # independently checked after the final field and complete digest.
    start=job_spec(job).warmup_start if job['period']=='revalidation' else job['begins_at']
    assigned=None;initialized=False
    def check(record,fields):
        nonlocal assigned,initialized
        if not initialized:
            if job['period']!='revalidation' and job['calendar_version']=='prospective_v2':
                if 'evidence_windows' not in fields:raise NoncanonicalOrder('Catalog windows do not precede records')
                assigned=windows(fields['evidence_windows'],336 if job['period']=='development' else 504)
            initialized=True
        catalog_record(job,record,start,assigned)
    try:
        identity=measure(file,CATALOG_LIMIT,each_record=check)
    except NoncanonicalOrder:
        catalog=read_json(file,CATALOG_LIMIT)
        validate_assignment(job,row|{'catalog':catalog})
        records=catalog.pop('records')
        return catalog,len(records),sum(1+len(record['derived']) for record in records)
    catalog_scope(job,identity.fields)
    if (identity.sha256,identity.byte_size)!=(row['catalog_hash'],row['catalog_byte_size']):
        raise ValueError('Original job catalog checksum or scope changed')
    return identity.fields,identity.records,identity.artifacts


def path(settings,relative):
    root=settings.data_dir.resolve();value=settings.data_dir/relative
    if not value.resolve().is_relative_to(root):raise ValueError('Job artifact path escapes data directory')
    for part in (value,*value.parents):
        if part==settings.data_dir:break
        if part.is_symlink():raise ValueError('Job artifact symlink refused')
    return value


def directory(settings,relative):
    value=path(settings,relative)
    missing=[part for part in (value,*value.parents) if part!=settings.data_dir and part.is_relative_to(settings.data_dir) and not part.exists()]
    for part in reversed(missing):part.mkdir(mode=0o700);fsync_dir(part.parent)
    return value


def read_json(file,limit=16*1024**2):
    if file.is_symlink() or not file.is_file() or file.stat().st_size>limit:raise ValueError('Job JSON path/size rejected')
    def unique(pairs):
        value={}
        for key,item in pairs:
            if key in value:raise ValueError('Ambiguous job JSON')
            value[key]=item
        return value
    def invalid(_):raise ValueError('Nonfinite job JSON')
    value=json.loads(file.read_text(),object_pairs_hook=unique,parse_constant=invalid)
    if not isinstance(value,dict):raise ValueError('Job JSON object required')
    return value


def published_directory(value):
    value.mkdir(mode=0o750,exist_ok=True)
    # Production inherits setgid from its reviewed parent. Requesting it again
    # is forbidden by RestrictSUIDSGID; historical local layouts may need it.
    if value.stat().st_mode&0o7777!=0o2750:value.chmod(0o2750)
    fsync_dir(value.parent)
    return value


async def threaded(function,pool,guard,settings,stopped,*args):
    task=asyncio.create_task(asyncio.to_thread(function,*args))
    try:return await run.wait_task(task,pool,guard,'Auditing the original queued research packet.',{'stage':'job_input'},settings)
    finally:
        if not task.done():stopped.set()
        while not task.done():
            try:await asyncio.shield(task)
            except asyncio.CancelledError:continue
            except Exception:break
        if not task.cancelled():task.exception()


async def health(guard,settings):
    run.check_resources(settings)
    row=await (await guard.execute("SELECT state,updated_at FROM service_status WHERE name='snapshot_collector'")).fetchone()
    if not row or row['state']!='observing' or (datetime.now(timezone.utc)-row['updated_at']).total_seconds()>150:
        raise ResourceUnavailable('live_capture_unhealthy')


async def load_job(conn,identity):
    return await (await conn.execute('''SELECT j.*,v.config,b.policy_hash,b.calendar_version FROM research_run_job j
        JOIN strategy_variant v ON v.id=j.variant_id JOIN research_batch b ON b.id=j.batch_id WHERE j.id=%s''',(identity,))).fetchone()


async def original_assignment(pool,guard,settings,job,*,register=True,metadata_only=False):
    conn=guard.connection
    # Never transport and decode the entire 50-MiB JSONB assignment when its
    # durable file already exists. The immutable DB hash/byte count is authority.
    row=await (await guard.execute('''SELECT job_id,catalog_hash,catalog_byte_size,dataset_hash,inputs,created_at
        FROM research_job_assignment WHERE job_id=%s''',(job['id'],))).fetchone()
    base=directory(settings,'research/jobs/'+str(job['id']))
    assignment=path(settings,'research/jobs/'+str(job['id'])+'/catalog.json')
    if row:
        if assignment.is_file():
            await guard.check()
            if metadata_only:
                await threaded(validate_catalog_file,pool,guard,settings,threading.Event(),assignment,job,row)
                return row
            row['catalog']=await threaded(read_json,pool,guard,settings,threading.Event(),assignment,CATALOG_LIMIT)
        else:
            row=await (await guard.execute('SELECT * FROM research_job_assignment WHERE job_id=%s',(job['id'],))).fetchone()
        validate_assignment(job,row)
        if metadata_only:
            # Recreate only the verified immutable catalog if the local copy
            # disappeared. Streaming preparation always uses this exact file.
            from peritus.research.packet import write_manifest
            with tempfile.TemporaryDirectory(prefix='.catalog-',dir=base) as scratch:
                temporary=Path(scratch)/'catalog.json';write_manifest(temporary,row.pop('catalog'))
                os.replace(temporary,assignment);fsync_dir(base)
        return row
    if assignment.exists():
        if metadata_only and not register:
            from peritus.research.catalog_stream import measure,NoncanonicalOrder
            try:
                identity=await threaded(measure,pool,guard,settings,threading.Event(),assignment,CATALOG_LIMIT)
            except NoncanonicalOrder:
                pass
            else:
                return {'job_id':job['id'],'catalog_hash':identity.sha256,'catalog_byte_size':identity.byte_size,
                        'dataset_hash':None,'inputs':None}
        value=read_json(assignment,CATALOG_LIMIT)
        from peritus.research.packet import packet_measure
        identity,size=packet_measure(value)
    else:
        hours=336 if job['period']=='development' else 504
        actual={}
        if job['period']=='revalidation':
            from peritus.research.revalidation import catalog as revalidation_catalog
            records,gaps=await revalidation_catalog(pool,job_spec(job))
        elif job['calendar_version']=='prospective_v2':
            actual={'evidence_windows':await batch_windows(conn,job['batch_id'],job['period'])}
        if job['period']!='revalidation':
            records,gaps=await catalog(pool,hours,**(actual or {'period_start':job['begins_at'],'period_end':job['ends_at']}))
        value=json_value({'version':'queued_revalidation_catalog_v1' if job['period']=='revalidation' else 'queued_development_catalog_v2' if actual else 'queued_development_catalog_v1','job_id':job['id'],'period':job['period'],
            'begins_at':job['begins_at'],'ends_at':job['ends_at'],'source_hash':job['source_hash'],
            'config_hash':job['config_hash'],'records':records,'gaps':gaps,**actual})
        del records,gaps
        from peritus.research.packet import write_manifest
        # Atomic rename is the assignment point even if the later DB insert
        # crashes. A surviving packet is verified/adopted, never refreshed.
        with tempfile.TemporaryDirectory(prefix='.catalog-',dir=base) as scratch:
            temporary=Path(scratch)/'catalog.json'
            identity,size=write_manifest(temporary,value,limit=CATALOG_LIMIT)
            os.replace(temporary,assignment);fsync_dir(base)
    if not register:
        row={'job_id':job['id'],'catalog_hash':identity,'catalog_byte_size':size,'dataset_hash':None,'inputs':None}
        return row if metadata_only else row|{'catalog':value}
    await guard.check()
    async with conn.transaction():
        await conn.execute('''INSERT INTO research_job_assignment(job_id,catalog,catalog_hash,catalog_byte_size)
            VALUES(%s,%s,%s,%s)''',(job['id'],Jsonb(value),identity,size))
        # Archive registration independently verifies the just-written catalog.
        # Release the original decoded object before that second read.
        del value
        await archive_register(conn,settings,job['id'],'assignment',('catalog.json',))
    # Reload the durable assignment without retaining a second full catalog in
    # this recovery frame. A real two-week catalog is about 50 MiB of JSON.
    return await original_assignment(pool,guard,settings,job,metadata_only=metadata_only)


class NativeRounds:
    def __init__(self,file,count):
        self.file=file
        self.count=count

    def __len__(self):
        return self.count

    def __iter__(self):
        from peritus.research.catalog_stream import iter_records
        for record in iter_records(self.file,CATALOG_LIMIT):
            record['due_at']=stamp(record['due_at'])
            record['decided_at']=stamp(record['decided_at'])
            yield record


def audit_input(settings,job,assignment,spec,frozen,staging,stopped):
    project=settings.config_file.parent.parent.resolve();audit_compatible(project,frozen)
    floor=settings.policy['collection']['local_disk_floor_bytes']
    # Reserve room for original, transport and public copies of the compressed
    # packet. Observe actual compression; never shorten the assigned catalog.
    initial_free=shutil.disk_usage(settings.data_dir).free
    maximum_compressed=(initial_free-floor-PACKET_HEADROOM)//3
    if maximum_compressed<=0:
        raise ResourceUnavailable('original_input_build_headroom_unavailable',floor+PACKET_HEADROOM+3)
    write_json(staging/'spec.json',spec.model_dump(mode='json'))
    shutil.copyfile(path(settings,job['source_path']),staging/'source.tar.gz')
    assignment.pop('catalog',None)
    file=path(settings,'research/jobs/'+str(job['id'])+'/catalog.json')
    before=file_stamps(file.parent,(file.name,))
    fields,count,proof_count=validate_catalog_file(file,job,assignment)
    intervals=fields.get('evidence_windows');gaps=fields['gaps']
    def progress(proofs_written):
        if stopped.is_set():raise RuntimeError('Original input audit preempted')
        compact=staging/'rounds.jsonl.gz';size=compact.stat().st_size if compact.exists() else 0
        if size>maximum_compressed or shutil.disk_usage(settings.data_dir).free<floor+PACKET_HEADROOM+2*size:
            # Scratch is removed before the next turn. Request more than was
            # available at the start or cleanup would replay the same partial build.
            projected=min(8*2**30,(size*proof_count+proofs_written-1)//max(1,proofs_written))
            required=max(initial_free+2**30,floor+PACKET_HEADROOM+3*projected)
            raise ResourceUnavailable('original_input_build_headroom_unavailable',required)
    manifest=freeze(settings.data_dir,NativeRounds(file,count),gaps,staging,Decoder(frozen/'config'),job['source_hash'],progress=progress,
        evidence_windows=intervals)
    if file_stamps(file.parent,(file.name,))!=before:
        raise ValueError('Original catalog changed during input preparation')
    from peritus.research.historical_quality import configured_version,ELIGIBLE_VERSION,attach
    quality_version=configured_version(frozen)
    if (job['period']=='development' and quality_version
        and (len(intervals or [])==1 or quality_version==ELIGIBLE_VERSION)):
        attach(manifest,'development',intervals,version=quality_version)
        from peritus.research.packet import write_manifest
        write_manifest(staging/'manifest.json',manifest)
    if isinstance(spec,RevalidationSpec):
        common_input=manifest.pop('dataset_hash')
        manifest.update(schema_version=3,scope='assigned_fixed_revalidation',evaluation_hash=spec.digest)
        manifest['comparison_dataset_hash']=common_input
        manifest['dataset_hash']=digest(manifest)
        (staging/'manifest.json').unlink();write_json(staging/'manifest.json',manifest)
    return manifest


def native_inventory(settings,job,stopped):
    from peritus.research.catalog_stream import iter_records
    missing=[];count=0;size=0
    file=path(settings,'research/jobs/'+str(job['id'])+'/catalog.json')
    for record in iter_records(file,CATALOG_LIMIT):
        if stopped.is_set():raise RuntimeError('Input inventory preempted')
        for item in [record['raw'],*record['derived']]:
            if not path(settings,item['relative_path']).is_file():
                count+=1;size+=item['byte_size']
                if len(missing)<8:missing.append(item['id'])
    return {'missing_artifacts':count,'missing_bytes':size,'first_missing_ids':missing}


async def packet_reuse(pool,guard,settings,job,assignment,candidate,output,*,plan_only):
    """Only assigned, registered original bytes enter the existing sandbox."""
    base=directory(settings,'research/jobs/'+str(job['id']))
    original=path(settings,'research/jobs/'+str(candidate['id']))
    with tempfile.TemporaryDirectory(prefix='.reuse-',dir=base) as scratch:
        root=Path(scratch);source=root/'input';source.mkdir(mode=0o700)
        (source/'original').mkdir(mode=0o700);(source/'runtime').mkdir(mode=0o700)
        links=[(base/'catalog.json',source/'current-catalog.json'),(original/'catalog.json',source/'original-catalog.json'),
            (path(settings,job['source_path']),source/'current-source.tar.gz')]
        for name in run.INPUTS:links.append((path(settings,str((original/'input'/name).relative_to(settings.data_dir))),source/'original'/name))
        for old,new in links:
            if new.name=='current-source.tar.gz':shutil.copyfile(old,new)
            else:os.link(old,new,follow_symlinks=False)
        for name in ('pyproject.toml','uv.lock'):shutil.copyfile(settings.config_file.parent.parent/name,source/'runtime'/name)
        value={'plan_only':plan_only,'current':{'id':str(job['id']),'source_hash':job['source_hash'],
            'config_hash':job['config_hash'],'catalog_hash':assignment['catalog_hash']},
            'original':{**candidate,'id':str(candidate['id'])}}
        write_json(source/'reuse.json',value)
        await run.isolated(settings.config_file.parent.parent,source,output,pool,guard,settings,'peritus.research.packet')
        result=read_json(output/'packet.json')
    if result.get('state')=='invalid_evidence':raise ValueError('Original cached packet integrity rejected')
    if result.get('version')!='verified_input_reuse_v1':raise ValueError('Original packet reuse contract rejected')
    return result


async def input_plan(pool,guard,settings,job,assignment,stopped):
    original=path(settings,'research/jobs/'+str(job['id'])+'/input')
    if all((original/name).is_file() and not (original/name).is_symlink() for name in run.INPUTS):return None,{}
    if job['period']=='development' and job['calendar_version']=='prospective_v2':
        rows=await (await guard.execute('''SELECT j.id,j.source_hash,j.config_hash,j.state AS original_job_state,a.catalog_hash,a.dataset_hash,a.inputs
            FROM research_run_job j JOIN research_job_assignment a ON a.job_id=j.id
            WHERE ((j.state='completed' AND a.dataset_hash IS NOT NULL)
              OR (j.state='technical_failure' AND j.error_code=ANY(%s)))
              AND j.period='development' AND j.begins_at=%s AND j.ends_at=%s
            ORDER BY j.finished_at DESC,j.id LIMIT 4''',
            (list(RETRYABLE),job['begins_at'],job['ends_at']))).fetchall()
        base=directory(settings,'research/jobs/'+str(job['id']))
        for candidate in rows:
            folder=path(settings,'research/jobs/'+str(candidate['id']))
            if not (folder/'catalog.json').is_file():continue
            if candidate['inputs'] is None:
                if not all((folder/'input'/name).is_file() and not (folder/'input'/name).is_symlink()
                    for name in run.INPUTS):continue
            elif not all((folder/'input'/name).is_file()
                and not (folder/'input'/name).is_symlink() and (folder/'input'/name).stat().st_size==meta['byte_size']
                for name,meta in candidate['inputs'].items()):continue
            # Reuse is useful while raw originals are still local too. Do not
            # decode/re-audit an unchanged multi-week packet for every alpha.
            assignment.pop('catalog',None)
            with tempfile.TemporaryDirectory(prefix='.plan-',dir=base) as scratch:
                value=await packet_reuse(pool,guard,settings,job,assignment,candidate,Path(scratch),plan_only=True)
            if value['state']=='compatible':
                if value.get('verified_original'):
                    candidate=candidate|value['verified_original']|{'input_metadata_from_verified_prepared_packet':True}
                needed=reusable_packet_required_free(settings,folder/'input/rounds.jsonl.gz',base)
                if shutil.disk_usage(settings.data_dir).free<needed:
                    return None,{'required_free_bytes':needed,'copy_headroom_unavailable':True}
                return candidate,{}
    # A compatible verified packet already supplies the exact frozen native
    # evidence. Enumerate raw cache paths only when reuse fails and hydration /
    # native auditing actually needs that inventory. Read one catalog row at a time.
    assignment.pop('catalog',None)
    inventory=await threaded(native_inventory,pool,guard,settings,stopped,settings,job,stopped)
    if job['period']=='development':
        # Estimate scratch from the most recent measured development packet.
        # The native writer still enforces the reserve against actual growth.
        row=await (await guard.execute('''SELECT (a.inputs->'rounds.jsonl.gz'->>'byte_size')::bigint AS bytes
            FROM research_job_assignment a JOIN research_run_job j ON j.id=a.job_id
            WHERE j.period='development' AND a.inputs IS NOT NULL
            ORDER BY a.created_at DESC,j.id LIMIT 1''')).fetchone()
        compressed=max(DEVELOPMENT_PACKET_ESTIMATE,row['bytes'] if row else 0)
        inventory['required_free_bytes']=settings.policy['collection']['local_disk_floor_bytes']+PACKET_HEADROOM+3*compressed
    return None,inventory


async def inputs(pool,guard,settings,job,assignment,spec,frozen,stopped,reuse_plan=None,*,before_verification,lookahead=False):
    relative='research/jobs/'+str(job['id']);base=directory(settings,relative)
    original=path(settings,relative+'/input')
    expected=assignment['inputs']
    missing=[];present={}
    if expected:
        for name,identity in expected.items():
            file=path(settings,relative+'/input/'+name)
            if file.exists():present[name]=identity
            else:missing.append(name)
    if missing and present:
        await threaded(verify_files,pool,guard,settings,stopped,original,present)
    if not original.exists() or missing:
        with tempfile.TemporaryDirectory(prefix='.input-',dir=base) as scratch:
            staging=Path(scratch)/'input';staging.mkdir(mode=0o700)
            reuse_receipt=None
            if reuse_plan:
                assignment.pop('catalog',None)
                previous=path(settings,'research/jobs/'+str(reuse_plan['id'])+'/input/rounds.jsonl.gz')
                needed=reusable_packet_required_free(settings,previous,base)
                if shutil.disk_usage(settings.data_dir).free<needed:
                    raise ResourceUnavailable('original_input_copy_headroom_unavailable',needed)
                value=await packet_reuse(pool,guard,settings,job,assignment,reuse_plan,staging,plan_only=False)
                if value['state']!='verified':raise ValueError('Original reuse plan changed before input preparation')
                reuse_receipt=value['receipt']
                write_json(staging/'reuse-receipt.json',reuse_receipt)
                write_json(staging/'spec.json',spec.model_dump(mode='json'))
                shutil.copyfile(path(settings,job['source_path']),staging/'source.tar.gz')
                await threaded(share_packet,pool,guard,settings,stopped,previous,staging/'rounds.jsonl.gz')
                (staging/'packet.json').unlink()
            else:
                await threaded(audit_input,pool,guard,settings,stopped,settings,job,assignment,spec,frozen,staging,stopped)
            # A newly generated packet gets full independent verification
            # below, after its durable rename. Only an already bound recovery
            # needs to compare *before* filling missing original files.
            if expected:
                metadata=await threaded(file_map,pool,guard,settings,stopped,staging,run.INPUTS)
                if metadata!=expected:raise ValueError('Recovered job inputs differ from the original packet')
            await threaded(durable,pool,guard,settings,stopped,staging);await guard.check()
            if not original.exists():os.replace(staging,original);fsync_dir(base)
            else:
                for name in missing:os.replace(staging/name,original/name)
                if reuse_receipt and not (original/'reuse-receipt.json').exists():write_json(original/'reuse-receipt.json',reuse_receipt)
                await threaded(durable,pool,guard,settings,stopped,original);fsync_dir(base)
    # The catalog is already validated and durably retained. Do not retain its
    # full object graph while decoding the equally large original manifest.
    # Both callers share this assignment; a local del alone would retain it.
    assignment.pop('catalog',None)
    await before_verification()
    async with compute_lookahead(guard,lookahead):
        manifest,metadata=await verify_packet(pool,guard,settings,job,spec,original,expected,assignment['dataset_hash'])
    # Publication/reuse can share only the verified completed packet; mutable
    # legacy inputs retain the independent-copy fallback until verified here.
    (original/'rounds.jsonl.gz').chmod(0o440)
    return original,manifest,metadata


async def bind_inputs(pool,guard,settings,job,assignment,original,manifest,metadata):
    identity=manifest['dataset_hash']
    expected=assignment['inputs']
    if not expected:
        await guard.check()
        async with guard.connection.transaction():
            await guard.connection.execute('UPDATE research_job_assignment SET dataset_hash=%s,inputs=%s WHERE job_id=%s',
                (identity,Jsonb(metadata),job['id']))
            await archive_register(guard.connection,settings,job['id'],'input',run.INPUTS)
    provenance=original/'reuse-receipt.json'
    if provenance.is_file():
        receipt=read_json(provenance,16384)
        if receipt['dataset_hash']!=identity or receipt['current_source_hash']!=job['source_hash']:
            raise ValueError('Original input reuse receipt changed')
        from peritus.research.tools import call
        idea=(await (await guard.execute('SELECT idea_id FROM strategy_variant WHERE id=%s',(job['variant_id'],))).fetchone())['idea_id']
        receipt={'version':'verified_original_input_reuse_v1','job_id':str(job['id']),**receipt,
            'native_dependencies_unchanged':True,'new_observations':False,'financial_acceptance':False}
        await call(pool,settings,uuid.uuid5(job['id'],'original-input-reuse'),
            {'action':'record_note','idea_id':str(idea),'kind':'finding','text':canonical(receipt).decode()})


def verify_input(original,job,spec,expected,dataset_hash):
    """Full original verification, performed by the isolated packet child."""
    before=file_stamps(original,run.INPUTS)
    metadata=file_map(original,run.INPUTS,cold_bulk=True);manifest=read_json(original/'manifest.json',MANIFEST_LIMIT)
    if metadata['source.tar.gz']['sha256']!=job['source_hash'] or read_json(original/'spec.json')!=spec.model_dump(mode='json'):
        raise ValueError('Original input source/configuration differs')
    unsigned=manifest.copy();identity=unsigned.pop('dataset_hash')
    from peritus.research.packet import packet_digest
    if packet_digest(unsigned)!=identity or manifest.get('source_hash')!=job['source_hash'] or metadata['rounds.jsonl.gz']['sha256']!=manifest['rounds_sha256']:
        raise ValueError('Original input dataset checksum differs')
    from peritus.research.historical_quality import validate
    validate(manifest)
    if expected:
        if expected!=metadata or dataset_hash!=identity:raise ValueError('Original input identity changed')
    # Every file is still hashed in full at this boundary. Reuse those hashes
    # inside this one check instead of rereading the multi-GB packet twice.
    if file_stamps(original,run.INPUTS)!=before:raise ValueError('Original input changed during verification')
    return manifest,metadata


def file_stamps(directory,names):
    if any((directory/name).is_symlink() or not (directory/name).is_file() for name in names):
        raise ValueError('Original input is not a complete regular-file packet')
    return {name:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        for name in names for s in [(directory/name).stat()]}


async def publication_assignment(guard,settings,job):
    """Keep original durable DB authority without transferring large JSONB."""
    row=await (await guard.execute('''SELECT job_id,catalog_hash,catalog_byte_size,dataset_hash,inputs,created_at
        FROM research_job_assignment WHERE job_id=%s''',(job['id'],))).fetchone()
    catalog=path(settings,'research/jobs/'+str(job['id'])+'/catalog.json')
    if row and not catalog.is_file():
        # Existing recovery from a missing local catalog is unchanged.
        row=await (await guard.execute('SELECT * FROM research_job_assignment WHERE job_id=%s',(job['id'],))).fetchone()
    return row


async def verify_packet(pool,guard,settings,job,spec,original,expected=None,dataset_hash=None):
    base=directory(settings,'research/jobs/'+str(job['id']))
    with tempfile.TemporaryDirectory(prefix='.verify-',dir=base) as scratch:
        output=Path(scratch)
        await run.isolated(settings.config_file.parent.parent,original,output,pool,guard,settings,'peritus.research.packet')
        value=await threaded(read_json,pool,guard,settings,threading.Event(),output/'packet.json',MANIFEST_LIMIT)
    if value.get('state')=='invalid_evidence':raise ValueError('Original packet evidence rejected')
    manifest=value['manifest'];metadata=value['metadata']
    if (value.get('version')!='verified_job_packet_v1' or value['configuration']!=spec.model_dump(mode='json')
        or manifest.get('source_hash')!=job['source_hash'] or metadata['source.tar.gz']['sha256']!=job['source_hash']
        or (expected and (expected!=metadata or dataset_hash!=manifest['dataset_hash']))):
        raise ValueError('Original packet verification identity changed')
    return manifest,metadata


async def bind_run(guard,settings,job,spec,manifest):
    kind=spec.kind
    identity=digest({'kind':kind,'dataset':manifest['dataset_hash'],'config':spec.digest,'source':job['source_hash']})
    run_id=uuid.uuid5(run.NAMESPACE,identity)
    if job['run_id'] is not None and job['run_id']!=run_id:raise ValueError('Job cannot change its assigned result')
    conn=guard.connection;await guard.check()
    async with conn.transaction():
        existing=await (await conn.execute('SELECT * FROM research_run WHERE id=%s',(run_id,))).fetchone()
        if existing:
            if (existing['identity_hash']!=identity or existing['variant_id']!=job['variant_id'] or existing['batch_id']!=job['batch_id']
                or existing['source_hash']!=job['source_hash'] or existing['config_hash']!=job['config_hash']):
                raise ValueError('Existing research result conflicts with original job')
            if existing['state']=='technical_failure':
                await conn.execute("UPDATE research_run SET state='running',error_type=NULL,finished_at=NULL WHERE id=%s",(run_id,))
        else:
            await conn.execute('''INSERT INTO research_run(id,identity_hash,kind,state,search_family,config_hash,source_hash,dataset_hash,
                relative_path,config,variant_id,batch_id) VALUES(%s,%s,%s,'running',%s,%s,%s,%s,%s,%s,%s,%s)''',
                (run_id,identity,kind,spec.name,specification_hash(spec),job['source_hash'],manifest['dataset_hash'],
                    'research/runs/'+str(run_id),Jsonb(job['config']),job['variant_id'],job['batch_id']))
        if job['run_id'] is None:await conn.execute('UPDATE research_run_job SET run_id=%s WHERE id=%s',(run_id,job['id']))
        if isinstance(spec,StudySpec):
            from peritus.engine.study import reference_specs
            for role,reference in reference_specs(spec).items():
                if role=='candidate':continue
                counted=await (await conn.execute('''SELECT v.id FROM strategy_variant v JOIN strategy_trial t ON t.variant_id=v.id
                    WHERE v.config_hash=%s AND t.batch_id=%s''',(reference.digest,job['batch_id']))).fetchone()
                if not counted:raise ValueError('Queued study lacks a mandatory counted reference')
                await conn.execute('INSERT INTO research_run_reference(run_id,role,variant_id) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',
                    (run_id,role,counted['id']))
    return run_id


async def seal(guard,settings,job,spec,manifest,output):
    metadata=file_map(output,run.OUTPUTS,decision_limit=decision_file_limit(job['config']))
    report=read_json(output/'report.json')
    validate_output(report,spec,manifest,job['source_hash'])
    if report.get('qualification_eligible') is not False:raise ValueError('Job cannot qualify financial evidence')
    durable(output);fsync_dir(output.parent);await guard.check()
    async with guard.connection.transaction():
        await guard.connection.execute('''INSERT INTO research_job_result(job_id,run_id,report,report_hash,outputs,ordinal)
            VALUES(%s,%s,%s,%s,%s,%s)''',(job['id'],job['run_id'],Jsonb(report),digest(report),Jsonb(metadata),job['attempt']))
        await archive_register(guard.connection,settings,job['id'],'output',run.OUTPUTS)


def job_file_verifier(job):
    limit=decision_file_limit(job['config'])
    return verify_files if limit==DEFAULT_FILE_LIMIT else partial(verify_files,decision_limit=limit)


async def reuse_published(pool,guard,settings,job,assignment,output):
    """An exact manual/other original publication is evidence, not a new test."""
    conn=guard.connection
    original=await (await conn.execute("SELECT * FROM research_run WHERE id=%s AND state='completed'",(job['run_id'],))).fetchone()
    if original is None:return False
    if original['kind'] not in ('portfolio_replay','replay_study','factor_screen'):raise ValueError('Queued duplicate requires original public development evidence')
    artifacts=await (await conn.execute('SELECT * FROM research_artifact WHERE run_id=%s',(job['run_id'],))).fetchall()
    by_name={row['name']:row for row in artifacts}
    if set(by_name)!=set(run.INPUTS+run.OUTPUTS):raise ValueError('Original duplicate requires its complete published artifacts')
    expected={name:{k:by_name[name][k] for k in ('sha256','byte_size')} for name in run.INPUTS}
    metadata={name:{k:row[k] for k in ('sha256','byte_size')} for name,row in by_name.items()}
    if assignment['inputs']!=expected:raise ValueError('Queued duplicate inputs differ from original published evidence')
    stopped=threading.Event()
    async def io(function,*args):return await threaded(function,pool,guard,settings,stopped,*args)
    verify=job_file_verifier(job)
    for name,row in by_name.items():
        folder='input' if name in run.INPUTS else 'output'
        if row['relative_path']!=original['relative_path']+'/'+folder+'/'+name:raise ValueError('Original duplicate artifact path changed')
        await io(verify,path(settings,original['relative_path']+'/'+folder),{name:metadata[name]})
    for name in run.OUTPUTS:
        target=output/name
        if target.exists():await io(verify,output,{name:metadata[name]})
        else:await io(shutil.copyfile,path(settings,by_name[name]['relative_path']),target)
    await io(durable,output);await guard.check()
    request={'action':'reuse_experiment_evidence','job_id':str(job['id'])}
    result={'action':'reuse_experiment_evidence','data':{'job_id':str(job['id']),'run_id':str(job['run_id']),
        'source_hash':job['source_hash'],'dataset_hash':assignment['dataset_hash'],
        'original_report_sha256':by_name['report.json']['sha256'],'new_compute':False},
        'trading_authorized':False,'qualification_eligible':False}
    async with conn.transaction():
        await conn.execute('''INSERT INTO research_tool_call(id,action,request,request_hash,result,result_hash)
            VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING''',
            (uuid.uuid5(job['id'],'reuse_experiment_evidence'),request['action'],Jsonb(request),digest(request),Jsonb(result),digest(result)))
    return True


async def publish(pool,guard,settings,job,assignment,result,*,lookahead=False):
    if job['state']!='completed':await health(guard,settings)
    base='research/jobs/'+str(job['id']);original=path(settings,base+'/input')
    output=path(settings,base+'/attempts/'+str(result['ordinal'])+'/output')
    stopped=threading.Event()
    async def io(function,*args):return await threaded(function,pool,guard,settings,stopped,*args)
    if 'catalog' in assignment:
        validate_assignment(job,assignment)
        assignment.pop('catalog')
    else:
        await io(validate_catalog_file,path(settings,base+'/catalog.json'),job,assignment)
    verify=job_file_verifier(job)
    await io(verify,output,result['outputs'])
    report=read_json(output/'report.json')
    if report!=result['report'] or digest(report)!=result['report_hash']:raise ValueError('Sealed report changed')
    spec=job_spec(job)
    async with compute_lookahead(guard,lookahead):
        manifest,_=await verify_packet(pool,guard,settings,job,spec,original,assignment['inputs'],assignment['dataset_hash'])
    validate_output(report,spec,manifest,job['source_hash'])
    destination=path(settings,'research/runs/'+str(result['run_id']))
    # The service uses a private umask. Published development evidence needs
    # the existing peritus_data group traversal/read boundary explicitly.
    published_directory(path(settings,'research/runs'))
    freshly_verified=None
    if not destination.exists():
        run.check_resources(settings)
        needed=sum(item['byte_size'] for item in [*assignment['inputs'].values(),*result['outputs'].values()])
        needed+=settings.policy['collection']['local_disk_floor_bytes']
        if shutil.disk_usage(settings.data_dir).free<needed:
            raise ResourceUnavailable('original_result_publication_headroom_unavailable',needed)
        with tempfile.TemporaryDirectory(prefix='.job-publish-',dir=destination.parent) as scratch:
            staged=published_directory(Path(scratch)/'run')
            for folder,names,source in (('input',run.INPUTS,original),('output',run.OUTPUTS,output)):
                target=published_directory(staged/folder)
                for name in names:
                    await io(share_packet if folder=='input' and name=='rounds.jsonl.gz' else shutil.copyfile,
                        source/name,target/name)
                    (target/name).chmod(0o440)
            freshly_verified={}
            for folder,metadata in (('input',assignment['inputs']),('output',result['outputs'])):
                before=file_stamps(staged/folder,metadata)
                await io(verify,staged/folder,metadata)
                if file_stamps(staged/folder,metadata)!=before:
                    raise ValueError('Publication file changed during verification')
                freshly_verified[folder]=before
            await io(durable,staged);await guard.check();os.replace(staged,destination);fsync_dir(destination.parent)
    path(settings,str(destination.relative_to(settings.data_dir)))
    for folder,metadata in (('input',assignment['inputs']),('output',result['outputs'])):
        current=path(settings,str((destination/folder).relative_to(settings.data_dir)))
        # The full hashes were checked in this same supervised attempt before
        # atomic rename. Confirm identical regular-file custody at the final
        # path; any changed stamp or pre-existing recovery gets the original
        # independent full checksum. No proof survives a process boundary.
        if freshly_verified is None or file_stamps(current,metadata)!=freshly_verified[folder]:
            await io(verify,current,metadata)
    if job['state']!='completed':await health(guard,settings)
    await guard.check();conn=guard.connection
    # Publication runs on the SAME backend holding the singleton. Connection
    # loss rolls back this whole transaction; no separate lease/fencing protocol.
    async with conn.transaction():
        for folder,metadata in (('input',assignment['inputs']),('output',result['outputs'])):
            for name,item in metadata.items():
                relative=str((destination/folder/name).relative_to(settings.data_dir))
                old=await (await conn.execute('SELECT * FROM research_artifact WHERE run_id=%s AND name=%s',(result['run_id'],name))).fetchone()
                if old and (old['sha256']!=item['sha256'] or old['byte_size']!=item['byte_size'] or old['relative_path']!=relative):
                    raise ValueError('Published job artifact conflicts')
                await conn.execute('INSERT INTO research_artifact(run_id,name,relative_path,sha256,byte_size) VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                    (result['run_id'],name,relative,item['sha256'],item['byte_size']))
        row=await (await conn.execute('SELECT * FROM research_run WHERE id=%s',(result['run_id'],))).fetchone()
        summary={{'portfolio_replay':'replay','replay_study':'study','factor_screen':'screen','fixed_revalidation':'revalidation'}[spec.kind]:report['summary'],'data':manifest['acceptance']}
        if row['state']=='completed':
            if row['summary']!=summary or row['outcome']!=report['outcome']:raise ValueError('Published result conflicts with sealed output')
        else:await conn.execute("UPDATE research_run SET state='completed',summary=%s,outcome=%s,finished_at=now(),error_type=NULL WHERE id=%s",
            (Jsonb(summary),report['outcome'],result['run_id']))
        if job['state']!='completed':await conn.execute("UPDATE research_run_job SET state='completed' WHERE id=%s",(job['id'],))
        if isinstance(spec,RevalidationSpec):
            from peritus.research.revalidation import record,publication_review
            await record(conn,job,result)
            await publication_review(conn,settings)
    return {'job_id':str(job['id']),'run_id':str(result['run_id']),'state':'completed','outcome':report['outcome'],
        'trading_authorized':False,'qualification_eligible':False}


async def completed(guard,settings,job,assignment,result):
    """Small published receipt remains usable after verified bulk cache expiry."""
    validate_assignment(job,assignment)
    report=result['report']
    if (digest(report)!=result['report_hash'] or report.get('source_hash')!=job['source_hash']
        or report.get('config_hash')!=job['config_hash'] or report.get('dataset_hash')!=assignment['dataset_hash']
        or report.get('trading_authorized') is not False or report.get('qualification_eligible') is not False
        or report.get('execution_pnl') is not None):raise ValueError('Completed job receipt identity changed')
    artifact=await (await guard.execute("SELECT * FROM research_artifact WHERE run_id=%s AND name='report.json'",(result['run_id'],))).fetchone()
    expected='research/runs/'+str(result['run_id'])+'/output/report.json'
    if not artifact or artifact['relative_path']!=expected or any(artifact[key]!=result['outputs']['report.json'][key] for key in ('sha256','byte_size')):
        raise ValueError('Completed report publication identity changed')
    report_file=path(settings,expected)
    if report_file.stat().st_size!=artifact['byte_size'] or checksum(report_file)!=artifact['sha256'] or read_json(report_file)!=report:
        raise ValueError('Completed report cache checksum changed')
    if job['period']=='revalidation':
        from peritus.research.revalidation import record
        await record(guard.connection,job,result)
    return {'job_id':str(job['id']),'run_id':str(result['run_id']),'state':'completed','outcome':report['outcome'],
        'trading_authorized':False,'qualification_eligible':False}


async def selected(guard,identity=None):
    running=await (await guard.execute("SELECT id FROM research_run_job WHERE state='running' ORDER BY created_at,id LIMIT 1")).fetchone()
    if running:
        if identity is not None and running['id']!=identity:return None
        return await load_job(guard.connection,running['id'])
    if identity is not None:return await load_job(guard.connection,identity)
    row=await (await guard.execute('''SELECT id FROM research_run_job WHERE ready_at<=clock_timestamp()
        AND (state='queued' OR (state='technical_failure' AND attempt<2 AND error_code=ANY(%s)))
        ORDER BY (run_id IS NOT NULL) DESC,(period='revalidation') DESC,created_at,id LIMIT 1''',(list(RETRYABLE),))).fetchone()
    return await load_job(guard.connection,row['id']) if row else None


class JobTiming:
    """One supervised invocation. Never infer worker time from gaps between polls."""
    def __init__(self):
        self.phase='preflight'
        self.last=time.monotonic_ns()//1_000_000
        self.stages={}
        self.facts={}

    def enter(self,phase):
        now=time.monotonic_ns()//1_000_000
        self.stages[self.phase]=self.stages.get(self.phase,0)+now-self.last
        self.last=now
        self.phase=phase

    def failed(self,exc):
        self.facts['stopped_during']=self.phase
        if isinstance(exc,run.IsolatedChildExit):
            self.facts.update(child_returncode=exc.returncode,
                cause='child_signal' if exc.returncode<0 else 'child_exit')
        elif isinstance(exc,run.IsolatedOutputLimitExceeded):self.facts['cause']='output_limit'
        elif isinstance(exc,TimeoutError):self.facts['cause']='timeout'
        elif isinstance(exc,asyncio.CancelledError):self.facts['cause']='interrupted'
        elif isinstance(exc,ResourceUnavailable):self.facts['cause']='resources'
        elif isinstance(exc,INVALID):self.facts['cause']='invalid_evidence'
        else:self.facts['cause']='worker_failure'

    def summary(self):
        self.enter(self.phase)
        return self.facts|{'stage_ms':self.stages.copy(),'elapsed_ms':sum(self.stages.values()),
            'supervisor_lifetime_peak_kib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            'largest_child_lifetime_peak_kib':resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss}


async def work(settings,identity=None,*,scheduled=False):
    if identity is not None and not isinstance(identity,uuid.UUID):raise ValueError('Research job ID must be a UUID')
    boundary=await asyncio.to_thread(check_boundary,settings)
    if boundary['state']!='passed':raise RuntimeError('Queued research requires passing capture boundary preflight')
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn,statement_timeout=30000) as guard:
        if guard is None:return {'state':'waiting','reason':'research_or_retention_active'}
        if scheduled:
            from peritus.research import graph_spec
            from peritus.operations.integrity import auditor_hash
            from peritus.research import admission
            current_source=graph_spec.identity(settings.config_file.parent.parent)
            expected_auditor=auditor_hash(settings.config_file.parent.parent)
            _,reasons=await admission.readiness(guard.connection,current_source,expected_auditor)
            if reasons:return {'state':'waiting','reason':'scheduled_research_not_admitted','reasons':reasons,'trading_authorized':False}
        job=await selected(guard,identity)
        if job is None and identity is None:
            from peritus.research import admission
            admitted=await admission.one(guard,settings)
            if admitted.get('job_id') is None:
                await status(pool,'research_job','waiting','Research waits for original evidence or current source/data/queue admission.',admitted)
                return admitted
            job=await selected(guard)
        if not job:return {'state':'waiting','reason':'no_ready_job_or_unfinished_job_first'}
        # Long input verification/compute already has a supervised heartbeat.
        # Bind it to this original job so the dashboard does not keep showing
        # an older idle/cache-wait observation throughout a real backtest.
        guard.job_id=job['id']
        if job['period']=='revalidation' and not (await (await guard.execute('SELECT research_running FROM control WHERE singleton')).fetchone())['research_running']:
            return {'state':'waiting','reason':'fixed_revalidation_research_paused','trading_authorized':False}
        if scheduled and identity is None and job['engineering_hash'] is None:
            return {'state':'waiting','reason':'manual_job_requires_explicit_recovery','job_id':str(job['id']),'trading_authorized':False}
        if job['engineering_hash'] is not None or scheduled:
            from peritus.research import graph_spec
            from peritus.operations.integrity import auditor_hash
            expected_auditor=auditor_hash(settings.config_file.parent.parent)
            engineering=graph_spec.identity(settings.config_file.parent.parent)
            recovery=None
            if job['engineering_hash'] is not None and engineering!=job['engineering_hash']:
                from peritus.research.job_recovery import reviewed
                assignment=await (await guard.execute('SELECT catalog_hash FROM research_job_assignment WHERE job_id=%s',(job['id'],))).fetchone()
                if assignment is None:
                    # Cache waits intentionally precede DB registration and any
                    # execution attempt. A reviewed recovery must bind the
                    # already assigned on-disk catalog; never create a new one.
                    catalog_path=path(settings,'research/jobs/'+str(job['id'])+'/catalog.json')
                    if not catalog_path.is_file():raise ValueError('Reviewed recovery requires its existing catalog')
                    assignment=await original_assignment(pool,guard,settings,job,register=False,metadata_only=True)
                    await threaded(validate_catalog_file,pool,guard,settings,threading.Event(),catalog_path,job,assignment)
                recovery=reviewed(settings,job,assignment,expected_auditor)
                del assignment
            async def graph_scope(conn):
                from peritus.research.admission import enforce
                await enforce(conn,settings,engineering,expected_auditor)
            guard.scope_check=graph_scope
            await guard.check()
            if recovery:
                from peritus.operations.records import activity
                await activity(guard.connection,'activity','research_job','Reviewed orchestration recovery of original job.',
                    recovery|{'approved_engineering_hash':engineering,'attempt':job['attempt'],
                        'new_trial':False,'attempts_reset':False,'native_auditor_changed':False})
        if job['state']=='cancelled':return {'job_id':str(job['id']),'state':'cancelled','run_id':str(job['run_id']) if job['run_id'] else None}
        if job['state']=='completed':
            result=await (await guard.execute('SELECT * FROM research_job_result WHERE job_id=%s',(job['id'],))).fetchone()
            assignment=await (await guard.execute('SELECT * FROM research_job_assignment WHERE job_id=%s',(job['id'],))).fetchone()
            if not result or not assignment:raise ValueError('Completed queued job lacks its original evidence')
            return await completed(guard,settings,job,assignment,result)
        if job['ready_at']>datetime.now(timezone.utc):return {'job_id':str(job['id']),'state':'waiting','reason':'anchored_period_unsettled'}
        if job['state']=='technical_failure' and (job['attempt']>=2 or job['error_code'] not in RETRYABLE):
            return {'job_id':str(job['id']),'state':'technical_failure','reason':'exhausted_or_invalid_evidence'}
        stopped=threading.Event();cache_locked=False
        preparing=False
        timing=JobTiming()
        outcome='interrupted'

        async def verified_inputs():
            await allow_native_audit()
            timing.enter('verify_packet')

        async def publish_original(assignment,result,**options):
            nonlocal outcome
            timing.enter('publish')
            timing.facts['output_bytes']=sum(item['byte_size'] for item in result['outputs'].values())
            receipt=await publish(pool,guard,settings,job,assignment,result,**options)
            outcome='completed'
            return receipt

        async def wait_for_audit():
            nonlocal outcome
            outcome='waiting'
            return await audit_wait(pool,settings,job,timing.summary())

        async def start_attempt():
            nonlocal job
            await guard.execute("UPDATE research_run_job SET state='running',attempt=attempt+1,error_code=NULL WHERE id=%s",(job['id'],))
            job=await load_job(guard.connection,job['id'])

        async def allow_native_audit():
            nonlocal cache_locked
            if cache_locked:
                await input_unlock(guard)
                cache_locked=False

        try:
            # A multi-GB verification can push the simultaneous full-window
            # audit over its unchanged query deadline. Serialize just packet
            # I/O on the existing audit/cache fence, retaining every hash and
            # original freshness/resource gate. A busy fence spends no attempt.
            cache_locked=await input_lock(guard)
            if not cache_locked:return await wait_for_audit()
            await health(guard,settings)
            previous=await (await guard.execute("SELECT details FROM service_status WHERE name='research_job' AND state='waiting'")).fetchone()
            wait=previous['details'] if previous else {}
            if wait.get('job_id')==str(job['id']) and wait.get('reason') in (
                    'original_input_build_headroom_unavailable','original_result_publication_headroom_unavailable'):
                needed=wait['required_free_bytes']
                if shutil.disk_usage(settings.data_dir).free<needed:
                    raise ResourceUnavailable(wait['reason'],needed)
            await run.status_guard(guard,'research_job','checking','Checking the original queued test and its frozen inputs.',
                {'job_id':str(job['id']),'stage':'input_preflight','trading_authorized':False})
            result=await (await guard.execute('SELECT * FROM research_job_result WHERE job_id=%s',(job['id'],))).fetchone()
            assignment=None
            if result:
                timing.enter('recover_sealed')
                assignment=await publication_assignment(guard,settings,job)
                await allow_native_audit()
                return await publish_original(assignment,result)
            if job['state']=='running':
                # Adopt complete original output before consuming the retry.
                previous=path(settings,'research/jobs/'+str(job['id'])+'/attempts/'+str(job['attempt'])+'/output')
                complete_output=job['run_id'] is not None and all((previous/name).exists() for name in run.OUTPUTS)
                if complete_output:
                    assignment=await publication_assignment(guard,settings,job)
                if assignment and assignment['inputs'] and complete_output:
                    spec=job_spec(job)
                    assignment.pop('catalog',None)
                    await allow_native_audit()
                    timing.enter('verify_packet')
                    manifest,_=await verify_packet(pool,guard,settings,job,spec,
                        path(settings,'research/jobs/'+str(job['id'])+'/input'),assignment['inputs'],assignment['dataset_hash'])
                    cache_locked=await input_lock(guard)
                    if not cache_locked:return await wait_for_audit()
                    timing.enter('recover_output')
                    await seal(guard,settings,job,spec,manifest,previous)
                    await allow_native_audit()
                    result=await (await guard.execute('SELECT * FROM research_job_result WHERE job_id=%s',(job['id'],))).fetchone()
                    del manifest,assignment
                    assignment=await publication_assignment(guard,settings,job)
                    return await publish_original(assignment,result)
                await guard.execute("UPDATE research_run_job SET state='technical_failure',error_code='Interrupted' WHERE id=%s",(job['id'],))
                if job['run_id']:
                    await guard.execute("UPDATE research_run SET state='technical_failure',error_type='Interrupted',finished_at=now() WHERE id=%s AND state='running'",(job['run_id'],))
                if job['attempt']>=2:return {'state':'technical_failure','reason':'attempts_exhausted','job_id':str(job['id'])}
                job=await load_job(guard.connection,job['id'])
            del assignment
            preparing=True
            timing.enter('catalog')
            if await threaded(checksum,pool,guard,settings,stopped,path(settings,job['source_path']))!=job['source_hash']:
                raise ValueError('Original queued source checksum differs')
            assignment=await original_assignment(pool,guard,settings,job,register=False,metadata_only=True)
            timing.facts['catalog_bytes']=assignment['catalog_byte_size']
            timing.enter('inventory')
            reuse_plan,inventory=await input_plan(pool,guard,settings,job,assignment,stopped)
            if reuse_plan is None and (inventory.get('missing_artifacts') or inventory.get('copy_headroom_unavailable')):
                outcome='waiting'
                headroom=inventory.get('copy_headroom_unavailable') is True
                receipt={'state':'waiting','reason':'original_input_copy_headroom_unavailable' if headroom else 'original_input_cache_unavailable','job_id':str(job['id']),
                    'attempt':job['attempt'],**inventory,'trading_authorized':False}
                await status(pool,'research_job','waiting',
                    'Verified original packet awaits copy/output headroom; no execution attempt consumed.' if headroom else
                    'Original input cache is unavailable; no execution attempt consumed.',receipt|{'timing':timing.summary()})
                return receipt
            required_free=inventory.get('required_free_bytes')
            if required_free and shutil.disk_usage(settings.data_dir).free<required_free:
                raise ResourceUnavailable('original_input_build_headroom_unavailable',required_free)
            spec=job_spec(job)
            lookahead=({'lookahead':True} if scheduled and job['period']=='development'
                and job['engineering_hash']==current_source else {})
            if specification_hash(spec)!=job['config_hash'] or job['policy_hash']!=load_policy(settings.config_file.parent).digest:
                raise ValueError('Queued source/configuration/policy differs from the frozen batch')
            base=directory(settings,'research/jobs/'+str(job['id']))
            timing.enter('restore_kernel')
            async with run.pinned_kernel(settings.config_file.parent.parent,path(settings,job['source_path']),job['source_hash'],base) as frozen:
                audit_compatible(settings.config_file.parent.parent.resolve(),frozen)
                # The frozen catalog and the research singleton protect original
                # bytes against eviction. Let native audits refresh admission
                # during a first-time build as well as during packet reuse.
                await allow_native_audit()
                timing.enter('prepare_packet')
                timing.facts['packet_reuse_planned']=reuse_plan is not None
                original,manifest,metadata=await inputs(pool,guard,settings,job,assignment,spec,frozen,stopped,
                    reuse_plan=reuse_plan,before_verification=verified_inputs,**lookahead)
                timing.facts['input_bytes']=sum(item['byte_size'] for item in metadata.values())
                timing.enter('bind')
                preparing=False
                await start_attempt()
                assignment=await original_assignment(pool,guard,settings,job,metadata_only=True)
                await bind_inputs(pool,guard,settings,job,assignment,original,manifest,metadata)
                await bind_run(guard,settings,job,spec,manifest)
                # verify_packet already strips the multi-week source proofs
                # after verifying the full manifest for development jobs.
                job=await load_job(guard.connection,job['id'])
                output=directory(settings,'research/jobs/'+str(job['id'])+'/attempts/'+str(job['attempt'])+'/output')
                await guard.check()
                assignment=await (await guard.execute('SELECT job_id,dataset_hash,inputs FROM research_job_assignment WHERE job_id=%s',(job['id'],))).fetchone()
                timing.enter('check_reuse')
                reused=await reuse_published(pool,guard,settings,job,assignment,output) if not isinstance(spec,RevalidationSpec) else False
                timing.facts['result_reused']=bool(reused)
                if not reused:
                    timing.enter('engine')
                    # The serial worker still owns its original lease. Give
                    # native audit and planning a turn during isolated work.
                    await allow_native_audit()
                    await run.compute(frozen,original,output,pool,guard,settings,kind=spec.kind,**lookahead)
                timing.enter('seal')
                if not cache_locked:
                    # A complete output is adopted on the next call without a
                    # new attempt if an audit currently owns publication I/O.
                    cache_locked=await input_lock(guard)
                    if not cache_locked:return await wait_for_audit()
                await guard.check();await seal(guard,settings,job,spec,manifest,output)
                # Publication reads only the sealed job packet. Large checksum
                # passes must not block the audit that keeps admission fresh.
                await allow_native_audit()
                timing.enter('kernel_cleanup')
            timing.enter('publication_checks')
            # Publication revalidates the durable catalog itself. Release the
            # input manifest before loading that catalog and its own manifest.
            del manifest,assignment
            assignment=await publication_assignment(guard,settings,job)
            result=await (await guard.execute('SELECT * FROM research_job_result WHERE job_id=%s',(job['id'],))).fetchone()
            receipt=await publish_original(assignment,result,**lookahead)
            await resolve(pool,'research_job_failure')
            await status(pool,'research_tools','completed','Original queued research result published; no qualification or trading.',receipt)
            await status(pool,'research_job','completed','Original queued research result published; no qualification or trading.',receipt)
            return receipt
        except BaseException as exc:
            timing.failed(exc)
            outcome='failed'
            stopped.set()
            # A quota or space error can race the successful preflight.
            # Only explicit OS storage exhaustion before binding is a wait.
            # Never treat invalid evidence or a failed computation as free.
            if (preparing and not guard.lost and isinstance(exc,OSError)
                and exc.errno in (errno.ENOSPC,errno.EDQUOT)):
                exc_errno=exc.errno
                await guard.check()
                exc=ResourceUnavailable('preparation_storage_unavailable')
                timing.facts.update(cause='resources',storage_error=errno.errorcode[exc_errno])
            if isinstance(exc,ResourceUnavailable) and not guard.lost and (job['state']!='running'
                    or exc.reason=='original_result_publication_headroom_unavailable'):
                outcome='waiting'
                receipt={'state':'waiting','reason':exc.reason,'job_id':str(job['id']),
                    'attempt':job['attempt'],'trading_authorized':False}
                if exc.required_free_bytes is not None:receipt['required_free_bytes']=exc.required_free_bytes
                await status(pool,'research_job','waiting','Original research waits for resources; no new attempt was started.',receipt|{'timing':timing.summary()})
                return receipt
            if guard.lost:
                # Record the original interruption without changing stale job
                # state or overwriting a successor's service/issue projection.
                from peritus.operations.records import activity
                try:
                    async with asyncio.timeout(5),pool.connection() as conn:
                        await activity(conn,'error','research_job','Original research job lost supervision; evidence and attempts retained.',
                            {'job_id':str(job['id']),'attempt':job['attempt'],'failure_code':guard.failure_code or 'supervision_lost'})
                except Exception:pass
            # A dead guard must not write stale failure state over its successor.
            if not guard.lost:
                try:
                    await guard.check()
                    if preparing and not isinstance(exc,asyncio.CancelledError):
                        # Unexpected errors and invalid artifacts remain bounded;
                        # routine resource waits and lost leases never claim work.
                        await start_attempt()
                    sealed=await (await guard.execute('SELECT 1 FROM research_job_result WHERE job_id=%s',(job['id'],))).fetchone()
                    previous=path(settings,'research/jobs/'+str(job['id'])+'/attempts/'+str(job['attempt'])+'/output')
                    complete_output=job['run_id'] is not None and all((previous/name).is_file() for name in run.OUTPUTS)
                    if not sealed and (not complete_output or isinstance(exc,INVALID)):
                        if isinstance(exc,run.IsolatedOutputLimitExceeded):
                            code='OutputLimitExceeded'
                        elif isinstance(exc,INVALID):
                            code='InvalidEvidence'
                        elif isinstance(exc,asyncio.CancelledError):
                            code='Interrupted'
                        else:
                            code='WorkerFailure'
                        from peritus.operations.records import activity
                        async with guard.connection.transaction():
                            await guard.execute("UPDATE research_run_job SET state='technical_failure',error_code=%s WHERE id=%s AND state='running'",(code,job['id']))
                            if job['run_id']:
                                await guard.execute("UPDATE research_run SET state='technical_failure',error_type=%s,finished_at=now() WHERE id=%s AND state='running'",(code,job['run_id']))
                            await activity(guard.connection,'error','research_job','Original research attempt failed.',
                                {'job_id':str(job['id']),'attempt':job['attempt'],'error_type':type(exc).__name__,
                                 'phase':'input_preparation' if preparing else 'execution_or_publication'})
                    await issue(pool,'research_job_failure','Queued research waits for recovery',
                            'Original source, catalog and input identity are retained. Error type: '+type(exc).__name__+
                            ('. Reason: '+exc.reason if isinstance(exc,ResourceUnavailable) else ''))
                except Exception:pass
            raise
        finally:
            timing.enter('cleanup')
            if cache_locked and not guard.connection.closed:
                try:await input_unlock(guard)
                except BaseException:await guard.connection.close()
            # Pure observability. An unavailable log may never fail or retry a
            # completed publication. Repeated waits use the single status row.
            if outcome!='waiting':
                from peritus.operations.records import activity
                try:
                    details=timing.summary()|{'job_id':str(job['id']),'attempt':job['attempt'],'outcome':outcome}
                    async with asyncio.timeout(3),pool.connection() as conn:
                        await activity(conn,'routine','research_job','Research job stage timings.',details)
                except Exception:pass
