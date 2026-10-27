import base64
import copy
import pytest
import json
import httpx
import psycopg
from psycopg.rows import dict_row
from pydantic import SecretStr
from solders.pubkey import Pubkey

from peritus.data.execution import ExecutionDecoder
from peritus.data.solana import AMM,SOL,FEE_PROGRAM,FEE_CONFIG
from peritus.db import make_pool
from peritus.execution import accounts,amm_economics,statements,token_flows,trade_bounds,transaction,simulate
from peritus.execution.instructions import JUPITER,pda
from test_amm_economic_comparison import economic_fixture
from test_unsigned_simulation import ready,b58encode


def encode_fields(fields,values):
    raw=b''
    for field in fields:
        kind=field['type'];value=values[field['name']]
        if kind=='pubkey':raw+=bytes(Pubkey.from_string(value))
        elif kind=='bool' or isinstance(kind,dict):raw+=bytes([value])
        elif kind=='string':raw+=len(value.encode()).to_bytes(4,'little')+value.encode()
        else:raw+=int(value).to_bytes(16 if kind.endswith('128') else 8,'little',signed=kind.startswith('i'))
    return raw


def event_bytes(program,name,values):
    decoder=statements.Decoder();schema=decoder.pump if program==AMM else {
        'events':decoder.schema['router_events'],'types':decoder.schema['router_types']}
    definition=next(item for item in schema['events'] if item['name']==name)
    fields=next(item for item in schema['types'] if item['name']==name)['type']['fields']
    defaults={field['name']:str(Pubkey.default()) if field['type']=='pubkey' else False if field['type']=='bool'
        else 'buy' if field['type']=='string' else 0 for field in fields}
    return statements.EVENT_TAG+bytes(definition['discriminator'])+encode_fields(fields,defaults|values)


def inner(candidate,program,addresses,raw,depth):
    keys=[meta['pubkey'] for meta in candidate.resolved_accounts]
    return {'programIdIndex':keys.index(program),'accounts':[keys.index(address) for address in addresses],
        'data_base64':base64.b64encode(raw).decode(),'stackHeight':depth,'source_encoding':'partially_decoded_wire',
        'original_wire_verified':True,'parsed_type':None}


def recalculate(fixture):
    order,build,candidate,result,trace,*_=fixture
    tokens=token_flows.reconcile(candidate,result,trace);bounds=trade_bounds.reconcile(order,build,candidate,result,trace,tokens)
    economics=amm_economics.reconcile(order,build,candidate,result,trace,tokens,bounds,simulation_slot=1000)
    return statements.reconcile(order,build,candidate,result,trace,tokens,bounds,economics),economics


async def statement_fixture(method='buy',query='get_fees',*,event_amounts=None,fee_market_cap=2000000,**economic):
    fixture=list(await economic_fixture(method,**economic));order,build,candidate,result,trace,*_=fixture;roles=fixture[-1]
    definition=next(item for item in statements.Decoder().schema['fee_instructions'] if item['name']==query)
    values={'is_pump_pool':True,'market_cap_lamports':fee_market_cap,'trade_size_lamports':order.amount,
        'is_new_quote_mint':False,'quote_mint':SOL}
    fee=inner(candidate,FEE_PROGRAM,[FEE_CONFIG,AMM],bytes(definition['discriminator'])+encode_fields(definition['args'],values),3)
    gold={'buy':(100,1,1,30,10),'sell':(50000,286,96,30,10),'buy_exact_quote_in':(9989,61,21,30,10)}[method]
    base,lp,creator,lp_bps,creator_bps=event_amounts or gold
    values={name:roles[name] for name in ('pool','user','user_base_token_account','user_quote_token_account',
        'protocol_fee_recipient','protocol_fee_recipient_token_account')}
    values|={'base_amount_in':base,'base_amount_out':base,'lp_fee':lp,'coin_creator_fee':creator,
        'lp_fee_basis_points':lp_bps,'coin_creator_fee_basis_points':creator_bps,
        'buyback_fee':sum(int(flow['amount']) for flow in fixture[5]['transfers'] if flow['destination']==roles['buyback_fee_recipient_token_account']),
        'ix_name':method,'track_volume':False,'max_quote_amount_in':order.amount,'min_base_amount_out':99,
        'min_quote_amount_out':int(build.build.otherAmountThreshold)}
    event=inner(candidate,AMM,[roles['event_authority']],event_bytes(AMM,'SellEvent' if method=='sell' else 'BuyEvent',values),3)
    params=order.parameters();router=inner(candidate,JUPITER,[pda(JUPITER,b'__event_authority')],
        event_bytes(JUPITER,'SwapEvent',{'amm':AMM,'input_mint':params['inputMint'],'output_mint':params['outputMint'],
            'input_amount':order.amount,'output_amount':base if method!='sell' else int(build.build.outAmount) if event_amounts else 94665}),2)
    group=result['inner_instructions'][0]['instructions'];group.insert(1,fee);group.extend([event,router])
    return fixture


@pytest.mark.asyncio
@pytest.mark.parametrize('method',['buy','sell','buy_exact_quote_in'])
@pytest.mark.parametrize('query',['get_fees','get_fees_with_quote_mint'])
async def test_fee_and_self_event_bytes_are_fully_decoded_and_known_fields_bound_without_becoming_financial_evidence(method,query):
    fixture=await statement_fixture(method,query);report,economics=recalculate(fixture)
    assert economics['state']=='matched_model' and report['state']=='partially_bound',report
    assert report['counts']=={'fee':1,'pump':1,'router':1}
    assert report['observations'][0]['values']['market_cap_lamports']=='2000000'
    assert all(row['original_wire_observed'] and not row['runtime_signer_attested'] for row in report['observations'])
    assert 'protocol_fee' in report['observations'][1]['unreviewed_fields']
    assert not any(report[name] for name in ('full_statement_semantics_verified','complete_cpi_policy_verified','effects_verified',
        'fill_authorized','signing_authorized','submission_authorized'))


def test_fee_query_wire_matches_pinned_discriminator_and_exact_integer_field_order():
    raw=bytes([231,37,126,85,207,91,63,52])+b'\x01'+(2000000).to_bytes(16,'little')+(50000).to_bytes(8,'little')+b'\x00'
    decoded=statements.Decoder().decode(FEE_PROGRAM,raw)
    assert decoded=={'kind':'get_fees','values':{'is_pump_pool':True,'market_cap_lamports':'2000000',
        'trade_size_lamports':'50000','is_new_quote_mint':False}}
    for bad in (raw[:-1],raw+b'\x00',raw[:8]+b'\x02'+raw[9:]):
        with pytest.raises(ValueError):statements.Decoder().decode(FEE_PROGRAM,bad)


@pytest.mark.parametrize('value',['unknown instruction text','x'*65,'buy_v2'])
def test_program_event_strings_are_bounded_reviewed_methods_not_free_text_in_reports(value):
    raw=event_bytes(AMM,'BuyEvent',{'ix_name':value})
    with pytest.raises(ValueError):statements.Decoder().decode(AMM,raw)


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['fee_accounts','fee_writable','fee_parent','fee_marketcap','fee_new_mint','fee_extra_bytes',
    'event_authority','event_extra_account','event_parent','event_extra_bytes','event_bool','event_amount','event_creator',
    'router_mint','router_input','duplicate_event','nested_event'])
async def test_statement_context_identity_and_full_bytes_cannot_be_bypassed_by_self_event_labels(fault):
    fixture=await statement_fixture();candidate=fixture[2];result=fixture[3];roles=fixture[-1]
    group=result['inner_instructions'][0]['instructions'];fee=group[1];event=group[-2];router=group[-1]
    keys=[meta['pubkey'] for meta in candidate.resolved_accounts]
    if fault=='fee_accounts':fee['accounts'].reverse()
    if fault=='fee_writable':candidate.resolved_accounts[keys.index(FEE_CONFIG)]['isWritable']=True
    if fault=='fee_parent':fee['stackHeight']=2
    if fault in ('fee_marketcap','fee_new_mint','fee_extra_bytes'):
        raw=bytearray(base64.b64decode(fee['data_base64']))
        if fault=='fee_marketcap':raw[9:25]=(2000001).to_bytes(16,'little')
        if fault=='fee_new_mint':raw[-1]=1
        if fault=='fee_extra_bytes':raw+=b'\x00'
        fee['data_base64']=base64.b64encode(raw).decode()
    if fault=='event_authority':event['accounts']=[0]
    if fault=='event_extra_account':event['accounts'].append(0)
    if fault=='event_parent':event['stackHeight']=2
    if fault=='event_extra_bytes':event['data_base64']=base64.b64encode(base64.b64decode(event['data_base64'])+b'\x00').decode()
    if fault in ('event_amount','event_creator','event_bool'):
        raw=bytearray(base64.b64decode(event['data_base64']))
        # Event header 16, timestamp 8, base_amount_out 8. Strict bool occurs
        # after the seven identity pubkeys and creator rates/amounts.
        if fault=='event_amount':raw[24:32]=(101).to_bytes(8,'little')
        if fault=='event_creator':raw[360:368]=(2).to_bytes(8,'little')
        if fault=='event_bool':
            fields=next(x for x in ExecutionDecoder().amm['types'] if x['name']=='BuyEvent')['type']['fields'];offset=16
            for field in fields:
                if field['type']=='bool':raw[offset]=2;break
                offset+=32 if field['type']=='pubkey' else 16 if field['type']=='i128' else 8
        event['data_base64']=base64.b64encode(raw).decode()
    if fault in ('router_mint','router_input'):
        raw=bytearray(base64.b64decode(router['data_base64']))
        if fault=='router_mint':raw[48:80]=bytes(32)
        else:raw[80:88]=(0).to_bytes(8,'little')
        router['data_base64']=base64.b64encode(raw).decode()
    if fault=='duplicate_event':group.insert(-1,copy.deepcopy(event))
    if fault=='nested_event':group.insert(-1,inner(candidate,FEE_PROGRAM,[FEE_CONFIG,AMM],base64.b64decode(fee['data_base64']),4))
    report,_=recalculate(fixture)
    assert report['state']=='mismatch' and report['violations'],report


@pytest.mark.asyncio
async def test_unavailable_balances_never_get_replaced_by_program_event_claims_and_missing_events_stay_unknown():
    fixture=await statement_fixture();fixture[3]['balance_metadata']['state']='partial'
    report,_=recalculate(fixture)
    assert report['state']=='incomplete' and 'event_effect_observations_incomplete' in report['pending']
    fixture=await statement_fixture();fixture[3]['inner_instructions'][0]['instructions']=fixture[3]['inner_instructions'][0]['instructions'][:-2]
    report,_=recalculate(fixture)
    assert report['state']=='incomplete' and 'statement_kind_missing' in report['pending']


@pytest.mark.asyncio
async def test_durable_invalid_fee_query_is_retained_and_never_retried_for_different_statement_evidence(settings):
    settings,order,source,records,calls,respond=await ready(settings);attempted=[]
    def invalid(http):
        response=respond(http)
        if json.loads(http.content)['method']!='simulateTransaction':return response
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            row=conn.execute("SELECT prepared FROM execution_simulation_attempt WHERE state='running'").fetchone()
        candidate=transaction.Prepared.model_validate_json(json.dumps(row['prepared']));keys=[meta['pubkey'] for meta in candidate.resolved_accounts]
        body=json.loads(response.content);raw=bytes([231,37,126,85,207,91,63,52])+b'\x01'+(1).to_bytes(16,'little')+order.amount.to_bytes(8,'little')+b'\x00'
        body['result']['value']['innerInstructions'][0]['instructions'].append({'programIdIndex':keys.index(FEE_PROGRAM),
            'accounts':[keys.index(AMM),keys.index(FEE_CONFIG)],'data':b58encode(raw),'stackHeight':3})
        attempted.append(True);return httpx.Response(200,json=body)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(invalid)) as client:
        first=await simulate.run(pool,settings,source,50000,client=client)
        assert first['state']=='rejected' and first['error_code']=='cpi_statement_disagreement'
        report=first['diagnostic']['cpi_statements']
        assert report['state']=='mismatch' and 'fee_query_context_or_accounts' in report['violations']
        assert not first['diagnostic']['fill_authorized']
        assert all(not row['financial_evidence_authorized'] for row in report['observations'])
        count=len(calls)
        assert await simulate.run(pool,settings.model_copy(update={'helius_api_key':SecretStr('')}),source,50000,client=client)==first
        assert len(calls)==count
    assert attempted==[True]
