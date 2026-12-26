"""Versioned executable cohorts and abstention; synthetic mechanics only."""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
import uuid

import pytest

from peritus.engine.replay import Book, evaluate
from peritus.engine.screen import form_decision, index_round, finish_decision
from peritus.research.discovery import signal_definition
from peritus.research.spec import ReplaySpec
from test_replay import START, rounds
from test_research_jobs import job_settings,queued


def spec(**policy):
    base=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    return ReplaySpec.model_validate(base.model_dump()|{'feature':'momentum','lookback_minutes':2,
        'warmup_minutes':3,'minimum_age_minutes':0,'minimum_names':5,'horizon_minutes':5,
        'opportunity_policy':policy})


def formation(data,rule):
    return form_decision([index_round(row) for row in data],START+timedelta(minutes=10,seconds=10),rule)


def test_executable_cohort_uses_current_known_state_not_future_state():
    data=rounds();rule=spec()
    original=formation(data,rule)
    assert original['status']=='formed' and len(original['cohort'])==8
    assert original['cohort'][-1]['selected']
    data[10]['observations'][-1]['execution']={'state':'unsupported'}
    result=formation(data,rule)
    assert result['excluded']['unsupported_formation_execution']==1
    assert 'm07' not in {p['mint'] for p in result['cohort']}
    changed=deepcopy(data)
    for row in changed[11:]:
        for p in row['observations']:p.update(spot_quote='1',execution={'state':'unsupported'})
    assert formation(changed,rule)==result
    data[10]['execution_program']['disable_flags']=16
    assert formation(data,rule)['reason']=='insufficient_cross_section'


def test_abstention_is_a_formed_zero_entry_decision_for_all_comparators():
    data=rounds(growing=False);rule=spec(market_condition='positive_cohort_median')
    value=formation(data,rule)
    assert value['opportunity']['abstained'] and value['status']=='formed'
    assert len(value['cohort'])==8 and not any(p['selected'] for p in value['cohort'])
    for role in ('candidate','simple_momentum','uniform_top_n'):
        assert Book(rule,lambda event:None,selection_role=role).select(value)==[]
    for p in value['cohort']:p.update(label_status='observed',gross_reference_return=0)
    assert finish_decision(value)['selected_gross_reference_mean'] is None
    book=evaluate(data,rule,lambda event:None)
    assert book['counts'].get('buys',0)==0
    assert book['modeled_net_pnl_account']=='0.000000000'
    assert book['sample_funnel']['name_observation_totals']['abstained_decisions']>0


def test_individual_gate_and_version_identity_are_explicit():
    rule=spec(individual_condition='positive_signal');data=rounds(growing=False)
    # One name has a positive score; all others are flat and not selected.
    data[10]['observations'][0]['spot_quote']='0.001'
    value=formation(data,rule)
    assert value['opportunity']['selected_count']==1
    assert [p['mint'] for p in value['cohort'] if p['selected']]==['m00']
    assert len(Book(rule,lambda event:None,selection_role='uniform_top_n').select(value))==1
    legacy=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    assert 'opportunity_policy' not in legacy.model_dump()
    assert 'opportunity_policy' in signal_definition(rule.model_dump())


def test_independent_cost_screen_does_not_hide_missing_exit():
    from peritus.research.spec import EdgeScreenSpec,ScreenSpec
    from peritus.engine.screen import evaluate as screen_evaluate
    rule=EdgeScreenSpec.model_validate(spec().model_dump(include=set(ScreenSpec.model_fields))|
        {'minimum_complete_decisions':1})
    data=rounds(minutes=42,growing=False);events=[]
    report=screen_evaluate(data,rule,events.append)['edge_diagnostic']
    cand=report['roles']['candidate']
    assert cand['counts']['observed']>0 and cand['observed_net_return']<0
    assert not report['screen_supports_portfolio_study'] and not report['qualification_eligible']
    first=next(d for d in events if any(p.get('edge',{}).get('state')=='observed' for p in d['cohort']))
    assert first['exit_target_at']>first['entry_at']
    m=next(p['mint'] for p in first['cohort'] if p.get('edge',{}).get('state')=='observed' and 'candidate' in p['edge']['roles'])
    for row in data:
        if row['available_at']==first['exit_at']:
            next(p for p in row['observations'] if p['mint']==m)['execution']={'state':'unsupported'}
    changed=screen_evaluate(data,rule,lambda d:None)['edge_diagnostic']['roles']['candidate']
    assert changed['counts']['exit_unavailable']>=1
    assert changed['complete_net_return'] is None
    assert changed['counts']['unrecovered_entry_cost_lamports']>0


def test_activity_uses_original_vendor_clock_and_exact_pair_no_null_as_zero():
    data=rounds();base=spec()
    rule=ReplaySpec.model_validate(base.model_dump()|{'feature':'observed_activity_imbalance'})
    for row in data:
        for i,p in enumerate(row['observations']):
            p['activity']={'source':'dexscreener','state':'observed','pool':p['pool'],'mint':p['mint'],
                'available_at':row['available_at'],'buys_m5':i+1,'sells_m5':1,'volume_m5_usd':str(i+10),'volume_h1_usd':'120'}
    value=formation(data,rule)
    assert value['cohort'][-1]['score']==7/9
    data[10]['observations'][-1]['activity']['available_at']=data[11]['available_at']
    data[10]['observations'][-2]['activity']['pool']='wrong'
    data[10]['observations'][-3]['activity']['buys_m5']=None
    rejected=formation(data,rule)
    assert rejected['excluded']['missing_causal_vendor_activity']==3
    assert len(rejected['cohort'])==5
    intensity=ReplaySpec.model_validate(base.model_dump()|{'feature':'observed_activity_intensity'})
    assert len(formation(data,intensity)['cohort'])==6


def test_screen_matches_study_exact_opportunity_not_just_feature():
    from peritus.research.spec import EdgeScreenSpec,ScreenSpec,StudySpec
    from peritus.research.screening import matched
    base=StudySpec.model_validate_json(Path('config/research/momentum_stability.json').read_text())
    book=StudySpec.model_validate(base.model_dump()|{'opportunity_policy':{}})
    edge=EdgeScreenSpec.model_validate(book.model_dump(include=set(ScreenSpec.model_fields))|{'minimum_complete_decisions':100})
    assert matched(edge,book)
    assert not matched(edge,StudySpec.model_validate(book.model_dump()|{'horizon_minutes':30}))
    assert not matched(edge,StudySpec.model_validate(book.model_dump()|{'opportunity_policy':{'market_condition':'positive_cohort_median'}}))


def test_edge_trace_stays_chronological_across_unavailable_endpoints():
    from peritus.research.spec import EdgeScreenSpec,ScreenSpec
    from peritus.engine.screen import evaluate as screen_evaluate
    rule=EdgeScreenSpec.model_validate(spec().model_dump(include=set(ScreenSpec.model_fields))|
        {'minimum_complete_decisions':1,'horizon_minutes':15})
    data=rounds(minutes=65);events=[]
    screen_evaluate(data[:20]+data[24:],rule,events.append)
    clocks=[e['decision_at'] for e in events]
    assert clocks==sorted(set(clocks))
    assert any(p.get('edge',{}).get('state')=='entry_unavailable' for e in events for p in e['cohort'])


@pytest.mark.asyncio
async def test_counted_screen_reuses_packet_and_publishes_original_digest(job_settings,monkeypatch):
    from peritus.db import make_pool
    from peritus.research import jobs,tools,registry
    from peritus.research.spec import EdgeScreenSpec,ScreenSpec
    settings=job_settings;original,_,_=await queued(settings)
    assert (await jobs.work(settings,original))['state']=='completed'
    base=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    rule=EdgeScreenSpec.model_validate(base.model_dump(include=set(ScreenSpec.model_fields))|{'minimum_complete_decisions':100})
    def no_reaudit(*args,**kwargs):raise AssertionError('Verified packet must be reused')
    monkeypatch.setattr(jobs,'audit_input',no_reaudit)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:entry=await registry.prepare(conn,settings,rule)
        result=await tools.call(pool,settings,uuid.uuid4(),{'action':'submit_run','variant_id':str(entry['variant_id']),
            'batch_id':str(entry['batch_id']),'period':'development'})
        run=await jobs.work(settings,uuid.UUID(result['data']['job_id']))
        assert run['state']=='completed' and run['qualification_eligible'] is False
        async with pool.connection() as conn:
            digest=(await (await conn.execute('SELECT value FROM research_learning_digest WHERE run_id=%s',(run['run_id'],))).fetchone())['value']
            assert digest['kind']=='factor_screen' and digest['edge_diagnostic']['version']=='independent_native_round_trips_v1'
            assert digest['qualification_eligible'] is False


def experiment(feature='momentum',analysis='edge_screen',lookback=30,**params):
    from types import SimpleNamespace
    from peritus.research import tools
    from peritus.research.files import canonical
    from peritus.research.tool_contracts import ProposeExperiment
    request=ProposeExperiment.model_validate_json(canonical(dict(action='propose_experiment',
        memory_call_id=str(uuid.uuid4()),hypothesis_card_id=str(uuid.uuid4()),purpose='exploration',
        analysis=analysis,parameters=dict(feature=feature,lookback_minutes=lookback,horizon_minutes=5,
            top_n=3,opportunity_policy=params.pop('policy',{}),**params),
        unresolved_question='Synthetic check of the reviewed edge calculation.')))
    return tools.configuration(SimpleNamespace(config_file=Path('config/application.toml')),request)


@pytest.mark.parametrize('lookback',[10,15,20,30,60,120])
def test_advertised_lookbacks_match_study_including_five_minute_hold(lookback):
    from peritus.research.screening import matched
    from peritus.engine.study import reference_specs
    screen=experiment(lookback=lookback)
    study=experiment(analysis='replay_stability',lookback=lookback)
    assert matched(screen,study) and len(reference_specs(study))==5
    assert screen.horizon_minutes==5


def test_five_minute_diagnostic_and_warmup_bounds():
    assert experiment(lookback=5).lookback_minutes==5
    with pytest.raises(ValueError,match='neighbors'):experiment(analysis='replay_stability',lookback=5)
    with pytest.raises(ValueError,match='warm-up'):experiment(lookback=240)
    assert experiment(analysis='portfolio_replay',lookback=240).lookback_minutes==240


@pytest.mark.parametrize('feature',['downside_resilience','low_volatility'])
def test_only_structurally_empty_positive_filter_is_rejected(feature):
    with pytest.raises(ValueError,match='Nonpositive'):
        experiment(feature,policy={'individual_condition':'positive_signal'})
    assert experiment(feature).feature==feature


@pytest.mark.parametrize('a,b,third',[(1,1,False),(2,2,True),(-1,-1,False),(1,-1,False),(2,1,False)])
def test_identically_cancelled_and_single_factor_blends_are_not_new_experiments(a,b,third):
    pair=[dict(feature='price_reversal',weight=a),dict(feature='momentum',weight=b)]
    if third:pair.append(dict(feature='range_position',weight=1))
    with pytest.raises(ValueError,match='Inverse ranks'):
        experiment('rank_blend',components=pair,policy={'individual_condition':'positive_signal'})
    # A genuinely different two-factor rank contrast stays available.
    assert experiment('rank_blend',components=[pair[0],dict(feature='range_position',weight=1)])
