"""Finite text/JSON requests for the bounded research agent; no code or paths."""
from typing import Annotated,Literal,Union
from uuid import UUID
from urllib.parse import urlsplit
import ipaddress

from pydantic import BaseModel,ConfigDict,Field,TypeAdapter,model_validator,model_serializer,field_serializer
from peritus.research.spec import ReviewedFeature,BlendComponent,canonical_components,OpportunityPolicy


class Request(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)

PlanningHorizon=Literal[5,10,15,20,30,60]

class Catalog(Request):
    action:Literal['search_catalog']
    query:str=Field(default='',max_length=120)
    limit:int=Field(default=10,ge=1,le=20)


class ResearchContext(Request):
    action:Literal['read_research_context']


class ReadMemory(Request):
    action:Literal['read_research_memory']
    query:str=Field(min_length=3,max_length=120)
    limit:int=Field(default=5,strict=True,ge=1,le=10)
    note_id:UUID|None=Field(default=None,exclude_if=lambda value:value is None,
        description='Retrieve this exact hypothesis card before reading it; omitted for ordinary shared-memory search.')


class ReadMemoryEvidence(Request):
    action:Literal['read_memory_evidence']
    memory_call_id:UUID
    run_id:UUID


class ReadSignalSimilarity(Request):
    action:Literal['read_signal_similarity']
    memory_call_id:UUID
    left_run_id:UUID
    right_run_id:UUID


class ReadHypothesisCard(Request):
    action:Literal['read_hypothesis_card']
    memory_call_id:UUID
    note_id:UUID


class CausalInput(Request):
    name:str=Field(min_length=2,max_length=80)
    available_before_decision:str=Field(min_length=10,max_length=240)


class DraftSelection(Request):
    draft_note_id:UUID
    selection_reason:str=Field(min_length=20,max_length=500)
    material_difference:str=Field(min_length=20,max_length=500)


class HypothesisCard(Request):
    version:Literal['research_hypothesis_v1']='research_hypothesis_v1'
    title:str=Field(min_length=5,max_length=120)
    origin:Literal['external_claim','development_result','model_conjecture','operator_conjecture']
    mechanism:str=Field(min_length=30,max_length=1000)
    prediction:str=Field(min_length=20,max_length=600)
    direction:Literal['positive','negative','conditional']
    horizon_minutes:int=Field(strict=True,ge=5,le=60)
    required_inputs:list[CausalInput]=Field(min_length=1,max_length=6)
    falsifier:str=Field(min_length=30,max_length=800)
    closest_ideas:list[UUID]=Field(min_length=1,max_length=4)
    relationship:str=Field(min_length=20,max_length=600)
    source_ids:list[UUID]=Field(default_factory=list,max_length=4)
    development_run_ids:list[UUID]=Field(default_factory=list,max_length=2)
    operator_idea_id:UUID|None=None
    limitations:str=Field(min_length=10,max_length=600)
    invention:DraftSelection|None=Field(default=None,exclude_if=lambda value:value is None)

    @model_validator(mode='after')
    def evidence(self):
        for rows in (self.closest_ideas,self.source_ids,self.development_run_ids):
            if len(rows)!=len(set(rows)):raise ValueError('Duplicate hypothesis reference')
        if self.origin=='external_claim' and not self.source_ids:raise ValueError('External hypothesis requires original sources')
        if self.origin=='development_result' and not self.development_run_ids:raise ValueError('Development hypothesis requires original runs')
        if (self.origin=='operator_conjecture')!=(self.operator_idea_id is not None):raise ValueError('Operator conjecture requires original declared idea')
        return self


class ProposeHypothesis(Request):
    action:Literal['propose_hypothesis']
    memory_call_id:UUID
    card:HypothesisCard


class ReviewPacket(Request):
    action:Literal['read_review_packet']
    run_id:UUID


class PrepareDeepSearch(Request):
    action:Literal['prepare_deep_search']
    memory_call_id:UUID
    idea_id:UUID
    gap:Literal['mechanism_support','opposing_evidence','market_transfer','causal_data','incremental_prediction']
    question:str=Field(min_length=30,max_length=1000)


class DeepSearch(Request):
    action:Literal['deep_search']
    prepared_call_id:UUID


class FetchWeb(Request):
    action:Literal['fetch_web']
    url:str=Field(min_length=10,max_length=2048)

    @model_validator(mode='after')
    def public_reference(self):
        value=urlsplit(self.url);host=value.hostname or ''
        if (value.scheme!='https' or value.username or value.password or value.port not in (None,443)
            or value.query or value.fragment or '.' not in host or host.endswith(('.local','.localhost','.internal'))):
            raise ValueError('Public HTTPS source without credentials/query required')
        try:ipaddress.ip_address(host)
        except ValueError:return self
        raise ValueError('Literal network addresses are not research sources')


class RetainWeb(Request):
    action:Literal['retain_web_sources']
    operation_id:UUID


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


class ExperimentParameters(Parameters):
    feature:ReviewedFeature
    components:tuple[BlendComponent,...]|None=Field(default=None,min_length=2,max_length=3,exclude_if=lambda value:value is None)
    lookback_minutes:Literal[5,10,15,20,30,60,120,240]=Field(
        description='For edge screens use 10,15,20,30,60,120. Five is diagnostic only. 240 is legacy replay only.')
    horizon_minutes:PlanningHorizon
    opportunity_policy:OpportunityPolicy|None=Field(default=None,exclude_if=lambda value:value is None)

    @field_serializer('components')
    def serialized_components(self,value):
        return [component.model_dump() for component in value] if value is not None else None

    @model_validator(mode='after')
    def blend(self):
        if self.feature=='rank_blend':
            if self.components is None:raise ValueError('Reviewed blend components required')
            object.__setattr__(self,'components',canonical_components(self.components))
        elif self.components is not None:raise ValueError('Components belong only to the reviewed rank blend')
        return self


class ProposeExperiment(Request):
    action:Literal['propose_experiment']
    memory_call_id:UUID
    hypothesis_card_id:UUID
    purpose:Literal['exploration','improvement']
    analysis:Literal['portfolio_replay','replay_stability','replay_depth_match','edge_screen']
    parameters:ExperimentParameters
    unresolved_question:str=Field(min_length=30,max_length=800)
    incremental_prediction:str=Field(default='',max_length=800)
    comparison_call_id:UUID|None=None
    screen_run_id:UUID|None=Field(default=None,exclude_if=lambda value:value is None)

    @model_validator(mode='after')
    def neighbors(self):
        if self.analysis=='edge_screen':
            p=self.parameters
            if p.lookback_minutes+5>240:
                raise ValueError('Edge screen warm-up exceeds the reviewed limit')
            if (p.feature in ('low_volatility','downside_resilience') and p.opportunity_policy
                    and p.opportunity_policy.individual_condition=='positive_signal'):
                raise ValueError('Nonpositive path scores cannot pass a strict positive signal gate')
            # Both ranks use the same cohort and tie handling. A difference of
            # equal weights is identically zero, even when division rounds.
            weights={c.feature:c.weight for c in p.components or ()}
            if 'momentum' in weights and 'price_reversal' in weights:
                net=weights['momentum']-weights['price_reversal']
                if not net or len(weights)==2:
                    raise ValueError('Inverse ranks reduce this blend to fewer than two independent components')
        if self.analysis=='replay_stability' and not 6<=self.parameters.lookback_minutes<=235:
            raise ValueError('Stability requires both five-minute neighbors')
        if (self.analysis=='replay_depth_match') != (self.parameters.feature=='depth_deficit_avoidance'):
            raise ValueError('Depth feature requires its four-book matched depth analysis')
        if self.analysis=='replay_depth_match' and (self.parameters.lookback_minutes<15 or self.parameters.horizon_minutes!=15):
            raise ValueError('Depth matching requires at least fifteen-minute history and the fixed fifteen-minute horizon')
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
    role:Literal['candidate','simple_momentum','uniform_top_n','shorter_lookback','longer_lookback','matched_depth_deficit']='candidate'


class Note(Request):
    action:Literal['record_note']
    idea_id:UUID
    variant_id:UUID|None=None
    kind:Literal['hypothesis','finding','falsifier','limitation','source_review']
    text:str=Field(min_length=10,max_length=4000)
    run_id:UUID|None=None


class ModelNote(Note):
    # Models declare hypotheses through the structured, receipt-bound card.
    # Retain Note's historical/manual shape for original tool-call readers.
    kind:Literal['finding','falsifier','limitation','source_review']


class ReadNotes(Request):
    action:Literal['read_notes']
    idea_id:UUID
    limit:int=Field(default=10,ge=1,le=20)
    query:str=Field(default='',max_length=120)
    variant_id:UUID|None=None
    kind:Literal['hypothesis','finding','falsifier','limitation','source_review']|None=None
    note_id:UUID|None=Field(default=None,exclude_if=lambda value:value is None)

    @model_serializer(mode='wrap')
    def original_optional_shape(self,handler):
        value=handler(self)
        # New scoped filtering must not change an old stable tool-call request
        # when the optional filter was never supplied.
        if self.kind is None:value.pop('kind',None)
        return value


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


SharedResearchRequest=Union[Catalog,ReadCandidate,ReadJob,ReadRun,
    ReadNotes,Advance,ReadSource,PrepareDeepSearch,DeepSearch,
    ReadMemory,ReadMemoryEvidence,ReadSignalSimilarity,ReadHypothesisCard,ProposeHypothesis,ProposeExperiment]
ModelToolRequest=Annotated[Union[SharedResearchRequest,ModelNote],Field(discriminator='action')]
ToolRequest=Annotated[Union[SharedResearchRequest,Note,RegisterCandidate,SubmitRun,ResearchContext,ReviewPacket,RetainWeb],Field(discriminator='action')]
TOOL_REQUEST=TypeAdapter(ToolRequest)


class ToolDecision(Request):
    request:ModelToolRequest
    rationale:str=Field(min_length=10,max_length=1000)
