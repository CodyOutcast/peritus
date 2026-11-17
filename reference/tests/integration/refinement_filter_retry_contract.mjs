import { refinedBackboneTunables } from "../../services/autonomous_loop/refinement_edits.mjs";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { assertFilterToggleSourceContract, restoreMissingFilterToggleContract } from "../../services/mql5_validation/filter_toggle_contract.mjs";
import { extractMql5Functions } from "../../services/mql5_validation/mql5_primitives.mjs";
const source = readFileSync(new URL("../../services/autonomous_loop/runner.mjs", import.meta.url), "utf8");
const lifecycle = "int OnInit(){return 0;}\nvoid OnDeinit(const int reason){}\nbool IsNewBar(){return true;}\ndouble CalculateLotsByRisk(double stop){return 1;}\n";
const parent = lifecycle + "// ORIGINAL_PARENT_SENTINEL\nvoid OnTick(){ int value=1; }";
const failed = lifecycle + "// REJECTED_REFINEMENT_SENTINEL\nvoid OnTick(){ int preserved_alpha=42; }";
const repaired = lifecycle + "input bool UseFilters = true;\nbool PassesFilters(){if(!UseFilters) return true; return true;}\nvoid OnTick(){ int preserved_alpha=42; }";
const metadata = { strategy_family: "momentum", filters: [{ name: "existing filter" }],
  parameter_manifest: { filter_evaluation_inputs: ["UseFilters"] }, alpha_signature: { entry_trigger: "immutable entry" } };
let calls = 0;
const context = {
  refinedBackboneTunables, extractMqlInputs: () => [],
  approvedTunableNames: () => new Set(), fixedParameterNames: () => new Set(), riskParameterNames: () => new Set(),
  workspaceRoot: ".", authoringRulesPath: "unused", join: (...args) => args.join("/"), readText: () => "",
  mql5PrimitivePromptGuide: () => "", metadataForCondition: () => metadata,
  parentRefinementStrategyFamily: () => "momentum",
  candidateFromConditionSource: () => ({ ...metadata, strategy_name: "parent" }),
  routineModelConfig: (_, __, options) => ({ api_key: "mock", ...options }),
  nearMissRefinementJsonSchema: () => ({}), intradayEntryGuardPrompt: () => "",
  historicalResearchManifest: value => value, normalizeCandidate: value => value,
  sanitizeError: error => error.message, appendLog: () => {}, modelCallFailureDetails: () => ({}),
  assertFilterEvaluationSourceContract: assertFilterToggleSourceContract, restoreMissingFilterToggleContract, extractMql5Functions
};
vm.createContext(context);
for (const name of ["objectOrDefault", "requireNonEmptyString", "filterEvaluationManifestEnabled", "isFilterEvaluationSourceContractError", "validateNearMissRefinementResponse", "generateRefinementCandidate"]) {
  const match = new RegExp(`(?:async )?function ${name}\\(`).exec(source);
  assert.ok(match);
  vm.runInContext(source.slice(match.index, source.indexOf("\n}", match.index) + 2), context);
}
context.deepSeekJson = async (config, messages) => {
  calls += 1;
  assert.match(messages[1].content, /explicitly declare input bool UseFilters = true/);
  if (calls === 1) {
    const parsed = { source: failed, change_rationale: "one bounded refinement" };
    try { config.validateResponse(parsed); } catch (error) {
      // Execute the real response-validation annotation block; rejected code must stay private.
      const start = source.indexOf('        error.failure_stage = "model_response_validation";', source.indexOf("async function deepSeekJson("));
      const end = source.indexOf("        throw error;", start);
      context.error = error; context.parsed = parsed; context.activeConfig = { purpose: "near_miss_refinement" };
      context.payload = {};
      context.modelOutputSignature = () => ({ schema_validation_failed: true });
      vm.runInContext(source.slice(start, end), context);
      assert.equal(error.refinement_source, failed);
      assert.equal(Object.getOwnPropertyDescriptor(error, "refinement_source").enumerable, false);
      assert.ok(!JSON.stringify(error).includes("REJECTED_REFINEMENT_SENTINEL"));
      throw error;
    }
  }
  assert.match(messages[0].content, /Repair only filter-toggle wiring/);
  assert.match(messages[1].content, /REJECTED_REFINEMENT_SENTINEL/);
  assert.ok(!messages[1].content.includes("ORIGINAL_PARENT_SENTINEL"));
  const response = { source: repaired, change_rationale: "Repair the toggle wiring only" };
  config.validateResponse(response);
  return response;
};
const result = await context.generateRefinementCandidate({ modelMaxTokens: 30000 }, {
  strategy_id: "parent", variant_id: "parent_V2", parent_variant_id: "parent_V1", symbol: "US30", timeframe: "M15"
}, { condition_id: "condition" }, parent, { stage: "forward", reason: "stability near miss" });
assert.equal(calls, 2);
assert.equal(result.source, repaired);
assert.equal(result.strategy_id, "parent");
assert.equal(result.strategy_family, "momentum");
assert.deepEqual(result.alpha_signature, metadata.alpha_signature);
assert.deepEqual(result.filters, metadata.filters);
console.log(JSON.stringify({ ok: true, bounded_calls: calls, rejected_source_used_for_repair: true,
  immutable_metadata_preserved: true, source_not_logged: true }));
