"""Fixed research task policy, source identity and JSON-only checkpoint values."""
from datetime import datetime,timezone
import hashlib
from pathlib import Path

from peritus.research.files import canonical,checksum
from peritus.research.model_protocol import json_object

VERSION='bounded_research_graph_v1'
MAX_DECISIONS=8
MAX_DEFERRALS=8
MAX_CONTEXT=24000
MAX_CHECKPOINT=65536


def identity(project):
    project=Path(project)
    paths=sorted([*(project/'src/peritus').rglob('*.py'),*(project/'config').rglob('*.json'),
        project/'config/application.toml',project/'pyproject.toml',project/'uv.lock'])
    return hashlib.sha256(canonical({str(p.relative_to(project)):checksum(p) for p in paths})).hexdigest()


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
