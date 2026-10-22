"""Compare wallet token deltas with Pump amounts without intermediary subsidy.

This is a narrow observed token boundary, not deployed router acceptance, native
rent/fee acceptance, persistent shadow accounting or an authorized financial fill.
"""
from peritus.execution import accounts


def reconcile(order,build,candidate,result,trace,tokens,bounds):
    pending=set();violations=set();amounts=None;intermediaries=[]
    identity={'candidate_hash':candidate.digest,'simulation_result_hash':accounts.digest(result)}
    for evidence in (tokens,bounds):
        if evidence.get('candidate_hash')!=candidate.digest or evidence.get('simulation_result_hash')!=identity['simulation_result_hash']:
            pending.add('wallet_boundary_source_mismatch')
    if candidate.order_hash!=order.digest or candidate.build_hash!=build.digest:pending.add('wallet_boundary_source_mismatch')
    bindings=trace['bound_pump_calls'];binding=bindings[0] if len(bindings)==1 and not trace['binding_failures'] else None
    if binding is None:pending.add('one_bound_pump_call_required')
    elif binding['order_hash']!=order.digest or binding['build_hash']!=build.digest or binding['wallet']!=order.wallet:
        pending.add('wallet_boundary_source_mismatch')
    if tokens['state']!='reconciled' or bounds['state']!='bounded':pending.add('actual_token_bounds_incomplete')
    if not result['node_simulation_succeeded'] or result['balance_metadata']['state']!='complete':
        pending.add('same_execution_wallet_metadata_missing')
    if not pending:
        roles=binding['roles'];wallet=binding['wallet_tokens'];shared=roles['user']!=order.wallet
        input_asset,output_asset=('base','quote') if order.side=='sell' else ('quote','base')
        input_account=wallet[input_asset];output_account=wallet[output_asset]
        wallet_input=wallet_output=funded=refunded=distributed=0
        for flow in tokens['transfers']:
            amount=int(flow['amount']);source=flow['source'];target=flow['destination']
            if source==input_account:wallet_input+=amount
            if target==input_account:wallet_input-=amount
            if target==output_account:wallet_output+=amount
            if source==output_account:wallet_output-=amount
            kind=flow.get('router_transfer_kind')
            if kind=='shared_input_funding':funded+=amount
            elif kind=='shared_input_refund':refunded+=amount
            elif kind=='shared_output_distribution':distributed+=amount
        observed=bounds['observed_amounts']
        if wallet_input!=int(observed['input_amount']):violations.add('wallet_pump_input_disagreement')
        if wallet_output!=int(observed['output_amount']):violations.add('wallet_pump_output_disagreement')
        if not 0<wallet_input<=order.amount:violations.add('wallet_input_bound')
        if wallet_output<int(observed['minimum_output']):violations.add('wallet_output_bound')
        if shared:
            if not 0<funded<=order.amount or refunded>funded:violations.add('shared_gross_input_funding_bound')
            indices={meta['pubkey']:i for i,meta in enumerate(candidate.resolved_accounts)}
            metadata=result['balance_metadata']
            pre={row['account_index']:row for row in metadata['pre_tokens']}
            post={row['account_index']:row for row in metadata['post_tokens']}
            for asset in ('base','quote'):
                address=roles[f'user_{asset}_token_account'];index=indices[address]
                before=pre.get(index);after=post.get(index)
                if before is None or after is None:
                    pending.add('shared_intermediary_pre_post_missing');continue
                intermediaries.append({'address':address,'asset':asset,'pre_amount':before['amount'],
                    'post_amount':after['amount'],'delta':str(int(after['amount'])-int(before['amount']))})
                if before['amount']!=after['amount']:violations.add('shared_intermediary_balance_changed')
        amounts={'scope':'shared_jupiter' if shared else 'direct_wallet','input_account':input_account,
            'output_account':output_account,'input_amount':str(wallet_input),'output_amount':str(wallet_output),
            'gross_shared_input_funding':str(funded) if shared else None,
            'shared_input_refund':str(refunded) if shared else None,
            'shared_output_distribution':str(distributed) if shared else None}
    state='mismatch' if violations else 'incomplete' if pending else 'matched'
    return {'version':'wallet_token_boundary_v1',**identity,'state':state,'pending':sorted(pending),
        'violations':sorted(violations),'observed_amounts':amounts,'intermediaries':intermediaries,
        'wallet_trade_amounts_match':state=='matched','runtime_signer_attested':False,
        'deployed_router_semantics_accepted':False,'full_wallet_effects_verified':False,
        'effects_verified':False,'financial_evidence_authorized':False,'fill_authorized':False,
        'signing_authorized':False,'submission_authorized':False}
