import base64
import copy
import json

import httpx
import psycopg
from psycopg.rows import dict_row
from pydantic import SecretStr
import pytest
from solders.pubkey import Pubkey
from solders.system_program import transfer,create_account,allocate,assign
from solders.transaction import VersionedTransaction

from peritus.data.solana import AMM,SOL,TOKEN,TOKEN_2022
from peritus.db import make_pool
from peritus.execution import accounts,rpc_evidence,transaction,simulation,simulate
from peritus.execution.instructions import SYSTEM,ASSOCIATED
from peritus.execution.simulation import SimulationError,normalize_result
from test_account_evidence import setup,FakeRPC,gather
from test_cpi_binding import cpi_fixture
from test_instruction_analysis import LIMITS
from test_unsigned_simulation import result_for,b58encode,ready


def parsed(program,kind,info,depth=3):
    label={SYSTEM:'system',TOKEN:'spl-token',TOKEN_2022:'spl-token',ASSOCIATED:'spl-associated-token-account'}[program]
    return {'programId':program,'program':label,'stackHeight':depth,'parsed':{'type':kind,'info':info}}


def with_balances(result,candidate,packet,fee=47000):
    records=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True))
    records|=dict(zip(packet['programs']['keys'],packet['programs']['values'],strict=True))
    keys=[meta['pubkey'] for meta in candidate.resolved_accounts];tokens=[]
    for index,address in enumerate(keys):
        value=records.get(address)
        if value is None or value['owner'] not in (TOKEN,TOKEN_2022) or value['executable']:continue
        raw=accounts.data(value)
        if len(raw)<165 or raw[108] not in (1,2) or (len(raw)>165 and raw[165]!=2):continue
        mint=str(Pubkey.from_bytes(raw[:32]));decimals=accounts.data(records[mint])[44]
        tokens.append({'accountIndex':index,'mint':mint,'owner':str(Pubkey.from_bytes(raw[32:64])),'programId':value['owner'],
            'uiTokenAmount':{'amount':str(int.from_bytes(raw[64:72],'little')),'decimals':decimals,
                'uiAmount':-999,'uiAmountString':'untrusted display metadata, never used or published'}})
    post=[records[key]['lamports'] if records.get(key) else 0 for key in keys];pre=post[:];pre[0]+=fee
    message=VersionedTransaction.from_bytes(base64.b64decode(candidate.transaction_base64)).message
    static=len(message.account_keys);count=sum(len(table.writable_indexes) for table in message.address_table_lookups)
    return result|{'fee':fee,'preBalances':pre,'postBalances':post,'preTokenBalances':copy.deepcopy(tokens),'postTokenBalances':tokens,
        'loadedAddresses':{'writable':keys[static:static+count],'readonly':keys[static+count:]}}


@pytest.mark.asyncio
async def test_actual_rpc_address_based_pump_and_parsed_token_trace_are_normalized_without_fabricated_wire_proof():
    order,build,packet,data,addresses,roles=await cpi_fixture()
    candidate=transaction.prepare(order,build,packet,LIMITS)
    records=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True))
    value=result_for(candidate,records)
    raw={'programId':AMM,'accounts':addresses,'data':b58encode(data),'stackHeight':2}
    token=parsed(roles['base_token_program'],'transferChecked',{'source':roles['pool_base_token_account'],
        'destination':roles['user_base_token_account'],'authority':order.pool,'mint':order.mint,
        'tokenAmount':{'amount':'100','decimals':accounts.data(records[order.mint])[44]}})
    value['innerInstructions']=[{'index':candidate.swap_index,'instructions':[raw,token]}]
    result=normalize_result(with_balances(value,candidate,packet),candidate)
    trace=result['inner_instructions'][0]['instructions']
    assert trace[0]['source_encoding']=='partially_decoded_wire' and trace[0]['original_wire_verified']
    assert base64.b64decode(trace[0]['data_base64'])==data
    assert trace[1]['source_encoding']=='parsed_semantics' and not trace[1]['original_wire_verified']
    assert base64.b64decode(trace[1]['data_base64'])==b'\x0c'+(100).to_bytes(8,'little')+bytes([accounts.data(records[order.mint])[44]])
    assert result['balance_metadata']['state']=='complete'
    assert int(result['balance_metadata']['pre_lamports'][0])-int(result['balance_metadata']['post_lamports'][0])==47000
    assert 'untrusted display' not in json.dumps(result)
    diagnostic=simulation.trace_diagnostics(order,build,packet,LIMITS,candidate,result)
    assert len(diagnostic['bound_pump_calls'])==1 and not diagnostic['binding_failures']
    assert diagnostic['unreviewed_inner_instructions'][0]['source_encoding']=='parsed_semantics'
    assert not diagnostic['bound_pump_calls'][0]['effects_verified']


def test_parsed_system_semantics_match_sdk_canonical_bytes_but_are_not_original_wire_attestation():
    payer,target,owner=[Pubkey.new_unique() for _ in range(3)]
    cases=[('transfer',{'source':str(payer),'destination':str(target),'lamports':1234567},
        transfer({'from_pubkey':payer,'to_pubkey':target,'lamports':1234567})),
        ('createAccount',{'source':str(payer),'newAccount':str(target),'lamports':2039280,'space':165,'owner':str(owner)},
        create_account({'from_pubkey':payer,'to_pubkey':target,'lamports':2039280,'space':165,'owner':owner})),
        ('allocate',{'account':str(target),'space':165},allocate({'pubkey':target,'space':165})),
        ('assign',{'account':str(target),'owner':str(owner)},assign({'pubkey':target,'owner':owner}))]
    metas=[{'pubkey':str(key)} for key in (SYSTEM,payer,target,owner)]
    for name,info,sdk in cases:
        result=rpc_evidence.instruction(parsed(SYSTEM,name,info),metas)
        assert base64.b64decode(result['data_base64'])==bytes(sdk.data)
        assert result['accounts']==[[meta['pubkey'] for meta in metas].index(str(a.pubkey)) for a in sdk.accounts]
        assert not result['original_wire_verified']


@pytest.mark.parametrize('program',[TOKEN,TOKEN_2022])
@pytest.mark.parametrize('kind',['transfer','transferChecked','closeAccount','initializeAccount','initializeAccount2',
    'initializeAccount3','syncNative','initializeImmutableOwner','getAccountDataSize'])
def test_reviewed_parsed_token_shapes_preserve_raw_amounts_account_order_and_data_owners(program,kind):
    address,mint,owner,target,rent=[str(Pubkey.new_unique()) for _ in range(5)]
    source={
        'transfer':({'source':address,'destination':target,'authority':owner,'amount':str(2**64-1)},[address,target,owner],b'\x03'+bytes([255])*8),
        'transferChecked':({'source':address,'mint':mint,'destination':target,'authority':owner,
            'tokenAmount':{'amount':'123','decimals':9}},[address,mint,target,owner],b'\x0c'+(123).to_bytes(8,'little')+b'\x09'),
        'closeAccount':({'account':address,'destination':target,'owner':owner},[address,target,owner],b'\x09'),
        'initializeAccount':({'account':address,'mint':mint,'owner':owner,'rentSysvar':rent},[address,mint,owner,rent],b'\x01'),
        'initializeAccount2':({'account':address,'mint':mint,'owner':owner,'rentSysvar':rent},[address,mint,rent],b'\x10'+bytes(Pubkey.from_string(owner))),
        'initializeAccount3':({'account':address,'mint':mint,'owner':owner},[address,mint],b'\x12'+bytes(Pubkey.from_string(owner))),
        'syncNative':({'account':address},[address],b'\x11'),
        'initializeImmutableOwner':({'account':address},[address],b'\x16'),
        'getAccountDataSize':({'mint':mint,'extensionTypes':['immutableOwner']},[mint],b'\x15\x07\x00')}
    info,expected,wire=source[kind]
    metas=[{'pubkey':value} for value in [program,address,mint,owner,target,rent]]
    result=rpc_evidence.instruction(parsed(program,kind,info),metas)
    assert [metas[i]['pubkey'] for i in result['accounts']]==expected and base64.b64decode(result['data_base64'])==wire
    assert result['parsed_type']==kind and not result['original_wire_verified']


@pytest.mark.parametrize('fault',['approve','setAuthority','multisig','extra_signer','unknown_info','unknown_wrapper','program_label',
    'foreign_program','foreign_account','bool_amount','negative','leading_zero','decimal','overflow','wrong_token_program','extension'])
def test_parsed_rpc_does_not_hide_unapproved_operations_authority_extra_fields_or_noncanonical_raw_amounts(fault):
    source,destination,authority=[str(Pubkey.new_unique()) for _ in range(3)]
    value=parsed(TOKEN,'transfer',{'source':source,'destination':destination,'authority':authority,'amount':'100'})
    metas=[{'pubkey':key} for key in (TOKEN,source,destination,authority,SYSTEM)]
    if fault in ('approve','setAuthority'):value['parsed']['type']=fault
    if fault=='multisig':value['parsed']['info']['multisigAuthority']=value['parsed']['info'].pop('authority')
    if fault=='extra_signer':value['parsed']['info']['signers']=[source]
    if fault=='unknown_info':value['parsed']['info']['hidden']='ignored text'
    if fault=='unknown_wrapper':value['data']='unverified extra wire'
    if fault=='program_label':value['program']='system'
    if fault=='foreign_program':value['programId']=str(Pubkey.new_unique())
    if fault=='foreign_account':value['parsed']['info']['destination']=str(Pubkey.new_unique())
    if fault=='bool_amount':value['parsed']['info']['amount']=True
    if fault=='negative':value['parsed']['info']['amount']='-1'
    if fault=='leading_zero':value['parsed']['info']['amount']='01'
    if fault=='decimal':value['parsed']['info']['amount']='1.5'
    if fault=='overflow':value['parsed']['info']['amount']=str(2**64)
    if fault=='wrong_token_program':value['programId']=SYSTEM
    if fault=='extension':value=parsed(TOKEN_2022,'getAccountDataSize',{'mint':source,'extensionTypes':['transferHook']});metas.append({'pubkey':TOKEN_2022})
    with pytest.raises(ValueError):rpc_evidence.instruction(value,metas)


@pytest.mark.asyncio
@pytest.mark.parametrize('with_lookup',[False,True])
async def test_same_simulation_metadata_is_bound_to_exact_loaded_addresses_and_observed_raw_accounts(with_lookup):
    order,build,records,pool=setup(with_lookup=with_lookup);packet=await gather(order,build,FakeRPC(records))
    candidate=transaction.prepare(order,build,packet,LIMITS)
    result=normalize_result(with_balances(result_for(candidate,records),candidate,packet),candidate)
    metadata=result['balance_metadata']
    assert metadata['state']=='complete' and metadata['fee_lamports']=='47000' and not metadata['missing']
    assert metadata['pre_tokens'] and all(row['amount'].isdigit() for row in metadata['pre_tokens'])
    assert all(row['owner'] and row['program'] for row in metadata['pre_tokens'])


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['native_arity','native_bool','native_overflow','native_negative','post_native_mismatch',
    'duplicate_token','token_index','token_bool_index','token_amount','token_decimals','token_owner','token_program',
    'token_post_amount','token_post_owner','token_post_decimals','token_post_mint','token_post_absent','loaded_order','unknown_meta_field'])
async def test_same_execution_metadata_cannot_change_account_identity_quantities_native_balances_or_table_resolution(fault):
    order,build,records,pool=setup(with_lookup=True);packet=await gather(order,build,FakeRPC(records))
    candidate=transaction.prepare(order,build,packet,LIMITS);value=with_balances(result_for(candidate,records),candidate,packet)
    if fault=='native_arity':value['preBalances'].pop()
    if fault=='native_bool':value['preBalances'][0]=True
    if fault=='native_overflow':value['preBalances'][0]=2**64
    if fault=='native_negative':value['preBalances'][0]=-1
    if fault=='post_native_mismatch':value['postBalances'][0]+=1
    if fault=='duplicate_token':value['preTokenBalances'].append(copy.deepcopy(value['preTokenBalances'][0]))
    if fault=='token_index':value['preTokenBalances'][0]['accountIndex']=len(candidate.resolved_accounts)
    if fault=='token_bool_index':value['preTokenBalances'][0]['accountIndex']=True
    if fault=='token_amount':value['preTokenBalances'][0]['uiTokenAmount']['amount']='01'
    if fault=='token_decimals':value['preTokenBalances'][0]['uiTokenAmount']['decimals']=True
    if fault=='token_owner':value['preTokenBalances'][0]['owner']='not a key'
    if fault=='token_program':value['preTokenBalances'][0]['programId']=SYSTEM
    if fault=='token_post_amount':value['postTokenBalances'][0]['uiTokenAmount']['amount']='999999'
    if fault=='token_post_owner':value['postTokenBalances'][0]['owner']=str(Pubkey.new_unique())
    if fault=='token_post_decimals':value['postTokenBalances'][0]['uiTokenAmount']['decimals']+=1
    if fault=='token_post_mint':value['postTokenBalances'][0]['mint']=str(Pubkey.new_unique())
    if fault=='token_post_absent':
        address=candidate.resolved_accounts[value['postTokenBalances'][0]['accountIndex']]['pubkey']
        value['accounts'][candidate.observation_addresses.index(address)]=None
        value['postBalances'][value['postTokenBalances'][0]['accountIndex']]=0
    if fault=='loaded_order':
        assert len(value['loadedAddresses']['readonly'])>=2
        value['loadedAddresses']['readonly'].reverse()
    if fault=='unknown_meta_field':value['preTokenBalances'][0]['hiddenAuthority']=str(Pubkey.new_unique())
    with pytest.raises(SimulationError):normalize_result(value,candidate)


@pytest.mark.asyncio
async def test_older_or_partial_rpc_balance_metadata_stays_unknown_and_failed_null_accounts_never_become_zero():
    order,build,records,pool=setup();packet=await gather(order,build,FakeRPC(records));candidate=transaction.prepare(order,build,packet,LIMITS)
    base=result_for(candidate,records)
    assert normalize_result(base,candidate)['balance_metadata']['state']=='unavailable'
    partial=with_balances(base,candidate,packet);partial.pop('preBalances');partial['preTokenBalances'][0].pop('owner')
    meta=normalize_result(partial,candidate)['balance_metadata']
    assert meta['state']=='partial' and meta['pre_lamports'] is None and meta['pre_tokens'][0]['owner'] is None
    assert 'preBalances' in meta['missing'] and 'preTokenBalances.owner' in meta['missing']
    failed=with_balances(base,candidate,packet)|{'err':{'InstructionError':[candidate.swap_index,'Custom']},
        'accounts':[None]*len(candidate.observation_addresses),'innerInstructions':None}
    result=normalize_result(failed,candidate)
    assert not result['node_simulation_succeeded'] and result['post_accounts']==[None]*len(candidate.observation_addresses)
    assert int(result['balance_metadata']['post_lamports'][0])>0


@pytest.mark.asyncio
async def test_observe_requires_same_simulation_fee_to_equal_the_exact_original_message_fee():
    order,build,records,pool=setup();packet=await gather(order,build,FakeRPC(records));candidate=transaction.prepare(order,build,packet,LIMITS)
    class RPC:
        async def call(self,method,params):
            if method=='getBlockHeight':return 100
            if method=='getFeeForMessage':return {'context':{'slot':1000},'value':47000}
            return {'context':{'slot':1000},'value':with_balances(result_for(candidate,records,with_rent=True),candidate,packet,fee=47001)}
    with pytest.raises(SimulationError,match='simulation_fee_mismatch'):
        await simulation.observe(candidate,order,build,packet,LIMITS,RPC(),50000)


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',[None,'fee','post_balance','token_recipient','native_recipient','cpi_tail','trade_output'])
async def test_real_rpc_shapes_are_durable_and_terminal_results_never_refresh(settings,fault):
    settings,order,source,records,calls,respond=await ready(settings);observations=[]
    def real_shapes(http):
        response=respond(http);payload=json.loads(http.content)
        if payload['method']!='simulateTransaction':return response
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            row=conn.execute("SELECT * FROM execution_simulation_attempt WHERE state='running'").fetchone()
            packet=conn.execute('SELECT packet FROM execution_account_probe WHERE id=%s',(source,)).fetchone()['packet']
        candidate=transaction.Prepared.model_validate_json(json.dumps(row['prepared']));body=json.loads(response.content)
        value=with_balances(body['result']['value'],candidate,packet,fee=47001 if fault=='fee' else 47000)
        keys=[meta['pubkey'] for meta in candidate.resolved_accounts]
        inner=value['innerInstructions'][0]['instructions'][0]
        value['innerInstructions'][0]['instructions'][0]={'programId':keys[inner['programIdIndex']],
            'accounts':[keys[i] for i in inner['accounts']],'data':inner['data'],'stackHeight':2}
        if fault=='cpi_tail':value['innerInstructions'][0]['instructions'][0]['accounts'].pop()
        quote=next(token for token in value['postTokenBalances'] if token['mint']==SOL and token['owner']==order.wallet)
        address=keys[quote['accountIndex']]
        value['innerInstructions'][0]['instructions'].append(parsed(TOKEN,'syncNative',{'account':address}))
        # The build closes wallet WSOL. Preserve the complete native refund,
        # including rent, and omit its now-closed post-token row/account bytes.
        source_index=keys.index(address);wallet_index=keys.index(order.wallet);refund=value['postBalances'][source_index]
        value['postBalances'][source_index]=0;value['postBalances'][wallet_index]+=refund
        value['accounts'][candidate.observation_addresses.index(address)]=None
        value['accounts'][candidate.observation_addresses.index(order.wallet)]['lamports']+=refund
        value['postTokenBalances']=[row for row in value['postTokenBalances'] if row['accountIndex']!=source_index]
        if fault=='token_recipient':
            value['innerInstructions'][0]['instructions'].append(parsed(TOKEN,'transfer',{
                'source':address,'destination':address,'authority':quote['owner'],'amount':'0'}))
        if fault=='trade_output':
            pool_quote=next(row for row in value['postTokenBalances'] if row['mint']==SOL and row['owner']==order.pool)
            value['innerInstructions'][0]['instructions'].append(parsed(TOKEN,'transfer',{
                'source':address,'destination':keys[pool_quote['accountIndex']],'authority':order.wallet,'amount':'0'}))
        if fault=='native_recipient':
            target=next(row for row in value['postTokenBalances'] if row['mint']==SOL)['accountIndex']
            value['postBalances'][wallet_index]-=1;value['postBalances'][target]+=1
            value['accounts'][candidate.observation_addresses.index(order.wallet)]['lamports']-=1
            value['accounts'][candidate.observation_addresses.index(keys[target])]['lamports']+=1
        if fault=='post_balance':value['postBalances'][0]+=1
        observations.append(True);body['result']['value']=value
        return httpx.Response(200,json=body)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(real_shapes)) as client:
        first=await simulate.run(pool,settings,source,50000,client=client)
        assert first['state']==('completed' if fault is None else 'rejected')
        if fault is None:
            diagnostic=first['diagnostic'];trace=diagnostic['result']['inner_instructions'][0]['instructions']
            assert diagnostic['result']['balance_metadata']['state']=='complete'
            assert trace[0]['source_encoding']=='partially_decoded_wire'
            assert trace[1]['source_encoding']=='parsed_semantics' and not trace[1]['original_wire_verified']
            assert diagnostic['trace_analysis']['unreviewed_inner_instructions'][0]['source_encoding']=='parsed_semantics'
            assert diagnostic['token_transfer_reconciliation']['state']=='incomplete'
            assert not diagnostic['token_transfer_reconciliation']['transfer_equations_verified']
            assert diagnostic['native_balance_reconciliation']['state']=='reconciled'
            assert diagnostic['result']['rent_observation']['state']=='observed'
            assert diagnostic['observation_profile_hash']==accounts.digest(diagnostic['observation_profile'])
            assert diagnostic['trace_analysis']['bound_pump_calls'][0]['account_profile']=='sdk_2_1_0_v1_with_buyback'
            assert diagnostic['actual_trade_bounds']['state']=='incomplete'
            assert not any(diagnostic[name] for name in ('effects_verified','simulation_verified','fill_authorized',
                'signing_authorized','submission_authorized'))
        elif fault in ('fee','post_balance'):
            assert first['diagnostic'] is None
            assert first['error_code']==('simulation_fee_mismatch' if fault=='fee' else 'invalid_simulation_result')
        else:
            assert first['diagnostic'] is not None
            assert first['error_code']=={'token_recipient':'token_effect_mismatch','native_recipient':'native_effect_mismatch',
                'cpi_tail':'node_or_pump_binding_failure','trade_output':'trade_bound_mismatch'}[fault]
            if fault=='trade_output':
                assert first['diagnostic']['token_transfer_reconciliation']['state']=='reconciled'
                assert first['diagnostic']['actual_trade_bounds']['state']=='mismatch'
        count=len(calls)
        assert await simulate.run(pool,settings.model_copy(update={'helius_api_key':SecretStr('')}),source,50000,client=client)==first
        assert len(calls)==count
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM execution_simulation_attempt').fetchone()
        assert row['ordinal']==1 and row['state']==first['state'] and row['diagnostic']==first['diagnostic']
        assert row['diagnostic_hash']==(accounts.digest(first['diagnostic']) if first['diagnostic'] else None)
    assert observations==[True]


@pytest.mark.asyncio
async def test_normalized_evidence_does_not_alias_mutable_rpc_account_lists():
    order,build,records,pool=setup(with_lookup=True);packet=await gather(order,build,FakeRPC(records))
    candidate=transaction.prepare(order,build,packet,LIMITS);value=with_balances(result_for(candidate,records),candidate,packet)
    value['innerInstructions']=[{'index':candidate.swap_index,'instructions':[{'programIdIndex':0,'accounts':[0],
        'data':'','stackHeight':2}]}]
    result=normalize_result(value,candidate);frozen=copy.deepcopy(result)
    value['innerInstructions'][0]['instructions'][0]['accounts'].clear()
    value['loadedAddresses']['readonly'].reverse()
    assert result==frozen
