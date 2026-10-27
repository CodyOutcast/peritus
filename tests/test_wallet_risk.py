"""Labeled risk mechanics only: no chain observation, key, signature or send."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import subprocess
import time
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest
from solders.pubkey import Pubkey

from peritus.engine import risk as mathrisk
from peritus.execution import wallet_risk as risk
from peritus.execution.wallet_risk_store import RiskStore,digest
from test_execution_journal import node_runtime,node_env
from test_capture_boundary import ROLE,install_grants

NOW=datetime(2026,10,23,tzinfo=timezone.utc)
WALLET=str(Pubkey.new_unique());MINTS=sorted(str(Pubkey.new_unique()) for _ in range(5))


def policy(**changes):
    return risk.Policy(**({'top_n':3,'minimum_cash_lamports':'10','maximum_operation_lamports':'10000'}|changes)).model_dump(mode='json')


def manifest(**changes):return {'wallet':WALLET,'policy':policy(**changes),'created_at':NOW.isoformat()}


def obs(at=NOW,*,wallet=WALLET,cash='1000',holdings=None,pending=None,deposit='0',withdrawal='0',complete=True):
    return risk.Observation(wallet=wallet,observed_at=at,slot=10+int((at-NOW).total_seconds()),snapshot_hash=digest([at.isoformat(),cash]),
        ledger_head_hash='b'*64,complete=complete,cash_lamports=cash,holdings=[risk.Holding.model_validate_json(json.dumps(h)) if isinstance(h,dict) else h for h in (holdings or [])],pending=pending or [],
        external_deposit_lamports=deposit,external_withdrawal_lamports=withdrawal,
        flow_evidence_hash='c'*64 if deposit!='0' or withdrawal!='0' else None).model_dump(mode='json')


def holding(at=NOW,*,mint=MINTS[0],basis='100',recovery='100',units='100',valid_seconds=5,known=True):
    return risk.Holding(mint=mint,units=units,retained_basis_lamports=basis,recovery_lamports=recovery,
        mark_available_at=at if recovery is not None else None,mark_valid_until=at+timedelta(seconds=valid_seconds) if recovery is not None else None,
        exit_due_at=at+timedelta(minutes=5),controls_known=known).model_dump(mode='json')


def ready(m=None,observation=None):
    m=m or manifest();o=observation or obs(deposit='1000')
    return risk.transition(m,risk.initial(NOW),{'kind':'observe','observation':o},NOW)


def target(at=NOW,wallet=WALLET,nav='1000',mints=MINTS[:3]):
    t={'wallet':wallet,'decision_at':at.isoformat(),'expires_at':(at+timedelta(minutes=5)).isoformat(),
        'nav_lamports':nav,'ranked':[{'mint':m,'score':str(len(mints)-n)} for n,m in enumerate(mints)]}
    return {'id':digest(t),**t}


def request(at=NOW,**changes):
    return {'side':'buy','mint':MINTS[0],'intent_id':str(uuid.uuid4()),'target':target(at),'cash_lamports':'100',
        'token_units':'0','quote_at':at.isoformat(),'impact_bps':50,'deterioration_bps':100,'slippage_bps':100,**changes}


def test_shared_risk_exact_units_retained_basis_and_display_never_decide_threshold():
    assert mathrisk.allocation_used([(120,0),(80,100)],30)==250
    assert mathrisk.allocation_limit(1001,2000)==200
    for value in (True,-1,1.5):
        with pytest.raises(ValueError):mathrisk.allocation_limit(value,2000)
    with pytest.raises(ValueError):mathrisk.allocation_limit(1000,2001)
    below=mathrisk.drawdown(6000,9999,0,9999,4000)
    assert below.displayed_bps==4000 and not below.breached
    assert mathrisk.drawdown(6000,10000,0,10000,4000).breached


@pytest.mark.parametrize('offset,latched',[(-1,False),(0,True),(1,True)])
def test_exact_wallet_drawdown_latches_and_survives_deposits_restart_and_release_epoch(offset,latched):
    peak=10000+offset;m=manifest()
    state=ready(m,obs(cash='6000',holdings=[holding(recovery=str(peak-6000))],deposit='6000'))
    stale=holding(at=NOW+timedelta(seconds=1),recovery='0');stale.update(mark_available_at=None,mark_valid_until=None)
    state=risk.transition(m,state,{'kind':'observe','observation':obs(NOW+timedelta(seconds=1),cash='6000',holdings=[stale])},NOW+timedelta(seconds=1))
    assert ('drawdown' in state['latched_reasons']) is latched
    deposited=risk.transition(m,state,{'kind':'observe','observation':obs(NOW+timedelta(seconds=2),cash='16000',holdings=[stale],deposit='10000')},NOW+timedelta(seconds=2))
    assert ('drawdown' in deposited['latched_reasons']) is latched
    restarted=risk.transition(m,deposited,{'kind':'invalidate','reason':'restart','evidence_hash':'d'*64},NOW+timedelta(seconds=2))
    assert restarted['reconciliation_required'] and restarted['latched_reasons']==deposited['latched_reasons']


def test_rank_budget_is_total_retains_failed_basis_and_does_not_redistribute_skipped_allocations():
    m=manifest();state=ready(m,obs(cash='980',holdings=[holding(basis='100',recovery='20')],deposit='1000'))
    got=risk.assess(m,state,request(mint=MINTS[2],cash_lamports='33'),NOW)
    assert got['numerically_admissible'] and got['maximum_reservation_lamports']=='33'
    assert not risk.assess(m,state,request(mint=MINTS[2],cash_lamports='34'),NOW)['numerically_admissible']
    state=ready(m,obs(cash='980',holdings=[holding(basis='210',recovery='20')],deposit='1000'))
    denied=risk.assess(m,state,request(mint=MINTS[1],cash_lamports='1'),NOW)
    assert 'aggregate_rank_allocation' in denied['reasons'] and denied['maximum_reservation_lamports']=='0'
    assert denied['signing_authorized'] is False and denied['trading_authorized'] is False


def test_pending_cash_slot_and_same_intent_readmission_cannot_double_reserve_or_borrow():
    m=manifest();iid=uuid.uuid4()
    p=risk.Pending(intent_id=iid,mint=MINTS[0],side='buy',cash_lamports='100',token_units='0',journal_head_hash='a'*64)
    state=ready(m,obs(pending=[p]))
    same=risk.assess(m,state,request(intent_id=str(iid)),NOW);assert same['numerically_admissible']
    other=risk.assess(m,state,request(mint=MINTS[1],cash_lamports='66'),NOW)
    assert 'wallet_transaction_unresolved' in other['reasons']
    small=ready(m,obs(cash='109',deposit='109'))
    assert 'aggregate_rank_allocation' in risk.assess(m,small,request(),NOW)['reasons']


def test_unknown_controls_marks_and_stale_observations_block_entries_but_do_not_suppress_known_unit_exit_protection():
    m=manifest();state=ready(m,obs(cash='600',holdings=[holding(basis='400',recovery='400',valid_seconds=1)],deposit='600'))
    at=NOW+timedelta(seconds=2)
    state=risk.transition(m,state,{'kind':'valuation'},at)
    assert 'drawdown' in state['latched_reasons']
    denied=risk.assess(m,state,request(at,mint=MINTS[1]),at)
    assert 'risk_stop_latched' in denied['reasons'] and 'current_marks_and_controls_required' in denied['reasons']
    exit_request=request(at,side='sell',mint=MINTS[0],target=None,token_units='100',cash_lamports='10',slippage_bps=300)
    assert risk.assess(m,state,exit_request,at)['numerically_admissible']
    for changes,reason in [({'token_units':'101'},'known_unreserved_inventory_required'),({'slippage_bps':301},'exit_slippage')]:
        assert reason in risk.assess(m,state,exit_request|changes,at)['reasons']
    later=at+timedelta(seconds=4)
    assert 'wallet_observation_stale' in risk.assess(m,state,exit_request|{'quote_at':later.isoformat()},later)['reasons']
    invalid=risk.transition(m,state,{'kind':'invalidate','reason':'database_loss','evidence_hash':'e'*64},at)
    assert 'wallet_reconciliation_required' in risk.assess(m,invalid,exit_request,at)['reasons']


def test_quote_limits_rank_hash_and_cash_flows_are_exact_and_causal():
    m=manifest();state=ready(m)
    for change,reason in [({'impact_bps':51},'entry_impact'),({'deterioration_bps':101},'entry_slippage_or_deterioration'),
        ({'quote_at':(NOW-timedelta(seconds=6)).isoformat()},'quote_stale')]:
        assert reason in risk.assess(m,state,request(**change),NOW)['reasons']
    forged=target();forged['ranked'][0]['score']='1000'
    with pytest.raises(risk.RiskError,match='target_hash'):risk.assess(m,state,request(target=forged),NOW)
    huge=target();huge['ranked'][0]['score']='1e1000000000';huge['id']=digest({k:v for k,v in huge.items() if k!='id'})
    with pytest.raises(ValueError):risk.assess(m,state,request(target=huge),NOW)
    unknown=ready(m,obs(cash='900',holdings=[holding(known=False)],deposit='1000'))
    assert 'current_marks_and_controls_required' in risk.assess(m,unknown,request(mint=MINTS[1],cash_lamports='1'),NOW)['reasons']
    at=NOW+timedelta(seconds=1)
    with pytest.raises(risk.RiskError,match='withdrawal_reserved_cash'):
        risk.transition(m,state,{'kind':'observe','observation':obs(at,cash='0',withdrawal='1001')},at)
    before=state['adjusted_peak_lamports']
    after=risk.transition(m,state,{'kind':'observe','observation':obs(at,cash='1100',deposit='100')},at)
    assert int(after['adjusted_peak_lamports'])==int(before)+100
    changed=obs();changed['holdings']=[holding(at=NOW+timedelta(seconds=1))]
    with pytest.raises(ValueError,match='future_mark'):risk.observation(changed)


def test_failure_latches_require_three_consecutive_or_strictly_more_than_five_of_fifty_and_expiry_is_not_success():
    m=manifest();state=ready(m)
    for n,outcome in enumerate(['failed','expired_unlanded','failed','failed']):
        key=digest(n);state=risk.transition(m,state,{'kind':'submitted','attempt_id':key,'evidence_hash':'a'*64},NOW)
        state=risk.transition(m,state,{'kind':'outcome','attempt_id':key,'evidence_hash':'b'*64,'outcome':outcome},NOW)
    assert 'three_consecutive_chain_failures' in state['latched_reasons']
    for failures in (5,6):
        state=ready(m)
        indices={0,10,20,30,40}|({45} if failures==6 else set())
        for n in range(50):
            key=digest(n);state=risk.transition(m,state,{'kind':'submitted','attempt_id':key,'evidence_hash':'a'*64},NOW)
            state=risk.transition(m,state,{'kind':'outcome','attempt_id':key,'evidence_hash':'b'*64,'outcome':'failed' if n in indices else 'success'},NOW)
        assert ('failure_rate_over_ten_percent' in state['latched_reasons']) is (failures==6)
        assert state['consecutive_chain_failures']==0
    with pytest.raises(risk.RiskError,match='duplicate_submission'):
        risk.transition(m,state,{'kind':'submitted','attempt_id':digest(49),'evidence_hash':'c'*64},NOW)


def test_operator_clearance_records_new_epoch_and_preserves_lifetime_loss_not_a_new_day_reset():
    m=manifest();state=ready(m,obs(cash='600',holdings=[holding(recovery='400',valid_seconds=1)],deposit='600'))
    state=risk.transition(m,state,{'kind':'valuation'},NOW+timedelta(seconds=2))
    at=NOW+timedelta(seconds=3);state=risk.transition(m,state,{'kind':'observe','observation':obs(at,cash='600')},at)
    before=deepcopy(state);cmd={'kind':'clear_stop','clearance_hash':'d'*64}
    with pytest.raises(risk.RiskError,match='operator_clearance_required'):risk.transition(m,state,cmd,at)
    cleared=risk.transition(m,state,cmd,at,operator=True)
    assert not cleared['latched_reasons'] and cleared['clearance_sequence']==1
    assert cleared['lifetime_maximum_drawdown_fraction']==before['lifetime_maximum_drawdown_fraction']
    assert cleared['maximum_drawdown_bps']==before['maximum_drawdown_bps']==4000
    assert state==before and not cleared['trading_authorized']


def order_fixture(database,*,wallet=WALLET,mode='reserve',action='entry-1',target_id='1'*64,risk_hash=None):
    script="""
      import {Client} from 'pg';import {Store} from './src/store.ts';import {randomUUID} from 'node:crypto';
      import {intent,fixtureWire,quote,expiry} from './test/fixtures.ts';
      const args=JSON.parse(process.argv[1]), config=JSON.parse(process.env.PERITUS_JOURNAL_TEST_CONFIG);
      if(config.database!=='peritus_test')throw Error('test_only');const c=new Client(config);await c.connect();const s=new Store(c);
      const old=(await c.query("SELECT id,phase FROM execution_intent WHERE wallet=$1 AND phase NOT IN ('finalized','cancelled')",[args.wallet])).rows[0];
      if(old)await s.append(old.id,randomUUID(),{kind:'cancelled',reason:'target_obsolete'});
      const i={...intent(args.wallet),mint:args.mint,action:args.action,targetVersion:args.targetId,riskHash:args.riskHash};
      const id=await s.reserve(i), answer={id};
      if(args.mode==='failure'||args.mode==='unsent_expiry') {
        const f=fixtureWire(id);await s.append(id,randomUUID(),quote(new Date().toISOString()));
        await s.append(id,randomUUID(),{kind:'simulated',candidate:f.candidate});await s.append(id,randomUUID(),{kind:'signed',wire:f.wire});
        if(args.mode==='unsent_expiry') {
          answer.expired=randomUUID();await s.append(id,answer.expired,expiry(new Date().toISOString(),f.wire));
        } else {
        answer.first=randomUUID();await s.append(id,answer.first,{kind:'broadcast_started',wireHash:f.wire.wireHash,currentBlockHeight:100});
        answer.again=randomUUID();await s.append(id,answer.again,{kind:'broadcast_started',wireHash:f.wire.wireHash,currentBlockHeight:100});
        answer.failed=randomUUID();await s.append(id,answer.failed,{kind:'chain_failed',signatureBase64:f.wire.signatureBase64,finalized:true,errorHash:'b'.repeat(64),walletSnapshotHash:'c'.repeat(64)});
        }
        await s.append(id,randomUUID(),{kind:'cancelled',reason:'admission_denied'});
      }
      await c.end();console.log(JSON.stringify(answer));
    """
    args={'wallet':wallet,'mint':MINTS[0],'action':action,'mode':mode,'targetId':target_id,'riskHash':risk_hash or digest(policy())}
    done=subprocess.run([node_runtime(),'--input-type=module','-e',script,json.dumps(args)],cwd='transactions',env=node_env(database),capture_output=True,text=True,timeout=15)
    assert done.returncode==0,done.stdout+done.stderr
    return json.loads(done.stdout)


def test_unsubmitted_expiry_creates_no_rate_sample_and_does_not_block_later_original_counts(database):
    store=RiskStore(database);store.create(WALLET,policy(),'a'*64)
    unsent=order_fixture(database,mode='unsent_expiry',action='unsent')
    result=store.record_journal(WALLET,unsent['expired'])
    assert result['counted'] is False and result['event_id'] is None and not result['state']['submissions']
    with store.transaction(WALLET) as conn:assert store.missing_original(conn,WALLET) is None
    actual=order_fixture(database,mode='failure',action='later-submission')
    store.record_journal(WALLET,actual['first']);store.record_journal(WALLET,actual['again'])
    state=store.record_journal(WALLET,actual['failed'])['state']
    assert len(state['submissions'])==1 and state['consecutive_chain_failures']==1


def test_original_wallet_risk_receipts_races_order_evidence_restart_and_dump_restore(database,tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    store=RiskStore(database);m=store.create(WALLET,policy(),'a'*64)
    assert store.create(WALLET,policy(),'a'*64)==m
    event=uuid.uuid4();at=datetime.now(timezone.utc)
    cmd={'kind':'observe','observation':obs(at,cash='1000',deposit='1000')}
    with ThreadPoolExecutor(max_workers=2) as pool:replies=list(pool.map(lambda _:store.append(WALLET,event,cmd),range(2)))
    assert replies[0]['event_id']==replies[1]['event_id'] and sum(r['deduplicated'] for r in replies)==1
    with pytest.raises(risk.RiskError,match='identity_reused'):store.append(WALLET,event,{'kind':'invalidate','reason':'restart','evidence_hash':'d'*64})
    for n in range(3):
        tx=order_fixture(database,mode='failure',action=f'entry-{n}')
        first=store.record_journal(WALLET,tx['first']);again=store.record_journal(WALLET,tx['again'])
        assert again['deduplicated'] and again['event_id']==first['event_id']
        failed=store.record_journal(WALLET,tx['failed']);assert store.record_journal(WALLET,tx['failed'])['deduplicated']
    assert failed['state']['consecutive_chain_failures']==3
    assert 'three_consecutive_chain_failures' in failed['state']['latched_reasons']
    store.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'restart','evidence_hash':'e'*64})
    restored=RiskStore(database).inspect(WALLET)
    assert restored['state']['reconciliation_required'] and restored['state']['consecutive_chain_failures']==3
    with pytest.raises(risk.RiskError,match='permanent'):store.create(WALLET,policy(top_n=2),'a'*64)
    before=store.inspect(WALLET);dump=tmp_path/'risk.dump'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),database],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(database,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',database,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    assert RiskStore(database).inspect(WALLET)==before
    with psycopg.connect(database) as conn:
        source=Path('deploy/restore-check.sh').read_text()
        start=source.index('  -- execution_wallet_risk_restore_v1_begin');end=source.index('  -- execution_wallet_risk_restore_v1_end',start)
        conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
    assert store.append(WALLET,event,cmd)['deduplicated'] # Original receipt precedes current pending/restart checks.


def test_live_pending_reservation_binding_exact_policy_target_and_known_fail_closed_assessment(database):
    store=RiskStore(database);store.create(WALLET,policy(),'a'*64)
    at=datetime.now(timezone.utc);t=target(at,mints=MINTS[:1]);tx=order_fixture(database,target_id=t['id'])
    with psycopg.connect(database,row_factory=dict_row) as conn:r=conn.execute('SELECT * FROM execution_intent WHERE id=%s',(tx['id'],)).fetchone()
    pending=risk.Pending(intent_id=uuid.UUID(tx['id']),mint=MINTS[0],side='buy',cash_lamports='120',token_units='0',journal_head_hash=r['head_hash'])
    with pytest.raises(risk.RiskError,match='pending_intents_changed'):
        store.append(WALLET,uuid.uuid4(),{'kind':'observe','observation':obs(datetime.now(timezone.utc),deposit='1000')})
    o=obs(datetime.now(timezone.utc),pending=[pending],deposit='1000')
    store.append(WALLET,uuid.uuid4(),{'kind':'observe','observation':o})
    quote={'quote_at':datetime.now(timezone.utc).isoformat(),'impact_bps':50,'deterioration_bps':100,'slippage_bps':100}
    got=store.assess(WALLET,tx['id'],t,quote)
    assert got['numerically_admissible'] and not got['trading_authorized'] and not got['signing_authorized']
    with pytest.raises(risk.RiskError,match='quote_fields'):store.assess(WALLET,tx['id'],t,quote|{'cash_lamports':'1'})
    bad=deepcopy(o);bad['pending'][0]['cash_lamports']='119'
    with pytest.raises(risk.RiskError,match='reservation_changed'):store.append(WALLET,uuid.uuid4(),{'kind':'observe','observation':bad})
    with pytest.raises(risk.RiskError,match='original_target_changed'):store.assess(WALLET,tx['id'],t|{'id':'0'*64},quote)
    with pytest.raises(risk.RiskError,match='use_original_journal_event'):
        store.append(WALLET,uuid.uuid4(),{'kind':'submitted','attempt_id':'a'*64,'evidence_hash':'b'*64})


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_evaluator','peritus_collector','peritus_check','peritus_model'])
def test_current_runtime_wallet_risk_permissions_are_denied(database,identity):
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
        for table in ('execution_risk_book','execution_risk_event'):
            for sql in (f'SELECT * FROM {table}',f'INSERT INTO {table} DEFAULT VALUES',f'DELETE FROM {table}'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(sql)
        conn.rollback()


def test_mark_expiry_admission_persists_stop_and_operator_clearance_cannot_be_written_by_future_runtime_identity(database):
    store=RiskStore(database);store.create(WALLET,policy(),'a'*64)
    at=datetime.now(timezone.utc);t=target(at,mints=MINTS[:1]);tx=order_fixture(database,target_id=t['id'])
    with psycopg.connect(database,row_factory=dict_row) as conn:r=conn.execute('SELECT * FROM execution_intent WHERE id=%s',(tx['id'],)).fetchone()
    pending=risk.Pending(intent_id=r['id'],mint=MINTS[0],side='buy',cash_lamports='120',token_units='0',journal_head_hash=r['head_hash'])
    at=datetime.now(timezone.utc)
    o=obs(at,cash='600',deposit='600',pending=[pending],holdings=[holding(at,mint=MINTS[1],basis='100',recovery='400',valid_seconds=1)])
    store.append(WALLET,uuid.uuid4(),{'kind':'observe','observation':o})
    assert not store.inspect(WALLET)['state']['latched_reasons']
    time.sleep(1.05) # Real timestamp/commit integration, well within the 5s wallet freshness bound.
    quote={'quote_at':datetime.now(timezone.utc).isoformat(),'impact_bps':50,'deterioration_bps':100,'slippage_bps':100}
    assessment=store.assess(WALLET,tx['id'],t,quote)
    assert 'risk_stop_latched' in assessment['reasons']
    state=store.inspect(WALLET)['state'];assert 'drawdown' in state['latched_reasons']
    with psycopg.connect(database,row_factory=dict_row) as conn:
        row=conn.execute("SELECT * FROM execution_risk_event WHERE command->>'kind'='valuation'").fetchone()
        assert row and row['state']['latched_reasons']==['drawdown']
        with pytest.raises(psycopg.errors.RaiseException):
            with conn.transaction():conn.execute('UPDATE execution_risk_book SET sequence=sequence+1')
        for sql in ('DELETE FROM execution_risk_event','DELETE FROM execution_risk_book','UPDATE execution_risk_event SET operator_authorized=true'):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(sql)
        with pytest.raises(psycopg.errors.RaiseException,match="permanent original event"):
            with conn.transaction():conn.execute("UPDATE control SET execution_mode='funded',authorized_capital=1")
    # The API flag is insufficient: actual DB session identity must own the book.
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE,CREATE ON SCHEMA public TO {ROLE}')
        conn.execute(f'ALTER TABLE execution_risk_book OWNER TO {ROLE}')
    with pytest.raises(risk.RiskError,match='operator_database_identity_required'):
        store.append(WALLET,uuid.uuid4(),{'kind':'clear_stop','clearance_hash':'d'*64},operator=True)


def test_original_failure_outcomes_are_ingested_in_causal_order_and_missing_counts_cannot_authorize_admission(database):
    store=RiskStore(database);store.create(WALLET,policy(),'a'*64)
    tx=order_fixture(database,mode='failure')
    with pytest.raises(risk.RiskError,match='counts_must_be_causal'):store.record_journal(WALLET,tx['failed'])
    with pytest.raises(risk.RiskError,match='counts_incomplete'):
        store.assess(WALLET,tx['id'],None,{'quote_at':datetime.now(timezone.utc).isoformat(),'impact_bps':50,'deterioration_bps':100,'slippage_bps':100})
    store.record_journal(WALLET,tx['first']);last=store.record_journal(WALLET,tx['failed'])
    assert last['state']['consecutive_chain_failures']==1 and len(last['state']['submissions'])==1
    assert store.record_journal(WALLET,tx['again'])['deduplicated']
    at=datetime.now(timezone.utc);store.append(WALLET,uuid.uuid4(),{'kind':'observe','observation':obs(at,deposit='1000')})
    cleared=store.append(WALLET,uuid.uuid4(),{'kind':'clear_stop','clearance_hash':'c'*64},operator=True)
    assert cleared['state']['clearance_sequence']==1 and not cleared['state']['trading_authorized']


def test_wallet_risk_database_loss_has_no_offline_admission_fallback(database,monkeypatch):
    store=RiskStore(database);store.create(WALLET,policy(),'a'*64)
    store.append(WALLET,uuid.uuid4(),{'kind':'observe','observation':obs(datetime.now(timezone.utc),deposit='1000')})
    def unavailable(*a,**k):raise psycopg.OperationalError('labeled database loss')
    monkeypatch.setattr(psycopg,'connect',unavailable)
    with pytest.raises(psycopg.OperationalError):store.inspect(WALLET)
    with pytest.raises(psycopg.OperationalError):store.assess(WALLET,uuid.uuid4(),None,{})
    with pytest.raises(psycopg.OperationalError):store.append(WALLET,uuid.uuid4(),{'kind':'valuation'})
