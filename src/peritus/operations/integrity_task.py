"""Supervise unchanged native replay on bounded, separate database sessions.

The original integrity module remains part of the native auditor identity. This
runner changes scheduling only: original audit functions still own every hash,
replay result and accepted-date decision. Research source approval separately
binds this orchestration code before any future research enablement.
"""
import asyncio
from datetime import datetime, timedelta, timezone
import time

from psycopg.types.json import Jsonb

from peritus.data.solana import Decoder
from peritus.db import make_pool
from peritus.operations import integrity
from peritus.operations.records import issue,resolve,status
from peritus.operations.resources import check_resources
from peritus.research import job_fence

# Whole-window catalog reads grow with the fixed 28-day audit horizon. Keep them
# off the ownership connection, whose two-second probes must remain responsive.
async def read(pool,function,*args):
    async with pool.connection() as conn:
        await conn.execute('SET TRANSACTION READ ONLY')
        # The 28-day readiness aggregate revisits every round and archive.
        # Keep the larger window local to its read-only transaction.
        if function is integrity.readiness:
            await conn.execute("SET LOCAL statement_timeout='60s'")
        else:
            await conn.execute("SET LOCAL statement_timeout='30s'")
        return await function(conn,*args)


async def records_legacy(conn,version):
    """Select cached originals before the batch limit, without auditing eviction.

    Archive-only rounds remain unaudited until exact hydration. A missing or
    corrupt file advertised as local still reaches the unchanged native auditor.
    Preserve the historical selector and its native source identity.
    """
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
          AND NOT EXISTS(SELECT FROM artifact p WHERE (p.id=s.id OR (p.first_received=r.first_received
            AND p.kind IN ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')))
            AND p.local_pruned_at IS NOT NULL)
        ORDER BY s.due_at LIMIT %s''',(version,integrity.BATCH))).fetchall()


async def records(conn,version):
    """Filter exact native identities before visiting the original raw rows.

    The bounded SQL projection returns original hashes with dirty/unguarded
    entries computed exactly. Local-prune and retry rules are unchanged.
    The native replay, audit insertion guard and readiness remain original.
    """
    available=(await (await conn.execute("""SELECT
        to_regprocedure('public.native_round_identity_window_v1(timestamptz,timestamptz)')
        IS NOT NULL AS available""")).fetchone())['available']
    if not available:
        return await records_legacy(conn,version)
    return await (await conn.execute('''WITH candidates AS MATERIALIZED (
        SELECT i.round_id AS id,i.due_at,i.input_hash
        FROM native_round_identity_window_v1(
          date_trunc('day',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'-interval '28 days',
          date_trunc('minute',now())-interval '2 minutes') i
        LEFT JOIN LATERAL(SELECT id,input_hash,outcome,checked_at FROM collection_audit a
          WHERE a.round_id=i.round_id AND a.auditor_hash=%s ORDER BY a.id DESC LIMIT 1) a ON true
        WHERE a.id IS NULL OR a.input_hash IS DISTINCT FROM i.input_hash
          OR (a.outcome='integrity_failure' AND a.checked_at<now()-interval '1 hour')
      ), eligible AS MATERIALIZED (
        SELECT c.id,c.due_at,c.input_hash FROM candidates c JOIN artifact r ON r.id=c.id
        WHERE NOT EXISTS(SELECT FROM artifact p WHERE (p.id=c.id OR (p.first_received=r.first_received
          AND p.kind IN ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')))
          AND p.local_pruned_at IS NOT NULL)
        ORDER BY c.due_at LIMIT %s
      )
      SELECT s.id,s.due_at,s.decided_at,s.policy_version,s.selected_pools,
        row_to_json(r) AS raw,e.input_hash,
        coalesce((SELECT json_agg(a ORDER BY a.kind,a.id) FROM artifact a WHERE
          a.first_received=r.first_received AND a.kind IN
          ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')),'[]') AS derived
      FROM eligible e JOIN snapshot_round s ON s.id=e.id JOIN artifact r ON r.id=e.id
      ORDER BY e.due_at''',(version,integrity.BATCH))).fetchall()


async def day_quality(conn, report):
    """Display all 28 days using the existing SQL quality gate; grant no admission."""
    end=datetime.fromisoformat(report['as_of']).astimezone(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    rows=await (await conn.execute('''SELECT day::date::text AS date,
        research_program_day_valid(day::date,%s) AS eligible,
        coalesce((SELECT sum(extract(epoch FROM upper(r)-lower(r))) FROM (
          SELECT unnest(range_agg(tstzrange(greatest(g.started_at,day),least(g.ended_at,day+interval '1 day'),'[)'))) r
          FROM coverage_gap g WHERE g.recovered_at IS NULL AND g.source='pumpportal' AND g.pool IS NULL
            AND g.ended_at>=g.started_at AND g.started_at<day+interval '1 day' AND g.ended_at>day) unioned),0) AS discovery_gap_seconds,
        (SELECT count(*) FROM coverage_gap g WHERE g.recovered_at IS NULL
          AND g.started_at<day+interval '1 day' AND coalesce(g.ended_at,day+interval '1 day')>day
          AND (g.source<>'pumpportal' OR g.pool IS NOT NULL OR g.ended_at IS NULL OR g.ended_at<g.started_at)) AS unknown_or_unsupported_gaps
        FROM generate_series(%s::timestamptz,%s::timestamptz,interval '1 day') day ORDER BY day''',
        (Jsonb(report),end-timedelta(days=28),end-timedelta(days=1)))).fetchall()
    days={d['date']:d for d in report['days']}
    result=[]
    for row in rows:
        value=dict(row);value['discovery_gap_seconds']=float(value['discovery_gap_seconds'])
        reasons=set(days.get(value['date'],{}).get('development_blockers',['missing_rounds']))-{
            'unrecovered_coverage_gap','reserved_untouched_period'}
        if value['unknown_or_unsupported_gaps']:reasons.add('unsupported_or_open_gap')
        if value['discovery_gap_seconds']>864:reasons.add('discovery_loss_exceeds_one_percent')
        if not value['eligible'] and not reasons:reasons.add('native_snapshot_or_archive_incomplete')
        value['reasons']=sorted(reasons) if not value['eligible'] else []
        result.append(value)
    return result


async def inspect(settings):
    version=integrity.auditor_hash(settings.config_file.parent.parent)
    checked=0;deadline=time.monotonic()+integrity.SECONDS
    # Older collection installations share the original serial fence. Current
    # deployments retain the independent audit/cache fence and eviction order.
    key=getattr(job_fence,'CAPTURE_CACHE_LOCK',job_fence.LOCK)
    async with job_fence.singleton(settings.database_dsn,key=key) as guard:
        if guard is None:return {'state':'busy','trading_authorized':False}
        async with make_pool(settings.database_dsn) as pool:
            await pool.wait(timeout=5)
            try:
                check_resources(settings)
                decoder=Decoder(settings.config_file.parent)
                available=await read(pool,records,version)
                for record in available:
                    if time.monotonic()>=deadline:break
                    check_resources(settings);await guard.check()
                    result=await asyncio.to_thread(integrity.audit_round,settings.data_dir,record,decoder)
                    await guard.execute('''INSERT INTO collection_audit(round_id,auditor_hash,input_hash,
                        outcome,error_code,observations,selected_observations,invalid_selected,unreviewed_selected,missing_mark)
                        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                        (record['id'],version,record['input_hash'],*(result[k] for k in ('outcome','error_code',
                            'observations','selected_observations','invalid_selected','unreviewed_selected','missing_mark'))))
                    checked+=1
                report=await read(pool,integrity.readiness,version)
                report['historical_day_quality']=await read(pool,day_quality,report)
                from peritus.research.history_exception import project
                report=await read(pool,project,settings.config_file.parent,report)
                from peritus.research.program import project as program_project
                program_report=await read(pool,program_project,settings.config_file.parent,report)
                if program_report is not None:report=program_report
                await guard.check()
                report['checked_this_run']=checked
                report['task_version']='native_integrity_supervision_v2'
                if report['integrity_failure_rounds'] or report['unusable_rounds']:
                    await issue(pool,'collection_integrity','Native collection evidence needs attention.',
                        'Inspect private audit records and restore missing original archives; never substitute current state or discard failed observations.')
                else:await resolve(pool,'collection_integrity')
                await resolve(pool,'collection_integrity_task')
                summary=('Exploratory recent window is eligible under the rolling near-complete discovery policy; original gaps and qualification gates remain.'
                    if report.get('history_exception',{}).get('version') in ('near_complete_discovery_v2','audited_good_days_v3') else
                    'Exploratory historical window is eligible under the recorded discovery-gap exception; '
                    'research still requires calendar, source and operational admission.' if report.get('history_exception') else
                    'Native integrity and actual UTC coverage audited; research requires separate manual enablement.')
                await status(pool,'collection_integrity','ready' if report['development_data_ready'] else 'waiting',
                    summary,report)
                return report
            except Exception:
                await issue(pool,'collection_integrity_task','Scheduled native integrity checks could not finish.',
                    'Inspect supervised task health, resources and retained original evidence. Readiness remains unavailable until checks succeed.')
                await status(pool,'collection_integrity','unavailable','Native integrity/readiness checks could not finish.',
                    {'development_data_ready':False,'research_enabled':False,'trading_authorized':False})
                raise
