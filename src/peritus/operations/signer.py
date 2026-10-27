"""Disabled private signer endpoint. Original IDs only; no network/key in RPC.

The TypeScript entry point launches this fixed installed module under its own
OS identity with a cleared component environment. Collection never starts it.
"""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
import os
from pathlib import Path
import pwd
import signal
import stat
from typing import Annotated,Literal
import uuid

from pydantic import Field,TypeAdapter
import psycopg
from psycopg.rows import dict_row

from peritus.execution.jupiter import Record
from peritus.execution.signing import SigningStore
from peritus.execution.targets import TargetStore
from peritus.research import tool_wire as wire
from peritus.research.files import canonical
from peritus.research.local_rpc import LocalServer,endpoint as local_endpoint

SOCKET=Path('/run/peritus-signer/signer.sock')
NODE=Path('/opt/peritus/node/bin/node')
REQUEST_LIMIT=1024
REPLY_LIMIT=16384


class Sign(Record):
    version:Literal['execution_signer_v1']='execution_signer_v1'
    action:Literal['sign']
    event_id:uuid.UUID
    intent_id:uuid.UUID
    final_id:uuid.UUID


class Target(Record):
    version:Literal['execution_signer_v1']='execution_signer_v1'
    action:Literal['record_target']
    release_id:uuid.UUID
    decision_at:datetime


REQUEST=TypeAdapter(Annotated[Sign|Target,Field(discriminator='action')])


class Server(LocalServer):
    def __init__(self,settings,executor_uid,store):
        super().__init__(executor_uid);self.settings=settings;self.executor_uid=executor_uid;self.store=store

    def connection_limit(self):return 2

    async def handle(self,reader,writer):
        try:
            if wire.peer_uid(writer)!=self.executor_uid:return
            try:request=REQUEST.validate_json(canonical(await wire.read(reader,REQUEST_LIMIT)))
            except (ValueError,TimeoutError):return
            reply={'version':'execution_signer_v1','status':'busy','result':None}
            if not self.active and not self.stopping:
                self.active=True
                try:
                    # Keep this one finite synchronous owner transaction in the
                    # signer process. Cancelling an asyncio worker thread cannot
                    # stop its key operation and would release its active fence.
                    # A disconnected caller recovers the original event after
                    # commit; it cannot start a concurrent signing attempt.
                    if isinstance(request,Sign):
                        result=self.store.sign(request.intent_id,request.final_id,request.event_id)
                    else:result=TargetStore(self.settings).record(request.release_id,request.decision_at)
                    reply.update(status='completed',result=result)
                except ValueError:reply.update(status='rejected')
                except Exception:reply.update(status='unavailable')
                finally:self.active=False
            await wire.write(writer,reply,REPLY_LIMIT)
        except (OSError,ValueError,TimeoutError):pass
        finally:await wire.close(writer)


@asynccontextmanager
async def endpoint(settings,path,executor_uid,store):
    async with local_endpoint(Server(settings,executor_uid,store),path,REQUEST_LIMIT) as server:yield server


def database_identity(conn,identity):
    """Read-only metadata over the exact role selected by peer authentication."""
    row=conn.execute('''SELECT current_user AS identity,session_user AS session_identity,
        rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls
        FROM pg_roles WHERE rolname=current_user''').fetchone()
    if (row is None or row['identity']!=identity or row['session_identity']!=identity
        or any(row[k] for k in ('rolsuper','rolcreatedb','rolcreaterole','rolreplication','rolbypassrls'))):return False
    membership=conn.execute('''SELECT EXISTS(SELECT FROM pg_roles r WHERE r.rolname<>current_user
        AND pg_has_role(current_user,r.oid,'MEMBER')) AS value''').fetchone()['value']
    if membership:return False
    if conn.execute("SELECT has_schema_privilege(current_user,'public','CREATE') AS value").fetchone()['value']:return False
    return True


def database_boundary(conn,identity='peritus_signer'):
    if not database_identity(conn,identity):return False
    for table,permission in (('execution_intent','SELECT'),('execution_journal','SELECT,INSERT'),
        ('execution_signing','SELECT,INSERT'),('execution_target','SELECT,INSERT'),('execution_risk_event','SELECT,INSERT'),
        ('execution_risk_book','SELECT'),('execution_wallet_book','SELECT'),('execution_wallet_event','SELECT'),
        ('execution_wallet_receipt','SELECT'),('execution_source_review','SELECT'),('execution_acceptance','SELECT'),('execution_semantics_review','SELECT')):
        for required in permission.split(','):
            if not conn.execute('SELECT has_table_privilege(current_user,%s,%s) AS value',(table,required)).fetchone()['value']:return False
    for table,permission in (('execution_source_review','INSERT'),('execution_control_event','INSERT'),('execution_semantics_review','INSERT'),
        ('execution_wallet_event','INSERT'),('execution_wallet_receipt','INSERT'),('research_run_job','INSERT,UPDATE'),
        ('llm_request','SELECT,INSERT'),('model_operation','SELECT,INSERT'),('snapshot_round','INSERT,UPDATE')):
        if conn.execute('SELECT has_table_privilege(current_user,%s,%s) AS value',(table,permission)).fetchone()['value']:return False
    for name in ('authorized_capital','execution_mode','execution_envelope','execution_wallet','execution_release_id',
        'execution_revision','execution_engineering_hash','execution_head_hash'):
        if conn.execute("SELECT has_column_privilege(current_user,'control',%s,'UPDATE') AS value",(name,)).fetchone()['value']:return False
    for table,names in (('control',('updated_at',)),('execution_intent',('sequence','head_hash','phase')),
        ('execution_risk_book',('sequence','head_hash')),('execution_wallet_book',('sequence',))):
        for name in names:
            if not conn.execute('SELECT has_column_privilege(current_user,%s,%s,\'UPDATE\') AS value',(table,name)).fetchone()['value']:return False
    for function in ('public.collection_round_identity(uuid)','public.execution_target_valid(public.execution_target)',
        'public.execution_signing_valid(public.execution_signing)','public.execution_signed_wire_valid(jsonb)'):
        if not conn.execute("SELECT has_function_privilege(current_user,%s,'EXECUTE') AS value",(function,)).fetchone()['value']:return False
    return True


def startup(settings):
    """Metadata/source/pinned-runtime checks only; never reads key contents."""
    from peritus.operations.execution_control import installed
    signer=pwd.getpwnam('peritus_signer');executor=pwd.getpwnam('peritus_executor')
    if os.geteuid()!=signer.pw_uid or signer.pw_uid in (0,executor.pw_uid):raise RuntimeError('signer_os_identity_required')
    installed()
    for path in (NODE,*NODE.parents):
        info=path.lstat()
        if path.is_symlink() or info.st_uid!=0 or info.st_mode&0o022:raise RuntimeError('signer_administrator_node_required')
    if settings.signer_keypair_file is None or not settings.trading_wallet_address:raise RuntimeError('signer_configuration_required')
    marker=Path('/etc/peritus/funded-services-approved').lstat()
    if not stat.S_ISREG(marker.st_mode) or marker.st_uid!=0 or stat.S_IMODE(marker.st_mode)!=0o600:
        raise RuntimeError('signer_reviewed_service_approval_required')
    key=settings.signer_keypair_file.lstat()
    if not stat.S_ISREG(key.st_mode) or key.st_uid!=signer.pw_uid or stat.S_IMODE(key.st_mode)!=0o600 or key.st_nlink!=1:
        raise RuntimeError('signer_private_key_file_metadata_required')
    with psycopg.connect(settings.database_dsn,row_factory=dict_row,connect_timeout=3) as conn:
        if not database_boundary(conn):raise RuntimeError('signer_database_boundary_required')
    return executor.pw_uid,SigningStore(settings,NODE,settings.signer_keypair_file)


async def serve(settings):
    executor_uid,store=startup(settings)
    async with endpoint(settings,SOCKET,executor_uid,store):
        done=asyncio.Event();loop=asyncio.get_running_loop()
        for signum in (signal.SIGTERM,signal.SIGINT):loop.add_signal_handler(signum,done.set)
        try:await done.wait()
        finally:
            for signum in (signal.SIGTERM,signal.SIGINT):loop.remove_signal_handler(signum)


def main():
    from peritus.settings import load_settings
    try:asyncio.run(serve(load_settings()))
    except Exception:
        # Arbitrary SQL/filesystem/provider text and key contents stay out of logs.
        raise SystemExit('Signer unavailable; inspect reviewed local metadata and original state.') from None


if __name__=='__main__':main()
