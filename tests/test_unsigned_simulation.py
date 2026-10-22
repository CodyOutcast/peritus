import asyncio
import base64
import copy
from datetime import datetime,timedelta,timezone
import hashlib
import json
from pathlib import Path
import subprocess
import struct
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import SecretStr
import pytest
from solders.transaction import VersionedTransaction
from solders.signature import Signature
from solders.pubkey import Pubkey

from peritus.db import make_pool
from peritus.execution import simulate,simulation,transaction,probe,quote_operations,accounts,observation
from peritus.execution.simulation import SimulationError,SimulationRPC,normalize_result,compute_recommendation
from peritus.data.rpc import ReadOnlyRPC,RPCError
from peritus.operations.jupiter_requests import JupiterDeferred
from test_account_evidence import setup,FakeRPC,gather,envelope
from test_account_probes import prepared as prepare_quote
from test_capture_boundary import install_grants,ROLE
from test_cpi_binding import cpi_fixture
from test_instruction_analysis import LIMITS
from test_jupiter_operations import candidate
from test_jupiter_build import Chunks


def b58encode(raw):
    alphabet='123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
    n=int.from_bytes(raw,'big');result=''
    while n:n,remainder=divmod(n,58);result=alphabet[remainder]+result
    return '1'*(len(raw)-len(raw.lstrip(b'\x00')))+result


def result_for(prepared,records,pump_data=None,pump_keys=None,*,with_rent=False):
    keys=[a['pubkey'] for a in prepared.resolved_accounts]
    inner=[]
    if pump_data is not None:
        from peritus.data.solana import AMM
        inner=[{'index':prepared.swap_index,'instructions':[{'programIdIndex':keys.index(AMM),
            'accounts':[keys.index(key) for key in pump_keys],'data':b58encode(pump_data),'stackHeight':2}]}]
    addresses=observation.profile(prepared)['addresses'] if with_rent else prepared.observation_addresses
    rent=envelope(struct.pack('<QdB',3480,2.0,50),observation.SYSVAR,lamports=1000000)
    records=records|{observation.RENT:rent}
    return {'err':None,'accounts':[copy.deepcopy(records.get(key)) for key in addresses],
        'innerInstructions':inner,'unitsConsumed':100000,'loadedAccountsDataSize':40000,
        'logs':['untrusted server metadata is never a local instruction'],'returnData':None}


@pytest.mark.asyncio
async def test_original_unsigned_wire_fee_context_and_actual_pump_role_binding_without_execution_authority():
    order,build,packet,pump_data,pump_keys,roles=await cpi_fixture()
    prepared=transaction.prepare(order,build,packet,LIMITS)
    records=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True));calls=[]
    class RPC:
        async def call(self,method,params):
            calls.append((method,params))
            if method=='getBlockHeight':return 100
            if method=='getFeeForMessage':return {'context':{'slot':1000},'value':47000}
            assert method=='simulateTransaction'
            assert params[0]==prepared.transaction_base64 and params[1]['sigVerify'] is False
            assert params[1]['replaceRecentBlockhash'] is False and params[1]['innerInstructions'] is True
            assert params[1]['accounts']['addresses']==observation.profile(prepared)['addresses']
            return {'context':{'slot':1000},'value':result_for(prepared,records,pump_data,pump_keys,with_rent=True)}
    diagnostic=await simulation.observe(prepared,order,build,packet,LIMITS,RPC(),50000)
    assert diagnostic['result']['node_simulation_succeeded'] and diagnostic['message_fee_lamports']=='47000'
    assert diagnostic['same_core_slot'] and not diagnostic['pre_state_bank_identity_proven']
    assert len(diagnostic['trace_analysis']['bound_pump_calls'])==1
    assert not diagnostic['trace_analysis']['binding_failures']
    assert all(diagnostic[k] is False for k in ('cpi_accounts_verified','effects_verified','simulation_verified',
        'fill_authorized','signing_authorized','submission_authorized'))
    assert 'untrusted server metadata' not in json.dumps(diagnostic)
    assert [c[0] for c in calls]==['getBlockHeight','getFeeForMessage','simulateTransaction']
    assert calls[1][1][0]==prepared.message_base64


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['expired_height','fee_null','fee_excess','fee_slot','simulation_slot','replacement','absent_trace','wrong_indices','bad_depth','bad_units'])
async def test_unsigned_simulation_refuses_missing_or_changed_fee_context_trace_and_limits(fault):
    order,build,records,pool=setup();packet=await gather(order,build,FakeRPC(records));prepared=transaction.prepare(order,build,packet,LIMITS)
    class RPC:
        async def call(self,method,params):
            if method=='getBlockHeight':return 12346 if fault=='expired_height' else 100
            if method=='getFeeForMessage':return {'context':{'slot':999 if fault=='fee_slot' else 1000},
                'value':None if fault=='fee_null' else 60000 if fault=='fee_excess' else 47000}
            value=result_for(prepared,records,with_rent=True)
            if fault=='replacement':value['replacementBlockhash']={'blockhash':'foreign'}
            if fault=='absent_trace':value['innerInstructions']=None
            if fault in ('wrong_indices','bad_depth'):
                value['innerInstructions']=[{'index':prepared.swap_index,'instructions':[{'programIdIndex':999 if fault=='wrong_indices' else 0,
                    'accounts':[],'data':'','stackHeight':4 if fault=='bad_depth' else 2}]}]
            if fault=='bad_units':value['unitsConsumed']=True
            return {'context':{'slot':1010 if fault=='simulation_slot' else 1000},'value':value}
    with pytest.raises(ValueError):await simulation.observe(prepared,order,build,packet,LIMITS,RPC(),50000)


@pytest.mark.asyncio
async def test_failed_node_without_balances_or_units_preserves_unknowns_and_hashes_error():
    order,build,records,pool=setup();packet=await gather(order,build,FakeRPC(records));prepared=transaction.prepare(order,build,packet,LIMITS)
    result=normalize_result({'err':{'InstructionError':[1,'untrusted-error']},'accounts':None,'innerInstructions':None},prepared)
    assert not result['node_simulation_succeeded'] and result['units_consumed'] is None and result['post_accounts'] is None
    assert result['inner_instructions']==[] and 'untrusted-error' not in json.dumps(result)


@pytest.mark.asyncio
async def test_collector_rpc_cannot_simulate_and_simulation_transport_refuses_signed_or_rewritten_requests(settings):
    policy=copy.deepcopy(settings.policy);policy['capture']['rpc_interval_seconds']=0
    settings=settings.model_copy(update={'policy':policy,'helius_api_key':SecretStr('fixture')})
    order,build,records,pool=setup();packet=await gather(order,build,FakeRPC(records));prepared=transaction.prepare(order,build,packet,LIMITS)
    calls=[]
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r:calls.append(r) or httpx.Response(200,json={'result':123}))) as client:
        with pytest.raises(RPCError,match='allowlist'):await ReadOnlyRPC(settings,pool,client).call('simulateTransaction',[])
        rpc=SimulationRPC(settings,pool,client,category='execution')
        options={'commitment':'confirmed','encoding':'base64','sigVerify':False,'replaceRecentBlockhash':False,
            'minContextSlot':1000,'innerInstructions':True,'accounts':{'encoding':'base64','addresses':prepared.observation_addresses}}
        unsigned=VersionedTransaction.from_bytes(base64.b64decode(prepared.transaction_base64))
        forged=VersionedTransaction.populate(unsigned.message,[Signature.from_bytes(bytes([1])*64)])
        for wire,changes in [(base64.b64encode(bytes(forged)).decode(),{}),(prepared.transaction_base64,{'sigVerify':True}),
            (prepared.transaction_base64,{'replaceRecentBlockhash':True}),(prepared.transaction_base64,{'innerInstructions':False}),
            (prepared.transaction_base64,{'accounts':{'encoding':'base64',
                'addresses':[str(Pubkey.new_unique()) for _ in range(len(prepared.resolved_accounts)+1)]}})]:
            with pytest.raises(SimulationError):await rpc.call('simulateTransaction',[wire,options|changes])
        for method in ('sendTransaction','requestAirdrop','sendRawTransaction'):
            with pytest.raises(RPCError,match='allowlist'):await rpc.call(method,[])
        # solders raises SanitizeError, rather than ValueError, for this wire.
        with pytest.raises(SimulationError):await rpc.call('simulateTransaction',[base64.b64encode(bytes(1232)).decode(),options])
    assert calls==[]


def test_compute_budget_recommendation_is_exact_integer_120pct_with_cap_not_authority():
    assert compute_recommendation(100001,1400000)==120002
    assert compute_recommendation(1300000,1400000)==1400000
    for values in ((True,1400000),(0,1400000),(1400001,1400000)):
        with pytest.raises(SimulationError):compute_recommendation(*values)


async def ready(settings):
    settings,order,facts=await candidate(settings)
    policy=copy.deepcopy(settings.policy);policy['capture']['rpc_interval_seconds']=0
    settings=settings.model_copy(update={'policy':policy,'helius_api_key':SecretStr('fixture-key')})
    _,build,packet,pump_data,pump_keys,roles=await cpi_fixture(request=order)
    body=build.build.model_dump(mode='json');body['addressesByLookupTableAddress']=body['addressesByLookupTableAddress'] or {}
    records=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True));fake=FakeRPC(records);calls=[]
    def respond(http):
        calls.append(http)
        if http.method=='GET':return httpx.Response(200,json=body)
        payload=json.loads(http.content);method=payload['method'];params=payload['params']
        if method in ('getGenesisHash','getSlot','getMultipleAccounts'):value=fake.response(method,params)
        else:
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                running=conn.execute("SELECT * FROM execution_simulation_attempt WHERE state='running'").fetchone()
                assert running  # Durable candidate and stage exist before RPC.
                prepared=transaction.Prepared.model_validate_json(json.dumps(running['prepared']))
            if method=='getBlockHeight':value=100
            elif method=='getFeeForMessage':value={'context':{'slot':1000},'value':47000}
            else:
                assert method=='simulateTransaction'
                assert params[0]==prepared.transaction_base64
                value={'context':{'slot':1000},'value':result_for(prepared,records,pump_data,pump_keys,with_rent=True)}
        return httpx.Response(200,json={'jsonrpc':'2.0','id':1,'result':value})
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        quote=await quote_operations.run(pool,settings,order.operation_id,client)
        source=await probe.run(pool,settings,uuid.UUID(quote['request_id']),LIMITS,client=client)
        assert source['state']=='completed'
    return settings,order,uuid.UUID(source['id']),records,calls,respond


@pytest.mark.asyncio
async def test_durable_unsigned_simulation_and_private_rpc_usage_deduplicate_without_signer_or_keys(settings):
    settings,order,source,records,calls,respond=await ready(settings)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        first=await simulate.run(pool,settings,source,50000,client=client)
        assert first['state']=='completed' and first['diagnostic']['result']['node_simulation_succeeded']
        assert not first['diagnostic']['simulation_verified'] and not first['diagnostic']['signing_authorized']
        assert await simulate.run(pool,settings.model_copy(update={'helius_api_key':SecretStr('')}),source,50000,client=client)==first
        with pytest.raises(SimulationError,match='fee_policy_changed'):await simulate.run(pool,settings,source,60000,client=client)
    assert len(calls)==9
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM execution_simulation_attempt').fetchone()
        assert row['ordinal']==1 and row['candidate_hash']==first['prepared'].digest
        assert conn.execute("SELECT (details->>'execution_calls')::int AS n FROM provider_cursor WHERE source LIKE 'helius_rpc_%'").fetchone()['n']==8
        for statement in ('DELETE FROM execution_simulation_attempt','TRUNCATE execution_simulation_attempt CASCADE',
            "UPDATE execution_simulation_attempt SET state='technical_failure'"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)


@pytest.mark.asyncio
async def test_failed_or_unbound_simulation_is_retained_and_never_retried_for_better_result(settings):
    settings,order,source,records,calls,respond=await ready(settings)
    bad=[]
    def failed(http):
        if json.loads(http.content)['method']=='simulateTransaction':
            bad.append(True)
            return httpx.Response(200,json={'result':{'context':{'slot':1000},'value':{
                'err':{'InstructionError':[2,'Custom']},'accounts':None,'innerInstructions':None}}})
        return respond(http)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(failed)) as client:
        first=await simulate.run(pool,settings,source,50000,client=client)
        assert first['state']=='rejected' and first['diagnostic'] is not None
        assert first['diagnostic']['result']['units_consumed'] is None
        assert await simulate.run(pool,settings,source,50000,client=client)==first
    assert bad==[True]


@pytest.mark.asyncio
async def test_simulation_technical_retry_bound_preserves_candidate_policy_and_spend(settings,monkeypatch):
    settings,order,source,records,calls,respond=await ready(settings);attempted=[]
    def failed(http):attempted.append(http);raise httpx.ReadTimeout('fixture-key authenticated URL')
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(failed)) as client:
        first=None
        for ordinal in range(1,4):
            result=await simulate.run(pool,settings,source,50000,client=client)
            assert result['state']=='technical_failure' and result['ordinal']==ordinal and result['error_code']=='RPCError'
            if first is None:first=result['prepared']
            assert result['prepared']==first
            assert await simulate.run(pool,settings,source,50000,client=client)==result
            if ordinal==1:
                original=simulate.review_hash
                monkeypatch.setattr(simulate,'review_hash',lambda _: '0'*64)
                with pytest.raises(SimulationError,match='review_changed'):await simulate.run(pool,settings,source,50000,client=client)
                monkeypatch.setattr(simulate,'review_hash',original)
                with pytest.raises(SimulationError,match='fee_policy_changed'):await simulate.run(pool,settings,source,60000,client=client)
            if ordinal<3:await asyncio.sleep((result['retry_at']-datetime.now(timezone.utc)).total_seconds()+.02)
        assert result['retry_at'] is None
    assert len(attempted)==3
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        rows=conn.execute('SELECT * FROM execution_simulation_attempt ORDER BY ordinal').fetchall()
        assert len({r['candidate_hash'] for r in rows})==1 and len(rows)==3
        assert 'fixture-key' not in json.dumps(rows,default=str)
        assert conn.execute("SELECT (details->>'execution_calls')::int AS n FROM provider_cursor WHERE source LIKE 'helius_rpc_%'").fetchone()['n']==8


@pytest.mark.asyncio
async def test_cancellation_fences_wallet_preserves_unknown_request_and_closes_response(settings):
    settings,order,source,records,calls,respond=await ready(settings);event=asyncio.Event()
    class Waiting(Chunks):
        async def __aiter__(self):
            event.set();await asyncio.Event().wait();yield b'{}'
    stream=Waiting([])
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _:httpx.Response(200,stream=stream))) as client:
        task=asyncio.create_task(simulate.run(pool,settings,source,50000,client=client))
        await asyncio.wait_for(event.wait(),2)
        with pytest.raises(JupiterDeferred,match='wallet_busy'):await quote_operations.run(pool,settings,order.operation_id,client)
        with pytest.raises(JupiterDeferred,match='wallet_busy'):await simulate.run(pool,settings,source,50000,client=client)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        row=await simulate.run(pool,settings,source,50000,client=client)
        assert row['state']=='technical_failure' and row['error_code']=='CancelledError'
    assert stream.closed
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute("SELECT (details->>'execution_calls')::int AS n FROM provider_cursor WHERE source LIKE 'helius_rpc_%'").fetchone()['n']==6


@pytest.mark.asyncio
async def test_simulation_survives_real_isolated_restore_without_refresh_or_rpc(settings,tmp_path,monkeypatch):
    settings,order,source,records,calls,respond=await ready(settings)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        expected=await simulate.run(pool,settings,source,50000,client=client)
    dump=tmp_path/'unsigned.dump'
    with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    digest=hashlib.sha256(dump.read_bytes()).hexdigest()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    assert hashlib.sha256(dump.read_bytes()).hexdigest()==digest
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    def forbidden(*args,**kwargs):raise AssertionError('Completed evidence must never refresh')
    monkeypatch.setattr(transaction,'prepare',forbidden)
    empty=settings.model_copy(update={'helius_api_key':SecretStr(''),'jupiter_api_key':SecretStr('')})
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        assert await simulate.run(pool,empty,source,50000,client=client)==expected
    assert len(calls)==9
    with psycopg.connect(settings.database_dsn) as conn:
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0]
        conn.execute(sql)
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():
                conn.execute('ALTER TABLE execution_simulation_attempt DISABLE TRIGGER execution_simulation_guard');conn.execute(sql)


@pytest.mark.asyncio
async def test_sql_cannot_promote_unsigned_authority_and_interrupted_stage_waits_original_backoff(settings):
    settings,order,source,records,calls,respond=await ready(settings)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM execution_account_probe WHERE id=%s',(source,)).fetchone()
        from peritus.execution.jupiter import BuildEvidence
        build=BuildEvidence.model_validate_json(json.dumps(conn.execute('SELECT evidence FROM jupiter_request WHERE id=%s',(row['request_id'],)).fetchone()['evidence']))
        prepared=transaction.prepare(order,build,row['packet'],LIMITS)
        for field in ('signing_authorized','submission_authorized','fill_authorized','instructions_validated','simulation_verified','program_binaries_verified'):
            forged=prepared.model_dump(mode='json');forged[field]=True
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute('''INSERT INTO execution_simulation_attempt(id,probe_id,wallet,ordinal,candidate_hash,review_hash,
                    prepared,maximum_network_fee_lamports,state) VALUES(%s,%s,%s,1,%s,%s,%s,50000,'running')''',
                    (uuid.uuid4(),source,order.wallet,prepared.digest,simulate.review_hash(settings.config_file.parent),Jsonb(forged)))
        identity=uuid.uuid4()
        conn.execute('''INSERT INTO execution_simulation_attempt(id,probe_id,wallet,ordinal,candidate_hash,review_hash,
            prepared,maximum_network_fee_lamports,state) VALUES(%s,%s,%s,1,%s,%s,%s,50000,'running')''',
            (identity,source,order.wallet,prepared.digest,simulate.review_hash(settings.config_file.parent),Jsonb(prepared.model_dump(mode='json'))))
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        first=await simulate.run(pool,settings,source,50000,client=client)
        assert first['state']=='technical_failure' and first['error_code']=='InterruptedSimulation'
        assert len(calls)==6 and first['retry_at']>datetime.now(timezone.utc)
        await asyncio.sleep((first['retry_at']-datetime.now(timezone.utc)).total_seconds()+.02)
        second=await simulate.run(pool,settings,source,50000,client=client)
        assert second['state']=='completed' and second['ordinal']==2 and second['prepared']==prepared
    assert len(calls)==9


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_collector','peritus_check'])
def test_unsigned_wires_and_diagnostics_stay_private_and_have_no_untrusted_write_authority(settings,identity):
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            if identity in ('peritus_agent','peritus_research','peritus_lab'):
                conn.execute(f'GRANT UPDATE(diagnostic) ON execution_simulation_attempt TO {ROLE}')
            install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
            for statement in ('SELECT * FROM execution_simulation_attempt','INSERT INTO execution_simulation_attempt DEFAULT VALUES',
                "UPDATE execution_simulation_attempt SET diagnostic='{}'"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(statement)
        finally:conn.rollback()
