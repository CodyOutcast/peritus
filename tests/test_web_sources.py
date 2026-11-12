"""S3-pro local/stub acceptance. No real credential/provider request or research."""
import asyncio
import base64
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import hashlib
import json
import os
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
from peritus.research import graph_spec,registry,web_sources,tools,inference_broker,search_contract,llm
from peritus.research.job_fence import singleton
from peritus.research.inference_wire import WebEnvelope
from peritus.research.inference_client import InferenceClient
from peritus.research.files import canonical
from peritus.research.tool_contracts import TOOL_REQUEST
from test_research_graph import admitted
from test_research_tool_broker import address
from test_capture_boundary import ROLE,install_grants


async def start_task(guard,settings,tag='first'):
    idea=registry.load_idea(settings.config_file.parent)
    idea_id=await registry.register_idea(guard.connection,idea);identity=uuid.uuid4()
    from peritus.operations.integrity import auditor_hash
    manifest={'version':graph_spec.VERSION,'source_hash':graph_spec.identity(settings.config_file.parent.parent),
        'idea_id':str(idea_id),'auditor_hash':auditor_hash(settings.config_file.parent.parent),'maximum_decisions':8,
        'trading_authorized':False,'qualification_eligible':False}
    await guard.execute("""INSERT INTO research_graph_task(id,idea_id,source_hash,input_hash,manifest,owner_pid)
        VALUES(%s,%s,%s,%s,%s,pg_backend_pid())""",(str(identity),idea_id,manifest['source_hash'],web_sources.digest(tag),Jsonb(manifest)))
    return identity


async def prepare(pool,settings,task,*,gap='mechanism_support',question=None):
    memory_id=uuid.uuid4()
    memory=await tools.call(pool,settings,memory_id,{'action':'read_research_memory','query':'momentum'},cycle_id=task)
    idea=memory['data']['ideas'][0]['idea_id'];identity=uuid.uuid4()
    result=await tools.call(pool,settings,identity,{'action':'prepare_deep_search','memory_call_id':str(memory_id),'idea_id':idea,
        'gap':gap,'question':question or 'What primary evidence supports and contradicts the causal momentum mechanism in this market?'},cycle_id=task)
    return identity,result['data']


def request(task,prepared,n=0):
    return WebEnvelope.model_validate_json(canonical({'cycle_id':str(task),'decision':n,
        'operation_id':str(uuid.uuid5(task,'web/'+str(n))),'request':{'action':'deep_search','prepared_call_id':str(prepared)}}),strict=True)


def legacy_contract(**changes):
    return search_contract.SearchContract.model_validate_json(canonical({
        'version':'unifuncs_s3_pro_contract_v1','model':'s3-pro','price_cny_per_thousand_tokens':'0.004',
        'pricing_source':'https://unifuncs.com/pricing','api_source':'https://www.unifuncs.com/api/deepsearch',
        'research_token_budget':10000,'maximum_total_billable_tokens':None,'cny_usd_ceiling':None,
        'reviewed_contract_sha256':None,'response_format':'openai_chat_completion_v1',
        'dispatch_blocker':'Labeled original unreviewed total-charge contract.',**changes}))


def reviewed(monkeypatch):
    # Explicitly hypothetical total-charge/response contract solely for stubs.
    value=legacy_contract(maximum_total_billable_tokens=20000,cny_usd_ceiling='0.2',reviewed_contract_sha256='a'*64,dispatch_blocker='')
    monkeypatch.setattr(search_contract,'load',lambda _:value)
    return value


def response(http,*,usage=True):
    assert str(http.url)==web_sources.ENDPOINT and http.headers['authorization']=='Bearer fixture-key'
    body=json.loads(http.content);assert body['model']=='s3-pro' and body['stream'] is False
    assert body['research_token_budget']==10000 and not body['set_public'] and not body['push_to_share']
    if 'max_depth' in body:assert body['max_depth']==3
    result={'model':'s3-pro','choices':[{'finish_reason':'stop','message':{'role':'assistant',
        'content':'Provider-generated unverified report. Primary citation [Solana](https://solana.com/docs/). Evidence against transfer remains important.'}}]}
    if usage:result['usage']={'prompt_tokens':1000,'completion_tokens':500,'total_tokens':1500}
    return httpx.Response(200,json=result)


async def configured(settings):return (await admitted(settings)).model_copy(update={'unifuncs_api_key':SecretStr('fixture-key')})


def test_contract_defaults_and_model_requests_cannot_invent_paid_authority():
    original=legacy_contract();assert not original.dispatch_allowed
    with pytest.raises(ValueError,match='verified_total_charge'):original.cost(100)
    current=search_contract.load(Path('config'))
    assert current.dispatch_allowed and current.max_depth==3 and current.count_limited
    assert not current.reviewed and current.reserve==0 and current.cost(100) is None
    for payload in ({'action':'search_web','query':'facts'},{'action':'fetch_web','url':'https://example.org/'},
        {'action':'deep_search','prepared_call_id':str(uuid.uuid4()),'model':'s3'},
        {'action':'deep_search','prepared_call_id':str(uuid.uuid4()),'max_depth':25},
        {'action':'prepare_deep_search','memory_call_id':str(uuid.uuid4()),'idea_id':str(uuid.uuid4()),'gap':'made_up','question':'x'*40}):
        with pytest.raises(ValueError):TOOL_REQUEST.validate_json(canonical(payload))


@pytest.mark.asyncio
async def test_actual_socket_cached_report_original_provenance_and_paraphrased_question_reuse(settings,address,monkeypatch):
    contract=reviewed(monkeypatch);settings=await configured(settings);posts=[]
    def respond(http):posts.append(http);return response(http)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);prepared,original=await prepare(pool,settings,task);req=request(task,prepared)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http,inference_broker.endpoint(pool,settings,address,os.getuid(),http):
            client=InferenceClient(address,os.getuid())
            first=await client.source(req.operation_id,req.request.model_dump(mode='json'),cycle_id=task,decision=0)
            again=await client.source(req.operation_id,req.request.model_dump(mode='json'),cycle_id=task,decision=0)
            assert again==first and len(posts)==1 and first['status']=='completed'
            other,reused=await prepare(pool,settings,task,question='Please investigate a rewording of the same causal mechanism and contradictory primary evidence.')
            assert reused['topic_hash']==original['topic_hash'] and reused['question']==original['question'] and reused['equivalent_question_reused']
            req2=request(task,other,1)
            cached=await client.source(req2.operation_id,req2.request.model_dump(mode='json'),cycle_id=task,decision=1)
            assert cached['result']==first['result'] and len(posts)==1
        note=await tools.call(pool,settings,uuid.uuid4(),{'action':'retain_web_sources','operation_id':str(req.operation_id)},cycle_id=task)
        source=note['data']['sources'][0]
        assert source['retrieved_at']==first['result']['retrieved_at']
        assert source['content_kind']=='provider_generated_research_report'
        read=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_source','source_id':source['source_id']},cycle_id=task)
        assert not read['data']['claim_accepted'] and 'unverified report' in read['data']['excerpt']
        assert first['result']['citations'][0]['provenance']=='provider_report_citation_not_independently_fetched'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        charges=conn.execute('SELECT * FROM llm_request').fetchall()
        assert len(charges)==1 and charges[0]['cost_usd']==contract.cost(1500) and charges[0]['profile']=='deep_search'
        assert charges[0]['reserved_usd']==contract.reserve and charges[0]['provider']=='unifuncs'
        raw=base64.b64decode(charges[0]['usage']['response_base64'])
        assert hashlib.sha256(raw).hexdigest()==charges[0]['response_sha256']
        assert json.loads(raw)['model']=='s3-pro' and charges[0]['usage']['reported_usage']['total_tokens']==1500
        quota=conn.execute('SELECT research_search_quota()').fetchone()['research_search_quota']
        assert quota['used']==1 and quota['remaining']==1 and quota['timezone']=='Asia/Shanghai'


@pytest.mark.asyncio
async def test_original_unverified_price_contract_blocks_before_credentials_spend_and_io(settings,monkeypatch):
    monkeypatch.setattr(search_contract,'load',lambda _:legacy_contract())
    settings=await configured(settings)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);identity,_=await prepare(pool,settings,task)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:(_ for _ in ()).throw(AssertionError('no paid I/O')))) as http:
            result=await web_sources.WebRouter(settings,pool,http).complete(request(task,identity))
        assert result['status']=='unavailable' and result['code']=='unifuncs_reviewed_charge_contract_missing'
    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM llm_request').fetchone()==(0,)


@pytest.mark.asyncio
async def test_retry_deadline_and_unknown_charge_survive_without_early_free_retry(settings,monkeypatch):
    contract=reviewed(monkeypatch);settings=await configured(settings);posts=[]
    def respond(http):posts.append(http);return httpx.Response(429,headers={'Retry-After':'3600'})
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);identity,_=await prepare(pool,settings,task);req=request(task,identity)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            first=await web_sources.WebRouter(settings,pool,http).complete(req)
            again=await web_sources.WebRouter(settings,pool,http).complete(req)
        assert first['status']==again['status']=='waiting' and first['retry_at']==again['retry_at'] and len(posts)==1
        another,_=await prepare(pool,settings,task,question='A paraphrase about the same support evidence must not bypass an interrupted original deadline.')
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:(_ for _ in ()).throw(AssertionError('recover original first')))) as http:
            denied=await web_sources.WebRouter(settings,pool,http).complete(request(task,another,1))
            assert denied['code']=='original_search_requires_recovery'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM research_web_operation').fetchone();assert row['attempts']==1
        assert row['retry_at']>datetime.now(timezone.utc)+timedelta(minutes=59)
        assert conn.execute('SELECT cost_usd,reserved_usd,state FROM llm_request').fetchone()=={
            'cost_usd':None,'reserved_usd':contract.reserve,'state':'unknown'}


@pytest.mark.asyncio
async def test_global_two_submissions_and_shared_spend_block_third_gap_without_provider_io(settings,monkeypatch):
    reviewed(monkeypatch);settings=await configured(settings);posts=[]
    def respond(http):posts.append(http);return response(http,usage=False)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            for n,gap in enumerate(('mechanism_support','opposing_evidence','market_transfer')):
                identity,_=await prepare(pool,settings,task,gap=gap)
                result=await web_sources.WebRouter(settings,pool,http).complete(request(task,identity,n))
                assert result['status']==('completed' if n<2 else 'waiting')
            assert result['code']=='search_daily_quota' and len(posts)==2
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        rows=conn.execute('SELECT cost_usd,state FROM llm_request').fetchall()
        assert len(rows)==2 and all(r['cost_usd'] is None and r['state']=='completed' for r in rows)
        assert conn.execute('SELECT research_search_quota() AS q').fetchone()['q']['remaining']==0


@pytest.mark.asyncio
async def test_shared_usd_budget_prevents_research_request_before_io(settings,monkeypatch):
    reviewed(monkeypatch);settings=await configured(settings)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("INSERT INTO llm_request(id,task_id,provider,model,profile,request_hash,state,reserved_usd) VALUES(%s,%s,'deepinfra','fixture','research','h','unknown',10)",(uuid.uuid4(),uuid.uuid4()))
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);identity,_=await prepare(pool,settings,task)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:(_ for _ in ()).throw(AssertionError('no paid request')))) as http:
            result=await web_sources.WebRouter(settings,pool,http).complete(request(task,identity))
        assert result['status']=='waiting' and result['code']=='budget_exhausted'
    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM llm_request').fetchone()==(1,)


@pytest.mark.asyncio
async def test_malformed_or_wrong_model_report_and_terminal_http_keep_unknown_charges(settings,monkeypatch):
    reviewed(monkeypatch);settings=await configured(settings)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);identity,_=await prepare(pool,settings,task)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(200,json={'model':'s3','choices':[]}))) as http:
            result=await web_sources.WebRouter(settings,pool,http).complete(request(task,identity))
        assert result['status']=='waiting'
        identity,_=await prepare(pool,settings,task,gap='market_transfer');req=request(task,identity,1)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(402))) as http:
            result=await web_sources.WebRouter(settings,pool,http).complete(req);again=await web_sources.WebRouter(settings,pool,http).complete(req)
        assert result['status']==again['status']=='failed'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        charges=conn.execute('SELECT state,cost_usd,usage,response_sha256 FROM llm_request ORDER BY created_at').fetchall()
        assert len(charges)==2 and all(r['state']=='unknown' and r['cost_usd'] is None for r in charges)
        assert json.loads(base64.b64decode(charges[0]['usage']['response_base64']))['model']=='s3'
        assert charges[1]['usage']['http_status']==402 and not charges[1]['usage']['response_body_retained']


@pytest.mark.asyncio
async def test_cancelled_original_consumes_slot_and_recovery_never_immediately_resubmits(settings,monkeypatch):
    reviewed(monkeypatch);settings=await configured(settings);entered=asyncio.Event()
    async def blocked(http):entered.set();await asyncio.Event().wait()
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);identity,_=await prepare(pool,settings,task);req=request(task,identity)
        async with httpx.AsyncClient(transport=httpx.MockTransport(blocked)) as http:
            pending=asyncio.create_task(web_sources.WebRouter(settings,pool,http).complete(req))
            await asyncio.wait_for(entered.wait(),3);pending.cancel()
            with pytest.raises(asyncio.CancelledError):await pending
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:(_ for _ in ()).throw(AssertionError('unknown send is not free')))) as http:
            resumed=await web_sources.WebRouter(settings,pool,http).complete(req)
            assert resumed['code']=='web_uncertain_original_attempt'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT state,cost_usd FROM llm_request').fetchone()=={'state':'unknown','cost_usd':None}
        assert conn.execute('SELECT research_search_quota() AS q').fetchone()['q']['used']==1


@pytest.mark.asyncio
async def test_response_commit_before_projection_loss_recovers_exact_bytes_clock_and_cost_without_paid_retry(settings,monkeypatch):
    from peritus.research.job_fence import Fence
    contract=reviewed(monkeypatch);settings=await configured(settings);original_execute=Fence.execute;lost=[False]
    async def lose_once(self,query,*args,**kwargs):
        if 'UPDATE research_web_operation SET state=' in query and "state='completed'" in query and not lost[0]:
            lost[0]=True;raise RuntimeError('Injected crash after committed original response')
        return await original_execute(self,query,*args,**kwargs)
    monkeypatch.setattr(Fence,'execute',lose_once)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);identity,_=await prepare(pool,settings,task);req=request(task,identity)
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as http:
            with pytest.raises(RuntimeError,match='Injected crash'):await web_sources.WebRouter(settings,pool,http).complete(req)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:(_ for _ in ()).throw(AssertionError('restore committed response')))) as http:
            done=await web_sources.WebRouter(settings,pool,http).complete(req)
        assert done['status']=='completed'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        rows=conn.execute('SELECT * FROM llm_request').fetchall();assert len(rows)==1 and rows[0]['cost_usd']==contract.cost(1500)
        assert done['result']['retrieved_at']==rows[0]['usage']['observed_at']
        assert done['result']['response_sha256']==rows[0]['response_sha256']
        assert conn.execute('SELECT research_search_quota() AS q').fetchone()['q']['used']==1


@pytest.mark.asyncio
async def test_reported_charge_above_frozen_bound_preserves_actual_cost_and_blocks_new_dispatch_until_review(settings,monkeypatch):
    contract=reviewed(monkeypatch);settings=await configured(settings)
    def excessive(http):
        raw=json.loads(response(http).content);raw['usage']={'prompt_tokens':20000,'completion_tokens':500,'total_tokens':20500}
        return httpx.Response(200,json=raw)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);identity,_=await prepare(pool,settings,task)
        async with httpx.AsyncClient(transport=httpx.MockTransport(excessive)) as http:
            done=await web_sources.WebRouter(settings,pool,http).complete(request(task,identity))
        assert done['status']=='completed' and done['result']['billing']['within_reviewed_bound'] is False
        other,_=await prepare(pool,settings,task,gap='market_transfer')
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:(_ for _ in ()).throw(AssertionError('review unexpected billing')))) as http:
            denied=await web_sources.WebRouter(settings,pool,http).complete(request(task,other,1))
        assert denied['code']=='unifuncs_charge_bound_breached_review_required'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        r=conn.execute('SELECT cost_usd,reserved_usd FROM llm_request').fetchone()
        assert r['cost_usd']==contract.cost(20500)>r['reserved_usd']==contract.reserve


@pytest.mark.asyncio
async def test_sql_rejects_corrupt_terminal_raw_response_even_with_fabricated_completed_claim(settings,monkeypatch):
    contract=reviewed(monkeypatch);settings=await configured(settings)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);req,body=await stage(pool,settings,guard,task,0,contract)
        identity=await llm.ModelRouter(settings,pool).reserve('unifuncs','deep_search',body,req.operation_id,web_contract=contract)
        with psycopg.connect(settings.database_dsn) as conn:
            with pytest.raises(psycopg.errors.RaiseException,match='response bytes or hash'):
                with conn.transaction():conn.execute("""UPDATE llm_request SET state='completed',response_sha256=%s,usage=%s WHERE id=%s""",
                    ('a'*64,Jsonb({'version':'unifuncs_response_evidence_v1','response_base64':base64.b64encode(b'wrong').decode(),
                        'response_sha256':'a'*64}),identity))
            assert conn.execute('SELECT state,cost_usd FROM llm_request WHERE id=%s',(identity,)).fetchone()==('reserved',None)


@pytest.mark.asyncio
@pytest.mark.parametrize('encoded',[False,True])
async def test_provider_credential_echo_is_never_retained_or_projected_and_keeps_unknown_charge(settings,monkeypatch,encoded):
    reviewed(monkeypatch);settings=await configured(settings)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);identity,_=await prepare(pool,settings,task)
        def echo(_):
            if encoded:
                key=''.join('\\u%04x'%ord(c) for c in 'fixture-key')
                return httpx.Response(200,content=('{"content":"'+key+'"}').encode())
            return httpx.Response(200,json={'content':'fixture-key'})
        async with httpx.AsyncClient(transport=httpx.MockTransport(echo)) as http:
            result=await web_sources.WebRouter(settings,pool,http).complete(request(task,identity))
        assert result['status']=='waiting' and 'fixture-key' not in json.dumps(result)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT state,cost_usd,usage,response_sha256 FROM llm_request').fetchone()
        assert row=={'state':'unknown','cost_usd':None,'usage':{},'response_sha256':None}
        assert conn.execute('SELECT response FROM research_web_operation').fetchone()['response'] is None


@pytest.mark.asyncio
async def test_research_pause_cancels_pending_search_before_publication(settings,monkeypatch):
    reviewed(monkeypatch);settings=await configured(settings);entered=asyncio.Event()
    async def blocked(http):entered.set();await asyncio.Event().wait()
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);identity,_=await prepare(pool,settings,task)
        async with httpx.AsyncClient(transport=httpx.MockTransport(blocked)) as http:
            pending=asyncio.create_task(web_sources.WebRouter(settings,pool,http).complete(request(task,identity)))
            await asyncio.wait_for(entered.wait(),3)
            with psycopg.connect(settings.database_dsn) as conn:conn.execute('UPDATE control SET research_running=false')
            with pytest.raises(asyncio.CancelledError):await asyncio.wait_for(pending,3)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM research_web_operation WHERE state='completed'").fetchone()==(0,)
        assert conn.execute('SELECT cost_usd FROM llm_request').fetchone()==(None,)


async def stage(pool,settings,guard,task,n,contract):
    prepared,_=await prepare(pool,settings,task,gap=('mechanism_support','opposing_evidence','market_transfer')[n])
    value=(await (await guard.execute('SELECT research_prepared_search(%s,%s) AS value',(prepared,str(task)))).fetchone())['value']
    req=request(task,prepared,n)
    frozen={'action':'deep_search','prepared_call_id':str(prepared),'topic_hash':value['topic_hash'],
        'question':value['question'],'model':'s3-pro','contract':contract.model_dump(mode='json'),
        'contract_hash':web_sources.digest(contract.model_dump(mode='json'))}
    await guard.execute("""INSERT INTO research_web_operation(id,graph_task_id,decision,request,request_hash,state)
      VALUES(%s,%s,%s,%s,%s,'running')""",(req.operation_id,str(task),n,Jsonb(frozen),web_sources.digest(frozen)))
    return req,web_sources.payload(value,contract)


@pytest.mark.asyncio
@pytest.mark.parametrize('quota_policy',[False,True])
async def test_concurrent_shared_reservations_allow_only_two_and_sql_backstop_refuses_bypass(settings,monkeypatch,quota_policy):
    contract=search_contract.load(Path('config')) if quota_policy else reviewed(monkeypatch)
    settings=await configured(settings)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);staged=[await stage(pool,settings,guard,task,n,contract) for n in range(3)]
        async def reserve(req,body):
            try:return await llm.ModelRouter(settings,pool).reserve('unifuncs','deep_search',body,req.operation_id,web_contract=contract)
            except llm.BudgetExceeded:return 'denied'
        results=await asyncio.gather(*(reserve(*pair) for pair in staged))
        assert results.count('denied')==1 and len(set(results))==3
        with psycopg.connect(settings.database_dsn) as conn:
            with pytest.raises(psycopg.errors.RaiseException,match='quota exhausted'):
                conn.execute("""INSERT INTO llm_request(id,task_id,provider,model,profile,request_hash,state,reserved_usd)
                  VALUES(%s,%s,'unifuncs','s3-pro','deep_search','h','reserved',1)""",(uuid.uuid4(),staged[2][0].operation_id))
    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM llm_request').fetchone()==(2,)


@pytest.mark.asyncio
async def test_shanghai_midnight_and_server_time_cannot_be_reset_by_backdating(settings,monkeypatch):
    contract=reviewed(monkeypatch);settings=await configured(settings)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);req,body=await stage(pool,settings,guard,task,0,contract)
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            assert conn.execute("SELECT research_search_day('2026-10-24T15:59:59Z'),research_search_day('2026-10-24T16:00:00Z') AS later").fetchone()=={
                'research_search_day':datetime(2026,10,24).date(),'later':datetime(2026,10,25).date()}
            before=datetime.now(timezone.utc)
            row=conn.execute("""INSERT INTO llm_request(id,task_id,provider,model,profile,request_hash,state,reserved_usd,created_at)
              VALUES(%s,%s,'unifuncs','s3-pro','deep_search','h','reserved',1,'1999-01-01') RETURNING created_at""",
                (uuid.uuid4(),req.operation_id)).fetchone()
            assert before<=row['created_at']<=datetime.now(timezone.utc)
            for statement in ("UPDATE llm_request SET created_at=created_at-interval '1 day'",'DELETE FROM llm_request','TRUNCATE llm_request'):
                with pytest.raises((psycopg.errors.RaiseException,psycopg.errors.FeatureNotSupported)):
                    with conn.transaction():conn.execute(statement)
            # The next day's rows are new allowances, never a rewrite of the
            # old permanent attempts. Inject only yesterday's owner fixture.
            assert conn.info.dbname=='peritus_test'
            conn.execute('ALTER TABLE llm_request DISABLE TRIGGER USER')
            conn.execute("UPDATE llm_request SET created_at=clock_timestamp()-interval '1 day'")
            conn.execute('ALTER TABLE llm_request ENABLE TRIGGER USER')
            assert conn.execute('SELECT research_search_quota() AS q').fetchone()['q']['used']==0
        await llm.ModelRouter(settings,pool).reserve('unifuncs','deep_search',body,req.operation_id,web_contract=contract)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM llm_request').fetchone()['n']==2
        assert conn.execute('SELECT research_search_quota() AS q').fetchone()['q']['used']==1


@pytest.mark.asyncio
@pytest.mark.parametrize('quota_policy',[False,True])
async def test_dump_restore_keeps_completed_report_and_quota_without_another_request(settings,monkeypatch,tmp_path,quota_policy):
    if not quota_policy:reviewed(monkeypatch)
    settings=await configured(settings)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);prepared,_=await prepare(pool,settings,task);req=request(task,prepared)
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as http:
            original=await web_sources.WebRouter(settings,pool,http).complete(req)
            assert original['status']=='completed'
    dump=tmp_path/'search.dump';done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- unifuncs_research_search_restore_v1_begin');end=recipe.index('  -- unifuncs_research_search_restore_v1_end',start)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
        depth_start=recipe.index('  -- operator_search_depth_restore_v1_begin');depth_end=recipe.index('  -- operator_search_depth_restore_v1_end',depth_start)
        conn.execute('DO $$ BEGIN\n'+recipe[depth_start:depth_end]+'END $$;')
        conn.execute('ALTER TABLE llm_request DISABLE TRIGGER research_search_attempt_guard')
        with pytest.raises(psycopg.errors.RaiseException,match='S3-pro quota'):
            with conn.transaction():conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
        conn.rollback()
    # Adopt the original active graph under the existing research singleton;
    # source/task/receipt admission must still be valid after restoration.
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        await guard.execute('UPDATE research_graph_task SET owner_pid=pg_backend_pid() WHERE id=%s',(str(task),))
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:(_ for _ in ()).throw(AssertionError('duplicate must not call provider')))) as http:
            assert await web_sources.WebRouter(settings,pool,http).complete(req)==original
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT research_search_quota() AS q').fetchone()['q']['used']==1
        assert conn.execute('SELECT count(*) AS n FROM llm_request').fetchone()['n']==1


@pytest.mark.asyncio
async def test_real_model_permission_recipe_can_use_prepared_gap_and_reserve_without_private_memory_access(settings,monkeypatch):
    from psycopg_pool import AsyncConnectionPool
    contract=reviewed(monkeypatch);settings=await configured(settings)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,'peritus_model')
    async def configure(conn):await conn.execute(f'SET ROLE {ROLE}');await conn.commit()
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);req,body=await stage(pool,settings,guard,task,0,contract)
        async with AsyncConnectionPool(settings.database_dsn,open=False,min_size=1,max_size=2,kwargs={'row_factory':dict_row},configure=configure) as restricted:
            async with restricted.connection() as conn:
                value=(await (await conn.execute('SELECT research_prepared_search(%s,%s) AS value',(req.request.prepared_call_id,str(task)))).fetchone())['value']
                assert value['topic_hash']
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    async with conn.transaction():await conn.execute('SELECT * FROM research_note')
            await llm.ModelRouter(settings,restricted).reserve('unifuncs','deep_search',body,req.operation_id,web_contract=contract)


@pytest.mark.parametrize('identity',['peritus_lab','peritus_agent','peritus_research','peritus_evaluator','peritus_collector','peritus_check'])
def test_private_prepared_search_getter_denied_to_every_non_model_identity(database,identity):
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        conn.execute(f'GRANT EXECUTE ON FUNCTION research_prepared_search(uuid,text) TO {ROLE}')
        install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
        with pytest.raises(psycopg.errors.InsufficientPrivilege):conn.execute("SELECT research_prepared_search(gen_random_uuid(),'unowned')")


def test_old_search_fetch_and_wrong_model_attempts_are_refused_even_as_database_owner(database):
    with psycopg.connect(database) as conn:
        for provider,model,profile in [('deepseek','deepseek-search','search'),('deepseek','deepseek-fetch','fetch'),('unifuncs','s3','deep_search')]:
            with pytest.raises(psycopg.errors.RaiseException,match='Only reserved S3-pro'):
                with conn.transaction():conn.execute("""INSERT INTO llm_request(id,task_id,provider,model,profile,request_hash,state,reserved_usd)
                  VALUES(%s,%s,%s,%s,%s,'h','reserved',1)""",(uuid.uuid4(),uuid.uuid4(),provider,model,profile))


def test_usage_inconsistency_or_different_model_cannot_turn_into_free_accepted_report(monkeypatch):
    contract=reviewed(monkeypatch);at=datetime.now(timezone.utc)
    body={'model':'s3-pro','choices':[{'finish_reason':'stop','message':{'content':'A retained report.'}}],
        'usage':{'prompt_tokens':100,'completion_tokens':20,'total_tokens':119}}
    def projected(value):return web_sources.projected({'topic_hash':'a'*64},web_sources.protocol.Response(200,canonical(value),''),at,contract)
    with pytest.raises(ValueError,match='usage_inconsistent'):projected(body)
    body['usage']['total_tokens']=120;result,cost,_=projected(body);assert cost==contract.cost(120)
    for field,changed in [('model','s3'),('choices',[])]:
        with pytest.raises(ValueError):projected(body|{field:changed})


def test_authenticated_status_exposes_operator_search_quota_depth_without_private_requests(client):
    from test_auth import login
    login(client)
    data=client.get('/api/status').json()['research_search']
    assert data['quota']['provider']=='unifuncs' and data['quota']['model']=='s3-pro'
    assert data['quota']['used']==0 and data['quota']['remaining']==2
    assert data['blockers']==[] and data['dispatch_allowed'] and data['max_depth']==3
    assert data['billing_policy']=='operator_request_quota' and data['cost_currency']=='CNY'
    assert not data['charge_contract_reviewed']
    assert 'fixture-key' not in json.dumps(data) and not data['provider_calls_authorized']
    page=client.get('/research');assert page.status_code==200
    assert 'id="research-search-status"' in page.text and 'S3-pro:' in page.text


@pytest.mark.asyncio
async def test_late_model_reply_after_pause_cannot_publish_graph_operation(settings,address):
    from test_model_fence import configured
    from test_model_schema_repair import reply
    from test_inference_broker import DECISION,MESSAGES
    settings=configured(await admitted(settings))
    def paused(http):
        if http.method=='POST':
            with psycopg.connect(settings.database_dsn) as conn:conn.execute('UPDATE control SET research_running=false')
        return reply(settings,http,DECISION)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings)
        async with httpx.AsyncClient(transport=httpx.MockTransport(paused)) as http,inference_broker.endpoint(pool,settings,address,os.getuid(),http):
            result=await InferenceClient(address,os.getuid()).complete(uuid.uuid5(task,'model/0'),MESSAGES,cycle_id=task,decision=0)
        assert result['status']=='unavailable'
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM model_operation WHERE state='completed'").fetchone()==(0,)
