"""Versioned S3-pro authorization and original billing-accounting readers."""
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field,model_validator,TypeAdapter
from typing import Annotated,Union
from peritus.execution.jupiter import Record,Identity


class SearchContract(Record):
    version:Literal['unifuncs_s3_pro_contract_v1']
    model:Literal['s3-pro']
    price_cny_per_thousand_tokens:Literal['0.004']
    pricing_source:Literal['https://unifuncs.com/pricing']
    api_source:Literal['https://www.unifuncs.com/api/deepsearch']
    research_token_budget:int=Field(strict=True,ge=10000,le=100000000)
    maximum_total_billable_tokens:int|None=Field(default=None,strict=True,ge=10000,le=1000000000)
    cny_usd_ceiling:str|None=Field(default=None,pattern=r'^(0\.[0-9]{1,9}|1(\.0{1,9})?)$')
    reviewed_contract_sha256:Identity|None=None
    response_format:Literal['openai_chat_completion_v1']
    dispatch_blocker:str=Field(max_length=1000)

    @model_validator(mode='after')
    def ceilings(self):
        if self.maximum_total_billable_tokens is not None and self.maximum_total_billable_tokens<self.research_token_budget:
            raise ValueError('Total billing bound cannot omit research tokens')
        if self.cny_usd_ceiling is not None and Decimal(self.cny_usd_ceiling)<=0:raise ValueError('Positive currency ceiling required')
        return self

    @property
    def reviewed(self):
        return bool(self.maximum_total_billable_tokens and self.cny_usd_ceiling and self.reviewed_contract_sha256 and not self.dispatch_blocker)

    @property
    def dispatch_allowed(self):return self.reviewed

    @property
    def count_limited(self):return False

    def cost(self,tokens):
        if not self.reviewed:raise ValueError('unifuncs_verified_total_charge_contract_required')
        if type(tokens) is not int or not 0<=tokens<=10**12:raise ValueError('unifuncs_usage_bound')
        return Decimal(tokens)*Decimal(self.price_cny_per_thousand_tokens)/1000*Decimal(self.cny_usd_ceiling)

    @property
    def reserve(self):return self.cost(self.maximum_total_billable_tokens)


class QuotaSearchContract(Record):
    version:Literal['unifuncs_s3_pro_request_quota_v2']
    model:Literal['s3-pro']
    authorization:Literal['operator_request_quota']
    daily_submission_limit:Literal[2]
    timezone:Literal['Asia/Shanghai']
    max_depth:int=Field(strict=True,ge=1,le=3)
    research_token_budget:int=Field(strict=True,ge=10000,le=100000000)
    price_cny_per_thousand_tokens:Literal['0.004']
    pricing_source:Literal['https://unifuncs.com/pricing']
    api_source:Literal['https://www.unifuncs.com/api/deepsearch']
    response_format:Literal['openai_chat_completion_v1']

    @property
    def reviewed(self):return False  # No verified USD billing ceiling is claimed.

    @property
    def dispatch_allowed(self):return True

    @property
    def count_limited(self):return True

    @property
    def reserve(self):return Decimal(0)  # Slot reservation; USD cost stays unknown.

    def cost(self,tokens):
        self.cost_cny(tokens)
        return None

    def cost_cny(self,tokens):
        if type(tokens) is not int or not 0<=tokens<=10**12:raise ValueError('unifuncs_usage_bound')
        return Decimal(tokens)*Decimal(self.price_cny_per_thousand_tokens)/1000


SEARCH_CONTRACT=TypeAdapter(Annotated[Union[SearchContract,QuotaSearchContract],Field(discriminator='version')])


def load(config):
    return SEARCH_CONTRACT.validate_json((Path(config)/'research/deep_search_contract.json').read_bytes())


async def prepare(conn,settings,call_id,request,graph_task_id):
    from peritus.research.memory import receipt,digest
    from peritus.research.tools import json_value
    from peritus.research import registry
    original=await receipt(conn,request.memory_call_id,graph_task_id);memory=original['result']['data']
    if str(request.idea_id) not in {i['idea_id'] for i in memory['ideas']}:
        raise ValueError('Search requires an original retrieved mechanism')
    # Trusted existing family plus fixed knowledge gap and actual original
    # development evidence own reuse. Rephrasing the query, a new model UUID,
    # note or source/cache clock cannot purchase a fresh search allowance.
    idea=await (await conn.execute('SELECT dedup_hash,mechanism,falsifier FROM alpha_idea WHERE id=%s',(request.idea_id,))).fetchone()
    facts=sorted({tuple((r[k] for k in ('run_id','config_hash','source_hash','dataset_hash','report_sha256')))
        for r in memory['development_evidence'] if r['idea_id']==str(request.idea_id)})
    topic=digest([idea['dedup_hash'],request.gap,facts])
    await conn.execute('SELECT pg_advisory_xact_lock(71933548,hashtext(%s))',(topic,))
    prior=await (await conn.execute("""SELECT id,result,result_hash FROM research_tool_call WHERE action='prepare_deep_search'
      AND result->'data'->>'topic_hash'=%s ORDER BY created_at,id LIMIT 1""",(topic,))).fetchone()
    if prior:
        if digest(prior['result'])!=prior['result_hash']:raise ValueError('Original prepared search changed')
        value=prior['result']['data'];question=value['question'];origin=value['original_preparation_id']
    else:question=request.question.strip();origin=str(call_id)
    if not registry.normalized(question):raise ValueError('Named research gap required')
    contract=load(settings.config_file.parent)
    return {'version':'prepared_deep_search_v1','prepared_call_id':str(call_id),'original_preparation_id':origin,
        'topic_hash':topic,'idea_id':str(request.idea_id),'gap':request.gap,'question':question,
        'mechanism':idea['mechanism'][:2000],'falsifier':idea['falsifier'][:1000],
        'evidence_hash':digest(json_value(facts)),'memory_call_id':str(request.memory_call_id),'memory_result_hash':original['result_hash'],
        'equivalent_question_reused':bool(prior),'scope':'untrusted_named_knowledge_gap','provider_called':False,
        'reviewed_charge_contract_available':contract.reviewed,'dispatch_allowed':contract.dispatch_allowed,
        'max_depth':contract.max_depth if contract.count_limited else None}
