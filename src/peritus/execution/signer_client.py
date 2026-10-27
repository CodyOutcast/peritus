"""Executor-only mutually authenticated local signer transport; no key/RPC."""
import asyncio
from pathlib import Path
import stat

from peritus.operations.signer import REQUEST,REQUEST_LIMIT,REPLY_LIMIT,SOCKET
from peritus.research import tool_wire as wire
from peritus.research.files import canonical


class SignerUnavailable(ValueError):pass


class SignerClient:
    def __init__(self,server_uid,path=SOCKET):self.server_uid=server_uid;self.path=Path(path)

    async def call(self,value):
        request=REQUEST.validate_json(canonical(value));writer=None
        try:
            wire.directory(self.path,self.server_uid);info=self.path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=self.server_uid or stat.S_IMODE(info.st_mode)!=0o660:
                raise SignerUnavailable('signer_endpoint_metadata_refused')
            async with asyncio.timeout(20):
                reader,writer=await asyncio.open_unix_connection(self.path,limit=REPLY_LIMIT)
                if wire.peer_uid(writer)!=self.server_uid:raise SignerUnavailable('signer_server_peer_refused')
                await wire.write(writer,request.model_dump(mode='json'),REQUEST_LIMIT)
                reply=await wire.read(reader,REPLY_LIMIT,timeout=15)
            if (set(reply)!={'version','status','result'} or reply['version']!='execution_signer_v1'
                or reply['status'] not in ('completed','busy','rejected','unavailable')):raise ValueError()
            result=reply['result']
            if reply['status']=='completed':
                if (not isinstance(result,dict) or result.get('trading_authorized') is not False
                    or result.get('submission_authorized') is not False):raise ValueError()
                if request.action=='sign' and result.get('event_id')!=str(request.event_id):raise ValueError()
            elif result is not None:raise ValueError()
            return reply
        except (OSError,ValueError,TimeoutError):raise SignerUnavailable('signer_unavailable_recover_original_ids') from None
        finally:
            if writer is not None:await wire.close(writer)
