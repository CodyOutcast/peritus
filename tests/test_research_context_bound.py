"""Actual accumulated-result overflow, with no provider or market computation."""
import copy,json
import pytest
from pathlib import Path
from datetime import datetime,timezone
from peritus.research.context import bounded_context
from peritus.research.files import canonical
from peritus.research.tools import MAX_RESULT


def actual():return json.loads((Path(__file__).parent/'fixtures/research_context_growth.json').read_text())


def assert_essential(original,value):
    for name in ('program','health','idea_generation','research_plan','round_allowance','planning_round_allowance','revision','backlog_hash'):
        assert value[name]==original[name]
    for name in ('recent_development_jobs','opportunities','admissible_next_development','unproposed_hypothesis_cards'):
        assert value['backlog'][name]==original['backlog'][name]
    reply={'action':'read_research_context','data':value,'as_of':datetime.now(timezone.utc).isoformat(),
        'trading_authorized':False,'qualification_eligible':False}
    assert len(canonical(reply))<=MAX_RESULT==48000
    assert len(value['idea_generation']['brief']['experiment_feasibility']['questions'])==12


def test_actual_second_published_result_context_fits_without_dropping_original_plan_or_creative_inputs():
    original=actual();before=copy.deepcopy(original)
    assert len(canonical(original))>48000
    value=bounded_context(original)
    assert original==before and value['projection_narrowed']
    assert_essential(original,value)
    assert [n['note_id'] for n in value['notes']]==[n['note_id'] for n in original['notes']]
    assert all('text' not in n and n['text_omitted'] for n in value['notes'])


def test_large_optional_memory_retains_typed_pointers_and_full_current_science():
    original=actual()
    for name in ('ideas','sources','notes'):
        for row in original['shared_memory'][name]:row['optional_prose']='optional background '*1000
    before=copy.deepcopy(original);value=bounded_context(original)
    assert original==before and value['shared_memory']['background_prose_omitted']
    assert_essential(original,value)
    for name,key in (('ideas','idea_id'),('notes','note_id'),('sources','source_id'),('development_evidence','run_id'),('technical_failures','run_id')):
        assert [row[key] for row in value['shared_memory'][name]]==[row[key] for row in original['shared_memory'][name]]
    assert value['shared_memory']['experiment_admission'] is False


def test_small_context_is_unchanged():
    value={'source_hash':'a'*64,'notes':[{'note_id':'typed_original','text':'small optional note'}]}
    assert bounded_context(value) is value


@pytest.mark.parametrize('growth',[0,1024,2048])
def test_growing_live_context_keeps_science_and_typed_background_within_tool_envelope(growth):
    original=json.loads((Path(__file__).parent/'fixtures/research_context_memory_growth.json').read_text())
    original['research_plan']['lessons'][0]['observed_diagnostics']['scope']+='x'*growth
    before=copy.deepcopy(original);value=bounded_context(original)
    assert original==before
    assert_essential(original,value)
    assert len(canonical(value))<=47000
    for name,key in (('variants','variant_id'),('batches','batch_id'),('published_runs','run_id')):
        assert [r[key] for r in value['backlog'][name]]==[r[key] for r in original['backlog'][name]]
    for name in ('development_evidence','technical_failures'):
        assert [r['run_id'] for r in value['shared_memory'][name]]==[
            r['run_id'] for r in original['shared_memory'][name]]
    if growth:
        assert [(r['run_id'],r['report_sha256']) for r in value['shared_memory']['development_evidence']]==[
            (r['run_id'],r['report_sha256']) for r in original['shared_memory']['development_evidence']]
        assert [r.get('error_type') for r in value['shared_memory']['technical_failures']]==[
            r.get('error_type') for r in original['shared_memory']['technical_failures']]
    assert value['backlog']['background_details_omitted']


def program_context():
    return json.loads((Path(__file__).parent/'fixtures/research_program_context.json').read_text())['context']


def test_sealed_program_manifest_fits_with_all_calculations_costs_and_original_receipt():
    from peritus.research import graph,learning
    original=program_context();before=copy.deepcopy(original)
    health=copy.deepcopy(original['health']);health['monitor_at']='2026-11-26T00:00:00+00:00'
    receipt='00000000-0000-0000-0000-000000000001'
    manifest=graph.admission_manifest(original,health,receipt)
    assert original==before and health['data']==original['health']['data']
    assert len(json.dumps(manifest,ensure_ascii=True).encode())<=32768
    assert manifest['context_receipt']=={'tool_call_id':receipt,'context_sha256':graph.digest(original)}
    context=manifest['context'];decoded=graph.expanded_planning(context)
    assert context['health']['monitor_at']==health['monitor_at']
    assert context['health']['data']['development_dates']==health['data']['development_dates']
    assert context['health']['data']['historical_validation']==health['data']['historical_validation']
    assert context['round_allowance']==original['round_allowance']
    assert context.get('planning_round_allowance',context['round_allowance'])==original['planning_round_allowance']
    assert graph.expanded_rows(context['backlog']['recent_development_jobs'])==original['backlog']['recent_development_jobs']
    assert decoded['idea_generation']==original['idea_generation']
    assert decoded['research_plan']==learning.prompt_agenda(original['research_plan'],minimal=True)
    next_data=context['backlog']['admissible_next_development']
    assert next_data['data_projection_ref']=='health.data'
    for key,value in next_data.items():
        if key!='data_projection_ref':assert value==original['backlog']['admissible_next_development'][key]
    assert manifest['maximum_decisions']==8 and manifest['trading_authorized'] is False


@pytest.mark.asyncio
@pytest.mark.parametrize('step',[0,1])
async def test_sealed_program_manifest_reaches_invention_and_planning_without_paid_calls(step):
    from peritus.research import graph,graph_spec
    from peritus.research.ideation import invention_prompt
    from test_research_prompt_budget import Guard,Inference
    original=program_context()
    manifest=graph.admission_manifest(original,original['health'],'00000000-0000-0000-0000-000000000001')
    state={'context':manifest['context'],'task_id':'00000000-0000-0000-0000-000000000002',
        'step':step,'recent':[]}
    before=copy.deepcopy(state);model=Inference()
    answer=await graph.Runtime(None,model,Guard(),None).propose(state)
    assert answer['reason']=='labelled_no_provider_fixture' and state==before
    assert len(canonical(model.prompt))<=graph_spec.MAX_CONTEXT==24000
    if step==0:assert model.prompt==invention_prompt(original['idea_generation'])
    else:
        assert graph.expanded_rows(model.prompt['backlog']['recent_development_jobs'])==original['backlog']['recent_development_jobs']
        assert model.prompt['research_plan']['plan_hash']==original['research_plan']['plan_hash']
        assert model.prompt['round_allowance']==original['round_allowance']


def test_nested_program_lessons_can_grow_at_admission_without_losing_financial_facts():
    from peritus.research import graph,learning
    original=program_context()
    # A larger original financial scope makes the old flat manifest overflow.
    plan=original['research_plan']
    for lesson in plan['lessons']:
        lesson['observed_diagnostics']['scope']='Labelled original financial diagnostics with preserved limitations. '*14
    before=copy.deepcopy(original)
    manifest=graph.admission_manifest(original,original['health'],'00000000-0000-0000-0000-000000000001')
    assert manifest is not None and original==before
    assert len(json.dumps(manifest,ensure_ascii=True).encode())<=32768
    assert graph.expanded_planning(manifest['context'])['research_plan']==learning.prompt_agenda(original['research_plan'],minimal=True)


@pytest.mark.parametrize('growth',[44,75])
def test_growing_manifest_shares_only_equal_planning_projections_and_keeps_originals(growth):
    from peritus.research import graph,learning
    original=program_context()
    for lesson in original['research_plan']['lessons']:
        lesson['observed_diagnostics']['scope']='Labelled original financial diagnostics with preserved limitations. '*growth
    before=copy.deepcopy(original);receipt='00000000-0000-0000-0000-000000000001'
    manifest=graph.admission_manifest(original,original['health'],receipt)
    assert manifest is not None and original==before
    assert len(json.dumps(manifest,ensure_ascii=True).encode())<=32768
    assert manifest['context_receipt']=={'tool_call_id':receipt,'context_sha256':graph.digest(original)}
    sealed=manifest['context'];decoded=graph.expanded_planning(sealed)
    assert sealed['research_plan']['sample_profile']['projection_ref']=='idea_generation.brief.sample_profile'
    assert sealed['research_plan']['questions']['projection_ref']=='idea_generation.brief.experiment_feasibility.questions'
    assert decoded['idea_generation']==original['idea_generation']
    assert decoded['research_plan']==learning.prompt_agenda(original['research_plan'],minimal=True)
    assert graph.expanded_rows(sealed['backlog']['recent_development_jobs'])==original['backlog']['recent_development_jobs']
    for name,key in (('variants','variant_id'),('batches','batch_id'),('published_runs','run_id')):
        assert [r[key] for r in sealed['backlog'][name]]==[r[key] for r in original['backlog'][name]][:len(sealed['backlog'][name])]


def test_different_neutral_profile_or_question_never_becomes_a_reference():
    from peritus.research import graph,learning
    original=program_context()
    plan=original['research_plan']
    for lesson in plan['lessons']:
        lesson['observed_diagnostics']['scope']='Labelled original financial diagnostics with preserved limitations. '*44
    plan['sample_profile']['limitations']='Separate planning-only limitation.'
    plan['questions'][0]['state']='separate_planning_state'
    result=graph.admission_manifest(original,original['health'],'00000000-0000-0000-0000-000000000001')
    assert result is not None
    decoded=graph.expanded_planning(result['context'])
    assert decoded['research_plan']==learning.prompt_agenda(plan,minimal=True)
    assert decoded['idea_generation']==original['idea_generation']


@pytest.mark.parametrize('growth',[3500,4500])
def test_full_context_receipt_shares_duplicate_sample_when_optional_compaction_is_exhausted(growth):
    from peritus.research import graph
    original=json.loads((Path(__file__).parent/'fixtures/research_context_memory_growth.json').read_text())
    original['research_plan']['lessons'][0]['observed_diagnostics']['scope']+='x'*growth
    before=copy.deepcopy(original);value=bounded_context(original)
    assert original==before
    assert value['research_plan']['sample_profile']=={
        'projection_ref':'idea_generation.brief.sample_profile','mode':'full_agenda'}
    assert len(canonical(value))<=47000
    decoded=graph.expanded_planning(value)
    for name in ('program','health','idea_generation','round_allowance','planning_round_allowance','revision','backlog_hash'):
        assert decoded[name]==original[name]
    for name in ('recent_development_jobs','opportunities','admissible_next_development','unproposed_hypothesis_cards'):
        assert decoded['backlog'][name]==original['backlog'][name]
    assert decoded['research_plan']==original['research_plan']


def test_receipt_reference_decoded_before_manifest_narrowing_with_original_receipt_hash():
    from peritus.research import graph,learning
    original=program_context();receipt=copy.deepcopy(original)
    receipt['research_plan']['sample_profile']={
        'projection_ref':'idea_generation.brief.sample_profile','mode':'full_agenda'}
    identity='00000000-0000-0000-0000-000000000001'
    manifest=graph.admission_manifest(receipt,receipt['health'],identity)
    assert manifest is not None
    assert manifest['context_receipt']=={'tool_call_id':identity,'context_sha256':graph.digest(receipt)}
    assert graph.expanded_planning(manifest['context'])['research_plan']==learning.prompt_agenda(original['research_plan'],minimal=True)


def test_large_receipt_expands_exactly_and_fits_wire_before_admission():
    from peritus.research import graph,tool_wire
    original=json.loads((Path(__file__).parent/'fixtures/research_context_memory_growth.json').read_text())
    original['research_plan']['lessons'][0]['observed_diagnostics']['scope']+='测量'*1150
    before=copy.deepcopy(original)
    value=bounded_context(original)
    assert original==before
    assert len(canonical(value))<=47000
    decoded=graph.expanded_planning(value)
    for section in ('idea_generation','research_plan','health'):
        assert canonical(decoded[section])==canonical(original[section])
    reply={'action':'read_research_context','data':value,'as_of':datetime.now(timezone.utc).isoformat(),
        'trading_authorized':False,'qualification_eligible':False}
    assert len(canonical(reply))<=MAX_RESULT
    wire=tool_wire.Reply.model_validate_json(canonical(dict(call_id='00000000-0000-0000-0000-000000000002',
        status='completed',result=reply)),strict=True)
    assert len(canonical(wire.model_dump(mode='json')))<=tool_wire.REPLY_LIMIT


def test_shared_column_encoding_preserves_json_scalar_types_and_missing_values():
    from peritus.research import graph
    rows=[{'a_long_common_field_name':n,'longer_repeating_value':'same unchanged value'*3}
        for n in [1,True,1.0,None]*4]
    rows.append({'longer_repeating_value':rows[0]['longer_repeating_value']})
    packed=graph.nested_columns(rows,sparse=True)
    assert len(canonical(packed))<len(canonical(rows))
    assert canonical(graph.expanded_rows(packed))==canonical(rows)
    numbers=[{'field_which_is_repeated':n} for n in [1,True,1.0]*4]
    assert canonical(graph.expanded_rows(graph.nested_columns(numbers)))==canonical(numbers)


def test_eight_pending_items_keep_typed_identities_and_the_full_receipt():
    import uuid
    from peritus.research import graph
    original=program_context();backlog=original['backlog']
    backlog['opportunities']=[dict(proposal_id=str(uuid.uuid4()),hypothesis_card_id=str(uuid.uuid4()),
        config_hash=uuid.uuid4().hex*2,feature='observed_activity_intensity',purpose='exploration',
        state='waiting_data',lookback_minutes=60,horizon_minutes=30) for _ in range(8)]
    backlog['unproposed_hypothesis_cards']=[dict(note_id=str(uuid.uuid4()),
        original_tool_result_hash=uuid.uuid4().hex*2,created_at='2026-12-25T00:00:00+00:00') for _ in range(8)]
    receipt=bounded_context(original)
    result=graph.admission_manifest(receipt,receipt['health'],str(uuid.uuid4()))
    assert result and len(json.dumps(result).encode())<=32768
    assert result['context_receipt']['context_sha256']==graph.digest(receipt)
    for name,key in [('opportunities','proposal_id'),('unproposed_hypothesis_cards','note_id')]:
        assert graph.expanded_rows(receipt['backlog'][name])==backlog[name]
        assert [r[key] for r in result['context']['backlog'][name]]==[r[key] for r in backlog[name]]
