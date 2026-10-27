"""Once-only private shadow packets. No qualification, signing or provider I/O.

The immutable report/file map commits only after original bytes are durable.
Lost replies reuse that publication; partial transport is delivery work, never a
reason to recalculate a result or reset its prospective window.
"""
import asyncio
from datetime import datetime,timedelta,timezone
import gzip
import json
import os
from pathlib import Path
import shutil
import uuid

from psycopg.types.json import Jsonb

from peritus.execution import shadow,shadow_forward as forward,shadow_operations as ops
from peritus.operations import job_archive
from peritus.operations.boundary import check as check_boundary
from peritus.operations.evaluation_cache import cache_path,verify_copy
from peritus.research.evaluate import durable,fsync_dir
from peritus.research.files import canonical,checksum,write_json
from peritus.research.run import check_resources,source_bundle

FILES=('binding.json','source.tar.gz','runtime.tar.gz','events.jsonl.gz','decisions.jsonl.gz','quotes.jsonl.gz','native.jsonl.gz','report.json')
MAX_STREAM=32*1024**3
MAX_COMPRESSED=8*1024**3


def directory(settings,book_id):
    return cache_path(settings.data_dir,'evaluation/shadow/'+str(book_id),('evaluation/shadow',))


def identity(path):
    if path.is_symlink() or not path.is_file():raise ValueError('Shadow packet file is not regular')
    size=path.stat().st_size
    limit=MAX_COMPRESSED if path.name.endswith('.jsonl.gz') else 32*1024**2
    if size>limit:raise ValueError('Shadow packet exceeds its fixed byte bound')
    return {'sha256':checksum(path),'byte_size':size}


def verify_publication(row):
    report=row['report']
    if (row['report_hash']!=shadow.digest(report) or report['head_hash']!=row['head_hash']
        or forward.utc(report['as_of'])!=row['as_of'] or report.get('qualification_eligible') is not False
        or any(report.get(key) is not False for key in ('quote_shadow_accepted','fill_authorized','trading_authorized'))
        or any(report.get('numeric_gate',{}).get(key) is not False for key in ('execution_accepted','operational_ok','qualification_eligible','trading_authorized'))
        or any(report.get('summary',{}).get(key) is not False for key in ('qualification_eligible','quote_shadow_accepted','fill_authorized','trading_authorized'))
        or set(row['files'])!=set(FILES)):
        raise shadow.ShadowError('shadow_publication_identity_changed')


async def stream_rows(conn,settings,path,sql,params,*,maximum_rows,maximum_row_bytes=4*1024**2):
    """Bounded gzip, deterministic metadata, one SQL snapshot under root lock."""
    count=0;size=0
    with path.open('xb') as output,gzip.GzipFile(filename='',fileobj=output,mode='wb',mtime=0) as compressed:
        async with conn.cursor(name='shadow_packet_'+uuid.uuid4().hex) as cursor:
            await cursor.execute(sql,params)
            while rows:=await cursor.fetchmany(16):
                check_resources(settings)
                for row in rows:
                    # Normalize SQL timestamps/UUIDs/Decimals without accepting
                    # model-provided paths, code or arbitrary serialization.
                    value=json.loads(json.dumps(row,default=lambda item:item.isoformat() if isinstance(item,datetime) else str(item)))
                    data=canonical(value)+b'\n';count+=1;size+=len(data)
                    if count>maximum_rows or size>MAX_STREAM or len(data)>maximum_row_bytes:
                        raise ValueError('Shadow packet row/stream bound exceeded')
                    compressed.write(data)
                compressed.flush()
                if output.tell()>MAX_COMPRESSED:raise ValueError('Compressed shadow packet bound exceeded')
        compressed.close();output.flush();os.fsync(output.fileno())
    return count


async def stage_packet(conn,settings,book_id,report,destination):
    book,current=await ops.recover(conn,book_id,lock=True)
    if current['head_hash']!=report['head_hash']:raise shadow.ShadowError('shadow_packet_head_changed')
    session=await (await conn.execute('''SELECT c.*,s.armed_at,b.policy FROM shadow_session s
        JOIN finalist_commitment c ON c.id=s.finalist_id JOIN research_batch b ON b.id=c.batch_id WHERE s.book_id=%s''',(book_id,))).fetchone()
    binding={'version':'private_shadow_packet_v2','book':book,
        'session':json.loads(json.dumps(session,default=lambda item:item.isoformat() if isinstance(item,datetime) else str(item))),
        'sequence':current['sequence'],'head_hash':current['head_hash'],'report_hash':shadow.digest(report),
        'as_of':report['as_of'],'qualification_eligible':False,'trading_authorized':False}
    write_json(destination/'binding.json',binding);write_json(destination/'report.json',report)
    source=cache_path(settings.data_dir,session['relative_path'],('research/runs',))
    if checksum(source)!=book['source_hash']:raise shadow.ShadowError('shadow_original_source_changed')
    shutil.copyfile(source,destination/'source.tar.gz')
    source_bundle(settings.config_file.parent.parent,destination/'runtime.tar.gz')
    await stream_rows(conn,settings,destination/'events.jsonl.gz',
        'SELECT * FROM shadow_event WHERE book_id=%s AND sequence<=%s ORDER BY sequence',(book_id,current['sequence']),maximum_rows=100000)
    await stream_rows(conn,settings,destination/'decisions.jsonl.gz',
        'SELECT * FROM shadow_decision WHERE book_id=%s ORDER BY decision_at',(book_id,),maximum_rows=4320)
    closed=await (await conn.execute('SELECT closed_at FROM shadow_book_close WHERE book_id=%s',(book_id,))).fetchone()
    end=min(forward.utc(report['as_of']),closed['closed_at']) if closed else forward.utc(report['as_of'])
    await stream_rows(conn,settings,destination/'quotes.jsonl.gz',QUOTE_PACKET_SQL,
        (book['wallet'],book['source_run_id'],book['variant_id'],forward.utc(book['created_at']),end),
        maximum_rows=100000,maximum_row_bytes=16*1024**2)
    await stream_rows(conn,settings,destination/'native.jsonl.gz','''SELECT row_to_json(s) AS snapshot,
        collection_round_identity(s.id) AS input_hash,
        coalesce((SELECT json_agg(a ORDER BY a.kind,a.id) FROM artifact a WHERE a.id=s.id OR (a.first_received=r.first_received
          AND a.kind IN ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity'))),'[]') AS artifacts,
        coalesce((SELECT json_agg(a ORDER BY a.id) FROM collection_audit a WHERE a.round_id=s.id),'[]') AS audits
        FROM snapshot_round s JOIN artifact r ON r.id=s.id WHERE s.due_at>=%s AND s.due_at<%s
        ORDER BY s.due_at''',
        (session['begins_at']-timedelta(minutes=book['spec']['warmup_minutes']+6),session['ends_at']),maximum_rows=4570)
    durable(destination)
    return {name:identity(destination/name) for name in FILES}


# Keep the existing eight-file archive. Typed rows retain complete original
# observers and deduplicated program bytes, rather than dangling SQL references.
# One program bank is bounded to8MiB before base64; only this stream permits a
# 16MiB row. Total stream/compressed limits and host admission remain unchanged.
QUOTE_PACKET_SQL='''WITH operations AS (
    SELECT * FROM jupiter_build_operation o WHERE o.wallet=%s AND o.source_run_id=%s AND o.variant_id=%s
      AND o.created_at>=%s AND o.created_at<=%s),
 requests AS (SELECT j.* FROM jupiter_request j JOIN operations o ON o.id=j.operation_id),
 cores AS (SELECT p.* FROM execution_account_probe p JOIN requests j ON j.id=p.request_id),
 measurements AS (SELECT m.* FROM execution_simulation_attempt m JOIN cores p ON p.id=m.probe_id),
 finals AS (SELECT f.* FROM execution_final_simulation f JOIN measurements m ON m.id=f.measurement_id),
 programs AS (SELECT c.* FROM execution_program_probe c JOIN cores p ON p.id=c.probe_id),
 accepted AS (SELECT a.* FROM execution_acceptance a JOIN finals f ON f.id=a.final_id),
 reviews AS (SELECT r.* FROM execution_semantics_review r WHERE r.hash IN (
    SELECT semantics_review_hash FROM finals UNION SELECT review_hash FROM accepted)),
 blobs AS (SELECT d.* FROM execution_program_data d WHERE d.data_sha256 IN (
    SELECT item->>'data_ref' FROM programs c CROSS JOIN LATERAL
      jsonb_array_elements(coalesce(c.packet->'bank'->'values','[]'::jsonb)) item))
 SELECT 'operation' AS kind,o.id::text AS identity,jsonb_build_object('operation',to_jsonb(o),
    'requests',coalesce((SELECT jsonb_agg(to_jsonb(j) ORDER BY attempt) FROM requests j WHERE j.operation_id=o.id),'[]'::jsonb)) AS body
    FROM operations o
 UNION ALL SELECT 'core',id::text,to_jsonb(p) FROM cores p
 UNION ALL SELECT 'measurement',id::text,to_jsonb(m) FROM measurements m
 UNION ALL SELECT 'final',id::text,to_jsonb(f) FROM finals f
 UNION ALL SELECT 'program',id::text,to_jsonb(c) FROM programs c
 UNION ALL SELECT 'technical_acceptance',final_id::text,to_jsonb(a) FROM accepted a
 UNION ALL SELECT 'owner_review',hash,to_jsonb(r) FROM reviews r
 UNION ALL SELECT 'program_data',data_sha256,jsonb_build_object('data_sha256',data_sha256,
    'byte_size',byte_size,'data_base64',encode(data,'base64')) FROM blobs
 ORDER BY kind,identity'''


async def delivery(conn,settings,row):
    """Register original private bytes with the existing encrypted transport."""
    verify_publication(row);root=directory(settings,row['book_id'])
    for name,expected in row['files'].items():
        relative=str((root/name).relative_to(settings.data_dir))
        old=await (await conn.execute('SELECT * FROM shadow_artifact WHERE book_id=%s AND name=%s',(row['book_id'],name))).fetchone()
        if old:
            if old['relative_path']!=relative or any(old[key]!=expected[key] for key in ('sha256','byte_size')):
                raise shadow.ShadowError('shadow_artifact_identity_changed')
            path=cache_path(settings.data_dir,relative,('evaluation/shadow',))
            if path.exists():verify_copy(settings.data_dir,relative,expected,('evaluation/shadow',))
            elif not old['verified_remote_at']:raise ValueError('Original shadow packet requires verified hydration')
            continue
        verify_copy(settings.data_dir,relative,expected,('evaluation/shadow',))
        check_resources(settings)
        target=settings.data_dir/'job-archive/objects'/expected['sha256']
        required=0 if target.exists() else expected['byte_size']
        if shutil.disk_usage(settings.data_dir).free<required+settings.policy['collection']['local_disk_floor_bytes']:
            raise RuntimeError('Shadow packet transport waits for protected disk headroom')
        # Same content-addressed private transport used by original research
        # packets; no second cloud client, bucket, identity or archive process.
        await asyncio.to_thread(job_archive.stage,settings,relative,expected)
        await conn.execute('''INSERT INTO shadow_artifact(book_id,name,sha256,byte_size,relative_path,stage_path)
            VALUES(%s,%s,%s,%s,%s,%s)''',(row['book_id'],name,expected['sha256'],expected['byte_size'],relative,
                'job-archive/objects/'+expected['sha256']))
    return {'book_id':str(row['book_id']),'head_hash':row['head_hash'],'report_hash':row['report_hash'],
        'state':'published_unqualified','qualification_eligible':False,'trading_authorized':False}


async def publish(pool,settings,book_id):
    boundary=await asyncio.to_thread(check_boundary,settings)
    if boundary['state']!='passed':raise shadow.ShadowError('shadow_publication_boundary_preflight')
    async with pool.connection() as conn:
        # Use disclosure-before-root ordering, matching private chronological
        # publication, then retain one consistent original financial view.
        await conn.execute('SELECT pg_advisory_xact_lock(71933509)')
        old=await (await conn.execute('SELECT * FROM shadow_publication WHERE book_id=%s',(book_id,))).fetchone()
        if old:return (await delivery(conn,settings,old))|{'deduplicated':True}
        book,current=await ops.recover(conn,book_id,lock=True)
        now=datetime.now(timezone.utc)
        session=await (await conn.execute('''SELECT c.* FROM shadow_session s JOIN finalist_commitment c ON c.id=s.finalist_id
            WHERE s.book_id=%s''',(book_id,))).fetchone()
        if not session or now<session['ends_at']:raise shadow.ShadowError('shadow_publication_waits_for_complete_period')
        check_resources(settings);report=await forward.coverage(conn,settings,book_id,now=now)
        root=directory(settings,book_id);parent=root.parent
        missing=[p for p in (parent,*parent.parents) if p!=settings.data_dir and p.is_relative_to(settings.data_dir) and not p.exists()]
        for item in reversed(missing):item.mkdir(mode=0o700);fsync_dir(item.parent)
        if parent.stat().st_mode&0o077:raise ValueError('Shadow packet parent must remain private')
        staging=parent/('.packet-'+uuid.uuid4().hex);staging.mkdir(mode=0o700)
        try:
            files=await stage_packet(conn,settings,book_id,report,staging)
            if root.exists():
                # Uncommitted leftovers must never replace a prior packet.
                # Move them aside; only the committed DB identity is authority.
                os.replace(root,parent/('.uncommitted-'+uuid.uuid4().hex))
            os.replace(staging,root);fsync_dir(parent)
            row=await (await conn.execute('''INSERT INTO shadow_publication(book_id,finalist_id,sequence,head_hash,as_of,report,report_hash,files)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',(book_id,session['id'],current['sequence'],current['head_hash'],now,
                    Jsonb(report),shadow.digest(report),Jsonb(files)))).fetchone()
        finally:
            if staging.exists():shutil.rmtree(staging)
    # Publication/disclosure is committed. Transport failure never reruns it.
    async with pool.connection() as conn:return (await delivery(conn,settings,row))|{'deduplicated':False}
