"""Fixed private queued-job file transport; neither model tools nor verdicts."""
import asyncio
from datetime import datetime,timedelta,timezone
import hashlib
import os
from pathlib import Path
import stat
import tempfile

from peritus.research.files import canonical,checksum

PREFIX='peritus/research/job-objects/'
LOCK=71933535


def local(settings,relative):
    root=settings.data_dir.resolve();path=settings.data_dir/relative
    if not path.resolve().is_relative_to(root):raise ValueError('Job archive path escapes storage root')
    for part in (path,*path.parents):
        if part==settings.data_dir:break
        if part.is_symlink():raise ValueError('Job archive path contains a symlink')
    return path


def transfer_root(settings):
    root=local(settings,'job-archive');info=root.lstat()
    if (not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode)!=0o2750
        or any(key in ('system.posix_acl_access','system.posix_acl_default') for key in os.listxattr(root))):
        raise ValueError('Private job transport layout rejected')
    objects=root/'objects'
    if not objects.exists():
        objects.mkdir(mode=0o750)
        # The deployed setgid parent and 0027 service umask supply 2750.
        # Avoid requesting an already inherited setgid bit under hardening.
        if stat.S_IMODE(objects.stat().st_mode)!=0o2750:objects.chmod(0o2750)
    child=objects.lstat()
    if (not stat.S_ISDIR(child.st_mode) or child.st_uid!=info.st_uid or child.st_gid!=info.st_gid
        or stat.S_IMODE(child.st_mode)!=0o2750 or os.geteuid()!=info.st_uid
        or any(key in ('system.posix_acl_access','system.posix_acl_default') for key in os.listxattr(objects))):
        raise ValueError('Private job transport identity rejected')
    return objects


def stage(settings,relative,identity):
    original=local(settings,relative);objects=transfer_root(settings);target=objects/identity['sha256']
    if not original.is_file() or original.stat().st_size!=identity['byte_size']:
        raise ValueError('Original job archive checksum/length rejected')
    if target.exists() or target.is_symlink():
        if checksum(original)!=identity['sha256']:
            raise ValueError('Original job archive checksum/length rejected')
        if target.is_symlink() or not target.is_file() or target.stat().st_size!=identity['byte_size'] or checksum(target)!=identity['sha256']:
            raise ValueError('Existing job transport object is corrupt')
        os.utime(target,None);return
    with tempfile.NamedTemporaryFile(prefix='.stage-',dir=objects,delete=False) as stream:
        temporary=Path(stream.name);digest=hashlib.sha256();size=0
        try:
            with original.open('rb') as source:
                while chunk:=source.read(1024**2):
                    size+=len(chunk)
                    if size>identity['byte_size']:raise ValueError('Growing job archive refused')
                    digest.update(chunk);stream.write(chunk)
            if size!=identity['byte_size'] or digest.hexdigest()!=identity['sha256']:raise ValueError('Job archive changed during staging')
            stream.flush();os.fsync(stream.fileno());os.chmod(temporary,0o440);os.replace(temporary,target)
            descriptor=os.open(objects,os.O_DIRECTORY)
            try:os.fsync(descriptor)
            finally:os.close(descriptor)
        finally:temporary.unlink(missing_ok=True)


def verify_shared_source(settings,relative,identity):
    """A remote-verified content address needs no duplicate transport file."""
    original=local(settings,relative)
    if not original.is_file() or original.stat().st_size!=identity['byte_size']:
        raise ValueError('Original job archive checksum/length rejected')
    from peritus.research.evaluate import cold_checksum
    observed=cold_checksum(original) if identity['byte_size']>64*1024**2 else checksum(original)
    if observed!=identity['sha256']:
        raise ValueError('Original job archive checksum/length rejected')


async def binding(conn,job_id,phase,name):
    job=await (await conn.execute('SELECT source_path,source_hash FROM research_run_job WHERE id=%s',(job_id,))).fetchone()
    if not job:raise ValueError('Unknown job archive')
    base='research/jobs/'+str(job_id)
    if phase=='source' and name=='source.tar.gz':return job['source_path'],{'sha256':job['source_hash']}
    if phase=='assignment' and name=='catalog.json':
        assignment=await (await conn.execute('SELECT catalog FROM research_job_assignment WHERE job_id=%s',(job_id,))).fetchone()
        if assignment:
            data=canonical(assignment['catalog'])+b'\n'
            return base+'/catalog.json',{'sha256':hashlib.sha256(data).hexdigest(),'byte_size':len(data)}
    elif phase=='input':
        # The original catalog is tens of MiB and irrelevant to a registered
        # input identity. Never detoast/serialize it for each archive member.
        assignment=await (await conn.execute('SELECT inputs FROM research_job_assignment WHERE job_id=%s',(job_id,))).fetchone()
        if assignment and assignment['inputs'] and name in assignment['inputs']:
            return base+'/input/'+name,assignment['inputs'][name]
    elif phase=='output':
        result=await (await conn.execute('SELECT ordinal,outputs FROM research_job_result WHERE job_id=%s',(job_id,))).fetchone()
        if result and name in result['outputs']:
            return base+'/attempts/'+str(result['ordinal'])+'/output/'+name,result['outputs'][name]
    raise ValueError('Job archive file is not bound by original evidence')


async def register(conn,settings,job_id,phase,names):
    for name in names:
        relative,identity=await binding(conn,job_id,phase,name)
        if 'byte_size' not in identity:identity=identity|{'byte_size':local(settings,relative).stat().st_size}
        key=int.from_bytes(bytes.fromhex(identity['sha256'])[:4],signed=True)
        await conn.execute('SELECT pg_advisory_xact_lock(%s,%s)',(LOCK,key))
        old=await (await conn.execute('SELECT * FROM research_job_archive WHERE job_id=%s AND phase=%s AND name=%s',(job_id,phase,name))).fetchone()
        if old:
            if any(old[field]!=identity[field] for field in ('sha256','byte_size')) or old['relative_path']!=relative:
                raise ValueError('Registered job archive identity changed')
            continue
        shared=await (await conn.execute('''SELECT 1 FROM research_job_archive
            WHERE sha256=%s AND byte_size=%s AND verified_remote_at IS NOT NULL LIMIT 1''',
            (identity['sha256'],identity['byte_size']))).fetchone()
        # archive_pending already reuses a durable verified remote receipt for
        # the same content address under this hash lock. Preserve independent
        # verification of the local original, but never recopy a multi-GB
        # object that will not be uploaded again.
        task=asyncio.create_task(asyncio.to_thread(verify_shared_source if shared else stage,settings,relative,identity))
        try:await asyncio.shield(task)
        finally:
            # Cancellation cannot leave an unjoined filesystem writer behind.
            while not task.done():
                try:await asyncio.shield(task)
                except asyncio.CancelledError:continue
                except Exception:break
            if not task.cancelled():task.exception()
        await conn.execute('''INSERT INTO research_job_archive(job_id,phase,name,sha256,byte_size,relative_path,stage_path)
            VALUES(%s,%s,%s,%s,%s,%s,%s)''',(job_id,phase,name,identity['sha256'],identity['byte_size'],relative,
                'job-archive/objects/'+identity['sha256']))


def upload(settings,row):
    from peritus.operations.cos import client,write_file_object,verify_remote
    path=local(settings,row['stage_path'])
    root=local(settings,'job-archive');objects=local(settings,'job-archive/objects');root_info=root.lstat()
    for value,mode in ((root,0o2750),(objects,0o2750),(path,0o440)):
        info=value.lstat()
        if (stat.S_IMODE(info.st_mode)!=mode or info.st_uid!=root_info.st_uid or info.st_gid!=root_info.st_gid
            or any(key in ('system.posix_acl_access','system.posix_acl_default') for key in os.listxattr(value))):
            raise ValueError('Job transport permissions rejected')
    if row['stage_path']!='job-archive/objects/'+row['sha256'] or path.stat().st_size!=row['byte_size'] or checksum(path)!=row['sha256']:
        raise ValueError('Job transport object checksum/length rejected')
    store=client(settings);key=PREFIX+row['sha256']
    write_file_object(store,settings,key,path,row['sha256'])
    verify_remote(store,settings,key,row['sha256'],expected_size=row['byte_size'])


async def archive_pending(pool,settings,limit):
    async with pool.connection() as conn:
        # A fixed bounded transport operation cannot run concurrently on the
        # same hash; nonblocking locks admit other objects without waiting.
        rows=await (await conn.execute('''SELECT * FROM research_job_archive WHERE verified_remote_at IS NULL
            ORDER BY created_at,job_id,phase,name LIMIT %s''',(limit,))).fetchall()
    total=0
    for row in rows:
        key=int.from_bytes(bytes.fromhex(row['sha256'])[:4],signed=True)
        async with pool.connection() as conn:
            acquired=await (await conn.execute('SELECT pg_try_advisory_lock(%s,%s) AS held',(LOCK,key))).fetchone()
            await conn.commit()
            if not acquired['held']:continue
            try:
                current=await (await conn.execute('SELECT * FROM research_job_archive WHERE job_id=%s AND phase=%s AND name=%s',
                    (row['job_id'],row['phase'],row['name']))).fetchone()
                if current['verified_remote_at'] is not None:continue
                shared=await (await conn.execute('SELECT 1 FROM research_job_archive WHERE sha256=%s AND byte_size=%s AND verified_remote_at IS NOT NULL LIMIT 1',
                    (row['sha256'],row['byte_size']))).fetchone()
                await conn.execute('UPDATE research_job_archive SET upload_attempts=upload_attempts+1 WHERE job_id=%s AND phase=%s AND name=%s',
                    (row['job_id'],row['phase'],row['name']))
                await conn.commit()  # Unknown/failed transfers keep their attempt.
                task=asyncio.create_task(asyncio.to_thread(upload,settings,row)) if not shared else None
                if task:
                    try:await asyncio.shield(task)
                    finally:
                        while not task.done():
                            try:await asyncio.shield(task)
                            except asyncio.CancelledError:continue
                            except Exception:break
                        if not task.cancelled():task.exception()
                await conn.execute('UPDATE research_job_archive SET remote_key=%s,verified_remote_at=clock_timestamp() WHERE job_id=%s AND phase=%s AND name=%s',
                    (PREFIX+row['sha256'],row['job_id'],row['phase'],row['name']))
                await conn.commit();total+=1
            finally:
                try:
                    await conn.rollback();await conn.execute('SELECT pg_advisory_unlock(%s,%s)',(LOCK,key));await conn.commit()
                except BaseException:
                    await conn.close();raise
    return total



async def packet_pending(pool,settings,limit,kind):
    table,idcol={"shadow":("shadow_artifact","book_id"),"history":("historical_artifact","export_hash")}[kind]
    async with pool.connection() as conn:
        rows=await (await conn.execute(f'SELECT * FROM {table} WHERE verified_remote_at IS NULL ORDER BY created_at,{idcol},name LIMIT %s',(limit,))).fetchall()
    total=0
    for row in rows:
        key=int.from_bytes(bytes.fromhex(row['sha256'])[:4],signed=True)
        async with pool.connection() as conn:
            locked=(await (await conn.execute('SELECT pg_try_advisory_lock(%s,%s) AS locked',(LOCK,key))).fetchone())['locked']
            await conn.commit()
            if not locked:continue
            try:
                current=await (await conn.execute(f'SELECT * FROM {table} WHERE {idcol}=%s AND name=%s',(row[idcol],row['name']))).fetchone()
                if current['verified_remote_at']:continue
                shared=await (await conn.execute('''SELECT verified_remote_at FROM historical_artifact
                    WHERE sha256=%s AND byte_size=%s AND verified_remote_at IS NOT NULL
                    UNION ALL SELECT verified_remote_at FROM shadow_artifact
                    WHERE sha256=%s AND byte_size=%s AND verified_remote_at IS NOT NULL
                    UNION ALL SELECT verified_remote_at FROM research_job_archive
                    WHERE sha256=%s AND byte_size=%s AND verified_remote_at IS NOT NULL LIMIT 1''',
                    (row['sha256'],row['byte_size'],row['sha256'],row['byte_size'],row['sha256'],row['byte_size']))).fetchone()
                await conn.execute(f'UPDATE {table} SET upload_attempts=upload_attempts+1 WHERE {idcol}=%s AND name=%s',(row[idcol],row['name']))
                await conn.commit()
                if not shared:
                    task=asyncio.create_task(asyncio.to_thread(upload,settings,row))
                    try:await asyncio.shield(task)
                    finally:
                        while not task.done():
                            try:await asyncio.shield(task)
                            except asyncio.CancelledError:continue
                            except Exception:break
                        if not task.cancelled():task.exception()
                await conn.execute(f'UPDATE {table} SET remote_key=%s,verified_remote_at=clock_timestamp() WHERE {idcol}=%s AND name=%s',
                    (PREFIX+row['sha256'],row[idcol],row['name']))
                await conn.commit();total+=1
            finally:
                try:
                    await conn.rollback();await conn.execute('SELECT pg_advisory_unlock(%s,%s)',(LOCK,key));await conn.commit()
                except BaseException:await conn.close();raise
    return total


def restore_plan(conn,job_id,phase,name):
    row=conn.execute('SELECT * FROM research_job_archive WHERE job_id=%s AND phase=%s AND name=%s',(job_id,phase,name)).fetchone()
    if not row or row['verified_remote_at'] is None or row['remote_key']!=PREFIX+row['sha256']:
        raise ValueError('No verified original job archive')
    job=conn.execute('SELECT * FROM research_run_job WHERE id=%s',(job_id,)).fetchone()
    base='research/jobs/'+str(job_id)
    if phase=='source':
        if name!='source.tar.gz' or row['sha256']!=job['source_hash']:raise ValueError('Job source archive identity mismatch')
        expected=job['source_path']
    elif phase=='assignment':
        assignment=conn.execute('SELECT * FROM research_job_assignment WHERE job_id=%s',(job_id,)).fetchone()
        if not assignment or name!='catalog.json':raise ValueError('Job catalog identity missing')
        data=canonical(assignment['catalog'])+b'\n'
        if hashlib.sha256(data).hexdigest()!=row['sha256'] or len(data)!=row['byte_size']:raise ValueError('Job catalog archive identity mismatch')
        expected=base+'/catalog.json'
    else:
        assignment=conn.execute('SELECT * FROM research_job_assignment WHERE job_id=%s',(job_id,)).fetchone()
        result=conn.execute('SELECT * FROM research_job_result WHERE job_id=%s',(job_id,)).fetchone()
        metadata=assignment['inputs'] if phase=='input' else result['outputs'] if phase=='output' and result else {}
        if name not in metadata or any(row[key]!=metadata[name][key] for key in ('sha256','byte_size')):raise ValueError('Job restore packet identity mismatch')
        expected=base+('/input/'+name if phase=='input' else '/attempts/'+str(result['ordinal'])+'/output/'+name)
    if row['relative_path']!=expected:raise ValueError('Job restore path identity mismatch')
    return row


async def prune(conn,settings,now=None):
    """Evaluator maintenance only; verified old duplicate bytes, never facts."""
    from peritus.operations.maintenance import remove_cached
    now=now or datetime.now(timezone.utc);policy=settings.policy['storage'];removed=0
    cutoff=now-timedelta(days=policy['local_cache_days'])
    rows=await (await conn.execute('''SELECT sha256,max(byte_size) AS byte_size FROM (SELECT sha256,byte_size,verified_remote_at,created_at,stage_pruned_at FROM research_job_archive
          UNION ALL SELECT sha256,byte_size,verified_remote_at,created_at,stage_pruned_at FROM shadow_artifact
          UNION ALL SELECT sha256,byte_size,verified_remote_at,created_at,stage_pruned_at FROM historical_artifact) all_packets
        GROUP BY sha256 HAVING bool_and(verified_remote_at IS NOT NULL) AND max(created_at)<%s
        AND bool_or(stage_pruned_at IS NULL) ORDER BY max(created_at) LIMIT %s''',(cutoff,policy['prune_batch_files']))).fetchall()
    for row in rows:
        key=int.from_bytes(bytes.fromhex(row['sha256'])[:4],signed=True)
        if not (await (await conn.execute('SELECT pg_try_advisory_xact_lock(%s,%s) AS held',(LOCK,key))).fetchone())['held']:continue
        if await (await conn.execute('''SELECT 1 FROM research_job_archive WHERE sha256=%s AND verified_remote_at IS NULL
            UNION ALL SELECT 1 FROM shadow_artifact WHERE sha256=%s AND verified_remote_at IS NULL
            UNION ALL SELECT 1 FROM historical_artifact WHERE sha256=%s AND verified_remote_at IS NULL LIMIT 1''',(row['sha256'],)*3)).fetchone():continue
        target=local(settings,'job-archive/objects/'+row['sha256'])
        if target.exists():
            if target.stat().st_mtime>=(now-timedelta(days=1)).timestamp():continue
            if not target.is_file() or target.stat().st_size!=row['byte_size'] or checksum(target)!=row['sha256']:
                raise ValueError('Corrupt transport object is retained')
            target.unlink();descriptor=os.open(target.parent,os.O_DIRECTORY)
            try:os.fsync(descriptor)
            finally:os.close(descriptor)
        await conn.execute('UPDATE research_job_archive SET stage_pruned_at=%s WHERE sha256=%s AND stage_pruned_at IS NULL',(now,row['sha256']))
        for table in ('shadow_artifact','historical_artifact'):
            await conn.execute(f'UPDATE {table} SET stage_pruned_at=%s WHERE sha256=%s AND stage_pruned_at IS NULL',(now,row['sha256']))
        removed+=1
    originals=await (await conn.execute('''SELECT a.* FROM research_job_archive a JOIN research_run_job j ON j.id=a.job_id
        WHERE j.state='completed' AND j.finished_at<%s AND a.original_pruned_at IS NULL
        AND ((a.phase='input' AND a.name='rounds.jsonl.gz') OR (a.phase='output' AND a.name='decisions.jsonl.gz'))
        AND (SELECT count(*) FROM research_job_archive x WHERE x.job_id=j.id AND x.verified_remote_at IS NOT NULL)=9
        ORDER BY j.finished_at,a.phase,a.name LIMIT %s''',(cutoff,policy['prune_batch_files']))).fetchall()
    for row in originals:
        if await asyncio.to_thread(remove_cached,settings.data_dir,row['relative_path'],row['sha256'],row['byte_size'],now,('research/jobs',)):
            await conn.execute('UPDATE research_job_archive SET original_pruned_at=%s WHERE job_id=%s AND phase=%s AND name=%s',
                (now,row['job_id'],row['phase'],row['name']))
            removed+=1
    return removed+await prune_private_packets(conn,settings,now)


async def prune_private_packets(conn,settings,now):
    """Immutable publications survive verified, old bulk-cache eviction."""
    from peritus.operations.maintenance import remove_cached
    removed=0;policy=settings.policy['storage'];cutoff=now-timedelta(days=policy['local_cache_days'])
    for table,parent,idcol,folder,bulk,count in (
        ('historical_artifact','historical_export','export_hash','evaluation/history',('export.tar.gz','rounds.jsonl.gz'),6),
        ('shadow_artifact','shadow_publication','book_id','evaluation/shadow',('events.jsonl.gz','decisions.jsonl.gz','quotes.jsonl.gz','native.jsonl.gz'),8)):
        rows=await (await conn.execute(f"""SELECT a.* FROM {table} a JOIN {parent} p USING({idcol})
            WHERE p.published_at<%s AND a.private_pruned_at IS NULL AND a.name=ANY(%s)
            AND (SELECT count(*) FROM {table} x WHERE x.{idcol}=p.{idcol} AND x.verified_remote_at IS NOT NULL
                AND x.remote_key='peritus/research/job-objects/'||x.sha256)=%s
            ORDER BY p.published_at,a.name LIMIT %s""",(cutoff,list(bulk),count,policy['prune_batch_files']))).fetchall()
        for row in rows:
            if await asyncio.to_thread(remove_cached,settings.data_dir,row['relative_path'],row['sha256'],row['byte_size'],now,(folder,)):
                await conn.execute(f'UPDATE {table} SET private_pruned_at=%s WHERE {idcol}=%s AND name=%s',(now,row[idcol],row['name']))
                removed+=1
    return removed
