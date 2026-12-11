"""One causal, serial, simulated account-denominated book over immutable minute evidence.

Reference conversions and fixed operating costs are explicit assumptions. They
are not Jupiter fills or chain receipts and cannot qualify a funded strategy.
"""
from collections import Counter, deque
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import gzip
import hashlib
import json
import math
from pathlib import Path
import sys

from peritus.data.execution import quote_inputs
from peritus.engine.amm import QuoteError, Reserves, buy_with_budget, sell_exact_base, ceil_div
from peritus.engine.ledger import Ledger
from peritus.engine.money import accounting, money, scale
from peritus.engine.allocation import allocate
from peritus.engine import risk
from peritus.research.metrics import TradeStatistics
from peritus.engine.analytics import Attribution
from peritus.engine.screen import clock, index_round, form_decision
from peritus.engine.sampling import SampleFunnel
from peritus.research.files import canonical, checksum, write_json
from peritus.research.spec import ReplaySpec

USDC = 'USDC'
SOL = 'SOL'


class Conversion:
    def __init__(self, row, spread):
        if row['marks'].get('state') != 'valid':
            raise QuoteError('missing_currency_mark')
        try:
            price = Decimal(row['marks']['sol_usdc'])
        except (KeyError, ArithmeticError, TypeError, ValueError):
            raise QuoteError('invalid_currency_mark') from None
        if not price.is_finite() or not 0 < price <= 10**9:
            raise QuoteError('invalid_currency_mark')
        self.numerator, self.denominator = price.as_integer_ratio()
        self.spread = spread

    def buy(self, lamports):
        return ceil_div(lamports * self.numerator * 10**6 * (10000+self.spread),
                        self.denominator * 10**9 * 10000)

    def sell(self, lamports):
        return lamports * self.numerator * 10**6 * (10000-self.spread) // (self.denominator * 10**9 * 10000)

    def budget(self, micros):
        return micros * self.denominator * 10**9 * 10000 // (self.numerator * 10**6 * (10000+self.spread))

    def fair(self, lamports):
        return lamports * self.numerator * 10**6 // (self.denominator * 10**9)


class NativeSol:
    """Lamports remain lamports: marks do not fund or liquidate the account."""
    spread=0
    @staticmethod
    def buy(lamports):return lamports
    sell=buy
    budget=buy
    fair=buy


def account_conversion(row,spec):
    return NativeSol() if spec.account_currency=='SOL' else Conversion(row,spec.conversion_spread_bps)


@dataclass
class Entry:
    id: str
    mint: str
    pool: str
    decision: datetime
    target: datetime
    deadline: datetime
    remaining: int
    priority: int = 0
    spent: int = 0
    attempts: int = 0


@dataclass
class Position:
    id: str
    mint: str
    pool: str
    units: int
    opened: datetime
    planned_exit: datetime
    exit_target: datetime
    rent: int
    entry_cost: int
    exit_reason: str = 'timed_hold'
    exit_expenses: int = 0
    attempts: int = 0
    last_attempt: datetime | None = None
    entry_notional: int = 0


class Book:
    def __init__(self, spec, emit, *, selection_role='candidate', selection_seed='peritus-uniform-reference-v1'):
        self.spec = spec
        self.cash_asset = spec.account_currency
        self.attribution = Attribution(spec.observation_max_age_seconds, self.cash_asset)
        self.statistics = TradeStatistics()
        self.sampling = SampleFunnel()
        self.entry_pause = False
        self.maximum_allocation_used = 0
        def publish(event):
            self.attribution.observe(event)
            emit(event)
        self.emit = publish
        if selection_role not in ('candidate','simple_momentum','uniform_top_n','matched_depth_deficit'):
            raise ValueError('Unsupported selection role')
        if selection_role=='matched_depth_deficit' and spec.feature!='depth_deficit_avoidance':
            raise ValueError('Matched depth reference requires the reviewed depth feature')
        self.selection_role, self.selection_seed = selection_role, selection_seed
        self.ledger = Ledger()
        self.entries = {}
        self.positions = {}
        self.cooldowns = {}
        self.impact = {}  # Additive own reserve deltas over the exogenous path.
        self.banks = {}
        self.counts = Counter()
        self.costs = Counter()
        self.maximum_slots = 0
        self.maximum_reserved = 0
        self.peak = spec.initial_cash_units
        self.drawdown_bps = 0
        self.drawdown_loss_units = 0
        self.drawdown_peak_units = spec.initial_cash_units
        self.closed_pnl = 0
        self.turnover = 0
        self.maximum_held_basis = 0
        self.daily = {}
        self.last_nav = None
        self.started = False
        self.notional_time = 0
        self.prior_value_at = None
        self.prior_notional = 0
        self.traded_mints = set()
        self.closed_mints = set()

    def select(self, decision):
        cohort = decision['cohort']
        if self.selection_role=='matched_depth_deficit':
            points={p['mint']:p for p in cohort}
            stable=sorted((p for p in cohort if p['selected']),key=lambda p:(-p['score'],p['mint']))
            # Copy each original pair's allocation priority/weight. The actual
            # deficit score remains explicit and full-cohort traces are intact.
            return [dict(points[p['matched_mint']],selected=True,score=p['score'],
                matched_original_signal_score=points[p['matched_mint']]['score'],matched_to=p['mint']) for p in stable]
        if self.selection_role=='candidate':
            return sorted((p for p in cohort if p['selected']), key=lambda p: (-p['score'],p['mint']))
        limit=self.spec.top_n
        if 'opportunity' in decision:
            cohort=[p for p in cohort if p['opportunity_eligible']]
            limit=decision['opportunity']['selected_count']
        if self.selection_role=='simple_momentum':
            ordered = sorted(cohort,key=lambda p: (-p['log_momentum'],p['mint']))
        else:
            ordered = sorted(cohort,key=lambda p: (hashlib.sha256(canonical(
                [self.selection_seed,decision['decision_at'],p['mint']])).digest(),p['mint']))
        return [dict(p,selected=True) for p in ordered[:limit]]

    @property
    def cash(self):
        return self.ledger.balance(self.cash_asset, 'wallet:cash')

    @property
    def reserved(self):
        return sum(entry.remaining for entry in self.entries.values())

    def check(self):
        slots = len(self.entries)+len(self.positions)
        if slots > self.spec.top_n or self.reserved > self.cash or self.cash < 0:
            raise ValueError('Simulated portfolio limit violated')
        if self.ledger.balance(SOL, 'wallet:operating') != 0:
            raise ValueError('Unexpected simulated working SOL')
        for mint, position in self.positions.items():
            if self.ledger.balance(mint, 'inventory:'+mint) != position.units:
                raise ValueError('Simulated inventory mismatch')
            if self.ledger.balance(SOL, 'rent:'+mint) != position.rent:
                raise ValueError('Simulated rent mismatch')
        self.maximum_slots = max(self.maximum_slots, slots)
        self.maximum_reserved = max(self.maximum_reserved, self.reserved)
        self.maximum_held_basis = max(self.maximum_held_basis, sum(p.entry_cost for p in self.positions.values()))

    def event(self, at, event, **details):
        self.emit({'type': event, 'at': at.isoformat(), **details})

    def start(self, at):
        self.ledger.post(at, 'initial_simulated_capital',
            [(self.cash_asset, 'external:capital', 'wallet:cash', self.spec.initial_cash_units)], self.emit)
        self.started = True

    def cancel(self, entry, at, reason):
        self.entries.pop(entry.mint)
        self.counts['entry_'+reason] += 1
        self.event(at, 'entry_released', order_id=entry.id, mint=entry.mint, reason=reason,
                   released_units=entry.remaining, spent_units=entry.spent)

    def decide(self, decision):
        self.sampling.observe(decision)
        at = clock(decision['decision_at'])
        self.counts['decisions_'+decision['status']] += 1
        chosen = self.select(decision)
        self.event(at, 'decision', status=decision['status'], reason=decision['reason'],
            feature_available_at=decision['feature_available_at'], selected=chosen,selection_role=self.selection_role)
        if decision['status'] != 'formed':
            return
        if self.entry_pause:
            self.counts['entry_drawdown_latch'] += 1
            return
        native = self.cash_asset=='SOL'
        nav = self.last_nav['liquidation_nav_units'] if self.last_nav else self.spec.initial_cash_units
        allocation = risk.allocation_limit(nav,self.spec.token_allocation_bps) if native else nav*self.spec.token_allocation_bps//10000
        budgets = allocate(chosen,self.spec.normalization,allocation) if native else [self.spec.position_budget_units]*len(chosen)
        for priority, point in enumerate(chosen):
            mint = point['mint']
            if mint in self.positions or mint in self.entries:
                self.counts['entry_already_held_or_reserved'] += 1
                continue
            if at < self.cooldowns.get(mint, at):
                self.counts['entry_cooldown'] += 1
                continue
            if len(self.positions)+len(self.entries) >= self.spec.top_n:
                self.counts['entry_global_slot_cap'] += 1
                continue
            budget=budgets[priority]
            if native:
                # Retained cost basis prevents zero-marked failed inventory from
                # creating permission to risk a fresh 20% again. Marked gains
                # count too; appreciation can stop entries without forced churn.
                used=self.allocation_used()
                if used+budget>allocation:
                    budget=max(0,allocation-used)
                if budget<=self.spec.network_fee_lamports+self.spec.account_rent_lamports:
                    self.counts['entry_allocation_limit']+=1
                    continue
            if self.cash-self.reserved-budget < self.spec.minimum_cash_units:
                self.counts['entry_cash_limit'] += 1
                continue
            target = at+timedelta(seconds=self.spec.entry_delay_seconds)
            entry = Entry(f'{at.isoformat()}:{mint}', mint, point['pool'], at, target,
                target+timedelta(seconds=self.spec.order_timeout_seconds), budget, priority)
            self.entries[mint] = entry
            self.counts['entry_reservations']+=1
            self.event(at, 'entry_reserved', order_id=entry.id, mint=mint, pool=entry.pool,
                target_at=target.isoformat(), deadline_at=entry.deadline.isoformat(), budget_units=entry.remaining)
        self.check()

    def allocation_used(self):
        values={v['mint']:v['recoverable_units'] for v in (self.last_nav or {}).get('position_values_units',[])}
        return risk.allocation_used(((p.entry_cost,values.get(p.mint,0)) for p in self.positions.values()),self.reserved)

    def market(self, row, mint, pool):
        point = row['_points'].get(mint)
        if point is None:
            raise QuoteError('missing_pool_observation')
        if point['pool'] != pool:
            raise QuoteError('pool_identity_changed')
        if not point.get('valid') or not point.get('controls_reviewed'):
            raise QuoteError('invalid_pool_or_controls')
        age = (row['_time']-clock(point['available_at'])).total_seconds()
        if not 0 <= age <= self.spec.observation_max_age_seconds:
            raise QuoteError('stale_or_future_pool_state')
        reserves, schedule = quote_inputs(row, point)
        slot = point['slot']
        if type(slot) is not int or slot <= 0:
            raise QuoteError('invalid_pool_slot')
        if pool in self.banks:
            previous_slot, previous_reserves = self.banks[pool]
            if slot < previous_slot or (slot == previous_slot and reserves != previous_reserves):
                raise QuoteError('pool_bank_regressed_or_changed')
        self.banks[pool] = slot, reserves
        depth = self.spec.depth_bps
        reduced = Reserves(reserves.base*depth//10000, reserves.real_quote*depth//10000+
            reserves.protocol_fees+reserves.creator_fees, reserves.virtual_quote*depth//10000,
            reserves.protocol_fees, reserves.creator_fees)
        # Fee buckets do not shrink with executable liquidity. Preserve the
        # same effective-depth scaling after removing already-accrued fees.
        reduced = replace(reduced, virtual_quote=(reserves.virtual_quote+reserves.protocol_fees+
            reserves.creator_fees)*depth//10000-reserves.protocol_fees-reserves.creator_fees)
        delta_base, delta_quote = self.impact.get(pool, (0, 0))
        return replace(reduced, base=reduced.base+delta_base, quote=reduced.quote+delta_quote), schedule

    def apply_quote(self, pool, before, quote):
        base, money = self.impact.get(pool, (0, 0))
        self.impact[pool] = base+quote.after.base-before.base, money+quote.after.quote-before.quote

    def friction(self, amount):
        return ceil_div(amount*self.spec.uncertain_friction_bps, 10000)

    def sell_market(self, row, position):
        """Shared exit/risk quote path; fixed study faults override this hook."""
        return self.market(row,position.mint,position.pool)

    def rejected(self, order, side):
        order.attempts += 1
        value = hashlib.sha256(canonical([self.spec.rejection_seed, order.id, side, order.attempts])).digest()
        return int.from_bytes(value, 'big') % 10000 < self.spec.rejection_bps

    def fund_operating(self,lamports,conversion):
        if self.cash_asset=='SOL':return [(SOL,'wallet:cash','wallet:operating',lamports)]
        return [(USDC,'wallet:cash','external:conversion',conversion.buy(lamports)),
                (SOL,'external:conversion','wallet:operating',lamports)]

    def return_cash(self,lamports,conversion):
        if self.cash_asset=='SOL':return [(SOL,'wallet:operating','wallet:cash',lamports)]
        return [(SOL,'wallet:operating','external:conversion',lamports),
                (USDC,'external:conversion','wallet:cash',conversion.sell(lamports))]

    def gas_transfers(self, conversion):
        fee = self.spec.network_fee_lamports
        return self.fund_operating(fee, conversion)+[(SOL, 'wallet:operating', 'expense:network', fee)]

    def gas_cost(self, conversion):
        cost = conversion.buy(self.spec.network_fee_lamports)
        self.costs['network_reference_units'] += conversion.fair(self.spec.network_fee_lamports)
        self.costs['conversion_units'] += cost-conversion.fair(self.spec.network_fee_lamports)
        return cost

    def quote_costs(self, conversion, quote, friction):
        for name in ('lp_fee', 'protocol_fee', 'creator_fee'):
            self.costs[name+'_reference_units'] += conversion.fair(getattr(quote, name))
        self.costs['uncertain_friction_reference_units'] += conversion.fair(friction)
        self.turnover += conversion.fair(quote.curve_quote)

    def buy_plan(self, row, entry, conversion):
        point = row['_points'].get(entry.mint)
        if point is not None and not point['selected']:
            raise QuoteError('outside_research_universe')
        reserves, schedule = self.market(row, entry.mint, entry.pool)
        allowance = min(conversion.budget(entry.remaining), self.spec.maximum_operation_lamports)
        allowance -= self.spec.network_fee_lamports+self.spec.account_rent_lamports
        budget = allowance*10000//(10000+self.spec.uncertain_friction_bps)
        budget = min(budget, reserves.real_quote*self.spec.maximum_pool_participation_bps//10000)
        if budget <= 0:
            raise QuoteError('operation_or_depth_limit')
        quote = buy_with_budget(reserves, schedule, budget)
        friction = self.friction(quote.user_quote)
        total_sol = quote.user_quote+friction+self.spec.network_fee_lamports+self.spec.account_rent_lamports
        cost = conversion.buy(total_sol)
        if cost > entry.remaining or total_sol > self.spec.maximum_operation_lamports:
            raise ValueError('Entry budget calculation exceeded its reservation')
        # Freeze a cost hurdle before entry; do not assume a future return.
        sell = sell_exact_base(quote.after, schedule, quote.base_amount)
        recoverable = conversion.sell(sell.user_quote-self.friction(sell.user_quote)+self.spec.account_rent_lamports)
        loss = entry.spent+cost+conversion.buy(self.spec.network_fee_lamports)-recoverable
        if loss*10000 > (cost+entry.spent)*self.spec.maximum_entry_cost_bps:
            raise QuoteError('entry_cost_hurdle')
        return reserves, quote, friction, total_sol, cost

    def enter(self, row, entry):
        now = row['_time']
        if self.cash_asset=='SOL':
            self.value(row)
            if entry.mint not in self.entries:return
            limit=self.last_nav['liquidation_nav_units']*self.spec.token_allocation_bps//10000
            others=self.allocation_used()-entry.remaining
            entry.remaining=min(entry.remaining,max(0,limit-others))
            if entry.remaining<=self.spec.network_fee_lamports+self.spec.account_rent_lamports:
                self.cancel(entry,now,'allocation_recheck')
                return
        try:
            conversion = account_conversion(row, self.spec)
            before, quote, friction, total_sol, cost = self.buy_plan(row, entry, conversion)
        except QuoteError as exc:
            self.cancel(entry, now, str(exc))
            return
        if self.rejected(entry, 'buy'):
            fee = conversion.buy(self.spec.network_fee_lamports)
            if fee > entry.remaining:
                self.cancel(entry, now, 'fee_budget_exhausted')
                return
            self.ledger.post(now, 'landed_buy_rejected', self.gas_transfers(conversion), self.emit,
                             order_id=entry.id, mint=entry.mint,
                             coin_creator=row['_points'][entry.mint]['execution'].get('coin_creator'))
            self.gas_cost(conversion)
            entry.remaining -= fee
            entry.spent += fee
            self.counts['landed_buy_rejected'] += 1
            return
        pool = 'external:pool:'+entry.pool
        transfers = self.fund_operating(total_sol,conversion)+[
            (SOL, 'wallet:operating', pool, quote.curve_quote+quote.lp_fee),
            (SOL, 'wallet:operating', 'expense:protocol', quote.protocol_fee),
            (SOL, 'wallet:operating', 'expense:creator', quote.creator_fee),
            (SOL, 'wallet:operating', 'expense:friction', friction),
            (SOL, 'wallet:operating', 'expense:network', self.spec.network_fee_lamports),
            (SOL, 'wallet:operating', 'rent:'+entry.mint, self.spec.account_rent_lamports),
            (entry.mint, pool, 'inventory:'+entry.mint, quote.base_amount)]
        self.ledger.post(now, 'simulated_buy', transfers, self.emit, order_id=entry.id, mint=entry.mint,
            coin_creator=row['_points'][entry.mint]['execution'].get('coin_creator'),
            base_units=str(quote.base_amount), quote_lamports=str(quote.user_quote), cost_units=cost,
            entry_notional_units=conversion.fair(quote.curve_quote),
            source_slot=row['_points'][entry.mint]['slot'])
        self.costs['network_reference_units'] += conversion.fair(self.spec.network_fee_lamports)
        self.costs['conversion_units'] += cost-conversion.fair(total_sol)
        self.quote_costs(conversion, quote, friction)
        self.apply_quote(entry.pool, before, quote)
        due = now+timedelta(minutes=self.spec.horizon_minutes)
        self.positions[entry.mint] = Position(entry.id, entry.mint, entry.pool, quote.base_amount, now,
            due, due+timedelta(seconds=self.spec.exit_delay_seconds), self.spec.account_rent_lamports, cost+entry.spent,
            entry_notional=conversion.fair(quote.curve_quote))
        self.entries.pop(entry.mint)
        self.traded_mints.add(entry.mint)
        self.counts['buys'] += 1

    def exit(self, row, position):
        now = row['_time']
        position.last_attempt = now
        try:
            conversion = account_conversion(row, self.spec)
            before, schedule = self.sell_market(row, position)
            quote = sell_exact_base(before, schedule, position.units)
            friction = self.friction(quote.user_quote)
            if quote.user_quote+position.rent+self.spec.network_fee_lamports > self.spec.maximum_operation_lamports:
                raise QuoteError('operation_sol_limit')
        except QuoteError as exc:
            self.counts['exit_unavailable_'+str(exc)] += 1
            self.event(now, 'exit_deferred', mint=position.mint, reason=str(exc))
            return
        fee = conversion.buy(self.spec.network_fee_lamports)
        if self.cash-self.reserved < fee:
            for entry in list(self.entries.values()):
                self.cancel(entry, now, 'exit_cash_priority')
        if self.cash < fee:
            self.counts['exit_unavailable_cash'] += 1
            self.event(now, 'exit_deferred', mint=position.mint, reason='insufficient_network_cash')
            return
        if self.rejected(position, 'sell'):
            self.ledger.post(now, 'landed_sell_rejected', self.gas_transfers(conversion), self.emit,
                             order_id=position.id, mint=position.mint)
            position.exit_expenses += self.gas_cost(conversion)
            self.counts['landed_sell_rejected'] += 1
            return
        sol = quote.user_quote-friction+position.rent
        proceeds = conversion.sell(sol)
        pool = 'external:pool:'+position.pool
        transfers = self.gas_transfers(conversion)+[
            (position.mint, 'inventory:'+position.mint, pool, position.units),
            (SOL, pool, 'wallet:operating', quote.curve_quote-quote.lp_fee),
            (SOL, 'wallet:operating', 'expense:protocol', quote.protocol_fee),
            (SOL, 'wallet:operating', 'expense:creator', quote.creator_fee),
            (SOL, 'wallet:operating', 'expense:friction', friction),
            (SOL, 'rent:'+position.mint, 'wallet:operating', position.rent)]+self.return_cash(sol,conversion)
        profit = proceeds-fee-position.exit_expenses-position.entry_cost
        self.ledger.post(now, 'simulated_sell', transfers, self.emit, order_id=position.id, mint=position.mint,
            base_units=str(position.units), proceeds_units=proceeds, round_trip_net_units=profit,
            exit_reason=position.exit_reason, planned_exit_at=position.planned_exit.isoformat(),
            source_slot=row['_points'][position.mint]['slot'])
        self.gas_cost(conversion)
        self.costs['conversion_units'] += conversion.fair(sol)-proceeds
        self.quote_costs(conversion, quote, friction)
        self.apply_quote(position.pool, before, quote)
        self.statistics.add(profit,position.entry_notional,now,position.mint)
        self.closed_pnl += profit
        self.positions.pop(position.mint)
        self.closed_mints.add(position.mint)
        self.cooldowns[position.mint] = now+timedelta(minutes=self.spec.cooldown_minutes)
        self.counts['round_trips'] += 1

    def observe(self, row):
        now = row['_time']
        for entry in list(self.entries.values()):
            if now > entry.deadline:
                self.cancel(entry, now, 'timeout')
        for position in self.positions.values():
            point = row['_points'].get(position.mint)
            if point is not None and not point['selected'] and position.exit_reason == 'timed_hold':
                reduction = now+timedelta(seconds=self.spec.exit_delay_seconds)
                if reduction < position.exit_target:
                    position.exit_target = reduction
                    position.exit_reason = 'universe_reduction'
                    self.event(now, 'reduction_scheduled', mint=position.mint, target_at=reduction.isoformat())
        exits = [p for p in self.positions.values() if now >= p.exit_target and
                 (p.last_attempt is None or (now-p.last_attempt).total_seconds() >= self.spec.exit_retry_seconds)]
        if exits:
            # Fair retries: one unavailable exit cannot starve another holding.
            exits.sort(key=lambda p: (p.last_attempt or p.opened, p.exit_target, p.mint))
            self.exit(row, exits[0])
        else:
            entries = sorted((e for e in self.entries.values() if now >= e.target), key=lambda e: (e.target, e.priority, e.mint))
            if entries:
                self.enter(row, entries[0])
        self.check()
        self.value(row)

    def value(self, row):
        now = row['_time']
        if self.prior_value_at is not None:
            elapsed=now-self.prior_value_at
            micros=(elapsed.days*86400+elapsed.seconds)*10**6+elapsed.microseconds
            self.notional_time+=self.prior_notional*micros
        self.prior_value_at=now
        self.prior_notional=sum(p.entry_notional for p in self.positions.values())
        nav = self.cash
        liquid_cash = self.cash-self.reserved
        stranded = []
        position_values = []
        try:
            conversion = account_conversion(row, self.spec)
            currency_mark_state = 'valid'
        except QuoteError as exc:
            conversion = None
            currency_mark_state = str(exc)
        for position in sorted(self.positions.values(), key=lambda p: p.mint):
            recovery = 0
            try:
                if conversion is None:
                    raise QuoteError(currency_mark_state)
                reserves, schedule = self.sell_market(row, position)
                quote = sell_exact_base(reserves, schedule, position.units)
                if quote.user_quote+position.rent+self.spec.network_fee_lamports > self.spec.maximum_operation_lamports:
                    raise QuoteError('operation_sol_limit')
                fee = conversion.buy(self.spec.network_fee_lamports)
                if liquid_cash < fee:
                    raise QuoteError('insufficient_network_cash')
                proceeds = conversion.sell(quote.user_quote-self.friction(quote.user_quote)+position.rent)-fee
                liquid_cash += proceeds
                recovery = max(0, proceeds)
                nav += recovery
            except QuoteError:
                stranded.append(position.mint)
            position_values.append({'order_id':position.id,'mint':position.mint,'recoverable_units':recovery})
        measured=risk.drawdown(nav,self.peak,self.drawdown_loss_units,self.drawdown_peak_units,self.spec.maximum_drawdown_bps)
        self.peak=measured.peak
        self.drawdown_loss_units,self.drawdown_peak_units=measured.maximum_loss,measured.maximum_peak
        self.drawdown_bps=max(self.drawdown_bps,measured.displayed_bps)
        if self.cash_asset=='SOL' and self.drawdown_loss_units*10000>=self.spec.maximum_drawdown_bps*self.drawdown_peak_units:
            self.entry_pause=True
            for entry in list(self.entries.values()):self.cancel(entry,now,'drawdown_latch')
            for position in self.positions.values():
                position.exit_target=min(position.exit_target,now+timedelta(seconds=self.spec.exit_delay_seconds))
                position.exit_reason='drawdown_reduction'
        self.last_nav = {'account_currency':self.cash_asset,'type': 'nav', 'at': now.isoformat(), 'cash_units': self.cash,
            'sampling_due_at':row.get('due_at'),
            'reserved_units': self.reserved, 'liquidation_nav_units': nav,
            'held': len(self.positions), 'reserved_slots': len(self.entries), 'stranded_mints': stranded,
            'position_values_units':position_values,'currency_mark_state':currency_mark_state,
            'allocation_used_units':self.allocation_used(),'token_allocation_bps':self.spec.token_allocation_bps,
            'entry_drawdown_latched':self.entry_pause,
            'locked_rent_lamports': str(sum(p.rent for p in self.positions.values()))}
        self.maximum_allocation_used=max(self.maximum_allocation_used,self.allocation_used())
        self.daily[now.date().isoformat()] = nav
        self.emit(self.last_nav)

    @accounting
    def finish(self, row):
        now = row['_time']
        pending = bool(self.entries)
        for entry in list(self.entries.values()):
            self.cancel(entry, now, 'right_censored')
        self.check()
        if pending:
            self.value(row)
        positions = [{'mint': p.mint, 'pool': p.pool, 'base_units': str(p.units), 'opened_at': p.opened.isoformat(),
            'planned_exit_at': p.planned_exit.isoformat(), 'exit_target_at': p.exit_target.isoformat(),
            'exit_reason': p.exit_reason, 'rent_lamports': str(p.rent), 'entry_cost_units': p.entry_cost,
            'exit_expenses_units': p.exit_expenses, 'exit_attempts': p.attempts,
            'state': 'right_censored' if now < p.exit_target else 'overdue_inventory'}
            for p in sorted(self.positions.values(), key=lambda p: p.mint)]
        self.event(now, 'final_book', ledger=self.ledger.snapshot(), positions=positions)
        daily = []
        previous = self.spec.initial_cash_units
        for day, nav in sorted(self.daily.items()):
            daily.append({'utc_date': day, 'closing_nav_account': money(nav), 'change_account': money(nav-previous)})
            previous = nav
        return {'config_hash':self.spec.digest,'account_currency':self.cash_asset,'account_unit_scale':scale(),
            'sample_funnel':self.sampling.summary(),
            'trade_statistics':self.statistics.summary(),
            'entry_drawdown_latched':self.entry_pause,
            'token_allocation_bps':self.spec.token_allocation_bps,
            'normalization':self.spec.normalization,
            'maximum_allocation_used_units':self.maximum_allocation_used,
            'counts': dict(self.counts), 'initial_cash_account': money(self.spec.initial_cash_units),
            'ending_cash_account': money(self.cash), 'ending_liquidation_nav_account': money(self.last_nav['liquidation_nav_units']),
            'modeled_net_pnl_account': money(self.last_nav['liquidation_nav_units']-self.spec.initial_cash_units),
            'closed_round_trip_net_account': money(self.closed_pnl), 'maximum_drawdown_bps': self.drawdown_bps,
            'maximum_drawdown_fraction':{'loss_units':self.drawdown_loss_units,'peak_units':self.drawdown_peak_units},
            'deployed_entry_notional_units_microseconds':str(self.notional_time),
            'distinct_traded_mints':len(self.traded_mints),'distinct_closed_mints':len(self.closed_mints),
            'gross_turnover_reference_account': money(self.turnover),
            'maximum_held_cost_basis_account': money(self.maximum_held_basis),
            'maximum_held_and_reserved_slots': self.maximum_slots, 'maximum_reserved_cash_account': money(self.maximum_reserved),
            'terminal_stranded_mints': self.last_nav['stranded_mints'], 'positions': positions,
            'costs_account': {name: money(amount) for name, amount in sorted(self.costs.items())}, 'daily': daily,
            'attribution':self.attribution.summary(self.last_nav['liquidation_nav_units']-self.spec.initial_cash_units,
                self.notional_time)}


@accounting
def evaluate(rounds, spec, emit, *, eligible_days=False):
    from peritus.research.calendar import round_window,entry_cutoff
    history = deque()
    book = Book(spec, emit)
    next_decision = None
    last = None
    segment=None
    retain = timedelta(minutes=max(spec.warmup_minutes, spec.lookback_minutes)+5)
    for raw in rounds:
        row = index_round(raw,signal_currency=spec.signal_currency)
        now = row['_time']
        if last is not None and now <= last:
            raise ValueError('Research input is not chronological')
        current=round_window(raw)
        if last is not None and current!=segment:
            if current and segment and current[0]>segment[1] and (book.positions or book.entries):
                if not eligible_days:raise ValueError('Unresolved inventory cannot cross excluded development dates')
                book.counts['unresolved_evidence_boundary']+=1
                emit({'type':'evidence_boundary_blocked','at':last.isoformat(),'reason':'unresolved_inventory_before_excluded_dates'})
                row=history[-1]
                break
            book.counts['unresolved_evidence_boundary']+=int(bool(book.positions or book.entries))
            history.clear();next_decision=None
        segment=current
        last = now
        if not book.started:
            book.start(now)
        history.append(row)
        if next_decision is None:
            cadence = spec.decision_minutes*60
            next_decision = datetime.fromtimestamp(math.ceil(now.timestamp()/cadence)*cadence, timezone.utc)
        while next_decision <= now:
            if segment is None or next_decision<entry_cutoff(segment[1],spec):
                decision=form_decision(history,next_decision,spec)
                emit({'type':'formation','stream':'normal','lookback_minutes':spec.lookback_minutes,
                    'decision_at':decision['decision_at'],'status':decision['status'],'reason':decision['reason'],
                    'eligible_mints':sorted(point['mint'] for point in decision['cohort']),
                    **({'depth_matching':decision['depth_matching']} if 'depth_matching' in decision else {}),
                    'cohort_signal':{'version':'causal_cohort_signal_v1','scores':[
                        {'mint':point['mint'],'score':point['score']} for point in decision['cohort']]}})
                book.decide(decision)
            next_decision += timedelta(minutes=spec.decision_minutes)
        book.observe(row)
        while len(history) > 1 and history[1]['_time'] < now-retain:
            history.popleft()
    if last is None:
        raise ValueError('No replay observations')
    return book.finish(row)


def run(input_dir, output_dir):
    input_dir, output_dir = Path(input_dir), Path(output_dir)
    spec = ReplaySpec.model_validate_json((input_dir/'spec.json').read_text())
    manifest = json.loads((input_dir/'manifest.json').read_text())
    if checksum(input_dir/'rounds.jsonl.gz') != manifest['rounds_sha256']:
        raise ValueError('Frozen input checksum mismatch')
    if hashlib.sha256(canonical({k: v for k, v in manifest.items() if k != 'dataset_hash'})).hexdigest() != manifest['dataset_hash']:
        raise ValueError('Dataset manifest identity mismatch')
    from peritus.research.files import development_scope
    if manifest.get('schema_version') != 2 or not development_scope(manifest):
        raise ValueError('Replay requires newly audited development input')
    from peritus.engine.frames import read_frames
    with (output_dir/'decisions.jsonl.gz').open('xb') as target:
        with gzip.GzipFile(filename='', fileobj=target, mode='wb', mtime=0) as result:
            summary = evaluate(read_frames(input_dir/'rounds.jsonl.gz'), spec,
                               lambda row: result.write(canonical(row)+b'\n'),
                               eligible_days=manifest['acceptance'].get('historical_quality',{}).get('version')=='historical_native_eligible_days_v2')
    from peritus.research.historical_quality import capture_gate
    data_gate=capture_gate(manifest,spec.account_currency)
    from peritus.research.gates import assess,development_coverage
    from peritus.research.policy import load_policy
    summary['numeric_gate']=assess(summary,'development',load_policy(),coverage_complete=development_coverage(manifest['acceptance'],load_policy())
        and not summary['counts'].get('unresolved_evidence_boundary',0))
    enough = (data_gate and
              summary['counts'].get('round_trips', 0) >= spec.minimum_round_trips and
              not any(p['state']=='overdue_inventory' for p in summary['positions']) and not summary['counts'].get('unresolved_evidence_boundary',0))
    report = {'schema_version': 2, 'kind': 'portfolio_replay', 'scope': 'development_simulated_book',
        'outcome': 'exploratory_only' if enough else 'insufficient_evidence',
        'dataset_hash': manifest['dataset_hash'], 'source_hash': manifest['source_hash'], 'config_hash': spec.digest,
        'spec': spec.model_dump(), 'summary': summary, 'execution_pnl': None,
        'trading_authorized': False, 'qualification_eligible': False,
        'limitations': [
            'Development simulation only. No chain fills, Jupiter route equivalence, promotion or funded authorization.',
            ('Native SOL cash has no conversion spread; USD reference marks are contextual.' if spec.account_currency=='SOL' else 'Legacy USDC conversions use frozen spread assumptions, not observed executable quotes.'),
            'Network fees and refundable account rent are frozen operating assumptions, not inferred transaction costs.',
            'One modeled attempt per available round; exits have priority. Minute snapshots do not reveal intraminute paths.',
            'Own additive reserve deltas persist over exogenous snapshots; arbitrage and external reactions are not reconstructed.',
            'Unsupported or missing sell state receives zero liquidation value, including locked rent; inventory remains tracked.',
            'Terminal positions are not force-sold. Liquidation NAV is a risk mark; unresolved outcomes remain explicit.',
            'Exits are full-size only; those exceeding the operation SOL cap remain inventory. Partial/staged exits are not implemented.',
            'This standalone book does not run the separate fixed comparison/stress study. Sealed validation and quote-backed shadow remain outstanding.',
            'Exposed development observations cannot become untouched holdout evidence.']}
    write_json(output_dir/'acceptance.json', manifest['acceptance'])
    write_json(output_dir/'report.json', report)
    return report


if __name__ == '__main__':
    try:
        run(Path(sys.argv[1]), Path(sys.argv[2]))
    except Exception as exc:
        print(json.dumps({'state': 'technical_failure', 'error_type': type(exc).__name__}), file=sys.stderr)
        raise SystemExit(1) from None
