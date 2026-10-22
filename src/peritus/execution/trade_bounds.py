"""Actual Pump-bound transfer amounts versus the frozen order protections.

This is a boundary check, not AMM fee/curve validation or a shadow fill. Shared
Jupiter authority still requires its own wallet/intermediary effect proof.
"""
from peritus.execution import accounts


def reconcile(order,build,candidate,result,trace_analysis,tokens):
    pending=set();violations=set();totals=None
    if (tokens.get('candidate_hash')!=candidate.digest or tokens.get('simulation_result_hash')!=accounts.digest(result)
        or candidate.order_hash!=order.digest or candidate.build_hash!=build.digest):
        pending.add('trade_bound_source_mismatch')
    if not result['node_simulation_succeeded']:pending.add('node_simulation_failed')
    bindings=trace_analysis['bound_pump_calls']
    binding=bindings[0] if len(bindings)==1 and not trace_analysis['binding_failures'] else None
    if binding is None:pending.add('one_bound_pump_call_required')
    elif binding['order_hash']!=order.digest or binding['build_hash']!=build.digest:pending.add('pump_binding_source_mismatch')
    if tokens['state']!='reconciled':pending.add('token_effects_incomplete')
    if not tokens['transfers']:pending.add('no_observed_token_transfers')
    # Missing/ambiguous observations never become zero input/output facts.
    if not pending:
        roles=binding['roles'];args=binding['arguments'];method=binding['method']
        ub,uq=[roles[name] for name in ('user_base_token_account','user_quote_token_account')]
        base_debit=base_credit=quote_debit=quote_credit=0
        for flow in tokens['transfers']:
            if not flow['pump_recipient_bound']:
                if flow.get('router_recipient_bound'):continue
                pending.add('unbound_trade_transfer');continue
            amount=int(flow['amount']);source=flow['source'];target=flow['destination']
            if source==ub:base_debit+=amount
            if target==ub:base_credit+=amount
            if source==uq:quote_debit+=amount
            if target==uq:quote_credit+=amount
        floor=max(order.minimum_output,int(build.build.otherAmountThreshold))
        if method=='sell':
            expected_input=int(args['base_amount_in']);floor=max(floor,int(args['min_quote_amount_out']))
            actual_input=base_debit;actual_output=quote_credit
            if actual_input!=order.amount or actual_input!=expected_input:violations.add('actual_sell_input_mismatch')
            if base_credit or quote_debit:violations.add('unexpected_sell_reverse_transfer')
        else:
            input_cap=min(order.amount,int(args['max_quote_amount_in'] if method=='buy' else args['spendable_quote_in']))
            actual_input=quote_debit;actual_output=base_credit
            if not 0<actual_input<=input_cap:violations.add('actual_buy_input_bound')
            if method=='buy':
                floor=max(floor,int(args['base_amount_out']))
                if actual_output!=int(args['base_amount_out']):violations.add('actual_exact_base_output_mismatch')
            else:floor=max(floor,int(args['min_base_amount_out']))
            if quote_credit or base_debit:violations.add('unexpected_buy_reverse_transfer')
        if actual_output<floor:violations.add('actual_output_below_frozen_minimum')
        totals={'input_amount':str(actual_input),'output_amount':str(actual_output),'minimum_output':str(floor),
            'maximum_input':str(order.amount),'base_debit':str(base_debit),'base_credit':str(base_credit),
            'quote_debit':str(quote_debit),'quote_credit':str(quote_credit),'method':method,
            'authority_scope':'direct_wallet' if roles['user']==order.wallet else 'shared_jupiter'}
    state='mismatch' if violations else 'incomplete' if pending else 'bounded'
    return {'version':'pump_actual_trade_bounds_v1','candidate_hash':candidate.digest,
        'simulation_result_hash':accounts.digest(result),'state':state,'pending':sorted(pending),
        'violations':sorted(violations),'observed_amounts':totals,'pump_boundary_bounds_verified':state=='bounded',
        'amm_fee_economics_verified':False,'full_wallet_effects_verified':False,'effects_verified':False,
        'fill_authorized':False,'signing_authorized':False,'submission_authorized':False}
