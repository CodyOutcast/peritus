"""Independent fixed-size native SOL opportunity diagnostics. No portfolio NAV.

All alternative opportunities are mutually exclusive thought experiments; never
add them into a funded account. Missing exits remain unknown with a separate
zero-recovery stress. Entry/exit clocks and pool state are the actual observations.
"""
from collections import Counter, defaultdict
from dataclasses import replace
import hashlib

from peritus.data.execution import quote_inputs
from peritus.engine.amm import QuoteError, buy_with_budget, sell_exact_base, ceil_div
from peritus.research.files import canonical

ROLES=('candidate','simple_momentum','uniform_top_n')
UNIFORM_SEED='peritus-uniform-reference-v1'


def support_failures(books,feature):
    """All failed component checks. Original coverage is a separate input gate."""
    candidate=books['candidate']
    left=candidate['counts']
    failures=[]
    if left.get('observed',0)<100:failures.append('fewer_than_100_observations')
    if candidate['distinct_observed_mints']<20:failures.append('fewer_than_20_mints')
    if candidate['observed_utc_days']<3:failures.append('fewer_than_3_days')
    if candidate['positive_observed_days']*5<candidate['observed_utc_days']*3:failures.append('positive_days_below_60_percent')
    if candidate['complete_net_return'] is None:failures.append('unknown_complete_net')
    elif candidate['complete_net_return']<=0:failures.append('nonpositive_complete_net')
    if candidate['net_per_reserved_lamport'] is None:failures.append('unknown_candidate_reservation_return')
    for role in ROLES[1:]:
        if feature=='momentum' and role=='simple_momentum':continue
        other=books[role]
        if other['net_per_reserved_lamport'] is None:
            failures.append(role+'_incomplete')
        elif candidate['net_per_reserved_lamport'] is not None:
            # Same fixed reservation. Preserve strict comparisons at lamport precision.
            right=other['counts']
            if left['net_pnl_lamports']*right['selected_opportunities']<=right.get('net_pnl_lamports',0)*left['selected_opportunities']:
                failures.append('did_not_beat_'+role)
    return failures


def supports(books,feature):
    return not support_failures(books,feature)


def assign(decision):
    eligible=[p for p in decision['cohort'] if p['opportunity_eligible']]
    count=decision['opportunity']['selected_count']
    uniform={p['mint'] for p in sorted(eligible,key=lambda p:hashlib.sha256(canonical(
        [UNIFORM_SEED,decision['decision_at'],p['mint']])).digest())[:count]}
    for p in decision['cohort']:
        roles=[role for role,chosen in zip(ROLES,(p['selected'],p['simple_momentum_selected'],p['mint'] in uniform)) if chosen]
        if roles:p['edge']={'roles':roles,'state':'pending'}


def quote_state(row,p,spec,*,entry):
    from peritus.engine.screen import clock
    state=row['_points'].get(p['mint'])
    if not state or state['pool']!=p['pool']:raise QuoteError('missing_or_changed_pool')
    if not state.get('valid') or not state.get('controls_reviewed'):raise QuoteError('invalid_pool_or_controls')
    if entry and not state.get('selected'):raise QuoteError('outside_research_universe')
    if not 0<=(row['_time']-clock(state['available_at'])).total_seconds()<=spec.observation_max_age_seconds:
        raise QuoteError('stale_or_future_pool_state')
    if type(state.get('slot')) is not int or state['slot']<=0:raise QuoteError('invalid_pool_slot')
    return quote_inputs(row,state),state['slot']


def friction(amount,costs):return ceil_div(amount*costs.uncertain_friction_bps,10_000)


def enter(row,p,spec):
    label=p['edge'];costs=spec.edge_costs
    try:
        (reserves,schedule),slot=quote_state(row,p,spec,entry=True)
        cap=min(costs.reservation_lamports,costs.maximum_operation_lamports)
        cap-=costs.network_fee_lamports+costs.account_rent_lamports
        budget=min(cap*10_000//(10_000+costs.uncertain_friction_bps),
            reserves.real_quote*costs.maximum_pool_participation_bps//10_000)
        if budget<=0:raise QuoteError('operation_or_depth_limit')
        buy=buy_with_budget(reserves,schedule,budget)
        entry_cost=buy.user_quote+friction(buy.user_quote,costs)+costs.network_fee_lamports+costs.account_rent_lamports
        if entry_cost>min(costs.reservation_lamports,costs.maximum_operation_lamports):raise ValueError('Diagnostic reservation exceeded')
        sell=sell_exact_base(buy.after,schedule,buy.base_amount)
        recovered=sell.user_quote-friction(sell.user_quote,costs)+costs.account_rent_lamports
        if (entry_cost+costs.network_fee_lamports-recovered)*10_000>entry_cost*costs.maximum_entry_cost_bps:
            raise QuoteError('entry_cost_hurdle')
    except QuoteError as exc:
        label.update(state='entry_unavailable',reason=str(exc));return
    label.update(state='entered',entry_slot=slot,entry_cost_lamports=entry_cost,
        entry_notional_lamports=buy.curve_quote,base_units=buy.base_amount,
        entry_reserves=[reserves.base,reserves.quote,reserves.virtual_quote,reserves.protocol_fees,reserves.creator_fees],
        immediate_cost_hurdle_bps=ceil_div(max(0,entry_cost+costs.network_fee_lamports-recovered)*10_000,entry_cost),
        delta_base=buy.after.base-reserves.base,delta_quote=buy.after.quote-reserves.quote,
        entry_cost_components_lamports=buy.lp_fee+buy.protocol_fee+buy.creator_fee+
            friction(buy.user_quote,costs)+costs.network_fee_lamports)


def exit(row,p,spec):
    label=p['edge'];costs=spec.edge_costs
    if label['state']!='entered':return
    try:
        (reserves,schedule),slot=quote_state(row,p,spec,entry=False)
        if slot<label['entry_slot']:raise QuoteError('pool_bank_regressed')
        if slot==label['entry_slot'] and label['entry_reserves']!=[reserves.base,reserves.quote,reserves.virtual_quote,reserves.protocol_fees,reserves.creator_fees]:
            raise QuoteError('pool_bank_changed')
        reserves=replace(reserves,base=reserves.base+label['delta_base'],quote=reserves.quote+label['delta_quote'])
        sell=sell_exact_base(reserves,schedule,label['base_units'])
        if sell.user_quote+costs.account_rent_lamports+costs.network_fee_lamports>costs.maximum_operation_lamports:
            raise QuoteError('operation_sol_limit')
    except QuoteError as exc:
        label.update(state='exit_unavailable',reason=str(exc));return
    proceeds=sell.user_quote-friction(sell.user_quote,costs)+costs.account_rent_lamports-costs.network_fee_lamports
    label.update(state='observed',exit_slot=slot,net_pnl_lamports=proceeds-label['entry_cost_lamports'],
        modeled_cost_lamports=label['entry_cost_components_lamports']+sell.lp_fee+sell.protocol_fee+sell.creator_fee+
            friction(sell.user_quote,costs)+costs.network_fee_lamports)


class Diagnostic:
    def __init__(self,spec):
        self.spec=spec
        self.roles={role:defaultdict(Counter) for role in ROLES}
        self.mints={role:set() for role in ROLES}
        self.abstained=0
        self.formed=0

    def observe(self,decision):
        if 'opportunity' in decision:self.formed+=1
        if decision.get('opportunity',{}).get('abstained'):self.abstained+=1
        day=decision['decision_at'][:10]
        for p in decision['cohort']:
            label=p.get('edge')
            if not label:continue
            state=label['state']
            for role in label['roles']:
                counts=self.roles[role][day];counts[state]+=1;counts['selected_opportunities']+=1
                if label.get('reason'):counts['reason_'+label['reason']]+=1
                if state=='observed':
                    self.mints[role].add(p['mint'])
                    counts['net_pnl_lamports']+=label['net_pnl_lamports']
                    counts['entry_notional_lamports']+=label['entry_notional_lamports']
                    counts['modeled_cost_lamports']+=label['modeled_cost_lamports']
                    counts['wins']+=int(label['net_pnl_lamports']>0)
                    if p.get('gross_reference_return') is not None:
                        counts['gross_reference_observed']+=1
                        counts['gross_reference_sum']+=p['gross_reference_return']
                if state=='exit_unavailable':counts['unrecovered_entry_cost_lamports']+=label['entry_cost_lamports']

    def summary(self):
        books={}
        for role,days in self.roles.items():
            total=Counter()
            for value in days.values():total.update(value)
            observed=total['observed'];unknown=total['exit_unavailable'];pending=total['right_censored']
            pnl=total['net_pnl_lamports'];notional=total['entry_notional_lamports']
            reservations=total['selected_opportunities']*self.spec.edge_costs.reservation_lamports
            active_days=[value for value in days.values() if value['observed']]
            books[role]={'counts':dict(total),'distinct_observed_mints':len(self.mints[role]),
                'observed_utc_days':len(active_days),'positive_observed_days':sum(d['net_pnl_lamports']>0 for d in active_days),
                'observed_net_return':pnl/notional if notional else None,
                'observed_gross_reference_return':total['gross_reference_sum']/total['gross_reference_observed'] if total['gross_reference_observed'] else None,
                'explicit_cost_over_entry_notional':total['modeled_cost_lamports']/notional if notional else None,
                'complete_net_return':pnl/notional if notional and not unknown and not pending else None,
                'net_per_reserved_lamport':pnl/reservations if reservations and not unknown and not pending else None,
                'net_lamports_per_formed_decision':pnl/self.formed if self.formed and not unknown and not pending else None,
                'zero_recovery_stress_pnl_lamports':pnl-total['unrecovered_entry_cost_lamports'] if not pending else None,
                'daily':{day:dict(value) for day,value in sorted(days.items())}}
        return {'version':'independent_native_round_trips_v1','roles':books,'formed_decisions':self.formed,'abstained_decisions':self.abstained,
            'screen_supports_portfolio_study':supports(books,self.spec.feature),'qualification_eligible':False,
            'scope':'Independent hypothetical opportunities at a fixed reservation; dependent labels, no portfolio fills, NAV or significance claim. Observed returns exclude unavailable exits; complete returns withheld for unresolved inventory.'}
