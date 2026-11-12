import asyncio
import json
import time
from datetime import timedelta

import httpx
from psycopg.types.json import Jsonb


class RPCError(RuntimeError):
    pass


class RPCBudgetExceeded(RPCError):
    def __init__(self,message,*,scope=None,resumes_at=None):
        super().__init__(message)
        self.details={'reason':'rpc_budget','budget_scope':scope,
            'resumes_at':resumes_at.isoformat() if resumes_at else None}


class RPCReservationDeclined(RPCError):
    """The caller's durable work reservation is no longer eligible."""


class ReadOnlyRPC:
    allowed={"getGenesisHash","getSlot","getTransaction","getAccountInfo","getMultipleAccounts","getSignaturesForAddress"}

    def __init__(self,settings,pool,client=None,category='background',*,maximum_response_bytes=16*1024**2):
        if category not in ('background','market','reconciliation','execution'):raise RPCError('Unknown RPC allowance category')
        if type(maximum_response_bytes) is not int or not 1024<=maximum_response_bytes<=16*1024**2:
            raise RPCError('Invalid RPC response bound')
        self.settings,self.pool=settings,pool
        self.client=client or httpx.AsyncClient(timeout=20,follow_redirects=False,trust_env=False)
        self.owned=client is None
        self.category=category
        self.maximum_response_bytes=maximum_response_bytes
        if not hasattr(pool,'peritus_rpc_gate'):
            pool.peritus_rpc_gate={'lock':asyncio.Lock(),'last_call':0}
        self.gate=pool.peritus_rpc_gate

    async def close(self):
        if self.owned: await self.client.aclose()

    async def call(self,method,params,*,reserve=None):
        wallet_reads={'getTokenAccountsByOwner','getBlock','getSignatureStatuses','getBlockHeight'}
        if method not in self.allowed and not (self.category=='execution' and method in wallet_reads):
            raise RPCError("RPC method is outside the read-only allowlist")
        key=self.settings.helius_api_key.get_secret_value()
        if not key: raise RPCError("HELIUS_API_KEY is missing")
        policy=self.settings.policy["capture"]
        async with self.gate['lock']:
            async with self.pool.connection() as conn:
                await conn.execute("SELECT pg_advisory_xact_lock(71933505)")
                now=(await (await conn.execute('SELECT clock_timestamp() AS now')).fetchone())['now']
                day=now.strftime("helius_rpc_%Y-%m-%d")
                month=now.strftime("helius_rpc_%Y-%m-")
                row=await (await conn.execute("""SELECT
                    coalesce(sum((details->>'calls')::integer) FILTER(WHERE source=%s),0) AS daily,
                    coalesce(sum((details->>'background_calls')::integer) FILTER(WHERE source=%s),0) AS background,
                    coalesce(sum((details->>'reconciliation_calls')::integer) FILTER(WHERE source=%s),0) AS reconciliation,
                    coalesce(sum((details->>'execution_calls')::integer) FILTER(WHERE source=%s),0) AS execution,
                    coalesce(sum((details->>'calls')::integer),0) AS monthly
                    FROM provider_cursor WHERE source LIKE %s""",(day,day,day,day,month+"%"))).fetchone()
                midnight=now.replace(hour=0,minute=0,second=0,microsecond=0)
                resets=midnight+timedelta(days=1)
                if row["monthly"]>=policy["rpc_monthly_limit"]:
                    resets=(midnight.replace(day=28)+timedelta(days=4)).replace(day=1)
                    raise RPCBudgetExceeded('Monthly RPC allowance exhausted',scope='monthly',resumes_at=resets)
                if row["daily"]>=policy["rpc_daily_limit"]:
                    raise RPCBudgetExceeded('Daily RPC allowance exhausted',scope='daily',resumes_at=resets)
                if self.category!='market' and row['background']>=policy['verification_daily_limit']:
                    raise RPCBudgetExceeded('Background allowance exhausted; preserve minute sampling',scope='background',resumes_at=resets)
                # Reserve reconciliation's existing share inside the same total.
                # Verification must not spend the allowance needed to close gaps.
                reserved=min(policy['reconciliation_daily_limit'],max(0,policy['verification_daily_limit']-1))
                if (self.category=='background' and row['background']-row['reconciliation']
                    >=policy['verification_daily_limit']-reserved):
                    raise RPCBudgetExceeded('Verification share exhausted; preserve reconciliation',scope='verification',resumes_at=resets)
                if self.category=='reconciliation' and row['reconciliation']>=policy['reconciliation_daily_limit']:
                    raise RPCBudgetExceeded('Reconciliation allowance exhausted; preserve verification',scope='reconciliation',resumes_at=resets)
                if self.category=='execution' and row['execution']>=policy['execution_daily_limit']:
                    raise RPCBudgetExceeded('Execution observation allowance exhausted; preserve native collection',scope='execution',resumes_at=resets)
                # Work and quota commit together before any possible submission.
                # A local allowance refusal never consumes the caller's attempt.
                # The callback must use only this transaction, without I/O.
                if reserve is not None and not await reserve(conn):
                    raise RPCReservationDeclined('RPC work reservation is no longer eligible')
                await conn.execute("""INSERT INTO provider_cursor(source,details) VALUES(%s,%s)
                    ON CONFLICT(source) DO UPDATE SET details=jsonb_set(provider_cursor.details,'{calls}',
                    to_jsonb((provider_cursor.details->>'calls')::integer+1)),updated_at=now()""",(day,Jsonb({"calls":1})))
                if self.category!='market':
                    await conn.execute("UPDATE provider_cursor SET details=jsonb_set(details,'{background_calls}',to_jsonb(coalesce((details->>'background_calls')::integer,0)+1)) WHERE source=%s",(day,))
                if self.category=='reconciliation':
                    await conn.execute("UPDATE provider_cursor SET details=jsonb_set(details,'{reconciliation_calls}',to_jsonb(coalesce((details->>'reconciliation_calls')::integer,0)+1)) WHERE source=%s",(day,))
                if self.category=='execution':
                    await conn.execute("UPDATE provider_cursor SET details=jsonb_set(details,'{execution_calls}',to_jsonb(coalesce((details->>'execution_calls')::integer,0)+1)) WHERE source=%s",(day,))
            await asyncio.sleep(max(0,policy["rpc_interval_seconds"]-(time.monotonic()-self.gate['last_call'])))
            self.gate['last_call']=time.monotonic()
        # Bound before allocating/parsing a provider response. Never include
        # authenticated URLs, arbitrary error bodies or metadata in exceptions.
        try:
            async with self.client.stream('POST',"https://mainnet.helius-rpc.com/?api-key="+key,
                json={"jsonrpc":"2.0","id":1,"method":method,"params":params},
                headers={'Accept-Encoding':'identity'},follow_redirects=False) as response:
                if response.status_code!=200:raise RPCError(f'RPC HTTP {response.status_code}')
                if response.headers.get('Content-Encoding','identity')!='identity':raise RPCError('RPC encoded response refused')
                length=response.headers.get('Content-Length')
                if length is not None and (not length.isascii() or not length.isdecimal() or int(length)>self.maximum_response_bytes):
                    raise RPCError('RPC response exceeds bound')
                raw=bytearray()
                async for chunk in response.aiter_bytes():
                    if len(raw)+len(chunk)>self.maximum_response_bytes:raise RPCError('RPC response exceeds bound')
                    raw.extend(chunk)
                if length is not None and len(raw)!=int(length):raise RPCError('RPC response length mismatch')
            def unique(pairs):
                result={}
                for name,value in pairs:
                    if name in result:raise ValueError('duplicate')
                    result[name]=value
                return result
            def invalid(_):raise ValueError('nonfinite')
            body=json.loads(raw,object_pairs_hook=unique,parse_constant=invalid)
            if not isinstance(body,dict) or 'error' in body or 'result' not in body:raise RPCError('RPC result unavailable')
            return body['result']
        except RPCError:raise
        except (httpx.HTTPError,ValueError,TypeError,KeyError,RecursionError):raise RPCError('RPC transport or schema failure') from None
