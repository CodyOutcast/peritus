import hashlib
import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import urlparse
import uuid

from qcloud_cos import CosConfig, CosS3Client

from peritus.settings import Settings


def client(settings: Settings):
    if settings.missing_cos:
        raise ValueError("Missing COS configuration: " + ", ".join(settings.missing_cos))
    options = dict(Region=settings.cos_region, SecretId=settings.cos_secret_id.get_secret_value(),
                   SecretKey=settings.cos_secret_key.get_secret_value(), Scheme="https",
                   Token=settings.cos_security_token.get_secret_value() or None,
                   Timeout=15)
    endpoint = settings.cos_endpoint.get_secret_value()
    if endpoint:
        parsed = urlparse(endpoint if "://" in endpoint else "https://"+endpoint)
        if parsed.scheme != "https" or parsed.username or parsed.password or parsed.query or parsed.path not in ("", "/"):
            raise ValueError("COS endpoint must be an HTTPS endpoint without credentials or a path")
        # Bucket URLs are derivable from the native SDK's region/bucket fields.
        derived = f"{settings.cos_bucket}.cos.{settings.cos_region}.myqcloud.com"
        if parsed.hostname != derived:
            if parsed.hostname != f"cos.{settings.cos_region}.myqcloud.com":
                raise ValueError("COS endpoint does not match configured bucket/region")
    return CosS3Client(CosConfig(**options))


def put_verified(settings: Settings, key: str, data: bytes, expected_sha256: str):
    if not key.startswith("peritus/") or hashlib.sha256(data).hexdigest() != expected_sha256:
        raise ValueError("Invalid project key or local artifact checksum")
    store = client(settings)
    store.put_object(Bucket=settings.cos_bucket, Key=key, Body=data,
                     Metadata={"sha256": expected_sha256}, ServerSideEncryption="AES256")
    verify_remote(store, settings, key, expected_sha256,expected_size=len(data))


def verify_remote(store, settings: Settings, key: str, expected_sha256: str,*,expected_size=None):
    stream = store.get_object(Bucket=settings.cos_bucket, Key=key)["Body"].get_raw_stream()
    try:
        if expected_size is None:checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        else:
            digest=hashlib.sha256();size=0
            while chunk:=stream.read(min(1024**2,expected_size-size+1)):
                size+=len(chunk)
                if size>expected_size:raise ValueError('COS read-back exceeds registered length')
                digest.update(chunk)
            if size!=expected_size:raise ValueError('COS read-back checksum/length mismatch')
            checksum=digest.hexdigest()
    finally:
        stream.close()
    if checksum != expected_sha256:
        raise ValueError("COS read-back checksum mismatch")


def put_file_verified(settings: Settings, key: str, path: Path, expected_sha256: str):
    with path.open("rb") as source:
        checksum = hashlib.file_digest(source, "sha256").hexdigest()
    if not key.startswith("peritus/") or checksum != expected_sha256:
        raise ValueError("Invalid project key or local file checksum")
    store = client(settings)
    write_file_object(store,settings,key,path,expected_sha256)
    verify_remote(store, settings, key, expected_sha256,expected_size=path.stat().st_size)


def put_new_backup_verified(settings: Settings, key: str, path: Path):
    """Create the identity of a uniquely named, newly written dump in one pass.

    Unlike existing evidence, this dump has no previously registered digest.
    Keep the same encrypted upload and full remote length/SHA-256 readback;
    refuse a replacement or mutation of the local original before publication.
    """
    if (not re.fullmatch(r'peritus-\d{8}T\d{6}Z-[0-9a-f]{32}\.dump',path.name)
        or key!='peritus/backups/dumps/'+path.name or path.is_symlink() or not path.is_file()):
        raise ValueError('Invalid new backup identity')
    def identity(st):return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns
    logger=logging.getLogger('peritus.backup');phase=time.monotonic()
    with path.open('rb') as source:
        original=os.fstat(source.fileno())
        checksum=hashlib.file_digest(source,'sha256').hexdigest()
        if identity(os.fstat(source.fileno()))!=identity(original):
            raise ValueError('New backup changed while hashing')
    if path.is_symlink() or identity(path.stat())!=identity(original):
        raise ValueError('New backup changed before upload')
    logger.info('backup_phase hash_seconds=%.3f',time.monotonic()-phase)
    phase=time.monotonic();store=client(settings)
    write_file_object(store,settings,key,path,checksum)
    logger.info('backup_phase upload_seconds=%.3f',time.monotonic()-phase)
    phase=time.monotonic()
    verify_remote(store,settings,key,checksum,expected_size=original.st_size)
    logger.info('backup_phase readback_seconds=%.3f',time.monotonic()-phase)
    if path.is_symlink() or identity(path.stat())!=identity(original):
        raise ValueError('New backup changed during delivery')
    return checksum,original.st_size


def write_file_object(store,settings,key,path,expected_sha256):
    # COS simple PUT is capped at5GB. One8MiB multipart stream also bounds
    # memory and supports the existing8GiB evidence limit without extra workers.
    options={'Bucket':settings.cos_bucket,'Key':key,'Metadata':{'sha256':expected_sha256},'ServerSideEncryption':'AES256'}
    if path.stat().st_size>8*1024**2:
        store.upload_file(LocalFilePath=str(path),PartSize=8,MAXThread=1,EnableMD5=True,**options)
    else:
        with path.open('rb') as stream:store.put_object(Body=stream,**options)


def roundtrip(settings: Settings):
    key = f"peritus/operations/setup-check/{uuid.uuid4()}.txt"
    data = b"Peritus isolated-prefix connectivity check\n"
    try:
        put_verified(settings, key, data, hashlib.sha256(data).hexdigest())
    finally:
        client(settings).delete_object(Bucket=settings.cos_bucket, Key=key)
    return "COS encrypted upload/read-back/checksum/delete passed"


async def archive_pending(pool, settings: Settings, limit: int = 20):
    import asyncio
    if settings.missing_cos:
        return 0
    # Reserve a bounded slice for queued packets so continuous native capture
    # cannot starve original-source/result delivery indefinitely.
    from peritus.operations.job_archive import archive_pending as archive_jobs
    from peritus.operations.shadow_archive import archive_pending as archive_shadow
    allowance=min(4,max(1,limit//4)) if limit>0 else 0
    total=await archive_jobs(pool,settings,min(2,allowance)) if allowance else 0
    if allowance-total:total+=await archive_shadow(pool,settings,allowance-total)
    if allowance-total:
        from peritus.operations.job_archive import packet_pending
        total+=await packet_pending(pool,settings,allowance-total,'history')
    async with pool.connection() as conn:
        rows = await (await conn.execute("SELECT * FROM artifact WHERE verified_remote_at IS NULL ORDER BY created_at LIMIT %s", (max(0,limit-total),))).fetchall()
    for row in rows:
        path = (settings.data_dir / row["relative_path"]).resolve()
        if not path.is_relative_to(settings.data_dir.resolve()):
            raise ValueError("Artifact escapes storage root")
        data = await asyncio.to_thread(path.read_bytes)
        # Preserve the durable artifact layout for every implemented source/kind.
        key = "peritus/" + row["relative_path"]
        async with pool.connection() as conn:
            await conn.execute("UPDATE artifact SET upload_attempts=upload_attempts+1 WHERE id=%s", (row["id"],))
        await asyncio.to_thread(put_verified, settings, key, data, row["sha256"])
        async with pool.connection() as conn:
            await conn.execute("UPDATE artifact SET remote_key=%s,verified_remote_at=now() WHERE id=%s", (key, row["id"]))
        total += 1
    # Research evidence has a separate publisher/ledger. The archive identity
    # can update only delivery fields, never research verdicts or checksums.
    remaining=max(0,limit-total)
    if remaining:
        async with pool.connection() as conn:
            reports=await (await conn.execute('''SELECT a.* FROM research_artifact a
                JOIN research_run r ON r.id=a.run_id WHERE a.verified_remote_at IS NULL
                AND r.state='completed' ORDER BY r.created_at,a.name LIMIT %s''',(remaining,))).fetchall()
        for row in reports:
            path=(settings.data_dir/row['relative_path']).resolve()
            if not path.is_relative_to((settings.data_dir/'research/runs').resolve()):
                raise ValueError('Research evidence escapes its storage root')
            # Identical research inputs/source/configs share one verified COS
            # object. Per-run manifests keep their own logical identity/path.
            key='peritus/research/objects/'+row['sha256']
            async with pool.connection() as conn:
                await conn.execute('UPDATE research_artifact SET upload_attempts=upload_attempts+1 WHERE run_id=%s AND name=%s',
                    (row['run_id'],row['name']))
                shared=await (await conn.execute('''SELECT remote_key FROM research_artifact WHERE sha256=%s
                    AND byte_size=%s AND verified_remote_at IS NOT NULL AND remote_key=%s LIMIT 1''',
                    (row['sha256'],row['byte_size'],key))).fetchone()
            if shared:
                def check_shared():
                    if path.stat().st_size!=row['byte_size']:raise ValueError('Shared local artifact length mismatch')
                    with path.open('rb') as source:
                        if hashlib.file_digest(source,'sha256').hexdigest()!=row['sha256']:raise ValueError('Shared local artifact checksum mismatch')
                await asyncio.to_thread(check_shared)
            else:await asyncio.to_thread(put_file_verified,settings,key,path,row['sha256'])
            async with pool.connection() as conn:
                await conn.execute('UPDATE research_artifact SET remote_key=%s,verified_remote_at=now() WHERE run_id=%s AND name=%s',
                    (key,row['run_id'],row['name']))
            total+=1
    remaining=max(0,limit-total)
    if remaining:total+=await archive_evaluations(pool,settings,remaining)
    return total


async def archive_evaluations(pool,settings,limit):
    """Only released public copies; the collector cannot enter private scratch."""
    import asyncio
    async with pool.connection() as conn:
        rows=await (await conn.execute('''SELECT a.* FROM evaluation_artifact a JOIN evaluation_release p ON p.run_id=a.run_id
            WHERE a.verified_remote_at IS NULL ORDER BY p.published_at,a.name LIMIT %s''',(limit,))).fetchall()
    for row in rows:
        path=(settings.data_dir/row['relative_path']).resolve()
        if not path.is_relative_to((settings.data_dir/'research/evaluations').resolve()):raise ValueError('Evaluation archive escapes publication root')
        if path.stat().st_size!=row['byte_size']:raise ValueError('Evaluation archive length mismatch')
        key='peritus/research/objects/'+row['sha256']
        async with pool.connection() as conn:
            await conn.execute('UPDATE evaluation_artifact SET upload_attempts=upload_attempts+1 WHERE run_id=%s AND name=%s',(row['run_id'],row['name']))
        await asyncio.to_thread(put_file_verified,settings,key,path,row['sha256'])
        async with pool.connection() as conn:
            await conn.execute('UPDATE evaluation_artifact SET remote_key=%s,verified_remote_at=now() WHERE run_id=%s AND name=%s',(key,row['run_id'],row['name']))
    return len(rows)
