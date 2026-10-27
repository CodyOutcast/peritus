"""Prepared executor service: actual narrow SQL, synthetic metadata, no live I/O."""
import asyncio
from datetime import datetime,timedelta,timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import uuid

import httpx
import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from pydantic import SecretStr
import pytest

from peritus.db import make_pool
from peritus.execution.coordinator import Coordinator
from peritus.operations import executor as subject
from peritus.operations import monitor
from test_capture_boundary import ROLE
from test_collection_monitor import healthy,HOST
from test_execution_journal import node_runtime

WALLET='FVen3X669xLzsi6N2V91DoiyzHzg1uAgqiT8jZ9nS96Z'


def grants(settings):
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute(Path('deploy/executor-permissions.sql').read_text().replace('peritus_executor',ROLE))
    return settings.model_copy(update={'database_dsn':make_conninfo(settings.database_dsn,options='-c role='+ROLE),
        'trading_wallet_address':WALLET})


def fixed():
    from peritus.settings import load_settings
    return load_settings().model_copy(update={'database_dsn':'dbname=peritus user=peritus_executor host=/var/run/postgresql',
      'config_file':subject.PROJECT/'config/application.toml','data_dir':subject.DATA,'trading_wallet_address':WALLET,
      'helius_api_key':SecretStr('public-fixture-rpc'),'jupiter_api_key':SecretStr('public-fixture-build')})


def test_actual_executor_recipe_matches_preflight_and_repairs_stale_column_grants(settings):
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute(f'GRANT SELECT(request_hash),UPDATE(request_hash) ON llm_request TO {ROLE}')
        conn.execute(f'GRANT UPDATE(authorized_capital) ON control TO {ROLE}')
    execution=grants(settings)
    with psycopg.connect(execution.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT current_user AS who').fetchone()['who']==ROLE
        assert subject.database_permissions(conn)
        assert not subject.database_identity(conn,'peritus_executor') # Exact peer identity, never SET ROLE impersonation.
        for sql in ('INSERT INTO service_status DEFAULT VALUES','INSERT INTO issue DEFAULT VALUES',
            'INSERT INTO activity_log DEFAULT VALUES','SELECT request_hash FROM llm_request','INSERT INTO execution_signing DEFAULT VALUES',
            'UPDATE control SET authorized_capital=authorized_capital'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(sql)
    for table,column,permission in (('llm_request','request_hash','SELECT'),('control','authorized_capital','UPDATE'),
        ('service_status','state','UPDATE')):
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            conn.execute(f'GRANT {permission}({column}) ON {table} TO {ROLE}');conn.execute('SET LOCAL ROLE '+ROLE)
            assert not subject.database_permissions(conn)
            conn.rollback()


@pytest.mark.asyncio
async def test_real_collection_only_turn_publishes_only_own_status_and_cancellation_has_no_false_completion(settings):
    execution=grants(settings)
    async def forbidden(request):raise AssertionError('Collection-only cannot use a provider')
    async with make_pool(execution.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        coordinator=Coordinator(execution,node_runtime())
        result=await subject.turn(coordinator,pool,client=client);assert result['state']=='disabled'
        started=asyncio.Event();cancelled=asyncio.Event()
        class Waiting:
            async def step(self,*args,**kwargs):
                started.set()
                try:await asyncio.Future()
                finally:cancelled.set()
        task=asyncio.create_task(subject.supervise(Waiting(),pool,client=client))
        await asyncio.wait_for(started.wait(),3);task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        assert cancelled.is_set()
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row=conn.execute("SELECT * FROM service_status WHERE name='execution_runtime'").fetchone()
        assert row['state']=='attention' and row['details']['phase']=='starting'
        assert set(row['details'])=={'version','phase','protection_blocked','protection_exhausted',
            'signing_authorized','submission_authorized','trading_authorized'}
        assert conn.execute('SELECT count(*) AS n FROM execution_wallet_book').fetchone()['n']==0
        assert conn.execute('SELECT count(*) AS n FROM execution_signing').fetchone()['n']==0


@pytest.mark.asyncio
async def test_status_unknown_errors_and_repeated_refusals_do_not_leak_or_reset_alert_revisions(settings):
    execution=grants(settings)
    class Refused:
        async def step(self,*args,**kwargs):raise ValueError('private-fixture-key /private/path raw-provider-body')
    async with make_pool(execution.database_dsn) as pool:
        for _ in range(2):assert (await subject.turn(Refused(),pool))['state']=='refused'
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            row=conn.execute("SELECT * FROM issue WHERE code='execution_runtime'").fetchone()
            assert row['attempts']==2 and row['alert_revision']==1 and row['resolved_at'] is None
            assert 'private-fixture' not in json.dumps(row,default=str)
        await subject.report(pool,{'state':'marked','private':'private-fixture', 'protection_exhausted':True})
        await subject.report(pool,{'state':'idle','private':'private-fixture'})
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            row=conn.execute("SELECT * FROM issue WHERE code='execution_runtime'").fetchone()
            assert row['resolved_at'] and row['alert_revision']==2
            assert 'private-fixture' not in json.dumps(conn.execute('SELECT * FROM service_status').fetchall(),default=str)
        with pytest.raises(psycopg.errors.RaiseException,match='bounded original phase'):
            await subject.report(pool,{'state':'private-fixture'})


@pytest.mark.asyncio
async def test_original_pending_failure_and_fork_phases_are_reported_without_interrupting_recovery(settings):
    execution=grants(settings)
    async with make_pool(execution.database_dsn) as pool:
        for phase in ('confirmed','failure_pending','rolled_back'):
            await subject.report(pool,{'state':phase})
            with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
                status=conn.execute("SELECT state,details FROM service_status WHERE name='execution_runtime'").fetchone()
                assert status['state']=='attention' and status['details']['phase']==phase
                issue=conn.execute("SELECT alert_revision,resolved_at FROM issue WHERE code='execution_runtime'").fetchone()
                assert issue['alert_revision']==1 and issue['resolved_at'] is None


@pytest.mark.asyncio
async def test_database_outage_exits_the_turn_without_provider_or_signer_work(settings):
    settings=settings.model_copy(update={'database_dsn':'dbname=peritus_test host=/nonexistent/fixture/socket user=ubuntu connect_timeout=1',
        'trading_wallet_address':WALLET})
    async def forbidden(request):raise AssertionError('Database outage cannot dispatch provider or signing work')
    async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(psycopg.OperationalError):await subject.turn(Coordinator(settings,node_runtime()),pool,client=client)


@pytest.mark.asyncio
async def test_supervised_backend_cancellation_is_a_restartable_failure_and_signal_stop_is_clean(settings,monkeypatch):
    execution=grants(settings)
    handlers={}
    loop=asyncio.get_running_loop()
    monkeypatch.setattr(loop,'add_signal_handler',lambda number,callback:handlers.__setitem__(number,callback))
    monkeypatch.setattr(loop,'remove_signal_handler',lambda number:handlers.pop(number,None))
    class LostFence:
        async def step(self,*args,**kwargs):
            asyncio.current_task().cancel();await asyncio.sleep(0)
    monkeypatch.setattr(subject,'startup',lambda settings:LostFence())
    with pytest.raises(RuntimeError,match='execution_fence_lost'):await subject.serve(execution)
    assert not handlers
    class OperatorStop:
        async def step(self,*args,**kwargs):
            handlers[subject.signal.SIGTERM]();await asyncio.sleep(0)
    monkeypatch.setattr(subject,'startup',lambda settings:OperatorStop())
    await subject.serve(execution)
    assert not handlers


def install_guard():
    source=Path('deploy/install.sh').read_text()
    return re.search(r"<<'SQL'\n(DO \$\$ BEGIN.*?END \$\$;)\nSQL",source,re.S)[1]


@pytest.mark.asyncio
async def test_actual_authority_boolean_and_collection_installer_refuse_active_funded_even_without_positions(settings,monkeypatch):
    from test_activation import ready_fixture
    settings,authority,_,_,release,_,_,_,_=await ready_fixture(settings,monkeypatch)
    from test_wallet_ledger import WALLET as actual_wallet
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT collection_health()->'execution_protection_required'").fetchone()==(False,)
        conn.execute(install_guard())
    authority.activate(actual_wallet,uuid.uuid4(),1,release,'1000000000')
    authority.restrict(actual_wallet,uuid.uuid4(),2,'halted')
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT collection_health()->'execution_protection_required'").fetchone()==(True,)
        with pytest.raises(psycopg.errors.RaiseException,match='flat disabled funded handover'):
            with conn.transaction():conn.execute(install_guard())
    authority.restrict(actual_wallet,uuid.uuid4(),3,'disabled')
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT collection_health()->'execution_protection_required'").fetchone()==(False,)
        conn.execute(install_guard())


def test_actual_unattributed_held_assets_require_monitoring_and_block_install_with_zero_capital(database):
    from peritus.execution.wallet_ledger_store import LedgerStore
    from test_wallet_ledger import WALLET as actual_wallet,anchor,packet,BLOCK,proof
    store=LedgerStore(database);store.create(actual_wallet,anchor(),'a'*64)
    raw=packet();receipt=store.retain(actual_wallet,raw,BLOCK,0)
    applied=store.append(actual_wallet,uuid.uuid4(),{'kind':'apply','receipt_id':receipt})
    assert applied['result']['applied']
    final=store.append(actual_wallet,uuid.uuid4(),{'kind':'finalize','receipt_id':receipt,'proof':proof(raw)})
    assert not final['state']['pending'] and final['state']['positions']
    with psycopg.connect(database) as conn:
        assert conn.execute('SELECT count(*) FROM execution_intent').fetchone()==(0,)
        assert conn.execute('SELECT authorized_capital FROM control').fetchone()==(0,)
        assert conn.execute("SELECT collection_health()->'execution_protection_required'").fetchone()==(True,)
        with pytest.raises(psycopg.errors.RaiseException,match='Preserve held wallet protection'):
            with conn.transaction():conn.execute(install_guard())


def test_collection_install_guard_supports_pre_funded_schema(database):
    # Isolated old-schema fixture: this is a rolled-back metadata compatibility
    # check, never a migration rollback or destruction of production originals.
    with psycopg.connect(database) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP TABLE execution_wallet_book CASCADE');conn.execute('DROP TABLE execution_intent CASCADE')
        conn.execute(install_guard());conn.rollback()


@pytest.mark.parametrize('change',[
    {'database_dsn':'dbname=peritus user=peritus_executor host=remote.invalid'},
    {'database_dsn':'dbname=peritus user=peritus_executor host=/var/run/postgresql options=-crole=postgres'},
    {'database_dsn':'dbname=peritus user=peritus_executor host=/var/run/postgresql password=public-fixture'},
    {'signer_keypair_file':Path('/unread-private-key')},{'deepseek_api_key':SecretStr('public-fixture')},
    {'config_file':Path('/caller/config.toml')},{'data_dir':Path('/caller/data')},
    {'trading_wallet_address':''}])
def test_installed_component_configuration_refuses_caller_routes_keys_and_extra_credentials_before_io(change):
    subject.configuration(fixed())
    with pytest.raises((RuntimeError,ValueError)):subject.configuration(fixed().model_copy(update=change))


def test_preflight_refuses_developer_source_or_wrong_os_identity_without_reading_a_key(monkeypatch,tmp_path):
    monkeypatch.setattr(subject.os,'geteuid',lambda:0)
    from types import SimpleNamespace
    monkeypatch.setattr(subject.pwd,'getpwnam',lambda name:SimpleNamespace(pw_uid=1001 if name=='peritus_executor' else 1002))
    with pytest.raises(RuntimeError,match='os_identity'):subject.startup(fixed())
    # Metadata refusal uses lstat: even an innocuous link is not administrator source.
    path=tmp_path/'not-installed';path.write_text('public fixture')
    with pytest.raises(RuntimeError,match='administrator_metadata'):subject.administrator(path)
    link=tmp_path/'linked';link.symlink_to(path)
    with pytest.raises(RuntimeError,match='administrator_metadata'):subject.administrator(link)


def test_explicit_check_only_entry_never_enters_loop_and_unknown_arguments_are_refused(monkeypatch,capsys):
    from peritus import settings as configuration
    value=fixed();checks=[]
    monkeypatch.setattr(configuration,'load_settings',lambda:value)
    monkeypatch.setattr(subject,'startup',lambda settings:checks.append(settings))
    async def forbidden(*args):raise AssertionError('Preflight cannot enter the provider/signer loop')
    monkeypatch.setattr(subject,'serve',forbidden)
    monkeypatch.setattr(subject.sys,'argv',['executor','--check']);subject.main()
    assert checks==[value]
    report=json.loads(capsys.readouterr().out)
    assert report=={'version':'execution_preflight_v1','metadata_and_permissions_verified':True,
        'provider_acceptance_verified':False,'signing_authorized':False,'submission_authorized':False,'trading_authorized':False}
    monkeypatch.setattr(subject.sys,'argv',['executor','--caller-command'])
    with pytest.raises(SystemExit,match='Executor unavailable'):subject.main()
    assert checks==[value]


@pytest.mark.parametrize('fault',['missing','stale','future','refused','healthy'])
def test_independent_monitor_requires_execution_only_when_exposure_or_authority_requires_it(fault):
    settings=fixed();now=datetime.now(timezone.utc);h=healthy(now)
    services={name:{'updated_at':now,'state':state} for name,(_,state) in monitor.SERVICES.items()}
    services['collection_integrity']={'updated_at':now,'state':'waiting'}
    assert monitor.failures(settings,h,services,HOST,now)=={}
    h['execution_protection_required']=True
    if fault!='missing':services['execution_runtime']={'updated_at':now,'state':'observing'}
    if fault=='stale':services['execution_runtime']['updated_at']=now-timedelta(seconds=301)
    if fault=='future':services['execution_runtime']['updated_at']=now+timedelta(seconds=6)
    if fault=='refused':services['execution_runtime']['state']='attention'
    assert ('monitor_execution_runtime' in monitor.failures(settings,h,services,HOST,now))==(fault!='healthy')


def test_fixed_entry_and_service_are_disabled_keyless_and_collection_install_refuses_active_work():
    unit=Path('deploy/peritus-executor.service').read_text();install=Path('deploy/install.sh').read_text()
    assert '[Install]' not in unit and 'ConditionPathExists=/etc/peritus/funded-services-approved' in unit
    assert 'User=peritus_executor' in unit and 'LimitCORE=0' in unit and 'StateDirectory=peritus/execution' in unit
    assert 'execution_supervision' not in install and 'executor-permissions.sql' not in install
    assert install.index('Recover original execution intents')<install.index('systemctl stop "$peritus_funded_unit"')<install.index('rsync -a')
    done=subprocess.run([str(node_runtime()),'transactions/src/executor.ts'],capture_output=True,
        env={'PERITUS_SIGNER_KEYPAIR_FILE':'/private-fixture','DEEPSEEK_API_KEY':'private-fixture'})
    assert done.returncode==2 and done.stderr==b'Executor unavailable.\n' and not done.stdout
    spec=importlib.util.spec_from_file_location('executor_prepare',Path('deploy/configure.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    environment=module.executor_environment({'PERITUS_CONFIG_FILE':'/fixture/config','PERITUS_DATA_DIR':'/fixture/data'},
        {'PERITUS_SIGNER_KEYPAIR_FILE':'/private-fixture','DEEPSEEK_API_KEY':'private-fixture','JUPITER_API_KEY':'public-fixture'})
    assert set(environment)=={'PERITUS_CONFIG_FILE','PERITUS_DATA_DIR','PERITUS_DATABASE_DSN',
        'PERITUS_TRADING_WALLET_ADDRESS','JUPITER_API_KEY','HELIUS_API_KEY'}
    assert 'private-fixture' not in json.dumps(environment)
