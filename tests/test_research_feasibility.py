"""Executable-question guidance without recipes, profits or extra model calls."""
import copy
import json

import pytest

from peritus.db import make_pool
from peritus.research import ideation,learning
from peritus.research.context import research_context
from peritus.research.files import canonical
from test_research_graph import admitted
from test_strategy_creation import generation


def test_invention_receives_question_costs_without_recipes_or_result_priming():
    plan=learning.agenda({'data':{'development_data_ready':True}},
        {'remaining':1},[],learning.QUESTIONS)
    value=generation()
    value['brief']['experiment_feasibility']={'plan_hash':plan['plan_hash'],
        'remaining_configurations':1,'questions':copy.deepcopy(plan['questions']),
        'performance':'SECRET_PNL','recipe':'SECRET_RECIPE'}
    value['brief']['experiment_feasibility']['questions'][0]['lookback_minutes']='SECRET_PARAMETER'
    original=copy.deepcopy(value);prompt=ideation.invention_prompt(value)
    guidance=prompt['context']['experiment_feasibility']
    assert value==original and 'SECRET_' not in json.dumps(prompt)
    assert guidance['plan_hash']==plan['plan_hash'] and guidance['remaining_configurations']==1
    questions={row['feature']:row for row in guidance['questions']}
    assert questions['depth_deficit_avoidance']['state']=='awaiting_capacity'
    assert questions['depth_deficit_avoidance']['minimum_counted_configurations']==4
    assert questions['price_reversal']['state']=='question_available'
    assert questions['price_reversal']['minimum_counted_configurations']==1
    assert 'Choose a mechanism before a primitive' in prompt['instruction']
    assert 'without considering materially different affordable alternatives' in prompt['instruction']
    assert len(canonical(prompt))<=24000


@pytest.mark.asyncio
async def test_real_context_binds_invention_feasibility_to_the_original_round_agenda(settings):
    settings=await admitted(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            value=await research_context(conn,settings)
    plan=value['research_plan'];brief=value['idea_generation']['brief']['experiment_feasibility']
    assert brief['plan_hash']==plan['plan_hash'] and brief['round_id']==plan['round_id']
    assert brief['remaining_configurations']==value['round_allowance']['remaining']
    assert brief['questions']==[{key:row[key] for key in ('feature','question','state',
        'minimum_counted_configurations')} for row in plan['questions']]
    prompt=ideation.invention_prompt(value['idea_generation'])
    assert prompt['context']['experiment_feasibility']['questions']==brief['questions']
    assert len(canonical(prompt))<=24000
