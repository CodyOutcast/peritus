"""Original-message native balance equations, including WSOL and rent/refunds.

This verifies explained native deltas only. It neither approves arbitrary CPI
behavior nor substitutes for token lifecycle, exact AMM fees or output bounds.
"""
from solders.pubkey import Pubkey

from peritus.data.solana import AMM,SOL,TOKEN,TOKEN_2022
from peritus.execution import accounts,observation,token_flows
from peritus.execution.cpi import user_volume
from peritus.execution.instructions import SYSTEM,ASSOCIATED,Reader
from peritus.execution import sender_contract


def system_instruction(raw):
    reader=Reader(raw);tag=reader.uint(4);result={'tag':tag}
    if tag==3:
        result['base']=reader.key();size=reader.uint(8)
        if size>32:raise ValueError('system_seed_size')
        result['seed']=reader.take(size).decode('utf-8')
    if tag in (0,2,3):result['lamports']=reader.uint(8)
    if tag in (0,3,8):result['space']=reader.uint(8)
    if tag in (0,1,3):result['owner']=reader.key()
    if tag not in (0,1,2,3,8):raise ValueError('unreviewed_native_system_operation')
    reader.finish();return result


def reconcile(candidate,result,trace_analysis,order,limits):
    keys=candidate.resolved_accounts
    metadata=result['balance_metadata'];rent=result.get('rent_observation',{})
    pending=set();violations=set();flows=[];equations=[];rent_checks=[]
    lifecycle=[];proof_identity={'candidate_hash':candidate.digest,'simulation_result_hash':accounts.digest(result)}
    before=metadata['pre_lamports'];after=metadata['post_lamports'];fee=metadata['fee_lamports']
    if not result['node_simulation_succeeded']:pending.add('node_simulation_failed')
    if before is None or after is None or fee is None:pending.add('same_execution_native_balances_missing')
    if rent.get('state')!='observed':pending.add('same_simulation_rent_missing')
    bindings=trace_analysis['bound_pump_calls'];binding=bindings[0] if len(bindings)==1 and not trace_analysis['binding_failures'] else None
    if binding is None:pending.add('one_bound_pump_call_required')
    # An absent same-execution vector is not zero and cannot seed a replay.
    if before is None or after is None or fee is None:
        return report(pending,violations,flows,equations,rent_checks,None,None,lifecycle)|proof_identity|{
            'rent_funding_lamports':None,'wrapped_input_funding_lamports':None,'user_volume_observation':None}
    running=[int(value) for value in before];running[0]-=int(fee)
    if running[0]<0:violations.add('native_fee_overdraft')
    if keys[0]['pubkey']!=order.wallet:violations.add('native_fee_payer_mismatch')
    rows={row['account_index']:row for row in metadata['pre_tokens'] or []}
    for row in metadata['post_tokens'] or []:rows.setdefault(row['account_index'],row)
    if metadata['state']!='complete':pending.add('same_execution_token_metadata_incomplete')
    roles=binding['roles'] if binding else {};wsol=roles.get('user_quote_token_account')
    # Shared-authority WSOL never becomes the wallet's expendable rent/refund.
    wallet_wsol=binding['wallet_tokens']['quote'] if binding else None
    token_targets={roles[name] for name in ('user_base_token_account','user_quote_token_account',
        'protocol_fee_recipient_token_account','coin_creator_vault_ata','buyback_fee_recipient_token_account') if name in roles}
    if binding:token_targets.update(binding['wallet_tokens'].values())
    observed=dict(zip(candidate.observation_addresses,result['post_accounts'],strict=True)) if result['node_simulation_succeeded'] else {}
    volume_address=roles.get('user_volume_accumulator');volume=None
    if volume_address is not None and observed.get(volume_address) is not None:
        try:volume=user_volume(observed[volume_address],roles['user'])
        except ValueError:violations.add('invalid_user_volume_state')
        if volume is not None and rent.get('state')=='observed':
            if observed[volume_address]['lamports']<observation.minimum_balance(rent['account'],volume['space']):
                violations.add('user_volume_below_rent')
    total_funding=0;rent_funding=0;input_funding=0;sender_tips=0;closed=set();allocated={}
    initialized=set()

    def move(source,target,amount,kind,location):
        if not 0<=amount<=2**64-1:
            violations.add('invalid_native_transfer_amount');return
        if not keys[source]['isWritable'] or not keys[target]['isWritable']:violations.add('readonly_native_transfer_account')
        if running[source]<amount:violations.add('intermediate_native_overdraft')
        if source!=target:
            running[source]-=amount;running[target]+=amount
            if running[target]>2**64-1:violations.add('intermediate_native_overflow')
        flows.append(location|{'kind':kind,'source':keys[source]['pubkey'],
            'destination':keys[target]['pubkey'],'lamports':str(amount)})

    for instruction in token_flows.instructions(candidate,result):
        program=instruction['program'];raw=instruction['data'];metas=instruction['accounts']
        location={name:instruction[name] for name in ('outer_index','inner_index','program','parent','depth','source_encoding')}
        if program==SYSTEM:
            try:decoded=system_instruction(raw)
            except ValueError:
                pending.add('unreviewed_system_operation');continue
            tag=decoded['tag'];funding=tag in (0,2,3)
            expected_arity=(2 if tag in (0,2) else 2 if decoded.get('base')==order.wallet else 3) if funding else 1
            if len(metas)!=expected_arity:violations.add('native_system_account_arity');continue
            target=metas[1] if funding else metas[0];address=keys[target]['pubkey']
            allowed_token=address in token_targets
            volume_cpi=(address==volume_address and volume is not None and roles.get('user')==order.wallet
                and instruction['parent']==AMM and instruction['depth']==3 and instruction['outer_index']==candidate.swap_index)
            if funding:
                source=metas[0];amount=decoded['lamports']
                if address==sender_contract.RECIPIENT:
                    if (not order.sender_tip_lamports or tag!=2 or amount!=order.sender_tip_lamports
                        or instruction['depth']!=1 or instruction['inner_index'] is not None
                        or instruction['outer_index']!=len(candidate.instruction_fingerprints)-1
                        or keys[source]['pubkey']!=order.wallet or not keys[source]['isSigner']
                        or keys[target]['isSigner'] or sender_tips):
                        violations.add('sender_tip_original_instruction_required')
                    sender_tips+=amount
                    value=observed.get(address)
                    if value is None or value['owner']!=SYSTEM or value['executable'] or accounts.data(value):
                        violations.add('sender_tip_system_postcondition')
                    move(source,target,amount,'sender_tip',location)
                    continue
                total_funding+=amount
                if tag in (0,3) and running[target]!=0:violations.add('native_create_target_prefunded')
                if keys[source]['pubkey']!=order.wallet:violations.add('unapproved_native_funder')
                # Plain setup funding may wrap the wallet's SOL. Account rent
                # creation is admitted only for bound token accounts under ATA,
                # or an already checked outer wallet seeded-WSOL instruction.
                wrapper=(address==wallet_wsol and instruction['depth']==1)
                ata=(allowed_token and instruction['parent']==ASSOCIATED)
                if not (wrapper or ata or volume_cpi):violations.add('unbound_native_recipient_or_ancestry')
                if tag==3:
                    if decoded['owner'] in (TOKEN,TOKEN_2022):
                        expected=str(Pubkey.create_with_seed(Pubkey.from_string(decoded['base']),decoded['seed'],Pubkey.from_string(decoded['owner'])))
                        if expected!=address or decoded['base']!=order.wallet:violations.add('native_seed_address_mismatch')
                    else:violations.add('unapproved_native_allocation_owner')
                if rent.get('state')=='observed' and (ata or volume_cpi):
                    # Prefunded ATA creation transfers only its exact deficit.
                    value=observed.get(address);space=decoded.get('space',value['space'] if value else None)
                    if space is None:pending.add('rent_allocation_size_missing')
                    else:
                        try:minimum=observation.minimum_balance(rent['account'],space)
                        except ValueError:violations.add('invalid_rent_allocation');minimum=None
                        if minimum is not None:
                            required=minimum if volume_cpi and tag==0 and running[target]==0 else max(1,minimum)
                            expected=max(0,required-running[target])
                            rent_checks.append({'address':address,'space':space,'minimum_lamports':str(minimum),
                                'funding_lamports':str(amount),'expected_deficit_lamports':str(expected),
                                'kind':'user_volume' if volume_cpi else 'associated_token'})
                            if amount!=expected:violations.add('native_rent_funding_mismatch')
                            rent_funding+=amount
                elif wrapper and rent.get('state')=='observed':
                    minimum=observation.minimum_balance(rent['account'],decoded.get('space',165))
                    setup=min(amount,max(0,minimum-running[target])) if tag in (0,3) else 0
                    rent_funding+=setup;input_funding+=amount-setup
                move(source,target,amount,'system_funding',location)
            else:
                if not ((allowed_token and instruction['parent']==ASSOCIATED) or volume_cpi):violations.add('unbound_native_allocation')
                if not keys[target]['isWritable']:violations.add('readonly_native_allocation')
            if tag in (0,3,8):allocated[address]=decoded['space']
            if tag in (0,1,3):
                value=observed.get(address)
                owners=(AMM,) if volume_cpi else (TOKEN,TOKEN_2022)
                if decoded['owner'] not in owners:violations.add('unapproved_native_allocation_owner')
                if value is not None and value['owner']!=decoded['owner']:violations.add('native_allocation_owner_mismatch')
            continue
        if program not in (TOKEN,TOKEN_2022):continue
        tag=raw[0] if raw else None
        if tag in (3,12):
            checked=tag==12
            if len(raw)!=(10 if checked else 9) or len(metas)!=(4 if checked else 3):
                violations.add('native_token_transfer_shape');continue
            source,target=(metas[0],metas[2] if checked else metas[1]);identity=rows.get(source)
            if identity is None:pending.add('native_transfer_token_identity_missing');continue
            if identity['mint']==SOL:
                destination=rows.get(target)
                if program!=TOKEN or identity['program']!=TOKEN or destination is None or destination['mint']!=SOL or destination['program']!=TOKEN:
                    violations.add('native_wrapped_sol_identity');continue
                move(source,target,int.from_bytes(raw[1:9],'little'),'wrapped_sol_transfer',location)
        elif tag==9:
            if len(raw)!=1 or len(metas)!=3:violations.add('native_close_shape');continue
            source,target,authority=metas;address=keys[source]['pubkey'];identity=rows.get(source)
            if (program!=TOKEN or address!=wallet_wsol or keys[target]['pubkey']!=order.wallet
                or keys[authority]['pubkey']!=order.wallet or identity is None or identity['mint']!=SOL
                or identity['owner']!=order.wallet):violations.add('unapproved_native_close_refund');continue
            if address in closed:violations.add('duplicate_native_close')
            lifecycle.append(location|{'kind':'close_native','address':address,'mint':SOL,'owner':identity['owner'],
                'program':TOKEN,'refund_lamports':str(running[source])})
            move(source,target,running[source],'wrapped_sol_close_refund',location);closed.add(address)
            if result['node_simulation_succeeded'] and observed.get(address) is not None:violations.add('closed_account_still_present')
        elif tag in (1,16,18):
            # Initialization moves no lamports; verify its eventual rent floor.
            expected_arity={1:4,16:3,18:2}[tag]
            if len(raw)!=(1 if tag==1 else 33) or len(metas)!=expected_arity:
                violations.add('native_token_initialization_shape');continue
            if metas and keys[metas[0]]['pubkey'] in token_targets:
                address=keys[metas[0]]['pubkey'];value=observed.get(address)
                owner=keys[metas[2]]['pubkey'] if tag==1 else str(Pubkey.from_bytes(raw[1:33]))
                mint=keys[metas[1]]['pubkey']
                if metas[0] in initialized or any(row['account_index']==metas[0] for row in metadata['pre_tokens'] or []):
                    violations.add('native_duplicate_token_initialization')
                initialized.add(metas[0])
                # A transient initialized-and-closed WSOL account has neither a
                # pre nor a post token row. Its identity comes from this exact
                # initialization, not an invented zero balance observation.
                identity={'mint':mint,'owner':owner,'program':program}
                prior=rows.get(metas[0])
                if prior and any(prior[name]!=identity[name] for name in identity):violations.add('native_initialization_identity_mismatch')
                rows[metas[0]]=identity
                space=allocated.get(address,value['space'] if value else 165 if address==wallet_wsol else None)
                if space is None:pending.add('rent_allocation_size_missing')
                elif rent.get('state')=='observed':
                    try:minimum=observation.minimum_balance(rent['account'],space)
                    except ValueError:violations.add('invalid_rent_allocation');continue
                    rent_checks.append({'address':address,'space':space,'minimum_lamports':str(minimum),
                        'initialization_lamports':str(running[metas[0]])})
                    if running[metas[0]]<minimum:violations.add('native_initialization_below_rent')
                    if program==TOKEN and mint==SOL:
                        lifecycle.append(location|{'kind':'initialize_native','address':address,'mint':mint,
                            'owner':owner,'program':program,'token_amount':str(max(0,running[metas[0]]-minimum)),
                            'rent_reserve_lamports':str(minimum)})
                    elif mint!=SOL:
                        lifecycle.append(location|{'kind':'initialize_token','address':address,'mint':mint,
                            'owner':owner,'program':program,'token_amount':'0'})
            else:pending.add('unreviewed_native_token_initialization')
        elif tag==17:
            if (len(raw)!=1 or len(metas) not in (1,2) or (len(metas)==2 and keys[metas[1]]['pubkey']!=observation.RENT)):
                violations.add('native_sync_shape');continue
            source=metas[0];token=rows.get(source)
            if program!=TOKEN or token is None or token['mint']!=SOL or token['program']!=TOKEN:
                pending.add('native_sync_identity_missing');continue
            if rent.get('state')=='observed':
                minimum=observation.minimum_balance(rent['account'],165)
                if running[source]<minimum:violations.add('native_sync_below_rent')
                lifecycle.append(location|{'kind':'sync_native','address':keys[source]['pubkey'],'mint':SOL,
                    'owner':token['owner'],'program':TOKEN,'token_amount':str(max(0,running[source]-minimum)),
                    'rent_reserve_lamports':str(minimum)})
        elif tag not in (21,22):pending.add('unreviewed_token_native_effects')
    funding_cap=(order.amount if order.side=='buy' else 0)+limits.maximum_setup_lamports
    if sender_tips!=order.sender_tip_lamports:violations.add('sender_tip_amount_disagreement')
    if total_funding>funding_cap:violations.add('native_setup_funding_bound')
    if rent_funding>limits.maximum_setup_lamports:violations.add('native_rent_funding_bound')
    if input_funding>(order.amount if order.side=='buy' else 0):violations.add('native_wrapped_input_funding_bound')
    for index,meta in enumerate(keys):
        residual=int(after[index])-running[index]
        equations.append({'address':meta['pubkey'],'pre_lamports':before[index],'post_lamports':after[index],
            'explained_post_lamports':str(running[index]),'unexplained_delta':str(residual)})
        if residual:violations.add('unexplained_native_balance_change')
    for address,space in allocated.items():
        value=observed.get(address)
        if value is not None and value['space']!=space:violations.add('native_allocation_size_mismatch')
    total_loss=sum(int(value) for value in before)-sum(int(value) for value in after)
    if total_loss!=int(fee):violations.add('native_total_does_not_equal_message_fee')
    return report(pending,violations,flows,equations,rent_checks,str(total_funding),str(total_loss),lifecycle)|proof_identity|{
        'rent_funding_lamports':str(rent_funding),'wrapped_input_funding_lamports':str(input_funding),'user_volume_observation':volume}


def report(pending,violations,flows,equations,rent_checks,total_funding,total_loss,lifecycle):
    state='mismatch' if violations else 'incomplete' if pending else 'reconciled'
    return {'version':'native_balance_reconciliation_v1','state':state,'pending':sorted(pending),'violations':sorted(violations),
        'flows':flows,'account_equations':equations,'rent_checks':rent_checks,'setup_funding_lamports':total_funding,
        'token_lifecycle_observations':lifecycle,
        'total_native_loss_lamports':total_loss,'native_equations_verified':state=='reconciled',
        'full_cpi_policy_verified':False,'token_lifecycle_verified':False,'fee_economics_verified':False,
        'effects_verified':False,'fill_authorized':False,'signing_authorized':False,'submission_authorized':False}
