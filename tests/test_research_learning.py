"""Scoped learning, exact book identity and three connected research cycles.

All market packets and models in these checks are labelled fixtures. Actual
PostgreSQL, checkpoint, trial, subprocess and publication boundaries are used.
"""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import subprocess
import json

import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.db import make_pool
from peritus.research import graph,jobs,learning,tools
from peritus.research.context import research_context
from peritus.web.workspace import strategies
from test_depth_research import data,formation
from test_research_graph import ToolStub,admitted
from test_strategy_creation import CreativeModel
from test_private_evaluation import add_native
from test_capture_boundary import ROLE,install_grants


def test_failed_matching_retains_group_counts_without_changing_rules():
    rows=data()
    for row in rows[30:]:
        for index,point in enumerate(row['observations']):
            if index%2:point['spot_quote']='0.00003'
    result=formation(rows);sample=result['sample_diagnostics']
    assert result['reason']=='insufficient_causal_depth_pairs'
    assert sample['price_excluded']==20 and sample['deficient_names']==0
    assert sample['stable_names']==20 and sample['matched_pairs']==0
    assert sample['minimum_pairs_required']==10
    assert formation()['sample_diagnostics']['matched_pairs']==20


def test_agenda_is_budgeted_and_scoped_without_inventing_sample_traits():
    health={'data':{'development_data_ready':True,'development_dates':['2026-10-29']}}
    value=learning.agenda(health,{'remaining':1},[],learning.QUESTIONS)
    tracks={q['feature']:q for q in value['questions']}
    assert tracks['depth_deficit_avoidance']['state']=='awaiting_capacity'
    assert tracks['depth_deficit_avoidance']['qualification_path']=='requires_separate_reviewed_protocol'
    assert tracks['momentum']['state']=='question_available'
    assert value['sample_profile']['sample_traits']=='unknown_until_recorded_by_a_counted_experiment'
    assert value==learning.agenda(health,{'remaining':1},[],learning.QUESTIONS)


def test_recorded_traits_guide_invention_without_return_rankings_or_prior_recipes():
    from peritus.research.ideation import invention_prompt
    from test_strategy_creation import generation
    digest={'run_id':'original','report_sha256':'a'*64,'sample':{'signal_currency':'SOL','funnel':{
        'pre_entry_traits':{'age_minutes':{'observations':20,'total':900,'minimum':30,'maximum':70}}}},
        'configuration':{'feature':'momentum','lookback_minutes':15,'SECRET_RECIPE':1},
        'books':{'candidate':{'metrics':{'SECRET_PNL':100}}}}
    plan=learning.agenda({'data':{}},{'remaining':1},[digest],learning.QUESTIONS)
    value=generation();value['brief']['sample_profile']=plan['sample_profile']
    prompt=invention_prompt(value)
    assert prompt['context']['sample_profile']['recorded_profiles'][0]['traits']['age_minutes']['observations']==20
    assert 'SECRET_' not in json.dumps(prompt)
    assert 'lookback_minutes' not in json.dumps(prompt)


def test_learning_keeps_recorded_costs_and_unknowns_without_inventing_a_gross_edge():
    digest={'books':{'candidate':{'metrics':{'account_currency':'SOL',
        'modeled_net_pnl_account':'-4','costs_account':{'lp_fee_reference_units':'0.25',
            'protocol_fee_reference_units':'0.5','uncertain_friction_reference_units':'1.25'}}}}}
    result=learning.diagnostics(digest)['books']['candidate']
    assert result['recorded_cost_total_account']=='2.00'
    assert result['negative_observed_pnl'] and result['drawdown_at_least_40_percent'] is None
    assert 'gross_pnl' not in result and 'entry_drawdown_latched' not in result
    digest['books']['candidate']['metrics']['costs_account']['lp_fee_reference_units']='unknown'
    assert learning.diagnostics(digest)['books']['candidate']['recorded_cost_total_account'] is None
    digest['books']['candidate']['metrics'].pop('costs_account')
    assert learning.diagnostics(digest)['books']['candidate']['recorded_cost_total_account'] is None


def test_single_book_records_causal_funnel_and_distinct_tracking_is_bounded():
    from peritus.engine.replay import evaluate
    from peritus.engine.sampling import SampleFunnel
    from test_replay import rounds,specification
    result=evaluate(rounds(),specification(),lambda _:None)
    funnel=result['sample_funnel']
    assert funnel['decision_opportunities']>0 and funnel['distinct_formed_mints']==8
    assert funnel['pre_entry_traits']['age_minutes']['observations']>0
    aggregate=SampleFunnel()
    aggregate.observe({'decision_at':'2026-11-18T00:00:00Z','reason':None,
        'cohort':[{'mint':str(i)} for i in range(10001)]})
    assert aggregate.summary()['distinct_formed_mints'] is None
    assert aggregate.summary()['distinct_mints_state']=='exceeds_10000_tracking_bound'


def test_reference_stats_are_own_book_and_missing_states_are_explained():
    row={'id':'ref','config_hash':'reference','latest_run':'run','title':'Old registry label',
        'feature_family':'price_momentum','config':{'feature':'depth_deficit_avoidance'},
        'eligibility':'research_only','evidence_role':'matched_depth_deficit','kind':'replay_study'}
    digest={'run_id':'run','hypothesis':{'title':'An actual depth question','note_id':'card'},
        'source_hash':'source','sample':{'decision_counts':{'reason_insufficient_causal_depth_pairs':3}},
        'books':{'candidate':{'variant_id':'candidate','config_hash':'candidate','metrics':{'modeled_net_pnl_account':'99'}},
            'matched_depth_deficit':{'variant_id':'ref','config_hash':'reference',
                'metrics':{'account_currency':'SOL','modeled_net_pnl_account':'0','trade_statistics':{'n':0,'sqn':None}}}}}
    published={'records':{'development':[],'qualification':[],'release':[]},'learning':[digest]}
    result=strategies([row],published,{})[0]
    assert result['net_pnl']=='0' and result['trades']==0 and result['sqn'] is None
    assert result['title']=='An actual depth question · matched depth deficit'
    assert result['evidence_state']=='no_trades' and 'No matched cohorts' in result['evidence_reason']
    digest['books']['matched_depth_deficit']['config_hash']='wrong'
    assert strategies([row],published,{})[0]['net_pnl'] is None
    row.update(kind='factor_screen',evidence_role='candidate')
    assert strategies([row],published,{})[0]['evidence_state']=='factor_diagnostic'
    row['eligibility']='technical_failure'
    assert strategies([row],published,{})[0]['evidence_state']=='technical_failure'


@pytest.mark.asyncio
async def test_three_cycles_publish_learn_reuse_and_wait_without_another_trial(settings,monkeypatch,tmp_path):
    settings=await admitted(settings)
    monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    end=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
    await add_native(settings,{'begins_at':end-timedelta(days=14)+timedelta(minutes=1)})
    model=CreativeModel()
    async with make_pool(settings.database_dsn) as pool:
        client=ToolStub(pool,settings,legacy_context=False)
        for _ in range(5):
            result=await graph.step(settings,tools=client,inference=model)
            if result.get('decisions')==3:break
        assert result['state']=='waiting',result
        published=await jobs.work(settings,scheduled=True)
        assert published['state']=='completed'
        first_task=result['task_id']
        for _ in range(4):
            final=await graph.step(settings,tools=client,inference=model)
            if final['state']=='completed':break
        assert final['state']=='completed',final
        async with pool.connection() as conn:
            facts=await learning.recent(conn)
            assert len(facts)==1 and facts[0]['run_id']==published['run_id']
            assert facts[0]['hypothesis']['note_id'] and facts[0]['disposition']=='insufficient_evidence'
            assert facts[0]['kind']=='factor_screen' and not facts[0]['edge_diagnostic']['screen_supports_portfolio_study']
            assert facts[0]['sample']['detail_state']=='recorded'
            initial_count=(await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']
            before=await research_context(conn,settings)
            assert before['research_plan']['lessons'][0]['run_id']==published['run_id']
        # The genuinely new publication admits a second cycle. Its repeated
        # calculation is resolved before serial admission, not recomputed.
        for _ in range(6):
            second=await graph.step(settings,tools=client,inference=model)
            if second['state']=='completed':break
        assert second['state']=='completed' and second['reason']=='record_note',second
        assert second['task_id']!=first_task
        # A third scheduled cycle is quiet on unchanged substantive evidence.
        calls=len(model.calls)
        third=await graph.step(settings,tools=client,inference=model)
        assert third['state']=='waiting' and third['reason']=='unchanged_backlog_already_processed',third
        assert len(model.calls)==calls
        assert (await jobs.work(settings,scheduled=True))['state']=='waiting'
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==initial_count
            assert len(await learning.recent(conn))==1
            rows=await (await conn.execute('SELECT manifest FROM research_graph_task ORDER BY created_at')).fetchall()
            assert all(r['manifest']['context']['research_plan']['plan_hash'] for r in rows)
        with psycopg.connect(settings.database_dsn) as conn:
            with pytest.raises(psycopg.errors.RaiseException,match='append-only'):
                with conn.transaction():conn.execute('DELETE FROM research_learning_digest')
            recipe=Path('deploy/restore-check.sh').read_text()
            start=recipe.index('  -- research_learning_restore_v1_begin');finish=recipe.index('  -- research_learning_restore_v1_end')
            conn.execute("SET LOCAL timezone='Asia/Shanghai'")
            conn.execute('DO $$ BEGIN\n'+recipe[start:finish]+'END $$;')
            with pytest.raises(psycopg.errors.RaiseException,match='learning facts'):
                with conn.transaction():
                    conn.execute('ALTER TABLE research_learning_digest DISABLE TRIGGER research_learning_guard')
                    conn.execute('DO $$ BEGIN\n'+recipe[start:finish]+'END $$;')
    dump=tmp_path/'learning.dump'
    subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],check=True,capture_output=True)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],check=True,capture_output=True)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:assert await learning.recent(conn)==facts
        after_restore=await graph.step(settings,tools=ToolStub(pool,settings,legacy_context=False),inference=model)
        assert after_restore['reason']=='unchanged_backlog_already_processed'
        assert len(model.calls)==calls


@pytest.mark.parametrize('identity',['peritus_lab','peritus_evaluator','peritus_agent','peritus_model',
    'peritus_collector','peritus_check','peritus_research'])
def test_learning_facts_are_read_only_scoped_and_not_model_writable(database,identity):
    with psycopg.connect(database,row_factory=dict_row) as conn:
        conn.execute('GRANT USAGE ON SCHEMA public TO '+ROLE);install_grants(conn,identity)
        conn.execute('SET LOCAL ROLE '+ROLE)
        for query in ("INSERT INTO research_learning_digest DEFAULT VALUES",
            'SELECT research_learning_value(gen_random_uuid())'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(query)
        for query in ('SELECT research_learning_recent()',"SELECT research_learning_read('{}'::uuid[])",
            "SELECT research_strategy_jobs('{}'::uuid[])"):
            if identity in ('peritus_lab','peritus_evaluator'):conn.execute(query)
            else:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(query)
        if identity=='peritus_lab':
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute('SELECT * FROM research_run_job')
def test_counted_mechanism_breadth_orders_feasible_questions_without_financial_claims():
    from peritus.research import learning
    features=['momentum','residual_momentum','rank_blend','depth_deficit_avoidance',
        'physical_depth_growth','observed_activity_imbalance','observed_activity_intensity']
    coverage={'residual_momentum':(13,4,4),'rank_blend':(16,0,0),
        'physical_depth_growth':(2,0,0),'observed_activity_imbalance':(1,1,1)}
    result=learning.agenda({'data':{'development_data_ready':True}},
        {'remaining':1},[],features,coverage)
    order=[q['feature'] for q in result['questions']]
    assert order[:3]==['physical_depth_growth','observed_activity_intensity','observed_activity_imbalance']
    assert order.index('momentum')<order.index('rank_blend')<order.index('depth_deficit_avoidance')
    assert result['questions'][-1]['state']=='awaiting_capacity'
    assert result['breadth_coverage']['rows'][0]==['physical_depth_growth',2,0,0]
    assert result['remaining_configurations']==1
    assert result['scope']=='planning_only_no_trial_or_data_authority'

