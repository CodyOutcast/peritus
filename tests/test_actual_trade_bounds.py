import copy

import pytest

from peritus.execution import token_flows,trade_bounds
from test_token_flow_reconciliation import flow_fixture


@pytest.mark.asyncio
@pytest.mark.parametrize('side,method',[('buy','buy'),('buy','buy_exact_quote_in'),('sell','sell')])
async def test_actual_transfers_cover_frozen_trade_bounds_including_split_fees_but_never_authorize_a_fill(side,method):
    candidate,result,trace,raw,roles,order,build,_=await flow_fixture(side,method=method,spend_all=True,include_context=True)
    tokens=token_flows.reconcile(candidate,result,trace);bounds=trade_bounds.reconcile(order,build,candidate,result,trace,tokens)
    assert bounds['state']=='bounded' and bounds['pump_boundary_bounds_verified']
    amounts=bounds['observed_amounts']
    assert amounts['input_amount']==str(order.amount) and amounts['method']==method
    assert int(amounts['output_amount'])>=int(amounts['minimum_output'])>=order.minimum_output
    assert amounts['authority_scope']=='direct_wallet'
    if side=='buy':
        # Every quote leg, including configured creator/protocol/buyback fees,
        # consumes the frozen input; fees must not be counted again later.
        assert int(amounts['quote_debit'])==sum(int(flow['amount']) for flow in tokens['transfers'] if flow['source']==roles['user_quote_token_account'])
    assert not any(bounds[name] for name in ('amm_fee_economics_verified','full_wallet_effects_verified','effects_verified',
        'fill_authorized','signing_authorized','submission_authorized'))


@pytest.mark.asyncio
@pytest.mark.parametrize('side,method,amounts,expected',[
    ('buy','buy_exact_quote_in',{'user_base_token_account':98},'actual_output_below_frozen_minimum'),
    ('buy','buy',{'user_base_token_account':101},'actual_exact_base_output_mismatch'),
    ('buy','buy_exact_quote_in',{'pool_quote_token_account':1234567},'actual_buy_input_bound'),
    ('buy','buy_exact_quote_in',{'pool_quote_token_account':0,'protocol_fee_recipient_token_account':0,
        'coin_creator_vault_ata':0,'buyback_fee_recipient_token_account':0},'actual_buy_input_bound'),
    ('sell','sell',{'pool_base_token_account':100},'actual_sell_input_mismatch'),
    ('sell','sell',{'user_quote_token_account':98},'actual_output_below_frozen_minimum'),
    ('sell','sell',{'pool_base_token_account':1234568},'actual_sell_input_mismatch')])
async def test_perfectly_balanced_and_recipient_bound_transfers_still_fail_changed_actual_trade_amounts(side,method,amounts,expected):
    candidate,result,trace,raw,roles,order,build,_=await flow_fixture(side,method=method,spend_all=True,
        include_context=True,amount_overrides=amounts)
    tokens=token_flows.reconcile(candidate,result,trace)
    assert tokens['state']=='reconciled'  # Conservation alone is insufficient.
    bounds=trade_bounds.reconcile(order,build,candidate,result,trace,tokens)
    assert bounds['state']=='mismatch' and expected in bounds['violations']
    assert not bounds['pump_boundary_bounds_verified'] and not bounds['fill_authorized']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['candidate','result','order','build','pump_binding','metadata','no_flows'])
async def test_missing_observations_and_mismatched_proof_sources_never_produce_zero_input_output_facts(fault):
    candidate,result,trace,raw,roles,order,build,_=await flow_fixture(spend_all=True,include_context=True)
    tokens=token_flows.reconcile(candidate,result,trace)
    if fault=='candidate':tokens['candidate_hash']='0'*64
    if fault=='result':result=copy.deepcopy(result);result['logs_count']+=1
    if fault=='order':order=order.model_copy(update={'amount':order.amount+1})
    if fault=='build':build=build.model_copy(update={'response_sha256':'0'*64})
    if fault=='pump_binding':trace['bound_pump_calls'][0]['order_hash']='0'*64
    if fault=='metadata':tokens['state']='incomplete';tokens['pending']=['same_execution_metadata_incomplete']
    if fault=='no_flows':tokens['state']='incomplete';tokens['transfers']=[]
    bounds=trade_bounds.reconcile(order,build,candidate,result,trace,tokens)
    assert bounds['state']=='incomplete' and bounds['observed_amounts'] is None
    assert not bounds['violations'] and not bounds['pump_boundary_bounds_verified']
