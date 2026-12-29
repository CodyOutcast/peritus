# Peritus operations

Updated **28 December 2026**. Product rules and workflow are in
[framework.md](framework.md). Dated readiness and original verification:
[IMPLEMENTATION.md](IMPLEMENTATION.md). Implementation/import formats:
[CONTRACTS.md](CONTRACTS.md). Historical checkpoint recipes require current-source
review; their old pending statements do not authorize operations.

## Deployment baseline

At 13:18 Shanghai on 28 December the continuous exploration update was
approved at revision 274 and enabled through the dashboard at revision 275.
The installed source is
`d16bf6ff87360614c6a4709f07365c8e1cbccd54f815b79b6a92c1fe1619c2b8`.
The native auditor, collector and 151 migrations are unchanged. Prior
and reviewed sources, approval receipts and a verified backup are in
`/opt/peritus/recovery/exploration-20261228/`. See the
[release checks](local_work/exploration-20261228/notes.md).

After an idea closes without an experiment, inspect `result.next_idea`
on the latest completed task and `manifest.context.idea_generation.rotation`
on its successor. A previously eligible retained review can go first.
New evidence has priority. On unchanged evidence the first independent
question can start immediately. Repeated unproductive turns can show
**Research idle** while waiting 1, 2, 4, 8, 16 or 30 minutes from the
last task's finish. The planner reports `next_idea_cooldown` with its
deadline and checks automatically. A pending job, operator pause, budget
deadline or health issue keeps its ordinary priority. Check the progress
monitor and collection status before diagnosing a stalled rotation.

### Earlier planner update

At 12:18 Shanghai on 28 December the planner update was approved at revision
272 and enabled through the dashboard at revision 273. That source
`8c91f251c43982927a0fe6664da5dcb1296cb3cff37843f117829025e101aa32` retains
the original native auditor and 151 migrations. See the [release record](local_work/continuity-20261228/notes.md).
Prior and installed sources, approval receipts and the verified backup are in
`/opt/peritus/recovery/continuity-20261228/`.

If the dashboard reports **Planning stopped**, check the newest
`research_graph_task.result`, its model operations and the original tool
receipts. A rising `research_context.details.attempts` can reflect repeated
scheduler checks on the same completed task. Use `llm_request` to count
provider calls. An invention task can now hand off an unused original when
it exhausts its decisions before submitting an experiment or repeats a
refused hypothesis. Check `result.review_candidates` on the parent and
`manifest.context.retained_review` on the child. The child can run only
once and needs fresh admission. Never clear task history to trigger a retry.

### Flash 1214 and audit timing

At 14:23 Shanghai on 27 December the Flash 1214 update was approved at
revision 270 and enabled through the authenticated dashboard at revision
271. That release used research source
`994bbf6e31627825cf7b0e25608e937f8935ea6f8a36a6ce1a5b79fe3ff645d5`.
The native auditor and 151 migrations are unchanged. Exact prior and
reviewed sources, receipts and the verified backup are under
`/opt/peritus/recovery/flash1214-20261227/`. See the
[release checks](local_work/flash1214-20261227/notes.md).

The routine, research and review output limits are 4,096, 32,768 and
65,536 tokens including reasoning. DeepInfra is pinned to Flash 1214.
Official fallback requires the same release on every dispatch. Inspect
`llm_request.validation_state` and `usage.finish_reason` for truncated
outputs and `model_operation.retry_at` for a pending retry. Keep the original
operation ID, charges and route slots. A metadata mismatch excludes the
affected route until an approved release change restores compatibility.

The 28-day readiness transaction has a 60-second statement timeout.
Other audit reads retain 30 seconds. If daily evidence times out, its
single retry allows 15 seconds per daily evidence query. The normal pool
timeout remains five seconds. A failed audit still blocks research.
Check the next audit and monitor refresh before diagnosing exhaustion.

### Planner recovery

The December 27 planner release was approved at revision 268 and enabled
through the authenticated dashboard at revision 269 on source
`40e1cd993f540120096af527edee743b7ed7e1b97d87b2b6692771cd880b74c9`.
All 151 migration checksums matched. The collector and native auditor stayed
unchanged. Funded execution remains disabled with zero authorized capital.
The [release record](local_work/planner-20261227/notes.md) includes the
read-only incident replay, cutover checks and cleanup evidence. The prior
and reviewed sources, migration function, audited receipts and verified
backup are under `/opt/peritus/recovery/planner-20261227/`.

### Rolling historical validation release

The 26 December rolling historical validation release was approved at
revision 266 and enabled through the dashboard at revision 267 on source
`8a59df895d40780bb2c05be1c7cc99d1a0e711fd6b664c5ad516c7b82647df08`.
All 150 migration hashes matched. The native auditor and collector stayed
unchanged. Funded execution remains disabled. The [release checks](local_work/rolling-oos-20261226/notes.md)
include the date-by-date audit and tests of overlapping historical windows.

### Earlier maintenance release

Research resumed on 26 December at authenticated revision 265 on reviewed source
`a8eacec72045f080ebcb1a87c477a097224cf867876c7f50f8eae97bb0a5e8b7`.
There are 149 migrations. The native auditor is unchanged. Funded execution
remains disabled. The prior and reviewed bytes, approval receipts and verified
backup are under `/opt/peritus/recovery/maintenance-20261226/`.
[Review and measurements](local_work/maintenance-20261226/evidence.md).

On **Overview**, read the worker or planner state alongside the admission
badge. Clear admission allows work to proceed. The progress monitor reports
what it observed on its last check and can lag a job transition. A missing
heartbeat cannot confirm progress. The capture ring counts the last 60 settled
minutes. Historical warnings stay visible separately from current failures.
The expanded **Service health & collection evidence** panel refreshes the
full-history totals. Allow one refresh after opening it. A dash means the
counts were omitted from a lightweight poll. A database statement timeout
shows **Unavailable** for these totals. Neither state means zero. The
authenticated `/api/status` response still includes counts by default.

The monitor records its status and daily evidence in the same transaction.
After a confirmed statement timeout it retries that transaction once and
records `daily_projection_retry=statement_timeout`. The retry never sends
alerts or heartbeats again. If it fails, check `monitor_daily_summary` and
database pressure. A previous green observation cannot clear the current
failure. Keep the native identity guard and exact fallback in place.

The daily summary separates completed factor screens from portfolio replays
and revalidations. A ≥ sign marks a lower bound when the activity feed reaches
its five-event limit. On **Research**, select a calendar date for its UTC
assignment and audit coverage. Expand worker history or technical failures
for original reasons. A completed screen can still fail the study checks.

The planner records a blocked context before task creation in the existing
research progress view. A repeated size failure on unchanged inputs waits
two minutes between probes. Check the reported boundary, observed size
when available, first observation and last success. Preserve the original
receipt and fix the projection. Never clear the ledger to force a retry.
A change of source or research evidence gets an immediate fresh check.

**Planning stopped** means an unchanged task ran out of decisions, hit a
model or input limit, or stopped on repeated evidence, attempts or refusals.
Check the latest task reason, stop detail and original receipts. The watchdog
records `research_no_progress` when eligible planning stalls. An empty queue
alone is inconclusive. A new task still needs normal admission.

For `duplicate_screen_exhaustion`, inspect the occupied screen settings for
the current program, development dates and policy. Omission counts mean more
settings exist. For `original_technical_attempts_exhausted`, check the
original job and its recorded failures. Never reopen an exhausted job.
A sealed program can review one eligible older draft from the parent's
original list. The review reads the full draft and current memory first,
then allows at most seven model decisions. It cannot start a second review.
For `preparation_storage_unavailable`, check disk space and the filesystem
quota. A storage error before attempt binding leaves the attempt count intact.

If all 24 recent drafts already reached proposal, the planner checks up to
12 older unused records for the same idea and offers up to three pointers.
A failed invention consumes its first decision. The planner can retrieve
an original draft and use its remaining decisions to evaluate it. The
original note, current retrieval receipt, novelty checks and experiment
limits still apply. Never reset a trial to unstick planning.

For a slow job, compare phase timings by job and attempt across worker
invocations. Wait time before an invocation is separate. Peak memory
counters are process-lifetime high-water marks. A terminated process can
lack a final measurement. The original assignment, staged checksums, worker
fence and sealed output determine recovery.

If the watchdog says a fresh worker heartbeat is unavailable, the current
worker previously reported this job but that observation is now stale. The
watchdog keeps the same eight-minute stall deadline if the worker exits.
An older invocation cannot prove progress on a new one.

Operations splits overdue verification into retained receipts, missing
signatures, exhausted requests and fetchable work. The separate fetch alert
covers only live overdue work. Look at the oldest age and the verifier's
status before investigating a stalled queue. Preserve prior attempts and
all unknown marks. Historical gaps and the aggregate backlog remain visible.

### Earlier deployments

Revision 263 used `cbf2f773c48acbcb7502116584a0be83713f5f1e7d9a40cbe6b717edda1235fa`
and 147 migrations. Its [review](local_work/robustness-20261226/steps.md)
and `/opt/peritus/recovery/robustness-20261226/` retain the earlier evidence.

Research was authenticated at revision 248 on reviewed source
`277833b69ad9d81697c75ecab14bc0e0d72c78ef9a49f552f5a2a36895b7d3f1`.
The 19:46–19:48 resource-efficiency rollout optimizes fresh backup delivery:
one original local checksum, unchanged full encrypted remote dump and manifest
readback, no local verified receipt before both remote objects verify.
Backup userland has idle I/O priority; PostgreSQL's server still has its
normal priority. Actual verified backup 607,147,567B completed in 117.326s
without a collector restart (previously 125.900s and two restarts); sampled
physical reads fell about 29%. Heavy host I/O pressure remains observable.
Do not weaken deadlines/caps or force extra backups as benchmarks.
Original restore compatibility, 138 migrations and native auditor unchanged.
Fresh backup/rollback: `/opt/peritus/recovery/resource-efficiency-20261211/`.
[Resource efficiency evidence](local_work/resource-efficiency-20261211/audit.md).

The preceding maintenance rollout was enabled at revision 245 on reviewed source
`3876d76a97787b44ba774c1f4e694764a7fd425d6c2b69284d60c68b8c1a1635`.
The 18:14 maintenance rollout did not change the scientific frontier or native
auditor. Exact source and current-source input identities remain mandatory.
A completed task on the identical substantive revision and reviewed planning
contract now blocks new paid planning caused only by a maintenance approval.
When deliberately changing scientific planning semantics in reviewed code, bump
`PLANNING_CONTRACT_VERSION`; reviewed research JSON changes are fingerprinted
automatically. A fresh evidence frontier or an engineering-failed prior task
still takes its normal admission path. No configuration/attempt reset.
Market and research cache eviction require exact verified archive keys;
legacy noncanonical references remain protected, never rewritten to create proof.
Fresh backup and rollback: `/opt/peritus/recovery/architecture-review-20261211/`.
[Architecture review](local_work/architecture-review-20261211/audit.md).

The preceding final V2 rollout was enabled at revision 242 on source
`6970cc51736f8c0e0ff9b33e5f76778b40a8d3685eb02cbedca207cf88c39588`.
All 138 applied migration hashes and the original native auditor are preserved.
Migration 136 guards and caches exact native round identities transactionally;
migration 137 removes the daily monitor's redundant identity computation;
migration 138 supplies exact partial access paths for invalid archive proofs.
The shared projection falls back to the original exact calculation on dirty or
unguarded state. The verified post-result remote backup, exact prior source and
rollout receipts are retained under
`/opt/peritus/recovery/alpha-discovery-final-gates-20261211/`. See
[11 December verification](IMPLEMENTATION.md#alpha-discovery-v2--11-december-continuation).
The live dashboard remains authoritative for readiness and current counters.
The final ordinary task exhausted its own valid decision allowance with
recorded evidence/attempt blockers, then the planner and worker waited on
unchanged processed evidence/no worthwhile admissible opportunity. Do not
force a trial just to benchmark the worker. Unsupported V2 edge results
require original citation and a substantive new-information contrast for a
nearby calculation; exact result reuse remains valid. The host I/O
limitation is retained in the audit; settled completeness is not a claim
of uninterrupted collector or large-packet execution.

The preceding 8 December baseline was enabled at revision 212 on source
`281a313735f90e0348f820a62e1006b66dc21658e4fd0d4cd5c6fda705806934`.
First-time packet builds let native audits refresh while the serial research
lock continues to fence eviction. The exact prior source bytes and verified
backup are retained in `/opt/peritus/recovery/storage-20261208/`. Migration 133
adds a partial index for the collector's existing retry query.

On 8 December, migration132 restored the serial evaluator's ability to open
eligible-day programs. The grant covers only the date-window validator used by
the `research_program` CHECK constraint and is included in `deploy/permissions.sql`.
Production retained the original ACL, permissions file and verified backup
manifest in `/opt/peritus/recovery/eligible-program-grant-20261208/`.

The preceding research source was
`d71327a8831899c2dabb8f00481837785b38e1747c55c5b84037dc487bc3a80c`,
approved at revision 208 and enabled at 209 on 3 December. A planner can stage
one following proposal while the current development job verifies frozen data
or runs isolated replay. The worker remains serial and supervises against the
original readiness blockers. The invention brief carries exact unavailable
replay settings, and exhausted attempts remain closed. Migration131 adds
planner lease recognition while preserving original ownership.
[Throughput audit and rollback](local_work/research-throughput-20261203/handoff.json).

The preceding research source was
`2b5c01f65a0e3e9676886b275c3be4d1fd4e8b8b8a9bab765a293b5416330cfc`,
approved at revision 205 and enabled at revision 206 on 3 December. The planner
can consider up to three original alternatives after an early limitation inside
the same eight-decision task. The worker uses its independent timer. The
Research page formats recorded drawdown through the same decimal reader as the
account dashboard. The rollout verified 127 focused checks and an isolated
restore with 18 matching schema and research tables.
[Verification and rollback](local_work/continuity-audit-20261203/handoff.json).

The preceding research source was
`245b6c63f65b565d2a65bb9928c282924e6edc18f5c38123d8fabd6cb44cd9d2`,
approved at revision 202 and authenticated at revision 203 on 2 December.
The sealed-publication path allows native audits during checksum verification
and staging. Its research lock still protects the original evidence. The
reviewed recovery entry binds the exact downside-resilience report to its
original catalog, source, configuration and native auditor.
[Verification and rollback](local_work/research-publish-audit-20261202/handoff.json).

The preceding 2 December research source was
`88d1609fbbfc9f6a636a835396411a3ee1b6e92b4e50b541c9bf00f53b87fe35`,
approved at revision 197 and authenticated at revision 198 on 2 December.
The worker also allows native audits during verification of its own frozen
input on recovery. The independent ownership probe uses the existing
five-second server deadline. The worker still requires positive lock ownership
and fresh admission evidence before continuing.
[Verification and rollback](local_work/research-resume-audit-20261202/handoff.json).

The preceding 2 December research source was
`3b34abb5be94bb41aad2dcfb8978721709d55ad1feaa2c5f8fe0b9554d63a18f`,
approved at revision 194 and authenticated at revision 195 on 2 December.
If a new draft's first memory search finds no idea, the receipt includes the
task's original registered baseline with an explicit retrieval label. The same
broker membership and evidence checks still apply before admitting experiments.
[Verification and rollback](local_work/research-draft-memory-20261202/handoff.json).

The preceding 2 December research source was
`9cd6a7d8c9dec547555a1775acb556de18b598b265654a7e668955e05c13404b`,
approved at revision 191 and enabled through the authenticated control at
revision 192 on 2 December. Under prompt pressure the graph keeps the full draft,
card, typed receipts, lessons and calculation inventory. It projects optional
sample profiles to their input lists and the original profile hash.
[Verification and rollback](local_work/research-prompt-fallback-20261202/handoff.json).

The preceding 2 December research source was
`764e26b2bdae14155565bd259e553935d7d139e60ab171dccb1aa152cd4109`,
approved at revision 188 and enabled through the authenticated control at
revision 189 on 2 December. When a grounded alternate and an earlier reused
calculation fill a decision prompt, the graph shortens the repeated planning
instructions while keeping the full card, prior result and trial inventory.
[Verification and rollback](local_work/research-grounded-prompt-20261202/handoff.json).

The preceding 2 December research source was
`d34b8f96f4597ab69011ad81511dbc79f5db1e4e1b5d9193fb85241ca0048076`,
approved at revision 185 and enabled through the authenticated control at
revision 186 on 2 December. The serial worker releases the native-audit lock
while it verifies and stages a compatible frozen job packet. Its research lock
continues to prevent cache eviction, and the native-audit lock is reacquired
before sealing output. Original packet hashes and research admission checks
still apply. [Verification and rollback](local_work/research-packet-audit-20261202/handoff.json).

The preceding 2 December research source was
`0511ce26102c5719a6a92164f0ce2200a6dc6f0e55beba9ba8278ccf8ebf7b6b`,
approved at revision 182 and enabled through the authenticated control at
revision 183 on 2 December. When the first invention call exhausts its existing
provider routes, the graph can continue in the same task with retained untested
drafts. The failed call consumes the first of eight decisions. Grounding requires
the exact original draft and current-task memory, followed by normal serial
admission. The original model operation and all usage remain in the journal.
[Verification and rollback](local_work/research-invention-recovery-20261202/handoff.json).

The preceding 30 November research source was
`6d071ca4dc3e54796e1bf7096784d527f641c92c134488d6b8b62d3bf4692cd9`,
approved at revision 179 and enabled through the authenticated control at
revision 180 on 30 November. When a proposal explicitly selects an older draft
just retrieved by the task, the graph copies the original mechanism,
prediction and falsifier into the grounding request. The model supplies the
evidence and its interpretation. The broker verifies the note, current-task read,
source and evidence references, horizon and required inputs as before.
[Verification and rollback](local_work/research-grounding-bind-20261130/handoff.json).

The preceding 30 November research source was
`fff56d565fbf987c8d23ac23b1768fffc7f04e101842a7d8ba14d4347e29d19a`,
approved at revision 176 and enabled through the authenticated control at
revision 177 on 30 November. After reusing an exact backtest, the planner keeps
up to three original alternate draft IDs and carries a retrieved draft through
grounding to the experiment proposal. The original evidence and admission gates
still govern reuse and new trials.
[Verification and rollback](local_work/research-draft-continuation-20261130/handoff.json).

The preceding 30 November research source was
`c3aa03d3785b3a0192836f2705917b065e5ab5e56deb03dc1e364c83a7cbb22d`,
approved at revision 173 and enabled through the authenticated control at
revision 174 on 30 November. When a related hypothesis card and an independent
selected draft both need space, the planner shortens its instructions and
retains both full originals. The saved failed decision now fits at 22,712 bytes
within the 24,000-byte limit. The repair changes only the graph source file.
[Verification and rollback](local_work/research-post-card-20261130/handoff.json).

The preceding 29 November research-loop source was
`45d9d69e29753abe1c8d7d2af4dfb11cf3dd4e382319641e1038eebe6fdc9c72`,
approved at revision 170 and authenticated enablement 171. The two-file repair
stores invention memory receipts as typed memberships, like subsequent reads.
Older full-index receipts use the existing bounded projection with their original
hash. Fresh reads and original draft/report evidence stay in permanent records;
an index excerpt never substitutes for a full card or development report.
The exact stalled checkpoint fits the unchanged 24,000-byte prompt bound and
132 final affected checks pass. Growing tool context narrows optional older
comparison metadata to typed IDs/checksums before its unchanged envelope fills;
the complete current science, costs, creative inputs and jobs stay intact.
All 129 migrations, the native auditor, financial
and provider/compute/decision gates are unchanged. Collection was not restarted.
[Evidence, source snapshot and rollback](local_work/innovation-review-20261129/handoff.json).

The earlier 29 November risk-review maintenance source was
`b4396ce4d8d0e79a461362a22133d969fee6dc47c0ecad03a326a8370f842ecc`,
approved at revision 164 and authenticated enablement 165. The native auditor
and all 128 previous migrations are unchanged; additive migration129 compares
the original immutable assignment fields directly instead of copying the whole
catalog into row JSON. Its source/interval/file/write-once guards are preserved.
The scoped repair streams packet JSON
without changing canonical bytes, shares the existing audit/cache lock during
bulk input verification and publication, and releases it for isolated numerical
compute. A busy audit waits before an attempt; completed output waits for
publication without another calculation. Existing freshness, resource and attempt
limits still apply. Do not run heavy restore/regression work alongside live
research. The [review receipts](local_work/risk-review-20261129/) retain 522
distinct passing checks, a fresh off-host verified and actually restored backup,
source approval and exact rollback bytes. Trading remains disabled at zero capital.

Original rejection evidence and a concrete correction path now survive bounded
planning. A refreshed retrieval receipt or reworded question does not create a
different experiment. Recorded costs retain their original account units; absent
costs remain unknown. Manual and queued fourteen-day native development share
the same source-bound quality receipt for exact result reuse.

Monitor heartbeats are aged at observation time after aggregate/service reads.
A separate current database-clock probe retains its local observation bounds;
skew plus measurement uncertainty must remain within the original five seconds.
A stale heartbeat, genuine skew, slow/ambiguous probe or failed daily projection
still blocks research. Do not widen these limits to conceal load or latency.
For a finite operator batch running faster than the ordinary two-minute worker
timer, wait for the independent audit to refresh after the previous publication
before starting the next bulk preparation. The retained finite driver does this
with bounded read-only waits; it installs no new timer or monitor. Back-to-back
publication/preparation can otherwise deny the audit its turn until freshness
correctly preempts a calculation.

The following paragraphs retain the earlier 29 November maintenance evidence.
That source was
`4347bf1c325290229dd583e693292dd11ab748b82383d034970019579bdeee99`,
approved at revision 152 and authenticated enablement 153. All 128 migrations and
the native auditor are unchanged. The [handoff](local_work/smoothness-20261129/handoff.json)
retains 234 distinct checks, the actual fresh restore, exact rollback and live
diagnostics. Collection was not restarted. Trading remains disabled at zero capital.

The 28–29 November backup failures occurred before pg_dump: systemd could not
bind the absent `/tmp/peritus-test.lock`. `/etc/tmpfiles.d/peritus-test-lock.conf`
now creates that ubuntu-owned lock at boot and exempts it from age cleanup.
Keep the shared inode; never unlink/recreate a lock while a holder may exist.
The repaired normal backup service completed and its off-host verified dump
passed isolated restore with 16 permanent research/evidence tables matching.
Restore guards now explicitly use UTC, since frozen JSON intervals must compare
in their canonical timezone even when peritus_test defaults to Shanghai time.

Research diagnostics separate exact operational failures from the retained
historical/background warnings. The expandable 28-day quality table uses the
existing SQL quality gate and unioned closed discovery intervals; missing/stale
diagnostics remain unavailable. Receipt fetching, retained review, exhausted
attempts and an observed quota pause are distinct. A quiet compute queue does
not prove that a planning task has finished. Original simulated losses, SQN,
drawdown and active trade days remain visible alongside evidence limitations.

The following paragraphs retain the dated 26 November baseline.

All **128 additive migrations** are deployed. The 26 November eligible-day
correction uses source
`bdb04ced56a21204d54d32c2eb15343baf761d16b090f9bcd8f68089a4f783d1`,
approved at revision148 and authenticated enablement149. Its
[handoff](local_work/eligible-day-program-20261126/handoff.json) records 386 distinct
checks, verified backup/restore, exact rollback bytes and live status. The prior
[quality alignment](local_work/historical-quality-20261126/handoff.json) and
[careful audit](local_work/careful-audit-20261126/handoff.json) remain dated evidence.
The collector remained running throughout installation. Current research and
collection checks are in the live dashboard; retained historical warnings are
not deleted to make that dashboard appear healthy.

The audit fixed rejection of exact replay-packet reuse after non-decoding receipt
projection changes, recovery of an assigned catalog before DB registration,
delayed reporting/retirement of a failed OOS day, successor reservation of already
consumed future dates, and the missing job heartbeat during long verification and
compute. Original native readers, sources, inputs, trials and attempt caps remain.
The original new-program backtest completed at **26 November 10:25 Shanghai** with
`insufficient_evidence`, using **attempt 1**. Its complete output survived an
integrity-query timeout during concurrent regression testing and was verified and
published without recomputation or another attempt. Keep heavy verification
separate from live compute; unavailable integrity correctly preempts research.

The fourteen development days contain **55 original discovery gap records**.
Under the operator's 26 November quality alignment, new fourteen-day development
and seven-day historical OOS packets use the same audited daily standard: 1,440
native snapshot minutes, verified archives and at most 864 seconds of closed
global discovery outages per UTC day. Gap count alone does not reject a new test.
The source-bound `historical_native_eligible_days_v2` receipt (with the original
v1 reader retained) supplements original strict
native flags; it never rewrites an old test or fills missing observations. Old
queued jobs finish under their original frozen source and rules. Financial gates
and the three future live shadow days remain required; no qualification date is
confirmed merely because OOS data is ready.

The earlier migration127 makes the database's candidate-freeze guard consume the same new
quality receipt, closing the last conflicting zero-gap check. The original
native auditor is unchanged. **333 distinct checks** passed, and an actual
verified-backup restore rehearsed 126→127 without changing original evidence.
The completed restore clone and this task's synthetic test scratch were then
disposed of, retaining verification receipts and the backup. This cleared the
queued job's disk wait without changing reserves or scheduled retention. At the
11:27 Shanghai check the original queued job was running on attempt 1; collection
continued without a collector restart. Live status remains the dashboard's job.

New sealed programs run continuous exploration within existing spending, provider,
CPU, memory and queue limits. Ten configurations bound each complete experiment;
the historical rounds retain their original ten-slot caps and every counted trial.
A program protects the test period before any development read, optimizes
only on fourteen historical development days, freezes one unchanged winner for
the seven-day historical test, then hands a passing winner to three future live
quote-shadow days. There is no post-OOS optimization stage or funded activation.

Selection counts backward through the last 28 completed UTC days. Select the
latest seven eligible test dates with 14 earlier development days. Closed
historical tests may overlap. The dashboard marks dates from previously
published tests. Overlapping observations provide less independent evidence.
Development disclosures, live shadow periods, legacy disclosures and outstanding
commitments stay excluded. Collection fills missing test days while development
continues. The worker seals the seven dates once. Outcomes cannot replace them.

With seven dates ready and a passing candidate, the scheduled worker can run
the historical test that day. Inspect the actual evaluation release before
claiming a result. The scheduler does not repeat an identical closed split
on the next tick. It checks automatically for a changed audited window.

Read the live dashboard for the program's exact development/OOS intervals,
eligible test day count and current blockers. These change as collection and
auditing progress; a conditional earliest close is not a promised qualification
date. The original 26 November selection and day counts remain in
[the dated rollout evidence](local_work/eligible-day-program-20261126/handoff.json)
and [IMPLEMENTATION.md](IMPLEMENTATION.md).

Versioned exact intervals prevent features, labels or open simulated inventory
crossing skipped dates. Entry buffers apply before every interval end. Retained
inventory at a gap yields insufficient evidence without inventing a sale or
repeated technical retries. Original v1 programs/results keep their original
continuous calendar; legacy segmented exploratory records remain exploratory.
No trial reset, larger budget, provider probe or funded activation is authorized.

Safe reconnect diagnostics record failure category and HTTP status when available,
without exposing keys/URLs. Bounded exponential backoff/jitter and provider
Retry-After handling prevent retry storms. Retry waits retain minute heartbeats;
snapshots and reconciliation run independently. Missing observations still count
as gaps. Historical unknown errors are not retrospectively attributed to the API
or the host. No new platform, provider quota or outbound receiver is required.

The final context repair removes duplicate projections and repeated JSON field
names inside existing 32 KiB admission/24 KB prompt bounds. Original receipts,
all counted calculations, creative inputs, costs and evidence remain retrievable.
Verified immutable packet sharing uses its actual additional disk requirement;
all original hashes, ownership and the 10 GiB reserve floor remain checked.
Live research is source-bound; only the authenticated reviewed control may resume
it. An unfinished checkpoint/job requires its original source: do not replace its
bytes or reset its attempts to force an upgrade.

## Historical deployments

The preceding dashboard source was
`ab1f3029884ac82990b12945cd557e3d26c042ee3b8f417ef1c64fab7b9ec81a`,
approved at revision 122 and enabled at 123, with 120 migrations.
The 25 November dashboard clarity repair adds read-only progress projections and
explicit registered/displayed counts. It changes no research admission, trials,
provider quotas, collection or financial gates. Missing/stale data or worker
checks produce unavailable status; a continuation forecast is conditional, never
a promise or authority. All 107 distinct checks, fresh actual backup restore and
six live desktop/mobile browser cases passed. [Evidence and rollback](local_work/research-clarity-20261125/handoff.json).
The latest scoped maintenance projects original book-level financial and sample
facts into compact lessons without changing immutable digests or verdicts. Nearby
failed/insufficient follow-ups must bind a relevant retrieved development_run_id
in the original grounded card and supply an incremental_prediction of at least
60 characters explaining the unresolved contrast/limitation and new information.
This records a rationale; it does not prove scientific merit or grant financial
acceptance. The trusted serial admission rechecks newly published originals before
any reservation. Exact calculation reuse and all original scope/attempt gates
remain. read_research_memory with query equal to a run UUID retrieves that exact
public original and its related idea, even after newer reports fill the recent menu.
Independent invention still receives neutral inputs/traits without prior recipes
or performance. No extra inference calls, previews, quotas, trial resets, migrations
or production grants were added. All 293 distinct final checks and an actual
fresh verified-backup restore passed. [Current evidence and rollback](local_work/research-slot-efficiency-20261124/handoff.json).

The preceding 24 November rollout implements the operator's audited-day replacement request:
select the latest 14 eligible completed UTC days within the existing 28-day audit
horizon, keeping each excluded date/reason and the exact separate intervals.
All 1,440 snapshot minutes/day, original native audits, verified archives, one
capture policy and at least 99% discovery connection coverage per selected day
remain required. Never select dates by strategy performance or fill missing states.

Frozen batch/round records bind the actual intervals; history and feature clocks
are never compressed. Pending outcomes or unresolved inventory at an excluded
boundary refuse the replay. Segmented development is exploratory only and cannot
advance to validation/calibration/shadow or funded use. The ordinary continuous
qualification path and financial gates remain. A next round must advance its first
date by seven days and contain at least seven genuinely new good days after the
previous round's true end; ten shared counted configurations and original family
limits remain. Recovery does not rewrite a frozen selection or reset a trial.

All 321 distinct checks and an actual fresh verified-backup restore passed. All
original evidence/learning, original migration bytes and the native auditor were
preserved; the collector process was retained. [Audited-day rollout evidence and rollback](local_work/good-day-research-20261123/handoff.json).
The preceding retained-receipt/reconnect maintenance remains deployed, with its
original eight-transaction poll limit and provider allowances. Its historical
[handoff](local_work/collection-smoothness-20261123/handoff.json) retains the 313-check
verification and original rollback. Collection defaults remain unchanged.

Independent invention sees all reviewed calculation types, complete costs
and canonical input names. The historical primary thesis is absent from creation.
Finite rank blends support two or three causal ranks with bounded integer weights.
No generated formulas, fitting, extra filters or matching claims are admitted.
A reused proposal never queues another copy. A creative task with remaining
capacity/decisions may retrieve a retained alternate draft, ground it unchanged
and propose a distinct experiment inside the same eight-decision allowance.
Exact repeated calculations stop before another tool call. Zero or unknown
capacity still waits. Continuous programs can move to a new research
question after the previous one closes. The planner
retains up to ten recent jobs with complete requested rank configurations.
If the admission manifest grows, repeated field names become a lossless table;
all original records and the full context receipt remain. The final 120 checks
and actual next-cycle receipt are recorded in the handoff.


Verified compatible packets can be reused while raw originals remain local,
including complete immutable preparation left by exhausted engineering jobs.
Exact catalog, scope, proof, native dependency and input checksums remain required;
partial/corrupt caches use native auditing. This never resets an old trial/attempt.
Immutable packet sharing recovered about 11.27 GiB while preserving every path
and byte. Headroom waits do not consume attempts; reserve floors remain unchanged.
Migrations 118–119 bound daily reporting I/O and retain exactly the original facts.
The context tool also bounds optional background before its unchanged 48 KB
envelope, preserving full plans, creative inputs, costs and operational jobs.

The baseline was three completed jobs in eight days and zero qualified strategies.
The old round remains 10/10; genuinely newer data admitted the Nov6–19 round.
The cap remains ten configurations and needs at least seven days of data advance,
a sustained ceiling near 10/7 configurations/day before comparator costs.

Source checks, verified backup/actual locked restore, original evidence/learning
invariance, exact rollback and production receipts are recorded in
[the current research continuation handoff](local_work/research-continuation-20261121/HANDOFF.md).
The first new job exhausted both engineering attempts on discovery interruption
and a monitor query timeout; no scientific result was produced or attempt reset.
The original failed job and its valid prepared data are retained. Known current
out-of-window discovery outages/recovery have a scoped research availability
classification; all other live capture, resource and data failures remain blocking.
Seven distinct live tests completed on 20 November in 8.18–10.88 minutes. The evening
repair removed an accumulated-result prompt overflow; the newly observed test
completed on attempt 1 in 8.34 minutes and the next task started automatically.
All results remain insufficient evidence and qualification is zero. The 20 November
round snapshot was 8/10. A new 21 November job published in6m05s and the next
cycle received its lesson and admitted another distinct job on attempt1. The
current round is10/10 committed; further experiments require an eligible new
round and actual seven-day data advance. Scoped research
health is healthy; original raw discovery/verification warnings remain visible.
The requested cleanup removed 51 disposable directories (2.60 GiB), preserving
reports, original research evidence, rollback, backups and the Node24 runtime.
The scheduled seven-day successful-receipt retention rule is unchanged.
The full-window paired benchmark reduced replay from 229.816 to 191.493 seconds
(16.68%), preserving all three output files byte for byte under the original
single-CPU/768 MiB limits. Per-frame signal references and a numeric-safe buffered
reader reduce CPU work; each input validation reuses its own full hashes, and
verified reuse avoids the unnecessary raw-path inventory. Independent evidence
boundaries still perform full checks. The benchmark excludes job preparation and
publication, so 191.493 seconds is a replay-only timing. The first distinct live
job under revision104 published on attempt1 in365.220seconds (6m05s), including
129.076seconds preparation and236.145seconds compute/publication. Its append-only
learning digest is published, with insufficient evidence and no qualification.
This is a different configuration from the older jobs, rather than a controlled
latency comparison. All 199
distinct relevant checks and a fresh verified-backup restore passed.
Trading remains disabled, authorized capital zero and defaults collection-only.

Production serves **https://43.156.23.137** from `/opt/peritus/app`, separately from
this checkout `/home/ubuntu/peritus`; its database is `peritus`. Use fresh checks
for present health. The broad installer carries unrelated funded preparation and
is not a scoped collection/research repair procedure.

| Component | Expected state |
| --- | --- |
| Collector, dashboard, HTTPS proxy | Running, enabled on boot |
| Archive, backup, monitor, integrity, maintenance timers | Enabled; successful oneshots normally return inactive |
| Optional baseline factor-screen timer | Disabled |
| Research scheduler/job timers and model/tool brokers | Supervised after deliberate enablement; each admission still needs fresh source/data/health/resources/budget evidence |
| Signer, executor, funded dashboard delegate | Unprovisioned/off |
| Control | Reviewed source and research revision shown above; execution disabled, authorized capital 0 |

A service success is not data acceptance. Historical discovery gaps and unproved
receipts remain visible even when current collection works. Missing/stale checks
mean unavailable. Same-host dashboard loss provides no independent outage alert.

When the Research page has no queued work, compare the planner and serial-worker
journals. An unchanged-backlog wait includes the last planner task's completion
reason and time. `no_worthwhile_admissible_opportunity` from the worker means its
queue check found no admissible work. A task refused for a missing nearby citation
retrieves the named original report through the local broker when enough decisions
remain to correct the card and propose its test. Its conclusion retains the
original run identity and whether retrieval succeeded. Compare these receipts
before diagnosing a hung unit or repeating a rejected request.

```sh
journalctl -u peritus-research -u peritus-research-job --since '2 hours ago' -o short-iso
```

### Broker source freshness

`peritus-research.service` runs `deploy/research-brokers-current.py` before its
normal graph turn. It reads only installed source/config mtimes and fixed systemd
properties. Both inference and tool brokers must be active and newer than those
inputs; missing, invalid or future evidence refuses the turn before provider I/O.
Restart both reviewed brokers after source/config deployment, verify this precheck
as `peritus_agent`, then resume the normal schedule. Original source approval,
authenticated enablement, trial and data gates still apply. No paid request is an
engineering preflight.

Systemd's Unix timestamp projection can omit fractional seconds. Start reviewed
brokers in a later whole second than the final installed source/config write;
the conservative precheck correctly refuses an ambiguous same-second start.

The 18 November stuck task retained a completed decision from a stale inference
schema. Its exact original payload validated unchanged under the reviewed current
schema. An audited operator delivery appended a checkpoint at the original
proposal node; ordinary scope/card/tool checks then ran. Original result, request,
contract provenance and charges were preserved, with no repeat provider request.
The dated, exact-hash recovery is retained in
`local_work/loop-completion-cleanup-20261118/` and the corresponding
`/opt/peritus/recovery/` directory. It is not a generic bypass or a reusable model
contract migration. Permanent decision/checkpoint evidence remains available.

## Daily inspection

Alpha Discovery V2 separates latest completion of an independent cost-aware edge
screen from the last portfolio backtest. Inspect the original screen's candidate
and fixed-reference results in Research. A screen's hypothetical opportunity
return is **not** account P&L or SQN. An absent/unsupported executable outcome,
abstention, rejected prediction or technical interruption has its own diagnostic
meaning. A gross-only or insufficient result must not advance. The approved
pilot was a bounded four-screen comparison on the current sealed development
scope; all original attempts exhausted technically, with no comparison result.
Do not reset these attempts or infer negative results from their technical
failures. The separate 11 December activity screen published an unsupported
result, so no study follows it. Future distinct admissible questions use the
same counted serial lifecycle and complete experiment caps; only one unchanged
supported study may follow a positive matching original screen.
Collection and all independent monitors continue; no wallet authorization is
implied by a positive screen or a completed job.

Open Overview daily. Check current minute capture/latest success, today/yesterday
Shanghai coverage, free disk/RAM/CPU, archive/backup/native integrity, prioritized
incidents and next action. Expand technical evidence for original gaps, retries,
quota resets, resource sample coverage and persisted full-day observations.
`observed` does not mean accepted. Research acceptance uses UTC days, separately
from Shanghai daily summaries.

Research shows actual source-bound readiness, chronological stages, shared
allowances, frozen configurations and original reports. Account (`/performance`)
shows at most 240 original risk observations and 25 recent intents; gaps remain
unavailable and historical/shadow simulations stay separate. Recorded charts are
neither complete account history nor current executable wallet value. Reads do
not replay ledgers, call models or change authority.

Owner mutations require current source/revision, exact-request review and retained
receipts. An uncertain account command keeps its original identity through same-tab
reload. Inspect that receipt before a new approval; do not manufacture a retry ID.

Useful fixed read-only checks, without reading credentials:

```sh
systemctl list-units 'peritus*' --all --no-pager
systemctl list-timers 'peritus*' --all --no-pager
systemctl --failed --no-pager
curl --fail --max-time 10 http://127.0.0.1:8000/healthz
sudo -u postgres psql -X -d peritus -c "SELECT research_running,execution_mode,authorized_capital FROM control"
sudo -u postgres psql -X -d peritus -c "SELECT name,state,summary,updated_at FROM service_status ORDER BY name"
sudo -u postgres psql -X -d peritus -c "SELECT collection_health()"
sudo -u postgres psql -X -d peritus -c "SELECT code,severity,summary,action FROM issue WHERE resolved_at IS NULL ORDER BY code"
df -h /
free -m
```

Never print `.env`, `/etc/peritus/*.env`, authenticated provider URLs or wallet
material. A stopped oneshot with `Result=success` is normal. Optional webhook/
heartbeat destinations are not collection prerequisites; funded protection has
separate requirements.

`chain_verifier.details` separates `fetch_queue`, `retained_unverified`,
`exhausted_without_receipt` and `missing_feed_signature`; the original total and
warnings remain. A zero fetch queue does not accept retained failed receipts.
`discovery_reconciliation.details.receipt_reuse` records reused/fetched counts
and optional-cache refusals. Reads use the existing cache fence, exact registered
hashes, signature/provenance checks and a two-MiB aggregate decoded-byte bound.
Missing, pruned, corrupt or oversized originals use the existing bounded RPC
path; no hydration or attempt reset is implied. `collector.details` records safe
failure types, consecutive failures, disconnect time and bounded retry delay.

At the earlier 25 November clarity handoff, the legacy round remained 10/10. The following forecast was superseded by the protected-program workflow above. The dashboard's
latest fourteen audited days are 9–19, 21–22 and 24 November UTC. The 20 and
23 November discovery losses exceed the daily one-percent allowance and remain
excluded. Three genuinely new good days are available after the old 6–19 November
round; four more are required. If 25–28 November pass all original checks, the
next round can become eligible after 29 November 00:00 UTC (08:00 Shanghai),
subject to settled evidence, archives, source, scope and all admission gates.
The enabled scheduler checks automatically and waits quietly until justified work
is admissible. This is exploratory eligibility, not strategy qualification.
Overview and Research explain the wait; Research also shows last completion,
current-round job outcomes and excluded-date reasons. The library counts all
registered configurations separately from its bounded twenty-row recent view;
its filters/search apply only to those displayed configurations.

The policy is in `config/research/good_day_policy.json`; the original rolling
and fixed exception readers remain. The dashboard shows excluded dates and labels
segmented data exploratory. Historical raw discovery/receipt warnings stay visible.
Source-only maintenance continues to wait on already processed exhausted facts.
A rollback to pre-change source preserves migration120 and needs renewed source
approval plus authenticated enablement. Its checked rollback script refuses if a
segmented batch has since been committed; use reviewed forward recovery then.

## Collection recovery and storage

Scoped approved collection/dashboard repairs require a verified backup and exact
rollback bytes before changes. Preserve capture and concurrent work, applied
migrations, original receipts/results and restore compatibility. Avoid restarting
a healthy collector for a source-only dashboard/monitor repair.

An unverified finalized receipt retains its original artifact and decoder identity.
Review exact bytes after a demonstrated decoder repair; do not refetch the same
unsupported receipt, reset exhausted attempts or clear gaps. Actual/uncertain
provider submissions count; local quota refusals do not consume receipt attempts.
Current-state RPC cannot reconstruct missed historical account states. Fresh
budget waits may be warnings; missing/stale/unknown pauses remain critical.

Archive and cache eviction run independently of research. The operations policy
in `deploy/cleanup.toml` targets 30 local market-data days when capacity permits;
completed research bulk retention remains 28 days. There is a protected **eight-day minimum** under pressure and **10 GiB
free-disk floor**. Only verified remote copies can be evicted with both reader
fences. Open, corrupt, unarchived, unfinished or recently hydrated evidence stays
pinned. Permanent records and COS evidence have no TTL.

Archive verification checks the remote object's bytes. To investigate public
exposure, inspect bucket ACLs and policy, then try anonymous listing and metadata
requests for known archived objects from each evidence class. An anonymous
denial describes current access. An audit of past access needs retained access
logs or other historical evidence.

The archive service uses a 42 GiB market cache target from `deploy/cleanup.toml`
on this host. The operator's desired free space is 20–40 GB. The target
leaves space for PostgreSQL, backups and backtests at the measured workload.
It cannot guarantee a particular free-space reading. For each research
window, inventory original local/restorable artifacts and budget frozen copies,
compression/output/scratch plus ongoing capture reserve. The recorded fifteen-day
original set was about 35.5 GB. Old 49-GiB-host projections are historical, not
current capacity acceptance. Use fresh samples; do not lower floors or purchase
capacity implicitly.

### Automatic cleanup

The scoped cleanup entry point is `/opt/peritus/app/deploy/cleanup.py`, run with
the installed `.venv/bin/python -B`. Its normal commands default to preview;
`--apply` is explicit. Archive, backup, maintenance and monitor units invoke it
with their existing identities. `peritus-scratch-cleanup.timer` runs daily at
11:40 Asia/Shanghai as ubuntu under the shared test lock. No model/search
requests, source approval, research enablement or funded activation are involved.

- Market target: 30 days subject to the 42 GiB deployed cache target,
  eight-day protected minimum, reader locks and disk reserve. A target is not a
  capacity guarantee. Verified COS originals and permanent records have no TTL.
- The archive timer runs roughly every minute. Its market retention check
  processes at most 1,000 files per hour. Under pressure it gradually evicts
  eligible local copies beginning with the oldest. Changing the timer alone
  does not accelerate this check.
- The daily evaluator maintenance service also retires duplicate job upload
  files in `job-archive/objects`. It requires a file older than a day, exact
  verified COS receipts for every job reference, terminal jobs, and matching
  checksums for the upload copy and a retained original. It excludes shared
  private export and shadow objects. It checks receipts and file identities
  again under the upload lock. It stops starting new files after 45 seconds.
  The ordinary 28-day research retention rule for original packets is unchanged.
  Inspect `upload_files_removed` and `upload_bytes_reclaimed` in the
  `cleanup_research` status. A missing transport copy can be normal after
  a verified upload or deduplication.
- Local dumps: keep at least seven recent successful copies, seven available
  daily recovery points and the latest restore-tested dump. At most eight older dumps per run can be
  removed only after local checksum and complete COS dump/manifest readback.
  Missing/corrupt tested recovery evidence prevents pruning. Local manifests
  and remote backups remain; cleanup shares the test/restore lock.
- Test scratch: a successful pytest session writes an external completion receipt
  with per-test outcomes to `local_work/scratch-receipts/`. Only receipt-bound
  `pytest-*` basetemps older than seven days are eligible. The scheduled
  cleanup permits pytest's top-level `test_*current` links only when they
  point to a verified numbered sibling. It never follows a link for removal.
  Other links, modifications, failures, missing receipts or replaced directories
  keep the workspace protected. Generated checkout `.pyc` and known pytest
  cache entries can expire after seven days.
  Existing unmarked evidence directories are never inferred disposable. Ubuntu
  writes a bounded status file at `/var/lib/peritus/cleanup/scratch.json`; the
  existing monitor publishes it. Ubuntu receives no production database access.
- Interrupted downloads: only unregistered `.hydrate-<32 hex>` files older than
  seven days under market roots qualify, under both reader locks. Unknown `.tmp`,
  staging directories and original evidence stay protected.
- Journal: 1 GiB persistent cap, 128 MiB runtime cap and maximum 30-day retention;
  existing package log rotation and application 7/14/30-day retention continue.

Overview → **Storage cleanup** shows fresh/missing/failed checks, last removal
counts/bytes, protected reasons and disk headroom. Total research bytes remain
unknown when the original retention pass reports only a file count. Cleanup receipts
use existing `service_status`/`activity_log`; monitor checks mark missing or stale
cleanup evidence unavailable. The whole page still depends on this host.

For a failed monitor unit, check both the collection check and the cleanup
health step. A successful collection check can precede a failed cleanup
publication. Large scratch and temporary inventories stay in the original
handoff or command output. The database receives totals, protected reasons,
candidate count and a digest of the inventory. A bad scratch summary marks
that scope unavailable while the other checks continue. Never repeat a
removal just to republish its receipt.

For historical market data, first inventory all required artifacts and total
research copy/output/capture headroom. Then use the root-only bounded helper:

```sh
sudo /opt/peritus/app/.venv/bin/python -B /opt/peritus/app/deploy/cleanup.py hydrate-market ARTIFACT_UUID --apply
```

It budgets the complete requested missing set before any transfer, preserves the
10 GiB floor, uses original registered sizes/checksums and the existing research
fence, and pins restored copies for 24 hours. It never starts research. A queued
job still needs its original input/copy/output preflights; missing inputs wait.
The existing exact packet-hydration commands below remain available.

For a queued development job with a frozen local catalog, `hydrate-development.py`
under the installed `deploy/` directory inventories that one catalog. With reviewed
research enabled, `peritus-research-input.timer` checks the serial worker's current
wait every two minutes. It can restore the selected job's exact verified originals
or reclaim eligible cache for packet preparation or publication. It checks the
registered identities, budgets the complete restore and replay scratch, yields to
the native audit and records verified transfers in resumable batches. The serial
worker checks the original packet before claiming an execution attempt. If
publication is waiting for disk, it resumes from the sealed result.
When free space falls below the collection floor plus 1 GiB, the enabled
recovery timer can reclaim older verified copies outside protected windows
even if there is no job. A planner turn alone requests no packet space.
For a selected, supported development job, the timer also reserves space
ahead of packet preparation. It budgets three copies
of the recently measured compressed packet, with the existing initial estimate
and collection reserve as lower bounds. Reclamation protects upcoming audited
dates as well as active programs and unfinished jobs. The worker still enforces
headroom against the actual packet and the exact reusable-copy calculation.

For manual inspection, run the helper with the original job UUID. It previews by
default, and `--apply` restores the original files.

If the preview's required free space exceeds the available space, the same command
accepts `--apply --reclaim`. This uses both reader fences for bounded batches of
verified cache outside the job's exact development windows and catalog. Only
copies older than the protected market-cache period qualify. The helper refuses
reclamation while another original job has unfinished work. Each exact transfer
and its verification still has to fit above the capture reserve.

Queued development work first freezes its catalog and checks local originals
before consuming an execution attempt. If raw cache was evicted, it may reuse a
registered completed development packet only when the entire catalog (including
proofs, gaps and evidence windows) and native dependencies match. The isolated
verifier checks original file hashes and binds the unchanged observations to the
new source; permanent memory records the reuse. This adds no observations or
financial acceptance. Changed catalogs/native code cannot reuse that packet.
Without compatible input or copy headroom, the job waits with its attempt count
unchanged. Exhausted jobs retain their original two attempts; never reset them.

Exact root-only hydration uses registered object/size/hash and scoped COS settings:

```sh
sudo /opt/peritus/app/.venv/bin/peritus hydrate-artifact ARTIFACT_UUID
sudo /opt/peritus/app/.venv/bin/peritus hydrate-artifact RUN_UUID --name rounds.jsonl.gz
sudo /opt/peritus/app/.venv/bin/peritus hydrate-research-job JOB_UUID --phase source --name source.tar.gz
sudo /opt/peritus/app/.venv/bin/peritus hydrate-research-job JOB_UUID --phase assignment --name catalog.json
sudo /opt/peritus/app/.venv/bin/peritus hydrate-research-job JOB_UUID --phase input --name rounds.jsonl.gz
sudo /opt/peritus/app/.venv/bin/peritus hydrate-research-job JOB_UUID --phase output --name decisions.jsonl.gz
sudo /opt/peritus/app/.venv/bin/peritus hydrate-evaluation RUN_UUID --name rounds.jsonl.gz
sudo /opt/peritus/app/.venv/bin/peritus hydrate-evaluation RUN_UUID --name rounds.jsonl.gz --private
```

Repeat only for missing original registered names. Restored copies get a 24-hour
local pin without changing observation clocks. Corruption, wrong hashes and unsafe
paths refuse restoration. Recover completed results from original bytes rather
than recomputing acceptance or consuming another trial. Supplied-export packet
acceptance/hydration is in
[CONTRACTS.md](CONTRACTS.md#manual-operation-after-approved-rollout).

## Backup, restore and rollback

The rolling validation release retains the verified backup, reviewed and
previous bytes, prior function definitions, hashes and approval receipts in
`/opt/peritus/recovery/rolling-oos-20261226/`. Pause and drain research before
rollback. Keep migration 150 and every original selection, disclosure and
result. Any SQL repair requires a new migration. Check the Python and SQL
selectors together and renew source approval and authenticated enablement.

The 26 December maintenance release retains `previous/`, `reviewed/`,
`release.json`, a verified dump and control receipts under
`/opt/peritus/recovery/maintenance-20261226/`. The independent cleanup fix
and its prior bytes are in `cleanup/` there. Verify the manifests before
restoring files. Pause research through authenticated controls and drain
work first. Keep all applied migrations and the restore checker that
recognizes migration 148. Renew source approval, refresh the two research
brokers and dashboard, and check the installed identity and gates before
authenticated enablement. Preserve every attempt, charge and trial.

The throughput rollout retains exact rollback bytes and the verified fresh
backup in `/opt/peritus/recovery/research-throughput-20261203/`. Its
`rollout.py --check` checks both source copies and the migration checksum.
Roll back only while research is paused and idle. Keep migration131 in place
for compatibility and renew audited source approval before enabling.

The 3 December continuity and dashboard rollout retains the exact source and
systemd unit at `/opt/peritus/recovery/continuity-audit-20261203/`.
Run its `rollout.py --check` with the installed Python to verify those bytes.
An actual rollback requires an authenticated pause and idle research, followed
by renewed source approval and authenticated enablement. The saved manifest
identifies the checksum-verified backup restored into `peritus_test`.

The 2 December publication rollback script is
`/opt/peritus/recovery/research-publish-audit-20261202/deploy.py`.
Run it as root through the installed Peritus Python with `--check` to verify
the exact prior source bytes. The `rollback` action requires an authenticated
research pause and idle graph and jobs. Retain all 130 migrations, control
events, results, trials and attempts. Renew source approval and authenticated
enablement after the affected services restart.
Keep the durable host lock and its tmpfiles rule when rolling back research source.

Nightly custom PostgreSQL dumps receive catalog/SHA-256 checks and off-host COS
dump/manifest verification. Actual checksum-verified isolated restores are recorded
in `backup_restore` and the dated IMPLEMENTATION receipts. A verified dump alone
is not an actual restore or a funded recovery-point claim.

Destructive rehearsals target **peritus_test only**, under
**flock /tmp/peritus-test.lock**; never restore over `peritus`. The root-only
`deploy/restore-check.sh` must be reviewed against installed source/schema; it
acquires the shared lock as ubuntu. Dump restore does not restore roles/grants,
service configuration, entitlements or missing artifact files. Recover those from
original provisioning/verified archives. Start no restored funded services.

| Rollout | Retained exact rollback |
| --- | --- |
| 29 November risk review, research I/O scheduling and monitor clock sampling | `/opt/peritus/recovery/risk-review-20261129/rollback.py` (`--check` verifies exact rollback bytes; authenticated pause and inactive original work required; restores seven scoped files to source4347…; renewed source approval/enablement required; preserves all129 migrations, results, trials and attempts; exact original/current SQL guard definitions retained for reviewed forward repair) |
| 26 November careful audit | `/opt/peritus/recovery/careful-audit-20261126/` and `/opt/peritus/recovery/research-heartbeat-20261126/`: exact `before/` bytes, file manifests and approved source snapshots. Preserve migrations125–126 and every result/trial/attempt. Pause through authenticated control and preserve unfinished original work before any source rollback; renewed approval/enablement is required. |
| 25 November research clarity | `/opt/peritus/recovery/research-clarity-20261125/rollback.py` (exact five-file rollback; pause and inactive original work required; renewed source approval and authenticated enablement follow; all 120 migrations remain) |
| 21 November final admission-context compaction | `/opt/peritus/recovery/research-continuation-context-20261121/rollback.py` (exact graph file only; pause/inactive work and source approval required; earlier fixes and all migrations remain) |
| 21 November bounded duplicate continuation | `/opt/peritus/recovery/research-continuation-20261121/rollback.py` (`--check` verifies exact graph/context bytes; paused/inactive work and renewed source approval required; all 119 migrations and engine speedups remain) |
| 21 November backtest efficiency repair | `/opt/peritus/recovery/backtest-speed-20261120/rollback.py` (`--check` verifies exact bytes; actual rollback removes newly introduced frames.py, preserves all 119 migrations, and requires paused/inactive work plus renewed source approval) |
| 20 November evening prompt/monitor repair | `/opt/peritus/recovery/research-maintenance-20261120-evening/rollback.py` (`--check` verifies exact source bytes; source rollback preserves migration119 and its restore reader; pause/inactive work and fresh source approval required) |
| 18 November terminal-card backlog deferral | `/opt/peritus/recovery/strategy-loop-fix-20261118/rollback.py` (invoke with installed Python; `--check` verifies without mutation; applied migration110 remains) |
| 18 November typed memory references and bounded correction feedback | `/opt/peritus/recovery/research-reference-repair-20261118/rollback.py` |
| 18 November bounded task context and fresh retry admission | `/opt/peritus/recovery/research-context-repair-20261118/rollback.py` |
| 18 November dashboard clarity refresh | `/opt/peritus/recovery/dashboard-refresh-20261118/rollback.py` (`--check` verifies without mutation; web files only, no restart) |
| 18 November scoped cleanup policies | `/opt/peritus/recovery/cleanup-improvements-20261118/rollback.py` (`--check` verifies exact installed bytes; restores scoped assets/units/journal policy, never deleted cache data) |
| 17 November live-observed selected-draft grounding correction | `/opt/peritus/recovery/strategy-grounding-20261117/rollback.py` |
| 17 November mechanism-first strategy creation | `/opt/peritus/recovery/strategy-creation-20261117/rollback.py` |
| 17 November research packet supervision and bounded incomplete-response recovery | `/opt/peritus/recovery/research-repair-20261117/rollback.py` |
| 12 November research memory/rejection repair | `/opt/peritus/recovery/research-retrieval-20261112/` |
| 12 November search-depth policy | `/opt/peritus/recovery/search-depth-20261112/` |
| 12 November research startup and reviewed source repairs | `/opt/peritus/recovery/research-launch-20261112/` |
| 12 November historical exception | `/opt/peritus/recovery/history-exception-20261112/` |
| 12 November integrity supervisor | `/opt/peritus/recovery/integrity-repair-20261112/` |
| 3 November collection/dashboard repair | `/opt/peritus/recovery/server-repair-20261103/rollback.py` |
| 30 October dashboard UI | `/opt/peritus/recovery/dashboard-ui-20261030/rollback-dashboard.py` |
| 27 October concise dashboard | `/opt/peritus/recovery/concise-dashboard-20261027T040137Z-3239300/rollback-dashboard.py` |
| 27 October supervision/daily summary | `/opt/peritus/recovery/supervision-20261027T022729Z-3200271`; reviewed script `local_work/collection-recovery-20261026/supervision/rollback.py` |
| Prior implementation/review | `local_work/final-audit/handoff.json`, `local_work/post-completion-review/` |
| This local cleanup | `local_work/codebase-cleanup-20261112/before/` and its SHA-256 manifests |

Select a rollback for the demonstrated regression and matching deployed hashes.
An old dashboard script is not a generic rollback for the current research app.
Scripts refuse unexpected bytes; review later changes instead of bypassing that
refusal. Retain additive migrations, original capture, spend/trial/date allowances,
journals, unresolved signatures, inventory and stops. Restore-compatible source
for unfinished original jobs is permanent recovery material.

## Reviewed research startup

On 19 November the operator granted standing authority for the maintenance agent
to review, approve and enable research source updates during requested research
maintenance without another manual operator confirmation. Continue to retain
verified backup/rollback and relevant checks, verify the installed exact hash,
record key-free source approval and use the authenticated enablement form with
its current revision/source/auditor/request identity. This changes who performs
the operator step; it does not waive that step, accept unknown source, enable
funded operation, increase quotas or reset trials. An explicit operator pause or
cancellation overrides standing continuation. Collection-only defaults remain.

The current plan-feasibility repair is
`1c52f838b0738537ac8e1116dc2fa58611f0508e024ce3dd6b6cdfa6d948d41c`,
approved at revision76 and enabled at revision77 at 10:00:28 Shanghai on
19 November under standing delegated authority. Independent invention receives
the original plan's reviewed calculation types, question states and minimum
configuration costs. It must consider faithful affordable alternatives before
deferring an unsupported source-review question; no recipe/performance priming,
new primitive, trial reset or higher quota is added. Exact rollback and evidence:
`/opt/peritus/recovery/research-feasibility-20261119/` and
`local_work/research-feasibility-20261119/`.

The preceding grounded-card prompt repair was
`f5f91fe967a3733394be9035df520b87d396f3d603dde59a00abf277ef6a92b2`,
approved at revision74 and enabled at revision75 at 09:50:00 Shanghai on
19 November under standing delegated authority. It consolidates
repeated rules, removes exact duplicate membership projections and narrows
optional background while retaining full cards/drafts and all failed-job records.
Exact rollback and verification: `/opt/peritus/recovery/research-grounding-20261119/`
and `local_work/research-grounding-20261119/`.

The preceding dense-prompt repair was
`ef4c393e087c1eedea1bb19e48ef5f8ae9fd4dfdbc3f7ce9d0ca3c6d65853bfd`,
approved at revision72 and authenticated enablement recorded at revision73.
Its two Python files retain full original plans and narrow repeated prompt
projections within 24,000 bytes. Essential evidence that cannot fit ends with a
scoped limitation instead of an unchanged crash/retry. The preceding task's
engineering disposition and original paid invention remain permanent; no trial
or provider request was created by recovery. Exact rollback and evidence:
`/opt/peritus/recovery/research-prompt-20261119/` and
`local_work/research-prompt-20261119/`.

The preceding agenda/learning source was
`4c3d48adedfb060f2ec5c6b614275e74f8ad4a7e5668f809e678fa30b721c9b7`,
approved at revision70 with migration112 and enabled at revision71 on 19 November.
Do not reuse the following historical enablement as authority for a
different source. Exact rollback and verification are retained in
`/opt/peritus/recovery/research-learning-20261118/` and
`local_work/research-learning-20261118/`. All new plans, digests and display
projections preserve the original shared allowance and funded gates.

The depth-research repair is deployed as
`2ffa64f53921ac00c94cbc68a2cab2374ddf34f0acd00a20aa941dd143bf6325`,
approved at revision68. All 111 migrations are applied. The operator then
explicitly authorized authenticated enablement for this exact source; revision69
records **Enable reviewed research** at 12:08:03 Shanghai on 18 November. The first
scheduled task started at 12:08:30. No manual provider test was submitted. This
source-bound enablement supersedes revision67 for normal research; later source
changes again require deliberate authenticated enablement. Last verified
operational/data blockers are empty. Trading remains
disabled and capital zero. Collection, native audit and its source identity are
unchanged. Receipts: `local_work/depth-research-20261118/`; exact rollback bytes and
guarded helper: `/opt/peritus/recovery/depth-research-20261118/`.

The reviewed `replay_depth_match` analysis reserves four configurations under the
original conservative family/global cap and fixes its fifteen-minute horizon.
Complete causal pairs support descriptive depth tests; missing matches or labels
remain insufficient. The additional matched contrast has no uncertainty interval,
causal acceptance, registered stability or qualification authority. No provider
request or actual signal/performance preview was used for engineering. Do not
submit a manual paid test: normal admitted research owns actual-data computation.

The preceding backlog repair source was
`dcace462dbb23c05b420fbf54a9167347cb6ebc780b35d0444a5c7f80493b945`,
approved at revision66 and authenticated enablement recorded at revision67. The additive migration and context use the same pending-card
rule: cards from terminal graph tasks remain in permanent memory without rearming
paid work on their own. That source resumed research under existing limits;
the newer source approval above again requires authenticated enablement.
Restore compatibility and unchanged original evidence are recorded in
`local_work/strategy-loop-fix-20261118/`.

The 18 November context/reference repair retains the mechanism-first creation
workflow as source
`9b3154ee575fbc95ae3e074946728992fe613c9929099761d41e7649f8242f9d`,
with approval revision 64 and authenticated enablement revision 65. It adds no
service, migration, grant or quota. Before a later rollout, finish any active
graph with its original source or retain an explicit terminal operator disposition;
never reuse its model-operation ID with another response contract. Preserve its
drafts, checkpoints, spend and trials. Then follow exact source approval and
authenticated enablement below; copying local source never authorizes model work.

Enough elapsed data never starts research. For a fresh/repaired deployment, or
later reapproval, follow the sequence below. The recorded 12 November startup
already completed it; do not run these as an unrequested restart/re-enable.

1. Establish fourteen usable audited UTC development days, original
   provenance/archives, one capture policy and sufficient restored-input capacity.
   The current approved rolling exploratory policy requires all 1440 snapshot
   minutes/day and at least 99% discovery connection coverage. Its eligible dates
   are separate from strict `accepted_dates`; untouched periods, native proofs and
   financial qualification remain unchanged. Historical exact-window exceptions
   do not authorize a new waiver.
2. Prepare the exact compatible reviewed runtime, schema, grants, locked dependencies,
   private filesystem identities and services. Keep funded services/delegate/capital
   off. Preserve verified backup, source and rollback bytes; use a scoped rollout.
3. Set the intended profile before hashing source. Pass `check-data-boundary`,
   original-cache/native-integrity, isolated-restore and compute-headroom preflights.
   Matching integrity/job-fence/retention paths must ship together. Auditor changes
   require re-auditing original bytes, retaining old audits/dates.
4. Accept provider entitlement and unchanged inference budgets. S3-pro search uses
   the operator-authorized two-submission Shanghai-day quota, maximum depth three
   and original 10,000-token budget. A search billing/FX ceiling is no longer a
   prerequisite; retain reported CNY usage and unknown USD cost. Only the model
   broker receives keys. Local work can use retained evidence/labelled conjectures.
5. Read installed source hash/current control revision, retain one request UUID and
   approve the exact source:

   ```sh
   /opt/peritus/app/.venv/bin/peritus research-source-hash
   sudo /opt/peritus/app/.venv/bin/peritus approve-research-source REVIEWED_SHA256 --revision CURRENT_REVISION --request-id REQUEST_UUID
   ```

   Approval pauses research; it never starts it. Use **Enable reviewed research**
   in the authenticated Research page after source/data/health gates pass. The
   control does not install or start a service.
6. Inspect one admitted turn with reviewed brokers, then deliberately enable the
   research, research-job, research-input and research-watch timers. Resume
   original jobs first. Verify collection remains protected under actual load.

`peritus-research-watch.timer` checks for progress independently of the planner
and worker. It records expected provider and admission waits on the dashboard.
Eligible work without progress and repeated recovery failures produce incidents.
Fresh worker heartbeats and verified restoration batches count as progress.
The watchdog never participates in research admission or starts another attempt.
It records results locally in PostgreSQL and the system journal and runs with
Unix sockets only. The authenticated dashboard shows the recorded incidents.

The original-input worker has a two-hour service wall limit and 30-second SQL
limit. An independent read session watches the actual advisory-lock owner and
current admission; a busy catalog write cannot queue its heartbeat. It retries
one timed-out observation and requires the same backend to confirm the lease.
The planner yields when a grounded proposal is eligible for serial admission.
Research retention retries failures after 15 minutes, with up to three starts
per hour. Hardened
private/published parents inherit reviewed groups; do not remove service hardening
to repair modes. Native integrity owns its separate audit/cache fence and eviction
requires both fences in fixed nonblocking order.

Large packet verification uses the existing network-free sandbox, with only its
assigned input and temporary output mounted. Development returns verified manifest
identities/acceptance without retaining a second proof catalog in the supervisor;
fixed-rule revalidation retains the full manifest required by its original hash
reader. Bulk hashing/copying yields to supervision. These orchestration changes
do not change native auditing, accepted dates or financial gates. A lost guard
records its original interruption category without overwriting a successor's job.

The model's `current_development` projection describes the already admitted task
window, including its acceptance limitations. An absent `admissible_next_development`
only means no later weekly window is available. It does not close the current
window or renew an exhausted calculation. Distinct worthwhile hypotheses still
require original memory, trusted admission and the remaining shared allowance.
The graph checkpoints a proposal and yields to the serial worker before ending.
It reads the original trusted admission on a later turn. A refusal can be corrected
within the same eight-decision budget; an unchanged refusal stops. Missing receipt
status gets at most eight bounded waits with no extra model call. The worker owns
all admission, original job priority and attempt/trial gates.

The scheduler and worker have independent systemd timers. A waiting scheduler
turn no longer starts the worker. The worker's nominal one-minute interval
continues to check original jobs, pending proposals and program lifecycle. An
early model limitation with room to retrieve, ground and propose can yield to
one review of distinct original alternate drafts inside the same task. The
limitation, decision count and original draft receipts stay in the journal.

The planner can stage one proposal during the current scheduled development
job's frozen-packet verification or isolated replay. The worker retains its
exclusive lease. A visible `queued_behind_original_job` is an expected pending
state and consumes no decision or deferral. Compare time from queue admission
to terminal state, last publication, pending proposals, and recorded supervisor
interruptions. Timer success alone measures service availability.

The scheduled worker also checks that systemd reports the collector active before
starting. This catches an automatic collector restart between monitor samples.
On the current host, its `50-collector-priority.conf` drop-in limits reads on
the shared disk to 24 MB/s and 900 operations/s. The collector keeps its own
normal admission and service limits. The revised drop-in and its guarded
rollback are retained in `/opt/peritus/recovery/research-resume-audit-20261202/worker-io/`.

Task admission keeps the original full context in its immutable tool receipt and
fits a working projection under the existing 32,768-byte JSONB limit. Optional
note bodies and memory summaries may be omitted with their original receipt
reference; invention, data scope and operational constraints remain. A cached
context supplies original facts, while fresh source/revision/health checks own
admission. A retry never edits old health timestamps or creates another allowance.
Memory receipts retain separate idea, note, source and run memberships. A card's
`closest_ideas` must use retrieved `idea_id` values. Local mismatch feedback can
refuse and show the original allowed IDs; the trusted broker still checks every
corrected proposal. It never replaces references automatically.

A length-truncated inference response remains charged and cannot advance a
candidate. It may use only the remaining original primary/primary/fallback slots,
with the same token/budget ceilings and a concise fresh prompt excluding truncated
text/reasoning. Restart retains the original deadline, operation and charges.
Other invalid envelopes, an already-issued schema correction and terminal
operations keep their existing refusal rules; this is no fresh attempt allowance.

Large engineering probes/restores share the collection host's disk and database.
Serialize them and use low I/O priority; free RAM alone does not establish I/O
headroom. The 17 November validation load caused three collector SQL-timeout
restarts despite complete minute capture. Retain those discovery interruptions;
the scoped source rollout itself did not restart the collector.

A fresh conjecture needs a labelled hypothesis and an original memory-retrieval
receipt. Older sparse outcomes do not make newly admitted observations unusable.
Unchanged exhausted work receives no fresh attempt: inspect original catalog,
source, journal and recent-job failure context. An orchestration-only repair may
use `config/research/job_recoveries.json` for at most eight explicitly reviewed
original jobs, bound to exact engineering/kernel/configuration/catalog/native
hashes. Defaults are empty; source approval, authenticated enablement, original
inputs and the two-attempt/trial caps still apply. Each use records a receipt.

Only two named historical-gap/provisional-backlog warnings may be nonfatal in
research's monitor projection. Original issues and complete-period/financial gates
remain; missing/stale/unknown checks and current operational failures deny work.
Funded monitoring remains strict. Shared permanent memory, conservative deduplication,
one bounded queue and ten counted configurations per valid round remain mandatory.
See [research contracts](CONTRACTS.md#research-runtime) for exact identities/recovery.

For planned shutdown, pause research through authenticated control, disable its
timers, then join/stop workers/brokers. Preserve original jobs/checkpoints/receipts.
Collection and any held-position protection do not depend on research enablement.
For source-only repairs, first let original admitted work finish. After pausing
and stopping timers, let short readiness turns exit successfully before stopping
brokers; terminating an active oneshot can create a misleading unit-failure check.

## Future live activation

Local signer/executor, journals, wallet accounting, risk, owner controls and
qualification/release/revalidation paths are tested but remain disabled.
Public/stub/synthetic fixtures are not actual wallet/provider/strategy acceptance.

Before funding, provision nightly base backups and continuous WAL archival with
a complete seven-day chain; measure the five-minute off-host recovery point and
two-hour restore. Current nightly dumps do not supply those guarantees. Funded
external heartbeat/incident receivers, independent protection and the seven-day
maximum-load soak also need actual acceptance.

The operator must separately accept prospective strategy evidence, exact runtime/
program/quote reviews, actual wallet/reconciliation, protection/recovery and
capital/rotation envelope before exact activation. Envelope approval, release
publication and login grant no capital. Keep disabled/zero defaults. Detailed
[qualification](CONTRACTS.md#qualification-and-releases) and
[execution](CONTRACTS.md#execution-and-wallet) contracts apply.

## Development verification

Use the locked managed Python environment and pinned Node 24.22.1. Never print
credentials, run paid provider tests or sign/submit real transactions for checks.
Destructive fixtures reject databases other than `peritus_test`.

```sh
UV_PYTHON_INSTALL_DIR=/opt/peritus/python uv sync --locked
mkdir -p local_work/verification
flock /tmp/peritus-test.lock .venv/bin/pytest -q --basetemp=local_work/verification/pytest-tmp
```

Pytest deletes the exact supplied temporary directory: use only disposable
workspace disk, never preserved evidence or shared `/tmp` tmpfs. Hold the shared
lock for the entire suite, including subprocess/restore tests; never reset the DB
in another window concurrently. The Python suite drives TypeScript journal/store/
crypto integration under the same lock. Standalone TypeScript checks use
`npm run check --prefix transactions`; `npm test --prefix transactions` skips DB
integration without test-only configuration. Use the pinned Node on PATH.
Calendar-gated skips remain skips. Run checks relevant to the actual change.

Completed pytest workspaces and generated checkout caches are disposable; retain
their test logs, handoffs, checkpoints and rollback/source evidence. The 17 November
cleanup verified a temporary archive before removing working copies under the
shared test lock. The operator subsequently requested disposal of that unused
archive; `/home/ubuntu/peritus-cleanup-archive/` was removed after confirming
that no runtime, service or scheduled job used it. Inventory, original archive
checksum, cleanup and disposal receipts remain in
`local_work/codebase-cleanup-20261117/`; the disposable files are no longer archived.
The operator-requested 19 November cleanup additionally released 21 successful
test workspaces and nine generated bytecode caches, with their external test
reports and source/rollback evidence retained. Inventory and checksum verification
are in `local_work/health-cleanup-20261119/`. This one-time disposal did not change
the scheduled seven-day retention rule or admit failed/unverified scratch.
Do not use blanket `git clean` or remove old migrations/readers to reclaim scratch.
