# Execution and wallet contracts

Current reference, **30 October 2026**. Local signing, Sender, settlement,
wallet/risk, owner-control and executor paths are implemented and tested with
labelled fixtures. Production remains collection-only, with execution disabled
and zero capital. Actual strategy, provider, wallet, runtime, recovery and funded
acceptance remain separate. See [RUNBOOK.md](RUNBOOK.md#future-live-activation)
for operational prerequisites and [IMPLEMENTATION.md](IMPLEMENTATION.md) for evidence.

This document describes current contracts. Applied migrations, versioned readers,
original journals and recovery bytes remain permanent; retired milestone plans
are preserved in immutable source checkpoints rather than repeated here.

## State ownership and source map

| Owner | Implementation and responsibility |
| --- | --- |
| Intent/attempt journal | `transactions/src/journal.ts`, `store.ts`: one typed transition engine and durable order/reservation history |
| Signature identity | `transactions/src/signature.ts`: exact original v0 bytes, payer, candidate and Ed25519 signature |
| Technical acceptance | `execution/acceptance.py`, `effect_accounts.py`, `instruction_policy.py`: recomputed original account/program/runtime/economic evidence |
| Wallet accounting | `execution/wallet_receipt.py`, `wallet_ledger.py`, `wallet_ledger_store.py`: actual units, SOL basis, fees, flows and original effects |
| Reconciliation/marks | `execution/wallet_source.py`, `wallet_reconciliation.py`, `wallet_marks.py`: complete original finalized history and conservative executable marks |
| Lifetime risk | `execution/wallet_risk.py`, `wallet_risk_store.py`: allocation, drawdown, failures, pending effects and persistent stops |
| Owner authority | `execution/activation.py`, `source_review.py`, `handover.py`, `operations/execution_control.py`: exact envelope, source compatibility, clearance and weekly adoption |
| Independent signer | `execution/signing.py`, `signer_client.py`, `operations/signer.py`, `transactions/src/signer.ts`: current admission, isolated key access and durable original signature |
| Submission/recovery | `execution/sender.py`, `settlement.py`, `coordinator.py`, `operations/executor.py`: bounded sends, observations, expiry, replacement and position protection |

A successful diagnostic, cached receipt, published release or dashboard login
cannot replace the current owner, financial, source and signing gates.

## Intent, signature and recovery

Intent identity binds wallet, release, target, mint, side and logical action.
Immutable content additionally binds amount/minimum output, reservations,
policy/risk/effects hashes and fee/rent/tip ceilings. Canonical integer strings
own monetary quantities; floating point display never decides accounting.
Version-two buy amounts are positive spend ceilings; actual input can be lower.
Sell input remains exact. Version-one originals retain their exact-input reader
and factual signed recovery, without permission for new version-one signatures.

The TypeScript store serializes the wallet/root and checks at most 128 original
events per intent. Each canonical event binds its predecessor, original clock,
command and resulting projection; insert/root advance commit atomically with
synchronous durability. A dedicated connected client cannot run concurrent store
operations. Recover an uncertain commit with the original event UUID.

Signed, unresolved, confirmed, failed and expired intents retain their reservation
slot until finalization or explicit cancellation. Wallet inventory and lifetime
risk survive terminal orders. Signature metadata binds exact original bytes and
the preceding simulated candidate. A global unique physical-signature claim
survives all wallets, replacements and retirement. Structural wire checks alone
are not Ed25519, lookup-content, program or financial acceptance.

A durable send marker precedes I/O. Acceptance, rejection, timeout and lost reply
leave submission outcome unresolved until original chain evidence establishes it.
At most three identical-byte sends and two replacements are allowed. Replacement
requires independently retained failure or definitive expiry/unlanded evidence,
complete current reconciliation and fresh original target/risk/technical gates.
Renaming an intent/order cannot reset quote, signature, send or trial allowances.

## Technical and source evidence

Whole unsigned acceptance recomputes the final candidate, original measurements,
same-response account bytes, instruction ancestry, native/token equations,
recipient/effect bounds and pinned program/runtime evidence. Missing accounts are
unknown; null accounts are observed absence. Matching slot numbers do not make
separate reads atomic. RPC declarations are not native-runtime binary attestation.
Unknown instructions, control semantics, extensions, fee splits or missing banks
remain refused or incomplete; no rounding tolerance manufactures a pass.

Prospective owner review predates the original quote and binds exact source,
program deployments, supported semantics and bounded lifetime. Current checks
rederive originals at their applicable clocks; later pause/expiry denies new use
without rewriting earlier evidence. Default review supports only explicitly
reviewed algorithms. Original technical success grants no capital or signing.

Held marks reference an existing full-unit sell receipt under the position's
original release. Custody, native setup/fee needs, quantities, costs and banks
must match. Mark refresh cannot renew wallet/quote clocks or protection deadlines.
Missing/expired recovery is zero while full basis still consumes allocation.
Historical marks are not current executable wallet value.

## Wallet accounting, finality and risk

Original signed-message verification is independent of RPC metadata trust.
Accounting derives raw token and lamport changes from the same retained result;
UI amounts and expected quote outputs never substitute for actual effects.
WSOL backing and owned rent enter native totals once. Actual fees, adverse expense,
partial-sale basis and unsellable inventory remain recorded. Direct evidenced
external transfers are flows; arbitrary payouts are not convenient deposits.
Unknown basis/assets/controls, ordering conflicts and pre-balance discrepancies
require reconciliation and cannot disappear from a later favourable report.

The finalized wallet source brackets token-owner indexes around one account bank
and covers wallet, discovered and closed-account histories to the original cutoff.
A short history page is insufficient termination. Original transactions, finalized
status and exact block inclusion must agree. Bounded partial catch-up stays
incomplete and resumes its originals; no caller boolean can establish completeness.
See source limits and quota reservations in `execution/wallet_source.py`.

Confirmed effects retain original block/location and reversible postings.
Canonical fork evidence appends inverse effects in reverse order; it does not
create a new send permission. Finalized outcomes additionally require complete
independent reconciliation. Definitive expiry binds original last-valid height,
absent historical status/transaction, covering finalized bank/history and no
active original effects. Missing evidence proves neither nonlanding nor a fill.
Terminal journal replay alone cannot replace retained definitive chain originals.

SOL is the numeraire. Aggregate entry allocation is at most 20%, using the greater
of retained basis and conservative recovery plus pending buys. Strict drawdown
below 40% uses exact loss/peak fractions. Evidenced flows adjust the peak without
becoming profit. Three consecutive chain failures latch entries; once 50 original
submissions exist, a failure rate strictly greater than 10% also latches. Stable
retries/rebroadcasts do not add observations; expiry does not erase failures.
Restart, database/source loss, forks and unknown balances stop admission until
fresh complete reconciliation. PostgreSQL loss has no offline admitting fallback.

## Owner actions and independent execution

The control row is the authority root; owner events bind every revision. Envelope
approval freezes wallet, engineering/source identity, permitted release hashes,
capital and risk/fee ceilings, while leaving capital unactivated. Activation needs
the exact eligible release, fresh original daily/wallet/risk evidence, a flat
account and no unresolved intent or stop. It starts no service and clears no stop.

Funded mode can admit entries and protective exits; reduce-only can admit protective
sells; halted permits neither new action. Disabled/shadow require the existing
flat-account checks. Held assets and unresolved effects still require factual
supervision under halt or research pause. Collection-only flat/zero operation
requires no funded process. Research pause is independent of position protection.

Stop clearance is a separate explicit owner event over exact wallet/risk heads,
current restricted revision and fresh complete flat state. A new epoch preserves
lifetime drawdown, original stops and counts. Source compatibility review replays
original history and requires identical results before appending a permanent
review; it cannot rewrite manifests, clear stops or silently select old approvals.
Weekly adoption requires the original full-library selection, cost/hysteresis
checks, approved envelope and restricted fresh flat account. Its immutable weekly
allowance survives restart/restore; adoption itself activates no capital.

The root CLI consumes an exact reviewed private request file and its SHA-256:

```text
sudo /opt/peritus/app/.venv/bin/peritus execution-control ROOT_REVIEWED_JSON --sha256 EXACT_SHA256
```

The typed command schema is in `operations/execution_control.py`; do not invent
fields or treat this example as activation authority. The authenticated dashboard
uses the same fixed owner worker for its supported subset, with CSRF/session and
source/revision checks, exact-command review and original-request retry. Source
approval and stop clearance keep their separate administrator requirements.

Only the isolated signer reads a validated private key file. Its fixed Unix
protocol accepts original identities, not caller transactions, DSNs or authority
claims. Exact current source, wallet/risk, target, reservation, technical receipt
and owner gates are checked before key access and again before commit. The
independent Python verifier checks returned bytes/signature. Durable signing and
its journal event commit together; recovery reuses the retained original.

Sender reserves the exact request/tip before network I/O. A Sender acknowledgement
creates no fill. The coordinator recovers original signed work before new actions,
observes before rebroadcast/replacement, preserves ambiguous outcomes on backend
loss and schedules native entries, full-unit marks and stable protective exits
through the same pipeline. Signer/executor grants, source/runtime/peer checks and
service review markers remain separately provisioned. Collection installation
must refuse funded/held/uncertain work before stopping its protection.

## Verification and deployment

Use the pinned Node/runtime and dependencies in `transactions/package.json` and
its lock. `npm run check --prefix transactions` checks types; standalone
`npm test --prefix transactions` skips database integration without its test-only
configuration. Actual PostgreSQL/restore/role cases are driven by Python tests.
Use the lock and disposable workspace `--basetemp` recipe in
[RUNBOOK.md](RUNBOOK.md#development-verification); never target production.

Relevant tests cover original journal/signatures, instruction/account/economic
refusals, signer/Sender/settlement, wallet history/risk, owner controls, weekly
handover, source review, coordinator recovery and isolated restore. Public signed
bytes, public test keys and synthetic provider/account packets prove mechanics;
they do not establish actual chain truth, alpha or deployed funded acceptance.
Exact verification receipts are indexed in [IMPLEMENTATION.md](IMPLEMENTATION.md).
No service, provider request, deployment or funded activation follows from this
reference. Preserve original compatible recovery runtimes and applied migrations.
