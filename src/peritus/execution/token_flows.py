"""Reconcile observed token transfers; this is not a complete effect verdict.

Use balances from the simulation itself, never a separately read pre-state.
Lifecycle operations need their own rent/native proof and remain incomplete.
Recipient binding covers the one bound Pump call and narrow shared-router
wallet edges. Shared amounts/preservation need independent boundary comparison;
delegates and other operations are not approved here.
"""
import base64

from solders.transaction import VersionedTransaction
from solders.pubkey import Pubkey

from peritus.data.solana import AMM,TOKEN,TOKEN_2022
from peritus.data.token_extensions import review_account,extensions
from peritus.execution import accounts
from peritus.execution.cpi import transfer_accounts,bind_associated,router_edges
from peritus.execution.instructions import ASSOCIATED,JUPITER


def instructions(candidate,result):
    """Actual outer order with each recorded CPI subtree in execution order."""
    keys=candidate.resolved_accounts
    message=VersionedTransaction.from_bytes(base64.b64decode(candidate.transaction_base64)).message
    groups={group['index']:group['instructions'] for group in result['inner_instructions']}
    for index,outer in enumerate(message.instructions):
        root=keys[outer.program_id_index]['pubkey'];stack={1:root}
        yield {'outer_index':index,'inner_index':None,'program':root,'parent':None,'depth':1,
            'accounts':list(outer.accounts),'data':bytes(outer.data),'source_encoding':'compiled_wire'}
        for ordinal,inner in enumerate(groups.get(index,[])):
            depth=inner['stackHeight'];program=keys[inner['programIdIndex']]['pubkey'];parent=stack.get(depth-1)
            stack={height:value for height,value in stack.items() if height<depth};stack[depth]=program
            yield {'outer_index':index,'inner_index':ordinal,'program':program,'parent':parent,'depth':depth,
                'accounts':inner['accounts'],'data':base64.b64decode(inner['data_base64']),
                'source_encoding':inner['source_encoding']}


def pump_edges(binding):
    roles=binding['roles'];base=roles['base_token_program'];quote=roles['quote_token_program']
    user=roles['user'];pool=roles['pool']
    ub,uq,pb,pq=[roles[name] for name in ('user_base_token_account','user_quote_token_account',
        'pool_base_token_account','pool_quote_token_account')]
    fees=[roles[name] for name in ('protocol_fee_recipient_token_account','coin_creator_vault_ata')]
    if 'buyback_fee_recipient_token_account' in roles:fees.append(roles['buyback_fee_recipient_token_account'])
    if binding['method']=='sell':
        return {(base,ub,pb,user),*( (quote,pq,target,pool) for target in [uq,*fees])}
    return {(base,pb,ub,pool),*( (quote,uq,target,user) for target in [pq,*fees])}


def reconcile(candidate,result,trace_analysis,native_reconciliation=None):
    metadata=result['balance_metadata'];keys=candidate.resolved_accounts
    pending=set();violations=set();flows=[];operations=[];equations=[]
    if not result['node_simulation_succeeded']:pending.add('node_simulation_failed')
    if metadata['state']!='complete':pending.add('same_execution_metadata_incomplete')
    before={row['account_index']:row for row in metadata['pre_tokens'] or []}
    after={row['account_index']:row for row in metadata['post_tokens'] or []}
    indices=set(before)|set(after)
    if not indices:pending.add('no_token_balances')
    identities={index:before.get(index,after.get(index)) for index in indices}
    lifecycle_facts={}
    if native_reconciliation is not None:
        if (native_reconciliation.get('candidate_hash')!=candidate.digest
            or native_reconciliation.get('simulation_result_hash')!=accounts.digest(result)):
            pending.add('native_lifecycle_source_mismatch')
        elif native_reconciliation['state']=='reconciled':
            lifecycle_facts={(fact['outer_index'],fact['inner_index']):fact
                for fact in native_reconciliation['token_lifecycle_observations']}
    key_indices={meta['pubkey']:index for index,meta in enumerate(keys)}
    observed=dict(zip(candidate.observation_addresses,result['post_accounts'],strict=True)) if result['node_simulation_succeeded'] else {}
    for fact in lifecycle_facts.values():
        if fact['kind'] not in ('initialize_native','initialize_token'):continue
        index=key_indices[fact['address']]
        if index not in identities:
            mint=observed.get(fact['mint'])
            if mint is None:
                pending.add('initialization_mint_bytes_missing');continue
            identities[index]={'mint':fact['mint'],'owner':fact['owner'],'program':fact['program'],
                'decimals':accounts.data(mint)[44]}
        indices.add(index)
    bindings=trace_analysis['bound_pump_calls']
    binding=bindings[0] if len(bindings)==1 and not trace_analysis['binding_failures'] else None
    edges=pump_edges(binding) if binding else set()
    if binding is None:pending.add('one_bound_pump_call_required')
    else:
        expected=transfer_accounts(binding)
        for rows in (before,after,identities):
            for index,row in rows.items():
                address=keys[index]['pubkey']
                if address in expected:
                    values=dict(zip(('mint','owner','program'),expected[address],strict=True))
                    if any(row[name] is not None and row[name]!=value for name,value in values.items()):
                        violations.add('bound_token_role_identity_mismatch')
    deltas={index:0 for index in indices};running={index:int(row['amount']) for index,row in before.items()}
    lifecycle=False;lifecycle_deltas={index:0 for index in indices};closed=set();initialized=set();proved_lifecycle=[]
    ata_frames={};auxiliary=[];pump_seen=False
    shared_edges=router_edges(binding) if binding else {}
    for instruction in instructions(candidate,result):
        program=instruction['program'];depth=instruction['depth']
        if program==AMM and depth==2 and instruction['outer_index']==candidate.swap_index:pump_seen=True
        ata_frames={height:frame for height,frame in ata_frames.items() if height<depth}
        if program==ASSOCIATED:
            if binding is None:pending.add('associated_creation_needs_bound_roles');continue
            try:
                addresses=[keys[index]['pubkey'] for index in instruction['accounts']]
                frame=bind_associated(binding,addresses,instruction['data'])
                if not keys[key_indices[frame['payer']]]['isSigner'] or not keys[key_indices[frame['payer']]]['isWritable'] or not keys[key_indices[frame['target']]]['isWritable']:
                    raise ValueError('associated_creation_privileges')
                ata_frames[depth]=frame
                auxiliary.append({'outer_index':instruction['outer_index'],'inner_index':instruction['inner_index'],
                    'kind':'bound_associated_creation',**frame})
            except ValueError:violations.add('associated_creation_binding')
            continue
        if program not in (TOKEN,TOKEN_2022):continue
        raw=instruction['data'];metas=instruction['accounts'];tag=raw[0] if raw else None
        location={name:instruction[name] for name in ('outer_index','inner_index','program','parent','depth','source_encoding')}
        if tag not in (3,12):
            frame=ata_frames.get(depth-1) if instruction['parent']==ASSOCIATED else None
            if tag in (21,22) and frame is not None:
                expected=[key_indices[frame['mint'] if tag==21 else frame['target']]]
                valid=(raw==b'\x15\x07\x00' if tag==21 else raw==b'\x16')
                if program!=frame['token_program'] or metas!=expected or not valid:
                    violations.add('associated_token_auxiliary_binding')
                else:
                    if tag==22:
                        target_index=key_indices[frame['target']]
                        if target_index in before or target_index in initialized or frame.get('immutable_seen') or frame.get('initialized_seen'):
                            violations.add('associated_immutable_owner_already_initialized')
                        frame['immutable_seen']=True
                    if tag==22 and program==TOKEN_2022:
                        value=observed.get(frame['target'])
                        if value is None:pending.add('immutable_owner_post_state_missing')
                        else:
                            try:
                                if (7,b'') not in extensions(accounts.data(value),program,'vault'):
                                    violations.add('associated_immutable_owner_post_state')
                            except ValueError:violations.add('associated_immutable_owner_post_state')
                    auxiliary.append(location|{'kind':'account_size_query' if tag==21 else 'immutable_owner_initialization',
                        'target':frame['target'],'mint':frame['mint']})
                continue
            if tag in (1,16,18) and frame is not None:
                if (tag!=18 or len(raw)!=33 or metas!=[key_indices[frame['target']],key_indices[frame['mint']]]
                    or raw[1:33]!=bytes(Pubkey.from_string(frame['owner']))
                    or program!=frame['token_program'] or frame.get('initialized_seen')):
                    violations.add('associated_token_initialization_binding')
                frame['initialized_seen']=True
            fact=lifecycle_facts.get((instruction['outer_index'],instruction['inner_index']))
            if fact is not None and fact['kind'] in ('initialize_native','initialize_token','sync_native','close_native'):
                index=key_indices[fact['address']]
                if fact['kind'].startswith('initialize_'):
                    if instruction['parent']==ASSOCIATED and (frame is None or fact['address']!=frame['target']
                        or fact['mint']!=frame['mint'] or fact['owner']!=frame['owner'] or program!=frame['token_program']):
                        violations.add('associated_token_initialization_binding')
                    if index in before or index in initialized:violations.add('duplicate_token_initialization')
                    initialized.add(index);running[index]=int(fact['token_amount'])
                    lifecycle_deltas[index]=lifecycle_deltas.get(index,0)+running[index]
                elif index not in running:
                    pending.add('token_lifecycle_running_amount_missing');continue
                elif fact['kind']=='sync_native':
                    amount=int(fact['token_amount']);lifecycle_deltas[index]+=amount-running[index];running[index]=amount
                else:
                    lifecycle_deltas[index]-=running[index];running[index]=0;closed.add(index)
                    if index in after:violations.add('closed_token_balance_still_present')
                proved_lifecycle.append(location|{'kind':fact['kind'],'address':fact['address'],
                    'explained_token_amount':str(running[index])})
                continue
            lifecycle=True;pending.add('token_lifecycle_or_unreviewed_operation')
            running.clear()
            operations.append(location|{'discriminator':tag});continue
        checked=tag==12
        if len(raw)!=(10 if checked else 9) or len(metas)!=(4 if checked else 3):
            violations.add('token_transfer_shape');continue
        source,mint,target,authority=(metas if checked else (metas[0],None,metas[1],metas[2]))
        if source in closed or target in closed:violations.add('transfer_after_token_close')
        amount=int.from_bytes(raw[1:9],'little');source_identity=identities.get(source);target_identity=identities.get(target)
        identity=source_identity or target_identity
        if source_identity is None or target_identity is None:pending.add('transfer_token_identity_missing')
        else:
            if (source_identity['mint'],source_identity['program'],source_identity['decimals'])!=(
                target_identity['mint'],target_identity['program'],target_identity['decimals']):
                violations.add('transfer_token_identity_mismatch')
            if source_identity['program']!=program:violations.add('transfer_token_program_mismatch')
            if checked and (keys[mint]['pubkey']!=source_identity['mint'] or raw[9]!=source_identity['decimals']):
                violations.add('transfer_checked_mint_or_decimals')
            if source_identity['owner']!=keys[authority]['pubkey']:pending.add('delegate_or_unknown_transfer_authority')
        if not keys[source]['isWritable'] or not keys[target]['isWritable']:violations.add('readonly_transfer_account')
        edge=(program,keys[source]['pubkey'],keys[target]['pubkey'],keys[authority]['pubkey'])
        bound=(binding is not None and instruction['outer_index']==candidate.swap_index
            and instruction['depth']==3 and instruction['parent']==AMM and edge in edges)
        shared_kind=shared_edges.get(edge) if (instruction['outer_index']==candidate.swap_index
            and instruction['depth']==2 and instruction['parent']==JUPITER) else None
        if shared_kind and pump_seen!=(shared_kind!='shared_input_funding'):
            violations.add('shared_transfer_phase')
        if not bound and shared_kind is None:violations.add('unbound_transfer_recipient_or_ancestry')
        elif identity is not None:
            expected_mint=transfer_accounts(binding)[keys[source]['pubkey']][0]
            if identity['mint']!=expected_mint:violations.add('bound_transfer_mint_mismatch')
        if source in running and running[source]<amount:violations.add('intermediate_token_overdraft')
        # A self-transfer validates its source but moves no tokens.
        if source!=target:
            for index,change in ((source,-amount),(target,amount)):
                deltas[index]=deltas.get(index,0)+change
                if index in running:
                    running[index]+=change
                    if running[index]>2**64-1:violations.add('intermediate_token_overflow')
        flows.append(location|{'source':keys[source]['pubkey'],'destination':keys[target]['pubkey'],
            'authority':keys[authority]['pubkey'],'mint':identity['mint'] if identity else None,
            'amount':str(amount),'checked':checked,'pump_recipient_bound':bound,
            'router_recipient_bound':shared_kind is not None,'router_transfer_kind':shared_kind})
    if not flows:pending.add('no_token_transfers')
    # Provided post metadata must also cover every observed initialized token
    # account. An omitted row is unknown, never a newly created zero account.
    if result['node_simulation_succeeded']:
        for address,value in zip(candidate.observation_addresses,result['post_accounts'],strict=True):
            if value is None or value['owner'] not in (TOKEN,TOKEN_2022) or value['executable']:continue
            raw=accounts.data(value)
            if len(raw)>=165 and raw[108] in (1,2) and key_indices[address] not in after:
                pending.add('observed_post_token_balance_missing')
        for index in indices:
            address=keys[index]['pubkey'];value=observed.get(address)
            if value is None:
                if index in closed:continue
                pending.add('post_token_account_bytes_missing');continue
            if not review_account(value,'vault')['supported']:violations.add('unsupported_post_token_controls')
            identity=identities[index];mint=observed.get(identity['mint'])
            if mint is None:pending.add('post_mint_bytes_missing')
            elif not review_account(mint,'mint',identity['mint'])['supported']:
                violations.add('unsupported_post_mint_controls')
    for index in sorted(indices):
        pre=before.get(index);post=after.get(index)
        if (pre is None and index not in initialized) or (post is None and index not in closed):
            pending.add('token_account_lifecycle_balance_missing');continue
        identity_fields=('mint','owner','program','decimals')
        if pre is not None and post is not None and any(pre[name]!=post[name] for name in identity_fields):violations.add('token_identity_changed')
        pre_amount=int(pre['amount']) if pre is not None else 0;post_amount=int(post['amount']) if post is not None else 0
        residual=post_amount-pre_amount-deltas.get(index,0)-lifecycle_deltas.get(index,0)
        equations.append({'address':keys[index]['pubkey'],'mint':identities[index]['mint'],
            'pre_amount':pre['amount'] if pre is not None else None,'pre_state':'observed' if pre is not None else 'uninitialized_before_recorded_init',
            'post_amount':post['amount'] if post is not None else None,'post_state':'observed' if post is not None else 'closed_by_recorded_refund',
            'transfer_delta':str(deltas.get(index,0)),'lifecycle_delta':str(lifecycle_deltas.get(index,0)),'unexplained_delta':str(residual)})
        if residual:
            # Sync/initialize/close or an unsupported operation may change token
            # amounts; diagnose the residual without claiming an impossible fill.
            if lifecycle:pending.add('token_lifecycle_balance_unexplained')
            else:violations.add('unexplained_token_balance_change')
    state='mismatch' if violations else 'incomplete' if pending else 'reconciled'
    return {'version':'token_transfer_reconciliation_v1','state':state,'pending':sorted(pending),
        'candidate_hash':candidate.digest,'simulation_result_hash':accounts.digest(result),
        'violations':sorted(violations),'transfers':flows,'other_token_operations':operations,'account_equations':equations,
        'proved_lifecycle_operations':proved_lifecycle,
        'bound_auxiliary_operations':auxiliary,
        'transfer_equations_verified':state=='reconciled','recipient_policy_complete':False,
        'native_rent_conservation_verified':False,'fee_economics_verified':False,
        'effects_verified':False,'fill_authorized':False,'signing_authorized':False,'submission_authorized':False}
