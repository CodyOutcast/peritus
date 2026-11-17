# Tiro MCP Tools

This MCP server exposes local and provider-backed tools for the Tiro agent.

The implementation keeps local artifacts under `local_work/` while also supporting production providers:

- It writes `.mq5` source and metadata to `local_work/`.
- It validates strategy source against the current authoring rules.
- It generates MT5 `.ini` files from internal test specs.
- It records local status updates and review reports.
- It persists strategy, run, report, artifact, research, and memory records in PostgreSQL.
- It uploads durable artifacts to Tencent COS.
- It uses UniFuncs for research search and Cloudflare Workers AI / Vectorize for semantic memory.
- It records provider usage under `local_work/budget/`; DeepSeek-compatible routes and UniFuncs are tracking-only by default, while Cloudflare applies app-level caps to estimated billable spend after Workers-plan Vectorize and Workers AI allowances. DeepInfra model rows prefer response-reported cost and can be reconciled against billing cents with `npm run budget:reconcile -- --period=YYYY-MM`; add `--exact-requests` for batched request-ID `costNanoUsd` verification. Official DeepSeek rows use cache-aware peak/off-peak rate cards because its completion API does not return dollar cost.
- It tracks UniFuncs usage without default caps; UniFuncs research calls should go through `research.local_lookup` or depth-matched cached `research.web_search` reuse before fresh paid research.
- It routes UniFuncs `web_search`, `deep_search`, and `deep_research` to separate provider services so endpoint, budget service, and persisted `source_category` stay aligned.
- It exposes a lightweight control plane through `system.control_status` and `system.control_update`.
- It stores operator strategy ideas and corrections under `local_work/operator_inbox/`.
- It reports RAM, disk, local-work storage, and relevant processes through `system.resource_status`.
- It can dry-run or stop old gateway-owned Tiro MCP child processes through `system.cleanup_runtime_processes`.
- It can dry-run or prune old temporary local-work directories and generated operator summaries through `system.cleanup_local_work`; the default temporary retention is 1 day.
- It can dry-run or prune stale VS Code Server installations through `system.cleanup_vscode_server`, retaining the newest two versions and active paths.
- MT5 profile cleanup defaults to 12-hour retention and never targets `Tester/Bases` broker history.
- It can dry-run or prune old portable MT5 profile reports/logs/cache through `mt5.cleanup_terminal_profile`; the default retention is 12 hours and broker history under `Tester/Bases` is not targeted.

Current strategy validation includes:

- `.mq5` as the only long-term artifact.
- One specific strategy per `.mq5`.
- CTA-style strategy family metadata.
- No grid, martingale, pair-trading, stat-arbitrage, cointegration, or spread strategy family.
- One-sentence strategy rule summary.
- Single-strategy scope and direction policy.
- Parameter manifest for tunable thesis parameters, filter thresholds, fixed standard parameters, and risk/execution inputs.
- `PERIOD_CURRENT` for timeframe logic.
- No hardcoded alternate timeframe constants.
- `TimeTradeServer()` for time rules.
- Threshold-based scheduled time triggers with per-trigger `lastExecution` state, not exact-minute equality checks.
- `IsNewBar()` at the top of `OnTick()` for once-per-bar strategy decisions.
- No tick-driven signal, filter, exit, or trailing logic.
- `RiskPercent` for account-risk sizing and `StopLossPercent` for stop-loss distance.
- `CalculateLotsByRisk()` lot sizing with stop-loss distance as the risk reference.
- Percentage risk notation where `1.0` means 1%.
- No fixed-lot fallback execution.
- Broker-provided MQL5 price/time data only.
- No volume series, external data, machine learning, news, sentiment, or economic-calendar dependency.
- Long and short trade paths by default, with the approved `US500`/`US30`/`USTEC` long-only exception.
- Mirrored long/short rule structure unless the approved index long-only exception applies.
- Stop loss and no take profit.

Standard generated tester profile:

- OHLC modeling mode.
- 10000 initial balance for newly started tests (`10k_v1`); historical 1000-balance evidence remains unchanged.
- 1:100 leverage.

Run locally:

```bash
npm install
npm run mcp:tiro
```

Self-check:

```bash
npm run check:config
npm run smoke:budget
npm run smoke:model-cost-accounting
npm run smoke:provider-billing
npm run smoke:unifuncs-depth
npm run smoke:cleanup
```
