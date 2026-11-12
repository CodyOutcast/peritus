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


async def project(conn,config,report):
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
