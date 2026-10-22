from datetime import datetime,timedelta,timezone
import hashlib
import io
import json
import os
from pathlib import Path
import uuid

import pytest
from pydantic import SecretStr

from peritus.db import make_pool
from peritus.operations.maintenance import expire_activity,remove_cached,market_cache
from peritus.operations.hydrate import restore_file
from peritus.research.registry import load_idea,register_idea

NOW=datetime(2026,10,20,12,tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_tiered_expiry_preserves_unresolved_incidents_and_permanent_ideas(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            await register_idea(conn,load_idea(Path('config')))
            for name,age in [('activity',8),('routine',15),('error',31)]:
                await conn.execute("INSERT INTO activity_log(importance,service,message,created_at) VALUES(%s,'fixture','expired',%s)",(name,NOW-timedelta(days=age)))
                await conn.execute("INSERT INTO activity_log(importance,service,message,created_at) VALUES(%s,'fixture','recent',%s)",(name,NOW-timedelta(days=1)))
            await conn.execute("INSERT INTO issue(code,severity,summary,action) VALUES('unresolved','critical','fixture','retain')")
            await conn.execute("INSERT INTO activity_log(importance,service,message,issue_code,created_at) VALUES('error','fixture','incident','unresolved',%s)",(NOW-timedelta(days=90),))
            assert await expire_activity(conn,settings,NOW)==3
            assert (await (await conn.execute('SELECT count(*) AS n FROM activity_log')).fetchone())['n']==4
            assert (await (await conn.execute('SELECT count(*) AS n FROM alpha_idea')).fetchone())['n']==1
            await conn.execute("UPDATE issue SET resolved_at=%s WHERE code='unresolved'",(NOW-timedelta(days=1),))
            assert await expire_activity(conn,settings,NOW)==0
            assert await expire_activity(conn,settings,NOW+timedelta(days=31))==4


def old_file(path,body=b'fixture'):
    path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(body)
    old=(NOW-timedelta(days=40)).timestamp();os.utime(path,(old,old))
    return hashlib.sha256(body).hexdigest()


def test_pruning_requires_integrity_and_never_follows_symlinks_or_touches_open_receipts(tmp_path):
    root=tmp_path;path=root/'raw/helius/fixture.jsonl.gz';digest=old_file(path)
    opening=path.with_suffix('').with_suffix('.open');opening.write_bytes(b'uncommitted')
    assert not remove_cached(root,str(path.relative_to(root)),digest,7,NOW,('raw','normalized'))
    opening.unlink()
    with pytest.raises(ValueError,match='checksum'):remove_cached(root,str(path.relative_to(root)),'0'*64,7,NOW,('raw','normalized'))
    assert path.exists()
    outside=root/'private.jsonl.gz';old_file(outside)
    alias=root/'raw/alias';alias.symlink_to(outside.parent,target_is_directory=True)
    with pytest.raises(ValueError):remove_cached(root,'raw/alias/private.jsonl.gz',digest,7,NOW,('raw',))
    assert remove_cached(root,str(path.relative_to(root)),digest,7,NOW,('raw','normalized'))
    assert outside.exists() and not path.exists()


@pytest.mark.asyncio
async def test_market_cache_evicts_only_old_remote_verified_copies_and_keeps_manifests(settings):
    old=NOW-timedelta(days=40)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for index,verified in enumerate([True,False]):
                path=settings.data_dir/f'raw/helius/{index}.jsonl.gz';digest=old_file(path)
                await conn.execute('''INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,first_received,last_received,remote_key,verified_remote_at)
                    VALUES(%s,'raw_chain',%s,%s,7,1,%s,%s,%s,%s)''',(uuid.uuid4(),str(path.relative_to(settings.data_dir)),digest,old,old,
                    'peritus/'+str(path.relative_to(settings.data_dir)),old if verified else None))
        result=await market_cache(pool,settings,NOW)
        assert result['files_evicted']==1
        assert not (settings.data_dir/'raw/helius/0.jsonl.gz').exists()
        assert (settings.data_dir/'raw/helius/1.jsonl.gz').exists()
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM artifact')).fetchone())['n']==2
            await conn.execute('SELECT pg_advisory_lock(71933506)');await conn.commit()
            assert (await market_cache(pool,settings,NOW))['skipped']=='research_active'
            await conn.execute('SELECT pg_advisory_unlock(71933506)')


def test_hydration_streams_checksums_atomically_and_pins_restored_copy(settings,monkeypatch):
    from peritus.operations import hydrate
    body=b'original captured evidence';digest=hashlib.sha256(body).hexdigest()
    row={'relative_path':'raw/helius/fixture.jsonl.gz','sha256':digest,'byte_size':len(body),
         'remote_key':'peritus/raw/helius/fixture.jsonl.gz','verified_remote_at':NOW}
    class Store:
        def get_object(self,**kwargs):
            return {'Body':type('Body',(),{'get_raw_stream':lambda _:io.BytesIO(body)})()}
    monkeypatch.setattr(hydrate,'client',lambda _:Store())
    assert restore_file(settings,row,('raw','normalized'))
    assert (settings.data_dir/row['relative_path']).read_bytes()==body
    assert not remove_cached(settings.data_dir,row['relative_path'],digest,len(body),datetime.now(timezone.utc),('raw',))
    assert not restore_file(settings,row,('raw','normalized'))
    bad=row|{'relative_path':'raw/helius/bad.jsonl.gz','sha256':'0'*64}
    with pytest.raises(ValueError,match='checksum'):restore_file(settings,bad,('raw','normalized'))
    assert not (settings.data_dir/bad['relative_path']).exists()


@pytest.mark.asyncio
async def test_identical_research_contents_share_one_verified_remote_object(settings,monkeypatch):
    from peritus.operations import cos
    settings=settings.model_copy(update={'cos_bucket':'fixture','cos_region':'fixture',
        'cos_secret_id':SecretStr('fixture'),'cos_secret_key':SecretStr('fixture')})
    body=b'{"fixture":true}';digest=hashlib.sha256(body).hexdigest();uploads=[]
    def upload(settings,key,path,expected):
        assert hashlib.sha256(path.read_bytes()).hexdigest()==expected
        uploads.append(key)
    monkeypatch.setattr(cos,'put_file_verified',upload)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for i in range(2):
                identity=uuid.uuid4();directory=f'research/runs/{identity}'
                path=settings.data_dir/directory/'input/spec.json';path.parent.mkdir(parents=True);path.write_bytes(body)
                await conn.execute('''INSERT INTO research_run(id,identity_hash,kind,state,outcome,search_family,config_hash,
                    source_hash,dataset_hash,relative_path,config) VALUES(%s,%s,'factor_screen','completed','insufficient_evidence',
                    'fixture',%s,%s,%s,%s,'{}')''',(identity,str(i)*64,'a'*64,'b'*64,'c'*64,directory))
                await conn.execute('''INSERT INTO research_artifact(run_id,name,relative_path,sha256,byte_size)
                    VALUES(%s,'spec.json',%s,%s,%s)''',(identity,str(path.relative_to(settings.data_dir)),digest,len(body)))
        assert await cos.archive_pending(pool,settings)==2
        assert uploads==['peritus/research/objects/'+digest]
        async with pool.connection() as conn:
            rows=await (await conn.execute('SELECT remote_key,verified_remote_at FROM research_artifact')).fetchall()
            assert all(row['verified_remote_at'] and row['remote_key']==uploads[0] for row in rows)
