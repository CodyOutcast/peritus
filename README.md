# Peritus

Peritus is a private Solana research lab for long-only, post-graduation canonical
PumpSwap strategies. It collects point-in-time evidence, runs bounded deterministic
research and prepares qualified releases for separately authorized live operation.

**Current operation: collection only.** Research is off; live trading is disabled
with zero capital. The dashboard is **https://43.156.23.137**.

| Readiness | Current state |
| --- | --- |
| Local engineering | Implemented and tested; 92 final affected checks passed after broad review; fixes/evidence in IMPLEMENTATION.md |
| Deployed collection | Capture, verified archives/backups, monitoring and integrity running; complete-day/capacity acceptance pending |
| Research startup | Requires accepted 14-day data, capacity/cache preparation, compatible deployment, source/manual enablement and provider acceptance |
| Live trading | Disabled; actual strategy/runtime/wallet/protection/capital acceptance and manual activation remain required |

The finite implementation goal was completed on 27 October 2026. The subsequent
operator-requested review found and fixed a research startup deadlock: lifetime
historical-gap/verification warnings could prevent all future research despite a
valid audited window. Migration106 and quote-shadow code now share a research-only
operational projection; original warnings and all data/funded gates remain.
Native integrity also now has its own bounded audit/cache fence, and source
verification avoids repeated disk extraction while preserving all original hash
and freshness checks. These refinements are local and belong to a separately
reviewed future rollout.

Production runs an older reviewed collection subset: migrations 001–007, 028–030, 102.
The source has 106 migrations. Copying the current application over production or
running the broad installer would deploy additional research/funded changes and
is not covered by collection-only approval. Research does not automatically start
when enough days elapse: after manual deployment/acceptance/enablement, its timers
run the bounded workflow automatically.

The first supervised complete Shanghai day is 28 October 00:00 → 29 October 00:00. The
operator reviews that persisted dashboard observation, missing minutes and resource
sampling. At the measured ~2.75 GiB/day capture rate, storage headroom is limited;
the protected eight-day cache is shorter than research's 14-day input window.
Archive restore/compute space must be accepted before startup. Same-host dashboard
loss supplies no independent outage notification; optional external receivers are
not collection prerequisites.

## Documents

- [RUNBOOK.md](RUNBOOK.md): current daily checks, recovery, rollback and delayed startup.
- [IMPLEMENTATION.md](IMPLEMENTATION.md): finite acceptance checklist and independent review findings/evidence.
- [framework.md](framework.md): product requirements and operating/authority contracts.
- [GRAPH.md](GRAPH.md): research brokers, scheduler, shared memory/queue and discovery contracts.
- [QUALIFICATION.md](QUALIFICATION.md): original financial qualification and release gates.
- [TRANSACTIONS.md](TRANSACTIONS.md): disabled execution, signing, settlement and wallet/risk contracts.
- [EXPORTS.md](EXPORTS.md): supplied-history acceptance and provenance.

Historical scope and milestone evidence remain in the immutable source checkpoints
listed in IMPLEMENTATION.md. Completed-goal and obsolete planning files are removed.

## Architecture and policy

One server runs Python, PostgreSQL, the private dashboard and serial research.
systemd supervises collection and bounded jobs; Parquet holds bulk data and Tencent
COS holds verified permanent archives/backups. Research uses one LangGraph agent,
shared permanent memory and a bounded persistent experiment queue. Models propose;
deterministic code and immutable original evidence own authority. No generated
code execution, unrestricted model shell or agent teams.

SOL is the account/reserve currency; USD marks are contextual. Token entry
allocation is at most 20% in aggregate across holdings and pending buys, with
rank-normalized weights and at most five slots. Drawdown at or above 40% latches
entries off and requires protective reduction. Failed inventory retains its slot
and basis. Fees/rent/reserves are included; positive gross screens cannot qualify.

| Stage | Required evidence |
| --- | --- |
| Development | 14 accepted UTC days; SQN≥3, positive after-cost SOL P&L,≥100 trades/20 mints, DD<40% |
| Validation | Freeze first, then 7 actual future untouched UTC days; SQN≥3/√2,≥50 trades/10 mints, positive P&L, DD<40% |
| Calibration | Original 14 development plus 7 actual validation days, excluding gaps; same counted budget |
| Quote shadow | Finalist frozen before 3 full future UTC days; positive P&L,≥20 trades/10 mints, DD<40%, accepted original quote/operational evidence |
| Continued eligibility | Fresh matched fixed-rule 7-day checks, recent 3-day confirmation, stresses/costs and full-library weekly replacement rules |

SQN uses net completed-trade returns and sample standard deviation; zero variance
is unavailable. Correlated trades are not independent proof. A shared round counts
at most ten configurations across families, including screens/failures/references/
neighbors. Duplicate identities and restored/retried work cannot create allowances.

Search uses **Unifuncs Deep Search S3-pro only**, at most **two submissions per
Asia/Shanghai calendar day**, including retries and unknown outcomes, durably
reserved before I/O. Inference keeps DeepInfra first and official DeepSeek fallback
for the pinned release, with shared $10/day and $150/month ceilings. Paid search is
blocked pending reviewed total-charge/FX and actual provider acceptance.

Collection admits at most 200 verified eligible pools by physical SOL depth and
retains 90-minute follow-up leases, with a total full-observation ceiling of 300.
Unknown/unverified/unsupported data remains excluded; missed minute states are not
reconstructed from current chain state. Usable history requires native integrity,
complete causal coverage, provenance and verified archives, not elapsed uptime.

## Development

Dependencies are locked in `uv.lock` and `transactions/package-lock.json`. Run
Python/TypeScript/database checks using the [RUNBOOK](RUNBOOK.md#development-verification).
Destructive tests target only `peritus_test` and hold `/tmp/peritus-test.lock` for
the entire run. Keep secrets outside source, prompts, test output and evidence.
