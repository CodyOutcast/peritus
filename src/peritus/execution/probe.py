"""Persist one quote-bound account observation and immutable review outcome."""
import asyncio
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import uuid

from psycopg.types.json import Jsonb

from peritus.data.execution import ExecutionDecoder
from peritus.data.rpc import ReadOnlyRPC,RPCError
from peritus.execution import accounts
from peritus.execution.accounts import AccountError,digest
from peritus.execution.instructions import Decoder,Limits
from peritus.execution.jupiter import BuildEvidence
from peritus.execution.quote_operations import from_row
from peritus.operations.jupiter_requests import JupiterDeferred


def review_identity(config):
    root=Path(__file__).parents[1]
    files=[root/'data'/name for name in ('solana.py','token_extensions.py','rpc.py')]
    files+=[root/'execution'/name for name in ('accounts.py','instructions.py','probe.py','jupiter.py','sender_contract.py')]
    hashes=[hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
    hashes+=[hashlib.sha256((config/'token_extensions_review.json').read_bytes()).hexdigest(),
        hashlib.sha256((config/'research/account_review.json').read_bytes()).hexdigest(),
        ExecutionDecoder(config).version,Decoder(config).version]
    return digest(hashes)


def cached(row):
    if row['packet'] is not None and digest(row['packet'])!=row['packet_hash']:raise AccountError('cached_probe_packet_changed')
    if row['report'] is not None and digest(row['report'])!=row['report_hash']:raise AccountError('cached_probe_report_changed')
    return {'id':str(row['id']),'request_id':str(row['request_id']),'ordinal':row['ordinal'],'state':row['state'],
        'review_hash':row['review_hash'],'limits':row['limits'],
        'error_code':row['error_code'],'report':row['report'],'observed_at':row['finished_at'],'retry_at':row['retry_at'],
        'note':'Frozen account evidence only; caller must independently enforce freshness and all remaining execution gates.'}


async def run(pool,settings,request_id,limits,*,client=None):
    limits=Limits(**vars(limits));config=settings.config_file.parent;identity=review_identity(config)
    async with pool.connection() as guard:
        request=await (await guard.execute('SELECT * FROM jupiter_request WHERE id=%s',(request_id,))).fetchone()
        if request is None or request['category']!='build' or request['state']!='succeeded':raise AccountError('probe_needs_successful_build')
        operation=await (await guard.execute('SELECT * FROM jupiter_build_operation WHERE id=%s',(request['operation_id'],))).fetchone()
        order=from_row(operation);build=BuildEvidence.model_validate_json(json.dumps(request['evidence']))
        if build.digest!=request['evidence_hash'] or build.order_hash!=order.digest:raise AccountError('probe_build_identity')
        if settings.trading_wallet_address!=order.wallet:raise AccountError('probe_wallet_identity')
        lock_id=int.from_bytes(hashlib.sha256(order.wallet.encode()).digest()[:4],signed=True)
        lock=await (await guard.execute('SELECT pg_try_advisory_lock(71933516,%s) AS locked',(lock_id,))).fetchone();await guard.commit()
        if not lock['locked']:raise JupiterDeferred('jupiter_wallet_busy')
        probe_id=None;rpc=None;packet=None
        try:
            await guard.execute("UPDATE execution_account_probe SET state='technical_failure',error_code='InterruptedProbe' WHERE wallet=%s AND state='running'",(order.wallet,))
            await guard.commit()
            last=await (await guard.execute('SELECT * FROM execution_account_probe WHERE request_id=%s ORDER BY ordinal DESC LIMIT 1',
                (request_id,))).fetchone();await guard.commit()
            if last and last['limits']!=vars(limits):raise AccountError('probe_review_changed')
            if last and last['state'] in ('rejected','completed'):return cached(last)
            if last and last['review_hash']!=identity:raise AccountError('probe_review_changed')
            if last and last['ordinal']>=3:return cached(last)
            if last and (last['retry_at'] is None or last['retry_at']>datetime.now(timezone.utc)):return cached(last)
            if datetime.now(timezone.utc)>=order.expires_at:raise AccountError('probe_quote_expired')
            if not settings.helius_api_key.get_secret_value():raise AccountError('probe_provider_key_missing')
            probe_id=uuid.uuid4();ordinal=1 if not last else last['ordinal']+1
            await guard.execute('''INSERT INTO execution_account_probe(id,request_id,wallet,ordinal,build_hash,review_hash,limits,state)
                VALUES(%s,%s,%s,%s,%s,%s,%s,'running')''',
                (probe_id,request_id,order.wallet,ordinal,build.digest,identity,Jsonb(vars(limits))))
            await guard.commit()  # Before the first RPC read.
            rpc=ReadOnlyRPC(settings,pool,client,category='execution',maximum_response_bytes=2*1024**2)
            packet=await accounts.gather(order,build,rpc,config)
            report=accounts.verify(order,build,packet,limits,config)
            await guard.execute('SELECT 1');await guard.commit()
            async with pool.connection() as conn:
                await conn.execute('''UPDATE execution_account_probe SET state='completed',packet=%s,packet_hash=%s,
                    report=%s,report_hash=%s WHERE id=%s''',(Jsonb(packet),digest(packet),Jsonb(report),digest(report),probe_id))
        except BaseException as exc:
            if probe_id:
                state='rejected' if isinstance(exc,ValueError) else 'technical_failure'
                error=str(exc) if isinstance(exc,AccountError) else type(exc).__name__
                async def terminal():
                    async with pool.connection() as conn:
                        await conn.execute('''UPDATE execution_account_probe SET state=%s,error_code=%s,packet=%s,packet_hash=%s
                            WHERE id=%s AND state='running' ''',(state,error,Jsonb(packet) if packet else None,digest(packet) if packet else None,probe_id))
                await asyncio.shield(terminal())
                if isinstance(exc,(asyncio.CancelledError,KeyboardInterrupt,SystemExit)):raise
                if not isinstance(exc,(ValueError,RPCError,TimeoutError)):raise
            else:raise
        finally:
            if rpc:await rpc.close()
            if not guard.closed:
                await guard.execute('SELECT pg_advisory_unlock(71933516,%s)',(lock_id,));await guard.commit()
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT * FROM execution_account_probe WHERE id=%s',(probe_id,))).fetchone()
        return cached(row)
