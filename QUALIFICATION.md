# Qualification and release contracts

Current reference, **30 October 2026**. Original batch selection, qualification,
release publication, daily revalidation and weekly handover are locally implemented
and tested. Production has no accepted funded strategy or active capital. Local
positive lifecycle fixtures establish mechanics, not actual strategy profitability,
provider/runtime trust or permission to activate. Operational prerequisites are
in [RUNBOOK.md](RUNBOOK.md); evidence is in [IMPLEMENTATION.md](IMPLEMENTATION.md).

## Original evidence and chronological gates

The evaluator consumes exact original records, never replacement model metrics or
dashboard summaries. The current numerical policy lives in
`config/research/policy.json` and [framework.md](framework.md).

| Stage | Required original evidence |
| --- | --- |
| Development | Fourteen usable audited UTC days; frozen config/source/dataset; complete archived counted study and numerical gate |
| Validation | Candidate/source frozen before seven actual future untouched UTC days; original commitment, evaluation release/report and verified artifacts |
| Calibration | Original fourteen development plus seven actual validation days, excluding any intervening gap; same shared trial allowance and complete robust study |
| Quote shadow | Finalist frozen/armed before three full future UTC days; original publication head/sequence, complete coverage/accounting and verified archive |
| Execution/operation | Every original quote use bound to its prospective, fresh, recomputed whole technical receipt, exact costs and complete original operation |
| Review/trials | Complete counted population, original failures/references/neighbours, source/report/review identities and both pre-freeze winner receipts |

Development requires SQN≥3 with at least 100 trades/20 mints; validation requires
SQN≥3/√2 with at least 50/10. Shadow requires at least 20/10 and positive net SOL
P&L. Required trade-day distribution, complete chronology, costs/stresses,
conservative retained inventory and strict drawdown below 40% remain mandatory.
No numerical pass establishes executable returns or current funded authority.

## Counted selection and immutable assessment

`research/batch_selection.py` considers all original counted v2 study centres,
mandatory references, failed/cancelled attempts and registered neighbours. Missing
unfinished work returns waiting; terminal failures stay nonwinners. Source,
dataset, window and risk/cost evidence must be comparable. A robust centre needs
its two counted ±5-minute neighbours, each with positive SQN and at least 80% of
the centre. An edge cannot invent an uncounted neighbour. At most ten shared
configurations count across development/calibration; retries never reset them.

One immutable decision per batch/stage precedes the future validation/finalist
commitment. A different named candidate returns the original selected winner
without consuming a new window. Selection/freeze share their population locks;
late receipts cannot upgrade a candidate to preselected evidence. Standalone
exploratory replays cannot replace the required complete study winner.

`research/qualification.py` loads original archived evidence and the accepted
shadow execution receipt, preserving missing/failed reasons. Missing evidence is
insufficient; contradictory evidence rejects. A loader/integrity failure publishes
no financial verdict. `strategy_qualification` records one original verdict per
published shadow book/finalist. Lost reply, restart, code change or restore returns
that verdict; later favourable quotes cannot overwrite it or reset exposed dates.
Do not assess prematurely expecting to replace an insufficient result.

A positive original assessment can establish `qualification_eligible`; all
assessment/release records retain `trading_authorized=false`. Original execution
uses are checked at their use clocks. Later review pause/expiry prevents new use
without rewriting earlier valid evidence. Later protection exits cannot improve
the original experimental period result.

## Release, daily eligibility and weekly adoption

`research/releases.py` binds the qualified assessment, exact configuration,
source/dependencies, actual calendar, full trial/gate/review history, SOL allocation
policy and operation/depth/cost limits into an immutable release manifest. Preparing
or publishing it does not deploy source, activate capital, clear stops or sign.

Administrator publication writes exact `manifest.json` and `source.tar.gz` under
`/var/lib/peritus/releases/RELEASE_UUID`, outside agent-writable scratch. Directories
are 0555, files 0444, and the hierarchy is root-owned. Existing bytes are verified,
not merged/repaired. Missing source needs exact verified hydration; corrupt
originals remain for inspection. Database manifests and original archives support
reconstruction without changing the release identity.

`research/revalidation.py` evaluates fixed released rules over seven completed UTC
days, with causal warmup and a recent-three-day confirmation from that same book.
It is not new search or untouched validation. Original source/input/result/archive
identity, shared technical attempts and once-only publication survive restore.
Mandatory stress returns, coverage/SQN/distribution, reconciled daily closes and
conservative inventory/drawdown gates all apply. A new missing/stale/failed day
cannot fall back to an older pass or erase an idea's permanent history.

Maintenance considers the full immutable release library, not the dashboard's
bounded list. Weekly comparison requires common audited native inputs, UTC dates,
source/policy and SOL risk/cost budget. It keeps SQN/comparability/recent-return/
stress/hysteresis and actual switching-cost gates. The Monday review waits for its
03:20 UTC boundary and current jobs; incomplete work cannot seal an empty decision.
Owner adoption additionally requires the exact approved envelope, fresh restricted
flat account and original full-library selection. One immutable weekly allowance
survives concurrency/restart/restore. Risk stops, peaks, failure counts, capital
and source authority remain intact; adoption itself does not activate execution.
See [TRANSACTIONS.md](TRANSACTIONS.md#owner-actions-and-independent-execution).

## Commands and display boundary

Only after a compatible reviewed rollout and required enablement/preflights, the
bounded key-free evaluator procedure can run:

```text
peritus qualify-strategy ORIGINAL_SHADOW_BOOK_UUID
peritus prepare-strategy-release ORIGINAL_SHADOW_BOOK_UUID
```

The administrator can separately publish an already eligible original record:

```text
sudo /opt/peritus/app/.venv/bin/peritus publish-strategy-release RELEASE_UUID
```

These examples grant no deployment, spend or funded authority. Do not bypass
permanent guards, inject synthetic accepted receipts, alter verdicts, reverse
migrations or reset a ledger. Destructive fixtures run only in serialized
`peritus_test` with disposable workspace scratch, as specified in RUNBOOK.

Migrations071/107 and `web/workspace.py` provide bounded published display and
recorded-account views. Dashboard counts are original assessments/releases, not
the currently eligible full library. Summaries and simulations are not evaluator,
signer or activation inputs. Sealed private results stay sealed; page loads do
not compute qualification. Original reports, source hashes and versioned readers
remain available after cache eviction and supported restore.
