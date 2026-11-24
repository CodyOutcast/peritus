"""Reuse exact registered finalized receipts without another provider submission."""
import asyncio
from collections import Counter
import gzip
import hashlib
import io
import json
from pathlib import Path
import time
import zlib

from peritus.research.job_fence import CAPTURE_CACHE_LOCK

MAX_COMPRESSED=2*1024**2
MAX_DECOMPRESSED=2*1024**2


def read_chain(root,artifact,signatures,maximum_bytes=MAX_DECOMPRESSED):
    """A cache miss never substitutes current state for a historical receipt."""
    expected=Path('raw/helius')/(str(artifact['id'])+'.jsonl.gz')
    if Path(artifact['relative_path'])!=expected:raise ValueError('receipt_path')
    root=Path(root).resolve();path=root/expected
    for parent in (path,*path.parents):
        if parent.is_symlink():raise ValueError('receipt_symlink')
        if parent==root:break
    if not 0<artifact['byte_size']<=MAX_COMPRESSED:raise ValueError('receipt_size')
    with path.open('rb') as stream:
        data=stream.read(MAX_COMPRESSED+1)
    if len(data)!=artifact['byte_size'] or hashlib.sha256(data).hexdigest()!=artifact['sha256']:
        raise ValueError('receipt_checksum')
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
        raw=stream.read(maximum_bytes+1)
    if len(raw)>maximum_bytes or not raw.endswith(b'\n'):raise ValueError('receipt_bound')
    lines=raw.splitlines()
    if len(lines)!=artifact['row_count']:raise ValueError('receipt_rows')
    result={}
    for line in lines:
        row=json.loads(line);payload=row['payload'];signature=payload['signature']
        if row['schema_version']!=1 or row['source']!='helius':raise ValueError('receipt_source')
        if signature not in signatures:continue
        transaction=payload['transaction']
        if transaction['transaction']['signatures'][0]!=signature:raise ValueError('receipt_signature')
        if signature in result and result[signature]['transaction']!=transaction:raise ValueError('receipt_conflict')
        result[signature]={'transaction':transaction,'artifact_id':str(artifact['id']),
            'artifact_sha256':artifact['sha256'],'received_at':row['received_at']}
    return result,len(raw)


async def retained_chain(pool,root,signatures):
    """Bounded read under the existing native-cache fence; no hydration or writes."""
    if not signatures:return {},{}
    if len(signatures)>100:raise ValueError('Receipt lookup exceeds one history page')
    refused=Counter();result={}
    async with pool.connection() as guard:
        locked=(await (await guard.execute('SELECT pg_try_advisory_lock(%s) AS locked',
            (CAPTURE_CACHE_LOCK,))).fetchone())['locked'];await guard.commit()
        if not locked:return {},{'cache_reader_busy':1}
        try:
            rows=await (await guard.execute('''SELECT DISTINCT a.id,a.relative_path,a.sha256,a.byte_size,a.row_count
                FROM market m JOIN artifact a ON a.id=m.verification_artifact
                WHERE m.migration_signature=ANY(%s) AND a.kind='raw_chain' AND a.local_pruned_at IS NULL
                ORDER BY a.id LIMIT 100''',(signatures,))).fetchall();await guard.commit()
            remaining=MAX_DECOMPRESSED;deadline=time.monotonic()+2
            for row in rows:
                if remaining<=0 or time.monotonic()>=deadline:
                    refused['lookup_resource_bound']+=1;break
                try:found,size=await asyncio.to_thread(read_chain,root,row,set(signatures),remaining)
                except (OSError,ValueError,KeyError,IndexError,TypeError,EOFError,zlib.error):
                    refused['unusable_local_receipt']+=1;continue
                remaining-=size
                for signature,receipt in found.items():
                    if signature in result and result[signature]['transaction']!=receipt['transaction']:
                        raise ValueError('Registered receipts conflict')
                    result[signature]=receipt
            return result,dict(refused)
        finally:
            try:
                await guard.rollback()
                await guard.execute('SELECT pg_advisory_unlock(%s)',(CAPTURE_CACHE_LOCK,));await guard.commit()
            except BaseException:
                await guard.close()
                raise
