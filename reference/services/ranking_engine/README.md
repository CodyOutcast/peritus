# Ranking Engine

Responsibilities:

- Rank active strategies.
- Rank under-review strategies.
- Compare active and under-review strategies.
- Score replacement suitability.
- Produce inputs for sub-in/sub-out reports.

Primary ranking metric:

```text
robust_factor = sqrt(trade_count) * (profit_factor - 1)
```

Rules:

- Rank strategies and parameter candidates by robust factor.
- For parameter candidates, prefer stable coarse-sweep regions over isolated robust-factor peaks.
- Use full-window robust factor for standalone quality.
- Use recent-window robust factor for recent performance.
- Use PF and trade count as the only direct profitability inputs.
- Use win percentage, buy/sell trade balance, average hold time, drawdown behavior, and timing distributions as diagnostic traits only.
