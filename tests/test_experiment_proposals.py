"""Grounded untested opportunities; no trial, compute, paid model or search."""
import asyncio
from pathlib import Path
import uuid
from datetime import timedelta
import subprocess

import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.db import make_pool
from peritus.research import tools,registry,discovery,memory
from peritus.research.files import canonical
from peritus.research.tool_contracts import TOOL_REQUEST
from test_research_memory import card
from test_private_evaluation import local_settings
from test_capture_boundary import ROLE,install_grants
from peritus.research.policy import load_policy


async def original_card(pool,settings,**changes):
    async with pool.connection() as conn:idea=await registry.register_idea(conn,registry.load_idea(Path('config')))
    retrieval=uuid.uuid4();await tools.call(pool,settings,retrieval,{'action':'read_research_memory','query':'momentum'})
    proposed=await tools.call(pool,settings,uuid.uuid4(),{'action':'propose_hypothesis','memory_call_id':str(retrieval),'card':card(idea,**changes)})
    current=uuid.uuid4();await tools.call(pool,settings,current,{'action':'read_research_memory','query':'momentum'})
    return proposed['data']['note_id'],current


def request(note,retrieval,**changes):
    return {'action':'propose_experiment','memory_call_id':str(retrieval),'hypothesis_card_id':str(note),
        'purpose':'exploration','analysis':'portfolio_replay',
        'parameters':{'feature':'steady_return_fraction','lookback_minutes':15,'horizon_minutes':15,'top_n':3},
        'unresolved_question':'Does a persistent causal price path distinguish net development outcomes after the frozen costs?',**changes}


@pytest.mark.asyncio
async def test_full_card_retrieval_preserves_original_hash_and_untrusted_status(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        result=await tools.call(pool,settings,uuid.uuid4(),{'action':'read_hypothesis_card','memory_call_id':str(retrieval),'note_id':str(note)})
        assert result['data']['card']['hypothesis']['prediction']==card(uuid.uuid4())['prediction']
        assert not result['data']['experiment_admission'] and not result['qualification_eligible']
        assert result['data']['card']['empirical_claims_accepted'] is False


@pytest.mark.asyncio
async def test_grounded_proposal_freezes_reviewed_configuration_without_spending_a_trial_or_creating_a_job(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        first=await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval));value=first['data']
        assert value['state']=='waiting_data' and value['configuration']['feature']=='steady_return_fraction'
        assert value['family_key']=='reviewed_price_momentum_v1' and value['counted_configuration_upper_bound']==1
        assert not value['compute_admitted'] and value['trials_reserved']==0 and not value['fresh_family_allowance']
        assert value['causal_data_contract']['sampling_seconds']==60
        from peritus.research.context import research_context
        async with pool.connection() as conn:
            context=await research_context(conn,settings)
            assert context['program']['hypothesis_family_is_not_fixed_by_this_anchor']
            assert 'price_reversal' in context['program']['reviewed_primitives']
            assert str(context['backlog']['opportunities'][0]['proposal_id'])==value['proposal_id']
            for table in ('research_round','strategy_trial','strategy_variant','research_run_job'):
                assert (await (await conn.execute('SELECT count(*) AS n FROM '+table)).fetchone())['n']==0


@pytest.mark.asyncio
async def test_concurrent_paraphrases_reuse_the_first_frozen_opportunity_and_question(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        results=await asyncio.gather(*(tools.call(pool,settings,uuid.uuid4(),request(note,retrieval,
            unresolved_question='A different narrative cannot create a second numeric opportunity '+str(index))) for index in range(3)))
        assert len({result['data']['proposal_id'] for result in results})==1
        assert len({result['data']['unresolved_question'] for result in results})==1
        assert sorted(result['data']['deduplicated'] for result in results)==[False,True,True]


@pytest.mark.asyncio
async def test_unreviewed_causal_data_and_gross_unproven_improvements_stay_blocked_and_untested(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings,required_inputs=[{'name':'Independent wallets per second',
            'available_before_decision':'Exact wallet-level observations before the ranking decision are required.'}])
        result=await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval))
        assert result['data']['state']=='blocked_evidence' and 'required_inputs_not_bound_to_reviewed_capture' in result['data']['blockers']
        note,retrieval=await original_card(pool,settings)
        result=await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval,purpose='improvement'))
        assert result['data']['state']=='blocked_evidence' and 'repeatable_after_cost_development_missing' in result['data']['blockers']
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==0


@pytest.mark.asyncio
async def test_unseen_cards_or_changed_frozen_horizons_are_refused(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        with pytest.raises(ValueError,match='retrieved'):
            await tools.call(pool,settings,uuid.uuid4(),request(uuid.uuid4(),retrieval))
        changed=request(note,retrieval);changed['parameters']['horizon_minutes']=20
        with pytest.raises(ValueError,match='original frozen prediction'):
            await tools.call(pool,settings,uuid.uuid4(),changed)


@pytest.mark.parametrize('change',[{'path':'/private/data'},{'maximum_trials':99},{'provider':'other'},
    {'parameters':{'feature':'generated_code','lookback_minutes':15,'horizon_minutes':15,'top_n':3}}])
def test_proposal_cannot_add_code_private_paths_prices_or_new_allowances(change):
    with pytest.raises(ValueError):TOOL_REQUEST.validate_json(canonical(request(uuid.uuid4(),uuid.uuid4(),**change)),strict=True)


@pytest.mark.asyncio
async def test_actual_evaluator_recipe_supports_original_card_and_opportunity_receipts(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute('GRANT USAGE ON SCHEMA public TO '+ROLE);install_grants(conn,'peritus_evaluator')
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            await conn.execute('SET LOCAL ROLE '+ROLE)
            typed=TOOL_REQUEST.validate_json(canonical(request(note,retrieval)),strict=True)
            value=await discovery.propose(conn,settings,uuid.uuid4(),typed,None)
            assert value['state']=='waiting_data' and not value['compute_admitted']


def positive_summary():
    from test_research_similarity import START
    return {'account_currency':'SOL','modeled_net_pnl_account':'0.03','costs_account':{'network_fee':'0.001'},
        'counts':{'round_trips':load_policy().minimum_round_trips},
        'daily':[{'utc_date':(START+timedelta(days=day)).date().isoformat(),'change_account':'0.01'} for day in range(3)]}


@pytest.mark.asyncio
async def test_original_repeatable_after_cost_development_can_support_a_bounded_improvement_question(settings):
    from test_research_similarity import original
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:identity,_,_=await original(conn,settings,span_days=14,summary=positive_summary(),complete_coverage=True)
        note,retrieval=await original_card(pool,settings,origin='development_result',development_run_ids=[str(identity)])
        result=await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval,purpose='improvement'))
        assert result['data']['state']=='waiting_data' and result['data']['purpose']=='improvement'
        assert result['data']['original_improvement_evidence'][0]['positive_complete_utc_days']==3
        assert result['data']['mechanism_comparison'][0]['lineage_relationship']=='shared'
        assert not result['data']['compute_admitted'] and not result['data']['fresh_family_allowance']


@pytest.mark.parametrize('change',[{'modeled_net_pnl_account':'0'}, {'costs_account':{'network_fee':'0'}},
    {'counts':{'round_trips':0}}, {'account_currency':'USDC'}, {'daily':[]}])
def test_improvement_worthiness_cannot_use_gross_sparse_or_nonrepeatable_results(change):
    from test_research_similarity import START
    value={'kind':'portfolio_replay','summary':positive_summary()|change}
    scope={'begins':START,'ends':START+timedelta(days=14),'original_coverage_complete':True,'original':{'run_id':str(uuid.uuid4()),
        'report_sha256':'a'*64,'source_hash':'b'*64,'dataset_hash':'c'*64}}
    with pytest.raises(ValueError):discovery.repeatability(value,scope,load_policy())


@pytest.mark.asyncio
async def test_substantial_redundancy_requires_an_incremental_question_for_the_actual_calculation(settings):
    from test_research_similarity import original
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:identity,_,_=await original(conn,settings,top_n=3)
        note,retrieval=await original_card(pool,settings)
        comparison=uuid.uuid4()
        await tools.call(pool,settings,comparison,{'action':'read_signal_similarity','memory_call_id':str(retrieval),
            'left_run_id':str(identity),'right_run_id':str(identity)})
        parameters={'feature':'residual_momentum','lookback_minutes':15,'horizon_minutes':15,'top_n':3}
        payload=request(note,retrieval,parameters=parameters,comparison_call_id=str(comparison))
        blocked=await tools.call(pool,settings,uuid.uuid4(),payload)
        assert blocked['data']['state']=='blocked_evidence' and 'explicit_incremental_prediction_required' in blocked['data']['blockers']
        refined=await tools.call(pool,settings,uuid.uuid4(),payload|{'incremental_prediction':
            'Test whether the retained conditional prediction still distinguishes net outcomes on a new admitted interval.'})
        assert refined['data']['state']=='waiting_data'
        # A different outcome horizon retains the same causal score definition;
        # it is not falsely treated as an unmeasured new signal.
        next_note,next_retrieval=await original_card(pool,settings,horizon_minutes=20,development_run_ids=[str(identity)])
        next_parameters=parameters|{'horizon_minutes':20}
        next_payload=request(next_note,next_retrieval,parameters=next_parameters,comparison_call_id=str(comparison),
            incremental_prediction='At the new horizon, distinguish the original conditional effect after the same frozen costs.')
        later=await tools.call(pool,settings,uuid.uuid4(),next_payload)
        assert later['data']['state']=='waiting_data'
        assert later['data']['signal_definition']==refined['data']['signal_definition']
        assert later['data']['calculation_hash']!=refined['data']['calculation_hash']
        with pytest.raises(ValueError,match='requested calculation'):
            await tools.call(pool,settings,uuid.uuid4(),request(note,retrieval,comparison_call_id=str(comparison)))


@pytest.mark.asyncio
async def test_pending_opportunity_bound_is_durable_and_paraphrases_do_not_spend_another_slot(settings):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        combinations=[(lookback,top_n) for lookback in (5,10,15,20,30,60,120,240) for top_n in range(1,6)]
        for lookback,top_n in combinations[:discovery.MAX_PENDING]:
            payload=request(note,retrieval);payload['parameters'].update(lookback_minutes=lookback,top_n=top_n)
            await tools.call(pool,settings,uuid.uuid4(),payload)
        duplicate=request(note,retrieval);duplicate['parameters'].update(lookback_minutes=combinations[0][0],top_n=combinations[0][1])
        assert (await tools.call(pool,settings,uuid.uuid4(),duplicate))['data']['deduplicated']
        extra=request(note,retrieval);extra['parameters'].update(lookback_minutes=combinations[discovery.MAX_PENDING][0],top_n=combinations[discovery.MAX_PENDING][1])
        with pytest.raises(ValueError,match='queue is full'):await tools.call(pool,settings,uuid.uuid4(),extra)
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==0


@pytest.mark.asyncio
async def test_untested_proposal_and_full_card_survive_actual_dump_restore(settings,tmp_path):
    settings=local_settings(settings)
    async with make_pool(settings.database_dsn) as pool:
        note,retrieval=await original_card(pool,settings)
        identity=uuid.uuid4();payload=request(note,retrieval);before=await tools.call(pool,settings,identity,payload)
    dump=tmp_path/'proposals.dump';done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    async with make_pool(settings.database_dsn) as pool:
        assert await tools.call(pool,settings,identity,payload)==before
        after=await tools.call(pool,settings,uuid.uuid4(),payload)
        assert after['data']['proposal_id']==before['data']['proposal_id'] and after['data']['deduplicated']


@pytest.mark.parametrize('parameters',[{'feature':'momentum','lookback_minutes':16,'horizon_minutes':15,'top_n':3},
    {'feature':'momentum','lookback_minutes':15,'horizon_minutes':17,'top_n':3}])
def test_new_experiments_use_the_declared_coarse_grid_instead_of_fine_step_tuning(parameters):
    with pytest.raises(ValueError):TOOL_REQUEST.validate_json(canonical(request(uuid.uuid4(),uuid.uuid4(),parameters=parameters)),strict=True)


@pytest.mark.parametrize('fault',['missing_coverage','duplicate_day','unreconciled_total'])
def test_repeatability_refuses_unknown_input_completeness_and_inconsistent_original_day_accounting(fault):
    from test_research_similarity import START
    summary=positive_summary()
    scope={'begins':START,'ends':START+timedelta(days=14),'original_coverage_complete':True,
        'original':{'run_id':str(uuid.uuid4()),'report_sha256':'a'*64,'source_hash':'b'*64,'dataset_hash':'c'*64}}
    if fault=='missing_coverage':scope['original_coverage_complete']=False
    elif fault=='duplicate_day':summary['daily'].append(summary['daily'][0])
    else:summary['modeled_net_pnl_account']='0.04'
    with pytest.raises(ValueError):discovery.repeatability({'kind':'portfolio_replay','summary':summary},scope,load_policy())
