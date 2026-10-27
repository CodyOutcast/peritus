"""Current original quote plans for the existing intent/attempt journal.

No key, provider I/O, signing, submission, mode change or independent ledger.
These budget checks precede an actual quote; they are not measured execution
quality or permission to trade. The signer repeats actual current quote gates.
"""
from datetime import timedelta,timezone
import uuid

from peritus.execution import accounts,activation,entry_limits,quote_operations,signing,shadow,targets,wallet_risk as risk
from peritus.execution.jupiter import BuildOrder,canonical_pool
from peritus.execution.journal_bridge import JournalBridge
from peritus.execution.wallet_ledger_store import LedgerStore
from peritus.execution.wallet_risk_store import RiskStore,digest
from peritus.research.files import canonical


class IntentOrders:
    def __init__(self,settings,node):
        self.settings=settings;self.wallet=settings.trading_wallet_address;self.risks=RiskStore(settings.database_dsn)
        self.journal=JournalBridge(settings,node)

    def _reserve(self,conn,identity,release,mint,side,target,action,amount,minimum,cash):
        """Freeze derived amounts, then repeat current financial admission."""
        spec=shadow.specification(release['manifest']['configuration']);tip=5000
        risk_book,risk_state=self.risks.load(conn,self.wallet)
        intent={'version':'execution_intent_v2','wallet':self.wallet,'release':str(release['id']),
            'targetVersion':target,'mint':mint,'side':side,'action':action,'policyHash':release['config_hash'],
            'riskHash':digest(risk.policy_value(risk_book['manifest'],risk_state)),
            'amount':str(amount),'minimumOutput':str(minimum),'reservedLamports':str(cash),
            'reservedTokenUnits':str(amount if side=='sell' else 0),'expectedEffectsHash':'0'*64,
            'limits':{'maximumNetworkLamports':str(spec.network_fee_lamports-tip),
                'maximumRentLamports':str(spec.account_rent_lamports),'maximumTipLamports':str(tip)}}
        intent['expectedEffectsHash']=signing.effect_contract(intent)
        root=self.journal.reserve(conn,identity,intent)
        _,state=self.risks.load(conn,self.wallet);o=risk.observation(state['observation'])
        self.risks.record_wallet_in_transaction(conn,self.wallet,uuid.uuid5(identity,'pending'),o.wallet_event_id,marks=o.mark_final_ids)
        root=self.root(conn,identity);scope=self.preflight(conn,root)
        operation=self.prepare_in_transaction(conn,root,scope)
        return {'intent_id':str(identity),'operation_id':str(operation['id']),'deduplicated':False,
            'signing_authorized':False,'submission_authorized':False,'trading_authorized':False}

    def existing(self,conn,identity):
        row=conn.execute('SELECT * FROM execution_intent WHERE id=%s',(identity,)).fetchone()
        if row is None:return None
        self.root(conn,identity)
        return {'intent_id':str(identity),'deduplicated':True,
            'signing_authorized':False,'submission_authorized':False,'trading_authorized':False}

    def entry(self,target_id,mint):
        """Native released ranks and audited depth/costs own new entry amounts."""
        error=None;result=None;mint=risk.public_key(mint)
        with self.risks.transaction(self.wallet) as conn:
            signing.check_guards(conn)
            row=conn.execute('SELECT * FROM execution_target WHERE id=%s',(uuid.UUID(str(target_id)),)).fetchone()
            if row is None:raise ValueError('order_original_target_required')
            identity=uuid.uuid5(row['id'],'entry:'+mint)
            old=self.existing(conn,identity)
            if old:return old
            root,state=self.risks.load(conn,self.wallet);root,state=self.risks.value_in_transaction(conn,root,state)
            try:
                target=targets.TargetStore(self.settings,scratch='execution/source').current_receipt(conn,row)
                release=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(row['release_id'],)).fetchone()
                spec=shadow.specification(release['manifest']['configuration'])
                at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
                assessment=risk.assess(root['manifest'],state,{'side':'buy','mint':mint,'intent_id':str(identity),
                    'target':target,'cash_lamports':'1','token_units':'0','quote_at':at.isoformat(),
                    'impact_bps':0,'deterioration_bps':0,'slippage_bps':100},at)
                if not assessment['numerically_admissible']:raise ValueError('order_current_entry_budget_refused')
                # Existing normalized allocation includes held/pending basis and
                # worse executable recovery. Friction reserves are never fills.
                cap=int(assessment['maximum_reservation_lamports'])
                amount=(cap-spec.network_fee_lamports-spec.account_rent_lamports)*10000//(10000+spec.uncertain_friction_bps)
                if amount<=0:raise ValueError('order_current_entry_budget_refused')
                friction=(amount*spec.uncertain_friction_bps+9999)//10000
                cash=amount+spec.network_fee_lamports+spec.account_rent_lamports+friction
                records,gaps=targets.inputs(conn,at,spec)
                if gaps or not records:raise ValueError('order_entry_native_gap')
                minimum=entry_limits.minimum(self.settings,records[-1],mint,canonical_pool(mint),spec,amount,at,
                    network=spec.network_fee_lamports,rent=spec.account_rent_lamports,friction=friction)
                self.cooldown(conn,mint,spec,at)
                with conn.transaction():result=self._reserve(conn,identity,release,mint,'buy',target['id'],'released_entry',amount,minimum,cash)
            except ValueError as exc:error=exc
        if error:raise error
        return result

    def cooldown(self,conn,mint,spec,at):
        # The apply event owns the signed intent; its independent finality event
        # has no source_event_id. Preserve the relationship across releases.
        recent=conn.execute('''SELECT max(e.at) AS at FROM execution_wallet_event e
            JOIN execution_wallet_receipt r ON r.id=(e.command->>'receipt_id')::uuid
            JOIN execution_wallet_event applied ON applied.wallet=e.wallet
              AND applied.command->>'receipt_id'=r.id::text AND applied.command->>'kind'='apply'
              AND applied.result->'applied'='true'::jsonb
            JOIN execution_journal signed ON signed.id=applied.source_event_id
            JOIN execution_intent i ON i.id=signed.intent_id WHERE e.wallet=%s
              AND e.command->>'kind'='finalize' AND i.intent->>'side'='sell' AND i.intent->>'mint'=%s''',
            (self.wallet,mint)).fetchone()['at']
        if recent is not None and at<recent+timedelta(minutes=spec.cooldown_minutes):
            raise ValueError('order_original_finalized_exit_cooldown')

    def protect(self,mint):
        """One stable full-unit exit per original position, never a fresh cap."""
        error=None;result=None;mint=risk.public_key(mint)
        with self.risks.transaction(self.wallet) as conn:
            signing.check_guards(conn)
            root,state=self.risks.load(conn,self.wallet);root,state=self.risks.value_in_transaction(conn,root,state)
            try:
                _,wallet=LedgerStore(self.settings.database_dsn).load(conn,self.wallet)
                position=wallet['positions'].get(mint)
                if position is None or not position['last_entry_intent']:raise ValueError('order_original_position_required')
                identity=uuid.uuid5(uuid.UUID(position['last_entry_intent']),'position-protection')
                old=self.existing(conn,identity)
                if old:return old
                o=risk.observation(state['observation']);holding=next((h for h in o.holdings if h.mint==mint),None)
                if holding is None or int(holding.units)<=0 or holding.units!=position['units']:
                    raise ValueError('order_original_known_position_units_required')
                release=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(position['release_id'],)).fetchone()
                spec=shadow.specification(release['manifest']['configuration'])
                authority=activation.ActivationStore(self.settings.database_dsn,self.settings.config_file.parent)
                entry=authority.current(conn,self.wallet,release['id'],'buy')
                at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at']
                if not (holding.exit_due_at<=at or state['latched_reasons'] or not entry['admitted']):
                    raise ValueError('order_position_protection_not_due')
                target=digest(['original_position_protection_v1',self.wallet,position['last_entry_intent'],mint,str(release['id'])])
                cash=spec.network_fee_lamports+spec.account_rent_lamports
                with conn.transaction():result=self._reserve(conn,identity,release,mint,'sell',target,'position_protection',int(holding.units),1,cash)
            except ValueError as exc:error=exc
        if error:raise error
        return result

    def root(self,conn,identity):
        signing.check_guards(conn)
        root=conn.execute('SELECT * FROM execution_intent WHERE id=%s FOR UPDATE',(identity,)).fetchone()
        if root is None or root['wallet']!=self.wallet:raise ValueError('order_original_configured_intent_required')
        self.journal.evaluate(conn,root)
        return root

    def preflight(self,conn,root):
        scope=signing.financial_originals(self.settings,conn,root,scratch='execution/source')
        authority,release,target,risks,risk_root,state,wallet_root,balances,o,at=scope
        i=root['intent']
        if i['expectedEffectsHash']!=signing.effect_contract(i):raise ValueError('order_original_expected_effects_required')
        envelope=activation.Envelope.model_validate_json(canonical(activation.ActivationStore.root(conn)['execution_envelope']))
        for field,ceiling in (('maximumNetworkLamports',envelope.maximum_network_lamports),
            ('maximumRentLamports',envelope.maximum_rent_lamports),('maximumTipLamports',envelope.maximum_tip_lamports)):
            if int(i['limits'][field])>int(ceiling):raise ValueError('order_original_owner_fee_envelope_required')
        if i['side']=='buy':
            backup=conn.execute("SELECT * FROM service_status WHERE name='backup'").fetchone()
            if backup is None or backup['state']!='archived' or not timedelta()<=at-backup['updated_at']<=timedelta(minutes=30):
                raise ValueError('order_recent_offhost_recovery_copy_required')
        # No measured quote yet. This checks only the existing cash/inventory,
        # allocation and stop limits; actual impact/output/costs are mandatory
        # again in signing.current_originals after original technical evidence.
        assessment=risks.assess_in_transaction(conn,self.wallet,root['id'],target,{'quote_at':at.isoformat(),
            'impact_bps':0,'deterioration_bps':0,'slippage_bps':100 if i['side']=='buy' else 300},config=self.settings.config_file.parent)
        if not assessment['numerically_admissible'] or not assessment['wallet_ledger_current']:
            raise ValueError('order_current_cash_inventory_risk_refused')
        return scope,assessment

    def prepare_in_transaction(self,conn,root,scope=None):
        projection=self.journal.evaluate(conn,root)['projection']
        if projection['phase']!='reserved':raise ValueError('order_original_reserved_attempt_required')
        attempt=projection['attempt'];i=root['intent']
        old=conn.execute('SELECT * FROM jupiter_build_operation WHERE bound_intent_id=%s AND bound_attempt=%s',
            (root['id'],attempt)).fetchone()
        if old:
            quote_operations.from_row(old);return old
        if attempt==0:
            old=conn.execute('SELECT * FROM jupiter_build_operation WHERE order_id=%s',(root['id'],)).fetchone()
            if old:
                if not quote_operations.intent_binding(old,root,attempt):raise ValueError('order_original_quote_binding_changed')
                quote_operations.from_row(old);return old
        scope,_=self.preflight(conn,root) if scope is None else scope
        authority,release,target,risks,risk_root,state,wallet_root,balances,o,at=scope
        spec=shadow.specification(release['manifest']['configuration'])
        tip=5000
        if int(i['limits']['maximumTipLamports'])<tip or spec.network_fee_lamports<=tip:
            raise ValueError('order_original_sender_tip_budget_required')
        if int(i['limits']['maximumRentLamports'])<spec.account_rent_lamports:
            raise ValueError('order_original_setup_reservation_required')
        if i['side']=='buy':
            feature_decision=accounts.stamp(target['decision_at']);decision=at
            not_before=max(at,feature_decision+timedelta(seconds=spec.entry_delay_seconds))
            expires=min(accounts.stamp(target['expires_at']),at+timedelta(seconds=min(120,spec.order_timeout_seconds)))
        else:
            decision=at;not_before=at;expires=at+timedelta(seconds=min(120,spec.order_timeout_seconds))
        if not_before>=expires:raise ValueError('order_original_quote_window_expired')
        order=BuildOrder(operation_id=uuid.uuid5(root['id'],'quote-operation:'+str(attempt)),
            order_id=root['id'] if attempt==0 else uuid.uuid5(root['id'],'quote-order:'+str(attempt)),
            source_hash=release['source_hash'],config_hash=release['config_hash'],wallet=self.wallet,mint=i['mint'],
            pool=canonical_pool(i['mint']),side=i['side'],amount=int(i['amount']),minimum_output=int(i['minimumOutput']),
            slippage_bps=100 if i['side']=='buy' else 300,decision_at=decision,not_before=not_before,expires_at=expires,sender_tip_lamports=tip)
        return quote_operations.admit_sync(conn,self.settings,order,uuid.UUID(release['manifest']['source_artifact']['run_id']),
            release['variant_id'],intent_id=root['id'],attempt=attempt)

    def prepare(self,intent_id):
        error=None;result=None
        with self.risks.transaction(self.wallet) as conn:
            root=self.root(conn,uuid.UUID(str(intent_id)))
            try:
                scope=self.preflight(conn,root)
                with conn.transaction():result=self.prepare_in_transaction(conn,root,scope)
            except ValueError as exc:error=exc
        if error:raise error
        return result

    def replace(self,intent_id):
        error=None;result=None
        with self.risks.transaction(self.wallet) as conn:
            root=self.root(conn,uuid.UUID(str(intent_id)));p=self.journal.evaluate(conn,root)['projection']
            if p['phase'] not in ('failed','expired') or p['attempt']>=2:raise ValueError('order_original_bounded_terminal_attempt_required')
            original=conn.execute('''SELECT o.* FROM execution_chain_observation o JOIN execution_signing s ON s.event_id=o.signing_event_id
                WHERE o.intent_id=%s AND s.attempt=%s AND o.action=%s ORDER BY o.created_at DESC LIMIT 1''',
                (root['id'],p['attempt'],p['phase'])).fetchone()
            if original is None or (p['phase']=='expired' and original['packet']['version']!='original_chain_expiry_v2'):
                raise ValueError('order_independent_original_terminal_evidence_required')
            from peritus.execution.settlement import Settlement
            Settlement(self.settings,self.journal.node).cached(conn,original)
            try:
                scope,assessment=self.preflight(conn,root)
                with conn.transaction():
                    identity=uuid.uuid5(root['id'],'replacement:'+str(p['attempt']+1))
                    self.journal.append(conn,root,identity,{'kind':'replacement','targetVersion':root['intent']['targetVersion'],
                        'riskRecheckHash':digest(assessment),'inventorySnapshotHash':scope[6]['head_hash']})
                    self.risks.record_wallet_in_transaction(conn,self.wallet,uuid.uuid5(identity,'pending'),scope[8].wallet_event_id,
                        marks=scope[8].mark_final_ids)
                    result=self.prepare_in_transaction(conn,self.root(conn,root['id']))
            except ValueError as exc:error=exc
        if error:raise error
        return result
