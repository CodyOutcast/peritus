import copy
from datetime import datetime, timedelta
from decimal import Decimal
import json
import math
from pathlib import Path
import subprocess

import pytest
from pydantic import ValidationError
from psycopg.types.json import Jsonb

from peritus.db import make_pool
from peritus.engine.replay import evaluate as replay_evaluate
from peritus.engine.study import (ROLES, NEIGHBORS, CASE_NAMES, evaluate, plan, reference_specs,
    replay_spec, run, validate_study_report, insufficiency)
from peritus.research.files import write_json
from peritus.research.sandbox import command
from peritus.research.spec import StudySpec
from test_study import study_spec, data, input_bundle


def stability_spec(**changes):
    return study_spec(study_version='matched_replay_stability_v2',lookback_minutes=15,warmup_minutes=30,**changes)


def varied_data(minutes=130):
    source=data(minutes)
    for minute,row in enumerate(source):
        for i,point in enumerate(row['observations']):
            quote=int(50*10**9+4*10**9*math.sin(minute/10+i*.3)+minute*(i+1)*10**6)
            point['quote_reserve']=str(quote)
            point['spot_quote']=str(Decimal(quote)/int(point['base_reserve'])/1000)
    return source


def test_fixed_grid_preserves_primary_horizon_and_references_and_rejects_optional_search():
    spec=stability_spec();references=reference_specs(spec);protocol=plan(spec)
    assert tuple(references)==(*ROLES,*NEIGHBORS)
    assert json.loads(Path('config/research/stability_review.json').read_text())['parameter_stability']==plan(
        StudySpec.model_validate_json(Path('config/research/momentum_stability.json').read_text()))['parameter_stability']
    assert {r:s.lookback_minutes for r,s in references.items()}=={
        'candidate':15,'simple_momentum':15,'uniform_top_n':15,'shorter_lookback':10,'longer_lookback':20}
    for role,other in references.items():
        assert other.horizon_minutes==15 and other.warmup_minutes==30
        ignored={'selection_role','lookback_minutes'}
        assert other.model_dump(exclude=ignored)==spec.model_dump(exclude=ignored)
        assert protocol['parameter_stability']['configurations'][role]['config_hash']==other.digest
    for changes in ({'maximum_trials':4},{'lookback_minutes':5},{'lookback_minutes':236,'warmup_minutes':240},
                    {'lookback_minutes':15,'warmup_minutes':19},{'grid':[10,15,20]},
                    {'study_version':'matched_replay_stress_v1','selection_role':'shorter_lookback'}):
        with pytest.raises(ValidationError):StudySpec.model_validate(spec.model_dump()|changes)


def test_all_fifty_books_stream_once_and_each_candidate_matches_the_shared_replay():
    spec=stability_spec();source=varied_data();read=[];events=[]
    def once():
        for row in source:read.append(row['available_at']);yield row
    summary=evaluate(once(),spec,events.append)
    assert len(read)==len(source) and summary['logical_books']==50 and summary['physical_books']==45
    references=reference_specs(spec)
    for name,case in summary['cases'].items():
        assert set(case['books'])==set(references) and len({b['formation_hash'] for b in case['books'].values()})==1
        for role,book in case['books'].items():
            assert book['effective_replay_hash']==replay_spec(references[role],case['definition']['execution_overrides']).digest
            assert book['summary']['maximum_held_and_reserved_slots']<=3
        assert set(summary['parameter_stability']['cases'][name]['configurations'])=={'candidate',*NEIGHBORS}
    for role in ('candidate',*NEIGHBORS):
        expected=replay_evaluate(copy.deepcopy(source),replay_spec(references[role]),lambda _:None)
        assert summary['cases']['baseline']['books'][role]['summary']==expected
    v1=StudySpec.model_validate(spec.model_dump()|{'study_version':'matched_replay_stress_v1'})
    old=evaluate(copy.deepcopy(source),v1,lambda _:None)
    for name,case in old['cases'].items():
        for role in ROLES:assert case['books'][role]['summary']==summary['cases'][name]['books'][role]['summary']
    assert summary['analysis']==old['analysis']  # Stability is not an extra primary significance test.
    selected={role:[e['selected'] for e in events if e['type']=='decision' and e['selection_role']==role]
        for role in ('candidate',*NEIGHBORS)}
    assert selected['candidate']!=selected['shorter_lookback'] and selected['candidate']!=selected['longer_lookback']
    assert 'selected_winner' not in summary['parameter_stability']


def test_stability_arithmetic_and_all_neighbor_opportunity_stress_gates_remain_explicit():
    spec=stability_spec();summary=evaluate(varied_data(),spec,lambda _:None)
    for name,result in summary['parameter_stability']['cases'].items():
        configs=result['configurations'];central=Decimal(configs['candidate']['modeled_net_pnl_account'])
        nets=[Decimal(c['modeled_net_pnl_account']) for c in configs.values()]
        assert result['net_pnl_range_account']==[format(min(nets),'.6f'),format(max(nets),'.6f')]
        assert result['positive_net_configurations']==sum(n>0 for n in nets)
        for role,c in configs.items():
            net=Decimal(c['modeled_net_pnl_account'])
            assert Decimal(c['delta_from_central_net_account'])==net-central
            for reference,comparison in c['fixed_reference_comparisons'].items():
                expected=net-Decimal(summary['cases'][name]['books'][reference]['summary']['modeled_net_pnl_account'])
                assert Decimal(comparison['budget_matched_net_excess_account'])==expected
                assert sum(Decimal(d['net_excess_account']) for d in comparison['daily_budget_matched_excess'])==expected
    changed=copy.deepcopy(summary)
    changed['cases']['baseline']['books']['shorter_lookback']['summary']['counts']['round_trips']=0
    changed['cases']['half_depth']['books']['longer_lookback']['treatment_exercised']=False
    reasons=insufficiency(changed,spec)
    assert 'shorter_lookback_round_trips' in reasons and 'unexercised_half_depth_longer_lookback' in reasons


def test_future_data_does_not_change_earlier_neighbor_signals_or_cashflows():
    source=varied_data();changed=copy.deepcopy(source)
    for row in changed[90:]:
        row['marks']={'state':'unavailable'}
        for p in row['observations']:p['selected']=False
    first=[];second=[]
    evaluate(source,stability_spec(),first.append);evaluate(changed,stability_spec(),second.append)
    boundary=source[90]['available_at']
    def past(events):return [e for e in events if e.get('at',e.get('decision_at',boundary))<boundary]
    assert past(first)==past(second)


def test_different_reasons_for_skipped_decisions_do_not_change_the_eligible_cohort():
    source=[row for i,row in enumerate(varied_data()) if not 60<=i<73]
    events=[];summary=evaluate(source,stability_spec(),events.append)
    by_clock={}
    for row in events:
        if row['type']=='formation' and row['stream']=='normal':
            by_clock.setdefault(row['decision_at'],[]).append(row)
    assert any(len({r['reason'] for r in rows})>1 for rows in by_clock.values())
    for case in summary['cases'].values():assert len({b['formation_hash'] for b in case['books'].values()})==1


def test_true_neighbor_eligibility_differences_are_retained_as_insufficient_without_intersection(tmp_path):
    import gzip
    import hashlib
    from peritus.research.files import checksum, canonical
    spec=stability_spec();source=varied_data()
    begin=datetime.fromisoformat(source[0]['due_at'])
    for minute,second in zip((58,59,60),(3,4,5),strict=True):
        at=(begin+timedelta(minutes=60,seconds=second)).isoformat()
        source[minute]['available_at']=at
        for point in source[minute]['observations']:point['available_at']=at
    inputs=tmp_path/'input';_,manifest=input_bundle(inputs);write_json(inputs/'spec.json',spec.model_dump())
    with gzip.open(inputs/'rounds.jsonl.gz','wt') as f:
        for row in source:f.write(canonical(row).decode()+'\n')
    manifest['rounds_sha256']=checksum(inputs/'rounds.jsonl.gz')
    manifest['dataset_hash']=hashlib.sha256(canonical({k:v for k,v in manifest.items() if k!='dataset_hash'})).hexdigest()
    write_json(inputs/'manifest.json',manifest)
    output=tmp_path/'output';output.mkdir();report=run(inputs,output)
    assert report['outcome']=='insufficient_evidence'
    reasons=report['summary']['insufficient_reasons']
    assert any(r.endswith('_formation_cohort_mismatch') for r in reasons)
    configs=report['summary']['parameter_stability']['cases']['baseline']['configurations']
    assert any(not configs[r]['formation_matches_central'] for r in NEIGHBORS)
    for role in NEIGHBORS:
        if not configs[role]['formation_matches_central']:
            for comparison in configs[role]['fixed_reference_comparisons'].values():
                assert comparison['formation_cohorts_equal'] is False
                assert comparison['equal_recorded_entry_exposure_excess_account'] is None


def test_sandbox_reproduces_stability_and_rejects_cherry_picked_or_misidentified_grid_results(tmp_path):
    source=tmp_path/'input';_,manifest=input_bundle(source);spec=stability_spec()
    write_json(source/'spec.json',spec.model_dump())
    first=tmp_path/'first';second=tmp_path/'second';first.mkdir();second.mkdir()
    report=run(source,first);validate_study_report(report,spec,manifest)
    completed=subprocess.run(command(Path.cwd(),source,second,'peritus.engine.study'),capture_output=True)
    assert completed.returncode==0,completed.stderr.decode()
    for name in ('report.json','acceptance.json','decisions.jsonl.gz'):assert (first/name).read_bytes()==(second/name).read_bytes()
    mutations=[lambda r:r['summary']['cases']['half_depth']['books'].pop('shorter_lookback'),
        lambda r:r['summary']['parameter_stability']['cases']['baseline']['configurations'].pop('longer_lookback'),
        lambda r:r['summary']['parameter_stability']['cases']['baseline'].update(positive_net_configurations=99),
        lambda r:r['summary']['cases']['baseline']['books']['shorter_lookback'].update(effective_replay_hash='a'*64)]
    for mutate in mutations:
        changed=copy.deepcopy(report);mutate(changed)
        with pytest.raises(ValueError):validate_study_report(changed,spec,manifest)
    assert report['qualification_eligible'] is False and report['outcome']=='insufficient_evidence'


@pytest.mark.asyncio
async def test_database_enforces_exact_neighbors_and_all_other_configuration_fields(settings):
    spec=stability_spec();references=reference_specs(spec)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for role,reference in references.items():
                if role=='candidate':continue
                result=await (await conn.execute('SELECT study_reference_matches(%s,%s,%s) AS matches',
                    (Jsonb(spec.model_dump()),Jsonb(reference.model_dump()),role))).fetchone()
                assert result['matches']
            neighbor=references['longer_lookback']
            for changes in ({'lookback_minutes':19},{'horizon_minutes':30},{'position_budget_units':1000000},
                            {'feature':'residual_momentum' if spec.feature=='momentum' else 'momentum'},
                            {'study_version':'matched_replay_stress_v1'},{'selection_role':'shorter_lookback'}):
                result=await (await conn.execute('SELECT study_reference_matches(%s,%s,%s) AS matches',
                    (Jsonb(spec.model_dump()),Jsonb(neighbor.model_dump()|changes),'longer_lookback'))).fetchone()
                assert result['matches'] is False


@pytest.mark.asyncio
async def test_existing_screen_replay_and_v1_trials_plus_complete_stability_fit_ten_slots(settings):
    from peritus.research.registry import prepare
    from peritus.research.spec import ScreenSpec, ReplaySpec
    old=StudySpec.model_validate_json(Path('tests/fixtures/legacy_momentum_study.json').read_text())
    new=StudySpec.model_validate_json(Path('tests/fixtures/legacy_momentum_stability.json').read_text())
    configs=[ScreenSpec.model_validate_json(Path('config/research/momentum_screen.json').read_text()),
        ReplaySpec.model_validate_json(Path('tests/fixtures/legacy_momentum_replay.json').read_text()),
        *reference_specs(old).values(),*reference_specs(new).values()]
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for config in configs:await prepare(conn,settings,config)
        async with pool.connection() as conn:
            count=await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone()
            assert count['n']==10
            for config in configs:await prepare(conn,settings,config)
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==10
        changed=StudySpec.model_validate(new.model_dump()|{'lookback_minutes':16})
        with pytest.raises(ValueError,match='allowance exhausted'):
            async with pool.connection() as conn:await prepare(conn,settings,changed)


@pytest.mark.asyncio
async def test_stability_entrypoint_cannot_silently_fall_back_to_base_study(settings):
    from peritus.research.run import stability
    with pytest.raises(ValueError,match='complete v2 protocol'):
        await stability(settings,spec_file=Path('tests/fixtures/legacy_momentum_study.json'))
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==0


def test_formation_sharing_ends_at_fault_and_preserves_every_event(monkeypatch):
    from peritus.engine import study
    from peritus.research.files import canonical
    spec=stability_spec();source=varied_data(minutes=155)
    original=study.form_decision
    calls=[]
    def counted(history,when,signal):
        calls.append((when,signal.lookback_minutes))
        return original(history,when,signal)
    monkeypatch.setattr(study,'form_decision',counted)
    fast=[]
    optimized=study.evaluate(source,spec,fast.append)
    shared_count=len(calls)
    assert len(set(calls))<shared_count # Fault and retained history require two distinct calculations.
    calls.clear()
    monkeypatch.setattr(study,'same_history',lambda first,second:False)
    separate=[]
    prior=study.evaluate(source,spec,separate.append)
    assert shared_count<len(calls)
    assert canonical([fast,optimized])==canonical([separate,prior])


def test_formation_cannot_share_equal_but_distinct_rows_or_reordered_history():
    from peritus.engine.study import same_history
    a,b={},{}
    assert same_history([a,b],[a,b])
    assert not same_history([a,b],[b,a])
    assert not same_history([a],[a,b])
