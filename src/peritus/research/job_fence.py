"""Dedicated research singleton connection with bounded lock-loss supervision."""
import asyncio
from contextlib import asynccontextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg.conninfo import conninfo_to_dict

LOCK=71933506
PLANNER_LOCK=71933507
LOOKAHEAD_COMPUTE_LOCK=71933555
# Native integrity may run during long research, but never while its original
# capture files are evicted. Retention holds both locks; readers hold either.
CAPTURE_CACHE_LOCK=71933554
RETRYABLE=('Interrupted','WorkerFailure','ResourcePreempted')


class FenceLost(RuntimeError):
    pass


class Fence:
    def __init__(self,connection,*,observer=None,namespace=None,key=LOCK):
        self.connection=connection;self.lost=False;self.namespace=namespace;self.key=key
        self.observer=observer or connection
        self.owner_pid=connection.info.backend_pid
        self.scope_check=None;self.failure_code=None

    async def probe(self,conn,timeout):
        async with asyncio.timeout(timeout):
            row=await (await conn.execute('''SELECT EXISTS(SELECT FROM pg_locks WHERE locktype='advisory'
                AND pid=%s AND classid=%s::bigint::oid AND objid=%s::bigint::oid AND objsubid=%s AND granted) AS held''',
                (self.owner_pid,self.namespace or 0,self.key if self.key>=0 else self.key+2**32,2 if self.namespace is not None else 1))).fetchone()
            if not row['held']:raise FenceLost('Research singleton is no longer held')

    async def check(self,*,background=False):
        if self.lost:raise FenceLost('Research singleton connection lost')
        conn=self.observer if background else self.connection
        phase='lock_probe'
        try:
            try:
                await self.probe(conn,5 if background else 2)
            except (TimeoutError,psycopg.errors.QueryCanceled):
                # One slow observer reply under I/O pressure does not establish
                # lock loss. A second probe must confirm the exact owner; every
                # foreground mutation still requires its own immediate check.
                if not background or conn.closed:
                    raise
                await self.probe(conn,3)
            if self.scope_check is not None:
                phase='admission'
                async with asyncio.timeout(10):await self.scope_check(conn)
        except psycopg.errors.InFailedSqlTransaction:
            # A rejected statement retains the session/advisory lock. The
            # foreground transaction owns rollback; this is not fence loss.
            # Keep probing so backend loss still cancels a stalled transaction.
            raise
        except Exception as exc:
            self.failure_code=phase+'_'+type(exc).__name__
            self.lost=True
            raise FenceLost('Research singleton connection lost') from None

    async def execute(self,*args,**kwargs):
        await self.check();return await self.connection.execute(*args,**kwargs)

    async def commit(self):await self.check()

    async def watch(self,owner):
        try:
            while True:
                await asyncio.sleep(.25)
                try:await self.check(background=True)
                except psycopg.errors.InFailedSqlTransaction:continue
        except asyncio.CancelledError:pass
        except Exception:
            self.lost=True;owner.cancel()


@asynccontextmanager
async def planning_fence(dsn):
    """Start planning beside the sole worker only during isolated compute."""
    async with singleton(dsn,key=PLANNER_LOCK) as guard:
        if guard is None:
            yield None,False
            return
        conn=guard.connection
        original=(await (await conn.execute('SELECT pg_try_advisory_lock(%s) AS held',(LOCK,))).fetchone())['held']
        if not original:
            marker=await (await conn.execute('''SELECT EXISTS(
                SELECT FROM pg_locks l JOIN pg_locks m ON m.pid=l.pid AND m.database=l.database
                WHERE l.database=(SELECT oid FROM pg_database WHERE datname=current_database())
                  AND l.locktype='advisory' AND m.locktype='advisory'
                  AND l.classid=0 AND m.classid=0 AND l.objsubid=1 AND m.objsubid=1
                  AND l.objid=%s AND m.objid=%s AND l.granted AND m.granted) AS held''',
                (LOCK,LOOKAHEAD_COMPUTE_LOCK))).fetchone()
            if not marker['held']:
                yield None,False
                return
        try:
            yield guard,not original
        finally:
            # An idle planner borrowed the worker lock. Wait for PostgreSQL
            # to release it before returning to the scheduler. A client close
            # alone leaves a race with the next worker's nonblocking claim.
            if original and not conn.closed:
                try:
                    async with asyncio.timeout(2):
                        await conn.execute('SELECT pg_advisory_unlock(%s)',(LOCK,))
                except (psycopg.Error,TimeoutError):
                    await conn.close()


@asynccontextmanager
async def compute_lookahead(guard,enabled):
    if not enabled:
        yield
        return
    await guard.execute('SELECT pg_advisory_lock(%s)',(LOOKAHEAD_COMPUTE_LOCK,))
    try:
        yield
    finally:
        if not guard.lost and not guard.connection.closed:
            async with asyncio.timeout(2):
                await guard.connection.execute('SELECT pg_advisory_unlock(%s)',(LOOKAHEAD_COMPUTE_LOCK,))


@asynccontextmanager
async def singleton(dsn,*,namespace=None,key=LOCK,statement_timeout=2000):
    options=conninfo_to_dict(dsn).get('options','')+f' -c statement_timeout={int(statement_timeout)} -c timezone=UTC'
    connection=await psycopg.AsyncConnection.connect(dsn,autocommit=True,row_factory=dict_row,
        connect_timeout=5,options=options.strip())
    watcher=None;observer=None;locked=False
    try:
        params=(namespace,key) if namespace is not None else (key,)
        slots='%s,%s' if namespace is not None else '%s'
        locked=(await (await connection.execute('SELECT pg_try_advisory_lock('+slots+') AS held',params)).fetchone())['held']
        if not locked:yield None;return
        # A full catalog write can occupy the owner connection for seconds.
        # Supervise its actual backend from another session instead of queuing
        # a short heartbeat behind that legitimate bounded write.
        observer=await psycopg.AsyncConnection.connect(dsn,autocommit=True,row_factory=dict_row,
            connect_timeout=5,options=(conninfo_to_dict(dsn).get('options','')+' -c statement_timeout=5000 -c timezone=UTC').strip())
        fence=Fence(connection,observer=observer,namespace=namespace,key=key);watcher=asyncio.create_task(fence.watch(asyncio.current_task()))
        yield fence
    finally:
        if watcher:
            watcher.cancel();await asyncio.gather(watcher,return_exceptions=True)
        if observer:await observer.close()
        try:
            if locked and not connection.closed:
                async with asyncio.timeout(2):await connection.execute('SELECT pg_advisory_unlock('+slots+')',params)
        except Exception:pass
        finally:await connection.close()
