# Metrics Engine

Responsibilities:

- Compute raw strategy metrics.
- Extract profit factor and trade count as the primary MT5 report metrics.
- Compute robust factor with `sqrt(trade_count) * (profit_factor - 1)`.
- Compute recent-window metrics.
- Compute edge decay scores on the risk-profile 0-100 scale.
- Compute drawdown deterioration scores on the risk-profile 0-100 scale.
- Compute trade-frequency change percentages against original validation cadence.
- Build parameter trait curves from sequential optimization sweeps.
- Build full-window monthly return series from XML Deals tables.
- Compute pairwise strategy monthly-return correlations.

Profitability scoring:

- Profit factor measures quality of returns.
- Trade count measures evidence size.
- Robust factor is the internal profitability ranking metric.
- Other metrics are diagnostic traits and do not decide profitability ranking.

Diagnostic traits:

- Win percentage.
- Buy/sell trade count comparison.
- Average and median hold time.
- Drawdown behavior.
- Profit concentration.
- Time-of-day and day-of-week distribution.
- Parameter value behavior across coarse sweeps.

Weekly monitoring score definitions:

- `edge_decay_score = max(0, min(100, 100 * (original_robust_factor - recent_robust_factor) / max(abs(original_robust_factor), 1)))`.
- `drawdown_deterioration_score = max(0, min(100, 100 * (recent_relative_drawdown_pct - original_relative_drawdown_pct) / max(original_relative_drawdown_pct, 1)))`.
- `trade_frequency_change_pct = 100 * (recent_trades_per_month - original_trades_per_month) / max(original_trades_per_month, 1)`.
- These are alert and review signals, not profitability ranking inputs.

Monthly return correlation:

- Build once when a strategy is uploaded to the database for review.
- Use the full backtest window from `2020.01.01` to the upload report end date.
- Compare the new strategy against every existing strategy with a stored monthly return series.
- Store each Pearson correlation as one canonical pair row.
- Use correlation as portfolio similarity context, not as standalone profitability proof.
