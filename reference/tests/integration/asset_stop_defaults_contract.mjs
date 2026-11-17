import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { withNewAssetStopDefaults, researchStopLossPercent } from "../../services/autonomous_loop/asset_stop_defaults.mjs";
import { researchCellDefaults, historicalResearchManifest } from "../../services/autonomous_loop/research_plan.mjs";
import { conditionInputParameters } from "../../services/autonomous_loop/condition_parameters.mjs";

const assets = ["BTCUSD", "US500", "US30", "USTEC", "EURUSD", "GBPUSD", "USDJPY", "XAUUSD"];
const inputs = [{ name: "StopLossPercent", type: "double", value: 1 },
  { name: "RiskPercent", type: "double", value: 1 }, { name: "Lookback", type: "int", value: 24 }];
const original = { intended_asset: "BTCUSD", parameter_manifest: { thesis_inputs: ["Lookback"],
  risk_execution_inputs: ["RiskPercent", "StopLossPercent"],
  research_plan: { version: 1, applicability: { assets } } } };
const before = JSON.stringify(original);
const candidate = withNewAssetStopDefaults(original);
assert.equal(JSON.stringify(original), before);
assert.deepEqual(candidate.parameter_manifest.asset_stop_defaults.percent_by_asset,
  { BTCUSD: 5, US500: 2, US30: 2, USTEC: 2, EURUSD: 1, GBPUSD: 1, USDJPY: 1, XAUUSD: 1 });
assert.equal(withNewAssetStopDefaults(candidate), candidate, "Authoring retries must keep their frozen policy.");
for (const asset of assets) {
  const expected = asset === "BTCUSD" ? 5 : ["US500", "US30", "USTEC"].includes(asset) ? 2 : 1;
  const parameters = researchCellDefaults(candidate, { asset, parameters: { Lookback: 48 } }, inputs);
  assert.equal(parameters.StopLossPercent, expected);
  assert.equal(parameters.RiskPercent, 1);
  assert.equal(parameters.Lookback, 48);
  // Real downstream parameter precedence keeps the measured asset's baseline,
  // even when the common source was authored for another asset.
  const condition = { default_parameters_json: { inputs: parameters }, optimized_parameters_json: { Lookback: 72 } };
  for (const stage of ["broad", "optimization", "forward", "final", "refinement"]) {
    const values = conditionInputParameters(inputs.map(input => input.name === "StopLossPercent" ? { ...input, value: 5 } : input), condition, stage);
    assert.equal(values.StopLossPercent, expected);
    assert.equal(values.RiskPercent, 1);
  }
}
assert.equal(researchCellDefaults(original, { asset: "BTCUSD" }, inputs).StopLossPercent, 1, "Previously created research must not be retrofitted.");
assert.equal(researchStopLossPercent(original, "BTCUSD"), null);
const frozenOlderPolicy = { ...candidate, parameter_manifest: { ...candidate.parameter_manifest,
  asset_stop_defaults: { version: 1, percent_by_asset: { BTCUSD: 4 } } } };
assert.equal(researchCellDefaults(withNewAssetStopDefaults(frozenOlderPolicy), { asset: "BTCUSD" }, inputs).StopLossPercent, 4);
const explicit = withNewAssetStopDefaults({ ...original, parameter_manifest: { ...original.parameter_manifest,
  stop_loss_override: { percent: 3, reason: "Explicit operator stop instruction." } } });
assert.equal(researchCellDefaults(explicit, { asset: "BTCUSD" }, inputs).StopLossPercent, 3);
assert.equal(researchCellDefaults(explicit, { asset: "US500" }, inputs).StopLossPercent, 3);
assert.throws(() => withNewAssetStopDefaults({ ...original, parameter_manifest: { stop_loss_override: { percent: 0, reason: "bad" } } }), /positive percent/);
assert.throws(() => withNewAssetStopDefaults({ ...original, parameter_manifest: { stop_loss_override: { percent: 3 } } }), /reason/);
assert.throws(() => researchCellDefaults(candidate, { asset: "BTCUSD", parameters: { StopLossPercent: 9 } }, inputs), /thesis input/);
assert.throws(() => researchCellDefaults(candidate, { asset: "BTCUSD", parameters: { RiskPercent: 9 } }, inputs), /thesis input/);
assert.throws(() => researchCellDefaults(candidate, { asset: "BTCUSD" }, inputs.slice(1)), /StopLossPercent input/);
assert.throws(() => researchCellDefaults(candidate, { asset: "UNKNOWN" }, inputs), /frozen stop-loss defaults/);
assert.equal(historicalResearchManifest(candidate.parameter_manifest).asset_stop_defaults.percent_by_asset.BTCUSD, 5);
const refinedCondition = { default_parameters_json: { inputs: { RiskPercent: 0.5, StopLossPercent: 3 } } };
assert.equal(conditionInputParameters(inputs, refinedCondition, "refinement").StopLossPercent, 3);
assert.equal(conditionInputParameters(inputs, refinedCondition, "refinement").RiskPercent, 0.5);

// Exercise the actual new-source boundary; only StopLossPercent may be rewritten.
const runner = readFileSync(new URL("../../services/autonomous_loop/runner.mjs", import.meta.url), "utf8").replace(/\r\n/g, "\n");
function definition(name) {
  const start = runner.indexOf(`function ${name}(`);
  return runner.slice(runner.slice(start - 6, start) === "async " ? start - 6 : start, runner.indexOf("\n}", start) + 2);
}
const source = "input double RiskPercent = 1.0;\ninput double StopLossPercent = 1.0;\ninput int Lookback = 24;\nvoid OnTick() { OriginalSignalAndExit(); }";
const context = { withNewAssetStopDefaults, researchStopLossPercent,
  extractMqlInputs: text => [...text.matchAll(/input\s+(double|int)\s+(\w+)\s*=\s*([\d.]+)\s*;/g)].map(m => ({ type: m[1], name: m[2], value: Number(m[3]) })),
  formatMqlValue: value => String(value), escapeRegExp: value => value,
  validateCandidateResearchDefaults: value => value, normalizeCandidate: value => value,
  generateCandidateStageWithRetries: async (_config, _seed, stages) => stages.normalize({ source }),
  generateCandidateSource: () => assert.fail("Generation is stubbed at the transport boundary.")
};
vm.createContext(context);
for (const name of ["applyInputDefaults", "applyNewResearchStopDefault", "generateCandidateSourceWithRetries"]) vm.runInContext(definition(name), context);
const generated = await context.generateCandidateSourceWithRetries({}, {}, original);
assert.ok(generated.source.includes("StopLossPercent = 5;"));
assert.ok(generated.source.includes("RiskPercent = 1.0;"));
assert.ok(generated.source.endsWith("void OnTick() { OriginalSignalAndExit(); }"));
assert.equal(JSON.stringify(original), before);
console.log(JSON.stringify({ ok: true, asset_defaults: true, cross_asset_defaults: true,
  existing_research_preserved: true, source_materialization: true, downstream_provenance: true, account_risk_unchanged: true }));
