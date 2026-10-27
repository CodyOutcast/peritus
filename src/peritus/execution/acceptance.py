"""Whole unsigned effect checks under an original owner-reviewed trust contract.

Program byte identity and RPC runtime declarations do not prove safe behavior.
The owner review supplies the explicit behavior/source trust boundary, and the
verifier rederives every financial/recipient/postcondition from original facts.
Neither this review nor technical acceptance grants signing or capital.
"""
from datetime import datetime,timedelta,timezone
import hashlib
from pathlib import Path
from typing import Literal
import json
import re

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from pydantic import Field,model_validator

from peritus.execution import accounts,programs,program_probe,simulate,simulation,compute,native_flows,token_flows
from peritus.execution import effect_accounts,trade_bounds,wallet_boundary,amm_economics,statements,instruction_policy
from peritus.execution.jupiter import Record,Identity,Address,raw_amount
from peritus.research.files import canonical


class AcceptanceError(ValueError):pass


def verifier_identity(config):
    return accounts.digest([simulate.review_hash(config),program_probe.verifier_identity(config),
        hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        *[hashlib.sha256((Path(config).parent/name).read_bytes()).hexdigest() for name in ('pyproject.toml','uv.lock')]])


class Runtime(Record):
    contract:Literal['trusted_agave_rpc_execution_v1']='trusted_agave_rpc_execution_v1'
    solana_core:str=Field(pattern=r'^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}(?:-[a-zA-Z0-9.-]{1,40})?$',max_length=64)
    feature_set:int=Field(strict=True,ge=0,le=2**32-1)
    # This refers to the external node/operator contract and review, never an
    # executable hash inferred from a self-reported RPC version string.
    provider_contract_evidence_hash:Identity
    native_semantics_evidence_hash:Identity


class Review(Record):
    version:Literal['owner_execution_semantics_v1']='owner_execution_semantics_v1'
    scope:Literal['unsigned_execution_acceptance_only']='unsigned_execution_acceptance_only'
    source_hash:Identity
    verifier_hash:Identity
    reviewed_at:datetime
    expires_at:datetime
    admission:Literal['enabled','paused']='enabled'
    program_deployments:programs.Review
    program_behavior_evidence:dict[Address,Identity]=Field(min_length=1,max_length=8)
    runtime:Runtime
    # Fixed supported behavior, not a model-defined policy/plugin mechanism.
    financial_profile:Literal['canonical_sol_pump_v1_exact_effects']='canonical_sol_pump_v1_exact_effects'
    pool_field_invariant:Literal['v1_preserves_virtual_reserves_and_fee_buckets']='v1_preserves_virtual_reserves_and_fee_buckets'
    buyback_split_rule:Literal['endpoint_only','floor_aggregate_protocol_share','ceil_aggregate_protocol_share']='endpoint_only'
    buyback_split_evidence_hash:Identity|None=None
    signing_authorized:Literal[False]=False
    trading_authorized:Literal[False]=False

    @model_validator(mode='after')
    def identities(self):
        if self.reviewed_at.tzinfo is None or self.reviewed_at.utcoffset().total_seconds()!=0:raise AcceptanceError('execution_review_utc')
        if self.expires_at.tzinfo is None or self.expires_at.utcoffset().total_seconds()!=0:raise AcceptanceError('execution_review_utc')
        if not self.reviewed_at<self.expires_at<=self.reviewed_at+timedelta(days=31):raise AcceptanceError('execution_review_expiry')
        if self.buyback_split_rule!='endpoint_only' and self.buyback_split_evidence_hash is None:
            raise AcceptanceError('execution_exact_split_review_required')
        if self.program_deployments.reviewed_at>self.reviewed_at:raise AcceptanceError('execution_program_review_clock')
        required={key for key,pin in self.program_deployments.pins.items() if pin.kind!='native'}
        if set(self.program_behavior_evidence)!=required:raise AcceptanceError('execution_behavior_review_program_set')
        return self

    @property
    def digest(self):return accounts.digest(self.model_dump(mode='json'))


def runtime_matches(value,review):
    if not isinstance(value,dict) or set(value)!={'solana-core','feature-set'}:return False
    return (type(value['feature-set']) is int and value['feature-set']==review.runtime.feature_set
        and value['solana-core']==review.runtime.solana_core)


def runtime_declaration(value):
    if (not isinstance(value,dict) or set(value)!={'solana-core','feature-set'} or not isinstance(value['solana-core'],str)
        or not re.fullmatch(r'[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}(?:-[a-zA-Z0-9.-]{1,40})?',value['solana-core'])
        or (value['feature-set'] is not None and (type(value['feature-set']) is not int or not 0<=value['feature-set']<=2**32-1))):
        raise AcceptanceError('execution_runtime_declaration_schema')
    return value.copy()


def approve(dsn,value):
    """Owner-only durable review/pausing; no deployment or funded activation."""
    review=Review.model_validate_json(canonical(value));encoded=canonical(review.model_dump(mode='json')).decode()
    with psycopg.connect(dsn,row_factory=dict_row) as conn:
        conn.execute('SET LOCAL synchronous_commit=on')
        old=conn.execute('SELECT * FROM execution_semantics_review WHERE hash=%s',(review.digest,)).fetchone()
        if old:
            if old['canonical_review']!=encoded:raise AcceptanceError('execution_original_review_changed')
            return review.digest
        conn.execute('''INSERT INTO execution_semantics_review(hash,source_hash,verifier_hash,review,canonical_review)
            VALUES(%s,%s,%s,%s,%s) ON CONFLICT(hash) DO NOTHING''',
            (review.digest,review.source_hash,review.verifier_hash,Jsonb(review.model_dump(mode='json')),encoded))
    return review.digest


def original_review(row):
    if row is None:raise AcceptanceError('execution_owner_review_missing')
    value=Review.model_validate_json(row['canonical_review'])
    if (value.model_dump(mode='json')!=row['review'] or canonical(row['review']).decode()!=row['canonical_review']
        or value.digest!=row['hash'] or value.source_hash!=row['source_hash'] or value.verifier_hash!=row['verifier_hash']):
        raise AcceptanceError('execution_original_review_changed')
    return value


def _query(sql,params=(),*,many=False):
    return (yield sql,params,many)


async def _read_async(conn,reader):
    """Drive the same ordered SQL/evidence loader on an async connection."""
    rows=None
    try:
        while True:
            try:sql,params,many=reader.send(rows)
            except StopIteration as done:return done.value
            cursor=await conn.execute(sql,params)
            rows=await cursor.fetchall() if many else await cursor.fetchone()
    finally:reader.close()


def _read_sync(conn,reader):
    """Use the caller's existing journal transaction; no thread or second DB."""
    rows=None
    try:
        while True:
            try:sql,params,many=reader.send(rows)
            except StopIteration as done:return done.value
            cursor=conn.execute(sql,params)
            rows=cursor.fetchall() if many else cursor.fetchone()
    finally:reader.close()


async def load_review(conn,identity,order,build,config,*,at=None,lock=True):
    review,_=await _read_async(conn,_review(identity,order,build,config,at=at,lock=lock))
    return review


def _review(identity,order,build,config,*,at=None,lock=True):
    intact=(yield from _query('''SELECT NOT EXISTS(SELECT FROM (VALUES
        ('execution_semantics_review','execution_semantics_review_guard'),
        ('execution_semantics_review','execution_semantics_review_permanent'),
        ('execution_acceptance','whole_execution_acceptance_guard'),('execution_acceptance','execution_acceptance_permanent'),
        ('execution_final_simulation','execution_final_guard'),('execution_final_simulation','execution_final_permanent'),
        ('execution_final_simulation','final_execution_semantics_guard'),
        ('execution_program_probe','execution_program_guard'),('execution_program_probe','execution_program_permanent'),
        ('execution_program_data','execution_program_data_permanent')) r(table_name,trigger_name)
        WHERE NOT EXISTS(SELECT FROM pg_trigger t WHERE t.tgrelid=to_regclass('public.'||r.table_name)
          AND t.tgname=r.trigger_name AND NOT t.tgisinternal AND t.tgenabled IN ('O','A'))) AS intact'''))
    if not intact['intact']:raise AcceptanceError('execution_original_guards_missing')
    at=at or ((yield from _query('SELECT clock_timestamp() AS at')))['at']
    if lock:
        yield from _query('SELECT pg_advisory_xact_lock(71933542,hashtext(%s))',(order.source_hash,))
        at=max(at,(yield from _query('SELECT clock_timestamp() AS at'))['at'])
    row=(yield from _query('SELECT * FROM execution_semantics_review WHERE hash=%s',(identity,)))
    review=original_review(row)
    latest=yield from _query('SELECT hash FROM execution_semantics_review WHERE source_hash=%s'+
        ('' if lock else ' AND created_at<=%s')+' ORDER BY revision DESC LIMIT 1',(order.source_hash,) if lock else (order.source_hash,at))
    if (review.source_hash!=order.source_hash or review.verifier_hash!=verifier_identity(config)
        or latest is None or latest['hash']!=identity or review.admission!='enabled' or review.expires_at<=at
        or row['created_at']>build.request_started_at):raise AcceptanceError('execution_current_prospective_owner_review_required')
    programs.reviewed(review.program_deployments,build,now=at)
    return review,at


def assess(order,build,core,limits,parent,measurement,candidate,diagnostic,program_packet,review,*,config,now=None):
    """Recompute original final effects; do not trust supplied success subreports.

    The durable caller must load an owner-approved review predating the quote.
    This pure function assumes that trusted input boundary; it cannot approve it.
    """
    now=now or datetime.now(timezone.utc);pending=set();violations=set()
    review=Review.model_validate_json(review.model_dump_json())
    if review.source_hash!=order.source_hash or review.verifier_hash!=verifier_identity(config):
        raise AcceptanceError('execution_review_source_or_verifier')
    if review.reviewed_at>build.request_started_at:raise AcceptanceError('execution_review_must_precede_quote')
    if review.admission!='enabled' or now>=review.expires_at:pending.add('execution_owner_review_inactive')
    expected={'version':'unsigned_final_compute_diagnostic_v1','candidate_hash':candidate.digest,'order_hash':order.digest,
        'build_hash':build.digest,'packet_hash':accounts.digest(core)}
    if any(diagnostic.get(k)!=v for k,v in expected.items()):raise AcceptanceError('execution_original_final_identity')
    if any(diagnostic.get(k) is not False for k in ('effects_verified','fill_authorized','signing_authorized','submission_authorized')):
        raise AcceptanceError('execution_unsigned_original_authority')
    start=accounts.stamp(diagnostic['started_at']);end=accounts.stamp(diagnostic['received_at'])
    if not start<=end<=now:raise AcceptanceError('execution_original_clock')
    compute.verify(candidate,parent,measurement,order,build,core,limits,config=config,now=end)
    if now>=candidate.valid_until or (now-end).total_seconds()>5:pending.add('execution_observation_stale')
    code=programs.verify(order,build,core,limits,review.program_deployments,program_packet,config,now=end)
    if accounts.stamp(program_packet['received_at'])>start:raise AcceptanceError('execution_program_observation_must_precede_simulation')
    runtime=diagnostic.get('runtime_observations')
    if not isinstance(runtime,dict) or set(runtime)!={'review_hash','before','after','matches_review'} or runtime['review_hash']!=review.digest:
        pending.add('approved_runtime_observations_missing')
    elif not all(runtime_matches(runtime[name],review) for name in ('before','after')):
        violations.add('reviewed_rpc_runtime_changed')
    result=diagnostic['result']
    trace=simulation.trace_diagnostics(order,build,core,limits,candidate,result,config,now=end)
    native=native_flows.reconcile(candidate,result,trace,order,limits)
    post=effect_accounts.reconcile(candidate,result,native)
    tokens=token_flows.reconcile(candidate,result,trace,native)
    bounds=trade_bounds.reconcile(order,build,candidate,result,trace,tokens)
    wallet=wallet_boundary.reconcile(order,build,candidate,result,trace,tokens,bounds)
    economics=amm_economics.reconcile(order,build,candidate,result,trace,tokens,bounds,simulation_slot=diagnostic['slot'],config=config)
    statement=statements.reconcile(order,build,candidate,result,trace,tokens,bounds,economics,config)
    policy=instruction_policy.reconcile(order,build,candidate,result,trace,native,tokens,statement,config=config)
    proofs={'native':native,'postconditions':post,'tokens':tokens,'bounds':bounds,'wallet':wallet,
        'economics':economics,'statements':statement,'instruction_policy':policy}
    expected_states={'native':'reconciled','postconditions':'verified_postconditions','tokens':'reconciled','bounds':'bounded',
        'wallet':'matched','economics':'matched_model','statements':'partially_bound','instruction_policy':'verified_policy'}
    for name,proof in proofs.items():
        if proof['violations']:violations.add(name+'_disagreement')
        if proof['state']!=expected_states[name]:pending.add(name+'_incomplete')
    split=None
    if economics['state']=='matched_model' and len(trace['bound_pump_calls'])==1:
        roles=trace['bound_pump_calls'][0]['roles'];share=int(economics['buyback_split']['share_bps'])
        total=int(economics['comparison']['protocol_fee_including_buyback'])
        actual=sum(int(row['amount']) for row in tokens['transfers'] if row['destination']==roles['buyback_fee_recipient_token_account'])
        if roles['buyback_fee_recipient_token_account']==roles['protocol_fee_recipient_token_account']:
            pending.add('execution_fee_recipient_alias')
        elif review.buyback_split_rule=='endpoint_only' and share not in (0,10000):
            pending.add('execution_exact_buyback_split_review_required')
        else:
            expected=(total*share+9999)//10000 if review.buyback_split_rule=='ceil_aggregate_protocol_share' else total*share//10000
            split={'rule':review.buyback_split_rule,'review_evidence_hash':review.buyback_split_evidence_hash,
                'protocol_total':str(total),'share_bps':str(share),'expected_buyback':str(expected),'actual_buyback':str(actual)}
            if actual!=expected:violations.add('execution_reviewed_buyback_split_disagreement')
    if trace['binding_failures'] or len(trace['bound_pump_calls'])!=1:violations.add('one_bound_pump_trade_required')
    fee=result['balance_metadata']['fee_lamports']
    if (fee is None or fee!=diagnostic['message_fee_lamports'] or int(fee)>int(raw_amount(diagnostic['maximum_network_fee_lamports']))):
        violations.add('original_message_network_fee_disagreement')
    accounts.integer(diagnostic['slot'],core['programs']['slot'],core['anchor_slot']+accounts.MAX_SLOT_SPAN)
    accounts.integer(diagnostic['block_height'],1,candidate.last_valid_block_height)
    if not result['node_simulation_succeeded']:violations.add('node_simulation_failed')
    if not 0<(result['units_consumed'] or 0)<=candidate.compute_units:violations.add('final_compute_consumption')
    # Actual same-response vectors plus explained per-account deltas and safe
    # postcontrols establish financial effects. A separately fetched earlier
    # account bank is deliberately not relabeled as this execution's pre-state.
    # Advisory event fields cannot authorize extra wallet cost. Intermediate
    # split arithmetic requires an explicit original reviewed algorithm/evidence;
    # an aggregate match is never an implicit rounding tolerance or approval.
    outcome='rejected' if violations else 'insufficient_evidence' if pending else 'technically_verified'
    costs=None
    if wallet['state']=='matched' and result['balance_metadata']['state']=='complete':
        # Count wallet SOL once across its system account and owned WSOL units.
        # Existing rent returned by a close is a recovery, not trading profit.
        from peritus.data.solana import SOL
        meta=result['balance_metadata']
        net=int(meta['post_lamports'][0])-int(meta['pre_lamports'][0])
        for sign,rows in ((-1,meta['pre_tokens']),(1,meta['post_tokens'])):
            net+=sign*sum(int(r['amount']) for r in rows if r['owner']==order.wallet and r['mint']==SOL)
        trade=int(wallet['observed_amounts']['input_amount' if order.side=='buy' else 'output_amount'])
        tip=sum(int(flow['lamports']) for flow in native['flows'] if flow['kind']=='sender_tip')
        setup=(-net-trade-int(fee)-tip) if order.side=='buy' else (trade-net-int(fee)-tip)
        debit=required=int(fee)
        for flow in native['flows']:
            if flow['source']==order.wallet:debit+=int(flow['lamports'])
            if flow['destination']==order.wallet:debit-=int(flow['lamports'])
            required=max(required,debit)
        costs={'network_fee_lamports':fee,'unrecovered_setup_lamports':str(max(0,setup)),
            'ignored_rent_recovery_lamports':str(max(0,-setup)),'minimum_native_cash_lamports':str(required)}
        if order.sender_tip_lamports:costs['sender_tip_lamports']=str(tip)
    return {'version':'whole_unsigned_execution_v1','source_hash':order.source_hash,'config_hash':order.config_hash,'wallet':order.wallet,
        'candidate_hash':candidate.digest,'order_hash':order.digest,'build_hash':build.digest,'core_hash':accounts.digest(core),
        'diagnostic_hash':accounts.digest(diagnostic),'program_packet_hash':accounts.digest(program_packet),'owner_review_hash':review.digest,
        'verifier_hash':verifier_identity(config),'observed_at':end.isoformat(),'valid_until':min(candidate.valid_until,end+timedelta(seconds=5),review.expires_at).isoformat(),
        'outcome':outcome,'pending':sorted(pending),'violations':sorted(violations),'proof_hashes':{name:accounts.digest(value) for name,value in proofs.items()},
        'program_code_identity_hash':accounts.digest(code),'trusted_runtime_contract':review.runtime.contract,
        'native_runtime_binary_verified':False,'pre_state_bank_identity_proven':False,
        'same_execution_financial_equations_verified':not pending and not violations,
        'exact_buyback_split':split,
        'actual_wallet_amounts':wallet['observed_amounts'],'network_fee_lamports':fee,'wallet_operating_costs':costs,
        'technically_verified':outcome=='technically_verified','signing_authorized':False,'submission_authorized':False,'trading_authorized':False}


def cached(row):
    value=row['report']
    if (canonical(value).decode()!=row['canonical_report'] or accounts.digest(value)!=row['report_hash']
        or value.get('version')!='whole_unsigned_execution_v1'
        or any(value.get(key) is not False for key in ('signing_authorized','submission_authorized','trading_authorized'))):
        raise AcceptanceError('original_whole_execution_report_changed')
    return {'final_id':str(row['final_id']),'program_probe_id':str(row['program_probe_id']),'review_hash':row['review_hash'],
        'report':value,'report_hash':row['report_hash'],'created_at':row['created_at']}


async def derive_original(conn,config,final_id,program_probe_id,review_hash,*,now=None,lock_review=True):
    return await _read_async(conn,_original(config,final_id,program_probe_id,review_hash,now=now,lock_review=lock_review))


def _original(config,final_id,program_probe_id,review_hash,*,now=None,lock_review=True):
    """One original loader/recomputation for publication and current admission."""
    from peritus.execution import final_simulate,probe,program_evidence
    from peritus.execution.quote_operations import from_row
    from peritus.execution.jupiter import BuildEvidence
    from peritus.execution.instructions import Limits
    f=(yield from _query('SELECT * FROM execution_final_simulation WHERE id=%s',(final_id,)))
    if f is None or f['state'] not in ('completed','rejected') or f['diagnostic'] is None:
        raise AcceptanceError('whole_execution_original_final_required')
    final=final_simulate.cached(f)
    m=(yield from _query('SELECT * FROM execution_simulation_attempt WHERE id=%s',(f['measurement_id'],)))
    parent=simulate.cached(m)
    p=(yield from _query('SELECT * FROM execution_account_probe WHERE id=%s',(m['probe_id'],)));probe.cached(p)
    q=(yield from _query('SELECT * FROM jupiter_request WHERE id=%s',(p['request_id'],)))
    o=(yield from _query('SELECT * FROM jupiter_build_operation WHERE id=%s',(q['operation_id'],)))
    # timestamptz may be rendered in a synchronous caller's session timezone.
    # Normalize the same instants, preserving the original UTC order identity.
    o=o|{key:o[key].astimezone(timezone.utc) for key in ('decision_at','not_before','expires_at')}
    order=from_row(o);build=BuildEvidence.model_validate_json(json.dumps(q['evidence']))
    if build.digest!=q['evidence_hash'] or final['prepared'].build_hash!=build.digest:raise AcceptanceError('whole_execution_original_build_changed')
    now=now or ((yield from _query('SELECT clock_timestamp() AS at')))['at'].astimezone(timezone.utc)
    review,now=yield from _review(review_hash,order,build,config,at=now,lock=lock_review)
    if f['semantics_review_hash']!=review.digest:raise AcceptanceError('whole_execution_original_owner_review_changed')
    code=(yield from _query('SELECT * FROM execution_program_probe WHERE id=%s',(program_probe_id,)))
    if (code is None or code['state']!='completed' or code['probe_id']!=p['id'] or code['review_hash']!=review.program_deployments.digest
        or code['verifier_hash']!=program_probe.verifier_identity(config)):
        raise AcceptanceError('whole_execution_original_programs_required')
    program_probe.cached(code)
    rows=yield from _query('SELECT data_sha256,byte_size,data FROM execution_program_data WHERE data_sha256=ANY(%s)',
        (program_evidence.references(code['packet']),),many=True)
    packet=program_evidence.restore_rows(code['packet'],rows)
    value=assess(order,build,p['packet'],Limits(**p['limits']),parent['prepared'],parent['diagnostic'],final['prepared'],
        final['diagnostic'],packet,review,config=config,now=now)
    return value


async def record(pool,config,final_id,program_probe_id,review_hash):
    """Recompute once from original private SQL/code evidence; no provider I/O."""
    async with pool.connection() as conn:
        async with conn.transaction():
            await conn.execute('SET LOCAL synchronous_commit=on')
            await conn.execute('SELECT pg_advisory_xact_lock(71933543,hashtext(%s))',(str(final_id),))
            old=await (await conn.execute('SELECT * FROM execution_acceptance WHERE final_id=%s',(final_id,))).fetchone()
            if old:
                if old['program_probe_id']!=program_probe_id or old['review_hash']!=review_hash:
                    raise AcceptanceError('original_whole_execution_identity_reused')
                return cached(old)
            value=await derive_original(conn,config,final_id,program_probe_id,review_hash)
            await conn.execute('''INSERT INTO execution_acceptance(final_id,program_probe_id,review_hash,report,canonical_report,report_hash)
                VALUES(%s,%s,%s,%s,%s,%s)''',(final_id,program_probe_id,review_hash,Jsonb(value),canonical(value).decode(),accounts.digest(value)))
            row=await (await conn.execute('SELECT * FROM execution_acceptance WHERE final_id=%s',(final_id,))).fetchone()
            return cached(row)


def _receipt_at(final_id,at,config,*,lock_review):
    row=yield from _query('SELECT * FROM execution_acceptance WHERE final_id=%s',(final_id,))
    if row is None:return None
    original=cached(row);value=original['report']
    if (not value['technically_verified'] or not accounts.stamp(value['observed_at'])<=row['created_at']<=at
        or at>=accounts.stamp(value['valid_until'])):return None
    try:fresh=yield from _original(config,final_id,row['program_probe_id'],row['review_hash'],now=at,lock_review=lock_review)
    except (ValueError,KeyError,TypeError):return None
    return original if fresh==value else None


async def current(conn,final_id,*,config=None,now=None):
    """Recompute current originals, separate from activation/signing authority."""
    return bool(await _read_async(conn,_receipt_at(final_id,now or datetime.now(timezone.utc),
        config or Path(__file__).resolve().parents[3]/'config',lock_review=True)))


async def historical(conn,final_id,at,*,config=None):
    """Recompute an original at its event clock without locking current pause."""
    return await _read_async(conn,_receipt_at(final_id,at,
        config or Path(__file__).resolve().parents[3]/'config',lock_review=False))


def original_at(conn,final_id,at,*,current=False,config=None):
    """The same full verifier within an existing synchronous wallet transaction.

    Current admission takes the source-review fence until caller COMMIT. Old
    journal replay uses the original event clock and never blocks an owner pause.
    Both paths rederive all code, runtime and financial inputs, not cached labels.
    """
    return _read_sync(conn,_receipt_at(final_id,at,
        config or Path(__file__).resolve().parents[3]/'config',lock_review=current))
