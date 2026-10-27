"""Historical warnings cannot deadlock later audited research; no paid I/O."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import uuid
import subprocess

import psycopg
from psycopg.types.json import Jsonb
import pytest

from peritus.db import make_pool
from peritus.execution.shadow_runtime import collection_healthy
from peritus.operations.monitor import funded_ready
from peritus.operations.research_control import identities
from peritus.research import graph,graph_spec,registry
from test_auth import login
from test_research_controls import approve,health,form,state
from test_research_graph import ToolStub,ModelStub


WARNINGS=['monitor_unrecovered_gaps','monitor_overdue_verifications']


def monitor(database,checks=WARNINGS,**overrides):
    details={'version':'peritus_heartbeat_v1','checks_failed':checks}|overrides
    with psycopg.connect(database) as conn:
        conn.execute("UPDATE service_status SET state='degraded',details=%s WHERE name='collection_monitor'",(Jsonb(details),))


@pytest.mark.asyncio
async def test_manual_enable_graph_sql_admission_and_shadow_share_current_protection_with_historical_warnings(client,settings):
    source,auditor=identities(Path.cwd());approve(settings.database_dsn,source,auditor)
    data=health(settings.database_dsn,auditor)
    with psycopg.connect(settings.database_dsn) as conn:
        begin=datetime.fromisoformat(data['development_begins_at'])
        conn.execute("INSERT INTO coverage_gap(source,started_at,ended_at,reason) VALUES('snapshots',%s,%s,'labeled old gap')",
            (begin-timedelta(days=2),begin-timedelta(days=1)))
    monitor(settings.database_dsn)
    assert login(client).status_code==303
    assert state(client)['can_enable'] and not state(client)['enabled']
    # A passing health gate never substitutes for deliberate enablement.
    before=await graph.step(settings)
    assert before['state']=='waiting' and 'research_not_enabled' in before['reasons']
    assert client.post('/research-control',data=form(client),follow_redirects=False).status_code==303
    idea=registry.load_idea(settings.config_file.parent);idea_id=uuid.uuid5(registry.NAMESPACE,idea.digest)
    model=ModelStub([{'action':'record_note','idea_id':str(idea_id),'kind':'limitation',
        'text':'Labeled historical-gap regression; no real research or financial acceptance.'}])
    async with make_pool(settings.database_dsn) as pool:
        result=await graph.step(settings,tools=ToolStub(pool,settings),inference=model)
        assert result['state']=='active' and len(model.calls)==1
        async with pool.connection() as conn:
            value=(await (await conn.execute('SELECT research_graph_health() AS value')).fetchone())['value']
            assert value['monitor_state']=='healthy' and value['monitor_overall_state']=='degraded'
            assert value['monitor_checks_failed']==WARNINGS
            assert await collection_healthy(conn,datetime.now(timezone.utc))
            original=await (await conn.execute("SELECT * FROM service_status WHERE name='collection_monitor'")).fetchone()
            assert original['state']=='degraded' and not funded_ready(original,datetime.now(timezone.utc))
            assert (await (await conn.execute('SELECT count(*) AS n FROM coverage_gap WHERE recovered_at IS NULL')).fetchone())['n']==1


@pytest.mark.parametrize('checks,overrides',[
    ([],{}),(None,{}),('monitor_unrecovered_gaps',{}),([1],{}),
    (WARNINGS,{'version':'unknown'}),
    *[(WARNINGS+[code],{}) for code in ('monitor_disk','monitor_clock','monitor_snapshot_minutes',
        'monitor_overdue_archives','monitor_collection_integrity','monitor_database','unknown_check')],
])
def test_degraded_missing_malformed_or_operational_checks_still_deny_enablement(client,database,checks,overrides):
    source,auditor=identities(Path.cwd());approve(database,source,auditor);health(database,auditor)
    monitor(database,checks,**overrides)
    login(client)
    assert 'monitor_not_healthy' in state(client)['blockers'] and not state(client)['can_enable']
    assert client.post('/research-control',data=form(client)).status_code==409


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['stale_monitor','future_monitor','missing_monitor','stale_capture','missing_data'])
async def test_historical_warning_exception_never_bypasses_freshness_or_audited_data(settings,fault):
    source,auditor=identities(Path.cwd());approve(settings.database_dsn,source,auditor);health(settings.database_dsn,auditor)
    monitor(settings.database_dsn)
    with psycopg.connect(settings.database_dsn) as conn:
        if fault=='stale_monitor':conn.execute("UPDATE service_status SET updated_at=now()-interval '151 seconds' WHERE name='collection_monitor'")
        if fault=='future_monitor':conn.execute("UPDATE service_status SET updated_at=now()+interval '1 minute' WHERE name='collection_monitor'")
        if fault=='missing_monitor':conn.execute("DELETE FROM service_status WHERE name='collection_monitor'")
        if fault=='stale_capture':conn.execute("UPDATE service_status SET updated_at=now()-interval '151 seconds' WHERE name='snapshot_collector'")
        if fault=='missing_data':conn.execute("UPDATE service_status SET state='waiting',details='{}' WHERE name='collection_integrity'")
        value=conn.execute('SELECT research_graph_health()').fetchone()[0]
        blockers=conn.execute('SELECT research_enable_blockers(%s,%s)',(source,auditor)).fetchone()[0]
    value['expected_auditor_hash']=auditor
    assert blockers and set(blockers)<=set(graph_spec.ready(value,source))
    if fault!='missing_data':
        async with make_pool(settings.database_dsn) as pool:
            async with pool.connection() as conn:assert not await collection_healthy(conn,datetime.now(timezone.utc))


def test_operational_projection_and_unresolved_history_survive_database_restore(database,tmp_path):
    source,auditor=identities(Path.cwd());approve(database,source,auditor);health(database,auditor)
    monitor(database)
    with psycopg.connect(database) as conn:
        before=conn.execute('SELECT research_graph_health(),research_enable_blockers(%s,%s)',(source,auditor)).fetchone()
    dump=tmp_path/'monitor.dump'
    subprocess.run(['pg_dump','-Fc','-f',str(dump),database],check=True,capture_output=True)
    with psycopg.connect(database,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','-d',database,str(dump)],check=True,capture_output=True)
    recipe=Path('deploy/restore-check.sh').read_text()
    start=recipe.index('  -- research_operational_monitor_restore_v1_begin')
    end=recipe.index('  -- research_operational_monitor_restore_v1_end',start)
    with psycopg.connect(database) as conn:
        assert conn.execute('SELECT research_graph_health(),research_enable_blockers(%s,%s)',(source,auditor)).fetchone()==before
        conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
        conn.execute('ALTER FUNCTION research_graph_health() SECURITY INVOKER')
        with pytest.raises(psycopg.errors.RaiseException,match='operational monitor projection'):
            with conn.transaction():conn.execute('DO $$ BEGIN\n'+recipe[start:end]+'END $$;')
        conn.rollback()
