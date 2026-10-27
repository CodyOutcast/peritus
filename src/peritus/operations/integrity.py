"""Bounded private capture replay and aggregate usable-day projections.

No research catalog/export/disclosure, financial run or provider I/O. Source
audits are append-only; delivery and gap recovery are read at projection time.
"""
import asyncio
from datetime import datetime,timedelta,timezone
import hashlib
import time

from polars.exceptions import PolarsError
from peritus.data.solana import Decoder
from peritus.db import make_pool
from peritus.operations.records import issue,resolve,status
from peritus.research.dataset import extract_round
from peritus.research.files import canonical,checksum
from peritus.research.job_fence import singleton,CAPTURE_CACHE_LOCK
from peritus.operations.resources import check_resources

BATCH=60
SECONDS=60
DAYS=28


def auditor_hash(project):
    # Restrict identity to the actual native replay dependencies. Changes to
    # agents/UI/transaction diagnostics do not reset valid capture or its audit.
    paths=[project/'src/peritus/operations/integrity.py',project/'src/peritus/research/dataset.py',
        project/'src/peritus/research/files.py',project/'src/peritus/engine/amm.py',
        project/'pyproject.toml',project/'uv.lock',
        *(project/'src/peritus/data'/name for name in ('solana.py','snapshots.py','activity.py',
            'capture.py','token_extensions.py','execution.py')),
        *(project/'config/idl'/name for name in ('pump.json','pump_amm.json','pump_fees.json')),
        project/'config/execution_review.json',project/'config/token_extensions_review.json']
    return hashlib.sha256(canonical({str(p.relative_to(project)):checksum(p) for p in paths})).hexdigest()


def audit_round(root,record,decoder):
    try:
        if not record['due_at']<=record['decided_at']<record['due_at']+timedelta(minutes=1):
            raise ValueError('Invalid round clocks')
        row,_,_=extract_round(root,record,decoder)
        selected=[point for point in row['observations'] if point['selected']]
        invalid=sum(not point['valid'] or point['spot_quote'] is None for point in selected)
        unreviewed=sum(not point['controls_reviewed'] for point in selected)
        if len(selected)!=len(row['selected_pools']):raise ValueError('Missing selected observations')
        return {'outcome':'unusable' if invalid or unreviewed else 'passed','error_code':None,
            'observations':len(row['observations']),'selected_observations':len(selected),
            'invalid_selected':invalid,'unreviewed_selected':unreviewed,'missing_mark':row['marks']['state']!='valid'}
    except (OSError,EOFError,ValueError,KeyError,TypeError,ArithmeticError,RecursionError,PolarsError):
        return {'outcome':'integrity_failure','error_code':'missing_or_corrupt_evidence',
            **dict.fromkeys(('observations','selected_observations','invalid_selected','unreviewed_selected','missing_mark'))}


async def records(conn,version):
    # Oldest first makes the backlog finite and restart-safe. An unavailable
    # archived cache may be restored and retried after an hour; audited unusable
    # native observations remain unusable rather than being "repaired" by time.
    return await (await conn.execute('''SELECT s.id,s.due_at,s.decided_at,s.policy_version,s.selected_pools,
        row_to_json(r) AS raw,collection_round_identity(s.id) AS input_hash,
        coalesce((SELECT json_agg(a ORDER BY a.kind,a.id) FROM artifact a WHERE
          a.first_received=r.first_received AND a.kind IN
          ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')),'[]') AS derived
        FROM snapshot_round s JOIN artifact r ON r.id=s.id
        LEFT JOIN LATERAL(SELECT * FROM collection_audit a WHERE a.round_id=s.id AND a.auditor_hash=%s
          ORDER BY a.id DESC LIMIT 1) a ON true
        WHERE s.due_at>=date_trunc('day',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'-interval '28 days'
          AND s.due_at<date_trunc('minute',now())-interval '2 minutes'
          AND (a.id IS NULL OR a.input_hash IS DISTINCT FROM collection_round_identity(s.id)
            OR (a.outcome='integrity_failure' AND a.checked_at<now()-interval '1 hour'))
        ORDER BY s.due_at LIMIT %s''',(version,BATCH))).fetchall()


async def readiness(conn,version,now=None):
    now=now or datetime.now(timezone.utc)
    end=now.astimezone(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    begin=end-timedelta(days=DAYS)
    days=await (await conn.execute('''WITH audited AS MATERIALIZED (
        SELECT s.due_at,s.decided_at,s.policy_version,a.*,
          collection_round_identity(s.id) AS current_hash,
          NOT EXISTS(SELECT FROM artifact p JOIN artifact raw ON raw.id=s.id
          WHERE (p.id=s.id OR (p.first_received=raw.first_received AND p.kind IN
            ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')))
          AND (p.verified_remote_at IS NULL OR p.remote_key IS DISTINCT FROM 'peritus/'||p.relative_path)) AS archived
        FROM snapshot_round s LEFT JOIN LATERAL(SELECT * FROM collection_audit a
          WHERE a.round_id=s.id AND a.auditor_hash=%s ORDER BY a.id DESC LIMIT 1) a ON true
        WHERE s.due_at>=%s AND s.due_at<%s)
        SELECT (due_at AT TIME ZONE 'UTC')::date AS day,
          count(*) AS rounds,count(id) FILTER(WHERE input_hash=current_hash) AS audited,
          count(*) FILTER(WHERE outcome='passed' AND input_hash=current_hash) AS passed,
          coalesce(sum(observations),0) AS observations,coalesce(sum(selected_observations),0) AS selected_observations,
          count(*) FILTER(WHERE outcome='integrity_failure') AS integrity_failures,
          count(*) FILTER(WHERE outcome='unusable') AS unusable_rounds,
          count(*) FILTER(WHERE missing_mark) AS missing_usd_marks,
          count(DISTINCT policy_version) AS policy_count,min(policy_version) AS policy_version,
          bool_and(archived) AS archived,
          bool_and(due_at=date_trunc('minute',due_at) AND decided_at>=due_at
            AND decided_at<due_at+interval '1 minute') AS clocks_valid
        FROM audited GROUP BY 1 ORDER BY 1''',(version,begin,now))).fetchall()
    gaps=await (await conn.execute('''SELECT started_at,ended_at FROM coverage_gap
        WHERE recovered_at IS NULL AND started_at<%s AND coalesce(ended_at,%s)>%s''',
        (end,end,begin))).fetchall()
    calendar=(await (await conn.execute("SELECT to_regclass('public.validation_commitment') IS NOT NULL AND to_regclass('public.research_disclosure') IS NOT NULL AS available")).fetchone())['available']
    reserved=await (await conn.execute('''SELECT begins_at,ends_at FROM (
        SELECT c.begins_at,c.ends_at FROM validation_commitment c WHERE NOT EXISTS(
          SELECT FROM research_disclosure d WHERE d.validation_id=c.id)
        UNION ALL
        SELECT c.begins_at,c.ends_at FROM finalist_commitment c WHERE NOT EXISTS(
          SELECT FROM research_disclosure d WHERE d.commitment_id=c.id)) c
        WHERE begins_at<%s AND ends_at>%s''',(end,begin))).fetchall() if calendar else []
    by_day={row['day']:row for row in days};result=[];streak=[];best=[]
    for offset in range(DAYS):
        day=begin+timedelta(days=offset);row=by_day.get(day.date())
        problems=[]
        if not row:problems=['missing_rounds']
        else:
            if row['rounds']!=1440 or not row['clocks_valid']:problems.append('missing_or_invalid_minutes')
            if row['audited']!=row['rounds'] or row['passed']!=row['rounds']:problems.append('native_audit_incomplete_or_unusable')
            if not row['archived']:problems.append('archive_unverified')
            if row['policy_count']!=1:problems.append('mixed_capture_policy')
            if not row['observations']:problems.append('no_native_observations')
        if any(g['started_at']<day+timedelta(days=1) and (g['ended_at'] or end)>day for g in gaps):
            problems.append('unrecovered_coverage_gap')
        item={'date':day.date().isoformat(),'accepted':not problems,'blockers':problems,
            **{key:row[key] if row else 0 for key in ('rounds','audited','passed','observations',
                'selected_observations','integrity_failures','unusable_rounds','missing_usd_marks')},
            'missing_minutes':max(0,1440-(row['rounds'] if row else 0)),
            'policy_version':row['policy_version'] if row and row['policy_count']==1 else None,
            'archive_verified':bool(row and row['archived'])}
        protected=any(r['begins_at']<day+timedelta(days=1) and r['ends_at']>day for r in reserved)
        item['development_blockers']=problems+(['reserved_untouched_period'] if protected else [])+(['research_calendar_unavailable'] if not calendar else [])
        result.append(item)
        if item['accepted'] and not protected and calendar:
            if streak and streak[-1]['policy_version']!=item['policy_version']:streak=[]
            streak.append(item)
            if len(streak)>=14:best=list(streak[-14:])
        else:streak=[]
    chosen=best[-14:] if len(best)>=14 else []
    return {'scope':'audited_native_observed_cohort','auditor_hash':version,'as_of':now.isoformat(),
        'days':result,'accepted_dates':[d['date'] for d in result if d['accepted']],
        'audit_backlog':sum(d['rounds']-d['audited'] for d in days),
        'integrity_failure_rounds':sum(d['integrity_failures'] for d in days),
        'unusable_rounds':sum(d['unusable_rounds'] for d in days),
        'development_dates':[d['date'] for d in chosen],
        'development_begins_at':chosen[0]['date']+'T00:00:00+00:00' if chosen else None,
        'development_ends_at':(datetime.fromisoformat(chosen[-1]['date'])+timedelta(days=1)).replace(tzinfo=timezone.utc).isoformat() if chosen else None,
        'development_data_ready':bool(chosen),'research_enabled':False,'trading_authorized':False,
        'limitations':['Observed cohort only; not complete chain history or executable financial evidence.',
            'Research requires separate engineering/operational gates and deliberate operator enablement.',
            'USD mark absence is recorded without invalidating native SOL continuity.']}


async def inspect(settings):
    version=auditor_hash(settings.config_file.parent.parent)
    checked=0;deadline=time.monotonic()+SECONDS
    async with singleton(settings.database_dsn,key=CAPTURE_CACHE_LOCK) as guard:
        if guard is None:return {'state':'busy','trading_authorized':False}
        async with make_pool(settings.database_dsn) as pool:
            await pool.wait(timeout=5)
            try:
                check_resources(settings)
                decoder=Decoder(settings.config_file.parent)
                for record in await records(guard.connection,version):
                    if time.monotonic()>=deadline:break
                    check_resources(settings);await guard.check()
                    result=await asyncio.to_thread(audit_round,settings.data_dir,record,decoder)
                    await guard.execute('''INSERT INTO collection_audit(round_id,auditor_hash,input_hash,
                        outcome,error_code,observations,selected_observations,invalid_selected,unreviewed_selected,missing_mark)
                        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                        (record['id'],version,record['input_hash'],*(result[k] for k in ('outcome','error_code',
                            'observations','selected_observations','invalid_selected','unreviewed_selected','missing_mark'))))
                    checked+=1
                async with pool.connection() as conn:
                    report=await readiness(conn,version)
                report['checked_this_run']=checked
                if report['integrity_failure_rounds'] or report['unusable_rounds']:
                    await issue(pool,'collection_integrity','Native collection evidence needs attention.',
                        'Inspect private audit records and restore missing original archives; never substitute current state or discard failed observations.')
                else:await resolve(pool,'collection_integrity')
                await resolve(pool,'collection_integrity_task')
                await status(pool,'collection_integrity','ready' if report['development_data_ready'] else 'waiting',
                    'Native integrity and actual UTC coverage audited; research requires separate manual enablement.',report)
                return report
            except Exception:
                await issue(pool,'collection_integrity_task','Scheduled native integrity checks could not finish.',
                    'Inspect supervised task health, resources and retained original evidence. Readiness remains unavailable until checks succeed.')
                await status(pool,'collection_integrity','unavailable','Native integrity/readiness checks could not finish.',
                    {'development_data_ready':False,'research_enabled':False,'trading_authorized':False})
                raise
