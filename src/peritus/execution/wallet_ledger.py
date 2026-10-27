"""Actual wallet asset/basis projections from original receipt deltas.

The ordered journal owns actual accounting. Intent expected amounts never replace
observed effects. Source/history/control/program acceptance and signing authority
are separate gates; no observation here grants trading or clears a risk stop.
"""
from copy import deepcopy

from peritus.data.solana import SOL,USDC
from peritus.execution import accounts
from peritus.execution.jupiter import public_key
from peritus.execution.wallet_receipt import raw


class LedgerError(ValueError):pass


def initial(wallet,opening_lamports):
    public_key(wallet);raw(opening_lamports)
    return {'version':'actual_wallet_ledger_state_v1','wallet':wallet,'wallet_lamports':opening_lamports,
        'token_accounts':{},'positions':{},'last_location':None,'pending':{},
        'opening_lamports':opening_lamports,'deposits_lamports':'0','withdrawals_lamports':'0',
        'network_fees_lamports':'0','realized_pnl_lamports':'0','issues':[],
        'reconciliation_required':True,'history_complete':False,'signing_authorized':False,'trading_authorized':False}


def issue(state,code):
    if code not in state['issues']:state['issues'].append(code)
    state['reconciliation_required']=True


def totals(state):
    native=int(state['wallet_lamports']);tokens={}
    locked=0;wrapped=0
    for value in state['token_accounts'].values():
        if value is None:continue
        lamports=int(value['lamports']);amount=int(value['amount']);native+=lamports
        if value['mint']==SOL:
            # Wrapped units are backed by account lamports already counted.
            # Unsynced extra lamports and rent are not a second token value.
            wrapped+=amount;locked+=max(0,lamports-amount)
        else:
            locked+=lamports;tokens[value['mint']]=tokens.get(value['mint'],0)+amount
    return {'owned_native_lamports':str(native),'wrapped_units':str(wrapped),'locked_account_lamports':str(locked),
        'tokens':{key:str(value) for key,value in sorted(tokens.items()) if value}}


def position(units='0'):
    return {'units':units,'basis_lamports':'0','basis_known':units=='0','realized_pnl_lamports':'0',
        'bought_units':'0','sold_units':'0','last_entry_intent':None,'release_id':None}


def classify_plain_flow(receipt,wallet):
    """Only a direct, entirely decoded System transfer is an automatic flow.

    Arbitrary program payouts/manual swaps are unknown movements, not deposits
    that can erase losses. No whitelist here approves a withdrawal or a signer.
    """
    import base64
    from peritus.execution.instructions import SYSTEM,COMPUTE
    if receipt['failed'] or receipt['inner_instruction_count'] or receipt['tokens']:return None
    deposits=withdrawals=0
    for ix in receipt['instructions']:
        data=base64.b64decode(ix['data_base64'])
        if ix['program']==COMPUTE:continue
        if ix['program']!=SYSTEM or len(data)!=12 or int.from_bytes(data[:4],'little')!=2 or len(ix['accounts'])!=2:return None
        source,target=ix['accounts'];amount=int.from_bytes(data[4:],'little')
        if source==wallet and target!=wallet:withdrawals+=amount
        elif target==wallet and source!=wallet:deposits+=amount
        elif source!=wallet and target!=wallet:return None
    return deposits,withdrawals


def apply(state,receipt,*,receipt_id,block_hash,transaction_index,intent=None,finalized=False):
    """Apply exact observed deltas, or retain an ordered reconciliation refusal.

    `intent` is independently loaded from the existing durable intent journal.
    The caller may not inject a convenient swap classification or fee amount.
    """
    accounts.integer(transaction_index,0,2**31-1);public_key(block_hash)
    if type(finalized) is not bool:raise LedgerError('wallet_finality_flag_type')
    state=deepcopy(state);wallet=state['wallet'];before_state=deepcopy(state)
    state['history_complete']=False;state['reconciliation_required']=True
    location=[receipt['slot'],transaction_index]
    if state['last_location'] is not None and location<=state['last_location']:
        issue(state,'receipt_out_of_order');return state,False,[]
    rows={row['address']:row for row in receipt['accounts']}
    token_rows={row['address']:row for row in receipt['tokens']}
    touched=wallet in rows or any((row.get(side) or {}).get('owner')==wallet for row in receipt['tokens'] for side in ('before','after'))
    touched=touched or any(key in rows for key in state['token_accounts'])
    if not touched:raise LedgerError('receipt_does_not_touch_wallet')
    if wallet in rows and rows[wallet]['before']!=state['wallet_lamports']:
        issue(state,'wallet_pre_balance_does_not_reconcile');return state,False,[]
    for address,known in state['token_accounts'].items():
        if address not in rows:continue
        observed=token_rows.get(address,{}).get('before')
        if known is None:
            if int(rows[address]['before']) or observed:
                issue(state,'closed_account_reused_without_reconciliation');return state,False,[]
        elif (observed is None or any(observed[field]!=known[field] for field in ('mint','owner','program','decimals','amount'))
            or rows[address]['before']!=known['lamports']):
            issue(state,'token_pre_balance_does_not_reconcile');return state,False,[]
    for row in receipt['tokens']:
        observed=row['before']
        if observed and observed['owner']==wallet and row['address'] not in state['token_accounts']:
            issue(state,'untracked_owned_pre_account');return state,False,[]
    before=totals(state)
    if wallet in rows:state['wallet_lamports']=rows[wallet]['after']
    for row in receipt['tokens']:
        a,b=row['before'],row['after'];address=row['address']
        if b and b['owner']==wallet:
            state['token_accounts'][address]={key:b[key] for key in ('mint','owner','program','decimals','amount')}|{'lamports':row['post_lamports']}
            if b['mint']==SOL and int(b['amount'])>int(row['post_lamports']):issue(state,'wrapped_units_exceed_account_backing')
        elif a and a['owner']==wallet:state['token_accounts'][address]=None
        if a and a['owner']==wallet and (not b or b['owner']!=wallet) and int(row['post_lamports']):issue(state,'owned_token_account_authority_lost')
    if len(state['token_accounts'])>128:raise LedgerError('wallet_account_capacity_requires_reconciliation')
    after=totals(state);native_delta=int(after['owned_native_lamports'])-int(before['owned_native_lamports'])
    changes={mint:int(after['tokens'].get(mint,'0'))-int(before['tokens'].get(mint,'0')) for mint in set(before['tokens'])|set(after['tokens'])}
    fee=int(receipt['fee_lamports']) if receipt['fee_payer']==wallet else 0
    state['network_fees_lamports']=str(int(state['network_fees_lamports'])+fee)
    for code in receipt['issues']:issue(state,code)
    postings=receipt['postings']
    if receipt['failed']:
        if changes or native_delta!=-fee:
            # Zero-valued token entries do not count as a movement.
            if any(changes.values()) or native_delta!=-fee:issue(state,'failed_receipt_wallet_effect_discrepancy')
        state['realized_pnl_lamports']=str(int(state['realized_pnl_lamports'])-fee)
    elif intent is not None:
        tip=0
        if intent.get('version')=='execution_intent_v2':
            from peritus.execution.sender_contract import receipt_tip
            try:tip=receipt_tip(receipt,wallet)
            except ValueError:issue(state,'actual_sender_tip_disagreement')
            if tip>int(intent['limits']['maximumTipLamports']):issue(state,'actual_sender_tip_over_limit')
        mint=intent['mint'];delta=changes.get(mint,0)
        foreign=[key for key,value in changes.items() if value and key!=mint]
        if mint in (SOL,USDC) or foreign or any(value['mint']==USDC and int(value['amount']) for value in state['token_accounts'].values() if value):
            issue(state,'unexpected_intent_asset_movements')
        p=deepcopy(state['positions'].get(mint,position(before['tokens'].get(mint,'0'))))
        if foreign or mint in (SOL,USDC):p['basis_known']=False
        if p['units']!=before['tokens'].get(mint,'0'):
            issue(state,'position_units_do_not_reconcile');p['basis_known']=False
        if intent['side']=='buy' and delta>0 and native_delta<0:
            cost=-native_delta
            p['basis_lamports']=str(int(p['basis_lamports'])+cost);p['bought_units']=str(int(p['bought_units'])+delta)
            if p['units']=='0':p['release_id']=intent['release']
            elif p['release_id'] is not None and p['release_id']!=intent['release']:issue(state,'mixed_release_position')
            p['last_entry_intent']=intent['id'];p['release_id']=p['release_id'] or intent['release']
            spent=cost-fee-tip
            input_valid=(0<spent<=int(intent['amount'])) if intent.get('version')=='execution_intent_v2' else spent==int(intent['amount'])
            if not input_valid or delta<int(intent['minimumOutput']):issue(state,'actual_buy_differs_from_intent')
        elif intent['side']=='sell' and delta<0 and int(p['units'])>=-delta:
            sold=-delta;old_units=int(p['units'])
            allocated=int(p['basis_lamports'])*sold//old_units
            realized=native_delta-allocated
            p['basis_lamports']=str(int(p['basis_lamports'])-allocated)
            p['realized_pnl_lamports']=str(int(p['realized_pnl_lamports'])+realized);p['sold_units']=str(int(p['sold_units'])+sold)
            state['realized_pnl_lamports']=str(int(state['realized_pnl_lamports'])+realized)
            if sold!=int(intent['amount']) or native_delta+fee+tip<int(intent['minimumOutput']):issue(state,'actual_sell_differs_from_intent')
        else:
            issue(state,'actual_receipt_does_not_match_intent_side')
            p['basis_known']=False
        p['units']=after['tokens'].get(mint,'0');state['positions'][mint]=p
        if not p['basis_known']:issue(state,'position_basis_unknown')
    else:
        flow=classify_plain_flow(receipt,wallet)
        if flow is not None and native_delta==flow[0]-flow[1]-fee:
            deposit,withdrawal=flow
            state['deposits_lamports']=str(int(state['deposits_lamports'])+deposit)
            state['withdrawals_lamports']=str(int(state['withdrawals_lamports'])+withdrawal)
            state['realized_pnl_lamports']=str(int(state['realized_pnl_lamports'])-fee)
            if withdrawal:issue(state,'external_withdrawal_requires_operator_review')
        elif native_delta==-fee and not any(changes.values()):
            # Transfers among already owned native/wrapped accounts change
            # available cash/rent, not equity or external flows. This equation
            # does not approve program effects or account controls.
            state['realized_pnl_lamports']=str(int(state['realized_pnl_lamports'])-fee)
        elif native_delta or any(changes.values()):issue(state,'unclassified_wallet_movement')
    for mint,delta in changes.items():
        if delta and (intent is None or mint!=intent['mint']):
            p=state['positions'].get(mint,position());p['units']=after['tokens'].get(mint,'0');p['basis_known']=False
            state['positions'][mint]=p;issue(state,'unclassified_token_basis')
    state['last_location']=location
    if not finalized:
        if len(state['pending'])>=16:raise LedgerError('wallet_pending_finality_capacity')
        # Undo contains the financial projection only, not recursively nested
        # pending undo snapshots. Rollback must be reverse execution order.
        undo={key:value for key,value in before_state.items() if key not in ('pending','issues','reconciliation_required')}
        state['pending'][receipt_id]={'block_hash':block_hash,'signature':receipt['signature'],'location':location,'undo':undo,'postings':postings}
    return state,True,postings


def finalize(state,receipt_id,block_hash):
    state=deepcopy(state);pending=state['pending'].get(receipt_id)
    if not pending or pending['block_hash']!=block_hash:raise LedgerError('wallet_finality_original_required')
    del state['pending'][receipt_id];return state


def rollback(state,receipt_id,block_hash):
    state=deepcopy(state);pending=state['pending'].get(receipt_id)
    if not pending or pending['block_hash']!=block_hash or pending['location']!=state['last_location']:
        raise LedgerError('wallet_reverse_order_original_rollback_required')
    remaining={key:value for key,value in state['pending'].items() if key!=receipt_id}
    issues=state['issues'];state=pending['undo']|{'pending':remaining,'issues':issues,'reconciliation_required':True}
    issue(state,'fork_reconciliation_required')
    state['history_complete']=False
    reversal=[p|{'delta':str(-int(p['delta']))} for p in pending['postings']]
    return state,reversal
