"""Native scheduling with audited synthetic capture, mock RPC and public crypto."""
import asyncio
import base64
from copy import deepcopy
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

import httpx
import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from pydantic import SecretStr
import pytest
from solders.keypair import Keypair
from solders.transaction import VersionedTransaction

from peritus.db import make_pool
from peritus.engine.amm import Reserves,Fees,FeeTier,FeeSchedule,buy_exact_base,sell_exact_base
from peritus.execution import acceptance,accounts,final_simulate,quote_operations,signing
from peritus.execution.coordinator import Coordinator
from peritus.execution.signer_client import SignerClient
from peritus.operations import signer as service
from peritus.operations import executor as supervisor
from test_account_evidence import FakeRPC
from test_capture_boundary import ROLE
from test_execution_coordinator import WalletBank,native_wallet,prepared
from test_execution_journal import node_runtime
from test_research_tool_broker import address
from test_signer_admission import PUBLIC_SEED
from test_whole_execution import full_fixture
from test_settlement import ChainFixture


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',[None,'data_down','halted','unknown_clock','cancelled_protection'])
async def test_native_scheduler_entry_mark_and_bounded_protection_use_real_financial_gates(settings,monkeypatch,address,fault):
    settings,authority,release,ledger,risks,_,proof,economic,_,mint,released=await native_wallet(settings,monkeypatch)
    wallet=settings.trading_wallet_address
    policy=deepcopy(settings.policy);policy['capture']['rpc_interval_seconds']=0;policy['collection']['local_disk_floor_bytes']=1024**2
    settings=settings.model_copy(update={'policy':policy,'helius_api_key':SecretStr('fixture-rpc'),'jupiter_api_key':SecretStr('fixture-build')})
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('UPDATE control SET research_running=false')
        if fault=='data_down':conn.execute("UPDATE service_status SET state='attention' WHERE name='snapshot_collector'")
        conn.execute(Path('deploy/executor-permissions.sql').read_text().replace('peritus_executor',ROLE))
    execution=settings.model_copy(update={'database_dsn':make_conninfo(settings.database_dsn,options='-c role='+ROLE)})
    # This frozen synthetic technical bank has deeper liquidity at the same
    # order of price as native capture. Derive all actual amounts/fees from the
    # existing integer AMM, never override financial/technical admission.
    pool=Reserves(10**13,235*10**9);schedule=FeeSchedule((FeeTier(0,Fees(30,20,10)),),10**15,True)
    f=None;raw=None;records=None;fake=None;chain=None;slot=1000;calls=[];buys=0;pending_trade=None;trades=[]
    bank=WalletBank(proof)
    async def respond(http):
        nonlocal f,raw,records,fake,chain,slot,pool,buys,pending_trade
        if http.method=='GET':
            calls.append('build')
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                op=conn.execute("SELECT o.* FROM jupiter_build_operation o JOIN jupiter_request q ON q.operation_id=o.id WHERE q.state='reserved'").fetchone()
            request=quote_operations.from_row(op)
            if request.side=='buy':
                denominator=10000-request.slippage_bps
                output=(request.minimum_output*10000+denominator-1)//denominator
                q=buy_exact_base(pool,schedule,output,maximum_quote=request.amount)
                quoted=q.base_amount;pool_delta=q.curve_quote+q.lp_fee;slot=1000
            else:
                q=sell_exact_base(pool,schedule,request.amount)
                quoted=q.user_quote;pool_delta=q.curve_quote-q.lp_fee;slot=1400 if op['bound_intent_id'] else 1200
            pending_trade=q;current=ledger.inspect(wallet)['state']
            native=int(current['wallet_lamports']);tokens=current['token_accounts']
            base=next(value for value in tokens.values() if value['mint']==mint)
            wrapped=next(value for value in tokens.values() if value['mint']!=mint)
            movement={'amount':request.amount,'base':q.base_amount,'pool_quote':pool_delta,
                'protocol':q.protocol_fee,'creator':q.creator_fee,'user_quote':q.user_quote}
            f,raw,records=await full_fixture(request.side,source_hash=released['source_hash'],config_hash=released['config_hash'],
                request=request,preserve_order_clock=True,return_source=True,bank_slot=slot,
                movements=movement,quoted_output=quoted,event_amounts=(q.base_amount,q.lp_fee,q.creator_fee,30,10),
                fee_market_cap=pool.effective_quote*10**15//pool.base,mint_supply=10**15,
                pool_base_reserve=pool.base,pool_quote_reserve=pool.quote,wallet_base_units=int(base['amount']),
                wallet_quote_units=int(wrapped['amount']),wallet_native_lamports=native,network_fee_lamports=44000)
            for key in reviewed['program_packet']['bank']['keys']:records[key]=deepcopy(approved_records[key])
            fake=FakeRPC(records,slot=slot)
            return httpx.Response(200,json=f['build'].build.model_dump(mode='json'))
        body=json.loads(http.content);method=body['method'];params=body['params'];calls.append(method)
        if method=='sendTransaction':
            trades.append(pending_trade)
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                signed_row=conn.execute('SELECT * FROM execution_signing ORDER BY created_at DESC LIMIT 1').fetchone()
                signed=signing.SigningStore.cached(conn,signed_row)
                final=final_simulate.cached(conn.execute('SELECT * FROM execution_final_simulation WHERE id=%s',(signed_row['final_id'],)).fetchone())
                original=json.loads(conn.execute("SELECT command->>'canonical_proof' AS proof FROM execution_wallet_event WHERE command->>'kind'='reconcile' ORDER BY sequence DESC LIMIT 1").fetchone()['proof'])
                assert conn.execute('SELECT state FROM execution_sender_attempt WHERE event_id=%s',(uuid.UUID(body['id']),)).fetchone()['state']=='reserved'
                intent=conn.execute('SELECT intent FROM execution_intent WHERE id=%s',(signed_row['intent_id'],)).fetchone()['intent']
            chain=ChainFixture(final,signed,original,landing_slot=slot+1)
            if intent['side']=='buy':
                buys+=1
                if fault=='unknown_clock':chain.raw['blockTime']=None
                pool=pending_trade.after
            return httpx.Response(200,json={'jsonrpc':'2.0','id':body['id'],'result':str(VersionedTransaction.from_bytes(base64.b64decode(params[0])).signatures[0])})
        if method in ('getTokenAccountsByOwner','getSignaturesForAddress','getBlock','getSignatureStatuses','getTransaction') or (method=='getMultipleAccounts' and params[1].get('commitment')=='finalized'):
            value=(chain or bank).response(method,params)
        elif method=='getGenesisHash':value=accounts.GENESIS
        elif method=='getMultipleAccounts' and params[1].get('dataSlice'):
            values=[]
            for key in params[0]:
                value=deepcopy(records[key]);value['data'][0]=base64.b64encode(accounts.data(value)[:36]).decode();values.append(value)
            value={'context':{'slot':slot},'value':values}
        elif method in ('getSlot','getMultipleAccounts'):value=fake.response(method,params)
        elif method=='getVersion':value={'solana-core':'3.1.8','feature-set':123}
        elif method=='getBlockHeight':value=100
        elif method=='getFeeForMessage':value={'context':{'slot':slot},'value':raw['fee']}
        else:
            assert method=='simulateTransaction';value={'context':{'slot':slot},'value':deepcopy(raw)}
        return httpx.Response(200,json={'jsonrpc':'2.0','id':1,'result':value})
    # Prospective owner review before the first real mock build. It pins the
    # same synthetic program binaries/runtime that subsequent observers fetch.
    reviewed,_,approved_records=await full_fixture('buy',source_hash=released['source_hash'],config_hash=released['config_hash'],return_source=True)
    acceptance.approve(settings.database_dsn,reviewed['review'].model_dump(mode='json'))
    with tempfile.TemporaryDirectory(prefix='.peritus-public-schedule-',dir=Path.home()) as directory:
        key=Path(directory)/'public-rfc8032.json';key.write_text(json.dumps(list(bytes(Keypair.from_seed(PUBLIC_SEED)))));key.chmod(0o600)
        signer=signing.SigningStore(settings,node_runtime(),key)
        async with service.endpoint(settings,address,os.getuid(),signer):
            coordinator=Coordinator(execution,node_runtime(),SignerClient(os.getuid(),address))
            async with make_pool(execution.database_dsn) as database,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                async def tick():
                    if fault is None:return await supervisor.turn(coordinator,database,client=client)
                    return await coordinator.step(database,client=client)
                first=await tick()
                if fault=='data_down':
                    assert first['state']=='entry_wait' and not calls.count('build')
                    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM execution_intent').fetchone()==(0,)
                    return
                assert first['state']=='entry_prepared',first
                entry_id=uuid.UUID(first['intent_id'])
                with psycopg.connect(settings.database_dsn) as conn:
                    earliest=conn.execute('SELECT not_before FROM jupiter_build_operation WHERE bound_intent_id=%s',(entry_id,)).fetchone()[0]
                wait=(earliest-datetime.now(timezone.utc)).total_seconds()
                if wait>2:
                    before=len(calls);assert (await tick())['state']=='not_before' and len(calls)==before
                if wait>0:await asyncio.sleep(wait+.01)
                sent=await tick()
                assert sent['state']=='unresolved' and sent['sender']['state']=='accepted',sent
                assert (await tick())['state']=='finalized'
                held=ledger.inspect(wallet)['state']['positions'][mint];units=held['units'];basis=held['basis_lamports']
                assert int(units)>1000000 and int(basis)>1000000 and buys==1
                assert int(units)==trades[0].base_amount and int(basis)==trades[0].user_quote+49000
                if fault!='unknown_clock':
                    marked=await tick()
                    assert marked['state']=='marked',marked
                    o=risks.inspect(wallet)['state']['observation']
                    assert int(o['holdings'][0]['recovery_lamports'])>0 and o['mark_final_ids'][mint]
                    authority.restrict(wallet,uuid.uuid4(),2,'halted' if fault=='halted' else 'reduce_only')
                    with psycopg.connect(settings.database_dsn) as conn:
                        conn.execute("UPDATE service_status SET state='attention' WHERE name IN ('snapshot_collector','collection_monitor')")
                        conn.execute("UPDATE service_status SET state='local_only' WHERE name='backup'")
                protected=await tick()
                if fault=='halted':
                    assert protected['state']=='protection_blocked' or protected.get('protection_blocked') is True
                    assert ledger.inspect(wallet)['state']['positions'][mint]['basis_lamports']==basis
                    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(1,)
                    # An explicit compatible review also replays an actual
                    # executable historical mark while retaining held inventory.
                    from peritus.execution import wallet_ledger_store as wallet_module,wallet_risk_store as risk_module
                    from peritus.execution.activation import engineering_identity
                    from peritus.operations import execution_control as control
                    before_wallet=ledger.inspect(wallet);before_risk=risks.inspect(wallet);before=len(calls)
                    monkeypatch.setattr(wallet_module,'review_identity',lambda:'d'*64)
                    monkeypatch.setattr(risk_module,'review_identity',lambda:'e'*64)
                    request=control.ReviewSource(id=uuid.uuid4(),engineering_hash=engineering_identity(Path.cwd()),wallet=wallet,
                        action='review_source',expected_revision=3,expected_review_sequence=0,previous_review_hash='0'*64,
                        wallet_head_hash=before_wallet['head_hash'],risk_head_hash=before_risk['head_hash'],review_evidence_hash='f'*64,
                        reason='Labeled compatible review of actual held inventory and original executable marks.')
                    control.run_request(settings.database_dsn,request,Path('config'))
                    assert ledger.inspect(wallet)==before_wallet and risks.inspect(wallet)==before_risk
                    assert (await coordinator.step(database,entry_id,client=client))['state']=='finalized'
                    assert len(calls)==before
                    return
                assert protected['state']=='protection_prepared',protected
                exit_id=uuid.UUID(protected['intent_id']);assert exit_id==uuid.uuid5(entry_id,'position-protection')
                if fault=='cancelled_protection':
                    assert coordinator.cancel(exit_id)['state']=='cancelled'
                    exhausted=await tick()
                    assert exhausted['state']=='protection_exhausted' or exhausted.get('protection_exhausted') is True
                    assert ledger.inspect(wallet)['state']['positions'][mint]['basis_lamports']==basis
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.execute('SELECT count(*) FROM execution_intent').fetchone()==(2,)
                        assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(1,)
                        assert conn.execute('SELECT count(*) FROM execution_sender_attempt').fetchone()==(1,)
                    return
                sent=await tick()
                assert sent['state']=='unresolved' and sent['sender']['state']=='accepted',sent
                assert (await tick())['state']=='finalized'
                final=ledger.inspect(wallet)['state'];assert mint not in final['positions']
                assert final['network_fees_lamports']=='93000' and buys==1
                assert int(final['realized_pnl_lamports'])==trades[1].user_quote-trades[0].user_quote-103000
                with psycopg.connect(settings.database_dsn) as conn:
                    assert conn.execute('SELECT count(*) FROM execution_signing').fetchone()==(2,)
                    assert conn.execute('SELECT count(*) FROM execution_sender_attempt').fetchone()==(2,)
                    assert conn.execute('SELECT count(*) FROM execution_target').fetchone()==(1,)
                    assert conn.execute("SELECT research_running FROM control").fetchone()==(False,)
                if fault is None:
                    authority.restrict(wallet,uuid.uuid4(),3,'halted')
                    before_wallet=ledger.inspect(wallet);before_risk=risks.inspect(wallet);before=len(calls)
                    dump=settings.data_dir/'native-schedule-original.dump'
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
                            'original_held_bank_marks_restore_v2','original_quote_attempt_binding_restore_v1','execution_supervision_restore_v1',
                            'execution_source_review_restore_v1'):
                            start=recipe.index('  -- '+name+'_begin');end=recipe.index('  -- '+name+'_end',start)
                            conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
                    assert ledger.inspect(wallet)==before_wallet and risks.inspect(wallet)==before_risk
                    assert (await Coordinator(execution,node_runtime()).step(database,exit_id,client=client))['state']=='finalized'
                    assert len(calls)==before


@pytest.mark.asyncio
async def test_collection_only_scheduler_is_keyless_and_makes_no_provider_or_wallet_records(settings):
    settings=settings.model_copy(update={'trading_wallet_address':'FVen3X669xLzsi6N2V91DoiyzHzg1uAgqiT8jZ9nS96Z'})
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute(Path('deploy/executor-permissions.sql').read_text().replace('peritus_executor',ROLE))
    execution=settings.model_copy(update={'database_dsn':make_conninfo(settings.database_dsn,options='-c role='+ROLE)})
    async def forbidden(http):raise AssertionError('Collection-only has no provider work')
    async with make_pool(execution.database_dsn) as database,httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        assert (await Coordinator(execution,node_runtime()).step(database,client=client))['state']=='disabled'
    with psycopg.connect(settings.database_dsn) as conn:
        for table in ('execution_wallet_book','execution_risk_book','execution_intent','execution_target','jupiter_request'):
            assert conn.execute('SELECT count(*) FROM '+table).fetchone()==(0,)


@pytest.mark.asyncio
async def test_automatic_scheduler_preempts_an_unsigned_entry_after_owner_reduction_without_provider_io(settings,monkeypatch):
    settings,execution,_,authority,_,risks,identity,_,_,_,_,_=await prepared(settings,monkeypatch)
    authority.restrict(settings.trading_wallet_address,uuid.uuid4(),2,'reduce_only')
    async def forbidden(http):raise AssertionError('Unsigned reduction preemption precedes provider I/O')
    async with make_pool(execution.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        assert (await Coordinator(execution,node_runtime()).step(pool,client=client))['state']=='cancelled'
    assert not risks.inspect(settings.trading_wallet_address)['state']['latched_reasons']
