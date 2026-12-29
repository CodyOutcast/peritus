import asyncio
import copy
from decimal import Decimal
import json

import httpx
from pydantic import SecretStr
import pytest

from peritus.db import make_pool
from peritus.research.llm import ModelRouter, LLMError, BudgetExceeded, request_body
from peritus.settings import normalize_values
from peritus.data.rpc import ReadOnlyRPC, RPCError, RPCBudgetExceeded


MESSAGES=[{"role":"user","content":"Return JSON {\"ok\":true}."}]


def test_credentials_conflict_and_provider_thinking_contract(settings):
    values=normalize_values({"TencentCloud_COS_SECRET_ID":"fixture-id","TencentCloud_SECRET_KEY":"fixture-key"})
    assert values["COS_SECRET_ID"]=="fixture-id"
    with pytest.raises(ValueError,match="Conflicting credentials"):
        normalize_values({"COS_SECRET_ID":"a","TencentCloud_SECRET_ID":"b"})
    for profile,effort in (("routine","low"),("research","high"),("review","max")):
        primary=request_body(settings,"deepinfra",profile,MESSAGES)
        fallback=request_body(settings,"deepseek",profile,MESSAGES)
        assert primary["model"]=="deepseek-ai/DeepSeek-V4.1-Flash-1214"
        ceiling={'routine':4096,'research':32768,'review':65536}[profile]
        assert primary['max_tokens']==fallback['max_tokens']==ceiling
        for provider in ('deepinfra','deepseek'):
            assert request_body(settings,provider,profile,MESSAGES,65536)['max_tokens']==ceiling
            assert request_body(settings,provider,profile,MESSAGES,512)['max_tokens']==512
        assert primary["reasoning_effort"]==fallback["reasoning_effort"]==effort
        assert primary["temperature"]==1 and primary["top_p"]==.95
        assert "thinking" not in primary and "temperature" not in fallback
        assert fallback["thinking"]=={"type":"enabled"}
    with pytest.raises(LLMError):
        request_body(settings,"other","routine",MESSAGES)
    with pytest.raises(LLMError):
        request_body(settings,"deepinfra","routine",MESSAGES,max_tokens=0)


@pytest.mark.asyncio
async def test_primary_retry_fallback_and_durable_cost_reservations(settings,monkeypatch):
    settings=settings.model_copy(update={"deepinfra_api_key":SecretStr("fixture-primary"),"deepseek_api_key":SecretStr("fixture-fallback")})
    routes=[]
    async def no_delay(*args): pass
    monkeypatch.setattr("peritus.research.llm.asyncio.sleep",no_delay)
    def respond(request):
        if request.method=="GET":
            if request.url.host=="api.deepinfra.com":
                return httpx.Response(200,json={"model_name":settings.policy['llm']['deepinfra_model']})
            return httpx.Response(200,text="DeepSeek-V4.1-Flash-1214")
        routes.append(request.url.host)
        if request.url.host=="api.deepinfra.com":
            return httpx.Response(503)
        return httpx.Response(200,json={"model":"deepseek-flash","usage":{"prompt_tokens":10,"completion_tokens":5},
            "choices":[{"finish_reason":"stop","message":{"content":"{\"ok\":true}"}}]})
    async with make_pool(settings.database_dsn) as pool, httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result=await ModelRouter(settings,pool,client).complete(MESSAGES,"review")
        assert result['provider']=='deepseek' and result['result']=={'ok':True}
        assert routes==['api.deepinfra.com','api.deepinfra.com','api.deepseek.com']
        async with pool.connection() as conn:
            rows=await (await conn.execute("SELECT * FROM llm_request ORDER BY created_at")).fetchall()
        assert len(rows)==3 and len({row['task_id'] for row in rows})==1
        assert rows[0]['cost_usd'] is None and rows[0]['reserved_usd']>0
        assert rows[2]['cost_usd']==Decimal('0.000025')
        assert rows[2]['usage']['cost_basis']=='conservative_token_ceiling'


@pytest.mark.asyncio
async def test_budget_blocks_concurrent_calls_and_unknown_usage_keeps_reserve(settings):
    policy=copy.deepcopy(settings.policy)
    policy['llm']['daily_budget_usd']=Decimal('.020')
    bounded=settings.model_copy(update={'policy':policy})
    async with make_pool(settings.database_dsn) as pool:
        router=ModelRouter(bounded,pool)
        body=request_body(bounded,'deepinfra','routine',MESSAGES)
        results=await asyncio.gather(*(router.reserve('deepinfra','routine',body,__import__('uuid').uuid4()) for _ in range(3)),return_exceptions=True)
        assert sum(isinstance(result,BudgetExceeded) for result in results)==2
        identity=next(result for result in results if not isinstance(result,Exception))
        await router.finish(identity,'unknown')
        with pytest.raises(BudgetExceeded):
            await router.reserve('deepinfra','routine',body,__import__('uuid').uuid4())


@pytest.mark.asyncio
async def test_configuration_errors_never_silently_fallback(settings):
    settings=settings.model_copy(update={'deepinfra_api_key':SecretStr('fixture-primary'),'deepseek_api_key':SecretStr('fixture-fallback')})
    posts=[]
    def respond(request):
        if request.method=='GET':
            return httpx.Response(200,json={'model_name':settings.policy['llm']['deepinfra_model']})
        posts.append(request.url.host)
        return httpx.Response(422)
    async with make_pool(settings.database_dsn) as pool, httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(LLMError,match='configuration rejected'):
            await ModelRouter(settings,pool,client).complete(MESSAGES)
        assert posts==['api.deepinfra.com']
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT * FROM llm_request')).fetchone()
        assert row['cost_usd']==0


@pytest.mark.asyncio
async def test_incomplete_output_and_missing_usage_never_create_success_or_free_spend(settings):
    settings=settings.model_copy(update={'deepinfra_api_key':SecretStr('fixture-primary')})
    def respond(request):
        if request.method=='GET':
            return httpx.Response(200,json={'model_name':settings.policy['llm']['deepinfra_model']})
        return httpx.Response(200,json={'model':settings.policy['llm']['deepinfra_model'],
            'choices':[{'finish_reason':'length','message':{'content':'{\"ok\":true}'}}]})
    async with make_pool(settings.database_dsn) as pool, httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(LLMError,match='incomplete|authorized model routes failed'):
            await ModelRouter(settings,pool,client).complete(MESSAGES)
        async with pool.connection() as conn:
            rows=await (await conn.execute('SELECT * FROM llm_request ORDER BY route_slot')).fetchall()
        assert len(rows)==2
        assert all(row['cost_usd'] is None and row['reserved_usd']>0 for row in rows)
        assert all(row['usage']['cost_basis']=='reservation_retained_missing_usage' for row in rows)


@pytest.mark.asyncio
async def test_changed_official_alias_release_is_never_called(settings):
    settings=settings.model_copy(update={'deepseek_api_key':SecretStr('fixture-fallback')})
    posts=[]
    def respond(request):
        if request.method=='GET':
            return httpx.Response(200,text='DeepSeek-V4.2-Flash-1101 DeepSeek-V4.1-Flash-1214')
        posts.append(request)
        return httpx.Response(200)
    async with make_pool(settings.database_dsn) as pool, httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(LLMError,match='routes failed'):
            await ModelRouter(settings,pool,client).complete(MESSAGES,probe_provider='deepseek')
        assert not posts
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT count(*) AS n FROM llm_request')).fetchone()
        assert row['n']==0


@pytest.mark.asyncio
async def test_read_only_rpc_and_persistent_allowance(settings):
    policy=copy.deepcopy(settings.policy)
    policy['capture']['rpc_daily_limit']=1
    settings=settings.model_copy(update={'policy':policy,'helius_api_key':SecretStr('fixture')})
    calls=[]
    def respond(request):
        calls.append(json.loads(request.content)['method'])
        return httpx.Response(200,json={'result':123})
    async with make_pool(settings.database_dsn) as pool, httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        rpc=ReadOnlyRPC(settings,pool,client)
        with pytest.raises(RPCError,match='allowlist'):
            await rpc.call('sendTransaction',['anything'])
        assert await rpc.call('getSlot',[])==123
        with pytest.raises(RPCBudgetExceeded):
            await ReadOnlyRPC(settings,pool,client).call('getSlot',[])
        assert calls==['getSlot']
