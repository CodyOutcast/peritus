"""Atomically publish a derived Parquet artifact inside its evidence transaction."""
import hashlib
import os
import uuid

import polars as pl


async def parquet(conn, root, manifest, kind, rows, version):
    if not rows:
        return
    identity=uuid.uuid5(uuid.UUID(manifest['id']),kind+'-'+version)
    directory=root/'normalized'/kind
    directory.mkdir(parents=True,exist_ok=True,mode=0o750)
    destination=directory/f'{identity}.parquet'
    frame=pl.DataFrame(rows,infer_schema_length=None)
    if destination.exists():
        if pl.read_parquet(destination).to_dicts()!=frame.to_dicts():
            raise ValueError('Derived artifact conflicts with replay')
    else:
        temporary=destination.with_suffix('.tmp')
        frame.write_parquet(temporary,compression='zstd')
        with temporary.open('rb') as stream:os.fsync(stream.fileno())
        os.replace(temporary,destination)
        descriptor=os.open(directory,os.O_DIRECTORY)
        try:os.fsync(descriptor)
        finally:os.close(descriptor)
    with destination.open('rb') as stream:
        checksum=hashlib.file_digest(stream,'sha256').hexdigest()
    await conn.execute('''INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,
        first_received,last_received) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING''',
        (identity,kind,str(destination.relative_to(root)),checksum,destination.stat().st_size,
         len(rows),manifest['first_received'],manifest['last_received']))
