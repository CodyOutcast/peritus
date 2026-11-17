import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import {
  discoveryAllocationHistory,
  scheduledSearchAllocationMode,
  selectCoverageSearchCell,
  selectMechanismDiscoverySearchCell
} from "../../services/autonomous_loop/search_allocation_policy.mjs";
import {
  boundOptimizerParameters,
  coarseOptimizerValues,
  limitOptimizerValues,
  optimizerRangeStep,
  optimizerRangeValueCount
} from "../../services/autonomous_loop/optimizer_ranges.mjs";
import { selectInitialScoutCells, transferabilityAllowsCell } from "../../services/autonomous_loop/workflow_policy.mjs";
import { candidateResearchPlan } from "../../services/autonomous_loop/research_plan.mjs";

const symbols = ["USDJPY", "XAUUSD", "GBPUSD", "BTCUSD", "USTEC", "US500", "EURUSD", "US30"];
const cells = symbols.map((asset, index) => ({
  asset, timeframe: "H1", strategy_family: "momentum",
  cell_id: `${asset}|H1|momentum`, score: 20 - index
}));

// Production truncates duplicate telemetry after 60 allocations. Discovery
// must still reach all eight assets, including failures and JSON restarts.
for (const discoveryPct of [5, 10]) {
  let recent = [];
  let history = discoveryAllocationHistory(recent);
  const counts = Object.fromEntries(symbols.map((asset) => [asset, 0]));
  const laneCounts = { exploit: 0, coverage: 0, mechanism_discovery: 0 };
  for (let allocation = 1; allocation <= 1600; allocation += 1) {
    const mode = scheduledSearchAllocationMode({ allocationNumber: allocation, coveragePct: 30, mechanismDiscoveryPct: discoveryPct });
    laneCounts[mode] += 1;
    let cellId = cells[0].cell_id;
    if (mode === "mechanism_discovery") {
      const selected = selectMechanismDiscoverySearchCell({ cells, recentAllocations: recent, lastDiscoveryAllocationByAsset: history });
      history[selected.asset] = allocation;
      counts[selected.asset] += 1;
      cellId = selected.cell_id;
    }
    recent.push({ mode, cell_id: cellId, allocation_number: allocation, outcome: "candidate_generation_failed" });
    recent = recent.slice(-60);
    history = JSON.parse(JSON.stringify(history));
  }
  assert.equal(new Set(Object.values(counts)).size, 1, `Discovery must rotate equally at ${discoveryPct}%`);
  assert.equal(Object.values(counts)[0], discoveryPct * 2);
  if (discoveryPct === 10) assert.deepEqual(laneCounts, { exploit: 960, coverage: 480, mechanism_discovery: 160 });
}
assert.deepEqual(discoveryAllocationHistory([
  { mode: "exploit", cell_id: cells[0].cell_id, allocation_number: 100 },
  { mode: "mechanism_discovery", cell_id: cells[1].cell_id, allocation_number: 80 }
]), { XAUUSD: 80 });

const evidence = symbols.map((asset) => ({ asset, valid_broad_tests: 100, primary_broad_tests: 10, transferability_broad_tests: 90 }));
evidence[4] = { asset: "USTEC", valid_broad_tests: 1000, primary_broad_tests: 0, transferability_broad_tests: 1000 };
const coverage = selectCoverageSearchCell({
  allocationNumber: 4, coveragePct: 30, symbols, timeframes: ["M15", "H1"],
  assetEvidence: evidence, minBroadEvidencePerAsset: 10, minPrimaryBroadEvidencePerAsset: 10
});
assert.equal(coverage.asset, "USTEC");
assert.equal(coverage.reason, "primary_evidence_coverage_deficit");
assert.equal(coverage.coverage_primary_evidence_deficit, 10);
assert.equal(coverage.coverage_total_evidence_deficit, 0);
assert.equal(coverage.coverage_transferability_broad_tests, 1000);
evidence[4].primary_broad_tests = 10;
assert.equal(selectCoverageSearchCell({
  allocationNumber: 4, coveragePct: 30, symbols, timeframes: ["H1"],
  assetEvidence: evidence, minBroadEvidencePerAsset: 10, minPrimaryBroadEvidencePerAsset: 10
}).reason, "scheduled_diversity_floor");

const fractional = coarseOptimizerValues({ name: "EntryStartHour", type: "double", value: 16.5 }, 5);
assert.deepEqual(fractional, [14.5, 15.5, 16.5, 17.5, 18.5]);
assert.equal(optimizerRangeValueCount(fractional[0], fractional.at(-1), optimizerRangeStep(fractional, "double")), 5);
assert.equal(limitOptimizerValues([15, 16, 17, 18, 19], 16.5, 5).length, 5);
assert.ok(limitOptimizerValues([15, 16, 17, 18, 19], 16.5, 5).includes(16.5));
assert.ok(coarseOptimizerValues({ name: "ExitHour", type: "double", value: 23.5 }, 5).includes(23.5));
const legacyPlan = [
  { name: "EntryStartHour", type: "double", default_value: 16.5, values: [15, 16, 16.5, 17, 18, 19], priority: 10 },
  { name: "EntryEndHour", type: "double", default_value: 22, values: [20, 21, 22, 23], priority: 11 },
  { name: "OvernightCutoffHour", type: "double", default_value: 16.5, values: [15, 16, 16.5, 17, 18, 19], priority: 40 }
];
const corrected = boundOptimizerParameters(legacyPlan, { maxValues: 5, maxPasses: 125 });
assert.ok(corrected.estimated_passes <= 125);
assert.equal(legacyPlan[0].values.length, 6, "Replanning must not mutate historical evidence");
for (const parameter of corrected.parameters) {
  assert.ok(parameter.values.length <= 5);
  assert.ok(parameter.values.includes(parameter.default_value));
}
const reduced = boundOptimizerParameters(legacyPlan, { maxValues: 5, maxPasses: 20 });
assert.ok(reduced.estimated_passes <= 20);
assert.ok(reduced.adjustments.some((item) => item.reason === "pass_cap"));
assert.deepEqual(reduced.parameters[0].values, corrected.parameters[0].values, "Preserve the higher-priority dimension");

const candidate = { symbol: "US500", timeframe: "M30", intended_asset: "US500", intended_timeframe: "M30", transferability_rationale: "Cash-session structure transfers to sibling indices." };
assert.equal(transferabilityAllowsCell({ ...candidate, transferability_scope: "condition_specific" }, { asset: "USDJPY", timeframe: "M30" }), false);
assert.equal(transferabilityAllowsCell({ ...candidate, transferability_scope: "condition_specific" }, { asset: "US500", timeframe: "H1" }), false);
assert.equal(transferabilityAllowsCell({ ...candidate, transferability_scope: "asset_specific" }, { asset: "US500", timeframe: "H1" }), true);
assert.equal(transferabilityAllowsCell({ ...candidate, transferability_scope: "asset_specific" }, { asset: "USTEC", timeframe: "M30" }), false);
assert.equal(transferabilityAllowsCell({ ...candidate, transferability_scope: "timeframe_specific" }, { asset: "USTEC", timeframe: "H1" }), false);
assert.equal(transferabilityAllowsCell({ ...candidate, transferability_scope: "timeframe_specific" }, { asset: "USTEC", timeframe: "M30" }), true);
assert.equal(transferabilityAllowsCell({ ...candidate, transferability_scope: "universal_candidate", transferability_rationale: "" }, { asset: "USTEC", timeframe: "H1" }), false);
assert.equal(transferabilityAllowsCell({ ...candidate, transferability_scope: "universal_candidate", index_long_only: true }, { asset: "EURUSD", timeframe: "H1" }), false);
assert.equal(transferabilityAllowsCell({ ...candidate, transferability_scope: "universal_candidate", index_long_only: true }, { asset: "USTEC", timeframe: "H1" }), true);

// Exercise the actual follow-up selector, including a transferred expansion
// anchor, so declared scope cannot be replaced by the anchor's market.
const runner = readFileSync(new URL("../../services/autonomous_loop/runner.mjs", import.meta.url), "utf8");
const start = runner.indexOf("function selectBroadExpansionCells(");
const end = runner.indexOf("\n}", start) + 2;
const context = {
  candidateResearchPlan, transferabilityAllowsCell, optimizerRangeStep, optimizerRangeValueCount, candidateUsesIndexLongOnly: () => false,
  buildSearchCells: (_, summary) => summary.cells || [], broadCharacterizationTimeframes: ["M15", "M30", "H1"]
};
vm.createContext(context);
vm.runInContext(runner.slice(start, end), context);
for (const name of ["numericOptimizerValues", "estimatedOptimizerPasses", "optimizerRangesFromParameters"]) {
  const functionStart = runner.indexOf(`function ${name}(`);
  const functionEnd = runner.indexOf("\n}", functionStart) + 2;
  vm.runInContext(runner.slice(functionStart, functionEnd), context);
}
// Native MT5 supports uniform ranges only. Irregular lists must retain the
// incumbent in the actual passes, including minute inputs and small periods.
for (const input of [
  ...Array.from({ length: 60 }, (_, value) => ({ name: "EntryMinute", type: "int", value })),
  ...Array.from({ length: 100 }, (_, index) => ({ name: "Period", type: "int", value: index + 1 })),
  ...Array.from({ length: 240 }, (_, index) => ({ name: "EntryHour", type: "double", value: index / 10 }))
]) {
  const bounded = boundOptimizerParameters([{ ...input, default_value: input.value, values: coarseOptimizerValues(input) }]);
  const ranges = context.optimizerRangesFromParameters(bounded.parameters, { [input.name]: input.value }, 125);
  for (const range of ranges) {
    const incumbentIndex = (range.value - range.start) / range.step;
    assert.ok(Math.abs(incumbentIndex - Math.round(incumbentIndex)) < 1e-7, `Native range must include ${input.name}=${input.value}`);
    assert.ok(range.estimated_values <= 5);
  }
}
assert.deepEqual(selectInitialScoutCells({
  candidate: { ...candidate, transferability_scope: "condition_specific" },
  symbols: ["EURUSD"], timeframes: ["H1"]
}), [], "An unavailable condition cannot fall back outside its declared scope");
const config = { symbols, timeframes: ["M15", "M30", "H1"], broadExpansionMaxCells: 5 };
const summary = { cells: cells.map((cell) => ({ ...cell, timeframe: "M30", broad_pass_rate: 0.5, attempts: 10 })) };
for (const scope of ["condition_specific", "asset_specific", "timeframe_specific", "universal_candidate"]) {
  const spec = { ...candidate, strategy_family: "momentum", transferability_scope: scope };
  const expanded = context.selectBroadExpansionCells(spec, { asset: "USTEC", timeframe: "M30" }, summary, config);
  assert.ok(expanded.every((cell) => transferabilityAllowsCell(spec, cell)));
  if (scope === "asset_specific") assert.ok(expanded.every((cell) => cell.asset === "US500"));
}
console.log(JSON.stringify({ ok: true, discovery_rotation: "all eight assets at 5% and 10%", allocation: "60/30/10", primary_floor: 10, corrected_us500_passes: corrected.estimated_passes, oversized_grid_replanned: reduced.estimated_passes, scope_enforced: true }));
