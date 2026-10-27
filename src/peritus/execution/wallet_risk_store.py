"""Private PostgreSQL wallet-risk journal; committed receipts, no provider/key I/O.

Current deployed identities receive no access. Source-order events are immutable
references; complete balance/effect acceptance is a separate unfinished adapter.
"""
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
import hashlib
from pathlib import Path
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from peritus.execution import accounts,wallet_risk as risk
from peritus.execution.jupiter import public_key
from peritus.research.files import canonical,checksum


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def review_identity():
    from peritus.execution.wallet_ledger_store import review_identity as wallet_review
    from peritus.execution.acceptance import verifier_identity as execution_review
    root=Path(__file__).resolve().parents[1]
    return digest({'files':{name:checksum(root/name) for name in ('execution/wallet_risk.py','execution/wallet_risk_store.py','execution/wallet_marks.py','execution/signing.py','execution/quote_operations.py',
        'engine/risk.py','engine/allocation.py','execution/accounts.py','execution/jupiter.py','research/files.py',
        'execution/handover.py','research/releases.py','research/qualification.py')},'wallet_review':wallet_review(),
        'execution_review':execution_review(root.parent.parent/'config')})


class RiskStore:
    def __init__(self,dsn):self.dsn=dsn

    @contextmanager
    def transaction(self,wallet):
        public_key(wallet)
        with psycopg.connect(self.dsn,row_factory=dict_row,connect_timeout=3) as conn:
            conn.execute("SET LOCAL statement_timeout='5s'")
            conn.execute("SET LOCAL lock_timeout='3s'")
            conn.execute('SET LOCAL synchronous_commit=on')
            # Same admission fence as the one TypeScript transaction package.
            conn.execute('SELECT pg_advisory_xact_lock(71933540,hashtext(%s))',(wallet,))
            yield conn

    def create(self,wallet,policy,source_hash):
        policy=risk.policy(policy);risk.identity(source_hash)
        with self.transaction(wallet) as conn:
            old=conn.execute('SELECT * FROM execution_risk_book WHERE wallet=%s FOR UPDATE',(wallet,)).fetchone()
            if old:
                if old['manifest']['policy']!=policy.model_dump(mode='json') or old['manifest']['source_hash']!=source_hash:
                    raise risk.RiskError('risk_wallet_policy_is_permanent')
                self.load(conn,wallet);return old['manifest']
            at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
            manifest={'version':'execution_risk_book_v1','scope':'disabled_execution_risk','wallet':wallet,
                'source_hash':source_hash,'policy':policy.model_dump(mode='json'),'review_hash':review_identity(),
                'created_at':at.isoformat(),'signing_authorized':False,'trading_authorized':False}
            conn.execute('''INSERT INTO execution_risk_book(wallet,manifest,manifest_hash,head_hash)
                VALUES(%s,%s,%s,%s)''',(wallet,Jsonb(manifest),digest(manifest),digest(manifest)))
            return manifest

    def load(self,conn,wallet):
        row=conn.execute('SELECT * FROM execution_risk_book WHERE wallet=%s FOR UPDATE',(wallet,)).fetchone()
        if (row is None or digest(row['manifest'])!=row['manifest_hash'] or row['manifest']['wallet']!=wallet
            or row['trading_authorized'] is not False):
            raise risk.RiskError('risk_root_missing_changed_or_unreviewed')
        from peritus.execution.source_review import require
        try:require(conn,row,'risk',review_identity())
        except ValueError as exc:raise risk.RiskError(str(exc)) from None
        state=risk.initial(accounts.stamp(row['manifest']['created_at']));head=row['manifest_hash'];sequence=0
        bound=conn.execute("SELECT EXISTS(SELECT FROM execution_risk_event WHERE wallet=%s AND command->'observation'->>'wallet_event_id' IS NOT NULL) AS bound",(wallet,)).fetchone()['bound']
        if bound:
            from peritus.execution.wallet_ledger_store import LedgerStore
            LedgerStore(self.dsn).load(conn,wallet)
        # No fetch-all projection history. Each batch is at most 64 bounded rows.
        with conn.cursor(name='wallet_risk_history') as history:
            history.execute('SELECT * FROM execution_risk_event WHERE wallet=%s ORDER BY sequence',(wallet,))
            while batch:=history.fetchmany(64):
                for e in batch:
                    sequence+=1;body=self.body(e)
                    if (e['sequence']!=sequence or e['previous_hash']!=head or canonical(body).decode()!=e['canonical_event']
                        or digest(body)!=e['event_hash']):raise risk.RiskError('risk_event_chain_changed')
                    if e['command'].get('kind')=='observe':
                        o=risk.observation(e['command']['observation'])
                        if o.wallet_event_id is not None:
                            expected=self.wallet_observation(conn,wallet,o.wallet_event_id,state['observation'],o.pending,
                                marks=o.mark_final_ids,at=e['at'].astimezone(timezone.utc),contract=o.version)
                            if expected!=o.model_dump(mode='json'):raise risk.RiskError('risk_original_wallet_observation_changed')
                    if e['command'].get('kind')=='clear_stop' and 'owner_request' in e['command']:
                        approved=risk.ClearanceRequest.model_validate_json(canonical(e['command']['owner_request']))
                        original=conn.execute('SELECT state,at FROM execution_wallet_event WHERE wallet=%s AND event_hash=%s',
                            (wallet,approved.wallet_head_hash)).fetchone()
                        authority=conn.execute('SELECT wallet,state,created_at FROM execution_control_event WHERE revision=%s',
                            (approved.expected_revision,)).fetchone()
                        if (approved.id!=e['id'] or approved.risk_head_hash!=e['previous_hash'] or original is None
                            or original['at']>e['at'] or state['observation'] is None
                            or state['observation']['ledger_head_hash']!=approved.wallet_head_hash
                            or authority is None or authority['wallet']!=wallet or authority['created_at']>e['at']
                            or authority['state']['mode'] not in ('disabled','shadow','reduce_only','halted')
                            or not original['state']['history_complete'] or original['state']['reconciliation_required']
                            or original['state']['pending'] or any(int(p['units']) for p in original['state']['positions'].values())):
                            raise risk.RiskError('risk_original_owner_clearance_heads_changed')
                    if e['command'].get('kind')=='adopt_policy':
                        from peritus.execution.handover import original_adoption
                        original_adoption(conn,e)
                    state=risk.transition(row['manifest'],state,e['command'],e['at'].astimezone(timezone.utc),operator=e['operator_authorized'])
                    if state!=e['state']:raise risk.RiskError('risk_event_projection_changed')
                    head=e['event_hash']
        if row['sequence']!=sequence or row['head_hash']!=head:raise risk.RiskError('risk_root_head_changed')
        return row,state

    @staticmethod
    def body(row):
        return {key:(str(row[key]) if row[key] is not None and key in ('id','source_event_id') else row[key].astimezone(timezone.utc).isoformat()
            if key=='at' else row[key]) for key in ('id','wallet','sequence','previous_hash','at','command','state','source_event_id','attempt_id','operator_authorized')}

    def inspect(self,wallet):
        with self.transaction(wallet) as conn:
            row,state=self.load(conn,wallet)
            return {'manifest':row['manifest'],'state':state,'sequence':row['sequence'],'head_hash':row['head_hash']}

    @staticmethod
    def pending(conn,wallet,observation):
        """Bind supplied reservations to actual immutable intents and ancestors.

        A quote-only journal advance need not invent a new wallet/RPC clock.
        Financial events after the supplied ancestor do require reconciliation.
        """
        roots=conn.execute("SELECT * FROM execution_intent WHERE wallet=%s AND phase NOT IN ('finalized','cancelled') FOR SHARE",(wallet,)).fetchall()
        if len(roots)!=len(observation.pending):raise risk.RiskError('risk_pending_intents_changed')
        for root in roots:
            pending=next((p for p in observation.pending if p.intent_id==root['id']),None)
            i=root['intent']
            if (pending is None or pending.mint!=i['mint'] or pending.side!=i['side'] or pending.cash_lamports!=i['reservedLamports']
                or pending.token_units!=i['reservedTokenUnits']):raise risk.RiskError('risk_pending_reservation_changed')
            seq=0 if pending.journal_head_hash==root['intent_hash'] else None
            events=conn.execute('SELECT sequence,event_hash,payload FROM execution_journal WHERE intent_id=%s ORDER BY sequence',(root['id'],)).fetchall()
            for e in events:
                if e['event_hash']==pending.journal_head_hash:seq=e['sequence']
            if seq is None or any(e['sequence']>seq and e['payload']['command']['kind'] in
                ('confirmed','finalized','rolled_back','chain_failed','expired_unlanded','replacement') for e in events):
                raise risk.RiskError('risk_pending_wallet_reconciliation_required')

    def append(self,wallet,event_id,command,*,operator=False):
        if command.get('kind') in ('submitted','outcome'):raise risk.RiskError('risk_use_original_journal_event')
        with self.transaction(wallet) as conn:
            row,state=self.load(conn,wallet)
            return self.write(conn,row,state,event_id,command,operator=operator)

    def write(self,conn,row,state,event_id,command,*,source=None,attempt=None,operator=False,at=None):
        if type(operator) is not bool:raise risk.RiskError('risk_operator_flag_type')
        event_id=uuid.UUID(str(event_id))
        old=conn.execute('SELECT * FROM execution_risk_event WHERE id=%s',(event_id,)).fetchone()
        if old:
            if (old['wallet']!=row['wallet'] or old['command']!=command or old['operator_authorized']!=operator
                or old['source_event_id']!=source or old['attempt_id']!=attempt):raise risk.RiskError('risk_event_identity_reused')
            return {'event_id':str(old['id']),'state':old['state'],'head_hash':old['event_hash'],'deduplicated':True}
        at=at or conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
        if command.get('kind')=='observe':
            observation=risk.observation(command['observation']);self.pending(conn,row['wallet'],observation)
            if observation.wallet_event_id is not None:
                if observation.version!='execution_risk_observation_v2':raise risk.RiskError('risk_current_wallet_observation_v2_required')
                from peritus.execution.wallet_ledger_store import LedgerStore
                root,_=LedgerStore(self.dsn).load(conn,row['wallet'])
                if root['head_hash']!=observation.ledger_head_hash:raise risk.RiskError('risk_current_wallet_original_required')
                expected=self.wallet_observation(conn,row['wallet'],observation.wallet_event_id,state['observation'],observation.pending,
                    marks=observation.mark_final_ids,at=at,current=True,contract=observation.version)
                if expected!=observation.model_dump(mode='json'):raise risk.RiskError('risk_original_wallet_observation_changed')
        if operator:
            allowed=conn.execute("SELECT current_user=pg_get_userbyid(relowner) AND (session_user=pg_get_userbyid(relowner) OR (SELECT rolsuper FROM pg_roles WHERE rolname=session_user)) AS allowed FROM pg_class WHERE oid='execution_risk_book'::regclass").fetchone()['allowed']
            if not allowed:raise risk.RiskError('risk_operator_database_identity_required')
            if self.missing_original(conn,row['wallet']):raise risk.RiskError('risk_clearance_original_counts_required')
        projected=risk.transition(row['manifest'],state,command,at,operator=operator)
        body={'id':str(event_id),'wallet':row['wallet'],'sequence':row['sequence']+1,'previous_hash':row['head_hash'],
            'at':at.isoformat(),'command':command,'state':projected,'source_event_id':str(source) if source else None,
            'attempt_id':attempt,'operator_authorized':operator}
        h=digest(body)
        conn.execute('''INSERT INTO execution_risk_event(id,wallet,sequence,previous_hash,at,command,state,source_event_id,
            attempt_id,operator_authorized,canonical_event,event_hash) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (event_id,row['wallet'],body['sequence'],row['head_hash'],at,Jsonb(command),Jsonb(projected),source,attempt,operator,canonical(body).decode(),h))
        return {'event_id':str(event_id),'state':projected,'head_hash':h,'deduplicated':False}

    @staticmethod
    def wallet_observation(conn,wallet,event_id,previous,pending,*,marks=None,at=None,current=False,contract='execution_risk_observation_v2'):
        from peritus.execution import wallet_marks
        if contract not in ('execution_risk_observation_v1','execution_risk_observation_v2'):raise risk.RiskError('risk_wallet_observation_contract')
        marks=wallet_marks.references({} if marks is None else marks)
        from peritus.data.solana import SOL,USDC
        from peritus.research.releases import verify as verify_release
        event=conn.execute('SELECT * FROM execution_wallet_event WHERE id=%s AND wallet=%s',(event_id,wallet)).fetchone()
        if (event is None or event['command']['kind']!='reconcile' or event['state']['history_complete'] is not True
            or event['state']['reconciliation_required'] is not False or event['result']['reconciliation']['complete'] is not True):
            raise risk.RiskError('risk_complete_original_wallet_event_required')
        s=event['state'];reconciled=s['reconciled'];observed=accounts.stamp(reconciled['observed_at'])
        cash=int(s['wallet_lamports']);rent={}
        for value in s['token_accounts'].values():
            if not value:continue
            if value['mint']==SOL:cash+=int(value['amount'])
            else:rent[value['mint']]=rent.get(value['mint'],0)+int(value['lamports'])
        holdings=[]
        for mint,p in sorted(s['positions'].items()):
            if not int(p['units']):continue
            if mint in (SOL,USDC) or not p['basis_known']:raise risk.RiskError('risk_original_position_basis_required')
            release=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(p['release_id'],)).fetchone()
            if release is None:raise risk.RiskError('risk_original_position_release_required')
            release=verify_release(release);horizon=accounts.integer(release['configuration']['horizon_minutes'],5,60)
            opening=conn.execute("""SELECT r.raw_result->'blockTime' AS block_time,r.id,e.sequence
                FROM execution_wallet_event e LEFT JOIN execution_wallet_event prev ON prev.wallet=e.wallet AND prev.sequence=e.sequence-1
                JOIN execution_wallet_receipt r ON r.id=(e.command->>'receipt_id')::uuid
                WHERE e.wallet=%s AND e.sequence<=%s AND e.command->>'kind'='apply' AND e.result->'applied'='true'::jsonb
                  AND (e.state->'positions'->%s->>'units')::numeric>0
                  AND coalesce((prev.state->'positions'->%s->>'units')::numeric,0)=0 ORDER BY e.sequence DESC LIMIT 1""",(wallet,event['sequence'],mint,mint)).fetchone()
            if opening is None:raise risk.RiskError('risk_original_position_opening_required')
            block_time=opening['block_time']
            def known_clock(value):return type(value) is int and 0<=value<=observed.timestamp()
            if block_time is None or (contract=='execution_risk_observation_v2' and not known_clock(block_time)):
                receipt=conn.execute("SELECT command->'proof'->'block'->'blockTime' AS at FROM execution_wallet_event WHERE wallet=%s AND sequence<=%s AND command->>'kind'='finalize' AND command->>'receipt_id'=%s",(wallet,event['sequence'],str(opening['id']))).fetchone()
                block_time=receipt['at'] if receipt else None
            if not known_clock(block_time) and contract=='execution_risk_observation_v2':
                # The transaction opening clock remains unknown. Protect at
                # the first complete observed bank after this position opened;
                # this is a conservative deadline, never an invented fill time.
                first=conn.execute("""SELECT state->'reconciled'->>'observed_at' AS at FROM execution_wallet_event
                    WHERE wallet=%s AND sequence>%s AND sequence<=%s AND command->>'kind'='reconcile'
                      AND state->'history_complete'='true'::jsonb ORDER BY sequence LIMIT 1""",
                    (wallet,opening['sequence'],event['sequence'])).fetchone()
                if first is None:raise risk.RiskError('risk_original_position_protection_bank_required')
                due=accounts.stamp(first['at'])
            else:
                if not known_clock(block_time):raise risk.RiskError('risk_original_position_opening_clock_required')
                due=datetime.fromtimestamp(block_time,timezone.utc)+timedelta(minutes=horizon)
            controls=all(f['owner']==wallet for f in reconciled['account_facts'].values() if f['mint']==mint)
            holdings.append(risk.Holding(mint=mint,units=p['units'],retained_basis_lamports=str(int(p['basis_lamports'])+rent.get(mint,0)),
                recovery_lamports='0',mark_available_at=None,mark_valid_until=None,
                exit_due_at=due,controls_known=controls))
        if not set(marks).issubset(h.mint for h in holdings):raise risk.RiskError('risk_mark_requires_current_held_mint')
        if marks:
            if at is None:raise risk.RiskError('risk_original_mark_clock_required')
            holdings=[wallet_marks.derive(conn,wallet,s['positions'][h.mint],h,event,marks[h.mint],at,current=current,contract=contract)
                if h.mint in marks else h for h in holdings]
        previous_id=None
        if previous is not None:
            old=risk.observation(previous)
            if old.wallet_event_id is None:raise risk.RiskError('risk_cannot_rebase_unbound_observation')
            prior=conn.execute('SELECT state,event_hash FROM execution_wallet_event WHERE id=%s AND wallet=%s',(old.wallet_event_id,wallet)).fetchone()
            if prior is None or prior['event_hash']!=old.ledger_head_hash:raise risk.RiskError('risk_original_previous_wallet_required')
            base_deposit=int(prior['state']['deposits_lamports']);base_withdrawal=int(prior['state']['withdrawals_lamports']);previous_id=str(old.wallet_event_id)
        else:
            # Opening native capital is an evidenced flow, never trading profit.
            base_deposit=-int(s['opening_lamports']);base_withdrawal=0
        deposit=int(s['deposits_lamports'])-base_deposit;withdrawal=int(s['withdrawals_lamports'])-base_withdrawal
        if min(deposit,withdrawal)<0:raise risk.RiskError('risk_wallet_flow_clock_reversal')
        flow=digest([previous_id,str(event['id']),deposit,withdrawal]) if deposit or withdrawal else None
        return risk.Observation(version=contract,wallet=wallet,wallet_event_id=event['id'],observed_at=observed,
            slot=event['result']['reconciliation']['to_slot'],snapshot_hash=reconciled['proof_hash'],ledger_head_hash=event['event_hash'],
            complete=True,cash_lamports=str(cash),holdings=holdings,pending=pending,mark_final_ids=marks,
            external_deposit_lamports=str(deposit),external_withdrawal_lamports=str(withdrawal),flow_evidence_hash=flow).model_dump(mode='json')

    def record_wallet(self,wallet,event_id,wallet_event_id,*,marks=None):
        with self.transaction(wallet) as conn:
            return self.record_wallet_in_transaction(conn,wallet,event_id,wallet_event_id,marks=marks)

    def record_wallet_in_transaction(self,conn,wallet,event_id,wallet_event_id,*,marks=None):
        from peritus.execution.wallet_marks import references
        marks=references({} if marks is None else marks)
        event_id=uuid.UUID(str(event_id));wallet_event_id=uuid.UUID(str(wallet_event_id))
        root,state=self.load(conn,wallet)
        prior=conn.execute('SELECT * FROM execution_risk_event WHERE id=%s',(event_id,)).fetchone()
        if prior:
            if (prior['wallet']!=wallet or prior['command'].get('observation',{}).get('wallet_event_id')!=str(wallet_event_id)
                or risk.observation(prior['command']['observation']).mark_final_ids!=marks):
                raise risk.RiskError('risk_event_identity_reused')
            return {'event_id':str(prior['id']),'state':prior['state'],'head_hash':prior['event_hash'],'deduplicated':True}
        from peritus.execution.wallet_ledger_store import LedgerStore
        LedgerStore(self.dsn).load(conn,wallet)
        pending=[]
        for r in conn.execute("SELECT * FROM execution_intent WHERE wallet=%s AND phase NOT IN ('finalized','cancelled')",(wallet,)):
            i=r['intent'];pending.append(risk.Pending(intent_id=r['id'],mint=i['mint'],side=i['side'],cash_lamports=i['reservedLamports'],
                token_units=i['reservedTokenUnits'],journal_head_hash=r['head_hash']))
        at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
        o=self.wallet_observation(conn,wallet,wallet_event_id,state['observation'],pending,marks=marks,at=at,current=True)
        return self.write(conn,root,state,event_id,{'kind':'observe','observation':o})

    @staticmethod
    def original(conn,event_id,wallet):
        event=conn.execute('''SELECT e.*,r.wallet,r.intent_hash,r.intent,r.sequence AS root_sequence,r.head_hash AS root_head
            FROM execution_journal e JOIN execution_intent r ON r.id=e.intent_id WHERE e.id=%s''',(event_id,)).fetchone()
        if event is None or event['wallet']!=wallet or digest(event['intent'])!=event['intent_hash']:
            raise risk.RiskError('risk_original_order_missing')
        head=event['intent_hash'];sequence=0
        for e in conn.execute('SELECT * FROM execution_journal WHERE intent_id=%s ORDER BY sequence LIMIT 129',(event['intent_id'],)):
            sequence+=1
            if (e['sequence']!=sequence or e['previous_hash']!=head or canonical(e['payload']).decode()!=e['canonical_payload']
                or hashlib.sha256((head+'\n'+e['canonical_payload']).encode()).hexdigest()!=e['event_hash']):raise risk.RiskError('risk_original_order_changed')
            head=e['event_hash']
        if sequence!=event['root_sequence'] or sequence>128 or head!=event['root_head']:raise risk.RiskError('risk_original_order_head_changed')
        return event

    @staticmethod
    def missing_original(conn,wallet):
        return conn.execute("""SELECT e.id FROM execution_journal e JOIN execution_intent i ON i.id=e.intent_id
            WHERE i.wallet=%s AND ((e.payload->'command'->>'kind'='broadcast_started' AND e.payload->'projection'->'sends'='1'::jsonb)
                OR e.payload->'command'->>'kind' IN ('finalized','chain_failed')
                OR (e.payload->'command'->>'kind'='expired_unlanded' AND (e.payload->'projection'->>'sends')::int>0))
            AND NOT EXISTS(SELECT FROM execution_risk_event r WHERE r.source_event_id=e.id)
            ORDER BY e.created_at,e.id LIMIT 1""",(wallet,)).fetchone()

    def record_journal(self,wallet,event_id):
        with self.transaction(wallet) as conn:
            return self.record_journal_in_transaction(conn,wallet,event_id)

    def record_journal_in_transaction(self,conn,wallet,event_id):
        row,state=self.load(conn,wallet);e=self.original(conn,uuid.UUID(str(event_id)),wallet)
        k=e['payload']['command']['kind'];attempt=digest([str(e['intent_id']),e['payload']['projection']['attempt']])
        if k=='broadcast_started':
            command={'kind':'submitted','attempt_id':attempt,'evidence_hash':e['event_hash']}
            prior=conn.execute("SELECT * FROM execution_risk_event WHERE wallet=%s AND attempt_id=%s AND command->>'kind'='submitted'",(wallet,attempt)).fetchone()
            if prior:return {'event_id':str(prior['id']),'state':prior['state'],'head_hash':prior['event_hash'],'deduplicated':True}
            if e['payload']['projection']['sends']!=1:raise risk.RiskError('risk_original_first_submission_required')
        elif k in ('finalized','chain_failed','expired_unlanded'):
            if k=='expired_unlanded' and e['payload']['projection']['sends']==0:
                # Signed bytes that never reached our durable send boundary
                # create no submission/outcome sample or fabricated success.
                return {'event_id':None,'source_event_id':str(e['id']),'state':state,'head_hash':row['head_hash'],'counted':False}
            command={'kind':'outcome','attempt_id':attempt,'evidence_hash':e['event_hash'],
                'outcome':{'finalized':'success','chain_failed':'failed','expired_unlanded':'expired_unlanded'}[k]}
        else:raise risk.RiskError('risk_original_submission_or_final_outcome_required')
        old=conn.execute('SELECT * FROM execution_risk_event WHERE source_event_id=%s',(e['id'],)).fetchone()
        if old:return {'event_id':str(old['id']),'state':old['state'],'head_hash':old['event_hash'],'deduplicated':True}
        missing=self.missing_original(conn,wallet)
        if missing is None or missing['id']!=e['id']:raise risk.RiskError('risk_original_counts_must_be_causal')
        identity=uuid.uuid5(uuid.UUID('edaa3afd-9f5b-4dbc-8b1a-ce21ba04f0b9'),str(e['id']))
        return self.write(conn,row,state,identity,command,source=e['id'],attempt=attempt)


    def value_in_transaction(self,conn,row,state,*,at=None):
        """Persist observed expiry/drawdown changes before a later gate refuses.

        Current authority failures must not erase an independently observed
        stop. Unchanged economic state creates no extra valuation event.
        """
        from copy import deepcopy
        at=at or conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
        valued=deepcopy(state);risk.update_values(valued,risk.policy(risk.policy_value(row['manifest'],state)),at)
        if valued!=state:
            receipt=self.write(conn,row,state,uuid.uuid5(uuid.UUID('bd2ac7cd-4b92-4f1f-a436-1172283beb2d'),row['head_hash']),
                {'kind':'valuation'},at=at)
            row=conn.execute('SELECT * FROM execution_risk_book WHERE wallet=%s FOR UPDATE',(row['wallet'],)).fetchone()
            state=receipt['state']
        return row,state

    def assess(self,wallet,intent_id,target,quote):
        with self.transaction(wallet) as conn:
            return self.assess_in_transaction(conn,wallet,intent_id,target,quote)

    def assess_in_transaction(self,conn,wallet,intent_id,target,quote,*,config=None):
        """Same numerical/original checks while the signer holds its wallet fence."""
        row,state=self.load(conn,wallet)
        if self.missing_original(conn,wallet):raise risk.RiskError('risk_original_counts_incomplete')
        root=conn.execute('SELECT * FROM execution_intent WHERE id=%s AND wallet=%s FOR SHARE',(intent_id,wallet)).fetchone()
        if root is None or root['phase'] in ('finalized','cancelled'):raise risk.RiskError('risk_active_original_intent_required')
        if state['observation'] is not None:
            observation=risk.observation(state['observation'])
            if observation.wallet_event_id is not None and observation.version!='execution_risk_observation_v2':
                raise risk.RiskError('risk_current_wallet_observation_v2_required')
            self.pending(conn,wallet,observation)
        i=root['intent']
        if i['riskHash']!=digest(risk.policy_value(row['manifest'],state)):raise risk.RiskError('risk_original_policy_changed')
        if set(quote)!={'quote_at','impact_bps','deterioration_bps','slippage_bps'}:raise risk.RiskError('risk_quote_fields')
        if target is not None and target['id']!=i['targetVersion']:raise risk.RiskError('risk_original_target_changed')
        request={'side':i['side'],'mint':i['mint'],'intent_id':str(root['id']),'target':target,'cash_lamports':i['reservedLamports'],
            'token_units':i['reservedTokenUnits'],**quote}
        at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
        marks_current=True
        if i['side']=='buy' and state['observation'] and state['observation'].get('mark_final_ids'):
            from peritus.execution.acceptance import original_at
            marks_current=all(original_at(conn,uuid.UUID(identity),at,current=True,config=config) is not None for identity in state['observation']['mark_final_ids'].values())
            at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
        row,state=self.value_in_transaction(conn,row,state,at=at)
        assessment=risk.assess(row['manifest'],state,request,at)
        if not marks_current:
            assessment['numerically_admissible']=False;assessment['maximum_reservation_lamports']='0'
            assessment['reasons'].append('current_original_mark_receipts_required')
        o=risk.observation(state['observation']) if state['observation'] else None
        ledger=conn.execute('SELECT head_hash FROM execution_wallet_book WHERE wallet=%s',(wallet,)).fetchone() if o and o.wallet_event_id else None
        assessment['wallet_ledger_current']=bool(ledger and ledger['head_hash']==o.ledger_head_hash and o.complete)
        if o and o.wallet_event_id and not assessment['wallet_ledger_current']:
            assessment['numerically_admissible']=False;assessment['maximum_reservation_lamports']='0'
            assessment['reasons'].append('current_original_wallet_ledger_required')
        return assessment
