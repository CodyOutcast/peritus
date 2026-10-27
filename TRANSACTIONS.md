# Disabled transaction engineering

Current status, **27 October 2026**: the local implementation includes the single
TypeScript transaction interpreter/journal/Ed25519 crypto package and Python
original-observation, signer, Sender, settlement/expiry, wallet/reconciliation/risk,
activation/envelope and supervised executor paths. These are verified with
labelled public-key/provider/database fixtures; they establish mechanics only.
The complete calculated financial lifecycle and restore/denied-live checks are
also locally verified. Current evidence and remaining acceptance are in
[IMPLEMENTATION.md](IMPLEMENTATION.md).

Production remains collection-only with zero capital. Funded roles, services,
Node runtime/delegate and actual provider/wallet/strategy/protection acceptance
are not provisioned. No real signing, submission or funded activation was performed.
The prepared signer alone has no routing/broadcast authority; the separately gated
coordinator owns orchestration. Built-in Node crypto and Python solders supply the
reviewed binary/cryptographic primitives; no unused Solana Kit dependency is needed.

The detailed sections below preserve the original subsystem contracts and their
chronological additions. Claims about what a particular diagnostic/slice cannot
authorize apply to that slice; later layers add original evidence and authority.
Historical “remaining” lists are not the current engineering checklist. Immutable
migrations, versioned readers, journals and original recovery remain supported.

## Journal contract

`src/journal.ts` contains a bounded typed transition function. Intent identity
binds wallet, release, target version, mint, side and logical action. Immutable
intent content additionally binds amounts, SOL/token reservations, policy/risk,
expected-effects digest and network/rent/tip ceilings. Reusing an identity with
changed content fails. Raw monetary quantities are canonical unsigned integer
strings, bounded to u64. No floating point token accounting is introduced.

For version-two supported buy instructions, `amount` is a positive spend ceiling;
actual input may be lower when an exact-base buy leaves quote budget unused.
Sell input remains exact. The observed input, output, fees and native deltas
determine actual basis and discrepancies. Zero/over-cap buy input and partial
sell input remain discrepancies; unused buy budget is not booked as a loss.
Version-one intents retain their original exact-input projection reader.
Migration092 prospectively admits version-two intents without rewriting old
payloads, hashes or saved results. The current signer refuses new version-one
signature requests; original signed recovery remains available. Retain the
versioned reader during rollout/restore rather than relabeling old intents.

`src/store.ts` serializes reservation admission with a wallet transaction lock and event
writes by locking the PostgreSQL root, then checks and
replays at most 128 original events. Each event binds the previous digest, exact
canonical JSON, command, original clock and resulting projection. Its insert and
root advance commit atomically with `synchronous_commit=on`. The store requires a
dedicated connected `pg` client; callers must not run their own transactions or
queries concurrently on that client. Concurrent store operations on a client
are refused; separate clients serialize in PostgreSQL. There is no alternate
local ledger, automatic transaction retry or network side effect. An uncertain
COMMIT is recovered by the original stable event UUID, not a new attempt.

The unique active-wallet index holds a reservation through signed, unresolved,
confirmed, failed and expired states. Only finalized or explicitly cancelled
intents release this journal slot. The future inventory/risk subsystem must
separately retain held assets, costs, slots and loss counters after finalization;
this journal does not replace that accounting.

Quote/simulation and signed-wire receipts precede any send marker. Structural
wire checks bind one-signature v0 bytes to the recorded unsigned candidate and
message hashes. **These checks do not verify Ed25519 signatures, decode all
instructions/lookup tables or authorize effects.** The independent verifier below now establishes signature identity and bounded
message layout. The signer/submitter must additionally verify actual lookup
contents, decoded instructions/effects and current authority. Journal mechanics
use visibly fake bytes; the separate signature tests use a published signed
transaction. These original verification fixtures produce no signatures; the
separate signer fixtures use only the published RFC8032 test key.

A send marker is committed before any future transport call. The journal then
remains unresolved even if the transport reports acceptance, rejection or a
lost response. At most three identical-byte submissions per attempt are recorded.
Different bytes require finalized failure or expiry/unlanded evidence, complete
recent wallet reconciliation, current target/risk receipts and a fresh
quote/simulation. Retired wire hashes cannot be reused; at most two replacements
are allowed. Actual provider adapters and independent verification of those
receipts are **unfinished local work**, not delegated to a model or caller claim.
The required RPC semantics are documented by Solana's
[sendTransaction](https://solana.com/docs/rpc/http/sendtransaction) and
[getSignatureStatuses](https://solana.com/docs/rpc/http/getsignaturestatuses): RPC
acceptance is not confirmation, and history lookup must be requested explicitly.

Confirmation stores exact raw effects, balanced asset postings, original
signature, slot/block, observation time, costs and snapshot digest. Unexpected
amounts or costs remain recorded with discrepancies; they are never discarded to
make a bad fill disappear. Finalization binds the same confirmed slot/block.
A fork rollback appends exact inverse postings and retains the original event;
subsequent confirmation may land in a different block. These supplied journal receipts
remain mechanical until the prepared trusted wallet source is connected to the
complete signer/settlement and accepted runtime/effect path.
The journal does not claim that balanced supplied postings prove real fills.

## Local checks

Node **24.22.1**, TypeScript **5.9.3**, `pg` **8.16.3**, `@types/node` **24.10.0**
and `@types/pg` **8.15.6** are exact pinned dependencies. The small PostgreSQL
client is needed for actual durable commit/recovery tests; TypeScript checks
catch contract mistakes before Node strips erasable types. No Solana SDK or
runtime transpiler is added. `package-lock.json` pins transitives and integrity; all 18 entries were checked
against official HTTPS registry metadata. The project npm configuration requires
the pinned engine and official HTTPS registry.
Node's [24.22.1 security release](https://nodejs.org/en/blog/release/v24.22.1)
was selected from the official release; the local Linux tarball was checked
against its HTTPS SHASUMS256 entry. Local tools under `local_work/runtime/` and
`node_modules/` are ignored and not installed into production.

With that Node directory on PATH:

```bash
npm ci --prefix transactions --ignore-scripts --no-audit --no-fund
npm run check --prefix transactions
npm test --prefix transactions
flock /tmp/peritus-test.lock .venv/bin/pytest -q tests/test_execution_journal.py
```

Standalone npm tests run pure mechanics and explicitly skip database integration
when its test-only configuration is absent. The Python check migrates only
`peritus_test`, runs the actual Node/PostgreSQL cases, dumps/drops/restores only
that disposable schema/database, verifies exact original event/root bytes and
replays every restored journal with a fresh Node process. The test wrapper uses
the pinned ignored local Node if available, otherwise requires the exact pinned
runtime on PATH; it skips explicitly when Node is absent and fails if its package
dependencies are missing. Run the check under the shared flock. Never set the
Node test configuration to a production database; the harness verifies its name
before mutation. No RPC, quote, storage or model provider is called by tests.

## Remaining execution acceptance

Prepared091 adds `execution/signing.py`, a fixed TypeScript crypto child and a
private original signing receipt. Wallet, owner control, intent, risk and original
technical-review locks remain held through crypto and commit. The existing
TypeScript journal and this signer share one replay/transition engine. Frozen
effect bounds are hashable before quoting; the technical report has its own
later identity. Current admission checks original released targets for buys,
complete wallet/risk history and matching simulated wallet pre-state, whole
technical recomputation, owner fee ceilings, actual reservations, curve impact
and deterioration, and a recent verified off-host recovery copy for entries.
No cached numerical or technical success is a current signing permission.

The key reader checks a private regular single-link0600 file, controlled parents,
exact JSON64-byte keypair and derived configured payer. It independently checks
the unsigned bytes, original journal candidate/quote, live quote clock and result
signature. The Python owner transaction independently verifies the returned
signature/bytes and rechecks current originals before appending. A deferred SQL
constraint requires funded signed bytes and the original signing receipt in the
same commit. Crash/uncertain commit recovery uses the original event ID and
retained bytes; recovered bytes grant no new submission authority.

Funded source approval now includes transaction sources/dependency files, and
the signer checks the reviewed Node binary digest. Research archive/source
identity retains its existing format. Changing transaction code requires a new
funded engineering review. No migration001–091 is rewritten. The prepared local
endpoint below supplies peer isolation and narrow SQL grants. Actual host/key/
role/service acceptance, full financial signer integration, Sender/tip/
confirmation/settlement and the remaining funded checklist are still unfinished.
The combined local recovery test stubs financial admission while
using actual mock-RPC technical originals, owner/wallet/risk SQL references,
public-test-key signing, crash, commit and dump/restore; it is not a positive
funded financial acceptance test.

The later coupled entry test in `tests/test_signer_admission.py` keeps the actual
admission method, feature engine, wallet/risk and whole technical verifier enabled.
It ingests 25 synthesized canonical pools through real raw/normalized artifacts,
forms the released residual factor, reconciles an original signed setup receipt,
reserves the entry before quoting and commits a test-key signature under narrow
SQL grants. Backup/target/pre-state failures refuse before key access; health
drift during crypto refuses before signed journal commit. Matching balances do
not allow an original account anchor or final simulation bank older than the
reconciled wallet bank. This check orders original observations without claiming
cryptographic bank identity.

Its research release/daily eligibility remains owner-seeded hypothetical and its
account/program/RPC data and confirmed landing are labeled fixtures. The landing
uses actual observed spend/cost basis rather than the quote cap. Coupled entry
mechanics do not complete protective-exit signing, Sender/settlement, qualification
or the positive whole financial lifecycle. No fixture landing helper is exposed
as a production fill source.

`transactions/src/signer.ts` is the fixed service entry point. It clears inherited
provider/model/Python routing configuration, bounds numerical-library threads,
and launches the installed Python verifier daemon. `operations/signer.py` and
`execution/signer_client.py` reuse the existing bounded Linux-local framing and
authenticate both peers with kernel UIDs. Only the configured executor UID can
submit original intent/final/event IDs or a prospective released target request;
keys, raw transactions, SQL routes and authority claims are not caller fields.
Failures return bounded generic status, preserving original IDs for recovery.

The prepared service uses separate signer/executor identities, a private network,
only Unix address families, read-only source/keys, signer-owned source scratch,
resource limits and disabled core dumps. It has no automatic enablement target;
startup requires a separate root review marker and exact OS/database/source/
key-file metadata. `deploy/signer-permissions.sql` is a separate grant recipe,
unused by collection installation. Its actual isolated-role tests read original
technical receipts, compute skipped targets through the socket and commit/recover
test-key signatures, while refusing owner controls, model data, wallet writes and
immutable intent/policy changes. Real dedicated users, actual secret-key access
and installed-host acceptance remain separate from these local fixtures.

Prepared090 adds a private released-engine entry target receipt in
`execution/targets.py`. It uses the existing shadow causal catalog and feature
engine, verifies the original released source, and records original capture,
owner, wallet and risk heads. Sparse capture produces a skipped receipt. A
persisted buy intent consumes the target in its caller's wallet transaction;
current authority, original wallet time, pending reservations, causal catalog
and independently recomputed ranks must still match. Cached receipt recovery
does not grant current permission. All authority flags remain false. This is a
signer prerequisite consumed by the private core; full financial integration and
installed signer/key acceptance remain pending.

The original whole unsigned technical verifier is prepared in076, as described
below. Its original prospective shadow bridge077 and held marks078 are prepared.
Required local work includes connection of the implemented signature
verification/unique-byte claim to the actual signer and settlement path;
signer-only key isolation; exact activation/envelope/risk handling; the
supervised executor
and actual held-inventory protection/settlement integration; bounded Sender transport, confirmation/full
wallet reconciliation, restart admission and rollback/discrepancy risk handling;
connection of the risk journal to independently verified wallet/effect inputs and activation;
exit protection; the end-to-end labeled lifecycle and final handoff. Each needs
its own meaningful fault/recovery checks. None is supplied by a positive fixture
journal, an immutable report, a numerical gate or merely adding an interface.

Deployment remains unapproved. Do not run migrations or grant a future executor
identity to exercise this package on the live database. Prepare the complete
future service/permissions/key-free preflight and rollback plan before requesting
that separate authority. Collection-only operation has no dependency on Node or
this package.


## Wallet risk and persistent stops (prepared locally)

Migration067, `execution/wallet_risk.py` and `wallet_risk_store.py` add one
permanent wallet root and an append-only PostgreSQL risk journal. The per-intent
journal cannot own a lifetime risk stop: a finalized intent ends while wallet
inventory, high water and failure history continue. The wallet primary key
prevents release/day/restart from silently opening a clean risk book. Its frozen
initial policy and original source/review hashes remain immutable. Changing the
active release/policy inside an operator envelope is still unfinished integration;
it must retain these stops and original history.

The shared `engine/risk.py` now supplies replay, shadow and wallet-risk arithmetic:
exact held risk is the greater of retained entry cost and current net recovery;
add pending cash; cap entry risk at20% of current SOL NAV; and retain exact worst
loss/peak fractions with a strict40% limit. Rounded display never decides a stop.
Explicit externally evidenced cash flows adjust high water and do not count as
profit or clear stops. Existing historical readers/source artifacts and the
separate original v1 shadow reader are preserved. No new signal implementation,
provider, service or dependency was added.

Wallet observations carry original snapshot/ledger hashes, raw holdings and
basis, marks/expiry/controls, native cash, completeness and actual pending intent
references. Original PostgreSQL intents bind reservation amounts, mint/side and
journal ancestry. A quote-only advance may reuse its original wallet observation
clock; a financial journal advance requires reconciliation. Reusing that clock
cannot change cash, holdings, provenance or flow facts. Admission checks the
five-second observation/quote clocks, current marks, frozen rank weights and
budgets, global slots, cash/fees/rent/tips, operation cap,50bps entry impact and
100bps deterioration/slippage. Known-unit exits can proceed under a stopped
entry book with a300bps ceiling, while reconciliation, balance, database and
independent signer checks still apply. There is no automatic top-up.

Expiry of a previously fresh mark can lower NAV to the stop threshold without a
new observer packet. `RiskStore.assess` commits that valuation/latch before
returning its assessment. Explicit restart, database-loss, fork and unknown-
balance invalidations require fresh complete reconciliation; an effects
discrepancy also latches entry risk. No in-memory/offline fallback admits work
when PostgreSQL is unavailable. The future executor/position supervisor must call
these paths; that running service is not implemented or installed by this slice.

Failure counts reference original `execution_journal` rows, verify the entire
bounded original order hash chain, and import the first send and terminal outcome
in causal order. Rebroadcasts and stable receipt retries do not add submissions.
RPC timeouts/rejections cannot manufacture success/failure. Only original finalized
success, finalized chain failure or explicit expiry/unlanded evidence determines
outcome. Three consecutive chain failures latch entries; expiry does not reset
the count. A strict greater-than10% rate applies once50 original submissions
exist: five failures alone do not trigger that rate; six do. Cold start uses the
separate three-failure rule. Missing original counts prevent admission.

Clearance requires an explicit event, fresh complete balances/marks, no pending
transaction, positive NAV and all original outcome counts. The writer flag alone
is insufficient: both Python and SQL require the database owner, or an
administrator explicitly acting as that owner. This supports the existing
root/postgres `SET ROLE peritus_owner` deployment convention without granting a
service that authority. Clearance records a new risk epoch while retaining the
lifetime worst fraction, displayed drawdown and every prior receipt. The
root-only operator/control integration is still required; no web/model action
can call this private store with such authority today.

**These are numerical/state mechanics, not independent chain acceptance.**
Migration068 now independently binds a unique original wire signature to one
intent, while the public-byte verifier establishes cryptographic identity. The
actual signer/settlement path must require both; these supplied observations
do not establish chain truth. The
complete-balance flag, basis, flows and original references now have the guarded075
producer below. Original executable marks078 and the076/077 technical/shadow
bridge are prepared; actual signer/settlement integration remains required.
`numerically_admissible` describes supplied facts; every assessment, state and
root retains `signing_authorized=false`/`trading_authorized=false`. No capital or
activation record is created. Current deployed roles are denied both risk tables.
The disabled executor checklist remains pending.

Run the focused Python/SQL/Node integration under the shared lock:

```bash
flock /tmp/peritus-test.lock .venv/bin/pytest -q tests/test_wallet_risk.py tests/test_execution_journal.py tests/test_shadow_accounting.py tests/test_replay.py tests/test_qualification.py tests/test_capture_boundary.py
```

It includes exact-threshold/rounding cases, retained failed basis and slot/rank
budgets, cash flows and stale marks, protected known-unit exits, the strict50-
submission rate, original Node/PostgreSQL order references, race/idempotency,
causal ingestion, missing evidence, persisted expiry stops, restart, unavailable
DB, operator-identity denial, unchanged disabled control, seven current-role
denials and original dump/restore/replay. Inputs are labeled fixtures. Restore
SQL checks original risk chains, false authority, permanent guards and order
references; this is not deployed/full-host restore acceptance.


## Signed v0 identity (prepared locally)

`transactions/src/signature.ts` independently reads the complete bounded v0
message. It checks canonical base64 and compact-u16 encodings, one writable payer,
static account/header bounds and uniqueness,26-instruction/64-account limits,
static program indexes, lookup-table/index vectors, all instruction account
indexes and exact end-of-message consumption. Legacy and newer version prefixes
are refused by this supported v0 path. Lookup contents, maturity and runtime
privileges still require independent account evidence; reading references is not
an ALT/bank acceptance.

Public-key-only Node Ed25519 verification binds the exact message, payer, original
unsigned-candidate digest, wire digest and embedded64-byte signature. Canonical
point/scalar encoding bounds supplement the pinned Node implementation; no
private key API is imported. The implementation follows the public
[Node crypto verification API](https://nodejs.org/docs/latest-v24.x/api/crypto.html#cryptoverifyalgorithm-data-key-signature-callback),
[RFC8032 verification vectors](https://www.rfc-editor.org/rfc/rfc8032.html#section-7.1)
and [Solana transaction format](https://solana.com/docs/core/transactions/transaction-structure).
`Store.verifyStoredSignature` reads the original immutable journal/candidate and
persisted intent wallet before producing that proof. It is a read operation;
no signer, sender or authority handler is created.

Migration068 binds signature metadata to the actual signature bytes inside the
wire and the preceding original simulated candidate. A unique partial index
retains each raw signature claim across all wallets, intents, finalized/cancelled
orders and replacements. Concurrent losing inserts roll back the entire root
advance. Stable retries return the original event. Canonical base64 prevents
alternate encodings from bypassing identity. These checks cover disabled
mechanical fixtures as well as cryptographically verified signatures. The index
itself cannot establish Ed25519 validity or financial effects.

The upgrade audit refuses invalid signed envelopes or duplicate historical
claims. It does not delete old evidence, pick a winner, reassign a signature or
silently install weaker uniqueness. Such an incompatible deployed history needs
explicit operator review before rollout. Migration066 and all earlier immutable
receipts/readers are preserved; no schema or data change was applied to production.
The prepared restore check verifies the new raw binding, uniqueness and guard.

A real positive verifier case is retained in
`transactions/test/fixtures/published-v0.json`:713 published bytes from the
[Solana Foundation Go SDK's original test blob](https://api.github.com/repos/solana-foundation/solana-go/git/blobs/025b28c3f2dba30e12f29eda1230ac2125a72611).
The original blob identity, raw wire/message SHA256, public payer and signature
are retained. The pinned Python Solana SDK independently verifies the signature
and witnesses every decoded header/account/instruction/lookup field against the
TypeScript parser. The fixture proves public signature/layout mechanics. It is
not Peritus execution, current blockhash/route acceptance, strategy evidence or
funded authority. No signing or chain RPC call was used to obtain/test it. The
RFC fixture retains only public key/message/signature data, not its published
test private key.

Checks cover real positive verification from durable original bytes, fake and
altered signatures, wrong payer/candidate/wire, malformed/truncated/aliased
encodings, static privileges, account indexes and lookup vectors, global
concurrent duplicate claims, rejection after retirement, original receipt
retry, raw metadata/candidate tampering, null/invalid packets, preserved
incompatible-upgrade evidence and original dump/restore. The existing test-only
fake signature factory now derives distinct deterministic bytes per original
intent rather than accidentally reusing the same opaque fixture everywhere.
That change grants those bytes no cryptographic acceptance.

The order journal and signature checker share one bounded base64 decoder; the
unused generic JSON type was removed. No dependency, process, service, provider
path, key reader or activation setting was added. Independent signature parsing
is required at the signer boundary; it is not a second signal/portfolio engine.
Full instruction/runtime/financial-effect acceptance, complete wallet settlement coupling,
key isolation, Sender/reconciliation, activation/envelope/adoption, position
protection and lifecycle integration remain required local engineering. All
signing/financial/trading authority flags in these proofs stay false.


## Actual receipt and wallet accounting adapter (local074)

Migration074 and `execution/wallet_{receipt,ledger,ledger_store}.py` prepare
private original node receipts and the actual asset/basis projection. The
existing TypeScript journal owns intent/attempt mechanics; this ledger owns
observed wallet accounting, and the risk journal owns lifetime stops. No second
signal engine, alternate offline wallet, provider, worker, role or dependency
was added. All current deployed identities are denied these three tables.

The parser requires bounded canonical base64 legacy/v0 wire, validates every
required public signature through the pinned SDK, and derives effects from the
same result's raw pre/post lamports and token amounts. It includes loaded
addresses, token owner/program/mint/decimals and failed fees. Missing raw metadata,
changed readonly accounts, invalid signatures or non-fee-only failed effects are
refused. Numeric UI amounts never decide accounting. Native/token imbalances
remain explicit counter-postings and reconciliation issues; they do not erase an
unexpected change. Wrapped units retain their raw count while backing/account
lamports enter native totals once. These are node observations: the transaction
signature covers its message, not the RPC balance metadata.

An opening System-account anchor is explicitly incomplete: it establishes no
inventory discovery, controls, account-history coverage or entry readiness.
Ordered receipts must reconcile native and known owned-token pre-state. Unknown
owned pre-accounts, missing history, reused closed accounts and ordering conflicts
retain the original receipt and a refusal without inventing zero balances/basis.
Token account creation/closure retains or releases actual rent; owned rent is not
charged again as a second cash loss. Gross decoded direct System deposits and
withdrawals remain flows, including equal offsetting flows; arbitrary router
payouts/manual swaps are not automatically deposits. Withdrawals require review.
Unexpected tokens, USDC, owner changes and unclassified movements stop entries.

Buy/sell classification references the exact existing durable signed-intent
original, matching wallet, wire hash and signature, rather than a caller's side
or desired output. Actual net native cost, entry fees, retained basis and raw
units survive mismatch. Partial sales release floor-proportional basis and keep
the remainder; full sales release the rest. Failed fees survive without a fill.
New releases cannot silently mix into a held position; flat re-entry can retain
wallet lifetime history with a new release. Supplied program/tip semantics and
unknown basis do not become accepted financial P&L or signer permission.

Original receipts are permanent, including their exact canonical raw result and
normalized hash. One wallet advisory fence is shared with the order/risk stores;
committed canonical events bind the prior hash, projection and original intent.
Fresh processes stream and rederive original receipts and state. Stable UUID
retries return the same event; one inclusion cannot be applied twice. A physical
signature may reappear in another block after a fork. Pending confirmed effects
retain bounded undo state; only reverse-order rollback appends exact inverse
postings. Finality cross-checks the supplied original slot, raw finalized status
and exact block/signature index. These packets still require a trusted RPC
producer; rollback itself grants no replacement or submission authority.

An opening anchor, receipt application, rollback or restart/source failure keeps
`history_complete=false` and requires reconciliation. Migration075 below computes
completeness from the bounded original RPC source and binds risk observations.
There is no caller boolean that clears this gate. Signing/trading authority stays
false. Complete instruction/runtime/effect acceptance, actual signer/settlement,
activation/supervision and the accepted whole lifecycle remain local engineering.

Official contracts reviewed for the adapter are [getTransaction](https://solana.com/docs/rpc/http/gettransaction),
[raw JSON structures](https://solana.com/docs/rpc/json-structures),
[getBlock](https://solana.com/docs/rpc/http/getblock) and
[getSignatureStatuses](https://solana.com/docs/rpc/http/getsignaturestatuses).
Those source definitions do not certify the authenticity/completeness of any
supplied packet. No live chain/provider call occurred.

`tests/test_wallet_ledger.py` combines the existing published signed wire with
explicitly synthetic node balances and pure accounting fixtures. It tests
signature/raw metadata refusal, exact buy/partial/full-sale costs, failed fees,
wrapped backing/rent, unknown flows, retained refusals, two-connection idempotence,
fork reversal/re-inclusion, original intent binding, SQL permanence/guard drift,
private grants and actual isolated PostgreSQL dump/restore. Favorable fixtures
prove mechanics, not observed fills, history, profitability or live acceptance.
Run it only under `flock /tmp/peritus-test.lock` against `peritus_test`.


## Finalized wallet source and original risk binding (local075)

`execution/wallet_source.py` performs one bounded read-only turn using the existing
execution RPC quota and wallet observation lock. There is no installed service,
CLI, new provider, key, role, database or dependency. It checks the configured
public wallet and mainnet identity; enumerates both Token and Token2022 owner
indexes before and after one raw `getMultipleAccounts` bank; and walks wallet,
known closed-account and discovered token-account signature histories to the
previous finalized cutoff. A short page is not termination: an explicit empty
page or crossing the original cutoff is required. Cursor/order/duplicate/error/
finality checks bind the complete original signature population.

Separate owner queries remain discovery/stability brackets. Matching slot numbers
never turn them into an atomic bank or signed state proof. All financial/control
facts come from the single raw account response; owner-index membership/state must
remain stable and agree with it. The explicit trusted-source model is the finalized
RPC owner index plus signature history. Its provenance/index completeness and
service deployment require external acceptance; local fixtures do not establish
that trust. Stale/null finalized-bank time, changed index state, activity after the
bank, incomplete address/history coverage, unknown basis, USDC or unsupported token/
mint/authority/delegate/close/native/extension controls prevent reconciliation.

Every missing original transaction is fetched as base64, independently verified,
matched to the indexed signature/slot/error and retained before accounting.
Finalized block inclusion and raw status retire pending effects. The same durable
UUIDs recover uncertain commits without repeating fills or fees. Pending orphaned
inclusions are checked against a canonical finalized block and reversed in exact
execution order. Missing canonical evidence retains the stop. Unexpected history
cannot be inserted behind a completed bank or reclassified as a convenient flow.
The bounded bank may retain already queried absent closed/orphan addresses and safe
former mints; it never ignores an unexplained live account or counts its funds.

A turn allows at most 96 RPC attempts, 32 history pages of 100 rows, 2048 distinct
signatures, 24 new receipts and 60 seconds of RPC wall time. Account banks contain
at most 100 keys, with 2MiB source/result bounds. Larger catch-up work stays incomplete;
already committed originals are resumed on the next bounded turn. Global collection
headroom and the existing 400/day execution sub-cap still apply. `rpc_attempts` is
an attempt count; shared provider usage rows retain charged-request reservations.
Failed/cancelled/unknown calls never refund quota. The coordinator is checked before
every paid read and before completion publication; backend loss stops the turn.
Bounded partial observations are retained, with a hash-only negative record when
their aggregate exceeds the evidence bound.

Migration075 replaces074's blanket incomplete-state guard with one guarded
`reconcile` transition. It requires the canonical original proof hash and computed
report. Current processes replay the original packets and SQL history as-of each
event sequence. A completed bank advances the exact cutoff; any new transaction,
source failure, rollback or restart invalidates current completeness. Successful
new reconciliation resolves only transient source/history issues, retaining their
immutable old events. It cannot clear economic discrepancies or risk stops.
Proven-absent closed watches and zero-unit/zero-basis positions leave the active
projection only after complete reconciliation. Original events and wallet lifetime
P&L/fees/flows remain; ordinary trading cannot exhaust future history pages merely
by accumulating closed addresses.

`RiskStore.record_wallet` derives observations from an exact committed complete
wallet event. It binds source hash/slot/clock, wallet and wrapped units, observed
holdings, retained entry basis plus actual owned token-account rent, cumulative
external flows and original pending intent reservations. Native rent/backing is
not counted twice. Initial observed native capital is an evidenced opening flow;
subsequent observations take only the exact new flow delta. Arbitrary balances,
flows and positive marks cannot be substituted. Python and SQL check the original
reference; historical replay verifies it and rederives the observation.
The current wallet head must still match when writing/admitting new work.

Held risk needs its original immutable qualified release and original first
opening transaction/block clock. Adds and repeated observations never restart the
holding horizon. Original078 full-unit sell receipts can now supply conservative
recovery; missing/stale marks remain zero and deny entries. The numerical risk result
separately exposes `wallet_ledger_current`; unbound owner-only fixtures remain
numerical diagnostics with that flag false. A future funded caller must require
current original wallet, numerical risk, independent effect acceptance and exact
activation together. All current financial/signing/trading authority stays false.
Fresh wallet observations never clear drawdown/failure/discrepancy latches.

The source contracts also include [getTokenAccountsByOwner](https://solana.com/docs/rpc/http/gettokenaccountsbyowner),
[getSignaturesForAddress](https://solana.com/docs/rpc/http/getsignaturesforaddress)
and [getMultipleAccounts](https://solana.com/docs/rpc/http/getmultipleaccounts).
`tests/test_wallet_reconciliation.py` uses injected HTTP/synthetic accounts/history
and the existing public signed wire. It exercises actual quota-counted source
calls, flat/held coherence, refusal, original imports, bounded restart recovery,
canonical fork reversal, cancellation/backend loss, SQL original/restore guards,
real PostgreSQL dump/restore and original risk cash/basis/flows/clock binding.
The held-release test explicitly uses the existing hypothetical qualification
fixture. It proves mechanics, not the missing positive execution/strategy gate.
No real RPC, credential read, signing, send, provider purchase or deployment occurs.

Remaining local work includes complete independent runtime/effect acceptance,
signer coupling of the prepared original held marks, key isolation, Sender/confirmation coupling,
activation/envelope/adoption, position protection, accepted qualification/handover,
funded controls, the complete lifecycle rehearsal and final audit/handoff.


## Complete observed instruction policy (prepared locally)

`execution/instruction_policy.py` covers the full outer/CPI stream in execution
order. It composes the source-bound native equations, token transfers/lifecycle,
ATA contexts and readonly statement checks. A balanced or zero-delta unknown
sibling cannot escape those scoped checks. Every observed instruction has a
coverage row with its original location, program, parent, depth, encoding, kind,
refusal reasons and byte/account hash; the report also binds all scoped sources.

The policy admits only the already verified outer router/compute/setup, one
bound Pump trade below that router, its bound transfers/lifecycle/ATA work,
readonly fee queries and leaf self-events. It rejects extra trades, unknown
programs/operations, changed compute instructions, malformed context and primitive
or statement calls with children. Missing contextual evidence stays incomplete;
it does not borrow another execution's successful proof. Parsed RPC semantics
remain explicitly distinct from observed original CPI bytes.

The original and final-compute simulation producers both run this check. Definite
violations produce a retained terminal `instruction_policy_mismatch`. A rejected
original cannot supply a compute derivation; a changed helper/ABI/config changes
the existing frozen simulation review identity. Successful old diagnostics and
historical source archives retain their original bytes and interpretation.

Pump binding now uses the existing shared execution-order iterator, removing a
second stack/ancestry implementation. Its historical `unreviewed_inner_instructions`
field remains an intermediate Pump-binding view for recovery readers; the new
policy report owns the complete observed coverage decision. No second token/native
equation engine, schema, provider, role, service or dependency was added.

`instruction_policy_verified` means the observed instruction stream satisfies
this account/recipient/ancestry policy. It does not attest deployed binaries,
native runtime/PDA signer privileges, all event/economic semantics, current
activation or whole financial effects. Those acceptance requirements remain
local work or explicitly identified external review evidence; no permission flag
is inferred from coverage. Global effects/fill/signing/submission remain false.

The synthetic tests cover exact-base buys, exact-quote buys and sells; balanced
unknown siblings, nested primitive/statement calls, changed compute, extra trades
and missing/cross-source proofs; original/final terminal rejection; no-key
duplicate replay; prevented compute derivation; and actual isolated PostgreSQL
dump/drop/restore. Favorable policy fixtures prove these mechanics, not real
execution, strategy profit, accepted runtime or funded readiness.


## Whole unsigned technical acceptance (local076)

`execution/acceptance.py` composes the actual final candidate, original measurement,
same-response financial/control facts and exact program-byte observations under
one prospective owner review. It rederives native/token equations, writable
postconditions, trade bounds, wallet/shared preservation, integer economics,
statement context and complete instruction policy. Supplied successful subreports
are not inputs to the verdict. Current admission rechecks original SQL/code bytes
and recomputes the same facts; a saved positive label alone cannot authorize work.

Migration076 adds permanent `execution_semantics_review` and `execution_acceptance`
receipts and an optional review reference on the existing final-simulation row.
Only the database owner can approve source/runtime/program semantics, including
when another identity accidentally receives INSERT. Current evaluator access is
SELECT on owner reviews and SELECT/INSERT on computed technical receipts. All
other current roles are denied both tables. These records grant no key, capital,
signing, submission, strategy qualification or live activation.

The fixed typed review binds exact source/verifier, mainnet program code/deployment/
authority pins, evidence for every non-native program's supported behavior, the
v1 preserved-pool-field contract, a reviewed RPC/native-semantics contract, and a
bounded review lifetime. No real accepted mainnet review is supplied here. A
version string is not a binary attestation: [getVersion](https://solana.com/docs/rpc/http/getversion)
returns software/version metadata. The owner must independently establish the
named provider/native semantics and pinned program behavior. The code reports
`native_runtime_binary_verified=false`; matching RPC declarations do not change it.

Intermediate buyback splits remain exact. The default review supports only
arithmetically unambiguous endpoints. Floor/ceil aggregate-share profiles require
an explicit original split-evidence hash and check the observed amount exactly.
Supporting those fixed algorithms is not a claim about which one a deployed
program uses; selecting a real profile requires the corresponding reviewed
program/runtime evidence. There is no rounding tolerance, aggregate-only pass,
automatic repin or model-defined expression. Missing review stays incomplete and
a different observed split rejects. All wallet output/fee/cost bounds still apply.

Final simulation can opt into an already approved review. Two quota-counted
`getVersion` observations bracket its existing original-message work; unknown or
changed declarations reject. The final row/review exists before these reads. The
same original blockhash, final compute, fee and simulation checks remain, with
no replacement or live transaction. Default historical diagnostics add no calls.
The SQL review creation time must precede the original quote reservation; a
backdated claimed review time cannot rescue an exposed quote. Exact verifier/
source, code pins and review remain fixed across retries.

Owner review, pause and technical publication share the source review fence.
A new owner review with `admission=paused` or changed pins/version supersedes
current admission; old original receipts stay readable. Approval is bounded to
31 days, and a positive final observation is valid for at most five seconds and
its original candidate/review expiry. Missing/disabled original guards, changed
source, stale clocks, a pause or mutated/missing original bytes refuse current
admission. Publication and current checks share one original loader/recomputation;
neither silently recalculates a historical decision under new rules.

Whole financial arithmetic uses this simulation's raw pre-balance metadata and
post-account bytes. It does not relabel an earlier account query as atomic pre-state:
`pre_state_bank_identity_proven` remains false. The explicit owner review supplies
the supported v1 field-invariant and runtime/source trust contract; readonly opaque
state or advisory event values never supply balances, authority or extra costs.
Future signing still needs current program/account/lookup validity, exact activation,
wallet/risk and message checks. A technical receipt is necessary, not permission
to sign or a guarantee about a later chain execution.

The actual quote/core/program/measurement/final/receipt fixture uses injected HTTP,
synthetic balances and ELF-like code. Positive arithmetic, exact split profiles,
runtime/source/code/control/adversarial refusal, current expiry, late approval,
owner privilege, accidental-grant protection, pause, immutable retry, actual
database restore and original-byte/guard tampering are checked. These are labeled
mechanics, not real provider/runtime/strategy acceptance. No real provider, key,
signing, submission or production action occurs.

The077 bridge below consumes these originals for prospective quote-shadow
acceptance. Executable held marks, actual signer/Sender settlement, activation/
envelope/adoption, position protection, funded controls, positive full lifecycle/
handover and final handoff remain local work. Collection-only operation remains
independent.


## Same-response account postconditions (prepared locally)

`execution/effect_accounts.py` now checks every writable resolved account against
post-account bytes from the simulation itself. A missing requested account is
unknown; a null account is observed absence. Known token inventory cannot
disappear without the original reconciled native-close proof. The payer must
remain a data-free System account and writable executable accounts are refused.
All inspected native/token quantities and mint identities are compared with the
same response's balance metadata. Matching slot numbers never bind a prior RPC
read to a later simulation bank.

The shared existing token-extension review supplies the supported control
allowlist. Complete token facts include mint/owner/program, raw units, delegate
and delegated amount, close authority, initialization/frozen state, native option,
stored WSOL reserve, unsynced lamports, extensions, account length and full
account hash. Delegation, external close authority, frozen/uninitialized state,
unsupported extensions, malformed native options, native/base-mint confusion and
unbacked WSOL are rejected. Absent optional authority tags do not activate stale
payload bytes. Supported Token2022 ImmutableOwner remains allowed. Trading mints
must remain readonly, initialized and free of mint/freeze authority; metadata,
raw bytes, program and decimals must agree. Missing same-bank mint bytes remain
incomplete evidence.

Existing WSOL reserves are decoded from the actual token account. Unsynced
lamports are reported separately from token amount and are never silently spent
or refunded. A longstanding account may have a reserve from earlier rent
parameters; current rent cannot be substituted for its stored reserve. New
recorded initialization/allocation paths require the exact observed same-bank
rent floor. The native conservation checker remains independently required.
A transient account created, synced, traded and closed in one execution stays
absent after its exact recorded close; no synthetic zero token holding is added.

The original and final-compute simulation producers both run the check.
`account_postcondition_mismatch` is a terminal rejection, and the measured
compute derivation cannot advance after a mismatch. Migration069 requires this
bounded, candidate-bound, explicitly unauthorized section for newly produced
stored diagnostics. A section reporting violations cannot complete. Existing
terminal diagnostics and original hashes remain untouched; their missing newer
section is not backfilled or treated as a positive verdict. The restore recipe
checks enabled guards and present original sections, while preserving old
readers. Simulation review identity includes the new checker, and qualification
verifier identity includes the actual simulation/checker sources it relies on.

**`verified_postconditions` is a scoped account check, not complete financial
execution acceptance.** It does not establish the prior bank's complete bytes,
immutability of arbitrary program data, deployed program/native-runtime semantics,
all CPI signer privileges, full fee splits, current chain validity or actual
wallet settlement. Every complete-effect, fill, signing and submission authority
flag remains false. Those remaining local adapters and external runtime/deployed
acceptance still need their separately identified proof. A successful node
simulation and balanced token transfers cannot bypass them.

Tests exercise buy/sell and retained/closed/transient WSOL, safe positive account
facts, hidden authority/state/native-backing mutations, coverage/metadata/rent
mismatches, missing evidence, unsupported extensions, readonly mints, stale
optional payloads, allowed ImmutableOwner, original final rejection retry,
blocked compute advancement, real SQL publication guards and restore checks.
They use labeled fixtures and mocked transport; no chain/provider call, key read,
signing, submission, production migration or restart was performed. No package,
service, provider, archive format or second ledger was introduced.


## Original prospective shadow receipt bridge (local077)

The shadow supervisor now consumes076 originals through the existing bounded
observer chain when prospective owner semantics are present. Current admission
recomputes originals and checks the owner source fence before financial use.
Unreviewed work stays modeled; an existing paused or invalid review refuses.

The once-only shadow assessment recomputes each original quote receipt at its
actual use clock, including repeated marks. It checks the exact provider quote
projection, original source/config/wallet, program/runtime/effect originals,
prospective owner review and frozen operating cost ceilings. SOL cash plus owned
WSOL changes supply operating costs; embedded trade amounts count once and old
rent recovery cannot supply profit. Later expiry/pause denies new work without
rewriting earlier evidence. Historical assessment does not lock position
protection or an owner pause.

Positive acceptance also needs the original complete prospective operation and
flat book. SQL binds these to the immutable publication and checks every original
quote/receipt clock and cost reference. Qualification can consume this exact
accepted original alongside its existing gates and pre-freeze winners. Existing
negative064 records remain immutable. No accepted label grants wallet fills,
signing, submission, capital or funded activation.

The same private eight-file archive now retains typed observer/review/receipt and
deduplicated full program-byte rows in quotes.jsonl.gz. Total stream, compression
and host resource limits remain; the larger bounded program row does not enlarge
provider spend. No new service, role, table, dependency or transport was added.
The prepared shadow environment gains only the existing read-only Helius key.
Production configuration or provider use is not authorized by this implementation.

Executable funded held marks, independent signer/key isolation, Sender/settlement,
activation/envelope/adoption, protection and funded controls remain required local
engineering. Positive full lifecycle and funded replacement verification remain
pending; labeled bridge fixtures do not supply real-chain or profit acceptance.


## Original executable held marks (prepared local078)

The existing risk journal can bind each held mint to one original full-unit sell
receipt: `RiskStore.record_wallet(..., marks={mint: final_id})`. It accepts no
caller price, return, fee or completeness flag. The receipt must already exist,
remain fresh, and pass the same whole original code/runtime/financial verifier.
The source/configuration must match the position's original immutable release.
Actual reconciled custody must hold all input units in the quoted account and
supply the wallet token accounts assumed present by simulation, including WSOL.
Partial holdings, absent accounts, wrong controls/releases or insufficient native
cash refuse the mark. Original signed public bytes plus labeled synthetic metadata
exercise the wallet-to-mark mechanism; they do not establish real-chain effects.

The technical verifier now computes the minimum native cash needed through the
actual ordered native-flow prefixes, beginning with the network fee. A WSOL
balance cannot pay a native fee or silently fund setup. Net recovery uses the
provider's retained minimum output, subtracts the worse of frozen/observed network
fee, observed unrecovered setup and frozen uncertain friction, and floors at zero.
Existing rent recovery is ignored rather than made profit. The original receipt
creation/expiry clocks bind availability; no observation clock is refreshed.

Current mark admission runs in the wallet transaction under the existing wallet
then source-review fences. The single original loader now serves async observers
and synchronous wallet transactions through two thin SQL drivers; there is no
second accepting verifier, connection, thread, process or provider. Current
review checks use the latest approval and time after acquiring the source lock.
Historical replay uses the original risk-event clock and takes no owner-pause
lock, preserving a mark that was valid before a later pause/expiry.

A mark refresh may reuse its still-fresh original wallet observation while only
changing original mark references and derived values; cash, custody, flows,
basis, opening clocks and wallet time stay fixed. Missing or expired marks value
at zero, retaining full basis in risk allocation. Expiry-driven drawdown valuation
commits even when current mark admission denies another entry. A changed wallet
ledger head also denies bound admission. Known-unit exits keep their existing
separate risk rules; the actual signer/executor still needs current complete
wallet evidence, fresh trade verification and funded authority.

Migration078 replaces only the prepared wallet-source guard, retaining075 and all
older immutable migrations. Original risk commands retain the mark UUID map,
full evidence is recomputed on recovery, and SQL independently checks original
source, units, custody, cost and clocks. The restore recipe checks original
references without substituting current time. No extra financial table, service,
role, dependency, key reader or provider was added. All results remain
`signing_authorized=false` and `trading_authorized=false`. Actual signer/Sender,
activation/envelope/adoption, protection and funded controls remain required local
work; this is not a funded entry point or production authorization.


## Owner envelope and current authority (prepared local079)

The existing control row remains the single authority root. Its default is disabled
with zero capital. Prepared079 requires a permanent database-owner event for every
execution revision. No existing runtime role can approve/activate or read the exact
private envelope; old table/column grants are removed. Direct control reset/update
is refused. The new private Python store starts no process, reads no key and makes
no provider/signing/submission call.

An owner envelope freezes one permanent wallet, current engineering hash, exact
eligible release manifest hashes, maximum capital, risk/normalization ceilings and
network/rent/tip ceilings. Approval alone grants no capital. Activation needs the
current original daily assessment/report recomputed under its fixed rules, original
flat complete wallet/risk evidence, exact selected policy, no unresolved intent or
latched stop, and cash within the approved capital. It never resets a wallet/risk
epoch or silently replaces the incumbent. Weekly adopted-policy handover remains
separate unfinished work.

Current authority is a fresh gate in the caller wallet transaction: entries need
funded mode and current original daily eligibility; protective sells may use funded
or reduce-only mode; halted permits neither. Every result still has false signing/
submission flags because the independent signer must also verify original intent,
reservation, current wallet/risk, exact candidate and whole technical effects.
A valid old activation receipt is not current authority. Restricting to disabled/
shadow requires fresh complete flat reconciliation; unknown/held states use
reduce-only or an explicit halt, preserving inventory and stop lineage. Research
pause is independent.

The private store is local preparation, not an operational funded API or a request
to activate. Root owner commands, authenticated controls/clearance, automatic weekly
adoption, actual signer/Sender and position supervision remain to be connected and
verified. Labeled test activation changes only peritus_test and moves no capital.


## Owner command and persistent-stop clearance (prepared locally)

`operations/execution_control.py` supplies the root-only, key-free reviewed JSON
command described in RUNBOOK. It reuses079 authority and the existing actual-wallet/
risk journals. Fixed installed source, peer database and owner role are bound before
private access; caller DSNs, environment/credential files, shell, key/transport and
service starts are absent. Status is read-only; approve/activate/restrict use the
existing store and do not create an alternative control root.

New clearances retain a single typed complete owner request/reason and its digest
in the permanent risk event. Exact original risk/wallet heads, restricted control
revision, fresh complete flat reconciliation, no active/unresolved transaction and
an existing stop are mandatory. Replay/restore verifies those original heads and
clocks. A new epoch preserves lifetime drawdown, original stops and all evidence.
Current restricted authority/capital/release remains unchanged. Duplicate UUIDs
return the old event before any new clearance; later stops survive retry/restore.
Old hash-only clearance records retain their necessary historical reader.

The restore recipe preserves post079 original funded history in its inaccessible
isolated database, removing only the obsolete universal foundation-default check.
Earlier snapshots keep their original zero/disabled checks. No production command,
new schema/role/dependency/service, signing or submission was performed. The owner
CLI is prepared; authenticated funded UI, weekly policy adoption/handover, actual
signer/Sender and supervised position protection remain local engineering.

Coupled signer acceptance now includes an original held-wallet protective sell
in reduce-only mode with research paused and collection/backup blocking entries.
Labeled native/provider fixtures pass actual wallet, risk, source, technical,
owner-envelope and narrow-role crypto gates for entry and exit; stale exit banks
and halted authority deny before another key operation. Actual mock node receipts
finalize through the existing ledger/journal/risk counters and complete inventory/
history reconciliation. A coupled dump/restore preserves wallet/risk state and
recovers both original signatures without admission or key access. Qualification
is still hypothetical owner-seeded research evidence; account/provider packets
and public RFC8032 key are fixtures. Production Sender/tip/confirmation, supervised
protection, adoption/UI and the complete research/financial lifecycle remain
engineering work. See IMPLEMENTATION's25 October coupled-exit evidence.

Prepared093 freezes a locally appended Sender tip in the original quote order
before provider I/O. Zero omits the optional JSON field to preserve original
order hashes; it remains valid for diagnostic/historical readers. New real
signing and current executable marks require the Sender tip. The compiler adds
one bounded System transfer after the original provider bundle; it never changes
/build response provenance or requests Jupiter's /submit tipAmount. Independent
account/native/effect checks bind the recipient, original transfer and actual
balance delta. The owner/intent tip ceiling and released network-cost budget
include network fee plus tip. Tips enter actual basis/P&L separately from network
fee counters and rent; over-limit real expense remains recorded with a discrepancy.
Existing signed recovery and historical mark readers remain available. Durable
Sender I/O, confirmation/settlement and complete supervised financial lifecycle
integration remain pending. No production source uses the fixture landing helper.

Prepared094 now records a canonical original-byte Sender request and risk count
before I/O, rechecks the shared original admission after commit, and holds authority
locks through one bounded SWQOS-only/preflight call. The one TypeScript journal
still owns replay/transitions and the three-identical-send bound; a key-free fixed
helper runs inside the Python-owned financial transaction. Duplicate/crash/cancel/
restart recovery preserves counted original requests, unknown outcomes and saved
Retry-After. Acknowledged session unlock avoids a demonstrated cancellation race.
Sender acceptance leaves the intent unresolved and creates no wallet fill.
Original proof/immutability, narrow SQL roles and dump/restore are locally verified
with labeled native/provider data and the public RFC8032 key. Production confirmation/
expiry/settlement and supervised executor/protection remain required engineering.

Prepared095 independently observes original signed bytes through the existing
bounded read-only RPC allowance. Genesis, historical signature status, raw v0
transaction and exact block inclusion must agree before actual wallet effects
and the shared TypeScript confirmed event commit together. Native swap quantity,
rent, network fee and verified Sender tip are derived separately from the actual
receipt. Adverse expense is retained and latches the existing shared risk stop.
Failed fee-only metadata can omit an unavailable inner trace under the new v2
reader; unchanged v1 originals retain their exact previous interpretation.

Finalized/failed terminal journal events require the existing independent full
finalized owner-index/single-bank/all-address history reconciliation. Outcome
count, refreshed original wallet-risk observation and terminal observation commit
atomically. Interrupted pending observation IDs resume that reconciliation using
retained chain facts; completed duplicates perform no new RPC. Later block-time
metadata can supply finality without rewriting the original raw receipt. An
independently finalized different original-slot block reverses provisional wallet
and journal postings exactly and leaves the attempt unresolved. Missing/conflicting
source proves no fill, definitive expiry or replacement permission.

The keyless adapter shares the original Sender session fence, journal replay,
wallet ledger and risk writer. It introduces no second state machine, signing
path, service or CLI. Prepared095 private guards/grants and restore checks retain
immutable original links. Labeled synthetic native/provider responses, actual
narrow SQL recipes and the public RFC8032 key verify mechanics only. Definitive
expiry, complete held-bank/mark coupling, supervised protection, weekly handover,
funded UI and the full positive financial/research lifecycle remain required.

Prepared096 adds keyless definitive-expiry observation to the same adapter/book.
Finalized height must exceed the signed original last-valid height; historical
status and finalized transaction must be absent before and after the existing
complete finalized wallet-source turn. Its actual bank blockHeight must cover
that height, its history must cover every retained reconciliation interval from
the signing wallet head, and the original signature must have no active effects
or presence in those histories. The original snapshot clock is retained, with
the existing five-second terminal freshness gate. No caller booleans, refreshed
clock, empty current page or unsearched signature proves nonlanding.

The one TypeScript journal owns expired/replacement transitions and bounds. The
Python adapter derives its exact expiry proof from original reads/wallet events,
and SQL binds it to original signing, full reconciliation and terminal risk facts.
Journal expiry, actual submitted-attempt outcome and wallet-risk observation
commit atomically. Never-submitted signed expiry contributes no rate sample;
the shared Python/SQL causal count selector excludes it so later actual counts
remain ingestible. No attempt, failure history, risk epoch or wallet book resets.

Labeled tests cover all height/status/transaction/history/bank contradictions,
source absence, stale proof, cancellation, interrupted terminal rollback/retry,
canonical reversal followed by expiry, unsent expiry and original dump/restore.
Completed duplicates use the historical proof clock without another provider or
key operation. Expiry grants no replacement submission or fresh signing authority;
the remaining supervised executor must consume current original admission again.

Prepared097 prospectively requires v2 wallet-risk observations for current
admission/signing and new wallet-bound writes. Historical v1 observations replay
under their original semantics; v2 marks repeat their strict bank checks on
historical replay as well. One shared signer prestate verifier binds native cash,
owned token amounts/identities and account lamports to the actual reconciled wallet.
The technical bank must not precede the wallet bank, and the original Sender tip
plus observed network expense must fit the released all-in fee budget. SQL binds
the original held units, retained basis, costs, banks and protection deadline.

Unknown or invalid transaction opening time falls back to a valid original
finality-block time when available. Otherwise the first complete reconciled bank
after opening becomes an immediate conservative protection deadline. It never
becomes a claimed fill/opening time and never advances on refresh. V2 due inventory
blocks new entries while the existing known-unit protective sell risk path remains
available under all independent source/owner/technical/signing gates. Actual
receipt quantities, SOL basis, costs, P&L and permanent stops remain unchanged.

Labeled tests cover differing native/token/rent/quote balances, old banks and fee
limits; legacy replay with new legacy-write/admission refusal; unknown/malformed/
negative/future opening times with stable refresh; independently fetched actual
mock settlement and known-unit exit assessment; and the coupled native original
entry/full-held-mark/protective signer/exit/restore path. These are local mechanics
with synthetic node/provider packets and public fixture crypto. Supervised
execution, approved source/policy handover and full financial lifecycle remain.


Prepared098 binds new physical quote operations to the existing logical intent
and bounded journal attempt. Attempt0 uses the intent order ID; later attempts
use distinct order IDs and a unique intent/attempt pair. SQL and current signing
bind the exact wallet, side, amount, minimum output and released source. Legacy
first-attempt and earlier signed historical originals retain factual recovery,
without new replacement authority. No new intent name or order ID resets retries.

The keyless original quote planner shares current financial scope, risk valuation,
quote identity and the existing TypeScript replay/transition implementation.
Structural reservation and pre-signing quoted/simulated/cancelled transitions
remain mechanics; the helper cannot sign. Exact duplicate journal IDs validate
current history and return the original projection. Quote windows use actual
preparation time while preserving causal target cutoff, entry delay and expiry.
Budget checks before quoting do not measure impact or authorize signing; the
signer repeats actual original economics and all current independent gates.

A replacement requires independently retained failed/expired chain evidence,
current original target/inventory/risk and owner authority. New expiry version2
additionally binds possible height/slot relationships; version1 remains historical
only for replacement purposes. Fresh technical height cannot regress behind a
known wallet-bank height. Genuine valuation stops survive later admission denial,
and signing proofs bind the risk head after the actual assessment's valuation.

Labeled native fixtures exercise original expiry, fresh distinct replacement
signature, second mock Sender exchange, independent actual receipt settlement,
owner halt and combined dump/restore. Both signatures, Sender results and chain
observations recover with no new RPC or crypto. These are local mechanics with
synthetic provider/node packets, public RFC8032 crypto and hypothetical seeded
research qualification. Supervised service/preflight, source/policy handover,
funded UI and complete positive lifecycle remain required.


The native producer now freezes new entry amounts/minimums from the original
released target, current normalized wallet-risk budget and shared audited native
entry depth/cost hurdle. Network/setup/friction reservations remain budgets until
actual receipts establish expense. The same hurdle serves existing shadow work,
and one original target verifier serves both pre-reservation and current admission.

Entry identity derives from target/mint; protective identity derives from the
actual position's last entry intent. Exact held units/release and current sell
admission govern protection, including under reduce-only/research pause. Owner
halt refuses a new protected action. Root/pending observation/bound quote commit
atomically, and concurrent/restarted calls cannot multiply action/quote allowance.
Actual finalized sell receipts establish cooldown across releases through their
original apply/signing relationship. No wallet/risk/stop history is reset.

Labeled native entry tests prove original budget/quote reservation and restore,
without a build or key operation. The producer's protective path additionally
passes original technical/public-fixture signing, controlled actual ledger/finality
accounting, full-unit exit/cooldown and restore. The later native scheduling
fixture below adds independent Sender/settlement integration; the complete
supervised service/preflight remains required.
These component fixtures retain hypothetical owner-seeded research qualification
and prove no live source/provider acceptance or financial profitability.


The keyless coordinator shares the original technical
observer chain with shadow work, using reviewed evidence only. It appends quoted/
simulated commands through the one TypeScript replay helper, calls the independent
Unix signer with stable IDs and requires its actual committed original SQL receipt
before invoking Sender. Quote, signature, send and replacement allowances survive
restart; an unsigned expired quote cannot become a fresh build under a new name.

A separate coordinator singleton supervises cancellation while each component
retains its own durable wallet fence. Backend loss cancels current work; committed
original actions can still require recovery. Sender reservations become unknown
before later observation. Actual chain/wallet observations precede rebroadcast or
expiry; interrupted finalized observations reuse chain facts without repeating a
transaction fetch/application. Terminal journal replay alone is insufficient when
committed signatures lack retained definitive chain originals, even on cold start.

Complete wallet refresh preserves only currently executable original marks and
never renews their quote clocks. Units, SOL basis, stable protection deadlines and
independently observed stops remain. The actual narrow executor recipe grants
observer writes/build wrappers and source row locking, without keys, signing
insert or owner authority. Local fixture crypto/mock RPC/independent synthetic
settlement prove mechanics; the coupled signer uses the fixture owner connection
and its narrow recipe has separate tests. It now schedules native targets/entries,
original executable full-unit marks and stable protected exits through that same
pipeline. Signed recovery precedes new work; unsigned entry preemption uses current
authority and protection deadlines. A cancelled/exhausted protective action cannot
acquire another ID or allowance, and does not stop factual marking or protection
of another due position. The unbound mark operation cannot become a trade signature.

The native positive fixture runs entry, mark and protected exit through actual
AMM-derived quantities, public-fixture crypto, mock Sender, independently fetched
synthetic chain/wallet finality and exact basis/fees/P&L, followed by halted dump/
restore with no new I/O. Research qualification and daily eligibility remain
hypothetically owner-seeded; this does not establish empirical strategy acceptance.
Automatic current admission requires definitive expiry version2 even for a cold
terminal intent. Legacy version1 remains a factual reader, without freeing budget
for a new action. The disabled service/preflight is now prepared in the existing
package: its fixed entry and keyless Python supervisor use this same coordinator,
with exact peer/effective-grant/source/runtime metadata checks before provider I/O.
The `--check` route exits after those checks without entering execution. Database
or fence loss cannot continue offline; original committed ambiguity is recovered
on restart. Only an operator signal produces a clean service stop.

Prepared099 adds only fixed operational reporting and an aggregate requirement for
the independent monitor. The executor cannot overwrite collector health or other
incidents; its own status contains bounded phases and false authority, with no raw
financial/provider data. Held assets/pending intents still require supervision
under halt/research pause; zero/flat collection-only does not require a funded
process. Collection installation refuses active funded/held/uncertain work before
stopping services or replacing source. Source-review/policy handover, funded UI and
the complete positive research/financial lifecycle remain required; no funded
service is enabled.

Prepared100 adds explicit owner-reviewed source compatibility to the same funded
wallet/risk books. Metadata hash drift alone no longer requires an impossible
manifest rewrite: a restricted owner transaction replays all original history with
the current code, requires identical states/results and appends a linked permanent
review/control receipt. Financial/technical/original evidence checks are retained.
Runtime validates the latest review chain and its exact original book prefix;
old reviews cannot be selected by downgrading code. The scoped owner replay is
connection-bound, unavailable to executor/signer identities, and unwinds on refusal.

No book, peak, stop, failure/submission count, signing/send allowance, release or
capital changes. The owner envelope changes only engineering identity, retaining
its original bounds and restriction. Fresh original reconciliation and downstream
signer/Sender gates still apply. Incompatible historical replay refuses rather than
rewriting receipts; preserve the original runtime for its supported recovery/drain.
Weekly policy/release adoption101 and the complete labelled financial lifecycle were subsequently locally verified; actual funded acceptance remains separate.

Prepared101 now records weekly release/policy adoption in the existing owner
control and risk journals. A restricted, fresh flat account and full original
library selection are mandatory; there is no overlapping funded vintage. The
fixed selector retains SQN/comparability/hysteresis gates, with a conservative
rotation allowance derived from original cash and frozen old/new cost rules.
No model-supplied or absent switching estimate is admitted. The chosen release
must belong to the exact approved owner envelope. One immutable week index and
original IDs preserve the allowance across concurrency, restart, rename and restore.

The original risk manifest remains permanent. The adopted-policy projection now
serves valuation, targets, intent risk hashes, signer/submitter and activation;
historical transitions retain the policy that applied at that point in the one
journal. Adoption cannot clear any stop, peak, failure/submission count, drawdown
fraction or clearance epoch, change capital/source/envelope, or activate execution.
Historical replay checks original owner/daily/cost/selection evidence. Deferred
owner linkage applies only to adopt_policy events, preserving legacy recovery.
The complete positive research/financial lifecycle and funded UI remain required;
no funded deployment, real key operation, submission or activation is authorized.
