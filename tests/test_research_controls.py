"""Labeled owner-control mechanics; no actual research/service/provider starts."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import re
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
import pytest

from peritus.operations import research_control
from peritus.web.auth import COOKIE,digest,fingerprint
from test_auth import login
from test_capture_boundary import ROLE,install_grants


def health(database,auditor):
    now=datetime.now(timezone.utc);end=now.replace(hour=0,minute=0,second=0,microsecond=0)
    dates=[(end-timedelta(days=n)).date().isoformat() for n in range(14,0,-1)]
    data={'development_data_ready':True,'development_dates':dates,'development_begins_at':dates[0]+'T00:00:00+00:00',
        'development_ends_at':end.isoformat(),'auditor_hash':auditor,'audit_backlog':0,'integrity_failure_rounds':0}
    with psycopg.connect(database) as conn:
        assert conn.info.dbname=='peritus_test'
        for name,state,details in [('snapshot_collector','observing',{}),('collection_monitor','healthy',{}),('collection_integrity','ready',data)]:
            conn.execute('''INSERT INTO service_status(name,state,summary,details) VALUES(%s,%s,'labeled fixture',%s)
                ON CONFLICT(name) DO UPDATE SET state=excluded.state,details=excluded.details,updated_at=clock_timestamp()''',(name,state,Jsonb(details)))
    return data


def approve(database,source,auditor,revision=0,request_id=None):
    with psycopg.connect(database,row_factory=dict_row) as conn:
        return conn.execute('SELECT research_approve_source(%s,%s,%s,%s) AS value',(request_id or uuid.uuid4(),source,auditor,revision)).fetchone()['value']


def form(client,action='enable'):
    page=client.get('/research');assert page.status_code==200
    # Read only this form: logout has a separate CSRF input on the same page.
    block=re.search(r'<form[^>]*id="research-control-form".*?</form>',page.text,re.S).group()
    fields=dict(re.findall(r'name="([a-z_]+)" value="([^"]*)"',block));fields['action']=action
    return fields


def state(client):return client.get('/api/status').json()['research_control']


def test_login_csrf_origins_input_bounds_and_unsupported_funded_controls_are_denied(client,database):
    assert client.post('/research-control',data={},follow_redirects=False).status_code==303
    assert login(client).status_code==303
    fields=form(client)
    assert client.post('/research-control',data=fields|{'csrf':'bad'}).status_code==403
    assert client.post('/research-control',data=fields,headers={'Origin':'https://other.example'}).status_code==403
    for fields_changed in (fields|{'action':'funded'},fields|{'authorized_capital':'1'},fields|{'revision':'01'},fields|{'request_id':'not-uuid'}):
        assert client.post('/research-control',data=fields_changed).status_code==400
    assert client.post('/research-control',data=fields|{'source_hash':'0'*64}).status_code==409
    assert client.post('/research-control',data=fields).status_code==409
    with psycopg.connect(database) as conn:
        assert conn.execute('SELECT research_running,execution_mode,authorized_capital FROM control').fetchone()==(False,'disabled',0)
        assert conn.execute('SELECT count(*) FROM research_control_event').fetchone()==(0,)


def test_insufficient_history_then_deliberate_enable_duplicate_pause_and_original_approval_receipts(client,database):
    assert login(client).status_code==303
    initial=state(client);source=initial['runtime_source_hash'];auditor=initial['auditor_hash']
    rid=uuid.uuid4();receipt=approve(database,source,auditor,request_id=rid)
    assert receipt['enabled'] is False and not receipt['trading_authorized']
    assert 'fourteen_audited_days_unavailable' in state(client)['blockers']
    assert client.post('/research-control',data=form(client)).status_code==409
    accepted=health(database,auditor);before=state(client)
    assert before['can_enable'] and before['revision']==1 and not before['enabled']
    enable=form(client);done=client.post('/research-control',data=enable,follow_redirects=False);assert done.status_code==303
    assert state(client)['enabled'] and state(client)['revision']==2
    assert client.get('/api/status').json()['data_readiness']['research_enabled'] is True
    assert client.post('/research-control',data=enable,follow_redirects=False).status_code==303
    assert state(client)['revision']==2
    pause=form(client,'pause');assert client.post('/research-control',data=pause,follow_redirects=False).status_code==303
    assert state(client)['revision']==3 and not state(client)['enabled']
    # Original approval reply cannot reapply its pause or overwrite the revision.
    assert approve(database,source,auditor,request_id=rid)==receipt|{'deduplicated':True}
    with psycopg.connect(database,row_factory=dict_row) as conn:
        assert conn.execute('SELECT research_revision,execution_mode,authorized_capital FROM control').fetchone()=={'research_revision':3,'execution_mode':'disabled','authorized_capital':0}
        assert conn.execute("SELECT details FROM service_status WHERE name='collection_integrity'").fetchone()['details']==accepted
        assert conn.execute('SELECT action FROM research_control_event ORDER BY revision').fetchall()==[{'action':'approve_source'},{'action':'enable'},{'action':'pause'}]
        assert conn.execute('SELECT count(*) AS n FROM model_operation').fetchone()['n']==0


@pytest.mark.parametrize('fault,reason',[('collector_old','collector_not_healthy'),('monitor_future','monitor_not_healthy'),
    ('integrity_old','fourteen_audited_days_unavailable'),('wrong_auditor','fourteen_audited_days_unavailable'),
    ('duplicate_dates','fourteen_audited_days_unavailable'),('future_dates','fourteen_audited_days_unavailable'),
    ('malformed_dates','fourteen_audited_days_unavailable'),('source_changed','engineering_source_not_approved')])
def test_enable_rechecks_current_evidence_and_source_at_the_database_boundary(client,database,fault,reason):
    login(client);initial=state(client);source,auditor=initial['runtime_source_hash'],initial['auditor_hash']
    approve(database,source,auditor);data=health(database,auditor);fields=form(client)
    with psycopg.connect(database) as conn:
        if fault=='collector_old':conn.execute("UPDATE service_status SET updated_at=now()-interval '151 seconds' WHERE name='snapshot_collector'")
        if fault=='monitor_future':conn.execute("UPDATE service_status SET updated_at=now()+interval '1 minute' WHERE name='collection_monitor'")
        if fault=='integrity_old':conn.execute("UPDATE service_status SET updated_at=now()-interval '301 seconds' WHERE name='collection_integrity'")
        if fault=='source_changed':conn.execute("UPDATE control SET research_engineering_hash=%s",('a'*64,))
        if fault=='wrong_auditor':data['auditor_hash']='b'*64
        if fault=='duplicate_dates':data['development_dates']=[data['development_dates'][0]]*14
        if fault=='future_dates':data['development_dates']=[(datetime.now(timezone.utc)+timedelta(days=n)).date().isoformat() for n in range(14)]
        if fault=='malformed_dates':data['development_dates'][4]='not-a-date'
        if fault in ('wrong_auditor','duplicate_dates','future_dates','malformed_dates'):
            conn.execute("UPDATE service_status SET details=%s WHERE name='collection_integrity'",(Jsonb(data),))
    denied=client.post('/research-control',data=fields)
    assert denied.status_code==409 and reason in denied.json()['blockers']
    assert not state(client)['enabled'] and state(client)['revision']==1


def test_stale_revision_and_source_approval_pause_active_research_without_starting_services(client,database):
    login(client);initial=state(client);source,auditor=initial['runtime_source_hash'],initial['auditor_hash']
    approve(database,source,auditor);health(database,auditor);old=form(client)
    # A new administrator decision invalidates old browser confirmation.
    approve(database,source,auditor,1)
    assert client.post('/research-control',data=old).status_code==409
    assert client.post('/research-control',data=form(client),follow_redirects=False).status_code==303
    assert state(client)['enabled']
    approve(database,source,auditor,3)
    assert not state(client)['enabled'] and state(client)['revision']==4
    with psycopg.connect(database) as conn:assert conn.execute('SELECT count(*) FROM research_graph_task').fetchone()==(0,)


def test_concurrent_same_request_deduplicates_and_distinct_stale_enable_requests_serialize(client,settings,database):
    login(client);initial=state(client);source,auditor=initial['runtime_source_hash'],initial['auditor_hash']
    approve(database,source,auditor);health(database,auditor)
    actor=digest(client.app.state.settings,client.cookies.get(COOKIE));password=fingerprint(client.app.state.settings);rid=uuid.uuid4()
    def execute(identity):
        with psycopg.connect(database,row_factory=dict_row) as conn:
            return conn.execute('SELECT research_set_enabled(%s,\'enable\',%s,%s,1,%s,%s) AS value',(identity,source,auditor,actor,password)).fetchone()['value']
    with ThreadPoolExecutor(max_workers=2) as pool:replies=list(pool.map(execute,[rid,rid]))
    assert sum(r['deduplicated'] for r in replies)==1 and state(client)['revision']==2
    with pytest.raises(psycopg.errors.RaiseException,match='revision'):execute(uuid.uuid4())
    with psycopg.connect(database) as conn:
        assert conn.execute('SELECT count(*) FROM research_control_event').fetchone()==(2,)


def test_session_is_rechecked_by_function_after_middleware_and_duplicate_replies_do_not_bypass_revocation(client,settings,database):
    login(client);initial=state(client);source,auditor=initial['runtime_source_hash'],initial['auditor_hash']
    approve(database,source,auditor);health(database,auditor);fields=form(client)
    actor=digest(client.app.state.settings,client.cookies.get(COOKIE));password=fingerprint(client.app.state.settings)
    with psycopg.connect(database) as conn:conn.execute('DELETE FROM dashboard_session WHERE token_hash=%s',(actor,))
    with psycopg.connect(database) as conn:
        with pytest.raises(psycopg.errors.RaiseException,match='owner session'):
            with conn.transaction():conn.execute("SELECT research_set_enabled(%s,'enable',%s,%s,1,%s,%s)",(uuid.UUID(fields['request_id']),source,auditor,actor,password))
    assert client.post('/research-control',data=fields,follow_redirects=False).status_code==303 # Login redirect, no mutation.
    with psycopg.connect(database) as conn:assert conn.execute('SELECT research_running,research_revision FROM control').fetchone()==(False,1)


@pytest.mark.parametrize('identity',['peritus_lab','peritus_agent','peritus_research','peritus_evaluator','peritus_collector','peritus_check','peritus_model'])
def test_runtime_permissions_cannot_approve_sources_write_raw_control_or_change_control_evidence(database,identity):
    with psycopg.connect(database) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
        for sql in ("UPDATE control SET research_running=true","UPDATE control SET research_engineering_hash=repeat('a',64)",
            'SELECT * FROM research_control_event','DELETE FROM research_control_event',
            "SELECT research_approve_source(gen_random_uuid(),repeat('a',64),repeat('b',64),0)"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(sql)
        allowed=conn.execute("SELECT has_function_privilege(current_user,'research_set_enabled(uuid,text,text,text,bigint,text,text)','EXECUTE')").fetchone()[0]
        assert allowed==(identity=='peritus_lab')
        if identity=='peritus_lab':
            value=conn.execute("SELECT research_operator_state(repeat('a',64),repeat('b',64))").fetchone()[0]
            assert value['trading_authorized'] is False and not value['can_enable']
        conn.rollback()


def test_root_source_approval_denies_before_reading_config_database_or_credentials(monkeypatch):
    monkeypatch.setattr(research_control.os,'geteuid',lambda:1000)
    monkeypatch.setattr(research_control,'identities',lambda *a:(_ for _ in ()).throw(AssertionError('No source/config read')))
    monkeypatch.setattr(research_control.subprocess,'run',lambda *a,**k:(_ for _ in ()).throw(AssertionError('No subprocess')))
    with pytest.raises(PermissionError,match='requires root'):research_control.approve_source('a'*64,0,uuid.uuid4())


def test_control_receipts_survive_original_database_restore_and_no_poll_hashes_or_starts_work(client,database,tmp_path,monkeypatch):
    login(client);initial=state(client);source,auditor=initial['runtime_source_hash'],initial['auditor_hash']
    approve(database,source,auditor);health(database,auditor)
    fields=form(client);assert client.post('/research-control',data=fields,follow_redirects=False).status_code==303
    before=state(client);dump=tmp_path/'controls.dump'
    done=subprocess.run(['pg_dump','-Fc','-f',str(dump),database],capture_output=True);assert done.returncode==0,done.stderr.decode()
    # Close pooled connections before dropping only the serialized test schema.
    client.portal.call(client.app.state.pool.close)
    with psycopg.connect(database,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    done=subprocess.run(['pg_restore','--no-owner','-d',database,str(dump)],capture_output=True);assert done.returncode==0,done.stderr.decode()
    from peritus.web.app import create_app
    from fastapi.testclient import TestClient
    app=create_app(client.app.state.settings)
    with TestClient(app,base_url='https://testserver') as cold:
        login(cold)
        current=state(cold);assert current==before
        with psycopg.connect(database) as conn:
            source=Path('deploy/restore-check.sh').read_text()
            start=source.index('  -- research_operator_control_restore_v1_begin');end=source.index('  -- research_operator_control_restore_v1_end',start)
            conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        def forbidden(*a,**k):raise AssertionError('Polling cannot hash source or perform work')
        monkeypatch.setattr(research_control,'identities',forbidden)
        assert state(cold)==before and cold.get('/research').status_code==200
        with psycopg.connect(database,row_factory=dict_row) as conn:
            rows=conn.execute('SELECT action,evidence FROM research_control_event ORDER BY revision').fetchall()
            assert [r['action'] for r in rows]==['approve_source','enable']
            assert all(r['evidence']['trading_authorized'] is False for r in rows)
            with pytest.raises(psycopg.errors.RaiseException):
                with conn.transaction():conn.execute('DELETE FROM research_control_event')


def test_control_polling_keeps_original_form_revision_and_disables_stale_or_disconnected_actions(tmp_path):
    from test_execution_journal import node_runtime
    source=Path('src/peritus/web/static/app.js').read_text()
    script=r"""
      import vm from 'node:vm';import assert from 'node:assert/strict';
      const script=process.argv[1];
      async function scenario(control,fail=false) {
        const buttons=[{disabled:false},{disabled:false}], form={elements:{revision:{value:'1'},source_hash:{value:'a'}}};
        const nodes={'#connection':{dataset:{}},'#updated':{dateTime:'2026-10-24T00:00:00Z'},'#research-control-state':{},
          '#research-control-blockers':{},'#research-control-revision':{},'#research-source-state':{},
          '#research-control-form':form,'#enable-research':buttons[0],'#pause-research':buttons[1]};
        let refresh;
        const ctx={document:{querySelector:k=>nodes[k]??null,querySelectorAll:k=>k==='#research-control-form button'?buttons:[]},
          window:{setTimeout:f=>{refresh=f;}},Date,AbortSignal,location:{assign:()=>{}},
          fetch:async()=>{if(fail)throw Error('fixture unavailable');return {ok:true,status:200,json:async()=>({
            research_control:control,counts:{},spend:{},services:[],issues:[],research_runs:[],strategy_library:{},as_of:'2026-10-24T00:00:00Z'})};}};
        vm.runInNewContext(script,ctx);await new Promise(setImmediate);await refresh();return {buttons,form};
      }
      const control={enabled:false,revision:1,blockers:[],approved_source_hash:'a',runtime_source_hash:'a',can_enable:true,can_pause:false};
      const ready=await scenario(control);assert.equal(ready.buttons[0].disabled,false);assert.equal(ready.buttons[1].disabled,true);
      for(const changed of [{revision:2},{runtime_source_hash:'b'}]) {
        const stale=await scenario({...control,...changed});assert.ok(stale.buttons.every(x=>x.disabled));assert.equal(stale.form.elements.revision.value,'1');
      }
      const down=await scenario(control,true);assert.ok(down.buttons.every(x=>x.disabled));
    """
    done=subprocess.run([node_runtime(),'--input-type=module','-e',script,source],capture_output=True,text=True,timeout=15)
    assert done.returncode==0,done.stdout+done.stderr


@pytest.mark.parametrize('identity',['peritus_lab','peritus_agent','peritus_research'])
def test_upgrade_removes_stale_column_control_grants_and_preflight_detects_function_drift(database,identity):
    from peritus.operations.boundary import database_checks
    with psycopg.connect(database,row_factory=dict_row) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        conn.execute(f'GRANT UPDATE(research_running),INSERT(research_running) ON control TO {ROLE}')
        install_grants(conn,identity)
        report=database_checks(conn,{identity:ROLE})[identity]
        assert report['passed'] and not report['operator_controls']['raw_control_writable']
        conn.execute(f'GRANT EXECUTE ON FUNCTION research_approve_source(uuid,text,text,bigint) TO {ROLE}')
        assert not database_checks(conn,{identity:ROLE})[identity]['passed']
        conn.rollback()


def test_root_wrapper_binds_exact_installed_identity_and_prepares_only_fixed_key_free_owner_sql(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(research_control.os,'geteuid',lambda:0)
    # Inspect the deployed hierarchy without touching it or reading settings.
    class PathFixture:
        def __init__(self,value):self.value=value;self.parents=[]
        def lstat(self):return SimpleNamespace(st_uid=0,st_mode=0o40755)
        def is_symlink(self):return False
        def is_dir(self):return True
    monkeypatch.setattr(research_control,'Path',PathFixture)
    monkeypatch.setattr(research_control,'identities',lambda p:('a'*64,'b'*64))
    calls=[];rid=uuid.uuid4()
    def run(argv,**kwargs):
        calls.append((argv,kwargs));return SimpleNamespace(returncode=0,stdout=json.dumps({'enabled':False,'trading_authorized':False}))
    monkeypatch.setattr(research_control.subprocess,'run',run)
    result=research_control.approve_source('a'*64,7,rid)
    assert result=={'enabled':False,'trading_authorized':False}
    argv,options=calls[0]
    assert argv[:5]==['/usr/sbin/runuser','-u','postgres','--','/usr/bin/psql'] and '--dbname' in argv and 'peritus' in argv
    query=argv[-1];assert 'SET ROLE peritus_owner' in query and str(rid) in query and ',7)' in query
    assert options['env']=={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'} and options['timeout']==15
    with pytest.raises(ValueError,match='differs'):research_control.approve_source('c'*64,7,rid)
    assert len(calls)==1
