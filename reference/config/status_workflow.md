# Strategy Status Workflow

The agent tracks strategy lifecycle status. The human operator controls real portfolio changes.

## Statuses

- `candidate`: generated and under automated research.
- `under_review`: passed automated research, has a review-ready `.mq5` bundle, and its exact canonical source hash passed zero-warning compilation, deterministic MQL5 API validation, and independent DeepSeek semantic review.
- `standby`: passed automated research and available for human use.
- `active`: human says the strategy is currently used in the real portfolio.
- `watchlist`: interesting but not ready.
- `retired`: no longer suitable.
- `rejected`: failed research or human review.

An operator rejection closes every unfinished or review-ready condition of that strategy (`broad_candidate`, `broad_approved`, `optimized_passed`, `forward_passed`, and `stored_for_review`) in the same transaction as the strategy decision. Existing rejected conditions stay unchanged. Keep metrics, source artifacts, and prior-stage evidence; record each changed condition's actual previous status in the operator workflow event. Closing queued work honors the human decision and does not reinterpret a passing backtest as an empirical failure.

## Human-Controlled Statuses

The agent requires human approval to set these statuses directly:

- `active`
- `standby`
- `watchlist`
- `retired`

The agent may recommend `standby` or `watchlist`, but lifecycle reconciliation preserves those states once a human assigns them.

Exception: portfolio membership sync may automatically flip eligible individual component strategies and selected asset results between `standby` and `active`. Only membership in an active `portfolio_ea` wrapper's current variant counts; bound memberships identify the exact selected asset result. A component returns to `standby` when no qualifying active portfolio still uses it. Creation, completed rebalancing, and portfolio status decisions run the sync in the same database transaction. Permanent deletion must capture the affected component IDs before deleting membership rows and sync those IDs before commit. Ordinary reconciliation and deactivation preserve review/watchlist decisions. Explicit portfolio activation, creation, and completed rebalancing also activate `under_review` and `watchlist` results in that portfolio's enabled current slots, with the exact condition, variant, asset, and timeframe verified; the corresponding nonterminal parent strategy becomes active as well. This override is scoped to the activated portfolio, and never revives `retired`, `rejected`, or research-stopped components. No periodic status-sync job is configured.

## Agent-Controlled Automatic Statuses

- `under_review`
- `rejected`

## Condition Stages

The lifecycle status stays `candidate` while automated condition work is still running.
Detailed stage context lives in `strategy_condition.status`:

- `broad_approved`: ready for in-sample optimization.
- `optimized_passed`: ready for forward testing.
- `forward_passed`: ready for final full-window re-check and review storage.
- `stored_for_review`: final `.mq5` and review bundle were stored only after the exact final source hash passed the mandatory source-correctness gate.
- `rejected`: the automated workflow rejected this condition.

Near-miss refinements use variant names such as `V2` and `V3` under the same strategy id. They may be triggered by current optimization/forward/final rejects or by historical rejected conditions that still have strong evidence and no child variant. They do not become `under_review` until a final review-ready `.mq5` bundle exists.

## Portfolio Rule

The agent never changes the real account. It only produces evidence and recommendations.
