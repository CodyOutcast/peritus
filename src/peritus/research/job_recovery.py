"""Explicit administrator-reviewed orchestration recovery of original jobs.

This source-bound file grants no attempt, trial, new data or native-code change.
The current runtime still needs ordinary source approval and manual enablement.
"""
from typing import Literal
from uuid import UUID
from pydantic import BaseModel,ConfigDict,Field


class Recovery(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    job_id:UUID
    engineering_hash:str=Field(pattern='^[0-9a-f]{64}$')
    source_hash:str=Field(pattern='^[0-9a-f]{64}$')
    config_hash:str=Field(pattern='^[0-9a-f]{64}$')
    catalog_hash:str=Field(pattern='^[0-9a-f]{64}$')
    auditor_hash:str=Field(pattern='^[0-9a-f]{64}$')
    reason:str=Field(min_length=30,max_length=1000)


class Recoveries(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    version:Literal['reviewed_original_job_recoveries_v1']
    jobs:list[Recovery]=Field(max_length=8)


def reviewed(settings,job,assignment,current_auditor):
    path=settings.config_file.parent/'research/job_recoveries.json'
    if not path.is_file() or path.stat().st_size>16384:
        raise ValueError('Original job needs explicit reviewed orchestration recovery')
    policy=Recoveries.model_validate_json(path.read_bytes(),strict=True)
    matches=[row for row in policy.jobs if row.job_id==job['id']]
    if len(matches)!=1:raise ValueError('Original job needs one exact reviewed recovery')
    entry=matches[0]
    if (any(getattr(entry,name)!=job[name] for name in ('engineering_hash','source_hash','config_hash'))
        or assignment is None or entry.catalog_hash!=assignment['catalog_hash'] or entry.auditor_hash!=current_auditor):
        raise ValueError('Reviewed recovery differs from original job evidence or native auditor')
    return entry.model_dump(mode='json')
