import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverSource = readFileSync(join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs"), "utf8");
const runnerSource = readFileSync(join(workspaceRoot, "services", "autonomous_loop", "runner.mjs"), "utf8");

const requiredFragments = [
  "function monthlySeriesEvidenceRank(record = {})",
  "run_type: run.run_type",
  "window_label: run.window_label",
  "run_type,",
  "window_label,",
  "series.to_date::text AS to_date",
  "source_evidence_rank DESC",
  "existing_monthly_series_has_stronger_evidence_stage",
  "existing_monthly_series_has_longer_window",
  "const correlationResult = await recomputeMonthlyReturnCorrelations(client, record.strategy_id);"
];

for (const fragment of requiredFragments) {
  if (!serverSource.includes(fragment)) {
    throw new Error(`Monthly return precedence contract missing fragment: ${fragment}`);
  }
}

const rankFunctionStart = serverSource.indexOf("function monthlySeriesEvidenceRank(record = {})");
const rankFunctionEnd = serverSource.indexOf("async function dbUpsertMonthlyReturnSeriesAndCorrelations", rankFunctionStart);
const rankFunction = serverSource.slice(rankFunctionStart, rankFunctionEnd);
for (const fragment of [
  "final_reoptimization",
  "weekly_refresh",
  "forward_test",
  "optimization",
  "broad|scout"
]) {
  if (!rankFunction.includes(fragment)) {
    throw new Error(`Monthly return evidence rank does not cover ${fragment}`);
  }
}

const upsertStart = serverSource.indexOf("async function dbUpsertMonthlyReturnSeriesAndCorrelations");
const upsertEnd = serverSource.indexOf("async function dbWriteWeeklyMetricSnapshotFromParsedReport", upsertStart);
const upsertFunction = serverSource.slice(upsertStart, upsertEnd);
if (!/incomingEvidence\.rank < existingEvidence\.rank/.test(upsertFunction)) {
  throw new Error("Monthly series upsert must preserve a stronger existing evidence stage.");
}
if (!/monthlyReturns\.length < existingMonthCount\s*&&\s*!incomingHasNewerCoverage/.test(upsertFunction)) {
  throw new Error("Monthly series upsert must preserve a longer existing same-rank window.");
}
if (!/incomingHasNewerCoverage/.test(upsertFunction) || !/toDate > String\(existingRow\.to_date/.test(upsertFunction)) {
  throw new Error("A full-history weekly series with newer coverage must supersede an older final-stage series.");
}
if (!/preserved_existing:\s*true/.test(upsertFunction)) {
  throw new Error("Monthly series upsert must report preserved_existing when it refuses a downgrade.");
}

const broadPostflightStart = runnerSource.indexOf("function verifyBroadPostflight");
const broadPostflightEnd = runnerSource.indexOf("function verifyFinalPassPostflight", broadPostflightStart);
const broadPostflightFunction = runnerSource.slice(broadPostflightStart, broadPostflightEnd);
if (!/monthlySeries\.preserved_existing\s*!==\s*true/.test(broadPostflightFunction)) {
  throw new Error("Broad postflight must accept a deliberately preserved existing monthly-return series.");
}
if (!/monthly_return_series_not_recorded.*monthlySeries\.reason/.test(broadPostflightFunction)) {
  throw new Error("Broad postflight failures must retain the monthly-series persistence reason for diagnosis.");
}
if (!runnerSource.includes('broad_postflight_policy_version: "preserved_monthly_series_v1"')) {
  throw new Error("Autonomous-loop boot evidence must identify the preserved-series postflight policy version.");
}

const updateConditionStart = serverSource.indexOf('registerTool(\n  "strategy.update_condition"');
const updateConditionEnd = serverSource.indexOf("function researchSourceRow", updateConditionStart);
const updateConditionTool = serverSource.slice(updateConditionStart, updateConditionEnd);
if (!/dbReconcileStrategyLifecycle\(\s*client,\s*condition\.strategy_id/.test(updateConditionTool)) {
  throw new Error("strategy.update_condition must reconcile lifecycle after condition status updates.");
}
if (!/const correlationResult = dbResult\?\.condition\?\.strategy_id[\s\S]*await withDb\(async \(client\) => recomputeMonthlyReturnCorrelations\(client, dbResult\.condition\.strategy_id\)\)/.test(updateConditionTool)) {
  throw new Error("strategy.update_condition must recompute correlations after lifecycle reconciliation.");
}
if (!/monthly_return_correlation:\s*correlationResult/.test(updateConditionTool)) {
  throw new Error("strategy.update_condition must return correlation recompute details.");
}

console.log(JSON.stringify({ ok: true, contract: "monthly_return_series_precedence" }, null, 2));
