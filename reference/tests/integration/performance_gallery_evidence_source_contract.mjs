import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const source = readFileSync(resolve("services/management_api/server.mjs"), "utf8");

const gallerySqlStart = source.indexOf("const strategyPerformanceGallerySql = `");
const gallerySqlEnd = source.indexOf("const strategyPerformanceCorrelationSql = `", gallerySqlStart);
if (gallerySqlStart < 0 || gallerySqlEnd < 0) {
  throw new Error("Could not locate strategyPerformanceGallerySql.");
}

const gallerySql = source.slice(gallerySqlStart, gallerySqlEnd);
const localCurveStart = source.indexOf("async function localEquityCurveForRow");
const localCurveEnd = source.indexOf("function normalizeMonthlyReturn", localCurveStart);
const localCurveFunction = source.slice(localCurveStart, localCurveEnd);

const checks = {
  stored_review_prefers_monthly_series_source_run_with_equity_artifact: gallerySql.includes("lc.status = 'stored_for_review'")
    && gallerySql.includes("strategy_monthly_return_series series")
    && gallerySql.includes("series.source_run_id")
    && gallerySql.includes("r.run_id = ("),
  stored_review_source_run_priority_requires_equity_artifact: /r\.run_id = \([\s\S]*?series\.source_run_id[\s\S]*?\)[\s\S]*?AND EXISTS \([\s\S]*?equity_source\.run_id = r\.run_id[\s\S]*?lower\(equity_source\.uri\) LIKE '%equity_curve\.json%'[\s\S]*?\)[\s\S]*?THEN -2/.test(gallerySql),
  stored_review_prefers_runs_with_equity_artifact: gallerySql.includes("artifact equity_source")
    && gallerySql.includes("equity_source.kind = 'parsed_mt5_report'")
    && gallerySql.includes("lower(equity_source.uri) LIKE '%equity_curve.json%'"),
  selection_still_uses_coverage_after_evidence_priority: gallerySql.includes("WHEN r.from_date <= $2::date AND r.to_date >= $3::date THEN 0"),
  curve_represents_no_trade_tail_through_run_coverage: localCurveFunction.includes("coverage_anchor: true")
    && localCurveFunction.includes("coverage_anchor_added: coverageAnchorAdded")
    && localCurveFunction.includes("row.run_to_date")
};

const failures = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({ ok: true, contract: "performance_gallery_evidence_source", checks }, null, 2));
