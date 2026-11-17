# MQL5 Templates

Use `tiro_strategy_template.mq5` as the starting point for future generated strategies.

The explanatory material associated with the template is context for the agent. It is not a header to copy into generated strategy files. Actual EAs keep only a compact identity block: strategy ID, variant ID, name, family, intended asset/timeframe, and one-sentence rule.

The template captures the preferred style from `sample1.mq5` through `sample5.mq5`:

- One file per strategy.
- One specific backbone strategy per file.
- CTA-style strategy family.
- No grid, martingale, stat-arbitrage, pair-trading, cointegration, or spread logic.
- No bundled strategy modes or unrelated strategy selectors.
- Short `OnTick()` orchestration.
- `PERIOD_CURRENT`.
- `TimeTradeServer()`.
- Threshold-based scheduled triggers with per-trigger `lastExecution` state, never exact-minute equality checks.
- Symmetric long and short execution by default, with the approved `US500`/`US30`/`USTEC` long-only exception.
- Mirrored long/short signal and filter rules unless the approved index long-only exception applies.
- `RiskPercent` and `StopLossPercent` risk sizing where `1.0` means 1%.
- The generic template shows a 1% stop; new-source authoring materializes a 5% default for BTCUSD, 2% for US500/US30/USTEC, and 1% for FX/XAUUSD before source verification. Per-asset broad-test defaults are frozen in the new hypothesis's manifest. Existing measured settings remain authoritative.
- `CalculateLotsByRisk()` using stop-loss distance as the risk reference.
- The canonical risk helper intentionally preserves the broker minimum-volume floor after valid risk sizing and normalization; generated strategies must not replace it with skipped sub-minimum trades or arbitrary fixed lots.
- No take profit.
- Broker-provided price/time data only.
- `PERIOD_CURRENT` only, with longer periods used for higher-timeframe context.
- Multi-symbol context only as a simple filter, not linked execution.
- Tunable thesis parameters and filter thresholds exposed as inputs.
- Standard filter periods kept fixed, such as RSI(14) and ADX(14).
- Small helper functions copied into the strategy file for manual review.
- Completed-bar reads: use source shift/start `1` for the latest completed value and reserve shift `0` solely for canonical new-bar detection. `values[0]` remains valid as the destination of a one-value copy from source shift `1`.
- Indicator reads: use canonical `ReadIndicatorValue()` for one value; direct multi-value `Copy*()` calls remain acceptable into fixed arrays with explicit oldest-to-newest destination mapping. Do not add `INVALID_HANDLE` guards or conditional copy-return boilerplate.
- Order geometry: normalize entry and stop prices to symbol tick size and skip placements that violate the broker-reported minimum stop distance, without inventing a fallback when the broker reports zero.

Generated strategies should replace only the compact identity block, approved inputs, fixed constants, indicator handles, `GetBackboneSignal()`, `PassesFilters()`, and any strategy-specific exit behavior. Keep the helper function names stable unless the strategy genuinely does not need one of them.

Portfolio assembly applies an additional ownership boundary to every component, including manual uploads. `portfolio_runtime.mq5` is embedded once in the generated EA: position/order counts, indexed enumeration, selection, and getters are scoped to symbol, portfolio magic, and component comment. The shared CTrade adapter pins entry magic/comments and checks ownership before closes, modifications, or order deletion. Symbol-based position operations resolve an owned ticket; omitted entry symbols resolve to the component symbol. Component source artifacts remain unchanged.

Assembly rejects duplicate symbol/comment identities (including 31-character truncation collisions), raw trade requests, unsupported shared-state APIs, custom includes/classes, nonliteral macros, conditional compilation, unsupported native events, and ambiguous legacy ownership comparisons. Literal object-like macros become slot-local constants. Ordinary helpers such as `HistoryReady` and `OnSignal`, parenthesized ownership comparisons, and direct diagnostic reads remain valid. Explicit ownership comparisons must use `Magic` and `StrategyComment`.

The approved `OnTradeTransaction` primitive and compatible DEAL_ADD-only handlers are dispatched only for the owning component. Direct history reads of that transaction's order/deal are permitted inside those handlers; account-wide history enumeration still needs a reviewed adapter. Generated portfolios require a hedging account and recheck ownership identity uniqueness at initialization, including operator-edited comments. This gate covers the supported source subset; it is not a general MQL sandbox or a proof of unchanged trading performance. The shared primitive prompt guide gives authoring and repair models this contract without adding a separate model call.

Both creation and rebalance require successful MT5 compilation and the exact compiled source hash before persistence/activation. Disabling MT5 execution cannot bypass this portfolio gate.

New manual products containing exactly one enabled component use `single_strategy_original` execution. The backend preserves that component's trading code, input defaults and event handlers, and adapts the `CTrade` type and direct native order-send bindings to use `single_strategy_validation.mq5`. The generated product remains a `portfolio_ea` record; its attach chart is the selected symbol/timeframe. Multi-component products and rebalances retain the existing module assembler.

Single-strategy downloads start with the MetaSignalsPro copyright/support link and marketing description properties, including their exact attach asset/timeframe. A valid existing numeric `major.minor` version is retained; otherwise the version defaults to `1.0`. Existing presentation properties are replaced while functional compiler properties remain. Comments are removed without changing quoted strings or joining adjacent code tokens, and `Tiro` in code identifiers becomes `MetaMind`; identifier collisions are rejected. Original research source files and their recorded hashes remain unchanged. The temporary tester harness also uses MetaMind names for these products.

Single-strategy products omit `#property icon` and require no external icon asset.

The single-strategy layer checks the original trade request with `OrderCheck`, including account-aware margin and broker request validation, skips unchanged modifications, and reports rejected requests without sending them. Closing/reducing positions and deleting pending orders bypass entry margin checks. It never resizes lots or moves stops. Explicit risk, magic, or comment overrides must match an unambiguous literal original default; omit overrides when the original default is an expression. Backend-injected portfolio magic defaults are not applied to the copied EA. Only the standard `Trade/Trade.mqh` dependency is currently supported: custom includes, trade macros, custom trade inheritance and indirect native send references require review instead of producing an unguarded product.

The manual HTTP endpoint also treats the legacy frontend's always-present `4321` portfolio magic as a container default for a single-component request. Full strategy display names and their known shortened labels are recognized as display comments and do not replace the original EA comment. Other explicit overrides still require a match with the original source defaults.

Single-strategy product metadata records original-source provenance, preserved defaults, execution mode, attach chart, and that fresh performance evidence and actual MQL5 Market validation are still required. Compiling a product does not certify Market approval, and component metrics are not copied as evidence for the generated product. Evidence refresh uses the recorded single-strategy attach chart even if an older queued payload supplies the generic portfolio chart.

Single-strategy product descriptions also come from the selected strategy: its parent idea supplies the preserved hypothesis, while the exact selected asset result supplies implementation and rule summaries (with the selected variant and parent as fallbacks). Trade-validation details stay in execution/validation metadata. The source bindings and compiled-source hash are unaffected by description changes.

Run `npm run smoke:single-strategy-ea` for trading-code preservation, presentation properties, safe comment removal/identifier renaming, dispatch and simulated broker rejection/exit contracts. `node tests/integration/single_strategy_ea_contract.mjs --compile` also compiles canonical, raw-order and tester-instrumented generated EAs with MetaEditor, requires zero errors/warnings, and removes its temporary artifacts.

Run `npm run smoke:portfolio-generator` for assembly contracts. On a machine with MetaEditor installed, `node tests/integration/portfolio_isolation_contract.mjs --compile` also checks a mixed canonical/manual portfolio against the real MT5 compiler, requiring zero errors and zero warnings and removing its temporary build products.
