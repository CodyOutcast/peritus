import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
import random
import shutil
import time
from pathlib import Path

import websockets
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from peritus.data.segments import Segments, register
from peritus.data.discovery_connection import failure as connection_failure
from peritus.db import make_pool
from peritus.operations.records import issue, resolve, status
from peritus.settings import get_settings

logger = logging.getLogger("peritus.collector")


async def collect(settings=None):
    settings = settings or get_settings()
    policy = settings.policy["collection"]
    pool = make_pool(settings.database_dsn)
    await pool.open()
    await pool.wait(timeout=5)
    segments = Segments(settings.data_dir, policy["segment_max_bytes"])
    backoff = 1
    gap_id = None
    discovery_failures = 0
    disconnected_at = None
    background_tasks = []

    def check_background():
        for task in background_tasks:
            if task.done():
                task.result()
                raise DatabaseError('A collector background task stopped')

    async def seal():
        manifest = await asyncio.to_thread(segments.seal)
        if manifest:
            await register(pool, settings.data_dir, manifest)

    try:
        # Prevent a manual second collector from opening a duplicate provider stream.
        async with pool.connection() as guard:
            row = await (await guard.execute("SELECT pg_try_advisory_lock(71933503) AS acquired")).fetchone()
            await guard.commit()
            if not row["acquired"]:
                raise RuntimeError("A collector already owns this stream")
            for manifest in await asyncio.to_thread(segments.recover):
                await register(pool, settings.data_dir, manifest)
            if not settings.helius_api_key.get_secret_value():
                await resolve(pool, "chain_verification_pending")
                await issue(pool, "chain_verification_missing", "On-chain graduation validation is not configured",
                            "Add HELIUS_API_KEY to the private bootstrap configuration and refresh collector credentials. Discovery remains provisional.")
            else:
                await resolve(pool, "chain_verification_missing")
                from peritus.data.verification import verify_migrations
                from peritus.data.snapshots import snapshot_loop
                from peritus.data.reconciliation import reconciliation_loop
                background_tasks.append(asyncio.create_task(verify_migrations(settings,pool)))
                background_tasks.append(asyncio.create_task(snapshot_loop(settings,pool)))
                background_tasks.append(asyncio.create_task(reconciliation_loop(settings,pool)))
            if settings.missing_cos:
                await resolve(pool, "cos_verification_pending")
                await issue(pool, "cos_unconfigured", "Off-host archive verification is blocked",
                            "Configure " + ", ".join(settings.missing_cos) + ". Local segments are retained; research and funding remain unavailable.")
            elif not Path("/etc/peritus/cos-ready").exists():
                await resolve(pool, "cos_unconfigured")
                await issue(pool, "cos_verification_pending", "COS credentials are present but unverified",
                            "Run local provisioning to pass the encrypted upload/read-back/delete check before enabling archival.")
            else:
                await resolve(pool, "cos_unconfigured")
                await resolve(pool, "cos_verification_pending")
            async with pool.connection() as conn:
                previous = await (await conn.execute("SELECT updated_at FROM service_status WHERE name='collector'")).fetchone()
                if previous:
                    await conn.execute("""INSERT INTO coverage_gap(source,started_at,ended_at,reason)
                        VALUES('pumpportal',%s,now(),'collector_restart; independent reconciliation required')""", (previous["updated_at"],))
            while True:
                check_background()
                try:
                    if shutil.disk_usage(settings.data_dir).free < policy["local_disk_floor_bytes"]:
                        await issue(pool, "disk_pressure", "Collection paused to preserve local evidence", "Restore at least 10 GiB free disk before collection resumes.", "critical")
                        await status(pool, "collector", "paused", "Low disk space; no local evidence is being pruned.")
                        await asyncio.sleep(30)
                        continue
                    await resolve(pool, "disk_pressure")
                    async with websockets.connect(policy["pumpportal_url"], open_timeout=15,
                                                   ping_interval=20, ping_timeout=20, max_size=262144,
                                                   max_queue=16) as websocket:
                        await websocket.send(json.dumps({"method": "subscribeMigration"}))
                        acknowledgement = json.loads(await asyncio.wait_for(websocket.recv(), timeout=15))
                        if "subscribed" not in str(acknowledgement.get("message", "")).lower():
                            raise ValueError("Migration subscription was not acknowledged")
                        if gap_id:
                            async with pool.connection() as conn:
                                await conn.execute("UPDATE coverage_gap SET ended_at=now() WHERE id=%s", (gap_id,))
                            gap_id = None
                        discovery_failures = 0
                        disconnected_at = None
                        await resolve(pool, "discovery_connection")
                        await status(pool, "collector", "observing", "Free migration discovery connected. Canonical verification and minute snapshots run without a paid trade stream.",
                            {'discovery_connected':True,'consecutive_failures':0})
                        backoff = 1
                        last_roll = last_heartbeat = time.monotonic()
                        while True:
                            check_background()
                            try:
                                raw = await asyncio.wait_for(websocket.recv(), timeout=5)
                            except TimeoutError:
                                raw = None
                            if raw is not None:
                                payload = json.loads(raw)
                                if not isinstance(payload, dict):
                                    raise ValueError("Unexpected discovery envelope")
                                if isinstance(payload.get("mint"), str):
                                    await asyncio.to_thread(segments.append, payload, datetime.now(timezone.utc))
                            elapsed = time.monotonic()
                            if segments.full or elapsed-last_roll >= policy["segment_seconds"]:
                                await seal()
                                last_roll = elapsed
                            if elapsed-last_heartbeat >= 20:
                                await guard.execute("SELECT 1")
                                await guard.commit()
                                await status(pool, "collector", "observing", "Discovery, chain verification and minute snapshots are supervised. Transaction-level factors are outside the snapshot dataset.",
                                    {'discovery_connected':True,'consecutive_failures':0})
                                if shutil.disk_usage(settings.data_dir).free < policy["local_disk_floor_bytes"]:
                                    raise OSError("Storage admission floor reached")
                                last_heartbeat = elapsed
                except asyncio.CancelledError:
                    raise
                except (DatabaseError, PoolTimeout):
                    # Losing the lock/database ends this collector; systemd owns recovery.
                    raise
                except Exception as exc:
                    diagnostics = connection_failure(exc, backoff, random.random())
                    logger.warning("discovery_retry type=%s category=%s http_status=%s errno=%s close_code=%s retry_seconds=%s",
                        type(exc).__name__, diagnostics['error_category'], diagnostics['http_status'],
                        diagnostics['network_errno'], diagnostics['websocket_close_code'], diagnostics['retry_seconds'])
                    await seal()
                    discovery_failures += 1
                    if disconnected_at is None:disconnected_at = datetime.now(timezone.utc).isoformat()
                    retry_seconds = diagnostics['retry_seconds']
                    diagnostics['next_retry_at'] = (datetime.now(timezone.utc)+timedelta(seconds=retry_seconds)).isoformat()
                    await issue(pool, "discovery_connection", "Discovery stream interrupted", "Automatic reconnect and independent bounded on-chain reconciliation continue. A gap is recovered only after original chain evidence proves the interval; missed minute states cannot be recreated.")
                    await status(pool, "collector", "degraded", "Disconnected; waiting for bounded reconnect. Missing observations remain a coverage gap.",
                        {'discovery_connected':False,'consecutive_failures':discovery_failures,
                         'disconnected_at':disconnected_at,'last_error_type':type(exc).__name__,
                         **diagnostics})
                    if gap_id is None:
                        async with pool.connection() as conn:
                            row = await (await conn.execute("""INSERT INTO coverage_gap(source,started_at,reason)
                                VALUES('pumpportal',now(),'stream_disconnect; backfill required') RETURNING id""")).fetchone()
                            gap_id = row["id"]
                    remaining = retry_seconds
                    while remaining > 60:
                        await asyncio.sleep(60)
                        remaining -= 60
                        check_background()
                        await guard.execute('SELECT 1')
                        await guard.commit()
                        await status(pool, 'collector', 'degraded',
                            'Discovery is waiting for its next permitted retry; independent capture and reconciliation continue.',
                            {'discovery_connected':False,'consecutive_failures':discovery_failures,
                             'disconnected_at':disconnected_at,'last_error_type':type(exc).__name__,**diagnostics})
                    await asyncio.sleep(remaining)
                    backoff = min(backoff*2, 60)
    finally:
        for task in background_tasks:task.cancel()
        if background_tasks:await asyncio.gather(*background_tasks,return_exceptions=True)
        await seal()
        await pool.close()
