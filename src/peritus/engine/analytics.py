"""Reconciled development attribution and paired time-block diagnostics.

Analysis never feeds selection, fills, risk limits or qualification. Removing
contributors is arithmetic on the recorded path, not another portfolio replay.
"""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import math

import numpy as np

from peritus.research.files import canonical
from peritus.engine.money import money, units as micros, accounting, currency

VERSION='book_attribution_time_blocks_v1'
POLICY={
    'version':VERSION,'block_days':2,'minimum_complete_days':20,'resamples':32768,
    'seed':'peritus-paired-circular-v1','family_error_bps':500,
    'family_size':30,  # Three baseline endpoints times the full ten-trial allowance.
    'endpoints':['cash','simple_momentum','uniform_top_n'],
    'method':'paired circular block percentile intervals for mean daily account-denominated P&L/excess',
    'family_rule':'Bonferroni across three baseline endpoints and ten configurations; stresses are descriptive only.',
    'scope':'Exploratory approximation conditional on the frozen development model; no qualification or guaranteed coverage.',
    'limitations':[
        'Two-day blocks assume sufficiently stationary weak dependence; longer dependence and regime changes can invalidate coverage.',
        'Resampling preserves paired book/cross-section aggregates, not a new execution path; it does not rerun orders.',
        'Incomplete days, capture gaps and mismatched endpoint clocks suppress intervals; unfavorable days are never selectively dropped.',
        'Twenty complete days is an analysis sufficiency floor, not a new funded waiting period or a claim of independent days.',
        'Adjustment covers only the declared batch family; related unregistered/adaptive searches require separate review.']}




def identity(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def concentration(rows):
    """Raw contributions avoid cancellation hiding profit or risk concentration."""
    positive=[max(0,r['net_units']) for r in rows]
    absolute=[abs(r['net_units']) for r in rows]
    exposure=[r['notional_time'] for r in rows]
    def metric(values):
        total=sum(values)
        return {'largest_share_bps':max(values,default=0)*10000//total if total else None,
            'hhi_bps':sum(v*v for v in values)*10000//(total*total) if total else None}
    return {'positive_profit':metric(positive),'absolute_pnl':metric(absolute),'entry_notional_time':metric(exposure)}


def sensitivity(rows,total):
    winners=sorted((r for r in rows if r['net_units']>0),key=lambda r:(-r['net_units'],str(r['identity'])))
    return {str(n):{'removed_identities':[r['identity'] for r in winners[:n]],
        'removed_positive_contribution_account':money(sum(r['net_units'] for r in winners[:n])),
        'remaining_book_pnl_account':money(total-sum(r['net_units'] for r in winners[:n]))} for n in (1,3)}


class Attribution:
    def __init__(self,max_age,account_currency="USDC"):
        self.account_currency=account_currency
        self.max_age=max_age
        self.orders={};self.cashflows=Counter();self.time=Counter()
        self.buys=Counter();self.closes=Counter();self.held={};self.prior_held={}
        self.prior_at=None;self.boundary=None;self.period_ok=True;self.days=[]
        self.prior_due=None
        self.last_values=Counter();self.first_at=None;self.last_at=None

    def observe(self,event):
        if event['type']=='journal' and 'order_id' in event:
            order=event['order_id'];mint=event['mint']
            if order not in self.orders:
                creator=event.get('coin_creator')
                if not isinstance(creator,str) or not creator or creator=='11111111111111111111111111111111':creator=None
                self.orders[order]=(mint,creator)
            group=self.orders[order]
            if group[0]!=mint:raise ValueError('Attribution order changed mint')
            self.cashflows[group]+=sum(int(p['units']) for p in event['postings']
                if p['asset']==self.account_currency and p['account']=='wallet:cash')
            if event['reason']=='simulated_buy':
                self.held[order]=event['entry_notional_units'];self.buys[group]+=1
            if event['reason']=='simulated_sell':
                self.held.pop(order);self.closes[group]+=1
        if event['type']!='nav':return
        now=datetime.fromisoformat(event['at']).astimezone(timezone.utc)
        due=datetime.fromisoformat(event['sampling_due_at']) if event.get('sampling_due_at') else None
        if self.prior_at is not None:
            elapsed=now-self.prior_at
            if elapsed<timedelta(0):raise ValueError('Attribution clock regressed')
            units=(elapsed.days*86400+elapsed.seconds)*10**6+elapsed.microseconds
            for order,notional in self.prior_held.items():self.time[self.orders[order]]+=notional*units
            self.period_ok&=elapsed.total_seconds()<=self.max_age
        if due is None:
            self.period_ok=False
        elif self.prior_due is not None:
            self.period_ok&=(due-self.prior_due).total_seconds() in (0,60)
        self.period_ok&=event['currency_mark_state']=='valid'
        boundary=datetime.combine(now.date(),datetime.min.time(),timezone.utc)
        if self.boundary is None or now.date()!=self.boundary['day']:
            # Use a real observation just after midnight; never interpolate or
            # turn a missing boundary into a zero-return day.
            if (now-boundary).total_seconds()<=self.max_age:
                if self.boundary is not None and now.date()==self.boundary['day']+timedelta(days=1):
                    self.days.append({'utc_date':self.boundary['day'].isoformat(),
                        'start_at':self.boundary['at'],'end_at':event['at'],
                        'change_account':money(event['liquidation_nav_units']-self.boundary['nav']),
                        'capture_complete':self.period_ok})
                self.boundary={'day':now.date(),'at':event['at'],'nav':event['liquidation_nav_units']}
                self.period_ok=event['currency_mark_state']=='valid' and due is not None
        self.last_values=Counter()
        for value in event['position_values_units']:
            self.last_values[self.orders[value['order_id']]]+=value['recoverable_units']
        self.prior_at=now;self.prior_held=dict(self.held)
        self.prior_due=due
        if self.first_at is None:self.first_at=event['at']
        self.last_at=event['at']

    @accounting
    def summary(self,total,notional_time):
        groups=set(self.cashflows)|set(self.last_values)|set(self.time)
        raw=[{'mint':mint,'creator':creator,'cash':self.cashflows[(mint,creator)],
            'terminal':self.last_values[(mint,creator)],'notional_time':self.time[(mint,creator)],
            'buys':self.buys[(mint,creator)],'closes':self.closes[(mint,creator)]} for mint,creator in groups]
        if sum(r['cash']+r['terminal'] for r in raw)!=total or sum(r['notional_time'] for r in raw)!=notional_time:
            raise ValueError('Attribution does not reconcile to book')
        def aggregate(field):
            aggregated={}
            for r in raw:
                key=r[field]
                row=aggregated.setdefault(key,{'identity':key,'cash':0,'terminal':0,'notional_time':0,'buys':0,'closes':0})
                for k in ('cash','terminal','notional_time','buys','closes'):row[k]+=r[k]
            rows=sorted(aggregated.values(),key=lambda r:(r['identity'] is None,str(r['identity'])))
            for r in rows:r['net_units']=r['cash']+r['terminal']
            return {'contributors':[{'identity':r['identity'],'net_contribution_account':money(r['net_units']),
                'cashflow_account':money(r['cash']),'terminal_recovery_account':money(r['terminal']),
                'entry_notional_units_microseconds':str(r['notional_time']),
                'buys':r['buys'],'closed_round_trips':r['closes']} for r in rows],
                'concentration':concentration(rows),'remove_top_positive_contributors':sensitivity(rows,total)}
        unknown=[r for r in raw if r['creator'] is None]
        return {'account_currency':self.account_currency,'version':VERSION,'net_contribution_account':money(total),
            'creator_identity_basis':'Pool coin_creator at first landed entry attempt; immutable per order. Not verified beneficial ownership.',
            'creator_identity_complete':not unknown,'unknown_creator_buys':sum(r['buys'] for r in unknown),
            'unknown_creator_cashflow_account':money(sum(r['cash'] for r in unknown)),
            'unknown_creator_notional_time':str(sum(r['notional_time'] for r in unknown)),
            'sensitivity_scope':'Arithmetic removal of positive contributors on the fixed recorded path; no rerun, reallocation or strategy verdict.',
            'by_mint':aggregate('mint'),'by_pool_coin_creator':aggregate('creator'),
            'observation_start_at':self.first_at,'observation_end_at':self.last_at,
            'boundary_max_age_seconds':self.max_age,'boundary_days':self.days}


@accounting
def paired_daily(left,right):
    l={r['utc_date']:r for r in left['daily']};r={r['utc_date']:r for r in right['daily']}
    if set(l)!=set(r):raise ValueError('Compared books have different daily clocks')
    return [{'utc_date':day,'candidate_change_account':l[day]['change_account'],
        'reference_change_account':r[day]['change_account'],
        'net_excess_account':money(micros(l[day]['change_account'])-micros(r[day]['change_account']))} for day in sorted(l)]


def circular_indices(length,replicate):
    """One shared draw across every endpoint; fixed adjacent-day blocks wrap."""
    selected=[]
    for block in range(math.ceil(length/POLICY['block_days'])):
        start=int(identity([POLICY['seed'],replicate,block]),16)%length
        selected.extend((start+i)%length for i in range(POLICY['block_days']))
    return selected[:length]


def expected_days(attribution):
    first=datetime.fromisoformat(attribution['observation_start_at']).astimezone(timezone.utc)
    last=datetime.fromisoformat(attribution['observation_end_at']).astimezone(timezone.utc)
    start=datetime.combine(first.date(),datetime.min.time(),timezone.utc)
    if (first-start).total_seconds()>attribution['boundary_max_age_seconds']:start+=timedelta(days=1)
    days=[]
    while start.date()<last.date():
        days.append(start.date().isoformat());start+=timedelta(days=1)
    return days


@accounting
def study_analysis(cases):
    baseline={role:book for role,book in cases['baseline']['books'].items()
        if role=='candidate' or role in POLICY['endpoints']}
    blocks={role:book['summary']['attribution']['boundary_days'] for role,book in baseline.items()}
    dates={role:[r['utc_date'] for r in rows] for role,rows in blocks.items()}
    candidate=blocks['candidate'];n=len(candidate);reasons=[]
    if n<POLICY['minimum_complete_days']:reasons.append('too_few_complete_utc_days')
    if any(days!=dates['candidate'] for days in dates.values()):reasons.append('unmatched_days')
    if any(dates[role]!=expected_days(book['summary']['attribution']) for role,book in baseline.items()):
        reasons.append('missing_boundary_observations')
    if any(not r['capture_complete'] for rows in blocks.values() for r in rows):reasons.append('incomplete_capture')
    parsed=[datetime.fromisoformat(d) for d in dates['candidate']]
    if any(b-a!=timedelta(days=1) for a,b in zip(parsed,parsed[1:])):reasons.append('noncontiguous_days')
    if all(days==dates['candidate'] for days in dates.values()) and any(any((a['start_at'],a['end_at'])!=(b['start_at'],b['end_at'])
        for a,b in zip(candidate,rows,strict=True)) for rows in blocks.values()):reasons.append('unmatched_boundary_clocks')
    vectors={}
    if all(days==dates['candidate'] for days in dates.values()):
        left=[micros(r['change_account']) for r in candidate]
        vectors={'cash':left,**{role:[a-micros(b['change_account']) for a,b in zip(left,rows,strict=True)]
            for role,rows in blocks.items() if role!='candidate'}}
    estimates={name:{'mean_daily_pnl_or_excess_account':money(Decimal(sum(vectors[name]))/n) if n and name in vectors else None,
        'adjusted_interval_account':None} for name in POLICY['endpoints']}
    if not reasons:
        # At most one small integer matrix, shared by all three endpoints.
        indices=np.asarray([circular_indices(n,i) for i in range(POLICY['resamples'])])
        tail=POLICY['family_error_bps']/10000/(2*POLICY['family_size'])
        lo=math.floor(tail*(POLICY['resamples']-1));hi=math.ceil((1-tail)*(POLICY['resamples']-1))
        for name in POLICY['endpoints']:
            samples=sorted(sum(vectors[name][int(j)] for j in row) for row in indices)
            estimates[name]['adjusted_interval_account']=[money(samples[lo]//n),money(-(-samples[hi]//n))]
    result={'version':VERSION,'policy':deepcopy(POLICY),'policy_hash':identity(POLICY),
        'state':'insufficient_evidence' if reasons else 'available_approximation',
        'insufficient_reasons':reasons,'boundary_days':n,'estimates':estimates,
        'scope':'Baseline book P&L and budget-matched excess only; no exact full-cohort net benchmark or promotion.'}
    return result


@accounting
def validate_attribution(summary,max_age):
    """Parent-side reconciliation without trusting rounded shares or totals."""
    from peritus.research.metrics import validate_statistics
    if 'trade_statistics' in summary:validate_statistics(summary)
    expected_scale={'SOL':10**9,'USDC':10**6}.get(summary.get('account_currency'))
    if expected_scale is not None and summary.get('account_unit_scale')!=expected_scale:raise ValueError('Account denomination rejected')
    fraction=summary.get('maximum_drawdown_fraction')
    if fraction is not None:
        loss,peak=fraction['loss_units'],fraction['peak_units']
        if (type(loss) is not int or type(peak) is not int or not 0<=loss<=peak or peak<=0
            or summary['maximum_drawdown_bps']!=-(-loss*10000//peak)):
            raise ValueError('Exact drawdown arithmetic rejected')
    attribution=summary['attribution'];total=micros(summary['modeled_net_pnl_account'])
    if (attribution['version']!=VERSION or micros(attribution['net_contribution_account'])!=total
        or attribution['boundary_max_age_seconds']!=max_age):
        raise ValueError('Attribution identity/net total rejected')
    for field in ('by_mint','by_pool_coin_creator'):
        group=attribution[field];raw=[]
        for row in group['contributors']:
            net=micros(row['net_contribution_account']);cash=micros(row['cashflow_account']);terminal=micros(row['terminal_recovery_account'])
            if (net!=cash+terminal or terminal<0 or any(type(row[k]) is not int or row[k]<0 for k in ('buys','closed_round_trips'))
                or (field=='by_mint' and not isinstance(row['identity'],str))
                or (row['identity'] is not None and (not isinstance(row['identity'],str) or not row['identity']))):
                raise ValueError('Attribution cash/recovery rejected')
            time=int(row['entry_notional_units_microseconds'])
            if time<0:raise ValueError('Negative attributed exposure')
            raw.append({'identity':row['identity'],'net_units':net,'notional_time':time})
        if (len({r['identity'] for r in raw})!=len(raw) or sum(r['net_units'] for r in raw)!=total
            or sum(r['notional_time'] for r in raw)!=int(summary['deployed_entry_notional_units_microseconds'])
            or sum(micros(r['cashflow_account']) for r in group['contributors'])!=micros(summary['ending_cash_account'])-micros(summary['initial_cash_account'])
            or sum(r['buys'] for r in group['contributors'])!=summary['counts'].get('buys',0)
            or sum(r['closed_round_trips'] for r in group['contributors'])!=summary['counts'].get('round_trips',0)
            or group['concentration']!=concentration(raw) or group['remove_top_positive_contributors']!=sensitivity(raw,total)):
            raise ValueError('Attribution concentration/reconciliation rejected')
    unknown=[r for r in attribution['by_pool_coin_creator']['contributors'] if r['identity'] is None]
    if (type(attribution['creator_identity_complete']) is not bool
        or type(attribution['unknown_creator_buys']) is not int
        or attribution['creator_identity_complete']!=(not unknown)
        or attribution['unknown_creator_buys']!=sum(r['buys'] for r in unknown)
        or attribution['unknown_creator_cashflow_account']!=money(sum(micros(r['cashflow_account']) for r in unknown))
        or attribution['unknown_creator_notional_time']!=str(sum(int(r['entry_notional_units_microseconds']) for r in unknown))):
        raise ValueError('Unknown creator coverage rejected')
    prior=micros(summary['initial_cash_account']);days=[]
    for row in summary['daily']:
        prior+=micros(row['change_account']);days.append(row['utc_date'])
        if micros(row['closing_nav_account'])!=prior:raise ValueError('Daily NAV accounting rejected')
    if prior!=micros(summary['ending_liquidation_nav_account']) or sorted(set(days))!=days:
        raise ValueError('Daily NAV clocks/total rejected')
    days=[]
    start=datetime.fromisoformat(attribution['observation_start_at'])
    end=datetime.fromisoformat(attribution['observation_end_at'])
    if start.tzinfo is None or end.tzinfo is None or end<start:raise ValueError('Analysis observation clocks rejected')
    for row in attribution['boundary_days']:
        day=datetime.fromisoformat(row['utc_date']).replace(tzinfo=timezone.utc)
        left=datetime.fromisoformat(row['start_at']);right=datetime.fromisoformat(row['end_at'])
        if (left.tzinfo is None or right.tzinfo is None or not start<=left<right<=end
            or not 0<=(left-day).total_seconds()<=max_age
            or not 0<=(right-day-timedelta(days=1)).total_seconds()<=max_age
            or type(row['capture_complete']) is not bool):raise ValueError('Daily analysis boundary rejected')
        micros(row['change_account']);days.append(row['utc_date'])
    if sorted(set(days))!=days:raise ValueError('Duplicate or unordered analysis days')
