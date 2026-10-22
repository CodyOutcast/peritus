"""Economic, causal and policy-boundary regressions for the SOL research path."""
import copy
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import json
import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from peritus.engine.allocation import allocate,normalized_weights
from peritus.engine.analytics import validate_attribution
from peritus.engine.replay import Book,evaluate
from peritus.engine.screen import index_round
from peritus.engine.study import evaluate as study_evaluate
from peritus.research.gates import assess,choose_configuration,forward_shadow_window
from peritus.research.metrics import TradeStatistics
from peritus.research.policy import load_policy
from peritus.research.selection import Candidate,choose,eligible
from peritus.research.spec import ReplaySpec,StudySpec
from test_replay import rounds,START


def spec(**changes):
    raw=json.loads(Path('config/research/momentum_replay.json').read_text())
    return ReplaySpec.model_validate(raw|{'feature':'momentum','minimum_names':5,'lookback_minutes':2,
        'warmup_minutes':3,'minimum_age_minutes':0,'horizon_minutes':5}|changes)


def decision(n=5):
    return {'decision_at':START.isoformat(),'status':'formed','reason':None,'feature_available_at':START.isoformat(),
        'cohort':[{'mint':f'm{i:02}','pool':f'p{i:02}','selected':True,'score':n-i,'log_momentum':n-i} for i in range(n)]}


def test_rank_weights_share_one_twenty_percent_budget_and_round_down():
    points=decision()['cohort'];weights=normalized_weights(points,'linear_rank')
    assert weights[0]>weights[1]>weights[2]>weights[3]>weights[4]
    assert allocate(points,'linear_rank',1500)==[500,400,300,200,100]
    assert sum(allocate(points,'linear_rank',1001))<=1001
    assert allocate([{'score':-1},{'score':0}],'positive_score',100)==[0,0]
    with pytest.raises(ValueError):normalized_weights([{'score':float('nan')}],'positive_score')


def test_pending_buys_share_total_cap_and_repeated_rankings_cannot_open_new_budgets():
    book=Book(spec(top_n=5),lambda _:None);book.start(START);book.decide(decision())
    expected=allocate(decision()['cohort'],'linear_rank',2_000_000_000)
    assert [e.remaining for e in book.entries.values()]==expected
    assert book.reserved<=book.spec.initial_cash_units//5
    book.decide(decision())
    assert len(book.entries)==5 and book.reserved==sum(expected)


def test_native_sol_cashflows_have_no_conversion_or_usdc_and_reconcile_to_lamports():
    events=[];summary=evaluate(rounds(minutes=45),spec(),events.append)
    assert summary['account_currency']=='SOL' and summary['account_unit_scale']==10**9
    assert summary['counts']['round_trips']>0
    assert summary['costs_account']['conversion_units']=='0.000000000'
    for event in events:
        if event['type']!='journal':continue
        assert all(p['asset']!='USDC' and 'conversion' not in p['account'] for p in event['postings'])
        assert sum(int(p['units']) for p in event['postings'] if p['asset']=='SOL')==0
    validate_attribution(summary,spec().observation_max_age_seconds)
    assert Decimal(summary['ending_cash_account'])-Decimal(summary['initial_cash_account'])==Decimal(summary['closed_round_trip_net_account'])
    assert summary['trade_statistics']['n']==summary['counts']['round_trips']


def test_sol_strategy_is_invariant_to_usd_prices_or_missing_usd_marks():
    original=rounds(minutes=45);changed=copy.deepcopy(original)
    for i,row in enumerate(changed):
        row['marks']={'state':'missing'} if i%2 else {'state':'valid','sol_usdc':str(1+i*10)}
    a=[];b=[]
    left=evaluate(original,spec(),a.append);right=evaluate(changed,spec(),b.append)
    assert left==right and a==b


def test_five_unsellable_positions_keep_cost_basis_and_do_not_free_another_twenty_percent():
    source=rounds(minutes=45,names=8)
    for row in source[10:]:row['observations']=[]
    events=[];summary=evaluate(source,spec(top_n=5,cooldown_minutes=0),events.append)
    assert summary['positions'] and summary['terminal_stranded_mints']
    final=next(e for e in events if e['type']=='final_book')
    assert any(p['account'].startswith('inventory:') and int(p['units'])>0 for p in final['ledger'])
    assert summary['maximum_allocation_used_units']<=2_000_000_000


def test_exact_forty_percent_drawdown_latches_entries_and_cancels_pending_risk():
    book=Book(spec(top_n=5),lambda _:None);book.start(START);book.decide(decision())
    book.ledger.post(START,'fixture_loss',[('SOL','wallet:cash','external:loss',4_000_000_000)],lambda _:None)
    book.value(index_round(rounds(minutes=1)[0]))
    assert book.drawdown_bps==4000 and book.entry_pause and not book.entries
    book.decide(decision());assert not book.entries


def test_sqn_is_the_sample_std_net_trade_return_score_and_zero_variance_is_unavailable():
    stats=TradeStatistics()
    for i,net in enumerate([1,2,3]):stats.add(net,100,START+timedelta(days=i),f'm{i}')
    out=stats.summary()
    assert out['sqn']==pytest.approx(2*math.sqrt(3))
    assert out['positive_trade_day_fraction']==1
    constant=TradeStatistics()
    for i in range(3):constant.add(1,100,START,f'm{i}')
    assert constant.summary()['sqn'] is None


def evidence(**changes):
    return {'account_currency':'SOL','modeled_net_pnl_account':'0.1','maximum_drawdown_bps':3999,
        'positions':[],'terminal_stranded_mints':[],
        'trade_statistics':{'n':100,'mints':20,'sqn':3.,'utc_trade_days':14,'positive_trade_day_fraction':.8}}|changes


def test_numeric_gates_use_stage_thresholds_and_strict_drawdown_without_authorizing_funding():
    policy=load_policy()
    passed=assess(evidence(),'development',policy,coverage_complete=True)
    assert passed['outcome']=='passed' and not passed['trading_authorized']
    assert assess(evidence(maximum_drawdown_bps=4000),'development',policy,coverage_complete=True)['outcome']=='rejected'
    s=evidence();s['trade_statistics']|={'n':50,'mints':10,'sqn':3/math.sqrt(2)}
    assert assess(s,'validation',policy,coverage_complete=True)['outcome']=='passed'
    s['trade_statistics']['n']=49
    assert assess(s,'validation',policy,coverage_complete=True)['outcome']=='insufficient_evidence'
    s['trade_statistics']|={'n':20,'mints':10,'sqn':None,'utc_trade_days':3}
    assert assess(s,'shadow',policy,coverage_complete=True)['outcome']=='insufficient_evidence'
    assert assess(s,'shadow',policy,coverage_complete=True,execution_accepted=True,operational_ok=True)['outcome']=='passed'
    assert assess(evidence(modeled_net_pnl_account='0'),'shadow',policy,coverage_complete=True,execution_accepted=True,operational_ok=True)['outcome']=='rejected'


def test_parameter_selection_rejects_a_single_sharp_optimum_and_retains_trial_identity():
    policy=load_policy();gate=assess(evidence(config_hash='a'*64),'development',policy,coverage_complete=True)
    sharp={'config_hash':'a'*64,'sqn':4,'neighbor_sqns':[1,1],'gate':gate|{'sqn':4}}
    broad={'config_hash':'b'*64,'sqn':3.2,'neighbor_sqns':[3,2.9],'gate':gate|{'config_hash':'b'*64,'sqn':3.2}}
    assert choose_configuration([sharp,broad],policy)=='b'*64
    with pytest.raises(ValueError):choose_configuration([broad,broad],policy)


def candidate(identity='a',score=3,net=.05):
    return Candidate(identity,True,START,START,'a'*64,'b'*64,50,10,net,net/4,.1,.4,.001,
                     sqn_7d=score,positive_trade_day_fraction=.8,account_currency='SOL')


def test_weekly_ranking_prefers_sqn_and_requires_margin_cost_headroom_and_freshness():
    policy=load_policy();a=candidate();b=candidate('b',4,.08)
    assert choose([a,b],'a',START,policy)['candidate']=='b'
    assert choose([a,replace(b,sqn_7d=3.1)],'a',START,policy)['action']=='keep'
    assert choose([replace(a,maximum_drawdown=.4),b],'a',START,policy)['action']=='stop_entries'
    assert not eligible(replace(b,sqn_7d=float('nan')),START,policy)
    assert not eligible(replace(b,account_currency='USDC'),START,policy)
    assert choose([a,replace(b,switching_cost_return=.03)],'a',START,policy)['action']=='keep'


def test_post_calibration_shadow_is_three_wholly_future_days_without_reusing_fixed_reservations():
    end=datetime(2026,11,1,tzinfo=timezone.utc);freeze=end+timedelta(minutes=15)
    window=forward_shadow_window(end,freeze)
    assert window['begins_at']==end+timedelta(days=1)
    assert window['ends_at']-window['begins_at']==timedelta(days=3)
    assert window['begins_at']>freeze and not window['reserved']


def test_native_sol_stress_books_share_accounting_and_include_sqn():
    raw=spec().model_dump()|{'kind':'replay_study','study_version':'matched_replay_stress_v1','selection_role':'candidate'}
    result=study_evaluate(rounds(minutes=75),StudySpec.model_validate(raw),lambda _:None)
    assert result['account_currency']=='SOL'
    for case in result['cases'].values():
        for book in case['books'].values():
            assert book['summary']['account_currency']=='SOL'
            validate_attribution(book['summary'],spec().observation_max_age_seconds)
            assert 'trade_statistics' in book['summary']


def test_cycle_never_confuses_native_simulation_with_accepted_quote_shadow():
    from peritus.research.workflow import CyclePlan
    policy=load_policy();gate=assess(evidence(),'development',policy,coverage_complete=True)
    validation=assess(evidence(),'validation',policy,coverage_complete=True)
    plan=CyclePlan(batch_start=START.date(),policy=policy)
    assert plan.request(gate)['action']=='request_frozen_validation'
    begin=plan.development_end+timedelta(days=4)
    plan=CyclePlan(batch_start=START.date(),policy=policy,validation_begins_at=begin,
        validation_frozen_at=begin-timedelta(hours=12))
    validation=validation|{'evidence_begins_at':begin.isoformat(),'evidence_ends_at':plan.validation_end.isoformat()}
    assert plan.request(gate,validation)['action']=='calibrate_on_21_days'
    frozen=plan.model_copy(update={'finalist_hash':'a'*64,'finalist_frozen_at':plan.validation_end+timedelta(minutes=5)})
    request=frozen.request(gate,validation)
    assert request['action']=='request_combined_forward_shadow' and not request['reserved']
    shadow=assess(evidence(config_hash='a'*64),'shadow',policy,coverage_complete=True,
        execution_accepted=True,operational_ok=True,evidence_begins_at=frozen.shadow['begins_at'].isoformat(),
        evidence_ends_at=frozen.shadow['ends_at'].isoformat())
    assert frozen.request(gate,validation,shadow)['action']=='propose_small_canary'
    with pytest.raises(ValueError):frozen.request(gate,validation,shadow|{'config_hash':'b'*64})


def test_legacy_report_presentation_preserves_currency_and_microsecond_units():
    from peritus.engine.money import current_report
    original={'modeled_net_pnl_usdc':'1.123456','deployed_entry_notional_micro_usdc_microseconds':'123'}
    result=current_report(original)
    assert result['account_currency']=='USDC' and result['modeled_net_pnl_account']=='1.123456'
    assert result['deployed_entry_notional_units_microseconds']=='123'
    assert original['modeled_net_pnl_usdc']=='1.123456'


@pytest.mark.asyncio
async def test_native_finalist_reservation_uses_actual_future_dates_and_keeps_disclosure_guards(settings):
    import uuid
    from psycopg.types.json import Jsonb
    from peritus.db import make_pool
    from peritus.research.registry import register_idea,load_idea
    from peritus.research.policy import split_plan
    from peritus.research.finalists import commit,disclose
    from peritus.research.evaluate import load_commitment
    from test_finalists import evidence
    import psycopg
    now=datetime.now(timezone.utc);policy=load_policy();batch_id=uuid.uuid4()
    plan=split_plan(now.date()-timedelta(days=21),policy)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            idea=await register_idea(conn,load_idea(Path('config')))
            # Model the batch created 21 days earlier; do not alter an existing
            # immutable calendar or apply any production migrations.
            await conn.execute('''INSERT INTO research_batch(id,idea_id,starts_at,development_end,validation_end,holdout_end,policy_hash,policy)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s)''',(batch_id,idea,plan['starts_at'],plan['development_end'],
                plan['validation_end'],plan['holdout_end'],policy.digest,Jsonb(policy.model_dump())))
            facts=await evidence(conn,settings,spec=spec(),now=now)
        async with pool.connection() as conn:
            reservation=await commit(conn,settings.data_dir,batch_id,facts['variant_id'],facts['run_id'])
        async with pool.connection() as conn:
            row,period=await load_commitment(conn,uuid.UUID(reservation['id']),'holdout')
            assert row['begins_at']>now and row['begins_at']>=plan['validation_end']
            assert row['begins_at']!=plan['validation_end']
            assert row['ends_at']-row['begins_at']==timedelta(days=3)
            assert period.begins_at==row['begins_at'] and period.ends_at==row['ends_at']
            assert period.finalist_frozen_at==row['committed_at']
        with pytest.raises(psycopg.errors.RaiseException,match='reserved'):
            async with pool.connection() as conn:
                await disclose(conn,row['begins_at'],row['ends_at'])


def test_drawdown_uses_exact_fraction_instead_of_triggering_on_rounded_display_bps():
    book=Book(spec(),lambda _:None);book.start(START)
    book.ledger.post(START,'fixture_loss',[('SOL','wallet:cash','external:loss',3_999_999_999)],lambda _:None)
    book.value(index_round(rounds(minutes=1)[0]))
    assert book.drawdown_bps==4000 and not book.entry_pause
    out=evidence(maximum_drawdown_bps=4000,maximum_drawdown_fraction={'loss_units':3_999_999_999,'peak_units':10_000_000_000})
    assert 'maximum_drawdown' not in assess(out,'development',load_policy(),coverage_complete=True)['failed_reasons']


def test_parent_rejects_fabricated_sqn_or_trade_counts():
    source=[];summary=evaluate(rounds(minutes=45),spec(),source.append)
    for update in ({'sqn':999},{'n':999},{'positive_trade_day_fraction':1}):
        changed=copy.deepcopy(summary);changed['trade_statistics'].update(update)
        with pytest.raises(ValueError):validate_attribution(changed,spec().observation_max_age_seconds)


@pytest.mark.asyncio
async def test_fixed_development_export_stops_at_its_registered_end(settings):
    import uuid
    from peritus.db import make_pool
    from peritus.research.dataset import catalog
    start=START;end=start+timedelta(days=14)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for due in (start,end-timedelta(minutes=1),end+timedelta(minutes=1)):
                identity=uuid.uuid4();received=due+timedelta(seconds=2)
                await conn.execute('''INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,first_received,last_received)
                    VALUES(%s,'helius_snapshot',%s,%s,1,1,%s,%s)''',(identity,str(identity),'a'*64,received,received))
                await conn.execute('''INSERT INTO snapshot_round(id,decided_at,policy_version,due_at,selected_pools,candidate_count,refreshed_count)
                    VALUES(%s,%s,%s,%s,'{}',0,0)''',(identity,received,'p'*64,due))
            await conn.execute("INSERT INTO coverage_gap(source,started_at,reason) VALUES('fixture',%s,'after window')",(end+timedelta(minutes=1),))
        rows,gaps=await catalog(pool,336,now=end+timedelta(days=1),period_start=start,period_end=end)
        assert [row['due_at'] for row in rows]==[start,end-timedelta(minutes=1)]
        assert gaps==[]
        async with pool.connection() as conn:
            disclosure=await (await conn.execute('SELECT begins_at,ends_at FROM research_disclosure')).fetchone()
            assert disclosure['begins_at']==start and disclosure['ends_at']==end
        with pytest.raises(ValueError,match='window'):
            await catalog(pool,336,now=end,period_start=start,period_end=end)


def test_native_configuration_rejects_ambiguous_old_cash_units_and_increased_limits():
    native=spec().model_dump();native['initial_cash_micros']=native.pop('initial_cash_units')
    with pytest.raises(ValidationError,match='lamport'):ReplaySpec.model_validate(native)
    for update in ({'token_allocation_bps':2001},{'maximum_drawdown_bps':4001},{'conversion_spread_bps':1}):
        with pytest.raises(ValidationError):spec(**update)
