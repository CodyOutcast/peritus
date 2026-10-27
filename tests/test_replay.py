from collections import Counter
import copy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import gzip
import hashlib
import json
from pathlib import Path
import subprocess

import pytest
from pydantic import ValidationError

from peritus.engine.ledger import Ledger
from peritus.engine.replay import evaluate, run, Conversion, Book
from peritus.engine.screen import index_round
from peritus.research.files import canonical, checksum, write_json
from peritus.research.run import validate_report
from peritus.research.sandbox import command
from peritus.research.spec import ReplaySpec

START = datetime(2026, 10, 20, 12, tzinfo=timezone.utc)
DEFAULT = json.loads(Path('tests/fixtures/legacy_momentum_replay.json').read_text())


def specification(**changes):
    return ReplaySpec(**(DEFAULT | {'feature': 'momentum', 'minimum_names': 5, 'lookback_minutes': 2,
        'warmup_minutes': 3, 'minimum_age_minutes': 0, 'horizon_minutes': 5, 'minimum_round_trips': 1} | changes))


def rounds(minutes=80, names=8, growing=True):
    result = []
    for minute in range(minutes):
        now = START+timedelta(minutes=minute, seconds=2)
        points = []
        for i in range(names):
            base = 10**12
            quote = 50*10**9+minute*(i+1)*10**7 if growing else 50*10**9
            points.append({'mint': f'm{i:02}', 'pool': f'p{i:02}', 'selected': True, 'valid': True,
                'controls_reviewed': True, 'slot': minute+1, 'available_at': now.isoformat(),
                'base_reserve': str(base), 'quote_reserve': str(quote), 'virtual_quote_reserve': '0',
                'spot_quote': str(Decimal(quote)/base/1000),
                'graduated_at': (START-timedelta(hours=1, minutes=i)).isoformat(),
                'execution': {'state': 'supported', 'reason': None, 'protocol_fees': '0', 'creator_fees': '0',
                    'mint_supply': str(10**15), 'fee_basis_supply': str(10**15),
                    'creator_present': True, 'creator_override': None}})
        result.append({'due_at': (START+timedelta(minutes=minute)).isoformat(), 'available_at': now.isoformat(),
            'observations': points, 'selected_pools': [p['pool'] for p in points], 'candidate_count': names,
            'policy_version': 'fixture-policy', 'marks': {'state': 'valid', 'sol_usdc': '100'},
            'execution_program': {'state': 'supported', 'disable_flags': 0,
                'fee_tiers': [{'threshold': 0, 'lp': 20, 'protocol': 5, 'creator': 5}]}})
    return result


def simulate(data=None, spec=None):
    events = []
    result = evaluate(data if data is not None else rounds(), spec or specification(), events.append)
    return result, events


def journals(events, reason):
    return [e for e in events if e['type'] == 'journal' and e['reason'] == reason]


def test_one_global_book_reserves_cash_and_slots_and_serializes_orders():
    summary, events = simulate(rounds(minutes=30), specification(cooldown_minutes=0))
    assert summary['counts']['buys'] >= 3 and summary['counts']['round_trips'] >= 3
    assert summary['maximum_held_and_reserved_slots'] == 3
    nav = [e for e in events if e['type'] == 'nav']
    assert all(e['held']+e['reserved_slots'] <= 3 for e in nav)
    assert all(0 <= e['reserved_units'] <= e['cash_units'] for e in nav)
    actions = journals(events, 'simulated_buy')+journals(events, 'simulated_sell')
    assert max(Counter(e['at'] for e in actions).values()) == 1
    first = journals(events, 'simulated_buy')[0]
    assert first['mint'] == 'm07'  # Rank priority survives the serial queue.
    assert first['at'] == (START+timedelta(minutes=6, seconds=2)).isoformat()
    first_sell = journals(events, 'simulated_sell')[0]
    assert first_sell['mint'] == first['mint']
    assert first_sell['at'] == (START+timedelta(minutes=12, seconds=2)).isoformat()
    assert all(Decimal(s['cost_units']) <= DEFAULT['position_budget_units'] for s in journals(events, 'simulated_buy'))


def test_asset_journal_balances_rent_is_locked_and_cash_profit_reconciles():
    summary, events = simulate(rounds(minutes=30, growing=False))
    balances = Counter()
    for event in events:
        if event['type'] != 'journal':
            continue
        totals = Counter()
        for posting in event['postings']:
            units = int(posting['units'])
            totals[posting['asset']] += units
            balances[(posting['asset'], posting['account'])] += units
        assert all(value == 0 for value in totals.values())
        assert all(value >= 0 for (_, account), value in balances.items()
                   if account.startswith(('wallet:', 'rent:', 'inventory:')))
        assert balances[('SOL', 'wallet:operating')] == 0
    assert not summary['positions']
    assert all(value == 0 for (_, account), value in balances.items() if account.startswith(('rent:', 'inventory:')))
    assert Decimal(summary['modeled_net_pnl_account']) < 0
    assert Decimal(summary['ending_cash_account'])-Decimal(summary['initial_cash_account']) == Decimal(summary['closed_round_trip_net_account'])
    assert any(int(e['locked_rent_lamports']) > 0 for e in events if e['type'] == 'nav')
    before = dict(balances)
    ledger = Ledger()
    with pytest.raises(ValueError, match='overdraft'):
        ledger.post(START, 'invalid', [('SOL', 'wallet:operating', 'expense:network', 1)], lambda _: None)
    assert not ledger.balances and before == dict(balances)


def test_missing_sell_evidence_retains_inventory_rent_cap_and_zero_risk_value():
    data = rounds(minutes=45)
    for row in data[10:]:
        row['observations'] = [p for p in row['observations'] if p['mint'] != 'm07']
    summary, events = simulate(data, specification(cooldown_minutes=0))
    lost = next(p for p in summary['positions'] if p['mint'] == 'm07')
    assert lost['state'] == 'overdue_inventory' and int(lost['base_units']) > 0
    assert lost['rent_lamports'] == str(DEFAULT['account_rent_lamports'])
    assert summary['terminal_stranded_mints'] == ['m07']
    assert summary['counts']['exit_unavailable_missing_pool_observation'] > 0
    assert summary['maximum_held_and_reserved_slots'] <= 3
    assert summary['counts']['round_trips'] > 0  # Fair retries permit other exits.
    final = next(e for e in events if e['type'] == 'final_book')
    assert next(p for p in final['ledger'] if p['account'] == 'inventory:m07')['units'] == lost['base_units']


def test_future_changes_do_not_change_earlier_decisions_cash_or_postings():
    data = rounds()
    _, original = simulate(data)
    changed = copy.deepcopy(data)
    for row in changed[40:]:
        row['marks'] = {'state': 'unavailable'}
        for point in row['observations']:
            point['selected'] = False
            point['execution']['state'] = 'unsupported'
    _, alternate = simulate(changed)
    boundary = (START+timedelta(minutes=40)).isoformat()
    assert [e for e in original if e.get('at', boundary) < boundary] == [e for e in alternate if e.get('at', boundary) < boundary]


def test_universe_removal_schedules_delayed_reduction_without_erasing_inventory():
    data = rounds(minutes=20)
    for row in data[8:]:
        row['observations'][-1]['selected'] = False
    summary, events = simulate(data, specification(horizon_minutes=15))
    sell = next(e for e in journals(events, 'simulated_sell') if e['mint'] == 'm07')
    assert sell['exit_reason'] == 'universe_reduction'
    assert sell['at'] == (START+timedelta(minutes=9, seconds=2)).isoformat()
    assert all(p['mint'] != 'm07' for p in summary['positions'])


def test_reranking_does_not_reset_holding_clocks_or_force_rank_exits():
    data = rounds(minutes=18)
    for row in data[10:]:
        for point in row['observations'][:5]:
            point['spot_quote'] = '2'
    summary, events = simulate(data, specification(horizon_minutes=15))
    assert len(summary['positions']) == 3 and not journals(events, 'simulated_sell')
    assert all(p['state'] == 'right_censored' for p in summary['positions'])
    for position in summary['positions']:
        assert datetime.fromisoformat(position['planned_exit_at'])-datetime.fromisoformat(position['opened_at']) == timedelta(minutes=15)


def test_missing_rounds_expire_entries_and_cannot_fill_at_a_later_favorable_state():
    data = rounds(minutes=14)
    summary, events = simulate(data[:6]+data[11:])
    assert not journals(events, 'simulated_buy')
    assert summary['counts']['entry_timeout'] == 3
    assert summary['ending_cash_account'] == summary['initial_cash_account']


def test_own_reserve_deltas_survive_unchanged_banks_and_later_snapshots():
    from peritus.engine.amm import buy_with_budget
    data = rounds(growing=False)
    book = Book(specification(), lambda _: None)
    row = index_round(data[0])
    before, fees = book.market(row, 'm00', 'p00')
    buy = buy_with_budget(before, fees, 100000000)
    book.apply_quote('p00', before, buy)
    assert book.market(row, 'm00', 'p00')[0] == buy.after
    assert book.market(index_round(data[1]), 'm00', 'p00')[0] == buy.after
    # Accrued fee capital stays unavailable when only executable depth halves.
    point = data[2]['observations'][0]
    point['quote_reserve'] = str(50*10**9)
    point['virtual_quote_reserve'] = str(-5*10**9)
    point['execution']['protocol_fees'] = str(5*10**9)
    half = Book(specification(depth_bps=5000), lambda _: None)
    reduced, _ = half.market(index_round(data[2]), 'm00', 'p00')
    assert reduced.real_quote == reduced.effective_quote == 22500000000
    assert reduced.protocol_fees == 5000000000


def test_disabled_or_unsupported_sells_and_currency_gaps_do_not_create_cash():
    for issue in ('sell_flag', 'controls', 'mark', 'empty_vault', 'old_bank'):
        data = rounds(minutes=25)
        for row in data[10:]:
            if issue == 'sell_flag':
                row['execution_program']['disable_flags'] = 16
            elif issue == 'mark':
                row['marks'] = {'state': 'unavailable'}
            else:
                for point in row['observations']:
                    if issue == 'controls':
                        point['controls_reviewed'] = False
                    elif issue == 'empty_vault':
                        point['quote_reserve'] = '0'
                    else:
                        point['slot'] = 1
        summary, events = simulate(data)
        assert not journals(events, 'simulated_sell'), issue
        assert len(summary['positions']) == 3 and len(summary['terminal_stranded_mints']) == 3
        assert summary['ending_cash_account'] == summary['ending_liquidation_nav_account']


def test_landed_failures_charge_fees_do_not_create_tokens_and_expire_reservations():
    data = rounds(minutes=20)
    summary, events = simulate(data, specification(rejection_bps=10000))
    failed = journals(events, 'landed_buy_rejected')
    assert failed and not journals(events, 'simulated_buy') and not summary['positions']
    assert summary['counts']['entry_timeout'] > 0
    assert Decimal(summary['ending_cash_account']) < Decimal(summary['initial_cash_account'])
    assert all(p['asset'] in ('SOL', 'USDC') for e in failed for p in e['postings'])
    again, repeated = simulate(data, specification(rejection_bps=10000))
    assert again == summary and repeated == events


def test_known_rejection_pattern_is_repeatable_and_depth_stress_preserves_inventory_accounting():
    stressed, events = simulate(rounds(growing=False), specification(cooldown_minutes=0, depth_bps=5000, rejection_bps=2000))
    assert stressed['counts'].get('landed_buy_rejected', 0)+stressed['counts'].get('landed_sell_rejected', 0) > 0
    assert stressed['maximum_held_and_reserved_slots'] <= 3
    # Rejections can avoid losing trades, so stressed total P&L is not
    # necessarily lower. Every modeled landed rejection must still pay fees.
    failures = journals(events, 'landed_buy_rejected')+journals(events, 'landed_sell_rejected')
    assert journals(events, 'landed_sell_rejected')
    assert all(any(p['account'] == 'expense:network' and int(p['units']) > 0 for p in e['postings']) for e in failures)
    assert simulate(rounds(growing=False), specification(cooldown_minutes=0, depth_bps=5000, rejection_bps=2000)) == (stressed, events)


def test_conversion_uses_exact_decimal_units_and_spreads_in_both_directions():
    conversion = Conversion({'marks': {'state': 'valid', 'sol_usdc': '123.456789123456789'}}, 30)
    assert conversion.sell(10**9) == 123086418
    assert conversion.buy(10**9) == 123827160
    for budget in (1, 25_000000, 1000_000000):
        quantity = conversion.budget(budget)
        assert conversion.buy(quantity) <= budget
        assert conversion.buy(quantity+1) > budget
        assert conversion.sell(quantity) <= budget


def test_replay_schema_rejects_capital_authority_invalid_budgets_and_unsupported_policy():
    for changes in ({'development_only': False}, {'authorized_capital': 1}, {'direction': 'short'},
                    {'position_budget_units': 500_000000}, {'initial_cash_units': True},
                    {'initial_cash_units': 100.5}, {'network_fee_lamports': 0}, {'depth_bps': 0},
                    {'kind': 'holdout'}, {'cost_model': 'free_instant_fills'}):
        with pytest.raises(ValidationError):
            specification(**changes)


def bundle(source):
    source.mkdir()
    spec = specification()
    write_json(source/'spec.json', spec.model_dump())
    with (source/'rounds.jsonl.gz').open('wb') as target, gzip.GzipFile(filename='', fileobj=target, mode='wb', mtime=0) as stream:
        for row in rounds():
            stream.write(canonical(row)+b'\n')
    manifest = {'schema_version': 2, 'scope': 'development_observed_cohort',
        'rounds_sha256': checksum(source/'rounds.jsonl.gz'), 'source_hash': 'a'*64,
        'acceptance': {'integrity': 'passed', 'capture_seven_day_gate': False, 'execution_ready': False}}
    manifest['dataset_hash'] = hashlib.sha256(canonical(manifest)).hexdigest()
    write_json(source/'manifest.json', manifest)
    return spec, manifest


def test_frozen_replay_is_identical_in_the_real_sandbox_and_cannot_qualify(tmp_path):
    source = tmp_path/'input'
    spec, manifest = bundle(source)
    first, second = tmp_path/'first', tmp_path/'second'
    first.mkdir(); second.mkdir()
    report = run(source, first)
    result = subprocess.run(command(Path.cwd(), source, second, 'peritus.engine.replay'), capture_output=True)
    assert result.returncode == 0, result.stderr.decode()
    for name in ('report.json', 'acceptance.json', 'decisions.jsonl.gz'):
        assert (first/name).read_bytes() == (second/name).read_bytes()
    assert report['outcome'] == 'insufficient_evidence' and report['qualification_eligible'] is False
    assert report['execution_pnl'] is None and report['trading_authorized'] is False
    validate_report(report, spec, manifest, 'a'*64, 'portfolio_replay')
    for change in ({'qualification_eligible': True}, {'execution_pnl': 1}, {'kind': 'factor_screen'}):
        with pytest.raises(ValueError):
            validate_report(report | change, spec, manifest, 'a'*64, 'portfolio_replay')
    (source/'rounds.jsonl.gz').write_bytes(b'corrupt')
    with pytest.raises(ValueError, match='checksum'):
        run(source, second)


@pytest.mark.asyncio
@pytest.mark.parametrize('kind,protocol,expected_trials,source_drift',[('portfolio_replay',None,1,False),
    ('portfolio_replay',None,1,True),('replay_study','matched_replay_stress_v1',3,False),
    ('replay_study','matched_replay_stability_v2',5,False)])
async def test_registered_replay_publishes_once_and_remains_research_only(settings, tmp_path, kind, protocol, expected_trials, source_drift, monkeypatch):
    from peritus.data.segments import Segments, register
    from peritus.data.snapshots import decode_batches, policy_record
    from peritus.data.solana import Decoder
    from peritus.db import make_pool
    from peritus.research.registry import library
    from peritus.research.run import replay, study, stability
    from test_execution import program_response
    if source_drift:
        import importlib
        from test_frozen_source import project_copy
        project=project_copy(tmp_path/'runtime')
        (project/'.venv').symlink_to(Path.cwd()/'.venv',target_is_directory=True)
        settings=settings.model_copy(update={'config_file':project/'config/application.toml'})
        trusted=importlib.import_module('peritus.research.run');original_bundle=trusted.source_bundle
        runtime_file=project/'src/peritus/engine/replay.py';original_source=runtime_file.read_bytes()
        def drift_after_freeze(project,path):
            identity=original_bundle(project,path)
            runtime_file.write_bytes(original_source+b"\nraise RuntimeError('Changed checkout must not execute')\n")
            return identity
        monkeypatch.setattr(trusted,'source_bundle',drift_after_freeze)
    # Isolated fixtures use /tmp, which may be a small tmpfs. The production
    # 10-GiB collector/research admission floor is unchanged.
    policy = copy.deepcopy(settings.policy)
    policy['collection']['local_disk_floor_bytes'] = 1024**2
    settings = settings.model_copy(update={'policy': policy})
    evidence = json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())
    decoder = Decoder(Path('config'))
    now = START
    states = decode_batches(evidence['markets'], evidence['batches'], decoder, now.isoformat())
    candidates = [{k: s.get(k) for k in ('pool','mint','quote_mint','valid','error','available_at','base_reserve','quote_reserve')} |
        {'graduated_at': m['graduated_at']} for s, m in zip(states, evidence['markets'], strict=True)]
    payload = {'due_at': now.isoformat(), 'decided_at': now.isoformat(),
        'policy': policy_record(settings) | {'name': 'sol-physical-quote-depth-v1'},
        'markets': evidence['markets'], 'batches': evidence['batches'], 'marks_body': evidence['marks_body'],
        'candidates': candidates, 'program_state': program_response(evidence)}
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            for market in evidence['markets']:
                await conn.execute('''INSERT INTO market(mint,source,first_seen,last_seen,verification_state,
                    verified_graduation_at,verified_slot,pool,quote_mint) VALUES(%s,'fixture',%s,%s,'verified',%s,1,%s,%s)''',
                    (market['mint'], now, now, market['graduated_at'], market['pool'], market['quote_mint']))
            await conn.execute("INSERT INTO service_status(name,state,summary) VALUES('snapshot_collector','observing','fixture')")
        segment = Segments(settings.data_dir, source='helius_snapshot'); segment.append(payload, now)
        await register(pool, settings.data_dir, segment.seal(), decoder)
    # This one-round fixture is an explicit short diagnostic. Current default
    # 14-day runs correctly wait for a complete development interval.
    coordinator = stability if protocol=='matched_replay_stability_v2' else (study if kind=='replay_study' else replay)
    if kind=='replay_study':
        import importlib
        trusted=importlib.import_module('peritus.research.run')
        async def failed_compute(*args,**kwargs):raise RuntimeError('Fixture interrupted worker')
        with monkeypatch.context() as patch:
            patch.setattr(trusted,'compute',failed_compute)
            with pytest.raises(RuntimeError,match='interrupted worker'):await coordinator(settings,hours=1)
        async with make_pool(settings.database_dsn) as pool:
            async with pool.connection() as conn:
                assert (await (await conn.execute('SELECT count(*) AS n FROM strategy_trial')).fetchone())['n']==expected_trials
                assert (await (await conn.execute('SELECT state FROM research_run')).fetchone())['state']=='technical_failure'
                assert (await (await conn.execute('SELECT count(*) AS n FROM research_artifact')).fetchone())['n']==0
    result = await coordinator(settings,hours=1)
    if source_drift:runtime_file.write_bytes(original_source)
    repeated = await coordinator(settings,hours=1)
    assert result['outcome'] == 'insufficient_evidence' and repeated['deduplicated']
    assert result['run_id'] == repeated['run_id']
    if kind=='portfolio_replay' and not source_drift:
        # A cosmetic configuration and invented family story reuse the original
        # input/source result, with its original config hash and timestamps.
        from peritus.research.registry import load_idea
        from peritus.research.spec import ReplaySpec
        original_spec=ReplaySpec.model_validate_json((settings.config_file.parent/'research/momentum_replay.json').read_text())
        alias_spec=tmp_path/'alias-spec.json'
        alias_spec.write_text(original_spec.model_copy(update={'name':'cosmetic_alias',
            'mechanism':'Different words do not create another frozen numerical experiment.'}).model_dump_json())
        alias_idea=tmp_path/'alias-idea.json'
        alias_idea.write_text(load_idea(settings.config_file.parent).model_copy(update={'mechanism_key':'claimed new family for identical math'}).model_dump_json())
        import importlib
        trusted=importlib.import_module('peritus.research.run')
        async def forbidden_compute(*args,**kwargs):raise AssertionError('Canonical duplicate recomputed')
        with monkeypatch.context() as patch:
            patch.setattr(trusted,'compute',forbidden_compute)
            reused=await coordinator(settings,hours=1,spec_file=alias_spec,idea_file=alias_idea)
        assert reused['deduplicated'] and reused['run_id']==result['run_id']
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            run_row = await (await conn.execute('SELECT * FROM research_run')).fetchone()
            artifacts = await (await conn.execute('SELECT * FROM research_artifact')).fetchall()
            trials = await (await conn.execute('SELECT * FROM strategy_trial')).fetchall()
            variants = await library(conn)
    assert run_row['kind'] == kind and run_row['state'] == 'completed'
    assert len(artifacts) == 7 and len(trials) == expected_trials
    assert all(v['eligibility']=='research_only' and str(v['latest_run'])==result['run_id'] for v in variants)
    if kind=='replay_study':
        assert {v['evidence_role'] for v in variants}==({'candidate','simple_momentum','uniform_top_n'}|
            ({'shorter_lookback','longer_lookback'} if expected_trials==5 else set()))
        await study_reference_guards(settings,run_row)
    for artifact in artifacts:
        path = settings.data_dir/artifact['relative_path']
        assert checksum(path) == artifact['sha256'] and path.stat().st_size == artifact['byte_size']


async def study_reference_guards(settings,run_row):
    import psycopg
    from peritus.db import make_pool
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            refs=await (await conn.execute('SELECT * FROM research_run_reference')).fetchall()
            assert len(refs)==(4 if run_row['config']['study_version']=='matched_replay_stability_v2' else 2)
        for sql in ("UPDATE research_run_reference SET role='uniform_top_n'",'DELETE FROM research_run_reference',
                    'TRUNCATE research_run_reference'):
            with pytest.raises(psycopg.errors.RaiseException,match='append-only'):
                async with pool.connection() as conn:await conn.execute(sql)
        with pytest.raises(psycopg.errors.RaiseException,match='precede'):
            async with pool.connection() as conn:
                await conn.execute('INSERT INTO research_run_reference VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',
                    (refs[0]['run_id'],refs[0]['role'],refs[0]['variant_id']))
        # An otherwise valid run cannot complete without all registered references.
        import uuid
        from psycopg.types.json import Jsonb
        identity=uuid.uuid4()
        async with pool.connection() as conn:
            await conn.execute("""INSERT INTO research_run(id,identity_hash,kind,state,search_family,config_hash,source_hash,
                dataset_hash,relative_path,config,variant_id,batch_id) VALUES(%s,%s,'replay_study','running',%s,%s,%s,%s,%s,%s,%s,%s)""",
                (identity,'e'*64,run_row['search_family'],run_row['config_hash'],run_row['source_hash'],run_row['dataset_hash'],
                 'research/runs/'+str(identity),Jsonb(run_row['config']),run_row['variant_id'],run_row['batch_id']))
        with pytest.raises(psycopg.errors.RaiseException,match='requires all'):
            async with pool.connection() as conn:
                await conn.execute("UPDATE research_run SET state='completed' WHERE id=%s",(identity,))
        if run_row['config']['study_version']=='matched_replay_stability_v2':
            async with pool.connection() as conn:
                for ref in refs:
                    if ref['role'] in ('simple_momentum','uniform_top_n'):
                        await conn.execute('INSERT INTO research_run_reference VALUES(%s,%s,%s)',
                            (identity,ref['role'],ref['variant_id']))
            with pytest.raises(psycopg.errors.RaiseException,match='requires all'):
                async with pool.connection() as conn:
                    await conn.execute("UPDATE research_run SET state='completed' WHERE id=%s",(identity,))
        with pytest.raises(psycopg.errors.RaiseException,match='does not match'):
            async with pool.connection() as conn:
                await conn.execute("INSERT INTO research_run_reference VALUES(%s,'simple_momentum',%s)",
                    (identity,run_row['variant_id']))
        async with pool.connection() as conn:
            await conn.execute("UPDATE research_run SET state='technical_failure' WHERE id=%s",(identity,))
