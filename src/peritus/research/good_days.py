"""Quality-only selection of fourteen real audited UTC days for exploration.

Excluded days retain their timestamps and evidence. No performance data, gap
repair, historical acceptance, trial reset or financial authority is supplied.
"""
from datetime import date,datetime,timedelta,timezone
import hashlib
from typing import Literal

from pydantic import BaseModel,ConfigDict

from peritus.research.calendar import serialized
from peritus.research.history_exception import gap_seconds


class GoodDayPolicy(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)
    version: Literal['audited_good_days_v3']
    authorized_on: date
    lookback_days: Literal[28]
    required_days: Literal[14]
    maximum_discovery_gap_seconds_per_day: Literal[864]
    required_snapshot_minutes: Literal[1440]
    scope: Literal['exploratory_observed_cohort']
    qualification_eligible: Literal[False]
    trading_authorized: Literal[False]
    operator_decision: str


def intervals(dates):
    result=[]
    for day in dates:
        begin=datetime.combine(date.fromisoformat(day),datetime.min.time(),timezone.utc)
        end=begin+timedelta(days=1)
        if result and result[-1]['ends_at']==begin:result[-1]['ends_at']=end
        else:result.append({'begins_at':begin,'ends_at':end})
    return result


async def project(conn,config,report):
    path=config/'research/good_day_policy.json'
    if not path.exists():return report
    raw=path.read_bytes();policy=GoodDayPolicy.model_validate_json(raw)
    now=datetime.fromisoformat(report['as_of'])
    if now.tzinfo is None or now.astimezone(timezone.utc).date()<policy.authorized_on:return report
    if not policy.operator_decision.strip():raise ValueError('Operator decision required')
    end=now.astimezone(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    begin=end-timedelta(days=policy.lookback_days)
    if not (await (await conn.execute("SELECT to_regprocedure('public.research_good_day_dates_valid(jsonb,timestamptz,timestamptz)') IS NOT NULL AS available")).fetchone())['available']:
        return report
    gaps=await (await conn.execute('''SELECT source,pool,started_at,ended_at FROM coverage_gap
        WHERE recovered_at IS NULL AND started_at<%s AND (ended_at IS NULL OR ended_at>%s)''',(end,begin))).fetchall()
    eligible={};excluded={};measurements={};seen=set()
    for day in sorted(report['days'],key=lambda d:d['date']):
        start=datetime.combine(date.fromisoformat(day['date']),datetime.min.time(),timezone.utc)
        if not begin<=start<end:continue
        if day['date'] in seen:raise ValueError('Duplicate audited day')
        seen.add(day['date']);stop=start+timedelta(days=1)
        relevant=[g for g in gaps if g['started_at']<stop and (g['ended_at'] is None or g['ended_at']>start)]
        unsupported=any(g['source']!='pumpportal' or g['pool'] is not None or g['ended_at'] is None
            or g['ended_at']<g['started_at'] for g in relevant)
        seconds=None if unsupported else gap_seconds(relevant,start,stop)
        reasons=set(day['development_blockers'])-{'unrecovered_coverage_gap'}
        if (day['rounds']!=1440 or day['audited']!=1440 or day['passed']!=1440
            or day['missing_minutes'] or day['integrity_failures'] or day['unusable_rounds']
            or not day['archive_verified'] or not day['observations'] or not day['policy_version']):
            reasons.add('native_snapshot_or_archive_incomplete')
        if unsupported:reasons.add('unsupported_or_open_gap')
        elif seconds>policy.maximum_discovery_gap_seconds_per_day:reasons.add('discovery_loss_exceeds_one_percent')
        if reasons:excluded[day['date']]=sorted(reasons);continue
        eligible.setdefault(day['policy_version'],[]).append(day['date']);measurements[day['date']]=seconds
    # Latest fourteen from each single capture policy; choose by dates only.
    candidates=sorted((days[-14:] for days in eligible.values() if len(days)>=14),reverse=True,key=lambda d:(d[-1],d[0]))
    for dates in candidates:
        assigned=intervals(dates)
        # The unchanged rolling policy remains the reader for contiguous data.
        if len(assigned)==1:return report
        first,last=assigned[0]['begins_at'],assigned[-1]['ends_at']
        if report.get('development_data_ready') and report.get('development_ends_at'):
            if last<=datetime.fromisoformat(report['development_ends_at']):return report
        if not (await (await conn.execute('SELECT research_round_scope_clear(%s,%s) AS clear',(first,last))).fetchone())['clear']:
            continue
        omitted={}
        stamp=first
        while stamp<last:
            day=stamp.date().isoformat()
            if day not in dates:omitted[day]=excluded.get(day,['missing_day_or_different_capture_policy'])
            stamp+=timedelta(days=1)
        exception={'version':policy.version,'policy_sha256':hashlib.sha256(raw).hexdigest(),
            'authorized_on':policy.authorized_on.isoformat(),'scope':policy.scope,'eligible':True,'admission_blockers':[],
            'begins_at':first.isoformat(),'ends_at':last.isoformat(),'first_date':dates[0],'last_date':dates[-1],
            'development_dates':dates,'evidence_windows':serialized(assigned),'excluded_dates':omitted,
            'selection_rule':'latest_fourteen_quality_eligible_days_within_28_utc_days',
            'daily_discovery_gap_seconds':{day:measurements[day] for day in dates},
            'maximum_discovery_gap_seconds_per_day':864,'required_snapshot_minutes':1440,
            'complete_history_accepted':False,'recovery_assumed_fixed':False,'qualification_eligible':False,'trading_authorized':False}
        return report|{'history_exception':exception,'development_data_scope':policy.scope,'development_data_ready':True,
            'development_dates':dates,'development_begins_at':first.isoformat(),'development_ends_at':last.isoformat(),
            'limitations':[*report['limitations'],'Fourteen audited observed UTC days selected by data quality only; excluded dates remain missing. Features and positions cannot bridge excluded intervals. Segmented development is exploratory only; strict qualification remains unchanged.']}
    return report
