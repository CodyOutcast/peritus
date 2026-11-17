import { createHash } from "node:crypto";
import { z } from "zod";
import { ROBUST_FACTOR_DEFINITION, ROBUST_FACTOR_FORMULA } from "../performance_metrics.mjs";
import {
  calculateAnnualizedSharpe,
  completeCalendarMonthlyReturns,
  monthlyReturnsWithinPeriod,
  SHARPE_METHODOLOGY_ID,
  SHARPE_RATIO_DEFINITION,
  SHARPE_RATIO_FORMULA,
  SHARPE_RATIO_MINIMUM_MONTHS,
  SHARPE_RATIO_PERIODS_PER_YEAR,
  SHARPE_RATIO_RISK_FREE_RATE_ANNUAL_PCT
} from "./sharpe_ratio.mjs";

export const CONTRACT_VERSION = "2.0";
export const PUBLIC_BASE_PATH = "/api/website/v2";
export const LEGACY_PUBLIC_BASE_PATH = "/api/website/v1";
const CANONICAL_ROBUST_FACTOR_CONTRACTS = new Set(["1.3", "1.4", "1.5"]);
const ROBUST_FACTOR_CHART_CONTRACTS = new Set(["1.4", "1.5"]);
const PUBLIC_STRATEGY_NAME = /^([A-HJ-NP-Z2-9]{7})_[A-Z0-9]+_[A-Z0-9]+$/;

const slug = z.string().regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/).min(3).max(80);
const publicId = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9_-]{2,119}$/);
const publicationId = z.string().regex(/^pub_[a-zA-Z0-9_-]{8,80}$/);
const date = z.string().regex(/^\d{4}-\d{2}-\d{2}$/).refine(isValidDate, "Invalid date.");
const timestamp = z.string().datetime({ offset: true }).refine((value) => value.endsWith("Z"), "Timestamp must use UTC Z notation.");
const finite = z.number().finite();
const nullableFinite = finite.nullable();
const nonNegativeInt = z.number().int().min(0);
const shortText = z.string().min(1).max(300).refine(isSafeText, "Public text contains unsafe content.");
const name = z.string().min(1).max(120).refine(isSafeText, "Public name contains unsafe content.");
const summary = z.string().min(20).max(500).refine(isSafeText, "Public summary contains unsafe content.");

const taxonomy = z.object({ key: z.string().min(1).max(80), label: shortText }).strict();
const distribution = taxonomy.extend({
  count: z.number().int().positive(),
  share_pct: finite.min(0).max(100).refine((value) => hasAtMostDecimals(value, 1), "share_pct must use at most one decimal place.")
}).strict();
const market = taxonomy.extend({ instruments: z.array(shortText).max(100) }).strict();
const publicStage = z.object({
  key: z.enum(["validated", "used_in_product", "monitored", "archived"]),
  label: shortText,
  as_of: date
}).strict();
const period = z.object({ start: date, end: date }).strict();

const metrics = z.object({
  total_return_pct: nullableFinite,
  annualized_return_pct: nullableFinite,
  max_drawdown_pct: nullableFinite.refine((value) => value === null || value >= 0),
  profit_factor: nullableFinite.refine((value) => value === null || value >= 0),
  trade_count: z.number().int().min(0).nullable(),
  // Optional only so contract 1.0-1.2 publications remain valid rollback targets.
  robust_factor: nullableFinite.optional(),
  // Optional at shape level so pre-2.0 publications remain valid rollback targets.
  sharpe_ratio: nullableFinite.optional(),
  win_rate_pct: nullableFinite.refine(percentOrNull),
  positive_months_pct: nullableFinite.refine(percentOrNull),
  return_over_max_drawdown: nullableFinite
}).strict();

const curve = z.object({
  availability: z.enum(["available", "not_published", "insufficient_data"]),
  basis: z.literal("normalized_index"),
  unit: z.literal("index_points"),
  base_value: z.literal(100),
  sampling: z.object({
    source_point_count: nonNegativeInt,
    returned_point_count: nonNegativeInt,
    downsampled: z.boolean(),
    method: z.enum(["none", "lttb"])
  }).strict(),
  points: z.array(z.object({
    date,
    value: finite,
    drawdown_pct: finite.min(0)
  }).strict()).max(2000)
}).strict().superRefine(validateCurve);

const monthlyReturns = z.object({
  availability: z.enum(["available", "not_published", "insufficient_data"]),
  unit: z.literal("percent"),
  method: z.literal("monthly_net_return"),
  points: z.array(z.object({
    month: z.string().regex(/^\d{4}-(0[1-9]|1[0-2])$/),
    return_pct: finite
  }).strict()).max(1200)
}).strict().superRefine((value, ctx) => {
  validateOrderedUnique(value.points, "month", ctx);
  if (value.availability === "available" && !value.points.length) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Available monthly returns require points." });
  if (value.availability !== "available" && value.points.length) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Unavailable monthly returns cannot contain points." });
});

const evidenceMode = z.enum(["backtest", "simulated", "paper", "live"]);
const evidenceFreshness = z.enum(["snapshot", "delayed", "current", "stale"]);
const evidenceSummary = z.object({
  availability: z.enum(["available", "not_published", "insufficient_data", "stale"]),
  evidence_id: publicId.nullable(),
  mode: evidenceMode.nullable(),
  freshness: evidenceFreshness.nullable(),
  label: shortText.nullable(),
  period: period.nullable(),
  as_of: timestamp.nullable(),
  delay_minutes: nonNegativeInt.nullable(),
  metrics,
  methodology_id: publicId.nullable(),
  disclosure: shortText.nullable()
}).strict().superRefine((value, ctx) => {
  const published = value.availability === "available" || value.availability === "stale";
  for (const key of ["evidence_id", "mode", "freshness", "label", "period", "as_of", "methodology_id", "disclosure"]) {
    if (published && value[key] === null) ctx.addIssue({ code: z.ZodIssueCode.custom, message: `${key} is required for published evidence.` });
    if (!published && value[key] !== null) ctx.addIssue({ code: z.ZodIssueCode.custom, message: `${key} must be null when evidence is not published.` });
  }
  if (!published && Object.values(value.metrics).some((metric) => metric !== null)) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Unavailable evidence metrics must be null." });
  if ((value.availability === "stale") !== (value.freshness === "stale")) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Evidence availability and freshness stale states must agree." });
});

const evidence = z.object({
  availability: z.enum(["available", "stale"]),
  evidence_id: publicId,
  mode: evidenceMode,
  freshness: evidenceFreshness,
  label: shortText,
  period,
  as_of: timestamp,
  observed_through: timestamp,
  calculated_at: timestamp,
  stale_after: timestamp,
  delay_minutes: nonNegativeInt.nullable(),
  scope: z.enum(["strategy", "product_track_record", "underlying_strategy"]),
  source: z.object({
    provider: z.enum(["tiro", "metasignals_pro", "darwinex", "other_approved"]),
    label: shortText
  }).strict(),
  benchmark: taxonomy.nullable(),
  performance_basis: z.object({
    return_basis: z.enum(["gross", "net", "unknown"]),
    fees: z.enum(["included", "excluded", "not_applicable", "unknown"]),
    costs: z.enum(["included", "excluded", "not_applicable", "unknown"]),
    reinvestment: z.enum(["included", "excluded", "unknown"]),
    currency: z.string().regex(/^[A-Z]{3}$/).nullable(),
    leverage_note: shortText.nullable()
  }).strict(),
  metrics,
  metric_windows: z.array(z.object({
    key: z.enum(["full", "recent_12m"]),
    label: shortText,
    period,
    metrics
  }).strict()).max(2),
  curve,
  monthly_returns: monthlyReturns,
  methodology_id: publicId,
  methodology_summary: shortText,
  assumptions: z.array(shortText).max(30),
  disclosure: shortText
}).strict().superRefine(validateEvidence);

const relatedProduct = z.object({
  slug,
  name,
  category: z.enum(["expert_advisor", "darwinex_portfolio"])
}).strict();
const correlationSummary = z.object({
  available: z.boolean(),
  peer_count: nonNegativeInt,
  average_abs_correlation: nullableFinite.refine(unitIntervalOrNull),
  max_abs_correlation: nullableFinite.refine(unitIntervalOrNull),
  data_through: date.nullable()
}).strict();
const edgeFactor = z.object({
  recent_window_months: z.literal(3),
  long_term_window_months: z.literal(12),
  recent_profit_factor: nullableFinite.refine((value) => value === null || value >= 0),
  long_term_profit_factor: nullableFinite.refine((value) => value === null || value >= 0),
  value: nullableFinite.refine((value) => value === null || value >= 0),
  status: z.enum(["available", "unavailable"]),
  updated_at: timestamp.nullable()
}).strict().superRefine((value, ctx) => {
  const computable = value.recent_profit_factor !== null && value.long_term_profit_factor !== null && value.long_term_profit_factor > 0;
  if (!computable) {
    if (value.status !== "unavailable" || value.value !== null) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Unavailable EdgeFactor inputs require unavailable status and null value." });
    return;
  }
  const expected = roundForValidation(value.recent_profit_factor / value.long_term_profit_factor, 6);
  if (value.status !== "available" || value.value === null || !sameNumber(value.value, expected) || !hasAtMostDecimals(value.value, 6)) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Available EdgeFactor must equal PF(3m) / PF(12m) rounded to six decimals." });
  }
  if (!value.updated_at) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Available EdgeFactor requires its weekly snapshot timestamp." });
});
const strategyBase = z.object({
  slug,
  name,
  // Transitional read support for pre-contract snapshots. New manifest-backed
  // publications are rejected below if this legacy field is present.
  public_summary: summary.optional(),
  kind: z.literal("individual_strategy"),
  family: taxonomy,
  markets: z.array(market).min(1).max(20),
  horizon: taxonomy,
  public_stage: publicStage,
  related_products: z.array(relatedProduct).max(100),
  featured: z.boolean(),
  display_order: z.number().int().min(0).max(100000),
  updated_at: timestamp,
  // Optional only so contract 1.0 and 1.1 snapshots remain valid rollback targets.
  edge_factor: edgeFactor.optional(),
  correlation_summary: correlationSummary
});
const strategyCard = strategyBase.extend({ evidence: evidenceSummary, curve }).strict();
const correlationPeer = z.object({
  strategy_slug: slug,
  strategy_name: name,
  correlation: finite.min(-1).max(1).refine((value) => hasAtMostDecimals(value, 4), "Correlation must use at most four decimal places."),
  common_month_count: z.number().int().min(12),
  overlap_start: date,
  overlap_end: date,
  computed_at: timestamp
}).strict();
const strategyDetail = strategyBase.extend({
  evidence: evidence.nullable(),
  public_notes: z.array(shortText).max(30),
  methodology: z.object({ id: publicId, label: shortText, summary: shortText }).strict().nullable(),
  correlation_peers: z.array(correlationPeer)
}).strict();
const strategyEntry = z.object({ card: strategyCard, detail: strategyDetail }).strict();

const availability = z.object({
  key: z.enum(["available", "monitoring", "closed", "coming_soon"]),
  label: shortText,
  as_of: date
}).strict();
const publicStrategyRef = z.object({ slug, name, family: taxonomy }).strict();
const construction = z.object({
  kind: z.enum(["single_strategy", "multi_strategy", "portfolio_system"]),
  label: shortText,
  total_strategy_count: nonNegativeInt,
  public_strategy_count: nonNegativeInt,
  public_strategies: z.array(publicStrategyRef).max(100),
  family_distribution: z.array(distribution).max(100),
  market_distribution: z.array(distribution).max(100)
}).strict().superRefine((value, ctx) => {
  if (value.public_strategy_count !== value.public_strategies.length) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, message: "public_strategy_count must match public_strategies length." });
  }
  if (value.public_strategy_count > value.total_strategy_count) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, message: "public_strategy_count exceeds total_strategy_count." });
  }
});
const destination = z.object({
  href: z.string().url(),
  label: shortText,
  provider: z.enum(["metasignals_pro", "darwinex"]),
  external: z.literal(true)
}).strict();
const media = z.object({
  url: z.string().url(),
  alt: shortText,
  width: z.number().int().positive(),
  height: z.number().int().positive(),
  dominant_color: z.enum(["blue", "orange", "neutral"])
}).strict().nullable();
const productBase = z.object({
  slug,
  name,
  category: z.enum(["expert_advisor", "darwinex_portfolio"]),
  category_label: shortText,
  provider: taxonomy,
  public_summary: summary,
  markets: z.array(market).min(1).max(20),
  availability,
  destination: destination.nullable(),
  media,
  construction,
  featured: z.boolean(),
  display_order: z.number().int().min(0).max(100000),
  updated_at: timestamp
});
const productCard = productBase.extend({ evidence: evidenceSummary, curve }).strict();
const productCorrelation = z.object({
  scope: z.enum(["public_components", "aggregate_complete_portfolio"]),
  total_strategy_count: nonNegativeInt,
  public_strategy_count: nonNegativeInt,
  expected_pair_count: nonNegativeInt,
  available_pair_count: nonNegativeInt,
  coverage_pct: finite.min(0).max(100),
  average_correlation: finite.min(-1).max(1).nullable(),
  average_abs_correlation: nullableFinite.refine(unitIntervalOrNull),
  maximum_abs_correlation: nullableFinite.refine(unitIntervalOrNull),
  data_through: date,
  matrix_endpoint: z.string().regex(/^\/api\/website\/v[12]\/strategy-correlations\?product=[a-z0-9-]+$/).nullable(),
  disclosure: shortText
}).strict();
const productDetail = productBase.extend({
  evidence: z.array(evidence).max(20),
  primary_evidence_id: publicId.nullable(),
  public_notes: z.array(shortText).max(30),
  correlation: productCorrelation.nullable()
}).strict().superRefine((value, ctx) => {
  if (value.primary_evidence_id && !value.evidence.some((item) => item.evidence_id === value.primary_evidence_id)) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, message: "primary_evidence_id does not resolve." });
  }
});
const productEntry = z.object({ card: productCard, detail: productDetail }).strict();

const researchFootprint = z.object({
  key: z.enum(["strategies_evaluated", "completed_backtest_runs", "reports_parsed", "review_ready_strategies", "correlation_pairs_analyzed", "portfolio_systems_built", "instruments_covered", "test_months_analyzed"]),
  label: shortText,
  value: nonNegativeInt,
  unit: z.enum(["strategies", "runs", "reports", "pairs", "systems", "instruments", "months"]),
  precision: z.enum(["exact", "nearest_10", "nearest_100", "nearest_1000"]),
  through: date,
  window: z.literal("cumulative"),
  definition: shortText
}).strict();
const robustFactorBucket = z.object({
  key: z.enum(["below_0", "0_to_10", "10_to_20", "20_to_30", "30_to_40", "40_to_50", "50_plus"]),
  label: z.union([z.enum(["0–<10", "10–<20", "20–<30", "30–<40", "40–<50", "50+"]), shortText]),
  lower_bound_inclusive: finite.nullable(),
  upper_bound_exclusive: finite.nullable(),
  count: nonNegativeInt,
  share_pct: finite.min(0).max(100).refine((value) => hasAtMostDecimals(value, 1), "share_pct must use at most one decimal place.")
}).strict();
const robustFactorChartBin = z.object({
  key: z.enum(["5_to_10", "10_to_15", "15_to_20", "20_to_25", "25_to_30"]),
  label: shortText,
  plot_value: finite,
  lower_bound_inclusive: finite,
  upper_bound_exclusive: finite,
  count: nonNegativeInt,
  share_pct: finite.min(0).max(100).refine((value) => hasAtMostDecimals(value, 1), "share_pct must use at most one decimal place.")
}).strict();
const robustFactorContinuousHistogram = z.object({
  scale: z.object({ min: finite, max: finite, tick_interval: finite }).strict(),
  bin_width: finite,
  share_denominator: z.literal("computed_strategies"),
  bins: z.array(robustFactorChartBin).length(5),
  underflow: z.object({
    key: z.literal("below_5"), upper_bound_exclusive: finite, count: nonNegativeInt,
    share_pct: finite.min(0).max(100).refine((value) => hasAtMostDecimals(value, 1), "share_pct must use at most one decimal place.")
  }).strict(),
  overflow: z.object({
    key: z.literal("30_plus"), lower_bound_inclusive: finite, count: nonNegativeInt,
    share_pct: finite.min(0).max(100).refine((value) => hasAtMostDecimals(value, 1), "share_pct must use at most one decimal place.")
  }).strict()
}).strict();
const robustFactorDistribution = z.object({
  label: z.literal("Robust factor"),
  formula: z.enum(["sqrt_trade_count_x_profit_factor", ROBUST_FACTOR_FORMULA]),
  definition: z.enum(["RF = √(total trades) × profit factor.", ROBUST_FACTOR_DEFINITION]),
  population: z.literal("published_strategies"),
  total_strategy_count: nonNegativeInt,
  computed_strategy_count: nonNegativeInt,
  unavailable_strategy_count: nonNegativeInt,
  buckets: z.array(robustFactorBucket).min(6).max(7),
  // Optional at the shape level so contract 1.0-1.3 snapshots remain valid rollback targets.
  continuous_histogram: robustFactorContinuousHistogram.optional()
}).strict();
const sharpeRatioBucket = z.object({
  key: z.enum(["below_0", "0_to_0_5", "0_5_to_1", "1_to_1_5", "1_5_to_2", "2_to_3", "3_plus"]),
  label: shortText,
  lower_bound_inclusive: finite.nullable(),
  upper_bound_exclusive: finite.nullable(),
  count: nonNegativeInt,
  share_pct: finite.min(0).max(100).refine((value) => hasAtMostDecimals(value, 1), "share_pct must use at most one decimal place.")
}).strict();
const sharpeRatioChartBin = z.object({
  key: z.string().regex(/^(?:minus_)?\d+(?:_\d+)?_to_(?:minus_)?\d+(?:_\d+)?$/),
  label: shortText,
  plot_value: finite,
  lower_bound_inclusive: finite,
  upper_bound_exclusive: finite,
  count: nonNegativeInt,
  share_pct: finite.min(0).max(100).refine((value) => hasAtMostDecimals(value, 1), "share_pct must use at most one decimal place.")
}).strict();
const sharpeRatioDistribution = z.object({
  label: z.literal("Annualized Sharpe ratio"),
  formula: z.literal(SHARPE_RATIO_FORMULA),
  definition: z.literal(SHARPE_RATIO_DEFINITION),
  return_frequency: z.literal("monthly"),
  annualization_factor: z.literal(SHARPE_RATIO_PERIODS_PER_YEAR),
  risk_free_rate_annual_pct: z.literal(SHARPE_RATIO_RISK_FREE_RATE_ANNUAL_PCT),
  minimum_month_count: z.literal(SHARPE_RATIO_MINIMUM_MONTHS),
  population: z.literal("published_strategies"),
  total_strategy_count: nonNegativeInt,
  computed_strategy_count: nonNegativeInt,
  unavailable_strategy_count: nonNegativeInt,
  buckets: z.array(sharpeRatioBucket).length(7),
  continuous_histogram: z.object({
    scale: z.object({ min: z.literal(-1), max: z.literal(3), tick_interval: z.literal(0.5) }).strict(),
    bin_width: z.literal(0.5),
    share_denominator: z.literal("computed_strategies"),
    bins: z.array(sharpeRatioChartBin).length(8),
    underflow: z.object({
      key: z.literal("below_minus_1"), upper_bound_exclusive: z.literal(-1), count: nonNegativeInt,
      share_pct: finite.min(0).max(100).refine((value) => hasAtMostDecimals(value, 1), "share_pct must use at most one decimal place.")
    }).strict(),
    overflow: z.object({
      key: z.literal("3_plus"), lower_bound_inclusive: z.literal(3), count: nonNegativeInt,
      share_pct: finite.min(0).max(100).refine((value) => hasAtMostDecimals(value, 1), "share_pct must use at most one decimal place.")
    }).strict()
  }).strict()
}).strict();
const overview = z.object({
  strategy_summary: z.object({
    published_count: nonNegativeInt,
    used_in_product_count: nonNegativeInt,
    with_approved_evidence_count: nonNegativeInt,
    with_monthly_returns_count: nonNegativeInt,
    stages: z.array(distribution), families: z.array(distribution), markets: z.array(distribution),
    horizons: z.array(distribution), evidence_modes: z.array(distribution),
    // Optional only so contract 1.0 snapshots remain valid rollback targets.
    robust_factor_distribution: robustFactorDistribution.optional(),
    // Optional only so pre-2.0 snapshots remain valid rollback targets.
    sharpe_ratio_distribution: sharpeRatioDistribution.optional()
  }).strict(),
  product_summary: z.object({
    published_count: nonNegativeInt,
    categories: z.array(distribution), providers: z.array(distribution),
    construction_kinds: z.array(distribution), markets: z.array(distribution),
    with_track_record_count: nonNegativeInt
  }).strict(),
  correlation_summary: z.object({
    eligible_strategy_count: nonNegativeInt,
    expected_pair_count: nonNegativeInt,
    available_pair_count: nonNegativeInt,
    coverage_pct: finite.min(0).max(100),
    average_abs_correlation: nullableFinite.refine(unitIntervalOrNull),
    data_through: date.nullable()
  }).strict(),
  evidence_summary: z.object({
    earliest_period_start: date.nullable(),
    latest_period_end: date.nullable(),
    latest_as_of: timestamp.nullable(),
    published_curve_count: nonNegativeInt,
    published_monthly_series_count: nonNegativeInt
  }).strict(),
  research_footprint: z.array(researchFootprint),
  featured: z.object({ strategy_slugs: z.array(slug), product_slugs: z.array(slug) }).strict()
}).strict();

const correlationCell = z.object({
  row_slug: slug,
  column_slug: slug,
  correlation: finite.min(-1).max(1).refine((value) => hasAtMostDecimals(value, 4), "Correlation must use at most four decimal places."),
  common_month_count: z.number().int().min(12),
  overlap_start: date,
  overlap_end: date,
  computed_at: timestamp
}).strict();
const correlations = z.object({
  matrix_id: publicId,
  method: z.literal("pearson_monthly_return"),
  basis: z.literal("aligned_monthly_returns"),
  series_policy: z.literal("approved_review_snapshot"),
  minimum_common_months: z.literal(12),
  data_through: date,
  computed_at: timestamp,
  strategies: z.array(z.object({ slug, name, family: taxonomy, display_order: nonNegativeInt }).strict()),
  cells: z.array(correlationCell),
  summary: z.object({
    strategy_count: nonNegativeInt, expected_pair_count: nonNegativeInt, available_pair_count: nonNegativeInt,
    coverage_pct: finite.min(0).max(100), average_correlation: finite.min(-1).max(1).nullable(),
    average_abs_correlation: nullableFinite.refine(unitIntervalOrNull), median_abs_correlation: nullableFinite.refine(unitIntervalOrNull),
    minimum_correlation: finite.min(-1).max(1).nullable(), maximum_correlation: finite.min(-1).max(1).nullable()
  }).strict(),
  disclosure: shortText
}).strict();

const methodology = z.object({
  metric_definitions: z.array(z.object({
    key: z.enum(["total_return_pct", "annualized_return_pct", "max_drawdown_pct", "profit_factor", "trade_count", "robust_factor", "sharpe_ratio", "win_rate_pct", "positive_months_pct", "return_over_max_drawdown"]),
    label: shortText,
    unit: z.enum(["percent", "count", "ratio"]),
    direction: z.enum(["higher_is_not_always_better", "lower_is_not_always_better", "context_only"]),
    definition: shortText
  }).strict()),
  evidence_mode_definitions: z.array(z.object({ key: evidenceMode, label: shortText, definition: shortText }).strict()),
  correlation_definition: z.object({
    method: z.literal("pearson_monthly_return"), label: shortText, definition: shortText,
    minimum_common_months: z.literal(12), interpretation: shortText, limitation: shortText
  }).strict(),
  methodologies: z.array(z.object({
    id: publicId, label: shortText, evidence_mode: evidenceMode, summary: shortText,
    return_basis: z.enum(["gross", "net", "unknown"]),
    fees: z.enum(["included", "excluded", "not_applicable", "unknown"]),
    costs: z.enum(["included", "excluded", "not_applicable", "unknown"]),
    reinvestment: z.enum(["included", "excluded", "unknown"]),
    data_frequency: z.enum(["trade", "daily", "monthly", "provider_defined"]),
    curve_basis: z.literal("normalized_index"), assumptions: z.array(shortText), limitations: z.array(shortText),
    disclosure: shortText, effective_from: date
  }).strict())
}).strict();

const publication = z.object({
  publication_id: publicationId,
  contract_version: z.enum(["1.0", "1.1", "1.2", "1.3", "1.4", "1.5", CONTRACT_VERSION]),
  state: z.enum(["draft", "approved", "active", "superseded", "withdrawn"]),
  built_at: timestamp,
  approved_at: timestamp.nullable(),
  published_at: timestamp.nullable(),
  data_as_of: timestamp,
  stale_after: timestamp,
  content_sha256: z.string().regex(/^[a-f0-9]{64}$/).nullable(),
  approved_by: z.string().min(1).max(120).nullable(),
  status_before_stale: z.enum(["current", "delayed"]).default("current"),
  monthly_return_methodology_id: publicId.nullable().default(null),
  private_manifest_sha256: z.string().regex(/^[a-f0-9]{64}$/).nullable().default(null)
}).strict();

export const websitePublicationSchema = z.object({
  publication,
  overview,
  strategies: z.array(strategyEntry),
  products: z.array(productEntry),
  correlations,
  methodology
}).strict();

export function validateWebsitePublication(input, options = {}) {
  const snapshot = websitePublicationSchema.parse(input);
  const errors = [];
  const publicData = {
    overview: snapshot.overview,
    strategies: snapshot.strategies,
    products: snapshot.products,
    correlations: snapshot.correlations,
    methodology: snapshot.methodology
  };
  validateSnapshotRelations(snapshot, errors, options);
  scanForbiddenKeys(publicData, errors);
  scanForbiddenValues(publicData, errors);
  if (snapshot.publication.contract_version === CONTRACT_VERSION) scanRetiredPublicBrand(publicData, errors);
  if (errors.length) throw new PublicationValidationError(errors);
  return snapshot;
}

export function canonicalPublicContent(snapshot) {
  return JSON.stringify({
    overview: snapshot.overview,
    strategies: snapshot.strategies,
    products: snapshot.products,
    correlations: snapshot.correlations,
    methodology: snapshot.methodology
  });
}

export function publicContentSha256(snapshot) {
  return createHash("sha256").update(canonicalPublicContent(snapshot)).digest("hex");
}

export class PublicationValidationError extends Error {
  constructor(errors) {
    super(`Website publication validation failed with ${errors.length} error(s).`);
    this.name = "PublicationValidationError";
    this.errors = errors;
  }
}

function validateSnapshotRelations(snapshot, errors, options) {
  validatePublicationHeader(snapshot, errors);
  const strategyMap = uniqueEntries(snapshot.strategies, "strategy", errors);
  const productMap = uniqueEntries(snapshot.products, "product", errors);
  const methodologyIds = uniqueValues(snapshot.methodology.methodologies.map((item) => item.id), "methodology ID", errors);
  const featuredStrategies = new Set(snapshot.overview.featured.strategy_slugs);
  const featuredProducts = new Set(snapshot.overview.featured.product_slugs);

  for (const [strategySlug, entry] of strategyMap) {
    if (entry.detail.slug !== strategySlug) errors.push(`Strategy detail slug mismatch for ${strategySlug}.`);
    if (snapshot.publication.contract_version === CONTRACT_VERSION) {
      const identityMatch = entry.card.name.match(PUBLIC_STRATEGY_NAME);
      if (!identityMatch || strategySlug !== `s-${identityMatch[1].toLowerCase()}`) {
        errors.push(`Strategy ${strategySlug} must use the contract ${CONTRACT_VERSION} opaque public identity.`);
      }
    }
    validateMatchingFields(entry.card, entry.detail, ["slug", "name", "public_summary", "kind", "family", "markets", "horizon", "public_stage", "related_products", "featured", "display_order", "updated_at", "edge_factor", "correlation_summary"], `Strategy ${strategySlug}`, errors);
    if ((snapshot.publication.contract_version !== "1.0" || snapshot.publication.private_manifest_sha256)
        && (entry.card.public_summary !== undefined || entry.detail.public_summary !== undefined)) {
      errors.push(`Strategy ${strategySlug} contains the removed public_summary field.`);
    }
    if (["1.2", "1.3", "1.4", "1.5", CONTRACT_VERSION].includes(snapshot.publication.contract_version) && !entry.card.edge_factor) errors.push(`Strategy ${strategySlug} is missing the contract ${snapshot.publication.contract_version} EdgeFactor state.`);
    if (entry.card.featured !== featuredStrategies.has(strategySlug)) errors.push(`Featured strategy mismatch for ${strategySlug}.`);
    const mappedToProduct = entry.card.related_products.length > 0;
    if (mappedToProduct && entry.card.public_stage.key !== "used_in_product") errors.push(`Strategy ${strategySlug} must use the used_in_product public stage.`);
    if (!mappedToProduct && entry.card.public_stage.key === "used_in_product") errors.push(`Strategy ${strategySlug} has an unsupported used_in_product public stage.`);
    if (entry.card.public_stage.key === "validated" && !entry.detail.evidence) errors.push(`Strategy ${strategySlug} cannot claim validated without approved evidence.`);
    validateEvidenceReferences([entry.card.evidence, entry.detail.evidence].filter(Boolean), methodologyIds, errors);
    if (entry.card.curve.points.length > 500) errors.push(`Strategy card ${strategySlug} exceeds the 500-point curve limit.`);
    validateCardEvidence(entry.card.evidence, entry.card.curve, entry.detail.evidence, `Strategy ${strategySlug}`, errors);
    if (entry.detail.methodology) {
      if (!methodologyIds.has(entry.detail.methodology.id)) errors.push(`Strategy ${strategySlug} methodology does not resolve.`);
      if (!entry.detail.evidence || entry.detail.evidence.methodology_id !== entry.detail.methodology.id) errors.push(`Strategy ${strategySlug} methodology does not match its evidence.`);
    } else if (entry.detail.evidence) {
      errors.push(`Strategy ${strategySlug} with evidence requires a public methodology summary.`);
    }
    for (const product of entry.card.related_products) {
      const target = productMap.get(product.slug);
      if (!target) errors.push(`Strategy ${strategySlug} references missing product ${product.slug}.`);
      else {
        if (product.name !== target.card.name || product.category !== target.card.category) errors.push(`Strategy ${strategySlug} has stale public product metadata for ${product.slug}.`);
        if (!target.card.construction.public_strategies.some((item) => item.slug === strategySlug)) errors.push(`Strategy/product mapping is not reciprocal for ${strategySlug} and ${product.slug}.`);
      }
    }
  }

  for (const [productSlug, entry] of productMap) {
    if (entry.detail.slug !== productSlug) errors.push(`Product detail slug mismatch for ${productSlug}.`);
    validateMatchingFields(entry.card, entry.detail, ["slug", "name", "category", "category_label", "provider", "public_summary", "markets", "availability", "destination", "media", "construction", "featured", "display_order", "updated_at"], `Product ${productSlug}`, errors);
    if (entry.card.featured !== featuredProducts.has(productSlug)) errors.push(`Featured product mismatch for ${productSlug}.`);
    const expectedProvider = entry.card.category === "expert_advisor" ? "metasignals_pro" : "darwinex";
    if (entry.card.provider.key !== expectedProvider || (entry.card.destination && entry.card.destination.provider !== expectedProvider)) errors.push(`Product category/provider mismatch for ${productSlug}.`);
    if (entry.card.availability.key === "available" && !entry.card.destination) errors.push(`Available product ${productSlug} requires a public destination.`);
    if (entry.card.destination) validateDestination(entry.card.destination.href, options.destinationHosts, errors);
    if (entry.card.media) validateMedia(entry.card.media.url, options.mediaHosts, errors);
    validateEvidenceReferences([entry.card.evidence, ...entry.detail.evidence], methodologyIds, errors);
    if (entry.card.curve.points.length > 500) errors.push(`Product card ${productSlug} exceeds the 500-point curve limit.`);
    const primaryEvidence = entry.detail.primary_evidence_id
      ? entry.detail.evidence.find((record) => record.evidence_id === entry.detail.primary_evidence_id)
      : null;
    validateCardEvidence(entry.card.evidence, entry.card.curve, primaryEvidence, `Product ${productSlug}`, errors);
    validateProductConstruction(entry.card.construction, productSlug, errors);
    for (const strategy of entry.card.construction.public_strategies) {
      const target = strategyMap.get(strategy.slug);
      if (!target) errors.push(`Product ${productSlug} references missing strategy ${strategy.slug}.`);
      else {
        if (strategy.name !== target.card.name || JSON.stringify(strategy.family) !== JSON.stringify(target.card.family)) errors.push(`Product ${productSlug} has stale public strategy metadata for ${strategy.slug}.`);
        if (!target.card.related_products.some((item) => item.slug === productSlug)) errors.push(`Product/strategy mapping is not reciprocal for ${productSlug} and ${strategy.slug}.`);
      }
    }
    validateProductCorrelation(entry.detail.correlation, entry.card.construction, productSlug, snapshot.correlations, snapshot.publication.contract_version, errors);
  }

  for (const slugValue of featuredStrategies) if (!strategyMap.has(slugValue)) errors.push(`Featured strategy ${slugValue} does not exist.`);
  for (const slugValue of featuredProducts) if (!productMap.has(slugValue)) errors.push(`Featured product ${slugValue} does not exist.`);
  if (snapshot.overview.strategy_summary.published_count !== strategyMap.size) errors.push("Overview strategy published_count does not match snapshot records.");
  if (snapshot.overview.product_summary.published_count !== productMap.size) errors.push("Overview product published_count does not match snapshot records.");
  if (snapshot.overview.strategy_summary.used_in_product_count !== snapshot.strategies.filter((entry) => entry.card.public_stage.key === "used_in_product").length) errors.push("Overview used_in_product_count is inconsistent.");
  if (snapshot.overview.strategy_summary.with_approved_evidence_count !== snapshot.strategies.filter((entry) => entry.detail.evidence !== null).length) errors.push("Overview with_approved_evidence_count is inconsistent.");
  if (snapshot.overview.strategy_summary.with_monthly_returns_count !== snapshot.strategies.filter((entry) => entry.detail.evidence?.monthly_returns.availability === "available").length) errors.push("Overview with_monthly_returns_count is inconsistent.");
  const productTrackRecordCount = snapshot.products.filter((entry) => entry.detail.evidence.some((record) => record.scope === "product_track_record")).length;
  const expectedTrackRecordCount = productTrackRecordCount * 2;
  const legacyTrackRecordCountAllowed = options.allowLegacySingleTrackRecordCount
    && snapshot.overview.product_summary.with_track_record_count === productTrackRecordCount;
  if (snapshot.overview.product_summary.with_track_record_count !== expectedTrackRecordCount && !legacyTrackRecordCountAllowed) errors.push("Overview with_track_record_count is inconsistent.");

  validateDistribution(snapshot.overview.strategy_summary.stages, strategyMap.size, "strategy stages", errors);
  validateDistribution(snapshot.overview.strategy_summary.families, strategyMap.size, "strategy families", errors);
  validateDistribution(snapshot.overview.strategy_summary.horizons, strategyMap.size, "strategy horizons", errors);
  validateDistribution(snapshot.overview.strategy_summary.evidence_modes, snapshot.overview.strategy_summary.with_approved_evidence_count, "strategy evidence modes", errors);
  validateDistribution(snapshot.overview.product_summary.categories, productMap.size, "product categories", errors);
  validateDistribution(snapshot.overview.product_summary.providers, productMap.size, "product providers", errors);
  validateDistribution(snapshot.overview.product_summary.construction_kinds, productMap.size, "product construction kinds", errors);
  validateDistributionValues(snapshot.overview.strategy_summary.stages, snapshot.strategies.map((entry) => entry.card.public_stage), "strategy stages", errors);
  validateDistributionValues(snapshot.overview.strategy_summary.families, snapshot.strategies.map((entry) => entry.card.family), "strategy families", errors);
  validateDistributionValues(snapshot.overview.strategy_summary.horizons, snapshot.strategies.map((entry) => entry.card.horizon), "strategy horizons", errors);
  validateDistributionValues(snapshot.overview.strategy_summary.evidence_modes, snapshot.strategies.filter((entry) => entry.detail.evidence).map((entry) => ({ key: entry.detail.evidence.mode, label: entry.card.evidence.label })), "strategy evidence modes", errors, false);
  validateDistributionValues(snapshot.overview.product_summary.categories, snapshot.products.map((entry) => ({ key: entry.card.category, label: entry.card.category_label })), "product categories", errors);
  validateDistributionValues(snapshot.overview.product_summary.providers, snapshot.products.map((entry) => entry.card.provider), "product providers", errors);
  validateDistributionValues(snapshot.overview.product_summary.construction_kinds, snapshot.products.map((entry) => ({ key: entry.card.construction.kind, label: entry.card.construction.label })), "product construction kinds", errors);
  validateRobustFactorDistribution(snapshot, errors);
  validateSharpeRatioDistribution(snapshot, errors);
  validateContractMetricRevision(snapshot, errors);
  validateEvidenceOverview(snapshot, errors);
  validateUniquePublicIds(snapshot, errors);
  validateResearchFootprint(snapshot, errors);
  uniqueValues(snapshot.methodology.metric_definitions.map((item) => item.key), "metric definition key", errors);
  uniqueValues(snapshot.methodology.evidence_mode_definitions.map((item) => item.key), "evidence mode definition key", errors);

  validateCorrelation(snapshot, strategyMap, errors);
  validateStrategyCorrelationViews(snapshot, strategyMap, errors);
  if (snapshot.overview.correlation_summary.eligible_strategy_count !== snapshot.correlations.strategies.length) errors.push("Overview eligible_strategy_count is inconsistent.");
  if (snapshot.overview.correlation_summary.expected_pair_count !== snapshot.correlations.summary.expected_pair_count) errors.push("Overview correlation expected_pair_count is inconsistent.");
  if (snapshot.overview.correlation_summary.available_pair_count !== snapshot.correlations.cells.length) errors.push("Overview correlation available_pair_count is inconsistent.");
  if (!sameNumber(snapshot.overview.correlation_summary.coverage_pct, snapshot.correlations.summary.coverage_pct)) errors.push("Overview correlation coverage_pct is inconsistent.");
  if (!sameNumber(snapshot.overview.correlation_summary.average_abs_correlation, snapshot.correlations.summary.average_abs_correlation)) errors.push("Overview correlation average_abs_correlation is inconsistent.");
  if (snapshot.overview.correlation_summary.data_through !== (snapshot.correlations.cells.length ? snapshot.correlations.data_through : null)) errors.push("Overview correlation data_through is inconsistent.");
  const hasMonthlyReturns = snapshot.strategies.some((item) => item.detail.evidence?.monthly_returns.points.length)
    || snapshot.products.some((item) => item.detail.evidence.some((record) => record.monthly_returns.points.length));
  if ((hasMonthlyReturns || snapshot.correlations.cells.length) && !snapshot.publication.monthly_return_methodology_id) {
    errors.push("Monthly returns and correlations require an explicitly approved monthly_return_methodology_id.");
  }
  if (snapshot.publication.monthly_return_methodology_id && !methodologyIds.has(snapshot.publication.monthly_return_methodology_id)) {
    errors.push("monthly_return_methodology_id does not resolve in methodology records.");
  }
}

function validatePublicationHeader(snapshot, errors) {
  const header = snapshot.publication;
  const builtAt = Date.parse(header.built_at);
  const dataAsOf = Date.parse(header.data_as_of);
  const approvedAt = header.approved_at ? Date.parse(header.approved_at) : null;
  const publishedAt = header.published_at ? Date.parse(header.published_at) : null;
  const staleAfter = Date.parse(header.stale_after);
  if (dataAsOf > builtAt) errors.push("data_as_of must not be later than built_at.");
  if (approvedAt !== null && builtAt > approvedAt) errors.push("built_at must not be later than approved_at.");
  if (publishedAt !== null && (approvedAt === null || approvedAt > publishedAt)) errors.push("approved_at must not be later than published_at.");
  if (publishedAt !== null && publishedAt >= staleAfter) errors.push("stale_after must be later than published_at.");
  if (["approved", "active", "superseded", "withdrawn"].includes(header.state) && (!header.approved_at || !header.approved_by)) {
    errors.push(`${header.state} publications require private approval metadata.`);
  }
  if (["active", "superseded", "withdrawn"].includes(header.state) && (!header.published_at || !header.content_sha256)) {
    errors.push(`${header.state} publications require publication time and content checksum.`);
  }
  if (header.content_sha256 && header.content_sha256 !== publicContentSha256(snapshot)) errors.push("Publication content checksum is invalid.");
  if (header.contract_version !== "1.0" && !header.private_manifest_sha256) errors.push(`Contract ${header.contract_version} requires a checksum-linked private provenance manifest.`);
}

function uniqueEntries(entries, label, errors) {
  const map = new Map();
  for (const entry of entries) {
    const key = entry.card.slug;
    if (map.has(key)) errors.push(`Duplicate ${label} slug ${key}.`);
    map.set(key, entry);
  }
  return map;
}

function uniqueValues(values, label, errors) {
  const set = new Set();
  for (const value of values) {
    if (set.has(value)) errors.push(`Duplicate ${label} ${value}.`);
    set.add(value);
  }
  return set;
}

function validateProductConstruction(constructionValue, productSlug, errors) {
  const count = constructionValue.public_strategy_count;
  validateDistribution(constructionValue.family_distribution, count, `product ${productSlug} family distribution`, errors);
  validateDistribution(constructionValue.market_distribution, count, `product ${productSlug} market distribution`, errors);
  validateDistributionValues(constructionValue.family_distribution, constructionValue.public_strategies.map((item) => item.family), `product ${productSlug} family distribution`, errors);
  if (constructionValue.kind === "single_strategy" && constructionValue.total_strategy_count !== 1) errors.push(`Single-strategy product ${productSlug} must have total_strategy_count = 1.`);
  if (constructionValue.kind === "multi_strategy" && constructionValue.total_strategy_count < 2) errors.push(`Multi-strategy product ${productSlug} must contain at least two strategies.`);
}

function validateProductCorrelation(value, constructionValue, productSlug, matrix, contractVersion, errors) {
  if (!value) return;
  if (value.total_strategy_count !== constructionValue.total_strategy_count || value.public_strategy_count !== constructionValue.public_strategy_count) {
    errors.push(`Product ${productSlug} correlation counts do not match construction.`);
  }
  const scopeCount = value.scope === "public_components" ? value.public_strategy_count : value.total_strategy_count;
  const expected = scopeCount * (scopeCount - 1) / 2;
  if (value.expected_pair_count !== expected || value.available_pair_count > expected) errors.push(`Product ${productSlug} correlation pair counts are inconsistent.`);
  const coverage = expected ? roundForValidation(value.available_pair_count / expected * 100, 1) : 0;
  if (!sameNumber(value.coverage_pct, coverage)) errors.push(`Product ${productSlug} correlation coverage is inconsistent.`);
  const expectedEndpoint = value.scope === "public_components" && value.public_strategy_count >= 2
    ? `/api/website/${contractVersion === CONTRACT_VERSION ? "v2" : "v1"}/strategy-correlations?product=${productSlug}`
    : null;
  if (value.matrix_endpoint !== expectedEndpoint) errors.push(`Product ${productSlug} matrix_endpoint is inconsistent with its correlation scope.`);
  if (value.scope === "public_components") {
    const slugs = new Set(constructionValue.public_strategies.map((item) => item.slug));
    const values = matrix.cells.filter((cell) => slugs.has(cell.row_slug) && slugs.has(cell.column_slug)).map((cell) => cell.correlation);
    const absolute = values.map(Math.abs);
    const expectedAverage = values.length ? roundForValidation(values.reduce((sum, item) => sum + item, 0) / values.length, 4) : null;
    const expectedAbsAverage = absolute.length ? roundForValidation(absolute.reduce((sum, item) => sum + item, 0) / absolute.length, 4) : null;
    const expectedMaxAbs = absolute.length ? Math.max(...absolute) : null;
    if (value.available_pair_count !== values.length || !sameNumber(value.average_correlation, expectedAverage)
        || !sameNumber(value.average_abs_correlation, expectedAbsAverage) || !sameNumber(value.maximum_abs_correlation, expectedMaxAbs)) {
      errors.push(`Product ${productSlug} public correlation summary does not match the matrix.`);
    }
  }
}

function validateDistributionValues(distributionItems, sourceItems, label, errors, compareLabels = true) {
  const expected = new Map();
  for (const item of sourceItems) {
    const current = expected.get(item.key) || { count: 0, labels: new Set() };
    current.count += 1;
    current.labels.add(item.label);
    expected.set(item.key, current);
  }
  const actual = new Map(distributionItems.map((item) => [item.key, item]));
  if (actual.size !== distributionItems.length) errors.push(`${label} contains duplicate keys.`);
  if (actual.size !== expected.size || [...expected.keys()].some((key) => !actual.has(key))) errors.push(`${label} buckets do not match public records.`);
  for (const [key, expectedValue] of expected) {
    const item = actual.get(key);
    if (!item) continue;
    if (item.count !== expectedValue.count) errors.push(`${label} count is inconsistent for ${key}.`);
    if (compareLabels && (expectedValue.labels.size !== 1 || !expectedValue.labels.has(item.label))) errors.push(`${label} label is inconsistent for ${key}.`);
  }
}

function validateEvidenceOverview(snapshot, errors) {
  const records = [
    ...snapshot.strategies.map((entry) => entry.detail.evidence).filter(Boolean),
    ...snapshot.products.flatMap((entry) => entry.detail.evidence)
  ];
  const periods = records.map((record) => record.period);
  const earliest = periods.length ? periods.map((item) => item.start).sort()[0] : null;
  const latestEnd = periods.length ? periods.map((item) => item.end).sort().at(-1) : null;
  const latestAsOf = records.length ? records.map((item) => item.as_of).sort().at(-1) : null;
  const curveCount = records.filter((record) => record.curve.availability === "available").length;
  const monthlyCount = records.filter((record) => record.monthly_returns.availability === "available").length;
  const summaryValue = snapshot.overview.evidence_summary;
  if (summaryValue.earliest_period_start !== earliest || summaryValue.latest_period_end !== latestEnd || summaryValue.latest_as_of !== latestAsOf
      || summaryValue.published_curve_count !== curveCount || summaryValue.published_monthly_series_count !== monthlyCount) {
    errors.push("Overview evidence_summary is inconsistent with published evidence.");
  }
}

function validateUniquePublicIds(snapshot, errors) {
  const ids = [];
  for (const entry of snapshot.strategies) if (entry.detail.evidence) ids.push(entry.detail.evidence.evidence_id);
  for (const entry of snapshot.products) for (const record of entry.detail.evidence) ids.push(record.evidence_id);
  ids.push(snapshot.correlations.matrix_id, ...snapshot.methodology.methodologies.map((item) => item.id));
  uniqueValues(ids, "public ID", errors);
}

function validateResearchFootprint(snapshot, errors) {
  const metricsValue = snapshot.overview.research_footprint;
  uniqueValues(metricsValue.map((item) => item.key), "research footprint key", errors);
  const required = [
    ["strategies_evaluated", "Strategies tested", snapshot.publication.contract_version === "1.0" ? "nearest_10" : "exact"],
    ["completed_backtest_runs", "Completed evaluation runs", "nearest_100"],
    ["test_months_analyzed", "Test-months analyzed", "nearest_1000"],
    ["correlation_pairs_analyzed", "Correlation pairs analyzed", "nearest_100"]
  ];
  if (snapshot.publication.contract_version !== "1.0" || snapshot.publication.private_manifest_sha256) {
    for (let index = 0; index < required.length; index += 1) {
      const [key, label, precision] = required[index];
      const item = metricsValue[index];
      if (!item || item.key !== key) errors.push(`Required research footprint order is invalid at position ${index + 1}.`);
      else {
        if (item.label !== label) errors.push(`Required research footprint label is inconsistent for ${key}.`);
        if (item.precision !== precision) errors.push(`Required research footprint precision is inconsistent for ${key}.`);
      }
    }
  }
  const expectedUnits = {
    strategies_evaluated: "strategies",
    completed_backtest_runs: "runs",
    reports_parsed: "reports",
    review_ready_strategies: "strategies",
    correlation_pairs_analyzed: "pairs",
    portfolio_systems_built: "systems",
    instruments_covered: "instruments",
    test_months_analyzed: "months"
  };
  const precisionStep = { exact: 1, nearest_10: 10, nearest_100: 100, nearest_1000: 1000 };
  const cutoff = Date.parse(snapshot.publication.built_at) - 24 * 60 * 60 * 1000;
  for (const item of metricsValue) {
    if (item.unit !== expectedUnits[item.key]) errors.push(`Research footprint unit is inconsistent for ${item.key}.`);
    if (item.value % precisionStep[item.precision] !== 0) errors.push(`Research footprint value does not match declared precision for ${item.key}.`);
    if (item.precision !== "exact" && item.value > 0 && item.value < 10) errors.push(`Private research footprint cohort is too small for ${item.key}.`);
    if (Date.parse(`${item.through}T23:59:59.999Z`) > cutoff) errors.push(`Research footprint ${item.key} is not delayed by at least 24 hours.`);
  }
}

function validateRobustFactorDistribution(snapshot, errors) {
  const value = snapshot.overview.strategy_summary.robust_factor_distribution;
  if (snapshot.publication.contract_version === CONTRACT_VERSION) {
    if (value) errors.push(`Contract ${CONTRACT_VERSION} forbids the retired robust_factor_distribution field.`);
    return;
  }
  if (snapshot.publication.contract_version !== "1.0" && !value) {
    errors.push(`Contract ${snapshot.publication.contract_version} requires the aggregate robust-factor distribution.`);
    return;
  }
  if (!value) return;
  const canonicalRevision = CANONICAL_ROBUST_FACTOR_CONTRACTS.has(snapshot.publication.contract_version);
  const expectedBuckets = canonicalRevision
    ? [
        ["below_0", "Below 0", null, 0],
        ["0_to_10", "0 to under 10", 0, 10],
        ["10_to_20", "10 to under 20", 10, 20],
        ["20_to_30", "20 to under 30", 20, 30],
        ["30_to_40", "30 to under 40", 30, 40],
        ["40_to_50", "40 to under 50", 40, 50],
        ["50_plus", "50+", 50, null]
      ]
    : [
        ["0_to_10", "0–<10", 0, 10],
        ["10_to_20", "10–<20", 10, 20],
        ["20_to_30", "20–<30", 20, 30],
        ["30_to_40", "30–<40", 30, 40],
        ["40_to_50", "40–<50", 40, 50],
        ["50_plus", "50+", 50, null]
      ];
  if (canonicalRevision && (value.formula !== ROBUST_FACTOR_FORMULA || value.definition !== ROBUST_FACTOR_DEFINITION)) {
    errors.push(`Contract ${snapshot.publication.contract_version} requires the canonical robust-factor formula and definition.`);
  }
  const counts = Array(expectedBuckets.length).fill(0);
  const chartCounts = Array(5).fill(0);
  let chartUnderflowCount = 0;
  let chartOverflowCount = 0;
  let computed = 0;
  for (const entry of snapshot.strategies) {
    const metricsValue = entry.detail.evidence?.metrics;
    const robustFactor = canonicalRevision
      ? metricsValue?.robust_factor
      : Number.isInteger(metricsValue?.trade_count) && Number.isFinite(metricsValue?.profit_factor)
        ? Math.sqrt(metricsValue.trade_count) * metricsValue.profit_factor
        : null;
    if (!Number.isFinite(robustFactor)) continue;
    const bucketIndex = expectedBuckets.findIndex(([, , lower, upper]) => (lower === null || robustFactor >= lower) && (upper === null || robustFactor < upper));
    if (bucketIndex < 0) continue;
    counts[bucketIndex] += 1;
    if (robustFactor < 5) chartUnderflowCount += 1;
    else if (robustFactor >= 30) chartOverflowCount += 1;
    else chartCounts[Math.floor((robustFactor - 5) / 5)] += 1;
    computed += 1;
  }
  if (value.total_strategy_count !== snapshot.strategies.length) errors.push("Robust-factor total_strategy_count must equal the complete public strategy catalog.");
  if (value.computed_strategy_count !== computed || value.unavailable_strategy_count !== snapshot.strategies.length - computed) errors.push("Robust-factor availability counts are inconsistent with approved strategy evidence.");
  if (value.computed_strategy_count + value.unavailable_strategy_count !== value.total_strategy_count) errors.push("Robust-factor population counts do not reconcile.");
  for (let index = 0; index < expectedBuckets.length; index += 1) {
    const [key, label, lower, upper] = expectedBuckets[index];
    const bucket = value.buckets[index];
    if (!bucket || bucket.key !== key || bucket.label !== label || bucket.lower_bound_inclusive !== lower || bucket.upper_bound_exclusive !== upper) {
      errors.push(`Robust-factor bucket ${index + 1} has invalid identity or bounds.`);
      continue;
    }
    const expectedShare = computed ? roundForValidation(100 * counts[index] / computed, 1) : 0;
    if (bucket.count !== counts[index] || !sameNumber(bucket.share_pct, expectedShare)) errors.push(`Robust-factor bucket ${key} is inconsistent with approved strategy evidence.`);
  }
  if (value.buckets.reduce((sum, bucket) => sum + bucket.count, 0) !== value.computed_strategy_count) errors.push("Robust-factor bucket counts do not reconcile.");
  if (!ROBUST_FACTOR_CHART_CONTRACTS.has(snapshot.publication.contract_version)) return;

  const chart = value.continuous_histogram;
  if (!chart) {
    errors.push(`Contract ${snapshot.publication.contract_version} requires the 5-30 continuous robust-factor histogram.`);
    return;
  }
  if (chart.scale.min !== 5 || chart.scale.max !== 30 || chart.scale.tick_interval !== 5 || chart.bin_width !== 5) {
    errors.push("Robust-factor continuous histogram must use the fixed 5-30 scale and five-point intervals.");
  }
  const expectedChartBins = [
    ["5_to_10", "5 to under 10", 7.5, 5, 10],
    ["10_to_15", "10 to under 15", 12.5, 10, 15],
    ["15_to_20", "15 to under 20", 17.5, 15, 20],
    ["20_to_25", "20 to under 25", 22.5, 20, 25],
    ["25_to_30", "25 to under 30", 27.5, 25, 30]
  ];
  for (let index = 0; index < expectedChartBins.length; index += 1) {
    const [key, label, plotValue, lower, upper] = expectedChartBins[index];
    const bin = chart.bins[index];
    if (!bin || bin.key !== key || bin.label !== label || bin.plot_value !== plotValue
        || bin.lower_bound_inclusive !== lower || bin.upper_bound_exclusive !== upper) {
      errors.push(`Robust-factor continuous histogram bin ${index + 1} has invalid identity, plot value, or bounds.`);
      continue;
    }
    const expectedShare = computed ? roundForValidation(100 * chartCounts[index] / computed, 1) : 0;
    if (bin.count !== chartCounts[index] || !sameNumber(bin.share_pct, expectedShare)) {
      errors.push(`Robust-factor continuous histogram bin ${key} is inconsistent with approved strategy evidence.`);
    }
  }
  const expectedUnderflowShare = computed ? roundForValidation(100 * chartUnderflowCount / computed, 1) : 0;
  if (chart.underflow.key !== "below_5" || chart.underflow.upper_bound_exclusive !== 5
      || chart.underflow.count !== chartUnderflowCount || !sameNumber(chart.underflow.share_pct, expectedUnderflowShare)) {
    errors.push("Robust-factor continuous histogram underflow is inconsistent with approved strategy evidence.");
  }
  const expectedOverflowShare = computed ? roundForValidation(100 * chartOverflowCount / computed, 1) : 0;
  if (chart.overflow.key !== "30_plus" || chart.overflow.lower_bound_inclusive !== 30
      || chart.overflow.count !== chartOverflowCount || !sameNumber(chart.overflow.share_pct, expectedOverflowShare)) {
    errors.push("Robust-factor continuous histogram overflow is inconsistent with approved strategy evidence.");
  }
  const chartCount = chart.bins.reduce((sum, bin) => sum + bin.count, 0) + chart.underflow.count + chart.overflow.count;
  if (chartCount !== value.computed_strategy_count) errors.push("Robust-factor continuous histogram counts do not reconcile.");
}

function validateSharpeRatioDistribution(snapshot, errors) {
  const value = snapshot.overview.strategy_summary.sharpe_ratio_distribution;
  if (snapshot.publication.contract_version !== CONTRACT_VERSION) {
    if (value) errors.push(`Pre-${CONTRACT_VERSION} publications cannot contain sharpe_ratio_distribution.`);
    return;
  }
  if (!value) {
    errors.push(`Contract ${CONTRACT_VERSION} requires sharpe_ratio_distribution.`);
    return;
  }
  const expectedBuckets = [
    ["below_0", "Below 0", null, 0],
    ["0_to_0_5", "0 to under 0.5", 0, 0.5],
    ["0_5_to_1", "0.5 to under 1", 0.5, 1],
    ["1_to_1_5", "1 to under 1.5", 1, 1.5],
    ["1_5_to_2", "1.5 to under 2", 1.5, 2],
    ["2_to_3", "2 to under 3", 2, 3],
    ["3_plus", "3+", 3, null]
  ];
  const expectedChartBins = Array.from({ length: 8 }, (_, index) => {
    const lower = -1 + index * 0.5;
    return [sharpeNumberKey(lower, lower + 0.5), `${lower} to under ${lower + 0.5}`, (lower * 2 + 0.5) / 2, lower, lower + 0.5];
  });
  const bucketCounts = Array(expectedBuckets.length).fill(0);
  const chartCounts = Array(expectedChartBins.length).fill(0);
  let underflowCount = 0;
  let overflowCount = 0;
  let computed = 0;
  for (const entry of snapshot.strategies) {
    const sharpeRatio = entry.detail.evidence?.metrics?.sharpe_ratio;
    if (!Number.isFinite(sharpeRatio)) continue;
    const bucketIndex = expectedBuckets.findIndex(([, , lower, upper]) => (lower === null || sharpeRatio >= lower) && (upper === null || sharpeRatio < upper));
    if (bucketIndex >= 0) bucketCounts[bucketIndex] += 1;
    if (sharpeRatio < -1) underflowCount += 1;
    else if (sharpeRatio >= 3) overflowCount += 1;
    else chartCounts[Math.floor((sharpeRatio + 1) / 0.5)] += 1;
    computed += 1;
  }
  if (value.total_strategy_count !== snapshot.strategies.length) errors.push("Sharpe-ratio total_strategy_count must equal the complete public strategy catalog.");
  if (value.computed_strategy_count !== computed || value.unavailable_strategy_count !== snapshot.strategies.length - computed) errors.push("Sharpe-ratio availability counts are inconsistent with strategy evidence.");
  for (let index = 0; index < expectedBuckets.length; index += 1) {
    const [key, label, lower, upper] = expectedBuckets[index];
    const bucket = value.buckets[index];
    const share = computed ? roundForValidation(100 * bucketCounts[index] / computed, 1) : 0;
    if (!bucket || bucket.key !== key || bucket.label !== label || bucket.lower_bound_inclusive !== lower || bucket.upper_bound_exclusive !== upper
        || bucket.count !== bucketCounts[index] || !sameNumber(bucket.share_pct, share)) errors.push(`Sharpe-ratio bucket ${key} is inconsistent.`);
  }
  for (let index = 0; index < expectedChartBins.length; index += 1) {
    const [key, label, plotValue, lower, upper] = expectedChartBins[index];
    const bin = value.continuous_histogram.bins[index];
    const share = computed ? roundForValidation(100 * chartCounts[index] / computed, 1) : 0;
    if (!bin || bin.key !== key || bin.label !== label || !sameNumber(bin.plot_value, plotValue)
        || bin.lower_bound_inclusive !== lower || bin.upper_bound_exclusive !== upper
        || bin.count !== chartCounts[index] || !sameNumber(bin.share_pct, share)) errors.push(`Sharpe-ratio chart bin ${key} is inconsistent.`);
  }
  const underflowShare = computed ? roundForValidation(100 * underflowCount / computed, 1) : 0;
  const overflowShare = computed ? roundForValidation(100 * overflowCount / computed, 1) : 0;
  if (value.continuous_histogram.underflow.count !== underflowCount || !sameNumber(value.continuous_histogram.underflow.share_pct, underflowShare)) errors.push("Sharpe-ratio chart underflow is inconsistent.");
  if (value.continuous_histogram.overflow.count !== overflowCount || !sameNumber(value.continuous_histogram.overflow.share_pct, overflowShare)) errors.push("Sharpe-ratio chart overflow is inconsistent.");
  if (value.buckets.reduce((sum, bucket) => sum + bucket.count, 0) !== computed) errors.push("Sharpe-ratio bucket counts do not reconcile.");
  const chartCount = value.continuous_histogram.bins.reduce((sum, bin) => sum + bin.count, 0) + underflowCount + overflowCount;
  if (chartCount !== computed) errors.push("Sharpe-ratio chart counts do not reconcile.");
}

function sharpeNumberKey(lower, upper) {
  const encode = (value) => value < 0 ? `minus_${String(Math.abs(value)).replace(".", "_")}` : String(value).replace(".", "_");
  return `${encode(lower)}_to_${encode(upper)}`;
}

function validateContractMetricRevision(snapshot, errors) {
  if (snapshot.publication.contract_version === CONTRACT_VERSION) {
    validateCurrentSharpeMetrics(snapshot, errors);
    return;
  }
  if (!CANONICAL_ROBUST_FACTOR_CONTRACTS.has(snapshot.publication.contract_version)) return;
  const evidenceRecords = [
    ...snapshot.strategies.flatMap((entry) => [entry.card.evidence, entry.detail.evidence].filter(Boolean)),
    ...snapshot.products.flatMap((entry) => [entry.card.evidence, ...entry.detail.evidence])
  ];
  for (const evidenceValue of evidenceRecords) {
    validateRobustFactorMetric(evidenceValue.metrics, `Evidence ${evidenceValue.evidence_id || "unavailable"}`, errors);
    for (const window of evidenceValue.metric_windows || []) {
      validateRobustFactorMetric(window.metrics, `Evidence ${evidenceValue.evidence_id} window ${window.key}`, errors);
    }
  }
  if (!snapshot.methodology.metric_definitions.some((item) => item.key === "robust_factor")) {
    errors.push(`Contract ${snapshot.publication.contract_version} methodology is missing robust_factor.`);
  }
}

function validateCurrentSharpeMetrics(snapshot, errors) {
  const cardAndUnavailableMetrics = [
    ...snapshot.strategies.map((entry) => entry.card.evidence.metrics),
    ...snapshot.products.map((entry) => entry.card.evidence.metrics)
  ];
  for (const metricsValue of cardAndUnavailableMetrics) validateSharpeMetricShape(metricsValue, "Evidence summary", errors);

  const evidenceRecords = [
    ...snapshot.strategies.map((entry) => entry.detail.evidence).filter(Boolean),
    ...snapshot.products.flatMap((entry) => entry.detail.evidence)
  ];
  for (const evidenceValue of evidenceRecords) {
    validateSharpeEvidenceMetric(evidenceValue.metrics, evidenceValue.monthly_returns.points, `Evidence ${evidenceValue.evidence_id}`, errors);
    for (const window of evidenceValue.metric_windows || []) {
      validateSharpeEvidenceMetric(window.metrics, monthlyReturnsWithinPeriod(evidenceValue.monthly_returns.points, window.period), `Evidence ${evidenceValue.evidence_id} window ${window.key}`, errors);
    }
    if (evidenceValue.monthly_returns.availability === "available") {
      const completed = completeCalendarMonthlyReturns(evidenceValue.period, evidenceValue.monthly_returns.points);
      if (JSON.stringify(completed) !== JSON.stringify(evidenceValue.monthly_returns.points)) {
        errors.push(`Evidence ${evidenceValue.evidence_id} must publish one return for every calendar month in its period.`);
      }
    }
  }
  const metricKeys = snapshot.methodology.metric_definitions.map((item) => item.key);
  if (!metricKeys.includes("sharpe_ratio")) errors.push(`Contract ${CONTRACT_VERSION} methodology is missing sharpe_ratio.`);
  if (metricKeys.includes("robust_factor")) errors.push(`Contract ${CONTRACT_VERSION} methodology must not expose robust_factor.`);
}

function validateSharpeMetricShape(metricsValue, label, errors) {
  if (Object.prototype.hasOwnProperty.call(metricsValue, "robust_factor")) errors.push(`${label} exposes retired robust_factor.`);
  if (!Object.prototype.hasOwnProperty.call(metricsValue, "sharpe_ratio")) errors.push(`${label} is missing sharpe_ratio.`);
}

function validateSharpeEvidenceMetric(metricsValue, monthlyPoints, label, errors) {
  validateSharpeMetricShape(metricsValue, label, errors);
  const expected = calculateAnnualizedSharpe(monthlyPoints);
  if (!sameNumber(metricsValue.sharpe_ratio, expected)) errors.push(`${label} sharpe_ratio does not match its published monthly returns.`);
}

function validateRobustFactorMetric(metricsValue, label, errors) {
  if (!Object.prototype.hasOwnProperty.call(metricsValue, "robust_factor")) {
    errors.push(`${label} is missing robust_factor.`);
    return;
  }
  const { robust_factor: robustFactor, profit_factor: profitFactor, trade_count: tradeCount } = metricsValue;
  if (robustFactor === null || profitFactor === null || tradeCount === null) return;
  const expected = Math.sqrt(tradeCount) * (profitFactor - 1);
  if (!sameNumber(robustFactor, expected, 0.02)) errors.push(`${label} robust_factor does not match the canonical formula.`);
}

function validateStrategyCorrelationViews(snapshot, strategyMap, errors) {
  const matrixCells = new Map();
  for (const cell of snapshot.correlations.cells) {
    matrixCells.set(`${cell.row_slug}|${cell.column_slug}`, cell);
    matrixCells.set(`${cell.column_slug}|${cell.row_slug}`, cell);
  }
  for (const [slugValue, entry] of strategyMap) {
    const peers = entry.detail.correlation_peers;
    const peerSlugs = new Set();
    for (const peer of peers) {
      if (peerSlugs.has(peer.strategy_slug)) errors.push(`Strategy ${slugValue} has duplicate correlation peer ${peer.strategy_slug}.`);
      peerSlugs.add(peer.strategy_slug);
      const target = strategyMap.get(peer.strategy_slug);
      if (!target || peer.strategy_slug === slugValue) errors.push(`Strategy ${slugValue} has invalid correlation peer ${peer.strategy_slug}.`);
      else if (peer.strategy_name !== target.card.name) errors.push(`Strategy ${slugValue} has stale peer name for ${peer.strategy_slug}.`);
      const cell = matrixCells.get(`${slugValue}|${peer.strategy_slug}`);
      if (!cell || !["correlation", "common_month_count", "overlap_start", "overlap_end", "computed_at"].every((key) => peer[key] === cell[key])) {
        errors.push(`Strategy ${slugValue} peer ${peer.strategy_slug} does not match the public matrix.`);
      }
    }
    const matrixPeers = snapshot.correlations.strategies.some((item) => item.slug === slugValue)
      ? snapshot.correlations.strategies.filter((item) => item.slug !== slugValue && matrixCells.has(`${slugValue}|${item.slug}`)).map((item) => item.slug)
      : [];
    if (matrixPeers.length !== peers.length || matrixPeers.some((peerSlug) => !peerSlugs.has(peerSlug))) errors.push(`Strategy ${slugValue} correlation peers are incomplete.`);
    const absolute = peers.map((peer) => Math.abs(peer.correlation));
    const summaryValue = entry.card.correlation_summary;
    const expectedAverage = absolute.length ? roundForValidation(absolute.reduce((sum, value) => sum + value, 0) / absolute.length, 4) : null;
    const expectedMaximum = absolute.length ? Math.max(...absolute) : null;
    if (summaryValue.available !== Boolean(peers.length) || summaryValue.peer_count !== peers.length
        || !sameNumber(summaryValue.average_abs_correlation, expectedAverage)
        || !sameNumber(summaryValue.max_abs_correlation, expectedMaximum)
        || summaryValue.data_through !== (peers.length ? snapshot.correlations.data_through : null)) {
      errors.push(`Strategy ${slugValue} correlation_summary is inconsistent.`);
    }
  }
}

function validateEvidenceReferences(records, methodologyIds, errors) {
  for (const record of records) {
    if (record.methodology_id && !methodologyIds.has(record.methodology_id)) errors.push(`Evidence methodology ${record.methodology_id} does not resolve.`);
  }
}

function validateCardEvidence(cardEvidence, cardCurve, detailEvidence, label, errors) {
  if (!detailEvidence) {
    if (["available", "stale"].includes(cardEvidence.availability)) errors.push(`${label} card publishes evidence missing from detail.`);
    if (cardCurve.availability === "available") errors.push(`${label} card publishes a curve missing from detail.`);
    return;
  }
  for (const field of ["evidence_id", "mode", "freshness", "label", "period", "as_of", "delay_minutes", "metrics", "methodology_id", "disclosure"]) {
    if (JSON.stringify(cardEvidence[field]) !== JSON.stringify(detailEvidence[field])) errors.push(`${label} card/detail evidence mismatch: ${field}.`);
  }
  if (cardCurve.availability !== detailEvidence.curve.availability) errors.push(`${label} card/detail curve availability mismatch.`);
}

function validateMatchingFields(left, right, fields, label, errors) {
  for (const field of fields) {
    if (JSON.stringify(left[field]) !== JSON.stringify(right[field])) errors.push(`${label} list/detail field mismatch: ${field}.`);
  }
}

function validateDistribution(items, total, label, errors) {
  const count = items.reduce((sum, item) => sum + item.count, 0);
  if (count !== total) errors.push(`${label} counts do not equal ${total}.`);
  for (const item of items) {
    const expected = total ? Math.round((item.count / total) * 1000) / 10 : 0;
    if (Math.abs(item.share_pct - expected) > 0.11) errors.push(`${label} share is inconsistent for ${item.key}.`);
  }
}

function validateCorrelation(snapshot, strategyMap, errors) {
  const matrix = snapshot.correlations;
  const publicationDate = snapshot.publication.built_at.slice(0, 10);
  const order = new Map(matrix.strategies.map((item, index) => [item.slug, index]));
  if (order.size !== matrix.strategies.length) errors.push("Correlation matrix contains duplicate strategy slugs.");
  const seen = new Set();
  for (const strategy of matrix.strategies) {
    const target = strategyMap.get(strategy.slug);
    if (!target) errors.push(`Correlation strategy ${strategy.slug} is not public.`);
    else if (strategy.name !== target.card.name || JSON.stringify(strategy.family) !== JSON.stringify(target.card.family) || strategy.display_order !== target.card.display_order) {
      errors.push(`Correlation strategy metadata is stale for ${strategy.slug}.`);
    } else if (target.detail.evidence?.monthly_returns.availability !== "available"
        || target.detail.evidence.methodology_id !== snapshot.publication.monthly_return_methodology_id) {
      errors.push(`Correlation strategy ${strategy.slug} lacks approved monthly-return evidence.`);
    }
  }
  for (const cell of matrix.cells) {
    const left = order.get(cell.row_slug);
    const right = order.get(cell.column_slug);
    const key = `${cell.row_slug}|${cell.column_slug}`;
    if (left === undefined || right === undefined) errors.push(`Correlation pair ${key} references a missing matrix strategy.`);
    if (left !== undefined && right !== undefined && left >= right) errors.push(`Correlation pair ${key} is not in canonical order.`);
    if (seen.has(key)) errors.push(`Duplicate correlation pair ${key}.`);
    if (cell.overlap_start > cell.overlap_end || cell.overlap_end > matrix.data_through) errors.push(`Correlation pair ${key} has invalid overlap dates.`);
    if (cell.overlap_end > publicationDate) errors.push(`Correlation pair ${key} is future-dated.`);
    if (Date.parse(cell.computed_at) > Date.parse(matrix.computed_at)) errors.push(`Correlation pair ${key} was computed after its matrix.`);
    validateCorrelationCellFromSeries(cell, strategyMap, snapshot.publication.monthly_return_methodology_id, key, errors);
    seen.add(key);
  }
  if (matrix.cells.length && matrix.data_through !== matrix.cells.map((cell) => cell.overlap_end).sort().at(-1)) errors.push("Correlation matrix data_through is inconsistent with its cells.");
  if (matrix.data_through > publicationDate) errors.push("Correlation matrix data_through is future-dated.");
  const count = matrix.strategies.length;
  const expected = count * (count - 1) / 2;
  if (matrix.summary.strategy_count !== count) errors.push("Correlation strategy_count is inconsistent.");
  if (matrix.summary.expected_pair_count !== expected) errors.push("Correlation expected_pair_count is inconsistent.");
  if (matrix.summary.available_pair_count !== matrix.cells.length) errors.push("Correlation available_pair_count is inconsistent.");
  const values = matrix.cells.map((cell) => cell.correlation);
  const absolute = values.map(Math.abs).sort((a, b) => a - b);
  const expectedCoverage = expected ? roundForValidation((matrix.cells.length / expected) * 100, 1) : 0;
  const expectedAverage = values.length ? roundForValidation(values.reduce((sum, value) => sum + value, 0) / values.length, 4) : null;
  const expectedAbsAverage = absolute.length ? roundForValidation(absolute.reduce((sum, value) => sum + value, 0) / absolute.length, 4) : null;
  const middle = Math.floor(absolute.length / 2);
  const expectedMedian = absolute.length ? roundForValidation(absolute.length % 2 ? absolute[middle] : (absolute[middle - 1] + absolute[middle]) / 2, 4) : null;
  if (!sameNumber(matrix.summary.coverage_pct, expectedCoverage)) errors.push("Correlation coverage_pct is inconsistent.");
  if (!sameNumber(matrix.summary.average_correlation, expectedAverage)) errors.push("Correlation average_correlation is inconsistent.");
  if (!sameNumber(matrix.summary.average_abs_correlation, expectedAbsAverage)) errors.push("Correlation average_abs_correlation is inconsistent.");
  if (!sameNumber(matrix.summary.median_abs_correlation, expectedMedian)) errors.push("Correlation median_abs_correlation is inconsistent.");
  if (!sameNumber(matrix.summary.minimum_correlation, values.length ? Math.min(...values) : null)) errors.push("Correlation minimum_correlation is inconsistent.");
  if (!sameNumber(matrix.summary.maximum_correlation, values.length ? Math.max(...values) : null)) errors.push("Correlation maximum_correlation is inconsistent.");
}

function validateCorrelationCellFromSeries(cell, strategyMap, methodologyId, key, errors) {
  const left = strategyMap.get(cell.row_slug)?.detail.evidence;
  const right = strategyMap.get(cell.column_slug)?.detail.evidence;
  if (!left || !right || left.monthly_returns.availability !== "available" || right.monthly_returns.availability !== "available") {
    errors.push(`Correlation pair ${key} lacks published monthly-return inputs.`);
    return;
  }
  if (!methodologyId || left.methodology_id !== methodologyId || right.methodology_id !== methodologyId) {
    errors.push(`Correlation pair ${key} does not use the approved monthly-return methodology.`);
    return;
  }
  const rightByMonth = new Map(right.monthly_returns.points.map((point) => [point.month, point.return_pct]));
  const aligned = left.monthly_returns.points.filter((point) => rightByMonth.has(point.month)).map((point) => ({ month: point.month, left: point.return_pct, right: rightByMonth.get(point.month) }));
  if (aligned.length < 12 || aligned.length !== cell.common_month_count) errors.push(`Correlation pair ${key} common-month count is inconsistent.`);
  if (!aligned.length) return;
  const expectedStart = `${aligned[0].month}-01`;
  const expectedEnd = [
    endOfMonth(aligned.at(-1).month),
    evidenceObservedThroughDate(left),
    evidenceObservedThroughDate(right)
  ].sort()[0];
  if (cell.overlap_start !== expectedStart || cell.overlap_end !== expectedEnd) errors.push(`Correlation pair ${key} overlap dates are inconsistent.`);
  const expectedCorrelation = pearson(aligned.map((item) => item.left), aligned.map((item) => item.right));
  if (expectedCorrelation === null || !sameNumber(cell.correlation, roundForValidation(expectedCorrelation, 4))) errors.push(`Correlation pair ${key} value does not match its public monthly series.`);
}

function evidenceObservedThroughDate(evidenceValue) {
  return [evidenceValue.period.end, evidenceValue.observed_through.slice(0, 10)].sort()[0];
}

function pearson(left, right) {
  if (left.length !== right.length || left.length < 2) return null;
  const leftAverage = left.reduce((sum, value) => sum + value, 0) / left.length;
  const rightAverage = right.reduce((sum, value) => sum + value, 0) / right.length;
  let numerator = 0;
  let leftSquares = 0;
  let rightSquares = 0;
  for (let index = 0; index < left.length; index += 1) {
    const leftDelta = left[index] - leftAverage;
    const rightDelta = right[index] - rightAverage;
    numerator += leftDelta * rightDelta;
    leftSquares += leftDelta ** 2;
    rightSquares += rightDelta ** 2;
  }
  const denominator = Math.sqrt(leftSquares * rightSquares);
  return denominator > 0 ? numerator / denominator : null;
}

function endOfMonth(month) {
  const [year, monthNumber] = month.split("-").map(Number);
  return new Date(Date.UTC(year, monthNumber, 0)).toISOString().slice(0, 10);
}

function validateDestination(value, configuredHosts, errors) {
  const allowed = configuredHosts?.length ? configuredHosts : ["metasignalspro.com", "www.metasignalspro.com", "metamind.metasignalspro.com", "darwinex.com", "www.darwinex.com"];
  validateApprovedUrl(value, allowed, "destination", errors);
  if (/\.(zip|exe|ex5|mq5|pdf|csv)(?:$|[?#])/i.test(value)) errors.push("Product destination cannot be a direct download URL.");
}

function validateMedia(value, configuredHosts, errors) {
  if (!configuredHosts?.length) {
    errors.push("Media is present but no exact media host allowlist was configured.");
    return;
  }
  validateApprovedUrl(value, configuredHosts, "media", errors);
}

function validateApprovedUrl(value, hosts, label, errors) {
  try {
    const url = new URL(value);
    if (url.protocol !== "https:" || url.username || url.password || !hosts.includes(url.hostname.toLowerCase())) errors.push(`Invalid ${label} URL ${value}.`);
  } catch {
    errors.push(`Invalid ${label} URL ${value}.`);
  }
}

const forbiddenKey = /password|passwd|secret|token|api[_-]?key|authorization|cookie|dsn|prompt|reasoning|chain[_-]?of[_-]?thought|tool[_-]?payload|log|human[_-]?notes|operator|approved[_-]?by|variant[_-]?id|condition[_-]?id|run[_-]?id|artifact[_-]?id|series[_-]?id|mq5|source[_-]?(uri|path|hash)|manifest[_-]?uri|equity[_-]?curve[_-]?uri|risk[_-]?(percent|fraction)|magic[_-]?number|slot[_-]?name|robust[_-]?factor|edge[_-]?(?:factor|decay)|replacement[_-]?suitability/i;
const allowedForbiddenMatches = new Set([
  "public_notes",
  "source_point_count",
  "methodology",
  "methodologies",
  "methodology_id",
  "methodology_summary",
  "robust_factor",
  "robust_factor_distribution",
  "edge_factor"
]);

function scanForbiddenKeys(value, errors, path = "data") {
  if (Array.isArray(value)) return value.forEach((item, index) => scanForbiddenKeys(item, errors, `${path}[${index}]`));
  if (!value || typeof value !== "object") return;
  for (const [key, child] of Object.entries(value)) {
    if (forbiddenKey.test(key) && !allowedForbiddenMatches.has(key)) errors.push(`Forbidden public key ${path}.${key}.`);
    scanForbiddenKeys(child, errors, `${path}.${key}`);
  }
}

const forbiddenPublicValuePatterns = [
  { label: "filesystem path", pattern: /(?:\b[A-Za-z]:\\|\\\\[^\s]+\\|\/(?:Users|home|root|var|tmp|opt|srv)\/)/i },
  { label: "private storage URI", pattern: /\b(?:file|s3|cos|gs|azure):\/\//i },
  { label: "database or service URI", pattern: /\b(?:postgres(?:ql)?|mysql|redis|mongodb|ftp):\/\//i },
  { label: "signed or credential-bearing URL", pattern: /(?:[?&](?:x-amz-|q-sign-|signature|credential|token|api[_-]?key)=)/i },
  { label: "private network location", pattern: /\b(?:localhost|127(?:\.\d{1,3}){3}|10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})\b/i },
  { label: "internal identifier", pattern: /\b(?:variant|condition|run|artifact|series|component|decision|refresh)[_-][A-Za-z0-9_-]{4,}\b/i },
  { label: "source or executable filename", pattern: /\b[^\s/\\]+\.(?:mq5|ex5|set|ini|xml)\b/i },
  { label: "email address", pattern: /\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/i },
  { label: "seeded private canary", pattern: /\bcanary[-_:][A-Za-z0-9_-]+\b/i }
];

function scanForbiddenValues(value, errors, path = "data") {
  if (Array.isArray(value)) return value.forEach((item, index) => scanForbiddenValues(item, errors, `${path}[${index}]`));
  if (typeof value === "string") {
    if (/\bhttps?:\/\//i.test(value) && !/(?:\.destination\.href|\.media\.url)$/.test(path)) errors.push(`Forbidden public URL outside an approved link field in ${path}.`);
    for (const { label, pattern } of forbiddenPublicValuePatterns) {
      if (pattern.test(value)) errors.push(`Forbidden public ${label} in ${path}.`);
    }
    return;
  }
  if (!value || typeof value !== "object") return;
  for (const [key, child] of Object.entries(value)) scanForbiddenValues(child, errors, `${path}.${key}`);
}

function scanRetiredPublicBrand(value, errors, path = "data") {
  if (Array.isArray(value)) return value.forEach((item, index) => scanRetiredPublicBrand(item, errors, `${path}[${index}]`));
  if (typeof value === "string") {
    if (/\btiro\b/i.test(value)) errors.push(`Retired Tiro brand exposed in contract ${CONTRACT_VERSION} at ${path}.`);
    return;
  }
  if (!value || typeof value !== "object") return;
  for (const [key, child] of Object.entries(value)) scanRetiredPublicBrand(child, errors, `${path}.${key}`);
}

function validateCurve(value, ctx) {
  if (value.sampling.returned_point_count !== value.points.length) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "returned_point_count must match points length." });
  if (value.sampling.source_point_count < value.points.length) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "source_point_count cannot be less than returned points." });
  const shouldBeDownsampled = value.sampling.source_point_count > value.sampling.returned_point_count;
  if (value.sampling.downsampled !== shouldBeDownsampled) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "downsampled must agree with source and returned point counts." });
  if ((value.sampling.method === "lttb") !== value.sampling.downsampled) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "LTTB is required exactly when a curve is downsampled." });
  if (value.availability === "available" && (value.points.length < 2 || Math.abs(value.points[0]?.value - 100) > 0.0001)) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Available curves need at least two points and must begin at 100." });
  if (value.availability !== "available" && value.points.length) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Unavailable curves cannot contain points." });
  validateOrderedUnique(value.points, "date", ctx);
  let runningPeak = -Infinity;
  for (const point of value.points) {
    runningPeak = Math.max(runningPeak, point.value);
    const expectedDrawdown = runningPeak > 0 ? 100 * (runningPeak - point.value) / runningPeak : 0;
    if (!sameNumber(point.drawdown_pct, expectedDrawdown, 0.01)) ctx.addIssue({ code: z.ZodIssueCode.custom, message: `drawdown_pct is inconsistent at ${point.date}.` });
  }
}

function validateEvidence(value, ctx) {
  if (value.period.start > value.period.end) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Evidence period is reversed." });
  if (value.freshness === "delayed" && value.delay_minutes === null) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Delayed evidence requires delay_minutes." });
  if (value.freshness === "snapshot" && value.delay_minutes !== null) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Snapshot evidence must use null delay_minutes." });
  const periodEnd = Date.parse(`${value.period.end}T00:00:00Z`);
  const observedThrough = Date.parse(value.observed_through);
  const asOf = Date.parse(value.as_of);
  const calculatedAt = Date.parse(value.calculated_at);
  const staleAfter = Date.parse(value.stale_after);
  if (periodEnd > observedThrough || observedThrough > asOf || asOf > calculatedAt || calculatedAt >= staleAfter) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Evidence chronology must satisfy period.end <= observed_through <= as_of <= calculated_at < stale_after." });
  }
  if ((value.availability === "stale") !== (value.freshness === "stale")) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Evidence availability and freshness stale states must agree." });
  for (const point of value.curve.points) {
    if (point.date < value.period.start || point.date > value.period.end) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Curve point falls outside the evidence period." });
  }
  const startMonth = value.period.start.slice(0, 7);
  const endMonth = value.period.end.slice(0, 7);
  for (const point of value.monthly_returns.points) {
    if (point.month < startMonth || point.month > endMonth) ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Monthly return falls outside the evidence period." });
  }
  validateDerivedEvidenceMetrics(value, ctx);
}

function validateOrderedUnique(items, key, ctx) {
  for (let index = 1; index < items.length; index += 1) {
    if (items[index - 1][key] >= items[index][key]) ctx.addIssue({ code: z.ZodIssueCode.custom, message: `${key} values must be ascending and unique.` });
  }
}

function isValidDate(value) {
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

function isSafeText(value) {
  return !/[<>\u0000-\u0008\u000B\u000C\u000E-\u001F]/.test(value) && !/(?:password|secret|token|api[_-]?key)\s*[:=]/i.test(value);
}

function validateDerivedEvidenceMetrics(value, ctx) {
  const metricsValue = value.metrics;
  if (value.curve.availability === "available") {
    const first = value.curve.points[0];
    const last = value.curve.points.at(-1);
    const totalReturn = 100 * (last.value / first.value - 1);
    const elapsedDays = (Date.parse(`${last.date}T00:00:00Z`) - Date.parse(`${first.date}T00:00:00Z`)) / 86_400_000;
    requireMetricMatch(metricsValue.total_return_pct, totalReturn, "total_return_pct", ctx);
    if (["methodology_tiro_monthly_snapshot_v3", "methodology_tiro_monthly_snapshot_v4", SHARPE_METHODOLOGY_ID].includes(value.methodology_id)) {
      const expectedMaxDrawdown = Math.max(...value.curve.points.map((point) => point.drawdown_pct));
      requireMetricMatch(metricsValue.max_drawdown_pct, expectedMaxDrawdown, "max_drawdown_pct", ctx);
    }
    const expectedAnnualized = elapsedDays >= 365 && first.value > 0 && last.value > 0 && value.performance_basis.reinvestment === "included"
      ? 100 * ((last.value / first.value) ** (365.2425 / elapsedDays) - 1)
      : null;
    requireMetricMatch(metricsValue.annualized_return_pct, expectedAnnualized, "annualized_return_pct", ctx);
  } else {
    for (const key of ["total_return_pct", "annualized_return_pct"]) {
      if (metricsValue[key] !== null) ctx.addIssue({ code: z.ZodIssueCode.custom, message: `${key} requires an available published curve.` });
    }
  }
  const expectedReturnOverDrawdown = metricsValue.total_return_pct !== null && metricsValue.max_drawdown_pct > 0
    ? metricsValue.total_return_pct / metricsValue.max_drawdown_pct
    : null;
  requireMetricMatch(metricsValue.return_over_max_drawdown, expectedReturnOverDrawdown, "return_over_max_drawdown", ctx);
  const monthlyPoints = value.monthly_returns.points;
  const expectedPositiveMonths = monthlyPoints.length >= 12
    ? 100 * monthlyPoints.filter((point) => point.return_pct > 0).length / monthlyPoints.length
    : null;
  requireMetricMatch(metricsValue.positive_months_pct, expectedPositiveMonths, "positive_months_pct", ctx);
}

function requireMetricMatch(actual, expected, label, ctx) {
  if (!sameNumber(actual, expected, 0.02)) ctx.addIssue({ code: z.ZodIssueCode.custom, message: `${label} does not match the published evidence.` });
}

function percentOrNull(value) { return value === null || (value >= 0 && value <= 100); }
function unitIntervalOrNull(value) { return value === null || (value >= 0 && value <= 1); }
function roundForValidation(value, places) { const scale = 10 ** places; return Math.round((value + Number.EPSILON) * scale) / scale; }
function sameNumber(left, right, tolerance = 0.0001) { return left === right || (left !== null && right !== null && Math.abs(left - right) <= tolerance); }
function hasAtMostDecimals(value, places) { const scale = 10 ** places; return Math.abs(value * scale - Math.round(value * scale)) <= 1e-8; }
