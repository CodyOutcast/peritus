"""Mock HTTP protocol checks only; coupled financial fixtures live in signer admission."""
from datetime import datetime,timedelta,timezone
import json
import uuid

import httpx
import pytest

from peritus.execution.sender import Sender


@pytest.mark.asyncio
@pytest.mark.parametrize('kind,expected',[
    ('accepted','accepted'),('rejected','rejected'),('wrong_signature','unknown'),('wrong_id','unknown'),
    ('duplicate','unknown'),('nonfinite','unknown'),('redirect','unknown'),('oversized','unknown'),
    ('encoded','unknown'),('timeout','unknown'),('http_error','unknown'),('malformed','unknown'),('backoff','unknown')])
async def test_response_identity_bounds_fail_closed_and_never_retry_or_expose_provider_text(kind,expected):
    identity=uuid.uuid4();row={'event_id':identity,'call_deadline':datetime.now(timezone.utc)+timedelta(seconds=2),
        'request':{'jsonrpc':'2.0','id':str(identity),'method':'sendTransaction','params':['labeled_fixture',{}]}}
    calls=[];secret='untrusted_provider_error_do_not_retain'
    def respond(request):
        calls.append(request);body={'jsonrpc':'2.0','id':str(identity),'result':'original_signature'}
        if kind=='wrong_signature':body['result']='other_signature'
        if kind=='wrong_id':body['id']='other_request'
        if kind=='rejected':body={'jsonrpc':'2.0','id':str(identity),'error':{'code':-32002,'message':secret}}
        if kind=='duplicate':return httpx.Response(200,content='{"jsonrpc":"2.0","id":"'+str(identity)+'","result":"original_signature","result":"other"}')
        if kind=='nonfinite':return httpx.Response(200,content='{"value":NaN}')
        if kind=='redirect':return httpx.Response(302,headers={'Location':'https://invalid.example/secret'},text=secret)
        if kind=='oversized':return httpx.Response(200,content=b'x'*8193)
        if kind=='encoded':return httpx.Response(200,headers={'Content-Encoding':'unsupported'},content=secret)
        if kind=='timeout':raise httpx.ReadTimeout(secret)
        if kind=='http_error':return httpx.Response(503,text=secret)
        if kind=='backoff':return httpx.Response(429,headers={'Retry-After':'30'},text=secret)
        if kind=='malformed':return httpx.Response(200,text=secret)
        return httpx.Response(200,json=body)
    sender=object.__new__(Sender)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond),follow_redirects=True) as client:
        result=await sender.exchange(client,row,'original_signature')
    assert result[0]==expected and len(calls)==1
    assert secret not in json.dumps(result)
    if kind=='backoff':assert result[4]==30


@pytest.mark.asyncio
async def test_async_rpc_pool_preserves_role_options_and_enforces_UTC_and_finite_timeout(database):
    from psycopg.conninfo import make_conninfo
    from peritus.db import make_pool
    dsn=make_conninfo(database,options='-c role=pg_database_owner -c timezone=Asia/Shanghai -c statement_timeout=90000')
    async with make_pool(dsn) as pool:
        async with pool.connection() as conn:
            row=await (await conn.execute("SELECT current_user AS who,current_setting('TimeZone') AS zone,current_setting('statement_timeout') AS timeout")).fetchone()
            assert row=={'who':'pg_database_owner','zone':'UTC','timeout':'5s'}
