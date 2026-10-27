"""Deterministic weekly replacement recommendation, never activation/signing."""
from dataclasses import dataclass
from datetime import datetime,timedelta
import math
from decimal import Decimal


@dataclass(frozen=True)
class Candidate:
    variant_id: str
    qualified: bool
    checked_at: datetime
    evidence_end: datetime
    comparison_hash: str
    risk_budget_hash: str
    round_trips: int
    mints: int
    stress_net_return_7d: float
    net_return_3d: float
    maximum_drawdown: float
    approved_drawdown_limit: float
    switching_cost_return: float
    sqn_7d: float | None = None
    positive_trade_day_fraction: float | None = None
    account_currency: str = "USDC"
    drawdown_fraction: tuple[int,int] | None = None


def exact(value):return value if isinstance(value,Decimal) else Decimal(str(value))


def eligible(candidate,now,policy):
    if now.tzinfo is None or candidate.checked_at.tzinfo is None or candidate.evidence_end.tzinfo is None:return False
    age=timedelta(hours=policy.evidence_max_age_hours)
    numbers=(candidate.stress_net_return_7d,candidate.net_return_3d,candidate.maximum_drawdown,
             candidate.approved_drawdown_limit,candidate.switching_cost_return)
    trades,mints,_=policy.stage_minimums('weekly') if policy.version=='sol-sqn-v2' else (policy.minimum_round_trips,policy.minimum_mints,None)
    sqn_ok=(policy.version=='recent-evidence-v1' or (candidate.account_currency=='SOL'
        and candidate.sqn_7d is not None and math.isfinite(candidate.sqn_7d) and candidate.sqn_7d>=policy.validation_sqn
        and candidate.positive_trade_day_fraction is not None and math.isfinite(candidate.positive_trade_day_fraction)
        and candidate.positive_trade_day_fraction>=policy.positive_trade_day_fraction))
    dd_ok=0<=candidate.maximum_drawdown<min(candidate.approved_drawdown_limit,policy.maximum_drawdown)
    if candidate.drawdown_fraction is not None:
        loss,peak=candidate.drawdown_fraction
        dd_ok=(type(loss) is int and type(peak) is int and 0<=loss<=peak and peak>0
            and loss<exact(min(candidate.approved_drawdown_limit,policy.maximum_drawdown))*peak)
    return (sqn_ok and candidate.qualified and all(math.isfinite(x) for x in numbers)
        and timedelta(0)<=now-candidate.checked_at<=age and timedelta(0)<=now-candidate.evidence_end<=age
        and candidate.round_trips>=trades and candidate.mints>=mints
        and candidate.stress_net_return_7d>0 and candidate.net_return_3d>0
        and dd_ok
        and candidate.approved_drawdown_limit>0 and candidate.switching_cost_return>=0
        and bool(candidate.comparison_hash) and bool(candidate.risk_budget_hash))


def choose(candidates,incumbent,now,policy,weekly_review=True):
    ids=[c.variant_id for c in candidates]
    if len(set(ids))!=len(ids):raise ValueError('Duplicate candidate identity')
    current=next((c for c in candidates if c.variant_id==incumbent),None)
    if incumbent and (current is None or not eligible(current,now,policy)):
        return {'action':'stop_entries','candidate':None,'reason':'incumbent_failed_or_stale','activation':False}
    if not weekly_review:
        return {'action':'keep' if current else 'cash','candidate':incumbent,'reason':'outside_weekly_review','activation':False}
    ready=[c for c in candidates if eligible(c,now,policy)]
    if not ready:return {'action':'cash','candidate':None,'reason':'no_fresh_qualified_candidate','activation':False}
    # Scores from different windows/cost models or capital envelopes cannot be
    # compared. Callers must provide one frozen comparison cohort.
    if len({(c.comparison_hash,c.risk_budget_hash) for c in ready})!=1:
        return {'action':'keep' if current else 'cash','candidate':incumbent,'reason':'incomparable_evidence','activation':False}
    best=min(ready,key=lambda c:(-(c.sqn_7d if policy.version=='sol-sqn-v2' else c.stress_net_return_7d),c.variant_id))
    if current:
        improvement=exact(best.stress_net_return_7d)-exact(current.stress_net_return_7d)
        hurdle=(exact(policy.switch_cost_multiple)*exact(best.switching_cost_return) if policy.version=='sol-sqn-v2' else
            max(exact(policy.switch_relative_improvement)*abs(exact(current.stress_net_return_7d)),exact(policy.switch_cost_multiple)*exact(best.switching_cost_return)))
        sqn_hurdle=(policy.version=='sol-sqn-v2' and exact(best.sqn_7d)<=exact(current.sqn_7d)*(1+exact(policy.switch_relative_improvement)))
        if best.variant_id==incumbent or sqn_hurdle or improvement<=hurdle or best.net_return_3d<=current.net_return_3d:
            return {'action':'keep','candidate':incumbent,'reason':'challenger_hurdle_not_met','activation':False}
    return {'action':'propose_switch' if current else 'propose_first','candidate':best.variant_id,
            'reason':'fresh_qualified_leader','activation':False}
