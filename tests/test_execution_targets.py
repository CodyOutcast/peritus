"""Released-target mechanics; no real activation, key, signing or RPC."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.execution import targets,shadow_forward
from peritus.execution.targets import TargetStore,TargetError
from peritus.execution.wallet_risk_store import RiskStore,digest
from peritus.research.files import canonical
from peritus.research import releases
from test_activation import ready_fixture
from test_wallet_ledger import WALLET
from test_private_evaluation import add_native,local_settings
from test_capture_boundary import ROLE,install_grants
from test_shadow_forward import feature_fixture


async def active_fixture(settings,monkeypatch,*,native=False):
    settings,authority,envelope,_,release,_,_,_,_=await ready_fixture(settings,monkeypatch)
    settings=local_settings(settings).model_copy(update={'trading_wallet_address':WALLET})
    authority.activate(WALLET,uuid.uuid4(),1,release,'1000000000')
    decision=datetime.now(timezone.utc).replace(second=0,microsecond=0)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        for name,state in [('snapshot_collector','observing'),('collection_monitor','healthy')]:
            conn.execute('''INSERT INTO service_status(name,state,summary) VALUES(%s,%s,'Labeled target fixture')
                ON CONFLICT(name) DO UPDATE SET state=excluded.state,updated_at=clock_timestamp()''',(name,state))
    if native:
        await add_native(settings,{'begins_at':decision-timedelta(minutes=1)})
        with psycopg.connect(settings.database_dsn) as conn:conn.execute('UPDATE artifact SET created_at=first_received')
    return settings,authority,release,decision


def test_unqualified_target_hash_or_generated_ranked_list_is_not_an_original_receipt(settings):
    settings=settings.model_copy(update={'trading_wallet_address':WALLET})
    with RiskStore(settings.database_dsn).transaction(WALLET) as conn:
        with pytest.raises(TargetError,match='original_persisted_intent'):
            TargetStore(settings).current(conn,uuid.uuid4())


@pytest.mark.asyncio
async def test_disabled_authority_denies_before_native_data_source_or_target_creation(settings,monkeypatch):
    settings=settings.model_copy(update={'trading_wallet_address':WALLET})
    def forbidden(*args,**kwargs):raise AssertionError('Disabled authority cannot inspect causal inputs')
    monkeypatch.setattr(targets,'inputs',forbidden)
    with pytest.raises(ValueError):TargetStore(settings).record(uuid.uuid4(),datetime.now(timezone.utc))
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM execution_target').fetchone()==(0,)


@pytest.mark.asyncio
async def test_sparse_real_native_capture_yields_one_skipped_original_not_a_rank_permission(settings,monkeypatch):
    settings,_,release,decision=await active_fixture(settings,monkeypatch,native=True)
    store=TargetStore(settings);first=store.record(release,decision)
    assert first['state']=='skipped' and first['target'] is None and not first['signing_authorized']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute('SELECT * FROM execution_target').fetchone()
        assert len(row['evidence']['input_refs'])==1 and row['evidence']['nav_lamports']=='1000000000'
        assert conn.execute('SELECT execution_target_valid(t) AS value FROM execution_target t').fetchone()['value']
        assert conn.execute('SELECT count(*) AS n FROM execution_intent').fetchone()['n']==0
    def forbidden(*args,**kwargs):raise AssertionError('Original cached receipt must not acquire new observations or source')
    monkeypatch.setattr(targets,'inputs',forbidden);monkeypatch.setattr(targets,'original_source',forbidden)
    assert store.record(release,decision)==first|{'deduplicated':True}


def test_ranked_target_uses_existing_causal_engine_and_ignores_future_outcomes(settings,monkeypatch):
    from peritus.execution.shadow import specification
    from test_shadow_accounting import fixture_book
    settings=local_settings(settings).model_copy(update={'trading_wallet_address':WALLET})
    book,_=fixture_book();spec=specification(book['spec']);decision=datetime.now(timezone.utc).replace(second=0,microsecond=0)
    history=feature_fixture(decision)
    monkeypatch.setattr(shadow_forward,'feature_history',lambda *_:history)
    first,target=targets.calculate(settings,[],False,decision,spec,1000000000)
    assert first['status']=='formed' and len(target['ranked'])==spec.top_n
    assert target['id']==digest({key:value for key,value in target.items() if key!='id'})
    altered=deepcopy(history)
    for row in altered:
        if row['_time']>decision:
            for item in row['observations']:item['spot_quote']='999999999'
    monkeypatch.setattr(shadow_forward,'feature_history',lambda *_:altered)
    assert targets.calculate(settings,[],False,decision,spec,1000000000)==(first,target)


@pytest.mark.asyncio
async def test_sql_refuses_a_formed_cohort_forged_from_incomplete_native_warmup(settings,monkeypatch):
    settings,_,release,decision=await active_fixture(settings,monkeypatch,native=True)
    monkeypatch.setattr(shadow_forward,'feature_history',lambda *_:feature_fixture(decision))
    with pytest.raises(psycopg.errors.RaiseException,match='complete original native computed cohort'):
        TargetStore(settings).record(release,decision)
    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM execution_target').fetchone()==(0,)


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['collector','paused','stale_wallet','source','future','cadence','missing_source','guard'])
async def test_current_authority_clock_capture_wallet_and_original_source_are_mandatory(settings,monkeypatch,fault):
    settings,authority,release,decision=await active_fixture(settings,monkeypatch)
    with psycopg.connect(settings.database_dsn) as conn:
        if fault=='collector':conn.execute("UPDATE service_status SET state='lagging' WHERE name='snapshot_collector'")
        elif fault=='stale_wallet':
            # Isolate the target's freshness gate after original replay. No
            # deployed/current observation or immutable receipt is rewritten.
            original=RiskStore.load
            def stale(store,connection,wallet):
                row,state=original(store,connection,wallet);state=deepcopy(state)
                state['observation']['observed_at']=(datetime.now(timezone.utc)-timedelta(seconds=6)).isoformat()
                return row,state
            monkeypatch.setattr(RiskStore,'load',stale)
        elif fault=='source':monkeypatch.setattr(targets,'settings_source',lambda _:'f'*64)
        elif fault=='missing_source':
            row=conn.execute('SELECT manifest FROM strategy_release WHERE id=%s',(release,)).fetchone()[0]
            (settings.data_dir/row['source_artifact']['relative_path']).unlink()
        elif fault=='guard':conn.execute('ALTER TABLE execution_target DISABLE TRIGGER execution_target_guard')
    if fault=='paused':authority.restrict(WALLET,uuid.uuid4(),2,'reduce_only')
    elif fault=='future':decision+=timedelta(minutes=1)
    elif fault=='cadence':decision+=timedelta(microseconds=1)
    reason={'collector':'collection_protection','paused':'current_owner_authority','stale_wallet':'fresh_original_wallet',
        'source':'current owner/wallet/risk heads','future':'prospective_clock','cadence':'prospective_clock',
        'missing_source':'cache integrity','guard':'original_guards'}[fault]
    with pytest.raises((ValueError,OSError,psycopg.errors.RaiseException),match=reason):TargetStore(settings).record(release,decision)
    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM execution_target').fetchone()==(0,)


@pytest.mark.parametrize('identity',['peritus_agent','peritus_research','peritus_lab','peritus_evaluator','peritus_collector','peritus_check','peritus_model'])
def test_all_current_roles_lose_stale_target_grants_and_no_execution_api_is_added(database,identity):
    with psycopg.connect(database) as conn:
        try:
            conn.execute('GRANT USAGE ON SCHEMA public TO '+ROLE)
            conn.execute('GRANT SELECT,INSERT,UPDATE ON execution_target TO '+ROLE)
            conn.execute('GRANT EXECUTE ON FUNCTION execution_target_valid(public.execution_target) TO '+ROLE)
            install_grants(conn,identity);conn.execute('SET LOCAL ROLE '+ROLE)
            for sql in ('SELECT * FROM execution_target','INSERT INTO execution_target DEFAULT VALUES','DELETE FROM execution_target'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():conn.execute(sql)
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute('SELECT execution_target_valid(NULL::execution_target)')
        finally:conn.rollback()


@pytest.mark.asyncio
async def test_original_skipped_receipt_dump_restore_and_permanence(settings,monkeypatch,tmp_path):
    settings,_,release,decision=await active_fixture(settings,monkeypatch,native=True)
    first=TargetStore(settings).record(release,decision)
    with psycopg.connect(settings.database_dsn) as conn:
        original=conn.execute('SELECT * FROM execution_target').fetchall()
        for sql in ('DELETE FROM execution_target','TRUNCATE execution_target',"UPDATE execution_target SET state='skipped'"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(sql)
    dump=tmp_path/'targets.dump';done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True)
    assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT * FROM execution_target').fetchall()==original
        recipe=Path('deploy/restore-check.sh').read_text();begin=recipe.index('  -- released_execution_targets_restore_v1_begin');end=recipe.index('  -- released_execution_targets_restore_v1_end')
        conn.execute('DO $$ BEGIN\n'+recipe[begin:end]+'END $$;')
    assert TargetStore(settings).record(release,decision)==first|{'deduplicated':True}


@pytest.mark.asyncio
async def test_formed_target_current_consumer_requires_original_persisted_intent_and_recomputes_ranks(settings,monkeypatch):
    """Synthetic feature frames isolate the consumer from market data availability.

    SQL/source/wallet/release/causal-catalog plumbing is real in peritus_test.
    The native fixture contains only three names: after removing the feature stub,
    actual independent rederivation must refuse this hypothetical formed target.
    """
    from test_wallet_reconciliation import make_proof
    from peritus.execution.wallet_ledger_store import LedgerStore
    settings,_,release,decision=await active_fixture(settings,monkeypatch)
    for minute in range(30,-1,-1):await add_native(settings,{'begins_at':decision-timedelta(minutes=minute)})
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('UPDATE artifact SET created_at=first_received')
    proof=make_proof(slot=30,from_slot=20);proof['core']['response']['value'][0]['lamports']=1000000000
    observed=LedgerStore(settings.database_dsn).reconcile(WALLET,uuid.uuid4(),proof)
    risks=RiskStore(settings.database_dsn);risks.record_wallet(WALLET,uuid.uuid4(),observed['event_id'])
    store=TargetStore(settings)
    history=feature_fixture(decision)
    with monkeypatch.context() as frames:
        frames.setattr(shadow_forward,'feature_history',lambda *_:history)
        formed=store.record(release,decision)
        assert formed['state']=='formed' and len(formed['target']['ranked'])==3
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            released=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(release,)).fetchone()
        intent={'version':'execution_intent_v1','wallet':WALLET,'release':str(release),'targetVersion':formed['target_hash'],
            'mint':formed['target']['ranked'][0]['mint'],'side':'buy','action':'labeled_entry','policyHash':released['config_hash'],
            'riskHash':digest(risks.inspect(WALLET)['manifest']['policy']),'amount':'1000000','minimumOutput':'1',
            'reservedLamports':'4050000','reservedTokenUnits':'0','expectedEffectsHash':'c'*64,
            'limits':{'maximumNetworkLamports':'50000','maximumRentLamports':'3000000','maximumTipLamports':'0'}}
        identity=uuid.uuid4();identity_hash=digest([intent[k] for k in ('wallet','release','targetVersion','mint','side','action')])
        with psycopg.connect(settings.database_dsn) as conn:
            conn.execute('''INSERT INTO execution_intent(id,identity_hash,wallet,intent,intent_hash,head_hash)
                VALUES(%s,%s,%s,%s,%s,%s)''',(identity,identity_hash,WALLET,Jsonb(intent),digest(intent),digest(intent)))
        # A reservation not yet reflected in the original risk observer refuses.
        with risks.transaction(WALLET) as conn:
            with pytest.raises(ValueError,match='pending_intents_changed'):store.current(conn,identity)
        risks.record_wallet(WALLET,uuid.uuid4(),observed['event_id'])
        with risks.transaction(WALLET) as conn:assert store.current(conn,identity)==formed['target']
    # A valid-looking stored rank receipt alone cannot bypass the released
    # engine's actual native input calculation on later consumption.
    with risks.transaction(WALLET) as conn:
        with pytest.raises(TargetError,match='original_engine_decision_changed'):store.current(conn,identity)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        original=conn.execute('SELECT * FROM execution_target').fetchone()
        assert len(original['evidence']['input_refs'])==31
        assert conn.execute('SELECT count(*) AS n FROM execution_journal').fetchone()['n']==0
