"""Exact cached originals reduce I/O; fake transports never contact providers."""
import copy
from datetime import datetime,timezone
import gzip
import hashlib
import json
from pathlib import Path

import pytest
from psycopg.types.json import Jsonb
from solders.pubkey import Pubkey

from peritus.data.receipts import MAX_DECOMPRESSED,read_chain,retained_chain
from peritus.data import receipts as subject
from peritus.data.reconciliation import reconcile_once,SOURCE
from peritus.data.segments import Segments,register
from peritus.data.solana import Decoder
from peritus.db import make_pool
from peritus.research.job_fence import CAPTURE_CACHE_LOCK
from test_reconciliation import global_account


async def originals(pool,root,count,prefix='retained'):
    decoder=Decoder(Path('config'));fixture=json.loads(Path('tests/fixtures/migration.json').read_text())
    receipts=[];segments=Segments(root,source='helius')
    for index in range(count):
        tx=copy.deepcopy(fixture['transaction']);signature=prefix+'-'+str(index)
        tx['transaction']['signatures'][0]=signature
        tx['meta']['logMessages']=[];tx['meta']['innerInstructions']=[]
        # A distinct feed mint is intentionally not accepted by this receipt.
        mint=str(Pubkey.new_unique());now=datetime.now(timezone.utc)
        async with pool.connection() as conn:
            await conn.execute("INSERT INTO market(mint,source,first_seen,last_seen,migration_signature) VALUES(%s,'fixture',%s,%s,%s)",
                (mint,now,now,signature))
        segments.append({'mint':mint,'signature':signature,'transaction':tx},now)
        receipts.append({'signature':signature,'blockTime':int(now.timestamp()),'err':None})
    manifest=segments.seal();await register(pool,root,manifest,decoder)
    return manifest,receipts


@pytest.mark.asyncio
async def test_registered_originals_reused_with_provenance_and_cache_fence(settings):
    async with make_pool(settings.database_dsn) as pool:
        manifest,entries=await originals(pool,settings.data_dir,2)
        cached,refused=await retained_chain(pool,settings.data_dir,[e['signature'] for e in entries])
        assert len(cached)==2 and not refused
        assert cached['retained-0']['artifact_id']==manifest['id']
        assert cached['retained-0']['artifact_sha256']==manifest['sha256']
        # A conflicting reader prevents the optional cache read, without waiting.
        async with pool.connection() as other:
            await other.execute('SELECT pg_advisory_lock(%s)',(CAPTURE_CACHE_LOCK,));await other.commit()
            try:assert await retained_chain(pool,settings.data_dir,['retained-0'])==({}, {'cache_reader_busy':1})
            finally:await other.execute('SELECT pg_advisory_unlock(%s)',(CAPTURE_CACHE_LOCK,));await other.commit()
        # Reuse preserves the original market provenance and attempts.
        async with pool.connection() as conn:
            rows=await (await conn.execute('SELECT verification_attempts,verification_artifact FROM market')).fetchall()
        assert all(r['verification_attempts']==0 and str(r['verification_artifact'])==manifest['id'] for r in rows)


@pytest.mark.asyncio
async def test_cache_bytes_are_bounded_across_artifacts_not_only_per_file(settings,monkeypatch):
    async with make_pool(settings.database_dsn) as pool:
        manifests=[(await originals(pool,settings.data_dir,1,prefix))[0] for prefix in ('one','two')]
        sizes=[len(gzip.decompress((settings.data_dir/m['relative_path']).read_bytes())) for m in manifests]
        monkeypatch.setattr(subject,'MAX_DECOMPRESSED',max(sizes)+1)
        cached,refused=await retained_chain(pool,settings.data_dir,['one-0','two-0'])
        assert len(cached)==1 and refused=={'unusable_local_receipt':1}


@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['checksum','missing','pruned','symlink','path','signature','rows','expanded'])
async def test_unusable_cache_is_a_miss_and_releases_reader_lock(settings,damage):
    async with make_pool(settings.database_dsn) as pool:
        manifest,entries=await originals(pool,settings.data_dir,1);path=settings.data_dir/manifest['relative_path']
        if damage=='checksum':path.write_bytes(b'corrupt')
        elif damage=='missing':path.unlink()
        elif damage=='pruned':
            async with pool.connection() as conn:await conn.execute('UPDATE artifact SET local_pruned_at=now() WHERE id=%s',(manifest['id'],))
        elif damage=='symlink':
            target=path.with_suffix('.original');path.rename(target);path.symlink_to(target)
        elif damage=='path':
            async with pool.connection() as conn:await conn.execute("UPDATE artifact SET relative_path='../outside' WHERE id=%s",(manifest['id'],))
        else:
            data=json.loads(gzip.decompress(path.read_bytes()).splitlines()[0])
            if damage=='signature':data['payload']['transaction']['transaction']['signatures'][0]='different'
            raw=(json.dumps(data)+'\n').encode() if damage!='expanded' else b' '*MAX_DECOMPRESSED+b'\n'
            compressed=gzip.compress(raw);path.write_bytes(compressed)
            async with pool.connection() as conn:
                await conn.execute('UPDATE artifact SET sha256=%s,byte_size=%s,row_count=%s WHERE id=%s',
                    (hashlib.sha256(compressed).hexdigest(),len(compressed),2 if damage=='rows' else 1,manifest['id']))
        cached,refused=await retained_chain(pool,settings.data_dir,['retained-0'])
        assert cached=={}
        assert refused==({} if damage=='pruned' else {'unusable_local_receipt':1})
        async with pool.connection() as other:
            locked=(await (await other.execute('SELECT pg_try_advisory_lock(%s) AS locked',(CAPTURE_CACHE_LOCK,))).fetchone())['locked']
            assert locked
            await other.execute('SELECT pg_advisory_unlock(%s)',(CAPTURE_CACHE_LOCK,));await other.commit()


@pytest.mark.asyncio
async def test_cached_and_fetched_history_share_original_per_poll_work_allowance(settings):
    decoder=Decoder(Path('config'));authority='39azUYFWPz3VHgKCf3VChUwbpURdCHRxjWVowf5jUJjg'
    async with make_pool(settings.database_dsn) as pool:
        manifest,entries=await originals(pool,settings.data_dir,12)
        now=datetime.now(timezone.utc)
        pending=entries+[{'signature':'new-'+str(i),'blockTime':int(now.timestamp()),'err':None} for i in range(10)]
        async with pool.connection() as conn:
            await conn.execute('INSERT INTO provider_cursor(source,details) VALUES(%s,%s)',
                (SOURCE,Jsonb({'pending':pending,'boundary':False})))
        class RPC:
            calls=[]
            async def call(self,method,params):
                self.calls.append((method,params))
                if method=='getAccountInfo':return {'value':global_account(decoder,authority)}
                assert method=='getTransaction' and params[0].startswith('new-')
                return None
        rpc=RPC();segments=Segments(settings.data_dir,source='helius_reconciliation')
        await reconcile_once(settings,pool,rpc,segments,decoder)
        assert not [c for c in rpc.calls if c[0]=='getTransaction']
        async with pool.connection() as conn:
            state=(await (await conn.execute('SELECT details FROM provider_cursor WHERE source=%s',(SOURCE,))).fetchone())['details']
            status=(await (await conn.execute("SELECT details FROM service_status WHERE name='discovery_reconciliation' ")) .fetchone())['details']
            artifact=await (await conn.execute("SELECT relative_path FROM artifact WHERE kind='raw_reconciliation'")).fetchone()
        assert [e['signature'] for e in state['pending']]==[e['signature'] for e in pending[8:]]
        assert status['receipt_reuse']=={'reused':8,'fetched':0,'refusals':{}}
        receipt=json.loads(gzip.decompress((settings.data_dir/artifact['relative_path']).read_bytes()))['payload']
        assert len(receipt['transactions'])==8
        assert all(t['reused_from']['artifact_sha256']==manifest['sha256'] for t in receipt['transactions'])
        assert state.get('unavailable',0)==0 and state['unproved']>0
        # A mixed next poll still processes only eight total transactions.
        await reconcile_once(settings,pool,rpc,segments,decoder)
        assert len([c for c in rpc.calls if c[0]=='getTransaction'])==4
        async with pool.connection() as conn:
            state=(await (await conn.execute('SELECT details FROM provider_cursor WHERE source=%s',(SOURCE,))).fetchone())['details']
            status=(await (await conn.execute("SELECT details FROM service_status WHERE name='discovery_reconciliation'")).fetchone())['details']
        assert [e['signature'] for e in state['pending']]==['new-'+str(i) for i in range(4,10)]
        assert status['receipt_reuse']=={'reused':4,'fetched':4,'refusals':{}}
        assert state['unavailable']==4 and state['unproved']>0  # No gap acceptance from unknown or ambiguous receipts.


@pytest.mark.asyncio
async def test_cached_prefix_is_published_when_provider_budget_refuses(settings):
    from peritus.data.rpc import RPCBudgetExceeded
    decoder=Decoder(Path('config'));authority='39azUYFWPz3VHgKCf3VChUwbpURdCHRxjWVowf5jUJjg'
    async with make_pool(settings.database_dsn) as pool:
        _,entries=await originals(pool,settings.data_dir,1)
        async with pool.connection() as conn:
            await conn.execute('INSERT INTO provider_cursor(source,details) VALUES(%s,%s)',
                (SOURCE,Jsonb({'pending':entries+[{'signature':'new','err':None}],'boundary':False})))
        class RPC:
            async def call(self,method,params):
                if method=='getAccountInfo':return {'value':global_account(decoder,authority)}
                raise RPCBudgetExceeded('Fixture allowance exhausted')
        with pytest.raises(RPCBudgetExceeded):
            await reconcile_once(settings,pool,RPC(),Segments(settings.data_dir,source='helius_reconciliation'),decoder)
        async with pool.connection() as conn:
            state=(await (await conn.execute('SELECT details FROM provider_cursor WHERE source=%s',(SOURCE,))).fetchone())['details']
        assert state['pending']==[{'signature':'new','err':None}]
        assert len(state['unproved_receipts'])==1
