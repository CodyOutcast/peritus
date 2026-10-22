import copy
from datetime import datetime
from decimal import Decimal
import gzip
import hashlib
import json
from pathlib import Path
import subprocess

import pytest
from pydantic import ValidationError

from peritus.engine.replay import Book, evaluate as replay_evaluate
from peritus.engine.screen import evaluate as factor_evaluate
from peritus.engine.study import (CASE_NAMES, ROLES, evaluate, run, plan, reference_specs,
    replay_spec, validate_study_report)
from peritus.research.files import canonical, checksum, write_json
from peritus.research.sandbox import command
from peritus.research.spec import StudySpec, ScreenSpec
from test_replay import rounds, specification


def study_spec(**changes):
    return StudySpec.model_validate(specification(horizon_minutes=15,cooldown_minutes=0).model_dump()|
        {'kind':'replay_study','study_version':'matched_replay_stress_v1','selection_role':'candidate'}|changes)


def data(minutes=130):
    return rounds(minutes=minutes,names=25)


def test_all_mandatory_cases_have_independent_budgeted_books_and_common_cohorts():
    spec=study_spec();events=[];summary=evaluate(data(),spec,events.append)
    assert tuple(summary['cases'])==CASE_NAMES and summary['logical_books']==30 and summary['physical_books']==27
    assert summary['cash_reference']['modeled_net_pnl_account']=='0.000000'
    for name,case in summary['cases'].items():
        assert set(case['books'])==set(ROLES)
        assert len({book['formation_hash'] for book in case['books'].values()})==1
        for role,book in case['books'].items():
            result=book['summary']
            assert result['initial_cash_account']=='1000.000000'
            assert result['maximum_held_and_reserved_slots']<=3
            assert book['config_hash']==reference_specs(spec)[role].digest
        # With a plain momentum candidate both selection paths must coincide.
        assert case['comparisons']['simple_momentum']['budget_matched_net_excess_account']=='0.000000'
        assert case['comparisons']['simple_momentum']['realized_exposure_path_equal']
        assert case['comparisons']['simple_momentum']['equal_recorded_entry_exposure_excess_account']=='0.000000'
        assert sum(Decimal(d['net_excess_account']) for d in case['comparisons']['simple_momentum']['daily_budget_matched_excess'])==0
    assert summary['cases']['baseline']['books']['candidate']['summary']==summary['cases']['delay_15s']['books']['candidate']['summary']
    assert any(len(event.get('scenario_ids',[]))==2 for event in events)
    for case in summary['cases'].values():
        left=Decimal(case['books']['candidate']['summary']['modeled_net_pnl_account'])
        for role in ROLES[1:]:
            right=Decimal(case['books'][role]['summary']['modeled_net_pnl_account'])
            assert Decimal(case['comparisons'][role]['budget_matched_net_excess_account'])==left-right
            assert sum(Decimal(d['net_excess_account']) for d in case['comparisons'][role]['daily_budget_matched_excess'])==left-right
            if not case['comparisons'][role]['realized_exposure_path_equal']:
                assert case['comparisons'][role]['equal_recorded_entry_exposure_excess_account'] is None


def test_baseline_is_exactly_the_shared_replay_and_full_cohort_stays_gross_only():
    spec=study_spec();source=data(minutes=80)
    summary=evaluate(copy.deepcopy(source),spec,lambda _:None)
    replay=replay_evaluate(copy.deepcopy(source),replay_spec(spec),lambda _:None)
    assert summary['cases']['baseline']['books']['candidate']['summary']==replay
    values=spec.model_dump(include=set(ScreenSpec.model_fields)-{'minimum_complete_decisions'})
    screen=ScreenSpec.model_validate(values|{'minimum_complete_decisions':spec.minimum_round_trips})
    expected=factor_evaluate(source,screen,lambda _:None)
    diagnostic=summary['full_cohort_factor_diagnostic']
    assert diagnostic['scope']=='gross_sampled_reference_only' and diagnostic['summary']==expected


def test_faults_retain_units_rent_and_slots_and_never_become_free_preentry_knowledge():
    summary=evaluate(data(),study_spec(),lambda _:None)
    for name,reason in [('liquidity_loss','scenario_liquidity_loss'),('unsellable_inventory','scenario_unsellable_inventory')]:
        result=summary['cases'][name]['books']['candidate']
        assert result['treatment_exercised']
        assert result['exercise']['held_quotes_affected']>0
        assert result['summary']['positions'] and result['summary']['terminal_stranded_mints']
        assert result['summary']['counts']['exit_unavailable_'+reason]>0
        assert all(int(p['base_units'])>0 and int(p['rent_lamports'])>0 for p in result['summary']['positions'])
    stale=summary['cases']['stale_feed']['books']['candidate']
    assert stale['exercise']['withheld_rounds']==10
    assert stale['exercise']['withheld_formation_opportunities']>0
    assert stale['formation_hash']!=summary['cases']['baseline']['books']['candidate']['formation_hash']
    reject=summary['cases']['reject_20pct']['books']['candidate']['summary']['counts']
    assert reject.get('landed_buy_rejected',0)+reject.get('landed_sell_rejected',0)>0


def test_uniform_is_fixed_top_n_reference_not_a_full_cohort_portfolio():
    spec=replay_spec(study_spec())
    decision={'decision_at':'2026-10-20T12:05:00+00:00','cohort':[
        {'mint':f'm{i:02}','selected':i<3,'score':-i,'log_momentum':i} for i in range(25)]}
    candidate=Book(spec,lambda _:None)
    simple=Book(spec,lambda _:None,selection_role='simple_momentum')
    uniform=Book(spec,lambda _:None,selection_role='uniform_top_n')
    assert [p['mint'] for p in candidate.select(decision)]==['m00','m01','m02']
    assert [p['mint'] for p in simple.select(decision)]==['m24','m23','m22']
    chosen=uniform.select(decision)
    assert len(chosen)==3 and chosen==uniform.select(decision)
    # Input iteration order is not a hidden random seed.
    assert chosen==uniform.select(decision|{'cohort':list(reversed(decision['cohort']))})


def test_exposure_integral_measures_elapsed_capital_without_future_matching():
    spec=specification();events=[]
    result=replay_evaluate(rounds(minutes=30,growing=False),spec,events.append)
    entries={e['order_id']:e for e in events if e['type']=='journal' and e['reason']=='simulated_buy'}
    expected=0
    for event in events:
        if event['type']=='journal' and event['reason']=='simulated_sell':
            entry=entries[event['order_id']]
            elapsed=datetime.fromisoformat(event['at'])-datetime.fromisoformat(entry['at'])
            expected+=entry['entry_notional_units']*(elapsed.seconds*10**6+elapsed.microseconds)
    assert int(result['deployed_entry_notional_units_microseconds'])==expected


def test_future_mutations_never_change_earlier_study_decisions_postings_or_shocks():
    original=data(minutes=95);changed=copy.deepcopy(original)
    for row in changed[80:]:
        row['marks']={'state':'unavailable'}
        for point in row['observations']:point['selected']=False
    first=[];second=[]
    evaluate(original,study_spec(),first.append);evaluate(changed,study_spec(),second.append)
    boundary=original[80]['available_at']
    assert [e for e in first if e.get('at',e.get('decision_at',boundary))<boundary]==[
        e for e in second if e.get('at',e.get('decision_at',boundary))<boundary]


def test_protocol_doubles_only_uncertain_costs_and_rejects_partial_or_invalid_inputs():
    spec=study_spec();protocol=plan(spec)
    doubled=replay_spec(spec,protocol['cases']['double_friction']['execution_overrides'])
    assert doubled.network_fee_lamports==2*spec.network_fee_lamports
    assert doubled.conversion_spread_bps==2*spec.conversion_spread_bps
    assert doubled.uncertain_friction_bps==2*spec.uncertain_friction_bps
    assert doubled.account_rent_lamports==spec.account_rent_lamports
    assert protocol['cases']['half_depth']['execution_overrides']=={'depth_bps':5000}
    for changes in ({'study_version':'custom_search'},{'maximum_trials':2},{'depth_bps':5000},
                    {'rejection_bps':2000},{'conversion_spread_bps':501},{'stress_cases':['baseline']}):
        with pytest.raises(ValidationError):study_spec(**changes)
    with pytest.raises(ValueError,match='candidate configuration'):
        plan(reference_specs(spec)['simple_momentum'])


def input_bundle(path):
    path.mkdir();spec=study_spec()
    write_json(path/'spec.json',spec.model_dump())
    with (path/'rounds.jsonl.gz').open('wb') as target,gzip.GzipFile(filename='',fileobj=target,mode='wb',mtime=0) as stream:
        for row in data():stream.write(canonical(row)+b'\n')
    manifest={'schema_version':2,'scope':'development_observed_cohort','source_hash':'a'*64,
        'rounds_sha256':checksum(path/'rounds.jsonl.gz'),
        'acceptance':{'integrity':'passed','capture_seven_day_gate':False,'execution_ready':False}}
    manifest['dataset_hash']=hashlib.sha256(canonical(manifest)).hexdigest()
    write_json(path/'manifest.json',manifest)
    return spec,manifest


def test_study_sandbox_reproduces_all_artifacts_and_rejects_selective_reporting(tmp_path):
    source=tmp_path/'input';spec,manifest=input_bundle(source)
    first=tmp_path/'first';second=tmp_path/'second';first.mkdir();second.mkdir()
    report=run(source,first)
    validate_study_report(report,spec,manifest)
    completed=subprocess.run(command(Path.cwd(),source,second,'peritus.engine.study'),capture_output=True)
    assert completed.returncode==0,completed.stderr.decode()
    for name in ('report.json','acceptance.json','decisions.jsonl.gz'):
        assert (first/name).read_bytes()==(second/name).read_bytes()
    assert report['qualification_eligible'] is False and report['execution_pnl'] is None
    assert report['outcome']=='insufficient_evidence'
    missing=copy.deepcopy(report);missing['summary']['cases'].pop('unsellable_inventory')
    with pytest.raises(ValueError):validate_study_report(missing,spec,manifest)
    altered=copy.deepcopy(report);altered['summary']['cases']['double_friction']['definition']['execution_overrides']['network_fee_lamports']=1
    with pytest.raises(ValueError):validate_study_report(altered,spec,manifest)
    promoted=report|{'qualification_eligible':True}
    with pytest.raises(ValueError):validate_study_report(promoted,spec,manifest)
    uncertainty=copy.deepcopy(report);uncertainty['summary']['analysis']['estimates']['cash']['adjusted_interval_account']=['1','2']
    with pytest.raises(ValueError,match='uncertainty'):validate_study_report(uncertainty,spec,manifest)
    attribution=copy.deepcopy(report)
    attribution['summary']['cases']['baseline']['books']['candidate']['summary']['attribution']['creator_identity_complete']=True
    with pytest.raises(ValueError,match='creator'):validate_study_report(attribution,spec,manifest)
    (source/'rounds.jsonl.gz').write_bytes(b'corrupt')
    with pytest.raises(ValueError,match='checksum'):run(source,second)


@pytest.mark.asyncio
@pytest.mark.parametrize('file,count',[('momentum_study.json',8),('momentum_stability.json',6)])
async def test_study_reserves_all_trials_atomically_before_any_compute(settings,monkeypatch,file,count):
    from peritus.db import make_pool
    from peritus.research.registry import prepare
    from peritus.research.run import study
    from test_replay import DEFAULT
    from peritus.research.spec import ReplaySpec
    # Existing configurations leave too little room for a complete protocol.
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for cost in range(10,10+count):
                await prepare(conn,settings,ReplaySpec.model_validate(DEFAULT|{'uncertain_friction_bps':cost}))
    import importlib
    coordinator=importlib.import_module('peritus.research.run')
    monkeypatch.setattr(coordinator,'check_resources',lambda _:None)
    def forbidden(*args,**kwargs):raise AssertionError('Incomplete study reached dataset/compute')
    monkeypatch.setattr(coordinator,'catalog',forbidden)
    monkeypatch.setattr(coordinator,'compute',forbidden)
    with pytest.raises(ValueError,match='allowance exhausted'):
        await study(settings,spec_file=Path('config/research')/file)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for table in ('strategy_trial','strategy_variant'):
                assert (await (await conn.execute('SELECT count(*) AS n FROM '+table)).fetchone())['n']==count
            assert (await (await conn.execute('SELECT count(*) AS n FROM research_run')).fetchone())['n']==0
