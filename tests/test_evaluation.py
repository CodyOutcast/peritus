import copy
from datetime import date,datetime,timedelta
from decimal import Decimal
import gzip
import json
from pathlib import Path
import subprocess
import uuid

from pydantic import ValidationError
import pytest

from peritus.engine.evaluation import evaluate,protocol,run,validate_report
from peritus.engine.study import CASE_NAMES,plan,reference_specs
from peritus.research.evaluation_spec import EvaluationSpec
from peritus.research.files import canonical,checksum,write_json
from peritus.research.sandbox import command
from test_replay import specification,rounds,START
from test_study import study_spec
from test_stability import stability_spec


def window(**changes):
    return EvaluationSpec(stage=changes.pop('stage','holdout'),batch_id=uuid.UUID(int=1),commitment_id=uuid.UUID(int=2),
        source_run_id=uuid.UUID(int=3),source_hash=changes.pop('source_hash','a'*64),batch_start=date(2026,10,1),
        source_spec=changes.pop('source_spec',study_spec(cooldown_minutes=0)),**changes)


def shifted(start,minutes=130,names=25,graduated=None):
    for row in rounds(minutes,names):
        offset=start-START
        for field in ('due_at','available_at'):row[field]=(datetime.fromisoformat(row[field])+offset).isoformat()
        for point in row['observations']:
            point['available_at']=row['available_at']
            point['graduated_at']=((graduated or START-timedelta(hours=1))+offset).isoformat()
        yield row


def data(spec,minutes=140):
    return list(shifted(spec.warmup_start,minutes))


def baseline(summary):return summary['cases']['baseline']['books']['candidate']['summary']


def test_calendar_bindings_neighbor_identity_and_common_boundary_buffer_are_frozen():
    spec=window(source_spec=stability_spec(),candidate_role='longer_lookback')
    assert spec.begins_at.isoformat()=='2026-10-22T00:00:00+00:00'
    assert spec.ends_at-spec.begins_at==timedelta(days=3)
    assert spec.begins_at-spec.warmup_start==timedelta(minutes=35)
    assert spec.ends_at-spec.entry_cutoff==timedelta(minutes=24)
    bindings=spec.bindings()
    assert bindings['candidate'].digest==reference_specs(spec.source_spec)['longer_lookback'].digest
    assert {r:s.lookback_minutes for r,s in bindings.items()}=={'candidate':20,'simple_momentum':15,'uniform_top_n':15}
    assert window(stage='validation').ends_at==spec.begins_at
    assert window(stage='development').ends_at==window(stage='validation').begins_at
    for change in ({'candidate_role':'uniform_top_n'},{'ends_at':spec.ends_at},{'source_hash':'bad'}):
        with pytest.raises(ValidationError):EvaluationSpec.model_validate(spec.model_dump()|change)
    with pytest.raises(ValidationError,match='neighbor'):
        window(candidate_role='shorter_lookback')


def test_one_pass_all_thirty_books_use_warmup_without_capital_or_preperiod_trades():
    spec=window(source_spec=study_spec(cooldown_minutes=0,horizon_minutes=20));source=data(spec);events=[];reads=[]
    def once():
        for row in source:reads.append(row['due_at']);yield row
    summary=evaluate(once(),spec,events.append)
    assert len(reads)==len(source) and summary['logical_books']==30 and summary['physical_books']==27
    assert set(summary['cases'])==set(CASE_NAMES)
    assert all(datetime.fromisoformat(e.get('at',e.get('decision_at',spec.begins_at.isoformat())))>=spec.begins_at for e in events)
    assert baseline(summary)['counts']['buys']>0
    first=next(e for e in events if e['type']=='journal' and e['reason']=='simulated_buy' and 'baseline' in e['scenario_ids'] and e['selection_role']=='candidate')
    assert datetime.fromisoformat(first['at'])==spec.begins_at+timedelta(minutes=1,seconds=2)
    assert summary['coverage']['warmup_rounds']==8
    assert summary['coverage']['period_rounds']==len(source)-8
    assert not summary['coverage']['complete']
    for case in summary['cases'].values():
        assert len({book['formation_hash'] for book in case['books'].values()})==1
        for book in case['books'].values():
            assert book['summary']['maximum_held_and_reserved_slots']<=3
            assert book['summary']['attribution']['observation_start_at']>=spec.begins_at.isoformat()
    # Scenario clocks begin at the actual test boundary, never at warmup start.
    faults=[e for e in events if e['type']=='exit_deferred' and e.get('reason')=='scenario_liquidity_loss']
    assert faults and all(datetime.fromisoformat(e['at'])>=spec.begins_at+timedelta(hours=1) for e in faults)
    assert summary['analysis']['state']=='insufficient_evidence'


def test_entry_buffer_and_failed_sells_retain_real_units_without_boundary_cash():
    spec=window(source_spec=study_spec(cooldown_minutes=0,horizon_minutes=20))
    early=data(spec);late=list(shifted(spec.ends_at-timedelta(minutes=60),60))
    for row in late:
        for point in row['observations']:point['slot']+=100000
    events=[];summary=evaluate(early+late,spec,events.append)
    reservations=[e for e in events if e['type']=='entry_reserved']
    assert reservations and all(datetime.fromisoformat(e['at'])<spec.entry_cutoff for e in reservations)
    assert summary['buffered_decisions']>0
    assert all(datetime.fromisoformat(e['at'])<spec.ends_at for e in events if 'at' in e)
    stranded=summary['cases']['liquidity_loss']['books']['candidate']['summary']
    assert stranded['positions'] and stranded['terminal_stranded_mints']
    assert stranded['ending_cash_account']==stranded['ending_liquidation_nav_account']
    assert all(int(p['base_units'])>0 and int(p['rent_lamports'])>0 and datetime.fromisoformat(p['exit_target_at'])<spec.ends_at for p in stranded['positions'])
    assert not baseline(summary)['positions']
    assert summary['coverage']['missing_rounds']>0


def test_future_observations_do_not_change_earlier_decisions_postings_or_stress_clocks():
    spec=window();source=data(spec);events=[]
    evaluate(source,spec,events.append)
    future=spec.begins_at+timedelta(minutes=40);changed=copy.deepcopy(source)
    for row in changed:
        if datetime.fromisoformat(row['available_at'])>=future:
            row['marks']={'state':'unavailable'}
            for point in row['observations']:point['selected']=False
    other=[];evaluate(changed,spec,other.append)
    def before(rows):
        return [e for e in rows if datetime.fromisoformat(e.get('at',e.get('decision_at',future.isoformat())))<future]
    assert before(events)==before(other)


@pytest.mark.parametrize('fault',['past_end','early_warmup','duplicate_due','future_due','naive','off_minute'])
def test_unassigned_backdated_or_duplicate_clocks_are_rejected(fault):
    spec=window();source=data(spec,10)
    if fault=='past_end':source+=list(shifted(spec.ends_at,1))
    elif fault=='early_warmup':source=list(shifted(spec.warmup_start-timedelta(minutes=1),1))+source
    elif fault=='duplicate_due':source.insert(1,copy.deepcopy(source[0]))
    elif fault=='future_due':source[0]['due_at']=source[0]['available_at']
    elif fault=='naive':source[0]['available_at']=source[0]['available_at'].replace('+00:00','')
    else:source[0]['due_at']=(spec.warmup_start+timedelta(seconds=1)).isoformat()
    with pytest.raises(ValueError,match='window|chronological|Naive'):evaluate(source,spec,lambda _:None)


def empty_rows(spec,missing=None):
    start=spec.warmup_start;minutes=int((spec.ends_at-start).total_seconds()/60)
    for i in range(minutes):
        if i==missing:continue
        due=start+timedelta(minutes=i)
        yield {'due_at':due.isoformat(),'available_at':(due+timedelta(seconds=2)).isoformat(),
            'observations':[],'selected_pools':[],'candidate_count':0,'policy_version':'fixture',
            'marks':{'state':'valid','sol_usdc':'100'}}


def test_complete_three_day_zero_trade_history_is_a_valid_insufficient_result_and_one_missing_minute_is_not_complete():
    spec=window(source_spec=specification())
    summary=evaluate(empty_rows(spec),spec,lambda _:None)
    assert summary['coverage']['complete'] and summary['coverage']['period_rounds']==4320
    assert baseline(summary)['counts'].get('buys',0)==0 and baseline(summary)['modeled_net_pnl_account']=='0.000000'
    assert {'candidate_round_trips','candidate_mint_diversity','missing_counted_reference_study'}<=set(summary['insufficient_reasons'])
    hole=evaluate(empty_rows(spec,missing=200),spec,lambda _:None)
    assert not hole['coverage']['complete'] and hole['coverage']['missing_rounds']==1


def bundle(folder,spec,rows):
    folder.mkdir()
    rows=list(rows)
    write_json(folder/'spec.json',spec.model_dump(mode='json'))
    with (folder/'rounds.jsonl.gz').open('wb') as target,gzip.GzipFile(filename='',fileobj=target,mode='wb',mtime=0) as stream:
        for row in rows:stream.write(canonical(row)+b'\n')
    manifest={'schema_version':3,'scope':'assigned_chronological_period','source_hash':spec.source_hash,
        'evaluation_hash':spec.digest,'rounds_sha256':checksum(folder/'rounds.jsonl.gz'),'acceptance':{'integrity':'passed',
            'rounds':len(rows),'period_start':rows[0]['due_at'] if rows else None,'period_end':rows[-1]['due_at'] if rows else None}}
    import hashlib
    manifest['dataset_hash']=hashlib.sha256(canonical(manifest)).hexdigest()
    write_json(folder/'manifest.json',manifest)
    return manifest


def test_assigned_worker_is_reproducible_in_real_sandbox_and_report_cannot_promote_or_hide_gaps(tmp_path):
    spec=window();source=tmp_path/'input';manifest=bundle(source,spec,data(spec))
    first,second=tmp_path/'first',tmp_path/'second';first.mkdir();second.mkdir()
    report=run(source,first)
    child=subprocess.run(command(Path.cwd(),source,second,'peritus.engine.evaluation'),capture_output=True)
    assert child.returncode==0,child.stderr.decode()
    for name in ('report.json','acceptance.json','decisions.jsonl.gz'):assert (first/name).read_bytes()==(second/name).read_bytes()
    assert report['outcome']=='insufficient_evidence' and not report['qualification_eligible'] and report['execution_pnl'] is None
    for mutate in (lambda r:r.update(qualification_eligible=True),
                   lambda r:r['summary']['cases'].pop('half_depth'),
                   lambda r:r['summary']['coverage'].update(complete=True),
                   lambda r:r['summary']['cases']['baseline']['books']['candidate']['summary'].update(modeled_net_pnl_account='999'),
                   lambda r:r['summary']['cases']['baseline']['comparisons']['uniform_top_n'].update(budget_matched_net_excess_account='999')):
        changed=copy.deepcopy(report);mutate(changed)
        with pytest.raises(ValueError):validate_report(changed,spec,manifest)
    (source/'rounds.jsonl.gz').write_bytes(b'bad')
    with pytest.raises(ValueError,match='checksum'):run(source,second)


def test_no_period_observations_are_not_fabricated_as_zero_performance(tmp_path):
    spec=window();source=tmp_path/'input'
    bundle(source,spec,list(shifted(spec.warmup_start,3)))
    output=tmp_path/'output';output.mkdir();report=run(source,output)
    assert 'no_period_observations' in report['summary']['insufficient_reasons']
    assert baseline(report['summary']) is None and report['summary']['analysis'] is None


def test_stage_reuses_exact_existing_stress_policy_without_changing_study_identity():
    spec=window(source_spec=stability_spec(),candidate_role='shorter_lookback')
    policy=protocol(spec);original=plan(spec.source_spec)
    for field in ('cases','uniform_seed','freeze_seed','fee_rule','fault_after_minutes','stale_duration_minutes'):
        assert policy[field]==original[field]
    result=evaluate(data(spec),spec,lambda _:None)
    for case in result['cases'].values():
        assert case['books']['candidate']['config_hash']==reference_specs(spec.source_spec)['shorter_lookback'].digest
        assert set(case['books'])=={'candidate','simple_momentum','uniform_top_n'}


def test_period_opportunity_gates_follow_the_frozen_batch_policy():
    from peritus.engine.evaluation import evidence_reasons
    from peritus.research.policy import load_policy
    spec=window();summary=evaluate(data(spec),spec,lambda _:None)
    # Isolate the opportunity calculation from this deliberately short fixture.
    result=baseline(summary);result['counts']['round_trips']=150;result['distinct_closed_mints']=25
    assert 'candidate_round_trips' not in evidence_reasons(summary,spec)
    assert 'candidate_mint_diversity' not in evidence_reasons(summary,spec)
    stricter=EvaluationSpec.model_validate(spec.model_dump()|{'policy':load_policy().model_dump()|{
        'shadow_minimum_trades':200,'shadow_minimum_mints':30}})
    assert {'candidate_round_trips','candidate_mint_diversity'}<=set(evidence_reasons(summary,stricter))
    assert protocol(stricter)['research_policy_hash']!=protocol(spec)['research_policy_hash']


def test_unknown_unarchived_or_incompatible_native_provenance_never_looks_sufficient():
    from peritus.engine.evaluation import native_evidence_reasons
    valid={'acceptance':{'unverified_remote_artifacts':0,'quality_counts':{}},'admission_policies':['one'],'coverage_gaps':[]}
    assert native_evidence_reasons(valid)==[]
    assert native_evidence_reasons({'acceptance':{}})==['native_archive_verification','native_capture_policy','native_capture_quality']
    changed=copy.deepcopy(valid);changed['acceptance']['unverified_remote_artifacts']=1
    changed['acceptance']['quality_counts']['unusable_selected_states']=1
    changed['admission_policies'].append('another');changed['coverage_gaps']=[{'source':'pumpportal'}]
    assert set(native_evidence_reasons(changed))=={'native_archive_verification','native_capture_policy','native_capture_quality','native_coverage_gaps'}
