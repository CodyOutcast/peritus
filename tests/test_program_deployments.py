import base64
import copy
from datetime import datetime,timedelta,timezone
import hashlib
import json

import pytest
from solders.pubkey import Pubkey

from peritus.execution import accounts,programs
from peritus.execution.instructions import SYSTEM,COMPUTE,JUPITER,pda
from peritus.data.solana import TOKEN,TOKEN_2022
from test_account_evidence import setup,gather,FakeRPC,envelope,fixture_state,native_accounts
from test_instruction_analysis import LIMITS,bundle,evidence


async def program_fixture(*,immutable=False,request=None):
    if request is None:order,build,records,pool=setup()
    else:
        order,body=bundle(request=request,base_program=native_accounts()[request.mint]['owner'])
        records,pool=fixture_state(order,body);build=evidence(order,body)
    core=await gather(order,build,FakeRPC(records));full={};pins={}
    for index,key in enumerate(accounts.programs(build)):
        native=key in (SYSTEM,COMPUTE);legacy=key in (TOKEN,TOKEN_2022)
        code=key.encode() if native else b'\x7fELF'+bytes([index+1])*124+bytes(32)
        pin={'kind':'native' if native else 'legacy' if legacy else 'upgradeable',
            'owner':programs.NATIVE if native else programs.LEGACY if legacy else accounts.UPGRADEABLE,
            'data_sha256':hashlib.sha256(code).hexdigest(),'data_length':len(code)}
        if native or legacy:full[key]=envelope(code,pin['owner'],executable=True)
        else:
            target=pda(accounts.UPGRADEABLE,bytes(Pubkey.from_string(key)))
            authority=None if immutable else str(Pubkey.new_unique())
            pin|={'deployment_slot':990,'programdata':target,'upgrade_authority':authority}
            full[key]=envelope((2).to_bytes(4,'little')+bytes(Pubkey.from_string(target)),accounts.UPGRADEABLE,executable=True)
            # Revoked authority metadata need not erase the reserved 32 bytes.
            header=(3).to_bytes(4,'little')+(990).to_bytes(8,'little')+bytes([0 if immutable else 1])
            header+=bytes([177])*32 if immutable else bytes(Pubkey.from_string(authority))
            full[target]=envelope(header+code,accounts.UPGRADEABLE)
        pins[key]=pin
    for index,key in enumerate(core['programs']['keys']):
        value=copy.deepcopy(full[key]);value['data'][0]=base64.b64encode(accounts.data(value)[:36]).decode()
        core['programs']['values'][index]=value
    review=programs.Review(reviewed_at=datetime.now(timezone.utc)-timedelta(seconds=1),
        review_evidence_hash='5'*64,pins=pins)
    rpc=FakeRPC(records|full);packet=await programs.gather(order,build,core,LIMITS,review,rpc)
    return order,build,core,review,packet,rpc


@pytest.mark.asyncio
@pytest.mark.parametrize('immutable',[False,True])
async def test_full_fresh_program_bank_matches_reviewed_code_loader_deployment_and_exact_upgrade_authority(immutable):
    order,build,core,review,packet,rpc=await program_fixture(immutable=immutable)
    report=programs.verify(order,build,core,LIMITS,review,packet)
    assert len(rpc.calls)==1 and rpc.calls[0][0]=='getMultipleAccounts'
    assert rpc.calls[0][1][1]=={'encoding':'base64','commitment':'confirmed','minContextSlot':1000}
    assert report['bpf_binary_identities_verified'] and not report['native_runtime_binary_verified']
    assert report['valid_until']==accounts.verify(order,build,core,LIMITS)['valid_until']
    assert all(report[key] is False for key in ('program_binaries_verified','cpi_accounts_verified',
        'effects_verified','simulation_verified','fill_authorized','signing_authorized','submission_authorized'))
    assert report['review_hash']==review.digest and report['packet_hash']==accounts.digest(packet)
    assert report['programs'][JUPITER]['code_identity_verified']
    assert report['programs'][SYSTEM]['native_account_identity_verified']
    assert not report['programs'][SYSTEM]['code_identity_verified']
    assert all(not value['behavior_verified'] for value in report['programs'].values())
    if immutable:assert report['programs'][JUPITER]['upgrade_authority'] is None


def modify(packet,key,change):
    index=packet['bank']['keys'].index(key);packet['bank']['values'][index]=change(packet['bank']['values'][index])


def bytes_change(value,offset,replacement):
    raw=bytearray(accounts.data(value));raw[offset:offset+len(replacement)]=replacement
    return value|{'space':len(raw),'data':[base64.b64encode(raw).decode(),'base64']}


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['program_bytes','appended_bytes','legacy_bytes','native_bytes','pointer',
    'program_owner','not_executable','programdata_owner','programdata_executable','programdata_tag','authority_option',
    'deployment_slot','same_slot_deploy','authority','authority_revoked','truncation','space','encoding',
    'bank_older','bank_span','wrong_review','wrong_core','wrong_build','future_clock','stale_clock','account_order','missing_account'])
async def test_unreviewed_code_upgrades_controls_layouts_banks_and_rebound_sources_fail_closed(fault):
    order,build,core,review,packet,rpc=await program_fixture();target=review.pins[JUPITER].programdata
    if fault=='program_bytes':modify(packet,target,lambda v:bytes_change(v,100,b'changed'))
    if fault=='appended_bytes':modify(packet,target,lambda v:bytes_change(v,v['space'],b'\x00'))
    if fault=='legacy_bytes':modify(packet,TOKEN,lambda v:bytes_change(v,100,b'x'))
    if fault=='native_bytes':modify(packet,SYSTEM,lambda v:bytes_change(v,0,b'x'))
    if fault=='pointer':modify(packet,JUPITER,lambda v:bytes_change(v,4,bytes(Pubkey.new_unique())))
    if fault=='program_owner':modify(packet,JUPITER,lambda v:v|{'owner':programs.LEGACY})
    if fault=='not_executable':modify(packet,JUPITER,lambda v:v|{'executable':False})
    if fault=='programdata_owner':modify(packet,target,lambda v:v|{'owner':TOKEN})
    if fault=='programdata_executable':modify(packet,target,lambda v:v|{'executable':True})
    if fault=='programdata_tag':modify(packet,target,lambda v:bytes_change(v,0,(1).to_bytes(4,'little')))
    if fault=='authority_option':modify(packet,target,lambda v:bytes_change(v,12,b'\x02'))
    if fault=='deployment_slot':modify(packet,target,lambda v:bytes_change(v,4,(991).to_bytes(8,'little')))
    if fault=='same_slot_deploy':
        changed=review.model_dump(mode='json');changed['pins'][JUPITER]['deployment_slot']=1000
        review=programs.Review.model_validate_json(json.dumps(changed));packet['review_hash']=review.digest
        modify(packet,target,lambda v:bytes_change(v,4,(1000).to_bytes(8,'little')))
    if fault=='authority':modify(packet,target,lambda v:bytes_change(v,13,bytes(Pubkey.new_unique())))
    if fault=='authority_revoked':modify(packet,target,lambda v:bytes_change(v,12,b'\x00'))
    if fault=='truncation':modify(packet,target,lambda v:envelope(accounts.data(v)[:44],accounts.UPGRADEABLE))
    if fault=='space':modify(packet,target,lambda v:v|{'space':v['space']+1})
    if fault=='encoding':modify(packet,target,lambda v:v|{'data':[v['data'][0],'base64+zstd']})
    if fault=='bank_older':packet['bank']['slot']=999
    if fault=='bank_span':packet['bank']['slot']=1009
    if fault=='wrong_review':packet['review_hash']='0'*64
    if fault=='wrong_core':packet['core_packet_hash']='0'*64
    if fault=='wrong_build':packet['build_hash']='0'*64
    if fault=='future_clock':packet['received_at']=(datetime.now(timezone.utc)+timedelta(seconds=1)).isoformat()
    if fault=='stale_clock':packet['started_at']=(datetime.now(timezone.utc)-timedelta(seconds=11)).isoformat()
    if fault=='account_order':packet['bank']['keys'].reverse()
    if fault=='missing_account':packet['bank']['values'].pop()
    with pytest.raises(ValueError):programs.verify(order,build,core,LIMITS,review,packet)


@pytest.mark.asyncio
async def test_missing_future_wrong_program_or_pda_review_is_rejected_before_any_rpc():
    order,build,core,review,packet,rpc=await program_fixture();rpc.calls.clear()
    for changed in ({'pins':{}},{'reviewed_at':datetime.now(timezone.utc)+timedelta(seconds=1)},
        {'pins':{k:v for k,v in review.pins.items() if k!=TOKEN}}):
        with pytest.raises(ValueError):await programs.gather(order,build,core,LIMITS,review.model_copy(update=changed),rpc)
    with pytest.raises(programs.ProgramError,match='explicit_program_review_required'):
        await programs.gather(order,build,core,LIMITS,None,rpc)
    assert not rpc.calls
    bad=review.model_dump();bad['pins'][JUPITER]['programdata']=str(Pubkey.new_unique())
    with pytest.raises(ValueError):programs.Review.model_validate(bad)
    bad=review.model_dump();bad['pins'][TOKEN]['kind']='native';bad['pins'][TOKEN]['owner']=programs.NATIVE
    with pytest.raises(ValueError):programs.Review.model_validate(bad)


@pytest.mark.asyncio
async def test_program_reads_cannot_refresh_expired_core_or_claim_later_review_was_already_known():
    order,build,core,review,packet,rpc=await program_fixture()
    with pytest.raises(ValueError):programs.verify(order,build,core,LIMITS,review,packet,
        now=datetime.now(timezone.utc)+timedelta(seconds=11))
    later=review.model_copy(update={'reviewed_at':accounts.stamp(packet['received_at'])})
    packet['review_hash']=later.digest
    with pytest.raises(ValueError):programs.verify(order,build,core,LIMITS,later,packet)


def test_program_parser_refuses_unbounded_raw_or_advertised_allocations():
    for row in (None,envelope(b'a'*(programs.MAX_BINARY_BYTES+46)),envelope(b'abc')|{'space':True},
        envelope(b'abc')|{'space':programs.MAX_BINARY_BYTES+46}):
        with pytest.raises(ValueError):programs.normalized(row)


@pytest.mark.asyncio
@pytest.mark.parametrize('seconds',[-1,11])
async def test_synchronous_program_parse_cannot_publish_after_deadline_or_backward_clock(monkeypatch,seconds):
    order,build,core,review,packet,rpc=await program_fixture()
    start=datetime.now(timezone.utc);clocks=iter([start,start+timedelta(seconds=seconds)])
    class Clock:
        @staticmethod
        def now(_):return next(clocks)
    monkeypatch.setattr(programs,'datetime',Clock)
    with pytest.raises(programs.ProgramError,match='stale_program_observation'):
        await programs.gather(order,build,core,LIMITS,review,rpc)
