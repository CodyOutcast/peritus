import argparse
import asyncio
import getpass
import hashlib
import json
import logging
import os
from pathlib import Path
import signal
import subprocess
import uuid

from peritus.db import make_pool, migrate
from peritus.settings import load_settings, write_environment


def main():
    parser = argparse.ArgumentParser(description="Peritus setup and service entry points")
    parser.add_argument("--env-file", type=Path, help="Explicit bootstrap file; never inherited by services")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("serve", "collect", "archive", "doctor", "cos-check", "backup", "migrate", "owner-password", "check-integrations",'maintain-research','check-data-boundary','research-tool-broker','inference-broker','monitor-collection','audit-collection'):
        commands.add_parser(name)
    job_parser=commands.add_parser('research-job',help='Run or recover one original queued development job; no model or trading')
    job_parser.add_argument('--id',type=uuid.UUID,help='Otherwise resume unfinished work before the oldest ready job')
    commands.add_parser('research-step',help='One bounded checkpointed graph turn; disabled until explicit engineering/data admission')
    approval=commands.add_parser('approve-research-source',help='Root-only exact installed source approval; pauses research and never grants funded authority')
    approval.add_argument('sha256')
    approval.add_argument('--revision',type=int,required=True)
    approval.add_argument('--request-id',type=uuid.UUID,required=True)
    commands.add_parser('research-source-hash',help='Print the exact source identity needed for deliberate research approval')
    execution=commands.add_parser('execution-control',help='Root-only reviewed JSON owner command; no key, provider, signer or service start')
    execution.add_argument('path',type=Path)
    execution.add_argument('--sha256',required=True,help='SHA256 of the exact root-only request file')
    historical=commands.add_parser('accept-export',help='Private bounded supplied native-snapshot audit; exposed retrospective evidence only')
    historical.add_argument('path',type=Path)
    historical.add_argument('--sha256',required=True)
    historical.add_argument('--license-sha256',required=True)
    historical.add_argument('--chain-review-sha256',required=True)
    history_hydrate=commands.add_parser('hydrate-export',help='Root-only restoration of an original verified private supplied-export file')
    history_hydrate.add_argument('sha256')
    history_hydrate.add_argument('--name',required=True,choices=['export.tar.gz','request.json','source.tar.gz','manifest.json','acceptance.json','rounds.jsonl.gz'])
    for command in ('arm-shadow','shadow-step','shadow-report','publish-shadow'):
        item=commands.add_parser(command,help='Private prospective modeled shadow; no signing, submission or qualification')
        item.add_argument('id',type=(lambda value: value if value=='auto' else uuid.UUID(value)) if command=='shadow-step' else uuid.UUID,help='Finalist ID for arm-shadow; original book ID otherwise; shadow-step also accepts auto')
    for command in ('qualify-strategy','prepare-strategy-release'):
        item=commands.add_parser(command,help='Trusted original evidence only; no funded activation')
        item.add_argument('id',type=uuid.UUID,help='Original published shadow book UUID')
    commands.add_parser('publish-strategy-release',help='Root-only exact immutable eligible files; no activation').add_argument('id',type=uuid.UUID)
    shadow_hydrate=commands.add_parser('hydrate-shadow',help='Root-only exact restoration of one original private shadow packet file')
    shadow_hydrate.add_argument('id',type=uuid.UUID)
    shadow_hydrate.add_argument('--name',required=True,choices=['binding.json','source.tar.gz','runtime.tar.gz',
        'events.jsonl.gz','decisions.jsonl.gz','quotes.jsonl.gz','native.jsonl.gz','report.json'])
    screen_parser=commands.add_parser('screen',help='Audit a frozen development cohort and run an isolated factor diagnostic')
    screen_parser.add_argument('--hours',type=int,default=168)
    screen_parser.add_argument('--spec',type=Path)
    screen_parser.add_argument('--idea',type=Path)
    screen_parser.add_argument('--export-sha256',help='Use the complete original supplied packet for counted retrospective diagnostics; actual packet dates replace --hours')
    replay_parser=commands.add_parser('replay',help='Run one isolated development portfolio simulation; no qualification or trading')
    replay_parser.add_argument('--hours',type=int,default=336)
    replay_parser.add_argument('--spec',type=Path)
    replay_parser.add_argument('--idea',type=Path)
    replay_parser.add_argument('--export-sha256',help='Use the complete original supplied packet for counted retrospective diagnostics; actual packet dates replace --hours')
    study_parser=commands.add_parser('study',help='Run the fixed development references and complete stress protocol; no qualification')
    study_parser.add_argument('--hours',type=int,default=336)
    study_parser.add_argument('--spec',type=Path)
    study_parser.add_argument('--idea',type=Path)
    study_parser.add_argument('--export-sha256',help='Use the complete original supplied packet for counted retrospective diagnostics; actual packet dates replace --hours')
    stability_parser=commands.add_parser('stability',help='Run the fixed counted lookback grid and every execution stress; no winner selection')
    stability_parser.add_argument('--hours',type=int,default=336)
    stability_parser.add_argument('--spec',type=Path)
    stability_parser.add_argument('--idea',type=Path)
    stability_parser.add_argument('--export-sha256',help='Use the complete original supplied packet for counted retrospective diagnostics; actual packet dates replace --hours')
    plan_parser=commands.add_parser('plan-batch',help='Record development dates; actual validation/shadow require prospective freezes')
    plan_parser.add_argument('--idea',type=Path)
    plan_parser.add_argument('--start',required=True,help='First development date in UTC, YYYY-MM-DD')
    finalist_parser=commands.add_parser('commit-finalist',help='Reserve the future batch holdout with one counted candidate and frozen source; no evaluation')
    finalist_parser.add_argument('--batch',type=uuid.UUID,required=True)
    finalist_parser.add_argument('--variant',type=uuid.UUID,required=True)
    finalist_parser.add_argument('--run',type=uuid.UUID,required=True)
    abandon_parser=commands.add_parser('abandon-finalist',help='Evaluator/owner only: permanently consume the entire reserved window')
    abandon_parser.add_argument('id',type=uuid.UUID)
    validation_parser=commands.add_parser('commit-validation',help='Freeze one counted source candidate before its seven-day validation begins')
    validation_parser.add_argument('--batch',type=uuid.UUID,required=True)
    validation_parser.add_argument('--variant',type=uuid.UUID,required=True)
    validation_parser.add_argument('--run',type=uuid.UUID,required=True)
    commands.add_parser('abandon-validation',help='Evaluator/owner only: consume the entire reserved validation window').add_argument('id',type=uuid.UUID)
    evaluation_parser=commands.add_parser('evaluate',help='Private once-only native-period evaluation and controlled simulated-evidence release')
    evaluation_parser.add_argument('id',type=uuid.UUID,help='Prospective commitment UUID')
    evaluation_parser.add_argument('--stage',choices=['holdout','validation'],default='holdout')
    hydrate_parser=commands.add_parser('hydrate-artifact',help='Root-only restore of one verified COS cache object')
    hydrate_parser.add_argument('id',type=uuid.UUID)
    hydrate_parser.add_argument('--name',choices=['manifest.json','spec.json','source.tar.gz','rounds.jsonl.gz',
        'acceptance.json','report.json','decisions.jsonl.gz'])
    evaluation_hydrate=commands.add_parser('hydrate-evaluation',help='Root-only restore of one released verified evaluation artifact')
    evaluation_hydrate.add_argument('id',type=uuid.UUID,help='Evaluation run UUID')
    evaluation_hydrate.add_argument('--name',required=True,choices=['catalog.json','manifest.json','spec.json',
        'source.tar.gz','rounds.jsonl.gz','acceptance.json','report.json','decisions.jsonl.gz'])
    evaluation_hydrate.add_argument('--private',action='store_true',help='Restore the matching private input or completed attempt copy')
    job_hydrate=commands.add_parser('hydrate-research-job',help='Root-only exact restoration of one original private queued-job file')
    job_hydrate.add_argument('id',type=uuid.UUID)
    job_hydrate.add_argument('--phase',required=True,choices=['source','assignment','input','output'])
    job_hydrate.add_argument('--name',required=True,choices=['catalog.json','manifest.json','spec.json','source.tar.gz','rounds.jsonl.gz',
        'acceptance.json','report.json','decisions.jsonl.gz'])
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    # HTTP client INFO logs contain authenticated RPC URLs. Never emit them.
    for name in ("httpx","httpcore","qcloud_cos","urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)
    settings = None if args.command in ('hydrate-artifact','hydrate-evaluation','hydrate-research-job','hydrate-shadow','hydrate-export','publish-strategy-release','approve-research-source','execution-control') else load_settings(args.env_file)
    try:
        if args.command == "serve":
            import uvicorn
            from peritus.web.app import create_app
            uvicorn.run(create_app(settings), host=settings.policy["application"]["bind"],
                        port=settings.policy["application"]["port"], workers=1, access_log=False,
                        server_header=False, proxy_headers=True, forwarded_allow_ips="127.0.0.1",
                        limit_concurrency=64, timeout_keep_alive=5)
        elif args.command == "migrate":
            root = settings.config_file.parent.parent
            print(json.dumps({"applied": migrate(settings.database_dsn, root / "db/migrations",config_file=settings.config_file)}))
        elif args.command == "collect":
            from peritus.data.collector import collect
            async def managed():
                loop = asyncio.get_running_loop()
                task = asyncio.current_task()
                loop.add_signal_handler(signal.SIGTERM, task.cancel)
                try:
                    await collect(settings)
                except asyncio.CancelledError:
                    pass
            asyncio.run(managed())
        elif args.command == "archive":
            from peritus.operations.cos import archive_pending
            from peritus.operations.records import issue, resolve
            async def archive():
                async with make_pool(settings.database_dsn) as pool:
                    await pool.wait(timeout=5)
                    try:
                        total = await archive_pending(pool, settings)
                        from peritus.operations.maintenance import market_cache
                        await market_cache(pool,settings)
                    except Exception:
                        await issue(pool, "archive_failure", "Archive delivery or verified-cache retention needs attention",
                                    "Inspect cloud delivery, checksums and retention permissions. Unverified or corrupt evidence is never evicted.")
                        raise
                    await resolve(pool, "archive_failure")
                    from peritus.operations.records import status
                    await status(pool,'archive','healthy','Archive delivery and verified-cache retention completed.',
                        {'verified_uploads':total})
                    return total
            if settings.missing_cos:
                print(json.dumps({"state": "blocked", "missing": settings.missing_cos}))
                raise SystemExit(2)
            print(json.dumps({"verified_uploads": asyncio.run(archive())}))
        elif args.command == "cos-check":
            from peritus.operations.cos import roundtrip
            if settings.missing_cos:
                print(json.dumps({"state": "blocked", "missing": settings.missing_cos}))
                raise SystemExit(2)
            print(roundtrip(settings))
        elif args.command == "doctor":
            print(json.dumps({"cos_missing": settings.missing_cos,
                              "helius_configured": bool(settings.helius_api_key.get_secret_value()),
                              "dashboard_configured": settings.login_ready,
                              "trading": "disabled", "capital_authorized": 0}))
        elif args.command=='check-data-boundary':
            from peritus.operations.boundary import check
            report=check(settings)
            print(json.dumps(report,sort_keys=True))
            if report['state']!='passed':raise SystemExit(2)
        elif args.command=='research-tool-broker':
            from peritus.research.tool_broker import serve
            asyncio.run(serve(settings))
        elif args.command=='inference-broker':
            from peritus.research.inference_broker import serve
            asyncio.run(serve(settings))
        elif args.command=='audit-collection':
            from peritus.operations.integrity_task import inspect
            print(json.dumps(asyncio.run(inspect(settings)),sort_keys=True))
        elif args.command=='monitor-collection':
            from peritus.operations.monitor import monitor
            report=asyncio.run(monitor(settings))
            print(json.dumps(report,sort_keys=True))
            if report['state'] not in ('healthy','degraded','busy'):raise SystemExit(2)
        elif args.command=='research-job':
            from peritus.research.jobs import work
            async def research_job():
                loop=asyncio.get_running_loop();task=asyncio.current_task()
                loop.add_signal_handler(signal.SIGTERM,task.cancel)
                try:
                    if args.id is None:
                        from peritus.research.program_runtime import advance
                        result=await advance(settings)
                        if result is not None:return result
                    return await work(settings,args.id,scheduled=True)
                except asyncio.CancelledError:return {'state':'interrupted','resume_original_job':True}
                finally:loop.remove_signal_handler(signal.SIGTERM)
            print(json.dumps(asyncio.run(research_job()),sort_keys=True))
        elif args.command=='approve-research-source':
            from peritus.operations.research_control import approve_source
            print(json.dumps(approve_source(args.sha256,args.revision,args.request_id),sort_keys=True))
        elif args.command=='execution-control':
            from peritus.operations.execution_control import execute
            print(json.dumps(execute(args.path,args.sha256),sort_keys=True))
        elif args.command=='research-source-hash':
            from peritus.research.graph_spec import identity
            print(identity(settings.config_file.parent.parent))
        elif args.command=='research-step':
            from peritus.research.graph import step
            async def graph_command():
                loop=asyncio.get_running_loop();task=asyncio.current_task()
                loop.add_signal_handler(signal.SIGTERM,task.cancel)
                try:return await step(settings)
                except asyncio.CancelledError:return {'state':'interrupted','resume_original_task':True,'trading_authorized':False}
                finally:loop.remove_signal_handler(signal.SIGTERM)
            print(json.dumps(asyncio.run(graph_command()),sort_keys=True))
        elif args.command=='hydrate-export':
            from peritus.operations.hydrate import hydrate_history
            print(json.dumps(hydrate_history(args.sha256,args.name),sort_keys=True))
        elif args.command=='accept-export':
            from peritus.research.historical_acceptance import accept
            async def historical_command():
                async with make_pool(settings.database_dsn) as pool:
                    return await accept(pool,settings,args.path,args.sha256,args.license_sha256,args.chain_review_sha256)
            print(json.dumps(asyncio.run(historical_command()),sort_keys=True))
        elif args.command=='publish-strategy-release':
            from peritus.operations.hydrate import publish_release
            print(json.dumps(publish_release(args.id),sort_keys=True))
        elif args.command in ('qualify-strategy','prepare-strategy-release'):
            from peritus.research import qualification,releases
            action=qualification.qualify if args.command=='qualify-strategy' else releases.prepare
            print(json.dumps(asyncio.run(action(settings,args.id)),sort_keys=True))
        elif args.command in ('arm-shadow','shadow-step','shadow-report','publish-shadow'):
            from peritus.execution import shadow_forward,shadow_runtime,shadow_publication
            async def shadow_command():
                if args.command=='shadow-step':
                    if args.id=='auto':
                        from peritus.research.program_runtime import shadow
                        return await shadow(settings)
                    return await shadow_runtime.work(settings,args.id)
                async with make_pool(settings.database_dsn) as pool:
                    if args.command=='arm-shadow':return await shadow_forward.arm(pool,settings,args.id)
                    if args.command=='publish-shadow':return await shadow_publication.publish(pool,settings,args.id)
                    async with pool.connection() as conn:return await shadow_forward.coverage(conn,settings,args.id)
            print(json.dumps(asyncio.run(shadow_command()),sort_keys=True,default=lambda v:v.isoformat() if hasattr(v,'isoformat') else str(v)))
        elif args.command=='hydrate-shadow':
            from peritus.operations.hydrate import hydrate_shadow
            print(json.dumps(hydrate_shadow(args.id,args.name),sort_keys=True))
        elif args.command == "backup":
            backup(settings)
        elif args.command == "check-integrations":
            from peritus.operations.checks import check_integrations
            report=asyncio.run(check_integrations(settings))
            if any(result["state"]!="passed" for result in report["checks"].values()):
                raise SystemExit(2)
        elif args.command == "owner-password":
            set_owner_password()
        elif args.command in ('screen','replay','stability','study'):
            from peritus.research.run import operator_research
            print(json.dumps(asyncio.run(operator_research(settings,args.command,args.hours,args.spec,args.idea,export_hash=args.export_sha256)),sort_keys=True))
        elif args.command=='maintain-research':
            from peritus.operations.maintenance import maintain
            print(json.dumps(asyncio.run(maintain(settings)),sort_keys=True))
        elif args.command=='plan-batch':
            from datetime import date
            from peritus.research.registry import register_idea,load_idea,create_batch
            from peritus.research.policy import load_policy
            async def plan():
                async with make_pool(settings.database_dsn) as pool:
                    await pool.wait(timeout=5)
                    async with pool.connection() as conn:
                        identity=await register_idea(conn,load_idea(settings.config_file.parent,args.idea))
                        batch=await create_batch(conn,identity,date.fromisoformat(args.start),load_policy(settings.config_file.parent))
                        from peritus.research.calendar import batch_windows,serialized
                        return {'batch_id':str(batch['id']),'calendar_version':batch['calendar_version'],
                            'development_windows':serialized(await batch_windows(conn,batch['id'],'development')),
                            'policy_hash':batch['policy_hash'],'scope':'plan_only',
                            'validation_state':'awaiting_prospective_freeze','shadow_state':'awaiting_calibration',
                            'trading_authorized':False}
            print(json.dumps(asyncio.run(plan()),sort_keys=True))
        elif args.command in ('commit-finalist','abandon-finalist','commit-validation','abandon-validation'):
            from peritus.research.finalists import manage
            if args.command.startswith('commit'):
                operation='commit' if args.command=='commit-finalist' else 'commit-validation'
                result=asyncio.run(manage(settings,operation,args.batch,args.variant,args.run))
            else:
                result=asyncio.run(manage(settings,'abandon' if args.command=='abandon-finalist' else 'abandon-validation',args.id))
            print(json.dumps(result,sort_keys=True))
        elif args.command=='evaluate':
            from peritus.research.evaluate import evaluate
            print(json.dumps(asyncio.run(evaluate(settings,args.id,args.stage)),sort_keys=True))
        elif args.command in ('hydrate-artifact','hydrate-evaluation'):
            from peritus.operations.hydrate import hydrate
            print(json.dumps(hydrate(args.id,args.name,evaluation=args.command=='hydrate-evaluation',private=getattr(args,'private',False)),sort_keys=True))
        elif args.command=='hydrate-research-job':
            from peritus.operations.hydrate import hydrate_job
            print(json.dumps(hydrate_job(args.id,args.phase,args.name),sort_keys=True))
    except Exception as exc:
        # Provider/database exceptions can embed authenticated URLs or request headers.
        logging.error("command_failed command=%s type=%s; inspect configuration without printing secrets",
                      args.command, type(exc).__name__)
        raise SystemExit(1) from None


def backup(settings):
    from peritus.operations.cos import put_new_backup_verified, put_verified
    import psycopg
    import shutil
    import time
    logger=logging.getLogger("peritus.backup")
    phase=time.monotonic()
    with psycopg.connect(settings.database_dsn) as conn:
        database_size = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]
    if shutil.disk_usage(settings.data_dir).free < max(10*1024**3, database_size*2):
        raise OSError("Insufficient space for a bounded backup")
    directory = settings.data_dir / "backups"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    from datetime import datetime, timezone
    name = datetime.now(timezone.utc).strftime("peritus-%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex + ".dump"
    path = directory / name
    # pg_dump reads peer-authenticated local credentials, not a secret-bearing CLI URL.
    env = dict(os.environ, PGDATABASE="peritus", PGHOST="/var/run/postgresql", PGUSER="postgres")
    with path.with_suffix(".tmp").open("xb") as out:
        os.chmod(out.name, 0o600)
        subprocess.run(["/usr/bin/pg_dump", "--format=custom", "--no-owner", "--no-privileges"],
                       stdout=out, stderr=subprocess.DEVNULL, env=env, check=True, timeout=120)
        out.flush()
        os.fsync(out.fileno())
    os.replace(path.with_suffix(".tmp"), path)
    logger.info("backup_phase dump_seconds=%.3f bytes=%d",time.monotonic()-phase,path.stat().st_size)
    phase=time.monotonic()
    subprocess.run(["/usr/bin/pg_restore", "--list", str(path)], stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, check=True, timeout=20)
    logger.info("backup_phase list_seconds=%.3f",time.monotonic()-phase)
    phase=time.monotonic()
    if settings.missing_cos:
        with path.open("rb") as source:
            checksum=hashlib.file_digest(source,"sha256").hexdigest()
        manifest={"file":name,"sha256":checksum,"size":path.stat().st_size,
                  "remote_verified":False,"restore_tested":False}
    else:
        key="peritus/backups/dumps/"+name
        checksum,size=put_new_backup_verified(settings,key,path)
        manifest={"file":name,"sha256":checksum,"size":size,
                  "remote_verified":True,"restore_tested":False,"remote_key":key,
                  "remote_manifest_key":"peritus/backups/manifests/"+path.with_suffix(".json").name}
    logger.info("backup_phase hash_delivery_seconds=%.3f verified=%s",time.monotonic()-phase,manifest["remote_verified"])
    phase=time.monotonic()
    manifest_bytes=(json.dumps(manifest)+"\n").encode()
    # A local verified receipt is publishable only after both remote objects
    # have completed their exact readback; failed delivery retains the dump.
    if manifest["remote_verified"]:
        put_verified(settings,manifest["remote_manifest_key"],manifest_bytes,hashlib.sha256(manifest_bytes).hexdigest())
    with path.with_suffix(".json").open("xb") as out:
        out.write(manifest_bytes)
        out.flush()
        os.fsync(out.fileno())
    descriptor=os.open(directory,os.O_DIRECTORY)
    try:os.fsync(descriptor)
    finally:os.close(descriptor)
    with psycopg.connect(settings.database_dsn) as conn:
        conn.execute("""INSERT INTO service_status(name,state,summary) VALUES('backup',%s,%s)
            ON CONFLICT(name) DO UPDATE SET state=excluded.state,summary=excluded.summary,updated_at=now()""",
            ("archived" if manifest["remote_verified"] else "local_only",
             "Database dump completed; restore validation is recorded in its manifest. " +
             ("COS checksum verified." if manifest["remote_verified"] else "COS is not configured; this is not an off-host recovery copy.")))
    logger.info("backup_phase manifest_status_seconds=%.3f",time.monotonic()-phase)
    print(json.dumps(manifest))


def set_owner_password():
    if os.geteuid() != 0:
        raise PermissionError("Owner setup requires root")
    from dotenv import dotenv_values
    from peritus.web.auth import PASSWORDS
    path = Path("/etc/peritus/lab.env")
    password = getpass.getpass("New owner password (at least 16 characters): ")
    if len(password) < 16 or password != getpass.getpass("Confirm password: "):
        raise ValueError("Password confirmation or length failed")
    values = dict(dotenv_values(path, interpolate=False))
    values["PERITUS_DASHBOARD_PASSWORD_HASH"] = PASSWORDS.hash(password)
    write_environment(path, values)
    subprocess.run(["systemctl", "restart", "peritus-lab"], check=True)
    initial = Path("/home/ubuntu/.config/peritus/initial-login.txt")
    initial.unlink(missing_ok=True)
    print("Owner password updated, previous sessions revoked, initial login file removed.")


if __name__ == "__main__":
    main()
