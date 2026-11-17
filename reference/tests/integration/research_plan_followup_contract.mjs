import { refinedBackboneTunables } from "../../services/autonomous_loop/refinement_edits.mjs";
import { withNewAssetStopDefaults, researchStopLossPercent } from "../../services/autonomous_loop/asset_stop_defaults.mjs";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { randomBytes } from "node:crypto";
import { learningLineageKey } from "../../services/autonomous_loop/learning_lineage.mjs";
import { assertFilterToggleSourceContract, restoreMissingFilterToggleContract } from "../../services/mql5_validation/filter_toggle_contract.mjs";
import { extractMql5Functions } from "../../services/mql5_validation/mql5_primitives.mjs";
import { candidateResearchPlan, researchCellDefaults, createResearchProgress, startResearchCell, finishResearchCell, eligibleResearchCells } from "../../services/autonomous_loop/research_plan.mjs";
import { duplicateAlphaAdjudicationPolicy, enforceDuplicateAlphaAdjudicationPromptBudget, normalizeDuplicateAdjudicationCases, duplicateAlphaAdjudicationMaxTokens } from "../../services/autonomous_loop/duplicate_alpha_policy.mjs";
import { canonicalAlphaRuleText } from "../../services/alpha_core_v3.mjs";
import { compareTargetResearchContext } from "../../services/autonomous_loop/research_context_selection.mjs";

const source = fs.readFileSync("services/autonomous_loop/runner.mjs", "utf8").replace(/\r\n/g, "\n");
const section = (start, end) => source.slice(source.indexOf(start), source.indexOf(end, source.indexOf(start) + start.length));
const evaluate = (code, name, context = {}) => vm.runInNewContext(`${code}\n${name}`, context);
const events = [];
const lessons = Array.from({ length: 20 }, (_, i) => ({ id: `lesson-${i}`, score: 0.8, metadata: { kind: "lesson", guidance_score: 90, text_preview: "Relevant lesson", tags: "near_miss" } }));
const summaries = Array.from({ length: 5 }, (_, i) => ({ id: `summary-${i}`, score: 0.9 - i / 10, metadata: { kind: "research_note", guidance_score: 50, text_preview: "Thesis and tested conditions", tags: "research_plan_summary" } }));
let lessonFailure = false;
let summaryFailure = false;
let calls = 0;
const guidance = evaluate(section("async function fetchMemoryGuidance", "async function fetchExternalResearchGuidance"), "fetchMemoryGuidance", {
  compareTargetResearchContext,
  learningLineageKey, sanitizeError: error => error.message, appendLog: event => events.push(event),
  safeCallTool: async (_client, name, args) => {
    calls++; assert.equal(name, "memory.search");
    if (args.filters.kind === "research_note") {
      assert.equal(args.top_k, 5);
      assert(!args.query.includes("generation lessons"));
      return summaryFailure ? null : { data: { matches: summaries } };
    }
    return lessonFailure ? null : { data: { matches: lessons } };
  }
});
const seed = { symbol: "US500", timeframe: "M15", strategy_id: "fixture", operator_idea: { title: "Cash open index hypothesis" } };
const chosen = await guidance({}, { useMemoryGuidance: true }, seed);
assert.equal(chosen.length, 8);
assert.deepEqual(Array.from(chosen.slice(0, 2), item => item.id), ["summary-0", "summary-1"]);
assert.equal(new Set(chosen.map(item => item.id)).size, 8);
assert.equal(events.at(-1).research_summary_count, 2);
assert(events.at(-1).guidance.every(item => !Object.hasOwn(item, "text_preview")));
summaryFailure = true;
assert.equal((await guidance({}, { useMemoryGuidance: true }, seed)).length, 8);
lessonFailure = true; summaryFailure = false;
assert.equal((await guidance({}, { useMemoryGuidance: true }, seed)).length, 5);
const beforeDisabled = calls;
assert.equal((await guidance({}, { useMemoryGuidance: false }, seed)).length, 0);
assert.equal(calls, beforeDisabled);

// Run the actual refinement handler and its model response validator together.
const lifecycle = "int OnInit(){return 0;}\nvoid OnDeinit(const int reason){}\nbool IsNewBar(){return true;}\ndouble CalculateLotsByRisk(double stop){return 1;}\n";
const validFilteredSource = lifecycle + "input bool UseFilters = true;\nbool PassesFilters(){ if(!UseFilters) return true; return false; }\nvoid OnTick(){ if(PassesFilters()) return; }";
const parent = { strategy_name: "fixture", filters: [{ name: "ATR filter" }], parameter_manifest: { filter_evaluation_inputs: ["UseFilters"] } };
let filterRequired = true;
let alwaysInvalid = false;
let modelCalls = 0;
const filterManifest = manifest => manifest?.filter_evaluation_inputs?.includes("UseFilters") === true;
const validateResponse = evaluate(section("function validateNearMissRefinementResponse", "function ideaGenerationModelConfig"), "validateNearMissRefinementResponse", {
  requireNonEmptyString: value => { assert(typeof value === "string" && value.length > 0); }, assertFilterEvaluationSourceContract: assertFilterToggleSourceContract, restoreMissingFilterToggleContract, extractMql5Functions
});
const refinement = evaluate(section("async function generateRefinementCandidate", "function validateNearMissRefinementResponse"), "generateRefinementCandidate", {
  authoringRulesPath: "rules", workspaceRoot: "fixture", readText: () => "", join: (...parts) => parts.join("/"), mql5PrimitivePromptGuide: () => "",
  metadataForCondition: () => filterRequired ? parent : { ...parent, filters: [], parameter_manifest: {} }, parentRefinementStrategyFamily: () => "breakout",
  candidateFromConditionSource: () => filterRequired ? parent : { ...parent, filters: [] }, nearMissRefinementJsonSchema: () => ({}),
  routineModelConfig: (_config, _temperature, options) => ({ api_key: "fixture", model: "fixture", ...options }),
  validateNearMissRefinementResponse: validateResponse, filterEvaluationManifestEnabled: filterManifest, intradayEntryGuardPrompt: () => "",
  refinedBackboneTunables, extractMqlInputs: () => [], extractMql5Functions,
  approvedTunableNames: () => new Set(), fixedParameterNames: () => new Set(), riskParameterNames: () => new Set(),
  historicalResearchManifest: value => value, objectOrDefault: (value, fallback) => value || fallback, normalizeCandidate: value => value,
  appendLog: event => events.push(event), sanitizeError: error => error?.message || "",
  modelCallFailureDetails: () => ({}),
  isFilterEvaluationSourceContractError: error => /violates the UseFilters contract/.test(error.message),
  deepSeekJson: async (config, messages) => {
    modelCalls++;
    const response = { source: modelCalls === 1 || alwaysInvalid ? lifecycle + "void OnTick(){}" : validFilteredSource, change_rationale: "Bounded refinement" };
    if (modelCalls === 2) assert(messages[0].content.includes("missing_use_filters_input"));
    try { return config.validateResponse(response); } catch (error) { error.failure_stage = "model_response_validation"; throw error; }
  }
});
const refineSeed = { strategy_id: "fixture", variant_id: "fixture-V2", symbol: "US500", timeframe: "M15" };
const repaired = await refinement({ modelMaxTokens: 1000 }, refineSeed, {}, validFilteredSource, { stage: "optimization" });
assert.equal(modelCalls, 2);
assert.equal(repaired.source, validFilteredSource);
modelCalls = 0; alwaysInvalid = true;
await assert.rejects(refinement({ modelMaxTokens: 1000 }, refineSeed, {}, validFilteredSource, { stage: "optimization" }), /violates the UseFilters contract/);
assert.equal(modelCalls, 2, "Contract recovery must remain bounded.");
modelCalls = 0; filterRequired = false;
assert.equal((await refinement({}, refineSeed, {}, lifecycle + "void OnTick(){}", {})).source, lifecycle + "void OnTick(){}");
assert.equal(modelCalls, 1, "Unfiltered strategies must not gain a diagnostic filter input.");
const repairMatcher = evaluate(section("function isFilterEvaluationSourceContractError", "function relabelFreeCandidateFromSemanticReview"), "isFilterEvaluationSourceContractError", { sanitizeError: error => error.message });
assert(repairMatcher(new Error("Filtered candidate source violates the UseFilters contract: missing_passes_filters_bypass.")));
assert(!repairMatcher(new Error("Source family mismatch")));
const omittedToggle = lifecycle + "input double RiskPercent = 1;\nbool PassesFilters(){ return CheckAtrFilter(); }\nvoid OnTick(){ if(!PassesFilters()) return; ExecuteEntry(); }";
const restoredToggle = restoreMissingFilterToggleContract(omittedToggle);
assertFilterToggleSourceContract(restoredToggle);
assert(restoredToggle.includes("return CheckAtrFilter();"));
assert(restoredToggle.includes("if(!PassesFilters()) return; ExecuteEntry();"));
assert.equal(restoreMissingFilterToggleContract(restoredToggle), restoredToggle);
assert.equal(validateResponse({ source: omittedToggle, change_rationale: "Preserved filter logic" }, { requireFilterEvaluation: true }).source, restoredToggle);
assert.throws(() => restoreMissingFilterToggleContract(omittedToggle.replace("ExecuteEntry();", "if(UseFilters) ExecuteEntry();")), /violates the UseFilters contract/);
assert.throws(() => restoreMissingFilterToggleContract(validFilteredSource.replace("= true", "= false")), /violates the UseFilters contract/);
const rejectedRefinement = evaluate(section("async function runRejectedNearMissRefinementCycle", "async function rejectSupersededForwardCondition"), "runRejectedNearMissRefinementCycle", {
  objectOrDefault: (value, fallback) => value || fallback, stageLabel: value => value, writeHeartbeat: () => {}, appendLog: () => {}, callTool: async () => ({}), hasCoreMetrics: () => true,
  handleConditionNearMiss: async () => ({ result: "failed", work_item_status: "failed", error: "Contract failure" })
});
assert.equal((await rejectedRefinement({}, {}, { refinement_metrics: { profit_factor: 1.2, trade_count: 400 } }, 1)).work_item_status, "failed", "Dedicated refinement work must propagate failure to the worker summary.");

// Known zero trades must be recorded once; missing metrics must still fail.
const metricNumber = evaluate(section("function metricNumber", "function cleanupTemporaryCompileArtifacts"), "metricNumber");
const hasCoreMetrics = evaluate(section("function hasCoreMetrics", "function hasResearchObservation"), "hasCoreMetrics");
const hasObservation = evaluate(section("function hasResearchObservation", "function evaluateOptimizedMetrics"), "hasResearchObservation", { metricNumber });
let recorded;
const scout = evaluate(section("async function recordBroadScoutResult", "function selectExpansionAnchorScout"), "recordBroadScoutResult", {
  candidateResearchPlan, hasResearchObservation: hasObservation, hasCoreMetrics,
  evaluateBacktest: () => ({ passed: false, reason: "Zero trades", metrics: { profit_factor: 0, trade_count: 0 } }),
  metricsForStorage: metrics => ({ profit_factor: metrics.profit_factor, trade_count: metrics.total_trades }),
  appendLog: () => {}, safeWriteEvent: async () => {}, objectOrDefault: (value, fallback) => value || fallback,
  conditionIdFor: () => "condition-fixture", extractMqlInputs: () => [], isNearMissBroad: () => false,
  callTool: async (_client, name, args) => { assert.equal(name, "strategy.record_condition"); recorded = args; return { data: {} }; }
});
const plan = { version: 1, thesis: "fixture", applicability: { assets: ["US500"], timeframes: ["M15"] }, initial_conditions: [{ asset: "US500", timeframe: "M15", phase: "initial", parameters: {} }], followup_conditions: [], max_attempts: 2, max_attempts_per_condition: 2 };
const candidate = { strategy_id: "fixture", variant_id: "fixture-V1", symbol: "US500", timeframe: "M15", source: "verified", parameter_manifest: { research_plan: plan } };
const zero = await scout({}, {}, candidate, { run_id: "run-zero", parsed: { data: { metrics: { profit_factor: 0, total_trades: 0 }, trade_count: 0 } } }, { verifyPostflight: true });
assert.equal(zero.broad_outcome, "rejected");
assert.equal(zero.metric_gate, "zero_trades");
assert.equal(recorded.evaluation.empirical, false, "Zero trades cannot count as valid yield or a profitability lesson.");
const progress = finishResearchCell(startResearchCell(createResearchProgress(plan, "hash"), plan.initial_conditions[0]), zero);
assert.equal(progress.cells[0].status, "completed");
assert.equal(eligibleResearchCells(progress).length, 0);
for (const metrics of [{}, { profit_factor: null, total_trades: 0 }, { profit_factor: 0 }, { profit_factor: 1, total_trades: -1 }]) {
  await assert.rejects(scout({}, {}, candidate, { parsed: { data: { metrics } } }), /technical failure/);
}

// A planned input-name mismatch now recovers within the existing source retry.
const plannedCandidate = { ...candidate, parameter_manifest: { ...candidate.parameter_manifest, thesis_inputs: ["BaselineBars"], research_plan: { ...plan, initial_conditions: [{ ...plan.initial_conditions[0], parameters: { BaselineBars: 48 } }] } } };
const extractNewInputs = text => [{ name: "StopLossPercent", type: "double", value: 1 },
  ...(text.includes("BaselineBars") ? [{ name: "BaselineBars", type: "int", value: 96 }] : [])];
const validateDefaults = evaluate(section("function validateCandidateResearchDefaults", "function researchContinuationId"), "validateCandidateResearchDefaults", {
  candidateResearchPlan, researchCellDefaults, extractMqlInputs: extractNewInputs
});
const retryStage = evaluate(section("async function generateCandidateStageWithRetries", "function generatedCandidateStrategyName"), "generateCandidateStageWithRetries", {
  randomBytes, modelAttemptLoopConfig: config => config, modelRetryGuidance: error => error?.message || "", appendLog: () => {}, sanitizeError: error => error.message,
  modelGenerationRetryDelayMs: () => 0, modelRetryRoutingTier: () => null, isRetryableModelProviderFailure: () => false,
  modelCallFailureDetails: () => ({}), terminalCandidateFailure: error => error, sleep: async () => {}
});
let generated = 0;
const generateSource = evaluate(section("async function generateCandidateSourceWithRetries", "async function generateCandidateStageWithRetries"), "generateCandidateSourceWithRetries", {
  withNewAssetStopDefaults, researchStopLossPercent, extractMqlInputs: extractNewInputs,
  applyInputDefaults: evaluate(section("function applyInputDefaults", "function sourceWithMt5OptimizerRanges"), "applyInputDefaults", { escapeRegExp: value => value, formatMqlValue: String }),
  generateCandidateStageWithRetries: retryStage, normalizeCandidate: value => value, validateCandidateResearchDefaults: validateDefaults,
  generateCandidateSource: async (_config, _candidate, retryMessage) => { generated++; if (generated === 2) assert(retryMessage.includes("BaselineBars")); return { source: "input double StopLossPercent = 1;\n" + (generated === 1 ? "input int WrongName = 96;" : "input int BaselineBars = 96;") }; }
});
assert((await generateSource({ modelGenerationAttempts: 2 }, refineSeed, plannedCandidate)).source.includes("BaselineBars"));
assert.equal(generated, 2);

// Fit all five portfolio obligations plus a research parent, retaining the
// material trigger/exit details that used to be cut after about 85 characters.
const cleanObject = value => Object.fromEntries(Object.entries(value).filter(([, item]) => item !== undefined && item !== null && item !== ""));
const sanitizeResearchText = (value, length) => String(value || "").slice(0, length);
const compactCore = evaluate(section("function compactAdjudicationCore", "function matchedStrategyIds"), "compactAdjudicationCore", {
  cleanObject, sanitizeResearchText, objectOrDefault: (value, fallback) => value || fallback, canonicalAlphaRuleText
});
const alpha = { reference_structure: "reference ".repeat(30), non_replaceable_setup: "setup ".repeat(50), entry_trigger: "context ".repeat(20) + "material entry trigger after a fresh boundary breach", directional_behavior: "symmetric long and short", entry_time_structure: "completed bar timing ".repeat(15), primary_exit: { mode: "price invalidation", trigger: "exit context ".repeat(10) + "material thesis invalidation at the captured entry anchor" }, rules: { buy: "entry mechanism ".repeat(20), exit: "exit mechanism ".repeat(20) } };
const core = compactCore(alpha);
assert(core.trigger.includes("material entry trigger"));
assert(core.primary_exit.trigger.includes("material thesis invalidation"));
const obligations = Array.from({ length: 6 }, (_, i) => ({ case_id: i < 5 ? `portfolio_${i + 1}` : "research_parent", role: i < 5 ? "portfolio_reference" : "research_parent", lifecycle_cohort: i < 5 ? "portfolio_reference" : "rejected", parent_strategy_id: i === 5 ? "parent-fixture" : null, evidence_stage: "broad_characterization", observed_failure_or_uncertainty: "Weak empirical performance", core_similarity: 0.51, dimension_similarity: { reference: 0.5, setup: 0.6, trigger: 0.4, primary_exit: 0.6 }, historical_core: core, parent_evidence: i === 5 ? { evidence_stage: "broad_characterization", observation: "observed outcome ".repeat(15) } : undefined }));
let adjudicationCalls = 0;
const adjudicate = evaluate(section("async function adjudicateDuplicateAlpha", "function duplicateAdjudicationEvidenceError"), "adjudicateDuplicateAlpha", {
  routineModelConfig: () => ({ api_key: "fixture" }), duplicateAlphaAdjudicationMaxTokens, isRetryableModelProviderFailure: () => false,
  compactAdjudicationCore: compactCore, cleanObject, duplicateAdjudicationObligations: () => obligations,
  enforceDuplicateAlphaAdjudicationPromptBudget, normalizeDuplicateAdjudicationCases, duplicateAlphaAdjudicationPolicy,
  duplicateAdjudicationEvidenceError: message => new Error(message),
  deepSeekJson: async (_config, messages) => {
    adjudicationCalls++;
    const input = JSON.parse(messages[1].content);
    assert.equal(input.cases.length, 6);
    assert(input.cases.every(item => item.historical_core.trigger.includes("material entry trigger")));
    return { cases: input.cases.map(item => ({ case_id: item.case_id, same_core_alpha: false, material_difference: "trigger", reason: "A material entry trigger differs from the stored trigger." })), mechanism_reason: "The new trigger addresses the parent's weak evidence.", expected_effect: "Improve signal selectivity." };
  }
});
const verdict = await adjudicate({ duplicateAdjudicationTimeoutMs: 90000 }, { alpha_signature: alpha }, { adjudication_mode: "learning_delta" });
assert.equal(verdict.case_count, 6);
assert.equal(verdict.portfolio_case_count, 5);
assert.equal(verdict.research_parent_case_count, 1);
assert(verdict.prompt_char_count < duplicateAlphaAdjudicationPolicy.prompt_max_chars);
assert.equal(adjudicationCalls, 1, "The complete bounded cases should fit one adjudication call.");
console.log(JSON.stringify({ ok: true, research_guidance_reserved: true, refinement_filter_recovery_bounded: true, zero_trades_not_repeated: true, missing_metrics_still_fail: true, planned_inputs_recover: true }));
