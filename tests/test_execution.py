import base64
import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import gzip
import json
from pathlib import Path
import random
import struct

import pytest

from peritus.data.execution import ExecutionDecoder, quote_inputs
from peritus.data.segments import Segments, register
from peritus.data.snapshots import decode_batches, policy_record
from peritus.data.solana import AMM, FEE_PROGRAM, Decoder, FEE_CONFIG
from peritus.db import make_pool
from peritus.engine.amm import (Fees, FeeTier, FeeSchedule, QuoteError, Reserves,
    buy_exact_base, buy_with_budget, sell_exact_base, U64_MAX)
from peritus.research.dataset import catalog, freeze


def schedule(fees=Fees(30, 20, 0), **changes):
    return FeeSchedule((FeeTier(0, fees),), 1_000_000, True, **changes)


def test_official_sdk_economic_examples_and_independent_rounding():
    # pump-swap-sdk 2.1.0 buy.spec.ts / sell.spec.ts, zero slippage.
    reserves = Reserves(1_000_000, 2_000_000)
    buy = buy_exact_base(reserves, schedule(), 10_000)
    assert (buy.curve_quote, buy.lp_fee, buy.protocol_fee, buy.user_quote) == (20203, 61, 41, 20305)
    sell = sell_exact_base(reserves, schedule(), 50_000)
    assert (sell.curve_quote, sell.lp_fee, sell.protocol_fee, sell.user_quote) == (95238, 286, 191, 94761)
    # Rounding a summed bps rate would charge one instead of three here.
    tiny = buy_exact_base(Reserves(1000, 1000), schedule(Fees(1, 1, 1)), 1)
    assert (tiny.curve_quote, tiny.lp_fee, tiny.protocol_fee, tiny.creator_fee, tiny.user_quote) == (2, 1, 1, 1, 5)


def test_updated_reserves_conserve_assets_charge_fees_and_serialize_impact():
    reserves = Reserves(1_000_000, 2_000_000, -1000, 600, 400)
    policy = schedule(Fees(30, 20, 10))
    first = buy_exact_base(reserves, policy, 100_000)
    assert first.after.quote - reserves.quote + first.protocol_fee + first.creator_fee == first.user_quote
    assert reserves.base - first.after.base == first.base_amount
    assert first.after.protocol_fees == 600 and first.after.creator_fees == 400
    second = buy_exact_base(first.after, policy, 100_000)
    assert second.user_quote > first.user_quote
    sell = sell_exact_base(first.after, policy, first.base_amount)
    assert sell.user_quote + sell.protocol_fee + sell.creator_fee == first.after.quote - sell.after.quote
    assert sell.after.base == reserves.base and sell.after.quote > reserves.quote
    assert sell.user_quote < first.user_quote
    assert reserves.quote == 2_000_000  # Pure quotes do not mutate their input.


def test_market_cap_tier_boundaries_override_and_no_creator_are_exact():
    tiers = (FeeTier(100, Fees(1, 2, 3)), FeeTier(200, Fees(4, 5, 6)))
    policy = FeeSchedule(tiers, 100, True)
    assert policy.resolve(Reserves(100, 99))[0] == Fees(1, 2, 3)
    assert policy.resolve(Reserves(100, 199))[1] == 100
    assert policy.resolve(Reserves(100, 200))[0] == Fees(4, 5, 6)
    # Fees use effective reserves and the pre-trade state; a second buy
    # must select again after the first trade moves market cap across a tier.
    reserves = Reserves(100, 200, -1)
    first = buy_exact_base(reserves, policy, 1)
    second = buy_exact_base(first.after, policy, 1)
    assert (first.tier_threshold, second.tier_threshold) == (100, 200)
    assert replace(policy, creator_override=12).resolve(reserves)[0] == Fees(1, 2, 12)
    assert replace(policy, creator_present=False, creator_override=12).resolve(reserves)[0] == Fees(1, 2, 0)


def test_signed_virtual_reserves_and_fee_buckets_limit_sellable_capital():
    policy = schedule()
    plain = Reserves(1_000_000, 1_000_000)
    assert sell_exact_base(replace(plain, virtual_quote=-500_000), policy, 10_000).user_quote < sell_exact_base(plain, policy, 10_000).user_quote
    # Official boost.spec.ts example: the vault can cover the outflow, but
    # the vault minus its already-accrued fee buckets cannot.
    boosted = replace(plain, virtual_quote=900_000)
    assert sell_exact_base(boosted, policy, 1_000_000).curve_quote == 950_000
    with pytest.raises(QuoteError, match='insufficient_real_quote'):
        sell_exact_base(replace(boosted, protocol_fees=100_000), policy, 1_000_000)
    # A fee sweep changes the physical vault and virtual reserve in opposite
    # directions; price and real spendable liquidity stay the same.
    accrued = replace(plain, virtual_quote=-100_000, protocol_fees=100_000)
    swept = Reserves(plain.base, 900_000)
    assert sell_exact_base(accrued, policy, 10_000).user_quote == sell_exact_base(swept, policy, 10_000).user_quote


def test_budget_buy_is_maximal_and_slippage_bounds_are_limits_not_extra_costs():
    reserves = Reserves(1_000_000, 2_000_000)
    policy = schedule(Fees(30, 20, 10))
    for budget in (6, 100, 20305, 1_000_000):
        result = buy_with_budget(reserves, policy, budget)
        assert result.user_quote <= budget
        assert buy_exact_base(reserves, policy, result.base_amount + 1).user_quote > budget
        assert buy_exact_base(reserves, policy, result.base_amount, maximum_quote=budget) == result
    with pytest.raises(QuoteError, match='budget_too_small'):
        buy_with_budget(reserves, policy, 1)
    with pytest.raises(QuoteError, match='maximum_quote_exceeded'):
        buy_exact_base(reserves, policy, 10_000, maximum_quote=1)
    with pytest.raises(QuoteError, match='minimum_quote_not_met'):
        sell_exact_base(reserves, policy, 10_000, minimum_quote=2_000_000)
    with pytest.raises(QuoteError, match='nonpositive_sell_output'):
        sell_exact_base(Reserves(1000, 1000), schedule(Fees(1, 1, 1)), 1)


@pytest.mark.parametrize('amount', [0, -1, True, 1.5, '10', U64_MAX + 1])
def test_raw_trade_amounts_reject_invalid_types_and_bounds(amount):
    with pytest.raises(QuoteError):
        buy_exact_base(Reserves(1000, 1000), schedule(), amount)
    with pytest.raises(QuoteError):
        sell_exact_base(Reserves(1000, 1000), schedule(), amount)


def test_disabled_directions_and_invalid_states_fail_closed():
    reserves = Reserves(1000, 1000)
    with pytest.raises(QuoteError, match='buy_disabled'):
        buy_with_budget(reserves, schedule(buy_enabled=False), 100)
    with pytest.raises(QuoteError, match='sell_disabled'):
        sell_exact_base(reserves, schedule(sell_enabled=False), 100)
    with pytest.raises(QuoteError, match='base_reserve_depleted'):
        buy_exact_base(reserves, schedule(), 1000)
    with pytest.raises(QuoteError):
        Fees(9999, 1, 0)
    with pytest.raises(QuoteError):
        FeeSchedule((FeeTier(2, Fees(1, 1, 1)), FeeTier(1, Fees(1, 1, 1))), 1, True)
    with pytest.raises(QuoteError):
        Reserves(1, 100, protocol_fees=101)
    with pytest.raises(QuoteError):
        Reserves(1, 100, virtual_quote=-100)
    with pytest.raises(QuoteError):
        buy_exact_base(Reserves(2, U64_MAX), schedule(), 1)
    with pytest.raises(QuoteError):
        sell_exact_base(Reserves(U64_MAX, 100), schedule(), 1)


def test_large_raw_units_and_many_round_trips_preserve_invariants():
    rng = random.Random(713)
    for _ in range(200):
        # Amounts above float's exact integer range exercise native token units.
        base = rng.randrange(2**53, 2**62)
        quote = rng.randrange(10**6, 10**12)
        reserves = Reserves(base, quote)
        policy = schedule(Fees(rng.randrange(100), rng.randrange(100), rng.randrange(100)))
        budget = rng.randrange(1000, 10**6)
        buy = buy_with_budget(reserves, policy, budget)
        assert buy.user_quote <= budget
        assert buy.after.base * buy.after.effective_quote >= base * quote
        sell = sell_exact_base(buy.after, policy, buy.base_amount)
        assert sell.after.base == base
        assert sell.user_quote <= buy.user_quote
        assert sell.after.quote >= quote
    # With no reserve room the budget search must not publish an overflowing
    # vault, even though the arithmetic cost alone fits in a u64 budget.
    with pytest.raises(QuoteError, match='budget_too_small'):
        buy_with_budget(Reserves(100, U64_MAX), schedule(Fees(0, 0, 0)), U64_MAX)


def account(data, owner):
    return {'owner': owner, 'executable': False, 'data': [base64.b64encode(data).decode(), 'base64']}


def global_account(flags=0, *, buyback=0, creator_configurable=False):
    # Independent Borsh fixture, including the reviewed append-only tail.
    prefix = bytes([149, 8, 156, 202, 160, 252, 176, 217])
    core = bytes(32) + struct.pack('<QQB', 30, 20, flags) + bytes(8 * 32) + struct.pack('<Q', 1)
    tail = bytes(3 * 32 + 1 + 7 * 32 + 1 + 8 * 32) + struct.pack('<Q', buyback)
    tail += bytes(32 + 1) + bytes([creator_configurable]) + struct.pack('<Q', 1000)
    return account(prefix + core + tail, AMM)


def fee_account(tiers=((0, 30, 20, 10), (10**15, 15, 5, 5))):
    prefix = bytes([143, 52, 146, 187, 219, 123, 76, 155])
    core = bytes([255]) + bytes(32) + struct.pack('<QQQ', 99, 99, 99) + struct.pack('<I', len(tiers))
    for threshold, lp, protocol, creator in tiers:
        core += threshold.to_bytes(16, 'little') + struct.pack('<QQQ', lp, protocol, creator)
    return account(prefix + core, FEE_PROGRAM)


@pytest.fixture
def evidence():
    return json.loads(Path('tests/fixtures/snapshot_accounts.json').read_text())


def program_response(evidence, **global_changes):
    slot = evidence['batches'][0]['response']['context']['slot']
    return {'context': {'slot': slot}, 'value': [global_account(**global_changes), fee_account()]}


def mutate_data(value, transform):
    result = copy.deepcopy(value)
    result['data'][0] = base64.b64encode(transform(bytearray(base64.b64decode(value['data'][0])))).decode()
    return result


def test_real_mainnet_fee_config_layout_and_appended_defaults():
    fixture = json.loads(Path('tests/fixtures/fee_config.json').read_text())
    assert fixture['address'] == FEE_CONFIG
    decoder = ExecutionDecoder()
    decoded = decoder.account(fixture['account'], decoder.fees, 'FeeConfig', 4)
    assert len(decoded['fee_tiers']) == len(decoded['stable_fee_tiers']) == 25
    assert decoded['fee_tiers'][0] == {'market_cap_lamports_threshold': 0,
        'fees': {'lp_fee_bps': 2, 'protocol_fee_bps': 93, 'creator_fee_bps': 30}}
    assert decoded['exotic_flat_fees'] == {'lp_fee_bps': 0, 'protocol_fee_bps': 0, 'creator_fee_bps': 0}


def test_fee_evidence_owners_discriminators_lengths_vectors_and_unknown_tail(evidence):
    decoder = ExecutionDecoder()
    response = program_response(evidence)
    valid = decoder.program_state(response)
    assert valid['state'] == 'supported' and len(valid['account_hashes']) == 2
    assert decoder.program_state(None)['reason'] == 'missing_program_state'
    absent = copy.deepcopy(response); absent['value'][1] = None
    assert decoder.program_state(absent)['reason'] == 'missing_fee_account'
    damaged = []
    for index in (0, 1):
        changed = copy.deepcopy(response); changed['value'][index]['owner'] = AMM if index else FEE_PROGRAM; damaged.append(changed)
        changed = copy.deepcopy(response); changed['value'][index]['executable'] = True; damaged.append(changed)
        changed = copy.deepcopy(response); changed['value'][index] = mutate_data(changed['value'][index], lambda b: b'\xff' + b[1:]); damaged.append(changed)
        changed = copy.deepcopy(response); changed['value'][index] = mutate_data(changed['value'][index], lambda b: b[:-1]); damaged.append(changed)
        changed = copy.deepcopy(response); changed['value'][index] = mutate_data(changed['value'][index], lambda b: b + b'\xff'); damaged.append(changed)
    # An empty/reordered schedule never falls back to the global/flat fees.
    for tiers in ((), ((1, 1, 1, 1), (0, 1, 1, 1)), ((0, 9999, 1, 0),)):
        damaged.append(response | {'value': [global_account(), fee_account(tiers)]})
    oversized = mutate_data(fee_account(), lambda b: b[:65] + struct.pack('<I', 129) + b[69:])
    damaged.append(response | {'value': [global_account(), oversized]})
    damaged.extend([program_response(evidence, flags=32), program_response(evidence, buyback=10001)])
    assert all(decoder.program_state(r)['state'] == 'unsupported' for r in damaged)
    padding = mutate_data(fee_account(), lambda b: b + bytes(100))
    assert decoder.program_state(response | {'value': [global_account(), padding]})['state'] == 'supported'
    buyback = decoder.program_state(program_response(evidence, buyback=2000))
    assert buyback['state'] == 'supported' and buyback['buyback_share_bps'] == 2000
    assert buyback['fee_tiers'] == valid['fee_tiers']


def test_pool_execution_review_slot_skew_modes_flags_and_legacy_input(evidence):
    decoder = ExecutionDecoder()
    state = decode_batches(evidence['markets'], evidence['batches'], Decoder(Path('config')), '2026-10-20T12:00:00+00:00')[0]
    accounts = {k: v for batch in evidence['batches'] for k, v in zip(batch['keys'], batch['response']['value'], strict=True)}
    program = decoder.program_state(program_response(evidence, flags=8))
    point = decoder.pool_state(state, accounts, program, True)
    assert point['state'] == 'supported' and not point['buy_enabled'] and point['sell_enabled']
    authenticated_pool = decoder.account(accounts[state['pool']], decoder.amm, 'Pool', 11)
    assert point['coin_creator'] == authenticated_pool['coin_creator']
    empty_creator = dict(accounts)
    empty_creator[state['pool']] = mutate_data(accounts[state['pool']], lambda b: b[:211] + bytes(32) + b[243:])
    assert decoder.pool_state(state, empty_creator, program, True)['coin_creator'] is None
    assert decoder.pool_state(state, accounts, program | {'slot': state['slot'] + 151}, True)['reason'] == 'fee_slot_skew'
    assert decoder.pool_state(state, accounts, program, False)['state'] == 'unsupported'
    with pytest.raises(QuoteError, match='unreviewed_execution_state'):
        quote_inputs({}, state)
    assert point['is_mayhem_mode'] and point['fee_basis_supply'] == str(10**15)
    # Pool offsets from the reviewed IDL: cashback=244, holder rewards=270.
    for offset in (244, 270):
        changed = dict(accounts)
        changed[state['pool']] = mutate_data(accounts[state['pool']], lambda b: b[:offset] + b'\x01' + b[offset + 1:])
        assert decoder.pool_state(state, changed, program, True)['state'] == 'unsupported'


def test_creator_override_requires_the_recorded_gate_and_buyback_is_not_added(evidence):
    decoder = ExecutionDecoder()
    state = decode_batches(evidence['markets'], evidence['batches'], Decoder(Path('config')), '2026-10-20T12:00:00+00:00')[2]
    accounts = {k: v for batch in evidence['batches'] for k, v in zip(batch['keys'], batch['response']['value'], strict=True)}
    accounts[state['pool']] = mutate_data(accounts[state['pool']], lambda b: b[:261] + struct.pack('<Q', 50) + b[269:])
    without_gate = decoder.program_state(program_response(evidence))
    with_gate = decoder.program_state(program_response(evidence, creator_configurable=True))
    original = decoder.pool_state(state, accounts, without_gate, True)
    override = decoder.pool_state(state, accounts, with_gate, True)
    assert original['fees_bps']['creator'] == 10 and original['creator_override'] is None
    assert override['fees_bps']['creator'] == 50 and override['creator_override'] == 50
    point = state | {'execution': override}
    first = quote_inputs({'execution_program': with_gate}, point)
    buyback = decoder.program_state(program_response(evidence, creator_configurable=True, buyback=2000))
    assert quote_inputs({'execution_program': buyback}, point) == first


@pytest.mark.asyncio
async def test_frozen_audit_retains_fee_provenance_and_replays_quotes(settings, tmp_path, evidence):
    now = datetime(2026, 10, 20, 12, tzinfo=timezone.utc)
    decoder = Decoder(Path('config'))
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
        segment = Segments(settings.data_dir, source='helius_snapshot'); segment.append(payload, now)
        await register(pool, settings.data_dir, segment.seal(), decoder)
        records, gaps = await catalog(pool, 24, now + timedelta(minutes=5))
    frozen = freeze(settings.data_dir, records, gaps, tmp_path/'frozen', decoder, 'a'*64)
    assert frozen['schema_version'] == 2
    assert frozen['acceptance']['execution_quote_review']['observation_counts'] == {'supported': 3}
    assert frozen['acceptance']['execution_ready'] is False
    with gzip.open(tmp_path/'frozen/rounds.jsonl.gz', 'rt') as stream:
        row = json.loads(next(stream))
    assert row['execution_program']['raw_sha256'] == records[0]['raw']['sha256']
    point = row['observations'][0]
    assert point['execution']['coin_creator'] is not None
    reserves, policy = quote_inputs(row, point)
    buy = buy_with_budget(reserves, policy, 1_000_000)
    sell = sell_exact_base(buy.after, policy, buy.base_amount)
    assert sell.user_quote < buy.user_quote
    # Changed membership cannot erase a held position's exit quote.
    point['selected'] = False
    assert quote_inputs(row, point) == (reserves, policy)
    repeated = freeze(settings.data_dir, records, gaps, tmp_path/'repeated', decoder, 'a'*64,
        maximum_bytes=frozen['rounds_uncompressed_bytes'])
    assert repeated['dataset_hash'] == frozen['dataset_hash']
    with pytest.raises(ValueError, match='exceeds the bounded input allowance'):
        freeze(settings.data_dir, records, gaps, tmp_path/'over-budget', decoder, 'a'*64,
            maximum_bytes=frozen['rounds_uncompressed_bytes']-1)
    with pytest.raises(ValueError, match='Invalid bounded input allowance'):
        freeze(settings.data_dir, records, gaps, tmp_path/'unbounded', decoder, 'a'*64,
            maximum_bytes=2**64)
