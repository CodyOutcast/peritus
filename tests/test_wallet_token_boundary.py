import base64
import json
import uuid

import httpx
from pydantic import SecretStr
import pytest
from solders.pubkey import Pubkey

from peritus.db import make_pool
from peritus.data.solana import AMM,GLOBAL_CONFIG
from peritus.execution import accounts,token_flows,trade_bounds,wallet_boundary,native_flows,simulate,probe,quote_operations
from peritus.execution.cpi import bind_pump,CPIError
from test_instruction_analysis import LIMITS
from test_token_flow_reconciliation import flow_fixture
from test_native_flow_reconciliation import close_post
from test_rent_observation import rent_account
from test_account_evidence import FakeRPC,gather,envelope
from test_cpi_binding import cpi_fixture
from test_jupiter_operations import candidate as admitted


def reconcile(fixture):
    candidate,result,trace,raw,roles,order,build,_=fixture
    tokens=token_flows.reconcile(candidate,result,trace)
    bounds=trade_bounds.reconcile(order,build,candidate,result,trace,tokens)
    return wallet_boundary.reconcile(order,build,candidate,result,trace,tokens,bounds),tokens,bounds


@pytest.mark.asyncio
@pytest.mark.parametrize('side,method',[('buy','buy'),('buy','buy_exact_quote_in'),('sell','sell')])
@pytest.mark.parametrize('checked',[True,False])
@pytest.mark.parametrize('wire',[True,False])
async def test_shared_wallet_amounts_match_pump_and_preserve_nonzero_intermediary_inventory(side,method,checked,wire):
    fixture=await flow_fixture(side,method=method,shared=True,checked=checked,wire=wire,spend_all=True,include_context=True)
    report,tokens,bounds=reconcile(fixture)
    assert tokens['state']=='reconciled',tokens
    assert bounds['state']=='bounded',bounds
    assert report['state']=='matched' and report['wallet_trade_amounts_match'],report
    assert report['observed_amounts']['input_amount']==str(fixture[-3].amount)
    assert report['observed_amounts']['scope']=='shared_jupiter'
    assert len(report['intermediaries'])==2
    assert {row['pre_amount'] for row in report['intermediaries']}=={'17','31'}
    assert all(row['delta']=='0' for row in report['intermediaries'])
    assert sum(flow['pump_recipient_bound'] for flow in tokens['transfers'])==5
    assert sum(flow['router_recipient_bound'] for flow in tokens['transfers'])==2
    assert not any(report[key] for key in ('runtime_signer_attested','deployed_router_semantics_accepted',
        'full_wallet_effects_verified','effects_verified','financial_evidence_authorized','fill_authorized',
        'signing_authorized','submission_authorized'))


@pytest.mark.asyncio
async def test_unused_buy_input_returns_to_wallet_instead_of_becoming_router_dust():
    fixture=await flow_fixture(shared=True,include_context=True)
    report,tokens,bounds=reconcile(fixture)
    assert report['state']=='matched',report
    assert report['observed_amounts']['input_amount']=='10120'
    assert report['observed_amounts']['gross_shared_input_funding']==str(fixture[-3].amount)
    assert int(report['observed_amounts']['shared_input_refund'])==fixture[-3].amount-10120
    assert tokens['state']=='reconciled' and bounds['state']=='bounded'


@pytest.mark.asyncio
@pytest.mark.parametrize('changes,expected',[
    ({'refund':0},'wallet_pump_input_disagreement'),
    ({'output':99},'wallet_pump_output_disagreement'),
    ({'output':101},'wallet_pump_output_disagreement'),
    ({'funding':10119,'refund':0},'wallet_pump_input_disagreement'),
    ({'funding':1234568,'refund':1224448},'shared_gross_input_funding_bound')])
async def test_balanced_and_bounded_pump_cannot_hide_router_dust_subsidy_retention_or_excess_gross_funding(changes,expected):
    fixture=await flow_fixture(shared=True,include_context=True,router_changes=changes)
    report,tokens,bounds=reconcile(fixture)
    assert tokens['state']=='reconciled' and bounds['state']=='bounded'
    assert all(row['unexplained_delta']=='0' for row in tokens['account_equations'])
    assert report['state']=='mismatch' and expected in report['violations'],report
    if expected!='shared_gross_input_funding_bound':assert 'shared_intermediary_balance_changed' in report['violations']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['fund_after_pump','refund_before_pump','output_before_pump','nested_router',
    'wrong_authority','wrong_wallet_target','foreign_outer','foreign_parent'])
async def test_shared_edges_require_actual_wallet_roles_parent_depth_and_phase(fault):
    fixture=list(await flow_fixture(shared=True,include_context=True));candidate,result,trace,raw,roles,*_=fixture
    rows=result['inner_instructions'][0]['instructions'];funding=rows[0];refund=rows[-2];output=rows[-1]
    if fault=='fund_after_pump':rows.remove(funding);rows.append(funding)
    if fault=='refund_before_pump':rows.remove(refund);rows.insert(0,refund)
    if fault=='output_before_pump':rows.remove(output);rows.insert(0,output)
    if fault=='nested_router':output['stackHeight']=3
    if fault=='wrong_authority':output['accounts'][-1]=funding['accounts'][-1]
    if fault=='wrong_wallet_target':output['accounts'][2]=output['accounts'][0]
    if fault=='foreign_outer':result['inner_instructions'][0]['index']=candidate.swap_index-1
    if fault=='foreign_parent':rows.insert(0,funding|{'programIdIndex':output['programIdIndex'],'stackHeight':2})
    tokens=token_flows.reconcile(candidate,result,trace)
    assert tokens['state']=='mismatch',tokens
    assert {'shared_transfer_phase','unbound_transfer_recipient_or_ancestry'}&set(tokens['violations'])


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['candidate','result','order','build','binding','tokens','bounds','metadata','missing_pre','missing_post'])
async def test_wallet_boundary_never_substitutes_missing_or_mismatched_sources_with_zero(fault):
    fixture=await flow_fixture(shared=True,include_context=True)
    candidate,result,trace,raw,roles,order,build,_=fixture;report,tokens,bounds=reconcile(fixture)
    if fault=='candidate':tokens['candidate_hash']='0'*64
    if fault=='result':bounds['simulation_result_hash']='0'*64
    if fault=='order':order=order.model_copy(update={'amount':order.amount+1})
    if fault=='build':build=build.model_copy(update={'response_sha256':'0'*64})
    if fault=='binding':trace['bound_pump_calls'][0]['order_hash']='0'*64
    if fault=='tokens':tokens['state']='incomplete'
    if fault=='bounds':bounds['state']='incomplete'
    if fault=='metadata':result['balance_metadata']['state']='partial'
    if fault in ('missing_pre','missing_post'):
        index=next(i for i,meta in enumerate(candidate.resolved_accounts) if meta['pubkey']==roles['user_quote_token_account'])
        field='pre_tokens' if fault=='missing_pre' else 'post_tokens'
        result['balance_metadata'][field]=[row for row in result['balance_metadata'][field] if row['account_index']!=index]
        # A caller cannot relabel a different simulation as the same result.
        tokens['simulation_result_hash']=bounds['simulation_result_hash']=accounts.digest(result)
    report=wallet_boundary.reconcile(order,build,candidate,result,trace,tokens,bounds)
    assert report['state']=='incomplete' and not report['wallet_trade_amounts_match'],report
    assert not report['violations']
    if fault not in ('missing_pre','missing_post'):assert report['observed_amounts'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize('side',['buy','sell'])
async def test_direct_wallet_boundary_stays_scoped_and_has_no_intermediary_claim(side):
    fixture=await flow_fixture(side,spend_all=True,include_context=True)
    report,_,_=reconcile(fixture)
    assert report['state']=='matched' and report['observed_amounts']['scope']=='direct_wallet'
    assert report['intermediaries']==[] and report['observed_amounts']['gross_shared_input_funding'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize('side',['buy','sell'])
@pytest.mark.parametrize('cleanup',[False,True])
async def test_shared_native_movements_and_wallet_only_cleanup_reconcile_all_lamports_with_same_bank_rent(side,cleanup):
    fixture=list(await flow_fixture(side,shared=True,spend_all=True,include_context=True,cleanup=cleanup))
    candidate,result,trace,raw,roles,order,*_=fixture
    wallet_wsol=trace['bound_pump_calls'][0]['wallet_tokens']['quote']
    if cleanup:close_post(candidate,result,wallet_wsol,order.wallet)
    result['rent_observation']={'state':'observed','account':rent_account()}
    report=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    assert report['state']=='reconciled',report
    tokens=token_flows.reconcile(candidate,result,trace,report)
    assert tokens['state']=='reconciled',tokens
    if cleanup:
        assert report['flows'][-1]['source']==wallet_wsol
        assert report['flows'][-1]['source']!=roles['user_quote_token_account']
    assert not report['effects_verified'] and not report['fill_authorized']


@pytest.mark.asyncio
async def test_balanced_shared_output_subsidy_is_durably_rejected_and_reused_without_keys_or_rpc(settings):
    settings,order,_=await admitted(settings)
    settings=settings.model_copy(update={'helius_api_key':SecretStr('fixture-key')})
    fixture=await flow_fixture(shared=True,spend_all=True,include_context=True,request=order,router_changes={'output':101})
    prepared,result,trace,raw,roles,order,build,packet=fixture
    records=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True));rpc=FakeRPC(records);calls=[]
    raw['accounts'].append(rent_account())
    def respond(http):
        calls.append(http)
        if http.method=='GET':return httpx.Response(200,json=build.build.model_dump(mode='json'))
        payload=json.loads(http.content);method=payload['method']
        if method in ('getGenesisHash','getSlot','getMultipleAccounts'):value=rpc.response(method,payload['params'])
        elif method=='getBlockHeight':value=100
        elif method=='getFeeForMessage':value={'context':{'slot':1000},'value':47000}
        else:
            assert method=='simulateTransaction' and payload['params'][0]==prepared.transaction_base64
            value={'context':{'slot':1000},'value':raw}
        return httpx.Response(200,json={'jsonrpc':'2.0','id':1,'result':value})
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        quote=await quote_operations.run(pool,settings,order.operation_id,client)
        source=await probe.run(pool,settings,uuid.UUID(quote['request_id']),LIMITS,client=client)
        assert source['state']=='completed'
        first=await simulate.run(pool,settings,uuid.UUID(source['id']),50000,client=client)
        assert first['state']=='rejected' and first['error_code']=='wallet_boundary_mismatch',first
        diagnostic=first['diagnostic']
        assert diagnostic['token_transfer_reconciliation']['state']=='reconciled'
        assert diagnostic['native_balance_reconciliation']['state']=='reconciled'
        assert diagnostic['actual_trade_bounds']['state']=='bounded'
        assert 'shared_intermediary_balance_changed' in diagnostic['wallet_token_boundary']['violations']
        count=len(calls)
        empty=settings.model_copy(update={'helius_api_key':SecretStr(''),'jupiter_api_key':SecretStr('')})
        assert await simulate.run(pool,empty,uuid.UUID(source['id']),50000,client=client)==first
        assert len(calls)==count and not diagnostic['fill_authorized'] and not diagnostic['signing_authorized']


@pytest.mark.asyncio
async def test_shared_fee_role_cannot_alias_a_wallet_trade_account():
    order,build,packet,data,keys,roles=await cpi_fixture(shared=True,mayhem=False)
    records=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True))
    raw=bytearray(accounts.data(records[GLOBAL_CONFIG]))
    raw[57:89]=bytes(Pubkey.from_string(order.wallet));records[GLOBAL_CONFIG]=envelope(raw,AMM)
    keys[keys.index(roles['protocol_fee_recipient'])]=order.wallet
    wallet_quote=build.build.swapInstruction.accounts[2].pubkey
    keys[keys.index(roles['protocol_fee_recipient_token_account'])]=wallet_quote
    packet=await gather(order,build,FakeRPC(records))
    with pytest.raises(CPIError,match='cpi_financial_alias'):bind_pump(order,build,packet,LIMITS,AMM,keys,data)


@pytest.mark.asyncio
async def test_shared_authority_wsol_cannot_be_closed_as_a_wallet_rent_refund():
    fixture=await flow_fixture(shared=True,spend_all=True,include_context=True)
    candidate,result,trace,raw,roles,order,*_=fixture
    result['rent_observation']={'state':'observed','account':rent_account()}
    keys=[meta['pubkey'] for meta in candidate.resolved_accounts]
    result['inner_instructions'][0]['instructions'].append({'programIdIndex':keys.index(roles['quote_token_program']),
        'accounts':[keys.index(roles['user_quote_token_account']),keys.index(order.wallet),keys.index(roles['user'])],
        'data_base64':base64.b64encode(b'\x09').decode(),'stackHeight':2,'source_encoding':'partially_decoded_wire'})
    report=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    assert report['state']=='mismatch' and 'unapproved_native_close_refund' in report['violations']
