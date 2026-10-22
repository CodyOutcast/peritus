import asyncio
import copy
from datetime import datetime,timezone
import json
import hashlib
import subprocess
from pathlib import Path
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import SecretStr
import pytest

from peritus.db import make_pool
from peritus.execution import probe,quote_operations
from peritus.execution.accounts import AccountError
from peritus.execution.instructions import Limits
from peritus.operations.jupiter_requests import JupiterDeferred
from test_account_evidence import FakeRPC,fixture_state,native_accounts
from test_capture_boundary import install_grants,ROLE
from test_instruction_analysis import bundle,LIMITS
from test_jupiter_operations import candidate
from test_jupiter_build import Chunks


async def prepared(settings):
    settings,request,facts=await candidate(settings)
    policy=copy.deepcopy(settings.policy);policy['capture']['rpc_interval_seconds']=0
    settings=settings.model_copy(update={'policy':policy,'helius_api_key':SecretStr('fixture-read-key')})
    _,body=bundle(request=request,base_program=native_accounts()[request.mint]['owner'])
    records,_=fixture_state(request,body);fake=FakeRPC(records);calls=[]
    def respond(http):
        calls.append(http)
        if http.method=='GET':return httpx.Response(200,json=body)
        payload=json.loads(http.content)
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            row=conn.execute("SELECT * FROM execution_account_probe WHERE state='running'").fetchone()
            assert row is not None  # Attempt committed before network.
            usage=conn.execute("SELECT details FROM provider_cursor WHERE source LIKE 'helius_rpc_%'").fetchone()
            assert usage['details']['execution_calls']>=1
        return httpx.Response(200,json={'jsonrpc':'2.0','id':1,'result':fake.response(payload['method'],payload['params'])})
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await quote_operations.run(pool,settings,request.operation_id,client)
    assert result['state']=='succeeded'
    return settings,request,facts,result,records,calls,respond


@pytest.mark.asyncio
async def test_bound_probe_commits_before_rpc_freezes_packet_and_deduplicates_without_keys(settings):
    settings,order,facts,quote,records,calls,respond=await prepared(settings)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await probe.run(pool,settings,uuid.UUID(quote['request_id']),LIMITS,client=client)
        assert result['state']=='completed' and result['report']['core_state_verified']
        assert not result['report']['instructions_validated'] and not result['report']['signing_authorized']
        empty=settings.model_copy(update={'helius_api_key':SecretStr(''),'jupiter_api_key':SecretStr('')})
        assert await probe.run(pool,empty,uuid.UUID(quote['request_id']),LIMITS,client=client)==result
        with pytest.raises(AccountError,match='review_changed'):
            await probe.run(pool,empty,uuid.UUID(quote['request_id']),Limits(1400000,40000,3000000),client=client)
    assert len(calls)==6  # one build, five separate quota-counted account reads
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM execution_account_probe').fetchone()
        assert row['ordinal']==1 and row['packet_hash']==result['report']['packet_hash']
        assert row['packet']['order_hash']==order.digest and row['build_hash']==quote['evidence'].digest
        assert 'fixture-read-key' not in json.dumps(row['packet'])
        for statement in ('DELETE FROM execution_account_probe','TRUNCATE execution_account_probe CASCADE',
            "UPDATE execution_account_probe SET state='technical_failure'","UPDATE execution_account_probe SET packet_hash=repeat('0',64)"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)


@pytest.mark.asyncio
async def test_rejected_state_retains_original_packet_without_requerying_improved_balances(settings):
    settings,order,facts,quote,records,calls,respond=await prepared(settings)
    original=records[order.wallet];records[order.wallet]=None
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await probe.run(pool,settings,uuid.UUID(quote['request_id']),LIMITS,client=client)
        assert result['state']=='rejected' and result['error_code']=='wallet_system_identity'
        records[order.wallet]=original
        assert await probe.run(pool,settings,uuid.UUID(quote['request_id']),LIMITS,client=client)==result
    assert len(calls)==6
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM execution_account_probe').fetchone();assert row['packet'] and row['report'] is None


@pytest.mark.asyncio
async def test_technical_failures_have_three_attempt_bound_original_review_and_visible_interruption(settings):
    settings,order,facts,quote,records,calls,respond=await prepared(settings);request_id=uuid.UUID(quote['request_id'])
    attempted=[]
    def fail(http):attempted.append(http);raise httpx.ReadTimeout('fixture-read-key authenticated URL')
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
        for ordinal in (1,2,3):
            result=await probe.run(pool,settings,request_id,LIMITS,client=client)
            assert result['state']=='technical_failure' and result['ordinal']==ordinal and result['error_code']=='RPCError'
            assert await probe.run(pool,settings,request_id,LIMITS,client=client)==result
            if ordinal==1:
                with pytest.raises(AccountError,match='review_changed'):
                    await probe.run(pool,settings,request_id,Limits(1400000,40000,3000000),client=client)
            if ordinal<3:await asyncio.sleep((result['retry_at']-datetime.now(timezone.utc)).total_seconds()+.02)
        assert await probe.run(pool,settings,request_id,LIMITS,client=client)==result
    assert len(attempted)==3
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM execution_account_probe').fetchone()['n']==3
        row=conn.execute("SELECT details FROM provider_cursor WHERE source LIKE 'helius_rpc_%'").fetchone()
        assert row['details']['execution_calls']==3


@pytest.mark.asyncio
async def test_cancellation_and_wallet_exclusion_keep_attempt_and_spend(settings):
    settings,order,facts,quote,records,calls,respond=await prepared(settings);event=asyncio.Event()
    class Waiting(Chunks):
        async def __aiter__(self):
            event.set();await asyncio.Event().wait();yield b'{}'
    stream=Waiting([])
    def wait(_):return httpx.Response(200,stream=stream)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(wait)) as client:
        task=asyncio.create_task(probe.run(pool,settings,uuid.UUID(quote['request_id']),LIMITS,client=client))
        await asyncio.wait_for(event.wait(),2)
        with pytest.raises(JupiterDeferred,match='wallet_busy'):
            await quote_operations.run(pool,settings,order.operation_id,client)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    assert stream.closed
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM execution_account_probe').fetchone()
        assert row['state']=='technical_failure' and row['error_code']=='CancelledError'


@pytest.mark.parametrize('identity',['peritus_lab','peritus_agent','peritus_research','peritus_collector','peritus_check'])
def test_probe_packets_private_and_only_fixed_evaluator_can_write(settings,identity):
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            if identity in ('peritus_lab','peritus_agent','peritus_research'):
                conn.execute(f'GRANT UPDATE(report) ON execution_account_probe TO {ROLE}')
            install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
            for statement in ('SELECT * FROM execution_account_probe','INSERT INTO execution_account_probe DEFAULT VALUES',
                "UPDATE execution_account_probe SET state='completed'"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(statement)
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_probe_packet_survives_actual_isolated_db_restore_with_no_new_rpc(settings,tmp_path):
    settings,order,facts,quote,records,calls,respond=await prepared(settings);request_id=uuid.UUID(quote['request_id'])
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await probe.run(pool,settings,request_id,LIMITS,client=client)
    dump=tmp_path/'probe.dump'
    with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    expected=hashlib.sha256(dump.read_bytes()).hexdigest()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    assert hashlib.sha256(dump.read_bytes()).hexdigest()==expected
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    def forbidden(_):raise AssertionError('Frozen probe must never query again')
    empty=settings.model_copy(update={'helius_api_key':SecretStr(''),'jupiter_api_key':SecretStr('')})
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        assert await probe.run(pool,empty,request_id,LIMITS,client=client)==result
    assert len(calls)==6
    with psycopg.connect(settings.database_dsn) as conn:
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0]
        conn.execute(sql)
        assert conn.execute('SELECT count(*) FROM execution_account_probe').fetchone()==(1,)
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():
                conn.execute('ALTER TABLE execution_account_probe DISABLE TRIGGER execution_probe_guard');conn.execute(sql)


@pytest.mark.asyncio
async def test_dead_runner_is_fenced_and_new_probe_cannot_skip_its_persisted_backoff(settings):
    settings,order,facts,quote,records,calls,respond=await prepared(settings);request_id=uuid.UUID(quote['request_id'])
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('''INSERT INTO execution_account_probe(id,request_id,wallet,ordinal,build_hash,review_hash,limits,state)
            VALUES(%s,%s,%s,1,%s,%s,%s,'running')''',(uuid.uuid4(),request_id,order.wallet,quote['evidence'].digest,
                probe.review_identity(settings.config_file.parent),Jsonb(vars(LIMITS))))
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await probe.run(pool,settings,request_id,LIMITS,client=client)
        assert result['state']=='technical_failure' and result['error_code']=='InterruptedProbe'
        assert len(calls)==1 and result['retry_at']>datetime.now(timezone.utc)
        await asyncio.sleep((result['retry_at']-datetime.now(timezone.utc)).total_seconds()+.02)
        result=await probe.run(pool,settings,request_id,LIMITS,client=client)
        assert result['state']=='completed' and result['ordinal']==2 and len(calls)==6
