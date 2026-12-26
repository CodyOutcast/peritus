"""Bounded Linux-local research tool protocol; no database or credential access."""
import asyncio
import os
from pathlib import Path
import socket
import stat
import struct
from typing import Literal
from uuid import UUID

from pydantic import Field,model_validator

from peritus.research.files import canonical
from peritus.research.model_protocol import json_object
from peritus.research.tool_contracts import Request,ToolRequest

VERSION='research_tools_v1'
REQUEST_LIMIT=17000
REPLY_LIMIT=49152
SOCKET_PATH=Path('/run/peritus-tools/research.sock')


class WireError(ValueError):
    pass


class Envelope(Request):
    version:Literal['research_tools_v1']=VERSION
    call_id:UUID
    request:ToolRequest
    cycle_id:UUID|None=None


class Reply(Request):
    version:Literal['research_tools_v1']=VERSION
    call_id:UUID
    status:Literal['completed','rejected','unavailable','busy']
    result:dict|None=None
    code:Literal['request_rejected','policy_rejected','tool_unavailable','tool_busy','context_too_large']|None=None
    result_bytes:int|None=Field(default=None,gt=48000,le=2147483647,exclude_if=lambda v:v is None)

    @model_validator(mode='after')
    def consistent(self):
        if (self.code=='context_too_large')!=(self.result_bytes is not None):
            raise ValueError('Inconsistent context size')
        if self.status=='completed':
            if self.result is None or self.code is not None:raise ValueError('Missing tool result')
        elif self.result is not None or self.code not in {
            'rejected':('request_rejected','policy_rejected','context_too_large'),
            'unavailable':('tool_unavailable',),'busy':('tool_busy',)}[self.status]:
            raise ValueError('Inconsistent tool reply')
        return self


def peer_uid(writer):
    connection=writer.get_extra_info('socket')
    if connection is None or connection.family!=socket.AF_UNIX:raise WireError('Local authenticated socket required')
    try:
        _,uid,_=struct.unpack('3i',connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize('3i')))
    except (OSError,struct.error):raise WireError('Local peer credentials unavailable') from None
    return uid


def directory(path,owner):
    parent=Path(path).parent
    info=parent.lstat()
    if (not parent.is_absolute() or not stat.S_ISDIR(info.st_mode) or info.st_uid!=owner
        or stat.S_IMODE(info.st_mode) not in (0o700,0o750)
        or any(name in ('system.posix_acl_access','system.posix_acl_default') for name in os.listxattr(parent))):
        raise WireError('Tool socket directory is not private and owner-controlled')
    return info


async def read(reader,limit,timeout=5):
    try:
        async with asyncio.timeout(timeout):
            size=struct.unpack('!I',await reader.readexactly(4))[0]
            if not 1<=size<=limit:raise WireError('Tool frame exceeds bound')
            data=await reader.readexactly(size)
            # Exactly one request/reply per half-closed connection. Neither
            # pipelined frames nor ignored trailing text may trigger an action.
            if await reader.read(1):raise WireError('Trailing tool frame data')
            return json_object(data)
    except (asyncio.IncompleteReadError,TimeoutError):raise WireError('Incomplete tool frame') from None


async def write(writer,value,limit,timeout=5):
    data=canonical(value)
    if not 1<=len(data)<=limit:raise WireError('Tool frame exceeds bound')
    async with asyncio.timeout(timeout):
        writer.write(struct.pack('!I',len(data))+data)
        if not writer.can_write_eof():raise WireError('Local half-close unavailable')
        writer.write_eof()
        await writer.drain()


async def close(writer):
    writer.close()
    try:
        async with asyncio.timeout(1):await writer.wait_closed()
    except (OSError,TimeoutError):pass
