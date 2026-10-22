import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from peritus.engine.analytics import (Attribution, POLICY, concentration, circular_indices,
    identity, micros, money, sensitivity, study_analysis, validate_attribution)
from peritus.engine.replay import evaluate
from test_replay import rounds, specification


@pytest.mark.parametrize('mode',['ordinary','stranded','all_rejected'])
def test_attribution_independently_reconciles_all_cashflows_rejections_rent_and_terminal_recovery(mode):
    source=rounds(minutes=65)
    for minute,row in enumerate(source):
        for i,p in enumerate(row['observations']):
            p['execution']['coin_creator']=None if i%3==0 else 'creator-'+str(i%2)
            if minute>=20:p['execution']['coin_creator']='later-creator'
            if mode=='all_rejected':p['execution']['coin_creator']=None
        if mode=='stranded' and minute>=12:row['observations']=row['observations'][:-1]
    spec=specification(horizon_minutes=15,cooldown_minutes=0,rejection_bps=10000 if mode=='all_rejected' else 2000)
    events=[];summary=evaluate(source,spec,events.append)
    validate_attribution(summary,spec.observation_max_age_seconds)
    orders={};expected={}
    for e in events:
        if e['type']=='journal' and 'order_id' in e:
            orders.setdefault(e['order_id'],(e['mint'],e.get('coin_creator')))
            key=orders[e['order_id']]
            expected[key]=expected.get(key,0)+sum(int(p['units']) for p in e['postings']
                if p['asset']=='USDC' and p['account']=='wallet:cash')
    last=next(e for e in reversed(events) if e['type']=='nav')
    for p in last['position_values_units']:
        key=orders[p['order_id']];expected[key]=expected.get(key,0)+p['recoverable_units']
    exposure={};open_entries={}
    for e in events:
        if e['type']=='journal' and e['reason']=='simulated_buy':open_entries[e['order_id']]=e
        if e['type']=='journal' and e['reason']=='simulated_sell':
            entry=open_entries.pop(e['order_id'])
            elapsed=datetime.fromisoformat(e['at'])-datetime.fromisoformat(entry['at'])
            key=orders[e['order_id']]
            exposure[key]=exposure.get(key,0)+entry['entry_notional_units']*((elapsed.days*86400+elapsed.seconds)*10**6+elapsed.microseconds)
    for order,entry in open_entries.items():
        elapsed=datetime.fromisoformat(last['at'])-datetime.fromisoformat(entry['at'])
        key=orders[order]
        exposure[key]=exposure.get(key,0)+entry['entry_notional_units']*((elapsed.days*86400+elapsed.seconds)*10**6+elapsed.microseconds)
    for field,index in [('by_mint',0),('by_pool_coin_creator',1)]:
        actual={r['identity']:micros(r['net_contribution_account']) for r in summary['attribution'][field]['contributors']}
        wanted={}
        for key,value in expected.items():wanted[key[index]]=wanted.get(key[index],0)+value
        assert actual==wanted
        wanted_time={name:sum(value for key,value in exposure.items() if key[index]==name) for name in actual}
        assert {r['identity']:int(r['entry_notional_units_microseconds'])
            for r in summary['attribution'][field]['contributors']}==wanted_time
    assert sum(expected.values())==micros(summary['modeled_net_pnl_account'])
    assert summary['attribution']['creator_identity_complete'] is False
    if mode=='all_rejected':
        assert summary['counts']['landed_buy_rejected']>0 and not summary['positions']
        assert summary['attribution']['unknown_creator_buys']==0
        assert micros(summary['attribution']['unknown_creator_cashflow_account'])<0
    if mode=='stranded':
        assert 'm07' in summary['terminal_stranded_mints']
        p=next(p for p in summary['attribution']['by_mint']['contributors'] if p['identity']=='m07')
        assert p['terminal_recovery_account']=='0.000000' and micros(p['net_contribution_account'])<0


def test_entry_creator_is_frozen_without_future_backfill_and_missing_identity_stays_unknown():
    source=rounds(minutes=20)
    for minute,row in enumerate(source):
        for p in row['observations']:
            p['execution']['coin_creator']='new-creator' if minute>=12 else None
    result=evaluate(source,specification(horizon_minutes=15),lambda _:None)
    creators=result['attribution']['by_pool_coin_creator']['contributors']
    assert [r['identity'] for r in creators]==[None]
    assert sum(r['buys'] for r in creators)==3
    assert result['attribution']['unknown_creator_buys']==3


def test_a_mislabeled_nonfinite_currency_mark_is_not_complete_capture():
    source=rounds(minutes=3)
    source[1]['marks']['sol_usdc']='NaN'
    events=[]
    evaluate(source,specification(),events.append)
    samples=[e for e in events if e['type']=='nav']
    assert samples[1]['currency_mark_state']=='invalid_currency_mark'


def test_concentration_and_sensitivity_do_not_hide_losses_or_improve_results_by_dropping_losers():
    rows=[{'identity':'a','net_units':1000,'notional_time':10},
        {'identity':'b','net_units':-999,'notional_time':30},
        {'identity':'c','net_units':500,'notional_time':0}]
    measures=concentration(rows)
    assert measures['positive_profit']['largest_share_bps']==6666
    assert measures['absolute_pnl']['largest_share_bps']==1000*10000//2499
    assert measures['entry_notional_time']['hhi_bps']==6250
    removed=sensitivity(rows,501)
    assert removed['1']['remaining_book_pnl_account']=='-0.000499'
    assert removed['3']['removed_identities']==['a','c']
    assert removed['3']['remaining_book_pnl_account']=='-0.000999'
    losses=[{'identity':None,'net_units':-100,'notional_time':0}]
    assert concentration(losses)['positive_profit']['hhi_bps'] is None
    assert sensitivity(losses,-100)['1']['removed_identities']==[]


def nav(at,value=1000000,state='valid'):
    return {'type':'nav','at':at.isoformat(),'liquidation_nav_units':value,
        'sampling_due_at':at.replace(second=0,microsecond=0).isoformat(),
        'position_values_units':[],'currency_mark_state':state}


def test_daily_boundaries_keep_real_clocks_and_reject_gaps_missing_midnights_and_stale_marks():
    begin=datetime(2026,10,1,tzinfo=timezone.utc)
    recorder=Attribution(120)
    # The first partial day is deliberately not an uncertainty block.
    for minute in range(12*60,3*24*60+1):
        at=begin+timedelta(minutes=minute,seconds=2)
        if 2*24*60+10<=minute<2*24*60+20:continue
        recorder.observe(nav(at,1000000+minute))
    assert [r['utc_date'] for r in recorder.days]==['2026-10-02','2026-10-03']
    assert [r['capture_complete'] for r in recorder.days]==[True,False]
    assert all(r['start_at'].endswith('00:00:02+00:00') for r in recorder.days)
    assert recorder.days[0]['change_account']=='0.001440'
    stale=Attribution(120)
    for minute in range(24*60+1):
        stale.observe(nav(begin+timedelta(minutes=minute),state='unavailable' if minute==100 else 'valid'))
    assert stale.days[0]['capture_complete'] is False
    missed=Attribution(120)
    for minute in range(24*60+1):
        if minute!=100:missed.observe(nav(begin+timedelta(minutes=minute)))
    # Even a single absent round is a gap, despite two-minute quote freshness.
    assert missed.days[0]['capture_complete'] is False


def cases_with_days(n=20):
    begin=datetime(2026,10,1,tzinfo=timezone.utc)
    books={}
    for role,offset in [('candidate',20),('simple_momentum',10),('uniform_top_n',-10)]:
        days=[{'utc_date':(begin+timedelta(days=i)).date().isoformat(),
            'start_at':(begin+timedelta(days=i,seconds=2)).isoformat(),
            'end_at':(begin+timedelta(days=i+1,seconds=2)).isoformat(),
            'change_account':money((i%5-2)*100000+offset*1000000),'capture_complete':True} for i in range(n)]
        books[role]={'summary':{'attribution':{'boundary_days':days,'boundary_max_age_seconds':120,
            'observation_start_at':(begin+timedelta(seconds=2)).isoformat(),
            'observation_end_at':(begin+timedelta(days=n,seconds=2)).isoformat()}}}
    return {'baseline':{'books':books}}


def test_circular_blocks_preserve_adjacent_days_and_use_the_same_draw_for_all_endpoints():
    assert json.loads(Path('config/research/analysis_review.json').read_text())['policy']==POLICY
    indices=[circular_indices(20,i) for i in range(20)]
    for row in indices:
        assert len(row)==20 and all(row[j+1]==(row[j]+1)%20 for j in range(0,20,2))
    assert indices==[circular_indices(20,i) for i in range(20)]
    # Same common day shocks cancel, independently resampling books would not.
    result=study_analysis(cases_with_days())
    assert result['state']=='available_approximation'
    assert result['policy_hash']==identity(POLICY) and result['policy']['family_size']==30
    assert result['estimates']['simple_momentum']['adjusted_interval_account']==['10.000000','10.000000']
    assert result['estimates']['uniform_top_n']['adjusted_interval_account']==['30.000000','30.000000']
    assert result['estimates']['cash']['adjusted_interval_account'][0]<'20.000000'
    result['policy']['block_days']=100
    assert POLICY['block_days']==2


@pytest.mark.parametrize('fault',['short','gap','missing_day','mismatched_clock','unmatched_days'])
def test_sparse_or_bad_boundary_evidence_never_gets_numeric_uncertainty_bounds(fault):
    cases=cases_with_days(3 if fault=='short' else 20)
    books=cases['baseline']['books']
    if fault=='gap':books['candidate']['summary']['attribution']['boundary_days'][3]['capture_complete']=False
    if fault=='missing_day':
        for book in books.values():book['summary']['attribution']['boundary_days'].pop(0)
    if fault=='mismatched_clock':books['simple_momentum']['summary']['attribution']['boundary_days'][4]['end_at']='2026-10-06T00:00:03+00:00'
    if fault=='unmatched_days':books['uniform_top_n']['summary']['attribution']['boundary_days'].pop()
    result=study_analysis(cases)
    assert result['state']=='insufficient_evidence' and result['insufficient_reasons']
    assert all(e['adjusted_interval_account'] is None for e in result['estimates'].values())


def test_validator_rejects_changed_contributions_sensitivity_daily_nav_and_creator_coverage():
    spec=specification();summary=evaluate(rounds(minutes=25),spec,lambda _:None)
    mutations=[lambda r:r['attribution']['by_mint']['contributors'][0].update(net_contribution_account='999.000000'),
        lambda r:r['attribution']['by_mint']['remove_top_positive_contributors']['1'].update(remaining_book_pnl_account='0.000000'),
        lambda r:r['daily'][0].update(change_account='999.000000'),
        lambda r:r['attribution'].update(creator_identity_complete=True)]
    for mutate in mutations:
        changed=copy.deepcopy(summary);mutate(changed)
        with pytest.raises(ValueError):validate_attribution(changed,spec.observation_max_age_seconds)
