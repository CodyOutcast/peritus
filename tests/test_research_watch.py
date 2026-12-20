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
