import base64
import copy

import pytest
from solders.pubkey import Pubkey

from peritus.data.solana import AMM,TOKEN,TOKEN_2022
from peritus.execution import accounts,rpc_evidence,simulation,token_flows,transaction
from peritus.execution.instructions import associated
from test_account_evidence import FakeRPC,gather
from test_cpi_binding import cpi_fixture
from test_instruction_analysis import LIMITS,evidence
from test_rpc_simulation_evidence import parsed,with_balances
from test_unsigned_simulation import result_for,b58encode


async def flow_fixture(side='buy',*,cleanup=False,checked=True,wire=False,redirect=False,include_context=False,spend_all=False,method=None,amount_overrides=None,shared=False,router_changes=None,request=None):
    order,build,packet,data,pump_keys,roles=await cpi_fixture(side,method,shared=shared,request=request)
    records=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True))
    if not cleanup:
        body=build.build.model_dump(mode='json');body['cleanupInstruction']=None
        build=evidence(order,body);packet=await gather(order,build,FakeRPC(records))
    candidate=transaction.prepare(order,build,packet,LIMITS)
    raw=with_balances(result_for(candidate,records,data,pump_keys),candidate,packet)
    keys=[meta['pubkey'] for meta in candidate.resolved_accounts]
    pre={keys[row['accountIndex']]:row for row in raw['preTokenBalances']}
    if side=='buy':
        transfers=[('pool_base_token_account','user_base_token_account','pool',100),
            ('user_quote_token_account','pool_quote_token_account','user',order.amount-120 if spend_all else 10000),
            ('user_quote_token_account','protocol_fee_recipient_token_account','user',80),
            ('user_quote_token_account','coin_creator_vault_ata','user',20),
            ('user_quote_token_account','buyback_fee_recipient_token_account','user',20)]
    else:
        transfers=[('user_base_token_account','pool_base_token_account','user',order.amount if spend_all else 100),
            ('pool_quote_token_account','user_quote_token_account','pool',10000),
            ('pool_quote_token_account','protocol_fee_recipient_token_account','pool',80),
            ('pool_quote_token_account','coin_creator_vault_ata','pool',20),
            ('pool_quote_token_account','buyback_fee_recipient_token_account','pool',20)]
    if redirect:
        # A balanced but wrong-recipient base transfer; use another existing
        # account of the same mint (self-transfer) so quantity checks alone pass.
        source,target,authority,amount=transfers[0];transfers[0]=(source,source,authority,amount)
    if amount_overrides:
        transfers=[(source,target,authority,amount_overrides.get(target,amount)) for source,target,authority,amount in transfers]
    changes={key:0 for key in pre}
    instructions=raw['innerInstructions'][0]['instructions']
    pump_instructions=list(instructions);instructions.clear()
    def transfer(source,target,authority,amount,depth):
        identity=pre[source]
        if checked:
            info={'source':source,'destination':target,'authority':authority,'mint':identity['mint'],
                'tokenAmount':{'amount':str(amount),'decimals':identity['uiTokenAmount']['decimals']}}
        else:info={'source':source,'destination':target,'authority':authority,'amount':str(amount)}
        instruction=parsed(identity['programId'],'transferChecked' if checked else 'transfer',info)
        instruction['stackHeight']=depth
        if wire:
            normalized=base64.b64decode(rpc_evidence.instruction(instruction,candidate.resolved_accounts)['data_base64'])
            addresses=[source,identity['mint'],target,authority] if checked else [source,target,authority]
            instruction={'programId':identity['programId'],'accounts':addresses,'data':b58encode(normalized),'stackHeight':depth}
        instructions.append(instruction);changes[source]-=amount;changes[target]+=amount
    if shared:
        input_asset,output_asset=('base','quote') if side=='sell' else ('quote','base')
        wallet={'base':associated(order.wallet,order.mint,roles['base_token_program']),
            'quote':associated(order.wallet,roles['quote_mint'],roles['quote_token_program'])}
        pump_input=sum(amount for source,target,authority,amount in transfers if source==f'user_{input_asset}_token_account')
        pump_output=sum(amount for source,target,authority,amount in transfers if target==f'user_{output_asset}_token_account')
        router_changes=router_changes or {}
        funding=router_changes.get('funding',order.amount);refund=router_changes.get('refund',funding-pump_input)
        output=router_changes.get('output',pump_output)
        transfer(wallet[input_asset],roles[f'user_{input_asset}_token_account'],order.wallet,funding,2)
    instructions.extend(pump_instructions)
    for source,target,authority,amount in transfers:
        transfer(roles[source],roles[target],roles[authority],amount,3)
    if shared:
        if refund:transfer(roles[f'user_{input_asset}_token_account'],wallet[input_asset],roles['user'],refund,2)
        transfer(roles[f'user_{output_asset}_token_account'],wallet[output_asset],roles['user'],output,2)
    for row in raw['postTokenBalances']:
        index=row['accountIndex'];address=keys[index];delta=changes[address]
        row['uiTokenAmount']['amount']=str(int(row['uiTokenAmount']['amount'])+delta)
        observed=raw['accounts'][candidate.observation_addresses.index(address)];data=bytearray(accounts.data(observed))
        data[64:72]=int(row['uiTokenAmount']['amount']).to_bytes(8,'little');observed['data'][0]=base64.b64encode(data).decode()
        if int.from_bytes(data[109:113],'little')==1:
            observed['lamports']+=delta;raw['postBalances'][index]+=delta
    result=simulation.normalize_result(raw,candidate)
    trace=simulation.trace_diagnostics(order,build,packet,LIMITS,candidate,result)
    context=(order,build,packet) if include_context else ()
    return candidate,result,trace,raw,roles,*context


@pytest.mark.asyncio
@pytest.mark.parametrize('side',['buy','sell'])
@pytest.mark.parametrize('checked',[True,False])
@pytest.mark.parametrize('wire',[True,False])
async def test_raw_integer_transfers_reconcile_every_account_with_bound_pump_recipients_but_no_effect_authority(side,checked,wire):
    candidate,result,trace,raw,roles=await flow_fixture(side,checked=checked,wire=wire)
    ledger=token_flows.reconcile(candidate,result,trace)
    assert ledger['state']=='reconciled' and ledger['transfer_equations_verified']
    assert ledger['pending']==ledger['violations']==[] and len(ledger['transfers'])==5
    assert all(flow['pump_recipient_bound'] for flow in ledger['transfers'])
    assert ledger['transfers'][-1]['destination']==roles['buyback_fee_recipient_token_account']
    assert {flow['program'] for flow in ledger['transfers']}=={TOKEN,TOKEN_2022}
    assert all(row['unexplained_delta']=='0' for row in ledger['account_equations'])
    assert all(not ledger[name] for name in ('recipient_policy_complete','native_rent_conservation_verified',
        'fee_economics_verified','effects_verified','fill_authorized','signing_authorized','submission_authorized'))


@pytest.mark.asyncio
async def test_balanced_wrong_recipient_is_not_accepted_by_token_conservation_alone():
    candidate,result,trace,raw,roles=await flow_fixture(redirect=True)
    ledger=token_flows.reconcile(candidate,result,trace)
    assert all(row['unexplained_delta']=='0' for row in ledger['account_equations'])
    assert ledger['state']=='mismatch' and 'unbound_transfer_recipient_or_ancestry' in ledger['violations']
    assert not ledger['transfer_equations_verified']


@pytest.mark.asyncio
async def test_same_program_and_balanced_transfers_of_a_foreign_mint_cannot_replace_the_frozen_base_asset():
    candidate,result,trace,raw,roles=await flow_fixture(checked=False)
    foreign=str(Pubkey.new_unique());base=roles['base_mint']
    for name in ('preTokenBalances','postTokenBalances'):
        for row in raw[name]:
            if row['mint']==base:row['mint']=foreign
    for address in (roles['pool_base_token_account'],roles['user_base_token_account']):
        value=raw['accounts'][candidate.observation_addresses.index(address)];data=bytearray(accounts.data(value))
        data[:32]=bytes(Pubkey.from_string(foreign));value['data'][0]=base64.b64encode(data).decode()
    result=simulation.normalize_result(raw,candidate)
    ledger=token_flows.reconcile(candidate,result,trace)
    assert all(row['unexplained_delta']=='0' for row in ledger['account_equations'])
    assert ledger['state']=='mismatch' and 'bound_transfer_mint_mismatch' in ledger['violations']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault,expected',[
    ('amount','unexplained_token_balance_change'),('decimals','transfer_checked_mint_or_decimals'),
    ('mint','transfer_checked_mint_or_decimals'),('program','transfer_token_program_mismatch'),
    ('parent','unbound_transfer_recipient_or_ancestry'),('extra_account','token_transfer_shape'),
    ('hidden_tail','token_transfer_shape'),('changed_owner','token_identity_changed'),
    ('overdraft','intermediate_token_overdraft'),('readonly','readonly_transfer_account'),
    ('post_delegate','unsupported_post_token_controls'),('post_transfer_fee','unsupported_post_mint_controls')])
async def test_transfer_identity_ancestry_shape_and_per_account_changes_cannot_hide_behind_total_conservation(fault,expected):
    candidate,result,trace,raw,roles=await flow_fixture();result=copy.deepcopy(result)
    instruction=result['inner_instructions'][0]['instructions'][1];data=bytearray(base64.b64decode(instruction['data_base64']))
    if fault=='amount':data[1:9]=(101).to_bytes(8,'little')
    if fault=='decimals':data[9]=(data[9]+1)%256
    if fault=='mint':instruction['accounts'][1]=instruction['accounts'][3]
    if fault=='program':
        instruction['programIdIndex']=next(i for i,meta in enumerate(candidate.resolved_accounts) if meta['pubkey']==TOKEN)
    if fault=='parent':instruction['stackHeight']=2
    if fault=='extra_account':instruction['accounts'].append(instruction['accounts'][0])
    if fault=='hidden_tail':data+=b'\x00'
    if fault=='changed_owner':result['balance_metadata']['post_tokens'][0]['owner']=AMM
    if fault=='overdraft':data[1:9]=(2**64-1).to_bytes(8,'little')
    if fault=='readonly':
        candidate=copy.deepcopy(candidate);candidate.resolved_accounts[instruction['accounts'][0]]['isWritable']=False
    if fault in ('post_delegate','post_transfer_fee'):
        address=roles['pool_base_token_account'] if fault=='post_delegate' else roles['base_mint']
        value=result['post_accounts'][candidate.observation_addresses.index(address)];raw=bytearray(accounts.data(value))
        if fault=='post_delegate':raw[72:76]=b'\x01\x00\x00\x00'
        else:raw=raw[:166]+(1).to_bytes(2,'little')+bytes(2)
        value['data'][0]=base64.b64encode(raw).decode();value['space']=len(raw)
    instruction['data_base64']=base64.b64encode(data).decode()
    ledger=token_flows.reconcile(candidate,result,trace)
    assert ledger['state']=='mismatch' and expected in ledger['violations']
    assert not ledger['transfer_equations_verified'] and not ledger['effects_verified']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault,expected',[
    ('no_metadata','same_execution_metadata_incomplete'),('missing_pre','token_account_lifecycle_balance_missing'),
    ('missing_post','observed_post_token_balance_missing'),('delegate','delegate_or_unknown_transfer_authority'),
    ('no_binding','one_bound_pump_call_required'),('failed','node_simulation_failed'),
    ('sync','token_lifecycle_or_unreviewed_operation'),('close','token_lifecycle_or_unreviewed_operation')])
async def test_missing_and_lifecycle_evidence_never_invents_zero_balances_or_a_successful_fill(fault,expected):
    candidate,result,trace,raw,roles=await flow_fixture()
    metadata=result['balance_metadata'];instruction=result['inner_instructions'][0]['instructions'][1]
    source=instruction['accounts'][0]
    if fault=='no_metadata':metadata['state']='unavailable';metadata['pre_tokens']=metadata['post_tokens']=None
    if fault=='missing_pre':metadata['pre_tokens']=[row for row in metadata['pre_tokens'] if row['account_index']!=source]
    if fault=='missing_post':metadata['post_tokens']=[row for row in metadata['post_tokens'] if row['account_index']!=source]
    if fault=='delegate':
        for row in [*metadata['pre_tokens'],*metadata['post_tokens']]:
            if row['account_index']==source:row['owner']=AMM
    if fault=='no_binding':trace['bound_pump_calls']=[]
    if fault=='failed':result['node_simulation_succeeded']=False;result['post_accounts']=None
    if fault in ('sync','close'):
        target=next(i for i,meta in enumerate(candidate.resolved_accounts) if meta['pubkey']==roles['user_quote_token_account'])
        result['inner_instructions'][0]['instructions'].append(instruction|{
            'programIdIndex':next(i for i,meta in enumerate(candidate.resolved_accounts) if meta['pubkey']==TOKEN),
            'accounts':[target],'data_base64':base64.b64encode(b'\x11' if fault=='sync' else b'\x09').decode()})
    ledger=token_flows.reconcile(candidate,result,trace)
    assert ledger['state']!='reconciled' and expected in ledger['pending']
    assert not ledger['transfer_equations_verified'] and not ledger['fill_authorized']


@pytest.mark.asyncio
async def test_outer_native_cleanup_is_included_and_prevents_a_premature_complete_token_verdict():
    candidate,result,trace,raw,roles=await flow_fixture(cleanup=True)
    ledger=token_flows.reconcile(candidate,result,trace)
    assert ledger['state']=='incomplete' and 'token_lifecycle_or_unreviewed_operation' in ledger['pending']
    assert ledger['other_token_operations'][0]['depth']==1 and ledger['other_token_operations'][0]['discriminator']==9


@pytest.mark.asyncio
async def test_same_execution_prebalances_override_older_core_quantities_and_lifecycle_invalidates_running_balance():
    candidate,result,trace,raw,roles=await flow_fixture()
    instruction=result['inner_instructions'][0]['instructions'][1];source=instruction['accounts'][0]
    # These are execution-bank values, independent of the earlier core snapshot.
    for row in result['balance_metadata']['pre_tokens']:
        if row['account_index']==source:row['amount']='0'
    ledger=token_flows.reconcile(candidate,result,trace)
    assert 'intermediate_token_overdraft' in ledger['violations']
    # An earlier initialization/sync changes that running amount. Until its own
    # effects are proved, do not manufacture a definite overdraft from pre-state.
    result['inner_instructions'][0]['instructions'].insert(1,instruction|{
        'data_base64':base64.b64encode(b'\x12'+bytes(32)).decode(),'accounts':[source]})
    ledger=token_flows.reconcile(candidate,result,trace)
    assert 'intermediate_token_overdraft' not in ledger['violations']
    assert ledger['state']=='incomplete' and not ledger['transfer_equations_verified']
