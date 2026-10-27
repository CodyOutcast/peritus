"""Causal, streaming factor diagnostics. No portfolio execution or signing tools."""
from bisect import bisect_right
from collections import Counter,deque
from datetime import datetime,timedelta,timezone
import gzip
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np

from peritus.research.files import canonical,checksum,write_json
from peritus.research.spec import ScreenSpec


def clock(value):
    result=datetime.fromisoformat(value)
    if result.tzinfo is None:raise ValueError('Naive research clock')
    return result.astimezone(timezone.utc)


def index_round(row):
    row=dict(row)
    row['_time']=clock(row['available_at']);row['_due']=clock(row['due_at'])
    row['_points']={point['mint']:point for point in row['observations']}
    if len(row['_points'])!=len(row['observations']):raise ValueError('Duplicate mint in a round')
    return row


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


def form_decision(history,when,spec):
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
    excluded=Counter();cohort=[]
    for point in current['observations']:
        mint=point['mint']
        if not point['selected']:
            excluded['not_captured']+=1;continue
        if not point.get('controls_reviewed',False):
            excluded['unsupported_token_controls']+=1;continue
        age=(when-clock(point['graduated_at'])).total_seconds()/60
        if age<spec.minimum_age_minutes:
            excluded['age']+=1;continue
        if not all((p:=row['_points'].get(mint)) is not None and p['selected'] and reference(row,p,spec.signal_currency) is not None for row in window):
            excluded['incomplete_continuous_history']+=1;continue
        price=reference(current,point,spec.signal_currency);old=reference(previous,previous['_points'].get(mint),spec.signal_currency)
        depth=float(point['quote_reserve'])/1e9*(float(current['marks']['sol_usdc']) if spec.signal_currency=='USDC' else 1)
        if price is None or old is None or depth<=0 or not math.isfinite(depth):
            excluded['invalid_price_or_depth']+=1;continue
        cohort.append({'mint':mint,'pool':point['pool'],'log_momentum':math.log(price/old),
            'age_minutes':age,'physical_depth_account':depth,'controls_reviewed':point['controls_reviewed']})
        if spec.feature=='steady_return_fraction':
            # Complete minute history and availability were checked above. Count
            # flat minutes too: a single jump is not fifteen steady increases.
            prices=[reference(row,row['_points'][mint],spec.signal_currency) for row in window
                if previous['_due']<=row['_due']<=current['_due']]
            if len(prices)<2:raise ValueError('Reviewed path primitive needs a complete lookback')
            cohort[-1]['steady_return_fraction']=sum((b>a)-(b<a) for a,b in zip(prices,prices[1:]))/(len(prices)-1)
    result['excluded']=dict(excluded);result['capture_candidates']=current['candidate_count']
    if len(cohort)<spec.minimum_names:
        return result|{'reason':'insufficient_cross_section','eligible_names':len(cohort)}
    if spec.feature=='residual_momentum':scores=residuals(cohort)
    elif spec.feature=='momentum':scores=[row['log_momentum'] for row in cohort]
    elif spec.feature=='price_reversal':scores=[-row['log_momentum'] for row in cohort]
    elif spec.feature=='steady_return_fraction':scores=[row['steady_return_fraction'] for row in cohort]
    else:raise ValueError('Unreviewed signal primitive')
    if scores is None:return result|{'reason':'rank_deficient_controls','eligible_names':len(cohort)}
    for row,score in zip(cohort,scores,strict=True):
        row['score']=float(score)
        if not math.isfinite(row['score']):raise ValueError('Non-finite factor score')
    count=min(spec.top_n,len(cohort))
    selected={row['mint'] for row in sorted(cohort,key=lambda row:(-row['score'],row['mint']))[:count]}
    simple={row['mint'] for row in sorted(cohort,key=lambda row:(-row['log_momentum'],row['mint']))[:count]}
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
        decision['selected_gross_reference_mean']=sum(selected)/len(selected)
        decision['benchmark_gross_reference_mean']=sum(row['gross_reference_return'] for row in cohort)/len(cohort)
        decision['simple_momentum_gross_reference_mean']=sum(simple)/len(simple)
        decision['selection_excess']=decision['selected_gross_reference_mean']-decision['benchmark_gross_reference_mean']
    mature=all(row['label_status']!='right_censored' for row in cohort)
    selected=[row for row in cohort if row['selected']]
    decision['selected_zero_recovery_scenario_mean']=(sum(row['gross_reference_return'] if row['label_status']=='observed' else -1 for row in selected)/len(selected)) if mature and selected else None
    decision['status']='complete' if complete else ('right_censored' if not mature else 'incomplete_outcomes')
    return decision


def evaluate(rounds,spec,emit):
    from peritus.research.calendar import round_window,entry_cutoff
    history=deque();pending=[];counts=Counter();outcomes=Counter();stats=[];next_decision=None;last_time=None;segment=None
    retain=timedelta(minutes=max(spec.warmup_minutes,spec.lookback_minutes)+5)
    def publish(decision):
        counts[decision['status']]+=1
        if decision.get('reason'):counts['reason_'+decision['reason']]+=1
        if decision['cohort']:
            outcomes.update(decision['outcome_counts'])
            if decision['complete_outcomes']:
                stats.append({k:decision[k] for k in ('rank_ic','selected_gross_reference_mean','benchmark_gross_reference_mean',
                    'simple_momentum_gross_reference_mean','selection_excess')})
        emit(decision)
    for raw in rounds:
        row=index_round(raw);now=row['_time']
        if last_time is not None and now<=last_time:raise ValueError('Research input is not chronological')
        current=round_window(raw)
        if last_time is not None and current!=segment:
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
            if decision['status']=='formed':pending.append(decision)
            else:publish(decision)
            next_decision+=timedelta(minutes=spec.decision_minutes)
        keep=[]
        for decision in pending:
            if 'entry_at' not in decision:
                target=clock(decision['entry_target_at'])
                if now<target:keep.append(decision);continue
                if (now-target).total_seconds()>spec.endpoint_tolerance_seconds:
                    for point in decision['cohort']:point['label_status']='entry_timeout'
                    publish(finish_decision(decision));continue
                decision['entry_at']=row['available_at']
                decision['exit_target_at']=(now+timedelta(minutes=spec.horizon_minutes)).isoformat()
                for point in decision['cohort']:
                    price=reference(row,row['_points'].get(point['mint']),spec.signal_currency)
                    point['entry_reference_account']=price
                    if price is None:point['label_status']='entry_unavailable'
                keep.append(decision);continue
            target=clock(decision['exit_target_at'])
            if now<target:keep.append(decision);continue
            decision['exit_at']=row['available_at']
            late=(now-target).total_seconds()>spec.endpoint_tolerance_seconds
            for point in decision['cohort']:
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
        publish(finish_decision(decision))
    summary={'account_currency':spec.signal_currency,'decision_counts':dict(counts),'outcome_counts':dict(outcomes),'complete_decisions':len(stats),
             'missing_matured_outcomes':sum(n for name,n in outcomes.items() if name not in ('observed','right_censored'))}
    for key in ('rank_ic','selected_gross_reference_mean','benchmark_gross_reference_mean','simple_momentum_gross_reference_mean','selection_excess'):
        values=[row[key] for row in stats if row[key] is not None]
        # Missing losers cannot disappear into a profitable complete-case mean.
        summary['descriptive_mean_'+key]=sum(values)/len(values) if values and summary['missing_matured_outcomes']==0 else None
    return summary


def run(input_dir,output_dir):
    input_dir=Path(input_dir);output_dir=Path(output_dir)
    spec=ScreenSpec.model_validate_json((input_dir/'spec.json').read_text())
    manifest=json.loads((input_dir/'manifest.json').read_text())
    if checksum(input_dir/'rounds.jsonl.gz')!=manifest['rounds_sha256']:raise ValueError('Frozen input checksum mismatch')
    if hashlib.sha256(canonical({k:v for k,v in manifest.items() if k!='dataset_hash'})).hexdigest()!=manifest['dataset_hash']:
        raise ValueError('Dataset manifest identity mismatch')
    if manifest.get('scope')=='supplied_exposed_development':
        from peritus.research.files import development_scope
        if not development_scope(manifest):raise ValueError('Supplied screen needs original unqualified development provenance')
    with gzip.open(input_dir/'rounds.jsonl.gz','rt') as source, (output_dir/'decisions.jsonl.gz').open('xb') as target:
        with gzip.GzipFile(filename='',fileobj=target,mode='wb',mtime=0) as result:
            summary=evaluate((json.loads(line) for line in source if line.strip()),spec,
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
    write_json(output_dir/'acceptance.json',manifest['acceptance'])
    write_json(output_dir/'report.json',report)
    return report


if __name__=='__main__':
    try:run(Path(sys.argv[1]),Path(sys.argv[2]))
    except Exception as exc:
        print(json.dumps({'state':'technical_failure','error_type':type(exc).__name__}),file=sys.stderr)
        raise SystemExit(1) from None
