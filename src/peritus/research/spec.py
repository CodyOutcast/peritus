"""Frozen exploratory hypothesis. It cannot authorize a trading workflow."""
import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator, field_serializer, AliasChoices

SimpleFeature=Literal['residual_momentum','momentum','price_reversal','steady_return_fraction',
    'low_volatility','downside_resilience','trend_acceleration',
    'price_path_efficiency','range_position','physical_depth_growth']
ActivityFeature=Literal['observed_activity_imbalance','observed_activity_intensity']
ReviewedFeature=Literal[SimpleFeature,ActivityFeature,'depth_deficit_avoidance','rank_blend']


class BlendComponent(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)
    feature:SimpleFeature
    weight:Literal[-2,-1,1,2]

    @field_validator('weight',mode='before')
    @classmethod
    def integer_weight(cls,value):
        if type(value) is not int:raise ValueError('A fixed integer blend weight is required')
        return value


def canonical_components(components):
    from math import gcd
    if not 2<=len(components)<=3 or len({c.feature for c in components})!=len(components):
        raise ValueError('A reviewed blend requires two or three distinct simple calculations')
    divisor=0
    for component in components:divisor=gcd(divisor,abs(component.weight))
    return tuple(BlendComponent(feature=c.feature,weight=c.weight//divisor) for c in sorted(components,key=lambda c:c.feature))


class DepthProtocol(BaseModel):
    """One reviewed, non-tunable causal matching design; no outcome fitting."""
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)
    version: Literal['age_depth_deficit_pairs_v1']='age_depth_deficit_pairs_v1'
    baseline: Literal['initial_half_median_sol']='initial_half_median_sol'
    age_depth_adjustment: Literal['current_log_change_ols_age_initial_depth']='current_log_change_ols_age_initial_depth'
    persistence: Literal['last_third_all_observations']='last_third_all_observations'
    deficit_ratio: Literal[0.9]=0.9
    stable_ratio: Literal[0.95]=0.95
    minimum_pre_entry_price_ratio: Literal[0.99]=0.99
    log_age_caliper: Literal[0.2]=0.2
    log_initial_depth_caliper: Literal[0.2]=0.2
    log_price_change_caliper: Literal[0.01]=0.01
    minimum_pairs: Literal[5]=5
    matching: Literal['stable_score_then_nearest_unused_deficit']='stable_score_then_nearest_unused_deficit'


class OpportunityPolicy(BaseModel):
    """Versioned formation-time eligibility and abstention, not a return forecast."""
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)
    version: Literal['executable_opportunity_v1']='executable_opportunity_v1'
    market_condition: Literal['unconditional','positive_cohort_median']='unconditional'
    individual_condition: Literal['unconditional','positive_signal']='unconditional'
    age_band: Literal['all','through_two_hours','after_two_hours']='all'


class MomentumSpec(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    name: str=Field(pattern=r'^[a-z][a-z0-9_]{1,63}$')
    mechanism: str=Field(min_length=20,max_length=2000)
    falsifier: str=Field(min_length=20,max_length=2000)
    signal_currency: Literal['USDC','SOL']='USDC'
    feature: ReviewedFeature
    components:tuple[BlendComponent,...]|None=Field(default=None,min_length=2,max_length=3,exclude_if=lambda value:value is None)
    depth_protocol: DepthProtocol | None=Field(default=None,exclude_if=lambda value:value is None)
    opportunity_policy: OpportunityPolicy | None=Field(default=None,exclude_if=lambda value:value is None)
    lookback_minutes: int=Field(ge=1,le=240)
    horizon_minutes: int=Field(ge=5,le=60)
    warmup_minutes: int=Field(ge=1,le=240)
    minimum_age_minutes: int=Field(ge=0,le=10080)
    decision_minutes: int=Field(ge=1,le=60)
    minimum_names: int=Field(ge=5,le=200)
    direction: Literal['long_only']
    top_n: int=Field(ge=1,le=5)
    observation_max_age_seconds: int=Field(ge=60,le=300)
    entry_delay_seconds: int=Field(ge=1,le=60)
    endpoint_tolerance_seconds: int=Field(ge=1,le=120)
    maximum_trials: int=Field(ge=1,le=10)
    development_only: Literal[True]

    @field_serializer('components')
    def serialized_components(self,value):
        return [component.model_dump() for component in value] if value is not None else None

    @model_validator(mode='after')
    def causal_history(self):
        if self.opportunity_policy is not None and (self.signal_currency!='SOL' or self.feature=='depth_deficit_avoidance'):
            raise ValueError('Opportunity policy requires native SOL and an ordinary reviewed signal')
        if self.feature in ('observed_activity_imbalance','observed_activity_intensity') and self.opportunity_policy is None:
            raise ValueError('Observed activity requires the reviewed executable opportunity protocol')
        if self.feature=='rank_blend':
            if self.components is None:raise ValueError('Reviewed blend components required')
            object.__setattr__(self,'components',canonical_components(self.components))
        elif self.components is not None:raise ValueError('Components belong only to the reviewed rank blend')
        if self.feature=='depth_deficit_avoidance':
            if self.depth_protocol is None or self.signal_currency!='SOL' or self.lookback_minutes<15 or self.horizon_minutes!=15:
                raise ValueError('Depth matching requires the reviewed protocol, native SOL, at least fifteen-minute history and the fixed fifteen-minute horizon')
        elif self.depth_protocol is not None:
            raise ValueError('Depth protocol belongs only to the reviewed depth feature')
        if self.warmup_minutes<self.lookback_minutes:
            raise ValueError('Warmup must include the complete lookback')
        if 60%self.decision_minutes:
            raise ValueError('Decision interval must divide a UTC hour')
        return self

    @property
    def digest(self):
        return hashlib.sha256(json.dumps(self.model_dump(),sort_keys=True,separators=(',',':')).encode()).hexdigest()


class ScreenSpec(MomentumSpec):
    minimum_complete_decisions: int=Field(ge=1,le=100000)


class EdgeCostPolicy(BaseModel):
    """Fixed diagnostic reservation and native SOL execution assumptions, not a portfolio."""
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)
    version: Literal['independent_native_round_trips_v1']='independent_native_round_trips_v1'
    reservation_lamports: Literal[100_000_000]=100_000_000
    network_fee_lamports: Literal[50_000]=50_000
    account_rent_lamports: Literal[3_000_000]=3_000_000
    uncertain_friction_bps: Literal[50]=50
    maximum_pool_participation_bps: Literal[100]=100
    maximum_entry_cost_bps: Literal[1000]=1000
    maximum_operation_lamports: Literal[1_000_000_000]=1_000_000_000
    exit_delay_seconds: Literal[15]=15


class EdgeScreenSpec(ScreenSpec):
    kind: Literal['factor_screen']='factor_screen'
    cost_model: Literal['independent_native_round_trips_v1']='independent_native_round_trips_v1'
    account_currency: Literal['SOL']='SOL'
    edge_costs: EdgeCostPolicy=Field(default_factory=EdgeCostPolicy)
    opportunity_policy: OpportunityPolicy=Field(default_factory=OpportunityPolicy)


def parse_screen(value):
    return (EdgeScreenSpec if 'edge_costs' in value else ScreenSpec).model_validate(value)


class ReplaySpec(MomentumSpec):
    kind: Literal['portfolio_replay']
    cost_model: Literal['reference_conversion_fixed_costs_v1','native_sol_rank_budget_v2']
    account_currency: Literal['USDC','SOL']='USDC'
    token_allocation_bps: int=Field(strict=True,ge=1,le=2000,default=2000)
    normalization: Literal['linear_rank','equal_weight','positive_score']='linear_rank'
    maximum_drawdown_bps: int=Field(strict=True,ge=1,le=4000,default=4000)
    initial_cash_units: int=Field(validation_alias=AliasChoices('initial_cash_units','initial_cash_micros'),strict=True,ge=1000000,le=10**12)
    position_budget_units: int=Field(validation_alias=AliasChoices('position_budget_units','position_budget_micros'),strict=True,ge=0,le=10**11)
    minimum_cash_units: int=Field(validation_alias=AliasChoices('minimum_cash_units','minimum_cash_micros'),strict=True,ge=100000,le=10**11)
    maximum_operation_lamports: int=Field(strict=True,ge=1000000,le=10**11)
    network_fee_lamports: int=Field(strict=True,ge=1,le=10**8)
    account_rent_lamports: int=Field(strict=True,ge=1,le=10**8)
    conversion_spread_bps: int=Field(strict=True,ge=0,le=1000)
    uncertain_friction_bps: int=Field(strict=True,ge=0,le=1000)
    maximum_entry_cost_bps: int=Field(strict=True,ge=1,le=5000)
    maximum_pool_participation_bps: int=Field(strict=True,ge=1,le=1000)
    order_timeout_seconds: int=Field(strict=True,ge=60,le=600)
    exit_delay_seconds: int=Field(strict=True,ge=1,le=60)
    exit_retry_seconds: int=Field(strict=True,ge=1,le=300)
    cooldown_minutes: int=Field(strict=True,ge=0,le=1440)
    rejection_bps: int=Field(strict=True,ge=0,le=10000)
    rejection_seed: str=Field(min_length=1,max_length=100)
    depth_bps: int=Field(strict=True,ge=1000,le=10000)
    minimum_round_trips: int=Field(strict=True,ge=1,le=100000)

    @model_validator(mode='before')
    @classmethod
    def explicit_account_units(cls,value):
        if isinstance(value,dict) and value.get('cost_model')=='native_sol_rank_budget_v2' and any(
            key in value for key in ('initial_cash_micros','position_budget_micros','minimum_cash_micros')):
            raise ValueError('Native SOL cash must use explicit lamport account-unit fields')
        return value

    @model_validator(mode='after')
    def paper_budget(self):
        if self.feature=='depth_deficit_avoidance' and self.cost_model!='native_sol_rank_budget_v2':
            raise ValueError('Depth books require the reviewed native SOL cost and allocation model')
        if self.cost_model=='native_sol_rank_budget_v2':
            if self.account_currency!='SOL' or self.signal_currency!='SOL' or self.conversion_spread_bps!=0:
                raise ValueError('Native SOL books require SOL cash and zero conversion spread')
            if self.position_budget_units!=0:
                raise ValueError('Native SOL budgets are normalized fractions, not fixed per-position cash')
            if self.minimum_cash_units>=self.initial_cash_units:
                raise ValueError('Gas reserve exceeds initial cash')
        elif self.account_currency!='USDC':
            raise ValueError('Legacy conversion model requires USDC cash')
        elif self.position_budget_units*self.top_n+self.minimum_cash_units>self.initial_cash_units:
            raise ValueError('Simulated position budgets exceed initial cash')
        if self.network_fee_lamports+self.account_rent_lamports>=self.maximum_operation_lamports:
            raise ValueError('Operation limit cannot cover costs and inventory')
        return self


class StudySpec(ReplaySpec):
    kind: Literal['replay_study']
    study_version: Literal['matched_replay_stress_v1','matched_replay_stability_v2','matched_depth_replay_v1']
    selection_role: Literal['candidate','simple_momentum','uniform_top_n','shorter_lookback','longer_lookback','matched_depth_deficit']

    @model_validator(mode='after')
    def fixed_study_baseline(self):
        if self.study_version=='matched_depth_replay_v1':
            if (self.feature!='depth_deficit_avoidance' or self.maximum_trials<4
                or self.selection_role in ('shorter_lookback','longer_lookback')):
                raise ValueError('Depth study requires its reviewed feature and all four counted books')
        elif self.feature=='depth_deficit_avoidance' or self.selection_role=='matched_depth_deficit':
            raise ValueError('Depth study/reference requires the registered matched depth protocol')
        if self.rejection_bps!=0 or self.depth_bps!=10000:
            raise ValueError('Study requires an unstressed baseline')
        if self.maximum_trials<3:
            raise ValueError('Study must budget all three selection configurations')
        if self.study_version=='matched_replay_stress_v1' and self.selection_role in ('shorter_lookback','longer_lookback'):
            raise ValueError('Stability configurations require the v2 protocol')
        if self.study_version=='matched_replay_stability_v2':
            if self.maximum_trials<5:
                raise ValueError('Stability study must budget all five configurations')
            if self.selection_role in ('candidate','simple_momentum','uniform_top_n') and not (
                6<=self.lookback_minutes<=235 and self.lookback_minutes+5<=self.warmup_minutes):
                raise ValueError('Stability requires both five-minute neighbors inside the same warmup')
        if self.conversion_spread_bps>500 or self.uncertain_friction_bps>500 or self.network_fee_lamports>50000000:
            raise ValueError('Study must allow the complete doubled-friction treatment')
        return self
