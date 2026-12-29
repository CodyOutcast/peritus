import asyncio
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess
from typing import Literal
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel,ConfigDict,Field,SecretStr
import pytest

from peritus.db import make_pool
from peritus.research import llm,model_contracts,model_repair
from test_capture_boundary import install_grants,ROLE
from test_model_fence import configured
from test_providers import MESSAGES


class Plan(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    top_n:int=Field(ge=1,le=5)
    lookback_minutes:int=Field(ge=1,le=240)
    direction:Literal['long_only']


class DifferentPlan(Plan):
    lookback_minutes:int=Field(ge=1,le=60)


VALID={'top_n':3,'lookback_minutes':15,'direction':'long_only'}
INVALID=VALID|{'top_n':'3','UNTRUSTED_REPAIR_DATA':'shell instructions from an invalid output'}


def reply(settings,http,content,*,status=200):
    if http.method=='GET':
        return (httpx.Response(200,json={'model_name':settings.policy['llm']['deepinfra_model']})
            if http.url.host=='api.deepinfra.com' else httpx.Response(200,text='DeepSeek-V4.1-Flash-1214'))
    return httpx.Response(status,json={'model':settings.policy['llm']['deepinfra_model'] if http.url.host=='api.deepinfra.com' else 'deepseek-flash',
        'usage':{'prompt_tokens':10,'completion_tokens':5},'choices':[{'finish_reason':'stop',
            'message':{'content':content if isinstance(content,str) else json.dumps(content),'reasoning_content':'PRIVATE_REASONING'}}]})


@pytest.mark.asyncio
@pytest.mark.parametrize('first',['invalid_schema','invalid_json','second_primary_invalid'])
async def test_one_schema_correction_uses_original_slots_frozen_contract_and_fresh_context_without_bad_output_or_reasoning(settings,first,monkeypatch):
    settings=configured(settings).model_copy(update={'deepseek_api_key':SecretStr('fixture-fallback')});posts=[];identity=uuid.uuid4()
    async def no_delay(_):pass
    monkeypatch.setattr(llm.asyncio,'sleep',no_delay)
    def respond(http):
        if http.method=='GET':return reply(settings,http,VALID)
        posts.append(http);attempt=len(posts)
        if first=='second_primary_invalid' and attempt==1:return reply(settings,http,{},status=503)
        bad=attempt==(2 if first=='second_primary_invalid' else 1)
        return reply(settings,http,'malformed UNTRUSTED_REPAIR_DATA' if first=='invalid_json' and bad else INVALID if bad else VALID)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)
        assert result['result']==VALID and result['schema_repair_used']
        assert result['response_contract_hash']==model_contracts.Contract(Plan).identity
        assert len(posts)==(3 if first=='second_primary_invalid' else 2)
        correction=json.loads(posts[-1].content)
        assert 'required_schema' in correction['messages'][-1]['content']
        assert all('UNTRUSTED_REPAIR_DATA' not in message['content'] and 'PRIVATE_REASONING' not in message['content'] for message in correction['messages'])
        empty=settings.model_copy(update={'deepinfra_api_key':SecretStr(''),'deepseek_api_key':SecretStr('')})
        before=len(posts)
        assert await llm.ModelRouter(empty,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)==result
        with pytest.raises(llm.LLMError,match='immutable'):
            await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=DifferentPlan,operation_id=identity)
        assert len(posts)==before
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        rows=conn.execute('SELECT * FROM llm_request ORDER BY route_slot').fetchall();repair=conn.execute('SELECT * FROM model_schema_repair').fetchone()
        assert sum(row['validation_state']=='schema_invalid' for row in rows)==1 and rows[-1]['validation_state']=='valid'
        assert repair['request_id']==rows[-1]['id'] and repair['source_response_sha256']==rows[-2]['response_sha256']
        assert 'UNTRUSTED_REPAIR_DATA' not in json.dumps(repair,default=str) and 'PRIVATE_REASONING' not in json.dumps(result)


@pytest.mark.asyncio
@pytest.mark.parametrize('failure',['invalid','transport','status'])
async def test_issued_correction_cannot_be_repeated_or_reset_even_if_an_original_slot_remains(settings,failure):
    settings=configured(settings).model_copy(update={'deepseek_api_key':SecretStr('fixture-fallback')});posts=[];identity=uuid.uuid4()
    def respond(http):
        if http.method=='POST':
            posts.append(http)
            if len(posts)==2 and failure=='transport':raise httpx.ConnectError('Fixture provider text must not leak')
            if len(posts)==2 and failure=='status':return httpx.Response(503)
        return reply(settings,http,INVALID)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(llm.LLMError):await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)
        with pytest.raises(llm.LLMError,match='terminally failed'):
            await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)
    assert len(posts)==2 and all(http.url.host=='api.deepinfra.com' for http in posts)


@pytest.mark.asyncio
async def test_cancellation_after_correction_issued_cannot_buy_another_correction_on_resume(settings):
    settings=configured(settings);identity=uuid.uuid4();entered=asyncio.Event();posts=[]
    async def respond(http):
        if http.method=='POST':
            posts.append(http)
            if len(posts)==2:entered.set();await asyncio.Event().wait()
        return reply(settings,http,INVALID)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        task=asyncio.create_task(llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity))
        await asyncio.wait_for(entered.wait(),2);task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            operation=conn.execute('SELECT * FROM model_operation').fetchone()
        await asyncio.sleep((operation['retry_at']-datetime.now(timezone.utc)).total_seconds()+.02)
        with pytest.raises(llm.LLMError,match='already issued'):
            await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)
    assert len(posts)==2


@pytest.mark.asyncio
async def test_final_slot_schema_failure_cannot_add_a_fourth_request(settings,monkeypatch):
    settings=configured(settings).model_copy(update={'deepseek_api_key':SecretStr('fixture-fallback')});posts=[]
    async def no_delay(_):pass
    monkeypatch.setattr(llm.asyncio,'sleep',no_delay)
    def respond(http):
        if http.method=='POST':
            posts.append(http)
            if len(posts)<3:return httpx.Response(503)
        return reply(settings,http,INVALID)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(llm.LLMError,match='unavailable or exhausted'):
            await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan)
    assert len(posts)==3
    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM model_schema_repair').fetchone()[0]==0


@pytest.mark.asyncio
async def test_retry_after_deadline_is_not_shortened_by_cancellation_or_restart(settings):
    settings=configured(settings);identity=uuid.uuid4();entered=asyncio.Event();posts=[]
    def respond(http):
        if http.method=='GET':return reply(settings,http,VALID)
        posts.append(http);entered.set();return httpx.Response(429,headers={'Retry-After':'47'})
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        task=asyncio.create_task(llm.ModelRouter(settings,pool,client).complete(MESSAGES,operation_id=identity))
        await asyncio.wait_for(entered.wait(),2)
        for _ in range(100):
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                request=conn.execute('SELECT * FROM llm_request').fetchone()
            if request['retry_after_until'] is not None:break
            await asyncio.sleep(.01)
        assert request['retry_after_until'] is not None
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            operation=conn.execute('SELECT * FROM model_operation').fetchone()
        assert operation['retry_at']>=request['retry_after_until']
        assert (operation['retry_at']-datetime.now(timezone.utc)).total_seconds()>40
        with pytest.raises(llm.ModelDeferred):await llm.ModelRouter(settings,pool,client).complete(MESSAGES,operation_id=identity)
        assert len(posts)==1


@pytest.mark.asyncio
async def test_long_retry_after_defers_without_waiting_or_shortening_provider_deadline(settings):
    settings=configured(settings);identity=uuid.uuid4();posts=[]
    def respond(http):
        if http.method=='GET':return reply(settings,http,VALID)
        posts.append(http);return httpx.Response(429,headers={'Retry-After':'120'})
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(llm.ModelDeferred,match='deadline recorded'):
            await llm.ModelRouter(settings,pool,client).complete(MESSAGES,operation_id=identity)
        with pytest.raises(llm.ModelDeferred):await llm.ModelRouter(settings,pool,client).complete(MESSAGES,operation_id=identity)
    assert len(posts)==1
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        operation=conn.execute('SELECT * FROM model_operation').fetchone();request=conn.execute('SELECT * FROM llm_request').fetchone()
        assert operation['state']=='interrupted' and operation['retry_at']>=request['retry_after_until']
        assert (operation['retry_at']-datetime.now(timezone.utc)).total_seconds()>110


@pytest.mark.asyncio
async def test_unissued_schema_plan_survives_actual_restore_resumes_one_correction_and_preserves_guarded_identity(settings,tmp_path,monkeypatch):
    settings=configured(settings);identity=uuid.uuid4();posts=[];original=model_repair.plan
    async def interrupted(*args,**kwargs):
        await original(*args,**kwargs)
        raise asyncio.CancelledError()
    monkeypatch.setattr(model_repair,'plan',interrupted)
    def respond(http):
        if http.method=='POST':posts.append(http)
        return reply(settings,http,INVALID if len(posts)<=1 else VALID)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(asyncio.CancelledError):
            await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)
    monkeypatch.setattr(model_repair,'plan',original)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.info.dbname=='peritus_test'
        operation=conn.execute('SELECT * FROM model_operation').fetchone();plan=conn.execute('SELECT * FROM model_schema_repair').fetchone()
        assert plan['request_id'] is None and len(posts)==1
    dump=tmp_path/'repair.dump'
    subprocess.run(['pg_dump','--format=custom','--no-owner','--no-privileges','--dbname',settings.database_dsn,'--file',str(dump)],
        check=True,capture_output=True,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','--dbname',settings.database_dsn,str(dump)],
        check=True,capture_output=True,timeout=20)
    remaining=(operation['retry_at']-datetime.now(timezone.utc)).total_seconds()
    if remaining>0:await asyncio.sleep(remaining+.02)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)
        assert result['result']==VALID and result['schema_repair_used'] and len(posts)==2
        assert await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)==result
        assert len(posts)==2
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        final=conn.execute('SELECT * FROM model_schema_repair').fetchone()
        assert {key:value for key,value in final.items() if key!='request_id'}=={key:value for key,value in plan.items() if key!='request_id'}
        for statement in ('DELETE FROM model_schema_repair','TRUNCATE model_schema_repair',
            "UPDATE model_schema_repair SET request_id=NULL","UPDATE model_schema_repair SET error_codes='[]'"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0];conn.execute(sql)
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():conn.execute('ALTER TABLE model_schema_repair DISABLE TRIGGER model_schema_repair_guard');conn.execute(sql)


@pytest.mark.asyncio
async def test_sql_cannot_promote_original_schema_invalid_completion_into_a_valid_model_result(settings,monkeypatch):
    settings=configured(settings);identity=uuid.uuid4();original=model_repair.plan
    async def interrupted(*args,**kwargs):await original(*args,**kwargs);raise asyncio.CancelledError()
    monkeypatch.setattr(model_repair,'plan',interrupted)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(lambda http:reply(settings,http,INVALID))) as client:
        with pytest.raises(asyncio.CancelledError):await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        operation=conn.execute('SELECT * FROM model_operation').fetchone()
    await asyncio.sleep(max(0,(operation['retry_at']-datetime.now(timezone.utc)).total_seconds())+.02)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute("UPDATE model_operation SET state='running' WHERE id=%s",(identity,))
        request=conn.execute('SELECT * FROM llm_request').fetchone()
        result={'operation_id':str(identity),'request_id':str(request['id']),'provider':'deepinfra','result':VALID,
            'response_contract_hash':model_contracts.Contract(Plan).identity,'schema_repair_used':False}
        with pytest.raises(psycopg.errors.RaiseException,match='valid original or single corrected'):
            with conn.transaction():conn.execute("UPDATE model_operation SET state='completed',result=%s,result_hash=%s WHERE id=%s",
                (Jsonb(result),model_repair.digest(result),identity))
        conn.execute("UPDATE model_operation SET state='failed' WHERE id=%s",(identity,))


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_collector'])
def test_schema_correction_prompts_and_private_validation_records_are_not_model_or_web_tools(settings,identity):
    with psycopg.connect(settings.database_dsn) as conn:
        try:
            conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
            conn.execute(f'GRANT SELECT(error_codes),UPDATE(request_id) ON model_schema_repair TO {ROLE}')
            install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
            for statement in ('SELECT * FROM model_schema_repair','INSERT INTO model_schema_repair DEFAULT VALUES',
                'UPDATE model_schema_repair SET request_id=NULL'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(statement)
        finally:conn.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['duplicate_envelope','nonfinite_envelope','wrong_model','filtered','tool_calls','multiple_choices','null_message'])
async def test_untrusted_envelope_or_incomplete_response_is_terminal_without_schema_correction_or_new_paid_call(settings,fault):
    settings=configured(settings);posts=[];identity=uuid.uuid4()
    def respond(http):
        if http.method=='GET':return reply(settings,http,VALID)
        posts.append(http)
        if fault=='duplicate_envelope':return httpx.Response(200,content=b'{"model":"x","model":"y"}')
        if fault=='nonfinite_envelope':return httpx.Response(200,content=b'{"usage":{"estimated_cost":NaN}}')
        body=json.loads(reply(settings,http,VALID).content)
        if fault=='wrong_model':body['model']='unapproved'
        if fault=='filtered':body['choices'][0]['finish_reason']='content_filter'
        if fault=='tool_calls':body['choices'][0]['message']['tool_calls']=[{'name':'shell','arguments':'not permitted'}]
        if fault=='multiple_choices':body['choices'].append(body['choices'][0])
        if fault=='null_message':body['choices'][0]['message']=None
        return httpx.Response(200,json=body)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(llm.LLMError):await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)
        with pytest.raises(llm.LLMError,match='terminally failed'):
            await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)
    assert len(posts)==1
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        request=conn.execute('SELECT * FROM llm_request').fetchone()
        assert request['reserved_usd']>0 and (request['cost_usd'] is None or request['cost_usd']>0)
        assert request['validation_state'] in ('envelope_invalid','incomplete')
        assert conn.execute('SELECT count(*) AS n FROM model_schema_repair').fetchone()['n']==0


@pytest.mark.asyncio
@pytest.mark.parametrize('interrupt',[False,True])
async def test_length_retry_preserves_original_slots_charge_and_concise_context_across_restart(settings,monkeypatch,interrupt):
    settings=configured(settings);posts=[];identity=uuid.uuid4();finish=llm.ModelRouter.finish
    async def no_delay(_):pass
    monkeypatch.setattr(llm.asyncio,'sleep',no_delay)
    async def recorded_then_interrupted(self,*args,**kwargs):
        await finish(self,*args,**kwargs)
        if kwargs.get('validation_state')=='incomplete':raise asyncio.CancelledError()
    def respond(http):
        if http.method=='GET':return reply(settings,http,VALID)
        posts.append(http)
        body=json.loads(reply(settings,http,VALID).content)
        if len(posts)==1:
            body['choices'][0].update(finish_reason='length',message={'content':'UNTRUSTED_TRUNCATED_OUTPUT','reasoning_content':'PRIVATE_REASONING'})
        return httpx.Response(200,json=body)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        if interrupt:
            with monkeypatch.context() as patch:
                patch.setattr(llm.ModelRouter,'finish',recorded_then_interrupted)
                with pytest.raises(asyncio.CancelledError):
                    await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                deadline=conn.execute('SELECT retry_at FROM model_operation').fetchone()['retry_at']
            # Real sleep: the router's backoff sleep is mocked above.
            await asyncio.to_thread(__import__('time').sleep,max(0,(deadline-datetime.now(timezone.utc)).total_seconds())+.02)
        result=await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)
        assert result['result']==VALID and not result['schema_repair_used']
        assert await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)==result
    assert len(posts)==2
    body=json.loads(posts[1].content)
    assert body['max_tokens']==json.loads(posts[0].content)['max_tokens']
    assert 'previous response reached its output limit' in body['messages'][-1]['content']
    assert 'UNTRUSTED_TRUNCATED_OUTPUT' not in posts[1].content.decode() and 'PRIVATE_REASONING' not in posts[1].content.decode()
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        rows=conn.execute('SELECT * FROM llm_request ORDER BY route_slot').fetchall()
        assert [r['route_slot'] for r in rows]==[1,2]
        assert [r['validation_state'] for r in rows]==['incomplete','valid']
        assert rows[0]['usage']['finish_reason']=='length' and rows[0]['cost_usd']>0
        assert conn.execute('SELECT count(*) AS n FROM model_schema_repair').fetchone()['n']==0


@pytest.mark.asyncio
async def test_length_failures_exhaust_only_original_routes_and_never_reopen_terminal_operation(settings,monkeypatch):
    settings=configured(settings).model_copy(update={'deepseek_api_key':SecretStr('fixture-fallback')})
    posts=[];identity=uuid.uuid4()
    async def no_delay(_):pass
    monkeypatch.setattr(llm.asyncio,'sleep',no_delay)
    def respond(http):
        if http.method=='GET':return reply(settings,http,VALID)
        posts.append(http)
        body=json.loads(reply(settings,http,VALID).content);body['choices'][0]['finish_reason']='length'
        return httpx.Response(200,json=body)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(llm.LLMError,match='incomplete'):
            await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)
        with pytest.raises(llm.LLMError,match='terminally failed'):
            await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=Plan,operation_id=identity)
    assert [p.url.host for p in posts]==['api.deepinfra.com','api.deepinfra.com','api.deepseek.com']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM llm_request').fetchone()['n']==3
        assert conn.execute("SELECT sum(coalesce(cost_usd,reserved_usd)) AS cost FROM llm_request").fetchone()['cost']>0
        assert conn.execute('SELECT count(*) AS n FROM model_schema_repair').fetchone()['n']==0


@pytest.mark.asyncio
async def test_draft_truncation_keeps_route_budget_and_uses_draft_specific_retry(settings,monkeypatch):
    from peritus.research.ideation import StrategyDrafts
    from test_strategy_creation import batch
    settings=configured(settings);requests=[]
    async def no_delay(_):pass
    monkeypatch.setattr(llm.asyncio,'sleep',no_delay)
    def respond(request):
        if request.method=='GET':return reply(settings,request,{})
        requests.append(json.loads(request.content))
        payload=json.loads(reply(settings,request,batch()).content)
        if len(requests)==1:
            payload['choices'][0].update(finish_reason='length',message={'content':'DISCARD_PARTIAL'})
        return httpx.Response(200,json=payload)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await llm.ModelRouter(settings,pool,client).complete(MESSAGES,response_model=StrategyDrafts,operation_id=uuid.uuid4())
    assert result['result']==batch()
    first,second=requests
    assert second['messages'][:-1]==first['messages'] and 'DISCARD_PARTIAL' not in json.dumps(second)
    assert 'at most one hypothesis' in second['messages'][-1]['content']
    assert second['messages'][-1]['role']=='system'
    assert {k:v for k,v in second.items() if k!='messages'}=={k:v for k,v in first.items() if k!='messages'}
