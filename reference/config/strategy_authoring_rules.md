# Strategy Authoring Rules

These rules are intentionally editable. The human operator should revise this file before production research.

## Canonical Artifact

- Generate `.mq5` source only as the long-term strategy artifact.
- Do not preserve `.ex5` or `.set` as long-term artifacts.
- Draft research `.mq5` files may be temporary during evaluation.
- Final review-ready `.mq5` files must be one approved condition per file.
- Final file name format is `<StrategyName>_<Asset>_<Timeframe>.mq5`.
- Use `templates/mql5/tiro_strategy_template.mq5` as the default starting point.
- Use `templates/mql5/primitives/catalog.json` as the approved helper-function registry. Common mechanics such as new-bar gates, exposure checks, closing/deleting strategy exposure, execution wrappers, risk sizing, time helpers, and post-fill pending-order cleanup should copy registry helpers verbatim into the one-file EA.
- Do not invent alternate helper names or alternate implementations for registered mechanics. Vary only strategy-specific alpha logic, such as `GetBackboneSignal()`, `PassesFilters()`, and small local calculations required by the thesis.
- Treat the template's explanatory material as authoring context, not source content. Generated EAs use only the compact identity header.
- Keep source close to the template: short `OnTick()`, a small helper set, direct indicator reads, and comments only where they clarify non-obvious strategy intent.
- Do not use `INVALID_HANDLE` checks or wrap `CopyBuffer()`/other `Copy*()` calls in conditional return-value handling. Use the canonical `ReadIndicatorValue()` helper for one-value indicator reads; direct multi-value `Copy*()` calls remain acceptable into fixed arrays. Correctness review focuses on signatures, parameter order, buffers, source shifts, destination ordering, and intended behavior.
- Treat every MetaEditor warning as a failed build. Generated or repaired source must compile with zero errors and zero warnings.
- Check supported MQL5 indicator/API calls against official signatures, parameter order, return types, and documented buffer indexes before backtesting.
- Do not use `iCustom()` or depend on separately installed custom-indicator binaries. Every strategy must remain a self-contained one-file EA using built-in MQL5 indicators or locally implemented calculations.
- MQL5 has no built-in `iROC()` or `iVWAP()`. Implement ROC from completed closes (or use a correctly interpreted `iMomentum()` handle). VWAP, VWMA, and all other volume-derived mechanisms are prohibited because future strategies may use only broker price/time data.
- Require an independent DeepSeek semantic review to describe what the EA actually does and confirm it matches the declared backbone, filters, direction policy, exits, session timing, and risk rules.
- Preserve the declared session start/end hours exactly during generation, refinement, and repair. For example, a declared 07:00-20:00 filter must not become an arbitrary 08:00-17:00 window. Use the canonical half-open session helper with the declared endpoints.
- Define whether a bar-count exit includes the entry bar, and trace the actual call order at entry, the next new bar, and the exit boundary. When entry occurs at a new-bar open and that bar counts toward N completed holding bars, the position's iBarShift is 0 at entry and N at exit; subtracting 1 delays exit by a bar. Use POSITION_TIME and iBarShift directly for elapsed bar counts, handling negative shifts; do not round-trip the entry time through iTime(..., MathMax(1, shift)), which substitutes the previous bar when shift is 0. If the declared rule explicitly excludes the entry bar, preserve that convention consistently in source and metadata. Do not introduce current-bar price/series reads or bypass IsNewBar().
- Semantic review must not invent broker contract specifications, tick values, spreads, balances, or lot feasibility. Runtime-dependent concerns are non-blocking unless supplied evidence proves the failure.
- Use `RiskPercent` for account-risk sizing and `StopLossPercent` for stop-loss distance. Source review and repair must confirm lot sizing uses `RiskPercent / 100.0` and stop placement uses `StopLossPercent / 100.0`.
- Bind source verification to the exact SHA-256 of the source. Any source change invalidates the prior verification.
- Do not allow backtest performance to override a failed or uncertain source-verification result.
- Follow `config/strategy_idea_rules.md`.
- Follow `config/parameter_tuning_rules.md`.
- Expose only approved tunable values as `input` parameters.
- Keep standard non-tunable parameters as `const` values or local constants.
- Include a deterministic magic number per variant.
- Keep live-account side effects out of generated code.
- Set all strategy logic to use `PERIOD_CURRENT`.
- Document the intended asset and timeframe in the header, but do not hardcode timeframe-specific calls when `PERIOD_CURRENT` is available.
- For higher-timeframe context, use longer periods on `PERIOD_CURRENT`; do not call alternate hardcoded timeframes.

## Duplicate Alpha Gate

- Search strategy memory before authoring a new `.mq5`.
- Build an alpha signature for the proposed idea.
- Compare the signature against prior tested strategies.
- Reject the idea when it is the same backbone with only parameter changes.
- Treat changed lookbacks, entry times, exit times, timeframes, assets, stop-loss fractions, and filter thresholds as variants or optimization evidence.
- Write the duplicate-alpha verdict before code generation.
- Only continue to `.mq5` authoring when the backbone mechanism is meaningfully different from prior tested strategies.

## Trading Constraints

- Strategy logic must be simple and concise.
- The full entry/exit rule should be explainable in one clear sentence.
- Every individual strategy must use exactly one canonical family: `momentum`, `trend following`, `mean reversion`, `breakout`, or `volatility`. Classify by the primary trade hypothesis and executable entry trigger, not the holding period, exits, or risk tools. Cross-family indicators and regime gates remain filters unless they are the non-replaceable alpha; the family label never permits strategy modes, simultaneous opposing positions, or multi-leg composition. A mirrored one-cancels-other pending-order pair is allowed only as one breakout entry mechanism, with the unfilled sibling cancelled immediately after a fill.
- Other CTA-style ideas are allowed when they remain simple, price/time based, and easy to test.
- Each `.mq5` file must implement one specific strategy only.
- Do not bundle multiple strategy ideas, strategy modes, or strategy selectors into one `.mq5`.
- Do not create grid, martingale, anti-martingale ladder, pair trading, stat-arbitrage, cointegration, or spread strategies.
- Do not create strategies that require portfolio-level multi-leg execution.
- Prefer interpretable price/time behavior over complex indicator stacks.
- Do not use machine learning, external datasets, rare alternative data, news feeds, sentiment feeds, economic-calendar feeds, or custom web/API inputs.
- Use only broker-provided MQL5 price and time series data.
- Do not use `iCustom()`; an EA must not require an undeclared `.ex5` indicator file at runtime.
- Simple multi-symbol context factors are allowed only when they use broker-provided price/time data, remain a filter/context input, and do not create pair-trading or spread execution.
- Do not use broker volume data, tick volume, real volume, order-flow proxies, or volume-derived indicators because volume varies by broker.
- Use `TimeTradeServer()` for all time-of-day, session, and schedule logic.
- When a strategy has an intraday entry-time or session constraint, every new entry must also call the canonical `IsSafeBrokerEntryTime()` primitive. At the start of `OnTick()`, calculate `bool safeBrokerEntryTime = IsSafeBrokerEntryTime();` and call `DeleteStrategyOrders()` when false so pending entries are cancelled on every tick. Keep the normal new-bar gate, run all exit/position-management logic, then use `if(!safeBrokerEntryTime) return;` before signal generation or order placement.
- `IsSafeBrokerEntryTime()` uses the broker's reported trading sessions and a fixed 20-minute buffer after each session opens and before it closes. This is execution safety, not alpha: it is not tunable, does not count toward the filter limit, and must remain active when `UseFilters=false`.
- Never gate exits with `IsSafeBrokerEntryTime()`. Strategies without an intraday entry-time/session constraint do not need this guard, so swing and always-on strategies remain eligible.
- When an entry or exit uses the high/low range of the most recently completed server session, copy and call the canonical `ReadLatestCompletedServerSessionRange()` primitive. Do not hand-roll calendar-day selection, overnight-window handling, completed-bar shift bounds, weekend fallback, or the session high/low loop.
- For a first-completed-bar anchor of the current server day, find the oldest completed bar whose open time is inside that day. `iBarShift(midnight, false)` can select the prior session when midnight has no bar. Return unavailable until the first current-day bar completes; preserve the declared close/open anchor and `PERIOD_CURRENT`.
- An entry-anchored primary exit must retain the original setup boundary throughout the position's life and after restart. Reconstruct the historical signal-decision bar and its setup when needed; the current rolling setup or pending-order fill bar can select a different boundary. Preserve local completed-bar guards during repairs even when callers currently make them redundant.
- Time triggers must be threshold-based, not exact-minute equality checks. Write scheduled entry, exit, order-placement, and cleanup logic as "run on the first available tick/bar at or after the target server time", such as `currentTime >= targetTime && lastExecution < targetTime`.
- Track a `lastExecution` timestamp for each scheduled daily/session trigger so the action runs once for that target time even when many ticks arrive afterward.
- Do not write exact-minute triggers such as `currentMinute == targetMinute`, `CurrentServerMinutes() == targetMinutes`, or `now.min == EntryMinute`; tick-driven systems can skip those when no tick arrives during the exact minute.
- Assume the main execution broker is IC Markets Raw.
- Assume IC Markets Raw has commissions, swap costs, and low spreads for most listed assets.
- Assume the broker server time is GMT+2/GMT+3 depending on daylight saving time.
- Default direction policy: every strategy must be able to trade both long and short.
- Default buy and sell logic must be symmetric overall.
- If the buy rule uses a directional threshold, the sell rule must use the mirrored threshold. Example: if buy uses `RSI(14) > RsiThreshold`, sell uses `RSI(14) < 100.0 - RsiThreshold`.
- If the buy rule uses a breakout above a range high, the sell rule must use the mirrored breakout below the range low.
- Index long-only exception: strategies intended for `US500`, `US30`, or `USTEC` may trade long only when the thesis explicitly relies on broad US equity-index long-side behavior.
- Index long-only strategies introduce directional bias, so they must be simpler than symmetric strategies: one clear long trigger, one clear exit, no short branch, no take profit, no more than 1 filter, and preferably 0 filters during broad characterization.
- Do not create short-only strategies.
- Do not create long-only strategies outside `US500`, `US30`, or `USTEC` unless a future human instruction explicitly approves a new exception.
- Do not use asset-specific trend knowledge to make one side structurally easier to trigger than the other except for the approved index long-only exception, and keep that exception deliberately simple.
- Prefer intraday strategies because CFD swap fees are costly.
- Scalping strategies are acceptable when typical holding time is less than 1 hour.
- Every strategy must have a stop loss.
- The stop loss is both a safety net and the reference for lot-size calculation.
- Every strategy must use a `CalculateLotsByRisk()` helper with stop-loss distance as the risk reference.
- Use percentage notation for visible risk and stop-loss inputs: `1.0` means 1%.
- Use `RiskPercent` for account risk per trade and `StopLossPercent` for stop-loss distance from entry.
- Default new strategies should start with `RiskPercent = 1.0`. Initial `StopLossPercent` is `5.0` for `BTCUSD`, `2.0` for `US500`/`US30`/`USTEC`, and `1.0` for FX and `XAUUSD`. These are stop-distance percentages, not account-risk percentages.
- Apply asset stop defaults only to newly authored research. The backend freezes them per permitted research asset and carries measured condition inputs through optimization, forward and final testing. Existing sources, frozen plans, refinements and portfolio strategies retain their recorded settings.
- An explicit requested or strategy-justified alternative stop must be declared before source generation as `parameter_manifest.stop_loss_override: { "percent": 3.0, "reason": "the explicit instruction or strategy-specific rationale" }`. Omit this field for ordinary asset defaults. The override is frozen with the new hypothesis; do not put risk inputs into planned thesis overrides. Risk and stop values may still diverge when traits justify it under the existing bounded risk-sizing refinement policy.
- Keep either `RiskPercent / StopLossPercent` or its inverse on a 0.5-step ratio grid, such as `0.5`, `1.0`, `1.5`, or `4.0`.
- Do not expose `RiskStopFraction`, `RiskFraction`, or `StopLossFraction` as visible inputs in future strategies.
- Reject `RiskPercent <= 0` or `StopLossPercent <= 0` in `OnInit()`.
- Do not use fixed-lot fallback for normal execution.
- The exact canonical `CalculateLotsByRisk()` implementation intentionally applies `MathMax(lots, minLot)` after valid risk sizing and volume normalization. Preserve this broker-minimum floor; it is the approved standard and is not an arbitrary fixed-lot fallback.
- If lot sizing cannot be calculated from stop-loss distance and symbol metadata, skip the order.
- Do not use take profit.
- Exits must be rule-based, such as time exit, trailing behavior, structure break, volatility reversal, invalidation, or other price-behavior exits.

### Risk-Sizing Near-Miss Guidance

- This guidance applies especially to refinement variants created from risk-sizing near misses, such as otherwise eligible optimization results that fail only the relative-drawdown gate.
- The variant must preserve the alpha rules, filters, sessions, exits, and no-take-profit design. It may change only risk/exposure mechanics.
- `RiskPercent` controls account risk used by lot sizing. `StopLossPercent` controls stop-loss distance from entry.
- The stop loss is still a required protection reference; it is not always the same thing as desired account risk. A strategy that hits stops often should usually use smaller account risk relative to stop distance, while a strategy whose stop is mostly a final safety net may justify a higher risk-to-stop ratio.
- Keep the split clean: either `RiskPercent / StopLossPercent` or its inverse must land on a 0.5-step ratio grid. Example: `RiskPercent = 0.5` and `StopLossPercent = 2.0` is valid because stop-to-risk is `4.0`.
- Mark risk-sizing near-miss manifests with `risk_sizing_near_miss: true`, `risk_stop_mode: "split_percent_risk_stop"`, `risk_execution_inputs: ["RiskPercent", "StopLossPercent"]`, and the chosen `risk_to_stop_loss_ratio`.

## Backbone Strategy vs Filters

Every strategy must explicitly separate its backbone strategy from its filters.

### Backbone Strategy

- The backbone is the signal logic and the soul of the strategy.
- It must make intuitive sense from market dynamics, economics, technical-analysis behavior, liquidity behavior, session behavior, volatility behavior, or another clear market narrative.
- It must be expressed as clear trading rules, not as a pile of optimized tunable values.
- It must be simple enough that the core logic can be explained in one sentence.
- Backbone thresholds are part of the intuition after they are chosen. Do not optimize them freely later as if they were filters.
- A rule such as `range_expansion_ratio > 1` is acceptable when the threshold has a clear intuitive meaning.
- Prefer scale-aware backbone thresholds such as ratios, percentages of price, ATR-normalized distances, or range-relative measurements when the strategy may be tested on multiple assets or timeframes.
- Avoid raw point, pip, absolute price-distance, or absolute ATR-value thresholds as default backbone rules unless the thesis is explicitly condition-specific.
- Backbone components may include tunable context when that context belongs to the narrative. Example: an ORB backbone depends on market-open timing, and testing 30 minutes before/after open can still belong to the ORB backbone.
- The `.mq5` header must include a concise plain-English backbone narrative and exact backbone rules.

### Filters

- A generated strategy may start with 0, 1, or 2 filters when they are part of the initial hypothesis.
- Filters do not define the soul of the strategy. They select better trades from a working backbone.
- Each strategy may have 0, 1, or 2 filters.
- Every filter must have an intuitive reason connected to the backbone.
- Filters must improve efficiency without removing too many trades.
- Prefer filters expressed as dimensionless or locally normalized measurements, such as ATR ratios, range ratios, distance as a percentage of price, distance divided by ATR, or spread divided by ATR/price.
- Do not use raw spread points, raw ATR price values, raw pip distances, or fixed absolute price thresholds as portable filters. Use them only for explicitly condition-specific broker or market-structure reasons, and document why.
- Filter thresholds may be tested and selected after the backbone works.
- Example: a breakout backbone may use `RSI(14) > 60` as a momentum filter if thresholds from 50 to 70 broadly improve the backbone and 60 gives an efficient trade-off.

### Required Documentation

Each `.mq5` header must include:

- Strategy family.
- Backbone name.
- Backbone narrative.
- Backbone rules.
- Backbone tunables.
- Filter list, with 0 to 2 filters.
- Filter rationale.
- Filter threshold selection note.
- Scale-awareness note for any signal or filter threshold that uses raw points, pips, absolute price distance, or absolute ATR values.
- Plain-English full strategy rule summary.
- One-sentence rule summary.
- Time source: `TimeTradeServer()`.
- Data source: broker-provided MQL5 price/time data only.
- Broker assumption: IC Markets Raw, server time GMT+2/GMT+3.
- Parameter manifest: tunable thesis parameters, tunable filter thresholds, fixed standard parameters, and risk/execution inputs.
- Risk notation: `RiskPercent` and `StopLossPercent`, where `1.0` means 1%.
- Single-strategy scope statement.
- Direction policy: either long/short symmetry or the approved US equity-index long-only exception.

## Boilerplate Expectations

- Compact source header with strategy ID, variant ID, strategy name, family, intended asset, intended timeframe, and one-sentence rule. Keep extended narrative and manifests in metadata.
- Input section grouped by backbone, filters, exits, and risk.
- Inputs must contain only parameters approved by the parameter manifest.
- Risk inputs must use percentage notation consistently.
- Final approved `.mq5` files must keep optimized tunable parameters as `input` values at the top of the EA.
- Final approved `.mq5` files must set optimized tunable parameter values as the input defaults.
- Risk sizing must use `RiskPercent / 100.0`, `StopLossPercent / 100.0`, and `CalculateLotsByRisk()`.
- Standard filter periods such as RSI(14) and ADX(14) must stay fixed unless the strategy thesis explicitly depends on the period.
- The code must not contain a strategy-mode switch that changes between unrelated strategy ideas.
- Buy and sell branches must use mirrored conditions, mirrored filters, mirrored stop-loss logic, and mirrored exits unless the strategy uses the approved `US500`/`US30`/`USTEC` long-only exception.
- Approved index long-only strategies must omit short-entry logic entirely and keep the long-entry logic simpler than a comparable symmetric strategy.
- File layout follows `config/mql5_strategy_style.md`.
- Clear `OnInit`, `OnDeinit`, and `OnTick` structure.
- `OnTick()` must stay short and read like: new-bar gate, declared exit check, optional entry-context check only when the thesis needs one, exposure check, backbone signal, optional filter check, execution.
- `OnTick()` must return immediately unless `IsNewBar()` is true.
- Strategy decisions must calculate once per completed `PERIOD_CURRENT` bar.
- Do not calculate entries, exits, filters, or trailing behavior on every tick.
- Do not use tick-driven logic because broker tick streams are unstable across brokers.
- Use `OnTradeTransaction()` for immediate post-fill execution hygiene such as cancelling the opposite pending order. It must not calculate a new signal or bypass the once-per-bar strategy-decision rule.
- Add a short comment only when the code's purpose would otherwise be unclear. Do not narrate every block or use generated banner separators.
- Single responsibility helper functions for backbone signal, exit signal, filters, and position sizing.
- No ML libraries, external data calls, web requests, file-fed signals, custom news/calendar inputs, volume series, tick-volume series, or real-volume series.

## Sample-Derived Coding Style

Future strategies should be cleaned-up versions of `sample1.mq5` through `sample5.mq5`.

- Keep one strategy in one `.mq5` file.
- Avoid mode selectors that combine separate strategy families.
- Use `#include <Trade/Trade.mqh>`, followed by `CTrade trade;`.
- Put constants and inputs at the top.
- Declare `Magic` as `const int` and `StrategyComment` as `const string`; never define either as a preprocessor macro.
- Declare `datetime lastBarTime = 0;` and use `IsNewBar()` so strategy logic runs once per completed bar.
- Create indicator handles in `OnInit()` and release them in `OnDeinit()`.
- Do not add invalid-handle checks or conditional `Copy*()` return-value branches; keep indicator use direct and readable.
- Use the exact MQL5—not MQL4—indicator signature. For example, `iBands` is `(symbol, timeframe, bands_period, bands_shift, deviation, applied_price)`.
- Verify every `CopyBuffer` buffer number against the documented buffers for the handle that produced it.
- MQL5 has no built-in `iEMA()` or `iDonchian()`. Use `iMA(..., MODE_EMA, ...)` and calculate Donchian bounds from completed price bars.
- MQL5 has no `POSITION_TYPE_NONE`; use a separate boolean when no selected position must be represented.
- Read the latest completed candle or indicator value with source shift/start position `1`; use `2` for the preceding completed value, and so on. Strategy decisions must never request source position `0`.
- Make every dynamic source shift/start statically provable as `1` or later. Use `MathMax(1, expression)` for an otherwise unconstrained lookback offset. For time-selected reference bars such as `iBarShift`, preserve the selected shift and put `if(shift < 1) return 0.0;` immediately before the read; callers must skip decisions when the anchor is unavailable. Never clamp a time-selected shift to another bar.
- `values[0]` after `CopyBuffer(handle, buffer, 1, 1, values)` is correct: `1` selects the completed source bar and `[0]` is only the destination slot.
- For multi-value `CopyBuffer()` calls, remember that MQL5 stores the oldest copied element at the start of physical array memory regardless of the array's series flag. Make the destination mapping explicit.
- The canonical `IsNewBar()` call to `iTime(_Symbol, PERIOD_CURRENT, 0)` is the sole shift-zero series exception; it detects bar creation and does not calculate a strategy decision.
- Use helper functions for execution, closing positions/orders, lot sizing, server-time checks, and indicator reads.
- Match positions and orders by `_Symbol`, `Magic`, and `StrategyComment`.
- Iterate backward when closing positions or deleting orders.
- Normalize entry and stop prices to `SYMBOL_TRADE_TICK_SIZE` in the conservative direction before submission.
- Check market stop losses and pending-order entry/stop geometry against `SYMBOL_TRADE_STOPS_LEVEL * SYMBOL_POINT`. Skip an order whose declared geometry is too close; do not move the strategy entry farther away to force acceptance.
- Treat a broker-reported `SYMBOL_TRADE_STOPS_LEVEL` of zero as zero. Do not invent a spread-based or fixed fallback distance.
- Keep buy and sell branches symmetric unless the strategy uses the approved US equity-index long-only exception.
- Use inverse thresholds for mirrored oscillator filters, such as `100.0 - RsiThreshold`.

## Naming Convention

`(Vincent)` is a literal marker in the internal author-attribution protocol.
Preserve it in internal strategy names and operator dashboard
titles, whether the supplied name places it before or after the asset/timeframe.
Never remove it as a variant label, replace it with a hash, or lose it while
shortening a name. Generalizing `slipStreak_USDJPY_H1(Vincent)` produces
`slipStreak(Vincent)`. If a duplicate name needs a uniqueness hash, append that
hash separately after the readable author marker. Do not add this marker to
strategies without recorded Vincent attribution. Public website identities
continue to follow their separate opaque naming contract.

Use this strategy name format:

```text
<StrategyLogicAbbreviation>(<VariantLabel>)_<Asset>_<Timeframe>
```

Examples:

- `ORB(Classic)_XAUUSD_M15`
- `MR(SessionFade)_EURUSD_M5`
- `BRK(Volatility)_USTEC_M10`

The `.mq5` file header must repeat the exact strategy name and include a concise plain-English strategy rule summary.

Example rule summary:

```text
At x:00 server time, place buy-stop and sell-stop orders around the high/low of the previous N candles. Cancel the opposite order after one side triggers. Use stop loss at the opposite side of the range. Exit by time or invalidation behavior, not take profit.
```

## Review Focus

- Human-readable logic first.
- Parameter names must be clear.
- Avoid hidden constants inside logic.
- Declare IC Markets Raw and server time GMT+2/GMT+3 assumptions in the header.
- Confirm time logic uses `TimeTradeServer()`.
- Confirm the strategy uses only price/time data available from MQL5 and the broker.
- Confirm no volume, external-data, machine-learning, news, sentiment, or economic-calendar dependency exists.
- Confirm signal and filter thresholds use scale-aware units when the candidate claims broader transferability; raw points, pips, absolute price distances, or absolute ATR values require a documented condition-specific rationale.
- Confirm both long and short branches exist for non-index or symmetric index strategies.
- For `US500`, `US30`, or `USTEC` long-only strategies, confirm the header explicitly documents the index long-only exception, the source has no short-entry branch, and the strategy uses no more than 1 filter.
- Confirm long and short branches are symmetric and not tuned around known asset trend direction unless the documented US equity-index long-only exception applies.
- Confirm the file implements one strategy only.
- Confirm stop loss and lot sizing use the same stop-loss distance reference.
- Confirm `RiskPercent` drives lot sizing and `StopLossPercent` drives stop distance.
- Confirm both percent inputs are divided by 100 exactly where converting to internal fractions.
- Confirm `RiskPercent <= 0` and `StopLossPercent <= 0` are rejected in `OnInit()`.
- Confirm execution does not fall back to fixed lots.
- Confirm legacy `RiskStopFraction`, `RiskFraction`, and `StopLossFraction` inputs do not exist.
- Confirm no take-profit order is placed.
- Confirm scheduled entry, exit, order-placement, and cleanup triggers use threshold-based server-time checks with per-trigger `lastExecution` state instead of exact-minute equality.
