"""Durable quote-only admission, fenced per-wallet requests and bounded retries.

This does not admit cash/inventory risk. A later shared shadow runtime owns
financial targets/reservations and must independently validate all instructions.
"""
import asyncio
from datetime import datetime,timezone
import hashlib
import json
import uuid

from peritus.execution.jupiter import BuildOrder,BuildEvidence,BuildError,build_once,parse_build
from peritus.operations.jupiter_requests import Requests,JupiterDeferred,rate_hint


def from_row(row):
    fields={key:row[key] for key in BuildOrder.model_fields if key not in ('operation_id','sender_tip_lamports')}
    fields['sender_tip_lamports']=int(row.get('sender_tip_lamports',0))
    fields['operation_id']=row['id']
    for key in ('decision_at','not_before','expires_at'):fields[key]=fields[key].astimezone(timezone.utc)
    for key in ('amount','minimum_output'):fields[key]=int(fields[key])
    order=BuildOrder.model_validate(fields)
    if order.digest!=row['request_hash']:raise ValueError('Persisted quote identity changed')
    return order


def intent_binding(row,root,attempt):
    """Original quote lineage; an old quote cannot become a new attempt."""
    bound=row.get('bound_intent_id');ordinal=row.get('bound_attempt')
    return ((bound==root['id'] and ordinal==attempt and (row['order_id']==root['id'])==(attempt==0)) if bound is not None else
        ordinal is None and row['order_id']==root['id'] and attempt==0)


async def admit(pool,settings,order,source_run_id,variant_id,*,intent_id=None,attempt=None):
    async with pool.connection() as conn:
        return await admit_in_transaction(conn,settings,order,source_run_id,variant_id,intent_id=intent_id,attempt=attempt)


def admission_plan(settings,order,source_run_id,variant_id,intent_id,attempt):
    """One quote identity/statement for async and wallet-transaction callers."""
    order=BuildOrder.model_validate(order.model_dump())
    if intent_id is not None:intent_id=uuid.UUID(str(intent_id))
    if (intent_id is None)!=(attempt is None) or (attempt is not None and (type(attempt) is not int or not 0<=attempt<=2)):
        raise ValueError('Quote original intent/attempt binding required')
    if not settings.trading_wallet_address or order.wallet!=settings.trading_wallet_address:
        raise ValueError('Quote wallet does not match configured public wallet')
    fields=order.model_dump();fields.pop('operation_id')
    values={'id':order.operation_id,'source_run_id':source_run_id,'variant_id':variant_id,'request_hash':order.digest,
        **fields,'bound_intent_id':intent_id,'bound_attempt':attempt}
    sql='INSERT INTO jupiter_build_operation('+','.join(values)+') VALUES('+','.join(['%s']*len(values))+') ON CONFLICT(order_id) DO NOTHING'
    return order,values,sql


def admitted(row,order,values):
    if row is None or any(row[k]!=v for k,v in values.items()) or from_row(row)!=order:
        raise ValueError('Existing logical quote order is immutable')
    return row


async def admit_in_transaction(conn,settings,order,source_run_id,variant_id,*,intent_id=None,attempt=None):
    """Same atomic admission for the existing async shadow coordinator."""
    order,values,sql=admission_plan(settings,order,source_run_id,variant_id,intent_id,attempt)
    row=await (await conn.execute('SELECT * FROM jupiter_build_operation WHERE order_id=%s',(order.order_id,))).fetchone()
    if row is None:
        await conn.execute(sql,list(values.values()))
        row=await (await conn.execute('SELECT * FROM jupiter_build_operation WHERE order_id=%s',(order.order_id,))).fetchone()
    return admitted(row,order,values)


def admit_sync(conn,settings,order,source_run_id,variant_id,*,intent_id,attempt):
    """Use the caller's financial wallet transaction, without a nested lock."""
    order,values,sql=admission_plan(settings,order,source_run_id,variant_id,intent_id,attempt)
    row=conn.execute('SELECT * FROM jupiter_build_operation WHERE order_id=%s',(order.order_id,)).fetchone()
    if row is None:
        conn.execute(sql,list(values.values()))
        row=conn.execute('SELECT * FROM jupiter_build_operation WHERE order_id=%s',(order.order_id,)).fetchone()
    return admitted(row,order,values)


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
