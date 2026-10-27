"""Same-response account mechanics only; no real bank, signature or provider."""
import base64
from copy import deepcopy

import pytest
from solders.pubkey import Pubkey

from peritus.data.solana import TOKEN,TOKEN_2022,SOL
from peritus.execution import accounts,effect_accounts,native_flows,simulation
from test_native_flow_reconciliation import native_fixture,close_post
from test_instruction_analysis import LIMITS


def set_bytes(value,offset,data):
    raw=bytearray(accounts.data(value));raw[offset:offset+len(data)]=data
    value['data'][0]=base64.b64encode(raw).decode();value['space']=len(raw)


@pytest.mark.asyncio
@pytest.mark.parametrize('side',['buy','sell'])
@pytest.mark.parametrize('cleanup',[False,True])
async def test_complete_writable_postconditions_controls_rent_identity_and_close_proof(side,cleanup):
    candidate,result,trace,roles,order,raw=await native_fixture(side,cleanup=cleanup)
    if cleanup:close_post(candidate,result,roles['user_quote_token_account'],order.wallet)
    native=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    checked=effect_accounts.reconcile(candidate,result,native)
    assert checked['state']=='verified_postconditions',checked
    assert checked['postconditions_verified'] and checked['candidate_hash']==candidate.digest
    assert all(row['state'] in ('present','absent') for row in checked['writable_coverage'])
    assert not any(checked[k] for k in ('pre_state_bank_identity_proven','complete_account_effects_verified','effects_verified',
        'fill_authorized','signing_authorized','submission_authorized'))
    facts={row['address']:row for row in checked['account_facts']}
    if cleanup:assert roles['user_quote_token_account'] not in facts
    else:
        wsol=facts[roles['user_quote_token_account']]
        assert wsol['native_reserve_lamports'] is not None and int(wsol['unsynced_native_lamports'])==0
    assert facts[order.mint]['kind']=='mint' and facts[order.mint]['mint_authority'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['delegate','delegated_without_option','external_close','frozen','uninitialized','native_option',
    'native_on_base','wrong_native_program','underbacked','zero_reserve','unsupported_extension','below_rent',
    'owner_changed','token_metadata_missing','payer_owner','payer_data','writable_executable','disappeared','native_post_vector'])
async def test_balance_equality_never_hides_unsafe_post_account_semantics(fault):
    candidate,result,trace,roles,order,raw=await native_fixture()
    native=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    address=roles['user_quote_token_account'] if fault in ('native_option','wrong_native_program','underbacked','zero_reserve') else roles['user_base_token_account']
    index=next(i for i,m in enumerate(candidate.resolved_accounts) if m['pubkey']==address)
    value=result['post_accounts'][candidate.observation_addresses.index(address)]
    payer=result['post_accounts'][candidate.observation_addresses.index(order.wallet)]
    if fault=='delegate':set_bytes(value,72,b'\x01\x00\x00\x00')
    if fault=='delegated_without_option':set_bytes(value,121,(1).to_bytes(8,'little'))
    if fault=='external_close':set_bytes(value,129,b'\x01\x00\x00\x00'+bytes(Pubkey.new_unique()))
    if fault=='frozen':set_bytes(value,108,b'\x02')
    if fault=='uninitialized':set_bytes(value,108,b'\x00')
    if fault=='native_option':set_bytes(value,109,b'\x02\x00\x00\x00')
    if fault=='native_on_base':set_bytes(value,109,b'\x01\x00\x00\x00')
    if fault=='wrong_native_program':value['owner']=TOKEN_2022
    if fault=='underbacked':value['lamports']=int.from_bytes(accounts.data(value)[113:121],'little')-1
    if fault=='zero_reserve':set_bytes(value,113,bytes(8))
    if fault=='unsupported_extension':
        value['owner']=TOKEN_2022;value['data'][0]=base64.b64encode(accounts.data(value)+b'\x02\x08\x00\x01\x00\x01').decode();value['space']=len(accounts.data(value))
    if fault=='below_rent':value['lamports']=1
    if fault=='owner_changed':set_bytes(value,32,bytes(Pubkey.new_unique()))
    if fault=='token_metadata_missing':result['balance_metadata']['post_tokens']=[r for r in result['balance_metadata']['post_tokens'] if r['account_index']!=index]
    if fault=='payer_owner':payer['owner']=TOKEN
    if fault=='payer_data':payer['data'][0]=base64.b64encode(b'hidden state').decode();payer['space']=12
    if fault=='writable_executable':value['executable']=True
    if fault=='disappeared':
        result['post_accounts'][candidate.observation_addresses.index(address)]=None
        result['balance_metadata']['post_lamports'][index]='0';result['balance_metadata']['post_tokens']=[r for r in result['balance_metadata']['post_tokens'] if r['account_index']!=index]
    if fault=='native_post_vector':result['balance_metadata']['post_lamports'][index]=str(value['lamports']+1)
    # Rebind the diagnostic source identity so this exercises the actual semantic
    # mismatch, not merely the changed result's old checksum.
    native['simulation_result_hash']=accounts.digest(result)
    checked=effect_accounts.reconcile(candidate,result,native)
    assert checked['state'] in ('mismatch','incomplete') and not checked['postconditions_verified'],checked
    assert checked['violations'] or checked['pending']


@pytest.mark.asyncio
async def test_missing_writable_observation_metadata_and_old_bank_cannot_become_zero_or_same_bank_proof():
    candidate,result,trace,roles,order,raw=await native_fixture()
    native=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    changed=candidate.model_copy(update={'observation_addresses':candidate.observation_addresses[1:]})
    changed_result=deepcopy(result);changed_result['post_accounts']=changed_result['post_accounts'][1:]
    source=native|{'candidate_hash':changed.digest,'simulation_result_hash':accounts.digest(changed_result)}
    checked=effect_accounts.reconcile(changed,changed_result,source)
    assert 'writable_post_account_bytes_missing' in checked['pending']
    result['balance_metadata']['state']='partial';native['simulation_result_hash']=accounts.digest(result)
    assert 'same_execution_metadata_incomplete' in effect_accounts.reconcile(candidate,result,native)['pending']
    assert 'native_account_postcondition_source_mismatch' in effect_accounts.reconcile(candidate,result,native|{'candidate_hash':'0'*64})['pending']


@pytest.mark.asyncio
async def test_unsynced_native_lamports_are_not_fabricated_token_balance_or_rent_refund():
    candidate,result,trace,roles,order,raw=await native_fixture()
    value=result['post_accounts'][candidate.observation_addresses.index(roles['user_quote_token_account'])]
    before=effect_accounts.token_fact(value);value['lamports']+=17
    after=effect_accounts.token_fact(value)
    assert before['amount']==after['amount'] and after['unsynced_native_lamports']=='17'
    assert before['native_reserve_lamports']==after['native_reserve_lamports']


@pytest.mark.asyncio
async def test_same_bank_mint_controls_writable_mint_and_metadata_coverage_are_not_assumed():
    candidate,result,trace,roles,order,raw=await native_fixture()
    native=native_flows.reconcile(candidate,result,trace,order,LIMITS)
    mint=result['post_accounts'][candidate.observation_addresses.index(order.mint)]
    set_bytes(mint,0,b'\x01\x00\x00\x00')
    native['simulation_result_hash']=accounts.digest(result)
    assert 'unsupported_post_mint_controls' in effect_accounts.reconcile(candidate,result,native)['violations']
    candidate,result,trace,roles,order,raw=await native_fixture()
    mint_index=next(i for i,m in enumerate(candidate.resolved_accounts) if m['pubkey']==order.mint)
    metas=deepcopy(candidate.resolved_accounts);metas[mint_index]['isWritable']=True
    changed=candidate.model_copy(update={'resolved_accounts':metas})
    native=native_flows.reconcile(candidate,result,trace,order,LIMITS)|{'candidate_hash':changed.digest}
    assert 'writable_trading_mint' in effect_accounts.reconcile(changed,result,native)['violations']


@pytest.mark.asyncio
async def test_new_account_mismatch_is_a_terminal_final_diagnostic_and_original_retry_never_refreshes(settings):
    import httpx
    import json
    import uuid
    from peritus.db import make_pool
    from peritus.execution import final_simulate
    from test_final_simulation import measured
    settings,order,original,calls,respond=await measured(settings)
    def unsafe(http):
        response=respond(http);body=json.loads(response.content)
        if json.loads(http.content)['method']=='simulateTransaction':
            candidate=original['prepared'];idx=candidate.observation_addresses.index(order.wallet)
            body['result']['value']['accounts'][idx]['owner']=TOKEN
        return httpx.Response(200,json=body)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(unsafe)) as client:
        first=await final_simulate.run(pool,settings,uuid.UUID(original['id']),50000,client=client)
        assert first['state']=='rejected' and first['error_code']=='account_postcondition_mismatch'
        facts=first['diagnostic']['account_postconditions']
        assert 'payer_system_postcondition' in facts['violations'] and not facts['effects_verified']
        count=len(calls)
        assert await final_simulate.run(pool,settings,uuid.UUID(original['id']),50000,client=client)==first
        assert len(calls)==count


@pytest.mark.asyncio
async def test_compute_measurement_cannot_advance_after_account_postcondition_mismatch():
    from peritus.execution import compute
    from test_derived_compute import measured
    parent,diagnostic,order,build,packet,*_=await measured()
    diagnostic['account_postconditions']['violations']=['payer_system_postcondition']
    with pytest.raises(compute.ComputeError,match='account_disagreement'):
        compute.derive(parent,diagnostic,order,build,packet,LIMITS)


@pytest.mark.asyncio
async def test_sql_rejects_new_missing_mismatched_or_authorized_postconditions_and_retains_old_terminal_bytes(settings):
    import httpx
    import psycopg
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
    from peritus.db import make_pool
    from peritus.execution import simulate
    from test_unsigned_simulation import ready
    settings,order,source,records,calls,respond=await ready(settings)
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        first=await simulate.run(pool,settings,source,50000,client=client)
    assert first['state']=='completed'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        original=conn.execute('SELECT * FROM execution_simulation_attempt WHERE id=%s',(first['id'],)).fetchone()
        # Test the real new guard using the exact original row in a temporary
        # table. The immutable original table is untouched; no guard is disabled.
        conn.execute('CREATE TEMP TABLE fixture_postcondition_guard (LIKE execution_simulation_attempt INCLUDING DEFAULTS)')
        conn.execute('CREATE TRIGGER actual_postcondition_guard BEFORE UPDATE ON fixture_postcondition_guard FOR EACH ROW EXECUTE FUNCTION guard_simulation_account_postconditions()')
        conn.execute('INSERT INTO fixture_postcondition_guard SELECT * FROM execution_simulation_attempt WHERE id=%s',(first['id'],))
        for change in ({'account_postconditions':None}, {'account_postconditions':original['diagnostic']['account_postconditions']|{'candidate_hash':'0'*64}},
            {'account_postconditions':original['diagnostic']['account_postconditions']|{'effects_verified':True}},
            {'account_postconditions':original['diagnostic']['account_postconditions']|{'violations':['hidden_change'],'state':'mismatch'}}):
            diagnostic=original['diagnostic']|change
            with pytest.raises(psycopg.errors.RaiseException,match='postconditions'):
                with conn.transaction():conn.execute('UPDATE fixture_postcondition_guard SET diagnostic=%s',(Jsonb(diagnostic),))
        conn.execute('UPDATE fixture_postcondition_guard SET diagnostic=diagnostic')
        assert conn.execute('SELECT diagnostic_hash,diagnostic FROM execution_simulation_attempt WHERE id=%s',(first['id'],)).fetchone()=={
            'diagnostic_hash':original['diagnostic_hash'],'diagnostic':original['diagnostic']}
        from pathlib import Path
        source=Path('deploy/restore-check.sh').read_text()
        start=source.index('  -- simulation_postconditions_restore_v1_begin');end=source.index('  -- simulation_postconditions_restore_v1_end',start)
        conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')


@pytest.mark.asyncio
async def test_transient_created_synced_and_closed_wsol_requires_actual_lifecycle_without_fake_zero_token_rows():
    from test_native_flow_reconciliation import transient_fixture
    order,build,candidate,result,trace,native,tokens,roles=await transient_fixture()
    checked=effect_accounts.reconcile(candidate,result,native)
    assert checked['state']=='verified_postconditions',checked
    assert next(r for r in checked['writable_coverage'] if r['address']==roles['user_quote_token_account'])['state']=='absent'
    assert all(r['address']!=roles['user_quote_token_account'] for r in checked['account_facts'])
    # No pre token row exists for the transient account. Native conservation is
    # separately required; this check must not invent a persistent zero holding.
    assert checked['pre_state_bank_identity_proven'] is False


@pytest.mark.asyncio
async def test_absent_option_payloads_do_not_gain_authority_and_immutable_owner_is_allowed():
    candidate,result,trace,roles,order,raw=await native_fixture()
    value=deepcopy(result['post_accounts'][candidate.observation_addresses.index(roles['user_base_token_account'])])
    set_bytes(value,76,bytes(Pubkey.new_unique())) # delegate option stays None.
    set_bytes(value,133,bytes(Pubkey.new_unique())) # close authority option stays None.
    original=effect_accounts.token_fact(value)
    assert original['delegate'] is None and original['close_authority'] is None
    # Reviewed Token2022 ImmutableOwner changes the layout, not transfer units.
    value['owner']=TOKEN_2022;value['data'][0]=base64.b64encode(accounts.data(value)+b'\x02\x07\x00\x00\x00').decode();value['space']=170
    checked=effect_accounts.token_fact(value)
    assert checked['amount']==original['amount'] and checked['extensions']==[{'type':7,'name':'ImmutableOwner','length':0}]
