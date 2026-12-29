# Technical contracts

This is the implementation reference for research, qualification, execution and
historical imports. Product rules and the end-to-end workflow live in
[framework.md](framework.md); procedures live in [RUNBOOK.md](RUNBOOK.md).
[IMPLEMENTATION.md](IMPLEMENTATION.md) records dated acceptance and verification.
Python paths in the source maps are relative to `src/peritus/`.

- [Research runtime](#research-runtime): process ownership, admission, memory, queue and providers.
- [Qualification and releases](#qualification-and-releases): original evidence, selection and revalidation.
- [Execution and wallet](#execution-and-wallet): transactions, accounting, risk and owner authority.
- [Supplied historical snapshots](#supplied-historical-snapshots): exact packet format, import and recovery.
- [Native evidence and diagnostics](#native-evidence-and-diagnostics): capture audits, baseline and study semantics.
- [Transaction observer pipeline](#transaction-observer-pipeline): unsigned evidence and shadow mechanics.

## Research runtime

The historical OOS protocol supersedes the global stopping counter for new
`research_program` records only. Migrations 128 and 150 implement rolling
selection for `historical_oos_program_v2`. Start with 28 completed UTC days.
Take the latest seven eligible test dates with 14 earlier eligible development
dates. The coordinator and SQL independently derive the split. Both consult
`research_oos_exclusions` for development, live shadow, legacy disclosures
and outstanding commitments. Earlier calendar estimates do not consume days.
Closed historical validation may overlap a later program. The original
disclosure stays on record. The status field `previously_tested_dates`
intersects the current dates with actual selected dates from published tests.
If fewer than seven dates qualify, protect the available dates and future
collection while development continues.
`research_program_eligible_plan` appends the upgrade without modifying an original
program/trial/result. `research_program_oos_selection` permanently seals exactly
seven eligible dates under the existing serial worker and gates. SQL
independently checks selection, source, immutable windows, admission and exposure.
`research_effective_program` preserves legacy readers while supplying the current
reviewed plan. No cash, trial, attempt, quota or spend counters are reset.

`chronological_execution_v4` binds exact `validation_windows` and actual development
end; v1/v2/v3 serialized bytes remain unchanged. Private catalogs/native packets
include selected intervals only. Warmup occurs inside each selected OOS interval,
entries stop before its buffered end, and features/labels/inventory never bridge
excluded time. Retained inventory produces an explicit insufficient-evidence
result, never a fabricated sale or unbounded technical retry. The unchanged winner
must pass all original financial gates and three future live quote-shadow days.
Old programs, fixed dates, strict native flags and results remain historical facts.
Ten configurations bound a complete experiment; legacy rounds retain their caps.
The dashboard distinguishes total quality-eligible history, overlapping OOS dates,
skipped dates, conditional timing and candidate readiness. It cannot infer
qualification from a day count. Long job supervision binds its
heartbeat to the original job ID after source, resource and capture checks.

`chronological_execution_v3` binds the original program seal, candidate freeze
and exact historical validation dates; v1/v2 serialization is unchanged. One
trusted full-population robust selection consumes a protected period. Validation
is evaluated once using the original private assignment and bounded original
attempts. A passing candidate/source/configuration is reused unchanged for three
future live quote-shadow days, with no post-OOS optimization. Existing qualification
readers call that source slot `calibration`; it reuses the original fourteen-day
report and is explicitly labeled as such. No synthetic evidence or numeric pass
authorizes funding. Manifests retain all counted trials (bounded to 1,000 for this
format); this is a storage bound, not new spend authority.

The existing research-job timer advances metadata/private evaluation under the
shared fence. `shadow-step auto` uses the existing shadow service template and
its deliberately provisioned quote-only environment/approval marker. It arms
only passing original OOS evidence and supervises the original book after research
pause. Shadow publication remains once-only. A protected period can retire only
with immutable expiry, confirmed excessive discovery loss, failed validation or
actual shadow-session handoff evidence. Delayed audit/archive checks wait rather
than discard the period; every retired OOS interval remains consumed for future
OOS selection. Historical SQL readers and applied migration bytes stay intact.

Safe reconnect diagnostics retain only category, explicit HTTP status, errno,
close code and next retry time; origin stays unconfirmed. Retry-After is honored
for429/503 within a one-day bound, with minute supervision while waiting. Existing
independent snapshot capture/reconciliation, quotas and evidence rules remain;
missing minute states are never fabricated. No additional feed or platform is
introduced.

Research runs only after the source, data, capacity, provider and manual-control
gates in [RUNBOOK.md](RUNBOOK.md#delayed-manual-research-startup). Collection,
archives, integrity, backup, retention and monitoring operate independently of
Codex, the dashboard and research enablement.

Product authority is [framework.md](framework.md#7-evidence-grounded-research-loop).
[IMPLEMENTATION.md](IMPLEMENTATION.md) indexes engineering evidence; fixtures
never supply real data, provider, profitability or funded acceptance.

### Ownership and process boundaries

One graph runs `propose → validate → act → evaluate → record` in the existing
Python/PostgreSQL stack. LangGraph owns bounded task context, not permanent
experiment facts or financial authority. Library versions are pinned in the lock;
there is no hosted tracing service, agent team, shell tool or second scheduler.

| Owner | Responsibility |
| --- | --- |
| `peritus_agent` | JSON-only checkpoints, bounded model decisions, metadata/health and original-job polling |
| Evaluator/tool broker | Fixed typed tools, private audits, source/report verification and serial original-input compute |
| Model broker | Credential-owning inference/search routes, shared spend reservations and durable provider attempts |
| systemd | Existing timers, process groups, peer isolation and resource bounds |
| Original records/control | Permanent ideas/trials/reports, once-only effects, manual enablement, source approval and risk authority |

The graph cannot set a gate, accept fills, deploy source, change capital/risk,
read keys/raw private market inputs or sign/submit. Agent and evaluator
configuration is key-free; only the model broker receives provider credentials.
The graph/tool/inference sockets authenticate their permitted local peers.

### Admission, bounded work and recovery

New work needs deliberate research enablement, exact approved source, current
native auditor, fourteen usable audited development dates and protected operational
and memory/disk headroom. Integrity expires after five minutes; other checks keep
their own freshness rules. Missing/malformed/stale/future evidence refuses work.
Migration106 permits only the two named historical-gap/provisional-receipt warnings
in the research-specific monitor projection. Original dashboard issues remain
visible; accepted-period gates and strict funded monitoring are unchanged.

The operator-approved 12 November exception permits exploratory admission on a
14-day subset of **28 October–11 November 2026 UTC** despite historical discovery
gaps. `history_exception` retains its exact policy hash, dates, limitations and
unresolved gap count; `accepted_dates` remains the original complete-history
projection. Native minutes, archives, untouched periods, source/enablement,
resource/provider limits and financial qualification still govern their own
boundaries. Future dates receive no discovery waiver. Migration108 exposes this
scope in graph health/context and is included in the scoped research deployment.

Exclusive worker ownership fences admission, compute and publication. Migration131
also recognizes the independent planner lease for the live graph owner. Outside
an advertised worker phase, the planner must obtain the worker lease before
starting a turn. The live worker backend advertises a phase only during
immutable-packet verification or isolated replay of a scheduled development
job bound to the reviewed source. The planner may stage one following proposal
without starting another job. Research retention takes both leases nonblockingly.
Native integrity owns its audit/cache fence. Capture-file eviction still requires
the worker and audit/cache fences.

An independent read session checks each owner and current admission without
waiting behind owner-connection writes. Job statements retain their 30-second
limit. Backend loss cancels work, and publication requires the live admitted
worker. Shared provider serialization prevents overlapping research calls.
Position protection operates independently of research pause.

The worker recovers unfinished original jobs before admitting a following proposal.
A proposal confirmed pending behind an original job consumes no deferral. Resume
unfinished graph tasks before allocating another planning task.
Manual non-graph jobs require explicit manual recovery. Stable operation, tool,
request and result identities survive lost replies, cancellation and restore;
recovery cannot create a new trial, provider allowance or consumed date. Each
queued run keeps its bounded technical retry; invalid evidence is terminal.
Exhausted failures appear in the bounded development-job context even if no
replay run was created. An engineering repair does not reopen their attempt cap.
Quiet timer turns return a persisted waiting reason without a model request.

Migration110 adds `research_hypothesis_pending(uuid)`, shared by the revision and
context frontier. An original unproposed card created by a terminal graph task is
deferred using that task's permanent receipt. This also covers exhausted decision
budgets and failed tasks without manufacturing an empirical rejection. No old row
is updated, and shared-memory/exact-card retrieval remains available. External
cards and substantive variant/batch/result/commitment/audited-window facts retain
their existing revision semantics. Only the evaluator receives direct execution
of the read-only helper; the agent uses the existing secured revision function.

`research/graph_spec.py` caps decisions/deferrals and compact context. Checkpoints
use bounded plain JSON, with no pickle, constructors or import hooks. Active
context remains; ordinary maintenance prunes only eligible terminal context.
Permanent conclusions, original task receipts and experiment evidence stay.
Source drift never restarts a task under an unrelated runtime; preserve exact
compatible recovery bytes and all applied migrations.
An explicitly reviewed orchestration recovery is the narrow exception for an
original job: the source-bound recovery file names its exact job, old engineering,
kernel, configuration, catalog and native-auditor hashes. The new runtime still
needs deliberate source approval and enablement, records its recovery use, runs
the original frozen kernel and keeps the original SQL attempt/trial caps.
The list is empty by default and cannot accept a different native interpretation.

### Shared memory and grounded experiments

Migration 112 adds `research_learning_digest`, an append-only bounded projection
of completed public development reports. `research_learning_value(uuid)` binds
the original report/source/configuration/dataset, fixed calculation, original
hypothesis and each baseline book's exact variant/configuration. Publication's
deferred trigger records it in the same transaction; existing valid publications
are backfilled without re-execution or mutation. Missing original diagnostics
stay `not_recorded_in_original`. UTC serialization and restore guards preserve
identity across sessions. Models cannot author these facts. The evaluator reads
them; the dashboard receives only bounded security-definer projections.

`learning.py` derives a small agenda from current admitted data, remaining shared
capacity and scoped original digests. Its hash and facts are retained in the
existing immutable context/tool receipt and task manifest; there is no additional
queue or model role. Neutral availability may enter independent invention;
performance and prior recipe priming remain excluded. Grounding receives scoped
lessons automatically. A proposal binds its question, original competing
explanation/test, measurement, limitations, budget and conditional next steps.
Before queueing, an exact calculation on the same declared development scope
returns its original evidence; an exhausted job or unaffordable complete reference
set returns immediate feedback. These dispositions create no pending worker job
and no trial. Engineering changes alone cannot create new observation scope.

Proposal-task completion declares its limited scope. The experiment's actual
publication owns the result digest independently. A normal new publication may
justify another bounded task; a reused result, note or passage of time does not
rearm paid work. Original recovery, gate, provider and ten-configuration limits
remain unchanged.

Retrieve cross-family permanent memory before identifying a new evidence gap.
`read_research_memory` and receipt-bound `read_memory_evidence` expose verified
published development facts, related hypotheses and labelled technical failures;
private/sealed evaluation inputs are excluded. Source text and notes remain
untrusted claims, and hidden model reasoning is not dashboard evidence.

Memory search overfetches at most forty candidates per collection, interleaves
owners and note kinds, and balances source domains. It fills spare capacity when
only one group exists; this is retrieval diversity, not semantic novelty or a
family exclusion. Technical failures remain separate from completed development
evidence. An optional
`note_id` retrieves an exact older card within the existing bounded result set;
the subsequent full read still requires its original same-task memory receipt.
Compacted replies retain receipt membership. The graph keeps its last two
retrievals and separately preserves the initial draft retrieval in the task
checkpoint. That retrieval looks up the frozen draft's exact source IDs.
A hypothesis proposal can use a different current-task receipt only when that
single receipt covers every cited idea, source and development run in its
correct category. The graph records the proposed and bound IDs and preserves
the citations. Receipt memberships cannot be combined. Existing card actions
require retrieval of that exact card. Historical IDs embedded in a card grant
no authority. The broker revalidates the original receipt and card normally.
A task retains one bounded working card across report reads and supplies its
remaining decision count. Previously proposed cards remain permanent memory;
an engineering source change does not label them unproposed again or give them
fresh priority. The SQL revision and context use the same global proposal history.
A refused local action returns
bounded correction feedback and consumes one of the existing eight decisions;
an unchanged repeated refusal stops. Unavailable or uncertain operations retain
their original recovery identity, and paid-search retries are unchanged.

A structured hypothesis retains origin, mechanism, causal inputs/availability,
prediction/direction/horizon, falsifier, related work and limitations. Cited
sources/results bind their original hashes. An operator conjecture is labelled
interpretation, not invented observation or empirical acceptance. Fresh review
uses exact source/configuration/report identities and deterministic facts in a
separate bounded context; a model opinion cannot certify deployment or a gate.

Canonical calculation/mechanism and development-only signal similarity checks
conservatively reuse duplicates. Ambiguous overlap needs review; names, retries,
source changes and paraphrases cannot reset lineage or allowance. Only reviewed
primitives and actual available native inputs enter a frozen experiment plan;
models cannot supply executable code or unrestricted expressions.

New contexts include `idea_generation` (`mechanism_first_v1`). Its durable ordinal
continues from the previous invention manifest, alternating open and retained-source
invention. The first original model slot uses the strict `strategy_drafts`
contract at the existing research profile. An explicit prompt projection excludes
recipes, baseline parameters, past cards, rankings and returns. A grouped
`unavailable_screen_slots` inventory gives occupancy states, a complete digest
and per-feature overflow counts. When the selected feature overflows, the
deterministic `draft/memory` read also checks the original program, days,
policy, horizon and blend components. Admission always compares exact identities. Zero to three
drafts and their selection are retained through stable `draft/N` and
`draft/manifest` logical IDs in existing `finding` notes. Empty and interrupted
allocations remain accounted for. Backlog revisions and the continuous
program's next-question records identify eligible work. No new queue, schema, service, privilege or provider is
required. A fifty-allocation review marker is advisory.

Drafts carry a competing explanation and discriminating test. A card's optional
`invention` link binds the original note/hash and exact causal declarations;
mechanism, prediction, falsifier, horizon, input names and source references must
match. Another task can reuse an original unformalized draft only after its
current-task `read_notes` receipt contains the exact full note. A core hash is
only normalized text, not a semantic classifier or fresh lineage. Historical
cards retain their original serialized shape when the link is absent.
The optional `read_notes.note_id` filter retrieves an exact same-owner note after
keyword/title churn; omission preserves the historical request shape and hash.

The planner can save up to three `review_candidates` from the
parent's original context. The follow-up identity binds the root input, task
ID and ordered candidates. The evaluator checks the original journal receipt,
same idea, pre-existing timestamp, unproposed status, core and input bindings.
A `retained_review` manifest binds exactly one original body hash. Slot zero
retrieves it and current memory with deterministic operation IDs. Decisions
one through seven may ground and test only that original as exploration.
An older draft can omit the optional measurement field. Its original text
and input names remain unchanged. No child can issue another review.
Migration 151 extends only the lock-protected planner observation reasons.

Under the v6 planning contract, a completed task can record a `next_idea`
for a continuous sealed program. A fresh invention binds its input to the
root evidence, predecessor ID and chosen question. The original review takes
priority when eligible. An unavailable review can use the same reserved
context lookup for independent invention. A rotating task cannot start a
retained review. The approved question menu, cost and data readiness constrain
selection. `idea_generation.rotation` carries the visited features and
contrast cycle. The next turn uses the original finish time for pacing,
so restarts and scheduler polls cannot advance or postpone it. Delay in
minutes starts at zero then grows through 1, 2, 4, 8, 16 and 30. The cap is
30 minutes on unchanged evidence. Any new evidence has its usual identity.

The graph keeps `selected_core` in the immutable result. It checks an exact
repeat against earlier completed selections on this revision before reading
grounding evidence. Similarity, family and calculation checks still govern
experiment admission. If the manifest reaches its byte limit, exact question
text may be restored from the pinned source only when the reconstructed rows
match the original digest. The original context receipt remains unchanged.
The single schema correction may receive fixed diagnostic codes for known
constraints. Invalid content and exception messages stay private. A budget
deadline preserves the original decision without consuming a technical retry.

Card creation continues within the same eight decisions. The coordinator retrieves
the exact newly stored card, retains its receipt membership and working body, and
can next propose its experiment. Original input-name diagnostics grant no data
acceptance. `blocked_evidence` proposals return immediate bounded correction
feedback, while genuine queued proposals still yield to trusted serial admission.
Repeated immutable reads use a task-bounded history; the unchanged repeated
refusal rule and original technical-deferral limits remain intact. Old admitted
checkpoint contexts without `idea_generation` retain their original tool-decision
entry path; source admission and operation-contract identity are never bypassed.

One bounded persistent queue normally schedules two worthwhile new-hypothesis
experiments before one justified improvement. Improvements need repeatable
cost-aware development evidence and a specific question. Original jobs keep
priority. Mandatory references, failures, neighbours and recovered duplicate work
all retain their original identities. Legacy rounds share at most ten counted
configurations across families and need genuinely new audited development dates
for a new round. New sealed programs use ten per complete experiment and retain
every cumulative trial within the existing spending, queue and compute limits.

### Search and inference

DeepInfra serves `deepseek-ai/DeepSeek-V4.1-Flash-1214` first. The official
`deepseek-flash` fallback requires a matching visible release. Routine,
research and review calls allow 4,096, 32,768 and 65,536 output tokens
respectively, including reasoning. Only the validated result crosses the
local socket. A generation POST has 600 seconds. When the 900-second broker
window cannot accommodate a retry and 30 seconds for accounting, the graph
resumes the same operation at its stored deadline. A source review and the
following proposal run in separate turns. All original route slots, recorded
charges, schema bounds and spending caps still apply.

Research search uses **Unifuncs Deep Search S3-pro only**, at most **two provider
submissions per Asia/Shanghai calendar day**, including retries and unknown
outcomes, and **maximum depth 3**. Reserve the request slot durably before I/O. A new
caller, task, restart or restore cannot reset quota or unknown charges. No paid
requests are needed for engineering tests; collection has no search dependency.

`prepare_deep_search` binds an explicit named gap to original same-task memory and
development evidence. `deep_search` submits that prepared receipt through the
credential-owning broker. Reuse equivalent completed reports locally; cache age
alone grants no refresh permission. Preserve original attempts, response hashes,
URLs/clocks, citation provenance and truncation limits. Interrupted work recovers
its original operation instead of starting a replacement query.

The operator's 12 November update removes a monetary ceiling/FX review as a
search-dispatch prerequisite. `config/research/deep_search_contract.json` uses
the versioned request-quota policy and sends `max_depth=3`; its existing research
token budget remains 10,000. Migration109 permits a zero USD reservation for that
exact policy while keeping USD cost unknown (`NULL`), enforcing depth at most
three and the unchanged global two-request quota. Reported usage and its CNY
token-cost estimate remain recorded. Unknown charges are never reported as free.
Inference's existing USD budgets, routing and bounded retry/schema repair remain
unchanged; quota-authorized search is accounted separately from those USD caps.
Original monetary-policy records and their readers are preserved.

Current dispatch supports no alternate provider, target fetch or async polling.
Historical DeepSeek Search/Fetch readers remain available. Search still needs a
named gap after original memory retrieval, current research admission and the
credential-owning broker. Unsubmitted old billing refusals cannot poison a later
operator-authorized request; actual paid/uncertain attempts retain their original
recovery and quota identity. Local conjectures remain labelled and citations are
never invented.

### Source map and operations

| Contract | Current source |
| --- | --- |
| Graph/admission/context | `research/graph.py`, `graph_spec.py`, `admission.py`, `context.py` |
| Fixed broker/tool protocol | `research/tool_broker.py`, `tools.py`, `tool_contracts.py`, `tool_wire.py` |
| Memory/queue/experiments | `research/memory.py`, `discovery.py`, `experiment.py`, `similarity.py` |
| Provider/search ledger | `research/inference_broker.py`, `llm.py`, `web_sources.py`, `search_contract.py` |
| Original jobs/source/archives | `research/jobs.py`, `job_fence.py`, `source.py`, `operations/job_archive.py` |
| Bounded current metadata reads | `research/catalog.py`; original native catalog remains a historical reader |
| Manual source/enablement | `operations/research_control.py`, migration070 and current admission procedures |

Use RUNBOOK's startup/pause/recovery procedure. Source approval pauses research and is separate from the
authenticated enable action. Source changes require reviewed deployment and
explicit reapproval. A native auditor identity change additionally requires
re-audit of original bytes without resetting capture dates.
Rollback retains migrations, trials, consumed windows, spend and financial history.
Relevant memory/search/round/discovery/job/control/restore tests use labelled
fixtures under RUNBOOK's serialized `peritus_test` recipe.

## Qualification and releases

Original batch selection, qualification, release publication, daily revalidation
and weekly handover use the contracts below. Positive lifecycle fixtures establish
mechanics; actual strategy, provider/runtime and funded acceptance remain separate.

### Original evidence and chronological gates

The evaluator consumes exact original records, never replacement model metrics or
dashboard summaries. The current numerical policy lives in
`config/research/policy.json` and [framework.md](framework.md).

| Stage | Required original evidence |
| --- | --- |
| Development | Fourteen usable audited UTC days; frozen config/source/dataset; complete archived counted study and numerical gate |
| Validation | New programs protect seven quality-selected historical OOS days before development, then freeze one unchanged winner; legacy calendars retain their prospective freeze. Original commitment, evaluation release/report and verified artifacts are required |
| Legacy calibration | Original fourteen development plus seven actual validation days, excluding intervening gaps; new programs reuse the unchanged development winner for final shadow readiness without post-OOS retuning |
| Quote shadow | Finalist frozen/armed before three full future UTC days; original publication head/sequence, complete coverage/accounting and verified archive |

New eligible-day historical development and sealed historical OOS packets share
`historical_native_eligible_days_v2` (original continuous v1 receipts stay readable): 1,440 native snapshot minutes per UTC day, verified
archive, one capture policy, usable/reviewed selected states, and at most 864
seconds of closed global PumpPortal discovery outage per day (interval union).
Missing snapshots, open/unknown and pool-specific gaps still fail. The immutable
manifest stores a derived receipt alongside original strict native flags; report
readers recompute it. Original reports and old queued sources retain their rules.
The policy is source-bound in `config/research/historical_quality_policy.json`;
it does not relabel legacy segmented history, USDC or future live shadow.
| Execution/operation | Every original quote use bound to its prospective, fresh, recomputed whole technical receipt, exact costs and complete original operation |
| Review/trials | Complete counted population, original failures/references/neighbours, source/report/review identities and both pre-freeze winner receipts |

Development requires SQN≥3 with at least 100 trades/20 mints; validation requires
SQN≥3/√2 with at least 50/10. Shadow requires at least 20/10 and positive net SOL
P&L. Required trade-day distribution, complete chronology, costs/stresses,
conservative retained inventory and strict drawdown below 40% remain mandatory.
No numerical pass establishes executable returns or current funded authority.

### Counted selection and immutable assessment

`research/batch_selection.py` considers all original counted v2 study centres,
mandatory references, failed/cancelled attempts and registered neighbours. Missing
unfinished work returns waiting; terminal failures stay nonwinners. Source,
dataset, window and risk/cost evidence must be comparable. A robust centre needs
its two counted ±5-minute neighbours, each with positive SQN and at least 80% of
the centre. An edge cannot invent an uncounted neighbour. Legacy batches retain
their ten shared development/calibration configurations. New programs compare the
full counted population under the bounded original-evidence manifest; a ten-row
planning or display limit cannot truncate selection. Retries never reset counts.

One immutable decision per batch/stage precedes candidate validation/finalist
commitment. A different named candidate returns the original selected winner
without consuming a new window. Selection/freeze share their population locks;
late receipts cannot upgrade a candidate to preselected evidence. Standalone
exploratory replays cannot replace the required complete study winner.

`research/qualification.py` loads original archived evidence and the accepted
shadow execution receipt, preserving missing/failed reasons. Missing evidence is
insufficient; contradictory evidence rejects. A loader/integrity failure publishes
no financial verdict. `strategy_qualification` records one original verdict per
published shadow book/finalist. Lost reply, restart, code change or restore returns
that verdict; later favourable quotes cannot overwrite it or reset exposed dates.
Do not assess prematurely expecting to replace an insufficient result.

A positive original assessment can establish `qualification_eligible`; all
assessment/release records retain `trading_authorized=false`. Original execution
uses are checked at their use clocks. Later review pause/expiry prevents new use
without rewriting earlier valid evidence. Later protection exits cannot improve
the original experimental period result.

### Release, daily eligibility and weekly adoption

`research/releases.py` binds the qualified assessment, exact configuration,
source/dependencies, actual calendar, full trial/gate/review history, SOL allocation
policy and operation/depth/cost limits into an immutable release manifest. Preparing
or publishing it does not deploy source, activate capital, clear stops or sign.

Administrator publication writes exact `manifest.json` and `source.tar.gz` under
`/var/lib/peritus/releases/RELEASE_UUID`, outside agent-writable scratch. Directories
are 0555, files 0444, and the hierarchy is root-owned. Existing bytes are verified,
not merged/repaired. Missing source needs exact verified hydration; corrupt
originals remain for inspection. Database manifests and original archives support
reconstruction without changing the release identity.

`research/revalidation.py` evaluates fixed released rules over seven completed UTC
days, with causal warmup and a recent-three-day confirmation from that same book.
It is not new search or untouched validation. Original source/input/result/archive
identity, shared technical attempts and once-only publication survive restore.
Mandatory stress returns, coverage/SQN/distribution, reconciled daily closes and
conservative inventory/drawdown gates all apply. A new missing/stale/failed day
cannot fall back to an older pass or erase an idea's permanent history.

Maintenance considers the full immutable release library, not the dashboard's
bounded list. Weekly comparison requires common audited native inputs, UTC dates,
source/policy and SOL risk/cost budget. It keeps SQN/comparability/recent-return/
stress/hysteresis and actual switching-cost gates. The Monday review waits for its
03:20 UTC boundary and current jobs; incomplete work cannot seal an empty decision.
Owner adoption additionally requires the exact approved envelope, fresh restricted
flat account and original full-library selection. One immutable weekly allowance
survives concurrency/restart/restore. Risk stops, peaks, failure counts, capital
and source authority remain intact; adoption itself does not activate execution.
See [owner actions and independent execution](#owner-actions-and-independent-execution).

### Commands and display boundary

Only after a compatible reviewed rollout and required enablement/preflights, the
bounded key-free evaluator procedure can run:

```text
peritus qualify-strategy ORIGINAL_SHADOW_BOOK_UUID
peritus prepare-strategy-release ORIGINAL_SHADOW_BOOK_UUID
```

The administrator can separately publish an already eligible original record:

```text
sudo /opt/peritus/app/.venv/bin/peritus publish-strategy-release RELEASE_UUID
```

These examples grant no deployment, spend or funded authority. Do not bypass
permanent guards, inject synthetic accepted receipts, alter verdicts, reverse
migrations or reset a ledger. Destructive fixtures run only in serialized
`peritus_test` with disposable workspace scratch, as specified in RUNBOOK.

Migrations071/107 and `web/workspace.py` provide bounded published display and
recorded-account views. Dashboard counts are original assessments/releases, not
the currently eligible full library. Summaries and simulations are not evaluator,
signer or activation inputs. Sealed private results stay sealed; page loads do
not compute qualification. Original reports, source hashes and versioned readers
remain available after cache eviction and supported restore.

## Execution and wallet

Signing, Sender, settlement, wallet/risk, owner-control and executor paths are
locally implemented and tested with labelled fixtures. Execution remains disabled
at zero capital. Actual strategy, provider, wallet, runtime, recovery and funded
acceptance follow [RUNBOOK.md](RUNBOOK.md#future-live-activation).

This document describes current contracts. Applied migrations, versioned readers,
original journals and recovery bytes remain permanent; retired milestone plans
are preserved in immutable source checkpoints rather than repeated here.

### State ownership and source map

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

### Intent, signature and recovery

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

### Technical and source evidence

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

### Wallet accounting, finality and risk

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

### Owner actions and independent execution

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

### Verification and deployment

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

## Supplied historical snapshots

`accept-export` accepts one explicit native-snapshot packet. It makes no provider
request or purchase. A sample, query/coverage agreement, license and scoped quote
must be reviewed before acquiring an export. A real provider and an accepted
24-day dataset remain external work; the local fixtures are labeled tests.

The supported format is `supplied_native_snapshots_v1`, defined and enforced in
`src/peritus/research/historical.py`. This deliberately reuses the native
account, token/control, normalization, admission and fee-state decoders. A vendor
must supply compatible account evidence and normalized snapshots. Candles,
present-day token lists and unsupported layouts are refused; there is no adapter
that invents missing reserves, controls, fees or arrival times.

### Packet contract

Use a gzip-compressed USTAR archive, at most 8 GiB compressed, with no links,
directories, PAX/GNU metadata or executable source. Member order is exact:

1. `export.json`, at most 128 MiB, UTF-8 strict JSON.
2. `graduations.jsonl.gz`, at most 128 MiB compressed and expanded. Each bounded
   line contains `mint`, `signature`, `transaction` in the existing raw migration
   receipt format. The native decoder checks successful canonical creation,
   program/PDA/account identity, slot and chain time. Missing receipts remain
   explicit; they cannot establish accepted graduation coverage.
3. For each chronological catalog record, its raw member followed by its derived
   members, in the order listed in `export.json`. Each is at most 8 MiB. Names
   are `rounds/00000/snapshot_round.jsonl.gz` and
   `rounds/00000/KIND.parquet`, then `00001`, etc. No unlisted member is accepted.

The total expanded archive is bounded at 64 GiB, but only one round is extracted
at a time. The compact result is bounded at 32 GiB expanded and 8 GiB compressed.
The fixed subprocess has no network, keys, database, shell tools or other data
mounts; CPU is limited to 600 seconds and address space to 768 MiB. Its allocator
uses the pinned Polars `_RJEM_MALLOC_CONF` override for one arena without
background threads/retained virtual mappings, following
the [jemalloc runtime options](https://jemalloc.net/jemalloc.3.html). Host service
memory, disk admission and collection priority apply independently. Failure to
fit these limits is a technical refusal, never a successful abbreviated audit.

`export.json` has exactly these fields:

| Field | Meaning |
| --- | --- |
| `version` | `supplied_native_snapshots_v1` |
| `provenance` | Fields below; no credentials or authenticated URLs |
| `begins_at`, `ends_at` | Actual aware UTC half-open interval, minute boundaries, already elapsed, at most 25 days |
| `warmup_minutes` | 0–1440; 24 observed days must remain after this declared warmup for complete retrospective acceptance |
| `sampling_seconds` | 60 |
| `membership` | `point_in_time_including_rejected_dead_unsellable` |
| `availability` | `mode` (`recorded` or `declared_historical_lag`), nonempty `assumption`, integer `lag_seconds` (0–86400) |
| `coverage_gaps` | Bounded list of `source`, `started_at`, `ended_at`, `reason`; explicit missingness inside the interval |
| `records` | Up to 36,000 ordered native catalog records, described below |
| `graduation_rows` | Exact line count in the next member, 0–10,000 |

Provenance has exactly `source`, `query`, `license`, `license_sha256`, `exclusions`,
`cost`, `acquired_at`, `chain_source`, `chain_evidence_review_sha256`.
`license_sha256` hashes the exact UTF-8 license text. `cost` records `currency`
(`USD` or `CNY`) and a nonnegative decimal-string `amount`, including a free
sample's zero cost. `exclusions` lists every known omission. Acquisition follows
the supplied interval. The independently reviewed chain source differs from the
vendor; its review hash must be supplied deliberately at invocation. Hashes bind
retained bytes and the operator's review, not cryptographic proof that a vendor's
RPC responses came from a particular endpoint. Original response authenticity,
license suitability and full-chain discovery completeness need external review.

Each catalog record has exactly `id`, `due_at`, `decided_at`, `policy_version`,
`selected_pools_sha256`, `raw`, `derived`. UUIDs identify original artifacts;
policy/membership hashes use the native catalog's existing canonical contract.
Each source has `id`, `kind`, `relative_path`, `sha256`, `byte_size`, `row_count`.
The raw kind is `snapshot_round`; it contains one ordinary raw snapshot receipt.
Derived kinds are `pool_snapshots`, `capture_admission`, `quote_marks`, plus both
`pool_scout` and `pool_activity` for the v2 capture policy. Parquet parent IDs,
financial fields, controls, marks, memberships and clocks must replay from raw
evidence. Zero-row derived files preserve empty/dead periods. Raw candidate
membership includes rejected names; later registry state is never consulted.

Recorded availability preserves original closed-round clocks. Assumed historical
lag must match every catalog availability clock exactly and is always labeled
insufficient for complete retrospective acceptance. Acquisition time cannot be
substituted for an earlier decision time. Missing rounds, gaps, changed pool
identities, unknown selected controls and missing graduation evidence do not
become fabricated zeros or successful history.

### Manual operation after approved rollout

Apply the reviewed additive migrations and permission recipe first; do not run
these commands against the existing deployment as an implicit upgrade. Prepare
the packet in a private evaluator-readable directory. After deliberate research
enablement and passing evaluator/data preflight, run a bounded manual task using
the key-free evaluator environment, for example:

```bash
sudo systemd-run --unit=peritus-export-review --wait --collect \
  --property=User=peritus_evaluator --property=Group=peritus_data \
  --property=EnvironmentFile=/etc/peritus/evaluate.env \
  --property=WorkingDirectory=/opt/peritus/app \
  --property=PrivateNetwork=yes --property=NoNewPrivileges=yes \
  --property=UMask=0077 --property=MemoryMax=768M --property=CPUQuota=100% \
  --property=Nice=10 --property=IOSchedulingClass=idle \
  --property=TasksMax=32 --property=TimeoutStartSec=900 \
  /opt/peritus/app/.venv/bin/peritus accept-export /private/export.tar.gz \
  --sha256 ACTUAL_EXPORT_SHA256 --license-sha256 REVIEWED_LICENSE_SHA256 \
  --chain-review-sha256 RETAINED_INDEPENDENT_CHAIN_REVIEW_SHA256
```

Keep the reviewed packet outside any active future validation/shadow reservation.
The existing disclosure guard consumes the entire interval before the audit;
failed audits cannot make exposed dates untouched again. A paused import cannot
start. Running work yields to loss of its singleton, research pause, unhealthy
collection, memory or protected disk headroom. No service or timer is added.

The once-only private publication is keyed by the export checksum, with six
files under `evaluation/history/SHA256`: `export.tar.gz`, `request.json`,
`source.tar.gz`, `manifest.json`, `acceptance.json`, `rounds.jsonl.gz`.
`historical_export` preserves its original source, provenance, report and file
identities. Duplicate invocations reuse the original verdict, including after a
code change or a lost reply. Inspect retained `.staging-*`/`.uncommitted-*`
directories before manually removing failed scratch; never remove committed
unarchived bytes. No automatic retry acquires different vendor data.

The existing encrypted private object transport stages and verifies these exact
files, within its existing shared allowance. Collector SQL permissions cover delivery
metadata. It reads published staged bytes for transport and cannot query or
mutate the evaluator report rows. Delivery retries do not rerun
the audit. Verified old stage/bulk copies can be pruned by ordinary maintenance;
small permanent receipts remain. Missing verified bytes require explicit root
hydration, using the existing backup environment:

```bash
sudo /opt/peritus/app/.venv/bin/peritus hydrate-export ACTUAL_EXPORT_SHA256 \
  --name rounds.jsonl.gz
```

After all six originals have verified archives, the existing manual `screen`,
`replay`, `study` and `stability` commands accept `--export-sha256 SHA256`. They
use the full original packet's actual dates, replacing `--hours`, register the
ordinary fixed candidate/reference trials and use the same isolated engines and
publisher. The original audit source must remain compatible with the reviewed
native auditor/runtime. Hydrate missing required inputs rather than recomputing
acceptance under new code. Use the existing bounded evaluator service procedure;
its writable paths must include the private export cache when hydrating it.

Every result remains `supplied_exposed_development`; native collection and
qualification flags remain false. These diagnostics do not supply the native
14-day startup gate, future seven-day validation or the final future shadow.
An accepted data packet is neither a profitable strategy nor accepted executable
returns. Missing economic/operational evidence still blocks promotion. Import
acceptance grants no provider purchase, deployment or funded authority.

## Native evidence and diagnostics

### Native audit and immutable artifacts

The audit reads a consistent original catalog, verifies raw/Parquet checksums and
parent identities, re-decodes financial/token state and replays selection from
recorded candidates. It never reconstructs membership from today's registry.
Missing rounds, invalid selected states, gaps, marks, unsupported controls and
unverified archives stay explicit. Scout/activity and quantitative projections
must match original raw-round evidence. A seven-day observed-cohort flag needs
one continuous policy and verified archives; it establishes sample continuity,
not complete discovery or executable history. Current screens retain vendor
activity fields without using them as baseline factors.

Token-2022 review checks base lengths, mint padding/account type, complete TLV
bounds and duplicate IDs. Supported mint extensions are metadata pointer (18)
and token metadata (19); supported vault extension is immutable owner (7).
Metadata mint identity and bounded Borsh lengths are checked; metadata URIs are
never fetched as instructions. Mint/freeze authority, frozen/delegated vaults,
external close authority and program mismatches block compatibility independently.
Unknown IDs, transfer fees/hooks, pausable/nontransferable/confidential/delegate/
amount-changing extensions and malformed layouts remain unsupported. Metadata
update authority alone changes metadata, not transfer approval. `controls_reviewed`
is a technical transfer-semantics result, not a rug-risk endorsement.

The current compact native-input stream permits 32 GiB uncompressed; older frozen
2/8-GiB sources retain their original bounds. The earlier deployed 2-GiB limit
is historical. Streaming does not relax memory, runtime, compressed-file or
protected disk/copy limits. Earlier measured density projected about 6.4 GiB for
seven days at the 300-full-state ceiling and 19.2 GiB for 21 observed days;
these are planning observations, not current capacity acceptance.

Reproducible factor runs retain seven artifacts: `manifest.json`, `spec.json`,
`source.tar.gz`, `rounds.jsonl.gz`, `acceptance.json`, `report.json` and
`decisions.jsonl.gz`. Source bundles contain reviewed Python/configuration and
the dependency lock, excluding bootstrap/runtime secrets. Input/config/source
identity deduplicates completed results. Only the trusted coordinator publishes;
archive tasks change delivery status, not results. Authenticated report downloads
verify the registered checksum. Corrected evidence gets a new version.

### Baseline screen

#### Alpha Discovery V2 independent edge diagnostics

New counted `factor_screen` jobs use `EdgeScreenSpec` with cost model
`independent_native_round_trips_v1` and SOL accounting. Legacy `ScreenSpec`
files omit the new fields and retain their historical JSON/hashes. Queue only
development jobs through the shared counted registry, serial worker, frozen
source/catalog/attempt, verified publication and permanent digest. Screen
evidence cannot become validation, calibration, shadow, release or funded
evidence. The old gross screen remains a reader/diagnostic; no legacy result
is upgraded.

`executable_opportunity_v1` requires the current observed pool/controls, fresh
clock and positive slot, reviewed executable native quote input and enabled buy
and sell. The shared formation function excludes unsupported formation-time
states before ranking; later execution failures remain original outcomes. The
market condition is unconditional or positive median causal lookback log return
of the resulting complete cohort. The individual condition is unconditional or
positive score. Optional fixed lifecycle bands are all, through 120 minutes and
after 120 minutes; other eligibility and continuous warmup still apply. A formed
zero-entry decision is recorded as abstention, never as a fabricated trade or
missing collection. Comparators use the same eligible opportunity count/subset.
The optional policy is excluded from serialized legacy configuration when absent.

The independent diagnostic uses each selected token at most once per decision
for the candidate, same-cohort simple momentum and fixed-seed uniform reference.
Embed fixed diagnostic reference statistics in the one counted screen; each
independent strategy configuration and every separately tested portfolio reference
still counts. Every hypothetical quote starts from a new fixed 0.1 SOL reservation,
1% physical quote-vault cap, 50 bps uncertain friction, 50,000 lamports per
operation, 3,000,000 lamports refundable rent, 1 SOL operation maximum and 1,000
bps immediate round-trip cost cap. Use original buy delay, the first observed
state within endpoint tolerance, and holding horizon plus 15-second exit delay.
Native integer quote logic charges original fee schedule and own reserve delta;
never invent a fill or exit. Entry unavailable is no fill, not a landed fee;
unavailable exits retain original cost and are excluded from complete-return
claims, with separate zero-recovery stress. Right-censored labels are explicit.
Gross full-cohort reference means retain their original all-matured-label rule.
Return per reserved lamport and per formed decision expose no-fills and abstention.
Independent opportunity labels overlap and depend on the same tokens and days;
they are not portfolio P&L, NAV, risk, SQN or independent statistical observations.

For promotion to study only, a published original must have accepted full
14-day development coverage, at least 100 observed candidate outcomes, 20
distinct mints, three UTC days, at least 60% positive observed days, complete
positive after-cost return and better per-reservation net than the fixed
references (simple momentum is itself when the candidate is momentum).
These are exploratory support requirements, not qualification. The trusted
proposal and serial admission verify the original report hash, source, active
sealed program, matching formation, horizon and costs; matching five-book study
then uses all original risk, stress, SQN, breadth and chronological gates. No
gross screen or unsupported diagnostic may substitute for this evidence.

`observed_activity_imbalance` ranks (five-minute vendor buys minus sells) over
their nonzero sum. `observed_activity_intensity` ranks log1p of observed rolling
five-minute USD volume minus log1p of rolling one-hour USD volume/12, with a
positive longer window. Exact vendor source, mint and canonical pool must agree;
timestamps must precede formation by no more than 900 seconds. Null, stale or
nonfinite values exclude the name under that measurement, never mean zero.
Both source-reviewed standalone calculations use the existing conservative
lineage, no new provider calls, no independent traders or transaction flow claim,
and are not blend components. Their coverage is a counted test result.

The liquidity/age-conditioned momentum diagnostic freezes a 15-minute lookback
and label horizon, 30-minute continuous warmup/minimum age, five-minute UTC
decisions, at least 20 eligible names and fixed top-three selection. The schema
permits long-only top-N 1–5 and 5–60-minute horizons, rejecting short directions
and percentage buckets. Legacy percentage-bucket reports remain readable.

Scores are OLS residuals of trailing log SOL pool returns against an intercept,
standardized log1p(age_minutes) and log physical quote-vault depth in the current
eligible cross-section. Rank-deficient/ill-conditioned controls skip the decision
rather than silently changing the feature. Plain momentum selects the same N;
the full-cohort equal-weight statistic is gross diagnostic evidence, not a book.

Every formation input is actually available by decision time and at most 120
seconds old. Missing minute history or policy drift prevents formation. Native
SOL features need no USD mark; legacy USD features still require currency marks.
Entry is the first available snapshot at/after decision plus 15 seconds; the
label endpoint is the first at/after entry plus 15 minutes, each within 90 seconds.
Retain actual endpoint times. Future membership never filters a formed cohort.
Missing/invalid/empty-vault outcomes stay explicit; immature labels are censored.
Any missing matured label suppresses descriptive aggregate means. Zero recovery
is separately labelled stress, never observed profit.

The screen reports gross sampled endpoint returns/rank IC, without orders, costs,
cash, NAV, Sharpe, p-values or promotion authority. Before seven-day capture and
100 complete decisions it is insufficient; afterwards it remains exploratory.
Exposed dates cannot be reused as untouched evaluation.

### Fixed physical-SOL depth pairs

`depth_deficit_avoidance` uses `DepthProtocol` and `matched_depth_replay_v1` through
`propose_experiment(analysis="replay_depth_match")`. It requires an original
retrieved grounded card, complete causal minute history, native SOL accounting,
a lookback of at least fifteen minutes and the fixed fifteen-minute horizon.
Thresholds are source-owned literals, unavailable as model parameters. Old
configurations omit `depth_protocol`; their serialized bytes/hashes remain stable.

The initial physical quote-depth reference is the median of the first half of
the lookback observations. OLS fits current log-depth change against an intercept,
standardized log1p(graduation age) and log(initial physical SOL depth), using the
current eligible cross-section only. Its predicted depth supplies each name's
age/depth adjustment. Singular or ill-conditioned controls refuse formation.
The last third (at least three observations) must remain at/below 90% of adjusted
depth for a deficit, or at/above 95% for a stable name. Both require pre-entry
price change of at least -1%. Physical quote reserves exclude virtual depth;
reserve changes identify neither LP withdrawal nor volume/order flow.

Stable names are ranked by current log depth relative to adjusted depth and
matched greedily, without replacement, to the nearest eligible deficient name.
Fixed calipers are 0.2 log1p-age, 0.2 log-initial-depth and 0.01 log-price-change;
normalized absolute distances are summed, with mint-address ties. Require at
least five pairs, half the declared minimum names (rounded up), and top-N pairs.
No future return, fill or membership enters the pairing. Full pairing/protocol
metadata is bound into formation traces and fingerprints.

Four configurations reserve atomically under the same original conservative
`reviewed_price_momentum_v1` family and shared ten-configuration round cap:
stable-depth candidate, simple momentum, seeded uniform and matched deficient
long-only book. The last book takes the exact mates of candidate selections and
copies their allocation priority/weight, with original deficient scores retained.
All ten stresses run; costs, 20% aggregate allocation, gas, inventory and drawdown
rules remain shared. Realized fills/exposure may differ and are reported.

The full matched-cohort gross endpoint contrast requires complete outcomes;
missing matured labels suppress its headline mean and immature labels remain
censored. Repeated names and overlapping horizons are dependent. After-cost book
contrasts remain descriptive; the existing three-endpoint uncertainty intervals
do not cover the additional matched-depth contrast. This protocol supplies no
registered parameter-stability evidence and cannot enter private evaluation,
counted finalist selection or funded qualification. A separate reviewed extension
would be necessary for those stages. Migration 111 adds reference/count guards
and lineage without modifying historical migrations or records.

### Stress, stability and attribution

`matched_replay_stress_v1` runs candidate, simple momentum and fixed-seeded uniform
top-N books on common formation cohorts and cash/risk/cost budgets. Realized
exposure may differ; path hashes and entry-notional capital-time measure it.
Budget-matched excess is not exact exposure-matched selection excess. The gross
full-cohort equal-weight comparator and one seeded uniform reference do not
establish exact net equal weighting or its precise expectation.

All ten framework stress cases are mandatory. The three selection configurations
are counted trials; frozen execution treatments are not adaptive search. Partial
or altered reports are refused and unexercised treatments stay insufficient.
Every setting, failed trial and immutable reference link remains in the library.

`matched_replay_stability_v2` adds fixed ±5-minute candidate lookback neighbours
(default 10/15/20) with the same holding horizon, warmup, eligibility and portfolio
settings. Momentum/uniform references retain the central lookback. All five
configurations reserve atomically and every candidate lookback runs all cases.
No fine-step search or automatic winner is introduced. Reports preserve central
deltas, reference excesses, positive-setting counts and eligibility fingerprints
including causal decision clocks/names. Real neighbour availability differences,
sparse opportunities, overdue inventory and unexercised stress remain insufficient;
no future intersection or invented fill matching repairs them. This is one-axis
exposed development evidence, not broad robustness or independent validation.
Original v1 studies remain readable. See `config/research/stability_review.json`.

`book_attribution_time_blocks_v1` reconciles book cashflows plus terminal risk
recovery by mint and authenticated pool coin-creator, including failed-order fees
and stranded rent. First landed entry attempt fixes creator attribution per order;
missing/default creators remain one unknown group, never independent-owner proof.
Entry-notional capital-time uses actual elapsed clocks. Concentration distinguishes
positive profit, absolute P&L and exposure. Removing top-one/top-three positive
contributors is fixed-path sensitivity, not a reallocated rerun.

Paired daily budget-matched excess retains partial edges. Equal sampled holding
counts/notional paths permit labelled conditional excess, not equal current gross
value or intraminute exposure. Baseline candidate/cash and two reference contrasts
use deterministic circular two-day block resamples of daily NAV increments.
Nominal family adjustment covers three primary endpoints times ten configurations.
Twenty complete days, capture/clock completeness and assumptions in
`config/research/analysis_review.json` govern interval availability; missing days
suppress intervals rather than selecting favourable observations. A 21-day export
may meet that floor and a three-day shadow cannot. This diagnostic interval floor
adds no funded waiting period. Exact net full-cohort exposure matching and verified
beneficial ownership are limited diagnostics, not hidden qualification gates.

## Transaction observer pipeline

### Original unsigned evidence

`execution/jupiter.py` freezes exact operation/order/source/configuration/wallet/
pool/amount/slippage identity and quote window. It uses explicit v0 messages,
strict raw-amount/instruction schemas, bounded streaming, no redirects and no
untracked retries. `quote_operations.py` durably reserves shared provider use,
serializes the wallet and preserves at most three original attempts/backoff.
Completed schema results remain immutable and cannot be refreshed into a new
quote merely by expiry or restore. Model/research/web identities lack these tools.

`execution/instructions.py` decodes pinned exact-input direct/shared Jupiter v1/v2
routes and Pump buy/exact-quote-buy/sell arguments, v2 fixed accounts and supported
setup/compute/cleanup. It checks encoded amounts/fees, recipients/authorities,
unreviewed tails and privilege escalation. Outer decoding alone does not accept
CPI, lookup contents, actual accounts, runtime semantics or effects. Reviewed IDLs
and their source identities live in `config/idl/`.

Independent bounded account probes retain mainnet/anchor state, pool/vault/mint/
fee bytes, wallet ownership/controls/balances and mature lookup-table contents.
The core bank has at most 100 accounts, ten-second freshness and at most an
eight-slot observation span. Token-program interpretation comes from those
observations. Executable/ProgramData metadata is not binary attestation. Execution
reads remain inside shared total/background quotas and the 400-call daily subcap.
Missing/unknown banks never become invented account state.

The private unsigned v0 candidate is frozen before diagnostic RPC, binding lookup
resolution/privileges, instructions, blockhash/expiry and bounded compute settings.
Exact-message fee/height reads and unsigned simulation preserve original bytes.
Native Pump CPI roles/amounts and parser-provided address semantics are retained
separately from compiled wire bytes. Missing trace/balance/fee information remains
unknown. Program-bank/loader/upgrade observations are immutable and deduplicated.
RPC declarations are an explicit trust assumption, not native binary proof.

Same-bank Rent, token/native equations, volume-account funding, associated-token
operations and actual input/output protections must agree with the pinned integer
quote model. PumpFees and Anchor self-events bind exact bytes/ancestry/authority;
statements cannot substitute for balance effects. Shared-router phases bound
wallet funding/refunds/output and intermediary starting balances; subsidy, retained
wallet funds and dust sweeps reject. Wallet WSOL setup/cleanup is distinct from
shared-authority WSOL. Unknown sibling instructions, extra trades, changed compute
and forbidden nested helpers reject even when aggregate deltas are zero.

The final diagnostic coordinator freezes a distinct compute-v2 candidate using
integer ceil(120% measured units), capped by the original limit. Only compute-limit
quantity bytes may change; preserve accounts, instructions, blockhash and expiry.
A fresh exact-message fee query and final simulation rerun all effect checks even
if the capped wire is unchanged. Original wallet fence, quotas, attempts, private
archive and terminal-result reuse remain. No diagnostic establishes a fill.

Whole technical acceptance additionally requires prospective owner review of exact
source, program/runtime/fee semantics and its lifetime. Current checks rederive
originals at their applicable clocks. A later pause/expiry denies new use without
rewriting earlier valid evidence. Opaque/unreviewed deployed semantics stay
unaccepted. The same whole verifier serves simulation, original quote use and
wallet checks; no loader/model opinion bypasses it.

### Quote-backed shadow

A prospective shadow session binds the frozen finalist to actual future dates,
causal native decisions, atomic all-in reservations and one serial SOL book.
Recheck the shared 20% held-plus-pending budget at modeled fill using the greater
of basis and conservative recovery. Retain balanced raw assets, failed inventory,
fees/rent, held clocks, exact flow-adjusted drawdown and bounded marks/exits.
Armed books refuse fixture events and targets published after their decision.

The quote worker prioritizes due exits/stale marks under its wallet fence.
Protection ignores research pause; new risk requires current collection/monitor/
resource/depth/cost gates. Capacity/window boundaries stop entry and preserve/drain
holdings. Missing required supervision is visible through an aggregate monitor
without exposing private financial inputs. Coverage uses actual audited dates,
decisions and archives; report presence alone cannot qualify.

Each original quote use must have its prospective, recomputed whole technical
receipt, original costs and complete operation. The once-only published packet
consumes the period before encrypted transport; retry/restore reuses original
bytes and verdict, never a second experiment. A final period cannot first be
consumed by another simulated holdout. Held marks require an original full-unit
sell receipt bound to release/source/configuration, reconciled custody and cash
for fees/setup. Recovery subtracts worse frozen/observed fees and friction;
missing/stale recovery is zero with basis retained. Refreshing a mark cannot
refresh wallet time, erase stops or renew protection deadlines. Quote-backed
shadow is simulated evidence, never an actual wallet fill or capital authority.
