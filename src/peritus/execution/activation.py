"""Owner-issued execution authority in the existing control root.

No key read, provider call, signing, submission, service start or source deploy.
An envelope is explicit bounded authority; current original gates remain separate.
"""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from typing import Literal
import uuid

from pydantic import Field,model_validator
from psycopg.types.json import Jsonb

from peritus.execution import accounts,wallet_risk as risk
from peritus.execution.jupiter import Record,Address,Identity
from peritus.execution.wallet_risk_store import RiskStore,digest
from peritus.execution.wallet_ledger_store import LedgerStore
from peritus.operations.research_control import identities
from peritus.research import releases,revalidation
from peritus.research.revalidation_spec import RevalidationSpec
from peritus.research.files import canonical,checksum


def engineering_identity(project):
    """Funded authority binds both implemented languages and frozen dependencies.

    The research source identity keeps its existing archive format. An old
    Python-only approval cannot authorize new or changed transaction code.
    """
    project=Path(project)
    files=[*(project/'transactions/src').glob('*.ts'),
        *[project/'transactions'/name for name in ('package.json','package-lock.json','tsconfig.json','.npmrc')]]
    return digest({'version':'execution_engineering_source_v2','python_and_configuration':identities(project)[0],
        'transactions':{str(path.relative_to(project)):checksum(path) for path in sorted(files)}})


class ActivationError(ValueError):pass


def revision(value):
    if type(value) is not int or not 0<=value<2**63-1:raise ActivationError('activation_exact_revision_required')
    return value


class Envelope(Record):
    version:Literal['execution_envelope_v1']='execution_envelope_v1'
    wallet:Address
    engineering_hash:Identity
    releases:dict[uuid.UUID,Identity]=Field(min_length=1,max_length=100)
    maximum_capital_lamports:risk.Amount
    policy:risk.Policy
    maximum_network_lamports:risk.Amount
    maximum_rent_lamports:risk.Amount
    maximum_tip_lamports:risk.Amount

    @model_validator(mode='after')
    def amounts(self):
        if not int(self.maximum_capital_lamports):raise ActivationError('activation_positive_capital_envelope_required')
        if (int(self.policy.minimum_cash_lamports)>=int(self.maximum_capital_lamports)
            or int(self.policy.maximum_operation_lamports)>int(self.maximum_capital_lamports)):
            raise ActivationError('activation_policy_exceeds_capital_envelope')
        if any(int(x)>10**8 for x in (self.maximum_network_lamports,self.maximum_rent_lamports,self.maximum_tip_lamports)):
            raise ActivationError('activation_fee_envelope_bound')
        return self


def effective_policy(configuration,envelope):
    """The exact released policy may tighten the approved ceiling, never widen it."""
    p=risk.Policy(top_n=configuration['top_n'],normalization=configuration['normalization'],
        token_allocation_bps=configuration['token_allocation_bps'],maximum_drawdown_bps=configuration['maximum_drawdown_bps'],
        minimum_cash_lamports=str(configuration['minimum_cash_units']),
        maximum_operation_lamports=str(configuration['maximum_operation_lamports']))
    ceiling=envelope.policy
    if (p.normalization!=ceiling.normalization or p.top_n>ceiling.top_n
        or p.token_allocation_bps>ceiling.token_allocation_bps or p.maximum_drawdown_bps>ceiling.maximum_drawdown_bps
        or int(p.minimum_cash_lamports)<int(ceiling.minimum_cash_lamports)
        or int(p.maximum_operation_lamports)>int(ceiling.maximum_operation_lamports)
        or configuration['network_fee_lamports']>int(envelope.maximum_network_lamports)
        or configuration['account_rent_lamports']>int(envelope.maximum_rent_lamports)):
        raise ActivationError('activation_release_exceeds_owner_envelope')
    return p


def guards(conn):
    row=conn.execute('''SELECT NOT EXISTS(SELECT FROM (VALUES
        ('control','execution_control_root_guard'),('control','execution_control_root_permanent'),('execution_control_event','execution_control_event_guard'),
        ('execution_control_event','execution_control_event_permanent'),
        ('execution_source_review','execution_source_review_guard'),('execution_source_review','execution_source_review_permanent'),
        ('strategy_release','strategy_release_guard'),('strategy_release','strategy_release_permanent'),
        ('strategy_qualification','strategy_qualification_guard'),('strategy_qualification','strategy_qualification_permanent'),
        ('strategy_qualification','qualification_batch_selection'),
        ('strategy_revalidation','strategy_revalidation_guard'),('strategy_revalidation','strategy_revalidation_permanent'),
        ('research_job_result','research_job_result_permanent'),('research_job_result','research_job_result_guard'),
        ('execution_wallet_event','execution_wallet_event_guard'),('execution_wallet_event','execution_wallet_event_permanent'),
        ('execution_wallet_book','execution_wallet_book_guard'),('execution_wallet_book','execution_wallet_book_permanent'),
        ('execution_wallet_receipt','execution_wallet_receipt_guard'),('execution_wallet_receipt','execution_wallet_receipt_permanent'),
        ('execution_risk_book','execution_risk_book_guard'),('execution_risk_book','execution_risk_book_permanent'),
        ('execution_risk_event','execution_risk_event_guard'),('execution_risk_event','execution_risk_wallet_source_guard'),
        ('execution_risk_event','execution_policy_adoption_guard'),('execution_risk_event','execution_policy_owner_atomic'),
        ('execution_risk_event','execution_risk_event_permanent')) r(relation,name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||r.relation)
          AND t.tgname=r.name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A'))) AS intact''').fetchone()
    if not row['intact']:raise ActivationError('activation_original_guards_missing')


def release(conn,identity,envelope):
    row=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(identity,)).fetchone()
    if row is None:raise ActivationError('activation_original_release_required')
    value=releases.verify(row)
    if envelope.releases.get(uuid.UUID(str(identity)))!=row['manifest_hash']:
        raise ActivationError('activation_release_outside_exact_owner_envelope')
    return row,effective_policy(value['configuration'],envelope)


def daily(conn,identity,at):
    """Recompute original fixed-rule assessment, including its complete report."""
    row=conn.execute('''SELECT a.*,j.state AS job_state,j.revalidation_spec,r.report,r.report_hash AS original_report_hash
        FROM strategy_revalidation a JOIN research_run_job j ON j.id=a.job_id
        JOIN research_job_result r ON r.job_id=j.id WHERE a.release_id=%s AND a.ends_at=%s''',
        (identity,revalidation.latest_end(at))).fetchone()
    if row is None:raise ActivationError('activation_current_daily_revalidation_required')
    spec=RevalidationSpec.model_validate(row['revalidation_spec'])
    original=revalidation.assess(row['report'],spec,job_id=row['job_id'],report_hash=row['original_report_hash'])
    if (row['job_state']!='completed' or row['assessment_hash']!=digest(row['assessment']) or original!=row['assessment']
        or not original['eligible'] or row['report_hash']!=row['original_report_hash']
        or not timedelta()<=at-row['created_at']<=timedelta(hours=36)
        or not timedelta()<=at-row['ends_at']<=timedelta(hours=36)):
        raise ActivationError('activation_original_daily_eligibility_required')
    return {'job_id':str(row['job_id']),'assessment_hash':row['assessment_hash'],'report_hash':row['report_hash'],
        'ends_at':row['ends_at'].astimezone(timezone.utc).isoformat()}


def monitoring(conn,at):
    from peritus.operations.monitor import funded_ready
    row=conn.execute("SELECT state,updated_at,details FROM service_status WHERE name='collection_monitor'").fetchone()
    if not funded_ready(row,at):raise ActivationError('activation_current_external_monitoring_required')


class ActivationStore:
    def __init__(self,dsn,config=None):
        self.dsn=dsn;self.config=Path(config or Path(__file__).resolve().parents[3]/'config')

    @staticmethod
    def root(conn,*,lock=False):
        guards(conn)
        root=conn.execute('SELECT * FROM control WHERE singleton'+(' FOR UPDATE' if lock else '')).fetchone()
        if root['execution_revision']:
            row=conn.execute('SELECT * FROM execution_control_event WHERE revision=%s',(root['execution_revision'],)).fetchone()
            if row is None:raise ActivationError('activation_original_control_head_missing')
            body={key:(str(row[key]) if key=='id' else row[key]) for key in
                ('id','wallet','revision','previous_hash','command','evidence','state')}
            state=row['state']
            if (canonical(body).decode()!=row['canonical_event'] or digest(body)!=row['event_hash']
                or row['event_hash']!=root['execution_head_hash'] or state!=ActivationStore.state(root)):
                raise ActivationError('activation_original_control_changed')
        return root

    @staticmethod
    def state(root):
        return {'version':'execution_authority_v1','wallet':root['execution_wallet'],'mode':root['execution_mode'],
            'capital_lamports':str(root['authorized_capital']),
            'release_id':str(root['execution_release_id']) if root['execution_release_id'] else None,
            'envelope':root['execution_envelope'],'engineering_hash':root['execution_engineering_hash'],
            'signing_authorized':False,'submission_authorized':False}

    @staticmethod
    def old(conn,identity,command):
        row=conn.execute('SELECT * FROM execution_control_event WHERE id=%s',(identity,)).fetchone()
        if row:
            if row['command']!=command:raise ActivationError('activation_request_identity_reused')
            body={key:(str(row[key]) if key=='id' else row[key]) for key in
                ('id','wallet','revision','previous_hash','command','evidence','state')}
            if canonical(body).decode()!=row['canonical_event'] or digest(body)!=row['event_hash']:
                raise ActivationError('activation_original_receipt_changed')
            return {'id':str(row['id']),'revision':row['revision'],'event_hash':row['event_hash'],'state':row['state'],'deduplicated':True}
        return None

    @staticmethod
    def append(conn,root,identity,command,state,evidence):
        body={'id':str(identity),'wallet':state['wallet'],'revision':root['execution_revision']+1,
            'previous_hash':root['execution_head_hash'],'command':command,'evidence':evidence,'state':state}
        h=digest(body)
        conn.execute('''INSERT INTO execution_control_event(id,wallet,revision,previous_hash,command,evidence,state,canonical_event,event_hash)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(identity,state['wallet'],body['revision'],body['previous_hash'],
            Jsonb(command),Jsonb(evidence),Jsonb(state),canonical(body).decode(),h))
        return {'id':str(identity),'revision':body['revision'],'event_hash':h,'state':state,'deduplicated':False}

    def approve(self,identity,expected_revision,value):
        expected_revision=revision(expected_revision)
        envelope=Envelope.model_validate_json(canonical(value));identity=uuid.UUID(str(identity))
        command={'action':'approve_envelope','expected_revision':expected_revision,'envelope':envelope.model_dump(mode='json')}
        with RiskStore(self.dsn).transaction(envelope.wallet) as conn:
            prior=self.old(conn,identity,command)
            if prior:return prior
            root=self.root(conn,lock=True)
            if root['execution_revision']!=expected_revision:raise ActivationError('activation_revision_changed')
            engineering=engineering_identity(self.config.parent)
            if envelope.engineering_hash!=engineering:raise ActivationError('activation_exact_installed_engineering_required')
            if root['execution_wallet'] and root['execution_wallet']!=envelope.wallet:raise ActivationError('activation_wallet_is_permanent')
            if root['execution_mode'] not in ('disabled','shadow'):raise ActivationError('activation_restrict_and_reconcile_before_envelope_change')
            if root['execution_release_id'] and root['execution_release_id'] not in envelope.releases:
                raise ActivationError('activation_envelope_must_retain_original_champion')
            for identity_release in envelope.releases:release(conn,identity_release,envelope)
            evidence={'release_hashes':envelope.model_dump(mode='json')['releases']}
            state={'version':'execution_authority_v1','wallet':envelope.wallet,'mode':'disabled','capital_lamports':'0',
                'release_id':str(root['execution_release_id']) if root['execution_release_id'] else None,
                'envelope':envelope.model_dump(mode='json'),'engineering_hash':engineering,
                'signing_authorized':False,'submission_authorized':False}
            return self.append(conn,root,identity,command,state,evidence)

    def activate(self,wallet,identity,expected_revision,release_id,capital_lamports):
        expected_revision=revision(expected_revision)
        wallet=risk.public_key(wallet);identity=uuid.UUID(str(identity));release_id=uuid.UUID(str(release_id))
        capital=risk.unsigned(capital_lamports)
        command={'action':'activate','wallet':wallet,'expected_revision':expected_revision,'release_id':str(release_id),'capital_lamports':capital}
        with RiskStore(self.dsn).transaction(wallet) as conn:
            prior=self.old(conn,identity,command)
            if prior:return prior
            root=self.root(conn,lock=True);envelope=Envelope.model_validate_json(canonical(root['execution_envelope']))
            if root['execution_revision']!=expected_revision:raise ActivationError('activation_revision_changed')
            if root['execution_mode'] not in ('disabled','shadow','halted'):raise ActivationError('activation_current_mode_refused')
            if root['execution_release_id'] and root['execution_release_id']!=release_id:
                raise ActivationError('activation_original_champion_requires_weekly_handover')
            engineering=engineering_identity(self.config.parent)
            if wallet!=envelope.wallet or engineering!=envelope.engineering_hash:raise ActivationError('activation_current_owner_source_required')
            if not 0<int(capital)<=int(envelope.maximum_capital_lamports):raise ActivationError('activation_capital_outside_envelope')
            selected,policy=release(conn,release_id,envelope)
            risk_root,state=RiskStore(self.dsn).load(conn,wallet);wallet_root,balances=LedgerStore(self.dsn).load(conn,wallet)
            at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
            if (risk.policy_value(risk_root['manifest'],state)!=policy.model_dump(mode='json') or state['reconciliation_required']
                or state['latched_reasons'] or RiskStore.missing_original(conn,wallet)):
                raise ActivationError('activation_original_policy_or_persistent_risk_stop')
            o=risk.observation(state['observation']) if state['observation'] else None
            if (o is None or o.wallet_event_id is None or o.ledger_head_hash!=wallet_root['head_hash'] or not o.complete
                or not o.observed_at<=at<=o.observed_at+timedelta(seconds=5)
                or not balances['history_complete'] or balances['reconciliation_required'] or balances['pending']
                or any(int(p['units']) for p in balances['positions'].values()) or o.holdings or o.pending
                or not int(policy.minimum_cash_lamports)<int(o.cash_lamports)<=int(capital)):
                raise ActivationError('activation_fresh_flat_original_wallet_required')
            monitoring(conn,at)
            eligibility=daily(conn,release_id,at)
            evidence={'release_hash':selected['manifest_hash'],'daily_eligible':True,'daily':eligibility,
                'wallet_event_id':str(o.wallet_event_id),'wallet_head_hash':wallet_root['head_hash'],
                'risk_head_hash':risk_root['head_hash'],'risk_policy_hash':digest(policy.model_dump(mode='json'))}
            value=self.state(root)|{'mode':'funded','capital_lamports':capital,'release_id':str(release_id)}
            return self.append(conn,root,identity,command,value,evidence)

    def restrict(self,wallet,identity,expected_revision,mode):
        expected_revision=revision(expected_revision)
        if mode not in ('disabled','shadow','reduce_only','halted'):raise ActivationError('activation_restriction_only')
        wallet=risk.public_key(wallet);identity=uuid.UUID(str(identity))
        command={'action':'restrict','wallet':wallet,'expected_revision':expected_revision,'mode':mode}
        with RiskStore(self.dsn).transaction(wallet) as conn:
            prior=self.old(conn,identity,command)
            if prior:return prior
            root=self.root(conn,lock=True)
            if root['execution_revision']!=expected_revision:raise ActivationError('activation_revision_changed')
            if root['execution_wallet']!=wallet:raise ActivationError('activation_original_wallet_required')
            if mode in ('disabled','shadow'):
                _,s=LedgerStore(self.dsn).load(conn,wallet)
                at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
                observed=accounts.stamp(s['reconciled']['observed_at']) if s.get('reconciled') else None
                if (not s['history_complete'] or s['reconciliation_required'] or observed is None
                    or not observed<=at<=observed+timedelta(seconds=5) or s['pending']
                    or any(int(p['units']) for p in s['positions'].values()) or conn.execute(
                    "SELECT 1 FROM execution_intent WHERE wallet=%s AND phase NOT IN ('finalized','cancelled')",(wallet,)).fetchone()):
                    raise ActivationError('activation_disable_requires_flat_use_reduce_only_or_halt')
            value=self.state(root)|{'mode':mode}
            if mode in ('disabled','shadow'):value['capital_lamports']='0'
            return self.append(conn,root,identity,command,value,{'restriction_only':True})

    def current(self,conn,wallet,release_id,side):
        """Fresh authority scope for the independent signer/submitter gates.

        This alone grants no signature: intent/reservation, full technical and
        current wallet/risk checks remain mandatory in the caller transaction.
        Old current results must never be cached as a later permission.
        """
        if side not in ('buy','sell'):raise ActivationError('activation_side')
        wallet=risk.public_key(wallet)
        conn.execute('SELECT pg_advisory_xact_lock(71933540,hashtext(%s))',(wallet,))
        root=self.root(conn,lock=True);reasons=[]
        if root['execution_wallet']!=wallet or root['execution_release_id']!=uuid.UUID(str(release_id)):
            reasons.append('original_activated_wallet_release_required')
        if root['execution_mode'] not in (('funded',) if side=='buy' else ('funded','reduce_only')) or root['authorized_capital']<=0:
            reasons.append('execution_mode_or_capital_refused')
        envelope=Envelope.model_validate_json(canonical(root['execution_envelope'])) if root['execution_envelope'] else None
        if envelope is None:return {'scope':'current_execution_authority_v1','admitted':False,
            'reasons':['owner_envelope_missing',*reasons],'signing_authorized':False,'submission_authorized':False}
        engineering=engineering_identity(self.config.parent)
        if engineering!=root['execution_engineering_hash'] or engineering!=envelope.engineering_hash:
            reasons.append('current_owner_engineering_required')
        selected,policy=release(conn,release_id,envelope)
        daily_evidence=None
        if side=='buy':
            at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
            try:monitoring(conn,at)
            except ValueError:reasons.append('current_external_monitoring_required')
            try:daily_evidence=daily(conn,release_id,at)
            except ValueError:reasons.append('current_original_daily_eligibility_required')
        return {'scope':'current_execution_authority_v1','admitted':not reasons,'reasons':reasons,
            'revision':root['execution_revision'],'event_hash':root['execution_head_hash'],
            'wallet':wallet,'release_id':str(release_id),'release_hash':selected['manifest_hash'],
            'mode':root['execution_mode'],'capital_lamports':str(root['authorized_capital']),
            'policy':policy.model_dump(mode='json'),'daily':daily_evidence,
            'signing_authorized':False,'submission_authorized':False}
