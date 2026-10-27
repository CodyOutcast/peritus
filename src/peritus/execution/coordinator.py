"""Serial original-intent execution and recovery; keys stay in the signer.

Recover original intents, reconcile and protect inventory before native entries.
The disabled service/preflight is separate work; no service is enabled here.
Every component retains its own durable allowance, fence and current admission.
"""
from datetime import datetime,timedelta,timezone
import hashlib
import uuid

from peritus.execution import acceptance,accounts,activation,final_simulate,quote_operations,shadow,signing,targets,technical,wallet_source,wallet_risk as risk
from peritus.execution.jupiter import BuildOrder,canonical_pool
from peritus.execution.wallet_ledger_store import LedgerStore
from peritus.execution.intent_orders import IntentOrders
from peritus.execution.sender import Sender
from peritus.execution.settlement import Settlement
from peritus.execution.signer_client import SignerUnavailable
from peritus.execution.jupiter import BuildError
from peritus.operations.jupiter_requests import JupiterDeferred
from peritus.research.job_fence import singleton
from peritus.research import releases

LOCK=71933552


def clock(at):return at.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')
def identity(root,name):return uuid.uuid5(root['id'],name)
def result(state,**extra):
    return {'state':state,**extra,'signing_authorized':False,'submission_authorized':False,'trading_authorized':False}


class Coordinator:
    def __init__(self,settings,node,signer=None):
        self.settings=settings;self.wallet=settings.trading_wallet_address;self.signer=signer
        self.orders=IntentOrders(settings,node);self.risks=self.orders.risks;self.journal=self.orders.journal
        self.sender=Sender(settings,node);self.settlement=Settlement(settings,node)

    def scope(self):
        """Original facts for scheduling, never cached financial permission."""
        refusal=None;value=None
        with self.risks.transaction(self.wallet) as conn:
            control=activation.ActivationStore.root(conn)
            if control['execution_mode'] in ('disabled','shadow') or not control['authorized_capital']:return None
            if control['execution_wallet']!=self.wallet:raise ValueError('coordinator_original_owner_wallet_required')
            row,state=self.risks.load(conn,self.wallet);row,state=self.risks.value_in_transaction(conn,row,state)
            try:
                wallet,balances=LedgerStore(self.settings.database_dsn).load(conn,self.wallet)
                at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
                release_id=control['execution_release_id']
                if release_id is None:raise ValueError('coordinator_original_active_release_required')
                authority=activation.ActivationStore(self.settings.database_dsn,self.settings.config_file.parent)
                entry=authority.current(conn,self.wallet,release_id,'buy');sell=authority.current(conn,self.wallet,release_id,'sell')
                release=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(release_id,)).fetchone();releases.verify(release)
                value={'control':control,'risk':row,'state':state,'wallet':wallet,'balances':balances,'at':at,
                    'release':release,'spec':shadow.specification(release['manifest']['configuration']),
                    'entry':entry,'sell':sell}
            except ValueError as exc:refusal=exc
        if refusal:raise refusal
        return value

    def preempt(self,root,p):
        if root['intent']['side']!='buy' or p['phase'] not in ('reserved','quoted','simulated','failed','expired'):return False
        scope=self.scope()
        if scope is None:return True
        s=scope['state'];o=risk.observation(s['observation']) if s['observation'] else None
        return bool(not scope['entry']['admitted'] or s['latched_reasons'] or
            (o and any(h.exit_due_at<=scope['at'] for h in o.holdings)))

    def mark_operation(self,mint):
        with self.risks.transaction(self.wallet) as conn:
            row,state=self.risks.load(conn,self.wallet)
            ledger,balances=LedgerStore(self.settings.database_dsn).load(conn,self.wallet)
            at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
            o=risk.observation(state['observation']) if state['observation'] else None
            if (o is None or o.version!='execution_risk_observation_v2' or not o.complete
                or o.ledger_head_hash!=ledger['head_hash'] or not o.observed_at<=at<=o.observed_at+timedelta(seconds=5)
                or not balances['history_complete'] or balances['reconciliation_required'] or balances['pending']):
                raise ValueError('coordinator_mark_current_complete_wallet_required')
            self.risks.pending(conn,self.wallet,o)
            position=balances['positions'].get(mint)
            if position is None or int(position['units'])<=0 or not position['basis_known']:
                raise ValueError('coordinator_mark_original_held_position_required')
            entry=uuid.UUID(position['last_entry_intent']);epoch=int(at.timestamp())//30
            order_id=uuid.uuid5(entry,'held-mark:'+str(epoch));operation_id=uuid.uuid5(order_id,'quote-operation')
            release=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(position['release_id'],)).fetchone();releases.verify(release)
            spec=shadow.specification(release['manifest']['configuration'])
            old=conn.execute('SELECT * FROM jupiter_build_operation WHERE id=%s',(operation_id,)).fetchone()
            if old:
                order=quote_operations.from_row(old)
                if (order.order_id!=order_id or order.wallet!=self.wallet or order.mint!=mint or order.side!='sell'
                    or order.amount!=int(position['units']) or order.source_hash!=release['source_hash'] or order.config_hash!=release['config_hash']
                    or old['bound_intent_id'] is not None):raise ValueError('coordinator_original_mark_identity_changed')
                return old,release
            order=BuildOrder(operation_id=operation_id,order_id=order_id,source_hash=release['source_hash'],config_hash=release['config_hash'],
                wallet=self.wallet,mint=mint,pool=canonical_pool(mint),side='sell',amount=int(position['units']),minimum_output=1,
                slippage_bps=100,decision_at=at,not_before=at,expires_at=at+timedelta(seconds=min(120,spec.order_timeout_seconds)),sender_tip_lamports=5000)
            return quote_operations.admit_sync(conn,self.settings,order,uuid.UUID(release['manifest']['source_artifact']['run_id']),
                release['variant_id'],intent_id=None,attempt=None),release

    async def mark(self,fence,pool,mint,client):
        await fence.check();operation,release=self.mark_operation(mint)
        if operation['expires_at']<=datetime.now(timezone.utc):return result('mark_wait',mint=mint)
        try:
            quote=await quote_operations.run(pool,self.settings,operation['id'],client)
            if quote['state']!='succeeded':return result('mark_wait',mint=mint)
            accepted=await technical.observe(fence,pool,self.settings,release['source_hash'],release['manifest']['configuration'],operation['id'],client)
            if accepted is None:return result('mark_wait',mint=mint)
            await fence.check()
            with self.risks.transaction(self.wallet) as conn:
                _,state=self.risks.load(conn,self.wallet);o=risk.observation(state['observation'])
                marks=self.current_marks(conn,state,o.wallet_event_id,new={mint:accepted['final_id']})
                if mint not in marks:raise ValueError('coordinator_current_mark_required')
                self.risks.record_wallet_in_transaction(conn,self.wallet,uuid.uuid5(operation['id'],'risk-mark:'+str(o.wallet_event_id)),o.wallet_event_id,marks=marks)
            return result('marked',mint=mint,operation_id=str(operation['id']))
        except (ValueError,BuildError,JupiterDeferred):return result('mark_wait',mint=mint)

    async def idle(self,fence,pool,client):
        scope=self.scope()
        if scope is None:return result('disabled')
        if not await self.refresh(fence,pool,client):return result('wallet_wait')
        scope=self.scope()
        if scope is None:return result('disabled')
        s=scope['state'];o=risk.observation(s['observation']);at=scope['at']
        protect=bool(s['latched_reasons'] or not scope['entry']['admitted'])
        due=sorted((h for h in o.holdings if protect or h.exit_due_at<=at),key=lambda h:(h.exit_due_at,h.mint))
        exhausted=False
        if due and scope['sell']['admitted']:
            for holding in due:
                await fence.check();planned=self.orders.protect(holding.mint)
                root,p,_,_=self.state(uuid.UUID(planned['intent_id']))
                if p['phase'] in ('cancelled','finalized'):
                    exhausted=True;continue
                return result('protection_prepared',mint=holding.mint,**planned)
        missing=sorted((h for h in o.holdings if h.mark_valid_until is None or h.mark_valid_until<=at),
            key=lambda h:(h.mark_valid_until or datetime.min.replace(tzinfo=timezone.utc),h.mint))
        if missing:
            marked=await self.mark(fence,pool,missing[0].mint,client)
            return marked|{'protection_blocked':bool(due),'protection_exhausted':exhausted}
        if due:return result('protection_exhausted' if exhausted else 'protection_blocked',mint=due[0].mint)
        if not scope['entry']['admitted'] or s['latched_reasons']:return result('entries_stopped')
        # Same causal native calculation and frozen cadence as original target
        # verification. No research enablement, backdated target or new queue.
        cadence=scope['spec'].decision_minutes*60
        decision=datetime.fromtimestamp(int(at.timestamp())//cadence*cadence,timezone.utc)
        try:
            await fence.check();target=targets.TargetStore(self.settings,scratch='execution/source').record(scope['release']['id'],decision)
            if target['state']!='formed':return result('no_target')
            with self.risks.transaction(self.wallet) as conn:
                consumed={r['mint'] for r in conn.execute("SELECT intent->>'mint' AS mint FROM execution_intent WHERE wallet=%s AND intent->>'targetVersion'=%s AND intent->>'side'='buy'",(self.wallet,target['target_hash']))}
            used=set(scope['balances']['positions'])|consumed
            for ranked in target['target']['ranked']:
                if ranked['mint'] in used:continue
                await fence.check();planned=self.orders.entry(target['id'],ranked['mint'])
                return result('entry_prepared',**planned)
            return result('idle')
        except ValueError:return result('entry_wait')

    def state(self,intent_id):
        with self.risks.transaction(self.wallet) as conn:
            root=self.orders.root(conn,intent_id);p=self.journal.evaluate(conn,root)['projection']
            release=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(root['intent']['release'],)).fetchone()
            if release is None:raise ValueError('coordinator_original_release_required')
            releases.verify(release)
            operation=conn.execute('''SELECT * FROM jupiter_build_operation WHERE bound_intent_id=%s AND bound_attempt=%s
                OR (bound_intent_id IS NULL AND order_id=%s AND %s=0) ORDER BY bound_intent_id NULLS LAST LIMIT 1''',
                (root['id'],p['attempt'],root['id'],p['attempt'])).fetchone()
            if operation is not None:
                if not quote_operations.intent_binding(operation,root,p['attempt']):raise ValueError('coordinator_original_quote_binding_required')
                quote_operations.from_row(operation)
            if p['phase'] in ('finalized','cancelled','failed','expired'):self.terminal(conn,root,p)
            return root,p,release,operation

    def terminal(self,conn,root,p):
        signatures=conn.execute('SELECT * FROM execution_signing WHERE intent_id=%s ORDER BY attempt',(root['id'],)).fetchall()
        if not signatures and (p['wire'] is not None or p['retiredWireHashes']):
            raise ValueError('coordinator_original_terminal_signature_required')
        for signed in signatures:
            signing.SigningStore.cached(conn,signed)
            observed=conn.execute('''SELECT * FROM execution_chain_observation WHERE signing_event_id=%s
                AND action IN ('finalized','failed','expired') ORDER BY created_at DESC LIMIT 1''',(signed['event_id'],)).fetchone()
            if observed is None:raise ValueError('coordinator_independent_terminal_original_required')
            self.settlement.cached(conn,observed)
            if observed['action']=='expired' and observed['packet']['version']!='original_chain_expiry_v2':
                raise ValueError('coordinator_current_definitive_expiry_v2_required')

    def recover_sender(self,intent_id):
        # A reserved request is ambiguous even under halt. Recover its exact
        # original outcome before observation, cancellation or another send.
        with self.sender.session(self.wallet):
            with self.risks.transaction(self.wallet) as conn:
                self.sender.guards(conn);self.sender.recover(conn,intent_id,self.wallet)

    def cancel(self,intent_id):
        with self.risks.transaction(self.wallet) as conn:
            root=self.orders.root(conn,intent_id)
            if root['phase'] in ('reserved','quoted','simulated','failed','expired'):
                self.journal.append(conn,root,identity(root,'cancel:'+root['head_hash']),{'kind':'cancelled','reason':'admission_denied'})
                return result('cancelled',intent_id=str(intent_id))
            # A concurrently finishing signer owns the same wallet transaction.
            # Never cancel a committed signature using an earlier phase read.
            return result(root['phase'],intent_id=str(intent_id))

    async def refresh(self,fence,pool,client):
        await fence.check();source=await wallet_source.run(pool,self.settings,self.wallet,client=client)
        await fence.check()
        if source['state']!='reconciled':return False
        with self.risks.transaction(self.wallet) as conn:
            _,state=self.risks.load(conn,self.wallet)
            marks=self.current_marks(conn,state,source['event_id'])
            self.risks.record_wallet_in_transaction(conn,self.wallet,uuid.uuid5(uuid.UUID(source['event_id']),'coordinator-risk'),source['event_id'],marks=marks)
        return True

    def current_marks(self,conn,state,wallet_event_id,*,new=None):
        # Preserve only originals still executable against this complete bank.
        # A refreshed wallet or another mint's mark never renews a quote clock.
        previous=state['observation'];marks={};candidates=dict((previous or {}).get('mark_final_ids',{}))
        candidates.update(new or {});at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at']
        for mint,final_id in candidates.items():
            try:
                with conn.transaction():
                    self.risks.wallet_observation(conn,self.wallet,wallet_event_id,previous,[],marks={mint:final_id},at=at,current=True)
                marks[mint]=final_id
            except ValueError:pass
        return marks

    def quoted(self,intent_id,operation):
        with self.risks.transaction(self.wallet) as conn:
            root=self.orders.root(conn,intent_id);p=self.journal.evaluate(conn,root)['projection']
            request=conn.execute("SELECT * FROM jupiter_request WHERE operation_id=%s AND state='succeeded' ORDER BY attempt LIMIT 1",(operation['id'],)).fetchone()
            if request is None:raise ValueError('coordinator_original_successful_quote_required')
            build=quote_operations.receipt(request,quote_operations.from_row(operation))['evidence']
            command={'kind':'quoted','quote':{'quoteHash':build.digest,'quotedAt':clock(build.received_at),
                'expiresAt':clock(build.received_at+timedelta(seconds=5))}}
            self.journal.append(conn,root,identity(root,'attempt:'+str(p['attempt'])+':quoted'),command)

    def simulated(self,intent_id,final_id):
        with self.risks.transaction(self.wallet) as conn:
            root=self.orders.root(conn,intent_id);p=self.journal.evaluate(conn,root)['projection']
            at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at']
            original=acceptance.original_at(conn,uuid.UUID(str(final_id)),at,current=True,config=self.settings.config_file.parent)
            if original is None:raise ValueError('coordinator_current_original_technical_receipt_required')
            final=final_simulate.cached(conn.execute('SELECT * FROM execution_final_simulation WHERE id=%s',(final_id,)).fetchone())
            candidate=final['prepared']
            self.journal.append(conn,root,identity(root,'attempt:'+str(p['attempt'])+':simulated'),{'kind':'simulated','candidate':{
                'messageHash':candidate.message_hash,'unsignedWireHash':candidate.wire_hash,
                'effectsHash':root['intent']['expectedEffectsHash'],'lastValidBlockHeight':candidate.last_valid_block_height}})

    async def observe(self,fence,pool,root,p,client):
        await fence.check()
        with self.risks.transaction(self.wallet) as conn:
            signed=conn.execute('SELECT * FROM execution_signing WHERE intent_id=%s AND attempt=%s',(root['id'],p['attempt'])).fetchone()
            if signed is None:raise ValueError('coordinator_original_signature_required')
            signing.SigningStore.cached(conn,signed)
            pending=conn.execute('''SELECT id FROM execution_chain_observation WHERE signing_event_id=%s
                AND action IN ('confirmed','failure_pending')
                AND packet->'status_response'->'value'->0->>'confirmationStatus'='finalized'
                ORDER BY created_at DESC LIMIT 1''',(signed['event_id'],)).fetchone()
        # Waiting observations are immutable. A later bounded turn needs its
        # own original clock; an interrupted finalized original resumes first.
        bucket=str(int(datetime.now(timezone.utc).timestamp())//5)
        observed=pending['id'] if pending else identity(root,'observe:'+root['head_hash']+':'+bucket)
        done=await self.settlement.observe(pool,root['id'],observed,client=client)
        await fence.check()
        if done['state']!='waiting':return result(done['state'],intent_id=str(root['id']),observation=done)
        expired=await self.settlement.expire(pool,root['id'],identity(root,'expire:'+root['head_hash']+':'+bucket),client=client)
        await fence.check()
        if expired['state']=='expired':return result('expired',intent_id=str(root['id']),observation=expired)
        if p['sends']<3 and await self.refresh(fence,pool,client):
            try:
                sent=await self.sender.send(pool,root['id'],uuid.uuid5(signed['event_id'],'send:'+str(p['sends']+1)),client=client)
                return result('unresolved',intent_id=str(root['id']),sender=sent)
            except ValueError:pass # Current authority/freshness/backoff cannot alter old signed facts.
        return result('unresolved',intent_id=str(root['id']))

    async def advance(self,fence,pool,intent_id,client):
        await fence.check();self.recover_sender(intent_id);root,p,release,operation=self.state(intent_id)
        if p['phase'] in ('finalized','cancelled'):return result(p['phase'],intent_id=str(intent_id))
        if p['phase'] in ('signed','unresolved','confirmed'):return await self.observe(fence,pool,root,p,client)
        if p['phase'] in ('failed','expired'):
            if p['attempt']>=2:return self.cancel(intent_id)
            if not await self.refresh(fence,pool,client):return result('wallet_wait',intent_id=str(intent_id))
            try:
                await fence.check();self.orders.replace(intent_id)
                return result('replacement_prepared',intent_id=str(intent_id))
            except ValueError:return self.cancel(intent_id)
        now=datetime.now(timezone.utc)
        if p['quote'] is not None and accounts.stamp(p['quote']['expiresAt'])<=now:return self.cancel(intent_id)
        if operation is not None:
            if operation['expires_at']<=now:return self.cancel(intent_id)
            if operation['not_before']>now:return result('not_before',intent_id=str(intent_id))
        if not await self.refresh(fence,pool,client):return result('wallet_wait',intent_id=str(intent_id))
        try:
            await fence.check()
            if p['phase']=='reserved':operation=self.orders.prepare(intent_id)
            else:
                refusal=None
                with self.risks.transaction(self.wallet) as conn:
                    try:self.orders.preflight(conn,self.orders.root(conn,intent_id))
                    except ValueError as exc:refusal=exc
                if refusal:raise refusal
            if operation is None:raise ValueError('coordinator_original_quote_required')
        except ValueError:return self.cancel(intent_id)
        if operation['not_before']>datetime.now(timezone.utc):return result('not_before',intent_id=str(intent_id))
        try:
            await fence.check();quote=await quote_operations.run(pool,self.settings,operation['id'],client)
        except (BuildError,JupiterDeferred):return result('quote_wait',intent_id=str(intent_id))
        if quote['state']!='succeeded':return result('quote_wait',intent_id=str(intent_id))
        try:self.quoted(intent_id,operation)
        except ValueError:return self.cancel(intent_id)
        await fence.check()
        accepted=await technical.observe(fence,pool,self.settings,release['source_hash'],release['manifest']['configuration'],operation['id'],client)
        if accepted is None:return result('technical_wait',intent_id=str(intent_id))
        if not await self.refresh(fence,pool,client):return result('wallet_wait',intent_id=str(intent_id))
        try:self.simulated(intent_id,accepted['final_id'])
        except ValueError:return self.cancel(intent_id)
        root,p,_,_=self.state(intent_id);event=identity(root,'attempt:'+str(p['attempt'])+':sign')
        if self.signer is None:return result('signer_wait',intent_id=str(intent_id))
        try:
            await fence.check();reply=await self.signer.call({'version':'execution_signer_v1','action':'sign',
                'intent_id':str(intent_id),'final_id':str(accepted['final_id']),'event_id':str(event)})
        except SignerUnavailable:return result('signer_wait',intent_id=str(intent_id))
        await fence.check()
        if reply['status']!='completed':return result('signer_wait',intent_id=str(intent_id))
        with self.risks.transaction(self.wallet) as conn:
            receipt=conn.execute('SELECT * FROM execution_signing WHERE event_id=%s',(event,)).fetchone()
            if receipt is None or receipt['intent_id']!=intent_id or str(receipt['final_id'])!=str(accepted['final_id']):
                raise ValueError('coordinator_original_committed_signing_required')
            signing.SigningStore.cached(conn,receipt)
        await fence.check()
        try:
            sent=await self.sender.send(pool,intent_id,uuid.uuid5(event,'send:1'),client=client)
            return result('unresolved',intent_id=str(intent_id),sender=sent)
        except ValueError:return result('signed',intent_id=str(intent_id))

    async def step(self,pool,intent_id=None,*,client=None):
        if not self.wallet:return result('disabled')
        key=int.from_bytes(hashlib.sha256(self.wallet.encode()).digest()[:4],signed=True)
        async with singleton(self.settings.database_dsn,namespace=LOCK,key=key) as fence:
            if fence is None:return result('busy')
            if intent_id is None:
                row=await (await fence.execute('''SELECT i.id FROM execution_intent i WHERE i.wallet=%s AND (
                    i.phase NOT IN ('finalized','cancelled') OR EXISTS(SELECT FROM execution_signing s
                      WHERE s.intent_id=i.id AND NOT EXISTS(SELECT FROM execution_chain_observation o
                        WHERE o.signing_event_id=s.event_id AND (o.action IN ('finalized','failed') OR
                          (o.action='expired' AND o.packet->>'version'='original_chain_expiry_v2')))))
                    ORDER BY i.created_at,i.id LIMIT 1''',(self.wallet,))).fetchone()
                if row is None:return await self.idle(fence,pool,client)
                intent_id=row['id']
                root,p,_,_=self.state(intent_id)
                if self.preempt(root,p):return self.cancel(intent_id)
            return await self.advance(fence,pool,uuid.UUID(str(intent_id)),client)
