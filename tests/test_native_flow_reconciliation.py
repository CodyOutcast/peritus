import base64
import copy

import pytest
from solders.pubkey import Pubkey
from solders.system_program import transfer
from solders.transaction import VersionedTransaction

from peritus.data.solana import TOKEN
from peritus.execution import accounts,native_flows,observation,rpc_evidence,simulation,token_flows,transaction
from peritus.execution.instructions import ASSOCIATED,SYSTEM
from test_instruction_analysis import LIMITS,evidence,instruction,meta,sdk_instruction
from test_account_evidence import FakeRPC,gather
from test_rent_observation import rent_account
from test_rpc_simulation_evidence import parsed
from test_token_flow_reconciliation import flow_fixture
from test_rpc_simulation_evidence import with_balances
from test_unsigned_simulation import result_for


async def native_fixture(side='buy',*,cleanup=False):
    candidate,result,trace,raw,roles,order,build,packet=await flow_fixture(side,cleanup=cleanup,include_context=True)
    result['rent_observation']={'state':'observed','account':rent_account()}
    return candidate,result,trace,roles,order,raw


def close_post(candidate,result,address,wallet):
    keys=[meta['pubkey'] for meta in candidate.resolved_accounts];source=keys.index(address);target=keys.index(wallet)
    metadata=result['balance_metadata'];amount=int(metadata['post_lamports'][source])
    metadata['post_lamports'][target]=str(int(metadata['post_lamports'][target])+amount);metadata['post_lamports'][source]='0'
    metadata['post_tokens']=[row for row in metadata['post_tokens'] if row['account_index']!=source]
    result['post_accounts'][candidate.observation_addresses.index(address)]=None
    result['post_accounts'][candidate.observation_addresses.index(wallet)]['lamports']+=amount
    return amount


@pytest.mark.asyncio
@pytest.mark.parametrize('side',['buy','sell'])
@pytest.mark.parametrize('cleanup',[False,True])
async def test_native_equations_explain_exact_fee_wrapped_sol_transfers_and_full_refund_without_effect_authority(side,cleanup):
    candidate,result,trace,roles,order,raw=await native_fixture(side,cleanup=cleanup)
    if cleanup:refund=close_post(candidate,result,roles['user_quote_token_account'],order.wallet)
    ledger=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    assert ledger['state']=='reconciled' and ledger['native_equations_verified']
    assert all(row['unexplained_delta']=='0' for row in ledger['account_equations'])
    assert ledger['total_native_loss_lamports']=='47000' and ledger['setup_funding_lamports']=='0'
    if cleanup:
        assert ledger['flows'][-1]['kind']=='wrapped_sol_close_refund'
        assert ledger['flows'][-1]['lamports']==str(refund)
        assert refund>2039280  # Entire remaining native balance, including rent.
    assert not any(ledger[name] for name in ('full_cpi_policy_verified','token_lifecycle_verified','fee_economics_verified',
        'effects_verified','fill_authorized','signing_authorized','submission_authorized'))
    tokens=token_flows.reconcile(candidate,result,trace,ledger)
    assert tokens['state']=='reconciled' and tokens['transfer_equations_verified']
    if cleanup:
        equation=next(row for row in tokens['account_equations'] if row['address']==roles['user_quote_token_account'])
        assert equation['post_amount'] is None and equation['post_state']=='closed_by_recorded_refund'
        assert int(equation['lifecycle_delta'])<0 and equation['unexplained_delta']=='0'
        assert tokens['proved_lifecycle_operations'][-1]['kind']=='close_native'


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',[None,'result_changed','candidate_changed','native_failed'])
async def test_sync_and_close_use_exact_original_native_proof_and_derive_token_changes_without_zero_post_rows(fault):
    candidate,result,trace,roles,order,raw=await native_fixture(cleanup=True)
    address=roles['user_quote_token_account'];index=next(i for i,m in enumerate(candidate.resolved_accounts) if m['pubkey']==address)
    metadata=result['balance_metadata'];row=next(row for row in metadata['pre_tokens'] if row['account_index']==index)
    # A pre-existing unsynced 100 lamports is not yet 100 token units. Sync
    # changes raw token amount and close unwraps it into the native refund.
    row['amount']=str(int(row['amount'])-100)
    instruction=rpc_evidence.instruction(parsed(TOKEN,'syncNative',{'account':address}),candidate.resolved_accounts)
    result['inner_instructions'][0]['instructions'].append(instruction)
    close_post(candidate,result,address,order.wallet)
    ledger=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    assert ledger['state']=='reconciled'
    if fault=='result_changed':result['balance_metadata']['pre_tokens'][0]['amount']='123'
    if fault=='candidate_changed':candidate=candidate.model_copy(update={'compute_units':candidate.compute_units-1})
    if fault=='native_failed':ledger['state']='mismatch';ledger['violations']=['unexplained_native_balance_change']
    tokens=token_flows.reconcile(candidate,result,trace,ledger)
    if fault is None:
        assert tokens['state']=='reconciled'
        assert [op['kind'] for op in tokens['proved_lifecycle_operations']]==['sync_native','close_native']
        equation=next(row for row in tokens['account_equations'] if row['address']==address)
        assert equation['post_amount'] is None and equation['unexplained_delta']=='0'
    else:
        assert tokens['state']!='reconciled' and not tokens['transfer_equations_verified']
        assert not tokens['proved_lifecycle_operations']


async def transient_fixture():
    old_candidate,_,_,old_raw,roles,order,build,packet=await flow_fixture(cleanup=True,include_context=True,spend_all=True)
    body=build.build.model_dump(mode='json');wsol=roles['user_quote_token_account'];mint=roles['quote_mint']
    body['setupInstructions']=[instruction(ASSOCIATED,b'\x01',[meta(order.wallet,signer=True,writable=True),
        meta(wsol,writable=True),meta(order.wallet),meta(mint),meta(SYSTEM),meta(TOKEN)]),
        sdk_instruction(transfer({'from_pubkey':Pubkey.from_string(order.wallet),'to_pubkey':Pubkey.from_string(wsol),
            'lamports':order.amount})),instruction(TOKEN,b'\x11',[meta(wsol,writable=True)])]
    build=evidence(order,body);records=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True))
    packet=await gather(order,build,FakeRPC(records));candidate=transaction.prepare(order,build,packet,LIMITS)
    raw=with_balances(result_for(candidate,records),candidate,packet);keys=[meta['pubkey'] for meta in candidate.resolved_accounts]
    source=keys.index(wsol);wallet=keys.index(order.wallet)
    raw['preBalances'][source]=0
    raw['preTokenBalances']=[row for row in raw['preTokenBalances'] if row['accountIndex']!=source]
    old_keys=[meta['pubkey'] for meta in old_candidate.resolved_accounts]
    assert set(keys)==set(old_keys)
    raw['postTokenBalances']=[row|{'accountIndex':keys.index(old_keys[row['accountIndex']])}
        for row in old_raw['postTokenBalances'] if old_keys[row['accountIndex']]!=wsol]
    raw['postBalances']=[old_raw['postBalances'][old_keys.index(key)] for key in keys]
    raw['postBalances'][wallet]-=order.amount;raw['postBalances'][source]=0
    old_post=dict(zip(old_candidate.observation_addresses,old_raw['accounts'],strict=True))
    raw['accounts']=[copy.deepcopy(old_post[key]) for key in candidate.observation_addresses]
    raw['accounts'][candidate.observation_addresses.index(order.wallet)]['lamports']-=order.amount
    raw['accounts'][candidate.observation_addresses.index(wsol)]=None
    message=VersionedTransaction.from_bytes(base64.b64decode(candidate.transaction_base64)).message
    ata_index=next(i for i,ix in enumerate(message.instructions) if keys[ix.program_id_index]==ASSOCIATED)
    minimum=observation.minimum_balance(rent_account(),165)
    setup=[parsed(SYSTEM,'createAccount',{'source':order.wallet,'newAccount':wsol,'lamports':minimum,
        'space':165,'owner':TOKEN},depth=2),parsed(TOKEN,'initializeAccount3',{
            'account':wsol,'mint':mint,'owner':order.wallet},depth=2)]
    pump=[ix|{'programIdIndex':keys.index(old_keys[ix['programIdIndex']]),
        'accounts':[keys.index(old_keys[index]) for index in ix['accounts']]} if 'programIdIndex' in ix else copy.deepcopy(ix)
        for ix in old_raw['innerInstructions'][0]['instructions']]
    raw['innerInstructions']=[{'index':ata_index,'instructions':setup},{'index':candidate.swap_index,'instructions':pump}]
    result=simulation.normalize_result(raw,candidate);result['rent_observation']={'state':'observed','account':rent_account()}
    trace=simulation.trace_diagnostics(order,build,packet,LIMITS,candidate,result)
    native=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    tokens=token_flows.reconcile(candidate,result,trace,native)
    return order,build,candidate,result,trace,native,tokens,roles


@pytest.mark.asyncio
async def test_transient_wrapped_sol_creation_sync_trade_and_close_are_explained_without_pre_or_post_token_rows():
    order,build,candidate,result,trace,native,tokens,roles=await transient_fixture()
    wsol=roles['user_quote_token_account'];minimum=observation.minimum_balance(rent_account(),165)
    assert native['state']=='reconciled',native
    assert native['setup_funding_lamports']==str(minimum+order.amount)
    assert native['flows'][-1]['kind']=='wrapped_sol_close_refund' and native['flows'][-1]['lamports']==str(minimum)
    assert tokens['state']=='reconciled' and tokens['transfer_equations_verified']
    equation=next(row for row in tokens['account_equations'] if row['address']==wsol)
    assert equation['pre_amount'] is equation['post_amount'] is None
    assert equation['pre_state']=='uninitialized_before_recorded_init' and equation['post_state']=='closed_by_recorded_refund'
    assert equation['transfer_delta']==str(-order.amount) and equation['lifecycle_delta']==str(order.amount)
    assert [op['kind'] for op in tokens['proved_lifecycle_operations']]==['initialize_native','sync_native','close_native']
    assert not tokens['effects_verified'] and not tokens['fill_authorized']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault,expected',[
    ('hidden_recipient','unexplained_native_balance_change'),('missing_fee','native_total_does_not_equal_message_fee'),
    ('wrong_fee','unexplained_native_balance_change'),('extra_refund','unexplained_native_balance_change'),
    ('still_present','closed_account_still_present'),('bad_close_target','unapproved_native_close_refund'),
    ('bad_close_owner','unapproved_native_close_refund'),('readonly','readonly_native_transfer_account'),
    ('overdraft','intermediate_native_overdraft')])
async def test_balanced_hidden_recipient_fee_and_closure_errors_fail_per_account_native_equations(fault,expected):
    candidate,result,trace,roles,order,raw=await native_fixture(cleanup=True)
    close_post(candidate,result,roles['user_quote_token_account'],order.wallet)
    metadata=result['balance_metadata'];keys=[meta['pubkey'] for meta in candidate.resolved_accounts]
    if fault=='hidden_recipient':
        target=keys.index(roles['protocol_fee_recipient_token_account'])
        metadata['post_lamports'][0]=str(int(metadata['post_lamports'][0])-7)
        metadata['post_lamports'][target]=str(int(metadata['post_lamports'][target])+7)
    if fault=='missing_fee':metadata['post_lamports'][0]=str(int(metadata['post_lamports'][0])+47000)
    if fault=='wrong_fee':metadata['fee_lamports']='47001'
    if fault=='extra_refund':metadata['post_lamports'][0]=str(int(metadata['post_lamports'][0])+1)
    if fault=='still_present':result['post_accounts'][candidate.observation_addresses.index(roles['user_quote_token_account'])]=raw['accounts'][candidate.observation_addresses.index(roles['user_quote_token_account'])]
    if fault=='bad_close_target':
        candidate=copy.deepcopy(candidate)
        for meta in candidate.resolved_accounts:
            if meta['pubkey']==order.wallet:meta['pubkey']=roles['protocol_fee_recipient']
    if fault=='bad_close_owner':
        source=keys.index(roles['user_quote_token_account'])
        next(row for row in metadata['pre_tokens'] if row['account_index']==source)['owner']=roles['pool']
    if fault=='readonly':
        candidate=copy.deepcopy(candidate);candidate.resolved_accounts[0]['isWritable']=False
    if fault=='overdraft':
        source=keys.index(roles['user_quote_token_account']);metadata['pre_lamports'][source]='1'
    ledger=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    assert ledger['state']=='mismatch' and expected in ledger['violations']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault,expected',[
    ('rent','same_simulation_rent_missing'),('pre','same_execution_native_balances_missing'),
    ('post','same_execution_native_balances_missing'),('fee','same_execution_native_balances_missing'),
    ('failed','node_simulation_failed'),('binding','one_bound_pump_call_required')])
async def test_missing_native_observations_never_become_zero_or_fee_free_success(fault,expected):
    candidate,result,trace,roles,order,raw=await native_fixture()
    if fault=='rent':result.pop('rent_observation')
    if fault in ('pre','post'):result['balance_metadata'][fault+'_lamports']=None
    if fault=='fee':result['balance_metadata']['fee_lamports']=None
    if fault=='failed':result['node_simulation_succeeded']=False;result['post_accounts']=None
    if fault=='binding':trace['bound_pump_calls']=[]
    ledger=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    assert ledger['state']!='reconciled' and expected in ledger['pending']


@pytest.mark.asyncio
@pytest.mark.parametrize('prefunded',[False,True])
@pytest.mark.parametrize('fault',[None,'rent_overfund','rent_underfund','wrong_funder','wrong_ancestry','owner','allocation_size','cap'])
async def test_ata_creation_and_prefunded_deficit_match_same_bank_rent_and_preserve_wallet_setup_bound(prefunded,fault):
    candidate,result,trace,roles,order,raw=await native_fixture()
    keys=[meta['pubkey'] for meta in candidate.resolved_accounts];target=roles['coin_creator_vault_ata'];index=keys.index(target)
    metadata=result['balance_metadata'];minimum=observation.minimum_balance(result['rent_observation']['account'],165)
    existing=1000 if prefunded else 0;funding=minimum-existing
    metadata['pre_lamports'][index]=str(existing)
    metadata['pre_tokens']=[row for row in metadata['pre_tokens'] if row['account_index']!=index]
    metadata['post_lamports'][0]=str(int(metadata['post_lamports'][0])-funding)
    result['post_accounts'][candidate.observation_addresses.index(order.wallet)]['lamports']-=funding
    creator=result['post_accounts'][candidate.observation_addresses.index(target)]
    # The target existed at zero tokens initially and receives 20 WSOL in Pump.
    assert creator['lamports']==minimum+20
    ata={'programIdIndex':keys.index(ASSOCIATED),'accounts':[],'data_base64':base64.b64encode(b'\x01').decode(),
        'stackHeight':3,'source_encoding':'partially_decoded_wire','original_wire_verified':True,'parsed_type':None}
    def normalized(kind,info):return rpc_evidence.instruction(parsed(SYSTEM,kind,info,depth=4),candidate.resolved_accounts)
    if fault=='rent_overfund':funding+=1
    if fault=='rent_underfund':funding-=1
    source=order.wallet if fault!='wrong_funder' else roles['pool']
    owner=TOKEN if fault!='owner' else SYSTEM
    if prefunded:
        operations=[normalized('transfer',{'source':source,'destination':target,'lamports':funding}),
            normalized('allocate',{'account':target,'space':165}),normalized('assign',{'account':target,'owner':owner})]
    else:operations=[normalized('createAccount',{'source':source,'newAccount':target,'lamports':funding,'space':165,'owner':owner})]
    if fault=='allocation_size':
        instruction=operations[1] if prefunded else operations[0];data=bytearray(base64.b64decode(instruction['data_base64']))
        offset=4 if prefunded else 12;data[offset:offset+8]=(170).to_bytes(8,'little');instruction['data_base64']=base64.b64encode(data).decode()
    if fault=='wrong_ancestry':ata['programIdIndex']=keys.index(TOKEN)
    init=rpc_evidence.instruction(parsed(TOKEN,'initializeAccount3',{'account':target,'mint':roles['quote_mint'],
        'owner':roles['coin_creator_vault_authority']},depth=4),candidate.resolved_accounts)
    result['inner_instructions'][0]['instructions'][1:1]=[ata,*operations,init]
    limits=LIMITS
    if fault=='cap':limits=type(LIMITS)(LIMITS.maximum_compute_units,LIMITS.maximum_priority_fee_lamports,0)
    ledger=native_flows.reconcile(candidate,result,trace,order,limits)
    if fault is None:
        assert ledger['state']=='reconciled' and ledger['setup_funding_lamports']==str(funding)
        assert ledger['rent_checks'][0]['expected_deficit_lamports']==str(funding)
    else:
        assert ledger['state']=='mismatch' and not ledger['native_equations_verified']
