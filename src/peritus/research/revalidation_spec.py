"""Fixed qualified rules on seven completed UTC days; no new search trial.

This contract cannot replace untouched validation or the prospective shadow.
Its private trusted caller must bind an original eligible release and dataset.
"""
from datetime import datetime,timedelta
import hashlib
from typing import Annotated,Literal
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field,model_validator

from peritus.research.calendar import utc,entry_cutoff
from peritus.research.evaluation_spec import fixed_bindings
from peritus.research.files import canonical
from peritus.research.policy import ResearchPolicy
from peritus.research.spec import ReplaySpec,StudySpec

WARMUP_MINUTES=245  # Same input for all rules: supported 240-minute bound +5.


class RevalidationSpec(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    version:Literal['fixed_library_revalidation_v1']='fixed_library_revalidation_v1'
    stage:Literal['weekly']='weekly'
    release_id:UUID
    release_hash:str=Field(pattern=r'^[0-9a-f]{64}$')
    source_hash:str=Field(pattern=r'^[0-9a-f]{64}$')
    strategy_config_hash:str=Field(pattern=r'^[0-9a-f]{64}$')
    period_end:datetime
    policy:ResearchPolicy
    source_spec:Annotated[ReplaySpec|StudySpec,Field(discriminator='kind')]
    candidate_role:Literal['candidate','shorter_lookback','longer_lookback']='candidate'

    @model_validator(mode='after')
    def unchanged_rules(self):
        end=utc(self.period_end)
        if end.hour or end.minute or end.second or end.microsecond:raise ValueError('Revalidation ends on a complete UTC day')
        if (self.policy.version!='sol-sqn-v2' or self.source_spec.account_currency!='SOL'
            or self.source_spec.cost_model!='native_sol_rank_budget_v2'):
            raise ValueError('Revalidation requires the fixed native SOL policy')
        if self.candidate_role!='candidate' and (not isinstance(self.source_spec,StudySpec)
            or self.source_spec.study_version!='matched_replay_stability_v2'):
            raise ValueError('Selected rule must belong to its original counted study')
        if self.bindings()['candidate'].digest!=self.strategy_config_hash:
            raise ValueError('Revalidation cannot retune its released configuration')
        if max(max(s.lookback_minutes,s.warmup_minutes) for s in self.bindings().values())>240:
            raise ValueError('Unsupported fixed-rule warmup')
        return self

    def bindings(self):return fixed_bindings(self.source_spec,self.candidate_role)
    @property
    def begins_at(self):return self.ends_at-timedelta(days=7)
    @property
    def ends_at(self):return utc(self.period_end)
    @property
    def warmup_start(self):return self.begins_at-timedelta(minutes=WARMUP_MINUTES)
    @property
    def entry_cutoff(self):return entry_cutoff(self.ends_at,self.source_spec)
    @property
    def digest(self):return hashlib.sha256(canonical(self.model_dump(mode='json'))).hexdigest()
    @property
    def kind(self):return 'fixed_revalidation'
    @property
    def name(self):return self.source_spec.name
