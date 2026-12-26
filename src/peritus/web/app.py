import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
import hmac
import hashlib
import json
import logging
import secrets
from uuid import UUID,uuid4
from urllib.parse import parse_qsl

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, FileResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from psycopg import Error as DatabaseError
from psycopg.errors import QueryCanceled
from psycopg_pool import PoolTimeout
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.middleware.gzip import GZipMiddleware

from peritus.db import make_pool
from peritus.engine.money import current_report
from peritus.web.evidence import performance,lifecycle,contribution_sensitivity
from peritus.web.workspace import account, percent, strategies, strategy_rows
from peritus.web.research_progress import describe_program, diagnostics, local_time, progress as research_progress, run_dates
from peritus.settings import Settings, get_settings
from peritus.research.policy import load_policy
from peritus.web.auth import (
    COOKIE, LOGIN_COOKIE, allow_login, digest, fingerprint, login_token,
    resolve_session, login_token_error, valid_login_token, valid_password,
)

ROOT = Path(__file__).parent
templates = Jinja2Templates(directory=ROOT / "templates")
templates.env.filters["drawdown_percent"] = percent


async def small_form(request: Request) -> dict[str, str]:
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
        raise HTTPException(415, "Expected an HTML form")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 8192:
            raise HTTPException(413, "Request too large")
    try:
        pairs = parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=8)
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(400, "Invalid form") from None
    if len(dict(pairs)) != len(pairs):
        raise HTTPException(400, "Duplicate form fields")
    return dict(pairs)


async def snapshot(pool,config=None,identities=None,*,include_counts=True) -> dict:
    async with pool.connection() as conn:
        control = await (await conn.execute('''SELECT singleton,research_running,execution_mode,authorized_capital,
            updated_at,research_engineering_hash,research_revision FROM control WHERE singleton''')).fetchone()
        execution=(await (await conn.execute('SELECT execution_dashboard_status() AS value')).fetchone())['value']
        history=(await (await conn.execute('SELECT execution_dashboard_history() AS value')).fetchone())['value']
        if identities is None:
            from peritus.operations.research_control import identities as runtime_identities
            identities=await asyncio.to_thread(runtime_identities,Path(config).parent if config else ROOT.parents[2])
        research_control=await (await conn.execute('SELECT research_operator_state(%s,%s) AS value',identities)).fetchone()
        research_control=research_control['value']
        search_quota=(await (await conn.execute('SELECT research_search_quota() AS value')).fetchone())['value']
        round_status=(await (await conn.execute('SELECT research_round_status() AS value')).fetchone())['value']
        program_status=(await (await conn.execute('SELECT research_program_status() AS value')).fetchone())['value']
        program_status=describe_program(program_status)
        discovery_status=(await (await conn.execute('SELECT research_discovery_status(%s,%s) AS value',identities)).fetchone())['value']
        from peritus.research.search_contract import load as search_contract
        contract=search_contract(config or Path(__file__).resolve().parents[3]/'config')
        search_status={'quota':search_quota,'charge_contract_reviewed':contract.reviewed,
            'dispatch_allowed':contract.dispatch_allowed,'max_depth':contract.max_depth if contract.count_limited else None,
            'billing_policy':'operator_request_quota' if contract.count_limited else 'verified_usd_ceiling',
            'cost_currency':'CNY' if contract.count_limited else 'USD',
            'blockers':[] if contract.dispatch_allowed else ['unifuncs_total_charge_contract_and_currency_review_required'],
            'provider_calls_authorized':False,'scope':'research_status_only'}
        published=(await (await conn.execute('SELECT research_published_status() AS value')).fetchone())['value']
        services = await (await conn.execute("SELECT * FROM service_status ORDER BY name")).fetchall()
        issues = await (await conn.execute("SELECT * FROM issue WHERE resolved_at IS NULL ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, first_seen")).fetchall()
        # Only the expanded collection details need full-history counts.
        # Keep a timeout here isolated from current monitor and control data.
        counts = None
        if include_counts:
            try:
                async with conn.transaction():
                    counts = await (await conn.execute('SELECT * FROM capture_health_counts()')).fetchone()
            except QueryCanceled as exc:
                if exc.diag.message_primary != 'canceling statement due to statement timeout':
                    raise
        spend = await (await conn.execute("""SELECT
            coalesce(sum(coalesce(cost_usd,reserved_usd)) FILTER(WHERE created_at>=date_trunc('day',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'),0) AS today_usd,
            coalesce(sum(coalesce(cost_usd,reserved_usd)),0) AS month_usd,
            count(*) FILTER(WHERE cost_usd IS NULL) AS unsettled_requests
            FROM llm_request WHERE created_at>=date_trunc('month',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'""")).fetchone()
        runs=await (await conn.execute('''SELECT r.id,r.kind,r.state,r.outcome,r.search_family,r.config_hash,r.source_hash,r.dataset_hash,
            r.created_at,r.finished_at,r.error_type,b.program_id FROM research_run r LEFT JOIN research_batch b ON b.id=r.batch_id
            ORDER BY r.created_at DESC LIMIT 10''')).fetchall()
        work=(await (await conn.execute('SELECT research_work_diagnostics(%s,%s,%s,%s) AS value',
            (identities[0],program_status['program_id'] if program_status else None,
             round_status.get('starts_at'),round_status.get('development_end')))).fetchone())['value']
        variants=await strategy_rows(conn,history.get('active_release'))
        progress_facts=await (await conn.execute('''SELECT
            (SELECT count(*) FROM strategy_variant) AS registered_configurations,
            (SELECT max(finished_at) FROM research_run WHERE state='completed'
             AND kind IN ('portfolio_replay','replay_study')) AS last_completed_at,
            (SELECT max(finished_at) FROM research_run WHERE state='completed' AND kind='factor_screen'
             AND config->>'cost_model'='independent_native_round_trips_v1') AS last_edge_screen_at''')).fetchone()
        round_jobs=(await (await conn.execute('''SELECT research_strategy_jobs(ARRAY(
            SELECT t.variant_id FROM strategy_trial t JOIN research_batch b ON b.id=t.batch_id
            WHERE b.starts_at=%s AND b.development_end=%s AND b.program_id IS NOT DISTINCT FROM %s)) AS value''',
            (round_status.get('starts_at'),round_status.get('development_end'),round_status.get('program_id')))).fetchone())['value']
        ids=list(dict.fromkeys(v['latest_run'] for v in variants if v.get('latest_run')))
        published['learning']=(await (await conn.execute('SELECT research_learning_read(%s::uuid[]) AS value',(ids,))).fetchone())['value']
        from peritus.research.learning import agenda as research_agenda
        reviewed=json.loads(((config or Path(__file__).resolve().parents[3]/'config')/'research/feature_review.json').read_text())
        plan_facts=(await (await conn.execute('SELECT research_learning_recent() AS value')).fetchone())['value']
        ideas=await (await conn.execute('SELECT id,title,mechanism_key,feature_family,universe,mechanism,created_at FROM alpha_idea ORDER BY created_at DESC LIMIT 20')).fetchall()
        batches=await (await conn.execute('''SELECT b.id,b.starts_at,b.development_end,b.calendar_version,b.scope,b.program_id,
            CASE WHEN b.calendar_version='fixed_v1' THEN b.validation_end ELSE validation.ends_at END AS validation_end,
            CASE WHEN b.calendar_version='fixed_v1' THEN b.development_end ELSE validation.begins_at END AS validation_begins_at,
            CASE WHEN b.calendar_version='fixed_v1' THEN b.holdout_end ELSE finalist.ends_at END AS holdout_end,
            finalist.begins_at AS holdout_begins_at,validation.committed_at AS validation_frozen_at
            FROM research_batch b LEFT JOIN validation_commitment validation ON validation.batch_id=b.id
            LEFT JOIN finalist_commitment finalist ON finalist.batch_id=b.id ORDER BY b.created_at DESC LIMIT 5''')).fetchall()
        finalists=await (await conn.execute('''SELECT c.id,c.batch_id,c.variant_id,c.source_run_id,c.config_hash,c.stage,
            c.source_hash,c.begins_at,c.ends_at,c.committed_at,d.disclosed_at AS abandoned_at,
            EXISTS(SELECT FROM evaluation_release p WHERE p.batch_id=c.batch_id AND p.stage=c.stage) AS released
            FROM (SELECT f.*,'holdout' AS stage FROM finalist_commitment f UNION ALL
                  SELECT v.*,'validation' AS stage FROM validation_commitment v) c
            LEFT JOIN research_disclosure d ON (d.commitment_id=c.id OR d.validation_id=c.id)
                AND d.kind IN ('abandoned_finalist','abandoned_validation')
            WHERE c.batch_id=ANY(%s)
            ORDER BY c.committed_at DESC LIMIT 10''',([b['id'] for b in batches],))).fetchall()
        evaluations=await (await conn.execute('''SELECT p.run_id,p.batch_id,p.variant_id,p.stage,p.source_hash,p.config_hash,
            p.outcome,p.published_at,(SELECT count(*) FROM evaluation_artifact a WHERE a.run_id=p.run_id) AS artifacts
            FROM evaluation_release p ORDER BY p.published_at DESC LIMIT 10''')).fetchall()
        review=await (await conn.execute('SELECT week_start,policy_hash,created_at FROM strategy_review ORDER BY week_start DESC LIMIT 1')).fetchone()
        activity=await (await conn.execute('SELECT importance,service,message,created_at FROM activity_log ORDER BY id DESC LIMIT 10')).fetchall()
    for run in runs:
        original=next((r for r in published['records']['development'] if r['id']==str(run['id'])),None)
        run['summary']=current_report(original['summary']) if original else {}
        run['summary_available']=original is not None
        run['dates_display']=run_dates(run)
    for item in finalists:
        session=next((s for s in published['sessions'] if s['finalist_id']==str(item['id'])),None)
        item['armed_at']=session['armed_at'] if session else None
    now = datetime.now(timezone.utc)
    for item in discovery_status['recent']:
        item['created_display']=local_time(item['created_at'])
    for service in services:
        age = (now-service["updated_at"]).total_seconds()
        service["stale"] = (service["name"] in ("collector","chain_verifier") and age > 90) or (service["name"]=='snapshot_collector' and age>150) or (service["name"]=='discovery_reconciliation' and age>1200) or (service["name"] == "backup" and age > 129600)
        if service['name'] in ('collection_integrity','collection_monitor'):
            service['stale']=age<0 or age>(300 if service['name']=='collection_integrity' else 150)
    integrity=next((s for s in services if s['name']=='collection_integrity'),None)
    data_readiness={'state':'unavailable','stale':True,'accepted_dates':[],'development_dates':[],
        'days':[],'development_data_ready':False,'research_enabled':False,'trading_authorized':False}
    if integrity:
        data_readiness.update(integrity['details'],state=integrity['state'],stale=integrity['stale'])
        if integrity['stale'] or integrity['state']!='ready':
            data_readiness['development_data_ready']=False
    data_readiness['research_enabled']=research_control['enabled']
    # The same source-bound, chronological readiness check governs the button,
    # graph and stage display. A stale/malformed stored ready flag is not enough.
    if 'fourteen_audited_days_unavailable' in research_control['blockers']:
        data_readiness['development_data_ready']=False
    research_plan=research_agenda({'data':data_readiness},round_status,plan_facts,reviewed['primitives'])
    stages=lifecycle(batches,finalists,published,data_readiness,research_control['enabled'],now)
    progress=research_progress(data_readiness,research_control,round_status,progress_facts,round_jobs,
        next((s for s in services if s['name']=='research_job'),None),now,program_status=program_status,services=services,issues=issues)
    if stages[0]['state'] in ('development','development_ready','waiting_for_data'):
        stages[0].update(state=progress['state'],reason=progress['reason'])
    return {"control": control, 'execution':execution,"services": services, "issues": issues, "counts": counts,
            'data_readiness':data_readiness,'research_control':research_control,'research_search':search_status,
            'research_round':round_status,'research_program':program_status,'research_discovery':discovery_status,'research_plan':research_plan,'research_progress':progress,'research_diagnostics':diagnostics(work,services,now),'published':published,'lifecycle':stages,
            "spend":spend,'research_runs':runs,'evaluations':evaluations,'strategy_library':{'ideas':ideas,'variants':variants,'batches':batches,
                'finalists':finalists,'latest_review':review,'qualified':published['qualified'],'qualification_scope':'original_assessments_only','scope':'research_only','policy':load_policy(config).model_dump()},
            'activity':activity,"as_of": now.isoformat(), "phase": stages[0]['state'],
            "pnl":performance(published,execution),
            'workspace':{'account':account(execution,history),
                         'strategy_total':progress_facts['registered_configurations'],
                         'strategies':strategies(variants,published,execution,history.get('active_release'))}}


def create_app(settings: Settings | None = None, pool=None) -> FastAPI:
    settings = settings or get_settings()
    pool = pool or make_pool(settings.database_dsn)

    @asynccontextmanager
    async def lifespan(app):
        await pool.open()
        await pool.wait(timeout=5)
        app.state.auth_limit = asyncio.Semaphore(2)
        from peritus.operations.research_control import identities
        app.state.research_identities=await asyncio.to_thread(identities,settings.config_file.parent.parent)
        from peritus.execution.activation import engineering_identity
        app.state.execution_identity=await asyncio.to_thread(engineering_identity,settings.config_file.parent.parent)
        yield
        await pool.close()

    app = FastAPI(title="Peritus", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.pool = pool
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[settings.dashboard_hostname, "localhost", "127.0.0.1"])
    app.add_middleware(GZipMiddleware,minimum_size=1024,compresslevel=4)

    @app.middleware("http")
    async def access(request: Request, call_next):
        public = request.url.path == "/login" or request.url.path == "/healthz" or request.url.path.startswith("/static/")
        # Loopback-only raw app; forwarded scheme is supplied by our local Caddy proxy.
        if settings.secure_cookies and request.url.scheme != "https" and request.url.path != "/healthz":
            return HTMLResponse("HTTPS is required.", status_code=400)
        try:
            if not public:
                if not await resolve_session(request):
                    if request.url.path.startswith("/api/"):
                        return JSONResponse({"error": "authentication_required"}, status_code=401)
                    return RedirectResponse("/login", status_code=303)
            response = await call_next(request)
        except (DatabaseError, PoolTimeout):
            response = HTMLResponse("Peritus database is unavailable. No trading is enabled.", status_code=503)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        return response

    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

    @app.get("/healthz")
    async def health():
        async with pool.connection() as conn:
            await conn.execute("SELECT 1")
        return {"status": "ok", "trading": "disabled"}

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        if not settings.login_ready:
            return HTMLResponse("Owner login is not configured. Public access is disabled.", status_code=503)
        token = request.cookies.get(LOGIN_COOKIE, "")
        fresh_token = not valid_login_token(settings, token, token)
        if fresh_token:
            token = login_token(settings)
        response = templates.TemplateResponse(request, "login.html", {"csrf": token, "error": None})
        if fresh_token:
            response.set_cookie(LOGIN_COOKIE, token, secure=settings.secure_cookies, httponly=True,
                                samesite="strict", max_age=600, path="/login")
        return response

    @app.post("/login")
    async def login(request: Request):
        if not settings.login_ready:
            return HTMLResponse("Owner login is not configured.", status_code=503)
        form = await small_form(request)
        csrf = str(form.get("csrf", ""))
        token_error = login_token_error(settings, request.cookies.get(LOGIN_COOKIE, ""), csrf)
        if token_error:
            reference = str(uuid4())
            logging.getLogger(__name__).warning("Login form rejected: %s reference=%s", token_error, reference)
            explanation = {
                "cookie_missing": "The browser did not return the sign-in cookie.",
                "form_token_missing": "The submitted form did not include its sign-in token.",
                "token_mismatch": "The form and sign-in cookie do not match. Another login page may have replaced the cookie.",
                "token_expired": "The sign-in form expired after ten minutes.",
                "clock_mismatch": "The server clock moved behind the time the sign-in form was issued.",
                "signature_invalid": "The sign-in token could not be verified by this server.",
                "token_invalid": "The sign-in token was malformed.",
            }[token_error]
            return HTMLResponse(
                '<!doctype html><html lang="en"><meta charset="utf-8"><title>Peritus sign-in</title>'
                '<h1>Invalid form token</h1><p>' + explanation + '</p>'
                '<p><a href="/login">Open a fresh sign-in form</a></p>'
                f'<p>Error code: {token_error}. Reference: {reference}</p></html>', status_code=403)
        client = request.client.host if request.client else "unknown"
        if not await allow_login(pool, settings, client):
            return HTMLResponse("Too many login attempts. Try again in 15 minutes.", status_code=429,
                                headers={"Retry-After": "900"})
        username, password = str(form.get("username", "")), str(form.get("password", ""))
        if len(username) > 128 or len(password) > 1024:
            return HTMLResponse("Invalid credentials.", status_code=401)
        async with app.state.auth_limit:
            valid = await run_in_threadpool(valid_password, settings, username, password)
        if not valid:
            return templates.TemplateResponse(request, "login.html", {"csrf": csrf, "error": "Incorrect username or password."}, status_code=401)
        token = secrets.token_urlsafe(48)
        async with pool.connection() as conn:
            await conn.execute("DELETE FROM dashboard_session WHERE expires_at < now() OR password_fingerprint<>%s", (fingerprint(settings),))
            await conn.execute("""INSERT INTO dashboard_session(token_hash,password_fingerprint,expires_at,execution_token_hash)
                VALUES(%s,%s,now()+(%s * interval '1 second'),%s)""",
                (digest(settings, token), fingerprint(settings), settings.policy["dashboard"]["absolute_seconds"],
                    hashlib.sha256(token.encode()).hexdigest()))
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie(LOGIN_COOKIE, path="/login")
        response.set_cookie(COOKIE, token, secure=settings.secure_cookies, httponly=True,
                            samesite="strict", max_age=settings.policy["dashboard"]["absolute_seconds"], path="/")
        return response

    @app.post("/logout")
    async def logout(request: Request):
        token = request.cookies.get(COOKIE, "")
        form = await small_form(request)
        if not hmac.compare_digest(str(form.get("csrf", "")).encode(), digest(settings, "csrf:"+token).encode()):
            return HTMLResponse("Invalid form token.", status_code=403)
        async with pool.connection() as conn:
            await conn.execute("DELETE FROM dashboard_session WHERE token_hash=%s", (digest(settings, token),))
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(COOKIE, path="/")
        return response

    @app.post('/research-control')
    async def research_control(request:Request):
        form=await small_form(request)
        if set(form)!={'csrf','request_id','action','revision','source_hash','auditor_hash'}:
            raise HTTPException(400,'Invalid research control form')
        origin=request.headers.get('origin')
        if origin is not None and origin!=str(request.base_url).rstrip('/'):
            raise HTTPException(403,'Same-origin control request required')
        token=request.cookies.get(COOKIE,'')
        if not hmac.compare_digest(form['csrf'].encode(),digest(settings,'csrf:'+token).encode()):
            raise HTTPException(403,'Invalid form token')
        try:
            request_id=UUID(form['request_id']);revision=int(form['revision'])
            if str(revision)!=form['revision'] or not 0<=revision<=2**63-2:raise ValueError()
        except ValueError:raise HTTPException(400,'Invalid control identity or revision') from None
        if form['action'] not in ('enable','pause'):raise HTTPException(400,'Unknown research action')
        source,auditor=app.state.research_identities
        if (form['source_hash'],form['auditor_hash'])!=(source,auditor):
            raise HTTPException(409,'Runtime source changed. Reload research controls.')
        from psycopg.errors import RaiseException
        try:
            async with pool.connection() as conn:
                receipt=await (await conn.execute('SELECT research_set_enabled(%s,%s,%s,%s,%s,%s,%s) AS value',
                    (request_id,form['action'],source,auditor,revision,digest(settings,token),fingerprint(settings)))).fetchone()
        except RaiseException:
            raise HTTPException(409,'Research controls changed or the owner session expired. Reload and review readiness.') from None
        if receipt['value'].get('state')=='denied':
            return JSONResponse({'state':'denied','blockers':receipt['value']['blockers'],'trading_authorized':False},status_code=409)
        return RedirectResponse('/research',status_code=303)

    @app.get("/api/status")
    async def status(counts: bool = True):
        return await snapshot(pool,settings.config_file.parent,app.state.research_identities,include_counts=counts)

    @app.get('/api/collection-summary')
    async def collection_summary():
        from peritus.operations.daily import read
        return JSONResponse(await read(pool),headers={'Cache-Control':'no-store'})

    @app.post('/execution-control')
    async def execution_control(request:Request):
        form=await small_form(request)
        if set(form)!={'csrf','command'}:raise HTTPException(400,'Invalid execution form')
        token=request.cookies.get(COOKIE,'')
        if not hmac.compare_digest(form['csrf'].encode(),digest(settings,'csrf:'+token).encode()):
            raise HTTPException(403,'Invalid form token')
        if not settings.execution_dashboard_enabled:
            raise HTTPException(409,'Dashboard execution controls are not provisioned. Root-reviewed commands remain separate.')
        from peritus.operations.execution_control import parse,dashboard_request,execute_dashboard
        from peritus.research.files import canonical
        try:
            command=parse(form['command'].encode())
            data=canonical({'session_token':token,'password_fingerprint':fingerprint(settings),'command':command.model_dump(mode='json')})
            dashboard_request(data)
        except (ValueError,PermissionError):raise HTTPException(400,'Execution command schema or action refused') from None
        if command.engineering_hash!=app.state.execution_identity:
            raise HTTPException(409,'Execution source changed. Reload the exact reviewed controls.')
        try:receipt=await run_in_threadpool(execute_dashboard,data)
        except RuntimeError:
            raise HTTPException(409,'Execution command refused or receipt uncertain. Inspect current evidence and retry the same request identity; do not create a replacement approval.') from None
        return JSONResponse(receipt,headers={'Cache-Control':'no-store'})

    async def page(request: Request, name: str,run_id=None):
        data = await snapshot(pool,settings.config_file.parent,app.state.research_identities,include_counts=name=='overview')
        selected=None
        if run_id:
            async with pool.connection() as conn:
                selected=await (await conn.execute('''SELECT r.*,b.program_id FROM research_run r
                    LEFT JOIN research_batch b ON b.id=r.batch_id WHERE r.id=%s''',(run_id,))).fetchone()
            if selected is None:raise HTTPException(404,'Research run not found')
            selected['summary']=current_report(selected['summary'])
            selected['dates_display']=run_dates(selected)
            selected['sensitivity']=contribution_sensitivity(selected['summary'])
            edge=(selected['summary'].get('screen') or {}).get('edge_diagnostic')
            if edge:
                from peritus.engine.edge import support_failures
                try:selected['screen_failures']=support_failures(edge['roles'],selected['config']['feature'])
                except (KeyError,TypeError):selected['screen_failures']=['component_checks_unavailable']
        return templates.TemplateResponse(request, "dashboard.html", {
            "page": name, "data": data,'run':selected, "control_request_id":str(uuid4()), "csrf": digest(settings, "csrf:"+request.cookies[COOKIE]),
            'execution_request_id':str(uuid4()),'execution_source_hash':app.state.execution_identity,
            'execution_controls_enabled':settings.execution_dashboard_enabled,
        })

    @app.get("/", response_class=HTMLResponse)
    async def overview(request: Request):
        return await page(request, "overview")

    @app.get("/research", response_class=HTMLResponse)
    async def research(request: Request):
        return await page(request, "research")

    @app.get('/research/{run_id}',response_class=HTMLResponse)
    async def research_run(request:Request,run_id:UUID):
        return await page(request,'research',run_id)

    @app.get('/reports/{run_id}/{name}')
    async def report(run_id:UUID,name:str):
        if name not in ('report.json','acceptance.json','manifest.json'):raise HTTPException(404,'Report not found')
        async with pool.connection() as conn:
            row=await (await conn.execute('''SELECT a.relative_path,a.sha256,a.byte_size FROM research_artifact a
                JOIN research_run r ON r.id=a.run_id WHERE r.id=%s AND a.name=%s AND r.state='completed' ''',
                (run_id,name))).fetchone()
        if row is None:raise HTTPException(404,'Report not found')
        def checked_report():
            root=(settings.data_dir/'research/runs').resolve()
            path=(settings.data_dir/row['relative_path']).resolve()
            limit=64*1024**2 if name=='manifest.json' else 16*1024**2
            if not path.is_relative_to(root) or not path.is_file() or row['byte_size']>limit:raise ValueError('Invalid report path/size')
            with path.open('rb') as stream:
                if path.stat().st_size!=row['byte_size'] or hashlib.file_digest(stream,'sha256').hexdigest()!=row['sha256']:
                    raise ValueError('Report integrity failed')
            return path
        try:return FileResponse(await asyncio.to_thread(checked_report),media_type='application/json')
        except (OSError,ValueError):raise HTTPException(503,'Report evidence is unavailable or failed integrity checks') from None

    @app.get("/performance", response_class=HTMLResponse)
    async def performance(request: Request):
        return await page(request, "performance")

    @app.get('/published/{category}/{identity}/report.json')
    async def published_document(category:str,identity:UUID):
        if category not in ('shadow','qualification','release'):raise HTTPException(404,'Published document not found')
        async with pool.connection() as conn:
            row=(await (await conn.execute('SELECT research_published_document(%s,%s) AS value',(category,identity))).fetchone())['value']
        if row is None:raise HTTPException(404,'Published document not found')
        from peritus.research.files import canonical
        body=canonical(row['body'])
        if len(body)>4*1024**2 or hashlib.sha256(body).hexdigest()!=row['sha256']:
            raise HTTPException(503,'Original published document failed integrity checks')
        return Response(body,media_type='application/json',headers={'X-Evidence-SHA256':row['sha256']})

    @app.get('/evaluation-reports/{run_id}/{name}')
    async def evaluation_report(run_id:UUID,name:str):
        if name not in ('report.json','acceptance.json','manifest.json'):raise HTTPException(404,'Report not found')
        async with pool.connection() as conn:
            row=await (await conn.execute('''SELECT a.relative_path,a.sha256,a.byte_size FROM evaluation_artifact a
                JOIN evaluation_release p ON p.run_id=a.run_id WHERE a.run_id=%s AND a.name=%s''',(run_id,name))).fetchone()
        if row is None:raise HTTPException(404,'Published report not available')
        def checked():
            root=(settings.data_dir/'research/evaluations').resolve()
            path=(settings.data_dir/row['relative_path']).resolve()
            limit=64*1024**2 if name=='manifest.json' else 16*1024**2
            if not path.is_relative_to(root) or not path.is_file() or row['byte_size']>limit:raise ValueError('Invalid evaluation report')
            with path.open('rb') as stream:
                if path.stat().st_size!=row['byte_size'] or hashlib.file_digest(stream,'sha256').hexdigest()!=row['sha256']:raise ValueError('Report integrity failed')
            return path
        try:return FileResponse(await asyncio.to_thread(checked),media_type='application/json')
        except (OSError,ValueError):raise HTTPException(503,'Published evaluation evidence failed integrity checks') from None

    return app
