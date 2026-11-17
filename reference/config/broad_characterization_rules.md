# Broad Characterization Rules

These rules define the first-pass test matrix before a strategy condition can enter in-sample optimization.

Broad characterization is not the final promotion step. It only approves asset/timeframe conditions for deeper work.

## Initial Universe

- XAUUSD
- EURUSD
- GBPUSD
- USDJPY
- USTEC
- US500
- US30
- BTCUSD

## Initial Timeframes

- M5
- M10
- M15
- M30
- H1

## Initial Windows

- Broad characterization window: `2020.01.01` to `2025.01.01`.
- Forward-test window is not used in this step.

## Strategy Version

- Test the complete generated strategy, which may contain 0 to 2 simple filters.
- Start from the generated default parameters.
- Small, predeclared perturbations of backbone or filter values are allowed as diagnostic robustness probes.
- Broad robustness probes characterize sensitivity; they must not become a hidden optimization sweep or select a tuned winner.
- Default parameters may differ by asset/timeframe condition when justified by the strategy thesis.
- Store the default parameter manifest and any diagnostic perturbations used for each condition.

## First-Pass Requirements

- Test only the assets and timeframes listed in this file.
- Select initial scout cells from the candidate's `transferability_scope`.
- Apply the same declared scope to every later broad expansion, anchored to the original intended asset/timeframe. Broader declarations require an explicit mechanism, session, and scale-compatibility rationale before testing; metrics alone cannot widen a narrow scope. Record that rationale with cross-asset runs.
- Cross-asset testing of an approved index long-only strategy stays within US500/US30/USTEC.
- `condition_specific` candidates start with only the intended asset/timeframe.
- `asset_specific` candidates start with the intended asset on the intended and adjacent listed timeframes.
- `timeframe_specific` candidates start with the intended timeframe across a small representative asset basket.
- `universal_candidate` candidates start with the intended condition plus a small representative diversity basket.
- Cap initial scout baskets with the autonomous-loop configuration. Do not run the full asset/timeframe matrix by default.
- Treat every tested asset/timeframe as its own condition. A pass on one condition does not imply a pass on any untested condition.
- Store every run manifest.
- Parse every valid report.
- Classify every failed run.
- Extract profit factor, total trade count, and robust factor.
- Extract diagnostic traits including average hold time, win percentage, buy/sell trade count comparison, drawdown behavior, profit concentration, and timing distribution.
- Confirm the strategy logic is simple enough to explain in one sentence.
- Confirm the idea is CTA-style and portfolio-scalable.
- Confirm the strategy is not grid, martingale, pair trading, stat arbitrage, cointegration, spread logic, or linked multi-symbol execution.
- Confirm the `.mq5` implements one specific strategy only.
- Confirm the `.mq5` does not bundle unrelated strategy modes or multiple backbones.
- Confirm buy and sell logic is symmetric overall unless the strategy is an explicitly documented `US500`, `US30`, or `USTEC` long-only strategy.
- Confirm oscillator thresholds and directional filters use mirrored long/short conditions for symmetric strategies.
- For an approved index long-only strategy, confirm the logic has one clear long trigger, one clear exit, no short-entry branch, no take profit, and no more than 1 filter in broad characterization.
- Confirm the strategy uses only broker-provided MQL5 price and time data.
- Confirm any multi-symbol context is a simple filter and not linked execution.
- Confirm all timeframe logic uses `PERIOD_CURRENT`.
- Confirm signal and filter thresholds are scale-aware when the candidate uses `asset_specific`, `timeframe_specific`, or `universal_candidate` scope. Raw points, pips, absolute price-distance thresholds, or absolute ATR-value thresholds require a documented condition-specific rationale and should usually keep the candidate at `condition_specific` or `asset_specific` scope.
- Confirm all time logic uses `TimeTradeServer()`.
- Confirm the strategy does not use volume, tick volume, real volume, external data, machine learning, news feeds, sentiment feeds, or economic-calendar feeds.
- Confirm the strategy can trade both long and short unless the documented `US500`/`US30`/`USTEC` long-only exception applies.
- Confirm the strategy has no hard directional bias except the approved US equity-index long-only exception.
- Confirm the strategy has a stop loss.
- Confirm the strategy uses `RiskPercent` for account risk and `StopLossPercent` for stop-loss distance.
- Confirm either `RiskPercent / StopLossPercent` or its inverse is on a 0.5-step ratio grid.
- Confirm lot sizing uses `CalculateLotsByRisk()` with stop-loss distance as the risk reference.
- Confirm percent inputs are divided by 100 exactly where converting to internal fractions.
- Confirm `RiskPercent <= 0` and `StopLossPercent <= 0` are rejected in `OnInit()`.
- Confirm execution does not fall back to fixed lots.
- Confirm legacy `RiskStopFraction`, `RiskFraction`, and `StopLossFraction` inputs do not exist.
- Confirm the strategy has no take profit.
- Approve a condition only when profit factor >= 1.1 and total trades >= 400.
- Robust factor is diagnostic and ranking context after the profit-factor and trade-count gates. Do not approve a low-trade-count condition because a very high profit factor inflated robust factor.
- Conditions below 400 trades may be saved as rejected near-miss or diagnostic evidence when they are close enough to the floor to teach a reusable lesson, but they must not enter optimization as approved conditions.
- Filters may be present in broad characterization when they are part of the generated strategy, but broad testing must not tune them into an optimized winner.
- Do not promote a strategy to `under_review`, `standby`, or `active` from broad characterization alone.

## Broker Assumption

- Main broker: IC Markets Raw.
- Account behavior: commission applies, swap applies, spreads are low for most listed assets.
- Server time: GMT+2/GMT+3 depending on daylight saving time.
- Time-based strategies must be written against broker server time through `TimeTradeServer()`.

## Tester Profile

- Use OHLC modeling mode.
- Do not use every-tick or real-tick modeling for standard research.
- Use 10000 initial balance for every newly started broad, optimization, forward, final, and weekly-refresh test (`10k_v1`). Historical 1000-balance evidence remains immutable legacy evidence and must not be mixed into a `10k_v1` promotion chain.
- Use 1:100 leverage.

## Human Review Points

- Confirm broker symbol names exactly match these labels before production runs.
