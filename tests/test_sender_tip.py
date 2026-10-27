"""Labeled native/provider data; no real key, provider call or submission."""
import base64
from datetime import timezone
import hashlib
from pathlib import Path

import pytest
import psycopg
from solders.transaction import VersionedTransaction

from peritus.execution import acceptance,accounts,sender_contract,native_flows
from peritus.execution.jupiter import BuildOrder
from peritus.research.files import canonical
from test_jupiter_build import order
from test_whole_execution import full_fixture


def test_zero_tip_preserves_original_order_json_identity_and_provider_parameters():
    request=order();original=request.model_dump(mode='json')
    assert 'sender_tip_lamports' not in original
    assert request.digest==hashlib.sha256(canonical(original)).hexdigest()
    assert BuildOrder.model_validate_json(canonical(original))==request
    tipped=BuildOrder.model_validate_json(canonical(original|{'sender_tip_lamports':5000}))
    assert tipped.digest!=request.digest and tipped.parameters()==request.parameters()
    assert 'tipAmount' not in tipped.parameters() and sender_contract.instruction(request) is None


@pytest.mark.parametrize('value',[True,'5000',-1,1,4999,100000001])
def test_tip_is_a_bounded_original_integer_before_any_provider_io(value):
    with pytest.raises(ValueError):BuildOrder.model_validate(order().model_dump()|{'sender_tip_lamports':value})


@pytest.mark.asyncio
@pytest.mark.parametrize('method',['buy','sell','buy_exact_quote_in'])
async def test_local_tip_preserves_provider_build_and_passes_whole_original_effect_equations(method):
    request=order('sell' if method=='sell' else 'buy').model_copy(update={'sender_tip_lamports':5000})
    f=await full_fixture(method,request=request)
    result=acceptance.assess(**f)
    assert result['technically_verified'],result
    assert result['wallet_operating_costs']['sender_tip_lamports']=='5000'
    assert result['wallet_operating_costs']['network_fee_lamports']=='47000'
    assert result['wallet_operating_costs']['unrecovered_setup_lamports']=='0'
    assert f['build'].build.otherInstructions==[]
    tx=VersionedTransaction.from_bytes(base64.b64decode(f['candidate'].transaction_base64))
    last=tx.message.instructions[-1]
    assert bytes(last.data)==b'\x02\x00\x00\x00'+(5000).to_bytes(8,'little')
    assert [f['candidate'].resolved_accounts[i]['pubkey'] for i in last.accounts]==[request.wallet,sender_contract.RECIPIENT]
    observed=f['diagnostic']['native_balance_reconciliation']
    tips=[flow for flow in observed['flows'] if flow['kind']=='sender_tip']
    assert len(tips)==1 and tips[0]['lamports']=='5000' and tips[0]['depth']==1
    assert not result['submission_authorized'] and not result['trading_authorized']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['recipient_owner','recipient_data','delta','missing_tip'])
async def test_tip_account_and_observed_effect_disagreements_do_not_become_whole_acceptance(fault):
    request=order().model_copy(update={'sender_tip_lamports':5000});f=await full_fixture(request=request)
    r=f['diagnostic']['result'];candidate=f['candidate']
    index=candidate.observation_addresses.index(sender_contract.RECIPIENT)
    if fault=='recipient_owner':r['post_accounts'][index]['owner']=request.wallet
    if fault=='recipient_data':r['post_accounts'][index].update(data=['AA==','base64'],space=1)
    if fault=='delta':
        key=next(i for i,v in enumerate(candidate.resolved_accounts) if v['pubkey']==sender_contract.RECIPIENT)
        r['balance_metadata']['post_lamports'][key]=str(int(r['balance_metadata']['post_lamports'][key])+1)
        r['post_accounts'][index]['lamports']+=1
    if fault=='missing_tip':
        # No tip in the recorded stream cannot be replaced by a provider flag.
        from peritus.execution import token_flows
        original=list(token_flows.instructions(candidate,r))
        from unittest.mock import patch
        with patch.object(token_flows,'instructions',return_value=iter(original[:-1])):
            native=native_flows.reconcile(candidate,r,f['diagnostic']['trace_analysis'],f['order'],f['limits'])
        assert 'sender_tip_amount_disagreement' in native['violations'];return
    assert not acceptance.assess(**f)['technically_verified']


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['owner','data','executable'])
async def test_sender_recipient_requires_original_plain_system_account_before_simulation(fault):
    request=order().model_copy(update={'sender_tip_lamports':5000});f=await full_fixture(request=request)
    state=f['core']['state'];value=state['values'][state['keys'].index(sender_contract.RECIPIENT)]
    if fault=='owner':value['owner']=request.wallet
    if fault=='data':value.update(data=['AA==','base64'],space=1)
    if fault=='executable':value['executable']=True
    with pytest.raises(ValueError,match='sender_tip_account_identity_or_alias'):
        accounts.verify(f['order'],f['build'],f['core'],f['limits'])


@pytest.mark.parametrize('instructions',[[],[{'kind':'zero_price'}]])
def test_sender_requires_positive_bounded_compute_price_in_the_original_build(instructions):
    from test_instruction_analysis import bundle,evidence,LIMITS,analyze,sdk_instruction
    from peritus.data.solana import TOKEN
    from solders.compute_budget import set_compute_unit_price
    request=order().model_copy(update={'sender_tip_lamports':5000});request,body=bundle(request=request)
    body['computeBudgetInstructions']=[sdk_instruction(set_compute_unit_price(0))] if instructions else []
    with pytest.raises(ValueError,match='sender_compute_price_required'):analyze(request,evidence(request,body),LIMITS,TOKEN)


@pytest.mark.asyncio
async def test_original_tip_order_cannot_change_after_quote_and_restore_checks_detect_missing_column(settings):
    from test_whole_execution import durable
    from peritus.execution.quote_operations import from_row
    from psycopg.rows import dict_row
    request=order().model_copy(update={'sender_tip_lamports':5000})
    await durable(settings,request=request)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM jupiter_build_operation').fetchone()
        row=row|{name:row[name].astimezone(timezone.utc) for name in ('decision_at','not_before','expires_at')}
        assert from_row(row).sender_tip_lamports==5000
        with pytest.raises(psycopg.errors.RaiseException):
            with conn.transaction():conn.execute('UPDATE jupiter_build_operation SET sender_tip_lamports=10000')
        recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- original_sender_tip_restore_v1_begin')
        end=recipe.index('  -- original_sender_tip_restore_v1_end',start)
        conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
        with pytest.raises(psycopg.errors.RaiseException,match='Original Sender tip'):
            with conn.transaction():
                conn.execute('ALTER TABLE jupiter_build_operation DROP COLUMN sender_tip_lamports')
                conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
