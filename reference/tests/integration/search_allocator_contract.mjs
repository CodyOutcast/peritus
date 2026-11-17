import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import {
  DEFAULT_SEARCH_FAMILIES,
  SEARCH_ALLOCATION_MODES,
  scheduledCoverageOrdinal,
  scheduledMechanismDiscoveryOrdinal,
  scheduledSearchAllocationMode,
  selectCoverageSearchCell,
  selectExploitSearchCell,
  selectMechanismDiscoverySearchCell
} from "../../services/autonomous_loop/search_allocation_policy.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const symbols = ["XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "USTEC", "US500", "US30", "BTCUSD"];
const timeframes = ["M5", "M10", "M15", "M30", "H1"];
const expectedFamilies = ["momentum", "trend following", "mean reversion", "breakout", "volatility"];
const runnerSource = readFileSync(join(workspaceRoot, "services", "autonomous_loop", "runner.mjs"), "utf8");

if (JSON.stringify(DEFAULT_SEARCH_FAMILIES) !== JSON.stringify(expectedFamilies)) {
  throw new Error(`Unexpected canonical search families: ${DEFAULT_SEARCH_FAMILIES.join(", ")}.`);
}

const customFamilyCoverage = selectCoverageSearchCell({
  allocationNumber: 1,
  coveragePct: 100,
  symbols: ["EURUSD"],
  timeframes: ["M15"],
  families: ["BREAKOUT", "breakout scalping", "not-a-family"]
});
if (customFamilyCoverage?.strategy_family !== "breakout") {
  throw new Error(`Coverage allocation did not retain exactly one canonical family: ${JSON.stringify(customFamilyCoverage)}.`);
}
const legacyOnlyCoverage = selectCoverageSearchCell({
  allocationNumber: 1,
  coveragePct: 100,
  symbols: ["EURUSD"],
  timeframes: ["M15"],
  families: ["opening range breakout", "breakout scalping", "momentum scalping", "not-a-family"]
});
if (legacyOnlyCoverage !== null) {
  throw new Error(`Legacy family aliases must not enter new search allocations: ${JSON.stringify(legacyOnlyCoverage)}.`);
}
if (
  !runnerSource.includes("required_family: requiredFamily") ||
  !runnerSource.includes("does not match required strategy_family") ||
  !runnerSource.includes("Required strategy family from search allocation")
) {
  throw new Error("Autonomous generation does not fail closed on allocator-family mismatches.");
}
if (
  !runnerSource.includes("Every occupied_alpha_core is a hard exclusion")
  || !runnerSource.includes(".slice(0, 12)")
  || !runnerSource.includes("sanitizeResearchText(core.entry_trigger, 220)")
) {
  throw new Error("Occupied portfolio cores are not supplied to idea generation with a bounded prompt payload.");
}
if (
  !runnerSource.includes('mechanismDiscoveryPct: numberEnv("TIRO_AUTONOMOUS_MECHANISM_DISCOVERY_PCT", 10)')
  || !runnerSource.includes("buildMechanismDiscoveryBrief(seed)")
  || !runnerSource.includes("const mechanismDiscoveryFilterSuggestions = Object.freeze([0, 1, 0, 1, 2])")
  || !runnerSource.includes('mode: "price_invalidation"')
  || !runnerSource.includes('mode: "structure_break"')
  || !runnerSource.includes('mode: "volatility_reversal"')
  || !runnerSource.includes('mode: "completed_bar_trailing"')
) {
  throw new Error("Mechanism-discovery briefs are not wired to the rollout lane.");
}
if (
  !runnerSource.includes('searchCoverageMinBroadTestsPerAsset: Math.max(0, intEnv("TIRO_AUTONOMOUS_SEARCH_COVERAGE_MIN_BROAD_TESTS_PER_ASSET", 10))')
  || !runnerSource.includes("assetEvidence,")
  || !runnerSource.includes("minBroadEvidencePerAsset: loopConfig.searchCoverageMinBroadTestsPerAsset")
) {
  throw new Error("Evidence-aware asset coverage is not wired to the existing coverage lane.");
}

const discoveryBrief = runnerSource.slice(
  runnerSource.indexOf("function buildMechanismDiscoveryBrief"),
  runnerSource.indexOf("function strategyResearchFocus")
);
for (const dimension of [
  "reference_structure",
  "non_replaceable_setup",
  "entry_trigger",
  "directional_behavior",
  "entry_time_structure",
  "primary_exit"
]) {
  if (!discoveryBrief.includes(`"${dimension}"`)) {
    throw new Error(`Mechanism-discovery brief is missing lifecycle-core dimension: ${dimension}.`);
  }
}

for (const forbidden of [
  "TIRO_AUTONOMOUS_SEARCH_DUPLICATE_COOLDOWN_ENABLED",
  "TIRO_AUTONOMOUS_SEARCH_DUPLICATE_COOLDOWN_THRESHOLD",
  "TIRO_AUTONOMOUS_SEARCH_DUPLICATE_COOLDOWN_ALLOCATIONS",
  "duplicateCooledSearchCellIds",
  "duplicate_cooldown_next_competitive",
  "duplicate_cooldown_best_noncooled",
  "duplicate_cooldown_all_cells_mechanism_discovery"
]) {
  if (runnerSource.includes(forbidden)) {
    throw new Error(`Duplicate evidence must not alter the fixed allocator workflow: ${forbidden}.`);
  }
}
if (runnerSource.includes("Number(inputs.duplicate_skip || 0)")) {
  throw new Error("Duplicate outcomes must remain telemetry and must not reduce allocator cell scores.");
}
if (
  !runnerSource.includes("return selectBalancedExploitSearchCell({")
  || !runnerSource.includes("exploitSaturationWindow(loopConfig.searchExplorationPct, loopConfig.mechanismDiscoveryPct)")
  || !runnerSource.includes("saturation_duplicate_rate")
  || !runnerSource.includes("discovery_asset_count")
  ||
  !runnerSource.includes("recordSearchAllocationOutcome(state, seed, pipeline, loopConfig, { candidate, error: cycleError })")
  || !runnerSource.includes('event: "allocator.outcome"')
  || !runnerSource.includes("duplicate_reason_code")
) {
  throw new Error("Allocator saturation rotation and outcome telemetry are not fully wired.");
}

if (!existsSync(serverPath)) {
  throw new Error(`Missing MCP server: ${serverPath}`);
}

const client = new Client({
  name: "tiro-search-allocator-contract",
  version: "0.1.0"
});

const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: dotenvPath,
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: join(workspaceRoot, "local_work")
  }
});

function requireNumber(value, label) {
  if (typeof value !== "number" || Number.isNaN(value)) {
    throw new Error(`${label} must be a number.`);
  }
}

const firstHundredCoverage = Array.from({ length: 100 }, (_, index) => index + 1)
  .map((allocationNumber) => selectCoverageSearchCell({
    allocationNumber,
    coveragePct: 15,
    symbols,
    timeframes
  }))
  .filter(Boolean);
if (firstHundredCoverage.length !== 15) {
  throw new Error(`Expected 15 coverage allocations per 100 fresh candidates, got ${firstHundredCoverage.length}.`);
}
for (const family of DEFAULT_SEARCH_FAMILIES) {
  if (firstHundredCoverage.filter((cell) => cell.strategy_family === family).length !== 3) {
    throw new Error(`Expected three first-window coverage allocations for family: ${family}.`);
  }
}
for (const symbol of symbols) {
  if (!firstHundredCoverage.some((cell) => cell.asset === symbol)) {
    throw new Error(`Coverage window omitted configured symbol: ${symbol}.`);
  }
}
for (const timeframe of timeframes) {
  if (firstHundredCoverage.filter((cell) => cell.timeframe === timeframe).length !== 3) {
    throw new Error(`Expected three first-window coverage allocations for timeframe: ${timeframe}.`);
  }
}
const coverageAllocationNumbers = Array.from({ length: 100 }, (_, index) => index + 1)
  .filter((allocationNumber) => scheduledCoverageOrdinal(allocationNumber, 15) !== null);
const coverageGaps = coverageAllocationNumbers.slice(1)
  .map((allocationNumber, index) => allocationNumber - coverageAllocationNumbers[index]);
if (Math.max(...coverageGaps) > 7) {
  throw new Error(`Coverage allocations are not evenly spaced: ${coverageAllocationNumbers.join(", ")}.`);
}

const evidenceRows = symbols.map((asset) => ({
  asset,
  valid_broad_tests: 10,
  primary_broad_tests: 6,
  transferability_broad_tests: 4,
  unattributed_broad_tests: 0,
  last_valid_broad_at: "2026-08-15T00:00:00.000Z"
}));
const deficitCoverage = selectCoverageSearchCell({
  allocationNumber: 7,
  coveragePct: 15,
  symbols,
  timeframes,
  minBroadEvidencePerAsset: 10,
  assetEvidence: evidenceRows.map((row) => row.asset === "GBPUSD"
    ? { ...row, valid_broad_tests: 3, primary_broad_tests: 1, transferability_broad_tests: 2 }
    : row.asset === "US30"
      ? { ...row, valid_broad_tests: 5, primary_broad_tests: 2, transferability_broad_tests: 3 }
      : row)
});
if (
  deficitCoverage?.asset !== "GBPUSD"
  || deficitCoverage.strategy_family !== "momentum"
  || deficitCoverage.timeframe !== "M5"
  || deficitCoverage.reason !== "evidence_coverage_deficit"
  || deficitCoverage.coverage_evidence_deficit !== 7
  || deficitCoverage.coverage_primary_broad_tests !== 1
  || deficitCoverage.coverage_transferability_broad_tests !== 2
) {
  throw new Error(`Coverage did not select the largest asset evidence deficit: ${JSON.stringify(deficitCoverage)}.`);
}

const oldestDeficitCoverage = selectCoverageSearchCell({
  allocationNumber: 7,
  coveragePct: 15,
  symbols,
  timeframes,
  minBroadEvidencePerAsset: 10,
  assetEvidence: evidenceRows.map((row) => ["GBPUSD", "US30"].includes(row.asset)
    ? {
      ...row,
      valid_broad_tests: 3,
      primary_broad_tests: 1,
      transferability_broad_tests: 2,
      last_valid_broad_at: row.asset === "US30" ? "2026-07-01T00:00:00.000Z" : "2026-08-01T00:00:00.000Z"
    }
    : row)
});
if (oldestDeficitCoverage?.asset !== "US30") {
  throw new Error(`Coverage deficit ties did not prefer the oldest valid broad evidence: ${JSON.stringify(oldestDeficitCoverage)}.`);
}

const satisfiedFloorCoverage = selectCoverageSearchCell({
  allocationNumber: 7,
  coveragePct: 15,
  symbols,
  timeframes,
  minBroadEvidencePerAsset: 10,
  assetEvidence: evidenceRows
});
if (
  satisfiedFloorCoverage?.asset !== "XAUUSD"
  || satisfiedFloorCoverage.reason !== "scheduled_diversity_floor"
  || satisfiedFloorCoverage.coverage_evidence_deficit !== 0
) {
  throw new Error(`Coverage did not resume its uniform rotation after the evidence floor was met: ${JSON.stringify(satisfiedFloorCoverage)}.`);
}

const expectedLaneCounts = {
  [SEARCH_ALLOCATION_MODES.EXPLOIT]: 75,
  [SEARCH_ALLOCATION_MODES.COVERAGE]: 15,
  [SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY]: 10
};
for (const windowOffset of [0, 100]) {
  const modes = Array.from(
    { length: 100 },
    (_, index) => scheduledSearchAllocationMode({
      allocationNumber: windowOffset + index + 1,
      coveragePct: 15,
      mechanismDiscoveryPct: 10
    })
  );
  for (const [mode, expectedCount] of Object.entries(expectedLaneCounts)) {
    const actualCount = modes.filter((candidateMode) => candidateMode === mode).length;
    if (actualCount !== expectedCount) {
      throw new Error(
        `Expected ${expectedCount} ${mode} allocations in window ${windowOffset / 100 + 1}, got ${actualCount}.`
      );
    }
  }
}

const discoveryAllocationNumbers = Array.from({ length: 200 }, (_, index) => index + 1)
  .filter((allocationNumber) =>
    scheduledMechanismDiscoveryOrdinal(allocationNumber, 10, 15) !== null
  );
const discoveryGaps = discoveryAllocationNumbers.slice(1)
  .map((allocationNumber, index) => allocationNumber - discoveryAllocationNumbers[index]);
if (Math.max(...discoveryGaps) > 10) {
  throw new Error(
    `Mechanism-discovery allocations are not evenly spaced: ${discoveryAllocationNumbers.join(", ")}.`
  );
}
if (discoveryAllocationNumbers.some((allocationNumber) =>
  scheduledCoverageOrdinal(allocationNumber, 15) !== null
)) {
  throw new Error("Coverage and mechanism-discovery schedules collided.");
}

const rolloutLaneCounts = Array.from(
  { length: 100 },
  (_, index) => scheduledSearchAllocationMode({
    allocationNumber: index + 1,
    coveragePct: 15,
    mechanismDiscoveryPct: 5
  })
).reduce((counts, mode) => {
  counts[mode] = (counts[mode] || 0) + 1;
  return counts;
}, {});
if (
  rolloutLaneCounts[SEARCH_ALLOCATION_MODES.EXPLOIT] !== 80 ||
  rolloutLaneCounts[SEARCH_ALLOCATION_MODES.COVERAGE] !== 15 ||
  rolloutLaneCounts[SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY] !== 5
) {
  throw new Error(`Unexpected 80/15/5 rollout schedule: ${JSON.stringify(rolloutLaneCounts)}.`);
}

const competitiveCells = [
  {
    cell_id: "USDJPY|M15|breakout",
    asset: "USDJPY",
    timeframe: "M15",
    strategy_family: "breakout",
    score: 100,
    broad_pass_rate: 0.8,
    attempts: 100
  },
  {
    cell_id: "XAUUSD|M15|momentum",
    asset: "XAUUSD",
    timeframe: "M15",
    strategy_family: "momentum",
    score: 95,
    broad_pass_rate: 0.7,
    attempts: 50
  },
  {
    cell_id: "EURUSD|M30|mean reversion",
    asset: "EURUSD",
    timeframe: "M30",
    strategy_family: "mean reversion",
    score: 90,
    broad_pass_rate: 0.6,
    attempts: 25
  },
  {
    cell_id: "GBPUSD|H1|trend following",
    asset: "GBPUSD",
    timeframe: "H1",
    strategy_family: "trend following",
    score: 89.99,
    broad_pass_rate: 0.9,
    attempts: 200
  }
];
const discoverySelectionInput = {
  cells: competitiveCells,
  recentAllocations: [
    { cell_id: "USDJPY|M15|breakout" },
    { selected_cell: { cell_id: "XAUUSD|M15|momentum" } }
  ]
};
const discoverySelection = selectMechanismDiscoverySearchCell(discoverySelectionInput);
if (discoverySelection?.cell_id !== "EURUSD|M30|mean reversion") {
  throw new Error(
    `Discovery did not select the strongest cell from the least-recent discovery asset: ${JSON.stringify(discoverySelection)}.`
  );
}
if (
  discoverySelection.mode !== SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY ||
  discoverySelection.discovery_asset_count !== 4 ||
  discoverySelection.reason !== "asset_rotation_unseen"
) {
  throw new Error(`Unexpected discovery selection metadata: ${JSON.stringify(discoverySelection)}.`);
}
const repeatedDiscoverySelection = selectMechanismDiscoverySearchCell(discoverySelectionInput);
if (JSON.stringify(repeatedDiscoverySelection) !== JSON.stringify(discoverySelection)) {
  throw new Error("Mechanism-discovery cell selection is not deterministic.");
}
const oldestCompetitiveSelection = selectMechanismDiscoverySearchCell({
  cells: competitiveCells,
  recentAllocations: [
    { cell_id: "EURUSD|M30|mean reversion", mode: SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY },
    { cell_id: "USDJPY|M15|breakout", mode: SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY },
    { cell_id: "XAUUSD|M15|momentum", mode: SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY }
  ]
});
if (
  oldestCompetitiveSelection?.cell_id !== "GBPUSD|H1|trend following"
  || oldestCompetitiveSelection.reason !== "asset_rotation_unseen"
) {
  throw new Error(
    `Discovery did not select the strongest cell from the unseen asset: ${JSON.stringify(oldestCompetitiveSelection)}.`
  );
}
const allAssetsUsedDiscoverySelection = selectMechanismDiscoverySearchCell({
  cells: competitiveCells,
  recentAllocations: [
    { cell_id: "GBPUSD|H1|trend following", mode: SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY },
    { cell_id: "EURUSD|M30|mean reversion", mode: SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY },
    { cell_id: "USDJPY|M15|breakout", mode: SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY },
    { cell_id: "XAUUSD|M15|momentum", mode: SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY }
  ]
});
if (
  allAssetsUsedDiscoverySelection?.cell_id !== "GBPUSD|H1|trend following"
  || allAssetsUsedDiscoverySelection.reason !== "asset_rotation_least_recent"
) {
  throw new Error(
    `Discovery did not return to the least-recently used asset: ${JSON.stringify(allAssetsUsedDiscoverySelection)}.`
  );
}
const leaderFallback = selectMechanismDiscoverySearchCell({
  cells: competitiveCells
});
if (
  leaderFallback?.cell_id !== "USDJPY|M15|breakout" ||
  leaderFallback.reason !== "asset_rotation_unseen"
) {
  throw new Error(`Discovery did not start its asset rotation from the strongest asset cell: ${JSON.stringify(leaderFallback)}.`);
}

const unsaturatedExploit = selectExploitSearchCell({
  cells: competitiveCells,
  recentAllocations: []
});
if (
  unsaturatedExploit?.cell_id !== "USDJPY|M15|breakout"
  || unsaturatedExploit.saturation_triggered !== false
) {
  throw new Error(`Unsaturated exploit selection did not retain the yield leader: ${JSON.stringify(unsaturatedExploit)}.`);
}

const saturatedLeaderHistory = [
  { cell_id: "EURUSD|M30|mean reversion", mode: SEARCH_ALLOCATION_MODES.COVERAGE, outcome: "rejected" },
  { cell_id: "XAUUSD|M15|momentum", mode: SEARCH_ALLOCATION_MODES.COVERAGE, outcome: "rejected" },
  ...Array.from({ length: 12 }, (_, index) => ({
    cell_id: "USDJPY|M15|breakout",
    mode: SEARCH_ALLOCATION_MODES.EXPLOIT,
    outcome: index < 8 ? "duplicate_block" : "rejected"
  }))
];
const saturatedExploit = selectExploitSearchCell({
  cells: competitiveCells,
  recentAllocations: saturatedLeaderHistory
});
if (
  saturatedExploit?.cell_id !== "GBPUSD|H1|trend following"
  || saturatedExploit.reason !== "duplicate_saturation_rotation"
  || saturatedExploit.saturation_triggered !== true
  || saturatedExploit.saturation_recent_selections !== 12
  || saturatedExploit.saturation_duplicate_rate !== 0.666667
) {
  throw new Error(`Duplicate-saturated exploit leader did not rotate predictably: ${JSON.stringify(saturatedExploit)}.`);
}
const belowThresholdExploit = selectExploitSearchCell({
  cells: competitiveCells,
  recentAllocations: saturatedLeaderHistory.map((entry, index) =>
    index === 9 ? { ...entry, outcome: "rejected" } : entry
  )
});
if (
  belowThresholdExploit?.cell_id !== "USDJPY|M15|breakout"
  || belowThresholdExploit.saturation_triggered !== false
) {
  throw new Error(`Exploit rotated below the 60% duplicate threshold: ${JSON.stringify(belowThresholdExploit)}.`);
}
const noCompetitiveAlternativeExploit = selectExploitSearchCell({
  cells: [competitiveCells[0], { ...competitiveCells[1], score: 70 }],
  recentAllocations: saturatedLeaderHistory
});
if (
  noCompetitiveAlternativeExploit?.cell_id !== "USDJPY|M15|breakout"
  || noCompetitiveAlternativeExploit.saturation_triggered !== false
) {
  throw new Error(
    `Exploit abandoned the leader without a competitive alternative: ${JSON.stringify(noCompetitiveAlternativeExploit)}.`
  );
}

try {
  await client.connect(transport);
  const tools = await client.listTools();
  const toolNames = tools.tools.map((tool) => tool.name);
  if (!toolNames.includes("strategy.search_yield_summary")) {
    throw new Error(`strategy.search_yield_summary is not registered. Tools: ${toolNames.join(", ")}`);
  }

  const result = await client.callTool({
    name: "strategy.search_yield_summary",
    arguments: {
      window_days: 14,
      min_attempts_per_cell: 0,
      limit: 20
    }
  });
  const text = result.content.find((part) => part.type === "text")?.text;
  const payload = text ? JSON.parse(text) : null;
  if (!payload?.ok) {
    throw new Error(`strategy.search_yield_summary failed: ${text || "missing result text"}`);
  }

  const data = payload.data || {};
  if (typeof data.configured !== "boolean") throw new Error("configured must be a boolean.");
  if (!data.generated_at) throw new Error("generated_at is required.");
  if (!data.thresholds || typeof data.thresholds !== "object") throw new Error("thresholds object is required.");
  if (!data.totals || typeof data.totals !== "object") throw new Error("totals object is required.");
  if (!Array.isArray(data.asset_evidence)) throw new Error("asset_evidence must be an array.");
  if (!Array.isArray(data.occupied_alpha_cores)) throw new Error("occupied_alpha_cores must be an array.");
  if (!Array.isArray(data.cells)) throw new Error("cells must be an array.");

  for (const key of [
    "conditions",
    "broad_pass",
    "optimized_pass",
    "forward_pass",
    "stored_for_review",
    "valid_broad_tests",
    "primary_broad_tests",
    "transferability_broad_tests",
    "unattributed_broad_tests"
  ]) {
    requireNumber(data.totals[key], `totals.${key}`);
  }

  for (const evidence of data.asset_evidence) {
    if (typeof evidence.asset !== "string" || !evidence.asset) throw new Error("asset_evidence.asset must be a non-empty string.");
    for (const key of ["valid_broad_tests", "primary_broad_tests", "transferability_broad_tests", "unattributed_broad_tests"]) {
      requireNumber(evidence[key], `asset_evidence.${key}`);
    }
    if (evidence.valid_broad_tests !== evidence.primary_broad_tests + evidence.transferability_broad_tests + evidence.unattributed_broad_tests) {
      throw new Error(`Asset broad evidence does not reconcile: ${JSON.stringify(evidence)}.`);
    }
  }

  if (data.cells.length) {
    const cell = data.cells[0];
    for (const key of ["cell_id", "asset", "timeframe", "strategy_family"]) {
      if (typeof cell[key] !== "string" || !cell[key]) throw new Error(`cell.${key} must be a non-empty string.`);
    }
    for (const key of [
      "attempts",
      "broad_pass",
      "optimized_pass",
      "forward_pass",
      "stored_for_review",
      "broad_pass_rate",
      "valid_broad_tests",
      "primary_broad_tests",
      "transferability_broad_tests",
      "unattributed_broad_tests"
    ]) {
      requireNumber(cell[key], `cell.${key}`);
    }
    if (!cell.score_inputs || typeof cell.score_inputs !== "object") {
      throw new Error("cell.score_inputs object is required.");
    }
  }

  console.log(JSON.stringify({
    ok: true,
    configured: data.configured,
    cell_count: data.cells.length,
    totals: data.totals
  }, null, 2));
} finally {
  await client.close();
}
