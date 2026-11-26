"""Frozen chronological execution contract; does not grant access or capital."""
from datetime import date,datetime,timedelta,timezone
import hashlib
from typing import Annotated,Literal
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field,model_validator,model_serializer

from peritus.research.files import canonical
from peritus.research.spec import ReplaySpec,StudySpec
from peritus.research.policy import ResearchPolicy,load_policy
from peritus.research.calendar import utc,entry_cutoff


def fixed_bindings(source,candidate_role):
    """Keep the original counted references when testing a frozen selection."""
    if isinstance(source,StudySpec):
        from peritus.engine.study import reference_specs
        refs=reference_specs(source)
        return {'candidate':refs[candidate_role],**{r:refs[r] for r in ('simple_momentum','uniform_top_n')}}
    return {'candidate':source}


class EvaluationSpec(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    version: Literal['chronological_execution_v1','chronological_execution_v2','chronological_execution_v3','chronological_execution_v4']='chronological_execution_v1'
    stage: Literal['development','validation','holdout']
    forward_shadow_start: datetime | None = None
    finalist_frozen_at: datetime | None = None
    validation_begins_at: datetime | None = None
    validation_frozen_at: datetime | None = None
    validation_program_id: UUID | None = None
    validation_sealed_at: datetime | None = None
    validation_windows: list[dict[str,datetime]] | None = None
    actual_development_end: datetime | None = None
    batch_id: UUID
    commitment_id: UUID
    source_run_id: UUID
    batch_start: date
    source_hash: str=Field(pattern=r'^[0-9a-f]{64}$')
    policy: ResearchPolicy=Field(default_factory=load_policy)
    source_spec: Annotated[ReplaySpec|StudySpec,Field(discriminator='kind')]
    candidate_role: Literal['candidate','shorter_lookback','longer_lookback']='candidate'

    @model_validator(mode='after')
    def frozen_candidate(self):
        source=self.source_spec
        if isinstance(source,StudySpec) and source.study_version=='matched_depth_replay_v1':
            raise ValueError('Matched depth protocol is exploratory development only; no registered stability/promotion evidence')
        development_end=datetime.combine(self.batch_start,datetime.min.time(),timezone.utc)+timedelta(days=14)
        if self.version=='chronological_execution_v4':
            from peritus.research.calendar import windows
            selected=windows(self.validation_windows,168)
            if (self.actual_development_end is None or utc(self.actual_development_end)<development_end
                or self.validation_begins_at is None or utc(self.validation_begins_at)!=selected[0]['begins_at']
                or any(t.time()!=datetime.min.time() for w in selected for t in w.values())):
                raise ValueError('Eligible historical OOS requires exact full UTC days and actual development end')
            development_end=utc(self.actual_development_end)
        elif self.validation_windows is not None or self.actual_development_end is not None:
            raise ValueError('Original calendars cannot acquire eligible-day windows')
        if self.version in ('chronological_execution_v2','chronological_execution_v3','chronological_execution_v4'):
            if self.stage=='holdout' and self.forward_shadow_start is None:raise ValueError('Actual shadow dates are required')
            if (self.validation_begins_at is None or self.validation_frozen_at is None
                or utc(self.validation_begins_at)<development_end
                or utc(self.validation_begins_at).time()!=datetime.min.time()
                or (self.version=='chronological_execution_v2' and utc(self.validation_frozen_at)>=utc(self.validation_begins_at))
                or source.account_currency!='SOL' or self.policy.version!='sol-sqn-v2'):
                raise ValueError('Actual validation requires a prospective UTC freeze')
            if self.version in ('chronological_execution_v3','chronological_execution_v4') and (self.validation_program_id is None
                or self.validation_sealed_at is None or utc(self.validation_sealed_at)>utc(self.validation_frozen_at)):
                raise ValueError('Historical OOS requires a protected program sealed before candidate selection')
        elif self.validation_begins_at is not None or self.validation_frozen_at is not None:
            raise ValueError('Historical calendar cannot acquire new validation dates')
        if self.version not in ('chronological_execution_v3','chronological_execution_v4') and (self.validation_program_id is not None or self.validation_sealed_at is not None):
            raise ValueError('Original calendars cannot acquire a historical seal')
        if (self.forward_shadow_start is None)!=(self.finalist_frozen_at is None):raise ValueError('Incomplete prospective shadow freeze')
        if self.forward_shadow_start is not None:
            start=self.forward_shadow_start;freeze=self.finalist_frozen_at
            lower=self.validation_end
            if (self.stage!='holdout' or self.policy.version!='sol-sqn-v2' or source.account_currency!='SOL'
                or start.tzinfo is None or freeze.tzinfo is None or start<lower or start<=freeze
                or start.astimezone(timezone.utc).time()!=datetime.min.time()):
                raise ValueError('Invalid prospective combined shadow window')
            if self.version in ('chronological_execution_v2','chronological_execution_v3','chronological_execution_v4') and utc(freeze)<lower:
                raise ValueError('Final calibration follows all actual validation days')
        if isinstance(source,StudySpec) and source.selection_role!='candidate':
            raise ValueError('Source run must retain its original primary configuration')
        if self.candidate_role!='candidate' and (
            not isinstance(source,StudySpec) or source.study_version!='matched_replay_stability_v2'):
            raise ValueError('A neighbor must belong to the frozen v2 source run')
        if source.conversion_spread_bps>500 or source.uncertain_friction_bps>500 or source.network_fee_lamports>50000000:
            raise ValueError('Evaluation requires room for every doubled-cost treatment')
        return self

    @property
    def begins_at(self):
        if self.forward_shadow_start is not None:return self.forward_shadow_start.astimezone(timezone.utc)
        if self.stage=='validation' and self.validation_begins_at is not None:return utc(self.validation_begins_at)
        day={'development':0,'validation':14,'holdout':21}[self.stage]
        return datetime.combine(self.batch_start,datetime.min.time(),timezone.utc)+timedelta(days=day)

    @property
    def ends_at(self):
        if self.stage=='validation' and self.version=='chronological_execution_v4':return utc(self.validation_windows[-1]['ends_at'])
        return self.begins_at+timedelta(days={'development':14,'validation':7,'holdout':3}[self.stage])

    @property
    def validation_end(self):
        if self.version=='chronological_execution_v4':return utc(self.validation_windows[-1]['ends_at'])
        return (utc(self.validation_begins_at)+timedelta(days=7) if self.validation_begins_at is not None else
            datetime.combine(self.batch_start,datetime.min.time(),timezone.utc)+timedelta(days=21))

    @model_serializer(mode='wrap')
    def historical_shape(self,handler):
        # Preserve byte identity for immutable v1 assignments/results. New keys
        # belong only to the new version; old frozen workers remain readable.
        value=handler(self)
        if self.version=='chronological_execution_v1':
            value.pop('validation_begins_at',None);value.pop('validation_frozen_at',None)
        if self.version not in ('chronological_execution_v3','chronological_execution_v4'):
            value.pop('validation_program_id',None);value.pop('validation_sealed_at',None)
        if self.version=='chronological_execution_v4' and self.validation_windows is not None:
            from peritus.research.calendar import serialized
            value['validation_windows']=serialized(self.validation_windows)
        if self.version!='chronological_execution_v4':
            value.pop('validation_windows',None);value.pop('actual_development_end',None)
        return value

    def bindings(self):
        # Fixed references stay exactly those counted in the source study. A
        # selected neighbor retains its own lookback; do not silently change the
        # references, create fresh uncounted variants, or intersect future cohorts.
        return fixed_bindings(self.source_spec,self.candidate_role)

    @property
    def warmup_start(self):
        if self.stage=='validation' and self.version=='chronological_execution_v4':return self.begins_at
        minutes=max(max(s.warmup_minutes,s.lookback_minutes) for s in self.bindings().values())+5
        return self.begins_at-timedelta(minutes=minutes)

    @property
    def entry_cutoff(self):
        # Common ex-ante cutoff for every treatment/reference. Allow the complete
        # entry timeout, planned holding clock, exit delay and both sampled
        # endpoint tolerances. A failed sell may still persist past the boundary;
        # its tokens/rent/zero recovery remain in the book.
        return entry_cutoff(self.ends_at,self.source_spec)

    @property
    def digest(self):return hashlib.sha256(canonical(self.model_dump(mode='json'))).hexdigest()
