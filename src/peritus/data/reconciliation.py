"""Bounded finalized migration-authority history; no full-chain scan."""
import asyncio
from datetime import datetime,timedelta,timezone
import shutil

from psycopg import Error as DatabaseError
from psycopg.types.json import Jsonb
from psycopg_pool import PoolTimeout
from solders.pubkey import Pubkey

from peritus.data.rpc import ReadOnlyRPC,RPCBudgetExceeded
from peritus.data.segments import Segments,register
from peritus.data.solana import Decoder,PUMP,DecodeError
from peritus.data.verification import project_chain
from peritus.data.receipts import retained_chain
from peritus.operations.records import issue,resolve,status

GLOBAL=str(Pubkey.find_program_address([b'global'],Pubkey.from_string(PUMP))[0])
SOURCE='migration_reconciliation'


async def project_reconciliation(conn,root,manifest,rows,decoder):
    receipt=rows[0];p=receipt['payload']
    authority=decoder.migration_authority(p['global']['value'])
    if authority!=p['authority']:raise ValueError('Migration authority differs from authenticated global state')
    after=p['after']
    unresolved={item['signature']+':'+item['mint']:item for item in after.get('unproved_receipts',[])}
    # Older cursor counters remain conservative until an evidence-based repair.
    legacy=after.get('legacy_unproved',after.get('unproved',0) if 'unproved_receipts' not in after else 0)
    chain=[]
    for item in p['transactions']:
        tx=item['transaction']
        if not tx:continue
        if tx['transaction']['signatures'][0]!=item['signature']:raise ValueError('Reconciliation signature mismatch')
        for mint in decoder.migration_mints(tx):
            await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,migration_signature)
                VALUES(%s,'helius_reconciliation',%s,%s,%s) ON CONFLICT(mint) DO NOTHING''',
                (mint,receipt['received_at'],receipt['received_at'],item['signature']))
            try:decoder.graduation(tx,mint)
            except DecodeError:
                unresolved[item['signature']+':'+mint]={'signature':item['signature'],'mint':mint,'slot':tx['slot']}
            chain.append({'received_at':receipt['received_at'],'payload':{
                'mint':mint,'signature':item['signature'],'transaction':tx}})
    if chain:await project_chain(conn,root,manifest,chain,decoder)
    # Repeated successful migrate calls can be no-ops after the first canonical
    # graduation. An earlier authenticated creation proof resolves that case.
    if unresolved:
        known=await (await conn.execute('SELECT mint,verified_slot FROM market WHERE verification_state=\'verified\' AND mint=ANY(%s)',
            ([r['mint'] for r in unresolved.values()],))).fetchall()
        slots={r['mint']:r['verified_slot'] for r in known}
        unresolved={k:r for k,r in unresolved.items() if slots.get(r['mint'],r['slot']+1)>r['slot']}
    after['unproved_receipts']=list(unresolved.values());after['legacy_unproved']=legacy
    after['unproved']=legacy+len(unresolved)
    await conn.execute('''INSERT INTO provider_cursor(source,cursor,details) VALUES(%s,%s,%s)
        ON CONFLICT(source) DO UPDATE SET cursor=excluded.cursor,details=excluded.details,updated_at=now()''',
        (SOURCE,p['cursor'],Jsonb(after)))
    # Only a fully traversed, readable and unambiguous interval closes a gap.
    if p['completed'] and not after['unproved'] and not after.get('unavailable',0):
        await conn.execute('''UPDATE coverage_gap SET recovered_at=%s,evidence_artifact=%s
            WHERE source='pumpportal' AND recovered_at IS NULL AND ended_at IS NOT NULL
              AND started_at>=%s AND ended_at<=%s''',
            (receipt['received_at'],manifest['id'],p['floor'],p['ceiling']))


async def reconcile_once(settings,pool,rpc,segments,decoder):
    p=settings.policy['capture'];now=datetime.now(timezone.utc)
    async with pool.connection() as conn:
        saved=await (await conn.execute('SELECT * FROM provider_cursor WHERE source=%s',(SOURCE,))).fetchone()
        first=await (await conn.execute('SELECT min(first_seen) AS first FROM market')).fetchone()
    floor=max(now-timedelta(days=p['maximum_pool_age_days']),
        (first['first'] or now)-timedelta(minutes=5))
    cursor=saved['cursor'] if saved else None;state=dict(saved['details']) if saved else {}
    global_state=await rpc.call('getAccountInfo',[GLOBAL,{'encoding':'base64','commitment':'finalized'}])
    authority=decoder.migration_authority(global_state['value'])
    signatures=None;options=None
    if not state.get('pending'):
        options={'limit':p['reconciliation_page_size'],'commitment':'finalized'}
        if cursor:options['until']=cursor
        if state.get('before'):options['before']=state['before']
        signatures=await rpc.call('getSignaturesForAddress',[authority,options])
        if not state.get('target_head'):
            state.update(target_head=signatures[0]['signature'] if signatures else cursor,
                ceiling=datetime.fromtimestamp(signatures[0]['blockTime'],timezone.utc).isoformat()
                    if signatures and signatures[0].get('blockTime') else now.isoformat(),
                unproved=state.get('unproved',0),unavailable=state.get('unavailable',0))
        state['boundary']=len(signatures)<p['reconciliation_page_size'] or any(
            s.get('blockTime') is not None and s['blockTime']<floor.timestamp() for s in signatures)
        state['pending']=[s for s in signatures if s.get('err') is None and
            (s.get('blockTime') is None or s['blockTime']>=floor.timestamp())]
        if signatures:state['before']=signatures[-1]['signature']
    # Reuse changes I/O only: cached and fetched transactions share the same
    # original per-poll work bound, in the original chronological queue order.
    pending=state.get('pending',[])[:min(p['reconciliation_page_size'],p['reconciliation_transactions_per_poll'])]
    cached,cache_refusals=await retained_chain(pool,settings.data_dir,[e['signature'] for e in pending])
    transactions=[];budget_error=None;fetched=0;reused=0
    for entry in pending:
        signature=entry['signature'];original=cached.get(signature)
        if original is None:
            if fetched>=p['reconciliation_transactions_per_poll']:break
            try:
                tx=await rpc.call('getTransaction',[signature,{'encoding':'json',
                    'commitment':'finalized','maxSupportedTransactionVersion':1}])
            except RPCBudgetExceeded as exc:
                if not transactions:raise
                budget_error=exc;break
            fetched+=1
        else:
            tx=original['transaction'];reused+=1
        transactions.append({'signature':signature,'transaction':tx,
            **({'reused_from':{k:v for k,v in original.items() if k!='transaction'}} if original else {})})
        if tx is None:state['unavailable']=state.get('unavailable',0)+1
    state['pending']=state.get('pending',[])[len(transactions):]
    completed=not state['pending'] and state.get('boundary',False)
    ceiling=state.get('ceiling',now.isoformat())
    if completed:
        cursor=state.get('target_head') or cursor
        for key in ('before','target_head','boundary'):state.pop(key,None)
    payload={'authority':authority,'global':global_state,'transactions':transactions,
        'cursor':cursor,'after':state,'completed':completed,'floor':floor.isoformat(),'ceiling':ceiling,
        'signature_page':signatures,'history_options':options,
        'receipt_reuse':{'reused':reused,'fetched':fetched,'refusals':cache_refusals}}
    segments.append(payload,datetime.now(timezone.utc))
    await register(pool,settings.data_dir,segments.seal(),decoder)
    async with pool.connection() as conn:
        published=await (await conn.execute('SELECT details FROM provider_cursor WHERE source=%s',(SOURCE,))).fetchone()
    progress=published['details']
    if progress.get('unproved') or progress.get('unavailable'):
        await issue(pool,'reconciliation_unproved','Discovery reconciliation retains unresolved receipts',
            'Review archived receipts and decoder support. Unreadable or ambiguous intervals remain unaccepted; do not reset their counters without evidence.')
    else:await resolve(pool,'reconciliation_unproved')
    await status(pool,'discovery_reconciliation','observing',
        'Bounded finalized migration history is being reconciled. Missed minute states are not reconstructed.',
        {'pending_receipts':len(state['pending']),'history_page_complete':completed,
         'unavailable':progress.get('unavailable',0),'unproved':progress.get('unproved',0),
         'receipt_reuse':payload['receipt_reuse']})
    if budget_error:raise budget_error


async def reconciliation_loop(settings,pool):
    decoder=Decoder(settings.config_file.parent);rpc=ReadOnlyRPC(settings,pool,category='reconciliation')
    segments=Segments(settings.data_dir,source='helius_reconciliation')
    try:
        for manifest in segments.recover():await register(pool,settings.data_dir,manifest,decoder)
        while True:
            try:
                if shutil.disk_usage(settings.data_dir).free>=settings.policy['collection']['local_disk_floor_bytes']:
                    await reconcile_once(settings,pool,rpc,segments,decoder)
                    await resolve(pool,'discovery_reconciliation')
            except RPCBudgetExceeded as exc:
                await status(pool,'discovery_reconciliation','paused','Background allowance reached; minute sampling has priority.',exc.details)
            except (DatabaseError,PoolTimeout,asyncio.CancelledError):raise
            except Exception as exc:
                if any(segments.directory.glob('*.open')):raise RuntimeError('Retained reconciliation evidence requires crash recovery') from None
                await issue(pool,'discovery_reconciliation','Discovery reconciliation needs attention',
                    'Bounded history scan retries; unverified gaps stay explicit. Error type: '+type(exc).__name__)
            await asyncio.sleep(settings.policy['capture']['reconciliation_poll_seconds'])
    finally:
        manifest=segments.seal()
        if manifest:await register(pool,settings.data_dir,manifest,decoder)
        await rpc.close()
