"""Exercise the dashboard renderer against the same independent checks as the API."""
from pathlib import Path
import subprocess

from test_execution_journal import node_runtime


def test_progress_distinguishes_admission_worker_freshness_and_recovery():
    script = r"""
    import assert from 'node:assert/strict';
    import vm from 'node:vm';
    const el=()=>({dataset:{},replaceChildren(...items){this.children=items;}});
    const nodes=Object.fromEntries(['pipeline-state','admission-state','pipeline-summary',
        'live-blockers','research-running'].map(id=>['#'+id,el()]));
    const window={addEventListener(){},dispatchEvent(){}};
    const document={querySelector:s=>nodes[s],querySelectorAll:()=>[],getElementById:()=>null,
        createElement:el,body:{classList:{toggle(){}}}};
    vm.runInNewContext(process.argv[1],{window,document,location:{hash:''},CustomEvent:class{}});
    const now='2026-12-26T04:32:00Z';
    const service={name:'research_job',state:'running',details:{job_id:'job-1',kind:'packet_verification'}};
    const watch={name:'research_progress_monitor',state:'working',updated_at:now,details:{}};
    const progress={worker_fresh:true,state:'development_queued',round_jobs:{running:0,queued:1}};
    const worker={job_id:'job-1',state:'running',attempt:2};
    const control={enabled:true,blockers:[]};
    function show(title,badge) {
      window.PeritusWorkspace.render({as_of:now,workspace:{account:{},strategies:[]},
        research_diagnostics:{worker},research_progress:progress,research_control:control,
        services:[service,watch],lifecycle:[{state:progress.state}]});
      assert.equal(nodes['#pipeline-state'].textContent,title);
      assert.equal(nodes['#admission-state'].textContent,badge);
    }
    show('Verifying inputs','Gates clear');
    assert.match(nodes['#pipeline-summary'].textContent,/Attempt 2 of 2/);
    service.details.kind='factor_screen';
    show('Screening a strategy','Gates clear');
    worker.job_id='old';
    show('Worker status unavailable','Check status');
    worker.job_id='job-1';
    progress.worker_fresh=false;
    show('Worker status unavailable','Check status');
    assert.equal(nodes['#research-running'].textContent,'—');
    watch.state='waiting';watch.details.reason='fresh_worker_heartbeat_unavailable';
    show('Worker update overdue','Gates clear');
    watch.updated_at='2026-12-26T04:29:29Z';
    show('Progress unavailable','Check status');
    control.blockers=['monitor_not_healthy'];progress.failed_checks=[{summary:'Backup overdue'}];
    show('Research blocked','Blocked');
    assert.equal(nodes['#live-blockers'].children[0].textContent,'Backup overdue');
    control.enabled=false;show('Research paused','Paused');
    control.enabled=true;control.blockers=[];progress.failed_checks=[];
    watch.updated_at=now;watch.state='recovering';watch.details.reason='original_result_publication_headroom_unavailable';
    show('Waiting for space to publish','Gates clear');
    watch.state='stalled';show('Research stalled','Needs review');
    for (const reason of ['decision_allowance_exhausted','duplicate_screen_exhaustion',
        'original_technical_attempts_exhausted','model_operation_terminal']) {
      watch.details.reason=reason;show('Planning stopped','Needs review');
    }
    assert.match(nodes['#pipeline-summary'].textContent,/without a usable response/);
    watch.details.reason='scoped_context_exceeds_decision_bound';show('Planning stopped','Needs review');
    watch.state='planning';show('Planning an experiment','Gates clear');
    window.PeritusWorkspace.availability(false);
    assert.equal(nodes['#admission-state'].textContent,'Unavailable');
    assert.equal(nodes['#pipeline-state'].textContent,'Research status unavailable');
    progress.worker_fresh=true;watch.state='working';
    show('Screening a strategy','Gates clear');
    """
    source = Path('src/peritus/web/static/workspace.js').read_text()
    subprocess.run([node_runtime(), '--input-type=module', '-e', script, source], check=True, timeout=15)


def test_history_counts_are_optional_and_timeout_does_not_hide_live_status(client,settings):
    import psycopg
    from test_auth import login

    assert client.get('/api/status?counts=false').status_code==401
    assert login(client).status_code==303
    full=client.get('/api/status').json()
    assert full['counts']['snapshot_rounds']==0
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test'
        # Track even rolled-back calls, including ones made during HTML rendering.
        conn.execute("CREATE SEQUENCE fixture_counts")
        conn.execute("""CREATE OR REPLACE FUNCTION capture_health_counts() RETURNS TABLE(
            discovered bigint, verified bigint, segments bigint, pending_uploads bigint,
            snapshot_rounds bigint, tracked_pools bigint, gaps bigint)
            LANGUAGE plpgsql AS $$ BEGIN
              PERFORM nextval('fixture_counts');
              RAISE EXCEPTION 'canceling statement due to statement timeout' USING ERRCODE='57014';
            END $$""")
        for page in ('/research','/performance'):
            assert client.get(page).status_code==200
        light=client.get('/api/status?counts=false').json()
        assert light['counts'] is None and light['control']==full['control']
        assert not conn.execute('SELECT is_called FROM fixture_counts').fetchone()[0]
        partial=client.get('/api/status').json()
        assert partial['counts'] is None and partial['research_control']==full['research_control']
        assert partial['services']==full['services']
        assert 'data-count="discovered">Unavailable<' in client.get('/').text
        assert conn.execute('SELECT last_value FROM fixture_counts').fetchone()==(2,)
