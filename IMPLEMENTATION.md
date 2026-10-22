# Peritus implementation ledger

Persistent objective activated 21 October 2026; **bounded by the operator's
22 October revision in [GOAL.md](GOAL.md)**. Complete the approved engineering,
prioritize unattended collection readiness, rehearse delayed manual research
startup, perform bounded cleanup, then mark the engineering goal complete and
stop. Waiting for history, profitable strategies or optional improvements is not
part of this goal. This file records evidence and next actions; the framework
owns product requirements. Historical slices below do not override the revision.
No production deployment, migration/data write, restart, paid purchase, signing,
transaction submission or funded activation is authorized by this objective.
Never read private environment/credential files. Destructive DB fixtures are
restricted to `peritus_test`. Preserve the existing uncommitted workspace.

## Current completion contract — 22 October 2026

Use GOAL.md's finite acceptance and stopping contract. Update the existing
requirement inventory with concrete evidence and explicit local/external states;
do not label unfinished local components externally blocked. Prioritize capture
health/backup/alerts and collection-only controls, finish approved engineering
including the disabled funded path, and rehearse the delayed-start lifecycle.
Fix the development/validation timing conflict and propagate actual future
validation dates without including intervening gap data in calibration.

Review affected components for obsolete active rules and needless complexity at
major subsystem completion and once before final handoff. Record concrete cleanup;
defer optional polish instead of extending the goal. Finish with separate
engineering, deployed collection, research-data and live-trading readiness states,
plus exact deployment/acceptance dependencies. Do not wait for market data or
performance to close a genuinely completed engineering goal.

## Operator policy update and concurrent-session handoff — 21 October 2026

The operator approved **SOL reserve/accounting**, a default **20% TOTAL token entry allocation** across held and pending positions with frozen strategy normalization (default descending linear rank weights), and **maximum drawdown strictly below 40%**. These supersede USDC reserves, equal dollar budgets, former 10%/2%/5% exposure constants and the proposed 2% daily-loss/5% drawdown pair. Source defaults and research tests use the same SOL book; no live capital or deployment was authorized.

Adopt the versioned SQN workflow: development 14 days >=3/100 trades/20 mints; frozen OOS seven days >=3/sqrt(2)/50 trades/10 mints; bounded calibration on all 21 days within ten configurations; then one exact finalist on three full future UTC days combining untouched testing and quote-backed shadow, net SOL P&L>0/20 trades/10 mints. All stages require DD<40%, at least three UTC trade days and >=60% positive aggregate trade-return days. Parameter neighbors must be positive and retain >=80% of candidate SQN. Weekly ranking uses fresh matched seven-day SQN with >25% improvement and separate switching-cost/recent-return checks. Policy changes are prospective and hash-bound.

Implemented locally: `engine/{money,allocation,replay,screen,study,analytics,evaluation}.py`, `research/{metrics,gates,workflow,policy,spec,selection,registry,finalists,evaluate,evaluation_spec,dataset}.py`; native SOL journal and no conversion flows, causal normalized reservations plus fill-time rechecks, retained failed inventory, exact drawdown fractions and reduction latch, streaming net trade statistics, parent report/gate arithmetic checks, native-SOL continuity independent of USD marks, bounded anchored 14/21-day exports, denomination-aware public reports, and additive migration 019 for actual future final dates. Historical source/results and earlier migrations remain unchanged. New policy hashes cannot silently reuse an existing batch. The native evaluator remains simulated/unqualified; complete quote-shadow execution, qualification/revalidation, graph scheduling and funded components remain unfinished.

The other running Codex session explicitly acknowledged these policies and separate file ownership through the local Codex IPC. Both sessions serialize destructive `peritus_test` suites with `/tmp/peritus-test.lock`. That session continues execution proof work and has not edited the shared policy/docs. Its current prepared work includes migration 018 immutable/deduplicated program-byte/deployment evidence and exact reconstruction/restore checks, plus `execution/rpc_evidence.py` handling original-wire versus parsed-semantic CPI provenance and same-execution native/token/fee/lookup metadata. These observations do not establish full nested effect policy, conservation, safe deployed binaries, fills or signing authority.

Current acceptance is local code/tests only. No production migration/write, service restart, deployment, provider purchase/call, signing, submission or funded activation was performed for this change. The historical slice notes below retain their original measured facts; current requirements are the updated framework and configuration.

Local verification for the SOL/SQN alignment: **634 tests passed** in the complete locked suite, including real Bubblewrap reproducibility, restricted-role/retention/recovery regressions and additive migration 019 in `peritus_test`. SOL-specific tests cover aggregate weighted reservations, exact balanced lamports without conversion, USD-mark invariance, retained failed inventory, exact <40% drawdown boundaries, SQN/sample/time-distribution arithmetic, frozen numerical verdicts, weekly ranking/hysteresis/cost checks, fixed development export boundaries and actual prospective final commitments/disclosure denial. The existing Starlette/httpx deprecation warning is unchanged. After the final hypothesis/falsifier text cleanup and configuration-hash regeneration, **116 targeted portfolio/research/registry/report regressions passed**. Python AST/configuration JSON and whitespace checks also pass.

## Execution transfer/rent slice — 21 October 2026

The complete integrated suite now passes **742 tests** (91.69s), after 398 focused
execution/security checks. The SOL/SQN policy and additive migration 019 are
preserved. All tests that reset the database run under `/tmp/peritus-test.lock`
and remain restricted to `peritus_test`; the process finished and lock released.

Prepared `execution/{observation,token_flows,native_flows}.py` extend the immutable
unsigned diagnostics. An explicit same-bank Rent post-account profile preserves
the original v0 candidate/message/blockhash/compute bytes and requires no new RPC.
Observed rent parameters determine exact protocol minima. Token equations check
raw quantities, controls/extensions, direct Pump recipients and ancestry, and all
account deltas; native equations explain exact fees, System funding, ATA rent
creation/prefund deficits, WSOL transfers and full close refunds. Balanced hidden
recipients, incorrect rent/fees/refunds/identities, readonly writes and unexplained
deltas fail. Definite mismatches are terminal private rejections and replay without
new keys/RPC. Native observations are bound to candidate and full simulation-result hashes;
recognized initialize/sync/close operations now reconcile through them, including
transient WSOL with neither a pre nor a post token row. Explicit uninitialized/closed
states preserve absent observations. Missing or unproved lifecycle stays incomplete.
Durable real-RPC shape and restore tests cover provenance, metadata, rejection and
cached reuse. Review identities pin the new code/config and official source hashes;
AST/JSON/whitespace pass. The existing Starlette/httpx warning remains.

These subproofs do not complete every token/ATA lifecycle, shared Jupiter transfers, all
nested program policy, AMM-owned account rent, exact fee/output economics, deployed
binary/runtime acceptance or final chosen compute simulation. All global effects,
simulation, financial/fill/signing/submission authority remains false. No production
changes, service activation, private credential reads, funded authority or real
quote/model/mainnet RPC occurred. Continue lifecycle/CPI/economic proof, then the
persistent SOL shadow book, qualification, model runtime and disabled funded code.

Next source review: the pinned Pump SDK 2.1.0 appends a conditional pool-v2 PDA
and buyback recipient wallet/ATA to v1 buy/sell CPIs. The current strict role
binder deliberately refuses such tails until their exact identity/control policy
is implemented. Extend only the bounded canonical SOL paths, then reconcile
actual split fees/output quantities. The SDK exact-quote simulation fixture uses
USDC specifically to avoid the SOL buyback path; it is not evidence that SOL
fee/recipient economics are already covered. Source pointers and hashes are in
local_work/execution-proof/STATUS.md.

## Current CPI tails, volume rent and actual trade bounds — 21 October 2026

The complete locked integrated suite now passes **823 tests** in 92.27 seconds.
The affected execution integration set passed 256 tests before the final foreign-
mint case. AST checks cover 116 Python files; public config JSON and source
whitespace pass. The test process is terminal and the shared test lock released.
The existing Starlette/httpx deprecation warning is unchanged.

`execution/cpi.py` now requires the exact SDK 2.1.0 v1 remaining-account profile:
conditional readonly canonical pool-v2 PDA, then configured readonly buyback
recipient and writable canonical WSOL ATA. It rejects missing legacy tails,
extra/reordered/foreign accounts, privilege escalation, bad token/native controls
and unsynchronized native balances. The token/native flow ledgers include the
bound buyback recipient. Unknown AMM-owned pool-v2 bytes remain explicitly
layout-unreviewed; a derived address is not a decoded control-state approval.
The fixed research/auditor IDLs and historical evidence remain unchanged.

UserVolumeAccumulator checks use its pinned serialized prefix, exact user/PDA,
AMM owner, strict bools and counters, observed allocation length and zero tail.
Native proof covers its direct Pump creation and prefunded transfer/allocate/
assign paths using the same simulation bank's rent and post state. It checks
funder/ancestry/owner/space, exact rent deficit, rent exemption and zero starting
lamports for createAccount. The allocation is observed rather than guessed from
serialized length. A discovered combined-cap gap is fixed: account rent must fit
maximum_setup_lamports separately, and wrapped input must fit the frozen input;
unused trade funding cannot cover excess rent.

`execution/trade_bounds.py` consumes only candidate/result/order/build-bound,
reconciled token evidence. Actual transferred input includes all quote fee legs;
buy input must be positive and within its cap, exact-base output equals its
argument, sell input equals the frozen amount, and output meets all frozen
minima. The actual transferred mint must match the frozen base/quote asset.
Balanced zero-output, excessive-input and wrong-quantity traces now fail even
when all recipients and account equations reconcile. Missing evidence remains
incomplete with null observed amounts. Definite mismatches are immutable private
rejections, retained/reused without a new RPC or better-result retry. Root node/
Pump errors retain priority over downstream effect diagnostics.

New durable tests exercise current address-based CPI profiles, missing-tail and
trade-bound rejection, complete parsed metadata, original fee/rent/message/profile
identity, and terminal cached replay without keys/RPC. Official SDK tarball/source,
upgrade documentation and Anchor reference hashes are pinned in
config/research/simulation_review.json. Source semantics do not establish accepted
mainnet binaries, runtime behavior or an actual financial fill.

Still open: exact same-execution AMM curve/fee arithmetic, all nested ATA/token/
fee/event policy and shared Jupiter effects, final chosen compute simulation,
accepted binary/runtime evidence and the persistent SOL shadow book. Opaque
pool-v2 controls remain unreviewed. Then continue qualification/revalidation,
model runtime, local disabled funded components and the full requirement audit.
SOL accounting, total-20% rank allocation, strict DD<40%, SQN stages and additive
migration 019 are preserved. No production/migration/service change, real quote/
model/mainnet RPC, private credential access, signing, submission or activation.
All global CPI/effects/simulation/financial/fill/signing/submission flags stay false.

## Same-bank quote model and ATA identity follow-up — 21 October 2026

The complete locked integrated suite now passes **908 tests** in 94.23 seconds;
342 focused execution checks passed first. New arithmetic/durable cases passed
47 checks and associated-account policy cases passed 38. AST covers 119 Python
files; public configuration JSON and tracked/untracked source whitespace pass.
The test process is terminal and the shared database test lock released. Existing
Starlette/httpx deprecation only.

Prepared `execution/amm_economics.py` consumes source-bound reconciled tokens and
actual trade bounds. Reserve quantities come from the simulation's own pre-token
vectors; fee/mint bytes come from its same-bank readonly post observations.
Canonical pool/vault/mint/creator/recipient identities are rechecked there. The
pinned v1 model explicitly assumes preserved virtual-reserve/fee-bucket fields;
it does not claim independently proven pre-account bytes or accepted deployed
semantics. There is no substitution of an earlier probe's balances or fee table.

Integer comparisons cover dynamic tiers, fixed mayhem supply, creator absence /
enabled override, signed virtual reserves, fee buckets that cannot fund sells,
LP-retaining post reserves, and separately rounded aggregate protocol/creator
fees. Exact-quote buys have a dedicated pre-shave rounding/excess adjustment /
net-minus-one curve guard; the research v1 exact-base budget search is unchanged.
Actual fees are included in actual input, never charged twice. A conserved and
amount-bounded but economically inconsistent simulation becomes an immutable
`amm_model_disagreement` rejection; replay needs no new keys/RPC or better result.
Missing evidence remains incomplete, never a zero quote or old-state fallback.

A match is `matched_model`, not a financial acceptance. Intermediate buyback split
rounding is still unreviewed; only its zero/full endpoints have unambiguous local
arithmetic. Opaque pool-v2 state, v1 field invariants and deployed/native runtime
semantics remain explicit review dependencies. Every global effects/simulation/
financial/fill/signing/submission flag remains false. Primary SDK/source and the
v1 field-invariant document hashes were checked; the SDK's USDC localnet case is
not SOL mainnet or buyback acceptance.

ATA checking now binds exact six-account create/idempotent frames to the wallet
payer and canonical bound user/wallet/protocol/creator/buyback targets, program,
owner and mint. Pool-vault creation is excluded. Contextual immutable-owner size
queries and initialization must use the actual ATA frame/program/target with
reviewed bytes, account order and privileges. Token-2022 needs the supported empty
immutable-owner extension in post bytes; initialized/duplicate/late calls and
changed init identity/order fail. Tests include complete transient WSOL and new
Token-2022 ATA rent/init/transfer paths. Those scoped facts do not approve all
remaining CPI calls or shared-router behavior.

Review also exposed a general ownership gap: a canonical recipient address plus
balanced quantities did not by itself prove actual account ownership. Token
reconciliation now rechecks pre/post/derived-initialized mint, owner and program
against every bound transfer role, including wallet and fee accounts. A fully
balanced credit at the correct address with a foreign actual owner is rejected.

Next: finish contextual PumpFees and self-event CPI decoding/binding, resolve
unreviewed split/control semantics without invented rounding tolerance, complete
shared Jupiter wallet effects and final chosen-compute simulation. Then continue
persistent SOL shadow accounting, qualification/revalidation, model runtime and
local disabled funded components before the complete requirement audit. None of
those broad requirements is considered finished from passing this suite.
SOL/rank-total20%/DD<40%/SQN policy and migration 019 remain unchanged. No production
write/deployment/migration/restart, real quote/model/mainnet RPC, credential/key
read, signing, submission or activation occurred. Authorized capital remains zero.

## Scoped CPI fee queries and self-events — 21 October 2026

The locked integrated suite passes **937 tests** (98.74s), including 29 new
statement checks. `execution/statements.py` strictly decodes the two pinned
PumpFees queries and Anchor Pump/Jupiter self-events with exact lengths, scalar
bounds and no trailing bytes. Query accounts/ancestry, event-authority PDA,
available role/amount/rate/market-cap observations and original source hashes
are checked. Definite disagreement is an immutable private rejection; replay
needs no new RPC or keys. The full official IDL and Anchor source hashes are
recorded in `simulation_review.json`; the additional schema does not change the
native financial decoder's frozen schema identity.

Decoded events remain program statements, never balance, fill or P&L evidence.
Unreviewed reserve timing, fee-field and router amount/AMM meanings stay explicit;
RPC account lists do not attest runtime signer privileges. Missing observations
remain incomplete. Full statement/CPI/effects/financial/signing authority stays
false. Shared-wallet/intermediary effects, final chosen-compute simulation and the
other requirement gaps below remain active. SOL policy and migration 019 are
preserved; no production or funded action occurred.

## Shared-router wallet token boundary — 21 October 2026

The locked integrated suite passes **982 tests** (98.70s). The new 45 wallet
boundary tests include exact-wire and parsed transfers, both sides/three Pump
methods, nonzero intermediary balances, refunds, balanced wrong outcomes,
missing/source-mismatched observations, wallet-only WSOL cleanup and immutable
durable rejection/replay. A focused 144-test run and final 94-test boundary/CPI
run passed. AST covers 123 Python files; public JSON and whitespace pass.

`cpi.router_edges`, `token_flows` and `wallet_boundary.py` bind only canonical
wallet/intermediary input funding, input refunds and output distribution under
the actual shared Jupiter swap. Program, owner, writable roles, depth, parent
and before/after Pump phases are checked. Pump amount sums exclude router
transfers. Net wallet input/output must equal actual bounded Pump amounts;
gross input funding cannot exceed the frozen order even when refunded. Both
intermediaries require their own same-execution pre/post observations and exact
preservation of starting balances. Conserved traces that retain wallet funds,
spend intermediary dust or sweep its prior output are rejected. Fee-role alias
with a wallet token account is refused. Native setup/cleanup identifies the
wallet's WSOL separately; shared-authority WSOL cannot become its rent refund.

These are narrow observed arithmetic/recipient checks, not deployed router or
runtime signer acceptance, complete CPI/fee/rent proof, persistent shadow
accounting or fills. All full-wallet/effects/financial/signing authority stays
false. Missing evidence remains incomplete. No extra RPC, migration, service,
production action, signing or activation; policy and migration 019 preserved.
Next: explicitly derived chosen-compute candidates and final simulation without
rewriting the original frozen v1 candidate or reusing its result as a new one.

## Explicit chosen-compute candidate and final diagnostic — 21 October 2026

The complete locked integrated suite passes **1035 tests** (109.03s). Forty pure
derivation checks and thirteen durable final-stage checks are new; 91 focused
execution/boundary checks and the final SQL admission/authority test passed
before integration. AST covers 127 Python files; 23 public JSON files, shell
syntax and tracked/untracked whitespace pass. Existing Starlette warning only.

`execution/compute.py` derives an explicit `unsigned_v0_compute_candidate_v2`
from one original immutable v1 measurement. Its limit is the integer ceiling of
120% measured units capped by the original candidate; reduced headroom is recorded.
Only the unique compute-limit quantity bytes may change. The parent/build,
remaining instruction bytes and account order/privileges, lookup contents,
payer/signature count, original blockhash, expiry and source limits stay bound.
Parent/full-diagnostic/new-message/wire hashes are distinct identities; a capped
unchanged wire still requires its own fee query and simulation. Failed, changed,
future-dated, expired or authority-promoted measurements are refused, and a
derived candidate cannot become another optimization parent.

Prepared additive migration **020_final_compute_simulation.sql** and
`execution/final_simulate.py` freeze the separate candidate before RPC. They
bind the completed original measurement, same review/fee policy, exact compute
formula, source hashes and false authority. The existing wallet exclusion fence,
execution quota, original window, at most three technical attempts, restart
backoff and unchanged candidate apply. Definite node/value/effect failure is an
immutable rejection; no better-result retry or blockhash/quote refresh. The final
diagnostic independently reruns token/native/trade/wallet/model/statement checks;
first-result balances cannot stand in for the final result. Original v1 cache and
SQL schemas remain unchanged and refuse the v2 representation.

Tests cover private/stale-column grants, SQL source/quantity/authority/timing
tampering, cancellation/wallet fencing, technical retry bounds, terminal reuse
without keys/RPC, and actual isolated PostgreSQL dump/restore. Preflight and
restore checks include the new table, uniqueness and permanent guards. This is
still an unsigned diagnostic: complete deployed/native/CPI/effect/fee acceptance
is absent, and final/full financial/fill/signing/submission flags remain false.
Migration 020 is prepared only; policy-owned 019 and approved financial defaults
are unchanged. No production migration, key read, service, signing or activation.

Next: persistent SOL shadow economic targets, reservations, shared cash/inventory,
recovery and conservative cost evidence; then qualification/revalidation, bounded
model runtime, disabled funded components and the full requirement audit. Opaque
pool-v2 controls, buyback/event semantics and deployed/native acceptance remain
explicit review dependencies; no synthetic test is accepted financial evidence.

## Persistent SOL targets and pre-quote reservations — 21 October 2026

The locked full suite passes **1097 tests** (120.54s). There are 62 new shadow
checks; the focused shadow/quote/access regression passed 108 checks. AST covers
131 Python files, with 24 public JSON files, shell syntax and tracked/untracked
whitespace checked. The existing Starlette/httpx warning is unchanged.

Prepared additive migration **021_shadow_reservations.sql**, `execution/shadow.py`
and `shadow_operations.py` freeze one book per configured wallet/candidate source,
verified source checksum, SOL specification and verifier/configuration hash.
Causal ranked targets record their feature-evidence hash and frozen normalization.
Exact rational weights floor one TOTAL 20% budget to integer lamports; nonpositive
score vectors allocate zero. Existing pending entries retain their original rank,
budget and clocks across re-ranking, count toward shared allocation/slots/cash,
and cannot be silently expired or recycled after release.

All-in reservations include bounded modeled network fee, refundable rent and
rounded uncertain friction before deriving quote input. Rank allocation, remaining
aggregate capacity, minimum SOL cash and maximum operation apply independently.
The quote operation and reservation commit atomically through a shared transaction;
failed quote admission leaves neither a new operation nor reserved cash. No RPC is
performed by reservation admission and no invented chain expense is booked.

The immutable root and append-only command/projection/hash chain reconstruct each
transition, quantities and authority from source. SQL independently checks rank
weights, cost/cash/quote identity, clocks and the exact projection; book-row locking
serializes concurrent writers. Explicit release is once-only and causal. Private
grants remove stale column access, preflight includes both tables, and restore
guards cover source/chain/authority. Tests exercise actual PostgreSQL dump/restore,
missing/changed journal evidence, SQL cash/inventory/authority/weight/quote tampering,
concurrent duplicates and competing ranks, source corruption and verifier drift.
The journal refuses appends above 100000 events rather than dropping history.

This version is deliberately an all-cash reservation stage of the required book:
it has no settlement command and cannot manufacture held inventory from unsigned
diagnostics. Its NAV is the unchanged simulated SOL cash, not on-chain balances or
an assumed inventory mark. Feature hashes alone do not establish trusted strategy
computation. Held-plus-pending allocation, balanced settlements, conservative marks,
actual costs, deposit-adjusted high-water/DD<40% latch, exits and accepted forward
shadow evidence remain required. `local_work/execution-proof/SHADOW_REQUIREMENTS.md`
maps those requirements to current evidence and gaps. All financial/fill/trading
authority remains false. No production migration, service, signer or activation;
policy-owned 019 and the approved financial policy are unchanged.

## Durable model-operation boundary — 21 October 2026

The latest locked integrated suite passes **1109 tests** (127.68s). Twelve new
model-boundary cases plus existing provider/access checks passed 33 focused tests.
AST covers 132 Python files; 24 public JSON files, shell syntax and source whitespace
pass. Only the existing Starlette/httpx warning remains.

Review found that the existing router's lock was instance-local, and each call
created a fresh retry identity. `ModelRouter.complete` now holds one dedicated
PostgreSQL session lock across router instances/processes. A watchdog cancels
in-flight work after connection loss; explicit checks precede provider metadata,
cost reservation and paid I/O. Cancellation and interrupted requests retain
unknown charges. Cleanup rolls back failed transactions and closes an unusable
lock backend, preventing a pooled session from retaining a leaked lock.

Prepared additive migration **022_model_operations.sql** and optional stable
`operation_id` bind exact prompt/profile/token/probe identity and LLM policy.
Completed bounded structured results are checksum-verified and reused without
keys, release queries or paid calls. Changed inputs/policy and terminal failures
cannot replay as new work. Persisted route slots survive interruption: at most
three attempts, one fallback, original jittered retry time, unchanged allowance.
Missing/unknown usage remains charged; provider spend and terminal logical results
are permanent. SQL binds a stored result to its completed provider request,
rejects nonfinite charges and protects terminal request/operation identities.
Manual calls without an operation ID intentionally create a new logical request.

Private grants/preflight and restore guards cover logical results. Tests include
two independent router pools, cancellation, deliberate termination of the lock's
backend restricted to `peritus_test`, resumed primary/primary/fallback exhaustion,
cached corrupt-result refusal and actual PostgreSQL dump/restore without new
provider I/O. All provider responses are mock transports; no paid model request,
credential access, production migration or service activation occurred.

This is a prerequisite for the required bounded agent, not the agent itself.
Bounded streaming/release parsing, schema repair within the same allowance,
approved typed tools, LangGraph/checkpoints, notes/source retrieval, independent
review, serial research scheduling and restart/run publication remain required.
See `local_work/agent-runtime/NEXT.md`. Shadow settlements/inventory/marks/exits,
qualification, disabled funded code and the complete requirement audit also remain
open. Approved SOL/total20%/DD<40%/SQN policy and migration 019 stay unchanged.

## Bounded model responses and one schema correction — 21 October 2026

The locked integrated suite passes **1168 tests** (138.44s). There are 59 new
protocol/repair checks; the focused provider/repair/fence/access run passed 56
tests before the final decimal-scale edge case. AST covers 137 Python files;
25 public JSON files, shell syntax and tracked/untracked whitespace pass. The
standing Starlette/httpx warning is unchanged.

`research/model_protocol.py` streams both public release metadata and paid HTTP
responses through a 2 MiB byte bound, explicit encoding/length checks, disabled
redirects and total deadlines. Error bodies are closed without retention.
Strict JSON rejects duplicate keys, nonfinite numbers, invalid Unicode/NUL,
excessive structure and non-object roots. Generated content has a separate
256 KiB ceiling. Release HTML uses a bounded text parser rather than a pathological
tag-removal regex, ignores script/style data and still refuses changed aliases.
Accounting whitelists bounded numerical usage; malformed or unknown estimates
retain reservations, including unrepresentable decimal scale. Provider reasoning
and arbitrary usage text never become stored evidence or correction context.

`model_contracts.py` admits a reviewed Pydantic class that forbids extra fields,
freezes its JSON schema/source identity, adds its schema to the original prompt,
validates strict JSON types and revalidates cached output. It grants structural
validity only; a model result still cannot decide financial gates or execute code.

Prepared additive migration **023_model_schema_repair.sql** and `model_repair.py`
freeze one correction plan from an actually recorded schema-invalid response.
It retains source request/response SHA, contract/prompt hashes, sanitized error
codes and at most one later request link. The fresh correction contains original
task plus trusted schema/error codes, never invalid output, untrusted field names
or hidden reasoning. One correction POST consumes an original route slot; a
cancelled, failed or invalid issued correction cannot be repeated, and a final-slot
failure cannot add a fourth request. Unknown charges remain spent. Model and
validation/response identities are immutable; SQL cannot promote an invalid
original response into a valid operation result.

Review found a second restart issue: a provider's Retry-After hint could be lost
on cancellation. Its delta/date deadline now persists and survives interruption.
Inline waits are at most 60 seconds; longer admitted deadlines defer rather than
being shortened, and hints beyond one day stop without premature retry.

Private grants/preflight and restore guards include correction records. Tests
cover streamed truncation/oversize/redirect/encoding and total timeout closure,
usage corruption, one correction on primary/fallback, original three-slot bounds,
interruption before and after issuance, key-free cache reuse, SQL rejection,
private access, and actual PostgreSQL dump/restore of an unissued plan followed by
exactly one correction. All paid-provider traffic is mocked. Public primary docs
were read and their hashes recorded in `model_output_review.json`; no real model
call, credential read, production migration, service or funded action occurred.

Next: approved typed catalog/register/submit/read/proposal/note/source tools, then
the small LangGraph graph, private durable checkpoints and serial task scheduler.
The shadow settlement/inventory/mark/DD/exit, qualification/revalidation, disabled
funded and full-audit requirements remain active. Financial policy and migration
019 are unchanged; all financial/fill/trading authority remains false.

## Typed research tools and private local broker — 22 October 2026

Prepared additive **024_research_tools.sql**, `research/tool_contracts.py` and
`tools.py` provide fixed catalog/candidate reads, bounded configuration registration,
anchored run submission/status, checksum-bound development report projections,
untrusted scoped notes and source excerpts, and separate advancement proposals.
Financial policy fields cannot be generated by the model. Stability counts all
five mandatory variants atomically against the original ten-trial allowance.
Gross screens cannot propose financial advancement. A proposal cannot create a
validation commitment, gate result or activation.

Run submission pins the counted variant, batch, original source archive and exact
14/21-day catalog; it queues work without starting compute or reading a reserved
period. SQL enforces one running job, two technical attempts, one assigned result
and immutable terminal state. Call UUIDs and input/result checksums reuse one
committed effect across concurrent retries and actual test-database dump/restore.
Deferred guards bind notes/proposals to their exact typed request and receipt.
Private grants, stale-column revocation, preflight and restore checks cover all
five tables. Typed output identities now also hash the defining module, capturing
the nested tool validators in that reviewed module.

`tool_client.py` gives the model process a bounded Linux-local interface without
an evaluator pool, raw artifact reader or arbitrary SQL. `tool_broker.py` owns the
fixed trusted calls. Both ends check peer identity; private directory/socket
permissions, strict one-frame JSON, connection/byte/deadline bounds and one active
tool limit admission. Failure replies contain fixed codes. Reply loss preserves
the original call ID; shutdown cancels transactions before awaiting server closure.
An actual cancellation test found and corrected the reverse shutdown order.
The manual-only prepared unit has no Install section, requires a separate review
marker and passing access preflight, and receives only key-free evaluator settings.
It is not installed, started or enabled.

Locked full integrated verification passed **1226 tests** (155.33s). Focused
tools/model/access/foundation verification passed75 tests; tools/broker passed57
before one additional restricted-evaluator test. Three final transaction, restore
and actual evaluator-grant checks passed. AST145/publicJSON26/shell/whitespace
pass; the prepared broker unit passes systemd syntax verification. The existing
Starlette/httpx warning remains. The interrupted earlier full run has no terminal
result and is not counted. Saved full output: local_work/execution-proof/typed-tools-suite.txt.
No model, quote or mainnet call, private credential read, production migration,
service action, signing or funding occurred. Capital remains zero and policy019
is unchanged. Review scope: `config/research/research_tools_review.json`.

Next: execute queued jobs through a serial source/dataset-pinned coordinator with
bounded retry and loss recovery; then the small LangGraph loop and durable
checkpoints/context/review. The existing manual research entry point refreshes
inputs and cannot substitute for original queued-job recovery. Search/Fetch,
shadow settlement/inventory/marks/DD/exits, qualification, disabled funded code
and the final requirement audit remain open.

## Frozen manual research kernel — 22 October 2026

Follow-up review found that manual development coordination saved a source archive
but mounted the live checkout into its worker. That allowed a change between
freezing and compute to produce a report claiming the earlier source hash.
`run.pinned_kernel` now restores the exact archived source using the existing
bounded member/checksum/dependency-lock verifier and runs that private source
in the same network-free sandbox. No dependencies are installed. Private
chronological evaluation already restored its committed source and is preserved.
Cancellation waits for the bounded restoration thread, including a second cancel
or archive failure, before removing private scratch.

The actual registered portfolio coordinator test changes the copied runtime
engine after source freezing to raise if executed. The archived engine still
publishes one checksum-bound research-only result; original-source replay reuses
that result. Two thread cancellation cases and the complete replay/frozen-source/
private-evaluation/cache regressions pass **56 tests**. The final locked integrated
suite passed **1229 tests** (148.61s), with the existing Starlette/httpx warning.
AST145/publicJSON26/shell/whitespace pass; the process is terminal and the test
lock released. Output: local_work/execution-proof/frozen-kernel-suite.txt.
It does not yet implement queued dataset recovery,
the serial worker or graph, and grants no financial authority.

## Original queued-job coordination — 22 October 2026

Prepared additive **025_research_job_evidence.sql**, `research/jobs.py` and
`job_fence.py` implement one trusted development/calibration job or recovery call.
The original counted variant, anchored 14/21-day period, source archive and
two-attempt ceiling remain bound by024. New private assignment rows preserve the
original catalog/gaps and one audited dataset/input hash map. A surviving durable
catalog after a DB-insert interruption is adopted rather than refreshed. Missing
compact input may be rebuilt only from that catalog and must match every original
hash. The restored kernel and native auditor definitions remain source-bound.

One dedicated connection owns the existing research/retention lock and all
authoritative writes, with a250ms watchdog and explicit held-lock checks. Backend
loss stops admission, cancels the owner and kills its actual sandbox child before
publication. Publication on that same backend atomically registers seven durable
artifacts and completes both run and job; connection loss rolls back all of it.
No separate lease/fencing protocol or model database access is introduced.

Complete original output is recovered before consuming a retry. A permanent
sealed-result receipt separates compute from delivery: publication failure leaves
the same run/attempt in `publication_pending`, never another financial evaluation.
Deterministic invalid evidence cannot retry unchanged; at most one technical
retry reuses the original catalog, input map and run ID. Manual research defers
to a running queued job. The broker exposes the publication phase without raw
paths or private catalogs. Published directories explicitly restore the existing
group-read boundary under the worker's private umask. Unpublished packets stay
private. Grant review also corrected stale table-level collector/check access,
in addition to column revocation, while restoring explicit category permissions.

The32 new worker tests pass, including real replay/stability sandboxes on both
periods, later-arriving-data exclusion, output/retry/cancellation recovery, actual
PostgreSQL backend loss during audit/child/atomic publication, actual evaluator
privileges, two-attempt exhaustion, corruption, file-adoption, private grants,
service umask, and isolated dump/restore of pending delivery. Combined job/tool/
boundary/provider verification passed86 tests before the final umask case.
The final locked integrated suite passed **1261 tests** (170.97s), with the existing
Starlette/httpx warning. Its process is terminal and the test lock released;
output is retained at local_work/execution-proof/queued-job-suite.txt.
AST148/publicJSON27/shell/whitespace pass;
the manual-only service unit passes systemd syntax verification.

`research-job` and its prepared oneshot unit run at most one task. No timer,
service installation/start, model/provider call, production migration, credential
read or funded action occurred. Review scope is `config/research/job_review.json`.
Original catalogs/result metadata are database-backed; unpublished source/input/
output bytes remain locally pinned. Full-host recovery and archive/cache lifecycle
for those private packets are still required, distinct from DB restore with
retained files. The graph, checkpoints, scoped context/Search/Fetch, continuous
scheduler/review/UI, shadow settlement/marks/exits/qualification, disabled funded
components and final audit remain active requirements. Policy019 is unchanged.

## Private queued-packet archive and exact restoration — 22 October 2026

Prepared additive **026_research_job_archive.sql** and `operations/job_archive.py`
bind nine logical files to each original job: source at submission, catalog at
assignment, four audited inputs and three sealed outputs. Source/assignment/
input/result transactions stage immutable content-addressed copies and register
fixed original paths, SHA/size and delivery metadata. The evaluator keeps no COS
keys; the collector can read a separate transport tree and update delivery fields
without reading private assignment/result tables or changing identities. Model,
dashboard and check identities receive no archive metadata/file access.

The new `peritus_job_archive` transport group contains only collector/evaluator.
Preflight checks its membership, modes and ACLs plus private jobs/requests roots.
Review found that deployment recursively widened the whole research tree; the
recipe now explicitly shares only published runs/released evaluations. Private
jobs/requests/staging retain evaluator ownership and private traversal. Prepared
broker/job/maintenance units receive only the specific additional writable
transport root; archive delivery remains read-only on that tree. No deployment,
group change or service operation was executed.

Per-hash exclusion covers staging, upload and eviction. Attempts commit before
I/O; cancellation waits for its bounded writer and does not lose unknown delivery
history. A bounded portion of each archive batch prevents queued source/result
starvation. Verified identical objects deduplicate bytes without merging logical
job records. Read-back is bounded by exact registered length and SHA. Review also
found that simple PUT cannot support the existing8GiB artifact allowance: the
installed1.9.44 SDK source and primary docs were checked, and files over8MiB now
use8MiB parts/one upload thread plus full read-back verification. Required scoped
multipart/resume permissions remain a deployment check, not an assumed live pass.

`hydrate-research-job` is a prepared root-only exact-file restore. It resolves
source/catalog/input/output paths from permanent records, refuses unverified,
corrupt, wrong-key and symlink evidence, and restores privately after bounded
checksum/fsync. Its private-root boundary preserves public research parent access.
The proof deletes original private job/request/staging files, actually dumps and
restores peritus_test, hydrates into an empty replacement data root from mocked
objects, and publishes the original sealed result without catalog/audit/compute
or another attempt. This is local data-loss recovery under the same reviewed
runtime, not an actual deployed host-loss drill or actual bucket-policy acceptance.

Only old verified staging copies expire; original bulk rounds/decisions require
a completed job with all nine files verified remotely. Small receipts remain,
recent hydration pins24h, and unarchived/unfinished/corrupt/orphan material is
retained. Completed receipt lookup no longer requires bulk cache bytes. No remote
deletion/expiry is added. Original-input audit also checks actual compressed
growth against three-copy disk headroom above the unchanged capture floor;
resource failure cannot bind a partial dataset or shorten the original catalog.

The final locked integrated suite passed **1283 tests** (180.28s), with the existing
Starlette/httpx warning; terminal process/test lock released. The earlier archive
pass passed1282 tests, and the final compressed-growth guard passed52 job/archive
cases. Complete output: local_work/execution-proof/latest-suite.txt. Earlier
combined archive/job/access/evaluation/retention/foundation verification passed123
tests. AST150/publicJSON28/shell/whitespace and prepared unit syntax pass. Review
scope: `config/research/job_archive_review.json`. All COS calls use mocked stores;
no credentials, real providers, production SQL/migration/deployment/service,
signing or funded action occurred. Approved financial policy019 is unchanged.

Next: a fixed inference broker that preserves agent SQL/key isolation, then the
small LangGraph loop/private checkpoints/context/Search/Fetch/review/continuous
scheduler/UI. The agent must not acquire the private ModelRouter pool merely to
connect inference. Shadow settlement/inventory/marks/DD/exits, qualification,
disabled funded components, operations and complete audit remain in scope.

## Isolated inference and durable budget waits — 22 October 2026

Prepared migration027 records immutable budget-denial observations with SQL-derived
UTC reset deadlines. Restore/replay preserves the original budget and provider
backoff before new release/model I/O; SQL also refuses early resume/reservation.
Budget waits consume no paid slot. Database fence loss remains unavailable with
its unknown charge retained. Original three slots/one fallback/one repair and
financial policy are unchanged.

`research/{inference_wire,inference_client,inference_broker,inference_contracts}.py`
provide a fixed authenticated local endpoint. Agent has neither model keys nor a
private pool; the trusted new model identity receives only four model tables and
its separate environment. Preflight rejects excess grants, stale column access,
DDL and memberships. Fixed contract names, bounded frames/context/time, strict
local schema/source checks and always-false authority flags prevent model-chosen
SQL/import/provider/schema actions. Reply loss/restart reuses original operation
IDs and committed results. Review output remains an untrusted proposal.

The prepared manual-only inference unit has no timer/Install section, requires a
review marker and receives no data write paths. No identity, role, environment,
service or migration was provisioned/deployed. Checks use mock model HTTP only.
Actual peritus_test backend loss and dump/restore, reset preservation, narrow
positive grants, malformed/forged responses, concurrency/cancellation, schema
repair and all route slots are tested. Focused checks:121 passed. Locked integrated
suite: **1325 passed** (195.26s), existing Starlette warning only; terminal/lock
released. Preserved log: local_work/execution-proof/inference-suite.txt. AST156,
public JSON29, shell syntax, prepared-unit syntax and whitespace passed.

Subsystem cleanup: tool and inference endpoints now share one bounded local
socket lifecycle in `local_rpc.py`; shutdown cancels handlers before closing the
listener. Separate wire contracts/identities remain because their authorities
and payloads differ. No second router/retry/billing implementation was added.
Review: `config/research/inference_review.json`.

Next follows GOAL.md: collection-only supervision/alerts/integrity and the actual
future validation-calendar correction precede graph integration. Small graph,
private checkpoints, scoped context/Search/Fetch, serial scheduling, separate
review and UI remain engineering work. Shadow financial book, qualification and
disabled funded path remain required; no result here establishes live acceptance.

## Refreshed implementation session and collection recovery — 22 October 2026

The operator stopped the prior implementation window and explicitly transferred
implementation to this session. Read GOAL.md/AGENTS.md and recreated the active
Codex goal with their finite completion/cleanup/stopping contract. The former
two-session ownership notes above are historical; no other implementation/test
process was observed at takeover. Preserve all existing staged/untracked work:
this repository has no initial commit, so Git is not a usable rollback baseline.
No production service, migration, credential, provider allowance or data changed.

Timeline review: production has migrations001–007 and deployed capture/foundation;
local source has incremental migrations008–028 plus deterministic SOL/SQN
research, protected native evaluation, unsigned diagnostics, cash reservations,
typed tools, original queued jobs/archives and isolated inference. There is no
completed shadow inventory/settlement book, LangGraph runtime or TypeScript
executor/signer package. The finite checklist remains authoritative. Actual
future validation dates and gap-excluding calibration remain **engineering_pending**;
the existing future-shadow019 correction does not fix cold-start validation.

Read-only production observation at **11:57 Shanghai / 03:57 UTC**: the collector,
archive and backup timers were enabled; the optional screen timer was also still
enabled and the new monitor timer absent. Snapshot evidence spans 20 October
09:55 UTC through 22 October 03:57 UTC, with 2184 rounds and only 25 in the preceding
hour. There were 55 unrecovered discovery gaps, overdue activity/scout work and
unproved receipts. Of 17317 market artifacts, one awaited verified delivery and
none was over five minutes overdue; stored backup status was archived at 02:20 UTC.
These are stored metadata observations, not fresh COS read-back, an accepted-date
audit or restore acceptance. No 14 usable development days are established.

Sanitized collector logs show 117 snapshot TypeErrors since 00:00 UTC. Read-only
replay of 758 cached quiet-period rows reproduced 141 TypeErrors: the live
`quiet_since` projection is a PostgreSQL datetime, but `activity_excluded` assumed
an ISO string. Fresh low-activity rows could therefore abort the entire round
until their optional metric aged past its 15-minute validity. Prepared repair
accepts the same clock in both representations; SQL-backed boundary and complete
round tests preserve quiet exclusion and protected outcome capture. Admission
thresholds/policy identity and existing evidence are unchanged; this correction
does not justify resetting valid capture history. Deployment remains external.

Recovered interrupted monitoring work: migration028, aggregate health checks,
revision-bound at-least-once alerts, DB-loss heartbeat, scoped monitor environment,
oneshot/timer and collection-only maintenance/install defaults. Review additionally
fixed a failed heartbeat leaving persisted health apparently healthy; failed
delivery now opens an incident and persists degraded status, with recovery on
the same revision lineage. Receivers use the existing documented alert/heartbeat
environment names, removing the unshipped duplicate MONITOR names. Maintenance
unit descriptions and installer research status now match collection-only defaults.
No monitor or receiver was deployed or contacted. Scheduled native-byte integrity,
full collection readiness controls and operational acceptance still require closure.

Fresh baseline: **1342 passed, one failed** in 205.44s. The failure exposed a queued
job watchdog racing an expected SQL refusal before rollback; a rejected statement
retains its session lock. The prepared fix treats only InFailedSqlTransaction as
an expected watchdog observation and continues probing. Foreground SQL refusal
still propagates; actual backend loss still cancels work. A deterministic test
holds INERROR across watchdog ticks and then tests real backend termination.
Capture/jobs focused regression: **40 passed**; monitor/access/retention regression:
**43 passed**. Final locked integrated suite: **1346 passed** in 203.64s, terminal
exit 0 and lock released. Log: `local_work/execution-proof/refreshed-acceptance-suite.txt`.
The old 1325-pass entry and failed refresh baseline remain historical evidence.
All 158 Python files parse, 29 public JSON files and application TOML parse,
deployment/restore shell syntax and affected systemd units verify, CLI help and
tracked/untracked source whitespace pass. Unit verification reports only unrelated
host-unit deprecations; pytest retains the existing Starlette/httpx warning.

| Readiness at this checkpoint | Evidence / remaining dependency |
| --- | --- |
| Engineering | Pending: locally verified repairs and recovered monitor; ten finite local checklist areas still require completion |
| Deployed collection | Pending/degraded: measured missing rounds, repair undeployed, monitor absent and optional screen still enabled; operator owns rollout and receiver/restore acceptance |
| Research data | Not ready: fewer than two elapsed days of partial capture, no accepted-date audit and no 14 usable development days; preserve valid history and audit actual coverage |
| Live trading | Disabled/not ready: zero authority/capital; local funded components, accepted runtime/execution/forward evidence and exact operator activation remain prerequisites |

Required next sequence: finish this collection slice's verification and concrete
rollout handoff; close remaining collection integrity/readiness work; implement
actual future validation/calendar calibration across SQL, exports/jobs, evaluation,
workflow and UI; then finish the remaining finite engineering checklist. Do not
resume the former open-ended CPI-proof/re-audit loop or wait for future history.

## Scheduled native integrity and usable-day projection — 22 October 2026

Prepared migrations **029–030**, `operations/integrity.py`, `audit-collection` and
the collection-only integrity timer close the scheduled native-byte audit gap.
The trusted key-free evaluator reuses `dataset.extract_round` to verify original
raw/derived checksums, clocks, decoded accounts, admission and controls. It does
not invoke a research catalog, export, model, provider or financial evaluator and
does not insert research disclosures. Only aggregate coverage/readiness reaches
the authenticated dashboard. Private round results are append-only, source-bound
and included in database backups/restores; original capture remains unchanged.

Identity includes exact native audit/decoder/schema/review sources and each round's
original manifest, membership, policy and artifact identities. PostgreSQL JSON
initially exposed a session-timezone difference in the calendar fixture; additive
migration 030 binds identity to UTC without rewriting 029 or previous audit rows.
Delivery/cache-presence changes do not change source identity. Changed source
metadata invalidates that audit's current acceptance and schedules replay; a new
auditor version rechecks retained evidence without resetting valid capture time.
Retain the exact reviewed deployed source bundle on every authorized upgrade.

Each task checks at most 60 rounds and admits new round work for at most 60 seconds,
with a 180-second systemd ceiling, 25% CPU, 512 MiB memory, idle I/O and existing
memory/disk floors. The existing research/retention singleton prevents competing
cache eviction and concurrent audit writers; no extra daemon or coordination
layer was introduced. The timer runs 60 seconds after completion. Missing/corrupt
original evidence may retry after an hour; a native observation audited unusable
does not become usable by waiting. File loss after a successful audit still needs
verified exact archive hydration before consumption; no original data is rebuilt
from current chain state. Current failures and task loss remain visible incidents.

The projection covers 28 recent UTC days and distinguishes missing minutes,
unaudited/changed/unusable evidence, archive verification, capture-policy changes,
unrecovered coverage gaps and absent native observations. A complete day requires
1440 distinct minute-aligned, timely, successfully replayed rounds under one
capture policy, original archive keys/verified delivery and no overlapping
unrecovered gap. The 14-day suggestion uses the latest consecutive compatible
accepted days and excludes still-reserved untouched validation/finalist dates.
Auditing those dates does not disclose them. USD marks remain reported context;
their absence does not invalidate native SOL continuity. This data gate alone
does not enable research or qualify execution; deliberate engineering/operational
enablement remains the separate controls/lifecycle requirement.

The overview reads stored snapshots only, exposes accepted dates, per-day missing
coverage/archive/blockers and audit identity, and shows independent monitor quota,
disk/clock and last-recorded-backup headroom. Stale, unavailable or waiting status
cannot promote a previously ready projection. The installer clears the old
readiness projection after changing deployed source, preserves all capture/audit
evidence, and enables the new integrity timer with the collection-only tasks.
Permission reset/preflight deny private audit records and identity calls to model,
research and web roles, including stale column grants; restore checks cover
permanence/identity guards, index and UTC binding.

Verification: full locked suite **1352 passed** in 212.40s. After the final
reserved-date refinement, **83 focused regressions passed** across collection,
access, auth, commitments and private evaluation; the final waiting/stale UI
refinement passed its additional focused check. Fixtures include actual native
account replay and PostgreSQL
dump/drop/restore, corruption despite changed metadata, archive-key mismatch,
resource refusal, restricted real evaluator grants, duplicate/restart scheduling,
and 14 complete SQL calendar days with missing/provenance/gap/untouched-date attacks.
The calendar is explicitly labeled mechanics, not accepted market or profit data.
Shell/unit/JS syntax, Python AST, public configuration and whitespace checks pass;
only the existing pytest warning and unrelated host-unit deprecations remain.
Logs: `local_work/execution-proof/collection-integrity-*.txt`.
The final seven integrity regressions also pass after binding audit identity to
the shared AMM source and locked dependencies. A key-free reviewed source bundle
is retained as `local_work/execution-proof/collection-integrity-source-1a342faace4454549e1f34c5c257b0a3ce6de97603a9a81e10c8bf059a877978.tar.gz`
(288145 bytes, SHA-256 `c47df26be308aebe4a1e04f6a6cb8ea064379d6d80db149a1f94dc06725575bb`),
with adjacent metadata/migration hashes. It is local evidence, not a deployed or
remotely verified source archive.

Cleanup: reused the one native replay implementation and the existing singleton,
service identity, archive-key layout and status/incident publisher. Removed a
duplicate SQL identity computation via one bounded materialized aggregate.
Retain applied migrations and historical audit versions; their identities are
necessary evidence. No new dependency, generalized framework, remote service,
financial gate or research/transaction authority was added. No production write,
restart, rollout, credential read or real provider/receiver call occurred.

This closes the local collection-supervision/integrity row. **Engineering remains
pending** for the other nine local checklist areas. Deployed collection/data/live
readiness remain pending/disabled as previously observed; operator rollout,
receiver receipt/missing-heartbeat proof and actual accepted history are external.
Next local priority is the required actual future validation calendar and
gap-excluding 14+7 calibration, then the remaining finite engineering/rehearsal.

Narrow production recovery is separately reviewable: the deployed activity module
diff contains only the quiet-clock representation repair. Prepared
`local_work/execution-proof/apply-quiet-clock-hotfix.sh` checks exact old/new module
hashes, retains the original root-owned module, stages an atomic replacement,
restarts the collector once and restores the original on failure. Shell syntax
passes. An asynchronous operator question requests authority for only this module
and restart. **No approval has been received and the script has not run.** The
tool's question-posted acknowledgment is not operator approval. Continue independent
local engineering; do not infer authority from elapsed time or this handoff.

## Actual prospective validation and gap-excluding calibration — 22 October 2026

Prepared additive migrations **031–034** and `research/calendar.py` implement the
required cold/delayed-start correction. New SOL batches use `prospective_v2`;
immutable fixed-v1 plans, commitments, results, jobs and consumed periods retain
their original reader and source hashes. The original 14-day development dates
stay fixed. A selected counted source with passing audited development/numerical
evidence commits seven actual full future UTC validation days after its real
freeze. Delayed startup does not backdate either freeze or validation. Batch
nominal v1 end columns remain historical/planned metadata; current registration,
jobs, exports, commitments, evaluation and UI use the actual commitment dates.

An actual validation release must pass its complete private verdict, native
coverage, numeric gate and exact source/config/date bindings before calibration
can queue or reserve additional remaining trials. Missing/failed/insufficient
validation cannot unlock it. No new configurations are admitted during frozen
validation; SQL independently preserves that phase restriction and the original
ten-configuration cap. Finalist freeze stops further configurations. Existing
counted references/neighbors retain their configuration/source identities.

Calibration binds two original intervals: 14 development days and seven actual
validation days. Its catalog discloses only those intervals, excludes intervening
raw records/gaps, and stores both windows in the permanent original assignment.
Native freeze recomputes expected minutes/observed hours from their union rather
than the outer calendar span. Missing minutes, archive verification, unsupported
selected controls and overlapping unrecovered gaps prevent its data gate.
Replay/study/factor features reset between intervals; no decision loop runs
through the gap. The conservative book retains inventory, cash and risk latches;
unresolved boundary inventory/pending entries prevent a passing gate rather than
being silently liquidated or removed. Buffered final entries allow normal exits
before each observed interval ends. Final shadow freezes only after calibration
and starts on three full future UTC days after the actual finalist freeze.

Evaluation contract `chronological_execution_v2` carries actual validation and
final freezes; runtime and SQL require completed actual periods before assignment
or release. The historical v1 serializer deliberately omits new fields so existing
assignment/result hashes do not change. Private catalog/report/source reuse,
bounded attempts, sealed output, restore checks and disclosure permanence remain
unchanged. The UI and typed tool projections show actual dates or an explicit
awaiting-freeze state, never nominal future evidence presented as observed.

Resource correction was necessary for this required path: the documented measured
quote-bearing density projects about 6.4 GiB uncompressed for seven days at 300
full states, about 19.2 GiB for 21 days. The prior 8 GiB streaming bound could not
support that accepted scope. The new ceiling is 32 GiB uncompressed; compressed
artifact/packet byte limits, 768 MiB worker memory, 600-second runtime, capture's
10-GiB disk floor and measured three-copy admission remain independent and can
defer a job. Original catalogs now use the existing membership-SHA representation
instead of repeating up to 200 pool addresses per minute; raw evidence still binds
every member. A measured labeled four-artifact round projects 46.6 MB of catalog
and 37.0 MB of source manifests across 21 days; records with more artifacts remain
subject to the existing 128-MiB catalog ceiling and file publication limits.
No larger in-memory dataset, new provider request or extra paid infrastructure
was introduced. A timeout or insufficient host still reports unavailable work;
it never shortens the assigned dates or passes a partial export.

Local focused verification: **109 passed** across prospective calendars, private
workers, exports, tools, registry, SOL policy and compatibility. First startup
after 14 days and delayed 45-day startup commit future validation; synthetic source
scores are labeled mechanics, never profitability. Tests reject incomplete,
disclosed, unpassed and gap-contaminated evidence; exercise v2 actual source in
Bubblewrap, private evaluation and exact database dump/drop/restore; restore
noncontiguous calibration sealed output without recatalog/audit/compute; and
retain failed inventory across the gap. Legacy recovery fixtures explicitly keep
their fixed calendar. A one-round diagnostic fixture now asks for one hour;
the current default 14-day path correctly waits instead of opportunistically
exporting whatever shorter history exists. Python AST 162, public JSON 29, JS/shell
syntax and whitespace checks pass. The full locked acceptance suite passed
**1361 tests** in225.45s (terminal exit0; lock released). The final counted-neighbor
binding/access checks passed28 tests. After bounded cleanup,90 relevant calendar,
registry, worker, evaluation and access checks passed, including private restore
guards. Logs: `local_work/execution-proof/calendar-acceptance-suite.txt`,
`calendar-final-neighbor-access.txt`, and `calendar-cleanup-regressions.txt`.
The only pytest warning remains the existing Starlette/httpx deprecation.

Cleanup: actual intervals have one SQL authority and one small Python UTC helper;
shared native audit, chronological kernel and original-job machinery are reused.
Removed the duplicated prospective shadow validation block from entry-cutoff
calculation and the unused nominal-period classifier (its only caller was its
own test). The actual chronological evaluator owns interval/buffer checks; fixed
plan arithmetic remains solely for immutable batch-schema compatibility. CLI
planning now returns development intervals and awaiting-freeze states instead
of presenting nominal future dates as committed. Preserved necessary immutable
v1 readers and applied migrations.
The current job review/configuration and framework now describe actual intervals,
private archive recovery and the required 21-day streaming allowance. An additional
22 prospective-calendar/frozen-source checks passed after that review cleanup.
Final key-free reviewed source bundle:
`local_work/execution-proof/prospective-calendar-source-38b5168ce2826397eea39f0dd424eea36de6d4a7f7efee9a0fd3e1425f28b280.tar.gz`
(292994 bytes; SHA-256 `17bd92d852249daa2395b501b728bfd742a0e02f911075fdcd9bb481b7d12e40`).
Adjacent JSON records migration hashes and terminal test logs. This is retained
local review evidence, not deployed or remotely verified storage acceptance.
No policy thresholds or budgets changed. Production hotfix approval is still
pending; no production write/restart/migration, credential read, provider call,
signing or funded authority occurred. Overall engineering remains incomplete;
eight local checklist areas remain pending after this calendar row closes.

## Conservative modeled shadow accounting — 22 October 2026

The interrupted local reservation work now has a v2 modeled inventory kernel,
`execution/shadow_accounting.py`, through the existing private journal and shared
balanced raw-asset `engine/ledger.py`. Additive migrations **035–043** preserve
the applied v1 migration/reader and independently enforce v2 transitions. No new
dependency, process, provider call, public/model endpoint or execution authority
was introduced. The current problem was concrete: the old journal could reserve
cash but could not carry positions, measure net returns or recover economic state.

Implemented mechanics: exact held-plus-pending rank/cash/top-N allocation at
reservation and modeled buy; locked rent, net conservative full-position marks;
zero unavailable/stale inventory value; preserved basis/holding clocks and failed
exit slots; bounded retry clocks; explicit modeled external flows; balanced costs
and SOL P&L; exact maximum loss/peak and persistent strict DD latch/cancellation/
reduction. Quote-embedded fees are counted once; read-only failures charge no
invented network fee. Labeled fixture landed-failure gas and rent return exercise
accounting, not real transactions. Provider-origin rent refunds remain refused
until an account-evidence adapter supplies proof. Stored reports replay permanent
events, bind source/config/book/head/as-of, and stay `qualification_eligible=false`.

Retained successful builds supply quote observations without new I/O. Original
request ID, evidence/order hashes, amounts, source/wallet and request-start-based
ten-second freshness are bound independently in SQL. Latency cannot refresh a
quote. Modeled booking time starts the full original holding period. Clock and
optional-state SQL corrections preserve canonical UTC strings and reject null
evidence. Restore checks replay every v2 transition and require the complete
migration chain. Private grants/preflight cover all new helpers. Restricted-role
testing exposed a harness omission of uppercase `PUBLIC` in grant lists; fixing
its parser makes those real deployment revocations execute in the test as well.

Focused verification initially passed **96 checks**, including actual isolated
database dump/drop/restore, exact recovery, direct SQL projection forgery,
stale-column/helper grants, original mocked provider evidence, exact 40% boundary,
flow/latch/failure retention, duplicate results and v1 compatibility. The complete
locked suite passed **1376 tests in 235.21s**, then **109 checks in 15.06s** passed
after final verifier dependency binding and unused-import cleanup. Existing
Starlette/httpx deprecation only; shell syntax, AST/JSON and tracked whitespace
checks pass. Logs: `local_work/execution-proof/shadow-accounting-full.txt` and
`shadow-accounting-final-source.txt`. Fixtures are labeled mechanics and remain
unqualified. No deployed collection, research-data or live readiness follows.

Retained key-free bundle:
`local_work/execution-proof/shadow-accounting-source-eb6aea74c3eb586cb475bbb4758e82de3aab26de092351361b9d83dfbda8f116.tar.gz`
(299549 bytes, SHA-256
`6ce453046008947b99b97152c96afc82181ab6aef5006a291e5d581fd2e84775`).
Adjacent JSON binds migration hashes, logs and remaining local work. No production
SQL/write/migration/restart, credential read, real provider call, signing or
submission occurred. The earlier production hotfix still awaits approval.

Bounded cleanup: reuse the existing journal, quote admission, raw Ledger and trade
statistics; keep historical v1 replay/frozen sources and applied migrations only
for recovery compatibility. Replace obsolete active all-cash review statements
with v2 accounting semantics and separate unfinished runtime admission. Independent
SQL equations are retained as the existing private financial write guard, not a
second execution process. Current explicit bounds remain; flat-book closure/
rotation and projection lifecycle, trusted forward decisions/admission, full
prospective coverage and qualification integration are still required local work.
The shadow checklist row therefore remains `engineering_pending`. External
runtime/binary acceptance and actual prospective observations are not substituted
by fixture scores. The overall objective remains active and incomplete.

## Flat shadow lifecycle and streamed recovery — 22 October 2026

Additive migrations **044–045** remove the permanent one-book-ever wallet limit
while preserving exactly one active modeled book per wallet. An explicit immutable
`shadow_book_close` receipt requires the exact terminal head/projection and no
pending entry or held position. Closing cannot clear inventory, manufacture a
sale or change the old risk latch. Python and SQL deny all subsequent writes;
concurrent new opens reuse one successor with its last closed predecessor and a
causal creation clock. Each successor is a separate unqualified experiment, not
a reset of old P&L or funded activation. No automatic rotation was enabled.

Recovery now streams **64 stored projections per batch** through one shared
incremental verifier, retaining every v1/v2 chain, semantic, quantity and digest
check. The old fetch-all path could materialize up to 100000 projections of
64KiB each; streaming bounds the serialized batch to 4MiB plus current state and
duplicate identities. Shared/exclusive root locks keep journal and closure reads
coherent. No persisted shortcut/checkpoint or second financial authority was added.
Position quote admission now returns the original admitted order after restart,
including original clocks; changed minimum output or position identity is refused.

Positive restricted-role testing caught a real deployment permission omission:
PostgreSQL row locks require UPDATE on a column. The evaluator now receives only
`UPDATE(id)` on the immutable root. Actual updates remain refused by its permanent
trigger. Model/web/research/collector identities retain no closure/economic access;
stale column grants are revoked and preflight covers the new table. Restore checks
verify enabled lifecycle guards, flat terminal heads and one active successor.

Verification: **106 focused checks passed in 18.79s**, followed by **1386 full-suite
tests in 241.72s**. Includes real isolated database dump/drop/restore of closed
v1/v2 lineage and a 66-event book crossing the streaming batch boundary; concurrent
opens, nonflat/held closure rejection, direct post-close SQL denial, successor
backdating, receipt/trigger corruption, actual evaluator row locking and forbidden
root updates. Logs: `local_work/execution-proof/shadow-lifecycle-{focused,full}.txt`.
Existing Starlette/httpx warning only; AST/JSON, shell syntax and tracked whitespace
checks pass. Retained bundle:
`local_work/execution-proof/shadow-lifecycle-source-222dabf2158f62e641b878cc50712c161d893cbb2894813589421443c231319b.tar.gz`
(300702 bytes; SHA-256
`a7c6dbe105b476ced42823e354fc41d9e6daacc95680ff65dbd2257ce78dc803`).
Adjacent JSON binds migration/log hashes and remaining work. No production change,
credential read, real provider call, signing, submission or funded grant occurred.

Bounded cleanup: replace the all-history memory materialization with the same
incremental verifier used by ordinary replay; reuse existing root/event tables,
private grants and wallet serialization. The one new receipt table solves a
current immutable flat-handover requirement; no service/dependency was added.
Retain v1 readers and applied migrations for original evidence/recovery. Update
obsolete active one-root-ever and future-lifecycle statements in config/runbook.

Next required integration is trusted source-bound forward decisions, prospective
admission/coverage and serial quote/exit/capacity handling. A labeled fixture
calculation found **3 of 25** normal feature scores exceed the current target's
18-decimal scale (for example `-0.0022225926574548083`). Preserve exact engine
ranking/normalization when fixing that input contract; do not round/retune scores
or weaken evidence gates. Qualification/revalidation/releases, bounded graph,
disabled funded components, controls and the full rehearsal remain required.
The shadow row and overall engineering therefore remain pending.

## Finite engineering acceptance checklist — 22 October 2026

Each pending row is required local work; deployed acceptance is tracked separately.
Historical slices are evidence, not a reason to enlarge this finite scope.

| Required item | State | Source / checks / next action |
| --- | --- | --- |
| Collection-only supervision, integrity, resources, alerts/independent heartbeat | locally_verified | monitor028/integrity029–030, native replay/capture repair, source-bound actual-day projection, collection-only install/retention, private grants and isolated restore; full1352 plus final83 focused regressions; deployed receipt/restore/history acceptance remains external |
| Supplied historical export acceptance | engineering_pending | native audit/export exists; bounded provenance/schema/coverage acceptance with labeled fixtures |
| Deterministic SOL/SQN research and bounded trials | locally_verified | engine and registry/study/metrics/gates regressions; simulated evidence stays unqualified |
| Actual future validation dates and gap-excluding 14+7 calibration | locally_verified | migrations031–034, calendar.py, actual dates in registry/commitments/jobs/exports/evaluation/workflow/UI; strict two-interval14+7 calibration, trial phases, complete future UTC periods, real v2 private worker and isolated restore; full1361 plus final90 relevant checks |
| Private native evaluation and exact original job/archive recovery | locally_verified | migrations012–014/024–026, actual restricted roles and DB/private-file-loss recovery with mocked storage |
| Model transport, spend/retries and typed tools | locally_verified | migrations022–024/027; inference-suite1325 includes fence loss/replay/restore/budget/grant checks |
| Small bounded graph, checkpoints, serial scheduler, scoped context/review/Search/Fetch | engineering_pending | use existing isolated clients, stable IDs and authoritative records; no generic shell/agent teams |
| Conservative held inventory, settlement/marks/costs/P&L/DD/exit recovery | engineering_pending | private modeled accounting035–045 covers inventory, balanced assets, marks/costs/P&L/exact DD, explicit flat closure/linked successor and streamed isolated recovery; trusted forward decisions/admission, prospective coverage and scheduler drain/capacity remain |
| Qualification, immutable releases, daily revalidation/weekly replacement | engineering_pending | numeric gates/selector and simulated release exist; integrate accepted evidence/unchanged rules |
| Disabled executor/signer, intent/reconciliation/risk/activation code | engineering_pending | zero capital/hard disabled; implement/test without real signing/submission |
| Authenticated controls, readiness/stages and recovery UI | engineering_pending | auth/dashboard exist; project authoritative status and manual gates |
| Whole mechanical lifecycle, collection-to-manual research rehearsal | engineering_pending | labeled fixtures including unavailable/duplicates/restart and denied live activation |
| Final bounded cleanup/audit and concrete deployment/rollback handoff | engineering_pending | reconcile source/config/recipes/docs after required changes; then close goal |
| Deployed collection acceptance | external_acceptance_pending | operator: authorize reviewed rollout and verify live freshness/archives/backups/alert receipt/independent watcher |
| Research-data readiness | external_acceptance_pending | operator/data owner:14 usable audited actual development days, provenance/archive/headroom acceptance; uptime insufficient |
| Live strategy/execution/capital acceptance | external_acceptance_pending | operator: reviewed binary/runtime/quotes, prospective evidence, exact funded envelope and authority; no activation authorized |

Current readiness: **engineering pending; deployed collection acceptance pending;
research-data acceptance pending; live trading disabled/not ready**. Prepared local
checks do not certify the currently running deployment. Stop after required local
engineering, rehearsal, audit and actionable external handoff; do not await history
or profit. Optional polish is deferred and cannot prolong this goal.

## Requirement inventory

| Requirement | Present implementation / evidence | Remaining work |
| --- | --- | --- |
| Foundation, authentication, archives, recovery | `web/auth.py`, `operations/cos.py`, deploy units/restore check; isolated fixtures | Preserve regressions; later financial WAL/restore and load soak |
| Point-in-time capture and admission | `data/{segments,snapshots,capture,verification,reconciliation}.py`, native evidence audit | Seven accepted days and complete readable discovery evidence are external acceptance, not elapsed-time assumptions |
| Historical acquisition | Native forward evidence supported; no vendor contracted | Bounded supplied-export acceptance/provenance path; provider sample/license/purchase external |
| Deterministic research and single book | `engine/{screen,amm,ledger,replay,study,analytics}.py`; frozen source/dataset reports | Accepted quote/cost coverage and SQN-stage execution acceptance; exposure/ownership comparisons remain explicitly limited diagnostics; no invented intraminute fills |
| Robustness and attribution | Fixed 10 cases, counted lookback grid, recorded creator concentration/sensitivity, time blocks | Broader registered evidence where feasible; economic ownership cannot be inferred from creator alone; no wallet clustering project |
| Finalist memory | Migrations 011/013, `research/finalists.py`; prospective binding/disclosure/abandonment and once-only evaluation/release tested | No qualification from reservations; future-calendar timing requires accepted prospective evidence |
| Native capture access | Migration 012 aggregate health, scoped OS/SQL upgrade, evaluator-only exports, boundary preflight; restricted-role DB and drift checks; private evaluator requires passing preflight | Deployment/preflight acceptance remains external |
| Chronological evaluation | Migrations 013/014, prospective commitments, private assignment/audit, pinned kernel, immutable attempts/retries, release/disclosure, eight artifacts, verified bulk retention/hydration and released-packet DB/cache recovery | Actual deployment/full-host recovery; accepted execution and complete qualification remain unproven; incomplete unarchived assignments must retain original files |
| Qualification and replacement | `research/{metrics,gates,workflow,selection}.py` SOL/SQN numeric tests and recommendations; empty qualified library | Accepted quote-shadow/financial qualification, daily unchanged-rule net revalidation, immutable releases |
| Shadow execution | Bounded builds/quota/retries, private unsigned diagnostics015–020, atomic target/reservations021, modeled inventory/marks/costs/P&L/exact DD/exit journal035–045, flat successor lifecycle and streamed isolated recovery; all execution authority flags false | Trusted forward strategy/evidence admission, complete prospective coverage, scheduler drain/capacity and qualification integration; reviewed mainnet/runtime/effect acceptance stays external |
| Bounded model research | Pinned two-route router, bounded HTTP/JSON and numerical usage, durable cost reservations, database fence/result cache/original retry slots (022), typed response contracts/one correction (023), fixed typed tools/private broker (024), original-input serial coordinator/sealed publication (025), private archive/exact restore/verified cache lifecycle (026), deterministic cycle requests | Small LangGraph graph/checkpoints, scoped context/Search/Fetch, continuous scheduler/review/UI; actual deployment/host-recovery drill remains external |
| Funded code | Hard disabled control, zero capital, no running signer or sender | Local TypeScript executor/signer, independent transaction checks, intent/signature state, reconciliation, risk/activation handlers; no real signing/submission |
| Operations and UI | Live dashboard/status, baseline/maintenance timers | Expose actual stages/results, private control handlers, alerts/heartbeat, readiness checks and recovery proof |
| Release and activation | No qualified strategy or funded envelope | Deployment and funded settings/authority remain operator decisions; accepted forward/shadow/canary evidence cannot be fabricated |

## Working sequence

1. Prepared locally: collection reliability, scheduled integrity, independent
   monitoring and collection-only readiness. Preserve capture and authority;
   deployment/receiver/restore acceptance remains separate operator work.
2. Prepared locally: actual future validation and gap-excluding 14+7 calibration
   across SQL, exports/jobs/evaluation/workflow/UI; preserve the verified regressions.
3. Complete the conservative shadow book, qualification/revalidation/releases,
   bounded graph/checkpoints/scheduler/context and authenticated controls.
4. Complete local disabled executor/signer/reconciliation/risk/recovery and exact
   activation checks without real signing, submission or capital.
5. Rehearse the whole labeled lifecycle, finish the bounded cleanup/audit, run
   relevant checks and provide concrete deployment/rollback/external dependencies.
6. When GOAL.md's local completion contract is satisfied, mark the Codex goal
   complete and stop. Future market history/profit and optional polish cannot
   extend implementation. Keep deployed/data/live acceptance separate.

Reorder dependencies when code/evidence warrants it; record reasons here. A
blocked task does not block independent local work. Tests must verify economic,
causal, authority or recovery behavior; do not lower gates to obtain a pass.

## Evidence and discoveries

- Starting verification: 178 tests passed; no production changes or provider calls.
- Discovery: separating only the model identity is insufficient. Existing web and
  development coordinator identities still read the raw data tree/catalog. Move
  reviewed data/export work to the trusted evaluator; web gets bounded aggregate
  capture health and published research artifacts. Keep model/research identities
  outside both data filesystem groups and raw SQL grants. All raw capture remains
  readable to trusted collector/evaluator/backup/operator infrastructure.

- Native access slice prepared: migration 012; scoped `deploy/permissions.sql`
  upgrade; capture/evidence filesystem groups; evaluator identity for fixed tools;
  private evaluation root; aggregate web health; hydration ownership; manual
  read-only preflight and installation gate. No new resident service or timer.
- Review discovery: PostgreSQL column grants survive table-level revocation.
  Explicitly revoke the earlier research cache-column grant. Preflight/tests
  inspect `has_any_column_privilege`, not only whole-table privileges.
- Verification: **192 tests passed** (existing Starlette/httpx deprecation only),
  deployment shell syntax/systemd unit validation and slice syntax/whitespace pass.
  Actual restricted-role tests simulate old grants, apply the real new recipe,
  and verify raw financial reads/evidence writes are denied while aggregate web
  health and trusted evaluator reads still work. Temp-table shadowing, column
  leaks, role absence, modes/ACLs/symlinks/group drift and sandbox invisibility are
  covered. OS layout tests validate preflight decisions, not a deployed-host
  isolation acceptance. No production preflight or provider calls were made.
- Next action: implement the split-aware execution/evaluation contract using the
  shared book and private evaluator root, then immutable once-only result release.
  Do not use development coordinators to read protected windows, count warmup as
  test capital time, invent a boundary liquidation or claim an insufficient
  dataset is accepted. Validation and final holdout require distinct freezes.

- Chronological kernel/source slice prepared: `EvaluationSpec` derives exact UTC
  14/7/3 bounds from the batch date. A streamed period starts independent cash at
  its boundary, uses pre-period history only for features, stops entries before
  one common ex-ante buffer (holding + entry delay/timeout + exit delay + both
  endpoint tolerances), and retains failed exits/inventory/rent. All ten existing
  scenarios use the shared `CaseBook`; studies retain counted fixed references.
  A chosen v2 neighbor keeps its original config hash/lookback. No automatic
  winner, cohort intersection, carryover capital or invented boundary sale.
- Kernel coverage counts every assigned minute including warmup, late arrivals
  and invalid currency marks; capture tallies must match the frozen manifest.
  Complete zero-trade history is insufficient evidence; absent period history has
  null book metrics, never fabricated zero performance. Numeric qualification,
  exact exposure-matched cohort benchmarking and calibrated fills remain pending.
- Source restoration verifies the registered bundle hash, allows only bounded
  regular source/config/lock files, rejects traversal/links/duplicates/secrets and
  old bundles without this evaluator, and requires exact runtime dependency-file
  identity. A decompression cap also applies before hidden PAX/GNU tar metadata
  is parsed. No package install or arbitrary source execution is added.
- Sandbox discovery/fix: a restored `.venv` link plus editable-install `.pth`
  could resolve the current checkout or disappear inside the namespace. Mount
  source/runtime at fixed `/code/src` and `/runtime/venv`, and explicitly set
  PYTHONPATH. A real sandbox marker proves frozen source selection; the actual
  period worker is byte-identical between direct and restored-source execution.
- Fixture discovery: a late sample segment restarted its bank slots, correctly
  leaving inventory unresolved. The fixture now uses increasing slots; the
  engine's bank-regression guard remains enforced. A 15-minute test fixture was
  flat at the fixed one-hour liquidity shock; a separate 20-minute fixture proves
  retained shock inventory without changing the registered scenario clock.
- Kernel/source tests cover one-pass study/standalone execution, warmup
  isolation, common entry cutoff, no post-boundary orders, failed exits, causal
  future mutation, exact calendar/neighbor identity, a complete three-day empty
  cohort, a single missing minute, missing observations, malformed/out-of-window
  clocks, report tampering, archive metadata bounds and frozen sandbox parity.
- Verification after this slice: **217 tests passed** (only the existing
  Starlette/httpx deprecation), including all earlier economics, registration,
  permissions, archives, reports and sandbox regressions. Slice syntax/whitespace
  and deployment shell checks pass; existing lab/collector/proxy remain active.
  All new period evidence is synthetic and local; no reserved native records,
  provider calls, production SQL/data writes, deployment or restart occurred.
- Next: add the private coordinator/immutable stage records, a prospective
  validation freeze before day 15, native assigned-window audit, and once-only
  release/disclosure. These are not implemented by the kernel. Reuse the exact
  committed source; old bundles without the evaluator need a new source run
  **before** commitment (unchanged configuration reuses its trial). Verify native
  auditor/decoder methods against the frozen source rather than silently mixing
  a new auditor with an old strategy. Technical retries must reuse the same
  frozen assignment, retain failures and never select another holdout finalist.

- Private evaluation slice prepared: migration 013; `commit-validation`,
  `abandon-validation`, `evaluate`; provider-key-free manual validation/holdout
  units; immutable assignment, attempts and public release. The coordinator checks
  real capture-access preflight, host headroom and fresh capture health, holds the
  research/retention singleton, audits with source-compatible code and executes
  the committed source. No new timer or resident process.
- The original native catalog is frozen before audit, including selected-list
  hashes verified against replayed raw admission. PostgreSQL stores the catalog
  itself plus its checksum, so a DB restore can reconstruct missing small packet
  files without recataloging. A later change to SQL projections/archive state
  never improves retries. The first complete dataset/input map freezes once.
- Attempts are ordinal/immutable after terminal state; interrupted starts become
  explicit technical failures only after obtaining the singleton. A unique index
  permits one completed attempt. Technical failures cannot publish zero results.
  Audit cancellation stops/drains its thread before releasing the singleton.
- Completed result -> atomic release plus whole-window disclosure -> durable
  group-readable copies -> eight immutable artifact registrations. Copy failure
  is delivery pending, never reevaluation. Unfinished overlapping reservations
  (including warmup exposure) block disclosure; consuming a peer unblocks delivery
  of the already completed result without another attempt.
- Reports remain simulated and unqualified. Spec/report/SQL now bind the exact
  batch ResearchPolicy, not only the candidate's minimums. Stronger opportunity
  floors remain enforced. Unknown/unverified native archives, missing selected
  states/marks, incompatible capture policies and unrecovered gaps are explicit
  insufficient evidence. Main Performance and ready queue remain empty.
- Timing discovery: the fixed calendar leaves only the final minute for original
  validation release and final calibration before day 22. Private assignment can
  start once the last scheduled minute is actually available; no future row or
  extra development settling lag is used. Calibration must finish/evidence-freeze
  before the original deadline or be refused; do not move/recycle holdout dates.
- Size/recovery discovery: repeating 200 selected pool names per round would make
  seven-day catalogs exceed the bound. Fingerprints preserve SQL/raw admission
  checks while bounding metadata. Authenticated manifests now checksum/stream at
  up to 64 MiB rather than allocating another full dashboard JSON copy. Reports
  retain 16 MiB. Raw inputs/source/catalog are not web download routes.
- Verification: **231 tests pass** (existing Starlette/httpx warning only), with
  end-to-end synthetic native audit + actual pinned-source sandbox + SQL release
  + archive stub + authenticated reports for both periods. Tests cover audit and
  worker failures, interrupted attempts, immutable original catalog/dataset,
  missing packet restoration from SQL, pending-copy repair without compute,
  private SQL denials, cross-reservation disclosure blocking, exact validation
  reservation/abandonment, future-period/preflight refusal, strict batch-policy
  gates and unknown native provenance. CLI, slice syntax/whitespace, shell and
  systemd checks pass. No production SQL/data changes, deployment/restarts,
  provider/model calls or real reserved-data evaluations were performed.
- Next required operational slice: evaluation-specific bulk-cache pruning only
  after all eight published artifacts have verified COS delivery; preserve small
  source/config/catalog/manifest/report and every immutable row. Restore/hydrate
  public evaluation artifacts and private copies under the right owner/group.
  Completed published evaluations must deduplicate safely after intentional bulk
  eviction and never recompute to improve results. Delivery-pending private data
  must remain pinned. Extend archive/recovery tests; do not claim a complete
  full-host restore until its actual scope is tested. Then proceed to comparable
  net benchmarking, execution evidence/shadow, qualification and the agent/funded
  code still listed above.

- Evaluation recovery/retention slice prepared: migration 014 separates public
  and private cache presence from immutable artifact identity. Old fully released
  packets require all eight matching verified content-addressed archive records
  before bounded eviction of public/private rounds and decision logs. Small
  evidence, incomplete delivery and failed/private assignments remain pinned.
- Repeated published evaluations verify permanent receipt/artifact identities,
  accept intentionally pruned verified bulk copies and return the original
  result without another financial attempt. Missing small evidence or corrupt
  extant evidence requires explicit recovery. No new engine interpretation of a
  completed outcome occurs. Recovery creates every new private parent at 0700
  and rejects symlink aliases before writing recovered catalog/spec files.
- Root-only `hydrate-evaluation` restores any of the eight registered artifacts
  publicly or into its immutable private input/completed-attempt location.
  Streaming size/hash verification precedes atomic replacement and metadata
  update. Owner/group/mode differ for public and private files. The postgres
  helper holds the same research/retention lock throughout lookup/transfer/mark;
  wrong keys, symlinks, existing corruption and truncation/oversize fail closed.
- Restore-check assertions now verify enabled evaluation permanence/once-only
  guards, exact released result/artifact/disclosure identities and cache schema.
  Discovery: the maintenance systemd sandbox needed explicit evaluation-tree
  write access, and retention must not SELECT large catalogs/results for every
  old run under its 256 MiB unit limit. Both corrected in prepared source.
- Verification: **241 tests pass**, including actual custom DB dump/drop/restore
  strictly in `peritus_test`, fully archived released-packet hydration into an
  empty replacement data tree, original source/dataset/result/disclosure and
  one-attempt/trial preservation, publication-pending pinning, partial archive
  refusal, batch bounds, hydration pins, checksum/path guards, helper lock and
  restrictive SQL upgrade grants. CLI, shell, systemd and whitespace checks pass;
  only existing Starlette/httpx and unrelated host-unit warnings remain. COS is
  stubbed for these tests. No production/cloud/full-host or funded recovery
  acceptance, deployment, production SQL/data writes or service restart occurred.
- Next dependency: implement bounded identity-bound Jupiter build evidence and
  conservative persistent shadow execution. Matched net cohort benchmarking
  still needs correct execution/cost primitives; never force fills, normalize
  away unmatchable gross exposures or call budget matching exact selection alpha.

- Follow-up recovery review: unfinished retries now reconstruct missing input
  files from the original catalog/native bytes and committed source only after
  verifying every reconstructed input hash/length against the immutable map.
  Surviving corruption or altered audit output refuses recovery. SQL assignment
  identity never changes, and the completed-result branch never regenerates lost
  decision logs. Native/source bytes must exist or be hydrated first; absent
  originals plus absent archives remain an external recovery limit.
- First execution-evidence primitive prepared: `execution/jupiter.py`, pinned
  official build/OpenAPI/migration review and schema/transport tests. Typed order
  identities include operation/order/source/config/wallet/canonical pool/raw
  amounts and bounded UTC clocks. One fixed v2 build request has no redirects,
  automatic retries, alternate routing endpoint, signer or sender. Explicit v0,
  one 10,000-bps reported leg, threshold/mint/pool/amount bindings, finite stream,
  strict instruction/account/lookup limits and duplicate/nonfinite JSON refusal
  keep response data bounded. A monotonic deadline includes client setup; actual
  receive time/elapsed duration and response hash/size are recorded.
- Build instructions remain quarantined. Literal false flags prevent mistaking
  schema evidence for decoded CPI, simulation, fill or signing authority. Unknown
  metadata/error bodies/labels are discarded; typed public keys and bounded
  base64 instruction bytes remain untrusted. No CLI, service or live caller is
  enabled. Independent instruction/effect validation and SOL/USDC conversion
  support are still required, and no quote creates a fill or financial result.
- Verification after both follow-ups: **318 tests pass** (existing Starlette/
  httpx deprecation only). New checks cover both sides, native-fixture PDA
  agreement, raw integer/binding/timing tampering, extra signers/tips/fees,
  split/foreign routes, version drift, bounded/malformed/duplicate JSON and
  streamed lengths, sanitized HTTP/transport failures, no redirect/retry,
  Retry-After beyond original expiry, cancellation/deadline stream closure and
  exact unfinished packet recovery versus changed/corrupt evidence. Syntax,
  whitespace, JSON, shell and maintenance-unit checks pass. No production state,
  real quote/provider/model calls, signing, submission or deployment changed;
  only official public documentation was retrieved to pin the build contract.
- Immediate next slice: durable pre-call candidate-order admission and provider
  attempt identities, a shared Jupiter request allowance (including capture
  marks and explicit checks), and at most three attempts across restarts without
  refreshing a successful/expired operation. Keep live collection priority and
  provider backoff. Then decode/verify instructions and simulation effects,
  connect conservative delayed shared shadow accounting/reservations/recovery,
  and finish exact comparable net selection evidence. Neither schema success nor
  budget-matched development books supply qualification or funded authority.

- Durable Jupiter slice prepared: migration 015, owner-synchronized versioned
  policy, quote-only candidate/source admission, shared Price/build/check quota,
  immutable per-order bindings, per-wallet session fence plus outstanding-request
  uniqueness, terminal request evidence and persisted retry schedule. Quota
  commits before HTTP. Unknown/reserved/interrupted usage is never refunded.
- Build attempts remain bound to the original source/config/wallet/pool/amount
  and UTC window. SQL allows at most three, with exponential jittered backoff;
  malformed responses are terminal. Cached success is revalidated and reused,
  including after expiry or database restore, never refreshed for a better quote.
  One runner invocation makes at most one due attempt. This admits provider
  quotes only, not economic targets, cash, inventory, fills or funded authority.
- Current capture Price calls and explicit smoke builds now share the durable
  allowance; they each perform one bounded HTTP attempt without automatic
  retries. Fixed category functions give collector/check roles no candidate
  payload access or quota reset. Model/research/web lack table/column/spend-tool
  grants, and preflight detects callable provider functions. No new build CLI,
  service, model tool or environment/key permission is enabled.
- The local request policy is 30 total/24 background per nominal minute, with a
  conservative 70-second SQL window covering ten-second dispatch leases; UTC
  daily 10,000/8,000 and monthly 200,000/150,000 retain capture headroom. It is a
  local ceiling, not a billing entitlement or another application's usage meter.
  Official organization/shared-bucket/reset-header rules were checked and pinned
  in the build review. Reset/remaining and Retry-After apply provider-wide;
  invalid/implausible guidance latches a pause, while config migration preserves
  both usage and backoff rather than resetting them.
- Review fixes: source availability must precede the decision; NULL source
  variant linkage is rejected explicitly; SQL raw units reject fractions without
  rounding. Budget clocks are sampled after acquiring the gate, so lock waits
  do not charge the previous UTC day or shorten backoff. Partial indexes keep
  interrupted-read and outstanding-wallet checks bounded as history grows.
  ACL-free restore inspection denies other local database connections, validates
  enabled quote/once-only guards and reconciles request totals against usage.
- Verification: **350 tests pass** (existing Starlette/httpx warning only).
  Tests prove pre-network commitment, concurrent/shared and daily/monthly caps,
  capture reserve, source/order/wallet/amount restrictions, three-attempt bounds
  across fresh pools, persisted interruption/cancellation/backoff, no refresh of
  completed or expired builds, immutable receipts and private category grants.
  Actual isolated DB dump/drop/restore in `peritus_test` reuses the same quote
  and usage with no extra HTTP request, and the prepared restore assertions
  reject altered usage. Syntax/whitespace/config/shell checks pass. Network
  transports are stubbed. No production state, real quotes/model calls, signing,
  submission, deployment or restart occurred; only public official docs fetched.
- Next: independent Jupiter route/instruction/account/effect validation, unsigned
  simulation with bounded read-only RPC, reviewed conversion support and a
  persistent shared shadow book. Keep order targets/reservations/actual state
  separate from provider quote operations. Finish exact comparable net cohort
  evidence, qualification, bounded agent and disabled funded components still
  listed in the inventory; neither transport success nor green tests finish
  those requirements.
- Final recovery review: reading a cached terminal quote needs no provider key;
  credentials are checked only before reserving a new network attempt. The
  32 quote-operation tests pass again after this change, including key-free
  success reuse. The prior complete suite passed all 350 tests.

- Outer instruction slice prepared: pinned `jupiter_router.json` from Jupiter's
  current RFQ SDK (the older official CPI IDL lacks v2 routes), separate current
  Pump argument/account subset, `execution/instructions.py`, static wire fixtures
  and `instruction_review.json`. Decoder hashes bind actual schemas and code.
  Exact-input direct/shared v1/v2 byte layouts are decoded completely; current
  v2 prefixes are checked against wallet, derived ATAs/shared authority, mints,
  programs and destination. One full-weight PumpSwap leg, encoded source/quote/
  slippage and zero platform/surplus fees are required; unknown variants, token
  ledger/exact-output layouts, altered topology and trailing data are rejected.
- Setup/compute/cleanup analysis binds owned WSOL/ATA destinations, seeded owner
  and space, initialization sequence, transfers, signer/recipient identities,
  explicit funding and maximum priority fee. Independent solders 0.29.0 checks
  caught the two-account seeded-creation form when payer equals seed base; this
  is now exercised. Duplicate metas cannot escalate known read-only addresses.
  Seed text is hex in analysis, and route quantities serialize as decimal strings.
- Scope is explicit: remaining CPI accounts are checked only for necessary
  presence; role order/owners/controls/vaults/fees/balances, absence/closure rights,
  lookup tables, program deployment identity, implicit rent, complete fees and
  simulated effects remain unfinished. Token program is a caller assumption.
  The output-floor calculation is a conservative bound, not an unverified claim
  about deployed rounding. Account/CPI/instruction/simulation/fill/signing flags
  remain false, with no new service, tool, financial publication or live caller.
- Review fix: native audit compatibility compared every IDL directory entry,
  which would invalidate frozen native commitments after adding unrelated
  execution definitions. It now compares the three actually consumed native
  schemas plus unchanged decoder/code/fee/token dependencies. Tests prove that
  unrelated absent files remain compatible and actual native schema drift fails;
  no current decoder is silently substituted into a prior financial evaluation.
- Verification: **403 tests pass** (existing Starlette/httpx warning only),
  including 53 new ABI/binding/security cases and all earlier economic, sandbox,
  SQL/permission, quota, immutable-evaluation and actual isolated DB/cache restore
  checks. Syntax/whitespace/JSON checks pass. Fixtures for this layer are static
  wire layouts, SDK-created primitives and synthetic account prefixes; they do
  not prove a real Jupiter build/CPI or execution outcome. Only official public
  docs/GitHub sources were fetched. No mainnet RPC, real quotes/models, production
  state, signing/submission, deployment or restart occurred.
- Next required dependency: obtain fresh, bounded independent account evidence
  and bind pool/mint/vault/program/fee/owner roles and lookup tables to the decoded
  bundle. Then simulate an unsigned message and verify resolved inner CPIs,
  account effects, rent/fee/input/output bounds and freshness. Persist those
  stage identities before connecting a conservative shared shadow book; do not
  promote an outer analysis into authorization. Exact net cohort comparisons,
  financial qualification, bounded research agent and disabled funded code remain
  in scope and incomplete.

- Independent account slice prepared: `execution/accounts.py`, private durable
  `execution/probe.py`, migration 016 and pinned `account_review.json`. Five
  request-counted reads verify mainnet, obtain a confirmed anchor, discover pool
  vaults, fetch one full core bank and separately slice executable metadata.
  Bounds: at most 100 core addresses, 32 KiB full accounts, 2 MiB canonical
  packet, ten seconds within original quote expiry and eight-slot total span.
  No silent multi-bank wallet/balance merge or automatic RPC retry.
- Core review verifies canonical pool/creator, independent mints/vaults and
  authorities, supported token controls/programs, native-account options,
  protocol fee/control quote semantics and physical liquidity. Wallet identity,
  no delegation/foreign closure/freeze, observed sell units and WSOL consistency
  are checked; missing balances stay unknown. Missing output/native setup and
  already-present seeded accounts are rejected. Explicit funding/priority fees
  are only a lower bound; full rent/network-cost requirements remain unfinished.
- Exact full ALT mappings require correct owner/layout, active state and prior-
  slot maturity. Program executable/loader metadata and upgradeable ProgramData
  PDA are recorded as observations, not pinned binary identity. Core state now
  supplies the independently observed base-token program to outer analysis.
  Program binaries/upgrade acceptance, remaining CPI roles/recipient semantics,
  unsigned simulation/effects and financial authority remain separate false
  flags. A cached report retains its original fixed `valid_until`, not new
  freshness or permission. Provider observations are not light-client proofs.
- Probe ordinals commit before RPC, bind the original successful quote, parser/
  schema/review hashes and limits, and share the wallet fence with builds.
  Completed/rejected packets never refresh. Interrupted technical attempts stay
  visible, preserve spent requests and use persisted jittered backoff, at most
  three attempts; changing review/limits cannot rebind a retry. Small bounded
  raw packets and reports remain private permanent SQL facts included in DB
  backups. No new build/probe CLI, key grant, timer, service or public route.
- Shared RPC transport now streams a finite uncompressed response before JSON
  parsing, refuses redirects/length mismatch/duplicate or nonfinite JSON,
  sanitizes error bodies/URLs and disables environment proxies on owned clients.
  Existing total/background caps still apply; execution additionally has a
  400-read daily sub-cap. UTC usage clocks are sampled under the durable gate.
  Evaluator-only probe/counter permissions and column-level upgrade revocations
  are prepared; the assigned worker and current key-free evaluator environment
  gain no RPC key or network authority. Native capture regressions pass.
- Verification: **457 tests pass** (existing Starlette/httpx deprecation only).
  Fifty-four new account/probe cases cover native economic/token fixtures,
  independently synthesized wallet/program envelopes, solders ALT decoding,
  identity/control/balance/freshness/slot/network/size attacks, committed usage,
  immutable private evidence, interruption/cancellation, retry bounds and grant
  isolation. Actual custom dump/drop/restore strictly in `peritus_test` preserves
  packet/result/usage and deduplicates with zero new HTTP calls. Prepared restore
  checks reject missing probe guards. Existing economic, native, source sandbox,
  sealed-evaluation, quota and recovery tests remain green. Syntax/whitespace,
  JSON/config and deployment-shell checks pass. Official public sources were
  fetched; no real quote/model/mainnet RPC, production state, deployment/restart,
  signing or submission occurred. This is not live/provider/full-host acceptance.
- Next: independent program deployment/upgrade pins and remaining Pump/Jupiter
  CPI role/recipient binding, then unsigned v0 compilation using independently
  resolved lookups and bounded simulation with inner-effect validation. Complete
  rent/full-fee checks, SOL/USDC conversion support, shared persistent shadow
  targets/reservations/recovery, exact net cohort comparisons, qualification,
  bounded agent and disabled funded code remain required. Preserve the full
  objective; a successful probe is only one evidence dependency.

### Unsigned v0 and simulation diagnostic slice

- `execution/transaction.py` compiles only the frozen original build/blockhash
  against freshly reverified independent state and exact active/mature lookups.
  Every static/loaded address, merged signer/writable privilege, ordered account
  and instruction byte is independently compared with the compiler output.
  One wallet payer, one all-zero signature, at most 64 unique accounts and 1232
  bytes. No keypair/sign/send implementation is imported. An absent compute
  limit is inserted within reviewed limits; an existing valid builder limit is
  preserved by default and cannot be silently rewritten. Candidate/message/wire
  hashes bind full bytes, limits and source evidence. Cached bytes grant nothing.
- `execution/cpi.py` binds actual decoded Pump buy/exact-quote-buy/sell account
  order/arguments to canonical pool/vault/mint, direct/shared Jupiter authority,
  owned token accounts, normal/mayhem fee recipient, creator authority/ATA,
  volume PDAs, writable privileges and raw amount/output limits. Existing
  transfer accounts reuse control/owner checks; missing initializations remain
  explicit pending evidence. This approves neither nested calls nor transfers.
- `execution/simulation.py` uses a separate unsigned-only RPC allowlist. It
  performs three quota-counted reads: original last-valid-height check, exact
  message fee within explicit caller bound, then original zero-signature v0
  simulation without blockhash replacement. Requests require inner instructions
  and a bounded post-account list. Context slots are nondecreasing within the
  original eight-slot span; observation must finish inside original ten-second
  account/quote validity. Equal core/simulation slot numbers are recorded only
  as equality, never proof of the pre-state bank identity or balance deltas.
- Compiled indices/stack ancestry identify one bound depth-two Pump call under
  the actual swap. Every other inner instruction stays explicitly unreviewed,
  including recognized primitive bytes. Node failures retain unknown accounts/
  units when absent. Arbitrary logs/error/return text is represented only by
  hashes/counts; normalized accounts/trace remain private. Integer ceil(120% of
  observed units), capped at the caller limit, is a recommendation only; it does
  not rewrite a candidate or substitute for a final fresh simulation.
- Migration 017 and `execution/simulate.py` persist the exact candidate, source
  review and network-fee bound before I/O; use the existing wallet fence; retain
  immutable terminal results and at most three technical attempts with original
  candidate/policy and durable jitter. Interrupted/cancelled requests retain
  usage. Rejected/completed records return without new RPC, keys, computation or
  extended freshness after restart/restore. SQL rejects changed source bindings,
  authority promotion and a completed envelope lacking node success/one bound
  Pump call. These shape checks do not claim complete trace/effect validation.
- Permissions/preflight include the private table and revoke obsolete column
  grants. Existing key-free evaluator/worker separation remains. Restore checks
  require enabled guards/unique indexes and consistent source/false-authority
  bindings. No CLI, service, scheduler, key grant or production caller is added.
- Review found solders `CompileError`/`SanitizeError` are not ValueError; both
  are now converted to deterministic refusal. Adding the simulation foreign key
  made plain parent TRUNCATE fail before its permanence trigger; its regression
  now exercises TRUNCATE CASCADE and still requires the permanence refusal.
- Review scope/references are recorded in `config/research/simulation_review.json`.
  Real program binaries/upgrade acceptance, full nested CPI/recipient effects,
  all rent/closure/token/native conservation, actual economic targets and shadow
  reservations/accounting remain unfinished. A completed node diagnostic cannot
  enter Performance, qualify alpha, establish a fill or permit signing/sending.
  Program-binary/CPI/effects/simulation/fill/signing/submission flags stay false.
- Verification: **508 full-suite tests pass**, including 51 new unsigned/CPI/
  simulation cases and actual custom dump/drop/restore strictly in `peritus_test`.
  Recovered diagnostics are identical with zero new RPC or candidate preparation;
  disabled guard drift is rejected. Existing economic, private evaluation,
  native audit, permissions, quota, sandbox and recovery checks remain green.
  Shell syntax, execution AST/whitespace and review JSON checks pass. Only the
  existing Starlette/httpx deprecation remains. Official public sources were
  retrieved; no real quote/model/mainnet RPC, production SQL/data writes,
  deployment/restart, key reads, signing or submission occurred. Fixtures are
  local mechanical/recovery evidence, not live provider or economic acceptance.
- Next dependency: independently reviewed program deployment/upgrade identity
  and complete nested CPI/recipient/rent/token/native effects. Do not convert a
  node success or equal slot labels into economic fill proof. Final chosen
  compute simulation, conversions, shared shadow targets/reservations/recovery,
  comparable net cohort benchmarks, qualification, bounded agent and disabled
  funded components remain on the full objective.

The objective remains active and incomplete.
