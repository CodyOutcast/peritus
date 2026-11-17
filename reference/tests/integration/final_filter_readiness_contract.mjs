import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { finalFilterReadinessFingerprint, prepareFinalFilterCandidate } from "../../services/autonomous_loop/final_filter_readiness.mjs";
import { assertFilterToggleSourceContract } from "../../services/mql5_validation/filter_toggle_contract.mjs";

const legacySource = "input double Lookback = 10;\nbool PassesFilters(){return true;}\nvoid OnTick(){if(PassesFilters()) return;}\n";
const candidate = { source: legacySource, filters: [{ name: "session" }], parameter_manifest: { thesis_inputs: ["Lookback"] } };
const before = JSON.stringify(candidate);
const recovered = prepareFinalFilterCandidate(candidate, true);
assert.equal(JSON.stringify(candidate), before, "Recovery must not rewrite the frozen parent or its metadata.");
assertFilterToggleSourceContract(recovered.candidate.source);
assert.ok(recovered.candidate.source.includes("void OnTick(){if(PassesFilters()) return;}"));
assert.ok(recovered.candidate.source.includes("if(!UseFilters) return true;return true;"));
assert.deepEqual(recovered.candidate.parameter_manifest.thesis_inputs, ["Lookback"]);
assert.deepEqual(recovered.candidate.parameter_manifest.filter_evaluation_inputs, ["UseFilters"]);
assert.equal(recovered.readiness.manifest_recovered, true);
assert.equal(recovered.readiness.diagnostic_wiring_restored, true);
const existingToggle = { ...candidate, source: recovered.candidate.source };
assert.equal(prepareFinalFilterCandidate(existingToggle, true).candidate.source, existingToggle.source);
assert.deepEqual(prepareFinalFilterCandidate(recovered.candidate, true).readiness, {
  status: "ready", manifest_recovered: false, diagnostic_wiring_restored: false
});
assert.equal(prepareFinalFilterCandidate({ ...candidate, filters: [] }, false).readiness.status, "not_required");
assert.throws(() => prepareFinalFilterCandidate(candidate, false), error => error.final_filter_readiness.reason === "disabled");
assert.throws(() => prepareFinalFilterCandidate({ ...candidate, source: "void OnTick(){}" }, true),
  error => error.final_filter_readiness.reason === "source_toggle_contract_missing");
assert.throws(() => prepareFinalFilterCandidate({ ...existingToggle, source: existingToggle.source + "bool Unsafe(){return UseFilters;}" }, true),
  /use_filters_outside_passes_filters/);
assert.throws(() => prepareFinalFilterCandidate({ ...existingToggle, source: existingToggle.source.replace("UseFilters = true", "UseFilters = false") }, true),
  /keep its filters enabled/);

const runner = readFileSync(new URL("../../services/autonomous_loop/runner.mjs", import.meta.url), "utf8").replace(/\r\n/g, "\n");
function definition(name) {
  const begin = runner.indexOf(`function ${name}(`);
  return runner.slice(runner.slice(begin - 6, begin) === "async " ? begin - 6 : begin, runner.indexOf("\n}", begin) + 2);
}
const updates = [];
const config = { filterEfficiencyEvaluationEnabled: false, finalReoptimizationRetryCooldownMinutes: 60 };
const metadata = { parameter_manifest: candidate.parameter_manifest, filters: candidate.filters };
const context = {
  finalFilterReadinessFingerprint, prepareFinalFilterCandidate,
  objectOrDefault: (value, fallback) => value && typeof value === "object" ? value : fallback,
  conditionSourcePaths: () => ({ source: "frozen.mq5", metadata: "frozen.json" }), localWorkRoot: ".",
  readText: () => legacySource, readJson: () => metadata, existsSync: () => true,
  candidateFromConditionSource: () => candidate, strategyNameForCondition: value => value, applyHeaderMetadata: value => value,
  writeHeartbeat: () => {}, appendLog: () => {}, nowIso: () => "2026-10-17T00:00:00Z", sanitizeError: error => error.message,
  callTool: async (_client, tool, payload) => { assert.equal(tool, "strategy.update_condition"); updates.push(payload); },
  safeWriteEvent: async () => {},
  validateWithRepairs: () => assert.fail("Disabled filter evaluation must block before model or MT5 work."),
  compileWithRepairs: () => assert.fail("Blocked prerequisites must not compile or optimize.")
};
vm.createContext(context);
for (const name of ["finalReoptimizationFailureControl", "finalReoptimizationRetryEligible", "recordFinalReoptimizationFailure", "runConditionFinalReoptimizationCycle"]) {
  vm.runInContext(definition(name), context);
}
const condition = { strategy_id: "S", variant_id: "S-V1", condition_id: "C", asset: "XAUUSD", timeframe: "M10", status: "forward_passed" };
const result = await context.runConditionFinalReoptimizationCycle({}, config, condition, 1);
assert.equal(result.result, "failed");
assert.equal(updates.length, 1);
assert.equal(updates[0].status, "forward_passed");
const failure = updates[0].final_reoptimization_search_plan.failure_control;
assert.equal(failure.retry_after, null);
assert.equal(failure.filter_readiness_block.reason, "disabled");
const blocked = { ...condition, final_reoptimization_search_plan_json: updates[0].final_reoptimization_search_plan };
assert.equal(context.finalReoptimizationRetryEligible(blocked, Date.now(), config), false);
assert.equal(context.finalReoptimizationRetryEligible(blocked, Date.now(), { ...config, filterEfficiencyEvaluationEnabled: true }), true);
metadata.parameter_manifest = { ...metadata.parameter_manifest, filter_evaluation_inputs: ["UseFilters"] };
assert.equal(context.finalReoptimizationRetryEligible(blocked, Date.now(), config), true);
metadata.parameter_manifest = candidate.parameter_manifest;
const oldDeferred = { ...condition, final_reoptimization_search_plan_json: {
  filter_evaluation: { status: "skipped", reason: "legacy_missing_manifest_contract" },
  failure_control: { retry_after: "2999-01-01T00:00:00Z" }
} };
assert.equal(context.finalReoptimizationRetryEligible(oldDeferred, Date.now(), config), true);
oldDeferred.final_reoptimization_search_plan_json.failure_control.operator_source_review_required = true;
assert.equal(context.finalReoptimizationRetryEligible(oldDeferred, Date.now(), config), false);

// A legacy candidate must carry recovered metadata through final confirmation and evidence.
let accepted = null;
let finalRuns = 0;
Object.assign(context, {
  candidateFromConditionSource: (_condition, meta, source) => ({ ...candidate, source, parameter_manifest: meta.parameter_manifest }),
  createRepairHistory: () => ({}), validateWithRepairs: async (_client, _config, c) => c,
  applyInputDefaults: source => source,
  compileWithRepairs: async () => ({ data: { source_verification: { approved: true } } }),
  cleanupTemporaryCompileArtifacts: () => {}, extractMqlInputs: () => [], conditionInputParameters: () => ({}),
  loadFinalReoptimizationIncumbent: async () => null, finalMetricsRowFromStoredCondition: () => null,
  buildFinalReoptimizationPlan: () => ({ parameters: [] }),
  runFinalBacktest: async () => { finalRuns++; return { run_id: `R${finalRuns}`, parsed: { data: { metrics: { profit_factor: 1.5, trade_count: 800 } } } }; },
  summarizeMetrics: metrics => metrics, evaluateFinalMetrics: () => ({ passed: true, reason: "passed" }),
  updateCurrentWorkItem: () => {}, candidateWithFinalReoptimizationParameters: c => c,
  hasCoreMetrics: () => true,
  maybeRunFilterEfficiencyEvaluation: async (_client, _config, _condition, c, source) => {
    assert.deepEqual(c.parameter_manifest.filter_evaluation_inputs, ["UseFilters"]);
    assertFilterToggleSourceContract(source);
    return { status: "completed" };
  },
  finishConditionFinalReoptimization: async (_client, _config, _condition, result) => { accepted = result; }
});
const happyResult = await context.runConditionFinalReoptimizationCycle({}, { ...config, filterEfficiencyEvaluationEnabled: true }, condition, 2);
assert.ok(accepted, JSON.stringify(happyResult));
assert.equal(accepted.status, "stored_for_review");
assert.equal(finalRuns, 2);
assert.equal(accepted.searchPlan.filter_readiness.manifest_recovered, true);
assert.equal(JSON.stringify(candidate), before);
console.log(JSON.stringify({ ok: true, legacy_recovery: true, frozen_parent_preserved: true,
  blocks_before_paid_work: true, forward_evidence_preserved: true, changed_prerequisite_retries: true }));
