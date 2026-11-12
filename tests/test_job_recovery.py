"""Labeled orchestration repairs keep original source, data and attempt budget."""
import json,uuid
from pathlib import Path
from types import SimpleNamespace
import pytest
from peritus.research import jobs,job_recovery


@pytest.mark.parametrize('fault',[None,'engineering_hash','source_hash','config_hash','catalog_hash','auditor_hash','job_id','duplicate','extra'])
def test_reviewed_recovery_requires_every_original_binding(tmp_path,fault):
    folder=tmp_path/'research';folder.mkdir()
    entry=dict(job_id=str(uuid.uuid4()),engineering_hash='1'*64,source_hash='2'*64,config_hash='3'*64,
        catalog_hash='4'*64,auditor_hash='5'*64,reason='Reviewed orchestration-only repair; original native input and attempts remain unchanged.')
    job={k:entry[k] for k in ('engineering_hash','source_hash','config_hash')}|{'id':uuid.UUID(entry['job_id'])}
    assignment={'catalog_hash':entry['catalog_hash']}
    changed=entry.copy()
    if fault in entry:changed[fault]=str(uuid.uuid4()) if fault=='job_id' else 'a'*64
    if fault=='extra':changed['maximum_attempts']=99
    policy={'version':'reviewed_original_job_recoveries_v1','jobs':[changed]*(2 if fault=='duplicate' else 1)}
    (folder/'job_recoveries.json').write_text(json.dumps(policy))
    settings=SimpleNamespace(config_file=tmp_path/'application.toml')
    if fault is None:assert job_recovery.reviewed(settings,job,assignment,'5'*64)==entry
    else:
        with pytest.raises(ValueError):job_recovery.reviewed(settings,job,assignment,'5'*64)


def test_manifest_reader_uses_existing_64_mib_packet_bound(tmp_path):
    manifest=tmp_path/'manifest.json';manifest.write_text(json.dumps({'source_proofs':'x'*(17*1024**2)}))
    with pytest.raises(ValueError):jobs.read_json(manifest)
    assert len(jobs.read_json(manifest,jobs.MANIFEST_LIMIT)['source_proofs'])==17*1024**2
    with manifest.open('wb') as stream:stream.truncate(jobs.MANIFEST_LIMIT+1)
    with pytest.raises(ValueError):jobs.read_json(manifest,jobs.MANIFEST_LIMIT)
