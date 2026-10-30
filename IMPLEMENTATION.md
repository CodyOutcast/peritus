# Implementation status and verification

Updated **30 October 2026**. The bounded backend implementation and the separate
operator-dashboard UI/UX goal are complete locally. There is no active implementation
goal. Future deployment, market-data, provider/capacity and funded acceptance are
separate operator decisions; they do not require continued Codex polling.

Product authority is [framework.md](framework.md); operational procedures and
rollback locations are in [RUNBOOK.md](RUNBOOK.md). Research, qualification and
execution contracts are in [GRAPH.md](GRAPH.md), [QUALIFICATION.md](QUALIFICATION.md)
and [TRANSACTIONS.md](TRANSACTIONS.md).

## Readiness and operating boundary

| Area | Verified scope and remaining acceptance |
| --- | --- |
| Local engineering | Collection, deterministic research, bounded discovery, private evaluation, shadow/qualification/release/revalidation and disabled execution/control paths are implemented and tested |
| Deployed collection | Rechecked 30 October during the scoped dashboard rollout: collector uninterrupted, daily summary fresh/degraded, existing collection/backend source and units unchanged |
| Research startup | Off; requires compatible deployment, exact source/manual enablement, fourteen usable audited UTC days, provider acceptance and sufficient restored-input/compute capacity |
| Storage | Eight-day protected cache and 10 GiB floor do not establish a fourteen-day research workspace; the measured 2.75 GiB/day sample and ~38.5 GiB original-input estimate require an operator capacity decision |
| Search provider | S3-pro mechanics/quota verified locally; accepted total-charge/FX/response/account contract remains absent, so paid dispatch stays blocked |
| Funded operation | Disabled, zero capital; actual strategy/runtime/program/quote/wallet, independent protection, funded recovery and exact capital/envelope acceptance remain required |
| Dashboard | New three-page UI deployed 30 October with a collection-only adapter; full research/account schema107 and its controls remain local |

Enough elapsed days, an engineering pass or a dashboard visit cannot enable
research or trading. Collection, integrity, archives, backup and monitoring remain
independent. Same-host dashboard loss provides no independent outage notification.

## Post-completion runtime review — 27 October

The review corrected these concrete issues without relaxing financial gates:

- **Historical-warning research deadlock:** migration106 and quote shadow share a
  research-only operational projection. Only the named historical-gap and
  provisional-verification-backlog warnings can be nonfatal there. Original
  issues, accepted-period/archive/provenance gates, freshness and strict funded
  monitoring remain unchanged.
- **Self-starving integrity and retention locks:** native integrity has a separate
  audit/cache fence; eviction acquires both fences in fixed nonblocking order.
  Failed retention transactions roll back before releasing session locks and
  discard uncertain backends. Original dates and audit records remain intact.
- **Repeated source extraction:** hash-only inspection streams the same bounded,
  checksum/path/decompression/dependency-verified archive. Workers still restore
  actual original source when required. Inspection took 0.02–0.08s versus the
  observed 0.18–0.31s extraction, without an acceptance cache or weaker checks.
- **Capacity clarity:** collection cache retention and full research input/scratch
  acceptance are separate. No purchase, quota increase or lower safety floor was
  used to hide the current host's unaccepted research capacity.

These source refinements remain local. Re-audit original bytes under the matching
native-auditor identity before a future compatible research rollout. No source
change resets capture history, consumed trials/windows, original evidence or risk.

## Operator dashboard — 30 October

The existing FastAPI/Jinja/vanilla JS/CSS stack retains three routes:

- **Overview:** persisted daily verdict/actions plus compact account/protection and
  research-stage summaries; detailed service/collection logs stay expandable.
- **Research:** chronological pipeline and allowances, searchable/filterable
  configurations, champion pinned before recent variants, frozen parameters,
  published statistics/costs and original reports. Private/reference-book results
  cannot be borrowed as candidate statistics.
- **Account (`/performance`):** exact recorded SOL NAV/P&L/drawdown, fees/flows,
  inventory and recent original effects. Charts have bounded ranges, keyboard
  inspection and exact tables; incomplete evidence breaks the curve and invalid
  chronology makes it unavailable. Historical simulation/shadow remain separate.

Existing owner controls use relevant fields, exact-request review/cancel, current
source/revision and stale-state checks, receipts and identical-request recovery
across a same-tab reload. No control bypasses the existing owner worker or clears
a stop implicitly. Unprovisioned controls explain their prerequisites.

Migration107 adds indexed, lab-only original observations: at most 240 risk points,
25 recent intents and the activated published release summary. `web/workspace.py`
adapts display units/statistics; page reads never replay journals, revalue holdings,
run models/audits or change authority. Recorded wallet changes include fees/rent/
wrapping and are not trade profit. Failed, reverted and unknown effects stay
visible. The chart is a bounded observation history, not a full continuous return
series or current executable wallet value.

The original UI goal left production unchanged. On a subsequent operator request,
the UI was deployed at **14:54 Asia/Shanghai on 30 October** using
`web/collection.py` over the installed authenticated application's existing reads.
The exact payload and checks are in `local_work/dashboard-deploy-20261030/`.
No migration was applied: production retains its eleven collection migrations.
Research/account controls, provider allowances and wallet observations remain
unavailable; three configurations and nine original development reports remain
inspectable. The adapter refuses expanded authority rather than hiding it.

The complete local application still needs matching schema107 and lab grants;
copying it wholesale over collection would be incompatible. The backend agent,
financial engine, accounting, provider routing and activation gates were unchanged.
Rollback bytes and a hash-fenced script are retained at
`/opt/peritus/recovery/dashboard-ui-20261030/`. The collector PID stayed **3007876**.
The current scheduled backup passed checksum/catalog and actual isolated restore
under the test lock; authenticated restored-schema checks covered all pages and
nine original runs. Six focused regressions passed, plus six browser cases at
1440/390 pixels with filtering, refresh failure/recovery, zero JS errors and no
overflow. Public HTTPS/TLS, authentication boundaries and all five deployed asset
hashes passed. Production daily status remains honestly degraded; web health is
OK and does not imply acceptance of all collection evidence.

## Verification and retained evidence

| Evidence | Result and location |
| --- | --- |
| Original implementation/lifecycle | Exact original checklist, source and labelled lifecycle evidence: `local_work/final-audit/handoff.json`, `local_work/lifecycle/` |
| Broad 27 October review | 2,294 passed, 9 failed, 9 calendar skips; original failures are retained, not reported as passes |
| Final 27 October affected run | 92 passed, zero failures, 860.43s; includes all nine earlier failures, actual isolated restore and the complete calculated lifecycle. The nine real-calendar cases remain explicit skips |
| Review source/checks | `local_work/post-completion-review/handoff.json`, `source-checkpoint.json`, `stream-tests.txt` and `documentation-cleanup.json` |
| Final 30 October dashboard run | **122 passed, zero failures, 84.45s**: `local_work/dashboard-ui/final-affected-checks.txt` |
| Dashboard browser review | **18 cases**: three fixture states × three routes × 1440px/390px; filtering, keyboard chart inspection, confirmation/cancel/Escape, exact retry after reload, receipts, API loss/recovery, source mismatch and escaping passed with no JavaScript exceptions/page overflow |
| Dashboard source/visuals | `local_work/dashboard-ui/handoff.json`, `browser-results.json` and explicitly synthetic screenshots/QA helpers |
| Documentation cleanup | Current technical references replace milestone diaries; completed goal files were removed. Hashes, scope/link checks and before bytes: `local_work/documentation-cleanup-20261030/` |

Destructive verification targeted `peritus_test` only, held
`flock /tmp/peritus-test.lock` and used disposable workspace disk. Source/template/
JavaScript/shell/whitespace checks passed for the dashboard work. No paid provider
request, production migration/restart, research enablement, real signing/submission
or funded activation occurred. Immutable checkpoints and earlier receipts describe
their original sources; later documentation edits do not alter those records.
