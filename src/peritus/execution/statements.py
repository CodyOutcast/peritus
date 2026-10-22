"""Strict decoding and scoped binding of readonly fee queries/self-CPI events.

Events are program statements, never a source of fills or replacement balances.
Unreviewed field semantics remain explicit even when every byte is decoded.
"""
import json
from pathlib import Path

from peritus.data.execution import ExecutionDecoder
from peritus.data.solana import AMM,SOL,FEE_PROGRAM,FEE_CONFIG
from peritus.execution import accounts,token_flows
from peritus.execution.instructions import Reader,JUPITER,pda

EVENT_TAG=bytes.fromhex('e445a52e51cb9a1d')


class StatementError(ValueError):
    pass


def scalar(reader,kind):
    if isinstance(kind,dict):
        if kind!={'defined':{'name':'OptionBool'}}:raise StatementError('unreviewed_statement_type')
        kind='bool'
    if kind=='pubkey':return reader.key()
    if kind=='string':
        size=reader.uint(4)
        if size>64:raise StatementError('statement_string_bound')
        value=reader.take(size).decode('utf-8')
        if value not in ('buy','buy_exact_quote_in'):raise StatementError('unreviewed_statement_method')
        return value
    if kind=='bool':
        value=reader.uint(1)
        if value not in (0,1):raise StatementError('statement_boolean')
        return bool(value)
    if kind not in ('u64','u128','i64','i128'):raise StatementError('unreviewed_statement_type')
    return str(int.from_bytes(reader.take(16 if kind.endswith('128') else 8),'little',signed=kind.startswith('i')))


class Decoder:
    def __init__(self,config=None):
        config=Path(config) if config else Path(__file__).resolve().parents[3]/'config'
        self.schema=json.loads((config/'idl/execution_statements.json').read_text())
        self.pump=ExecutionDecoder(config).amm
        if (self.schema['version']!='execution_statements_v1' or self.schema['fee_program']!=FEE_PROGRAM
            or self.schema['router_program']!=JUPITER):raise StatementError('statement_program_identity')

    def decode(self,program,raw):
        reader=Reader(raw)
        if program==FEE_PROGRAM:
            disc=reader.take(8);definition=next((x for x in self.schema['fee_instructions'] if bytes(x['discriminator'])==disc),None)
            if definition is None:raise StatementError('unreviewed_fee_query')
            fields=definition['args'];name=definition['name']
        else:
            if program not in (AMM,JUPITER) or reader.take(8)!=EVENT_TAG:raise StatementError('unreviewed_self_event')
            disc=reader.take(8);schema=self.pump if program==AMM else {'events':self.schema['router_events'],'types':self.schema['router_types']}
            names=('BuyEvent','SellEvent') if program==AMM else ('SwapEvent',)
            definition=next((x for x in schema['events'] if x['name'] in names and bytes(x['discriminator'])==disc),None)
            if definition is None:raise StatementError('unreviewed_event_discriminator')
            name=definition['name'];fields=next(x for x in schema['types'] if x['name']==name)['type']['fields']
        values={field['name']:scalar(reader,field['type']) for field in fields};reader.finish()
        return {'kind':name,'values':values}


def reconcile(order,build,candidate,result,trace,tokens,bounds,economics,config=None):
    pending=set();violations=set();observations=[];decoder=Decoder(config)
    identity={'candidate_hash':candidate.digest,'simulation_result_hash':accounts.digest(result)}
    for evidence in (tokens,bounds,economics):
        if evidence.get('candidate_hash')!=candidate.digest or evidence.get('simulation_result_hash')!=identity['simulation_result_hash']:
            pending.add('statement_source_mismatch')
    bindings=trace['bound_pump_calls'];binding=bindings[0] if len(bindings)==1 and not trace['binding_failures'] else None
    if binding is None:pending.add('one_bound_pump_call_required')
    elif binding['order_hash']!=order.digest or binding['build_hash']!=build.digest:pending.add('statement_source_mismatch')
    count={'fee':0,'pump':0,'router':0};keys=candidate.resolved_accounts;stream=list(token_flows.instructions(candidate,result))
    for ordinal,ix in enumerate(stream):
        program=ix['program']
        is_event=program in (AMM,JUPITER) and ix['data'].startswith(EVENT_TAG)
        if ix['inner_index'] is None or not (program==FEE_PROGRAM or is_event):continue
        location={name:ix[name] for name in ('outer_index','inner_index','program','parent','depth','source_encoding')}
        category='fee' if program==FEE_PROGRAM else 'pump' if program==AMM else 'router';count[category]+=1
        try:decoded=decoder.decode(program,ix['data'])
        except ValueError:
            violations.add('unreviewed_statement_bytes');continue
        addresses=[keys[index]['pubkey'] for index in ix['accounts']]
        if ordinal+1<len(stream) and stream[ordinal+1]['outer_index']==ix['outer_index'] and stream[ordinal+1]['depth']>ix['depth']:
            violations.add('statement_unexpected_nested_call')
        if program==FEE_PROGRAM:
            if (ix['parent']!=AMM or ix['depth']!=3 or ix['outer_index']!=candidate.swap_index
                or addresses!=[FEE_CONFIG,AMM] or any(keys[index]['isWritable'] or keys[index]['isSigner'] for index in ix['accounts'])):
                violations.add('fee_query_context_or_accounts')
        elif (ix['parent']!=program or ix['depth']!=(3 if program==AMM else 2)
            or ix['outer_index']!=candidate.swap_index or addresses!=[pda(program,b'__event_authority')]
            or any(keys[index]['isWritable'] or keys[index]['isSigner'] for index in ix['accounts'])):
            violations.add('event_context_or_authority')
        values=decoded['values'];checked=[];unreviewed=[]
        if binding is not None and 'statement_source_mismatch' not in pending:
            roles=binding['roles'];args=binding['arguments'];actual=bounds['observed_amounts'];context=economics['context']
            def check(field,expected):
                checked.append(field)
                if values[field]!=expected:violations.add('statement_field_disagreement')
            if program==FEE_PROGRAM:
                check('is_pump_pool',True)
                if decoded['kind']=='get_fees':
                    check('is_new_quote_mint',False);unreviewed.append('trade_size_lamports_semantics')
                else:check('quote_mint',SOL)
                if context is None:pending.add('fee_marketcap_observation_missing')
                else:
                    cap=int(context['effective_quote_reserve'])*int(context['fee_basis_supply'])//int(context['pre_base_reserve'])
                    check('market_cap_lamports',str(cap))
            elif program==AMM:
                if decoded['kind']!=('SellEvent' if order.side=='sell' else 'BuyEvent'):violations.add('event_side_disagreement')
                for field in ('pool','user','user_base_token_account','user_quote_token_account','protocol_fee_recipient','protocol_fee_recipient_token_account'):
                    check(field,roles[field])
                if order.side=='buy':
                    check('ix_name',binding['method']);check('track_volume',args['track_volume'])
                    if binding['method']=='buy':check('max_quote_amount_in',args['max_quote_amount_in'])
                    else:check('min_base_amount_out',args['min_base_amount_out'])
                else:check('min_quote_amount_out',args['min_quote_amount_out'])
                if actual is None or tokens['state']!='reconciled':pending.add('event_effect_observations_incomplete')
                else:
                    check('base_amount_in' if order.side=='sell' else 'base_amount_out',actual['input_amount' if order.side=='sell' else 'output_amount'])
                    protocol=roles['protocol_fee_recipient_token_account'];buyback=roles['buyback_fee_recipient_token_account'];creator=roles['coin_creator_vault_ata']
                    if len({protocol,buyback,creator})!=3:pending.add('event_aliased_fee_accounts')
                    else:
                        check('coin_creator_fee',str(sum(int(flow['amount']) for flow in tokens['transfers'] if flow['destination']==creator)))
                        check('buyback_fee',str(sum(int(flow['amount']) for flow in tokens['transfers'] if flow['destination']==buyback)))
                if context is not None:
                    check('virtual_quote_reserves',context['signed_virtual_quote_reserve'])
                    check('lp_fee_basis_points',str(context['fees_bps']['lp']))
                    check('coin_creator_fee_basis_points',str(context['fees_bps']['creator']))
                if economics['comparison'] is not None:check('lp_fee',economics['comparison']['lp_fee'])
                unreviewed=sorted(set(values)-set(checked))
            else:
                params=order.parameters();check('input_mint',params['inputMint']);check('output_mint',params['outputMint'])
                if not 0<int(values['input_amount'])<=order.amount or int(values['output_amount'])<max(order.minimum_output,int(build.build.otherAmountThreshold)):
                    violations.add('router_event_amount_bounds')
                unreviewed=['amm_semantics','amount_reporting_semantics']
        else:unreviewed=list(values)
        observations.append(location|decoded|{'checked_fields':checked,'unreviewed_fields':unreviewed,
            'original_wire_observed':ix['source_encoding'] in ('compiled_wire','partially_decoded_wire'),
            'runtime_signer_attested':False,'financial_evidence_authorized':False})
    if not all(count.values()):pending.add('statement_kind_missing')
    if count['pump']>1 or count['router']>1:violations.add('duplicate_trade_event')
    state='mismatch' if violations else 'incomplete' if pending else 'partially_bound'
    return {'version':'scoped_cpi_statements_v1',**identity,'state':state,'pending':sorted(pending),
        'violations':sorted(violations),'observations':observations,'counts':count,
        'full_statement_semantics_verified':False,'complete_cpi_policy_verified':False,'effects_verified':False,
        'fill_authorized':False,'signing_authorized':False,'submission_authorized':False}
