import base64
import copy
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import shutil

import pytest
from solders.pubkey import Pubkey
from solders.compute_budget import set_compute_unit_limit,set_compute_unit_price
from solders.system_program import create_account_with_seed,transfer

from peritus.data.solana import AMM,SOL,TOKEN,TOKEN_2022,GLOBAL_CONFIG,FEE_CONFIG,FEE_PROGRAM
from peritus.execution.instructions import (Decoder,InstructionError,Limits,analyze,primitive,associated,pda,
    JUPITER,COMPUTE,SYSTEM,ASSOCIATED)
from peritus.execution.jupiter import BuildEvidence,BuildError,parse_build
from peritus.research.files import canonical
from peritus.research.evaluate import audit_compatible
from test_jupiter_build import order,payload

GOLD=json.loads(Path('tests/fixtures/jupiter_routes.json').read_text())
LIMITS=Limits(1400000,50000,3000000)


def meta(key,signer=False,writable=False):return {'pubkey':str(key),'isSigner':signer,'isWritable':writable}
def instruction(program,data,accounts):
    return {'programId':program,'data':base64.b64encode(data).decode(),'accounts':accounts}
def sdk_instruction(value):
    return instruction(str(value.program_id),bytes(value.data),[meta(a.pubkey,a.is_signer,a.is_writable) for a in value.accounts])


def evidence(request,body):
    now=datetime.now(timezone.utc);wire=canonical(body)
    return BuildEvidence(order_hash=request.digest,request_started_at=now,received_at=now,elapsed_microseconds=0,
        response_sha256=hashlib.sha256(wire).hexdigest(),response_bytes=len(wire),build=parse_build(body,request))


def bundle(side='buy',shared=False,base_program=TOKEN,seeded=False,*,request=None):
    request=request or order(side);body=payload(request)
    wsol=associated(request.wallet,SOL,TOKEN);base=associated(request.wallet,request.mint,base_program)
    if seeded:
        wsol=str(Pubkey.create_with_seed(Pubkey.from_string(request.wallet),'operation',Pubkey.from_string(TOKEN)))
        creation=create_account_with_seed({'from_pubkey':Pubkey.from_string(request.wallet),'to_pubkey':Pubkey.from_string(wsol),
            'base':Pubkey.from_string(request.wallet),'seed':'operation','owner':Pubkey.from_string(TOKEN),
            'lamports':2000000+(request.amount if side=='buy' else 0),'space':165})
        body['setupInstructions']=[sdk_instruction(creation),instruction(TOKEN,b'\x12'+bytes(Pubkey.from_string(request.wallet)),
            [meta(wsol,writable=True),meta(SOL)])]
    source_mint,dest_mint=(SOL,request.mint) if side=='buy' else (request.mint,SOL)
    source_program,dest_program=(TOKEN,base_program) if side=='buy' else (base_program,TOKEN)
    source,destination=(wsol,base) if side=='buy' else (base,wsol)
    method='shared_accounts_route_v2' if shared else 'route_v2'
    if shared:
        authority=pda(JUPITER,b'authority',b'\x07')
        accounts=[meta(authority),meta(request.wallet,signer=True),meta(source,writable=True),
            meta(associated(authority,source_mint,source_program),writable=True),
            meta(associated(authority,dest_mint,dest_program),writable=True),meta(destination,writable=True),
            meta(source_mint),meta(dest_mint),meta(source_program),meta(dest_program)]
    else:
        accounts=[meta(request.wallet,signer=True),meta(source,writable=True),meta(destination,writable=True),
            meta(source_mint),meta(dest_mint),meta(source_program),meta(dest_program),meta(JUPITER)]
    accounts+=[meta(pda(JUPITER,b'__event_authority')),meta(JUPITER)]
    # Synthetic remaining accounts deliberately provide no role/ownership proof.
    accounts+=[meta(key,writable=key==request.pool) for key in (AMM,request.pool,GLOBAL_CONFIG,FEE_CONFIG,FEE_PROGRAM,request.mint,SOL)]
    golden=next(c for c in GOLD['cases'] if c['method']==method and c['side']==side)
    encoded=bytearray.fromhex(golden['hex']);offset=25 if shared else 24
    start=9 if shared else 8
    encoded[start:start+8]=request.amount.to_bytes(8,'little')
    encoded[start+8:start+16]=int(body['outAmount']).to_bytes(8,'little')
    encoded[offset:offset+2]=request.slippage_bps.to_bytes(2,'little')
    body['swapInstruction']=instruction(JUPITER,bytes(encoded),accounts)
    body['computeBudgetInstructions']=[sdk_instruction(set_compute_unit_price(30000))]
    body['cleanupInstruction']=instruction(TOKEN,b'\x09',[meta(wsol,writable=True),meta(request.wallet,writable=True),meta(request.wallet,signer=True)])
    return request,body


@pytest.mark.parametrize('golden',GOLD['cases'],ids=lambda v:v['method']+'_'+v['side'])
def test_primary_idl_static_route_bytes_decode_with_exact_field_order(golden):
    decoded=Decoder().route(bytes.fromhex(golden['hex']))
    assert decoded.method==golden['method'] and decoded.authority_id==golden['authority_id']
    assert decoded.amount==GOLD['amount'] and decoded.quoted_output==GOLD['quoted_output']
    assert decoded.slippage_bps==GOLD['slippage_bps'] and decoded.swap==golden['swap']
    assert (decoded.weight_bps,decoded.input_index,decoded.output_index)==(10000,0,1)
    assert decoded.platform_fee_bps==decoded.positive_slippage_bps==0
    data=bytes.fromhex(golden['hex'])
    for short in (data[:7],data[:-1],data+b'\x00'):
        with pytest.raises(InstructionError):Decoder().route(short)


@pytest.mark.parametrize('side',['buy','sell'])
@pytest.mark.parametrize('shared',[False,True])
@pytest.mark.parametrize('base_program',[TOKEN,TOKEN_2022])
@pytest.mark.parametrize('seeded',[False,True])
def test_v2_direct_shared_token_variants_and_sdk_seeded_wrap_analyze_without_authority(side,shared,base_program,seeded):
    request,body=bundle(side,shared,base_program,seeded)
    result=analyze(request,evidence(request,body),LIMITS,base_program)
    assert result['route']['amount']==str(request.amount) and result['route']['swap'].startswith('PumpSwapBuy' if side=='buy' else 'PumpSwapSell')
    assert result['maximum_priority_fee_lamports']=='42000' and result['seeded_wsol']==seeded
    assert result['limits_hash']==LIMITS.digest and result['conservative_output_floor']=='99'
    assert all(result[key] is False for key in ('account_state_verified','cpi_accounts_verified','simulation_verified',
        'instructions_validated','fill_authorized','signing_authorized'))


def mutate_route(body,offset,value):
    data=bytearray(base64.b64decode(body['swapInstruction']['data']));data[offset:offset+len(value)]=value
    body['swapInstruction']['data']=base64.b64encode(data).decode()


@pytest.mark.parametrize('offset,data',[(8,b'\x01'),(16,b'\x65'),(24,b'\x65'),(26,b'\x01'),(28,b'\x01'),
    (30,b'\x02'),(34,b'\x00'),(34,b'\x64'),(35,b'\x00\x00'),(37,b'\x01'),(38,b'\x00')])
def test_reported_route_cannot_hide_changed_encoded_amounts_fees_side_weight_or_topology(offset,data):
    request,body=bundle();mutate_route(body,offset,data)
    with pytest.raises((InstructionError,BuildError)):analyze(request,evidence(request,body),LIMITS,TOKEN)


@pytest.mark.parametrize('index,field,value',[(0,'pubkey',SOL),(0,'isSigner',False),(1,'pubkey',SOL),
    (2,'pubkey',SOL),(3,'isWritable',True),(4,'pubkey',SOL),(5,'pubkey',TOKEN_2022),
    (7,'pubkey',SOL),(8,'pubkey',SOL),(9,'isWritable',True)])
def test_fixed_route_roles_reject_foreign_destinations_programs_and_privilege_changes(index,field,value):
    request,body=bundle();body['swapInstruction']['accounts'][index][field]=value
    with pytest.raises((InstructionError,BuildError)):analyze(request,evidence(request,body),LIMITS,TOKEN)


def test_missing_fee_program_and_shared_authority_mismatch_are_not_approved():
    request,body=bundle(shared=True)
    body['swapInstruction']['accounts'][0]['pubkey']=SOL
    with pytest.raises(InstructionError):analyze(request,evidence(request,body),LIMITS,TOKEN)
    request,body=bundle();body['swapInstruction']['accounts']=body['swapInstruction']['accounts'][:-1]
    with pytest.raises(InstructionError):analyze(request,evidence(request,body),LIMITS,TOKEN)


def test_sdk_system_transfer_compute_bytes_and_exact_token_instruction_lengths():
    payer,target=Pubkey.new_unique(),Pubkey.new_unique()
    data=bytes(transfer({'from_pubkey':payer,'to_pubkey':target,'lamports':1234567}).data)
    assert primitive(SYSTEM,data)=={'kind':'sol_transfer','lamports':1234567}
    assert primitive(COMPUTE,bytes(set_compute_unit_limit(1400000).data))=={'kind':'compute_limit','value':1400000}
    assert primitive(TOKEN,b'\x0c'+(7).to_bytes(8,'little')+b'\x06')=={'kind':'transfer_checked','amount':7,'decimals':6}
    assert primitive(TOKEN_2022,b'\x16')=={'kind':'immutable_owner'}
    for program,data in ((SYSTEM,data+b'\x00'),(TOKEN,b'\x04'),(TOKEN,b'\x11\x00'),
        (COMPUTE,b'\x01'+bytes(4)),(ASSOCIATED,b'\x02'),(TOKEN,b'\x16'),(SOL,b'\x00')):
        with pytest.raises(InstructionError):primitive(program,data)


def test_outer_setup_transfer_close_and_fee_limits_use_decoded_bytes_and_accounts():
    request,body=bundle();wsol=associated(request.wallet,SOL,TOKEN)
    wrapping=sdk_instruction(transfer({'from_pubkey':Pubkey.from_string(request.wallet),'to_pubkey':Pubkey.from_string(wsol),'lamports':request.amount}))
    body['setupInstructions']=[wrapping,instruction(TOKEN,b'\x11',[meta(wsol,writable=True)])]
    assert analyze(request,evidence(request,body),LIMITS,TOKEN)['explicit_setup_lamports']==str(request.amount)
    bad=copy.deepcopy(body);bad['setupInstructions'][0]['accounts'][1]['pubkey']=SOL
    with pytest.raises(InstructionError):analyze(request,evidence(request,bad),LIMITS,TOKEN)
    bad=copy.deepcopy(body);bad['cleanupInstruction']['accounts'][1]['pubkey']=SOL
    with pytest.raises(InstructionError):analyze(request,evidence(request,bad),LIMITS,TOKEN)
    bad=copy.deepcopy(body);bad['computeBudgetInstructions']*=2
    with pytest.raises(InstructionError,match='duplicate_compute'):analyze(request,evidence(request,bad),LIMITS,TOKEN)
    bad=copy.deepcopy(body);bad['computeBudgetInstructions']=[sdk_instruction(set_compute_unit_price(40000))]
    with pytest.raises(InstructionError,match='priority_fee'):analyze(request,evidence(request,bad),LIMITS,TOKEN)
    bad=copy.deepcopy(body);bad['otherInstructions']=[wrapping]
    with pytest.raises(InstructionError,match='other_instruction'):analyze(request,evidence(request,bad),LIMITS,TOKEN)


def test_associated_account_binding_and_no_free_seeded_creation_or_initialization():
    request,body=bundle();target=associated(request.wallet,request.mint,TOKEN)
    body['setupInstructions']=[instruction(ASSOCIATED,b'\x01',[meta(request.wallet,signer=True,writable=True),meta(target,writable=True),
        meta(request.wallet),meta(request.mint),meta(SYSTEM),meta(TOKEN)])]
    assert analyze(request,evidence(request,body),LIMITS,TOKEN)['associated_accounts']==[target]
    bad=copy.deepcopy(body);bad['setupInstructions'][0]['accounts'][2]['pubkey']=SOL
    with pytest.raises(InstructionError):analyze(request,evidence(request,bad),LIMITS,TOKEN)
    request,body=bundle(seeded=True)
    with pytest.raises(InstructionError,match='funding_bound'):analyze(request,evidence(request,body),Limits(1400000,50000,1),TOKEN)
    body['setupInstructions'].pop()
    with pytest.raises(InstructionError,match='uninitialized'):analyze(request,evidence(request,body),LIMITS,TOKEN)


def test_duplicate_meta_cannot_escalate_readonly_program_and_setup_order_is_not_ignored():
    request,body=bundle()
    body['swapInstruction']['accounts'].append(meta(JUPITER,writable=True))
    with pytest.raises(InstructionError,match='privilege_escalation'):analyze(request,evidence(request,body),LIMITS,TOKEN)
    request,body=bundle(seeded=True);body['setupInstructions'].reverse()
    with pytest.raises(InstructionError,match='initialization'):analyze(request,evidence(request,body),LIMITS,TOKEN)


def test_priority_fee_ceiling_rounds_up_and_limit_inputs_cannot_be_boolean_or_excessive():
    request,body=bundle()
    body['computeBudgetInstructions']=[sdk_instruction(set_compute_unit_price(1))]
    assert analyze(request,evidence(request,body),Limits(1,1,0),TOKEN)['maximum_priority_fee_lamports']=='1'
    with pytest.raises(InstructionError,match='priority_fee'):analyze(request,evidence(request,body),Limits(1,0,0),TOKEN)
    for values in ((True,1,0),(1400001,1,0),(1,-1,0)):
        with pytest.raises(InstructionError):Limits(*values)


def test_pump_exact_in_and_sell_args_have_no_hidden_tail_or_volume_authority():
    decoder=Decoder()
    for method in decoder.pump['instructions']:
        data=bytes(method['discriminator'])+(123).to_bytes(8,'little')+(90).to_bytes(8,'little')
        if method['name']!='sell':data+=b'\x01'
        result=decoder.pump_instruction(data)
        assert result['kind']==method['name'] and result.get('track_volume',True) is True
        with pytest.raises(InstructionError):decoder.pump_instruction(data+b'\x00')
        with pytest.raises(InstructionError):decoder.pump_instruction(data[:-1])
    with pytest.raises(InstructionError):decoder.pump_instruction(bytes(25))


def test_unrelated_execution_idls_do_not_invalidate_frozen_native_auditor_but_real_decoder_drift_does(tmp_path):
    frozen=tmp_path/'frozen'
    shutil.copytree('src/peritus/data',frozen/'src/peritus/data')
    shutil.copytree('config',frozen/'config')
    for name in ('dataset.py','files.py'):
        target=frozen/'src/peritus/research'/name;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(Path('src/peritus/research')/name,target)
    (frozen/'config/idl/jupiter_router.json').unlink();(frozen/'config/idl/pump_swap_instructions.json').unlink()
    audit_compatible(Path.cwd(),frozen)
    with (frozen/'config/idl/pump_fees.json').open('a') as target:target.write('\n')
    with pytest.raises(ValueError,match='Native auditor'):
        audit_compatible(Path.cwd(),frozen)
