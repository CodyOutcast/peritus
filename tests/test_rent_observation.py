import base64
import copy
import math
import struct

import pytest
from solders.rent import Rent
from solders.transaction import VersionedTransaction

from peritus.execution import accounts,observation,simulation,transaction
from test_account_evidence import setup,FakeRPC,gather,envelope
from test_instruction_analysis import LIMITS
from test_unsigned_simulation import result_for


def rent_account(rate=3480,threshold=2.0,burn=50):
    return envelope(struct.pack('<QdB',rate,threshold,burn),observation.SYSVAR,lamports=1000000)


@pytest.mark.parametrize('space,expected',[(0,890880),(90,1517280),(165,2039280),(170,2074080),(208,2338560),(32768,228956160)])
def test_observed_rent_uses_protocol_storage_overhead_and_observed_parameters(space,expected):
    assert observation.minimum_balance(rent_account(),space)==expected
    assert observation.minimum_balance(rent_account(6960,1.0),space)==expected


@pytest.mark.parametrize('rate,threshold,burn',[(1,.123456789,0),(5,2.5,100),(1234567,1.1,50),(0,2.0,0),(9,0.,50)])
def test_fractional_rent_matches_sdk_binary64_protocol_truncation_without_changing_to_integer_ceiling(rate,threshold,burn):
    value=rent_account(rate,threshold,burn);sdk=Rent(rate,threshold,burn)
    for space in (0,1,165,170,32768,10*1024**2):
        assert observation.minimum_balance(value,space)==sdk.minimum_balance(space)


@pytest.mark.parametrize('fault',['missing','owner','executable','length','space','lamports','nan','infinite','negative',
    'burn','annual_overflow','minimum_overflow','bool_space','large_space'])
def test_invalid_or_unbounded_rent_cannot_produce_a_setup_budget(fault):
    value=rent_account();space=165
    if fault=='missing':value=None
    if fault=='owner':value['owner']='11111111111111111111111111111111'
    if fault=='executable':value['executable']=True
    if fault=='length':value['data'][0]=base64.b64encode(bytes(18)).decode();value['space']=18
    if fault=='space':value['space']=18
    if fault=='lamports':value['lamports']=0
    if fault=='nan':value=rent_account(threshold=math.nan)
    if fault=='infinite':value=rent_account(threshold=math.inf)
    if fault=='negative':value=rent_account(threshold=-1.)
    if fault=='burn':value=rent_account(burn=101)
    if fault=='annual_overflow':value=rent_account(rate=2**64-1)
    if fault=='minimum_overflow':value=rent_account(threshold=1e300)
    if fault=='bool_space':space=True
    if fault=='large_space':space=10*1024**2+1
    with pytest.raises(ValueError):observation.minimum_balance(value,space)


@pytest.mark.asyncio
async def test_rent_auxiliary_observation_preserves_original_wire_and_exact_candidate_schema():
    order,build,records,pool=setup(with_lookup=True);packet=await gather(order,build,FakeRPC(records))
    candidate=transaction.prepare(order,build,packet,LIMITS);frozen=copy.deepcopy(candidate);spec=observation.profile(candidate)
    assert spec['addresses']==candidate.observation_addresses+[observation.RENT]
    assert observation.RENT not in [meta['pubkey'] for meta in candidate.resolved_accounts]
    message=VersionedTransaction.from_bytes(base64.b64decode(candidate.transaction_base64)).message
    count=len(message.account_keys)+sum(len(table.writable_indexes)+len(table.readonly_indexes) for table in message.address_table_lookups)
    assert len(spec['addresses'])<=count
    value=result_for(candidate,records,with_rent=True);core,rent,same=observation.split(value,candidate)
    assert candidate==frozen and same==spec and rent['state']=='observed'
    assert rent['account_hash']==accounts.digest(rent['account'])
    assert rent['exemption_threshold_bits']==struct.pack('<d',2.0).hex()
    assert len(core['accounts'])==len(candidate.observation_addresses)
    assert simulation.normalize_result(core,candidate)['node_simulation_succeeded']
    assert observation.minimum_balance(rent['account'],165)==2039280
    # The split owns its base list; auxiliary observations never change its
    # candidate/message hash or get confused with an original transaction key.
    value['accounts'].pop()
    assert len(core['accounts'])==len(candidate.observation_addresses)


@pytest.mark.asyncio
async def test_failed_null_post_accounts_leave_rent_unknown_even_if_node_attaches_bytes():
    order,build,records,pool=setup();packet=await gather(order,build,FakeRPC(records));candidate=transaction.prepare(order,build,packet,LIMITS)
    value=result_for(candidate,records,with_rent=True)|{'err':{'InstructionError':[1,'Custom']}}
    core,rent,spec=observation.split(value,candidate)
    assert rent['state']=='unavailable' and rent['account'] is None
    value['accounts']=None
    core,rent,spec=observation.split(value,candidate)
    assert core['accounts'] is None and rent['state']=='unavailable'


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['missing_auxiliary','foreign_rent','changed_arity','full_request'])
async def test_observation_profile_rejects_wrong_account_arity_owner_and_unavailable_request_capacity(fault):
    order,build,records,pool=setup();packet=await gather(order,build,FakeRPC(records));candidate=transaction.prepare(order,build,packet,LIMITS)
    value=result_for(candidate,records,with_rent=True)
    if fault=='missing_auxiliary':value['accounts'].pop()
    if fault=='foreign_rent':value['accounts'][-1]['owner']=order.wallet
    if fault=='changed_arity':value['accounts'].append(None)
    if fault=='full_request':candidate=candidate.model_copy(update={'observation_addresses':[m['pubkey'] for m in candidate.resolved_accounts]})
    with pytest.raises(ValueError):observation.split(value,candidate)
