"""Trusted, private native-period assignment, exact retry and publication.

Only reviewed key-free evaluator units call this coordinator. The worker runs
the committed source with no DB/network/keys. Publication consumes dates before
any private result bytes become group-readable. No qualification is granted.
"""
import asyncio
from datetime import datetime,timedelta,timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import threading
import uuid

from psycopg import sql
from psycopg.types.json import Jsonb

from peritus.data.solana import Decoder
from peritus.db import make_pool
from peritus.engine.evaluation import validate_report
from peritus.operations.boundary import check as check_boundary
from peritus.operations.evaluation_cache import published_receipt,cache_path,verify_copy
from peritus.operations.records import issue,resolve,status
from peritus.research.dataset import freeze,stamp
from peritus.research.evaluation_spec import EvaluationSpec
from peritus.research.files import canonical,checksum,write_json,private_artifact
from peritus.research.finalists import window_lock
from peritus.research.run import compute,check_resources,wait_task
from peritus.research.sandbox import DEFAULT_FILE_LIMIT
from peritus.research.source import restore_bundle

INPUTS=('catalog.json','manifest.json','rounds.jsonl.gz','source.tar.gz','spec.json')
OUTPUTS=('acceptance.json','decisions.jsonl.gz','report.json')


def fsync_dir(directory):
    descriptor=os.open(directory,os.O_DIRECTORY)
    try:os.fsync(descriptor)
    finally:os.close(descriptor)


def private_directory(root,relative):
    root=Path(root).resolve()
    directory=cache_path(root,relative,('evaluation/runs',))
    missing=[p for p in (directory,*directory.parents) if p!=root and p.is_relative_to(root) and not p.exists()]
    for path in reversed(missing):
        path.mkdir(mode=0o700);fsync_dir(path.parent)
    return directory


def durable(directory):
    for folder in (*sorted(directory.rglob('*'),reverse=True),directory):
        if folder.is_symlink():continue
        if folder.is_dir():
            fsync_dir(folder)
        elif folder.is_file():
            with folder.open('rb') as stream:os.fsync(stream.fileno())


def cold_checksum(path):
    """Checksum a large sequential packet without evicting live DB pages.

    The cache hint is advisory and never changes evidence or validation. Native
    audit and the collector can keep their working sets under the fixed cap.
    """
    digest=hashlib.sha256();offset=0
    with path.open('rb',buffering=0) as stream:
        advise=getattr(os,'posix_fadvise',None)
        if advise:
            try:advise(stream.fileno(),0,0,os.POSIX_FADV_SEQUENTIAL)
            except OSError:pass
        while chunk:=stream.read(4*1024**2):
            digest.update(chunk)
            if advise:
                try:advise(stream.fileno(),offset,len(chunk),os.POSIX_FADV_DONTNEED)
                except OSError:pass
            offset+=len(chunk)
    return digest.hexdigest()


def file_map(directory,names,*,cold_bulk=False,decision_limit=DEFAULT_FILE_LIMIT):
    result={}
    for name in names:
        path=directory/name
        if path.is_symlink() or not path.is_file():raise ValueError('Evaluation artifact is not a regular file')
        size=path.stat().st_size
        limit={'rounds.jsonl.gz':8*1024**3,'report.json':16*1024**2,
            'decisions.jsonl.gz':decision_limit}.get(name,DEFAULT_FILE_LIMIT)
        if size>limit:raise ValueError('Evaluation artifact exceeds its bounded size')
        result[name]={'sha256':cold_checksum(path) if cold_bulk and name=='rounds.jsonl.gz' else checksum(path),'byte_size':size}
    return result


def verify_files(directory,expected,*,decision_limit=DEFAULT_FILE_LIMIT):
    if file_map(directory,expected,decision_limit=decision_limit)!=expected:raise ValueError('Frozen evaluation artifact changed')


def audit_paths(project):
    # The coordinator's native auditor is allowed only if its actual code and
    # decoder/fee/token definitions are identical to the committed source. A
    # later decoder cannot silently reinterpret an earlier strategy's input.
    return [*(path for path in sorted((project/'src/peritus/data').glob('*.py'))
            # These supervise capture or project provider receipts into the
            # registry. extract_round/Decoder never use them to interpret the
            # frozen snapshot bytes. Keep every native reader/schema bound.
            if path.name not in ('collector.py','discovery_connection.py',
                'receipts.py','reconciliation.py','verification.py')),
        project/'src/peritus/research/dataset.py',project/'src/peritus/research/files.py',
        # Compare the native decoder's actual schemas. Adding an unrelated
        # execution IDL must not invalidate an already committed native source.
        *(project/'config/idl'/name for name in ('pump.json','pump_amm.json','pump_fees.json')),
        project/'config/execution_review.json',project/'config/token_extensions_review.json']


def audit_compatible(project,frozen):
    for path in audit_paths(project):
        old=frozen/path.relative_to(project)
        if not old.is_file() or checksum(path)!=checksum(old):raise ValueError('Native auditor differs from committed source')


async def assigned_catalog(conn,spec):
    async with conn.transaction():
        await conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        rows=await (await conn.execute('''SELECT s.id,s.due_at,s.decided_at,s.policy_version,s.selected_pools,
            row_to_json(r) AS raw,coalesce(json_agg(a ORDER BY a.kind) FILTER(WHERE a.id IS NOT NULL),'[]') AS derived
            FROM snapshot_round s JOIN artifact r ON r.id=s.id LEFT JOIN artifact a
                ON a.first_received=r.first_received AND a.kind IN
                ('pool_snapshots','capture_admission','quote_marks','pool_scout','pool_activity')
            WHERE s.due_at>=%s AND s.due_at<%s AND s.decided_at<%s AND s.decided_at<=clock_timestamp()
            AND (%s::jsonb IS NULL OR EXISTS(SELECT FROM jsonb_array_elements(%s::jsonb) w
              WHERE s.due_at>=(w->>'begins_at')::timestamptz AND s.due_at<(w->>'ends_at')::timestamptz))
            GROUP BY s.id,r.id ORDER BY s.due_at''',(spec.warmup_start,spec.ends_at,spec.ends_at,
                Jsonb(spec.model_dump(mode='json')['validation_windows']) if spec.version=='chronological_execution_v4' and spec.stage=='validation' else None,
                Jsonb(spec.model_dump(mode='json')['validation_windows']) if spec.version=='chronological_execution_v4' and spec.stage=='validation' else None))).fetchall()
        gaps=await (await conn.execute('''SELECT source,pool,started_at,ended_at,reason FROM coverage_gap
            WHERE started_at<%s AND coalesce(ended_at,%s)>=%s AND recovered_at IS NULL ORDER BY started_at''',
            (spec.ends_at,spec.ends_at,spec.warmup_start))).fetchall()
    now=datetime.now(timezone.utc)
    if now<spec.ends_at and (not rows or rows[-1]['due_at']!=spec.ends_at-timedelta(minutes=1)):
        raise ValueError('Final scheduled observation has not closed')
    for row in rows:
        row['selected_pools_sha256']=hashlib.sha256(canonical(row.pop('selected_pools'))).hexdigest()
        for source in [row['raw'],*row['derived']]:
            source['remote_verified']=source.get('verified_remote_at') is not None
            for key in list(source):
                if key not in ('id','kind','relative_path','sha256','byte_size','row_count','remote_key','remote_verified'):source.pop(key)
    return json.loads(json.dumps({'records':rows,'gaps':gaps},default=lambda value:
        value.isoformat() if isinstance(value,datetime) else str(value)))


def freeze_period(settings,project,spec,catalog,frozen,directory,stopped=None):
    audit_compatible(project,frozen)
    records=catalog['records']
    records=[row|{'due_at':stamp(row['due_at']),'decided_at':stamp(row['decided_at'])} for row in records]
    def progress(_):
        if stopped and stopped.is_set():raise RuntimeError('Private audit preempted')
    eligible=spec.version=='chronological_execution_v4' and spec.stage=='validation'
    assigned=spec.model_dump(mode='json')['validation_windows'] if eligible else None
    gaps=catalog['gaps']
    if eligible:
        from peritus.research.calendar import windows
        selected=windows(assigned)
        gaps=[g for g in gaps if any(stamp(g['started_at'])<w['ends_at'] and (g['ended_at'] is None or stamp(g['ended_at'])>w['begins_at']) for w in selected)]
    manifest=freeze(settings.data_dir,records,gaps,directory,Decoder(frozen/'config'),spec.source_hash,progress=progress,
        evidence_windows=assigned)
    manifest.pop('dataset_hash')
    manifest.update(schema_version=3,scope='assigned_chronological_period',evaluation_hash=spec.digest)
    from peritus.research.historical_quality import enabled,attach,ELIGIBLE_VERSION
    if eligible:
        if not enabled(frozen):raise ValueError('Frozen source lacks eligible historical quality policy')
        attach(manifest,'validation',assigned,version=ELIGIBLE_VERSION);manifest.pop('dataset_hash')
    elif spec.version=='chronological_execution_v3' and spec.stage=='validation' and enabled(frozen):
        attach(manifest,'validation',[{'begins_at':spec.begins_at.isoformat(),'ends_at':spec.ends_at.isoformat()}])
        manifest.pop('dataset_hash')
    manifest['dataset_hash']=hashlib.sha256(canonical(manifest)).hexdigest()
    write_json(directory/'manifest.json',manifest)
    return manifest


async def load_commitment(conn,identity,stage):
    if stage not in ('validation','holdout'):raise ValueError('Unknown sealed evaluation stage')
    table=sql.Identifier('validation_commitment' if stage=='validation' else 'finalist_commitment')
    row=await (await conn.execute(sql.SQL('''SELECT c.*,r.config AS source_spec,b.starts_at,b.policy,b.calendar_version,v.config AS selected_config,
        validation.begins_at AS actual_validation_start,validation.committed_at AS actual_validation_freeze,
        b.program_id,p.created_at AS validation_sealed_at,p.policy->>'version' AS program_version,
        b.development_end AS actual_development_end,research_program_validation_windows(b.program_id) AS validation_windows
        FROM {} c JOIN research_run r ON r.id=c.source_run_id JOIN research_batch b ON b.id=c.batch_id
        LEFT JOIN validation_commitment validation ON validation.batch_id=b.id
        LEFT JOIN LATERAL research_effective_program(b.program_id) p ON p.id=b.program_id
        JOIN strategy_variant v ON v.id=c.variant_id WHERE c.id=%s''').format(table),(identity,))).fetchone()
    if row is None:raise ValueError('Unknown prospective commitment')
    forward={}
    if row['calendar_version']=='prospective_v2':
        forward.update(version='chronological_execution_v2',validation_begins_at=row['actual_validation_start'],
            validation_frozen_at=row['actual_validation_freeze'])
        if row['program_id']:
            forward.update(version='chronological_execution_v3',validation_program_id=row['program_id'],
                validation_sealed_at=row['validation_sealed_at'])
            if row['program_version']=='historical_oos_program_v2':
                forward.update(version='chronological_execution_v4',validation_windows=row['validation_windows'],actual_development_end=row['actual_development_end'])
    if stage=='holdout' and row['policy'].get('version')=='sol-sqn-v2' and row['source_spec'].get('cost_model')=='native_sol_rank_budget_v2':
        forward.update(forward_shadow_start=row['begins_at'],finalist_frozen_at=row['committed_at'])
    spec=EvaluationSpec(**forward,stage=stage,batch_id=row['batch_id'],commitment_id=identity,source_run_id=row['source_run_id'],
        batch_start=row['starts_at'].date(),source_hash=row['source_hash'],source_spec=row['source_spec'],
        candidate_role=row['selected_config'].get('selection_role','candidate'),policy=row['policy'])
    if spec.policy.digest!=row['policy_hash']:raise ValueError('Frozen batch policy mismatch')
    if spec.bindings()['candidate'].digest!=row['config_hash']:raise ValueError('Frozen candidate configuration mismatch')
    return row,spec


async def assign(pool,settings,identity,stage):
    async with pool.connection() as conn:
        async with window_lock(conn):
            commitment,spec=await load_commitment(conn,identity,stage)
            await conn.commit()
            run_id=uuid.uuid5(identity,'chronological_execution_v1')
            existing=await (await conn.execute('SELECT * FROM evaluation_run WHERE id=%s',(run_id,))).fetchone()
            await conn.commit()
            if existing:
                if existing['spec_hash']!=spec.digest or existing['spec']!=spec.model_dump(mode='json'):
                    raise ValueError('Existing evaluation assignment conflicts with commitment')
                # A DB restore retains the original assignment, not just a hash
                # whose only bytes were on the lost host. Restore missing small
                # packet files from immutable DB facts; never recatalog or replace
                # an existing corrupt file. Large native caches remain operator
                # hydration work under their registered checksums.
                directory=private_directory(settings.data_dir,existing['relative_path'])
                for name,payload in (('catalog.json',existing['catalog']),('spec.json',existing['spec'])):
                    cache_path(settings.data_dir,existing['relative_path']+'/'+name,('evaluation/runs',))
                    if not (directory/name).exists():
                        recovered=directory/('.restore-'+uuid.uuid4().hex+'.json')
                        write_json(recovered,payload);os.replace(recovered,directory/name)
                fsync_dir(directory);fsync_dir(directory.parent)
                return existing,commitment,spec
            close=spec.ends_at if spec.version!='chronological_execution_v1' else spec.ends_at-timedelta(minutes=1)
            if datetime.now(timezone.utc)<close:raise ValueError('Evaluation period is not closed')
            directory=cache_path(settings.data_dir,f'evaluation/runs/{run_id}',('evaluation/runs',))
            if not directory.exists():
                catalog=await assigned_catalog(conn,spec)
                private_directory(settings.data_dir,'evaluation/runs')
                fsync_dir(directory.parent.parent)
                staging=directory.parent/('.assignment-'+uuid.uuid4().hex);staging.mkdir(mode=0o700)
                write_json(staging/'catalog.json',catalog)
                write_json(staging/'spec.json',spec.model_dump(mode='json'))
                durable(staging);os.replace(staging,directory);fsync_dir(directory.parent)
            old_spec=EvaluationSpec.model_validate_json((directory/'spec.json').read_text())
            if old_spec!=spec:raise ValueError('Existing private assignment conflicts with commitment')
            await conn.execute('''INSERT INTO evaluation_run(id,finalist_id,validation_id,spec,spec_hash,source_hash,
                catalog_sha256,catalog_byte_size,catalog,relative_path) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                (run_id,identity if stage=='holdout' else None,identity if stage=='validation' else None,
                 Jsonb(spec.model_dump(mode='json')),spec.digest,spec.source_hash,checksum(directory/'catalog.json'),
                 (directory/'catalog.json').stat().st_size,Jsonb(json.loads((directory/'catalog.json').read_text())),str(directory.relative_to(settings.data_dir))))
            row=await (await conn.execute('SELECT * FROM evaluation_run WHERE id=%s',(run_id,))).fetchone()
            await conn.commit()
            return row,commitment,spec


async def start_attempt(conn,run_id):
    # A live process is excluded by the research singleton. Only after acquiring
    # it may a leftover running attempt be marked as interrupted, never replaced.
    await conn.execute("UPDATE evaluation_attempt SET state='technical_failure',error_type='InterruptedAttempt' WHERE run_id=%s AND state='running'",(run_id,))
    ordinal=(await (await conn.execute('SELECT coalesce(max(ordinal),0)+1 AS n FROM evaluation_attempt WHERE run_id=%s',(run_id,))).fetchone())['n']
    identity=uuid.uuid4()
    await conn.execute("INSERT INTO evaluation_attempt(id,run_id,ordinal,state) VALUES(%s,%s,%s,'running')",(identity,run_id,ordinal))
    return {'id':identity,'ordinal':ordinal}


async def publish(pool,settings,row,attempt,commitment,spec):
    async with pool.connection() as conn:receipt=await published_receipt(conn,settings,row,attempt)
    if receipt:
        await resolve(pool,'evaluation_failure')
        return receipt
    base=cache_path(settings.data_dir,row['relative_path'],('evaluation/runs',))
    output=base/'attempts'/str(attempt['ordinal'])/'output'
    verify_files(base/'input',row['inputs']);verify_files(output,attempt['outputs'])
    report=json.loads((output/'report.json').read_text());manifest=json.loads((base/'input/manifest.json').read_text())
    validate_report(report,spec,manifest)
    if report!=attempt['result']:raise ValueError('Completed private report changed')
    async with pool.connection() as conn:
        released=await (await conn.execute('SELECT * FROM evaluation_release WHERE run_id=%s',(row['id'],))).fetchone()
        if not released:
            await conn.execute('''INSERT INTO evaluation_release(run_id,attempt_id,batch_id,variant_id,stage,source_hash,
                config_hash,outcome,summary) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                (row['id'],attempt['id'],commitment['batch_id'],commitment['variant_id'],spec.stage,spec.source_hash,
                 commitment['config_hash'],report['outcome'],Jsonb(report['summary'])))
    # The release/disclosure transaction has committed before public bytes or
    # financial summary become accessible. A copy failure is pending delivery,
    # recovered by this same function, never another financial evaluation.
    metadata=row['inputs']|attempt['outputs']
    parent=settings.data_dir/'research/evaluations';parent.mkdir(parents=True,exist_ok=True,mode=0o2750)
    destination=parent/str(row['id'])
    if not destination.exists():
        check_resources(settings)
        if shutil.disk_usage(settings.data_dir).free<sum(v['byte_size'] for v in metadata.values())+settings.policy['collection']['local_disk_floor_bytes']:
            raise RuntimeError('Publication waits for local disk headroom')
        staging=parent/('.publish-'+uuid.uuid4().hex);staging.mkdir(mode=0o700)
        try:
            for name in metadata:
                original=(base/'input' if name in INPUTS else output)/name
                shutil.copyfile(original,staging/name);(staging/name).chmod(0o440)
            verify_files(staging,metadata);durable(staging)
            staging.chmod(0o2750);os.replace(staging,destination);fsync_dir(parent)
        except BaseException:
            # These are disposable copies. The immutable private input/result
            # and committed release remain authoritative for exact recovery.
            if staging.exists():shutil.rmtree(staging)
            raise
    verify_files(destination,metadata)
    async with pool.connection() as conn:
        for name,value in metadata.items():
            await conn.execute('''INSERT INTO evaluation_artifact(run_id,name,relative_path,sha256,byte_size)
                VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                (row['id'],name,str((destination/name).relative_to(settings.data_dir)),value['sha256'],value['byte_size']))
    await resolve(pool,'evaluation_failure')
    await status(pool,'evaluation','published','Frozen-period simulated evidence published; no qualification or trading.',
        {'run_id':str(row['id']),'stage':spec.stage,'outcome':report['outcome']})
    return {'run_id':str(row['id']),'stage':spec.stage,'outcome':report['outcome'],'deduplicated':bool(released)}


async def evaluate(settings,identity,stage='holdout',*,scheduled=False):
    boundary=await asyncio.to_thread(check_boundary,settings)
    if boundary['state']!='passed':raise RuntimeError('Native capture access preflight is blocked')
    project=settings.config_file.parent.parent.resolve()
    async with make_pool(settings.database_dsn) as pool:
        await pool.wait(timeout=5)
        async with pool.connection() as guard:
            locked=await (await guard.execute('SELECT pg_try_advisory_lock(71933506) AS locked')).fetchone();await guard.commit()
            if not locked['locked']:raise RuntimeError('Another serial research task is active')
            attempt=None;freeze_task=None;stopped=threading.Event()
            try:
                work_guard=guard
                if scheduled:
                    from peritus.research.job_fence import Fence
                    from peritus.research.program_runtime import admitted
                    async def scope(conn):await admitted(conn,settings)
                    work_guard=Fence(guard);work_guard.scope_check=scope
                    await work_guard.check()
                check_resources(settings)
                health=await (await guard.execute("SELECT state,updated_at FROM service_status WHERE name='snapshot_collector'")).fetchone()
                await guard.commit()
                if not health or health['state']!='observing' or (datetime.now(timezone.utc)-health['updated_at']).total_seconds()>150:
                    raise RuntimeError('Evaluation paused for live capture health')
                row,commitment,spec=await assign(pool,settings,identity,stage)
                base=cache_path(settings.data_dir,row['relative_path'],('evaluation/runs',))
                if checksum(base/'catalog.json')!=row['catalog_sha256'] or (base/'catalog.json').stat().st_size!=row['catalog_byte_size']:
                    raise ValueError('Frozen native assignment catalog changed')
                async with pool.connection() as conn:
                    completed=await (await conn.execute("SELECT * FROM evaluation_attempt WHERE run_id=%s AND state='completed'",(row['id'],))).fetchone()
                if completed:return await publish(pool,settings,row,completed,commitment,spec)
                async with pool.connection() as conn:attempt=await start_attempt(conn,row['id'])
                directory=private_directory(settings.data_dir,row['relative_path']+'/attempts/'+str(attempt['ordinal']))
                source_file=private_artifact(settings.data_dir,commitment['relative_path'])
                frozen=await asyncio.to_thread(restore_bundle,source_file,spec.source_hash,directory/'source',project)
                inputs=cache_path(settings.data_dir,row['relative_path']+'/input',('evaluation/runs',))
                missing=[]
                if row['inputs'] is not None:
                    for name,identity in row['inputs'].items():
                        relative=row['relative_path']+'/input/'+name
                        path=cache_path(settings.data_dir,relative,('evaluation/runs',))
                        if path.exists():verify_copy(settings.data_dir,relative,identity,('evaluation/runs',))
                        else:missing.append(name)
                if missing:
                    # Only an unfinished financial attempt reaches this branch.
                    # Re-audit the ORIGINAL catalog using the committed decoder;
                    # never refresh it or overwrite surviving/corrupt evidence.
                    staging=directory/'recovered-input';staging.mkdir(mode=0o700)
                    for name in ('catalog.json','spec.json'):shutil.copyfile(base/name,staging/name)
                    shutil.copyfile(source_file,staging/'source.tar.gz')
                    catalog=json.loads((base/'catalog.json').read_text())
                    freeze_task=asyncio.create_task(asyncio.to_thread(freeze_period,settings,project,spec,catalog,frozen,staging,stopped))
                    await wait_task(freeze_task,pool,work_guard,'Recovering the original unfinished evaluation packet.',{'stage':stage},settings)
                    verify_files(staging,row['inputs'])
                    durable(staging);inputs.mkdir(mode=0o700,exist_ok=True)
                    for name in missing:os.replace(staging/name,inputs/name)
                    durable(inputs);fsync_dir(base)
                if row['dataset_hash'] is None:
                    if not inputs.exists():
                        staging=directory/'input';staging.mkdir(mode=0o700)
                        for name in ('catalog.json','spec.json'):shutil.copyfile(base/name,staging/name)
                        shutil.copyfile(source_file,staging/'source.tar.gz')
                        catalog=json.loads((base/'catalog.json').read_text())
                        freeze_task=asyncio.create_task(asyncio.to_thread(freeze_period,settings,project,spec,catalog,frozen,staging,stopped))
                        await wait_task(freeze_task,pool,work_guard,'Auditing a private, immutable period assignment.',{'stage':stage},settings)
                        durable(staging);os.replace(staging,inputs);fsync_dir(base)
                    manifest=json.loads((inputs/'manifest.json').read_text())
                    if checksum(inputs/'catalog.json')!=row['catalog_sha256'] or checksum(inputs/'source.tar.gz')!=spec.source_hash:
                        raise ValueError('Private input source or catalog identity conflicts')
                    metadata=file_map(inputs,INPUTS)
                    async with pool.connection() as conn:
                        await conn.execute('UPDATE evaluation_run SET dataset_hash=%s,inputs=%s WHERE id=%s',
                            (manifest['dataset_hash'],Jsonb(metadata),row['id']))
                        row=await (await conn.execute('SELECT * FROM evaluation_run WHERE id=%s',(row['id'],))).fetchone()
                verify_files(inputs,row['inputs'])
                output=directory/'output';output.mkdir(mode=0o700)
                await compute(frozen,inputs,output,pool,work_guard,settings,kind='chronological_evaluation')
                manifest=json.loads((inputs/'manifest.json').read_text());report=json.loads((output/'report.json').read_text())
                validate_report(report,spec,manifest);outputs=file_map(output,OUTPUTS);durable(directory)
                fsync_dir(directory.parent);fsync_dir(base)
                async with pool.connection() as conn:
                    await conn.execute("UPDATE evaluation_attempt SET state='completed',result=%s,outputs=%s WHERE id=%s",(Jsonb(report),Jsonb(outputs),attempt['id']))
                    completed=await (await conn.execute('SELECT * FROM evaluation_attempt WHERE id=%s',(attempt['id'],))).fetchone()
                return await publish(pool,settings,row,completed,commitment,spec)
            except BaseException as exc:
                stopped.set()
                if freeze_task and not freeze_task.done():
                    try:await asyncio.shield(freeze_task)
                    except BaseException:pass
                if attempt:
                    async with pool.connection() as conn:
                        await conn.execute("UPDATE evaluation_attempt SET state='technical_failure',error_type=%s WHERE id=%s AND state='running'",(type(exc).__name__,attempt['id']))
                await issue(pool,'evaluation_failure','Private evaluation or publication needs attention',
                    'Frozen assignment/source are retained; no new finalist or dataset is selected. Error type: '+type(exc).__name__)
                raise
            finally:
                await guard.rollback();await guard.execute('SELECT pg_advisory_unlock(71933506)');await guard.commit()
