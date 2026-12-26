"""Trusted fixed coordinator endpoint; no model/code executes in this process."""
import asyncio
from contextlib import asynccontextmanager
import os
import pwd
import signal

import psycopg

from peritus.research.files import canonical
from peritus.research import tools,tool_wire as wire
from peritus.research.local_rpc import LocalServer,endpoint as local_endpoint

MAX_CONNECTIONS=8


class Broker(LocalServer):
    def __init__(self,pool,settings,agent_uid):
        super().__init__(agent_uid);self.pool=pool;self.settings=settings

    def connection_limit(self):return MAX_CONNECTIONS

    async def handle(self,reader,writer):
        try:
            if wire.peer_uid(writer)!=self.agent_uid:return
            try:
                raw=await wire.read(reader,wire.REQUEST_LIMIT)
                envelope=wire.Envelope.model_validate_json(canonical(raw),strict=True)
            except (ValueError,TimeoutError):return  # No accepted identity; disclose no input or exception.
            reply={'version':wire.VERSION,'call_id':str(envelope.call_id),'status':'busy','result':None,'code':'tool_busy'}
            if not self.active and not self.stopping:
                self.active=True
                try:
                    if envelope.request.action in ('register_candidate','submit_run'):
                        raise ValueError('Model peers require grounded serial admission')
                    async with asyncio.timeout(30):
                        result=await tools.call(self.pool,self.settings,envelope.call_id,envelope.request.model_dump(mode='json'),cycle_id=envelope.cycle_id)
                    reply.update(status='completed',result=result,code=None)
                except tools.ContextTooLarge as exc:
                    reply.update(status='rejected',code='context_too_large',result_bytes=exc.size)
                except (ValueError,psycopg.errors.CheckViolation,psycopg.errors.RaiseException,
                    psycopg.errors.ForeignKeyViolation):
                    reply.update(status='rejected',code='policy_rejected')
                except Exception:
                    # No SQL, filesystem paths, report fragments or provider text
                    # in failure replies. An uncertain commit reuses the call ID.
                    reply.update(status='unavailable',code='tool_unavailable')
                finally:self.active=False
            await wire.write(writer,reply,wire.REPLY_LIMIT)
        except (OSError,ValueError,TimeoutError):pass
        finally:await wire.close(writer)

@asynccontextmanager
async def endpoint(pool,settings,path,agent_uid):
    """Only trusted startup code selects the endpoint and process identities."""
    async with local_endpoint(Broker(pool,settings,agent_uid),path,wire.REQUEST_LIMIT) as broker:yield broker


async def serve(settings):
    """Manual-only prepared service. No enable/install action is performed here."""
    from peritus.db import make_pool
    from peritus.operations.boundary import check
    evaluator=pwd.getpwnam('peritus_evaluator');agent=pwd.getpwnam('peritus_agent')
    if os.geteuid()!=evaluator.pw_uid:raise RuntimeError('Tool broker requires the evaluator OS identity')
    report=await asyncio.to_thread(check,settings)
    if report['state']!='passed':raise RuntimeError('Tool broker requires a passing capture boundary preflight')
    async with make_pool(settings.database_dsn) as pool:
        await pool.wait(timeout=5)
        async with pool.connection() as conn:
            row=await (await conn.execute('SELECT current_user AS identity')).fetchone()
            if row['identity']!='peritus_evaluator':raise RuntimeError('Tool broker requires the evaluator SQL identity')
        async with endpoint(pool,settings,wire.SOCKET_PATH,agent.pw_uid):
            loop=asyncio.get_running_loop();done=asyncio.Event()
            for signum in (signal.SIGTERM,signal.SIGINT):loop.add_signal_handler(signum,done.set)
            try:await done.wait()
            finally:
                for signum in (signal.SIGTERM,signal.SIGINT):loop.remove_signal_handler(signum)
