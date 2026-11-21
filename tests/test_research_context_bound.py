"""Actual accumulated-result overflow, with no provider or market computation."""
import copy,json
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
