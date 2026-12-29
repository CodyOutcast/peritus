"""Sealed program rotation uses the ordinary scheduler, fixture model and real checkpoints."""
from datetime import datetime,timedelta,timezone
import re
import uuid

import psycopg
import pytest

from peritus.db import make_pool
from peritus.research import graph,ideation,learning,model_contracts
from peritus.research.files import canonical
from peritus.research.planning_tables import nested_columns
from peritus.research.tool_contracts import ToolDecision
from test_research_graph import ToolStub,admitted
from test_strategy_creation import CreativeModel
from test_research_memory import card

ALLOWANCE={'program_id':'fixture','remaining':10,'allowance_kind':'existing_spend_and_compute_limits'}


def generation():
    plan=learning.agenda({'data':{'development_data_ready':True}},ALLOWANCE,[],list(learning.QUESTIONS))
    return {'brief':{'experiment_feasibility':{'questions':nested_columns(plan['questions'],sparse=True)}}}


def test_rotation_visits_all_affordable_questions_before_revisiting_with_a_new_contrast():
    g=generation();allowance=ALLOWANCE|{'remaining':1}
    process=[]
    for turn in range(1,len(learning.QUESTIONS)*2):
        next_one=ideation.next_question(g,allowance,None)
        assert next_one['turn']==turn and next_one['feature']!='depth_deficit_avoidance'
        process.append((next_one['feature'],next_one['cycle']))
        g['rotation']=next_one
    assert {f for f,c in process if c==0}==set(learning.QUESTIONS)-{'depth_deficit_avoidance'}
    assert len(set(process))==len(process)
    assert ideation.next_question(generation(),ALLOWANCE,'momentum')['feature']!='momentum'
    for changes in ({'remaining':0},{'remaining':None},{'program_id':None},{'allowance_kind':'counted_round'}):
        assert not ideation.next_question(generation(),ALLOWANCE|changes,None)
    assert not ideation.next_question({},ALLOWANCE,None)


def test_only_closed_planning_outcomes_rotate_and_backoff_is_bounded():
    s={'context':{'idea_generation':generation(),'round_allowance':ALLOWANCE},'step':8}
    for reason in ('decision_allowance_exhausted','unchanged_reused_calculation','model_operation_terminal',
                   'unchanged_experiment_evidence_rejection','record_note','no_coherent_hypothesis','repeated_draft_core'):
        assert graph.next_idea(s|{'reason':reason})
    for reason in ('technical_deferrals_exhausted','proposal_admitted','serial_admission_unavailable',
                   'source_review_record_unavailable','budget_exhausted','new_card_read_unavailable'):
        assert not graph.next_idea(s|{'reason':reason})
    for key in ('job_id','pending_proposal_id'):
        assert not graph.next_idea(s|{'reason':'record_note',key:'reserved'})
    now=datetime.now(timezone.utc)
    for turn,minutes in ((1,0),(2,1),(3,2),(4,4),(10,30),(9999,30)):
        assert graph.idea_deadline({'finished_at':now,'next_idea':{'turn':turn}})==now+timedelta(minutes=minutes)


@pytest.mark.asyncio
async def test_sealed_duplicate_rotates_after_model_failure_and_survives_restarts(settings,monkeypatch):
    settings=await admitted(settings)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute("""CREATE OR REPLACE FUNCTION research_round_status() RETURNS jsonb
            LANGUAGE sql STABLE AS $$SELECT '{"program_id":"fixture","remaining":10,"used":17,
                "round_id":"fixture","allowance_kind":"existing_spend_and_compute_limits"}'::jsonb$$""")
    class Failed(CreativeModel):
        async def complete(self,identity,messages,**kw):
            if kw['decision']:return {'status':'failed','code':'model_failed'}
            return await super().complete(identity,messages,**kw)
    async with make_pool(settings.database_dsn) as pool:
        broker=ToolStub(pool,settings,legacy_context=False)
        async def finish(model):
            for _ in range(12):
                result=await graph.step(settings,tools=broker,inference=model)
                if result['state']=='completed':return result
            pytest.fail(str(result))
        first=await finish(Failed())
        assert first['reason']=='model_operation_terminal' and first['next_idea']['turn']==1
        second_model=CreativeModel()
        second=await finish(second_model)
        assert first['task_id']!=second['task_id'] and second['reason']=='repeated_draft_core'
        assert second['selected_core']==first['selected_core'] and second['decisions']==1
        assert second['next_idea']['turn']==2 and len(second_model.calls)==1
        original=second_model.calls[0][1]['context']['new_question']
        prior=len(broker.calls)
        for _ in range(2):
            idle=await graph.step(settings,tools=broker,inference=second_model)
            assert idle['reason']=='next_idea_cooldown' and idle['task_id']==second['task_id']
        assert len(broker.calls)==prior and len(second_model.calls)==1
        monkeypatch.setattr(graph,'idea_deadline',lambda prior:prior['finished_at'])
        third_model=CreativeModel(empty=True)
        third=await finish(third_model)
        assert third['reason']=='no_coherent_hypothesis' and third['next_idea']['turn']==3
        assert third_model.calls[0][1]['context']['new_question']!=original
        async with pool.connection() as conn:
            rows=await (await conn.execute('SELECT input_hash,manifest FROM research_graph_task')).fetchall()
            assert len({row['input_hash'] for row in rows})==3
            assert len({row['manifest']['context']['revision'] for row in rows})==1
            for table in ('strategy_trial','llm_request','research_run_job'):
                assert (await (await conn.execute('SELECT count(*) n FROM '+table)).fetchone())['n']==0


@pytest.mark.asyncio
async def test_budget_deadline_does_not_consume_a_technical_retry():
    state={'status':'deferred','reason':'budget_exhausted','deferrals':7,
           'retry_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()}
    assert await graph.Runtime(None,None,None,None).evaluate(state)=={'status':'waiting'}


def test_one_schema_repair_gets_a_safe_actionable_hint_without_rejected_text():
    assert all(re.fullmatch('[a-z][a-z0-9_]{0,63}',c) for c in model_contracts.REPAIR_CODES.values())
    contract=model_contracts.Contract(ToolDecision)
    body={'request':{'action':'propose_hypothesis','memory_call_id':str(uuid.uuid4()),
        'card':card(uuid.uuid4(),origin='external_claim')},'rationale':'UNTRUSTED_REJECTED_CONTENT'}
    with pytest.raises(model_contracts.OutputError) as exc:contract.validate(canonical(body).decode())
    assert exc.value.codes==['external_claim_requires_source_ids']
    assert 'UNTRUSTED_REJECTED_CONTENT' not in str(contract.repair_messages([],exc.value.codes))
    assert model_contracts.repair_code({'type':'value_error','msg':'Value error, SECRET'})=='value_error'


def test_large_rotations_restore_exact_questions_and_reject_changed_meanings(monkeypatch):
    from test_research_context_bound import program_context
    context=program_context()
    context['idea_generation']['brief']['experiment_feasibility']=generation()['brief']['experiment_feasibility']
    questions=graph.expanded_planning(context)['idea_generation']['brief']['experiment_feasibility']['questions']
    rotation={'turn':14,'feature':'momentum','cycle':0,'visited':list(learning.QUESTIONS)[1:]}
    receipt=uuid.uuid4()
    for n in range(0,33000,250):
        context['required']='z'*n
        manifest=graph.admission_manifest(context,context['health'],receipt,rotation=rotation)
        assert manifest
        sealed=manifest['context']
        if 'question_text_sha256' in sealed['idea_generation']['brief']['experiment_feasibility']:break
    else:pytest.fail('No final compact representation exercised')
    assert manifest['context_receipt']['context_sha256']==graph.digest(context)
    restored=graph.expanded_planning(sealed)
    assert restored['idea_generation']['brief']['experiment_feasibility']['questions']==questions
    assert restored['idea_generation']['rotation']==rotation
    assert graph.expanded_planning(restored)==restored
    monkeypatch.setitem(learning.QUESTIONS,'momentum','changed meaning')
    with pytest.raises(ValueError,match='identity changed'):graph.expanded_planning(sealed)


@pytest.mark.asyncio
async def test_review_exhaustion_leads_to_independent_invention_instead_of_another_review(settings):
    from test_planner_recovery import old_draft
    settings=await admitted(settings)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute("""CREATE OR REPLACE FUNCTION research_round_status() RETURNS jsonb
            LANGUAGE sql STABLE AS $$SELECT '{"program_id":"fixture","remaining":10,"used":17,
                "round_id":"fixture","allowance_kind":"existing_spend_and_compute_limits"}'::jsonb$$""")
    class Dry(CreativeModel):
        async def complete(self,identity,messages,**kw):
            if kw['decision']==0:return await super().complete(identity,messages,**kw)
            return {'status':'completed','result':{'request':{'action':'search_catalog','query':str(identity)},
                'rationale':'Labelled finite review that has no admitted experiment.'}}
    async with make_pool(settings.database_dsn) as pool:
        note=await old_draft(settings,pool,'price_reversal')
        broker=ToolStub(pool,settings,legacy_context=False)
        async def finish(model):
            for _ in range(12):
                result=await graph.step(settings,tools=broker,inference=model)
                if result['state']=='completed':return result
            pytest.fail(str(result))
        first=await finish(Dry())
        assert first['review_candidates'][0]['note_id']==note
        review=await finish(Dry())
        assert review['reason']=='decision_allowance_exhausted' and 'review_candidates' not in review
        assert review['next_idea']['turn']==1
        fresh=CreativeModel(empty=True)
        following=await finish(fresh)
        assert len({first['task_id'],review['task_id'],following['task_id']})==3
        assert fresh.calls[0][2]['contract']=='strategy_drafts' and 'new_question' in fresh.calls[0][1]['context']
        assert following['next_idea']['turn']==2
