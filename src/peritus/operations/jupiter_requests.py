"""Shared durable request allowance. Unknown attempts never refund usage."""
import asyncio
from datetime import datetime,timezone
import hashlib
import json
import math

import httpx
from psycopg.errors import RaiseException
from psycopg.types.json import Jsonb
from pydantic import BaseModel,ConfigDict,Field,model_validator

from peritus.execution.jupiter import retry_after
from peritus.research.files import canonical


class JupiterPolicy(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,strict=True)
    requests_per_minute:int=Field(ge=1,le=30)
    background_per_minute:int=Field(ge=0,le=29)
    daily_limit:int=Field(ge=1,le=100000)
    background_daily_limit:int=Field(ge=0,le=99999)
    monthly_limit:int=Field(ge=1,le=3000000)
    background_monthly_limit:int=Field(ge=0,le=2999999)

    @model_validator(mode='after')
    def headroom(self):
        if any(a>=b for a,b in ((self.background_per_minute,self.requests_per_minute),
            (self.background_daily_limit,self.daily_limit),(self.background_monthly_limit,self.monthly_limit))):
            raise ValueError('Capture request headroom is required')
        return self

    @property
    def digest(self):return hashlib.sha256(canonical(self.model_dump())).hexdigest()


def install_policy(conn,policy):
    """Owner-only migration synchronization; config is the versioned authority."""
    conn.execute('SELECT pg_advisory_xact_lock(71933515)')
    conn.execute('INSERT INTO jupiter_policy(hash,policy) VALUES(%s,%s) ON CONFLICT DO NOTHING',
        (policy.digest,Jsonb(policy.model_dump())))
    conn.execute('''INSERT INTO jupiter_gate(singleton,policy_hash) VALUES(true,%s)
        ON CONFLICT(singleton) DO UPDATE SET policy_hash=excluded.policy_hash''',(policy.digest,))


class JupiterDeferred(RuntimeError):
    pass


def rate_hint(headers,status,now=None):
    """Return a finite wait or a latched pause for unusable provider guidance."""
    now=now or datetime.now(timezone.utc);wait=None;paused=False
    if 'Retry-After' in headers:
        wait=retry_after(headers.get('Retry-After'),now)
        paused=wait is None
    remaining=headers.get('x-ratelimit-remaining')
    try:empty=remaining is not None and int(remaining)<=0
    except (ValueError,OverflowError):empty=False;paused=True
    if status==429 or empty:
        reset=headers.get('x-ratelimit-reset')
        if reset is not None:
            try:
                seconds=float(reset)-now.timestamp()
                if not math.isfinite(seconds):raise ValueError()
                wait=max(wait or 0,seconds,1)
            except (ValueError,OverflowError):paused=True
        else:wait=max(wait or 0,1)
    if wait is not None and wait>86400:wait=None;paused=True
    return {'wait_seconds':wait,'paused':paused}


class Requests:
    def __init__(self,settings,pool):
        self.settings,self.pool=settings,pool
        self.policy=JupiterPolicy.model_validate(settings.policy['jupiter'])

    async def reserve(self,category,operation_id=None):
        if category not in ('price','check','build'):raise ValueError('Unknown Jupiter request category')
        function='reserve_jupiter_'+category
        parameters=(operation_id,self.policy.digest) if category=='build' else (self.policy.digest,)
        slots='%s,%s' if category=='build' else '%s'
        try:
            async with self.pool.connection() as conn:
                row=await (await conn.execute(f'SELECT * FROM {function}({slots})',parameters)).fetchone()
            return row  # Reservation and quota increment committed before I/O.
        except RaiseException as exc:
            code=exc.diag.message_primary
            if not code or not code.startswith('jupiter_'):code='jupiter_reservation_refused'
            raise JupiterDeferred(code) from None

    async def finish(self,request,state,*,http_status=None,error_code=None,retryable=False,
                     hint=None,evidence=None):
        hint=hint or {'wait_seconds':None,'paused':False}
        common=(request['id'],state,http_status,error_code)
        category=request['category']
        if category=='build':
            values=common+(retryable,hint['wait_seconds'],hint['paused'],
                Jsonb(evidence.model_dump(mode='json')) if evidence else None,evidence.digest if evidence else None)
            slots=','.join(['%s']*9)
        else:
            values=common+(hint['wait_seconds'],hint['paused']);slots=','.join(['%s']*6)
        async with self.pool.connection() as conn:
            await conn.execute(f'SELECT finish_jupiter_{category}({slots})',values)

    async def get(self,category,client,params):
        """One fixed Price or explicit smoke request; no arbitrary destination."""
        if category not in ('price','check'):raise ValueError('Build requests require admitted order execution')
        endpoint='https://api.jup.ag/price/v3' if category=='price' else 'https://api.jup.ag/swap/v2/build'
        request=await self.reserve(category)
        code=None;status=None;hint=None
        try:
            remaining=(request['call_deadline']-datetime.now(timezone.utc)).total_seconds()
            if remaining<=0:raise TimeoutError()
            async with asyncio.timeout(min(2 if category=='price' else 10,remaining)):
                headers={'Accept-Encoding':'identity'}
                key=self.settings.jupiter_api_key.get_secret_value()
                if key:headers['x-api-key']=key
                async with client.stream('GET',endpoint,params=params,headers=headers,follow_redirects=False,
                    timeout=2 if category=='price' else 10) as response:
                    status=response.status_code;hint=rate_hint(response.headers,status)
                    if status!=200:raise JupiterDeferred('jupiter_http_'+str(status))
                    if response.headers.get('Content-Encoding','identity')!='identity':raise JupiterDeferred('jupiter_encoded_response')
                    body=bytearray();limit=65536 if category=='price' else 262144
                    length=response.headers.get('Content-Length')
                    if length is not None and (not length.isascii() or not length.isdecimal() or int(length)>limit):
                        raise JupiterDeferred('jupiter_response_limit')
                    async for chunk in response.aiter_bytes():
                        if len(body)+len(chunk)>limit:raise JupiterDeferred('jupiter_response_limit')
                        body.extend(chunk)
                    if length is not None and len(body)!=int(length):raise JupiterDeferred('jupiter_length_mismatch')
            await self.finish(request,'succeeded',http_status=status,hint=hint)
            return {'request_id':str(request['id']),'body':bytes(body)}
        except asyncio.CancelledError:
            await asyncio.shield(self.finish(request,'unknown',http_status=status,error_code='interrupted',hint=hint))
            raise
        except (httpx.HTTPError,TimeoutError,JupiterDeferred) as exc:
            code=str(exc) if isinstance(exc,JupiterDeferred) else 'jupiter_transport_failure'
            await self.finish(request,'failed' if isinstance(exc,JupiterDeferred) else 'unknown',
                http_status=status,error_code=code,hint=hint)
            raise JupiterDeferred(code) from None
