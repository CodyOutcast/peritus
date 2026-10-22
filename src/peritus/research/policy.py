"""Recent evidence policy and causal split planning; no execution authority."""
from datetime import date,datetime,timedelta,timezone
import hashlib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel,ConfigDict,Field

from peritus.research.files import canonical


class ResearchPolicy(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    version: Literal['recent-evidence-v1','sol-sqn-v2']
    development_days: Literal[14]
    validation_days: Literal[7]
    holdout_days: Literal[3]
    maximum_trials: int=Field(ge=1,le=10)
    minimum_batch_step_days: Literal[7]
    retest_interval_hours: Literal[24]
    evidence_max_age_hours: Literal[36]
    comparison_days: Literal[7]
    recent_confirmation_days: Literal[3]
    minimum_round_trips: int=Field(ge=1)
    minimum_mints: int=Field(ge=1)
    switch_relative_improvement: float=Field(ge=0,le=1)
    switch_cost_multiple: float=Field(ge=1,le=10)
    maximum_funded_strategies: Literal[1]
    maximum_accounts: Literal[1]
    development_sqn: float=Field(default=3,gt=0,le=20)
    development_minimum_trades: int=Field(default=100,ge=2)
    development_minimum_mints: int=Field(default=20,ge=1)
    validation_minimum_trades: int=Field(default=50,ge=2)
    validation_minimum_mints: int=Field(default=10,ge=1)
    shadow_minimum_trades: int=Field(default=20,ge=2)
    shadow_minimum_mints: int=Field(default=10,ge=1)
    maximum_drawdown: float=Field(default=.4,gt=0,le=1)
    minimum_trade_days: int=Field(default=3,ge=2)
    positive_trade_day_fraction: float=Field(default=.6,gt=0,le=1)
    neighbor_sqn_ratio: float=Field(default=.8,gt=0,le=1)

    @property
    def validation_sqn(self):return self.development_sqn/(self.development_days/self.validation_days)**.5

    def stage_minimums(self,stage):
        if stage=='development':return self.development_minimum_trades,self.development_minimum_mints,self.development_sqn
        if stage in ('validation','weekly'):return self.validation_minimum_trades,self.validation_minimum_mints,self.validation_sqn
        if stage in ('holdout','shadow'):return self.shadow_minimum_trades,self.shadow_minimum_mints,None
        raise ValueError('Unknown SQN evaluation stage')

    @property
    def digest(self):return hashlib.sha256(canonical(self.model_dump())).hexdigest()


def load_policy(config=None):
    path=(Path(config) if config else Path(__file__).resolve().parents[3]/'config')/'research/policy.json'
    return ResearchPolicy.model_validate_json(path.read_text())


def split_plan(start:date,policy:ResearchPolicy):
    begin=datetime.combine(start,datetime.min.time(),timezone.utc)
    development_end=begin+timedelta(days=policy.development_days)
    validation_end=development_end+timedelta(days=policy.validation_days)
    return {'starts_at':begin,'development_end':development_end,'validation_end':validation_end,
            'holdout_end':validation_end+timedelta(days=policy.holdout_days),'scope':'plan_only'}


