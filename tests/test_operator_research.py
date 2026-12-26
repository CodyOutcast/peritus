"""Normal command admission with labeled data; no production/provider actions."""
from datetime import datetime,timedelta,timezone
import json
import sys

import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.operations import cli,boundary
from peritus.research import program,run,jobs
from peritus.research.job_fence import FenceLost
from test_private_evaluation import local_settings,add_native
from test_research_graph import admitted
from test_research_jobs import queued


@pytest.mark.parametrize('arguments',[['screen'],['replay'],['study'],['stability'],['research-job'],
    ['replay','--export-sha256','a'*64]])
def test_normal_cli_research_waits_for_enablement_source_and_audited_history(settings,monkeypatch,capsys,arguments):
    settings=local_settings(settings)
    monkeypatch.setattr(cli,'load_settings',lambda *_:settings)
    monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    monkeypatch.setattr(sys,'argv',['peritus',*arguments])
    cli.main();result=json.loads(capsys.readouterr().out)
    assert result['state']=='waiting' and 'research_not_enabled' in result['reasons']
    assert 'fourteen_audited_days_unavailable' in result['reasons']
    with psycopg.connect(settings.database_dsn) as conn:
        for table in ('strategy_trial','research_run_job','research_run','research_round'):
            assert conn.execute('SELECT count(*) FROM '+table).fetchone()==(0,)


@pytest.mark.asyncio
@pytest.mark.parametrize('command,hours,slots',[('screen',168,1),('replay',336,1),('study',336,3),('stability',336,5)])
async def test_admitted_normal_manual_command_records_only_counted_insufficient_development(settings,monkeypatch,command,hours,slots):
    settings=await admitted(settings);monkeypatch.setattr(boundary,'check',lambda _:{'state':'passed'})
    monkeypatch.setattr(program,'policy',lambda _:None)  # Pre-program operator contract.
    begins=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=14)
    await add_native(settings,{'begins_at':begins+timedelta(minutes=1)})
    result=await run.operator_research(settings,command,hours)
    assert result['outcome']=='insufficient_evidence'
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert conn.execute('SELECT count(*) AS n FROM strategy_trial').fetchone()['n']==slots
        assert conn.execute("SELECT count(*) AS n FROM research_tool_call WHERE action='freeze_experiment_plan'").fetchone()['n']==1
        control=conn.execute('SELECT execution_mode,authorized_capital FROM control').fetchone()
        assert control['execution_mode']=='disabled' and control['authorized_capital']==0


@pytest.mark.asyncio
async def test_normal_manual_work_yields_to_original_queued_request_without_reserving_more(settings,monkeypatch):
    settings=await admitted(settings);monkeypatch.setattr(boundary,'check',lambda _:{'state':'passed'})
    identity,_,_=await queued(settings)
    result=await run.operator_research(settings,'study',336)
    assert result['reason']=='original_job_first' and result['job_id']==str(identity)
    with psycopg.connect(settings.database_dsn) as conn:assert conn.execute('SELECT count(*) FROM strategy_trial').fetchone()==(1,)


@pytest.mark.asyncio
async def test_pause_after_manual_compute_prevents_publication_and_retains_original_run(settings,monkeypatch):
    settings=await admitted(settings);monkeypatch.setattr(boundary,'check',lambda _:{'state':'passed'})
    monkeypatch.setattr(program,'policy',lambda _:None)  # Pre-program operator contract.
    begins=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=14)
    await add_native(settings,{'begins_at':begins+timedelta(minutes=1)})
    compute=run.compute
    async def paused(*args,**kwargs):
        await compute(*args,**kwargs)
        with psycopg.connect(settings.database_dsn) as conn:conn.execute('UPDATE control SET research_running=false')
    monkeypatch.setattr(run,'compute',paused)
    with pytest.raises((FenceLost,RuntimeError)):await run.operator_research(settings,'replay',336)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM research_run').fetchone()==(1,)
        assert conn.execute("SELECT count(*) FROM research_run WHERE state='completed'").fetchone()==(0,)
        assert conn.execute('SELECT count(*) FROM research_artifact').fetchone()==(0,)


@pytest.mark.asyncio
async def test_explicit_original_manual_job_recovery_uses_current_normal_gates(settings,monkeypatch):
    settings=await admitted(settings);monkeypatch.setattr(jobs,'check_boundary',lambda _:{'state':'passed'})
    identity,_,_=await queued(settings)
    automatic=await jobs.work(settings,scheduled=True)
    assert automatic['reason']=='manual_job_requires_explicit_recovery'
    recovered=await jobs.work(settings,identity,scheduled=True)
    assert recovered['state']=='completed' and recovered['outcome']=='insufficient_evidence'


@pytest.mark.asyncio
@pytest.mark.parametrize('command',['replay','study','stability'])
async def test_program_policy_disallows_manual_portfolio_compute_before_program_opens(settings,monkeypatch,command):
    settings=await admitted(settings)
    monkeypatch.setattr(boundary,'check',lambda _:{'state':'passed'})
    result=await run.operator_research(settings,command,336)
    assert result['reason']=='program_requires_counted_edge_screen_and_grounded_study'
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM strategy_trial').fetchone()==(0,)
        assert conn.execute('SELECT count(*) FROM research_run').fetchone()==(0,)
