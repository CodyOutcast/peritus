import asyncio
import base64
import copy
from datetime import datetime,timedelta,timezone
import hashlib
import json
from pathlib import Path
import subprocess
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import SecretStr
import pytest

from peritus.db import make_pool
from peritus.execution import programs,program_probe,program_evidence,probe,quote_operations,accounts
from peritus.execution.instructions import JUPITER
from peritus.execution.jupiter import BuildEvidence
from peritus.operations.jupiter_requests import JupiterDeferred
from test_capture_boundary import install_grants,ROLE
from test_jupiter_operations import candidate
from test_program_deployments import program_fixture,bytes_change
from test_instruction_analysis import LIMITS
from test_account_evidence import FakeRPC
from test_jupiter_build import Chunks


async def ready(settings):
    settings,order,facts=await candidate(settings)
    policy=copy.deepcopy(settings.policy);policy['capture']['rpc_interval_seconds']=0
    policy['collection']['local_disk_floor_bytes']=1024**2
    settings=settings.model_copy(update={'policy':policy,'helius_api_key':SecretStr('fixture-key')})
    _,build,core,review,packet,rpc=await program_fixture(request=order);calls=[]
    body=build.build.model_dump(mode='json');body['addressesByLookupTableAddress']=body['addressesByLookupTableAddress'] or {}
    def respond(http):
        calls.append(http)
        if http.method=='GET':return httpx.Response(200,json=body)
        payload=json.loads(http.content);method,params=payload['method'],payload['params']
        if method=='getMultipleAccounts' and params[0]==programs.query_keys(review):
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                running=conn.execute("SELECT * FROM execution_program_probe WHERE state='running'").fetchone()
                assert running and running['review_hash']==review.digest
        if method=='getMultipleAccounts' and params[1].get('dataSlice'):
            rows=[]
            for key in params[0]:
                value=copy.deepcopy(rpc.records[key]);value['data'][0]=base64.b64encode(accounts.data(value)[:36]).decode();rows.append(value)
            value={'context':{'slot':1000},'value':rows}
        else:value=rpc.response(method,params)
        return httpx.Response(200,json={'result':value})
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        quote=await quote_operations.run(pool,settings,order.operation_id,client)
        source=await probe.run(pool,settings,uuid.UUID(quote['request_id']),LIMITS,client=client)
        assert source['state']=='completed'
    return settings,order,uuid.UUID(source['id']),review,rpc.records,calls,respond


@pytest.mark.asyncio
async def test_private_program_probe_freezes_review_before_rpc_and_deduplicates_without_keys(settings):
    settings,order,source,review,records,calls,respond=await ready(settings)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await program_probe.run(pool,settings,source,review,client=client)
        assert result['state']=='completed' and result['report']['bpf_binary_identities_verified']
        assert not result['report']['program_binaries_verified'] and not result['report']['fill_authorized']
        empty=settings.model_copy(update={'helius_api_key':SecretStr('')})
        assert await program_probe.run(pool,empty,source,review,client=client)==result
        with pytest.raises(programs.ProgramError,match='pins_changed'):
            await program_probe.run(pool,empty,source,review.model_copy(update={'review_evidence_hash':'0'*64}),client=client)
    assert len(calls)==7
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM execution_program_probe').fetchone()
        assert row['review_hash']==review.digest and row['report']['review_hash']==review.digest
        assert row['ordinal']==1 and row['packet_hash']==result['report']['packet_hash']
        assert row['packet']['version']=='independent_program_code_ref_v1'
        assert all('data_ref' in value and 'data' not in value for value in row['packet']['bank']['values'])
        assert 'fixture-key' not in json.dumps(row,default=str)
        assert conn.execute("SELECT (details->>'execution_calls')::int AS n FROM provider_cursor WHERE source LIKE 'helius_rpc_%'").fetchone()['n']==6
        for statement in ('DELETE FROM execution_program_probe','TRUNCATE execution_program_probe CASCADE',
            "UPDATE execution_program_probe SET state='technical_failure'","UPDATE execution_program_probe SET review_hash=repeat('0',64)"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)


@pytest.mark.asyncio
async def test_unreviewed_upgrade_retains_evidence_and_never_repins_or_queries_improved_program(settings):
    settings,order,source,review,records,calls,respond=await ready(settings);key=review.pins[JUPITER].programdata
    original=records[key];records[key]=bytes_change(original,4,(991).to_bytes(8,'little'))
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await program_probe.run(pool,settings,source,review,client=client)
        assert result['state']=='rejected' and result['error_code']=='unreviewed_deployment_or_upgrade_authority'
        records[key]=original
        assert await program_probe.run(pool,settings,source,review,client=client)==result
    assert len(calls)==7
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM execution_program_probe').fetchone()
        assert row['packet'] is not None and row['report'] is None


@pytest.mark.asyncio
async def test_program_technical_retries_and_review_version_are_frozen_with_shared_usage(settings,monkeypatch):
    settings,order,source,review,records,calls,respond=await ready(settings);attempted=[]
    def failed(http):attempted.append(http);raise httpx.ReadTimeout('fixture-key provider URL')
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(failed)) as client:
        for ordinal in range(1,4):
            result=await program_probe.run(pool,settings,source,review,client=client)
            assert result['state']=='technical_failure' and result['ordinal']==ordinal and result['error_code']=='RPCError'
            assert await program_probe.run(pool,settings,source,review,client=client)==result
            if ordinal==1:
                with monkeypatch.context() as patch:
                    patch.setattr(program_probe,'verifier_identity',lambda _: '0'*64)
                    with pytest.raises(programs.ProgramError,match='verifier_changed'):await program_probe.run(pool,settings,source,review,client=client)
            if ordinal<3:await asyncio.sleep((result['retry_at']-datetime.now(timezone.utc)).total_seconds()+.02)
        assert result['retry_at'] is None
    assert len(attempted)==3


@pytest.mark.asyncio
async def test_low_disk_stops_program_read_before_attempt_or_provider_spend(settings):
    settings,order,source,review,records,calls,respond=await ready(settings)
    policy=copy.deepcopy(settings.policy);policy['collection']['local_disk_floor_bytes']=10**20
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(JupiterDeferred,match='low_disk'):
            await program_probe.run(pool,settings.model_copy(update={'policy':policy}),source,review,client=client)
    assert len(calls)==6
    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM execution_program_probe').fetchone()==(0,)


@pytest.mark.asyncio
async def test_cancelled_code_read_preserves_spend_and_wallet_fence(settings):
    settings,order,source,review,records,calls,respond=await ready(settings);event=asyncio.Event()
    class Waiting(Chunks):
        async def __aiter__(self):event.set();await asyncio.Event().wait();yield b'{}'
    stream=Waiting([])
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _:httpx.Response(200,stream=stream))) as client:
        task=asyncio.create_task(program_probe.run(pool,settings,source,review,client=client));await asyncio.wait_for(event.wait(),2)
        with pytest.raises(JupiterDeferred,match='wallet_busy'):await quote_operations.run(pool,settings,order.operation_id,client)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        result=await program_probe.run(pool,settings,source,review,client=client)
        assert result['state']=='technical_failure' and result['error_code']=='CancelledError'
    assert stream.closed


@pytest.mark.asyncio
async def test_program_packet_survives_actual_test_db_restore_and_reuses_frozen_result(settings,tmp_path,monkeypatch):
    settings,order,source,review,records,calls,respond=await ready(settings)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await program_probe.run(pool,settings,source,review,client=client)
    dump=tmp_path/'programs.dump'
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
    def forbidden(*args,**kwargs):raise AssertionError('Restored program identity must not refresh or infer new pins')
    monkeypatch.setattr(programs,'gather',forbidden)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        assert await program_probe.run(pool,settings.model_copy(update={'helius_api_key':SecretStr('')}),source,review,client=client)==result
    assert len(calls)==7
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM execution_program_probe').fetchone()
        assert row['review']==review.model_dump(mode='json') and accounts.digest(row['packet'])==result['report']['packet_hash']
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0]
        conn.execute(sql)
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():
                conn.execute('ALTER TABLE execution_program_probe DISABLE TRIGGER execution_program_guard');conn.execute(sql)
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():
                conn.execute('ALTER TABLE execution_program_data DISABLE TRIGGER execution_program_data_permanent');conn.execute(sql)
    async with make_pool(settings.database_dsn) as pool,pool.connection() as conn:
        restored=await program_evidence.restore(conn,row['packet'])
        assert accounts.digest(restored)==result['report']['full_packet_hash']


@pytest.mark.asyncio
async def test_program_sql_refuses_native_runtime_or_financial_promotion_and_fences_dead_runner(settings):
    settings,order,source,review,records,calls,respond=await ready(settings);identity=uuid.uuid4()
    version=program_probe.verifier_identity(settings.config_file.parent)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        core=conn.execute('SELECT * FROM execution_account_probe WHERE id=%s',(source,)).fetchone()
        raw=conn.execute('SELECT evidence FROM jupiter_request WHERE id=%s',(core['request_id'],)).fetchone()['evidence']
        build=BuildEvidence.model_validate_json(json.dumps(raw))
        conn.execute('''INSERT INTO execution_program_probe(id,probe_id,wallet,ordinal,review_hash,review,verifier_hash,state)
            VALUES(%s,%s,%s,1,%s,%s,%s,'running')''',(identity,source,order.wallet,review.digest,
                Jsonb(review.model_dump(mode='json')),version))
    packet=await programs.gather(order,build,core['packet'],LIMITS,review,FakeRPC(records))
    report=programs.verify(order,build,core['packet'],LIMITS,review,packet);report['verifier_hash']=version
    async with make_pool(settings.database_dsn) as pool,pool.connection() as conn:
        stored=await program_evidence.store(conn,packet)
    report=report|{'packet_hash':accounts.digest(stored),'full_packet_hash':accounts.digest(packet)}
    with psycopg.connect(settings.database_dsn) as conn:
        for field in ('native_runtime_binary_verified','program_binaries_verified','effects_verified',
            'instructions_validated','simulation_verified','fill_authorized','signing_authorized','submission_authorized'):
            forged=report|{field:True}
            with pytest.raises(psycopg.errors.RaiseException,match='cannot grant'):
                with conn.transaction():conn.execute('''UPDATE execution_program_probe SET state='completed',
                    packet=%s,packet_hash=%s,report=%s,report_hash=%s WHERE id=%s''',
                    (Jsonb(stored),accounts.digest(stored),Jsonb(forged),accounts.digest(forged),identity))
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        first=await program_probe.run(pool,settings,source,review,client=client)
        assert first['state']=='technical_failure' and first['error_code']=='InterruptedProgramProbe' and len(calls)==6
        await asyncio.sleep((first['retry_at']-datetime.now(timezone.utc)).total_seconds()+.02)
        second=await program_probe.run(pool,settings,source,review,client=client)
        assert second['state']=='completed' and second['ordinal']==2 and len(calls)==7


@pytest.mark.asyncio
async def test_program_bytes_are_losslessly_deduplicated_and_enforced_by_database_checksum_and_permanence(settings):
    settings,order,source,review,records,calls,respond=await ready(settings)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await program_probe.run(pool,settings,source,review,client=client)
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT packet FROM execution_program_probe')).fetchone()
            original=await program_evidence.restore(conn,row['packet'])
            before=await (await conn.execute('SELECT count(*) AS n,sum(byte_size) AS bytes FROM execution_program_data')).fetchone()
            second=await program_evidence.store(conn,original|{'received_at':datetime.now(timezone.utc).isoformat()})
            after=await (await conn.execute('SELECT count(*) AS n,sum(byte_size) AS bytes FROM execution_program_data')).fetchone()
            assert before==after and before['n']>0
            assert second['full_packet_hash']!=row['packet']['full_packet_hash']
            assert accounts.digest(original)==result['report']['full_packet_hash']
            corrupted=copy.deepcopy(row['packet']);corrupted['bank']['values'][0]['data_ref']='0'*64
            with pytest.raises(programs.ProgramError,match='changed_or_missing'):await program_evidence.restore(conn,corrupted)
            corrupted=copy.deepcopy(row['packet']);corrupted['bank']['values'][0]['lamports']+=1
            with pytest.raises(programs.ProgramError,match='changed_or_missing'):await program_evidence.restore(conn,corrupted)
    with psycopg.connect(settings.database_dsn) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():conn.execute('INSERT INTO execution_program_data(data_sha256,byte_size,data) VALUES(%s,4,%s)',('0'*64,b'code'))
        for statement in ('DELETE FROM execution_program_data','TRUNCATE execution_program_data','UPDATE execution_program_data SET data=data'):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)


@pytest.mark.asyncio
async def test_code_observation_which_crosses_original_deadline_is_terminal_without_invalid_packet_or_retry(settings,monkeypatch):
    settings,order,source,review,records,calls,respond=await ready(settings)
    start=datetime.now(timezone.utc);clocks=iter([start,start+timedelta(seconds=11)])
    class Clock:
        @staticmethod
        def now(_):return next(clocks)
    monkeypatch.setattr(programs,'datetime',Clock)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await program_probe.run(pool,settings,source,review,client=client)
        assert result['state']=='rejected' and result['error_code']=='stale_program_observation'
        assert result['retry_at'] is None
        assert await program_probe.run(pool,settings,source,review,client=client)==result
    assert len(calls)==7
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT packet,report FROM execution_program_probe').fetchone()
        assert row=={'packet':None,'report':None}


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_collector','peritus_check'])
def test_full_program_code_packets_and_manifest_writes_are_private(settings,identity):
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            if identity in ('peritus_agent','peritus_research','peritus_lab'):conn.execute(f'GRANT UPDATE(report) ON execution_program_probe TO {ROLE}')
            conn.execute(f'GRANT SELECT(data),UPDATE(data) ON execution_program_data TO {ROLE}')
            install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
            for statement in ('SELECT * FROM execution_program_probe','INSERT INTO execution_program_probe DEFAULT VALUES',
                "UPDATE execution_program_probe SET review='{}'"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(statement)
            for statement in ('SELECT data FROM execution_program_data','INSERT INTO execution_program_data DEFAULT VALUES',
                'UPDATE execution_program_data SET data=data'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(statement)
        finally:conn.rollback()
