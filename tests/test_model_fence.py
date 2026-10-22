import asyncio
import copy
from datetime import datetime,timezone
from pathlib import Path
import subprocess
import uuid
import httpx
import psycopg
from psycopg.rows import dict_row
from pydantic import SecretStr
import pytest

from peritus.db import make_pool
from peritus.research.llm import ModelRouter,ModelBusy,ModelDeferred,LLMError
from test_capture_boundary import install_grants,ROLE
from test_providers import MESSAGES


def configured(settings):
    return settings.model_copy(update={'deepinfra_api_key':SecretStr('fixture-primary')})


def response(settings,http):
    if http.method=='GET':return httpx.Response(200,json={'model_name':settings.policy['llm']['deepinfra_model']})
    return httpx.Response(200,json={'model':settings.policy['llm']['deepinfra_model'],
        'usage':{'prompt_tokens':10,'completion_tokens':5},
        'choices':[{'finish_reason':'stop','message':{'content':'{"ok":true}'}}]})


@pytest.mark.asyncio
async def test_different_router_instances_share_database_fence_before_any_second_provider_io(settings):
    settings=configured(settings);entered=asyncio.Event();release=asyncio.Event();calls=[]
    async def waiting(http):
        calls.append(http)
        if http.method=='POST':entered.set();await release.wait()
        return response(settings,http)
    async with make_pool(settings.database_dsn) as first,make_pool(settings.database_dsn) as second:
        async with httpx.AsyncClient(transport=httpx.MockTransport(waiting)) as client:
            task=asyncio.create_task(ModelRouter(settings,first,client).complete(MESSAGES))
            try:
                await asyncio.wait_for(entered.wait(),2)
                before=len(calls)
                with pytest.raises(ModelBusy):await ModelRouter(settings,second,client).complete(MESSAGES)
                assert len(calls)==before
            finally:release.set()
            assert (await task)['result']=={'ok':True}
            assert (await ModelRouter(settings,second,client).complete(MESSAGES))['result']=={'ok':True}
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute("SELECT count(*) AS n FROM llm_request WHERE state='completed'").fetchone()['n']==2


@pytest.mark.asyncio
async def test_cancellation_preserves_unknown_paid_allowance_and_releases_serial_fence(settings):
    settings=configured(settings);entered=asyncio.Event()
    async def waiting(http):
        if http.method=='POST':entered.set();await asyncio.Event().wait()
        return response(settings,http)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(waiting)) as client:
        task=asyncio.create_task(ModelRouter(settings,pool,client).complete(MESSAGES))
        await asyncio.wait_for(entered.wait(),2);task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            row=conn.execute('SELECT * FROM llm_request').fetchone()
            assert row['state']=='unknown' and row['cost_usd'] is None and row['reserved_usd']>0
            assert conn.execute('SELECT pg_try_advisory_lock(71933532) AS locked').fetchone()['locked']
            conn.execute('SELECT pg_advisory_unlock(71933532)')


@pytest.mark.asyncio
async def test_lost_database_fence_cancels_paid_io_and_new_owner_retains_interrupted_charge(settings):
    settings=configured(settings);entered=asyncio.Event();cancelled=asyncio.Event();posts=[]
    async def waiting(http):
        if http.method=='POST':
            posts.append(http);entered.set()
            try:await asyncio.Event().wait()
            finally:cancelled.set()
        return response(settings,http)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(waiting)) as client:
        task=asyncio.create_task(ModelRouter(settings,pool,client).complete(MESSAGES))
        await asyncio.wait_for(entered.wait(),2)
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            assert conn.info.dbname=='peritus_test'
            pid=conn.execute('''SELECT pid FROM pg_locks WHERE locktype='advisory' AND classid=0 AND objid=71933532
                AND database=(SELECT oid FROM pg_database WHERE datname=current_database()) AND granted''').fetchone()['pid']
            assert conn.execute('SELECT pg_terminate_backend(%s) AS stopped',(pid,)).fetchone()['stopped']
        with pytest.raises(LLMError,match='connection lost'):await asyncio.wait_for(task,3)
        assert cancelled.is_set() and len(posts)==1
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(lambda http:response(settings,http))) as client:
        assert (await ModelRouter(settings,pool,client).complete(MESSAGES))['result']=={'ok':True}
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        rows=conn.execute('SELECT * FROM llm_request ORDER BY created_at').fetchall()
        assert [row['state'] for row in rows]==['unknown','completed']
        assert rows[0]['reserved_usd']>0 and rows[0]['cost_usd'] is None


@pytest.mark.asyncio
async def test_completed_logical_operation_reuses_one_result_without_keys_or_provider_release_queries(settings):
    settings=configured(settings);identity=uuid.uuid4();calls=[]
    def respond(http):calls.append(http);return response(settings,http)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        first=await ModelRouter(settings,pool,client).complete(MESSAGES,operation_id=identity)
        assert first['operation_id']==str(identity)
        count=len(calls)
        empty=settings.model_copy(update={'deepinfra_api_key':SecretStr(''),'deepseek_api_key':SecretStr('')})
        assert await ModelRouter(empty,pool,client).complete(MESSAGES,operation_id=identity)==first
        assert len(calls)==count
        with pytest.raises(LLMError,match='immutable'):
            await ModelRouter(settings,pool,client).complete([{'role':'user','content':'Different question'}],operation_id=identity)
        policy=copy.deepcopy(settings.policy);policy['llm']['profiles']['research']['max_tokens']-=1
        with pytest.raises(LLMError,match='immutable'):
            await ModelRouter(settings.model_copy(update={'policy':policy}),pool,client).complete(MESSAGES,operation_id=identity)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM llm_request').fetchone()['n']==1
        assert conn.execute('SELECT state FROM model_operation').fetchone()['state']=='completed'
        for statement in ("UPDATE model_operation SET state='interrupted'",'DELETE FROM model_operation','TRUNCATE model_operation CASCADE',
            "UPDATE llm_request SET cost_usd=0",'DELETE FROM llm_request','TRUNCATE llm_request CASCADE'):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)


@pytest.mark.asyncio
async def test_interrupted_logical_operation_keeps_original_three_slots_backoff_and_single_fallback_across_instances(settings):
    settings=configured(settings).model_copy(update={'deepseek_api_key':SecretStr('fixture-fallback')})
    identity=uuid.uuid4();posts=[]
    for slot in range(1,4):
        entered=asyncio.Event()
        async def waiting(http):
            if http.method=='GET':
                return response(settings,http) if http.url.host=='api.deepinfra.com' else httpx.Response(200,text='DeepSeek-V4.1-Flash-1017')
            posts.append(http.url.host);entered.set();await asyncio.Event().wait()
        async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(waiting)) as client:
            task=asyncio.create_task(ModelRouter(settings,pool,client).complete(MESSAGES,operation_id=identity))
            await asyncio.wait_for(entered.wait(),2);task.cancel()
            with pytest.raises(asyncio.CancelledError):await task
            if slot<3:
                before=len(posts)
                with pytest.raises(ModelDeferred):await ModelRouter(settings,pool,client).complete(MESSAGES,operation_id=identity)
                assert len(posts)==before
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            operation=conn.execute('SELECT * FROM model_operation').fetchone()
            rows=conn.execute('SELECT * FROM llm_request ORDER BY route_slot').fetchall()
            assert operation['state']=='interrupted' and [row['route_slot'] for row in rows]==list(range(1,slot+1))
            assert all(row['state']=='unknown' and row['cost_usd'] is None and row['reserved_usd']>0 for row in rows)
        if slot<3:await asyncio.sleep((operation['retry_at']-datetime.now(timezone.utc)).total_seconds()+.02)
    assert posts==['api.deepinfra.com','api.deepinfra.com','api.deepseek.com']
    def forbidden(http):raise AssertionError('Exhausted logical model request cannot refresh')
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        for _ in range(2):
            with pytest.raises(LLMError):await ModelRouter(settings,pool,client).complete(MESSAGES,operation_id=identity)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM llm_request').fetchone()['n']==3
        assert conn.execute('SELECT state FROM model_operation').fetchone()['state']=='failed'


@pytest.mark.asyncio
async def test_failed_configuration_is_not_retried_by_checkpoint_replay(settings):
    settings=configured(settings);identity=uuid.uuid4();posts=[]
    def rejected(http):
        if http.method=='GET':return response(settings,http)
        posts.append(http);return httpx.Response(422)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(rejected)) as client:
        with pytest.raises(LLMError,match='configuration rejected'):await ModelRouter(settings,pool,client).complete(MESSAGES,operation_id=identity)
        with pytest.raises(LLMError,match='terminally failed'):await ModelRouter(settings,pool,client).complete(MESSAGES,operation_id=identity)
    assert len(posts)==1


@pytest.mark.asyncio
async def test_cached_model_response_corruption_is_refused_without_provider_io(settings):
    settings=configured(settings);identity=uuid.uuid4()
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(lambda http:response(settings,http))) as client:
        await ModelRouter(settings,pool,client).complete(MESSAGES,operation_id=identity)
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.info.dbname=='peritus_test'
            conn.execute('ALTER TABLE model_operation DISABLE TRIGGER model_operation_guard')
            conn.execute("UPDATE model_operation SET result=jsonb_set(result,'{result}','{\"changed\":true}')")
            conn.execute('ALTER TABLE model_operation ENABLE TRIGGER model_operation_guard')
        def forbidden(http):raise AssertionError('Corrupt result must not be refreshed')
        async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as no_io:
            with pytest.raises(LLMError,match='checksum changed'):
                await ModelRouter(settings,pool,no_io).complete(MESSAGES,operation_id=identity)


@pytest.mark.asyncio
async def test_logical_result_and_paid_spend_survive_actual_isolated_restore_without_provider_calls(settings,tmp_path):
    settings=configured(settings);identity=uuid.uuid4()
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(lambda http:response(settings,http))) as client:
        expected=await ModelRouter(settings,pool,client).complete(MESSAGES,operation_id=identity)
    dump=tmp_path/'model.dump'
    with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    def forbidden(http):raise AssertionError('Completed model operation must not refresh')
    empty=settings.model_copy(update={'deepinfra_api_key':SecretStr(''),'deepseek_api_key':SecretStr('')})
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        assert await ModelRouter(empty,pool,client).complete(MESSAGES,operation_id=identity)==expected
    with psycopg.connect(settings.database_dsn) as conn:
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0];conn.execute(sql)
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():conn.execute('ALTER TABLE model_operation DISABLE TRIGGER model_operation_guard');conn.execute(sql)


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_collector'])
def test_structured_model_results_are_private_and_stale_column_grants_are_removed(settings,identity):
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            conn.execute(f'GRANT SELECT(result),UPDATE(result) ON model_operation TO {ROLE}')
            install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
            for statement in ('SELECT result FROM model_operation','INSERT INTO model_operation DEFAULT VALUES',
                "UPDATE model_operation SET result='{}'"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(statement)
        finally:conn.rollback()
