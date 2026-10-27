"""Exact, persistent wallet risk mechanics for the disabled executor.

Evidence supplied here is not an independent chain/balance verifier. All output
retains false signing/trading authority. The funded adapter must bind each
observation to its original complete wallet ledger and runtime acceptance.
"""
from copy import deepcopy
from datetime import datetime,timedelta
from fractions import Fraction
import hashlib
from typing import Annotated,Literal
import uuid

from pydantic import AfterValidator,Field,model_validator

from peritus.data.solana import SOL,USDC
from peritus.engine import allocation,risk
from peritus.execution.jupiter import Address,Identity,Record,public_key
from peritus.execution import accounts
from peritus.research.files import canonical


class RiskError(ValueError):pass


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def unsigned(value):
    if (not isinstance(value,str) or not value.isascii() or not value.isdecimal() or str(int(value))!=value
        or not 0<=int(value)<=2**64-1):raise RiskError('risk_raw_units')
    return value


Amount=Annotated[str,Field(min_length=1,max_length=20),AfterValidator(unsigned)]


class Policy(Record):
    version:Literal['execution_risk_policy_v1']='execution_risk_policy_v1'
    account_currency:Literal['SOL']='SOL'
    token_allocation_bps:int=Field(strict=True,ge=1,le=2000,default=2000)
    maximum_drawdown_bps:int=Field(strict=True,ge=1,le=4000,default=4000)
    top_n:int=Field(strict=True,ge=1,le=5)
    normalization:Literal['linear_rank','equal_weight','positive_score']='linear_rank'
    minimum_cash_lamports:Amount
    maximum_operation_lamports:Amount
    quote_age_seconds:Literal[5]=5
    maximum_entry_impact_bps:Literal[50]=50
    maximum_quote_deterioration_bps:Literal[100]=100
    maximum_emergency_slippage_bps:Literal[300]=300
    observation_age_seconds:Literal[5]=5

    @model_validator(mode='after')
    def positive(self):
        if not int(self.maximum_operation_lamports):raise RiskError('risk_positive_operation_cap')
        return self


class ClearanceRequest(Record):
    version:Literal['owner_execution_command_v1']='owner_execution_command_v1'
    action:Literal['clear_stop']
    id:uuid.UUID
    engineering_hash:Identity
    wallet:Address
    expected_revision:int=Field(strict=True,ge=0,lt=2**63-1)
    risk_head_hash:Identity
    wallet_head_hash:Identity
    reason:str=Field(min_length=1,max_length=1000,pattern=r'^[^\x00-\x1f\x7f]+$')


class AdoptionRequest(Record):
    version:Literal['owner_execution_command_v1']='owner_execution_command_v1'
    action:Literal['adopt_release']
    id:uuid.UUID
    engineering_hash:Identity
    wallet:Address
    expected_revision:int=Field(strict=True,ge=0,lt=2**63-1)
    release_id:uuid.UUID
    risk_head_hash:Identity
    wallet_head_hash:Identity
    selection_hash:Identity
    reason:str=Field(min_length=1,max_length=1000,pattern=r'^[^\x00-\x1f\x7f]+$')


class Holding(Record):
    mint:Address
    units:Amount
    retained_basis_lamports:Amount
    recovery_lamports:Amount
    mark_available_at:datetime|None
    mark_valid_until:datetime|None
    exit_due_at:datetime
    controls_known:bool

    @model_validator(mode='after')
    def fields(self):
        if self.mint in (SOL,USDC):raise RiskError('risk_token_currency')
        for at in (self.mark_available_at,self.mark_valid_until,self.exit_due_at):
            if at is not None:utc(at)
        if (self.mark_available_at is None)!=(self.mark_valid_until is None):raise RiskError('risk_mark_pair')
        if self.mark_available_at is not None and self.mark_available_at>=self.mark_valid_until:raise RiskError('risk_mark_clocks')
        if self.mark_available_at is None and int(self.recovery_lamports):raise RiskError('risk_missing_mark_is_zero')
        return self


class Ranked(Record):
    mint:Address
    score:str=Field(pattern=r'^-?(0|[1-9][0-9]{0,18})(\.[0-9]{1,340})?$',max_length=362)


class Pending(Record):
    intent_id:uuid.UUID
    mint:Address
    side:Literal['buy','sell']
    cash_lamports:Amount
    token_units:Amount
    journal_head_hash:Identity


class Observation(Record):
    version:Literal['execution_risk_observation_v1','execution_risk_observation_v2']='execution_risk_observation_v1'
    wallet:Address
    observed_at:datetime
    slot:int=Field(strict=True,ge=0,le=2**53-1)
    snapshot_hash:Identity
    ledger_head_hash:Identity
    wallet_event_id:uuid.UUID|None=None
    mark_final_ids:dict[Address,uuid.UUID]=Field(default_factory=dict,max_length=5)
    complete:bool
    cash_lamports:Amount
    holdings:list[Holding]=Field(max_length=128)
    pending:list[Pending]=Field(max_length=1)
    # Explicit externally evidenced flows since the last observation. Never
    # infer deposits from a higher balance or count them as trading profit.
    external_deposit_lamports:Amount='0'
    external_withdrawal_lamports:Amount='0'
    flow_evidence_hash:Identity|None=None

    @model_validator(mode='after')
    def identities(self):
        utc(self.observed_at)
        if len({p.mint for p in self.holdings})!=len(self.holdings):raise RiskError('risk_duplicate_holding')
        if self.mark_final_ids and (self.wallet_event_id is None or not set(self.mark_final_ids).issubset(h.mint for h in self.holdings)):
            raise RiskError('risk_marks_require_original_wallet_holdings')
        if self.pending and self.pending[0].mint in (SOL,USDC):raise RiskError('risk_pending_currency')
        if (int(self.external_deposit_lamports) or int(self.external_withdrawal_lamports)) and self.flow_evidence_hash is None:
            raise RiskError('risk_external_flow_evidence')
        if any(h.mark_available_at is not None and h.mark_available_at>self.observed_at and h.mint not in self.mark_final_ids for h in self.holdings):
            raise RiskError('risk_future_mark')
        return self


def utc(at):
    if at.tzinfo is None or at.utcoffset().total_seconds()!=0:raise RiskError('risk_utc_required')
    return at


def initial(at):
    utc(at)
    return {'version':'execution_risk_projection_v1','last_at':at.isoformat(),'observation':None,
        'adjusted_peak_lamports':'0','nav_lamports':'0','drawdown_fraction':{'loss_units':'0','peak_units':'0'},
        'lifetime_maximum_drawdown_fraction':{'loss_units':'0','peak_units':'0'},
        'maximum_drawdown_bps':0,'latched_reasons':[],'reconciliation_required':True,
        'submissions':[],'consecutive_chain_failures':0,'clearance_sequence':0,
        'signing_authorized':False,'trading_authorized':False}


def policy(value):return Policy.model_validate_json(canonical(value))
def policy_value(manifest,state):return state.get('adopted_policy',manifest['policy'])
def observation(value):return Observation.model_validate_json(canonical(value))


def valuation(state,p,at):
    """Revalue stale marks as zero even when no new observer event has arrived."""
    utc(at);o=observation(state['observation']);nav=int(o.cash_lamports);held=[];unavailable=[]
    for h in o.holdings:
        fresh=(h.mark_available_at is not None and h.mark_available_at<=at<h.mark_valid_until
            and at-h.mark_available_at<=timedelta(seconds=p.quote_age_seconds))
        recovery=int(h.recovery_lamports) if fresh else 0
        nav+=recovery;held.append((int(h.retained_basis_lamports),recovery))
        if not fresh or not h.controls_known:unavailable.append(h.mint)
    fraction=state['drawdown_fraction']
    measured=risk.drawdown(nav,int(state['adjusted_peak_lamports']),int(fraction['loss_units']),int(fraction['peak_units']),p.maximum_drawdown_bps)
    return {'nav_lamports':nav,'held_and_pending_lamports':risk.allocation_used(held,
        sum(int(e.cash_lamports) for e in o.pending if e.side=='buy')),
        'pending_cash_lamports':sum(int(e.cash_lamports) for e in o.pending),'unavailable_mints':unavailable,'drawdown':measured}


def latch(state,reason):
    if reason not in state['latched_reasons']:state['latched_reasons'].append(reason)


def update_values(state,p,at):
    if state['observation'] is None:return
    measured=valuation(state,p,at);dd=measured['drawdown']
    state.update(nav_lamports=str(measured['nav_lamports']),adjusted_peak_lamports=str(dd.peak),
        drawdown_fraction={'loss_units':str(dd.maximum_loss),'peak_units':str(dd.maximum_peak)},
        maximum_drawdown_bps=max(state['maximum_drawdown_bps'],dd.displayed_bps))
    lifetime=state['lifetime_maximum_drawdown_fraction']
    if dd.maximum_loss*int(lifetime['peak_units'])>int(lifetime['loss_units'])*dd.maximum_peak or not int(lifetime['peak_units']):
        state['lifetime_maximum_drawdown_fraction']={'loss_units':str(dd.maximum_loss),'peak_units':str(dd.maximum_peak)}
    if dd.breached:latch(state,'drawdown')


def failure_stops(state):
    if state['consecutive_chain_failures']>=3:latch(state,'three_consecutive_chain_failures')
    # The 50-submission rate is meaningful once that complete window exists;
    # cold-start protection is the separate three-consecutive-failure rule.
    recent=state['submissions']
    if len(recent)==50 and sum(e['outcome']=='failed' for e in recent)*10>50:latch(state,'failure_rate_over_ten_percent')


def transition(manifest,state,command,at,*,operator=False):
    p=policy(policy_value(manifest,state));utc(at)
    if at<accounts.stamp(state['last_at']):raise RiskError('risk_clock_reversal')
    if len(canonical(command))>131072:raise RiskError('risk_command_bound')
    state=deepcopy(state);kind=command.get('kind')
    if kind=='observe':
        if set(command)!={'kind','observation'}:raise RiskError('risk_observation_shape')
        o=observation(command['observation'])
        if o.wallet!=manifest['wallet'] or not o.observed_at<=at<=o.observed_at+timedelta(seconds=5):raise RiskError('risk_observation_identity_or_freshness')
        if any(h.mark_available_at is not None and h.mark_available_at>at for h in o.holdings):raise RiskError('risk_future_mark')
        old=observation(state['observation']) if state['observation'] else None
        if old and (o.observed_at<old.observed_at or o.slot<old.slot):raise RiskError('risk_observation_not_advancing')
        if old and o.observed_at==old.observed_at:
            # A pending DB reservation can change without inventing a fresher
            # wallet/RPC clock. The original native observation stays exact.
            def native(x):
                value=x.model_dump(mode='json',exclude={'pending','mark_final_ids','external_deposit_lamports','external_withdrawal_lamports','flow_evidence_hash'})
                if x.wallet_event_id is not None:
                    value['holdings']=[{k:v for k,v in h.items() if k not in ('recovery_lamports','mark_available_at','mark_valid_until')} for h in value['holdings']]
                return value
            if native(o)!=native(old) or (o.pending==old.pending and o.mark_final_ids==old.mark_final_ids) or int(o.external_deposit_lamports) or int(o.external_withdrawal_lamports):
                raise RiskError('risk_original_snapshot_changed_or_repeated')
        available=max(0,int(old.cash_lamports)-sum(int(e.cash_lamports) for e in old.pending)) if old else 0
        if int(o.external_withdrawal_lamports)>available:raise RiskError('risk_withdrawal_reserved_cash')
        state['adjusted_peak_lamports']=str(risk.adjusted_peak(int(state['adjusted_peak_lamports']),
            int(o.external_deposit_lamports)-int(o.external_withdrawal_lamports)))
        state['observation']=o.model_dump(mode='json');state['reconciliation_required']=not o.complete
        update_values(state,p,at)
    elif kind=='valuation':
        if set(command)!={'kind'}:raise RiskError('risk_valuation_shape')
        update_values(state,p,at)
    elif kind=='invalidate':
        if set(command)!={'kind','reason','evidence_hash'} or command['reason'] not in ('restart','database_loss','fork','unknown_balances','effect_discrepancy'):
            raise RiskError('risk_invalidation_shape')
        identity(command['evidence_hash']);state['reconciliation_required']=True
        if command['reason']=='effect_discrepancy':latch(state,'effect_discrepancy')
        update_values(state,p,at)
    elif kind in ('submitted','outcome'):
        expected={'kind','attempt_id','evidence_hash'}|({'outcome'} if kind=='outcome' else set())
        if set(command)!=expected:raise RiskError('risk_submission_shape')
        identity(command['evidence_hash']);identity(command['attempt_id'])
        row=next((e for e in state['submissions'] if e['id']==command['attempt_id']),None)
        if kind=='submitted':
            if row is not None:raise RiskError('risk_duplicate_submission')
            state['submissions'].append({'id':command['attempt_id'],'outcome':'unresolved','evidence_hash':command['evidence_hash']})
            state['submissions']=state['submissions'][-50:]
        else:
            if command['outcome'] not in ('success','failed','expired_unlanded'):raise RiskError('risk_actual_outcome_required')
            if row is None or row['outcome']!='unresolved':raise RiskError('risk_unresolved_original_submission_required')
            row['outcome']=command['outcome'];row['outcome_evidence_hash']=command['evidence_hash']
            if command['outcome']=='failed':state['consecutive_chain_failures']+=1
            elif command['outcome']=='success':state['consecutive_chain_failures']=0
            # Expiry is not a chain success, and does not clear prior failures.
        failure_stops(state);update_values(state,p,at)
    elif kind=='adopt_policy':
        if not operator:raise RiskError('risk_owner_policy_adoption_required')
        if set(command)!={'kind','policy','previous_policy_hash','owner_request'}:raise RiskError('risk_policy_adoption_shape')
        approved=AdoptionRequest.model_validate_json(canonical(command['owner_request']))
        adopted=policy(command['policy'])
        if approved.wallet!=manifest['wallet'] or command['previous_policy_hash']!=digest(p.model_dump(mode='json')):
            raise RiskError('risk_original_policy_adoption_changed')
        o=observation(state['observation']) if state['observation'] else None
        if (o is None or not o.complete or state['reconciliation_required'] or o.holdings or o.pending
            or not o.observed_at<=at<=o.observed_at+timedelta(seconds=5)
            or any(e['outcome']=='unresolved' for e in state['submissions'])):
            raise RiskError('risk_policy_adoption_fresh_flat_required')
        # No epoch, peak, submission, counter or stop reset. A tighter adopted
        # limit may add a stop against the original lifetime/current peak.
        state['adopted_policy']=adopted.model_dump(mode='json');update_values(state,adopted,at)
    elif kind=='clear_stop':
        if not operator:raise RiskError('risk_operator_clearance_required')
        # Historical clearances retain their original hash-only reader. The
        # owner command now retains the complete reviewed request and reason.
        if set(command) not in ({'kind','clearance_hash'},{'kind','clearance_hash','owner_request'}):raise RiskError('risk_clearance_shape')
        identity(command['clearance_hash'])
        if 'owner_request' in command:
            approved=ClearanceRequest.model_validate_json(canonical(command['owner_request']))
            if approved.wallet!=manifest['wallet'] or digest(approved.model_dump(mode='json'))!=command['clearance_hash']:
                raise RiskError('risk_original_owner_clearance_changed')
        if state['observation'] is None or state['reconciliation_required']:raise RiskError('risk_clearance_reconciliation_required')
        o=observation(state['observation']);v=valuation(state,p,at)
        if not o.observed_at<=at<=o.observed_at+timedelta(seconds=5) or o.pending or v['unavailable_mints']:
            raise RiskError('risk_clearance_current_wallet_required')
        if v['nav_lamports']<=0:raise RiskError('risk_clearance_positive_nav')
        # Only the operator may establish a new risk epoch. Lifetime drawdown
        # and every old event remain immutable; a new day/release cannot do so.
        state['latched_reasons']=[];state['consecutive_chain_failures']=0
        state['submissions']=[];state['adjusted_peak_lamports']=str(v['nav_lamports'])
        state['drawdown_fraction']={'loss_units':'0','peak_units':str(v['nav_lamports'])}
        state['clearance_sequence']+=1
    else:raise RiskError('risk_command_unknown')
    state['last_at']=at.isoformat()
    return state


def identity(value):
    if not isinstance(value,str) or len(value)!=64 or any(c not in '0123456789abcdef' for c in value):raise RiskError('risk_identity_hash')
    return value


def assess(manifest,state,request,at):
    """Numerical admission under supplied facts; never signer/funded authority.

    Entry ranks come from the reviewed Python engine. This function does not
    invent a second signal implementation in the transaction package.
    """
    p=policy(policy_value(manifest,state));utc(at);reasons=[]
    if at<accounts.stamp(state['last_at']):raise RiskError('risk_clock_reversal')
    if len(canonical(request))>32768:raise RiskError('risk_request_bound')
    expected={'side','mint','intent_id','target','cash_lamports','token_units','quote_at','impact_bps','deterioration_bps','slippage_bps'}
    if set(request)!=expected or request['side'] not in ('buy','sell'):raise RiskError('risk_request_shape')
    mint=public_key(request['mint']);cash=int(unsigned(request['cash_lamports']));amount=int(unsigned(request['token_units']))
    intent_id=str(uuid.UUID(request['intent_id']))
    if state['observation'] is None:return result(['wallet_reconciliation_required'],0,0)
    o=observation(state['observation']);v=valuation(state,p,at)
    if state['reconciliation_required'] or not o.complete:reasons.append('wallet_reconciliation_required')
    if not o.observed_at<=at<=o.observed_at+timedelta(seconds=5):reasons.append('wallet_observation_stale')
    for k in ('impact_bps','deterioration_bps','slippage_bps'):
        if type(request[k]) is not int or not 0<=request[k]<=10000:raise RiskError('risk_execution_bps')
    quote_at=accounts.stamp(request['quote_at']);utc(quote_at)
    if not quote_at<=at<=quote_at+timedelta(seconds=5):reasons.append('quote_stale')
    other=[e for e in o.pending if str(e.intent_id)!=intent_id]
    if other:reasons.append('wallet_transaction_unresolved')
    available=int(o.cash_lamports)-sum(int(e.cash_lamports) for e in other)
    if cash>available:reasons.append('network_and_cash_reservation')
    if cash>int(p.maximum_operation_lamports):reasons.append('operation_ceiling')
    cap=0
    if request['side']=='buy':
        if o.version=='execution_risk_observation_v2' and any(h.exit_due_at<=at for h in o.holdings):reasons.append('position_exit_due')
        if state['latched_reasons'] or v['drawdown'].breached:reasons.append('risk_stop_latched')
        if v['unavailable_mints']:reasons.append('current_marks_and_controls_required')
        if mint in {h.mint for h in o.holdings}:reasons.append('mint_already_held')
        entries=[e for e in other if e.side=='buy']
        if len(o.holdings)+len(entries)>=p.top_n:reasons.append('global_slot_cap')
        target=request['target']
        if not isinstance(target,dict) or set(target)!={'id','wallet','decision_at','expires_at','nav_lamports','ranked'}:raise RiskError('risk_target_shape')
        decision=accounts.stamp(target['decision_at']);expires=accounts.stamp(target['expires_at']);utc(decision);utc(expires)
        if target['wallet']!=manifest['wallet'] or not decision<=at<expires or expires>decision+timedelta(minutes=5):reasons.append('target_identity_or_clock')
        if target['id']!=digest({k:v for k,v in target.items() if k!='id'}):raise RiskError('risk_target_hash')
        ranked=target['ranked']
        if not isinstance(ranked,list) or len(ranked)>p.top_n:raise RiskError('risk_rank_bound')
        if any(set(r)!={'mint','score'} for r in ranked):raise RiskError('risk_rank_shape')
        ranked=[Ranked.model_validate_json(canonical(r)).model_dump() for r in ranked]
        if len({r['mint'] for r in ranked})!=len(ranked):raise RiskError('risk_rank_duplicate')
        try:
            scores=[Fraction(r['score']) for r in ranked]
            if [(-s,r['mint']) for s,r in zip(scores,ranked,strict=True)]!=sorted((-s,r['mint']) for s,r in zip(scores,ranked,strict=True)):
                raise RiskError('risk_rank_order')
            weights=allocation.normalized_weights(ranked,p.normalization)
        except (ValueError,ZeroDivisionError,TypeError,OverflowError):raise RiskError('risk_rank_score') from None
        row=next((n for n,r in enumerate(ranked) if r['mint']==mint),None)
        if row is None:reasons.append('mint_outside_target')
        else:
            total=risk.allocation_limit(v['nav_lamports'],p.token_allocation_bps)
            frozen=risk.allocation_limit(int(unsigned(target['nav_lamports'])),p.token_allocation_bps)
            self_cash=sum(int(e.cash_lamports) for e in o.pending if str(e.intent_id)==intent_id and e.side=='buy')
            used=v['held_and_pending_lamports']-self_cash;weight=weights[row]
            cap=max(0,min(frozen*weight.numerator//weight.denominator,total*weight.numerator//weight.denominator,
                total-used,available-int(p.minimum_cash_lamports),int(p.maximum_operation_lamports)))
        if cash>cap or cash<=0:reasons.append('aggregate_rank_allocation')
        if request['impact_bps']>p.maximum_entry_impact_bps:reasons.append('entry_impact')
        if request['deterioration_bps']>p.maximum_quote_deterioration_bps or request['slippage_bps']>p.maximum_quote_deterioration_bps:
            reasons.append('entry_slippage_or_deterioration')
    else:
        held=next((h for h in o.holdings if h.mint==mint),None)
        reserved=sum(int(e.token_units) for e in other if e.mint==mint and e.side=='sell')
        if held is None or amount<=0 or amount>int(held.units)-reserved:reasons.append('known_unreserved_inventory_required')
        if request['slippage_bps']>p.maximum_emergency_slippage_bps:reasons.append('exit_slippage')
        # Entries can be paused, stale-marked or reduced while known-unit exit
        # protection proceeds. DB/reconciliation/authority checks still apply.
    return result(reasons,cap,v['nav_lamports'])


def result(reasons,cap,nav):
    return {'version':'execution_risk_assessment_v1','numerically_admissible':not reasons,'reasons':reasons,
        'maximum_reservation_lamports':str(cap),'nav_lamports':str(nav),
        'signing_authorized':False,'trading_authorized':False}
