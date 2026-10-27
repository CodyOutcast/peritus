"""Durable one-way compute derivation/final diagnostic; no financial authority."""
import asyncio
from datetime import datetime,timezone
import hashlib
import json
import uuid

from psycopg.types.json import Jsonb

from peritus.data.rpc import RPCError
from peritus.execution import accounts,compute,probe,simulate,simulation
from peritus.execution.instructions import Limits
from peritus.execution.jupiter import BuildEvidence
from peritus.execution.quote_operations import from_row
from peritus.operations.jupiter_requests import JupiterDeferred


def cached(row):
    prepared=compute.Derived.model_validate_json(json.dumps(row['prepared']))
    if prepared.digest!=row['candidate_hash']:raise simulation.SimulationError('cached_final_candidate_changed')
    if row['diagnostic'] is not None and accounts.digest(row['diagnostic'])!=row['diagnostic_hash']:
        raise simulation.SimulationError('cached_final_diagnostic_changed')
    return {'id':str(row['id']),'measurement_id':str(row['measurement_id']),'ordinal':row['ordinal'],
        'state':row['state'],'review_hash':row['review_hash'],'prepared':prepared,'diagnostic':row['diagnostic'],
        'error_code':row['error_code'],'retry_at':row['retry_at'],
        'maximum_network_fee_lamports':row['maximum_network_fee_lamports'],
        'note':'Frozen final unsigned diagnostic; no current freshness, accepted effects, fill, signing or submission authority.'}


async def run(pool,settings,measurement_id,maximum_network_fee_lamports,*,client=None,semantics_review_hash=None):
    if type(maximum_network_fee_lamports) is not int or not 0<maximum_network_fee_lamports<=10**8:
        raise simulation.SimulationError('invalid_network_fee_bound')
    config=settings.config_file.parent;review=simulate.review_hash(config)
    async with pool.connection() as guard:
        source=await (await guard.execute('SELECT * FROM execution_simulation_attempt WHERE id=%s',(measurement_id,))).fetchone()
        if source is None or source['state']!='completed':raise simulation.SimulationError('final_needs_completed_measurement')
        original=simulate.cached(source)
        bank=await (await guard.execute('SELECT * FROM execution_account_probe WHERE id=%s',(source['probe_id'],))).fetchone()
        probe.cached(bank)
        request=await (await guard.execute('SELECT * FROM jupiter_request WHERE id=%s',(bank['request_id'],))).fetchone()
        operation=await (await guard.execute('SELECT * FROM jupiter_build_operation WHERE id=%s',(request['operation_id'],))).fetchone()
        order=from_row(operation);build=BuildEvidence.model_validate_json(json.dumps(request['evidence']))
        if build.digest!=bank['build_hash'] or settings.trading_wallet_address!=order.wallet:
            raise simulation.SimulationError('final_build_or_wallet_binding')
        if maximum_network_fee_lamports!=source['maximum_network_fee_lamports']:
            raise simulation.SimulationError('final_fee_policy_changed')
        limits=Limits(**bank['limits']);lock_id=int.from_bytes(hashlib.sha256(order.wallet.encode()).digest()[:4],signed=True)
        lock=await (await guard.execute('SELECT pg_try_advisory_lock(71933516,%s) AS locked',(lock_id,))).fetchone();await guard.commit()
        if not lock['locked']:raise JupiterDeferred('jupiter_wallet_busy')
        identity=None;rpc=None
        try:
            await guard.execute("UPDATE execution_final_simulation SET state='technical_failure',error_code='InterruptedFinalSimulation' WHERE wallet=%s AND state='running'",(order.wallet,))
            await guard.commit()
            last=await (await guard.execute('SELECT * FROM execution_final_simulation WHERE measurement_id=%s ORDER BY ordinal DESC LIMIT 1',(measurement_id,))).fetchone();await guard.commit()
            if last and semantics_review_hash is not None and last['semantics_review_hash']!=semantics_review_hash:
                raise simulation.SimulationError('final_owner_review_changed')
            if last and last['state'] in ('completed','rejected'):return cached(last)
            if last and semantics_review_hash is None:semantics_review_hash=last['semantics_review_hash']
            if source['review_hash']!=review or bank['review_hash']!=probe.review_identity(config):
                raise simulation.SimulationError('final_measurement_review_changed')
            if last and last['review_hash']!=review:raise simulation.SimulationError('final_review_changed')
            if last and (last['ordinal']>=3 or last['retry_at'] is None or last['retry_at']>datetime.now(timezone.utc)):return cached(last)
            candidate=compute.derive(original['prepared'],original['diagnostic'],order,build,bank['packet'],limits,config=config)
            owner_review=None
            if semantics_review_hash is not None:
                from peritus.execution.acceptance import load_review
                owner_review=await load_review(guard,semantics_review_hash,order,build,config);await guard.commit()
            if last and candidate!=cached(last)['prepared']:raise simulation.SimulationError('final_candidate_changed')
            if not settings.helius_api_key.get_secret_value():raise simulation.SimulationError('final_key_missing')
            identity=uuid.uuid4();ordinal=1 if not last else last['ordinal']+1
            await guard.execute('''INSERT INTO execution_final_simulation(id,measurement_id,wallet,ordinal,candidate_hash,review_hash,
                prepared,maximum_network_fee_lamports,semantics_review_hash,state) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'running')''',
                (identity,measurement_id,order.wallet,ordinal,candidate.digest,review,Jsonb(candidate.model_dump(mode='json')),maximum_network_fee_lamports,semantics_review_hash))
            await guard.commit()
            rpc=simulation.SimulationRPC(settings,pool,client,category='execution',maximum_response_bytes=2*1024**2)
            diagnostic=await simulation.observe(candidate,order,build,bank['packet'],limits,rpc,maximum_network_fee_lamports,
                config=config,compute_source={'parent':original['prepared'],'diagnostic':original['diagnostic']},runtime_review=owner_review)
            error=simulation.rejection_code(diagnostic)
            await guard.execute('SELECT 1');await guard.commit()
            async with pool.connection() as conn:
                await conn.execute('''UPDATE execution_final_simulation SET state=%s,error_code=%s,diagnostic=%s,diagnostic_hash=%s WHERE id=%s''',
                    ('rejected' if error else 'completed',error,Jsonb(diagnostic),accounts.digest(diagnostic),identity))
        except BaseException as exc:
            if identity:
                state='rejected' if isinstance(exc,ValueError) else 'technical_failure'
                error=str(exc) if isinstance(exc,simulation.SimulationError) else type(exc).__name__
                async def terminal():
                    async with pool.connection() as conn:
                        await conn.execute("UPDATE execution_final_simulation SET state=%s,error_code=%s WHERE id=%s AND state='running'",(state,error,identity))
                await asyncio.shield(terminal())
                if not isinstance(exc,(ValueError,RPCError,TimeoutError)):raise
            else:raise
        finally:
            if rpc:await rpc.close()
            if not guard.closed:
                await guard.execute('SELECT pg_advisory_unlock(71933516,%s)',(lock_id,));await guard.commit()
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT * FROM execution_final_simulation WHERE id=%s',(identity,))).fetchone()
        return cached(row)
