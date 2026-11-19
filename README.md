# Peritus

Peritus is a private Solana research lab for long-only, post-graduation canonical
PumpSwap strategies. It preserves point-in-time observations, runs bounded
research and prepares qualified releases for separately authorized operation.

**Last recorded status, 19 November 2026:** the research-learning upgrade is
deployed with all **112 migrations**. Bounded agendas and experiment plans retain
their original questions and costs; published evidence supplies scoped factual
lessons. Exact repeats reuse their original result before queueing. Sample
diagnostics survive failed formations and standalone replays. The library names
actual hypotheses/books and explains unavailable, preliminary and failed results.
The plan-feasibility repair is enabled at revision77 for source
`1c52f838b0738537ac8e1116dc2fa58611f0508e024ce3dd6b6cdfa6d948d41c`.
Live verification completed: an actual replay published its result and learning,
the next task consumed those lessons, and at least three subsequent scheduled
checks waited cleanly without repeating model calls or trials. The shared round
is now **10/10 configurations used**; further experiments require a separately
eligible research round. The operator has delegated
future reviewed research-source approval/enablement to the maintenance agent;
existing audited gates and explicit operator pauses remain in force. Trading
is disabled and capital zero.

Verification accepted **362 unique checks**, an actual verified-backup restore
preserving 22 original tables, and desktop/mobile checks over real restored data.
Three connected fixture cycles exercised publication, learning/reuse and quiet
waiting through real PostgreSQL/checkpoint/compute/restore paths with fake models.
Fixture outcomes do not claim actual predictive evidence. The 19 November live
observation exposed a dense-prompt failure; its two-file repair passed 99 affected
checks; a subsequent full-card prompt repair passed 102 affected checks and
another verified-backup restore across 112 migrations, preserving 22 original
tables. Original model results and counted trial history are retained.
Invention now receives the original plan's reviewed calculation types, question
availability and minimum configuration costs. This neutral feasibility projection
adds no prior recipes or performance rankings; all 104 affected checks and the
latest 112-migration restore passed, including recovery of the new live learning
and its consuming task. Eight authenticated desktop/mobile checks passed; the
new book displays its own 294 trades and SQN. Its `insufficient_evidence` result
records incomplete coverage and supplies no financial qualification.

The preceding live depth study completed and recorded `insufficient_evidence`, including no eligible depth pairs and
the original incomplete-history gate. A completed test supplies no qualification.
The stale inference-schema handoff was repaired without changing reviewed research
source or repeating the paid decision; a key-free scheduler precheck now requires
both brokers to be newer than installed source/config. Original decisions, charges,
trials, reports and recovery evidence remain permanent. See
[IMPLEMENTATION.md](IMPLEMENTATION.md) for verification and cleanup evidence.

The deployed strategy-creation update adds independent mechanism invention before
evidence grounding, preserved drafts and less repetitive retrieval. See
[the research workflow](framework.md#7-evidence-grounded-research-loop) and the
dated observation in IMPLEMENTATION.md.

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
