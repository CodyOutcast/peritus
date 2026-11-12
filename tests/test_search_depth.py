"""Operator request-quota search: local transport only, no paid provider calls."""
import asyncio,json,uuid
from pathlib import Path
from decimal import Decimal
import httpx,psycopg,pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from peritus.db import make_pool
from peritus.research import web_sources,search_contract,llm
from peritus.research.files import canonical
from peritus.research.job_fence import singleton
from test_web_sources import configured,start_task,prepare,request,response,legacy_contract


@pytest.mark.asyncio
async def test_count_limited_search_persists_slot_before_io_and_tracks_cny_with_unknown_usd(settings):
    settings=await configured(settings);seen=[]
    def respond(http):
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as c:
            rows=c.execute("SELECT state,reserved_usd,cost_usd FROM llm_request WHERE provider='unifuncs'").fetchall()
            assert len(rows)==len(seen)+1 and rows[-1]['state']=='reserved'
            assert all(r['reserved_usd']==0 and r['cost_usd'] is None for r in rows)
        seen.append(json.loads(http.content));return response(http)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            router=web_sources.WebRouter(settings,pool,http)
            for i,gap in enumerate(('mechanism_support','opposing_evidence','market_transfer')):
                prepared,_=await prepare(pool,settings,task,gap=gap)
                result=await router.complete(request(task,prepared,i))
                assert result['status']==('completed' if i<2 else 'waiting')
            assert result['code']=='search_daily_quota'
    assert len(seen)==2 and all(r['max_depth']==3 for r in seen)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as c:
        rows=c.execute("SELECT * FROM llm_request WHERE provider='unifuncs'").fetchall()
        assert all(r['reserved_usd']==0 and r['cost_usd'] is None for r in rows)
        assert all(r['usage']['billing']['estimated_cost_cny']=='0.006' for r in rows)
        assert all(r['usage']['billing']['usd_cost_status']=='unknown' for r in rows)
        assert c.execute('SELECT research_search_quota() AS q').fetchone()['q']['used']==2
        with pytest.raises(psycopg.errors.RaiseException):
            with c.transaction():c.execute("UPDATE llm_request SET cost_usd=0 WHERE id=%s",(rows[0]['id'],))


@pytest.mark.asyncio
async def test_operator_search_uses_request_quota_while_original_inference_dollar_budget_still_blocks(settings):
    settings=await configured(settings)
    with psycopg.connect(settings.database_dsn) as c:
        c.execute("INSERT INTO llm_request(id,task_id,provider,model,profile,request_hash,state,reserved_usd) VALUES(%s,%s,'deepinfra','fixture','research','h','unknown',10)",(uuid.uuid4(),uuid.uuid4()))
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);prepared,_=await prepare(pool,settings,task)
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as http:
            result=await web_sources.WebRouter(settings,pool,http).complete(request(task,prepared))
            assert result['status']=='completed'
        with pytest.raises(llm.BudgetExceeded):
            await llm.ModelRouter(settings,pool).reserve('deepinfra','research',{'model':'fixture','max_tokens':100},uuid.uuid4())


@pytest.mark.asyncio
async def test_unknown_search_outcomes_keep_daily_slots_without_an_invented_cost(settings):
    settings=await configured(settings);posts=[]
    def respond(http):posts.append(http);return httpx.Response(429,headers={'Retry-After':'3600'})
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            router=web_sources.WebRouter(settings,pool,http)
            for i,gap in enumerate(('mechanism_support','opposing_evidence','market_transfer')):
                prepared,_=await prepare(pool,settings,task,gap=gap)
                result=await router.complete(request(task,prepared,i))
            assert result['code']=='search_daily_quota' and len(posts)==2
    with psycopg.connect(settings.database_dsn) as c:
        assert c.execute("SELECT count(*) FROM llm_request WHERE provider='unifuncs' AND state='unknown' AND cost_usd IS NULL AND reserved_usd=0").fetchone()==(2,)


@pytest.mark.asyncio
async def test_old_pre_dispatch_charge_block_does_not_poison_a_new_operator_authorized_search(settings,monkeypatch):
    settings=await configured(settings);policy=search_contract.load(Path('config'));posts=[]
    def respond(http):posts.append(http);return response(http)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            router=web_sources.WebRouter(settings,pool,http)
            with monkeypatch.context() as patch:
                patch.setattr(search_contract,'load',lambda _:legacy_contract())
                prepared,_=await prepare(pool,settings,task)
                assert (await router.complete(request(task,prepared)))['status']=='unavailable'
            prepared,_=await prepare(pool,settings,task)
            result=await router.complete(request(task,prepared,1))
            assert result['status']=='completed' and len(posts)==1


@pytest.mark.parametrize('depth',[4,25,True,'3',None])
def test_policy_rejects_unapproved_depth(depth):
    value=search_contract.load(Path('config')).model_dump(mode='json')|{'max_depth':depth}
    with pytest.raises(ValueError):search_contract.SEARCH_CONTRACT.validate_json(canonical(value))


@pytest.mark.asyncio
@pytest.mark.parametrize('field,changed',[('max_depth',4),('max_depth','3'),('max_depth',None),('daily_submission_limit',3),('authorization','invented')])
async def test_database_refuses_quota_reservation_with_changed_operator_policy(settings,field,changed):
    settings=await configured(settings)
    async with make_pool(settings.database_dsn) as pool,singleton(settings.database_dsn) as guard:
        task=await start_task(guard,settings);prepared,data=await prepare(pool,settings,task)
        contract=search_contract.load(Path('config')).model_dump(mode='json')|{field:changed}
        operation=uuid.uuid4()
        value={'action':'deep_search','prepared_call_id':str(prepared),'topic_hash':data['topic_hash'],'question':data['question'],
            'model':'s3-pro','contract':contract,'contract_hash':web_sources.digest(contract)}
        await guard.execute("INSERT INTO research_web_operation(id,graph_task_id,decision,request,request_hash,state) VALUES(%s,%s,0,%s,%s,'running')",(operation,str(task),Jsonb(value),web_sources.digest(value)))
        with pytest.raises(psycopg.errors.RaiseException,match='Operator search quota'):
            async with guard.connection.transaction():
                await guard.connection.execute("INSERT INTO llm_request(id,task_id,provider,model,profile,request_hash,state,reserved_usd) VALUES(%s,%s,'unifuncs','s3-pro','deep_search','h','reserved',0)",(uuid.uuid4(),operation))
