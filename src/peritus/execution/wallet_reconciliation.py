"""Bounded finalized-RPC wallet reconciliation, never a consensus/state proof.

The trusted source model is explicitly the RPC owner's index plus signature
history. Separate enumerations are discovery brackets, not an atomic bank.
Only the single getMultipleAccounts response supplies financial/control state.
No caller-provided complete flag, balance, cost basis or flow is admitted.
"""
from copy import deepcopy
from datetime import datetime,timezone

from solders.signature import Signature
from solders.pubkey import Pubkey

from peritus.data.solana import TOKEN,TOKEN_2022,SOL,USDC,token_mint
from peritus.data.token_extensions import review_account
from peritus.execution import accounts,effect_accounts,wallet_ledger as ledger
from peritus.execution.instructions import SYSTEM
from peritus.execution.jupiter import public_key
from peritus.research.files import canonical

PROGRAMS=(TOKEN,TOKEN_2022)
MAX_BYTES=2*1024**2
PAGE_SIZE=100
MAX_PAGES=32
MAX_SIGNATURES=2048
TRANSIENT={'receipt_out_of_order','wallet_pre_balance_does_not_reconcile','token_pre_balance_does_not_reconcile',
    'untracked_owned_pre_account','closed_account_reused_without_reconciliation','restart_reconciliation_required',
    'restore_reconciliation_required','source_unavailable_reconciliation_required','fork_reconciliation_required',
    'wallet_reconciliation_failed'}


def signature(value):
    if not isinstance(value,str) or str(Signature.from_string(value))!=value:raise ledger.LedgerError('wallet_history_signature')
    return value


def inventory(wallet,result,program):
    slot=accounts.integer(result['context']['slot'],1,2**53-1);values=result['value'];found={}
    if not isinstance(values,list) or len(values)>99:raise ledger.LedgerError('wallet_inventory_bound')
    for row in values:
        address=public_key(row['pubkey']);value=accounts.normalized(row['account'])
        if address in found or value is None or value['owner']!=program:raise ledger.LedgerError('wallet_inventory_identity')
        # Preserve unsupported controls for a negative reconciliation report.
        raw=accounts.data(value)
        if len(raw)<165 or str(Pubkey.from_bytes(raw[32:64]))!=wallet:
            raise ledger.LedgerError('wallet_inventory_owner')
        found[address]=value
    return slot,found


def discover(wallet,enumerations):
    if set(enumerations)!=set(PROGRAMS):raise ledger.LedgerError('wallet_both_token_programs_required')
    found={};slots=[]
    for program in PROGRAMS:
        slot,rows=inventory(wallet,enumerations[program],program);slots.append(slot)
        if set(rows)&set(found):raise ledger.LedgerError('wallet_duplicate_inventory_account')
        found.update(rows)
    if len(found)>99:raise ledger.LedgerError('wallet_inventory_bound')
    return slots,found


def mint_of(value):
    return str(Pubkey.from_bytes(accounts.data(value)[:32]))


def history(addresses,packets,from_slot,to_slot):
    if not isinstance(packets,dict) or set(packets)!=set(addresses):raise ledger.LedgerError('wallet_history_address_coverage')
    found={};total_pages=0
    for address in sorted(addresses):
        pages=packets[address];before=None;seen=set();previous_slot=2**53-1;finished=False
        if not isinstance(pages,list) or not pages:raise ledger.LedgerError('wallet_history_missing_pages')
        for page in pages:
            total_pages+=1
            if total_pages>MAX_PAGES:raise ledger.LedgerError('wallet_history_page_bound')
            if set(page)!={'before','rows'} or page['before']!=before or finished:raise ledger.LedgerError('wallet_history_cursor')
            rows=page['rows']
            if not isinstance(rows,list) or len(rows)>PAGE_SIZE:raise ledger.LedgerError('wallet_history_page_bound')
            for row in rows:
                sig=signature(row['signature']);slot=accounts.integer(row['slot'],1,2**53-1)
                if sig in seen or slot>previous_slot or 'err' not in row or row.get('confirmationStatus')!='finalized':
                    raise ledger.LedgerError('wallet_history_order_or_finality')
                seen.add(sig);previous_slot=slot
                if from_slot<slot<=to_slot:
                    item={'slot':slot,'error_hash':accounts.digest(row['err'])}
                    if sig in found and found[sig]!=item:raise ledger.LedgerError('wallet_history_conflicting_signature')
                    found[sig]=item
                    if len(found)>MAX_SIGNATURES:raise ledger.LedgerError('wallet_history_signature_bound')
            # A short page alone is not an end-of-history receipt. Continue to
            # an explicit empty page or across the original finalized anchor.
            finished=not rows or any(row['slot']<=from_slot for row in rows)
            before=rows[-1]['signature'] if rows else before
        if not finished:raise ledger.LedgerError('wallet_history_cutoff_not_reached')
    return found


def verify(state,proof,active_receipts,anchor_slot):
    """Derive complete/incomplete from raw indexes, original receipts and bank.

    `active_receipts` is loaded as-of the event sequence from the permanent SQL
    journal, excluding exact rolled-back inclusions. It is not a caller claim.
    """
    if (not isinstance(proof,dict) or set(proof)!={'version','wallet','genesis_hash','started_at','observed_at',
        'from_slot','before','core','after','history'} or len(canonical(proof))>MAX_BYTES
        or proof['version']!='finalized_wallet_reconciliation_v1' or proof['wallet']!=state['wallet']):
        raise ledger.LedgerError('wallet_reconciliation_shape')
    wallet=state['wallet'];started=accounts.stamp(proof['started_at']);observed=accounts.stamp(proof['observed_at'])
    if started>observed or proof['genesis_hash']!=accounts.GENESIS:raise ledger.LedgerError('wallet_reconciliation_source')
    from_slot=state.get('reconciled',{}).get('to_slot',anchor_slot)
    if type(proof['from_slot']) is not int or proof['from_slot']!=from_slot:raise ledger.LedgerError('wallet_reconciliation_anchor')
    before_slots,before=discover(wallet,proof['before']);after_slots,after=discover(wallet,proof['after'])
    keys=proof['core']['keys']
    if not isinstance(keys,list) or not 1<=len(keys)<=100 or keys!=sorted(set(keys)):raise ledger.LedgerError('wallet_single_bank_bound')
    if set(proof['core'])!={'keys','response','block'}:raise ledger.LedgerError('wallet_core_bank_packet')
    core=accounts.parse_response(proof['core']['response'],keys);slot=core['slot'];bank=dict(zip(keys,core['values'],strict=True))
    block=proof['core']['block'];public_key(block['blockhash']);public_key(block['previousBlockhash'])
    accounts.integer(block['parentSlot'],0,slot-1)
    block_time=accounts.integer(block['blockTime'],0,2**53-1)
    if not -2<=(observed-datetime.fromtimestamp(block_time,timezone.utc)).total_seconds()<=120:
        raise ledger.LedgerError('wallet_finalized_bank_time_unavailable_or_stale')
    required={wallet}|set(state['token_accounts'])|set(before)|{mint_of(v) for v in before.values()}
    required|={v['mint'] for v in state['token_accounts'].values() if v}
    if not required.issubset(keys):raise ledger.LedgerError('wallet_single_bank_address_coverage')
    extra_history=set()
    for address in set(keys)-required:
        # A receipt imported after discovery can close an account or undo an
        # orphan. Retain the already queried absent address/history and former
        # safe mint; never count extra native balances or skip a live token.
        if bank[address] is None:extra_history.add(address)
        elif not review_account(bank[address],'mint',address)['supported']:
            raise ledger.LedgerError('wallet_unexplained_extra_bank_account')
    if not from_slot<=min(before_slots)<=max(before_slots)<=slot<=min(after_slots) or max(after_slots)-min(before_slots)>32:
        raise ledger.LedgerError('wallet_reconciliation_slot_bracket')
    expected=history({wallet}|set(state['token_accounts'])|set(before)|set(after)|extra_history,proof['history'],from_slot,slot)
    reasons=set();actual={}
    for original in active_receipts:
        receipt=original['receipt']
        if not from_slot<receipt['slot']<=slot:continue
        sig=receipt['signature']
        if sig in actual:reasons.add('duplicate_active_signature')
        actual[sig]={'slot':receipt['slot'],'error_hash':receipt['error_hash'] or accounts.digest(None)}
        if not original['finalized']:reasons.add('original_receipt_not_finalized')
    if actual!=expected:reasons.add('original_history_receipts_do_not_match')
    if set(before)!=set(after):reasons.add('inventory_changed_during_observation')
    if any(before[address]!=after[address] for address in set(before)&set(after)):
        reasons.add('owner_index_state_changed_during_observation')
    if any(row['slot']>slot for pages in proof['history'].values() for page in pages for row in page['rows']):
        reasons.add('wallet_activity_after_account_bank')
    if state['pending']:reasons.add('pending_wallet_finality')
    if state['last_location'] and state['last_location'][0]>slot:reasons.add('wallet_bank_precedes_actual_ledger')
    native=bank[wallet]
    if native is None or native['owner']!=SYSTEM or native['executable'] or native['space']!=0:
        reasons.add('wallet_system_controls_unknown')
    elif str(native['lamports'])!=state['wallet_lamports']:reasons.add('wallet_bank_balance_mismatch')
    facts={};owned={};mints={}
    for address in sorted(set(state['token_accounts'])|set(before)|set(after)):
        value=bank.get(address);known=state['token_accounts'].get(address)
        if value is None:
            if known is not None or address in before or address in after:reasons.add('owned_account_missing_from_bank')
            continue
        try:
            fact=effect_accounts.token_fact(value)
            if fact['owner']!=wallet:raise ValueError()
            mint_value=bank.get(fact['mint'])
            if mint_value is None or not review_account(mint_value,'mint',fact['mint'])['supported']:raise ValueError()
            mint=token_mint(mint_value)
            if mint['token_program']!=fact['program']:raise ValueError()
            if fact['mint']==SOL and mint['decimals']!=9:raise ValueError()
            if fact['mint']==USDC:reasons.add('unexpected_wallet_usdc')
            facts[address]=fact;mints[fact['mint']]=mint
            observed_row={name:fact[name] for name in ('mint','owner','program','amount','lamports')}|{'decimals':mint['decimals']}
            if known!=observed_row:reasons.add('token_bank_does_not_match_actual_ledger')
            if address not in before or address not in after:reasons.add('owned_account_missing_from_owner_index')
            elif mint_of(before[address])!=fact['mint'] or mint_of(after[address])!=fact['mint']:
                reasons.add('owner_index_token_identity_changed')
            elif before[address]!=value or after[address]!=value:reasons.add('owner_index_bank_state_disagreement')
            if fact['mint']!=SOL:owned[fact['mint']]=owned.get(fact['mint'],0)+int(fact['amount'])
        except (ValueError,KeyError,TypeError,IndexError):reasons.add('owned_account_or_mint_controls_unknown')
    for mint,units in owned.items():
        p=state['positions'].get(mint)
        if units and (not p or p['units']!=str(units) or not p['basis_known']):reasons.add('actual_position_basis_unknown')
        if mint in mints and units>int(mints[mint]['supply']):reasons.add('owned_units_exceed_mint_supply')
    for mint,p in state['positions'].items():
        if int(p['units'])!=owned.get(mint,0):reasons.add('position_units_do_not_match_owned_accounts')
    if any(code not in TRANSIENT for code in state['issues']):reasons.add('unresolved_wallet_discrepancies')
    report={'version':'wallet_reconciliation_report_v1','complete':not reasons,'reasons':sorted(reasons),
        'source_model':'finalized_rpc_owner_index_and_history_v1','from_slot':from_slot,'to_slot':slot,
        'proof_hash':accounts.digest(proof),'observed_at':observed.isoformat(),'account_facts':facts,
        'mints':mints,'separate_enumerations_are_atomic':False,'metadata_signature_verified':False,
        'signing_authorized':False,'trading_authorized':False}
    return report


def project(state,report):
    state=deepcopy(state);state['history_complete']=report['complete'];state['reconciliation_required']=not report['complete']
    if report['complete']:
        state['issues']=[code for code in state['issues'] if code not in TRANSIENT]
        # Finalized absence ends an active watch. Original receipt/event rows
        # retain every close, cost and per-mint lifetime result. Keeping those
        # absent addresses in every future RPC page would exhaust the bounded
        # discovery turn after ordinary trading, without protecting an asset.
        state['token_accounts']={address:value for address,value in state['token_accounts'].items() if value is not None}
        state['positions']={mint:p for mint,p in state['positions'].items() if int(p['units']) or int(p['basis_lamports'])}
        state['last_location']=[report['to_slot'],2**31-1]
        state['reconciled']={key:report[key] for key in ('proof_hash','from_slot','to_slot','observed_at','account_facts')}
        state['reconciled']['deposits_lamports']=state['deposits_lamports']
        state['reconciled']['withdrawals_lamports']=state['withdrawals_lamports']
    else:ledger.issue(state,'wallet_reconciliation_failed')
    return state
