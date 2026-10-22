# Engineering completion and collection-first handoff

Operator-authorized revision: **22 October 2026**. This bounds the existing
implementation goal and supersedes open-ended instructions to implement every
feasible requirement and keep reviewing indefinitely. `framework.md` owns product
requirements, `RUNBOOK.md` owns operation, and `IMPLEMENTATION.md` records evidence.

## Objective and scope

Finish the approved system's engineering, prioritizing reliable unattended data
collection. Implement and test research, validation, shadow accounting, risk,
recovery, controls and the disabled funded-execution path while history accrues.
Deliver collection-only operation and a tested manual transition into research
after **14 usable, audited development days** exist. Then close the engineering
goal with evidence and an operator handoff. Do not wait for history or profit.

Preserve approved SOL accounting, aggregate normalized allocation, SQN gates,
trial limits and drawdown policy. Deferred/optional features and future canary
or scaling phases are not implementation requirements of this goal. Do not lower
gates or expand scope to manufacture completion.

## Work order and acceptance

1. **Protect collection first:** freshness/gap/admission checks, bounded retries
   and restart recovery, clock/disk/quota monitoring, archive integrity,
   backups/restore, visible issues, alert delivery and independent missing-heartbeat
   detection. Collection and position protection take priority over research
   compute, storage and provider usage. Local tests and deployed checks differ.
2. **Finish approved engineering:** deterministic research, the small bounded
   agent/scheduler/checkpoints, chronological evaluation, qualification/releases/
   revalidation, the complete conservative shadow book, operator controls and
   the disabled executor/signer/reconciliation/risk path. Keep one supported
   architecture. Implementation/testing does not require capital or real signing.
3. **Rehearse the lifecycle:** with labeled fixtures, test insufficient-data
   waiting, readiness, manual enablement, development, future frozen validation,
   calibration, future shadow, release eligibility and denied unauthorized live
   activation. Include missing evidence, restart, duplicates and recovery.
   Synthetic/stub evidence proves mechanics, not profitability or live acceptance.
4. **Prepare the operational handoff:** exact install/migration/preflight/
   rollback/verification steps and outstanding approvals/destinations. Collection-only
   operation runs collection, archives, backups, lightweight monitoring and
   scheduled integrity checks; autonomous research/model work and funded execution
   stay disabled. Defer optional baseline/heavy research jobs, preserving integrity
   work necessary to establish usable history. Supervised services, not an active
   Codex conversation, must monitor the two-week collection period.
5. **Audit and finish:** reconcile source/config/docs/deployment recipes, do the
   bounded cleanup below, run required checks and provide the final evidence report.

Research requires deliberate operator enablement plus passing engineering/data
gates. Report actual accepted dates, missing coverage, provenance, archive state,
quota/storage headroom and blockers. Uptime is not usable history. Preserve valid
existing capture; version semantic changes and invalidate only affected evidence
instead of resetting the collection clock without a concrete reason.

## Required cold-start calendar correction

Development jobs currently become ready after `development_end`, but validation
commitments must precede a window starting at `development_end`. Fix this normal-path
conflict, including first startup after two weeks and delayed research.

Use 14 accepted development days, then select/freeze configuration and source
before seven actual future untouched validation days begin. After a pass,
calibration uses those 14 development plus seven actual validation days (21
observed days), excluding any intervening gap. Freeze the finalist before three
full future UTC shadow days. Propagate actual dates through registration,
commitments, exports, jobs, evaluation, disclosure guards, workflow and UI.
Preserve immutable commitments/results and consumed dates; never backdate a
freeze or relabel disclosed data as untouched. Use additive versioned changes
where required. This requirement is pending implementation, not a claimed fix.

## Bounded cleanup

- At each major subsystem completion, inspect affected code/config/docs for stale
  active rules, duplicate implementations, dead paths, unused dependencies,
  redundant services and unnecessary abstractions. Do one final cross-system
  review. Record concrete simplifications or justified retention in the ledger.
- Delete superseded active behavior and consolidate shared authority instead of
  adding compatibility layers. Preserve applied migrations, immutable source/
  results, necessary historical readers, restore compatibility and live capture.
- New dependencies/processes/schema splits/abstractions require a current problem,
  evidence, the smallest solution and an acceptance check. Do not build for
  hypothetical scale or revive deferred features.
- Keep refactors scoped, reversible and covered by meaningful checks. Avoid broad
  rewrites or deleting concurrent work. Optional aesthetic improvements go to a
  finite backlog and must not postpone completion.

## Evidence and stopping contract

Maintain a finite requirement checklist in `IMPLEMENTATION.md`, with source,
checks and state for every required item: `engineering_pending`,
`locally_verified`, or `external_acceptance_pending`. Missing implementation is
not an external dependency. For external items, name evidence/authority, owner
and next action. Report **engineering ready**, **deployed collection ready**,
**research data ready** and **live trading ready** separately; unknown is pending.

Finish when all required local implementation is complete, relevant checks pass,
the end-to-end rehearsal and final bounded audit are recorded, deployment and
operation steps are concrete, and remaining external dependencies are handed off.
Then mark the goal **complete** using the session's goal lifecycle and stop
autonomous continuation. Do not wait two weeks, search for alpha, add optional
features, or start another general audit. Repeat checks only for changes,
failures or specific unresolved risks; test-count growth is not an objective.

For a genuine blocker, finish independent work, report the exact dependency and
use the supported blocked lifecycle when applicable. Do not poll indefinitely,
call unfinished engineering complete or claim deployed readiness without proof.

## Authority and concurrency

This authorizes local implementation, documentation, cleanup and coordination.
It adds no production deployment/migration/data-write, restart, purchase/provider
call, credential-read, signing, transaction-submission or funded-activation authority.
Prepare reviewable deployment work before identifying any remaining authorization.
Preserve earlier valid authorization and the running collector. Destructive
fixtures use `/tmp/peritus-test.lock` and only `peritus_test`.

The implementation session owns subsequent code/acceptance work. This coordinating
session edits only the goal and shared documentation handoff, without competing
with runtime edits or resetting the other session.
