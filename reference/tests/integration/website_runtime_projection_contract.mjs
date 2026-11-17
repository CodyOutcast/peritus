import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { activatePublication } from "../../services/website_api/publication_store.mjs";
import { buildRuntimePublication, buildSharpeRatioDistribution, PublicationBuildError, publicStrategyIdentity } from "../../services/website_api/runtime_projection.mjs";
import { createWebsiteApiServer } from "../../services/website_api/server.mjs";
import { publicContentSha256, validateWebsitePublication } from "../../services/website_api/publication_schema.mjs";

const now = new Date();
const source = publicationSource();
const { projection, privateManifest } = buildRuntimePublication(source, { now });
const serialized = JSON.stringify(projection);
const publicSlugs = new Set(projection.strategies.map((entry) => entry.card.slug));

assert(projection.strategies.length === 60, "Every eligible individual strategy must be published exactly once.");
assert(publicSlugs.size === 60, "The eligible strategy projection must not contain duplicates.");
assert(privateManifest.eligibility.eligible_count === 60 && privateManifest.eligibility.public_count === 60, "Private eligibility and public counts must reconcile.");
assert(privateManifest.eligibility.exceptional_suppression_count === 0, "The fixture must not hide routine editorial omissions as exceptional suppressions.");
assert(projection.overview.strategy_summary.published_count === 60, "Overview must report the complete eligible publication.");
assert(projection.publication.contract_version === "2.0", "The Sharpe-ratio revision must publish contract version 2.0.");
assert(projection.strategies.every((entry) => /^[A-HJ-NP-Z2-9]{7}_[A-Z0-9]+_[A-Z0-9]+$/.test(entry.card.name)), "Every public strategy name must use the opaque code, instrument, and timeframe format.");
assert(projection.strategies.every((entry) => entry.card.slug === `s-${entry.card.name.slice(0, 7).toLowerCase()}`), "Every public strategy route must use only its opaque code.");
assert(projection.strategies.every((entry) => entry.card.name.endsWith("_EURUSD_M15")), "Opaque strategy names must preserve the public instrument and timeframe conditions.");
assert(publicStrategyIdentity({ strategy_id: "stable-internal-id", symbol: "XAUUSD.a", timeframe: "M15" }).name.endsWith("_XAUUSD_M15"), "Broker symbol suffixes must not leak into the public condition name.");
const vincentIdentity = publicStrategyIdentity({
  strategy_id: "vincent-protocol-strategy",
  canonical_name: "abcdefg_XAUUSD_M5(Vincent)",
  symbol: "XAUUSD",
  timeframe: "M5"
});
assert(vincentIdentity.name.endsWith("_XAUUSD_M5") && !vincentIdentity.name.includes("Vincent"), "The private (Vincent) naming protocol must never enter the opaque public strategy name.");
const sharpeDistribution = projection.overview.strategy_summary.sharpe_ratio_distribution;
assert(sharpeDistribution.total_strategy_count === 60 && sharpeDistribution.computed_strategy_count === 30 && sharpeDistribution.unavailable_strategy_count === 30, "The Sharpe-ratio population must reconcile with the complete public catalog and evidence availability.");
assert(sharpeDistribution.risk_free_rate_annual_pct === 0 && sharpeDistribution.minimum_month_count === 12 && sharpeDistribution.annualization_factor === 12, "The Sharpe distribution must expose its reproducible calculation assumptions.");
assert(sharpeDistribution.continuous_histogram.scale.min === -1 && sharpeDistribution.continuous_histogram.scale.max === 3
  && sharpeDistribution.continuous_histogram.scale.tick_interval === 0.5, "The chart-ready Sharpe histogram must declare the fixed -1 to 3 display scale.");
const boundaryDistribution = buildSharpeRatioDistribution([-1.01, -1, -0.51, -0.5, -0.01, 0, 0.49, 0.5, 0.99, 1, 1.49, 1.5, 1.99, 2, 2.49, 2.5, 2.99, 3]
  .map((sharpeRatio) => ({ detail: { evidence: { metrics: { sharpe_ratio: sharpeRatio } } } })));
assert(boundaryDistribution.continuous_histogram.bins.map((bin) => bin.count).join("|") === "2|2|2|2|2|2|2|2"
  && boundaryDistribution.continuous_histogram.underflow.count === 1 && boundaryDistribution.continuous_histogram.overflow.count === 1,
"Chart bins must be lower-inclusive and upper-exclusive, with exact underflow and overflow boundaries.");
assert(projection.overview.research_footprint.map((item) => item.key).join("|") === "strategies_evaluated|completed_backtest_runs|test_months_analyzed|correlation_pairs_analyzed", "The four required footprint metrics must be in contract order.");
assert(projection.overview.research_footprint[0].value === 2268 && projection.overview.research_footprint[0].precision === "exact", "Strategies tested must publish the reproducible exact private-source count.");
assert(projection.overview.research_footprint.every((item) => item.through === "2026-07-13"), "Footprint metrics must use the delayed UTC cutoff date.");
assert(projection.strategies.filter((entry) => entry.detail.evidence === null).length === 30, "Missing evidence must produce public unavailable states instead of omission.");
assert(projection.strategies.filter((entry) => entry.detail.evidence === null).every((entry) => entry.card.evidence.availability === "not_published"), "Evidence-unavailable cards must use not_published.");
assert(projection.correlations.strategies.length === 30, "Correlation eligibility must not limit the 60-record gallery.");
assert(projection.correlations.cells.length === 435, "All offline correlation pairs must remain available for deterministic response subsets.");
const partialMonthSource = structuredClone(source);
for (const row of partialMonthSource.strategies.filter((entry) => entry.approved_evidence)) {
  row.approved_evidence.period.end = "2026-09-20";
  row.approved_evidence.observed_through = "2026-09-20T00:00:00.000Z";
  row.approved_evidence.as_of = "2026-09-24T07:47:56.350Z";
  row.approved_evidence.calculated_at = "2026-09-24T07:47:56.350Z";
  row.approved_evidence.stale_after = "2026-10-01T00:00:00.000Z";
}
const partialMonthProjection = buildRuntimePublication(partialMonthSource, { now: new Date("2026-09-24T14:39:25.870Z") }).projection;
assert(partialMonthProjection.strategies[0].detail.evidence.monthly_returns.points.at(-1).month === "2026-09", "The current calendar-month return must remain represented by its YYYY-MM bucket.");
assert(partialMonthProjection.correlations.data_through === "2026-09-20"
  && partialMonthProjection.correlations.cells.every((cell) => cell.overlap_end === "2026-09-20"), "Correlation observation dates must stop at the latest actual observation rather than the calendar month end.");
const futureDatedProjection = structuredClone(partialMonthProjection);
futureDatedProjection.correlations.cells[0].overlap_end = "2026-09-30";
futureDatedProjection.correlations.data_through = "2026-09-30";
let futureDatedBlocked = false;
try { validateWebsitePublication(futureDatedProjection); }
catch { futureDatedBlocked = true; }
assert(futureDatedBlocked, "Publication validation must reject future-dated correlation observation boundaries.");
assert(projection.strategies.filter((entry) => entry.card.edge_factor.status === "available").length === 45
  && projection.strategies.filter((entry) => entry.card.edge_factor.status === "unavailable").length === 15, "Every public strategy must carry an explicit available or unavailable EdgeFactor state.");
assert(projection.strategies.every((entry) => JSON.stringify(entry.card.edge_factor) === JSON.stringify(entry.detail.edge_factor)), "Strategy card/detail EdgeFactor must be publication-consistent.");
assert(projection.products.length === 1 && projection.products[0].card.destination === null && projection.products[0].card.construction.public_strategy_count === 10, "An eligible wrapper must project as a destination-free monitoring product with independently public components.");
assert(projection.products[0].card.category === "darwinex_portfolio" && projection.products[0].card.provider.key === "darwinex", "A product with ten components must retain the source's Darwinex portfolio classification.");
const trackRecordSource = structuredClone(source);
const productTrackRecord = { ...evidence(99), scope: "product_track_record" };
trackRecordSource.products[0].detail.evidence = [productTrackRecord];
trackRecordSource.products[0].detail.primary_evidence_id = productTrackRecord.evidence_id;
trackRecordSource.products[0].card.evidence = Object.fromEntries([
  "availability", "evidence_id", "mode", "freshness", "label", "period", "as_of", "delay_minutes", "metrics", "methodology_id", "disclosure"
].map((key) => [key, structuredClone(productTrackRecord[key])]));
trackRecordSource.products[0].card.curve = structuredClone(productTrackRecord.curve);
const trackRecordProjection = buildRuntimePublication(trackRecordSource, { now }).projection;
assert(trackRecordProjection.overview.product_summary.with_track_record_count === 2, "Each qualifying product track record must represent two internal signals in the public count.");
const legacyTrackRecordProjection = structuredClone(trackRecordProjection);
legacyTrackRecordProjection.overview.product_summary.with_track_record_count = 1;
let legacyTrackRecordBlocked = false;
try { validateWebsitePublication(legacyTrackRecordProjection); }
catch { legacyTrackRecordBlocked = true; }
assert(legacyTrackRecordBlocked, "New publications must not use the legacy one-per-product track-record count.");
validateWebsitePublication(legacyTrackRecordProjection, { allowLegacySingleTrackRecordCount: true });
assert(!serialized.includes("internal-strategy-") && !serialized.includes("under_review") && !serialized.includes('"current_status"'), "Internal IDs and raw lifecycle values must not cross the public boundary.");
assert(!serialized.includes("Approved strategy") && !serialized.includes("approved-strategy-"), "Canonical strategy names and legacy name-derived slugs must not cross the public boundary.");
assert(!serialized.includes("rule_summary") && !serialized.includes("logic_summary")
  && projection.strategies.every((entry) => !("public_summary" in entry.card) && !("public_summary" in entry.detail)), "Strategy implementation summaries must not exist in the public strategy contract.");
assert(projection.strategies.filter((entry) => entry.detail.evidence).every((entry) => Number.isFinite(entry.card.evidence.metrics.sharpe_ratio)
  && entry.card.evidence.metrics.sharpe_ratio === entry.detail.evidence.metrics.sharpe_ratio), "Strategy cards and details must expose the same annualized Sharpe ratio.");
assert(!serialized.includes("robust_factor") && serialized.includes("sharpe_ratio"), "Contract 2.0 must remove every public Robust Factor field and publish Sharpe ratio instead.");
assert(!/\btiro\b/i.test(serialized) && serialized.includes("MetaMind"), "Contract 2.0 must expose MetaMind rather than the retired Tiro presentation identity.");
const retiredBrandProjection = structuredClone(projection);
retiredBrandProjection.methodology.methodologies[0].label = "Tiro monthly historical evaluation";
let retiredBrandBlocked = false;
try { validateWebsitePublication(retiredBrandProjection); }
catch { retiredBrandBlocked = true; }
assert(retiredBrandBlocked, "Contract 2.0 validation must fail closed if retired Tiro presentation text enters a public snapshot.");
assert(projection.strategies.filter((entry) => entry.detail.evidence).every((entry) => entry.detail.evidence.metrics.max_drawdown_pct === Math.max(...entry.detail.evidence.curve.points.map((point) => point.drawdown_pct))), "Published maximum drawdown must equal the largest drawdown on the published normalized curve.");
assert(projection.strategies[0].card.family.key === "momentum" && projection.strategies[0].card.family.label === "Momentum", "Stored canonical strategy_family must own public taxonomy even when public_metadata contains a conflicting family override.");
assert(!serialized.includes("candidate-private") && !serialized.includes("rejected-private") && !serialized.includes("deleted-private") && !serialized.includes("wrapper-private"), "Excluded lifecycle, deleted, and wrapper records must not appear.");

const laterBuild = buildRuntimePublication(source, { now: new Date(now.getTime() + 10 * 60_000) }).projection;
assert(publicContentSha256(laterBuild) === publicContentSha256(projection), "Build time alone must not change immutable public content.");

const renamedSource = structuredClone(source);
renamedSource.strategies[0].canonical_name = "A newly renamed proprietary strategy";
renamedSource.strategies[0].public_metadata = { ...renamedSource.strategies[0].public_metadata, name: "An unsafe public override" };
const renamedProjection = buildRuntimePublication(renamedSource, { now }).projection;
assert(renamedProjection.strategies.some((entry) => entry.card.slug === projection.strategies[0].card.slug && entry.card.name === projection.strategies[0].card.name), "Canonical names and name overrides must not affect the stable opaque public identity.");

const missingCanonicalInput = structuredClone(source);
missingCanonicalInput.strategies[0].symbol = "";
let blocked = null;
try { buildRuntimePublication(missingCanonicalInput, { now }); }
catch (error) { blocked = error; }
assert(blocked instanceof PublicationBuildError && blocked.details[0].missing_fields.includes("strategy.symbol"), "A missing canonical projection input must block the draft with private actionable detail.");

const invalidFamilyInput = structuredClone(source);
invalidFamilyInput.strategies[0].strategy_family = "systematic";
let invalidFamilyBlocked = null;
try { buildRuntimePublication(invalidFamilyInput, { now }); }
catch (error) { invalidFamilyBlocked = error; }
assert(invalidFamilyBlocked instanceof PublicationBuildError && invalidFamilyBlocked.details[0].missing_fields.includes("strategy.strategy_family"), "A non-canonical stored family must block a new public projection.");

const invalidSuppression = structuredClone(source);
invalidSuppression.strategies[0].exceptional_suppression = { active: true, private_reason: "", approved_at: null, approved_by: "" };
let suppressionBlocked = false;
try { buildRuntimePublication(invalidSuppression, { now }); }
catch (error) { suppressionBlocked = error instanceof PublicationBuildError; }
assert(suppressionBlocked, "Exceptional suppression must require a private reason, approver, and approval time.");

const noEvidenceSource = structuredClone(source);
for (const row of noEvidenceSource.strategies) {
  row.approved_evidence = null;
  row.approved_methodology = null;
  row.monthly_return_methodology_id = null;
}
const noEvidenceDistribution = buildRuntimePublication(noEvidenceSource, { now }).projection.overview.strategy_summary.sharpe_ratio_distribution;
assert(noEvidenceDistribution.computed_strategy_count === 0 && noEvidenceDistribution.unavailable_strategy_count === 60
  && noEvidenceDistribution.buckets.every((bucket) => bucket.count === 0 && bucket.share_pct === 0), "An empty evidence population must publish a complete unavailable state without inferred zero values.");

const partialEvidenceSource = structuredClone(source);
partialEvidenceSource.strategies[0].approved_evidence.monthly_returns.points = partialEvidenceSource.strategies[0].approved_evidence.monthly_returns.points
  .map((point) => ({ ...point, return_pct: 0 }));
const partialDistribution = buildRuntimePublication(partialEvidenceSource, { now }).projection.overview.strategy_summary.sharpe_ratio_distribution;
assert(partialDistribution.computed_strategy_count === 29 && partialDistribution.unavailable_strategy_count === 31, "A zero-volatility strategy must have unavailable Sharpe ratio.");

const negativeSharpeSource = structuredClone(source);
negativeSharpeSource.strategies[0].approved_evidence.monthly_returns.points = negativeSharpeSource.strategies[0].approved_evidence.monthly_returns.points
  .map((point, index) => ({ ...point, return_pct: -1 - index % 2 }));
const negativeSharpeDistribution = buildRuntimePublication(negativeSharpeSource, { now }).projection.overview.strategy_summary.sharpe_ratio_distribution;
assert(negativeSharpeDistribution.buckets[0].key === "below_0" && negativeSharpeDistribution.buckets[0].count >= 1, "Negative Sharpe ratios must use the explicit below-zero bucket.");

const corruptedProjection = structuredClone(projection);
corruptedProjection.overview.strategy_summary.sharpe_ratio_distribution.buckets[1].count -= 1;
let corruptedBlocked = false;
try { validateWebsitePublication(corruptedProjection); }
catch { corruptedBlocked = true; }
assert(corruptedBlocked, "Schema validation must reject a histogram that does not reproduce the approved publication evidence.");

const missingContinuousHistogram = structuredClone(projection);
delete missingContinuousHistogram.overview.strategy_summary.sharpe_ratio_distribution.continuous_histogram;
let missingContinuousHistogramBlocked = false;
try { validateWebsitePublication(missingContinuousHistogram); }
catch { missingContinuousHistogramBlocked = true; }
assert(missingContinuousHistogramBlocked, "The current contract must reject a missing chart-ready Sharpe-ratio histogram.");

const corruptedContinuousHistogram = structuredClone(projection);
corruptedContinuousHistogram.overview.strategy_summary.sharpe_ratio_distribution.continuous_histogram.underflow.count += 1;
let corruptedContinuousHistogramBlocked = false;
try { validateWebsitePublication(corruptedContinuousHistogram); }
catch { corruptedContinuousHistogramBlocked = true; }
assert(corruptedContinuousHistogramBlocked, "Schema validation must reject chart underflow that does not reproduce the approved publication evidence.");

const corruptedEdgeProjection = structuredClone(projection);
corruptedEdgeProjection.strategies[0].card.edge_factor.value += 0.01;
corruptedEdgeProjection.strategies[0].detail.edge_factor.value += 0.01;
let corruptedEdgeBlocked = false;
try { validateWebsitePublication(corruptedEdgeProjection); }
catch { corruptedEdgeBlocked = true; }
assert(corruptedEdgeBlocked, "Schema validation must reject EdgeFactor that does not equal PF(3m) / PF(12m).");

const corruptedDrawdownProjection = structuredClone(projection);
const corruptedDrawdown = 1;
for (const metricsValue of [
  corruptedDrawdownProjection.strategies[0].card.evidence.metrics,
  corruptedDrawdownProjection.strategies[0].detail.evidence.metrics,
  corruptedDrawdownProjection.strategies[0].detail.evidence.metric_windows[0].metrics
]) {
  metricsValue.max_drawdown_pct = corruptedDrawdown;
  metricsValue.return_over_max_drawdown = metricsValue.total_return_pct / corruptedDrawdown;
}
let corruptedDrawdownBlocked = false;
try { validateWebsitePublication(corruptedDrawdownProjection); }
catch { corruptedDrawdownBlocked = true; }
assert(corruptedDrawdownBlocked, "Schema validation must reject v3 maximum drawdown that does not match the published curve.");

await verifyLargePublicationApi(projection, privateManifest);

console.log(JSON.stringify({
  ok: true,
  eligible_count: 60,
  public_count: projection.strategies.length,
  lifecycle_fixture_complete: true,
  missing_evidence_retained: true,
  automatic_metadata_projection: true,
  missing_canonical_input_blocks: true,
  correlation_eligible_count: projection.correlations.strategies.length,
  correlation_pair_count: projection.correlations.cells.length,
  cursor_pagination_reconciled: true,
  correlation_response_capped: true,
  sharpe_ratio_per_record: true,
  sharpe_ratio_empty_and_partial_data_verified: true,
  edge_factor_operator_flow_verified: true,
  research_footprint_keys: projection.overview.research_footprint.map((item) => item.key),
  private_identifiers_removed: true
}, null, 2));

function publicationSource() {
  const lifecycle = ["active", "under_review", "standby", "watchlist", "retired"];
  const strategies = Array.from({ length: 60 }, (_, index) => strategyRow(index, lifecycle[index % lifecycle.length], index < 30));
  strategies.push(
    excludedRow("candidate-private", "candidate"),
    excludedRow("rejected-private", "rejected"),
    { ...excludedRow("deleted-private", "active"), deleted_at: "2026-07-01T00:00:00.000Z" },
    { ...excludedRow("wrapper-private", "active"), is_wrapper: true },
    { ...excludedRow("portfolio-family-private", "active"), strategy_family: "portfolio_ea" }
  );
  return {
    source_version: "fixture-publication-source-v1",
    captured_at: now.toISOString(),
    strategies,
    products: [portfolioProduct()],
    research_footprint: footprintMetrics(),
    footprint_provenance: footprintMetrics().map((item, index) => ({
      key: item.key,
      source_version: "fixture-footprint-v1",
      query_sha256: String(index + 1).repeat(64),
      raw_value: [2268, 20457, 1249502, 105][index],
      public_value: item.value,
      precision: item.precision,
      exclusive_cutoff: "2026-07-14T00:00:00.000Z",
      through: item.through,
      calculated_at: now.toISOString()
    }))
  };
}

function portfolioProduct() {
  const unavailableEvidence = {
    availability: "not_published", evidence_id: null, mode: null, freshness: null, label: null, period: null, as_of: null, delay_minutes: null,
    metrics: { total_return_pct: null, annualized_return_pct: null, max_drawdown_pct: null, profit_factor: null, trade_count: null, sharpe_ratio: null, win_rate_pct: null, positive_months_pct: null, return_over_max_drawdown: null }, methodology_id: null, disclosure: null
  };
  const unavailableCurve = { availability: "not_published", basis: "normalized_index", unit: "index_points", base_value: 100, sampling: { source_point_count: 0, returned_point_count: 0, downsampled: false, method: "none" }, points: [] };
  const construction = { kind: "portfolio_system", label: "Portfolio system", total_strategy_count: 10, public_strategy_count: 0, public_strategies: [], family_distribution: [], market_distribution: [] };
  const base = {
    slug: "monitored-portfolio-system", name: "Monitored portfolio system", category: "darwinex_portfolio", category_label: "Darwinex portfolio",
    provider: { key: "darwinex", label: "Darwinex" }, public_summary: "A monitored MetaMind multi-strategy portfolio system.",
    markets: [{ key: "foreign-exchange", label: "Foreign exchange", instruments: ["EURUSD"] }], availability: { key: "monitoring", label: "Monitoring", as_of: "2026-07-14" },
    destination: null, media: null, construction, featured: false, display_order: 10000, updated_at: "2026-07-14T00:00:00.000Z"
  };
  return {
    card: { ...structuredClone(base), evidence: unavailableEvidence, curve: unavailableCurve },
    detail: { ...structuredClone(base), evidence: [], primary_evidence_id: null, public_notes: [], correlation: null },
    component_strategy_ids: Array.from({ length: 10 }, (_, index) => `internal-strategy-${index + 1}`)
  };
}

function strategyRow(index, status, withEvidence) {
  const slug = `approved-strategy-${String(index + 1).padStart(3, "0")}`;
  return {
    strategy_id: `internal-strategy-${index + 1}`,
    public_slug: slug,
    canonical_name: `Approved strategy ${index + 1}`,
    current_status: status,
    strategy_family: "momentum",
    symbol: "EURUSD",
    timeframe: "M15",
    deleted_at: null,
    updated_at: "2026-07-14T00:00:00.000Z",
    is_wrapper: false,
    public_metadata: index === 0
      ? { family: { key: "mean-reversion", label: "Mean Reversion" } }
      : null,
    approved_evidence: withEvidence ? evidence(index) : null,
    approved_methodology: withEvidence ? methodology() : null,
    monthly_return_methodology_id: withEvidence ? "methodology_tiro_monthly_snapshot_v3" : null,
    edge_factor: edgeFactorFixture(index),
    exceptional_suppression: null
  };
}

function edgeFactorFixture(index) {
  if (index >= 45) {
    return {
      recent_window_months: 3,
      long_term_window_months: 12,
      recent_profit_factor: 1.1,
      long_term_profit_factor: null,
      value: null,
      status: "unavailable",
      updated_at: "2026-07-14T00:00:00.000Z"
    };
  }
  const recent = 1.1 + index / 100;
  const longTerm = 1.2;
  return {
    recent_window_months: 3,
    long_term_window_months: 12,
    recent_profit_factor: recent,
    long_term_profit_factor: longTerm,
    value: Number((recent / longTerm).toFixed(6)),
    status: "available",
    updated_at: "2026-07-14T00:00:00.000Z"
  };
}

function excludedRow(id, status) {
  return {
    strategy_id: id,
    public_slug: id.replace(/-private$/, "-public"),
    canonical_name: "Excluded fixture strategy",
    current_status: status,
    strategy_family: "systematic",
    symbol: "EURUSD",
    timeframe: "M15",
    deleted_at: null,
    updated_at: "2026-07-14T00:00:00.000Z",
    is_wrapper: false,
    public_metadata: null,
    approved_evidence: null,
    approved_methodology: null,
    monthly_return_methodology_id: null,
    exceptional_suppression: null
  };
}

function evidence(index) {
  const curve = [
    { date: "2024-01-01", value: 100, drawdown_pct: 0 },
    { date: "2025-12-31", value: 120, drawdown_pct: 0 }
  ];
  const elapsedDays = (Date.parse("2025-12-31T00:00:00Z") - Date.parse("2024-01-01T00:00:00Z")) / 86_400_000;
  const monthlyPoints = Array.from({ length: 24 }, (_, monthIndex) => {
    const date = new Date(Date.UTC(2024, monthIndex, 1));
    return {
      month: `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, "0")}`,
      return_pct: Number((Math.sin((monthIndex + 1) * (index + 2)) * 2 + ((monthIndex + index) % 3) - 0.5).toFixed(6))
    };
  });
  const positiveMonths = 100 * monthlyPoints.filter((point) => point.return_pct > 0).length / monthlyPoints.length;
  const metrics = {
    total_return_pct: 20,
    annualized_return_pct: 100 * (1.2 ** (365.2425 / elapsedDays) - 1),
    max_drawdown_pct: 0,
    profit_factor: 1.2,
    trade_count: 100,
    robust_factor: 2,
    win_rate_pct: 55,
    positive_months_pct: positiveMonths,
    return_over_max_drawdown: null
  };
  return {
    availability: "available",
    evidence_id: `evidence-public-${String(index + 1).padStart(3, "0")}`,
    mode: "backtest",
    freshness: "snapshot",
    label: "Historical evaluation",
    period: { start: "2024-01-01", end: "2025-12-31" },
    as_of: "2026-01-01T00:00:00.000Z",
    observed_through: "2025-12-31T00:00:00.000Z",
    calculated_at: "2026-01-02T00:00:00.000Z",
    stale_after: "2027-01-01T00:00:00.000Z",
    delay_minutes: null,
    scope: "strategy",
    source: { provider: "tiro", label: "Tiro historical evaluation" },
    benchmark: null,
    performance_basis: { return_basis: "net", fees: "unknown", costs: "unknown", reinvestment: "included", currency: null, leverage_note: null },
    metrics,
    metric_windows: [{ key: "full", label: "Full evaluation period", period: { start: "2024-01-01", end: "2025-12-31" }, metrics: structuredClone(metrics) }],
    curve: { availability: "available", basis: "normalized_index", unit: "index_points", base_value: 100, sampling: { source_point_count: 2, returned_point_count: 2, downsampled: false, method: "none" }, points: curve },
    monthly_returns: { availability: "available", unit: "percent", method: "monthly_net_return", points: monthlyPoints },
    methodology_id: "methodology_tiro_monthly_snapshot_v3",
    methodology_summary: "Approved historical evaluation using a canonical public monthly-return method.",
    assumptions: ["The normalized curve begins at 100 and excludes account-scale values."],
    disclosure: "Historical evaluation is not live performance and does not predict future results."
  };
}

function methodology() {
  return {
    id: "methodology_tiro_monthly_snapshot_v3",
    label: "Historical evaluation",
    evidence_mode: "backtest",
    summary: "Approved historical evaluation using the canonical public monthly-return method.",
    return_basis: "net",
    fees: "unknown",
    costs: "unknown",
    reinvestment: "included",
    data_frequency: "monthly",
    curve_basis: "normalized_index",
    assumptions: ["Monthly values use the approved canonical public calculation."],
    limitations: ["Historical evaluation does not predict future performance."],
    disclosure: "Historical evaluation is provided for context and is not investment advice.",
    effective_from: "2024-01-01"
  };
}

function footprintMetrics() {
  return [
    { key: "strategies_evaluated", label: "Strategies tested", value: 2268, unit: "strategies", precision: "exact", through: "2026-07-13", window: "cumulative", definition: "Distinct individual strategies with at least one completed historical evaluation." },
    { key: "completed_backtest_runs", label: "Completed evaluation runs", value: 20500, unit: "runs", precision: "nearest_100", through: "2026-07-13", window: "cumulative", definition: "Completed historical evaluation runs recorded by MetaMind." },
    { key: "test_months_analyzed", label: "Test-months analyzed", value: 1250000, unit: "months", precision: "nearest_1000", through: "2026-07-13", window: "cumulative", definition: "Calendar-month spans summed across completed evaluation runs." },
    { key: "correlation_pairs_analyzed", label: "Correlation pairs analyzed", value: 100, unit: "pairs", precision: "nearest_100", through: "2026-07-13", window: "cumulative", definition: "Completed unordered strategy-pair correlation calculations meeting the source minimum-data rule." }
  ];
}

async function verifyLargePublicationApi(draft, manifest) {
  const root = mkdtempSync(join(tmpdir(), "tiro-website-large-publication-"));
  const { server } = createWebsiteApiServer({
    bindHost: "127.0.0.1",
    port: 0,
    publicationRoot: root,
    rateLimits: { minute: 1000, burst: 1000 },
    now: () => now.getTime() + 60 * 60_000
  });
  try {
    let missingManifestBlocked = false;
    try { activatePublication({ root, snapshot: draft, approvedBy: "website-publication-contract-test" }); }
    catch { missingManifestBlocked = true; }
    assert(missingManifestBlocked, "A revised publication must not activate without its checksum-matched private provenance manifest.");
    activatePublication({ root, snapshot: draft, privateManifest: manifest, approvedBy: "website-publication-contract-test" });
    await new Promise((resolve, reject) => {
      server.once("error", reject);
      server.listen(0, "127.0.0.1", resolve);
    });
    const base = `http://127.0.0.1:${server.address().port}`;
    const overview = await fetchJson(`${base}/api/website/v2/overview`);
    assert(overview.payload.meta.contract_version === "2.0", "The API envelope must report the active snapshot's contract version.");
    assert(overview.payload.data.strategy_summary.sharpe_ratio_distribution.total_strategy_count === 60, "The API must serve the publication-frozen Sharpe-ratio aggregate unchanged.");
    assert((await fetchJson(`${base}/api/website/v1/overview`)).response.status === 404, "A contract 2.0 snapshot must not be served through the legacy v1 route.");
    let cursor = null;
    const slugs = [];
    let totalCount = null;
    do {
      const url = new URL(`${base}/api/website/v2/strategies`);
      url.searchParams.set("limit", "50");
      if (cursor) url.searchParams.set("cursor", cursor);
      const page = await fetchJson(url);
      assert(page.response.status === 200, "Every unfiltered cursor page must be readable.");
      totalCount ??= page.payload.data.page.total_count;
      assert(page.payload.data.page.total_count === totalCount, "All cursor pages must retain one publication total.");
      assert(page.payload.data.items.every((item) => item.edge_factor && ["available", "unavailable"].includes(item.edge_factor.status)), "Every strategy page must expose the typed EdgeFactor state.");
      slugs.push(...page.payload.data.items.map((item) => item.slug));
      cursor = page.payload.data.page.next_cursor;
      assert(Boolean(cursor) === page.payload.data.page.has_more, "has_more and next_cursor must agree.");
    } while (cursor);
    assert(totalCount === 60 && slugs.length === 60 && new Set(slugs).size === 60, "Unfiltered cursor pages must cover all 60 strategies without duplicates or skips.");
    assert(overview.payload.data.strategy_summary.published_count === totalCount, "Overview, page total, and fully paginated count must agree.");

    const correlations = await fetchJson(`${base}/api/website/v2/strategy-correlations`);
    assert(correlations.response.status === 200, "The default correlation subset must be readable.");
    assert(correlations.payload.data.strategies.length === 25 && correlations.payload.data.summary.strategy_count === 25, "The response matrix must stay capped at 25 strategies.");
    assert(correlations.payload.data.disclosure.includes("first 25 of 30"), "A truncated matrix must disclose the deterministic subset and total eligibility.");
    assert(correlations.payload.data.strategies.map((item) => item.slug).join("|") === draft.correlations.strategies.slice(0, 25).map((item) => item.slug).join("|"), "The default 25-strategy subset must be deterministic.");

    for (const excluded of ["candidate-private", "rejected-private", "deleted-private", "wrapper-private"]) {
      const response = await fetchJson(`${base}/api/website/v2/strategies/${excluded}`);
      assert(response.response.status === 404 && response.payload.code === "not_found" && !response.payload.detail.includes(excluded), "Excluded details must return one non-revealing 404 shape.");
    }
  } finally {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
    rmSync(root, { recursive: true, force: true });
  }
}

async function fetchJson(url) {
  const response = await fetch(url);
  return { response, payload: JSON.parse(await response.text()) };
}

function assert(condition, message) { if (!condition) throw new Error(message); }
