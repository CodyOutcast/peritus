# Tiro

An intern quant that runs a fund.

This repository implements an OpenClaw-powered MT5 strategy research and monitoring agent.

Current implementation status:

- Architecture and the current orchestration contract are in `agent_framework.md`.
- Provider-free configuration examples are in `config/`.
- Local production path config is in ignored files such as `config/environment.json` and `openclaw/config.json`; keep the matching `.example.json` files as the repo templates.
- Editable strategy/research/monitoring rules are in `config/*.md`.
- Strategy idea boundaries are in `config/strategy_idea_rules.md`.
- Evaluation pipeline rules are in `config/evaluation_pipeline_rules.md`.
- Default broker assumptions are in `config/mt5/broker_profile.example.json`.
- MQL5 coding style is in `config/mql5_strategy_style.md`.
- Parameter tuning rules are in `config/parameter_tuning_rules.md`.
- MQL5 strategy template is in `templates/mql5/tiro_strategy_template.mq5`.
- The MCP tool server is in `openclaw/plugins/tiro-tools/`.
- Initial PostgreSQL schema is in `db/migrations/`.
- Idempotent PostgreSQL migration runner is in `db/migrate.mjs`.
- Original idea hypotheses read current research-plan `thesis` and legacy `hypothesis` keys; idea-table summaries remain stable while selected asset results retain their implementation summaries. `npm run strategy-descriptions:repair` previews verified legacy repairs in a rolled-back transaction; add `-- --apply` to apply migration 020 and synchronize generated single-strategy metadata. Previous descriptions remain in workflow history. API field names and trading artifacts are unchanged.
- Performance-gallery and insight `summary` values use the short `rule_summary` when present, with `logic_summary` as a fallback. The full `logic_summary` remains available separately. This prevents Summary and Logic from repeating the same long paragraph when a distinct rule description exists; the idea-table summary remains the preserved original hypothesis.
- DB network diagnosis helper is in `db/diagnose_network.mjs`.
- MCP integration smokes are in `tests/integration/`.
- Provider-backed tools now cover COS artifact upload, UniFuncs web search, Workers AI embeddings, Vectorize memory upsert/query/search, and PostgreSQL persistence for strategies, variants, artifacts, reports, runs, metrics, trades, research sources, events, and lessons.

Run the local MCP server after installing dependencies:

```bash
npm install
npm run check:config
npm run mcp:tiro
```

Run the operational backtest pipeline from a JSON spec:

```bash
npm run workflow:backtest -- --spec config/backtest_pipeline.example.json --dry-run
npm run workflow:backtest -- --spec config/backtest_pipeline.example.json
```

The dry run validates and prints the normalized spec without launching MT5. The real run validates rules, compiles the supplied source, generates the tester `.ini`, launches MT5, records workflow events, and prints the current provider budget status. Normal backtests parse the native report and build a trait sheet; optimization specs parse optimization rows and Pareto candidates. Set `store_canonical_source: true` only when the parsed backtest has core metrics and the source should become a canonical `.mq5` artifact.

Useful production checks:

```bash
npm run smoke:mcp
npm run smoke:budget
npm run smoke:providers
npm run smoke:memory
npm run smoke:research
npm run smoke:db-persistence
npm run smoke:report-parser
npm run smoke:optimization-parser
npm run smoke:trait-sheet
npm run smoke:review-monitor
npm run smoke:mt5:compile
npm run probe:mt5:report
npm run smoke:mt5:run
npm run db:diagnose
npm run db:migrate
npm run smoke:cleanup
```

On Windows, install or repair the OpenClaw gateway's resilient scheduled task with:

```bash
npm run gateway:install-task
```

The installer preserves OpenClaw's generated gateway command behind a detached,
port-aware singleton launcher, starts it immediately, adds startup/logon plus
one-minute watchdog triggers, enables one-minute restart recovery, and turns on
Task Scheduler operational history for future failure diagnosis.

Report outputs are available through several paths:

- `report.parse_backtest_xml` writes metrics, trades, equity curve, and manifest JSON under `local_work/parsed_reports/<run_id>/`, can upload them to COS, and persists run/metric/trade/artifact rows when strategy and variant ids are known.
- Raw MT5 XML reports stay as temporary local run files except for final full-window runs that pass every automated check; those accepted XML reports are stored in COS as `mt5_reports/<run_id>/raw_report.xml` with a PostgreSQL artifact row.
- `report.parse_optimization` writes optimization rows and ranked candidates under `local_work/optimization_reports/<run_id>/`, can upload them to COS, and persists `optimization_result` rows when strategy and variant ids are known.
- `report.build_trait_sheet` writes `local_work/trait_sheets/<run_id>/trait_sheet.json`, can upload it to COS, and persists a `trait_sheet` row when the run and strategy exist.
- `review_bundle.build` writes source, summary, and manifest files under `local_work/review_bundles/`, uploads them to COS, and records artifact/workflow rows.
- `monitor.substitution_report` writes weekly report and manifest files under `local_work/weekly_refresh/<refresh_id>/`, uploads them to COS, and records artifact/workflow/recommendation rows.

Newly authored research uses initial `StopLossPercent` defaults of 5% for BTCUSD, 2% for US500/US30/USTEC, and 1% for FX/XAUUSD. Account-risk sizing is unchanged. Each new hypothesis freezes its permitted assets' stop defaults in its manifest; broad tests record the actual asset-specific inputs, and later stages retain those measured settings. Existing research and refinement sources keep their recorded parameters. Verify with `npm run smoke:asset-stop-defaults`.

Final re-optimization checks filter-evaluation readiness before any model or MT5 work. Legacy manifests are recovered in the final candidate only, using the existing diagnostic toggle or narrowly restoring its wiring before normal source verification; frozen research sources and forward evidence remain intact. Unrecoverable prerequisites block repeat work until their source, metadata or setting changes. Exploitation also pauses a specific asset/timeframe/family for 24 hours when its latest five distinct alpha hypotheses all fail forward testing. Sibling variants count once, technical failures do not count, and coverage and mechanism discovery continue. A fresh forward success clears the pause; if every exploitation cell is cooling, that slot performs mechanism discovery. Verify these policies with `npm run smoke:final-filter-readiness` and `npm run smoke:forward-failure-rotation`.

Running-agent control is file-backed under `local_work/control/`:

- `system.control_status` reads `running`, `paused`, or `off` state and operator inbox counts.
- `system.control_update` can turn the autonomous loop on, pause it after the current task, continue a paused loop, or turn it off.
- `operator.submit_strategy_idea` stores new strategy ideas under `local_work/operator_inbox/strategy_ideas/`.
- Manual-idea `tested` responses require completed backtest evidence; source/provider failures are recorded as `failed` with their error code and stage. `tested` describes evaluation completion, while `strategy_status` describes its research decision (including `rejected`).
- New manual and autonomous ideas carry bounded research plans in existing variant parameter metadata. Independent initial tests continue after a weak first result; `research_plan` in the inbox/response reports remaining coverage separately from strategy lifecycle. Existing-queue continuation reuses the frozen verified source, skips completed cells and bounds technical retries. Legacy candidates retain their prior scope behavior.
- Selected strategy results are independent per asset, with the strongest eligible tested timeframe chosen within that asset. Review/activity no longer blocks sibling assets. Verified common source is frozen per variant; final sources, parameters, reports, monitoring, correlations and portfolio memberships retain exact condition/source identities. See the [operator dashboard contract](OPERATOR_DASHBOARD_API_CONTRACT.md).
- Cross-asset research preserves the actual tested condition defaults throughout optimization, forward/final testing and refinement. A weak target with a promising same-variant peer on another permitted asset may receive one parameter-only adaptation per strategy through the existing refinement lane. It preserves entry/exit rules, filters and risk sizing, retains baseline evidence, and reruns the normal gates. Active/review portfolio strategies are not rewritten by this research lane; material rule changes require a linked new hypothesis.
- Relevant research summaries receive up to two of the existing eight memory-guidance slots. Planned override names are checked against declared thesis inputs before source generation, with actual declarations/types still checked afterward. Incomplete refinement drafts retain the full parent for their existing bounded retry; complete drafts retain inherited filter-contract checks. Known zero-trade observations remain recorded without technical reruns or relaxed profitability gates.
- `node scripts/recover_unevaluated_operator_ideas.mjs` audits historical manual submissions against PostgreSQL. With selection paused, `--apply` backs up and corrects false-success records, then queues one recovery per technically failed idea that has no persisted strategy or run. Historical workflow events are preserved and linked to appended corrections.
- `operator.submit_correction` stores corrections under `local_work/operator_inbox/corrections/` and can explicitly append a correction to an allowlisted `config/*.md` rule file.
- `system.resource_status` reports RAM, disk, local-work storage, and relevant MT5/Node process health.
- `system.cleanup_runtime_processes` defaults to dry-run and only targets old `tiro-tools/server.mjs` child processes owned by the OpenClaw gateway.
- `system.cleanup_local_work` defaults to dry-run, targets only temporary local-work directories and generated operator summaries, and uses a 1-day retention default.
- `system.cleanup_database_history` defaults to dry-run and a 7-day retention window. It deletes only expired detailed trade rows and stale correlations for strategies outside the portfolio lifecycle; run manifests, metrics, traits, lessons, and workflow evidence remain durable.
- Run `npm run db:cleanup-history` to inspect candidates or `npm run db:cleanup-history -- --apply` to execute one bounded cleanup batch.
- `system.cleanup_vscode_server` defaults to dry-run and removes only stale VS Code Server/extension/cache/launcher versions, retaining the newest two and protecting active paths.
- `mt5.cleanup_terminal_profile` defaults to dry-run and 12-hour retention. Autonomous cleanup switches to a 2-hour window at or below 20% free disk. At the research disk guard (10% by default), only disposable tester cache/agent files use a 15-minute window and scan cadence. Cleanup never touches `Tester/Bases` and refuses destructive cleanup while MT5 is active.
- `mt5.cleanup_terminal_profile` defaults to dry-run and prunes old MT5-native report copies, tester logs, tester cache, tester agent temp files, and copied `TiroTemp` experts inside the selected portable profile; it does not touch `Tester/Bases` history.

The optional backend management API exposes the same operator surfaces for a separate frontend VPS:

```bash
npm run management:api
npm run smoke:management-api
```

By default it binds only to `127.0.0.1:18888`, requires a bearer token for every `/api/*` route, and auto-generates the token at `local_work/control/management_api_token.txt` when `TIRO_MANAGEMENT_TOKEN` is not set. Keep it private and connect the frontend VPS through a reverse SSH tunnel, WireGuard/Tailscale, or another private transport.

The public website API is a separate process backed by an automatically
refreshed, sanitized runtime projection; it must never be replaced with a
management-API proxy:

```bash
npm run website:api
npm run smoke:website-api
npm run smoke:website-projection
npm run smoke:website-publication-source
npm run website:api:install-task
npm run website:projection:install-task
```

It binds to `127.0.0.1:18889` by default and implements the seven versioned
`/api/website/v2` routes (plus active-snapshot-aware v1 rollback compatibility) in `WEBSITE_API_CONTRACT.md`. The Windows installer
creates a dedicated token-free service environment under `local_work/control/`.
Public GETs read only one checksum-validated active runtime version under
`website_publications/`; no operational database, logs, queues, source artifacts,
or management route handlers are imported. A private scheduled builder reads
versioned canonical strategy/portfolio evidence directly from PostgreSQL,
allocates stable opaque public strategy identities, applies optional public overrides and the complete
eligibility rule, strips all rule/logic/implementation text, calculates delayed
aggregate footprint metrics (including the owner-approved exact strategies-tested count),
builds the aggregate annualized-Sharpe histogram from frozen monthly evidence while keeping Robust Factor private,
projects the stored operator-compatible PF(3m)/PF(12m) EdgeFactor state without
triggering management backfills,
and atomically activates a validated projection when its public content changes.
Installing the scheduled task pre-authorizes the stable
`tiro-website-scheduled-publisher` identity for that narrow publication action;
a failed build, validation, or activation keeps the last known good publication
active. The scheduled publisher runs every 12 hours to match the frontend
cache/revalidation cadence. Draft-only builds, explicitly approved manual
publication, and rollback remain available between scheduled runs.
Production HTTPS configuration lives in `config/website_dns_https/`; installation
and status commands use the `website:dns-https:*` scripts in `package.json`.
Response schemas remain in `WEBSITE_API_CONTRACT.md`.

Dashboard summary endpoint:

- Agent control: `GET /api/control`, `POST /api/control`, valid transitions, and status pairing are implemented in `services/management_api/server.mjs`; control modes are described in `services/autonomous_loop/README.md`.
- Portfolio rebalance backend contract: `OPERATOR_DASHBOARD_API_CONTRACT.md` documents the asynchronous compile-before-activate lifecycle, exact strategy change set, status polling, and dashboard read-model fields.
- Portfolio rebalance API and UI requirements: `OPERATOR_DASHBOARD_API_CONTRACT.md` defines membership, evidence, diff, polling, completion, failure behavior, and independent asset results.
- `GET /api/agent/work-summary` returns a 12-hour-cadence intern-style update over the last 24 hours by default. The response includes `headline`, `summary`, structured `progress`, `operational_health`, recent strategy-development work, UniFuncs research usage, grouped problems/errors, what the agent tried, resolution status, and whether human intervention is recommended. Resource-guard blocks are quantified in the headline and narrative so a sustained throughput loss cannot be hidden behind otherwise healthy completed-work counts.
- Model reliability is split into call-level and outcome-level counters: `progress.model_call_failures`, `model_calls_completed`, `model_call_attempts`, `model_call_failure_rate_pct`, `model_retry_recoveries`, and `terminal_model_failures`. The legacy `model_failures` field remains for compatibility; it is not the number of failed autonomous work items.
- `operational_health` also reports storage failures, unresolved condition IDs, refinement failure rate and recorded minutes lost to failed refinements. Recurring storage/refinement failures degrade throughput status even while the worker is running. Alerts survive worker restarts; only exact-condition storage success or five consecutive completed refinements confirms the corresponding recovery. Basic `system.health_audit` exposes the same research-health evidence.
- Query options are `window_hours` (default `24`), `cadence_hours` (default `12`), `limit`, `period_end`, and `refresh=true` to bypass the current slot cache.
- UniFuncs usage is exposed in `progress.unifuncs_provider_attempts`, `progress.unifuncs_provider_calls`, success/failure counters, per-depth attempt/call counters, and the detailed `research` block. Attempts include provider errors and timeouts because they may still consume provider allowance; calls are successful results. These counters use `local_work/budget/provider_usage/YYYYMMDD.jsonl` as the actual-call ledger; do not infer deep provider usage from the MCP wrapper name `research.web_search`. Historical shallow rows, if a selected window crosses an older policy period, are isolated under `progress.legacy_unifuncs_web_search_calls`.
- Frontend contract details are enforced by the management API response shape in `services/management_api/server.mjs`.

`smoke:mt5:run` launches the portable MT5 profile and verifies the full backtest/report contract, including native report detection, parsing, and trait-sheet generation. On this Windows CVM, SSH/session-0 terminal launches can run the backtest but do not reliably create native report files because MT5 cannot create its desktop document frames. Temporary compilations therefore include a tester-evidence harness that exports authoritative `TesterStatistics` and deal history from `OnTester`. The production terminal profile first uses `launch_mode: "scheduled_interactive"`; before launch, the backend reconnects a disconnected Administrator session to the server console and verifies that it became active. If the tester finishes and writes fresh native or tester evidence but the terminal remains open, both scheduled-interactive and direct launchers allow a 15-second settle window and then close that terminal successfully instead of waiting for the full run timeout. For ordinary backtests, an unavailable or failed interactive launch can fall back to one instrumented session-0 test with a fresh bounded runtime allowance. Optimization is deliberately excluded from every session-0 and missing-report rerun: the autonomous loop owns one retry, limiting optimization to exactly two MT5 launches before it fails closed or enters the final-stage cooldown. Once an interactive launch has been observed, a failed Windows process query is treated as unknown rather than absence, and three successful empty probes are required before the task is declared stalled. Before automated launch, an oversized `MQL5/Profiles/Charts/Default` desktop is moved once to `Default.tiro-backup` and replaced with an empty profile so MT5 does not exhaust its chart limit or memory while testing. Native GUI reports remain preferred, while complete tester evidence is converted into the same parser contract when the GUI exporter is unavailable. `mt5.run_test` takes a per-terminal-profile lock under `local_work/control/mt5_locks/`, so parallel callers wait instead of colliding on the same portable terminal. Every run force-cleans terminal, tester, and editor processes belonging to its dedicated profile before releasing that lock. A completed run must produce either a fresh native report or complete tester evidence; incomplete output fails the run.

Optimization runs use the existing MT5 path: call `mt5.generate_ini` with `optimization: true`, call `mt5.run_test` with `run_type: "optimization"`, then call `report.parse_optimization`.

`db:diagnose` now confirms this CVM can reach PostgreSQL on the matched VPC private address. `db:migrate` applies the idempotent schema and seeds, and `smoke:db-persistence` verifies strategy/source/report/run/metric/trade/artifact rows through the MCP path.

Runtime monitoring logs are written under `local_work/logs/`:

- `agent_steps/YYYYMMDD.jsonl` records tool start/end/error events plus important MT5 launch/report steps.
- `tool_calls/YYYYMMDD.jsonl` records one compact summary per tool call.
- Log inputs are redacted/fingerprinted; raw passwords, tokens, API keys, DSNs, and account/login values are not written.
- Logs older than 3 days are deleted automatically during tool execution and by `system.log_status`.

Budget and cost monitoring is written under `local_work/budget/`:

- `provider_usage/YYYYMMDD.jsonl` records raw usage evidence for UniFuncs, DeepSeek-compatible model routes, and Cloudflare calls. Model rows retain the logical `deepseek` budget bucket while recording the actual `route_provider`, token/cache counts, provider request ID, cost source, pricing source, operation ID, fallback origin and response-header latency. `npm run model-routing:report` groups new operation IDs to report cost and elapsed time including fallback attempts.
- DeepInfra response `usage.estimated_cost` is the preferred per-request cost evidence. If it is absent, the ledger falls back to the configured DeepInfra model rate card. Official DeepSeek responses have no documented dollar-cost field, so their cache-hit, cache-miss, and output token counts are priced with the configured peak/off-peak rate card.
- `system.budget_status` separates provider-reported and rate-card costs from `unknown_cost_events` and conservative `unknown_cost_reserved_usd` after interrupted model requests. Historical failed model allowance estimates are treated as reservations in summaries without rewriting their ledger rows. Explicit hard caps still include those reservations. Official pricing respects weekends and the verified Chinese holiday calendar; update `TIRO_DEEPSEEK_OFF_PEAK_HOLIDAY_RANGES` when later calendars are published.
- `npm run budget:reconcile -- --period=YYYY-MM` reads DeepInfra's account-level billing API, converts its billing cents to USD, and writes a redacted comparison to `provider_billing/deepinfra-YYYY-MM.json`. Add `--exact-requests` to try batching ledger request IDs through DeepInfra's documented `costNanoUsd` endpoint; `--max-request-ids=N` limits a diagnostic run to the newest IDs. If that endpoint is unavailable to the account, the report records the failure and retains response-reported/account-billing evidence. The account total can include OpenClaw and other callers that do not write Tiro ledger rows, so the difference is diagnostic rather than an automatic ledger correction.
- Cloudflare has application-level hard caps on estimated billable spend after included Workers-plan usage: `TIRO_BUDGET_CLOUDFLARE_DAILY_USD` defaults to `10`, `TIRO_BUDGET_CLOUDFLARE_MONTHLY_USD` defaults to `100`, `TIRO_BUDGET_CLOUDFLARE_DAILY_REQUESTS` defaults to `5000`, and `TIRO_BUDGET_CLOUDFLARE_MONTHLY_REQUESTS` defaults to `100000`. `TIRO_CLOUDFLARE_WORKERS_PLAN=auto|free|paid` defaults to `auto`; it uses the documented Free allowances until successful observed usage proves the account must be Paid. Vectorize counts stored dimensions once per UTC billing month plus one query-vector dimension set per query, and Workers AI applies its daily included Neurons before reporting billable dollars.
- DeepSeek-compatible routes are tracked without default hard caps. Set `TIRO_BUDGET_DEEPSEEK_*` only when an explicit shared cap is desired; the logical provider bucket remains stable when switching among DeepInfra, official DeepSeek, and other compatible routes.
- UniFuncs can be hard-capped with `TIRO_BUDGET_UNIFUNCS_DAILY_USD` and `TIRO_BUDGET_UNIFUNCS_DAILY_REQUESTS`; failed provider attempts count because they may still be billable. Reference estimates are configurable with `TIRO_COST_UNIFUNCS_*_USD_PER_REQUEST`.
- `research.web_search` routes `web_search` to UniFuncs realtime search, `deep_search` through the asynchronous Deep Search task API (`s3-pro`), and explicit `deep_research` requests to the legacy Deep Research route. Automatic Deep Research is disabled by default with `TIRO_AUTONOMOUS_DEEP_RESEARCH_ENABLED=false` until that route is operationally reliable.
- `research.web_search` reuses exact cached research sources from PostgreSQL for 7 days by default, unless `force_refresh` is true. Cache reuse is depth-aware, so a deep request only reuses rows with the same `source_category`. Use `research.local_lookup` first for simple/repeated questions.
- Expensive UniFuncs depths (`deep_search`, `deep_research`) require a short cost justification before the tool proceeds, so small easy lookups do not quietly become paid deep research.
- Provider prices change. Provider-reported DeepInfra costs are retained as actual evidence; rate-card fallbacks can be tuned with `TIRO_COST_*` env vars to match current account pricing.

Smoke cleanup:

- `npm run smoke:cleanup` removes marker-based smoke rows from PostgreSQL, smoke local-work directories, smoke budget-ledger entries, and smoke COS artifacts discovered from DB artifact rows.
- DB-writing smoke tests call the same cleanup helper in `finally`, so future smoke runs still validate persistence without leaving frontend-visible sample strategies behind.
