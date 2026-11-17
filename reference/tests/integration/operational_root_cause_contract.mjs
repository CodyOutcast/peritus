import { refinedBackboneTunables } from "../../services/autonomous_loop/refinement_edits.mjs";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { extractMql5Functions } from "../../services/mql5_validation/mql5_primitives.mjs";
import { assertFilterToggleSourceContract, restoreMissingFilterToggleContract } from "../../services/mql5_validation/filter_toggle_contract.mjs";
import { normalizeResearchPlan, researchCellDefaults } from "../../services/autonomous_loop/research_plan.mjs";

const runner = readFileSync(new URL("../../services/autonomous_loop/runner.mjs", import.meta.url), "utf8").replace(/\r\n/g, "\n");
function definition(name) {
  const match = new RegExp(`^(?:async )?function ${name}\\(`, "m").exec(runner);
  assert.ok(match, name);
  const rest = runner.slice(match.index);
  const end = /\n(?:async )?function \w+\(/.exec(rest);
  return end ? rest.slice(0, end.index) : rest;
}
const parent = `// VERIFIED_PARENT_AND_EXECUTION_SENTINEL
input double RiskPercent = 1;
input bool UseFilters = true;
int OnInit(){return 0;}
void OnDeinit(const int reason){}
bool IsNewBar(){return true;}
double CalculateLotsByRisk(double stop){return 1;}
bool PassesFilters(){if(!UseFilters) return true; return true;}
void OnTick(){if(IsNewBar() && PassesFilters()) CalculateLotsByRisk(1);}`;
const metadata = { strategy_name: "fixture", strategy_family: "momentum", filters: [{ name: "session filter" }],
  parameter_manifest: { thesis_inputs: ["Lookback"], filter_evaluation_inputs: ["UseFilters"],
    research_plan: { thesis: "UNRELATED_MULTI_CONDITION_CONTEXT" }, research_plan_provenance: { thesis: "UNRELATED_LEGACY_CONTEXT" } },
  alpha_signature: { entry_trigger: "unchanged impulse" } };
let calls = 0;
let alwaysIncomplete = false;
const context = {
  refinedBackboneTunables, extractMqlInputs: () => [],
  approvedTunableNames: () => new Set(), fixedParameterNames: () => new Set(), riskParameterNames: () => new Set(),
  extractMql5Functions, assertFilterEvaluationSourceContract: assertFilterToggleSourceContract, restoreMissingFilterToggleContract,
  workspaceRoot: ".", authoringRulesPath: "unused", join: (...args) => args.join("/"), readText: () => "",
  mql5PrimitivePromptGuide: () => "", metadataForCondition: () => metadata,
  parentRefinementStrategyFamily: () => "momentum", candidateFromConditionSource: () => metadata,
  routineModelConfig: (_, __, options) => ({ api_key: "mock", ...options }),
  intradayEntryGuardPrompt: () => "", filterEvaluationManifestEnabled: value => value?.filter_evaluation_inputs?.includes("UseFilters"),
  historicalResearchManifest: value => value, normalizeCandidate: value => value, objectOrDefault: (value, fallback) => value || fallback,
  sanitizeError: error => error.message, appendLog: () => {}, modelCallFailureDetails: () => ({})
};
vm.createContext(context);
for (const name of ["requireNonEmptyString", "isFilterEvaluationSourceContractError", "validateNearMissRefinementResponse", "nearMissRefinementJsonSchema", "generateRefinementCandidate"]) {
  vm.runInContext(definition(name), context);
}
const fragment = "// INCOMPLETE_REFINEMENT_SENTINEL\nvoid OnTick(){ int changed=42; }";
context.deepSeekJson = async (config, messages, budget) => {
  calls++; budget.remaining--;
  assert.ok(messages[1].content.includes("VERIFIED_PARENT_AND_EXECUTION_SENTINEL"));
  assert.ok(!messages[1].content.includes("UNRELATED_MULTI_CONDITION_CONTEXT"));
  assert.ok(!messages[1].content.includes("UNRELATED_LEGACY_CONTEXT"));
  assert.match(messages[0].content, /entire one-file Expert Advisor/);
  if (calls === 2) {
    assert.match(messages[0].content, /missing function definitions/);
    assert.ok(!messages[1].content.includes("INCOMPLETE_REFINEMENT_SENTINEL"), "A fragment must never replace the full parent on retry.");
  }
  const response = { source: calls === 1 || alwaysIncomplete ? fragment : parent, change_rationale: "Complete bounded refinement" };
  try { return config.validateResponse(response); }
  catch (error) { error.failure_stage = "model_response_validation"; assert.ok(!error.refinement_source); throw error; }
};
const run = (source = parent) => context.generateRefinementCandidate({ modelMaxTokens: 30000 }, {
  strategy_id: "S", variant_id: "V2", parent_variant_id: "V1", symbol: "EURUSD", timeframe: "M15"
}, { condition_id: "C" }, source, { stage: "forward", reason: "Near miss" });
assert.equal((await run()).source, parent);
assert.equal(calls, 2);
calls = 0; alwaysIncomplete = true;
await assert.rejects(run(), /complete EA/);
assert.equal(calls, 2);
calls = 0;
await assert.rejects(run("x".repeat(60001)), /do not truncate/);
assert.equal(calls, 0);
assert.equal(context.validateNearMissRefinementResponse({ source: parent, change_rationale: "valid" }, { requireFilterEvaluation: true }).source, parent);
for (const name of ["OnInit", "OnTick", "IsNewBar", "CalculateLotsByRisk"]) {
  const incomplete = parent.replace(extractMql5Functions(parent).get(name).source, "");
  assert.throws(() => context.validateNearMissRefinementResponse({ source: incomplete, change_rationale: "fragment" }), /missing function definitions/);
}
// Price-only EAs without indicator handles legitimately omit OnDeinit.
const withoutDeinit = parent.replace(extractMql5Functions(parent).get("OnDeinit").source, "");
assert.equal(context.validateNearMissRefinementResponse({ source: withoutDeinit, change_rationale: "price-only" }).source, withoutDeinit);

// Plan classes are checked before source exists and cannot be changed by a source retry.
const candidate = { intended_asset: "EURUSD", intended_timeframe: "M15", parameter_manifest: {
  thesis_inputs: ["Lookback"], risk_execution_inputs: ["RiskPercent", "StopLossPercent"]
} };
const raw = { applicability: { assets: ["EURUSD"], timeframes: ["M15"], rationale: "Liquid price mechanism", timeframe_compatibility: "Bar-relative" },
  thesis: "Price mechanism", initial_conditions: [{ asset: "EURUSD", timeframe: "M15", reason: "Independent test", parameters: { Lookback: 12 } }] };
const plan = normalizeResearchPlan(raw, candidate);
assert.equal(plan.initial_conditions[0].parameters.Lookback, 12);
for (const name of ["SessionStartHour", "RiskPercent", "StopLossPercent", "UseFilters"]) {
  const invalid = { ...raw, initial_conditions: [{ ...raw.initial_conditions[0], parameters: { [name]: 1 } }] };
  assert.throws(() => normalizeResearchPlan(invalid, candidate), /declared thesis input/);
  assert.throws(() => researchCellDefaults(candidate, invalid.initial_conditions[0], [{ name, type: "int", value: 1 }]), /declared thesis input/);
}
assert.throws(() => researchCellDefaults(candidate, plan.initial_conditions[0], []), /existing thesis input/);
assert.equal(researchCellDefaults(candidate, plan.initial_conditions[0], [{ name: "Lookback", type: "int", value: 24 }]).Lookback, 12);

// Reuse the same cleanup owner, with shorter disposable-cache retention only
// at the disk guard. Native reports keep their ordinary pressure age.
const cleanupConfig = { autoCleanupMt5Profile: true, skipMt5: false, minDiskFreePct: 10,
  cleanupMt5ProfilePressureFreePct: 20, cleanupMt5ProfileMinFreePct: 25,
  cleanupMt5ProfileOlderThanHours: 12, cleanupMt5ProfileCacheOlderThanHours: 12,
  cleanupMt5ProfilePressureOlderThanHours: 2, cleanupMt5ProfileIntervalHours: 6,
  cleanupMt5ProfileTargets: ["tester_cache", "tester_agent_files", "tiro_reports"], cleanupMt5ProfileMaxDeleteCount: 5000,
  terminalProfileId: "fixture" };
let state = {}, cleanupCalls = [];
const cleanupContext = {
  mt5ProfileCleanupStatePath: "fixture", nullableNumber: value => value, nowIso: () => new Date().toISOString(),
  readJson: () => state, writeJson: (_path, value) => { state = value; }, appendLog: () => {},
  safeCallTool: async (_client, name, args) => { cleanupCalls.push({ name, args }); return { ok: true, data: { deleted_count: 1, remaining_count: 0 } }; }
};
const cleanup = vm.runInNewContext(`${definition("maybeCleanupMt5Profile")}\nmaybeCleanupMt5Profile`, cleanupContext);
await cleanup({}, { disk: { free_pct: 9.9 } }, cleanupConfig);
assert.equal(cleanupCalls[0].args.cache_older_than_hours, 0.25);
assert.equal(cleanupCalls[0].args.older_than_hours, 2);
assert.equal(cleanupCalls[0].args.require_no_mt5_processes, true);
state.last_at = new Date(Date.now() - 14 * 60000).toISOString();
await cleanup({}, { disk: { free_pct: 9.9 } }, cleanupConfig);
assert.equal(cleanupCalls.length, 1, "No repeated cleanup scan every cycle.");
state.last_at = new Date(Date.now() - 16 * 60000).toISOString();
await cleanup({}, { disk: { free_pct: 9.9 } }, cleanupConfig);
assert.equal(cleanupCalls.length, 2);
state = {};
await cleanup({}, { disk: { free_pct: 15 } }, cleanupConfig);
assert.equal(cleanupCalls.at(-1).args.cache_older_than_hours, 2);
state = {};
await cleanup({}, { disk: { free_pct: 30 } }, cleanupConfig);
assert.equal(cleanupCalls.at(-1).args.cache_older_than_hours, 12);
assert.equal(cleanupCalls.at(-1).args.older_than_hours, 12);
const before = cleanupCalls.length;
await cleanup({}, { disk: { free_pct: 9.9 } }, { ...cleanupConfig, skipMt5: true });
assert.equal(cleanupCalls.length, before);
console.log(JSON.stringify({ ok: true, incomplete_retry_retains_full_parent: true, two_attempt_limit: true,
  early_plan_class_validation: true, exact_source_input_validation_preserved: true,
  critical_cache_cleanup_bounded: true, durable_report_retention_preserved: true, live_external_calls: 0 }));
