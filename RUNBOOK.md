# Peritus operations

Updated 30 October 2026 for the scoped dashboard deployment and documentation cleanup. The 27 October
production/review observations below retain their original dates.
Product requirements are in [framework.md](framework.md); current evidence and
acceptance are in [IMPLEMENTATION.md](IMPLEMENTATION.md). Current research and funded
subsystem contracts are in GRAPH.md, QUALIFICATION.md and TRANSACTIONS.md. Immutable
source checkpoints preserve historical recipes; they are not deployment instructions.

## Deployment baseline

Production was rechecked and the dashboard UI deployed at **14:54 Asia/Shanghai
on 30 October 2026**, following the operator's deployment request. The
collection deployment serves **https://43.156.23.137** and runs from `/opt/peritus/app`,
not the working checkout `/home/ubuntu/peritus`. Its database is `peritus`.
It has migrations **001–007, 028–030 and 102** only. The source tree now contains
107 migrations. Do not copy the current web/CLI wholesale onto this older schema
or run the broad installer as a collection repair.

The new UI uses a collection-only display adapter over the installed application's
existing reads and authentication. Its payload, source manifest, verified restore,
browser checks and rollout receipt are in `local_work/dashboard-deploy-20261030/`.
Only the dashboard service was restarted; collector PID **3007876** remained
unchanged. No migrations, backend services, dependencies or units were deployed.

| Component | Expected state |
| --- | --- |
| Collector, dashboard, HTTPS proxy | Running; enabled on boot |
| Archive, backup, monitor, integrity, maintenance timers | Enabled; their oneshots normally return to inactive after success |
| Optional factor screen timer | Disabled |
| Research scheduler, job worker, model/tool brokers | Unprovisioned/off; deliberate research startup required |
| Signer, executor, funded dashboard delegate | Unprovisioned/off |
| Database control | `research_running=false`, `execution_mode=disabled`, capital `0` |

A successful service exit is distinct from accepted data. The monitor can complete
successfully while reporting degraded historical coverage or receipt backlog.
The source contains a tested disabled execution path; the production status saying
no signer exists describes installed capability.

## Daily inspection

The dashboard retains three routes: Overview (`/`), Research (`/research`)
and Account (`/performance`). Account contains recorded SOL NAV/drawdown, exact
observations, inventory and recent execution activity. Simulation/shadow evidence
is separately expandable. Research pins the activated champion before recent
configurations and provides published statistics, filters and frozen parameters.
Account/research management links open their contextual controls; mutation requires
an exact-request review. Uncertain account commands survive a same-tab reload for
the original retry. Review the retained receipt before any new approval.

The new layout is deployed for collection-only operation. Current collection
status, daily summaries, three configurations and nine original development
reports remain inspectable. Research controls/discovery and actual wallet history
are unavailable because their services/schema are not installed. The display
adapter refuses enabled research or active/nonzero execution authority; it must
be replaced in a separately reviewed future research rollout.

The full local dashboard's migration **107** adds a restricted display
reader and indexes, with at most 240 original risk observations and 25 recent
intents. It adds no activation, provider or raw private-table access. Older or
absent observations remain unavailable; the chart is not a full account-history
return series or a current executable quote. That full application still requires
matching schema through 107 and lab grants. It remains local; do not replace the
collection adapter with it as a source-only repair. Existing rollback and
verified-backup requirements govern any separately reviewed rollout.

Open Overview daily. Check current minute capture and last success, today/yesterday
Shanghai coverage, disk/RAM/CPU, archives/backups, native integrity and prioritized
actions. Expand technical evidence for exact observations, sampling gaps, incident
recoveries, quotas and the first full supervised day. Missing/stale checks or a
failed refresh must show UNAVAILABLE. The previous displayed green snapshot cannot
certify current health.

The first scheduled full Shanghai observation was **28 October 00:00 to 29 October
00:00**; inspect its persisted result rather than treating the elapsed date as
acceptance. The monitor records it without Codex/browser polling. Review missing
minutes and resource sampling; `observed` does not mean accepted. Research uses
accepted complete **UTC days**, a different calendar.

External webhook/heartbeat receivers are optional for collection. Same-host loss
makes this page inaccessible and supplies no independent notification. Future
funded activation still requires its separate protection/monitoring acceptance.

Useful read-only checks (no credential files):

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

Do not print `.env`, `/etc/peritus/*.env`, authenticated provider URLs or wallet
material while diagnosing a service. Use fixed status properties and sanitized
application errors. A stopped oneshot with `Result=success` is normal.

## Collection recovery and storage

The approved 26 October scope permits reviewed collection/dashboard fixes,
necessary additive grants/migrations and controlled related restarts. Retain a
verified backup and exact rollback bytes first. Preserve capture and concurrent
changes; prefer a source-only dashboard/monitor change when sufficient.

Quiet-clock decoding and quota-safe receipt reservation are deployed. A local RPC
budget refusal does not consume a verification attempt. Actual or uncertain
submissions remain counted. Do not reset exhausted receipts, erase gaps, raise
quotas or infer reconstructed minute states. Inspect exact receipt/decoder evidence
before any targeted repair. Unsupported/unproved graduations remain excluded.

Verified archives and bounded cache eviction run independently of research.
Normal market retention is 28 days, reduced under pressure to a protected
**eight days**; free disk must retain **10 GiB**. Only old checksum-verified remote
copies can be evicted. Open, unverified, corrupt, recently hydrated and unfinished
original evidence stays pinned. Permanent records and COS evidence have no TTL.

Measured successful capture generated about **2.75 GiB/day** of artifacts. The
original eight-day projection left only about **1.65 GiB above the 10 GiB floor**
before further database/backup growth. That is not multiweek capacity acceptance.
Use fresh disk samples and monitor daily growth; stop optional compute first.
No purchase, resize or quota increase is authorized by these instructions.

The protected eight-day cache is shorter than the required 14 development days.
The evaluator needs original source files locally to freeze its dataset; archive
presence alone does not automatically hydrate them. Before research startup,
inventory all artifacts for the chosen window, estimate restored originals plus
frozen inputs/output/scratch and the capture reserve, then arrange enough capacity
and restore the exact verified bytes. At the measured rate, 14 days of originals
alone would be about 38.5 GiB: the current 49 GiB host has not demonstrated room
for that operation. Do not lower acceptance gates or the disk floor to force it.
This is a required operator capacity decision, not an automatic readiness promise.

After an authorized compatible research rollout, exact cache restoration uses:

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

These root-only commands use the original recorded object/size/hash and existing
private COS configuration. Restored copies are pinned for 24 hours; they preserve
original observation times. Repeat for each missing registered file name using
its original run/job identity. Existing corruption, wrong hashes and unsafe paths
must refuse restoration. Recover completed results from their archived bytes;
never recompute them to replace missing evidence or create another trial. The
current deployment may lack newer commands.

## Backup, restore and rollback

The nightly backup creates a custom PostgreSQL dump, verifies its catalog and
SHA-256, then verifies the off-host COS dump and manifest. Its latest actual
isolated restore was verified on 30 October for the dashboard deployment; see
`local_work/dashboard-deploy-20261030/backup-restore.json` alongside the scheduled
`backup` and `backup_restore` status timestamps. Collection-stage nightly backups
are not a funded RPO claim.

Restore rehearsals target **`peritus_test` only** under `/tmp/peritus-test.lock`;
never restore over `peritus`. The prepared `deploy/restore-check.sh` is root-only,
acquires the lock as ubuntu and checks the latest verified dump. It must be
reviewed for the actual installed schema/source before use. Restoring a dump does
not restore roles, grants, service configuration, provider entitlements or missing
artifact files; those require their original provisioning/verified archives.
No restored services or funded processes should be started as part of a rehearsal.

Preserved production rollback sets:

| Rollout | Exact rollback/evidence |
| --- | --- |
| Supervision/integrity/daily summary | `/opt/peritus/recovery/supervision-20261027T022729Z-3200271`; reviewed script in `local_work/collection-recovery-20261026/supervision/rollback.py` |
| Concise five-file dashboard | `/opt/peritus/recovery/concise-dashboard-20261027T040137Z-3239300/rollback-dashboard.py` |
| 30 October dashboard UI | `/opt/peritus/recovery/dashboard-ui-20261030/rollback-dashboard.py`; exact prior bytes, deployed hashes and verified backup receipt beside it |
| Prior implementation source/checkpoint | `local_work/final-audit/handoff.json` and its source archive |
| This review | `local_work/post-completion-review/`; current checklist in IMPLEMENTATION.md |

For a demonstrated regression of the current dashboard, its source-only rollback is:

```sh
sudo /opt/peritus/app/.venv/bin/python /opt/peritus/recovery/dashboard-ui-20261030/rollback-dashboard.py
curl --fail --max-time 10 http://127.0.0.1:8000/healthz
```

Rollback scripts refuse unexpected current hashes. Review later changes rather
than bypassing the refusal. Preserve additive migrations, original capture,
receipts, journals, consumed trial/date allowances and risk stops. A dashboard
rollback needs no collector restart or production database restore.

## Delayed manual research startup

Collecting enough data does **not** start research. Manual enablement and separately
reviewed deployment/operational/provider readiness are required first. Once those
are accepted and the timers are deliberately enabled, the serial scheduler and
original-job worker run automatically within their bounds.

1. Accept collection's full-day observation, original provenance/archives and
   capacity. Establish 14 complete consecutive usable UTC development days under
   the current native auditor; elapsed uptime and fixtures do not count.
2. Prepare an exact compatible research rollout from the reviewed source. Review
   pending additive migrations through **107** (including the dashboard-only
   reader), grants, locked dependencies,
   filesystem identities and all required private services. Keep funded services,
   delegate and capital off. The old broad installer also carries funded changes
   and is not a narrow research rollout. Retain rollback/source/backup evidence.
3. Set the intended operating profile before computing its source identity. Run
   `check-data-boundary`, native data/integrity and isolated restore preflights;
   verify the complete original cache and compute headroom. Configure only the
   existing role-scoped brokers and their explicit review markers after approval.
4. Complete provider entitlement/terms, exact response/total-charge and conservative
   FX review for `config/research/deep_search_contract.json`. Its current blocker
   intentionally denies paid S3-pro search. Only the model broker receives the key;
   never put it in agent/evaluator/dashboard context. No paid acceptance request
   was made in this review. Inference routing is unchanged.
5. Read the installed source hash and current research-control revision, retain
   one request UUID and approve that exact source:

   ```sh
   /opt/peritus/app/.venv/bin/peritus research-source-hash
   sudo /opt/peritus/app/.venv/bin/peritus approve-research-source REVIEWED_SHA256 --revision CURRENT_REVISION --request-id REQUEST_UUID
   ```

   Approval pauses research; it does not start it. Use **Enable reviewed research**
   in the authenticated Research page only after its source/data/health gates pass.
   The button does not install or start a service.
6. Start and inspect one admitted research turn with the reviewed brokers, then
   deliberately enable the research and job timers. Resume original jobs before
   admitting new work. Verify collection remains protected under actual load.

Source migration 106 distinguishes research operational health from the two
nonfatal monitor warnings for historical gaps/provisional verification backlog.
Those warnings remain visible in original status/incidents; accepted periods still
require their own complete audited data. Missing/stale/unknown checks and any
current operational failure still deny admission. Quote shadow uses the same
projection. Funded monitoring remains strict and unchanged. 106 is local only.

Native integrity now has a separate bounded audit/cache fence from serial research.
Market eviction must hold both fences, in fixed nonblocking order. This prevents
long jobs from starving their own required fresh audits while still preventing
file removal during replay. Retention rolls back failed SQL before releasing its
session locks and discards a backend whose unlock is uncertain. Deploy the matching
integrity, maintenance and job-fence source together in a reviewed future rollout;
the currently running collection subset is unchanged. The auditor source identity
changes, so re-audit original retained/restored bytes before source approval.
Preserve prior audit records and original capture dates. Original-source comparison
now streams verified archive member hashes instead of extracting files on each
admission; actual compute workers retain durable private source restoration. The
same path/decompression/dependency and original native/feature checks still apply.

Search is **Unifuncs S3-pro only**, at most **two provider submissions per Shanghai
calendar day**, retries/unknown outcomes included and reserved before I/O, plus
existing USD spend limits. Shared permanent memory/deduplication and the bounded
2:1 exploration/improvement queue share at most ten counted configurations per
valid round. Names, source changes, retries and restore cannot reset allowances.

Freeze development's selected configuration/source before seven actual future
untouched validation days. Calibration uses those 14 development plus seven
actual validation days, excluding any gap. Freeze the finalist before three full
future UTC quote-shadow days. All SOL/SQN/cost/trial/drawdown gates remain. No
research result activates live trading.

Pause research through its authenticated control, then disable its timers and
join/stop its workers/brokers for a planned shutdown. Collection and protection of
existing held inventory do not depend on the research flag. Preserve original
jobs/checkpoints/receipts for restart. See [GRAPH.md](GRAPH.md) for research admission and recovery contracts.
Historical recipes in immutable checkpoints require current-source review.

## Future live activation

The source implements disabled signer/executor, exact transaction journals,
wallet accounting, risk latches, reconciliation, source/envelope controls and
qualification/releases/revalidation. Current production has no funded roles,
Node runtime/service/delegate acceptance or capital authority. Local public/stub
fixtures are not actual wallet/provider/strategy acceptance.

Before funding, provision nightly base backups and continuous PostgreSQL WAL
archival to COS with a complete seven-day recovery chain, then measure the required
five-minute off-host recovery point and two-hour restore. The current nightly
dump schedule does not supply that infrastructure. Funded external heartbeat and
incident receivers also remain unprovisioned; collection's optional-receiver rule
does not satisfy funded protection.

The operator must separately accept prospective strategy evidence, runtime and
program/quote reviews, original wallet/reconciliation state, independent position
protection/monitoring, funded backup/recovery and an exact capital/envelope before
manual activation. Keep the current disabled/zero defaults. Detailed contracts
are in [TRANSACTIONS.md](TRANSACTIONS.md) and [QUALIFICATION.md](QUALIFICATION.md).

## Development verification

Use the locked managed Python environment and pinned Node 24.22.1. Do not print
credentials, run paid model/search requests, sign or submit real transactions for
tests. Destructive fixtures reject any database other than `peritus_test`.

```sh
UV_PYTHON_INSTALL_DIR=/opt/peritus/python uv sync --locked
mkdir -p local_work/verification
flock /tmp/peritus-test.lock .venv/bin/pytest -q --basetemp=local_work/verification/pytest-tmp
```

Pytest deletes the exact supplied temporary directory: use only disposable
workspace disk, never preserved evidence or shared `/tmp` tmpfs. Hold the lock for
the whole suite, including subprocess/restore tests. Do not reset the DB in another
window while it runs. The Python suite includes the TypeScript journal/store/
crypto checks under that same lock. Source-only TypeScript and shell syntax checks
need no database. Calendar-gated skips must be reported as skips, not passes.
