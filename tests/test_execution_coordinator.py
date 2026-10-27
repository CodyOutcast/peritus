"""Labeled native/account/provider mechanics; public RFC fixture, never live I/O."""
import asyncio
import base64
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

import httpx
import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import SecretStr
import pytest
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.transaction import VersionedTransaction

from peritus.db import make_pool
from peritus.execution import acceptance,accounts,final_simulate,quote_operations,signing
from peritus.execution.coordinator import Coordinator,LOCK
from peritus.execution.signer_client import SignerClient
from peritus.operations import signer as service
from peritus.research.job_fence import singleton
from test_capture_boundary import ROLE
from test_execution_journal import node_runtime
from test_jupiter_build import order
from test_private_evaluation import local_settings
from test_signer_admission import PUBLIC_SEED,native_history,wallet_setup
from test_whole_execution import full_fixture
from test_account_evidence import FakeRPC
from test_research_tool_broker import address


class WalletBank:
    def __init__(self,proof):
        self.proof=proof;self.bank=dict(zip(proof['core']['keys'],proof['core']['response']['value'],strict=True))
        self.counts={program:0 for program in proof['before']}

    def response(self,method,params):
        if method=='getGenesisHash':return accounts.GENESIS
        if method=='getTokenAccountsByOwner':
            program=params[1]['programId'];self.counts[program]+=1;n=self.counts[program]
            return {'context':{'slot':39+2*((n-1)//2)+(0 if n%2 else 2)},'value':[
                {'pubkey':key,'account':deepcopy(value)} for key,value in self.bank.items()
                if key in self.proof['history'] and key!=self.proof['wallet'] and value['owner']==program]}
        if method=='getMultipleAccounts':
            slot=40+2*((max(self.counts.values())-1)//2)
            return {'context':{'slot':slot},'value':[deepcopy(self.bank[key]) for key in params[0]]}
        if method=='getBlock':
            slot=params[0]
            block=lambda number:str(Pubkey.from_bytes(hashlib.sha256(('wallet-bank-fixture:'+str(number)).encode()).digest()))
            return {'blockhash':block(slot),'previousBlockhash':block(slot-1),'parentSlot':slot-1,
                'blockTime':int(datetime.now(timezone.utc).timestamp()),'blockHeight':slot}
        if method=='getSignaturesForAddress':return [] # Complete unchanged interval after retained setup at21.
        raise AssertionError(method)


async def native_wallet(settings,monkeypatch):
    import test_activation as authority_fixture
    import test_wallet_ledger as ledger_fixture
    import test_wallet_reconciliation as reconciliation_fixture
    wallet=str(Keypair.from_seed(PUBLIC_SEED).pubkey())
    for module in (authority_fixture,ledger_fixture,reconciliation_fixture):monkeypatch.setattr(module,'WALLET',wallet)
    settings,authority,_,_,release,ledger,risks,_,_=await authority_fixture.ready_fixture(settings,monkeypatch)
    settings=local_settings(settings).model_copy(update={'trading_wallet_address':wallet})
    at=datetime.now(timezone.utc);remaining=60-at.second-at.microsecond/1e6
    if remaining<20:await asyncio.sleep(remaining+.01)
    decision=datetime.now(timezone.utc).replace(second=0,microsecond=0)
    mint=await native_history(settings,decision);observed,proof,economic=wallet_setup(ledger,wallet,mint)
    risks.record_wallet(wallet,uuid.uuid4(),observed['event_id']);authority.activate(wallet,uuid.uuid4(),1,release,'1000000000')
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        for name,state in (('snapshot_collector','observing'),('collection_monitor','healthy'),('backup','archived')):
            conn.execute('''INSERT INTO service_status(name,state,summary) VALUES(%s,%s,'labeled original coordinator fixture')
                ON CONFLICT(name) DO UPDATE SET state=excluded.state,updated_at=clock_timestamp()''',(name,state))
        released=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(release,)).fetchone()
    return settings,authority,release,ledger,risks,observed,proof,economic,decision,mint,released


async def prepared(settings,monkeypatch):
    """Original financial gates, hypothetical seeded research release/daily report.

    The initial intent is deliberately a component fixture, not native producer
    or complete positive research qualification acceptance.
    """
    from peritus.execution.targets import TargetStore
    settings,authority,release,ledger,risks,observed,proof,economic,decision,mint,released=await native_wallet(settings,monkeypatch)
    wallet=settings.trading_wallet_address
    target=TargetStore(settings,scratch='execution/source').record(release,decision)
    at=datetime.now(timezone.utc)
    identity=uuid.uuid4();request=order('buy').model_copy(update={'wallet':wallet,'order_id':identity,'amount':50000,
        'decision_at':at,'not_before':at,'expires_at':at+timedelta(seconds=90),
        'source_hash':released['source_hash'],'config_hash':released['config_hash'],'sender_tip_lamports':5000})
    intent={'version':'execution_intent_v2','wallet':wallet,'release':str(release),'targetVersion':target['target_hash'],
        'mint':mint,'side':'buy','action':'labeled_coordinator_entry','policyHash':released['config_hash'],
        'riskHash':signing.digest(risks.inspect(wallet)['manifest']['policy']),'amount':'50000','minimumOutput':str(request.minimum_output),
        'reservedLamports':'3105000','reservedTokenUnits':'0','expectedEffectsHash':'0'*64,
        'limits':{'maximumNetworkLamports':'50000','maximumRentLamports':'3000000','maximumTipLamports':'5000'}}
    intent['expectedEffectsHash']=signing.effect_contract(intent)
    with psycopg.connect(settings.database_dsn) as conn:
        h=signing.digest(intent);key=signing.digest([intent[k] for k in ('wallet','release','targetVersion','mint','side','action')])
        conn.execute('INSERT INTO execution_intent(id,identity_hash,wallet,intent,intent_hash,head_hash) VALUES(%s,%s,%s,%s,%s,%s)',
            (identity,key,wallet,Jsonb(intent),h,h))
    risks.record_wallet(wallet,uuid.uuid4(),observed['event_id'])
    f,raw,records=await full_fixture('buy',source_hash=released['source_hash'],config_hash=released['config_hash'],
        request=request,preserve_order_clock=True,return_source=True,network_fee_lamports=44000,**economic)
    acceptance.approve(settings.database_dsn,f['review'].model_dump(mode='json'))
    async with make_pool(settings.database_dsn) as pool:
        await quote_operations.admit(pool,settings,request,uuid.UUID(released['manifest']['source_artifact']['run_id']),released['variant_id'],intent_id=identity,attempt=0)
    policy=deepcopy(settings.policy);policy['capture']['rpc_interval_seconds']=0;policy['collection']['local_disk_floor_bytes']=1024**2
    settings=settings.model_copy(update={'policy':policy,'helius_api_key':SecretStr('fixture-rpc'),'jupiter_api_key':SecretStr('fixture-build')})
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute(Path('deploy/executor-permissions.sql').read_text().replace('peritus_executor',ROLE))
    execution=settings.model_copy(update={'database_dsn':make_conninfo(settings.database_dsn,options='-c role='+ROLE)})
    # This test user can assume only the database-owner pseudo-role used for
    # the narrow executor fixture. Do not change cluster role membership to
    # manufacture a second identity. Signer grants have separate narrow-role
    # checks; this coupled endpoint uses the fixture owner connection explicitly.
    signer_settings=settings
    return settings,execution,signer_settings,authority,ledger,risks,identity,request,f,raw,records,proof


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',[None,'fence_loss','unsigned_expired','lying_signer','reply_lost','send_cancel','reconcile_retry','valuation_refusal','false_terminal','legacy_expiry'])
async def test_original_coordinator_runs_real_observers_separate_signer_Sender_independent_settlement_and_recovery(settings,monkeypatch,address,fault):
    settings,execution,signer_settings,authority,ledger,risks,identity,request,f,raw,records,proof=await prepared(settings,monkeypatch)
    wallet=settings.trading_wallet_address;calls=[];bank=WalletBank(proof);fake=FakeRPC(records,slot=1000)
    entered=asyncio.Event();chain=None
    async def respond(http):
        nonlocal chain
        if http.method=='GET':
            calls.append('build');entered.set()
            if fault=='fence_loss':await asyncio.Event().wait()
            return httpx.Response(200,json=f['build'].build.model_dump(mode='json'))
        body=json.loads(http.content);method=body['method'];params=body['params'];calls.append(method)
        if chain is not None:value=chain.response(method,params)
        elif method=='sendTransaction':
            with psycopg.connect(settings.database_dsn) as conn:
                assert conn.execute('SELECT state FROM execution_sender_attempt WHERE event_id=%s',(uuid.UUID(body['id']),)).fetchone()==('reserved',)
            if fault=='send_cancel':raise asyncio.CancelledError()
            value=str(VersionedTransaction.from_bytes(base64.b64decode(params[0])).signatures[0])
            return httpx.Response(200,json={'jsonrpc':'2.0','id':body['id'],'result':value})
        elif method in ('getTokenAccountsByOwner','getSignaturesForAddress','getBlock') or (method=='getMultipleAccounts' and params[1].get('commitment')=='finalized'):
            value=bank.response(method,params)
        elif method=='getGenesisHash':value=accounts.GENESIS
        elif method=='getMultipleAccounts' and params[1].get('dataSlice'):
            values=[]
            for key in params[0]:
                v=deepcopy(records[key]);v['data'][0]=base64.b64encode(accounts.data(v)[:36]).decode();values.append(v)
            value={'context':{'slot':1000},'value':values}
        elif method in ('getSlot','getMultipleAccounts'):value=fake.response(method,params)
        elif method=='getVersion':value={'solana-core':'3.1.8','feature-set':123}
        elif method=='getBlockHeight':value=100
        elif method=='getFeeForMessage':value={'context':{'slot':1000},'value':raw['fee']}
        else:
            assert method=='simulateTransaction';value={'context':{'slot':1000},'value':deepcopy(raw)}
        return httpx.Response(200,json={'jsonrpc':'2.0','id':1,'result':value})
    with tempfile.TemporaryDirectory(prefix='.peritus-public-coordinator-',dir=Path.home()) as directory:
        key=Path(directory)/'public-rfc8032.json';key.write_text(json.dumps(list(bytes(Keypair.from_seed(PUBLIC_SEED)))));key.chmod(0o600)
        signer=signing.SigningStore(signer_settings,node_runtime(),key);failures=[];original_sign=signer.sign
        def observed_sign(*args):
            try:
                if fault=='lying_signer':
                    return {'event_id':str(args[2]),'signing_authorized':False,'submission_authorized':False,'trading_authorized':False}
                value=original_sign(*args)
                if fault in ('reply_lost','legacy_expiry'):raise RuntimeError('labeled_lost_reply_after_committed_signature')
                return value
            except Exception as exc:
                failures.append(type(exc).__name__+': '+str(exc));raise
        monkeypatch.setattr(signer,'sign',observed_sign)
        async with service.endpoint(signer_settings,address,os.getuid(),signer):
            coordinator=Coordinator(execution,node_runtime(),None if fault in ('unsigned_expired','valuation_refusal') else SignerClient(os.getuid(),address))
            async with make_pool(execution.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                if fault=='fence_loss':
                    task=asyncio.create_task(coordinator.step(pool,client=client))
                    await asyncio.wait_for(entered.wait(),10);before=len(calls)
                    assert (await coordinator.step(pool,client=client))['state']=='busy' and len(calls)==before
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.info.dbname=='peritus_test'
                        pid=conn.execute('''SELECT pid FROM pg_locks WHERE locktype='advisory' AND classid=%s
                            AND database=(SELECT oid FROM pg_database WHERE datname=current_database()) AND granted''',(LOCK,)).fetchone()[0]
                        assert conn.execute('SELECT pg_terminate_backend(%s)',(pid,)).fetchone()[0]
                    with pytest.raises(asyncio.CancelledError):await asyncio.wait_for(task,5)
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.execute('SELECT state FROM jupiter_request').fetchone()==('unknown',)
                        assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(0,)
                    authority.restrict(wallet,uuid.uuid4(),2,'halted')
                    assert (await coordinator.step(pool,client=client))['state']=='cancelled'
                    assert calls.count('build')==1 and 'sendTransaction' not in calls
                    return
                if fault=='lying_signer':
                    with pytest.raises(ValueError,match='original_committed_signing_required'):await coordinator.step(pool,client=client)
                    assert calls.count('build')==1 and 'sendTransaction' not in calls
                    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(0,)
                    return
                if fault=='send_cancel':
                    with pytest.raises(asyncio.CancelledError):await coordinator.step(pool,client=client)
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.execute('SELECT state FROM execution_sender_attempt').fetchone()==('reserved',)
                    done={'state':'unresolved','sender':{'state':'reserved'}}
                else:done=await coordinator.step(pool,client=client)
                if fault=='valuation_refusal':
                    assert done['state']=='signer_wait'
                    admit=coordinator.orders.preflight
                    def independent_stop(conn,root):
                        admit(conn,root);row,state=risks.load(conn,wallet)
                        risks.write(conn,row,state,uuid.uuid4(),{'kind':'invalidate','reason':'effect_discrepancy','evidence_hash':'8'*64})
                        raise ValueError('labeled_independent_stop_after_actual_admission')
                    monkeypatch.setattr(coordinator.orders,'preflight',independent_stop)
                    assert (await coordinator.step(pool,client=client))['state']=='cancelled'
                    assert 'effect_discrepancy' in risks.inspect(wallet)['state']['latched_reasons']
                    assert calls.count('build')==1 and 'sendTransaction' not in calls
                    return
                if fault=='unsigned_expired':
                    assert done['state']=='signer_wait'
                    with psycopg.connect(settings.database_dsn) as conn:
                        expires=conn.execute("SELECT payload->'projection'->'quote'->>'expiresAt' FROM execution_journal ORDER BY sequence DESC LIMIT 1").fetchone()[0]
                    remaining=(accounts.stamp(expires)-datetime.now(timezone.utc)).total_seconds()
                    if remaining>0:await asyncio.sleep(remaining+.01)
                    before=len(calls)
                    assert (await coordinator.step(pool,client=client))['state']=='cancelled' and len(calls)==before
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(0,)
                        assert conn.execute('SELECT count(*) FROM jupiter_request').fetchone()==(1,)
                    return
                if fault in ('reply_lost','legacy_expiry'):assert done['state']=='signer_wait'
                else:assert done['state']=='unresolved' and done['sender']['state']==('reserved' if fault=='send_cancel' else 'accepted'),(done,failures)
                assert calls.count('build')==1 and calls.count('sendTransaction')==(0 if fault in ('reply_lost','legacy_expiry') else 1)
                assert not ledger.inspect(wallet)['state']['positions']
                with psycopg.connect(execution.database_dsn) as conn:
                    assert conn.execute('SELECT current_user').fetchone()==(ROLE,)
                    assert not conn.execute("SELECT has_table_privilege(current_user,'execution_signing','INSERT')").fetchone()[0]
                    assert not conn.execute("SELECT has_table_privilege(current_user,'research_run','SELECT')").fetchone()[0]
                    with pytest.raises(psycopg.errors.RaiseException):
                        with conn.transaction():conn.execute('UPDATE jupiter_request SET id=gen_random_uuid()')
                with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                    row=conn.execute('SELECT * FROM execution_signing').fetchone();signed=signing.SigningStore.cached(conn,row)
                    final=final_simulate.cached(conn.execute('SELECT * FROM execution_final_simulation WHERE id=%s',(row['final_id'],)).fetchone())
                    original=json.loads(conn.execute("SELECT command->>'canonical_proof' AS proof FROM execution_wallet_event WHERE command->>'kind'='reconcile' ORDER BY sequence DESC LIMIT 1").fetchone()['proof'])
                from test_settlement import ChainFixture,ExpiryFixture
                chain=ExpiryFixture(final,signed,original,'expiry_unsent') if fault in ('reply_lost','legacy_expiry') else ChainFixture(final,signed,original)
                authority.restrict(wallet,uuid.uuid4(),2,'halted')
                if fault in ('reply_lost','legacy_expiry'):
                    assert (await coordinator.step(pool,client=client))['state']=='expired'
                    assert calls.count('build')==1 and 'sendTransaction' not in calls
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(1,)
                        assert conn.execute("SELECT count(*) FROM execution_risk_event WHERE command->>'kind'='submitted'").fetchone()==(0,)
                    if fault=='legacy_expiry':
                        from peritus.research.files import canonical
                        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                            assert conn.info.dbname=='peritus_test'
                            legacy=conn.execute("SELECT * FROM execution_chain_observation WHERE action='expired'").fetchone()
                            packet=deepcopy(legacy['packet']);packet['version']='original_chain_expiry_v1'
                            conn.execute('ALTER TABLE execution_chain_observation DISABLE TRIGGER USER')
                            conn.execute('UPDATE execution_chain_observation SET packet=%s,canonical_packet=%s,packet_hash=%s WHERE id=%s',
                                (Jsonb(packet),canonical(packet).decode(),signing.digest(packet),legacy['id']))
                            conn.execute('ALTER TABLE execution_chain_observation ENABLE TRIGGER USER')
                            assert coordinator.settlement.cached(conn,conn.execute('SELECT * FROM execution_chain_observation WHERE id=%s',(legacy['id'],)).fetchone())['state']=='expired'
                        before=len(calls)
                        with pytest.raises(ValueError,match='current_definitive_expiry_v2_required'):await coordinator.step(pool,client=client)
                        assert len(calls)==before
                    return
                if fault=='reconcile_retry':
                    complete=coordinator.settlement.complete
                    def interrupted(*args,**kwargs):raise RuntimeError('labeled_restart_after_original_chain_facts')
                    monkeypatch.setattr(coordinator.settlement,'complete',interrupted)
                    with pytest.raises(RuntimeError,match='labeled_restart_after_original_chain_facts'):await coordinator.step(pool,client=client)
                    assert calls.count('getTransaction')==1
                    monkeypatch.setattr(coordinator.settlement,'complete',complete)
                completed=await coordinator.step(pool,client=client)
                assert completed['state']=='finalized',completed
                actual=ledger.inspect(wallet)['state'];assert actual['positions'][request.mint]['units']=='100'
                assert actual['positions'][request.mint]['basis_lamports']=='49204' and actual['network_fees_lamports']=='49000'
                before=len(calls)
                assert (await coordinator.step(pool,identity,client=client))['state']=='finalized' and len(calls)==before
                assert calls.count('getTransaction')==1
                if fault=='false_terminal':
                    # Owner-only isolated corruption represents missing retained
                    # originals, not a runtime mutation or fake acceptance path.
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.info.dbname=='peritus_test'
                        conn.execute('ALTER TABLE execution_chain_observation DISABLE TRIGGER USER')
                        conn.execute('DELETE FROM execution_chain_observation')
                        conn.execute('ALTER TABLE execution_chain_observation ENABLE TRIGGER USER')
                    with pytest.raises(ValueError,match='independent_terminal_original_required'):await coordinator.step(pool,client=client)
                    assert len(calls)==before
                    return
                if fault is None:
                    before_wallet=ledger.inspect(wallet);before_risk=risks.inspect(wallet)
                    dump=settings.data_dir/'coordinator-original.dump'
                    with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
                    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
                    assert done.returncode==0,done.stderr.decode()
                    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
                        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
                    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
                    assert done.returncode==0,done.stderr.decode()
                    recipe=Path('deploy/restore-check.sh').read_text()
                    with psycopg.connect(settings.database_dsn) as conn:
                        for name in ('actual_wallet_ledger_restore_v1','original_execution_signing_restore_v1',
                            'original_sender_attempt_restore_v1','original_chain_observation_restore_v1',
                            'original_quote_attempt_binding_restore_v1'):
                            start=recipe.index('  -- '+name+'_begin');end=recipe.index('  -- '+name+'_end',start)
                            conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
                    assert ledger.inspect(wallet)==before_wallet and risks.inspect(wallet)==before_risk
                    assert (await Coordinator(execution,node_runtime()).step(pool,identity,client=client))['state']=='finalized'
                    assert len(calls)==before


@pytest.mark.asyncio
async def test_shared_singleton_keeps_explicit_SQL_role_and_finite_UTC_settings(database):
    dsn=make_conninfo(database,options='-c role='+ROLE)
    async with singleton(dsn,namespace=LOCK,key=17) as fence:
        row=await (await fence.execute('SELECT current_user AS who,current_setting(\'TimeZone\') AS zone,current_setting(\'statement_timeout\') AS timeout')).fetchone()
        assert row=={'who':ROLE,'zone':'UTC','timeout':'2s'}


@pytest.mark.asyncio
@pytest.mark.parametrize('expired',[False,True])
async def test_wallet_refresh_retains_only_original_current_executable_marks_without_renewing_their_clock(settings,monkeypatch,expired):
    from test_wallet_marks import marked_wallet
    settings,ledger,risks,done,accepted,_,mint=await marked_wallet(settings,monkeypatch)
    recorded=risks.record_wallet(settings.trading_wallet_address,uuid.uuid4(),done['event_id'],marks={mint:accepted['final_id']})
    before=recorded['state']['observation']['holdings'][0]
    assert int(before['recovery_lamports'])>0
    if expired:
        waiting=(accounts.stamp(before['mark_valid_until'])-datetime.now(timezone.utc)).total_seconds()
        if waiting>0:await asyncio.sleep(waiting+.01)
    with psycopg.connect(settings.database_dsn) as conn:
        proof=json.loads(conn.execute("SELECT command->>'canonical_proof' FROM execution_wallet_event WHERE id=%s",(done['event_id'],)).fetchone()[0])
    bank=WalletBank(proof)
    async def respond(http):
        assert http.method=='POST';body=json.loads(http.content)
        return httpx.Response(200,json={'jsonrpc':'2.0','id':1,'result':bank.response(body['method'],body['params'])})
    coordinator=Coordinator(settings,node_runtime())
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        async with singleton(settings.database_dsn,namespace=LOCK,key=37) as fence:
            assert await coordinator.refresh(fence,pool,client)
    after=risks.inspect(settings.trading_wallet_address)['state']['observation'];holding=after['holdings'][0]
    assert holding['units']==before['units'] and holding['retained_basis_lamports']==before['retained_basis_lamports']
    assert holding['exit_due_at']==before['exit_due_at']
    if expired:assert holding['recovery_lamports']=='0' and not after['mark_final_ids']
    else:
        assert after['mark_final_ids']=={mint:accepted['final_id']}
        assert holding['mark_valid_until']==before['mark_valid_until'] and holding['mark_available_at']==before['mark_available_at']
