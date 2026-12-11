"""Causal, streaming factor diagnostics. No portfolio execution or signing tools."""
from bisect import bisect_right
from collections import Counter,deque
from dataclasses import dataclass
from datetime import datetime,timedelta,timezone
import gzip
import json
import math
from pathlib import Path
import sys

import numpy as np

from peritus.research.files import canonical,write_json
from peritus.research.spec import EdgeScreenSpec, parse_screen


def clock(value):
    result=datetime.fromisoformat(value)
    if result.tzinfo is None:raise ValueError('Naive research clock')
    return result.astimezone(timezone.utc)


@dataclass(frozen=True)
class _SignalReferences:
    currency: str
    prices: dict
    eligible: frozenset


def index_round(row,*,signal_currency=None):
    row=dict(row)
    row.pop('_signal_references',None)
    row['_time']=clock(row['available_at']);row['_due']=clock(row['due_at'])
    row['_points']={point['mint']:point for point in row['observations']}
    if len(row['_points'])!=len(row['observations']):raise ValueError('Duplicate mint in a round')
    if signal_currency is not None:
        if signal_currency not in ('SOL','USDC'):raise ValueError('Unsupported signal currency')
        # Replay frames come from immutable, checksum-bound observations. Cache
        # their scalar references once, bounded by the existing history deque.
        # Malformed values retain the original lazy validation/error ordering.
        try:
            prices={p['mint']:reference(row,p,signal_currency) for p in row['observations']}
            eligible=frozenset(p['mint'] for p in row['observations'] if p['selected'] and prices[p['mint']] is not None)
        except (ValueError,TypeError,KeyError,OverflowError):pass
        else:row['_signal_references']=_SignalReferences(signal_currency,prices,eligible)
    return row


def signal_reference(row,mint,currency):
    cache=row.get('_signal_references')
    if isinstance(cache,_SignalReferences) and cache.currency==currency:return cache.prices.get(mint)
    return reference(row,row['_points'].get(mint),currency)


def asof(history,when,maximum_age):
    times=[row['_time'] for row in history]
    index=bisect_right(times,when)-1
    if index<0:return None
    row=history[index]
    return row if 0<=(when-row['_time']).total_seconds()<=maximum_age else None


def reference(row,point,denomination="USDC"):
    if point is None or not point.get('valid') or point.get('spot_quote') is None:return None
    if denomination=='USDC' and row['marks'].get('state')!='valid':return None
    if not point.get('controls_reviewed',False):return None
    # Virtual quote reserves can leave a positive marginal price after the
    # physical quote vault is empty. That is no recoverable exit observation.
    if int(point.get('quote_reserve') or 0)<=0:return None
    price=float(point['spot_quote'])*(float(row['marks']['sol_usdc']) if denomination=='USDC' else 1)
    return price if math.isfinite(price) and price>0 else None


def rank_values(values):
    values=np.asarray(values,dtype=float)
    order=np.argsort(values,kind='stable');ranks=np.empty(len(values),dtype=float)
    start=0
    while start<len(order):
        end=start+1
        while end<len(order) and values[order[end]]==values[order[start]]:end+=1
        ranks[order[start:end]]=(start+end-1)/2
        start=end
    return ranks


def rank_ic(scores,labels):
    left=rank_values(scores);right=rank_values(labels)
    if len(left)<2 or np.std(left)==0 or np.std(right)==0:return None
    result=float(np.corrcoef(left,right)[0,1])
    return result if math.isfinite(result) else None


def residuals(rows):
    controls=np.array([[math.log1p(row['age_minutes']),math.log(row['physical_depth_account'])] for row in rows],dtype=float)
    scale=controls.std(axis=0)
    if np.any(scale<1e-12):return None
    design=np.column_stack([np.ones(len(rows)),(controls-controls.mean(axis=0))/scale])
    y=np.array([row['log_momentum'] for row in rows],dtype=float)
    beta,_,rank,_=np.linalg.lstsq(design,y,rcond=None)
    if rank!=3 or np.linalg.cond(design)>1e8:return None
    return y-design@beta


def executable_at_formation(row,point,when,maximum_age):
    """Use only the current authenticated state; never promise a later fill."""
    from peritus.data.execution import quote_inputs
    from peritus.engine.amm import QuoteError
    if not 0 <= (when-clock(point['available_at'])).total_seconds() <= maximum_age:
        return False
    if type(point.get('slot')) is not int or point['slot']<=0:return False
    try:
        reserves,schedule=quote_inputs(row,point)
        schedule.resolve(reserves)
    except QuoteError:return False
    return schedule.buy_enabled and schedule.sell_enabled


def observed_activity_score(point,when,feature):
    """Vendor rolling observation, not a disjoint bar, wallet count or order flow."""
    value=point.get('activity') or {}
    if (value.get('source')!='dexscreener' or value.get('state')!='observed' or
        value.get('mint')!=point['mint'] or value.get('pool')!=point['pool'] or not value.get('available_at')):return None
    if not 0<=(when-clock(value['available_at'])).total_seconds()<=900:return None
    if feature=='observed_activity_imbalance':
        buys,sells=value.get('buys_m5'),value.get('sells_m5')
        if type(buys) is not int or type(sells) is not int or min(buys,sells)<0 or buys+sells==0:return None
        return (buys-sells)/(buys+sells)
    try:short,long=float(value['volume_m5_usd']),float(value['volume_h1_usd'])
    except (KeyError,TypeError,ValueError,OverflowError):return None
    if not math.isfinite(short) or not math.isfinite(long) or short<0 or long<=0:return None
    return math.log1p(short)-math.log1p(long/12)


def form_decision(history,when,spec):
    from peritus.engine.path_features import PATH_FEATURES,path_score
    features={c.feature for c in spec.components} if spec.feature=='rank_blend' else {spec.feature}
    current=asof(history,when,spec.observation_max_age_seconds)
    previous=asof(history,when-timedelta(minutes=spec.lookback_minutes),spec.observation_max_age_seconds)
    start=asof(history,when-timedelta(minutes=spec.warmup_minutes),spec.observation_max_age_seconds)
    result={'decision_at':when.isoformat(),'status':'skipped','reason':None,'cohort':[],
            'feature_available_at':current['available_at'] if current else None}
    if current is None or previous is None or start is None:
        return result|{'reason':'incomplete_sampling_history'}
    window=[row for row in history if start['_due']<=row['_due']<=current['_due'] and row['_time']<=when]
    if any(b['_due']-a['_due']!=timedelta(minutes=1) for a,b in zip(window,window[1:])):
        return result|{'reason':'sampling_gap'}
    if any(row['policy_version']!=current['policy_version'] for row in window):
        return result|{'reason':'capture_policy_changed'}
    if spec.signal_currency=='USDC' and any(row['marks'].get('state')!='valid' for row in window):
        return result|{'reason':'missing_currency_history'}
    cached=[row.get('_signal_references') for row in window]
    prepared=bool(cached) and all(isinstance(value,_SignalReferences) and value.currency==spec.signal_currency for value in cached)
    continuous=None
    if prepared:
        continuous=set(cached[0].eligible)
        for value in cached[1:]:continuous.intersection_update(value.eligible)
    sample=[row for row in window if previous['_due']<=row['_due']<=current['_due']] if features&(PATH_FEATURES|{'steady_return_fraction','depth_deficit_avoidance'}) else []
    excluded=Counter();cohort=[];depth_paths={}
    for point in current['observations']:
        mint=point['mint']
        if not point['selected']:
            excluded['not_captured']+=1;continue
        if not point.get('controls_reviewed',False):
            excluded['unsupported_token_controls']+=1;continue
        age=(when-clock(point['graduated_at'])).total_seconds()/60
        if age<spec.minimum_age_minutes:
            excluded['age']+=1;continue
        if spec.opportunity_policy is not None and (
            (spec.opportunity_policy.age_band=='through_two_hours' and age>120) or
            (spec.opportunity_policy.age_band=='after_two_hours' and age<=120)):
            excluded['opportunity_age_band']+=1;continue
        complete=(mint in continuous) if prepared else all((p:=row['_points'].get(mint)) is not None and p['selected'] and reference(row,p,spec.signal_currency) is not None for row in window)
        if not complete:
            excluded['incomplete_continuous_history']+=1;continue
        price=signal_reference(current,mint,spec.signal_currency);old=signal_reference(previous,mint,spec.signal_currency)
        depth=float(point['quote_reserve'])/1e9*(float(current['marks']['sol_usdc']) if spec.signal_currency=='USDC' else 1)
        if price is None or old is None or depth<=0 or not math.isfinite(depth):
            excluded['invalid_price_or_depth']+=1;continue
        if spec.opportunity_policy is not None and not executable_at_formation(current,point,when,spec.observation_max_age_seconds):
            excluded['unsupported_formation_execution']+=1;continue
        activity_score=None
        if spec.feature in ('observed_activity_imbalance','observed_activity_intensity'):
            activity_score=observed_activity_score(point,when,spec.feature)
            if activity_score is None:
                excluded['missing_causal_vendor_activity']+=1;continue
        cohort.append({'mint':mint,'pool':point['pool'],'log_momentum':math.log(price/old),
            'age_minutes':age,'physical_depth_account':depth,'controls_reviewed':point['controls_reviewed']})
        if activity_score is not None:cohort[-1]['activity_score']=activity_score
        if features&PATH_FEATURES:
            prices=[signal_reference(row,mint,spec.signal_currency) for row in sample]
            depths=[float(row['_points'][mint]['quote_reserve'])/1e9 for row in sample] if 'physical_depth_growth' in features else []
            if depths and any(d<=0 or not math.isfinite(d) for d in depths):
                cohort.pop();excluded['invalid_physical_depth_history']+=1;continue
            scores={feature:path_score(feature,prices,depths) for feature in sorted(features&PATH_FEATURES)}
            if spec.feature=='rank_blend':cohort[-1]['path_scores']=scores
            else:cohort[-1]['path_score']=scores[spec.feature]
        if spec.feature=='depth_deficit_avoidance':
            depth_paths[mint]=[float(row['_points'][mint]['quote_reserve'])/1e9 for row in sample]
        if 'steady_return_fraction' in features:
            # Complete minute history and availability were checked above. Count
            # flat minutes too: a single jump is not fifteen steady increases.
            if not features&PATH_FEATURES:prices=[signal_reference(row,mint,spec.signal_currency) for row in sample]
            if len(prices)<2:raise ValueError('Reviewed path primitive needs a complete lookback')
            cohort[-1]['steady_return_fraction']=sum((b>a)-(b<a) for a,b in zip(prices,prices[1:]))/(len(prices)-1)
    result['excluded']=dict(excluded);result['capture_candidates']=current['candidate_count']
    result['sample_diagnostics']={'version':'causal_sample_funnel_v1',
        'capture_candidates':current['candidate_count'],'eligible_names':len(cohort),'pre_entry_traits':{}}
    if cohort:
        for name,key in (('age_minutes','age_minutes'),('current_physical_depth_account','physical_depth_account'),
            ('price_log_change','log_momentum')):
            values=[point[key] for point in cohort]
            result['sample_diagnostics']['pre_entry_traits'][name]={'observations':len(values),'total':sum(values),
                'minimum':min(values),'maximum':max(values)}
    if len(cohort)<spec.minimum_names:
        return result|{'reason':'insufficient_cross_section','eligible_names':len(cohort)}
    if spec.feature=='depth_deficit_avoidance':
        from peritus.engine.depth import form
        diagnostics=result['sample_diagnostics']
        matched,reason=form(cohort,depth_paths,spec.depth_protocol,spec.minimum_names,spec.top_n,diagnostics)
        result['sample_diagnostics']=diagnostics
        if reason:return result|{'reason':reason,'eligible_names':len(cohort)}
        cohort=matched['cohort'];result['depth_matching']=matched['depth_matching']
        scores=[p['score'] for p in cohort]
    elif spec.feature=='residual_momentum':scores=residuals(cohort)
    elif spec.feature=='momentum':scores=[row['log_momentum'] for row in cohort]
    elif spec.feature=='price_reversal':scores=[-row['log_momentum'] for row in cohort]
    elif spec.feature=='steady_return_fraction':scores=[row['steady_return_fraction'] for row in cohort]
    elif spec.feature in ('observed_activity_imbalance','observed_activity_intensity'):scores=[row['activity_score'] for row in cohort]
    elif spec.feature in PATH_FEATURES:scores=[row['path_score'] for row in cohort]
    elif spec.feature=='rank_blend':
        scores=np.zeros(len(cohort),dtype=float)
        for component in spec.components:
            feature=component.feature
            if feature=='residual_momentum':raw=residuals(cohort)
            elif feature=='momentum':raw=[row['log_momentum'] for row in cohort]
            elif feature=='price_reversal':raw=[-row['log_momentum'] for row in cohort]
            elif feature=='steady_return_fraction':raw=[row['steady_return_fraction'] for row in cohort]
            else:raw=[row['path_scores'][feature] for row in cohort]
            if raw is None:return result|{'reason':'rank_deficient_controls','eligible_names':len(cohort)}
            scores+=component.weight*(2*rank_values(raw)/(len(cohort)-1)-1)
        scores/=sum(abs(component.weight) for component in spec.components)
    else:raise ValueError('Unreviewed signal primitive')
    if scores is None:return result|{'reason':'rank_deficient_controls','eligible_names':len(cohort)}
    for row,score in zip(cohort,scores,strict=True):
        row['score']=float(score)
        if not math.isfinite(row['score']):raise ValueError('Non-finite factor score')
    count=min(spec.top_n,len(cohort))
    candidates=[r for r in cohort if r.get('depth_group','stable')=='stable']
    if spec.opportunity_policy is not None:
        policy=spec.opportunity_policy
        median=float(np.median([r['log_momentum'] for r in cohort]))
        market_open=policy.market_condition=='unconditional' or median>0
        candidates=[r for r in candidates if market_open and (
            policy.individual_condition=='unconditional' or r['score']>0)]
        eligible={r['mint'] for r in candidates}
        for row in cohort:row['opportunity_eligible']=row['mint'] in eligible
        count=min(count,len(candidates))
        result['opportunity']={'version':policy.version,'cohort_median_log_return':median,
            'market_condition_passed':market_open,'candidate_count':len(candidates),
            'selected_count':count,'abstained':count==0}
        result['sample_diagnostics'].update(opportunity_names=len(candidates),selected_opportunities=count,
            abstained_decisions=int(count==0))
    selected={row['mint'] for row in sorted(candidates,key=lambda row:(-row['score'],row['mint']))[:count]}
    reference_cohort=candidates if spec.opportunity_policy is not None else cohort
    simple={row['mint'] for row in sorted(reference_cohort,key=lambda row:(-row['log_momentum'],row['mint']))[:count]}
    for row in cohort:
        row.update(selected=row['mint'] in selected,simple_momentum_selected=row['mint'] in simple,
                   label_status='pending',gross_reference_return=None)
    return result|{'status':'formed','reason':None,'cohort':cohort,'eligible_names':len(cohort),
        'entry_target_at':(when+timedelta(seconds=spec.entry_delay_seconds)).isoformat()}


def finish_decision(decision):
    cohort=decision['cohort']
    observed=[row for row in cohort if row['label_status']=='observed']
    complete=len(observed)==len(cohort) and bool(cohort)
    decision['outcome_counts']=dict(Counter(row['label_status'] for row in cohort))
    decision['complete_outcomes']=complete
    decision['rank_ic']=rank_ic([row['score'] for row in observed],[row['gross_reference_return'] for row in observed]) if len(observed)>=2 else None
    decision['selected_gross_reference_mean']=None
    decision['benchmark_gross_reference_mean']=None
    decision['simple_momentum_gross_reference_mean']=None
    decision['selection_excess']=None
    if complete:
        selected=[row['gross_reference_return'] for row in cohort if row['selected']]
        simple=[row['gross_reference_return'] for row in cohort if row['simple_momentum_selected']]
        decision['selected_gross_reference_mean']=sum(selected)/len(selected) if selected else None
        decision['benchmark_gross_reference_mean']=sum(row['gross_reference_return'] for row in cohort)/len(cohort)
        decision['simple_momentum_gross_reference_mean']=sum(simple)/len(simple) if simple else None
        if selected:decision['selection_excess']=decision['selected_gross_reference_mean']-decision['benchmark_gross_reference_mean']
    mature=all(row['label_status']!='right_censored' for row in cohort)
    selected=[row for row in cohort if row['selected']]
    decision['selected_zero_recovery_scenario_mean']=(sum(row['gross_reference_return'] if row['label_status']=='observed' else -1 for row in selected)/len(selected)) if mature and selected else None
    decision['status']='complete' if complete else ('right_censored' if not mature else 'incomplete_outcomes')
    if 'depth_matching' in decision:
        points={p['mint']:p for p in cohort};pairs=decision['depth_matching']['pairs']
        paired=[]
        for pair in pairs:
            left,right=points[pair['stable_mint']],points[pair['deficit_mint']]
            if left['label_status']=='observed' and right['label_status']=='observed':
                paired.append(left['gross_reference_return']-right['gross_reference_return'])
        decision['depth_matching'].update(observed_pairs=len(paired),
            gross_stable_minus_deficit_mean=sum(paired)/len(paired) if complete and paired else None,
            return_scope='gross_sampled_endpoints_only_no_cost_or_causal_acceptance')
    return decision


def evaluate(rounds,spec,emit):
    from peritus.research.calendar import round_window,entry_cutoff
    history=deque();pending=[];counts=Counter();outcomes=Counter();stats=[];next_decision=None;last_time=None;segment=None
    from peritus.engine.sampling import SampleFunnel
    depth_counts=Counter();depth_gross=[];sampling=SampleFunnel()
    from peritus.engine import edge
    diagnostic=edge.Diagnostic(spec) if isinstance(spec,EdgeScreenSpec) else None
    formation_order=deque();ready_decisions={}
    retain=timedelta(minutes=max(spec.warmup_minutes,spec.lookback_minutes)+5)
    def record(decision):
        counts[decision['status']]+=1
        if decision.get('reason'):counts['reason_'+decision['reason']]+=1
        sampling.observe(decision)
        if decision['cohort']:
            outcomes.update(decision['outcome_counts'])
            if decision['complete_outcomes']:
                stats.append({k:decision[k] for k in ('rank_ic','selected_gross_reference_mean','benchmark_gross_reference_mean',
                    'simple_momentum_gross_reference_mean','selection_excess')})
        if 'depth_matching' in decision:
            paired=decision['depth_matching'];depth_counts['formed_decisions']+=1
            depth_counts['formed_pairs']+=len(paired['pairs']);depth_counts['observed_pairs']+=paired['observed_pairs']
            if decision['complete_outcomes']:
                depth_counts['complete_decisions']+=1;depth_gross.append(paired['gross_stable_minus_deficit_mean'])
        if diagnostic is not None:diagnostic.observe(decision)
        emit(decision)
    def publish(decision):
        if diagnostic is None:return record(decision)
        # An unavailable entry can finish before an earlier long-horizon
        # opportunity. Preserve formation order without discarding either.
        ready_decisions[decision['decision_at']]=decision
        while formation_order and formation_order[0] in ready_decisions:
            record(ready_decisions.pop(formation_order.popleft()))
    for raw in rounds:
        row=index_round(raw,signal_currency=spec.signal_currency);now=row['_time']
        if last_time is not None and now<=last_time:raise ValueError('Research input is not chronological')
        current=round_window(raw)
        if last_time is not None and current!=segment:
            if current and segment and current[0]>segment[1] and pending:
                raise ValueError('Unresolved labels cannot cross excluded development dates')
            history.clear();next_decision=None
        segment=current
        last_time=now;history.append(row)
        if next_decision is None:
            cadence=spec.decision_minutes*60
            next_decision=datetime.fromtimestamp(math.ceil(now.timestamp()/cadence)*cadence,timezone.utc)
        while next_decision<=now:
            if segment is not None and next_decision>=entry_cutoff(segment[1],spec):
                next_decision+=timedelta(minutes=spec.decision_minutes)
                continue
            decision=form_decision(history,next_decision,spec)
            if diagnostic is not None:formation_order.append(decision['decision_at'])
            if decision['status']=='formed':
                if diagnostic is not None:edge.assign(decision)
                pending.append(decision)
            else:publish(decision)
            next_decision+=timedelta(minutes=spec.decision_minutes)
        keep=[]
        for decision in pending:
            if 'entry_at' not in decision:
                target=clock(decision['entry_target_at'])
                if now<target:keep.append(decision);continue
                if (now-target).total_seconds()>spec.endpoint_tolerance_seconds:
                    for point in decision['cohort']:
                        point['label_status']='entry_timeout'
                        if 'edge' in point:point['edge'].update(state='entry_unavailable',reason='entry_timeout')
                    publish(finish_decision(decision));continue
                decision['entry_at']=row['available_at']
                decision['exit_target_at']=(now+timedelta(minutes=spec.horizon_minutes,
                    seconds=spec.edge_costs.exit_delay_seconds if diagnostic is not None else 0)).isoformat()
                for point in decision['cohort']:
                    price=reference(row,row['_points'].get(point['mint']),spec.signal_currency)
                    point['entry_reference_account']=price
                    if price is None:point['label_status']='entry_unavailable'
                    if 'edge' in point:edge.enter(row,point,spec)
                keep.append(decision);continue
            target=clock(decision['exit_target_at'])
            if now<target:keep.append(decision);continue
            decision['exit_at']=row['available_at']
            late=(now-target).total_seconds()>spec.endpoint_tolerance_seconds
            for point in decision['cohort']:
                if point.get('edge',{}).get('state')=='entered':
                    if late:point['edge'].update(state='exit_unavailable',reason='outcome_timeout')
                    else:edge.exit(row,point,spec)
                if point['label_status']=='entry_unavailable':continue
                exit_point=row['_points'].get(point['mint'])
                price=reference(row,exit_point,spec.signal_currency)
                if late:point['label_status']='outcome_timeout'
                elif price is None:
                    point['label_status']='unusable_exit' if exit_point and exit_point.get('valid') and int(exit_point.get('quote_reserve') or 0)==0 else 'outcome_unavailable'
                else:
                    point['label_status']='observed';point['exit_reference_account']=price
                    point['gross_reference_return']=price/point['entry_reference_account']-1
            publish(finish_decision(decision))
        pending=keep
        while len(history)>1 and history[1]['_time']<now-retain:history.popleft()
    for decision in pending:
        for point in decision['cohort']:
            if point['label_status']=='pending':point['label_status']='right_censored'
            if point.get('edge',{}).get('state') in ('pending','entered'):
                point['edge']['state']='right_censored'
        publish(finish_decision(decision))
    if diagnostic is not None and (formation_order or ready_decisions):
        raise ValueError('Unpublished independent opportunity decisions')
    summary={'account_currency':spec.signal_currency,'decision_counts':dict(counts),'outcome_counts':dict(outcomes),'complete_decisions':len(stats),
             'missing_matured_outcomes':sum(n for name,n in outcomes.items() if name not in ('observed','right_censored'))}
    summary['sample_funnel']=sampling.summary()
    if diagnostic is not None:summary['edge_diagnostic']=diagnostic.summary()
    for key in ('rank_ic','selected_gross_reference_mean','benchmark_gross_reference_mean','simple_momentum_gross_reference_mean','selection_excess'):
        values=[row[key] for row in stats if row[key] is not None]
        # Missing losers cannot disappear into a profitable complete-case mean.
        summary['descriptive_mean_'+key]=sum(values)/len(values) if values and summary['missing_matured_outcomes']==0 else None
    if spec.feature=='depth_deficit_avoidance':
        summary['depth_matching']={'version':spec.depth_protocol.version,'counts':dict(depth_counts),
            'descriptive_mean_gross_stable_minus_deficit':sum(depth_gross)/len(depth_gross)
                if depth_gross and summary['missing_matured_outcomes']==0 else None,
            'scope':'Complete pre_entry_matched_cohorts_only; no p_value, causal effect, net return or financial acceptance'}
    return summary


def run(input_dir,output_dir):
    input_dir=Path(input_dir);output_dir=Path(output_dir)
    spec=parse_screen(json.loads((input_dir/'spec.json').read_text()))
    manifest=json.loads((input_dir/'manifest.json').read_text())
    from peritus.research.packet import packet_digest
    if packet_digest({k:v for k,v in manifest.items() if k!='dataset_hash'})!=manifest['dataset_hash']:
        raise ValueError('Dataset manifest identity mismatch')
    if manifest.get('scope')=='supplied_exposed_development':
        from peritus.research.files import development_scope
        if not development_scope(manifest):raise ValueError('Supplied screen needs original unqualified development provenance')
    from peritus.engine.frames import read_frames
    with (output_dir/'decisions.jsonl.gz').open('xb') as target:
        with gzip.GzipFile(filename='',fileobj=target,mode='wb',mtime=0,compresslevel=3 if isinstance(spec,EdgeScreenSpec) else 9) as result:
            summary=evaluate(read_frames(input_dir/'rounds.jsonl.gz',expected_sha256=manifest['rounds_sha256']),spec,
                             lambda row:result.write(canonical(row)+b'\n'))
    enough=(manifest['acceptance']['capture_seven_day_gate'] and summary['complete_decisions']>=spec.minimum_complete_decisions
            and summary['missing_matured_outcomes']==0)
    report={'schema_version':1,'kind':'factor_screen','scope':'development_observed_cohort',
        'runtime':{'python':sys.version.split()[0],'numpy':np.__version__},
        'outcome':'exploratory_only' if enough else 'insufficient_evidence','dataset_hash':manifest['dataset_hash'],
        'config_hash':spec.digest,'source_hash':manifest['source_hash'],'spec':spec.model_dump(),
        'summary':summary,'execution_pnl':None,'trading_authorized':False,
        'limitations':['Gross sampled endpoint diagnostics; no executable fills, fees, gas, impact or portfolio NAV.',
            'Long-only top-N selections are independent diagnostic cohorts, not overlapping traded books. Full-cohort equal-weight is a statistical comparator only.',
            'Only complete fixed formation cohorts enter headline means; unavailable outcomes remain in the denominator.',
            'Right-censored labels wait for future observations; missing/unsellable exits are not silently deleted.',
            'Zero-recovery scenario substitutes a complete loss for unknown outcomes; it is a stress, not observed profit.',
            'Overlapping horizons and repeated tokens are dependent. No Sharpe, p-values or promotion verdict is calculated.',
            'This development dataset is exposed and cannot later serve as untouched holdout evidence.']}
    if isinstance(spec,EdgeScreenSpec):
        from peritus.research.gates import development_coverage
        from peritus.research.policy import load_policy
        complete=development_coverage(manifest['acceptance'],load_policy())
        summary['edge_diagnostic']['original_coverage_complete']=complete
        summary['edge_diagnostic']['screen_supports_portfolio_study'] &= complete
        report['scope']='development_independent_edge_diagnostic'
        report['qualification_eligible']=False
        report['outcome']='exploratory_only' if complete and summary['edge_diagnostic']['roles']['candidate']['counts'].get('observed',0)>=100 else 'insufficient_evidence'
        report['limitations'][0]='Gross sampled endpoints plus independent fixed-size native SOL modeled round trips; no observed fills or portfolio NAV.'
    write_json(output_dir/'acceptance.json',manifest['acceptance'])
    write_json(output_dir/'report.json',report)
    return report


if __name__=='__main__':
    try:run(Path(sys.argv[1]),Path(sys.argv[2]))
    except Exception as exc:
        print(json.dumps({'state':'technical_failure','error_type':type(exc).__name__}),file=sys.stderr)
        raise SystemExit(1) from None
