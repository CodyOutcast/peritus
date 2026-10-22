import base64
from datetime import datetime,timezone
import json
from pathlib import Path
import struct

import pytest
from solders.pubkey import Pubkey

from peritus.data.execution import ExecutionDecoder
from peritus.data.solana import AMM,SOL,TOKEN,GLOBAL_CONFIG,FEE_CONFIG,FEE_PROGRAM
from peritus.execution.cpi import bind_pump,CPIError
from peritus.execution import accounts
from peritus.execution.instructions import Decoder,JUPITER,SYSTEM,ASSOCIATED,pda,associated
from peritus.execution.jupiter import BuildEvidence,Build
from test_account_evidence import setup,FakeRPC,gather,envelope,wallet_token,fixture_state
from test_instruction_analysis import LIMITS,meta,evidence,bundle


async def cpi_fixture(side='buy',method=None,*,request=None,creator_present=None,mayhem=None,buyback_share=2000,shared=False):
    order,build,records,pool=setup(side);base_program=records[order.mint]['owner']
    if request:
        order=request;_,body=bundle(side,base_program=base_program,request=order)
        records,pool=fixture_state(order,body);build=evidence(order,body)
    if creator_present is not None or mayhem is not None:
        raw=bytearray(accounts.data(records[order.pool]))
        # Independent fixed Borsh prefix: six pubkeys, LP supply, creator.
        if creator_present is False:raw[211:243]=bytes(32);pool=pool|{'coin_creator':str(Pubkey.default())}
        if mayhem is not None:raw[243]=int(mayhem);pool=pool|{'is_mayhem_mode':mayhem}
        records[order.pool]=envelope(raw,AMM,lamports=records[order.pool]['lamports'])
    creator=pda(AMM,b'creator_vault',bytes(Pubkey.from_string(pool['coin_creator'])))
    recipient=str(Pubkey.new_unique());raw=bytearray(accounts.data(records[GLOBAL_CONFIG]))
    recipient_offset=385 if pool['is_mayhem_mode'] else 57
    raw[recipient_offset:recipient_offset+32]=bytes(Pubkey.from_string(recipient))
    records[GLOBAL_CONFIG]=envelope(raw,AMM)
    buyback=str(Pubkey.new_unique());global_schema=next(t for t in ExecutionDecoder().amm['types'] if t['name']=='GlobalConfig')
    offset=8
    for field in global_schema['type']['fields']:
        if field['name']=='buyback_fee_recipients':break
        kind=field['type'];offset+=32 if kind=='pubkey' else 1 if kind=='bool' or kind=='u8' else 8 if kind=='u64' else kind['array'][1]*32
    raw=bytearray(accounts.data(records[GLOBAL_CONFIG]));raw[offset:offset+32]=bytes(Pubkey.from_string(buyback))
    raw[offset+8*32:offset+8*32+8]=buyback_share.to_bytes(8,'little');records[GLOBAL_CONFIG]=envelope(raw,AMM)
    user=pda(JUPITER,b'authority',b'\x07') if shared else order.wallet
    roles={'pool':order.pool,'user':user,'global_config':GLOBAL_CONFIG,'base_mint':order.mint,'quote_mint':SOL,
        'user_base_token_account':associated(user,order.mint,base_program),'user_quote_token_account':associated(user,SOL,TOKEN),
        'pool_base_token_account':pool['pool_base_token_account'],'pool_quote_token_account':pool['pool_quote_token_account'],
        'protocol_fee_recipient':recipient,'protocol_fee_recipient_token_account':associated(recipient,SOL,TOKEN),
        'base_token_program':base_program,'quote_token_program':TOKEN,'system_program':SYSTEM,'associated_token_program':ASSOCIATED,
        'event_authority':pda(AMM,b'__event_authority'),'program':AMM,'coin_creator_vault_ata':associated(creator,SOL,TOKEN),
        'coin_creator_vault_authority':creator,'fee_config':FEE_CONFIG,'fee_program':FEE_PROGRAM}
    method=method or ('sell' if side=='sell' else 'buy_exact_quote_in')
    if method!='sell':roles.update(global_volume_accumulator=pda(AMM,b'global_volume_accumulator'),
        user_volume_accumulator=pda(AMM,b'user_volume_accumulator',bytes(Pubkey.from_string(user))))
    schema=next(x for x in Decoder().pump['instructions'] if x['name']==method)
    extra={}
    if pool['coin_creator']!=str(Pubkey.default()):extra['pool_v2']=pda(AMM,b'pool-v2',bytes(Pubkey.from_string(order.mint)))
    extra|={'buyback_fee_recipient':buyback,'buyback_fee_recipient_token_account':associated(buyback,SOL,TOKEN)}
    body=build.build.model_dump()
    if shared:
        _,shared_body=bundle(side,shared=True,base_program=base_program,request=order)
        body['swapInstruction']=shared_body['swapInstruction']
        records[roles['user_base_token_account']]=wallet_token(order.mint,user,17,program=base_program)
        records[roles['user_quote_token_account']]=wallet_token(SOL,user,31,native=True)
    body['swapInstruction']['accounts']+= [
        meta(roles[a['name']],writable=a.get('writable',False)) for a in schema['accounts'] if a['name']!='user' or shared]
    body['swapInstruction']['accounts'][1 if shared else 0]['isWritable']=True
    body['swapInstruction']['accounts']+=[meta(address,writable=name=='buyback_fee_recipient_token_account') for name,address in extra.items()]
    records[roles['protocol_fee_recipient_token_account']]=wallet_token(SOL,recipient,0,native=True)
    records[roles['coin_creator_vault_ata']]=wallet_token(SOL,creator,0,native=True)
    records[extra['buyback_fee_recipient_token_account']]=wallet_token(SOL,buyback,0,native=True)
    if shared:
        table=str(Pubkey.new_unique());addresses=[order.pool,order.mint,GLOBAL_CONFIG,FEE_CONFIG,SOL,
            roles['user_base_token_account'],roles['user_quote_token_account']]
        raw=struct.pack('<IQQBB',1,2**64-1,900,0,0)+bytes(34)
        records[table]=envelope(raw+b''.join(bytes(Pubkey.from_string(address)) for address in addresses),accounts.ALT)
        body['addressesByLookupTableAddress']={table:addresses}
    build=evidence(order,body);packet=await gather(order,build,FakeRPC(records))
    data=bytes(schema['discriminator'])
    data+=((100 if method=='buy' else order.amount).to_bytes(8,'little'))
    data+=((order.amount if method=='buy' else 99).to_bytes(8,'little'))
    if method!='sell':data+=b'\x00'
    keys=[roles[a['name']] for a in schema['accounts']]
    keys+=list(extra.values());roles|=extra
    return order,build,packet,data,keys,roles


@pytest.mark.asyncio
@pytest.mark.parametrize('side,method',[('buy','buy'),('buy','buy_exact_quote_in'),('sell','sell')])
async def test_pump_role_binding_uses_native_state_fee_destinations_and_frozen_order(side,method):
    order,build,packet,data,keys,roles=await cpi_fixture(side,method)
    result=bind_pump(order,build,packet,LIMITS,AMM,keys,data)
    assert result['method']==method and result['roles']==roles and result['role_addresses_bound']
    assert not result['full_trace_verified'] and not result['effects_verified'] and not result['signing_authorized']
    assert result['arguments'][{'buy':'max_quote_amount_in','buy_exact_quote_in':'spendable_quote_in','sell':'base_amount_in'}[method]]==str(order.amount)


@pytest.mark.asyncio
@pytest.mark.parametrize('role',['user','pool','base_mint','user_base_token_account','pool_base_token_account',
    'protocol_fee_recipient','protocol_fee_recipient_token_account','coin_creator_vault_ata','fee_program',
    'user_volume_accumulator','event_authority'])
async def test_foreign_cpi_recipient_owner_vault_program_or_volume_pda_is_refused(role):
    order,build,packet,data,keys,roles=await cpi_fixture()
    keys[keys.index(roles[role])]=str(Pubkey.new_unique())
    with pytest.raises(CPIError):bind_pump(order,build,packet,LIMITS,AMM,keys,data)


@pytest.mark.asyncio
async def test_cpi_hidden_tail_extra_accounts_amount_change_or_underprotected_output_is_refused():
    order,build,packet,data,keys,roles=await cpi_fixture()
    for changed in (data+b'\x00',data[:8]+(order.amount+1).to_bytes(8,'little')+data[16:],
        data[:16]+(98).to_bytes(8,'little')+data[24:]):
        with pytest.raises(ValueError):bind_pump(order,build,packet,LIMITS,AMM,keys,changed)
    with pytest.raises(CPIError,match='arity'):bind_pump(order,build,packet,LIMITS,AMM,keys+[SOL],data)
    with pytest.raises(CPIError,match='foreign_pump_program'):bind_pump(order,build,packet,LIMITS,JUPITER,keys,data)


@pytest.mark.asyncio
@pytest.mark.parametrize('side,method',[('buy','buy'),('buy','buy_exact_quote_in'),('sell','sell')])
@pytest.mark.parametrize('creator_present',[True,False])
@pytest.mark.parametrize('mayhem',[True,False])
async def test_current_v1_remaining_accounts_follow_exact_sdk_order_and_record_unreviewed_pool_v2_state(side,method,creator_present,mayhem):
    order,build,packet,data,keys,roles=await cpi_fixture(side,method,creator_present=creator_present,mayhem=mayhem)
    result=bind_pump(order,build,packet,LIMITS,AMM,keys,data)
    expected=26 if side=='buy' else 24
    assert len(keys)==expected-(not creator_present)
    assert result['account_profile']=='sdk_2_1_0_v1_with_buyback' and result['roles']==roles
    assert result['buyback_share_bps']=='2000' and not result['fee_split_verified']
    if creator_present:
        assert keys[-3]==pda(AMM,b'pool-v2',bytes(Pubkey.from_string(order.mint)))
        assert result['pool_v2_observation']['state']=='absent' and not result['pool_v2_observation']['layout_verified']
    else:assert result['pool_v2_observation'] is None
    assert keys[-2:]==[roles['buyback_fee_recipient'],associated(roles['buyback_fee_recipient'],SOL,TOKEN)]
    assert not result['full_trace_verified'] and not result['effects_verified'] and not result['signing_authorized']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['missing_tail','extra_tail','tail_order','pool_v2_address','buyback_wallet','buyback_ata',
    'pool_v2_writable','wallet_writable','ata_readonly','pool_v2_foreign_owner','pool_v2_executable','pool_v2_system_data',
    'ata_owner','ata_mint','ata_authority','ata_delegate','ata_native_option','ata_unsynced','unconfigured_buybacks'])
async def test_remaining_account_tail_cannot_hide_foreign_recipients_privilege_changes_or_invalid_native_controls(fault):
    order,build,packet,data,keys,roles=await cpi_fixture();records=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True))
    if fault=='missing_tail':keys=keys[:-1]
    if fault=='extra_tail':keys=keys+[SOL]
    if fault=='tail_order':keys[-2:]=keys[-2:][::-1]
    if fault=='pool_v2_address':keys[-3]=str(Pubkey.new_unique())
    if fault=='buyback_wallet':keys[-2]=str(Pubkey.new_unique())
    if fault=='buyback_ata':keys[-1]=str(Pubkey.new_unique())
    if fault in ('pool_v2_writable','wallet_writable','ata_readonly'):
        body=build.build.model_dump(mode='json');role={'pool_v2_writable':'pool_v2','wallet_writable':'buyback_fee_recipient',
            'ata_readonly':'buyback_fee_recipient_token_account'}[fault]
        for meta in body['swapInstruction']['accounts']:
            if meta['pubkey']==roles[role]:meta['isWritable']=fault!='ata_readonly'
        build=evidence(order,body)
    if fault.startswith('pool_v2_') and fault not in ('pool_v2_address','pool_v2_writable'):
        records[roles['pool_v2']]=envelope(b'' if fault!='pool_v2_system_data' else b'bad',
            TOKEN if fault=='pool_v2_foreign_owner' else SYSTEM,executable=fault=='pool_v2_executable')
    if fault.startswith('ata_') and fault!='ata_readonly':
        address=roles['buyback_fee_recipient_token_account'];value=records[address];raw=bytearray(accounts.data(value))
        if fault=='ata_owner':value['owner']=AMM
        if fault=='ata_mint':raw[:32]=bytes(Pubkey.from_string(order.mint))
        if fault=='ata_authority':raw[32:64]=bytes(Pubkey.from_string(order.wallet))
        if fault=='ata_delegate':raw[72:76]=b'\x01\x00\x00\x00'
        if fault=='ata_native_option':raw[109:113]=bytes(4)
        if fault=='ata_unsynced':value['lamports']+=1
        value['data'][0]=base64.b64encode(raw).decode()
    if fault=='unconfigured_buybacks':
        raw=bytearray(accounts.data(records[GLOBAL_CONFIG]));needle=bytes(Pubkey.from_string(roles['buyback_fee_recipient']))
        start=raw.index(needle);raw[start:start+8*32]=bytes(8*32);records[GLOBAL_CONFIG]=envelope(raw,AMM)
    packet=await gather(order,build,FakeRPC(records))
    with pytest.raises(CPIError):bind_pump(order,build,packet,LIMITS,AMM,keys,data)


@pytest.mark.asyncio
@pytest.mark.parametrize('state',['amm_layout_unreviewed','system_empty'])
async def test_derived_readonly_pool_v2_observation_never_invents_an_account_layout(state):
    order,build,packet,data,keys,roles=await cpi_fixture();records=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True))
    records[roles['pool_v2']]=envelope(b'opaque protocol state' if state.startswith('amm') else b'',AMM if state.startswith('amm') else SYSTEM)
    packet=await gather(order,build,FakeRPC(records));result=bind_pump(order,build,packet,LIMITS,AMM,keys,data)
    observed=result['pool_v2_observation']
    assert observed['state']==state and observed['account_hash']==accounts.digest(records[roles['pool_v2']])
    assert not observed['layout_verified'] and not result['fee_split_verified'] and not result['full_trace_verified']


@pytest.mark.asyncio
async def test_missing_buyback_token_account_remains_pending_rent_and_effect_evidence():
    order,build,packet,data,keys,roles=await cpi_fixture();records=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True))
    records[roles['buyback_fee_recipient_token_account']]=None
    packet=await gather(order,build,FakeRPC(records));result=bind_pump(order,build,packet,LIMITS,AMM,keys,data)
    assert 'buyback_fee_recipient_token_account' in result['pending_account_initializations']
    assert not result['effects_verified'] and not result['fill_authorized']
