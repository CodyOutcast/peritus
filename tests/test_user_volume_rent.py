import base64
import struct

import pytest
from solders.pubkey import Pubkey

from peritus.data.solana import AMM
from peritus.execution import accounts,native_flows,observation,rpc_evidence,token_flows
from peritus.execution.cpi import user_volume
from peritus.execution.instructions import SYSTEM
from test_account_evidence import envelope
from test_instruction_analysis import LIMITS
from test_native_flow_reconciliation import native_fixture
from test_rpc_simulation_evidence import parsed


def volume_account(user,*,padding=0,lamports=1517280):
    raw=bytes([86,255,112,14,102,53,154,250])+bytes(Pubkey.from_string(user))
    raw+=struct.pack('<?QQQq?QQ',True,100,200,300,-400,True,500,600)+bytes(padding)
    assert len(raw)==90+padding
    return envelope(raw,AMM,lamports=lamports)


@pytest.mark.parametrize('padding',[0,38,166])
def test_volume_prefix_preserves_raw_counters_and_actual_observed_zero_padded_allocation(padding):
    user=str(Pubkey.new_unique());value=volume_account(user,padding=padding);result=user_volume(value,user)
    assert result['space']==90+padding and result['account_hash']==accounts.digest(value)
    assert result['last_update_timestamp']=='-400' and result['current_sol_volume']=='300'
    assert result['total_unclaimed_tokens']=='100' and result['total_claimed_tokens']=='200'
    assert result['cashback_earned']=='500' and result['total_cashback_claimed']=='600'
    assert result['needs_claim'] and result['has_total_claimed_tokens'] and not result['behavior_verified']


@pytest.mark.parametrize('fault',['missing','owner','executable','zero_lamports','user','discriminator','short','bool_claim','bool_total','tail','space'])
def test_volume_prefix_rejects_unknown_layout_owner_user_controls_and_nonzero_extensions(fault):
    user=str(Pubkey.new_unique());value=volume_account(user);raw=bytearray(accounts.data(value))
    if fault=='owner':value['owner']=SYSTEM
    if fault=='executable':value['executable']=True
    if fault=='zero_lamports':value['lamports']=0
    if fault=='user':raw[8:40]=bytes(32)
    if fault=='discriminator':raw[0]^=1
    if fault=='short':raw=raw[:-1]
    if fault=='bool_claim':raw[40]=2
    if fault=='bool_total':raw[73]=2
    if fault=='tail':raw+=b'\x01'
    value['data'][0]=base64.b64encode(raw).decode();value['space']=len(raw)+(fault=='space')
    if fault=='missing':value=None
    with pytest.raises(ValueError):user_volume(value,user)


@pytest.mark.asyncio
@pytest.mark.parametrize('prefunded',[False,True])
@pytest.mark.parametrize('padding',[0,38])
async def test_exact_user_volume_rent_uses_observed_size_funding_and_bound_pump_pda_ancestry(prefunded,padding):
    candidate,result,trace,roles,order,_=await native_fixture()
    address=roles['user_volume_accumulator'];keys=[meta['pubkey'] for meta in candidate.resolved_accounts]
    index=keys.index(address);minimum=observation.minimum_balance(result['rent_observation']['account'],90+padding)
    existing=1000 if prefunded else 0;funding=minimum-existing;metadata=result['balance_metadata']
    metadata['pre_lamports'][index]=str(existing);metadata['post_lamports'][index]=str(minimum)
    metadata['post_lamports'][0]=str(int(metadata['post_lamports'][0])-funding)
    result['post_accounts'][candidate.observation_addresses.index(address)]=volume_account(order.wallet,padding=padding,lamports=minimum)
    result['post_accounts'][candidate.observation_addresses.index(order.wallet)]['lamports']-=funding
    def system(kind,info):return rpc_evidence.instruction(parsed(SYSTEM,kind,info,depth=3),candidate.resolved_accounts)
    if prefunded:
        operations=[system('transfer',{'source':order.wallet,'destination':address,'lamports':funding}),
            system('allocate',{'account':address,'space':90+padding}),system('assign',{'account':address,'owner':AMM})]
    else:operations=[system('createAccount',{'source':order.wallet,'newAccount':address,'lamports':funding,'space':90+padding,'owner':AMM})]
    result['inner_instructions'][0]['instructions'][1:1]=operations
    native=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    assert native['state']=='reconciled' and native['rent_funding_lamports']==str(funding)
    assert native['wrapped_input_funding_lamports']=='0' and native['user_volume_observation']['space']==90+padding
    assert native['rent_checks'][0]['kind']=='user_volume'
    assert native['rent_checks'][0]['expected_deficit_lamports']==str(funding)
    assert token_flows.reconcile(candidate,result,trace,native)['state']=='reconciled'
    assert not native['effects_verified'] and not native['fee_economics_verified']
    # The old combined cap would allow this rent using unused trade budget.
    strict=type(LIMITS)(LIMITS.maximum_compute_units,LIMITS.maximum_priority_fee_lamports,funding-1)
    bounded=native_flows.reconcile(candidate,result,trace,order,strict)
    assert funding<order.amount+strict.maximum_setup_lamports
    assert bounded['state']=='mismatch' and 'native_rent_funding_bound' in bounded['violations']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['owner','user','unknown_tail','under_rent','wrong_funder','wrong_parent','wrong_space','overfund','prefunded_create'])
async def test_volume_funding_cannot_hide_bad_control_state_ancestry_extra_rent_or_invalid_creation(fault):
    candidate,result,trace,roles,order,_=await native_fixture()
    address=roles['user_volume_accumulator'];keys=[meta['pubkey'] for meta in candidate.resolved_accounts];index=keys.index(address)
    minimum=observation.minimum_balance(result['rent_observation']['account'],90)
    value=volume_account(order.wallet,lamports=minimum);funding=minimum;metadata=result['balance_metadata']
    metadata['post_lamports'][index]=str(minimum);metadata['post_lamports'][0]=str(int(metadata['post_lamports'][0])-minimum)
    result['post_accounts'][candidate.observation_addresses.index(order.wallet)]['lamports']-=minimum
    if fault=='owner':value['owner']=SYSTEM
    if fault=='user':value=volume_account(roles['pool'],lamports=minimum)
    if fault=='unknown_tail':value['data'][0]=base64.b64encode(accounts.data(value)+b'\x01').decode();value['space']+=1
    if fault=='under_rent':value['lamports']-=1;metadata['post_lamports'][index]=str(minimum-1)
    if fault=='overfund':funding+=1
    if fault=='prefunded_create':metadata['pre_lamports'][index]='1'
    result['post_accounts'][candidate.observation_addresses.index(address)]=value
    source=order.wallet if fault!='wrong_funder' else roles['pool']
    operation=rpc_evidence.instruction(parsed(SYSTEM,'createAccount',{'source':source,'newAccount':address,
        'lamports':funding,'space':90 if fault!='wrong_space' else 128,'owner':AMM},depth=3 if fault!='wrong_parent' else 2),candidate.resolved_accounts)
    result['inner_instructions'][0]['instructions'].insert(1,operation)
    native=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    assert native['state']=='mismatch' and not native['native_equations_verified']
    if fault=='prefunded_create':assert 'native_create_target_prefunded' in native['violations']
    assert not token_flows.reconcile(candidate,result,trace,native)['effects_verified']
