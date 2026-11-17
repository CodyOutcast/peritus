export const STRATEGY_FAMILIES = Object.freeze([
  "momentum",
  "trend following",
  "mean reversion",
  "breakout",
  "volatility"
]);

export const STRATEGY_DIRECTION_MECHANISMS = Object.freeze([
  "equilibrium_reversal",
  "structural_boundary_breach",
  "finite_recent_impulse",
  "persistent_trend_state",
  "volatility_regime"
]);

const STRATEGY_FAMILY_PRECEDENCE = Object.freeze([
  ["equilibrium_reversal", "mean reversion"],
  ["structural_boundary_breach", "breakout"],
  ["finite_recent_impulse", "momentum"],
  ["persistent_trend_state", "trend following"],
  ["volatility_regime", "volatility"]
]);

export const STRATEGY_FAMILY_DEFINITIONS = Object.freeze({
  momentum: "Enters in the direction of a finite recent directional impulse because the measured return, candle displacement, rate of change, speed, acceleration, or finite-lookback directional oscillator strength is unusually strong and expected to continue. The impulse magnitude or directional imbalance is required; a persistent trend state alone is not momentum.",
  "trend following": "Enters in the direction of a persistent directional state defined by smoothed-price alignment, slope, directional structure, or a trend regime. The state can remain valid across bars and does not require an unusually strong recent impulse. A pullback or retest remains trend following when the trade resumes in the direction of that independently defined state.",
  "mean reversion": "Enters opposite the signed displacement from an explicitly defined equilibrium or normal value because price is expected to return toward that equilibrium.",
  breakout: "Enters in the direction of a fresh breach of a structural price boundary formed before entry, such as a range extreme, prior high or low, support or resistance, or channel edge, because movement beyond that boundary is expected to continue.",
  volatility: "Uses an expected change in movement magnitude or variability as the primary entry-timing alpha. Direction must be mechanically symmetric, secondary, and replaceable without changing the volatility thesis; the strategy still opens only one permitted directional position mechanism at a time."
});

const LEGACY_STRATEGY_FAMILY_ALIASES = Object.freeze({
  "opening range breakout": "breakout",
  "breakout scalping": "breakout",
  "momentum scalping": "momentum",
  "trend following": "trend following",
  "mean reversion": "mean reversion"
});

function comparableFamily(value) {
  return String(value || "")
    .trim()
    .toLowerCase()
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ");
}

export function canonicalStrategyFamily(value) {
  const normalized = comparableFamily(value);
  return STRATEGY_FAMILIES.includes(normalized) ? normalized : "";
}

export function legacyCandidateRejectedFamily(value) {
  const normalized = comparableFamily(value);
  return canonicalStrategyFamily(normalized) || LEGACY_STRATEGY_FAMILY_ALIASES[normalized] || normalized;
}

export function requireCanonicalStrategyFamily(value, label = "strategy_family") {
  const family = String(value ?? "").trim();
  if (!STRATEGY_FAMILIES.includes(family)) {
    throw new Error(`${label} must be exactly one of: ${STRATEGY_FAMILIES.join(", ")}.`);
  }
  return family;
}

export function canonicalFamilyFromDirectionMechanisms(value) {
  const mechanisms = (Array.isArray(value) ? value : [])
    .map(normalizeDirectionMechanism)
    .filter(Boolean)
    .filter((item) => item.role !== "filter");
  for (const [mechanism, family] of STRATEGY_FAMILY_PRECEDENCE) {
    const matched = mechanisms.some((item) => {
      if (item.mechanism !== mechanism) return false;
      if (mechanism === "equilibrium_reversal") {
        return item.direction_relation === "opposes_displacement";
      }
      if (mechanism === "structural_boundary_breach") {
        return item.boundary_formed_before_entry === true && item.direction_relation === "outward_breach";
      }
      if (mechanism === "finite_recent_impulse") {
        return item.direction_relation === "same_direction" && item.directional_magnitude_threshold_required === true;
      }
      if (mechanism === "persistent_trend_state") {
        return item.direction_relation === "persistent_state";
      }
      if (mechanism === "volatility_regime") {
        return item.direction_relation === "symmetric_selector";
      }
      return true;
    });
    if (matched) return family;
  }
  return "";
}

export function normalizeDirectionMechanisms(value) {
  return (Array.isArray(value) ? value : [])
    .map(normalizeDirectionMechanism)
    .filter(Boolean);
}

export function unambiguousBreakoutFamilyFromSpecification(specification = {}) {
  const rules = specification?.backbone_rules && typeof specification.backbone_rules === "object"
    ? specification.backbone_rules
    : {};
  const alpha = specification?.alpha_signature && typeof specification.alpha_signature === "object"
    ? specification.alpha_signature
    : {};
  const alphaRules = alpha?.rules && typeof alpha.rules === "object" ? alpha.rules : {};
  const buyRule = familyGuardText([rules.buy, alphaRules.buy]);
  const sellRule = familyGuardText([rules.sell, alphaRules.sell]);
  const directionalContext = familyGuardText([
    alpha.directional_behavior,
    rules.sell,
    alphaRules.sell,
    specification.rule_summary,
    specification.logic_summary
  ]);
  const buyOutward = hasOutwardBuyBoundaryRule(buyRule);
  const sellOutward = hasOutwardSellBoundaryRule(sellRule);
  if (buyOutward && sellOutward) return "breakout";
  if (buyOutward && explicitlyLongOnly(directionalContext)) return "breakout";
  if (sellOutward && explicitlyShortOnly(directionalContext)) return "breakout";
  return "";
}

function normalizeDirectionMechanism(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const mechanism = String(value.mechanism || "").trim().toLowerCase();
  if (!STRATEGY_DIRECTION_MECHANISMS.includes(mechanism)) return null;
  const role = ["direction_bearing", "confirmation", "filter"].includes(String(value.role || "").trim().toLowerCase())
    ? String(value.role).trim().toLowerCase()
    : "direction_bearing";
  const directionRelation = [
    "opposes_displacement",
    "outward_breach",
    "same_direction",
    "persistent_state",
    "symmetric_selector",
    "none"
  ].includes(String(value.direction_relation || "").trim().toLowerCase())
    ? String(value.direction_relation).trim().toLowerCase()
    : "none";
  return {
    mechanism,
    role,
    direction_relation: directionRelation,
    boundary_formed_before_entry: value.boundary_formed_before_entry === true,
    directional_magnitude_threshold_required: value.directional_magnitude_threshold_required === true,
    evidence: String(value.evidence || "").trim().slice(0, 1000)
  };
}

function familyGuardText(values) {
  return values
    .flatMap((value) => value === undefined || value === null ? [] : [String(value)])
    .join(" ")
    .toLowerCase()
    .replace(/\s+/g, " ");
}

function hasOutwardBuyBoundaryRule(rule) {
  if (!rule) return false;
  const normalized = normalizeBoundaryRuleText(rule);
  return priceCrossesBoundary(normalized, "up");
}

function hasOutwardSellBoundaryRule(rule) {
  if (!rule) return false;
  const normalized = normalizeBoundaryRuleText(rule);
  return priceCrossesBoundary(normalized, "down");
}

function priceCrossesBoundary(rule, direction) {
  const price = String.raw`(?:\b(?:close(?:s)?|price|bid|ask)\b(?:\s*\[\s*\d+\s*\])?|\bcompleted\b[^.;]{0,40}\bclose(?:s)?\b)`;
  const comparator = direction === "up"
    ? String.raw`(?:>|\b(?:is\s+)?(?:above|beyond)\b|\b(?:breaks?|crosses?)\s+(?:above|beyond)\b)`
    : String.raw`(?:<|\b(?:is\s+)?(?:below|beyond)\b|\b(?:breaks?|crosses?)\s+(?:below|beyond)\b)`;
  const boundary = direction === "up" ? upperBoundaryPattern() : lowerBoundaryPattern();
  const direct = new RegExp(`${price}[^.;]{0,80}?${comparator}[^.;]{0,180}?${boundary}`, "i");
  if (direct.test(rule)) return true;
  const inverseComparator = direction === "up" ? String.raw`<` : String.raw`>`;
  const inverse = new RegExp(`${boundary}[^.;]{0,60}?${inverseComparator}[^.;]{0,80}?${price}`, "i");
  return inverse.test(rule);
}

function upperBoundaryPattern() {
  return String.raw`(?:` + [
    String.raw`\bhigh\s*\[\s*(?:[2-9]|\d{2,})\s*\]`,
    String.raw`\b(?:prior|previous|most\s+recently\s+completed|completed)\b[^.;]{0,120}\b(?:high|resistance|maximum|max|upper\s+(?:edge|band|boundary|channel))\b`,
    String.raw`\b(?:session|range|swing|donchian|opening\s+range|consolidation|structural)\b[^.;]{0,100}\b(?:high|resistance|maximum|max|upper\s+(?:edge|band|boundary|channel))\b`,
    String.raw`\b(?:resistance|upper\s+(?:edge|band|boundary|channel)|channel\s+upper\s+edge)\b`,
    String.raw`\b(?:prior|previous|completed|session|range|swing|donchian|opening|resistance)[a-z0-9_]*(?:high|upper|resistance)\b`,
    String.raw`\b[a-z0-9_]*ema[a-z0-9_]*(?:\s*\([^)]*\)|\s*\[[^\]]*\])?\s*\+\s*[^.;]{0,80}\b(?:atr|offset|buffer|deviation)\b`
  ].join("|") + String.raw`)`;
}

function lowerBoundaryPattern() {
  return String.raw`(?:` + [
    String.raw`\blow\s*\[\s*(?:[2-9]|\d{2,})\s*\]`,
    String.raw`\b(?:prior|previous|most\s+recently\s+completed|completed)\b[^.;]{0,120}\b(?:low|support|minimum|min|lower\s+(?:edge|band|boundary|channel))\b`,
    String.raw`\b(?:session|range|swing|donchian|opening\s+range|consolidation|structural)\b[^.;]{0,100}\b(?:low|support|minimum|min|lower\s+(?:edge|band|boundary|channel))\b`,
    String.raw`\b(?:support|lower\s+(?:edge|band|boundary|channel)|channel\s+lower\s+edge)\b`,
    String.raw`\b(?:prior|previous|completed|session|range|swing|donchian|opening|support)[a-z0-9_]*(?:low|lower|support)\b`,
    String.raw`\b[a-z0-9_]*ema[a-z0-9_]*(?:\s*\([^)]*\)|\s*\[[^\]]*\])?\s*-\s*[^.;]{0,80}\b(?:atr|offset|buffer|deviation)\b`
  ].join("|") + String.raw`)`;
}

function normalizeBoundaryRuleText(value) {
  return String(value || "")
    .toLowerCase()
    .replace(/\bhigh\s*[-/]\s*low\b/g, "range")
    .replace(/\blow\s*[-/]\s*high\b/g, "range")
    .replace(/\b[a-z0-9_]*midpoint[a-z0-9_]*\b/g, "central_reference")
    .replace(/\b(?:center|centre)\s*line\b/g, "central_reference")
    .replace(/\s+/g, " ")
    .trim();
}

function explicitlyLongOnly(value) {
  return /\blong[- ]only\b|\b(?:no|without)\s+(?:short|sell)\b|\b(?:short|sell)\s+(?:branch\s+)?(?:disabled|not\s+applicable)\b/i.test(value);
}

function explicitlyShortOnly(value) {
  return /\bshort[- ]only\b|\b(?:no|without)\s+(?:long|buy)\b|\b(?:long|buy)\s+(?:branch\s+)?(?:disabled|not\s+applicable)\b/i.test(value);
}

export function redactStrategyFamilyClassificationSource(source) {
  const headerPattern = /^(\s*(?:(?:\/\/+|\/\*+|\*+)\s*)?\|?\s*(?:Strategy ID|Variant ID|Strategy Name|Strategy Family|Intended Asset|Intended Timeframe|Rule(?: Summary)?|One-Sentence Rule Summary|Logic Summary|Backbone Name|Backbone Narrative|Backbone Rules|Backbone Tunables|Filters?|Filter List|Filter Rationale|Entry Logic|Exit Logic|Risk Logic|Time Filters?|Indicators?|Trade Directions?|Warnings?|Confidence)\s*:\s*)([^\r\n]*)(\r?)$/gim;
  return String(source || "").replace(headerPattern, (_line, prefix, value, carriageReturn = "") => {
    const suffixMatch = String(value).match(/\s*\*\/\s*$/) || String(value).match(/\s*\|\s*$/);
    return `${prefix}[redacted]${suffixMatch?.[0] || ""}${carriageReturn}`;
  });
}

export function strategyFamilyClassifierInstructions() {
  return [
    "Classify the strategy into exactly one canonical strategy family using its primary trade hypothesis and executable entry trigger.",
    "Return the exact lowercase family value. Do not invent a family and do not combine families.",
    "Ignore the filename, strategy name, declared family/header, timeframe, holding period, exits, and risk-management tools when choosing the family.",
    "First reconstruct the exact executable buy and sell predicates, including the compared values, inequality direction, and resulting order side. Base the label only on conditions the source actually evaluates; do not substitute an indicator's conventional use or one OHLC field for another.",
    "Distinguish the quantity being thresholded from its numeric scale. Aroon Up/Down calculated from bars since the highest high/lowest low measures extreme recency, not price-impulse magnitude. A required Aroon recency threshold, dominance, or crossing defines a persistent_trend_state with direction_relation=persistent_state and directional_magnitude_threshold_required=false; it is not finite_recent_impulse merely because values range from 0 to 100. Aroon-state continuation or EMA pullback/reclaim is trend following unless a separate qualifying impulse, structural breach, or equilibrium-reversal predicate takes precedence. Classify modified calculations by their actual formula, not the Aroon name.",
    "A filter or regime gate from another family does not change the family unless that condition is the non-replaceable alpha that makes the entry worth taking.",
    ...STRATEGY_FAMILIES.map((family) => `- ${family}: ${STRATEGY_FAMILY_DEFINITIONS[family]}`),
    "Objective decision rules:",
    "- A finite recent return, candle impulse, rate of change, speed, acceleration, or directional-oscillator imbalance must exceed a magnitude threshold and determines trade direction -> momentum.",
    "- Moving-average ordering or crossover, smoothed-price slope, price alignment with a central trend measure, directional structure, or another state that can remain valid across bars determines trade direction -> trend following.",
    "- Trade direction opposes displacement from an explicit mean, midpoint, regression value, or other equilibrium -> mean reversion.",
    "- A fresh breach of a pre-entry structural extreme, range, support/resistance level, or channel edge determines trade direction -> breakout.",
    "- A volatility-regime condition is the non-replaceable entry alpha while the long/short selector is deliberately simple, symmetric, secondary, and replaceable -> volatility.",
    "The label must agree with the signed trade direction: buying above or selling below a reference for continuation is not mean reversion; buying below or selling above for return toward an explicit equilibrium is mean reversion.",
    "A same-direction oscillator rule, such as buying above its neutral threshold and selling below the mirrored threshold, expresses continuation and is momentum when that finite-lookback directional imbalance is required. A low-trend, low-ADX, ranging, session, or other regime gate does not turn continuation into mean reversion; mean reversion still requires opposite-signed entry around an explicit equilibrium.",
    "When a mandatory finite-recent impulse or directional-oscillator magnitude condition aligns with a moving-average or trend-state filter, classify as momentum. Classify as trend following when the persistent directional state supplies the entry and no unusually strong finite-recent impulse is required.",
    "A required finite-lookback directional-oscillator magnitude threshold is not a replaceable filter merely because a moving-average state agrees with direction. If no entry can occur without that directional imbalance, classify the hybrid as momentum under the preceding tie-break.",
    "When entry requires price alignment with a moving average and a mirrored finite-lookback directional-oscillator magnitude threshold, and no structural boundary is breached, classify as momentum; the moving-average state is the trend filter and the required oscillator imbalance is the tie-break.",
    "A pullback, retest, or bounce around a moving average is trend following when trade direction remains aligned with an independently defined persistent trend state, such as fast/slow ordering or trend slope. It is not mean reversion merely because price revisits a central measure. Mean reversion requires the signed trade direction to oppose displacement from an equilibrium.",
    "A candle pattern is not breakout unless the executable predicate actually tests a breach of a structural boundary formed before entry. An unusually large directional candle or candle body relative to a magnitude threshold is momentum when that impulse determines direction.",
    "A moving average, regression value, midpoint, or other central-tendency measure is not a breakout boundary merely because price crosses it.",
    "Classify opening-range, Donchian, session-range, prior-high/low, support/resistance, and compression entries as breakout when a fresh outward breach determines direction.",
    "A trend state that only permits or selects one side of a structural breakout is a filter: if the order cannot enter until price later breaches the pre-entry boundary, classify the strategy as breakout. If trend alignment itself immediately triggers the order and no structural breach is required, classify it as trend following.",
    "A required same-direction oscillator threshold alongside a fresh outward breach is confirmation, not a competing family: classify as breakout because the pre-entry structural boundary supplies the entry event and location. Use momentum for the oscillator-plus-trend-state hybrid only when no structural boundary breach is required.",
    "Bollinger or envelope entries are mean reversion when they trade back toward the center and breakout when a fresh outward breach is the continuation trigger.",
    "ATR, Bollinger width, range, or another volatility measure used only as a filter, stop, sizing input, or threshold normalizer does not make a strategy volatility.",
    "A volatility strategy must explain how its one-strategy, one-position-at-a-time mechanism monetizes the volatility regime. A boundary breach that selects direction is breakout, not volatility.",
    "Apply volatility only after excluding the other four executable direction mechanisms. If buy execution requires price above a structural boundary and sell execution requires price below one, classify as breakout even when volatility compression or expansion is mandatory. Placing symmetric pending stops outside a range after a volatility gate is breakout because the boundary breach selects the trade direction.",
    "Use volatility only when no structural breach, equilibrium return, required directional impulse, or persistent trend state supplies the executable direction and the simple symmetric direction selector can genuinely be replaced without changing the volatility thesis.",
    "A reversal pattern without an explicit equilibrium target is not automatically mean reversion.",
    "For hybrids, identify the non-replaceable condition that supplies the economic reason and trade direction. A generic eligibility gate is a filter. If several conditions are required, ask which one could not be replaced by another simple gate without changing the thesis; classify by that mechanism.",
    "Set directional_magnitude_threshold_required=true only for a finite_recent_impulse mechanism whose signed return, displacement, rate of change, speed, acceleration, or directional-oscillator imbalance must exceed a nonzero magnitude threshold. Set it false for every other mechanism.",
    "A magnitude-free candle sign (close above/below open), close-vs-own-midpoint sign, or similarly trivial symmetric selector is not a family-qualifying finite_recent_impulse. For a volatility thesis, represent the non-replaceable variability condition as volatility_regime with role=direction_bearing and direction_relation=symmetric_selector; omit a separate impulse mechanism for the replaceable selector, or mark it non-qualifying with directional_magnitude_threshold_required=false.",
    "For overlapping predicates, apply the signed mechanism in this order: an entry opposing displacement from an equilibrium is mean reversion; otherwise a required fresh outward structural breach is breakout; otherwise a required finite-recent impulse or directional-oscillator magnitude is momentum; otherwise a persistent directional state is trend following; use volatility only under its exclusive rule above.",
    "Before returning, verify that the chosen family and rationale match the literal entry comparisons and order side. The rationale must name every mandatory direction-bearing entry condition and explain the applicable tie-break. Do not claim the source tests a boundary, equilibrium return, impulse, trend state, or volatility regime unless its executable predicates do so.",
    "Composition constraint: the label never permits multiple strategy modes, family selectors, grids, pairs, simultaneous opposing positions, or other multi-leg logic. Every EA still implements one simple strategy and one canonical family. A mirrored one-cancels-other pair of pending breakout entry orders is one breakout mechanism, not permission to hold opposing legs; the unfilled sibling must be cancelled immediately after a fill."
  ].join("\n");
}
