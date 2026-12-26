"""Labelled local prompt fixtures; no provider request or market preview."""
import copy
import json
import uuid
from pathlib import Path

import pytest

from peritus.research import graph,graph_spec,learning
from peritus.research.files import canonical


class Guard:
    async def check(self):pass


class Inference:
    async def complete(self,identity,messages,**kwargs):
        self.prompt=json.loads(messages[0]['content'])
        return {'status':'waiting','code':'labelled_no_provider_fixture'}


@pytest.mark.asyncio
@pytest.mark.parametrize('legacy_receipt',[False,True])
@pytest.mark.parametrize('growth',[0,1024,2048])
async def test_invention_grounding_survives_full_memory_index_and_lesson_growth(legacy_receipt,growth):
    """Nov29's real invention stalled before grounding on a 27,485-byte prompt."""
    state=json.loads((Path(__file__).parent/'fixtures/research_invention_memory_bound.json').read_text())
    if not legacy_receipt:
        state['memory_receipts']=[{'action':r['action'],'data':graph.memory_membership(r['data'])}
            for r in state['memory_receipts']]
    plan=graph.expanded_planning(state['context'])['research_plan']
    plan['lessons'][0]['observed_diagnostics']['scope']+='x'*growth
    state['context']={**state['context'],'research_plan':plan}
    before=copy.deepcopy(state);model=Inference()
    result=await graph.Runtime(None,model,Guard(),None).propose(state)
    assert result['reason']=='labelled_no_provider_fixture'
    assert state==before and len(canonical(model.prompt))<=graph_spec.MAX_CONTEXT==24000
    assert model.prompt['invention']['selected_draft']==state['invention']['drafts'][state['invention']['selected_index']]
    assert model.prompt['progress']=={'decisions_used':1,'decisions_remaining':7}
    receipts=graph.expanded_rows(model.prompt['memory_receipts'])
    assert [graph.memory_membership(r['data']) for r in receipts]==[
        graph.memory_membership(r['data']) for r in state['memory_receipts']]
    for original,projected in zip(state['memory_receipts'],receipts,strict=True):
        if projected.get('omitted_large_projection'):
            assert projected['sha256']==graph.digest(original)
    projected=model.prompt['research_plan']
    assert projected['plan_hash']==plan['plan_hash']
    assert graph.expanded_rows(projected['lessons'])==plan['lessons']
    assert graph.expanded_rows(projected['questions'])==plan['questions']
    assert graph.expanded_rows(model.prompt['backlog']['recent_development_jobs'])==graph.expanded_rows(
        state['context']['backlog']['recent_development_jobs'])


@pytest.mark.asyncio
async def test_invention_keeps_fresh_memory_and_typed_memberships_separate():
    state=json.loads((Path(__file__).parent/'fixtures/research_invention_memory_bound.json').read_text())
    memory=state['memory_receipts'][0]
    incoming={'status':'invention_acted','step':0,'reply':memory,'invention':state['invention']}
    before=copy.deepcopy(incoming)
    result=await graph.Runtime(None,None,None,None).evaluate(incoming)
    assert incoming==before and result['step']==1 and result['status']=='continue'
    assert result['recent']==[memory]  # Fresh excerpts remain available once.
    assert result['memory_receipts']==[{'action':'read_research_memory',
        'data':graph.memory_membership(memory['data'])}]
    assert graph.card_memory(result['memory_receipts'],memory['data']['notes'][1]['note_id'])==memory['data']['memory_call_id']


@pytest.mark.asyncio
@pytest.mark.parametrize('evidence_size',[0,4000])
async def test_dense_agenda_and_original_draft_fit_without_hiding_failed_jobs_or_changing_plan(evidence_size):
    digests=[{'run_id':str(uuid.uuid4()),'calculation_hash':str(i)*64,'dataset_hash':'d'*64,
        'report_sha256':'e'*64,'configuration':{'feature':'depth_deficit_avoidance','lookback_minutes':60},
        'disposition':'insufficient_evidence','numeric_outcome':'insufficient_evidence',
        'applicability':'Exact original calculation and dataset only. '*3,
        'next_action':'Identify the recorded sample limitation before revisiting. '*3,
        'insufficient_reasons':['insufficient_causal_depth_pairs','incomplete_sampling_history'],
        'sample':{'detail_state':'not_recorded_in_original','decision_counts':{'skipped':4028,
            'reason_insufficient_causal_depth_pairs':4015}}} for i in range(3)]
    data={'development_data_ready':True,'development_dates':['2026-11-%02d'%i for i in range(1,15)],
        'development_begins_at':'2026-11-01T00:00:00+00:00','development_ends_at':'2026-11-15T00:00:00+00:00',
        'history_exception':{'eligible':True,'scope':'exploratory_observed_cohort',
            'unresolved_discovery_gaps':42,'qualification_eligible':False,'complete_history_accepted':False}}
    plan=learning.agenda({'data':data},{'remaining':1},digests,learning.QUESTIONS)
    jobs=[{'job_id':str(uuid.uuid4()),'calculation_hash':str(i)*64,'state':'technical_failure',
        'attempt':2,'error_code':'labelled_fixture_failure','begins_at':data['development_begins_at'],
        'ends_at':data['development_ends_at']} for i in range(6)]
    memory={'action':'read_research_memory','data':{'memory_call_id':str(uuid.uuid4()),
        'notes':[{'note_id':str(uuid.uuid4()),'kind':'hypothesis_draft'} for _ in range(10)],
        'ideas':[{'idea_id':str(uuid.uuid4())} for _ in range(3)],
        'sources':[{'source_id':str(uuid.uuid4())} for _ in range(3)]}}
    working={'action':'read_hypothesis_card','data':{'note_id':str(uuid.uuid4()),
        'memory_call_id':memory['data']['memory_call_id'],
        'card':{'hypothesis':{'mechanism':'x'*1600,'prediction':'A labelled, measurable competing prediction.',
            'falsifier':'The frozen comparison would not separate the groups.'},
            'evidence':{'retained_original_evidence':'x'*evidence_size}}}}
    state={'task_id':str(uuid.uuid4()),'step':1,'recent':[memory],
        'memory_receipts':[memory],'working_card':working,
        'invention':{'selected_index':0,'drafts':[{'note_id':str(uuid.uuid4()),
            'draft':{'question':'Labelled original causal question.','mechanism':'x'*2600}}],
            'selection_reason':'Faithful measured discriminator.'},
        'context':{'program':{},'health':{'data':data},'research_plan':plan,
            'backlog':{'recent_development_jobs':jobs,'variants':[{'variant_id':str(uuid.uuid4()),
                'config_hash':'c'*64,'feature':'momentum','lookback_minutes':60,'horizon_minutes':15,
                'top_n':3,'kind':'portfolio_replay'} for _ in range(10)]},
            'shared_memory':{'optional_older_note':'x'*7000}}}
    before=copy.deepcopy(state);model=Inference()
    result=await graph.Runtime(None,model,Guard(),None).propose(state)
    assert result['reason']=='labelled_no_provider_fixture'
    assert state==before and len(canonical(model.prompt))<=graph_spec.MAX_CONTEXT==24000
    assert model.prompt['backlog']['recent_development_jobs']==jobs
    assert model.prompt['research_plan']['plan_hash']==plan['plan_hash']
    assert model.prompt['research_plan']['remaining_configurations']==1
    assert [(q['feature'],q['state'],q['minimum_counted_configurations'])
        for q in model.prompt['research_plan']['questions']]==[(q['feature'],q['state'],q['minimum_counted_configurations'])
        for q in plan['questions']]
    assert model.prompt['research_plan']['lessons'][0]['sample']['detail_state']=='not_recorded_in_original'
    assert model.prompt['invention']['selected_draft']==state['invention']['drafts'][0]
    assert model.prompt['working_card']==working


def test_minimal_agenda_keeps_scope_question_costs_and_original_fact_identities():
    original=learning.agenda({'data':{}},{'remaining':1},[{'run_id':'labelled_original',
        'dataset_hash':'d'*64,'calculation_hash':'c'*64,'disposition':'insufficient_evidence',
        'sample':{'detail_state':'not_recorded_in_original'}}],learning.QUESTIONS)
    before=copy.deepcopy(original);value=learning.prompt_agenda(original,minimal=True)
    assert original==before and value['plan_hash']==original['plan_hash']
    assert value['remaining_configurations']==1 and value['scope']==original['scope']
    assert value['lessons'][0]['dataset_hash']=='d'*64
    assert value['lessons'][0]['sample']['detail_state']=='not_recorded_in_original'
    assert value['lessons'][0]['disposition']=='insufficient_evidence'
    assert [(q['feature'],q['state'],q['minimum_counted_configurations']) for q in value['questions']]==[
        (q['feature'],q['state'],q['minimum_counted_configurations']) for q in original['questions']]


@pytest.mark.asyncio
async def test_exact_receipt_duplicate_is_removed_but_new_prose_and_rejected_tools_remain():
    receipt={'action':'read_research_memory','data':{'memory_call_id':str(uuid.uuid4()),'notes':[]}}
    prose={'action':'read_research_memory','data':{'memory_call_id':str(uuid.uuid4()),
        'notes':[{'note_id':str(uuid.uuid4()),'text':'Original evidence must stay available.'}]}}
    rejected={'action':'tool_rejected','data':{'reason':'Unchanged rejected inputs grant no evidence.'}}
    state={'task_id':str(uuid.uuid4()),'step':2,'recent':[receipt,prose,rejected],
        'memory_receipts':[receipt],'context':{'program':{},'backlog':{}}}
    before=copy.deepcopy(state);model=Inference()
    await graph.Runtime(None,model,Guard(),None).propose(state)
    assert state==before and model.prompt['recent']==[prose,rejected]
    assert model.prompt['memory_receipts']==[receipt]


@pytest.mark.asyncio
async def test_essential_evidence_too_large_records_a_limitation_without_inference_or_truncation():
    card={'action':'read_hypothesis_card','data':{'note_id':str(uuid.uuid4()),
        'card':{'hypothesis':{'mechanism':'x'*30000}}}}
    state={'task_id':str(uuid.uuid4()),'step':3,'working_card':card,'recent':[card],
        'context':{'program':{},'backlog':{},'research_plan':learning.agenda({'data':{}},
            {'remaining':1},[],learning.QUESTIONS)}}
    before=copy.deepcopy(state);model=Inference()
    result=await graph.Runtime(None,model,Guard(),None).propose(state)
    assert result=={'status':'record','reason':'scoped_context_exceeds_decision_bound','retry_at':None}
    assert not hasattr(model,'prompt') and state==before


@pytest.mark.asyncio
async def test_grounded_production_card_with_source_review_fits_without_losing_evidence():
    """Reproduce Nov20's real post-card overflow using a credential-free checkpoint."""
    from pathlib import Path
    state=json.loads((Path(__file__).parent/'fixtures/research_grounded_prompt_bound.json').read_text())
    before=copy.deepcopy(state);model=Inference()
    answer=await graph.Runtime(None,model,Guard(),None).propose(state)
    assert answer['reason']=='labelled_no_provider_fixture'
    assert len(canonical(model.prompt))<=graph_spec.MAX_CONTEXT==24000
    assert state==before and model.prompt['working_card']==state['working_card']
    assert model.prompt['recent']==state['recent']
    assert model.prompt['memory_receipts']==state['memory_receipts']
    assert model.prompt['backlog']['recent_development_jobs']==state['context']['backlog']['recent_development_jobs']
    assert model.prompt['research_plan']['plan_hash']==state['context']['research_plan']['plan_hash']
    assert len(model.prompt['research_plan']['questions'])==12


@pytest.mark.asyncio
@pytest.mark.parametrize('extra_evidence',[0,512,1024])
async def test_accumulated_results_fit_losslessly_with_original_card_and_growth(extra_evidence):
    state=json.loads((Path(__file__).parent/'fixtures/research_accumulated_prompt_bound.json').read_text())
    state['working_card']['data']['card']['growth_fixture']='x'*extra_evidence
    before=copy.deepcopy(state);model=Inference()
    answer=await graph.Runtime(None,model,Guard(),None).propose(state)
    assert answer['reason']=='labelled_no_provider_fixture'
    assert len(canonical(model.prompt))<=graph_spec.MAX_CONTEXT==24000
    assert state==before and model.prompt['working_card']==state['working_card']
    assert model.prompt['recent']==state['recent']
    assert model.prompt['memory_receipts']==state['memory_receipts']
    def expand(value):
        return [dict(zip(value['columns'],row)) for row in value['rows']] if isinstance(value,dict) and set(value)=={'columns','rows'} else value
    assert expand(model.prompt['backlog']['recent_development_jobs'])==state['context']['backlog']['recent_development_jobs']
    original=learning.prompt_agenda(state['context']['research_plan'],minimal=True)
    plan=model.prompt['research_plan']
    for key in ('questions','lessons'):
        assert expand(plan[key])==original[key]
    assert expand(plan['sample_profile']['recorded_profiles'])==original['sample_profile']['recorded_profiles']
    assert plan['plan_hash']==original['plan_hash']
    assert len(expand(plan['questions']))==12


@pytest.mark.parametrize('rows',[[],[{'a':1}],[{'a':1},{'b':2}],['scalar',{}]])
def test_columnar_projection_keeps_small_or_nonuniform_records(rows):
    before=copy.deepcopy(rows)
    assert graph.columnar_rows(rows)==before and rows==before


@pytest.mark.asyncio
@pytest.mark.parametrize('extra_evidence',[0,512])
async def test_live_program_grounded_card_and_nested_financial_lessons_fit_losslessly(extra_evidence):
    state=json.loads((Path(__file__).parent/'fixtures/research_program_grounded_context.json').read_text())
    if extra_evidence:state['working_card']['data']['card']['labelled_growth_fixture']='x'*extra_evidence
    before=copy.deepcopy(state);model=Inference()
    reply=await graph.Runtime(None,model,Guard(),None).propose(state)
    assert reply['reason']=='labelled_no_provider_fixture' and state==before
    assert len(canonical(model.prompt))<=graph_spec.MAX_CONTEXT==24000
    assert model.prompt['working_card']==state['working_card']
    assert model.prompt['memory_receipts']==state['memory_receipts']
    original=learning.prompt_agenda(graph.expanded_planning(state['context'])['research_plan'],minimal=True)
    assert graph.expanded_rows(model.prompt['backlog']['recent_development_jobs'])==graph.expanded_rows(state['context']['backlog']['recent_development_jobs'])
    for key in ('questions','lessons'):
        assert graph.expanded_rows(model.prompt['research_plan'][key])==original[key]
    assert graph.expanded_rows(model.prompt['research_plan']['sample_profile']['recorded_profiles'])==original['sample_profile']['recorded_profiles']
    assert len(original['lessons'])==3


@pytest.mark.asyncio
async def test_grounded_alternate_fits_beside_the_earlier_reused_result():
    state=json.loads((Path(__file__).parent/'fixtures/research_program_grounded_context.json').read_text())
    state['step']=6
    state['working_card']['data']['card']['labelled_growth_fixture']='x'*1350
    state['resolved_experiments']=[{'hypothesis_card_id':str(uuid.uuid4()),'run_id':str(uuid.uuid4()),
        'request_calculation_hash':'a'*64,'dataset_hash':'b'*64,'report_sha256':'c'*64,
        'configuration':{'feature':'momentum','top_n':3,'lookback_minutes':60,'horizon_minutes':15},
        'disposition':'insufficient_evidence','insufficient_reasons':['incomplete_coverage']}]
    before=copy.deepcopy(state);model=Inference()
    answer=await graph.Runtime(None,model,Guard(),None).propose(state)
    assert answer['reason']=='labelled_no_provider_fixture' and state==before
    assert len(canonical(model.prompt))<=graph_spec.MAX_CONTEXT==24000
    assert model.prompt['progress']=={'decisions_used':6,'decisions_remaining':2}
    for key in ('working_card','resolved_experiments'):
        assert model.prompt[key]==state[key]
    assert graph.expanded_rows(model.prompt['backlog']['recent_development_jobs'])==graph.expanded_rows(
        state['context']['backlog']['recent_development_jobs'])


@pytest.mark.parametrize('rows',[
    [],[{'a':1}],[{'a':1},{'b':2}],['scalar',{}],
    [{'id':str(i),'book':{'currency':'SOL','net':i,'scope':'Original scoped facts '*10},'missing':None} for i in range(4)]
])
def test_nested_column_tables_round_trip_every_original_value_without_mutation(rows):
    before=copy.deepcopy(rows);encoded=graph.nested_columns(rows)
    assert graph.expanded_rows(encoded)==rows==before
    assert len(canonical(encoded))<=len(canonical(rows))


@pytest.mark.asyncio
@pytest.mark.parametrize('extra_evidence',[0,512,1024])
async def test_second_live_grounded_hypothesis_fits_without_changing_evidence_or_budgets(extra_evidence):
    state=json.loads((Path(__file__).parent/'fixtures/research_program_second_grounded_context.json').read_text())
    if extra_evidence:state['working_card']['data']['card']['labelled_growth_fixture']='x'*extra_evidence
    before=copy.deepcopy(state);model=Inference()
    reply=await graph.Runtime(None,model,Guard(),None).propose(state)
    assert reply['reason']=='labelled_no_provider_fixture' and state==before
    assert len(canonical(model.prompt))<=graph_spec.MAX_CONTEXT==24000
    assert model.prompt['working_card']==state['working_card']
    assert graph.expanded_rows(model.prompt['memory_receipts'])==state['memory_receipts']
    assert graph.expanded_rows(model.prompt['already_read'])==state['completed_reads']
    assert model.prompt['specification']['program']['reviewed_primitives']==state['context']['program']['reviewed_primitives']
    assert model.prompt['round_allowance']==state['context']['round_allowance']
    original=learning.prompt_agenda(graph.expanded_planning(state['context'])['research_plan'],minimal=True)
    for key in ('questions','lessons'):
        assert graph.expanded_rows(model.prompt['research_plan'][key])==original[key]
    assert graph.expanded_rows(model.prompt['backlog']['recent_development_jobs'])==graph.expanded_rows(state['context']['backlog']['recent_development_jobs'])


@pytest.mark.asyncio
@pytest.mark.parametrize('extra_evidence',[0,1024])
async def test_related_card_and_independent_draft_fit_together(extra_evidence):
    fixtures=Path(__file__).parent/'fixtures'
    state=json.loads((fixtures/'research_program_grounded_context.json').read_text())
    grounding=json.loads((fixtures/'research_invention_memory_bound.json').read_text())
    state['invention']=grounding['invention']
    card=state['working_card']['data']['card']
    if extra_evidence:card['labelled_growth_fixture']='x'*extra_evidence
    selected=state['invention']['drafts'][state['invention']['selected_index']]
    assert card['hypothesis']['invention']['draft_note_id']!=selected['note_id']
    before=copy.deepcopy(state);model=Inference()
    reply=await graph.Runtime(None,model,Guard(),None).propose(state)
    assert reply['reason']=='labelled_no_provider_fixture' and state==before
    assert len(canonical(model.prompt))<=graph_spec.MAX_CONTEXT==24000
    assert model.prompt['working_card']==state['working_card']
    assert model.prompt['invention']['selected_draft']==selected
    original=learning.prompt_agenda(graph.expanded_planning(state['context'])['research_plan'],minimal=True)
    for key in ('questions','lessons'):
        assert graph.expanded_rows(model.prompt['research_plan'][key])==original[key]
    assert graph.expanded_rows(model.prompt['backlog']['recent_development_jobs'])==graph.expanded_rows(
        state['context']['backlog']['recent_development_jobs'])


def test_sparse_columns_preserve_absent_fields_and_explicit_unknowns():
    rows=[{'identity':str(i),'description':'same original scoped fact '*12,
           'nested':{'gross':i,'complete_net':None}} for i in range(4)]
    rows[1]['nested'].pop('complete_net')
    rows[3]['only_present_here']='separate original field'
    before=copy.deepcopy(rows)
    encoded=graph.nested_columns(rows,sparse=True)
    assert isinstance(encoded,dict) and len(canonical(encoded))<len(canonical(rows))
    assert graph.expanded_rows(encoded)==rows==before


def assert_exact_lesson_facts(original,projected):
    """Role tables are lossless; optional older book details remain anchored."""
    rows=graph.expanded_rows(projected)
    assert len(rows)==len(original)
    for expected,actual in zip(original,rows,strict=True):
        actual=copy.deepcopy(actual)
        for section,role_key in (('edge_evidence','roles'),('observed_diagnostics','books')):
            if section not in expected:continue
            roles=graph.expanded_rows(actual[section][role_key])
            if isinstance(roles,list):
                roles={row['role']:{k:v for k,v in row.items() if k!='role'} for row in roles}
            assert set(roles)==set(expected[section][role_key])
            for role,metrics in roles.items():
                original_book=expected[section][role_key][role]
                if 'original_book_sha256' in metrics:
                    assert section=='observed_diagnostics'
                    assert original_book['recorded_cost_total_account'] is not None
                    assert metrics['original_book_sha256']==graph.digest(original_book)
                    assert {k:v for k,v in metrics.items() if k!='original_book_sha256'}=={
                        k:v for k,v in original_book.items() if k not in ('variant_id','config_hash','recorded_costs_account')}
                    roles[role]=original_book
                else:assert metrics==original_book
            actual[section][role_key]=roles
        assert actual==expected


@pytest.mark.asyncio
@pytest.mark.parametrize('phase,growth',[
    ('actual_invention',0),('actual_invention',2048),
    ('grounded_first',0),('grounded_first',1024),
    ('grounded_second',0),('grounded_second',1024),
    ('related_first',0),('related_first',512),
    ('related_second',0),('related_second',512),
])
async def test_post_activity_real_context_fits_initial_and_later_grounding_phases(phase,growth):
    """11 Dec actual failed checkpoint plus labelled later-phase/size fixtures."""
    fixtures=Path(__file__).parent/'fixtures'
    actual=json.loads((fixtures/'research_activity_grounding_context.json').read_text())
    if phase=='actual_invention':state=actual
    else:
        name='research_program_second_grounded_context.json' if phase.endswith('second') else 'research_program_grounded_context.json'
        state=json.loads((fixtures/name).read_text());state['context']=actual['context']
        if phase.startswith('related'):state['invention']=actual['invention']
    if growth:
        plan=graph.expanded_planning(state['context'])['research_plan']
        plan['lessons'][0]['observed_diagnostics']['scope']+='x'*growth
        state['context']={**state['context'],'research_plan':plan}
    before=copy.deepcopy(state);model=Inference()
    result=await graph.Runtime(None,model,Guard(),None).propose(state)
    assert result['reason']=='labelled_no_provider_fixture' and state==before
    prompt=model.prompt
    assert len(canonical(prompt))<=graph_spec.MAX_CONTEXT==24000
    original=learning.prompt_agenda(graph.expanded_planning(state['context'])['research_plan'],minimal=True)
    assert graph.expanded_rows(prompt['research_plan']['questions'])==original['questions']
    assert len(original['questions'])==14
    assert_exact_lesson_facts(original['lessons'],prompt['research_plan']['lessons'])
    assert graph.expanded_rows(prompt['backlog']['recent_development_jobs'])==graph.expanded_rows(
        state['context']['backlog']['recent_development_jobs'])
    assert graph.expanded_rows(prompt['memory_receipts'])==state['memory_receipts']
    assert prompt['round_allowance']==state['context']['round_allowance']
    assert prompt['current_development']['development_dates']==state['context']['health']['data']['development_dates']
    assert prompt['research_plan']['plan_hash']==original['plan_hash']
    if phase=='actual_invention' or phase.startswith('related'):
        selected=state['invention']['drafts'][state['invention']['selected_index']]
        assert prompt['invention']['selected_draft']==selected
    if phase.startswith('grounded'):
        assert prompt['working_card']==state['working_card']
    elif phase.startswith('related'):
        original_card=state['working_card']['data'];view=prompt['working_card']['data']
        assert view['card']['hypothesis']==original_card['card']['hypothesis']
        for key in ('note_id','memory_call_id','card_hash','original_tool_call_id'):
            assert view[key]==original_card[key]
        for section,key in (('development','run_id'),('sources','id')):
            assert [row[key] for row in view['card']['evidence'][section]]==[
                row[key] for row in original_card['card']['evidence'][section]]
        assert view['input_review']['data_availability_accepted'] is False


@pytest.mark.asyncio
async def test_prompt_compaction_keeps_follow_up_receipt_without_reinserting_refusal():
    fixture=Path(__file__).parent/'fixtures/research_program_grounded_context.json'
    state=json.loads(fixture.read_text())
    card=state['working_card']['data']
    receipt={'memory_call_id':str(uuid.uuid4()),'development_evidence':[{'run_id':str(uuid.uuid4())}]}
    state['follow_up_refusals']=[{'card_id':card['note_id'],'experiment_request_key':'original',
        'original':receipt['development_evidence'][0],'receipt':receipt,
        'correction':'Use the original retrieved receipt for the corrected card.'}]
    prior={'action':'read_notes','data':{'notes':[{'note_id':str(uuid.uuid4()),'text':'Different retained evidence'}]}}
    state['recent']=[prior,{'action':'tool_rejected','data':{'experiment_request_key':'original',
        'input':list(range(5000))}}]
    before=copy.deepcopy(state)
    inference=Inference()
    result=await graph.Runtime(None,inference,Guard(),None).propose(state)
    assert result['reason']=='labelled_no_provider_fixture'
    assert state==before and len(canonical(inference.prompt))<=graph_spec.MAX_CONTEXT
    assert inference.prompt['recent']==[prior]
    assert inference.prompt['follow_up_correction']['receipt']==receipt
    assert inference.prompt['working_card']==before['working_card']
