from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path

import psycopg
import pytest


spec = importlib.util.spec_from_file_location('research_watch',Path('deploy/monitor-research.py'))
watch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watch)
NOW = datetime(2026,12,20,4,tzinfo=timezone.utc)
HEALTHY = ('success','1')


def sample(**values):
    return dict(enabled=True,blockers=[],planner=None,job=None,proposal=None)|values


def test_checkpoint_progress_and_expected_waits_reset_stall_clock():
    planner={'id':'task','checkpoint_id':'first','retry_at':None}
    current=sample(planner=planner)
    state,details=watch.assess(current,{},HEALTHY,NOW)
    assert state=='planning'
    later=NOW+timedelta(minutes=17)
    state,details=watch.assess(current,details,HEALTHY,later)
    assert state=='stalled'
    planner['retry_at']=(later+timedelta(hours=1)).isoformat()
    state,details=watch.assess(current,details,HEALTHY,later)
    assert state=='waiting' and details['reason']=='provider_retry_deadline'
    state,details=watch.assess(sample(blockers=['monitor_not_healthy'],planner=planner),details,HEALTHY,later)
    assert state=='waiting' and 'progress_since' not in details
    planner.update(checkpoint_id='second',retry_at=None)
    state,details=watch.assess(current,details,HEALTHY,later)
    assert state=='planning' and details['progress_since']==later.isoformat()


def test_restored_batch_resets_progress_and_normal_worker_heartbeat_is_quiet():
    job=dict(id='job',attempt=0,reason='original_input_cache_unavailable',worker_state='waiting',
             updated_at=NOW.isoformat(),cache_at=None)
    current=sample(job=job)
    state,details=watch.assess(current,{},HEALTHY,NOW)
    assert state=='recovering'
    later=NOW+timedelta(minutes=21)
    assert watch.assess(current,details,HEALTHY,later)[0]=='stalled'
    job['cache_at']=later.isoformat()
    state,details=watch.assess(current,details,HEALTHY,later)
    assert state=='recovering' and details['progress_since']==later.isoformat()
    job.update(attempt=1,reason=None,worker_state='running',updated_at=later.isoformat())
    assert watch.assess(current,details,HEALTHY,later)[0]=='queued'
    assert watch.assess(current,details,HEALTHY,later,worker_started=later+timedelta(seconds=1))[0]=='queued'
    state,details=watch.assess(current,details,HEALTHY,later,worker_started=NOW)
    assert state=='working' and 'progress_since' not in details


def test_recovery_alert_requires_distinct_failures_and_resolves_on_success():
    state,details=watch.assess(sample(),{},('exit-code','1'),NOW)
    state,details=watch.assess(sample(),details,('exit-code','1'),NOW+timedelta(minutes=1))
    assert state=='idle' and not details.get('recovery_failed')
    state,details=watch.assess(sample(),details,('running',None),NOW+timedelta(minutes=2))
    state,details=watch.assess(sample(),details,('timeout','2'),NOW+timedelta(minutes=3))
    assert details['recovery_failed']
    state,details=watch.assess(sample(),details,HEALTHY,NOW+timedelta(minutes=4))
    assert not details.get('recovery_failed')


def test_snapshot_exposes_only_bounded_metadata_and_respects_collection_only(database):
    with psycopg.connect(database) as conn:
        assert conn.info.dbname=='peritus_test'
        value=conn.execute("SELECT research_watch_snapshot('','')").fetchone()[0]
    assert set(value)=={'enabled','blockers','planner','proposal','job'}
    assert value['enabled'] is False and value['job'] is None and value['planner'] is None


@pytest.mark.asyncio
@pytest.mark.parametrize('database_available',[True,False])
async def test_local_report_omits_private_metadata_and_reports_database_failure(monkeypatch,capsys,database_available):
    async def observe(_settings,_recovery):
        if not database_available:
            raise RuntimeError('Private fixture database error')
        return 'stalled',{'reason':'planner_checkpoint','segment':['private-task','private-checkpoint']}

    monkeypatch.setattr(watch,'load_settings',lambda:object())
    monkeypatch.setattr(watch,'observed_units',lambda:(HEALTHY,None))
    monkeypatch.setattr(watch,'observe',observe)
    assert await watch.main()==(0 if database_available else 1)
    lines=capsys.readouterr().out.splitlines()
    payload=json.loads(lines[-1])
    assert payload['state']==('stalled' if database_available else 'unavailable')
    assert payload['needs_attention'] is True
    assert set(payload)=={'version','state','reason','needs_attention','recovery_failed','as_of'}


def test_watchdog_service_allows_only_local_sockets():
    unit=Path('deploy/peritus-research-watch.service').read_text().splitlines()
    assert 'PrivateNetwork=true' in unit
    assert [line for line in unit if line.startswith('RestrictAddressFamilies=')]==['RestrictAddressFamilies=AF_UNIX']


def test_context_stalls_are_visible_before_task_creation_and_reset_on_recovery():
    failure={'updated_at':NOW,'details':dict(frontier='a'*64,first_seen=NOW.isoformat(),
        reason='scoped_context_exceeds_result_bound',result_bytes=48188,limit_bytes=48000,attempts=1)}
    target=sample(context_failure=failure)
    state,details=watch.assess(target,{},HEALTHY,NOW)
    assert state=='waiting' and details['context']['result_bytes']==48188
    failure['updated_at']=NOW+timedelta(minutes=2)
    failure['details']['attempts']=2
    assert watch.assess(target,details,HEALTHY,NOW+timedelta(minutes=3))[0]=='stalled'
    assert watch.assess(target,details,HEALTHY,NOW+timedelta(minutes=7))[0]=='unavailable'
    assert watch.assess(sample(),details,HEALTHY,NOW)[0]=='idle'
    assert watch.assess(target|{'enabled':False},details,HEALTHY,NOW)[0]=='paused'
    assert watch.assess(target|{'proposal':'next'},details,HEALTHY,NOW)[0]=='queued'


@pytest.mark.asyncio
async def test_pre_task_overflow_waits_only_for_same_input_and_keeps_original_call(settings):
    from test_research_graph import admitted,ModelStub,ToolStub
    from peritus.research import graph,tool_wire
    from peritus.db import make_pool
    settings=await admitted(settings)
    calls=[]
    class TooLarge:
        async def call(self,identity,payload):
            calls.append(identity)
            return tool_wire.Reply(call_id=identity,status='rejected',code='context_too_large',
                result_bytes=48188).model_dump(mode='json')
    model=ModelStub([{'action':'search_catalog','query':'test context recovery'}])
    for _ in range(2):
        result=await graph.step(settings,tools=TooLarge(),inference=model)
        assert result['reason']=='scoped_context_exceeds_result_bound'
    assert len(calls)==1 and not model.calls
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        assert conn.execute('SELECT count(*) FROM research_graph_task').fetchone()[0]==0
        assert conn.execute('SELECT count(*) FROM strategy_trial').fetchone()[0]==0
        conn.execute("UPDATE service_status SET updated_at=now()-interval '3 minutes' WHERE name='research_context'")
    async with make_pool(settings.database_dsn) as pool:
        stub=ToolStub(pool,settings)
        await graph.step(settings,tools=stub,inference=model)
        assert stub.calls[0][0]==calls[0] and len(model.calls)==1
    with psycopg.connect(settings.database_dsn) as conn:
        state,details=conn.execute("SELECT state,details FROM service_status WHERE name='research_context'").fetchone()
        assert state=='admitted' and 'last_success' in details and 'result_bytes' not in details
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute("SELECT research_context_status(%s,'idle',NULL)",('a'*64,))


def test_stale_heartbeat_distinguishes_current_worker_without_resetting_stall_clock():
    job=dict(id='job',attempt=1,reason=None,worker_state='running',
             updated_at=NOW.isoformat(),cache_at=None)
    current=sample(job=job)
    observed=NOW+timedelta(seconds=229)
    state,details=watch.assess(current,{},HEALTHY,observed,worker_started=NOW)
    assert (state,details['reason'])==('waiting','fresh_worker_heartbeat_unavailable')
    # Worker exit changes the explanation but adds no evidence of progress.
    state,details=watch.assess(current,details,HEALTHY,observed+timedelta(minutes=4))
    assert (state,details['reason'])==('queued','job_waiting_for_worker')
    assert details['progress_since']==observed.isoformat()
    assert watch.assess(current,details,HEALTHY,observed+timedelta(minutes=8))[0]=='stalled'
    # A later invocation cannot claim this heartbeat, and a fresh one recovers.
    later=observed+timedelta(minutes=9)
    assert watch.assess(current,details,HEALTHY,later,worker_started=observed)[0]=='stalled'
    job['updated_at']=later.isoformat()
    state,details=watch.assess(current,details,HEALTHY,later,worker_started=observed)
    assert state=='working' and 'progress_since' not in details


@pytest.mark.asyncio
async def test_exhausted_planner_is_observable_without_rearming_the_same_task(settings):
    from peritus.db import make_pool
    from peritus.research import graph
    from test_research_graph import admitted,ToolStub
    settings=await admitted(settings)
    class Failed:
        calls=0
        async def complete(self,*args,**kwargs):
            self.calls+=1
            return {'status':'failed'}
    model=Failed()
    async with make_pool(settings.database_dsn) as pool:
        tools=ToolStub(pool,settings,legacy_context=False)
        for _ in range(2):
            result=await graph.step(settings,tools=tools,inference=model)
        assert result['state']=='completed' and result['reason']=='model_operation_terminal'
        for _ in range(2):
            idle=await graph.step(settings,tools=tools,inference=model)
            assert idle['reason']=='unchanged_backlog_already_processed'
        assert model.calls==1
        async with pool.connection() as conn:
            current=await (await conn.execute("SELECT state,updated_at,details FROM service_status WHERE name='research_context'")).fetchone()
            assert current['state']=='waiting' and current['details']['attempts']==2
            assert (await (await conn.execute('SELECT count(*) n FROM strategy_trial')).fetchone())['n']==0
        snapshot=sample(context_failure=current)
        state,details=watch.assess(snapshot,{},HEALTHY,current['updated_at'])
        assert (state,details['reason'])==('stalled','model_operation_terminal')
        assert watch.assess(snapshot,details,HEALTHY,current['updated_at']+timedelta(minutes=5))[0]=='unavailable'
        assert watch.assess(snapshot|{'proposal':'new'},details,HEALTHY,current['updated_at'])[0]=='queued'
        assert watch.assess(snapshot|{'enabled':False},details,HEALTHY,current['updated_at'])[0]=='paused'
        assert watch.assess(sample(),details,HEALTHY,current['updated_at'])[0]=='idle'
