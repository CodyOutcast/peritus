# Parameter Tuning Rules

The agent must classify every strategy parameter before writing `.mq5`.

The goal is to optimize only parameters that explain the strategy thesis or filter efficiency. Do not expose every number as an input.

## Parameter Classes

### Tunable Thesis Parameters

Expose as `input` because these parameters define the backbone idea or help measure factor significance:

- Entry hour, entry minute, entry window start, and entry window end.
- Exit hour, exit minute, maximum holding bars, and time-stop settings.
- Opening range length, breakout lookback, mean-reversion lookback, session window length, and other backbone context windows.
- Backbone thresholds whose value is part of the thesis, such as range expansion ratio, distance from high/low as a percentage of price or ATR multiple, ATR expansion ratio, or candle body ratio.
- Stop-loss distance when it is part of the strategy behavior.
- Minimum pending-order distance when it materially changes breakout execution quality, preferably expressed as a percentage of price or ATR multiple rather than raw points.

### Tunable Filter Thresholds

Expose as `input` because these parameters measure whether a filter efficiently removes poor trades:

- RSI threshold, such as `RSI(14) > 60`.
- ADX threshold, such as `ADX(14) > 25`.
- ATR ratio threshold, such as `ATR(10) / ATR(50) > 1`.
- Price-distance threshold expressed as percent of price, ATR multiple, range ratio, or another local normalization.
- Volatility expansion or compression threshold.
- Spread or execution-cost threshold expressed as spread divided by price, spread divided by ATR, or another scale-aware measure.

Filter threshold optimization must store trade-count reduction, profit-factor improvement, drawdown improvement, and threshold stability.

Raw point, pip, absolute price-distance, or absolute ATR-value inputs are not preferred for future strategies because they usually do not transfer across assets, quote precision, price levels, or timeframes. They may be tunable only when the strategy is explicitly condition-specific or the input represents a broker execution constraint; the parameter manifest must document that rationale.

### Fixed Standard Parameters

Keep as `const` or hardcoded local values because tuning them usually adds overfitting without explaining the strategy:

- RSI period when RSI is only a filter. Use `14`.
- ADX period when ADX is only a filter. Use `14`.
- ATR periods when ATR is used as a standard fast/slow volatility context. Use `10` and `50` unless the strategy thesis depends on these periods.
- EMA periods used as standard market structure context, such as `50` and `200`, unless crossover timing is the backbone thesis.
- Price source for standard indicators. Use `PRICE_CLOSE`.
- Magic number and strategy comment.
- Broker and data-policy assumptions.
- Helper function mechanics.

### Risk and Execution Inputs

Expose as `input`, but do not treat as edge-discovery optimization unless the research objective says so:

- `RiskPercent`.
- `StopLossPercent`.
- Order expiration behavior.

Risk inputs support testing and account sizing. They are not proof that the strategy has edge.

Use percentage notation for visible risk inputs:

- `1.0` means 1%.
- `2.0` means 2%.
- Convert to internal fractions only inside execution math.

`RiskPercent` and `StopLossPercent` are the standard risk inputs for future EAs. `RiskPercent` controls account risk per trade; `StopLossPercent` controls stop-loss distance from entry.

Example:

- `RiskPercent = 1.0` risks 1% of account balance.
- `StopLossPercent = 2.0` places the stop loss 2% away from entry.
- Buy stop loss: `entry * (1.0 - StopLossPercent / 100.0)`.
- Sell stop loss: `entry * (1.0 + StopLossPercent / 100.0)`.

Do not expose legacy `RiskStopFraction`, `RiskFraction`, or `StopLossFraction` inputs in future strategies.

Do not use an arbitrary fixed-lot fallback for normal execution. Preserve the exact canonical `CalculateLotsByRisk()` broker-minimum floor (`MathMax(lots, minLot)`) after valid risk sizing and volume normalization. If sizing cannot be calculated from stop-loss distance and symbol metadata, skip the order.

Risk-sizing diagnostic path:

- If an otherwise eligible optimization result fails only relative drawdown, the agent may create a bounded variant that changes only risk/exposure mechanics.
- The bounded variant may adjust `RiskPercent` and `StopLossPercent` independently.
- `RiskPercent` controls account risk used by lot sizing. `StopLossPercent` controls stop-loss distance from entry.
- Use this split to respect strategy traits: frequent stop-out behavior usually calls for smaller account risk relative to stop distance; final-safety-net stops may justify a higher risk-to-stop ratio.
- Keep the split clean: either `RiskPercent / StopLossPercent` or its inverse must land on a 0.5-step ratio grid, such as `0.5`, `1.0`, `1.5`, or `4.0`. Example: `RiskPercent = 0.5` and `StopLossPercent = 2.0` is valid because stop-to-risk is `4.0`.
- Mark the parameter manifest with `risk_sizing_near_miss: true`, `risk_stop_mode: "split_percent_risk_stop"`, `risk_execution_inputs: ["RiskPercent", "StopLossPercent"]`, and the chosen `risk_to_stop_loss_ratio`.
- Treat the result as diagnostic until it passes the normal broad, optimization, and forward gates. If lower risk still fails drawdown, PF, or trade count, reject the strategy as unstable rather than repeatedly reshaping the alpha.

## Authoring Rule

Every generated `.mq5` header must include a parameter manifest with:

- Tunable thesis parameters.
- Tunable filter thresholds.
- Fixed standard parameters.
- Risk and execution inputs.
- Reason each tunable parameter is allowed to be optimized.
- Reason each fixed parameter is not tunable.

## Optimization Rule

Optimization plans must not include fixed standard parameters.

Example:

- Good: optimize `EntryStartHour`, `ExitHour`, and `RsiThreshold`.
- Bad: optimize `RsiPeriod` when RSI is only a filter.

If a normally fixed parameter becomes tunable, the agent must explain why the strategy thesis depends on that parameter.

## Sequential Search Rule

Do not optimize every possible parameter combination.

The agent must build a parameter search plan before running optimization:

- Mark each tunable parameter as independent or coupled.
- Test independent parameters one at a time.
- Test coupled parameters together only when the strategy thesis requires their interaction.
- Choose a temporary best value after each sweep.
- Temporary best values must satisfy the current stage's hard promotion gates before robust factor ranking is applied.
- If no value satisfies the gates, keep the previous value and preserve the strongest near-miss as diagnostic evidence instead of steering the search toward a low-trade-count spike.
- A drawdown-only failure with sufficient PF/trades should be preserved as risk-sizing diagnostic evidence; ordinary thesis/filter sweeps should not treat it as a passing optimized value.
- Revisit earlier temporary choices after later parameters or filters change the trade set.
- End with a small local check around the selected values.
- Store each sweep as a parameter trait curve.

Parameter trait curves must include:

- Tested values.
- Profit factor.
- Trade count.
- Robust factor.
- Percentage of trades removed when the parameter is a filter.
- Buy/sell trade count comparison.
- Average or median hold time when relevant.
- Notes explaining why the selected value is efficient.

Search ranges must be logical and coarse:

- Use observed traits to choose ranges.
- Use large steps that show the factor shape.
- Avoid dense grids that fit noise.
- Use ranges that remove most trades only when the strategy thesis explicitly requires rare trades.

Examples:

- If `RsiThreshold = 70` removes 90% of trades, shift the search lower instead of expanding a dense grid around 70.
- Test `RsiThreshold` from 30 to 50 at step 5 when that range better preserves samples.
- When an existing bounded stop-loss diagnostic is justified, include its recorded starting `StopLossPercent`; never clamp a BTC 5% baseline down to the historical 0.5%-3% example range. This default update does not add a stop-loss search to ordinary research or change account-risk sizing.
