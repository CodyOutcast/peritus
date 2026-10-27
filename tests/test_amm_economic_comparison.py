import base64
import copy
import json

import pytest
import httpx
import psycopg
from psycopg.rows import dict_row
from pydantic import SecretStr

from peritus.data.execution import ExecutionDecoder
from peritus.data.solana import SOL,TOKEN,AMM,FEE_CONFIG,FEE_PROGRAM,GLOBAL_CONFIG,b58decode
from peritus.db import make_pool
from peritus.engine.amm import Fees,FeeTier,FeeSchedule,Reserves,QuoteError,buy_with_budget
from peritus.execution import accounts,amm_economics,simulation,simulate,token_flows,trade_bounds,transaction
from peritus.execution.instructions import Decoder
from test_account_evidence import FakeRPC,gather,envelope
from test_cpi_binding import cpi_fixture
from test_execution import fee_account
from test_instruction_analysis import LIMITS,evidence
from test_rpc_simulation_evidence import parsed,with_balances
from test_unsigned_simulation import result_for,ready


def set_bytes(value,offset,raw):
    data=bytearray(accounts.data(value));data[offset:offset+len(raw)]=raw
    value['data'][0]=base64.b64encode(data).decode();value['space']=len(data)


def field_offset(schema,name):
    offset=8;sizes={'u8':1,'u16':2,'u64':8,'i128':16,'pubkey':32,'bool':1}
    for field in schema['type']['fields']:
        if field['name']==name:return offset
        kind=field['type'];offset+=sizes[kind] if isinstance(kind,str) else sizes[kind['array'][0]]*kind['array'][1]
    raise AssertionError(name)


GOLD={
    # Exact integer examples at reserves (1_000_000, 2_000_000), 30/20/10 bps.
    'buy':{'amount':50000,'base':100,'pool_quote':202,'protocol':1,'creator':1,'user_quote':204},
    'sell':{'amount':50000,'base':50000,'pool_quote':94952,'protocol':191,'creator':96,'user_quote':94665},
    # Pre-shave net 20183, separately ceil-rounded fees 61/41/21, shaved net
    # 20182; SDK prices floor(1e6 * 20181 / 2020181) = 9989.
    'buy_exact_quote_in':{'amount':20305,'base':9989,'pool_quote':20243,'protocol':41,'creator':21,'user_quote':20305}}


async def economic_fixture(method='buy',*,movements=None,share=0,virtual=0,protocol_bucket=0,creator_bucket=0,
    creator_present=True,mayhem=False,tiers=((0,30,20,10),),mint_supply=1000000,creator_override=None,
    simulation_base_extra=0,request=None,quoted_output=None,wallet_base_units=None,wallet_quote_units=None,wallet_native_lamports=None,
    network_fee_lamports=47000,wallet_base_lamports=None,blockhash_seed=None,last_valid_height=None,
    pool_base_reserve=1000000,pool_quote_reserve=2000000):
    side='sell' if method=='sell' else 'buy';gold=GOLD[method]|(movements or {})
    order,build,packet,data,pump_keys,roles=await cpi_fixture(side,method,creator_present=creator_present,mayhem=mayhem,buyback_share=share,request=request)
    order=order.model_copy(update={'amount':gold['amount']});body=build.build.model_dump(mode='json')
    body['inAmount']=str(order.amount);body['cleanupInstruction']=None
    if blockhash_seed is not None:body['blockhashWithMetadata']['blockhash']=[blockhash_seed]*32
    if last_valid_height is not None:body['blockhashWithMetadata']['lastValidBlockHeight']=last_valid_height
    body['routePlan'][0]['swapInfo']['inAmount']=str(order.amount)
    swap=bytearray(base64.b64decode(body['swapInstruction']['data']));swap[8:16]=order.amount.to_bytes(8,'little')
    minimum=99
    if quoted_output is not None:
        minimum=max(order.minimum_output,quoted_output*(10000-order.slippage_bps)//10000)
        body['outAmount']=str(quoted_output);body['otherAmountThreshold']=str(minimum)
        body['routePlan'][0]['swapInfo']['outAmount']=str(quoted_output)
        swap[16:24]=quoted_output.to_bytes(8,'little')
    body['swapInstruction']['data']=base64.b64encode(swap).decode()
    data=data[:8]+(gold['base'] if method=='buy' else order.amount).to_bytes(8,'little')+(
        order.amount if method=='buy' else minimum).to_bytes(8,'little')+(b'' if side=='sell' else b'\x00')
    build=evidence(order,body);records=copy.deepcopy(dict(zip(packet['state']['keys'],packet['state']['values'],strict=True)))
    if wallet_base_units is not None:
        value=records[roles['user_base_token_account']];set_bytes(value,64,wallet_base_units.to_bytes(8,'little'))
        if value['owner']!=TOKEN:
            # A newly created Token-2022 ATA carries ImmutableOwner; use its
            # actual 170-byte allocation/rent instead of a legacy 165-byte ATA.
            raw=accounts.data(value)+bytes([2,7,0,0,0]);value['data'][0]=base64.b64encode(raw).decode()
            value['space']=170;value['lamports']=2074080
    if wallet_quote_units is not None:
        value=records[roles['user_quote_token_account']];set_bytes(value,64,wallet_quote_units.to_bytes(8,'little'))
        value['lamports']=int.from_bytes(accounts.data(value)[113:121],'little')+wallet_quote_units
    if wallet_base_lamports is not None:records[roles['user_base_token_account']]['lamports']=wallet_base_lamports
    if wallet_native_lamports is not None:records[order.wallet]['lamports']=wallet_native_lamports
    for name,amount in (('pool_base_token_account',pool_base_reserve),('pool_quote_token_account',pool_quote_reserve)):
        value=records[roles[name]];set_bytes(value,64,amount.to_bytes(8,'little'))
        if name=='pool_quote_token_account':value['lamports']=int.from_bytes(accounts.data(value)[113:121],'little')+amount
    set_bytes(records[order.mint],36,mint_supply.to_bytes(8,'little'))
    records[FEE_CONFIG]=envelope(accounts.data(fee_account(tiers)),FEE_PROGRAM)
    decoder=ExecutionDecoder();pool_schema=next(t for t in decoder.amm['types'] if t['name']=='Pool')
    global_schema=next(t for t in decoder.amm['types'] if t['name']=='GlobalConfig')
    for name,amount,size in (('virtual_quote_reserves',virtual,16),('protocol_fees',protocol_bucket,8),('creator_fees',creator_bucket,8)):
        set_bytes(records[order.pool],field_offset(pool_schema,name),amount.to_bytes(size,'little',signed=name=='virtual_quote_reserves'))
    if creator_override is not None:
        set_bytes(records[GLOBAL_CONFIG],field_offset(global_schema,'creator_fee_configurable'),b'\x01')
        set_bytes(records[order.pool],field_offset(pool_schema,'creator_fee_bps'),creator_override.to_bytes(8,'little'))
    packet=await gather(order,build,FakeRPC(records));candidate=transaction.prepare(order,build,packet,LIMITS)
    raw=with_balances(result_for(candidate,records,data,pump_keys),candidate,packet)
    # Default preserves the independent golden fixture. Optional coupled tests
    # provide a labeled same-message fee observation, never a provider estimate.
    raw['preBalances'][0]+=network_fee_lamports-raw['fee'];raw['fee']=network_fee_lamports
    if wallet_native_lamports is not None:
        # with_balances historically treats supplied lamports as the post-bank.
        # This coupled fixture supplies the actual reconciled pre-bank instead.
        raw['preBalances'][0]=wallet_native_lamports;raw['postBalances'][0]=wallet_native_lamports-raw['fee']
        if order.wallet in candidate.observation_addresses:
            raw['accounts'][candidate.observation_addresses.index(order.wallet)]['lamports']=wallet_native_lamports-raw['fee']
    keys=[meta['pubkey'] for meta in candidate.resolved_accounts]
    if order.sender_tip_lamports:
        from peritus.execution.sender_contract import RECIPIENT
        for address,delta in ((order.wallet,-order.sender_tip_lamports),(RECIPIENT,order.sender_tip_lamports)):
            raw['postBalances'][keys.index(address)]+=delta
            raw['accounts'][candidate.observation_addresses.index(address)]['lamports']+=delta
    if simulation_base_extra:
        index=keys.index(roles['pool_base_token_account'])
        row=next(row for row in raw['preTokenBalances'] if row['accountIndex']==index)
        row['uiTokenAmount']['amount']=str(int(row['uiTokenAmount']['amount'])+simulation_base_extra)
    buyback=gold.get('buyback',gold['protocol'] if share==10000 else 0)
    protocol=gold['protocol']-buyback
    if side=='buy':
        transfers=[('pool_base_token_account','user_base_token_account','pool',gold['base']),
            ('user_quote_token_account','pool_quote_token_account','user',gold['pool_quote']),
            ('user_quote_token_account','protocol_fee_recipient_token_account','user',protocol),
            ('user_quote_token_account','buyback_fee_recipient_token_account','user',buyback),
            ('user_quote_token_account','coin_creator_vault_ata','user',gold['creator'])]
    else:
        transfers=[('user_base_token_account','pool_base_token_account','user',gold['base']),
            ('pool_quote_token_account','user_quote_token_account','pool',gold['user_quote']),
            ('pool_quote_token_account','protocol_fee_recipient_token_account','pool',protocol),
            ('pool_quote_token_account','buyback_fee_recipient_token_account','pool',buyback),
            ('pool_quote_token_account','coin_creator_vault_ata','pool',gold['creator'])]
    pre={row['accountIndex']:row for row in raw['preTokenBalances']};changes={index:0 for index in pre}
    for source,target,authority,amount in transfers:
        source,target,authority=roles[source],roles[target],roles[authority];token=pre[keys.index(source)]
        raw['innerInstructions'][0]['instructions'].append(parsed(token['programId'],'transferChecked',{
            'source':source,'destination':target,'authority':authority,'mint':token['mint'],
            'tokenAmount':{'amount':str(amount),'decimals':token['uiTokenAmount']['decimals']}}))
        changes[keys.index(source)]-=amount;changes[keys.index(target)]+=amount
    for row in raw['postTokenBalances']:
        index=row['accountIndex'];amount=int(pre[index]['uiTokenAmount']['amount'])+changes[index]
        row['uiTokenAmount']['amount']=str(amount);value=raw['accounts'][candidate.observation_addresses.index(keys[index])]
        set_bytes(value,64,amount.to_bytes(8,'little'))
        if int.from_bytes(accounts.data(value)[109:113],'little')==1:
            value['lamports']+=changes[index];raw['postBalances'][index]+=changes[index]
    result=simulation.normalize_result(raw,candidate);trace=simulation.trace_diagnostics(order,build,packet,LIMITS,candidate,result)
    tokens=token_flows.reconcile(candidate,result,trace);bounds=trade_bounds.reconcile(order,build,candidate,result,trace,tokens)
    return order,build,candidate,result,trace,tokens,bounds,packet,raw,roles


def compare(fixture):
    order,build,candidate,result,trace,tokens,bounds,*_=fixture
    return amm_economics.reconcile(order,build,candidate,result,trace,tokens,bounds,simulation_slot=1000)


@pytest.mark.parametrize('budget,expected',[(20305,(9989,20182,61,41,21,2020243)),
    (1000000029,(499251129,997009000,1994019,498505,498505,1999003019))])
def test_exact_quote_model_preserves_primary_sdk_pre_shave_rounding_and_one_unit_curve_guard(budget,expected):
    big=budget>10**6;reserves=Reserves(10**9,10**9) if big else Reserves(10**6,2*10**6)
    rates=Fees(20,5,5) if big else Fees(30,20,10);schedule=FeeSchedule((FeeTier(0,rates),),10**6,True)
    quote=amm_economics.exact_quote_buy(reserves,schedule,budget)
    assert (quote.base_amount,quote.curve_quote,quote.lp_fee,quote.protocol_fee,quote.creator_fee,quote.after.quote)==expected
    assert quote.user_quote==budget
    if not big:
        assert schedule.resolve(reserves)[0].amounts(quote.curve_quote)[1]==41
        assert buy_with_budget(reserves,schedule,budget).base_amount!=quote.base_amount


@pytest.mark.parametrize('amount',[True,0,-1,2**64,1,2,5])
def test_exact_quote_rejects_noncanonical_and_insufficient_raw_input_without_inventing_output(amount):
    schedule=FeeSchedule((FeeTier(0,Fees(1,1,1)),),1000,True)
    with pytest.raises(QuoteError):amm_economics.exact_quote_buy(Reserves(1000,1000),schedule,amount)


@pytest.mark.asyncio
@pytest.mark.parametrize('method',['buy','sell','buy_exact_quote_in'])
@pytest.mark.parametrize('share',[0,2000,10000])
async def test_same_execution_curves_reserves_and_separately_rounded_fees_match_without_global_financial_authority(method,share):
    fixture=await economic_fixture(method,share=share);report=compare(fixture)
    assert fixture[5]['state']=='reconciled' and fixture[6]['state']=='bounded'
    assert report['state']=='matched_model',report
    assert report['curve_and_aggregate_fees_match']
    assert report['context']['pre_base_reserve']=='1000000' and report['context']['pre_quote_reserve']=='2000000'
    assert report['fee_split_verified']==(share in (0,10000))
    assert not any(report[name] for name in ('amm_fee_economics_verified','program_semantics_accepted','effects_verified',
        'fill_authorized','signing_authorized','submission_authorized'))


@pytest.mark.asyncio
async def test_simulation_bank_reserves_override_different_earlier_core_bank_instead_of_fabricating_atomic_prestate():
    fixture=await economic_fixture(movements={'pool_quote':201,'user_quote':203},simulation_base_extra=100)
    report=compare(fixture);packet=fixture[7];core=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True))
    assert int.from_bytes(accounts.data(core[fixture[-1]['pool_base_token_account']])[64:72],'little')==1000000
    assert report['state']=='matched_model' and report['context']['pre_base_reserve']=='1000100'
    assert report['comparison']['curve_quote']=='200' and not report['context']['pre_state_bank_identity_proven']


@pytest.mark.asyncio
async def test_signed_virtual_reserves_and_accrued_fee_buckets_are_not_ignored_or_treated_as_fresh_spendable_quote():
    report=compare(await economic_fixture(virtual=-1000,protocol_bucket=600,creator_bucket=400,
        movements={'pool_quote':201,'user_quote':203}))
    assert report['state']=='matched_model' and report['context']['effective_quote_reserve']=='1999000'
    assert report['context']['real_quote_reserve']=='1999000' and report['comparison']['curve_quote']=='200'


@pytest.mark.asyncio
@pytest.mark.parametrize('mayhem,expected_fees,expected_quote',[(False,(61,41,21),20326),(True,(31,11,11),20256)])
async def test_dynamic_fee_tiers_use_exact_pretrade_effective_reserves_and_mayhem_supply_basis(mayhem,expected_fees,expected_quote):
    lp,protocol,creator=expected_fees
    fixture=await economic_fixture(mayhem=mayhem,tiers=((0,30,20,10),(10**12,15,5,5)),
        movements={'base':10000,'pool_quote':20203+lp,'protocol':protocol,'creator':creator,'user_quote':expected_quote})
    report=compare(fixture)
    assert report['state']=='matched_model',report
    assert report['context']['fee_basis_supply']==str(10**15 if mayhem else 10**6)
    assert report['context']['tier_threshold']==str(10**12 if mayhem else 0)
    assert report['comparison']['user_quote']==str(expected_quote)


@pytest.mark.asyncio
@pytest.mark.parametrize('creator_present,override,expected_creator,expected_quote',[
    (False,None,0,20305),(True,100,203,20508)])
async def test_creator_absence_and_enabled_pool_override_use_current_same_bank_controls(creator_present,override,expected_creator,expected_quote):
    report=compare(await economic_fixture(creator_present=creator_present,creator_override=override,
        movements={'base':10000,'pool_quote':20264,'protocol':41,'creator':expected_creator,'user_quote':expected_quote}))
    assert report['state']=='matched_model',report
    assert report['comparison']['creator_fee']==str(expected_creator)
    assert report['context']['creator_override']==(str(override) if override else None)


@pytest.mark.asyncio
async def test_fee_schedule_is_observed_from_same_simulation_and_never_reused_from_earlier_probe():
    fixture=list(await economic_fixture(movements={'protocol':2,'user_quote':205}))
    order,build,candidate,result,trace,tokens,bounds,packet,raw,roles=fixture
    original=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True))[FEE_CONFIG]
    # Curve input is 201. Current 50 bps protocol fee ceils to 2; earlier
    # 20 bps ceils to 1. Actual transferred cost follows the current account.
    newer=envelope(accounts.data(fee_account(((0,30,50,10),))),FEE_PROGRAM)
    result['post_accounts'][candidate.observation_addresses.index(FEE_CONFIG)]=newer
    for report in (tokens,bounds):report['simulation_result_hash']=accounts.digest(result)
    report=compare(fixture)
    assert report['state']=='matched_model',report
    assert accounts.digest(original)!=report['context']['account_hashes'][FEE_CONFIG]
    assert report['context']['fees_bps']['protocol']==50 and report['comparison']['protocol_fee_including_buyback']=='2'


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['pool_creator','pool_vault','global_recipient','fee_tiers','fee_owner','mode','mint_owner','slot','disabled'])
async def test_invalid_current_fee_pool_and_mint_identity_never_uses_older_valid_core_defaults(fault):
    fixture=list(await economic_fixture());order,build,candidate,result,trace,tokens,bounds,packet,raw,roles=fixture
    observed=dict(zip(candidate.observation_addresses,result['post_accounts'],strict=True));decoder=ExecutionDecoder()
    pool_schema=next(t for t in decoder.amm['types'] if t['name']=='Pool');global_schema=next(t for t in decoder.amm['types'] if t['name']=='GlobalConfig')
    if fault=='pool_creator':set_bytes(observed[order.pool],field_offset(pool_schema,'coin_creator'),bytes(32))
    if fault=='pool_vault':set_bytes(observed[order.pool],field_offset(pool_schema,'pool_base_token_account'),bytes(32))
    if fault=='global_recipient':set_bytes(observed[GLOBAL_CONFIG],field_offset(global_schema,'protocol_fee_recipients'),bytes(8*32))
    if fault=='fee_tiers':
        value=envelope(accounts.data(fee_account(((0,9999,9999,0),))),FEE_PROGRAM)
        result['post_accounts'][candidate.observation_addresses.index(FEE_CONFIG)]=value
    if fault=='fee_owner':observed[FEE_CONFIG]['owner']=AMM
    if fault=='mode':set_bytes(observed[order.pool],field_offset(pool_schema,'is_cashback_coin'),b'\x01')
    if fault=='disabled':set_bytes(observed[GLOBAL_CONFIG],field_offset(global_schema,'disable_flags'),b'\x08')
    if fault=='mint_owner':observed[order.mint]['owner']=TOKEN
    for report in (tokens,bounds):report['simulation_result_hash']=accounts.digest(result)
    args=fixture[:7]
    report=amm_economics.reconcile(*args,simulation_slot=True if fault=='slot' else 1000)
    assert report['state']=='mismatch' and 'unsupported_or_invalid_same_bank_economics' in report['violations']
    assert not report['curve_and_aggregate_fees_match'] and not report['fill_authorized']


@pytest.mark.asyncio
async def test_available_physical_quote_cannot_pay_a_sell_using_already_accrued_fee_buckets():
    fixture=await economic_fixture('sell',protocol_bucket=1950000)
    assert fixture[5]['state']=='reconciled' and fixture[6]['state']=='bounded'
    report=compare(fixture)
    assert report['state']=='mismatch' and not report['curve_and_aggregate_fees_match']


@pytest.mark.asyncio
async def test_durable_rejection_retains_a_conserved_bounded_but_economically_wrong_simulation_without_refresh(settings):
    settings,order,source,records,calls,respond=await ready(settings);observations=[]
    def bad_economics(http):
        response=respond(http)
        if json.loads(http.content)['method']!='simulateTransaction':return response
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            row=conn.execute("SELECT prepared FROM execution_simulation_attempt WHERE state='running'").fetchone()
            packet=conn.execute('SELECT packet FROM execution_account_probe WHERE id=%s',(source,)).fetchone()['packet']
        candidate=transaction.Prepared.model_validate_json(json.dumps(row['prepared']));body=json.loads(response.content)
        value=with_balances(body['result']['value'],candidate,packet);keys=[meta['pubkey'] for meta in candidate.resolved_accounts]
        pump=value['innerInstructions'][0]['instructions'][0];decoded=Decoder().pump_instruction(b58decode(pump['data']))
        addresses=[keys[index] for index in pump['accounts']];names=[field['name'] for field in decoded['accounts']]
        names+=(['pool_v2'] if len(addresses)==len(names)+3 else [])+['buyback_fee_recipient','buyback_fee_recipient_token_account']
        roles=dict(zip(names,addresses,strict=True));pre={row['accountIndex']:row for row in value['preTokenBalances']}
        changes={index:0 for index in pre}
        moves=[('pool_base_token_account','user_base_token_account','pool',100),
            ('user_quote_token_account','pool_quote_token_account','user',10000),
            ('user_quote_token_account','protocol_fee_recipient_token_account','user',80),
            ('user_quote_token_account','buyback_fee_recipient_token_account','user',20),
            ('user_quote_token_account','coin_creator_vault_ata','user',20)]
        for source_role,target_role,authority_role,amount in moves:
            source_address,target,authority=roles[source_role],roles[target_role],roles[authority_role]
            token=pre[keys.index(source_address)]
            value['innerInstructions'][0]['instructions'].append(parsed(token['programId'],'transferChecked',{
                'source':source_address,'destination':target,'authority':authority,'mint':token['mint'],
                'tokenAmount':{'amount':str(amount),'decimals':token['uiTokenAmount']['decimals']}}))
            changes[keys.index(source_address)]-=amount;changes[keys.index(target)]+=amount
        for token in value['postTokenBalances']:
            index=token['accountIndex'];amount=int(token['uiTokenAmount']['amount'])+changes[index]
            token['uiTokenAmount']['amount']=str(amount);account=value['accounts'][candidate.observation_addresses.index(keys[index])]
            set_bytes(account,64,amount.to_bytes(8,'little'))
            if int.from_bytes(accounts.data(account)[109:113],'little')==1:
                account['lamports']+=changes[index];value['postBalances'][index]+=changes[index]
        wrapped=keys.index(roles['user_quote_token_account']);wallet=keys.index(order.wallet);refund=value['postBalances'][wrapped]
        value['postBalances'][wallet]+=refund;value['postBalances'][wrapped]=0
        value['accounts'][candidate.observation_addresses.index(order.wallet)]['lamports']+=refund
        value['accounts'][candidate.observation_addresses.index(roles['user_quote_token_account'])]=None
        value['postTokenBalances']=[row for row in value['postTokenBalances'] if row['accountIndex']!=wrapped]
        observations.append(True);body['result']['value']=value
        return httpx.Response(200,json=body)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(bad_economics)) as client:
        first=await simulate.run(pool,settings,source,50000,client=client)
        assert first['state']=='rejected' and first['error_code']=='amm_model_disagreement'
        diagnostic=first['diagnostic']
        assert diagnostic['native_balance_reconciliation']['state']=='reconciled'
        assert diagnostic['token_transfer_reconciliation']['state']=='reconciled'
        assert diagnostic['actual_trade_bounds']['state']=='bounded'
        assert diagnostic['amm_economic_comparison']['state']=='mismatch'
        assert not diagnostic['simulation_verified'] and not diagnostic['fill_authorized']
        count=len(calls)
        assert await simulate.run(pool,settings.model_copy(update={'helius_api_key':SecretStr('')}),source,50000,client=client)==first
        assert len(calls)==count
    assert observations==[True]


@pytest.mark.asyncio
@pytest.mark.parametrize('fault,movements,expected',[
    ('protocol',{'protocol':2,'user_quote':205},'amm_protocol_fee_disagreement'),
    ('creator',{'creator':2,'user_quote':205},'amm_creator_fee_disagreement'),
    ('pool',{'pool_quote':203,'user_quote':205},'amm_post_quote_reserve_disagreement'),
    ('sell_creator',{'creator':97,'user_quote':94664},'amm_creator_fee_disagreement')])
async def test_conserved_and_amount_bounded_transfers_still_fail_incorrect_actual_amm_cost_or_reserves(fault,movements,expected):
    fixture=await economic_fixture('sell' if fault.startswith('sell') else 'buy',movements=movements)
    assert fixture[5]['state']=='reconciled' and fixture[6]['state']=='bounded'
    report=compare(fixture)
    assert report['state']=='mismatch' and expected in report['violations'] and not report['curve_and_aggregate_fees_match']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['source','result','missing_fee','missing_pool','missing_mint','incomplete_tokens','incomplete_bounds'])
async def test_missing_or_mixed_same_bank_evidence_never_reuses_earlier_fee_state_or_publishes_a_zero_quote(fault):
    fixture=list(await economic_fixture());order,build,candidate,result,trace,tokens,bounds,*_=fixture
    if fault=='source':tokens['candidate_hash']='0'*64
    if fault=='result':result['logs_count']+=1
    if fault.startswith('missing_'):
        address={'missing_fee':FEE_CONFIG,'missing_pool':order.pool,'missing_mint':order.mint}[fault]
        result['post_accounts'][candidate.observation_addresses.index(address)]=None
        for report in (tokens,bounds):report['simulation_result_hash']=accounts.digest(result)
    if fault=='incomplete_tokens':tokens['state']='incomplete'
    if fault=='incomplete_bounds':bounds['state']='incomplete'
    report=compare(fixture)
    assert report['state']=='incomplete' and report['comparison'] is None and not report['curve_and_aggregate_fees_match']
