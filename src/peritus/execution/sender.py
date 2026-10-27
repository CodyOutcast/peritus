"""Original-byte SWQOS-only submission, durably reserved before network I/O.

Never reads a key or treats a send response as confirmation. One session fence
owns recovery and each HTTP call. Authority locks stay held during I/O after a
committed request; unknown/lost replies never authorize a differently signed send.
No CLI/service is installed by this module.
"""
import asyncio
from contextlib import contextmanager
from datetime import datetime,timezone
import hashlib
import json
import math
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from peritus.execution import accounts,sender_contract,signing
from peritus.execution.journal_bridge import JournalBridge
from peritus.execution.wallet_risk_store import RiskStore,digest
from peritus.execution.simulation import SimulationRPC
from peritus.execution.jupiter import unique_object,invalid_constant,retry_after
from peritus.research.files import canonical


class SenderError(ValueError):pass


class Sender:
    def __init__(self,settings,node):
        self.settings=settings;self.journal=JournalBridge(settings,node)

    @staticmethod
    def root(conn,identity,wallet):
        row=conn.execute('SELECT * FROM execution_intent WHERE id=%s FOR UPDATE',(identity,)).fetchone()
        if row is None or row['wallet']!=wallet:raise SenderError('sender_original_configured_intent_required')
        return row

    @staticmethod
    def guards(conn):
        signing.check_guards(conn)
        intact=conn.execute('''SELECT count(*) AS n FROM pg_trigger WHERE tgrelid='execution_sender_attempt'::regclass
            AND tgname IN ('execution_sender_attempt_permanent','execution_sender_attempt_guard')
            AND NOT tgisinternal AND tgenabled IN ('O','A')''').fetchone()['n']
        index=conn.execute("SELECT indisvalid AND indisready AND indisunique AS ok FROM pg_index WHERE indexrelid='execution_sender_attempt_intent_id_attempt_send_key'::regclass").fetchone()
        atomic=conn.execute("SELECT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='execution_journal'::regclass AND tgname='execution_sender_settlement_guard' AND NOT tgisinternal AND tgenabled IN ('O','A')) AS ok").fetchone()['ok']
        if intact!=2 or not index or not index['ok'] or not atomic:raise SenderError('sender_original_guards_required')

    @staticmethod
    def result(row):
        return {'event_id':str(row['event_id']),'state':row['state'],'request_hash':row['request_hash'],
            'submission_authorized':False,'trading_authorized':False}

    @staticmethod
    def original(conn,row):
        valid=conn.execute('SELECT execution_sender_attempt_valid(a) AS value FROM execution_sender_attempt a WHERE event_id=%s',
            (row['event_id'],)).fetchone()
        if not valid or valid['value'] is not True:raise SenderError('sender_original_request_or_outcome_changed')
        receipt=conn.execute('SELECT * FROM execution_signing WHERE event_id=%s',(row['signing_event_id'],)).fetchone()
        signing.SigningStore.cached(conn,receipt)
        return row

    def admit(self,conn,root,final_id):
        # These calls precede a new marker. Preserve independently observed risk
        # latches/earlier recovery even when financial admission refuses, exactly
        # as the signer does. No failed provider or partial marker is committed.
        try:return signing.current_originals(self.settings,conn,root,final_id,scratch='execution/source')
        except ValueError:
            conn.commit()
            raise

    def finish(self,conn,row,outcome,*,status=None,response_hash=None,error=None,retry_seconds=0):
        self.original(conn,row)
        root=self.root(conn,row['intent_id'],self.settings.trading_wallet_address)
        signed=conn.execute('SELECT payload FROM execution_journal WHERE id=%s',(row['signing_event_id'],)).fetchone()['payload']['command']['wire']
        event=uuid.uuid5(row['event_id'],'sender-result')
        self.journal.append(conn,root,event,{'kind':'submission_result','outcome':outcome,
            'wireHash':signed['wireHash'],'signatureBase64':signed['signatureBase64']})
        return conn.execute('''UPDATE execution_sender_attempt SET state=%s,result_event_id=%s,
            http_status=%s,response_hash=%s,error_code=%s,retry_after_seconds=%s WHERE event_id=%s RETURNING *''',
            (outcome,event,status,response_hash,error,retry_seconds,row['event_id'])).fetchone()

    def recover(self,conn,identity,wallet):
        self.root(conn,identity,wallet)
        pending=conn.execute("SELECT * FROM execution_sender_attempt WHERE intent_id=%s AND state='reserved' ORDER BY started_at,event_id FOR UPDATE",(identity,)).fetchall()
        for row in pending:self.finish(conn,row,'unknown',error='interrupted')

    async def exchange(self,client,row,signature):
        """One bounded HTTP attempt, no redirects/retries or provider text leaks."""
        status=None;raw=bytearray();wait=0
        try:
            remaining=(row['call_deadline']-datetime.now(timezone.utc)).total_seconds()
            if remaining<=0:raise TimeoutError()
            async with asyncio.timeout(min(2,remaining)):
                async with client.stream('POST',sender_contract.ENDPOINT,json=row['request'],
                    headers={'Accept-Encoding':'identity'},follow_redirects=False,timeout=2) as response:
                    status=response.status_code
                    delay=retry_after(response.headers.get('Retry-After'),datetime.now(timezone.utc))
                    wait=math.ceil(delay) if delay is not None and 0<=delay<=86400 else 0
                    if status!=200:return 'unknown',status,None,'sender_http_unavailable',wait
                    if response.headers.get('Content-Encoding','identity')!='identity':raise ValueError()
                    length=response.headers.get('Content-Length')
                    if length is not None and (not length.isascii() or not length.isdecimal() or int(length)>8192):raise ValueError()
                    async for chunk in response.aiter_bytes():
                        if len(raw)+len(chunk)>8192:raise ValueError()
                        raw.extend(chunk)
                    if length is not None and len(raw)!=int(length):raise ValueError()
            h=hashlib.sha256(raw).hexdigest()
            body=json.loads(raw,object_pairs_hook=unique_object,parse_constant=invalid_constant)
            if not isinstance(body,dict) or body.get('jsonrpc')!='2.0' or body.get('id')!=str(row['event_id']):raise ValueError()
            if set(body)=={'jsonrpc','id','result'} and body['result']==signature:return 'accepted',status,h,None,0
            if set(body)=={'jsonrpc','id','error'} and isinstance(body['error'],dict):return 'rejected',status,h,'sender_rpc_rejected',wait
            raise ValueError()
        except (ValueError,TypeError,RecursionError,httpx.HTTPError,TimeoutError):
            return 'unknown',status,hashlib.sha256(raw).hexdigest() if raw else None,'sender_response_unproven',wait

    @contextmanager
    def session(self,wallet):
        with psycopg.connect(self.settings.database_dsn,row_factory=dict_row,autocommit=True,connect_timeout=3) as guard:
            locked=guard.execute('SELECT pg_try_advisory_lock(71933551,hashtext(%s)) AS value',(wallet,)).fetchone()['value']
            if not locked:raise SenderError('sender_wallet_busy')
            try:yield guard
            finally:
                # A closed client socket does not acknowledge server lock
                # release. Explicitly unlock after network unwinding so an
                # immediate post-cancellation recovery need not race teardown.
                if not guard.closed:
                    try:guard.execute('SELECT pg_advisory_unlock(71933551,hashtext(%s))',(wallet,))
                    except psycopg.Error:pass # Closing a lost session is the remaining release path.

    async def send(self,pool,intent_id,event_id,*,client=None):
        identity=uuid.UUID(str(intent_id));event=uuid.UUID(str(event_id));wallet=self.settings.trading_wallet_address
        risks=RiskStore(self.settings.database_dsn)
        # Separate namespace from the shared financial transaction fence. Closing
        # this exact session is the only release; a live call is never abandoned.
        with self.session(wallet) as guard:
            with risks.transaction(wallet) as conn:
                self.guards(conn)
                self.recover(conn,identity,wallet)
                old=conn.execute('SELECT * FROM execution_sender_attempt WHERE event_id=%s',(event,)).fetchone()
                if old:
                    if old['intent_id']!=identity:raise SenderError('sender_event_identity_reused')
                    self.journal.evaluate(conn,self.root(conn,identity,wallet))
                    return self.result(self.original(conn,old))
                root=self.root(conn,identity,wallet)
                if root['phase'] not in ('signed','unresolved'):raise SenderError('sender_original_signed_intent_required')
                prior=conn.execute("SELECT max(greatest(started_at+interval '1 second',coalesce(retry_at,started_at))) AS at FROM execution_sender_attempt").fetchone()['at']
                at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at']
                if prior is not None and at<prior:raise SenderError('sender_interval_or_backoff_not_due')
                # Refuse before any provider read when original admission fails.
                history=self.journal.evaluate(conn,root);projection=history['projection']
                if projection['sends']>=3:raise SenderError('sender_identical_send_limit')
                receipt=conn.execute('SELECT * FROM execution_signing WHERE intent_id=%s AND attempt=%s',
                    (identity,projection['attempt'])).fetchone()
                if receipt is None:raise SenderError('sender_original_signing_receipt_required')
                signing.SigningStore.cached(conn,receipt)
                self.admit(conn,root,receipt['final_id'])
            rpc=SimulationRPC(self.settings,pool,client=client,category='execution',maximum_response_bytes=1024)
            started=datetime.now(timezone.utc)
            try:height=accounts.integer(await rpc.call('getBlockHeight',[{'commitment':'confirmed'}]),1,2**53-1)
            finally:await rpc.close()
            received=datetime.now(timezone.utc)
            with risks.transaction(wallet) as conn:
                self.guards(conn)
                root=self.root(conn,identity,wallet)
                original,final,build,authority,assessment,ledger,risk=self.admit(conn,root,receipt['final_id'])
                history=self.journal.evaluate(conn,root);p=history['projection'];wire=p['wire']
                command={'kind':'broadcast_started','wireHash':wire['wireHash'],'currentBlockHeight':height}
                state=self.journal.append(conn,root,event,command)
                request={'jsonrpc':'2.0','id':str(event),'method':'sendTransaction','params':[wire['transactionBase64'],
                    {'encoding':'base64','skipPreflight':False,'preflightCommitment':'confirmed','maxRetries':0,
                        'minContextSlot':final['diagnostic']['slot']}]}
                proof={'version':'original_sender_admission_v1','endpoint':sender_contract.ENDPOINT,
                    'minimum_slot':final['diagnostic']['slot'],'height':{'started_at':started.isoformat(),
                        'received_at':received.isoformat(),'value':height},'authority_revision':authority['revision'],
                    'authority_head_hash':authority['event_hash'],'wallet_head_hash':ledger['head_hash'],
                    'risk_head_hash':risk['head_hash'],'submission_authorized':False,'trading_authorized':False}
                row=conn.execute('''INSERT INTO execution_sender_attempt(event_id,intent_id,signing_event_id,attempt,send,
                    request,canonical_request,request_hash,evidence,canonical_evidence,evidence_hash)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
                    (event,identity,receipt['event_id'],state['attempt'],state['sends'],Jsonb(request),canonical(request).decode(),digest(request),
                        Jsonb(proof),canonical(proof).decode(),digest(proof))).fetchone()
                risks.record_journal_in_transaction(conn,wallet,event)
            # The request is committed before I/O. Reacquire authority locks and
            # rederive freshness after commit, holding them through the one call.
            with risks.transaction(wallet) as conn:
                self.guards(conn)
                root=self.root(conn,identity,wallet)
                try:
                    signing.current_originals(self.settings,conn,root,receipt['final_id'],scratch='execution/source')
                    if datetime.now(timezone.utc)>=row['call_deadline']:raise SenderError('sender_reserved_deadline_elapsed')
                except ValueError:
                    return self.result(self.finish(conn,row,'unknown',error='admission_changed_before_io'))
                owned=client is None;http=client or httpx.AsyncClient(trust_env=False,follow_redirects=False,timeout=2)
                try:
                    outcome,status,response_hash,error,wait=await self.exchange(http,row,history['verified']['signatureBase58'])
                    guard.execute('SELECT 1')
                    done=self.finish(conn,row,outcome,status=status,response_hash=response_hash,error=error,retry_seconds=wait)
                finally:
                    if owned:await http.aclose()
                return self.result(done)
