import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { candidateIdeaPolicyViolations, applyCandidateIdeaFamilyGuard } from "../../services/autonomous_loop/candidate_idea_policy.mjs";
import { SEARCH_ALLOCATION_MODES, scheduledSearchAllocationMode } from "../../services/autonomous_loop/search_allocation_policy.mjs";
import { boundedJsonExcerpt, candidateIdeaPromptLimits } from "../../services/autonomous_loop/model_prompt_budget.mjs";

const runner = readFileSync(new URL("../../services/autonomous_loop/runner.mjs", import.meta.url), "utf8").replace(/\r\n/g, "\n");
function definition(name) {
  const match = new RegExp(`^(?:async )?function ${name}\\(`, "m").exec(runner);
  assert.ok(match, name);
  const rest = runner.slice(match.index);
  const end = /\n(?:async )?function \w+\(/.exec(rest);
  return end ? rest.slice(0, end.index) : rest;
}
const context = {
  SEARCH_ALLOCATION_MODES, candidateIdeaPolicyViolations, applyCandidateIdeaFamilyGuard,
  sanitizeResearchText: (value, max) => String(value || "").slice(0, max),
  cleanObject: value => Object.fromEntries(Object.entries(value).filter(([, item]) => item != null && item !== ""))
};
vm.createContext(context);
vm.runInContext(runner.slice(runner.indexOf("const mechanismDiscoveryExitBriefs"), runner.indexOf("const mt5ProfileCleanupTargetNames")), context);
for (const name of ["buildMechanismDiscoveryBrief", "normalizeCandidateIdea", "assertGeneratedCandidateShape", "requireNonEmptyString",
  "requirePlainObject", "requireStringArray", "finiteNumberOrNull", "compactFilterNames", "compactOutcomeForGuidance", "topCounts",
  "rejectionReasonBucket", "buildRecentOutcomeGuidance", "externalResearchQuery"]) {
  vm.runInContext(definition(name), context);
}
// Invoke the real generated-shape gate from the idea adapter. The full source
// normalization and family guards have their own existing contract suites.
context.normalizeCandidate = (raw, _seed, options) => { context.assertGeneratedCandidateShape(raw, options); return raw; };
const raw = {
  strategy_name: "fixture", strategy_family: "momentum", intended_asset: "EURUSD", intended_timeframe: "M15",
  rule_summary: "Finite price impulse", logic_summary: "Finite price impulse", backbone_name: "Impulse", backbone_narrative: "Impulse",
  filter_rationale: "No optional filter needed", filters: [], primary_exit_mode: "price_invalidation",
  backbone_rules: { buy: "Buy on a strong completed-bar impulse", exit: "Exit on premise invalidation" }, backbone_tunables: {}, parameter_manifest: {},
  alpha_signature: { reference_structure: "Completed prices", non_replaceable_setup: "Finite impulse",
    entry_trigger: "Strong recent return", directional_behavior: "Impulse direction", entry_time_structure: "Setup then impulse",
    exits: ["Premise invalidation"], primary_exit: { mode: "price_invalidation", trigger: "Completed close invalidates the premise" } }
};
const seed = { symbol: "EURUSD", timeframe: "M15", required_family: "momentum", allocator: { discovery_ordinal: 4 },
  generation_failure_guidance: { recent_duplicate_concepts: ["Protected occupied core"] } };
const brief = context.buildMechanismDiscoveryBrief(seed);
assert.equal(brief.suggested_primary_exit.mode, "completed_bar_trailing");
assert.equal(brief.suggested_filter_count, 2);
assert.equal(brief.material_difference.minimum_changed_dimensions, 1);
assert.equal(brief.recent_core_exclusions[0], "Protected occupied core");
assert.ok(!Object.hasOwn(brief, "primary_exit") && !Object.hasOwn(brief, "filter_budget"));
for (const symbol of ["EURUSD", "USDJPY", "XAUUSD", "US500", "US30", "USTEC", "BTCUSD"]) {
  assert.equal(context.buildMechanismDiscoveryBrief({ ...seed, symbol }).suggested_filter_count, 2);
}
const modes = new Set();
for (let ordinal = 0; ordinal < 5; ordinal++) modes.add(context.buildMechanismDiscoveryBrief({ ...seed, allocator: { discovery_ordinal: ordinal } }).suggested_primary_exit.mode);
assert.equal(modes.size, 5);
for (const count of [0, 1, 2]) {
  const result = context.normalizeCandidateIdea({ ...raw, filters: Array.from({ length: count }, (_, i) => ({ name: `Independent filter ${i}` })) },
    { ...seed, design_brief: brief });
  assert.equal(result.primary_exit_mode, "price_invalidation");
  assert.equal(result.filters.length, count);
}
assert.throws(() => context.normalizeCandidateIdea({ ...raw, filters: [{}, {}, {}] }, seed), /more than two/);
assert.throws(() => context.normalizeCandidateIdea({ ...raw, alpha_signature: { ...raw.alpha_signature, primary_exit: { mode: "time_boundary", trigger: "Session end" } } }, seed), /must equal/);
assert.throws(() => context.normalizeCandidateIdea({ ...raw, primary_exit_mode: "invalid" }, seed), /unsupported/);
assert.throws(() => context.normalizeCandidateIdea({ ...raw, source: "void OnTick(){}" }, seed), /must not include a source/);
assert.throws(() => context.normalizeCandidateIdea({ ...raw, logic_summary: "Fade displacement from session VWAP" }, seed), /violates strategy policy: volume_data/);

const evaluation = (passed, pf, trades, reason) => ({ passed, metrics: { profit_factor: pf, trade_count: trades }, reason });
const conditions = [
  { asset: "EURUSD", timeframe: "M15", run_id: "EUR-failure", evaluation: evaluation(false, 1.2, 20, "trade count 20 below 400") },
  { asset: "USDJPY", timeframe: "M15", run_id: "UJ-success", evaluation: evaluation(true, 1.4, 500, "Broad characterization passed") },
  { asset: "EURUSD", timeframe: "H1", run_id: "EUR-success", evaluation: evaluation(true, 1.3, 450, "Broad characterization passed") },
  { asset: "US500", timeframe: "M15", run_id: "technical", broad_outcome: "failed", evaluation: evaluation(false, 0, 0, "Report missing") },
  { asset: "BTCUSD", timeframe: "M15", run_id: "metricless", evaluation: evaluation(false, null, null, "Report unavailable") },
  { asset: "US30", timeframe: "M15", evaluation: evaluation(false, 0.9, 400, "No measured run") },
  { asset: "GBPUSD", timeframe: "M15", run_id: "zero", evaluation: evaluation(false, 0, 0, "trade count 0 below 400") }
];
const modern = { strategy_id: "S", variant_id: "V1", run_id: "EUR-failure", evaluation: conditions[0].evaluation,
  initial_scout_results: conditions, expansion_results: [conditions[0]] };
const legacy = { strategy_id: "L", variant_id: "V2", run_id: "legacy", evaluation: evaluation(false, 0.9, 500, "profit factor below threshold") };
let rows = [modern, modern, legacy, { strategy_id: "No-result" }];
context.recentAutonomousLogRows = () => rows;
context.readStrategyOutcomeMetadata = row => ({ intended_asset: row.strategy_id === "L" ? "USDJPY" : "EURUSD",
  intended_timeframe: row.strategy_id === "L" ? "H1" : "M15", strategy_family: "momentum", backbone_name: "Shared impulse" });
const config = { recentOutcomeGuidanceLimit: 30 };
let guidance = context.buildRecentOutcomeGuidance(config, seed);
assert.equal(guidance.sample_size, 5, "Duplicate, technical and metricless runs do not count as new empirical observations.");
assert.equal(guidance.same_market_sample_size, 1);
assert.equal(guidance.rejected_count, 3);
assert.equal(guidance.approved_count, 2);
assert.equal(guidance.target_condition_rejection_reasons.length, 1);
assert.equal(guidance.target_condition_rejection_reasons[0].value, "trade_count_below_threshold");
assert.equal(guidance.recent_rejections[0].asset, "EURUSD");
assert.equal(guidance.recent_rejections[0].run_id, "EUR-failure");
assert.equal(guidance.recent_rejections[0].variant_id, "V1");
assert.equal(guidance.recent_rejections.find(item => item.run_id === "zero").trade_count, 0);
assert.equal(guidance.recent_approvals.find(item => item.run_id === "UJ-success").asset, "USDJPY");
assert.equal(guidance.recent_approvals.find(item => item.run_id === "EUR-success").timeframe, "H1");
for (const key of ["avoid_backbones", "weak_backbone_counts", "weak_family_counts", "common_rejection_reasons"]) assert.ok(!Object.hasOwn(guidance, key));
assert.match(guidance.instruction, /unchanged cores continue through their owner/);
let query = context.externalResearchQuery({ ...seed, recent_outcome_guidance: guidance });
assert.match(query, /address tested EURUSD M15 failure modes trade_count_below_threshold/);
assert.ok(!query.includes("profit_factor_below_threshold") && !query.includes("avoid"));
guidance = context.buildRecentOutcomeGuidance(config, { symbol: "US30", timeframe: "M15" });
assert.equal(guidance.target_condition_rejection_reasons.length, 0);
query = context.externalResearchQuery({ symbol: "US30", timeframe: "M15", recent_outcome_guidance: guidance });
assert.ok(!query.includes("failure modes"));
assert.equal(context.buildRecentOutcomeGuidance({ recentOutcomeGuidanceLimit: 0 }, seed), null);
rows = [{ strategy_id: "No-result" }];
assert.equal(context.buildRecentOutcomeGuidance(config, seed), null);

// Both success and failure examples stay in the existing prompt budget.
rows = [modern, modern, legacy];
const excerpt = boundedJsonExcerpt(context.buildRecentOutcomeGuidance(config, seed), candidateIdeaPromptLimits.recent_outcome_chars);
assert.ok(excerpt.length <= 3000);
assert.ok(excerpt.includes("EUR-failure") && excerpt.includes("UJ-success"));
assert.ok(!runner.includes("avoid_backbones") && !runner.includes("follow the exact filter budget"));
assert.match(runner, /novelty required; exit and filter suggestions advisory/);
const allocation = Array.from({ length: 100 }, (_, i) => scheduledSearchAllocationMode({ allocationNumber: i + 1, coveragePct: 70, mechanismDiscoveryPct: 10 }));
assert.equal(allocation.filter(mode => mode === "exploit").length, 20);
assert.equal(allocation.filter(mode => mode === "coverage").length, 70);
assert.equal(allocation.filter(mode => mode === "mechanism_discovery").length, 10);
console.log(JSON.stringify({ ok: true, advisory_design_accepts_zero_to_two_filters: true, chosen_exit_contract_preserved: true,
  mixed_condition_evidence_preserved: true, technical_failures_excluded: true, zero_trade_observation_preserved: true,
  no_blanket_backbone_ban: true, allocation: "20/70/10", external_calls: 0 }));
