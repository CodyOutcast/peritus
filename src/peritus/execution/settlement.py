"""Bounded independent chain observation and the existing actual wallet journal.

No key, simulation-as-fill, new state machine or submission authority. Each
observation owns the Sender session fence and resumes original facts after halt.
Final journal completion requires a real complete finalized wallet-source turn.
"""
from datetime import datetime,timezone
import asyncio
import uuid

from psycopg.types.json import Jsonb

from peritus.data.rpc import ReadOnlyRPC,RPCError
from peritus.data.solana import SOL
from peritus.execution import accounts,wallet_receipt,wallet_source,sender_contract
from peritus.execution.wallet_ledger_store import LedgerStore,finality
from peritus.execution.wallet_risk_store import RiskStore,digest
from peritus.execution.sender import Sender
from peritus.execution.signing import SigningStore
from peritus.research.files import canonical

CONTRACT='actual_wallet_receipt_v2'
MAX_CALLS=6
MAX_BYTES=4*1024**2


def clock():return datetime.now(timezone.utc).isoformat()
def event(identity,name):return uuid.uuid5(identity,name)


def economy(receipt):return {k:v for k,v in receipt.items() if k not in ('version','raw_result_hash')}


def effects(intent,receipt,block,observed_at):
    """Original observed wallet deltas; expected amounts never supply a fill."""
    delta={}
    for row in receipt['tokens']:
        for sign,side in ((-1,'before'),(1,'after')):
            token=row[side]
            if token and token['owner']==intent['wallet']:
                delta[token['mint']]=delta.get(token['mint'],0)+sign*int(token['amount'])
    base=delta.get(intent['mint'],0)
    tip=sender_contract.receipt_tip(receipt,intent['wallet'])
    payer=next(row for row in receipt['accounts'] if row['address']==intent['wallet'])
    native=int(payer['after'])-int(payer['before']);locked=0
    for row in receipt['tokens']:
        for sign,side,field in ((-1,'before','pre_lamports'),(1,'after','post_lamports')):
            token=row[side]
            if token and token['owner']==intent['wallet']:
                lamports=int(row[field]);native+=sign*lamports
                locked+=sign*(lamports-int(token['amount']) if token['mint']==SOL else lamports)
    gross=native+int(receipt['fee_lamports'])+tip
    source,target=(-gross,base) if intent['side']=='buy' else (-base,gross)
    # Directional u64 fields are zero when no positive input/output occurred.
    # Opposite movements remain exact in postings/the wallet and latch the
    # existing side/input/minimum discrepancies instead of discarding expense.
    return {'signatureBase64':receipt['signature_base64'],'slot':receipt['slot'],'blockHash':digest(block),
        'observedAt':accounts.stamp(observed_at).isoformat(timespec='milliseconds').replace('+00:00','Z'),
        'snapshotHash':digest(receipt),'inputUnits':str(max(0,source)),'outputUnits':str(max(0,target)),
        'networkLamports':receipt['fee_lamports'],'rentLamports':str(max(0,locked)),'tipLamports':str(tip),
        'postings':[row|{'account':'observed:'+digest(row['account'])} for row in receipt['postings']]}


class Settlement:
    def __init__(self,settings,node):
        self.settings=settings;self.sender=Sender(settings,node);self.journal=self.sender.journal
        self.wallet=settings.trading_wallet_address;self.ledger=LedgerStore(settings.database_dsn);self.risks=RiskStore(settings.database_dsn)

    def guards(self,conn):
        self.sender.guards(conn)
        count=conn.execute("""SELECT count(*) AS n FROM pg_trigger WHERE tgrelid='execution_chain_observation'::regclass
            AND tgname IN ('execution_chain_observation_permanent','execution_chain_observation_guard')
            AND NOT tgisinternal AND tgenabled IN ('O','A')""").fetchone()['n']
        if count!=2:raise ValueError('settlement_original_observation_guards_required')

    def cached(self,conn,row):
        if (canonical(row['packet']).decode()!=row['canonical_packet'] or digest(row['packet'])!=row['packet_hash']
            or not conn.execute('SELECT execution_chain_observation_valid(o) AS value FROM execution_chain_observation o WHERE id=%s',
                (row['id'],)).fetchone()['value']):raise ValueError('settlement_original_observation_changed')
        raw=row['packet'].get('transaction')
        if raw is not None and row['packet'].get('receipt') is not None:
            parsed=wallet_receipt.normalize(raw,contract=CONTRACT)
            if parsed!=row['packet']['receipt']:raise ValueError('settlement_original_receipt_changed')
        root=self.sender.root(conn,row['intent_id'],self.wallet)
        self.journal.evaluate(conn,root)
        signed=conn.execute('SELECT * FROM execution_signing WHERE event_id=%s',(row['signing_event_id'],)).fetchone()
        SigningStore.cached(conn,signed)
        if row['action']=='expired':
            command=conn.execute('SELECT payload FROM execution_journal WHERE id=%s',(row['journal_event_id'],)).fetchone()['payload']
            expected=self.expiry_proof(conn,root,signed,row['packet'],row['reconciliation_event_id'],accounts.stamp(command['at']))
            if command['command']!={'kind':'expired_unlanded','proof':expected}:
                raise ValueError('settlement_original_expiry_proof_changed')
        elif row['action']!='waiting':
            original=self.ledger.original(conn,row['receipt_id'],self.wallet)
            if row['action']=='rolled_back':
                block=row['packet']['canonical_previous_block']
                accounts.public_key(block['blockhash']);accounts.public_key(block['previousBlockhash'])
                accounts.integer(block['parentSlot'],0,original['slot']-1)
                if (block['blockhash']==original['block_hash'] or not isinstance(block.get('signatures'),list)
                    or len(block['signatures'])>32768 or len(set(block['signatures']))!=len(block['signatures'])):
                    raise ValueError('settlement_original_canonical_fork_required')
            elif economy(original['receipt'])!=economy(row['packet']['receipt']):
                raise ValueError('settlement_original_economic_receipt_changed')
            if row['journal_event_id'] is not None:
                command=conn.execute('SELECT payload FROM execution_journal WHERE id=%s',(row['journal_event_id'],)).fetchone()['payload']['command']
                if row['action']=='confirmed' and command['effects']!=effects(root['intent'],original['receipt'],original['block_hash'],row['packet']['observed_at']):
                    raise ValueError('settlement_original_effects_changed')
                if row['action'] in ('finalized','failed'):
                    e=conn.execute('SELECT state FROM execution_wallet_event WHERE id=%s',(row['reconciliation_event_id'],)).fetchone()
                    field='walletSnapshotHash' if row['action']=='failed' else 'finalizedSnapshotHash'
                    if command[field]!=e['state']['reconciled']['proof_hash']:raise ValueError('settlement_original_final_snapshot_changed')
        result={'observation_id':str(row['id']),'state':row['action'],'receipt_id':str(row['receipt_id']) if row['receipt_id'] else None,
            'trading_authorized':False,'submission_authorized':False}
        status=(row['packet'].get('status_response') or {}).get('value') or [None]
        if row['action'] in ('confirmed','failure_pending') and isinstance(status[0],dict) and status[0].get('confirmationStatus')=='finalized':
            result['reconciliation_pending']=True
        return result

    def expiry_proof(self,conn,root,signed,packet,wallet_event_id,at,*,current=False):
        """Derive absence from original reads and a continuous reconciled history.

        The RPC owner-index/history trust model is unchanged. A null response
        alone cannot prove nonlanding; every original wallet interval since
        signing must be retained, complete and free of the original signature.
        """
        from solders.signature import Signature
        import base64,json
        original=conn.execute('SELECT payload FROM execution_journal WHERE id=%s',(signed['event_id'],)).fetchone()['payload']
        wire=original['command']['wire'];candidate=original['projection']['candidate']
        signature=str(Signature.from_bytes(base64.b64decode(wire['signatureBase64'],validate=True)))
        first=conn.execute('SELECT * FROM execution_wallet_event WHERE wallet=%s AND event_hash=%s',
            (self.wallet,signed['evidence']['wallet_head_hash'])).fetchone()
        last=conn.execute('SELECT * FROM execution_wallet_event WHERE wallet=%s AND id=%s',(self.wallet,wallet_event_id)).fetchone()
        ledger,state=self.ledger.load(conn,self.wallet)
        if (first is None or last is None or first['command']['kind']!='reconcile' or last['command']['kind']!='reconcile'
            or first['sequence']>=last['sequence'] or not last['state']['history_complete']
            or last['state']['reconciliation_required'] or last['state']['pending']
            or (current and ledger['head_hash']!=last['event_hash'])):
            raise ValueError('settlement_expiry_original_complete_wallet_required')
        source=json.loads(last['command']['canonical_proof']);end=last['state']['reconciled'];x=packet['expiry']
        height=accounts.integer(x['height_before'],1,2**53-1)
        bank_height=accounts.integer(source['core']['block']['blockHeight'],height,2**53-1)
        accounts.integer(x['height_after'],bank_height,2**53-1)
        if (packet['version'] not in ('original_chain_expiry_v1','original_chain_expiry_v2') or packet['signature']!=signature
            or packet['genesis_hash']!=accounts.GENESIS or packet['transaction'] is not None or x['transaction_after'] is not None
            or not accounts.stamp(packet['started_at'])<=accounts.stamp(x['height_checked_at'])<=accounts.stamp(source['started_at'])
                <=accounts.stamp(source['observed_at'])<=accounts.stamp(packet['observed_at'])<=at
            or not 0<height-candidate['lastValidBlockHeight']
            or not 0<=(at-accounts.stamp(end['observed_at'])).total_seconds()<=5):
            raise ValueError('settlement_expiry_source_order_height_or_freshness')
        for response,floor in ((packet['status_response'],first['state']['reconciled']['to_slot']),
            (x['status_after'],end['to_slot'])):
            if response['value']!=[None]:raise ValueError('settlement_expiry_original_signature_not_absent')
            accounts.integer(response['context']['slot'],floor,2**53-1)
        if (current or packet['version']=='original_chain_expiry_v2') and (bank_height>end['to_slot']
            or x['height_after']>x['status_after']['context']['slot']):
            raise ValueError('settlement_expiry_height_exceeds_original_slot')
        covered=first['state']['reconciled']['to_slot']
        with conn.cursor(name='expiry_original_wallet_intervals') as history:
            history.execute('''SELECT * FROM execution_wallet_event WHERE wallet=%s AND sequence>%s AND sequence<=%s
                AND command->>'kind'='reconcile' AND state->'history_complete'='true'::jsonb ORDER BY sequence''',
                (self.wallet,first['sequence'],last['sequence']))
            while rows:=history.fetchmany(64):
                for row in rows:
                    proof=json.loads(row['command']['canonical_proof']);report=row['result']['reconciliation']
                    if not report['complete'] or report['from_slot']!=covered:raise ValueError('settlement_expiry_history_gap')
                    if any(item['signature']==signature for pages in proof['history'].values() for page in pages for item in page['rows']):
                        raise ValueError('settlement_expiry_original_signature_in_wallet_history')
                    covered=report['to_slot']
        if covered!=end['to_slot'] or any(row['signature']==signature for row in self.ledger.active(conn,self.wallet,last['sequence'])):
            raise ValueError('settlement_expiry_original_effects_or_history_gap')
        return {'signatureBase64':wire['signatureBase64'],'finalizedBlockHeight':height,'historySearched':True,
            'signatureAbsent':True,'transactionAbsent':True,'walletSnapshotHash':end['proof_hash'],'snapshotComplete':True,
            'snapshotSlot':end['to_slot'],'observedAt':accounts.stamp(end['observed_at']).isoformat(timespec='milliseconds').replace('+00:00','Z')}

    async def expire(self,pool,intent_id,observation_id,*,client=None):
        """Keyless definitive-expiry observation; no replacement or fresh quote."""
        identity=uuid.UUID(str(intent_id));observation=uuid.UUID(str(observation_id));wallet=self.wallet
        with self.sender.session(wallet) as guard:
            with self.risks.transaction(wallet) as conn:
                self.guards(conn);self.sender.recover(conn,identity,wallet)
                old=conn.execute('SELECT * FROM execution_chain_observation WHERE id=%s',(observation,)).fetchone()
                if old:
                    if old['intent_id']!=identity:raise ValueError('settlement_observation_identity_reused')
                    return self.cached(conn,old)
                root=self.sender.root(conn,identity,wallet);history=self.journal.evaluate(conn,root);p=history['projection']
                if p['phase'] not in ('signed','unresolved'):raise ValueError('settlement_expiry_unresolved_original_required')
                signed=conn.execute('SELECT * FROM execution_signing WHERE intent_id=%s AND attempt=%s',(identity,p['attempt'])).fetchone()
                if signed is None:raise ValueError('settlement_original_signing_required')
                SigningStore.cached(conn,signed)
                first=conn.execute('SELECT state FROM execution_wallet_event WHERE wallet=%s AND event_hash=%s',
                    (wallet,signed['evidence']['wallet_head_hash'])).fetchone()
                if first is None:raise ValueError('settlement_expiry_original_signing_wallet_required')
                floor=first['state']['reconciled']['to_slot']
            packet={'version':'original_chain_observation_v1','signature':history['verified']['signatureBase58'],
                'started_at':clock(),'observed_at':None,'genesis_hash':None,'status_response':None,'transaction':None,
                'receipt':None,'block':None,'error_code':None,'expiry':{},'trading_authorized':False,'submission_authorized':False}
            rpc=ReadOnlyRPC(self.settings,pool,client,category='execution',maximum_response_bytes=2*1024**2);calls=0
            async def call(method,params):
                nonlocal calls
                if calls>=7:raise ValueError('settlement_expiry_rpc_turn_bound')
                guard.execute('SELECT 1');calls+=1
                return await rpc.call(method,params)
            source=None
            try:
                async with asyncio.timeout(80):
                    packet['genesis_hash']=await call('getGenesisHash',[])
                    if packet['genesis_hash']!=accounts.GENESIS:raise ValueError('settlement_genesis')
                    height=await call('getBlockHeight',[{'commitment':'finalized','minContextSlot':floor}])
                    packet['expiry']={'height_before':height,'height_checked_at':clock()}
                    accounts.integer(height,p['candidate']['lastValidBlockHeight']+1,2**53-1)
                    params=[[packet['signature']],{'searchTransactionHistory':True}]
                    response=await call('getSignatureStatuses',params);packet['status_response']=response
                    if response['value']!=[None]:raise ValueError('settlement_expiry_original_signature_not_absent')
                    accounts.integer(response['context']['slot'],floor,2**53-1)
                    tx_params=[packet['signature'],{'encoding':'base64','commitment':'finalized','maxSupportedTransactionVersion':0}]
                    packet['transaction']=await call('getTransaction',tx_params)
                    if packet['transaction'] is not None:raise ValueError('settlement_expiry_original_transaction_not_absent')
                    source=await wallet_source.run(pool,self.settings,wallet,client=client)
                    if source['state']!='reconciled':raise ValueError('settlement_expiry_complete_wallet_required')
                    slot=source['report']['to_slot']
                    packet['expiry']['height_after']=await call('getBlockHeight',[{'commitment':'finalized','minContextSlot':slot}])
                    packet['expiry']['status_after']=await call('getSignatureStatuses',params)
                    packet['expiry']['transaction_after']=await call('getTransaction',tx_params)
                    packet['observed_at']=clock();packet['version']='original_chain_expiry_v2'
                    with self.risks.transaction(wallet) as conn:
                        root=self.sender.root(conn,identity,wallet);now=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at']
                        current=self.journal.evaluate(conn,root)['projection']
                        if current['attempt']!=signed['attempt']:raise ValueError('settlement_expiry_original_attempt_changed')
                        proof=self.expiry_proof(conn,root,signed,packet,source['event_id'],now,current=True)
                        jid=event(observation,'expired');self.journal.append(conn,root,jid,{'kind':'expired_unlanded','proof':proof})
                        self.risks.record_journal_in_transaction(conn,wallet,jid)
                        self.risks.record_wallet_in_transaction(conn,wallet,event(observation,'risk-wallet'),source['event_id'])
                        return self.record(conn,observation,root,signed,packet,'expired',journal_event=jid,reconciliation_event=source['event_id'])
            except (RPCError,ValueError,KeyError,TypeError,IndexError,TimeoutError):
                packet['version']='original_chain_observation_v1';packet['observed_at']=clock()
                packet['error_code']='expiry_source_unavailable_or_inconsistent'
                with self.risks.transaction(wallet) as conn:
                    root=self.sender.root(conn,identity,wallet)
                    return self.record(conn,observation,root,signed,packet,'waiting',
                        reconciliation_event=source.get('event_id') if source else None)
            finally:await rpc.close()

    def record(self,conn,identity,root,signed,packet,action,*,receipt_id=None,wallet_event=None,journal_event=None,
        finality_event=None,reconciliation_event=None):
        row=conn.execute('''INSERT INTO execution_chain_observation(id,intent_id,signing_event_id,packet,canonical_packet,packet_hash,
            action,receipt_id,wallet_event_id,journal_event_id,finality_event_id,reconciliation_event_id)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
            (identity,root['id'],signed['event_id'],Jsonb(packet),canonical(packet).decode(),digest(packet),action,
                receipt_id,wallet_event,journal_event,finality_event,reconciliation_event)).fetchone()
        return self.cached(conn,row)

    @staticmethod
    def inclusion(block,receipt):
        if not isinstance(block,dict):raise ValueError('settlement_block_unavailable')
        accounts.public_key(block['blockhash']);accounts.public_key(block['previousBlockhash'])
        accounts.integer(block['parentSlot'],0,receipt['slot']-1)
        rows=block['signatures']
        if not isinstance(rows,list) or len(rows)>32768 or len(set(rows))!=len(rows) or rows.count(receipt['signature'])!=1:
            raise ValueError('settlement_original_block_inclusion')
        return rows.index(receipt['signature'])

    async def observe(self,pool,intent_id,observation_id,*,client=None):
        identity=uuid.UUID(str(intent_id));observation=uuid.UUID(str(observation_id));wallet=self.wallet
        with self.sender.session(wallet) as guard:
            resume=None
            with self.risks.transaction(wallet) as conn:
                self.guards(conn);self.sender.recover(conn,identity,wallet)
                old=conn.execute('SELECT * FROM execution_chain_observation WHERE id=%s',(observation,)).fetchone()
                if old:
                    if old['intent_id']!=identity:raise ValueError('settlement_observation_identity_reused')
                    complete=conn.execute('SELECT * FROM execution_chain_observation WHERE id=%s',(event(observation,'complete'),)).fetchone()
                    result=self.cached(conn,complete or old)
                    if complete or not result.get('reconciliation_pending'):return result
                    resume=old
                root=self.sender.root(conn,identity,wallet);history=self.journal.evaluate(conn,root);p=history['projection']
                signed=conn.execute('SELECT * FROM execution_signing WHERE intent_id=%s AND attempt=%s',(identity,p['attempt'])).fetchone()
                if signed is None:raise ValueError('settlement_original_signing_required')
                SigningStore.cached(conn,signed)
                if p['phase'] not in ('signed','unresolved','confirmed'):raise ValueError('settlement_active_signed_attempt_required')
                prior=conn.execute('''SELECT o.*,r.block_hash,r.slot FROM execution_chain_observation o
                    JOIN execution_wallet_receipt r ON r.id=o.receipt_id WHERE o.signing_event_id=%s
                    AND o.action IN ('confirmed','failure_pending') ORDER BY o.created_at DESC LIMIT 1''',(signed['event_id'],)).fetchone()
            if resume is not None:
                return await self.reconcile(pool,identity,observation,signed,resume['packet'],result,client=client)
            packet={'version':'original_chain_observation_v1','signature':history['verified']['signatureBase58'],
                'started_at':clock(),'observed_at':None,'genesis_hash':None,'status_response':None,
                'transaction':None,'receipt':None,'block':None,'canonical_previous_block':None,'error_code':None,
                'trading_authorized':False,'submission_authorized':False}
            rpc=ReadOnlyRPC(self.settings,pool,client,category='execution',maximum_response_bytes=2*1024**2);calls=0
            async def call(method,params):
                nonlocal calls
                if calls>=MAX_CALLS:raise ValueError('settlement_rpc_turn_bound')
                guard.execute('SELECT 1');calls+=1
                return await rpc.call(method,params)
            try:
                async with asyncio.timeout(20):
                    packet['genesis_hash']=await call('getGenesisHash',[])
                    if packet['genesis_hash']!=accounts.GENESIS:raise ValueError('settlement_genesis')
                    response=await call('getSignatureStatuses',[[packet['signature']],{'searchTransactionHistory':True}])
                    packet['status_response']=response;accounts.integer(response['context']['slot'],1,2**53-1)
                    if not isinstance(response['value'],list) or len(response['value'])!=1:raise ValueError('settlement_status_arity')
                    status=response['value'][0]
                    if prior and p['phase']=='confirmed':
                        old_block=await call('getBlock',[prior['slot'],{'commitment':'finalized','transactionDetails':'signatures',
                            'maxSupportedTransactionVersion':0,'rewards':False}])
                        if old_block is not None:
                            accounts.public_key(old_block['blockhash']);accounts.public_key(old_block['previousBlockhash'])
                            accounts.integer(old_block['parentSlot'],0,prior['slot']-1)
                            packet['canonical_previous_block']=old_block
                            if old_block['blockhash']!=prior['block_hash']:
                                packet['observed_at']=clock()
                                return self.rollback(identity,observation,signed,packet,prior)
                    if not isinstance(status,dict) or 'err' not in status or status.get('confirmationStatus') not in ('confirmed','finalized'):
                        raise ValueError('settlement_confirmation_unavailable')
                    accounts.integer(status['slot'],1,response['context']['slot'])
                    commitment=status['confirmationStatus']
                    raw=await call('getTransaction',[packet['signature'],{'encoding':'base64','commitment':commitment,'maxSupportedTransactionVersion':0}])
                    packet['transaction']=raw
                    if raw is None:raise ValueError('settlement_transaction_unavailable')
                    receipt=wallet_receipt.normalize(raw,contract=CONTRACT);packet['receipt']=receipt
                    if (receipt['signature']!=packet['signature'] or receipt['wire_hash']!=history['projection']['wire']['wireHash']
                        or receipt['slot']!=status['slot'] or (receipt['error_hash'] or digest(None))!=digest(status.get('err'))):
                        raise ValueError('settlement_original_transaction_status_binding')
                    packet['block']=await call('getBlock',[receipt['slot'],{'commitment':commitment,'transactionDetails':'signatures',
                        'maxSupportedTransactionVersion':0,'rewards':False}])
                    index=self.inclusion(packet['block'],receipt)
                    packet['observed_at']=clock()
            except (RPCError,ValueError,KeyError,TypeError,IndexError,TimeoutError):
                packet['error_code']='chain_source_unavailable_or_inconsistent';packet['observed_at']=clock()
                with self.risks.transaction(wallet) as conn:
                    root=self.sender.root(conn,identity,wallet)
                    return self.record(conn,observation,root,signed,packet,'waiting')
            finally:await rpc.close()
            if len(canonical(packet))>MAX_BYTES:raise ValueError('settlement_packet_bound')
            result=self.apply(identity,observation,signed,packet,index)
            if packet['status_response']['value'][0]['confirmationStatus']!='finalized' or result['state']=='waiting':return result
            return await self.reconcile(pool,identity,observation,signed,packet,result,client=client)

    async def reconcile(self,pool,identity,observation,signed,packet,result,*,client=None):
        # A retry reuses immutable chain facts and obtains a fresh full bank,
        # index and history. It never repeats a fill or trusts a complete flag.
        source=await wallet_source.run(pool,self.settings,self.wallet,client=client)
        if source['state']!='reconciled':return result|{'reconciliation_pending':True}
        return self.complete(identity,event(observation,'complete'),signed,packet,source)

    def apply(self,identity,observation,signed,packet,index):
        wallet=self.wallet;parsed=packet['receipt'];block=packet['block'];status=packet['status_response']['value'][0]
        with self.risks.transaction(wallet) as conn:
            root=self.sender.root(conn,identity,wallet);p=self.journal.evaluate(conn,root)['projection']
            known=conn.execute('SELECT * FROM execution_wallet_receipt WHERE wallet=%s AND signature=%s AND block_hash=%s',
                (wallet,packet['signature'],block['blockhash'])).fetchone()
            receipt_id=str(known['id']) if known else self.ledger.retain_in_transaction(conn,wallet,packet['transaction'],block['blockhash'],index,receipt_contract=CONTRACT)
            retained=self.ledger.original(conn,uuid.UUID(receipt_id),wallet)
            if economy(retained['receipt'])!=economy(parsed):raise ValueError('settlement_original_economic_receipt_changed')
            existing=conn.execute("SELECT * FROM execution_wallet_event WHERE wallet=%s AND command->>'receipt_id'=%s AND command->>'kind'='apply' AND result->'applied'='true'::jsonb",
                (wallet,receipt_id)).fetchone()
            applied=existing or self.ledger.append_in_transaction(conn,wallet,event(observation,'apply'),{'kind':'apply','receipt_id':receipt_id})
            if not applied['result']['applied']:
                return self.record(conn,observation,root,signed,packet,'waiting',receipt_id=receipt_id)
            apply_id=existing['id'] if existing else applied['event_id'];journal_id=None;final_id=None
            projection=p
            if not parsed['failed'] and p['phase'] in ('signed','unresolved'):
                journal_id=event(observation,'confirmed')
                projection=self.journal.append(conn,root,journal_id,{'kind':'confirmed','effects':effects(root['intent'],retained['receipt'],block['blockhash'],packet['observed_at'])})
            from peritus.execution.wallet_reconciliation import TRANSIENT
            if projection['discrepancies'] or any(code not in TRANSIENT for code in applied['state']['issues']):
                risk_root,risk_state=self.risks.load(conn,wallet)
                if 'effect_discrepancy' not in risk_state['latched_reasons']:
                    self.risks.write(conn,risk_root,risk_state,event(observation,'effect-stop'),
                        {'kind':'invalidate','reason':'effect_discrepancy','evidence_hash':digest(packet)})
            if status['confirmationStatus']=='finalized':
                proof={'slot':parsed['slot'],'block':block,'status_response':packet['status_response']}
                finality(proof,parsed,block['blockhash'],index)
                old=conn.execute("SELECT id FROM execution_wallet_event WHERE wallet=%s AND command->>'receipt_id'=%s AND command->>'kind'='finalize'",(wallet,receipt_id)).fetchone()
                if old:final_id=old['id']
                else:
                    final_id=event(observation,'finality')
                    self.ledger.append_in_transaction(conn,wallet,final_id,{'kind':'finalize','receipt_id':receipt_id,'proof':proof})
            return self.record(conn,observation,root,signed,packet,'failure_pending' if parsed['failed'] else 'confirmed',
                receipt_id=receipt_id,wallet_event=apply_id,journal_event=journal_id,finality_event=final_id)

    def complete(self,identity,observation,signed,packet,source):
        wallet=self.wallet
        with self.risks.transaction(wallet) as conn:
            root=self.sender.root(conn,identity,wallet);p=self.journal.evaluate(conn,root)['projection']
            ledger,state=self.ledger.load(conn,wallet)
            e=conn.execute('SELECT * FROM execution_wallet_event WHERE id=%s AND wallet=%s',(source['event_id'],wallet)).fetchone()
            if (e is None or e['event_hash']!=ledger['head_hash'] or not state['history_complete'] or state['pending']
                or state['reconciliation_required']):raise ValueError('settlement_original_complete_wallet_required')
            retained=conn.execute('SELECT * FROM execution_wallet_receipt WHERE wallet=%s AND signature=%s AND block_hash=%s',
                (wallet,packet['signature'],packet['block']['blockhash'])).fetchone()
            if retained is None:raise ValueError('settlement_original_receipt_required')
            receipt=self.ledger.original(conn,retained['id'],wallet);jid=event(observation,'terminal')
            command=({'kind':'chain_failed','signatureBase64':receipt['receipt']['signature_base64'],'finalized':True,
                'errorHash':receipt['receipt']['error_hash'],'walletSnapshotHash':state['reconciled']['proof_hash']}
                if receipt['receipt']['failed'] else {'kind':'finalized','signatureBase64':receipt['receipt']['signature_base64'],
                    'blockHash':digest(receipt['block_hash']),'slot':receipt['slot'],'finalizedSnapshotHash':state['reconciled']['proof_hash']})
            self.journal.append(conn,root,jid,command)
            self.risks.record_journal_in_transaction(conn,wallet,jid)
            self.risks.record_wallet_in_transaction(conn,wallet,event(observation,'risk-wallet'),source['event_id'])
            result=self.record(conn,observation,root,signed,packet,'failed' if receipt['receipt']['failed'] else 'finalized',
                receipt_id=retained['id'],journal_event=jid,reconciliation_event=e['id'])
        return result

    def rollback(self,identity,observation,signed,packet,prior):
        with self.risks.transaction(self.wallet) as conn:
            root=self.sender.root(conn,identity,self.wallet);p=self.journal.evaluate(conn,root)['projection']
            if p['phase']!='confirmed':raise ValueError('settlement_original_confirmed_rollback_required')
            rid=str(prior['receipt_id']);wid=event(observation,'rollback');jid=event(observation,'journal-rollback')
            self.ledger.append_in_transaction(conn,self.wallet,wid,{'kind':'rollback','receipt_id':rid})
            self.journal.append(conn,root,jid,{'kind':'rolled_back','signatureBase64':p['wire']['signatureBase64'],
                'originalEffectsHash':digest(p['effects']),'reversal':[row|{'delta':str(-int(row['delta']))} for row in p['effects']['postings']],
                'evidenceHash':digest(packet)})
            return self.record(conn,observation,root,signed,packet,'rolled_back',receipt_id=rid,wallet_event=wid,journal_event=jid)
