"""Disabled keyless supervised executor over the one original-wallet coordinator.

Installed startup checks metadata and original grants before any provider I/O.
Only the independent signer can read a key. Collection never starts this unit.
"""
import asyncio
import json
import os
from pathlib import Path
import pwd
import signal
import stat
import sys

import httpx
import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from peritus.db import make_pool
from peritus.execution.activation import ActivationStore
from peritus.execution.coordinator import Coordinator
from peritus.execution.signer_client import SignerClient
from peritus.execution.jupiter import public_key
from peritus.operations.execution_control import installed,PROJECT
from peritus.operations.signer import NODE,database_identity

DATA=Path('/var/lib/peritus')
MARKER=Path('/etc/peritus/funded-services-approved')
ENVIRONMENT=Path('/etc/peritus/executor.env')
CADENCE=5
READ=set('''control service_status execution_control_event strategy_release strategy_qualification
 strategy_revalidation research_run_job research_job_result execution_intent execution_journal
 execution_signing execution_target execution_risk_book execution_risk_event execution_wallet_book
 execution_wallet_event execution_wallet_receipt execution_acceptance execution_semantics_review
 execution_final_simulation execution_simulation_attempt execution_account_probe execution_program_probe
 execution_program_data jupiter_request jupiter_build_operation snapshot_round artifact coverage_gap
 execution_sender_attempt execution_chain_observation execution_source_review provider_cursor'''.split())
INSERT=set('''execution_wallet_receipt execution_wallet_event execution_chain_observation execution_intent
 execution_target jupiter_build_operation execution_account_probe execution_program_probe execution_program_data
 execution_simulation_attempt execution_final_simulation execution_acceptance execution_journal execution_risk_event
 execution_sender_attempt provider_cursor'''.split())
UPDATE={
 'control':{'updated_at'},'execution_intent':{'sequence','head_hash','phase'},
 'execution_risk_book':{'sequence','head_hash'},'execution_wallet_book':{'sequence','head_hash'},
 'jupiter_request':{'id'},'execution_account_probe':{'state','error_code','packet','packet_hash','report','report_hash'},
 'execution_program_probe':{'state','error_code','packet','packet_hash','report','report_hash'},
 'execution_simulation_attempt':{'state','error_code','diagnostic','diagnostic_hash'},
 'execution_final_simulation':{'state','error_code','diagnostic','diagnostic_hash'},
 'execution_sender_attempt':{'state','result_event_id','http_status','response_hash','error_code','retry_after_seconds'},
 'provider_cursor':{'details','updated_at'}}
FUNCTIONS=('collection_round_identity(uuid)','execution_target_valid(public.execution_target)',
 'execution_signing_valid(public.execution_signing)','execution_signed_wire_valid(jsonb)',
 'execution_sender_attempt_valid(public.execution_sender_attempt)','execution_chain_observation_valid(public.execution_chain_observation)',
 'reserve_jupiter_build(uuid,text)','finish_jupiter_build(uuid,text,integer,text,boolean,double precision,boolean,jsonb,text)',
 'record_execution_supervision(text,boolean,boolean)')


def database_permissions(conn):
    """Check effective column grants too; a table REVOKE cannot remove them."""
    rows=conn.execute('''SELECT c.oid,c.relname,a.attnum,a.attname,
      has_column_privilege(c.oid,a.attnum,'SELECT') AS read,
      has_column_privilege(c.oid,a.attnum,'INSERT') AS insert,
      has_column_privilege(c.oid,a.attnum,'UPDATE') AS update,
      has_column_privilege(c.oid,a.attnum,'REFERENCES') AS reference
      FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
      WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')''').fetchall()
    seen=set();columns={}
    for row in rows:
        table=row['relname'];name=row['attname'];seen.add(table);columns.setdefault(table,set()).add(name)
        if (row['read']!=(table in READ) or row['insert']!=(table in INSERT)
            or row['update']!=(name in UPDATE.get(table,set())) or row['reference']):return False
    if not (READ|INSERT|set(UPDATE))<=seen:return False
    if any(not names<=columns[table] for table,names in UPDATE.items()):return False
    if conn.execute('''SELECT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')
        AND has_table_privilege(c.oid,'DELETE,TRUNCATE,TRIGGER,MAINTAIN')) AS value''').fetchone()['value']:return False
    if conn.execute('''SELECT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE CASE WHEN n.nspname='public' AND c.relkind='S'
        THEN has_sequence_privilege(c.oid,'USAGE,SELECT,UPDATE') ELSE false END) AS value''').fetchone()['value']:return False
    for name in FUNCTIONS:
        if not conn.execute('SELECT has_function_privilege(%s,\'EXECUTE\') AS value',('public.'+name,)).fetchone()['value']:return False
    # No other SECURITY DEFINER function may bridge to private/owner power.
    allowed={conn.execute('SELECT %s::regprocedure::oid AS oid',('public.'+name,)).fetchone()['oid'] for name in FUNCTIONS}
    privileged=conn.execute('''SELECT p.oid FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
      WHERE n.nspname='public' AND p.prosecdef AND has_function_privilege(p.oid,'EXECUTE')''').fetchall()
    return all(row['oid'] in allowed for row in privileged)


def administrator(path,*,private=False):
    for current in (path,*path.parents):
        info=current.lstat()
        if (not (stat.S_ISREG(info.st_mode) if current==path and not current.is_dir() else stat.S_ISDIR(info.st_mode))
            or info.st_uid!=0 or info.st_mode&0o022):raise RuntimeError('executor_administrator_metadata_required')
        if current==path and private and (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode)!=0o600):
            raise RuntimeError('executor_private_component_metadata_required')


def configuration(settings):
    dsn=conninfo_to_dict(settings.database_dsn)
    if (set(dsn)-{'dbname','user','host','port'} or dsn.get('dbname')!='peritus'
        or dsn.get('user')!='peritus_executor' or dsn.get('host')!='/var/run/postgresql'
        or dsn.get('port','5432')!='5432'):raise RuntimeError('executor_fixed_peer_database_required')
    if settings.config_file!=PROJECT/'config/application.toml' or settings.data_dir!=DATA:
        raise RuntimeError('executor_fixed_installed_configuration_required')
    public_key(settings.trading_wallet_address)
    if settings.signer_keypair_file is not None:raise RuntimeError('executor_keyless_configuration_required')
    forbidden=('deepinfra_api_key','deepseek_api_key','unifuncs_api_key','cos_secret_id','cos_secret_key',
      'cos_security_token','dashboard_password_hash','dashboard_session_secret','monitor_alert_url','monitor_heartbeat_url')
    if any(getattr(settings,name).get_secret_value() for name in forbidden):raise RuntimeError('executor_component_credentials_required')
    if not all(getattr(settings,name).get_secret_value() for name in ('helius_api_key','jupiter_api_key')):
        raise RuntimeError('executor_provider_configuration_required')


def startup(settings):
    """Metadata/SQL preflight only; no key, socket request or provider health call."""
    configuration(settings)
    executor=pwd.getpwnam('peritus_executor');signer=pwd.getpwnam('peritus_signer')
    if os.geteuid()!=executor.pw_uid or executor.pw_uid in (0,signer.pw_uid):raise RuntimeError('executor_os_identity_required')
    engineering=installed()
    administrator(NODE);administrator(MARKER,private=True);administrator(ENVIRONMENT,private=True);administrator(DATA)
    private=DATA/'execution';info=private.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=executor.pw_uid or stat.S_IMODE(info.st_mode)!=0o700:
        raise RuntimeError('executor_private_state_metadata_required')
    source=private/'source'
    if source.exists() or source.is_symlink():
        info=source.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=executor.pw_uid or stat.S_IMODE(info.st_mode)!=0o700:
            raise RuntimeError('executor_private_source_metadata_required')
    coordinator=Coordinator(settings,NODE,SignerClient(signer.pw_uid))
    with psycopg.connect(settings.database_dsn,row_factory=dict_row,connect_timeout=3) as conn:
        conn.execute("SET LOCAL statement_timeout='5s'")
        if not database_identity(conn,'peritus_executor') or not database_permissions(conn):
            raise RuntimeError('executor_database_boundary_required')
        coordinator.settlement.guards(conn)
        root=ActivationStore.root(conn)
        if root['execution_wallet'] not in (None,settings.trading_wallet_address):raise RuntimeError('executor_original_owner_wallet_required')
        if root['execution_engineering_hash'] not in (None,engineering):raise RuntimeError('executor_source_review_handover_required')
    return coordinator


async def report(pool,value):
    # Never copy provider replies, wallet/position amounts, errors or arbitrary
    # child results into public status/incident delivery.
    async with pool.connection() as conn:
        await conn.execute('SELECT record_execution_supervision(%s,%s,%s)',
          (value['state'],value.get('protection_blocked') is True,value.get('protection_exhausted') is True))


async def turn(coordinator,pool,*,client=None):
    try:value=await coordinator.step(pool,client=client)
    except ValueError:value={'state':'refused'}
    await report(pool,value)
    return value


async def supervise(coordinator,pool,*,client=None):
    await report(pool,{'state':'starting'})
    while True:
        await turn(coordinator,pool,client=client)
        await asyncio.sleep(CADENCE)


async def serve(settings):
    coordinator=startup(settings)
    task=asyncio.current_task();loop=asyncio.get_running_loop()
    stopping=False
    def stop():
        nonlocal stopping
        stopping=True;task.cancel()
    for signum in (signal.SIGTERM,signal.SIGINT):loop.add_signal_handler(signum,stop)
    try:
        async with make_pool(settings.database_dsn) as pool,httpx.AsyncClient(timeout=10,trust_env=False,follow_redirects=False) as client:
            await pool.wait(timeout=5)
            await supervise(coordinator,pool,client=client)
    except asyncio.CancelledError:
        if not stopping:raise RuntimeError('executor_execution_fence_lost') from None
    finally:
        for signum in (signal.SIGTERM,signal.SIGINT):loop.remove_signal_handler(signum)


def main():
    from peritus.settings import load_settings
    try:
        if sys.argv[1:] not in ([],['--check']):raise ValueError('executor_fixed_entry_arguments_required')
        settings=load_settings()
        if sys.argv[1:]:
            startup(settings)
            print(json.dumps({'version':'execution_preflight_v1','metadata_and_permissions_verified':True,
                'provider_acceptance_verified':False,'signing_authorized':False,'submission_authorized':False,'trading_authorized':False}))
        else:asyncio.run(serve(settings))
    except (Exception,asyncio.CancelledError):
        raise SystemExit('Executor unavailable; inspect reviewed service metadata and original evidence.') from None


if __name__=='__main__':main()
