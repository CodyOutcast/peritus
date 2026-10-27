"""Whole observed instruction policy with synthetic metadata; no authority."""
import base64
from copy import deepcopy
import json
import subprocess
import uuid

import httpx
import psycopg
from psycopg.rows import dict_row
from pydantic import SecretStr
import pytest

from peritus.data.solana import AMM,TOKEN,FEE_PROGRAM
from peritus.db import make_pool
from peritus.execution import accounts,amm_economics,native_flows,simulation,statements,token_flows,trade_bounds,instruction_policy,compute,simulate,final_simulate,transaction
from peritus.execution.instructions import JUPITER,SYSTEM,COMPUTE
from test_cpi_statements import statement_fixture,inner
from test_instruction_analysis import LIMITS
from test_rent_observation import rent_account
from test_unsigned_simulation import ready
from test_final_simulation import measured


async def fixture(method='buy'):
    original=await statement_fixture(method);original[3]['rent_observation']={'state':'observed','account':rent_account()}
    return original


def check(f):
    order,build,candidate,result,_,_,_,packet,*_=f
    trace=simulation.trace_diagnostics(order,build,packet,LIMITS,candidate,result)
    native=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    tokens=token_flows.reconcile(candidate,result,trace,native)
    bounds=trade_bounds.reconcile(order,build,candidate,result,trace,tokens)
    economics=amm_economics.reconcile(order,build,candidate,result,trace,tokens,bounds,simulation_slot=1000)
    stmt=statements.reconcile(order,build,candidate,result,trace,tokens,bounds,economics)
    report=instruction_policy.reconcile(order,build,candidate,result,trace,native,tokens,stmt)
    return report,trace,native,tokens,stmt


@pytest.mark.asyncio
@pytest.mark.parametrize('method',['buy','sell','buy_exact_quote_in'])
async def test_every_observed_instruction_has_exact_policy_coverage_without_financial_authority(method):
    f=await fixture(method);report,_,native,tokens,stmt=check(f)
    assert native['state']=='reconciled',native
    assert tokens['state']=='reconciled' and stmt['state']=='partially_bound'
    assert report['state']=='verified_policy',report
    count=len(f[2].instruction_fingerprints)+sum(len(g['instructions']) for g in f[3]['inner_instructions'])
    assert report['instruction_count']==count and len(report['coverage'])==count
    assert len({(r['outer_index'],r['inner_index']) for r in report['coverage']})==count
    assert all(r['state']=='covered' and r['kind'] for r in report['coverage'])
    assert report['coverage_hash']==accounts.digest(report['coverage'])
    assert report['instruction_policy_verified']
    assert not any(report[k] for k in ('runtime_signer_attested','program_binaries_verified','effects_verified',
        'fill_authorized','signing_authorized','submission_authorized'))


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['unknown_program','unknown_fee','unknown_router','unknown_pump','set_authority',
    'nested_transfer','nested_fee','inner_compute','extra_pump','wrong_compute','unknown_system'])
async def test_balanced_sibling_nested_and_unknown_calls_cannot_hide_between_effect_checkers(fault):
    f=await fixture();candidate=f[2];result=f[3];roles=f[-1];group=result['inner_instructions'][0]['instructions']
    if fault=='unknown_program':extra=inner(candidate,roles['base_mint'],[],b'unknown',2)
    if fault=='unknown_fee':extra=inner(candidate,FEE_PROGRAM,[],b'unknown',3)
    if fault=='unknown_router':extra=inner(candidate,JUPITER,[],b'unknown',2)
    if fault=='unknown_pump':extra=inner(candidate,AMM,[],b'unknown',3)
    if fault=='set_authority':extra=inner(candidate,TOKEN,[roles['user_quote_token_account']],b'\x06'+bytes(34),3)
    if fault=='nested_transfer':extra=inner(candidate,TOKEN,[],b'\x03'+bytes(8),4)
    if fault=='nested_fee':extra=inner(candidate,TOKEN,[],b'\x03'+bytes(8),4)
    if fault=='inner_compute':extra=inner(candidate,COMPUTE,[],b'\x02'+(1).to_bytes(4,'little'),3)
    if fault=='extra_pump':extra=deepcopy(group[0]);extra['stackHeight']=2
    if fault=='unknown_system':extra=inner(candidate,SYSTEM,[],(12).to_bytes(4,'little'),3)
    if fault=='wrong_compute':
        f[2]=candidate.model_copy(update={'compute_units':candidate.compute_units-1})
    elif fault=='nested_transfer':
        transfer=next(i for i,ix in enumerate(group) if candidate.resolved_accounts[ix['programIdIndex']]['pubkey']==TOKEN)
        group.insert(transfer+1,extra)
    elif fault=='nested_fee':group.insert(2,extra)
    else:group.append(extra)
    report,*_=check(f)
    assert report['state']=='mismatch' and report['violations'],report
    assert not report['instruction_policy_verified']
    diagnostic={'result':f[3],'trace_analysis':{'binding_failures':[]},'instruction_policy':report}
    for name in ('token_transfer_reconciliation','native_balance_reconciliation','actual_trade_bounds','wallet_token_boundary',
        'amm_economic_comparison','cpi_statements'):diagnostic[name]={'violations':[]}
    assert simulation.rejection_code(diagnostic)=='instruction_policy_mismatch'


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['fee_metadata','native_source','token_source','statement_source','missing_statement','missing_token_context'])
async def test_missing_or_other_execution_proofs_are_incomplete_without_borrowed_success(fault):
    f=await fixture();candidate=f[2];result=f[3]
    if fault=='fee_metadata':result['balance_metadata']['fee_lamports']=None;result['balance_metadata']['state']='partial'
    _,trace,native,tokens,stmt=check(f)
    if fault=='native_source':native['simulation_result_hash']='0'*64
    if fault=='token_source':tokens['candidate_hash']='0'*64
    if fault=='statement_source':stmt['candidate_hash']='0'*64
    if fault=='missing_statement':stmt['observations']=[];stmt['state']='incomplete'
    if fault=='missing_token_context':tokens['transfers']=[];tokens['state']='incomplete'
    report=instruction_policy.reconcile(f[0],f[1],candidate,result,trace,native,tokens,stmt)
    assert report['state']=='incomplete' and report['pending'],report
    assert not report['instruction_policy_verified']


@pytest.mark.asyncio
@pytest.mark.parametrize('stage',['measurement','final_compute'])
async def test_original_policy_rejection_survives_retry_actual_dump_restore_and_stage_boundary(settings,tmp_path,stage):
    if stage=='measurement':
        settings,order,source,records,calls,respond=await ready(settings)
    else:
        settings,order,original,calls,respond=await measured(settings);source=uuid.UUID(original['id'])
    def attack(request):
        response=respond(request)
        if json.loads(request.content)['method']!='simulateTransaction':return response
        table='execution_simulation_attempt' if stage=='measurement' else 'execution_final_simulation'
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            row=conn.execute(f"SELECT prepared FROM {table} WHERE state='running'").fetchone()
        candidate=(transaction.Prepared if stage=='measurement' else compute.Derived).model_validate_json(json.dumps(row['prepared']))
        body=json.loads(response.content);keys=[r['pubkey'] for r in candidate.resolved_accounts]
        # Zero financial deltas, no known native/token/statement operation. The
        # old scoped verifiers could overlook this extra sibling instruction.
        body['result']['value']['innerInstructions'][0]['instructions'].append({'programIdIndex':keys.index(order.mint),
            'accounts':[],'data':'1','stackHeight':2})
        return httpx.Response(200,json=body)
    runner=simulate.run if stage=='measurement' else final_simulate.run
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(attack)) as client:
        first=await runner(pool,settings,source,50000,client=client)
        assert first['state']=='rejected' and first['error_code']=='instruction_policy_mismatch',first
        diagnostic=first['diagnostic'];policy=diagnostic['instruction_policy']
        assert policy['state']=='mismatch' and 'unreviewed_instruction_program' in policy['violations']
        assert all(not diagnostic[k] for k in ('cpi_accounts_verified','effects_verified','fill_authorized','signing_authorized','submission_authorized'))
        count=len(calls)
        empty=settings.model_copy(update={'helius_api_key':SecretStr(''),'jupiter_api_key':SecretStr('')})
        assert await runner(pool,empty,source,50000,client=client)==first
        assert len(calls)==count
    dump=tmp_path/'instruction-policy.dump'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    async with make_pool(settings.database_dsn) as pool:
        assert await runner(pool,empty,source,50000)==first
        assert len(calls)==count
        if stage=='measurement':
            with pytest.raises(ValueError,match='completed_measurement'):
                await final_simulate.run(pool,empty,uuid.UUID(first['id']),50000)


@pytest.mark.asyncio
async def test_compute_derivation_cannot_borrow_a_rejected_policy_measurement():
    f=await fixture();order,build,candidate,result,*_=f;packet=f[7]
    report=check(f)[0];now=accounts.stamp(packet['received_at'])
    # Explicit canonical diagnostic fixture for the one-way derivation contract.
    diagnostic={'version':'unsigned_simulation_diagnostic_v1','candidate_hash':candidate.digest,'order_hash':order.digest,
        'build_hash':build.digest,'packet_hash':accounts.digest(packet),'started_at':now.isoformat(),'received_at':now.isoformat(),
        'slot':packet['state']['slot'],'block_height':100,'result':result,'trace_analysis':{'binding_failures':[],'bound_pump_calls':[{}]},
        'instruction_policy':report|{'violations':['unreviewed_instruction_program']}}
    for key in ('program_binaries_verified','cpi_accounts_verified','effects_verified','simulation_verified','fill_authorized','signing_authorized','submission_authorized'):diagnostic[key]=False
    for key in ('token_transfer_reconciliation','native_balance_reconciliation','actual_trade_bounds','wallet_token_boundary','amm_economic_comparison','cpi_statements'):diagnostic[key]={'violations':[]}
    with pytest.raises(compute.ComputeError,match='instruction_policy_disagreement'):
        compute.derive(candidate,diagnostic,order,build,packet,LIMITS,now=now)
