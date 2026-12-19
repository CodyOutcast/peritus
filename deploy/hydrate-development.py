"""Restore verified market inputs for one queued development job."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from threading import local
import time
import uuid

from peritus.operations.cos import client
from peritus.operations.hydrate import restore_file
from peritus.operations.maintenance import remove_cached
from peritus.research.dataset import stamp
from peritus.research.files import canonical
from peritus.research.job_fence import CAPTURE_CACHE_LOCK, LOCK, RETRYABLE
from peritus.research.jobs import CATALOG_LIMIT, PACKET_HEADROOM, path, read_json, validate_assignment
from peritus.settings import load_settings


BATCH_SIZE = 500
DB_HELPER = '''
import json, sys
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

job_id, lock, audit_lock, retryable = sys.argv[1:]
with psycopg.connect('dbname=peritus user=postgres host=/var/run/postgresql',
                     options='-c statement_timeout=10000', row_factory=dict_row) as conn:
    locked = conn.execute('SELECT pg_try_advisory_lock(%s) AS acquired', (int(lock),)).fetchone()
    print(json.dumps(locked), flush=True)
    if not locked['acquired']:
        sys.exit(3)
    job = conn.execute("""SELECT j.id,j.period,j.state,j.begins_at,j.ends_at,j.source_hash,j.config_hash,
        b.calendar_version,a.catalog_hash,a.catalog_byte_size FROM research_run_job j
        JOIN research_batch b ON b.id=j.batch_id
        LEFT JOIN research_job_assignment a ON a.job_id=j.id WHERE j.id=%s""", (job_id,)).fetchone()
    conn.commit()
    print(json.dumps(job, default=str), flush=True)
    for line in sys.stdin:
        request = json.loads(line)
        ids = request['ids']
        if request['action'] == 'lookup':
            reply = conn.execute("""SELECT id,relative_path,sha256,byte_size,verified_remote_at,remote_key,
                local_pruned_at FROM artifact WHERE id=ANY(%s::uuid[])""", (ids,)).fetchall()
        elif request['action'] == 'restored':
            reply = conn.execute('UPDATE artifact SET local_pruned_at=NULL WHERE id=ANY(%s::uuid[])', (ids,)).rowcount
            if reply != len(ids):
                raise ValueError('Restoration metadata did not cover every verified file')
            conn.execute("""INSERT INTO activity_log(importance,service,message,details)
                VALUES('routine','cache_hydration','Verified development cache files restored.',%s)""",
                (Jsonb({'job_id': job_id, 'files': reply, 'bytes': request['bytes']}),))
        elif request['action'] == 'eviction_lock':
            unfinished = conn.execute("""SELECT count(*) AS n FROM research_run_job WHERE id<>%s
                AND (state IN ('queued','running') OR
                (state='technical_failure' AND attempt<2 AND error_code=ANY(%s)))""",
                (job_id, json.loads(retryable))).fetchone()['n']
            if unfinished:
                raise ValueError('Another original job requires its own protected cache')
            reply = conn.execute('SELECT pg_try_advisory_lock(%s) AS acquired', (audit_lock,)).fetchone()
        elif request['action'] == 'eviction_unlock':
            reply = conn.execute('SELECT pg_advisory_unlock(%s) AS released', (audit_lock,)).fetchone()
        elif request['action'] == 'eviction_candidates':
            reply = conn.execute("""SELECT id,relative_path,sha256,byte_size,last_received FROM artifact a
                WHERE a.local_pruned_at IS NULL AND a.verified_remote_at IS NOT NULL
                  AND a.remote_key='peritus/'||a.relative_path
                  AND a.last_received < clock_timestamp()-make_interval(days=>%s)
                  AND NOT EXISTS(SELECT FROM jsonb_to_recordset(%s) AS w(begins_at timestamptz,ends_at timestamptz)
                    WHERE a.first_received < w.ends_at AND a.last_received >= w.begins_at)
                  AND (a.last_received,a.id) > (%s::timestamptz,%s::uuid)
                ORDER BY a.last_received,a.id LIMIT %s""",
                (request['days'],Jsonb(request['windows']),*request['after'],request['limit'])).fetchall()
        elif request['action'] == 'evicted':
            reply = conn.execute("""UPDATE artifact SET local_pruned_at=clock_timestamp()
                WHERE id=ANY(%s::uuid[]) AND local_pruned_at IS NULL
                  AND verified_remote_at IS NOT NULL AND remote_key='peritus/'||relative_path""", (ids,)).rowcount
            if reply != len(ids):
                raise ValueError('Eviction metadata did not cover every verified file')
            conn.execute("""INSERT INTO activity_log(importance,service,message,details)
                VALUES('routine','cache_hydration','Verified market copies outside the queued development catalog evicted.',%s)""",
                (Jsonb({'job_id':job_id,'files':reply,'bytes':request['bytes']}),))
        else:
            raise ValueError('Invalid hydration metadata action')
        conn.commit()
        print(json.dumps(reply, default=str), flush=True)
'''


def chunks(items):
    for start in range(0, len(items), BATCH_SIZE):
        yield items[start:start + BATCH_SIZE]


def receive(child):
    line = child.stdout.readline()
    if not line:
        raise RuntimeError('Hydration lost its database helper')
    return json.loads(line)


def request(child, action, ids=(), byte_size=0, **fields):
    child.stdin.write(json.dumps({'action': action, 'ids': ids, 'bytes': byte_size, **fields}) + '\n')
    child.stdin.flush()
    return receive(child)


def wait_for_native_audit():
    deadline = time.monotonic() + 190  # The native audit unit has a three-minute service deadline.
    while True:
        result = subprocess.run(['systemctl', 'show', 'peritus-integrity.service',
                                 '--property=ActiveState', '--value'],
                                capture_output=True, text=True, check=True, timeout=10)
        if result.stdout.strip() not in ('active', 'activating'):
            return
        if time.monotonic() >= deadline:
            raise RuntimeError('Restore paused while native collection audit finishes')
        time.sleep(1)


def recovery_plan(settings, child, job, catalog):
    if not job or job['state'] != 'queued' or job['period'] != 'development':
        raise ValueError('Recovery requires an original queued development job')
    for field in ('begins_at', 'ends_at'):
        job[field] = stamp(job[field])
    encoded = canonical(catalog)
    digest = hashlib.sha256(encoded).hexdigest()
    if job['catalog_hash'] and (digest, len(encoded)) != (job['catalog_hash'], job['catalog_byte_size']):
        raise ValueError('Catalog differs from its permanent assignment')
    validate_assignment(job, {'catalog': catalog, 'catalog_hash': digest, 'catalog_byte_size': len(encoded)})
    candidates = {}
    absent = set()
    for record in catalog['records']:
        for item in (record['raw'], *record['derived']):
            original = path(settings, item['relative_path'])
            if not original.is_file():
                absent.add(item['id'])
            candidates[item['id']] = item
    rows = []
    for identities in chunks(list(candidates)):
        registered = request(child, 'lookup', identities)
        if len(registered) != len(identities):
            raise ValueError('Catalog contains unregistered market inputs')
        for row in registered:
            item = candidates[row['id']]
            if any(row[field] != item[field] for field in ('relative_path', 'sha256', 'byte_size')):
                raise ValueError('Registered input differs from the frozen catalog')
            if row['id'] in absent or row['local_pruned_at']:
                if not row['verified_remote_at'] or not row['remote_key']:
                    raise ValueError('Input needs an original verified archive copy')
                rows.append(row)
    return rows, sum(candidates[identity]['byte_size'] for identity in absent), len(absent)


def restore(settings, child, rows, missing_bytes, workers):
    # Allow three copies of a compressed packet plus the standard job overhead.
    # Fourteen days of recent Peritus packets have measured under 2 GiB each.
    reserve = restore_reserve(settings)
    if shutil.disk_usage(settings.data_dir).free < reserve + missing_bytes:
        raise OSError('Full restore and replay do not fit above the protected disk reserve')
    thread_state = local()

    def restore_one(row):
        if not hasattr(thread_state, 'store'):
            thread_state.store = client(settings)
        return restore_file(settings, row, ('raw', 'normalized'), 'peritus_collector', store=thread_state.store)

    restored = verified = restored_bytes = 0
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for batch in chunks(rows):
            wait_for_native_audit()
            if shutil.disk_usage(settings.data_dir).free < reserve + sum(row['byte_size'] for row in batch):
                raise OSError('Restore paused above the protected disk reserve')
            # Pruned paths usually retain their directories. Bootstrap any missing
            # parent serially before other downloads can use the directory.
            verified_batch = []
            pending = []
            errors = []
            for row in batch:
                if not (settings.data_dir / row['relative_path']).parent.is_dir():
                    try:
                        verified_batch.append((row, restore_one(row)))
                    except Exception as exc:
                        errors.append(type(exc).__name__)
                        break
                else:
                    pending.append(row)
            if not errors:
                futures = [(row, executor.submit(restore_one, row)) for row in pending]
                for row, future in futures:
                    try:
                        verified_batch.append((row, future.result()))
                    except Exception as exc:
                        errors.append(type(exc).__name__)
            if verified_batch:
                new_bytes = sum(row['byte_size'] for row, downloaded in verified_batch if downloaded)
                request(child, 'restored', [row['id'] for row, _ in verified_batch], new_bytes)
                verified += len(verified_batch)
                restored += sum(downloaded for _, downloaded in verified_batch)
                restored_bytes += new_bytes
                print(json.dumps({'state': 'restoring', 'verified_files': verified, 'total_files': len(rows),
                                  'downloaded_files': restored, 'downloaded_bytes': restored_bytes,
                                  'elapsed_seconds': round(time.monotonic() - started)}), flush=True)
            if errors:
                raise RuntimeError('Restore paused after download errors: ' + ','.join(sorted(set(errors))))
    return restored


def restore_reserve(settings):
    return settings.policy['collection']['local_disk_floor_bytes'] + PACKET_HEADROOM + 3 * 2**31


def reclaim(settings, child, job, catalog, missing_bytes):
    """Reclaim verified, aged market copies outside the original queued input."""
    required = restore_reserve(settings) + missing_bytes
    if shutil.disk_usage(settings.data_dir).free >= required:
        return
    # Leave room for capture during transfer and compressed packet growth.
    target = required + 2**30
    protected = {item['id'] for record in catalog['records'] for item in (record['raw'], *record['derived'])}
    windows = catalog.get('evidence_windows') or [
        {key:job[key].isoformat() for key in ('begins_at','ends_at')}]
    after = ('-infinity','00000000-0000-0000-0000-000000000000')
    days = settings.policy['storage']['minimum_market_cache_days']
    while shutil.disk_usage(settings.data_dir).free < target:
        wait_for_native_audit()
        if not request(child, 'eviction_lock')['acquired']:
            time.sleep(1)
            continue
        try:
            candidates = request(child, 'eviction_candidates', windows=windows, days=days, after=after, limit=BATCH_SIZE)
            if not candidates:
                break
            evicted = []
            evicted_bytes = 0
            now = datetime.now(timezone.utc)
            for row in candidates:
                if row['id'] in protected:
                    continue
                if remove_cached(settings.data_dir, row['relative_path'], row['sha256'], row['byte_size'],
                                 now, ('raw','normalized')):
                    evicted.append(row['id'])
                    evicted_bytes += row['byte_size']
            after = (candidates[-1]['last_received'], candidates[-1]['id'])
            if evicted:
                request(child, 'evicted', evicted, evicted_bytes)
                print(json.dumps({'state':'reclaiming','files':len(evicted),'bytes':evicted_bytes,
                                  'disk_free_bytes':shutil.disk_usage(settings.data_dir).free,
                                  'target_free_bytes':target}), flush=True)
        finally:
            request(child, 'eviction_unlock')
    if shutil.disk_usage(settings.data_dir).free < required:
        raise OSError('Eligible verified cache could not make room for this original restore')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job_id', type=uuid.UUID)
    parser.add_argument('--workers', type=int, choices=range(1, 9), default=6)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--reclaim', action='store_true',
                        help='Allow verified old cache eviction outside the original development catalog')
    args = parser.parse_args()
    if args.reclaim and not args.apply:
        parser.error('--reclaim requires --apply')
    if os.geteuid() != 0:
        raise PermissionError('Development hydration requires root')
    settings = load_settings(Path('/etc/peritus/backup.env'))
    catalog_path = path(settings, f'research/jobs/{args.job_id}/catalog.json')
    with subprocess.Popen(['runuser', '-u', 'postgres', '--', '/opt/peritus/app/.venv/bin/python',
                           '-B', '-c', DB_HELPER, str(args.job_id), str(LOCK), str(CAPTURE_CACHE_LOCK),
                           json.dumps(RETRYABLE)],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True) as child:
        try:
            if not receive(child)['acquired']:
                raise RuntimeError('Another research or retention turn owns the cache fence')
            job = receive(child)
            catalog = read_json(catalog_path, CATALOG_LIMIT)
            rows, missing_bytes, missing = recovery_plan(settings, child, job, catalog)
            print(json.dumps({'state': 'planned', 'job_id': str(args.job_id), 'missing_files': missing,
                              'missing_bytes': missing_bytes, 'files_to_verify': len(rows),
                              'required_free_bytes': restore_reserve(settings) + missing_bytes}), flush=True)
            if args.apply:
                if args.reclaim:
                    reclaim(settings, child, job, catalog, missing_bytes)
                del catalog
                count = restore(settings, child, rows, missing_bytes, args.workers)
                print(json.dumps({'state': 'complete', 'downloaded_files': count}), flush=True)
        finally:
            child.stdin.close()
            child.wait(timeout=15)


if __name__ == '__main__':
    main()
