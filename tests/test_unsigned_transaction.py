import base64
import copy
from datetime import datetime,timedelta,timezone
import hashlib

import pytest
from solders.pubkey import Pubkey
from solders.message import MessageV0,to_bytes_versioned
from solders.signature import Signature
from solders.transaction import VersionedTransaction
from solders.compute_budget import set_compute_unit_limit

from peritus.execution import accounts
from peritus.execution.transaction import prepare,verify_prepared,TransactionError,resolve
from peritus.execution.jupiter import BuildEvidence
from test_account_evidence import setup,FakeRPC,gather,envelope
from test_instruction_analysis import LIMITS,sdk_instruction


@pytest.mark.asyncio
@pytest.mark.parametrize('side',['buy','sell'])
@pytest.mark.parametrize('with_lookup',[False,True])
@pytest.mark.parametrize('seeded',[False,True])
async def test_unsigned_v0_compilation_resolves_observed_tables_exactly_and_never_signs(side,with_lookup,seeded):
    order,build,records,pool=setup(side,with_lookup=with_lookup,seeded=seeded)
    packet=await gather(order,build,FakeRPC(records))
    first=prepare(order,build,packet,LIMITS)
    assert prepare(order,build,packet,LIMITS)==first
    assert verify_prepared(first,order,build,packet,LIMITS)==first
    wire=base64.b64decode(first.transaction_base64);message=base64.b64decode(first.message_base64)
    decoded=VersionedTransaction.from_bytes(wire)
    assert len(wire)<=1232 and decoded.signatures==[Signature.default()]
    assert bytes(decoded.message.recent_blockhash)==bytes(build.build.blockhashWithMetadata.blockhash)
    assert decoded.message.header.num_required_signatures==1
    assert str(decoded.message.account_keys[0])==order.wallet
    assert to_bytes_versioned(decoded.message)==message
    assert first.message_hash==hashlib.sha256(message).hexdigest() and first.wire_hash==hashlib.sha256(wire).hexdigest()
    assert first.resolved_accounts[0]=={'pubkey':order.wallet,'isSigner':True,'isWritable':True}
    assert first.swap_index==2+(2 if seeded else 0)
    assert all(value is False for key,value in first.model_dump().items() if key.endswith('_authorized') or key.endswith('_verified') or key=='instructions_validated')
    if with_lookup:
        assert len(decoded.message.address_table_lookups)==1
        assert any(a['pubkey']==order.pool for a in first.resolved_accounts[len(decoded.message.account_keys):])
    else:assert not decoded.message.address_table_lookups


@pytest.mark.asyncio
async def test_prepared_wire_privileges_order_and_lookups_cannot_be_changed_after_review():
    order,build,records,pool=setup(with_lookup=True);packet=await gather(order,build,FakeRPC(records))
    prepared=prepare(order,build,packet,LIMITS)
    changes=[{'wire_hash':'0'*64},{'message_hash':'0'*64},{'transaction_base64':base64.b64encode(b'wrong').decode()},
        {'swap_index':prepared.swap_index+1},{'instruction_fingerprints':['0'*64]},
        {'resolved_accounts':prepared.resolved_accounts[::-1]},{'observation_addresses':[]},{'signing_authorized':True}]
    for changed in changes:
        with pytest.raises((TransactionError,ValueError)):
            verify_prepared(prepared.model_copy(update=changed),order,build,packet,LIMITS)
    # Freshness is enforced when the prepared wire is used, even if its bytes
    # are intact and the original frozen packet remains checksum-valid.
    with pytest.raises(accounts.AccountError,match='stale'):
        verify_prepared(prepared,order,build,packet,LIMITS,now=datetime.now(timezone.utc)+timedelta(seconds=11))
    forged=copy.deepcopy(packet)
    table=next(iter(build.build.addressesByLookupTableAddress));index=forged['state']['keys'].index(table)
    value=forged['state']['values'][index];raw=bytearray(accounts.data(value));raw[56:88]=bytes(Pubkey.new_unique())
    value['data'][0]=base64.b64encode(raw).decode()
    with pytest.raises(accounts.AccountError,match='lookup_contents'):
        prepare(order,build,forged,LIMITS)


@pytest.mark.asyncio
async def test_compute_limit_is_explicit_bounded_and_never_silently_rewrites_frozen_instruction():
    order,build,records,pool=setup();packet=await gather(order,build,FakeRPC(records))
    for value in (True,0,1400001):
        with pytest.raises(TransactionError,match='compute_units_bound'):prepare(order,build,packet,LIMITS,compute_units=value)
    lower=prepare(order,build,packet,LIMITS,compute_units=200000)
    assert lower.compute_units==200000 and lower.message_hash!=prepare(order,build,packet,LIMITS).message_hash
    body=build.build.model_dump();body['computeBudgetInstructions'].append(sdk_instruction(set_compute_unit_limit(200000)))
    changed=BuildEvidence.model_validate_json(build.model_copy(update={'build':type(build.build).model_validate(body)}).model_dump_json())
    packet=await gather(order,changed,FakeRPC(records))
    assert prepare(order,changed,packet,LIMITS).compute_units==200000
    with pytest.raises(TransactionError,match='frozen_compute_limit'):prepare(order,changed,packet,LIMITS,compute_units=1400000)
    assert prepare(order,changed,packet,LIMITS,compute_units=200000).compute_units==200000


@pytest.mark.asyncio
async def test_large_uncompressed_v0_refused_until_verified_table_compression_is_available():
    order,build,records,pool=setup();body=build.build.model_dump()
    for _ in range(25):
        key=str(Pubkey.new_unique());body['swapInstruction']['accounts'].append({'pubkey':key,'isSigner':False,'isWritable':False})
        records[key]=envelope(b'',owner='11111111111111111111111111111111')
    changed=BuildEvidence.model_validate_json(build.model_copy(update={'build':type(build.build).model_validate(body)}).model_dump_json())
    packet=await gather(order,changed,FakeRPC(records))
    with pytest.raises(TransactionError,match='v0_transaction_size'):prepare(order,changed,packet,LIMITS)
