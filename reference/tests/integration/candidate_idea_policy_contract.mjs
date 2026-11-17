import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  applyCandidateIdeaFamilyGuard,
  candidateIdeaPolicyViolations
} from "../../services/autonomous_loop/candidate_idea_policy.mjs";

const breakoutIdea = {
  strategy_family: "momentum",
  backbone_rules: {
    buy: "Close[1] > prior session high and ROC > 0",
    sell: "Close[1] < prior session low and ROC < 0"
  },
  alpha_signature: {
    family: "momentum",
    reference_structure: "High and low of the most recently completed session",
    entry_trigger: "Fresh close beyond the prior session boundary"
  }
};

const relabelled = applyCandidateIdeaFamilyGuard(breakoutIdea, {});
assert.equal(relabelled.strategy_family, "breakout");
assert.equal(relabelled.alpha_signature.family, "breakout");
assert.equal(relabelled.idea_family_guard.reason, "unambiguous_outward_pre_entry_boundary_breach");
assert.throws(
  () => applyCandidateIdeaFamilyGuard(breakoutIdea, { required_family: "momentum" }),
  /family contradiction.*requires momentum/i
);

// Reject the historical next-open confirmation before source authoring. Merely
// executing a completed-bar signal at the next open remains supported.
for (const rule of [
  "Buy if Close[1] > upper + buffer and Open[0] > upper + buffer.",
  "Sell if Close[1] < lower - buffer and open [ 0 ] < lower - buffer.",
  "Buy if High[0] > priorHigh.", "Sell if Low[0] < priorLow.", "Buy if Close[0] > EMA[1]."
]) assert.deepEqual(candidateIdeaPolicyViolations({ backbone_rules: { buy: rule } }), ["current_bar_price_signal"]);
for (const rule of [
  "Buy at the next bar open when Close[1] > priorHigh.",
  "Buy if Open[1] > boundary and Close[1] > boundary.",
  "Use completed bars only; do not read Open[0]."
]) assert.deepEqual(candidateIdeaPolicyViolations({ backbone_rules: { buy: rule } }), []);

assert.deepEqual(candidateIdeaPolicyViolations({
  backbone_rules: { buy: "Buy when tick_volume exceeds its volume average." }
}), ["volume_data"]);
assert.deepEqual(candidateIdeaPolicyViolations({
  backbone_rules: { buy: "Buy below session VWAP and exit on reversion to VWAP." },
  alpha_signature: { reference_structure: "Session VWAP computed from completed bars." }
}), ["volume_data"]);
assert.deepEqual(candidateIdeaPolicyViolations({
  logic_summary: "Fade displacement from the volume-weighted average price."
}), ["volume_data"]);
assert.deepEqual(candidateIdeaPolicyViolations({
  logic_summary: "Load a third-party indicator with iCustom() and use an external data feed."
}), ["external_dependency", "external_data"]);
assert.deepEqual(candidateIdeaPolicyViolations({
  logic_summary: "Price-only continuation with no volume data, no external indicator, and no machine learning."
}), []);
assert.deepEqual(candidateIdeaPolicyViolations({
  logic_summary: "Price-only continuation with no VWAP, without a volume-weighted average, and no volume input."
}), []);
assert.deepEqual(candidateIdeaPolicyViolations({
  logic_summary: "Price-only continuation that avoids VWAP, VWMA, volume-weighted prices, and all volume data."
}), []);
assert.deepEqual(candidateIdeaPolicyViolations({
  parameter_manifest: { fixed_standard_parameters: ["PERIOD_CURRENT", "PERIOD_D1"] }
}), ["alternate_timeframe_parameter"]);
assert.deepEqual(candidateIdeaPolicyViolations({
  logic_summary: "Compare the impulse with the prior completed server-day range.",
  parameter_manifest: { fixed_standard_parameters: ["PERIOD_CURRENT", "PRICE_CLOSE"] }
}), []);

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const runnerSource = fs.readFileSync(path.join(repoRoot, "services/autonomous_loop/runner.mjs"), "utf8");
const authoringRules = fs.readFileSync(path.join(repoRoot, "config/strategy_authoring_rules.md"), "utf8");
assert.match(
  runnerSource,
  /Do not propose VWAP, VWMA, volume-weighted prices, volume series, or any other volume-derived signal or filter\./
);
assert.doesNotMatch(authoringRules, /implement VWAP locally/i);
assert.match(authoringRules, /VWAP, VWMA, and all other volume-derived mechanisms are prohibited/i);

console.log(JSON.stringify({
  ok: true,
  contract: "candidate_idea_policy",
  blocks_prohibited_dependencies_before_source: true,
  keeps_candidate_prompt_and_authoring_rules_consistent: true,
  guards_unambiguous_breakouts_before_duplicate_check: true
}, null, 2));
