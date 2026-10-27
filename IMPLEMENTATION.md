# Implementation acceptance and independent review

Updated **27 October 2026** for the operator's requested post-completion review.
The original finite implementation goal was marked complete earlier today; this
review is a separate explicit task. Its exact original checklist and milestone
reports remain inside the immutable source archive identified by
`local_work/final-audit/handoff.json`. Completed-goal and obsolete planning files
have been removed from the working tree.
Current operation is documented in [RUNBOOK.md](RUNBOOK.md).

## Current readiness

| Boundary | Finding | Owner / next action |
| --- | --- | --- |
| Local engineering | Required collection, deterministic research, bounded discovery, private evaluation, shadow/qualification/release/revalidation, controls and disabled execution paths exist; review fix 106 and verification below | Maintain tested source; do not equate fixtures with actual market acceptance |
| Deployed collection | Running; reviewed collection subset only; current minute/archive/integrity checks pass with historical gaps/backlog still degraded | Operator reviews first complete supervised Shanghai day, 28 October 00:00→29 October 00:00, sampling gaps and resource growth |
| Multiweek storage / research cache | Acceptance pending; current protected cache is eight days and 10 GiB free-floor policy remains; measured capture rate leaves limited reserve | Operator accepts capacity/retention and original 14-day restore plus compute workspace before research startup; no purchase or lower floor authorized |
| Research data | No accepted UTC development dates at review; 14 usable consecutive audited days required | Data owner accepts exact dates, original provenance, archives, exclusions and cache availability; elapsed uptime is insufficient |
| Research deployment / activation | Off by design; production lacks the later research schema/services, source-control and native-isolation rollout | Operator separately reviews compatible deployment, grants, sandbox/runtime/brokers, markers and exact source, then manually enables research and its timers |
| Search provider | S3-pro local/stub mechanics verified; real total-charge/FX/response/account acceptance absent and dispatch deliberately blocked | Provider owner reviews the complete contract and broker-only credential/runtime; any real acceptance request needs its existing spend authority and durable quota |
| Live trading | Disabled, zero capital; source implementation is not deployed funded capability | Operator provisions/accepts funded base-backup/WAL recovery, external protection receivers, actual strategy/runtime/program/quote/wallet and exact capital envelope before manual activation |

**Enough collected days alone will not start research.** Compatible deployment,
capacity/cache preparation, provider acceptance and deliberate enablement remain
necessary. After acceptance and timer enablement the serial workflow can run
unattended. No research, paid request, real signing/submission or funded activation
was performed during this review.

## Review findings and changes

### Fixed: historical warnings permanently blocked research and quote shadow

`operations.monitor` reports lifetime unrecovered gaps and overdue provisional
receipts. `research_graph_health`, SQL enablement/task admission, Python graph
readiness and quote-shadow entries previously required that report's overall state
to be `healthy`. Historical snapshot holes cannot be reconstructed; unsupported
provisional receipts can remain excluded indefinitely. Thus future fully audited
windows could still never start normal research or quote shadow.

Added **106_research_operational_monitor.sql**, preserving all prior migration
bytes. The existing research-specific projection now separates operational monitor
state from original `monitor_overall_state` and `monitor_checks_failed`. A degraded
versioned report containing only `monitor_unrecovered_gaps` and/or
`monitor_overdue_verifications` can satisfy this operational gate. No other failed
check is allowed. Native accepted-period/provenance/archive gates, source approval,
manual enablement and freshness still apply. Original status/issues remain
degraded; no gaps, receipts, attempts or acceptance dates are changed.

Quote shadow now uses that same SQL projection at planning and again before a
modeled buy. This also removes duplicated health queries in its worker. Funded
activation/entry/signing still require their original strict monitoring/protection
checks. The restore recipe checks 106's projection and restricted function identity.
The change is **local only**, for a separately reviewed future research rollout;
production collection has no research schema and does not need this migration.

Regression coverage includes authenticated manual enablement, original SQL task
admission and graph operation with an old gap, quote-shadow health, unchanged
funded refusal, missing/malformed/unknown/current operational checks, stale/future/
missing observations, insufficient audited data, and actual isolated dump/restore.
No test relaxes data, source, financial, paid-request or funded authority.

### Fixed: long research could starve its own required integrity refresh

Native integrity previously acquired the same exclusive singleton as graph turns
and queued compute. Scheduled research continually requires an integrity observation
at most 300 seconds old, while compute and model turns can last longer. A long
job could therefore prevent audits from running and then be preempted by the
staleness it caused. This conflict is present independently of data sufficiency.

The existing bounded integrity task now owns a separate audit/cache fence.
Research remains serial. Market cache eviction acquires the research fence first,
then this audit/cache fence, both without waiting; either reader protects its
original files. No extra process, dependency or platform is introduced. Regression
checks hold the real research lock while an initially stale native audit refreshes,
verify duplicate audits/compute remain excluded and verify eviction cannot race
an audit or strand either fence on success/early return.

Review also found that a failed SQL transaction could prevent the previous
retention `finally` block from releasing session locks, returning a locked backend
to the pool. Cleanup now rolls back first, unlocks both fences and closes a backend
if release is uncertain. A real test-only failing SQL trigger verifies recovery.

These source changes are local for a coherent future rollout. Production capture
was not changed. Because the native auditor binds its implementation file, the
expected local auditor hash changes; re-audit retained/restored original bytes
before accepting research under it. Old audit rows and observation dates remain
unchanged. The earlier unchanged-auditor check was recorded before this correction.

### Refined: source verification no longer extracts 184 files per admission

Timing-sensitive execution fixtures exposed refusals at the existing five-second
wallet/quote and two-second submission boundaries. Those conservative refusals
were preserved. Profiling found original-source verification spending roughly a
third of each complete original-evidence check on archive extraction: it created,
fsynced and removed 184 files even though the caller only compared their hashes.

`research/source.py` now shares one bounded archive parser between actual worker
restoration and hash-only inspection. `execution/targets.py` reads verified member
hashes directly for source comparisons; the native-auditor path list remains
shared with private evaluation. It still checks the complete original archive
SHA-256, normalized names, member/file/count/decompression bounds, required source,
dependency locks and every required native/feature byte. There is no cross-request
acceptance cache, generated-code execution or relaxed timing/financial gate.
Workers that need an executable source tree retain the original private durable
restore behavior. Fixed component-layout validation remains.

Measured strict inspection took **0.02–0.08 s**, versus **0.18–0.31 s** for extraction
of the same 184-file archive on this host. Security regressions cover both modes
for traversal, links, duplicate/secret/oversized members, hidden decompression,
missing evaluators, wrong checksums/dependencies, equal restored-byte hashes and
inspection without filesystem writes. Coupled financial regressions and the
complete calculated lifecycle are included in the final current-source run.

### Confirmed: current storage is not yet a research-start capacity plan

The successful-hour artifact sample is approximately **2.75 GiB/day**. The previous
protected eight-day projection left about **1.65 GiB above the 10 GiB floor** before
additional database/backup growth. A 14-day set of original artifacts alone would
be roughly **38.5 GiB**, before frozen input, output and scratch copies. Current
research export needs original files locally; its operator hydration commands do
not automatically prepare that complete cache.

The current 49 GiB host has not demonstrated that workload. Collection's eight-day
rolling verified cache and research's full input/compute workspace are separate
acceptance questions. Retention/integrity/hydration code is present, but sufficient
host capacity is not established. RUNBOOK now makes cache inventory, exact restore
and peak disk/memory acceptance explicit before enablement. No quota, purchase,
retention minimum or safety floor was changed to conceal this limit.

### Cleaned: active documentation and unused configuration metadata

Removed the completed-goal file, redundant historical Markdown copies and eleven
obsolete continuation/handoff/acknowledgement notes under `local_work`. Current
RUNBOOK and this record retain operating instructions and acceptance evidence.
Historical document bytes remain in the existing immutable source archives; no
duplicate documentation tree is needed. Removed obsolete window-ownership and
continue-goal instructions from current AGENTS and technical document references.

Removed ten unused research review JSON files. Static Python/TypeScript/SQL/shell/service
consumers were checked; only automatic source-bundle hashing included those metadata files.
Runtime-consumed execution/token/account/program/simulation/shadow and primitive/
policy reviews remain in configuration. Original source archives retain the old
paths and hashes. The initially created history directory and completed-goal notice
were also removed after the operator pointed out that archiving did not fulfill
the requested deletion. The supplemental `documentation-cleanup.json` receipt in
`local_work/post-completion-review` records deleted paths/hashes and link checks.

Reconciled stale framework/graph/transaction/qualification statements that called
already verified local integration unfinished. The stack now describes the actual
Polars/NumPy/native packet and Node built-in crypto/Python solders implementation;
unimplemented DuckDB/SciPy/Solana Kit plans no longer masquerade as installed
requirements. No dependency was added or removed. Three obsolete one-off SQL/documentation draft helpers and this review’s completed disposable test scratch were removed; their results/logs remain. Applied migrations, historical
readers, sandbox probes, original source/results/dumps, prior test/visual evidence,
recovery tools and production rollback sets remain preserved.

Two negative signer fixtures also assumed pytest temporary paths were outside
the repository. The required workspace-disk test recipe exposed that assumption:
the real signer correctly rejected their in-project key paths before reaching
the intended negative gate. The fixtures now construct absent external paths in
small temporary directories; production signer path/key validation is unchanged.
Their final verification is recorded below.

Cleared three retired failed systemd states: the disabled optional factor screen
and two old transient sandbox diagnostics. Their prior state receipt and journal
evidence are retained; the screen timer remains disabled. No capture/dashboard
restart, research service start or production schema/data change was needed.

## Scope reviewed

| Subsystem | Source/mechanism reviewed | Verification / practical boundary |
| --- | --- | --- |
| Native acquisition | Collector supervision, quiet clocks, verified-only admission/follow-up, minute clocks/gaps, reconciliation and atomic RPC/receipt quota reservation | Actual running capture plus native SQL/artifact checks; source fixtures cover refusal/concurrency/crash/unknown/restart/exhaustion; historical gaps/backlog remain visible |
| Archive, backup and retention | Checksums/lengths, immutable manifests, original-object hydration, verified-only bounded eviction and isolated restore | Current delivery/fresh backup/previous actual restore checked; full-host recovery, storage growth and funded RPO are separate acceptance |
| Integrity and dashboard | Native replay identity, UTC usable days, persisted Shanghai daily summary, resource sampling, unavailable/stale refresh handling and local service checks | Current persisted checks and HTTPS/auth boundary inspected; UI was unchanged by this review and prior rendered receipts are preserved |
| Financial engine | Exact SOL allocation/reservations, costs/rent, causal fills, held inventory, net SQN/trial/neighbor/DD gates | Deterministic engine and complete labelled lifecycle regressions; no profitable or real strategy acceptance claimed |
| Calendar and evaluation | Prospective freeze, actual future validation, gap-excluding 14+7 calibration, future shadow, disclosure/permissions and frozen kernels | SQL/OS role, sandbox, once-only original job/result and dump/restore checks; research boundary still requires production rollout |
| Discovery | Grounded evidence cards, permanent memory, canonical/family/signal reuse, original-job-first 2:1 queue and atomic shared ten-configuration rounds | Local/stub concurrency/recovery/restore/manual-start checks; source 106 removes lifetime-warning admission deadlock |
| Model/search boundary | Typed local brokers, source/task fences, spend/retry/unknown ledgers, S3-pro-only dispatch and Shanghai two-request quota | No generated code or unrestricted agent actions; provider entitlement/total-charge/FX/real response remain external |
| Shadow, qualification and releases | Causal quote/technical receipts, balanced conservative book, original financial pipeline, immutable releases and daily/weekly fixed-rule library checks | Positive calculated lifecycle and negative/original/restore tests; modeled evidence stays distinct from actual wallet P&L |
| Disabled funded path | Shared TS journal/crypto, current owner/envelope/source controls, signer/Sender original bytes, settlement/expiry/fork/replacement, reconciliation and latched wallet risk | Public/stub fixtures and isolated DB tests only; no funded services, key reads, live sends or capital authority |
| Complexity and consistency | Import/entry-point/dependency/config consumers, schema history, deploy/source split and current docs | All modules have consumers or an intentional dynamic probe entry point; no evidence supports deleting financial/recovery readers or broad rewrites |

The most consequential findings were the permanent startup gate, self-starving
integrity refresh, retention lock recovery, repeated source extraction and missing
operational clarity about deployment/capacity prerequisites. Verification is based
on actual collection observations and labelled local mechanics; the named external
acceptance steps remain necessary.

## Verification and retained evidence

Review evidence is under `local_work/post-completion-review/`. Original completion
evidence remains under `local_work/final-audit/` and `local_work/lifecycle/`.

- Focused initial fix/integration run: **69 passed**, 53.97 s. Additional restore
  regression and final source are included in the full run below.
- Broad Python/database/sandbox/TypeScript/lifecycle run: **2,294 passed, 9 failed,
  9 calendar skips** in 1,942.08 s. Two failures exposed the external-key fixture
  assumption; six were conservative timing/admission refusals; the lifecycle
  refused a changed review hash while source was being refined. Original failures
  are retained, not counted as passes. Final current-source reruns are recorded
  below before handoff.
- Before the source-inspection refinement, the final affected run had **102 passes**
  and one timing refusal; the separate complete calculated lifecycle passed
  **1/659.97 s**, the remaining signer rerun passed three cases with one timing
  refusal, and both profiled execution cases then passed **2/50.64 s**. These
  intermediate receipts remain separate from final current-source verification.
- **Final current-source affected run: 92 passed, zero failures**, 860.43 s
  (`stream-tests.txt`). It includes all nine initially failed cases, the new audit/
  retention/source-inspection regressions, actual isolated restore and the complete
  calculated development→future validation→14+7 calibration→future quote shadow→
  qualification/release→denied-live lifecycle. Source was stable for this run.
  No freshness, financial, quota or activation gate was relaxed. The nine real
  Monday/calendar cases remain explicit skips, with prior labelled Monday proof
  preserved in the original ledger; they are not counted as current passes.
- Source checks: **278 Python files parsed**, pinned TypeScript compilation and
  installer/restore shell syntax pass. The full suite invokes TypeScript journal/
  store/crypto tests under the same test-database lock.
- Destructive tests hold `flock /tmp/peritus-test.lock`, use only `peritus_test`
  and keep disposable packet copies on workspace disk. An initial baseline run
  was intentionally stopped before implementation (493 passed); it is retained
  as `baseline-interrupted.txt`, not represented as a complete suite.
- Read-only production readback at **15:51 Asia/Shanghai on 27 October**: **60/60 settled minutes**, no overdue archives,
  zero native integrity failures, no accepted development dates yet, historical
  gaps/provisional backlog explicitly degraded. Applied migration hashes match
  checkout and deployment; reviewed installed/protected source/unit hashes match
  the prior scoped rollout. Collector PID 3007876 remained unchanged.
- Local `/healthz` returns OK/trading disabled; public HTTPS login returns 200 with
  TLS verification 0. No credentials were needed or read for these checks.
- Original source archive hashes verified. The reviewed source/check hashes and
  retained evidence are in `local_work/post-completion-review/source-checkpoint.json`
  and `handoff.json`; the source archive excludes credentials/runtime trees.
  Later documentation-only deletions/reference fixes are recorded separately in
  `documentation-cleanup.json`; the original checkpoint remains immutable. No
  active goal was created or resumed.

The checklist above is finite. Remaining real data, full-day observation,
capacity/provider/deployment/funded acceptance belongs to its named operator/owner
sequence; it is not a reason to run paid searches, activate trading or keep Codex
polling for future history.
