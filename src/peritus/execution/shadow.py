"""Versioned native-SOL shadow journal; no wallet-fill or trading authority.

V1 is the immutable reservation reader. V2 modeled accounting is implemented by
shadow_accounting and cannot turn unsigned diagnostics into actual wallet fills.
"""
from datetime import datetime,timedelta
from fractions import Fraction
import hashlib
from typing import Literal
import uuid

from pydantic import Field,model_validator

from peritus.data.solana import SOL,USDC
from peritus.execution import accounts
from peritus.execution.jupiter import Record,Address,Identity,BuildOrder,canonical_pool
from peritus.research.files import canonical
from peritus.research.spec import ReplaySpec,StudySpec

class ShadowError(ValueError):
    pass


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def specification(value):
    spec=(StudySpec if value.get('kind')=='replay_study' else ReplaySpec).model_validate(value)
    if spec.account_currency!='SOL' or spec.cost_model!='native_sol_rank_budget_v2':
        raise ShadowError('shadow_requires_native_sol_specification')
    if isinstance(spec,StudySpec) and spec.selection_role!='candidate':raise ShadowError('shadow_requires_candidate_strategy')
    return spec


class Ranked(Record):
    mint:Address
    pool:Address
    # Preserve the engine's finite float representation, including subnormal
    # scores, without rounding a ranking or positive-score allocation.
    score:str=Field(pattern=r'^-?(0|[1-9][0-9]{0,18})(\.[0-9]{1,340})?$',max_length=362)

    @model_validator(mode='after')
    def asset(self):
        if self.mint in (SOL,USDC) or self.pool!=canonical_pool(self.mint):raise ShadowError('shadow_ranked_asset')
        return self


class Target(Record):
    version:Literal['shadow_ranked_target_v1']='shadow_ranked_target_v1'
    id:uuid.UUID
    book_hash:Identity
    feature_evidence_hash:Identity
    decision_at:datetime
    available_at:datetime
    ranked:list[Ranked]=Field(max_length=5)

    @model_validator(mode='after')
    def causal(self):
        if any(t.tzinfo is None or t.utcoffset().total_seconds()!=0 for t in (self.decision_at,self.available_at)):
            raise ShadowError('shadow_target_requires_utc')
        if self.available_at>self.decision_at:raise ShadowError('shadow_future_feature')
        keys=[(-Fraction(row.score),row.mint) for row in self.ranked]
        if keys!=sorted(keys) or len({row.mint for row in self.ranked})!=len(keys):raise ShadowError('shadow_rank_order_or_duplicate')
        return self


def initial(book):
    spec=specification(book['spec'])
    if book['config_hash']!=spec.digest or digest({key:value for key,value in book.items() if key!='book_hash'})!=book['book_hash']:
        raise ShadowError('shadow_config_or_book_hash')
    if (book['version'] not in ('shadow_book_native_sol_v1','shadow_book_native_sol_v2')
        or book['scope']!=('shadow_reservations_only' if book['version']=='shadow_book_native_sol_v1' else 'conservative_shadow_simulation')
        or book['authorized_capital_lamports']!='0' or book['fill_authorized'] is not False or book['trading_authorized'] is not False):
        raise ShadowError('shadow_book_authority_or_version')
    accounts.stamp(book['created_at'])
    if book['version']=='shadow_book_native_sol_v2':
        from peritus.execution import shadow_accounting
        return shadow_accounting.initial(book)
    return {'version':'shadow_reservation_projection_v1','account_currency':'SOL','cash_lamports':str(spec.initial_cash_units),
        'reserved_lamports':'0','available_lamports':str(spec.initial_cash_units),'target':None,'entries':[],
        'positions':[],'quote_shadow_accepted':False,'fill_authorized':False,'trading_authorized':False}


def target_manifest(book,target,*,now,state=None):
    target=Target.model_validate_json(target.model_dump_json());spec=specification(book['spec'])
    if target.book_hash!=book['book_hash']:raise ShadowError('shadow_target_book_mismatch')
    if not accounts.stamp(book['created_at'])<=target.decision_at<=now:raise ShadowError('shadow_target_clock')
    if len(target.ranked)>spec.top_n:raise ShadowError('shadow_global_slot_cap')
    if (now-target.decision_at).total_seconds()>spec.observation_max_age_seconds:raise ShadowError('shadow_stale_target')
    nav=spec.initial_cash_units
    if book['version']=='shadow_book_native_sol_v2':
        from peritus.execution.shadow_accounting import current
        nav=int(current(book,state or initial(book),now)['nav_lamports'])
    cap=nav*spec.token_allocation_bps//10000
    if book['version']=='shadow_book_native_sol_v2':
        from peritus.engine.allocation import normalized_weights as shared_weights
        normalized_weights=shared_weights([row.model_dump() for row in target.ranked],spec.normalization)
    else:
        # Original v1 normalization is retained for immutable journal replay.
        count=len(target.ranked)
        weights=[Fraction(count-index) if spec.normalization=='linear_rank' else Fraction(1) if spec.normalization=='equal_weight'
            else max(Fraction(0),Fraction(row.score)) for index,row in enumerate(target.ranked)]
        total=sum(weights);normalized_weights=[weight/total if total else Fraction(0) for weight in weights]
    rows=[]
    for row,normalized in zip(target.ranked,normalized_weights,strict=True):
        budget=cap*normalized.numerator//normalized.denominator
        rows.append(row.model_dump()|{'weight_numerator':str(normalized.numerator),
            'weight_denominator':str(normalized.denominator),'budget_lamports':str(budget)})
    return target.model_dump(mode='json')|{'normalization':spec.normalization,'nav_lamports':str(nav),
        'total_token_cap_lamports':str(cap),'allocations':rows,
        'expires_at':(target.decision_at+timedelta(seconds=spec.order_timeout_seconds)).isoformat(),
        'source_feature_semantics_accepted':False}


def reserve_command(book,state,mint,minimum_output,*,now):
    if book['version']=='shadow_book_native_sol_v2':
        from peritus.execution.shadow_accounting import reserve
        return reserve(book,state,mint,minimum_output,now)
    spec=specification(book['spec']);target=state['target']
    if target is None:raise ShadowError('shadow_target_required')
    if now>=accounts.stamp(target['expires_at']):raise ShadowError('shadow_target_expired')
    if any(entry['mint']==mint for entry in state['entries']):raise ShadowError('shadow_mint_already_reserved')
    if len(state['entries'])>=spec.top_n:raise ShadowError('shadow_global_slot_cap')
    row=next((row for row in target['allocations'] if row['mint']==mint),None)
    if row is None:raise ShadowError('shadow_mint_outside_target')
    # The account is all cash until an accepted settlement protocol is added.
    # Reservations span targets and retain their original rank/budget/window.
    remaining_cap=int(target['total_token_cap_lamports'])-int(state['reserved_lamports'])
    cash=int(state['available_lamports'])-spec.minimum_cash_units
    cap=min(int(row['budget_lamports']),remaining_cap,cash,spec.maximum_operation_lamports)
    spendable=cap-spec.network_fee_lamports-spec.account_rent_lamports
    amount=spendable*10000//(10000+spec.uncertain_friction_bps)
    if amount<=0:raise ShadowError('shadow_cash_or_allocation_limit')
    decision=accounts.stamp(target['decision_at'])
    earliest=max(now,decision+timedelta(seconds=spec.entry_delay_seconds))
    expires=min(accounts.stamp(target['expires_at']),decision+timedelta(seconds=120))
    if earliest>=expires:raise ShadowError('shadow_quote_window_expired')
    identity=uuid.uuid5(uuid.UUID(target['id']),mint)
    order=BuildOrder(operation_id=uuid.uuid5(identity,'quote-operation'),order_id=uuid.uuid5(identity,'quote-order'),
        source_hash=book['source_hash'],config_hash=book['config_hash'],wallet=book['wallet'],mint=mint,pool=row['pool'],
        side='buy',amount=amount,minimum_output=minimum_output,slippage_bps=100,decision_at=decision,
        not_before=earliest,expires_at=expires)
    friction=(amount*spec.uncertain_friction_bps+9999)//10000
    return {'kind':'reserve','reservation':{'id':str(identity),'target_id':target['id'],'mint':mint,'pool':row['pool'],
        'rank':target['allocations'].index(row)+1,'cap_lamports':str(cap),'network_fee_lamports':str(spec.network_fee_lamports),
        'rent_lamports':str(spec.account_rent_lamports),'uncertain_friction_lamports':str(friction),
        'quote_order':order.model_dump(mode='json'),'order_hash':order.digest,'reserved_at':now.isoformat()}}


def apply(book,state,command,*,at):
    """Deterministic transition; rejected/expired entries never release silently."""
    if book['version']=='shadow_book_native_sol_v2':
        from peritus.execution import shadow_accounting
        return shadow_accounting.apply(book,state,command,at)
    state=state.copy();spec=specification(book['spec']);kind=command.get('kind')
    if kind=='target':
        if set(command)!={'kind','target'}:raise ShadowError('shadow_command_fields')
        raw={key:command['target'][key] for key in Target.model_fields}
        expected=target_manifest(book,Target.model_validate_json(canonical(raw)),now=at)
        if expected!=command['target']:raise ShadowError('shadow_target_manifest_changed')
        if state['target'] and accounts.stamp(expected['decision_at'])<=accounts.stamp(state['target']['decision_at']):
            raise ShadowError('shadow_target_clock_not_increasing')
        state['target']=expected
    elif kind=='reserve':
        if set(command)!={'kind','reservation'}:raise ShadowError('shadow_command_fields')
        reservation=command['reservation'];order=BuildOrder.model_validate_json(canonical(reservation['quote_order']))
        expected=reserve_command(book,state,reservation['mint'],order.minimum_output,now=accounts.stamp(reservation['reserved_at']))
        if expected!=command or accounts.stamp(reservation['reserved_at'])!=at:raise ShadowError('shadow_reservation_changed')
        state['entries']=[*state['entries'],reservation]
    elif kind=='release':
        if set(command)!={'kind','reservation_id','reason'} or command['reason'] not in ('cancelled','expired','rejected'):
            raise ShadowError('shadow_release_shape')
        entry=next((row for row in state['entries'] if row['id']==command['reservation_id']),None)
        if entry is None:raise ShadowError('shadow_release_not_active')
        if command['reason']=='expired' and at<accounts.stamp(entry['quote_order']['expires_at']):raise ShadowError('shadow_release_not_expired')
        state['entries']=[row for row in state['entries'] if row['id']!=entry['id']]
    else:raise ShadowError('shadow_command_not_supported')
    reserved=sum(int(entry['cap_lamports']) for entry in state['entries']);cash=int(state['cash_lamports'])
    if (len(state['entries'])>spec.top_n or reserved>cash*spec.token_allocation_bps//10000
        or cash-reserved<spec.minimum_cash_units or state['positions']):raise ShadowError('shadow_cash_slot_allocation_invariant')
    return state|{'reserved_lamports':str(reserved),'available_lamports':str(cash-reserved)}


def event_identity(book,sequence,event_id,previous_hash,command,projection,at):
    return digest([book['book_hash'],sequence,str(event_id),previous_hash,digest(command),digest(projection),at.isoformat()])


class Replayer:
    """Incremental verification lets database recovery stream bounded batches."""
    def __init__(self,book):
        self.book=book;self.state=initial(book);self.previous=book['book_hash'];self.sequence=0
        self.prior_at=accounts.stamp(book['created_at']);self.consumed=set()

    def push(self,row):
        book=self.book;sequence=self.sequence;previous=self.previous;state=self.state
        if sequence>=100000:raise ShadowError('shadow_journal_event_bound')
        at=accounts.stamp(row['at'])
        if row['book_id']!=book['id'] or row['sequence']!=sequence+1 or row['previous_hash']!=previous or at<self.prior_at:
            raise ShadowError('shadow_journal_chain')
        command=row['command'];kind=command.get('kind');key=None
        if kind=='target':key=('target',command.get('target',{}).get('id'))
        elif kind=='reserve':key=('reserve',command.get('reservation',{}).get('id'))
        elif kind=='release':key=('release',command.get('reservation_id'))
        elif kind=='shadow_buy':key=('shadow_buy',command.get('reservation_id'))
        elif kind=='shadow_sell':key=('shadow_sell',command.get('position_id'))
        if key:
            if key in self.consumed:raise ShadowError('shadow_journal_duplicate_intent')
            self.consumed.add(key)
        expected=apply(book,state,row['command'],at=at)
        identity=event_identity(book,sequence+1,row['id'],previous,row['command'],expected,at)
        if (row['command_hash']!=digest(row['command']) or row['projection_hash']!=digest(expected)
            or row['projection']!=expected or row['event_hash']!=identity):raise ShadowError('shadow_journal_checksum_or_transition')
        self.state=expected;self.previous=identity;self.sequence=sequence+1;self.prior_at=at

    def result(self):
        return {'sequence':self.sequence,'head_hash':self.previous,'state':self.state,'last_at':self.prior_at.isoformat(),
            'journal_verified':True,'quote_shadow_accepted':False,'fill_authorized':False,'trading_authorized':False}


def replay(book,events):
    replayed=Replayer(book)
    for row in events:replayed.push(row)
    return replayed.result()
