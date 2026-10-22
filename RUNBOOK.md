# Peritus operations

## Collection-first rollout and engineering handoff — 22 October 2026

The current completion contract is [GOAL.md](GOAL.md). Finish and verify the
approved engineering, then stop the engineering goal. During data accumulation,
the target collection-only mode runs capture, archives, backups, lightweight
health monitoring and scheduled integrity checks, with autonomous research/model
work and funded execution disabled. Optional baseline/heavy research jobs wait;
essential data-integrity checks continue. This describes required behavior, not
an assertion that all new controls are already deployed.

Manual research enablement requires 14 usable audited development days and passing
engineering/data checks. Display accepted dates, gaps, provenance, archive state,
resource/quota headroom and blockers; elapsed uptime alone does not qualify data.
Freeze the chosen configuration/source after development analysis and before
seven actual future validation days. Calibration uses 14 development plus seven
actual validation days, excluding any intervening gap; final shadow uses three
future full UTC days after the final freeze. The prepared source now versions
actual future validation dates and excludes the intervening gap from calibration.
Local calendar/worker/recovery evidence is in IMPLEMENTATION.md; deployment and
the whole lifecycle rehearsal remain separate.

The final handoff must distinguish engineering readiness, deployed collection
readiness, research-data readiness and live-trading readiness, and provide exact
deployment/preflight/rollback steps with any outstanding external dependencies.
Local tests alone do not establish unattended operational acceptance. Existing
deployment and funding authorization boundaries remain unchanged.

## Prepared collection-only supervision — 22 October 2026

This slice is local source, not deployed acceptance. A read-only check at 11:57
Shanghai found production on migrations 001–007, with collector/archive/backup and
the optional screen timer enabled; the prepared monitor timer was absent. Only 25
snapshot rounds existed in the preceding hour. Repeated TypeErrors were reproduced
from cached PostgreSQL quiet clocks and corrected locally in `data/activity.py`.
Preserve existing capture and archived evidence; do not reset the collection clock.

The prepared installer applies immutable migrations in order, reapplies narrow
grants and creates root-only `/etc/peritus/monitor.env` for `peritus_check`. It
disables `peritus-screen.timer` and enables collection/archive/backup, bounded daily
retention and `peritus-monitor.timer`. The monitor is independent of dashboard and
Codex activity and deliberately has no PostgreSQL/collector Requires dependency.
Its five-second database wait can fall back to an explicit unavailable heartbeat.
Collection-only retention does not seed strategies or run weekly selection.

Reuse `PERITUS_ALERT_WEBHOOK_URL` and `PERITUS_HEARTBEAT_URL` in the private bootstrap
configuration. Both must be HTTPS receivers accepting JSON POSTs and returning 2xx
without redirects. Only monitor.env receives these URLs; it receives no provider,
storage, model or signing keys. Never print URLs containing receiver tokens.

The incident contract is `peritus_alert_v1`: delivery_id, code, revision, severity,
open/resolved state, bounded summary/action. Deduplicate by delivery_id: a lost
reply retries the same revision after five minutes, including after restore.
Recovery and reopening create new revisions. The monitor attempts at most ten
incidents per run. The heartbeat contract is `peritus_heartbeat_v1`: UTC as_of,
healthy/degraded/unavailable state, failed check codes and bounded aggregate
health/host counters when available. Neither contract carries raw market records,
paths, provider exceptions or financial authority. Any research-data/trading flags
remain false. Heartbeat delivery failure persists a visible degraded incident.

Configure the receiver independently to alarm after three minutes without a ping,
and on degraded/unavailable payloads; a generic webhook that merely accepts JSON
does not supply missing-heartbeat detection. The timer starts 60 seconds after boot
and 60 seconds after the preceding run completes. Verify the external alarm when
the monitor/host cannot send; do not rely on a local process to detect host loss.

Before any authorized rollout, preserve a verified database backup and the exact
root-owned deployed source/dependency/environment/unit set. Review all pending
migrations and permission/preflight changes; the installer is a full upgrade and
restarts collection. Its command is in Development and deployment below; this
document does not authorize executing it. After rollout, verify applied migration
checksums, data-boundary preflight, disabled screen/research/model/funded work,
fresh minute counts plus missing intervals, archives/backups, received alert and
recovery revisions, and an independently observed missing-heartbeat alarm. Record
the interruption as a gap. Missing receivers/receipt proof remain an operator
dependency; local mock transports establish mechanics only.

On upgrade failure, retain new immutable records and raw capture, disable the new
monitor timer if it cannot run, and restore the preserved deployed code/unit set
only after checking compatibility with additive schema changes. Do not downgrade
or edit migration history, overwrite production with a test dump, or remove capture
to obtain a clean restart. Full deployment/rollback rehearsal and the complete
engineering handoff remain pending in IMPLEMENTATION.md.

## Prepared scheduled integrity and actual development dates — 22 October 2026

The reproduced capture TypeError also has a prepared narrow recovery script at
`local_work/execution-proof/apply-quiet-clock-hotfix.sh`. It checks the reviewed
deployed/new activity-module hashes, retains the original for rollback, applies
only that module and restarts the collector. It does not apply this larger
integrity/migration rollout. **Explicit approval for that production write/restart
is pending; do not execute it without the operator's response.** After any approved
application, verify actual fresh rounds, retained archive delivery and recorded
restart gaps; a successful process start alone is insufficient.

After an authorized full rollout, `peritus-integrity.timer` runs the key-free
evaluator's `audit-collection` task independently of Codex or research enablement.
It shares the existing research/retention lock, uses one reviewed native replay
implementation, and publishes stored coverage/readiness only. It never exports
data to research or consumes untouched dates. The unit has no provider credentials
or network access; its native data mounts are read-only. Collection/archives and
position protection retain priority over these bounded checks.

The task admits at most 60 rounds per run and 60 seconds of new work, with a 180-second
unit timeout, 25% CPU and 512 MiB memory. A new timer tick follows 60 seconds after
completion. It checks existing memory/disk floors between rounds. Private immutable
`collection_audit` records bind current source/auditor identity and exact native
manifest/membership to each result. Failed original evidence is retained and may
retry after one hour; newer source metadata requires a fresh audit. A changed
auditor replays valid retained capture rather than restarting its collection clock.
Cache eviction/hydration and archive completion do not alter original identity.
Keep the reviewed deployed source/dependency bundle with every upgrade's recovery
evidence; source hashes are not permission to discard prior audit implementations.

The readiness projection examines the last 28 completed UTC dates. It reports
1440 expected minute rounds per day, actual/audited/passed observations, missing
minutes, archive status, missing USD marks and concrete blockers. Acceptance needs
timely complete native evidence under one capture policy, original verified
archive keys and no overlapping unrecovered gap. Suggested development dates are
14 consecutive compatible accepted days, excluding unconsumed validation/finalist
reservations. They are candidate development dates, not a research enablement or
financial result. Missing USD marks do not invalidate native SOL continuity.

The authenticated overview displays this stored evidence and independent monitor
headroom. Waiting/unavailable/stale projections cannot pass its data-ready flag.
Missing/corrupt original bytes require exact verified hydration using the existing
root-only artifact command; do not query today's chain to replace past observations.
Failed task, native corruption and missing scheduled heartbeats open visible issues.

For an authorized operator check after rollout:

```sh
sudo systemctl start peritus-integrity.service
sudo systemctl show peritus-integrity.service -p Result -p MemoryPeak -p CPUUsageNSec
sudo systemctl status peritus-integrity.timer peritus-monitor.timer
sudo journalctl -u peritus-integrity.service -n 5 --no-pager -o cat
```

Check actual accepted dates, backlog, archive/provenance/coverage blockers and
fresh monitor headroom in the authenticated overview. Verify that optional
baseline/model/research and funded services remain disabled. These commands are
handoff instructions, not current deployment authority. Production receipt,
missing-heartbeat alarm and restore acceptance remain operator-owned; fixture
results cannot supply them. The separate manual enablement/chronological calendar
and full lifecycle rehearsal remain under implementation in GOAL.md.

## Prepared actual validation calendar and calibration — 22 October 2026

New native-SOL batches use the prospective-v2 calendar. Default development jobs
wait for their exact 14-day period and two-minute settling delay; they do not
silently substitute a shorter moving export. The first deliberate research startup
can use the integrity task's accepted 14-day development interval. Neither an
audited date suggestion nor a queued task enables autonomous research by itself.

After passing development and selection checks, the existing `commit-validation`
command freezes the counted candidate/source before seven actual future full UTC
days begin. It returns actual begins_at/ends_at/frozen_at. The deadline is after
the real freeze, including first startup after two weeks or a later manual start.
The older nominal validation_end column is not the authority for new batches.
Existing fixed-v1 commitments/results and disclosed/consumed periods remain
immutable and retain their historical source readers.

Run the private validation coordinator only after its actual seven days close.
Its complete released verdict must be exploratory_only with passing exact-bound
numerical/native coverage before calibration can queue. Insufficient/rejected
or missing evidence waits/retires the candidate; no new configuration is allowed
during its frozen validation phase. A technical retry retains the original source,
assignment and attempt budget. No profitable result or live shadow acceptance is
inferred from a synthetic mechanical test.

A calibration job's two `evidence_windows` are the original 14 development days and
seven actual validation days. Export/disclosure and compact input exclude the
intervening gap. Missing minutes remain missing within those intervals. Features
reset at the second interval; buffered entries stop before each boundary. Cash,
inventory and risk latches persist, and unresolved boundary inventory prevents a
pass. Calibration continues within the same ten counted configurations; it does
not create a new optimization budget. The original private catalog/input/result
survives restart/restore, including publication pending without recomputation.

The final `commit-finalist` requires that completed calibration, freezes its exact
candidate/source and selects three full future UTC days. Native evaluation is
still simulated evidence; quote-shadow and operational qualification remain
separate requirements before any release/activation. Authenticated status and
typed tools project actual freezes/intervals or an explicit awaiting-freeze state.

The required 21-day capture density exceeded the old 8-GiB uncompressed bound. The
prepared streaming allowance is 32 GiB; the 768-MiB memory/600-second worker ceiling,
compressed-file bounds, capture disk floor and three-copy packet admission still
apply. Jobs can wait/fail on resources rather than shorten or backdate their
assigned evidence. Catalog membership uses the existing SHA projection; original
raw accounts retain exact identities. Full-host resource/rollout acceptance remains
operator-owned; these local bounds do not claim a measured 21-day production run.

Use the existing install/backup/preflight review before applying migrations 031–034.
Do not edit old migration checksums, update immutable commitments, backdate a freeze,
label disclosed dates untouched or restore a fixture over production. The restore
checker recognizes fixed-v1 and actual-v2 records and rejects missing calendar,
full-period and trial-phase guards. Current production remains on its earlier
deployment unless separately authorized. The complete mechanical lifecycle and
manual research controls remain unfinished local engineering under GOAL.md.

## Current financial and research policy — 21 October 2026

The active source defaults are **SOL cash/accounting**, **20% TOTAL held-plus-pending token allocation** using frozen descending-rank normalization, and **maximum drawdown strictly below 40%**. External treasury USDC is outside this account. No per-trade SOL/USDC conversion or old equal-dollar/10%-gross/2%-token/5%-drawdown rule applies. Historical source, applied migrations and completed results remain immutable.

SQN stages: 14-day development >=3 with 100 trades/20 mints; frozen seven-day OOS >=3/sqrt(2) with 50 trades/10 mints; bounded 21-day calibration within the original ten configurations; then one exact finalist on three fresh full future UTC days combining untouched testing and quote-backed shadow, with net SOL P&L>0 and 20 trades/10 mints. All stages need DD<40%, at least three UTC trade days, >=60% positive aggregate trade-return days, conservative inventory and complete evidence. Neighbor SQNs must be positive and >=80% of the candidate to select a plateau winner. Numeric simulation passes never establish quote-shadow acceptance or funded authority.

Current policy is `config/research/policy.json`; portfolio settings are frozen in the three momentum replay/study/stability configurations. New batches freeze policy hashes; do not edit completed outcomes or reuse an old batch under a new policy. `research/workflow.py` prepares bounded graph requests; the autonomous model loop and complete quote-shadow runtime remain unfinished. New migration 019 changes only prospective native-SOL v2 finalist timing, preserving fixed legacy reservations and disclosure guards. It is locally prepared, not applied to production.

This source change does not authorize production deployment, service restart, signing or funding. Use the existing deployment acceptance process separately. Both active Codex sessions coordinate shared destructive tests with `flock /tmp/peritus-test.lock`; all such fixtures remain restricted to `peritus_test`.

## Access and current boundary

Private dashboard: **https://43.156.23.137**. Use the username/password you supplied. Your password is stored as an Argon2id hash; plaintext was removed from `.env`. The previously generated initial-login file was removed after applying your login. To rotate the password interactively:

```sh
sudo /opt/peritus/app/.venv/bin/peritus owner-password
sudo systemctl restart peritus-lab
```

The dashboard uses a publicly trusted, short-lived Let's Encrypt IP certificate. Caddy renews it automatically. There is no domain requirement or self-signed certificate exception. Services bind to loopback/local Unix sockets; public access is through Caddy on 443, with HTTP redirected from 80.

**Execution is hard-disabled; authorized capital is zero.** The database enforces both constraints, and service identities cannot change control. No signer, transaction submission or autonomous model loop runs. Changing these constraints is a later reviewed implementation and explicit activation, not an environment toggle. SOL/SQN, normalized 20% total allocation and DD<40% research defaults are approved; funded capital/activation and full execution acceptance remain pending.

## Credentials and API contracts

Bootstrap: `/home/ubuntu/peritus/.env`, mode `0600`. Parse it as dotenv data; never source it in a shell or print its contents into logs. Current COS, Helius, DeepInfra, DeepSeek, Jupiter, public-wallet and dashboard fields are filled. Runtime services never load the whole bootstrap.

COS canonical keys are `COS_BUCKET`, `COS_REGION`, `COS_SECRET_ID`, `COS_SECRET_KEY`, and optional `COS_SECURITY_TOKEN`. The supplied `TencentCloud_*` aliases are accepted and conflicting values rejected. `TencentCloud_COS_endpoint` must match the configured bucket/region's HTTPS endpoint. Provisioning passes an encrypted upload/read-back/SHA-256/delete check before creating `/etc/peritus/cos-ready`; the archival timer requires that file.

Helius mainnet RPC uses `https://mainnet.helius-rpc.com/?api-key=…`; its genesis hash is checked. **Keep Helius Free.** Standard batched account reads support minute snapshots. Enhanced `transactionSubscribe` is optional and disabled; its free-plan rejection is not a system blocker. Required integration checks no longer attempt that unused endpoint. No paid plan was purchased. The selected standard/historical methods are currently one credit each; caps leave headroom below the Free plan's 1M monthly credits. Account billing resets and all other uses of the key still need monitoring.

DeepInfra primary: `https://api.deepinfra.com/v1/openai/chat/completions`, model `deepseek-ai/DeepSeek-V4.1-Flash-1017`. Official fallback: `https://api.deepseek.com/chat/completions`, model `deepseek-flash` checked against the official 1017 release changelog. Both use Bearer keys and JSON-object output. Every role uses primary then fallback. Current named efforts are low/high/max by routine/research/review; DeepInfra adds temperature 1.0 and top-p .95; official enables thinking and omits temperature. Numeric DeepInfra effort fails the live gateway and is excluded. Full request/retry/spend rules live in [framework.md](framework.md#llm-contract) and `config/application.toml`.

Jupiter checks use GET `https://api.jup.ag/swap/v2/build` with `x-api-key`, canonical SOL/USDC mint parameters and the public taker address. Returned unsigned build instructions are never signed or submitted.

The supplied keypair derives the configured public wallet address. It is staged at `/etc/peritus/credentials/pending-wallet.json` under root-only `0700` directory / `0600` file. The bootstrap stores only `PERITUS_SIGNER_KEYPAIR_FILE`; no running service receives the path or key. Do not restore raw private-key or plaintext-password fields to `.env`.

No additional credential is missing for current read-only operation. Temporary COS STS credentials need their token and refresh process. Before funded unattended operation, supply an alert webhook and external heartbeat endpoint. Accepted history needs a scoped file export and provenance, not another resident API service.

Refresh scoped credentials after local edits:

```sh
sudo /opt/peritus/app/.venv/bin/python /opt/peritus/app/deploy/configure.py \
  --env-file /home/ubuntu/peritus/.env --endpoint 43.156.23.137
sudo systemctl restart peritus-collector
```

Ordinary provisioning preserves the existing login. To explicitly apply a changed bootstrap username/hash, add `--apply-dashboard`, then restart `peritus-lab`. Never put a plaintext password in a command argument.

## Integration checks

Run explicit bounded checks after changing keys or API adapters:

```sh
sudo systemctl start peritus-check.service
sudo journalctl -u peritus-check.service -n 8 --no-pager -o cat
```

This manual oneshot tests COS's temporary object, Helius mainnet reads, Jupiter's unsigned build, and all three effort profiles on both permitted LLM routes. It makes small paid model calls. There is no recurring timer. Results and sanitized issues appear on the dashboard; credentials, request URLs with keys and reasoning text do not.

Exit code `0` means all checks pass. Code `2` means at least one check is blocked/failed. Optional unused streaming is marked `not_required` and does not fail baseline checks. A successful model response records usage, release-source hash/time and cost basis. Official cost is a conservative token-rate allowance, not a claimed billing invoice.

## Services and progress

```sh
sudo systemctl status peritus-lab peritus-collector peritus-proxy
sudo systemctl list-timers 'peritus-*'
sudo journalctl -u peritus-collector -n 40 --no-pager
sudo journalctl -u peritus-backup -n 20 --no-pager
```

`peritus-lab` serves FastAPI on `127.0.0.1:8000`. `peritus-collector` holds a singleton database lock and owns one free PumpPortal migration stream plus bounded read-only chain verification and a minute snapshot task. `peritus-proxy` serves HTTPS. Archive, backup, fixed-baseline screens, maintenance and explicit provider checks are bounded systemd tasks. The baseline screen runs daily at 03:00 UTC / 11:00 Shanghai; maintenance runs at 03:20 UTC / 11:20 Shanghai. Monday maintenance records the weekly review, with a bootstrap snapshot if the first run is later that week. Model credentials are scoped to manual checks and the future research identity, never the dashboard, collector, screen or maintenance tasks. Neither LLM routing nor the LangGraph research loop is scheduled now.

Current phase: **foundation accepted; capture and deterministic research partial**. Read [README.md](README.md#current-state--22-october-2026) for the phase table. Minute snapshots, replayable admission, frozen audits, factor screens, permanent idea memory, date planning and bounded maintenance run now. Prepared local source adds protocol quotes, development book replay, fixed comparison/stress studies, reconciled attribution/concentration, time-block uncertainty, registered lookback stability, prospective finalist reservations and disclosure memory. These slices remain undeployed. Complete discovery reconciliation and seven accepted capture days before claiming Phase 1. Full trade streaming is not a prerequisite. Accepted execution history/calibrated costs, full numerical qualification, combined untouched quote-shadow and the bounded agent remain. Trading stays disabled while funded entry/sizing/risk settings are decided.

## Manual dataset audit and factor screen

Run the frozen development hypothesis without models, signing or paid feed calls:

```sh
sudo systemctl start peritus-screen.service
sudo journalctl -u peritus-screen.service -n 12 --no-pager -o cat
sudo systemctl show peritus-screen.service -p Result -p MemoryPeak -p CPUUsageNSec
```

The fixed oneshot reads up to seven days of closed snapshots, with a two-minute archival settling delay. It checks raw/derived checksums, raw account decoding, recorded admission and availability clocks, then reviews mint and vault token semantics directly from the same evidence. New extension IDs and reason codes are frozen compactly; source artifact hashes bind the complete account bytes. The deployed streaming compact input is capped at 2 GiB uncompressed; the 21 October source slice below raises this bound for the added fee evidence. Disk/memory admission checks remain enforced. Historical raw/normalized files stay unchanged. Metadata pointer/token metadata and immutable vault ownership are supported. Transfer/control extensions outside the reviewed allowlist, malformed layouts, authority/delegation/frozen states and program mismatches remain unsupported. See `config/token_extensions_review.json` for pinned official definitions. No metadata URI is fetched.

The task registers its permanent idea/parameter variant, reserves a trial slot, and freezes a source bundle, specification and dataset. Its Bubblewrap worker receives only assigned read-only input, reviewed source/runtime and writable output. The coordinator has local database access; the worker has neither database access nor credentials/network. One advisory lock prevents concurrent research, maintenance and market-cache eviction. The daily timer repeats the fixed baseline only; it does not tune parameters or call models.

The unit allows UNIX sockets for local PostgreSQL and route/interface socket families needed to initialize Bubblewrap's isolated loopback. Both systemd's private network and Bubblewrap's separate network namespace remain enforced. The unit is capped at 768 MiB and one CPU with low I/O priority; worker CPU/wall time is limited to 600 seconds and the overall oneshot to 900 seconds. Live-capture staleness, less than 768 MiB host available RAM or less than 10 GiB free disk preempts work. Retained failed evidence never becomes a completed result.

Exit `0` means a valid report was recorded or an identical completed run reused. `insufficient_evidence` is an expected research outcome while capture/label gates remain unmet. A nonzero unit exit is a technical failure; inspect its sanitized issue and retained run evidence. Restart only after fixing the cause. The default specification is `config/research/momentum_screen.json`: `direction=long_only`, `top_n=3`, 15-minute label horizon. The schema accepts 1–5 selected names and 5–60-minute horizons and rejects percentage-bucket or short settings. Its idea is defined in `config/research/momentum_idea.json`. Changing parameters creates a variant under the same idea and reserves one of at most ten configurations per batch. Failures count; rerunning the same configuration does not consume another slot. Do not edit frozen run files or rewrite old reports to the new contract; their original source bundles reproduce their original schema.

Open Research in the dashboard, select a run, then view its report, dataset acceptance or manifest. URLs use `/research/<run-id>` and `/reports/<run-id>/report.json`; authentication and registered checksums protect all downloads. Source bundles and raw compact inputs are not web download endpoints. The minute archive task verifies all seven run artifacts in COS. The screen's formation cohorts overlap for diagnostics; the new development replay below enforces one global held/reserved position cap and available cash instead of opening another N positions at every decision. Full-cohort equal-weight is a diagnostic comparator only. This screen has no execution P&L, fees, portfolio ledger, significance claim or promotion authority. The displayed development observations are consumed for holdout purposes. The local source now includes the development book replay below; fixed comparison/stress studies are described below.

## Development portfolio replay — prepared source

After separate deployment, `peritus replay --hours 336` runs the fixed 14-day default. Once complete and settled, native 14/21-day requests are anchored to the batch start/development end/validation end, so late calibration cannot inspect later rows. `--hours 504` supports bounded 21-day final calibration. The existing manual `peritus-replay.service` has no timer. Data must already be locally available or explicitly checksum-hydrated; exports remain bounded and disclosed. All input/source/configuration hashes and seven artifacts are preserved by the existing trusted coordinator.

The current model is `native_sol_rank_budget_v2`: initial simulated cash 10 SOL, entry cash floor 0.01 SOL, 20% aggregate entry allocation, default linear rank weights, strict DD<40%, one-SOL operation cap, 1% physical-depth participation cap, 15-second entry/exit delays, 30-minute cooldown, 50-bp uncertain friction, 50,000-lamport landed-attempt fee and 3,000,000-lamport refundable setup balance. These are frozen research assumptions; no SOL/USDC spread is charged. Depth/operation limits can reduce fills below requested weights. `config/research/replay_cost_review.json` records the assumptions.

One shared book counts held and pending entries together. Retained cost basis and marked recovery consume allocation capacity, including failed inventory; fill-time checks reduce/cancel reservations when NAV falls. Rankings fill vacancies without resetting holding clocks. Exits have priority, failed exits retry fairly, and a 40% drawdown latches entries off and schedules reduction. No partial/staged exits are implemented. Price appreciation can increase existing exposure beyond the entry target; this is not continuous rebalancing.

The per-asset journal contains real simulated SOL transfers and token units, never artificial USD conversion flows. Fees on landed failures and rent are retained. Unsupported liquidation has zero risk recovery without deleting units/rent; terminal inventory is not force-sold. Missing USD marks do not stop SOL fills or features. Whole-account P&L and attribution reconcile in exact lamports; reports expose `account_currency`, `account_unit_scale`, denomination-neutral `*_account` amounts and `*_units` quantities. Historical USD reports are converted only at presentation into neutral field names, preserving their currency and original archived bytes.

Completed-trade reports include SQN, sample mean/deviation, trade/mint counts and UTC-day distribution. A development numeric gate additionally requires 14 complete days; a seven-day diagnostic cannot pass it. `insufficient_evidence` and `exploratory_only` remain research outcomes; `numeric_gate` is separate. `qualification_eligible=false`, `trading_authorized=false` and zero authorized capital remain enforced. Simulation is not a chain fill or quote-shadow result.

## Development comparison/stress study — prepared source

The next local source slice adds `peritus study`, `config/research/momentum_study.json`, migration 009 and manual-only `peritus-study.service`. They are not deployed. Normal deployment installs the new schema, role grants, source and unit; there is no study timer. Once deployed:

```sh
sudo systemctl start peritus-study.service
sudo journalctl -u peritus-study.service -n 12 --no-pager -o cat
```

`peritus study --hours 336 --spec <file> --idea <file>` uses the same capture-health/resource admission, shared advisory lock, credential-free coordinator settings, sandbox and seven-artifact publication as replay. Each of three separate books uses the same initial USDC, top-N cap, sizing and execution policy: candidate residual momentum, simple momentum and one fixed-seeded uniform top-N reference. Eligible formation cohorts match within each case; actual fills, exposure and capital-time can differ and are reported. Net excess is the candidate result minus the reference result under matched budgets. Do not call it equal-realized-exposure alpha. The exact full-cohort equal-weight comparison stays in the separate gross sampled-price diagnostic; uniform top-N is not an exact full-cohort net expectation. Cash stays unchanged in the passive reference.

Every run includes all ten mandatory cases:

| Case | Fixed treatment |
| --- | --- |
| Baseline | Frozen default execution assumptions |
| Double friction | Twice uncertain friction, conversion spread and assumed network fee; exact protocol fees and refundable rent unchanged |
| Delays | Separate 5-, 15- and 30-second entry/exit delays; minute sampling may produce identical endpoints |
| Rejection | 20% seeded modeled landed rejection; network costs paid |
| Half depth | 50% effective available reserve depth |
| Liquidity loss | All modeled executable liquidity unavailable permanently after the first hour |
| Stale feed | Ten minutes of observations and currency marks withheld after the first hour; no false universe-removal signal |
| Unsellable inventory | A fixed mint hash marks 20% susceptible; sell/risk state becomes unavailable at the next observation after entry, without leaking into pre-entry screening |

The three selection configurations reserve trials atomically under the same idea/batch before computation. An insufficient remaining budget rolls back all new reservations. Fixed mandatory stress cases are a versioned protocol, not independently chosen candidate variants; changing assumptions creates new counted selection configurations. All three remain counted after a failed worker. Immutable database links bind both references to the same idea, batch and otherwise identical study configuration. Both must exist before completion. The library attaches evidence to every tested selection configuration; reruns deduplicate frozen identities.

Thirty logical books share one streamed input. Default baseline and 15-second cases coincide, so twenty-seven physical books compute the thirty results. Reports tag every journal event by case and selection role, retain cash/slots/rent/inventory, reconcile each book's net NAV, and reject missing or altered cases. Research displays all modeled net comparisons, exposure equality, retained positions and whether each treatment was exercised. Exercise is not acceptance. Missing seven-day coverage, too few candidate round trips or closed mints, overdue baseline inventory or any unexercised mandatory candidate stress keeps the result insufficient. Otherwise it remains exploratory; positive returns never qualify a strategy.

Historical slice verification (superseded defaults; not current policy): 130 tests passed, including sandbox byte reproducibility, causal future-mutation checks, the exact shared-replay baseline, exact gross factor diagnostic, retained liquidity/freeze failures, balanced capital-time measurement, trial-budget rollback, worker failure/retry, permanent reference guards and authenticated checksum-protected reports. A local sandbox engineering check reused the already exposed frozen 241-round/33,960-observation input, without a new feed call or data audit. All mandatory candidate stresses were exercised, each book stayed within three slots, and the candidate baseline completed 24 modeled round trips with one retained position. The result was insufficient for seven-day coverage and the 100-round-trip gate. This unregistered engineering result is not permanent production evidence. Source remains undeployed; production schema/records and service configuration are unchanged. The next source slice below adds contribution/concentration analysis and time-block uncertainty. Exposure/ownership diagnostics remain limited; accepted execution coverage, numerical qualification and combined untouched quote-shadow remain next. Trading is disabled and authorized capital remains zero.

## Contribution and uncertainty analysis — prepared source

The next local source slice extends `peritus replay` and `peritus study` with `book_attribution_time_blocks_v1`; the manual services and CLI stay the same. No new migration, timer, credential or dependency is needed beyond the prior prepared replay/study deployment. These changes are not deployed. Source/config hashes bind the analysis, and old frozen inputs/reports keep their original schema and bundles.

Every book reports mint and recorded pool-creator attribution. USDC wallet cashflows plus conservative terminal recovery reconcile exactly to net liquidation P&L. This includes landed rejection costs on orders that never buy, conversion/network charges, retained tokens and rent. Entry-notional capital-time reconciles independently to the book total using actual elapsed clocks, including gaps. Positive-profit, absolute-P&L and capital-time shares/HHI avoid hiding concentration through profit/loss cancellation. Top-one/top-three sensitivity removes only positive contributors arithmetically from the existing book; it never drops losing names, reallocates cash or changes the execution path. Full contributions for every case/reference are in the report; Research shows candidate baseline concentration and sensitivity.

New frozen account audits add the pool's authenticated `coin_creator` to execution metadata, with a new decoder identity automatically bound by source. The first modeled landed entry attempt freezes that identity per order, including rejected attempts. Missing/default values remain one explicit unknown group. A subsequent identity change never rewrites prior attribution. This is a recorded pool-field grouping, not proof of economic creator/common ownership. Existing compact inputs without the field stay unknown until a separate raw-account re-audit creates a new input; later observations cannot backfill them.

Study comparisons include daily candidate/reference net changes on every observed UTC date, including partial edges. Their sum reconciles to overall budget-matched net excess. A conditional excess value is reported only when sampled held counts and deployed entry-notional paths are equal; unequal exposure yields null. This does not solve equal mark-to-market gross/intraminute exposure or turn the seeded uniform reference into a full-cohort net benchmark.

The baseline uncertainty tool uses the same circular adjacent-two-day resample for whole-book candidate/cash and both reference contrasts. It preserves their pairing and cross-section aggregates, uses 32,768 deterministic draws, and applies nominal Bonferroni adjustment across three endpoints times the full ten-configuration allowance. Stress results remain descriptive. [analysis_review.json](config/research/analysis_review.json) freezes this policy and a checksum-pinned primary method reference. Two-day dependence, stable regimes and the sufficiency floor are modeling assumptions, not validated market facts or guaranteed coverage.

The first available NAV within the frozen freshness limit after UTC midnight supplies each actual boundary mark. Missing minute rounds, excessive availability gaps, invalid/unavailable currency marks, absent or unmatched boundaries, nonconsecutive days or fewer than **twenty complete days** suppress all numeric intervals. Partial days are retained in daily net P&L but excluded from full-day uncertainty. Unfavorable interior days are never selectively dropped. Twenty days is an analysis threshold, not a new funded waiting period or independent-day claim. Current development coordinators remain capped at seven days and correctly display insufficient uncertainty evidence. A longer accepted/sealed evaluation path is still pending; do not expand exposed windows to manufacture untouched evidence or relax the method just to obtain a bound. No Sharpe, p-value, promotion or automatic parameter tuning is added.

Local verification: **144 tests pass**. Coverage includes independent reconstruction of cashflow and capital-time contributions; fully rejected orders, stranded rent and identity changes; positive-only contributor removal; paired circular draws and common-shock cancellation; single missing minutes, missing/mismatched UTC boundaries and nonfinite marks; report arithmetic/policy tampering; real sandbox reproducibility; permanent publication and authenticated dashboard evidence. An unregistered local engineering check reused 241 frozen rounds/33,960 observations without feed calls or production writes. All thirty logical books retained their prior metrics, candidate contributions reconciled to modeled net P&L, all 25 candidate buys remained explicitly unknown on the older creator-less input, and numeric uncertainty stayed unavailable. The result remains insufficient evidence. Production schema, records and services are unchanged; trading stays disabled with zero authorized capital.

Next gaps: exact matched-gross-exposure net full-cohort selection excess, verified ownership/creator relationships and broader parameter evidence, accepted execution coverage/cost calibration, permission-isolated 14/7/3 evaluation, and quote-backed shadow. Analytics cannot consume reserved data or certify a strategy.

## Private validation and holdout coordination — prepared source

Migration 013 and `research/evaluate.py` connect prospective commitments, native auditing, pinned-source execution, immutable retries and controlled publication. This source is local and undeployed. `commit-validation` freezes one counted completed source candidate before day 15; `commit-finalist` retains the exact prospective three-day holdout rule before day 22. Both freeze source/config/policy identity without adding trials or selecting a winner. Validation uses its own immutable reservation and blocks overlapping development exports, just as the holdout does. `abandon-validation` consumes the whole validation window; a released result cannot later be relabeled abandoned.

After operator-authorized deployment, replace every UUID placeholder with the chosen permanent record. Freeze validation using the same key-free trusted evaluator environment as the existing finalist command:

```sh
sudo systemd-run --wait --collect --pipe --unit=peritus-commit-validation \
  --uid=peritus_evaluator --property=EnvironmentFile=/etc/peritus/evaluate.env \
  --property=PrivateNetwork=yes --property=MemoryMax=192M \
  /opt/peritus/app/.venv/bin/peritus commit-validation \
  --batch <batch-uuid> --variant <variant-uuid> --run <completed-run-uuid>
```

Run a closed committed period with one of the new **manual-only** units:

```sh
sudo systemctl start peritus-evaluate-validation@<validation-reservation-uuid>.service
sudo systemctl start peritus-evaluate-holdout@<finalist-reservation-uuid>.service
```

Their CLI equivalent is `peritus evaluate <reservation-uuid> --stage validation` or `--stage holdout`, under `peritus_evaluator` with `evaluate.env`. There is no evaluation timer, model loop, new resident daemon, signer or funded authorization. Units retain one CPU, 768 MiB, low I/O priority, private network, supervised worker deadline and the existing serial research/retention lock. Preflight must pass actual OS/SQL isolation before the coordinator starts. Available RAM/disk and fresh live-capture health take priority.

Native SOL/SQN v2 final calibration occurs after the complete seven-day validation result. `commit-finalist` chooses three full future UTC days, strictly after source/configuration freeze. The final period combines untouched evaluation and quote shadow; the current native worker still reports simulated, unqualified evidence. The exact commitment dates enter `EvaluationSpec`, dataset assignment, source identity and once-only release. Earlier fixed-date reservations remain unchanged and cannot be recycled. Missing tail observations/archives remain explicit insufficiency; calibration delay never turns exposed data into untouched evidence.

`evaluation_run` stores one immutable assigned catalog/spec/source identity before native auditing. The catalog itself is retained in PostgreSQL, so database dumps preserve the first assignment rather than only a checksum of a lost file. Missing small local packet files can be reconstructed exactly from those immutable SQL facts; existing corrupt files are refused. A canonical hash of each round's selected-pool list replaces the repeated list in the private catalog, and the raw audit verifies the hash against replayed admission. This keeps full seven-day catalogs bounded without dropping admission provenance. Financial native bytes remain in their checksummed raw/Parquet/COS artifacts.

All audits and technical retries use this first packet, even when later SQL projections, archive status or coverage improve. The native auditor/decoder definitions must match the committed source, and the restored worker uses its original source plus matching reviewed dependencies. A first successful input freeze binds dataset hash and five input artifacts permanently; retries cannot change them. `evaluation_attempt` records each ordinal/start/failure/completion. After acquiring the singleton, a leftover running attempt is marked interrupted before retry. Terminal attempts are immutable, and only one can complete. Audit/compute failures publish no zero or passing result. Preempted audit threads finish or stop before the singleton is released.

Private inputs, source and attempt outputs stay under evaluator-only `evaluation/runs`. The period specification binds the immutable batch policy as well as source/candidate identity; stricter opportunity floors remain enforced. Unknown/unverified native archival identity, incompatible admission policy, selected-state/currency-quality failures and unrecovered coverage gaps are explicit insufficiency. The coordinator verifies report identities, clock/capture arithmetic, balanced attribution and comparisons. A completed attempt precedes `evaluation_release`. That release and the whole-window disclosure commit atomically **before** result files become group-readable. A release is delayed while another overlapping reserved period (including this result's warmup data) has not ended. Database guards reject altered identities, abandoned windows, early/mismatched releases, mutable terminal results and arbitrary published file hashes.

Publication produces eight immutable checksum artifacts under `research/evaluations/<run-id>`: `catalog.json`, `spec.json`, `source.tar.gz`, `rounds.jsonl.gz`, `manifest.json`, `acceptance.json`, `report.json`, `decisions.jsonl.gz`. If copying fails after the release commits, the dashboard shows delivery pending; recovery verifies the same private result and finishes copying without another evaluation or reopening dates. Partial disposable copies are removed on ordinary failure; authoritative private evidence remains. The archive task uploads only released public copies, never the evaluator-only scratch tree, with verified COS delivery recorded separately from immutable content identity.

Authenticated Research shows released validation/holdout results and publication readiness. `/evaluation-reports/<run-id>/report.json`, `acceptance.json` and `manifest.json` verify registered checksums before streaming; raw inputs/source/catalog are not web download endpoints. Manifests support a 64-MiB bound without loading the whole document into the dashboard process; reports/acceptance retain a 16-MiB bound. Model/research/web SQL roles cannot read private assignment/attempt tables or write any evaluation evidence. Main Performance remains unavailable, and the ready queue stays empty.

These are **frozen-period simulated results**, with only `exploratory_only` or `insufficient_evidence` outcomes and qualification/trading flags false. This implements private stage coordination and release, not accepted execution fills, calibrated costs, exact matched-gross-exposure cohort excess or complete financial qualification. Bounded final calibration retains the same ten-trial allowance. Migration 014 and the retention/recovery source below extend released-packet recovery; deployment and a real full-host restore remain unaccepted. No real reserved period was evaluated during implementation.

Local verification after this slice: **231 tests pass**. Synthetic past commitments are seeded only by the isolated `peritus_test` owner to simulate elapsed periods; production has no clock/guard override. Subsequent assignment/attempt/release constraints stay enabled. Tests exercise actual native raw/Parquet auditing, restored-source sandbox computation, exact SQL consumption/publication, both period types, three recovery phases, policy/provenance gates, overlapping reservations, authenticated integrity-checked reports and archive delivery stubs. No real holdout, production schema/data, provider/model calls, deployment or restart was involved. CLI parsing, shell syntax, slice syntax/whitespace and new systemd units verify; existing Starlette/httpx and unrelated host-unit warnings remain.

## Chronological execution kernel and pinned source — prepared source

`research/evaluation_spec.py`, `engine/evaluation.py` and `research/source.py` now implement the computational prerequisite for the private evaluator. The private coordinator above now uses this kernel with prospective validation/holdout commitments, immutable attempts and controlled release. The worker alone does not enforce those boundaries. Do not treat a directly supplied worker input as trusted sealed evidence or an accepted evaluation. All source remains local and undeployed.

The schema derives exact UTC windows from the immutable batch start: development days 1–14 and validation days 15–21; legacy holdouts retain days 22–24, while native SOL/SQN v2 uses the actual future three-day commitment after calibration. It binds batch/commitment/source-run UUIDs, source hash, original source configuration and selected candidate role. Warmup extends backward by the largest required history plus five minutes, solely for features. Each independent book receives simulated capital at the period start; warmup cannot create orders, positions, P&L or capital time. A chosen v2 neighbor preserves its counted variant/lookback and the original fixed central references; there is no new reference tuning or future common-cohort intersection.

All ten existing stresses use the same shared serial book and unchanged protocol/fee definitions. A study period has thirty logical books, with the usual baseline/15-second aliases reducing this to twenty-seven physical books. A standalone replay has no counted comparative study and reports that missing evidence explicitly. Scenario faults begin one hour after the test boundary, not one hour after warmup or the first favorable observation. An unexercised treatment remains insufficient; never move its clock to manufacture coverage.

New decisions stop before one common cutoff: planned holding horizon + the maximum baseline/30-second entry delay + complete order timeout + maximum baseline/30-second exit delay + twice endpoint tolerance. Pending earlier orders still obey their original timeout. Every execution/mark must use an assigned observation strictly before the period end. Failed exits retain units, locked rent, occupied slots and conservative recovery; no terminal forced sale or post-period cashflow is invented. The last actual observation time remains explicit. A prior period's capital/inventory cannot silently enter the next period's result.

Input minute/availability clocks must be timezone-aware, chronological, inside the assigned warmup/period, and due no later than availability. Duplicate/off-minute/backdated/out-of-window rows fail. Every expected warmup and period minute is counted, including empty cross-sections. Missing minutes and late rounds prevent complete coverage; invalid USD reference marks additionally block legacy USD features, while native SOL evidence does not require them. Parent report checks reconcile counts/first/last due clocks to the immutable audit manifest, validate source/config/case identities, attribution/cash arithmetic, terminal inventory bounds, comparisons and uncertainty. Missing period data yields null book metrics and an insufficient result; a genuinely observed zero-trade period remains a valid no-signal result. No outcome has qualification or funded authority; native cost calibration and accepted quote-shadow execution remain unresolved; exact matched-exposure comparisons remain diagnostic limitations.

A reviewed frozen source bundle is restored only into a new private tree after its hash/size passes. Only regular Python/config/lock members are allowed, within bounded counts/lengths/decompressed bytes; paths, links, duplicate members, secret files and hidden oversized PAX/GNU metadata are rejected. The source must contain this evaluator, and its `pyproject.toml`/`uv.lock` must match the reviewed runtime exactly. No install or paid call occurs. Earlier bundles lacking the evaluator require a new completed source run before commitment, reusing the unchanged configuration's trial slot; never replace a committed source afterward.

Sandbox mounts now use fixed `/code/src` and `/runtime/venv` paths with explicit frozen-source PYTHONPATH. This avoids following the runtime's editable-install checkout or a disappearing host-path `.venv` link. Real sandbox tests prove a marker present only in frozen source runs, and the chronological worker produces byte-identical artifacts from restored source. It receives no raw tree, other runs, credentials, database socket or network. The eventual coordinator must audit native records with the source-compatible reviewed decoder, freeze the private assignment, check actual deployment permissions, enforce once-only evaluation/retries and atomically publish/release results. Those coordinator steps are implemented by the prepared source above; calendars stay `plan_only`, and qualification still requires accepted financial evidence.

Local verification after the kernel/source slice: **217 tests pass**. New coverage includes every exact period/calendar binding, common buffered cutoff, warmup without trading, all mandatory cases, immutable neighbor identity, retained failed exits, causal future mutation, complete three-day no-trade evidence versus one missing minute, absent period observations, invalid clocks, manifest/report tampering, restored-source worker byte parity, archive links/traversal/duplicates/dependency drift and hidden tar metadata limits. Existing economic/registration/permission/report tests remain green. Slice syntax/whitespace and deployment shell checks pass. Only the existing Starlette/httpx warning remains. No native reserved data, production SQL/data changes, provider/model calls, deployment or restart was involved.

## Native capture access boundary — prepared source

Migration 012, `operations/boundary.py` and the revised deployment permissions separate native capture from web/model/research access. None is deployed. Fixed screen/replay/study/stability and research maintenance units now run as the trusted `peritus_evaluator` identity using provider-key-free `evaluate.env`. `peritus_agent` and the former `peritus_research` identity have metadata-only SQL access, no native projections or artifact tables, no evidence/commitment/disclosure writes and no data-tree memberships. `peritus_lab` reads published development research plus a seven-count aggregate health function; it no longer reads raw artifacts, markets, selected-pool histories or provider cursors directly. Public health exposes counts, not prices, reserves, mint lists or evidence pointers. Function objects are schema-qualified, have a fixed search path and are not executable by PUBLIC.

The install recipe **revokes** obsolete table, function, sequence and known column grants before applying the new permissions. Column-level grants survive a table-level revoke; the old research artifact-cache update is explicitly removed. A preflight detects both table and column access, including any unexpected financial column grant, privileged role membership or elevated role flags.

Filesystem layout after the prepared upgrade:

| Tree | Owner / group | Mode and readers |
| --- | --- | --- |
| `raw`, `normalized` | collector / `peritus_capture` | 2750 roots; collector/evaluator only |
| `research` | evaluator / `peritus_data` | 2750 root; published development evidence readable to collector/evaluator/web |
| `evaluation` | evaluator / evaluator | 0700 root; private sealed-work scratch, no web/model/research access |
| `backups` | postgres / postgres | Existing 0700; trusted operator infrastructure |

Existing research files are transferred away from the former research owner; raw/normalized descendants receive the capture group. Model/research membership is removed from both groups, web is removed from capture, and hydration restores files under the right owner/group instead of reintroducing the old shared group. The web unit masks raw/normalized/evaluation paths as an additional boundary. The collector, evaluator, explicit infrastructure checks, backup/operator identities remain trusted. This is permission isolation, not encryption against the trusted host administrator.

Installation invokes the read-only `peritus check-data-boundary` preflight after migrations/grants and before restarting consumers. Its database transaction is read-only. It reports no financial rows or credentials. An unsafe/missing identity, raw SQL/column access, evidence write grant, unexpected OS membership, symlink, ACL or wrong owner/mode yields `blocked` with exit 2. A passing preflight is a necessary deployment gate, not proof of a working once-only evaluator or a guarantee that earlier manual access did not occur. Unexpected ACLs are not silently ignored or removed. For a later manual recheck after deployment:

```sh
sudo systemctl start peritus-data-boundary.service
sudo journalctl -u peritus-data-boundary.service -n 8 --no-pager -o cat
```

The unit has no timer, makes no provider calls and has no write paths. The raw financial catalog remains available only to reviewed collector/evaluator code; approved development exports still enforce migration 011 reservations/disclosures. No generic broker/shell or agent-controlled source runs as evaluator. The prepared evaluator above uses private scratch and controlled publication. Calendars remain `plan_only`, no strategy is qualified and capital remains zero.

Local verification: **192 tests pass**, including actual restricted-role upgrade tests, obsolete column-grant removal, aggregate-health function isolation from temporary-table shadowing, column-level raw-data leaks, trusted evaluator capabilities and preflight refusal of missing roles, ACLs, symlinks, group drift and unsafe modes. The assigned sandbox probe also checks capture/other-run paths are absent. The OS tests verify preflight decisions; deployed-host acceptance requires running the preflight after operator-authorized installation. Shell syntax, systemd unit validation and slice syntax/whitespace checks pass. Only existing Starlette/httpx and unrelated host-unit warnings remain. No production preflight, schema/data changes, provider/model calls, installation or restarts were performed. The implementation ledger is [IMPLEMENTATION.md](IMPLEMENTATION.md); the persistent objective continues with split-aware evaluation/release.

## Finalist reservations and disclosure memory — prepared source

The next local slice adds migration 011, `research/finalists.py`, `commit-finalist`/`abandon-finalist` CLI operations, authenticated reservation display and manual-only `peritus-abandon-finalist@.service`. Source is not deployed. No production schema, reservations, disclosures, credentials or service settings have been changed. Ordinary deployment applies the additive migration and scoped grants, but creates no finalist, launches no model process and enables no new timer.

A commitment requires one existing counted execution candidate with a completed run in the same idea/batch. Its registered configuration hash, exact source-run UUID/source checksum, immutable source artifact path and batch policy are bound to that batch's exact `[validation_end, holdout_end)` interval. All seven evidence artifacts must already be registered, and local source bytes must still match their checksum. The source is the **completed run's frozen bundle**, not whatever happens to be in the current checkout. Existing research-artifact archival/retention preserves it; no second unarchived source copy is created. Factor screens, uncomputed/failed candidates, the two fixed benchmark roles, altered identities and late or shifted windows are rejected. Either counted lookback neighbor can be selected explicitly without relabeling or reserving another trial. No automatic selection occurs.

After deployment, an operator can reserve reviewed evidence with this manual transient unit; replace every UUID placeholder with the chosen permanent record. The environment file contains the trusted fixed coordinator identity and no provider credentials:

```sh
sudo systemd-run --wait --collect --pipe --unit=peritus-commit-finalist \
  --uid=peritus_evaluator --property=EnvironmentFile=/etc/peritus/evaluate.env \
  --property=PrivateNetwork=yes --property=MemoryMax=192M \
  /opt/peritus/app/.venv/bin/peritus commit-finalist \
  --batch <batch-uuid> --variant <variant-uuid> --run <completed-run-uuid>
```

Repeated identical requests return the permanent reservation; another source or variant cannot replace it. The SQL timestamp must precede the holdout start. A reservation is not a successful validation/holdout, a new trial slot, or a capital grant. It may leave a calendar unused indefinitely while evaluator prerequisites are completed.

Before returning raw-artifact pointers/financial rows, all screen/replay/study/stability catalogs now commit an append-only `development_catalog` disclosure. The conservative half-open range starts at the requested history boundary and ends one microsecond beyond the closed availability cutoff, covering the inclusive last sample. Rows decided after that cutoff are excluded. Disclosure stays consumed even if subsequent decoding, source audit or compute fails. The catalog keeps its repeatable-read financial snapshot **after** the disclosure commits; a session lock covers both transactions. Commitment/disclosure triggers share advisory lock 71933509 and require read-committed insertion to prevent stale-snapshot races. Any active reservation overlapping the requested range blocks the complete export; there is no silent clipping or future common-cohort intersection. Previously disclosed/consumed dates are checked globally across ideas. The ordinary research/retention singleton remains unchanged.

To deliberately give up a reservation, an operator may start the separate manual unit. **This irreversibly consumes the entire three-day window**, even if abandoned before capture begins. It writes no fake evaluation/performance result. Do not use it as an automatic retry, timer or parameter-reset mechanism:

```sh
sudo systemctl start peritus-abandon-finalist@<reservation-uuid>.service
```

Only `peritus_evaluator` or the table owner may insert abandonment. Research/model roles cannot do so. The record is append-only; once abandoned, another candidate cannot be committed in the same batch, nor can those dates become untouched evidence for a later idea. Development exports become possible only when every overlapping reservation has been abandoned. Exact retries are idempotent.

Deployment preparation now puts model credentials in `research.env` with the new metadata-only `peritus_agent` SQL/OS identity, outside `peritus_data`. With the subsequent access-boundary slice, key-free `evaluate.env` uses `peritus_evaluator` for reviewed fixed coordinators; key-free `finalist.env` uses the same trusted identity for the manual abandonment unit, which masks all data trees. The former `peritus_research` role is metadata-only. The agent has no raw/normalized catalogs, artifact table access, registry/evidence writes, reservation insertion or abandonment authority. No agent daemon or approved-tool IPC has been implemented yet.

**Boundary limitation:** native raw/normalized capture remains plaintext to trusted collector/evaluator/backup/operator infrastructure. Migration 012 and the revised OS/SQL recipe remove dashboard/model/research native data access; disclosed development reports remain available. The prepared private coordinator now adds once-only split-aware simulation and controlled release. Accepted data/execution, complete qualification and deployed-host acceptance remain unproven. Historical manual access is not reconstructed by this migration; all new commitments must be prospective. Trusted manual data reads outside approved tools must be treated as disclosure, never silently relabeled untouched. Deployment/preflight acceptance of the capture access boundary, once-only evaluation and release, split-aware execution, complete 14/7/3 coverage and qualification remain required. Keep batch scope `plan_only` and the ready queue empty.

Local verification after this slice: **178 tests pass**, including both commitment/export race orders, immutable identity/date guards, counted-neighbor identity, corrupt source refusal, stale-snapshot rejection, exact abandonment consumption, cross-idea disclosure reuse prevention, session-lock cleanup, real restricted-role SQL denials and authenticated reservation display. Existing replay/study/sandbox and economic checks still pass. CLI parsing, deployment shell syntax and systemd unit validation pass. The sole Python warning is the existing Starlette/httpx deprecation; systemd verification emits unrelated host-unit warnings. No production migrations, reservations, data exports, provider/model calls, deployments or restarts were performed.

## Registered lookback stability — prepared source

The next local slice adds `peritus stability`, `config/research/momentum_stability.json`, `config/research/stability_review.json`, additive migration 010 and manual-only `peritus-stability.service`. These are not deployed. Normal deployment installs the prepared source/migrations/unit without enabling a stability timer. Once deployed:

```sh
sudo systemctl start peritus-stability.service
sudo journalctl -u peritus-stability.service -n 12 --no-pager -o cat
```

The command `peritus stability --hours 336 --spec <file> --idea <file>` requires the full `matched_replay_stability_v2` protocol. It cannot silently fall back to v1. `peritus study --spec config/research/momentum_stability.json` uses the same underlying coordinator and identity/deduplication path. The ordinary `peritus study` keeps the fixed v1 scenario protocol with the current native SOL financial model. No existing frozen configuration/report or applied migration is rewritten.

V2 freezes one coarse axis: candidate trailing lookback at the central value and exactly five minutes shorter/longer. Defaults are **10/15/20 minutes**, all with the original 15-minute planned holding horizon. The common warmup must cover the longer neighbor; the entry/sizing/slot/cash/age/technical rules, seeds and execution scenarios stay fixed. Simple momentum and uniform top-N remain central-lookback references. These comparisons do not change the primary metric/horizon, form an adaptive fine-step search or pick the most profitable setting. All three candidate lookbacks run all ten mandatory cases; fifty logical books share one input pass and the default identical delay/baseline aliases reduce this to forty-five physical books.

All five configurations count, including both fixed references. Reservations are atomic before audit/compute; insufficient remaining budget rolls back the whole new set. Failed workers retain all five trials and retries reuse them. The original screen, replay and three v1 configurations plus the five default v2 configurations occupy exactly ten slots in an otherwise unchanged batch. Other prior variants/failures may leave too little room; do not remove history, increase the allowance or reset calendars to fit the grid. Repeating exact configurations reuses their slots.

Migration 010 extends immutable reference roles and validates both the exact ±5-minute neighbor and equality of every other strategy field. Same-idea/batch trial links, all four v2 references and the primary trial must exist before completion. V1 still requires its two original references. Completed evidence remains immutable. No new qualification outcome, capital grant, sealed-data access or privileged runtime is introduced.

Central candidate/reference cohorts must match. Neighbor eligibility is audited independently because a different past feature endpoint can be unavailable. Cohort fingerprints retain decision clocks, status and eligible mint identities; textual skipped-decision reasons remain in the event stream but do not define the cohort. Genuine neighbor eligibility differences stay visible and make stability evidence insufficient; never take a future common intersection, fill a missing feature from later data or force comparable realized exposure. Each neighboring baseline also needs the frozen round-trip/mint floors and no overdue inventory, and every candidate lookback must exercise every mandatory stress.

Research displays every book plus baseline grid results, net changes from the central candidate, excess against both fixed central references, eligibility matches and ranges across all execution cases. Positive setting counts are descriptive. Source and report validation reject partial grids, altered effective replay identities, missing scenario/configuration rows and changed comparison arithmetic. Candidate/cash and reference uncertainty retains the original three primary endpoints; no extra significance claim is made for the grid. One local axis does not establish broad parameter or regime robustness, and nothing advances to a qualified queue.

Historical slice verification (superseded defaults; not current policy): **157 tests passed**, including one-pass/fifty-book execution, independent replay equality at each lookback, preservation of all original v1 books, fixed-reference arithmetic, future-mutation causality, different skipped-decision reasons versus actual eligibility mismatches, sandbox byte reproducibility, complete-grid/report rejection, four-reference database enforcement, budget rollback, failure/retry, ten-slot lineage preservation and authenticated v1/v2 presentation. A read-only engineering check reused the frozen 241-round/33,960-observation sample: fifty logical books ran as forty-five physical books, all three candidate lookbacks exercised every mandatory stress, and every original v1 book metric stayed unchanged. Baseline candidate round trips were 26/24/22 for the 10/15/20-minute lookbacks, respectively. Coverage, opportunity/diversity and uncertainty evidence remain insufficient; no setting was selected or qualified. The initial engineering failure exposed the skipped-reason fingerprint bug covered by the new regression tests; failed scratch remains local and unregistered. Changes remain local; production services, schema and records have not been changed. Exposure and ownership diagnostics remain limited; accepted execution/cost calibration, permission-isolated numerical evaluation and quote-backed shadow remain outstanding. Trading remains disabled with zero authorized capital.

## Permanent library, validation plans and rotation

Ideas, immutable configurations, every trial/failure, run/artifact identities, frozen batch policies, commitments, disclosures and weekly decisions remain permanent. Delivery/cache-presence metadata can change; evidence identity cannot. Use full database backups plus COS artifacts on recovery. No vector store or separate memory service.

The active workflow is 14-day bounded development, frozen seven-day OOS, bounded 21-day final calibration and one three-day combined untouched/quote-shadow period. Final calibration consumes OOS evidence for the final configuration. The actual native v2 final reservation begins on a future full UTC day after the source/configuration freeze, not necessarily the nominal day-22 planning boundary. `commit-finalist` computes that prospective window after validation closes. Migration 019 and `EvaluationSpec` bind it; untouched disclosure locks and once-only release remain unchanged. Older reservations retain their exact dates. The native worker's final-period result remains simulated evidence and cannot stand in for an accepted quote-backed shadow book.

The configuration cap is still ten per batch, including fixed references and final revisions. After a native v2 finalist is committed, no new variants can be registered in that batch. A different policy hash requires an explicitly planned fresh versioned batch. Do not reset trial history, expose reserved dates or rewrite results to rescue a failed candidate.

Daily maintenance and Monday review run at 11:20 Shanghai as before. Initially qualified fixed strategies require fresh unchanged-rule evidence daily: seven-day SQN>=3/sqrt(2), 50 trades/10 mints, positive stressed seven-day return and positive three-day return, drawdown below both the approved limit and 40%, and evidence checked/end <=36 hours old. Weekly selection ranks SQN at comparable SOL/capital/cost/window settings. A challenger needs >25% SQN improvement, better three-day return and stressed seven-day return improvement >2x switching costs. Ties keep the incumbent; failures/staleness stop entries immediately. The selector only recommends; empty eligible queues remain empty.

Future funded rotation uses one account/strategy and a separately activated envelope. Resolve pending transactions, drain old inventory and reconcile flat before replacement. Policy approval here does not activate wallet/capital, accept shadow or deploy source.

## Unsigned Jupiter build evidence — prepared source

`execution/jupiter.py` implements one bounded unsigned `/swap/v2/build` HTTP attempt for a candidate order. Its typed input binds operation/order UUIDs, frozen source/config hashes, taker/payer, canonical SOL PumpSwap pool, side, raw integer input/minimum output, slippage and original UTC quote window. Each attempt must start after its delay boundary and finish before expiry. The transport uses one fixed endpoint, no redirect/fallback/automatic retries, a ten-second deadline and a 256 KiB uncompressed JSON limit. Explicit transaction version zero avoids silently admitting a new transaction format. The original quote window is at most 120 seconds; it is separate from the future order lifecycle timeout.

The checked official [build guide](https://developers.jup.ag/docs/swap/build), [OpenAPI](https://developers.jup.ag/docs/openapi-spec/swap/v2/swap.yaml) and [migration guide](https://developers.jup.ag/docs/swap/migration/metis-to-build.md) are pinned by source identity in `config/research/jupiter_build_review.json`. The response must report the exact requested raw amounts/mints/pool, one 10,000-bps leg, matching slippage and sufficient minimum output. Extra signers, tips, platform fees, unsupported versions, unknown/malformed fields in instruction schemas and oversized instruction/account/lookup sets are refused. Provider strings, labels and error bodies are not persisted in returned evidence. Errors expose fixed codes and bounded retry guidance; backoff beyond the original quote window prohibits retry. Cancellation closes the stream and propagates.

This is **quarantined schema evidence**: a reported route is not independently decoded instruction/CPI proof, simulation, a fill or signing authority. The evidence carries literal false flags for instruction validation, simulation, fill and signing. Canonical address derivation does not prove pool/account/fee/control freshness. Only the raw response hash/size and normalized typed build are returned; no raw untrusted server text is published. There is no CLI, new service, scheduled task or caller in the current live book.

Prepared migration 015 and `execution/quote_operations.py` now admit quote-only operations against one counted candidate/configuration and completed source run. Source availability must precede the decision; source/config links, verified canonical SOL pool, public wallet and raw amount bounds must match. The original order UUID cannot be rebound to another operation, source, wallet, amount or quote window. These are provider operations, not financial target admission, cash reservations or inventory ownership. Build schema evidence has no route/effect/fill authority.

A request/usage reservation commits before every known Price/build/check HTTP call. A per-wallet session lock and partial unique index exclude outstanding builds; a dead runner's reserved attempt becomes terminal `unknown` only after obtaining that wallet lock. Its request usage stays spent. SQL enforces at most three build attempts, persisted exponential jittered backoff, original quote expiry and one schema success. New runner/pool instances reuse the original operation. Successful evidence is revalidated against its hash and original order; even an expired success is returned with `expired=true` rather than refreshed. Deterministically malformed results are terminal. There is no automatic loop in the transport; each reviewed runner invocation executes at most one due attempt.

The [official shared-bucket rules](https://developers.jup.ag/docs/portal/rate-limits) motivated one local allowance in `[jupiter]`: 30 requests per nominal minute, 24 background, 10,000 total/8,000 background per UTC day and 200,000 total/150,000 background per UTC month. The SQL rolling window is conservatively 70 seconds, allowing for the ten-second request-dispatch lease. Capture retains headroom at all three horizons. Price snapshots and explicit unsigned-build checks now use this same gate, with one bounded HTTP attempt each; capture marks remain unavailable when a request is refused. Unknown/interrupted calls never refund quota. These local ceilings are not an account-plan entitlement or billing guarantee, and cannot count another application's use of the same organization.

`peritus migrate` synchronizes the reviewed config policy as the table owner. Requests require its exact hash, and policy changes retain all prior usage, provider backoff and a latched pause. `Retry-After` and applicable reset/remaining headers are combined conservatively. Backoff applies to capture too; a wait beyond the original operation window forbids its retry. Invalid or implausibly long guidance latches a pause rather than retrying rapidly. Fixed category-specific database functions let collector/check identities reserve and finish only their own request category; neither can read candidate build payloads or reset policy/usage. Model/research/web cannot read these records or call the spend functions, and preflight checks function grants as well as table/column grants. The evaluator has quote-only operation access but its existing key-free environment contains no Jupiter/wallet settings; no new build service or CLI is enabled.

Prepared `execution/instructions.py` and separately pinned Jupiter/Pump instruction subsets now decode exact-input direct/shared v1/v2 route bytes and the reviewed PumpSwap Buy/Sell variants. Current v2 fixed account prefixes bind wallet, token accounts, mints, token programs, optional destination, shared authority and event/program addresses. Encoded amounts/slippage must match the frozen build; split/intermediate routes, unreviewed variants, platform/surplus fees and trailing bytes are rejected. V1 wire decoding is diagnostic only; its account layout is not admitted by the current analyzer.

The outer analyzer also decodes/binds approved ATA creation, owned WSOL setup with optional seeded account creation, initialization/sync, bounded compute instructions and wallet-directed WSOL cleanup. SDK fixtures independently check System/compute bytes and account lists. Explicit setup funding and the worst-case priority fee are checked against caller-supplied hashed limits; duplicate compute/setup operations, extra transfers, altered recipients/authorities and read-only privilege escalation are refused. Seed bytes are reported as hex, and large route quantities as decimal strings. See `config/research/instruction_review.json` for pinned ABI sources and the precise scope.

This analysis is **not complete instruction validation**. Base-token-program selection is still an explicit assumption. Remaining CPI account presence is only a necessary condition; owner/role order, vaults/fees/controls, actual balances, account absence/closure permissions, lookup-table contents, program deployment identity, implicit ATA/volume rent and full simulated effects need independent state proof. Its conservative integer output floor does not assert exact deployed router rounding. All account-state/CPI/simulation/instruction/fill/signing flags remain false. No build operation is promoted or financial result produced. Adding these unrelated execution IDLs no longer invalidates a committed native auditor; its actual three native schemas, decoder code and fee/token definitions must still match the frozen source exactly.

Prepared `execution/accounts.py` now gathers independent account evidence in five allowance-counted reads: mainnet genesis, confirmed anchor slot, pool discovery, one full core-state bank and one sliced program-metadata bank. The core bank includes actual build metas, independently discovered pool vaults, mint/fee state, wallet accounts and referenced lookup tables, capped at 100 addresses. It refuses larger sets instead of presenting multi-bank balances as atomic. Slots must be nondecreasing and span at most eight; the whole observation must complete inside ten seconds and the original quote window. Full account data is capped at 32 KiB and the canonical packet at 2 MiB.

The core review derives the canonical pool/creator, verifies vault identities/authorities/programs and reviewed mint/token controls, checks native account options and physical liquidity, and reuses the fee/control decoder. It independently supplies the base token program to outer analysis. Observed wallet accounts must belong to the wallet, be initialized/unfrozen without delegation or foreign close authority, and have consistent WSOL balances. Missing balances stay unknown; a sell needs sufficient observed units. Seeded WSOL must be absent; missing output/native accounts need matching setup. The explicit setup/priority fee balance check is only a lower bound; it does not account for every rent/network requirement.

Lookup-table owners, full contents and active/mature metadata must match the build's advertised tables; newly extended or deactivating tables are conservatively refused. Executable-program metadata is sliced to 36 bytes, with known loader ownership and upgradeable ProgramData PDA checked. This records metadata without downloading binaries and does **not** establish deployed bytecode identity or safe upgrade authority. The pinned source/layout review is `config/research/account_review.json`. These are trusted RPC observations, not cryptographic light-client proofs.

Migration 016 and `execution/probe.py` bind each private account packet/review to one successful frozen build. An ordinal commits before RPC; a shared wallet lock excludes builds/probes, consumes interrupted attempts visibly, and permits at most three technical attempts with persisted exponential jittered backoff. Review-code/schema identities and limits cannot change on retry. Completed and rejected reviews are immutable and never requery improved balances. Cached records include original limits/review hash and a fixed report `valid_until`; retrieval does not refresh freshness or authorize use. Packets remain evaluator-private in PostgreSQL/backups. No public packet route, build/probe CLI, new key exposure, timer or resident process is enabled.

The shared read-only RPC client now streams bounded uncompressed responses, rejects redirects, length errors, duplicate/nonfinite JSON and unsupported envelopes, and sanitizes provider/transport failures. Calls reserve persistent usage before I/O. Execution observations share the total/background allowance and an additional 400-call/day sub-cap; native collection keeps its existing allocation. The trusted evaluator is prepared to write only fixed coordinator state/counters through its existing boundary, while its current environment remains key-free. Its worker still cannot access RPC or the database.

Prepared `execution/transaction.py` compiles the frozen original blockhash/build into unsigned v0 using only independently verified lookup contents. It compares every resolved static/loaded key, merged privilege, ordered instruction account and byte with compiler output. One wallet payer and one all-zero placeholder signature are required; wire size is at most 1232 bytes and there are at most 64 unique accounts. A missing compute limit is inserted within the reviewed ceiling; a valid builder-provided limit is preserved and cannot be silently rewritten. Full candidate/message/wire hashes bind bytes, limits and source evidence. No keypair or signer is imported.

`execution/cpi.py` now binds the actual simulated Pump buy/exact-quote-buy/sell instruction account order and raw amounts to independent pool/mint/vault/fee state, direct/shared Jupiter authority, derived token accounts, normal/mayhem fee recipient, creator fee authority/ATA and volume PDAs. Existing transfer accounts need correct ownership/controls; missing initialization remains explicit pending evidence. This is one call's role/argument check, not approval of its child transfers or sibling calls.

Migration 017 and `execution/simulate.py` persist each private unsigned candidate, reviewed code/config identity and explicit network-fee cap before RPC. The separate unsigned-only transport checks original block height, requests the fee for the exact message and simulates its zero-signature wire with `sigVerify=false`, `replaceRecentBlockhash=false`, inner instructions and bounded post-accounts. All three reads consume the shared execution allowance. Slots must be nondecreasing within the original eight-slot span and finish within original account/quote validity. Equal simulation/core slot numbers are only equality evidence; pre-state bank identity and delta conservation are not claimed. Failed node results retain absent units/accounts as unknown. Arbitrary logs/error/return text is hashed, not published.

Actual compiled indices and stack ancestry must identify one bound depth-two Pump call below the swap. Every other inner instruction remains explicitly unreviewed. Node success plus one bound call is a **completed diagnostic**, not complete simulation validation. At most three technical attempts retain the same candidate/fee/review identities and persisted jitter; the shared wallet fence handles interruption/cancellation. Completed/rejected outcomes are immutable and returned after restart/restore without another RPC, new keys or refreshed validity. SQL guards enforce source/false-authority bindings and completion shape; private grants/preflight and backup checks cover the table. No build/probe/simulation CLI, service or new credential exposure is enabled. See `config/research/simulation_review.json` for the precise contract.

Remaining execution requirements include program binary/upgrade acceptance, complete nested CPI/recipient effects, rent/closures/native/token conservation, accepted final effects at the chosen compute budget, reviewed SOL/wSOL setup/cleanup and persistent shared shadow economic targets/cash/inventory reservations/recovery. Core-state and one-call binding are separate evidence: program-binary/CPI/instruction/effects/simulation/fill/signing/submission authority stays false. These diagnostics cannot enter Performance/qualification or authorize signing/submission.

Latest local verification: **508 tests pass**. Fifty-one new unsigned/CPI/simulation cases cover actual zero-signature wire/hash/privilege/lookup resolution, both trade sides, preserved compute limits, byte limits, role/recipient/amount attacks, exact-message fee/height/context checks, malformed or absent traces, unknown failed-node balances, immutable results, cancellation/wallet fencing, three-attempt bounds and spent RPC usage. SQL checks cover pre-I/O persistence, false-authority/source bindings, private table/column grants and actual isolated `peritus_test` dump/restore with no re-simulation or renewed freshness. Existing economic, account, source sandbox, quota, sealed-evaluation and recovery regressions pass. Wallet/program envelopes and simulation outcomes are synthetic fixtures; no live CPI/effect or bytecode acceptance is claimed. Official docs/source were retrieved for review, while financial/provider transports use stubs. No real quote, model call, mainnet RPC, production SQL/data write, signing/submission, deployment or restart occurred. The existing Starlette/httpx warning remains. The complete requirement/status ledger is [IMPLEMENTATION.md](IMPLEMENTATION.md).

## Concurrent execution-proof status — prepared source

Migration 018 adds private immutable program-bank observations, exact ELF/loader/ProgramData identity and upgrade-authority comparisons, bounded account reads under the shared RPC budget, deduplicated byte storage and lossless reconstruction. Permission/preflight and restore recipes preserve private byte/manifest ownership and checksum/false-authority bindings. Mechanical identity is not safe program behavior; real reviewed mainnet pins remain external acceptance.

`execution/rpc_evidence.py` normalizes optional same-execution simulation CPI/native/token/fee/loaded-address metadata against the unsigned candidate and observed post-account bytes. Official Agave parsers return address-based parsed instructions; parsed-semantic encoding is explicitly distinguished from original wire. Missing fields stay unknown/partial; failed all-null account responses do not imply zero balances. Fee and loaded writable/readonly order are cross-checked. `config/research/rpc_evidence_review.json` pins the reviewed official sources.

The parallel implementation session verified its private program/recovery slice with 326 focused tests and the subsequent RPC-evidence module with 59 pure and 239 execution/security regressions. The integrated local suite passed 634 tests; detailed policy-update verification is recorded in IMPLEMENTATION. Complete nested effect policy, rent/closure/native/token conservation, final chosen compute-budget simulation, trusted financial qualification and actual quote-shadow execution remain unfinished. All signing/submission/fill authority remains false; no deployment or production writes were performed.

## Current transfer/rent diagnostics — prepared source

The complete integrated suite now passes **742 tests**. Prepared
`execution/{observation,token_flows,native_flows}.py` add a same-simulation Rent
sysvar profile and scoped token/native balance equations. The original v0
candidate/message/blockhash/compute bytes are unchanged and no extra RPC is used.
Rent minima use observed protocol parameters. Token checks bind raw quantities,
controls, direct Pump recipient/direction and ancestry; native checks explain exact
fees, System funding, ATA rent/prefund deficits, WSOL movement and the full wallet
close refund. Every supplied account delta must match; balanced hidden recipients
and wrong rent/fee/refund/identity facts fail. Definite mismatches are immutable
private rejections; replay needs no fresh keys/RPC or renewed freshness.

Candidate/result-bound native observations now reconcile recognized initialization,
sync and close, including a transient WSOL account with no pre/post token rows.
Absent rows retain explicit uninitialized/closed states. Missing evidence and
unproved token/ATA/delegation/shared paths stay incomplete. The native equations
do not complete every lifecycle or all CPI
policy, AMM-owned initialization rent, AMM fee/output economics or final chosen
compute simulation. Real binary/runtime acceptance and the persistent SOL shadow
book remain required. All global effects/simulation/fill/signing/submission flags
stay false. No migration/service activation, production write or funded action
was performed. Source hashes, exact scope and verification are in
`config/research/simulation_review.json` and IMPLEMENTATION.md.

## Current CPI and trade-bound slice — prepared source

The complete locked integrated suite now passes **823 tests** (92.27s). Current
v1 Pump CPIs require exact SDK-defined pool-v2/buyback remaining accounts, configured
recipient membership, canonical WSOL ATA, privileges and token/native controls.
Opaque pool-v2 state retains an explicit unreviewed layout. Native proof covers
bound UserVolumeAccumulator creation/prefund rent from same-simulation post bytes;
allocation length is observed, and rent/input funding now have separate caps.

Actual recipient-bound transfers must also satisfy the frozen input/output
protections: positive bounded buy debit, exact sell debit, exact-base buy output
and all minimum outputs. Fees are included in actual input rather than charged
twice. A balanced ledger cannot substitute for those checks. Missing facts remain
incomplete; definite discrepancies are terminal private rejections whose replay
needs no keys/RPC or refreshed quote. The source/config review identity includes
these changes. Historical records, research schemas and migration 019 are preserved.

Exact AMM fee/curve arithmetic, remaining nested/shared CPI policy, final compute
simulation, accepted binaries/runtime and the SOL shadow/qualification path remain
unfinished. Every global execution/fill/signing flag remains false. No production
write, migration, service activation, real quote/model/mainnet RPC or funded action
was performed. Details and source hashes: IMPLEMENTATION.md and
config/research/simulation_review.json.

## Same-bank economics and ATA identity — prepared source

The latest locked integrated suite passes **908 tests** (94.23s). Prepared
`execution/amm_economics.py` compares actual source-bound transfers and reserves
with pinned v1 integer quote arithmetic. Pre reserves use the simulation's own
token vectors; current fee/mint bytes use its same-bank readonly post observations.
Dynamic tiers, mayhem supply, creator controls, signed virtual reserves, accrued
fee liquidity and actual post reserves are checked. Exact-quote buy uses its own
rounding path. Old core balances/fees are never substituted and fee costs are not
charged twice. Model disagreement is retained as terminal rejection without retry.

The result is explicitly `matched_model`; v1 pool-field preservation, intermediate
buyback split rounding, opaque controls and accepted deployed/native semantics
remain review dependencies. All global financial/effects/simulation/fill/signing
flags stay false. This code cannot qualify a strategy or create a shadow fill.

Contextual ATA creation, size-query and immutable-owner calls now bind exact
payer/owner/mint/program/target and frame order. Token-2022 post bytes must include
the supported immutable-owner extension. Every bound token role also needs the
correct actual owner/mint/program, even when its address and quantities reconcile.
Remaining fee/event/shared CPI policy, final compute simulation and the SOL shadow
book are unfinished. Source hashes and detailed evidence are in IMPLEMENTATION.md
and config/research/simulation_review.json. No production, migration, service,
credential, real quote/model/mainnet RPC, signing or funding action occurred.

## Scoped fee queries and self-events — prepared source

The latest locked integrated suite passes **937 tests** (98.74s). Strict pinned
PumpFees and Pump/Jupiter self-event decoding now checks exact bytes, ancestry,
authority accounts and available identities/amounts/rates. Definite disagreement
is retained as terminal rejection without refresh/retry. Decoding does not bind
every field's meaning: reserve timing, selected fee fields and router statement
semantics remain explicit review gaps. Events cannot replace balances or create
fills. Full CPI/effects/financial/signing authority remains false. Shared wallet
effects, final compute simulation and persistent SOL shadow accounting remain
unfinished. No production or funded action occurred.

## Shared-router wallet boundary — prepared source

The latest locked integrated suite passes **982 tests** (98.70s). Shared Jupiter
token funding/refunds/distribution now bind canonical wallet and intermediary
roles, program/owner, ancestry and phase. Net wallet amounts must match actual
bounded Pump amounts; gross funding stays within the order, and intermediary
starting balances must be preserved. Balanced dust subsidy/retention/sweep is
rejected and retained without better-result retry. Native cleanup can refund
only the wallet's WSOL, never the router authority's account. Missing balances
remain unknown. These scoped checks do not establish deployed router semantics,
full CPI/effects/financial acceptance or a fill. Final compute simulation and the
persistent SOL shadow book remain unfinished. No production or funded action.

## Explicit final compute diagnostic — prepared source

The latest locked integrated suite passes **1035 tests** (109.03s). Prepared
`execution/compute.py` creates a separate unsigned compute-v2 candidate from one
original v1 measurement. It uses integer ceil(120% measured units), capped by the
original limit, and records capped headroom. Only compute-limit quantity bytes
may change. Original build/candidate/result, blockhash, account/instruction order,
lookup resolution, limits and expiry remain bound; repeated optimization is
refused. A capped unchanged wire still needs its own fee query and simulation.

Additive migration **020_final_compute_simulation.sql** and `final_simulate.py`
store the derived candidate before RPC with the original measurement/review/fee
policy, wallet fence, execution quota, unchanged-window technical retry bound and
immutable terminal results. The final result reruns every scoped effect check.
Private permissions/preflight and restore guards cover this stage; tests include
actual isolated dump/restore, cancellation, retries and cached reuse without keys.
Original v1 schemas and policy migration 019 are preserved. No new CLI, timer,
service, production migration or activation is enabled. Complete accepted effects,
deployed/native semantics and persistent SOL shadow accounting remain unfinished;
all final/financial/fill/signing/submission authority flags stay false.

## Persistent SOL targets and cash reservations — prepared source

The historical reservation milestone passed **1097 tests** (120.54s). Additive migration
**021_shadow_reservations.sql** and `execution/shadow{,_operations}.py` prepare a
private append-only all-cash shadow reservation journal. A counted completed SOL
candidate, source checksum, frozen configuration, wallet and verifier hash bind
the root. Ranked causal targets share one 20% total budget. Pending entries from
earlier targets retain their rank, budget and clocks and consume shared cash/slots.
Exact integer budgets reserve network fee, rent and uncertain friction before
deriving raw quote input. Quote operation and reservation commit atomically;
concurrent or repeated requests cannot overspend or reset quotas/results.

Explicit release never silently expires or recycles an entry. Recovery replays
each immutable command/hash/projection; SQL independently enforces financial and
authority invariants. Tests include source/hash drift, direct SQL tampering,
private/stale-column grants and actual isolated database dump/restore. No CLI,
timer, model tool, production migration or funded process is enabled.

V1 remains the immutable reservation reader. Prepared migrations **035–045** add
the private v2 conservative modeled book in `execution/shadow_accounting.py`.
It maintains balanced raw-asset postings, held-plus-pending allocation, cash/rent,
unchanged holding clocks, full-position net liquidation marks, modeled costs/P&L,
flow-adjusted high-water mark, exact strict drawdown latch and durable exit retries.
Unavailable or stale marks become zero without liquidating inventory. A read-only
provider failure charges no invented chain fee; fixture-only landed failures test
modeled gas. Provider-origin rent refunds are refused until account evidence is
integrated. Retained builds keep their original request-start freshness window.

The root freezes the code/config review hash. Upgrade only through a reviewed new
book/source; do not rewrite an existing root or reinterpret its events. Retain its
original source for historical replay. `close_book` freezes a permanent receipt
only when no entries or held inventory remain; all later writes to it are denied.
The next `open_book` records that closed predecessor and serializes wallet-wide
admission, preserving exactly one active modeled book. Different books are
separate experiments; do not merge their P&L or treat a successor as funded latch
clearance. Recovery streams 64-event batches and verifies every transition and
terminal receipt. Bounds still refuse further writes; the future scheduler must
stop entries and drain before capacity, preserving stranded inventory if an exit
is unavailable. There is no new CLI, unit or timer. `record_accounting` is a private
mechanical interface, not a trusted strategy or prospective-admission service.
Its deterministic report remains `qualification_eligible=false` with every
execution authority flag false. Trusted live features, accepted effects, complete
prospective coverage and qualification/release integration remain unfinished.

For an authorized later rollout, follow the backup/install/preflight sequence at
the start of this runbook, apply migrations through 045 in order, reapply the
updated evaluator-only grants, run the data-boundary preflight and isolated
restore checker, then verify collection freshness. Preserve original migration
checksums and source archives. Code rollback does not authorize removing schema
or replaying v2 events through v1 code; retain backups and the reviewed compatible
reader. Production still has no authorization for these changes.

The evaluator needs the explicit `UPDATE(id)` grant on `shadow_book` solely for
PostgreSQL row locks. `shadow_book_permanent` still refuses every actual root
update, including id-only updates. Do not remove that trigger or broaden the
grant. Before upgrading a verifier, drain and close the old book using its original
reviewed source; retain that archive for historical replay, then open a successor
with the reviewed new runtime. Never erase inventory or rewrite the frozen review
hash to make an upgrade pass.

## Durable logical model requests — prepared source

The latest locked suite passes **1109 tests** (127.68s). The model router now uses
a dedicated PostgreSQL session lock across instances/processes, pre-I/O checks
and a connection-loss watchdog. Cancellation preserves unknown paid allowances.
Additive migration **022_model_operations.sql** prepares private logical request
identities and bounded cached structured results. A stable `operation_id` binds
the same input/profile/token/probe hash and policy; completed work reuses its
original result without keys or provider queries. Failed work cannot refresh.

Interrupted calls retain three original route slots, at most one fallback and
persisted jittered backoff; a checkpoint restart cannot reset that allowance.
Spend and terminal results are permanent; nonfinite costs and identity changes
are refused. Tests use mock providers and include independent pools, cancellation,
isolated lock loss, private permissions and actual test-database dump/restore.
No real model calls or production changes occurred.

The LangGraph runtime, approved tools, checkpoint/notes lifecycle
and serial research scheduling remain unfinished. No timer, daemon, model tool,
new credential grant, signer or funded process is activated by this source.
Migration 019 and the SOL/SQN financial policy remain unchanged.

## Bounded responses and a single schema correction — prepared source

This slice's locked integrated suite passed **1168 tests** (138.44s). Model and
release responses now stream under byte, encoding, length and total-time bounds
with redirects disabled. Strict JSON rejects ambiguity/nonfinite values and
invalid text/structure. Numerical usage is whitelisted; unknown billing retains
its allowance. Hidden reasoning and arbitrary provider text are not records.

An optional reviewed Pydantic response class freezes its schema/source identity,
validates strict JSON types and revalidates cached output. Additive migration
**023_model_schema_repair.sql** prepares one durable correction plan and one later
request link inside the original three route slots. Correction context contains
only the original task, trusted schema and sanitized error codes. It never echoes
invalid output or reasoning. Issued corrections cannot repeat after cancellation,
transport failure or invalid output; final-slot failures cannot add a new attempt.

Retry-After delta/date deadlines now persist through interruption. Long waits
defer without shortening the hint; oversized waits stop. Private permissions,
preflight and restore guards cover response/validation and correction identity.
Tests include actual test-database dump/restore and resumption of an unissued plan.
All paid responses are mocked; no production/model/service/funded action occurred.
Graph/checkpoints and serial scheduling remain unfinished; the next source slice
adds the fixed tools and private broker described below.
This validates structure, not strategy quality, financial acceptance or authority;
the SOL/SQN policy, zero capital and migration 019 are preserved.

## Typed tools and local broker — prepared source, 22 October 2026

Additive **024_research_tools.sql** prepares immutable fixed-call receipts,
scoped untrusted notes/source bytes, separate advancement proposals and anchored
run jobs. The locked integrated suite passed **1226 tests** (155.33s). No tool
accepts SQL, shell, a path, a wallet action or reserved-period
read. Configuration requests vary only reviewed signal parameters; financial
defaults and counted stability references remain frozen. Report reads require
their original publication checksum and source/config/dataset identities.
Proposals never write validation commitments, numerical gates or activation.

The model-side `ToolClient` talks only to an authenticated Unix socket. The
trusted broker keeps the evaluator pool and private artifact reads. Calls carry
a stable UUID; after unknown reply loss, retain that UUID and the exact request
to recover its committed receipt. New refresh reads need new IDs. Invalid inputs
are rejected, concurrent work receives a bounded busy response, and failures
return fixed codes without internal exception text. Shutdown cancels handlers
and rolls back incomplete effects before closing the server.

`deploy/peritus-research-tools.service` is prepared only: no Install section, a
separate review-marker condition, key-free evaluate.env, evaluator OS/SQL identity
and mandatory boundary preflight. It is not installed or running. Do not give a
model the evaluator environment, database pool, data-tree groups or private source archives.
The client is the interface. Local archives for queued sources stay pinned;
remote queued-source recovery and a serial source/dataset-preserving worker are
still required. Submission does not start compute. The graph, checkpoints,
Search/Fetch/context, scheduler, shadow settlement and qualification remain open.
Zero capital, SOL/total20%/strictDD<40%/SQN policy and019 remain unchanged.

## Original queued-job recovery — prepared source, 22 October 2026

Prepared migration **025_research_job_evidence.sql** and the manual-only
`research-job` coordinator now execute/recover one queued development or
calibration job. Original catalog, source, input map, dataset and run identity
survive a bounded retry. Complete output is adopted before compute; a sealed
result resumes publication without another attempt. A running job with sealed
output is exposed as `publication_pending`. The lock-holding backend also owns
atomic artifact/run/job publication, so its loss rolls back incomplete delivery
and stops the child. Manual research defers to unfinished queued work.

`deploy/peritus-research-job.service` is prepared only, without an Install section
or timer. It requires a separate review marker and passing access preflight,
uses key-free evaluator settings and retains resource/data-health/sandbox limits.
Nothing is installed, started or enabled. Unpublished source/input/output packets
stay locally pinned; their complete archive/cache/full-host recovery is still
required. Database restore with retained private files is covered. The graph,
checkpoints, continuous scheduler, review/UI and financial qualification remain
unfinished. Review scope: `config/research/job_review.json`.
The final locked integrated suite passed **1261 tests** (170.97s);32 new worker
checks include actual sandbox/guard-backend loss, original-data retry, atomic
publication rollback, evaluator privileges and isolated pending-result restore.

Prepared manual research now runs the exact archived source in private scratch,
rather than mounting a checkout that may have changed after freezing. It verifies
the source and dependency lock before compute; cancellation finishes bounded
restoration before scratch removal. This also applies to ordinary replay/study;
private chronological evaluation already pins its committed source. The change
does not supply queued-job dataset/retry recovery or activate a service.
The preceding kernel slice's integrated suite passed **1229 tests** (148.61s), including the
actual post-freeze checkout-mutation and restoration-cancellation regressions.

## Isolated inference — prepared source, 22 October 2026

Prepared migration027 persists budget-denial deadlines through restart/restore
without consuming a paid request slot. Original provider backoff, three route
slots, one fallback/schema repair and unknown charges survive. The agent uses
InferenceClient with a stable operation UUID and literal reviewed contract name;
it receives no provider keys, private model pool or native artifact access.
Only trusted peritus_model receives model.env and narrowly audited model tables.
Do not connect the graph by expanding agent/evaluator privileges.

The manual-only peritus-inference.service requires /etc/peritus/inference-approved,
separate SQL/OS identities and a passing boundary preflight. No timer or install
enablement exists. Deployment, provisioning and marker creation remain unperformed.
Replies are bounded untrusted proposals with false qualification/trading flags;
failed/unavailable/retry states must retain the same operation ID and inputs.
Do not replace an interrupted/budget-waiting request with a fresh ID.

Focused checks121 passed; full integrated **1325 passed** (195.26s), including real
isolated DB fence loss/restore plus mocked model transports. Review and boundary:
config/research/inference_review.json; research/inference_{wire,client,broker}.py.
Next work follows GOAL.md's collection-first finite checklist, including delayed
manual-start validation dates. No provider, production or funded action occurred.

## Retention and restoring local cache

Prepared **026_research_job_archive.sql** registers nine original job files with
fixed restore paths, content hashes and delivery status. Source is registered at
submission; catalog/inputs/sealed outputs follow their trusted coordinator
transactions. The separate `job-archive` tree is readable only by collector and
evaluator through `peritus_job_archive`; jobs/requests remain private. The updated
deployment recipe does not widen those directories through published-data chmod.
No deployment, group change or service restart was executed for this work.

The existing archive batch reserves bounded capacity for private job delivery.
Attempts persist before I/O; verified identical bytes reuse one private object.
Read-back verifies full length/SHA and refuses overrun/truncation. Large files use
the reviewed SDK multipart path with one8MiB upload worker; scoped multipart/list/
resume permissions require deployment acceptance. No real COS call was made.

The prepared root-only exact restoration command is:

```sh
sudo /opt/peritus/app/.venv/bin/peritus hydrate-research-job <job-uuid> --phase source --name source.tar.gz
sudo /opt/peritus/app/.venv/bin/peritus hydrate-research-job <job-uuid> --phase assignment --name catalog.json
sudo /opt/peritus/app/.venv/bin/peritus hydrate-research-job <job-uuid> --phase input --name rounds.jsonl.gz
sudo /opt/peritus/app/.venv/bin/peritus hydrate-research-job <job-uuid> --phase output --name decisions.jsonl.gz
```

Repeat for each missing registered name. It uses the original DB record and
verified private object key, never another catalog or computation. Corrupt
surviving bytes are retained for inspection. Private restores preserve the public
research parent permissions. Local tests delete original private files, restore
the actual test database, hydrate an empty replacement data directory from mock
objects and resume sealed publication without another attempt. Actual deployed
host recovery, runtime availability and bucket policy still need acceptance.

Old verified staging objects can leave disk under the existing age/batch bounds.
Private bulk rounds/decisions need a completed job and all nine files verified;
small receipts and recently hydrated files remain. Unverified, unfinished, corrupt
and orphan copies stay pinned; no permanent object expiry/deletion is added.
Input audit checks actual compressed growth plus two future copies above the
capture disk floor; it stops before accepting partial data and never shortens
the original catalog. Review: `config/research/job_archive_review.json`.
The final locked integrated suite passed **1283 tests** (180.28s), including20 new
archive/resource cases and two additional access-preflight drift cases. These
are local implementation/recovery checks with mocked object storage.

Application activity lasts 7 days, routine summaries 14 and error diagnostics 30. Unresolved issue context is protected through resolution plus its retention period. These are structured application records; the host's system journal follows its existing system policy. Permanent research, decisions, manifests, provider-spend and future financial records are not TTL data. No automatic COS deletion is configured by Peritus; do not add lifecycle expiry to its permanent evidence prefixes.

The actual bucket lifecycle was queried on 20 October 2026: COS returned `NoSuchLifecycleConfiguration`, so no bucket lifecycle expiry was configured at that check. Recheck after cloud policy changes; a local retention setting does not override a bucket lifecycle rule.

Raw/normalized market data and completed run files remain in checksum-verified COS. Identical research contents use one `peritus/research/objects/<sha256>` object; manifests retain each run's logical file name. Older remote keys remain authoritative. Local caches normally keep 28 days. Under the 20 GiB artifact-cache target or free-space pressure, market copies older than eight days can be evicted in bounded hourly batches. That minimum protects the current seven-day audit plus settling grace. Archived bulk run inputs/decision files can leave local disk after 28 days; small reports, specs, source bundles and manifests stay local. Open receipts, active work, unverified uploads, corrupt copies and symlinks are never evicted. Failed bulk scratch is disposable after seven days; its idea/trial/error/source/config records remain.

The root-only restore command retrieves the original bytes, checks size/SHA-256, restores ownership atomically and pins the cache copy for 24 hours. For a market artifact, use its artifact UUID; for research, use its run UUID and registered file name:

```sh
sudo /opt/peritus/app/.venv/bin/peritus hydrate-artifact <artifact-uuid>
sudo /opt/peritus/app/.venv/bin/peritus hydrate-artifact <run-uuid> --name rounds.jsonl.gz
sudo /opt/peritus/app/.venv/bin/peritus hydrate-evaluation <evaluation-run-uuid> --name rounds.jsonl.gz
sudo /opt/peritus/app/.venv/bin/peritus hydrate-evaluation <evaluation-run-uuid> --name rounds.jsonl.gz --private
```

It reads the existing root-only backup COS configuration and performs fixed parameterized local database operations as postgres. The key-free database helper holds the research/retention singleton throughout lookup, streaming transfer and presence update. Another serial task causes refusal. Provider/wallet keys never enter command arguments. Hydration preserves original observation clocks and does not backfill a gap from new chain state. The current audit expects assigned source files locally; hydrate archived inputs before replay. A failed checksum preserves existing evidence and publishes no replacement.

Prepared evaluation retention requires all eight released artifacts to have matching verified content-addressed COS identities, plus publication age greater than 28 days. Only `rounds.jsonl.gz` and `decisions.jsonl.gz` are evicted, from both public and completed-attempt private copies, in bounded batches. Migration 014 separates public/private presence metadata from permanent identity. Existing public files and both bulk copies are checked before deleting any copy of a packet; recent hydration pins each copy for 24 hours. Small source/spec/catalog/manifest/acceptance/report files and every SQL fact remain. Unreleased, delivery-pending and unsuccessful evaluation assignments stay pinned; their original inputs are necessary for exact retries and are not disposable failed development scratch.

`hydrate-evaluation` accepts each of the eight registered file names, requires a released artifact with a matching verified archive, and maps private input/output paths from immutable run/attempt facts. Public copies belong to evaluator/data with `0440` files and `2750` directories; private copies belong to evaluator/evaluator with `0400` files and `0700` directories. Symlink parents, path escapes, wrong remote keys and existing corruption are refused. Restoring a completed published packet never creates a new financial attempt or trial; intentional archived bulk absence is accepted on repeated evaluation. Missing small evidence requires explicit hydration. No new computation may replace a lost result.

An unfinished technical retry can recover missing frozen inputs by re-auditing only the original SQL-bound catalog using the committed source and original native bytes. All five reconstructed hashes/lengths must equal the once-frozen input map before any missing file is restored. Surviving files are verified first; changed audits or existing corruption remain technical failures, with no new catalog/dataset or silent overwrite. Native/source caches must first be present or operator-hydrated by their original identities. A completed financial result always takes the publication/recovery branch before this code: missing completed decision logs are never regenerated by another calculation.

Recovery verification uses an actual custom PostgreSQL dump/restore restricted to `peritus_test`, an in-memory verified-object archive and an empty replacement data tree. It verifies original catalog/spec/source/dataset/result identities, disclosure, guards, zero capital and one completed attempt after hydration. This is released-evaluation recovery evidence, not a production/cloud/full-host or funded recovery acceptance. A frozen assignment cannot be recovered when both original native files and their remote copies are absent; retain its original evidence and private packet.

## Evidence, verification and archives

Discovery observations start unverified, with no accepted chain time/slot/pool. The verifier reads successful migration transactions, authenticates invoked Pump/PumpSwap logs, derives canonical pool/authority PDAs, validates supported quote mints and records source/decoder identity. Unknown versions, absent receipts and unsupported migrations remain unverified.

Receipts are fsynced before projection. Raw `.open` files survive until sealed gzip JSONL evidence, its checksum manifest and registry projection commit. Restart replay is idempotent; corruption blocks recovery and stays on disk. Already registered archive files are not re-read on every restart.

Verified graduations receive chain time **and** the later evidence receipt time (`verified_available_at`). Normalized graduation Parquet retains the raw artifact identity/hash. Files publish atomically before database manifests; repeated replay verifies their content. These files are registry evidence, not full swap/state histories or a backtest dataset.

Current capture infrastructure caps: 25,000 read-only RPC calls/day, 800,000/UTC month, eight verification attempts/observation, eight receipts/batch, 15-second verification polling, 200 active SOL-quoted pools, 50 extra candidates/round, 60-second snapshots and a 20-second round deadline. Caps count requests, not billing credits, and can leave discoveries provisional. Request usage is persisted before the call. A cap pause remains visible; changing it requires reviewing the provider allowance. Low disk pauses collection and chain evidence writes. Required remote evidence is never automatically pruned; only verified local cache copies follow the retention policy above.

COS archive verifies every upload through streaming read-back SHA-256 before marking it remote-verified. Stored remote keys are authoritative; older discovery objects retain their earlier dated layout. New artifacts preserve the local relative path under `peritus/`. The minute timer drains batches of up to 20 artifacts, sized above the current evidence production rate. Pending uploads remain local.

Snapshots read each pool, two vaults and mint from one RPC bank per pool, retain slot differences across batches, global/fee-account bytes and reference SOL/USDC marks. Token controls/extensions and signed virtual quote reserves are preserved. `spot_quote` is a marginal pre-fee reserve price, not an executable quote. Actual `available_at` is the completed round time; `due_at` is only its scheduled sampling label. Whole-round raw receipts, normalized state/admission/mark files and database projections commit idempotently. Pool selection uses physical SOL quote capital and recorded mint tie-breaks, not approved strategy criteria. The quote-mark key is scoped to the collector for read-only Price API use; no wallet address/key or model key is passed.

Snapshots cannot infer exact trade volume, distinct buyers or order flow. Missing rounds and failed active pools produce explicit gaps. Later observations end gaps without repairing old states. No interpolated or backdated state is published. A collector restart or missed discovery remains a separate reconciliation gap. The seven-day observed-cohort gate has not elapsed. An old collector/verifier update is marked stale; failed database reads display unavailable data. Historical, shadow and funded P&L stay unavailable until their implemented tools produce evidence. Model spend is displayed separately and includes conservative/unknown-charge reservations.

## Backup and restore

Nightly research-stage dumps run at about 02:20 UTC / 10:20 Shanghai. Trigger and validate one:

```sh
sudo systemctl start peritus-backup.service
sudo bash /opt/peritus/app/deploy/restore-check.sh
```

The restore check verifies the latest dump's SHA-256, restores into disposable `peritus_restore_check`, asserts the schema, permanent-library protection and disabled/zero-capital control, reports restored idea/variant/trial/review counts, updates its manifest and drops that test database. Other local identities are denied CONNECT during this ACL-free inspection. If evaluation migrations are present, it also requires enabled immutability/once-only guards, consistent released result/artifact/disclosure identities and cache-presence metadata. Migration 015 adds quote/gate guards and exact reconciliation of request records to persistent daily/background usage. Pending delivery is allowed and is not called a complete archive. This does not prove restored deployment ACLs; a real replacement host must reinstall reviewed ownership/permissions before service identities connect. It never restores over `peritus`. Dumps/manifests under `/var/lib/peritus/backups` are postgres/root-only. Manifests distinguish `remote_verified` from `restore_tested`; both must be checked. Dumps and corresponding manifests upload to COS when verification succeeds. Continuous WAL, five-minute recovery targets and funded recovery drills remain funded-readiness work.

## Development and deployment

21 October source progress: the research protocol quote layer is implemented locally, **not deployed**. It is the first dependency of portfolio replay, not completion of Phase 2. `engine/amm.py` models PumpSwap v1 exact-base buys/sells and maximal budget-constrained buys in raw integer units. Each quote includes fees, the selected pre-trade market-cap tier and changed reserves. Subsequent hypothetical trades against that bank must use the returned reserves. Accrued fee buckets are excluded from spendable quote capital; signed virtual reserves price the curve. Mayhem supply, creator-rate overrides, buy/sell disable flags and buyback's inclusion within protocol cost are explicit.

New frozen inputs use manifest schema 2. The audit re-decodes retained global/fee/pool account bytes and adds `execution_program` per round and `execution` per observation. `acceptance.json` adds `execution_quote_review` counts/reasons for all observations and selected observations. Missing program state or fee accounts remain unavailable; no global or hardcoded fee fallback is assumed. Cashback, holder-reward and unknown nonzero account tails remain unsupported. Different account banks retain their own slots and must be within the reviewed 150-slot bound. Review identity hashes bind the source, schemas and pinned SDK/document references in `config/execution_review.json`. The source raises the streaming compact-input bound from 2 to 8 GiB uncompressed: a measured hour used 19.3 MB for 8,707 observations, projecting about 6.4 GiB at the 300-full-state seven-day ceiling. This is a byte bound, not a RAM allocation; the 768 MiB service/600-second worker limits and 10 GiB disk floor remain enforced. Oversized input still fails before publication. No migration or collection-policy change is required; older raw/normalized artifacts are re-audited without rewriting them, and old research outputs retain their original bundles/schema.

Protocol quote support never sets `execution_ready=true`. Current screens still have `execution_pnl=null` and cannot qualify strategies. The subsequent source slice implements the one-book cash/reservation/position ledger and delayed timed-exit replay described above. The later comparison/stress slice above adds registered budget-matched references and mandatory scenarios. Exact exposure-matched net cohort excess, calibrated costs, accepted history and sealed evaluation remain next. These source slices install no transaction route, signer, autonomous scheduler or funded configuration.

Local verification on 21 October: 103 tests passed, including official SDK numerical examples, real mainnet fee-config decoding, integer rounding, tier boundaries, reserve conservation, budget limits, creator overrides, fee buckets and input-size rejection. A read-only audit of 61 production rounds (00:42–01:42 UTC / 08:42–09:42 Shanghai) checked 8,707 raw/normalized observations with no missing minutes or unverified source archives. All 7,747 supported observations passed hypothetical same-bank buy/sell math checks; 899 holder-reward and 61 cashback observations remained unsupported. These checks establish accounting/input correctness, not historical trade outcomes or discovery completeness. No production records or services were changed. The only suite warning is the existing Starlette/httpx deprecation.

Source: `/home/ubuntu/peritus`. Deployed root-owned source: `/opt/peritus/app`. Service users cannot edit deployed code or read root-owned env files directly; systemd passes only their required environment values. Setup generates peer-authenticated local database roles and internal paths.

Pinned server setup: uv `0.13.3`, managed CPython `3.13.16`, Caddy `2.11.7` with official checksum, PostgreSQL `18.6`, Ubuntu Bubblewrap `0.11.1`. Application dependencies, including NumPy, are locked in `uv.lock`. Development and production screen checks require the host's `bubblewrap` package and supported unprivileged namespaces; do not disable host security globally to accommodate a failing sandbox.

```sh
UV_PYTHON_INSTALL_DIR=/opt/peritus/python uv sync --locked
.venv/bin/pytest -q
sudo bash deploy/install.sh 43.156.23.137
```

Tests reset only isolated `peritus_test` owned by role `ubuntu`; any other database name is rejected. Tests use mocks and public-chain fixtures, never live credentials or signed transactions. Checks cover auth/CSRF/expiry/rate limits, migration integrity/zero-capital constraints, crash/dedup/corruption, archive checksums, provider formats/fallback/spend, read-only RPC allowances, genuine/forged migration evidence, real account snapshot decoding, stale/future/empty-state admission, missing rounds and Parquet replay availability/provenance. Research fixtures check future-data independence, retained missing/empty-vault outcomes, current-registry isolation, causal endpoint timing, degenerate residuals, identical frozen outputs inside/outside the actual sandbox, credential/network/filesystem isolation and authenticated checksum-verified report downloads.

Registry/retention tests cover permanent-record guards, completed-evidence immutability, concurrent trial-slot limits, temporal purging, stale/sparse/incomparable selection, replacement hysteresis, unresolved-incident protection, remote-verified cache eviction, hydration integrity and shared COS objects. Production verification also restored an actual archived cache file byte-for-byte and restored the permanent library from its verified database dump. No live transaction was signed or submitted.

Deployment stops owned services before replacing source, installs locked dependencies, checks immutable migrations, reapplies narrow grants, refreshes scoped credentials, validates Caddy and restarts services. Collector restarts create coverage gaps; they do not prove recovered continuity. A failed migration/config step stops the deployment. Do not modify already applied migration files; add the next migration.

Backend/HTTP integration, real HTTPS access, narrow permissions, restart and isolated local restore are verified. Browser screenshot/visual QA is still outstanding.

| Runtime path | Purpose |
| --- | --- |
| `/etc/peritus/lab.env` | Dashboard hash/session secret and local settings; root-only |
| `/etc/peritus/collector.env` | Collector local settings, COS and Helius; root-only |
| `/etc/peritus/research.env` | Research role and only the two model keys; root-only, no resident research service |
| `/etc/peritus/evaluate.env` | Manual screen coordinator's local database/settings only; no provider/model/wallet keys |
| `/etc/peritus/checks.env` | Explicit integration checks' keys and public wallet; root-only |
| `/etc/peritus/backup.env` | Backup/COS fields; root-only |
| `/etc/peritus/credentials/pending-wallet.json` | Inactive keypair; root-only; no signer exists |
| `/var/lib/peritus/raw/pumpportal` | Provisional migration receipt evidence |
| `/var/lib/peritus/raw/helius` | Read-only migration transaction evidence |
| `/var/lib/peritus/raw/helius_snapshot` | Whole-round snapshot/admission/fee/mark evidence |
| `/var/lib/peritus/normalized/pool_snapshots` | State/price observations with actual availability clocks |
| `/var/lib/peritus/normalized/pool_scout` | Coarse quote-vault observations with real source slots and clocks |
| `/var/lib/peritus/normalized/pool_activity` | Exact-pool vendor rolling volume, buy/sell counts and coverage states |
| `/var/lib/peritus/raw/helius_reconciliation` | Authenticated global state, signature pages, receipt/cursor evidence |
| `/var/lib/peritus/normalized/capture_admission` | Point-in-time selection inputs, exclusions and policy identity |
| `/var/lib/peritus/normalized/quote_marks` | SOL/USDC reference marks and freshness state |
| `/var/lib/peritus/normalized/graduations` | Checksummed, provenance-linked registry Parquet |
| `/var/lib/peritus/research/runs/<run-id>` | Immutable frozen inputs, source/config/data identities and computed artifacts |
| `/var/lib/peritus/research/.staging-*` | Unpublished bounded dataset work; failed evidence retained for inspection |
| `/var/lib/peritus/backups` | Database dumps and recovery manifests |
| `/var/lib/peritus-proxy` | Persistent ACME certificate state; proxy-only |

The authenticated status API is `/api/status`; `/healthz` exposes minimal health and disabled trading status. Do not expose app port 8000, PostgreSQL or runtime private files publicly.

`peritus_data` grants the collector, research coordinator and dashboard read access to closed public-market/research artifacts. Only their owning service can write its data directories; open receipt segments remain private. The compute mount list does not expose these shared host directories or unrelated runs.


## Refined collection checks

`config/application.toml` owns the `sol-depth-activity-followup-v2` capture contract. Liquidity entry/retention is 5/3 SOL, age at most seven days, 200 research slots and 300 full-state slots including 90-minute outcome leases. Activity exclusion requires age at least two hours, 30 minutes of continuous fresh low observations, and both 1h volume < $500 and 5m volume < $100. Unknown vendor coverage never means zero.

The dashboard's snapshot collector status exposes actual full-state count, protected leases, scouts, RPC calls, scout/full-admission backlogs and activity attempts. Check `scout_backlog`, `capture_capacity` and `activity_unavailable` issues before extending the universe or claiming volume coverage. The detailed cohort is not all post-graduation memecoins. Minute history starts only at actual capture and warmup must accumulate before strategy eligibility.

Reconciliation runs in the collector every 15 minutes. Its public authority comes from the on-chain Pump global account, not a supplied wallet constant. Signature pages and receipts are archived. Only a completely traversed readable/unambiguous interval closes a discovery gap. Unavailable receipts remain recorded. A later migration no-op is resolved only by an authenticated earlier canonical creation proof for that mint/slot; other unproved receipts stay pending. An empty later poll cannot erase unresolved evidence. Global background limits preserve canonical verification and native sampling. Missing historical account states remain absent.

Migration 007 only adds latest-state scout/activity/follow-up projections. Do not rewrite already applied migrations, original receipts or v1 reports. After deployments, inspect at least two completed v2 rounds, exact-pool vendor observations, reconciler status and COS read-back completion. Run a frozen dataset audit spanning both versions to establish replay compatibility; mixed policies still cannot qualify as one consistent seven-day capture.


20 October 2026 verification: the refined contract passed 84 automated tests, authenticated HTTPS checks, a live 312-round mixed-policy integrity audit and checksummed COS delivery of all seven research artifacts. An updated dump passed isolated restore. Current live follow-up slots include legacy dust temporarily; those leases expire normally rather than dropping historical outcomes at the policy transition. An initial reconciliation counter repair re-decoded all three retained source receipts and compared their hashes and verified graduation slots: ten repeated migrate calls had earlier creation proof, while one remained unresolved. Its source hashes and decoder identity are retained in `provider_cursor.details.legacy_repair`; original evidence is unchanged.

Live verification also caught RPC error -32015 on a v1 receipt. Both transaction readers now request numeric maximum version 1, preserve its inline-account/config JSON and reject unknown versions. A real v1 response was checked before deployment; the permanent regression suite covers v0-to-v1 account resolution and unknown-version rejection.


Final collection audit, 20 October 2026, 23:31 Shanghai: 337 consecutive minute rounds with zero missing minutes; the last-hour 61-round raw/normalized audit checked 11,805 observations with zero invalid selected states, missing selected prices, unsupported selected controls or source-slot regressions. All 61 currency marks were valid and all checked refined fee accounts were present with expected owners. Current research membership was 59; 58 had fresh usable 5m/1h vendor volume and one remained unknown. No research activity, scouting, full-admission or archive backlog was overdue. A fresh live COS read-back matched its registered SHA-256; authenticated HTTPS checks and 85 automated tests passed. Discovery history still had a bounded pending queue and unresolved receipts; this is an observed-cohort integrity check, not a claim of complete chain coverage or trading readiness. Research activity refresh now has priority over liquid scouts and temporary follow-up coins. Status distinguishes fresh vendor activity from usable 5m/1h volume and alerts on overdue research refreshes. Missing vendor fields remain unknown. This scheduling refinement preserves the v2 universe/filter contract and recorded historical availability; it does not change trading authority or retroactively fill old data.
