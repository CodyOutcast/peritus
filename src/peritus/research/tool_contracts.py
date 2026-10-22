"""Finite text/JSON requests for the bounded research agent; no code or paths."""
from typing import Annotated,Literal,Union
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field,TypeAdapter,model_validator


class Request(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)


class Catalog(Request):
    action:Literal['search_catalog']
    query:str=Field(default='',max_length=120)
    limit:int=Field(default=10,ge=1,le=20)


class ReadCandidate(Request):
    action:Literal['read_candidate']
    variant_id:UUID


class Parameters(Request):
    feature:Literal['momentum','residual_momentum']
    lookback_minutes:int=Field(ge=1,le=240)
    horizon_minutes:int=Field(ge=5,le=60)
    top_n:int=Field(ge=1,le=5)


class RegisterCandidate(Request):
    action:Literal['register_candidate']
    analysis:Literal['portfolio_replay','replay_stability']
    parameters:Parameters

    @model_validator(mode='after')
    def neighbors(self):
        if self.analysis=='replay_stability' and not 6<=self.parameters.lookback_minutes<=235:
            raise ValueError('Stability requires both five-minute neighbors')
        return self


class SubmitRun(Request):
    action:Literal['submit_run']
    variant_id:UUID
    batch_id:UUID
    period:Literal['development','calibration']='development'


class ReadJob(Request):
    action:Literal['read_job']
    job_id:UUID


class ReadRun(Request):
    action:Literal['read_run']
    run_id:UUID
    section:Literal['summary','comparisons','robustness','attribution']='summary'
    case:Literal['baseline','double_friction','delay_5s','delay_15s','delay_30s','reject_20pct',
        'half_depth','liquidity_loss','stale_feed','unsellable_inventory']='baseline'
    role:Literal['candidate','simple_momentum','uniform_top_n','shorter_lookback','longer_lookback']='candidate'


class Note(Request):
    action:Literal['record_note']
    idea_id:UUID
    variant_id:UUID|None=None
    kind:Literal['hypothesis','finding','falsifier','limitation','source_review']
    text:str=Field(min_length=10,max_length=4000)
    run_id:UUID|None=None


class ReadNotes(Request):
    action:Literal['read_notes']
    idea_id:UUID
    limit:int=Field(default=10,ge=1,le=20)
    query:str=Field(default='',max_length=120)
    variant_id:UUID|None=None


class Advance(Request):
    action:Literal['propose_advancement']
    run_id:UUID
    stage:Literal['validation','calibration','combined_shadow','canary','retire']
    rationale:str=Field(min_length=20,max_length=2000)


class ReadSource(Request):
    action:Literal['read_source']
    source_id:UUID
    offset:int=Field(default=0,ge=0,le=2097152)
    limit:int=Field(default=4000,ge=256,le=4000)


ToolRequest=Annotated[Union[Catalog,ReadCandidate,RegisterCandidate,SubmitRun,ReadJob,ReadRun,
    Note,ReadNotes,Advance,ReadSource],Field(discriminator='action')]
TOOL_REQUEST=TypeAdapter(ToolRequest)


class ToolDecision(Request):
    request:ToolRequest
    rationale:str=Field(min_length=10,max_length=1000)
