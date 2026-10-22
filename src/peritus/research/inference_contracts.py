"""Reviewed untrusted model review; it cannot certify any financial gate."""
from typing import Annotated,Literal
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field


class ResearchReview(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)
    recommendation:Literal['continue_research','revise_hypothesis','retire_candidate','wait_for_evidence']
    rationale:str=Field(min_length=20,max_length=2000)
    referenced_runs:list[UUID]=Field(default_factory=list,max_length=4)
    evidence_gaps:list[Annotated[str,Field(min_length=10,max_length=500)]]=Field(min_length=1,max_length=8)
