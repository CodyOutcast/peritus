"""Source-bound historical quality, shared by development and sealed OOS.

Native decoding and original strict acceptance remain unchanged. New packets
carry a separately checked receipt; old packets keep their original verdicts.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json

from peritus.research.files import canonical
from peritus.research.history_exception import gap_seconds

VERSION='historical_native_daily_v1'
ELIGIBLE_VERSION='historical_native_eligible_days_v2'
POLICY='config/research/historical_quality_policy.json'


def configured_version(project):
    path=Path(project)/POLICY
    if not path.is_file():return None
    p=json.loads(path.read_text())
    if (p.get('version') not in (VERSION,ELIGIBLE_VERSION) or p.get('authorized_on')!='2026-11-26'
        or p.get('required_snapshot_minutes_per_day')!=1440
        or p.get('maximum_discovery_gap_seconds_per_day')!=864
        or p.get('stages')!=['development','validation'] or p.get('trading_authorized') is not False
        or not p.get('operator_decision')):raise ValueError('Unreviewed historical quality policy')
    return p['version']


def enabled(project):return configured_version(project) is not None


def receipt(manifest,stage,intervals,*,version=VERSION):
    """Derive quality from audited facts, never a model-provided pass flag."""
    from peritus.research.calendar import windows,serialized
    if stage not in ('development','validation'):raise ValueError('Historical quality stage rejected')
    if version==ELIGIBLE_VERSION:return eligible_receipt(manifest,stage,intervals)
    if version!=VERSION:raise ValueError('Unknown historical quality version')
    assigned=windows(intervals)
    # Only complete, continuous formal historical periods qualify. For OOS the
    # packet also contains causal warmup; it must pass the same native checks.
    if len(assigned)!=1:raise ValueError('Historical quality needs continuous evidence')
    a,b=assigned[0]['begins_at'],assigned[0]['ends_at']
    days=14 if stage=='development' else 7
    if a.time().isoformat()!='00:00:00' or b-a!=timedelta(days=days):
        raise ValueError('Historical quality period rejected')
    acceptance=manifest['acceptance'];q=acceptance.get('quality_counts',{})
    reasons=[]
    if (acceptance.get('integrity')!='passed' or acceptance.get('missing_rounds')!=0
        or acceptance.get('unverified_remote_artifacts')!=0 or acceptance.get('observations',0)<=0
        or len(manifest.get('admission_policies',[]))!=1
        or any(q.get(k,0) for k in ('unobserved_selected_states','unusable_selected_states','unreviewed_selected_states'))):
        reasons.append('native_snapshot_or_archive_incomplete')
    start=datetime.fromisoformat(acceptance['period_start'])
    end=datetime.fromisoformat(acceptance['period_end'])+timedelta(minutes=1)
    if start.utcoffset()!=timedelta(0) or end.utcoffset()!=timedelta(0):
        raise ValueError('Historical quality requires original UTC clocks')
    if end<=start or start<a-timedelta(days=1):raise ValueError('Historical warmup is unbounded')
    expected=int((end-start).total_seconds()/60)
    if (start.tzinfo is None or end.tzinfo is None or start>a or end!=b
        or stage=='development' and start!=a
        or acceptance.get('rounds')!=acceptance.get('expected_rounds') or acceptance.get('rounds')!=expected):
        reasons.append('incomplete_period_or_warmup')
    parsed=[]
    for gap in manifest.get('coverage_gaps',[]):
        try:
            begin=datetime.fromisoformat(gap['started_at']);stop=datetime.fromisoformat(gap['ended_at'])
            if (gap['source']!='pumpportal' or gap.get('pool') is not None or begin.tzinfo is None
                or stop.tzinfo is None or stop<begin):raise ValueError('Unsupported gap')
            parsed.append(dict(started_at=begin,ended_at=stop))
        except (TypeError,ValueError,KeyError):
            reasons.append('unsupported_or_open_gap')
    daily={};day=start.astimezone(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    while day<end:
        # Union original intervals by UTC day, including causal warmup. Never
        # average a bad OOS day into six good days, or fill a missing observation.
        # Original clocks have microsecond resolution; remove binary floating
        # summation noise at the inclusive 864-second SQL admission boundary.
        seconds=round(gap_seconds(parsed,max(day,start),min(day+timedelta(days=1),end)),6)
        daily[day.date().isoformat()]=seconds
        if seconds>864:reasons.append('discovery_loss_exceeds_one_percent')
        day+=timedelta(days=1)
    return {'version':VERSION,'stage':stage,'evidence_windows':serialized(assigned),
        'required_snapshot_minutes_per_day':1440,'maximum_discovery_gap_seconds_per_day':864,
        'daily_discovery_gap_seconds':daily,'passed':not reasons,'reasons':sorted(set(reasons)),
        'trading_authorized':False}


def attach(manifest,stage,intervals,*,version=VERSION):
    manifest['acceptance']['historical_quality']=receipt(manifest,stage,intervals,version=version)
    manifest.pop('dataset_hash',None)
    from peritus.research.packet import packet_digest
    manifest['dataset_hash']=packet_digest(manifest)
    return manifest


def validate(manifest):
    r=manifest['acceptance'].get('historical_quality')
    if r is None:return
    if r!=receipt(manifest,r['stage'],r['evidence_windows'],version=r['version']):raise ValueError('Historical quality receipt changed')
    if r['stage']=='development' and r['evidence_windows']!=manifest['acceptance'].get('evidence_windows'):
        raise ValueError('Historical quality escapes assigned development')


def eligible_receipt(manifest,stage,intervals):
    from peritus.research.calendar import windows,serialized
    assigned=windows(intervals,24*(14 if stage=='development' else 7))
    a=manifest['acceptance'];q=a.get('quality_counts',{});reasons=[];daily={}
    for w in assigned:
        if any(t.time().isoformat()!='00:00:00' for t in w.values()):raise ValueError('Eligible evidence requires full UTC days')
        day=w['begins_at']
        while day<w['ends_at']:
            daily[day.date().isoformat()]=0.;day+=timedelta(days=1)
    expected=1440*len(daily)
    if (a.get('integrity')!='passed' or a.get('rounds')!=a.get('expected_rounds') or a.get('rounds')!=expected
        or a.get('missing_rounds')!=0 or a.get('observed_hours')!=24*len(daily)
        or a.get('period_start')!=assigned[0]['begins_at'].isoformat()
        or a.get('period_end')!=(assigned[-1]['ends_at']-timedelta(minutes=1)).isoformat()
        or a.get('unverified_remote_artifacts')!=0 or a.get('observations',0)<=0
        or len(manifest.get('admission_policies',[]))!=1
        or any(q.get(k,0) for k in ('unobserved_selected_states','unusable_selected_states','unreviewed_selected_states'))):
        reasons.append('native_snapshot_or_archive_incomplete')
    if a.get('evidence_windows')!=serialized(assigned):reasons.append('unassigned_eligible_dates')
    parsed=[]
    for g in manifest.get('coverage_gaps',[]):
        try:
            start=datetime.fromisoformat(g['started_at']);end=datetime.fromisoformat(g['ended_at'])
            if start.tzinfo is None or end.tzinfo is None or end<start:raise ValueError('Unknown gap clock')
            if not any(start<w['ends_at'] and end>w['begins_at'] for w in assigned):continue
            if g['source']!='pumpportal' or g.get('pool') is not None:raise ValueError('Unsupported gap')
            parsed.append(dict(started_at=start,ended_at=end))
        except (ValueError,TypeError,KeyError):reasons.append('unsupported_or_open_gap')
    for key in daily:
        day=datetime.fromisoformat(key).replace(tzinfo=timezone.utc)
        daily[key]=round(gap_seconds(parsed,day,day+timedelta(days=1)),6)
        if daily[key]>864:reasons.append('discovery_loss_exceeds_one_percent')
    return {'version':ELIGIBLE_VERSION,'stage':stage,'evidence_windows':serialized(assigned),
        'required_snapshot_minutes_per_day':1440,'maximum_discovery_gap_seconds_per_day':864,
        'daily_discovery_gap_seconds':daily,'passed':not reasons,'reasons':sorted(set(reasons)),'trading_authorized':False}


def capture_gate(manifest,account_currency):
    validate(manifest)
    a=manifest['acceptance'];r=a.get('historical_quality')
    if account_currency=='SOL' and r is not None:return r['passed']
    return a.get('native_sol_seven_day_gate',a['capture_seven_day_gate']) if account_currency=='SOL' else a['capture_seven_day_gate']
