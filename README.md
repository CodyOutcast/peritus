# Peritus

Peritus is a private Solana research lab for long-only, post-graduation canonical PumpSwap memecoin strategies. It collects point-in-time evidence, tests numeric strategies and prepares proposals for a separately authorized small live allocation.

The implementation authority is [framework.md](framework.md). Operational commands and recovery are in [RUNBOOK.md](RUNBOOK.md). Local implementation evidence and remaining work are in [IMPLEMENTATION.md](IMPLEMENTATION.md).

## Current state — 22 October 2026

**Trading is disabled, authorized capital is zero, and no live signer/submission process exists.** Foundation and minute collection are deployed. Further portfolio, private-evaluation, unsigned-execution and bounded research-tool code is prepared locally. The latest SOL/SQN changes have not been deployed or applied to the production database. The integrated local suite passed **1386 tests**, including shadow accounting, explicit flat-book successors, streamed recovery and actual restricted-role permissions; these are implementation checks, not strategy-profitability evidence.

| Component | Status |
| --- | --- |
| Foundation | Local PostgreSQL, private HTTPS dashboard, scoped credentials, COS archives/backups and restore checks |
| Collection | Graduation discovery/verification, minute pool/vault/mint state, recorded cohort admission, activity/scouting and gap evidence |
| Research | Audits, immutable idea/configuration memory, serial portfolio replay, fixed stresses/references, attribution and registered lookback grid |
| SOL/SQN policy | Implemented locally: native SOL ledger, rank-normalized allocation, SQN diagnostics/gates, weekly selector and deterministic cycle requests |
| Private evaluation | Actual future validation/final commitments, gap-excluding 14+7 calibration, frozen native-period simulation, once-only release and protected access |
| Execution | Unsigned diagnostics and private modeled SOL inventory/marks/costs/P&L/drawdown journal with isolated recovery; trusted forward runtime, accepted execution evidence and quote-backed qualification remain unfinished |
| Agent | Durable bounded provider router, typed tools/private broker, original-input serial jobs, private archive/restore and agent-isolated inference broker prepared; scheduled LangGraph loop remains unfinished |
| Funding | Disabled; exact wallet/release/capital activation and subsequent scaling need operator authorization |

The refreshed 22 October review found deployed capture gaps and reproduced a
quiet-period datetime bug from cached PostgreSQL state. Its local repair and the
recovered monitoring and scheduled native-integrity slices passed local verification;
none is deployed. Native readiness now reports actual audited UTC dates and
preserves untouched evaluation reservations. Current
collection observations, the finite engineering checklist and remaining external
acceptance are recorded in [IMPLEMENTATION.md](IMPLEMENTATION.md#refreshed-implementation-session-and-collection-recovery--22-october-2026).

The dashboard at **https://43.156.23.137** displays stored status and authenticated evidence. Simulated results, future shadow results and actual funded P&L must remain separate. Missing funded P&L is unavailable rather than a fabricated zero.

## Approved portfolio defaults

The operator approved these research defaults on 21 October 2026:

- **SOL-funded account and SOL reserves.** No mandatory SOL/USDC conversion on entry/exit. External treasury USDC stays outside Peritus. Net returns, NAV, drawdown and ranking are measured in SOL; USD value is contextual.
- **20% total token entry allocation**, shared by every held position and pending/reserved buy. This is not 20% per token. Default weights favor higher ranks: top five uses 5:4:3:2:1; top three uses 3:2:1. The strategy freezes its supported normalization before testing.
- **Strict maximum drawdown below 40%.** At or above 40%, the simulated book latches new entries off, cancels pending buys and schedules reduction. Future funded stops must persist and require operator clearance.
- One account, one strategy and one book; at most five held/reserved positions; planned holds of 5–60 minutes. Default experiment remains top three with a 15-minute hold and five-minute rankings.

The current simulation starts with **10 SOL**, reserves **0.01 SOL** as an entry cash floor, and uses configured per-operation/depth/cost limits. These are experiment assumptions, not funded capital. Fees and setup rent consume reservations. Failed inventory retains both its slot and cost basis. New rankings fill vacancies without resetting existing holding clocks or silently rebalancing positions.

The 20% budget is checked at reservation and again before fill using causal account NAV and retained/marked inventory. Prices can subsequently move beyond the entry target; the policy does not guarantee a continuous 20% exposure or limit dollar loss from SOL depreciation. Old equal-dollar budgets and the previous USDC/10%-gross/2%-token/5%-drawdown defaults are superseded. Immutable historical USDC runs retain their original currency and source.

Exact parameters are in [momentum_replay.json](config/research/momentum_replay.json), [momentum_study.json](config/research/momentum_study.json) and [momentum_stability.json](config/research/momentum_stability.json).

## Numerical research workflow

The primary score is `SQN = sqrt(N) × mean(net completed-trade return) / sample standard deviation`. Returns use net SOL profit divided by executed entry notional, with entry/exit costs included. This is trade-return SQN, not risk-unit/R-multiple SQN. Correlated trades do not establish independent evidence or a confidence level. Zero variance produces unavailable SQN.

| Stage | Default criteria |
| --- | --- |
| 14-day development/optimization | SQN >=3; positive net SOL P&L; >=100 completed trades and >=20 mints; DD <40% |
| Frozen seven-day OOS | No optimization; SQN >=3/sqrt(2), approximately 2.12132; positive net P&L; >=50 trades and >=10 mints; DD <40% |
| Final calibration on 21 days | Choose a robust configuration within the same ten-configuration budget; freeze exact finalist/source |
| Three fresh future days, combined untouched test and quote shadow | Positive net SOL P&L; >=20 trades and >=10 mints; DD <40%; accepted quote-backed execution, no unresolved inventory/order/balance faults and operational checks |
| Daily continued eligibility / weekly ranking | Initially qualified unchanged strategy; fresh matched seven-day SQN >=3/sqrt(2), >=50 trades/10 mints; positive stressed seven-day and recent-three-day return; DD inside the approved limit and <40%; evidence <=36h old |

Require at least three UTC trade days and positive aggregate net trade returns on at least 60% of observed trade days. Parameter selection rejects isolated score peaks: two registered neighbors must have positive SQN and retain at least 80% of the candidate score. All trials, failures, references and final revisions count within the original maximum of ten configurations. Incomplete evidence is distinct from rejection or a technical failure.

The final three-day period starts strictly after the complete 21-day calibration/source freeze, on future full UTC days. It combines the untouched financial test and execution shadow; there is no additional mandatory three-day holdout before shadow. Existing fixed-date reservations and consumed dates remain unchanged. Prepared migrations031–034 carry actual prospective validation dates through jobs/evaluation and exclude the gap from 14+7-day calibration, including cold or delayed research startup. A native simulated evaluation remains separate from accepted quote shadow; local verification and deployment acceptance are distinct.

Weekly comparison ranks eligible strategies by SQN. Switching requires more than 25% SQN improvement, a better three-day return and stressed seven-day return improvement exceeding twice switching costs. Recommendations never activate funding. Handover must drain/reconcile the old book before admitting the replacement.

[policy.json](config/research/policy.json) contains the tunable thresholds. Each batch freezes its policy/hash; revisions apply prospectively, never to rescue an existing failed result. [gates.py](src/peritus/research/gates.py) separates numerical evidence from execution acceptance, and [workflow.py](src/peritus/research/workflow.py) prepares bounded next steps for future agent tools. Neither authorizes trading.

## Data and operating limits

Collection admits at most **200** fresh eligible pools ranked by physical SOL depth. Admission starts at 5 SOL depth; incumbents can remain down to 3 SOL. Every admitted pool's last selection renews a **90-minute follow-up lease**, even after it leaves the research cohort. This is collection selection, not a strategy buy. The total full-observation ceiling is **300 pools**, including follow-up and candidate reads. Existing protected observations take priority; new admissions wait when capacity is exhausted. Backlogs and gaps remain explicit. Coarse scouting continues within remaining request capacity.

SOL-native features and accounting do not require USD marks. The audit records a separate native-SOL continuity flag; missing dollar marks remain missing context. Data still needs canonical proof, supported token controls, raw checksums, point-in-time membership, sufficient coverage and verified archives. Minute snapshots do not establish intraminute fills or stops.

Development exports support up to **21 observed days**; manual replay/study/stability default to the exact 14-day development interval. Calibration uses those 14 days plus seven actual validation days, excluding any gap. The optional fixed factor diagnostic remains seven days and stays disabled in collection-only operation. Memory, archive hydration, input-size and runtime limits still apply. Exported development data can never become untouched evidence.

One server runs Python, PostgreSQL, the dashboard and serial research. systemd supervises services; Parquet stores bulk data; Tencent COS stores verified permanent archives and backups. LangGraph will hold task context only. The model proposes configuration, while deterministic code owns calculations and authority. No generated-code execution, unrestricted shell, signer access or agent teams.

All configured model roles use DeepInfra first and official DeepSeek fallback for the pinned DeepSeek release. Shared model caps are **$10/day and $150/month**. No recurring model loop or automatic subscription upgrade is enabled. [application.toml](config/application.toml) owns infrastructure limits; secrets remain outside prompts, source and run artifacts.
