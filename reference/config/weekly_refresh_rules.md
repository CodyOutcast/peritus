# Weekly Refresh Rules

- Newly executed refreshes use the `10k_v1` standard with a 10000 initial balance.
- Never backfill or compare a `10k_v1` refresh with parsed evidence from a different initial deposit or test-standard version.
- The first `10k_v1` snapshot for a strategy is the new monitoring baseline; historical 1000-balance snapshots remain append-only legacy evidence and do not produce cross-standard decay deltas.

Weekly refresh keeps portfolio-visible strategy metrics current.

## Scope

- Re-run all statuses except `candidate` and `rejected`.
- Use configured symbol/timeframe pairs for each strategy.
- Append new metric snapshots; never overwrite history.
- Store XML only for raw weekly reports.
- Store one replaceable `weekly_performance_xml` slot per strategy.
- Replace that XML slot each week.
- Do not store weekly HTML reports.

## Recent Windows

- 3 months
- 6 months
- 12 months

## Profitability Score

- Extract profit factor for every refreshed window.
- Extract total trade count for every refreshed window.
- Compute robust factor for every refreshed window.
- Formula: `robust_factor = sqrt(trade_count) * (profit_factor - 1)`.
- Rank refreshed strategies by robust factor.

## Decay Signals

- Profit factor drift.
- Robust factor drift.
- Max drawdown deterioration.
- Drawdown duration deterioration.
- Trade frequency collapse.
- Equity slope deterioration.
- Current metrics below original validation metrics.

## Alert Thresholds

Use the active risk profile for alert thresholds:

- `edge_decay_score = max(0, min(100, 100 * (original_robust_factor - recent_robust_factor) / max(abs(original_robust_factor), 1)))`.
- `drawdown_deterioration_score = max(0, min(100, 100 * (recent_relative_drawdown_pct - original_relative_drawdown_pct) / max(original_relative_drawdown_pct, 1)))`.
- `trade_frequency_change_pct = 100 * (recent_trades_per_month - original_trades_per_month) / max(original_trades_per_month, 1)`.
- `edge_decay_alert_threshold`: flag a strategy when the 0-100 edge-decay score reaches this value.
- `drawdown_deterioration_alert_threshold`: flag a strategy when the 0-100 drawdown-deterioration score reaches this value.
- `trade_frequency_drop_alert_pct`: flag a strategy when `trade_frequency_change_pct <= -trade_frequency_drop_alert_pct`.

These thresholds create warnings and sub-in/sub-out recommendations. They do not directly change lifecycle status or real portfolio exposure.

## Output

- Refreshed strategy ranking.
- Active-vs-under-review comparison.
- Sub-in/sub-out report for manual decision-making.
- Trait diagnostics for strategy improvement, including win percentage, buy/sell trade count comparison, average hold time, and timing distributions.
