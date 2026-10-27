"""Synthetic finalized RPC/history/control fixtures; public wire, no signing.

Positive local coherence is not provider authenticity or financial acceptance.
"""
import base64
import asyncio
from copy import deepcopy
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import SecretStr
import pytest

from peritus.data.rpc import ReadOnlyRPC,RPCError
from peritus.data.solana import TOKEN,TOKEN_2022
from peritus.db import make_pool
from peritus.execution import accounts,wallet_reconciliation as reconciliation,wallet_source,wallet_ledger
from peritus.execution.wallet_ledger import LedgerError
from peritus.execution.wallet_ledger_store import LedgerStore
from peritus.execution.wallet_risk_store import RiskStore
from peritus.execution import wallet_risk
from peritus.research.files import canonical
from test_wallet_ledger import WALLET,KEYS,MINT,BLOCK,OTHER_BLOCK,PUBLIC,anchor,packet,proof as finality_proof,check_restore
from test_execution_signature import run_node,raw_signed,public_wire
from test_account_evidence import envelope


def token_account(units=50):
    from solders.pubkey import Pubkey
    raw=bytearray(165);raw[:32]=bytes(Pubkey.from_string(MINT));raw[32:64]=bytes(Pubkey.from_string(WALLET))
    raw[64:72]=units.to_bytes(8,'little');raw[108]=1
    return envelope(raw,lamports=2)


def mint_account():
    raw=bytearray(82);raw[36:44]=(1000).to_bytes(8,'little');raw[44]=6;raw[45]=1
    return envelope(raw)


def make_proof(*,holding=False,slot=20,from_slot=10):
    at=datetime.now(timezone.utc);native=anchor(893 if holding else 1000)['response']['value'][0]
    before={program:{'context':{'slot':slot-1},'value':[]} for program in reconciliation.PROGRAMS}
    after={program:{'context':{'slot':slot+1},'value':[]} for program in reconciliation.PROGRAMS}
    bank={WALLET:native};addresses={WALLET}
    if holding:
        row={'pubkey':KEYS[1],'account':token_account()}
        before[TOKEN]['value']=[deepcopy(row)];after[TOKEN]['value']=[deepcopy(row)]
        bank[KEYS[1]]=token_account();bank[MINT]=mint_account();addresses.add(KEYS[1])
    history={address:[{'before':None,'rows':[]}] for address in addresses}
    if holding:
        row={'signature':PUBLIC['signature'],'slot':11,'err':None,'confirmationStatus':'finalized','blockTime':None,'memo':None}
        history={address:[{'before':None,'rows':[deepcopy(row)]},{'before':PUBLIC['signature'],'rows':[]}] for address in addresses}
    keys=sorted(bank)
    return {'version':'finalized_wallet_reconciliation_v1','wallet':WALLET,'genesis_hash':accounts.GENESIS,
        'started_at':at.isoformat(),'observed_at':at.isoformat(),'from_slot':from_slot,'before':before,'after':after,
        'core':{'keys':keys,'response':{'context':{'slot':slot},'value':[bank[key] for key in keys]},
            'block':{'blockhash':OTHER_BLOCK,'previousBlockhash':BLOCK,'parentSlot':slot-1,'blockTime':int(at.timestamp())}},'history':history}


def signed_intent(database,release_id=None,*,mint=MINT,minimum='50'):
    script="""
      import {readFileSync} from 'node:fs';import {Client} from 'pg';import {randomUUID} from 'node:crypto';
      import {Store} from './src/store.ts';import {sha} from './src/journal.ts';import {intent,quote} from './test/fixtures.ts';
      const c=new Client(JSON.parse(process.env.PERITUS_JOURNAL_TEST_CONFIG));await c.connect();
      const p=JSON.parse(readFileSync('./test/fixtures/published-v0.json','utf8')),unsigned=Buffer.from(p.transaction_base64,'base64');unsigned.fill(0,1,65);
      const s=new Store(c),id=await s.reserve({...intent(process.argv[1]),mint:process.argv[2],minimumOutput:process.argv[4],...(process.argv[3]?{release:process.argv[3]}:{})});
      await s.append(id,randomUUID(),quote(new Date().toISOString()));
      await s.append(id,randomUUID(),{kind:'simulated',candidate:{messageHash:p.message_sha256,unsignedWireHash:sha(unsigned),effectsHash:'4'.repeat(64),lastValidBlockHeight:100}});
      await c.end();console.log(JSON.stringify({id}));
    """
    identity=run_node(database,script,WALLET,mint,str(release_id) if release_id else '',minimum)['id']
    with psycopg.connect(database,row_factory=dict_row) as conn:raw_signed(conn,identity,public_wire())
    return identity


def prepared(database,holding=False):
    store=LedgerStore(database);store.create(WALLET,anchor(),'a'*64)
    if holding:
        signed_intent(database);p=packet();rid=store.retain(WALLET,p,BLOCK,0)
        store.append(WALLET,uuid.uuid4(),{'kind':'apply','receipt_id':rid})
        store.append(WALLET,uuid.uuid4(),{'kind':'finalize','receipt_id':rid,'proof':finality_proof(p)})
    return store


def test_flat_and_held_reconciliation_are_derived_from_original_history_and_one_control_bank(database):
    store=prepared(database,holding=True);p=make_proof(holding=True)
    result=store.reconcile(WALLET,uuid.uuid4(),p);report=result['result']['reconciliation']
    assert report['complete'] and not report['separate_enumerations_are_atomic']
    assert not report['metadata_signature_verified'] and not report['trading_authorized']
    s=result['state'];assert s['history_complete'] and not s['reconciliation_required']
    assert s['wallet_lamports']=='893' and s['positions'][MINT]['basis_lamports']=='105'
    assert s['reconciled']['account_facts'][KEYS[1]]['amount']=='50'
    assert LedgerStore(database).inspect(WALLET)['state']==s
    # The accepted cutoff consumes the entire bank, including same-slot late
    # transaction inserts; old source results cannot be added behind the bank.
    same=packet(20,wallet_before=893,wallet_after=888,units_before=50,units_after=50,rent_before=2,rent_after=2,failed=True)
    rid=store.retain(WALLET,same,OTHER_BLOCK,3)
    refused=store.append(WALLET,uuid.uuid4(),{'kind':'apply','receipt_id':rid})
    assert not refused['result']['applied'] and not refused['state']['history_complete']
    assert refused['state']['wallet_lamports']=='893'


@pytest.mark.parametrize('fault',['wallet_balance','token_balance','delegate','close_authority','frozen','mint_authority',
    'bank_control_missing','history_receipt_missing','after_balance_changed','index_account_missing'])
def test_missing_effects_controls_and_unstable_discovery_remain_incomplete(database,fault):
    store=prepared(database,holding=True);p=make_proof(holding=True)
    values=dict(zip(p['core']['keys'],p['core']['response']['value'],strict=True))
    if fault=='wallet_balance':values[WALLET]['lamports']+=1
    if fault=='token_balance':
        raw=bytearray(base64.b64decode(values[KEYS[1]]['data'][0]));raw[64:72]=(51).to_bytes(8,'little');values[KEYS[1]]['data'][0]=base64.b64encode(raw).decode()
    if fault in ('delegate','close_authority','frozen'):
        raw=bytearray(base64.b64decode(values[KEYS[1]]['data'][0]))
        if fault=='delegate':raw[72:76]=(1).to_bytes(4,'little')
        if fault=='close_authority':raw[129:133]=(1).to_bytes(4,'little')
        if fault=='frozen':raw[108]=2
        values[KEYS[1]]['data'][0]=base64.b64encode(raw).decode()
    if fault=='mint_authority':
        raw=bytearray(base64.b64decode(values[MINT]['data'][0]));raw[:4]=(1).to_bytes(4,'little');values[MINT]['data'][0]=base64.b64encode(raw).decode()
    if fault=='bank_control_missing':p['core']['response']['value'][p['core']['keys'].index(MINT)]=None
    if fault=='history_receipt_missing':
        for address in p['history']:p['history'][address]=[{'before':None,'rows':[]}]
    if fault=='after_balance_changed':p['after'][TOKEN]['value'][0]['account']['lamports']+=1
    if fault=='index_account_missing':p['after'][TOKEN]['value']=[]
    result=store.reconcile(WALLET,uuid.uuid4(),p)
    assert not result['result']['reconciliation']['complete'] and result['result']['reconciliation']['reasons']
    assert not result['state']['history_complete'] and result['state']['reconciliation_required']
    assert LedgerStore(database).inspect(WALLET)['state']['positions'][MINT]['basis_lamports']=='105'


def test_history_requires_token_addresses_explicit_cutoff_and_canonical_cursor(database):
    store=prepared(database,holding=True)
    for fault in ('wallet_only','missing_cutoff','cursor','repeated_signature','wrong_finality','stale_bank'):
        p=make_proof(holding=True)
        if fault=='wallet_only':del p['history'][KEYS[1]]
        if fault=='missing_cutoff':p['history'][WALLET].pop()
        if fault=='cursor':p['history'][WALLET][1]['before']=None
        if fault=='repeated_signature':p['history'][WALLET][0]['rows']*=2
        if fault=='wrong_finality':p['history'][WALLET][0]['rows'][0]['confirmationStatus']='confirmed'
        if fault=='stale_bank':p['core']['block']['blockTime']-=121
        with pytest.raises((LedgerError,ValueError)):store.reconcile(WALLET,uuid.uuid4(),p)
    assert store.inspect(WALLET)['state']['wallet_lamports']=='893'


def test_restart_refusal_recovery_preserves_originals_and_complete_dump_restore(database,tmp_path):
    store=prepared(database);p=make_proof();identity=uuid.uuid4();done=store.reconcile(WALLET,identity,p)
    assert done['state']['history_complete'] and store.reconcile(WALLET,identity,p)['deduplicated']
    store.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'restart'})
    assert not store.inspect(WALLET)['state']['history_complete']
    new=make_proof(slot=21,from_slot=20);new['before'][TOKEN]['context']['slot']=20
    new['before'][TOKEN_2022]['context']['slot']=20
    result=store.reconcile(WALLET,uuid.uuid4(),new)
    assert result['state']['history_complete'] and not result['state']['issues']
    risk=RiskStore(database);risk.create(WALLET,risk_policy(),'a'*64)
    risk.record_wallet(WALLET,uuid.uuid4(),result['event_id']);risk_before=risk.inspect(WALLET)
    before=store.inspect(WALLET);dump=tmp_path/'reconciliation.dump'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),database],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(database,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',database,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    assert LedgerStore(database).inspect(WALLET)==before;check_restore(database)
    assert RiskStore(database).inspect(WALLET)==risk_before


class RPCFixture:
    def __init__(self,p,transaction=None):self.p=p;self.transaction=transaction;self.calls=[];self.failure=None
    def __call__(self,request):
        body=json.loads(request.content);method=body['method'];params=body['params'];self.calls.append(body)
        if method==self.failure:raise httpx.ReadTimeout('fixture private provider URL must not be retained')
        p=self.p
        if method=='getGenesisHash':result=accounts.GENESIS
        elif method=='getTokenAccountsByOwner':
            assert params[0]==WALLET and params[2]['commitment']=='finalized' and params[2]['encoding']=='base64'
            stage='after' if params[2]['minContextSlot']==p['core']['response']['context']['slot'] else 'before'
            result=p[stage][params[1]['programId']]
        elif method=='getMultipleAccounts':
            assert params[0]==p['core']['keys'] and params[1]['commitment']=='finalized';result=p['core']['response']
        elif method=='getBlock':
            if params[1]['transactionDetails']=='none':result=p['core']['block']
            else:result=finality_proof(self.transaction)['block']
        elif method=='getSignaturesForAddress':
            pages=p['history'][params[0]];result=next(page['rows'] for page in pages if page['before']==params[1].get('before'))
            assert params[1]['commitment']=='finalized' and params[1]['limit']==reconciliation.PAGE_SIZE
        elif method=='getSignatureStatuses':
            assert params==[[PUBLIC['signature']],{'searchTransactionHistory':True}]
            result=finality_proof(self.transaction)['status_response']
        elif method=='getTransaction':
            assert params[0]==PUBLIC['signature'] and params[1]['encoding']=='base64';result=self.transaction
        else:raise AssertionError(method)
        return httpx.Response(200,json={'jsonrpc':'2.0','id':1,'result':result})


def source_settings(settings):
    policy=deepcopy(settings.policy);policy['capture']['rpc_interval_seconds']=0
    return settings.model_copy(update={'policy':policy,'trading_wallet_address':WALLET,'helius_api_key':SecretStr('fixture-wallet-read-key')})


@pytest.mark.asyncio
async def test_actual_rpc_adapter_derives_flat_inventory_history_and_charged_calls(settings):
    settings=source_settings(settings);store=prepared(settings.database_dsn);fake=RPCFixture(make_proof())
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
        result=await wallet_source.run(pool,settings,WALLET,client=client)
    assert result['state']=='reconciled',result
    assert result['rpc_attempts']==8 and not result['trading_authorized']
    assert store.inspect(WALLET)['state']['history_complete']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        usage=conn.execute("SELECT details FROM provider_cursor WHERE source LIKE 'helius_rpc_%'").fetchone()['details']
        assert usage['execution_calls']==8 and usage['calls']==8
        assert 'fixture-wallet-read-key' not in str(conn.execute('SELECT command FROM execution_wallet_event').fetchall())


@pytest.mark.asyncio
async def test_rpc_history_imports_actual_bytes_once_then_recovers_with_no_transaction_requery(settings):
    settings=source_settings(settings);store=prepared(settings.database_dsn);signed_intent(settings.database_dsn)
    p=make_proof(holding=True);fake=RPCFixture(p,packet())
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
        result=await wallet_source.run(pool,settings,WALLET,client=client)
        assert result['state']=='reconciled',result
        original=store.inspect(WALLET);assert original['state']['positions'][MINT]['basis_lamports']=='105'
        # New observation after restart scans only history since its exact old
        # finalized cutoff; original imported effects remain untouched.
        fake.p=make_proof(holding=True,slot=22,from_slot=20)
        for address in fake.p['history']:fake.p['history'][address]=[{'before':None,'rows':[]}]
        before=len(fake.calls);again=await wallet_source.run(pool,settings,WALLET,client=client)
        assert again['state']=='reconciled',again
    assert all(call['method']!='getTransaction' for call in fake.calls[before:])
    assert store.inspect(WALLET)['state']['network_fees_lamports']=='5'
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM execution_wallet_receipt').fetchone()[0]==1
        assert conn.execute("SELECT count(*) FROM execution_wallet_event WHERE command->>'kind'='apply'").fetchone()[0]==1


@pytest.mark.asyncio
async def test_rpc_failure_retains_partial_source_invalidates_prior_completeness_and_spend(settings):
    settings=source_settings(settings);store=prepared(settings.database_dsn);fake=RPCFixture(make_proof())
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
        assert (await wallet_source.run(pool,settings,WALLET,client=client))['state']=='reconciled'
        fake.failure='getMultipleAccounts'
        result=await wallet_source.run(pool,settings,WALLET,client=client)
    assert result['state']=='incomplete' and not store.inspect(WALLET)['state']['history_complete']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        last=conn.execute('SELECT command FROM execution_wallet_event ORDER BY sequence DESC LIMIT 1').fetchone()['command']
        assert last['kind']=='source_observation' and last['packet']['before']
        assert 'private provider URL' not in json.dumps(last)
        usage=conn.execute("SELECT details FROM provider_cursor WHERE source LIKE 'helius_rpc_%'").fetchone()['details']
        assert usage['execution_calls']==12


@pytest.mark.asyncio
async def test_wallet_rpc_methods_are_restricted_to_existing_execution_category(settings):
    settings=source_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        for category in ('background','market','reconciliation'):
            rpc=ReadOnlyRPC(settings,pool,category=category)
            try:
                for method in ('getBlock','getTokenAccountsByOwner','getSignatureStatuses','getBlockHeight'):
                    with pytest.raises(RPCError,match='allowlist'):await rpc.call(method,[])
            finally:await rpc.close()


def risk_policy():
    return wallet_risk.Policy(top_n=3,minimum_cash_lamports='10',maximum_operation_lamports='10000').model_dump(mode='json')


def test_risk_uses_exact_current_wallet_event_flows_and_stable_receipt_not_supplied_balances(database):
    wallet=prepared(database);p=make_proof();done=wallet.reconcile(WALLET,uuid.uuid4(),p)
    risk=RiskStore(database);risk.create(WALLET,risk_policy(),'a'*64);identity=uuid.uuid4()
    first=risk.record_wallet(WALLET,identity,done['event_id']);o=first['state']['observation']
    assert o['wallet_event_id']==done['event_id'] and o['ledger_head_hash']==done['head_hash']
    assert o['cash_lamports']=='1000' and o['external_deposit_lamports']=='1000' and o['flow_evidence_hash']
    assert first['state']['adjusted_peak_lamports']=='1000' and not first['state']['reconciliation_required']
    assert risk.record_wallet(WALLET,identity,done['event_id'])['deduplicated']
    forged=deepcopy(o);forged['cash_lamports']='999999'
    with pytest.raises(wallet_risk.RiskError,match='original_wallet_observation_changed'):
        risk.append(WALLET,uuid.uuid4(),{'kind':'observe','observation':forged})
    wallet.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'restart'})
    with pytest.raises(wallet_risk.RiskError,match='current_wallet_original_required'):
        risk.record_wallet(WALLET,uuid.uuid4(),done['event_id'])
    risk.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'effect_discrepancy','evidence_hash':'d'*64})
    p=make_proof(slot=21,from_slot=20);again=wallet.reconcile(WALLET,uuid.uuid4(),p)
    second=risk.record_wallet(WALLET,uuid.uuid4(),again['event_id'])
    assert second['state']['observation']['external_deposit_lamports']=='0'
    assert second['state']['adjusted_peak_lamports']=='1000'
    assert second['state']['latched_reasons']==['effect_discrepancy']
    assert RiskStore(database).inspect(WALLET)['state']==second['state']


def test_bound_risk_cannot_qualify_an_unreleased_position(database):
    wallet=prepared(database,holding=True);done=wallet.reconcile(WALLET,uuid.uuid4(),make_proof(holding=True))
    risk=RiskStore(database);risk.create(WALLET,risk_policy(),'a'*64)
    with pytest.raises(wallet_risk.RiskError,match='position_release_required'):
        risk.record_wallet(WALLET,uuid.uuid4(),done['event_id'])
    assert risk.inspect(WALLET)['state']['observation'] is None


@pytest.mark.asyncio
async def test_pending_orphan_uses_canonical_block_then_exact_reversal_and_reconciles_flat(settings):
    settings=source_settings(settings);store=prepared(settings.database_dsn);signed_intent(settings.database_dsn)
    p=packet();rid=store.retain(WALLET,p,BLOCK,0);first=store.append(WALLET,uuid.uuid4(),{'kind':'apply','receipt_id':rid})
    proof=make_proof();proof['core']['keys']=sorted([WALLET,KEYS[1],MINT])
    bank={WALLET:anchor()['response']['value'][0],KEYS[1]:None,MINT:mint_account()}
    proof['core']['response']['value']=[bank[key] for key in proof['core']['keys']]
    proof['history'][KEYS[1]]=[{'before':None,'rows':[]}]
    fake=RPCFixture(proof,p)
    def respond(request):
        body=json.loads(request.content)
        if body['method']=='getBlock' and body['params'][1]['transactionDetails']=='signatures':
            fake.calls.append(body)
            return httpx.Response(200,json={'result':{'blockhash':OTHER_BLOCK,'previousBlockhash':BLOCK,'parentSlot':10,'signatures':[]}})
        return fake(request)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await wallet_source.run(pool,settings,WALLET,client=client)
    assert result['state']=='reconciled',result
    after=store.inspect(WALLET)['state'];assert after['wallet_lamports']=='1000' and after['network_fees_lamports']=='0'
    assert not after['pending'] and not after['positions']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        reversal=conn.execute("SELECT result FROM execution_wallet_event WHERE command->>'kind'='rollback'").fetchone()['result']['postings']
        assert reversal==[row|{'delta':str(-int(row['delta']))} for row in first['result']['postings']]
        assert conn.execute('SELECT count(*) AS n FROM execution_wallet_receipt').fetchone()['n']==1


@pytest.mark.asyncio
async def test_source_turn_bound_and_cancellation_never_clear_reconciliation_or_refund_usage(settings,monkeypatch):
    settings=source_settings(settings);store=prepared(settings.database_dsn);fake=RPCFixture(make_proof())
    monkeypatch.setattr(wallet_source,'MAX_CALLS',2)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
        result=await wallet_source.run(pool,settings,WALLET,client=client)
    assert result['state']=='incomplete' and len(fake.calls)==2
    assert not store.inspect(WALLET)['state']['history_complete']
    event=asyncio.Event()
    async def wait(request):event.set();await asyncio.Event().wait()
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(wait)) as client:
        task=asyncio.create_task(wallet_source.run(pool,settings,WALLET,client=client))
        await asyncio.wait_for(event.wait(),2);task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    assert not store.inspect(WALLET)['state']['history_complete']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        details=conn.execute("SELECT details FROM provider_cursor WHERE source LIKE 'helius_rpc_%'").fetchone()['details']
        assert details['execution_calls']==3
        assert not conn.execute("SELECT FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid WHERE a.datname='peritus_test' AND l.locktype='advisory' AND l.classid=71933516").fetchall()


@pytest.mark.asyncio
async def test_coordinator_backend_loss_stops_before_next_paid_read(settings):
    settings=source_settings(settings);store=prepared(settings.database_dsn);fake=RPCFixture(make_proof())
    def respond(request):
        result=fake(request)
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.info.dbname=='peritus_test'
            row=conn.execute("SELECT l.pid FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid WHERE a.datname='peritus_test' AND l.locktype='advisory' AND l.classid=71933516").fetchone()
            assert row;conn.execute('SELECT pg_terminate_backend(%s)',(row[0],))
        return result
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(psycopg.OperationalError):await wallet_source.run(pool,settings,WALLET,client=client)
    assert len(fake.calls)==1 and not store.inspect(WALLET)['state']['history_complete']


def test_bound_risk_sql_original_guard_and_restore_drift(database):
    store=prepared(database);done=store.reconcile(WALLET,uuid.uuid4(),make_proof())
    risk=RiskStore(database);risk.create(WALLET,risk_policy(),'a'*64);risk.record_wallet(WALLET,uuid.uuid4(),done['event_id'])
    source=Path('deploy/restore-check.sh').read_text();start=source.index('  -- wallet_reconciliation_restore_v1_begin');end=source.index('  -- wallet_reconciliation_restore_v1_end',start)
    with psycopg.connect(database,row_factory=dict_row) as conn:
        conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        old=conn.execute('SELECT * FROM execution_risk_event').fetchone();body=RiskStore.body(old)
        body.update(id=str(uuid.uuid4()),sequence=old['sequence']+1,previous_hash=old['event_hash'],at=datetime.now(timezone.utc).isoformat())
        body['command']=deepcopy(body['command']);body['command']['observation']['cash_lamports']='999999'
        body['state']=deepcopy(body['state']);body['state']['last_at']=body['at'];body['state']['observation']=deepcopy(body['command']['observation'])
        with pytest.raises(psycopg.errors.RaiseException,match='original computed wallet source'):
            with conn.transaction():
                conn.execute('''INSERT INTO execution_risk_event(id,wallet,sequence,previous_hash,at,command,state,
                    source_event_id,attempt_id,operator_authorized,canonical_event,event_hash) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                    (body['id'],WALLET,body['sequence'],body['previous_hash'],body['at'],Jsonb(body['command']),Jsonb(body['state']),None,None,False,
                    canonical(body).decode(),accounts.digest(body)))
        conn.execute('ALTER TABLE execution_risk_event DISABLE TRIGGER execution_risk_wallet_source_guard')
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        conn.rollback()


@pytest.mark.asyncio
async def test_original_held_risk_basis_rent_and_release_clock_keep_missing_marks_unavailable(settings,monkeypatch):
    # Explicit hypothetical release from existing qualification mechanics. This
    # fixture does not provide the missing positive execution acceptance.
    from test_revalidation import release_fixture
    settings,release_id=await release_fixture(settings,monkeypatch)
    store=LedgerStore(settings.database_dsn);store.create(WALLET,anchor(),'a'*64)
    identity=signed_intent(settings.database_dsn,release_id)
    p=packet();p['blockTime']=int(datetime.now(timezone.utc).timestamp())-60
    rid=store.retain(WALLET,p,BLOCK,0);store.append(WALLET,uuid.uuid4(),{'kind':'apply','receipt_id':rid})
    store.append(WALLET,uuid.uuid4(),{'kind':'finalize','receipt_id':rid,'proof':finality_proof(p)})
    done=store.reconcile(WALLET,uuid.uuid4(),make_proof(holding=True))
    risk=RiskStore(settings.database_dsn);risk.create(WALLET,risk_policy(),'a'*64)
    result=risk.record_wallet(WALLET,uuid.uuid4(),done['event_id']);o=result['state']['observation'];h=o['holdings'][0]
    assert h['units']=='50' and h['retained_basis_lamports']=='107' and h['controls_known']
    assert h['recovery_lamports']=='0' and h['mark_available_at'] is None
    assert o['cash_lamports']=='893' and o['pending'][0]['intent_id']==identity
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        horizon=conn.execute('SELECT manifest FROM strategy_release WHERE id=%s',(release_id,)).fetchone()['manifest']['configuration']['horizon_minutes']
    assert accounts.stamp(h['exit_due_at']).timestamp()==p['blockTime']+horizon*60
    assert not result['state']['signing_authorized'] and not result['state']['trading_authorized']
    assert RiskStore(settings.database_dsn).inspect(WALLET)['state']==result['state']


def test_finalized_absent_accounts_leave_active_watch_without_resetting_lifetime_economics():
    from solders.pubkey import Pubkey
    state=wallet_ledger.initial(WALLET,'1000')
    closed=[str(Pubkey.new_unique()) for _ in range(reconciliation.MAX_PAGES-1)]
    state['token_accounts']={address:None for address in closed}
    state['positions']={str(Pubkey.new_unique()):wallet_ledger.position() for _ in closed}
    state.update(realized_pnl_lamports='123',network_fees_lamports='99',deposits_lamports='456',withdrawals_lamports='7')
    state['reconciled']={'to_slot':20};p=make_proof(slot=21,from_slot=20)
    bank={WALLET:p['core']['response']['value'][0]}|{address:None for address in closed}
    p['core']['keys']=sorted(bank);p['core']['response']['value']=[bank[k] for k in p['core']['keys']]
    for address in closed:p['history'][address]=[{'before':None,'rows':[]}]
    report=reconciliation.verify(state,p,[],10);assert report['complete']
    actual=reconciliation.project(state,report)
    assert not actual['token_accounts'] and not actual['positions']
    for key in ('wallet_lamports','opening_lamports','realized_pnl_lamports','network_fees_lamports','deposits_lamports','withdrawals_lamports'):
        assert actual[key]==state[key]
    # The next real source protocol needs one history address/page again. No
    # new root, counter reset, historical event deletion or wider bound is used.
    next_proof=make_proof(slot=22,from_slot=21)
    assert len(next_proof['history'])==1
    assert reconciliation.verify(actual,next_proof,[],10)['complete']
