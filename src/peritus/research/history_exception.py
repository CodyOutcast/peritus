"""Exact-window operator exception for exploratory research admission only.

Native acceptance and frozen financial evidence retain their original gaps and
gates. This projection permits work, never complete-history or promotion claims.
The versioned configuration is included in engineering/source approval hashes.
"""
from datetime import date,datetime,timedelta,timezone
import hashlib
from typing import Literal

from pydantic import BaseModel,ConfigDict,model_validator


class HistoricalException(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    version: Literal['historical_discovery_exception_v1']
    authorized_on: date
    begins_at: datetime
    ends_at: datetime
    gap_source: Literal['pumpportal']
    scope: Literal['exploratory_observed_cohort']
    qualification_eligible: Literal[False]
    trading_authorized: Literal[False]
    operator_decision: str

    @model_validator(mode='after')
    def bounded(self):
        for value in (self.begins_at,self.ends_at):
            if value.utcoffset()!=timedelta(0) or value.time().isoformat()!='00:00:00':
                raise ValueError('Historical exception requires exact UTC calendar bounds')
        if (self.ends_at-self.begins_at!=timedelta(days=15)
            or self.ends_at.date()>self.authorized_on or not self.operator_decision.strip()):
            raise ValueError('Historical exception requires fifteen completed, explicitly authorized days')
        return self


class ObservedCohortPolicy(BaseModel):
    """Operator-authorized rolling exploration; native acceptance stays strict."""
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)
    version: Literal['near_complete_discovery_v2']
    authorized_on: date
    lookback_days: Literal[28]
    maximum_discovery_gap_seconds_per_day: Literal[864]
    required_snapshot_minutes: Literal[1440]
    scope: Literal['exploratory_observed_cohort']
    qualification_eligible: Literal[False]
    trading_authorized: Literal[False]
    operator_decision: str

    @model_validator(mode='after')
    def decision(self):
        if not self.operator_decision.strip():raise ValueError('Operator decision required')
        return self


def gap_seconds(gaps,begin,end):
    """Union clipped outage intervals: overlaps cannot double-charge a day."""
    intervals=sorted((max(begin,g['started_at']),min(end,g['ended_at'])) for g in gaps)
    total=0.;last=None
    for start,stop in intervals:
        if start>=stop:continue
        uncovered=max(start,last) if last is not None else start
        if stop>uncovered:total+=(stop-uncovered).total_seconds()
        last=max(stop,last) if last is not None else stop
    return total


async def project_near_complete(conn,raw,report):
    policy=ObservedCohortPolicy.model_validate_json(raw)
    now=datetime.fromisoformat(report['as_of'])
    if now.tzinfo is None or now.astimezone(timezone.utc).date()<policy.authorized_on:return report
    end=now.astimezone(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    begin=end-timedelta(days=policy.lookback_days)
    if not (await (await conn.execute("SELECT to_regprocedure('public.research_round_scope_clear(timestamptz,timestamptz)') IS NOT NULL AS available")).fetchone())['available']:return report
    gaps=await (await conn.execute('''SELECT source,pool,started_at,ended_at FROM coverage_gap
        WHERE recovered_at IS NULL AND started_at<%s AND (ended_at IS NULL OR ended_at>%s)''',(end,begin))).fetchall()
    streak=[];chosen=[];measurements={}
    for day in sorted(report['days'],key=lambda d:d['date']):
        start=datetime.fromisoformat(day['date']).replace(tzinfo=timezone.utc);stop=start+timedelta(days=1)
        relevant=[g for g in gaps if g['started_at']<stop and (g['ended_at'] is None or g['ended_at']>start)]
        unsupported=any(g['source']!='pumpportal' or g['pool'] is not None or g['ended_at'] is None
            or g['ended_at']<g['started_at'] for g in relevant)
        seconds=gap_seconds(relevant,start,stop) if not unsupported else None
        if (not begin<=start<end or set(day['development_blockers'])-{'unrecovered_coverage_gap'}
            or day['rounds']!=policy.required_snapshot_minutes or day['audited']!=day['rounds'] or day['passed']!=day['rounds']
            or day['missing_minutes'] or day['integrity_failures'] or day['unusable_rounds']
            or not day['archive_verified'] or not day['observations'] or not day['policy_version']
            or unsupported or seconds>policy.maximum_discovery_gap_seconds_per_day):
            streak=[];continue
        if streak and (streak[-1]['policy_version']!=day['policy_version']
            or date.fromisoformat(streak[-1]['date'])+timedelta(days=1)!=start.date()):streak=[]
        streak.append(day);measurements[day['date']]=seconds
        if len(streak)>=14:
            candidate=streak[-14:];first=datetime.fromisoformat(candidate[0]['date']).replace(tzinfo=timezone.utc)
            if (await (await conn.execute('SELECT research_round_scope_clear(%s,%s) AS clear',(first,stop))).fetchone())['clear']:chosen=candidate
    if not chosen:return report
    first=datetime.fromisoformat(chosen[0]['date']).replace(tzinfo=timezone.utc);stop=first+timedelta(days=14)
    # Keep strict acceptance when equally recent. An older strict window must
    # not hide genuinely newer operator-authorized exploratory observations.
    if report.get('development_data_ready') is True and report.get('development_ends_at'):
        if stop<=datetime.fromisoformat(report['development_ends_at']):return report
    exception={'version':policy.version,'policy_sha256':hashlib.sha256(raw).hexdigest(),
        'authorized_on':policy.authorized_on.isoformat(),'scope':policy.scope,'eligible':True,'admission_blockers':[],
        'begins_at':first.isoformat(),'ends_at':stop.isoformat(),'first_date':chosen[0]['date'],'last_date':chosen[-1]['date'],
        'development_dates':[d['date'] for d in chosen],
        'daily_discovery_gap_seconds':{d['date']:measurements[d['date']] for d in chosen},
        'maximum_discovery_gap_seconds_per_day':policy.maximum_discovery_gap_seconds_per_day,
        'required_snapshot_minutes':policy.required_snapshot_minutes,
        'unresolved_discovery_gaps':sum(g['started_at']<stop and (g['ended_at'] is None or g['ended_at']>first) for g in gaps),
        'complete_history_accepted':False,'recovery_assumed_fixed':False,'qualification_eligible':False,'trading_authorized':False}
    return report|{'history_exception':exception,'development_data_scope':policy.scope,'development_data_ready':True,
        'development_dates':exception['development_dates'],'development_begins_at':first.isoformat(),'development_ends_at':stop.isoformat(),
        'limitations':[*report['limitations'],'Rolling exploratory admission requires audited complete snapshot minutes and at least 99% discovery connection coverage per day. Original gaps, per-decision history and financial qualification gates remain unchanged.']}


async def project(conn,config,report):
    from peritus.research.good_days import project as project_good_days
    selected=await project_good_days(conn,config,report)
    if selected is not report:return selected
    rolling=config/'research/observed_cohort_policy.json'
    if rolling.exists():
        projected=await project_near_complete(conn,rolling.read_bytes(),report)
        if projected is not report:return projected
    path=config/'research/history_exception.json'
    if not path.exists() or report.get('development_data_ready') is True:return report
    raw=path.read_bytes();policy=HistoricalException.model_validate_json(raw)
    stamp=datetime.fromisoformat(report['as_of'])
    if stamp.tzinfo is None or stamp.date()<policy.authorized_on:
        return report
    calendar_missing=all('research_calendar_unavailable' in day['development_blockers'] for day in report['days'])
    scope_guard=False
    if not calendar_missing:
        scope_guard=(await (await conn.execute("SELECT to_regprocedure('public.research_round_scope_clear(timestamptz,timestamptz)') IS NOT NULL AS available")).fetchone())['available']
        if not scope_guard:return report
    streak=[];chosen=[]
    for day in report['days']:
        start=datetime.fromisoformat(day['date']).replace(tzinfo=timezone.utc)
        problems=set(day['development_blockers'])
        if (not policy.begins_at<=start<policy.ends_at or start.date()>=stamp.astimezone(timezone.utc).date()
            or problems-{'unrecovered_coverage_gap','research_calendar_unavailable'}
            or day['rounds']!=1440 or day['audited']!=1440 or day['passed']!=1440
            or day['missing_minutes'] or day['integrity_failures'] or day['unusable_rounds']
            or not day['archive_verified'] or not day['observations'] or not day['policy_version']):
            streak=[];continue
        if streak and (streak[-1]['policy_version']!=day['policy_version']
            or date.fromisoformat(streak[-1]['date'])+timedelta(days=1)!=start.date()):streak=[]
        streak.append(day)
        if len(streak)>=14:
            candidate=streak[-14:]
            begins=datetime.fromisoformat(candidate[0]['date']).replace(tzinfo=timezone.utc)
            if scope_guard and not (await (await conn.execute('SELECT research_round_scope_clear(%s,%s) AS clear',
                (begins,begins+timedelta(days=14)))).fetchone())['clear']:continue
            chosen=candidate
    if not chosen:return report
    begins=datetime.fromisoformat(chosen[0]['date']).replace(tzinfo=timezone.utc)
    ends=begins+timedelta(days=14)
    gaps=await (await conn.execute('''SELECT source,pool,started_at,ended_at FROM coverage_gap
        WHERE recovered_at IS NULL AND started_at<%s AND (ended_at IS NULL OR ended_at>%s)''',
        (ends,begins))).fetchall()
    if not gaps or any(g['source']!=policy.gap_source or g['pool'] is not None or g['ended_at'] is None
        or g['started_at']<policy.begins_at or g['ended_at']>policy.ends_at for g in gaps):return report
    blockers=sorted({b for day in chosen for b in day['development_blockers'] if b!='unrecovered_coverage_gap'})
    exception={'version':policy.version,'policy_sha256':hashlib.sha256(raw).hexdigest(),
        'authorized_on':policy.authorized_on.isoformat(),'scope':policy.scope,
        'begins_at':policy.begins_at.isoformat(),'ends_at':policy.ends_at.isoformat(),
        'first_date':policy.begins_at.date().isoformat(),
        'last_date':(policy.ends_at-timedelta(days=1)).date().isoformat(),
        'development_dates':[d['date'] for d in chosen],'eligible':True,'admission_blockers':blockers,
        'unresolved_discovery_gaps':len(gaps),'complete_history_accepted':False,
        'recovery_assumed_fixed':False,'qualification_eligible':False,'trading_authorized':False}
    result=report|{'history_exception':exception,'development_data_scope':policy.scope,
        'limitations':[*report['limitations'],
            'Historical discovery gaps are retained under an operator exception for exploratory research only. '
            'Future dates and financial qualification retain their original acceptance requirements.']}
    if not blockers:
        result.update(development_data_ready=True,development_dates=exception['development_dates'],
            development_begins_at=begins.isoformat(),development_ends_at=ends.isoformat())
    return result
