"""Original released-engine entry decisions, not signing permission.

The independent signer must consume current() inside its wallet transaction;
caller-supplied ranked lists and hashes cannot establish released-engine origin.
No keys, provider requests, signing or transaction submission occur here.
"""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path
import time
import uuid

from psycopg.types.json import Jsonb

from peritus.execution import accounts,activation,shadow_forward,wallet_risk as risk
from peritus.execution.wallet_risk_store import RiskStore,digest
from peritus.execution.wallet_ledger_store import LedgerStore
from peritus.engine.screen import form_decision
from peritus.research import releases
from peritus.research.files import canonical,checksum
from peritus.research.source import bundle_hashes
from peritus.research.evaluate import audit_paths
from peritus.operations.evaluation_cache import verify_copy

NAMESPACE=uuid.UUID('2e7f38f9-3c49-4cf7-9c31-a3b8824e9303')
MAX_SECONDS=2


class TargetError(ValueError):pass


def when(value):
    if isinstance(value,datetime):
        if value.tzinfo is None:raise TargetError('target_utc_clock_required')
        value=value.astimezone(timezone.utc).isoformat()
    value=accounts.stamp(value)
    if value.utcoffset()!=timedelta():raise TargetError('target_utc_clock_required')
    return value


def original_source(settings,release,*,scratch='signing/source'):
    """No current code silently replaces the released feature calculation."""
    from peritus.research.jobs import directory
    value=releases.verify(release);artifact=value['source_artifact'];project=settings.config_file.parent.parent
    bundle=verify_copy(settings.data_dir,artifact['relative_path'],artifact,('research/runs',))
    if scratch not in ('signing/source','execution/source'):raise TargetError('target_fixed_component_scratch_required')
    directory(settings,scratch)  # Retain the fixed component's private-layout check.
    # No archived code executes here. Compare exact original member hashes
    # without extracting/fsyncing hundreds of files on each freshness check.
    original=bundle_hashes(bundle,release['source_hash'],project)
    for path in audit_paths(project):
        if original.get(str(path.relative_to(project)))!=checksum(path):raise ValueError('Native auditor differs from committed source')
    for name in ('engine/screen.py','engine/allocation.py','engine/amm.py','research/spec.py'):
        relative=Path('src/peritus')/name
        if checksum(project/relative)!=original.get(str(relative)):raise TargetError('target_original_feature_source_changed')


def inputs(conn,decision_at,spec):
    native,gaps=shadow_forward.native_queries(decision_at,spec)
    rows=conn.execute(*native).fetchall()
    if len(rows)>spec.warmup_minutes+7:raise TargetError('target_native_history_bound')
    return rows,bool(conn.execute(*gaps).fetchone())


def references(rows):
    return [{'id':str(row['id']),'input_hash':row['input_hash'],'due_at':when(row['due_at']).isoformat(),
        'available_at':max(when(row['decided_at']),when(row['catalog_available_at'])).isoformat()} for row in rows]


def calculate(settings,rows,gaps,decision_at,spec,nav):
    from peritus.research.run import check_resources
    check_resources(settings)
    if gaps:
        decision={'decision_at':decision_at.isoformat(),'status':'skipped','reason':'unresolved_native_gap',
            'cohort':[],'feature_available_at':None}
    else:
        history=shadow_forward.feature_history(settings,rows,time.monotonic()+MAX_SECONDS)
        decision=form_decision(history,decision_at,spec)
    target=None
    if decision['status']=='formed':
        selected=sorted((point for point in decision['cohort'] if point['selected']),key=lambda point:(-point['score'],point['mint']))
        ranked=[risk.Ranked(mint=point['mint'],score=format(Decimal(str(point['score'])),'f')).model_dump() for point in selected]
        body={'wallet':settings.trading_wallet_address,'decision_at':decision_at.isoformat(),
            'expires_at':(decision_at+timedelta(minutes=spec.decision_minutes)).isoformat(),
            'nav_lamports':str(nav),'ranked':ranked}
        target={'id':digest(body),**body}
    return decision,target


def cached(row):
    proof=row['evidence'];target=row['target']
    if (row['canonical_evidence']!=canonical(proof).decode() or row['evidence_hash']!=digest(proof)
        or proof.get('version')!='released_native_execution_target_v1' or proof.get('wallet')!=row['wallet']
        or proof.get('release_id')!=str(row['release_id']) or proof.get('release_hash')!=row['release_hash']
        or proof.get('source_hash')!=row['source_hash'] or proof.get('config_hash')!=row['config_hash']
        or proof.get('decision_at')!=when(row['decision_at']).isoformat()
        or row['id']!=uuid.uuid5(NAMESPACE,row['wallet']+str(row['release_id'])+proof['decision_at'])
        or proof.get('target')!=target or proof.get('decision',{}).get('status')!=row['state']
        or any(proof.get(key) is not False for key in ('signing_authorized','submission_authorized','trading_authorized'))):
        raise TargetError('target_original_receipt_changed')
    if target:
        if (target['id']!=digest({k:v for k,v in target.items() if k!='id'}) or row['target_hash']!=target['id']
            or row['canonical_target']!=canonical({k:v for k,v in target.items() if k!='id'}).decode()):
            raise TargetError('target_original_rank_hash_changed')
    elif row['target_hash'] is not None or row['canonical_target'] is not None:raise TargetError('target_skipped_rank_changed')
    return {'id':str(row['id']),'target_hash':row['target_hash'],'evidence_hash':row['evidence_hash'],
        'state':row['state'],'target':target,'signing_authorized':False,'submission_authorized':False,'trading_authorized':False}


class TargetStore:
    def __init__(self,settings,*,scratch='signing/source'):
        if scratch not in ('signing/source','execution/source'):raise TargetError('target_fixed_component_scratch_required')
        self.settings=settings;self.dsn=settings.database_dsn;self.scratch=scratch

    def scope(self,conn,release_id,*,decision_at=None,intent_id=None):
        intact=conn.execute('''SELECT NOT EXISTS(SELECT FROM (VALUES('execution_target_guard'),('execution_target_permanent')) required(name)
            WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='execution_target'::regclass AND tgname=required.name
              AND NOT tgisinternal AND tgenabled IN ('O','A'))) AS value''').fetchone()['value']
        if not intact:raise TargetError('target_original_guards_required')
        settings=self.settings;wallet=settings.trading_wallet_address
        if not wallet:raise TargetError('target_configured_wallet_required')
        authority=activation.ActivationStore(self.dsn,settings.config_file.parent).current(conn,wallet,release_id,'buy')
        if not authority['admitted']:raise TargetError('target_current_owner_authority_required')
        release=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(release_id,)).fetchone()
        value=releases.verify(release)
        from peritus.execution.shadow import specification
        spec=specification(value['configuration'])
        risk_root,state=RiskStore(self.dsn).load(conn,wallet);wallet_root,balances=LedgerStore(self.dsn).load(conn,wallet)
        at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
        o=risk.observation(state['observation']) if state['observation'] else None
        if (o is None or o.wallet_event_id is None or o.ledger_head_hash!=wallet_root['head_hash'] or not o.complete
            or not o.observed_at<=at<=o.observed_at+timedelta(seconds=5)
            or state['reconciliation_required'] or state['latched_reasons']
            or any(str(p.intent_id)!=str(intent_id) for p in o.pending)
            or not balances['history_complete'] or balances['reconciliation_required'] or balances['pending']
            or RiskStore.missing_original(conn,wallet)):
            raise TargetError('target_fresh_original_wallet_and_risk_required')
        if risk.policy_value(risk_root['manifest'],state)!=authority['policy']:raise TargetError('target_original_policy_required')
        RiskStore.pending(conn,wallet,o)
        valued=risk.valuation(state,risk.policy(authority['policy']),at)
        if valued['unavailable_mints'] or valued['drawdown'].breached:raise TargetError('target_current_held_marks_required')
        for identity in o.mark_final_ids.values():
            from peritus.execution.acceptance import original_at
            if original_at(conn,identity,at,current=True,config=settings.config_file.parent) is None:
                raise TargetError('target_current_original_mark_required')
        for name,expected,age in (('snapshot_collector','observing',150),('collection_monitor','healthy',150)):
            status=conn.execute('SELECT * FROM service_status WHERE name=%s',(name,)).fetchone()
            if status is None or status['state']!=expected or not timedelta()<=at-status['updated_at']<=timedelta(seconds=age):
                raise TargetError('target_collection_protection_required')
        if decision_at is not None and (decision_at.timestamp()%(60*spec.decision_minutes)
            or not timedelta()<=at-decision_at<=timedelta(seconds=spec.observation_max_age_seconds)):
            raise TargetError('target_prospective_clock_and_cadence_required')
        return release,spec,authority,risk_root,wallet_root,valued,at

    def record(self,release_id,decision_at):
        settings=self.settings;wallet=settings.trading_wallet_address;release_id=uuid.UUID(str(release_id));decision_at=when(decision_at)
        identity=uuid.uuid5(NAMESPACE,str(wallet)+str(release_id)+decision_at.isoformat())
        with RiskStore(self.dsn).transaction(wallet) as conn:
            old=conn.execute('SELECT * FROM execution_target WHERE id=%s',(identity,)).fetchone()
            if old:return cached(old)|{'deduplicated':True}
            release,spec,authority,risk_root,wallet_root,valued,_=self.scope(conn,release_id,decision_at=decision_at)
            original_source(settings,release,scratch=self.scratch)
            rows,gaps=inputs(conn,decision_at,spec);refs=references(rows)
            decision,target=calculate(settings,rows,gaps,decision_at,spec,valued['nav_lamports'])
            # Hashing/audit work must not refresh original clocks or outlive a
            # current restriction, wallet observation or changed pending intent.
            _,_,after,risk_after,wallet_after,_,_=self.scope(conn,release_id,decision_at=decision_at)
            if (after!=authority or risk_after['head_hash']!=risk_root['head_hash'] or wallet_after['head_hash']!=wallet_root['head_hash']):
                raise TargetError('target_original_admission_heads_changed')
            evidence={'version':'released_native_execution_target_v1','wallet':wallet,'release_id':str(release_id),
                'release_hash':release['manifest_hash'],'source_hash':release['source_hash'],'config_hash':release['config_hash'],
                'engineering_hash':settings_source(settings),'decision_at':decision_at.isoformat(),'input_refs':refs,
                'decision':decision,'target':target,'nav_lamports':str(valued['nav_lamports']),
                'authority_revision':authority['revision'],'authority_head_hash':authority['event_hash'],
                'risk_head_hash':risk_root['head_hash'],'wallet_head_hash':wallet_root['head_hash'],
                'signing_authorized':False,'submission_authorized':False,'trading_authorized':False}
            encoded=canonical(evidence).decode()
            if len(encoded.encode())>1024**2:raise TargetError('target_evidence_bound')
            conn.execute('''INSERT INTO execution_target(id,wallet,release_id,release_hash,source_hash,config_hash,
                decision_at,state,target_hash,target,canonical_target,evidence,canonical_evidence,evidence_hash)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                (identity,wallet,release_id,release['manifest_hash'],release['source_hash'],release['config_hash'],decision_at,
                decision['status'],target['id'] if target else None,Jsonb(target) if target else None,
                canonical({k:v for k,v in target.items() if k!='id'}).decode() if target else None,Jsonb(evidence),encoded,digest(evidence)))
            return cached(conn.execute('SELECT * FROM execution_target WHERE id=%s',(identity,)).fetchone())|{'deduplicated':False}

    def current(self,conn,intent_id):
        """Recompute original causal ranks in the caller's wallet transaction."""
        intent_id=uuid.UUID(str(intent_id))
        root=conn.execute('SELECT * FROM execution_intent WHERE id=%s FOR SHARE',(intent_id,)).fetchone()
        if root is None or root['phase'] not in ('reserved','quoted','simulated','signed','unresolved','failed','expired') or digest(root['intent'])!=root['intent_hash']:
            raise TargetError('target_original_persisted_intent_required')
        intent=root['intent'];target_hash=intent['targetVersion']
        if root['wallet']!=self.settings.trading_wallet_address or root['wallet']!=intent['wallet']:
            raise TargetError('target_original_wallet_required')
        row=conn.execute('SELECT * FROM execution_target WHERE target_hash=%s',(target_hash,)).fetchone()
        if row is None:raise TargetError('target_original_released_engine_receipt_required')
        if (row['state']!='formed' or intent['wallet']!=row['wallet'] or str(intent['release'])!=str(row['release_id'])
            or intent['side']!='buy' or intent['targetVersion']!=row['target_hash']):raise TargetError('target_original_intent_binding_required')
        return self.current_receipt(conn,row,intent_id=intent_id)

    def current_receipt(self,conn,row,*,intent_id=None):
        """Same original verification before or after structural reservation."""
        original=cached(row)
        if row['wallet']!=self.settings.trading_wallet_address or row['state']!='formed':
            raise TargetError('target_original_formed_configured_wallet_required')
        release,spec,authority,_,_,_,at=self.scope(conn,row['release_id'],decision_at=when(row['decision_at']),intent_id=intent_id)
        if not when(original['target']['decision_at'])<=at<when(original['target']['expires_at']):raise TargetError('target_original_expired')
        if (authority['revision']!=row['evidence']['authority_revision'] or authority['event_hash']!=row['evidence']['authority_head_hash']
            or release['manifest_hash']!=row['release_hash'] or row['evidence']['engineering_hash']!=settings_source(self.settings)):
            raise TargetError('target_current_original_authority_required')
        original_source(self.settings,release,scratch=self.scratch)
        rows,gaps=inputs(conn,when(row['decision_at']),spec)
        if references(rows)!=row['evidence']['input_refs']:raise TargetError('target_original_causal_catalog_changed')
        decision,target=calculate(self.settings,rows,gaps,when(row['decision_at']),spec,int(row['evidence']['nav_lamports']))
        if decision!=row['evidence']['decision'] or target!=row['target']:raise TargetError('target_original_engine_decision_changed')
        self.scope(conn,row['release_id'],decision_at=when(row['decision_at']),intent_id=intent_id)
        return target


def settings_source(settings):
    return activation.engineering_identity(settings.config_file.parent.parent)
