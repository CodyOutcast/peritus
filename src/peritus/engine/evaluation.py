"""Stream a frozen chronological period through the shared serial books.

The worker has no database, keys or network. Its caller must separately enforce
prospective commitment, assigned data access, pinned source and once-only release.
Simulated evidence never certifies observed fills or authorizes trading.
"""
from collections import Counter,deque
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import gzip
import hashlib
import json
import math
from pathlib import Path
import sys

from peritus.engine.analytics import study_analysis,validate_attribution
from peritus.engine.replay import account_conversion
from peritus.engine.money import accounting, money, scale, units, currency
from peritus.engine.amm import QuoteError
from peritus.engine.screen import index_round,form_decision
from peritus.engine.study import CaseBook,CASE_NAMES,digest,difference,execution_plan,exercised,replay_spec
from peritus.research.evaluation_spec import EvaluationSpec
from peritus.research.files import canonical,checksum,write_json

SCOPE='chronological_simulated_execution'


def protocol(spec):
    eligible=spec.version=='chronological_execution_v4' and spec.stage=='validation'
    return {**({'evidence_windows':spec.model_dump(mode='json')['validation_windows'],
            'gap_rule':'Excluded dates are absent. Restart feature warmup inside each selected interval; no positions or pending entries may cross an excluded interval.'} if eligible else {}),
        'version':spec.version,'stage':spec.stage,'begins_at':spec.begins_at.isoformat(),
        'ends_at':spec.ends_at.isoformat(),'warmup_start':spec.warmup_start.isoformat(),
        'entry_cutoff':spec.entry_cutoff.isoformat(),'candidate_role':spec.candidate_role,
        'research_policy_hash':spec.policy.digest,
        'bindings':{role:{'config_hash':s.digest,'lookback_minutes':s.lookback_minutes}
            for role,s in spec.bindings().items()},**execution_plan(spec.source_spec),
        'boundary_rule':'Warmup supplies causal features only; start with independent cash at period start. Stop new decisions before the common buffered cutoff, observe only assigned pre-end evidence and retain unresolved units/rent. Never invent a boundary sale or carry another period book into this one.',
        'buffer_rule':'Holding horizon + maximum baseline/30s entry delay + complete entry timeout + maximum baseline/30s exit delay + twice endpoint tolerance.'}


def evidence_reasons(result,spec):
    reasons=[];coverage=result['coverage'];cases=result['cases']
    if not coverage['complete']:reasons.append('incomplete_period_or_warmup')
    baseline=cases['baseline']['books']['candidate']['summary']
    if baseline is None:
        reasons.append('no_period_observations')
        return reasons
    trades,mints,_=spec.policy.stage_minimums(spec.stage) if spec.policy.version=='sol-sqn-v2' else (max(spec.policy.minimum_round_trips,spec.source_spec.minimum_round_trips),spec.policy.minimum_mints,None)
    if baseline['counts'].get('round_trips',0)<trades:reasons.append('candidate_round_trips')
    if baseline['distinct_closed_mints']<mints:reasons.append('candidate_mint_diversity')
    if baseline['positions']:reasons.append('baseline_unresolved_inventory')
    if baseline['counts'].get('unresolved_evidence_boundary',0):reasons.append('unresolved_evidence_boundary')
    if len(spec.bindings())<3:reasons.append('missing_counted_reference_study')
    if any(not comparison['formation_cohorts_equal'] for case in cases.values()
           for comparison in case['comparisons'].values()):reasons.append('reference_cohort_mismatch')
    reasons.extend('unexercised_'+name for name in CASE_NAMES[1:]
        if not cases[name]['books']['candidate']['treatment_exercised'])
    return reasons


def native_evidence_reasons(manifest,account_currency="USDC"):
    from peritus.research.historical_quality import validate
    validate(manifest)
    acceptance=manifest['acceptance'];reasons=[]
    if acceptance.get('unverified_remote_artifacts')!=0:reasons.append('native_archive_verification')
    if len(manifest.get('admission_policies',[]))!=1:reasons.append('native_capture_policy')
    quality=acceptance.get('quality_counts')
    if quality is None or any(quality.get(name,0)>0 for name in
        (('unobserved_selected_states','unusable_selected_states','missing_quote_mark_rounds') if account_currency=='USDC' else ('unobserved_selected_states','unusable_selected_states'))):
        reasons.append('native_capture_quality')
    historical=acceptance.get('historical_quality')
    if account_currency=='SOL' and historical is not None:
        if historical['stage']!='validation':raise ValueError('Historical evaluation quality stage rejected')
        reasons.extend(historical['reasons'])
    elif manifest.get('coverage_gaps'):reasons.append('native_coverage_gaps')
    return reasons


@accounting
def evaluate(rounds,spec,emit):
    policy=protocol(spec);bindings=spec.bindings()
    signals={s.lookback_minutes:s for s in bindings.values()}
    histories={name:deque() for name in ('normal','stale_feed')}
    formations={(stream,lookback):hashlib.sha256() for stream in histories for lookback in signals}
    groups={};case_groups={};counts=Counter();warmup=period=0;first_due=last_due=last_available=None
    stage_first=stage_last=None;last_rows={};withheld=0
    begin,end,cutoff,warm_start=spec.begins_at,spec.ends_at,spec.entry_cutoff,spec.warmup_start
    eligible=spec.version=='chronological_execution_v4' and spec.stage=='validation'
    from peritus.research.calendar import windows,entry_cutoff
    selected=windows(spec.validation_windows,168) if eligible else None
    segment=None;decision_begin=begin;boundary_blocked=False
    for name,case in policy['cases'].items():
        case_groups[name]={}
        for role,binding in bindings.items():
            effective=replay_spec(binding,case['execution_overrides'])
            key=(effective.digest,case['fault'],role)
            if key not in groups:
                group={'names':[],'role':role,'stream':'stale_feed' if case['fault']=='stale_feed' else 'normal',
                    'lookback':binding.lookback_minutes,'effective_hash':effective.digest,
                    'exposure':hashlib.sha256(),'fills':hashlib.sha256()}
                def publish(event,group=group):
                    if event['type']=='journal' and event['reason'] in ('simulated_buy','simulated_sell'):
                        group['fills'].update(canonical([event['at'],event['reason'],event['mint']])+b'\n')
                    emit(event|{'scenario_ids':group['names'],'selection_role':group['role']})
                group['book']=CaseBook(effective,publish,case,policy,role,begin)
                groups[key]=group
            group=groups[key];group['names'].append(name);case_groups[name][role]=group
    # This is an initial deposit at the period boundary, never at the first
    # warmup observation or the first eventual profitable/usable observation.
    for group in groups.values():group['book'].start(begin)
    cadence=spec.source_spec.decision_minutes*60
    next_decision=datetime.fromtimestamp(math.ceil(begin.timestamp()/cadence)*cadence,timezone.utc)
    retain=timedelta(minutes=max(max(s.lookback_minutes,s.warmup_minutes) for s in bindings.values())+5)
    shock=begin+timedelta(minutes=policy['fault_after_minutes'])
    for raw in rounds:
        row=index_round(raw);now,due=row['_time'],row['_due']
        if eligible:
            current=next((w for w in selected if w['begins_at']<=due<w['ends_at']),None)
            if current is None or now>=current['ends_at']:raise ValueError('Evaluation includes excluded dates')
            if current!=segment:
                if segment is not None and any(g['book'].positions or g['book'].entries for g in groups.values()):
                    boundary_blocked=True
                    for g in groups.values():g['book'].counts['unresolved_evidence_boundary']+=1
                    emit({'type':'evidence_boundary_blocked','at':stage_last.isoformat(),'reason':'unresolved_inventory_before_excluded_dates'})
                if not boundary_blocked:
                    for history in histories.values():history.clear()
                segment=current
                decision_begin=current['begins_at']+timedelta(minutes=max(max(s.warmup_minutes,s.lookback_minutes) for s in bindings.values())+5)
                cutoff=entry_cutoff(current['ends_at'],spec.source_spec)
                next_decision=datetime.fromtimestamp(math.ceil(current['begins_at'].timestamp()/cadence)*cadence,timezone.utc)
        if (not warm_start<=due<end or not warm_start<=now<end or due>now
            or due.second or due.microsecond):raise ValueError('Evidence escapes the assigned minute window')
        if (last_due is not None and due<=last_due) or (last_available is not None and now<=last_available):
            raise ValueError('Evaluation input is not chronological')
        first_due=first_due or due;last_due=due;last_available=now
        if due<begin:warmup+=1
        else:period+=1
        if (now-due).total_seconds()>spec.source_spec.observation_max_age_seconds:counts['late_rounds']+=1
        try:account_conversion(row,spec.source_spec)
        except QuoteError:counts['invalid_currency_rounds']+=1
        if boundary_blocked:continue
        masked=shock<=now<shock+timedelta(minutes=policy['stale_duration_minutes'])
        stale=index_round(raw|{'observations':[],'marks':{'state':'scenario_feed_withheld'},'selected_pools':[]}) if masked else row
        streams={'normal':row,'stale_feed':stale}
        for name,current in streams.items():histories[name].append(current)
        if now>=begin:
            stage_first=stage_first or now;stage_last=now;last_rows=streams;withheld+=int(masked)
            while next_decision<=now:
                if next_decision<decision_begin:
                    next_decision+=timedelta(seconds=cadence);continue
                if next_decision<cutoff:
                    decisions={(stream,lookback):form_decision(history,next_decision,signal)
                        for stream,history in histories.items() for lookback,signal in signals.items()}
                    for key,decision in decisions.items():
                        record={'decision_at':decision['decision_at'],'status':decision['status'],
                            'eligible_mints':sorted(p['mint'] for p in decision['cohort'])}
                        formations[key].update(canonical(record)+b'\n')
                        emit({'type':'formation','stream':key[0],'lookback_minutes':key[1],
                            'reason':decision['reason'],**record})
                    for group in groups.values():
                        lookback=group['lookback'];book=group['book']
                        if group['stream']=='stale_feed' and decisions[('normal',lookback)]['status']=='formed' and decisions[('stale_feed',lookback)]['status']!='formed':
                            book.exercise['withheld_formation_opportunities']+=1
                        book.decide(decisions[(group['stream'],lookback)])
                else:
                    counts['buffered_decisions']+=1
                    emit({'type':'entry_window_closed','at':next_decision.isoformat()})
                next_decision+=timedelta(seconds=cadence)
            for group in groups.values():
                book=group['book']
                if group['stream']=='stale_feed' and masked:
                    book.exercise['held_feed_outage_rounds']+=int(bool(book.positions))
                    book.exercise['pending_feed_outage_rounds']+=int(bool(book.entries))
                book.observe(streams[group['stream']])
                group['exposure'].update(canonical([row['available_at'],len(book.positions),book.prior_notional])+b'\n')
        for history in histories.values():
            while len(history)>1 and history[1]['_time']<now-retain:history.popleft()
    for group in groups.values():
        group['summary']=group['book'].finish(last_rows[group['stream']]) if stage_last else None
    cases={}
    for name,roles in case_groups.items():
        books={}
        for role,group in roles.items():
            book=group['book'];exercise=dict(book.exercise)
            if group['stream']=='stale_feed':exercise['withheld_rounds']=withheld
            books[role]={'config_hash':bindings[role].digest,'effective_replay_hash':group['effective_hash'],
                'formation_hash':formations[(group['stream'],group['lookback'])].hexdigest(),
                'exposure_path_hash':group['exposure'].hexdigest(),'fill_timing_hash':group['fills'].hexdigest(),
                'summary':group['summary'],'exercise':exercise,'affected_mints':sorted(book.affected_mints),
                'treatment_exercised':bool(stage_last and exercised(name,group['summary'],exercise)),
                'identity_hash':digest([spec.digest,name,role,bindings[role].digest,group['effective_hash']])}
        cases[name]={'definition':policy['cases'][name],'books':books,
            'comparisons':{role:difference(books['candidate'],books[role]) for role in bindings
                if role!='candidate'} if stage_last else {}}
    expected_warmup=int((begin-warm_start).total_seconds()/60)
    expected_period=(sum(int((w['ends_at']-w['begins_at']).total_seconds()/60) for w in selected) if eligible else int((end-begin).total_seconds()/60))
    coverage={'expected_warmup_rounds':expected_warmup,'warmup_rounds':warmup,
        'expected_period_rounds':expected_period,'period_rounds':period,
        'missing_rounds':expected_warmup+expected_period-warmup-period,
        'first_due_at':first_due.isoformat() if first_due else None,
        'last_due_at':last_due.isoformat() if last_due else None,
        'first_book_observation_at':stage_first.isoformat() if stage_first else None,
        'last_book_observation_at':stage_last.isoformat() if stage_last else None,
        'late_rounds':counts['late_rounds'],'invalid_currency_rounds':counts['invalid_currency_rounds'],
        'complete':warmup==expected_warmup and period==expected_period and not counts['late_rounds'] and not counts['invalid_currency_rounds']}
    result={'protocol':policy,'coverage':coverage,'logical_books':len(CASE_NAMES)*len(bindings),
        'physical_books':len(groups),'account_currency':currency(),'cases':cases,'buffered_decisions':counts['buffered_decisions'],
        'cash_reference':{'initial_cash_account':money(spec.source_spec.initial_cash_units),
            'ending_cash_account':money(spec.source_spec.initial_cash_units),'modeled_net_pnl_account':money(0)},
        'analysis':study_analysis(cases) if stage_last else None}
    baseline=result['cases']['baseline']['books']['candidate']['summary']
    if baseline is not None:
        from peritus.research.gates import assess
        result['numeric_gate']=assess(baseline,spec.stage,spec.policy,coverage_complete=result['coverage']['complete'] and not baseline['counts'].get('unresolved_evidence_boundary',0),
            evidence_begins_at=spec.begins_at.isoformat(),evidence_ends_at=spec.ends_at.isoformat(),config_hash=spec.bindings()['candidate'].digest)
    result['insufficient_reasons']=evidence_reasons(result,spec)
    return result


@accounting
def validate_report(report,spec,manifest):
    historical=manifest['acceptance'].get('historical_quality')
    eligible=spec.version=='chronological_execution_v4' and spec.stage=='validation'
    expected_windows=(spec.model_dump(mode='json')['validation_windows'] if eligible else
        [{'begins_at':spec.begins_at.isoformat(),'ends_at':spec.ends_at.isoformat()}])
    if historical is not None and (spec.version not in ('chronological_execution_v3','chronological_execution_v4') or spec.stage!='validation'
        or historical['evidence_windows']!=expected_windows):
        raise ValueError('Historical quality escapes sealed OOS assignment')
    if eligible:
        from peritus.research.historical_quality import ELIGIBLE_VERSION
        if historical is None or historical['version']!=ELIGIBLE_VERSION:raise ValueError('Eligible OOS needs its exact quality receipt')
    summary=report['summary'];bindings=spec.bindings();expected=protocol(spec)
    rolling=spec.version=='fixed_library_revalidation_v1'
    if (report.get('scope')!=SCOPE or report.get('kind')!=('fixed_revalidation' if rolling else 'chronological_evaluation')
        or report.get('spec')!=spec.model_dump(mode='json')
        or report.get('config_hash')!=(spec.strategy_config_hash if rolling else spec.digest)
        or report.get('source_hash')!=spec.source_hash or report.get('dataset_hash')!=manifest['dataset_hash']
        or report.get('qualification_eligible') is not False or report.get('trading_authorized') is not False
        or report.get('execution_pnl') is not None or summary['protocol']!=expected
        or set(summary['cases'])!=set(CASE_NAMES) or summary['logical_books']!=len(CASE_NAMES)*len(bindings)
        or summary['physical_books']!=len({(replay_spec(b,c['execution_overrides']).digest,c['fault'],r)
            for c in expected['cases'].values() for r,b in bindings.items()})):
        raise ValueError('Frozen evaluation identity or protocol rejected')
    if rolling:
        common={k:v for k,v in manifest.items() if k not in ('dataset_hash','evaluation_hash','comparison_dataset_hash')}
        common.update(schema_version=2,scope='development_observed_cohort')
        if (report.get('comparison_dataset_hash')!=manifest.get('comparison_dataset_hash')
            or digest(common)!=report.get('comparison_dataset_hash')):
            raise ValueError('Fixed-rule shared input identity rejected')
    coverage=summary['coverage']
    acceptance=manifest['acceptance']
    expected_warmup=int((spec.begins_at-spec.warmup_start).total_seconds()/60)
    expected_period=10080 if eligible else int((spec.ends_at-spec.begins_at).total_seconds()/60)
    if (coverage['expected_warmup_rounds']!=expected_warmup or coverage['expected_period_rounds']!=expected_period
        or any(type(coverage[k]) is not int or coverage[k]<0 for k in (
            'warmup_rounds','period_rounds','missing_rounds','late_rounds','invalid_currency_rounds'))
        or coverage['warmup_rounds']>expected_warmup or coverage['period_rounds']>expected_period
        or coverage['missing_rounds']!=expected_warmup+expected_period-coverage['warmup_rounds']-coverage['period_rounds']
        or acceptance.get('integrity')!='passed'
        or coverage['warmup_rounds']+coverage['period_rounds']!=acceptance['rounds']
        or coverage['first_due_at']!=acceptance['period_start'] or coverage['last_due_at']!=acceptance['period_end']
        or type(coverage['complete']) is not bool or coverage['complete']!=(coverage['missing_rounds']==0
            and not coverage['late_rounds'] and not coverage['invalid_currency_rounds'])):
        raise ValueError('Evaluation capture arithmetic rejected')
    observed=summary['coverage']['first_book_observation_at'] is not None
    if observed:
        first=datetime.fromisoformat(coverage['first_book_observation_at'])
        last=datetime.fromisoformat(coverage['last_book_observation_at'])
        if not spec.begins_at<=first<=last<spec.ends_at:raise ValueError('Evaluation observation clocks rejected')
    for name,case in summary['cases'].items():
        if case['definition']!=expected['cases'][name] or set(case['books'])!=set(bindings):
            raise ValueError('Incomplete evaluation cases or bindings')
        for role,book in case['books'].items():
            effective=replay_spec(bindings[role],case['definition']['execution_overrides'])
            if (book['config_hash']!=bindings[role].digest or book['effective_replay_hash']!=effective.digest
                or book['identity_hash']!=digest([spec.digest,name,role,bindings[role].digest,effective.digest])
                or (book['summary'] is not None)!=observed):raise ValueError('Evaluation book identity rejected')
            if not observed:continue
            metrics=book['summary'];validate_attribution(metrics,effective.observation_max_age_seconds)
            if (metrics['initial_cash_account']!=money(effective.initial_cash_units)
                or Decimal(metrics['ending_liquidation_nav_account'])-Decimal(metrics['initial_cash_account'])!=Decimal(metrics['modeled_net_pnl_account'])
                or not 0<=metrics['maximum_held_and_reserved_slots']<=effective.top_n
                or Decimal(metrics['ending_cash_account'])<0
                or type(book['treatment_exercised']) is not bool
                or book['treatment_exercised']!=exercised(name,metrics,book['exercise'])):
                raise ValueError('Evaluation book accounting rejected')
            for position in metrics['positions']:
                opened=datetime.fromisoformat(position['opened_at']);target=datetime.fromisoformat(position['exit_target_at'])
                if (not spec.begins_at<=opened<spec.ends_at or target>=spec.ends_at
                    or int(position['base_units'])<=0):raise ValueError('Evaluation inventory boundary rejected')
        comparisons={r:difference(case['books']['candidate'],case['books'][r]) for r in bindings if r!='candidate'} if observed else {}
        if case['comparisons']!=comparisons:raise ValueError('Evaluation comparison arithmetic rejected')
    if summary['analysis']!=(study_analysis(summary['cases']) if observed else None):
        raise ValueError('Evaluation uncertainty rejected')
    candidate=summary['cases']['baseline']['books']['candidate']['summary']
    if candidate is not None:
        from peritus.research.gates import assess
        expected_gate=assess(candidate,spec.stage,spec.policy,coverage_complete=coverage['complete'] and not candidate['counts'].get('unresolved_evidence_boundary',0),
            evidence_begins_at=spec.begins_at.isoformat(),evidence_ends_at=spec.ends_at.isoformat(),config_hash=spec.bindings()['candidate'].digest)
        if summary.get('numeric_gate')!=expected_gate:raise ValueError('Numerical period gate rejected')
    reasons=evidence_reasons(summary,spec)+native_evidence_reasons(manifest,spec.source_spec.account_currency)
    if summary['insufficient_reasons']!=reasons or report.get('outcome')!=('insufficient_evidence' if reasons else 'exploratory_only'):
        raise ValueError('Evaluation evidence outcome rejected')
    if summary['cash_reference']!={'initial_cash_account':money(spec.source_spec.initial_cash_units),
        'ending_cash_account':money(spec.source_spec.initial_cash_units),'modeled_net_pnl_account':money(0)}:
        raise ValueError('Evaluation cash reference rejected')


def run(input_dir,output_dir):
    source,target=Path(input_dir),Path(output_dir)
    raw=json.loads((source/'spec.json').read_text())
    rolling=raw.get('version')=='fixed_library_revalidation_v1'
    if rolling:
        from peritus.research.revalidation_spec import RevalidationSpec
        spec=RevalidationSpec.model_validate(raw)
    else:spec=EvaluationSpec.model_validate(raw)
    manifest=json.loads((source/'manifest.json').read_text())
    if checksum(source/'rounds.jsonl.gz')!=manifest['rounds_sha256']:raise ValueError('Frozen input checksum mismatch')
    if digest({k:v for k,v in manifest.items() if k!='dataset_hash'})!=manifest['dataset_hash']:
        raise ValueError('Frozen dataset identity mismatch')
    if (manifest.get('scope')!=('assigned_fixed_revalidation' if rolling else 'assigned_chronological_period') or manifest.get('schema_version')!=3
        or manifest.get('evaluation_hash')!=spec.digest or manifest.get('source_hash')!=spec.source_hash):
        raise ValueError('Unassigned evaluation input')
    with gzip.open(source/'rounds.jsonl.gz','rt') as records,(target/'decisions.jsonl.gz').open('xb') as result:
        with gzip.GzipFile(filename='',fileobj=result,mode='wb',mtime=0) as stream:
            summary=evaluate((json.loads(line) for line in records if line.strip()),spec,
                lambda row:stream.write(canonical(row)+b'\n'))
    summary['insufficient_reasons']+=native_evidence_reasons(manifest,spec.source_spec.account_currency)
    report={'schema_version':1,'kind':'fixed_revalidation' if rolling else 'chronological_evaluation','scope':SCOPE,
        'outcome':'insufficient_evidence' if summary['insufficient_reasons'] else 'exploratory_only',
        'source_hash':spec.source_hash,'config_hash':spec.strategy_config_hash if rolling else spec.digest,'dataset_hash':manifest['dataset_hash'],
        'spec':spec.model_dump(mode='json'),'summary':summary,'qualification_eligible':False,
        'trading_authorized':False,'execution_pnl':None,
        'limitations':['Frozen-period simulation, not observed executable fills or a qualification verdict.',
            'Reference conversion, network fees and rent remain model assumptions requiring quote-backed calibration.',
            'Budget-matched references do not establish exact matched-gross-exposure full-cohort net selection excess.',
            'A short period cannot establish durable alpha; uncertainty policy is unchanged.',
            ('Fixed released rules on already-observed recent data; not a new untouched validation or shadow period.' if rolling else
             'Caller must prove prospective commitment, source/dependency identity, accepted history, data isolation and once-only release.')]}
    if rolling:report['comparison_dataset_hash']=manifest['comparison_dataset_hash']
    validate_report(report,spec,manifest)
    write_json(target/'report.json',report)
    write_json(target/'acceptance.json',{'coverage':summary['coverage'],'source_integrity':manifest.get('acceptance'),
        'qualification_eligible':False,'execution_ready':False})
    return report


if __name__=='__main__':run(sys.argv[1],sys.argv[2])
