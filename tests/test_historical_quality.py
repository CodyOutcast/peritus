"""Synthetic quality mechanics only; no financial or provider evidence."""
import copy
from datetime import datetime,timedelta,timezone

import pytest

from peritus.research.historical_quality import attach,validate,capture_gate
from peritus.research.gates import development_coverage
from peritus.research.policy import load_policy
from peritus.engine.evaluation import native_evidence_reasons

BEGIN=datetime(2026,11,6,tzinfo=timezone.utc)


def packet(stage,seconds=864,warmup=0):
    end=BEGIN+timedelta(days=14 if stage=='development' else 7)
    start=BEGIN-timedelta(minutes=warmup)
    periods=[dict(begins_at=BEGIN.isoformat(),ends_at=end.isoformat())]
    n=int((end-start).total_seconds()/60)
    a=dict(integrity='passed',rounds=n,expected_rounds=n,missing_rounds=0,observations=n,
        unverified_remote_artifacts=0,quality_counts={},native_sol_seven_day_gate=False,
        capture_seven_day_gate=False,period_start=start.isoformat(),period_end=(end-timedelta(minutes=1)).isoformat())
    if stage=='development':a.update(evidence_windows=periods,observed_hours=336,unresolved_gap_count=1)
    m=dict(acceptance=a,admission_policies=['original'],coverage_gaps=[dict(source='pumpportal',pool=None,
        started_at=(BEGIN+timedelta(hours=1)).isoformat(),ended_at=(BEGIN+timedelta(hours=1,seconds=seconds)).isoformat())])
    return m,periods


@pytest.mark.parametrize('stage',['development','validation'])
@pytest.mark.parametrize('seconds,passed',[(0,True),(864,True),(865,False)])
def test_both_stages_apply_identical_daily_threshold(stage,seconds,passed):
    m,w=packet(stage,seconds);before=copy.deepcopy(m)
    attach(m,stage,w);validate(m)
    assert m['acceptance']['historical_quality']['passed'] is passed
    assert capture_gate(m,'SOL') is passed
    assert m['coverage_gaps']==before['coverage_gaps']
    assert m['acceptance']['native_sol_seven_day_gate'] is False
    if stage=='development':assert development_coverage(m['acceptance'],load_policy()) is passed
    else:assert ('discovery_loss_exceeds_one_percent' in native_evidence_reasons(m,'SOL')) is not passed
    assert capture_gate(m,'USDC') is False


@pytest.mark.parametrize('stage',['development','validation'])
@pytest.mark.parametrize('change',[{'source':'unknown'},{'pool':'pool'},{'ended_at':None},{'ended_at':'invalid'},
    {'ended_at':BEGIN.isoformat()}])
def test_open_unknown_pool_and_reversed_gaps_still_block(stage,change):
    m,w=packet(stage);m['coverage_gaps'][0].update(change);attach(m,stage,w)
    assert not capture_gate(m,'SOL')
    assert 'unsupported_or_open_gap' in m['acceptance']['historical_quality']['reasons']


@pytest.mark.parametrize('stage',['development','validation'])
@pytest.mark.parametrize('field,value',[('missing_rounds',1),('integrity','failed'),('unverified_remote_artifacts',1),
    ('observations',0),('rounds',1),('expected_rounds',1),('quality_counts',{'unobserved_selected_states':1}),
    ('quality_counts',{'unusable_selected_states':1}),('quality_counts',{'unreviewed_selected_states':1})])
def test_native_quality_archive_and_minute_arithmetic_remain_required(stage,field,value):
    m,w=packet(stage);m['acceptance'][field]=value;attach(m,stage,w)
    assert not capture_gate(m,'SOL')


@pytest.mark.parametrize('stage',['development','validation'])
def test_union_is_per_day_and_never_averaged_or_double_charged(stage):
    m,w=packet(stage);m['coverage_gaps']*=2;attach(m,stage,w)
    assert capture_gate(m,'SOL') and m['acceptance']['historical_quality']['daily_discovery_gap_seconds']['2026-11-06']==864
    gap=copy.deepcopy(m['coverage_gaps'][0])
    gap['started_at']=(BEGIN+timedelta(days=1,hours=1)).isoformat()
    gap['ended_at']=(BEGIN+timedelta(days=1,hours=1,seconds=865)).isoformat()
    m['coverage_gaps'].append(gap);attach(m,stage,w)
    assert not capture_gate(m,'SOL')


def test_receipt_tampering_and_segmented_data_do_not_create_acceptance():
    m,w=packet('development');attach(m,'development',w)
    m['acceptance']['historical_quality']['daily_discovery_gap_seconds']['2026-11-06']=0
    with pytest.raises(ValueError,match='receipt changed'):validate(m)
    m,w=packet('development');w.append(w[0])
    with pytest.raises(ValueError):attach(m,'development',w)


def test_original_packets_and_live_shadow_keep_original_rules():
    m,w=packet('development');before=copy.deepcopy(m)
    validate(m)
    assert m==before and not capture_gate(m,'SOL')
    assert not development_coverage(m['acceptance'],load_policy())
    assert 'native_coverage_gaps' in native_evidence_reasons(m,'SOL')
    with pytest.raises(ValueError,match='stage rejected'):attach(m,'holdout',w)


def test_oos_warmup_requires_real_minutes_but_does_not_count_outside_packet_outage():
    m,w=packet('validation',warmup=65)
    m['coverage_gaps'].append(dict(source='pumpportal',pool=None,
        started_at=(BEGIN-timedelta(hours=2)).isoformat(),ended_at=(BEGIN-timedelta(minutes=60)).isoformat()))
    attach(m,'validation',w)
    assert capture_gate(m,'SOL')
    assert m['acceptance']['historical_quality']['daily_discovery_gap_seconds']['2026-11-05']==300
    m['acceptance']['rounds']-=1;attach(m,'validation',w)
    assert not capture_gate(m,'SOL')


def test_database_handoff_accepts_the_same_threshold_and_refuses_incomplete_receipts(settings):
    import psycopg
    from psycopg.types.json import Jsonb
    m,w=packet('development');attach(m,'development',w);a=m['acceptance']
    begin=BEGIN;end=BEGIN+timedelta(days=14)
    with psycopg.connect(settings.database_dsn) as c:
        assert c.info.dbname=='peritus_test'
        def accepted(v):
            return c.execute('SELECT research_historical_development_quality_valid(%s,%s,%s)',(Jsonb(v),begin,end)).fetchone()[0]
        assert accepted(a)
        for field,value in [('missing_rounds',1),('rounds',20159),('unverified_remote_artifacts',1),
            ('quality_counts',{'unreviewed_selected_states':1})]:
            assert not accepted(a|{field:value})
        for change in ({'version':'unknown'},{'passed':False},{'stage':'validation'},{'trading_authorized':True},
            {'daily_discovery_gap_seconds':{}},
            {'daily_discovery_gap_seconds':a['historical_quality']['daily_discovery_gap_seconds']|{'2026-11-06':865}},
            {'daily_discovery_gap_seconds':a['historical_quality']['daily_discovery_gap_seconds']|{'2026-11-06':'864'}}):
            # An invalid new receipt cannot fall back to a true legacy flag.
            bad=a|{'native_sol_seven_day_gate':True,'historical_quality':a['historical_quality']|change}
            assert not accepted(bad)
        assert accepted({'native_sol_seven_day_gate':True})
        assert not accepted({'native_sol_seven_day_gate':False})
        assert not c.execute("SELECT has_function_privilege('peritus_agent','research_historical_development_quality_valid(jsonb,timestamptz,timestamptz)','EXECUTE')").fetchone()[0]
