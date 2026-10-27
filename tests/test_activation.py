"""Owner authority mechanics; synthetic releases, no real funded activation."""
from copy import deepcopy
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.execution import activation
from peritus.execution.activation import ActivationStore,Envelope,ActivationError
from peritus.execution.wallet_risk_store import RiskStore,digest
from peritus.research.spec import ReplaySpec
from peritus.research.files import canonical
from test_capture_boundary import ROLE,install_grants
from test_wallet_ledger import WALLET
from peritus.db import make_pool


def envelope(release_id,release_hash,source=None):
    spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    return Envelope(wallet=WALLET,engineering_hash=source or activation.engineering_identity(Path.cwd()),releases={release_id:release_hash},
        maximum_capital_lamports='2000000000',policy=activation.risk.Policy(top_n=5,normalization=spec.normalization,
        minimum_cash_lamports='10000000',maximum_operation_lamports='1000000000'),maximum_network_lamports='50000',
        maximum_rent_lamports='3000000',maximum_tip_lamports='10000')


def test_owner_envelope_is_exact_bounded_and_released_rules_cannot_widen_it():
    value=envelope(uuid.uuid4(),'a'*64);spec=ReplaySpec.model_validate_json(Path('config/research/momentum_replay.json').read_text())
    assert activation.effective_policy(spec.model_dump(),value).top_n==3
    for key,changed in [('token_allocation_bps',2001),('maximum_drawdown_bps',4001),('top_n',6),
        ('normalization','equal_weight'),('maximum_operation_lamports',1000000001),('minimum_cash_units',1),('network_fee_lamports',50001)]:
        with pytest.raises(ValueError):activation.effective_policy(spec.model_dump()|{key:changed},value)
    for capital in ('0','200','20000000000000000000'):
        with pytest.raises(ValueError):Envelope.model_validate_json(canonical(value.model_dump(mode='json')|{'maximum_capital_lamports':capital}))
    with pytest.raises(ValueError):Envelope.model_validate_json(canonical(value.model_dump(mode='json')|{'unexpected_authority':True}))


@pytest.mark.asyncio
async def test_owner_approval_is_permanent_idempotent_zero_capital_and_missing_wallet_never_activates(settings,monkeypatch):
    from test_revalidation import release_fixture
    settings,release_id=await release_fixture(settings,monkeypatch)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        selected=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(release_id,)).fetchone()
    value=envelope(release_id,selected['manifest_hash']);store=ActivationStore(settings.database_dsn);request=uuid.uuid4()
    approved=store.approve(request,0,value.model_dump(mode='json'))
    assert approved['state']['mode']=='disabled' and approved['state']['capital_lamports']=='0'
    assert not approved['state']['signing_authorized'] and not approved['state']['submission_authorized']
    assert store.approve(request,0,value.model_dump(mode='json'))==approved|{'deduplicated':True}
    with pytest.raises(ValueError,match='identity_reused'):store.approve(request,1,value.model_dump(mode='json'))
    with pytest.raises(ValueError,match='revision_changed'):store.approve(uuid.uuid4(),0,value.model_dump(mode='json'))
    with pytest.raises(ValueError):store.activate(WALLET,uuid.uuid4(),1,release_id,'1000000000')
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert ActivationStore.root(conn)['authorized_capital']==0
        for statement in ('DELETE FROM execution_control_event','UPDATE execution_control_event SET state=state',
            'TRUNCATE execution_control_event CASCADE','DELETE FROM control','TRUNCATE control',
            "UPDATE control SET execution_mode='funded',authorized_capital=1"):
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute(statement)
        assert conn.execute('SELECT count(*) AS n FROM execution_control_event').fetchone()['n']==1


@pytest.mark.parametrize('identity',['peritus_lab','peritus_research','peritus_agent','peritus_evaluator','peritus_collector','peritus_check','peritus_model'])
def test_current_identities_cannot_read_or_write_authority_even_with_stale_column_grants(database,identity):
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        conn.execute(f'GRANT SELECT(execution_envelope),UPDATE(execution_revision) ON control TO {ROLE}')
        install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
        for statement in ('SELECT execution_envelope FROM control','UPDATE control SET execution_revision=execution_revision',
            'SELECT * FROM execution_control_event','INSERT INTO execution_control_event DEFAULT VALUES'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(statement)
        if identity in ('peritus_lab','peritus_check','peritus_evaluator'):
            assert conn.execute('SELECT execution_mode,authorized_capital FROM control').fetchone()==('disabled',0)


def test_accidental_insert_grant_does_not_make_a_runtime_the_owner(database):
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        conn.execute(f'GRANT INSERT,SELECT ON execution_control_event TO {ROLE}')
        conn.execute(f'SET LOCAL ROLE {ROLE}')
        body={'id':str(uuid.uuid4()),'wallet':WALLET,'revision':1,'previous_hash':'0'*64,
            'command':{'action':'approve_envelope','expected_revision':0},'evidence':{},'state':{}}
        with pytest.raises(psycopg.errors.RaiseException,match='requires the database owner'):
            conn.execute('''INSERT INTO execution_control_event(id,wallet,revision,previous_hash,command,evidence,state,canonical_event,event_hash)
                VALUES(%s,%s,1,%s,%s,%s,%s,%s,%s)''',(body['id'],WALLET,'0'*64,Jsonb(body['command']),Jsonb({}),Jsonb({}),canonical(body).decode(),digest(body)))


async def ready_fixture(settings,monkeypatch):
    """Owner-seeded positive financial records solely in peritus_test.

    The existing release helper and this original daily report isolate authority
    mechanics. They are not a complete accepted market/research lifecycle.
    """
    from test_revalidation import release_fixture,report
    from test_wallet_reconciliation import make_proof
    from test_wallet_ledger import anchor
    from peritus.execution.wallet_ledger_store import LedgerStore
    from peritus.research import revalidation as rv
    from peritus.research.revalidation_spec import RevalidationSpec
    settings,identity=await release_fixture(settings,monkeypatch)
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:job=await rv.enqueue(conn,settings,identity)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('''INSERT INTO service_status(name,state,summary,details)
            VALUES('collection_monitor','healthy','Labeled external receiver fixture; no real delivery',%s)''',
            (Jsonb({'version':'peritus_heartbeat_v1','alerts_configured':True,'heartbeat_configured':True,
                'heartbeat_delivered':True,'funded_monitoring_ready':True,'checks_failed':[]}),))
        selected=conn.execute('SELECT * FROM strategy_release WHERE id=%s',(identity,)).fetchone()
        original=conn.execute('SELECT * FROM research_run_job WHERE id=%s',(job,)).fetchone()
        spec=RevalidationSpec.model_validate(original['revalidation_spec']);value=report(spec);value['outcome']='exploratory_only'
        source_run=uuid.UUID(selected['manifest']['source_artifact']['run_id'])
        conn.execute('ALTER TABLE research_run_job DISABLE TRIGGER USER')
        conn.execute("UPDATE research_run_job SET state='completed',attempt=1,run_id=%s,finished_at=clock_timestamp() WHERE id=%s",(source_run,job))
        conn.execute('ALTER TABLE research_run_job ENABLE TRIGGER USER')
        conn.execute('ALTER TABLE research_job_assignment DISABLE TRIGGER USER')
        conn.execute('''INSERT INTO research_job_assignment(job_id,catalog,catalog_hash,catalog_byte_size,dataset_hash,inputs)
            VALUES(%s,'{}',%s,2,%s,'{}')''',(job,digest({}),value['dataset_hash']))
        conn.execute('ALTER TABLE research_job_assignment ENABLE TRIGGER USER')
        conn.execute('ALTER TABLE research_job_result DISABLE TRIGGER USER')
        conn.execute('''INSERT INTO research_job_result(job_id,run_id,report,report_hash,outputs,ordinal) VALUES(%s,%s,%s,%s,'{}',1)''',
            (job,source_run,Jsonb(value),digest(value)))
        conn.execute('ALTER TABLE research_job_result ENABLE TRIGGER USER')
        assessed=rv.assess(value,spec,job_id=job,report_hash=digest(value));assert assessed['eligible']
        conn.execute('''INSERT INTO strategy_revalidation(job_id,release_id,ends_at,report_hash,assessment,assessment_hash)
            VALUES(%s,%s,%s,%s,%s,%s)''',(job,identity,spec.ends_at,digest(value),Jsonb(assessed),digest(assessed)))
    value=envelope(identity,selected['manifest_hash']);store=ActivationStore(settings.database_dsn)
    approved=store.approve(uuid.uuid4(),0,value.model_dump(mode='json'))
    wallet=activation.LedgerStore(settings.database_dsn);wallet.create(WALLET,anchor(1000000000),selected['source_hash'])
    proof=make_proof();proof['core']['response']['value'][0]['lamports']=1000000000
    reconciled=wallet.reconcile(WALLET,uuid.uuid4(),proof)
    policy=activation.effective_policy(selected['manifest']['configuration'],value)
    risk=RiskStore(settings.database_dsn);risk.create(WALLET,policy.model_dump(mode='json'),selected['source_hash'])
    observed=risk.record_wallet(WALLET,uuid.uuid4(),reconciled['event_id'])
    return settings,store,value,approved,identity,wallet,risk,reconciled,observed


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['missing','dashboard','stale','future','lost_reply'])
async def test_local_collection_health_cannot_activate_or_admit_funded_entries(settings,monkeypatch,fault):
    settings,store,_,_,release,_,_,_,_=await ready_fixture(settings,monkeypatch)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        original=conn.execute("SELECT * FROM service_status WHERE name='collection_monitor'").fetchone()
        if fault=='missing':conn.execute("DELETE FROM service_status WHERE name='collection_monitor'")
        elif fault=='dashboard':conn.execute("UPDATE service_status SET details='{}' WHERE name='collection_monitor'")
        elif fault=='stale':conn.execute("UPDATE service_status SET updated_at=now()-interval '151 seconds' WHERE name='collection_monitor'")
        elif fault=='future':conn.execute("UPDATE service_status SET updated_at=now()+interval '1 second' WHERE name='collection_monitor'")
        else:conn.execute("UPDATE service_status SET details=jsonb_set(details,'{heartbeat_delivered}','false') WHERE name='collection_monitor'")
        refused=conn.execute("SELECT * FROM service_status WHERE name='collection_monitor'").fetchone()
    with pytest.raises(ActivationError,match='current_external_monitoring_required'):
        store.activate(WALLET,uuid.uuid4(),1,release,'1000000000')
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert store.root(conn)['authorized_capital']==0
        conn.execute("DELETE FROM service_status WHERE name='collection_monitor'")
        conn.execute('''INSERT INTO service_status(name,state,summary,details,updated_at) VALUES(%s,%s,%s,%s,%s)''',
            (original['name'],original['state'],original['summary'],Jsonb(original['details']),original['updated_at']))
    store.activate(WALLET,uuid.uuid4(),1,release,'1000000000')
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute("DELETE FROM service_status WHERE name='collection_monitor'")
        if refused:
            conn.execute('''INSERT INTO service_status(name,state,summary,details,updated_at) VALUES(%s,%s,%s,%s,%s)''',
                (refused['name'],refused['state'],refused['summary'],Jsonb(refused['details']),refused['updated_at']))
        assert 'current_external_monitoring_required' in store.current(conn,WALLET,release,'buy')['reasons']
        assert store.current(conn,WALLET,release,'sell')['admitted']


@pytest.mark.asyncio
async def test_labeled_owner_activation_restrictions_research_independence_duplicates_and_restore(settings,monkeypatch,tmp_path):
    settings,store,value,approved,selected,wallet,risk,reconciled,observed=await ready_fixture(settings,monkeypatch)
    request=uuid.uuid4();active=store.activate(WALLET,request,1,selected,'1000000000')
    assert active['state']['mode']=='funded' and active['state']['capital_lamports']=='1000000000'
    # Isolated signing-free restore preserves original authority instead of
    # requiring a destructive reset of a formerly funded root.
    recipe=Path('deploy/restore-check.sh').read_text();start=recipe.index('  -- restore_execution_defaults_v1_begin');end=recipe.index('  -- restore_execution_defaults_v1_end',start)
    with psycopg.connect(settings.database_dsn) as conn:conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
    assert not active['state']['signing_authorized'] and not active['state']['submission_authorized']
    assert store.activate(WALLET,request,1,selected,'1000000000')==active|{'deduplicated':True}
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert store.current(conn,WALLET,selected,'buy')['admitted']
    before=risk.inspect(WALLET)
    reduced=store.restrict(WALLET,uuid.uuid4(),2,'reduce_only');assert reduced['state']['mode']=='reduce_only'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert not store.current(conn,WALLET,selected,'buy')['admitted']
        assert store.current(conn,WALLET,selected,'sell')['admitted']
    halted=store.restrict(WALLET,uuid.uuid4(),3,'halted');assert halted['state']['mode']=='halted'
    assert risk.inspect(WALLET)==before
    wallet.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'restart'})
    with pytest.raises(ValueError,match='flat_use_reduce_only'):store.restrict(WALLET,uuid.uuid4(),4,'disabled')
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        root=store.root(conn);assert root['authorized_capital']==1000000000 and root['execution_release_id']==selected
        assert not store.current(conn,WALLET,selected,'sell')['admitted']
        assert root['research_running'] is True # The release fixture deliberately enabled research.
        conn.execute('UPDATE control SET research_running=false')
        assert store.root(conn)['execution_head_hash']==halted['event_hash']
    dump=tmp_path/'activation.dump'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert done.returncode==0,done.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    assert store.activate(WALLET,request,1,selected,'1000000000')==active|{'deduplicated':True}
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:assert store.root(conn)['execution_head_hash']==halted['event_hash']
    assert risk.inspect(WALLET)==before
    source=Path('deploy/restore-check.sh').read_text();start=source.index('  -- execution_activation_restore_v1_begin');end=source.index('  -- execution_activation_restore_v1_end',start)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        conn.execute('ALTER TABLE control DISABLE TRIGGER execution_control_root_guard')
        with pytest.raises(psycopg.errors.RaiseException,match='guards missing'):
            with conn.transaction():conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        conn.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['capital','daily','wallet_head','risk_stop','source','guard'])
async def test_activation_refuses_missing_original_or_changed_owner_evidence(settings,monkeypatch,fault):
    settings,store,value,approved,selected,wallet,risk,reconciled,observed=await ready_fixture(settings,monkeypatch)
    if fault=='wallet_head':wallet.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'restart'})
    if fault=='risk_stop':risk.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'effect_discrepancy','evidence_hash':'a'*64})
    if fault in ('daily','source','guard'):
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.info.dbname=='peritus_test'
            if fault=='daily':
                conn.execute('ALTER TABLE strategy_revalidation DISABLE TRIGGER USER')
                conn.execute("UPDATE strategy_revalidation SET assessment=jsonb_set(assessment,'{eligible}','false')")
                conn.execute('ALTER TABLE strategy_revalidation ENABLE TRIGGER USER')
            elif fault=='guard':conn.execute('ALTER TABLE execution_control_event DISABLE TRIGGER execution_control_event_permanent')
            else:monkeypatch.setattr(activation,'identities',lambda _:('f'*64,'e'*64))
    with pytest.raises(ValueError):store.activate(WALLET,uuid.uuid4(),1,selected,'2000000001' if fault=='capital' else '1000000000')
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT execution_mode,authorized_capital FROM control').fetchone()==('disabled',0)
        assert conn.execute('SELECT count(*) FROM execution_control_event').fetchone()[0]==1
