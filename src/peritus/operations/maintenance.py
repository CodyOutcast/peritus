"""Bounded retention of disposable data. Permanent research facts are not deleted."""
import asyncio
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import shutil
import uuid

from psycopg.types.json import Jsonb

from peritus.db import make_pool
from peritus.operations.records import activity,status,issue,resolve
from peritus.research.files import checksum
from peritus.research.policy import load_policy
from peritus.research.registry import library,seed_history
from peritus.research.selection import choose


def remove_cached(root,relative,expected,expected_size,now,allowed_roots):
    """Never follow a symlink, prune open receipts, or remove a corrupt copy."""
    root=Path(root).resolve();path=root/relative
    if path.is_symlink() or not any(path.resolve().is_relative_to(root/name) for name in allowed_roots):
        raise ValueError('Cache path escapes its assigned data tree')
    for parent in path.parents:
        if parent==root:break
        if parent.is_symlink():raise ValueError('Cache parent is a symlink')
    if path.suffix not in ('.gz','.parquet'):raise ValueError('Unsupported cached file type')
    if not path.exists():return True
    if not path.is_file():raise ValueError('Cache entry is not a regular file')
    if path.stat().st_mtime>=(now-timedelta(days=1)).timestamp():return False  # recently hydrated pin
    if relative.startswith('raw/') and path.with_suffix('').with_suffix('.open').exists():return False
    if path.stat().st_size!=expected_size or checksum(path)!=expected:raise ValueError('Cache checksum failed; evidence retained')
    path.unlink()
    descriptor=os.open(path.parent,os.O_DIRECTORY)
    try:os.fsync(descriptor)
    finally:os.close(descriptor)
    return True


async def market_cache(pool,settings,now=None):
    now=now or datetime.now(timezone.utc);p=settings.policy['storage']
    async with pool.connection() as guard:
        lock=await (await guard.execute('SELECT pg_try_advisory_lock(71933506) AS locked')).fetchone();await guard.commit()
        if not lock['locked']:return {'skipped':'research_active'}
        try:
            cursor=await (await guard.execute("SELECT updated_at FROM provider_cursor WHERE source='market_cache_retention'")).fetchone();await guard.commit()
            if cursor and now-cursor['updated_at']<timedelta(hours=1):return {'skipped':'checked_this_hour'}
            row=await (await guard.execute('SELECT coalesce(sum(byte_size),0) AS bytes FROM artifact WHERE local_pruned_at IS NULL')).fetchone();await guard.commit()
            pressure=(row['bytes']>p['local_cache_target_bytes'] or
                shutil.disk_usage(settings.data_dir).free<settings.policy['collection']['local_disk_floor_bytes']*1.5)
            days=p['minimum_market_cache_days'] if pressure else p['local_cache_days']
            rows=await (await guard.execute('''SELECT * FROM artifact WHERE verified_remote_at IS NOT NULL
                AND remote_key IS NOT NULL AND local_pruned_at IS NULL AND last_received<%s
                ORDER BY last_received LIMIT %s''',(now-timedelta(days=days),p['prune_batch_files']))).fetchall();await guard.commit()
            removed=0;size=0
            for row in rows:
                if await asyncio.to_thread(remove_cached,settings.data_dir,row['relative_path'],row['sha256'],row['byte_size'],now,('raw','normalized')):
                    await guard.execute('UPDATE artifact SET local_pruned_at=%s WHERE id=%s',(now,row['id']));await guard.commit()
                    removed+=1;size+=row['byte_size']
            result={'files_evicted':removed,'bytes_evicted':size,'cache_days':days,'pressure':pressure}
            await guard.execute('''INSERT INTO provider_cursor(source,updated_at,details) VALUES('market_cache_retention',%s,%s)
                ON CONFLICT(source) DO UPDATE SET updated_at=excluded.updated_at,details=excluded.details''',(now,Jsonb(result)))
            await guard.commit()
            return result
        finally:
            await guard.execute('SELECT pg_advisory_unlock(71933506)');await guard.commit()


async def expire_activity(conn,settings,now):
    p=settings.policy['storage']
    row=await (await conn.execute('''WITH expired AS (
        SELECT l.id FROM activity_log l LEFT JOIN issue i ON i.code=l.issue_code
        WHERE l.created_at < %s-(CASE l.importance WHEN 'activity' THEN %s WHEN 'routine' THEN %s ELSE %s END)*interval '1 day'
          AND (l.issue_code IS NULL OR (i.resolved_at IS NOT NULL AND i.resolved_at<%s-
            (CASE l.importance WHEN 'activity' THEN %s WHEN 'routine' THEN %s ELSE %s END)*interval '1 day'))
        ORDER BY l.created_at LIMIT 10000)
        DELETE FROM activity_log WHERE id IN(SELECT id FROM expired) RETURNING id''',
        (now,p['activity_days'],p['routine_log_days'],p['error_log_days'],now,p['activity_days'],p['routine_log_days'],p['error_log_days']))).fetchall()
    return len(row)


async def research_cache(conn,settings,now):
    p=settings.policy['storage'];removed=0
    rows=await (await conn.execute('''SELECT a.* FROM research_artifact a JOIN research_run r ON r.id=a.run_id
        WHERE r.state='completed' AND r.finished_at<%s AND a.verified_remote_at IS NOT NULL
        AND a.remote_key IS NOT NULL AND a.local_pruned_at IS NULL
        AND a.name IN ('rounds.jsonl.gz','decisions.jsonl.gz') ORDER BY r.finished_at LIMIT %s''',
        (now-timedelta(days=p['local_cache_days']),p['prune_batch_files']))).fetchall()
    for row in rows:
        if await asyncio.to_thread(remove_cached,settings.data_dir,row['relative_path'],row['sha256'],row['byte_size'],now,('research/runs',)):
            await conn.execute('UPDATE research_artifact SET local_pruned_at=%s WHERE run_id=%s AND name=%s',(now,row['run_id'],row['name']))
            removed+=1
    # Failed bulk scratch is disposable. Keep its config/source/manifest and DB
    # failure record; never delete an unarchived accepted result or raw source.
    failed=await (await conn.execute("SELECT id,relative_path FROM research_run WHERE state='technical_failure' AND finished_at<%s LIMIT 100",
        (now-timedelta(days=p['failed_scratch_days']),))).fetchall()
    for row in failed:
        directory=settings.data_dir/row['relative_path']
        if directory.is_symlink() or not directory.resolve().is_relative_to((settings.data_dir/'research/runs').resolve()):raise ValueError('Failed run escapes research root')
        manifest=directory/'input/manifest.json'
        if not manifest.is_file():continue
        data=json.loads(manifest.read_text())
        if data.get('acceptance',{}).get('unverified_remote_artifacts',1)!=0:continue
        for relative in ('input/rounds.jsonl.gz','output/decisions.jsonl.gz'):
            path=directory/relative
            if path.is_symlink() or not path.resolve().is_relative_to(directory.resolve()):raise ValueError('Failed scratch escapes run')
            if path.is_file():path.unlink();removed+=1
    for directory in (settings.data_dir/'research').glob('.staging-*'):
        if directory.is_symlink() or directory.stat().st_mtime>=(now-timedelta(days=p['failed_scratch_days'])).timestamp():continue
        for relative in ('input/rounds.jsonl.gz','output/decisions.jsonl.gz'):
            path=directory/relative
            if path.is_symlink() or not path.resolve().is_relative_to(directory.resolve()):raise ValueError('Staging scratch escapes directory')
            if path.is_file():path.unlink();removed+=1
    from peritus.operations.job_archive import prune as prune_jobs
    return removed+await prune_jobs(conn,settings,now)


async def evaluation_cache(conn,settings,now):
    """Evict released bulk copies only after the entire packet is archived.

    Caller holds the research singleton. Unreleased/partly delivered assignments
    remain pinned, including all failed attempts: retries must use frozen inputs.
    """
    from peritus.operations.evaluation_cache import BULK,INPUTS,cache_path,verify_copy
    p=settings.policy['storage'];removed=0
    runs=await (await conn.execute('''SELECT r.id,r.relative_path,r.inputs,t.ordinal,t.outputs FROM evaluation_release p
        JOIN evaluation_run r ON r.id=p.run_id JOIN evaluation_attempt t ON t.id=p.attempt_id
        WHERE p.published_at<%s AND (SELECT count(*) FROM evaluation_artifact a WHERE a.run_id=r.id)=8
          AND NOT EXISTS(SELECT FROM evaluation_artifact a WHERE a.run_id=r.id AND
              (a.verified_remote_at IS NULL OR a.remote_key IS DISTINCT FROM 'peritus/research/objects/'||a.sha256))
          AND EXISTS(SELECT FROM evaluation_artifact a WHERE a.run_id=r.id
              AND a.name IN ('rounds.jsonl.gz','decisions.jsonl.gz')
              AND (a.local_pruned_at IS NULL OR a.private_pruned_at IS NULL))
        ORDER BY p.published_at LIMIT %s''',
        (now-timedelta(days=p['local_cache_days']),max(1,p['prune_batch_files']//4)))).fetchall()
    for run in runs:
        artifacts=await (await conn.execute('SELECT * FROM evaluation_artifact WHERE run_id=%s',(run['id'],))).fetchall()
        expected=run['inputs']|run['outputs'];copies=[]
        if set(a['name'] for a in artifacts)!=set(expected):raise ValueError('Incomplete released evaluation packet')
        if run['relative_path']!=f"evaluation/runs/{run['id']}":raise ValueError('Private evaluation base is invalid')
        for artifact in artifacts:
            name=artifact['name'];public=f"research/evaluations/{run['id']}/{name}"
            if artifact['relative_path']!=public or any(artifact[k]!=expected[name][k] for k in ('sha256','byte_size')):
                raise ValueError('Released artifact metadata changed')
            cache_path(settings.data_dir,public,('research/evaluations',))
            # Keep small evidence locally. A missing small file needs explicit
            # hydration, and corrupt evidence must not cause other copies to go.
            if name not in BULK:verify_copy(settings.data_dir,public,artifact,('research/evaluations',))
            else:
                private=run['relative_path']+('/input/' if name in INPUTS else f"/attempts/{run['ordinal']}/output/")+name
                for relative,column,allowed in ((public,'local_pruned_at',('research/evaluations',)),
                    (private,'private_pruned_at',('evaluation/runs',))):
                    # Verify every extant bulk copy before deleting any of this
                    # packet. Missing files reconcile a crash after unlink.
                    candidate=cache_path(settings.data_dir,relative,allowed)
                    if candidate.exists():verify_copy(settings.data_dir,relative,artifact,allowed)
                    if artifact[column] is None:copies.append((relative,column,allowed,artifact))
        for relative,column,allowed,artifact in copies:
            if removed>=p['prune_batch_files']:return removed
            if await asyncio.to_thread(remove_cached,settings.data_dir,relative,artifact['sha256'],artifact['byte_size'],now,allowed):
                # Column names are fixed literals from the tuple above.
                await conn.execute(f'UPDATE evaluation_artifact SET {column}=%s WHERE run_id=%s AND name=%s',
                    (now,run['id'],artifact['name']))
                removed+=1
    return removed


async def maintain(settings):
    now=datetime.now(timezone.utc);policy=load_policy(settings.config_file.parent)
    async with make_pool(settings.database_dsn) as pool:
        await pool.wait(timeout=5)
        async with pool.connection() as guard:
            lock=await (await guard.execute('SELECT pg_try_advisory_lock(71933506) AS locked')).fetchone();await guard.commit()
            if not lock['locked']:return {'skipped':'research_active'}
            try:
                async with pool.connection() as conn:
                    expired=await expire_activity(conn,settings,now)
                    evicted=await research_cache(conn,settings,now)
                    evicted+=await evaluation_cache(conn,settings,now)
                    if settings.policy.get('operations',{}).get('profile','collection_only')!='manual_research':
                        await activity(conn,'routine','maintenance','Collection-only bounded retention completed.',
                            {'activity_expired':expired,'bulk_cache_evicted':evicted})
                        await resolve(pool,'maintenance_failure')
                        return {'scope':'collection_only','activity_expired':expired,'bulk_cache_evicted':evicted,
                            'trading_authorized':False}
                    await seed_history(conn,settings)
                    candidates=await library(conn)
                    totals=await (await conn.execute('''SELECT (SELECT count(*) FROM alpha_idea) AS ideas,
                        (SELECT count(*) FROM strategy_variant) AS variants''')).fetchone()
                    # Sealed qualification does not exist yet. Development
                    # screens and simulated books never enter the ready queue.
                    decision=choose([],None,now,policy)
                    week=(now-timedelta(days=now.weekday())).date()
                    summary={'scope':'research_only','counts':totals,'eligible':0,
                        'decision':decision,'trading_authorized':False,
                        'next_step':'Accepted history, comparable net benchmarks, calibrated execution/shadow evidence and financial qualification remain required.',
                        'retest_due':[str(v['id']) for v in candidates if not v['legacy'] and
                            (not v['finished_at'] or now-v['finished_at']>timedelta(hours=policy.retest_interval_hours))]}
                    await conn.execute('''INSERT INTO strategy_review(week_start,policy_hash,summary) VALUES(%s,%s,%s)
                        ON CONFLICT(week_start) DO NOTHING''',(week,policy.digest,Jsonb(summary)))
                    await activity(conn,'routine','maintenance','Retention and strategy-library review completed.',
                        {'activity_expired':expired,'bulk_cache_evicted':evicted,'eligible':0})
                await resolve(pool,'maintenance_failure')
                await status(pool,'strategy_library','research_only',
                    f"{totals['ideas']} permanent ideas; {totals['variants']} immutable variants. No qualified strategy or funded activation.",summary)
                return {'activity_expired':expired,'bulk_cache_evicted':evicted,**summary}
            except Exception as exc:
                await issue(pool,'maintenance_failure','Research maintenance needs attention',
                    'Permanent ideas and evidence are retained. Inspect bounded retention/review task. Error type: '+type(exc).__name__)
                raise
