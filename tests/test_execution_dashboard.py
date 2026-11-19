"""Authenticated stored execution projections, not funded permission."""
import json
from pathlib import Path
import subprocess
import uuid

import psycopg
from psycopg.rows import dict_row
import pytest
from fastapi.testclient import TestClient

from peritus.web.app import create_app
from peritus.web.evidence import wallet_performance
from peritus.execution.wallet_ledger_store import LedgerStore
from peritus.execution.wallet_risk_store import RiskStore
from peritus.operations import execution_control
from test_activation import ready_fixture
from test_auth import login
from test_capture_boundary import ROLE,install_grants
from test_wallet_ledger import WALLET
from peritus.research.files import canonical
from peritus.web.auth import COOKIE
import hashlib


def test_initial_dashboard_never_infers_empty_wallet_or_risk_is_ready(client):
    assert client.get('/api/status').status_code==401
    assert login(client).status_code==303
    value=client.get('/api/status').json()['execution']
    assert value['version']=='execution_dashboard_status_v1' and value['projection_only']
    assert value['wallet'] is None and value['risk'] is None and value['daily'] is None
    assert value['authority']['mode']=='disabled' and value['authority']['capital_lamports']=='0'
    assert value['signing_authorized'] is False and value['submission_authorized'] is False
    page=client.get('/').text
    assert 'Execution disabled' in page and 'Authorized capital: 0 lamports' in page
    assert 'View account' in page
    assert 'No readiness is inferred from an empty account' in client.get('/performance').text


@pytest.mark.asyncio
async def test_owner_approved_funded_state_and_retained_stops_are_visible_without_replay(settings,monkeypatch):
    settings,authority,_,_,release,ledger,risk,_,_=await ready_fixture(settings,monkeypatch)
    authority.activate(WALLET,uuid.uuid4(),1,release,'1000000000')
    risk.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'effect_discrepancy','evidence_hash':'a'*64})
    def forbidden(*args,**kwargs):raise AssertionError('Page reads cannot replay journals or execute owner controls')
    monkeypatch.setattr(LedgerStore,'load',forbidden)
    monkeypatch.setattr(RiskStore,'load',forbidden)
    monkeypatch.setattr(execution_control,'run_request',forbidden)
    with TestClient(create_app(type(settings).model_validate(settings.model_dump())),base_url='https://testserver') as client:
        assert login(client).status_code==303
        value=client.get('/api/status').json()['execution']
        assert value['authority']['mode']=='funded' and value['authority']['capital_lamports']=='1000000000'
        assert value['wallet']['projection_present'] and value['wallet']['native_wallet_lamports']=='1000000000'
        assert value['risk']['latched_reasons']==['effect_discrepancy'] and value['risk']['reconciliation_required']
        assert value['risk']['drawdown_fraction']=={'loss_units':'0','peak_units':'1000000000'}
        assert value['daily']['recorded_eligible'] is True
        assert value['signing_authorized'] is False and value['submission_authorized'] is False
        assert 'submissions' not in value['risk'] and 'token_accounts' not in value['wallet']
        strategies=client.get('/api/status').json()['workspace']['strategies']
        assert strategies[0]['status']=='active' and strategies[0]['release_id']==str(release)
        page=client.get('/').text
        assert 'Execution funded' in page and 'Authorized capital: 1000000000 lamports' in page
        assert 'No release is activated' not in page
        pnl=client.get('/api/status').json()['pnl']['funded']
        assert pnl['accounting_complete'] and pnl['native_wallet_sol']=='1' and pnl['realized_pnl_sol']=='0'
        assert not pnl['current_executable_value_available']
        assert 'Actual wallet accounting' in client.get('/performance').text


@pytest.mark.parametrize('identity',['peritus_lab','peritus_agent','peritus_research','peritus_evaluator','peritus_collector','peritus_check','peritus_model'])
def test_only_dashboard_gets_bounded_status_without_private_financial_access(database,identity):
    with psycopg.connect(database,row_factory=dict_row) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}')
        install_grants(conn,identity);conn.execute(f'SET LOCAL ROLE {ROLE}')
        if identity=='peritus_lab':
            assert conn.execute('SELECT execution_dashboard_status() AS value').fetchone()['value']['authority']['mode']=='disabled'
        else:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute('SELECT execution_dashboard_status()')
        for sql in ('SELECT * FROM execution_wallet_book','SELECT * FROM execution_wallet_event',
            'SELECT * FROM execution_risk_book','SELECT * FROM execution_risk_event','SELECT * FROM execution_control_event'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():conn.execute(sql)
        conn.rollback()


def test_execution_renderer_escapes_stored_strings_and_clears_missing_projection(tmp_path):
    harness=tmp_path/'execution-view.cjs'
    harness.write_text('''const fs=require('fs'),vm=require('vm'),assert=require('assert');
const nodes={};class Node{constructor(text=''){this.textContent=text;this.children=[];}append(...x){this.children.push(...x)}replaceChildren(){this.children=[]}set innerHTML(x){throw Error('unsafe HTML')}}
for(const key of ['#connection','#updated','#execution-view','#execution-view-state'])nodes[key]=new Node();nodes['#updated'].dateTime=new Date().toISOString();
const context={document:{querySelector:key=>nodes[key]||null,querySelectorAll:()=>[],createElement:()=>new Node()},Date,window:{setTimeout:()=>{}}};
vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context);
const attack='<img src=x onerror=alert(1)>';
vm.runInContext('renderExecution',context)({as_of:'fixture',authority:{mode:'funded',capital_lamports:'1000000000',revision:2,wallet:attack},
nonterminal_intents:1,wallet:{projection_present:true,history_complete:false,reconciliation_required:true,pending_count:1,position_count:1,positions:[{mint:attack,units:'2',basis_known:false}]},
risk:{projection_present:true,latched_reasons:[attack],drawdown_fraction:null},daily:null});
function all(node){return [node.textContent,...node.children.flatMap(all)].join(' ')}
assert.match(all(nodes['#execution-view']),/unknown/);assert.ok(all(nodes['#execution-view']).includes(attack));
vm.runInContext('renderExecution',context)(null);assert.equal(nodes['#execution-view-state'].textContent,'UNAVAILABLE');
assert.ok(!all(nodes['#execution-view']).includes(attack));
''')
    node='/home/ubuntu/peritus/local_work/runtime/node24/node-v24.22.1-linux-x64/bin/node'
    result=subprocess.run([node,str(harness),'src/peritus/web/static/app.js'],capture_output=True,text=True,timeout=10)
    assert result.returncode==0,result.stderr


def proof(command,token='A'*64):
    return canonical({'session_token':token,'password_fingerprint':'b'*64,'command':command})


@pytest.mark.asyncio
async def test_transient_owner_session_worker_calls_same_restriction_and_duplicate_gate(settings,monkeypatch,tmp_path):
    settings,authority,envelope,_,_,_,_,_,_=await ready_fixture(settings,monkeypatch)
    token='A'*64
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('''INSERT INTO dashboard_session(token_hash,password_fingerprint,expires_at,execution_token_hash)
            VALUES(%s,%s,now()+interval '1 hour',%s)''',('c'*64,'b'*64,hashlib.sha256(token.encode()).hexdigest()))
    command={'version':'owner_execution_command_v1','id':str(uuid.uuid4()),'engineering_hash':envelope.engineering_hash,
        'wallet':WALLET,'action':'restrict','expected_revision':1,'mode':'halted'}
    data=proof(command,token)
    result=execution_control.run_dashboard_request(settings.database_dsn,data,Path('config'))
    assert result['receipt']['state']['mode']=='halted' and not result['signing_authorized']
    again=execution_control.run_dashboard_request(settings.database_dsn,data,Path('config'))
    assert again['receipt']==result['receipt']|{'deduplicated':True}
    dump=tmp_path/'dashboard-owner.dump'
    subprocess.run(['pg_dump','-Fc','--no-owner','--no-privileges','-f',str(dump),settings.database_dsn],capture_output=True,check=True,timeout=20)
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    subprocess.run(['pg_restore','--exit-on-error','--no-owner','--no-privileges','-d',settings.database_dsn,str(dump)],capture_output=True,check=True,timeout=20)
    assert execution_control.run_dashboard_request(settings.database_dsn,data,Path('config'))==again
    recipe=Path('deploy/restore-check.sh').read_text()
    check=recipe.split('-- execution_dashboard_restore_v1_begin')[1].split('-- execution_dashboard_restore_v1_end')[0]
    with psycopg.connect(settings.database_dsn) as conn:conn.execute('DO $$ BEGIN\n'+check+'END $$;')
    with psycopg.connect(settings.database_dsn) as conn:conn.execute('DELETE FROM dashboard_session')
    with pytest.raises(PermissionError,match='current_owner_session'):
        execution_control.run_dashboard_request(settings.database_dsn,data,Path('config'))
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        assert authority.state(authority.root(conn))['mode']=='halted'


@pytest.mark.parametrize('fault',['missing','expired','idle','future','password','token'])
def test_owner_worker_refuses_revoked_stale_or_wrong_session_before_financial_work(database,monkeypatch,fault):
    token='A'*64
    command={'id':str(uuid.uuid4()),'engineering_hash':'a'*64,'wallet':WALLET,'action':'status'}
    with psycopg.connect(database) as conn:
        if fault!='missing':
            conn.execute('''INSERT INTO dashboard_session(token_hash,password_fingerprint,expires_at,execution_token_hash)
                VALUES(%s,%s,now()+interval '1 hour',%s)''',('c'*64,'b'*64,hashlib.sha256(token.encode()).hexdigest()))
        if fault=='expired':conn.execute("UPDATE dashboard_session SET expires_at=now()-interval '1 second'")
        if fault=='idle':conn.execute("UPDATE dashboard_session SET last_seen=now()-interval '31 minutes'")
        if fault=='future':conn.execute("UPDATE dashboard_session SET last_seen=now()+interval '1 second'")
        if fault=='password':conn.execute("UPDATE dashboard_session SET password_fingerprint=%s",('d'*64,))
    def forbidden(*args):raise AssertionError('No financial replay or authority before current owner session')
    monkeypatch.setattr(execution_control,'run_request',forbidden)
    with pytest.raises(PermissionError):execution_control.run_dashboard_request(database,proof(command,'B'*64 if fault=='token' else token),Path('config'))


@pytest.mark.parametrize('action',['approve_envelope','clear_stop','review_source'])
def test_dashboard_cannot_delegate_root_reviewed_actions(action):
    # Parse the actual typed command first: valid root bodies remain refused.
    from test_execution_control import request
    from test_activation import envelope
    values={'expected_revision':0}
    if action=='approve_envelope':values['envelope']=envelope(uuid.uuid4(),'a'*64).model_dump(mode='json')
    elif action=='clear_stop':values|={'risk_head_hash':'c'*64,'wallet_head_hash':'d'*64,'reason':'Reviewed fixture'}
    else:values|={'risk_head_hash':'c'*64,'wallet_head_hash':'d'*64,'reason':'Reviewed fixture',
        'expected_review_sequence':0,'previous_review_hash':'0'*64,'review_evidence_hash':'e'*64}
    command=request('a'*64,action,**values).model_dump(mode='json')
    with pytest.raises(PermissionError,match='separate_root_review'):execution_control.dashboard_request(proof(command))


@pytest.mark.asyncio
async def test_authenticated_route_uses_current_login_proof_and_same_owner_function(settings,monkeypatch):
    settings,authority,envelope,_,_,_,_,_,_=await ready_fixture(settings,monkeypatch)
    settings=settings.model_copy(update={'execution_dashboard_enabled':True})
    calls=[]
    def delegated(data):
        calls.append(True)
        return execution_control.run_dashboard_request(settings.database_dsn,data,Path('config'))
    monkeypatch.setattr(execution_control,'execute_dashboard',delegated)
    with TestClient(create_app(type(settings).model_validate(settings.model_dump())),base_url='https://testserver') as client:
        assert client.post('/execution-control',data={},follow_redirects=False).status_code==303
        assert not calls
        assert login(client).status_code==303
        page=client.get('/').text
        import re
        csrf=re.search(r'name="csrf" value="([^"]+)"',page).group(1)
        command={'id':str(uuid.uuid4()),'engineering_hash':envelope.engineering_hash,'wallet':WALLET,
            'action':'restrict','expected_revision':1,'mode':'halted'}
        assert client.post('/execution-control',data={'csrf':'wrong','command':json.dumps(command)}).status_code==403
        assert client.post('/execution-control',data={'csrf':csrf,'command':json.dumps(command|{'engineering_hash':'e'*64})}).status_code==409
        assert not calls
        result=client.post('/execution-control',data={'csrf':csrf,'command':json.dumps(command)})
        assert result.status_code==200 and result.json()['receipt']['state']['mode']=='halted'
        assert len(calls)==1
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            session=conn.execute('SELECT execution_token_hash FROM dashboard_session').fetchone()
            assert session['execution_token_hash']==hashlib.sha256(client.cookies.get(COOKIE).encode()).hexdigest()
            assert authority.root(conn)['execution_mode']=='halted'


def test_unprovisioned_dashboard_refuses_controls_even_for_current_owner(client):
    assert login(client).status_code==303
    import re
    page=client.get('/').text;csrf=re.search(r'name="csrf" value="([^"]+)"',page).group(1)
    result=client.post('/execution-control',data={'csrf':csrf,'command':'{}'})
    assert result.status_code==409 and 'not provisioned' in result.text


def test_transient_worker_locks_session_against_concurrent_logout(database,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    entered=Event();release=Event();token='A'*64
    with psycopg.connect(database) as conn:
        conn.execute('''INSERT INTO dashboard_session(token_hash,password_fingerprint,expires_at,execution_token_hash)
            VALUES(%s,%s,now()+interval '1 hour',%s)''',('c'*64,'b'*64,hashlib.sha256(token.encode()).hexdigest()))
    def action(*args):
        entered.set();assert release.wait(5);return {'completed':True}
    monkeypatch.setattr(execution_control,'run_request',action)
    command={'id':str(uuid.uuid4()),'engineering_hash':'a'*64,'wallet':WALLET,'action':'status'}
    with ThreadPoolExecutor(max_workers=1) as worker:
        future=worker.submit(execution_control.run_dashboard_request,database,proof(command),Path('config'))
        try:
            assert entered.wait(5)
            with psycopg.connect(database) as conn:
                conn.execute("SET LOCAL lock_timeout='100ms'")
                with pytest.raises(psycopg.errors.LockNotAvailable):conn.execute('DELETE FROM dashboard_session')
        finally:release.set()
        assert future.result(timeout=5)=={'completed':True}
    with psycopg.connect(database) as conn:conn.execute('DELETE FROM dashboard_session')
    with pytest.raises(PermissionError):execution_control.run_dashboard_request(database,proof(command),Path('config'))


def test_dashboard_wrapper_passes_only_original_proof_to_fixed_isolated_worker(monkeypatch):
    from types import SimpleNamespace
    command={'id':str(uuid.uuid4()),'engineering_hash':'a'*64,'wallet':WALLET,'action':'status'}
    data=proof(command);calls=[]
    receipt={'version':'owner_execution_result_v1','request_id':command['id'],'action':'status',
        'engineering_hash':'a'*64,'receipt':{},'signing_authorized':False,'submission_authorized':False}
    def worker(argv,**options):
        calls.append((argv,options));return SimpleNamespace(returncode=0,stdout=canonical(receipt),stderr=b'')
    monkeypatch.setattr(execution_control.subprocess,'run',worker)
    assert execution_control.execute_dashboard(data)==receipt
    argv,options=calls[0]
    assert argv==['/usr/bin/sudo','-n','-u','postgres','--','/opt/peritus/app/.venv/bin/python','-I','-B','-m','peritus.operations.execution_control','--dashboard']
    assert options['input']==data and options['env']=={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}
    monkeypatch.setattr(execution_control.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=2,stdout=b'',stderr=b'private-session-or-diagnostic'))
    with pytest.raises(RuntimeError) as refused:execution_control.execute_dashboard(data)
    assert 'private-session' not in str(refused.value) and 'A'*64 not in str(refused.value)


def test_execution_browser_retries_the_same_command_after_unknown_reply(tmp_path):
    script=tmp_path/'controls.cjs'
    script.write_text('''const fs=require('fs'),vm=require('vm'),assert=require('assert');
const elements={};for(const [name,value] of Object.entries({csrf:'fixture',request_id:'original',engineering_hash:'source',wallet:'wallet',revision:'3',action:'restrict',mode:'halted'}))elements[name]={value};
const form={elements,dataset:{enabled:'true'},querySelectorAll:()=>[],addEventListener:(event,fn)=>{form.submit=fn}};
const nodes={'#execution-control-form':form,'#execution-control-message':{},'#execution-control-result':{},'#execution-command':{},'#submit-execution-command':{}};
let resolve,calls=[];const response=new Promise(r=>{resolve=r});
const ctx={document:{querySelector:name=>nodes[name]},PeritusWorkspace:{review:async()=>true},URLSearchParams,JSON,Number,AbortSignal:{timeout:()=>null},
location:{assign:()=>{}},fetch:async(url,options)=>{calls.push(JSON.parse(options.body.get('command')));if(calls.length===1)throw Error('lost reply');return response}};
vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),ctx);
async function settle(){for(let i=0;i<8;i++)await Promise.resolve()}
(async()=>{form.submit({preventDefault:()=>{}});await settle();assert.equal(calls.length,1);
elements.request_id.value='new-identity';elements.mode.value='disabled';elements.revision.value='4';
form.submit({preventDefault:()=>{}});await settle();assert.deepEqual(calls[0],calls[1]);
assert.equal(calls[1].id,'original');assert.equal(calls[1].mode,'halted');
resolve({ok:true,status:200,redirected:false,json:async()=>({request_id:'original',action:'restrict',engineering_hash:'source',signing_authorized:false,submission_authorized:false,receipt:{}})});
await settle();assert.match(nodes['#execution-control-message'].textContent,/Original owner receipt/);
form.submit({preventDefault:()=>{}});await settle();assert.equal(calls.length,2);
})().catch(e=>{console.error(e);process.exitCode=1});
''')
    node='/home/ubuntu/peritus/local_work/runtime/node24/node-v24.22.1-linux-x64/bin/node'
    result=subprocess.run([node,str(script),'src/peritus/web/static/execution_controls.js'],capture_output=True,text=True,timeout=10)
    assert result.returncode==0,result.stderr


def test_actual_ledger_costs_and_partial_basis_display_without_double_subtracting_fees():
    from test_wallet_ledger import ledger,apply,packet,intent
    state,ok,_=apply(ledger.initial(WALLET,'1000'),packet(),i=intent())
    assert ok
    state,ok,_=apply(state,packet(12,wallet_before=893,wallet_after=958,units_before=50,units_after=30,rent_before=2,rent_after=2),
        'display-partial',intent('sell','20','70'))
    assert ok and state['realized_pnl_lamports']=='23' and state['network_fees_lamports']=='10'
    positions=[{'mint':mint,**value} for mint,value in state['positions'].items() if value['units']!='0']
    projection={'authority':{'wallet':WALLET,'release_id':str(uuid.uuid4())},'risk':None,
        'wallet':{**state,'projection_present':True,'head_hash':'a'*64,'sequence':2,'observed_at':'labeled synthetic accounting',
            'positions':positions,'position_count':len(positions),'pending_count':len(state['pending'])}}
    value=wallet_performance(projection)
    assert value['realized_pnl_sol']=='0.000000023' and value['network_fees_sol']=='0.00000001'
    assert value['positions'][0]['basis_lamports']=='63'
    assert not value['accounting_complete'] and not value['current_executable_value_available']
    assert value['recorded_nav_sol'] is None # no invented quote/NAV from raw account cash
    projection['wallet']['realized_pnl_lamports']='9007199254740993'
    assert wallet_performance(projection)['realized_pnl_sol']=='9007199.254740993'
    projection['wallet']['realized_pnl_lamports']='-1'
    assert wallet_performance(projection)['realized_pnl_sol']=='-0.000000001'
    projection['wallet']['realized_pnl_lamports']='NaN'
    assert wallet_performance(projection)['realized_pnl_sol'] is None


@pytest.mark.parametrize('which',['sudoers','override','dangling'])
def test_collection_install_refuses_existing_control_delegate_before_any_source_or_service_change(tmp_path,which):
    source=Path('deploy/install.sh').read_text()
    block=source.split('# execution_dashboard_delegate_guard_begin')[1].split('# execution_dashboard_delegate_guard_end')[0]
    sudoers=tmp_path/'delegate';override=tmp_path/'execution.conf'
    block=block.replace('/etc/sudoers.d/peritus-execution-dashboard',str(sudoers)).replace('/etc/systemd/system/peritus-lab.service.d/execution.conf',str(override))
    script=tmp_path/'guard.sh';script.write_text('set -euo pipefail\n'+block+'\nprintf reached_source_changes\n')
    if which=='sudoers':sudoers.write_text('labeled future delegate')
    elif which=='override':override.write_text('labeled future override')
    else:override.symlink_to(tmp_path/'missing')
    result=subprocess.run(['bash',str(script)],capture_output=True,text=True)
    assert result.returncode==2 and not result.stdout and 'Review and remove' in result.stderr
    sudoers.unlink(missing_ok=True);override.unlink(missing_ok=True)
    result=subprocess.run(['bash',str(script)],capture_output=True,text=True)
    assert result.returncode==0 and result.stdout=='reached_source_changes'


@pytest.mark.asyncio
async def test_authenticated_activation_still_uses_original_owner_envelope_and_limits(settings,monkeypatch):
    settings,authority,envelope,_,release,_,_,_,_=await ready_fixture(settings,monkeypatch)
    settings=settings.model_copy(update={'execution_dashboard_enabled':True})
    def delegated(data):
        try:return execution_control.run_dashboard_request(settings.database_dsn,data,Path('config'))
        except (PermissionError,ValueError):raise RuntimeError('Synthetic refused worker reply') from None
    monkeypatch.setattr(execution_control,'execute_dashboard',delegated)
    with TestClient(create_app(type(settings).model_validate(settings.model_dump())),base_url='https://testserver') as client:
        assert login(client).status_code==303
        import re
        page=client.get('/').text;csrf=re.search(r'name="csrf" value="([^"]+)"',page).group(1)
        command={'id':str(uuid.uuid4()),'engineering_hash':envelope.engineering_hash,'wallet':WALLET,
            'action':'activate','expected_revision':1,'release_id':str(release),'capital_lamports':'2000000001'}
        refused=client.post('/execution-control',data={'csrf':csrf,'command':json.dumps(command)})
        assert refused.status_code==409
        with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
            assert authority.root(conn)['authorized_capital']==0
        command=command|{'id':str(uuid.uuid4()),'capital_lamports':'1000000000'}
        accepted=client.post('/execution-control',data={'csrf':csrf,'command':json.dumps(command)})
        assert accepted.status_code==200 and accepted.json()['receipt']['state']['mode']=='funded'
        assert 'Execution funded' in client.get('/').text
        assert client.post('/execution-control',data={'csrf':csrf,'command':json.dumps(command)}).json()['receipt']['deduplicated']
