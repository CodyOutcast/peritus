# Peritus system framework

Peritus is a private, continuously supervised Solana research lab. It studies
long-only, post-graduation canonical PumpSwap SOL-quoted tokens, ranks a causal
cross-section and, under the new reviewed opportunity protocol, may select zero
to five names for frozen
5–60-minute planned holds. No shorts, leverage or whole-bucket portfolios.

This document owns product requirements. [README.md](README.md) is the entry
point, [RUNBOOK.md](RUNBOOK.md) owns operating procedures,
[CONTRACTS.md](CONTRACTS.md) owns implementation details, and
[IMPLEMENTATION.md](IMPLEMENTATION.md) records dated readiness and evidence.
Versioned configuration freezes numerical policy for each experiment; later
changes never rewrite old commitments or verdicts.

Checkout defaults are collection-only. On **20 November 2026** the operator
authorized ongoing exploration on nearly complete recent discovery data under
the rolling policy below. Source approval pauses research until authenticated
enablement; execution remains disabled and capital zero. On 19 November the operator delegated
reviewed research-source approval and authenticated enablement to the maintenance
agent for requested research maintenance. No repeated manual operator approval
is required; exact-source audit, relevant checks, verified backup/rollback,
data/resource/provider/trial gates and later explicit operator pauses still apply.
This does not permit model self-approval or funded activation. Engineering completion,
a profitable backtest and permission to trade are separate facts.

## 1. Whole-system workflow

### Alpha Discovery V2 — operator approved 10 December 2026

Discover predictive information before constructing a simulated portfolio.
For ordinary new autonomous hypotheses, one **counted, cost-aware independent
edge screen** precedes a matching five-book stability study. The existing
non-qualifying matched-depth protocol and original legacy readers remain separate.
An edge screen evaluates dependent hypothetical opportunities, not an investable
book, and never creates portfolio NAV, SQN, qualification or trading authority.
Use fixed native SOL cost assumptions, actual available delayed endpoints,
and original point-in-time executable inputs. Explicitly distinguish gross
prediction, cost-aware net return, matched comparator advantage, opportunity
coverage, known no-fills, unavailable exits and right censoring. A zero-recovery
stress is not an observed sale. Full 14-day accepted development coverage and
adequate positive, complete, comparator-supported economics are required even
to propose a matching study; no screening result replaces the financial gates.

The V2 formation contract separates captured, research-eligible, executable and
opportunity-eligible names. On the current causal state, exclude unsupported
execution evidence before selecting. A later missing/rejected entry or exit is
retained, not retrospectively filtered. Source-owned market median-return,
positive-score and lifecycle conditions allow abstention. The same frozen
formation function serves screening, historical books, shadow and eventual
separately authorized operation. No new risk or funded authority is granted.
All separately planned screenings, studies and portfolio references count;
embedded fixed diagnostic comparator statistics share the same hypothetical
opportunity measurements, not independent configurations or free optimization.

The initial pilot predeclares 15-, 5- and 60-minute reference screens and a
15-minute positive-cohort-median condition with a common 60-minute lookback,
65-minute warmup, three maximum names and identical cost assumptions. Four
screen configurations plus at most one five-book stability study fit the
ten-configuration experiment cap. No candidate advances absent supporting
original evidence. Preserve the sealed 14 + 7 + 3 protocol, cumulative trials,
actual date selections, source identities and all resource and provider limits.

Read downward: collect and preserve observations, learn through bounded tests,
qualify on future evidence, then request a separately approved deployment.
The research loop returns every result to permanent memory. A failed or incomplete
test preserves its evidence and waits for a justified next step.
Grounded planning retains original observed losses, SQN, drawdown and active trade
days alongside coverage limitations. Nearby failed or insufficient follow-ups
must cite relevant original development evidence and explain their new information
before reserving another configuration. This documentation check grants no
scientific approval, new family, qualification or extra allowance. Independent
invention continues to exclude prior configurations and performance rankings.
An insufficient-evidence verdict can coexist with losing economics. Display the
original modeled net SOL, SQN, drawdown and active trade days together. A recorded
entry drawdown latch can explain an inactive test tail; it does not imply missing
collection. Keep an exactly retrieved original draft available through prompt
compaction within the existing bounds, without repeated immutable note reads or
additional decisions, trials or paid cycles on unchanged evidence.
Store retrieval memberships separately from fresh memory excerpts, using the same
typed reference contract after invention and later reads. A large memory index
may be projected to its original receipt/hash and IDs; never treat that index as
the full original draft, card or development report. Keep those originals and
their result/limitation evidence available within the existing prompt bounds.
Retain recorded costs in the same account units as net results; absent costs are
unknown. A blocked follow-up names its required original results and a correction
path. Refreshing a retrieval receipt or rewording a question does not change the
rejected test; amended cards preserve their original draft and thesis. Manual and
queued development use the same source-bound quality receipt so exact results
can be reused. Smaller losses from less exposure or fewer trades alone do not
establish positive expectancy; the account drawdown latch is distinct from a
strategy-specific stop-loss rule.
Investigate risk using small, predeclared paired comparisons on the same disclosed
development data, changing one control at a time. Retain failed attempts and the
fact that a fired drawdown latch censors later trades. Judge net results, costs,
SQN and trade/day breadth together. A new stop or sizing mechanism needs its own
bounded evidence before adoption; it does not replace an economic hypothesis or
relax the original qualification gates.
When original development traces exist, check whether a proposed threshold would
actually bind before reserving another configuration. Repeating a nonbinding
constraint is not evidence of a different trading mechanism.

```mermaid
flowchart TB
    subgraph collection["1 · Collect and preserve"]
        direction LR
        feeds["PumpPortal + Helius<br/>Optional vendor activity"]
        capture["Verify pools<br/>Capture minute states"]
        evidence[("Audit original data<br/>PostgreSQL · Parquet · COS")]
        feeds --> capture --> evidence
    end

    collection --> enable{"Research enabled<br/>and ready?"}
    enable -->|Ready| research

    subgraph research["2 · Research loop"]
        direction LR
        memory[("Shared permanent memory<br/>Sources, trials and results")]
        invent["Independent mechanism drafts<br/>No recipes or result rankings"]
        idea["Ground → falsify → deduplicate<br/>Optional named-gap search"]
        test["Counted 14-day edge screen<br/>Only supported candidates enter full study"]
        memory -. Unranked questions and source claims .-> invent
        invent --> idea
        memory --> idea --> test
        test -->|Record and learn| memory
    end

    research -->|Development gates pass| future
    subgraph future["3 · Protected qualification"]
        direction LR
        validation["Freeze candidate<br/>7 withheld historical UTC days"]
        shadow["Unchanged passing candidate<br/>3 future UTC days of quote shadow"]
        validation --> shadow
    end

    future -->|All original qualification gates pass| release["Publish immutable qualified release<br/>Trading remains disabled"]
    release --> owner{"Operator approves<br/>funded canary?"}
    owner -->|Explicit activation| live

    subgraph live["4 · Approved canary"]
        direction LR
        runtime["Shared strategy + risk<br/>Reserve before new exposure"]
        execute["Jupiter build → verify/simulate<br/>Isolated signer → Helius Sender"]
        reconcile["Reconcile actual SOL effects<br/>Protect inventory and revalidate"]
        runtime --> execute --> reconcile
        reconcile -->|Fresh eligibility and authority| runtime
    end

    classDef gate fill:#fff4ce,stroke:#8a6500,color:#202020
    class enable,owner gate
```

The 26 December rolling historical test counts backward from the latest
completed UTC day. Within the **28-day audit horizon**, select the seven
latest eligible test dates with fourteen earlier eligible development dates.
Protect the test period before development reads. Exclude development
disclosures, live shadow periods, outstanding commitments and legacy disclosures.
Ignore a retired program's calendar estimate. Historical tests of successive
programs may overlap. Report previously tested dates because overlapping tests
share observations and provide less independent evidence.

Select dates by audit quality and data use alone. Freeze the fourteen
development dates and continue development if additional test days are
needed. Seal the first seven eligible dates from the protected boundary.
Once the dates and one passing development candidate are ready, evaluate
the frozen candidate on the available history as soon as the worker is free.
Only a recorded evaluation establishes its outcome. Preserve every trial
and result. The unchanged passing candidate then needs three future live
quote-shadow days. No optimization follows the historical test.

The 26 November eligible-day version permits segmented formal development and
OOS. Store exact real UTC intervals, restart feature warmup within each interval,
and buffer new entries before each interval ends. Never bridge excluded dates
with features, labels or inventory, compress elapsed time, reset cash or invent a
boundary sale. Retained inventory at a gap produces an insufficient-evidence
result, not an endless engineering retry. Once seven eligible OOS dates are
sealed, they cannot be replaced based on results. Legacy protocols remain readable
under their original rules. The existing program upgrades by an append-only plan
with its original fourteen development dates and all trials/results preserved.

**Historical quality alignment, 26 November 2026:** new formal fourteen-day
development and seven-day historical OOS tests use the same daily data standard:
all 1,440 minute snapshots pass native checks, archives are verified, capture
policy is consistent and closed global discovery outages total at most 864
seconds per UTC day. Missing snapshots, unusable or unreviewed selected states,
open/unknown or pool-specific gaps remain inadmissible. Original native flags,
gap records and older frozen results remain unchanged; new source-bound packets
carry a separate verified `historical_native_eligible_days_v2` receipt; the
original continuous v1 reader stays available. Seven ready OOS
days alone establish neither a passing candidate nor a qualification date.
Financial, chronology, trial and future live quote-shadow gates still apply.

The final three days combine untouched testing and quote shadow; they are one
stage. Failed or insufficient evaluation returns a scoped conclusion to memory;
only passing original evidence advances. A closed research gate leaves collection
running; a closed funded gate leaves trading disabled at zero capital. Both need
exact source and fresh accepted evidence, and funded approval additionally binds
the wallet, capital envelope, protection and recovery. New source-approved programs
explore within existing spend, serial compute and queue limits, with ten counted
configurations per complete experiment and every cumulative attempt retained.
Legacy rounds keep their original ten-slot limits. Optional S3-pro search allows at most two submissions per
Shanghai day at depth three. Daily fixed-rule revalidation and weekly replacement
review keep the live book eligible; scaling needs another operator decision.

Systemd independently supervises collection, archives, backups, integrity,
retention and health checks. The authenticated daily dashboard reads their stored
evidence. These services continue without Codex, browser visits or model calls.

## 2. Mission, accounting and authority

One account holds SOL, including idle capital. USDC treasury stays outside
Peritus. Measure net returns, SQN, NAV and drawdown in SOL; USD marks are context.
SOL/USD movement changes the dollar value of the whole account even in cash.

Default token entry allocation is **20% of causal current NAV in total**, across
held positions and pending buys. Descending linear rank weights give a top-five
list 5:4:3:2:1 and a top-three list 3:2:1. Freeze the normalization method; skipped
allocations remain SOL. Fees/rent consume entry reservations, and an independent
SOL cash floor protects operations. Holdings and unresolved buys occupy slots;
new rankings neither reset the book nor open overlapping portfolio vintages.

The model proposes hypotheses, bounded configurations and interpretations.
Reviewed deterministic code owns signals, calculations, accounting and gates.
The model cannot run generated code, inspect sealed evaluation results, deploy
source, change risk/capital, access keys or sign. Only the operator can approve
source deployment, activate an exact funded envelope, increase risk/capital or
clear a latched risk stop. Research pause never stops position protection.

The 26 October collection/dashboard repair approval covers scoped reversible
repairs, necessary reviewed additive migrations/grants and controlled related
service changes with exact rollback bytes and a verified backup. It is not an
unrelated full-deployment, purchase, quota-increase or funded authorization.
The 12 November startup authorization covers the bounded research runtime and
concrete workflow repairs; original spend, trial, financial and source gates stay.

## 3. Fixed architecture and scope

| Responsibility | Selected implementation |
| --- | --- |
| Host and supervision | Existing Ubuntu host; systemd services/timers; locked dependencies |
| Application and state | Python 3.13, FastAPI/Jinja2, local PostgreSQL 18, scoped roles |
| Research workflow | One bounded LangGraph agent with PostgreSQL JSON checkpoints; serial compute |
| Calculations and bulk data | Reviewed Python, Polars/NumPy, streamed native packets and Parquet |
| Permanent remote evidence | Verified encrypted Tencent COS artifacts and database backups |
| Market acquisition | PumpPortal migrations, Helius standard account RPC, bounded DEX Screener activity |
| Transactions | One pinned Node 24/TypeScript package and Python solders; Jupiter v2 build only |
| Signing and submission | Separate local signer/socket; Helius Sender SWQoS-only |
| Dashboard | One authenticated owner application, local browser assets, Caddy HTTPS |

Collector, dashboard, model broker, tool broker and serial job tasks have distinct
OS/database permissions. Experiments receive reviewed source, assigned read-only
data and their own writable output, without network, credentials, database or
signer access. Only the trusted coordinator publishes checked original results.
LangGraph checkpoints own task context; permanent records own facts and authority.

Keep one scheduler and one ASGI worker. Models are bounded asynchronous I/O;
compute is a supervised subprocess. No agent teams, generic shell/SQL tools,
expression compiler, generated-code execution, additional workflow platform,
vector database or second analytics service. No Redis/Kafka/Kubernetes or standing
wallet/social enrichment. Add complexity only for a current measured failure,
the smallest repair, its maintenance cost and an acceptance check. Node, signer
and executor are not prerequisites for collection.

### Inference contract

Every role uses DeepInfra first and official DeepSeek as fallback, with the
pinned DeepSeek V4.1 Flash 1214 contract in versioned configuration. No alternative
provider/model is authorized. At most two primary attempts and one fallback fit
one durable three-attempt allowance, including at most one schema correction.
Auth/credit failures skip repeated primary calls; transient failures retain bounded
backoff; malformed configuration stops. Rolling aliases need verified release
identity before paid use.
Each generation request has 600 seconds within a 900-second broker call. If a
retry cannot fit, the next turn resumes the same operation with its remaining
route slots. Existing spend reservations and provider retry deadlines still apply.

| Profile | Reasoning effort | Maximum output tokens |
| --- | --- | --- |
| Routine classification/formatting | low | 4,096 |
| Research/analysis | high | 32,768 |
| Final source/release review | max | 65,536 |

The DeepInfra route uses `deepseek-ai/DeepSeek-V4.1-Flash-1214` at
`https://api.deepinfra.com/v1/openai`; official uses `deepseek-flash` at
`https://api.deepseek.com`. Both use nonstreaming structured JSON completions.
DeepInfra uses named effort, temperature 1.0 and top_p 0.95; official enables
thinking, uses top_p 0.95 and omits ignored sampling fields. Output caps include
reasoning; a length-truncated response fails. Hidden reasoning is not dashboard
evidence. The current router handles single structured completions; a future tool
conversation must preserve required returned reasoning in provider context.

## 4. Data scope and clocks

Capture snapshots rather than every swap. Supported initial features use price,
liquidity, age, sampled volatility and separately observed vendor activity.
Reserve changes do not identify exact volume, independent buyers or order flow.
Those hypotheses need a separately acquired appropriate dataset.

### 4.1 Point-in-time universe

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

These initial funded-screen constants require release-specific review; they are not measured alpha or funded authority. Record holder/creator concentration and liquidity-withdrawal controls; exclude known pool/program accounts from holder counts. Unknown economically active token controls or unsupported reserve-withdrawal behavior block entry. Token-2022 requires an explicit extension allowlist; see [Solana extensions](https://solana.com/docs/tokens/extensions). Liquidity, signer count, and vendor risk scores do not establish safety or genuine independent ownership.

The first 30 minutes after graduation remain a research extension using the same engine, not a second collector or live strategy. Its experiment must freeze a shorter warmup, feature history, and decision cadence. No fabricated 30-minute lookbacks for a two-minute-old pool. Initial funded eligibility stays unchanged until a separately validated release is approved.

### 4.2 Snapshot-first collection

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

### 4.3 Events and clocks

Snapshot records contain source/decoder/policy identity, account addresses and owners, context slot and commitment, raw balances/decimals, virtual/effective reserves, token controls, quote-mark evidence, sampling due time and actual availability/receipt time. Related account slots are recorded, not replaced with a fictional global simultaneous slot. Optional transaction-derived datasets additionally require signatures, instruction/log identity, actors, integer amounts and transaction ordering. Missing fields/clocks remain explicitly unavailable.

`available_at` is when an observation became usable at the required commitment. Every join and factor uses `available_at <= decision_time`. Preserve transaction/instruction ordering; unknown ordering receives conservative simulation treatment. Deduplicate economic actions across router and pool views; signature alone is not a unique swap key.

Transaction readers explicitly request integer `maxSupportedTransactionVersion=1` and accept legacy/v0/v1 raw JSON layouts. V1 uses inline accounts and preserves `transactionConfig` in the raw receipt; unexpected versions/layouts remain unsupported. Creation proof accepts authenticated program logs or Anchor self-CPI events with the correct event-authority PDA. Repeated migration no-ops resolve only against an earlier verified creation for that mint/slot. See [Solana transaction versions](https://solana.com/docs/core/transactions/versioned-transactions) and [Anchor events](https://www.anchor-lang.com/docs/features/events). Before execution, implement v1 resource/priority-fee semantics explicitly; this reader update does not add signing or trading.

Save arrival evidence from day one. Historical data without receipt clocks uses a declared lag model, never invented live timestamps. See [Solana commitment](https://solana.com/docs/rpc).

### Historical acquisition and acceptance

Forward collection is canonical. An optional recent **24-day** export plus warmup
requires an accepted sample, source/query/license, scoped quote, exclusions,
checksums, point-in-time membership and independent chain cross-checks. No vendor
is contracted or purchase authorized. The exact native-snapshot packet and
isolated import/recovery procedure are in
[CONTRACTS.md](CONTRACTS.md#supplied-historical-snapshots).

Supplied history stays exposed development evidence: it cannot supply native
startup, future untouched validation or financial acceptance. Candles and declared
historical lag can support diagnostics; they cannot invent reserves, controls,
fees or actual arrival clocks. Unknown execution state blocks promotion.

The native audit verifies original raw/Parquet bytes and replays historical
membership without today's registry. Seven continuous observed-cohort days under
one capture policy with verified archives establish sample continuity, not
complete chain discovery or executable returns. Token-2022 support is explicitly
reviewed; unknown economic extensions/control states stay unsupported.

**Historical exception, 12 November 2026:** a fourteen-day subset of the exact
fifteen UTC dates **28 October–11 November 2026** may be used for exploratory
research despite their unresolved discovery gaps. Complete minutes, native audits,
archives, one capture policy, untouched periods, source approval and operational
admission still apply. Preserve the incomplete-history label and unresolved
receipts. `accepted_dates` retains ordinary complete-history meaning;
`history_exception` reports the separate exploratory scope. The exception cannot
qualify a strategy or fund it. Its original future-date requirement is superseded
for exploration only by the separately authorized rolling policy below. Exact
policy is in `config/research/history_exception.json`.

**Rolling exploratory policy, 20 November 2026:** the latest eligible fourteen
completed UTC days within the existing 28-day audit horizon may support research
when all 1,440 snapshot minutes per day have passed the original native audit,
archives are verified and capture policy is consistent. Closed global PumpPortal
discovery interruptions may total at most **864 seconds per day** (at least 99%
connection coverage), measured as the union of original outage intervals. Open
or unknown gaps, pool-specific gaps, corrupt/unusable observations, missing
snapshots, unknown controls and reserved untouched periods remain inadmissible.
The exact policy is `config/research/observed_cohort_policy.json`, included in
reviewed source approval. Daily measurements and all original gaps remain visible;
`accepted_dates` and complete-history retain their original meaning. The 26 November
formal historical quality rule above also applies this threshold to new versioned
development/OOS packets; financial qualification still requires all remaining
gates. No missing price, pool or receipt is inferred. A subsequent legacy ten-slot
round still needs genuinely newer eligible data and at least the existing
seven-day step; clock passage, source changes and exhaustion cannot reset trials.

**Audited-day replacement, authorized 23 November 2026:** exploratory research
may use the latest **14 eligible completed UTC days within 28 calendar days**, even
when they are separated by unusable days. Selection uses native audit, snapshot,
archive, discovery coverage and capture-policy facts only; strategy returns never
choose the dates. The per-day requirements above remain. Keep each excluded date
and reason, the exact real-time intervals and every original gap. Never fabricate
observations, compress elapsed time or carry feature history, pending labels or
unresolved inventory across an excluded interval. The frozen batch/round records
bind the selected intervals permanently; later recovery cannot rewrite them.

`config/research/good_day_policy.json` owns this source-bound exploratory policy.
A new legacy round still shares at most ten counted configurations, advances its first
date by at least seven days and includes at least **seven actually new eligible
days after the previous round's true end**. Existing rounds keep their original
allowance and dates. Legacy segmented development retains its exploratory scope. The 26 November
versioned eligible-day program is the formal segmented path; all financial gates remain. If fewer than fourteen suitable days exist within
the lookback, research waits while independent collection continues.
The 25 November sealed-program protocol in section 1 supersedes those round
stopping/advancement rules for new programs. The 26 November correction selects eligible development/OOS dates, preserving
quality checks, original timestamps and cumulative trial evidence.

## 5. Evidence ownership and reproducibility

PostgreSQL owns controls, ideas/variants/trials, original results, approvals and
financial journals. Parquet holds bulk observations; COS preserves permanent
verified raw, normalized, research and release evidence. Corrections create new
versions. Dashboard views read these owners and cannot create verdicts.

Each run freezes source/dependencies, dataset manifest, universe/features,
configuration, actual split dates, cost model, seeds and evaluator identity.
Original source/configuration/report hashes bind reproducibility. Preserve
completed results and technical failures through retry, eviction and restore;
a missing archived input requires exact hydration, not a replacement experiment.
Artifact mechanics are in [CONTRACTS.md](CONTRACTS.md#native-evidence-and-diagnostics).

Financial accounting uses raw integer token units and decimal money in a balanced
asset ledger. Record swaps, network/DEX fees, tips, rent, flows and corrections.
Actual chain/account effects determine fills; a quote or send acknowledgement
does not. Fees on failed landed transactions remain costs. Refundable rent stays
locked until recovered. Deposits/withdrawals are flows, never profit or a drawdown
reset. Simulated research books remain separate from actual wallet accounting.

For collection-only historical research, a current discovery reconnect that
starts after the frozen development window is an availability condition distinct
from the integrity of that older dataset. The reviewed database classifier may
permit only the fresh, explicitly identified global PumpPortal reconnect with
the exact eligible rolling policy and native auditor, fourteen matching dates,
complete fresh minute capture, and no other operational/resource failure.
Missing, stale, malformed or unknown evidence and gaps overlapping the window
still deny admission. A fresh confirmed recovery may supersede the preceding monitor observation; a
known just-closed gap may bridge at most five seconds before the connected-status
commit. Original live alarms remain degraded. Shadow/funded
protection and financial qualification receive no exception. The model cannot
approve or modify this classifier.

## 6. Strategies and portfolio policy

The initial end-to-end benchmark is liquidity/age-conditioned momentum. It is a
historical reference and registry anchor, without ownership of invention or a
required hypothesis family. Its thesis is excluded from the creation program.
Frozen
configuration selects reviewed features, lookbacks/weights, eligibility, top-N,
entry rules, planned holding/exit policy and normalization. A single feature or
bounded weighted sum is supported; new primitives need reviewed source and
correctness fixtures. Replay, shadow and funded operation use the same Python
feature/portfolio/risk functions, with different data/clock/execution adapters.

Default decisions occur every five minutes. Required history must already be
available, with supported state at formation and explicit delayed endpoints.
The baseline screen is a gross sampled-price diagnostic: it has no fee-aware
order book or promotion authority. Its exact residual calculation, availability,
censoring and diagnostic limits live in CONTRACTS.

The `native_sol_rank_budget_v2` book uses integer lamports and a 2,000-bps total
entry budget. Freeze `linear_rank`, `equal_weight` or `positive_score` normalization.
All-nonpositive scores allocate nothing under positive-score weighting; integer
reservations round down. Before reservation and fill, count pending cash plus
**max(retained entry cost, conservative recovery)** for each holding. Failed or
zero-marked inventory retains its units, basis and slot. Depth/operation limits
may reduce fills; existing positions are not automatically resized. Appreciation
may raise market exposure above the entry budget and prevents added risk.

Unsupported/unsellable inventory has zero risk recovery until defensible executable
evidence exists. Include costs and stranded rent in liquidation NAV. **Drawdown
must stay strictly below 40%**; reaching the threshold latches new entries off,
cancels pending risk and schedules bounded reduction. Stops persist through restart.
The older USDC engine exists for explicit historical readers, not active defaults.

Early-graduation attention, staged exits and rank exits are research hypotheses,
not accepted alpha. Freeze shorter warmup and actual available history; never
fabricate a long lookback on a young pool. Proprietary screener replication needs
original point-in-time rank inputs, not a scraper or invented proxy. Persist
original/remaining units, fill/due clocks, reserved exits and realized flows;
serialize competing exit triggers and resume due work after restart. Missing
balance is unknown and submitted sells do not establish liquidation.

## 7. Evidence-grounded research loop

### Round agenda and scoped learning

Each admitted task retains a bounded research agenda in its immutable context.
It states observable questions, complete comparison costs, dependencies, the
current development scope and conditions for continuing, deferring or stopping.
Its experiment receipt links the original hypothesis, competing explanation,
discriminating test, reviewed measurement, configuration and relevant results.
Plans reserve no trial and their amendments never rewrite a draft or verdict.
Original serial admission and the two-exploration/one-improvement policy remain
authoritative. A question whose complete comparison set exceeds capacity waits.
The fixed depth protocol remains exploratory pending a separately reviewed
qualification protocol.

Published development reports produce an append-only, report-bound factual
digest. It retains each book's own identity, measured sample support, original
insufficiency reasons and numerical outcome. Technical failure, unsupported
measurement, insufficient observations, negative evidence and exact reuse have
different dispositions. A lesson applies to its original calculation, protocol
and development scope; it does not ban an economic mechanism. Historical model
limitations remain opinions under their original capabilities. Current reviewed
measurements determine present implementation support.

Retain sampling and matching diagnostics even when formation fails. Report
eligible groups, fixed matching exclusions, required/observed pair counts,
causal age/depth/price traits, dates, formed tokens and missing outcomes. Repeated
tokens and overlapping horizons are dependent. Missing historical diagnostics
remain unknown. Generic data availability may guide invention; detailed
signal-specific support comes only from counted experiments, without free
threshold searches or previews. Original results are reused before another
admission. Resolving a duplicate proposal does not consume a new trial. Within
that same eight-decision task, remaining decisions and capacity may support a
materially different retained hypothesis, retrieved and grounded without rewriting
its original draft. Repeating the same calculation stops. In a sealed program
with capacity, a task that encounters a duplicate, exhausted calculation or
evidence refusal can hand off one unused draft from its original context.
The same handoff applies when an invention task exhausts all eight decisions
before proposing a calculation or repeats a rejected hypothesis request.
The next draft must have a distinct core and predate the original task.
The review has its own eight-decision ceiling. Its first slot retrieves the
unchanged draft and current memory, leaving at most seven model decisions.
The review cannot invent, switch drafts or start another review. Once the
review closes, the scheduler may select an independent question under the
continuous exploration rules below.

### Independent invention, then grounding

Each new invention task first proposes mechanisms in a separate bounded context.
That context contains the supported market, actual observable inputs, execution
constraints and unranked recent questions. It excludes the baseline recipe,
old strategy cards, backtest rankings, P&L and family winners. The only prior
screen settings shown at invention identify unavailable calculations.
The strict output schema retains the supported planning horizons as capability
constraints. Depth deficit matching requires a 15-minute horizon. Preserve
historical drafts with incompatible horizons in the journal and exclude them
from automatic selection. Check the bounded older reserve when none of the
24 recent notes contains a usable unformalized draft.
Alternate open invention and retained-source-seeded invention using the ordinal
in the previous invention task's immutable manifest. Reviews of retained drafts
leave this ordinal unchanged. Empty attempts and interruptions still count. This changes inspiration, not admission
priority, trial allowances or the two-exploration/one-improvement rule.

Produce zero to three concise hypotheses and select one by causal coherence,
observability and a discriminating test. Never pad the shortlist or rank predicted
profits. Each draft states the market reference, essential setup, trigger,
directional behavior, temporal ordering, prediction, required inputs, competing
explanation and falsifier. A numeric lookback, top-N, name or holding-duration
change alone is a refinement. Economic exit behavior outside the reviewed planned
exit contract requires source review. Do not import the reference project's
market, leverage, shorting, monthly-correlation or execution rules.

Preserve all drafts, the selection and the original model-operation identity in
the existing permanent note journal before retrieving results. Unchosen drafts
remain untested material. An older unformalized draft may be selected after a
current-task full-note retrieval; preserve its original identity and explain the
selection. A compact textual core fingerprint helps detect repetition but proves
neither semantic novelty nor signal independence and grants no family allowance.

Retrieve related permanent evidence across families before proposing a test.
Memory retrieval uses a bounded candidate pool, interleaves owners and note kinds,
and diversifies source domains without ranking returns. Fill spare capacity when
only one group is available. Retain successful, rejected and insufficient results;
technical failures remain a separate operational category. A sparse or failed
implementation is not a ban on a whole economic mechanism. Retained source seeding
uses bounded recent usage and domain breadth, never backtest yield; reusing a
source is not itself a new observation. Search still requires an original named
gap and the existing cache/quota checks.

A hypothesis card records origin, mechanism, causal inputs and availability,
measurable prediction/direction/horizon, falsifier, related work and limitations.
Distinguish cited external claims, explicit operator/model conjectures and measured
Peritus results. A new conjecture may be tested on usable data; it never becomes
an invented empirical observation. Private evaluation disclosure remains sealed.

For the new workflow, exploration cards bind an original draft note. Grounding
must preserve its mechanism, prediction, falsifier, horizon, source IDs and input
names; it cannot rewrite the thesis after seeing outcomes. Name actual reviewed
inputs explicitly (`causal_prices`, `graduation_age`, `physical_quote_depth`,
`age_depth_controls`, `observed_vendor_activity`). Name binding is not evidence of data availability. Missing
inputs or new primitives remain explicit source-review questions; do not disguise
order flow, volume or buyers as price/reserve proxies. The reviewed menu contains
momentum, residual momentum, reversal, steady return fraction, low volatility,
downside resilience, trend acceleration, price-path efficiency, range position,
physical SOL depth growth and one fixed physical-SOL depth-deficit matching protocol.
The `rank_blend` calculation combines two or three distinct simple
feature cross-sectional ranks with reviewed integer weights in {-2,-1,1,2}.
It uses the shared complete causal cohort, centers ranks on [-1,1], and divides
the weighted sum by total absolute weight. Order and common positive weight
scale canonicalize to one configuration. It permits no nested blends, depth
matching, fitted coefficients, extra filters or conditional/matched claims.
Every component must declare its actual canonical predictor inputs. Two reviewed
standalone vendor activity primitives use fresh exact-pool rolling buy/sell
counts or short-to-long rolling volume intensity. The vendor observations are
not disjoint bars, unique buyers or verified order flow; missing is not zero.
They are not blend components. Their actual causal coverage must be measured.

These fourteen calculation types permit distinct cross-sectional price, risk,
path, observed activity and liquidity questions. Every available calculation and its complete configuration
cost reaches independent invention; a short fixed prefix cannot hide later types.
Shared lineage is a conservative accounting key, without a creative-family ban.
The depth protocol requires complete causal histories, age/initial-depth/price
matching, its fifteen-minute horizon, four counted development books and all
mandatory execution stresses. Reserve changes establish no LP-withdrawal or flow
claim. The matched contrast is descriptive, without causal or financial acceptance.
New mechanisms outside this finite menu still require reviewed implementation;
a creative explanation cannot enlarge it or bypass deterministic review.

A newly created card is retrieved with its original receipt and remains the
working card in the same task, allowing a justified experiment without another
cycle of rereading. Repeated identical immutable reads receive bounded feedback.
An input-blocked proposal receives immediate feedback rather than waiting for a
worker receipt that cannot exist. Prefer the least costly discriminating test;
required comparisons and stability neighbours still count. The invention call
uses the original first decision, leaving at most seven further decisions. Empty
attempts are recorded normally; ordinary notes or clock movement do not create
another paid cycle on unchanged facts.

Every fifty admitted invention allocations, mark process review due: examine
mechanism breadth, duplicate calculations, unsupported-input gaps, completed
development evidence, latency and billed operations. The marker changes no gate
or schedule. Distinguish hypothesis breadth, measured signal redundancy and later
return correlation; none substitutes for the others or for financial acceptance.

The trusted registry checks canonical calculation/configuration, mechanism lineage
and development-only signal similarity. Exact duplicates reuse original evidence;
parameter/wording changes share the family. Ambiguous novelty or missing overlap
cannot create another allowance. A distinct explanation with a redundant signal
needs a specific incremental prediction. Names and model-generated IDs do not
control quota.

Use one persistent queue, normally **two worthwhile new-hypothesis opportunities
per one justified improvement**. This is not a daily quota. Improvements need
repeatable cost-aware development evidence and a specific question. Recover
unfinished original work first; otherwise wait when no useful admissible test
exists. Do not repeat unchanged failures, force searches or fine-tune indefinitely.

Before testing, freeze development scope, policy and plan. Atomically reserve
**at most ten counted configurations per complete experiment across all families**
for new sealed programs. Continuous exploration retains all cumulative trials
within existing budgets. Legacy rounds retain their original global ten-slot cap
and stricter idea/batch caps. Screens, failures, final revisions, fixed
references and required robustness neighbours count as specified by policy.
Retries, source changes, restarts, new families and restore never reset them.
Legacy rounds need genuinely new audited development observations and valid calendar
progression, including at least a seven-day batch step and protected periods.
New programs instead use their sealed quality-only 14 + 7 split.

### Named-gap search

Use **Unifuncs Deep Search S3-pro only**, at most **two provider submissions per
Asia/Shanghai calendar day**, including retries and unknown possibly submitted
outcomes, globally reserved durably before I/O. Maximum depth is **3**; the research
token budget remains **10,000**. Two is a ceiling, never a target.

Search requires an explicit knowledge gap after original memory retrieval. Reuse
equivalent completed reports with original timestamps; age alone does not justify
refresh. Seek both supporting and opposing evidence. Preserve attempts, response
hashes, citations, limitations and recovery identity. No alternate search provider,
target-fetch bypass or unbounded polling. Historical Search/Fetch readers remain.

The 12 November request-quota policy removes monetary-ceiling/FX approval as a
search-dispatch prerequisite. Record reported usage and CNY token-cost estimates;
USD cost remains unknown, not zero. This authorization is separate from unchanged
inference USD caps. Prior monetary contracts remain readable. Only the credential
broker receives keys; engineering tests use local fixtures without paid requests.

### Scheduling and recovery

One active agent task, one model request and one compute subprocess. Persist
logical operation and run identities before effects. Lost replies reuse originals.
The worker retains exclusive admission and publication ownership. The planner may
prepare one following proposal while the current worker verifies a frozen packet
or runs its isolated development replay. Each turn needs fresh health and a live
owner. Native integrity keeps its audit/cache fence. Research retention acquires
both worker and planner ownership nonblockingly before removing cached evidence.

Quiet turns persist a waiting reason without a model call. Technical compute has
one bounded retry; deterministic invalid evidence is terminal. Exhausted jobs
retain their attempts/trials. Preserve exact compatible source for unfinished
jobs; an orchestration-only recovery requires the narrow reviewed hash-bound
exception in CONTRACTS, never a new trial. Checkpoints are bounded JSON context,
not another permanent evidence store. Full broker, memory and recovery contracts
are in [CONTRACTS.md](CONTRACTS.md#research-runtime).

The planner and serial worker run on independent timers. The worker checks the
original queue and program lifecycle on its own cadence, including during quiet
planning periods. While an original job holds the worker, a pending proposal
waits without consuming model decisions or retry waits. The worker finishes that
original first, then checks the next proposal through the regular admission gates.

The invention brief checks all occupied screen calculations for the exact
program, policy and ordered development days. It groups settings by feature
and reports omitted counts when the display fills. A selected measurement
with omitted settings gets a focused check against the original scope. Exact
reuse and attempt checks at admission remain authoritative.
An exact technical refusal stays in the task's calculation history. If time and
capacity permit, the task can consider a materially distinct original draft
without spending more decisions trying to reopen an exhausted calculation.

When a nearby test requires an original citation missing from the immutable
card, the planner retains the refusal for that card and calculation. If enough
decisions remain to amend the card and submit the test, it reads the named
published report through the local broker using a current-task receipt. The
model still owns the corrected grounding and the explanation of the unresolved
contrast. The serial worker still owns admission.

The operator authorized continuous invention on 28 December 2026. In a
sealed program with remaining capacity, exhausting one idea leaves other
questions eligible on the same development evidence. After a duplicate,
refusal, empty batch, scoped limitation or terminal model response, use an
eligible retained review first where available. Otherwise start a separate
invention task on another affordable question. Prefer a different mechanism
group and use the existing coverage order. After covering the available
questions, revisit them with a different causal contrast. A repeated core
on the same evidence is journaled and skipped before grounding.

Start the first new question immediately. Space out consecutive unsuccessful
turns on unchanged evidence to protect the existing inference budget. No
task gains extra decisions. A pending operation, provider deadline, open job,
unhealthy gate or unknown capacity cannot authorize a new task. Historical
rounds retain their original limits. A terminal task's unproposed cards
remain untested in permanent memory. External cards, actual results and
new audited development scope still advance the backlog. Within the original decision budget,
an unsupported selected mechanism may lead to an exact retrieved alternative draft
or a scoped limitation. When the planner records an early limitation with at least
four decisions and positive planning capacity left, it gets one review of up to
three original alternate drafts. The review carries the original limitation note
and excludes already considered draft identities and matching recorded cores.
The planner may conclude that none supports a faithful, distinct test. An alternate
requires exact retrieval, grounding, and serial admission. Revisiting deferred
material preserves its original thesis and verdict and requires a justified
opportunity under current admission.

## 8. Validation, qualification and releases

Primary score is net completed-trade return SQN:

`SQN = sqrt(N) × mean(net trade return) / sample standard deviation(net trade return)`

Net trade return is SOL profit after entry/exit costs divided by executed entry
notional. One round trip is one observation; partial exits do not multiply trades.
Zero variance, fewer than two observations or nonfinite inputs make SQN unavailable.
It is neither R-multiple SQN nor a confidence level; dependence across tokens and
days remains. Always report whole-account P&L, inventory, costs and drawdown too.

| Stage | Required frozen rules |
| --- | --- |
| 14-day development | SQN ≥3; positive net SOL P&L; ≥100 completed trades across ≥20 mints; DD <40%; complete counted robust study |
| 7-day validation | Withhold the historical UTC dates from development. Freeze one winner before private evaluation. Report overlap with previous tests. No optimization. SQN ≥3/√2, positive net SOL P&L, ≥50 trades/10 mints, DD <40% |
| New-program shadow handoff | Reuse original 14-day development evidence and the unchanged passing OOS winner; no post-OOS calibration or optimization |
| Legacy calibration | Older batches retain their frozen 14 + 7 calibration protocol and original shared ten-configuration allowance |
| 3-day combined untouched shadow | Freeze/arm finalist before three full future UTC days; positive net SOL P&L; ≥20 trades/10 mints; DD <40%; accepted quote-backed execution/operation |
| Continued eligibility | Unchanged qualified rules; latest 7 days SQN ≥3/√2 and ≥50 trades/10 mints; positive stressed 7-day and recent-3-day returns; DD <min(approved limit,40%); evidence ≤36 hours old |

Each evaluated stage also needs trades on at least three UTC days and positive
aggregate net trade returns on at least 60% of observed trade days. Missing/sparse
evidence is `insufficient_evidence`, numerical failure `rejected`, infrastructure
failure `technical_failure`. A zero-trade completed test is a valid no-signal
result; none of these outcomes disappears from permanent memory.

Predeclare a coarse grid. Select the best comparable SQN only when both registered
±5-minute neighbours have positive SQN and retain at least 80% of the centre.
An edge cannot invent an uncounted neighbour. The full counted population,
references, failed/cancelled attempts and unfinished jobs determine one immutable
batch decision before validation/finalist commitment. Later plateau checks cannot
replace pre-freeze evidence. The √2 adjustment is a policy heuristic, not a
significance claim. Policy hashes freeze all thresholds per batch.

New programs never tune on the seven OOS days. The legacy reader's `calibration`
slot reuses the original fourteen-day development evidence for those programs.
Older batches retain their original calibration evidence. The independent final
test is the three-day quote-backed shadow; there is no extra mandatory three-day
historical holdout. Shadow startup must use actual future commitments,
not nominal/backdated windows. Disclosed or consumed dates stay consumed after
failure, restart and restore. Legacy fixed-date records keep their original readers.

Every report includes net/gross SOL returns, costs, exposure/turnover/capacity,
drawdown, daily distribution, failed/stranded inventory, all trials, dataset/clocks,
comparators and parameter/contributor sensitivity. Mandatory cases are baseline,
doubled uncertain friction, separate 5/15/30-second delays, 20% landed rejection,
half depth, liquidity loss after one hour, a ten-minute feed outage after one hour,
and fixed-hash 20% post-entry unsellability. Apply known fees exactly and do not
subtract embedded quote costs twice. Unexercised treatments stay insufficient.
CONTRACTS defines exact diagnostic comparability and uncertainty limits.

Only original archived development/validation/calibration/shadow, pre-freeze winner
and accepted execution receipts can qualify. Missing evidence stays insufficient,
contradiction rejects, and integrity/loader failures publish no financial verdict.
An original assessment is immutable; premature insufficiency cannot be overwritten
by later favourable quotes. Numeric/simulation gates and model opinions never
authorize trading. Positive local fixtures prove mechanics only.

An eligible release freezes configuration, source/dependencies, actual calendar,
trial/review/gate history, SOL allocation, cost/depth/operation limits and original
assessment. Administrator-owned published bytes are immutable and outside agent
scratch. Publishing neither deploys code nor activates funds. Full contracts are
in [CONTRACTS.md](CONTRACTS.md#qualification-and-releases).

## 9. Daily eligibility and weekly replacement

Permanent ideas, immutable variants and dated evaluator evidence are separate.
Retirement removes current eligibility and preserves all prior results/reasons.
Daily fixed-rule revalidation uses the newest completed seven UTC days plus the
recent three-day subset of that same continuous book. It is not new search or
untouched validation. A missing, stale, failed or insufficient current result
removes eligibility immediately; old passes cannot replace it. Stop new incumbent
entries and reduce inventory through approved exits; hold SOL if none qualifies.

Weekly review is **Monday 03:20 UTC / 11:20 Shanghai**. Compare the full immutable
release library on common audited inputs/dates, source/policy and SOL risk/cost
budgets. Rank seven-day SQN. A challenger must improve SQN by **more than 25%**,
beat the incumbent's recent-three-day return and improve stressed seven-day return
by **more than twice switching-cost return**. Keep ties/marginal changes with the
incumbent. Do not seal an empty decision while required work is unfinished.

Recommendation never activates. Owner adoption requires exact approved envelope,
fresh restricted flat reconciliation, no unresolved transactions/stops and the
original full-library decision. Drain the old book before switching; no overlapping
funded vintages. At most one immutable weekly adoption survives restart/restore;
peaks, stops, failure counts and capital authority persist. Safety stops act
immediately rather than waiting for Monday.

## 10. Execution and signer boundary

One route: Jupiter v2 `/build` with self-managed Helius Sender SWQoS-only submission.
Only decoded approved canonical PumpSwap SOL/wSOL legs and supported setup/cleanup
are allowed. No managed `/order`/`/execute` fallback, direct route adapter, parallel
signed sends or premium/bundle path. Freeze original operation, source, wallet,
amount/slippage and quote window; reserve provider allowance before I/O.

Unsigned acceptance independently checks original account banks, lookup contents,
program/deployment/runtime semantics, full instructions/CPI ancestry, token/native
effects, fees/rent/tips, recipients and exact output bounds. Program allowlisting,
a plausible quote, matching slots or a successful simulation alone is insufficient.
Unknown semantics/effects remain refused or incomplete. Pin reviewed PumpSwap
reserves/fees and official IDLs; slippage is a deterioration bound, not a fee.
Detailed observer/shadow contracts live in CONTRACTS.

Intent → reservation → quote → simulation → persisted signature → submission →
confirmation → finalized reconciliation. Keep one outstanding transaction per
wallet. Persist exact signed bytes before broadcast; a durable send marker
precedes I/O. Timeout/lost reply is unresolved. Observe the original signature
before identical-byte rebroadcast; a different signature requires definitive
failure or expiry/unlanded history plus fresh target/risk/technical evidence.
At most three identical sends and two replacements share original allowances.
Append fork reversals rather than overwriting history. Database loss stops signing
and submission, including exits; no offline admitting journal.

Only the isolated signer reads a dedicated keypair outside the repository. It
accepts original identities over a peer-authenticated Unix socket and independently
rechecks activation, current source, wallet/risk, reservation, message/lookup,
program/effect/recipient, fee and validity bounds before key access and commit.
The executor independently verifies returned bytes/signature; the signer never
broadcasts. Phantom is the operator's funding/inspection wallet, not a seed or API
key to put in environment files. Same-host isolation does not defeat root compromise.

Jupiter/database failure can prevent an exit. Retain inventory, pause new risk,
show the incident and resume only with fresh reconciliation. No guaranteed
liquidation or automatic failover is claimed.

## 11. Risk and funded activation

| Rule | Contract |
| --- | --- |
| Account/allocation | SOL; 20% aggregate entry budget; frozen top-N 1–5; one serial book |
| Drawdown | Strictly below 40% of flow-adjusted SOL high-water NAV; persistent entry latch and bounded reduction |
| Operating cash | Reserve network/gas/rent before entry; no automatic top-ups |
| Execution integrity | Fresh approved release/source, quotes, one outstanding transaction, reconciled balances and durable reservations |
| Proposed execution limits | 50 bps entry impact; 100 bps quote deterioration; quote age ≤5 seconds at signing; emergency slippage ≤300 bps, all subject to exact future review |
| Failure stop | Three consecutive chain failures; once 50 original submissions exist, a failure rate strictly greater than 10% in the last 50 also latches |

Retained basis, unsellable units and unknown balances cannot disappear to improve
risk. Exact loss/peak fractions own the drawdown comparison; evidenced flows adjust
the peak without becoming profit. Entry allocation and stop thresholds do not
guarantee a maximum realized loss. No separate old equal-dollar, USDC reserve,
creator-exposure or 2% daily-loss/5% drawdown defaults remain active.

Modes are disabled, shadow, funded, reduce_only and halted. Funded permits admitted
entries/protective exits; reduce_only permits protective sells; halted admits
neither new action while factual supervision continues. Disabled/shadow transitions
require the existing flat checks. Stop clearance is a separate explicit owner event
over current exact heads and fresh restricted flat state; it neither resets
lifetime loss/counters nor activates capital.

Before an exact canary, separately accept the prospective strategy, program/runtime
and provider evidence, actual wallet/reconciliation, independent position protection,
maximum-load soak, funded backup/recovery and capital/rotation envelope. Envelope
approval alone activates nothing. Scaling, risk increases, new primitives and
source deployments require their own operator decisions.

## 12. Resources, retention and recovery

Use hosted inference and one low-priority compute subprocess, initially bounded
to 768 MiB and one CPU/thread, with measured service/runtime/output limits.
Bubblewrap isolates assigned input and reviewed source; no production database,
network, secrets or other data mounts. Use UTC persistence, synchronized host time,
monotonic elapsed clocks and Shanghai display.

Pause research below **768 MiB available RAM**, **10 GiB free disk** or on live-data
lag; preempt compute to protect held positions. Below **5 GiB free disk**, pause
entries and prioritize reconciliation/verified cleanup. Never rely on swap for
live freshness. Research capacity includes original restored inputs, frozen copies,
compression/output/scratch and capture reserve; elapsed days and archive presence
do not prove it. Before funding, pass a seven-day maximum-admitted-load soak with
no OOM, fresh held state, bounded compute, reliable confirmation and preemption.
If insufficient, review resizing the same host to at least 4 vCPU/8 GiB.

Default local artifact-cache target is **20 GiB**; the free-disk floor is separate.
The operations policy targets 30 local market-data days when capacity permits;
completed bulk research retention is 28 days. Under pressure, only remotely
verified market copies older than the protected **eight days** can be evicted,
with both reader fences. Recently hydrated copies are pinned 24 hours. Never evict
open, corrupt, unarchived or unfinished evidence. Small source/config/manifests/
reports remain local; eligible completed bulk inputs/decisions can expire locally.
Upload closed evidence within five minutes and verify before removal. Keep every
idea, variant, trial, verdict, manifest/checksum, release and financial record
permanently; COS evidence has no automatic expiry.

Activity retention is seven days, routine logs fourteen, errors thirty; unresolved
issue context stays until resolved plus retention. Checkpoint/scratch cleanup may
remove disposable completed context, never permanent conclusions or failures.
Keep database, backups and evidence growth visible. No new host/database platform,
replication layer or automatic purchase is implied.

Local backup cleanup retains at least seven recent copies and seven available
daily recovery points plus the latest restore-tested dump. Only older dumps with
verified COS dump/manifest copies qualify; manifests and remote backups remain.
Successful test scratch needs a matching completion receipt, directory identity
and seven-day age. Only pytest's top-level current links to verified numbered
siblings are allowed. Active or unmarked work, failures and rollback evidence
stay pinned.
Interrupted hydration temporary files need seven-day age, no registration and
both reader locks. System journals are bounded to 1 GiB and 30 days. Cleanup
evidence and stale/failure status appear on the existing daily dashboard.

During collection/research, scheduled dumps and verified COS uploads operate
without Codex. Restore claims need an actual isolated drill. Before funding, add
nightly base backups and continuous WAL archival with a complete seven-day chain;
measure a five-minute off-host recovery point and two-hour restoration. Monthly
isolated drills disable signing and pause research. Restore original artifacts,
roles/configuration and all post-backup chain activity before resubmission.

Restart order: PostgreSQL/control → collection gap recovery → transaction/wallet
reconciliation → held-position monitoring → entry admission → research. Rollback
preserves additive migrations, original evidence, consumed trials/windows, spend,
positions, pending signatures and stops. Destructive rehearsals/tests target
**peritus_test only**, serialized by **flock /tmp/peritus-test.lock**, using disposable
workspace scratch. RUNBOOK owns the exact commands and retained rollback paths.

## 13. Dashboard and independent operation

Use the existing same-host Caddy HTTPS/FastAPI/Jinja/local-assets stack. The public
IPv4 endpoint is sufficient; a domain is optional. Keep automatic public-certificate
renewal and encrypted authentication. No SPA pipeline, analytics vendor, separate
control server or management bearer token.

| Page | Primary purpose |
| --- | --- |
| Overview | Is collection working now, what happened today/yesterday, are resources safe, and what needs action? Show persisted task/progress/waiting and prioritized incidents |
| Research | Chronological stages/allowances, frozen candidates, published statistics/filters, original reports and exact source-bound controls |
| Account (`/performance`) | Recorded SOL NAV/drawdown, flows/costs, holdings and original execution effects; simulations/shadow are separately inspectable |

Pin the active champion before recent configurations. Default views lead with
plain-language status, friendly units and next action; raw hashes, service lists,
audits and recovery detail are expandable. Charts are bounded recorded observations,
not continuous history or current executable valuation. Retain failed/reverted/
unknown effects and gaps. Pages never run models, audits, imports, qualification,
wallet revaluation or full-journal replay.

Research rows identify the actual hypothesis, experiment, candidate/comparison
role, history window and frozen configuration. A shared historical registry name
is not a strategy identity or proof of independence. Display each book's verified
original statistics, including zero trades where recorded; explain unavailable,
untested, preliminary and failed results explicitly. Resolve the shown records
directly rather than hiding evidence outside a recent-publication window.

Poll lightweight stored snapshots about every five seconds. Failed refresh,
stale/missing checks and database/API loss show **UNAVAILABLE**, even with an older
green snapshot on screen. Use percentages only with a known denominator. One
owner account uses Argon2id, opaque server-side sessions, secure HttpOnly/SameSite
cookies, rate limiting, CSRF, logout/password revocation, 30-minute idle and 12-hour
maximum sessions. Protect pages, APIs and downloads. Owner mutations require
current source/revision, exact-command review, receipts and identical-request
recovery through same-tab reload; login never bypasses financial gates.

### Daily operational summary

Show the last complete **Shanghai calendar day**, today's provisional status and
bounded recent history. UTC research-day acceptance is a separate calendar.
Persist collection counts/missing minutes/latest success, archive/integrity/backup/
actual restore status, measured disk/RAM/CPU pressure, supervised jobs and incidents.
Include observation freshness, sample coverage, generated time, quota waits and
a concrete next action. Unobserved intervals/extrema remain unknown. Distinguish
current outage, recovered incident, historical missingness and routine backlog;
a later healthy check must not erase a failure before the daily visit.

Existing supervised checks, issues and deterministic projections own this summary;
no new queue, LLM summary writer or monitoring vendor. Deliberately disabled services
are labelled disabled. Collection/archive/backup/monitor/integrity/retention must
run independently of research, Codex and dashboard visits.

The operator chooses daily dashboard inspection for collection. Optional outbound
receivers are not collection prerequisites. Whole-host loss makes this same-host
page inaccessible and supplies **no independent outage notification**. Funded
external heartbeat, incident receiver and protection acceptance remain separate.

## 14. Budgets, configuration and maintenance

Planning ceiling is $200/month excluding the host, trading capital, network costs
and losses: $150 inference/model work, $25 COS and $25 contingency, with Helius
Free inside fixed quotas. Inference remains $10/day and $150/month, reserved before
I/O; unknown charges stay conservatively reserved. Search uses its separate
operator-approved count/depth policy with recorded CNY usage. Initial historical
acquisition has a proposed $600 ceiling including cross-checks, subject to a scoped
quote and separate purchase approval. No automatic upgrades, paid fallbacks,
quota increases or top-ups. Held-position/reconciliation allowance precedes research.

Versioned configuration owns models, scope, cadence, risk and evaluation policy.
[.env.example](.env.example) lists host/credential inputs; parse dotenv as data,
never shell code. Preserve the existing private `.env` and
`TencentCloud_COS_endpoint`. Never print environment/credential files, provider
URLs with secrets, wallet material or recovery phrases. Give each service only
its needed credentials. Missing model/wallet credentials cannot stop collection;
missing funded authority or protection must block activation. Only the signer
reads its dedicated external keypair file. An endpoint alone does not prove COS
access; use an isolated project-prefix check when acceptance is authorized.

Keep README concise and this framework current. Put procedures in RUNBOOK,
implementation mechanics in CONTRACTS and dated evidence in IMPLEMENTATION.
Remove superseded prose while retaining original checkpoints and immutable readers.
Material changes need a current problem, evidence, smallest selected repair and
relevant acceptance checks. Completed engineering goals are not pending work;
stop after the requested maintenance and concrete handoff.
