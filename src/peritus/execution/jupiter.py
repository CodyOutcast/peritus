"""One bounded unsigned /build attempt. Schema evidence grants no fill authority.

The durable caller must admit an order, reserve provider allowance and persist
each attempt before calling. This module has no retries, signer or send method.
Instructions remain quarantined until independently decoded and simulated.
"""
import asyncio
import base64
from contextlib import AsyncExitStack
from datetime import datetime,timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import math
import time
from typing import Annotated,Literal
from uuid import UUID

import httpx
from pydantic import BaseModel,ConfigDict,Field,SecretStr,AfterValidator,model_validator
from solders.pubkey import Pubkey

from peritus.data.solana import AMM,PUMP,SOL,USDC
from peritus.research.files import canonical

ENDPOINT='https://api.jup.ag/swap/v2/build'
VERSION='jupiter-v2-build-evidence-v1'
MAX_RESPONSE_BYTES=262144
U64=2**64-1


class BuildError(RuntimeError):
    def __init__(self,code,*,retryable=False,retry_after_seconds=None):
        super().__init__(code)
        self.code,self.retryable,self.retry_after_seconds=code,retryable,retry_after_seconds


def public_key(value):
    if str(Pubkey.from_string(value))!=value:raise ValueError('Noncanonical public key')
    return value


def raw_amount(value):
    if not value.isascii() or not value.isdecimal() or str(int(value))!=value or not 0<int(value)<=U64:
        raise ValueError('Invalid positive raw amount')
    return value


def instruction_data(value):
    decoded=base64.b64decode(value,validate=True)
    if len(decoded)>16384 or base64.b64encode(decoded).decode()!=value:raise ValueError('Invalid instruction data')
    return value


Address=Annotated[str,Field(min_length=32,max_length=44),AfterValidator(public_key)]
Amount=Annotated[str,Field(min_length=1,max_length=20),AfterValidator(raw_amount)]
Identity=Annotated[str,Field(pattern='^[0-9a-f]{64}$')]
Units=Annotated[int,Field(strict=True,gt=0,le=U64)]


class Record(BaseModel):
    model_config=ConfigDict(frozen=True,extra='forbid',strict=True)


def canonical_pool(mint):
    base=Pubkey.from_string(mint)
    authority=Pubkey.find_program_address([b'pool-authority',bytes(base)],Pubkey.from_string(PUMP))[0]
    return str(Pubkey.find_program_address([b'pool',bytes(2),bytes(authority),bytes(base),bytes(Pubkey.from_string(SOL))],
        Pubkey.from_string(AMM))[0])


class BuildOrder(Record):
    operation_id:UUID
    order_id:UUID
    source_hash:Identity
    config_hash:Identity
    wallet:Address
    mint:Address
    pool:Address
    side:Literal['buy','sell']
    amount:Units
    minimum_output:Units
    slippage_bps:Annotated[int,Field(strict=True,ge=0,le=300)]
    decision_at:datetime
    not_before:datetime
    expires_at:datetime
    # Locally appended Sender transfer, never Jupiter's /submit tipAmount.
    # Omitting zero preserves original order JSON/digests for immutable readers.
    sender_tip_lamports:int=Field(default=0,strict=True,ge=0,le=100000000,exclude_if=lambda value:value==0)

    @model_validator(mode='after')
    def bounds(self):
        from peritus.execution import sender_contract
        sender_contract.instruction(self)
        clocks=(self.decision_at,self.not_before,self.expires_at)
        if any(t.tzinfo is None or t.utcoffset().total_seconds()!=0 for t in clocks):raise ValueError('UTC clocks required')
        if not self.decision_at<=self.not_before<self.expires_at or (self.expires_at-self.decision_at).total_seconds()>120:
            raise ValueError('Invalid bounded quote window')
        if self.mint in (SOL,USDC) or self.pool!=canonical_pool(self.mint):raise ValueError('Canonical SOL PumpSwap leg required')
        if self.side=='buy' and self.slippage_bps>100:raise ValueError('Entry slippage exceeds research ceiling')
        return self

    @property
    def digest(self):return hashlib.sha256(canonical(self.model_dump(mode='json'))).hexdigest()

    def parameters(self):
        input_mint,output_mint=(SOL,self.mint) if self.side=='buy' else (self.mint,SOL)
        return {'inputMint':input_mint,'outputMint':output_mint,'amount':str(self.amount),'taker':self.wallet,
            'payer':self.wallet,'slippageBps':str(self.slippage_bps),'transactionVersion':'0',
            'platformFeeBps':'0','maxAccounts':'64','wrapAndUnwrapSol':'true'}


class Account(Record):
    pubkey:Address
    isWritable:bool
    isSigner:bool


class Instruction(Record):
    programId:Address
    accounts:Annotated[list[Account],Field(max_length=64)]
    data:Annotated[str,Field(max_length=21848),AfterValidator(instruction_data)]


class SwapInfo(Record):
    ammKey:Address
    inputMint:Address
    outputMint:Address
    inAmount:Amount
    outAmount:Amount


class Route(Record):
    bps:Literal[10000]
    swapInfo:SwapInfo


class Blockhash(Record):
    blockhash:Annotated[list[Annotated[int,Field(strict=True,ge=0,le=255)]],Field(min_length=32,max_length=32)]
    lastValidBlockHeight:Annotated[int,Field(strict=True,gt=0,le=2**53-1)]


class Build(Record):
    inputMint:Address
    outputMint:Address
    inAmount:Amount
    outAmount:Amount
    otherAmountThreshold:Amount
    swapMode:Literal['ExactIn']
    slippageBps:Annotated[int,Field(strict=True,ge=0,le=300)]
    transactionVersion:Literal[0]
    routePlan:Annotated[list[Route],Field(min_length=1,max_length=1)]
    computeBudgetInstructions:Annotated[list[Instruction],Field(max_length=4)]
    setupInstructions:Annotated[list[Instruction],Field(max_length=8)]
    swapInstruction:Instruction
    cleanupInstruction:Instruction|None
    otherInstructions:Annotated[list[Instruction],Field(max_length=8)]
    addressesByLookupTableAddress:dict[Address,Annotated[list[Address],Field(max_length=256)]]
    blockhashWithMetadata:Blockhash

    def instructions(self):
        return [*self.computeBudgetInstructions,*self.setupInstructions,self.swapInstruction,
            *([self.cleanupInstruction] if self.cleanupInstruction else []),*self.otherInstructions]


def parse_build(payload,order):
    """Project documented fields; never retain opaque server text/URLs/errors.

    Labels/route metadata are assertions, not proof of CPI instructions. Unknown
    instruction bytes stay quarantined even when the reported pool matches.
    """
    try:
        if not isinstance(payload,dict):raise ValueError('Expected object')
        values={key:payload[key] for key in Build.model_fields if key not in ('transactionVersion','addressesByLookupTableAddress')}
        values['transactionVersion']=payload.get('transactionVersion',0)
        values['addressesByLookupTableAddress']=payload['addressesByLookupTableAddress'] or {}
        if type(values['transactionVersion']) is not int:raise ValueError('Invalid transaction version')
        if payload.get('tipInstruction') is not None:raise ValueError('Unexpected tip')
        fee=payload.get('platformFee')
        if fee not in (None,0,{}):raise ValueError('Unexpected platform fee')
        routes=[]
        for route in values['routePlan']:
            if route.get('percent',100)!=100 or type(route['bps']) is not int:raise ValueError('Unsupported split route')
            info=route['swapInfo']
            routes.append({'bps':route['bps'],'swapInfo':{key:info[key] for key in SwapInfo.model_fields}})
        values['routePlan']=routes
        # fetchedAt is provider-claimed timing and never substitutes for our
        # actual receive clock or a separately verified chain slot.
        values['blockhashWithMetadata']={key:payload['blockhashWithMetadata'][key] for key in Blockhash.model_fields}
        build=Build.model_validate(values)
        expected=order.parameters();route=build.routePlan[0].swapInfo
        if (build.inputMint!=expected['inputMint'] or build.outputMint!=expected['outputMint']
            or int(build.inAmount)!=order.amount or build.slippageBps!=order.slippage_bps
            or route.ammKey!=order.pool or route.inputMint!=build.inputMint or route.outputMint!=build.outputMint
            or route.inAmount!=build.inAmount or route.outAmount!=build.outAmount):raise ValueError('Quote binding changed')
        output,minimum=int(build.outAmount),int(build.otherAmountThreshold)
        if not max(order.minimum_output,output*(10000-order.slippage_bps)//10000)<=minimum<=output:
            raise ValueError('Minimum output bound changed')
        if len(build.addressesByLookupTableAddress)>8:raise ValueError('Too many lookup tables')
        if any(a.isSigner and a.pubkey!=order.wallet for ix in build.instructions() for a in ix.accounts):
            raise ValueError('Extra signer')
        return build
    except (ValueError,KeyError,TypeError,OverflowError):
        raise BuildError('invalid_build_contract') from None


class BuildEvidence(Record):
    version:Literal[VERSION]=VERSION
    order_hash:Identity
    request_started_at:datetime
    received_at:datetime
    elapsed_microseconds:Annotated[int,Field(strict=True,ge=0,le=10000000)]
    response_sha256:Identity
    response_bytes:Annotated[int,Field(strict=True,gt=0,le=MAX_RESPONSE_BYTES)]
    build:Build
    instructions_validated:Literal[False]=False
    simulation_verified:Literal[False]=False
    fill_authorized:Literal[False]=False
    signing_authorized:Literal[False]=False

    @model_validator(mode='after')
    def clocks(self):
        if (any(t.tzinfo is None or t.utcoffset().total_seconds()!=0 for t in (self.request_started_at,self.received_at))
            or self.received_at<self.request_started_at):raise ValueError('Invalid build evidence clocks')
        return self

    @property
    def digest(self):return hashlib.sha256(canonical(self.model_dump(mode='json'))).hexdigest()


def retry_after(value,now):
    if not value:return None
    try:
        seconds=float(value) if value.isascii() and value.isdecimal() else (parsedate_to_datetime(value)-now).total_seconds()
        if math.isfinite(seconds) and 0<=seconds<=2**53:return seconds
    except (ValueError,TypeError,OverflowError):pass
    return None


def unique_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('Duplicate JSON key')
        result[key]=value
    return result


def invalid_constant(_):
    raise ValueError('Nonfinite JSON constant')


async def build_once(order,api_key,client=None,*,response_observer=None):
    """Exactly one HTTP attempt; durable retry/admission belongs to the caller."""
    if not isinstance(order,BuildOrder) or not isinstance(api_key,SecretStr) or not api_key.get_secret_value():
        raise BuildError('missing_or_invalid_build_input')
    # Revalidate even a model_copy/model_construct supplied by an internal caller.
    try:order=BuildOrder.model_validate(order.model_dump())
    except ValueError:raise BuildError('missing_or_invalid_build_input') from None
    started=datetime.now(timezone.utc)
    monotonic_start=time.monotonic_ns()
    if not order.not_before<=started<order.expires_at:raise BuildError('outside_quote_window')
    deadline=asyncio.get_running_loop().time()+min(10,(order.expires_at-started).total_seconds())
    try:
        async with AsyncExitStack() as stack:
            if client is None:client=await stack.enter_async_context(httpx.AsyncClient(timeout=10,follow_redirects=False,trust_env=False))
            async with asyncio.timeout_at(deadline):
                async with client.stream('GET',ENDPOINT,params=order.parameters(),
                    headers={'x-api-key':api_key.get_secret_value(),'Accept-Encoding':'identity'},follow_redirects=False,timeout=10) as response:
                    if response_observer is not None:response_observer(response.headers,response.status_code)
                    if response.status_code!=200:
                        backoff_header=response.headers.get('Retry-After')
                        backoff=retry_after(backoff_header,datetime.now(timezone.utc))
                        raise BuildError('build_http_'+str(response.status_code),
                            retryable=response.status_code in (408,429,500,502,503,504)
                                and (backoff_header is None or backoff is not None)
                                and (backoff is None or backoff<(order.expires_at-datetime.now(timezone.utc)).total_seconds()),
                            retry_after_seconds=backoff)
                    if response.headers.get('Content-Encoding','identity')!='identity':raise BuildError('encoded_build_response')
                    if response.headers.get('Content-Type','').split(';',1)[0].lower()!='application/json':raise BuildError('non_json_build_response')
                    length=response.headers.get('Content-Length')
                    if length is not None and (not length.isascii() or not length.isdecimal() or int(length)>MAX_RESPONSE_BYTES):
                        raise BuildError('oversized_build_response')
                    body=bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body)+len(chunk)>MAX_RESPONSE_BYTES:raise BuildError('oversized_build_response')
                        body.extend(chunk)
                    if length is not None and len(body)!=int(length):raise BuildError('build_length_mismatch')
        received=datetime.now(timezone.utc)
        elapsed=(time.monotonic_ns()-monotonic_start)//1000
        if received<started:raise BuildError('invalid_build_clock')
        if elapsed>10000000:raise BuildError('build_transport_failure',retryable=True)
        if received>=order.expires_at:raise BuildError('expired_build_response')
        try:payload=json.loads(body,object_pairs_hook=unique_object,parse_constant=invalid_constant)
        except (ValueError,UnicodeError,RecursionError):raise BuildError('invalid_build_json') from None
        build=parse_build(payload,order)
        return BuildEvidence(order_hash=order.digest,request_started_at=started,received_at=received,
            elapsed_microseconds=elapsed,response_sha256=hashlib.sha256(body).hexdigest(),response_bytes=len(body),build=build)
    except BuildError:raise
    except (httpx.HTTPError,TimeoutError):raise BuildError('build_transport_failure',retryable=True) from None
