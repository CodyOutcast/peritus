# MQL5 Strategy Coding Style

This style is derived from `sample1.mq5` through `sample5.mq5`.

The preferred strategy style is simple, one-file, readable, and close to raw MQL5. Future generated strategies should feel like a cleaned-up version of these samples, not like a framework-heavy library.

## Core Style

- One strategy per `.mq5` file.
- One simple backbone idea per strategy.
- Prefer CTA-style ideas classified into exactly one canonical family: `momentum`, `trend following`, `mean reversion`, `breakout`, or `volatility`.
- Do not write grid, martingale, pair-trading, stat-arbitrage, cointegration, or spread strategies.
- Do not combine multiple strategy families, mode switches, or strategy selectors in one `.mq5`.
- The complete entry and exit logic must fit in one sentence.
- Default buy and sell rules must be symmetric overall.
- Use mirrored directional conditions, such as `RSI(14) > RsiThreshold` for buy and `RSI(14) < 100.0 - RsiThreshold` for sell.
- Exception: strategies intended for `US500`, `US30`, or `USTEC` may be long-only when the thesis explicitly documents the US equity-index long-side bias. These strategies must be simpler than symmetric strategies and use no more than 1 filter.
- Keep `OnTick()` short. It should orchestrate the bar gate, time gate, exit logic, signal logic, filters, and execution.
- `OnTick()` must return immediately unless `IsNewBar()` is true.
- Strategy logic must calculate once per completed bar on `PERIOD_CURRENT`.
- Do not calculate entries, exits, filters, or trailing behavior on every tick.
- Do not use tick-driven logic because tick streams vary by broker.
- Scheduled entry, exit, order-placement, and cleanup triggers must be threshold-based: run on the first available tick/bar at or after the target server time, and track per-trigger `lastExecution` state so each target runs once.
- Do not use exact-minute equality triggers such as `currentMinute == targetMinute`, `CurrentServerMinutes() == targetMinutes`, or `now.min == ExitMinute`.
- Put reusable mechanics into helper functions below `OnTick()`.
- Use `CTrade trade;` from `<Trade/Trade.mqh>`.
- Use `_Symbol` and `PERIOD_CURRENT` throughout the strategy.
- Approximate higher-timeframe context with longer periods on `PERIOD_CURRENT`; do not hardcode alternate timeframe calls.
- Use `TimeTradeServer()` for all time logic.
- Use broker-provided MQL5 price and time data only.
- Do not use volume data, external data, machine learning, news, sentiment, or calendar feeds.
- Do not use `iCustom()` or any separately installed custom-indicator `.ex5`; keep the EA self-contained.

## Standard File Layout

Use this order:

1. Include and trade object.
2. Header comment with strategy identity and human-readable rules.
3. Constants.
4. Inputs grouped by schedule, risk, backbone, filter thresholds, and execution.
5. Global state and indicator handles.
6. `OnInit()`.
7. `OnDeinit()`.
8. `OnTick()`.
9. Strategy-specific signal functions.
10. Strategy-specific filter functions.
11. Execution helpers.
12. Position and order helpers.
13. Risk and lot-size helpers.
14. Time helpers.
15. Indicator buffer helpers.

## Final File Naming

Temporary research files may use working names during evaluation.

Final approved files use:

```text
<StrategyName>_<Asset>_<Timeframe>.mq5
```

The final file sets optimized tunable values as the visible `input` defaults at the top of the EA.

## Naming

- Constants: `Magic`, `StrategyComment`.
- Inputs: PascalCase, such as `RiskPercent`, `StopLossPercent`, `EntryHour`, `ExitHour`, `RsiThreshold`.
- Indicator handles: `handleRsi`, `handleAtrFast`, `handleAtrSlow`, `handleAdx`, `handleMaFast`.
- State variables: `lastBarTime`.
- Functions: verb-first PascalCase, such as `ExecuteBuyMarket`, `CloseStrategyPositions`, `IsServerTimeInWindow`.
- Direction enum: `SIGNAL_NONE`, `SIGNAL_BUY`, `SIGNAL_SELL`.

## Compact Source Header

Each `.mq5` starts with only:

- Strategy ID.
- Variant ID.
- Strategy name.
- Strategy family.
- Intended asset.
- Intended timeframe.
- One-sentence rule.

Detailed backbone rules, filter rationale, parameter manifests, broker assumptions, and research context belong in `metadata.json` and workflow evidence. The large explanatory material associated with the template is context for the authoring agent only; never copy it into generated source.

## OnTick Pattern

`OnTick()` should follow this shape:

```text
if not new bar: return
if scheduled exit target has elapsed and was not already handled: close strategy exposure
if entry time is false: return
if strategy exposure already exists: return
signal = backbone signal
if signal is none: return
if filters fail: return
execute buy or sell with stop loss and zero take profit
```

This pattern keeps strategies easy to read, easy to backtest, and easy to review manually.

The new-bar gate is mandatory. All strategy decisions use completed-bar data on the current timeframe unless a human explicitly approves a rare exception.

## Single Strategy Scope

Each `.mq5` must implement one specific strategy idea.

Allowed:

- One backbone strategy with 0 to 2 filters.
- One market-entry implementation or one pending-order implementation.
- One clear lifecycle for entries, exits, and cleanup.

Rejected:

- A switch between unrelated strategy families.
- A file that contains several independent backbones and chooses among them.
- Grid or martingale logic.
- Pair trading, stat-arbitrage, cointegration, and spread logic.
- Portfolio-level multi-leg execution logic.
- Asset-specific directional rules based on known historical trend behavior.
- Buy and sell branches that use different ideas.

## Multi-Timeframe and Multi-Symbol Context

Use `PERIOD_CURRENT` only.

Allowed:

- Longer lookbacks on `PERIOD_CURRENT` to approximate higher-timeframe context.
- Simple broker-price context from another supported symbol, such as BTCUSD or XAUUSD, when it is used only as a filter.

Rejected:

- Hardcoded alternate timeframe calls such as `PERIOD_H1` or `PERIOD_H4`.
- Pair trading or spread execution.
- Multi-symbol strategies that require linked orders across symbols.
- Portfolio optimizer logic inside an EA.

## Direction Policy

The default policy is long/short symmetry: the buy and sell sides must be mirrored versions of the same idea.

Examples:

- Oscillator momentum filter: buy uses `RSI(14) > RsiThreshold`; sell uses `RSI(14) < 100.0 - RsiThreshold`.
- Range breakout: buy breaks above range high; sell breaks below range low.
- Moving average state: buy requires price above the average; sell requires price below the average.
- Stop loss: buy stop is below entry by the same method that sell stop is above entry.
- Time exits: buy and sell use the same exit time rule.

This avoids lookahead bias from knowing that a specific asset historically trended more in one direction.

Allowed exception:

- `US500`, `US30`, and `USTEC` strategies may trade long only when the thesis explicitly relies on broad US equity-index long-side behavior.
- Long-only index strategies must use one clear long trigger, one clear exit, no short-entry branch, no take profit, and no more than 1 filter.
- Prefer 0 filters for the first broad-characterization version; add at most 1 intuitive filter only if it is central to the thesis.
- Do not create short-only strategies.
- Do not create long-only strategies for other assets unless a future human instruction explicitly approves a new exception.

## Reusable Helper Set

Future strategies should reuse the applicable helper concepts below. Time helpers belong only in strategies whose declared thesis or safety rules actually use server time:

- `IsNewBar()`
- `CurrentServerMinutes()`
- `IsServerTimeAtOrAfter()`
- `IsServerTimeInWindow()`
- `ServerDayStart()`
- `ReadLatestCompletedServerSessionRange()`
- `ShouldRunDailySchedule()`
- `HasStrategyExposure()`
- `CloseStrategyPositions()`
- `DeleteStrategyOrders()`
- `CloseStrategyPositionsAndOrders()`
- `CalculateLotsByRisk()`
- `ExecuteBuyMarket()`
- `ExecuteSellMarket()`
- `ExecuteBuyStop()`
- `ExecuteSellStop()`
- `ReadIndicatorValue()`

## Entry Styles

Market entry style:

- Use when the signal is valid at the close of a completed candle.
- Execute at current bid/ask.
- Stop loss is a percent distance from entry price.
- Take profit must be zero.

Pending breakout style:

- Use when the backbone is a breakout level, opening range, or range expansion rule.
- Place mirrored buy-stop and sell-stop orders only as one one-cancels-other breakout entry mechanism; cancel the unfilled sibling immediately after either order fills and never hold opposing live positions.
- For an approved `US500`/`US30`/`USTEC` long-only breakout, place only the buy-side order and keep the remaining logic simpler than the symmetric pending-order form.
- Use minimum pending distance checks.
- Normalize pending entry and stop prices to `SYMBOL_TRADE_TICK_SIZE` in the conservative direction, then validate them against `SYMBOL_TRADE_STOPS_LEVEL * SYMBOL_POINT`.
- Skip invalid order geometry rather than moving a strategy's requested entry to force broker acceptance. A broker-reported zero stop level remains zero; do not invent a fallback distance.
- Delete stale strategy orders at the rule-defined exit time.
- Take profit must be zero.

## Indicator Use

- Create indicator handles in `OnInit()`.
- Release indicator handles in `OnDeinit()`.
- Read the latest completed candle or indicator value with source shift/start position `1`, the prior completed value with `2`, and so on. Source position `0` is forbidden for strategy decisions.
- Assign handles directly without `INVALID_HANDLE` guard boilerplate.
- Use the canonical `ReadIndicatorValue()` helper for one-value indicator reads. Call direct multi-value `CopyBuffer()` and other `Copy*()` functions into small fixed arrays without wrapping them in `if` statements, returning early from their return value, or storing copy return codes.
- `values[0]` is a destination index, not a source-bar selector. `CopyBuffer(handle, buffer, 1, 1, values)` correctly places the completed-bar value in `values[0]`.
- Multi-value `CopyBuffer()` copies the oldest requested element to the start of physical array memory regardless of the target array's series flag; code must make that mapping explicit.
- Only canonical `IsNewBar()` may read `iTime(_Symbol, PERIOD_CURRENT, 0)`. No signal, filter, exit, or trailing calculation may request source position `0`.
- Preserve time-selected anchor shifts. In a price helper, use `if(shift < 1) return 0.0;` immediately before the read and skip decisions when the anchor is unavailable; never clamp an `iBarShift` result to a different reference bar.
- Correct MQL5 signatures, parameter order, buffer indexes, and shifts remain mandatory.
- Use built-in indicator handles or small calculations implemented in the same EA; never depend on `iCustom()`.
- Use no more indicators than the rule needs.
- Filters are limited to 0 to 2 and must be intuitive.
- Keep standard filter periods fixed. Use RSI(14), ADX(14), ATR(10), ATR(50), and `PRICE_CLOSE` unless the strategy thesis explicitly depends on changing them.
- Expose filter thresholds as `input` values when they are used to test filter efficiency.

## Parameter Policy

Follow `config/parameter_tuning_rules.md`.

Use `input` for:

- Entry and exit timing.
- Backbone context windows and thresholds that define the thesis.
- Filter thresholds that test whether a filter improves trade selection.
- Risk and execution settings used for testing.

Use `const` or local constants for:

- Standard indicator periods used only as filters.
- Indicator price source.
- Magic number and strategy comment.
- Helper mechanics.

Do not tune parameters simply because they exist in MQL5. Tune parameters only when changing them teaches something about the strategy thesis or filter efficiency.

## Risk and Exposure

- Every trade must have a stop loss.
- Every strategy must use a `CalculateLotsByRisk()` helper based on account balance, tick size, tick value, lot step, and stop-loss distance.
- Use percentage notation for visible risk and stop-loss inputs: `1.0` means 1%.
- Use `RiskPercent` for account risk per trade and `StopLossPercent` for stop-loss distance from entry.
- Buy stop loss is `entry * (1.0 - StopLossPercent / 100.0)`.
- Sell stop loss is `entry * (1.0 + StopLossPercent / 100.0)`.
- Lot size is calculated with `AccountInfoDouble(ACCOUNT_BALANCE) * (RiskPercent / 100.0)`.
- Keep either `RiskPercent / StopLossPercent` or its inverse on a 0.5-step ratio grid such as `0.5`, `1.0`, `1.5`, or `4.0`.
- Do not expose legacy `RiskStopFraction`, `RiskFraction`, or `StopLossFraction` inputs in future strategies.
- Reject `RiskPercent <= 0` and `StopLossPercent <= 0` in `OnInit()`.
- Do not use fixed-lot fallback for normal execution.
- Preserve the exact canonical `CalculateLotsByRisk()` broker-minimum floor (`MathMax(lots, minLot)`) after valid risk sizing and normalization; it is not an arbitrary fixed-lot fallback.
- If lot sizing cannot be calculated from stop-loss distance and symbol metadata, skip the order.
- Strategy exposure checks must match `_Symbol`, `Magic`, and `StrategyComment`.
- Close loops should iterate backward through positions and orders.
- One strategy should not stack duplicate exposure unless stacking is explicitly part of the backbone rule.

## Anti-Patterns

Reject future strategies that:

- Use grid or martingale logic.
- Use pair trading, stat-arbitrage, cointegration, or spread logic.
- Require linked multi-symbol execution.
- Bundle multiple strategies in one `.mq5`.
- Use strategy-mode switches to choose unrelated logic.
- Use asymmetric buy/sell rules without a documented human-approved reason.
- Use long-only logic outside the approved `US500`/`US30`/`USTEC` exception.
- Use short-only logic.
- Hide the main rule inside many helper layers.
- Use more than 2 filters.
- Use broad parameter soup instead of a clear backbone.
- Depend on broker volume.
- Depend on external data.
- Depend on machine learning.
- Place a take profit.
- Use local machine time instead of `TimeTradeServer()`.
- Use exact-minute equality for scheduled time triggers.
- Hardcode a timeframe instead of using `PERIOD_CURRENT`.
- Omit the one-sentence rule summary.
