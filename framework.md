# Peritus system framework

Decision date: **20 October 2026**. Status: **foundation complete; discovery and canonical graduation verification running; minute snapshot capture running; strategy research and trading remain incomplete**.

Peritus is a 24/7 quantitative research lab for long-only post-graduation Solana memecoins. Cross-sectional ranks select a concentrated top-N list, typically 3 or 5 names, with strategy-defined planned holding periods of 5–60 minutes. No short leg, leverage or whole-bucket portfolio is part of the strategy. This document is the implementation authority; [README.md](README.md) is the entry point. User requirements define scope. Vendor documentation supplies integration facts. Dataset-bound experiments establish performance.

**Finish engineering while forward data accumulates; operate collection-only until manual research enablement.** Build complete vertical paths over deterministic tools, including the bounded agent and disabled funded components. Engineering completion does not require a profitable strategy, live allocation or future market evidence. The 22 October completion/cleanup contract is [GOAL.md](GOAL.md); canary and scaling remain separately gated.

Current status: foundation and collection are deployed; deterministic research, private native evaluation and unsigned execution proofs have further locally prepared code. The SOL/rank-allocation/SQN policy described here is implemented locally and requires separate deployment acceptance. The autonomous LangGraph loop, accepted quote-backed shadow, full financial qualification, funded signing/submission and capital activation remain incomplete. See README and IMPLEMENTATION for evidence; local test success is not live acceptance.

Decision update **21 October 2026**: the operator approved SOL reserves/accounting, a default **20% total** normalized token allocation, **DD <40%**, numerical SQN selection and a combined three-day untouched/quote-shadow stage following 14/7 development/validation and bounded 21-day recalibration. These replace superseded financial defaults; no production deployment or funded authority is implied.

Rollout update **22 October 2026**: finish and verify the approved local system, prioritizing unattended capture, then close the engineering goal. Collection-only operation keeps autonomous research/model work and trading disabled while essential health, integrity, archives and backups continue. Research requires manual enablement plus 14 usable audited development days; uptime is insufficient. Report engineering, deployed collection, research-data and live-trading readiness separately. This is a requirement, not a claim that the current deployment already implements it.

## 1. Mission and operating boundary

Peritus researches long-only, post-graduation canonical PumpSwap SOL-quoted memecoins. Strategies rank a point-in-time cohort and select one to five tokens, normally three or five, with frozen 5–60-minute planned holds. No leverage, shorts, bonding-curve sniping or other chains.

The trading account is funded and held in **SOL**, including unused capital. The operator keeps separate USDC reserves outside Peritus. Native SOL is the account numeraire: measure strategy net returns, SQN, NAV and drawdown in SOL. USD marks are optional contextual reporting, never a reason to insert a SOL/USDC conversion or manufacture trading cashflows. Holding SOL carries dollar exposure; the token allocation limit does not bound the dollar loss of the whole SOL account.

Default token allocation is **20% of current account NAV in total**, shared by all held positions and pending/reserved buys. Each strategy freezes its normalization method. Default descending linear rank weights allocate a top-five list in proportions 5:4:3:2:1, approximately 6.67%, 5.33%, 4%, 2.67%, 1.33% of NAV; top three uses 3:2:1. Fees/rent consume the entry reservation; a separate SOL cash floor protects operations. Missing opportunities leave their allocation in SOL. Rankings fill vacancies without resetting held positions or creating overlapping portfolios. This supersedes equal per-position dollar budgets and the former 10%/2%/5% exposure constants.

One account, one funded strategy and one serial cash-and-position book. The model proposes bounded configurations and analysis; reviewed deterministic code owns signals, calculations, accounting, gates and future signing. The graph cannot execute generated code, inspect untouched results, edit deployed source or authorize funding. No model call is needed for an approved numeric strategy to keep running.

Trading remains disabled and authorized capital remains zero. The user approved research defaults and documentation alignment, not deployment, wallet activation, signing, transaction submission or a funded envelope. Any future small canary requires exact operator activation; scaling requires separate approval.

## 2. Fixed technology stack

| Responsibility | Selected implementation |
| --- | --- |
| Host and supervision | Existing Ubuntu server; systemd services/timers; locked installs |
| Python application | Python 3.13, `uv`, Pydantic configuration and tool schemas |
| Research workflow | LangGraph with PostgreSQL checkpoints; one scheduler, one active research task |
| Operational state | Local PostgreSQL 18; explicit SQL migrations and service-scoped roles |
| Research calculations | Polars, NumPy/SciPy, Parquet; embedded DuckDB for partitioned queries |
| Remote storage | Tencent COS native SDK; project-scoped prefixes and credentials |
| Discovery | One free PumpPortal migration feed, verified on chain |
| Live market data and RPC | Helius Free standard batched account reads; minute snapshots; bounded verification/reconciliation |
| Historical acquisition | One scoped Bitquery export; supplied exports accepted through the same validation path |
| Transactions | Node.js 24 LTS, TypeScript, Solana Kit; Jupiter v2 `/build` only |
| Submission | Helius Sender SWQoS-only; bounded fees and one outstanding transaction |
| Signing | Separate local signer process and Unix socket; same TypeScript package as executor |
| Dashboard | FastAPI/Jinja2, small local browser assets, one owner login, Caddy HTTPS |
| Operational visibility | Database status, structured logs, systemd, one alert destination and external heartbeat |

Install components in the phase that first needs them. Node, the executor, and signer are not prerequisites for collecting data. Surfpool is an on-demand transaction test tool before funding, not a resident service.

### LLM contract

| Route | Base URL | Request model |
| --- | --- | --- |
| DeepInfra | `https://api.deepinfra.com/v1/openai` | `deepseek-ai/DeepSeek-V4.1-Flash-1017` |
| DeepSeek official | `https://api.deepseek.com` | `deepseek-flash`, verified as the 1017 release |

**Every LLM role uses DeepInfra first and official DeepSeek as fallback**, including separate-context review. Both routes must serve DeepSeek V4.1 Flash 1017. The router permits at most two primary attempts and one fallback attempt. Authentication/credit failures skip repeated primary attempts; rate limits/transient failures use bounded delay; malformed request/configuration errors stop rather than being hidden by fallback. No other provider/model is authorized.

| Profile | DeepInfra `reasoning_effort` | Official `reasoning_effort` | Maximum output tokens |
| --- | --- | --- | --- |
| Routine classification/formatting | `low` | `low` | 2,048 |
| Research/analysis | `high` | `high` | 8,192 |
| Final source/release review | `max` | `max` | 16,384 |

POST `/chat/completions` with Bearer authorization, nonstreaming JSON-object output and explicit JSON instructions. DeepInfra sends `temperature=1.0`, `top_p=0.95` and the named effort. Its current OpenAI-compatible gateway rejects numeric efforts with HTTP 422; use the tested gateway contract. Official DeepSeek sends `thinking={"type":"enabled"}`, `top_p=0.95` and the named effort; omit temperature and penalties ignored in thinking mode. Output caps include reasoning, and `finish_reason=length` fails the task. Future tool-call conversations must retain returned reasoning content in the provider conversation; the current router handles single structured completions only, not a tool loop. Reasoning text is never shown as dashboard evidence.

Verify DeepInfra's pinned public model metadata and the official release changelog before paid requests. Official `deepseek-flash` is a rolling alias: block that route when the latest Flash release differs from 1017 or cannot be verified. Returned alias identity alone does not prove an immutable release. Store release-source hash/time, requested/returned identity, request hash, usage and cost basis. Research-run output artifacts are added with the research engine. If neither route verifies the permitted release, pause model work.

Reserve conservative input/output costs in PostgreSQL before each request. Default infrastructure caps are $10/day and $150/UTC month, shared across retries/fallbacks. Provider estimates are recorded as estimates; official usage uses conservative token-rate ceilings. Transport uncertainty or missing billing usage retains the reservation. Successful smoke checks do not enable recurring agent calls. See [DeepInfra's model API](https://deepinfra.com/deepseek-ai/DeepSeek-V4.1-Flash-1017/api), [official thinking mode](https://api-docs.deepseek.com/guides/thinking_mode/), and the [official API contract](https://api-docs.deepseek.com/api/create-chat-completion/).

Use a fresh review context with the specification, exact artifact, and deterministic results. Same-model review has correlated errors; evaluator results decide acceptance. Review new source and release finalists, not every parameter-only trial. One shared retry limit and spend budget covers generation, repair, fallback, search, and review.

## 3. Scope discipline and landscape decisions

### Why LangGraph is the selected research runtime

[LangGraph checkpoints](https://docs.langchain.com/oss/python/langgraph/persistence) save research-task context. Peritus's own records own experiment outcomes, orders, and approvals. Keep one small graph: propose -> validate -> run -> evaluate -> record. No nested agent teams, dynamic agent spawning, generic autonomous shell, hosted LangSmith, or second workflow runtime.

Hermes/OpenClaw provide ready-made assistant capabilities; PydanticAI is another valid agent library. Peritus selects explicit application-owned research stages and integrates its quant tools once. The tradeoff is initial integration work. LangGraph supplies orchestration, not alpha, model intelligence, or transaction safety. Keep the quant engine independent of it.

### V1 scope cuts

| Earlier complexity | Final decision |
| --- | --- |
| Full multi-worker job queue, leases, fencing, generic outbox | One serial scheduler, persisted run records, a singleton lock, idempotent result publication |
| Custom factor expression language/compiler | Versioned strategy configuration selecting reviewed Python calculations; no new DSL |
| Large mandatory entity catalog | Add phase-specific tables for actual queries and constraints; structured manifests hold report detail |
| Jupiter plus independent direct PumpSwap execution | One Jupiter `/build` path; no automatic route failover in v1 |
| Offline database emergency transaction journal | One PostgreSQL trading ledger; database failure stops signing |
| Multiple funded strategies and virtual fill attribution | One funded strategy, one shadow challenger; no portfolio allocator |
| Separate private control API, bearer token, and CLI | One authenticated FastAPI application and shared control handlers |
| Many dashboard screens and automatic narrative reports | Three pages showing stored status, evidence, and P&L; deterministic summaries |
| Standing Dune/wallet enrichment services | No additional resident services; one bounded public rolling-metrics fetch runs inside the existing collector |

No Redis, Kafka, Temporal, Kubernetes, MLflow, vector database, plugin bus, Rust indexer, local LLM, or separate analytics server. Borrow ideas from RD-Agent/Qlib without installing a second quant platform. There is no preselected future migration to these systems.

A new dependency, service, abstraction, or schema split requires: a current failure/bottleneck, measured evidence, the smallest proposed change, its maintenance cost, and an acceptance check. “For future scale” is insufficient. Deferred items are not implementation requirements.

## 4. System structure and authority

Run these application services, added by phase:

| Service | Responsibilities | First needed |
| --- | --- | --- |
| Collector | Discovery, decoding, tracked market state, coverage, raw segments and archival | Collection |
| Lab | Dashboard, authenticated controls, serial research scheduling, LangGraph, evidence catalog | Dashboard; research loop added later |
| Strategy runtime | Shared feature/portfolio/risk logic, shadow or funded targets, position protection | Shadow |
| Executor | Quote/build/simulate, submit admitted intents, confirmation and reconciliation | Shadow quotes; funded submission later |
| Signer | Independently validate approved intents and transactions; hold the dedicated key | Funded setup |

PostgreSQL and Caddy are infrastructure. Experiments, historical evaluation, exports, backups, and restore drills are bounded subprocesses or systemd tasks, not separate resident services. Use one Python package and one TypeScript package with executor/signer entry points; no microservice per conceptual box.

Run the lab with one ASGI worker and one scheduler task; no production auto-reload or scheduler in every web worker. Model/provider I/O is bounded and asynchronous; compute stays in the supervised subprocess so dashboard requests remain responsive.

```text
PumpPortal + Helius -> collector -> Parquet/COS + PostgreSQL
                                      |             |
                               research/replay <-> lab -> HTTPS dashboard
                                      |
                               reviewed release
                                      |
                         shadow/funded strategy runtime
                                      |
                          risk -> executor -> signer -> Solana
                                      |
                         reconciliation -> PostgreSQL ledger
```

Research can create proposals, bounded runs, notes, and reports. It cannot write evaluator verdicts, read the holdout, modify deployed code, activate capital, or access the signer. Experiment subprocesses receive assigned read-only data and a writable run directory, with no network, secrets, or production database access. Trusted evaluator code publishes results after validating run identity and hashes.

Collector, lab, live runtime, executor, and signer have scoped OS/database permissions. Only the signer reads the key file. Only the operator activates releases, increases risk/capital, deploys source, or clears a latched risk stop. Pausing research leaves held-position monitoring running.

## 5. Universe, discovery, and market-data contract

### 5.1 Point-in-time universe

Identity is mint address and program/pool address. Maintain every observed graduation, including rejected, untracked, dead, and unsellable tokens. Graduation requires a successful migration and verified canonical tradeable pool. Store slot, chain time, observed time, creator, quote mint, provenance, and protocol version.

| Initial funded screen | Policy |
| --- | --- |
| Lifecycle | Pump-origin canonical PumpSwap pool, 30 minutes to 7 days after graduation |
| Quotes | Canonical SOL/wSOL settlement; explicitly supported setup/cleanup and pool programs |
| Observations | At least 30 continuous tracked minutes and the factor's complete lookback |
| Token controls | Revoked mint/freeze authority; supported token program/configuration; unknown controls/extensions block entry |
| Liquidity | Frozen SOL depth, participation and cost limits; no separate unapproved USD liquidity floor |
| Activity | Snapshot baseline requires usable reserves and complete sampled history. Volume/unique-buyer gates require a separately acquired observable data source; they are not baseline requirements |
| Freshness | Verified state no older than 60 seconds; no unresolved coverage gap |
| Execution | Supported buy/sell route and bounded cost/impact at proposed size |
| Cross-section | At least 20 eligible names with complete required features; otherwise no entry |

These are proposed policy constants awaiting operator decisions, not measured alpha or funded authority. Record holder/creator concentration and liquidity-withdrawal controls; exclude known pool/program accounts from holder counts. Unknown economically active token controls or unsupported reserve-withdrawal behavior block entry. Token-2022 requires an explicit extension allowlist; see [Solana extensions](https://solana.com/docs/tokens/extensions). Liquidity, signer count, and vendor risk scores do not establish safety or genuine independent ownership.

The first 30 minutes after graduation remain a research extension using the same engine, not a second collector or live strategy. Its experiment must freeze a shorter warmup, feature history, and decision cadence. No fabricated 30-minute lookbacks for a two-minute-old pool. Initial funded eligibility stays unchanged until a separately validated release is approved.

### 5.2 Snapshot-first collection

**V1 captures snapshots, not every swap.** Start with price momentum/reversal, sampled return volatility, age, reserve liquidity and liquidity changes. Rank every five minutes from observations that were actually available. No high-frequency feed is required for those features. Exact volume, distinct buyers, trade-size distribution and order flow are unavailable from account snapshots. The bounded vendor activity observations below widen the research dataset without a transaction stream. A reserve change does not identify whether swaps, liquidity deposits or withdrawals caused it.

1. One [free PumpPortal migration connection](https://pumpportal.fun/data-api/real-time/) discovers candidates. Helius `getTransaction` verifies successful Pump migration instructions and authenticated canonical PumpSwap pool creation. Derive/check authority and pool PDAs and retain raw evidence. Receipt time is not backdated to chain time. Unknown receipts/layouts remain provisional. Reviewed official definitions and decoder/source hashes identify the interpretation. Every 15 minutes, reconcile bounded finalized history for the withdrawal/migration authority decoded from the authenticated Pump global account. Preserve signature pages, receipts, cursors and acquisition times. A fully traversed readable interval can close a discovery gap; ambiguous or unavailable receipts cannot. Missed historical account states remain missing.
2. Each minute, use [standard `getMultipleAccounts`](https://solana.com/docs/rpc/http/getmultipleaccounts) to read the pool, both vaults and mint. These four related accounts share one bank/slot; different batches retain their individual slots. Preserve token controls/extensions, pool flags, signed virtual quote reserves and raw integer balances. Retain current global/fee-account bytes, not a fabricated fixed fee. Contextual SOL/USDC [Jupiter reference marks](https://developers.jup.ag/docs/price) record arrival times and source slots; missing/stale marks stay missing and are never executable quotes.
3. Initial scope is verified canonical SOL-quoted PumpSwap pools from graduation through seven days old. Keep every discovered mint and verification outcome permanently, including dust, excluded, dead and unsupported coins. Other quote/DEX/age cohorts are outside this dataset. Older stored history stays usable; the age limit stops new routine scouting, not archival retention.
4. **Broad scout:** recheck only the physical SOL quote vault of inactive known pools on a ten-minute target. Check oldest overdue pools first, up to 500 vaults per minute; learn at most 20 new pool/vault layouts per minute. Scouting uses at most the requests left after protecting full observations. Backlogs and actual clocks are visible; ten minutes is a target, not invented coverage.
5. **Detailed cohort:** admit at **5 SOL physical quote depth**, retain an incumbent down to **3 SOL**, and require supported native token controls. These deliberately loose capture thresholds are separate from funded entry requirements. Unknown extension/control states remain registered, with raw evidence, and do not enter the tradable research cohort. Rank by observed physical quote capital, then mint. Admit only from a fresh full pool/vault/mint read, never a stale scout. Up to **200 research pools** receive full one-minute state. The age floor is zero so young-token research and warmup remain possible; the proposed funded minimum age stays 30 minutes.
6. **Activity:** the same collector fetches the free [DEX Screener token-batch endpoint](https://docs.dexscreener.com/api/reference), at most 60 mints/two HTTP requests per minute, targeting five-minute refreshes. Fetch exact canonical-pool matches for the detailed cohort and liquid scout candidates. Active research coins have priority over follow-up/scout candidates; refresh the oldest within each class first. Expose fresh activity coverage, usable 5m/1h volume coverage and overdue research refreshes separately. Record raw responses, arrival times, 5m/1h/6h/24h USD volume and buy/sell counts, price changes, vendor liquidity/price/FDV/market cap and pair creation time. Missing fields stay null. After two hours of age, exclude persistently quiet coins only when **both 1h volume < $500 and 5m volume < $100 for 30 minutes**, with observations at most 15 minutes old and no freshness break in that quiet streak. Missing/stale metrics never mean zero and never exclude a name. Fresh activity can restore eligibility. These are vendor rolling estimates, not exact on-chain volume, distinct traders or wash-trade proof. Never derive disjoint bars by subtracting overlapping snapshots. Website/social/profile text is not fetched separately or used as an instruction.
7. **Outcome reserve:** keep full minute observations for **90 minutes after the last research selection**, including below-floor, unsupported, empty and seven-day-aged-out pools. The full-observation budget is **300 pools**, including the 200 research slots. Protected outcomes take priority; stop new admissions when their reserve is full. A future funded runtime must pin held inventory until resolved; the 90-minute research lease does not liquidate a position or end accounting.
8. Preserve every candidate's observed selection inputs, source/arrival clocks, inclusion/exclusion, quiet streak, outcome lease and policy hash. Normalized `pool_snapshots`, `pool_scout`, `pool_activity` and `capture_admission` separate full states, coarse scouts, vendor observations and membership evidence. The old `sol-physical-quote-depth-v1` policy and artifacts remain immutable and replayable; the new `sol-depth-activity-followup-v2` contract creates a new dataset version. A strategy must use the same point-in-time capture contract in testing and operation. Do not substitute today's largest pools for historical membership or silently merge incompatible policy windows.
9. Seal a whole round only after raw evidence is durable, then commit latest-state/admission projections and Parquet manifests. `available_at` is actual completed-round time, not the scheduled minute label. Related accounts share one RPC bank; different batches retain their slots. Native fields include raw and virtual/effective reserves, mint supply/decimals, controls and pool flags, LP state, fee-account bytes, reference SOL/USDC conversion, USDC reference price, physical quote depth and reference FDV. Returns, sampled volatility, drawdown, ranks and liquidity changes derive from this causal history. Reference FDV is supply times marginal price, not circulating market cap or realizable liquidation value. Vendor metrics retain their own earlier acquisition clocks. Failed/missing/unsellable observations are explicit; later prices never fill a historical hole.

Infrastructure caps: **25,000 RPC calls/day, 800,000/UTC month**, shared by collection. One shared four-request/second start gate covers the collector's RPC clients. Limit each minute round to **15 RPC calls and one attempt**; reserve native full observations and shared fee/config state before scouts. Background verification/reconciliation receives at most **2,500 calls/day**; reconciliation's subset is at most **800/day**, with up to eight receipts per 15-minute poll. A full 15-call/minute schedule plus the background maximum is 24,100 calls/day. Optional vendor requests have separate bounded deadlines; unavailable metrics cannot abort native snapshots. Helius's selected standard methods cost one credit and Free includes 1M monthly credits. Upgrade only for measured coverage/reliability needs; no purchase or automatic top-up. See [Helius credit rules](https://www.helius.dev/docs/billing/credits).

Do not collect the full swap stream, social firehose, holder histories or every account update. This dataset supports price/liquidity/age/sampled-volatility signals and observed vendor volume/activity signals. Exact independent-wallet breadth, trade-level imbalance and intraminute stops require separately acquired data before those hypotheses can be tested. Current-state RPC and today's rolling vendor metrics cannot reconstruct earlier missing inputs. Quote-backed finalist observations and execution-aware replay remain required before funded promotion.

Minute snapshots are sufficient for sampled-factor research. They do not establish intraminute path, exact execution, every fee transition or fills. Funded promotion still needs conservative cost/impact modeling, observed executable quotes, token-control support, and forward shadow/live evidence. Held-position monitoring can sample a small held set more frequently without streaming the entire universe. Discovery coverage gaps and missed account snapshots are distinct; current-state RPC cannot retroactively repair a missed bank state.

### 5.3 Events and clocks

Snapshot records contain source/decoder/policy identity, account addresses and owners, context slot and commitment, raw balances/decimals, virtual/effective reserves, token controls, quote-mark evidence, sampling due time and actual availability/receipt time. Related account slots are recorded, not replaced with a fictional global simultaneous slot. Optional transaction-derived datasets additionally require signatures, instruction/log identity, actors, integer amounts and transaction ordering. Missing fields/clocks remain explicitly unavailable.

`available_at` is when an observation became usable at the required commitment. Every join and factor uses `available_at <= decision_time`. Preserve transaction/instruction ordering; unknown ordering receives conservative simulation treatment. Deduplicate economic actions across router and pool views; signature alone is not a unique swap key.

Transaction readers explicitly request integer `maxSupportedTransactionVersion=1` and accept legacy/v0/v1 raw JSON layouts. V1 uses inline accounts and preserves `transactionConfig` in the raw receipt; unexpected versions/layouts remain unsupported. Creation proof accepts authenticated program logs or Anchor self-CPI events with the correct event-authority PDA. Repeated migration no-ops resolve only against an earlier verified creation for that mint/slot. See [Solana transaction versions](https://solana.com/docs/core/transactions/versioned-transactions) and [Anchor events](https://www.anchor-lang.com/docs/features/events). Before execution, implement v1 resource/priority-fee semantics explicitly; this reader update does not add signing or trading.

Save arrival evidence from day one. Historical data without receipt clocks uses a declared lag model, never invented live timestamps. See [Solana commitment](https://solana.com/docs/rpc).

### 5.4 Historical acquisition and acceptance

Collect the native minute snapshots from day one. This is the canonical future observed-cohort dataset. Historical backtests consume the same point-in-time feature contract at the strategy's decision cadence; they do not require every market swap when the strategy uses only snapshots.

Forward collection is the default acquisition path. To accelerate retrospective work, request one bounded recent **24-day** export plus required feature warmup, only after accepting a provider sample and scoped quote. Older history is useful for diagnostics, not a mandatory waiting period or a substitute for recent unseen evidence. Request one-minute prices/reserves/liquidity, decimals, observed universe/graduation membership including dead coins, arrival/lag assumptions, supported pool/fee state at modeled entry/exit times, and SOL/USDC marks. A vendor can derive these from trades internally; Peritus does not need a permanent trade stream to consume the export. [Bitquery bulk data](https://bitquery.io/datastore/datasets) is a scoped export candidate, not an active subscription or approved purchase. No historical vendor is contracted yet. Record source/query/license, exclusions, slots, schema, cost and checksums before accepting files.

Acceptance requires:

- Point-in-time membership and dead/illiquid outcomes retained; no present-day list substituted for the old universe.
- Sampled prices/reserves and graduations cross-checked against independent chain evidence. Fee/token semantics support the modeled execution; unknown state is never invented.
- Explicit coverage, sampling, missingness, acquisition timestamps or declared historical lag assumptions. New data cannot fill earlier decision inputs silently.
- Reproducible baseline versus comparable eligible tokens, with conservative costs/impact and forward quote-backed shadow evidence before promotion.

Candles can support preliminary factor exploration. They do not prove executable returns or intraminute exits. Unknown fees/depth/control state blocks funded promotion. Extend forward collection rather than placing real trades to obtain missing research evidence. Trade-level history/streaming is an optional additional dataset for a named mechanism that requires it, not the prerequisite for every snapshot alpha.

The implemented native-data audit reads a consistent database catalog, checks every raw/Parquet checksum and parent identity, re-decodes financial/token state from raw account bytes, and replays selection from recorded candidates. It never joins today's registry to reconstruct historical membership. It records missing rounds, invalid/uncaptured states, controls, currency marks, discovery gaps and unverified archives. The seven-day observed-cohort capture flag requires a continuous seven-day span, one admission policy, usable selected states/marks and remotely verified source artifacts. New scout/activity and quantitative projections are checked against their raw round evidence; current screens carry vendor fields but do not yet use them as factors. This flag establishes sample continuity; it does not establish complete chain discovery or executable-history acceptance. Execution readiness remains false.

The native audit reviews mint and both vault bytes against pinned official Token-2022 layouts. It validates base lengths, mint padding, account type, complete TLV bounds and duplicate IDs. Supported mint extensions are metadata pointer (18) and token metadata (19); the supported vault extension is immutable owner (7). Metadata mint identity and bounded Borsh lengths are checked; metadata URIs are never fetched or used as instructions. Metadata update authority changes metadata, not transfer approval. Mint/freeze authorities, frozen/delegated vaults, external vault-close authority and mint/base-vault program mismatches block compatibility independently. Unknown IDs, transfer fees/hooks, pausable/nontransferable/confidential/delegate/amount-changing extensions and malformed layouts remain explicit unsupported states. Supporting another economic extension requires reviewed calculations and fixtures first.

Review output is derived from original account evidence at audit time. Raw artifact checksums bind the complete account bytes; the compact frozen dataset adds extension IDs and reason codes without duplicating full metadata or account reviews every minute. The deployed bounded streaming freeze accepts at most 2 GiB of uncompressed compact input. The current quote-bearing source allows 32 GiB of streamed uncompressed input: the measured density projects about 6.4 GiB for seven days at the 300-full-state ceiling and about 19.2 GiB for the required 21 observed days. Memory, compressed-file, runtime and protected disk/copy admission limits remain independent. Earlier 2/8-GiB source bundles retain their original bounds. The bound never permits an unbounded in-memory dataset. Historical raw/normalized projections and prior run artifacts stay unchanged. `controls_reviewed` means the supported technical transfer semantics were checked, not a rug-risk endorsement or execution readiness. The screen excludes unsupported formation states, and later unsupported entry/exit states retain unavailable outcomes. Missing authenticated canonical migration proof remains provisional and excluded; reconcile retained receipts and discovery gaps without inventing membership or retrying unlimited requests.

## 6. Storage, reproducibility, and accounting

### 6.1 Storage responsibilities

PostgreSQL owns operational state, run results, controls, approvals, orders, and accounting. Parquet holds high-volume market data; COS stores verified archives and immutable evidence. DuckDB is an embedded per-job query tool, not a second database service.

Write closed compressed segments and Parquet partitions by dataset/date/hour, not one tiny file per token. Publish manifests after checksums and row/slot bounds pass. Corrections create new versions. Use partition pruning, streaming calculations, one compute thread, and bounded spill; see [Polars streaming](https://docs.pola.rs/user-guide/concepts/streaming/) and [DuckDB resource guidance](https://duckdb.org/docs/current/guides/performance/how_to_tune_workloads).

### 6.2 Incremental schema and state ownership

| Phase | Persisted records required |
| --- | --- |
| Foundation/collection | Control/settings, market registry, coverage/cursors/admission history, artifact manifests and upload status |
| Research engine | Candidate/variant lineage and run specification/status/results |
| Agent/dashboard | Research notes/sources, activity/issues/usage; library-owned checkpoints and login sessions |
| Funded setup | Immutable releases/activations, order intents/reservations, transaction attempts, asset ledger, position/exit state and reconciliation evidence |

This is a responsibility map, not one table per noun. Add a table only when a phase needs its constraints or queries. Keep detailed fold metrics, reports, and frozen configurations in versioned JSON/Parquet artifacts referenced by the run; do not normalize every metric, plan field, or note into a new entity.

Use typed schemas for JSON payloads and explicit SQL constraints for event identity, run identity, intent identity, signatures, quantities, and authority. Avoid both an enormous up-front schema and unvalidated catch-all records for money.

**State has one owner:** candidate/run records own research stage/results; LangGraph checkpoints own only task context; the trading ledger owns actual cash/fills; positions are reconciled projections; controls own latched stops; activations own funded authority. The dashboard reads these records rather than maintaining a separate progress state machine. Pending uploads/alerts use status on their existing records, not a generic event bus/outbox.

Each reproducible run records source/dependency hashes, dataset manifest, universe/features, strategy configuration, split/cost model, seeds, and evaluator version. Generated model output is retained; regenerating identical model text is unnecessary.

Current factor runs freeze seven artifacts: `manifest.json`, `spec.json`, `source.tar.gz`, `rounds.jsonl.gz`, `acceptance.json`, `report.json` and `decisions.jsonl.gz`. The source bundle contains reviewed Python, configuration and the dependency lock; bootstrap/runtime secrets are excluded. A dataset/configuration/source identity deduplicates completed results. Technical failures retain their evidence and are distinct from insufficient observations. The trusted coordinator owns database publication; the archive task updates delivery status only. Reports are password-protected and verified against their registered checksum on download.

### 6.3 Portfolio ledger

Use raw integer token units and decimal money. Record swaps, network/DEX fees, tips, rent, deposits/withdrawals, transfers, and corrections in a double-entry asset ledger. Confirm fills from transaction metadata and account deltas, never quote output or submission acknowledgements. Failed landed transactions still incur fees. Refundable rent remains locked capital until recovered.

The local development replay implements balanced raw-asset transfer postings, cash reservations and locked rent for one simulated book. Its initial capital is a simulated deposit excluded from P&L. Native SOL books have no reference conversion. Fixed landed-attempt fees and a lumped refundable setup balance remain research assumptions, not chain transaction effects. Keep this simulated ledger distinct from the future financial ledger confirmed from actual receipts. Missing/unsupported liquidation state gives inventory and its rent zero risk value while preserving their units.

Reconcile SOL, wSOL, USDC, token accounts, pending reservations, and rent. Unexpected movement stops entries. Deposits/withdrawals do not count as profit or reset drawdown. One funded strategy owns the wallet's trading P&L; no virtual live allocation or internal-crossing system in v1.

## 7. Alpha research and portfolio construction

### 7.1 First research program

Complete **liquidity/age-conditioned momentum** first: do trailing SOL token returns, after removing their cross-sectional relationship with age and physical depth, rank future executable returns after costs? Compare against cash, equal-weight eligible tokens, and simple momentum at equal exposure. A fitted market-beta residual is a separate extension; the initial feature does not estimate beta.

The implemented development screen freezes a 15-minute lookback and label horizon, 30-minute continuous warmup/minimum age, five-minute UTC decisions, at least 20 eligible names, and a fixed top 3 selection. Configuration accepts `direction=long_only`, `top_n` from 1 through 5, and a 5–60-minute horizon. Percentage-bucket selection and short directions are rejected. Scores are OLS residuals of trailing log SOL pool returns against an intercept, standardized `log1p(age_minutes)` and log physical SOL quote-vault depth in the current eligible cross-section. Rank-deficient/ill-conditioned controls skip the decision; they never silently substitute another feature. Plain momentum selects the same number of names. The full-cohort equal-weight statistic is a diagnostic benchmark, not a traded basket. Old percentage-bucket development reports remain immutable legacy evidence. Current exact parameters exercise the tool; they do not authorize entry/sizing/risk settings.

Every formation input must have actual availability at or before the decision and be at most 120 seconds old. Missing minute history or changed capture policy prevents formation. USD marks are optional for native SOL features; legacy USD features still require their currency marks. Endpoints use the first available snapshot at or after decision plus 15 seconds and then at or after entry observation plus 15 minutes, each within a 90-second tolerance. Actual endpoint times are retained. Future capture membership never filters previously formed cohorts. Missing/invalid/empty-physical-vault outcomes remain explicit; recent labels are right-censored. Any missing matured label suppresses aggregate descriptive means. A zero-recovery scenario is a separate stress, never observed P&L.

The screen reports gross sampled endpoint returns and descriptive rank IC against fixed-cohort equal-weight and simple-momentum comparators. It does not model orders, fees, gas, impact, cash or NAV and cannot promote a strategy. It emits no Sharpe, p-values or statistical acceptance. Before seven-day capture and 100 complete decisions it reports `insufficient_evidence`; after those gates it remains `exploratory_only`. All exposed observations are development data and cannot be reused as an untouched holdout.

Only after the full replay/shadow pipeline works, test order-flow breadth as the next incremental feature. Liquidity retention, reversal, early-graduation attention, and creator/wallet history stay in the research backlog. Do not build wallet clustering, supervised ranking, or a factor zoo to start.

Separate mechanism, measured feature, portfolio rule, and execution policy. Parameter changes are variants of one hypothesis, not independent discoveries. Record every evaluated variant and its causal lineage.

### 7.2 Strategy configuration and shared calculations

Materialize one-minute observations; initial decisions occur every five minutes. Start with reviewed calculations for returns, age/depth residuals, safe arithmetic and cross-sectional ranks. Add volatility, market-beta or flow/breadth calculations only for an active hypothesis. Missing required history excludes a name; later data cannot fill it retroactively.

A strategy is a schema-validated configuration selecting feature names, lookbacks, score weights, universe policy, fixed top-N limit, entry filter, 5–60-minute planned holding/exit rule and sizing. Direction is always long-only. V1 supports a single feature score or bounded weighted sum. **No expression compiler, plugin loader, dynamically imported model code, or live arbitrary Python.** New calculations require reviewed source, economic correctness fixtures, and normal deployment. The agent can propose new mechanisms/source changes without gaining deployment authority.

Replay, shadow, and funded operation call the same reviewed Python feature/portfolio/risk functions. Only data, clock, and execution adapters change. No separate TypeScript signal implementation.

### 7.3 Required hypothesis specification

Freeze before testing: mechanism and falsifiers; exact strategy configuration; dataset/universe/feature/cost identities; primary horizon and metric; chronological split; baselines; planned coarse variants and maximum trial budget. Cap: **10 configurations per idea/batch**, including failed trials and final revisions. Repeating an unchanged configuration on new observations does not consume another configuration slot, but creates new evidence. PostgreSQL serializes trial reservations before compute; display-name changes cannot reset a registered idea's allowance. Related adaptive follow-ups remain in its permanent lineage. New calendars advance by at least seven days and cannot overlap their reserved holdout periods. No fine-step search or repeatedly extending a failed batch's budget.

The agent writes configuration and analysis. The trusted engine runs calculations. V1 does not execute agent-generated Python. This removes a code-generation/review/repair loop from routine factor experiments while keeping a reviewed source-extension path.

### 7.4 Deterministic portfolio policy

Use a fixed top-N list (1–5), a frozen 5–60-minute holding horizon and one serial account. Recompute ranks every five minutes by default. Existing positions and unresolved buys occupy slots; ranking again does not open another top-N vintage.

The default `native_sol_rank_budget_v2` model uses SOL cash and exact integer lamports. The **aggregate entry allocation budget is 2,000 bps of causal current liquidation NAV**. Normalize the selected ranked list using `linear_rank` by default; supported alternatives are `equal_weight` or `positive_score`, fixed in the configuration before testing. Positive-score normalization gives no allocation when every score is nonpositive; it never silently falls back. Individual integer reservations round down. Keep skipped allocations in SOL rather than concentrating them in other names.

Before reservation and again before a simulated fill, count pending entry cash plus the greater of retained entry cost and current conservative recovery for each holding. Failed/zero-marked inventory still consumes its retained basis. Do not release a slot or risk allowance merely because an exit failed. Maximum operation and physical-depth limits may reduce actual fills below targets. Existing positions are not automatically resized when ranks change. Appreciation can take existing market exposure above the entry budget; stop adding risk when the budget is exhausted. The 20% policy describes admitted capital at risk, not a guaranteed continuously rebalanced exposure or a bound on SOL/USD loss.

Use the same native accounting, weights, budgets, costs and drawdown rule in development, validation, stresses, final calibration and forward shadow. Compute conservative liquidation NAV, keeping unsupported/unsellable inventory at zero recovery while retaining its units and rent. Drawdown must be **strictly below 40%**; at or above 40% latch new entries off, cancel pending risk and schedule bounded reduction. A restart or new day cannot clear a funded stop. The separate former 2% daily-loss and 5% drawdown proposal is superseded; no additional daily-loss number is adopted by this change.

The legacy USDC conversion engine exists only to read/test explicit historical configurations and frozen source. It is not a second active default. No old report or source artifact is rewritten.

### 7.5 Early-graduation research seed and position lifecycle

Prior operator experience supplies a young-PumpSwap attention/momentum hypothesis: choose a high-ranked young token, enter a small position, sell original-unit fractions on a schedule, and monitor a quote-based stop. Historical profitability is operator-reported; the examples supplied rule structure rather than a verified fill ledger.

Preserve the mechanism, not the old absolute sizes, wide slippage tolerances, browser selectors, parsing quirks, or timer constants. Test entry score and exit policy separately, comparing one timed exit, staged exits, and rank exits with identical entries and full costs. Proprietary screener-rank replication requires original point-in-time ranks, membership, profile state, and arrival evidence. An on-chain proxy is a different hypothesis; swap history cannot recreate an opaque rank. Do not build a browser scraper for it.

Use the same collector and replay engine for an early-age policy once the baseline works. Record available history; freeze cadence, warmup, reentry/cooldown, and exit clock. Pair age is not automatically verified graduation age.

Timed exits, when first required, persist fill time, original/remaining units, due actions, realized cash flows, and pending intent. Serialize stop/timed/rank triggers against reserved inventory; resume due work after restart. Define whether a stop concerns remaining inventory or whole-trade P&L after partial sales. Missing balance is unknown, not zero; a submitted sell is not liquidation. Monitoring must not block on research or slow browser/HTTP work. No independent exit-scheduling service is required.

## 8. Validation protocol and promotion gates

### 8.1 Testing ladder

```text
data audit -> signal diagnostic -> native SOL portfolio replay
-> 14-day bounded development -> frozen 7-day OOS
-> bounded recalibration on all 21 days -> freeze one finalist
-> three fresh future days combining untouched test and quote-backed shadow
-> separately authorized small live canary -> separately authorized scaling
```

The signal screen is gross sampled-price evidence. The shared portfolio engine models protocol fees, impact, delays, cash reservations, setup rent and failed/unsellable inventory. Neither a successful screen nor a positive simulated NAV is an executable-fill result. Network fees and rent remain declared assumptions until observed. SOL books make no SOL/USDC conversion. Surfpool/unsigned simulation can test interactions but cannot prove historical landing or profitability.

### 8.2 SQN, chronological stages and bounded optimization

The primary reference/ranking score is **net trade-return SQN**:

`SQN = sqrt(N) × mean(net completed-trade return) / sample standard deviation(net completed-trade return)`.

A trade return uses net SOL profit, including its entry/exit costs, divided by executed entry notional. One position round trip is one observation; partial fills/exits do not create extra independent trades. Zero variance, fewer than two observations or nonfinite inputs produce unavailable SQN, not infinity. It is not traditional risk-unit/R-multiple SQN and does not establish a confidence level. Concurrent tokens, repeated tokens and common market moves create dependence. Report whole-account net P&L, failed-attempt costs, retained inventory, drawdown and performance across UTC days alongside the score.

| Stage | Frozen default numerical rules |
| --- | --- |
| 14-day development | SQN >= 3; net SOL P&L > 0; at least 100 completed trades across 20 mints; DD < 40% |
| Seven-day OOS | No optimization; SQN >= 3/sqrt(2), approximately 2.12132; net SOL P&L > 0; at least 50 completed trades across 10 mints; DD < 40% |
| Final calibration | After a passing OOS, choose a robust configuration using the 14 development days plus seven actual validation days, within the original ten-configuration allowance; no new search budget |
| Three-day combined untouched shadow | Freeze exact source/configuration first; three full future UTC days; net SOL P&L > 0; at least 20 completed trades across 10 mints; DD < 40%; accepted quote-backed execution and operational checks |
| Weekly continued eligibility | Initially qualified unchanged rules; latest seven days SQN >= 3/sqrt(2), at least 50 completed trades across 10 mints, positive stressed SOL return and positive last-three-day SOL return; DD < min(approved limit,40%); evidence <=36 hours old |

Each stage also needs observations on at least three UTC trade days and positive aggregate net trade returns on at least 60% of observed trade days. This is a simple distribution check, not a dependence correction or significance claim. Sparse/incomplete evidence is `insufficient_evidence`; numerical failure is `rejected`; infrastructure failure is `technical_failure`. Retire the current research attempt without deleting the idea or negative results.

Predeclare a small coarse grid. Choose the best SQN among configurations whose two registered neighbors have positive SQN and each retain at least 80% of the candidate SQN, with comparable evidence. A single sharp optimum cannot win. All configurations, fixed references, failures and final revisions share **at most ten trials**. Use exact counted identities; no hidden searches, fine-step optimization, cosmetic resets or automatic allowance increases.

The sqrt(2) threshold adjustment approximates half as many opportunities with comparable trade frequency/distribution. It is a policy heuristic. Thresholds, sample floors, daily-distribution check, neighbor ratio and switching margin live in versioned configuration. Freeze each batch policy and retain its hash. Future policy revisions may use accumulated forward evidence; they do not change the verdict of an existing failed batch or make consumed data untouched.

Freeze the selected configuration/source after the complete 14-day development results are available and before seven actual future untouched validation days begin. Startup after two weeks of collection and delayed research must both work. Calibration uses the 14 development days plus seven actual validation days, excluding any intervening gap. Propagate those actual bounds through commitments, exports, jobs, evaluation and disclosure guards; do not backdate a freeze. Prepared migrations031–034 and the actual-interval contract implement this versioned correction locally. Fixed-v1 commitments/results retain their original immutable readers; actual prospective dates govern new native-SOL work. Local evidence and remaining lifecycle/deployment acceptance are recorded in IMPLEMENTATION.md under GOAL.md.

Recalibration consumes the original validation data as development evidence for the final version. The final configuration's independent evidence is its subsequent three-day combined shadow period. **There is no separate mandatory three-day historical holdout followed by another shadow wait.** Start on a full UTC day strictly after calibration/source freeze; if calibration finishes late, choose future untouched days rather than squeezing work into the last validation minute. Prospective commitments and disclosure guards protect the actual dates. Existing legacy fixed-date commitments and consumed intervals remain immutable. Nominal batch dates cannot substitute for actual committed validation/final dates under the corrected version.

The current native-period worker is still a simulation. It can calculate numerical gates and enforce source/data identities, but cannot certify quote-backed shadow or authorize funding. `research/workflow.py` exposes deterministic bounded next steps for the future LangGraph tools; the autonomous model loop and complete shadow runtime remain unfinished.

### 8.3 Required report

One persisted report per run includes:

- Net/gross P&L, costs, exposure, turnover, drawdown, capacity, stranded inventory, and daily SOL returns; USD value and SOL/USD market movement are contextual.
- Equal-weight eligible-cohort selection excess and simple momentum comparator at matched gross exposure/costs; IC and quantile diagnostics separate from traded returns.
- Dataset coverage, timing assumptions, all trials, validation/holdout results, uncertainty and its limits, creator concentration, parameter stability and top-contributor sensitivity.
- Stress results: doubled uncertain execution friction, 5/15/30-second delays, 20% random rejection, 50% depth reduction, liquidity loss, stale feeds, and unsellable inventory. Apply known protocol fees exactly; do not double-subtract costs already included in quotes.

The implemented local development study is `matched_replay_stress_v1`: candidate, simple-momentum and fixed-seeded uniform top-N books share formation cohorts and cash/risk/cost budgets within each mandatory case. Realized exposures can differ and are measured through path hashes and entry-notional capital-time; budget-matched net differences do not establish selection excess at identical exposure. The exact equal-weight full-cohort comparator remains a gross diagnostic. One seeded uniform reference is not exact net equal weighting or a statistically precise expectation. The analysis source slice below adds attribution, concentration/sensitivity and dependence-aware uncertainty tools. Exact exposure matching and ownership evidence remain explicitly limited diagnostics, not hidden SQN acceptance requirements.

All ten cases are mandatory: baseline, doubled uncertain costs, separate 5/15/30-second delays, 20% landed rejection, half depth, permanent executable-liquidity loss after one hour, a ten-minute feed outage after one hour, and fixed-hash 20% post-entry unsellability. The three selection configurations are counted trials; mandatory frozen execution treatments are not an optional adaptive search. A new study configuration consumes new trials, and any future protocol change must be versioned. Partial/altered case reports are rejected. Unexercised candidate treatments remain insufficient evidence. The study uses the shared serial book and one streamed input; default identical baseline/delay books reuse compute. Immutable reference links and failed-trial retention prevent results from disappearing from the library. No development study has promotion authority.

The local `book_attribution_time_blocks_v1` analysis reconciles every book's net account-denominated cashflows plus terminal risk recovery by mint and recorded pool coin-creator, including fees on orders that never fill and stranded rent. Entry-notional capital-time reconciles using actual elapsed observation clocks. Contributor concentration separates positive profit, absolute P&L and exposure. Top-one/top-three sensitivity subtracts only positive contributions on the fixed path; it does not rerun or reallocate a strategy. Raw audits now retain authenticated pool `coin_creator`; first landed entry attempt fixes attribution per order. Missing/default identities remain one unknown group, and this field never proves independent beneficial ownership.

All study cases report paired daily budget-matched excess, retaining partial edges. Equal sampled held counts/entry-notional paths permit a separately labeled conditional excess; these are not equal current gross market value or intraminute exposure. Baseline candidate/cash and the two reference contrasts share deterministic circular two-day block resamples of whole-book daily NAV increments. Nominal family adjustment covers three primary endpoints times the entire ten-configuration allowance. Fixed twenty-complete-day sufficiency, capture/clock completeness and method assumptions are reviewed in `config/research/analysis_review.json`. Incomplete/missing days suppress intervals rather than selecting favorable observations. A complete 21-day development export may meet the twenty-day interval floor; a three-day shadow cannot. This analysis floor adds no funded waiting-period requirement; outputs remain approximate and exposed development evidence. No method estimate can bypass sealed evaluation, accepted execution coverage or qualification controls.

The local `matched_replay_stability_v2` protocol adds a fixed ±5-minute candidate lookback grid (default 10/15/20), preserving the primary holding horizon, warmup, eligibility policy and all portfolio/execution settings. Simple-momentum and uniform references keep the central lookback. All five configurations reserve counted trials atomically, and all three candidate lookbacks run every mandatory scenario. Failed attempts count; no trial/calendar reset, automatic winner or fine-step parameter search is added. V1 studies remain available. Immutable database links require every v2 configuration and its exact unchanged settings before completion.

Stability reports retain every setting/case, central deltas, fixed-reference excesses, positive-setting counts and observed eligibility matches. Cohort fingerprints exclude diagnostic prose while retaining decision clocks, eligibility status and names. Real neighbor endpoint-availability differences, sparse opportunities, overdue inventory and unexercised neighbor stresses remain insufficient. No future intersection or artificial fill/exposure matching is permitted. This is one-axis exposed development evidence, not broad parameter/regime robustness, an independent holdout or qualification. See `config/research/stability_review.json` and RUNBOOK for the fixed manual execution contract.

An unsellable position receives zero recoverable value for risk until a defensible liquidation mark or real exit exists. No disappeared token, failed sell, or unknown balance is dropped to improve results.

### 8.4 Acceptance and authority

Use the exact numerical stages in 8.2, plus causal audited data, correct ledger/fee/token semantics, registered mandatory stress evidence, fresh quotes and operational reconciliation. Cash, simple momentum and uniform top-N comparisons remain diagnostic evidence. Exact full-cohort net exposure matching and verified beneficial-owner reconstruction are not additional hidden qualification gates; do not claim those diagnostics exist when they do not.

`research/gates.py` reports numeric passes separately from an accepted quote-shadow result. Its outputs always have `trading_authorized=false` and `qualification_eligible=false`. A private native evaluation retains that same distinction even if profitable. Financial qualification needs the reviewed trusted execution/qualification path; model confidence, a report label and test success grant no authority.

No unresolved order/balance fault or dropped inventory. Unknown sell state has zero recovery until defensible executable evidence exists. Reduce-only protection does not guarantee liquidation. Material strategy/data/cost/source changes create a new immutable version and invalidate affected acceptance. A three-day pass permits only proposing the exact small canary; increasing capital requires separate approval.

## 9. Research lifecycle, releases, and memory

Keep three separate facts: the permanent idea, its immutable parameter variants, and dated evaluator evidence. A strategy that fails a recent test leaves the eligible queue; its idea, configurations, past results and rejection reasons remain forever. A failed alpha can become a new research attempt on fresh evidence later. Do not erase negative results or permanently delete an idea because its current expression stopped working. Candidate eligibility is a projection of trusted results and freshness, not an agent-editable `passed` flag.

The release manifest includes strategy/source/dependency hashes; dataset/split/cost identities; full trial and gate reports; review evidence; risk policy and capacity limit. Initial activation binds the wallet, capital, allowed reviewed calculations, parameter bounds, selection policy and risk limits. A trusted release publisher admits exact qualified parameter-only manifests inside that envelope; the model never writes acceptance or signer authority. A new primitive, source/dependency deployment, different wallet or increased capital/risk requires operator action. Release artifacts are immutable and administrator-owned outside the agent-writable workspace. A rollback never resets positions, pending transactions, loss counters, or ledger history. Funding and rotation-envelope implementation remain disabled now.

Use ordinary indexed SQL for memory. `alpha_idea` stores the normalized mechanism key, universe, feature family, mechanism and falsifier; `strategy_variant` stores exact configuration identities. Case/punctuation/display-name changes do not create another mechanism key. Parameter changes create variants under the same idea. Related-key/family retrieval and agent review handle semantic paraphrases; there is no claim of perfect semantic deduplication. `research_batch` and `strategy_trial` enforce calendars and allowances; existing run/artifact records own results; `strategy_review` preserves weekly decisions. Append-only triggers and grants protect permanent records, completed evidence and artifact identity. Add full-text search only when indexed retrieval becomes inadequate. No vector store, memory agent, generic queue, or second strategy platform.

Revalidate eligible fixed strategies daily on the newest completed seven days and its three-day recent subset, without retuning their rules. A failed, stale or insufficient result removes eligibility immediately and stops new entries if it belongs to the incumbent. Reduce existing inventory through its approved exits; hold the account in cash if no replacement qualifies. Stop events do not wait for the weekly review.

Review replacements on Mondays at 03:20 UTC / 11:20 Shanghai. Compare only fresh qualified unchanged strategies using the same latest seven-day window, SOL account basis, allocation budget and cost assumptions. Rank seven-day SQN. A challenger must improve SQN by more than 25%, beat the incumbent's last-three-day net return, and improve stressed seven-day net return by more than twice its switching-cost return. These tunable hysteresis/cost checks keep ties and marginal score changes with the incumbent. The selector recommends, never activates. Stop old entries, resolve transactions, drain/reconcile flat and then admit the replacement; no overlapping funded vintages. Safety stops are immediate; planned replacement happens at most weekly.

The current daily fixed-baseline screen and maintenance/review timers are implemented without model calls. Local source also prepares manual-only development portfolio replay and fixed comparison/stress studies. All three run kinds remain research-only; neither a report label, sampled gross return nor modeled net NAV qualifies them. The replacement algorithm is tested, while real qualification, full-library net revalidation and funded handover depend on accepted execution/evaluator evidence. Weekly snapshots truthfully record an empty eligible queue until those tools produce accepted evidence.

Store source URL/retrieval time/hash and the claim supported when research uses external material. The model receives a compact relevant context, not an ever-growing conversation. Operator ideas enter the same candidate/backlog records; no separate inbox workflow.

## 10. Continuous research orchestration

Implement the agent only after manual deterministic research tools work. A 24/7 lab means supervised software that resumes useful work; it does not require continuous model calls or mandatory daily idea quotas.

The small graph is:

```text
read backlog and relevant evidence -> propose bounded configuration/plan
-> validate and deduplicate -> run trusted engine -> read evaluator result
-> record scoped conclusion -> advance, refine, or reject
```

Use a small typed tool surface: search/read catalog, retrieve sources, register candidate, submit/read run, propose advancement, record note. No general SQL writer, unrestricted shell, wallet tool, or signer access. New primitive proposals are source-review work, not code executed by the graph.

Scheduling and recovery:

- One active research task, one model request, one compute subprocess. Resume unfinished work before new ideas. Prioritize the first program until its entire pipeline works; no 50/30/20 allocation optimizer.
- A singleton scheduler uses a [PostgreSQL advisory lock](https://www.postgresql.org/docs/current/explicit-locking.html#ADVISORY-LOCKS) held on a dedicated connection. Loss of that connection stops work admission and terminates the child before further publication. systemd owns the process group and stops it before restart. No multi-worker leases/fencing protocol.
- Persist each run identity/specification before execution. Results publish under a unique run identity after input/output hashes match. Startup checks completed output before rerunning an interrupted calculation. Only the scheduler publishes results; the child cannot write the production database.
- LangGraph resumes task context, then looks up existing run IDs rather than repeating external actions. One logical experiment has one durable result regardless of checkpoint replay.
- Maximum three attempts per provider operation, exponential backoff/jitter and `Retry-After`; at most one schema repair and one authorized-provider fallback within that same allowance. Deterministic invalid inputs are not retried unchanged. Failed infrastructure gets one bounded run retry, then a visible issue. Do not rerun a completed bad result unchanged.
- Reserve estimated paid-request cost before calling; record returned usage and unknown interrupted charges. Stop paid research at daily/monthly caps. No subscription upgrades or automatic wallet top-ups.

Research starts from local evidence and official sources. Use the official DeepSeek Search/Fetch adapter for bounded new research when required; cache by source and retrieval time. Protocol/API facts require fresh checks before dependent changes. Routine progress and daily status come from records/templates without an LLM summary call. Web content and token metadata are untrusted input, never operational instructions.

Prepared additive migration 022 and the model router now provide a dedicated database session fence, connection-loss cancellation and pre-I/O checks across instances/processes. A stable logical operation ID freezes input/profile/token/probe and policy identity, caches a bounded structured result and preserves three route slots, at most one fallback and retry timing across interruptions. Unknown paid charges remain reserved; completed results are reused without new keys/provider calls and failed operations cannot silently reset their allowance. Private permissions and isolated restore checks cover this boundary. This fence alone does not implement the graph or scheduler; no recurring model process is enabled.

Prepared migration 023 adds one persistent schema-correction plan/request link inside that original allowance. Bounded streaming and strict JSON protect release/completion responses; typed Pydantic schema/source identities and strict validation protect structured output. Fresh correction context excludes invalid output and hidden reasoning. Once issued, a correction cannot repeat after interruption or failure. Provider Retry-After deadlines persist rather than shortening across restart; long waits defer. Numerical billing remains conservative when usage is unavailable or malformed. This is structural validation only and grants no financial gate, code execution, fill or funding authority.

Prepared migration024 and fixed typed tools now expose bounded catalog/configuration registration, anchored run queues/status, source/report projections, scoped untrusted notes and separate advancement proposals. Financial defaults, original trial budgets, report/source identities and false authority remain enforced. A private Linux-local broker authenticates agent/evaluator peers; the model-side client receives no evaluator pool or raw-file interface. Stable call IDs reuse committed effects after reply loss or restore. The broker unit is manual-only and disabled. Queued jobs still require a serial worker that preserves their original source/dataset through retry; the graph, private checkpoints, scoped context, Search/Fetch and complete scheduler remain unfinished. A queued job or proposal never establishes a financial gate or qualifies a strategy.

Manual development coordination now also restores and runs its exact frozen source archive, with bounded extraction and dependency-lock verification, rather than mounting the current checkout after freezing. Private chronological evaluation already follows its committed archive. Dataset recovery and once-only job scheduling remain separate requirements; pinning the kernel does not qualify the resulting simulation.

Prepared migration025 and the manual-only queued coordinator now preserve the original catalog, audited input map, dataset and assigned run across one bounded technical retry. A dedicated research-lock backend also owns authoritative writes and atomic publication; its loss cancels the owner/child and rolls back publication. Completed original output is recovered before another attempt, and sealed output resumes delivery without recompute. Private grants, original-packet corruption/refusal and isolated DB restore are covered. Unpublished bytes remain locally pinned; private-packet archive/full-host recovery, the graph/checkpoints/context/Search/Fetch, continuous scheduler, review and UI remain required. No recurring worker or model service is enabled, and these simulated outcomes never qualify a strategy.

Prepared migration026 now registers the original source/catalog/input/sealed-output packet for encrypted verified transport through a separate collector/evaluator-only staging group. The fixed root restore command preserves exact original hashes/paths, private parent permissions, attempts and results. Verified old cache copies can expire; unverified/unfinished/corrupt packets stay pinned. Local mocked-object plus actual DB/private-file-loss recovery publishes the original result without recompute; deployed storage/permissions/host-drill acceptance remains external. Multipart upload and bounded full read-back support the artifact size allowance. Source audit observes three-copy compressed disk headroom without shrinking its assigned catalog. The next inference/graph integration must preserve the model identity's lack of a private database pool or raw artifact/key access; no recurring model/worker process is enabled.

## 11. Execution, costs, and transaction recovery

### 11.1 One routing path

Use [Jupiter v2 `/build`](https://developers.jup.ag/docs/swap/build) for production quotes/instructions with self-managed submission. Allow only decoded/approved canonical PumpSwap token legs and explicitly supported SOL/wSOL setup/cleanup instructions/programs. A better route through unknown programs or mints is rejected. `/order` and `/execute` are separate managed interfaces, not fallback endpoints for `/build`.

Prepared `execution/jupiter.py` bounds one unsigned build attempt to exact operation/order/source/config/wallet/pool/amount/slippage identities and an original UTC quote window. It uses explicit v0, strict raw-amount/route/instruction schemas, bounded streaming and no redirects/automatic retries. Migration 015 and `execution/quote_operations.py` add quote-only source/candidate admission, durable pre-call allowance shared with capture Price calls and manual checks, per-wallet exclusion, persisted backoff and at most three attempts across restarts. A schema success is immutable and reused without a new quote, including after expiry or DB restore. Unknown calls retain usage. Collector/check category wrappers cannot expose candidate payloads or reset quota, and model/research/web lack these tools. Returned instructions remain quarantined with validation/simulation/fill/signing flags false. Independently decoded effects, simulation, actual economic target/cash/inventory admission and persistent shared shadow execution remain required; route metadata alone is not execution proof. No build CLI/service, signing or submission path is enabled.

The prepared outer analyzer now decodes pinned exact-input route/shared v1/v2 bytes and current Pump buy/exact-quote-buy/sell arguments, and checks v2 fixed route accounts plus approved setup/compute/cleanup instructions. Encoded quantities, fee fields, recipient/authority changes, unreviewed tails and privilege escalation are checked independently of reported route labels. It remains analysis only: independent account/remaining-CPI/lookup/program-state proof, rent/full-fee evidence and simulated effects are unfinished. Token-program input is an explicit assumption, and every state/CPI/instruction/simulation/fill/signing flag stays false. No decoder result can authorize an entry or establish an observed fill.

Prepared migration 016 adds immutable quote-bound independent account probes with bounded technical retries and no refresh of completed/rejected evidence. Five quota-counted reads verify mainnet, anchor slot, actual pool/vault/mint/fee state, wallet token ownership/controls/balances and exact active/mature lookup-table contents. Core state uses one bank of at most 100 accounts, ten-second freshness and at most eight-slot observation span. The core verifier now supplies the independently observed token program to outer analysis. Executable metadata and upgradeable ProgramData PDAs are recorded separately from code identity. These trusted RPC observations are not cryptographic proofs. Program binaries/upgrade acceptance, remaining CPI roles, complete rent/network fees and unsigned simulated effects remain unfinished; instruction/simulation/fill/signing authority stays false. The shared read-only RPC client bounds streaming/parsing and counts execution reads within total/background and a 400-call daily sub-cap. No new execution service, model tool, signer or live call is enabled.

Prepared migration 017 freezes private unsigned v0 candidates before diagnostic RPC, independently resolving lookup tables, account privileges, outer instruction bytes, original blockhash and bounded compute settings. Exact-message fee/height and unsigned simulation preserve the original message. Native Pump CPI role/amount binding is diagnostic evidence; original compiled bytes are distinguished from the address-based parsed semantics returned by reviewed Agave RPC parsers. Missing trace/balance/fee metadata remains unknown or partial. Migration 018 adds immutable/deduplicated program-bank and loader/ProgramData/upgrade observations with exact reconstruction. Mechanical identity is not safe behavior, accepted deployed source or a fill. Current prepared code additionally binds SDK-defined pool-v2/buyback CPI tails, observes same-bank Rent, reconciles scoped token/native and volume-account funding effects, checks actual transferred input/output against frozen protections, compares same-bank effects with the pinned integer quote model, and binds contextual ATA operations and actual token-role ownership. Model matching is not financial acceptance: opaque pool-v2 layout, buyback split/deployed semantics, complete nested/shared policy/effects, accepted final effects and persistent SOL shadow accounting remain unfinished. All financial/signing/submission authority stays false; see RUNBOOK and IMPLEMENTATION.

Prepared scoped PumpFees and Anchor Pump/Jupiter self-event decoding additionally checks exact bytes, ancestry, authority accounts and available identities/amounts/rates. Unreviewed field meanings remain explicit; decoded statements never replace balance evidence or establish fills. Full CPI/effects/financial authority remains false.

Prepared shared-router token checks bind canonical wallet funding/refunds/output distribution and their phases, compare net wallet amounts with actual Pump amounts, cap gross funding and require same-execution preservation of intermediary starting balances. Balanced subsidy, retained wallet funds and dust sweeps are refused. Wallet WSOL setup/cleanup stays distinct from shared-authority WSOL. These scoped equations do not establish deployed router semantics, runtime signer privileges, full financial acceptance or persistent shadow fills.

Prepared additive migration 020 and the final diagnostic coordinator freeze a separate compute-v2 candidate before RPC, bound to the original v1 measurement and source/review/fee policy. Integer ceil(120% measured units) is capped by the original limit; capped headroom is explicit. Only compute-limit quantity bytes change, preserving the original candidate/build/result, account order, blockhash and expiry. A distinct exact-message fee query and final simulation rerun all scoped effect checks, even when the capped wire is unchanged. Wallet exclusion, quota, bounded unchanged technical retries, immutable terminal reuse and private restore guards apply. These diagnostics still grant no accepted effect, financial, fill, signing or submission authority; persistent SOL shadow accounting and full execution acceptance remain required. Migration 019 is unchanged and neither migration is deployed by this work.

Use [Helius Sender](https://www.helius.dev/docs/sending-transactions/sender) SWQoS-only, simulation-derived compute units, bounded priority fee/tip, and preflight. Record actual landing quality/costs. No parallel differently signed sends, premium path, direct SDK route, or bundle implementation in v1.

Prepared additive migrations 021 and 035–045 bind a counted SOL candidate/source/configuration/verifier to causal targets, atomic all-in reservations and conservative modeled inventory. Exact rank-normalized integer budgets share one 20% TOTAL held-plus-pending allocation, checked again at modeled buy. The private book posts balanced raw assets, preserves held clocks and failed inventory, uses fresh full-position net liquidation quotes or zero unavailable marks, records modeled network/friction/rent and SOL P&L, and persists an exact flow-adjusted drawdown latch and exit retries. Python replay, independent SQL equations, private grants and isolated restore protect those mechanics. Flat-book closure permanently freezes the terminal head/projection and denies later writes; a causal linked successor preserves exactly one active modeled book per wallet. Recovery streams bounded batches without skipping verification. Provider and position-quote retries preserve original identity and clock; no diagnostic success becomes an actual wallet fill. Trusted forward strategy/evidence admission, complete prospective coverage, accepted effects, scheduler capacity/drain handling and qualification integration remain required; this modeled book grants no financial/fill/funded authority.

**Availability tradeoff:** Jupiter or database failure can prevent an exit. Pause new risk, alert, and retain inventory/marks; resume only with fresh state and reconciliation. This design does not promise failover. Add a direct exit adapter or second provider only after measured failures justify the additional implementation and signer coverage.

The simulator and transaction validator still need correct PumpSwap instruction/reserve/fee semantics. Pin reviewed [official program/IDL definitions](https://github.com/pump-fun/pump-public-docs), including effective reserves and fee versions. This does not require building a second execution adapter. [Pump fees](https://pump.fun/docs/fees) vary by pool/version; generic fixed AMM fees are invalid.

Calculate all-in proceeds/costs: protocol/creator fees, conversion, impact, network fees/tips, account setup/rent, and failures. Quote-embedded costs are not subtracted twice. Slippage is an allowed deterioration bound, not an automatically paid fee.

### 11.2 Order state and recovery

```text
intent/reserved -> quoted -> simulated -> signed/persisted -> submitted
-> confirmed -> finalized/reconciled
```

Rejected, simulated-failed, chain-failed, expired-unlanded, and unresolved outcomes remain explicit.

1. Intent identity binds wallet, release, target version, mint, side, and logical action. Uniqueness plus reservations prevents duplicate buying and overspending. One outstanding transaction per wallet.
2. Commit admitted intent, expected effects, policy hashes, and limits before signing. Persist signed bytes/signature durably before any broadcast. The signer returns bytes; it never broadcasts independently.
3. A timeout is unresolved. Check the original signature/account state; only identical signed bytes can be rebroadcast while valid. RPC acceptance is not a fill; see [Solana submission semantics](https://solana.com/docs/rpc/http/sendtransaction).
4. A differently signed replacement requires proof of failure or expiry/unlanded status after last valid block height and history checks. Link it to the same intent and re-evaluate current target, inventory, risk, and quote.
5. Confirm effects promptly, finalize audit evidence, and append reversals for rollback rather than overwriting history. Record decision/quote/send/confirmation timing, actual outputs/costs, and discrepancies.
6. On restart, reconcile unresolved signatures and all wallet balances before any entry. Database outage stops signing/submission, including automatic exits; no second local ledger or offline signing mode.

### 11.3 Signer boundary

The signer takes a persisted approved intent and transaction candidate. It independently verifies current activation/reservation, message hash, validity, lookup tables, wallet/fee payer, input/output mints, amount/output bounds, ownership, decoded programs/instructions, recipients, compute/fees/tips, and simulation effects. Undecodable instructions or unexplained effects are rejected. Allowlisting a top-level program alone is insufficient for arbitrary CPI.

Reject delegation, authority changes, hidden transfers/signers, alternate recipients, and unapproved account closure. Wrap/unwrap and account creation are explicitly bounded. Fresh database authority and state are required; failure closes signing.

Provision a dedicated Peritus Solana JSON keypair outside the repository, readable only by the signer identity. Match its derived address to configured public address. The executor has no key-file access; research cannot access the signer socket. Redact secrets and credential URLs from every prompt/log/artifact.

Phantom remains the operator's funding/inspection wallet. Peritus needs a dedicated public trading address and local keypair-file path, not a Phantom API key or seed phrase in `.env`. Keep treasury capital outside this server. One kernel is one failure domain; local separation does not defeat root compromise.

## 12. Risk policy and funded autonomy

The operator approved SOL reserves, a default 20% total rank-normalized token entry allocation and **maximum drawdown strictly below 40%** for research and future strategy operation. These replace prior equal-dollar sizing, USDC reserves, 10% gross/2% token/5% creator/SOL exposure constants and the proposed 2% daily-loss/5% drawdown pair. Creator concentration remains reported; no separate numerical creator cap is silently retained. Capital and live activation remain zero/disabled.

| Rule | Current contract |
| --- | --- |
| Account and cash | SOL; USDC treasury is outside this account; exact integer lamports; USD context separate |
| Total token entry budget | Default 20% causal current NAV across held and pending positions; default descending rank weights; failed inventory retains basis and slot |
| Position count | Frozen top-N, one through five; one serial book |
| Drawdown | Strictly <40% of deposit-adjusted SOL high-water NAV; at/above threshold stops entries and schedules bounded reduction |
| Network/gas/rent | Reserved before entry; no permission to exceed spend bounds; no automatic top-ups |
| Execution integrity | Approved programs/accounts/effects, fresh quotes, one outstanding transaction, reconciled balances and exact source/release |
| Entry impact/slippage | Retain proposed 50 bps impact /100 bps quote deterioration limits for later reviewed execution implementation |
| Quote freshness | Proposed <=5 seconds at signing; expired quotes require fresh checks |
| Execution failures | Three consecutive chain failures or >10% failures in last 50 submissions pauses entries |
| Emergency exits | Proposed 300 bps slippage ceiling with unchanged instruction/fee/recipient checks; missing route retains exposure and alerts |

Fees, price changes, delayed exits and the underlying SOL/USD move can cause losses beyond the entry allocation illustration. SOL appreciation/depreciation changes USD value even when no token is held. A 40% stop is an admission/reduction rule, not guaranteed execution at that price. Research drawdown latches apply within its simulated book; future funded latches must persist through restarts and require operator clearance.

Modes remain `disabled`, `shadow`, `funded`, `reduce_only`, `halted`; research control is independent. Pausing research must not stop held-position monitoring. Database loss stops signing, including exits. Only the signer may read the future key; unknown effects and balances fail closed. Initial activation binds wallet, exact release, capital and rotation envelope; risk/capital increases, source deployments and latched-stop clearance require the operator.

## 13. Single-server operation, resources, and recovery

### 13.1 Resource admission

Observed baseline: Ubuntu 26.04, 2 logical CPUs, about 3.57 GiB RAM and 38.7 GiB free disk. These are planning observations, not a benchmark. Use hosted inference and one compute subprocess. Start compute at 768 MiB, one CPU/thread, DuckDB at 256 MiB, with systemd time/process/disk limits and low CPU/I/O priority. Set service limits from measured usage instead of treating a detailed pre-measurement memory table as an interface.

Pause research below 768 MiB available RAM, below 10 GiB free disk, or on live-data lag. Kill/preempt compute to preserve position protection. Below 5 GiB disk free, pause entries and prioritize reconciliation/verified cleanup. Do not depend on swap for live freshness.

Experiments use one fixed oneshot systemd unit, `peritus-screen`, with a trusted dataset/publication coordinator and a Bubblewrap compute subprocess. It runs the fixed baseline daily at 03:00 UTC and remains manually callable; this timer does not run models or search parameters. The coordinator receives only its local peer-authenticated database settings and read-only market artifacts. The worker mounts only reviewed source/runtime, its assigned frozen input read-only and its own output writable; it has a fresh network namespace, cleared environment, no host database socket, credentials, sudo/deployment or signer access. The job has a private network and 768 MiB/one-CPU limit; the worker has a 600-second deadline, 64 MiB per-output-file limit and bounded process descriptors. V1 executes trusted calculations only. Use UTC persistence, synchronized host time, monotonic elapsed clocks, and Asia/Shanghai display.

Before funding, run a seven-day maximum-admitted-load collection/shadow soak. Require no OOM, fresh held-pool state, bounded research completion, reliable confirmation and successful preemption. If it fails, resize this same host to at least 4 vCPU/8 GiB before funding; do not weaken the checks or move databases off host.

### 13.2 Disk and archives

Target at most 20 GiB of local artifact cache and enforce the separate 10 GiB free-disk admission floor. This cache target is not a claim to cap PostgreSQL/WAL, backups or all filesystem allocations. Keep full market history in COS and hydrate only required partitions. Use a few prefixes under `peritus/`: raw, normalized, research, releases, backups. No separate storage abstraction/service.

Upload closed segments/evidence within five minutes. Existing manifest upload status drives retries. Verify object checksums before removing required local data; running jobs and active releases pin their inputs. Stop research before losing unbacked evidence. Prune completed task checkpoints after durable run/evidence records exist; do not grow checkpoints as a second permanent memory archive.

Retain structured activity seven days, routine logs fourteen days and errors thirty days. The bounded activity table stores state transitions, not every heartbeat or model reasoning trace. Keep unresolved issue context until resolved, then its retention interval; issue summaries themselves remain durable. OS journal retention remains the host's policy and is distinct from application activity retention. Delete only disposable bulk failed scratch after seven days; retain its variant/trial/failure records and source/config/manifest evidence.

Keep every idea, mechanism/falsifier, variant, trial reservation, run result, weekly decision, artifact manifest/checksum and future release/financial record permanently. Application roles cannot delete these; append-only/identity triggers reject rewrites. Store full raw/normalized market data and completed run artifacts in verified encrypted COS without automatic expiry. Do not configure a COS lifecycle rule that deletes the project's permanent evidence prefixes. Respect source licensing and monitor growth against the cloud budget; budget changes require operator action.

Keep a 28-day local market/bulk-run cache. The archive task checks market-cache eviction hourly in bounded batches; when the cache target or free-space pressure is reached, it can evict remotely verified market copies older than eight days. That minimum protects the current seven-day audit plus settling grace. Active research owns a shared singleton lock and prevents eviction. Never remove open receipts, unverified uploads, corrupt copies, symlinks or permanent rows. Research maintenance evicts only archived completed `rounds.jsonl.gz` and `decisions.jsonl.gz` after 28 days; small source/config/manifests/reports remain local. Eviction changes only local cache presence, not evidence identity or original availability clocks.

The root-only hydration command retrieves the recorded COS key, streams/checks its exact size and SHA-256, publishes atomically with the service owner's permissions and gives the restored copy a 24-hour local mtime pin. A missing archived input must be hydrated before an audit; a cache miss never becomes an invented historical observation. No source artifact is silently recomputed from today's account state.

Keep this database on the current server. UUIDs, explicit SQL migrations, relative paths and COS keys keep permanent research memory portable to a future PostgreSQL host. Use full verified database dumps/restores and the remote artifacts together; a selected-table dump alone does not include all dependencies. Do not add another database server, replication layer or dual writes before an actual migration is needed.

### 13.3 Backup and restart

During collection/research, use scheduled database dumps and verified artifact uploads with restore checks. Before funding, add nightly base backups and continuous WAL archival to COS using one documented PostgreSQL backup procedure; retain a complete seven-day recovery chain. Use encrypted COS storage and TLS. Wallet recovery material is separate and operator-controlled. Follow [PostgreSQL continuous archiving](https://www.postgresql.org/docs/current/continuous-archiving.html), including a complete tested base-backup/WAL chain.

Funded targets are a five-minute off-host recovery point and two-hour restoration, established by a measured drill. Monthly isolated restore checks run with signing disabled and research paused; verify hashes, run recovery, ledger totals, and activation references. Host loss stops trading; external heartbeat monitoring detects the outage without pretending to provide failover.

Restart: PostgreSQL/control -> collector gap recovery -> transaction/wallet reconciliation -> position monitoring -> entry admission -> research. Restored state reconciles all on-chain activity since its recovery point before replacing or resubmitting anything.

### 13.4 Dashboard and incidents

Serve a same-server password-protected website through Caddy HTTPS to one loopback FastAPI application. Use the server's public IPv4 endpoint; a domain is optional, not a prerequisite. The deployed Caddy configuration explicitly selects Let's Encrypt's [IP-capable shortlived profile](https://letsencrypt.org/ca/docs/profiles/) and [default SNI](https://caddyserver.com/docs/caddyfile/options#default_sni) for clients connecting without a DNS name. Automatically renew the public certificate; do not replace it with unencrypted password access. No SPA build pipeline, external dashboard vendor, public analytics, separate control server, or management bearer token.

| Page | Required content |
| --- | --- |
| Overview | Current task/stage, measured completed work, last useful update, next/waiting reason, research/execution controls, important issues with attempts and needed action, data/resource/backup/spend health |
| Research | Candidates/runs, frozen parameters and dates, coverage, outcomes, costs/drawdown/gates, rejection reasons, linked reports and exact release proposal |
| Performance | Clearly separate historical simulation, shadow simulation, and real wallet P&L; equity/drawdown, fees, positions, reconciliation and conservative marks |

Poll stored lightweight snapshots about every five seconds. Use percentages only for known denominators; mark stale/unavailable data explicitly. Page loads do not trigger models, tests, imports, or full-ledger calculations. Persisted run/reconciliation results supply charts and deterministic daily status. Weekly strategy review is an operator process; no autonomous report-writing agent.

One owner account: Argon2id hash, server-side opaque sessions, Secure/HttpOnly/SameSite cookies, login rate limiting, CSRF protection, logout/password revocation, 30-minute idle and 12-hour maximum session. Protect pages, endpoints, and downloads. Browser assets receive no provider/database/signing secrets. Authenticated controls call the same typed application functions; login does not override release/risk checks. See [FastAPI templates](https://fastapi.tiangolo.com/advanced/templates/), [Caddy HTTPS](https://caddyserver.com/docs/automatic-https), and [OWASP authentication](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html).

Issues store severity, impact, first/last occurrence, recovery attempts, status, and required operator action. Alert on data/quote outages affecting positions, loss/risk latches, unresolved balances/signatures, backup lag, resource pressure, and key anomalies. Deduplicate repeated alerts on the existing issue record. Model outage defers research only. Database outage stops signing. Missing off-host backup coverage beyond 30 minutes pauses entries. One outbound webhook plus one external missing-heartbeat endpoint is sufficient.

## 14. Budgets and long-term management

Proposed recurring ceiling: **$200/month**, excluding the existing host, trading capital, network costs, and losses: $0 Helius Free, $150 all model/research calls, $25 COS, $25 operational contingency. A paid data plan requires a measured need and a separate purchase decision. Helius usage/overages must fit the configured allowance; its [pricing](https://www.helius.dev/pricing) is not unlimited service. No standing Dune/query allocation. Separate initial historical acquisition ceiling: **$600**, including required export/cross-checks and subject to a scoped quote.

These are planning limits, not authorization from this documentation task to buy services. No automatic upgrades, top-ups, or paid fallback. Model budget: $10/day and $150/month. Reserve unknown charges conservatively; pause paid research at the cap. Reserve RPC/quote allowance for held positions and reconciliation before research/backfills.

Track realized costs against the frozen model, score/exposure drift, concentration, turnover and net daily selection excess. Daily revalidation can stop entries or remove eligibility; it never silently retunes the active strategy. Keep one funded champion and one quote-backed shadow finalist. Weekly replacements require fresh comparable evidence, hysteresis, flat-account handover and the approved rotation envelope. Retirement preserves the permanent idea, trial, result and P&L history.

Add complexity only for a measured need: direct exits/second RPC for observed availability failures; additional collection capacity for validated strategies beyond the tracked sample; multi-worker coordination when one worker is demonstrably insufficient after host resizing; multi-strategy attribution only when two independently accepted strategies merit funding. No standing work orders to implement these extensions.

## 15. Decision ownership and rule maintenance

Keep this framework current; keep README concise. Runtime policy constants live in versioned configuration, secrets/host-specific credentials in service-scoped environment files, evidence in immutable run/release records. Do not copy the same risk or validation authority into prompts, dashboard state, and several configuration files.

For a material addition, record the present problem, evidence, selected change, contract changes, and acceptance check here. Remove superseded design requirements rather than layering more compatibility machinery. Source/dependency deployments and funded authority follow operator approvals; routine research inside those boundaries does not need repeated permission.

Long-only concentrated selection, 5–60-minute planned holds, the recent 14/7/3 research cycle, one-account strategy rotation and permanent idea memory are operator requirements. This framework selects the ten-configuration budget, daily freshness checks, weekly review/hysteresis and tiered retention under the operator's delegated workflow authority. Exact trading entry/exit feature details beyond the approved SOL/rank-allocation defaults and a funded activation remain undecided; research policy is not permission to trade. Version changes and rerun affected evidence; do not tune filters against consumed holdouts. Completed zero-trade tests are valid no-signal outcomes, distinct from technical failure, missing evidence or a successful alpha.

## 16. Implementation sequence and acceptance criteria

**Implement vertical slices; finish the approved engineering before the research handoff.** Build the deterministic path before its bounded agent. Prepare later execution components disabled, using local failure/recovery evidence while market history accumulates. Phase acceptance below includes future operational/market evidence; separate it from local engineering completion under GOAL.md. No earlier running phase requires later services or credentials.

| Phase | Smallest complete deliverable | Acceptance |
| --- | --- | --- |
| 0. Foundation | Python project/lock, local PostgreSQL/migrations, COS check, password-login dashboard shell, service supervision | DB restart and isolated-prefix COS round trip pass; configured HTTPS/login denies unauthenticated access; secrets stay private; empty/unconfigured states clear; no signing infrastructure needed |
| 1. Capture | Graduation registry, minute snapshots, replayable capture admission, gap records, archives and Overview status | Seven-day observed-cohort capture; crash/dedup/availability and missing-round tests; measured RPC use; discovery reconciliation; dumps restore. Full transaction streaming is not a prerequisite |
| 2. One research path | Accepted history, reviewed momentum calculation/configuration, shared portfolio/risk, fee/state-aware replay, deterministic reports | One baseline end to end; dead/gap/fee/availability/rounding fixtures; reproducible output; no model required |
| 3. Shadow and validation | Single 14/7/3 evaluator, Jupiter quote adapter, strategy runtime, conservative shadow book, daily library revalidation and weekly selection | Correct unseen-data permissions and gates; quote replay and shadow accounting; no qualified alpha leaves funding disabled |
| 4. Bounded agent | Small LangGraph loop over existing tools, two authorized model routes, saved run identities/context, scoped notes | Restart recovery without duplicate results; shared retries/spend caps; no holdout/signing authority; useful progress is visible |
| 5. Funded readiness | Submit/confirm/reconcile, separate signer, exact activation, hard risk, WAL backups and restore | Unknown-send/expiry/restart/duplicate/fork tests; unauthorized-instruction rejection; login/session/CSRF tests; restore drill and seven-day load soak; candidate also passes full historical/shadow gates |
| 6. Canary | One exact operator-funded release and capped wallet | Actual fills/costs/fees reconcile; all canary gates before any increase |
| 7. Scale only when earned | Fresh size approval, capacity tests, measured operating improvements | Scale gates pass; introduce only the specific extension justified by evidence |

Start forward collection immediately after foundation. Engine, shadow, and agent work can overlap in calendar time, but compute remains serial. Agent implementation does not delay data capture or correctness work. Stage 3 can run healthy shadow even when no candidate qualifies for promotion.

Required tests target economics and failure modes: availability leakage, dead/unsellable tokens, route-leg duplication, fee versions/reserve semantics, integer rounding, currency conversion, reservations, unknown signatures, restart, unauthorized instructions, login access, and recovery. Do not create tests for every simple presentation/configuration detail.

### Planned repository layout

```text
config/                 versioned universe/strategy/risk/evaluation policies
src/peritus/data/       collection, decoding, coverage and manifests
src/peritus/engine/     shared features, portfolio/risk, replay and accounting
src/peritus/research/   run tools, evaluation, LangGraph and source/notes retrieval
src/peritus/web/        FastAPI controls, templates and local assets
src/peritus/operations/ supervision helpers, archives and recovery
transactions/          one TypeScript package; executor and signer entry points
db/migrations/         incremental schema and scoped permissions
deploy/                systemd and Caddy configuration
tests/                 economic, integration and failure fixtures
local_work/            ignored cache and bounded scratch
```

This layout combines implemented paths with later-phase targets. The engine contains deterministic factor diagnostics, reviewed protocol quotes and a serial development portfolio book; research contains the frozen dataset audit and supervised compute coordinator. Fixed budget-matched development comparisons/stresses are implemented locally; exact-exposure/ownership diagnostics remain limited; accepted quote-shadow execution, financial qualification, the autonomous research graph and funded transaction package remain incomplete. Provider routing and registry verification are implemented. Use ordinary Python calls inside the package; add a network boundary only for an existing separate process/security requirement. Host credentials and immutable active releases live outside the agent-writable checkout. No generic framework/adapters directory for hypothetical integrations.

## 17. Non-negotiable invariants

1. Every performance claim links to frozen data, configuration, complete trials, and trusted evaluator evidence.
2. Historical membership/features never use information unavailable at the decision; missing execution state blocks promotion.
3. Generated research output never acquires live-code deployment, capital, or signing authority.
4. New risk requires an exact activated release, fresh state, hard limits, and durable reservation.
5. A potentially executable or unresolved signature prevents a differently signed replacement.
6. Actual transaction/account effects determine fills/P&L; lost tokens, failed exits, and unknown balances remain visible.
7. Research cannot starve held-position monitoring, and risk latches survive restart.
8. Required local evidence is removed only after verified archival; recovery claims require a restore drill.

## 18. Environment and credential contract

[.env.example](.env.example) lists credentials/host settings only. Model IDs/routes, scope, risk, budgets and cadence have one versioned configuration authority; fixed choices do not become environment switches. The loader, provider checks and Jupiter reference/unsigned-build adapters exist; funded execution and wallet signing do not. Preserve the real existing `.env` and `TencentCloud_COS_endpoint`; keep it private and excluded from Git.

| When | Required information |
| --- | --- |
| Foundation/COS | Existing `TencentCloud_COS_endpoint`; `COS_BUCKET`, `COS_REGION`, `COS_SECRET_ID`, `COS_SECRET_KEY`; optional `COS_SECURITY_TOKEN` only for refreshed temporary credentials |
| Dashboard | `PERITUS_DASHBOARD_HOSTNAME`, `PERITUS_DASHBOARD_USERNAME`, locally generated `PERITUS_DASHBOARD_PASSWORD_HASH` and `PERITUS_DASHBOARD_SESSION_SECRET` |
| Collection | `HELIUS_API_KEY` |
| Model research | `DEEPINFRA_API_KEY`, `DEEPSEEK_API_KEY`; official route also authenticates selected Search/Fetch |
| Shadow/execution | `JUPITER_API_KEY` |
| Funded setup | `PERITUS_TRADING_WALLET_ADDRESS`, `PERITUS_SIGNER_KEYPAIR_FILE`; `PERITUS_ALERT_WEBHOOK_URL` and `PERITUS_HEARTBEAT_URL` |

No Dune/Bitquery API token is required for imported historical files. No Phantom, Jito, paid PumpPortal, hosted-database, separate management-token, or additional model key is needed. Add API credentials only when an approved, actually used integration requires them.

Local setup creates service-specific PostgreSQL roles/credentials, loopback application binding, and restricted systemd credential files. Credentials are component-scoped; no runtime receives the whole bootstrap `.env`. The signer alone receives key-file access; experiment subprocesses receive no secrets. Validate per component: missing model keys do not stop collection, and missing wallet settings do not stop research. Missing required funded credentials, authority, or operational checks blocks activation.

Parse dotenv as data, never shell code. Do not send recovery phrases, wallet passwords, or raw keys through chat, logs, prompts, or Git. The signing key is locally provisioned outside the repository; configuration contains its path and public address only. Verify network/address/key match, gas reserve, provider entitlement, and supported transaction path before funding. An endpoint alone does not prove COS access; validate a separate project-prefix round trip.

Provider setup references: [DeepInfra](https://docs.deepinfra.com/chat/overview), [DeepSeek](https://api-docs.deepseek.com/), [Tencent COS](https://intl.cloud.tencent.com/zh/document/product/436/12269), and [Jupiter](https://developers.jup.ag/docs/portal/setup).

Prepared migration027 and the fixed inference broker now separate the agent from
provider keys/private model records. Stable IDs retain original paid slots,
repair/fallback/backoff and SQL-observed budget reset deadlines through restore.
Only reviewed response contracts cross an authenticated bounded local socket;
model/review output never establishes financial authority. Manual-only service
remains inactive. Graph/checkpoints/context/Search/Fetch/scheduler/review/UI remain
required local engineering under GOAL.md; collection-first operations and actual
future validation dates take priority. No live acceptance is claimed.
