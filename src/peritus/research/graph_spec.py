"""Fixed research task policy, source identity and JSON-only checkpoint values."""
from datetime import datetime,timezone
import hashlib
from pathlib import Path

from peritus.research.files import canonical,checksum
from peritus.research.model_protocol import json_object

VERSION='bounded_research_graph_v1'
# Bump on reviewed code-only changes to scientific planning/admission semantics.
# Maintenance, dashboard and infrastructure fixes do not rearm identical facts.
PLANNING_CONTRACT_VERSION='reviewed_research_frontier_v6'
# Legacy receipts lack a planning identity. Only the last reviewed V2 installation
# and its exact research configuration can be bridged; never guess for older runs.
LEGACY_PLANNING_SOURCE='6970cc51736f8c0e0ff9b33e5f76778b40a8d3685eb02cbedca207cf88c39588'
LEGACY_PLANNING_CONTRACT='10c8139b3df5e564396aa097a972502730f2f21d37ea4f86591c4d1ee7dd383b'
PROCESSED_FRONTIER_REASONS=frozenset({
    'retained_draft_unavailable','decision_allowance_exhausted','record_note','existing_evidence_reused',
    'unchanged_reused_calculation','proposal_admitted','no_coherent_hypothesis',
    'unchanged_experiment_evidence_rejection','unchanged_tool_policy_rejection'})
MAX_DECISIONS=8
MAX_DEFERRALS=8
MAX_CONTEXT=24000
MAX_CHECKPOINT=65536


def identity(project):
    project=Path(project)
    paths=sorted([*(project/'src/peritus').rglob('*.py'),*(project/'config').rglob('*.json'),
        project/'config/application.toml',project/'pyproject.toml',project/'uv.lock'])
    return hashlib.sha256(canonical({str(p.relative_to(project)):checksum(p) for p in paths})).hexdigest()


def planning_identity(project):
    project=Path(project)
    configs={str(p.relative_to(project)):checksum(p) for p in sorted((project/'config/research').glob('*.json'))
        if p.name!='job_recoveries.json'}
    return hashlib.sha256(canonical({'version':PLANNING_CONTRACT_VERSION,'configs':configs})).hexdigest()


def processed_frontier(row,planning_hash):
    if not row or row['state']!='completed' or row['reason'] not in PROCESSED_FRONTIER_REASONS:
        return False
    previous=row['planning_hash']
    if previous is not None:return previous==planning_hash
    return row['source_hash']==LEGACY_PLANNING_SOURCE and planning_hash==LEGACY_PLANNING_CONTRACT


class JSONSerializer:
    """Plain data only. No pickle, msgpack extensions, constructors or imports."""
    def dumps_typed(self,value):
        data=canonical({'value':value})
        if len(data)>MAX_CHECKPOINT:raise ValueError('Research checkpoint value exceeds bound')
        json_object(data)
        return 'json',data

    def loads_typed(self,value):
        kind,data=value
        if kind!='json' or len(data)>MAX_CHECKPOINT:raise ValueError('Unsupported research checkpoint encoding')
        parsed=json_object(data)
        if set(parsed)!={'value'}:raise ValueError('Research checkpoint envelope rejected')
        return parsed['value']


def ready(value,source_hash,*,now=None):
    now=now or datetime.now(timezone.utc);reasons=[]
    def fresh(stamp,age):
        if stamp is None:return False
        stamp=datetime.fromisoformat(stamp) if isinstance(stamp,str) else stamp
        return stamp.tzinfo is not None and 0<=(now-stamp).total_seconds()<=age
    if value.get('research_running') is not True:reasons.append('research_not_enabled')
    if value.get('engineering_hash')!=source_hash:reasons.append('engineering_source_not_approved')
    if value.get('collector_state')!='observing' or not fresh(value.get('collector_at'),150):reasons.append('collector_not_healthy')
    if value.get('monitor_state')!='healthy' or not fresh(value.get('monitor_at'),150):reasons.append('monitor_not_healthy')
    data=value.get('data',{})
    if (value.get('integrity_state')!='ready' or not fresh(value.get('integrity_at'),300)
        or data.get('development_data_ready') is not True or len(data.get('development_dates',[]))!=14
        or data.get('auditor_hash')!=value.get('expected_auditor_hash')):reasons.append('fourteen_audited_days_unavailable')
    return reasons
