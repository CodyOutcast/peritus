import asyncio
import base64
import copy
from datetime import datetime,timezone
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
from peritus.execution import accounts,compute,final_simulate,simulate,simulation,transaction
from peritus.execution.jupiter import BuildEvidence
from peritus.operations.jupiter_requests import JupiterDeferred
from test_capture_boundary import install_grants,ROLE
from test_unsigned_simulation import ready,result_for
from test_instruction_analysis import LIMITS


async def measured(settings):
    settings,order,source,records,calls,respond=await ready(settings)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        original=await simulate.run(pool,settings,source,50000,client=client)
    assert original['state']=='completed'
    calls=[]
    def final_response(http):
        calls.append(http);payload=json.loads(http.content);method=payload['method']
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            row=conn.execute("SELECT * FROM execution_final_simulation WHERE state='running'").fetchone()
        assert row  # The distinct candidate must be durable before any RPC.
        candidate=compute.Derived.model_validate_json(json.dumps(row['prepared']))
        assert candidate.parent_candidate_hash==original['prepared'].digest
        if method=='getBlockHeight':value=100
        elif method=='getFeeForMessage':
            assert payload['params'][0]==candidate.message_base64
            value={'context':{'slot':1000},'value':9000}
        else:
            assert method=='simulateTransaction' and payload['params'][0]==candidate.transaction_base64
            ix=original['diagnostic']['result']['inner_instructions'][0]['instructions'][0]
            keys=[original['prepared'].resolved_accounts[index]['pubkey'] for index in ix['accounts']]
            value={'context':{'slot':1000},'value':result_for(candidate,records,base64.b64decode(ix['data_base64']),keys,with_rent=True)}
        return httpx.Response(200,json={'jsonrpc':'2.0','id':1,'result':value})
    return settings,order,original,calls,final_response


@pytest.mark.asyncio
async def test_distinct_final_candidate_is_persisted_before_rpc_and_reused_without_keys_or_new_measurement(settings):
    settings,order,original,calls,respond=await measured(settings)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        first=await final_simulate.run(pool,settings,uuid.UUID(original['id']),50000,client=client)
        assert first['state']=='completed',first
        assert first['prepared'].compute_units==120000 and first['prepared'].digest!=original['prepared'].digest
        assert first['diagnostic']['message_fee_lamports']=='9000' and original['diagnostic']['message_fee_lamports']=='47000'
        assert first['diagnostic']['version']=='unsigned_final_compute_diagnostic_v1'
        assert not first['diagnostic']['final_simulation_verified'] and not first['diagnostic']['fill_authorized']
        empty=settings.model_copy(update={'helius_api_key':SecretStr(''),'jupiter_api_key':SecretStr('')})
        assert await final_simulate.run(pool,empty,uuid.UUID(original['id']),50000,client=client)==first
        with pytest.raises(simulation.SimulationError,match='fee_policy_changed'):
            await final_simulate.run(pool,settings,uuid.UUID(original['id']),60000,client=client)
    assert len(calls)==3
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM execution_final_simulation').fetchone()
        assert row['candidate_hash']==first['prepared'].digest and row['ordinal']==1
        assert conn.execute('SELECT count(*) AS n FROM execution_simulation_attempt').fetchone()['n']==1
        assert conn.execute("SELECT (details->>'execution_calls')::int AS n FROM provider_cursor WHERE source LIKE 'helius_rpc_%'").fetchone()['n']==11
        for statement in ('DELETE FROM execution_final_simulation','TRUNCATE execution_final_simulation CASCADE',
            "UPDATE execution_final_simulation SET state='technical_failure'"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)
        changed=row|{'prepared':row['prepared']|{'wire_hash':'0'*64}}
        with pytest.raises(simulation.SimulationError,match='candidate_changed'):final_simulate.cached(changed)
        with pytest.raises(simulation.SimulationError,match='diagnostic_changed'):
            final_simulate.cached(row|{'diagnostic':row['diagnostic']|{'logs_count':123}})


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['node','units','fee'])
async def test_final_failure_is_terminal_and_cannot_be_retried_for_a_better_result(settings,fault):
    settings,order,original,calls,respond=await measured(settings)
    def failed(http):
        response=respond(http);body=json.loads(response.content);method=json.loads(http.content)['method']
        if method=='simulateTransaction':
            if fault=='node':body['result']['value']['err']={'InstructionError':[1,'ComputationalBudgetExceeded']}
            if fault=='units':body['result']['value']['unitsConsumed']=120001
        if method=='getFeeForMessage' and fault=='fee':body['result']['value']=60000
        return httpx.Response(200,json=body)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(failed)) as client:
        first=await final_simulate.run(pool,settings,uuid.UUID(original['id']),50000,client=client)
        assert first['state']=='rejected'
        assert first['error_code']=={'node':'node_or_pump_binding_failure','units':'invalid_simulation_result','fee':'AccountError'}[fault]
        count=len(calls)
        assert await final_simulate.run(pool,settings,uuid.UUID(original['id']),50000,client=client)==first
        assert len(calls)==count


@pytest.mark.asyncio
async def test_final_technical_failures_preserve_one_candidate_review_and_three_attempt_bound(settings,monkeypatch):
    settings,order,original,calls,respond=await measured(settings);attempted=[]
    def unavailable(http):
        attempted.append(http)
        raise httpx.ConnectError('fixture transport failure; never echo provider content')
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(unavailable)) as client:
        first=None
        for ordinal in range(1,4):
            row=await final_simulate.run(pool,settings,uuid.UUID(original['id']),50000,client=client)
            if first is None:first=row['prepared']
            assert row['state']=='technical_failure' and row['ordinal']==ordinal and row['prepared']==first
            assert await final_simulate.run(pool,settings,uuid.UUID(original['id']),50000,client=client)==row
            if ordinal==1:
                review=simulate.review_hash;monkeypatch.setattr(simulate,'review_hash',lambda _: '0'*64)
                with pytest.raises(simulation.SimulationError,match='review_changed'):
                    await final_simulate.run(pool,settings,uuid.UUID(original['id']),50000,client=client)
                monkeypatch.setattr(simulate,'review_hash',review)
            if ordinal<3:await asyncio.sleep((row['retry_at']-datetime.now(timezone.utc)).total_seconds()+.02)
        assert row['retry_at'] is None
    assert len(attempted)==3
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        rows=conn.execute('SELECT * FROM execution_final_simulation ORDER BY ordinal').fetchall()
        assert len(rows)==3 and len({row['candidate_hash'] for row in rows})==1
        assert 'fixture-key' not in json.dumps(rows,default=str)


@pytest.mark.asyncio
async def test_final_wallet_exclusion_cancellation_and_interrupted_restart_keep_original_candidate(settings):
    settings,order,original,calls,respond=await measured(settings);event=asyncio.Event()
    async def waiting(http):event.set();await asyncio.Event().wait()
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(waiting)) as client:
        task=asyncio.create_task(final_simulate.run(pool,settings,uuid.UUID(original['id']),50000,client=client))
        await asyncio.wait_for(event.wait(),2)
        with pytest.raises(JupiterDeferred,match='wallet_busy'):
            await final_simulate.run(pool,settings,uuid.UUID(original['id']),50000,client=client)
        with pytest.raises(JupiterDeferred,match='wallet_busy'):
            await simulate.run(pool,settings,uuid.UUID(original['probe_id']),50000,client=client)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM execution_final_simulation').fetchone()
        assert row['state']=='technical_failure' and row['error_code']=='CancelledError'
        prepared=row['prepared']
    await asyncio.sleep((row['retry_at']-datetime.now(timezone.utc)).total_seconds()+.02)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await final_simulate.run(pool,settings,uuid.UUID(original['id']),50000,client=client)
        assert result['state']=='completed' and result['ordinal']==2 and result['prepared'].model_dump(mode='json')==prepared


@pytest.mark.asyncio
async def test_final_stage_survives_actual_test_database_restore_without_refresh(settings,tmp_path,monkeypatch):
    settings,order,original,calls,respond=await measured(settings)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        expected=await final_simulate.run(pool,settings,uuid.UUID(original['id']),50000,client=client)
    dump=tmp_path/'final.dump'
    with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    checksum=hashlib.sha256(dump.read_bytes()).hexdigest()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    assert hashlib.sha256(dump.read_bytes()).hexdigest()==checksum
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    def forbidden(*args,**kwargs):raise AssertionError('Frozen final evidence cannot refresh')
    monkeypatch.setattr(compute,'derive',forbidden)
    empty=settings.model_copy(update={'helius_api_key':SecretStr(''),'jupiter_api_key':SecretStr('')})
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        assert await final_simulate.run(pool,empty,uuid.UUID(original['id']),50000,client=client)==expected
    with psycopg.connect(settings.database_dsn) as conn:
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0];conn.execute(sql)
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():
                conn.execute('ALTER TABLE execution_final_simulation DISABLE TRIGGER execution_final_guard');conn.execute(sql)


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_collector','peritus_check'])
def test_final_wires_and_diagnostics_are_private_and_upgrade_removes_stale_column_grants(settings,identity):
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            if identity in ('peritus_agent','peritus_research','peritus_lab'):
                conn.execute(f'GRANT UPDATE(diagnostic) ON execution_final_simulation TO {ROLE}')
            install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
            for statement in ('SELECT * FROM execution_final_simulation','INSERT INTO execution_final_simulation DEFAULT VALUES',
                "UPDATE execution_final_simulation SET diagnostic='{}'"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(statement)
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_sql_admission_binds_original_measurement_computed_limit_and_all_false_authority(settings):
    settings,order,original,calls,respond=await measured(settings)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        bank=conn.execute('SELECT * FROM execution_account_probe WHERE id=%s',(original['probe_id'],)).fetchone()
        request=conn.execute('SELECT evidence FROM jupiter_request WHERE id=%s',(bank['request_id'],)).fetchone()
        build=BuildEvidence.model_validate_json(json.dumps(request['evidence']))
        prepared=compute.derive(original['prepared'],original['diagnostic'],order,build,bank['packet'],LIMITS)
        def insert(value,**changes):
            values={'id':uuid.uuid4(),'measurement_id':original['id'],'wallet':order.wallet,'ordinal':1,
                'candidate_hash':prepared.digest,'review_hash':original['review_hash'],'prepared':Jsonb(value),
                'maximum_network_fee_lamports':50000,'state':'running'}|changes
            conn.execute('''INSERT INTO execution_final_simulation(id,measurement_id,wallet,ordinal,candidate_hash,
                review_hash,prepared,maximum_network_fee_lamports,state)
                VALUES(%(id)s,%(measurement_id)s,%(wallet)s,%(ordinal)s,%(candidate_hash)s,%(review_hash)s,
                    %(prepared)s,%(maximum_network_fee_lamports)s,%(state)s)''',values)
        for field,value in (('parent_candidate_hash','0'*64),('measurement_diagnostic_hash','0'*64),
            ('compute_units',120001),('measured_compute_units',99999),('safety_margin_capped',True),
            ('limits_hash','0'*64),('packet_hash','0'*64),('order_hash','0'*64),('unexpected_field',False),
            ('compute_policy','unreviewed'),('final_simulation_verified',True),('signing_authorized',True),
            ('submission_authorized',True),('fill_authorized',True),('simulation_verified',True)):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():insert(prepared.model_dump(mode='json')|{field:value})
        for changes in ({'wallet':'foreign'},{'ordinal':2},{'review_hash':'0'*64},{'maximum_network_fee_lamports':60000}):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():insert(prepared.model_dump(mode='json'),**changes)
        with pytest.raises(psycopg.errors.RaiseException):
            with conn.transaction():conn.execute('''INSERT INTO execution_simulation_attempt(id,probe_id,wallet,ordinal,candidate_hash,
                review_hash,prepared,maximum_network_fee_lamports,state) VALUES(%s,%s,%s,2,%s,%s,%s,50000,'running')''',
                (uuid.uuid4(),original['probe_id'],order.wallet,prepared.digest,original['review_hash'],Jsonb(prepared.model_dump(mode='json'))))
        identity=uuid.uuid4();insert(prepared.model_dump(mode='json'),id=identity)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        rpc=simulation.SimulationRPC(settings,pool,client,category='execution',maximum_response_bytes=2*1024**2)
        try:
            diagnostic=await simulation.observe(prepared,order,build,bank['packet'],LIMITS,rpc,50000,
                compute_source={'parent':original['prepared'],'diagnostic':original['diagnostic']})
        finally:await rpc.close()
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        for field,value in (('candidate_hash','0'*64),('version','unsigned_simulation_diagnostic_v1'),
            ('order_hash','0'*64),('packet_hash','0'*64),('effects_verified',True),('simulation_verified',True),
            ('final_simulation_verified',True),('fill_authorized',True),('signing_authorized',True),('submission_authorized',True),
            ('compute_derivation',diagnostic['compute_derivation']|{'compute_units':120001}),
            ('started_at',bank['started_at'].isoformat())):
            changed=diagnostic|{field:value}
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute('''UPDATE execution_final_simulation SET state='completed',diagnostic=%s,
                    diagnostic_hash=%s WHERE id=%s''',(Jsonb(changed),accounts.digest(changed),identity))
        for section in ('token_transfer_reconciliation','native_balance_reconciliation','actual_trade_bounds',
            'wallet_token_boundary','amm_economic_comparison','cpi_statements'):
            changed=copy.deepcopy(diagnostic);changed[section]['violations']=['changed']
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute('''UPDATE execution_final_simulation SET state='completed',diagnostic=%s,
                    diagnostic_hash=%s WHERE id=%s''',(Jsonb(changed),accounts.digest(changed),identity))
        conn.execute('''UPDATE execution_final_simulation SET state='completed',diagnostic=%s,diagnostic_hash=%s WHERE id=%s''',
            (Jsonb(diagnostic),accounts.digest(diagnostic),identity))
        assert conn.execute('SELECT state FROM execution_final_simulation WHERE id=%s',(identity,)).fetchone()['state']=='completed'
