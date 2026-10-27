"""Agent-side typed inference client; no database pool or provider keys."""
import asyncio
from dataclasses import dataclass
from pathlib import Path
import pwd
import stat
from uuid import UUID

from peritus.research.files import canonical
from peritus.research.model_contracts import Contract
from peritus.research import inference_wire as protocol,tool_wire as wire


class InferenceUnavailable(RuntimeError):
    """Keep the original operation ID/input after an unknown reply loss."""


@dataclass(frozen=True)
class InferenceClient:
    path:Path
    server_uid:int

    @classmethod
    def local(cls):return cls(protocol.SOCKET_PATH,pwd.getpwnam('peritus_model').pw_uid)

    async def source(self,operation_id,payload,*,cycle_id,decision):
        request=protocol.WebEnvelope.model_validate_json(canonical({'operation_id':str(operation_id),'cycle_id':str(cycle_id),
            'decision':decision,'request':payload}),strict=True)
        writer=None
        try:
            wire.directory(self.path,self.server_uid);info=self.path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=self.server_uid or stat.S_IMODE(info.st_mode)!=0o660:
                raise wire.WireError('Web inference socket identity rejected')
            async with asyncio.timeout(protocol.CALL_TIMEOUT+30):
                reader,writer=await asyncio.open_unix_connection(self.path,limit=protocol.REPLY_LIMIT)
                if wire.peer_uid(writer)!=self.server_uid:raise wire.WireError('Web broker peer rejected')
                await wire.write(writer,request.model_dump(mode='json'),protocol.REQUEST_LIMIT)
                reply=protocol.WebReply.model_validate_json(canonical(await wire.read(reader,protocol.REPLY_LIMIT,
                    timeout=protocol.CALL_TIMEOUT+10)),strict=True)
                if reply.operation_id!=request.operation_id:raise wire.WireError('Web reply identity changed')
                return reply.model_dump(mode='json')
        except (OSError,ValueError,TimeoutError):raise InferenceUnavailable('Original web operation reply unavailable') from None
        finally:
            if writer is not None:await wire.close(writer)

    async def complete(self,operation_id:UUID,messages,*,contract='tool_decision',profile='research',max_tokens=None,cycle_id=None,decision=None):
        request=protocol.Envelope.model_validate_json(canonical({'operation_id':str(operation_id),'messages':messages,
            'contract':contract,'profile':profile,'max_tokens':max_tokens,
            'cycle_id':str(cycle_id) if cycle_id is not None else None,'decision':decision}),strict=True)
        writer=None
        try:
            wire.directory(self.path,self.server_uid);info=self.path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=self.server_uid or stat.S_IMODE(info.st_mode)!=0o660:
                raise wire.WireError('Inference socket identity rejected')
            async with asyncio.timeout(protocol.CALL_TIMEOUT+30):
                reader,writer=await asyncio.open_unix_connection(self.path,limit=protocol.REPLY_LIMIT)
                if wire.peer_uid(writer)!=self.server_uid:raise wire.WireError('Inference server peer rejected')
                await wire.write(writer,request.model_dump(mode='json'),protocol.REQUEST_LIMIT)
                raw=await wire.read(reader,protocol.REPLY_LIMIT,timeout=protocol.CALL_TIMEOUT+10)
                reply=protocol.Reply.model_validate_json(canonical(raw),strict=True)
                if reply.operation_id!=request.operation_id or reply.contract!=request.contract:raise wire.WireError('Inference reply identity changed')
                if reply.status=='completed':
                    reviewed=Contract(protocol.CONTRACTS[request.contract])
                    if reply.provenance.response_contract_hash!=reviewed.identity or reply.provenance.profile!=request.profile:
                        raise wire.WireError('Inference response contract changed')
                    if reviewed.validate(canonical(reply.result).decode())!=reply.result:raise wire.WireError('Inference result structure changed')
                return reply.model_dump(mode='json')
        except (OSError,ValueError,TimeoutError):
            raise InferenceUnavailable('Inference reply unavailable; retain the same operation ID and input') from None
        finally:
            if writer is not None:await wire.close(writer)
