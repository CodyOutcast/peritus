"""Durable quote-only admission, fenced per-wallet requests and bounded retries.

This does not admit cash/inventory risk. A later shared shadow runtime owns
financial targets/reservations and must independently validate all instructions.
"""
import asyncio
from datetime import datetime,timezone
import hashlib
import json

from peritus.execution.jupiter import BuildOrder,BuildEvidence,BuildError,build_once,parse_build
from peritus.operations.jupiter_requests import Requests,JupiterDeferred,rate_hint


def from_row(row):
    fields={key:row[key] for key in BuildOrder.model_fields if key!='operation_id'}
    fields['operation_id']=row['id']
    for key in ('amount','minimum_output'):fields[key]=int(fields[key])
    order=BuildOrder.model_validate(fields)
    if order.digest!=row['request_hash']:raise ValueError('Persisted quote identity changed')
    return order


async def admit(pool,settings,order,source_run_id,variant_id):
    async with pool.connection() as conn:
        return await admit_in_transaction(conn,settings,order,source_run_id,variant_id)


async def admit_in_transaction(conn,settings,order,source_run_id,variant_id):
    """Keep a quote operation atomic with its shadow reservation when present."""
    order=BuildOrder.model_validate(order.model_dump())
    if not settings.trading_wallet_address or order.wallet!=settings.trading_wallet_address:
        raise ValueError('Quote wallet does not match configured public wallet')
    existing=await (await conn.execute('SELECT * FROM jupiter_build_operation WHERE order_id=%s',(order.order_id,))).fetchone()
    if existing:
        if (existing['id']!=order.operation_id or existing['source_run_id']!=source_run_id
            or existing['variant_id']!=variant_id or from_row(existing)!=order):
            raise ValueError('Existing logical quote order is immutable')
        return existing
    values=order.model_dump();values.pop('operation_id')
    columns=['id','source_run_id','variant_id','request_hash',*values]
    params=[order.operation_id,source_run_id,variant_id,order.digest,*values.values()]
    await conn.execute('INSERT INTO jupiter_build_operation('+','.join(columns)+') VALUES('+','.join(['%s']*len(params))+
        ') ON CONFLICT(order_id) DO NOTHING',params)
    row=await (await conn.execute('SELECT * FROM jupiter_build_operation WHERE order_id=%s',(order.order_id,))).fetchone()
    if (row['id']!=order.operation_id or row['source_run_id']!=source_run_id
        or row['variant_id']!=variant_id or from_row(row)!=order):
        raise ValueError('Existing logical quote order is immutable')
    return row


def receipt(row,order):
    evidence=None
    if row['state']=='succeeded':
        evidence=BuildEvidence.model_validate_json(json.dumps(row['evidence']))
        if evidence.digest!=row['evidence_hash'] or evidence.order_hash!=order.digest:
            raise ValueError('Persisted build evidence changed')
        parse_build(evidence.build.model_dump(mode='json'),order)
    return {'operation_id':str(order.operation_id),'request_id':str(row['id']),'attempt':row['attempt'],
        'state':row['state'],'error_code':row['error_code'],'retry_at':row['retry_at'],
        'expired':datetime.now(timezone.utc)>=order.expires_at,'evidence':evidence}


async def run(pool,settings,operation_id,client=None):
    """At most one attempt per invocation; next due time survives process restart."""
    requests=Requests(settings,pool)
    async with pool.connection() as guard:
        operation=await (await guard.execute('SELECT * FROM jupiter_build_operation WHERE id=%s',(operation_id,))).fetchone()
        if operation is None:raise ValueError('Unknown admitted quote operation')
        order=from_row(operation)
        if settings.trading_wallet_address!=order.wallet:raise ValueError('Admitted wallet differs from configured wallet')
        wallet_lock=int.from_bytes(hashlib.sha256(order.wallet.encode()).digest()[:4],signed=True)
        locked=await (await guard.execute('SELECT pg_try_advisory_lock(71933516,%s) AS locked',(wallet_lock,))).fetchone()
        await guard.commit()
        if not locked['locked']:raise JupiterDeferred('jupiter_wallet_busy')
        try:
            # The singleton proves no live reviewed runner owns this wallet.
            # Interrupted requests retain usage and a terminal unknown outcome.
            pending=await (await guard.execute("SELECT * FROM jupiter_request WHERE wallet=%s AND category='build' AND state='reserved'",(order.wallet,))).fetchall()
            await guard.commit()
            for request in pending:
                await requests.finish(request,'unknown',error_code='interrupted',retryable=True)
            latest=await (await guard.execute('SELECT * FROM jupiter_request WHERE operation_id=%s ORDER BY attempt DESC LIMIT 1',
                (operation_id,))).fetchone();await guard.commit()
            if latest and (latest['state']=='succeeded' or not latest['retryable'] or
                latest['retry_at']>datetime.now(timezone.utc) or datetime.now(timezone.utc)>=order.expires_at):
                return receipt(latest,order)
            if not settings.jupiter_api_key.get_secret_value():raise BuildError('missing_or_invalid_build_input')
            request=await requests.reserve('build',operation_id)
            hint=None;observed_status=None
            def observed(headers,status):
                nonlocal hint,observed_status
                hint=rate_hint(headers,status);observed_status=status
            try:
                remaining=(request['call_deadline']-datetime.now(timezone.utc)).total_seconds()
                if remaining<=0:raise BuildError('build_transport_failure',retryable=True)
                async with asyncio.timeout(remaining):
                    evidence=await build_once(order,settings.jupiter_api_key,client,response_observer=observed)
                # A lost lock/backend must not publish a late success over the
                # next runner's terminal interruption record.
                await guard.execute('SELECT 1');await guard.commit()
                await requests.finish(request,'succeeded',http_status=200,hint=hint,evidence=evidence)
            except asyncio.CancelledError:
                await asyncio.shield(requests.finish(request,'unknown',http_status=observed_status,error_code='interrupted',retryable=True,hint=hint))
                raise
            except (BuildError,TimeoutError) as exc:
                code=exc.code if isinstance(exc,BuildError) else 'build_transport_failure'
                retryable=exc.retryable if isinstance(exc,BuildError) else True
                status=observed_status
                await requests.finish(request,'unknown' if code=='build_transport_failure' else 'failed',
                    http_status=status,error_code=code,retryable=retryable,hint=hint)
            latest=await (await guard.execute('SELECT * FROM jupiter_request WHERE id=%s',(request['id'],))).fetchone()
            await guard.commit()
            return receipt(latest,order)
        finally:
            # Closing this connection also releases its session lock if backend
            # health was lost. Never move a live request to another connection.
            if not guard.closed:
                await guard.execute('SELECT pg_advisory_unlock(71933516,%s)',(wallet_lock,));await guard.commit()
