# Strategy Family Classifier

Every individual strategy must be assigned exactly one canonical family from this list:

- `momentum`
- `trend following`
- `mean reversion`
- `breakout`
- `volatility`

Classify the strategy by its primary trade hypothesis and executable entry trigger. Ignore its filename, strategy name, existing family declaration, timeframe, holding period, exits, and risk-management tools. A filter or regime gate from another family does not change the family unless it is the non-replaceable alpha that makes the entry worth taking.

Before choosing a family, reconstruct the literal executable buy and sell predicates: the values compared, the inequality direction, and the resulting order side. Do not replace those predicates with an indicator's conventional interpretation, and do not treat one OHLC field as another. The final family and rationale must describe conditions the source actually evaluates.

## Momentum

Momentum enters in the direction of a finite recent directional impulse because a measured return, candle displacement, rate of change, speed, acceleration, or finite-lookback directional oscillator strength is unusually strong and expected to continue. The impulse magnitude or directional imbalance must be part of the entry rule.

Typical primary triggers include recent return, rate of change, consecutive directional candles, directional acceleration, directional-oscillator imbalance, or a recent price change exceeding a threshold.

Key question: **Does a measured recent impulse have to be unusually large or fast for the entry to exist?**

## Trend Following

Trend following enters in the direction of a persistent directional state defined by smoothed-price alignment, slope, directional structure, or a trend regime. The state can remain valid across bars and does not require an unusually strong recent impulse. A pullback, retest, or bounce remains trend following when the trade resumes in the direction of that independently defined state.

Typical primary triggers include fast/slow moving-average state, price relative to a long-term moving average, the slope of a smoothed price series, or higher-high/higher-low structure.

Key question: **Does a persistent directional state determine direction without requiring an unusually strong recent impulse?**

## Mean Reversion

Mean reversion enters opposite the signed displacement from an explicitly defined equilibrium or normal value because price is expected to return toward it.

The strategy must define an equilibrium, such as a moving average, Bollinger midpoint, rolling median, regression value, or range midpoint, and identify a displacement from it. A reversal pattern alone is not enough.

The signed trade direction is decisive: buying below or selling above the equilibrium in expectation of a return is mean reversion. Buying above or selling below a reference for continuation is not.

A same-direction oscillator rule—buying above its neutral threshold and selling below the mirrored threshold—is continuation and is momentum when that finite-lookback directional imbalance is required. A low-trend, low-ADX, ranging, session, or other regime gate does not turn continuation into mean reversion.

Key question: **Has price moved away from a defined normal value and is it expected to return?**

## Breakout

Breakout enters in the direction of a fresh breach of a structural price boundary formed before entry because movement beyond that boundary is expected to continue.

Typical structural boundaries include a prior N-bar high/low, opening range, previous session high/low, consolidation range, support/resistance level, swing point, or Donchian channel. A moving average, regression value, midpoint, or other central-tendency measure is not a breakout boundary merely because price crosses it.

Opening-range, session-range, Donchian, support/resistance, and compression entries are breakout strategies when a fresh outward breach determines direction.

A candle pattern is not breakout unless the executable predicate actually tests a breach of a structural boundary formed before entry. A large directional candle or candle body relative to a magnitude threshold is momentum when that impulse determines direction.

A trend state may permit or select only one side of a structural breakout without becoming the primary trigger. If the order cannot enter until price later breaches the pre-entry boundary, the family is breakout. If trend alignment itself immediately triggers the order and no structural breach is required, the family is trend following.

Key question: **Does a fresh outward breach of a pre-entry structural extreme or range determine trade direction?**

## Volatility

Volatility uses an expected change in movement magnitude or variability as the primary entry-timing alpha. The long/short selector must be mechanically symmetric, secondary, and replaceable without changing the volatility thesis.

ATR, rolling standard deviation, Bollinger width, range compression, or candle size may support this thesis. Using one only as a filter, stop, sizing input, or threshold normalizer does not make the strategy volatility. A compression setup whose boundary breach selects direction is breakout. The strategy must explain how its permitted one-strategy, one-position-at-a-time mechanism monetizes the volatility regime; volatility does not authorize simultaneous opposing positions or multi-leg logic.

Consider volatility only after excluding the other four executable direction mechanisms. If buy execution requires price above a structural boundary and sell execution requires price below one, the family is breakout even when contraction or expansion is mandatory. Symmetric pending stops outside a range after a volatility gate are breakout because the breach selects direction. Volatility applies only when no structural breach, equilibrium return, required directional impulse, or persistent trend state supplies executable direction and the simple symmetric selector is genuinely replaceable.

Key question: **Could the simple symmetric direction selector be replaced without changing the volatility-regime alpha?**

## Tie-breakers

When several elements are present, identify the non-replaceable condition that supplies the economic reason and trade direction. A generic eligibility gate is a filter. If several conditions are required, ask which could not be replaced by another simple gate without changing the thesis; classify by that mechanism.

When a mandatory finite-recent impulse or directional-oscillator magnitude condition aligns with a moving-average or trend-state filter, classify as momentum. Use trend following when the persistent directional state supplies the entry and no unusually strong finite-recent impulse is required.

A required finite-lookback directional-oscillator magnitude threshold is not a replaceable filter merely because a moving-average state agrees with direction. If no entry can occur without that directional imbalance, classify the hybrid as momentum.

When entry requires price alignment with a moving average and a mirrored finite-lookback directional-oscillator magnitude threshold, and no structural boundary is breached, classify as momentum. The moving-average state is the trend filter and the required oscillator imbalance is the tie-break.

A pullback, retest, or bounce around a moving average is trend following when trade direction remains aligned with an independently defined persistent trend state, such as fast/slow ordering or trend slope. It is not mean reversion merely because price revisits a central measure. Mean reversion requires the signed trade direction to oppose displacement from an equilibrium.

A required same-direction oscillator threshold alongside a fresh outward breach is confirmation, not a competing family. Classify as breakout because the pre-entry structural boundary supplies the entry event and location. Use momentum for the oscillator-plus-trend-state hybrid only when no structural boundary breach is required.

Aroon Up/Down calculated from bars since the highest high/lowest low measures extreme recency, not price-impulse magnitude. Its recency threshold, dominance, or crossing is a persistent directional state; a 0-100 scale does not make it a finite-recent impulse. Classify Aroon-state continuation or an EMA pullback/reclaim as `trend following` unless a separate qualifying impulse, structural breach, or equilibrium-reversal predicate takes precedence. Use `persistent_trend_state`, `direction_relation=persistent_state`, and `directional_magnitude_threshold_required=false` for that recency mechanism. Judge modified calculations by their actual formula, not the indicator name.

For overlapping predicates, apply the signed mechanism in this order:

1. An entry opposing displacement from an equilibrium is `mean reversion`.
2. Otherwise, a required fresh outward structural breach is `breakout`.
3. Otherwise, a required finite-recent impulse or directional-oscillator magnitude is `momentum`.
4. Otherwise, a persistent directional state is `trend following`.
5. Use `volatility` only under its exclusive rule above.

As a final consistency check, verify the chosen family against the literal comparisons and order side. The rationale must name every mandatory direction-bearing entry condition and explain the applicable tie-break. Do not claim the code tests a boundary, equilibrium return, impulse, trend state, or volatility regime unless an executable entry predicate does so.

| Primary entry reason | Family |
| --- | --- |
| A finite recent impulse must exceed a magnitude or speed threshold and determines direction | `momentum` |
| A persistent directional state determines direction without requiring an unusually strong impulse | `trend following` |
| A displacement is expected to return toward an explicit equilibrium | `mean reversion` |
| A fresh outward breach of a pre-entry structural boundary determines direction | `breakout` |
| A volatility-regime condition is the alpha and direction is symmetric, secondary, and replaceable | `volatility` |

Examples:

- Moving-average trend filter plus opening-range entry: `breakout`.
- Moving-average state selects one pending-stop side, but execution still requires a later range breach: `breakout`.
- Recent-return entry plus ATR filter: `momentum`.
- Required finite-lookback directional-oscillator magnitude plus moving-average alignment: `momentum`.
- Recent-high/low breach plus a same-direction oscillator threshold: `breakout`.
- Bollinger displacement plus bullish trend filter: `mean reversion`.
- Moving-average crossover plus volatility-adjusted stop: `trend following`.
- Pullback to a moving average followed by continuation in an independently defined fast/slow trend state: `trend following`.
- Price crossing a long-term moving average into a persistent alignment state: `trend following`, not breakout.
- Price closing outside a Bollinger band and trading outward: `breakout`; trading back toward the midpoint: `mean reversion`.
- Compression plus buy above the range high: `breakout`.
- Volatility contraction followed by symmetric pending stops outside a range: `breakout`.
- A volatility-regime entry whose simple symmetric direction selector is explicitly secondary and replaceable: `volatility`.

## Composition Compatibility

The family label never changes Tiro's strategy-composition rules. Every `.mq5` still implements one simple strategy, uses one canonical family, and avoids strategy modes, family selectors, grids, pairs, simultaneous opposing positions, and other multi-leg logic. Conditions associated with other families may appear only as bounded filters or gates unless they are the strategy's non-replaceable alpha. A mirrored one-cancels-other pair of pending breakout entry orders is one breakout mechanism, provided the unfilled sibling is cancelled immediately after a fill; it does not authorize opposing live legs.

The classifier must return one exact lowercase canonical value. It must fail rather than return an unknown, combined, or inferred fallback family.
