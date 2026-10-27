"""One bounded read-only reconciliation turn; no CLI, service, signing or send.

Uses the existing execution RPC quota and per-wallet observation lock. Originals
commit as they arrive; a later turn resumes them rather than repeating effects.
This must only be invoked by a separately authorized trusted executor, never a
model. Tests inject HTTP responses; production invocation is not authorized here.
"""
import asyncio
from datetime import datetime,timezone
import hashlib
import time
import uuid

from peritus.data.rpc import ReadOnlyRPC,RPCError
from peritus.execution import accounts,wallet_reconciliation as reconciliation,wallet_receipt
from peritus.execution.wallet_ledger import LedgerError
from peritus.execution.wallet_ledger_store import LedgerStore
from peritus.research.files import canonical

MAX_CALLS=96
MAX_NEW_RECEIPTS=24
MAX_SECONDS=60
NAMESPACE=uuid.UUID('fa496f10-8c54-45fe-bb9e-eaa325e3d866')


def now():return datetime.now(timezone.utc).isoformat()


async def run(pool,settings,wallet,*,client=None):
    from peritus.execution.jupiter import public_key
    public_key(wallet)
    if settings.trading_wallet_address!=wallet:raise LedgerError('wallet_source_configured_identity_required')
    store=LedgerStore(settings.database_dsn);started=time.monotonic();calls=0;packet={};rpc=None
    lock_id=int.from_bytes(hashlib.sha256(wallet.encode()).digest()[:4],signed=True)
    async with pool.connection() as guard:
        locked=await (await guard.execute('SELECT pg_try_advisory_lock(71933516,%s) AS locked',(lock_id,))).fetchone();await guard.commit()
        if not locked['locked']:return {'state':'waiting','reason':'wallet_observation_busy','trading_authorized':False}
        async def call(method,params):
            nonlocal calls
            if calls>=MAX_CALLS or time.monotonic()-started>=MAX_SECONDS:raise LedgerError('wallet_source_turn_bound')
            # Verify the live coordinator before each paid read. RPC reserves
            # its shared usage before transport; cancellation never refunds it.
            await guard.execute('SELECT 1');await guard.commit()
            calls+=1
            async with asyncio.timeout(max(.001,MAX_SECONDS-(time.monotonic()-started))):
                return await rpc.call(method,params)
        # Dedicated executor observation, with finite DB statement/lock bounds.
        # A cancelled coordinator must not leave an abandoned thread committing
        # a wallet mutation after its source/session fence has been released.
        try:
            original=store.inspect(wallet);state=original['state']
            store.append(wallet,uuid.uuid4(),{'kind':'invalidate','reason':'source_unavailable'})
            from_slot=state.get('reconciled',{}).get('to_slot',original['manifest']['anchor']['response']['context']['slot'])
            packet={'version':'finalized_wallet_reconciliation_v1','wallet':wallet,'genesis_hash':None,
                'started_at':now(),'observed_at':None,'from_slot':from_slot,'before':{},'after':{},'core':None,'history':{}}
            rpc=ReadOnlyRPC(settings,pool,client,category='execution',maximum_response_bytes=reconciliation.MAX_BYTES)
            packet['genesis_hash']=await call('getGenesisHash',[])
            if packet['genesis_hash']!=accounts.GENESIS:raise LedgerError('wallet_source_genesis')
            for program in reconciliation.PROGRAMS:
                packet['before'][program]=await call('getTokenAccountsByOwner',[wallet,{'programId':program},
                    {'encoding':'base64','commitment':'finalized','minContextSlot':from_slot}])
            slots,inventory=reconciliation.discover(wallet,packet['before'])
            keys={wallet}|set(state['token_accounts'])|set(inventory)|{reconciliation.mint_of(v) for v in inventory.values()}
            keys|={v['mint'] for v in state['token_accounts'].values() if v}
            if len(keys)>100:raise LedgerError('wallet_single_bank_bound')
            keys=sorted(keys);response=await call('getMultipleAccounts',[keys,{'encoding':'base64','commitment':'finalized','minContextSlot':max(slots)}])
            packet['observed_at']=now();slot=accounts.parse_response(response,keys)['slot']
            block=await call('getBlock',[slot,{'commitment':'finalized','transactionDetails':'none','rewards':False}])
            packet['core']={'keys':keys,'response':response,'block':block}
            for program in reconciliation.PROGRAMS:
                packet['after'][program]=await call('getTokenAccountsByOwner',[wallet,{'programId':program},
                    {'encoding':'base64','commitment':'finalized','minContextSlot':slot}])
            _,after=reconciliation.discover(wallet,packet['after'])
            addresses={wallet}|set(state['token_accounts'])|set(inventory)|set(after)
            pages=0
            for address in sorted(addresses):
                packet['history'][address]=[];before=None
                while True:
                    pages+=1
                    if pages>reconciliation.MAX_PAGES:raise LedgerError('wallet_history_page_bound')
                    options={'commitment':'finalized','minContextSlot':slot,'limit':reconciliation.PAGE_SIZE}
                    if before is not None:options['before']=before
                    rows=await call('getSignaturesForAddress',[address,options])
                    if not isinstance(rows,list):raise LedgerError('wallet_history_response')
                    packet['history'][address].append({'before':before,'rows':rows})
                    if not rows or any(accounts.integer(row['slot'],1)<=from_slot for row in rows):break
                    before=rows[-1]['signature']
            expected=reconciliation.history(addresses,packet['history'],from_slot,slot)
            known=store.original_history(wallet,from_slot)
            for r in sorted((r for r in known if not r['finalized'] and r['slot']<=slot),key=lambda r:(r['slot'],r['transaction_index']),reverse=True):
                canonical_block=await call('getBlock',[r['slot'],{'commitment':'finalized','transactionDetails':'signatures',
                    'maxSupportedTransactionVersion':0,'rewards':False}])
                if not isinstance(canonical_block,dict) or not isinstance(canonical_block.get('signatures'),list):
                    raise LedgerError('wallet_pending_canonical_block_unavailable')
                accounts.integer(canonical_block['parentSlot'],0,r['slot']-1)
                from peritus.execution.jupiter import public_key
                public_key(canonical_block['blockhash']);public_key(canonical_block['previousBlockhash'])
                if canonical_block['blockhash']!=r['block_hash']:
                    evidence={'slot':r['slot'],'original_receipt_id':str(r['id']),'canonical_block':canonical_block}
                    store.append(wallet,uuid.uuid5(NAMESPACE,accounts.digest(evidence)),
                        {'kind':'source_observation','packet':evidence,'reason':'bank_changed'})
                    store.append(wallet,uuid.uuid5(NAMESPACE,str(r['id'])+':rollback'),
                        {'kind':'rollback','receipt_id':str(r['id'])})
                elif (r['transaction_index']>=len(canonical_block['signatures'])
                    or canonical_block['signatures'][r['transaction_index']]!=r['signature']):
                    raise LedgerError('wallet_pending_canonical_block_conflict')
            known=store.original_history(wallet,from_slot)
            finalized={r['signature']:r for r in known if r['finalized']}
            pending={r['signature']:r for r in known if not r['finalized']}
            need=[sig for sig in expected if sig not in finalized]
            # Oldest first, including within-block transaction order. Excess
            # receipts remain visible incomplete work for the next bounded turn.
            by_slot={}
            for sig in need:by_slot.setdefault(expected[sig]['slot'],[]).append(sig)
            selected=[];blocks={}
            for transaction_slot in sorted(by_slot):
                block=await call('getBlock',[transaction_slot,{'commitment':'finalized','transactionDetails':'signatures',
                    'maxSupportedTransactionVersion':0,'rewards':False}])
                if not isinstance(block,dict) or not isinstance(block.get('signatures'),list):raise LedgerError('wallet_original_block_unavailable')
                blocks[transaction_slot]=block
                for sig in by_slot[transaction_slot]:
                    if block['signatures'].count(sig)!=1:raise LedgerError('wallet_original_block_signature')
                for sig in sorted(by_slot[transaction_slot],key=block['signatures'].index):selected.append(sig)
                if len(selected)>=MAX_NEW_RECEIPTS:break
            selected=selected[:MAX_NEW_RECEIPTS]
            statuses=await call('getSignatureStatuses',[selected,{'searchTransactionHistory':True}]) if selected else None
            if statuses is not None and (not isinstance(statuses['value'],list) or len(statuses['value'])!=len(selected)):
                raise LedgerError('wallet_original_status_arity')
            for n,sig in enumerate(selected):
                transaction_slot=expected[sig]['slot'];block=blocks[transaction_slot];index=block['signatures'].index(sig)
                if sig in pending:
                    r=pending[sig]
                    if r['block_hash']!=block['blockhash'] or r['transaction_index']!=index:raise LedgerError('wallet_pending_inclusion_changed')
                    receipt_id=str(r['id'])
                else:
                    result=await call('getTransaction',[sig,{'encoding':'base64','commitment':'finalized','maxSupportedTransactionVersion':0}])
                    receipt=wallet_receipt.normalize(result,contract='actual_wallet_receipt_v2')
                    if (receipt['signature']!=sig or receipt['slot']!=transaction_slot
                        or (receipt['error_hash'] or accounts.digest(None))!=expected[sig]['error_hash']):
                        raise LedgerError('wallet_original_history_transaction_mismatch')
                    # New imports use v2; stored v1 originals keep their exact reader.
                    receipt_id=store.retain(wallet,result,block['blockhash'],index,receipt_contract='actual_wallet_receipt_v2')
                    applied=store.append(wallet,uuid.uuid5(NAMESPACE,receipt_id+':apply'),{'kind':'apply','receipt_id':receipt_id})
                    if not applied['result']['applied']:raise LedgerError('wallet_original_prestate_incomplete')
                proof={'slot':transaction_slot,'block':block,'status_response':{'context':statuses['context'],'value':[statuses['value'][n]]}}
                store.append(wallet,uuid.uuid5(NAMESPACE,receipt_id+':finalize'),{'kind':'finalize','receipt_id':receipt_id,'proof':proof})
            # A lost coordinator must never publish a convenient complete result.
            await guard.execute('SELECT 1');await guard.commit()
            identity=uuid.uuid5(NAMESPACE,accounts.digest(packet))
            result=store.reconcile(wallet,identity,packet)
            report=result['result']['reconciliation']
            return {'state':'reconciled' if report['complete'] else 'incomplete','event_id':result['event_id'],
                'head_hash':result['head_hash'],'report':report,'rpc_attempts':calls,'trading_authorized':False}
        except (RPCError,LedgerError,ValueError,KeyError,TypeError,IndexError,TimeoutError):
            if packet:
                # No exception text, credential URL, key or caller-cleared flag.
                safe_packet=packet if len(canonical(packet))<=reconciliation.MAX_BYTES else {'partial_packet_hash':accounts.digest(packet)}
                store.append(wallet,uuid.uuid4(),{'kind':'source_observation','packet':safe_packet,'reason':'source_unavailable'})
            return {'state':'incomplete','reason':'wallet_source_unavailable_or_incomplete','rpc_attempts':calls,'trading_authorized':False}
        finally:
            if rpc is not None:await rpc.close()
            # Session locks belong to this dedicated connection, never a shared
            # connection/client used concurrently by another task.
            await guard.execute('SELECT pg_advisory_unlock(71933516,%s)',(lock_id,));await guard.commit()
