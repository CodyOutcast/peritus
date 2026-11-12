import base64
import copy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path

import pytest
from solders.pubkey import Pubkey

from peritus.data.reconciliation import reconcile_once,SOURCE
from peritus.data.segments import Segments
from peritus.data.solana import Decoder,PUMP
from peritus.db import make_pool


def global_account(decoder,authority):
    disc=next(a['discriminator'] for a in decoder.pump['accounts'] if a['name']=='Global')
    # Reviewed fixed prefix through withdraw_authority. Later fields are not read.
    data=bytes(disc)+bytes([1])+bytes(64)+bytes(40)+bytes(Pubkey.from_string(authority))
    return {'owner':PUMP,'executable':False,'data':[base64.b64encode(data).decode(),'base64']}


@pytest.mark.asyncio
@pytest.mark.parametrize('missing',[False,True])
async def test_reconciliation_verifies_actual_mint_and_preserves_unreadable_gaps(settings,missing):
    fixture=json.loads(Path('tests/fixtures/migration.json').read_text());decoder=Decoder(Path('config'))
    now=datetime.now(timezone.utc);authority='39azUYFWPz3VHgKCf3VChUwbpURdCHRxjWVowf5jUJjg'
    account=global_account(decoder,authority)
    signatures=[{'signature':fixture['signature'],'blockTime':int(now.timestamp()),'err':None}]
    noop=copy.deepcopy(fixture['transaction']);noop['transaction']['signatures'][0]='repeated-noop-receipt'
    noop['meta']['logMessages']=[];noop['meta']['innerInstructions']=[];noop['slot']+=100
    assert decoder.migration_mints(noop)==[fixture['mint']]
    signatures.append({'signature':'repeated-noop-receipt','blockTime':int(now.timestamp()),'err':None})
    if missing:signatures.append({'signature':'unavailable-public-receipt','blockTime':int(now.timestamp()),'err':None})
    class RPC:
        round=0
        async def call(self,method,params):
            if method=='getAccountInfo':return {'value':account,'context':{'slot':1}}
            if method=='getSignaturesForAddress':
                assert params[0]==authority
                if self.round:return []
                self.round+=1;return signatures
            if method=='getTransaction':
                assert params[1]['maxSupportedTransactionVersion']==1
                if params[0]==fixture['signature']:return fixture['transaction']
                if params[0]=='repeated-noop-receipt':return noop
                return None
            raise AssertionError(method)
    rpc=RPC()
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,migration_signature)
                VALUES(%s,'fixture',%s,%s,'incorrect-feed-signature')''',
                (fixture['mint'],now-timedelta(hours=2),now-timedelta(hours=2)))
            await conn.execute('''INSERT INTO coverage_gap(source,started_at,ended_at,reason)
                VALUES('pumpportal',%s,%s,'fixture gap')''',(now-timedelta(hours=1),now-timedelta(minutes=50)))
        segments=Segments(settings.data_dir,source='helius_reconciliation')
        await reconcile_once(settings,pool,rpc,segments,decoder)
        # An empty incremental poll must not erase a prior unreadable interval.
        await reconcile_once(settings,pool,rpc,segments,decoder)
        async with pool.connection() as conn:
            market=await (await conn.execute('SELECT * FROM market')).fetchone()
            gap=await (await conn.execute('SELECT * FROM coverage_gap')).fetchone()
            cursor=await (await conn.execute('SELECT * FROM provider_cursor WHERE source=%s',(SOURCE,))).fetchone()
        assert market['verification_state']=='verified' and market['migration_signature']==fixture['signature']
        assert market['verified_available_at']>=now and market['first_seen']==now-timedelta(hours=2)
        assert bool(gap['recovered_at'])== (not missing)
        assert cursor['cursor']==fixture['signature']
        assert cursor['details']['unavailable']==int(missing)
        assert cursor['details']['unproved']==0 and cursor['details']['unproved_receipts']==[]
        assert not segments.recover()


@pytest.mark.asyncio
async def test_mid_batch_budget_refusal_publishes_receipts_before_pausing(settings):
    from peritus.data.rpc import RPCBudgetExceeded
    fixture=json.loads(Path('tests/fixtures/migration.json').read_text());decoder=Decoder(Path('config'))
    authority='39azUYFWPz3VHgKCf3VChUwbpURdCHRxjWVowf5jUJjg'
    now=datetime.now(timezone.utc)
    class RPC:
        async def call(self,method,params):
            if method=='getAccountInfo':return {'value':global_account(decoder,authority)}
            if method=='getSignaturesForAddress':return [
                {'signature':fixture['signature'],'blockTime':int(now.timestamp()),'err':None},
                {'signature':'not-yet-fetched','blockTime':int(now.timestamp()),'err':None}]
            if method=='getTransaction' and params[0]==fixture['signature']:return fixture['transaction']
            raise RPCBudgetExceeded('Fixture quota stop')
    async with make_pool(settings.database_dsn) as pool:
        segments=Segments(settings.data_dir,source='helius_reconciliation')
        with pytest.raises(RPCBudgetExceeded):await reconcile_once(settings,pool,RPC(),segments,decoder)
        async with pool.connection() as conn:
            market=await (await conn.execute('SELECT verification_state FROM market')).fetchone()
            state=(await (await conn.execute('SELECT details FROM provider_cursor WHERE source=%s',(SOURCE,))).fetchone())['details']
        assert market['verification_state']=='verified'
        assert [p['signature'] for p in state['pending']]==['not-yet-fetched']
        assert not segments.recover()
