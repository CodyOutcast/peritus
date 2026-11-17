import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { applyRefinementEdits, refinedBackboneTunables } from "../../services/autonomous_loop/refinement_edits.mjs";
import { extractMql5Functions } from "../../services/mql5_validation/mql5_primitives.mjs";

const parent = "input int Lookback = 24;\nint OnInit(){return 0;}\nvoid OnDeinit(const int reason){ReleaseHandles();}\nbool IsNewBar(){return true;}\ndouble CalculateLotsByRisk(double stop){return 1;}\nvoid OnTick(){if(IsNewBar()) Enter();}\n";
const edits = [{ search: "Lookback = 24", replace: "Lookback = 18" }];
const refined = applyRefinementEdits(parent, edits);
assert.equal(applyRefinementEdits(parent.replace(/\n/g, "\r\n"), [{ search: "input int Lookback = 24;\nint OnInit", replace: "input int Lookback = 18;\nint OnInit" }]), refined.replace(/\n/g, "\r\n"));
assert.equal(refined, parent.replace("Lookback = 24", "Lookback = 18"));
assert.equal(applyRefinementEdits(parent, [{ input: "Lookback", value: 18 }]), refined);
const namedOnTick="void OnTick(){if(IsNewBar()) EnterWithThreshold();}";
assert.equal(applyRefinementEdits(parent,[{function:"OnTick",replace:namedOnTick}]),parent.replace("void OnTick(){if(IsNewBar()) Enter();}",namedOnTick));
for(const replace of ["void Other(){}", "void OnTick(){", "// source omitted", "void OnTick(){}\nvoid Helper(){}", "void OnTick(){}\ninput int injected=1;"])
  assert.throws(()=>applyRefinementEdits(parent,[{function:"OnTick",replace}]));
assert.throws(()=>applyRefinementEdits(parent,[{function:"Missing",replace:"void Missing(){}"}]));
assert.throws(()=>applyRefinementEdits(parent,[{function:"OnTick",replace:"void OnTick(){// remaining code omitted\n}"}]),/omitted-code/);
assert.throws(()=>applyRefinementEdits(parent+"\nvoid OnTick(int mode){}",[{function:"OnTick",replace:namedOnTick}]),/exactly one/);
assert.equal(extractMql5Functions(applyRefinementEdits(parent,[{function:"OnTick",replace:namedOnTick}])).get("OnDeinit").source,
  extractMql5Functions(parent).get("OnDeinit").source);
assert.equal(applyRefinementEdits(parent, [
  { search: "Lookback = 24", replace: "Lookback = 24" }, { input: "Lookback", value: 18 }
]), refined, "A verified no-op must not discard the actual refinement.");
assert.equal(applyRefinementEdits(parent.replace("Lookback = 24", "Lookback=24"), [
  { input: "Lookback", value: 24 }, { input: "Lookback", value: 18 }
]), refined.replace("Lookback = 18", "Lookback=18"));
for (const invalid of [
  [{ input: "Lookback", value: 24 }], [{ input: "Missing", value: 18 }],
  [{ input: "Lookback", value: 18.5 }], [{ input: "Lookback", value: "18" }],
  [{ input: "Lookback", value: Infinity }], [{ input: "Lookback", value: 2147483648 }],
  [{ input: "Lookback.*", value: 18 }], [{ input: "Lookback", value: 18, search: "Lookback" }]
]) assert.throws(() => applyRefinementEdits(parent, invalid));
assert.throws(() => applyRefinementEdits(parent.replace("input int", "input uint"), [{ input: "Lookback", value: -1 }]));
assert.throws(() => applyRefinementEdits(parent + "input int Lookback = 12;", [{ input: "Lookback", value: 18 }]));
assert.throws(() => applyRefinementEdits(parent, [{ search: "absent", replace: "absent" }, ...edits]), /match exactly once/);
for (const [name, fn] of extractMql5Functions(parent)) assert.equal(extractMql5Functions(refined).get(name).source, fn.source);
for (const invalid of [[], Array(13).fill(edits[0]), [{ search: "absent", replace: "x" }],
  [{ search: "return", replace: "return " }], [{ search: "Lookback = 24", replace: "Lookback = 24" }],
  [{ search: "Lookback = 24", replace: "// remaining code omitted" }],
  [{ ...edits[0], extra: "ignored" }], [{ search: "Lookback = 24", replace: "x".repeat(20001) }]]) {
  assert.throws(() => applyRefinementEdits(parent, invalid));
}
assert.throws(() => applyRefinementEdits("x".repeat(60001), edits), /complete parent/);
const roles = { Lookback: { default: 24, role: "completed-bar horizon" }, Threshold: 1.8, Missing: 7 };
const updated = refinedBackboneTunables(roles, [{ name: "Lookback", value: 18 }, { name: "Threshold", value: 2.2 }, { name: "RiskPercent", value: 1 }]);
assert.deepEqual(updated, { Lookback: { default: 18, role: "completed-bar horizon" }, Threshold: 2.2, Missing: 7 });
assert.equal(roles.Lookback.default, 24);
assert.equal(updated.RiskPercent, undefined);

// Run the production generator's response validator and bounded retry together.
const runner = readFileSync("services/autonomous_loop/runner.mjs", "utf8").replace(/\r\n/g, "\n");
const definition = name => {
  const match = new RegExp(`(?:async )?function ${name}\\(`).exec(runner);
  return runner.slice(match.index, runner.indexOf("\n}", match.index) + 2);
};
const metadata = { strategy_name: "Parent", strategy_family: "momentum", backbone_tunables: roles, filters: [], parameter_manifest: {}, alpha_signature: { entry_trigger: "unchanged" } };
let calls = 0;
const context = {
  refinedBackboneTunables, extractMqlInputs: text => [{ name: "Lookback", value: Number(text.match(/Lookback = (\d+)/)[1]) },
    { name: "RiskPercent", value: 1 }, { name: "FixedInput", value: 5 }, { name: "UseFilters", value: true }],
  approvedTunableNames: () => new Set(["Lookback", "RiskPercent", "FixedInput", "UseFilters"]),
  fixedParameterNames: () => new Set(["FixedInput"]), riskParameterNames: () => new Set(["RiskPercent"]),
  applyRefinementEdits, extractMql5Functions, readText: () => "", join: (...parts) => parts.join("/"),
  workspaceRoot: ".", authoringRulesPath: "unused", metadataForCondition: () => metadata,
  parentRefinementStrategyFamily: () => "momentum", candidateFromConditionSource: () => metadata,
  mql5PrimitivePromptGuide: () => "", intradayEntryGuardPrompt: () => "", filterEvaluationManifestEnabled: () => false,
  historicalResearchManifest: value => value, objectOrDefault: (value, fallback) => value || fallback,
  normalizeCandidate: value => value, appendLog: () => {}, sanitizeError: error => error.message,
  modelCallFailureDetails: () => ({}), isFilterEvaluationSourceContractError: () => false,
  routineModelConfig: (_, __, options) => ({ api_key: "mock", ...options }),
  deepSeekJson: async (config, messages, budget) => {
    calls++; budget.remaining--;
    assert.deepEqual(Array.from(config.jsonSchema.schema.required), ["edits", "change_rationale"]);
    assert.ok(messages[1].content.includes(parent));
    if (calls === 2) assert.match(messages[0].content, /match exactly once/);
    assert.equal(config.jsonSchema.schema.properties.edits.items.anyOf[0].required.join(","), "input,value");
    const response = { edits: calls === 1 ? [{ search: "absent", replace: "x" }] : [{ input: "Lookback", value: 18 }], change_rationale: "Shorter bar-relative lookback" };
    try { return config.validateResponse(response); } catch (error) { error.failure_stage = "model_response_validation"; throw error; }
  }
};
vm.createContext(context);
for (const name of ["requireNonEmptyString", "validateNearMissRefinementResponse", "nearMissRefinementJsonSchema", "generateRefinementCandidate"]) vm.runInContext(definition(name), context);
const result = await context.generateRefinementCandidate({ modelMaxTokens: 30000 }, {
  strategy_id: "S", variant_id: "S-V2", parent_variant_id: "S-V1", symbol: "EURUSD", timeframe: "M15"
}, { condition_id: "C" }, parent, { stage: "forward", reason: "Near miss" });
assert.equal(calls, 2);
assert.equal(result.source, refined);
assert.equal(result.alpha_signature, metadata.alpha_signature);
assert.equal(result.backbone_tunables.Lookback.default, 18);
assert.equal(result.backbone_tunables.Lookback.role, roles.Lookback.role);
assert.equal(result.selected_parameters.Lookback, 18);
assert.equal(result.parameter_verification_context.stage, "near_miss_refinement");
assert.equal(result.parameter_verification_context.selected_tunable_parameters.Lookback, 18);
assert.deepEqual(Array.from(result.parameter_verification_context.approved_tunable_inputs), ["Lookback"]);
assert.deepEqual(Object.keys(result.selected_parameters), ["Lookback"], "Risk, fixed inputs and the diagnostic toggle cannot acquire tunable authority.");
context.deepSeekJson=async config=>config.validateResponse({edits:[{function:"OnTick",replace:namedOnTick}],change_rationale:"One bounded trigger adjustment"});
const namedResult=await context.generateRefinementCandidate({modelMaxTokens:30000},{strategy_id:"S",variant_id:"S-V2",parent_variant_id:"S-V1",symbol:"EURUSD",timeframe:"M15"},{condition_id:"C"},parent,{stage:"forward",reason:"Near miss"});
assert.equal(extractMql5Functions(namedResult.source).get("OnTick").source,namedOnTick);
assert.equal(extractMql5Functions(namedResult.source).get("IsNewBar").source,extractMql5Functions(parent).get("IsNewBar").source);

// Sibling condition refinements must never reuse an existing frozen variant.
const nextAvailable = vm.runInNewContext(`${definition("nextVariantId")}\n${definition("variantNumber")}\n${definition("nextUnusedRefinementVariantId")}\nnextUnusedRefinementVariantId`, {
  localWorkRoot: ".", join: (...parts) => parts.join("/"), existsSync: () => true,
  readdirSync: () => ["S-V1", "S-V2", "S-V4", "unrelated"].map(name => ({ name, isDirectory: () => true }))
});
assert.equal(nextAvailable("S", "S-V1"), "S-V5");
assert.equal(nextAvailable("S", "S-V6"), "S-V7");
assert.match(runner, /const nextVariant = nextUnusedRefinementVariantId\(condition.strategy_id, condition.variant_id\);/);

// The pending selector must apply the same actual next-variant calculation as
// execution, including local reserved attempts not yet persisted in PostgreSQL.
const selectorVm = {
  localWorkRoot: ".", join: (...parts) => parts.join("/"), existsSync: () => true,
  readdirSync: path => (path.endsWith("/spent") ? ["spent-V1", "spent-V2", "spent-V3"] : ["free-V1"])
    .map(name => ({ name, isDirectory: () => true })),
  conditionMetricsFromSnapshot: metrics => metrics, hasCoreMetrics: metrics => Boolean(metrics),
  isNearMissForward: () => true
};
vm.createContext(selectorVm);
for (const name of ["nextVariantId", "variantNumber", "nextUnusedRefinementVariantId", "canRefineVariantWithinCap", "selectRejectedNearMissCondition"])
  vm.runInContext(definition(name), selectorVm);
const exhausted = { strategy_id: "spent", variant_id: "spent-V2", condition_id: "exhausted", forward_metrics_json: { profit_factor: 1.1 } };
const available = { strategy_id: "free", variant_id: "free-V1", condition_id: "available", forward_metrics_json: { profit_factor: 1.1 } };
assert.equal(selectorVm.selectRejectedNearMissCondition([exhausted], { maxRefinementVariantsPerStrategy: 3 }), null);
assert.equal(selectorVm.selectRejectedNearMissCondition([exhausted, available], { maxRefinementVariantsPerStrategy: 3 }).condition_id, "available");
assert.equal(selectorVm.selectRejectedNearMissCondition([exhausted], { maxRefinementVariantsPerStrategy: 4 }).condition_id, "exhausted", "A larger authorized cap remains usable");
context.deepSeekJson = async config => config.validateResponse({
  edits: [{ search: extractMql5Functions(parent).get("OnDeinit").source, replace: "" }], change_rationale: "Invalid cleanup removal"
});
await assert.rejects(context.generateRefinementCandidate({ modelMaxTokens: 30000 }, {}, {}, parent, {}), /preserve.*OnDeinit/);
console.log(JSON.stringify({ ok: true, complete_parent_preserved: true, exact_edits_bounded: true, invalid_patch_retry_bounded: true, cleanup_preserved: true }));
