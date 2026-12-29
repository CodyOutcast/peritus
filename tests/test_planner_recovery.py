"""Replay bounded planner recovery with fake inference and the test ledger."""
import json
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.types.json import Jsonb

from peritus.db import make_pool
from peritus.research import graph, graph_spec, ideation, registry, tools
from peritus.research.context import screen_inventory
from peritus.research.files import canonical
from peritus.research.job_fence import singleton
from peritus.research.spec import OpportunityPolicy
from test_research_graph import admitted, ToolStub
from test_strategy_creation import CreativeModel, draft
from test_research_watch import watch, sample, HEALTHY


def screen(i,feature='momentum'):
    return dict(calculation_hash=f'{i:064x}',feature=feature,lookback_minutes=15,
        horizon_minutes=15,top_n=3,warmup_minutes=30,components=None,
        opportunity_policy=OpportunityPolicy().model_dump(),state='insufficient')


def test_history_covers_previous_blind_spots_and_never_treats_overflow_as_free():
    rows=[screen(i) for i in range(17)]
    rows[9].update(feature='observed_activity_intensity',lookback_minutes=60,warmup_minutes=65)
    rows[15].update(feature='physical_depth_growth',state='technical_failure')
    rows[16].update(feature='rank_blend',components=[{'feature':'momentum','weight':1},{'feature':'range_position','weight':2}],
                    opportunity_policy=OpportunityPolicy(age_band='after_two_hours').model_dump())
    inventory=screen_inventory(rows+[rows[0]])
    assert inventory['count']==17 and inventory['omitted']=={}
    assert inventory['by_feature']['observed_activity_intensity']==[[60,15,3,'insufficient']]
    assert inventory['by_feature']['physical_depth_growth']==[[15,15,3,'technical_failure']]
    blend=inventory['by_feature']['rank_blend'][0][-1]
    assert blend['components']==rows[16]['components'] and blend['opportunity_policy']==rows[16]['opportunity_policy']
    full=screen_inventory(rows+[screen(i) for i in range(17,500)])
    assert len(canonical(full))<=1500 and full['count']==500 and full['omitted']['momentum']>0
    assert sum(map(len,full['by_feature'].values()))+sum(full['omitted'].values())==500
    assert full['by_feature']['physical_depth_growth']==inventory['by_feature']['physical_depth_growth']
    assert full['sha256']!=inventory['sha256']
    gen={'brief':{'experiment_feasibility':{'unavailable_screen_slots':full}}}
    assert graph.occupied_screens(gen,'physical_depth_growth')['unavailable']==[[15,15,3,'technical_failure']]


async def old_draft(settings,pool,measurement):
    task=uuid.uuid4()
    async with singleton(settings.database_dsn) as guard:
        idea=await registry.register_idea(guard.connection,registry.load_idea(Path('config')))
        source=graph_spec.identity(Path.cwd())
        manifest={'version':graph_spec.VERSION,'source_hash':source,'idea_id':str(idea),'maximum_decisions':8,
            'auditor_hash':graph.auditor_hash(Path.cwd()),'trading_authorized':False,'qualification_eligible':False,
            'context':{'revision':'earlier'}}
        await guard.execute("""INSERT INTO research_graph_task(id,idea_id,source_hash,input_hash,manifest,owner_pid)
            VALUES(%s,%s,%s,%s,%s,pg_backend_pid())""",(str(task),idea,source,uuid.uuid4().hex*2,Jsonb(manifest)))
        item=draft(**({'measurement':measurement} if measurement else {}),trigger='Distinct earlier reversal contrast against the registry baseline.')
        body={'version':'strategy_draft_v1','task_id':str(task),'index':0,'draft':item,'core_hash':ideation.core_hash(item)}
        receipt=await tools.call(pool,settings,uuid.uuid5(task,'draft/0'),{'action':'record_note','kind':'finding',
            'idea_id':str(idea),'text':canonical(body).decode()},cycle_id=task)
        await guard.execute("UPDATE research_graph_task SET state='completed',result=%s WHERE id=%s",
            (Jsonb({'scope':'untrusted_research_task','trading_authorized':False,'qualification_eligible':False,
                    'reason':'record_note','note_id':receipt['data']['note_id']}),str(task)))
        return receipt['data']['note_id']


@pytest.mark.asyncio
@pytest.mark.parametrize('measurement',[None,'price_reversal','momentum'])
async def test_one_preexisting_draft_review_with_fresh_broker_reads_no_invention_or_chain(settings,measurement):
    settings=await admitted(settings)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute("""CREATE OR REPLACE FUNCTION research_round_status() RETURNS jsonb
            LANGUAGE sql STABLE AS $$SELECT '{"program_id":"fixture","remaining":10,"used":17,"round_id":"fixture"}'::jsonb$$""")
    class Reuse(ToolStub):
        async def call(self,identity,payload,**kwargs):
            if payload['action']=='propose_experiment':
                return {'status':'completed','result':{'action':'propose_experiment','data':{'state':'evidence_reused',
                    'existing_evidence':{'run_id':str(uuid.uuid4()),'calculation_hash':'a'*64}}}}
            return await super().call(identity,payload,**kwargs)
    class Exhaust(CreativeModel):
        async def complete(self,identity,messages,**kw):
            if kw['decision']<(1 if measurement=='momentum' and not child else 3):return await super().complete(identity,messages,**kw)
            self.calls.append((identity,json.loads(messages[0]['content']),kw))
            return {'status':'completed','result':{'request':{'action':'search_catalog','query':f"unused {kw['decision']}"},
                'rationale':'Labeled exhaustion of this bounded synthetic task.'}}
    async with make_pool(settings.database_dsn) as pool:
        note=await old_draft(settings,pool,measurement)
        broker=Reuse(pool,settings,legacy_context=False)
        for child in (False,True):
            model=Exhaust()
            for _ in range(12):
                result=await graph.step(settings,tools=broker,inference=model)
                if result['state']=='completed':break
            assert result['reason']=='decision_allowance_exhausted',result
            if measurement=='momentum' and not child:assert 'stop_detail' not in result
            else:assert result['stop_detail']=='duplicate_screen_exhaustion'
            assert result['decisions']==8
            if not child:
                assert result['review_candidates'][0]['note_id']==note
                parent=result['task_id']
            else:
                assert 'review_candidates' not in result and parent!=result['task_id']
                assert [kw['decision'] for _,_,kw in model.calls]==list(range(1,8))
                assert model.calls[0][1]['invention']['selected_draft']['note_id']==note
                assert all(kw['contract']!='strategy_drafts' for _,_,kw in model.calls)
        for _ in range(2):
            wait=await graph.step(settings,tools=broker,inference=model)
            assert wait['task_id']==result['task_id'] and wait['reason']=='unchanged_backlog_already_processed'
        async with pool.connection() as conn:
            status=await (await conn.execute("SELECT updated_at,details FROM service_status WHERE name='research_context'")).fetchone()
            assert status['details']['reason']=='duplicate_screen_exhaustion'
            assert watch.assess(sample(context_failure=status),{},HEALTHY,status['updated_at'])[0]=='stalled'
            assert (await (await conn.execute('SELECT count(*) n FROM research_graph_task')).fetchone())['n']==3
            for table in ('strategy_trial','llm_request','research_run_job'):
                assert (await (await conn.execute('SELECT count(*) n FROM '+table)).fetchone())['n']==0
            calls=await (await conn.execute("SELECT action,request FROM research_tool_call WHERE graph_task_id=%s ORDER BY created_at",(result['task_id'],))).fetchall()
            assert calls[0]['action']=='read_notes' and calls[0]['request']['note_id']==note
            assert any(r['action']=='propose_hypothesis' and r['request']['card']['invention']['draft_note_id']==note for r in calls)


@pytest.mark.asyncio
async def test_overflow_checks_frozen_feature_and_horizon_against_original_days(settings,monkeypatch):
    from peritus.research import context,memory
    settings=await admitted(settings)
    rows=[screen(i)|{'horizon_minutes':30} for i in range(80)]
    rows.append(screen(80)|{'state':'technical_failure'})
    slots=screen_inventory(rows)
    assert slots['omitted']['momentum']>0 and all(r[1]==30 for r in slots['by_feature']['momentum'])
    async def history(conn,window,health,policy):
        assert window['program_id']=='fixture' and policy=='policy'
        return rows
    monkeypatch.setattr(context,'screen_rows',history)
    async with make_pool(settings.database_dsn) as pool, singleton(settings.database_dsn) as guard:
        task=uuid.uuid4()
        idea=await registry.register_idea(guard.connection,registry.load_idea(Path('config')))
        source=graph_spec.identity(Path.cwd())
        data={'program_id':'fixture','development_begins_at':'2026-01-01T00:00:00Z','development_ends_at':'2026-01-15T00:00:00Z'}
        ctx={'revision':'fixture','idea_generation':{'brief':{'experiment_feasibility':{'unavailable_screen_slots':slots}}},
            'health':{'data':data},'backlog':{'policy_hash':'policy'}}
        manifest={'version':graph_spec.VERSION,'source_hash':source,'idea_id':str(idea),'maximum_decisions':8,
            'auditor_hash':graph.auditor_hash(Path.cwd()),'trading_authorized':False,'qualification_eligible':False,'context':ctx}
        await guard.execute("""INSERT INTO research_graph_task(id,idea_id,source_hash,input_hash,manifest,owner_pid)
            VALUES(%s,%s,%s,%s,%s,pg_backend_pid())""",(str(task),idea,source,uuid.uuid4().hex*2,Jsonb(manifest)))
        async def retain(name,body):
            reply=await tools.call(pool,settings,uuid.uuid5(task,name),{'action':'record_note','kind':'finding',
                'idea_id':str(idea),'text':canonical(body).decode()},cycle_id=task)
            return reply['data']['note_id']
        note=await retain('draft/0',{'draft':draft(measurement='momentum')})
        await retain('draft/manifest',{'selected_index':0,'draft_note_ids':[note]})
        async with pool.connection() as conn:
            scoped=await memory.retrieve(conn,'path',5,draft_task=task)
            assert scoped['focused_screens']['by_feature']=={'momentum':[[15,15,3,'technical_failure']]}
            assert 'focused_screens' not in await memory.retrieve(conn,'path',5)


@pytest.mark.asyncio
async def test_retained_review_cannot_switch_cards_or_promote_another_run():
    from test_experiment_proposals import request
    from test_research_memory import card
    review,other,receipt,working=map(str,(uuid.uuid4() for _ in range(4)))
    state={'status':'proposed','context':{'retained_review':{'note_id':review}},'invention':{'selected_index':0},
        'working_card':{'data':{'note_id':working,'card':{'hypothesis':{'invention':{'draft_note_id':review}}}}}}
    runtime=graph.Runtime(None,None,None,None)
    async def check(payload):
        return await runtime.validate(state|{'proposal':{'request':payload}})
    for payload in [request(other,receipt),request(working,receipt,purpose='improvement'),
            {'action':'propose_hypothesis','memory_call_id':receipt,'card':card(other)},
            {'action':'propose_advancement','run_id':other,'stage':'validation','rationale':'A synthetic out of scope advancement request.'}]:
        assert await check(payload)=={'status':'record','reason':'retained_draft_unavailable'}
    assert (await check(request(working,receipt)))['status']=='validated'


def test_no_follow_up_from_a_child_legacy_round_consumed_core_or_unrelated_stop():
    rows=[dict(note_id=str(i),core_hash=str(i//2)) for i in range(8)]
    state={'reason':'decision_allowance_exhausted','resolved_experiments':[{'draft_note_id':'0'}],
        'invention':{'drafts':[rows[2]]},'completed_reads':[{'action':'read_notes','note_id':'4'}],
        'context':{'round_allowance':{'remaining':10,'program_id':'fixture'},
            'idea_generation':{'unformalized_drafts':rows}}}
    assert graph.remaining_drafts(state)==[rows[6]]
    for overrides in ({'retained_review':rows[4]},{'round_allowance':{'remaining':10}},
            {'round_allowance':{'remaining':0,'program_id':'fixture'}}):
        assert not graph.remaining_drafts(state|{'context':state['context']|overrides})
    assert not graph.remaining_drafts(state|{'reason':'record_note'})
    assert not graph.remaining_drafts(state|{'resolved_experiments':[]})
    rejected={'action':'tool_rejected','data':{'rejected_action':'propose_hypothesis'}}
    refusal=state|{'resolved_experiments':[],'reason':'unchanged_tool_policy_rejection'}
    assert graph.remaining_drafts(refusal|{'recent':[rejected]})==[rows[0],rows[6]]
    assert not graph.remaining_drafts(refusal)


def test_depth_horizon_is_checked_on_new_batches_without_breaking_historical_reads():
    from test_strategy_creation import batch
    old=draft(measurement='depth_deficit_avoidance',horizon_minutes=30)
    assert not ideation.supported_horizon(ideation.StrategyDraft.model_validate(old))
    with pytest.raises(ValueError,match='15-minute'):
        ideation.StrategyDrafts.model_validate(batch(old))
    assert ideation.StrategyDrafts.model_validate(batch(old|{'horizon_minutes':15})).hypotheses


@pytest.mark.asyncio
async def test_initial_receipt_survives_two_narrow_reads_without_mixing_evidence():
    from test_research_memory import card
    owner,source,run,note,initial,narrow,latest=[str(uuid.uuid4()) for _ in range(7)]
    runtime=graph.Runtime(None,None,None,None)
    state={'step':0,'invention':{'drafts':[{}]}}
    for identity in (initial,narrow,latest):
        data={'memory_call_id':identity,'ideas':[{'idea_id':owner}],'notes':[],
            'sources':[{'source_id':source}] if identity==initial else [],
            'development_evidence':[{'run_id':run}],'technical_failures':[]}
        state.update(status='invention_acted' if identity==initial else 'acted',
            reply={'action':'read_research_memory','data':data})
        state.update(await runtime.evaluate(state))
    assert [r['data']['memory_call_id'] for r in state['memory_receipts']]==[narrow,latest]
    request={'action':'propose_hypothesis','memory_call_id':latest,
        'card':card(owner,version='research_hypothesis_v1',source_ids=[source],development_run_ids=[run],invention={'draft_note_id':note,
            'selection_reason':'This original path has an observable discriminator.',
            'material_difference':'The untested explanation distinguishes persistence from isolated repricing.'})}
    validated=await runtime.validate(state|{'status':'proposed','proposal':{'request':request}})
    assert validated['request']==request|{'memory_call_id':initial}
    assert validated['receipt_binding']['proposed_memory_call_id']==latest
    assert not graph.hypothesis_receipt(state,validated['request'])
    state['draft_receipt']['development_evidence']=[]
    assert not graph.hypothesis_receipt(state,request)
    state['draft_receipt']['development_evidence']=[{'run_id':source}]
    assert not graph.hypothesis_receipt(state,request)
