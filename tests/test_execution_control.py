"""Owner command mechanics in peritus_test; no installed command, key or RPC."""
from copy import deepcopy
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace
import uuid

import psycopg
from psycopg.rows import dict_row
import pytest

from peritus.execution import wallet_risk
from peritus.execution.wallet_risk_store import digest
from peritus.operations import execution_control as control
from peritus.research.files import canonical
from test_activation import ready_fixture
from test_capture_boundary import ROLE
from test_wallet_ledger import WALLET


def request(source,action='status',**values):
    return control.parse(canonical({'id':str(uuid.uuid4()),'wallet':WALLET,'engineering_hash':source,'action':action,**values}))


def test_exact_command_schema_rejects_ambiguous_json_credentials_and_arbitrary_actions():
    value=request('a'*64).model_dump(mode='json')
    assert isinstance(control.parse(canonical(value)),control.Status)
    for bad in (canonical(value|{'dsn':'dbname=peritus'}),canonical(value|{'action':'send'}),
        canonical(value|{'key_file':'/key'}),canonical(value|{'wallet':'bad'}),b'{"action":"status","action":"activate"}',
        b'['*70+b']'*70,b'x'*(control.MAX_BYTES+1)):
        with pytest.raises(ValueError):control.parse(bad)
    for revision in (True,-1,2**63-1,'0'):
        with pytest.raises(ValueError):request('a'*64,'restrict',expected_revision=revision,mode='halted')


def test_root_wrapper_passes_only_bounded_data_to_fixed_installed_key_free_worker(monkeypatch):
    command=request('a'*64,'restrict',expected_revision=3,mode='halted');calls=[]
    monkeypatch.setattr(control.os,'geteuid',lambda:1000)
    with pytest.raises(PermissionError,match='requires root'):control.execute('/unread','b'*64)
    monkeypatch.setattr(control.os,'geteuid',lambda:0)
    monkeypatch.setattr(control,'read_request',lambda path,sha:command)
    monkeypatch.setattr(control,'installed',lambda:'a'*64)
    result={'version':'owner_execution_result_v1','request_id':str(command.id),'action':command.action,
        'engineering_hash':'a'*64,'receipt':{'state':{'mode':'halted'}},'signing_authorized':False,'submission_authorized':False}
    def run(argv,**kwargs):
        calls.append((argv,kwargs));return SimpleNamespace(returncode=0,stdout=canonical(result),stderr=b'')
    monkeypatch.setattr(control.subprocess,'run',run)
    assert control.execute('/reviewed','b'*64)==result
    argv,options=calls[0]
    assert argv==['/usr/sbin/runuser','-u','postgres','--','/opt/peritus/app/.venv/bin/python','-I','-B','-m','peritus.operations.execution_control']
    assert options['input']==canonical(command.model_dump(mode='json'))
    assert options['env']=={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'} and options['timeout']==30
    monkeypatch.setattr(control,'installed',lambda:'c'*64)
    with pytest.raises(ValueError,match='source_changed'):control.execute('/reviewed','b'*64)
    assert len(calls)==1
    monkeypatch.setattr(control,'installed',lambda:'a'*64)
    result['submission_authorized']=True
    with pytest.raises(RuntimeError,match='invalid_receipt'):control.execute('/reviewed','b'*64)
    monkeypatch.setattr(control.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=2,stdout=b'',stderr=b'sensitive diagnostic'))
    with pytest.raises(RuntimeError,match='denied_or_unavailable') as denied:control.execute('/reviewed','b'*64)
    assert 'sensitive' not in str(denied.value)
    def lost(*a,**k):raise subprocess.TimeoutExpired(a[0],30)
    monkeypatch.setattr(control.subprocess,'run',lost)
    with pytest.raises(RuntimeError,match='uncertain_retry_same_request'):control.execute('/reviewed','b'*64)


def test_installed_source_rejects_writable_or_linked_code_without_reading_settings(tmp_path,monkeypatch):
    import os
    project=tmp_path/'app'
    for name in ('src/peritus/operations','config','db/migrations','transactions/src','.venv/bin'):(project/name).mkdir(parents=True)
    for name in ('pyproject.toml','uv.lock','.venv/bin/python','src/peritus/operations/execution_control.py',
        'transactions/package.json','transactions/package-lock.json','transactions/tsconfig.json','transactions/.npmrc'):
        (project/name).write_text('fixture');(project/name).chmod(0o664)
    for path in (project,*(p for p in project.rglob('*') if p.is_dir())):path.chmod(0o775)
    monkeypatch.setattr(control,'PROJECT',project)
    monkeypatch.setattr(control,'__file__',str(project/'src/peritus/operations/execution_control.py'))
    original=Path.lstat
    def owned(path,*a,**k):
        s=original(path,*a,**k)
        # Model /opt's trusted parents, since the real fixture lives below /tmp.
        mode=0o40755 if path in project.parents else s.st_mode
        return os.stat_result((mode,s.st_ino,s.st_dev,s.st_nlink,0,s.st_gid,s.st_size,s.st_atime,s.st_mtime,s.st_ctime))
    monkeypatch.setattr(Path,'lstat',owned)
    monkeypatch.setattr(control,'engineering_identity',lambda root:'a'*64)
    with pytest.raises(ValueError,match='administrator_source_required'):control.installed()
    # Exercise the prepared installer's actual correction against only this
    # disposable tree, including a private checkout directory. No /opt write.
    project.chmod(0o700)
    import shlex
    line=next(line for line in Path('deploy/install.sh').read_text().splitlines() if line.startswith('chmod -R a+rX,go-w '))
    argv=shlex.split(line);assert argv[-1]=='/opt/peritus/app' and project.is_relative_to(tmp_path)
    result=subprocess.run([*argv[:-1],str(project)],capture_output=True);assert result.returncode==0,result.stderr.decode()
    assert control.installed()=='a'*64
    source=project/'src/peritus/unsafe.py';source.write_text('fixture');source.chmod(0o666)
    with pytest.raises(ValueError,match='administrator_source_required'):control.installed()
    source.unlink();source.symlink_to(project/'pyproject.toml')
    with pytest.raises(ValueError,match='administrator_source_required'):control.installed()


def test_reviewed_command_file_is_single_read_root_only_regular_and_exact_hash(tmp_path,monkeypatch):
    path=tmp_path/'owner-command.json';data=canonical(request('a'*64).model_dump(mode='json'));path.write_bytes(data);path.chmod(0o600)
    checksum=hashlib.sha256(data).hexdigest();original=control.os.fstat
    def owned(fd):
        s=original(fd);return SimpleNamespace(st_uid=0,st_mode=s.st_mode,st_size=s.st_size)
    monkeypatch.setattr(control.os,'fstat',owned)
    assert control.read_request(path,checksum).action=='status'
    with pytest.raises(ValueError,match='hash_changed'):control.read_request(path,'c'*64)
    path.chmod(0o640)
    with pytest.raises(ValueError,match='root_only_regular'):control.read_request(path,checksum)
    path.chmod(0o600);linked=tmp_path/'linked.json';linked.symlink_to(path)
    with pytest.raises(OSError):control.read_request(linked,checksum)
    monkeypatch.setattr(control.os,'fstat',lambda fd:SimpleNamespace(st_uid=1000,st_mode=0o100600,st_size=len(data)))
    with pytest.raises(ValueError,match='root_only_regular'):control.read_request(path,checksum)


def test_cli_owner_command_never_loads_environment_settings(monkeypatch,capsys):
    from peritus.operations import cli
    def no_settings(*a,**k):raise AssertionError('Owner command must not read environment settings')
    monkeypatch.setattr(cli,'load_settings',no_settings)
    monkeypatch.setattr(control.sys,'argv',['peritus','execution-control','/review.json','--sha256','a'*64])
    calls=[]
    monkeypatch.setattr(control,'execute',lambda path,sha:calls.append((path,sha)) or {'submission_authorized':False})
    cli.main();assert calls==[(Path('/review.json'),'a'*64)]
    assert json.loads(capsys.readouterr().out)['submission_authorized'] is False


async def stopped_fixture(settings,monkeypatch):
    from test_wallet_reconciliation import make_proof
    settings,store,envelope,approved,selected,wallet,risk,reconciled,observed=await ready_fixture(settings,monkeypatch)
    store.restrict(WALLET,uuid.uuid4(),1,'halted')
    risk.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'effect_discrepancy','evidence_hash':'a'*64})
    proof=make_proof(slot=21,from_slot=20);proof['core']['response']['value'][0]['lamports']=1000000000
    reconciled=wallet.reconcile(WALLET,uuid.uuid4(),proof);risk.record_wallet(WALLET,uuid.uuid4(),reconciled['event_id'])
    before=risk.inspect(WALLET)
    command=request(envelope.engineering_hash,'clear_stop',expected_revision=2,risk_head_hash=before['head_hash'],
        wallet_head_hash=reconciled['head_hash'],reason='Labeled local recovery: original effect discrepancy reviewed; wallet fully flat.')
    return settings,store,envelope,selected,wallet,risk,before,command


@pytest.mark.asyncio
async def test_owner_clearance_retains_original_request_and_lifetime_state_then_duplicate_restore_never_clears_again(settings,monkeypatch,tmp_path):
    settings,store,envelope,selected,wallet,risk,before,command=await stopped_fixture(settings,monkeypatch)
    assert before['state']['latched_reasons']==['effect_discrepancy']
    done=control.run_request(settings.database_dsn,command,Path('config'))
    after=risk.inspect(WALLET);assert after['sequence']==before['sequence']+1
    assert after['state']['clearance_sequence']==1 and not after['state']['latched_reasons']
    assert after['state']['lifetime_maximum_drawdown_fraction']==before['state']['lifetime_maximum_drawdown_fraction']
    assert not done['signing_authorized'] and not done['submission_authorized']
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        event=conn.execute('SELECT * FROM execution_risk_event WHERE id=%s',(command.id,)).fetchone()
        assert event['command']['owner_request']==command.model_dump(mode='json') and event['operator_authorized']
        assert event['command']['clearance_hash']==digest(event['command']['owner_request'])
        root=store.root(conn);assert root['execution_mode']=='halted' and root['authorized_capital']==0 and root['execution_revision']==2
    snapshot=control.run_request(settings.database_dsn,request(envelope.engineering_hash),Path('config'))['receipt']
    assert snapshot['risk']['head_hash']==after['head_hash'] and snapshot['wallet']['history_complete']
    assert 'observation' not in snapshot['risk']['state'] and 'submissions' not in snapshot['risk']['state']
    assert snapshot['risk']['observed_at'] and snapshot['risk']['unresolved_submissions']==0
    assert snapshot['authority']['mode']=='halted'
    # A later stop survives both a repeated old logical request and dump/restore.
    stopped=risk.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'effect_discrepancy','evidence_hash':'b'*64})
    duplicate=control.run_request(settings.database_dsn,command,Path('config'))
    assert duplicate['receipt']==done['receipt']|{'deduplicated':True}
    assert risk.inspect(WALLET)['state']['latched_reasons']==['effect_discrepancy']
    reused=command.model_copy(update={'reason':'A different approval'})
    with pytest.raises(ValueError,match='identity_reused'):control.run_request(settings.database_dsn,reused,Path('config'))
    dump=tmp_path/'owner-clearance.dump'
    result=subprocess.run(['pg_dump','-Fc','-f',str(dump),settings.database_dsn],capture_output=True);assert result.returncode==0,result.stderr.decode()
    with psycopg.connect(settings.database_dsn,autocommit=True) as conn:
        assert conn.info.dbname=='peritus_test';conn.execute('DROP SCHEMA public CASCADE');conn.execute('CREATE SCHEMA public')
    result=subprocess.run(['pg_restore','--no-owner','-d',settings.database_dsn,str(dump)],capture_output=True);assert result.returncode==0,result.stderr.decode()
    assert control.run_request(settings.database_dsn,command,Path('config'))==duplicate
    assert risk.inspect(WALLET)['head_hash']==stopped['head_hash']
    source=Path('deploy/restore-check.sh').read_text();start=source.index('  -- owner_execution_clearance_restore_v1_begin');end=source.index('  -- owner_execution_clearance_restore_v1_end',start)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        # Corrupt only a temporary owner-seeded original in peritus_test. Even
        # restoring matching raw/canonical bytes cannot relabel another head.
        assert conn.info.dbname=='peritus_test'
        conn.execute('ALTER TABLE execution_risk_event DISABLE TRIGGER USER')
        conn.execute("UPDATE execution_risk_event SET command=jsonb_set(command,'{owner_request,risk_head_hash}',to_jsonb(repeat('c',64))) WHERE id=%s",(command.id,))
        conn.execute('ALTER TABLE execution_risk_event ENABLE TRIGGER USER')
        with pytest.raises(psycopg.errors.RaiseException,match='Original owner risk clearance'):
            with conn.transaction():conn.execute('DO $$ BEGIN\n'+source[start:end]+'END $$;')
        conn.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize('fault',['risk_head','wallet_head','revision','source','wallet_invalid','guard','funded','stale'])
async def test_owner_clearance_refuses_current_original_faults_without_clearing_stop(settings,monkeypatch,fault):
    settings,store,envelope,selected,wallet,risk,before,command=await stopped_fixture(settings,monkeypatch)
    updates={}
    if fault=='risk_head':updates['risk_head_hash']='c'*64
    if fault=='wallet_head':updates['wallet_head_hash']='c'*64
    if fault=='revision':updates['expected_revision']=1
    if fault=='source':updates['engineering_hash']='c'*64
    if fault=='wallet_invalid':wallet.append(WALLET,uuid.uuid4(),{'kind':'invalidate','reason':'restart'})
    if fault=='stale':time.sleep(5.1)
    if fault=='guard':
        with psycopg.connect(settings.database_dsn) as conn:conn.execute('ALTER TABLE execution_risk_event DISABLE TRIGGER execution_risk_wallet_source_guard')
    if fault=='funded':
        # Owner-only hypothetical corruption tests fail closed on root projection.
        with psycopg.connect(settings.database_dsn) as conn:
            assert conn.info.dbname=='peritus_test';conn.execute('ALTER TABLE control DISABLE TRIGGER USER')
            conn.execute("UPDATE control SET execution_mode='funded',authorized_capital=1000000000")
            conn.execute('ALTER TABLE control ENABLE TRIGGER USER')
    command=command.model_copy(update=updates)
    with pytest.raises(ValueError):control.run_request(settings.database_dsn,command,Path('config'))
    assert risk.inspect(WALLET)['head_hash']==before['head_hash']
    assert risk.inspect(WALLET)['state']['latched_reasons']==['effect_discrepancy']


def test_runtime_with_accidental_private_read_grants_cannot_use_owner_worker(database):
    with psycopg.connect(database,row_factory=dict_row) as conn:
        conn.execute(f'GRANT USAGE ON SCHEMA public TO {ROLE}');conn.execute(f'GRANT SELECT ON execution_control_event TO {ROLE}')
        conn.execute(f'SET LOCAL ROLE {ROLE}')
        with pytest.raises(PermissionError,match='database_identity_required'):control.owner(conn)


def test_full_owner_clearance_preserves_lifetime_drawdown_and_rejects_changed_original_request():
    from test_wallet_risk import NOW,manifest,ready,obs,holding
    m=manifest();state=ready(m,obs(cash='600',holdings=[holding(basis='400',recovery='400')],deposit='600'))
    at=NOW+timedelta(seconds=1)
    state=wallet_risk.transition(m,state,{'kind':'observe','observation':obs(at,cash='600',holdings=[])},at)
    approved=control.Clear(action='clear_stop',id=uuid.uuid4(),engineering_hash='a'*64,wallet=m['wallet'],
        expected_revision=1,risk_head_hash='b'*64,wallet_head_hash='c'*64,reason='Reviewed labeled loss and flat original wallet.')
    command={'kind':'clear_stop','owner_request':approved.model_dump(mode='json'),'clearance_hash':digest(approved.model_dump(mode='json'))}
    got=wallet_risk.transition(m,state,command,at,operator=True)
    assert not got['latched_reasons'] and got['clearance_sequence']==1
    assert got['lifetime_maximum_drawdown_fraction']==state['lifetime_maximum_drawdown_fraction']=={'loss_units':'400','peak_units':'1000'}
    assert got['drawdown_fraction']=={'loss_units':'0','peak_units':'600'}
    with pytest.raises(ValueError,match='operator_clearance'):wallet_risk.transition(m,state,command,at)
    changed=deepcopy(command);changed['owner_request']['reason']='Changed after approval'
    with pytest.raises(ValueError,match='clearance_changed'):wallet_risk.transition(m,state,changed,at,operator=True)
