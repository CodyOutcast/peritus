"""Historical admission exception: labeled mechanics, no real acceptance/provider use."""
import copy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import ValidationError
import pytest

from peritus.db import make_pool
from peritus.operations.integrity import readiness,auditor_hash
from peritus.research import graph_spec,history_exception
from peritus.research.gates import development_coverage
from peritus.research.policy import load_policy
from test_collection_integrity import seed_calendar
from test_research_controls import approve,health

BEGIN=datetime(2026,10,29,tzinfo=timezone.utc)
END=BEGIN+timedelta(days=14)
NOW=END+timedelta(hours=1)


def report():
    return {'as_of':NOW.isoformat(),'accepted_dates':[],'development_dates':[],
        'development_data_ready':False,'limitations':[],
        'days':[dict(date=(BEGIN+timedelta(days=n)).date().isoformat(),
            rounds=1440,audited=1440,passed=1440,missing_minutes=0,integrity_failures=0,unusable_rounds=0,
            archive_verified=True,observations=1440,policy_version='a'*64,
            accepted=False,blockers=['unrecovered_coverage_gap'],development_blockers=['unrecovered_coverage_gap'])
            for n in range(14)]}


class Connection:
    def __init__(self,**change):
        self.gaps=[dict(source='pumpportal',pool=None,started_at=BEGIN+timedelta(hours=1),
            ended_at=BEGIN+timedelta(hours=2))|change]
        self.window=(END,BEGIN);self.protected_after=None;self.answer=None
    async def execute(self,sql,args=None):
        if sql.startswith('SELECT to_regprocedure'):
            self.answer={'available':True};return self
        if sql.startswith('SELECT research_round_scope_clear'):
            self.answer={'clear':self.protected_after is None or args[1]<=self.protected_after};return self
        assert sql.lstrip().startswith('SELECT source,pool,started_at,ended_at FROM coverage_gap')
        assert args==self.window
        return self
    async def fetchone(self):return self.answer
    async def fetchall(self):return self.gaps


@pytest.mark.asyncio
async def test_exception_selects_earlier_window_when_latest_overlaps_protected_dates():
    original=report()
    previous=copy.deepcopy(original['days'][0]);previous['date']='2026-10-28'
    original['days'].insert(0,previous)
    conn=Connection();conn.protected_after=END-timedelta(days=1)
    conn.window=(conn.protected_after,BEGIN-timedelta(days=1))
    value=await history_exception.project(conn,Path('config'),original)
    assert value['development_data_ready']
    assert value['development_dates'][0]=='2026-10-28'
    assert value['development_dates'][-1]=='2026-11-10'
    conn.protected_after=BEGIN
    assert await history_exception.project(conn,Path('config'),original)==original


@pytest.mark.asyncio
async def test_exact_historical_exception_permits_exploration_without_accepting_or_erasing_gaps():
    original=report();before=copy.deepcopy(original)
    value=await history_exception.project(Connection(),Path('config'),original)
    assert original==before
    assert value['development_data_ready'] and len(value['development_dates'])==14
    assert value['development_data_scope']=='exploratory_observed_cohort'
    assert value['accepted_dates']==[] and all(not d['accepted'] for d in value['days'])
    assert all(d['blockers']==['unrecovered_coverage_gap'] for d in value['days'])
    exception=value['history_exception']
    assert exception['eligible'] and exception['unresolved_discovery_gaps']==1
    assert all(exception[k] is False for k in ('recovery_assumed_fixed','complete_history_accepted','qualification_eligible','trading_authorized'))
    acceptance=dict(integrity='passed',native_sol_seven_day_gate=False,unresolved_gap_count=1,
        evidence_windows=[dict(begins_at=BEGIN.isoformat(),ends_at=END.isoformat())],
        rounds=20160,expected_rounds=20160,missing_rounds=0,unverified_remote_artifacts=0,observed_hours=336)
    assert not development_coverage(acceptance|{'history_exception':exception},load_policy())


@pytest.mark.asyncio
@pytest.mark.parametrize('change',[
    {'source':'snapshots'},{'pool':'a_specific_pool'},{'ended_at':None},
    {'ended_at':END+timedelta(seconds=1)},
    {'started_at':BEGIN-timedelta(days=2)}])
async def test_non_discovery_open_pool_and_outside_window_gaps_remain_blocking(change):
    original=report()
    assert await history_exception.project(Connection(**change),Path('config'),original)==original


@pytest.mark.asyncio
@pytest.mark.parametrize('change',[
    {'rounds':1439},{'audited':1439},{'passed':1439},{'missing_minutes':1},
    {'integrity_failures':1},{'unusable_rounds':1},{'archive_verified':False},{'observations':0},
    {'development_blockers':['unrecovered_coverage_gap','reserved_untouched_period']},
    {'development_blockers':['unrecovered_coverage_gap','mixed_capture_policy']}])
async def test_exception_preserves_native_archive_policy_and_untouched_period_requirements(change):
    original=report();original['days'][0].update(change)
    assert await history_exception.project(Connection(),Path('config'),original)==original


@pytest.mark.asyncio
async def test_future_dates_are_never_waived_and_missing_calendar_still_blocks_admission():
    original=report()
    for day in original['days']:day['development_blockers'].append('research_calendar_unavailable')
    value=await history_exception.project(Connection(),Path('config'),original)
    assert value['history_exception']['eligible'] and not value['development_data_ready']
    assert value['history_exception']['admission_blockers']==['research_calendar_unavailable']
    original=report()
    for day in original['days']:day['date']=(datetime.fromisoformat(day['date'])+timedelta(days=15)).date().isoformat()
    assert await history_exception.project(Connection(),Path('config'),original)==original


def test_policy_refuses_financial_authority_extra_fields_and_unbounded_dates():
    raw=json.loads(Path('config/research/history_exception.json').read_text())
    for change in ({'trading_authorized':True},{'qualification_eligible':True},{'ignore_all_gaps':True},
        {'ends_at':'2026-12-01T00:00:00Z'},{'begins_at':'2026-10-28T00:00:00+08:00'}):
        with pytest.raises(ValidationError):history_exception.HistoricalException.model_validate_json(json.dumps(raw|change))


@pytest.mark.asyncio
async def test_sql_and_graph_admit_only_reviewed_enabled_exploration_and_expose_its_true_scope(settings):
    """Full SQL-backed gate mechanics with explicitly synthetic calendar rows."""
    auditor=auditor_hash(settings.config_file.parent.parent);source=graph_spec.identity(settings.config_file.parent.parent)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.info.dbname=='peritus_test'
        seed_calendar(conn,BEGIN,14,auditor)
        conn.execute("INSERT INTO coverage_gap(source,started_at,ended_at,reason) VALUES('pumpportal',%s,%s,'labeled historical discovery fixture')",
            (BEGIN+timedelta(hours=1),BEGIN+timedelta(hours=2)))
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            original=await readiness(conn,auditor,NOW)
            assert not original['development_data_ready'] and len(original['accepted_dates'])==13
            projected=await history_exception.project(conn,settings.config_file.parent,original)
            assert projected['development_data_ready']
    # Refresh only fixture health; the real source/date/SQL controls own admission.
    health(settings.database_dsn,auditor)
    approve(settings.database_dsn,source,auditor)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        conn.execute("UPDATE service_status SET details=%s,state='ready' WHERE name='collection_integrity'",(Jsonb(projected),))
        value=conn.execute('SELECT research_graph_health() AS value').fetchone()['value']
        value['expected_auditor_hash']=auditor
        assert graph_spec.ready(value,source)==['research_not_enabled']
        assert value['data']['history_exception']['scope']=='exploratory_observed_cohort'
        assert value['data']['accepted_dates']==original['accepted_dates']
        assert conn.execute('SELECT research_enable_blockers(%s,%s) AS value',(source,auditor)).fetchone()['value']==[]
        assert 'engineering_source_not_approved' in conn.execute('SELECT research_enable_blockers(%s,%s) AS value',('0'*64,auditor)).fetchone()['value']
        conn.execute("UPDATE service_status SET updated_at=now()-interval '301 seconds' WHERE name='collection_integrity'")
        assert 'fourteen_audited_days_unavailable' in conn.execute('SELECT research_enable_blockers(%s,%s) AS value',(source,auditor)).fetchone()['value']
        control=conn.execute('SELECT research_running,execution_mode,authorized_capital FROM control').fetchone()
        assert not control['research_running'] and control['execution_mode']=='disabled' and control['authorized_capital']==0
        assert conn.execute('SELECT count(*) AS n FROM model_operation').fetchone()['n']==0


@pytest.mark.asyncio
async def test_dashboard_labels_exception_without_claiming_complete_history(client,settings):
    from test_auth import login
    value=await history_exception.project(Connection(),Path('config'),report())
    value['auditor_hash']=auditor_hash(settings.config_file.parent.parent)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("INSERT INTO service_status(name,state,summary,details) VALUES('collection_integrity','ready','Exploratory fixture',%s)",(Jsonb(value),))
    assert login(client).status_code==303
    page=client.get('/').text
    assert '2026-10-28 through 2026-11-11 UTC' in page
    assert 'Discovery gaps remain unresolved' in page
    status=client.get('/api/status').json()['data_readiness']
    assert status['accepted_dates']==[]
    assert status['history_exception']['complete_history_accepted'] is False
    assert status['history_exception']['qualification_eligible'] is False
