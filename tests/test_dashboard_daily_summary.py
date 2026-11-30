"""The rolling read model counts the originals before limiting the activity list."""
from datetime import timedelta
import uuid

import psycopg
import pytest

from peritus.db import make_pool
from test_auth import login
from test_batch_selection import config, synthetic_study
from test_capture_boundary import ROLE, install_grants
from test_published_dashboard import client_for


@pytest.mark.asyncio
async def test_daily_summary_uses_completion_window_and_unique_candidate_and_comparisons(settings):
    async with make_pool(settings.database_dsn) as pool:
        async with pool.connection() as conn:
            batch, candidate, study = await synthetic_study(conn, settings, config())
            study_row = await (await conn.execute('SELECT source_hash,finished_at FROM research_run WHERE id=%s', (study,))).fetchone()
            end = study_row['finished_at'] + timedelta(minutes=10)
            start = end - timedelta(hours=24)

            async def add_run(kind, at):
                run_id = uuid.uuid4()
                await conn.execute('''INSERT INTO research_run(id,identity_hash,kind,state,outcome,search_family,config_hash,
                    source_hash,dataset_hash,relative_path,config,variant_id,batch_id,created_at,finished_at)
                    SELECT %s,%s,%s,'completed','exploratory_only',search_family,config_hash,source_hash,dataset_hash,
                        %s,config,variant_id,batch_id,%s,%s FROM research_run WHERE id=%s''',
                    (run_id, run_id.hex * 2, kind, f'research/runs/{run_id}', start - timedelta(days=1), at, study))
                return run_id

            await add_run('portfolio_replay', start)
            await add_run('portfolio_replay', start - timedelta(microseconds=1))
            await add_run('portfolio_replay', end)
            for minute in range(1, 7):
                await add_run('factor_screen', study_row['finished_at'] - timedelta(minutes=minute))

            job = uuid.uuid4()
            await conn.execute('''INSERT INTO research_run_job(id,variant_id,batch_id,period,config_hash,source_hash,
                source_path,begins_at,ends_at,ready_at)
                SELECT %s,%s,b.id,'development',v.config_hash,%s,%s,b.starts_at,b.development_end,
                    b.development_end+interval '2 minutes'
                FROM research_batch b, strategy_variant v WHERE b.id=%s AND v.id=%s''',
                (job, candidate, study_row['source_hash'], f"research/requests/{study_row['source_hash']}/source.tar.gz", batch, candidate))
            await conn.execute("UPDATE research_run_job SET state='running',attempt=1 WHERE id=%s", (job,))
            await conn.execute("UPDATE research_run_job SET state='technical_failure',error_code='WorkerFailure' WHERE id=%s", (job,))
            await conn.execute("INSERT INTO service_status(name,state,summary) VALUES ('archive','healthy','Checked')")

            result = (await (await conn.execute('SELECT dashboard_daily_activity(%s) AS value', (end,))).fetchone())['value']
            assert result['counts'] == {'configurations_tested': 5, 'backtests_completed': 2,
                                        'trial_slots_reserved': 5, 'research_jobs_failed': 1}
            assert len(result['research']) == 5
            assert result['research'][0]['label'] == 'Research job failed'
            assert any(event['run_id'] == str(study) for event in result['research'])
            assert result['operations'][0]['label'] == 'Archive check completed'
            assert result['period_label'].endswith('Shanghai time')

    with client_for(settings) as client:
        assert client.get('/api/status').status_code == 401
        assert login(client).status_code == 303
        display = client.get('/api/status').json()['published']['daily_activity']
        # The request ends ten minutes earlier, so both old replays are in its window.
        assert display['counts'] == result['counts'] | {'backtests_completed': 3}
        html = client.get('/').text
        assert 'data-summary-count="configurations_tested">5</strong>' in html
        assert f'href="/research/{study}">Backtest completed</a>' in html


def test_empty_summary_is_available_without_raw_job_read(settings):
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        install_grants(conn, 'peritus_lab')
        conn.execute(f'SET LOCAL ROLE {ROLE}')
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute('SELECT dashboard_daily_activity(now())')
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute('SELECT * FROM research_run_job')
        result = conn.execute("SELECT research_published_status()->'daily_activity'").fetchone()[0]
        assert result['counts'] == dict.fromkeys(result['counts'], 0)
        assert result['research'] == result['operations'] == []
        conn.rollback()


def test_daily_review_keeps_all_open_operator_issues_and_critical_escalations(settings):
    with psycopg.connect(settings.database_dsn) as conn:
        for number in range(7):
            conn.execute("""INSERT INTO issue(code,severity,summary,action,first_seen,last_seen)
                VALUES(%s,'warning',%s,'Review retained evidence.',now()-interval '4 days',now()-interval '3 days')""",
                (f'retained_issue_{number}', f'Manual review {number}'))
        conn.execute("""INSERT INTO issue(code,severity,summary,action,resolved_at) VALUES
            ('rpc_allowance','warning','Routine reset','Wait for the reset.',NULL),
            ('chain_receipts_exhausted','warning','Historical receipt failure','Review retained receipts.',NULL),
            ('reconciliation_unproved','warning','Historical reconciliation warning','Review archived receipts.',NULL),
            ('monitor_unrecovered_gaps','warning','Historical unrecovered gaps','Inspect collection history.',NULL),
            ('monitor_chain_verifier','critical','Critical verifier outage','Restore supervised verification.',NULL),
            ('recovered_fixture','warning','Recovered issue','Already resolved.',now())""")

    with client_for(settings) as client:
        assert login(client).status_code == 303
        html = client.get('/').text
        handoff, _, operations = html.split('<section id="daily-review"', 1)[1].partition('</section>')
        assert 'View 8 open issues' in handoff
        assert 'Manual review 6' in handoff and 'Critical verifier outage' in handoff
        assert 'Routine reset' not in handoff and 'Recovered issue' not in handoff
        for summary in ('Historical receipt failure', 'Historical reconciliation warning', 'Historical unrecovered gaps'):
            assert summary not in handoff and summary in operations
        assert 'Copy for Codex' in handoff
