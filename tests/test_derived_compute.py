import base64
import copy
from datetime import datetime,timedelta,timezone

import pytest
from solders.compute_budget import set_compute_unit_limit
from solders.signature import Signature
from solders.transaction import VersionedTransaction

from peritus.execution import accounts,compute,simulation,transaction
from peritus.execution.instructions import COMPUTE
from test_account_evidence import FakeRPC,gather
from test_cpi_binding import cpi_fixture
from test_instruction_analysis import LIMITS,evidence,sdk_instruction
from test_unsigned_simulation import result_for


class RPC:
    def __init__(self,candidate,records,data,keys,*,units=100001,fee=47000,failed=False):
        self.candidate=candidate;self.records=records;self.data=data;self.keys=keys
        self.units=units;self.fee=fee;self.failed=failed;self.calls=[]
    async def call(self,method,params):
        self.calls.append((method,params))
        if method=='getBlockHeight':return 100
        if method=='getFeeForMessage':
            assert params[0]==self.candidate.message_base64
            return {'context':{'slot':1000},'value':self.fee}
        assert method=='simulateTransaction' and params[0]==self.candidate.transaction_base64
        assert params[1]['replaceRecentBlockhash'] is False and params[1]['sigVerify'] is False
        value=result_for(self.candidate,self.records,self.data,self.keys,with_rent=True)
        value['unitsConsumed']=self.units
        if self.failed:value['err']={'InstructionError':[self.candidate.swap_index,'ComputationalBudgetExceeded']}
        return {'context':{'slot':1000},'value':value}


async def measured(*,shared=False,frozen=None,units=100001):
    order,build,packet,data,keys,roles=await cpi_fixture(shared=shared)
    records=dict(zip(packet['state']['keys'],packet['state']['values'],strict=True))
    if frozen:
        body=build.build.model_dump(mode='json');body['computeBudgetInstructions'].append(sdk_instruction(set_compute_unit_limit(frozen)))
        build=evidence(order,body);packet=await gather(order,build,FakeRPC(records))
    parent=transaction.prepare(order,build,packet,LIMITS);rpc=RPC(parent,records,data,keys,units=units)
    diagnostic=await simulation.observe(parent,order,build,packet,LIMITS,rpc,50000)
    return parent,diagnostic,order,build,packet,records,data,keys


@pytest.mark.asyncio
@pytest.mark.parametrize('shared',[False,True])
@pytest.mark.parametrize('frozen,measured_units,expected,capped',[
    (None,100001,120002,False),(200000,100001,120002,False),
    (200000,180000,200000,True),(None,1300000,1400000,True)])
async def test_compute_derivation_changes_only_explicit_limit_and_preserves_original_evidence(shared,frozen,measured_units,expected,capped):
    parent,diagnostic,order,build,packet,*_=await measured(shared=shared,frozen=frozen,units=measured_units)
    frozen_parent=parent.model_dump_json();frozen_build=build.model_dump_json();frozen_diagnostic=copy.deepcopy(diagnostic)
    derived=compute.derive(parent,diagnostic,order,build,packet,LIMITS)
    assert derived.compute_units==expected and derived.safety_margin_capped==capped
    assert derived.version=='unsigned_v0_compute_candidate_v2' and derived.parent_candidate_hash==parent.digest
    assert derived.measurement_diagnostic_hash==accounts.digest(diagnostic) and derived.measured_compute_units==measured_units
    assert compute.verify(derived,parent,diagnostic,order,build,packet,LIMITS)==derived
    assert parent.model_dump_json()==frozen_parent and build.model_dump_json()==frozen_build and diagnostic==frozen_diagnostic
    old=VersionedTransaction.from_bytes(base64.b64decode(parent.transaction_base64))
    new=VersionedTransaction.from_bytes(base64.b64decode(derived.transaction_base64))
    assert new.signatures==[Signature.default()] and new.message.recent_blockhash==old.message.recent_blockhash
    assert new.message.header==old.message.header and new.message.account_keys==old.message.account_keys
    assert new.message.address_table_lookups==old.message.address_table_lookups
    changes=[]
    for index,(before,after) in enumerate(zip(old.message.instructions,new.message.instructions,strict=True)):
        assert before.program_id_index==after.program_id_index and bytes(before.accounts)==bytes(after.accounts)
        if bytes(before.data)!=bytes(after.data):
            changes.append(index)
            assert parent.resolved_accounts[after.program_id_index]['pubkey']==COMPUTE
            assert bytes(after.data)==b'\x02'+expected.to_bytes(4,'little')
    assert len(changes)==(expected!=parent.compute_units)
    assert derived.digest!=parent.digest
    assert derived.valid_until==parent.valid_until and derived.last_valid_block_height==parent.last_valid_block_height
    assert derived.resolved_accounts==parent.resolved_accounts and derived.observation_addresses==parent.observation_addresses
    assert all(value is False for key,value in derived.model_dump().items() if key.endswith('_authorized') or key.endswith('_verified') or key=='instructions_validated')


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['candidate','order','build','packet','version','authority','failed','not_bool_success',
    'units_bool','units_zero','units_high','missing_units','early','future','reversed','slot','height','binding',
    'missing_binding','token','native','bounds','wallet','economics','statements','missing_diagnostic'])
async def test_invalid_failed_changed_or_future_measurement_cannot_create_derived_candidate(fault):
    parent,diagnostic,order,build,packet,*_=await measured();diagnostic=copy.deepcopy(diagnostic)
    if fault in ('candidate','order','build','packet'):diagnostic[fault+'_hash' if fault!='candidate' else 'candidate_hash']='0'*64
    if fault=='version':diagnostic['version']='unsigned_final_compute_diagnostic_v1'
    if fault=='authority':diagnostic['fill_authorized']=True
    if fault=='failed':diagnostic['result']['node_simulation_succeeded']=False
    if fault=='not_bool_success':diagnostic['result']['node_simulation_succeeded']='true'
    if fault.startswith('units_'):
        diagnostic['result']['units_consumed']={'units_bool':True,'units_zero':0,'units_high':parent.compute_units+1}[fault]
    if fault=='missing_units':diagnostic['result'].pop('units_consumed')
    if fault=='early':diagnostic['started_at']=(accounts.stamp(packet['received_at'])-timedelta(seconds=1)).isoformat()
    if fault=='future':diagnostic['received_at']=(datetime.now(timezone.utc)+timedelta(seconds=1)).isoformat()
    if fault=='reversed':diagnostic['received_at']=(accounts.stamp(diagnostic['started_at'])-timedelta(microseconds=1)).isoformat()
    if fault=='slot':diagnostic['slot']=packet['anchor_slot']+9
    if fault=='height':diagnostic['block_height']=parent.last_valid_block_height+1
    if fault=='binding':diagnostic['trace_analysis']['binding_failures']=['changed']
    if fault=='missing_binding':diagnostic['trace_analysis']['bound_pump_calls']=[]
    reports={'token':'token_transfer_reconciliation','native':'native_balance_reconciliation','bounds':'actual_trade_bounds',
        'wallet':'wallet_token_boundary','economics':'amm_economic_comparison','statements':'cpi_statements'}
    if fault in reports:diagnostic[reports[fault]]['violations']=['changed']
    if fault=='missing_diagnostic':diagnostic.pop('cpi_statements')
    with pytest.raises(ValueError):compute.derive(parent,diagnostic,order,build,packet,LIMITS)


@pytest.mark.asyncio
async def test_derived_candidate_requires_original_parent_and_diagnostic_and_cannot_be_iteratively_optimized():
    parent,diagnostic,order,build,packet,*_=await measured()
    derived=compute.derive(parent,diagnostic,order,build,packet,LIMITS)
    for changed in ({'compute_units':120003},{'parent_candidate_hash':'0'*64},{'measurement_diagnostic_hash':'0'*64},
        {'message_hash':'0'*64},{'transaction_base64':parent.transaction_base64},{'signing_authorized':True},
        {'safety_margin_capped':True},{'final_simulation_verified':True}):
        with pytest.raises(ValueError):compute.verify(derived.model_copy(update=changed),parent,diagnostic,order,build,packet,LIMITS)
    with pytest.raises(compute.ComputeError,match='original_v1'):compute.derive(derived,diagnostic,order,build,packet,LIMITS)
    with pytest.raises(ValueError):transaction.verify_prepared(derived,order,build,packet,LIMITS)
    with pytest.raises(ValueError):transaction.Prepared.model_validate_json(derived.model_dump_json())
    with pytest.raises(ValueError):compute.verify(derived,parent,diagnostic,order,build,packet,LIMITS,
        now=parent.valid_until+timedelta(microseconds=1))


@pytest.mark.asyncio
@pytest.mark.parametrize('unchanged',[False,True])
@pytest.mark.parametrize('failed',[False,True])
async def test_final_compute_message_has_its_own_fee_and_simulation_even_if_capped_message_is_unchanged(unchanged,failed):
    fixture=await measured(frozen=200000 if unchanged else None,units=180000 if unchanged else 100001)
    parent,diagnostic,order,build,packet,records,data,keys=fixture
    derived=compute.derive(parent,diagnostic,order,build,packet,LIMITS)
    rpc=RPC(derived,records,data,keys,units=180000 if unchanged else 100002,fee=9000,failed=failed)
    report=await simulation.observe(derived,order,build,packet,LIMITS,rpc,50000,
        compute_source={'parent':parent,'diagnostic':diagnostic})
    assert [method for method,_ in rpc.calls]==['getBlockHeight','getFeeForMessage','simulateTransaction']
    assert report['version']=='unsigned_final_compute_diagnostic_v1' and report['candidate_hash']==derived.digest
    assert report['message_fee_lamports']=='9000' and diagnostic['message_fee_lamports']=='47000'
    assert report['result']['node_simulation_succeeded']==(not failed)
    assert report['compute_derivation']['measurement_diagnostic_hash']==accounts.digest(diagnostic)
    assert not report['final_simulation_verified'] and not report['fill_authorized'] and not report['signing_authorized']
    assert (derived.message_hash==parent.message_hash)==unchanged


@pytest.mark.asyncio
async def test_final_simulation_refuses_absent_or_changed_derivation_before_any_rpc():
    parent,diagnostic,order,build,packet,records,data,keys=await measured()
    derived=compute.derive(parent,diagnostic,order,build,packet,LIMITS);rpc=RPC(derived,records,data,keys)
    for source in (None,{}, {'parent':parent,'diagnostic':diagnostic,'extra':True},
        {'parent':parent,'diagnostic':diagnostic|{'logs_count':123}}):
        with pytest.raises(ValueError):await simulation.observe(derived,order,build,packet,LIMITS,rpc,50000,compute_source=source)
    with pytest.raises(ValueError):await simulation.observe(parent,order,build,packet,LIMITS,rpc,50000,
        compute_source={'parent':parent,'diagnostic':diagnostic})
    assert rpc.calls==[]
