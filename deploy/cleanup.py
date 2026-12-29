"""Scoped operations retention; preview by default, no research authority changes.

Kept outside the research source bundle so routine retention does not invalidate
an approved research runtime. All removal paths are explicit and independently
checked. Unknown, active, corrupt and unverified evidence stays in place.
"""
import argparse
import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time
import tomllib

POLICY = Path(__file__).with_name('cleanup.toml')
WORKSPACE = Path('/home/ubuntu/peritus')
TEST_LOCK = Path('/tmp/peritus-test.lock')
SCRATCH_REPORT = Path('/var/lib/peritus/cleanup/scratch.json')
VERSION = 'peritus_cleanup_v1'


def policy():
    values = tomllib.loads(POLICY.read_text())
    for key, minimum in (('market_target_days', 28), ('backup_minimum_copies', 7),
                         ('backup_minimum_days', 7), ('scratch_days', 7), ('batch_files', 1)):
        if type(values.get(key)) is not int or values[key] < minimum:
            raise ValueError('Invalid retention policy: ' + key)
    if values['batch_files'] > 1000:
        raise ValueError('Cleanup batch exceeds reviewed bound')
    if type(values.get('backup_batch_files')) is not int or not 1 <= values['backup_batch_files'] <= 8:
        raise ValueError('Backup cleanup exceeds reviewed bound')
    if 'market_cache_target_bytes' in values:
        cache_target = values['market_cache_target_bytes']
        if type(cache_target) is not int or cache_target <= 0:
            raise ValueError('Invalid market cache byte target')
    return values


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def safe_path(root, path):
    root, path = Path(root).absolute(), Path(path).absolute()
    if '..' in path.parts or path == root or not path.is_relative_to(root):
        raise ValueError('Cleanup path escapes its assigned root')
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise ValueError('Cleanup never follows symbolic links')
        if parent == root:
            break
    if root.is_symlink():
        raise ValueError('Cleanup root is a symbolic link')
    return path


@contextmanager
def test_lock(path=None):
    # Read-only open uses the existing host inode, including under PrivateTmp
    # with BindReadOnlyPaths. Never create another lock or change permissions.
    stream = None
    try:
        stream = Path(path or TEST_LOCK).open('rb')
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (FileNotFoundError, PermissionError, BlockingIOError):
        if stream:
            stream.close()
        yield False
        return
    try:
        yield True
    finally:
        stream.close()


def report_base(settings, scope, apply):
    now = datetime.now(timezone.utc).isoformat()
    return {'version': VERSION, 'scope': scope, 'mode': 'apply' if apply else 'preview',
            'attempted_at': now, 'files_removed': 0, 'bytes_reclaimed': 0,
            'candidates': [], 'skipped': {},
            'disk_free_bytes': shutil.disk_usage(settings.data_dir).free,
            'disk_floor_bytes': settings.policy['collection']['local_disk_floor_bytes']}


def skip(report, reason, count=1):
    report['skipped'][reason] = report['skipped'].get(reason, 0) + count


def published_report(report):
    """Keep bulk path inventories in the original handoff and command output."""
    if report['scope'] not in ('scratch', 'temporary') or not report.get('candidates'):
        return report
    details = report.copy()
    candidates = details.pop('candidates')
    details['candidate_count'] = len(candidates)
    encoded = json.dumps(candidates, sort_keys=True, separators=(',', ':')).encode()
    details['candidates_sha256'] = hashlib.sha256(encoded).hexdigest()
    return details


def publish(settings, scope, report, state='healthy'):
    import psycopg
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
    name = 'cleanup_' + scope
    with psycopg.connect(settings.database_dsn, row_factory=dict_row,
                         options='-c statement_timeout=5000') as conn:
        previous = conn.execute('SELECT details FROM service_status WHERE name=%s', (name,)).fetchone()
        prior = previous['details'] if previous else {}
        report['last_success_at'] = (report.get('completed_at') or report['attempted_at'] if state == 'healthy' and report['mode'] == 'apply'
                                     else report.get('last_success_at') or prior.get('last_success_at'))
        if state != 'healthy':
            report['last_successful_removal'] = prior.get('last_successful_removal', {
                key: prior.get(key) for key in ('files_removed', 'bytes_reclaimed')})
        else:
            report['last_successful_removal'] = {key: report[key] for key in ('files_removed', 'bytes_reclaimed')}
        report['disk_free_bytes'] = shutil.disk_usage(settings.data_dir).free
        details = published_report(report)
        summary = (f"{scope.replace('_', ' ').capitalize()} cleanup {state}: "
                   f"{report['files_removed']} files removed; "
                   f"{sum(report['skipped'].values())} skipped/protected observations.")
        conn.execute('''INSERT INTO service_status(name,state,summary,details) VALUES(%s,%s,%s,%s)
            ON CONFLICT(name) DO UPDATE SET state=excluded.state,summary=excluded.summary,
            details=excluded.details,updated_at=now()''', (name, state, summary, Jsonb(details)))
        code = name + '_failure'
        if state == 'failed':
            conn.execute('''INSERT INTO issue(code,severity,summary,action) VALUES(%s,'warning',%s,%s)
                ON CONFLICT(code) DO UPDATE SET resolved_at=NULL,last_seen=now(),attempts=issue.attempts+1''',
                (code, summary, 'Inspect the scoped cleanup receipt. Preserve unverified evidence and restore headroom.'))
        elif state == 'healthy':
            conn.execute('UPDATE issue SET resolved_at=now() WHERE code=%s AND resolved_at IS NULL', (code,))
        if state != 'waiting':
            conn.execute('''INSERT INTO activity_log(importance,service,message,details,issue_code)
                VALUES(%s,%s,%s,%s,%s)''', ('error' if state == 'failed' else 'routine', name, summary,
                                          Jsonb(details), code if state == 'failed' else None))


def write_scratch_report(report, state):
    """The checkout identity has no production DB access or service credentials."""
    path = SCRATCH_REPORT
    safe_path(path.parent, path)
    try:
        previous = json.loads(path.read_text()) if path.is_file() else {}
    except (OSError,ValueError):
        previous = {}
    if not isinstance(previous,dict):
        previous = {}
    report['state'] = state
    report['last_success_at'] = report['attempted_at'] if state == 'healthy' else previous.get('last_success_at')
    report['last_successful_removal'] = ({key: report[key] for key in ('files_removed','bytes_reclaimed')}
                                        if state == 'healthy' else previous.get('last_successful_removal'))
    temporary = path.with_name('.scratch-'+os.urandom(16).hex())
    try:
        descriptor = os.open(temporary,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o640)
        os.fchmod(descriptor,0o640)  # Service umask is 0077; monitor group must read.
        with os.fdopen(descriptor,'w') as stream:
            json.dump(report,stream);stream.write('\n');stream.flush();os.fsync(stream.fileno())
        os.replace(temporary,path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def read_scratch_report():
    path = safe_path(SCRATCH_REPORT.parent, SCRATCH_REPORT)
    if not path.is_file() or path.stat().st_size > 1024**2 or path.stat().st_nlink != 1:
        raise ValueError('Scratch status file unavailable')
    value = json.loads(path.read_text())
    if (not isinstance(value,dict) or value.get('version') != VERSION or value.get('scope') != 'scratch' or value.get('mode') != 'apply'
        or value.get('state') not in ('healthy','waiting','failed')):
        raise ValueError('Scratch status file invalid')
    for name in ('attempted_at','last_success_at'):
        if value.get(name) is None and name == 'last_success_at':
            continue
        at = datetime.fromisoformat(value[name])
        if at.tzinfo is None or at > datetime.now(timezone.utc)+timedelta(seconds=5):
            raise ValueError('Invalid scratch status clock')
    if not isinstance(value.get('skipped'),dict) or any(type(v) is not int or v < 0 for v in value['skipped'].values()):
        raise ValueError('Invalid scratch skipped counts')
    # Leave room for the monitor's completion and disk fields in the 8 KiB
    # activity row. Reject an oversized handoff before the health scan.
    if not isinstance(value.get('candidates'),list) or len(json.dumps(published_report(value))) > 6144:
        raise ValueError('Invalid scratch summary')
    return value


def backup_candidates(directory, now, config):
    """Keep seven recent copies/daily recovery points plus latest tested dump.

    A malformed/unknown manifest or checksum never grants deletion permission.
    Small original manifests stay local even after a bulk dump is evicted.
    """
    rows, protected = [], {}
    for path in sorted(directory.glob('peritus-*.dump')):
        try:
            safe_path(directory, path)
            manifest_path = safe_path(directory, path.with_suffix('.json'))
            if manifest_path.stat().st_size > 16384:
                raise ValueError('Oversized backup manifest')
            item = json.loads(manifest_path.read_text())
            stamp = re.fullmatch(r'peritus-(\d{8}T\d{6}Z)-[0-9a-f]{32}\.dump', path.name)
            if not stamp or item.get('file') != path.name or type(item.get('size')) is not int:
                raise ValueError('Unknown backup identity')
            at = datetime.strptime(stamp[1], '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
            if (path.stat().st_size != item['size'] or not re.fullmatch('[0-9a-f]{64}', item.get('sha256', ''))
                or item.get('remote_verified') is not True
                or item.get('remote_key') != 'peritus/backups/dumps/' + path.name
                or item.get('remote_manifest_key') != 'peritus/backups/manifests/' + manifest_path.name):
                raise ValueError('Unverified backup identity')
            rows.append((at, path, item))
        except (OSError, ValueError, TypeError):
            protected[path.name] = 'unknown_or_unverified'
    rows.sort(key=lambda row: (row[0], row[1].name), reverse=True)
    tested = [row for row in rows if row[2].get('restore_tested') is True]
    if not tested:
        return [], {**protected, **{row[1].name: 'no_restore_tested_backup' for row in rows}}
    # Verify the recovery copy before allowing *any* pruning.
    if digest(tested[0][1]) != tested[0][2]['sha256']:
        raise ValueError('Restore-tested backup checksum mismatch; all dumps retained')
    keep = {row[1].name for row in rows[:config['backup_minimum_copies']]}
    days = set()
    for at, path, _ in rows:
        if at.date() not in days and len(days) < config['backup_minimum_copies']:
            days.add(at.date())
            keep.add(path.name)
    keep.add(tested[0][1].name)
    candidates = []
    for at, path, item in rows:
        if path.name in keep or at >= now - timedelta(days=config['backup_minimum_days']):
            protected[path.name] = 'recent_or_recovery_copy'
        else:
            candidates.append((path, item))
    return list(reversed(candidates))[:config['backup_batch_files']], protected


def cleanup_backups(settings, apply, config):
    from peritus.operations.cos import client, verify_remote
    report = report_base(settings, 'backups', apply)
    with test_lock() as locked:
        if not locked:
            skip(report, 'test_or_restore_active_or_lock_unavailable')
            return report, 'waiting'
        directory = settings.data_dir / 'backups'
        if directory.is_symlink():
            raise ValueError('Backup directory is a symbolic link')
        # Serializes scheduled/manual cleanup; pg_dump writes uniquely named new
        # dumps and an unfinished dump never has an eligible verified manifest.
        with (directory / '.cleanup.lock').open('a+b') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                skip(report, 'backup_cleanup_active')
                return report, 'waiting'
            rows, protected = backup_candidates(directory, datetime.now(timezone.utc), config)
            for reason in protected.values():
                skip(report, reason)
            report['candidates'] = [{'path': path.name, 'bytes': item['size'], 'sha256': item['sha256']}
                                    for path, item in rows]
            store = client(settings) if apply and rows else None
            # Verify the whole planned batch before unlinking any dump.
            for path, item in rows:
                if digest(path) != item['sha256']:
                    raise ValueError('Backup checksum mismatch; planned batch retained')
                if apply:
                    manifest = path.with_suffix('.json')
                    verify_remote(store, settings, item['remote_key'], item['sha256'], expected_size=item['size'])
                    verify_remote(store, settings, item['remote_manifest_key'], digest(manifest),
                                  expected_size=manifest.stat().st_size)
            if apply:
                for path, item in rows:
                    safe_path(directory, path).unlink()
                    report['files_removed'] += 1
                    report['bytes_reclaimed'] += item['size']
                sync_directory(directory)
    return report, 'healthy'


def sync_directory(path):
    descriptor = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def scratch_entry(root, entry):
    """Allow only pytest's top-level test_*current alias to a numbered sibling.

    Never follow the alias. The real sibling is inventoried separately.
    """
    if entry.parent==root and entry.is_symlink():
        prefix=entry.name.removesuffix('current')
        if prefix!=entry.name and prefix.startswith('test_'):
            target=Path(os.readlink(entry))
            if (target.parent==root and re.fullmatch(re.escape(prefix)+r'[0-9]+',target.name)
                    and safe_path(root,target).is_dir()):
                return entry.lstat()
        raise ValueError('Unknown scratch alias')
    return safe_path(root,entry).stat()


def scratch_candidates(workspace, now, config):
    """Explicit completed-workspace receipts; never infer safety from age alone."""
    local = workspace / 'local_work'
    cutoff = (now - timedelta(days=config['scratch_days'])).timestamp()
    candidates, protected = [], {}
    for receipt in sorted((local / 'scratch-receipts').glob('*.json')):
        try:
            safe_path(local, receipt)
            if receipt.stat().st_size > 1024**2:
                raise ValueError('Oversized receipt')
            value = json.loads(receipt.read_text())
            path = safe_path(local, workspace / value['workspace'])
            if (value.get('version') != 'peritus_completed_test_scratch_v1' or value.get('exitstatus') != 0
                or not path.name.startswith('pytest-') or path == local / 'scratch-receipts'):
                raise ValueError('Unaccepted scratch receipt')
            finished = datetime.fromisoformat(value['finished_at'])
            if finished.tzinfo is None or finished.timestamp() > cutoff or not path.exists():
                continue
            # Receipt binds the exact directory inode. Only a verified pytest
            # alias can accompany the original numbered fixture directories.
            stat = path.stat()
            if (stat.st_dev, stat.st_ino) != (value['device'], value['inode']):
                raise ValueError('Workspace replaced since completion')
            files = []
            for parent, dirs, names in os.walk(path, followlinks=False):
                for name in (*dirs, *names):
                    entry = Path(parent) / name
                    info = scratch_entry(path, entry)
                    if info.st_mtime > cutoff or not (entry.is_symlink() or entry.is_file() or entry.is_dir()):
                        raise ValueError('Workspace is recent or contains a special file')
                    if entry.is_symlink() or entry.is_file():
                        files.append((entry, info.st_size, info.st_mtime_ns, info.st_ino))
                if len(files) > 100000:
                    raise ValueError('Workspace exceeds bounded cleanup inventory')
            if stat.st_mtime > cutoff:
                raise ValueError('Workspace recently modified')
            candidates.append((path, files))
        except (OSError, ValueError, TypeError, KeyError):
            protected[receipt.name] = 'unverified_or_changed_workspace'
        if len(candidates) >= 10:
            break
    # Only generated .pyc files inside the live checkout's source/test trees.
    # No recursive sweep through checkpoints, rollback/source or result folders.
    for tree in (workspace / 'src', workspace / 'tests'):
        for parent, dirs, names in os.walk(tree, followlinks=False):
            dirs[:] = [name for name in dirs if not (Path(parent) / name).is_symlink()]
            if Path(parent).name != '__pycache__':
                continue
            for name in names:
                path = Path(parent) / name
                if name.endswith('.pyc') and not path.is_symlink() and path.is_file() and path.stat().st_mtime <= cutoff:
                    info = path.stat()
                    candidates.append((path, [(path, info.st_size, info.st_mtime_ns, info.st_ino)]))
                if len(candidates) >= config['batch_files']:
                    return candidates, protected
    cache = workspace/'.pytest_cache'
    tag = cache/'CACHEDIR.TAG'
    if not cache.is_symlink() and tag.is_file() and not tag.is_symlink() and tag.read_text().startswith('Signature: 8a477f597d28d172789f06886806bc55'):
        for name in ('nodeids', 'lastfailed', 'stepwise'):
            path = safe_path(workspace, cache/'v/cache'/name)
            if path.is_file() and path.stat().st_mtime <= cutoff:
                info = path.stat()
                candidates.append((path, [(path, info.st_size, info.st_mtime_ns, info.st_ino)]))
    return candidates, protected


def cleanup_scratch(settings, apply, config, workspace=WORKSPACE):
    report = report_base(settings, 'scratch', apply)
    with test_lock() as locked:
        if not locked:
            skip(report, 'test_or_restore_active_or_lock_unavailable')
            return report, 'waiting'
        candidates, protected = scratch_candidates(workspace, datetime.now(timezone.utc), config)
        for reason in protected.values():
            skip(report, reason)
        report['candidates'] = [{'path': str(path.relative_to(workspace)), 'files': len(files),
                                 'bytes': sum(row[1] for row in files)} for path, files in candidates]
        if apply:
            for path, files in candidates:
                for entry, size, mtime, inode in files:
                    info = scratch_entry(path,entry) if path!=entry else safe_path(workspace,entry).stat()
                    if (info.st_size, info.st_mtime_ns, info.st_ino) != (size, mtime, inode):
                        raise ValueError('Scratch changed during cleanup; retain remaining files')
                if path.is_dir():
                    shutil.rmtree(path)  # symlink-safe implementation; lock held
                else:
                    path.unlink()
                report['files_removed'] += len(files)
                report['bytes_reclaimed'] += sum(row[1] for row in files)
    return report, 'healthy'


async def archive(settings, apply, config):
    from peritus.db import make_pool
    from peritus.operations.cos import archive_pending
    from peritus.operations.maintenance import market_cache
    from peritus.operations.records import status, issue, resolve
    p = dict(settings.policy)
    p['storage'] = {**p['storage'], 'local_cache_days': config['market_target_days']}
    if 'market_cache_target_bytes' in config:
        p['storage']['local_cache_target_bytes'] = config['market_cache_target_bytes']
    settings = settings.model_copy(update={'policy': p})
    report = report_base(settings, 'market', apply)
    report['target_days'] = config['market_target_days']
    report['cache_target_bytes'] = p['storage']['local_cache_target_bytes']
    report['minimum_days'] = p['storage']['minimum_market_cache_days']
    async with make_pool(settings.database_dsn) as pool:
        await pool.wait(timeout=5)
        if not apply:
            async with pool.connection() as conn:
                size = await (await conn.execute('SELECT coalesce(sum(byte_size),0) AS bytes FROM artifact WHERE local_pruned_at IS NULL')).fetchone()
                pressure = (size['bytes'] > p['storage']['local_cache_target_bytes'] or
                            shutil.disk_usage(settings.data_dir).free < report['disk_floor_bytes']*1.5)
                days = report['minimum_days'] if pressure else report['target_days']
                rows = await (await conn.execute('''SELECT id,relative_path,byte_size,sha256 FROM artifact
                    WHERE verified_remote_at IS NOT NULL AND remote_key='peritus/'||relative_path AND local_pruned_at IS NULL
                    AND last_received < now()-%s*interval '1 day' ORDER BY last_received LIMIT %s''',
                    (days, config['batch_files']))).fetchall()
            report.update(pressure=pressure, effective_days=days)
            report['candidates'] = [{**row, 'id': str(row['id'])} for row in rows]
            report['note'] = 'Age-eligible snapshot only; pressure, locks, mtime and hashes are checked at removal.'
            return report, 'healthy'
        try:
            total = await archive_pending(pool, settings)
            result = await market_cache(pool, settings)
            report['market_result'] = result
            report['files_removed'] = result.get('files_evicted', 0)
            report['bytes_reclaimed'] = result.get('bytes_evicted', 0)
            if result.get('skipped'):
                skip(report, result['skipped'])
            async with pool.connection() as conn:
                cursor = await (await conn.execute("SELECT updated_at FROM provider_cursor WHERE source='market_cache_retention'")).fetchone()
                protected = await (await conn.execute('''SELECT count(*) FILTER(WHERE verified_remote_at IS NULL OR remote_key IS DISTINCT FROM 'peritus/'||relative_path) AS unverified,
                    count(*) FILTER(WHERE last_received>=now()-%s*interval '1 day') AS protected_recent
                    FROM artifact WHERE local_pruned_at IS NULL''', (report['minimum_days'],))).fetchone()
            if cursor:
                report['last_success_at'] = cursor['updated_at'].isoformat()
            for reason, count in protected.items():
                if count:
                    skip(report, reason, count)
            await resolve(pool, 'archive_failure')
            await status(pool, 'archive', 'healthy', 'Archive delivery and verified-cache retention completed.',
                         {'verified_uploads': total})
        except Exception:
            await issue(pool, 'archive_failure', 'Archive delivery or verified-cache retention needs attention',
                        'Inspect delivery, checksums and retention permissions. Preserve unverified evidence.')
            raise
    return report, 'waiting' if result.get('skipped') else 'healthy'


def cleanup_temporary(settings, apply, config):
    """Only interrupted atomic hydration downloads; unknown staging stays pinned."""
    import psycopg
    from psycopg.rows import dict_row
    report = report_base(settings, 'temporary', apply)
    cutoff = (datetime.now(timezone.utc)-timedelta(days=config['scratch_days'])).timestamp()
    with psycopg.connect(settings.database_dsn, row_factory=dict_row) as conn:
        # Same fixed order as market eviction and native audits. Session locks
        # are released by connection close, even after a failed SQL statement.
        from peritus.research.job_fence import CAPTURE_CACHE_LOCK
        for key in (71933506, CAPTURE_CACHE_LOCK):
            if not conn.execute('SELECT pg_try_advisory_lock(%s) AS held', (key,)).fetchone()['held']:
                skip(report, 'research_or_native_audit_active')
                return report, 'waiting'
            conn.commit()
        if apply:
            row = conn.execute("SELECT details FROM service_status WHERE name='cleanup_temporary'").fetchone()
            at = row['details'].get('last_success_at') if row else None
            if at and datetime.fromisoformat(at).timestamp() > datetime.now(timezone.utc).timestamp()-86400:
                skip(report, 'checked_today')
                return report, 'waiting'
        walked = 0
        for root in (settings.data_dir/'raw', settings.data_dir/'normalized'):
            if root.is_symlink():
                raise ValueError('Temporary cleanup root is a symbolic link')
            for parent, dirs, names in os.walk(root, followlinks=False):
                dirs[:] = [name for name in dirs if not (Path(parent)/name).is_symlink()]
                walked += 1
                if walked > 20000:
                    skip(report, 'directory_scan_limit')
                    return report, 'waiting'
                for name in names:
                    if not re.fullmatch(r'\.hydrate-[0-9a-f]{32}', name):
                        continue
                    path = safe_path(settings.data_dir, Path(parent)/name)
                    info = path.stat()
                    if not path.is_file() or info.st_mtime > cutoff or info.st_nlink != 1:
                        skip(report, 'recent_or_special_temporary')
                        continue
                    relative = str(path.relative_to(settings.data_dir))
                    if conn.execute('SELECT 1 FROM artifact WHERE relative_path=%s', (relative,)).fetchone():
                        skip(report, 'registered_evidence')
                        continue
                    report['candidates'].append({'path': relative, 'bytes': info.st_size})
                    if apply:
                        path.unlink()
                        sync_directory(path.parent)
                        report['files_removed'] += 1
                        report['bytes_reclaimed'] += info.st_size
                    if len(report['candidates']) >= config['batch_files']:
                        return report, 'healthy'
    return report, 'healthy'


def check_health(settings):
    """Missing/stale cleanup evidence becomes a dashboard issue, never success."""
    import psycopg
    from psycopg.rows import dict_row
    now = datetime.now(timezone.utc)
    limits = {'market': 7200, 'backups': 129600, 'research': 129600,
              'scratch': 129600, 'temporary': 129600}
    # Read the fixed, bounded status handoff before checking freshness. The
    # monitor already owns service-status writes; ubuntu never receives DB ACLs.
    try:
        scratch = read_scratch_report()
    except (OSError,ValueError,TypeError,KeyError):
        scratch = None
    with psycopg.connect(settings.database_dsn,row_factory=dict_row) as conn:
        previous = conn.execute("SELECT state,details FROM service_status WHERE name='cleanup_scratch'").fetchone()
        if not scratch and previous and previous['state'] != 'unavailable':
            conn.execute("UPDATE service_status SET state='unavailable',summary='Scratch cleanup status file is missing or invalid.' WHERE name='cleanup_scratch'")
    if scratch:
        if (not previous or previous['details'].get('attempted_at') != scratch['attempted_at']
            or previous['state'] == 'unavailable'):
            # Preserve the actual completed timestamp when a later lock refusal
            # reports an earlier successful run.
            scratch['completed_at'] = scratch.get('last_success_at')
            publish(settings,'scratch',scratch,scratch['state'])
    with psycopg.connect(settings.database_dsn, row_factory=dict_row) as conn:
        rows = {row['name']: row for row in conn.execute(
            "SELECT name,state,details FROM service_status WHERE name=ANY(%s)",
            (['cleanup_'+scope for scope in limits],)).fetchall()}
        for scope, limit in limits.items():
            row = rows.get('cleanup_'+scope)
            try:
                at = datetime.fromisoformat(row['details']['last_success_at'])
                fresh = at.tzinfo is not None and -5 <= (now-at).total_seconds() <= limit
            except (KeyError, TypeError, ValueError):
                fresh = False
            code = 'cleanup_'+scope+'_unavailable'
            if not fresh or row['state'] not in ('healthy','waiting'):
                conn.execute('''INSERT INTO issue(code,severity,summary,action) VALUES(%s,'warning',%s,%s)
                    ON CONFLICT(code) DO UPDATE SET resolved_at=NULL,last_seen=now(),attempts=issue.attempts+1''',
                    (code, scope.replace('_',' ').capitalize()+' cleanup is missing, stale or failed.',
                     'Inspect the cleanup timer, reader locks and receipt. Keep active and unverified evidence protected.'))
            else:
                conn.execute('UPDATE issue SET resolved_at=now() WHERE code=%s AND resolved_at IS NULL', (code,))


def release_upload_copies(settings, apply, config, report):
    """Retire duplicate job transport files. Never prune the working packets."""
    import psycopg
    from psycopg.rows import dict_row
    from peritus.operations.job_archive import LOCK, PREFIX, local
    from peritus.research.evaluate import cold_checksum
    now = datetime.now(timezone.utc)
    deadline = time.monotonic() + 45
    report.update(upload_files_removed=0, upload_bytes_reclaimed=0)
    with psycopg.connect(settings.database_dsn, row_factory=dict_row, autocommit=True) as conn:
        # The normal retention pass still owns private exports, shadow files
        # and old originals. Only handle the redundant upload spool here.
        def eligible(sha):
            return conn.execute("""SELECT max(a.byte_size) AS bytes,
                min(a.relative_path) FILTER (WHERE a.original_pruned_at IS NULL) AS original
                FROM research_job_archive a JOIN research_run_job j ON j.id=a.job_id
                WHERE a.sha256=%s
                HAVING bool_or(a.stage_pruned_at IS NULL) AND min(a.byte_size)=max(a.byte_size)
                  AND bool_and(a.verified_remote_at IS NOT NULL AND a.remote_key IS NOT DISTINCT FROM %s
                      AND j.state IN ('completed','technical_failure'))
                  AND NOT EXISTS(SELECT FROM shadow_artifact WHERE sha256=%s)
                  AND NOT EXISTS(SELECT FROM historical_artifact WHERE sha256=%s)""",
                (sha,PREFIX+sha,sha,sha)).fetchone()

        rows = conn.execute("""SELECT sha256 FROM research_job_archive
            WHERE stage_pruned_at IS NULL GROUP BY sha256
            HAVING bool_and(verified_remote_at IS NOT NULL)
            ORDER BY min(created_at),sha256 LIMIT %s""", (config['batch_files'],)).fetchall()
        for row in rows:
            if time.monotonic() >= deadline:
                skip(report, 'upload_cleanup_time_limit')
                break
            sha = row['sha256']
            packet = eligible(sha)
            if not packet or not packet['original']:
                skip(report, 'pinned_upload')
                continue
            target = local(settings,'job-archive/objects/'+sha)
            present = target.exists()
            if present:
                info = target.stat()
                if info.st_mtime >= (now-timedelta(days=1)).timestamp():
                    skip(report, 'recent_upload')
                    continue
                original = local(settings,packet['original'])
                if not original.is_file():
                    skip(report, 'missing_original')
                    continue
                source = original.stat()
                if (not target.is_file() or info.st_nlink != 1 or info.st_mode & 0o222
                        or info.st_size != packet['bytes'] or source.st_size != info.st_size
                        or cold_checksum(original) != sha or cold_checksum(target) != sha):
                    raise ValueError('Upload copy or original failed verification')

            # No multi-GB reads under the uploader lock. Revalidate the
            # receipts, file identities and change times at the point of use.
            key = int.from_bytes(bytes.fromhex(sha)[:4], signed=True)
            with conn.transaction():
                if not conn.execute('SELECT pg_try_advisory_xact_lock(%s,%s) held', (LOCK,key)).fetchone()['held']:
                    skip(report, 'upload_in_progress')
                    continue
                if eligible(sha) != packet or target.exists() != present:
                    skip(report, 'upload_changed')
                    continue
                if present:
                    for path,prior in ((target,info),(original,source)):
                        current = path.lstat()
                        if not os.path.samestat(prior,current) or current.st_ctime_ns != prior.st_ctime_ns:
                            raise ValueError('Upload copy changed during verification')
                    if not apply:
                        report['candidates'].append({'sha256':sha, 'bytes':info.st_size})
                        continue
                    target.unlink()
                    sync_directory(target.parent)
                    report['upload_files_removed'] += 1
                    report['upload_bytes_reclaimed'] += info.st_blocks*512
                if apply:
                    # Also reconcile shared receipts and a crash after unlink.
                    conn.execute("""UPDATE research_job_archive SET stage_pruned_at=clock_timestamp()
                        WHERE sha256=%s AND stage_pruned_at IS NULL""", (sha,))


def maintenance_report(settings, apply, config):
    """Observe the maintenance job and release verified duplicate upload copies."""
    import psycopg
    from psycopg.rows import dict_row
    report = report_base(settings, 'research', apply)
    release_upload_copies(settings, apply, config, report)
    report['files_removed'] = report['upload_files_removed']
    report['bytes_reclaimed'] = report['upload_bytes_reclaimed']
    with psycopg.connect(settings.database_dsn, row_factory=dict_row) as conn:
        row = conn.execute("""SELECT created_at,details FROM activity_log WHERE service='maintenance'
            ORDER BY created_at DESC LIMIT 1""").fetchone()
    if not row or not 0 <= (datetime.now(timezone.utc)-row['created_at']).total_seconds() <= 129600:
        skip(report, 'maintenance_did_not_complete_or_research_active')
        return report, 'waiting'
    report['files_removed'] += row['details'].get('bulk_cache_evicted', 0)
    report['completed_at'] = row['created_at'].isoformat()
    report['activity_expired'] = row['details'].get('activity_expired', 0)
    if row['details'].get('bulk_cache_evicted'):
        report['bytes_reclaimed'] = None  # The older pass records counts only.
    return report, 'healthy'


def hydrate_market(settings, identities):
    """Explicit on-demand retrieval using existing original-byte verification."""
    from peritus.operations.hydrate import database_session, restore_file
    if os.geteuid() != 0:
        raise PermissionError('Hydration requires root')
    with database_session() as db:
        rows = [(identity, db(identity, None, 'lookup')) for identity in identities]
        missing_bytes = 0
        for _, row in rows:
            if not row or not row['verified_remote_at'] or not row['remote_key']:
                raise ValueError('No verified original archive')
            path = safe_path(settings.data_dir, settings.data_dir / row['relative_path'])
            if not path.exists():
                missing_bytes += row['byte_size']
        floor = settings.policy['collection']['local_disk_floor_bytes']
        if shutil.disk_usage(settings.data_dir).free < floor + missing_bytes:
            raise OSError('Insufficient hydration headroom; research must wait')
        restored = 0
        for identity, row in rows:
            restored += restore_file(settings, row, ('raw', 'normalized'), 'peritus_collector')
            db(identity, None, 'restored')
    return {'verified': True, 'files_restored': restored, 'bytes_budgeted': missing_bytes,
            'pin_hours': 24, 'research_started': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scope', choices=['backups', 'scratch', 'archive', 'temporary', 'maintenance-report', 'health', 'hydrate-market'])
    parser.add_argument('--apply', action='store_true', help='Otherwise preview; no deletion or remote I/O')
    parser.add_argument('identities', nargs='*')
    args = parser.parse_args()
    from peritus.settings import load_settings
    settings = load_settings()
    config = policy()
    if args.scope == 'health':
        if args.apply:
            check_health(settings)
        return
    if args.scope == 'hydrate-market':
        import uuid
        if not args.apply or not args.identities or len(args.identities) > 1000:
            parser.error('Hydration needs --apply and 1–1000 original artifact UUIDs')
        if os.geteuid() != 0:
            parser.error('Hydration requires root')
        try:
            settings = load_settings(Path('/etc/peritus/backup.env'))
            print(json.dumps(hydrate_market(settings, list(dict.fromkeys(str(uuid.UUID(v)) for v in args.identities)))))
        except Exception as exc:
            print(json.dumps({'state': 'waiting', 'error_type': type(exc).__name__, 'research_started': False}))
            raise SystemExit(1)
        return
    scope = {'archive': 'market', 'maintenance-report': 'research'}.get(args.scope, args.scope)
    try:
        if args.scope == 'archive':
            report, state = asyncio.run(archive(settings, args.apply, config))
        else:
            function = {'backups': cleanup_backups, 'scratch': cleanup_scratch,
                        'temporary': cleanup_temporary,
                        'maintenance-report': maintenance_report}[args.scope]
            report, state = function(settings, args.apply, config)
        if args.apply:
            if scope == 'scratch':
                write_scratch_report(report,state)
            else:
                publish(settings, scope, report, state)
        print(json.dumps({**report, 'state': state}, default=str))
    except Exception as exc:
        # Never log exception messages, credentials, URLs or file contents.
        report = report_base(settings, scope, args.apply)
        report['files_removed'] = None
        report['bytes_reclaimed'] = None
        report['error_type'] = type(exc).__name__
        if args.apply:
            if scope == 'scratch':
                write_scratch_report(report,'failed')
            else:
                publish(settings, scope, report, 'failed')
        print(json.dumps({**report, 'state': 'failed'}))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
