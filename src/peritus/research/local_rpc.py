"""Owner-controlled local socket lifecycle shared by fixed trusted brokers."""
import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import socket
import stat

from peritus.research import tool_wire as wire

MAX_CONNECTIONS=8


class LocalServer:
    def __init__(self,agent_uid):
        self.agent_uid=agent_uid;self.tasks=set();self.active=False;self.stopping=False

    def accept(self,reader,writer):
        if self.stopping or len(self.tasks)>=self.connection_limit():writer.close();return
        task=asyncio.create_task(self.handle(reader,writer))
        self.tasks.add(task);task.add_done_callback(self.tasks.discard)

    def connection_limit(self):return MAX_CONNECTIONS

    async def stop(self):
        self.stopping=True;tasks=list(self.tasks)
        for task in tasks:task.cancel()
        if tasks:await asyncio.gather(*tasks,return_exceptions=True)


@asynccontextmanager
async def endpoint(server,path,request_limit):
    path=Path(path);wire.directory(path,os.geteuid())
    if path.exists() or path.is_symlink():raise wire.WireError('Existing local endpoint is not replaced')
    connection=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);identity=None;listener=None
    try:
        connection.bind(str(path));info=path.lstat();identity=(info.st_dev,info.st_ino)
        os.chmod(path,0o660);connection.setblocking(False);connection.listen(8)
        listener=await asyncio.start_unix_server(server.accept,sock=connection,limit=request_limit,cleanup_socket=False)
        yield server
    finally:
        server.stopping=True
        if listener is not None:listener.close()
        else:connection.close()
        await server.stop()
        if listener is not None:await listener.wait_closed()
        try:
            info=path.lstat()
            if identity==(info.st_dev,info.st_ino) and stat.S_ISSOCK(info.st_mode):path.unlink()
        except FileNotFoundError:pass
