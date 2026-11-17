# Evaluation Pipeline Rules

The evaluation process is intentionally simple.

## 0. Source Correctness Gate

Before any broad-characterization run:

- Source must pass the clean-template style gate: compact identity header, no copied template context or banner comments, no `INVALID_HANDLE` boilerplate, direct unchecked `Copy*()` calls, compact `OnTick()`, and bounded source/comment size.
- MetaEditor compilation must report exactly zero errors and zero warnings.
- Deterministic MQL5 API validation must confirm supported function signatures, parameter order/types, return semantics, and indicator buffer indexes against official MetaQuotes documentation.
- DeepSeek must independently review the complete source and confirm the implemented behavior matches the declared strategy rules, filters, direction policy, timing, exits, risk sizing, and order/position handling.
- Every warning or unresolved semantic uncertainty blocks testing and triggers bounded source repair followed by the complete verification sequence again.
- Persist verification against the exact source SHA-256. A changed hash has no inherited approval.
- Backtest performance cannot override a failed source-correctness gate.

## 1. Broad Characterization

Purpose: understand a backbone strategy and find asset/timeframe conditions worth deeper work.

Window:

- `2020.01.01` to `2025.01.01`.

Inputs:

- The complete generated strategy, including its initial 0 to 2 filters.
- Default parameters.
- Default parameters may differ by asset/timeframe condition when the difference is justified by strategy knowledge.
- Initial scout cells are selected from the candidate's declared `transferability_scope`.
- Broader scopes use small capped scout baskets; they do not imply full-matrix testing or promotion of untested conditions.
- New research plans define representative initial conditions before results are known. Run each of those independent tests even when the first fails. The plan's explicit applicability replaces coarse legacy scope restrictions for planned candidates; legacy candidates retain the existing rules.
- Persist every planned attempt against the frozen source hash. Resume unfinished cells through the existing work queue, skip completed cells, and bound total attempts by the initial-scout plus expansion allowance, with at most two attempts per cell. Technical failures and unusable metrics leave incomplete research evidence.
- Additional planned follow-ups require promising observed evidence and must preserve session/timeframe semantics through verified logic and declared thesis-input defaults. Do not loosen condition promotion gates.
- Report plan completion separately from condition rejection. `no_support_within_plan` means no approved condition was found among the tested implementation/conditions; it does not reject all possible implementations of the original thesis. Retain a scoped research-note summary even when the ordinary weak-reject lesson policy would skip a lesson.

Condition approval threshold:

- Profit factor >= 1.1.
- Total trades >= 400.

The trade-count floor is a hard promotion gate. A condition with fewer than 400 trades must not be approved from broad characterization even if its robust factor is high.

Condition means one asset/timeframe pair, such as `XAUUSD_M15`.

Trait metrics to study:

- Robust factor.
- Average and median hold time.
- Win percentage.
- Buy/sell trade count comparison.
- Trade distribution by time.
- Drawdown behavior.
- Profit concentration.

Trait metrics explain the strategy and guide improvements. They do not replace PF, trade count, and robust factor for profitability evaluation.

## 2. In-Sample Optimization and Filters

Purpose: test the potential of every approved broad-characterization condition.

Window:

- `2020.01.01` to `2025.01.01`.

Scope:

- Run this step for every approved condition from broad characterization.
- Do not test only the single best broad-characterization condition.
- Optimize approved tunable parameters.
- Use sequential coarse sweeps instead of full Cartesian-product optimization.
- Test independent parameters one at a time.
- Test parameter groups together only when the parameters are coupled by the strategy thesis.
- Choose logical ranges and coarse steps from observed traits.
- Store parameter search plans and trait curves.
- The generated strategy may already contain 0 to 2 intuitive filters.
- Treat small broad-stage filter perturbations as diagnostic sensitivity checks only; deliberate filter selection belongs to optimization.

Ranking:

- First discard parameter/filter candidates that fail the promotion gates below.
- Rank the remaining eligible candidates by robust factor.
- Formula: `robust_factor = sqrt(trade_count) * (profit_factor - 1)`.

Pass threshold:

- Best candidate profit factor >= 1.3.
- Best candidate total trades >= 400.
- Relative drawdown must not exceed the active risk profile's `max_relative_drawdown_pct`.

If no condition satisfies all pass requirements, the strategy does not continue to forward testing.

The total-trade floor is a hard promotion gate during optimization. A candidate with fewer than 400 trades must not be selected as the optimized winner or used to advance to forward testing, even if its profit factor creates a very high robust factor.

These risk gates are guardrails, not profitability scores. Among candidates that pass the hard gates, robust factor is still the main ranking metric. Drawdown and trade count prevent fragile candidates from being promoted.

## 3. Forward Test

Purpose: verify the best in-sample conditions on unseen recent data.

Window:

- `2025.01.01` to weekly current date.
- The weekly current date is updated once per weekly refresh cycle.

Selection:

- From the in-sample-passed conditions, keep at most one condition per asset.
- For each asset, choose the timeframe/condition with the highest in-sample robust factor.
- Example: if `XAUUSD_M15` and `XAUUSD_M30` both pass, forward test only the stronger XAUUSD condition.
- A different asset can still be tested, such as `BTCUSD_M15`.

Pass threshold:

- Forward-test profit factor >= 1.3.

Forward-test trade count and traits are diagnostic context, not hard pass thresholds.

## 4. Final Re-Optimization and Storage

Purpose: produce final human-review `.mq5` files for approved strategy conditions.

Window:

- `2020.01.01` to weekly current date.

Scope:

- Run a bounded local coordinate re-optimization around the forward-approved parameters on the full available window.
- Re-optimize only approved thesis parameters and filter thresholds; keep fixed and risk inputs unchanged.
- Require a fresh full-window confirmation run using the selected parameter combination before storage.
- Re-run the complete source-correctness gate on the exact final source, including rewritten input defaults, before confirmation and canonical storage.
- Store one final `.mq5` file per approved condition.
- Re-check the active risk profile's drawdown guardrails before storage.

File naming:

```text
<StrategyName>_<Asset>_<Timeframe>.mq5
```

Example:

```text
ORBClassic_XAUUSD_M15.mq5
```

Parameter handling:

- Optimized tunable parameters remain visible as `input` values at the top of the EA.
- The final `.mq5` sets the optimized values as the input defaults.
- Fixed standard parameters remain `const` or local constants.

Storage:

- Temporary research `.mq5` files may be used during exploration.
- Only final approved per-condition `.mq5` files are stored as review-ready strategy artifacts.
- Store final source hash, optimized parameters, condition metrics, and trait diagnostics in PostgreSQL.
- Store final `.mq5`, parsed reports, charts, and review bundle in Tencent COS.

## 5. Near-Miss Learning and Variants

Purpose: preserve useful alpha evidence instead of discarding strategies that nearly pass.

Near-miss examples:

- Broad characterization passed and optimization remained meaningfully profitable with enough trades, but missed the in-sample profit-factor threshold.
- Broad characterization or optimization produced a candidate near the trade-count floor, such as about 320 trades, with meaningful profit factor and positive robust factor, but did not reach the 400-trade promotion gate.
- In-sample optimization passed, but forward-test profit factor missed the threshold while remaining meaningfully profitable.
- Forward test passed, but final full-window re-check failed one risk or stability gate.

Behavior:

- Store a lesson with the exact strategy id, variant id, condition id, metrics, run evidence, and rejection reason.
- Store sub-400-trade evidence only as diagnostic or near-miss memory. Do not let a low-sample high-PF spike become the selected optimized candidate.
- Future idea generation should query memory before authoring and use these lessons to avoid repeated weak variants.
- Routine broad-characterization failures should remain normal run/condition evidence. Promote broad rejects into lesson memory only when they are near threshold, structurally informative, or useful for duplicate-alpha avoidance.
- A bounded refinement may create the next variant under the same strategy id, such as `V2` after `V1`.
- Refinement variants must preserve the core alpha thesis and change only bounded tunable defaults, timing/session choices, or up to two simple filters.
- Refinement variants must run through broad characterization again before optimization or forward testing.
- Do not keep refining indefinitely; stop at the configured variant cap and leave the evidence for human review.
