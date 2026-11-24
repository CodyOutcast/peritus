"""Labeled delayed startup through real controls, graph, broker and serial jobs.

Owner-seeded coverage is synthetic. Provider transport/model decisions are local
stubs. This proves mechanics, never real history, provider acceptance or alpha.
"""
import asyncio
from datetime import datetime,timedelta,timezone
from pathlib import Path
import json
import subprocess
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import SecretStr
import pytest

from peritus.db import make_pool
from peritus.operations import boundary
from peritus.operations.research_control import identities
from peritus.research import graph,tools,jobs,run,registry,web_sources
from peritus.research.job_fence import singleton
from peritus.research.files import canonical
from test_auth import login
from test_private_evaluation import local_settings,add_native
from test_research_controls import approve,health,form
from test_research_graph import ModelStub,ToolStub
from test_research_memory import card
from test_experiment_proposals import request as experiment_request
from test_web_sources import start_task,prepare,request as source_request,reviewed,response


@pytest.mark.asyncio
async def test_collection_only_delayed_enable_grounded_graph_quota_crash_recovery_and_restore(client,settings,monkeypatch,tmp_path):
    settings=local_settings(settings)
    source,auditor=identities(Path.cwd());assert login(client).status_code==303
    approve(settings.database_dsn,source,auditor)
    assert client.post('/research-control',data=form(client)).status_code==409
    assert (await run.operator_research(settings,'replay',336))['state']=='waiting'
    class Forbidden:
        def __getattr__(self,name):raise AssertionError('Collection-only startup cannot call a model or tool broker')
    waiting=await graph.step(settings,tools=Forbidden(),inference=Forbidden())
    assert 'fourteen_audited_days_unavailable' in waiting['reasons']
    assert not client.get('/api/status').json()['research_discovery']['enabled']

    dates=health(settings.database_dsn,auditor)
    begins=datetime.fromisoformat(dates['development_begins_at'])
    await add_native(settings,{'begins_at':begins+timedelta(minutes=1)})
    assert client.post('/research-control',data=form(client),follow_redirects=False).status_code==303
    settings=settings.model_copy(update={'unifuncs_api_key':SecretStr('fixture-key')})
    posts=[];source_id=None;original_retrieved=None
    async with make_pool(settings.database_dsn) as pool:
        async with singleton(settings.database_dsn) as guard:
            task=await start_task(guard,settings,'delayed-start-named-gaps')
            with monkeypatch.context() as patch:
                reviewed(patch)  # Hypothetical total-price contract, stub only.
                def respond(http):
                    # The permanent reservation must be visible on another
                    # backend before the simulated provider sees a submission.
                    with psycopg.connect(settings.database_dsn) as conn:
                        assert conn.execute('SELECT count(*) FROM llm_request').fetchone()==(len(posts)+1,)
                    posts.append(http)
                    return response(http,usage=len(posts)==1)
                async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
                    for index,gap in enumerate(('mechanism_support','opposing_evidence')):
                        prepared,_=await prepare(pool,settings,task,gap=gap)
                        req=source_request(task,prepared,index)
                        result=await web_sources.WebRouter(settings,pool,http).complete(req)
                        assert result['status']=='completed'
                        if index==0:
                            first_operation=req.operation_id;original_retrieved=result['result']['retrieved_at']
                            retained=await tools.call(pool,settings,uuid.uuid4(),{'action':'retain_web_sources',
                                'operation_id':str(first_operation)},cycle_id=task)
                            source_id=retained['data']['sources'][0]['source_id']
                # A bypass/third submission is refused by SQL. Its temporary
                # operation rolls back too; no unfinished logical search is made.
                original=(await (await guard.execute('SELECT request,request_hash FROM research_web_operation WHERE id=%s',
                    (first_operation,))).fetchone())
                with pytest.raises(psycopg.errors.RaiseException,match='quota exhausted'):
                    async with guard.connection.transaction():
                        third=uuid.uuid5(task,'web/2')
                        await guard.connection.execute('''INSERT INTO research_web_operation(id,graph_task_id,decision,request,request_hash,state)
                            VALUES(%s,%s,2,%s,%s,'running')''',(third,str(task),Jsonb(original['request']),original['request_hash']))
                        await guard.connection.execute("""INSERT INTO llm_request(id,task_id,provider,model,profile,request_hash,state,reserved_usd)
                            VALUES(%s,%s,'unifuncs','s3-pro','deep_search','h','reserved',1)""",(uuid.uuid4(),third))
            assert len(posts)==2
            idea=uuid.uuid5(registry.NAMESPACE,registry.load_idea(settings.config_file.parent).digest)
            conclusion=await graph.Runtime(ToolStub(pool,settings),None,guard,settings).record({
                'task_id':str(task),'idea_id':str(idea),'step':2,'reason':'labeled_named_gap_quota_rehearsal','context':{}})
            await guard.execute("UPDATE research_graph_task SET state='completed',result=%s WHERE id=%s",
                (Jsonb({'scope':'untrusted_research_task','note_id':conclusion['note_id'],
                    'trading_authorized':False,'qualification_eligible':False}),str(task)))

        # The current graph grounds and admits the original card within the
        # same bounded task, retaining its automatic exact-card retrieval.
        tool_client=ToolStub(pool,settings);model=ModelStub([{'action':'read_research_memory','query':'momentum provider'}])
        first=await graph.step(settings,tools=tool_client,inference=model)
        original_card=card(idea,origin='external_claim',source_ids=[source_id],
            mechanism='Exhausted recent demand may favor a causal reversal score at the same age and reserve-depth eligibility.',
            prediction='Recent losers should outperform at a fixed fifteen-minute horizon after the original modeled SOL costs.',direction='negative')
        model.requests.append({'action':'propose_hypothesis','memory_call_id':str(uuid.uuid5(uuid.UUID(first['task_id']),'tool/0')),'card':original_card})
        await graph.step(settings,tools=tool_client,inference=model)
        async with pool.connection() as conn:
            note=(await (await conn.execute("SELECT id FROM research_note WHERE kind='hypothesis_card'")).fetchone())['id']
        model.requests.append(experiment_request(note,uuid.uuid5(uuid.UUID(first['task_id']),'new-card-memory/1'),analysis='replay_stability',
            parameters={'feature':'price_reversal','lookback_minutes':15,'horizon_minutes':15,'top_n':3}))
        completed=await graph.step(settings,tools=tool_client,inference=model)
        assert completed['state']=='waiting' and completed['decisions']==3,completed
        assert (await graph.step(settings,tools=tool_client,inference=Forbidden()))['reason']=='serial_admission_pending'

    monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    monkeypatch.setattr(boundary,'check',lambda _:{'state':'passed'})
    async def interrupted(*args,**kwargs):raise RuntimeError('Labeled stop after original grounded plan')
    with monkeypatch.context() as patch:
        patch.setattr(asyncio,'create_subprocess_exec',interrupted)
        with pytest.raises(RuntimeError,match='Labeled stop'):await jobs.work(settings,scheduled=True)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        original_job=conn.execute('SELECT * FROM research_run_job').fetchone()
        original_receipts=conn.execute("SELECT * FROM research_tool_call WHERE action IN ('admit_experiment','freeze_experiment_plan','bind_experiment_plan') ORDER BY id").fetchall()
        # The first interruption occurs before packet preparation/freezing.
        assert original_job['attempt']==1 and [r['action'] for r in original_receipts]==['admit_experiment']
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==5
    assert client.post('/research-control',data=form(client,'pause'),follow_redirects=False).status_code==303
    assert (await jobs.work(settings,scheduled=True))['state']=='waiting'
    assert (await run.operator_research(settings,'replay',336))['state']=='waiting'
    assert client.post('/research-control',data=form(client),follow_redirects=False).status_code==303
    assert (await run.operator_research(settings,'replay',336))['reason']=='original_job_first'
    result=await jobs.work(settings,scheduled=True)
    assert result['state']=='completed' and result['outcome']=='insufficient_evidence'
    async with make_pool(settings.database_dsn) as pool:
        await graph.step(settings,tools=ToolStub(pool,settings),inference=Forbidden())
        completed=await graph.step(settings,tools=ToolStub(pool,settings),inference=Forbidden())
        assert completed['state']=='completed' and completed['reason']=='proposal_admitted' and completed['decisions']==3,completed
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        receipts=conn.execute("SELECT * FROM research_tool_call WHERE action IN ('admit_experiment','freeze_experiment_plan','bind_experiment_plan') ORDER BY id").fetchall()
        assert {r['action'] for r in receipts}=={'admit_experiment','freeze_experiment_plan','bind_experiment_plan'}
        assert [r for r in receipts if r['action']=='admit_experiment']==original_receipts
        assert conn.execute('SELECT attempt FROM research_run_job').fetchone()['attempt']==2

    # A measured sparse/zero-result development report does not manufacture a
    # worthwhile improvement or a free second set of mandatory reference books.
    async with make_pool(settings.database_dsn) as pool:
        memory=uuid.uuid4();await tools.call(pool,settings,memory,{'action':'read_research_memory','query':'momentum provider'})
        finding=await tools.call(pool,settings,uuid.uuid4(),{'action':'propose_hypothesis','memory_call_id':str(memory),
            'card':card(idea,origin='development_result',development_run_ids=[result['run_id']],
                limitations='Labeled sparse development input remains insufficient and provides no repeatable positive after-cost finding.')})
        memory=uuid.uuid4();await tools.call(pool,settings,memory,{'action':'read_research_memory','query':'momentum provider'})
        denied=await tools.call(pool,settings,uuid.uuid4(),experiment_request(finding['data']['note_id'],memory,purpose='improvement',
            parameters={'feature':'price_reversal','lookback_minutes':30,'horizon_minutes':15,'top_n':3}))
        assert denied['data']['state']=='blocked_evidence'
    status=client.get('/api/status').json()
    assert status['research_round']['used']==5 and status['research_discovery']['new_candidate_opportunities']==1
    assert status['research_discovery']['blocked']==1 and status['research_discovery']['pending']==0
    assert status['research_search']['quota']['used']==2 and not status['research_search']['charge_contract_reviewed']
    assert not status['control']['authorized_capital'] and status['control']['execution_mode']=='disabled'
    assert client.post('/research-control',data=form(client,'pause'),follow_redirects=False).status_code==303

    dump=tmp_path/'startup.dump';done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    recipe=Path('deploy/restore-check.sh').read_text()
    with psycopg.connect(settings.database_dsn) as conn:
        for marker in ('unifuncs_research_search','shared_research_rounds','frozen_experiment_plans','grounded_experiment_admission','research_discovery_status'):
            start=recipe.index('  -- '+marker+'_restore_v1_begin');end=recipe.index('  -- '+marker+'_restore_v1_end')
            conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
    restored=client.get('/api/status').json()
    assert restored['research_round']['used']==5 and restored['research_search']['quota']['used']==2
    assert not restored['research_control']['enabled'] and restored['research_discovery']['new_candidate_opportunities']==1
    async with make_pool(settings.database_dsn) as pool:
        retained=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_source','source_id':source_id})
        assert retained['data']['retrieved_at']==original_retrieved and not retained['data']['claim_accepted']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM llm_request').fetchone()['n']==2
        assert conn.execute('SELECT count(*) AS n FROM llm_request WHERE cost_usd IS NULL').fetchone()['n']==1
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==5
    assert len(posts)==2 and client.get('/reports/'+result['run_id']+'/report.json').status_code==200
