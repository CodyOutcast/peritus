# Peritus

Peritus is a private Solana research lab for long-only, post-graduation canonical
PumpSwap strategies. It collects point-in-time evidence, runs bounded deterministic
research and prepares qualified releases for separately authorized operation.

**Current operating profile: collection only.** Research is off; trading is
disabled with zero capital. The private dashboard is **https://43.156.23.137**.
The last retained production verification is dated 27 October 2026; see RUNBOOK.

| Area | Status |
| --- | --- |
| Local engineering | Backend and operator-dashboard implementation complete; checks and limitations in IMPLEMENTATION.md |
| Production | Earlier reviewed collection subset: migrations 001–007, 028–030 and 102 |
| Research | Requires audited history, capacity/cache/provider acceptance, compatible deployment and deliberate source/manual enablement |
| Trading | Requires separate actual strategy, runtime, wallet, recovery/protection and capital/envelope acceptance |

The checkout has **107 migrations**. Do not copy the current web/CLI onto the
older production schema or use the broad installer as a collection repair.
Enough elapsed days alone do not start research. Collection, archives, backup,
integrity, retention and monitoring operate without Codex or dashboard visits.
Whole-host loss makes the same-host dashboard inaccessible; it supplies no
independent outage notification.

The local dashboard retains Overview, Research and Account (`/performance`):
daily operational actions, research/strategy inspection, recorded SOL curves,
positions/trades and deliberate existing owner controls. It is not deployed over
the collection subset. Completed-goal plans have been removed; acceptance evidence
is consolidated in IMPLEMENTATION.md.

## Documentation

| Document | Purpose |
| --- | --- |
| [framework.md](framework.md) | Product requirements, accounting/risk policy and authority boundaries |
| [RUNBOOK.md](RUNBOOK.md) | Daily operation, recovery, backup/rollback, delayed startup and development checks |
| [IMPLEMENTATION.md](IMPLEMENTATION.md) | Current readiness, verified changes and links to retained evidence |
| [GRAPH.md](GRAPH.md) | Research ownership, admission, memory/queue, provider limits and recovery |
| [QUALIFICATION.md](QUALIFICATION.md) | Original chronological evidence, selection, release and revalidation contracts |
| [TRANSACTIONS.md](TRANSACTIONS.md) | Execution journals, wallet/risk, owner controls, signer and recovery contracts |
| [EXPORTS.md](EXPORTS.md) | Exact supplied-history packet format and import/hydration procedure |

## Architecture and development

Python, PostgreSQL and systemd supervise one host with serial research. Parquet
holds bulk data; verified Tencent COS objects preserve archives/backups. One
bounded LangGraph agent proposes work; deterministic tools and original evidence
own results and authority. No agent teams, generated-code execution or model
capital/signing access.

SOL is the numeraire. Aggregate token allocation is at most 20% across holdings
and pending buys; strict drawdown below 40%, costs, failed inventory and persistent
stops remain enforced. One account runs one separately activated champion. Full
numerical/chronological requirements live in framework and versioned policy.
Search uses S3-pro only, at most two submissions per Shanghai day, including
retries/unknown outcomes and reserved before I/O. Shared rounds count at most ten
configurations; names/restarts/restores cannot reset allowances.

Dependencies are locked in `uv.lock` and `transactions/package-lock.json`. Follow
[RUNBOOK's development recipe](RUNBOOK.md#development-verification): destructive
tests target `peritus_test` only, hold `/tmp/peritus-test.lock` and use disposable
workspace scratch. Keep credentials and wallet material out of source/output.
