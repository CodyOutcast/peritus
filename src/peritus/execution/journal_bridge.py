"""Invoke the one TypeScript journal while a financial wallet transaction owns locks.

The TS Store's separate connection cannot be used here without deadlocking its
root lock. This helper shares replay/transition/signature code, never recreates
the state machine in Python and has no key or provider operation.
"""
from datetime import timezone
import hashlib
import json
from pathlib import Path
import subprocess
import uuid

from psycopg.types.json import Jsonb
from peritus.execution.signing import packet
from peritus.research.files import canonical,checksum


class JournalBridge:
    def __init__(self,settings,node):
        self.project=settings.config_file.parent.parent;self.node=Path(node)
        pin=json.loads((settings.config_file.parent/'research/transaction_runtime.json').read_text())
        if not self.node.is_absolute() or self.node.is_symlink() or checksum(self.node)!=pin['node_binary_sha256']:
            raise ValueError('journal_pinned_node_required')

    def evaluate(self,conn,root,command=None):
        events=conn.execute('SELECT * FROM execution_journal WHERE intent_id=%s ORDER BY sequence LIMIT 129',(root['id'],)).fetchall()
        r,e=packet(root,events);at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
        body={'root':r,'events':e,'command':command,'at':at.isoformat(timespec='milliseconds').replace('+00:00','Z')}
        try:
            done=subprocess.run([str(self.node),str(self.project/'transactions/src/journal-helper.ts')],input=canonical(body),
                capture_output=True,timeout=2,cwd=self.project,env={'LANG':'C.UTF-8'})
        except (OSError,subprocess.SubprocessError):raise ValueError('journal_process_failed') from None
        if done.returncode or len(done.stdout)>262144:raise ValueError('journal_process_refused')
        try:result=json.loads(done.stdout)
        except (ValueError,TypeError):raise ValueError('journal_response_invalid') from None
        if command is not None:
            payload=result['payload'];encoded=canonical(payload).decode()
            if (payload['command']!=command or payload['at']!=body['at'] or result['canonical_payload']!=encoded
                or result['event_hash']!=hashlib.sha256((root['head_hash']+'\n'+encoded).encode()).hexdigest()):
                raise ValueError('journal_original_transition_response_changed')
        return result

    def append(self,conn,root,event_id,command):
        old=conn.execute('SELECT intent_id,payload FROM execution_journal WHERE id=%s',(event_id,)).fetchone()
        if old:
            if old['intent_id']!=root['id'] or old['payload']['command']!=command:raise ValueError('journal_event_identity_reused')
            current=conn.execute('SELECT * FROM execution_intent WHERE id=%s FOR UPDATE',(root['id'],)).fetchone()
            self.evaluate(conn,current)
            return old['payload']['projection']
        result=self.evaluate(conn,root,command)
        conn.execute('''INSERT INTO execution_journal(id,intent_id,sequence,previous_hash,payload,canonical_payload,event_hash)
            VALUES(%s,%s,%s,%s,%s,%s,%s)''',(event_id,root['id'],root['sequence']+1,root['head_hash'],
                Jsonb(result['payload']),result['canonical_payload'],result['event_hash']))
        return result['payload']['projection']

    def reserve(self,conn,identity,intent):
        """Structural reservation via TS validation, without financial authority.

        The trusted caller derives/adopts financial scope in this transaction.
        A structural journal reservation grants no provider or key operation.
        """
        from peritus.execution.wallet_risk_store import digest
        identity=uuid.UUID(str(identity))
        key=digest([intent[k] for k in ('wallet','release','targetVersion','mint','side','action')]);h=digest(intent)
        conn.execute('SELECT pg_advisory_xact_lock(71933540,hashtext(%s))',(intent['wallet'],))
        old=conn.execute('SELECT * FROM execution_intent WHERE identity_hash=%s FOR UPDATE',(key,)).fetchone()
        if old:
            if old['id']!=identity or old['intent']!=intent:raise ValueError('journal_original_reservation_identity_reused')
            self.evaluate(conn,old);return old
        at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at']
        root={'id':identity,'identity_hash':key,'wallet':intent['wallet'],'intent':intent,'intent_hash':h,
            'created_at':at,'phase':'reserved','sequence':0,'head_hash':h,'trading_authorized':False}
        self.evaluate(conn,root)
        return conn.execute('''INSERT INTO execution_intent(id,identity_hash,wallet,intent,intent_hash,head_hash,created_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *''',(identity,key,intent['wallet'],Jsonb(intent),h,h,at)).fetchone()
