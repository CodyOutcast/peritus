# Optimization Rules

Optimization is research evidence only until a condition passes forward testing. The final long-term artifact remains the approved per-condition `.mq5`.

## Policy

- Optimize only asset/timeframe conditions that pass broad characterization.
- Run optimization for every approved broad-characterization condition, not only the single best condition.
- Use the in-sample window `2020.01.01` to `2025.01.01`.
- Follow `config/parameter_tuning_rules.md`.
- Optimize only thesis parameters and filter thresholds.
- Count the incumbent/default inside the configured values-per-parameter limit; preserve fractional-hour precision and align native uniform ranges so their actual passes include the incumbent.
- Estimate the actual native start/step/stop grid before launch and narrow lower-priority dimensions to fit the pass cap. Do not repeat an unchanged over-budget plan or treat it as an empirical alpha failure.
- Do not run exhaustive Cartesian-product optimization across all tunable parameters.
- Use sequential coarse sweeps for independent parameters.
- Optimize parameters together only when their interaction is part of the strategy thesis.
- Do not optimize fixed standard parameters.
- Do not treat risk sizing as proof of edge during ordinary discovery.
- Use `RiskPercent` and `StopLossPercent` as the visible risk/stop-loss execution inputs for future variants.
- Rank parameter candidates by robust factor only after they pass the hard promotion gates.
- Robust factor is the main ranking metric among eligible candidates, not a way to override a weak sample.
- Profit factor and trade count are the only direct profitability inputs.
- Treat win percentage, buy/sell split, hold time, drawdown behavior, and timing distributions as diagnostic traits.
- Broad characterization must establish that the complete generated strategy is worth deeper work before deliberate filter tuning.
- Do not turn backbone logic into a broad parameter search.
- Treat backbone thresholds as fixed once selected for intuitive reasons.
- Optimize filter thresholds only after the generated strategy passes broad characterization.
- Allow each strategy to use at most 2 filters.
- Prefer stable parameter regions over peak profit.
- Reject optimized candidates with profit factor < 1.3.
- Reject optimized candidates with total trades < 400.
- Reject optimized candidates whose relative drawdown exceeds the active risk profile's `max_relative_drawdown_pct`.
- If an optimized candidate passes profit factor and trade count but fails only the drawdown gate, treat it as a risk-sizing diagnostic near miss before discarding the alpha. Generate a bounded refinement that preserves the alpha rules and may adjust `RiskPercent` and `StopLossPercent` independently.
- Risk-sizing near-miss variants must keep either `RiskPercent / StopLossPercent` or its inverse on a 0.5-step ratio grid, such as `0.5`, `1.0`, `1.5`, or `4.0`.
- A risk-sizing diagnostic variant is still research evidence. It must rerun through broad characterization, optimization, and forward testing; it is not promoted merely because a lower risk setting would mathematically scale drawdown.

## Search Method

Optimization must explain parameter behavior. It must not brute-force every possible combination.

Process:

- Start from the approved broad-characterization default for one asset/timeframe condition.
- Classify each tunable parameter as independent or coupled.
- Sweep independent parameters one at a time.
- Sweep coupled parameters together only when the strategy logic requires the interaction.
- After each sweep, choose the temporary best value from candidates that pass PF, trade count, and drawdown gates; then rank those eligible candidates by robust factor.
- If no tested value passes the gates, keep the previous value for the next sweep and record the best diagnostic or near-miss value separately.
- Move to the next parameter using the temporary best settings.
- Revisit earlier choices after later parameters or filters change the trade set.
- Run a small final local check around the selected values.
- Store the search plan, sweep values, selected temporary values, final values, and parameter trait curves.

Independent examples:

- ADX threshold and entry time.
- RSI filter threshold and maximum holding bars.
- Stop-loss fraction and session window.

Coupled examples:

- Opening range start time and opening range length.
- Breakout lookback and breakout distance threshold.
- Exit time and entry window when the strategy thesis depends on session duration.

## Search Value Rules

Use logical ranges and coarse steps. Do not test every possible value.

Rules:

- Pick values that match the market narrative and the observed broad-characterization traits.
- Use large enough steps to expose the factor shape instead of fitting noise.
- Narrow or shift ranges after seeing trade-count reduction and PF behavior.
- Use ranges that already remove most trades only when scarcity is the strategy's explicit thesis.
- Prefer stable regions over isolated peaks.
- Do not use step size 1 when step size 5 answers the research question.
- Do not use 0.1% stop-loss steps when 0.5% steps answer the research question.

Examples:

- If threshold 70 filters out 90% of trades, do not optimize 40 to 70 at step 1. Test a lower practical range such as 30 to 50 at step 5.
- If stop-loss fraction is being studied from 0.5% to 3.0%, test `0.005`, `0.010`, `0.015`, `0.020`, `0.025`, and `0.030`.
- For time windows, use coarse increments such as 30 or 60 minutes unless the backbone thesis requires finer timing.

## Filter Efficiency Rule

A filter is accepted only when it improves strategy efficiency.

Evidence to store:

- Backbone-only metrics.
- Backbone-plus-filter metrics.
- Trade count before filter.
- Trade count after filter.
- Percentage of trades removed.
- Profit factor improvement.
- Drawdown improvement.
- Stability across nearby thresholds.

Example:

- Test `RSI(14) > threshold` for thresholds 50 to 70.
- If 50 to 70 broadly outperform backbone-only results, choose the most efficient threshold.
- A threshold such as 60 is preferred when it improves profit factor materially while filtering out only a reasonable share of trades.
- Keep the RSI period fixed at 14 when RSI is only a filter.

## Tunable vs Fixed Parameters

Expose parameters as `input` only when they are useful for testing the strategy thesis, filter efficiency, execution behavior, or risk sizing.

Tunable:

- Entry and exit timing.
- Session windows.
- Backbone lookbacks and thresholds that define the thesis.
- Filter thresholds that show whether the filter efficiently removes weak trades.
- Stop-loss distance when it materially changes strategy behavior.
- `RiskPercent` only when comparing account-risk allocation, not edge.
- `StopLossPercent` only when studying stop-loss behavior or explicit risk-sizing diagnostics. Do not mix risk sizing with filter or thesis changes in the same refinement.

Fixed:

- Legacy `RiskStopFraction`, `RiskFraction`, and `StopLossFraction` inputs.
- RSI period when RSI is only a filter. Use 14.
- ADX period when ADX is only a filter. Use 14.
- Standard ATR fast/slow periods when they are only context. Use 10 and 50.
- Standard EMA context periods unless the crossover period itself is the backbone thesis.
- Indicator price source. Use `PRICE_CLOSE`.
- Magic number, comments, broker assumptions, and helper mechanics.

## Storage

Cross-condition research starts from each condition's measured input defaults, not the shared source's primary-market defaults. Center in-sample searches on those condition defaults; layer selected optimized parameters for forward testing and selected final parameters for final testing and refinement. Preserve source verification hashes by using native expert parameters when running an unchanged source. Missing legacy condition defaults fall back to the source; invalid or removed input names fail closed. Only the existing standard-rebaseline flow may omit obsolete names from legacy baselines without a research plan: it records supported inputs from a fresh test and clears the old downstream evidence before further work.

When the same verified implementation passes broad gates on another permitted asset, a rejected target may receive one condition adaptation attempt per strategy through the existing refinement workflow. Eligible targets have PF >= 0.8 and at least max(30, 10% of the broad trade-count gate) trades, or explicit completed zero-trade metrics. Targets with downstream optimizer/forward evidence or infrastructure failure controls are excluded. At most three declared numeric thesis inputs outside fixed, risk/execution and filter controls may change. Return parameter values with a target-specific session, horizon or volatility rationale; preserve all signal rules. Store a durable claim and baseline evidence before the model call, and do not repeat the adaptation after failure, restart or a skipped variant. The adapted variant is condition-specific and must independently pass broad, optimization, forward and final gates. A material signal-rule change requires a linked new hypothesis, using the existing lineage and duplicate checks.

- Store parsed optimization metrics.
- Store profit factor, trade count, and robust factor for parameter candidates.
- Store optimized candidate pass/fail against PF >= 1.3 and total trades >= 400.
- Store sub-400-trade high-PF spikes as rejected diagnostic evidence only. They may become near-miss lessons when they are close to the trade-count floor, but they must not be selected as optimized winners.
- Store optimized candidate pass/fail against the active risk profile's drawdown gate.
- Store drawdown-only failures that pass profit factor and trade count as risk-sizing near-miss evidence, including the parent `RiskPercent`, parent `StopLossPercent`, proposed values, the risk-to-stop-loss ratio, observed drawdown, and gate reason.
- Store parameter guidance in PostgreSQL.
- Store the parameter manifest showing tunable thesis parameters, tunable filter thresholds, fixed standard parameters, and risk/execution inputs.
- Store backbone-only vs filter-added comparison metrics.
- Store filter efficiency evidence.
- Do not store `.set` files as long-term strategy artifacts.

## Human Review Points

- Define which parameters may be optimized.
- Define allowed parameter ranges.
- Define which parameters are backbone context and which are filters.
- Define whether MT5 genetic optimization is enough or whether custom sweeps are needed.
