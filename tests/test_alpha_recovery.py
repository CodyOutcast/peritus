"""Resource-only V2 recovery must preserve exact manifest and gate checks."""
import hashlib
import json
from types import SimpleNamespace

import pytest

from peritus.research import admission, jobs


@pytest.mark.parametrize('chunk',[7,31,256*1024])
def test_stream_catalog_exact_identity_and_proof_order(tmp_path,chunk):
    from peritus.research.catalog_stream import measure
    from peritus.research.packet import packet_measure,packet_digest,write_manifest
    catalog={'version':'queued_development_catalog_v2','config_hash':'a','source_hash':'b',
        'job_id':'c','period':'development','evidence_windows':[{'label':'é😀'}],
        'records':[{'raw':{'sha256':'1'},'derived':[{'sha256':'2'}],'note':'x'*99},
                   {'raw':{'sha256':'3'},'derived':[{'sha256':'4'},{'sha256':'5'}]}],
        'gaps':[]}
    file=tmp_path/'catalog.json';write_manifest(file,catalog)
    records=[]
    identity=measure(file,1<<20,each_record=lambda row,fields:records.append(row),chunk=chunk)
    assert (identity.sha256,identity.byte_size)==packet_measure(catalog)
    assert identity.scope_sha256==packet_digest({k:v for k,v in catalog.items() if k not in ('job_id','config_hash','source_hash')})
    assert identity.proof_sha256==packet_digest([x for row in catalog['records'] for x in [row['raw'],*row['derived']]])
    assert records==catalog['records'] and identity.records==2
    assert identity.fields=={k:v for k,v in catalog.items() if k!='records'}


def test_stream_catalog_refuses_ambiguous_or_nonfinite_records(tmp_path):
    from peritus.research.catalog_stream import measure,NoncanonicalOrder
    file=tmp_path/'catalog.json'
    file.write_text('{"records":[{"derived":[],"raw":{},"raw":{}}]}')
    with pytest.raises(ValueError,match='Ambiguous'):measure(file,1000,chunk=9)
    file.write_text('{"records":[{"derived":[],"raw":{},"n":NaN}]}')
    with pytest.raises(ValueError,match='Nonfinite'):measure(file,1000)
    file.write_text('{"version":"x","records":[]}')
    with pytest.raises(NoncanonicalOrder):measure(file,1000)


def test_cold_hash_equals_original_exact_bytes(tmp_path):
    from peritus.research.evaluate import cold_checksum
    file=tmp_path/'rounds.jsonl.gz';file.write_bytes(b'abc'*2_000_000)
    assert cold_checksum(file)==hashlib.sha256(file.read_bytes()).hexdigest()


def test_one_pass_compressed_verification_preserves_exact_frames_and_rejects_wrong_hash(tmp_path):
    import gzip
    from peritus.engine.frames import read_frames
    file=tmp_path/'rounds.jsonl.gz'
    data=gzip.compress(b'{"a":1}\r\n{"a":2}\r',mtime=0)+gzip.compress(b'{"a":3}\n',mtime=0)+b'\0'*31
    file.write_bytes(data)
    expected=hashlib.sha256(data).hexdigest()
    assert list(read_frames(file,expected_sha256=expected))==list(read_frames(file))==[{'a':1},{'a':2},{'a':3}]
    with pytest.raises(ValueError,match='checksum mismatch'):
        list(read_frames(file,expected_sha256='0'*64))
    file.write_bytes(data+b'\0')
    with pytest.raises(ValueError,match='checksum mismatch'):
        list(read_frames(file,expected_sha256=expected))


def test_atomic_publication_stamps_identify_same_bytes_and_changes(tmp_path):
    from peritus.research.jobs import file_stamps
    source=tmp_path/'source';source.mkdir()
    file=source/'rounds.jsonl.gz';file.write_bytes(b'original')
    before=file_stamps(source,['rounds.jsonl.gz'])
    target=tmp_path/'target';source.rename(target)
    assert file_stamps(target,['rounds.jsonl.gz'])==before
    (target/'rounds.jsonl.gz').write_bytes(b'changed!')
    assert file_stamps(target,['rounds.jsonl.gz'])!=before


@pytest.mark.asyncio
async def test_combined_snapshot_keeps_database_and_round_guards_independent(monkeypatch):
    source, auditor = 's', 'a'
    calls = []
    monkeypatch.setattr(admission.graph_spec, 'ready', lambda value, identity: ['graph'] if identity == source else [])
    async def fetch():
        return {'value': {'original': True}, 'blockers': ['db', 'graph'], 'guards': False}
    async def execute(sql, args):
        calls.append((sql, args))
        return SimpleNamespace(fetchone=fetch)
    value, reasons = await admission.readiness(SimpleNamespace(execute=execute), source, auditor)
    assert len(calls) == 1
    sql, args = calls[0]
    assert all(name in sql for name in ('research_graph_health()', 'research_enable_blockers', 'research_round_guards_intact()'))
    assert args == (source, auditor)
    assert value == {'original': True, 'expected_auditor_hash': auditor}
    assert reasons == ['graph', 'db', 'research_discovery_guards_unavailable']


@pytest.mark.parametrize('fault',['none','suffix','truncated','wrong_digest','replaced','modified'])
def test_early_boundary_hashes_unread_suffix_without_decoding_it(tmp_path,fault):
    import gzip
    from peritus.engine.frames import verified_frames
    file=tmp_path/'rounds.jsonl.gz'
    # Incompressible suffix is larger than both gzip and frame read-ahead.
    import random
    raw=gzip.compress(b'{"tick":1}\n'+b' '*1200000+b'\n'+random.Random(51).randbytes(1500000),mtime=0)
    expected=hashlib.sha256(raw).hexdigest()
    if fault=='wrong_digest':expected='0'*64
    if fault=='suffix':raw=raw[:-2]+bytes([raw[-2]^1])+raw[-1:]
    if fault=='truncated':raw=raw[:-10]
    file.write_bytes(raw)
    def consume():
        with verified_frames(file,expected) as frames:
            assert next(frames)=={'tick':1}
            if fault=='modified':
                with file.open('ab') as stream:stream.write(b'\x00')
            if fault=='replaced':
                replacement=tmp_path/'replacement'
                replacement.write_bytes(raw)
                replacement.replace(file)
    if fault=='none':consume()
    else:
        with pytest.raises(ValueError,match='checksum mismatch'):consume()
