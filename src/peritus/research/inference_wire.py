"""Finite inference transport. No provider key, SQL, evaluator or file action."""
from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import Field,model_validator

from peritus.research.files import canonical
from peritus.research.model_protocol import MAX_OUTPUT_TOKENS
from peritus.research.tool_contracts import Request,ToolDecision,DeepSearch
from peritus.research.inference_contracts import ResearchReview
from peritus.research.ideation import StrategyDrafts

VERSION='research_inference_v1'
SOCKET_PATH=Path('/run/peritus-inference/model.sock')
REQUEST_LIMIT=65536
REPLY_LIMIT=65536
CALL_TIMEOUT=900
CONTRACTS={'tool_decision':ToolDecision,'research_review':ResearchReview,'strategy_drafts':StrategyDrafts}


class WebEnvelope(Request):
    version:Literal['research_web_v2']='research_web_v2'
    operation_id:UUID
    cycle_id:UUID
    decision:int=Field(ge=0,lt=8)
    request:DeepSearch


class WebReply(Request):
    version:Literal['research_web_v2']='research_web_v2'
    operation_id:UUID
    status:Literal['completed','busy','waiting','failed','unavailable']
    result:dict|None=None
    code:str|None=Field(default=None,max_length=64)
    retry_at:datetime|None=None
    trading_authorized:Literal[False]=False
    qualification_eligible:Literal[False]=False

    @model_validator(mode='after')
    def coherent(self):
        if (self.status=='completed')!=(self.result is not None):raise ValueError('Web reply state inconsistent')
        if self.retry_at is not None and self.retry_at.tzinfo is None:raise ValueError('Web deadline requires timezone')
        return self


class Message(Request):
    role:Literal['user','assistant']
    content:str=Field(min_length=1,max_length=32768)


class Envelope(Request):
    version:Literal['research_inference_v1']=VERSION
    operation_id:UUID
    contract:Literal['tool_decision','research_review','strategy_drafts']
    profile:Literal['routine','research','review']
    messages:list[Message]=Field(min_length=1,max_length=30)
    max_tokens:int|None=Field(default=None,ge=1,le=MAX_OUTPUT_TOKENS)
    cycle_id:UUID|None=None
    decision:int|None=Field(default=None,ge=0,le=11)

    @model_validator(mode='after')
    def scope(self):
        if (self.cycle_id is None)!=(self.decision is None):raise ValueError('Incomplete graph operation binding')
        if self.decision is not None and (self.decision>=8)!=(self.contract=='research_review'):
            raise ValueError('Graph proposal/review allowance mismatch')
        if (self.contract=='research_review')!=(self.profile=='review'):raise ValueError('Reviewed profile/contract pair required')
        if self.contract=='strategy_drafts' and (self.profile!='research' or self.decision not in (None,0)):
            raise ValueError('Independent invention uses the original first research decision')
        if len(canonical([message.model_dump() for message in self.messages]))>44*1024:raise ValueError('Inference context exceeds byte bound')
        return self


class Provenance(Request):
    provider:Literal['deepinfra','deepseek']
    model:str=Field(min_length=1,max_length=128)
    profile:Literal['routine','research','review']
    request_id:UUID
    response_contract_hash:str=Field(pattern='^[0-9a-f]{64}$')
    release_sha256:str=Field(pattern='^[0-9a-f]{64}$')


class Reply(Request):
    version:Literal['research_inference_v1']=VERSION
    operation_id:UUID
    contract:Literal['tool_decision','research_review','strategy_drafts']
    status:Literal['completed','busy','waiting','failed','unavailable']
    result:dict|None=None
    provenance:Provenance|None=None
    code:Literal['model_busy','model_deferred','budget_exhausted','model_failed','model_unavailable','model_timeout']|None=None
    retry_at:datetime|None=None
    scope:Literal['untrusted_model_proposal']
    trading_authorized:bool
    qualification_eligible:bool

    @model_validator(mode='after')
    def scope_and_state(self):
        if self.trading_authorized is not False or self.qualification_eligible is not False:raise ValueError('Model inference cannot grant authority')
        if self.retry_at is not None and self.retry_at.tzinfo is None:raise ValueError('Inference retry deadline needs a timezone')
        if self.status=='completed':
            if self.result is None or self.provenance is None or self.code is not None or self.retry_at is not None:raise ValueError('Incomplete inference result')
        elif self.result is not None or self.provenance is not None or self.code not in {
            'busy':('model_busy',),'waiting':('model_deferred','budget_exhausted'),
            'failed':('model_failed',),'unavailable':('model_unavailable','model_timeout')}[self.status]:
            raise ValueError('Inconsistent inference status')
        if self.status!='waiting' and self.retry_at is not None:raise ValueError('Only waiting inference has a retry time')
        return self
