"""One source-bound historical split, protected before development reads.

The original ten-slot rounds remain historical facts. New exploration retains
every counted calculation and uses existing serial compute and spend controls.
Only one frozen candidate can consume a program's withheld validation window.
"""
from datetime import date, datetime, timedelta, timezone
import hashlib
from pathlib import Path
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator
from psycopg.types.json import Jsonb

from peritus.research.files import canonical


class ProgramPolicy(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    version: Literal['historical_oos_program_v1','historical_oos_program_v2']
    authorized_on: date
    operator_decision: str = Field(min_length=60)
    lookback_days: Literal[28]
    development_days: Literal[14]
    validation_days: Literal[7]
    shadow_days: Literal[3]
    maximum_pending: Literal[16]
    maximum_configurations_per_experiment: Literal[10]
    qualification_requires_continuous_days: bool
    validation_candidates_per_program: Literal[1]
    exploration_allowance: Literal['existing_spend_and_compute_limits']
    trading_authorized: Literal[False]

    @model_validator(mode='after')
    def calendar_version(self):
        if self.qualification_requires_continuous_days!=(self.version=='historical_oos_program_v1'):
            raise ValueError('Historical calendar and eligible-day rule disagree')
        return self


def policy(config):
    path = Path(config)/'research/program.json'
    if not path.is_file():
        return None
    return ProgramPolicy.model_validate_json(path.read_bytes())


async def active(conn):
    exists = await (await conn.execute("SELECT to_regclass('public.research_program') IS NOT NULL AS present")).fetchone()
    if not exists['present']:
        return None
    return await (await conn.execute('''SELECT (research_effective_program(p.id)).* FROM research_program p WHERE NOT EXISTS(
        SELECT FROM research_program_end x WHERE x.program_id=p.id) ORDER BY created_at DESC,id DESC LIMIT 1''')).fetchone()


def select(eligible, exposed, *, now, version='historical_oos_program_v1'):
    """Quality and exposure only; no signal, return or candidate-performance input."""
    if version=='historical_oos_program_v2':return select_eligible(eligible,exposed,now=now)
    today = now.astimezone(timezone.utc).date()
    days = sorted(set(date.fromisoformat(day) for day in eligible))
    if any(day >= today or day < today-timedelta(days=28) for day in days):
        raise ValueError('Program selection requires completed days inside the audit horizon')
    exposed = [(datetime.fromisoformat(a) if isinstance(a,str) else a,
                datetime.fromisoformat(b) if isinstance(b,str) else b) for a,b in exposed]
    def stamp(day): return datetime.combine(day, datetime.min.time(), timezone.utc)
    def unseen(day): return not any(a < stamp(day+timedelta(days=1)) and b > stamp(day) for a,b in exposed)
    # Latest continuous 14 + 7 withheld historical days, if they actually exist.
    choices=[]
    for end in days:
        validation=[end-timedelta(days=n) for n in range(6,-1,-1)]
        if not all(day in days and unseen(day) for day in validation): continue
        development=[validation[0]-timedelta(days=n) for n in range(14,0,-1)]
        if all(day in days for day in development): choices.append((development,validation))
    if choices:
        development,validation=choices[-1]
    else:
        # Protect a clean existing prefix plus future days. It becomes a fully
        # historical test when evaluated; no backdated unseen-data claim occurs.
        streak=[]
        for day in days:
            if not unseen(day): streak=[]; continue
            if streak and day != streak[-1]+timedelta(days=1): streak=[]
            streak.append(day)
        begin=streak[0] if streak and streak[-1]==today-timedelta(days=1) else today
        # Retired assignments consume their entire sealed test period, including
        # future dates. Protect the next untouched block without retrying those
        # dates or repeatedly proposing a split that the SQL fence must reject.
        while True:
            overlaps=[b for a,b in exposed if a<stamp(begin+timedelta(days=7)) and b>stamp(begin)]
            if not overlaps:break
            last=max(overlaps)
            begin=last.astimezone(timezone.utc).date()
            if stamp(begin)<last:begin+=timedelta(days=1)
        candidates=[]
        for end in days:
            block=[end-timedelta(days=n) for n in range(13,-1,-1)]
            if end<begin and all(day in days for day in block): candidates.append(block)
        if not candidates: raise ValueError('Fourteen continuous audited development days unavailable')
        development=candidates[-1];validation=[begin+timedelta(days=n) for n in range(7)]
        if any(not unseen(day) for day in validation):
            raise ValueError('Historical validation was already exposed')
    return dict(development_begins_at=stamp(development[0]),development_ends_at=stamp(development[-1]+timedelta(days=1)),
                validation_begins_at=stamp(validation[0]),validation_ends_at=stamp(validation[-1]+timedelta(days=1)))


def select_eligible(eligible,exposed,*,now):
    """Assign 14 development days followed by seven rolling test days.

    Closed historical tests can overlap. Development and live disclosures
    remain excluded. Keep a partial window protected while collection continues.
    """
    from peritus.research.good_days import intervals
    from peritus.research.calendar import serialized,utc
    today=now.astimezone(timezone.utc).date()
    days=sorted(set(date.fromisoformat(d) for d in eligible))
    if any(d>=today or d<today-timedelta(days=28) for d in days):raise ValueError('Eligible days escape audit horizon')
    exposed=[(utc(a),utc(b)) for a,b in exposed]
    def stamp(d):return datetime.combine(d,datetime.min.time(),timezone.utc)
    def blocked(d):return any(a<stamp(d+timedelta(days=1)) and b>stamp(d) for a,b in exposed)
    if len(days)<14:raise ValueError('Fourteen eligible development days unavailable')
    validation=[d for d in days[14:] if not blocked(d)][-7:]
    begins=validation[0] if validation else today
    while blocked(begins):begins+=timedelta(days=1)
    development=[d for d in days if d<begins][-14:]
    end=validation[-1]+timedelta(days=1) if len(validation)==7 else max(today,begins)+timedelta(days=7-len(validation))
    return dict(development_begins_at=stamp(development[0]),development_ends_at=stamp(development[-1]+timedelta(days=1)),
        development_windows=serialized(intervals([d.isoformat() for d in development])),
        validation_begins_at=stamp(begins),
        validation_ends_at=stamp(end))


async def ensure(conn, settings, source, auditor):
    spec=policy(settings.config_file.parent)
    if spec is None: return None
    existing=await active(conn)
    if existing: return existing
    async with conn.transaction():
        await conn.execute('SELECT pg_advisory_xact_lock(71933508)')
        await conn.execute('SELECT pg_advisory_xact_lock(71933509)')
        existing=await active(conn)
        if existing: return existing
        # SQL repeats every quality, source, exposure and cross-role check.
        row=await (await conn.execute("SELECT details,clock_timestamp() AS now FROM service_status WHERE name='collection_integrity'")).fetchone()
        if not row: return None
        eligible=(await (await conn.execute('''SELECT to_char(day,'YYYY-MM-DD') AS day
            FROM generate_series(date_trunc('day',now())-interval '28 days',date_trunc('day',now())-interval '1 day',interval '1 day') day
            WHERE research_program_day_valid(day::date,%s) ORDER BY day''',(Jsonb(row['details']),))).fetchall())
        if spec.version=='historical_oos_program_v2':
            exposures=await (await conn.execute('SELECT begins_at,ends_at FROM research_oos_exclusions')).fetchall()
        else:
            exposures=await (await conn.execute('''SELECT begins_at,ends_at FROM research_disclosure
                UNION ALL SELECT p.validation_begins_at,p.validation_ends_at FROM research_program x
                CROSS JOIN LATERAL research_effective_program(x.id) p''')).fetchall()
        try:
            selection=select([d['day'] for d in eligible],[(d['begins_at'],d['ends_at']) for d in exposures],now=row['now'],version=spec.version)
        except ValueError:
            return None
        # A timer retry after retirement must not reopen the same experiment.
        # Check both the original estimate (unique key) and its final dates.
        if spec.version=='historical_oos_program_v2' and await (await conn.execute('''
            SELECT 1 FROM research_program x JOIN research_program_end e ON e.program_id=x.id
            CROSS JOIN LATERAL research_effective_program(x.id) p
            WHERE x.development_begins_at=%s AND x.development_ends_at=%s AND
              ((x.validation_begins_at=%s AND x.validation_ends_at=%s)
               OR (p.validation_begins_at=%s AND p.validation_ends_at=%s)) LIMIT 1''',
            (selection['development_begins_at'],selection['development_ends_at'],
             selection['validation_begins_at'],selection['validation_ends_at'],
             selection['validation_begins_at'],selection['validation_ends_at']))).fetchone():
            return None
        payload=spec.model_dump(mode='json')
        if spec.version=='historical_oos_program_v2':payload['development_windows']=selection['development_windows']
        encoded=json_value(selection)
        identity=uuid.uuid5(uuid.NAMESPACE_URL,'peritus/program/'+hashlib.sha256(canonical(encoded)).hexdigest())
        await conn.execute('''INSERT INTO research_program(id,source_hash,auditor_hash,policy,policy_hash,
            development_begins_at,development_ends_at,validation_begins_at,validation_ends_at)
            VALUES(%s,%s,%s,%s,encode(sha256(convert_to(%s::jsonb::text,'UTF8')),'hex'),%s,%s,%s,%s)''',
            (identity,source,auditor,Jsonb(payload),Jsonb(payload),
             selection['development_begins_at'],selection['development_ends_at'],selection['validation_begins_at'],selection['validation_ends_at']))
        return await active(conn)


def json_value(value):
    import json
    return json.loads(json.dumps(value,default=lambda v:v.isoformat()))


async def upgrade(conn,settings,source,auditor):
    """Append a reviewed v2 plan; never rewrite an original program or trial."""
    current=await active(conn);spec=policy(settings.config_file.parent)
    if current is None or current['policy']['version']!='historical_oos_program_v1' or spec.version!='historical_oos_program_v2':return current
    row=await (await conn.execute("SELECT details,clock_timestamp() AS now FROM service_status WHERE name='collection_integrity'")).fetchone()
    eligible=await (await conn.execute("SELECT value->>'date' AS day FROM jsonb_array_elements(%s->'days') value WHERE research_program_day_valid((value->>'date')::date,%s) ORDER BY day",(Jsonb(row['details']),Jsonb(row['details'])))).fetchall()
    exposures=await (await conn.execute('SELECT begins_at,ends_at FROM research_oos_exclusions')).fetchall()
    selected=select_eligible([d['day'] for d in eligible],[(d['begins_at'],d['ends_at']) for d in exposures],now=row['now'])
    if (selected['development_begins_at'],selected['development_ends_at'])!=(current['development_begins_at'],current['development_ends_at']):
        raise ValueError('Existing work needs its original development dates')
    payload=spec.model_dump(mode='json')|{'development_windows':selected['development_windows']}
    await conn.execute('''INSERT INTO research_program_eligible_plan(program_id,source_hash,auditor_hash,policy,policy_hash,validation_begins_at)
        VALUES(%s,%s,%s,%s,encode(sha256(convert_to(%s::jsonb::text,'UTF8')),'hex'),%s)''',
        (current['id'],source,auditor,Jsonb(payload),Jsonb(payload),selected['validation_begins_at']))
    return await active(conn)


async def project(conn,config,report):
    if policy(config) is None: return None
    current=await active(conn)
    if current is None:return None
    if current['policy']['version']=='historical_oos_program_v2':
        from peritus.research.good_days import project as good_project
        from peritus.research.calendar import windows,serialized
        assigned=windows(current['policy']['development_windows'],336)
        selected={d for w in assigned for d in ((w['begins_at']+timedelta(days=n)).date().isoformat() for n in range((w['ends_at']-w['begins_at']).days))}
        subset=report|{'development_data_ready':False,'days':[d for d in report['days'] if d['date'] in selected]}
        if len(assigned)==1:
            from peritus.research.history_exception import project_near_complete
            projected=await project_near_complete(conn,(config/'research/observed_cohort_policy.json').read_bytes(),subset)
        else:projected=await good_project(conn,config,subset)
        actual=(projected.get('history_exception',{}).get('evidence_windows') if len(assigned)>1 else
            [{'begins_at':projected.get('development_begins_at'),'ends_at':projected.get('development_ends_at')}])
        if actual!=serialized(assigned):
            return report|{'development_data_ready':False,'program_id':str(current['id']),'program_blocker':'frozen_development_audit_unavailable'}
        oos=(await (await conn.execute('SELECT research_program_validation_windows(%s) AS value',(current['id'],))).fetchone())['value']
        return projected|{'days':report['days'],'program_id':str(current['id']),
            'historical_data_quality':{'version':'historical_native_eligible_days_v2','selection_rule':'latest_21_eligible_days',
                'required_snapshot_minutes_per_day':1440,'maximum_discovery_gap_seconds_per_day':864,'trading_authorized':False},
            'historical_validation':{'begins_at':current['validation_begins_at'].isoformat(),'ends_at':oos[-1]['ends_at'] if oos else None,
                'end_is_fixed':oos is not None,'required_eligible_days':7,'evidence_windows':oos,'sealed_at':current['created_at'].isoformat(),'protocol':'14_eligible_development_7_rolling_oos_3_future_shadow'}}
    from peritus.research.history_exception import project_near_complete
    original_days=report['days']
    assigned=report|dict(development_data_ready=False,development_dates=[],development_ends_at=None,
        days=[day for day in original_days if current['development_begins_at'].date().isoformat()<=day['date']<current['development_ends_at'].date().isoformat()])
    assigned=await project_near_complete(conn,(config/'research/observed_cohort_policy.json').read_bytes(),assigned)
    if assigned.get('history_exception') and report.get('history_exception',{}).get('excluded_dates'):
        assigned['history_exception']=assigned['history_exception']|{'excluded_dates':report['history_exception']['excluded_dates']}
    if (assigned.get('development_begins_at')!=current['development_begins_at'].isoformat()
        or assigned.get('development_ends_at')!=current['development_ends_at'].isoformat()):
        return report|{'development_data_ready':False,'program_id':str(current['id']),
            'program_blocker':'frozen_development_audit_unavailable'}
    from peritus.research.historical_quality import enabled,VERSION
    quality=({'historical_data_quality':{'version':VERSION,'stages':['development','validation'],
        'required_snapshot_minutes_per_day':1440,'maximum_discovery_gap_seconds_per_day':864,
        'old_frozen_results_unchanged':True,'trading_authorized':False}} if enabled(config.parent) else {})
    return assigned|quality|{'days':original_days,'program_id':str(current['id']),
        'historical_validation':{'begins_at':current['validation_begins_at'].isoformat(),
            'ends_at':current['validation_ends_at'].isoformat(),'sealed_at':current['created_at'].isoformat(),
            'protocol':'14_historical_development_7_withheld_validation_3_future_shadow'}}
