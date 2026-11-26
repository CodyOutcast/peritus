"""Trusted scheduled handoffs for the sealed historical protocol.

Uses existing serial admission, original evidence and fixed financial gates.
No model calls, budget resets, trading, signing or submission.
"""
from datetime import datetime,timedelta,timezone
import uuid

from peritus.db import make_pool
from peritus.operations.integrity import auditor_hash
from peritus.operations.records import status
from peritus.research import admission,batch_selection,finalists,graph_spec,program
from peritus.research.job_fence import singleton


async def admitted(conn,settings):
    source=graph_spec.identity(settings.config_file.parent.parent)
    auditor=auditor_hash(settings.config_file.parent.parent)
    await admission.enforce(conn,settings,source,auditor)
    return source,auditor


async def advance(settings):
    """At most one metadata transition or original private evaluation per turn."""
    if program.policy(settings.config_file.parent) is None:return None
    evaluation=None
    async with singleton(settings.database_dsn,statement_timeout=30000) as fence:
        if fence is None:return None
        conn=fence.connection
        source=graph_spec.identity(settings.config_file.parent.parent)
        auditor=auditor_hash(settings.config_file.parent.parent)
        # Publication is offline and grants no new risk. Keep it on this
        # long-lived serial worker rather than delaying two-second shadow
        # protection with a complete three-day packet/checksum operation.
        control=await (await conn.execute('SELECT research_engineering_hash FROM control WHERE singleton')).fetchone()
        if control['research_engineering_hash']==source:
            due=await (await conn.execute('''SELECT s.book_id,b.wallet FROM shadow_session s
                JOIN shadow_book b ON b.id=s.book_id JOIN finalist_commitment f ON f.id=s.finalist_id
                JOIN research_batch r ON r.id=f.batch_id WHERE r.program_id IS NOT NULL AND f.ends_at<=clock_timestamp()
                AND (NOT EXISTS(SELECT FROM shadow_publication p WHERE p.book_id=s.book_id)
                  OR (SELECT count(*) FROM shadow_artifact a WHERE a.book_id=s.book_id)<8)
                ORDER BY s.armed_at LIMIT 1''')).fetchone()
            if due:
                from peritus.execution import shadow_publication
                async with make_pool(settings.database_dsn) as pool:
                    return await shadow_publication.publish(pool,settings.model_copy(update={'trading_wallet_address':due['wallet']}),due['book_id'])
        health,reasons=await admission.readiness(conn,source,auditor)
        p=await program.active(conn)
        if not p:
            if reasons:return None
            await admitted(conn,settings)
            async with conn.transaction():p=await program.ensure(conn,settings,source,auditor)
            if p is None:return None
            return {'state':'waiting','reason':'program_development_audit_pending','program_id':str(p['id']),'trading_authorized':False}
        current=(await (await conn.execute('SELECT research_program_status() AS value')).fetchone())['value']
        # Preserve old work priority and never use incomplete population results.
        if await admission.unfinished(conn):return None
        reason=None
        if current['state']=='validation_not_passed':reason='validation_not_passed'
        elif current['state']=='validation_data_ineligible':reason='validation_data_ineligible'
        elif not current['validation_commitment_id'] and p['development_begins_at']<datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=28):reason='development_expired'
        if reason:
            # Expiry itself can make the old development gate unavailable. Only
            # metadata may retire under that condition; computation remains
            # subject to the full normal admission below and SQL terminal proof.
            control=await (await conn.execute('SELECT research_running,research_engineering_hash FROM control WHERE singleton')).fetchone()
            if not control['research_running'] or control['research_engineering_hash']!=source:return None
            async with conn.transaction():
                # Consuming a failed data assignment is permanent, never a retry
                # on replacement dates with the same claimed untouched window.
                if current['validation_commitment_id'] and reason=='validation_data_ineligible':
                    await finalists.abandon(conn,uuid.UUID(current['validation_commitment_id']),stage='validation')
                await conn.execute('INSERT INTO research_program_end(program_id,reason) VALUES(%s,%s)',(p['id'],reason))
            return {'state':'program_retired','reason':reason,'trading_authorized':False}
        if reasons:return None
        await admitted(conn,settings)
        if p['policy']['version']=='historical_oos_program_v2':
            chosen=await (await conn.execute('SELECT research_program_oos_available(%s) AS value',(p['id'],))).fetchone()
            if not current.get('validation_windows') and len(chosen['value'])==7:
                async with conn.transaction():
                    await conn.execute('INSERT INTO research_program_oos_selection(program_id,dates,source_hash,auditor_hash) VALUES(%s,%s,%s,%s)',
                        (p['id'],__import__('psycopg').types.json.Jsonb(chosen['value']),source,auditor))
                return {'state':'historical_oos_days_sealed','program_id':str(p['id']),'trading_authorized':False}
            if not current.get('validation_windows'):return None
        if current['validation_commitment_id']:
            if current['state']=='validation_ready_to_evaluate':evaluation=uuid.UUID(current['validation_commitment_id'])
            else:return None
        else:
            # Cheap eligibility filter avoids rereading large immutable packets
            # when no study has even a numerically promising center. The full
            # trusted comparison below remains the only selection authority.
            batches=await (await conn.execute('''SELECT DISTINCT b.id FROM research_batch b JOIN research_run r ON r.batch_id=b.id
                WHERE b.program_id=%s AND r.state='completed' AND r.kind='replay_study'
                AND r.summary#>>'{study,cases,baseline,books,candidate,summary,trade_statistics,sqn}' IS NOT NULL
                AND (r.summary#>>'{study,cases,baseline,books,candidate,summary,trade_statistics,sqn}')::numeric>=3
                ORDER BY b.id''',(p['id'],))).fetchall()
            for batch in batches:
                async with conn.transaction():
                    await conn.execute('SELECT pg_advisory_xact_lock(71933508)')
                    await conn.execute('SELECT pg_advisory_xact_lock(71933509)')
                    b,policy,trials,records=await batch_selection.collect(conn,settings,batch['id'],'development')
                    decision=batch_selection.decide(trials,records,policy,maximum_trials=1000)
                    if decision.get('outcome')!='selected':continue
                    selected=await batch_selection.freeze(conn,settings,batch['id'],'development')
                    result=await finalists.commit(conn,settings.data_dir,batch['id'],uuid.UUID(selected['winner_variant_id']),
                        uuid.UUID(selected['winner_run_id']),stage='validation')
                return {'state':'historical_candidate_frozen',**result,'trading_authorized':False}
    if evaluation:
        # Evaluation owns the same serial lock. Release the metadata connection
        # first; frozen identity and SQL guards survive competing timer turns.
        from peritus.research.evaluate import evaluate
        return await evaluate(settings,evaluation,'validation',scheduled=True)
    return None


async def shadow(settings):
    """Existing network-capable shadow template dispatches one original book.

    The approval marker/env remain deliberate deployment prerequisites. A missing
    wallet/quote setup is shown before freezing dates, avoiding a missed window.
    """
    from peritus.execution import shadow_forward,shadow_runtime,shadow_operations
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            book=await (await conn.execute('''SELECT s.book_id,f.ends_at FROM shadow_session s
                JOIN finalist_commitment f ON f.id=s.finalist_id JOIN research_batch b ON b.id=f.batch_id
                WHERE b.program_id IS NOT NULL AND NOT EXISTS(SELECT FROM shadow_book_close c WHERE c.book_id=s.book_id)
                ORDER BY s.armed_at LIMIT 1''')).fetchone()
        if book:
            result=await shadow_runtime.work(settings,book['book_id'])
            if datetime.now(timezone.utc)>=book['ends_at']:
                async with pool.connection() as conn:
                    published=await (await conn.execute('SELECT 1 FROM shadow_publication WHERE book_id=%s',(book['book_id'],))).fetchone()
                    _,current=await shadow_operations.recover(conn,book['book_id'])
                if published and not current['state']['positions'] and not current['state']['entries']:
                    await shadow_operations.close_book(pool,settings,book['book_id'],'completed')
            return result
        async with singleton(settings.database_dsn,statement_timeout=30000) as fence:
            if fence is None:return {'state':'waiting','reason':'research_or_retention_active'}
            conn=fence.connection
            try:await admitted(conn,settings)
            except RuntimeError:return {'state':'waiting','reason':'shadow_new_risk_not_admitted','trading_authorized':False}
            current=(await (await conn.execute('SELECT research_program_status() AS value')).fetchone())['value']
            if not current or current['state'] not in ('shadow_readiness','shadow_tracker'):
                return {'state':'waiting','reason':'no_passing_historical_oos_candidate'}
            async with conn.transaction():
                v=await (await conn.execute('SELECT * FROM validation_commitment WHERE id=%s',
                    (uuid.UUID(current['validation_commitment_id']),))).fetchone()
                result=await finalists.commit(conn,settings.data_dir,v['batch_id'],v['variant_id'],v['source_run_id'])
            book=await shadow_forward.arm(pool,settings,uuid.UUID(result['id']))
            async with conn.transaction():
                await conn.execute("INSERT INTO research_program_end(program_id,reason) VALUES(%s,'shadow_handoff') ON CONFLICT DO NOTHING",(uuid.UUID(current['program_id']),))
            await status(pool,'research_program_shadow','armed','The unchanged historical OOS winner is armed for three future live quote-shadow days.',
                {'book_id':book['id'],'finalist_id':result['id'],'trading_authorized':False})
            return {'state':'armed','book_id':book['id'],'trading_authorized':False}
