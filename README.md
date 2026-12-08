# Peritus

Peritus is a private Solana research lab for long-only, post-graduation canonical
PumpSwap strategies. It preserves point-in-time observations, runs bounded
research and prepares qualified releases for separately authorized operation.

**Last recorded system status, 8 December 2026:** research is enabled at
revision 212 on the expanded 150 GiB volume. The original development replay
is preparing its packet after verified archive restoration, with five of seven
historical evaluation days available. Trading is disabled at zero capital.
[Current evidence and rollback](IMPLEMENTATION.md#expanded-storage-and-development-recovery--8-december).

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
