"""Compare actual v1 Pump effects with pinned integer SDK quote semantics.

Pre reserves come from the simulation's own token vectors. Readonly fee/mint
accounts and the v1-preserved pool fields come from that same simulation bank.
Matching a model is not deployed-code acceptance, complete fee-split policy or
a financial fill. No prior core balance is substituted for execution pre-state.
"""
from dataclasses import asdict,replace

from solders.pubkey import Pubkey

from peritus.data.execution import ExecutionDecoder,schedule_from_program
from peritus.data.solana import AMM,SOL,TOKEN,GLOBAL_CONFIG,FEE_CONFIG,token_mint
from peritus.engine.amm import Quote,QuoteError,Reserves,integer,buy_exact_base,sell_exact_base
from peritus.execution import accounts
from peritus.execution.instructions import associated,pda


def exact_quote_buy(reserves,schedule,budget):
    """Pinned buyQuoteInput/exactQuoteInFees, retaining pre-shave fee rounding."""
    integer(budget,minimum=1)
    if not schedule.buy_enabled:raise QuoteError('buy_disabled')
    rates,threshold=schedule.resolve(reserves)
    initial=budget*10000//(10000+rates.lp+rates.protocol+rates.creator)
    lp,protocol,creator=rates.amounts(initial)
    net=initial-max(0,initial+lp+protocol+creator-budget)
    if net<=1:raise QuoteError('exact_quote_budget_too_small')
    base=integer(reserves.base*(net-1)//(reserves.effective_quote+net-1),minimum=1)
    total=integer(net+lp+protocol+creator,minimum=1)
    after=replace(reserves,base=reserves.base-base,quote=reserves.quote+net+lp)
    return Quote('buy',base,total,net,lp,protocol,creator,threshold,after)


def reconcile(order,build,candidate,result,trace,tokens,bounds,*,simulation_slot,config=None):
    pending=set();violations=set();comparison=None;context=None;split=None
    identity={'candidate_hash':candidate.digest,'simulation_result_hash':accounts.digest(result)}
    for evidence in (tokens,bounds):
        if evidence.get('candidate_hash')!=candidate.digest or evidence.get('simulation_result_hash')!=identity['simulation_result_hash']:
            pending.add('amm_economic_source_mismatch')
    if tokens['state']!='reconciled' or bounds['state']!='bounded':pending.add('actual_token_bounds_incomplete')
    bindings=trace['bound_pump_calls'];binding=bindings[0] if len(bindings)==1 and not trace['binding_failures'] else None
    if binding is None:pending.add('one_bound_pump_call_required')
    elif (binding['order_hash']!=order.digest or binding['build_hash']!=build.digest
        or candidate.order_hash!=order.digest or candidate.build_hash!=build.digest):pending.add('amm_economic_source_mismatch')
    metadata=result['balance_metadata']
    if metadata['state']!='complete' or not result['node_simulation_succeeded']:pending.add('same_execution_economics_missing')
    if not pending:
        roles=binding['roles'];observed=dict(zip(candidate.observation_addresses,result['post_accounts'],strict=True))
        needed={order.pool,order.mint,SOL,GLOBAL_CONFIG,FEE_CONFIG}
        if any(observed.get(address) is None for address in needed):pending.add('same_bank_fee_pool_mint_bytes_missing')
        key_indices={meta['pubkey']:index for index,meta in enumerate(candidate.resolved_accounts)}
        pre={row['account_index']:row for row in metadata['pre_tokens']}
        for name in ('pool_base_token_account','pool_quote_token_account'):
            if key_indices[roles[name]] not in pre:pending.add('same_execution_pool_prebalance_missing')
    if not pending:
        try:
            accounts.integer(simulation_slot,1)
            readonly={GLOBAL_CONFIG,FEE_CONFIG,order.mint,SOL}
            if any(candidate.resolved_accounts[key_indices[address]]['isWritable'] for address in readonly):
                raise ValueError('economic_readonly_accounts_writable')
            decoder=ExecutionDecoder(config)
            pool=accounts.pool_layout(observed[order.pool],decoder,order)
            global_config=decoder.account(observed[GLOBAL_CONFIG],decoder.amm,'GlobalConfig',6)
            program=decoder.program_state({'context':{'slot':simulation_slot},'value':[observed[GLOBAL_CONFIG],observed[FEE_CONFIG]]})
            if program['state']!='supported':raise ValueError('same_bank_fee_state_unsupported')
            if pool['is_cashback_coin'] or pool['is_holder_reward']:raise ValueError('unreviewed_economic_pool_mode')
            if any(pool[name]!=roles[name] for name in ('pool_base_token_account','pool_quote_token_account')):
                raise ValueError('same_bank_pool_vault_mismatch')
            creator=pda(AMM,b'creator_vault',bytes(Pubkey.from_string(pool['coin_creator'])))
            if roles['coin_creator_vault_authority']!=creator or roles['coin_creator_vault_ata']!=associated(creator,SOL,TOKEN):
                raise ValueError('same_bank_creator_mismatch')
            if ('pool_v2' in roles)!=(pool['coin_creator']!=str(Pubkey.default())):raise ValueError('same_bank_pool_v2_profile')
            recipients=([global_config['reserved_fee_recipient'],*global_config['reserved_fee_recipients']]
                if pool['is_mayhem_mode'] else global_config['protocol_fee_recipients'])
            if roles['protocol_fee_recipient'] not in recipients or roles['buyback_fee_recipient'] not in global_config['buyback_fee_recipients']:
                raise ValueError('same_bank_fee_recipient_mismatch')
            mint=token_mint(observed[order.mint]);native=token_mint(observed[SOL])
            if (mint['token_program']!=roles['base_token_program'] or native['token_program']!=TOKEN or native['decimals']!=9):
                raise ValueError('same_bank_economic_mint_identity')
            base=pre[key_indices[roles['pool_base_token_account']]];quote=pre[key_indices[roles['pool_quote_token_account']]]
            if ((base['mint'],base['owner'],base['program'])!=(order.mint,order.pool,roles['base_token_program'])
                or (quote['mint'],quote['owner'],quote['program'])!=(SOL,order.pool,TOKEN)):
                raise ValueError('economic_pre_reserve_identity')
            reserves=Reserves(int(base['amount']),int(quote['amount']),pool['virtual_quote_reserves'],pool['protocol_fees'],pool['creator_fees'])
            supply=10**15 if pool['is_mayhem_mode'] else int(mint['supply'])
            override=pool['creator_fee_bps'] if program['creator_fee_configurable'] and pool['creator_fee_bps'] else None
            schedule=schedule_from_program(program,supply,pool['coin_creator']!=str(Pubkey.default()),override)
            args=binding['arguments'];method=binding['method']
            if method=='buy':prediction=buy_exact_base(reserves,schedule,int(args['base_amount_out']),maximum_quote=order.amount)
            elif method=='sell':prediction=sell_exact_base(reserves,schedule,int(args['base_amount_in']))
            elif method=='buy_exact_quote_in':prediction=exact_quote_buy(reserves,schedule,int(args['spendable_quote_in']))
            else:raise ValueError('unreviewed_economic_instruction')
            rates,threshold=schedule.resolve(reserves)
            protocol_targets={roles['protocol_fee_recipient_token_account'],roles['buyback_fee_recipient_token_account']}
            if roles['coin_creator_vault_ata'] in protocol_targets:pending.add('aliased_creator_protocol_fee_accounts')
            transfers=tokens['transfers'];fees={}
            fees['protocol_plus_buyback']=sum(int(flow['amount']) for flow in transfers if flow['destination'] in protocol_targets)
            fees['creator']=sum(int(flow['amount']) for flow in transfers if flow['destination']==roles['coin_creator_vault_ata'])
            actual=bounds['observed_amounts'];post={row['account_index']:row for row in metadata['post_tokens']}
            if any(key_indices[roles[name]] not in post for name in ('pool_base_token_account','pool_quote_token_account')):
                pending.add('same_execution_pool_postbalance_missing')
            else:
                comparison={'base_amount':str(prediction.base_amount),'user_quote':str(prediction.user_quote),
                    'curve_quote':str(prediction.curve_quote),'lp_fee':str(prediction.lp_fee),
                    'protocol_fee_including_buyback':str(prediction.protocol_fee),'creator_fee':str(prediction.creator_fee),
                    'expected_post_base':str(prediction.after.base),'expected_post_quote':str(prediction.after.quote),
                    'observed_protocol_plus_buyback':str(fees['protocol_plus_buyback']),'observed_creator':str(fees['creator']),
                    'actual_input':actual['input_amount'],'actual_output':actual['output_amount']}
                if int(actual['input_amount' if method=='sell' else 'output_amount'])!=prediction.base_amount:violations.add('amm_base_amount_disagreement')
                if int(actual['output_amount' if method=='sell' else 'input_amount'])!=prediction.user_quote:violations.add('amm_user_quote_disagreement')
                if not pending and fees['protocol_plus_buyback']!=prediction.protocol_fee:violations.add('amm_protocol_fee_disagreement')
                if not pending and fees['creator']!=prediction.creator_fee:violations.add('amm_creator_fee_disagreement')
                if int(post[key_indices[roles['pool_base_token_account']]]['amount'])!=prediction.after.base:violations.add('amm_post_base_reserve_disagreement')
                if int(post[key_indices[roles['pool_quote_token_account']]]['amount'])!=prediction.after.quote:violations.add('amm_post_quote_reserve_disagreement')
                share=global_config['buyback_basis_points']
                split={'share_bps':str(share),'endpoint_unambiguous':share in (0,10000),'amount_verified':False}
                if roles['protocol_fee_recipient_token_account']==roles['buyback_fee_recipient_token_account']:
                    split['endpoint_unambiguous']=False
                elif share in (0,10000):
                    observed_buyback=sum(int(flow['amount']) for flow in transfers if flow['destination']==roles['buyback_fee_recipient_token_account'])
                    expected_buyback=prediction.protocol_fee if share==10000 else 0
                    split['observed_buyback']=str(observed_buyback);split['expected_buyback']=str(expected_buyback)
                    split['amount_verified']=observed_buyback==expected_buyback
                    if not split['amount_verified']:violations.add('amm_buyback_endpoint_split_disagreement')
            context={'slot':simulation_slot,'pre_base_reserve':base['amount'],'pre_quote_reserve':quote['amount'],
                'signed_virtual_quote_reserve':str(pool['virtual_quote_reserves']),'effective_quote_reserve':str(reserves.effective_quote),
                'real_quote_reserve':str(reserves.real_quote),'fee_basis_supply':str(supply),'fees_bps':asdict(rates),
                'tier_threshold':str(threshold),'creator_override':str(override) if override is not None else None,
                'account_hashes':{address:accounts.digest(observed[address]) for address in sorted(needed)},
                'pool_field_invariant':'supported_v1_preserves_virtual_quote_and_fee_buckets',
                'pre_state_bank_identity_proven':False,'program_semantics_accepted':False}
        except (ValueError,TypeError,KeyError,IndexError,OverflowError):
            # Stable codes only; do not echo arbitrary provider/account text.
            violations.add('unsupported_or_invalid_same_bank_economics')
    state='mismatch' if violations else 'incomplete' if pending else 'matched_model'
    return {'version':'pump_v1_aggregate_economics_v1',**identity,'state':state,'pending':sorted(pending),
        'violations':sorted(violations),'context':context,'comparison':comparison,'buyback_split':split,
        'curve_and_aggregate_fees_match':state=='matched_model','fee_split_verified':bool(split and split['amount_verified'] and state=='matched_model'),
        'remaining_reviews':['deployed_program_semantics','v1_pool_field_invariant']+(
            [] if split and split['amount_verified'] else ['buyback_split_rule']),
        'amm_fee_economics_verified':False,'program_semantics_accepted':False,'effects_verified':False,
        'fill_authorized':False,'signing_authorized':False,'submission_authorized':False}
