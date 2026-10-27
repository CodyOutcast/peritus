# Bounded research scheduler

This is locally verified research engineering. Research/model/signer services and
research/funded migrations remain undeployed; the separately approved collection
supervision/dashboard rollout is recorded in IMPLEMENTATION.md.
Collection-only operation does not need the scheduler or an active Codex session.

**Collection priority:** maintain the approved capture/retry recovery and dashboard
daily summary described in RUNBOOK.md before optional research.
Summaries report expected agent/job mode, failures/stalls and quota waits from
persisted evidence; they neither call models nor enable the scheduler. Deliberately
disabled research is not an incident. Collection-only external alert destinations
are optional; the operator inspects the dashboard daily. Funded gates remain.

**Discovery contract — approved 24 October 2026:**
[framework.md section 7.6](framework.md#76-evidence-grounded-research-discovery--approved-24-october-2026)
defines cross-family memory, grounded hypothesis cards, family/configuration
deduplication, the exploration/improvement queue, shared ten-configuration research
rounds and **Unifuncs S3-pro only / two requests per Shanghai day**. These are
locally verified in080–089, including the combined
delayed-start/recovery rehearsal. The complete positive financial lifecycle is
also locally verified with labelled inputs. Actual data/provider/host/funded
acceptance remain external. Descriptions of the old first-program/Search/Fetch
path below are historical source evidence. Existing inference routing is unchanged.

The single graph is `propose -> validate -> act -> evaluate -> record`, with a
bounded fresh-source review and a wait for the original queued job. It uses
`langgraph==1.2.16` and `langgraph-checkpoint-postgres==3.2.0` in the existing
Python package and PostgreSQL database. These dependencies solve the required
checkpoint/resume problem; there is no hosted LangSmith, agent team, shell tool,
generic queue or second workflow runtime. Transitive LangGraph SDK/prebuilt and
LangSmith packages are installed by that library but are not application services
or telemetry destinations. The service disables automatic tracing.

LangGraph owns task context only. Permanent run/trial/source/report records own
experiment facts; existing controls own enablement and risk authority. The graph
cannot set a gate, accept fills, deploy source, change capital/risk, read raw
market files, access provider keys, sign or submit transactions.

## Admission and process boundaries

Migrations060–063 prepared the library checkpoint schema, task receipts, aggregate
admission functions and the former DeepSeek Search/Fetch evidence. Preserve these
applied migrations and immutable records while replacing active research search
through additive reviewed changes. Runtime `.setup()`
is not called; schema changes stay in reviewed owner-applied migrations. Runtime
checks the pinned adapter's migration number. The ordinary backup includes task
and checkpoint rows. Only terminal context older than one day is pruned by
existing maintenance; permanent conclusions/results and active checkpoints stay.

The graph runs as `peritus_agent`, using `research.env` with an agent DSN and no
provider keys. It calls only the authenticated local tool and inference sockets:

| Owner | Work and authority |
| --- | --- |
| Agent | Small graph, JSON-only PostgreSQL task checkpoints, metadata/aggregate health and scoped original-job polling |
| Evaluator | Existing fixed tool broker, private data audit, deterministic queued worker, source/report projections and permanent unqualified publications |
| Model broker | Existing inference router; prepared Unifuncs S3-pro replacement081 with shared two-request Shanghai-day quota; reviewed total-charge dispatch contract remains absent; credentials/spend ledger only, no private evaluator data |
| systemd | One scheduling timer, process lifetime and cgroup limits; no model-driven service commands |

One dedicated research advisory-lock backend fences graph turns, queued compute
and research retention. The scheduler releases it before the evaluator worker
starts. Native integrity has its own bounded audit/cache fence so long research
cannot starve the fresh integrity checks required by its own admission. Market
cache eviction acquires both fences in fixed nonblocking order, preserving original
files for either reader and avoiding lock cycles. A lost backend cancels its owner; a model or tool result must
still have a live admitted task owner at publication. Provider attempts share the
existing model lock, so S3-pro search and inference completions do not overlap.
Pending position protection remains independent of research pause.

Before new work, require deliberate `research_running`, the exact approved
`control.research_engineering_hash`, fresh healthy collector/monitor status,
14 actual audited development dates under the current native auditor, and memory/
disk headroom. None of these signals alone proves financial qualification.
Original unfinished graph/compute work is recovered before another idea. A
non-graph manual job needs explicit manual recovery instead of automatic takeover.

The graph has at most eight model decisions and four source/finalist review
operations per task. These model-turn limits do not grant additional searches:
all Unifuncs provider submissions must fit the separate shared two-request/day
ceiling, including retries and unknown submissions. Temporary deferred responses retain their original logical
IDs and provider deadlines; eight deferrals end the task with a durable limitation
instead of starting a new allowance. The original three provider slots and one
schema correction remain enforced by the shared router. Each real queued run
retains the existing one technical retry. Invalid evidence is terminal. Neither
checkpoint replay nor a lost reply creates another experiment, trial or paid
operation. The current backlog projection admits grounded work across families and materially
new evidence; model prose, note churn and unchanged polls cannot generate paid work. Recover original
jobs first; waiting for new data/quota must not create a new round or allowance.

Checkpoint values use bounded plain JSON, with no pickle, object constructors,
import hooks or arbitrary serialized types. Tasks are capped at 256 checkpoints,
1024 blobs and 2048 pending writes; individual values are at most 64 KiB. Task
context remains compact, with bounded relevant projections retrieved across
families from permanent research memory. The current shared-memory path supersedes the original first-idea-only projection. Do not turn checkpoints into a growing
transcript or a second permanent memory system. Notes and source text remain
untrusted data; evaluator permissions and sealed-period protections still apply.

## Fresh review and web sources

New source evidence and advancement proposals obtain a fresh review context:
the fixed program specification, exact retained source declarations and their
file/source hashes, exact configuration, report hash and deterministic results.
The generation conversation and hidden reasoning are excluded. Review opinions
are recorded as scoped notes with their original model operation/hash. Long
reviews keep bounded note excerpts while the original model result remains in
the permanent model ledger. Same-model review has correlated errors; it never
certifies source deployment, execution correctness or a financial pass.

Research search must use **Unifuncs Deep Search, S3-pro exclusively**, through
the existing credential-owning broker. Use the operator's existing `.env` key
through runtime configuration without exposing it to the graph or artifacts.
Exact endpoint, schema, credential variable, async/poll behavior and pricing
must be verified; the prior DeepSeek contract and `$0.00075` estimate do not apply.
Until replacement and quota enforcement are verified, the old research web path
is not an approved fallback. Preserve its immutable evidence and required readers.

Before provider I/O, atomically reserve both shared spend and one of **two total
provider requests per Asia/Shanghai calendar day** across all callers. Retries,
poll/fetch requests and unknown possibly submitted calls consume that same quota.
Original operation identity, reservations, unknown costs and provider deadlines
survive restart/restore; no other caller or new task can reset them. No fallback
search provider, automatic top-up or quota rollover. Existing inference model
routing and its retry policy remain separate and unchanged.

Search only for a named gap after relevant-memory retrieval. Reuse saved reports,
deduplicate equivalent questions and require an explicit new question or justified
changed evidence before refreshing a topic. Local cache reuse makes no provider
request; cache age is not permission to spend. Retain original report/source URLs,
bounded original response bytes/hashes, publication/retrieval times where known,
provider-summary versus original-source provenance, and truncation/coverage
limitations. Request supporting and opposing evidence plus transferability to
PumpSwap. Treat claims as untrusted until checked. No actual paid search is
needed for local acceptance; use labelled stubs and record external verification
separately. See IMPLEMENTATION.md for acceptance checks and verification evidence.

The checkpoint API and synchronous durability behavior were checked against
[LangGraph checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers).
Application stable IDs and trusted records remain necessary because replay can
re-execute a node after an uncertain external action.

## Operator rollout after the engineering goal is ready

These commands are a prepared procedure, not authorization to execute them now.
Apply the reviewed source/dependencies, additive migrations and permission recipe
under the normal rollout contract. Finish/recover old tasks with their original
source/runtime before upgrading; source drift never silently restarts a task.
Back up first and retain the old checkout/runtime and exact applied migrations.
The installer stops the scheduler/brokers/worker and disables the research timer
on upgrade; collection-only installation enables none of this work.

1. Check deployed native permission preflight, collector/monitor freshness,
   archives/backup/restore receipts, actual accepted dates and quota/disk headroom.
   The independent integrity service continues building the 14-day evidence.
2. Inspect the exact deployed hash with the key-free evaluator/operator command
   `peritus research-source-hash`. Review that source, the current finite
   engineering evidence and the actual provider terms/costs. Only after the
   required local engineering/operational gates pass, use the prepared root-only
   `approve-research-source SHA --revision REV --request-id UUID` command described
   in RUNBOOK.md. It checks the installed administrator-owned source and records
   approval while pausing research. Enable separately in the authenticated
   dashboard after readiness passes. Do not infer approval from installation,
   this document or a numerical backtest.
3. Keep provider keys only in `model.env`; `evaluate.env` and `research.env` are
   key-free. Review `/etc/peritus/inference-approved`, `research-tools-approved`,
   `research-jobs-approved` and `research-approved` markers. Operator ownership
   and deliberate `research_running` enablement are required separately.
4. Start the already prepared inference and tool brokers. Start
   `peritus-research.service` once and inspect the resulting task/job/source/model
   records and journal. Only after acceptance, enable
   `peritus-research.timer`. Its OnSuccess handoff starts the existing evaluator
   job unit with `research-job`; it recovers original work and
   repeats the same source/data/health admission before computing. The global
   lock prevents overlapping graph/worker/retention work even across restarts.
5. The timer wakes every 30 seconds after a turn. Quiet periods return waiting
   without a model call. It does not manufacture daily ideas, backfill a model
   quota or automatically enter validation/shadow/funded operation. Advancement
   proposals remain separate permanent untrusted requests for the trusted
   lifecycle/control path.

For a research pause, use **Pause research** in the authenticated dashboard.
The database receipt immediately closes new graph/model/tool admission. Disable
the research timer for a planned operational shutdown. Stop the research service/worker and the
two brokers as appropriate; systemd joins their process groups before restart.
Collector, archive, backup, integrity/monitor and held-position protection stay
independent. Do not clear an active checkpoint or give it a new task ID to bypass
a failed allowance. Restore the same database/source/runtime and resume its
original task. Old response-contract operations require their original reviewed
runtime; expanded contracts never reinterpret a completed old result. Missing/
corrupt source/evidence requires verified recovery; an
unmatched new source remains refused. Terminal task receipts survive checkpoint
eviction; new work requires an actual backlog revision.

For rollback, stop/disable the research timer and service/worker/brokers first,
retain the new DB migrations/evidence and switch to the reviewed old compatible
runtime only when its pending work is understood. Do not reverse applied
migrations or reset collection, trials, consumed dates, original spend or financial
state. Actual deployed service/peer isolation and full-host operator acceptance
remain external. The local tests use labeled fixtures and mocked providers;
they prove mechanisms and recovery, not alpha or live execution acceptance.


Prepared migration070 supplies the concrete source-approval and authenticated
research-control procedures. Dashboard enablement and `research_graph_admitted`
share the source/auditor/collector/monitor/fourteen-date database check. Integrity
must be no older than five minutes, matching its one-minute timer and dashboard
freshness policy; the old one-hour graph allowance is superseded by the additive
procedure update and current Python admission. No applied migration is edited.
Stable request UUIDs return original receipts, current revision prevents stale
tabs from approving another decision, and source approval always pauses research.
No page/polling endpoint hashes source, starts work or calls a provider; runtime
identities are computed once at application startup. Root approval performs its
own exact installed-source check. A source change requires reviewed deployment
and explicit reapproval. This does not approve the current unfinished engineering
or install/start any research process. Funded control remains disabled/zero.


## Grounded cards and shared evidence (prepared local080)

The first framework7.6 slice now uses the existing permanent notes, source cache,
tool receipts and original public reports for bounded cross-family memory.
read_research_memory returns related ideas, interpretations, source references,
original published development identities and separately labelled technical failures.
read_memory_evidence requires that original same-task retrieval and reuses the
existing report verifier/curator for actual cost/outcome summaries across families.
Missing/unseen/changed originals and borrowed task receipts refuse. Private job/
evaluation periods are not a memory source. Source text and notes remain claims.

propose_hypothesis records origin, mechanism, prediction/direction/horizon, causal
input/availability requirements, falsifier, related-work comparison and limitations.
Cited sources and development reports are original/hash-bound; operator conjecture
is a model interpretation of the declared source idea, not a fabricated operator
observation. Every card retains false empirical acceptance and experiment/financial
admission. Availability annotations do not establish that data or a reviewed
primitive exists. Trusted admission and queue integration are implemented in080–089 and remain separate from the card itself.

Cards reuse research_note with exact deferred tool/memory/evidence receipts and
one private integrity/restore verifier. Exact repeats serialize and reuse original
notes; restart/restore returns original receipts without another experiment.
The graph no longer prefers the first program or emits free-text hypothesis notes;
a structured proposal ends its bounded task. One report projection implementation
serves both owned-candidate analysis and the receipt-bound memory read. Ordinary
historical notes/receipts keep their existing reader contracts.

Full local suite1793/520.02s and focused109/34.97s prove labeled mechanics only;
no production deployment, actual search, key read or provider call occurred.
Canonical/mechanism/signal admission, full round/2:1 queue and readiness/manual-start
integration were subsequently locally verified in083–089; see the current ledger. The S3-pro replacement and global
two-request Shanghai-day gate have separate prepared081 verification below.
The old web path is not an approved
fallback. Collection-only research remains disabled and requires no Codex session.


## S3-pro-only named-gap dispatch (prepared local081)

prepare_deep_search freezes an explicit named question after an original same-task
memory retrieval. Its stored mechanism, fixed gap category and original development
facts own question reuse; paraphrases/model IDs/notes/source clocks do not create
new paid permission. deep_search passes only the prepared receipt ID through the
v2 inference wire. A narrow original getter exposes only that live task's exact
prepared question to the credential broker. Model-selected provider/model/cost/key
parameters and the former Search/Fetch actions are rejected.

The existing web-operation/spend records own original request/topic/model/contract,
raw responses, retry clocks and cached reports. The same shared spend fence reserves
at most two S3-pro provider submissions per Asia/Shanghai date, durably before I/O.
Unknown/error/retry submissions consume slots and retain unknown costs. No alternate
provider, target fetch or async polling is supported. Inference routing is unchanged.
Equivalent completed reports retain original clocks/bytes; interrupted same-topic
operations require original recovery. A committed response lost before projection
is rebuilt from its permanent attempt without another request. Old attempt bytes
are not overwritten by retry; provider-generated reports/citations remain claims.

The documented key name is UNIFUNCS_API_KEY and prepared wiring grants it only to
model.env. Paid dispatch requires an owner-reviewed source-owned complete charge/
response contract with maximum total billed tokens and conservative currency
ceiling. Those fields are absent in the shipped JSON, so dispatch stays blocked;
research-phase token budget alone is insufficient. Public docs establish the
S3-pro endpoint and CNY0.004/1000Token price, not actual account/billing acceptance.
No real provider call or credential read was performed. Status shows aggregate
quota and charge blocker; preflight/restore check original guards and references.
Trusted lineage/signal/round/queue and delayed-start integration are locally
verified in080–089; exact evidence and current state are in IMPLEMENTATION.md. Retained historical web records keep their readers;
the former paid transport/price rules are retired for active research.

## Prospective shared round bindings (prepared local082)

The existing strategy_trial registry remains the counted configuration authority.
New trials atomically bind to one permanent round per development start, across
all idea/family labels. Existing immutable trials can bind before new compute
without rewriting their original rows. Direct/manual/queued new compute requires
the binding too; original recovery updates and daily fixed revalidation retain
their contracts. No extra scheduler or compute queue was introduced.

Round and original-family ceilings serialize under the existing research fences.
The calculation hash ignores narrative names and caps, retains numeric settings,
and refuses an already-bound equivalent calculation with its original variant ID.
Current reviewed primitives share a conservative existing price-momentum lineage;
model labels cannot own trusted identity. Automatic evidence reuse and mechanism/signal novelty admission are supplied by
the subsequent083–089 integration, not by this budget backstop alone.

The round freezes its original policy, nominal fourteen-day development window
and bounded experiment plan. Global advancement requires at least seven days and
new currently audited owner-approved data, never exhaustion or a source rename.
Protected dates remain excluded. Aggregate status enters graph context and the
authenticated polling view; preflight and restore verify permanent guards and
original links/counts. Actual native/supplied packet scope and hypothesis plan
binding, persistent exploration/improvement scheduling and the complete delayed
startup rehearsal were subsequently locally verified in085–089.

## Original calculation reuse (prepared local follow-up)

Before allocating new metadata, the trusted registry compares the reviewed
calculation identity under the existing research fence. Cosmetic wording and
proposed family IDs return the original registration/configuration; direct SQL
clones still refuse. The manual coordinator and broker both read the original
configuration before source/input/job identity is formed, so a differently named
request cannot create another computation for the same original inputs/source.
Actual new admitted windows keep the original variant and add linked batch
evidence under the existing shared cap/calendar gates. No new queue/table/process
was added. This comparison alone is not complete mechanism/signal novelty admission;
subsequent083–089 supply that integration, the queue and actual-scope plan.

## Reviewed primitive and signal-trace foundation (prepared local083)

Explicit hypothesis source can select the reviewed price-reversal and steady
minute-return-fraction primitives as well as momentum/residual momentum. They use
the existing complete causal price/eligibility history, no generated formula or
new data service. All conservatively share the original historical lineage and
stricter allowance; a distinct explanation is not proof of signal independence.
At the083 checkpoint the model registration menu remained baseline-only.
Prepared088 replaces that model effect path with grounded serial admission below.

Development replay/study formation streams retain full eligible mint/score pairs
once per causal formation for the pending trusted similarity reader. Reference/
scenario books do not duplicate this trace; private publication boundaries and
original study cohort hashes retain their contracts. Older traces missing these
scores cannot establish novelty. Mechanism/signal admission, actual-scope plans,
the persistent 2:1 queue and delayed manual-start integration remain required.

## Original signal comparison (prepared local084)

read_signal_similarity accepts original run IDs from the same-task memory receipt,
not paths, model scores or thresholds. The trusted reader validates manifest and
development/private scope before opening the original report and signal stream.
Native calibration and insufficient supplied acceptance refuse. Two cohorts are
merged with fixed resource/size bounds, and the original hashes, IDs and times
remain in the permanent tool receipt. Old traces without full cohorts stay unknown.

Sufficient common eligible observations can flag substantial mean absolute rank
correlation, including opposite/sign-changing relationships. Missing overlap never
establishes novelty. Every result denies independence, profitability, new-family
allowance and financial authority. A flagged relationship requires an incremental
prediction in the pending experiment-admission path. This read-only action adds
no compute job or trial, and collection-only research remains disabled.

## Grounded opportunities and actual-input declarations (prepared local085–088)

read_hypothesis_card retrieves the full original untrusted card through the
same-task memory receipt. propose_experiment records an untested opportunity with
reviewed coarse parameters, original prediction/falsifier, causal input bindings,
related lineage and optional original signal diagnostics. Concurrent paraphrases
reuse the original opportunity; at most16 pending roots per current source are
retained. Improvement requires original repeatable complete after-cost SOL
development evidence and a specific question. A proposal reserves no trial/job.

The compact context/backlog lists pending opportunities, the reviewed primitive
menu and persistent queue order. The initial baseline remains a reference/legacy
registry anchor. Prepared088 adds trusted admission in the existing serial worker.
It first recovers original queued/running/retryable work, including requests not
ready yet. New work requires current source approval, manual enablement,14 audited
days and collection/resource health. The normal order is two exploration candidate
opportunities per worthwhile improvement, persisted by original admission/job IDs
across restore; mandatory reference books and duplicate recovery do not count as
opportunities. When one side lacks admissible work it uses the other, or waits.

Original after-cost improvement evidence is rechecked. Canonical original
calculations retain their identities; the worker verifies actual frozen inputs
before reusing an exact published result. Existing measured development signals
are compared when available, independently of optional model diagnostics; high
redundancy requires an incremental prediction. Missing observations establish no
novelty. All reviewed primitives retain the conservative original family cap.
References/coarse neighbors reserve atomically with the candidate; a refusal
rolls back that candidate's partial reservations. New rounds still require valid
weekly/audited-data progression. Unchanged exhausted technical failures retain
their original jobs and do not gain another attempt through wording/source alone.

The paid backlog includes a genuinely new source-approved weekly audited scope
when it can advance the existing round and clears disclosure. It uses the same
calendar decision as admission. Clock/subweekly movement alone does not restart
paid work, and this projection reserves no new allowance.

The model decision schema and agent broker no longer expose direct registration
or submission effects. Necessary trusted in-process operator/recovery helpers and
historical SQL action names remain. The graph freezes an opportunity, records its
bounded conclusion, and yields to the same worker; no new queue table/service exists.

At the shared manual/queued compute entry, the internal freeze_experiment_plan
receipt commits actual original input hashes, observed scope/provenance, policy,
round/family ceiling and all counted references/coarse neighbors/stress protocol
before starting the child. Retry verifies its exact receipt; historical completed
results are preserved. Internal bind_experiment_plan receipts link the actual plan
and original grounded admission/card hashes before child compute; both receipts
commit first. An exact prior public result is adopted without another compute,
and its reuse receipt excludes it from opportunity ordering. Internal actions are
absent from model DTOs. Prepared089 connects the readiness UI, mandatory normal
manual-command gates and the combined delayed-start rehearsal described below.

## Normal startup and discovery readiness (prepared local089)

The normal screen/replay/study/stability commands now require the same current
source,14 audited dates, fresh collection protection and explicit enablement as
autonomous research. The guard is rechecked during input audit/compute and before
publication. Original queued/recoverable work retains priority. research-job always
requires these gates; the old optional --scheduled switch is removed. Explicit
--id recovery can adopt an original manual-only job under current gates, without
changing its original source/assignment. Trusted in-process coordinators remain
for labeled mechanics and original recovery; the agent has neither Python nor
command execution authority to bypass the broker.

Original unproposed grounded cards, evidence across reviewed families and genuinely
new owner-approved weekly audited scope now affect the actual SQL task revision.
Ordinary notes/clocks do not. The prior first-family-only revision is superseded
prospectively. Pending experiments and original jobs cause the graph to yield to
the serial worker before it starts another model task. A missing original packet
or unsettled development scope waits without consuming/closing the opportunity.
A source change alone cannot repeat an unchanged failed development calculation
on the same batch observations. Coarse changed hypotheses retain their family cap.

Authenticated discovery status exposes bounded queue counts, preferred side,
original-job priority and up to eight disposition summaries; it never exposes raw
cards or private financial results. The same SQL engineering/date guards govern
enablement and runtime admission. Complete/contiguous14-date metadata must match
the stored UTC begins/ends; malformed clocks refuse cleanly. Polling uses text,
clears stale queue rows and preserves the form's original revision/source decision.

The labeled delayed-start rehearsal exercises unavailable history, denied normal
commands, exact source approval plus deliberate dashboard enablement, two S3-pro
stub submissions reserved durably before simulated I/O (one unknown charge),
denial of a third submission, original source retention, grounded external-claim
card generation and a separate experiment task, five counted stability books,
crash/pause/re-enable/original retry, insufficient development and denied unworthy
improvement, then actual database dump/restore and original report/source recovery.
Provider transport/model decisions and coverage are explicitly synthetic. It
does not establish real data/provider acceptance, profitability or live authority.
The full financial validation/calibration/shadow/release/disabled-funded lifecycle
remains a separate required goal item.

## Research operational health correction (local106)

`research_graph_health()` now reports a research-only operational monitor state
separately from `monitor_overall_state` and original `monitor_checks_failed`. Only
a versioned degraded report containing solely historical-gap and provisional-receipt
backlog warnings can satisfy the operational monitor gate. The original monitor
and dashboard stay degraded; audited period/provenance/archive gates still apply.
Missing, malformed, stale, future or current operational failures continue to deny
research. Quote-shadow admission uses this same projection. Funded monitoring
continues to require its strict original report and external protection evidence.
This fixes the prior permanent historical-warning startup deadlock without erasing
evidence or enabling research.106 is part of a future reviewed research rollout.

The post-completion audit/cache correction also changes the expected auditor
source identity. Before a future rollout enables research, re-audit retained or
exactly restored originals under that identity; keep all previous audit records.
This is source re-verification, not resetting capture dates or inventing continuity.
