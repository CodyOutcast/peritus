"""Complete observed writable-account coverage and safe token postconditions.

All inspected bytes and balance vectors come from one simulation response. A
prior core bank is deliberately not compared as though it were its pre-state.
This verifies account postconditions, not complete program/effect acceptance.
"""
from solders.pubkey import Pubkey

from peritus.data.solana import TOKEN,TOKEN_2022,SOL,token_mint
from peritus.data.token_extensions import review_account
from peritus.execution import accounts,observation
from peritus.execution.instructions import SYSTEM


def token_fact(value):
    """Decode complete initialized account controls and native reserve semantics.

    Raw option tags matter even when their payload bytes happen to be zero.
    Empty optional payloads may contain historic stale bytes; they have no
    authority when the option is absent and are retained in the original bytes.
    """
    value=accounts.normalized(value)
    if value is None or value['executable'] or value['owner'] not in (TOKEN,TOKEN_2022):
        raise ValueError('effect_token_program_or_executable')
    raw=accounts.data(value)
    if len(raw)<165:raise ValueError('effect_token_account_layout')
    reviewed=review_account(value,'vault')
    if not reviewed['supported']:raise ValueError('effect_unsupported_token_controls')
    mint=str(Pubkey.from_bytes(raw[:32]));owner=str(Pubkey.from_bytes(raw[32:64]));amount=int.from_bytes(raw[64:72],'little')
    native=int.from_bytes(raw[109:113],'little');reserve=int.from_bytes(raw[113:121],'little')
    if native not in (0,1):raise ValueError('effect_native_option')
    is_native=mint==SOL
    if bool(native)!=is_native or (is_native and (value['owner']!=TOKEN or len(raw)!=165)):
        raise ValueError('effect_native_mint_or_program')
    if is_native and (reserve==0 or reserve+amount>value['lamports']):raise ValueError('effect_native_reserve_or_backing')
    close=int.from_bytes(raw[129:133],'little')
    return {'mint':mint,'owner':owner,'program':value['owner'],'amount':str(amount),
        'space':value['space'],'lamports':str(value['lamports']),'state':'initialized_unfrozen',
        'delegate':None,'delegated_amount':'0','close_authority':str(Pubkey.from_bytes(raw[133:165])) if close else None,
        'native_reserve_lamports':str(reserve) if is_native else None,
        'unsynced_native_lamports':str(value['lamports']-reserve-amount) if is_native else None,
        'extensions':reviewed['extensions'],'account_hash':accounts.digest(value)}


def reconcile(candidate,result,native):
    identity={'candidate_hash':candidate.digest,'simulation_result_hash':accounts.digest(result)}
    pending=set();violations=set();facts=[];coverage=[]
    if not result['node_simulation_succeeded']:pending.add('node_simulation_failed')
    metadata=result['balance_metadata']
    if metadata['state']!='complete':pending.add('same_execution_metadata_incomplete')
    if native.get('candidate_hash')!=candidate.digest or native.get('simulation_result_hash')!=identity['simulation_result_hash']:
        pending.add('native_account_postcondition_source_mismatch')
    if native.get('state')!='reconciled':pending.add('native_account_equations_incomplete')
    rent=result.get('rent_observation',{})
    if rent.get('state')!='observed':pending.add('same_simulation_rent_missing')
    keys=candidate.resolved_accounts;indices={meta['pubkey']:n for n,meta in enumerate(keys)}
    observed=dict(zip(candidate.observation_addresses,result['post_accounts'],strict=True)) if result['node_simulation_succeeded'] else {}
    pre={r['account_index']:r for r in metadata['pre_tokens'] or []};post={r['account_index']:r for r in metadata['post_tokens'] or []}
    lifecycle=native.get('token_lifecycle_observations',[]) if native.get('state')=='reconciled' else []
    closed={r['address']:r for r in lifecycle if r['kind']=='close_native'}
    initialized={r['address'] for r in lifecycle if r['kind'] in ('initialize_native','initialize_token')}
    for index,meta in enumerate(keys):
        address=meta['pubkey']
        if not meta['isWritable']:continue
        if address not in observed:pending.add('writable_post_account_bytes_missing');coverage.append({'address':address,'state':'unobserved'});continue
        value=observed[address];coverage.append({'address':address,'state':'present' if value is not None else 'absent'})
        # A final zero native balance is an observed absence only. A token
        # account needs its exact recorded native-close proof, not a null row.
        if value is None:
            if index in pre and address not in closed:violations.add('token_account_disappeared_without_bound_close')
            if metadata['post_lamports'] is not None and int(metadata['post_lamports'][index])!=0:
                violations.add('absent_account_has_native_balance')
            if address==keys[0]['pubkey']:violations.add('payer_disappeared')
        elif value['executable']:violations.add('writable_executable_account')
    # The payer cannot acquire data/owner state under a benign-looking SOL
    # balance delta. Signing authority remains a separate independent check.
    payer=observed.get(keys[0]['pubkey'])
    if payer is not None and (payer['owner']!=SYSTEM or payer['executable'] or accounts.data(payer)):
        violations.add('payer_system_postcondition')
    for address,value in observed.items():
        index=indices[address]
        if value is None:continue
        if metadata['post_lamports'] is not None and int(metadata['post_lamports'][index])!=value['lamports']:
            violations.add('post_native_vector_disagreement')
        if value['owner'] not in (TOKEN,TOKEN_2022) or value['executable']:continue
        raw=accounts.data(value)
        # Mint base/extended layout is distinct from initialized token accounts.
        is_mint=len(raw)==82 or (value['owner']==TOKEN_2022 and len(raw)>=166 and raw[165]==1)
        if is_mint:
            if index in post:violations.add('post_token_metadata_points_to_mint')
            try:
                reviewed=review_account(value,'mint',address)
                if not reviewed['supported']:raise ValueError()
                mint=token_mint(value)
                if keys[index]['isWritable']:violations.add('writable_trading_mint')
                facts.append({'address':address,'kind':'mint','account_hash':accounts.digest(value),
                    'program':value['owner'],'decimals':mint['decimals'],'supply':mint['supply'],
                    'mint_authority':None,'freeze_authority':None,'extensions':reviewed['extensions']})
            except (ValueError,KeyError,TypeError,IndexError):violations.add('unsupported_post_mint_controls')
            continue
        try:fact=token_fact(value)
        except (ValueError,KeyError,TypeError,IndexError):violations.add('unsafe_post_token_account');continue
        facts.append({'address':address,'kind':'token_account',**fact})
        row=post.get(index)
        if row is None:pending.add('observed_token_post_metadata_missing')
        elif any(row[name]!=fact[name] for name in ('mint','owner','program','amount')):
            violations.add('post_token_vector_disagreement')
        previous=pre.get(index)
        if previous and any(previous[name]!=fact[name] for name in ('mint','owner','program')):
            violations.add('existing_token_identity_changed')
        mint_value=observed.get(fact['mint'])
        if mint_value is None:pending.add('same_bank_token_mint_bytes_missing')
        else:
            try:
                mint=token_mint(mint_value)
                if (mint['token_program']!=fact['program'] or (row and mint['decimals']!=row['decimals'])):
                    violations.add('post_token_mint_program_or_decimals')
            except (ValueError,KeyError,TypeError,IndexError):violations.add('post_token_mint_layout')
        if rent.get('state')=='observed':
            try:
                minimum=observation.minimum_balance(rent['account'],value['space'])
                # A stored native reserve can predate today's rent parameters.
                # Do not invent a re-funding effect on an existing account. New
                # allocations, unlike existing accounts, need this exact floor.
                if address in initialized and value['lamports']<minimum:violations.add('post_token_below_rent')
            except (ValueError,KeyError,TypeError,IndexError):violations.add('invalid_post_rent_floor')
    for index,row in post.items():
        address=keys[index]['pubkey'];value=observed.get(address)
        if address not in observed:pending.add('post_metadata_account_bytes_missing')
        elif value is None or value['executable'] or value['owner'] not in (TOKEN,TOKEN_2022):
            violations.add('post_token_metadata_without_live_account')
    state='mismatch' if violations else 'incomplete' if pending else 'verified_postconditions'
    return {'version':'same_execution_account_postconditions_v1',**identity,'state':state,'pending':sorted(pending),
        'violations':sorted(violations),'writable_coverage':coverage,'account_facts':facts,
        'postconditions_verified':state=='verified_postconditions','pre_state_bank_identity_proven':False,
        'complete_account_effects_verified':False,'effects_verified':False,'fill_authorized':False,
        'signing_authorized':False,'submission_authorized':False}
