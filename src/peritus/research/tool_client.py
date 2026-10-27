"""Model-side fixed tool client: no evaluator pool, raw files, SQL or keys."""
import asyncio
from dataclasses import dataclass
from pathlib import Path
import pwd
import stat
from uuid import UUID

from peritus.research.files import canonical
from peritus.research import tool_wire as wire


class ToolUnavailable(RuntimeError):
    """A reply may have been lost after commit. Resume the SAME call ID."""


@dataclass(frozen=True)
class ToolClient:
    path:Path
    server_uid:int

    @classmethod
    def local(cls):return cls(wire.SOCKET_PATH,pwd.getpwnam('peritus_evaluator').pw_uid)

    async def call(self,call_id:UUID,payload,*,cycle_id=None):
        envelope=wire.Envelope.model_validate_json(canonical({'call_id':str(call_id),'request':payload,
            'cycle_id':str(cycle_id) if cycle_id is not None else None}),strict=True)
        writer=None
        try:
            wire.directory(self.path,self.server_uid)
            info=self.path.lstat()
            if (not stat.S_ISSOCK(info.st_mode) or info.st_uid!=self.server_uid
                or stat.S_IMODE(info.st_mode)!=0o660):raise wire.WireError('Tool socket identity rejected')
            async with asyncio.timeout(42):
                reader,writer=await asyncio.open_unix_connection(self.path,limit=wire.REPLY_LIMIT)
                if wire.peer_uid(writer)!=self.server_uid:raise wire.WireError('Tool server peer rejected')
                await wire.write(writer,envelope.model_dump(mode='json'),wire.REQUEST_LIMIT)
                raw=await wire.read(reader,wire.REPLY_LIMIT,timeout=36)
                reply=wire.Reply.model_validate_json(canonical(raw),strict=True)
                if reply.call_id!=envelope.call_id:raise wire.WireError('Tool reply identity changed')
                if reply.status=='completed':
                    result=reply.result
                    if (result.get('action')!=envelope.request.action or result.get('trading_authorized') is not False
                        or result.get('qualification_eligible') is not False):raise wire.WireError('Tool reply scope rejected')
                return reply.model_dump(mode='json')
        except (OSError,ValueError,TimeoutError):
            raise ToolUnavailable('Tool reply unavailable; retain the same call ID and input') from None
        finally:
            if writer is not None:await wire.close(writer)
