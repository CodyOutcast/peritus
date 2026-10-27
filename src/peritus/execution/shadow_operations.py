"""Private append-only shadow accounting; no model/service entrypoint."""
from datetime import datetime,timezone
import json
from pathlib import Path
import uuid

from psycopg.types.json import Jsonb

from peritus.execution import accounts,shadow,quote_operations
from peritus.execution.jupiter import BuildOrder,public_key
from peritus.research.files import checksum,private_artifact


def review_identity(config=None,version='shadow_book_native_sol_v2'):
    config=Path(config) if config else Path(__file__).resolve().parents[3]/'config'
    source=Path(__file__).parent
    return shadow.digest([checksum(config/'research/shadow_review.json'),
        *[checksum(source/name) for name in ('shadow.py','shadow_operations.py','quote_operations.py',
            *(['shadow_accounting.py','shadow_forward.py','shadow_runtime.py','entry_limits.py','technical.py','shadow_publication.py','shadow_acceptance.py',
               'acceptance.py','accounts.py','jupiter.py'] if version=='shadow_book_native_sol_v2' else []))],
        checksum(source.parent/'engine/ledger.py'),
        *([checksum(source.parent/name) for name in ('engine/allocation.py','engine/risk.py','engine/screen.py','research/metrics.py',
            'engine/amm.py','research/policy.py','research/gates.py','operations/integrity.py',
            'research/files.py','research/run.py','research/source.py','research/evaluate.py','research/calendar.py','research/job_fence.py')]
            if version=='shadow_book_native_sol_v2' else []),
        *([checksum(path) for path in sorted((source.parent/'data').glob('*.py'))] if version=='shadow_book_native_sol_v2' else []),
        checksum(source.parent/'research/spec.py')])


def book_from_row(row,config=None):
    result=row['manifest']|{'book_hash':row['book_hash']}
    if (result['id']!=str(row['id']) or result['wallet']!=row['wallet']
        or result['source_run_id']!=str(row['source_run_id']) or result['variant_id']!=str(row['variant_id'])):
        raise shadow.ShadowError('shadow_book_index_mismatch')
    shadow.initial(result)
    if result['review_hash']!=review_identity(config,result['version']):raise shadow.ShadowError('shadow_review_changed')
    return result


def event_from_row(row):
    return {key:(value.isoformat() if key=='at' else str(value) if key in ('id','book_id') else value)
        for key,value in row.items() if key not in ('created_at','operation_id')}


async def recover(conn,book_id,*,lock=False):
    row=await (await conn.execute('SELECT * FROM shadow_book WHERE id=%s'+(' FOR UPDATE' if lock else ' FOR SHARE'),(book_id,))).fetchone()
    if row is None:raise shadow.ShadowError('unknown_shadow_book')
    book=book_from_row(row)
    # Shared/exclusive root locks keep events and close receipt coherent. Stream
    # permanent projections instead of materializing up to 100000 large rows.
    replayed=shadow.Replayer(book)
    async with conn.cursor(name='shadow_replay_'+uuid.uuid4().hex) as cursor:
        await cursor.execute('SELECT * FROM shadow_event WHERE book_id=%s ORDER BY sequence',(book_id,))
        while rows:=await cursor.fetchmany(64):
            for event in rows:replayed.push(event_from_row(event))
    current=replayed.result()
    closed=await (await conn.execute('SELECT * FROM shadow_book_close WHERE book_id=%s',(book_id,))).fetchone()
    if closed and (closed['sequence']!=current['sequence'] or closed['head_hash']!=current['head_hash']
        or closed['projection']!=current['state'] or closed['projection_hash']!=shadow.digest(current['state'])
        or closed['closed_at']<accounts.stamp(current['last_at'])):
        raise shadow.ShadowError('shadow_close_receipt_changed')
    return book,current


async def open_book(pool,settings,source_run_id,variant_id,*,version='shadow_book_native_sol_v2'):
    async with pool.connection() as conn:
        return await open_in_transaction(conn,settings,source_run_id,variant_id,version=version)


async def open_in_transaction(conn,settings,source_run_id,variant_id,*,version='shadow_book_native_sol_v2'):
    public_key(settings.trading_wallet_address)
    await conn.execute('SELECT pg_advisory_xact_lock(71933517,hashtext(%s))',(settings.trading_wallet_address,))
    existing=await (await conn.execute('''SELECT b.* FROM shadow_book b WHERE wallet=%s
        AND NOT EXISTS(SELECT FROM shadow_book_close c WHERE c.book_id=b.id)''',(settings.trading_wallet_address,))).fetchone()
    if existing:
        if existing['source_run_id']!=source_run_id or existing['variant_id']!=variant_id:
            raise shadow.ShadowError('shadow_book_source_immutable')
        return book_from_row(existing,settings.config_file.parent)
    source=await (await conn.execute('SELECT * FROM research_run WHERE id=%s',(source_run_id,))).fetchone()
    variant=await (await conn.execute('SELECT * FROM strategy_variant WHERE id=%s',(variant_id,))).fetchone()
    if source is None or variant is None:raise shadow.ShadowError('shadow_registered_source_required')
    spec=shadow.specification(variant['config'])
    artifact=await (await conn.execute("SELECT * FROM research_artifact WHERE run_id=%s AND name='source.tar.gz'",(source_run_id,))).fetchone()
    if artifact is None:raise shadow.ShadowError('shadow_frozen_source_required')
    path=private_artifact(settings.data_dir,artifact['relative_path'])
    if path.stat().st_size!=artifact['byte_size'] or checksum(path)!=source['source_hash'] or artifact['sha256']!=source['source_hash']:
        raise shadow.ShadowError('shadow_frozen_source_checksum')
    previous=await (await conn.execute('''SELECT b.id FROM shadow_book b JOIN shadow_book_close c ON c.book_id=b.id
        WHERE wallet=%s ORDER BY c.closed_at DESC,b.id DESC LIMIT 1''',(settings.trading_wallet_address,))).fetchone()
    now=datetime.now(timezone.utc);identity=uuid.uuid5(uuid.UUID('ae8c6e37-794a-43bd-bd29-d6dd9b1fa1df'),
        settings.trading_wallet_address+(':'+str(previous['id']) if previous else ''))
    manifest={'version':version,'id':str(identity),'wallet':settings.trading_wallet_address,
        'source_run_id':str(source_run_id),'variant_id':str(variant_id),'source_hash':source['source_hash'],
        'config_hash':spec.digest,'spec':spec.model_dump(),'created_at':now.isoformat(),
        'review_hash':review_identity(settings.config_file.parent,version),
        'scope':'shadow_reservations_only' if version=='shadow_book_native_sol_v1' else 'conservative_shadow_simulation',
        'authorized_capital_lamports':'0','fill_authorized':False,'trading_authorized':False}
    if previous:manifest['previous_book_id']=str(previous['id'])
    await conn.execute('''INSERT INTO shadow_book(id,wallet,source_run_id,variant_id,book_hash,manifest)
        VALUES(%s,%s,%s,%s,%s,%s)''',
        (identity,settings.trading_wallet_address,source_run_id,variant_id,shadow.digest(manifest),Jsonb(manifest)))
    row=await (await conn.execute('SELECT * FROM shadow_book WHERE id=%s',(identity,))).fetchone()
    if row['source_run_id']!=source_run_id or row['variant_id']!=variant_id:raise shadow.ShadowError('shadow_book_source_immutable')
    return book_from_row(row,settings.config_file.parent)


async def append(conn,book,current,event_id,command,at,operation_id=None):
    if await (await conn.execute('SELECT 1 FROM shadow_book_close WHERE book_id=%s',(book['id'],))).fetchone():
        raise shadow.ShadowError('shadow_book_closed')
    if current['sequence']>=100000:raise shadow.ShadowError('shadow_journal_event_bound')
    state=shadow.apply(book,current['state'],command,at=at);sequence=current['sequence']+1
    identity=shadow.event_identity(book,sequence,event_id,current['head_hash'],command,state,at)
    await conn.execute('''INSERT INTO shadow_event(id,book_id,sequence,previous_hash,command,command_hash,projection,
        projection_hash,event_hash,at,operation_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
        (event_id,uuid.UUID(book['id']),sequence,current['head_hash'],Jsonb(command),shadow.digest(command),Jsonb(state),
            shadow.digest(state),identity,at,operation_id))
    return {'event_id':str(event_id),'sequence':sequence,'head_hash':identity,'state':state,
        'deduplicated':False,'quote_shadow_accepted':False,'fill_authorized':False,'trading_authorized':False}


async def close_book(pool,settings,book_id,reason):
    """Freeze a flat modeled terminal book. Never clear inventory or a risk latch."""
    if reason not in ('completed','abandoned','capacity','source_upgrade'):raise shadow.ShadowError('shadow_close_reason')
    async with pool.connection() as conn:
        await conn.execute('SELECT pg_advisory_xact_lock(71933517,hashtext(%s))',(settings.trading_wallet_address,))
        book,current=await recover(conn,book_id,lock=True)
        if book['wallet']!=settings.trading_wallet_address:raise shadow.ShadowError('shadow_wallet_binding')
        old=await (await conn.execute('SELECT * FROM shadow_book_close WHERE book_id=%s',(book_id,))).fetchone()
        if old:
            if old['reason']!=reason:raise shadow.ShadowError('shadow_close_identity_immutable')
            return old|{'deduplicated':True}
        if current['state']['positions'] or current['state']['entries']:raise shadow.ShadowError('shadow_close_requires_flat_book')
        at=datetime.now(timezone.utc)
        row=await (await conn.execute('''INSERT INTO shadow_book_close(book_id,sequence,head_hash,projection_hash,reason,closed_at,projection)
            VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *''',(book_id,current['sequence'],current['head_hash'],
                shadow.digest(current['state']),reason,at,Jsonb(current['state'])))).fetchone()
        return row|{'deduplicated':False}


async def record_target(pool,settings,book_id,target):
    target=shadow.Target.model_validate_json(target.model_dump_json())
    async with pool.connection() as conn:
        book,current=await recover(conn,book_id,lock=True)
        if book['wallet']!=settings.trading_wallet_address:raise shadow.ShadowError('shadow_wallet_binding')
        identity=uuid.uuid5(target.id,'target-event')
        old=await (await conn.execute('SELECT * FROM shadow_event WHERE id=%s',(identity,))).fetchone()
        if old:
            raw={key:old['command']['target'][key] for key in shadow.Target.model_fields}
            if old['book_id']!=book_id or shadow.Target.model_validate_json(json.dumps(raw))!=target:
                raise shadow.ShadowError('shadow_target_identity_immutable')
            return current|{'event_id':str(identity),'deduplicated':True}
        at=datetime.now(timezone.utc)
        command={'kind':'target','target':shadow.target_manifest(book,target,now=at,state=current['state'])}
        return await append(conn,book,current,identity,command,at)


async def reserve(pool,settings,book_id,target_id,mint,minimum_output):
    async with pool.connection() as conn:
        return await reserve_in_transaction(conn,settings,book_id,target_id,mint,minimum_output)


async def reserve_in_transaction(conn,settings,book_id,target_id,mint,minimum_output):
    public_key(mint);accounts.integer(minimum_output,1)
    book,current=await recover(conn,book_id,lock=True)
    if book['wallet']!=settings.trading_wallet_address:raise shadow.ShadowError('shadow_wallet_binding')
    reservation_id=uuid.uuid5(target_id,mint);identity=uuid.uuid5(reservation_id,'reserve-event')
    old=await (await conn.execute('SELECT * FROM shadow_event WHERE id=%s',(identity,))).fetchone()
    if old:
        reservation=old['command']['reservation']
        if old['book_id']!=book_id or reservation['quote_order']['minimum_output']!=minimum_output:
            raise shadow.ShadowError('shadow_reservation_identity_immutable')
        return current|{'event_id':str(identity),'reservation':reservation,'deduplicated':True,
            'active':any(row['id']==str(reservation_id) for row in current['state']['entries'])}
    if current['state']['target'] is None or current['state']['target']['id']!=str(target_id):
        raise shadow.ShadowError('shadow_reservation_target_changed')
    at=datetime.now(timezone.utc);command=shadow.reserve_command(book,current['state'],mint,minimum_output,now=at)
    shadow.apply(book,current['state'],command,at=at)
    order=BuildOrder.model_validate_json(json.dumps(command['reservation']['quote_order']))
    await quote_operations.admit_in_transaction(conn,settings,order,uuid.UUID(book['source_run_id']),uuid.UUID(book['variant_id']))
    result=await append(conn,book,current,identity,command,at,order.operation_id)
    return result|{'reservation':command['reservation'],'active':True}


async def release(pool,settings,book_id,reservation_id,reason):
    command={'kind':'release','reservation_id':str(reservation_id),'reason':reason}
    identity=uuid.uuid5(reservation_id,'release-event')
    async with pool.connection() as conn:
        book,current=await recover(conn,book_id,lock=True)
        if book['wallet']!=settings.trading_wallet_address:raise shadow.ShadowError('shadow_wallet_binding')
        old=await (await conn.execute('SELECT * FROM shadow_event WHERE id=%s',(identity,))).fetchone()
        if old:
            if old['book_id']!=book_id or old['command']!=command:raise shadow.ShadowError('shadow_release_identity_immutable')
            return current|{'event_id':str(identity),'deduplicated':True}
        return await append(conn,book,current,identity,command,datetime.now(timezone.utc))


async def record_accounting(pool,settings,book_id,event_id,command,*,at=None):
    """Private deterministic accounting only; no provider or real transaction I/O.

    Evidence-backed coordinators own admission. Stable IDs make retry/recovery
    once-only. No public/model endpoint or qualification grant is supplied here.
    """
    if command.get('kind') in ('reserve',):raise shadow.ShadowError('shadow_use_atomic_quote_reservation')
    async with pool.connection() as conn:
        book,current=await recover(conn,book_id,lock=True)
        if book['version']!='shadow_book_native_sol_v2' or book['wallet']!=settings.trading_wallet_address:
            raise shadow.ShadowError('shadow_accounting_book_binding')
        old=await (await conn.execute('SELECT * FROM shadow_event WHERE id=%s',(event_id,))).fetchone()
        if old:
            if old['book_id']!=book_id or old['command']!=command:raise shadow.ShadowError('shadow_accounting_identity_immutable')
            return current|{'event_id':str(event_id),'deduplicated':True}
        return await append(conn,book,current,event_id,command,at or datetime.now(timezone.utc))


async def quote_observation(conn,operation_id):
    """Project the original retained provider build; no new HTTP or fill claim."""
    from peritus.execution.jupiter import BuildEvidence,parse_build
    from peritus.execution.shadow_accounting import Quote
    from datetime import timedelta
    operation=await (await conn.execute('SELECT * FROM jupiter_build_operation WHERE id=%s',(operation_id,))).fetchone()
    if operation is None:raise shadow.ShadowError('shadow_quote_operation_required')
    order=quote_operations.from_row(operation)
    request=await (await conn.execute("SELECT * FROM jupiter_request WHERE operation_id=%s AND state='succeeded' ORDER BY attempt LIMIT 1",(operation_id,))).fetchone()
    if request is None:raise shadow.ShadowError('shadow_quote_unavailable')
    evidence=BuildEvidence.model_validate_json(json.dumps(request['evidence']))
    if evidence.digest!=request['evidence_hash'] or evidence.order_hash!=order.digest:
        raise shadow.ShadowError('shadow_original_build_changed')
    parse_build(evidence.build.model_dump(mode='json'),order)
    return Quote(id=request['id'],order=order,build_hash=evidence.digest,available_at=evidence.received_at,
        valid_until=min(order.expires_at,evidence.request_started_at+timedelta(seconds=10)),
        minimum_output=int(evidence.build.otherAmountThreshold),origin='jupiter_build')


async def admit_position_quote(pool,settings,book_id,position_id,operation_id,minimum_output,*,at=None):
    async with pool.connection() as conn:
        return await admit_position_quote_in_transaction(conn,settings,book_id,position_id,operation_id,minimum_output,at=at)


async def admit_position_quote_in_transaction(conn,settings,book_id,position_id,operation_id,minimum_output,*,at=None):
    """Admit a bounded full-position sell/mark quote; never execute a sale."""
    from datetime import timedelta
    at=at or datetime.now(timezone.utc)
    book,current=await recover(conn,book_id,lock=True)
    if book['version']!='shadow_book_native_sol_v2' or book['wallet']!=settings.trading_wallet_address:
        raise shadow.ShadowError('shadow_accounting_book_binding')
    if await (await conn.execute('SELECT 1 FROM shadow_book_close WHERE book_id=%s',(book_id,))).fetchone():
        raise shadow.ShadowError('shadow_book_closed')
    p=next((p for p in current['state']['positions'] if p['id']==str(position_id)),None)
    if p is None:raise shadow.ShadowError('shadow_position_required')
    existing=await (await conn.execute('SELECT * FROM jupiter_build_operation WHERE id=%s',(operation_id,))).fetchone()
    if existing:
        order=quote_operations.from_row(existing)
        if (existing['source_run_id']!=uuid.UUID(book['source_run_id']) or existing['variant_id']!=uuid.UUID(book['variant_id'])
            or order.source_hash!=book['source_hash'] or order.config_hash!=book['config_hash']
            or order.wallet!=book['wallet'] or order.mint!=p['mint'] or order.pool!=p['pool'] or order.side!='sell'
            or order.amount!=int(p['base_units']) or order.minimum_output!=minimum_output
            or order.decision_at<accounts.stamp(p['opened_at'])):
            raise shadow.ShadowError('shadow_position_quote_identity_immutable')
        return order
    if at<accounts.stamp(p['opened_at']):raise shadow.ShadowError('shadow_quote_precedes_position')
    order=BuildOrder(operation_id=operation_id,order_id=uuid.uuid5(operation_id,'shadow-position-quote'),
        source_hash=book['source_hash'],config_hash=book['config_hash'],wallet=book['wallet'],mint=p['mint'],pool=p['pool'],
        side='sell',amount=int(p['base_units']),minimum_output=minimum_output,slippage_bps=100,
        decision_at=at,not_before=at,expires_at=at+timedelta(seconds=120))
    await quote_operations.admit_in_transaction(conn,settings,order,uuid.UUID(book['source_run_id']),uuid.UUID(book['variant_id']))
    return order
