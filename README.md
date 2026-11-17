# Peritus

Peritus is a private Solana research lab for long-only, post-graduation canonical
PumpSwap strategies. It preserves point-in-time observations, runs bounded
research and prepares qualified releases for separately authorized operation.

**Last recorded status, 17 November 2026:** research is manually enabled under an
explicit historical-data exception. The mechanism-first creation workflow is
deployed. Two live cycles completed with preserved drafts/cards and explicit
source-review limitations; no new replay or trial resulted. Observation found and
corrected a selected-draft prompt issue; the corrected cycle took four decisions.
Original exhausted jobs, charges and the first full replay's insufficient-evidence
result remain permanent. Missing cache waits before consuming an execution attempt.
Execution is disabled and authorized capital is zero. See
[IMPLEMENTATION.md](IMPLEMENTATION.md) for evidence and limitations.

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
