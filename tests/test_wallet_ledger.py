"""Public signed wire + explicitly synthetic node metadata/accounting fixtures.

No keys, signing, RPC or real-chain effects. Favorable deltas prove mechanics
only. Every financial/history/signing admission flag remains false.
"""
import base64
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest
from solders.pubkey import Pubkey
from solders.transaction import VersionedTransaction

from peritus.data.solana import SOL,TOKEN
from peritus.execution import accounts,wallet_ledger as ledger,wallet_receipt as receipts
from peritus.execution.wallet_ledger_store import LedgerStore,digest,finality
from peritus.research.files import canonical
from test_execution_signature import prepare,raw_signed,public_wire,FIXTURE
from test_capture_boundary import ROLE,install_grants

PUBLIC=json.loads(FIXTURE.read_text());WALLET=PUBLIC['wallet']
MESSAGE=VersionedTransaction.from_bytes(base64.b64decode(PUBLIC['transaction_base64'])).message
KEYS=[str(k) for k in MESSAGE.account_keys]+[str(Pubkey.new_unique()) for _ in range(5)]
MINT=KEYS[13];BLOCK=str(Pubkey.new_unique());OTHER_BLOCK=str(Pubkey.new_unique())


def token(index,amount,owner=WALLET,mint=MINT):
    return {'accountIndex':index,'mint':mint,'owner':owner,'programId':TOKEN,
        'uiTokenAmount':{'amount':str(amount),'decimals':9 if mint==SOL else 6,'uiAmount':None,'uiAmountString':'ignored'}}


def packet(slot=11,*,wallet_before=1000,wallet_after=893,units_before=0,units_after=50,rent_before=0,rent_after=2,fee=5,failed=False):
    before=[0]*len(KEYS);after=before.copy();before[0]=wallet_before;after[0]=wallet_after
    before[1]=rent_before;after[1]=rent_after;before[2]=after[2]=2
    # Explicitly synthetic reserve balances conserve native supply exactly.
    reserve_delta=wallet_before-wallet_after+rent_before-rent_after-fee
    before[3]=10000;after[3]=10000+reserve_delta
    pre=[token(2,1000-units_before,KEYS[4])];post=[token(2,1000-units_after,KEYS[4])]
    if rent_before:pre.append(token(1,units_before))
    if rent_after:post.append(token(1,units_after))
    return {'slot':slot,'version':0,'transaction':[PUBLIC['transaction_base64'],'base64'],
        'meta':{'err':{'InstructionError':[1,'Custom']} if failed else None,'fee':fee,
            'preBalances':before,'postBalances':after,'preTokenBalances':pre,'postTokenBalances':post,
            'loadedAddresses':{'writable':KEYS[14:16],'readonly':KEYS[16:]},'innerInstructions':[]}}


def anchor(lamports=1000,slot=10):
    return {'version':'wallet_native_anchor_v1','wallet':WALLET,'genesis_hash':accounts.GENESIS,
        'observed_at':datetime.now(timezone.utc).isoformat(),'response':{'context':{'slot':slot},'value':[
            {'owner':'11111111111111111111111111111111','executable':False,'lamports':lamports,'space':0,'data':['','base64']}]}}


def intent(side='buy',amount='100',minimum='50'):
    return {'id':str(uuid.uuid4()),'release':str(uuid.uuid4()),'mint':MINT,'side':side,'amount':amount,'minimumOutput':minimum}


@pytest.mark.parametrize('version,ceiling,after,accepted',[('execution_intent_v2','101',893,True),
    ('execution_intent_v2','100',993,False),('execution_intent_v2','99',893,False),('execution_intent_v1','101',893,False)])
def test_observed_buy_uses_actual_cost_basis_with_positive_input_within_the_frozen_ceiling(version,ceiling,after,accepted):
    state,applied,_=ledger.apply(ledger.initial(WALLET,'1000'),receipts.normalize(packet(wallet_after=after)),
        receipt_id='labeled_cap',block_hash=BLOCK,transaction_index=0,
        intent=intent(amount=ceiling)|{'version':version,'limits':{'maximumTipLamports':'0'}})
    assert applied and state['positions'][MINT]['units']=='50'
    assert ('actual_buy_differs_from_intent' not in state['issues']) is accepted
    assert state['positions'][MINT]['basis_lamports']==str(1000-after-2)


def apply(state,p,identity='receipt-a',i=None):
    return ledger.apply(state,receipts.normalize(p),receipt_id=identity,block_hash=BLOCK,transaction_index=0,intent=i)


def proof(p,block=BLOCK,index=0):
    return {'slot':p['slot'],'block':{'blockhash':block,'previousBlockhash':OTHER_BLOCK,'parentSlot':p['slot']-1,
        'signatures':['different']*index+[PUBLIC['signature']]},'status_response':{'context':{'slot':p['slot']+10},'value':[
            {'slot':p['slot'],'confirmationStatus':'finalized','confirmations':None,'err':p['meta']['err']}]}}


def test_public_wire_and_raw_balances_are_independent_and_postings_balance():
    p=packet();r=receipts.normalize(p)
    assert r['signature']==PUBLIC['signature'] and r['wire_hash']==PUBLIC['wire_sha256']
    assert r['raw_result_hash']==hashlib.sha256(canonical(p)).hexdigest()
    assert r['wire_signature_verified'] and not r['metadata_signature_verified'] and not r['effects_authorized']
    assert r['issues']==[] and r['accounts'][0]['after']=='893'
    assert r['tokens'][0]['after']['amount']=='50'
    for asset in {row['asset'] for row in r['postings']}:
        assert sum(int(row['delta']) for row in r['postings'] if row['asset']==asset)==0
    modified=deepcopy(p);modified['meta']['postBalances'][0]-=1
    second=receipts.normalize(modified)
    assert second['wire_hash']==r['wire_hash'] and second['raw_result_hash']!=r['raw_result_hash']
    assert 'unexplained_native_supply_change' in second['issues']


@pytest.mark.parametrize('mutation',[
    lambda p:p.update(version=False),lambda p:p['meta'].pop('preTokenBalances'),
    lambda p:p['meta']['postTokenBalances'][0].pop('owner'),
    lambda p:p['meta']['postTokenBalances'][0]['uiTokenAmount'].update(amount='050'),
    lambda p:p['meta']['postBalances'].__setitem__(7,1),
    lambda p:p['meta']['loadedAddresses']['writable'].pop(),
    lambda p:p['meta'].update(innerInstructions=[{'index':0,'instructions':[]},{'index':0,'instructions':[]}]),
    lambda p:p['meta'].update(err=False),
    lambda p:p['meta'].update(fee=True),
])
def test_incomplete_noncanonical_or_contradictory_metadata_is_refused(mutation):
    p=packet();mutation(p)
    with pytest.raises(receipts.ReceiptError):receipts.normalize(p)


def test_signature_tampering_failed_fee_only_and_missing_trace():
    p=packet();wire=bytearray(base64.b64decode(PUBLIC['transaction_base64']));wire[1]^=1
    p['transaction'][0]=base64.b64encode(wire).decode()
    with pytest.raises(receipts.ReceiptError,match='invalid_signature'):receipts.normalize(p)
    p=packet(failed=True)
    with pytest.raises(receipts.ReceiptError,match='failed_effects'):receipts.normalize(p)
    p=packet(failed=True,wallet_after=995,units_after=0,rent_after=0)
    assert receipts.normalize(p)['failed']
    del p['meta']['innerInstructions']
    assert receipts.normalize(p)['issues']==['inner_instruction_trace_unavailable']


def test_partial_full_sell_basis_fees_rent_and_lifetime_pnl_with_exact_rollback():
    i=intent();s,ok,postings=apply(ledger.initial(WALLET,'1000'),packet(),i=i)
    assert ok and s['positions'][MINT]['basis_lamports']=='105'
    assert ledger.totals(s)['owned_native_lamports']=='895' and ledger.totals(s)['locked_account_lamports']=='2'
    assert s['wallet_lamports']=='893' and s['network_fees_lamports']=='5'
    partial=packet(12,wallet_before=893,wallet_after=958,units_before=50,units_after=30,rent_before=2,rent_after=2)
    t,ok,_=apply(s,partial,'receipt-b',intent('sell','20','70'))
    assert ok and t['positions'][MINT]['basis_lamports']=='63' and t['realized_pnl_lamports']=='23'
    with pytest.raises(ledger.LedgerError,match='reverse_order'):ledger.rollback(t,'receipt-a',BLOCK)
    undo,reversal=ledger.rollback(t,'receipt-b',BLOCK)
    assert undo['positions']==s['positions'] and undo['wallet_lamports']==s['wallet_lamports']
    actual=receipts.normalize(partial)['postings']
    assert reversal==[row|{'delta':str(-int(row['delta']))} for row in actual]
    assert undo['pending'].keys()==s['pending'].keys() and 'fork_reconciliation_required' in undo['issues']
    final=packet(13,wallet_before=958,wallet_after=1005,units_before=30,units_after=0,rent_before=2,rent_after=0)
    u,ok,_=apply(t,final,'receipt-c',intent('sell','30','50'))
    assert ok and u['positions'][MINT]['basis_lamports']=='0' and u['positions'][MINT]['units']=='0'
    assert u['realized_pnl_lamports']=='5' and u['network_fees_lamports']=='15'
    assert u['wallet_lamports']=='1005' and ledger.totals(u)['locked_account_lamports']=='0'
    assert not u['trading_authorized'] and not u['history_complete'] and u['reconciliation_required']
    with pytest.raises(ledger.LedgerError):ledger.finalize(u,'receipt-c',OTHER_BLOCK)
    assert 'receipt-c' not in ledger.finalize(u,'receipt-c',BLOCK)['pending']


def test_failed_fee_retained_untracked_prestate_and_order_refuse_without_erasing_originals():
    s,_,_=apply(ledger.initial(WALLET,'1000'),packet(),i=intent())
    failed=packet(12,wallet_before=893,wallet_after=888,units_before=50,units_after=50,rent_before=2,rent_after=2,failed=True)
    t,ok,_=apply(s,failed,'failed')
    assert ok and t['positions']==s['positions'] and t['realized_pnl_lamports']=='-5' and t['network_fees_lamports']=='10'
    mismatch,ok,rows=apply(ledger.initial(WALLET,'999'),packet())
    assert not ok and not rows and mismatch['wallet_lamports']=='999'
    mismatch,ok,_=apply(ledger.initial(WALLET,'893'),failed)
    assert not ok and 'untracked_owned_pre_account' in mismatch['issues']
    mismatch,ok,_=apply(s,packet())
    assert not ok and 'receipt_out_of_order' in mismatch['issues']


def test_unclassified_movements_preserve_actual_assets_and_never_become_external_profit_flows():
    s,ok,_=apply(ledger.initial(WALLET,'1000'),packet())
    assert ok and s['positions'][MINT]['units']=='50' and not s['positions'][MINT]['basis_known']
    assert s['deposits_lamports']=='0' and s['withdrawals_lamports']=='0'
    assert 'unclassified_wallet_movement' in s['issues'] and 'unclassified_token_basis' in s['issues']
    # A node error with token movement cannot be a fee-only failed transaction.
    p=packet();p['meta']['postTokenBalances'][0]['uiTokenAmount']['amount']='940'
    assert 'unreviewed_token_supply_or_withheld_change' in receipts.normalize(p)['issues']


def test_wrapped_backing_and_owned_rent_are_counted_once():
    s=ledger.initial(WALLET,'800')
    s['token_accounts'][KEYS[1]]={'mint':SOL,'owner':WALLET,'program':TOKEN,'decimals':9,'amount':'200','lamports':'202'}
    assert ledger.totals(s)=={'owned_native_lamports':'1002','wrapped_units':'200','locked_account_lamports':'2','tokens':{}}
    p=packet(wallet_before=800,wallet_after=997,units_before=200,units_after=0,rent_before=202,rent_after=0)
    p['meta']['preTokenBalances']=[token(1,200,mint=SOL)]
    p['meta']['postTokenBalances']=[]
    r=receipts.normalize(p)
    assert r['issues']==[] and any(row['account']=='wrapped_native_backing' for row in r['postings'])
    t,ok,_=ledger.apply(s,r,receipt_id='unwrap',block_hash=BLOCK,transaction_index=0)
    assert ok and t['wallet_lamports']=='997' and ledger.totals(t)['owned_native_lamports']=='997'
    assert t['deposits_lamports']=='0' and t['realized_pnl_lamports']=='-5'


def test_gross_equal_deposits_withdrawals_remain_flows_and_losses_are_not_reset():
    # Pure transition mechanics with explicitly supplied decoded transfer facts.
    # No claim these instructions are in the separate public signed wire.
    r=receipts.normalize(packet(wallet_after=995,units_after=0,rent_after=0))
    r['tokens']=[];r['instructions']=[]
    for source,target in ((KEYS[2],WALLET),(WALLET,KEYS[3])):
        r['instructions'].append({'program':'11111111111111111111111111111111','accounts':[source,target],
            'data_base64':base64.b64encode((2).to_bytes(4,'little')+(400).to_bytes(8,'little')).decode()})
    state=ledger.initial(WALLET,'1000');state['realized_pnl_lamports']='-90'
    result,ok,_=ledger.apply(state,r,receipt_id='flow',block_hash=BLOCK,transaction_index=0)
    assert ok and result['deposits_lamports']=='400' and result['withdrawals_lamports']=='400'
    assert result['realized_pnl_lamports']=='-95' and result['wallet_lamports']=='995'
    assert 'external_withdrawal_requires_operator_review' in result['issues']


def test_only_decoded_system_transfers_classify_external_flows():
    r={'failed':False,'inner_instruction_count':0,'tokens':[],'instructions':[]}
    def ix(a,b,n):return {'program':'11111111111111111111111111111111','accounts':[a,b],
        'data_base64':base64.b64encode((2).to_bytes(4,'little')+n.to_bytes(8,'little')).decode()}
    r['instructions']=[ix(KEYS[2],WALLET,400),ix(WALLET,KEYS[3],100)]
    assert ledger.classify_plain_flow(r,WALLET)==(400,100)
    r['instructions'][0]['program']=KEYS[4]
    assert ledger.classify_plain_flow(r,WALLET) is None


def test_originals_restart_duplicate_finality_fork_and_test_database_dump_restore(database,tmp_path):
    store=LedgerStore(database);a=anchor();store.create(WALLET,a,'a'*64)
    assert store.create(WALLET,a,'a'*64)['anchor']==a
    p=packet();rid=store.retain(WALLET,p,BLOCK,0);assert store.retain(WALLET,p,BLOCK,0)==rid
    event=uuid.uuid4();command={'kind':'apply','receipt_id':rid};first=store.append(WALLET,event,command)
    assert first['result']['applied'] and store.append(WALLET,event,command)['deduplicated']
    with pytest.raises(ledger.LedgerError,match='already_applied'):store.append(WALLET,uuid.uuid4(),command)
    altered=deepcopy(p);altered['meta']['postBalances'][0]-=1
    with pytest.raises(ledger.LedgerError,match='conflict'):store.retain(WALLET,altered,BLOCK,0)
    with pytest.raises(ledger.LedgerError,match='identity_reused'):store.append(WALLET,event,{'kind':'invalidate','reason':'restart'})
    with pytest.raises(ledger.LedgerError,match='permanent'):store.create(WALLET,anchor(1001),'a'*64)
    reverted=store.append(WALLET,uuid.uuid4(),{'kind':'rollback','receipt_id':rid})
    assert reverted['state']['wallet_lamports']=='1000' and reverted['state']['positions']=={}
    assert reverted['result']['postings']==[row|{'delta':str(-int(row['delta']))} for row in first['result']['postings']]
    # Same physical transaction may be observed on another block after a fork.
    rid2=store.retain(WALLET,p,OTHER_BLOCK,0);assert rid2!=rid
    store.append(WALLET,uuid.uuid4(),{'kind':'apply','receipt_id':rid2})
    f={'kind':'finalize','receipt_id':rid2,'proof':proof(p,OTHER_BLOCK)}
    finalized=store.append(WALLET,uuid.uuid4(),f)
    assert not finalized['state']['pending']
    with pytest.raises(ledger.LedgerError,match='reverse_order'):store.append(WALLET,uuid.uuid4(),{'kind':'rollback','receipt_id':rid2})
    store.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'restart'})
    before=store.inspect(WALLET);assert LedgerStore(database).inspect(WALLET)==before
    dump=tmp_path/'wallet.dump';done=subprocess.run(['pg_dump','-Fc','-f',str(dump),database],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(database,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',database,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    assert LedgerStore(database).inspect(WALLET)==before
    check_restore(database)
    assert store.append(WALLET,event,command)['deduplicated']


def check_restore(database):
    source=Path('deploy/restore-check.sh').read_text();start=source.index('  -- actual_wallet_ledger_restore_v1_begin')
    end=source.index('  -- actual_wallet_ledger_restore_v1_end',start)
    with psycopg.connect(database) as conn:conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')


def test_missing_history_refusals_are_durable_and_finality_requires_both_original_packets(database):
    store=LedgerStore(database);store.create(WALLET,anchor(),'a'*64)
    p=packet(wallet_before=999,wallet_after=892);rid=store.retain(WALLET,p,BLOCK,0)
    refused=store.append(WALLET,uuid.uuid4(),{'kind':'apply','receipt_id':rid})
    assert not refused['result']['applied'] and refused['state']['wallet_lamports']=='1000'
    assert 'wallet_pre_balance_does_not_reconcile' in LedgerStore(database).inspect(WALLET)['state']['issues']
    normalized=receipts.normalize(p);f=proof(p)
    finality(f,normalized,BLOCK,0)
    for mutate in (lambda f:f['status_response']['value'][0].update(confirmationStatus='confirmed'),
        lambda f:f['status_response']['value'][0].update(err={'unknown':'error'}),
        lambda f:f['block'].update(blockhash=OTHER_BLOCK),lambda f:f['block'].update(signatures=['different'])):
        changed=deepcopy(f);mutate(changed)
        with pytest.raises(ledger.LedgerError):finality(changed,normalized,BLOCK,0)
    check_restore(database)


def test_original_signed_intent_binding_uses_existing_journal_and_rejects_cross_wallet(database):
    identity=prepare(database,WALLET)
    with psycopg.connect(database,row_factory=dict_row) as conn:
        raw_signed(conn,identity,public_wire())
        e=conn.execute("SELECT id FROM execution_journal WHERE intent_id=%s AND payload->'command'->>'kind'='signed'",(identity,)).fetchone()
        original=LedgerStore.original_intent(conn,e['id'],WALLET,receipts.normalize(packet()))
        assert original['id']==identity and original['side']=='buy'
        with pytest.raises(ValueError):LedgerStore.original_intent(conn,e['id'],KEYS[3],receipts.normalize(packet()))
    store=LedgerStore(database);store.create(WALLET,anchor(),'a'*64)
    rid=store.retain(WALLET,packet(),BLOCK,0)
    result=store.append(WALLET,uuid.uuid4(),{'kind':'apply','receipt_id':rid})
    assert result['result']['applied'] and not result['state']['trading_authorized']
    with psycopg.connect(database) as conn:
        assert conn.execute('SELECT source_event_id FROM execution_wallet_event').fetchone()[0]==e['id']
    assert LedgerStore(database).inspect(WALLET)['state']==result['state']
    check_restore(database)


def test_sql_immutability_source_and_restore_guard_drift(database):
    store=LedgerStore(database);store.create(WALLET,anchor(),'a'*64)
    rid=store.retain(WALLET,packet(),BLOCK,0);event=store.append(WALLET,uuid.uuid4(),{'kind':'apply','receipt_id':rid})
    with psycopg.connect(database) as conn:
        for table in ('execution_wallet_book','execution_wallet_receipt','execution_wallet_event'):
            for sql in (f'DELETE FROM {table}',f'TRUNCATE {table} CASCADE',f'UPDATE {table} SET wallet=wallet'):
                with pytest.raises(psycopg.errors.RaiseException):
                    with conn.transaction():conn.execute(sql)
        conn.execute('ALTER TABLE execution_wallet_event DISABLE TRIGGER execution_wallet_event_guard')
        source=Path('deploy/restore-check.sh').read_text();start=source.index('  -- actual_wallet_ledger_restore_v1_begin');end=source.index('  -- actual_wallet_ledger_restore_v1_end',start)
        with pytest.raises(psycopg.errors.RaiseException,match='guards are missing'):
            with conn.transaction():conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        conn.rollback()
    assert store.inspect(WALLET)['head_hash']==event['head_hash']


def test_two_connections_serialize_same_receipt_and_retain_one_actual_effect(database):
    store=LedgerStore(database);store.create(WALLET,anchor(),'a'*64)
    rid=store.retain(WALLET,packet(),BLOCK,0);command={'kind':'apply','receipt_id':rid};event_id=uuid.uuid4()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(LedgerStore(database).append,WALLET,event_id,command) for _ in range(2)]
        results=[future.result() for future in futures]
    assert sorted(r['deduplicated'] for r in results)==[False,True]
    actual=store.inspect(WALLET)
    assert actual['sequence']==1 and actual['state']['wallet_lamports']=='893'
    assert actual['state']['network_fees_lamports']=='5'


def test_changed_raw_original_and_projected_bytes_are_rejected_even_with_same_chain_hash(database):
    store=LedgerStore(database);store.create(WALLET,anchor(),'a'*64)
    rid=store.retain(WALLET,packet(),BLOCK,0);store.append(WALLET,uuid.uuid4(),{'kind':'apply','receipt_id':rid})
    with psycopg.connect(database,row_factory=dict_row) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('ALTER TABLE execution_wallet_receipt DISABLE TRIGGER execution_wallet_receipt_permanent')
        conn.execute("UPDATE execution_wallet_receipt SET raw_result=jsonb_set(raw_result,'{meta,postBalances,0}','892'::jsonb)")
        with pytest.raises(ledger.LedgerError,match='original_receipt_changed'):
            store.load(conn,WALLET)
        conn.rollback()
    with psycopg.connect(database,row_factory=dict_row) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('ALTER TABLE execution_wallet_event DISABLE TRIGGER execution_wallet_event_permanent')
        conn.execute("UPDATE execution_wallet_event SET state=jsonb_set(state,'{wallet_lamports}','\"999999\"'::jsonb)")
        with pytest.raises(ledger.LedgerError,match='event_chain_changed'):store.load(conn,WALLET)
        conn.rollback()
    assert store.inspect(WALLET)['state']['wallet_lamports']=='893'


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_evaluator','peritus_collector','peritus_check','peritus_model'])
def test_current_roles_have_no_actual_wallet_evidence_or_authority(database,identity):
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
        for table in ('execution_wallet_book','execution_wallet_receipt','execution_wallet_event'):
            for sql in (f'SELECT * FROM {table}',f'INSERT INTO {table} DEFAULT VALUES',f'DELETE FROM {table}'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(sql)
        conn.rollback()
