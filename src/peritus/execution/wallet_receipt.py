"""Readonly actual-receipt normalization, never quote/intent-supplied balances.

RPC metadata is a trusted node observation, not a signature over balances, a
complete wallet-history proof or approval of program effects. Signed public wire
bytes independently bind transaction identity. No key, signing or network I/O.
"""
import base64
import hashlib
from collections import defaultdict
from types import SimpleNamespace

from solders.transaction import VersionedTransaction,SanitizeError

from peritus.execution import accounts,rpc_evidence
from peritus.execution.jupiter import public_key
from peritus.data.solana import SOL

MAX_BYTES=2*1024**2


class ReceiptError(ValueError):pass


def raw(value):
    if type(value) is not str or not value.isascii() or not value.isdecimal() or str(int(value))!=value or not 0<=int(value)<=2**64-1:
        raise ReceiptError('wallet_receipt_raw_units')
    return int(value)


def normalize(result,*,contract="actual_wallet_receipt_v1"):
    from peritus.research.files import canonical
    if contract not in ("actual_wallet_receipt_v1","actual_wallet_receipt_v2"):raise ReceiptError("wallet_receipt_contract")
    if not isinstance(result,dict) or len(canonical(result))>MAX_BYTES:raise ReceiptError('wallet_receipt_bound')
    try:
        encoded=result['transaction']
        if not isinstance(encoded,list) or len(encoded)!=2 or encoded[1]!='base64':raise ReceiptError('wallet_receipt_base64_wire_required')
        wire=base64.b64decode(encoded[0],validate=True)
        if not 1<=len(wire)<=1232 or base64.b64encode(wire).decode()!=encoded[0]:raise ReceiptError('wallet_receipt_wire_bound')
        tx=VersionedTransaction.from_bytes(wire);tx.sanitize()
        if not tx.signatures or not all(tx.verify_with_results()):raise ReceiptError('wallet_receipt_invalid_signature')
        message=tx.message;lookups=getattr(message,'address_table_lookups',[])
        version=0 if hasattr(message,'address_table_lookups') else 'legacy'
        if result.get('version')!=version or type(result.get('version')) is not type(version):raise ReceiptError('wallet_receipt_message_version')
        meta=result['meta']
        if (not isinstance(meta,dict) or 'err' not in meta or (meta['err'] is not None
            and not isinstance(meta['err'],(dict,str))) or meta['err']==''):
            raise ReceiptError('wallet_receipt_metadata_unavailable')
        loaded=meta.get('loadedAddresses')
        if loaded is None:
            if lookups:raise ReceiptError('wallet_receipt_loaded_addresses_unavailable')
            loaded={'writable':[],'readonly':[]};meta=meta|{'loadedAddresses':loaded}
        if set(loaded)!={'writable','readonly'} or not all(isinstance(v,list) for v in loaded.values()):raise ReceiptError('wallet_receipt_loaded_addresses')
        if (len(loaded['writable'])!=sum(len(x.writable_indexes) for x in lookups)
            or len(loaded['readonly'])!=sum(len(x.readonly_indexes) for x in lookups)):
            raise ReceiptError('wallet_receipt_loaded_arity')
        keys=[str(key) for key in message.account_keys]+loaded['writable']+loaded['readonly']
        if not 1<=len(keys)<=256 or len(keys)!=len(set(keys)):raise ReceiptError('wallet_receipt_account_set')
        for key in keys:public_key(key)
        for ix in message.instructions:
            if ix.program_id_index>=len(message.account_keys) or any(i>=len(keys) for i in ix.accounts):
                raise ReceiptError('wallet_receipt_instruction_index')
        candidate=SimpleNamespace(resolved_accounts=[{'pubkey':key} for key in keys],transaction_base64=encoded[0])
        balances=rpc_evidence.balances(meta,candidate)
        if balances['state']!='complete':raise ReceiptError('wallet_receipt_complete_balances_required')
        slot=accounts.integer(result['slot'],1,2**53-1)
        before,after=balances['pre_lamports'],balances['post_lamports']
        pre={row['account_index']:row for row in balances['pre_tokens']};post={row['account_index']:row for row in balances['post_tokens']}
        header=message.header;static=len(message.account_keys)
        writable=set(range(header.num_required_signatures-header.num_readonly_signed_accounts))
        writable.update(range(header.num_required_signatures,static-header.num_readonly_unsigned_accounts))
        writable.update(range(static,static+len(loaded['writable'])))
        if any((before[i]!=after[i] or pre.get(i)!=post.get(i)) and i not in writable for i in range(len(keys))):
            raise ReceiptError('wallet_receipt_readonly_account_changed')
        issues=[];sums=defaultdict(int);postings=[]
        inner=meta.get('innerInstructions')
        if inner is None:
            if contract=='actual_wallet_receipt_v1' or meta['err'] is None:issues.append('inner_instruction_trace_unavailable')
            inner=[]
        if not isinstance(inner,list) or len(inner)>len(message.instructions):raise ReceiptError('wallet_receipt_inner_instructions')
        seen=set();inner_count=0
        for group in inner:
            index=accounts.integer(group['index'],0,len(message.instructions)-1)
            if index in seen or not isinstance(group['instructions'],list):raise ReceiptError('wallet_receipt_inner_instructions')
            seen.add(index);inner_count+=len(group['instructions'])
        if inner_count>1024:raise ReceiptError('wallet_receipt_inner_bound')
        def post_row(asset,account,delta):
            if delta:postings.append({'asset':asset,'account':account,'delta':str(delta)});sums[asset]+=delta
        for index,key in enumerate(keys):post_row('SOL',key,int(after[index])-int(before[index]))
        fee=int(balances['fee_lamports']);post_row('SOL','network_fees',fee)
        if sums['SOL']:
            issues.append('unexplained_native_supply_change')
            post_row('SOL','unclassified_native_supply',-sums['SOL'])
        rows=[]
        for index in sorted(set(pre)|set(post)):
            a,b=pre.get(index),post.get(index);key=keys[index]
            if a and b and any(a[field]!=b[field] for field in ('mint','owner','program','decimals')):
                issues.append('token_account_identity_changed')
            if a is None and int(before[index])!=0:issues.append('pre_token_state_unavailable')
            if b is None and int(after[index])!=0:issues.append('post_token_state_unavailable')
            if a:post_row(a['mint'],key,-raw(a['amount']))
            if b:post_row(b['mint'],key,raw(b['amount']))
            for token,lamports in ((a,before[index]),(b,after[index])):
                if token and token['mint']==SOL:
                    if token['decimals']!=9:raise ReceiptError('wallet_receipt_wrapped_decimals')
                    if raw(token['amount'])>raw(lamports):issues.append('wrapped_units_exceed_account_backing')
            rows.append({'address':key,'index':index,'before':a,'after':b,'pre_lamports':before[index],'post_lamports':after[index]})
        for asset,delta in list(sums.items()):
            if asset!='SOL' and delta:
                if asset==SOL:post_row(asset,'wrapped_native_backing',-delta)
                else:
                    issues.append('unreviewed_token_supply_or_withheld_change')
                    post_row(asset,'unclassified_token_supply',-delta)
        # Merge the two sides of a token-account equation. The same account may
        # change mint; those remain distinct assets, never a numeric netting.
        merged=defaultdict(int)
        for p in postings:merged[p['asset'],p['account']]+=int(p['delta'])
        postings=[{'asset':asset,'account':account,'delta':str(delta)} for (asset,account),delta in sorted(merged.items()) if delta]
        if meta['err'] is not None:
            expected=before.copy();expected[0]=str(int(expected[0])-fee)
            if raw(before[0])<fee or after!=expected or pre!=post:raise ReceiptError('wallet_receipt_failed_effects_not_fee_only')
        # Preserve only hashes of arbitrary node errors/logs. Actual raw integer
        # effects remain, including failed-transaction fees and discrepancies.
        instructions=[{'program':keys[ix.program_id_index],'accounts':[keys[i] for i in ix.accounts],
            'data_base64':base64.b64encode(bytes(ix.data)).decode()} for ix in message.instructions]
        return {'version':contract,'signature':str(tx.signatures[0]),
            'signature_base64':base64.b64encode(bytes(tx.signatures[0])).decode(),
            'wire_hash':hashlib.sha256(wire).hexdigest(),'raw_result_hash':accounts.digest(result),
            'slot':slot,'fee_payer':keys[0],'fee_lamports':str(fee),'failed':meta['err'] is not None,
            'error_hash':accounts.digest(meta['err']) if meta['err'] is not None else None,
            'accounts':[{'address':key,'before':before[i],'after':after[i]} for i,key in enumerate(keys)],
            'tokens':rows,'postings':postings,'instructions':instructions,
            'inner_instruction_count':inner_count,
            'issues':sorted(set(issues)),'metadata_signature_verified':False,'wire_signature_verified':True,
            'history_complete':False,'effects_authorized':False,'signing_authorized':False,'trading_authorized':False}
    except (KeyError,TypeError,ValueError,OverflowError,SanitizeError) as exc:
        if isinstance(exc,ReceiptError):raise
        raise ReceiptError('wallet_receipt_malformed_or_incomplete') from None
