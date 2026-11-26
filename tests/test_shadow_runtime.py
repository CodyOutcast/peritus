"""Private runtime mechanics. Mock quotes and seeded positions are not alpha."""
import asyncio
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import uuid

import httpx
import psycopg
from psycopg.types.json import Jsonb
from pydantic import SecretStr
import pytest
from solders.pubkey import Pubkey

from peritus.db import make_pool
from peritus.execution import shadow,shadow_accounting as accounting,shadow_operations as ops,shadow_runtime as runtime,shadow_forward
from peritus.execution.jupiter import BuildOrder,canonical_pool
from peritus.research.job_fence import singleton,FenceLost
from test_shadow_accounting import fixture_book,buy
from test_shadow_forward import elapsed_session
from test_shadow_reservations import NOW
from test_jupiter_build import payload


def choose(book,state,now,**changes):
    return runtime.plan(book,{'state':state,'sequence':changes.pop('sequence',10)},
        {'begins_at':NOW-timedelta(days=1),'ends_at':NOW+timedelta(days=1)},now,
        **({'enabled':True,'healthy':True,'decision_recorded':True,'consumed':set()}|changes))


def test_paused_or_unhealthy_research_cannot_cancel_position_protection_or_reopen_risk():
    book,target=fixture_book();state,opened=buy(book,target,[]);p=state['positions'][0]
    at=datetime.fromisoformat(p['exit_due_at'])
    assert choose(book,state,at,enabled=False,healthy=False)['kind']=='exit'
    assert choose(book,state,opened,enabled=False,healthy=False)['kind']=='mark'
    state['entries']=[{'id':str(uuid.uuid4()),'cap_lamports':'1','quote_order':{'expires_at':(NOW+timedelta(seconds=30)).isoformat()}}]
    assert choose(book,state,opened,enabled=False)['kind']=='release'
    assert choose(book,state,opened,sequence=95000)['kind']=='release'


def test_stale_marks_persist_zero_before_quote_retry_and_finished_slots_do_not_starve_other_positions():
    book,target=fixture_book();state,opened=buy(book,target,[])
    from test_shadow_accounting import sell_quote
    p=state['positions'][0];at=opened+timedelta(seconds=1)
    state=shadow.apply(book,state,{'kind':'mark','quotes':[{'mint':p['mint'],'quote':sell_quote(book,p,at,100_000_000)}]},at=at)
    after=at+timedelta(seconds=12)
    assert choose(book,state,after)['kind']=='clock'
    state=shadow.apply(book,state,{'kind':'clock'},at=after)
    action=choose(book,state,after);assert action['kind']=='mark'
    other=deepcopy(state['positions'][0]);other['id']=str(uuid.uuid4());other['mint']=str(Pubkey.new_unique())
    state['positions'].append(other)
    next_action=choose(book,state,after,completed_marks={action['operation_id']})
    assert next_action['kind']=='mark' and next_action['operation_id']!=action['operation_id']


@pytest.mark.asyncio
async def seeded_position(settings,monkeypatch,*,exit_due):
    """Explicit owner-only mechanical fixture within peritus_test.

    This deliberately seeds an unqualified fixture buy while the prospective
    guards are disabled. Real admission/guards are tested independently. The
    runtime under test gets only retained provider quotes and guards enabled.
    """
    import test_prospective_calendar as fixtures
    monkeypatch.setattr(runtime,'check_boundary',lambda _: {'state':'passed'})
    original=fixtures.native_spec
    monkeypatch.setattr(fixtures,'native_spec',lambda:original().model_copy(update={
        'entry_delay_seconds':1,'maximum_drawdown_bps':900 if exit_due else 4000}))
    settings,_,identity,_=await elapsed_session(settings,monkeypatch)
    settings=settings.model_copy(update={'jupiter_api_key':SecretStr('fixture-key')})
    mint=str(Pubkey.new_unique())
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('UPDATE control SET research_running=false')
        conn.execute('ALTER TABLE shadow_event DISABLE TRIGGER shadow_event_prospective')
        conn.execute('ALTER TABLE shadow_event DISABLE TRIGGER shadow_target_receipt')
        conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,verification_state,verified_graduation_at,
            verified_slot,pool,quote_mint) VALUES(%s,'labeled runtime fixture',now(),now(),'verified',now(),1,%s,%s)''',
            (mint,canonical_pool(mint),shadow.SOL))
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:book,_=await ops.recover(conn,identity)
        at=datetime.now(timezone.utc)
        target=shadow.Target(id=uuid.uuid4(),book_hash=book['book_hash'],feature_evidence_hash='a'*64,
            decision_at=at,available_at=at,ranked=[shadow.Ranked(mint=mint,pool=canonical_pool(mint),score='1')])
        await ops.record_target(pool,settings,identity,target)
        entry=(await ops.reserve(pool,settings,identity,target.id,mint,1))['reservation']
        order=BuildOrder.model_validate_json(json.dumps(entry['quote_order']))
        await asyncio.sleep(max(0,(order.not_before-datetime.now(timezone.utc)).total_seconds()))
        at=datetime.now(timezone.utc)
        q=accounting.Quote(id=uuid.uuid4(),order=order,build_hash='b'*64,available_at=at,
            valid_until=at+timedelta(seconds=9),minimum_output=100,origin='fixture')
        result=await ops.record_accounting(pool,settings,identity,uuid.uuid4(),{'kind':'shadow_buy',
            'reservation_id':entry['id'],'quote':q.model_dump(mode='json')},at=at)
        assert result['state']['entry_latched'] is exit_due
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('ALTER TABLE shadow_event ENABLE TRIGGER shadow_event_prospective')
        conn.execute('ALTER TABLE shadow_event ENABLE TRIGGER shadow_target_receipt')
    return settings,identity,result['state']


@pytest.mark.asyncio
async def test_mock_provider_exit_runs_while_research_paused_and_repeat_cannot_sell_twice_or_refund_unproven_rent(settings,monkeypatch):
    settings,identity,before=await seeded_position(settings,monkeypatch,exit_due=True);calls=[]
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("UPDATE market SET verification_state='rejected'")
    def respond(http):
        calls.append(http)
        # Use the exact already committed operation; the mock provider has no
        # other side effects and returns quarantined synthetic instructions.
        with psycopg.connect(settings.database_dsn) as conn:
            operation=conn.execute("SELECT id FROM jupiter_build_operation WHERE side='sell'").fetchone()[0]
        from psycopg.rows import dict_row
        with psycopg.connect(settings.database_dsn,row_factory=dict_row,options='-c timezone=UTC') as conn:
            from peritus.execution.quote_operations import from_row
            order=from_row(conn.execute('SELECT * FROM jupiter_build_operation WHERE id=%s',(operation,)).fetchone())
        return httpx.Response(200,json=payload(order))
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await runtime.work(settings,identity,client)
        assert result['kind']=='exit' and result['state']=='shadow_sell'
        again=await runtime.work(settings,identity,client);assert again['kind']=='idle'
    assert len(calls)==1
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            book,recovered=await ops.recover(conn,identity)
            assert recovered['state']['closed_trades']==1 and not recovered['state']['positions']
            assert recovered['state']['last_trade']['origin']=='jupiter_build'
            assert any(b['account']=='rent:'+before['positions'][0]['mint'] and b['units']==before['positions'][0]['rent_lamports']
                for b in recovered['state']['balances'])
            assert not recovered['trading_authorized']


@pytest.mark.asyncio
async def test_missing_decisions_and_unverified_days_never_become_complete_shadow_history(settings,monkeypatch):
    settings,_,identity,when=await elapsed_session(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        await shadow_forward.decide(pool,settings,identity,when)
        async with pool.connection() as conn:
            report=await shadow_forward.coverage(conn,settings,identity)
            assert not report['coverage_complete'] and not report['period_closed']
            assert report['expected_decisions']==3*1440 and report['recorded_decisions']==1
            assert report['missing_decisions'] and report['skipped_reasons']=={'incomplete_sampling_history':1}
            assert report['numeric_gate']['outcome']=='insufficient_evidence'
            assert not report['qualification_eligible'] and report['summary']['trade_statistics']['n']==0


def test_prepared_shadow_worker_env_has_only_quote_rpc_keys_public_wallet_and_private_evaluator_connection():
    import importlib.util
    spec=importlib.util.spec_from_file_location('peritus_shadow_configure',Path('deploy/configure.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    common={'PERITUS_CONFIG_FILE':'config','PERITUS_DATA_DIR':'data'}
    env=module.shadow_environment(common,{'JUPITER_API_KEY':'fixture','PERITUS_TRADING_WALLET_ADDRESS':'public',
        'HELIUS_API_KEY':'fixture-rpc','DEEPSEEK_API_KEY':'excluded','PERITUS_SIGNER_KEYPAIR_FILE':'excluded'})
    assert set(env)==set(common)|{'PERITUS_DATABASE_DSN','JUPITER_API_KEY','HELIUS_API_KEY','PERITUS_TRADING_WALLET_ADDRESS'}
    unit=Path('deploy/peritus-shadow@.service').read_text()
    assert 'ConditionPathExists=/etc/peritus/shadow-approved' in unit and 'KillMode=control-group' in unit
    assert 'ReadWritePaths=/var/lib/peritus/evaluation' in unit


@pytest.mark.asyncio
async def test_entry_hurdle_uses_real_private_native_audit_and_cannot_bypass_depth_or_corrupt_quote_state(settings):
    from test_private_evaluation import add_native
    now=datetime.now(timezone.utc);when=now.replace(second=0,microsecond=0)-timedelta(minutes=1)
    await add_native(settings,{'begins_at':when},fresh_graduations=True)
    now=datetime.now(timezone.utc)
    native=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())
    book,target=fixture_book(top_n=1,maximum_pool_participation_bps=1000,maximum_entry_cost_bps=5000)
    mint=native['markets'][-1]['mint'];pool=native['markets'][-1]['pool']
    target=target.model_copy(update={'decision_at':now,'available_at':when,'ranked':[shadow.Ranked(mint=mint,pool=pool,score='1')]})
    state=shadow.apply(book,shadow.initial(book),{'kind':'target','target':shadow.target_manifest(book,target,now=now)},at=now)
    command=shadow.reserve_command(book,state,mint,1,now=now)
    async with make_pool(settings.database_dsn) as database:
        async with database.connection() as conn:
            minimum=await runtime.entry_limit(conn,settings,book,command,now)
            assert minimum>1
            changed=deepcopy(command);changed['reservation']['quote_order']['amount']=10**11
            with pytest.raises(ValueError,match='depth_limit'):await runtime.entry_limit(conn,settings,book,changed,now)
            raw=await (await conn.execute("SELECT relative_path FROM artifact WHERE kind='raw_snapshot'")).fetchone()
            (settings.data_dir/raw['relative_path']).write_bytes(b'corrupt fixture')
            with pytest.raises(ValueError,match='checksum'):await runtime.entry_limit(conn,settings,book,command,now)


@pytest.mark.asyncio
async def test_worker_books_mock_provider_buy_from_original_pending_intent_and_cannot_repeat_it(settings,monkeypatch):
    """Labeled pending-intent fixture exercises runtime economic publication.

    The seeded target bypasses the trusted-target trigger only in peritus_test;
    its incomplete native history cannot qualify as prospective performance.
    """
    from test_private_evaluation import add_native
    import test_prospective_calendar as fixtures
    from test_private_evaluation import local_settings
    original=fixtures.native_spec
    monkeypatch.setattr(fixtures,'native_spec',lambda:original().model_copy(update={'entry_delay_seconds':1,
        'maximum_operation_lamports':100_000_000}))
    monkeypatch.setattr(runtime,'check_boundary',lambda _: {'state':'passed'})
    settings,_,identity,when=await elapsed_session(local_settings(settings),monkeypatch)
    settings=settings.model_copy(update={'jupiter_api_key':SecretStr('fixture-key')})
    await add_native(settings,{'begins_at':when-timedelta(minutes=1)},fresh_graduations=True)
    native=json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())
    mint=native['markets'][-1]['mint'];pool_id=native['markets'][-1]['pool']
    async with make_pool(settings.database_dsn) as pool:
        await shadow_forward.decide(pool,settings,identity,when)
        async with pool.connection() as conn:book,current=await ops.recover(conn,identity)
        now=datetime.now(timezone.utc)
        target=shadow.Target(id=uuid.uuid4(),book_hash=book['book_hash'],feature_evidence_hash='a'*64,decision_at=now,
            available_at=now,ranked=[shadow.Ranked(mint=mint,pool=pool_id,score='1')])
        state=shadow.apply(book,current['state'],{'kind':'target','target':shadow.target_manifest(book,target,now=now)},at=now)
        async with pool.connection() as conn:minimum=await runtime.entry_limit(conn,settings,book,shadow.reserve_command(book,state,mint,1,now=now),now)
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.info.dbname=='peritus_test'
            conn.execute('ALTER TABLE shadow_event DISABLE TRIGGER shadow_event_prospective')
            conn.execute('ALTER TABLE shadow_event DISABLE TRIGGER shadow_target_receipt')
        await ops.record_target(pool,settings,identity,target)
        entry=(await ops.reserve(pool,settings,identity,target.id,mint,minimum))['reservation']
        with psycopg.connect(settings.database_dsn) as conn:
            conn.execute('ALTER TABLE shadow_event ENABLE TRIGGER shadow_event_prospective')
            conn.execute('ALTER TABLE shadow_event ENABLE TRIGGER shadow_target_receipt')
            conn.execute("INSERT INTO service_status(name,state,summary) VALUES('collection_monitor','healthy','fixture')")
        order=BuildOrder.model_validate_json(json.dumps(entry['quote_order']))
        await asyncio.sleep(max(0,(order.not_before-datetime.now(timezone.utc)).total_seconds()))
        with psycopg.connect(settings.database_dsn) as conn:
            raw=conn.execute("SELECT relative_path FROM artifact WHERE kind='raw_snapshot'").fetchone()[0]
        path=settings.data_dir/raw;original_bytes=path.read_bytes();path.write_bytes(b'corrupt fixture')
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: (_ for _ in ()).throw(AssertionError('No provider call for corrupt native input')))) as client:
            refused=await runtime.work(settings,identity,client)
            assert refused['kind']=='entry_or_evidence_refused'
        with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM jupiter_request').fetchone()==(0,)
        path.write_bytes(original_bytes)
        def respond(_):
            body=payload(order);body['otherAmountThreshold']=str(minimum);body['outAmount']=str(minimum+1)
            body['routePlan'][0]['swapInfo']['outAmount']=str(minimum+1)
            return httpx.Response(200,json=body)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            result=await runtime.work(settings,identity,client)
            assert result['kind']=='buy' and result['state']=='shadow_buy'
        async with pool.connection() as conn:
            _,recovered=await ops.recover(conn,identity)
            assert len(recovered['state']['positions'])==1 and not recovered['state']['entries']
            assert recovered['state']['positions'][0]['base_units']==str(minimum)
            assert recovered['state']['positions'][0]['entry_origin']=='jupiter_build'
            assert not recovered['trading_authorized'] and not recovered['fill_authorized']


@pytest.mark.asyncio
async def test_catalog_publication_after_decision_is_not_available_to_that_original_signal(settings,monkeypatch):
    from test_private_evaluation import add_native
    settings,_,identity,when=await elapsed_session(settings,monkeypatch)
    await add_native(settings,{'begins_at':when-timedelta(minutes=1)})
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            book,_=await ops.recover(conn,identity)
            records,_=await shadow_forward.native_inputs(conn,when,shadow.specification(book['spec']))
            assert not records
        result=await shadow_forward.decide(pool,settings,identity,when)
        assert not result['evidence']['input_refs'] and result['evidence']['decision']['status']=='skipped'


@pytest.mark.asyncio
async def test_independent_monitor_gets_only_shadow_supervision_boolean_and_alerts_on_missing_worker(settings,monkeypatch):
    from peritus.operations import monitor
    from peritus.settings import load_settings
    from test_collection_monitor import healthy,HOST
    settings,_,identity,when=await elapsed_session(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            health=(await (await conn.execute('SELECT collection_health() AS health')).fetchone())['health']
            assert health['shadow_protection_required'] is True
            assert not any(key in health for key in ('wallet','positions','mints','book_id','source_hash'))
    now=datetime.now(timezone.utc);facts=healthy(now)|{'shadow_protection_required':True}
    services={name:{'updated_at':now,'state':state} for name,(_,state) in monitor.SERVICES.items()}
    services['collection_integrity']={'updated_at':now,'state':'waiting'}
    assert 'monitor_shadow_runtime' in monitor.failures(settings,facts,services,HOST,now)
    services['shadow_runtime']={'updated_at':now,'state':'waiting'}
    assert 'monitor_shadow_runtime' not in monitor.failures(settings,facts,services,HOST,now)
    services['shadow_runtime']['updated_at']=now-timedelta(seconds=91)
    assert 'monitor_shadow_runtime' in monitor.failures(settings,facts,services,HOST,now)


@pytest.mark.asyncio
async def test_worker_singleton_loss_cancels_inflight_quote_and_cannot_publish_a_financial_result(settings,monkeypatch):
    settings,identity,before=await seeded_position(settings,monkeypatch,exit_due=True)
    entered=asyncio.Event();released=asyncio.Event();worker=None
    async def stalled(*_,**__):
        entered.set();await released.wait();raise AssertionError('Fence loss must cancel in-flight work')
    monkeypatch.setattr(runtime.quote_operations,'run',stalled)
    async def run():return await runtime.work(settings,identity)
    worker=asyncio.create_task(run());await asyncio.wait_for(entered.wait(),5)
    with psycopg.connect(settings.database_dsn) as conn:
        # Terminate only the isolated current wallet's test fence backend.
        assert conn.info.dbname=='peritus_test'
        conn.execute('''SELECT pg_terminate_backend(pid) FROM pg_locks WHERE locktype='advisory'
            AND classid=%s AND objid=%s::bigint::oid AND objsubid=2 AND granted''',
            (runtime.LOCK,runtime.wallet_key(settings.trading_wallet_address)%2**32))
    with pytest.raises((asyncio.CancelledError,FenceLost)):await asyncio.wait_for(worker,3)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            _,current=await ops.recover(conn,identity)
            assert current['state']==before
    released.set()


@pytest.mark.asyncio
async def test_original_provider_failure_backoff_survives_worker_restart_without_fees_or_duplicate_allowance(settings,monkeypatch):
    settings,identity,before=await seeded_position(settings,monkeypatch,exit_due=True);calls=[]
    def failed(http):calls.append(http);return httpx.Response(503,headers={'Retry-After':'30'},json={})
    async with httpx.AsyncClient(transport=httpx.MockTransport(failed)) as client:
        first=await runtime.work(settings,identity,client)
        second=await runtime.work(settings,identity,client)
        assert first['state']==second['state']=='original_retry_wait' and first['operation_id']==second['operation_id']
    assert len(calls)==1
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM jupiter_request').fetchone()==(1,)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            _,current=await ops.recover(conn,identity)
            assert current['state']==before


@pytest.mark.asyncio
async def test_armed_session_refuses_fixture_accounting_and_unbound_target_commit(settings,monkeypatch):
    settings,_,identity,when=await elapsed_session(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        with pytest.raises(psycopg.errors.RaiseException,match='fixture flows'):
            await ops.record_accounting(pool,settings,identity,uuid.uuid4(),{'kind':'cash_flow','direction':'deposit','lamports':'1'})
        async with pool.connection() as conn:book,_=await ops.recover(conn,identity)
        mint=str(Pubkey.new_unique());at=datetime.now(timezone.utc)
        target=shadow.Target(id=uuid.uuid4(),book_hash=book['book_hash'],feature_evidence_hash='b'*64,decision_at=at,
            available_at=at,ranked=[shadow.Ranked(mint=mint,pool=canonical_pool(mint),score='1')])
        with pytest.raises(psycopg.errors.RaiseException,match='atomic trusted decision'):
            await ops.record_target(pool,settings,identity,target)
        with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM shadow_event').fetchone()==(0,)


@pytest.mark.asyncio
async def test_separate_wallet_fences_share_research_lock_implementation_without_blocking_research_pause(settings):
    async with singleton(settings.database_dsn) as research:
        assert research
        async with singleton(settings.database_dsn,namespace=runtime.LOCK,key=-1) as first:
            assert first;await first.check()
            async with singleton(settings.database_dsn,namespace=runtime.LOCK,key=-1) as duplicate:assert duplicate is None
            async with singleton(settings.database_dsn,namespace=runtime.LOCK,key=-2) as other:
                assert other;await other.check()
