"""Synthetic quality/calendar mechanics only; no providers or financial evidence."""
import copy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.research import good_days,history_exception,registry,graph_spec
from peritus.research.calendar import windows,serialized
from peritus.research.admission import development_window,DevelopmentNotReady
from peritus.research.policy import load_policy
from peritus.operations.integrity import auditor_hash
from peritus.db import make_pool
from test_research_controls import health,approve

END=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
BEGIN=END-timedelta(days=15)


def report():
    from test_history_exception import report as original
    r=original();r['as_of']=(END+timedelta(hours=1)).isoformat()
    r['days']=[dict(r['days'][0],date=(BEGIN+timedelta(days=n)).date().isoformat()) for n in range(15)]
    r['days'][7]['development_blockers']=['missing_rounds']
    r['days'][7]['missing_minutes']=1
    return r


class Connection:
    def __init__(self,gaps=None,clear=True):self.gaps=gaps or [];self.clear=clear
    async def execute(self,q,args=None):
        if q.startswith('SELECT to_regprocedure'):self.value={'available':True}
        elif q.startswith('SELECT research_round_scope_clear'):self.value={'clear':self.clear}
        else:assert q.lstrip().startswith('SELECT source,pool,started_at,ended_at FROM coverage_gap')
        return self
    async def fetchone(self):return self.value
    async def fetchall(self):return self.gaps


@pytest.mark.asyncio
async def test_latest_fourteen_good_days_keep_real_gaps_and_original_evidence():
    r=report();before=copy.deepcopy(r);v=await good_days.project(Connection(),Path('config'),r)
    assert r==before and v['accepted_dates']==r['accepted_dates']
    e=v['history_exception'];assert e['version']=='audited_good_days_v3'
    assert len(v['development_dates'])==14 and (BEGIN+timedelta(days=7)).date().isoformat() not in v['development_dates']
    assert len(e['evidence_windows'])==2 and windows(e['evidence_windows'],336)
    assert e['excluded_dates']=={r['days'][7]['date']:['missing_rounds','native_snapshot_or_archive_incomplete']}
    assert e['complete_history_accepted'] is e['qualification_eligible'] is e['trading_authorized'] is False
    assert v['development_begins_at']==BEGIN.isoformat() and v['development_ends_at']==END.isoformat()


@pytest.mark.asyncio
@pytest.mark.parametrize('field,value',[('audited',1439),('passed',1439),('archive_verified',False),('integrity_failures',1),
    ('unusable_rounds',1),('policy_version','b'*64),('development_blockers',['reserved_untouched_period'])])
async def test_bad_or_protected_days_are_not_relabelled_or_replaced_by_weaker_evidence(field,value):
    r=report();r['days'][2][field]=value
    assert await good_days.project(Connection(),Path('config'),r) is r


@pytest.mark.asyncio
@pytest.mark.parametrize('change',[{'ended_at':None},{'pool':'unknown'},{'source':'snapshots'},
    {'ended_at':BEGIN+timedelta(hours=1,seconds=865)}])
async def test_unknown_open_or_material_gap_blocks_its_own_day(change):
    r=report();gap=dict(source='pumpportal',pool=None,started_at=BEGIN+timedelta(hours=1),ended_at=BEGIN+timedelta(hours=1,seconds=8))|change
    assert await good_days.project(Connection([gap]),Path('config'),r) is r


@pytest.mark.asyncio
async def test_more_than_one_excluded_day_uses_oldest_needed_day_by_quality_only():
    r=report();old=dict(r['days'][0],date=(BEGIN-timedelta(days=1)).date().isoformat());r['days'].insert(0,old)
    r['days'][3]['archive_verified']=False
    v=await good_days.project(Connection(),Path('config'),r)
    assert len(v['development_dates'])==14 and len(v['history_exception']['excluded_dates'])==2
    assert len(windows(v['history_exception']['evidence_windows'],336))==3
    assert await good_days.project(Connection(clear=False),Path('config'),r) is r


@pytest.mark.asyncio
async def test_actual_seven_new_days_required_even_with_seven_day_start_advance():
    v=await good_days.project(Connection(),Path('config'),report());h={'data':v}
    latest={'starts_at':BEGIN-timedelta(days=7),'development_end':BEGIN+timedelta(days=9)}
    with pytest.raises(DevelopmentNotReady,match='seven genuinely new'):development_window(h,latest,now=END+timedelta(hours=1))
    latest['development_end']=BEGIN+timedelta(days=6)
    assert development_window(h,latest,now=END+timedelta(hours=1))['ends_at']==END


@pytest.mark.asyncio
async def test_sql_selected_calendar_round_jobs_and_strict_qualification_boundaries(settings):
    v=await good_days.project(Connection(),Path('config'),report());source=graph_spec.identity(Path.cwd());auditor=auditor_hash(Path.cwd())
    health(settings.database_dsn,auditor);approve(settings.database_dsn,source,auditor)
    v['auditor_hash']=auditor
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as c:
        assert c.info.dbname=='peritus_test'
        c.execute("UPDATE service_status SET state='ready',details=%s,updated_at=now() WHERE name='collection_integrity'",(Jsonb(v),))
        assert c.execute('SELECT research_enable_blockers(%s,%s) AS v',(source,auditor)).fetchone()['v']==[]
        assert c.execute('SELECT research_good_day_scope_valid(%s) AS v',(Jsonb(v),)).fetchone()['v']
        for change in ({'policy_sha256':'0'*64},{'qualification_eligible':True},{'development_dates':list(reversed(v['development_dates']))},
            {'evidence_windows':[{'begins_at':BEGIN.isoformat(),'ends_at':END.isoformat()}]},{'excluded_dates':{}}):
            bad=v|{'history_exception':v['history_exception']|change}
            assert not c.execute('SELECT research_good_day_scope_valid(%s) AS v',(Jsonb(bad),)).fetchone()['v']
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            idea=await registry.register_idea(c,registry.load_idea(Path('config')))
            b=await registry.create_batch(c,idea,BEGIN.date(),load_policy(),calendar_version='prospective_v2',development_windows=v['history_exception']['evidence_windows'])
            assert b['development_end']==END and b['development_windows']==v['history_exception']['evidence_windows']
            assigned=(await (await c.execute("SELECT research_evidence_windows(%s,'development') AS v",(b['id'],))).fetchone())['v']
            assert assigned==b['development_windows']
            from test_sol_policy import spec
            s=spec();variant=await registry.register_variant(c,idea,s.model_dump(),s.digest)
            await c.execute('INSERT INTO strategy_trial(batch_id,variant_id) VALUES(%s,%s)',(b['id'],variant))
            r=await (await c.execute('SELECT * FROM research_round')).fetchone()
            assert r['development_end']==END and r['manifest']['native_development']['evidence_windows']==assigned
        async with pool.connection() as c:
            with pytest.raises(psycopg.errors.RaiseException,match='exploratory only'):
                await c.execute("SELECT research_evidence_windows(%s,'calibration')",(b['id'],))
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as c:
        assert c.execute('SELECT research_round_guards_intact() AS v').fetchone()['v']
        c.execute('ALTER TABLE validation_commitment DISABLE TRIGGER research_good_day_qualification_guard')
        assert not c.execute('SELECT research_round_guards_intact() AS v').fetchone()['v']
        c.rollback()
        assert c.execute('SELECT research_running,execution_mode,authorized_capital FROM control').fetchone()==dict(research_running=False,execution_mode='disabled',authorized_capital=0)
        assert c.execute('SELECT count(*) AS n FROM llm_request').fetchone()['n']==0

@pytest.mark.asyncio
async def test_existing_segmented_round_keeps_its_frozen_end_as_new_data_arrives():
    v=await good_days.project(Connection(),Path('config'),report())
    latest={'starts_at':BEGIN,'development_end':END}
    assert development_window({'data':v},latest,now=END+timedelta(hours=1))['ends_at']==END
    # A later contiguous window must also supply seven actually new dates
    # after the true end of the previous segmented window.
    new_begin=BEGIN+timedelta(days=7);new_end=new_begin+timedelta(days=14)
    dates=[(new_begin+timedelta(days=n)).date().isoformat() for n in range(14)]
    with pytest.raises(DevelopmentNotReady,match='seven genuinely new'):
        development_window({'data':{'development_begins_at':new_begin.isoformat(),
            'development_ends_at':new_end.isoformat(),'development_dates':dates}},latest,now=END+timedelta(days=8))


@pytest.mark.asyncio
@pytest.mark.parametrize('identity',['peritus_evaluator','peritus_lab','peritus_agent','peritus_model','peritus_research','peritus_collector','peritus_check'])
async def test_real_scoped_grants_keep_helpers_private_and_round_guard_available(database,identity):
    from test_capture_boundary import ROLE,install_grants
    with psycopg.connect(database,row_factory=dict_row) as c:
        c.execute('GRANT USAGE ON SCHEMA public TO '+ROLE)
        install_grants(c,identity);c.execute('SET LOCAL ROLE '+ROLE)
        assert c.execute('SELECT research_round_guards_intact() AS v').fetchone()['v']
        if identity=='peritus_evaluator':
            assert c.execute("SELECT research_development_windows_valid(NULL,now(),now()+interval '14 days') AS v").fetchone()['v']
        else:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with c.transaction():c.execute("SELECT research_development_windows_valid(NULL,now(),now()+interval '14 days')")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with c.transaction():c.execute("SELECT research_good_day_scope_valid('{}')")
        c.rollback()


@pytest.mark.asyncio
async def test_dashboard_displays_excluded_dates_and_exploratory_scope(client,settings):
    from test_auth import login
    v=await good_days.project(Connection(),Path('config'),report());v['auditor_hash']=auditor_hash(Path.cwd())
    with psycopg.connect(settings.database_dsn) as c:
        c.execute("INSERT INTO service_status(name,state,summary,details) VALUES('collection_integrity','ready','synthetic selected days',%s)",(Jsonb(v),))
    assert login(client).status_code==303
    page=client.get('/').text
    assert '14 audited days selected.' in page and 'Excluded UTC dates:' in page
    assert report()['days'][7]['date'] in page and 'this scope is exploratory only' in page
    response=client.get('/api/status').json()['data_readiness']
    assert response['history_exception']['excluded_dates']==v['history_exception']['excluded_dates']

@pytest.mark.asyncio
async def test_segmented_job_freezes_exact_intervals_excludes_bad_day_and_recovers_once(settings,monkeypatch):
    from peritus.research import tools,jobs
    from peritus.research.calendar import batch_windows
    from test_private_evaluation import local_settings,add_native
    from test_sol_policy import spec
    settings=local_settings(settings);v=await good_days.project(Connection(),Path('config'),report())
    source=graph_spec.identity(Path.cwd());auditor=auditor_hash(Path.cwd())
    health(settings.database_dsn,auditor);approve(settings.database_dsn,source,auditor);v['auditor_hash']=auditor
    with psycopg.connect(settings.database_dsn) as c:
        c.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(v),))
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            idea=await registry.register_idea(c,registry.load_idea(Path('config')))
            b=await registry.create_batch(c,idea,BEGIN.date(),load_policy(),development_windows=v['history_exception']['evidence_windows'])
            s=spec();variant=await registry.register_variant(c,idea,s.model_dump(),s.digest)
            await c.execute('INSERT INTO strategy_trial(batch_id,variant_id) VALUES(%s,%s)',(b['id'],variant))
            assigned=await batch_windows(c,b['id'],'development')
            # A different idea shares the original frozen scope/allowance even
            # after the first round has been created. No weekly reset occurs.
            second=registry.load_idea(Path('config')).model_copy(update={'mechanism_key':'synthetic alternate family for selected-day sharing'})
            other=await registry.register_idea(c,second)
            shared=await registry.create_batch(c,other,BEGIN.date(),load_policy(),development_windows=v['history_exception']['evidence_windows'])
            assert shared['development_windows']==b['development_windows']
        omitted=BEGIN+timedelta(days=7,minutes=1)
        for when in (assigned[0]['begins_at']+timedelta(minutes=1),omitted,assigned[1]['begins_at']+timedelta(minutes=1)):
            await add_native(settings,{'begins_at':when})
        result=await tools.call(pool,settings,uuid.uuid4(),{'action':'submit_run','batch_id':str(b['id']),
            'variant_id':str(variant),'period':'development'})
        job=result['data'];assert job['evidence_windows']==serialized(assigned)
    monkeypatch.setattr(jobs,'check_boundary',lambda _: {'state':'passed'})
    receipt=await jobs.work(settings,uuid.UUID(job['job_id']))
    assert receipt['state']=='completed' and receipt['outcome']=='insufficient_evidence'
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as c:
            assignment=await (await c.execute('SELECT * FROM research_job_assignment')).fetchone()
            assert len(assignment['catalog']['records'])==2
            assert all(datetime.fromisoformat(r['due_at'])!=omitted for r in assignment['catalog']['records'])
            run=await (await c.execute('SELECT * FROM research_run')).fetchone()
            assert run['summary']['data']['expected_rounds']==14*1440
            assert run['summary']['data']['missing_rounds']==14*1440-2
            assert run['summary']['data']['evidence_windows']==serialized(assigned)
            assert run['summary']['replay']['numeric_gate']['outcome']=='insufficient_evidence'
            before=await (await c.execute('SELECT count(*) AS n FROM research_round_trial')).fetchone()
    def forbidden(*args,**kwargs):raise AssertionError('Published job cannot recatalog or recompute')
    monkeypatch.setattr(jobs,'catalog',forbidden);monkeypatch.setattr(jobs.run,'compute',forbidden)
    assert await jobs.work(settings,uuid.UUID(job['job_id']))==receipt
    with psycopg.connect(settings.database_dsn) as c:
        assert c.execute('SELECT count(*) FROM research_round_trial').fetchone()[0]==before['n']==1
        sql=Path('deploy/restore-check.sh').read_text().split("<<'SQL'\n",1)[1].split('\nSQL\n',1)[0]
        c.execute(sql)
