import base64

import pytest
from solders.pubkey import Pubkey

from peritus.data.solana import TOKEN,TOKEN_2022
from peritus.execution import accounts,cpi,native_flows,rpc_evidence,token_flows,observation
from peritus.execution.instructions import ASSOCIATED,SYSTEM
from test_cpi_binding import cpi_fixture
from test_instruction_analysis import LIMITS
from test_native_flow_reconciliation import transient_fixture
from test_rpc_simulation_evidence import parsed
from test_token_flow_reconciliation import flow_fixture
from test_rent_observation import rent_account
from test_account_evidence import envelope


@pytest.mark.asyncio
@pytest.mark.parametrize('role',['user_base_token_account','user_quote_token_account','protocol_fee_recipient_token_account',
    'coin_creator_vault_ata','buyback_fee_recipient_token_account'])
@pytest.mark.parametrize('raw',[b'',b'\x00',b'\x01'])
async def test_only_exact_bound_wallet_funded_associated_accounts_and_reviewed_creation_encodings_are_admitted(role,raw):
    order,build,packet,data,keys,roles=await cpi_fixture()
    binding=cpi.bind_pump(order,build,packet,LIMITS,roles['program'],keys,data)
    mint,owner,program=cpi.transfer_accounts(binding)[roles[role]]
    result=cpi.bind_associated(binding,[order.wallet,roles[role],owner,mint,SYSTEM,program],raw)
    assert result['target']==roles[role] and result['mint']==mint and result['token_program']==program
    assert result['idempotent']==(raw==b'\x01')


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['payer','target','owner','mint','system','token_program','extra_account','extra_data','recover_nested','pool_vault'])
async def test_associated_policy_refuses_extra_accounts_operations_and_foreign_funders_mints_or_owner_roles(fault):
    order,build,packet,data,keys,roles=await cpi_fixture()
    binding=cpi.bind_pump(order,build,packet,LIMITS,roles['program'],keys,data)
    mint,owner,program=cpi.transfer_accounts(binding)[roles['user_base_token_account']]
    addresses=[order.wallet,roles['user_base_token_account'],owner,mint,SYSTEM,program];raw=b'\x01'
    offsets={'payer':0,'target':1,'owner':2,'mint':3,'system':4,'token_program':5}
    if fault in offsets:addresses[offsets[fault]]=str(Pubkey.new_unique())
    if fault=='extra_account':addresses.append(order.wallet)
    if fault=='extra_data':raw+=b'\x00'
    if fault=='recover_nested':raw=b'\x02'
    if fault=='pool_vault':addresses=[order.wallet,roles['pool_base_token_account'],roles['pool'],mint,SYSTEM,program]
    with pytest.raises(cpi.CPIError):cpi.bind_associated(binding,addresses,raw)


async def auxiliary_fixture():
    order,build,candidate,result,trace,_,_,roles=await transient_fixture()
    group=result['inner_instructions'][0];wsol=roles['user_quote_token_account']
    size=rpc_evidence.instruction(parsed(TOKEN,'getAccountDataSize',{'mint':roles['quote_mint'],
        'extensionTypes':['immutableOwner']},depth=2),candidate.resolved_accounts)
    immutable=rpc_evidence.instruction(parsed(TOKEN,'initializeImmutableOwner',{'account':wsol},depth=2),candidate.resolved_accounts)
    group['instructions'].insert(0,size);group['instructions'].insert(2,immutable)
    return order,candidate,result,trace,roles


@pytest.mark.asyncio
async def test_real_ata_size_query_and_classic_immutable_owner_noop_preserve_transient_wrapped_sol_proof():
    order,candidate,result,trace,roles=await auxiliary_fixture()
    native=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    tokens=token_flows.reconcile(candidate,result,trace,native)
    assert native['state']=='reconciled' and tokens['state']=='reconciled',tokens
    assert [row['kind'] for row in tokens['bound_auxiliary_operations']]==[
        'bound_associated_creation','account_size_query','immutable_owner_initialization']
    assert [row['kind'] for row in tokens['proved_lifecycle_operations']]==['initialize_native','sync_native','close_native']
    assert not tokens['recipient_policy_complete'] and not tokens['effects_verified'] and not tokens['fill_authorized']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['query_mint','query_extension','query_empty','immutable_target','immutable_extra','wrong_program','wrong_depth','wrong_init_owner'])
async def test_auxiliary_token_operations_cannot_escape_the_actual_ata_frame_or_change_initialized_ownership(fault):
    order,candidate,result,trace,roles=await auxiliary_fixture();instructions=result['inner_instructions'][0]['instructions']
    query=instructions[0];immutable=instructions[2];initialize=instructions[3]
    keys=[meta['pubkey'] for meta in candidate.resolved_accounts]
    if fault=='query_mint':query['accounts']=[keys.index(roles['base_mint'])]
    if fault=='query_extension':query['data_base64']=base64.b64encode(b'\x15\x01\x00').decode()
    if fault=='query_empty':query['data_base64']=base64.b64encode(b'\x15').decode()
    if fault=='immutable_target':immutable['accounts']=[keys.index(roles['user_base_token_account'])]
    if fault=='immutable_extra':immutable['accounts'].append(0)
    if fault=='wrong_program':immutable['programIdIndex']=keys.index(TOKEN_2022)
    if fault=='wrong_depth':query['stackHeight']=3
    if fault=='wrong_init_owner':initialize['data_base64']=base64.b64encode(b'\x12'+bytes(Pubkey.from_string(roles['pool']))).decode()
    native=native_flows.reconcile(candidate,result,trace,order,LIMITS);tokens=token_flows.reconcile(candidate,result,trace,native)
    assert tokens['state']!='reconciled' and not tokens['transfer_equations_verified']


@pytest.mark.asyncio
async def test_recorded_token_credit_at_canonical_address_cannot_hide_a_foreign_actual_owner():
    candidate,result,trace,raw,roles=await flow_fixture()
    address=roles['user_base_token_account'];keys=[meta['pubkey'] for meta in candidate.resolved_accounts];index=keys.index(address)
    for name in ('pre_tokens','post_tokens'):
        next(row for row in result['balance_metadata'][name] if row['account_index']==index)['owner']=roles['pool']
    value=result['post_accounts'][candidate.observation_addresses.index(address)];data=bytearray(accounts.data(value))
    data[32:64]=bytes(Pubkey.from_string(roles['pool']));value['data'][0]=base64.b64encode(data).decode()
    tokens=token_flows.reconcile(candidate,result,trace)
    assert all(row['unexplained_delta']=='0' for row in tokens['account_equations'])
    assert tokens['state']=='mismatch' and 'bound_token_role_identity_mismatch' in tokens['violations']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',[None,'missing_extension','after_initialization'])
async def test_new_token2022_ata_requires_immutable_owner_bytes_and_initialization_order(fault):
    candidate,result,trace,raw,roles,order,build,packet=await flow_fixture(include_context=True)
    keys=[meta['pubkey'] for meta in candidate.resolved_accounts];address=roles['user_base_token_account'];index=keys.index(address)
    assert roles['base_token_program']==TOKEN_2022
    rent=result['rent_observation']={'state':'observed','account':rent_account()}
    minimum=observation.minimum_balance(rent['account'],170);meta=result['balance_metadata']
    meta['pre_lamports'][index]='0';meta['post_lamports'][index]=str(minimum)
    meta['pre_tokens']=[row for row in meta['pre_tokens'] if row['account_index']!=index]
    next(row for row in meta['post_tokens'] if row['account_index']==index)['amount']='100'
    meta['post_lamports'][0]=str(int(meta['post_lamports'][0])-minimum)
    result['post_accounts'][candidate.observation_addresses.index(order.wallet)]['lamports']-=minimum
    value=result['post_accounts'][candidate.observation_addresses.index(address)];data=bytearray(accounts.data(value))
    data[64:72]=(100).to_bytes(8,'little');data+=b'\x02\x07\x00\x00\x00'
    if fault=='missing_extension':data=data[:165]
    result['post_accounts'][candidate.observation_addresses.index(address)]=envelope(data,TOKEN_2022,lamports=minimum)
    ata={'programIdIndex':keys.index(ASSOCIATED),'accounts':[keys.index(key) for key in
        (order.wallet,address,order.wallet,roles['base_mint'],SYSTEM,TOKEN_2022)],'stackHeight':3,
        'data_base64':base64.b64encode(b'\x01').decode(),'source_encoding':'partially_decoded_wire',
        'original_wire_verified':True,'parsed_type':None}
    children=[rpc_evidence.instruction(parsed(TOKEN_2022,'getAccountDataSize',{
        'mint':roles['base_mint'],'extensionTypes':['immutableOwner']},depth=4),candidate.resolved_accounts),
        rpc_evidence.instruction(parsed(SYSTEM,'createAccount',{'source':order.wallet,'newAccount':address,
            'lamports':minimum,'space':170,'owner':TOKEN_2022},depth=4),candidate.resolved_accounts),
        rpc_evidence.instruction(parsed(TOKEN_2022,'initializeImmutableOwner',{'account':address},depth=4),candidate.resolved_accounts),
        rpc_evidence.instruction(parsed(TOKEN_2022,'initializeAccount3',{'account':address,'mint':roles['base_mint'],
            'owner':order.wallet},depth=4),candidate.resolved_accounts)]
    if fault=='after_initialization':children[-2:]=children[-2:][::-1]
    result['inner_instructions'][0]['instructions'][1:1]=[ata,*children]
    native=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    tokens=token_flows.reconcile(candidate,result,trace,native)
    if fault is None:
        assert native['state']=='reconciled' and tokens['state']=='reconciled',tokens
        equation=next(row for row in tokens['account_equations'] if row['address']==address)
        assert equation['pre_amount'] is None and equation['pre_state']=='uninitialized_before_recorded_init'
        assert equation['post_amount']=='100' and not tokens['effects_verified']
    else:
        reason='associated_immutable_owner_post_state' if fault=='missing_extension' else 'associated_immutable_owner_already_initialized'
        assert tokens['state']=='mismatch' and reason in tokens['violations']
