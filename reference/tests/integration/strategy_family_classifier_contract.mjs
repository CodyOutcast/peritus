import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { boundedTextExcerpt, candidateIdeaPromptLimits } from "../../services/autonomous_loop/model_prompt_budget.mjs";

import {
  STRATEGY_FAMILIES,
  STRATEGY_FAMILY_DEFINITIONS,
  canonicalFamilyFromDirectionMechanisms,
  canonicalStrategyFamily,
  legacyCandidateRejectedFamily,
  normalizeDirectionMechanisms,
  redactStrategyFamilyClassificationSource,
  requireCanonicalStrategyFamily,
  strategyFamilyClassifierInstructions,
  unambiguousBreakoutFamilyFromSpecification
} from "../../services/strategy_family_classifier.mjs";

const expected = [
  "momentum",
  "trend following",
  "mean reversion",
  "breakout",
  "volatility"
];

assert.deepEqual(STRATEGY_FAMILIES, expected);
assert.deepEqual(Object.keys(STRATEGY_FAMILY_DEFINITIONS), expected);
// The designer sees a bounded excerpt of the same standard used by review.
// Keep the recency/impulse distinction intact in that actual prompt budget.
const ideaFamilyInstructions = boundedTextExcerpt(strategyFamilyClassifierInstructions(), candidateIdeaPromptLimits.family_classifier_chars);
assert.match(ideaFamilyInstructions, /Aroon Up\/Down calculated from bars since the highest high\/lowest low measures extreme recency, not price-impulse magnitude/);
assert.match(ideaFamilyInstructions, /Classify modified calculations by their actual formula, not the Aroon name/);

for (const family of expected) {
  assert.equal(requireCanonicalStrategyFamily(family), family);
  assert.equal(canonicalStrategyFamily(family.toUpperCase()), family);
  assert.match(strategyFamilyClassifierInstructions(), new RegExp(`- ${family.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}:`));
}

for (const invalid of ["", "Trend Following", "trend-following", "breakout scalping", "other"]) {
  assert.throws(() => requireCanonicalStrategyFamily(invalid), /must be exactly one of/);
}

assert.equal(legacyCandidateRejectedFamily("opening range breakout"), "breakout");
assert.equal(legacyCandidateRejectedFamily("breakout scalping"), "breakout");
assert.equal(legacyCandidateRejectedFamily("momentum scalping"), "momentum");

const breakoutFixtures = JSON.parse(readFileSync(resolve("tests/fixtures/strategy_family_breakout_regressions.json"), "utf8"));
assert.equal(breakoutFixtures.length, 8);
for (const fixture of breakoutFixtures) {
  assert.equal(
    unambiguousBreakoutFamilyFromSpecification(fixture),
    fixture.expected_family,
    `${fixture.variant_id} must be guarded as breakout before duplicate checking.`
  );
}
for (const nonBreakout of [
  {
    backbone_rules: { buy: "Buy when Close[1] > Close[2]", sell: "Sell when Close[1] < Close[2]" },
    alpha_signature: { reference_structure: "Two completed closes", entry_trigger: "Finite recent return exceeds a threshold" }
  },
  {
    backbone_rules: { buy: "Buy when Close[1] > EMA[1]", sell: "Sell when Close[1] < EMA[1]" },
    alpha_signature: { reference_structure: "Persistent moving-average state", entry_trigger: "Price remains aligned with the moving average" }
  },
  {
    backbone_rules: { buy: "Buy when Close[1] < lower channel", sell: "Sell when Close[1] > upper channel" },
    alpha_signature: { reference_structure: "Envelope around an equilibrium", entry_trigger: "Trade back toward the center" }
  },
  {
    backbone_rules: {
      buy: "ATR-normalized close velocity over the most recently completed liquid FX session > VelocityThreshold",
      sell: "ATR-normalized close velocity over the most recently completed liquid FX session < -VelocityThreshold"
    },
    alpha_signature: {
      reference_structure: "Most recently completed liquid FX session close series and ATR",
      entry_trigger: "ATR-normalized close velocity crosses the mirrored directional threshold"
    }
  },
  {
    backbone_rules: {
      buy: "On the first completed H1 bar after the cash session, close acceleration exceeds +AccelerationThreshold",
      sell: "On the first completed H1 bar after the cash session, close acceleration is below -AccelerationThreshold"
    },
    alpha_signature: {
      reference_structure: "Most recently completed cash-session close series",
      entry_trigger: "ATR-normalized close acceleration exceeds a finite directional threshold"
    }
  },
  {
    backbone_rules: {
      buy: "(Close[1] - SessionMidpoint) / ATR[1] > EntryThreshold",
      sell: "(SessionMidpoint - Close[1]) / ATR[1] > EntryThreshold"
    },
    alpha_signature: {
      reference_structure: "High-low range midpoint of the most recently completed session",
      entry_trigger: "Signed displacement from the midpoint exceeds a magnitude threshold"
    }
  },
  {
    backbone_rules: {
      buy: "Close[1] - Close[2] > 0.35 * ATR[1] and Close[1] is above EMA[1]",
      sell: "Close[2] - Close[1] > 0.35 * ATR[1] and Close[1] is below EMA[1]"
    },
    alpha_signature: {
      reference_structure: "Two completed closes, ATR, and EMA alignment",
      entry_trigger: "Completed-bar close impulse exceeds the ATR threshold"
    }
  },
  {
    backbone_rules: {
      buy: "Fast close ROC > FastRocThreshold and slow close ROC > 0 during the liquid session",
      sell: "Fast close ROC < -FastRocThreshold and slow close ROC < 0 during the liquid session"
    },
    alpha_signature: {
      reference_structure: "Close series of the most recently completed liquid FX session",
      entry_trigger: "Fast and slow finite-lookback ROC agree in direction"
    }
  }
]) {
  assert.equal(unambiguousBreakoutFamilyFromSpecification(nonBreakout), "");
}

for (const observedBreakout of [
  {
    backbone_rules: {
      buy: "ATR(14) > ATRThreshold AND Close[1] > High[2]",
      sell: "ATR(14) > ATRThreshold AND Close[1] < Low[2]"
    },
    alpha_signature: {
      reference_structure: "Prior completed bar high and low",
      entry_trigger: "Close breaches the prior bar edge after volatility expands"
    }
  },
  {
    backbone_rules: {
      buy: "Close[1] > most recently completed liquid FX session high + ATR[1] * Buffer",
      sell: "Close[1] < most recently completed liquid FX session low - ATR[1] * Buffer"
    },
    alpha_signature: {
      reference_structure: "High and low of the most recently completed liquid FX session",
      entry_trigger: "Completed close breaches the buffered session edge"
    }
  }
]) {
  assert.equal(unambiguousBreakoutFamilyFromSpecification(observedBreakout), "breakout");
}

const normalizedMechanisms = normalizeDirectionMechanisms([
  {
    mechanism: "persistent_trend_state",
    role: "filter",
    direction_relation: "persistent_state",
    boundary_formed_before_entry: false,
    directional_magnitude_threshold_required: false,
    evidence: "EMA alignment"
  },
  {
    mechanism: "finite_recent_impulse",
    role: "confirmation",
    direction_relation: "same_direction",
    boundary_formed_before_entry: false,
    directional_magnitude_threshold_required: true,
    evidence: "ATR displacement"
  },
  {
    mechanism: "structural_boundary_breach",
    role: "direction_bearing",
    direction_relation: "outward_breach",
    boundary_formed_before_entry: true,
    directional_magnitude_threshold_required: false,
    evidence: "Buy above prior session high and sell below prior session low"
  }
]);
assert.equal(canonicalFamilyFromDirectionMechanisms(normalizedMechanisms), "breakout");
assert.equal(canonicalFamilyFromDirectionMechanisms([
  {
    mechanism: "equilibrium_reversal",
    role: "direction_bearing",
    direction_relation: "opposes_displacement",
    boundary_formed_before_entry: true,
    directional_magnitude_threshold_required: false,
    evidence: "Buy below the mean and sell above it"
  },
  ...normalizedMechanisms
]), "mean reversion");
assert.equal(canonicalFamilyFromDirectionMechanisms([
  {
    mechanism: "volatility_regime",
    role: "direction_bearing",
    direction_relation: "symmetric_selector",
    boundary_formed_before_entry: false,
    directional_magnitude_threshold_required: false,
    evidence: "Volatility state with a replaceable symmetric selector"
  }
]), "volatility");
assert.equal(canonicalFamilyFromDirectionMechanisms([
  {
    mechanism: "volatility_regime",
    role: "direction_bearing",
    direction_relation: "symmetric_selector",
    boundary_formed_before_entry: false,
    directional_magnitude_threshold_required: false,
    evidence: "Volatility expansion is the non-replaceable entry thesis"
  },
  {
    mechanism: "finite_recent_impulse",
    role: "confirmation",
    direction_relation: "same_direction",
    boundary_formed_before_entry: false,
    directional_magnitude_threshold_required: false,
    evidence: "The completed candle sign only confirms the selected side"
  }
]), "volatility");
assert.equal(canonicalFamilyFromDirectionMechanisms([
  {
    mechanism: "finite_recent_impulse",
    role: "confirmation",
    direction_relation: "same_direction",
    boundary_formed_before_entry: false,
    directional_magnitude_threshold_required: false,
    evidence: "Confirmation without a direction-bearing mechanism"
  }
]), "");
assert.equal(canonicalFamilyFromDirectionMechanisms([
  {
    mechanism: "finite_recent_impulse",
    role: "direction_bearing",
    direction_relation: "same_direction",
    boundary_formed_before_entry: false,
    directional_magnitude_threshold_required: true,
    evidence: "Signed rate of change must exceed a nonzero magnitude threshold"
  }
]), "momentum");

const instructions = strategyFamilyClassifierInstructions();
assert.match(instructions, /primary trade hypothesis and executable entry trigger/i);
assert.match(instructions, /exact executable buy and sell predicates/i);
assert.match(instructions, /inequality direction/i);
assert.match(instructions, /buying above or selling below.*not mean reversion/i);
assert.match(instructions, /same-direction oscillator rule/i);
assert.match(instructions, /low-trend, low-ADX, ranging/i);
assert.match(instructions, /mandatory finite-recent impulse.*trend-state filter/i);
assert.match(instructions, /directional-oscillator magnitude threshold is not a replaceable filter/i);
assert.match(instructions, /moving average and a mirrored finite-lookback directional-oscillator magnitude threshold/i);
assert.match(instructions, /pullback, retest, or bounce around a moving average is trend following/i);
assert.match(instructions, /mean reversion requires the signed trade direction to oppose displacement/i);
assert.match(instructions, /candle pattern is not breakout unless/i);
assert.match(instructions, /literal entry comparisons and order side/i);
assert.match(instructions, /only permits or selects one side of a structural breakout is a filter/i);
assert.match(instructions, /cannot enter until price later breaches the pre-entry boundary/i);
assert.match(instructions, /same-direction oscillator threshold alongside a fresh outward breach is confirmation/i);
assert.match(instructions, /directional_magnitude_threshold_required=true only/i);
assert.match(instructions, /magnitude-free candle sign.*is not a family-qualifying finite_recent_impulse/i);
assert.match(instructions, /ATR, Bollinger width/i);
assert.match(instructions, /For hybrids/i);
assert.match(instructions, /apply the signed mechanism in this order/i);
assert.match(instructions, /rationale must name every mandatory direction-bearing entry condition/i);
assert.match(instructions, /finite recent return/i);
assert.match(instructions, /state that can remain valid across bars/i);
assert.match(instructions, /central-tendency measure is not a breakout boundary/i);
assert.match(instructions, /mechanically symmetric, secondary, and replaceable/i);
assert.match(instructions, /one-strategy, one-position-at-a-time/i);
assert.match(instructions, /Apply volatility only after excluding the other four executable direction mechanisms/i);
assert.match(instructions, /symmetric pending stops outside a range after a volatility gate is breakout/i);
assert.match(instructions, /never permits multiple strategy modes/i);
assert.doesNotMatch(STRATEGY_FAMILY_DEFINITIONS.momentum, /next few bars/i);
assert.doesNotMatch(STRATEGY_FAMILY_DEFINITIONS["trend following"], /remains aligned until/i);

const redactedSource = redactStrategyFamilyClassificationSource(`/* Strategy Family: OneLineFamilySentinel */
//| Rule Summary: DecoratedRuleSentinel |
/*
Strategy ID: MANUAL-ORB-SENTINEL
Variant ID: MANUAL-ORB-SENTINEL-V1
Strategy Name: BreakoutByName
Strategy Family: breakout
Rule: Buy a fresh breach of the range high.
Logic Summary: Breakout logic summary.
Backbone Name: Range breakout
Backbone Narrative: Trade a range breach.
Filter Rationale: A session gate limits entries.
*/
bool EntryHelper() { return true; }
`);
assert.doesNotMatch(redactedSource, /BreakoutByName/);
assert.doesNotMatch(redactedSource, /OneLineFamilySentinel|DecoratedRuleSentinel|MANUAL-ORB-SENTINEL/);
assert.doesNotMatch(redactedSource, /Strategy Family: breakout/);
assert.doesNotMatch(redactedSource, /fresh breach|Breakout logic summary|Range breakout|Trade a range breach|session gate/i);
assert.match(redactedSource, /Strategy Name: \[redacted\]/);
assert.match(redactedSource, /Strategy Family: \[redacted\]/);
assert.match(redactedSource, /Rule: \[redacted\]/);
assert.match(redactedSource, /Logic Summary: \[redacted\]/);
assert.match(redactedSource, /Backbone Name: \[redacted\]/);
assert.match(redactedSource, /Backbone Narrative: \[redacted\]/);
assert.match(redactedSource, /Filter Rationale: \[redacted\]/);
assert.match(redactedSource, /bool EntryHelper/);

const directToolServer = readFileSync(resolve("openclaw/plugins/tiro-tools/server.mjs"), "utf8");
const backtestRunner = readFileSync(resolve("scripts/run_backtest_pipeline.mjs"), "utf8");
const managementApi = readFileSync(resolve("services/management_api/server.mjs"), "utf8");
const backtestExample = JSON.parse(readFileSync(resolve("config/backtest_pipeline.example.json"), "utf8"));
const websiteContract = readFileSync(resolve("WEBSITE_API_CONTRACT.md"), "utf8");
assert.match(directToolServer, /has_canonical_strategy_family: isPersistableStrategyFamily/);
assert.match(backtestRunner, /requireCanonicalStrategyFamily\(strategyFamily, "spec strategy_family"\)/);
assert.match(managementApi, /stable mechanism-based backbone_name derived only from the mandatory executable entry sequence/i);
assert.match(managementApi, /include each condition that gates an otherwise complete backbone entry[\s\S]*including entry-session or entry-time gates/i);
assert.equal(backtestExample.strategy_family, "momentum");
assert.doesNotMatch(websiteContract, /"key": "trend", "label": "Trend"/);

console.log(JSON.stringify({
  ok: true,
  contract: "strategy_family_classifier",
  canonical_families: expected
}, null, 2));
