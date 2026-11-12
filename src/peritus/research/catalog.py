"""Bounded metadata reads for current jobs; native replay stays source-bound.

The historical dataset catalog remains readable. This orchestration uses its
same fields, clocks, disclosure fence and membership hash, trimming each fetched
batch before retaining rows rather than materializing full artifact SQL records.
"""
from datetime import datetime,timedelta,timezone
import hashlib
import uuid

from peritus.research.files import canonical
from peritus.research.finalists import window_lock,disclose


async def read_records(conn,start,last,cutoff,*,compact=False):
    rows=[]
    async with conn.cursor(name='peritus_catalog_'+uuid.uuid4().hex) as cursor:
        cursor.itersize=128
        await cursor.execute('''SELECT s.id,s.due_at,s.decided_at,s.policy_version,s.selected_pools,
            row_to_json(r) AS raw,coalesce(json_agg(a ORDER BY a.kind) FILTER(WHERE a.id IS NOT NULL),'[]') AS derived
            FROM snapshot_round s JOIN artifact r ON r.id=s.id LEFT JOIN artifact a
            ON a.first_received=r.first_received AND a.kind IN ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')
            WHERE s.due_at BETWEEN %s AND %s AND s.decided_at<=%s
            GROUP BY s.id,r.id ORDER BY s.due_at''',(start,last,cutoff))
        async for row in cursor:
            for source in [row['raw'],*row['derived']]:
                source['id']=str(source['id'])
                for key in list(source):
                    if key not in ('id','kind','relative_path','sha256','byte_size','row_count','remote_key','verified_remote_at'):
                        source.pop(key)
                source['remote_verified']=source.pop('verified_remote_at') is not None
            if compact:row['selected_pools_sha256']=hashlib.sha256(canonical(row.pop('selected_pools'))).hexdigest()
            rows.append(row)
    return rows


async def _window(pool,hours,now,period_start,period_end,*,compact=False):
    cutoff=(now or datetime.now(timezone.utc))-timedelta(minutes=2)
    bounded=period_start is not None or period_end is not None
    if bounded and (period_start is None or period_end is None or period_start.tzinfo is None or period_end.tzinfo is None
        or period_end<=period_start or period_end-period_start!=timedelta(hours=hours)
        or period_end>cutoff):raise ValueError('Invalid or unsettled fixed development window')
    if bounded:cutoff=min(cutoff,period_end-timedelta(microseconds=1))
    async with pool.connection() as conn:
        async with window_lock(conn):
            async with conn.transaction():
                last=await (await conn.execute('SELECT max(due_at) AS last FROM snapshot_round WHERE decided_at<=%s AND (%s::timestamptz IS NULL OR due_at<%s)',(cutoff,period_end,period_end))).fetchone()
                if last['last'] is None:raise ValueError('No closed snapshot history is available')
                start=period_start if bounded else last['last']-timedelta(hours=hours)
                await disclose(conn,start,period_end if bounded else max(cutoff,last['last'])+timedelta(microseconds=1))
            async with conn.transaction():
                await conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                rows=await read_records(conn,start,last['last'],cutoff,compact=compact)
                gaps=await (await conn.execute('''SELECT source,pool,started_at,ended_at,reason FROM coverage_gap
                    WHERE started_at<=%s AND coalesce(ended_at,%s)>=%s AND recovered_at IS NULL
                    ORDER BY started_at''',(cutoff,cutoff,start))).fetchall()
    return rows,[{k:(v.isoformat() if isinstance(v,datetime) else v) for k,v in gap.items()} for gap in gaps]


async def catalog(pool,hours,now=None,*,period_start=None,period_end=None,evidence_windows=None):
    if not 1<=hours<=504:raise ValueError('Dataset window must be between one hour and twenty-one days')
    if evidence_windows is None:return await _window(pool,hours,now,period_start,period_end)
    from peritus.research.calendar import windows
    assigned=windows(evidence_windows,hours)
    cutoff=(now or datetime.now(timezone.utc))-timedelta(minutes=2)
    if period_start is not None or period_end is not None or any(w['ends_at']>cutoff for w in assigned):
        raise ValueError('Invalid or unsettled actual evidence intervals')
    result=[];gaps=[]
    for window in assigned:
        rows,missing=await _window(pool,int((window['ends_at']-window['begins_at']).total_seconds()/3600),
            now,window['begins_at'],window['ends_at'],compact=True)
        result.extend(rows)
        for gap in missing:
            if gap not in gaps:gaps.append(gap)
    return result,gaps
