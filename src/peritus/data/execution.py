"""Review retained account bytes for the deliberately bounded research quote model.

Missing/unsupported fee evidence never becomes a guessed fixed fee. This review
is independent of capture admission and cannot certify execution readiness.
"""
from dataclasses import asdict
import hashlib
import json
from pathlib import Path

from solders.pubkey import Pubkey

from peritus.data.solana import AMM, SOL, FEE_PROGRAM, GLOBAL_CONFIG, FEE_CONFIG, account_bytes
from peritus.engine.amm import Fees, FeeTier, FeeSchedule, QuoteError, Reserves


class LayoutError(ValueError):
    pass


class Reader:
    def __init__(self, data, schema):
        if len(data) > 16384:
            raise LayoutError('oversized_account')
        self.data = data
        self.offset = 0
        self.types = {entry['name']: entry['type']['fields'] for entry in schema['types']}

    def take(self, size):
        end = self.offset + size
        if end > len(self.data):
            raise LayoutError('truncated_account')
        result = self.data[self.offset:end]
        self.offset = end
        return result

    def value(self, kind):
        if isinstance(kind, dict):
            if 'defined' in kind:
                return self.struct(kind['defined']['name'])
            if 'array' in kind:
                item, size = kind['array']
                return [self.value(item) for _ in range(size)]
            if 'vec' in kind:
                size = int.from_bytes(self.take(4), 'little')
                if size > 128:
                    raise LayoutError('oversized_fee_tiers')
                return [self.value(kind['vec']) for _ in range(size)]
            raise LayoutError('unsupported_schema')
        sizes = {'u8': 1, 'u16': 2, 'u64': 8, 'u128': 16, 'i128': 16, 'bool': 1, 'pubkey': 32}
        raw = self.take(sizes[kind])
        if kind == 'pubkey':
            return str(Pubkey.from_bytes(raw))
        if kind == 'bool':
            if raw[0] not in (0, 1):
                raise LayoutError('invalid_boolean')
            return bool(raw[0])
        return int.from_bytes(raw, 'little', signed=kind.startswith('i'))

    def default(self, kind):
        if isinstance(kind, dict):
            if 'vec' in kind:
                return []
            if 'array' in kind:
                return [self.default(kind['array'][0]) for _ in range(kind['array'][1])]
            return {f['name']: self.default(f['type']) for f in self.types[kind['defined']['name']]}
        if kind == 'bool':
            return False
        return str(Pubkey.default()) if kind == 'pubkey' else 0

    def struct(self, name, minimum_fields=None):
        result = {}
        for index, field in enumerate(self.types[name]):
            absent = self.offset == len(self.data) and minimum_fields is not None and index >= minimum_fields
            result[field['name']] = self.default(field['type']) if absent else self.value(field['type'])
        return result


def rates(value):
    return Fees(value['lp_fee_bps'], value['protocol_fee_bps'], value['creator_fee_bps'])


class ExecutionDecoder:
    def __init__(self, config=None, *, amm=None):
        config = Path(config) if config else Path(__file__).resolve().parents[3] / 'config'
        self.amm = amm or json.loads((config / 'idl/pump_amm.json').read_text())
        self.fees = json.loads((config / 'idl/pump_fees.json').read_text())
        self.review = json.loads((config / 'execution_review.json').read_text())
        if self.amm['address'] != AMM or self.fees['address'] != FEE_PROGRAM:
            raise LayoutError('unexpected_program_identity')
        self.version = hashlib.sha256(
            json.dumps([self.amm, self.fees, self.review], sort_keys=True).encode()
            + Path(__file__).read_bytes()
            + (Path(__file__).parents[1] / 'engine/amm.py').read_bytes()).hexdigest()

    def account(self, account, schema, name, minimum_fields):
        data = account_bytes(account, schema['address'])
        discriminator = next(a['discriminator'] for a in schema['accounts'] if a['name'] == name)
        if data[:8] != bytes(discriminator):
            raise LayoutError('wrong_discriminator')
        reader = Reader(data[8:], schema)
        result = reader.struct(name, minimum_fields)
        # Allocated zero padding is harmless. A new nonzero layout needs review.
        if any(reader.data[reader.offset:]):
            raise LayoutError('unknown_account_tail')
        return result

    def program_state(self, response):
        result = {'state': 'unavailable', 'reason': 'missing_program_state', 'review_version': self.version}
        if not response:
            return result
        try:
            slot = response['context']['slot']
            if type(slot) is not int or slot <= 0:
                raise LayoutError('invalid_fee_slot')
            values = response['value']
            if len(values) != 2:
                raise LayoutError('unexpected_fee_account_count')
            result['slot'] = slot
            if any(value is None for value in values):
                return result | {'reason': 'missing_fee_account'}
            global_config = self.account(values[0], self.amm, 'GlobalConfig', 6)
            fee_config = self.account(values[1], self.fees, 'FeeConfig', 4)
            tiers = tuple(FeeTier(t['market_cap_lamports_threshold'], rates(t['fees'])) for t in fee_config['fee_tiers'])
            # Validate every tier, even one not selected by this round's pools.
            FeeSchedule(tiers, 1, True)
            if global_config['disable_flags'] & ~31:
                raise LayoutError('unknown_disable_flags')
            result.update(account_hashes={address: hashlib.sha256(account_bytes(value)).hexdigest()
                for address, value in zip((GLOBAL_CONFIG, FEE_CONFIG), values, strict=True)})
            if not 0 <= global_config['buyback_basis_points'] <= 10000:
                raise LayoutError('invalid_buyback_split')
            # This is a share of the protocol fee, not an added quote charge.
            # v1 pays both destinations outside the pool. Keep the recorded
            # share, while quote math accounts for the aggregate protocol fee.
            return result | {'state': 'supported', 'reason': None,
                'fee_tiers': [{'threshold': t.threshold, **asdict(t.fees)} for t in tiers],
                'buyback_share_bps': global_config['buyback_basis_points'],
                'disable_flags': global_config['disable_flags'],
                'creator_fee_configurable': global_config['creator_fee_configurable']}
        except (KeyError, TypeError, ValueError, OverflowError):
            return result | {'state': 'unsupported', 'reason': 'invalid_fee_account_evidence'}

    def pool_state(self, state, accounts, program, controls_supported):
        if not state['valid']:
            return {'state': 'unavailable', 'reason': 'invalid_pool_state'}
        if not controls_supported:
            return {'state': 'unsupported', 'reason': 'unsupported_token_controls'}
        if program['state'] != 'supported':
            return {'state': program['state'], 'reason': program['reason']}
        if abs(state['slot'] - program['slot']) > self.review['maximum_fee_slot_skew']:
            return {'state': 'unavailable', 'reason': 'fee_slot_skew'}
        try:
            pool = self.account(accounts[state['pool']], self.amm, 'Pool', 11)
            if state['quote_mint'] != SOL:
                raise LayoutError('outside_sol_quote_model')
            for field in ('is_cashback_coin', 'is_holder_reward'):
                if pool[field]:
                    return {'state': 'unsupported', 'reason': field + '_not_reviewed'}
            reserve = Reserves(int(state['base_reserve']), int(state['quote_reserve']), pool['virtual_quote_reserves'],
                pool['protocol_fees'], pool['creator_fees'])
            supply = int(state['metadata']['mint_controls']['supply'])
            # The program's mayhem market-cap basis is fixed, independent of
            # subsequent changes in live mint supply (SDK util.poolMarketCap).
            fee_basis_supply = 10**15 if pool['is_mayhem_mode'] else supply
            creator_override = pool['creator_fee_bps'] if program['creator_fee_configurable'] and pool['creator_fee_bps'] else None
            schedule = schedule_from_program(program, fee_basis_supply, pool['coin_creator'] != str(Pubkey.default()), creator_override)
            fees, threshold = schedule.resolve(reserve)
            return {'state': 'supported', 'reason': None, 'mint_supply': str(supply),
                'fee_basis_supply': str(fee_basis_supply), 'is_mayhem_mode': pool['is_mayhem_mode'],
                'creator_present': schedule.creator_present, 'creator_override': creator_override,
                'coin_creator': pool['coin_creator'] if schedule.creator_present else None,
                'protocol_fees': str(reserve.protocol_fees), 'creator_fees': str(reserve.creator_fees),
                'real_quote_reserve': str(reserve.real_quote), 'fees_bps': asdict(fees), 'tier_threshold': threshold,
                'buy_enabled': schedule.buy_enabled, 'sell_enabled': schedule.sell_enabled}
        except (KeyError, TypeError, ValueError, OverflowError):
            return {'state': 'unsupported', 'reason': 'invalid_pool_execution_evidence'}


def schedule_from_program(program, supply, creator_present, creator_override):
    return FeeSchedule(tuple(FeeTier(t['threshold'], Fees(t['lp'], t['protocol'], t['creator']))
        for t in program['fee_tiers']), supply, creator_present, creator_override,
        not bool(program['disable_flags'] & 8), not bool(program['disable_flags'] & 16))


def quote_inputs(round_row, point):
    """Use only newly audited compact input; legacy files need a new raw audit.

    Availability and endpoint choice remain the replay caller's responsibility.
    The point's formation membership must not filter a held position's exit.
    """
    program = round_row.get('execution_program', {})
    execution = point.get('execution', {})
    if program.get('state') != 'supported' or execution.get('state') != 'supported':
        raise QuoteError('unreviewed_execution_state')
    reserve = Reserves(int(point['base_reserve']), int(point['quote_reserve']), int(point['virtual_quote_reserve']),
        int(execution['protocol_fees']), int(execution['creator_fees']))
    schedule = schedule_from_program(program, int(execution['fee_basis_supply']),
        execution['creator_present'], execution['creator_override'])
    return reserve, schedule
