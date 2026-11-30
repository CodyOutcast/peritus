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
