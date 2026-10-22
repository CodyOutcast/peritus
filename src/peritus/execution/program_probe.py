"""Private durable byte/deployment comparison against explicit trusted pins."""
import asyncio
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import shutil
import uuid

from psycopg.types.json import Jsonb

from peritus.data.rpc import ReadOnlyRPC,RPCError
from peritus.execution import accounts,probe,programs,program_evidence
from peritus.execution.instructions import Limits
from peritus.execution.jupiter import BuildEvidence
from peritus.execution.quote_operations import from_row
from peritus.operations.jupiter_requests import JupiterDeferred


def verifier_identity(config):
    return accounts.digest([probe.review_identity(config),
        hashlib.sha256((config/'research/program_review.json').read_bytes()).hexdigest(),
        *[hashlib.sha256((Path(__file__).parent/name).read_bytes()).hexdigest() for name in ('programs.py','program_probe.py','program_evidence.py')]])


def cached(row):
    review=programs.Review.model_validate_json(json.dumps(row['review']))
    if review.digest!=row['review_hash']:raise programs.ProgramError('cached_program_review_changed')
    for key in ('packet','report'):
        if row[key] is not None and accounts.digest(row[key])!=row[key+'_hash']:raise programs.ProgramError('cached_program_evidence_changed')
    return {'id':str(row['id']),'probe_id':str(row['probe_id']),'ordinal':row['ordinal'],'state':row['state'],
        'review_hash':review.digest,'verifier_hash':row['verifier_hash'],'report':row['report'],
        'error_code':row['error_code'],'retry_at':row['retry_at'],
        'note':'Frozen reviewed BPF identity evidence only; no current freshness, native-runtime, behavior, effect, fill or signing authority.'}


async def run(pool,settings,probe_id,review,*,client=None):
    if not isinstance(review,programs.Review):raise programs.ProgramError('explicit_program_review_required')
    review=programs.Review.model_validate_json(review.model_dump_json())
    config=settings.config_file.parent;version=verifier_identity(config)
    async with pool.connection() as guard:
        source=await (await guard.execute('SELECT * FROM execution_account_probe WHERE id=%s',(probe_id,))).fetchone()
        if source is None or source['state']!='completed':raise programs.ProgramError('program_review_needs_completed_core')
        probe.cached(source)
        request=await (await guard.execute('SELECT * FROM jupiter_request WHERE id=%s',(source['request_id'],))).fetchone()
        operation=await (await guard.execute('SELECT * FROM jupiter_build_operation WHERE id=%s',(request['operation_id'],))).fetchone()
        order=from_row(operation);build=BuildEvidence.model_validate_json(json.dumps(request['evidence']))
        if build.digest!=source['build_hash'] or settings.trading_wallet_address!=order.wallet:raise programs.ProgramError('program_build_or_wallet_changed')
        limits=Limits(**source['limits']);lock_id=int.from_bytes(hashlib.sha256(order.wallet.encode()).digest()[:4],signed=True)
        lock=await (await guard.execute('SELECT pg_try_advisory_lock(71933516,%s) AS locked',(lock_id,))).fetchone();await guard.commit()
        if not lock['locked']:raise JupiterDeferred('jupiter_wallet_busy')
        identity=None;rpc=None;packet=None
        try:
            await guard.execute("UPDATE execution_program_probe SET state='technical_failure',error_code='InterruptedProgramProbe' WHERE wallet=%s AND state='running'",(order.wallet,))
            await guard.commit()
            last=await (await guard.execute('SELECT * FROM execution_program_probe WHERE probe_id=%s ORDER BY ordinal DESC LIMIT 1',(probe_id,))).fetchone();await guard.commit()
            if last and last['review_hash']!=review.digest:raise programs.ProgramError('program_pins_changed')
            if last and last['state'] in ('completed','rejected'):return cached(last)
            if last and last['verifier_hash']!=version:raise programs.ProgramError('program_verifier_changed')
            if last and (last['ordinal']>=3 or last['retry_at'] is None or last['retry_at']>datetime.now(timezone.utc)):return cached(last)
            if source['review_hash']!=probe.review_identity(config):raise programs.ProgramError('program_core_review_changed')
            accounts.verify(order,build,source['packet'],limits,config)
            programs.reviewed(review,build,now=datetime.now(timezone.utc))
            if not settings.helius_api_key.get_secret_value():raise programs.ProgramError('program_provider_key_missing')
            if shutil.disk_usage(settings.data_dir).free<settings.policy['collection']['local_disk_floor_bytes']:
                raise JupiterDeferred('program_evidence_low_disk')
            identity=uuid.uuid4();ordinal=1 if not last else last['ordinal']+1
            await guard.execute('''INSERT INTO execution_program_probe(id,probe_id,wallet,ordinal,review_hash,review,verifier_hash,state)
                VALUES(%s,%s,%s,%s,%s,%s,%s,'running')''',
                (identity,probe_id,order.wallet,ordinal,review.digest,Jsonb(review.model_dump(mode='json')),version))
            await guard.commit()
            rpc=ReadOnlyRPC(settings,pool,client,category='execution',maximum_response_bytes=16*1024**2)
            packet=await programs.gather(order,build,source['packet'],limits,review,rpc,config)
            report=programs.verify(order,build,source['packet'],limits,review,packet,config)
            report['verifier_hash']=version
            await guard.execute('SELECT 1');await guard.commit()
            async with pool.connection() as conn:
                stored=await program_evidence.store(conn,packet)
                report=report|{'full_packet_hash':accounts.digest(packet),'packet_hash':accounts.digest(stored)}
                await conn.execute('''UPDATE execution_program_probe SET state='completed',packet=%s,packet_hash=%s,report=%s,report_hash=%s WHERE id=%s''',
                    (Jsonb(stored),accounts.digest(stored),Jsonb(report),accounts.digest(report),identity))
        except BaseException as exc:
            if identity:
                state='rejected' if isinstance(exc,ValueError) else 'technical_failure'
                error=str(exc) if isinstance(exc,programs.ProgramError) else type(exc).__name__
                async def terminal():
                    async with pool.connection() as conn:
                        stored=await program_evidence.store(conn,packet) if packet else None
                        await conn.execute('''UPDATE execution_program_probe SET state=%s,error_code=%s,packet=%s,packet_hash=%s
                            WHERE id=%s AND state='running' ''',
                            (state,error,Jsonb(stored) if stored else None,accounts.digest(stored) if stored else None,identity))
                await asyncio.shield(terminal())
                if not isinstance(exc,(ValueError,RPCError,TimeoutError)):raise
            else:raise
        finally:
            if rpc:await rpc.close()
            if not guard.closed:
                await guard.execute('SELECT pg_advisory_unlock(71933516,%s)',(lock_id,));await guard.commit()
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT * FROM execution_program_probe WHERE id=%s',(identity,))).fetchone()
        return cached(row)
