"""Persist one unsigned simulation diagnostic before RPC, never replay success."""
import asyncio
import hashlib
import json
from datetime import datetime,timezone
from pathlib import Path
import uuid

from psycopg.types.json import Jsonb

from peritus.data.rpc import RPCError
from peritus.execution import accounts,probe,transaction,simulation
from peritus.execution.instructions import Limits
from peritus.execution.jupiter import BuildEvidence
from peritus.execution.quote_operations import from_row
from peritus.operations.jupiter_requests import JupiterDeferred


def review_hash(config):
    return accounts.digest([probe.review_identity(config),hashlib.sha256((config/'research/simulation_review.json').read_bytes()).hexdigest(),
        hashlib.sha256((config/'research/rpc_evidence_review.json').read_bytes()).hexdigest(),
        hashlib.sha256((config/'idl/execution_statements.json').read_bytes()).hexdigest(),
        *[hashlib.sha256((Path(__file__).parent/name).read_bytes()).hexdigest()
        for name in ('transaction.py','compute.py','final_simulate.py','cpi.py','rpc_evidence.py','token_flows.py','native_flows.py','trade_bounds.py','wallet_boundary.py','amm_economics.py','statements.py','effect_accounts.py','instruction_policy.py','observation.py','simulation.py','simulate.py')]])


def cached(row):
    prepared=transaction.Prepared.model_validate_json(json.dumps(row['prepared']))
    if prepared.digest!=row['candidate_hash']:raise simulation.SimulationError('cached_unsigned_candidate_changed')
    if row['diagnostic'] is not None and accounts.digest(row['diagnostic'])!=row['diagnostic_hash']:
        raise simulation.SimulationError('cached_simulation_changed')
    return {'id':str(row['id']),'probe_id':str(row['probe_id']),'ordinal':row['ordinal'],'state':row['state'],
        'review_hash':row['review_hash'],'maximum_network_fee_lamports':row['maximum_network_fee_lamports'],
        'prepared':prepared,'diagnostic':row['diagnostic'],'error_code':row['error_code'],'retry_at':row['retry_at'],
        'note':'Frozen unsigned diagnostics; no current freshness, effect proof, fill, signing or submission authority.'}


async def run(pool,settings,probe_id,maximum_network_fee_lamports,*,client=None):
    if type(maximum_network_fee_lamports) is not int or not 0<maximum_network_fee_lamports<=10**8:
        raise simulation.SimulationError('invalid_network_fee_bound')
    config=settings.config_file.parent;review=review_hash(config)
    async with pool.connection() as guard:
        source=await (await guard.execute('SELECT * FROM execution_account_probe WHERE id=%s',(probe_id,))).fetchone()
        if source is None or source['state']!='completed':raise simulation.SimulationError('simulation_needs_completed_probe')
        probe.cached(source)
        request=await (await guard.execute('SELECT * FROM jupiter_request WHERE id=%s',(source['request_id'],))).fetchone()
        operation=await (await guard.execute('SELECT * FROM jupiter_build_operation WHERE id=%s',(request['operation_id'],))).fetchone()
        order=from_row(operation);build=BuildEvidence.model_validate_json(json.dumps(request['evidence']))
        if build.digest!=source['build_hash'] or settings.trading_wallet_address!=order.wallet:raise simulation.SimulationError('simulation_build_or_wallet_binding')
        limits=Limits(**source['limits']);lock_id=int.from_bytes(hashlib.sha256(order.wallet.encode()).digest()[:4],signed=True)
        lock=await (await guard.execute('SELECT pg_try_advisory_lock(71933516,%s) AS locked',(lock_id,))).fetchone();await guard.commit()
        if not lock['locked']:raise JupiterDeferred('jupiter_wallet_busy')
        identity=None;rpc=None
        try:
            await guard.execute("UPDATE execution_simulation_attempt SET state='technical_failure',error_code='InterruptedSimulation' WHERE wallet=%s AND state='running'",(order.wallet,))
            await guard.commit()
            last=await (await guard.execute('SELECT * FROM execution_simulation_attempt WHERE probe_id=%s ORDER BY ordinal DESC LIMIT 1',(probe_id,))).fetchone();await guard.commit()
            if last and last['maximum_network_fee_lamports']!=maximum_network_fee_lamports:raise simulation.SimulationError('simulation_fee_policy_changed')
            if last and last['state'] in ('completed','rejected'):return cached(last)
            if last and last['review_hash']!=review:raise simulation.SimulationError('simulation_review_changed')
            if last and (last['ordinal']>=3 or last['retry_at'] is None or last['retry_at']>datetime.now(timezone.utc)):return cached(last)
            if source['review_hash']!=probe.review_identity(config):raise simulation.SimulationError('account_review_source_changed')
            candidate=transaction.prepare(order,build,source['packet'],limits,config=config)
            if last and candidate!=cached(last)['prepared']:raise simulation.SimulationError('simulation_candidate_changed')
            if not settings.helius_api_key.get_secret_value():raise simulation.SimulationError('simulation_key_missing')
            identity=uuid.uuid4();ordinal=1 if not last else last['ordinal']+1
            await guard.execute('''INSERT INTO execution_simulation_attempt(id,probe_id,wallet,ordinal,candidate_hash,review_hash,
                prepared,maximum_network_fee_lamports,state) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'running')''',
                (identity,probe_id,order.wallet,ordinal,candidate.digest,review,Jsonb(candidate.model_dump(mode='json')),maximum_network_fee_lamports))
            await guard.commit()
            rpc=simulation.SimulationRPC(settings,pool,client,category='execution',maximum_response_bytes=2*1024**2)
            diagnostic=await simulation.observe(candidate,order,build,source['packet'],limits,rpc,maximum_network_fee_lamports,config=config)
            error=simulation.rejection_code(diagnostic)
            await guard.execute('SELECT 1');await guard.commit()
            async with pool.connection() as conn:
                await conn.execute('''UPDATE execution_simulation_attempt SET state=%s,error_code=%s,diagnostic=%s,diagnostic_hash=%s WHERE id=%s''',
                    ('rejected' if error else 'completed',error,
                        Jsonb(diagnostic),accounts.digest(diagnostic),identity))
        except BaseException as exc:
            if identity:
                state='rejected' if isinstance(exc,ValueError) else 'technical_failure'
                error=str(exc) if isinstance(exc,simulation.SimulationError) else type(exc).__name__
                async def terminal():
                    async with pool.connection() as conn:
                        await conn.execute('''UPDATE execution_simulation_attempt SET state=%s,error_code=%s WHERE id=%s AND state='running' ''',(state,error,identity))
                await asyncio.shield(terminal())
                if not isinstance(exc,(ValueError,RPCError,TimeoutError)):raise
            else:raise
        finally:
            if rpc:await rpc.close()
            if not guard.closed:
                await guard.execute('SELECT pg_advisory_unlock(71933516,%s)',(lock_id,));await guard.commit()
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT * FROM execution_simulation_attempt WHERE id=%s',(identity,))).fetchone()
        return cached(row)
