import asyncio
from contextlib import asynccontextmanager
import json
from types import SimpleNamespace

from pydantic import SecretStr
import pytest

from peritus.data import collector
from peritus.db import make_pool


@pytest.mark.asyncio
async def test_reconnect_backoff_gap_closure_and_safe_cause_survive_repeated_refusals(settings,monkeypatch):
    settings=settings.model_copy(update={'helius_api_key':SecretStr('')})
    original_asyncio=asyncio;sleeps=[];states=[];connections=0
    async def sleep(seconds):
        sleeps.append(seconds)
        async with make_pool(settings.database_dsn) as pool:
            async with pool.connection() as conn:
                states.append((await (await conn.execute("SELECT details FROM service_status WHERE name='collector'")).fetchone())['details'])
        await original_asyncio.sleep(0)
    @asynccontextmanager
    async def connect(*args,**kwargs):
        nonlocal connections
        connections+=1;number=connections
        assert kwargs['open_timeout']==15 and kwargs['ping_timeout']==20
        if number<3:raise ConnectionRefusedError('private URL or credential must never enter status')
        class Socket:
            reads=0
            async def send(self,value):assert json.loads(value)=={'method':'subscribeMigration'}
            async def recv(self):
                self.reads+=1
                if self.reads==1:return json.dumps({'message':'Successfully subscribed'})
                if number==3:raise ConnectionResetError('private upstream detail')
                raise asyncio.CancelledError()
        yield Socket()
    shim=SimpleNamespace(**{k:getattr(asyncio,k) for k in ('to_thread','wait_for','create_task','gather','CancelledError')},sleep=sleep)
    monkeypatch.setattr(collector,'asyncio',shim)
    monkeypatch.setattr(collector.websockets,'connect',connect)
    monkeypatch.setattr(collector.random,'random',lambda:0)
    with pytest.raises(asyncio.CancelledError):await collector.collect(settings)
    assert sleeps==[1,2,1]
    assert [s['consecutive_failures'] for s in states]==[1,2,1]
    assert [s['last_error_type'] for s in states]==['ConnectionRefusedError','ConnectionRefusedError','ConnectionResetError']
    assert states[0]['disconnected_at']==states[1]['disconnected_at']
    assert states[2]['disconnected_at']!=states[0]['disconnected_at']
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            gaps=await (await conn.execute("SELECT * FROM coverage_gap WHERE source='pumpportal'")).fetchall()
            state=(await (await conn.execute("SELECT details FROM service_status WHERE name='collector'")).fetchone())['details']
    assert len(gaps)==2 and all(g['ended_at'] and g['recovered_at'] is None for g in gaps)
    assert state=={'discovery_connected':True,'consecutive_failures':0}
    assert 'private' not in json.dumps(states)


@pytest.mark.asyncio
async def test_provider_retry_after_keeps_fresh_supervision_without_early_reconnect(settings,monkeypatch):
    """Advance sleeps mechanically; make no actual network/provider request."""
    settings=settings.model_copy(update={'helius_api_key':SecretStr('')})
    original_asyncio=asyncio;sleeps=[];states=[];connections=0
    async def sleep(seconds):
        sleeps.append(seconds)
        assert connections==1
        async with make_pool(settings.database_dsn) as pool:
            async with pool.connection() as conn:
                states.append(await (await conn.execute("SELECT state,summary,details,updated_at>now()-interval '90 seconds' AS fresh FROM service_status WHERE name='collector'")).fetchone())
        await original_asyncio.sleep(0)
    @asynccontextmanager
    async def connect(*args,**kwargs):
        nonlocal connections
        connections+=1
        if connections==1:
            error=ValueError('private payload must never be retained')
            error.response=SimpleNamespace(status_code=503,headers={'Retry-After':'121'})
            raise error
        raise asyncio.CancelledError()
        yield None
    shim=SimpleNamespace(**{k:getattr(asyncio,k) for k in ('to_thread','wait_for','create_task','gather','CancelledError')},sleep=sleep)
    monkeypatch.setattr(collector,'asyncio',shim);monkeypatch.setattr(collector.websockets,'connect',connect)
    monkeypatch.setattr(collector.random,'random',lambda:0)
    with pytest.raises(asyncio.CancelledError):await collector.collect(settings)
    assert sleeps==[60,60,1] and connections==2
    assert all(s['fresh'] and s['state']=='degraded' and s['details']['http_status']==503 for s in states)
    assert states[-1]['summary'].startswith('Discovery is waiting for its next permitted retry')
    assert all(s['details']['retry_seconds']==121 for s in states)
    assert 'private' not in json.dumps(states,default=str)
