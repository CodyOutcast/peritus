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
from peritus.research.job_recovery import Recoveries
from peritus.research.jobs import CATALOG_LIMIT, DEVELOPMENT_PACKET_ESTIMATE, PACKET_HEADROOM, path, read_json, validate_assignment
from peritus.settings import load_settings


BATCH_SIZE = 500
DB_HELPER = '''
import json, sys
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

job_id, lock, audit_lock, retryable, source, auditor, *options = sys.argv[1:]
space = tuple(map(int,options[:4]))
recoveries = json.loads(options[4]) if len(options)==5 else []
retryable = json.loads(retryable)
scheduled = job_id == 'scheduled'
with psycopg.connect('dbname=peritus user=postgres host=/var/run/postgresql',
                     options='-c statement_timeout=10000 -c timezone=UTC', row_factory=dict_row) as conn:
    def approved():
        return conn.execute('SELECT research_running AND research_engineering_hash=%s AS ready FROM control WHERE singleton',
                            (source,)).fetchone()['ready']

    def admitted():
        return approved() and (job_id=='pressure' or not conn.execute(
            'SELECT research_enable_blockers(%s,%s) AS reasons',(source,auditor)).fetchone()['reasons'])

    locked = conn.execute('SELECT pg_try_advisory_lock(%s) AS acquired', (int(lock),)).fetchone()
    print(json.dumps(locked), flush=True)
    if not locked['acquired']:
        sys.exit(3)
    wait = None
    if scheduled:
        wait = conn.execute("""SELECT details->>'job_id' AS id,details->>'reason' AS reason,
            details->'required_free_bytes' AS required_free_bytes FROM service_status
            WHERE name='research_job' AND state='waiting' AND updated_at>clock_timestamp()-interval '10 minutes'
              AND details->>'reason' IN ('original_input_cache_unavailable',
                'original_input_build_headroom_unavailable','original_input_copy_headroom_unavailable',
                'original_result_publication_headroom_unavailable')""").fetchone()
        selected = conn.execute("""SELECT id,engineering_hash,source_hash,config_hash,period,state FROM research_run_job
            WHERE state='running' OR (ready_at<=clock_timestamp()
              AND (state='queued' OR (state='technical_failure' AND attempt<2 AND error_code=ANY(%s))))
            ORDER BY (state='running') DESC,(run_id IS NOT NULL) DESC,(period='revalidation') DESC,created_at,id
            LIMIT 1""", (retryable,)).fetchone()
        # Recover exactly the job the worker would select. A stale receipt can
        # neither divert the worker nor restore files for a closed job.
        matching = [entry for entry in recoveries if selected and entry['job_id']==str(selected['id'])]
        reviewed = matching[0] if len(matching)==1 else None
        if reviewed and (reviewed['auditor_hash']!=auditor or any(
            reviewed[key]!=selected[key] for key in ('engineering_hash','source_hash','config_hash'))):
            reviewed = None
        supported = selected and (selected['engineering_hash']==source or reviewed is not None)
        if (wait and supported and wait['id']==str(selected['id'])
            and selected['period']=='development' and admitted()):
            job_id = wait['id']
        else:
            reserve = None
            if space and approved():
                free,floor,overhead,packet_floor=space
                # A planner turn may end with no job or reuse an original
                # packet. Never evict for a hypothetical three-copy build.
                # Real jobs still have pre-catalog protection, and the
                # collection reserve is defended even with no selected job.
                if supported and selected['period']=='development':
                    recent=conn.execute("""SELECT (a.inputs->'rounds.jsonl.gz'->>'byte_size')::bigint AS bytes
                        FROM research_job_assignment a JOIN research_run_job j ON j.id=a.job_id
                        WHERE j.period='development' AND a.inputs IS NOT NULL
                        ORDER BY a.created_at DESC,j.id LIMIT 1""").fetchone()
                    estimated=floor+overhead+3*max(packet_floor,recent['bytes'] if recent else 0)
                    if free<estimated:
                        reserve=estimated
                if reserve is None and free<floor+2**30:
                    reserve=floor+2**30
            if reserve is None:
                print('null', flush=True)
                sys.exit(0)
            # Reserve space before building a catalog or a multi-GB packet.
            # Keep every live program, unfinished job and upcoming audited scope.
            job_id='pressure'
            protected=conn.execute("""SELECT development_begins_at AS begins_at,validation_ends_at AS ends_at
                FROM research_program p WHERE NOT EXISTS(SELECT FROM research_program_end e WHERE e.program_id=p.id)
                UNION ALL SELECT begins_at-interval '1 day',ends_at FROM research_run_job
                WHERE state IN ('queued','running')
                   OR (state='technical_failure' AND attempt<2 AND error_code=ANY(%s))
                UNION ALL SELECT (details->>'development_begins_at')::timestamptz,
                    (details->>'development_ends_at')::timestamptz FROM service_status
                WHERE name='collection_integrity' AND state='ready' AND details->'development_data_ready'='true'::jsonb""",
                (retryable,)).fetchall()
    if job_id=='pressure':
        job={'pressure':True,'windows':protected,'required_free_bytes':reserve}
    else:
        job = conn.execute("""SELECT j.id,j.period,j.state,j.begins_at,j.ends_at,j.source_hash,j.config_hash,
            b.calendar_version,a.catalog_hash,a.catalog_byte_size FROM research_run_job j
            JOIN research_batch b ON b.id=j.batch_id
            LEFT JOIN research_job_assignment a ON a.job_id=j.id WHERE j.id=%s""", (job_id,)).fetchone()
        if scheduled:
            if wait['reason']=='original_result_publication_headroom_unavailable':
                eligible=job['state']=='running' and conn.execute('SELECT 1 FROM research_job_result WHERE job_id=%s',
                                                                   (job_id,)).fetchone() is not None
            else:
                eligible=job['state'] in ('queued','technical_failure')
            if job['period']!='development' or not eligible:
                job=None
            else:
                job.update(wait_reason=wait['reason'], required_free_bytes=wait['required_free_bytes'])
                if reviewed is not None:
                    job['reviewed_catalog_hash']=reviewed['catalog_hash']
    conn.commit()
    print(json.dumps(job, default=str), flush=True)
    for line in sys.stdin:
        request = json.loads(line)
        ids = request['ids']
        if request['action'] == 'admitted':
            reply = not scheduled or admitted()
        elif request['action'] == 'lookup':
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
            unfinished = job_id!='pressure' and conn.execute("""SELECT count(*) AS n FROM research_run_job WHERE id<>%s
                AND (state IN ('queued','running') OR
                (state='technical_failure' AND attempt<2 AND error_code=ANY(%s)))""",
                (job_id, retryable)).fetchone()['n']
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
                  AND NOT EXISTS(SELECT FROM research_program original
                    CROSS JOIN LATERAL research_effective_program(original.id) p
                    CROSS JOIN LATERAL jsonb_to_recordset(coalesce(research_program_validation_windows(p.id),
                      jsonb_build_array(jsonb_build_object('begins_at',p.validation_begins_at,'ends_at','infinity'))))
                      AS w(begins_at timestamptz,ends_at timestamptz)
                    WHERE NOT EXISTS(SELECT FROM research_program_end retired WHERE retired.program_id=p.id)
                      AND a.first_received<w.ends_at AND a.last_received>=w.begins_at)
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
                VALUES('routine','cache_hydration','Verified market copies outside protected research windows evicted.',%s)""",
                (Jsonb({'job_id':None if job_id=='pressure' else job_id,'files':reply,'bytes':request['bytes']}),))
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
    if not job or job['period']!='development' or (job['state']!='queued' and not job.get('wait_reason')):
        raise ValueError('Recovery requires an original queued development job')
    for field in ('begins_at', 'ends_at'):
        job[field] = stamp(job[field])
    encoded = canonical(catalog)
    digest = hashlib.sha256(encoded).hexdigest()
    if job['catalog_hash'] and (digest, len(encoded)) != (job['catalog_hash'], job['catalog_byte_size']):
        raise ValueError('Catalog differs from its permanent assignment')
    if job.get('reviewed_catalog_hash',digest)!=digest:
        raise ValueError('Catalog differs from the approved source recovery')
    validate_assignment(job, {'catalog': catalog, 'catalog_hash': digest, 'catalog_byte_size': len(encoded)})
    if job.get('wait_reason') in ('original_input_copy_headroom_unavailable','original_result_publication_headroom_unavailable'):
        # The worker already found an exact reusable packet. Reclaim space
        # for it without downloading the underlying market data.
        return [], 0, 0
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
                if not row['verified_remote_at'] or row['remote_key'] != 'peritus/'+row['relative_path']:
                    raise ValueError('Input needs an original verified archive copy')
                rows.append(row)
    return rows, sum(candidates[identity]['byte_size'] for identity in absent), len(absent)


def restore(settings, child, rows, missing_bytes, workers, *, reserve=None, scheduled=False):
    # Allow three copies of a compressed packet plus the standard job overhead.
    # Fourteen days of recent Peritus packets have measured under 2 GiB each.
    reserve = restore_reserve(settings) if reserve is None else reserve
    if not rows:
        return 0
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
            if scheduled and not request(child, 'admitted'):
                raise RuntimeError('Scheduled restoration no longer admitted')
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
    return settings.policy['collection']['local_disk_floor_bytes'] + PACKET_HEADROOM + 3 * DEVELOPMENT_PACKET_ESTIMATE


def reclaim(settings, child, job, catalog, missing_bytes, *, reserve=None, scheduled=False):
    """Reclaim verified, aged market copies outside the original queued input."""
    required = (restore_reserve(settings) if reserve is None else reserve) + missing_bytes
    if shutil.disk_usage(settings.data_dir).free >= required:
        return
    # Leave room for capture during transfer and compressed packet growth.
    target = required + 2**30
    protected = {item['id'] for record in catalog['records'] for item in (record['raw'], *record['derived'])}
    windows = catalog.get('evidence_windows')
    if windows is None:
        windows=[{key:job[key].isoformat() for key in ('begins_at','ends_at')}]
    after = ('-infinity','00000000-0000-0000-0000-000000000000')
    days = settings.policy['storage']['minimum_market_cache_days']
    while shutil.disk_usage(settings.data_dir).free < target:
        wait_for_native_audit()
        if scheduled and not request(child, 'admitted'):
            raise RuntimeError('Scheduled reclamation no longer admitted')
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
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('job_id', nargs='?', type=uuid.UUID)
    mode.add_argument('--scheduled',action='store_true')
    parser.add_argument('--workers', type=int, choices=range(1, 9), default=6)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--reclaim', action='store_true',
                        help='Allow verified old cache eviction outside the original development catalog')
    args = parser.parse_args()
    if args.reclaim and not args.apply:
        parser.error('--reclaim requires --apply')
    if args.scheduled and not (args.apply and args.reclaim):
        parser.error('--scheduled requires --apply --reclaim')
    if os.geteuid() != 0:
        raise PermissionError('Development hydration requires root')
    settings = load_settings(Path('/etc/peritus/backup.env'))
    source = auditor = ''
    recoveries = []
    if args.scheduled:
        from peritus.operations.integrity import auditor_hash
        from peritus.research.graph_spec import identity
        project = settings.config_file.parent.parent
        source, auditor = identity(project), auditor_hash(project)
        review_file=project/'config/research/job_recoveries.json'
        if review_file.is_file() and review_file.stat().st_size<=16384:
            recoveries=Recoveries.model_validate_json(review_file.read_bytes(),strict=True).model_dump(mode='json')['jobs']
    requested = 'scheduled' if args.scheduled else str(args.job_id)
    floor=settings.policy['collection']['local_disk_floor_bytes']
    pressure=[str(number) for number in (shutil.disk_usage(settings.data_dir).free,floor,
                                        PACKET_HEADROOM,DEVELOPMENT_PACKET_ESTIMATE)] if args.scheduled else []
    if args.scheduled:
        pressure.append(json.dumps(recoveries))
    with subprocess.Popen(['runuser', '-u', 'postgres', '--', '/opt/peritus/app/.venv/bin/python',
                           '-B', '-c', DB_HELPER, requested, str(LOCK), str(CAPTURE_CACHE_LOCK),
                           json.dumps(RETRYABLE), source, auditor, *pressure],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True) as child:
        try:
            if not receive(child)['acquired']:
                if args.scheduled:
                    return
                raise RuntimeError('Another research or retention turn owns the cache fence')
            job = receive(child)
            if args.scheduled and job is None:
                return
            if not job:
                raise ValueError('Original development job was not found')
            if job.get('pressure'):
                needed=job['required_free_bytes']
                if type(needed) is not int or not floor<needed<=floor+PACKET_HEADROOM+3*8*2**30:
                    raise ValueError('Proactive recovery requires a bounded disk estimate')
                reclaim(settings,child,{}, {'records':[],'evidence_windows':job['windows']},0,
                        reserve=needed,scheduled=True)
                return
            catalog_path = path(settings, f"research/jobs/{job['id']}/catalog.json")
            catalog = read_json(catalog_path, CATALOG_LIMIT)
            rows, missing_bytes, missing = recovery_plan(settings, child, job, catalog)
            reserve = restore_reserve(settings)
            if args.scheduled:
                needed = job['required_free_bytes']
                if type(needed) is not int or not floor<needed<=floor+PACKET_HEADROOM+3*8*2**30:
                    raise ValueError('Scheduled restoration requires a bounded worker disk estimate')
                reserve = needed
            print(json.dumps({'state': 'planned', 'job_id': job['id'], 'missing_files': missing,
                              'missing_bytes': missing_bytes, 'files_to_verify': len(rows),
                              'required_free_bytes': reserve + missing_bytes}), flush=True)
            if args.apply:
                if args.reclaim:
                    reclaim(settings, child, job, catalog, missing_bytes, reserve=reserve, scheduled=args.scheduled)
                del catalog
                count = restore(settings, child, rows, missing_bytes, args.workers, reserve=reserve, scheduled=args.scheduled)
                print(json.dumps({'state': 'complete', 'downloaded_files': count}), flush=True)
        finally:
            child.stdin.close()
            child.wait(timeout=15)


if __name__ == '__main__':
    main()
