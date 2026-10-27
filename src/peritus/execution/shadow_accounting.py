"""Conservative SOL shadow accounting; modeled transactions are not wallet fills.

Version two keeps held inventory and balanced postings in the existing journal.
Only private trusted coordinators supply evidence; production quote ingestion is
separate from labeled fixtures. No command grants qualification or real trading.
"""
from copy import deepcopy
from datetime import datetime,timedelta
from decimal import Decimal
from fractions import Fraction
import uuid

from pydantic import Field,model_validator

from peritus.data.solana import SOL
from peritus.engine.ledger import Ledger
from peritus.engine import risk
from peritus.execution import shadow,accounts
from peritus.execution.jupiter import Record,Identity,BuildOrder

ZERO_AUTH={'quote_shadow_accepted':False,'fill_authorized':False,'trading_authorized':False}


class Quote(Record):
    """A bounded quote observation, never a claimed chain execution."""
    id:uuid.UUID
    order:BuildOrder
    build_hash:Identity
    available_at:datetime
    valid_until:datetime
    minimum_output:int=Field(strict=True,gt=0,le=2**64-1)
    origin:str=Field(pattern=r'^(fixture|jupiter_build)$')

    @model_validator(mode='after')
    def bound(self):
        if any(t.tzinfo is None or t.utcoffset().total_seconds()!=0 for t in (self.available_at,self.valid_until)):
            raise shadow.ShadowError('shadow_quote_utc')
        if (self.available_at<self.order.not_before or self.available_at>=self.valid_until
            or self.valid_until>self.order.expires_at or self.valid_until-self.available_at>timedelta(seconds=10)
            or self.minimum_output<self.order.minimum_output):raise shadow.ShadowError('shadow_quote_clocks_or_minimum')
        return self


def initial(book):
    spec=shadow.specification(book['spec'])
    cash=spec.initial_cash_units
    ledger=Ledger();ledger.post(accounts.stamp(book['created_at']),'initial_simulated_capital',
        [(SOL,'external:capital','wallet:cash',cash)],lambda _:None)
    return {'version':'shadow_accounting_projection_v2','account_currency':'SOL',
        'cash_lamports':str(cash),'reserved_lamports':'0','available_lamports':str(cash),
        'nav_lamports':str(cash),'adjusted_peak_lamports':str(cash),'maximum_drawdown_bps':0,
        'maximum_drawdown_fraction':{'loss_units':'0','peak_units':str(cash)},
        'entry_latched':False,'valuation_at':book['created_at'],'target':None,'entries':[],
        'positions':[],'balances':ledger.snapshot(),'journal_sequence':1,'last_postings':[],
        'realized_pnl_lamports':'0','net_flows_lamports':'0','closed_trades':0,
        'costs_lamports':{'network':'0','friction':'0'},'last_trade':None,
        'closed_positions':[],'cooldowns':{},**ZERO_AUTH}


def integer(value,*,digits=20):
    if not isinstance(value,str) or len(value)>digits or not value.isascii() or not value.isdecimal() or str(int(value))!=value:
        raise shadow.ShadowError('shadow_unsigned_integer')
    return int(value)


def checked_quote(book,quote,at,side=None):
    quote=Quote.model_validate_json(shadow.canonical(quote))
    if (quote.order.wallet!=book['wallet'] or quote.order.source_hash!=book['source_hash']
        or quote.order.config_hash!=book['config_hash'] or (side and quote.order.side!=side)
        or not quote.available_at<=at<quote.valid_until):raise shadow.ShadowError('shadow_quote_identity_or_freshness')
    return quote


def value(state,spec,at):
    nav=integer(state['cash_lamports'])
    for p in state['positions']:
        fresh=p['mark_valid_until'] is not None and at<accounts.stamp(p['mark_valid_until'])
        p['mark_state']='fresh' if fresh else 'unavailable'
        p['mark_lamports']=p['mark_quote_lamports'] if fresh else '0'
        nav+=integer(p['mark_lamports'])
    fraction=state['maximum_drawdown_fraction']
    measured=risk.drawdown(nav,integer(state['adjusted_peak_lamports']),integer(fraction['loss_units']),
        integer(fraction['peak_units']),spec.maximum_drawdown_bps)
    state['maximum_drawdown_fraction']={'loss_units':str(measured.maximum_loss),'peak_units':str(measured.maximum_peak)}
    state.update(nav_lamports=str(nav),adjusted_peak_lamports=str(measured.peak),
        maximum_drawdown_bps=max(state['maximum_drawdown_bps'],measured.displayed_bps),valuation_at=at.isoformat())
    if measured.breached:state['entry_latched']=True
    if state['entry_latched']:
        state['entries']=[]
        for p in state['positions']:
            if accounts.stamp(p['exit_due_at'])>at:p['exit_due_at']=at.isoformat()
            p['exit_reason']='drawdown_reduction'
    reserved=sum(integer(e['cap_lamports']) for e in state['entries'])
    state['reserved_lamports']=str(reserved)
    state['available_lamports']=str(integer(state['cash_lamports'])-reserved)
    return state


def current(book,state,at):return value(deepcopy(state),shadow.specification(book['spec']),at)


def reserve(book,state,mint,minimum_output,now):
    spec=shadow.specification(book['spec']);state=current(book,state,now);target=state['target']
    if state['entry_latched']:raise shadow.ShadowError('shadow_entry_latched')
    if any(p['mark_state']!='fresh' for p in state['positions']):raise shadow.ShadowError('shadow_current_marks_required')
    if target is None or now>=accounts.stamp(target['expires_at']):raise shadow.ShadowError('shadow_target_expired')
    if any(e['mint']==mint for e in [*state['entries'],*state['positions']]):raise shadow.ShadowError('shadow_mint_already_held_or_reserved')
    if len(state['entries'])+len(state['positions'])>=spec.top_n:raise shadow.ShadowError('shadow_global_slot_cap')
    if mint in state['cooldowns'] and now<accounts.stamp(state['cooldowns'][mint]):raise shadow.ShadowError('shadow_cooldown')
    row=next((r for r in target['allocations'] if r['mint']==mint),None)
    if row is None:raise shadow.ShadowError('shadow_mint_outside_target')
    nav=integer(state['nav_lamports']);total=risk.allocation_limit(nav,spec.token_allocation_bps)
    held=risk.allocation_used((integer(p['entry_cost_lamports']),integer(p['mark_lamports'])) for p in state['positions'])
    # Rank weights/clocks are frozen. Current NAV can reduce but never increase
    # an old target's original rank budget or operation allowance.
    weight=Fraction(integer(row['weight_numerator'],digits=360),integer(row['weight_denominator'],digits=360))
    cap=min(integer(row['budget_lamports']),total*weight.numerator//weight.denominator,
        total-held-integer(state['reserved_lamports']),integer(state['available_lamports'])-spec.minimum_cash_units,
        spec.maximum_operation_lamports)
    amount=(cap-spec.network_fee_lamports-spec.account_rent_lamports)*10000//(10000+spec.uncertain_friction_bps)
    if amount<=0:raise shadow.ShadowError('shadow_cash_or_allocation_limit')
    decision=accounts.stamp(target['decision_at']);earliest=max(now,decision+timedelta(seconds=spec.entry_delay_seconds))
    expires=min(accounts.stamp(target['expires_at']),decision+timedelta(seconds=120))
    if earliest>=expires:raise shadow.ShadowError('shadow_quote_window_expired')
    identity=uuid.uuid5(uuid.UUID(target['id']),mint)
    order=BuildOrder(operation_id=uuid.uuid5(identity,'quote-operation'),order_id=uuid.uuid5(identity,'quote-order'),
        source_hash=book['source_hash'],config_hash=book['config_hash'],wallet=book['wallet'],mint=mint,pool=row['pool'],
        side='buy',amount=amount,minimum_output=minimum_output,slippage_bps=100,decision_at=decision,not_before=earliest,expires_at=expires)
    return {'kind':'reserve','reservation':{'id':str(identity),'target_id':target['id'],'mint':mint,'pool':row['pool'],
        'rank':target['allocations'].index(row)+1,'cap_lamports':str(cap),'network_fee_lamports':str(spec.network_fee_lamports),
        'rent_lamports':str(spec.account_rent_lamports),'uncertain_friction_lamports':str((amount*spec.uncertain_friction_bps+9999)//10000),
        'quote_order':order.model_dump(mode='json'),'order_hash':order.digest,'reserved_at':now.isoformat(),
        'weight_numerator':row['weight_numerator'],'weight_denominator':row['weight_denominator']}}


def post(state,at,reason,transfers):
    ledger=Ledger();ledger.sequence=state['journal_sequence']
    for row in state['balances']:ledger.balances[(row['asset'],row['account'])]=int(row['units'])
    emitted=[];ledger.post(at,reason,transfers,emitted.append)
    state.update(balances=ledger.snapshot(),journal_sequence=ledger.sequence,last_postings=emitted[0]['postings'],
        cash_lamports=str(ledger.balance(SOL,'wallet:cash')))


def apply(book,state,command,at):
    spec=shadow.specification(book['spec']);state=current(book,state,at);kind=command.get('kind')
    state['last_postings']=[];state['last_trade']=None
    if kind=='target':
        if set(command)!={'kind','target'}:raise shadow.ShadowError('shadow_command_fields')
        raw={key:command['target'][key] for key in shadow.Target.model_fields}
        expected=shadow.target_manifest(book,shadow.Target.model_validate_json(shadow.canonical(raw)),now=at,state=state)
        if command['target']!=expected:raise shadow.ShadowError('shadow_target_manifest_changed')
        if state['target'] and accounts.stamp(expected['decision_at'])<=accounts.stamp(state['target']['decision_at']):
            raise shadow.ShadowError('shadow_target_clock_not_increasing')
        state['target']=expected
        for p in state['positions']:
            if p['mint'] not in [r['mint'] for r in expected['ranked']] and p['exit_reason']=='timed_hold':
                p['exit_due_at']=min(accounts.stamp(p['exit_due_at']),at+timedelta(seconds=spec.exit_delay_seconds)).isoformat()
                p['exit_reason']='universe_reduction'
    elif kind=='reserve':
        if set(command)!={'kind','reservation'}:raise shadow.ShadowError('shadow_command_fields')
        e=command['reservation'];order=BuildOrder.model_validate_json(shadow.canonical(e['quote_order']))
        if reserve(book,state,e['mint'],order.minimum_output,at)!=command:raise shadow.ShadowError('shadow_reservation_changed')
        state['entries'].append(deepcopy(e))
    elif kind=='release':
        if set(command)!={'kind','reservation_id','reason'} or command['reason'] not in ('cancelled','expired','rejected'):
            raise shadow.ShadowError('shadow_release_shape')
        e=next((e for e in state['entries'] if e['id']==command['reservation_id']),None)
        if e is None:raise shadow.ShadowError('shadow_release_not_active')
        if command['reason']=='expired' and at<accounts.stamp(e['quote_order']['expires_at']):raise shadow.ShadowError('shadow_release_not_expired')
        state['entries']=[r for r in state['entries'] if r['id']!=e['id']]
    elif kind=='shadow_buy':
        if set(command)!={'kind','reservation_id','quote'}:raise shadow.ShadowError('shadow_command_fields')
        quote=checked_quote(book,command['quote'],at,'buy')
        e=next((e for e in state['entries'] if e['id']==command['reservation_id']),None)
        if e is None or quote.order.digest!=e['order_hash']:raise shadow.ShadowError('shadow_buy_requires_original_reservation')
        if state['entry_latched'] or any(p['mark_state']!='fresh' for p in state['positions']):raise shadow.ShadowError('shadow_current_marks_or_risk')
        amount=quote.order.amount;fee=integer(e['network_fee_lamports']);rent=integer(e['rent_lamports']);friction=integer(e['uncertain_friction_lamports'])
        total=amount+fee+rent+friction;cap=risk.allocation_limit(integer(state['nav_lamports']),spec.token_allocation_bps)
        held=risk.allocation_used((integer(p['entry_cost_lamports']),integer(p['mark_lamports'])) for p in state['positions'])
        weight=Fraction(integer(e['weight_numerator'],digits=360),integer(e['weight_denominator'],digits=360))
        if (total>integer(e['cap_lamports']) or total>cap*weight.numerator//weight.denominator
            or held+integer(state['reserved_lamports'])-integer(e['cap_lamports'])+total>cap
            or integer(state['cash_lamports'])-total<spec.minimum_cash_units):raise shadow.ShadowError('shadow_fill_time_allocation')
        post(state,at,kind,[(SOL,'wallet:cash','external:pool',amount),(SOL,'wallet:cash','expense:network',fee),
            (SOL,'wallet:cash','expense:friction',friction),(SOL,'wallet:cash','rent:'+e['mint'],rent),
            (e['mint'],'external:pool','inventory:'+e['mint'],quote.minimum_output)])
        opened=at;planned=opened+timedelta(minutes=spec.horizon_minutes)
        state['positions'].append({'id':e['id'],'mint':e['mint'],'pool':e['pool'],'base_units':str(quote.minimum_output),
            'entry_notional_lamports':str(amount),'entry_cost_lamports':str(total),'rent_lamports':str(rent),
            'opened_at':opened.isoformat(),'planned_exit_at':planned.isoformat(),'exit_due_at':planned.isoformat(),
            'exit_reason':'timed_hold','last_exit_at':None,'exit_attempts':0,'exit_expenses_lamports':'0',
            'mark_quote_lamports':'0','mark_lamports':'0','mark_valid_until':None,'mark_state':'unavailable',
            'entry_quote_id':str(quote.id),'entry_origin':quote.origin})
        state['entries']=[r for r in state['entries'] if r['id']!=e['id']]
        for name,amount in (('network',fee),('friction',friction)):
            state['costs_lamports'][name]=str(integer(state['costs_lamports'][name])+amount)
    elif kind in ('mark','shadow_sell','exit_unavailable'):
        if kind=='mark':
            if set(command)!={'kind','quotes'} or len(command['quotes'])!=len(state['positions']):raise shadow.ShadowError('shadow_complete_mark_vector')
            if len({q['mint'] for q in command['quotes']})!=len(command['quotes']):raise shadow.ShadowError('shadow_duplicate_mark')
            for p in state['positions']:
                item=next((q for q in command['quotes'] if q['mint']==p['mint']),None)
                if item is None or set(item)!={'mint','quote'}:raise shadow.ShadowError('shadow_mark_shape')
                p.update(mark_quote_lamports='0',mark_valid_until=None)
                if item['quote'] is not None:
                    quote=checked_quote(book,item['quote'],at,'sell')
                    if quote.order.mint!=p['mint'] or quote.order.pool!=p['pool'] or quote.order.amount!=integer(p['base_units']):
                        raise shadow.ShadowError('shadow_full_position_quote')
                    if quote.order.decision_at<accounts.stamp(p['opened_at']):raise shadow.ShadowError('shadow_quote_precedes_position')
                    friction=(quote.minimum_output*spec.uncertain_friction_bps+9999)//10000
                    p.update(mark_quote_lamports=str(max(0,quote.minimum_output-spec.network_fee_lamports-friction)),
                        mark_valid_until=quote.valid_until.isoformat())
        else:
            expected={'kind','position_id','quote','rent_refund_lamports'} if kind=='shadow_sell' else {'kind','position_id','reason'}
            if set(command)!=expected:raise shadow.ShadowError('shadow_command_fields')
            p=next((p for p in state['positions'] if p['id']==command['position_id']),None)
            if p is None:raise shadow.ShadowError('shadow_position_required')
            if at<accounts.stamp(p['exit_due_at']):raise shadow.ShadowError('shadow_exit_not_due')
            if p['last_exit_at'] and at<accounts.stamp(p['last_exit_at'])+timedelta(seconds=spec.exit_retry_seconds):
                raise shadow.ShadowError('shadow_exit_backoff')
            p['last_exit_at']=at.isoformat();p['exit_attempts']+=1
            if kind=='exit_unavailable':
                if command['reason'] not in ('quote_unavailable','simulation_rejected','provider_unavailable','network_cash_unavailable'):
                    raise shadow.ShadowError('shadow_exit_reason')
                p.update(mark_quote_lamports='0',mark_valid_until=None)
            else:
                quote=checked_quote(book,command['quote'],at,'sell');refund=integer(command['rent_refund_lamports'])
                if (quote.order.mint!=p['mint'] or quote.order.pool!=p['pool'] or quote.order.amount!=integer(p['base_units'])
                    or refund>integer(p['rent_lamports'])):raise shadow.ShadowError('shadow_full_position_quote_or_rent')
                if quote.order.decision_at<accounts.stamp(p['opened_at']):raise shadow.ShadowError('shadow_quote_precedes_position')
                if refund and quote.origin!='fixture':raise shadow.ShadowError('shadow_rent_refund_needs_account_evidence')
                fee=spec.network_fee_lamports;friction=(quote.minimum_output*spec.uncertain_friction_bps+9999)//10000
                if integer(state['cash_lamports'])<fee:raise shadow.ShadowError('shadow_exit_network_cash')
                post(state,at,kind,[(p['mint'],'inventory:'+p['mint'],'external:pool',integer(p['base_units'])),
                    (SOL,'external:pool','wallet:cash',quote.minimum_output),(SOL,'wallet:cash','expense:network',fee),
                    (SOL,'wallet:cash','expense:friction',friction),(SOL,'rent:'+p['mint'],'wallet:cash',refund)])
                pnl=quote.minimum_output-fee-friction+refund-integer(p['entry_cost_lamports'])-integer(p['exit_expenses_lamports'])
                state['last_trade']={'position_id':p['id'],'mint':p['mint'],'opened_at':p['opened_at'],'closed_at':at.isoformat(),
                    'entry_notional_lamports':p['entry_notional_lamports'],'net_pnl_lamports':str(pnl),'quote_id':str(quote.id),
                    'origin':quote.origin,'entry_origin':p['entry_origin']}
                state['closed_trades']+=1;state['realized_pnl_lamports']=str(int(state['realized_pnl_lamports'])+pnl)
                state['closed_positions'].append(p['id'])
                state['positions']=[r for r in state['positions'] if r['id']!=p['id']]
                state['cooldowns'][p['mint']]=(at+timedelta(minutes=spec.cooldown_minutes)).isoformat()
                for name,amount in (('network',fee),('friction',friction)):
                    state['costs_lamports'][name]=str(integer(state['costs_lamports'][name])+amount)
    elif kind=='clock':
        if set(command)!={'kind'}:raise shadow.ShadowError('shadow_command_fields')
    elif kind=='modeled_failure':
        if set(command)!={'kind','reservation_id','position_id','origin'} or command['origin']!='fixture':
            raise shadow.ShadowError('shadow_modeled_failure_requires_labeled_fixture')
        if bool(command['reservation_id'])==bool(command['position_id']):raise shadow.ShadowError('shadow_failure_subject')
        if command['reservation_id']:
            e=next((e for e in state['entries'] if e['id']==command['reservation_id']),None)
            if e is None:raise shadow.ShadowError('shadow_failure_reservation')
            state['entries']=[r for r in state['entries'] if r['id']!=e['id']]
        else:
            p=next((p for p in state['positions'] if p['id']==command['position_id']),None)
            if p is None or at<accounts.stamp(p['exit_due_at']):raise shadow.ShadowError('shadow_exit_not_due')
            if p['last_exit_at'] and at<accounts.stamp(p['last_exit_at'])+timedelta(seconds=spec.exit_retry_seconds):
                raise shadow.ShadowError('shadow_exit_backoff')
            p.update(last_exit_at=at.isoformat(),exit_attempts=p['exit_attempts']+1,
                exit_expenses_lamports=str(integer(p['exit_expenses_lamports'])+spec.network_fee_lamports))
        post(state,at,kind,[(SOL,'wallet:cash','expense:network',spec.network_fee_lamports)])
        state['costs_lamports']['network']=str(integer(state['costs_lamports']['network'])+spec.network_fee_lamports)
    elif kind=='cash_flow':
        if set(command)!={'kind','direction','lamports'} or command['direction'] not in ('deposit','withdrawal'):
            raise shadow.ShadowError('shadow_flow_shape')
        amount=integer(command['lamports'])
        if not amount:raise shadow.ShadowError('shadow_zero_flow')
        sign=1 if command['direction']=='deposit' else -1
        if sign<0 and amount>integer(state['available_lamports']):raise shadow.ShadowError('shadow_withdrawal_reserved_cash')
        post(state,at,kind,[(SOL,'external:capital','wallet:cash',amount)] if sign>0 else [(SOL,'wallet:cash','external:capital',amount)])
        state['net_flows_lamports']=str(int(state['net_flows_lamports'])+sign*amount)
        state['adjusted_peak_lamports']=str(risk.adjusted_peak(integer(state['adjusted_peak_lamports']),sign*amount))
    else:raise shadow.ShadowError('shadow_command_not_supported')
    state=value(state,spec,at)
    if integer(state['cash_lamports'])<integer(state['reserved_lamports']) or len(state['entries'])+len(state['positions'])>spec.top_n:
        raise shadow.ShadowError('shadow_cash_or_slots')
    if len({r['mint'] for r in [*state['entries'],*state['positions']]})!=len(state['entries'])+len(state['positions']):
        raise shadow.ShadowError('shadow_duplicate_inventory')
    # Pending history is in permanent events. Closed IDs/cooldowns only prevent
    # accidental reuse in this bounded book; fail rather than lose evidence.
    if len(state['closed_positions'])>10000:raise shadow.ShadowError('shadow_completed_position_bound')
    return state


class Reporter:
    """Incremental verified metrics for ordinary and asynchronous journal readers."""
    def __init__(self,book):
        from peritus.research.metrics import TradeStatistics
        self.book=book;self.replayed=shadow.Replayer(book)
        self.stats=TradeStatistics();self.origins={};self.positions=set()

    def push(self,event):
        self.replayed.push(event);trade=self.replayed.state.get('last_trade')
        if trade is None:return
        if trade['position_id'] in self.positions:raise shadow.ShadowError('shadow_duplicate_completed_trade')
        self.positions.add(trade['position_id'])
        self.stats.add(int(trade['net_pnl_lamports']),integer(trade['entry_notional_lamports']),accounts.stamp(trade['closed_at']),trade['mint'])
        for origin in (trade['origin'],trade['entry_origin']):self.origins[origin]=self.origins.get(origin,0)+1

    def result(self,at):
        book=self.book;stats=self.stats;origins=self.origins
        recovered=self.replayed.result();at=accounts.stamp(at.isoformat())
        if at<accounts.stamp(recovered['last_at']):raise shadow.ShadowError('shadow_report_clock')
        state=current(book,recovered['state'],at)
        if stats.n!=state['closed_trades']:raise shadow.ShadowError('shadow_report_trade_count')
        spec=shadow.specification(book['spec']);nav=integer(state['nav_lamports'])
        return {'version':'conservative_shadow_report_v2','scope':'modeled_shadow_book','account_currency':'SOL',
            'book_hash':book['book_hash'],'source_hash':book['source_hash'],'config_hash':book['config_hash'],
            'head_hash':recovered['head_hash'],'as_of':at.isoformat(),'state':state,
            'initial_cash_account':str(Decimal(spec.initial_cash_units)/10**9),
            'modeled_net_pnl_account':str(Decimal(nav-spec.initial_cash_units-int(state['net_flows_lamports']))/10**9),
            'maximum_drawdown_bps':state['maximum_drawdown_bps'],'positions':state['positions'],
            'maximum_drawdown_fraction':state['maximum_drawdown_fraction'],
            'terminal_stranded_mints':[p['mint'] for p in state['positions'] if p['mark_state']!='fresh'],
            'counts':{'round_trips':stats.n},'distinct_closed_mints':len(stats.mints),'trade_statistics':stats.summary(),
            'quote_origin_counts':origins,'qualification_eligible':False,**ZERO_AUTH,
            'limitations':['Quote-backed and labeled fixture models are not executed wallet fills.',
                'Fee/friction/rent amounts are frozen conservative model assumptions, not observed on-chain charges.',
                'A stored report needs actual prospective dates, complete trusted decisions and execution/operational acceptance before qualification.']}


def report(book,events,at):
    """Replay into a stored unqualified report. Never compute on a page load."""
    reporter=Reporter(book)
    for event in events:reporter.push(event)
    return reporter.result(at)
