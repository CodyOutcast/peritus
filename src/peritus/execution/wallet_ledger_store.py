"""Private actual-wallet originals and replayed accounting; no network or keys.

All node packets are observations, never cryptographic balance/history proofs.
The opening anchor deliberately proves no token inventory or complete history.
Current service identities have no grants. This is not an entry-admission API.
"""
from contextlib import contextmanager
from datetime import timezone
import hashlib
import json
from pathlib import Path
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from peritus.execution import accounts,wallet_ledger as ledger,wallet_receipt
from peritus.execution.instructions import SYSTEM
from peritus.execution.jupiter import public_key
from peritus.execution.wallet_risk_store import RiskStore
from peritus.research.files import canonical,checksum

NAMESPACE=uuid.UUID('a87b5edc-c9be-423b-981d-336ce563db86')
MAX_EVENT_BYTES=8*1024**2


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def review_identity():
    root=Path(__file__).resolve().parents[1]
    return digest({name:checksum(root/name) for name in ('execution/wallet_ledger.py','execution/wallet_ledger_store.py',
        'execution/wallet_receipt.py','execution/sender_contract.py','execution/rpc_evidence.py','execution/accounts.py','execution/jupiter.py',
        'execution/wallet_risk_store.py','execution/source_review.py','execution/wallet_reconciliation.py','execution/wallet_source.py','execution/effect_accounts.py',
        'execution/instructions.py','data/solana.py','data/token_extensions.py','data/rpc.py','research/files.py',
        '../../pyproject.toml','../../uv.lock')})


def opening(wallet,packet):
    if set(packet)!={'version','wallet','genesis_hash','observed_at','response'} or packet['version']!='wallet_native_anchor_v1' or packet['wallet']!=wallet:
        raise ledger.LedgerError('wallet_native_anchor_fields')
    accounts.stamp(packet['observed_at'])
    if packet['genesis_hash']!=accounts.GENESIS:raise ledger.LedgerError('wallet_anchor_genesis')
    parsed=accounts.parse_response(packet['response'],[wallet]);value=parsed['values'][0]
    if value is None or value['owner']!=SYSTEM or value['executable'] or value['space']!=0:
        raise ledger.LedgerError('wallet_plain_system_account_required')
    state=ledger.initial(wallet,str(value['lamports']))
    # An account observation is the end-of-bank state. Never replay a receipt
    # from the same/older bank as though it happened after the opening balance.
    state['last_location']=[parsed['slot'],2**31-1]
    return state


def finality(proof,receipt,block_hash,transaction_index):
    """Cross-check original node status and whole-block signature inclusion.

    The caller's request context is retained, not inferred from a convenient
    complete/finalized boolean. Independent RPC source acceptance remains a gate.
    """
    if set(proof)!={'slot','block','status_response'} or proof['slot']!=receipt['slot']:
        raise ledger.LedgerError('wallet_finality_slot')
    block=proof['block'];status_response=proof['status_response']
    if len(canonical(proof))>2*1024**2 or not isinstance(block,dict):raise ledger.LedgerError('wallet_finality_bound')
    public_key(block['blockhash']);public_key(block['previousBlockhash'])
    accounts.integer(block['parentSlot'],0,receipt['slot']-1)
    signatures=block['signatures']
    if (block['blockhash']!=block_hash or not isinstance(signatures,list) or len(signatures)>32768
        or not 0<=transaction_index<len(signatures) or signatures[transaction_index]!=receipt['signature']
        or len(set(signatures))!=len(signatures)):
        raise ledger.LedgerError('wallet_finality_block_inclusion')
    accounts.integer(status_response['context']['slot'],receipt['slot'],2**53-1)
    values=status_response['value']
    if not isinstance(values,list) or len(values)!=1 or not isinstance(values[0],dict):raise ledger.LedgerError('wallet_finality_status')
    status=values[0]
    expected_error_hash=receipt['error_hash'] or digest(None)
    if (type(status.get('slot')) is not int or status['slot']!=receipt['slot'] or status.get('confirmationStatus')!='finalized'
        or 'confirmations' not in status or status['confirmations'] is not None or 'err' not in status
        or digest(status.get('err'))!=expected_error_hash):
        raise ledger.LedgerError('wallet_finality_status')


class LedgerStore:
    def __init__(self,dsn):self.dsn=dsn

    @contextmanager
    def transaction(self,wallet):
        public_key(wallet)
        with psycopg.connect(self.dsn,row_factory=dict_row,connect_timeout=3) as conn:
            conn.execute("SET LOCAL statement_timeout='5s'");conn.execute("SET LOCAL lock_timeout='3s'")
            conn.execute('SET LOCAL synchronous_commit=on')
            conn.execute('SELECT pg_advisory_xact_lock(71933540,hashtext(%s))',(wallet,))
            yield conn

    def create(self,wallet,anchor,source_hash):
        if not isinstance(source_hash,str) or len(source_hash)!=64 or any(c not in '0123456789abcdef' for c in source_hash):
            raise ledger.LedgerError('wallet_source_hash')
        opening(wallet,anchor)
        with self.transaction(wallet) as conn:
            old=conn.execute('SELECT * FROM execution_wallet_book WHERE wallet=%s FOR UPDATE',(wallet,)).fetchone()
            if old:
                if old['manifest']['anchor']!=anchor or old['manifest']['source_hash']!=source_hash:raise ledger.LedgerError('wallet_opening_is_permanent')
                self.load(conn,wallet);return old['manifest']
            manifest={'version':'actual_wallet_book_v1','scope':'disabled_actual_wallet_accounting','wallet':wallet,
                'source_hash':source_hash,'review_hash':review_identity(),'anchor':anchor,
                'signing_authorized':False,'trading_authorized':False}
            h=digest(manifest)
            conn.execute('INSERT INTO execution_wallet_book(wallet,manifest,manifest_hash,head_hash) VALUES(%s,%s,%s,%s)',
                (wallet,Jsonb(manifest),h,h))
            return manifest

    def retain(self,wallet,result,block_hash,transaction_index,*,receipt_contract="actual_wallet_receipt_v1"):
        with self.transaction(wallet) as conn:
            return self.retain_in_transaction(conn,wallet,result,block_hash,transaction_index,receipt_contract=receipt_contract)

    def retain_in_transaction(self,conn,wallet,result,block_hash,transaction_index,*,receipt_contract="actual_wallet_receipt_v1"):
        receipt=wallet_receipt.normalize(result,contract=receipt_contract);public_key(block_hash);accounts.integer(transaction_index,0,2**31-1)
        identity=uuid.uuid5(NAMESPACE,digest([wallet,receipt['signature'],block_hash]))
        self.load(conn,wallet)
        old=conn.execute('SELECT * FROM execution_wallet_receipt WHERE id=%s',(identity,)).fetchone()
        if old:
            if old['raw_result']!=result or old['transaction_index']!=transaction_index:raise ledger.LedgerError('wallet_original_receipt_conflict')
            self.original(conn,identity,wallet);return str(identity)
        conn.execute('''INSERT INTO execution_wallet_receipt(id,wallet,signature,slot,block_hash,transaction_index,
            raw_result,canonical_result,result_hash,receipt,receipt_hash) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (identity,wallet,receipt['signature'],receipt['slot'],block_hash,transaction_index,Jsonb(result),canonical(result).decode(),
             digest(result),Jsonb(receipt),digest(receipt)))
        return str(identity)


    @staticmethod
    def original(conn,receipt_id,wallet):
        row=conn.execute('SELECT * FROM execution_wallet_receipt WHERE id=%s AND wallet=%s',(receipt_id,wallet)).fetchone()
        if (row is None or canonical(row['raw_result']).decode()!=row['canonical_result'] or digest(row['raw_result'])!=row['result_hash']
            or digest(row['receipt'])!=row['receipt_hash'] or wallet_receipt.normalize(row['raw_result'],contract=row['receipt']['version'])!=row['receipt']
            or row['receipt']['signature']!=row['signature'] or row['receipt']['slot']!=row['slot']):
            raise ledger.LedgerError('wallet_original_receipt_changed')
        return row

    @staticmethod
    def original_intent(conn,event_id,wallet,receipt):
        if event_id is None:return None
        event=RiskStore.original(conn,event_id,wallet);command=event['payload']['command']
        wire=command.get('wire',{})
        if (command['kind']!='signed' or wire.get('wireHash')!=receipt['wire_hash']
            or wire.get('signatureBase64')!=receipt['signature_base64']):raise ledger.LedgerError('wallet_original_signed_intent_required')
        return event['intent']|{'id':str(event['intent_id'])}

    @staticmethod
    def active(conn,wallet,sequence,from_slot=0):
        return conn.execute("""WITH activity AS (
            SELECT (command->>'receipt_id')::uuid AS receipt_id,
              sum(CASE WHEN command->>'kind'='apply' AND result->'applied'='true'::jsonb THEN 1
                  WHEN command->>'kind'='rollback' THEN -1 ELSE 0 END) AS net,
              bool_or(command->>'kind'='finalize') AS finalized
            FROM execution_wallet_event WHERE wallet=%s AND sequence<%s
              AND command->>'kind' IN ('apply','rollback','finalize') GROUP BY 1)
            SELECT r.*,a.finalized FROM activity a JOIN execution_wallet_receipt r ON r.id=a.receipt_id
            WHERE a.net=1 AND r.wallet=%s AND r.slot>%s ORDER BY r.slot,r.transaction_index""",(wallet,sequence,wallet,from_slot)).fetchall()

    def project(self,conn,state,command,source_event_id,sequence):
        if not isinstance(command,dict):raise ledger.LedgerError('wallet_command_fields')
        kind=command.get('kind');result={'applied':False,'postings':[]}
        if kind=='reconcile':
            from peritus.execution import wallet_reconciliation as reconciliation
            if set(command)!={'kind','canonical_proof'} or source_event_id is not None:raise ledger.LedgerError('wallet_reconciliation_command')
            proof=json.loads(command['canonical_proof'])
            if canonical(proof).decode()!=command['canonical_proof']:raise ledger.LedgerError('wallet_reconciliation_canonical_proof')
            anchor=conn.execute('SELECT manifest FROM execution_wallet_book WHERE wallet=%s',(state['wallet'],)).fetchone()['manifest']['anchor']
            anchor_slot=anchor['response']['context']['slot']
            from_slot=state.get('reconciled',{}).get('to_slot',anchor_slot)
            originals=self.active(conn,state['wallet'],sequence,from_slot)
            for original in originals:self.original(conn,original['id'],state['wallet'])
            report=reconciliation.verify(state,proof,originals,anchor_slot)
            return reconciliation.project(state,report),result|{'reconciliation':report}
        if kind=='source_observation':
            if (set(command)!={'kind','packet','reason'} or source_event_id is not None
                or command['reason'] not in ('source_unavailable','incomplete_history','observation_bound','bank_changed')):
                raise ledger.LedgerError('wallet_source_observation_shape')
            from copy import deepcopy
            state=deepcopy(state);ledger.issue(state,'source_unavailable_reconciliation_required');state['history_complete']=False
            return state,result
        if kind=='invalidate' and set(command)=={'kind','reason'} and command['reason'] in ('restart','restore','source_unavailable'):
            if source_event_id is not None:raise ledger.LedgerError('wallet_unexpected_intent')
            from copy import deepcopy
            state=deepcopy(state);ledger.issue(state,command['reason']+'_reconciliation_required');state['history_complete']=False;return state,result
        allowed={'kind','receipt_id'}|({'proof'} if kind=='finalize' else set())
        if kind not in ('apply','finalize','rollback') or set(command)!=allowed:raise ledger.LedgerError('wallet_command_fields')
        original=self.original(conn,uuid.UUID(command['receipt_id']),state['wallet']);receipt=original['receipt']
        if kind=='apply':
            intent=self.original_intent(conn,source_event_id,state['wallet'],receipt)
            state,applied,postings=ledger.apply(state,receipt,receipt_id=str(original['id']),block_hash=original['block_hash'],
                transaction_index=original['transaction_index'],intent=intent)
            return state,{'applied':applied,'postings':postings}
        if source_event_id is not None:raise ledger.LedgerError('wallet_unexpected_intent')
        if kind=='finalize':
            finality(command['proof'],receipt,original['block_hash'],original['transaction_index'])
            state=ledger.finalize(state,str(original['id']),original['block_hash'])
        else:
            # Rollback is a conservative local reversal request. It always stops
            # reconciliation and grants no replacement/resubmission permission.
            state,postings=ledger.rollback(state,str(original['id']),original['block_hash']);result['postings']=postings
        return state,result

    def load(self,conn,wallet):
        root=conn.execute('SELECT * FROM execution_wallet_book WHERE wallet=%s FOR UPDATE',(wallet,)).fetchone()
        if (root is None or root['trading_authorized'] is not False or digest(root['manifest'])!=root['manifest_hash']
            or root['manifest']['wallet']!=wallet):
            raise ledger.LedgerError('wallet_root_missing_changed_or_unreviewed')
        from peritus.execution.source_review import require
        try:require(conn,root,'wallet',review_identity())
        except ValueError as exc:raise ledger.LedgerError(str(exc)) from None
        state=opening(wallet,root['manifest']['anchor']);head=root['manifest_hash'];sequence=0
        with conn.cursor(name='wallet_accounting_history') as cursor:
            cursor.execute('SELECT * FROM execution_wallet_event WHERE wallet=%s ORDER BY sequence',(wallet,))
            while batch:=cursor.fetchmany(16):
                for event in batch:
                    sequence+=1;body=self.body(event)
                    if (sequence!=event['sequence'] or event['previous_hash']!=head or canonical(body).decode()!=event['canonical_event']
                        or digest(body)!=event['event_hash']):raise ledger.LedgerError('wallet_event_chain_changed')
                    state,result=self.project(conn,state,event['command'],event['source_event_id'],sequence)
                    if state!=event['state'] or result!=event['result']:raise ledger.LedgerError('wallet_projection_changed')
                    head=event['event_hash']
        if root['sequence']!=sequence or root['head_hash']!=head:raise ledger.LedgerError('wallet_head_changed')
        return root,state

    @staticmethod
    def body(row):
        return {key:(str(row[key]) if row[key] is not None and key in ('id','source_event_id') else
            row[key].astimezone(timezone.utc).isoformat() if key=='at' else row[key])
            for key in ('id','wallet','sequence','previous_hash','at','command','source_event_id','state','result')}

    def inspect(self,wallet):
        with self.transaction(wallet) as conn:
            root,state=self.load(conn,wallet)
            return {'manifest':root['manifest'],'sequence':root['sequence'],'head_hash':root['head_hash'],'state':state,'totals':ledger.totals(state)}

    def append(self,wallet,event_id,command):
        with self.transaction(wallet) as conn:
            return self.append_in_transaction(conn,wallet,event_id,command)

    def append_in_transaction(self,conn,wallet,event_id,command):
        event_id=uuid.UUID(str(event_id))
        root,state=self.load(conn,wallet)
        prior=conn.execute('SELECT * FROM execution_wallet_event WHERE id=%s',(event_id,)).fetchone()
        if prior:
            if prior['wallet']!=wallet or prior['command']!=command:raise ledger.LedgerError('wallet_event_identity_reused')
            return {'event_id':str(prior['id']),'head_hash':prior['event_hash'],'state':prior['state'],'result':prior['result'],'deduplicated':True}
        source=None
        if isinstance(command,dict) and command.get('kind')=='apply':
            original=self.original(conn,uuid.UUID(command['receipt_id']),wallet)
            if conn.execute("SELECT id FROM execution_wallet_event WHERE wallet=%s AND command->>'receipt_id'=%s AND result->'applied'='true'::jsonb",
                (wallet,str(original['id']))).fetchone():raise ledger.LedgerError('wallet_receipt_already_applied')
            signed=conn.execute("""SELECT e.id FROM execution_journal e JOIN execution_intent i ON i.id=e.intent_id
                WHERE i.wallet=%s AND e.payload->'command'->>'kind'='signed'
                AND e.payload->'command'->'wire'->>'signatureBase64'=%s""",(wallet,original['receipt']['signature_base64'])).fetchone()
            source=signed['id'] if signed else None
        state,result=self.project(conn,state,command,source,root['sequence']+1)
        at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
        body={'id':str(event_id),'wallet':wallet,'sequence':root['sequence']+1,'previous_hash':root['head_hash'],'at':at.isoformat(),
            'command':command,'source_event_id':str(source) if source else None,'state':state,'result':result}
        encoded=canonical(body).decode();h=digest(body)
        if len(encoded.encode())>MAX_EVENT_BYTES:raise ledger.LedgerError('wallet_event_bound_requires_reconciliation')
        conn.execute('''INSERT INTO execution_wallet_event(id,wallet,sequence,previous_hash,at,command,source_event_id,state,result,canonical_event,event_hash)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(event_id,wallet,body['sequence'],root['head_hash'],at,Jsonb(command),source,
            Jsonb(state),Jsonb(result),encoded,h))
        return {'event_id':str(event_id),'head_hash':h,'state':state,'result':result,'deduplicated':False}


    def reconcile(self,wallet,event_id,proof):
        return self.append(wallet,event_id,{'kind':'reconcile','canonical_proof':canonical(proof).decode()})

    def original_history(self,wallet,from_slot):
        with self.transaction(wallet) as conn:
            root,_=self.load(conn,wallet)
            return self.active(conn,wallet,root['sequence']+1,from_slot)
