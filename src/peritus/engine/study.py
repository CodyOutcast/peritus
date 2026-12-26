"""A fixed development comparison/stress protocol around the shared book.

Every treatment and reference must run. These mutually exclusive simulated
books are never summed into one portfolio or presented as qualified evidence.
"""
from collections import Counter, deque
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import gzip
import hashlib
import json
import math
from pathlib import Path
import sys

from peritus.engine.money import accounting, money, scale, units, currency
from peritus.engine.amm import QuoteError
from peritus.engine.replay import Book
from peritus.engine.analytics import paired_daily, study_analysis, validate_attribution
from peritus.engine.screen import index_round, form_decision, evaluate as factor_evaluate
from peritus.research.files import canonical, write_json
from peritus.research.spec import ReplaySpec, ScreenSpec, StudySpec

ROLES=('candidate','simple_momentum','uniform_top_n')
NEIGHBORS=('shorter_lookback','longer_lookback')


def comparison_roles(spec):
    return ROLES[1:]+(('matched_depth_deficit',) if spec.study_version=='matched_depth_replay_v1' else ())
CASE_NAMES=('baseline','double_friction','delay_5s','delay_15s','delay_30s',
            'reject_20pct','half_depth','liquidity_loss','stale_feed','unsellable_inventory')
UNIFORM_SEED='peritus-uniform-reference-v1'
FREEZE_SEED='peritus-unsellable-v1'


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def reference_specs(spec):
    values={role:StudySpec.model_validate(spec.model_dump()|{'selection_role':role}) for role in ('candidate',*comparison_roles(spec))}
    if spec.study_version=='matched_replay_stability_v2':
        for role,delta in zip(NEIGHBORS,(-5,5),strict=True):
            values[role]=StudySpec.model_validate(spec.model_dump()|{
                'selection_role':role,'lookback_minutes':spec.lookback_minutes+delta})
    return values


def replay_spec(spec, overrides=None):
    values=spec.model_dump(exclude={'study_version','selection_role'})|{'kind':'portfolio_replay'}
    return ReplaySpec.model_validate(values|(overrides or {}))


def execution_plan(spec):
    """Shared fixed execution treatments for development and frozen periods."""
    overrides={
        'baseline':{},
        'double_friction':{'uncertain_friction_bps':2*spec.uncertain_friction_bps,
            'conversion_spread_bps':2*spec.conversion_spread_bps,'network_fee_lamports':2*spec.network_fee_lamports},
        **{f'delay_{seconds}s':{'entry_delay_seconds':seconds,'exit_delay_seconds':seconds} for seconds in (5,15,30)},
        'reject_20pct':{'rejection_bps':2000},'half_depth':{'depth_bps':5000},
        'liquidity_loss':{},'stale_feed':{},'unsellable_inventory':{}}
    cases={name:{'execution_overrides':overrides[name],
        'fault':name if name in ('liquidity_loss','stale_feed','unsellable_inventory') else None,
        'effective_replay_hash':replay_spec(spec,overrides[name]).digest} for name in CASE_NAMES}
    return {'uniform_seed':UNIFORM_SEED,
        'freeze_seed':FREEZE_SEED,'unsellable_share_bps':2000,'fault_after_minutes':60,
        'stale_duration_minutes':10,'account_currency':currency(),'cases':cases,
        'fee_rule':'Double uncertain friction, conversion spread and assumed network cost only; protocol fees and refundable rent stay unchanged.'}


def plan(spec):
    """Reviewed, mandatory treatments. Changes require a new protocol version."""
    if spec.selection_role!='candidate':
        raise ValueError('A study must be submitted through its candidate configuration')
    references=reference_specs(spec)
    result={'version':spec.study_version,'roles':list(references),**execution_plan(spec),
        'comparison_rule':'Same eligible formation cohorts, cash/risk budgets and execution policy per case. Realized exposure is measured, never forced with future information.'}
    if spec.study_version=='matched_replay_stability_v2':
        result['comparison_rule']='Central candidate/references share formation cohorts; neighbor eligibility is audited separately and mismatches remain insufficient. Cash/risk/execution assumptions are fixed; realized exposure is measured.'
        result['parameter_stability']={'version':'fixed_lookback_neighbors_v1',
            'parameter':'lookback_minutes','delta_minutes':5,
            'configurations':{role:{'config_hash':s.digest,'lookback_minutes':s.lookback_minutes}
                for role,s in references.items()},
            'reference_rule':'Simple momentum and uniform references keep the central lookback. All three candidate lookbacks run every case.',
            'scope':'Development stability diagnostics only; no automatic winning configuration, horizon change or promotion.'}
    if spec.study_version=='matched_depth_replay_v1':
        result['depth_matching']={'protocol':spec.depth_protocol.model_dump(),
            'selection':'Stable-depth long-only candidate and its without-replacement deficient mates; identical initial budgets and score priorities, actual fills/exposure may differ.',
            'inference_scope':'Matched contrast is descriptive only, outside the three legacy interval endpoints; no causal identification, p-value, qualification or parameter-stability claim.'}
    result['protocol_hash']=digest(result)
    return result


class CaseBook(Book):
    def __init__(self,spec,emit,case,protocol,role,started_at):
        super().__init__(spec,emit,selection_role='candidate' if role in NEIGHBORS else role,
            selection_seed=protocol['uniform_seed'])
        self.fault=case['fault']
        self.protocol=protocol
        self.shock_at=started_at+timedelta(minutes=protocol['fault_after_minutes'])
        self.exercise=Counter()
        self.affected_mints=set()

    def market(self,row,mint,pool):
        self.exercise['market_queries']+=1
        if self.fault=='liquidity_loss' and row['_time']>=self.shock_at:
            key='held_quotes_affected' if mint in self.positions else 'entry_preflights_affected'
            self.exercise[key]+=1;self.affected_mints.add(mint)
            raise QuoteError('scenario_liquidity_loss')
        return super().market(row,mint,pool)

    def sell_market(self,row,position):
        # Do not leak this future freeze into the immediate pre-entry hurdle.
        # Susceptibility is fixed before seeing returns, not chosen by losses.
        value=int(digest([self.protocol['freeze_seed'],position.mint]),16)%10000
        if (self.fault=='unsellable_inventory' and row['_time']>position.opened and
            value<self.protocol['unsellable_share_bps']):
            self.exercise['held_quotes_affected']+=1;self.affected_mints.add(position.mint)
            raise QuoteError('scenario_unsellable_inventory')
        return super().sell_market(row,position)


@accounting
def difference(candidate,reference):
    left,right=candidate['summary'],reference['summary']
    if left.get('account_currency','USDC')!=right.get('account_currency','USDC'):raise ValueError('Incomparable account currencies')
    amount=Decimal(left['modeled_net_pnl_account'])-Decimal(right['modeled_net_pnl_account'])
    return {'budget_matched_net_excess_account':money(units(amount)),
        'formation_cohorts_equal':candidate['formation_hash']==reference['formation_hash'],
        'equal_recorded_entry_exposure_excess_account':money(units(amount)) if (
            candidate['formation_hash']==reference['formation_hash'] and
            candidate['exposure_path_hash']==reference['exposure_path_hash'] and
            left['deployed_entry_notional_units_microseconds']==right['deployed_entry_notional_units_microseconds']) else None,
        'daily_budget_matched_excess':paired_daily(left,right),
        'exposure_measure':'Held counts and deployed entry notional at observed clocks; not current gross market value or intraminute exposure.',
        'realized_exposure_path_equal':candidate['exposure_path_hash']==reference['exposure_path_hash'],
        'entry_notional_time_equal':left['deployed_entry_notional_units_microseconds']==right['deployed_entry_notional_units_microseconds'],
        'candidate_round_trips':left['counts'].get('round_trips',0),
        'reference_round_trips':right['counts'].get('round_trips',0)}


def exercised(name,summary,exercise):
    if name in ('unsellable_inventory','liquidity_loss'):return exercise.get('held_quotes_affected',0)>0
    if name=='stale_feed':return exercise.get('withheld_rounds',0)>0 and sum(exercise.get(k,0) for k in
        ('held_feed_outage_rounds','pending_feed_outage_rounds','withheld_formation_opportunities'))>0
    if name=='reject_20pct':return sum(summary['counts'].get(k,0) for k in ('landed_buy_rejected','landed_sell_rejected'))>0
    return exercise.get('market_queries',0)>0


def insufficiency(summary,spec):
    baseline=summary['cases']['baseline']['books']['candidate']['summary']
    reasons=[]
    if baseline['counts'].get('round_trips',0)<spec.minimum_round_trips:reasons.append('candidate_round_trips')
    if baseline['distinct_closed_mints']<20:reasons.append('candidate_mint_diversity')
    if any(p['state']=='overdue_inventory' for p in baseline['positions']):reasons.append('baseline_overdue_inventory')
    if baseline['counts'].get('unresolved_evidence_boundary',0):reasons.append('unresolved_evidence_boundary')
    reasons.extend('unexercised_'+name for name in CASE_NAMES[1:]
        if not summary['cases'][name]['books']['candidate']['treatment_exercised'])
    if spec.study_version=='matched_replay_stability_v2':
        for role in NEIGHBORS:
            result=summary['cases']['baseline']['books'][role]['summary']
            if any(case['books'][role]['formation_hash']!=case['books']['candidate']['formation_hash']
                for case in summary['cases'].values()):reasons.append(role+'_formation_cohort_mismatch')
            if result['counts'].get('round_trips',0)<spec.minimum_round_trips:reasons.append(role+'_round_trips')
            if result['distinct_closed_mints']<20:reasons.append(role+'_mint_diversity')
            if any(p['state']=='overdue_inventory' for p in result['positions']):reasons.append(role+'_overdue_inventory')
            reasons.extend('unexercised_'+name+'_'+role for name in CASE_NAMES[1:]
                if not summary['cases'][name]['books'][role]['treatment_exercised'])
    if spec.study_version=='matched_depth_replay_v1':
        reference=summary['cases']['baseline']['books']['matched_depth_deficit']['summary']
        if reference['counts'].get('round_trips',0)<spec.minimum_round_trips:reasons.append('matched_depth_deficit_round_trips')
        if reference['distinct_closed_mints']<20:reasons.append('matched_depth_deficit_mint_diversity')
        if reference['positions']:reasons.append('matched_depth_deficit_retained_inventory')
        diagnostic=summary['full_cohort_factor_diagnostic']['summary'].get('depth_matching',{})
        if not diagnostic.get('counts',{}).get('complete_decisions',0):reasons.append('complete_depth_pairs_unavailable')
        if summary['full_cohort_factor_diagnostic']['summary']['missing_matured_outcomes']:reasons.append('matched_depth_missing_outcomes')
    return reasons


@accounting
def stability_summary(cases,spec):
    references=reference_specs(spec);result={}
    for name,case in cases.items():
        configurations={}
        for role in ('candidate',*NEIGHBORS):
            book=case['books'][role];metrics=book['summary']
            configurations[role]={'lookback_minutes':references[role].lookback_minutes,
                'config_hash':references[role].digest,'modeled_net_pnl_account':metrics['modeled_net_pnl_account'],
                'round_trips':metrics['counts'].get('round_trips',0),'distinct_closed_mints':metrics['distinct_closed_mints'],
                'retained_positions':len(metrics['positions']),'treatment_exercised':book['treatment_exercised'],
                'formation_matches_central':book['formation_hash']==case['books']['candidate']['formation_hash'],
                'delta_from_central_net_account':money(units(Decimal(metrics['modeled_net_pnl_account'])-
                    Decimal(case['books']['candidate']['summary']['modeled_net_pnl_account']))),
                'fixed_reference_comparisons':{r:difference(book,case['books'][r]) for r in ROLES[1:]}}
        nets=[Decimal(c['modeled_net_pnl_account']) for c in configurations.values()]
        result[name]={'configurations':configurations,'net_pnl_range_account':[money(units(min(nets))),money(units(max(nets)))],
            'formation_cohorts_equal':all(c['formation_matches_central'] for c in configurations.values()),
            'positive_net_configurations':sum(n>0 for n in nets),
            'positive_excess_configurations':{r:sum(Decimal(c['fixed_reference_comparisons'][r]['budget_matched_net_excess_account'])>0
                for c in configurations.values()) for r in ROLES[1:]}}
    return {'version':'fixed_lookback_neighbors_v1','primary_role':'candidate','cases':result,
        'scope':'Fixed development lookback grid, one unchanged holding horizon and fixed central references; no winner selection, statistical pass or qualification.'}


@accounting
def validate_study_report(report,spec,manifest):
    """Coordinator-side rejection of missing cases, altered costs or promotion."""
    expected=plan(spec);summary=report['summary'];cases=summary['cases'];references=reference_specs(spec)
    if (report.get('scope')!='development_comparison_stress' or report.get('qualification_eligible') is not False
        or summary['protocol']!=expected or set(cases)!=set(CASE_NAMES)
        or summary['logical_books']!=len(CASE_NAMES)*len(references)
        or summary['physical_books']!=len({(c['effective_replay_hash'],c['fault']) for c in expected['cases'].values()})*len(references)):
        raise ValueError('Incomplete or altered study protocol')
    initial=Decimal(spec.initial_cash_units)/scale()
    def checked_hash(value):
        return isinstance(value,str) and len(value)==64 and all(c in '0123456789abcdef' for c in value)
    for name,case in cases.items():
        if case['definition']!=expected['cases'][name] or set(case['books'])!=set(references):
            raise ValueError('Study case/reference set rejected')
        if len({case['books'][r]['formation_hash'] for r in ('candidate',*comparison_roles(spec))})!=1:
            raise ValueError('Study references have different formation cohorts')
        for role,book in case['books'].items():
            result=book['summary']
            effective=replay_spec(references[role],case['definition']['execution_overrides']).digest
            validate_attribution(result,spec.observation_max_age_seconds)
            financial={key:Decimal(result[key]) for key in ('initial_cash_account','ending_cash_account',
                'ending_liquidation_nav_account','modeled_net_pnl_account')}
            if (not all(v.is_finite() for v in financial.values()) or financial['initial_cash_account']!=initial
                or financial['ending_cash_account']<0 or financial['ending_liquidation_nav_account']<financial['ending_cash_account']
                or financial['ending_liquidation_nav_account']-initial!=financial['modeled_net_pnl_account']
                or type(result['maximum_held_and_reserved_slots']) is not int
                or not 0<=result['maximum_held_and_reserved_slots']<=spec.top_n or len(result['positions'])>spec.top_n
                or book['config_hash']!=references[role].digest
                or book['effective_replay_hash']!=effective
                or book['identity_hash']!=digest([expected['protocol_hash'],name,references[role].digest,effective])
                or not all(checked_hash(book[k]) for k in ('formation_hash','exposure_path_hash','fill_timing_hash'))
                or not isinstance(result['deployed_entry_notional_units_microseconds'],str)
                or not result['deployed_entry_notional_units_microseconds'].isascii()
                or not result['deployed_entry_notional_units_microseconds'].isdecimal()
                or any(type(n) is not int or n<0 for n in [*result['counts'].values(),*book['exercise'].values()])
                or type(book['treatment_exercised']) is not bool
                or book['treatment_exercised']!=exercised(name,result,book['exercise'])):
                raise ValueError('Study book identity/accounting rejected')
        comparisons={role:difference(case['books']['candidate'],case['books'][role]) for role in comparison_roles(spec)}
        if case['comparisons']!=comparisons:raise ValueError('Study comparison arithmetic rejected')
    if any(cases[name]['books'][role]['formation_hash']!=cases['baseline']['books'][role]['formation_hash']
           for name in CASE_NAMES if name!='stale_feed' for role in references):
        raise ValueError('Execution-only treatments changed formation cohorts')
    if summary['analysis']!=study_analysis(cases):raise ValueError('Study uncertainty policy/results rejected')
    if spec.study_version=='matched_replay_stability_v2':
        if summary.get('parameter_stability')!=stability_summary(cases,spec):raise ValueError('Incomplete or altered stability results')
    elif 'parameter_stability' in summary:raise ValueError('Unregistered stability results')
    from peritus.research.gates import assess,development_coverage
    from peritus.research.policy import load_policy
    expected_gate=assess(cases['baseline']['books']['candidate']['summary'],'development',load_policy(),
        coverage_complete=development_coverage(manifest['acceptance'],load_policy())
            and not cases['baseline']['books']['candidate']['summary']['counts'].get('unresolved_evidence_boundary',0),config_hash=spec.digest)
    if summary.get('numeric_gate')!=expected_gate:raise ValueError('Numerical development gate rejected')
    reasons=insufficiency(summary,spec)
    from peritus.research.historical_quality import capture_gate
    if not capture_gate(manifest,spec.account_currency):reasons.insert(0,'capture_seven_day_gate')
    if (summary['insufficient_reasons']!=reasons or
        report['outcome']!=('insufficient_evidence' if reasons else 'exploratory_only') or
        summary['baseline_comparisons']!=cases['baseline']['comparisons'] or
        summary['cash_reference']!={'initial_cash_account':money(spec.initial_cash_units),
            'ending_cash_account':money(spec.initial_cash_units),'modeled_net_pnl_account':money(0)} or
        summary['full_cohort_factor_diagnostic']['scope']!='gross_sampled_reference_only'):
        raise ValueError('Study evidence scope rejected')


def same_history(first,second):
    # Only the same indexed observations in the same order. Withheld rows
    # prevent reuse until they leave both deques, including across gaps.
    return len(first)==len(second) and all(a is b for a,b in zip(first,second))


@accounting
def evaluate(rounds,spec,emit,*,eligible_days=False):
    protocol=plan(spec)
    references=reference_specs(spec)
    groups={};case_groups={};histories={'normal':deque(),'stale_feed':deque()}
    signals={s.lookback_minutes:replay_spec(s) for s in references.values()}
    formation_hashes={(name,lookback):hashlib.sha256() for name in histories for lookback in signals}
    last=None;first=None;next_decision=None;withheld=0;segment=None
    retain=timedelta(minutes=max(spec.warmup_minutes,spec.lookback_minutes)+5)

    def observed_rows():
        nonlocal last,first,next_decision,withheld,segment
        from peritus.research.calendar import round_window,entry_cutoff
        for raw in rounds:
            row=index_round(raw,signal_currency=spec.signal_currency);now=row['_time']
            if last is not None and now<=last:raise ValueError('Research input is not chronological')
            current=round_window(raw)
            if last is not None and current!=segment:
                if current and segment and current[0]>segment[1] and any(
                    group['book'].positions or group['book'].entries for group in groups.values()):
                    if not eligible_days:raise ValueError('Unresolved inventory cannot cross excluded development dates')
                    for group in groups.values():group['book'].counts['unresolved_evidence_boundary']+=1
                    emit({'type':'evidence_boundary_blocked','at':last.isoformat(),'reason':'unresolved_inventory_before_excluded_dates'})
                    break
                for history in histories.values():history.clear()
                for group in groups.values():
                    book=group['book'];book.counts['unresolved_evidence_boundary']+=int(bool(book.positions or book.entries))
                cadence=spec.decision_minutes*60
                next_decision=datetime.fromtimestamp(math.ceil(now.timestamp()/cadence)*cadence,timezone.utc)
            segment=current
            last=now
            if first is None:
                first=now
                for name,case in protocol['cases'].items():
                    case_groups[name]={}
                    for role,reference in references.items():
                        effective=replay_spec(reference,case['execution_overrides'])
                        key=(effective.digest,case['fault'],role)
                        if key not in groups:
                            group={'names':[],'role':role,'stream':'stale_feed' if case['fault']=='stale_feed' else 'normal',
                                'lookback':reference.lookback_minutes,'effective_hash':effective.digest,
                                'exposure':hashlib.sha256(),'fills':hashlib.sha256()}
                            def publish(event,group=group):
                                if event['type']=='journal' and event['reason'] in ('simulated_buy','simulated_sell'):
                                    group['fills'].update(canonical([event['at'],event['reason'],event['mint']])+b'\n')
                                emit(event|{'scenario_ids':group['names'],'selection_role':group['role']})
                            group['book']=CaseBook(effective,publish,case,protocol,role,now)
                            groups[key]=group
                        group=groups[key];group['names'].append(name);case_groups[name][role]=group
                for group in groups.values():group['book'].start(now)
                cadence=spec.decision_minutes*60
                next_decision=datetime.fromtimestamp(math.ceil(now.timestamp()/cadence)*cadence,timezone.utc)
            start=first+timedelta(minutes=protocol['fault_after_minutes'])
            masked=start<=now<start+timedelta(minutes=protocol['stale_duration_minutes'])
            stale=index_round(raw|{'observations':[],'marks':{'state':'scenario_feed_withheld'},'selected_pools':[]},signal_currency=spec.signal_currency) if masked else row
            withheld+=int(masked)
            streams={'normal':row,'stale_feed':stale}
            for name,current in streams.items():histories[name].append(current)
            while next_decision<=now:
                if segment is not None and next_decision>=entry_cutoff(segment[1],spec):
                    next_decision+=timedelta(minutes=spec.decision_minutes)
                    continue
                normal=histories['normal']
                stale_history=histories['stale_feed']
                decisions={('normal',k):form_decision(normal,next_decision,v) for k,v in signals.items()}
                shared=same_history(normal,stale_history)
                for k,v in signals.items():
                    decisions['stale_feed',k]=(decisions['normal',k] if shared else
                        form_decision(stale_history,next_decision,v))
                for key,decision in decisions.items():
                    record={'decision_at':decision['decision_at'],'status':decision['status'],'reason':decision['reason'],
                        'eligible_mints':sorted(p['mint'] for p in decision['cohort'])}
                    if 'depth_matching' in decision:record['depth_matching']=decision['depth_matching']
                    # Reasons explain feature availability, not cohort identity.
                    # Two skipped decisions can have different diagnostic causes.
                    formation_hashes[key].update(canonical({k:v for k,v in record.items() if k!='reason'})+b'\n')
                    emit({'type':'formation','stream':key[0],'lookback_minutes':key[1],**record,
                        'cohort_signal':{'version':'causal_cohort_signal_v1','scores':[
                            {'mint':point['mint'],'score':point['score']} for point in decision['cohort']]}})
                for group in groups.values():
                    lookback=group['lookback']
                    if group['stream']=='stale_feed' and decisions[('normal',lookback)]['status']=='formed' and decisions[('stale_feed',lookback)]['status']!='formed':
                        group['book'].exercise['withheld_formation_opportunities']+=1
                    group['book'].decide(decisions[(group['stream'],lookback)])
                next_decision+=timedelta(minutes=spec.decision_minutes)
            for group in groups.values():
                book=group['book']
                if group['stream']=='stale_feed' and masked:
                    book.exercise['held_feed_outage_rounds']+=int(bool(book.positions))
                    book.exercise['pending_feed_outage_rounds']+=int(bool(book.entries))
                book.observe(streams[group['stream']])
                group['exposure'].update(canonical([row['available_at'],len(book.positions),book.prior_notional])+b'\n')
            for history in histories.values():
                while len(history)>1 and history[1]['_time']<now-retain:history.popleft()
            # The exact full-cohort gross diagnostic consumes this same stream;
            # it is not an additional traded book or a full-universe net P&L.
            yield raw

    feature_values=spec.model_dump(include=set(ScreenSpec.model_fields)-{'minimum_complete_decisions'})
    feature_spec=ScreenSpec.model_validate(feature_values|{'minimum_complete_decisions':spec.minimum_round_trips})
    factor_summary=factor_evaluate(observed_rows(),feature_spec,lambda _:None)
    if last is None:raise ValueError('No study observations')
    for group in groups.values():
        end=histories[group['stream']][-1]
        group['summary']=group['book'].finish(end)
    cases={}
    for name,roles in case_groups.items():
        books={}
        for role,group in roles.items():
            book=group['book']
            exercise=dict(book.exercise)
            if group['stream']=='stale_feed':exercise['withheld_rounds']=withheld
            applied=exercised(name,group['summary'],exercise)
            books[role]={'config_hash':references[role].digest,'summary':group['summary'],
                'formation_hash':formation_hashes[(group['stream'],group['lookback'])].hexdigest(),
                'effective_replay_hash':group['effective_hash'],
                'exposure_path_hash':group['exposure'].hexdigest(),'fill_timing_hash':group['fills'].hexdigest(),
                'exercise':exercise,'affected_mints':sorted(book.affected_mints),'treatment_exercised':applied,
                'identity_hash':digest([protocol['protocol_hash'],name,references[role].digest,
                    group['effective_hash']])}
        cases[name]={'definition':protocol['cases'][name],'books':books,
            'comparisons':{role:difference(books['candidate'],books[role]) for role in comparison_roles(spec)}}
    result={'protocol':protocol,'account_currency':currency(),'cases':cases,
        'analysis':study_analysis(cases),
        'logical_books':len(CASE_NAMES)*len(references),'physical_books':len(groups),
        'cash_reference':{'initial_cash_account':money(spec.initial_cash_units),
            'ending_cash_account':money(spec.initial_cash_units),'modeled_net_pnl_account':money(0)},
        'full_cohort_factor_diagnostic':{'scope':'gross_sampled_reference_only','summary':factor_summary},
        'baseline_comparisons':cases['baseline']['comparisons']}
    if spec.study_version=='matched_replay_stability_v2':result['parameter_stability']=stability_summary(cases,spec)
    result['insufficient_reasons']=insufficiency(result,spec)
    return result


def run(input_dir,output_dir):
    input_dir,output_dir=Path(input_dir),Path(output_dir)
    spec=StudySpec.model_validate_json((input_dir/'spec.json').read_text())
    manifest=json.loads((input_dir/'manifest.json').read_text())
    if digest({k:v for k,v in manifest.items() if k!='dataset_hash'})!=manifest['dataset_hash']:
        raise ValueError('Dataset manifest identity mismatch')
    from peritus.research.files import development_scope
    if manifest.get('schema_version')!=2 or not development_scope(manifest):
        raise ValueError('Study requires newly audited development input')
    from peritus.engine.frames import verified_frames
    with verified_frames(input_dir/'rounds.jsonl.gz',manifest['rounds_sha256']) as frames, (
            output_dir/'decisions.jsonl.gz').open('xb') as target:
        with gzip.GzipFile(filename='',fileobj=target,mode='wb',mtime=0) as result:
            summary=evaluate(frames,spec,
                lambda row:result.write(canonical(row)+b'\n'),
                eligible_days=manifest['acceptance'].get('historical_quality',{}).get('version')=='historical_native_eligible_days_v2')
    from peritus.research.historical_quality import capture_gate
    if not capture_gate(manifest,spec.account_currency):summary['insufficient_reasons'].insert(0,'capture_seven_day_gate')
    from peritus.research.gates import assess,development_coverage
    from peritus.research.policy import load_policy
    summary['numeric_gate']=assess(summary['cases']['baseline']['books']['candidate']['summary'],
        'development',load_policy(),coverage_complete=development_coverage(manifest['acceptance'],load_policy())
            and not summary['cases']['baseline']['books']['candidate']['summary']['counts'].get('unresolved_evidence_boundary',0),config_hash=spec.digest)
    report={'schema_version':1,'kind':'replay_study','scope':'development_comparison_stress',
        'outcome':'insufficient_evidence' if summary['insufficient_reasons'] else 'exploratory_only',
        'dataset_hash':manifest['dataset_hash'],'source_hash':manifest['source_hash'],'config_hash':spec.digest,
        'spec':spec.model_dump(),'summary':summary,'execution_pnl':None,'qualification_eligible':False,'trading_authorized':False,
        'limitations':[
            'Exposed development simulations only; neither a positive comparison nor a stress result qualifies a strategy.',
            'Budgets, eligible formation cohorts and execution assumptions match; realized exposure can differ and is reported explicitly.',
            'Uniform top-N is one frozen seeded reference, not exact full-cohort equal weighting or a statistically precise expectation.',
            'The exact full-cohort comparator is a separate gross sampled-price diagnostic, never a traded full-universe portfolio.',
            'All cases are mandatory, mutually exclusive counterfactual books. No performance is summed across cases or roles.',
            '5/15/30-second delays may select identical minute endpoints; this does not establish intraminute landing robustness.',
            'After one hour all modeled executable liquidity is lost permanently; stale-feed stress withholds ten minutes of observations.',
            'A fixed hash marks 20% of mints susceptible to post-entry unsellability; small samples may not exercise that treatment.',
            'Protocol fees are not doubled. Conversion quotes, landed network costs and refundable setup rent remain assumptions.',
            'Own additive reserve deltas omit external reactions. Attribution and block uncertainty are development diagnostics; verified ownership, exact matched-gross-exposure cohort excess, accepted execution history, calibrated routes, sealed evaluation and shadow remain required.']}
    validate_study_report(report,spec,manifest)
    write_json(output_dir/'acceptance.json',manifest['acceptance'])
    write_json(output_dir/'report.json',report)
    return report


if __name__=='__main__':
    try:run(Path(sys.argv[1]),Path(sys.argv[2]))
    except Exception as exc:
        print(json.dumps({'state':'technical_failure','error_type':type(exc).__name__}),file=sys.stderr)
        raise SystemExit(1) from None
