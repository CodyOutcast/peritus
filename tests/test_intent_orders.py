"""Original quote/journal mechanics; no provider, key or financial authority."""
from datetime import datetime,timedelta,timezone
import asyncio
from pathlib import Path
import subprocess
from concurrent.futures import ThreadPoolExecutor
import time
import uuid

import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.execution.journal_bridge import JournalBridge
from peritus.execution.intent_orders import IntentOrders
from peritus.execution.wallet_risk_store import RiskStore
from test_execution_journal import node_runtime
from test_execution_signature import run_node
from test_wallet_ledger import WALLET


def mechanical(database):
    return run_node(database,"""import {intent,fixtureWire,quote} from './test/fixtures.ts';
      console.log(JSON.stringify({intent:{...intent(process.argv[1]),version:'execution_intent_v2'},
        fixture:fixtureWire(),quote:quote(new Date().toISOString())}));""",WALLET)


def test_shared_bridge_validates_structural_reservation_and_pre_signing_transitions_without_key_permission(settings):
    f=mechanical(settings.database_dsn);bridge=JournalBridge(settings,node_runtime());identity=uuid.uuid4()
    with RiskStore(settings.database_dsn).transaction(WALLET) as conn:
        root=bridge.reserve(conn,identity,f['intent'])
        assert root['phase']=='reserved' and bridge.reserve(conn,str(identity),f['intent'])==root
        quoted=uuid.uuid4();p=bridge.append(conn,root,quoted,f['quote'])
        assert p['phase']=='quoted' and bridge.append(conn,root,quoted,f['quote'])==p
        with pytest.raises(ValueError,match='identity_reused'):
            bridge.append(conn,root,quoted,{'kind':'cancelled','reason':'admission_denied'})
        root=conn.execute('SELECT * FROM execution_intent WHERE id=%s',(identity,)).fetchone()
        p=bridge.append(conn,root,uuid.uuid4(),{'kind':'simulated','candidate':f['fixture']['candidate']})
        assert p['phase']=='simulated'
        root=conn.execute('SELECT * FROM execution_intent WHERE id=%s',(identity,)).fetchone()
        with pytest.raises(ValueError,match='journal_process_refused'):
            bridge.append(conn,root,uuid.uuid4(),{'kind':'signed','wire':f['fixture']['wire']})
        assert conn.execute('SELECT count(*) AS n FROM execution_signing').fetchone()['n']==0
        assert p['tradingAuthorized'] is False


def test_prequote_owner_refusal_preserves_independently_observed_mark_expiry_stop(settings):
    """Owner-seeded numerical risk only; this never proves wallet acceptance."""
    from test_wallet_risk import policy,obs,holding
    f=mechanical(settings.database_dsn);settings=settings.model_copy(update={'trading_wallet_address':WALLET})
    risk=RiskStore(settings.database_dsn);risk.create(WALLET,policy(),'a'*64)
    at=datetime.now(timezone.utc)
    h=holding(at=at,basis='400',recovery='400',valid_seconds=1)
    h['mark_valid_until']=(at+timedelta(milliseconds=50)).isoformat()
    risk.append(WALLET,uuid.uuid4(),{'kind':'observe','observation':obs(at,wallet=WALLET,cash='600',holdings=[h],deposit='1000')})
    orders=IntentOrders(settings,node_runtime());identity=uuid.uuid4()
    with risk.transaction(WALLET) as conn:orders.journal.reserve(conn,identity,f['intent'])
    time.sleep(.06)
    with pytest.raises(ValueError,match='current_owner_authority_required'):orders.prepare(identity)
    state=risk.inspect(WALLET)['state']
    assert 'drawdown' in state['latched_reasons'] and state['nav_lamports']=='600'
    assert not state['trading_authorized']


def test_typed_expiry_booleans_without_independent_chain_original_cannot_prepare_replacement(settings):
    """Public signed legacy mechanics never substitute for observed nonlanding."""
    from test_wallet_reconciliation import signed_intent
    identity=uuid.UUID(signed_intent(settings.database_dsn))
    run_node(settings.database_dsn,"""import {Client} from 'pg';import {Store} from './src/store.ts';
      const c=new Client(JSON.parse(process.env.PERITUS_JOURNAL_TEST_CONFIG));await c.connect();const s=new Store(c),id=process.argv[1];
      const x=await s.inspect(id);await s.append(id,crypto.randomUUID(),{kind:'expired_unlanded',proof:{
        signatureBase64:x.projection.wire.signatureBase64,finalizedBlockHeight:x.projection.candidate.lastValidBlockHeight+1,
        historySearched:true,signatureAbsent:true,transactionAbsent:true,walletSnapshotHash:'a'.repeat(64),snapshotComplete:true,
        snapshotSlot:1000,observedAt:new Date().toISOString()}});await c.end();console.log(true);""",str(identity))
    orders=IntentOrders(settings.model_copy(update={'trading_wallet_address':WALLET}),node_runtime())
    with pytest.raises(ValueError,match='independent_original_terminal_evidence_required'):orders.replace(identity)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT phase FROM execution_intent WHERE id=%s',(identity,)).fetchone()==('expired',)
        assert conn.execute('SELECT count(*) FROM jupiter_build_operation').fetchone()==(0,)


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',[None,'backup','outside'])
async def test_native_released_entry_derives_budget_depth_cost_minimum_and_atomic_original_reservation(settings,monkeypatch,fault):
    """Synthetic native/public-wallet inputs; no financial gate is substituted."""
    from solders.keypair import Keypair
    from solders.pubkey import Pubkey
    from psycopg.conninfo import make_conninfo
    from test_signer_admission import PUBLIC_SEED,native_history,wallet_setup
    from test_private_evaluation import local_settings
    from test_capture_boundary import ROLE
    from peritus.execution import quote_operations,signing
    import test_activation as authority_fixture
    import test_wallet_ledger as ledger_fixture
    import test_wallet_reconciliation as reconciliation_fixture
    from peritus.execution.targets import TargetStore
    wallet=str(Keypair.from_seed(PUBLIC_SEED).pubkey())
    for module in (authority_fixture,ledger_fixture,reconciliation_fixture):monkeypatch.setattr(module,'WALLET',wallet)
    settings,authority,_,_,release,ledger,risks,_,_=await authority_fixture.ready_fixture(settings,monkeypatch)
    settings=local_settings(settings).model_copy(update={'trading_wallet_address':wallet})
    at=datetime.now(timezone.utc);remaining=60-at.second-at.microsecond/1e6
    if remaining<15:await asyncio.sleep(remaining+.01)
    decision=datetime.now(timezone.utc).replace(second=0,microsecond=0)
    mint=await native_history(settings,decision)
    observed,_,_=wallet_setup(ledger,wallet,mint);risks.record_wallet(wallet,uuid.uuid4(),observed['event_id'])
    authority.activate(wallet,uuid.uuid4(),1,release,'1000000000')
    with psycopg.connect(settings.database_dsn) as conn:
        for name,state in (('snapshot_collector','observing'),('collection_monitor','healthy'),('backup','local_only' if fault=='backup' else 'archived')):
            conn.execute('''INSERT INTO service_status(name,state,summary) VALUES(%s,%s,'labeled original intent producer')
                ON CONFLICT(name) DO UPDATE SET state=excluded.state,updated_at=clock_timestamp()''',(name,state))
    target=TargetStore(settings,scratch='execution/source').record(release,decision)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('UPDATE control SET research_running=false')
        conn.execute(Path('deploy/executor-permissions.sql').read_text().replace('peritus_executor',ROLE))
    execution=settings.model_copy(update={'database_dsn':make_conninfo(settings.database_dsn,options='-c role='+ROLE)})
    orders=IntentOrders(execution,node_runtime())
    if fault:
        requested=str(Pubkey.from_bytes(bytes([19])*32)) if fault=='outside' else mint
        with pytest.raises(ValueError,match='current_entry_budget_refused' if fault=='outside' else 'recent_offhost_recovery_copy_required'):
            orders.entry(target['id'],requested)
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.execute('SELECT count(*) FROM execution_intent').fetchone()==(0,)
            assert conn.execute('SELECT count(*) FROM jupiter_build_operation').fetchone()==(0,)
        assert not risks.inspect(wallet)['state']['observation']['pending']
        return
    with ThreadPoolExecutor(max_workers=2) as workers:
        calls=[workers.submit(orders.entry,target['id'],mint) for _ in range(2)]
        originals=[call.result(timeout=15) for call in calls]
    assert sorted(row['deduplicated'] for row in originals)==[False,True]
    first=next(row for row in originals if not row['deduplicated']);identity=uuid.UUID(first['intent_id'])
    assert {row['intent_id'] for row in originals}=={str(identity)}
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        root=conn.execute('SELECT * FROM execution_intent WHERE id=%s',(identity,)).fetchone()
        operation=conn.execute('SELECT * FROM jupiter_build_operation').fetchone()
        assert identity==uuid.uuid5(uuid.UUID(target['id']),'entry:'+mint)
        assert root['intent']['action']=='released_entry' and root['intent']['expectedEffectsHash']==signing.effect_contract(root['intent'])
        assert int(root['intent']['amount'])>1000000 and int(root['intent']['minimumOutput'])>1
        assert int(root['intent']['reservedLamports'])>int(root['intent']['amount'])+3050000
        assert operation['bound_intent_id']==identity and operation['bound_attempt']==0 and operation['order_id']==identity
        assert quote_operations.intent_binding(operation,root,0)
        assert conn.execute('SELECT count(*) AS n FROM jupiter_request').fetchone()['n']==0
        assert conn.execute('SELECT count(*) AS n FROM execution_signing').fetchone()['n']==0
    pending=risks.inspect(wallet)['state']['observation']['pending']
    assert len(pending)==1 and pending[0]['intent_id']==str(identity)
    with psycopg.connect(execution.database_dsn) as conn:
        changed=quote_operations.from_row(operation).model_copy(update={'operation_id':uuid.uuid4(),'order_id':uuid.uuid4()})
        _,values,sql=quote_operations.admission_plan(execution,changed,operation['source_run_id'],operation['variant_id'],identity,0)
        with pytest.raises(psycopg.errors.RaiseException,match='original reserved intent'):
            with conn.transaction():conn.execute(sql,list(values.values()))
    authority.restrict(wallet,uuid.uuid4(),2,'halted')
    recovered=IntentOrders(execution,node_runtime()).entry(target['id'],mint)
    assert recovered['intent_id']==str(identity) and recovered['deduplicated'] and not recovered['signing_authorized']
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM execution_intent').fetchone()==(1,)
        assert conn.execute('SELECT count(*) FROM jupiter_build_operation').fetchone()==(1,)
    before_wallet=ledger.inspect(wallet);before_risk=risks.inspect(wallet)
    dump=settings.data_dir/'native-intent.dump'
    with psycopg.connect(settings.database_dsn) as conn:assert conn.info.dbname=='peritus_test'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    recipe=Path('deploy/restore-check.sh').read_text();name='original_quote_attempt_binding_restore_v1'
    start=recipe.index('  -- '+name+'_begin');end=recipe.index('  -- '+name+'_end',start)
    check='DO $$ BEGIN\n'+recipe[start:end]+'END $$;'
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute(check)
        with pytest.raises(psycopg.errors.RaiseException,match='quote-attempt, signing or expiry lineage mismatch'):
            with conn.transaction():
                conn.execute('ALTER TABLE jupiter_build_operation DISABLE TRIGGER USER')
                conn.execute('UPDATE jupiter_build_operation SET order_id=%s',(uuid.uuid4(),))
                conn.execute('ALTER TABLE jupiter_build_operation ENABLE TRIGGER USER');conn.execute(check)
    assert ledger.inspect(wallet)==before_wallet and risks.inspect(wallet)==before_risk
    assert orders.entry(target['id'],mint)==recovered
