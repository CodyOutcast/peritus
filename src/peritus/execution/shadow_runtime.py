"""Bounded serial quote-shadow work. No signing, submission or fill authority.

One invocation admits at most one provider attempt. The supervisor may invoke
again; original operations, quote quota and retry clocks survive every restart.
Held protection ignores research pause. Every financial write uses the dedicated
wallet fence backend, so losing it prevents further publication.
"""
import asyncio
from datetime import datetime,timedelta,timezone
import hashlib
import json
import uuid

from peritus.engine.amm import QuoteError
from peritus.execution import entry_limits
from peritus.execution import shadow,shadow_accounting as accounting,shadow_forward as forward,shadow_operations as ops,quote_operations
from peritus.execution.jupiter import BuildOrder,BuildError
from peritus.operations.jupiter_requests import JupiterDeferred
from peritus.data.rpc import RPCError
from peritus.operations.boundary import check as check_boundary
from peritus.operations.records import issue,resolve,status
from peritus.research.calendar import entry_cutoff
from peritus.research.job_fence import singleton
from peritus.research.run import check_resources
from polars.exceptions import PolarsError

LOCK=71933518


def wallet_key(wallet):return int.from_bytes(hashlib.sha256(wallet.encode()).digest()[:4],signed=True)


def plan(book,current,session,now,*,enabled,healthy,decision_recorded,consumed,completed_marks=()):
    """Protection first; absent evidence never opens fresh risk."""
    spec=shadow.specification(book['spec']);state=accounting.current(book,current['state'],now)
    original=current['state']
    # Persist time-driven risk changes even while no quote can be acquired.
    if state['entry_latched']!=original['entry_latched'] or any(
        p['mark_state']!=old['mark_state'] for p,old in zip(state['positions'],original['positions'],strict=True)):
        return {'kind':'clock'}
    for p in sorted(state['positions'],key=lambda p:(p['exit_due_at'],p['id'])):
        if now>=forward.utc(p['exit_due_at']) and (p['last_exit_at'] is None or
            now>=forward.utc(p['last_exit_at'])+timedelta(seconds=spec.exit_retry_seconds)):
            return {'kind':'exit','position_id':p['id'],'operation_id':str(uuid.uuid5(uuid.UUID(p['id']),'exit:'+str(p['exit_attempts'])))}
    draining=current['sequence']>=95000 or len(shadow.canonical(state))>=48000 or state['closed_trades']>=9000
    entries_enabled=enabled and healthy and not draining and session['begins_at']<=now<entry_cutoff(session['ends_at'],spec)
    for e in state['entries']:
        if not entries_enabled or now>=forward.utc(e['quote_order']['expires_at']):
            return {'kind':'release','reservation_id':e['id'],'reason':'expired' if now>=forward.utc(e['quote_order']['expires_at']) else 'cancelled'}
    cadence=spec.decision_minutes*60
    when=datetime.fromtimestamp(int(now.timestamp())//cadence*cadence,timezone.utc)
    if enabled and healthy and session['begins_at']<=when<session['ends_at'] and not decision_recorded:
        return {'kind':'decision','at':when.isoformat()}
    for p in sorted(state['positions'],key=lambda p:(p['mark_valid_until'] or '',p['id'])):
        if p['mark_state']!='fresh':
            operation=str(uuid.uuid5(uuid.UUID(p['id']),'mark:'+str(int(now.timestamp())//30)))
            if operation not in completed_marks:return {'kind':'mark','position_id':p['id'],'operation_id':operation}
    if entries_enabled and not state['entry_latched'] and all(p['mark_state']=='fresh' for p in state['positions']):
        for e in state['entries']:
            if now>=forward.utc(e['quote_order']['not_before']):return {'kind':'buy','reservation_id':e['id'],'operation_id':e['quote_order']['operation_id']}
        target=state['target']
        if target and now<forward.utc(target['expires_at']) and len(state['entries'])+len(state['positions'])<spec.top_n:
            used={p['mint'] for p in [*state['positions'],*state['entries']]}
            for row in target['ranked']:
                rid=str(uuid.uuid5(uuid.UUID(target['id']),row['mint']))
                if row['mint'] not in used and rid not in consumed:
                    return {'kind':'reserve','target_id':target['id'],'mint':row['mint']}
    return {'kind':'idle','draining':draining,'positions':len(state['positions']),'entries_enabled':entries_enabled}


async def entry_limit(conn,settings,book,command,now):
    """Fresh audited pool/depth and frozen all-in immediate-exit cost hurdle."""
    entry=command['reservation'];order=BuildOrder.model_validate_json(json.dumps(entry['quote_order']))
    spec=shadow.specification(book['spec']);records,gaps=await forward.native_inputs(conn,now,spec)
    if gaps or not records:raise shadow.ShadowError('shadow_entry_native_gap')
    return entry_limits.minimum(settings,records[-1],order.mint,order.pool,spec,order.amount,now,
        network=int(entry['network_fee_lamports']),rent=int(entry['rent_lamports']),
        friction=int(entry['uncertain_friction_lamports']),slippage=order.slippage_bps)


async def append(conn,book_id,command,identity,*,at=None):
    book,current=await ops.recover(conn,book_id,lock=True)
    old=await (await conn.execute('SELECT * FROM shadow_event WHERE id=%s',(identity,))).fetchone()
    if old:
        if old['book_id']!=book_id or old['command']!=command:raise shadow.ShadowError('shadow_runtime_event_identity_changed')
        return current
    return await ops.append(conn,book,current,identity,command,at or datetime.now(timezone.utc))


async def technical_quote(fence,pool,settings,book,operation_id,client=None):
    """Retain explicitly modeled shadow behavior; executor never permits it."""
    from peritus.execution.technical import observe
    return await observe(fence,pool,settings,book['source_hash'],book['spec'],operation_id,client,modeled=True)


async def collection_healthy(conn,now):
    # Use the same research-only operational projection as operator/graph/SQL
    # admission. Historical gaps and provisional receipts remain data warnings;
    # they cannot permanently prevent a later accepted quote-shadow period.
    health=(await (await conn.execute('SELECT research_graph_health() AS value')).fetchone())['value']
    for name,expected in (('collector','observing'),('monitor','healthy')):
        at=health.get(name+'_at')
        if (health.get(name+'_state')!=expected or not at
            or not timedelta()<=now-datetime.fromisoformat(at)<timedelta(seconds=150)):
            return False
    return True


async def tick(fence,pool,settings,book_id,client=None):
    conn=fence.connection;await fence.check();now=datetime.now(timezone.utc)
    async with conn.transaction():
        book,current=await ops.recover(conn,book_id,lock=True)
        if book['wallet']!=settings.trading_wallet_address or book['version']!='shadow_book_native_sol_v2':raise shadow.ShadowError('shadow_runtime_book_binding')
        closed=await (await conn.execute('SELECT 1 FROM shadow_book_close WHERE book_id=%s',(book_id,))).fetchone()
        if closed:return {'kind':'closed'}
        session=await (await conn.execute('''SELECT c.* FROM shadow_session s JOIN finalist_commitment c ON c.id=s.finalist_id
            WHERE s.book_id=%s''',(book_id,))).fetchone()
        if session is None:raise shadow.ShadowError('shadow_session_required')
        spec=shadow.specification(book['spec']);cadence=spec.decision_minutes*60
        when=datetime.fromtimestamp(int(now.timestamp())//cadence*cadence,timezone.utc)
        control=await (await conn.execute('SELECT research_running FROM control WHERE singleton')).fetchone()
        healthy=await collection_healthy(conn,now)
        try:check_resources(settings)
        except RuntimeError:healthy=False
        known=await (await conn.execute('SELECT 1 FROM shadow_decision WHERE book_id=%s AND decision_at=%s',(book_id,when))).fetchone()
        rows=await (await conn.execute("SELECT command->'reservation'->>'id' AS id FROM shadow_event WHERE book_id=%s AND command->>'kind'='reserve'",(book_id,))).fetchall()
        completed=set()
        for p in current['state']['positions']:
            operation=uuid.uuid5(uuid.UUID(p['id']),'mark:'+str(int(now.timestamp())//30))
            if await (await conn.execute('SELECT 1 FROM shadow_event WHERE id=%s',(uuid.uuid5(operation,'mark-result'),))).fetchone():completed.add(str(operation))
        action=plan(book,current,session,now,enabled=control['research_running'],healthy=healthy,decision_recorded=bool(known),consumed={r['id'] for r in rows},completed_marks=completed)
        kind=action['kind']
        if kind=='idle':return action
        if kind=='decision':
            await forward.decide_in_transaction(conn,settings,book_id,forward.utc(action['at']))
        elif kind=='clock':
            await append(conn,book_id,{'kind':'clock'},uuid.uuid5(book_id,'clock:'+current['head_hash']+':'+str(int(now.timestamp())//30)))
        elif kind=='release':
            await append(conn,book_id,action,uuid.uuid5(uuid.UUID(action['reservation_id']),'release-event'))
        elif kind=='reserve':
            preliminary=shadow.reserve_command(book,current['state'],action['mint'],1,now=now)
            minimum=await entry_limit(conn,settings,book,preliminary,now)
            await ops.reserve_in_transaction(conn,settings,book_id,uuid.UUID(action['target_id']),action['mint'],minimum)
        elif kind in ('mark','exit'):
            await ops.admit_position_quote_in_transaction(conn,settings,book_id,uuid.UUID(action['position_id']),uuid.UUID(action['operation_id']),1)
        elif kind=='buy':
            e=next(e for e in current['state']['entries'] if e['id']==action['reservation_id'])
            await entry_limit(conn,settings,book,{'reservation':e},now)
        await fence.check()
    if kind not in ('mark','exit','buy'):return action
    # Quota and three original technical retries remain in quote_operations.
    # A committed operation exists before any provider call.
    await fence.check()
    try:await quote_operations.run(pool,settings,uuid.UUID(action['operation_id']),client)
    except (JupiterDeferred,BuildError):return action|{'state':'provider_wait'}
    technical=await technical_quote(fence,pool,settings,book,uuid.UUID(action['operation_id']),client)
    await fence.check()
    async with conn.transaction():
        book,current=await ops.recover(conn,book_id,lock=True);now=datetime.now(timezone.utc);q=None
        try:
            q=await ops.quote_observation(conn,uuid.UUID(action['operation_id']))
            accounting.checked_quote(book,q.model_dump(mode='json'),now)
            if technical is None:q=None
            elif not technical.get('modeled_only'):
                from peritus.execution import acceptance,shadow_acceptance
                if not await acceptance.current(conn,uuid.UUID(technical['final_id']),now=now):q=None
                elif (await shadow_acceptance.quote_assessment(conn,q.model_dump(mode='json'),now,spec))['state']!='verified_quote_execution':q=None
        except (ValueError,BuildError):q=None
        if q is None:
            request=await (await conn.execute('SELECT * FROM jupiter_request WHERE operation_id=%s ORDER BY attempt DESC LIMIT 1',
                (action['operation_id'],))).fetchone()
            order=quote_operations.from_row(await (await conn.execute('SELECT * FROM jupiter_build_operation WHERE id=%s',
                (action['operation_id'],))).fetchone())
            if now<order.expires_at and request and request['state']!='succeeded' and request['retryable'] and request['attempt']<3:
                return action|{'state':'original_retry_wait'}
        if kind=='buy':
            e=next((e for e in current['state']['entries'] if e['id']==action['reservation_id']),None)
            enabled=(await (await conn.execute('SELECT research_running FROM control WHERE singleton')).fetchone())['research_running']
            enabled=enabled and await collection_healthy(conn,now)
            try:check_resources(settings)
            except RuntimeError:enabled=False
            enabled=enabled and session['begins_at']<=now<entry_cutoff(session['ends_at'],spec)
            command={'kind':'shadow_buy','reservation_id':e['id'],'quote':q.model_dump(mode='json')} if e and q and enabled else None
            if e is None:return action|{'state':'entry_no_longer_active'}
            if command:
                try:
                    if q.minimum_output<await entry_limit(conn,settings,book,{'reservation':e},now):raise shadow.ShadowError('shadow_entry_output_hurdle')
                    shadow.apply(book,current['state'],command,at=now)
                except (ValueError,QuoteError):command=None
            if command is None:command={'kind':'release','reservation_id':e['id'],'reason':'rejected'}
            eid=uuid.uuid5(uuid.UUID(e['id']),'buy-event' if command['kind']=='shadow_buy' else 'release-event')
        elif kind=='exit':
            p=next((p for p in current['state']['positions'] if p['id']==action['position_id']),None)
            if p is None:return action|{'state':'position_already_closed'}
            command=({'kind':'shadow_sell','position_id':p['id'],'quote':q.model_dump(mode='json'),'rent_refund_lamports':'0'} if q else
                {'kind':'exit_unavailable','position_id':p['id'],'reason':'quote_unavailable'})
            eid=uuid.uuid5(uuid.UUID(action['operation_id']),'exit-result')
        else:
            latest=await (await conn.execute("SELECT command FROM shadow_event WHERE book_id=%s AND command->>'kind'='mark' ORDER BY sequence DESC LIMIT 1",(book_id,))).fetchone()
            retained={r['mint']:r['quote'] for r in latest['command']['quotes']} if latest else {}
            position=next((p for p in current['state']['positions'] if p['id']==action['position_id']),None)
            if position is None:return action|{'state':'position_already_closed'}
            retained[position['mint']]=q.model_dump(mode='json') if q else None;quotes=[]
            for p in current['state']['positions']:
                candidate=retained.get(p['mint'])
                try:
                    checked=accounting.checked_quote(book,candidate,now,'sell') if candidate else None
                    if checked and checked.order.amount!=int(p['base_units']):candidate=None
                except ValueError:candidate=None
                quotes.append({'mint':p['mint'],'quote':candidate})
            command={'kind':'mark','quotes':quotes};eid=uuid.uuid5(uuid.UUID(action['operation_id']),'mark-result')
        await append(conn,book_id,command,eid,at=now);await fence.check()
    return action|{'state':command['kind']}


async def work(settings,book_id,client=None):
    from peritus.db import make_pool
    boundary=await asyncio.to_thread(check_boundary,settings)
    if boundary['state']!='passed':return {'kind':'blocked','reason':'capture_boundary_preflight',**accounting.ZERO_AUTH}
    async with singleton(settings.database_dsn,namespace=LOCK,key=wallet_key(settings.trading_wallet_address)) as fence:
        if fence is None:return {'kind':'busy'}
        async with make_pool(settings.database_dsn) as pool:
            try:result=await tick(fence,pool,settings,book_id,client)
            except (OSError,EOFError,ValueError,KeyError,TypeError,ArithmeticError,PolarsError) as exc:
                reason=str(exc)[:100] if isinstance(exc,(shadow.ShadowError,QuoteError)) else type(exc).__name__
                result={'kind':'entry_or_evidence_refused','reason':reason,**accounting.ZERO_AUTH}
            await fence.check()
            if result['kind']=='exit' and result.get('state')!='shadow_sell':
                await issue(pool,'shadow_exit_unavailable','Modeled shadow position exit is awaiting usable evidence.',
                    'Inspect the private original quote/retry and retained inventory; keep entry risk stopped and preserve original intents.','critical')
            elif result['kind']=='exit':await resolve(pool,'shadow_exit_unavailable')
            if result['kind']=='entry_or_evidence_refused':
                await issue(pool,'shadow_runtime_evidence','Modeled shadow admission refused incomplete or invalid evidence.',
                    'Inspect private source, native evidence and risk gates. Never override the immutable book or fabricate missing observations.')
            else:await resolve(pool,'shadow_runtime_evidence')
            await status(pool,'shadow_runtime','waiting' if result.get('state') in ('provider_wait','original_retry_wait') else result['kind'],
                'Private modeled shadow step completed; no wallet fills or trading authority.',
                {'scope':'modeled_shadow_supervision','last_action':result['kind'],'outcome':result.get('state'),**accounting.ZERO_AUTH})
            return result
