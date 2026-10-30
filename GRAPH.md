# Research runtime contracts

Current reference, **30 October 2026**. The bounded research workflow is locally
implemented and verified. Production remains collection-only with research off.
Startup requires the separate deployment/data/capacity/provider/source approval
sequence in [RUNBOOK.md](RUNBOOK.md#delayed-manual-research-startup). Collection,
archives, integrity, backup, retention and monitoring operate independently of
Codex, the dashboard and research enablement.

Product authority is [framework.md](framework.md), especially section 7.6.
[IMPLEMENTATION.md](IMPLEMENTATION.md) indexes engineering evidence; fixtures
never supply real data, provider, profitability or funded acceptance.

## Ownership and process boundaries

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

## Admission, bounded work and recovery

New work needs deliberate research enablement, exact approved source, current
native auditor, fourteen usable audited development dates and protected operational
and memory/disk headroom. Integrity expires after five minutes; other checks keep
their own freshness rules. Missing/malformed/stale/future evidence refuses work.
Migration106 permits only the two named historical-gap/provisional-receipt warnings
in the research-specific monitor projection. Original dashboard issues remain
visible; accepted-period gates and strict funded monitoring are unchanged.

One research advisory-lock backend fences graph turns, compute and retention.
The scheduler hands off before the queued worker starts. Native integrity owns a
separate audit/cache fence; eviction acquires both in fixed nonblocking order.
Backend loss cancels work, and publication still requires its live admitted owner.
Shared provider serialization prevents overlapping research calls. Position
protection remains independent of research pause.

Recover unfinished original tasks/jobs before proposing another experiment.
Manual non-graph jobs require explicit manual recovery. Stable operation, tool,
request and result identities survive lost replies, cancellation and restore;
recovery cannot create a new trial, provider allowance or consumed date. Each
queued run keeps its bounded technical retry; invalid evidence is terminal.
Quiet timer turns return a persisted waiting reason without a model request.

`research/graph_spec.py` caps decisions/deferrals and compact context. Checkpoints
use bounded plain JSON, with no pickle, constructors or import hooks. Active
context remains; ordinary maintenance prunes only eligible terminal context.
Permanent conclusions, original task receipts and experiment evidence stay.
Source drift never restarts a task under an unrelated runtime; preserve exact
compatible recovery bytes and all applied migrations.

## Shared memory and grounded experiments

Retrieve cross-family permanent memory before identifying a new evidence gap.
`read_research_memory` and receipt-bound `read_memory_evidence` expose verified
published development facts, related hypotheses and labelled technical failures;
private/sealed evaluation inputs are excluded. Source text and notes remain
untrusted claims, and hidden model reasoning is not dashboard evidence.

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

One bounded persistent queue normally schedules two worthwhile new-hypothesis
experiments before one justified improvement. Improvements need repeatable
cost-aware development evidence and a specific question. Original jobs keep
priority. Mandatory references, failures, neighbours and recovered duplicate work
all retain their original identities. Every family shares at most ten counted
configurations per research round; only genuinely new audited development dates
can establish a valid new round.

## Search and inference

Research search uses **Unifuncs Deep Search S3-pro only**, at most **two provider
submissions per Asia/Shanghai calendar day**, including retries and unknown
outcomes. Reserve the request slot and shared spend durably before I/O. A new
caller, task, restart or restore cannot reset quota or unknown charges. No paid
requests are needed for engineering tests; collection has no search dependency.

`prepare_deep_search` binds an explicit named gap to original same-task memory and
development evidence. `deep_search` submits that prepared receipt through the
credential-owning broker. Reuse equivalent completed reports locally; cache age
alone grants no refresh permission. Preserve original attempts, response hashes,
URLs/clocks, citation provenance and truncation limits. Interrupted work recovers
its original operation instead of starting a replacement query.

Current dispatch supports no alternate provider, target fetch or async polling.
Historical DeepSeek Search/Fetch records retain their readers but are not a
fallback. `config/research/deep_search_contract.json` still lacks accepted complete
charge/response/FX ceilings, so paid dispatch remains blocked. Do not revive old
per-token estimates or treat a research token limit as a total billing contract.
Inference keeps its existing DeepInfra-first/official-DeepSeek fallback routing,
shared spend ceilings and bounded retry/schema-repair policy.

## Source map and operations

| Contract | Current source |
| --- | --- |
| Graph/admission/context | `research/graph.py`, `graph_spec.py`, `admission.py`, `context.py` |
| Fixed broker/tool protocol | `research/tool_broker.py`, `tools.py`, `tool_contracts.py`, `tool_wire.py` |
| Memory/queue/experiments | `research/memory.py`, `discovery.py`, `experiment.py`, `similarity.py` |
| Provider/search ledger | `research/inference_broker.py`, `llm.py`, `web_sources.py`, `search_contract.py` |
| Original jobs/source/archives | `research/jobs.py`, `job_fence.py`, `source.py`, `operations/job_archive.py` |
| Manual source/enablement | `operations/research_control.py`, migration070 and current admission procedures |

Use RUNBOOK's startup/pause/recovery procedure; this reference grants no rollout
or timer enablement. Source approval pauses research and is separate from the
authenticated enable action. A source/auditor change needs reviewed deployment,
re-audit of original bytes and explicit reapproval without resetting capture dates.
Rollback retains migrations, trials, consumed windows, spend and financial history.
Relevant memory/search/round/discovery/job/control/restore tests use labelled
fixtures under RUNBOOK's serialized `peritus_test` recipe.
