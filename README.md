# Peritus

Peritus is a private Solana research lab for long-only, post-graduation canonical
PumpSwap strategies. It preserves point-in-time observations, runs bounded
research and prepares qualified releases for separately authorized operation.

**19 December 2026:** Research resumed after a planner citation loop and a
verified-cache capacity wait were repaired. The scheduler admitted a new
development job and its original archived inputs were restored.
[Recovery evidence](IMPLEMENTATION.md#research-stall-recovery-19-december-2026-shanghai).

**11 December 2026:** Alpha Discovery V2 was
installed, source-reviewed and authentically enabled for bounded research.
The original four pilot screens exhausted both attempts on infrastructure
errors; their financial comparison remains incomplete. After the native
integrity and daily-monitor resource fixes, a separate counted observed
activity imbalance screen completed on the sealed development period.
Its observed gross return was +0.098%, modeled complete net return −2.947%,
and it did not support a portfolio study. The subsequent autonomous intensity
and nearby imbalance configurations exhausted their original attempts on
technical failures; no financial return is inferred. There are 49 cumulative
counted configurations after the 19:48 Shanghai resource-efficiency rollout. The ordinary
planner completed a full admission cycle, subsequent original-evidence
reuse and a final cycle ending in legitimate idle without another trial.
All 275 settled minutes in the extended 15:15–19:49 Shanghai observation
were present despite recorded automatic collector restarts. Heavy backup I/O
still causes transient recovery events; the native auditor and financial
contracts are not weakened to hide them. The remaining measured limitations
are recorded in the continuation and architecture audits. Original evidence, the auditor and all
validation, shadow, risk and funding gates remain intact. No positive strategy
or qualification is claimed; trading remains disabled at zero capital.
[Continuation evidence](IMPLEMENTATION.md#alpha-discovery-v2--11-december-continuation).
The post-completion maintenance review tightened exact archive proof for cache
eviction and stopped housekeeping-only source approvals from rearming paid
planning on identical reviewed facts. No new scientific result or trial.
[Architecture review and evidence](local_work/architecture-review-20261211/audit.md).
The subsequent focused backup efficiency repair removed a redundant full-dump
checksum pass, kept exact remote dump/manifest verification, and lowered
backup-process I/O priority. A normal 607MB verified backup finished in
117.326 seconds with no collector restart; heavy I/O remains measurable,
not a guarantee under arbitrary simultaneous workloads.
[Resource-efficiency review](local_work/resource-efficiency-20261211/audit.md).

The earlier bounded risk review produced no qualifying control. Smaller sizing
delayed losses, tighter entry costs changed neither tested signal and longer
cooldown worsened the tested blend. Risk defaults remain unchanged; dynamic stop
losses were not added. Original failed attempts, automatic collector restarts and
the missing capture minute remain recorded.
[Risk review evidence](local_work/risk-review-20261129/handoff.json).

**Dashboard design, 29 November 2026:** the live pages now show compact research
metrics and milestones, eight strategy rows per page, readable mobile rows and
grouped diagnostics. Empty account tools are hidden and stale counters become
unavailable. All 95 relevant checks and nine authenticated desktop/tablet/mobile
browser cases passed. Research source, collection and authority are unchanged.
[UI evidence and rollback](local_work/dashboard-design-20261129/handoff.json).

Earlier deployment states, forecasts, approvals and verification counts are
retained in [IMPLEMENTATION.md](IMPLEMENTATION.md) with their dated handoffs.
Use the live dashboard for current readiness, eligible days and blockers;
[RUNBOOK.md](RUNBOOK.md) owns operating procedures.

The private dashboard is **https://43.156.23.137**: Overview, Research and Account
(`/performance`). Collection, archives, backups, integrity, retention and health
checks run under systemd independently of Codex and dashboard visits.

## Documentation

| Read this | For |
| --- | --- |
| [framework.md](framework.md) | Human-readable system workflow, product requirements and authority/risk rules |
| [RUNBOOK.md](RUNBOOK.md) | Current operation, diagnostics, startup/pause, hydration, backup/rollback and development checks |
| [IMPLEMENTATION.md](IMPLEMENTATION.md) | Dated readiness, verified changes, known limitations and retained evidence |
| [CONTRACTS.md](CONTRACTS.md) | Indexed research, qualification, execution/wallet and historical-import contracts |

## Code map

| Path | Responsibility |
| --- | --- |
| `src/peritus/data/` | Discovery, native decoding, snapshots and artifact manifests |
| `src/peritus/engine/` | Shared feature, portfolio, accounting and replay calculations |
| `src/peritus/research/` | Serial research, memory, trials, evaluation and releases |
| `src/peritus/execution/` | Quote/shadow, transaction validation, wallet and funded gates |
| `src/peritus/operations/` | Supervision, archives, recovery and owner controls |
| `src/peritus/web/` | FastAPI/Jinja dashboard and local browser assets |
| `transactions/` | Pinned TypeScript transaction journal, signer and executor |
| `config/`, `db/migrations/`, `deploy/` | Versioned policy, immutable migrations and service provisioning |
| `tests/` | Economic, integration and failure/recovery verification |
| `local_work/` | Ignored local evidence, immutable checkpoints, recovery bytes and disposable scratch |

Dependencies are locked in `uv.lock` and `transactions/package-lock.json`.
Use [RUNBOOK's development recipe](RUNBOOK.md#development-verification): destructive
tests target `peritus_test` only, hold `/tmp/peritus-test.lock` and use disposable
workspace scratch. Keep credentials and wallet material out of source/output.
