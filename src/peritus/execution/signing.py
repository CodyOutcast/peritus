"""Private transaction-bound signer; no network or transaction submission.

One wallet transaction holds owner/review/risk/original intent locks across the
fixed TypeScript crypto child and durable journal/receipt commit. Socket callers
will supply original IDs only; node and key paths belong to signer configuration.
"""
import base64
from datetime import timedelta,timezone
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import subprocess
import uuid

from psycopg.types.json import Jsonb
from solders.pubkey import Pubkey
from solders.signature import Signature

from peritus.execution import acceptance,activation,accounts,final_simulate,wallet_risk as risk
from peritus.execution.targets import TargetStore,when
from peritus.execution.wallet_risk_store import RiskStore,digest
from peritus.execution.wallet_ledger_store import LedgerStore
from peritus.execution.jupiter import BuildEvidence
from peritus.execution.quote_operations import from_row
from peritus.research import releases
from peritus.research.files import canonical,checksum


class SigningError(ValueError):pass


def effect_contract(intent):
    """Freeze effect bounds before quote/simulation, without a hash cycle."""
    return digest({'version':'admitted_execution_effects_v1',
        'intent':{key:value for key,value in intent.items() if key!='expectedEffectsHash'}})


def bps(value):
    """Ceil a nonnegative adverse fraction; never round a limit violation down."""
    value=max(Fraction(),value)*10000
    return min(10000,(value.numerator+value.denominator-1)//value.denominator)


def quote_quality(report,diagnostic,order,build):
    economics=diagnostic['amm_economic_comparison']
    if digest(economics)!=report['proof_hashes']['economics']:
        raise SigningError('signer_original_economic_proof_required')
    context=economics['context'];actual=report['actual_wallet_amounts']
    base=int(context['pre_base_reserve']);quote=int(context['effective_quote_reserve'])
    spent=int(actual['input_amount']);received=int(actual['output_amount'])
    if min(base,quote,spent,received)<=0:raise SigningError('signer_positive_economic_amounts_required')
    # Curve price impact excludes separately verified protocol fees. All actual
    # fees still enter the reservation and all-in economics checks below.
    curve=int(economics['comparison']['curve_quote']);units=int(economics['comparison']['base_amount'])
    if min(curve,units)<=0:raise SigningError('signer_positive_curve_amounts_required')
    impact=bps(Fraction(curve*base,units*quote)-1) if order.side=='buy' else 0
    deterioration=bps(1-Fraction(received,int(build.build.outAmount)))
    return {'quote_at':build.received_at.isoformat(),'impact_bps':impact,
        'deterioration_bps':deterioration,'slippage_bps':order.slippage_bps}


def wallet_prestate(state,candidate,diagnostic):
    """A fresh risk balance cannot authorize a different simulated wallet bank."""
    meta=diagnostic['result']['balance_metadata']
    if meta['pre_lamports'][0]!=state['wallet_lamports']:raise SigningError('signer_original_wallet_prebalance_changed')
    pre={candidate.resolved_accounts[r['account_index']]['pubkey']:r for r in meta['pre_tokens'] if r['owner']==state['wallet']}
    for address,row in pre.items():
        known=state['token_accounts'].get(address)
        if known is None or any(row[k]!=known[k] for k in ('mint','owner','program','decimals','amount')):
            raise SigningError('signer_original_owned_token_prestate_changed')
    for index,address in enumerate(row['pubkey'] for row in candidate.resolved_accounts):
        known=state['token_accounts'].get(address)
        if known is not None and (address not in pre or meta['pre_lamports'][index]!=known['lamports']):
            raise SigningError('signer_original_owned_account_prestate_changed')


def packet(root,events):
    # TS journal clocks use millisecond UTC. Preserve original SQL instant;
    # PostgreSQL intent creation is normalized as in pg's Date representation.
    root=root|{'id':str(root['id']),'created_at':root['created_at'].astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')}
    return {key:root[key] for key in ('id','identity_hash','wallet','intent','intent_hash','created_at','phase','sequence','head_hash','trading_authorized')},[
        {key:(str(row[key]) if key in ('id','intent_id') else row[key]) for key in
            ('id','intent_id','sequence','previous_hash','event_hash','canonical_payload','payload')} for row in events]


def verify_wire(wire,candidate,wallet):
    if set(wire)!={'transactionBase64','signatureBase64','wireHash'}:raise SigningError('signer_wire_fields')
    try:
        raw=base64.b64decode(wire['transactionBase64'],validate=True);sig=base64.b64decode(wire['signatureBase64'],validate=True)
        unsigned=base64.b64decode(candidate.transaction_base64,validate=True)
        if (len(raw)>1232 or len(sig)!=64 or raw[:1]!=b'\x01' or raw[1:65]!=sig
            or base64.b64encode(raw).decode()!=wire['transactionBase64'] or base64.b64encode(sig).decode()!=wire['signatureBase64']
            or raw[65:]!=unsigned[65:] or hashlib.sha256(raw).hexdigest()!=wire['wireHash']
            or not Signature.from_bytes(sig).verify(Pubkey.from_string(wallet),raw[65:])):raise ValueError()
    except (ValueError,TypeError):raise SigningError('signer_independent_exact_signature_required') from None


def check_guards(conn):
    intact=conn.execute('''SELECT NOT EXISTS(SELECT FROM (VALUES
      ('execution_signing','execution_signing_guard'),('execution_signing','execution_signing_permanent'),
      ('execution_intent','execution_intent_guard'),('execution_intent','execution_intent_permanent'),
      ('execution_journal','execution_journal_guard'),('execution_journal','execution_journal_permanent'),
      ('execution_journal','execution_signed_envelope_guard'),('execution_journal','execution_signing_atomic'),
      ('jupiter_build_operation','jupiter_intent_binding_guard'),
      ('execution_risk_event','execution_policy_adoption_guard'),('execution_risk_event','execution_policy_owner_atomic')) required(relation,name)
      WHERE NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('public.'||required.relation)
        AND tgname=required.name AND NOT tgisinternal AND tgenabled IN ('O','A')))
      AND NOT EXISTS(SELECT FROM (VALUES('execution_physical_signature_once'),('execution_one_active_wallet'),
        ('execution_signing_intent_id_attempt_key'),('execution_target_target_hash_key'),('execution_quote_attempt_once'),
        ('execution_one_adoption_per_week')) required(name)
        WHERE NOT EXISTS(SELECT FROM pg_index WHERE indexrelid=to_regclass('public.'||required.name)
          AND indisunique AND indisvalid AND indisready)) AS value''').fetchone()['value']
    if not intact:raise SigningError('signer_original_journal_and_receipt_guards_required')

def financial_originals(settings,conn,root,*,scratch='signing/source'):
    i=root['intent'];wallet=root['wallet'];release_id=uuid.UUID(i['release'])
    risks=RiskStore(settings.database_dsn);risk_root,state=risks.load(conn,wallet)
    risk_root,state=risks.value_in_transaction(conn,risk_root,state)
    authority=activation.ActivationStore(settings.database_dsn,settings.config_file.parent).current(conn,wallet,release_id,i['side'])
    if not authority['admitted']:raise SigningError('signer_current_owner_authority_required')
    release=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(release_id,)).fetchone();releases.verify(release)
    if i['policyHash']!=release['config_hash']:raise SigningError('signer_original_released_policy_required')
    target=TargetStore(settings,scratch=scratch).current(conn,root['id']) if i['side']=='buy' else None
    wallet_root,balances=LedgerStore(settings.database_dsn).load(conn,wallet)
    at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
    o=risk.observation(state['observation']) if state['observation'] else None
    if (o is None or o.version!='execution_risk_observation_v2' or not o.wallet_event_id or not o.complete or o.ledger_head_hash!=wallet_root['head_hash']
        or not o.observed_at<=at<=o.observed_at+timedelta(seconds=5)
        or not balances['history_complete'] or balances['reconciliation_required'] or balances['pending']
        or state['reconciliation_required'] or risk.policy_value(risk_root['manifest'],state)!=authority['policy']):
        raise SigningError('signer_current_original_wallet_and_policy_required')
    risks.pending(conn,wallet,o)
    return authority,release,target,risks,risk_root,state,wallet_root,balances,o,at


def current_originals(settings,conn,root,final_id,*,scratch='signing/source'):
    i=root['intent'];wallet=root['wallet']
    authority,release,target,risks,risk_root,state,wallet_root,balances,o,at=financial_originals(settings,conn,root,scratch=scratch)
    original=acceptance.original_at(conn,final_id,at,current=True,config=settings.config_file.parent)
    if original is None:raise SigningError('signer_current_original_whole_execution_required')
    report=original['report']
    if i['expectedEffectsHash']!=effect_contract(i):raise SigningError('signer_original_expected_effects_required')
    f=conn.execute('SELECT * FROM execution_final_simulation WHERE id=%s',(final_id,)).fetchone();final=final_simulate.cached(f)
    q=conn.execute('''SELECT q.*,p.packet AS core_packet FROM jupiter_request q JOIN execution_account_probe p ON p.request_id=q.id
        JOIN execution_simulation_attempt m ON m.probe_id=p.id WHERE m.id=%s''',(f['measurement_id'],)).fetchone()
    if min(q['core_packet']['anchor_slot'],final['diagnostic']['slot'])<o.slot:
        raise SigningError('signer_original_technical_bank_precedes_wallet')
    wallet_event=conn.execute('SELECT command FROM execution_wallet_event WHERE id=%s',(o.wallet_event_id,)).fetchone()
    bank_height=json.loads(wallet_event['command']['canonical_proof'])['core']['block'].get('blockHeight')
    if bank_height is not None and accounts.integer(final['diagnostic']['block_height'],1)<accounts.integer(bank_height,1,o.slot):
        raise SigningError('signer_original_technical_height_precedes_wallet')
    row=conn.execute('SELECT * FROM jupiter_build_operation WHERE id=%s',(q['operation_id'],)).fetchone()
    from peritus.execution.quote_operations import intent_binding
    attempt=conn.execute('SELECT payload FROM execution_journal WHERE intent_id=%s ORDER BY sequence DESC LIMIT 1',
        (root['id'],)).fetchone()['payload']['projection']['attempt']
    if not intent_binding(row,root,attempt):raise SigningError('signer_original_quote_attempt_binding_required')
    row=row|{key:when(row[key]) for key in ('decision_at','not_before','expires_at')}
    order=from_row(row);build=BuildEvidence.model_validate_json(canonical(q['evidence']))
    if not order.sender_tip_lamports:raise SigningError('signer_original_sender_tip_required')
    if (report['source_hash']!=release['source_hash'] or report['config_hash']!=release['config_hash']
        or report['wallet']!=wallet or order.wallet!=wallet or order.mint!=i['mint'] or order.side!=i['side']
        or order.amount!=int(i['amount']) or order.minimum_output!=int(i['minimumOutput'])
        or build.digest!=q['evidence_hash']):
        raise SigningError('signer_original_order_intent_binding_required')
    envelope=activation.Envelope.model_validate_json(canonical(activation.ActivationStore.root(conn)['execution_envelope']))
    for field,limit in (('maximumNetworkLamports',envelope.maximum_network_lamports),
        ('maximumRentLamports',envelope.maximum_rent_lamports),('maximumTipLamports',envelope.maximum_tip_lamports)):
        if int(i['limits'][field])>int(limit):raise SigningError('signer_original_owner_fee_envelope_required')
    costs=report['wallet_operating_costs']
    tip=int(costs.get('sender_tip_lamports','0'))
    if (tip!=order.sender_tip_lamports or tip>int(i['limits']['maximumTipLamports'])
        or int(costs['network_fee_lamports'])+tip>release['manifest']['configuration']['network_fee_lamports']):
        raise SigningError('signer_original_all_in_released_fee_budget_required')
    if (int(costs['network_fee_lamports'])>int(i['limits']['maximumNetworkLamports'])
        or int(costs['unrecovered_setup_lamports'])>int(i['limits']['maximumRentLamports'])
        or int(costs['minimum_native_cash_lamports'])>int(i['reservedLamports'])):
        raise SigningError('signer_original_operating_cost_reservation_required')
    wallet_prestate(balances,final['prepared'],final['diagnostic'])
    quality=quote_quality(report,final['diagnostic'],order,build)
    assessment=risks.assess_in_transaction(conn,wallet,root['id'],target,quality,config=settings.config_file.parent)
    if not assessment['numerically_admissible'] or not assessment['wallet_ledger_current']:
        raise SigningError('signer_current_original_risk_refused')
    risk_root=conn.execute('SELECT * FROM execution_risk_book WHERE wallet=%s FOR UPDATE',(wallet,)).fetchone()
    if i['side']=='buy':
        backup=conn.execute("SELECT * FROM service_status WHERE name='backup'").fetchone()
        if backup is None or backup['state']!='archived' or not timedelta()<=at-backup['updated_at']<=timedelta(minutes=30):
            raise SigningError('signer_recent_offhost_recovery_copy_required')
    return original,final,build,authority,assessment,wallet_root,risk_root


class SigningStore:
    def __init__(self,settings,node,key_path):
        self.settings=settings;self.node=Path(node);self.key_path=Path(key_path)
        project=settings.config_file.parent.parent.resolve()
        if (not self.node.is_absolute() or not self.key_path.is_absolute() or self.key_path!=self.key_path.resolve()
            or self.key_path.is_relative_to(project)):
            raise SigningError('signer_fixed_external_key_and_runtime_paths_required')
        runtime=json.loads((settings.config_file.parent/'research/transaction_runtime.json').read_text())
        if self.node.is_symlink() or checksum(self.node)!=runtime['node_binary_sha256']:
            raise SigningError('signer_pinned_node_runtime_required')

    def crypto(self,body):
        """Fixed argv, cleared environment, finite I/O; key contents never leave TS."""
        project=self.settings.config_file.parent.parent
        try:
            done=subprocess.run([str(self.node),str(project/'transactions/src/sign-helper.ts'),str(self.key_path)],
                input=canonical(body),capture_output=True,timeout=2,env={'LANG':'C.UTF-8'},cwd=project)
        except (OSError,subprocess.SubprocessError):raise SigningError('signer_crypto_process_failed') from None
        if done.returncode or len(done.stdout)>65536:raise SigningError('signer_crypto_process_refused')
        try:return json.loads(done.stdout)
        except (ValueError,TypeError):raise SigningError('signer_crypto_response_invalid') from None

    def originals(self,conn,root,final_id):
        return current_originals(self.settings,conn,root,final_id)

    def sign(self,intent_id,final_id,event_id):
        intent_id=uuid.UUID(str(intent_id));final_id=uuid.UUID(str(final_id));event_id=uuid.UUID(str(event_id))
        wallet=self.settings.trading_wallet_address;result=None;refused=None
        with RiskStore(self.settings.database_dsn).transaction(wallet) as conn:
            check_guards(conn)
            root=conn.execute('SELECT * FROM execution_intent WHERE id=%s FOR UPDATE',(intent_id,)).fetchone()
            if root is None or root['wallet']!=wallet:raise SigningError('signer_configured_original_intent_required')
            old=conn.execute('SELECT * FROM execution_signing WHERE event_id=%s',(event_id,)).fetchone()
            if old:
                if old['intent_id']!=intent_id or old['final_id']!=final_id:raise SigningError('signer_original_request_identity_reused')
                return self.cached(conn,old)|{'deduplicated':True}
            if root['intent'].get('version')!='execution_intent_v2':raise SigningError('signer_current_intent_contract_required')
            if root['phase']!='simulated':raise SigningError('signer_original_simulated_intent_required')
            events=conn.execute('SELECT * FROM execution_journal WHERE intent_id=%s ORDER BY sequence LIMIT 129',(intent_id,)).fetchall()
            try:
                original,final,build,authority,assessment,wallet_root,risk_root=self.originals(conn,root,final_id)
                candidate=final['prepared'];root_packet,event_packet=packet(root,events)
                expected={'wallet':wallet,'quoteHash':build.digest,'messageHash':candidate.message_hash,
                    'unsignedWireHash':candidate.wire_hash,'effectsHash':root['intent']['expectedEffectsHash'],
                    'lastValidBlockHeight':candidate.last_valid_block_height}
                at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
                body={'root':root_packet,'events':event_packet,'expected':expected,'unsignedBase64':candidate.transaction_base64,
                    'at':at.isoformat(timespec='milliseconds').replace('+00:00','Z')}
                signed=self.crypto(body);verify_wire(signed['wire'],candidate,wallet)
                payload=signed['payload'];encoded=canonical(payload).decode();h=hashlib.sha256((root['head_hash']+'\n'+encoded).encode()).hexdigest()
                if (signed['canonical_payload']!=encoded or signed['event_hash']!=h or payload['at']!=body['at']
                    or payload['command']!={'kind':'signed','wire':signed['wire']}):raise SigningError('signer_original_transition_response_changed')
                # The original clocks continue to age during crypto. Locks stay
                # held; rederive current inputs before storing or returning bytes.
                after=self.originals(conn,root,final_id)
                if any(after[n]!=prior for n,prior in ((0,original),(3,authority),(5,wallet_root),(6,risk_root))):
                    raise SigningError('signer_original_authority_heads_changed')
                conn.execute('''INSERT INTO execution_journal(id,intent_id,sequence,previous_hash,payload,canonical_payload,event_hash)
                    VALUES(%s,%s,%s,%s,%s,%s,%s)''',(event_id,intent_id,root['sequence']+1,root['head_hash'],Jsonb(payload),encoded,h))
                proof={'version':'original_execution_signing_v1','intent_id':str(intent_id),'final_id':str(final_id),'event_id':str(event_id),
                    'attempt':payload['projection']['attempt'],'authority_revision':authority['revision'],'authority_head_hash':authority['event_hash'],
                    'wallet_head_hash':wallet_root['head_hash'],'risk_head_hash':risk_root['head_hash'],'technical_report_hash':original['report_hash'],
                    'target_hash':root['intent']['targetVersion'],'signed_wire_hash':signed['wire']['wireHash'],'message_hash':candidate.message_hash,
                    'signed_at':payload['at'],'submission_authorized':False,'trading_authorized':False}
                conn.execute('''INSERT INTO execution_signing(event_id,intent_id,final_id,attempt,evidence,canonical_evidence,evidence_hash)
                    VALUES(%s,%s,%s,%s,%s,%s,%s)''',(event_id,intent_id,final_id,proof['attempt'],Jsonb(proof),canonical(proof).decode(),digest(proof)))
                result={'event_id':str(event_id),'wire':signed['wire'],'evidence_hash':digest(proof),'deduplicated':False,
                    'submission_authorized':False,'trading_authorized':False}
            except ValueError as exc:
                # Commit any independently observed risk stop; a refused signature
                # must not roll a newly latched valuation back out of history.
                refused=exc
        if refused:raise refused
        return result

    @staticmethod
    def cached(conn,row):
        event=conn.execute('SELECT * FROM execution_journal WHERE id=%s',(row['event_id'],)).fetchone();proof=row['evidence']
        if (event is None or canonical(proof).decode()!=row['canonical_evidence'] or digest(proof)!=row['evidence_hash']
            or not conn.execute('SELECT execution_signing_valid(s) AS value FROM execution_signing s WHERE event_id=%s',(row['event_id'],)).fetchone()['value']
            or proof['signed_wire_hash']!=event['payload']['command']['wire']['wireHash']):
            raise SigningError('signer_original_receipt_changed')
        original=conn.execute('SELECT * FROM execution_final_simulation WHERE id=%s',(row['final_id'],)).fetchone()
        root=conn.execute('SELECT wallet FROM execution_intent WHERE id=%s',(row['intent_id'],)).fetchone()
        verify_wire(event['payload']['command']['wire'],final_simulate.cached(original)['prepared'],root['wallet'])
        return {'event_id':str(row['event_id']),'wire':event['payload']['command']['wire'],'evidence_hash':row['evidence_hash'],
            'submission_authorized':False,'trading_authorized':False}
