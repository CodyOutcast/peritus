"""Integer PumpSwap v1 quote math for research, never a fill or submission.

Quote fees leave the vault on this modeled instruction path; LP fees stay.
The protocol component includes its buyback share; never charge that twice.
The caller must carry ``after`` into another trade against the same bank state.
Network costs, routing, arrival delays and account rent belong to portfolio replay.
"""
from dataclasses import dataclass, replace

U64_MAX = 2**64 - 1


class QuoteError(ValueError):
    """A stable reason code suitable for retained unavailable outcomes."""


def integer(value, minimum=0, maximum=U64_MAX):
    if type(value) is not int or not minimum <= value <= maximum:
        raise QuoteError('invalid_integer_amount')
    return value


def ceil_div(numerator, denominator):
    return (numerator + denominator - 1) // denominator


@dataclass(frozen=True)
class Fees:
    lp: int
    protocol: int
    creator: int

    def __post_init__(self):
        for value in (self.lp, self.protocol, self.creator):
            integer(value, maximum=9999)
        if self.lp + self.protocol + self.creator >= 10000:
            raise QuoteError('invalid_fee_rates')

    def amounts(self, quote):
        return tuple(ceil_div(quote * rate, 10000) for rate in (self.lp, self.protocol, self.creator))


@dataclass(frozen=True)
class FeeTier:
    threshold: int
    fees: Fees

    def __post_init__(self):
        integer(self.threshold, maximum=2**128 - 1)


@dataclass(frozen=True)
class FeeSchedule:
    tiers: tuple[FeeTier, ...]
    mint_supply: int
    creator_present: bool
    creator_override: int | None = None
    buy_enabled: bool = True
    sell_enabled: bool = True

    def __post_init__(self):
        integer(self.mint_supply, minimum=1)
        if not isinstance(self.tiers, tuple) or not 1 <= len(self.tiers) <= 128:
            raise QuoteError('invalid_fee_tiers')
        if any(b.threshold <= a.threshold for a, b in zip(self.tiers, self.tiers[1:])):
            raise QuoteError('unordered_fee_tiers')
        if any(type(flag) is not bool for flag in (self.creator_present, self.buy_enabled, self.sell_enabled)):
            raise QuoteError('invalid_control_flag')
        if self.creator_override is not None:
            integer(self.creator_override, minimum=1, maximum=9999)

    def resolve(self, reserves):
        market_cap = reserves.effective_quote * self.mint_supply // reserves.base
        tier = self.tiers[0]
        for candidate in self.tiers:
            if candidate.threshold > market_cap:
                break
            tier = candidate
        creator = self.creator_override if self.creator_override is not None else tier.fees.creator
        return Fees(tier.fees.lp, tier.fees.protocol, creator if self.creator_present else 0), tier.threshold


@dataclass(frozen=True)
class Reserves:
    base: int
    quote: int
    virtual_quote: int = 0
    protocol_fees: int = 0
    creator_fees: int = 0

    def __post_init__(self):
        integer(self.base, minimum=1)
        integer(self.quote, minimum=1)
        integer(self.virtual_quote, minimum=-(2**127), maximum=2**127 - 1)
        integer(self.protocol_fees)
        integer(self.creator_fees)
        if self.protocol_fees + self.creator_fees > self.quote:
            raise QuoteError('invalid_fee_buckets')
        integer(self.effective_quote, minimum=1)

    @property
    def effective_quote(self):
        return self.quote + self.virtual_quote

    @property
    def real_quote(self):
        return self.quote - self.protocol_fees - self.creator_fees


@dataclass(frozen=True)
class Quote:
    side: str
    base_amount: int
    user_quote: int
    curve_quote: int
    lp_fee: int
    protocol_fee: int
    creator_fee: int
    tier_threshold: int
    after: Reserves


def buy_exact_base(reserves, schedule, base_out, *, maximum_quote=U64_MAX):
    """Quote the v1 ``buy`` instruction, with independently rounded-up fees."""
    integer(base_out, minimum=1)
    integer(maximum_quote)
    if not schedule.buy_enabled:
        raise QuoteError('buy_disabled')
    if base_out >= reserves.base:
        raise QuoteError('base_reserve_depleted')
    rates, threshold = schedule.resolve(reserves)
    curve = ceil_div(reserves.effective_quote * base_out, reserves.base - base_out)
    lp, protocol, creator = rates.amounts(curve)
    total = integer(curve + lp + protocol + creator, minimum=1)
    if total > maximum_quote:
        raise QuoteError('maximum_quote_exceeded')
    after = replace(reserves, base=reserves.base - base_out, quote=reserves.quote + curve + lp)
    return Quote('buy', base_out, total, curve, lp, protocol, creator, threshold, after)


def buy_with_budget(reserves, schedule, budget):
    """Largest exact base output fitting a hard quote budget, with no overspend.

    This chooses a v1 exact-base instruction amount, not the v2 exact-in path.
    Rates depend on pre-trade reserves, so the integer cost is monotonic here.
    """
    integer(budget, minimum=1)
    if not schedule.buy_enabled:
        raise QuoteError('buy_disabled')
    rates, _ = schedule.resolve(reserves)
    lower, upper = 0, reserves.base - 1
    while lower < upper:
        middle = (lower + upper + 1) // 2
        curve = ceil_div(reserves.effective_quote * middle, reserves.base - middle)
        amounts = rates.amounts(curve)
        reserve_room = min(U64_MAX - reserves.quote, U64_MAX - reserves.effective_quote)
        if curve + sum(amounts) <= budget and curve + amounts[0] <= reserve_room:
            lower = middle
        else:
            upper = middle - 1
    if lower == 0:
        raise QuoteError('budget_too_small')
    return buy_exact_base(reserves, schedule, lower, maximum_quote=budget)


def sell_exact_base(reserves, schedule, base_in, *, minimum_quote=0):
    """Quote v1 ``sell``; accrued fee buckets cannot fund the gross outflow."""
    integer(base_in, minimum=1)
    integer(minimum_quote)
    if not schedule.sell_enabled:
        raise QuoteError('sell_disabled')
    integer(reserves.base + base_in, minimum=1)
    rates, threshold = schedule.resolve(reserves)
    curve = reserves.effective_quote * base_in // (reserves.base + base_in)
    lp, protocol, creator = rates.amounts(curve)
    outflow = curve - lp
    if outflow > reserves.real_quote:
        raise QuoteError('insufficient_real_quote')
    total = curve - lp - protocol - creator
    if total <= 0:
        raise QuoteError('nonpositive_sell_output')
    if total < minimum_quote:
        raise QuoteError('minimum_quote_not_met')
    after = replace(reserves, base=reserves.base + base_in, quote=reserves.quote - outflow)
    return Quote('sell', base_in, total, curve, lp, protocol, creator, threshold, after)
