"""Report real supervised work without inferring progress from a process flag."""
import asyncio
from datetime import datetime,timezone
from types import SimpleNamespace
import uuid
import pytest
from peritus.research import run
from peritus.research.job_fence import Fence,FenceLost


@pytest.mark.asyncio
async def test_delayed_observer_must_still_confirm_the_original_fence():
    held=True
    async def execute(*args):
        await asyncio.sleep(2.05)
        async def fetchone():return {'held':held}
        return SimpleNamespace(fetchone=fetchone)
    owner=SimpleNamespace(info=SimpleNamespace(backend_pid=123))
    fence=Fence(owner,observer=SimpleNamespace(execute=execute))
    await fence.check(background=True)
    assert not fence.lost
    held=False
    with pytest.raises(FenceLost):await fence.check(background=True)
    assert fence.lost and fence.failure_code=='lock_probe_FenceLost'


@pytest.mark.asyncio
@pytest.mark.parametrize('queued_job',[False,True])
async def test_live_job_heartbeat_is_bound_to_original_job_after_health_checks(monkeypatch,queued_job):
    identity=uuid.uuid4();events=[];probes=[];calls=0
    task=asyncio.get_running_loop().create_future();task.set_result('original result')
    async def wait(*args,**kwargs):
        nonlocal calls
        calls+=1
        return (set(),{task}) if calls==1 else ({task},set())
    async def execute(query):
        probes.append(query)
        async def fetchone():return {'state':'observing','updated_at':datetime.now(timezone.utc)}
        return SimpleNamespace(fetchone=fetchone)
    async def commit():pass
    async def status(pool,name,state,message,details):events.append((name,state,details))
    guard=SimpleNamespace(execute=execute,commit=commit)
    if queued_job:guard.job_id=identity
    monkeypatch.setattr(run.asyncio,'wait',wait)
    monkeypatch.setattr(run,'check_resources',lambda _:None)
    monkeypatch.setattr(run,'status_guard',status)
    value=await run.wait_task(task,None,guard,'Original work is running.',{'stage':'compute'},None)
    assert value=='original result' and any('snapshot_collector' in q for q in probes)
    assert [e[0] for e in events]==(['research_tools','research_job'] if queued_job else ['research_tools'])
    if queued_job:
        assert events[-1][2]=={'stage':'compute','job_id':str(identity),'trading_authorized':False}
