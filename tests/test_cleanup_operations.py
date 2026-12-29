"""Destructive cleanup safety checks use disposable files and peritus_test only."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
import uuid

import pytest

spec = importlib.util.spec_from_file_location('peritus_operations_cleanup', Path('deploy/cleanup.py'))
cleanup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cleanup)
NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def isolated_status_file(tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup,'SCRATCH_REPORT',tmp_path/'scratch.json')


@pytest.fixture
def isolated_lock(tmp_path, monkeypatch):
    path = tmp_path/'test.lock'
    path.touch()
    monkeypatch.setattr(cleanup, 'TEST_LOCK', path)
    return path


def backup_file(directory, age, *, tested=False, verified=True):
    directory.mkdir(exist_ok=True)
    at = NOW-timedelta(days=age)
    path = directory/('peritus-'+at.strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex+'.dump')
    body = ('original fixture '+str(age)).encode()
    path.write_bytes(body)
    item = {'file': path.name, 'size': len(body), 'sha256': hashlib.sha256(body).hexdigest(),
            'restore_tested': tested, 'remote_verified': verified,
            'remote_key': 'peritus/backups/dumps/'+path.name,
            'remote_manifest_key': 'peritus/backups/manifests/'+path.with_suffix('.json').name}
    path.with_suffix('.json').write_text(json.dumps(item))
    return path, item


def test_backup_rotation_keeps_daily_points_tested_copy_and_unverified_dumps(tmp_path):
    rows = [backup_file(tmp_path, age, tested=age == 20, verified=age != 12) for age in range(21)]
    candidates, protected = cleanup.backup_candidates(tmp_path, NOW, cleanup.policy())
    names = {path.name for path, item in candidates}
    assert not names.intersection({path.name for path, item in rows[:7]})
    assert rows[20][0].name not in names
    assert rows[12][0].name not in names
    assert rows[18][0].name in names
    assert protected[rows[12][0].name] == 'unknown_or_unverified'
    original = rows[20][0].read_bytes()
    rows[20][0].write_bytes(bytes([original[0] ^ 1])+original[1:])
    with pytest.raises(ValueError, match='Restore-tested'):
        cleanup.backup_candidates(tmp_path, NOW, cleanup.policy())
    assert all(path.exists() for path, _ in rows)


def test_no_tested_backup_means_no_deletion_permission(tmp_path):
    for age in range(20):
        backup_file(tmp_path, age)
    candidates, protected = cleanup.backup_candidates(tmp_path, NOW, cleanup.policy())
    assert candidates == [] and set(protected.values()) == {'no_restore_tested_backup'}


def test_backup_batch_verification_failure_retains_all_dumps(settings, isolated_lock, monkeypatch):
    from peritus.operations import cos
    directory = settings.data_dir/'backups'
    rows = [backup_file(directory, age, tested=age == 15) for age in range(16)]
    monkeypatch.setattr(cos, 'client', lambda settings: object())
    verified = []
    def verify(*args, **kwargs):
        verified.append(args[2])
        if len(verified) == 3:
            raise ValueError('fixture remote readback mismatch')
    monkeypatch.setattr(cos, 'verify_remote', verify)
    with pytest.raises(ValueError, match='fixture remote'):
        cleanup.cleanup_backups(settings, True, cleanup.policy())
    assert all(path.exists() for path, _ in rows)
    assert all(path.with_suffix('.json').exists() for path, _ in rows)


def test_backup_preview_has_no_network_and_apply_keeps_manifests(settings, isolated_lock, monkeypatch):
    from peritus.operations import cos
    directory = settings.data_dir/'backups'
    for age in range(16):
        backup_file(directory, age, tested=age == 15)
    monkeypatch.setattr(cos, 'client', lambda settings: pytest.fail('Preview must not use COS'))
    report, state = cleanup.cleanup_backups(settings, False, cleanup.policy())
    assert state == 'healthy' and report['candidates'] and report['files_removed'] == 0
    monkeypatch.setattr(cos, 'client', lambda settings: object())
    monkeypatch.setattr(cos, 'verify_remote', lambda *args, **kwargs: None)
    report, state = cleanup.cleanup_backups(settings, True, cleanup.policy())
    assert state == 'healthy' and report['files_removed'] > 0 and report['bytes_reclaimed'] > 0
    assert len(list(directory.glob('*.json'))) == 16
    assert len(list(directory.glob('*.dump'))) >= 8  # seven recent daily points + tested copy


def old_workspace(workspace, *, name='pytest-old', success=True):
    path = workspace/'local_work'/name
    path.mkdir(parents=True)
    data = path/'generated-input'
    data.write_bytes(b'disposable fixture')
    old = (NOW-timedelta(days=10)).timestamp()
    os.utime(data, (old, old))
    os.utime(path, (old, old))
    receipts = workspace/'local_work/scratch-receipts'
    receipts.mkdir(exist_ok=True)
    info = path.stat()
    receipt = {'version': 'peritus_completed_test_scratch_v1', 'workspace': str(path.relative_to(workspace)),
               'device': info.st_dev, 'inode': info.st_ino, 'exitstatus': 0 if success else 1,
               'finished_at': datetime.fromtimestamp(old, timezone.utc).isoformat(), 'tests': []}
    record = receipts/(uuid.uuid4().hex+'.json')
    record.write_text(json.dumps(receipt))
    return path, record


def test_scratch_requires_receipt_lock_age_and_no_newer_files(settings, isolated_lock):
    workspace = settings.data_dir/'checkout'
    old, receipt = old_workspace(workspace)
    failed, _ = old_workspace(workspace, name='pytest-failed', success=False)
    unmarked = workspace/'local_work/pytest-unmarked'
    unmarked.mkdir()
    active, _ = old_workspace(workspace, name='pytest-active')
    (active/'new-work').write_bytes(b'active')
    with cleanup.test_lock(isolated_lock) as locked:
        assert locked
        report, state = cleanup.cleanup_scratch(settings, True, cleanup.policy(), workspace)
        assert state == 'waiting' and old.exists()
    report, state = cleanup.cleanup_scratch(settings, False, cleanup.policy(), workspace)
    assert report['candidates'][0]['path'] == str(old.relative_to(workspace)) and old.exists()
    report, state = cleanup.cleanup_scratch(settings, True, cleanup.policy(), workspace)
    assert report['files_removed'] == 1 and not old.exists()
    assert receipt.exists() and failed.exists() and unmarked.exists() and active.exists()


def test_scratch_symlink_and_replaced_directory_are_preserved(settings, isolated_lock):
    workspace = settings.data_dir/'checkout'
    path, receipt = old_workspace(workspace)
    outside = settings.data_dir/'permanent'
    outside.write_bytes(b'permanent evidence')
    (path/'link').symlink_to(outside)
    report, _ = cleanup.cleanup_scratch(settings, True, cleanup.policy(), workspace)
    assert not report['files_removed'] and outside.read_bytes() == b'permanent evidence'
    (path/'link').unlink()
    value = json.loads(receipt.read_text())
    value['inode'] += 1
    receipt.write_text(json.dumps(value))
    report, _ = cleanup.cleanup_scratch(settings, True, cleanup.policy(), workspace)
    assert path.exists() and not report['files_removed']


def test_lock_does_not_swallow_body_exceptions(isolated_lock):
    with pytest.raises(PermissionError, match='fixture body'):
        with cleanup.test_lock() as locked:
            assert locked
            raise PermissionError('fixture body')
    with cleanup.test_lock() as locked:
        assert locked


def test_temporary_cleanup_only_removes_old_unregistered_hydration_files(settings):
    import psycopg
    from peritus.research.job_fence import CAPTURE_CACHE_LOCK
    root = settings.data_dir/'raw/helius'
    root.mkdir(parents=True)
    old = root/('.hydrate-'+uuid.uuid4().hex)
    recent = root/('.hydrate-'+uuid.uuid4().hex)
    unknown = root/'original.tmp'
    for path in (old, recent, unknown):
        path.write_bytes(b'fixture')
    age = (NOW-timedelta(days=10)).timestamp()
    os.utime(old, (age, age))
    os.utime(unknown, (age, age))
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('SELECT pg_advisory_lock(%s)', (CAPTURE_CACHE_LOCK,))
        conn.commit()
        report, state = cleanup.cleanup_temporary(settings, True, cleanup.policy())
        assert state == 'waiting' and old.exists()
    report, state = cleanup.cleanup_temporary(settings, True, cleanup.policy())
    assert state == 'healthy' and report['files_removed'] == 1
    assert not old.exists() and recent.exists() and unknown.exists()


def test_hydration_checks_total_size_before_network_and_preserves_floor(settings, monkeypatch):
    from peritus.operations import hydrate
    body = b'original preserved observations'
    rows = {str(uuid.uuid4()): {'relative_path': 'raw/'+str(i)+'.gz', 'byte_size': len(body),
            'sha256': hashlib.sha256(body).hexdigest(), 'remote_key': 'peritus/raw/'+str(i)+'.gz',
            'verified_remote_at': NOW} for i in range(2)}
    updates = []
    @contextmanager
    def database():
        def request(identity, name, action):
            if action == 'lookup':
                return rows[identity]
            updates.append(identity)
        yield request
    monkeypatch.setattr(hydrate, 'database_session', database)
    monkeypatch.setattr(cleanup.os, 'geteuid', lambda: 0)
    floor = settings.policy['collection']['local_disk_floor_bytes']
    monkeypatch.setattr(cleanup.shutil, 'disk_usage', lambda path: SimpleNamespace(free=floor+len(body)))
    monkeypatch.setattr(hydrate, 'restore_file', lambda *args, **kwargs: pytest.fail('No I/O before headroom acceptance'))
    with pytest.raises(OSError, match='headroom'):
        cleanup.hydrate_market(settings, list(rows))
    assert updates == []
    monkeypatch.setattr(cleanup.shutil, 'disk_usage', lambda path: SimpleNamespace(free=floor+len(body)*2))
    monkeypatch.setattr(hydrate, 'restore_file', lambda *args, **kwargs: True)
    result = cleanup.hydrate_market(settings, list(rows))
    assert result['files_restored'] == 2 and result['pin_hours'] == 24 and len(updates) == 2


def test_cleanup_failure_and_staleness_are_visible_and_not_marked_success(settings):
    import psycopg
    from psycopg.rows import dict_row
    report = cleanup.report_base(settings, 'backups', True)
    cleanup.publish(settings, 'backups', report, 'healthy')
    failed = cleanup.report_base(settings, 'backups', True)
    failed['error_type'] = 'ValueError'
    cleanup.publish(settings, 'backups', failed, 'failed')
    cleanup.check_health(settings)
    with psycopg.connect(settings.database_dsn, row_factory=dict_row) as conn:
        row = conn.execute("SELECT state,details FROM service_status WHERE name='cleanup_backups'").fetchone()
        assert row['state'] == 'failed' and row['details']['last_success_at'] == report['last_success_at']
        codes = {row['code'] for row in conn.execute('SELECT code FROM issue WHERE resolved_at IS NULL')}
        assert {'cleanup_backups_failure', 'cleanup_backups_unavailable', 'cleanup_market_unavailable'} <= codes
        assert conn.execute("SELECT count(*) AS n FROM activity_log WHERE service='cleanup_backups'").fetchone()['n'] == 2


def test_cleanup_dashboard_marks_missing_failed_and_expired_checks_unavailable(tmp_path):
    import subprocess
    harness = tmp_path/'cleanup-view.cjs'
    harness.write_text(r'''const fs=require('fs'),vm=require('vm'),assert=require('assert');
class Node{constructor(){this.textContent='';this.children=[];}append(...x){this.children.push(...x)}replaceChildren(...x){this.children=x}set innerHTML(x){throw Error('unsafe HTML')}}
const nodes={'#updated':new Node(),'#connection':new Node(),'#cleanup-status':new Node()};
nodes['#updated'].dateTime=new Date().toISOString();let clock=0,expire;
const context={Date,Number,Object,performance:{now:()=>clock},document:{querySelector:k=>nodes[k]||null,querySelectorAll:()=>[],createElement:()=>new Node()},window:{setTimeout:()=>{},setInterval:f=>{expire=f}}};
vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context);
const render=vm.runInContext('renderCleanup',context),now=new Date().toISOString();
function all(n){return [n.textContent,...n.children.flatMap(all)].join(' ')}
render([]);assert.match(all(nodes['#cleanup-status']),/UNAVAILABLE/);
const details={last_success_at:now,files_removed:3,bytes_reclaimed:1073741824,disk_free_bytes:20*1073741824,disk_floor_bytes:10*1073741824,skipped:{'<script>alert(1)</script>':2}};
render([{name:'cleanup_backups',state:'healthy',details}]);
assert.match(all(nodes['#cleanup-status']),/3 files, 1.00 GiB/);
assert.match(all(nodes['#cleanup-status']),/<script>alert\(1\)<\/script>/);
render([{name:'cleanup_backups',state:'failed',details:{...details,error_type:'ValueError',last_successful_removal:{files_removed:3,bytes_reclaimed:1073741824}}}]);
assert.match(all(nodes['#cleanup-status']),/FAILED/);assert.match(all(nodes['#cleanup-status']),/Cleanup failed \(ValueError\)/);
render([{name:'cleanup_backups',state:'healthy',details:{...details,last_success_at:'2020-01-01T00:00:00Z'}}]);
assert.match(all(nodes['#cleanup-status']),/UNAVAILABLE/);
clock=200000;expire();assert.match(all(nodes['#cleanup-status']),/checks unavailable/);
''')
    node = Path('local_work/runtime/node24/node-v24.22.1-linux-x64/bin/node').resolve()
    result = subprocess.run([str(node),str(harness),'src/peritus/web/static/app.js'],capture_output=True,text=True,timeout=10)
    assert result.returncode == 0, result.stderr


@pytest.mark.asyncio
async def test_market_preview_targets_thirty_days_and_preserves_pressure_floor(settings):
    import psycopg
    from copy import deepcopy
    config = cleanup.policy()
    old = NOW-timedelta(days=29)
    policy = deepcopy(settings.policy)
    policy['storage']['local_cache_target_bytes'] = 1
    # Isolate this retention-policy fixture from the real host's disk usage.
    policy['collection']['local_disk_floor_bytes'] = 1024**2
    settings = settings.model_copy(update={'policy': policy})
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute('''INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,
            first_received,last_received,remote_key,verified_remote_at)
            VALUES(%s,'raw_chain','raw/fixture.gz',%s,7,1,%s,%s,'peritus/raw/fixture.gz',%s)''',
            (uuid.uuid4(),'a'*64,old,old,NOW))
        conn.execute('''INSERT INTO artifact(id,kind,relative_path,sha256,byte_size,row_count,
            first_received,last_received,remote_key,verified_remote_at)
            VALUES(%s,'raw_chain','raw/wrong.gz',%s,7,1,%s,%s,'peritus/raw/other.gz',%s)''',
            (uuid.uuid4(),'b'*64,old,old,NOW))
    report, state = await cleanup.archive(settings, False, config)
    assert report['target_days'] == 30 and not report['candidates']
    assert report['cache_target_bytes'] == config.pop('market_cache_target_bytes')
    report, state = await cleanup.archive(settings, False, config)
    assert report['pressure'] and report['effective_days'] == 8 and len(report['candidates']) == 1
    assert settings.policy['storage']['local_cache_days'] == 28
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute('SELECT count(*) FROM artifact WHERE local_pruned_at IS NOT NULL').fetchone()[0] == 0


def test_development_restore_records_verified_files_when_a_download_fails(tmp_path, monkeypatch):
    hydration_spec = importlib.util.spec_from_file_location('peritus_development_hydration',
                                                              Path('deploy/hydrate-development.py'))
    hydration = importlib.util.module_from_spec(hydration_spec)
    hydration_spec.loader.exec_module(hydration)
    settings = SimpleNamespace(data_dir=tmp_path, policy={'collection': {'local_disk_floor_bytes': 1024}})
    rows = [{'id': name, 'relative_path': name, 'byte_size': 7} for name in ('first', 'failed', 'last')]
    requests = []
    downloads = []
    (tmp_path/'first').write_bytes(b'fixture')

    def restore_file(_settings, row, *_args, **_kwargs):
        downloads.append(row['id'])
        if row['id'] == 'failed':
            raise TimeoutError('fixture archive request')
        return row['id'] == 'last'

    monkeypatch.setattr(hydration.shutil, 'disk_usage', lambda _path: SimpleNamespace(free=20*1024**3))
    monkeypatch.setattr(hydration, 'wait_for_native_audit', lambda: None)
    monkeypatch.setattr(hydration, 'client', lambda _settings: object())
    monkeypatch.setattr(hydration, 'restore_file', restore_file)
    monkeypatch.setattr(hydration, 'request', lambda _child, *receipt: requests.append(receipt))
    with pytest.raises(RuntimeError, match='TimeoutError'):
        hydration.restore(settings, None, rows, 14, workers=2)
    assert set(downloads) == {'first', 'failed', 'last'}
    assert requests == [('restored', ['first', 'last'], 7)]


def test_development_restore_reclaims_only_verified_cache_outside_its_catalog(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('peritus_development_hydration', Path('deploy/hydrate-development.py'))
    hydration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hydration)
    settings = SimpleNamespace(data_dir=tmp_path, policy={
        'collection': {'local_disk_floor_bytes': 1024}, 'storage': {'minimum_market_cache_days': 8}})
    window = {'begins_at':'2026-11-25T00:00:00+00:00', 'ends_at':'2026-11-26T00:00:00+00:00'}
    catalog = {'evidence_windows':[window], 'records':[{'raw':{'id':'protected'}, 'derived':[]}]}
    free = hydration.restore_reserve(settings)
    actions = []

    def request(_child, action, ids=(), byte_size=0, **fields):
        actions.append((action, ids, byte_size))
        if action=='eviction_lock':
            return {'acquired':True}
        if action=='eviction_candidates':
            assert fields['windows']==[window] and fields['days']==8
            return [{'id':identity, 'relative_path':f'raw/{identity}.gz', 'sha256':'a'*64,
                'byte_size':2**31, 'last_received':'2026-11-24 00:01:00+00'} for identity in ('protected','eligible')]
        return None

    def remove(_root, relative, sha256, size, _now, allowed):
        nonlocal free
        assert relative=='raw/eligible.gz' and sha256=='a'*64 and allowed==('raw','normalized')
        free+=size
        return True

    monkeypatch.setattr(hydration.shutil, 'disk_usage', lambda _path: SimpleNamespace(free=free))
    monkeypatch.setattr(hydration, 'wait_for_native_audit', lambda: None)
    monkeypatch.setattr(hydration, 'request', request)
    monkeypatch.setattr(hydration, 'remove_cached', remove)
    hydration.reclaim(settings, None, {}, catalog, 1)
    assert actions==[('eviction_lock', (), 0), ('eviction_candidates', (), 0),
        ('evicted', ['eligible'], 2**31), ('eviction_unlock', (), 0)]


def test_scratch_status_handoff_needs_no_development_database_access(settings):
    import psycopg
    from psycopg.rows import dict_row
    report = cleanup.report_base(settings,'scratch',True)
    previous_umask = os.umask(0o077)
    try:
        cleanup.write_scratch_report(report,'healthy')
    finally:
        os.umask(previous_umask)
    assert cleanup.SCRATCH_REPORT.stat().st_mode & 0o777 == 0o640
    assert cleanup.read_scratch_report()['last_success_at'] == report['attempted_at']
    cleanup.check_health(settings)
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        row = conn.execute("SELECT state,details FROM service_status WHERE name='cleanup_scratch'").fetchone()
        assert row['state'] == 'healthy' and row['details']['last_success_at'] == report['attempted_at']
    for invalid in ('invalid status','[]','null'):
        cleanup.SCRATCH_REPORT.write_text(invalid)
        cleanup.check_health(settings)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT state FROM service_status WHERE name='cleanup_scratch'").fetchone()[0] == 'unavailable'
        assert conn.execute("SELECT count(*) FROM issue WHERE code='cleanup_scratch_unavailable' AND resolved_at IS NULL").fetchone()[0] == 1
    cleanup.write_scratch_report(report,'healthy')
    cleanup.check_health(settings)
    with psycopg.connect(settings.database_dsn) as conn:
        assert conn.execute("SELECT state FROM service_status WHERE name='cleanup_scratch'").fetchone()[0] == 'healthy'


@pytest.mark.parametrize('case',['pytest','external','other','recent','nested','indirect','traversal'])
def test_only_original_pytest_sibling_alias_allows_completed_scratch_cleanup(settings,isolated_lock,case):
    workspace=settings.data_dir/'checkout'
    path,receipt=old_workspace(workspace)
    target=path/'test_example0'
    outside=settings.data_dir/'test_example0'
    outside.mkdir()
    if case=='indirect':target.symlink_to(outside)
    else:target.mkdir()
    link=(target if case=='nested' else path)/'test_examplecurrent'
    if case=='other':link=path/'othercurrent'
    link.symlink_to(outside if case=='external' else target)
    if case=='traversal':
        value=json.loads(receipt.read_text())
        value['workspace']='local_work/../'+value['workspace']
        receipt.write_text(json.dumps(value))
    old=(NOW-timedelta(days=10)).timestamp()
    for item in (link,target,path):
        if case!='recent' or item!=link:os.utime(item,(old,old),follow_symlinks=False)
    preview,_=cleanup.cleanup_scratch(settings,False,cleanup.policy(),workspace)
    assert path.exists() and bool(preview['candidates'])==(case=='pytest')
    result,_=cleanup.cleanup_scratch(settings,True,cleanup.policy(),workspace)
    assert path.exists()==(case!='pytest') and receipt.exists() and outside.is_dir()
    assert result['files_removed']==(2 if case=='pytest' else 0)
