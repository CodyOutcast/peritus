"""Large packet serialization preserves canonical identity within existing bounds."""
import hashlib
import math
import pytest
from peritus.research.files import canonical
from peritus.research.packet import canonical_chunks,packet_digest,write_manifest


@pytest.mark.parametrize('value',[{},[],{'z':'汉字\n"\\','a':[True,False,None,10**24,-17,1.25,1e-9,-0.0]},
    {'sources':[{'id':i,'path':'原始/'+str(i),'quality':{'passed':True}} for i in range(3000)]}])
def test_streamed_packet_json_and_hash_match_existing_canonical_bytes(tmp_path,value):
    original=canonical(value)
    assert b''.join(canonical_chunks(value))==original
    assert packet_digest(value)==hashlib.sha256(original).hexdigest()
    target=tmp_path/'manifest.json';write_manifest(target,value)
    assert target.read_bytes()==original+b'\n' and not target.with_suffix('.tmp').exists()


@pytest.mark.parametrize('value',[math.nan,math.inf,-math.inf])
def test_streamed_packet_json_keeps_nonfinite_rejection(value):
    with pytest.raises(ValueError):packet_digest({'invalid':value})


def test_bounded_catalog_counts_canonical_bytes_before_rename_and_cleans_interruption(tmp_path,monkeypatch):
    from peritus.research import packet
    target=tmp_path/'catalog.json'
    value={'records':[{'name':'人民币'},{'path':'a'*1000}]}
    raw=canonical(value)
    with pytest.raises(ValueError,match='exceeds bound'):
        write_manifest(target,value,limit=len(raw)-1)
    assert not list(tmp_path.iterdir())
    assert write_manifest(target,value,limit=len(raw))==(hashlib.sha256(raw).hexdigest(),len(raw))
    assert target.read_bytes()==raw+b'\n'
    def interrupt(value):
        yield b'{'
        raise InterruptedError
    monkeypatch.setattr(packet,'canonical_chunks',interrupt)
    with pytest.raises(InterruptedError):write_manifest(target,value,limit=len(raw))
    assert target.read_bytes()==raw+b'\n' and not target.with_suffix('.tmp').exists()
