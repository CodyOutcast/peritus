"""Dedicated research singleton connection with bounded lock-loss supervision."""
import asyncio
from contextlib import asynccontextmanager

import psycopg
from psycopg.rows import dict_row

LOCK=71933506


class FenceLost(RuntimeError):
    pass


class Fence:
    def __init__(self,connection):self.connection=connection;self.lost=False

    async def check(self):
        if self.lost:raise FenceLost('Research singleton connection lost')
        try:
            async with asyncio.timeout(2):
                row=await (await self.connection.execute('''SELECT EXISTS(SELECT FROM pg_locks WHERE locktype='advisory'
                    AND pid=pg_backend_pid() AND classid=0 AND objid=%s AND objsubid=1 AND granted) AS held''',(LOCK,))).fetchone()
                if not row['held']:raise FenceLost('Research singleton is no longer held')
        except psycopg.errors.InFailedSqlTransaction:
            # A rejected statement retains the session/advisory lock. The
            # foreground transaction owns rollback; this is not fence loss.
            # Keep probing so backend loss still cancels a stalled transaction.
            raise
        except Exception:
            self.lost=True
            raise FenceLost('Research singleton connection lost') from None

    async def execute(self,*args,**kwargs):
        await self.check();return await self.connection.execute(*args,**kwargs)

    async def commit(self):await self.check()

    async def watch(self,owner):
        try:
            while True:
                await asyncio.sleep(.25)
                try:await self.check()
                except psycopg.errors.InFailedSqlTransaction:continue
        except asyncio.CancelledError:pass
        except Exception:
            self.lost=True;owner.cancel()


@asynccontextmanager
async def singleton(dsn):
    connection=await psycopg.AsyncConnection.connect(dsn,autocommit=True,row_factory=dict_row,
        connect_timeout=5,options='-c statement_timeout=2000 -c timezone=UTC')
    watcher=None;locked=False
    try:
        locked=(await (await connection.execute('SELECT pg_try_advisory_lock(%s) AS held',(LOCK,))).fetchone())['held']
        if not locked:yield None;return
        fence=Fence(connection);watcher=asyncio.create_task(fence.watch(asyncio.current_task()))
        yield fence
    finally:
        if watcher:
            watcher.cancel();await asyncio.gather(watcher,return_exceptions=True)
        try:
            if locked and not connection.closed:
                async with asyncio.timeout(2):await connection.execute('SELECT pg_advisory_unlock(%s)',(LOCK,))
        except Exception:pass
        finally:await connection.close()
