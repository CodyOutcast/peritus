"""Actual UTC evidence intervals shared by registration, exports and replay.

Calendar v1 remains a historical reader. Current batches commit seven full future
validation days after development; a gap is never compressed or disclosed by a
calibration export. No interval or proposal grants research/trading authority.
"""
from datetime import datetime,timedelta,timezone


def utc(value):
    value=datetime.fromisoformat(value) if isinstance(value,str) else value
    if value.tzinfo is None:raise ValueError('Naive calendar clock')
    return value.astimezone(timezone.utc)


def future_window(after,days):
    if days not in (7,3):raise ValueError('Unsupported future evidence duration')
    after=utc(after)
    begin=after.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)
    return {'begins_at':begin,'ends_at':begin+timedelta(days=days)}


def windows(values,hours=None):
    if not isinstance(values,list) or not 1<=len(values)<=15:raise ValueError('One to fifteen evidence intervals required')
    result=[]
    for item in values:
        if set(item)!={'begins_at','ends_at'}:raise ValueError('Unknown interval field')
        begin,end=utc(item['begins_at']),utc(item['ends_at'])
        if end<=begin or (result and begin<result[-1]['ends_at']):raise ValueError('Overlapping or reversed evidence intervals')
        result.append({'begins_at':begin,'ends_at':end})
    if hours is not None and sum((w['ends_at']-w['begins_at']).total_seconds() for w in result)!=hours*3600:
        raise ValueError('Evidence duration differs from observed hours')
    return result


def serialized(values):
    return [{key:utc(value).isoformat() for key,value in item.items()} for item in windows(values)]


async def batch_windows(conn,batch_id,period):
    from psycopg.errors import NoDataFound,RaiseException
    try:row=await (await conn.execute('''SELECT research_evidence_windows(%s,%s) AS windows,
        (SELECT program_id IS NOT NULL FROM research_batch WHERE id=%s) AS program''',(batch_id,period,batch_id))).fetchone()
    except (NoDataFound,RaiseException):raise ValueError('Calibration requires released passing actual validation evidence') from None
    return windows(row['windows'],336 if period=='development' or row['program'] else 504)


async def development_batches(conn,window,health,policy_hash):
    """Exact ordered days, policy and program for reuse, hints and reservations."""
    from psycopg.types.json import Jsonb
    data=health['data']
    begin,end=window['begins_at'],window['ends_at']
    if begin==utc(data['development_begins_at']):
        dates=data.get('development_dates')
    else:
        # Only a continuous historical round can be inferred from its bounds.
        dates=[(begin+timedelta(days=i)).date().isoformat() for i in range(14)] if end-begin==timedelta(days=14) else None
    if not dates or len(dates)!=14:return []
    rows=await (await conn.execute("""SELECT b.id FROM research_batch b
        WHERE b.starts_at=%s AND b.development_end=%s AND b.policy_hash=%s
          AND b.program_id IS NOT DISTINCT FROM %s AND b.calendar_version='prospective_v2'
          AND research_windows_dates(coalesce(b.development_windows,
            jsonb_build_array(jsonb_build_object('begins_at',b.starts_at,'ends_at',b.development_end))))=%s""",
        (begin,end,policy_hash,data.get('program_id'),Jsonb(dates)))).fetchall()
    return [row['id'] for row in rows]


def entry_cutoff(end,spec):
    return utc(end)-timedelta(minutes=spec.horizon_minutes,
        seconds=max(spec.entry_delay_seconds,30)+getattr(spec,'order_timeout_seconds',0)+
            max(getattr(spec,'exit_delay_seconds',0),30)+2*spec.endpoint_tolerance_seconds)


def round_window(row):
    if 'evidence_window' not in row:return None
    value=windows([row['evidence_window']])[0]
    if not value['begins_at']<=utc(row['due_at'])<=utc(row['available_at'])<value['ends_at']:
        raise ValueError('Observation escapes its evidence interval')
    return value['begins_at'],value['ends_at']
