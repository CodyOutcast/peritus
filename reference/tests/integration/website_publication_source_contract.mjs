import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import {
  calculateResearchFootprint,
  FOOTPRINT_QUERIES,
  footprintExclusiveCutoff,
  roundHalfUp,
  STRATEGY_SOURCE_QUERY,
  PORTFOLIO_COMPONENT_SOURCE_QUERY,
  buildAutomaticPublicationEvidence,
  buildAutomaticEdgeFactor,
  datePart,
  publicationEvidenceSlug,
  publicProductClassification
} from "../../services/website_api/publication_source.mjs";
import { operatorMetricWindow } from "../../services/performance_metrics.mjs";
import { calculateAnnualizedSharpe, completeCalendarMonthlyReturns } from "../../services/website_api/sharpe_ratio.mjs";

const projectionRefresher = readFileSync(resolve("scripts/refresh_website_public_projection.mjs"), "utf8");
assert(/if \(value === undefined\) return 4;/.test(projectionRefresher), "Publication retention must preserve four recent snapshots by default.");
assert(/count < 4 \|\| count > 100/.test(projectionRefresher), "Publication retention must reject unsafe or unbounded values before pruning.");
assert(/publicationUsesLegacyFamily/.test(projectionRefresher) && /opening-range-breakout\|breakout-scalping\|momentum-scalping/.test(projectionRefresher), "Immutable legacy-family publications must remain pinned rollback targets.");
assert(/manifestDirectory/.test(projectionRefresher) && /publicationName/.test(projectionRefresher), "Runtime publication pruning must remove orphaned private manifests.");
assert(/--allow-contract-upgrade/.test(projectionRefresher)
  && /contract_upgrade_pending/.test(projectionRefresher)
  && /contractMajor\(active\.publication\.contract_version\) !== contractMajor\(projection\.publication\.contract_version\)/.test(projectionRefresher),
"Automatic refresh must hold a contract-major change as a draft until an explicit cutover is authorized.");

const calls = [];
const rawValues = [2268, 20457, 1249502, 105];
const client = {
  async query(text, params) {
    calls.push({ text, params });
    return { rows: [{ raw_value: rawValues[calls.length - 1] }] };
  }
};

const result = await calculateResearchFootprint(client, { now: new Date("2026-07-15T07:30:00.000Z") });
assert(footprintExclusiveCutoff("2026-07-15T07:30:00.000Z") === "2026-07-14T00:00:00.000Z", "The source cutoff must be the prior UTC-day boundary.");
assert(result.public_metrics.map((item) => item.value).join("|") === "2268|20500|1250000|100", "The strategies-tested count must remain exact while other private workload metrics use their declared rounding.");
assert(result.public_metrics[0].precision === "exact" && result.public_metrics[0].value === rawValues[0], "The exact strategies-tested value must equal its reproducible raw source count.");
assert(result.public_metrics.every((item) => item.through === "2026-07-13"), "The public through date must end before the exclusive UTC cutoff.");
assert(calls.length === 4 && calls.every((call) => call.params[0] === "2026-07-14T00:00:00.000Z"), "Every source query must use the same recorded cutoff.");
assert(result.provenance.every((item, index) => item.raw_value === rawValues[index] && item.public_value === result.public_metrics[index].value), "Private provenance must retain raw-to-public reproducibility.");
assert(roundHalfUp(15, 10) === 20 && roundHalfUp(14, 10) === 10, "Exact halfway values must round upward.");
assert(datePart(new Date(2026, 6, 18)) === "2026-07-18" && datePart("2026-07-18") === "2026-07-18",
  "PostgreSQL DATE values materialized at local midnight must retain their calendar day instead of shifting through UTC serialization.");

const strategySql = FOOTPRINT_QUERIES.strategies_evaluated;
const runSql = FOOTPRINT_QUERIES.completed_backtest_runs;
const monthsSql = FOOTPRINT_QUERIES.test_months_analyzed;
const correlationSql = FOOTPRINT_QUERIES.correlation_pairs_analyzed;
for (const sql of [strategySql, runSql, monthsSql]) {
  assert(/r\.status\s*=\s*'completed'/i.test(sql), "Historical workload queries must include only completed runs.");
  assert(/r\.run_type\s*<>\s*'manual_fixture'/i.test(sql), "Manual fixtures must be excluded from historical workload.");
  assert(/portfolio_ea/i.test(sql) && /portfolio_ea_component/i.test(sql), "Historical workload must exclude internal wrapper records.");
  assert(/COALESCE\(r\.completed_at,\s*r\.created_at\)\s*<\s*\$1/i.test(sql), "Historical workload must apply the recorded exclusive cutoff.");
}
assert(/count\(DISTINCT r\.strategy_id\)/i.test(strategySql), "Strategies tested must count distinct individual strategies.");
assert(/count\(DISTINCT r\.run_id\)/i.test(runSql), "Completed evaluation runs must count distinct runs.");
assert(/date_part\('year'/i.test(monthsSql) && /\+\s*1/i.test(monthsSql), "Test months must sum inclusive calendar-month spans.");
assert(/common_month_count\s*>=\s*2/i.test(correlationSql) && /correlation\.correlation\s+IS NOT NULL/i.test(correlationSql), "Correlation workload must apply the stored source minimum-data and completion rules.");
assert(!/correlation\.computed_at\s*<\s*\$1/i.test(correlationSql)
  && /GREATEST\(series_a\.created_at,\s*series_b\.created_at\)\s*<\s*\$1/i.test(correlationSql), "The delayed cumulative correlation count must use stable source-series creation dates, not the mutable recomputation timestamp.");
assert(/website_strategy_public_identity/i.test(STRATEGY_SOURCE_QUERY), "The publication source must use persistent public strategy slugs.");
assert(/strategy_monthly_return_series/i.test(STRATEGY_SOURCE_QUERY) && /weekly_metric_snapshot/i.test(STRATEGY_SOURCE_QUERY), "The publication source must deterministically select stored portfolio evidence without a management endpoint.");
assert(/monthly_series\.return_method\s+AS\s+series_return_method/i.test(STRATEGY_SOURCE_QUERY), "The publication source must select the stored monthly-return unit contract explicitly.");
assert(/weekly\.recent_3m_profit_factor/i.test(STRATEGY_SOURCE_QUERY) && /weekly\.recent_12m_profit_factor/i.test(STRATEGY_SOURCE_QUERY), "The public EdgeFactor source must match the operator dashboard's latest weekly 3m/12m PF flow.");
assert(/CASE WHEN condition\.status = 'stored_for_review' THEN final_metric\.profit_factor END/i.test(STRATEGY_SOURCE_QUERY)
  && /weekly\.full_window_profit_factor/i.test(STRATEGY_SOURCE_QUERY), "The public primary metric source must preserve the operator dashboard's final-reoptimization-before-weekly precedence.");
assert(!/robust_factor/i.test(STRATEGY_SOURCE_QUERY), "The public publication source must not select the private Robust Factor metric.");
assert(!/(rule_summary|logic_summary|human_notes)/i.test(STRATEGY_SOURCE_QUERY), "The private publication source must not select strategy implementation summaries or notes.");
assert(/portfolio_ea_component/i.test(PORTFOLIO_COMPONENT_SOURCE_QUERY) && /enabled\s*=\s*true/i.test(PORTFOLIO_COMPONENT_SOURCE_QUERY), "Automatic portfolio products must use enabled stored components.");

const automaticEvidence = buildAutomaticPublicationEvidence({
  series_from_date: "2025-01-01",
  series_to_date: "2025-12-31",
  series_updated_at: "2026-01-02T00:00:00.000Z",
  series_return_method: "first_last_observed_balance_calendar_month_v1",
  monthly_returns_json: Array.from({ length: 12 }, (_, index) => ({ month: `2025-${String(index + 1).padStart(2, "0")}`, return: index % 2 ? -0.01 : 0.02, net_pnl: index % 2 ? -1 : 2, start_balance: 100, end_balance: index % 2 ? 99 : 102, point_count: 2 })),
  profit_factor: 1.25,
  trade_count: 120,
  robust_factor: 2.738613,
  metrics_json: { win_rate: 0.55, robust_factor: 2.738613, equity_drawdown_relative: 14.75, edge_decay_score: 88, logic_summary: "private canary" }
}, "automatic-source-test", new Date("2026-01-03T00:00:00.000Z"));
const sameAutomaticEvidenceLater = buildAutomaticPublicationEvidence({
  series_from_date: "2025-01-01",
  series_to_date: "2025-12-31",
  series_updated_at: "2026-01-02T00:00:00.000Z",
  series_return_method: "first_last_observed_balance_calendar_month_v1",
  monthly_returns_json: Array.from({ length: 12 }, (_, index) => ({ month: `2025-${String(index + 1).padStart(2, "0")}`, return: index % 2 ? -0.01 : 0.02, net_pnl: index % 2 ? -1 : 2, start_balance: 100, end_balance: index % 2 ? 99 : 102, point_count: 2 })),
  profit_factor: 1.25,
  trade_count: 120,
  robust_factor: 2.738613,
  metrics_json: { win_rate: 0.55, robust_factor: 2.738613, equity_drawdown_relative: 14.75, edge_decay_score: 88, logic_summary: "private canary" }
}, "automatic-source-test", new Date("2026-02-03T00:00:00.000Z"));
const legacyLabeledEvidence = buildAutomaticPublicationEvidence({
  series_from_date: "2025-01-01",
  series_to_date: "2025-12-31",
  series_updated_at: "2026-01-02T00:00:00.000Z",
  series_return_method: "monthly_net_pnl_div_month_start_balance",
  monthly_returns_json: automaticEvidence.evidence?.monthly_returns.points || []
}, "legacy-source-test", new Date("2026-01-03T00:00:00.000Z"));
assert(legacyLabeledEvidence.evidence === null, "A legacy methodology label must not be inferred to satisfy the verified public v4 method.");
const corruptedSource = {
  series_from_date: "2025-01-01",
  series_to_date: "2025-12-31",
  series_updated_at: "2026-01-02T00:00:00.000Z",
  series_return_method: "first_last_observed_balance_calendar_month_v1",
  monthly_returns_json: [{ month: "2025-01", return: 0.02, net_pnl: 999, start_balance: 100, end_balance: 102, point_count: 2 }]
};
assert(buildAutomaticPublicationEvidence(corruptedSource, "corrupted-source-test", new Date("2026-01-03T00:00:00.000Z")).evidence === null,
  "A v4-labeled series whose stored return does not reproduce its balance observations must fail closed.");
assert(automaticEvidence.evidence?.monthly_returns.points.length === 12 && automaticEvidence.evidence.metrics.win_rate_pct === 55, "Automatic evidence must normalize stored monthly percentages and fraction-form win rate.");
assert(automaticEvidence.evidence.monthly_returns.points[0].return_pct === 2
  && automaticEvidence.evidence.monthly_returns.points[1].return_pct === -1, "Stored monthly return fractions must be converted to public percentage points exactly once.");
assert(automaticEvidence.evidence.metrics.sharpe_ratio === calculateAnnualizedSharpe(automaticEvidence.evidence.monthly_returns.points)
  && !("robust_factor" in automaticEvidence.evidence.metrics), "Automatic evidence must derive annualized Sharpe from its frozen monthly returns without exposing Robust Factor.");
const completedMonths = completeCalendarMonthlyReturns({ start: "2025-01-01", end: "2025-03-31" }, [
  { month: "2025-01", return_pct: 1 }, { month: "2025-03", return_pct: -1 }
]);
assert(completedMonths.length === 3 && completedMonths[1].month === "2025-02" && completedMonths[1].return_pct === 0, "Sharpe inputs must include missing no-trade calendar months as 0% returns.");
const alternatingReturns = Array.from({ length: 12 }, (_, index) => ({ return_pct: index % 2 ? -1 : 2 }));
const expectedSharpe = Number((0.5 / Math.sqrt(27 / 11) * Math.sqrt(12)).toFixed(6));
assert(calculateAnnualizedSharpe(alternatingReturns) === expectedSharpe, "Sharpe must use arithmetic mean, n-1 sample variance, and square-root-of-12 annualization.");
assert(calculateAnnualizedSharpe(alternatingReturns.slice(0, 11)) === null
  && calculateAnnualizedSharpe(Array.from({ length: 12 }, () => ({ return_pct: 0 }))) === null, "Sharpe must be unavailable below 12 months or at zero volatility.");
const expectedCompoundedIndex = automaticEvidence.evidence.monthly_returns.points.reduce((index, point) => index * (1 + point.return_pct / 100), 100);
const publishedFinalIndex = automaticEvidence.evidence.curve.points.at(-1).value;
assert(Math.abs(publishedFinalIndex - expectedCompoundedIndex) < 0.000001
  && Math.abs(automaticEvidence.evidence.metrics.total_return_pct - (expectedCompoundedIndex - 100)) < 0.000001,
"The public curve and total return must compound corrected percentage-point monthly values.");
const flatCoverageEvidence = buildAutomaticPublicationEvidence({
  series_from_date: "2025-01-01",
  series_to_date: "2026-01-15",
  series_updated_at: "2026-01-15T12:00:00.000Z",
  series_return_method: "first_last_observed_balance_calendar_month_v1",
  monthly_returns_json: [{ month: "2025-12", return: 0.02, net_pnl: 2, start_balance: 100, end_balance: 102, point_count: 2 }],
  profit_factor: 1.2,
  trade_count: 10,
  metrics_json: {}
}, "flat-coverage-test", new Date("2026-01-16T00:00:00.000Z"));
assert(flatCoverageEvidence.evidence.curve.points.at(-1).date === "2026-01-15",
  "A public curve must extend flat through the evidence window when the strategy has no later trade point.");
assert(automaticEvidence.evidence.methodology_id === "methodology_public_monthly_snapshot_v4", "Sharpe-ratio semantics require a new brand-neutral immutable methodology identifier.");
assert(automaticEvidence.evidence.source.provider === "metasignals_pro" && automaticEvidence.evidence.source.label === "MetaMind historical evaluation", "Automatic public evidence must use the current MetaMind presentation identity and stable company provider key.");
const expectedCurveMaxDrawdown = Math.max(...automaticEvidence.evidence.curve.points.map((point) => point.drawdown_pct));
assert(automaticEvidence.evidence.metrics.max_drawdown_pct === expectedCurveMaxDrawdown
  && automaticEvidence.evidence.metrics.max_drawdown_pct !== 14.75
  && Number.isFinite(automaticEvidence.evidence.metrics.sharpe_ratio)
  && !("robust_factor" in automaticEvidence.evidence.metrics), "Automatic evidence must derive maximum drawdown and Sharpe ratio without retaining the private RF value.");
assert(JSON.stringify(automaticEvidence) === JSON.stringify(sameAutomaticEvidenceLater), "Unchanged source evidence must produce immutable public content across refresh times.");
assert(!JSON.stringify(automaticEvidence).includes("private canary") && !JSON.stringify(automaticEvidence).includes("net_pnl")
  && !JSON.stringify(automaticEvidence).includes("start_balance") && !JSON.stringify(automaticEvidence).includes("edge_decay_score"), "Automatic evidence must allowlist values without account-scale, implementation, or internal scoring data.");

const automaticEdgeFactor = buildAutomaticEdgeFactor({
  recent_3m_profit_factor: 1.44,
  recent_12m_profit_factor: 1.2,
  weekly_metrics_updated_at: "2026-01-02T00:00:00.000Z"
});
assert(automaticEdgeFactor.status === "available" && automaticEdgeFactor.value === 1.2
  && automaticEdgeFactor.recent_window_months === 3 && automaticEdgeFactor.long_term_window_months === 12, "EdgeFactor must reproduce PF(3m) / PF(12m) with the operator dashboard window semantics.");
const unavailableEdgeFactor = buildAutomaticEdgeFactor({ recent_3m_profit_factor: 1.1, recent_12m_profit_factor: 0, weekly_metrics_updated_at: "2026-01-02T00:00:00.000Z" });
assert(unavailableEdgeFactor.status === "unavailable" && unavailableEdgeFactor.value === null, "A missing or non-positive PF(12m) denominator must produce unavailable EdgeFactor.");

assert(publicationEvidenceSlug({ is_wrapper: false, public_slug: "strategy-public", product_public_slug: "portfolio-public" }) === "strategy-public"
  && publicationEvidenceSlug({ is_wrapper: true, public_slug: "", product_public_slug: "portfolio-public" }) === "portfolio-public", "Portfolio evidence must use the product identity rather than the absent strategy identity.");
assert(publicProductClassification(9).category === "expert_advisor"
  && publicProductClassification(10).category === "darwinex_portfolio"
  && publicProductClassification(10).provider.key === "darwinex", "Public product classification must match the operator dashboard's ten-component Darwinex threshold.");
const alignedWindow = operatorMetricWindow({ profitFactor: 1.4, tradeCount: 625, robustFactor: 10, metrics: { equity_drawdown_relative: "12.5%", win_rate: 0.52 } });
assert(alignedWindow.profit_factor === 1.4 && alignedWindow.trade_count === 625 && alignedWindow.robust_factor === 10
  && alignedWindow.max_drawdown_percent === 12.5 && alignedWindow.win_rate === 0.52, "Public and management projections must share one canonical operator metric normalizer.");

const smallCohortClient = { async query() { return { rows: [{ raw_value: 9 }] }; } };
let smallCohortBlocked = false;
try { await calculateResearchFootprint(smallCohortClient, { now: new Date("2026-07-15T07:30:00.000Z") }); }
catch { smallCohortBlocked = true; }
assert(smallCohortBlocked, "A non-exempt private cohort from 1 through 9 must still block publication after the exact strategies-tested exception.");

console.log(JSON.stringify({
  ok: true,
  source_queries_versioned: true,
  automatic_public_source_sanitized: true,
  common_utc_cutoff: "2026-07-14T00:00:00.000Z",
  through: "2026-07-13",
  raw_values: rawValues,
  public_values: result.public_metrics.map((item) => item.value),
  half_up_rounding_verified: true,
  exact_strategies_tested_verified: true,
  edge_factor_operator_formula_verified: true,
  small_cohort_block_verified: true
}, null, 2));

function assert(condition, message) { if (!condition) throw new Error(message); }
