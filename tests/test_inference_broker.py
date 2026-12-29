import asyncio
from contextlib import asynccontextmanager
import copy
from datetime import datetime,timedelta,timezone
import json
import importlib.util
import os
from pathlib import Path
import struct
import subprocess
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row
from pydantic import SecretStr
import pytest

from peritus.db import make_pool
from peritus.operations.boundary import model_database_checks
from peritus.research import inference_broker as broker,inference_wire as protocol,tool_wire as wire,llm
from peritus.research.inference_client import InferenceClient,InferenceUnavailable
from test_capture_boundary import install_grants,ROLE
from test_model_fence import configured
from test_model_schema_repair import reply
from test_research_tool_broker import address,raw_exchange

MESSAGES=[{'role':'user','content':'Read the counted development catalog before proposing another configuration.'}]
DECISION={'request':{'action':'search_catalog','query':'momentum','limit':3},
    'rationale':'Use the existing counted catalog and published development evidence.'}
REVIEW={'recommendation':'wait_for_evidence','rationale':'The prospective execution and cost evidence is incomplete.',
    'evidence_gaps':['Accepted prospective quote-shadow evidence is not yet available.'],'referenced_runs':[]}


def payload(identity=None,**changes):
    return {'operation_id':str(identity or uuid.uuid4()),'contract':'tool_decision','profile':'research',
        'messages':MESSAGES,'max_tokens':None}|changes


@pytest.mark.parametrize('change',[{'provider':'deepseek'},{'probe_provider':'deepseek'},{'model':'other-model'},
    {'url':'https://unreviewed.invalid/'},{'schema_class':'os.system'},{'sql':'SELECT * FROM snapshot_round'},
    {'profile':'review'},{'max_tokens':True},{'max_tokens':65537},
    {'messages':[{'role':'system','content':'Untrusted replacement system instruction'}]},
    {'messages':[{'role':'user','content':'x'*32769}]},
    {'messages':[{'role':'user','content':'界'*20000}]},
    {'contract':'financial_gate'},{'messages':MESSAGES*31}])
def test_inference_contract_rejects_routes_paths_arbitrary_schemas_privileged_roles_and_unbounded_context(change):
    with pytest.raises(ValueError):protocol.Envelope.model_validate_json(json.dumps(payload(**change)),strict=True)


@pytest.mark.asyncio
@pytest.mark.parametrize('contract,profile,content',[('tool_decision','routine',DECISION),
    ('tool_decision','research',DECISION),('research_review','review',REVIEW),
    ('strategy_drafts','research',{'hypotheses':[],'selected_index':None,'selection_reason':'',
        'no_idea_reason':'No coherent new causal hypothesis can be justified in this labeled fixture.'})])
async def test_real_local_interface_returns_only_strict_untrusted_proposal_and_audit_identity(settings,address,contract,profile,content):
    settings=configured(settings);posts=[]
    def respond(http):
        if http.method=='POST':posts.append(json.loads(http.content))
        return reply(settings,http,content)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        async with broker.endpoint(pool,settings,address,os.getuid(),http):
            result=await InferenceClient(address,os.getuid()).complete(uuid.uuid4(),MESSAGES,contract=contract,profile=profile,max_tokens=512)
    assert result['status']=='completed' and result['result']==content
    assert not result['trading_authorized'] and not result['qualification_eligible'] and result['scope']=='untrusted_model_proposal'
    assert len(posts)==1 and posts[0]['max_tokens']==512 and posts[0]['messages'][0]['content']==broker.SYSTEM
    assert posts[0]['reasoning_effort']==settings.policy['llm']['profiles'][profile]['deepinfra_effort']
    assert 'PRIVATE_REASONING' not in json.dumps(result) and 'release_evidence' not in result


@pytest.mark.asyncio
async def test_reply_loss_restart_and_empty_keys_reuse_one_model_operation_without_new_provider_io(settings,address,monkeypatch):
    settings=configured(settings);identity=uuid.uuid4();calls=[];write=wire.write
    def respond(http):calls.append(http);return reply(settings,http,DECISION)
    async def lost(writer,value,limit,timeout=5):
        if value.get('status')=='completed':raise ConnectionResetError('Synthetic reply loss after durable result')
        await write(writer,value,limit,timeout)
    client=InferenceClient(address,os.getuid())
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        with monkeypatch.context() as patch:
            patch.setattr(wire,'write',lost)
            async with broker.endpoint(pool,settings,address,os.getuid(),http):
                with pytest.raises(InferenceUnavailable):await client.complete(identity,MESSAGES)
        paid=len(calls);empty=settings.model_copy(update={'deepinfra_api_key':SecretStr(''),'deepseek_api_key':SecretStr('')})
        async with broker.endpoint(pool,empty,address,os.getuid(),http):
            first=await client.complete(identity,MESSAGES);assert first==await client.complete(identity,MESSAGES)
            assert first['status']=='completed' and len(calls)==paid
            changed=await client.complete(identity,[{'role':'user','content':'Different original task; do not reuse this ID.'}])
            assert changed['status']=='failed' and len(calls)==paid
            assert await client.complete(identity,MESSAGES)==first
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM llm_request').fetchone()[0]==1
        assert conn.execute('SELECT count(*) FROM model_operation').fetchone()[0]==1


@pytest.mark.asyncio
async def test_shutdown_keeps_unknown_charge_and_original_retry_deadline_across_broker_restart(settings,address):
    settings=configured(settings);identity=uuid.uuid4();entered=asyncio.Event();posts=[]
    async def waiting(http):
        if http.method=='POST':posts.append(http);entered.set();await asyncio.Event().wait()
        return reply(settings,http,DECISION)
    client=InferenceClient(address,os.getuid())
    async with make_pool(settings.database_dsn) as pool:
        async with httpx.AsyncClient(transport=httpx.MockTransport(waiting)) as http:
            async with broker.endpoint(pool,settings,address,os.getuid(),http):
                pending=asyncio.create_task(client.complete(identity,MESSAGES));await asyncio.wait_for(entered.wait(),2)
            with pytest.raises(InferenceUnavailable):await pending
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            request=conn.execute('SELECT * FROM llm_request').fetchone();operation=conn.execute('SELECT * FROM model_operation').fetchone()
            assert request['state']=='unknown' and request['cost_usd'] is None and request['reserved_usd']>0
            assert operation['state']=='interrupted' and operation['retry_at']>datetime.now(timezone.utc)
        def resumed(http):
            if http.method=='POST':posts.append(http)
            return reply(settings,http,DECISION)
        async with httpx.AsyncClient(transport=httpx.MockTransport(resumed)) as http:
            async with broker.endpoint(pool,settings,address,os.getuid(),http):
                wait=await client.complete(identity,MESSAGES)
                assert wait['status']=='waiting' and wait['code']=='model_deferred' and len(posts)==1
                assert datetime.fromisoformat(wait['retry_at'])==operation['retry_at']
                await asyncio.sleep(max(0,(operation['retry_at']-datetime.now(timezone.utc)).total_seconds())+.02)
                assert (await client.complete(identity,MESSAGES))['status']=='completed' and len(posts)==2


@pytest.mark.asyncio
async def test_schema_correction_remains_one_of_original_route_slots_and_invalid_output_never_becomes_context(settings,address):
    settings=configured(settings);posts=[]
    def respond(http):
        if http.method=='POST':
            posts.append(json.loads(http.content))
            if len(posts)==1:return reply(settings,http,{'request':{'action':'shell','command':'UNTRUSTED_REPAIR_DATA'},'rationale':'Never run this string'})
        return reply(settings,http,DECISION)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        async with broker.endpoint(pool,settings,address,os.getuid(),http):
            result=await InferenceClient(address,os.getuid()).complete(uuid.uuid4(),MESSAGES)
    assert result['status']=='completed' and len(posts)==2
    assert 'required_schema' in posts[-1]['messages'][-1]['content']
    assert 'UNTRUSTED_REPAIR_DATA' not in json.dumps(posts[-1])
    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM model_schema_repair').fetchone()[0]==1


@pytest.mark.asyncio
@pytest.mark.parametrize('cap',['daily','monthly'])
async def test_budget_wait_exposes_conservative_reset_without_provider_post_or_raw_error(settings,address,cap):
    settings=configured(settings);policy=copy.deepcopy(settings.policy);policy['llm'][cap+'_budget_usd']=0
    settings=settings.model_copy(update={'policy':policy});posts=[];calls=[];identity=uuid.uuid4()
    def respond(http):
        calls.append(http)
        if http.method=='POST':posts.append(http)
        return reply(settings,http,DECISION)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        async with broker.endpoint(pool,settings,address,os.getuid(),http):
            value=await InferenceClient(address,os.getuid()).complete(identity,MESSAGES)
        count=len(calls)
        async with broker.endpoint(pool,settings,address,os.getuid(),http):
            assert await InferenceClient(address,os.getuid()).complete(identity,MESSAGES)==value
        assert len(calls)==count
    assert value['status']=='waiting' and value['code']=='budget_exhausted' and not posts
    reset=datetime.fromisoformat(value['retry_at']);now=datetime.now(timezone.utc)
    assert reset>now and reset.hour==reset.minute==reset.second==0
    assert (reset.date()==now.date()+timedelta(days=1)) if cap=='daily' else (reset.day==1 and reset.month!=now.month)


@pytest.mark.asyncio
async def test_local_busy_and_real_nonmatching_peer_never_start_another_model_request(settings,address):
    settings=configured(settings);entered=asyncio.Event();release=asyncio.Event();posts=[]
    async def waiting(http):
        if http.method=='POST':posts.append(http);entered.set();await release.wait()
        return reply(settings,http,DECISION)
    client=InferenceClient(address,os.getuid())
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(waiting)) as http:
        async with broker.endpoint(pool,settings,address,os.getuid(),http):
            first=asyncio.create_task(client.complete(uuid.uuid4(),MESSAGES));await asyncio.wait_for(entered.wait(),2)
            busy=await client.complete(uuid.uuid4(),MESSAGES)
            assert busy['status']=='busy' and len(posts)==1
            release.set();assert (await first)['status']=='completed'
        async with broker.endpoint(pool,settings,address,os.getuid()+1,http):
            with pytest.raises(InferenceUnavailable):await client.complete(uuid.uuid4(),MESSAGES)
        assert len(posts)==1


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['authority','contract','operation_id','schema','peer'])
async def test_client_rejects_mutated_identity_scope_schema_or_peer(settings,address,monkeypatch,fault):
    settings=configured(settings);write=wire.write
    async def altered(writer,value,limit,timeout=5):
        if value.get('status')=='completed':
            value=copy.deepcopy(value)
            if fault=='authority':value['qualification_eligible']=True
            if fault=='contract':value['provenance']['response_contract_hash']='0'*64
            if fault=='operation_id':value['operation_id']=str(uuid.uuid4())
            if fault=='schema':value['result']['request']['action']='sign_transaction'
        await write(writer,value,limit,timeout)
    monkeypatch.setattr(wire,'write',altered)
    if fault=='peer':
        peer=wire.peer_uid
        monkeypatch.setattr(wire,'peer_uid',lambda writer:peer(writer)+int(bool(writer.get_extra_info('peername'))))
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(lambda http:reply(settings,http,DECISION))) as http:
        async with broker.endpoint(pool,settings,address,os.getuid(),http):
            with pytest.raises(InferenceUnavailable):await InferenceClient(address,os.getuid()).complete(uuid.uuid4(),MESSAGES)


@pytest.mark.asyncio
@pytest.mark.parametrize('frame',[struct.pack('!I',protocol.REQUEST_LIMIT+1),struct.pack('!I',2)+b'{}trailing',
    struct.pack('!I',13)+b'{"a":1,"a":2}'])
async def test_malformed_inference_frames_do_not_reserve_spend(settings,address,frame):
    def forbidden_http(_):raise AssertionError('Invalid frame reached provider traffic')
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(forbidden_http)) as http:
        async with broker.endpoint(pool,settings,address,os.getuid(),http):assert await raw_exchange(address,frame)==b''
    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM llm_request').fetchone()[0]==0


@pytest.mark.asyncio
@pytest.mark.parametrize('repair',[False,True])
async def test_model_identity_can_use_real_router_with_only_model_table_grants(settings,address,repair):
    settings=configured(settings)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        conn.execute(f'GRANT SELECT(selected_pools) ON snapshot_round TO {ROLE}')
        conn.execute(f'GRANT SELECT ON control,research_tool_call TO {ROLE}')
        install_grants(conn,'peritus_model')
        checks=model_database_checks(conn,ROLE)
        assert not checks['non_model_tables_accessible'] and checks['model_records_accessible']
        assert checks['passed']
        conn.execute(f'GRANT CREATE ON SCHEMA public TO {ROLE}')
        assert model_database_checks(conn,ROLE)['schema_or_database_creation'] and not model_database_checks(conn,ROLE)['passed']
        conn.execute(f'REVOKE CREATE ON SCHEMA public FROM {ROLE}')
        conn.execute(f'GRANT UPDATE(request_hash) ON model_operation TO {ROLE}')
        assert model_database_checks(conn,ROLE)['unexpected_model_mutations']
        conn.execute(f'REVOKE UPDATE(request_hash) ON model_operation FROM {ROLE}')
    async with make_pool(settings.database_dsn) as pool:
        class ModelPool:
            @asynccontextmanager
            async def connection(self):
                async with pool.connection() as conn:
                    await conn.execute(f'SET ROLE {ROLE}');await conn.commit()
                    try:yield conn
                    except BaseException:await conn.rollback();raise
                    else:await conn.commit()
                    finally:await conn.execute('RESET ROLE');await conn.commit()
        posts=[]
        def respond(http):
            if http.method=='POST':
                posts.append(http)
                if repair and len(posts)==1:return reply(settings,http,DECISION|{'rationale':4})
            return reply(settings,http,DECISION)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            async with broker.endpoint(ModelPool(),settings,address,os.getuid(),http):
                assert (await InferenceClient(address,os.getuid()).complete(uuid.uuid4(),MESSAGES))['status']=='completed'
        assert len(posts)==(2 if repair else 1)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute(f'SET LOCAL ROLE {ROLE}')
        for table in ('control','market','snapshot_round','research_tool_call','research_job_archive','evaluation_run'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute('SELECT * FROM '+table)


def test_graph_environment_has_no_keys_and_key_free_evaluator_does_not_inherit_model_or_capture_secrets():
    spec=importlib.util.spec_from_file_location('peritus_test_configure','deploy/configure.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    common={'PERITUS_CONFIG_FILE':'/reviewed/config','PERITUS_DATA_DIR':'/reviewed/data','HELIUS_API_KEY':'must-drop'}
    values={key:'fixture-only' for key in ('DEEPINFRA_API_KEY','DEEPSEEK_API_KEY','UNIFUNCS_API_KEY','COS_SECRET_KEY','HELIUS_API_KEY',
        'JUPITER_API_KEY','PERITUS_SIGNER_KEYPAIR_FILE','PERITUS_DASHBOARD_SESSION_SECRET')}
    environments=module.research_environments(common,values)
    base={'PERITUS_CONFIG_FILE','PERITUS_DATA_DIR','PERITUS_DATABASE_DSN'}
    for name in ('research.env','evaluate.env','finalist.env'):assert set(environments[name])==base
    assert set(environments['model.env'])==base|{'DEEPINFRA_API_KEY','DEEPSEEK_API_KEY','UNIFUNCS_API_KEY'}
    assert 'user=peritus_model' in environments['model.env']['PERITUS_DATABASE_DSN']


def test_agent_client_imports_no_private_database_router_or_settings_module():
    code="import sys;from peritus.research.inference_client import InferenceClient;assert not any(name in sys.modules for name in ('psycopg','peritus.db','peritus.settings','peritus.research.llm','peritus.research.inference_broker'))"
    subprocess.run(['.venv/bin/python','-c',code],check=True,capture_output=True,timeout=5)


@pytest.mark.asyncio
async def test_real_guard_backend_loss_returns_unknown_status_and_keeps_original_operation(settings,address):
    settings=configured(settings);entered=asyncio.Event();posts=[];identity=uuid.uuid4()
    async def waiting(http):
        if http.method=='POST':posts.append(http);entered.set();await asyncio.Event().wait()
        return reply(settings,http,DECISION)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(waiting)) as http:
        async with broker.endpoint(pool,settings,address,os.getuid(),http):
            pending=asyncio.create_task(InferenceClient(address,os.getuid()).complete(identity,MESSAGES))
            await asyncio.wait_for(entered.wait(),2)
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                assert conn.info.dbname=='peritus_test'
                row=conn.execute('''SELECT l.pid FROM pg_locks l JOIN pg_database d ON d.oid=l.database
                    WHERE d.datname='peritus_test' AND l.locktype='advisory' AND l.classid=0 AND l.objid=71933532
                    AND l.objsubid=1 AND l.granted''').fetchone()
                assert row and conn.execute('SELECT pg_terminate_backend(%s)',(row['pid'],)).fetchone()['pg_terminate_backend']
            value=await asyncio.wait_for(pending,3)
            assert value['status']=='unavailable' and value['code']=='model_unavailable' and len(posts)==1
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM llm_request WHERE task_id=%s',(identity,)).fetchone()
        assert row['cost_usd'] is None and row['reserved_usd']>0


@pytest.mark.asyncio
async def test_budget_deadline_survives_actual_dump_restore_and_sql_cannot_resume_early(settings,address,monkeypatch,tmp_path):
    settings=configured(settings);policy=copy.deepcopy(settings.policy);policy['llm']['daily_budget_usd']=0
    settings=settings.model_copy(update={'policy':policy});identity=uuid.uuid4()
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(lambda http:reply(settings,http,DECISION))) as http:
        async with broker.endpoint(pool,settings,address,os.getuid(),http):
            first=await InferenceClient(address,os.getuid()).complete(identity,MESSAGES)
    dump=tmp_path/'inference-budget.dump'
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        for statement in ("UPDATE model_operation SET state='running'",'DELETE FROM model_budget_wait',
            "UPDATE model_budget_wait SET wait_until=clock_timestamp()",'TRUNCATE model_budget_wait CASCADE'):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    def forbidden_http(_):raise AssertionError('Budget wait cannot repeat release/model I/O before its original reset')
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(forbidden_http)) as http:
        async with broker.endpoint(pool,settings,address,os.getuid(),http):
            assert await InferenceClient(address,os.getuid()).complete(identity,MESSAGES)==first
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM llm_request').fetchone()[0]==0
        assert conn.execute('SELECT count(*) FROM model_budget_wait').fetchone()[0]==1
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0];conn.execute(sql)
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():conn.execute('ALTER TABLE model_budget_wait DISABLE TRIGGER model_budget_wait_guard');conn.execute(sql)


@pytest.mark.asyncio
async def test_router_primary_primary_fallback_allowance_is_unchanged_through_inference_interface(settings,address,monkeypatch):
    settings=configured(settings).model_copy(update={'deepseek_api_key':SecretStr('fixture-fallback')});posts=[]
    monkeypatch.setattr(llm.model_protocol,'retry_delay',lambda *args:0);monkeypatch.setattr(llm.random,'random',lambda:0)
    def respond(http):
        if http.method=='POST':
            posts.append(http.url.host)
            if len(posts)<3:return httpx.Response(503)
        return reply(settings,http,DECISION)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        async with broker.endpoint(pool,settings,address,os.getuid(),http):
            value=await InferenceClient(address,os.getuid()).complete(uuid.uuid4(),MESSAGES)
    assert value['status']=='completed' and value['provenance']['provider']=='deepseek'
    assert posts==['api.deepinfra.com','api.deepinfra.com','api.deepseek.com']


@pytest.mark.asyncio
async def test_inference_timeout_preserves_unknown_charge_and_resumable_operation(settings,address,monkeypatch):
    settings=configured(settings);identity=uuid.uuid4()
    async def waiting(http):
        if http.method=='POST':await asyncio.Event().wait()
        return reply(settings,http,DECISION)
    monkeypatch.setattr(protocol,'CALL_TIMEOUT',.15)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(waiting)) as http:
        async with broker.endpoint(pool,settings,address,os.getuid(),http):
            value=await InferenceClient(address,os.getuid()).complete(identity,MESSAGES)
    assert value['status']=='unavailable' and value['code']=='model_timeout'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM llm_request WHERE task_id=%s',(identity,)).fetchone()
        assert row['state']=='unknown' and row['cost_usd'] is None and row['reserved_usd']>0


@pytest.mark.asyncio
async def test_max_review_window_defers_before_reserving_retry_and_resumes_original(settings,address,monkeypatch):
    settings=configured(settings)
    identity=uuid.uuid4()
    posts=[]
    def respond(http):
        if http.method=='GET':return reply(settings,http,REVIEW)
        assert http.extensions['timeout']['read']==600
        posts.append(json.loads(http.content))
        response=reply(settings,http,{} if len(posts)==1 else REVIEW).json()
        response['choices'][0]['message']['reasoning_content']='PRIVATE_REASONING'*18000
        return httpx.Response(200,json=response)
    client=InferenceClient(address,os.getuid())
    async def review():
        return await client.complete(identity,MESSAGES,contract='research_review',profile='review',max_tokens=65536)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        async with broker.endpoint(pool,settings,address,os.getuid(),http):
            with monkeypatch.context() as patch:
                patch.setattr(protocol,'CALL_TIMEOUT',620)
                first=await review()
            assert first['status']=='waiting' and first['code']=='model_deferred' and first['retry_at']
            async with pool.connection() as conn:
                rows=await (await conn.execute('SELECT route_slot FROM llm_request WHERE task_id=%s',(identity,))).fetchall()
                stored=await (await conn.execute('SELECT retry_at FROM model_operation WHERE id=%s',(identity,))).fetchone()
            assert rows==[{'route_slot':1}]
            assert datetime.fromisoformat(first['retry_at'])==stored['retry_at']
            assert (await review())['status']=='waiting' and len(posts)==1
            await asyncio.sleep(max(0,(stored['retry_at']-datetime.now(timezone.utc)).total_seconds())+.05)
            done=await review()
            assert done['status']=='completed' and done['result']==REVIEW and done==await review()
            assert 'PRIVATE_REASONING' not in json.dumps(done)
            assert [body['max_tokens'] for body in posts]==[65536,65536]
            async with pool.connection() as conn:
                rows=await (await conn.execute('SELECT route_slot,validation_state FROM llm_request WHERE task_id=%s ORDER BY route_slot',(identity,))).fetchall()
            assert [tuple(r.values()) for r in rows]==[(1,'schema_invalid'),(2,'valid')]
