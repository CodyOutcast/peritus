# Peritus operations

Updated **17 November 2026**. Product rules/workflow:
[framework.md](framework.md). Dated readiness and original verification:
[IMPLEMENTATION.md](IMPLEMENTATION.md). Implementation/import formats:
[CONTRACTS.md](CONTRACTS.md). Historical checkpoint recipes require current-source
review; their old pending statements do not authorize operations.

## Deployment baseline

The last recorded production deployment has the reviewed research runtime and
all **109 additive migrations**. Research is source-approved and manually enabled
under the exact historical exception. The first full-window replay completed with
insufficient evidence; original results/trials remain. Model/tool brokers and
serial scheduler/job timers run under systemd. Trading is disabled, capital zero,
and funded services/delegate are absent. Checkout defaults remain collection-only.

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
| Control | Research enabled at the recorded handoff; execution disabled, authorized capital 0 |

A service success is not data acceptance. Historical discovery gaps and unproved
receipts remain visible even when current collection works. Missing/stale checks
mean unavailable. Same-host dashboard loss provides no independent outage alert.

## Daily inspection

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

Archive and cache eviction run independently of research. Normal market retention
is 28 days, with a protected **eight-day minimum** under pressure and **10 GiB
free-disk floor**. Only verified remote copies can be evicted with both reader
fences. Open, corrupt, unarchived, unfinished or recently hydrated evidence stays
pinned. Permanent records and COS evidence have no TTL.

The deployed research cache target is 40 GiB; checkout default is 20 GiB. Targets
do not cap PostgreSQL/WAL, backups or all filesystem allocations. For each research
window, inventory original local/restorable artifacts and budget frozen copies,
compression/output/scratch plus ongoing capture reserve. The recorded fifteen-day
original set was about 35.5 GB. Old 49-GiB-host projections are historical, not
current capacity acceptance. Use fresh samples; do not lower floors or purchase
capacity implicitly.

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

## Delayed manual research startup

The 17 November mechanism-first creation workflow is deployed as source
`a4306fc8eee3a30983b2cb4c679545affeecdc19038302d971791817179901af`,
with approval revision 58 and authenticated enablement revision 59 after its
first-cycle grounding correction. It adds no
service, migration, grant or quota. Before a later rollout, finish any active
graph with its original source or retain an explicit terminal operator disposition;
never reuse its model-operation ID with another response contract. Preserve its
drafts, checkpoints, spend and trials. Then follow exact source approval and
manual enablement below; copying local source never authorizes model work.

Enough elapsed data never starts research. For a fresh/repaired deployment, or
later reapproval, follow the sequence below. The recorded 12 November startup
already completed it; do not run these as an unrequested restart/re-enable.

1. Establish fourteen complete usable audited UTC development days, original
   provenance/archives, one capture policy and sufficient restored-input capacity.
   Only the exact 28 October–11 November historical exception permits exploration
   despite discovery gaps; ordinary `accepted_dates`, untouched periods, native
   minutes/audits and financial qualification remain unchanged. Future dates have
   no waiver.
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
   research/job timers. Resume original jobs first. Verify collection remains
   protected under actual load.

The original-input worker has a two-hour service wall limit and 30-second SQL
limit. An independent read session watches the actual advisory-lock owner and
current admission; a busy catalog write cannot queue its heartbeat. Hardened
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
cleanup archived these workspaces outside the checkout at
`/home/ubuntu/peritus-cleanup-archive/20261117/`, verifying every archived file
before removing working copies under the shared test lock. Inventory, archive
checksum and cleanup receipt are in `local_work/codebase-cleanup-20261117/`.
Do not use blanket `git clean` or remove old migrations/readers to reclaim scratch.
