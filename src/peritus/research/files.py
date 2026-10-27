import hashlib
import json
import os
import re
from pathlib import Path


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()


def checksum(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def write_json(path,value):
    path=Path(path)
    temporary=path.with_suffix('.tmp')
    with temporary.open('xb') as stream:
        stream.write(canonical(value)+b'\n');stream.flush();os.fsync(stream.fileno())
    os.replace(temporary,path)


def private_artifact(root,relative):
    path=(root/relative).resolve()
    if not path.is_relative_to(root.resolve()):raise ValueError('Evidence path escapes data directory')
    return path


def development_scope(manifest):
    """Native development or explicitly exposed, unqualified supplied history."""
    if manifest.get('scope')=='development_observed_cohort':return True
    if manifest.get('scope')!='supplied_exposed_development':return False
    origin=manifest.get('supplied_acceptance',{});acceptance=manifest.get('acceptance',{})
    return (set(origin)=={'export_sha256','original_dataset_hash','original_source_hash','original_manifest_sha256'}
        and all(isinstance(v,str) and re.fullmatch(r'[0-9a-f]{64}',v) for v in origin.values())
        and acceptance.get('scope')=='supplied_exposed_development'
        and acceptance.get('supplied_history',{}).get('export_sha256')==origin['export_sha256']
        and all(acceptance.get(k) is False for k in ('capture_seven_day_gate','native_sol_seven_day_gate',
            'execution_ready','qualification_eligible','trading_authorized')))
