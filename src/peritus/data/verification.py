"""Canonical graduation evidence, independent of strategy or funding decisions."""
import asyncio
from datetime import datetime, timezone
import hashlib
import os
import shutil
import uuid

import polars as pl
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from peritus.data.rpc import ReadOnlyRPC, RPCBudgetExceeded, RPCReservationDeclined
from peritus.data.segments import Segments, register
from peritus.data.solana import Decoder, DecodeError
from peritus.operations.records import issue, resolve, status


async def project_chain(conn, root, manifest, rows, decoder):
    normalized = []
    for row in rows:
        payload = row["payload"]
        mint, signature, transaction = payload["mint"], payload["signature"], payload["transaction"]
        try:
            if transaction["transaction"]["signatures"][0] != signature:
                raise DecodeError("Receipt signature mismatch")
            evidence = decoder.graduation(transaction, mint)
        except (DecodeError, ValueError, KeyError, IndexError, TypeError) as exc:
            # A finalized receipt will not improve by downloading the same bytes.
            # Retain its provenance for offline decoder review, without accepting
            # the graduation or spending another provider attempt on it.
            await conn.execute("""UPDATE market SET verification_checked_at=%s,
                verification_error=%s,verification_artifact=%s,decoder_version=%s
                WHERE mint=%s AND migration_signature=%s AND verification_state='unverified'""",
                (row["received_at"], type(exc).__name__+': '+str(exc)[:140],
                 manifest['id'],decoder.version,mint,signature))
            continue
        await conn.execute("""UPDATE market SET verification_state='verified',
            verified_graduation_at=%s,verified_slot=%s,pool=%s,quote_mint=%s,creator=%s,
            verified_available_at=%s,decoder_version=%s,verification_artifact=%s,
            verification_checked_at=%s,verification_error=NULL,migration_signature=%s
            WHERE mint=%s AND verification_state='unverified'""",
            (evidence["graduated_at"],evidence["slot"],evidence["pool"],evidence["quote_mint"],
             evidence["creator"],row["received_at"],decoder.version,manifest["id"],
             row["received_at"],signature,mint))
        normalized.append({**evidence,"graduated_at":evidence["graduated_at"].isoformat(),
                           "available_at":row["received_at"],"signature":signature,
                           "raw_artifact":manifest["id"],"raw_sha256":manifest["sha256"]})
    if not normalized:
        return
    # Fixed identity makes crash replay safe. Files publish before the DB manifest.
    identity = uuid.uuid5(uuid.UUID(manifest["id"]), "graduations-v1-" + decoder.version)
    directory = root / "normalized/graduations"
    directory.mkdir(parents=True, exist_ok=True, mode=0o750)
    destination = directory / f"{identity}.parquet"
    temporary = destination.with_suffix(".tmp")
    frame = pl.DataFrame(normalized)
    if not destination.exists():
        frame.write_parquet(temporary, compression="zstd")
        with temporary.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        descriptor = os.open(directory, os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    elif pl.read_parquet(destination).to_dicts() != frame.to_dicts():
        raise ValueError("Normalized artifact conflicts with replay")
    data = destination.read_bytes()
    await conn.execute("""INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,
        first_received,last_received) VALUES(%s,'graduations_parquet',%s,%s,%s,%s,%s,%s)
        ON CONFLICT(id) DO NOTHING""",(identity,str(destination.relative_to(root)),
        hashlib.sha256(data).hexdigest(),len(data),len(normalized),rows[0]["received_at"],rows[-1]["received_at"]))


async def fetch_receipt(rpc, row):
    async def reserve_attempt(conn):
        return await (await conn.execute("""UPDATE market
            SET verification_attempts=verification_attempts+1,verification_checked_at=clock_timestamp()
            WHERE mint=%s AND migration_signature=%s AND verification_state='unverified'
            AND verification_artifact IS NULL
            AND verification_attempts<8 AND (verification_checked_at IS NULL OR
                verification_checked_at<clock_timestamp()-least(1800,30*power(2,verification_attempts-1))*interval '1 second')
            RETURNING mint""",(row['mint'],row['migration_signature']))).fetchone() is not None

    return await rpc.call('getTransaction',[row['migration_signature'],
        {'encoding':'json','commitment':'finalized','maxSupportedTransactionVersion':1}],
        reserve=reserve_attempt)


async def verify_migrations(settings, pool):
    decoder = Decoder(settings.config_file.parent)
    segments = Segments(settings.data_dir, source="helius")
    rpc = ReadOnlyRPC(settings, pool)
    try:
        for manifest in await asyncio.to_thread(segments.recover):
            await register(pool, settings.data_dir, manifest, decoder)
        await resolve(pool,"chain_verification_pending")
        while True:
            if shutil.disk_usage(settings.data_dir).free < settings.policy["collection"]["local_disk_floor_bytes"]:
                await status(pool,"chain_verifier","paused","Low disk space; chain requests and evidence writes paused.")
                await asyncio.sleep(30)
                continue
            try:
                async with pool.connection() as conn:
                    rows = await (await conn.execute("""SELECT mint,migration_signature FROM market
                        WHERE verification_state='unverified' AND migration_signature IS NOT NULL
                        AND verification_artifact IS NULL
                        AND verification_attempts<8 AND (verification_checked_at IS NULL OR
                            verification_checked_at<now()-least(1800,30*power(2,verification_attempts-1))*interval '1 second')
                        ORDER BY verification_checked_at NULLS FIRST,first_seen
                        LIMIT %s""",(settings.policy["capture"]["verification_batch"],))).fetchall()
                for row in rows:
                    try:
                        transaction = await fetch_receipt(rpc,row)
                    except RPCReservationDeclined:
                        # Another worker, changed receipt, backoff or exhaustion.
                        # No provider submission or allowance was consumed.
                        continue
                    if transaction is not None:
                        await asyncio.to_thread(segments.append,
                            {"mint":row["mint"],"signature":row["migration_signature"],"transaction":transaction},
                            datetime.now(timezone.utc))
                    else:
                        async with pool.connection() as conn:
                            await conn.execute("UPDATE market SET verification_error='receipt_unavailable' WHERE mint=%s",(row["mint"],))
                manifest = await asyncio.to_thread(segments.seal)
                if manifest:
                    await register(pool, settings.data_dir, manifest, decoder)
                await resolve(pool,"chain_verification_error")
                await resolve(pool,"rpc_allowance")
                async with pool.connection() as conn:
                    counts=await (await conn.execute("""SELECT count(*) FILTER(WHERE verification_state='verified') AS verified,
                        count(*) FILTER(WHERE verification_state='unverified') AS pending,
                        count(*) FILTER(WHERE verification_state='unverified' AND verification_attempts>=8) AS exhausted,
                        count(*) FILTER(WHERE verification_state='unverified' AND verification_artifact IS NOT NULL) AS retained_unverified,
                        count(*) FILTER(WHERE verification_state='unverified' AND verification_artifact IS NULL
                            AND verification_attempts<8 AND migration_signature IS NOT NULL) AS fetch_queue,
                        count(*) FILTER(WHERE verification_state='unverified' AND verification_artifact IS NULL
                            AND verification_attempts>=8) AS exhausted_without_receipt,
                        count(*) FILTER(WHERE verification_state='unverified' AND migration_signature IS NULL) AS missing_feed_signature
                        FROM market""")).fetchone()
                await status(pool,"chain_verifier","observing",
                    f"{counts['verified']} canonical graduations verified; {counts['pending']} provisional "
                    f"({counts['fetch_queue']} awaiting fetch, {counts['retained_unverified']} retained for review). "
                    "Snapshot admission uses verified pools only.",counts)
                if counts["exhausted"]:
                    await issue(pool,"chain_receipts_exhausted","Some receipts could not be verified",
                        "Review exact retained receipts and decoder support offline. Preserve exhausted attempts; no automatic refetch or reset.")
                else:
                    await resolve(pool,"chain_receipts_exhausted")
                await asyncio.sleep(settings.policy["capture"]["verification_poll_seconds"])
            except RPCBudgetExceeded as exc:
                # Publish receipts already obtained earlier in this batch before
                # waiting; quota exhaustion must not strand original evidence.
                manifest = await asyncio.to_thread(segments.seal)
                if manifest:
                    await register(pool,settings.data_dir,manifest,decoder)
                await issue(pool,"rpc_allowance","Read-only RPC allowance reached",
                    "Verification waits for the UTC allowance reset. Review provider plan/costs before changing capture limits.")
                await status(pool,"chain_verifier","paused","RPC allowance reached; evidence retained and verification paused.",exc.details)
                await asyncio.sleep(60)
            except (DatabaseError, PoolTimeout, asyncio.CancelledError):
                raise
            except Exception as exc:
                await issue(pool,"chain_verification_error","Chain verification needs attention",
                    "Read-only validation retries after a bounded pause. Error type: "+type(exc).__name__)
                await status(pool,"chain_verifier","degraded","Verification interrupted; no unverified observations become research data.")
                await asyncio.sleep(30)
    finally:
        manifest = await asyncio.to_thread(segments.seal)
        if manifest:
            await register(pool,settings.data_dir,manifest,decoder)
        await rpc.close()
