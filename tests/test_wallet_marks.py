"""Original executable mark mechanics with synthetic RPC; never live authority."""
import uuid
import base64
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import subprocess
import time

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.execution import acceptance
from test_whole_execution import durable


async def marked_wallet(settings,monkeypatch,*,sender_tip_lamports=5000,bank_fault=None,unknown_clock=False):
    """Public signed bytes, synthetic metadata/RPC and owner-seeded release.

    Loaded addresses/effects deliberately describe a mechanical fixture, not
    that public transaction's real chain effects. No new signature is made.
    """
    from peritus.data.solana import SOL,TOKEN,TOKEN_2022
    from peritus.execution.instructions import associated
    from peritus.execution.wallet_ledger_store import LedgerStore
    from peritus.execution.wallet_risk_store import RiskStore
    from peritus.research.spec import ReplaySpec
    from test_revalidation import release_fixture
    from test_wallet_ledger import WALLET,KEYS,PUBLIC,MESSAGE,anchor,packet,BLOCK,proof
    from test_wallet_reconciliation import signed_intent,make_proof,risk_policy
    from test_account_evidence import wallet_token,envelope
    from test_jupiter_build import order
    settings,release_id=await release_fixture(settings,monkeypatch)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        release=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(release_id,)).fetchone()
    manifest=release['manifest'];spec=ReplaySpec.model_validate(manifest['configuration'])
    request=order('sell').model_copy(update={'wallet':WALLET,'sender_tip_lamports':sender_tip_lamports});mint=request.mint;ata=associated(WALLET,mint,TOKEN_2022)
    wsol=associated(WALLET,SOL,TOKEN);wsol_rent=2039280
    cash=1000000000;wallet=LedgerStore(settings.database_dsn);wallet.create(WALLET,anchor(cash),manifest['source_hash'])
    signed_intent(settings.database_dsn,release_id,mint=mint,minimum='50000')
    raw=packet(wallet_before=cash,wallet_after=cash-107,units_after=50000)
    raw['blockTime']=int(datetime.now(timezone.utc).timestamp())-60
    if unknown_clock:raw['blockTime']=None if unknown_clock is True else unknown_clock
    index=len(MESSAGE.account_keys);raw['meta']['loadedAddresses']['writable'][0]=ata
    raw['meta']['postBalances'][1]=wsol_rent;raw['meta']['postBalances'][index]=2
    raw['meta']['postBalances'][0]-=wsol_rent
    for side,amount in (('preTokenBalances',1000000),('postTokenBalances',950000)):
        for row in raw['meta'][side]:
            row['mint']=mint;row['programId']=TOKEN_2022
            if row['accountIndex']==2:row['uiTokenAmount']['amount']=str(amount)
            else:row['accountIndex']=index
    raw['meta']['postTokenBalances'].append({'accountIndex':1,'mint':SOL,'owner':WALLET,'programId':TOKEN,
        'uiTokenAmount':{'amount':'0','decimals':9,'uiAmount':None,'uiAmountString':'ignored'}})
    rid=wallet.retain(WALLET,raw,BLOCK,0)
    applied=wallet.append(WALLET,uuid.uuid4(),{'kind':'apply','receipt_id':rid})
    assert applied['result']['applied'] and not applied['state']['issues'],applied
    wallet.append(WALLET,uuid.uuid4(),{'kind':'finalize','receipt_id':rid,'proof':proof(raw)})
    facts={'source_hash':manifest['source_hash'],'spec':spec,'run_id':uuid.UUID(manifest['source_artifact']['run_id']),
        'variant_id':uuid.UUID(manifest['variant_id'])}
    settings,review,final,code,technical,calls=await durable(settings,method='sell',request=request,facts=facts,quoted_output=95000,
        bank_slot=1000,
        network_fee_lamports=47000 if bank_fault=='fee_budget' else 44000,
        wallet_native_lamports=cash-107-wsol_rent+(1 if bank_fault=='native' else 0),
        wallet_base_units=50001 if bank_fault=='units' else 50000,
        wallet_quote_units=1 if bank_fault=='quote_units' else 0,wallet_base_lamports=3 if bank_fault=='rent' else 2)
    p=make_proof(slot=1001 if bank_fault=='old_bank' else 20);native=p['core']['response']['value'][0];native['lamports']=cash-107-wsol_rent
    token=wallet_token(mint,WALLET,50000,program=TOKEN_2022);token['lamports']=2
    mint_bytes=bytearray(82);mint_bytes[36:44]=(1000000).to_bytes(8,'little');mint_bytes[44]=6;mint_bytes[45]=1
    wrapped=wallet_token(SOL,WALLET,0,native=True)
    sol_bytes=bytearray(82);sol_bytes[36:44]=(10**12).to_bytes(8,'little');sol_bytes[44]=9;sol_bytes[45]=1
    bank={WALLET:native,ata:token,mint:envelope(mint_bytes,TOKEN_2022),wsol:wrapped,SOL:envelope(sol_bytes,TOKEN)}
    p['before'][TOKEN_2022]['value']=[{'pubkey':ata,'account':deepcopy(token)}]
    p['after'][TOKEN_2022]['value']=[{'pubkey':ata,'account':deepcopy(token)}]
    p['before'][TOKEN]['value']=[{'pubkey':wsol,'account':deepcopy(wrapped)}]
    p['after'][TOKEN]['value']=[{'pubkey':wsol,'account':deepcopy(wrapped)}]
    p['core']['keys']=sorted(bank);p['core']['response']['value']=[bank[k] for k in p['core']['keys']]
    row={'signature':PUBLIC['signature'],'slot':11,'err':None,'confirmationStatus':'finalized','blockTime':None,'memo':None}
    p['history']={key:[{'before':None,'rows':[deepcopy(row)]},{'before':PUBLIC['signature'],'rows':[]}] for key in (WALLET,ata,wsol)}
    done=wallet.reconcile(WALLET,uuid.uuid4(),p)
    assert done['result']['reconciliation']['complete'],done
    risk=RiskStore(settings.database_dsn);risk.create(WALLET,risk_policy(),manifest['source_hash'])
    return settings,wallet,risk,done,technical,review,mint


@pytest.mark.asyncio
async def test_new_executable_mark_requires_sender_tip_while_zero_tip_diagnostics_remain_readable(settings,monkeypatch):
    settings,wallet,risk,done,technical,review,mint=await marked_wallet(settings,monkeypatch,sender_tip_lamports=0)
    from test_wallet_ledger import WALLET
    with pytest.raises(ValueError,match='risk_original_sender_tip_required'):
        risk.record_wallet(WALLET,uuid.uuid4(),done['event_id'],marks={mint:technical['final_id']})


@pytest.mark.asyncio
@pytest.mark.parametrize('fault,reason',[('native','wallet_prebalance'),('units','owned_token_prestate'),
    ('quote_units','owned_token_prestate'),('rent','owned_account_prestate'),('old_bank','bank_precedes_wallet'),('fee_budget','released_fee_budget')])
async def test_v2_mark_rejects_other_wallet_banks_while_original_v1_reader_stays_exact(settings,monkeypatch,fault,reason):
    from test_wallet_ledger import WALLET
    settings,wallet,risk,done,technical,review,mint=await marked_wallet(settings,monkeypatch,bank_fault=fault)
    with pytest.raises(ValueError,match=reason):risk.record_wallet(WALLET,uuid.uuid4(),done['event_id'],marks={mint:technical['final_id']})
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        legacy=risk.wallet_observation(conn,WALLET,uuid.UUID(done['event_id']),None,[],marks={mint:technical['final_id']},
            at=technical['created_at'],contract='execution_risk_observation_v1')
        assert legacy['version']=='execution_risk_observation_v1' and legacy['holdings'][0]['units']=='50000'
    assert risk.inspect(WALLET)['state']['observation'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize('opening',[True,'unknown',-1,2**52])
async def test_unknown_opening_clock_uses_first_complete_bank_as_stable_immediate_protection_deadline(settings,monkeypatch,opening):
    from test_wallet_ledger import WALLET
    from peritus.execution import accounts,wallet_risk
    settings,wallet,risk,done,technical,review,mint=await marked_wallet(settings,monkeypatch,unknown_clock=opening)
    first=risk.record_wallet(WALLET,uuid.uuid4(),done['event_id'])['state']['observation']
    h=first['holdings'][0];assert accounts.stamp(h['exit_due_at'])==accounts.stamp(first['observed_at'])
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        e=conn.execute('SELECT command FROM execution_wallet_event WHERE id=%s',(done['event_id'],)).fetchone()
        proof=json.loads(e['command']['canonical_proof'])
    proof['from_slot']=proof['core']['response']['context']['slot'];at=datetime.now(timezone.utc)
    proof['history']={address:pages[:1] for address,pages in proof['history'].items()}
    slot=proof['from_slot']+2
    for value in proof['before'].values():value['context']['slot']=slot-1
    for value in proof['after'].values():value['context']['slot']=slot+1
    proof['core']['response']['context']['slot']=slot
    from solders.pubkey import Pubkey
    proof['core']['block'].update(parentSlot=slot-1,previousBlockhash=proof['core']['block']['blockhash'],blockhash=str(Pubkey.new_unique()))
    proof['started_at']=at.isoformat();proof['observed_at']=at.isoformat();proof['core']['block']['blockTime']=int(at.timestamp())
    newer=wallet.reconcile(WALLET,uuid.uuid4(),proof)
    assert newer['result']['reconciliation']['complete']
    second=risk.record_wallet(WALLET,uuid.uuid4(),newer['event_id'])['state']['observation']
    assert second['holdings'][0]['exit_due_at']==h['exit_due_at']
    assert second['holdings'][0]['recovery_lamports']=='0'
    state=risk.inspect(WALLET)['state'];manifest=risk.inspect(WALLET)['manifest']
    new_mint=str(Pubkey.new_unique());now=datetime.now(timezone.utc)
    target={'wallet':WALLET,'decision_at':now.isoformat(),'expires_at':(now+timedelta(seconds=60)).isoformat(),
        'nav_lamports':str(wallet_risk.valuation(state,wallet_risk.policy(manifest['policy']),now)['nav_lamports']),
        'ranked':[{'mint':new_mint,'score':'1'}]}
    target['id']=accounts.digest(target)
    buy={'side':'buy','mint':new_mint,'intent_id':str(uuid.uuid4()),'target':target,'cash_lamports':'10','token_units':'0',
        'quote_at':now.isoformat(),'impact_bps':0,'deterioration_bps':0,'slippage_bps':100}
    assert 'position_exit_due' in wallet_risk.assess(manifest,state,buy,now)['reasons']


@pytest.mark.asyncio
async def test_owner_seeded_legacy_v1_observation_replays_but_new_legacy_writes_are_refused(settings,monkeypatch):
    """Compatibility mechanics under current source review, not upgrade authority.

    Only the isolated fixture owner bypasses the prospective source trigger to
    represent already-stored v1 history. Runtime writers cannot request that.
    """
    from test_wallet_ledger import WALLET
    from peritus.execution import wallet_risk,accounts
    from peritus.research.files import canonical
    settings,wallet,risk,done,technical,review,mint=await marked_wallet(settings,monkeypatch)
    with risk.transaction(WALLET) as conn:
        root,state=risk.load(conn,WALLET);pending=[]
        for r in conn.execute('SELECT * FROM execution_intent WHERE wallet=%s',(WALLET,)):
            i=r['intent'];pending.append(wallet_risk.Pending(intent_id=r['id'],mint=i['mint'],side=i['side'],
                cash_lamports=i['reservedLamports'],token_units=i['reservedTokenUnits'],journal_head_hash=r['head_hash']))
        at=conn.execute('SELECT clock_timestamp() AS at').fetchone()['at'].astimezone(timezone.utc)
        legacy=risk.wallet_observation(conn,WALLET,uuid.UUID(done['event_id']),None,pending,
            marks={mint:technical['final_id']},at=at,contract='execution_risk_observation_v1')
        command={'kind':'observe','observation':legacy}
        with pytest.raises(ValueError,match='observation_v2_required'):risk.write(conn,root,state,uuid.uuid4(),command)
        projected=wallet_risk.transition(root['manifest'],state,command,at)
        body={'id':str(uuid.uuid4()),'wallet':WALLET,'sequence':1,'previous_hash':root['head_hash'],'at':at.isoformat(),
            'command':command,'state':projected,'source_event_id':None,'attempt_id':None,'operator_authorized':False}
        sql='''INSERT INTO execution_risk_event(id,wallet,sequence,previous_hash,at,command,state,source_event_id,
            attempt_id,operator_authorized,canonical_event,event_hash) VALUES(%s,%s,%s,%s,%s,%s,%s,NULL,NULL,false,%s,%s)'''
        args=(body['id'],WALLET,1,root['head_hash'],at,Jsonb(command),Jsonb(projected),canonical(body).decode(),accounts.digest(body))
        with pytest.raises(psycopg.errors.RaiseException,match='computed wallet source'):
            with conn.transaction():conn.execute(sql,args)
        conn.execute('ALTER TABLE execution_risk_event DISABLE TRIGGER execution_risk_wallet_source_guard')
        conn.execute(sql,args)
        conn.execute('ALTER TABLE execution_risk_event ENABLE TRIGGER execution_risk_wallet_source_guard')
    assert risk.inspect(WALLET)['state']==projected
    assert projected['observation']['version']=='execution_risk_observation_v1'
    with pytest.raises(ValueError,match='observation_v2_required'):
        risk.assess(WALLET,pending[0].intent_id,None,{})


@pytest.mark.asyncio
async def test_sync_wallet_transaction_recomputes_the_same_full_original_as_async_observer(settings):
    settings,review,final,code,original,calls=await durable(settings)
    at=original['created_at'];identity=uuid.UUID(final['id']);count=len(calls)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute("SET LOCAL TIME ZONE 'Asia/Shanghai'")
        assert acceptance.original_at(conn,identity,at)==original
        assert acceptance.original_at(conn,identity,at,current=True)==original
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:assert await acceptance.historical(conn,identity,at)==original
    assert len(calls)==count


@pytest.mark.asyncio
async def test_current_admission_waiting_on_source_lock_cannot_use_a_clock_before_owner_pause(settings):
    settings,review,final,code,original,calls=await durable(settings)
    def waiting():
        with psycopg.connect(settings.database_dsn,row_factory=dict_row,
            options='-c application_name=peritus_mark_current_wait -c statement_timeout=3000') as conn:
            return acceptance.original_at(conn,uuid.UUID(final['id']),original['created_at'],current=True)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as owner,ThreadPoolExecutor(max_workers=1) as executor:
        assert owner.info.dbname=='peritus_test'
        owner.execute('SELECT pg_advisory_xact_lock(71933542,hashtext(%s))',(review.source_hash,))
        future=executor.submit(waiting);deadline=time.monotonic()+2
        while True:
            # PostgreSQL caches pg_stat_activity within this owner transaction;
            # refresh it so an earlier lookup cannot hide the new reader backend.
            owner.execute('SELECT pg_stat_clear_snapshot()')
            if owner.execute('''SELECT EXISTS(SELECT FROM pg_locks l JOIN pg_stat_activity a ON a.pid=l.pid
                WHERE a.datname='peritus_test' AND a.application_name='peritus_mark_current_wait'
                  AND l.classid=71933542 AND NOT l.granted) AS waiting''').fetchone()['waiting']:break
            if future.done():raise AssertionError('Current reader ended before its expected source fence')
            assert time.monotonic()<deadline,'Expected the current reader to wait on the held original source fence'
            time.sleep(.01)
        pause=review.model_copy(update={'admission':'paused','reviewed_at':datetime.now(timezone.utc)}).model_dump(mode='json')
        from peritus.research.files import canonical
        owner.execute('''INSERT INTO execution_semantics_review(hash,source_hash,verifier_hash,review,canonical_review)
            VALUES(%s,%s,%s,%s,%s)''',(acceptance.accounts.digest(pause),review.source_hash,review.verifier_hash,Jsonb(pause),canonical(pause).decode()))
        owner.commit()
        assert future.result(timeout=3) is None
        assert acceptance.original_at(owner,uuid.UUID(final['id']),original['created_at'])==original


@pytest.mark.asyncio
async def test_full_sell_original_custody_wallet_source_and_risk_journal_produce_one_conservative_mark(settings,monkeypatch,tmp_path):
    settings,wallet,risk,done,technical,review,mint=await marked_wallet(settings,monkeypatch)
    identity=uuid.uuid4();marks={mint:technical['final_id']};w=done['state']['wallet']
    got=risk.record_wallet(w,identity,done['event_id'],marks=marks)
    o=got['state']['observation'];h=o['holdings'][0]
    assert h['units']=='50000' and h['retained_basis_lamports']=='107'
    assert int(h['recovery_lamports'])==94050-50000-471
    assert o['mark_final_ids']==marks and o['ledger_head_hash']==done['head_hash']
    assert not got['state']['signing_authorized'] and not got['state']['trading_authorized']
    assert risk.record_wallet(w,identity,done['event_id'],marks=marks)==got|{'deduplicated':True}
    assert risk.inspect(w)['state']==got['state']
    with pytest.raises(ValueError,match='identity_reused'):risk.record_wallet(w,identity,done['event_id'])
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        old=conn.execute('SELECT * FROM execution_risk_event WHERE id=%s',(identity,)).fetchone();body=risk.body(old)
        body.update(id=str(uuid.uuid4()),sequence=old['sequence']+1,previous_hash=old['event_hash'],at=datetime.now(timezone.utc).isoformat())
        body['command']=deepcopy(body['command']);forged=body['command']['observation']
        forged['external_deposit_lamports']='0';forged['flow_evidence_hash']=None
        forged['holdings'][0]['recovery_lamports']=str(int(h['recovery_lamports'])+1)
        body['state']=deepcopy(old['state']);body['state'].update(last_at=body['at'],observation=forged)
        from peritus.research.files import canonical
        with pytest.raises(psycopg.errors.RaiseException,match='conservative cost'):
            with conn.transaction():
                conn.execute('''INSERT INTO execution_risk_event(id,wallet,sequence,previous_hash,at,command,state,
                    source_event_id,attempt_id,operator_authorized,canonical_event,event_hash) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                    (body['id'],w,body['sequence'],body['previous_hash'],body['at'],Jsonb(body['command']),Jsonb(body['state']),None,None,False,
                     canonical(body).decode(),acceptance.accounts.digest(body)))
    # Pause denies new marks; immutable prior marks replay at their own clock.
    acceptance.approve(settings.database_dsn,review.model_copy(update={'admission':'paused','reviewed_at':datetime.now(timezone.utc)}).model_dump(mode='json'))
    with pytest.raises(ValueError,match='current_sell_receipt'):risk.record_wallet(w,uuid.uuid4(),done['event_id'],marks=marks)
    assert risk.inspect(w)['state']==got['state']
    dump=tmp_path/'wallet-marks.dump'
    result=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert result.returncode==0,result.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    result=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert result.returncode==0,result.stderr.decode()
    assert risk.record_wallet(w,identity,done['event_id'],marks=marks)==got|{'deduplicated':True}
    assert risk.inspect(w)['state']==got['state']
    source=Path('deploy/restore-check.sh').read_text();start=source.index('  -- original_wallet_marks_restore_v1_begin');end=source.index('  -- original_wallet_marks_restore_v1_end',start)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        start2=source.index('  -- original_held_bank_marks_restore_v2_begin');end2=source.index('  -- original_held_bank_marks_restore_v2_end',start2)
        conn.execute('DO $$ BEGIN\n'+source[start2:end2]+'END $$;')
        conn.execute('ALTER TABLE execution_risk_event DISABLE TRIGGER execution_risk_wallet_source_guard')
        with pytest.raises(psycopg.errors.RaiseException,match='guards missing'):
            with conn.transaction():conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        conn.rollback()


@pytest.mark.asyncio
async def test_original_mark_refuses_missing_custody_cash_wrong_quantity_and_guard_drift(settings,monkeypatch):
    from peritus.execution import wallet_marks,wallet_risk
    settings,wallet,risk,done,technical,review,mint=await marked_wallet(settings,monkeypatch)
    w=done['state']['wallet'];at=datetime.now(timezone.utc)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        event=conn.execute('SELECT * FROM execution_wallet_event WHERE id=%s',(done['event_id'],)).fetchone()
        plain=risk.wallet_observation(conn,w,uuid.UUID(done['event_id']),None,[])
        h=wallet_risk.Holding.model_validate_json(json.dumps(plain['holdings'][0]));pos=event['state']['positions'][mint]
        missing=deepcopy(event);missing['state']['reconciled']['account_facts']={}
        with pytest.raises(ValueError,match='input_custody'):wallet_marks.derive(conn,w,pos,h,missing,technical['final_id'],at,current=True)
        low=deepcopy(event);low['state']['wallet_lamports']='0'
        with pytest.raises(ValueError,match='native_cash'):wallet_marks.derive(conn,w,pos,h,low,technical['final_id'],at,current=True)
        other=h.model_copy(update={'units':'49999'})
        with pytest.raises(ValueError,match='full_position'):wallet_marks.derive(conn,w,pos,other,event,technical['final_id'],at,current=True)
        from peritus.data.solana import SOL
        partial=deepcopy(event)
        partial['state']['reconciled']['account_facts']={k:v for k,v in partial['state']['reconciled']['account_facts'].items() if v['mint']!=SOL}
        with pytest.raises(ValueError,match='account_custody'):wallet_marks.derive(conn,w,pos,h,partial,technical['final_id'],at,current=True)
        with pytest.raises(ValueError,match='current_sell_receipt'):wallet_marks.derive(conn,w,pos,h,event,uuid.uuid4(),at,current=True)
        assert conn.info.dbname=='peritus_test';conn.execute('ALTER TABLE execution_risk_event DISABLE TRIGGER execution_risk_wallet_source_guard')
        with pytest.raises(ValueError,match='guards_missing'):wallet_marks.derive(conn,w,pos,h,event,technical['final_id'],at,current=True)
        conn.rollback()


def test_mark_refresh_keeps_wallet_clock_and_expiry_zeroes_recovery_with_basis_retained():
    from peritus.execution import wallet_risk
    from test_wallet_risk import NOW,obs,holding,manifest,ready
    first=obs(holdings=[holding()],deposit='1000');first['wallet_event_id']=str(uuid.uuid4())
    state=ready(observation=first);new=deepcopy(first);new['external_deposit_lamports']='0';new['flow_evidence_hash']=None
    mint=new['holdings'][0]['mint'];new['mark_final_ids']={mint:str(uuid.uuid4())}
    new['holdings'][0].update(mark_available_at=(NOW+timedelta(seconds=1)).isoformat(),mark_valid_until=(NOW+timedelta(seconds=4)).isoformat(),recovery_lamports='90')
    state=wallet_risk.transition(manifest(),state,{'kind':'observe','observation':new},NOW+timedelta(seconds=1))
    assert state['observation']['observed_at']==first['observed_at']
    value=wallet_risk.valuation(state,wallet_risk.policy(manifest()['policy']),NOW+timedelta(seconds=4))
    assert value['nav_lamports']==1000 and value['held_and_pending_lamports']==100 and value['unavailable_mints']==[mint]
    later=deepcopy(new);later['mark_final_ids'][mint]=str(uuid.uuid4())
    with pytest.raises(ValueError,match='freshness'):wallet_risk.transition(manifest(),state,{'kind':'observe','observation':later},NOW+timedelta(seconds=6))


def test_bound_wallet_advance_denies_risk_without_relabeling_the_old_observation(database):
    from peritus.execution.wallet_risk_store import RiskStore,digest
    from test_wallet_ledger import WALLET
    from test_wallet_reconciliation import prepared,make_proof,risk_policy
    from test_wallet_risk import order_fixture,target,MINTS
    wallet=prepared(database);done=wallet.reconcile(WALLET,uuid.uuid4(),make_proof())
    risk=RiskStore(database);risk.create(WALLET,risk_policy(),'a'*64)
    t=target(datetime.now(timezone.utc),wallet=WALLET,mints=MINTS[:1])
    tx=order_fixture(database,wallet=WALLET,target_id=t['id'],risk_hash=digest(risk_policy()))
    observed=risk.record_wallet(WALLET,uuid.uuid4(),done['event_id'])
    quote={'quote_at':datetime.now(timezone.utc).isoformat(),'impact_bps':50,'deterioration_bps':100,'slippage_bps':100}
    assert risk.assess(WALLET,tx['id'],t,quote)['numerically_admissible']
    wallet.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'restart'})
    result=risk.assess(WALLET,tx['id'],t,quote)
    assert not result['numerically_admissible'] and not result['wallet_ledger_current']
    assert 'current_original_wallet_ledger_required' in result['reasons']
    assert risk.inspect(WALLET)['state']['observation']==observed['state']['observation']
