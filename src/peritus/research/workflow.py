"""Small deterministic research-cycle plan for the future bounded agent.

This module prepares requests and consumes trusted gate evidence. It grants no
DB, holdout, execution or capital authority. Native fixed-date reservations are
kept separate from prospective combined quote-shadow reservations.
"""
from datetime import date,datetime,timedelta,timezone
from pydantic import BaseModel,ConfigDict,model_validator

from peritus.research.gates import forward_shadow_window
from peritus.research.policy import ResearchPolicy
from peritus.research.calendar import future_window,serialized,utc


class CyclePlan(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    batch_start: date
    policy: ResearchPolicy
    validation_begins_at: datetime | None = None
    validation_frozen_at: datetime | None = None
    finalist_hash: str | None = None
    finalist_frozen_at: datetime | None = None

    @model_validator(mode='after')
    def coherent_finalist(self):
        if self.policy.version!='sol-sqn-v2':raise ValueError('Cycle plan requires the current SOL/SQN policy')
        if (self.validation_begins_at is None)!=(self.validation_frozen_at is None):raise ValueError('Incomplete validation freeze')
        if self.validation_begins_at is not None and (
            utc(self.validation_begins_at)<self.development_end
            or utc(self.validation_begins_at).time()!=datetime.min.time()
            or utc(self.validation_frozen_at)>=utc(self.validation_begins_at)):
            raise ValueError('Validation must follow development and its actual prospective freeze')
        if (self.finalist_hash is None)!=(self.finalist_frozen_at is None):raise ValueError('Incomplete finalist freeze')
        if self.finalist_hash is not None:
            if len(self.finalist_hash)!=64 or any(c not in '0123456789abcdef' for c in self.finalist_hash):raise ValueError('Invalid finalist hash')
            if self.validation_end is None or utc(self.finalist_frozen_at)<self.validation_end:raise ValueError('Calibration must follow completed actual validation')
        return self

    @property
    def begins_at(self):return datetime.combine(self.batch_start,datetime.min.time(),timezone.utc)
    @property
    def development_end(self):return self.begins_at+timedelta(days=self.policy.development_days)
    @property
    def validation_end(self):return utc(self.validation_begins_at)+timedelta(days=self.policy.validation_days) if self.validation_begins_at else None
    @property
    def shadow(self):
        return forward_shadow_window(self.validation_end,self.finalist_frozen_at) if self.finalist_frozen_at else None

    def request(self,development_gate=None,validation_gate=None,shadow_gate=None,*,now=None):
        for gate in (development_gate,validation_gate,shadow_gate):
            if gate is not None and gate['policy_hash']!=self.policy.digest:raise ValueError('Gate policy differs from frozen cycle')
        def passed(gate,stage):
            return gate is not None and gate['stage']==stage and gate['outcome']=='passed'
        if not passed(development_gate,'development'):
            return {'action':'develop_or_retire_attempt','maximum_trials':self.policy.maximum_trials,'trading_authorized':False}
        if self.validation_begins_at is None:
            if validation_gate is not None:raise ValueError('Validation evidence needs actual committed dates')
            window=future_window(max(utc(now or datetime.now(timezone.utc)),self.development_end),7)
            return {'action':'request_frozen_validation',**window,'commitment_required':True,'optimize':False,'trading_authorized':False}
        if validation_gate is None:return {'action':'wait_for_frozen_validation','begins_at':utc(self.validation_begins_at),'ends_at':self.validation_end,'optimize':False,'trading_authorized':False}
        if (validation_gate.get('evidence_begins_at')!=utc(self.validation_begins_at).isoformat()
            or validation_gate.get('evidence_ends_at')!=self.validation_end.isoformat()):raise ValueError('Validation gate differs from actual dates')
        if not passed(validation_gate,'validation'):return {'action':'retire_or_wait_for_evidence','trading_authorized':False}
        if self.finalist_hash is None:return {'action':'calibrate_on_21_days','maximum_trials':self.policy.maximum_trials,
            'evidence_windows':serialized([{'begins_at':self.begins_at,'ends_at':self.development_end},
                {'begins_at':self.validation_begins_at,'ends_at':self.validation_end}]),
            'observed_days':21,'reset_trials':False,'trading_authorized':False}
        if shadow_gate is None:return {'action':'request_combined_forward_shadow','config_hash':self.finalist_hash,**self.shadow,'trading_authorized':False}
        if (shadow_gate.get('config_hash')!=self.finalist_hash
            or shadow_gate.get('evidence_begins_at')!=self.shadow['begins_at'].isoformat()
            or shadow_gate.get('evidence_ends_at')!=self.shadow['ends_at'].isoformat()
            or not shadow_gate.get('execution_accepted') or not shadow_gate.get('operational_ok')):
            raise ValueError('Shadow evidence does not bind the frozen finalist/window/accepted execution')
        if not passed(shadow_gate,'shadow'):return {'action':'retire_or_wait_for_evidence','trading_authorized':False}
        # Even a trusted accepted shadow result only proposes the exact canary.
        return {'action':'propose_small_canary','config_hash':self.finalist_hash,'operator_activation_required':True,'trading_authorized':False}
