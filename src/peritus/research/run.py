"""Trusted publication around bounded, network-free deterministic research."""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime,timezone,timedelta
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import signal
import tarfile
import tempfile
import threading
import uuid

from psycopg.types.json import Jsonb

from peritus.data.solana import Decoder
from peritus.db import make_pool
from peritus.operations.records import issue,resolve,status,status_on
from peritus.research.dataset import freeze
from peritus.research.catalog import catalog
from peritus.research.files import canonical,checksum,write_json
from peritus.research.sandbox import DEFAULT_FILE_LIMIT, command, decision_file_limit
from peritus.research.spec import ScreenSpec,ReplaySpec,StudySpec
from peritus.research.registry import prepare,seed_history,original_spec
from peritus.research.job_fence import singleton,compute_lookahead
from peritus.operations.resources import ResourceUnavailable, check_resources

NAMESPACE=uuid.UUID('90c60578-df81-4b10-a3c3-b836bf1c61ea')
INPUTS=('manifest.json','spec.json','rounds.jsonl.gz','source.tar.gz')
OUTPUTS=('acceptance.json','report.json','decisions.jsonl.gz')


class IsolatedChildExit(RuntimeError):
    def __init__(self,returncode):
        self.returncode=returncode
        super().__init__('Isolated compute process failed')


class IsolatedOutputLimitExceeded(RuntimeError):
    pass


def source_bundle(project,path):
    paths=sorted(list((project/'src/peritus').rglob('*.py'))+
        list((project/'config').rglob('*.json'))+[project/'config/application.toml',project/'pyproject.toml',project/'uv.lock'])
    with path.open('xb') as target,gzip.GzipFile(filename='',fileobj=target,mode='wb',mtime=0) as compressed:
        with tarfile.open(fileobj=compressed,mode='w|') as archive:
            for source in paths:
                data=source.read_bytes();info=tarfile.TarInfo(str(source.relative_to(project)))
                info.size=len(data);info.mode=0o644;info.mtime=0
                archive.addfile(info,io.BytesIO(data))
    return checksum(path)


@asynccontextmanager
async def pinned_kernel(project,bundle,source_hash,directory):
    """Run original archived code even if the checkout changes after freezing."""
    from peritus.research.source import restore_bundle
    with tempfile.TemporaryDirectory(prefix='.kernel-',dir=directory) as temporary:
        restored=asyncio.create_task(asyncio.to_thread(restore_bundle,bundle,source_hash,Path(temporary)/'source',project))
        try:
            frozen=await asyncio.shield(restored)
            yield frozen
        finally:
            # A cancelled to_thread call keeps writing. Finish bounded archive
            # restoration before deleting its private scratch directory.
            while not restored.done():
                try:await asyncio.shield(restored)
                except asyncio.CancelledError:continue
                except Exception:break
            if not restored.cancelled():restored.exception()


async def status_guard(guard,name,state,summary,details):
    """Use the original supervised lease, not a second pool checkout."""
    async with asyncio.timeout(5),guard.connection.transaction():
        await status_on(guard.connection,name,state,summary,details)


async def wait_task(task,pool,guard,message,details,settings):
    while True:
        done,_=await asyncio.wait({task},timeout=10)
        await guard.execute('SELECT 1');await guard.commit()
        if done:return task.result()
        check_resources(settings)
        health=await (await guard.execute("SELECT state,updated_at FROM service_status WHERE name='snapshot_collector'")).fetchone()
        await guard.commit()
        if not health or health['state']!='observing' or (datetime.now(timezone.utc)-health['updated_at']).total_seconds()>150:
            raise ResourceUnavailable('live_capture_unhealthy')
        await status_guard(guard,'research_tools','running',message,details)
        if getattr(guard,'job_id',None) is not None:
            await status_guard(guard,'research_job','running',message,
                details|{'job_id':str(guard.job_id),'trading_authorized':False})


async def compute(project,input_dir,output_dir,pool,guard,settings,timeout=600,kind='factor_screen',*,before_isolation=None,lookahead=False):
    from peritus.research import experiment
    if kind in experiment.KINDS:
        await experiment.freeze(settings,guard,input_dir,kind)
    module={'factor_screen':'peritus.engine.screen','portfolio_replay':'peritus.engine.replay',
            'replay_study':'peritus.engine.study','chronological_evaluation':'peritus.engine.evaluation',
            'fixed_revalidation':'peritus.engine.evaluation'}[kind]
    if before_isolation is not None:await before_isolation()
    file_limit=DEFAULT_FILE_LIMIT
    if kind=='factor_screen':
        file_limit=decision_file_limit(json.loads((input_dir/'spec.json').read_bytes()))
    async with compute_lookahead(guard,lookahead):
        await isolated(project,input_dir,output_dir,pool,guard,settings,module,timeout=timeout,kind=kind,file_limit=file_limit)


async def isolated(project,input_dir,output_dir,pool,guard,settings,module,*,timeout=600,kind='packet_verification',file_limit=DEFAULT_FILE_LIMIT):
    """One supervised child; no database, secrets, network or unassigned data."""
    process=await asyncio.create_subprocess_exec(*command(project,input_dir,output_dir,module,file_limit=file_limit),
        env={'PATH':'/usr/bin','LANG':'C.UTF-8'},stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,start_new_session=True)
    task=asyncio.create_task(process.communicate())
    try:
        async with asyncio.timeout(timeout):
            await wait_task(task,pool,guard,'Computing frozen research; no network, keys or database in the worker.',{'stage':'compute','kind':kind},settings)
        if process.returncode!=0:
            decisions=Path(output_dir)/'decisions.jsonl.gz'
            if process.returncode==-signal.SIGXFSZ or (
                    not decisions.is_symlink() and decisions.is_file() and decisions.stat().st_size==file_limit):
                raise IsolatedOutputLimitExceeded('Isolated output reached its reviewed file limit')
            raise IsolatedChildExit(process.returncode)
    finally:
        if process.returncode is None:
            os.killpg(process.pid,signal.SIGKILL)
            await process.wait()
        if not task.done():task.cancel()


async def screen(settings,hours=168,spec_file=None,idea_file=None,*,export_hash=None):
    return await research(settings,hours,spec_file,idea_file,'factor_screen',export_hash=export_hash)


async def replay(settings,hours=336,spec_file=None,idea_file=None,*,export_hash=None):
    return await research(settings,hours,spec_file,idea_file,'portfolio_replay',export_hash=export_hash)


async def study(settings,hours=336,spec_file=None,idea_file=None,*,export_hash=None):
    return await research(settings,hours,spec_file,idea_file,'replay_study',export_hash=export_hash)


async def stability(settings,hours=336,spec_file=None,idea_file=None,*,export_hash=None):
    spec_file=spec_file or settings.config_file.parent/'research/momentum_stability.json'
    return await research(settings,hours,spec_file,idea_file,'replay_study',
        expected_study_version='matched_replay_stability_v2',export_hash=export_hash)


async def operator_research(settings,command,hours,spec_file=None,idea_file=None,*,export_hash=None):
    """Normal CLI boundary; in-process coordinators above serve trusted mechanics."""
    kind={'screen':'factor_screen','replay':'portfolio_replay','study':'replay_study','stability':'replay_study'}[command]
    if command=='stability':spec_file=spec_file or settings.config_file.parent/'research/momentum_stability.json'
    return await research(settings,hours,spec_file,idea_file,kind,export_hash=export_hash,
        expected_study_version='matched_replay_stability_v2' if command=='stability' else None,operator_admission=True)


from peritus.engine.money import accounting, scale

@accounting
def validate_report(report,spec,manifest,source_hash,kind):
    from peritus.research.historical_quality import validate
    validate(manifest)
    if (kind not in ('factor_screen','portfolio_replay','replay_study') or
        report.get('kind')!=kind or report['dataset_hash']!=manifest['dataset_hash'] or
        report['config_hash']!=spec.digest or report['source_hash']!=source_hash or
        report['trading_authorized'] is not False or report['execution_pnl'] is not None or
        report['outcome'] not in ('insufficient_evidence','exploratory_only')):
        raise ValueError('Compute report identity/scope rejected')
    from peritus.research.spec import EdgeScreenSpec
    if isinstance(spec,EdgeScreenSpec):
        from peritus.research.screening import checked_support
        from peritus.research.gates import development_coverage
        from peritus.research.policy import load_policy
        value=report['summary']['edge_diagnostic'];coverage=development_coverage(manifest['acceptance'],load_policy())
        supported=checked_support(value,spec,manifest['acceptance'])
        if (report.get('spec')!=spec.model_dump() or report.get('qualification_eligible') is not False or
            report.get('scope')!='development_independent_edge_diagnostic' or
            value.get('version')!=spec.edge_costs.version or
            value.get('qualification_eligible') is not False or value['original_coverage_complete'] is not coverage or
            value['screen_supports_portfolio_study'] is not (coverage and supported)):
            raise ValueError('Edge diagnostic report scope or support rejected')
    if kind=='portfolio_replay':
        from decimal import Decimal
        from peritus.engine.analytics import validate_attribution
        summary=report['summary']
        validate_attribution(summary,spec.observation_max_age_seconds)
        from peritus.research.gates import assess,development_coverage
        from peritus.research.policy import load_policy
        if summary.get('numeric_gate')!=assess(summary,'development',load_policy(),
            coverage_complete=development_coverage(manifest['acceptance'],load_policy())
                and not summary['counts'].get('unresolved_evidence_boundary',0)):
            raise ValueError('Numerical development gate rejected')
        if (summary.get('account_currency')!=spec.account_currency or summary.get('config_hash')!=spec.digest
            or report.get('qualification_eligible') is not False or report.get('scope')!='development_simulated_book' or
            type(summary['maximum_held_and_reserved_slots']) is not int or
            not 0<=summary['maximum_held_and_reserved_slots']<=spec.top_n or
            Decimal(summary['ending_cash_account'])<0 or
            Decimal(summary['initial_cash_account'])!=Decimal(spec.initial_cash_units)/scale() or
            Decimal(summary['ending_liquidation_nav_account'])<Decimal(summary['ending_cash_account']) or
            Decimal(summary['ending_liquidation_nav_account'])-Decimal(spec.initial_cash_units)/scale()!=Decimal(summary['modeled_net_pnl_account'])):
            raise ValueError('Simulated portfolio report rejected')
    if kind=='replay_study':
        from peritus.engine.study import validate_study_report
        validate_study_report(report,spec,manifest)


async def research(settings,hours=168,spec_file=None,idea_file=None,kind='factor_screen',*,expected_study_version=None,export_hash=None,operator_admission=False):
    project=settings.config_file.parent.parent
    model,default={'factor_screen':(ScreenSpec,'momentum_screen.json'),
                   'portfolio_replay':(ReplaySpec,'momentum_replay.json'),
                   'replay_study':(StudySpec,'momentum_study.json')}[kind]
    config_path=spec_file or project/'config/research'/default
    if kind=='factor_screen':
        from peritus.research.spec import parse_screen
        spec=parse_screen(json.loads(config_path.read_text()))
    else:spec=model.model_validate_json(config_path.read_text())
    if expected_study_version is not None and spec.study_version!=expected_study_version:
        raise ValueError('Stability requires the complete v2 protocol')
    reference_registrations={}
    if kind=='replay_study':
        from peritus.engine.study import plan,reference_specs
        plan(spec)  # Reject an incomplete/invalid protocol before reserving trials.
    research=settings.data_dir/'research'
    (research/'runs').mkdir(parents=True,exist_ok=True,mode=0o750)
    run_id=None;staging=None;freeze_task=None;cancelled=threading.Event()
    async with make_pool(settings.database_dsn) as pool:
        await pool.wait(timeout=5)
        async with singleton(settings.database_dsn) as guard:
            if guard is None:return {'skipped':'research_or_retention_active'}
            try:
                check_resources(settings)
                if operator_admission:
                    from peritus.research import admission
                    from peritus.operations.research_control import identities
                    from peritus.operations.boundary import check as boundary
                    source,auditor=await asyncio.to_thread(identities,project)
                    _,reasons=await admission.readiness(guard.connection,source,auditor)
                    if reasons:return {'state':'waiting','reason':'operator_research_not_admitted','reasons':reasons,'trading_authorized':False}
                    if (await asyncio.to_thread(boundary,settings))['state']!='passed':
                        raise RuntimeError('Operator research requires passing capture boundary preflight')
                    async def operator_scope(conn):await admission.enforce(conn,settings,source,auditor)
                    guard.scope_check=operator_scope
                    await guard.check()
                    original=await admission.unfinished(guard.connection)
                    if original:return {'state':'waiting','reason':'original_job_first','job_id':str(original['id']),'trading_authorized':False}
                unfinished=await (await guard.execute("SELECT 1 FROM research_run_job WHERE state='running' LIMIT 1")).fetchone()
                await guard.commit()
                if unfinished:return {'skipped':'queued_job_recovery_required'}
                async with guard.connection.transaction():
                    conn=guard.connection
                    from peritus.research.program import active, policy as program_policy
                    from peritus.research.spec import EdgeScreenSpec
                    program=await active(conn)
                    if program or (operator_admission and program_policy(settings.config_file.parent)):
                        if not program or not isinstance(spec,EdgeScreenSpec) or hours!=336 or export_hash is not None:
                            return {'state':'waiting','reason':'program_requires_counted_edge_screen_and_grounded_study',
                                'program_id':str(program['id']) if program else None,'trading_authorized':False}
                    await seed_history(conn,settings)
                    registration=await prepare(conn,settings,spec,idea_file)
                    spec=await original_spec(conn,registration,spec)
                    if program:
                        from peritus.research.registry import reserve_experiment
                        await reserve_experiment(conn,program['id'],[registration])
                    if kind=='replay_study':
                        for role,reference in reference_specs(spec).items():
                            if role!='candidate':reference_registrations[role]=await prepare(conn,settings,reference,idea_file)
                    await conn.execute("UPDATE research_run SET state='technical_failure',error_type='Interrupted',finished_at=now() WHERE state='running'")
                    health=await (await conn.execute("SELECT state,updated_at FROM service_status WHERE name='snapshot_collector'")).fetchone()
                if not health or health['state']!='observing' or (datetime.now(timezone.utc)-health['updated_at']).total_seconds()>150:
                    raise RuntimeError('Research paused for live capture health')
                await status(pool,'research_tools','running','Freezing and auditing immutable snapshot/admission evidence.',{'stage':'dataset'})
                fixed_window={}
                if export_hash is None and getattr(spec,'account_currency',None)=='SOL' and hours in (336,504):
                    async with guard.connection.transaction():
                        conn=guard.connection
                        batch=await (await conn.execute('SELECT starts_at,development_end,validation_end,calendar_version FROM research_batch WHERE id=%s',(registration['batch_id'],))).fetchone()
                        if batch['calendar_version']=='prospective_v2':
                            from peritus.research.calendar import batch_windows
                            assigned=await batch_windows(conn,registration['batch_id'],'development' if hours==336 else 'calibration')
                            fixed_window={'evidence_windows':assigned}
                    end=assigned[-1]['ends_at'] if batch['calendar_version']=='prospective_v2' else batch['development_end' if hours==336 else 'validation_end']
                    if end>datetime.now(timezone.utc)-timedelta(minutes=2) and batch['calendar_version']=='prospective_v2':
                        return {'state':'waiting','reason':'actual_development_or_validation_evidence_unsettled','trading_authorized':False}
                    if not fixed_window and end<=datetime.now(timezone.utc)-timedelta(minutes=2):
                        fixed_window={'period_start':batch['starts_at'],'period_end':end}
                records,gaps=await catalog(pool,hours,**fixed_window) if export_hash is None else ([],[])
                staging=research/f'.staging-{uuid.uuid4()}'
                input_dir=staging/'input';output_dir=staging/'output'
                input_dir.mkdir(parents=True,mode=0o750);output_dir.mkdir(mode=0o750)
                source_hash=await asyncio.to_thread(source_bundle,project,input_dir/'source.tar.gz')
                write_json(input_dir/'spec.json',spec.model_dump())
                progress={'source_artifacts_checked':0,'rounds':len(records)}
                def advanced(value):
                    if cancelled.is_set():raise RuntimeError('Dataset audit preempted')
                    progress['source_artifacts_checked']=value
                if export_hash is not None:
                    from peritus.research.historical_acceptance import research_inputs
                    async with guard.connection.transaction():
                        conn=guard.connection
                        manifest=await research_inputs(conn,settings,export_hash,input_dir,source_hash)
                else:
                    freeze_task=asyncio.create_task(asyncio.to_thread(freeze,settings.data_dir,records,gaps,input_dir,
                        Decoder(settings.config_file.parent),source_hash,progress=advanced,evidence_windows=fixed_window.get('evidence_windows')))
                    manifest=await wait_task(freeze_task,pool,guard,'Auditing raw accounts, availability clocks, membership and archive checksums.',progress,settings)
                    # Manual and queued development must freeze the same
                    # source-bound quality receipt or exact evidence cannot be
                    # reused, despite identical native observations and math.
                    intervals=fixed_window.get('evidence_windows')
                    if kind in ('portfolio_replay','replay_study') and spec.account_currency=='SOL' and hours==336 and intervals:
                        from peritus.research.historical_quality import configured_version,ELIGIBLE_VERSION,attach
                        quality_version=configured_version(project)
                        if quality_version and (len(intervals)==1 or quality_version==ELIGIBLE_VERSION):
                            attach(manifest,'development',intervals,version=quality_version)
                            write_json(input_dir/'manifest.json',manifest)
                identity=hashlib.sha256(canonical({'kind':kind,'dataset':manifest['dataset_hash'],'config':spec.digest,'source':source_hash})).hexdigest()
                run_id=uuid.uuid5(NAMESPACE,identity);destination=research/'runs'/str(run_id)
                async with guard.connection.transaction():
                    conn=guard.connection
                    existing=await (await conn.execute('SELECT * FROM research_run WHERE identity_hash=%s',(identity,))).fetchone()
                    if existing and existing['state']=='completed':
                        shutil.rmtree(staging);staging=None
                        await status(pool,'research_tools','completed','Exact dataset/configuration/source already has an immutable result.',{'run_id':str(run_id)})
                        return {'run_id':str(run_id),'deduplicated':True,'outcome':existing['outcome']}
                    if not destination.exists():
                        os.replace(staging,destination);staging=None
                    else:
                        if checksum(destination/'input/manifest.json')!=checksum(input_dir/'manifest.json'):
                            raise ValueError('Existing run conflicts with frozen input identity')
                        shutil.rmtree(staging);staging=None
                    await conn.execute('''INSERT INTO research_run(id,identity_hash,kind,state,search_family,config_hash,
                        source_hash,dataset_hash,relative_path,config,variant_id,batch_id) VALUES(%s,%s,%s,'running',%s,%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT(identity_hash) DO UPDATE SET state='running',outcome=NULL,error_type=NULL,finished_at=NULL''',
                        (run_id,identity,kind,spec.name,spec.digest,source_hash,manifest['dataset_hash'],str(destination.relative_to(settings.data_dir)),Jsonb(spec.model_dump()),
                         registration['variant_id'],registration['batch_id']))
                    for role,reference in reference_registrations.items():
                        await conn.execute('''INSERT INTO research_run_reference(run_id,role,variant_id)
                            VALUES(%s,%s,%s) ON CONFLICT DO NOTHING''',(run_id,role,reference['variant_id']))
                input_dir=destination/'input';output_dir=destination/'output'
                for name in OUTPUTS:
                    (output_dir/name).unlink(missing_ok=True)
                    (output_dir/Path(name).with_suffix('.tmp')).unlink(missing_ok=True)
                async with pinned_kernel(project,input_dir/'source.tar.gz',source_hash,destination) as frozen:
                    await compute(frozen,input_dir,output_dir,pool,guard,settings,kind=kind)
                await guard.check()
                for name in OUTPUTS:
                    path=output_dir/name
                    if path.is_symlink() or not path.resolve().is_relative_to(output_dir.resolve()):raise ValueError('Compute output escapes scratch')
                    limit=decision_file_limit(spec.model_dump()) if name=='decisions.jsonl.gz' else DEFAULT_FILE_LIMIT
                    if not path.is_file() or path.stat().st_size>limit:raise ValueError('Invalid bounded compute output')
                report=json.loads((output_dir/'report.json').read_text())
                validate_report(report,spec,manifest,source_hash,kind)
                summary={ {'portfolio_replay':'replay','factor_screen':'screen','replay_study':'study'}[kind]:
                    report['summary'],'data':manifest['acceptance']}
                # A completed database row must never precede durable run files
                # or the directory rename that published their frozen identity.
                for folder,names in ((input_dir,INPUTS),(output_dir,OUTPUTS)):
                    for name in names:
                        with (folder/name).open('rb') as stream:os.fsync(stream.fileno())
                for folder in (input_dir,output_dir,destination,destination.parent):
                    descriptor=os.open(folder,os.O_DIRECTORY)
                    try:os.fsync(descriptor)
                    finally:os.close(descriptor)
                async with guard.connection.transaction():
                    conn=guard.connection
                    for folder,names in ((input_dir,INPUTS),(output_dir,OUTPUTS)):
                        for name in names:
                            path=folder/name;os.chmod(path,0o440)
                            await conn.execute('''INSERT INTO research_artifact(run_id,name,relative_path,sha256,byte_size)
                                VALUES(%s,%s,%s,%s,%s) ON CONFLICT(run_id,name) DO NOTHING''',
                                (run_id,name,str(path.relative_to(settings.data_dir)),checksum(path),path.stat().st_size))
                    await conn.execute("UPDATE research_run SET state='completed',outcome=%s,summary=%s,finished_at=now() WHERE id=%s",
                        (report['outcome'],Jsonb(summary),run_id))
                await resolve(pool,'research_failure')
                if kind=='replay_study':
                    message=f'Fixed development comparison/stress study recorded; {1+len(reference_registrations)} counted configurations. No qualification or trading.'
                elif kind=='portfolio_replay':
                    message=f"Development book replay recorded: {report['summary']['counts'].get('round_trips',0)} modeled round trips. No qualification or trading."
                else:message=f"Exploratory momentum screen recorded: {report['summary']['complete_decisions']} complete horizon decisions. No trading or executable P&L."
                await status(pool,'research_tools','completed',message,
                    {'run_id':str(run_id),'outcome':report['outcome'],'stage':'recorded'})
                return {'run_id':str(run_id),'deduplicated':False,'outcome':report['outcome'],'summary':summary}
            except BaseException as exc:
                cancelled.set()
                if freeze_task:
                    # Signal its bounded per-round callback, then join the actual
                    # writer before releasing the singleton or publishing failure.
                    while not freeze_task.done():
                        try:await asyncio.shield(freeze_task)
                        except asyncio.CancelledError:continue
                        except Exception:break
                    if not freeze_task.cancelled():freeze_task.exception()
                if guard.lost:raise
                await guard.check()
                async with guard.connection.transaction():
                    conn=guard.connection
                    if run_id:
                        await conn.execute("UPDATE research_run SET state='technical_failure',error_type=%s,finished_at=now() WHERE id=%s AND state='running'",
                            (type(exc).__name__,run_id))
                await issue(pool,'research_failure','Research audit or compute needs attention',
                    'No candidate advanced. Inspect retained staging/run evidence. Error type: '+type(exc).__name__)
                await status(pool,'research_tools','technical_failure','Audit/compute failed; no inferred zero or promotion was published.',{'error_type':type(exc).__name__})
                raise
