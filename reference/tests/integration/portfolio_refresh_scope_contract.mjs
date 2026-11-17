import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import assert from "node:assert/strict";
import vm from "node:vm";
import { createHash } from "node:crypto";
import { conditionArtifactPaths } from "../../services/strategy_results.mjs";
import { portfolioEvidenceFreshness, portfolioEvidenceTargetDate } from "../../services/portfolio_evidence_freshness.mjs";

const runner = readFileSync(resolve("services/autonomous_loop/runner.mjs"), "utf8").replace(/\r\n/g, "\n");
const weeklyRules = readFileSync(resolve("config/weekly_refresh_rules.md"), "utf8");
const autonomousReadme = readFileSync(resolve("services/autonomous_loop/README.md"), "utf8");

const queueFunctionMatch = runner.match(
  /function queueDuePortfolioEvidenceRefreshes[\s\S]*?function activePortfolioEvidenceQueueAction/
);
if (!queueFunctionMatch) {
  throw new Error("Could not find queueDuePortfolioEvidenceRefreshes in autonomous runner.");
}
const queueFunction = queueFunctionMatch[0];
const scheduleFunctionMatch = runner.match(/function shouldRunPortfolioRefresh[\s\S]*?\n}\n/);
if (!scheduleFunctionMatch) throw new Error("Unable to locate shouldRunPortfolioRefresh().");
const scheduleFunction = scheduleFunctionMatch[0];
const fixedNow = Date.parse("2026-07-18T03:00:00.000Z");
const staleCoverage = portfolioEvidenceFreshness({
  to_date: "2026-06-30",
  updated_at: "2026-07-18T02:59:00.000Z"
}, { maxAgeHours: 24 * 7, nowMs: fixedNow });
const freshCoverage = portfolioEvidenceFreshness({
  to_date: "2026-07-15",
  updated_at: "2026-06-01T00:00:00.000Z"
}, { maxAgeHours: 24 * 7, nowMs: fixedNow });

const checks = {
  scheduled_refresh_excludes_candidate_and_rejected: queueFunction.includes('"candidate"')
    && queueFunction.includes('"rejected"')
    && queueFunction.includes("excludedLifecycleStatuses.has(lifecycle)"),
  scheduled_refresh_is_not_active_under_review_only: !queueFunction.includes('["active", "under_review"].includes(lifecycle)'),
  queued_payload_preserves_lifecycle_status: queueFunction.includes("lifecycle_status: lifecycle"),
  completed_stale_backfill_does_not_block_requeue: queueFunction.includes("const recentFailed")
    && queueFunction.includes("if (recentFailed && Number.isFinite(recentAtMs)"),
  scheduler_uses_evidence_coverage_not_write_timestamp: queueFunction.includes("portfolioEvidenceFreshness(strategy.monthly_return_series")
    && staleCoverage.due === true
    && freshCoverage.due === false,
  target_date_is_resolved_at_action_time: portfolioEvidenceTargetDate(null, fixedNow) === "2026-07-18"
    && /portfolioEvidenceTargetDate\(loopConfig\.portfolioEvidenceToDate\)/.test(runner),
  default_backfill_requires_exact_target_coverage: /PORTFOLIO_EVIDENCE_REUSE_MAX_AGE_DAYS",\s*0\)/.test(runner),
  scan_has_wall_clock_backstop: scheduleFunction.includes("portfolioRefreshIntervalHours")
    && scheduleFunction.includes("Date.now() - lastRefreshMs >= intervalMs")
    && /PORTFOLIO_REFRESH_INTERVAL_HOURS",\s*12\)/.test(runner),
  due_scan_is_not_starved_by_risk_sizing_work: runner.includes("&& !scheduledPortfolioRefreshDue\n      ? await fetchRiskSizingAuditCondition")
    && runner.includes("if (scheduledPortfolioRefreshDue)"),
  weekly_rules_document_exclusion_scope: weeklyRules.includes("except `candidate` and `rejected`"),
  autonomous_readme_documents_exclusion_scope: autonomousReadme.includes("not `candidate` or `rejected`")
};

const failures = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({ ok: true, checks }, null, 2));

// A selected condition's hash must never be paired with variant-wide source.
const definition = name => {
  const start = runner.indexOf(`function ${name}(`);
  return runner.slice(start, runner.indexOf("\nfunction ", start + 1));
};
const records = new Map();
const source = "void OnTick() {}";
const hash = createHash("sha256").update(source).digest("hex");
const root = resolve("fixture");
const paths = conditionArtifactPaths(root, "S", "S-V1", "C", hash);
const context = {
  localWorkRoot: root, agentQueueDir: resolve("fixture", "queue"), conditionArtifactPaths,
  join: (...parts) => resolve(...parts), safeId: value => value, nowIso: () => new Date().toISOString(),
  portfolioEvidenceFreshness: () => ({ due: true, reason: "evidence_coverage_stale" }),
  activePortfolioEvidenceQueueAction: () => null, latestPortfolioEvidenceQueueAction: () => null,
  portfolioEvidenceQueueMarketValue: value => value, artifactPath: value => value, cleanObject: value => value,
  writeJson: (path, record) => records.set(path, record), appendFileSync: () => {}
};
const queue = vm.runInNewContext(`${definition("queueDuePortfolioEvidenceRefreshes")}\nqueueDuePortfolioEvidenceRefreshes`, context);
queue([{ strategy_id: "S", current_variant_id: "S-V1", condition_id: "C", final_mq5_sha256: hash,
  current_status: "watchlist", asset: "XAUUSD", timeframe: "M15" }], { portfolioRefreshFailureRetryHours: 6 });
const action = [...records.values()][0];
assert.equal(action.payload.source_path, paths.source);
assert.equal(action.payload.source_sha256, hash);
const files = new Map([[paths.source, source], [resolve(root, "strategies", "S", "S-V1", "source.mq5"), "older variant-wide source"]]);
const spec = vm.runInNewContext(`${definition("portfolioEvidenceRefreshSpec")}\nportfolioEvidenceRefreshSpec`, {
  ...context, dirname: path => resolve(path, ".."), resolveWorkspacePath: value => value,
  readJson: () => ({}), existsSync: path => files.has(path), readText: path => files.get(path),
  fullHash: value => createHash("sha256").update(value).digest("hex"),
  portfolioEvidenceSpecMarketValue: value => value, normalizeMt5Date: value => value,
  portfolioEvidenceTargetDate: () => "2026.10.29"
});
const config = { portfolioEvidenceFromDate: "2026.01.01" };
assert.equal(spec(action, config).source, source);
files.set(paths.source, "tampered source");
assert.throws(() => spec(action, config), /source revision mismatch/);
files.delete(paths.source);
assert.equal(spec(action, config).source, null, "Exact-condition artifact backfill can proceed without local source.");
