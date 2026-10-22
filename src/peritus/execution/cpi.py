"""Independent Pump CPI role and argument binding; not a trace/effect verdict."""
from solders.pubkey import Pubkey

from peritus.data.execution import ExecutionDecoder
from peritus.data.solana import AMM,SOL,TOKEN,GLOBAL_CONFIG,FEE_CONFIG,FEE_PROGRAM
from peritus.execution import accounts
from peritus.execution.instructions import Decoder,JUPITER,SYSTEM,ASSOCIATED,associated,pda


class CPIError(ValueError):
    pass


def user_volume(value,user):
    """Pinned UserVolumeAccumulator prefix; allocation size comes from bytes.

    The published schema defines 90 serialized bytes, not necessarily the
    deployed allocation length. Only an explicit zero allocation tail is allowed.
    """
    value=accounts.normalized(value)
    if value is None or value['owner']!=AMM or value['executable'] or value['lamports']==0:raise CPIError('user_volume_owner')
    raw=accounts.data(value)
    if (len(raw)<90 or raw[:8]!=bytes([86,255,112,14,102,53,154,250])
        or str(Pubkey.from_bytes(raw[8:40]))!=user or raw[40] not in (0,1) or raw[73] not in (0,1)
        or any(raw[90:])):raise CPIError('user_volume_layout')
    return {'version':'user_volume_prefix_v1','user':user,'space':len(raw),'account_hash':accounts.digest(value),
        'needs_claim':bool(raw[40]),'has_total_claimed_tokens':bool(raw[73]),
        'total_unclaimed_tokens':str(int.from_bytes(raw[41:49],'little')),
        'total_claimed_tokens':str(int.from_bytes(raw[49:57],'little')),
        'current_sol_volume':str(int.from_bytes(raw[57:65],'little')),
        'last_update_timestamp':str(int.from_bytes(raw[65:73],'little',signed=True)),
        'cashback_earned':str(int.from_bytes(raw[74:82],'little')),
        'total_cashback_claimed':str(int.from_bytes(raw[82:90],'little')),'behavior_verified':False}


def transfer_accounts(binding):
    roles=binding['roles'];base=roles['base_mint'];quote=roles['quote_mint'];base_program=roles['base_token_program']
    expected={roles['user_base_token_account']:(base,roles['user'],base_program),
        roles['user_quote_token_account']:(quote,roles['user'],TOKEN),
        roles['pool_base_token_account']:(base,roles['pool'],base_program),
        roles['pool_quote_token_account']:(quote,roles['pool'],TOKEN),
        roles['protocol_fee_recipient_token_account']:(quote,roles['protocol_fee_recipient'],TOKEN),
        roles['coin_creator_vault_ata']:(quote,roles['coin_creator_vault_authority'],TOKEN),
        roles['buyback_fee_recipient_token_account']:(quote,roles['buyback_fee_recipient'],TOKEN)}
    if 'wallet_tokens' in binding:
        expected[binding['wallet_tokens']['base']]=(base,binding['wallet'],base_program)
        expected[binding['wallet_tokens']['quote']]=(quote,binding['wallet'],TOKEN)
    return expected


def bind_associated(binding,addresses,raw):
    """Exact six-account canonical ATA creation under the bound wallet payer."""
    if raw not in (b'',b'\x00',b'\x01') or len(addresses)!=6:raise CPIError('associated_instruction_shape')
    source,target,owner,mint,system,program=addresses;expected=transfer_accounts(binding)
    if (source!=binding.get('wallet') or target not in expected or expected[target]!=(mint,owner,program)
        or system!=SYSTEM or target!=associated(owner,mint,program)
        or target in (binding['roles']['pool_base_token_account'],binding['roles']['pool_quote_token_account'])):
        raise CPIError('associated_role_binding')
    return {'target':target,'owner':owner,'mint':mint,'token_program':program,'payer':source,'idempotent':raw==b'\x01'}


def router_edges(binding):
    """Narrow shared-route wallet edges; amounts/preservation need more proof.

    These are an explicit local recipient policy, not an assertion about every
    deployed router path. Runtime PDA signer privileges are not attested here.
    """
    roles=binding['roles'];wallet=binding['wallet'];user=roles['user']
    if user==wallet:return {}
    input_asset,output_asset=('base','quote') if binding['method']=='sell' else ('quote','base')
    def pair(asset):
        return binding['wallet_tokens'][asset],roles[f'user_{asset}_token_account'],roles[f'{asset}_token_program']
    source,intermediate,program=pair(input_asset);destination,output,output_program=pair(output_asset)
    return {(program,source,intermediate,wallet):'shared_input_funding',
        (program,intermediate,source,user):'shared_input_refund',
        (output_program,output,destination,user):'shared_output_distribution'}


def bind_pump(order,build,packet,limits,program,keys,instruction_data,*,config=None,now=None):
    """Bind one decoded simulated Pump instruction to independent bank state.

    Caller must resolve keys from the actual message and establish CPI ancestry.
    This helper does not approve sibling/nested instructions or program binaries.
    """
    core=accounts.verify(order,build,packet,limits,config,now=now)
    if program!=AMM:raise CPIError('foreign_pump_program')
    decoded=Decoder(config).pump_instruction(instruction_data);method=decoded['kind']
    if (order.side=='sell')!=(method=='sell'):raise CPIError('pump_side_mismatch')
    schema=decoded.pop('accounts')
    if not all(isinstance(key,str) for key in keys) or len(keys)<len(schema):raise CPIError('pump_account_arity')
    roles=dict(zip((a['name'] for a in schema),keys[:len(schema)],strict=True))
    if len(roles)!=len(schema):raise CPIError('ambiguous_pump_roles')
    bank=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True));decoder=ExecutionDecoder(config)
    pool=decoder.account(bank[order.pool],decoder.amm,'Pool',11)
    global_config=decoder.account(bank[GLOBAL_CONFIG],decoder.amm,'GlobalConfig',6)
    outer=core['outer_analysis'];route=outer['route']
    user=order.wallet if route['authority_id'] is None else pda(JUPITER,b'authority',bytes([route['authority_id']]))
    base_program=core['base_token_program']
    user_base=associated(user,order.mint,base_program)
    user_quote=outer['wsol_account'] if user==order.wallet else associated(user,SOL,TOKEN)
    creator=pda(AMM,b'creator_vault',bytes(Pubkey.from_string(pool['coin_creator'])))
    expected={'pool':order.pool,'user':user,'global_config':GLOBAL_CONFIG,'base_mint':order.mint,'quote_mint':SOL,
        'user_base_token_account':user_base,'user_quote_token_account':user_quote,
        'pool_base_token_account':pool['pool_base_token_account'],'pool_quote_token_account':pool['pool_quote_token_account'],
        'base_token_program':base_program,'quote_token_program':TOKEN,'system_program':SYSTEM,
        'associated_token_program':ASSOCIATED,'event_authority':pda(AMM,b'__event_authority'),'program':AMM,
        'coin_creator_vault_authority':creator,'coin_creator_vault_ata':associated(creator,SOL,TOKEN),
        'fee_config':FEE_CONFIG,'fee_program':FEE_PROGRAM}
    recipients=global_config['protocol_fee_recipients']
    if pool['is_mayhem_mode']:
        recipients=[global_config['reserved_fee_recipient'],*global_config['reserved_fee_recipients']]
    recipients={r for r in recipients if r!=str(Pubkey.default())}
    recipient=roles['protocol_fee_recipient']
    if recipient not in recipients:raise CPIError('unapproved_protocol_recipient')
    expected.update(protocol_fee_recipient=recipient,protocol_fee_recipient_token_account=associated(recipient,SOL,TOKEN))
    if method!='sell':
        expected.update(global_volume_accumulator=pda(AMM,b'global_volume_accumulator'),
            user_volume_accumulator=pda(AMM,b'user_volume_accumulator',bytes(Pubkey.from_string(user))))
    if roles!=expected:raise CPIError('pump_role_address_mismatch')
    # The current v1 ABI has exact SDK-defined remaining accounts, separate
    # from the IDL's fixed prefix. Do not admit an arbitrary extra tail or fall
    # back to a pre-upgrade layout when current recipients are unavailable.
    tail_names=(['pool_v2'] if pool['coin_creator']!=str(Pubkey.default()) else [])+[
        'buyback_fee_recipient','buyback_fee_recipient_token_account']
    if len(keys)!=len(schema)+len(tail_names):raise CPIError('pump_account_arity')
    tail=dict(zip(tail_names,keys[len(schema):],strict=True))
    if 'pool_v2' in tail and tail['pool_v2']!=pda(AMM,b'pool-v2',bytes(Pubkey.from_string(order.mint))):
        raise CPIError('pump_pool_v2_address')
    buyback=tail['buyback_fee_recipient']
    if buyback==str(Pubkey.default()) or buyback not in global_config['buyback_fee_recipients']:
        raise CPIError('unapproved_buyback_recipient')
    if tail['buyback_fee_recipient_token_account']!=associated(buyback,SOL,TOKEN):raise CPIError('buyback_token_address')
    roles|=tail
    required_writable={a.pubkey for a in build.build.swapInstruction.accounts if a.isWritable}
    if any(roles[field['name']] not in required_writable for field in schema if field.get('writable')):
        raise CPIError('pump_missing_writable_role')
    if roles['buyback_fee_recipient_token_account'] not in required_writable:raise CPIError('buyback_missing_writable')
    readonly={roles[name] for name in ('pool_v2','buyback_fee_recipient') if name in roles}
    advertised={a.pubkey for a in build.build.swapInstruction.accounts}
    if not readonly<=advertised or readonly&required_writable:raise CPIError('remaining_readonly_privileges')
    pool_v2_state=None
    if 'pool_v2' in roles:
        address=roles['pool_v2']
        if address not in bank:raise CPIError('missing_pool_v2_observation')
        value=bank[address]
        if value is None:pool_v2_state={'state':'absent','account_hash':accounts.digest(None),'layout_verified':False}
        else:
            if value['executable'] or value['owner'] not in (AMM,SYSTEM):raise CPIError('pool_v2_owner')
            if value['owner']==SYSTEM and accounts.data(value):raise CPIError('pool_v2_system_data')
            # Public v1 SDK derives the address but supplies no account layout.
            # Preserve its exact observed identity; do not invent a decoder or
            # treat an AMM-owned opaque account as reviewed control state.
            pool_v2_state={'state':'system_empty' if value['owner']==SYSTEM else 'amm_layout_unreviewed',
                'owner':value['owner'],'account_hash':accounts.digest(value),'layout_verified':False}
    # Validate independently observed transfer-account identities when present.
    # Missing accounts may be initialized by earlier setup or Pump. They remain
    # explicit pending effects, not fabricated pre-existing zero balances.
    account_checks={
        'user_base_token_account':(order.mint,user,base_program),
        'user_quote_token_account':(SOL,user,TOKEN),
        'protocol_fee_recipient_token_account':(SOL,recipient,TOKEN),
        'coin_creator_vault_ata':(SOL,creator,TOKEN),
        'buyback_fee_recipient_token_account':(SOL,buyback,TOKEN)}
    pending=[]
    for role,(mint,owner,token_program) in account_checks.items():
        address=roles[role]
        if address not in bank:raise CPIError('missing_cpi_account_observation')
        value=bank[address]
        if value is None:pending.append(role);continue
        try:accounts.wallet_token(value,mint,owner,token_program,native=mint==SOL)
        except ValueError:raise CPIError('cpi_token_controls') from None
    floor=max(order.minimum_output,int(build.build.otherAmountThreshold),int(outer['conservative_output_floor']))
    if method=='sell':
        if decoded['base_amount_in']!=order.amount or decoded['min_quote_amount_out']<floor:raise CPIError('pump_amount_bounds')
    elif method=='buy_exact_quote_in':
        if decoded['spendable_quote_in']!=order.amount or decoded['min_base_amount_out']<floor:raise CPIError('pump_amount_bounds')
    elif not 0<decoded['max_quote_amount_in']<=order.amount or decoded['base_amount_out']<floor:
        raise CPIError('pump_amount_bounds')
    # Alias roles only where the protocol defines them. No recipient may be a
    # trading vault, input/output account, wallet or program by coincidence.
    funds={roles[k] for k in ('user_base_token_account','user_quote_token_account','pool_base_token_account','pool_quote_token_account')}
    wallet_funds={associated(order.wallet,order.mint,base_program),outer['wsol_account']}
    if len(funds)!=4 or any(roles[k] in funds|wallet_funds for k in ('protocol_fee_recipient_token_account','coin_creator_vault_ata',
        'buyback_fee_recipient_token_account')) or readonly&(funds|wallet_funds|{user,order.pool}):
        raise CPIError('cpi_financial_alias')
    return {'version':'pump_cpi_binding_v1','method':method,'roles':roles,
        'wallet':order.wallet,'wallet_tokens':{'base':associated(order.wallet,order.mint,base_program),'quote':outer['wsol_account']},
        'account_profile':'sdk_2_1_0_v1_with_buyback','pool_v2_observation':pool_v2_state,
        'buyback_share_bps':str(global_config['buyback_basis_points']),'fee_split_verified':False,
        'arguments':{k:str(v) if type(v) is int else v for k,v in decoded.items() if k!='kind'},
        'pending_account_initializations':pending,'order_hash':order.digest,'build_hash':build.digest,
        'packet_hash':core['packet_hash'],'role_addresses_bound':True,'full_trace_verified':False,
        'program_binaries_verified':False,'effects_verified':False,'fill_authorized':False,'signing_authorized':False}
