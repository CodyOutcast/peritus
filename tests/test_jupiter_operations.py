import asyncio
from datetime import datetime,timedelta,timezone
import hashlib
from decimal import Decimal
import json
import subprocess
from pathlib import Path
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row
from pydantic import SecretStr
import pytest

from peritus.db import make_pool,migrate
from peritus.execution import quote_operations
from peritus.execution.jupiter import BuildOrder,BuildError
from peritus.operations.jupiter_requests import Requests,JupiterDeferred,JupiterPolicy,install_policy,rate_hint
from test_finalists import evidence
from test_jupiter_build import order,payload,Chunks
from test_capture_boundary import install_grants,ROLE


def policy(settings,**overrides):
    result=settings.model_copy(deep=True);result.policy['jupiter'].update(overrides)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        install_policy(conn,JupiterPolicy.model_validate(result.policy['jupiter']))
    return result


async def candidate(settings):
    request=order()
    settings=settings.model_copy(update={'trading_wallet_address':request.wallet,'jupiter_api_key':SecretStr('fixture-key')})
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            facts=await evidence(conn,settings)
            await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,verification_state,
                verified_graduation_at,verified_slot,pool,quote_mint) VALUES(%s,'fixture',now(),now(),'verified',now(),1,%s,%s)''',
                (request.mint,request.pool,request.parameters()['inputMint']))
        now=datetime.now(timezone.utc)
        request=BuildOrder.model_validate(request.model_dump()|{'source_hash':facts['source_hash'],'config_hash':facts['spec'].digest,
            'decision_at':now,'not_before':now,'expires_at':now+timedelta(seconds=90)})
        await quote_operations.admit(pool,settings,request,facts['run_id'],facts['variant_id'])
    return settings,request,facts


@pytest.mark.asyncio
async def test_request_count_commits_before_network_unknown_usage_stays_spent_and_capture_has_headroom(settings):
    settings=policy(settings,requests_per_minute=3,background_per_minute=1)
    async with make_pool(settings.database_dsn) as pool:
        requests=Requests(settings,pool)
        first=await requests.reserve('check')
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            assert conn.execute('SELECT calls,background FROM jupiter_usage').fetchone()=={'calls':1,'background':1}
            assert conn.execute('SELECT state FROM jupiter_request WHERE id=%s',(first['id'],)).fetchone()['state']=='reserved'
        await requests.finish(first,'unknown',error_code='interrupted')
        with pytest.raises(JupiterDeferred,match='rate_window'):await Requests(settings,pool).reserve('check')
        assert (await requests.reserve('price'))['category']=='price'
        assert (await requests.reserve('price'))['category']=='price'
        with pytest.raises(JupiterDeferred,match='rate_window'):await requests.reserve('price')
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT sum(calls),sum(background) FROM jupiter_usage').fetchone()==(3,1)
        assert conn.execute('SELECT count(*) FROM jupiter_request').fetchone()==(3,)


@pytest.mark.asyncio
async def test_concurrent_requests_share_one_quota_and_day_month_counters_do_not_reset_on_policy_change(settings):
    settings=policy(settings,requests_per_minute=5,background_per_minute=4,daily_limit=3,background_daily_limit=2,
        monthly_limit=10,background_monthly_limit=9)
    async with make_pool(settings.database_dsn) as pool:
        results=await asyncio.gather(*(Requests(settings,pool).reserve('check') for _ in range(3)),return_exceptions=True)
        assert sum(isinstance(v,JupiterDeferred) for v in results)==1
        assert (await Requests(settings,pool).reserve('price'))['category']=='price'
        with pytest.raises(JupiterDeferred,match='request_cap'):await Requests(settings,pool).reserve('price')
    changed=policy(settings,daily_limit=10,background_daily_limit=9,monthly_limit=3,background_monthly_limit=2)
    async with make_pool(settings.database_dsn) as pool:
        with pytest.raises(JupiterDeferred,match='request_cap'):await Requests(changed,pool).reserve('price')
        with pytest.raises(JupiterDeferred,match='policy_drift'):await Requests(settings,pool).reserve('price')
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT sum(calls) FROM jupiter_usage').fetchone()==(3,)
        assert conn.execute('SELECT count(*) FROM jupiter_policy').fetchone()==(3,)


@pytest.mark.asyncio
async def test_success_deduplicates_exact_build_and_preserves_private_evidence_and_quote_order_identity(settings):
    settings,request,facts=await candidate(settings);calls=[]
    def respond(http):
        calls.append(http)
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.execute("SELECT count(*) FROM jupiter_request WHERE state='reserved'").fetchone()==(1,)
            assert conn.execute('SELECT sum(calls) FROM jupiter_usage').fetchone()==(1,)
        return httpx.Response(200,json=payload(request))
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        before=await quote_operations.admit(pool,settings,request,facts['run_id'],facts['variant_id'])
        first=await quote_operations.run(pool,settings,request.operation_id,client)
        second=await quote_operations.run(pool,settings,request.operation_id,client)
        assert first==second and first['state']=='succeeded' and len(calls)==1
        assert await quote_operations.run(pool,settings.model_copy(update={'jupiter_api_key':SecretStr('')}),request.operation_id,client)==first
        assert not first['evidence'].fill_authorized and not first['evidence'].signing_authorized
        with pytest.raises(ValueError,match='immutable'):
            await quote_operations.admit(pool,settings,request.model_copy(update={'operation_id':uuid.uuid4()}),facts['run_id'],facts['variant_id'])
        with pytest.raises(ValueError,match='wallet'):
            await quote_operations.run(pool,settings.model_copy(update={'trading_wallet_address':'wrong'}),request.operation_id,client)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT * FROM jupiter_build_operation').fetchone()==before
        row=conn.execute('SELECT * FROM jupiter_request').fetchone()
        assert row['attempt']==1 and row['state']=='succeeded' and row['evidence_hash']==first['evidence'].digest
        assert row['evidence']['order_hash']==request.digest and 'fixture-key' not in json.dumps(row['evidence'])
        for statement in ("UPDATE jupiter_build_operation SET amount=amount+1",'DELETE FROM jupiter_build_operation',
            "UPDATE jupiter_request SET state='unknown'",'DELETE FROM jupiter_request','TRUNCATE jupiter_usage'):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)


@pytest.mark.asyncio
async def test_malformed_response_is_terminal_and_not_retried_or_refreshed(settings):
    settings,request,facts=await candidate(settings);calls=[]
    def respond(_):calls.append(True);return httpx.Response(200,json={'error':'fixture-key'})
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await quote_operations.run(pool,settings,request.operation_id,client)
        assert result['state']=='failed' and result['error_code']=='invalid_build_contract'
        assert (await quote_operations.run(pool,settings,request.operation_id,client))==result
        assert calls==[True]
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT http_status FROM jupiter_request').fetchone()==(200,)


@pytest.mark.asyncio
async def test_three_attempt_limit_survives_restart_and_backoff_cannot_be_skipped(settings):
    settings,request,facts=await candidate(settings);calls=[]
    def respond(_):calls.append(True);return httpx.Response(503)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        for ordinal in (1,2,3):
            async with make_pool(settings.database_dsn) as pool:
                result=await quote_operations.run(pool,settings,request.operation_id,client)
                assert result['attempt']==ordinal and result['state']=='failed'
                # Recreate the runner/pool immediately; this is not a fresh retry.
                assert (await quote_operations.run(pool,settings,request.operation_id,client))==result
            if ordinal<3:
                assert result['retry_at']>datetime.now(timezone.utc)
                await asyncio.sleep(max(0,(result['retry_at']-datetime.now(timezone.utc)).total_seconds())+.02)
        async with make_pool(settings.database_dsn) as pool:
            assert (await quote_operations.run(pool,settings,request.operation_id,client))==result
    assert len(calls)==3 and result['retry_at'] is None
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT sum(calls) FROM jupiter_usage').fetchone()==(3,)


@pytest.mark.asyncio
async def test_restart_turns_interruption_into_unknown_without_free_usage_or_immediate_retry(settings):
    settings,request,facts=await candidate(settings)
    async with make_pool(settings.database_dsn) as pool:
        first=await Requests(settings,pool).reserve('build',request.operation_id)
    calls=[]
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _:calls.append(True) or httpx.Response(200,json=payload(request)))) as client:
        result=await quote_operations.run(pool,settings,request.operation_id,client)
        assert result['state']=='unknown' and result['error_code']=='interrupted' and result['attempt']==1
        assert calls==[] and result['retry_at']>datetime.now(timezone.utc)
        await asyncio.sleep((result['retry_at']-datetime.now(timezone.utc)).total_seconds()+.02)
        assert (await quote_operations.run(pool,settings,request.operation_id,client))['attempt']==2
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT sum(calls) FROM jupiter_usage').fetchone()==(2,)
        with pytest.raises(psycopg.errors.RaiseException,match='immutable'):
            with conn.transaction():conn.execute("UPDATE jupiter_request SET state='succeeded' WHERE id=%s",(first['id'],))


@pytest.mark.asyncio
async def test_provider_backoff_applies_to_price_and_build_and_out_of_window_disables_retry(settings):
    settings,request,facts=await candidate(settings)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _:httpx.Response(429,headers={'x-ratelimit-reset':str(datetime.now(timezone.utc).timestamp()+180)}))) as client:
        result=await quote_operations.run(pool,settings,request.operation_id,client)
        assert result['state']=='failed' and result['retry_at'] is None
        with pytest.raises(JupiterDeferred,match='provider_backoff'):await Requests(settings,pool).reserve('price')
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM jupiter_request').fetchone()
        assert row['rate_wait_seconds']>=179 and not row['retryable']


@pytest.mark.asyncio
async def test_cancelled_build_closes_stream_marks_unknown_and_excludes_another_wallet_runner(settings):
    settings,request,facts=await candidate(settings);started=asyncio.Event()
    class Waiting(Chunks):
        async def __aiter__(self):
            started.set();await asyncio.Event().wait()
            yield b'{}'
    stream=Waiting([])
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _:httpx.Response(200,headers={'Content-Type':'application/json'},stream=stream))) as client:
        task=asyncio.create_task(quote_operations.run(pool,settings,request.operation_id,client))
        await asyncio.wait_for(started.wait(),2)
        with pytest.raises(JupiterDeferred,match='wallet_busy'):
            await quote_operations.run(pool,settings,request.operation_id,client)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    assert stream.closed
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM jupiter_request').fetchone()
        assert row['state']=='unknown' and row['retryable'] and row['error_code']=='interrupted'


@pytest.mark.parametrize('headers,status,wait,paused',[
    ({},200,None,False),({},429,1,False),({'Retry-After':'2'},503,2,False),
    ({'x-ratelimit-remaining':'0','x-ratelimit-reset':'1005'},200,5,False),
    ({'Retry-After':'2','x-ratelimit-reset':'1005'},429,5,False),
    ({'Retry-After':'bad'},429,1,True),({'Retry-After':'99999999'},429,None,True),
    ({'x-ratelimit-reset':'NaN'},429,None,True),({'x-ratelimit-remaining':'bad'},200,None,True)])
def test_rate_guidance_is_finite_conservative_and_combines_headers(headers,status,wait,paused):
    assert rate_hint(httpx.Headers(headers),status,datetime.fromtimestamp(1000,timezone.utc))=={'wait_seconds':wait,'paused':paused}


@pytest.mark.parametrize('identity,category,other',[('peritus_collector','price','check'),('peritus_check','check','price')])
def test_category_wrappers_work_without_exposing_tables_or_spending_other_categories(settings,identity,category,other):
    digest=JupiterPolicy.model_validate(settings.policy['jupiter']).digest
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            install_grants(conn,identity)
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            row=conn.execute(f'SELECT * FROM reserve_jupiter_{category}(%s)',(digest,)).fetchone()
            conn.execute(f'SELECT finish_jupiter_{category}(%s,%s,%s,%s,%s,%s)',(row['id'],'succeeded',200,None,None,False))
            for statement in ('SELECT * FROM jupiter_request','SELECT * FROM jupiter_build_operation',
                'UPDATE jupiter_gate SET paused=false','UPDATE jupiter_usage SET calls=0',
                'INSERT INTO jupiter_request DEFAULT VALUES',f"SELECT reserve_jupiter_{other}('{'0'*64}')",
                "SELECT reserve_jupiter_build(gen_random_uuid(),repeat('0',64))"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(statement)
        finally:conn.rollback()


@pytest.mark.parametrize('identity',['peritus_lab','peritus_agent','peritus_research'])
def test_untrusted_roles_have_no_quote_payload_policy_or_provider_operation_authority(settings,identity):
    from peritus.operations.boundary import database_checks
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            install_grants(conn,identity)
            assert database_checks(conn,{identity:ROLE})[identity]['passed']
            # Function EXECUTE leaks can spend quota without any table grant.
            conn.execute(f'GRANT EXECUTE ON FUNCTION reserve_jupiter_price(text) TO {ROLE}')
            assert not database_checks(conn,{identity:ROLE})[identity]['passed']
            conn.execute(f'REVOKE EXECUTE ON FUNCTION reserve_jupiter_price(text) FROM {ROLE}')
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            for statement in ('SELECT * FROM jupiter_request','SELECT * FROM jupiter_build_operation',
                'UPDATE jupiter_gate SET paused=false','UPDATE jupiter_usage SET calls=0',
                "SELECT reserve_jupiter_price(repeat('0',64))", "SELECT reserve_jupiter_check(repeat('0',64))"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(statement)
        finally:conn.rollback()


def test_security_definer_wrappers_cannot_be_redirected_by_temporary_tables(settings):
    digest=JupiterPolicy.model_validate(settings.policy['jupiter']).digest
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute('CREATE TEMP TABLE jupiter_gate AS SELECT false AS singleton')
            conn.execute('CREATE TEMP TABLE jupiter_usage AS SELECT 999999999 AS calls')
            conn.execute('CREATE TEMP TABLE jupiter_request AS SELECT 1 AS secret_price')
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            install_grants(conn,'peritus_collector')
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            assert conn.execute('SELECT category FROM reserve_jupiter_price(%s)',(digest,)).fetchone()==('price',)
            conn.execute('RESET ROLE')
            assert conn.execute('SELECT sum(calls) FROM public.jupiter_usage').fetchone()==(1,)
            assert conn.execute('SELECT calls FROM pg_temp.jupiter_usage').fetchone()==(999999999,)
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_invalid_rate_guidance_latches_pause_and_policy_sync_never_resets_it_or_usage(settings):
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _:httpx.Response(429,headers={'Retry-After':'invalid'}))) as client:
        with pytest.raises(JupiterDeferred,match='http_429'):await Requests(settings,pool).get('price',client,{})
        with pytest.raises(JupiterDeferred,match='provider_backoff'):await Requests(settings,pool).reserve('check')
    assert migrate(settings.database_dsn,Path('db/migrations'))==[]
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT paused FROM jupiter_gate').fetchone()==(True,)
        assert conn.execute('SELECT sum(calls) FROM jupiter_usage').fetchone()==(1,)


@pytest.mark.asyncio
async def test_admission_rejects_foreign_source_reference_wallet_amount_and_order_rebinding(settings):
    settings,request,facts=await candidate(settings)
    async with make_pool(settings.database_dsn) as pool:
        for changed in ({'source_hash':'0'*64},{'config_hash':'0'*64},{'amount':2_000_000_000},
            {'decision_at':request.decision_at-timedelta(seconds=30)}):
            new=BuildOrder.model_validate(request.model_dump()|{'operation_id':uuid.uuid4(),'order_id':uuid.uuid4()}|changed)
            with pytest.raises(psycopg.errors.RaiseException,match='admission'):
                await quote_operations.admit(pool,settings,new,facts['run_id'],facts['variant_id'])
        with pytest.raises(ValueError,match='immutable'):
            await quote_operations.admit(pool,settings,request.model_copy(update={'amount':request.amount+1}),facts['run_id'],facts['variant_id'])
        with pytest.raises(ValueError,match='wallet'):
            await quote_operations.admit(pool,settings.model_copy(update={'trading_wallet_address':'wrong'}),request,facts['run_id'],facts['variant_id'])
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM jupiter_build_operation').fetchone()==(1,)
        assert conn.execute('SELECT count(*) FROM jupiter_request').fetchone()==(0,)


@pytest.mark.asyncio
async def test_sql_admission_rejects_fractional_raw_units_and_unlinked_completed_source(settings):
    settings,request,facts=await candidate(settings)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        original=conn.execute('SELECT * FROM jupiter_build_operation').fetchone()
        row=original|{'id':uuid.uuid4(),'order_id':uuid.uuid4(),'request_hash':'0'*64,'amount':Decimal('1.5')}
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():conn.execute('INSERT INTO jupiter_build_operation('+','.join(row)+') VALUES('+','.join(['%s']*len(row))+')',list(row.values()))
        # Owner-only fixture mutation in peritus_test simulates an old run with
        # no primary variant. Missing linkage must be false, not SQL NULL.
        assert conn.info.dbname=='peritus_test'
        with conn.transaction(force_rollback=True):
            conn.execute('ALTER TABLE research_run DISABLE TRIGGER USER')
            conn.execute('UPDATE research_run SET variant_id=NULL WHERE id=%s',(facts['run_id'],))
            conn.execute('ALTER TABLE research_run ENABLE TRIGGER USER')
            row=original|{'id':uuid.uuid4(),'order_id':uuid.uuid4(),'request_hash':'1'*64}
            with pytest.raises(psycopg.errors.RaiseException,match='admission'):
                with conn.transaction():conn.execute('INSERT INTO jupiter_build_operation('+','.join(row)+') VALUES('+','.join(['%s']*len(row))+')',list(row.values()))


@pytest.mark.asyncio
async def test_expired_success_and_admission_reuse_original_evidence_without_refresh(settings):
    settings,request,facts=await candidate(settings)
    # Create a second action with a near-term quote window; no table/clock guard
    # overrides are used to simulate expiry.
    now=datetime.now(timezone.utc)
    short=BuildOrder.model_validate(request.model_dump()|{'operation_id':uuid.uuid4(),'order_id':uuid.uuid4(),
        'decision_at':now,'not_before':now,'expires_at':now+timedelta(seconds=1)})
    calls=[]
    def respond(_):calls.append(True);return httpx.Response(200,json=payload(short))
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        await quote_operations.admit(pool,settings,short,facts['run_id'],facts['variant_id'])
        first=await quote_operations.run(pool,settings,short.operation_id,client)
        await asyncio.sleep(max(0,(short.expires_at-datetime.now(timezone.utc)).total_seconds())+.02)
        assert await quote_operations.admit(pool,settings,short,facts['run_id'],facts['variant_id'])
        second=await quote_operations.run(pool,settings,short.operation_id,client)
        assert second==first|{'expired':True} and len(calls)==1


@pytest.mark.asyncio
async def test_sql_completion_cannot_authorize_fill_or_invent_future_timing(settings):
    settings,request,facts=await candidate(settings)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _:httpx.Response(200,json=payload(request)))) as client:
        reservation=await Requests(settings,pool).reserve('build',request.operation_id)
        from peritus.execution.jupiter import build_once
        valid=await build_once(request,settings.jupiter_api_key,client)
        for change in ({'fill_authorized':True},{'request_started_at':None},
            {'received_at':request.expires_at.isoformat()}):
            data=valid.model_dump(mode='json')|change
            with psycopg.connect(settings.database_dsn) as conn:
                with pytest.raises(psycopg.errors.RaiseException,match='evidence_binding'):
                    with conn.transaction():conn.execute('SELECT finish_jupiter_build(%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                        (reservation['id'],'succeeded',200,None,False,None,False,psycopg.types.json.Jsonb(data),'0'*64))
        await Requests(settings,pool).finish(reservation,'succeeded',http_status=200,evidence=valid)


@pytest.mark.asyncio
async def test_price_uses_same_quota_bounded_stream_and_never_follows_redirect_or_retries(settings):
    calls=[];stream=Chunks([b'x'*65536,b'x'])
    def respond(http):
        calls.append(http)
        with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT sum(calls) FROM jupiter_usage').fetchone()[0]>=1
        return httpx.Response(200,stream=stream)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(JupiterDeferred,match='response_limit'):await Requests(settings,pool).get('price',client,{})
    assert stream.closed and len(calls)==1
    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT state FROM jupiter_request').fetchone()==('failed',)


@pytest.mark.asyncio
async def test_database_quota_reservation_failure_prevents_all_network_io(settings):
    settings=policy(settings,requests_per_minute=2,background_per_minute=0)
    calls=[]
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _:calls.append(True) or httpx.Response(200))) as client:
        with pytest.raises(JupiterDeferred,match='rate_window'):await Requests(settings,pool).get('check',client,{})
    assert calls==[]


@pytest.mark.asyncio
async def test_evaluator_can_use_build_wrappers_but_cannot_reset_usage_gate_or_policy(settings):
    settings,request,facts=await candidate(settings)
    digest=JupiterPolicy.model_validate(settings.policy['jupiter']).digest
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_evaluator')
            conn.execute(f'SET LOCAL ROLE {ROLE}')
            row=conn.execute('SELECT * FROM reserve_jupiter_build(%s,%s)',(request.operation_id,digest)).fetchone()
            conn.execute('SELECT finish_jupiter_build(%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                (row['id'],'unknown',None,'interrupted',True,None,False,None,None))
            assert conn.execute('SELECT * FROM jupiter_request').fetchone()['state']=='unknown'
            for statement in ('UPDATE jupiter_usage SET calls=0','UPDATE jupiter_gate SET paused=false',
                "SELECT reserve_jupiter_price(repeat('0',64))",'UPDATE jupiter_build_operation SET amount=1'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(statement)
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_quote_and_shared_usage_survive_actual_isolated_dump_restore_without_another_call(settings,tmp_path):
    settings,request,facts=await candidate(settings);calls=[]
    def respond(_):calls.append(True);return httpx.Response(200,json=payload(request))
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        first=await quote_operations.run(pool,settings,request.operation_id,client)
    dump=tmp_path/'quote.dump'
    with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    digest=hashlib.sha256(dump.read_bytes()).hexdigest()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    assert hashlib.sha256(dump.read_bytes()).hexdigest()==digest
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        assert await quote_operations.run(pool,settings,request.operation_id,client)==first
    assert calls==[True]
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT sum(calls) FROM jupiter_usage').fetchone()==(1,)
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0]
        conn.execute(sql)
        # A dump with altered usage cannot pass the prepared restore assertion.
        with pytest.raises(psycopg.errors.RaiseException,match='usage was lost'):
            with conn.transaction():
                conn.execute('UPDATE jupiter_usage SET calls=calls+1');conn.execute(sql)
