"""Trusted forward mechanics use fixtures, never accepted market performance."""
import asyncio
import json
from datetime import datetime,timedelta,timezone
from decimal import Decimal,localcontext
from fractions import Fraction
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest
from solders.pubkey import Pubkey

from peritus.db import make_pool
from peritus.engine.allocation import allocate
from peritus.execution import shadow,shadow_operations as ops,shadow_accounting as accounting
from peritus.execution import shadow_forward as forward
from peritus.execution.jupiter import BuildOrder,canonical_pool
from peritus.engine.screen import index_round
from test_shadow_accounting import fixture_book,setup_book
from test_shadow_journal import setup
from test_shadow_reservations import NOW
from test_capture_boundary import ROLE,install_grants


def scores(target):
    texts=['1.'+'0'*39+'1','0.'+'0'*39+'1','-0.0022225926574548083','-1','-2']
    return [row.model_copy(update={'score':score}) for row,score in zip(target.ranked,texts,strict=True)]


def test_shadow_preserves_exact_score_rank_and_shared_rational_cash_rounding_independent_of_decimal_context():
    book,target=fixture_book(normalization='positive_score');target=target.model_copy(update={'ranked':scores(target)})
    with localcontext() as context:
        context.prec=6
        manifest=shadow.target_manifest(book,target,now=NOW)
        assert [int(r['budget_lamports']) for r in manifest['allocations']]==allocate(
            [r.model_dump() for r in target.ranked],'positive_score',2_000_000_000)
    assert manifest['allocations'][0]['budget_lamports']=='1999999999'
    assert len(manifest['allocations'][0]['weight_denominator'])>20
    tiny=shadow.Ranked(mint=target.ranked[0].mint,pool=target.ranked[0].pool,score=format(Decimal(str(5e-324)),'f'))
    assert Fraction(tiny.score)==Fraction(Decimal('5e-324'))
    with pytest.raises(ValueError):accounting.integer('1'+'0'*40)


@pytest.mark.asyncio
async def test_independent_sql_target_and_reservation_accept_exact_feature_score_ratios_without_weakening_lamport_bounds(settings):
    settings,facts,book,target,_=await setup(settings,normalization='positive_score')
    async with make_pool(settings.database_dsn) as pool:
        await ops.close_book(pool,settings,uuid.UUID(book['id']),'source_upgrade')
        book=await ops.open_book(pool,settings,facts['run_id'],facts['variant_id'])
        target=target.model_copy(update={'book_hash':book['book_hash'],'decision_at':datetime.now(timezone.utc),'ranked':scores(target)})
        result=await ops.record_target(pool,settings,uuid.UUID(book['id']),target)
        first=result['state']['target']['allocations'][0]
        assert first['budget_lamports']=='1999999999' and len(first['weight_denominator'])>20
        reserved=await ops.reserve(pool,settings,uuid.UUID(book['id']),target.id,target.ranked[0].mint,1)
        assert reserved['reservation']['weight_denominator']==first['weight_denominator']
        async with pool.connection() as conn:
            recovered=await ops.recover(conn,uuid.UUID(book['id']))
            assert recovered[1]['state']==reserved['state']


def feature_fixture(when):
    from test_research import synthetic_rounds,START
    names={f'm{i:02}':str(Pubkey.new_unique()) for i in range(25)};shift=when-(START+timedelta(minutes=90))
    rows=synthetic_rounds(100)
    for row in rows:
        for key in ('due_at','available_at'):row[key]=(datetime.fromisoformat(row[key])+shift).isoformat()
        for p in row['observations']:
            p['mint']=names[p['mint']];p['pool']=canonical_pool(p['mint'])
            p['graduated_at']=(datetime.fromisoformat(p['graduated_at'])+shift).isoformat()
    return [index_round(row) for row in rows]


def test_forward_features_use_same_causal_engine_scores_and_ignore_future_outcomes():
    book,_=fixture_book(top_n=3);manifest={k:v for k,v in book.items() if k!='book_hash'}|{'review_hash':'f'*64}
    book=manifest|{'book_hash':shadow.digest(manifest)}
    history=feature_fixture(NOW);evidence,target=forward.computed(book,history,[],NOW)
    assert target and len(target.ranked)==3 and evidence['engine_features_computed']
    assert target.feature_evidence_hash==shadow.digest(evidence) and not evidence['qualification_eligible']
    for row in history:
        if row['_time']>NOW:
            for p in row['observations']:p['spot_quote']='99999';p['selected']=False
    assert forward.computed(book,history,[],NOW)==(evidence,target)
    missing,none=forward.computed(book,[],[],NOW)
    assert none is None and missing['decision']['reason']=='incomplete_sampling_history'


async def future_finalist(settings,monkeypatch):
    from test_prospective_calendar import elapsed_validation,released_validation,source_facts
    from peritus.research.calendar import batch_windows
    from peritus.research.finalists import commit
    import test_prospective_calendar as fixtures
    original=fixtures.native_spec
    monkeypatch.setattr(fixtures,'native_spec',lambda:original().model_copy(update={'decision_minutes':1}))
    settings=settings.model_copy(update={'trading_wallet_address':str(Pubkey.new_unique())})
    async with make_pool(settings.database_dsn) as pool:
        prior=await elapsed_validation(pool,settings,real_source=True);await released_validation(pool,prior)
        async with pool.connection() as conn:
            assigned=await batch_windows(conn,prior['batch_id'],'calibration')
            facts=await source_facts(conn,settings,prior['batch']['starts_at'].date(),assigned,real_source=True)
            commitment=await commit(conn,settings.data_dir,facts['batch_id'],facts['variant_id'],facts['run_id'])
    return settings,facts,uuid.UUID(commitment['id'])


@pytest.mark.asyncio
async def test_future_session_requires_deliberate_enablement_original_source_and_no_backdated_arming(settings,monkeypatch):
    settings,facts,finalist=await future_finalist(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        with pytest.raises(ValueError,match='not_enabled'):await forward.arm(pool,settings,finalist)
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.execute('SELECT count(*) FROM shadow_book').fetchone()==(0,)
            conn.execute('UPDATE control SET research_running=true')
        original=facts['source'].read_bytes();facts['source'].write_bytes(b'corrupt source')
        with pytest.raises(ValueError,match='checksum'):await forward.arm(pool,settings,finalist)
        facts['source'].write_bytes(original)
        with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM shadow_book').fetchone()==(0,)
        original_checksum=forward.checksum
        with monkeypatch.context() as fault:
            feature=settings.config_file.parent.parent/'src/peritus/engine/screen.py'
            fault.setattr(forward,'checksum',lambda path:'f'*64 if path==feature else original_checksum(path))
            with pytest.raises(ValueError,match='frozen_strategy_changed'):await forward.arm(pool,settings,finalist)
        with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM shadow_book').fetchone()==(0,)
        first=await forward.arm(pool,settings,finalist);again=await forward.arm(pool,settings,finalist)
        assert again==first|{'deduplicated':True}
        async with pool.connection() as conn:
            c=await (await conn.execute('SELECT * FROM finalist_commitment WHERE id=%s',(finalist,))).fetchone()
            assert datetime.fromisoformat(first['armed_at'])<c['begins_at']
            assert (await (await conn.execute("SELECT count(*) AS n FROM research_disclosure WHERE kind='development_catalog'")).fetchone())['n']==0
        with pytest.raises(ValueError,match='clock_or_cadence'):
            await forward.decide(pool,settings,uuid.UUID(first['id']),c['begins_at'])
        await ops.close_book(pool,settings,uuid.UUID(first['id']),'abandoned')
        with psycopg.connect(settings.database_dsn) as conn:conn.execute('UPDATE control SET research_running=false')
        def forbidden(*_,**__):raise AssertionError('Original armed receipt must survive pause/closure without another source read')
        monkeypatch.setattr(forward,'compatible',forbidden)
        assert await forward.arm(pool,settings,finalist)==first|{'deduplicated':True}
        with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM shadow_book').fetchone()==(1,)


async def elapsed_session(settings,monkeypatch):
    """Advance an already armed future fixture without a runtime clock override.

    These owner-only mutations are confined to peritus_test. They are labeled
    lifecycle mechanics and cannot be deployment or prospective performance proof.
    """
    settings,facts,finalist=await future_finalist(settings,monkeypatch)
    with psycopg.connect(settings.database_dsn) as conn:conn.execute('UPDATE control SET research_running=true')
    async with make_pool(settings.database_dsn) as pool:armed=await forward.arm(pool,settings,finalist)
    when=datetime.now(timezone.utc).replace(second=0,microsecond=0);day=when.replace(hour=0,minute=0)
    identity=uuid.UUID(armed['id'])
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('ALTER TABLE finalist_commitment DISABLE TRIGGER finalist_commitment_permanent')
        conn.execute('UPDATE finalist_commitment SET begins_at=%s,ends_at=%s,committed_at=%s WHERE id=%s',
            (day,day+timedelta(days=3),day-timedelta(hours=1),finalist))
        conn.execute('ALTER TABLE finalist_commitment ENABLE TRIGGER finalist_commitment_permanent')
        row=conn.execute('SELECT * FROM shadow_book WHERE id=%s',(identity,)).fetchone()
        manifest=row['manifest']|{'created_at':(when-timedelta(minutes=1)).isoformat()}
        conn.execute('ALTER TABLE shadow_book DISABLE TRIGGER shadow_book_permanent')
        conn.execute('UPDATE shadow_book SET manifest=%s,book_hash=%s WHERE id=%s',(Jsonb(manifest),shadow.digest(manifest),identity))
        conn.execute('ALTER TABLE shadow_book ENABLE TRIGGER shadow_book_permanent')
    return settings,facts,identity,when


@pytest.mark.asyncio
async def test_real_private_native_audit_records_skips_and_retry_reuses_original_without_raw_or_source_reads(settings,monkeypatch):
    from test_private_evaluation import add_native
    settings,_,identity,when=await elapsed_session(settings,monkeypatch)
    await add_native(settings,{'begins_at':when-timedelta(minutes=1)})
    with psycopg.connect(settings.database_dsn) as conn:
        # Labeled elapsed capture fixture: catalog admission preceded this
        # decision. Real late-admission refusal is tested separately.
        conn.execute('UPDATE artifact SET created_at=%s',(when-timedelta(seconds=20),))
    async with make_pool(settings.database_dsn) as pool:
        # A forged formed calculation cannot publish a target without its
        # complete native warmup receipt, even with a real frozen source.
        with monkeypatch.context() as fault:
            fault.setattr(forward,'feature_history',lambda *_:feature_fixture(when))
            with pytest.raises(psycopg.errors.RaiseException,match='computed cohort'):
                await forward.decide(pool,settings,identity,when)
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.execute('SELECT count(*) FROM shadow_event').fetchone()==(0,)
        first=await forward.decide(pool,settings,identity,when)
        assert first['evidence']['engine_features_computed'] and len(first['evidence']['input_refs'])==1
        assert first['evidence']['decision']['status']=='skipped' and first['target_event_id'] is None
        def forbidden(*_,**__):raise AssertionError('Committed original decision must be reused')
        monkeypatch.setattr(forward,'compatible',forbidden);monkeypatch.setattr(forward,'native_inputs',forbidden)
        assert await forward.decide(pool,settings,identity,when)==first|{'deduplicated':True}
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.execute("SELECT count(*) FROM research_disclosure WHERE kind='development_catalog'").fetchone()==(0,)
            assert conn.execute('SELECT count(*) FROM jupiter_request').fetchone()==(0,)
            for statement in ('DELETE FROM shadow_decision','TRUNCATE shadow_decision',"UPDATE shadow_decision SET evidence='{}'"):
                with pytest.raises(psycopg.errors.RaiseException):
                    with conn.transaction():conn.execute(statement)


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_collector','peritus_check'])
def test_forward_private_evidence_revokes_stale_columns_and_remains_outside_model_tools(settings,identity):
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            conn.execute(f'GRANT SELECT(evidence),UPDATE(evidence) ON shadow_decision TO {ROLE}')
            conn.execute(f'GRANT SELECT(finalist_id),UPDATE(finalist_id) ON shadow_session TO {ROLE}')
            install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
            for table in ('shadow_decision','shadow_session'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute('SELECT * FROM '+table)
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_evaluator_can_store_private_skipped_receipt_but_sql_refuses_future_native_references(settings,monkeypatch):
    from test_private_evaluation import add_native
    settings,_,identity,when=await elapsed_session(settings,monkeypatch)
    # The future observation is a labeled test fixture, never visible to the
    # causal SQL/native reader used by the actual decision function.
    await add_native(settings,{'begins_at':when+timedelta(minutes=1)})
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:book,_=await ops.recover(conn,identity)
    proof,_=forward.computed(book,[],[],when);eid=uuid.uuid5(identity,'decision:'+when.isoformat())
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_evaluator')
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            record=conn.execute('SELECT id,due_at,decided_at,collection_round_identity(id) AS hash FROM snapshot_round').fetchone()
            bad=proof|{'input_refs':[{'id':str(record['id']),'due_at':record['due_at'].isoformat(),
                'available_at':record['decided_at'].isoformat(),'input_hash':record['hash']}]}
            sql='''INSERT INTO shadow_decision(id,book_id,decision_at,recorded_at,evidence_hash,evidence)
                VALUES(%s,%s,%s,clock_timestamp(),%s,%s)'''
            with pytest.raises(psycopg.errors.RaiseException,match='future, reordered'):
                with conn.transaction():conn.execute(sql,(eid,identity,when,shadow.digest(bad),Jsonb(bad)))
            conn.execute(sql,(eid,identity,when,shadow.digest(proof),Jsonb(proof)))
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_original_private_decision_survives_real_isolated_dump_restore_and_hash_corruption_is_refused(settings,monkeypatch,tmp_path):
    settings,_,identity,when=await elapsed_session(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:original=await forward.decide(pool,settings,identity,when)
    dump=tmp_path/'forward.dump'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    def forbidden(*_,**__):raise AssertionError('Original committed decision must recover without reading protected data')
    monkeypatch.setattr(forward,'compatible',forbidden);monkeypatch.setattr(forward,'native_inputs',forbidden)
    async with make_pool(settings.database_dsn) as pool:
        assert await forward.decide(pool,settings,identity,when)==original|{'deduplicated':True}
        with psycopg.connect(settings.database_dsn) as conn:
            conn.execute('ALTER TABLE shadow_decision DISABLE TRIGGER shadow_decision_permanent')
            conn.execute("UPDATE shadow_decision SET evidence_hash=%s",('f'*64,))
            conn.execute('ALTER TABLE shadow_decision ENABLE TRIGGER shadow_decision_permanent')
        with pytest.raises(ValueError,match='evidence_changed'):await forward.decide(pool,settings,identity,when)


@pytest.mark.asyncio
async def test_held_gain_blocks_old_pending_buy_and_reduces_new_budget_in_python_and_independent_sql(settings):
    settings,book,mint=await setup_book(settings);identity=uuid.UUID(book['id'])
    def target(mint):
        at=datetime.now(timezone.utc)
        return shadow.Target(id=uuid.uuid4(),book_hash=book['book_hash'],feature_evidence_hash='a'*64,decision_at=at,
            available_at=at,ranked=[shadow.Ranked(mint=mint,pool=canonical_pool(mint),score='1')])
    def quote(order,output,at):
        return accounting.Quote(id=uuid.uuid4(),order=order,build_hash='b'*64,available_at=at,
            valid_until=at+timedelta(seconds=9),minimum_output=output,origin='fixture').model_dump(mode='json')
    async with make_pool(settings.database_dsn) as pool:
        first=target(mint);await ops.record_target(pool,settings,identity,first)
        entry=(await ops.reserve(pool,settings,identity,first.id,mint,1))['reservation']
        order=BuildOrder.model_validate_json(json.dumps(entry['quote_order']))
        await asyncio.sleep(max(0,(order.not_before-datetime.now(timezone.utc)).total_seconds()))
        at=datetime.now(timezone.utc)
        bought=await ops.record_accounting(pool,settings,identity,uuid.uuid4(),{'kind':'shadow_buy','reservation_id':entry['id'],
            'quote':quote(order,100,at)},at=at)
        p=bought['state']['positions'][0]
        sell=await ops.admit_position_quote(pool,settings,identity,uuid.UUID(p['id']),uuid.uuid4(),1)
        at=datetime.now(timezone.utc)
        await ops.record_accounting(pool,settings,identity,uuid.uuid4(),{'kind':'mark','quotes':[
            {'mint':mint,'quote':quote(sell,1_010_000_000,at)}]},at=at)
        other=str(Pubkey.new_unique())
        async with pool.connection() as conn:
            await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,verification_state,verified_graduation_at,
                verified_slot,pool,quote_mint) VALUES(%s,'labeled fixture',now(),now(),'verified',now(),1,%s,%s)''',
                (other,canonical_pool(other),shadow.SOL))
        second=target(other);await ops.record_target(pool,settings,identity,second)
        pending=(await ops.reserve(pool,settings,identity,second.id,other,1))['reservation']
        order=BuildOrder.model_validate_json(json.dumps(pending['quote_order']))
        await asyncio.sleep(max(0,(order.not_before-datetime.now(timezone.utc)).total_seconds()))
        sell=await ops.admit_position_quote(pool,settings,identity,uuid.UUID(p['id']),uuid.uuid4(),1)
        at=datetime.now(timezone.utc)
        gained=await ops.record_accounting(pool,settings,identity,uuid.uuid4(),{'kind':'mark','quotes':[
            {'mint':mint,'quote':quote(sell,2_000_000_000,at)}]},at=at)
        command={'kind':'shadow_buy','reservation_id':pending['id'],'quote':quote(order,100,at)}
        with pytest.raises(ValueError,match='fill_time_allocation'):
            await ops.record_accounting(pool,settings,identity,uuid.uuid4(),command,at=at)
        async with pool.connection() as conn:
            with pytest.raises(psycopg.errors.RaiseException,match='fill_time_allocation'):
                async with conn.transaction():await conn.execute('SELECT shadow_v2_transition(%s,%s,%s,%s)',
                    (Jsonb(book),Jsonb(gained['state']),Jsonb(command),at))
        await ops.release(pool,settings,identity,uuid.UUID(pending['id']),'cancelled')
        third=target(other);await ops.record_target(pool,settings,identity,third)
        new=await ops.reserve(pool,settings,identity,third.id,other,1)
        cap=int(new['state']['nav_lamports'])*book['spec']['token_allocation_bps']//10000
        held=max(int(p['entry_cost_lamports']),int(new['state']['positions'][0]['mark_lamports']))
        assert int(new['reservation']['cap_lamports'])==cap-held
        assert held+int(new['state']['reserved_lamports'])<=cap
