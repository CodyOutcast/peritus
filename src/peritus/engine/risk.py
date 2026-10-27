"""Shared exact SOL admission arithmetic; no clocks, storage or authority.

Replay, shadow and the disabled wallet-risk adapter use these calculations.
Missing/unusable marks are supplied as zero recovery, never a release of basis.
"""
from typing import NamedTuple


def natural(value):
    if type(value) is not int or value<0:raise ValueError('Risk requires nonnegative integer account units')
    return value


def allocation_used(holdings,pending=0):
    return natural(pending)+sum(max(natural(basis),natural(recovery)) for basis,recovery in holdings)


def allocation_limit(nav,bps):
    if type(bps) is not int or not 1<=bps<=2000:raise ValueError('SOL token allocation cannot exceed 20%')
    return natural(nav)*bps//10000


class Drawdown(NamedTuple):
    peak:int
    loss:int
    maximum_loss:int
    maximum_peak:int
    displayed_bps:int
    breached:bool


def drawdown(nav,peak,maximum_loss,maximum_peak,limit_bps):
    """Retain the worst exact ratio. Rounded display never decides admission."""
    nav,peak,maximum_loss,maximum_peak=map(natural,(nav,peak,maximum_loss,maximum_peak))
    if type(limit_bps) is not int or not 1<=limit_bps<=4000:raise ValueError('Drawdown must remain strictly below 40%')
    if maximum_loss>maximum_peak:raise ValueError('Invalid retained drawdown fraction')
    peak=max(peak,nav);loss=peak-nav
    if peak and loss*maximum_peak>maximum_loss*peak:maximum_loss,maximum_peak=loss,peak
    if peak and not maximum_peak:maximum_loss,maximum_peak=loss,peak
    display=-(-maximum_loss*10000//maximum_peak) if maximum_peak else 0
    return Drawdown(peak,loss,maximum_loss,maximum_peak,display,
        bool(maximum_peak and maximum_loss*10000>=maximum_peak*limit_bps))


def adjusted_peak(peak,external_flow):
    """Existing reviewed high-water convention: add explicit external SOL flows.

    Flows do not count as P&L and cannot clear a latched stop. Withdrawals are
    separately constrained by reconciled unreserved cash by the adapter.
    """
    natural(peak)
    if type(external_flow) is not int:raise ValueError('External flow must be integer account units')
    return max(0,peak+external_flow)
