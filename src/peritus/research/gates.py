"""Versioned numeric research gates. A pass is never funded authorization."""
from datetime import timedelta, timezone
from decimal import Decimal
import math


def assess(summary,stage,policy,*,coverage_complete,execution_accepted=False,operational_ok=False,
           reference_excess=None,evidence_begins_at=None,evidence_ends_at=None,config_hash=None):
    """Consume trusted book summaries; no model-provided performance verdicts.

    The simulation can report a numeric pass, but a shadow pass additionally
    requires trusted quote-backed execution and operational acceptance.
    """
    trades,mints,threshold=policy.stage_minimums(stage)
    stats=summary.get('trade_statistics',{})
    insufficient=[];failed=[]
    if summary.get('account_currency')!='SOL':insufficient.append('requires_native_sol_evidence')
    if not coverage_complete:insufficient.append('incomplete_coverage')
    if stats.get('n',0)<trades:insufficient.append('too_few_completed_trades')
    if stats.get('mints',0)<mints:insufficient.append('too_few_mints')
    if stats.get('utc_trade_days',0)<min(policy.minimum_trade_days,policy.holdout_days if stage in ('shadow','holdout') else policy.validation_days):
        insufficient.append('too_few_trade_days')
    score=stats.get('sqn')
    if threshold is not None:
        if score is None or not math.isfinite(score):insufficient.append('sqn_unavailable')
        elif score<threshold:failed.append('sqn_below_threshold')
    pnl=Decimal(summary['modeled_net_pnl_account'])
    if not pnl.is_finite():raise ValueError('Nonfinite account P&L')
    if pnl<=0:failed.append('nonpositive_net_pnl')
    fraction=summary.get('maximum_drawdown_fraction')
    dd=(Decimal(fraction['loss_units'])/Decimal(fraction['peak_units']) if fraction else Decimal(summary['maximum_drawdown_bps'])/10000)
    if not dd.is_finite() or not 0<=dd<Decimal(str(policy.maximum_drawdown)):failed.append('maximum_drawdown')
    fraction=stats.get('positive_trade_day_fraction')
    if fraction is None:insufficient.append('time_distribution_unavailable')
    elif fraction<policy.positive_trade_day_fraction:failed.append('profits_not_spread_across_days')
    if summary.get('positions') or summary.get('terminal_stranded_mints'):insufficient.append('unresolved_inventory')
    if reference_excess is not None and not math.isfinite(reference_excess):raise ValueError('Nonfinite reference excess')
    numeric_pass=not insufficient and not failed
    if stage in ('holdout','shadow'):
        if not execution_accepted:insufficient.append('quote_backed_shadow_not_accepted')
        if not operational_ok:insufficient.append('operational_checks_not_accepted')
    return {'version':'sol_sqn_gates_v2','policy_hash':policy.digest,'stage':stage,
        'reference_excess_diagnostic':reference_excess,'sqn':score,'observed_trades':stats.get('n',0),'observed_mints':stats.get('mints',0),
        'config_hash':config_hash or summary.get('config_hash'),'evidence_begins_at':evidence_begins_at,'evidence_ends_at':evidence_ends_at,
        'execution_accepted':execution_accepted,'operational_ok':operational_ok,'minimum_sqn':threshold,'minimum_trades':trades,'minimum_mints':mints,
        'maximum_drawdown_exclusive':policy.maximum_drawdown,
        'numeric_pass':numeric_pass,'outcome':'insufficient_evidence' if insufficient else ('rejected' if failed else 'passed'),
        'insufficient_reasons':insufficient,'failed_reasons':failed,
        'trading_authorized':False,'qualification_eligible':False}


def choose_configuration(candidates,policy,*,maximum_trials=None):
    """Select a pre-counted plateau winner; never generate or hide trials.

    Each candidate contains trusted gate output, exact config hash, SQN and the
    two preregistered neighboring SQNs under identical portfolio rules.
    """
    if len(candidates)>(maximum_trials or policy.maximum_trials):raise ValueError('Trial allowance exceeded')
    hashes=[c['config_hash'] for c in candidates]
    if len(set(hashes))!=len(hashes):raise ValueError('Duplicate configuration identity')
    ready=[]
    for c in candidates:
        gate=c['gate'];score=c['sqn'];neighbors=c['neighbor_sqns']
        if gate['policy_hash']!=policy.digest:raise ValueError('Mismatched frozen gate policy')
        if gate.get('config_hash')!=c['config_hash'] or gate.get('sqn')!=score:raise ValueError('Candidate differs from trusted gate identity/score')
        if gate['outcome']!='passed' or not math.isfinite(score) or score<=0 or len(neighbors)!=2:continue
        if any(x is None or not math.isfinite(x) or x<=0 or
            Decimal(str(x))<Decimal(str(policy.neighbor_sqn_ratio))*Decimal(str(score)) for x in neighbors):continue
        ready.append(c)
    return max(ready,key=lambda c:(c['sqn'],c['config_hash']))['config_hash'] if ready else None


def forward_shadow_window(validation_end,frozen_at,days=3):
    """A finalist frozen after calibration receives wholly future UTC days.

    This describes the v2 shadow coordinator contract, not a rewrite of existing
    fixed-date native reservations or their consumed evidence.
    """
    if days!=3 or validation_end.tzinfo is None or frozen_at.tzinfo is None:raise ValueError('Invalid forward shadow window')
    frozen=frozen_at.astimezone(timezone.utc);validation=validation_end.astimezone(timezone.utc)
    start=max(validation,frozen)
    midnight=start.replace(hour=0,minute=0,second=0,microsecond=0)
    # Strictly prospective: midnight equal to freeze time is already observed.
    begins=midnight+timedelta(days=1) if midnight<=frozen or midnight<validation else midnight
    return {'begins_at':begins,'ends_at':begins+timedelta(days=days),'frozen_at':frozen,
            'kind':'combined_untouched_quote_shadow','reserved':False}


def development_coverage(acceptance,policy):
    historical=acceptance.get('historical_quality')
    if historical is not None:
        from peritus.research.historical_quality import VERSION,ELIGIBLE_VERSION
        return (historical.get('version') in (VERSION,ELIGIBLE_VERSION) and historical.get('stage')=='development'
            and historical.get('passed') is True and historical.get('reasons')==[]
            and historical.get('evidence_windows')==acceptance.get('evidence_windows')
            and acceptance.get('observed_hours')==24*policy.development_days
            and acceptance.get('rounds')==acceptance.get('expected_rounds')==1440*policy.development_days
            and acceptance.get('integrity')=='passed' and acceptance.get('missing_rounds')==0
            and acceptance.get('unverified_remote_artifacts')==0
            and not any(acceptance.get('quality_counts',{}).get(k,0) for k in
                ('unobserved_selected_states','unusable_selected_states','unreviewed_selected_states')))
    if acceptance.get('evidence_windows') is not None:
        from peritus.research.calendar import windows
        try:assigned=windows(acceptance['evidence_windows'])
        except (ValueError,TypeError,KeyError):return False
        durations=[(w['ends_at']-w['begins_at']).total_seconds()/3600 for w in assigned]
        return (durations in ([24*policy.development_days],[24*policy.development_days,24*policy.validation_days])
            and acceptance.get('integrity')=='passed' and acceptance.get('native_sol_seven_day_gate') is True
            and acceptance.get('missing_rounds')==0 and acceptance.get('unverified_remote_artifacts')==0
            and acceptance.get('unresolved_gap_count')==0
            and not acceptance.get('quality_counts',{}).get('unreviewed_selected_states',0)
            and acceptance.get('rounds')==acceptance.get('expected_rounds')==int(sum(durations)*60)
            and acceptance.get('observed_hours')==sum(durations))
    return (acceptance.get('integrity')=='passed'
        and acceptance.get('native_sol_seven_day_gate',False)
        and acceptance.get('span_hours',0)+1/60>=24*policy.development_days)
