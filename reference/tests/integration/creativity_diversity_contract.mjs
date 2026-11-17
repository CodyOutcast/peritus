import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import {
  SEARCH_ALLOCATION_MODES,
  scheduledSearchAllocationMode
} from "../../services/autonomous_loop/search_allocation_policy.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const runner = readFileSync(
  join(workspaceRoot, "services", "autonomous_loop", "runner.mjs"),
  "utf8"
);
const duplicatePolicy = readFileSync(
  join(workspaceRoot, "services", "autonomous_loop", "duplicate_alpha_policy.mjs"),
  "utf8"
);
const strategyTemplate = readFileSync(
  join(workspaceRoot, "templates", "mql5", "tiro_strategy_template.mq5"),
  "utf8"
);

function requireSource(snippet, message) {
  if (!runner.includes(snippet)) throw new Error(message);
}

const rollout = Array.from({ length: 100 }, (_, index) =>
  scheduledSearchAllocationMode({
    allocationNumber: index + 1,
    coveragePct: 15,
    mechanismDiscoveryPct: 5
  })
);
const rolloutCounts = Object.fromEntries(
  Object.values(SEARCH_ALLOCATION_MODES).map((mode) => [
    mode,
    rollout.filter((candidateMode) => candidateMode === mode).length
  ])
);
if (
  rolloutCounts.exploit !== 80
  || rolloutCounts.coverage !== 15
  || rolloutCounts.mechanism_discovery !== 5
) {
  throw new Error(`Unexpected rollout allocation: ${JSON.stringify(rolloutCounts)}.`);
}

for (const exitMode of [
  "time_boundary",
  "price_invalidation",
  "structure_break",
  "volatility_reversal",
  "completed_bar_trailing"
]) {
  requireSource(`mode: "${exitMode}"`, `Missing discovery exit rotation: ${exitMode}.`);
}
requireSource(
  "const mechanismDiscoveryFilterSuggestions = Object.freeze([0, 1, 0, 1, 2]);",
  "Mechanism-discovery filter suggestions are not deliberately rotated."
);
const discoveryBriefsIndex = runner.indexOf("const mechanismDiscoveryExitBriefs = Object.freeze([");
const runnerStartIndex = runner.indexOf("await main();");
if (discoveryBriefsIndex < 0 || runnerStartIndex < 0 || discoveryBriefsIndex > runnerStartIndex) {
  throw new Error("Mechanism-discovery constants must initialize before the autonomous runner starts.");
}
requireSource(
  "appendFileWithTransientRetry(path, `${JSON.stringify({ at: nowIso(), pid: process.pid, ...row })}\\n`);",
  "Autonomous loop logging does not retry transient Windows file-lock failures."
);
for (const dimension of [
  "reference_structure",
  "non_replaceable_setup",
  "entry_trigger",
  "directional_behavior",
  "entry_time_structure",
  "primary_exit"
]) {
  requireSource(`"${dimension}"`, `Discovery brief is missing core novelty dimension ${dimension}.`);
}
if (runner.includes("Asset, timeframe, parameters, session hours, filters, exits, naming, and risk settings do not count.")) {
  throw new Error("Discovery still classifies every primary-exit change as cosmetic context.");
}
requireSource(
  "seed.allocator?.mode === SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY",
  "Discovery briefs are not scoped to the mechanism-discovery lane."
);
requireSource(
  'numberEnv("TIRO_AUTONOMOUS_MECHANISM_DISCOVERY_PCT", 10)',
  "Mechanism discovery does not use the current 10% default."
);
for (const forbidden of [
  "TIRO_AUTONOMOUS_SEARCH_DUPLICATE_COOLDOWN_ENABLED",
  "TIRO_AUTONOMOUS_SEARCH_DUPLICATE_COOLDOWN_THRESHOLD",
  "TIRO_AUTONOMOUS_SEARCH_DUPLICATE_COOLDOWN_ALLOCATIONS",
  "duplicateCooledSearchCellIds",
  "duplicate_cooldown_next_competitive",
  "duplicate_cooldown_best_noncooled",
  "duplicate_cooldown_all_cells_mechanism_discovery"
]) {
  if (runner.includes(forbidden)) {
    throw new Error(`Idea-saturation feedback must not change the stable allocation schedule: ${forbidden}.`);
  }
}
if (
  !duplicatePolicy.includes("backend_failure_cooldown_ms")
  || !duplicatePolicy.includes("duplicateGateCooldownStatus")
  || !duplicatePolicy.includes("updateDuplicateGateFailureState")
) {
  throw new Error("Operational duplicate-backend cooldown and autonomous health probing must remain intact.");
}
requireSource(
  "recordSearchAllocationOutcome(state, seed, pipeline, loopConfig, { candidate, error: cycleError });",
  "Allocator outcomes are not retained from the exception-safe cycle finalizer."
);
requireSource(
  'const failureStage = error ? (candidate ? "candidate_pipeline" : "candidate_generation") : null;',
  "Failed generation and pipeline allocations are not classified in allocator memory."
);
requireSource("suggested_primary_exit: exitBrief", "Discovery exit suggestions are missing.");
requireSource("suggested_filter_count: suggestedFilterCount", "Discovery filter suggestions are missing.");
if (runner.includes("suppliedPrimaryExitMode !== expectedPrimaryExitMode") || runner.includes("follow the exact filter budget")) {
  throw new Error("Discovery suggestions must not override the economic thesis.");
}
requireSource("candidate alpha_signature.primary_exit.mode must equal candidate primary_exit_mode", "Chosen exit consistency must still be validated.");
requireSource(
  "Use no entry filter by default. Add one only when independently motivated by the thesis;",
  "Candidate generation still lacks the unbiased filter default."
);
requireSource(
  "Declare a primary thesis exit explicitly.",
  "Candidate generation does not require an explicit primary exit."
);
requireSource(
  "requireExplicitExit: true",
  "Fresh candidate normalization can still silently invent an exit."
);

const candidateShapeStart = runner.indexOf("function candidateJsonShape");
const candidateShapeEnd = runner.indexOf("function candidateIdeaJsonShape", candidateShapeStart);
const candidateShape = runner.slice(candidateShapeStart, candidateShapeEnd);
if (candidateShape.includes("server_time_exit")) {
  throw new Error("Candidate schema still biases generation toward server-time exits.");
}
for (const coreField of ["non_replaceable_setup", "entry_time_structure", "primary_exit"]) {
  if (!candidateShape.includes(coreField)) {
    throw new Error(`Candidate schema is missing lifecycle-core field: ${coreField}.`);
  }
}
for (const biasedTemplateToken of [
  "EntryStartHour",
  "ExitHour",
  "FilterOne",
  "ShouldRunDailySchedule"
]) {
  if (strategyTemplate.includes(biasedTemplateToken)) {
    throw new Error(`Strategy template still carries default convergence scaffold: ${biasedTemplateToken}.`);
  }
}
if (!strategyTemplate.includes("bool ShouldExitOnCompletedBar()")) {
  throw new Error("Strategy template does not expose a neutral completed-bar exit placeholder.");
}

console.log(JSON.stringify({ ok: true, rollout_counts: rolloutCounts }, null, 2));
