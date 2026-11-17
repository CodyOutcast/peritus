import { createHash } from "node:crypto";

import { CONTRACT_VERSION, publicContentSha256, validateWebsitePublication } from "./publication_schema.mjs";
import { STRATEGY_FAMILIES } from "../strategy_family_classifier.mjs";
import {
  calculateAnnualizedSharpe,
  completeCalendarMonthlyReturns,
  monthlyReturnsWithinPeriod,
  SHARPE_METHODOLOGY_ASSUMPTION,
  SHARPE_METHODOLOGY_ID,
  SHARPE_METHODOLOGY_LIMITATION,
  SHARPE_METHODOLOGY_SUMMARY,
  SHARPE_RATIO_DEFINITION,
  SHARPE_RATIO_FORMULA,
  SHARPE_RATIO_MINIMUM_MONTHS,
  SHARPE_RATIO_PERIODS_PER_YEAR,
  SHARPE_RATIO_RISK_FREE_RATE_ANNUAL_PCT
} from "./sharpe_ratio.mjs";

const DAY_MS = 86_400_000;
const MAX_CARD_CURVE_POINTS = 500;
const PUBLIC_STRATEGY_CODE_LENGTH = 7;
const PUBLIC_STRATEGY_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
const REQUIRED_FOOTPRINT_KEYS = [
  "strategies_evaluated",
  "completed_backtest_runs",
  "test_months_analyzed",
  "correlation_pairs_analyzed"
];

export class PublicationBuildError extends Error {
  constructor(message, details = []) {
    super(message);
    this.name = "PublicationBuildError";
    this.details = details;
  }
}

export function buildRuntimeProjection(source, options = {}) {
  return buildRuntimePublication(source, options).projection;
}

export function buildRuntimePublication(source, options = {}) {
  if (!source || !Array.isArray(source.strategies)) throw new PublicationBuildError("A versioned operational publication source is required.");
  const builtAt = utcTimestamp(options.now || source.captured_at || new Date());
  const eligibleRows = source.strategies.filter(isEligibleStrategy);
  const suppressions = [];
  const rowsToPublish = [];
  const errors = [];

  for (const row of eligibleRows) {
    if (row.exceptional_suppression?.active) {
      const missing = suppressionMissingFields(row.exceptional_suppression);
      if (missing.length) errors.push(privateValidation(row.strategy_id, missing.map((field) => `exceptional_suppression.${field}`)));
      else suppressions.push({
        strategy_id: row.strategy_id,
        private_reason: row.exceptional_suppression.private_reason,
        approved_at: utcTimestamp(row.exceptional_suppression.approved_at),
        approved_by: row.exceptional_suppression.approved_by
      });
      continue;
    }
    const missing = automaticSourceMissingFields(row);
    if (missing.length) errors.push(privateValidation(row.strategy_id, missing));
    else rowsToPublish.push(row);
  }

  if (errors.length) {
    throw new PublicationBuildError(
      `Website publication draft is blocked because ${errors.length} eligible strategy record(s) lack canonical public projection inputs.`,
      errors
    );
  }

  rowsToPublish.sort(compareApprovedRows);
  const methodologyRecords = uniqueMethodologies(rowsToPublish);
  const methodologyById = new Map(methodologyRecords.map((item) => [item.id, item]));
  const monthlyReturnMethodologyId = uniqueMonthlyReturnMethodology(rowsToPublish);
  const strategies = rowsToPublish.map((row) => strategyEntry(row, methodologyById));
  const strategyByInternalId = new Map(rowsToPublish.map((row, index) => [row.strategy_id, strategies[index]]));
  const products = approvedProducts(source.products || [], strategyByInternalId);
  applyProductMappings(strategies, products);

  const correlations = correlationProjection(strategies, monthlyReturnMethodologyId, builtAt);
  applyCorrelationViews(strategies, correlations);

  const allEvidence = [
    ...strategies.map((entry) => entry.detail.evidence).filter(Boolean),
    ...products.flatMap((entry) => entry.detail.evidence)
  ];
  const footprint = validateFootprintInput(source.research_footprint);
  const dataAsOf = sourceDataTimestamp({ strategies, products, footprint, builtAt });
  const staleAfter = new Date(Date.parse(builtAt) + 7 * DAY_MS).toISOString();
  const overview = overviewProjection(strategies, products, correlations, allEvidence, footprint);
  const methodology = methodologyProjection(methodologyRecords);

  const draft = {
    publication: {
      publication_id: "pub_runtime_pending_00000000",
      contract_version: CONTRACT_VERSION,
      state: "draft",
      built_at: builtAt,
      approved_at: null,
      published_at: null,
      data_as_of: dataAsOf,
      stale_after: staleAfter,
      content_sha256: null,
      approved_by: null,
      status_before_stale: "current",
      monthly_return_methodology_id: monthlyReturnMethodologyId,
      private_manifest_sha256: null
    },
    overview,
    strategies,
    products,
    correlations,
    methodology
  };
  const contentHash = publicContentSha256(draft);
  const stamp = builtAt.replace(/[-:.TZ]/g, "").slice(0, 14);
  draft.publication.publication_id = `pub_runtime_${stamp}_${contentHash.slice(0, 12)}`;

  const privateManifest = {
    manifest_version: "website-publication-private-manifest-v1",
    publication_id: draft.publication.publication_id,
    source_version: source.source_version || "unknown",
    built_at: builtAt,
    eligibility: {
      eligible_count: eligibleRows.length,
      public_count: strategies.length,
      exceptional_suppression_count: suppressions.length,
      exceptional_suppressions: suppressions
    },
    research_footprint: structuredClone(source.footprint_provenance || [])
  };
  draft.publication.private_manifest_sha256 = privateManifestSha256(privateManifest);

  return {
    projection: validateWebsitePublication(draft, {
      destinationHosts: options.destinationHosts || [],
      mediaHosts: options.mediaHosts || []
    }),
    privateManifest
  };
}

export function isEligibleStrategy(row) {
  const status = String(row?.current_status || "").trim().toLowerCase();
  const family = String(row?.strategy_family || "").trim().toLowerCase();
  return Boolean(row)
    && !["candidate", "rejected"].includes(status)
    && !row.deleted_at
    && family !== "portfolio_ea"
    && !row.is_wrapper;
}

export function privateManifestSha256(manifest) {
  return createHash("sha256").update(JSON.stringify(manifest)).digest("hex");
}

function strategyEntry(row, methodologyById) {
  const metadata = automaticMetadata(row);
  const evidence = row.approved_evidence ? normalizeSharpeEvidence(row.approved_evidence) : null;
  const methodology = evidence ? methodologyById.get(evidence.methodology_id) : null;
  if (evidence && !methodology) {
    throw new PublicationBuildError("An approved evidence selection references missing approved methodology metadata.", [
      privateValidation(row.strategy_id, ["approved_methodology"])
    ]);
  }
  const stage = metadata.archived
    ? publicStage("archived", metadata.stage_as_of)
    : evidence
      ? publicStage("validated", metadata.stage_as_of)
      : publicStage("monitored", metadata.stage_as_of);
  const base = {
    slug: metadata.slug,
    name: metadata.name,
    kind: "individual_strategy",
    family: structuredClone(metadata.family),
    markets: structuredClone(metadata.markets),
    horizon: structuredClone(metadata.horizon),
    public_stage: stage,
    related_products: [],
    featured: Boolean(metadata.featured),
    display_order: Number(metadata.display_order),
    updated_at: utcTimestamp(metadata.updated_at),
    edge_factor: structuredClone(row.edge_factor || unavailableEdgeFactor()),
    correlation_summary: emptyCorrelationSummary()
  };
  return {
    card: {
      ...structuredClone(base),
      evidence: evidence ? evidenceSummary(evidence) : unavailableEvidence(),
      curve: evidence ? cardCurve(evidence.curve) : unavailableCurve()
    },
    detail: {
      ...structuredClone(base),
      evidence,
      public_notes: [],
      methodology: methodology ? { id: methodology.id, label: methodology.label, summary: methodology.summary } : null,
      correlation_peers: []
    },
    _internal_id: row.strategy_id
  };
}

function unavailableEdgeFactor() {
  return {
    recent_window_months: 3,
    long_term_window_months: 12,
    recent_profit_factor: null,
    long_term_profit_factor: null,
    value: null,
    status: "unavailable",
    updated_at: null
  };
}

function approvedProducts(sourceProducts, strategyByInternalId) {
  return sourceProducts.map((source) => {
    if (!source?.card || !source?.detail) throw new PublicationBuildError("Approved product source is incomplete.");
    const entry = normalizeSharpeProduct(source);
    const internalComponentIds = Array.isArray(source.component_strategy_ids) ? source.component_strategy_ids : [];
    if (internalComponentIds.length) {
      const publicEntries = internalComponentIds.map((id) => strategyByInternalId.get(id)).filter(Boolean);
      const publicStrategies = publicEntries.map((strategy) => ({
        slug: strategy.card.slug,
        name: strategy.card.name,
        family: strategy.card.family
      }));
      const familyDistribution = distribution(publicEntries.map((strategy) => strategy.card.family));
      const marketDistribution = distribution(publicEntries.map((strategy) => strategy.card.markets[0]).filter(Boolean));
      const productMarkets = mergeMarkets(publicEntries.flatMap((strategy) => strategy.card.markets));
      entry.card.construction.public_strategies = structuredClone(publicStrategies);
      entry.detail.construction.public_strategies = structuredClone(publicStrategies);
      entry.card.construction.public_strategy_count = publicStrategies.length;
      entry.detail.construction.public_strategy_count = publicStrategies.length;
      entry.card.construction.family_distribution = structuredClone(familyDistribution);
      entry.detail.construction.family_distribution = structuredClone(familyDistribution);
      entry.card.construction.market_distribution = structuredClone(marketDistribution);
      entry.detail.construction.market_distribution = structuredClone(marketDistribution);
      if (productMarkets.length) {
        entry.card.markets = structuredClone(productMarkets);
        entry.detail.markets = structuredClone(productMarkets);
      }
    }
    return entry;
  });
}

function normalizeSharpeProduct(source) {
  const entry = { card: structuredClone(source.card), detail: structuredClone(source.detail) };
  entry.detail.evidence = (entry.detail.evidence || []).map(normalizeSharpeEvidence);
  const primary = entry.detail.primary_evidence_id
    ? entry.detail.evidence.find((item) => item.evidence_id === entry.detail.primary_evidence_id)
    : null;
  entry.card.evidence = primary ? evidenceSummary(primary) : unavailableEvidence();
  entry.card.curve = primary ? cardCurve(primary.curve) : unavailableCurve();
  return entry;
}

function normalizeSharpeEvidence(value) {
  const evidence = structuredClone(value);
  const monthlyPoints = evidence.monthly_returns?.availability === "available"
    ? completeCalendarMonthlyReturns(evidence.period, evidence.monthly_returns.points)
    : [];
  if (evidence.monthly_returns) evidence.monthly_returns.points = monthlyPoints;
  evidence.metrics = metricsWithSharpe(evidence.metrics, monthlyPoints);
  evidence.metric_windows = (evidence.metric_windows || []).map((window) => ({
    ...window,
    metrics: metricsWithSharpe(window.metrics, monthlyReturnsWithinPeriod(monthlyPoints, window.period))
  }));
  evidence.methodology_id = SHARPE_METHODOLOGY_ID;
  evidence.methodology_summary = SHARPE_METHODOLOGY_SUMMARY;
  if (evidence.source?.provider === "tiro") evidence.source.provider = "metasignals_pro";
  if (typeof evidence.source?.label === "string") evidence.source.label = evidence.source.label.replace(/\bTiro\b/gi, "MetaMind");
  const assumption = "Sharpe ratio uses complete calendar-month net returns, a 0% annual risk-free rate, and sample standard deviation.";
  evidence.assumptions = [...new Set([...(evidence.assumptions || []).filter((item) => !/robust factor/i.test(item)), assumption, SHARPE_METHODOLOGY_ASSUMPTION])];
  return evidence;
}

function metricsWithSharpe(value, monthlyPoints) {
  const metrics = structuredClone(value || emptyMetrics());
  delete metrics.robust_factor;
  metrics.sharpe_ratio = calculateAnnualizedSharpe(monthlyPoints);
  metrics.positive_months_pct = monthlyPoints.length >= SHARPE_RATIO_MINIMUM_MONTHS
    ? 100 * monthlyPoints.filter((point) => point.return_pct > 0).length / monthlyPoints.length
    : null;
  return metrics;
}

function mergeMarkets(markets) {
  const byKey = new Map();
  for (const market of markets || []) {
    if (!market?.key || !market?.label) continue;
    const current = byKey.get(market.key) || { key: market.key, label: market.label, instruments: [] };
    current.instruments = [...new Set([...current.instruments, ...(market.instruments || [])])].sort();
    byKey.set(market.key, current);
  }
  return [...byKey.values()].sort((left, right) => left.key.localeCompare(right.key));
}

function numberKey(value) {
  if (value < 0) return `minus_${String(Math.abs(value)).replace(".", "_")}`;
  return String(value).replace(".", "_");
}

function applyProductMappings(strategies, products) {
  const strategyMap = new Map(strategies.map((entry) => [entry.card.slug, entry]));
  for (const product of products) {
    const productRef = { slug: product.card.slug, name: product.card.name, category: product.card.category };
    for (const strategyRef of product.card.construction.public_strategies) {
      const entry = strategyMap.get(strategyRef.slug);
      if (!entry) continue;
      entry.card.related_products.push(structuredClone(productRef));
      entry.detail.related_products.push(structuredClone(productRef));
      const stage = publicStage("used_in_product", product.card.updated_at.slice(0, 10));
      entry.card.public_stage = stage;
      entry.detail.public_stage = structuredClone(stage);
    }
  }
  for (const entry of strategies) {
    entry.card.related_products.sort((left, right) => left.name.localeCompare(right.name));
    entry.detail.related_products.sort((left, right) => left.name.localeCompare(right.name));
    delete entry._internal_id;
  }
}

function correlationProjection(strategies, methodologyId, builtAt) {
  const eligible = methodologyId
    ? strategies.filter((entry) => entry.detail.evidence?.monthly_returns?.availability === "available"
      && entry.detail.evidence.methodology_id === methodologyId)
    : [];
  const cells = [];
  for (let leftIndex = 0; leftIndex < eligible.length; leftIndex += 1) {
    for (let rightIndex = leftIndex + 1; rightIndex < eligible.length; rightIndex += 1) {
      const left = eligible[leftIndex];
      const right = eligible[rightIndex];
      const result = correlateMonthly(left.detail.evidence.monthly_returns.points, right.detail.evidence.monthly_returns.points);
      if (!result || result.common_month_count < 12) continue;
      const computedAt = latestTimestamp([left.detail.evidence.calculated_at, right.detail.evidence.calculated_at], builtAt);
      const overlapEnd = earliestDate([
        endOfMonth(result.end_month),
        evidenceObservedThroughDate(left.detail.evidence),
        evidenceObservedThroughDate(right.detail.evidence),
        builtAt.slice(0, 10)
      ]);
      cells.push({
        row_slug: left.card.slug,
        column_slug: right.card.slug,
        correlation: round(result.correlation, 4),
        common_month_count: result.common_month_count,
        overlap_start: `${result.start_month}-01`,
        overlap_end: overlapEnd,
        computed_at: computedAt
      });
    }
  }
  const values = cells.map((cell) => cell.correlation);
  const absolute = values.map(Math.abs).sort((a, b) => a - b);
  const expected = eligible.length * (eligible.length - 1) / 2;
  const computedAt = cells.length ? latestTimestamp(cells.map((cell) => cell.computed_at), builtAt) : builtAt;
  const dataThrough = cells.length
    ? cells.map((cell) => cell.overlap_end).sort().at(-1)
    : latestObservedThroughDate(eligible, builtAt.slice(0, 10));
  return {
    matrix_id: `matrix_runtime_${publicHash(eligible.map((entry) => entry.card.slug).join("|") || "empty").slice(0, 18)}`,
    method: "pearson_monthly_return",
    basis: "aligned_monthly_returns",
    series_policy: "approved_review_snapshot",
    minimum_common_months: 12,
    data_through: dataThrough,
    computed_at: computedAt,
    strategies: eligible.map((entry) => ({ slug: entry.card.slug, name: entry.card.name, family: entry.card.family, display_order: entry.card.display_order })),
    cells,
    summary: correlationSummary(eligible.length, cells),
    disclosure: "Correlation uses aligned approved monthly-return snapshots and does not predict future relationships."
  };
}

function evidenceObservedThroughDate(evidence) {
  return earliestDate([evidence.period.end, evidence.observed_through.slice(0, 10)]);
}

function latestObservedThroughDate(strategies, fallback) {
  const dates = strategies.map((entry) => evidenceObservedThroughDate(entry.detail.evidence)).filter(Boolean).sort();
  return earliestDate([dates.at(-1) || fallback, fallback]);
}

function earliestDate(values) {
  return values.filter(Boolean).sort()[0];
}

function applyCorrelationViews(strategies, correlations) {
  const entries = new Map(strategies.map((entry) => [entry.card.slug, entry]));
  for (const entry of strategies) {
    const peers = correlations.cells
      .filter((cell) => cell.row_slug === entry.card.slug || cell.column_slug === entry.card.slug)
      .map((cell) => {
        const peerSlug = cell.row_slug === entry.card.slug ? cell.column_slug : cell.row_slug;
        return {
          strategy_slug: peerSlug,
          strategy_name: entries.get(peerSlug).card.name,
          correlation: cell.correlation,
          common_month_count: cell.common_month_count,
          overlap_start: cell.overlap_start,
          overlap_end: cell.overlap_end,
          computed_at: cell.computed_at
        };
      })
      .sort((left, right) => Math.abs(right.correlation) - Math.abs(left.correlation) || left.strategy_slug.localeCompare(right.strategy_slug));
    const absolute = peers.map((peer) => Math.abs(peer.correlation));
    const summary = {
      available: peers.length > 0,
      peer_count: peers.length,
      average_abs_correlation: absolute.length ? round(average(absolute), 4) : null,
      max_abs_correlation: absolute.length ? Math.max(...absolute) : null,
      data_through: peers.length ? correlations.data_through : null
    };
    entry.card.correlation_summary = summary;
    entry.detail.correlation_summary = structuredClone(summary);
    entry.detail.correlation_peers = peers;
  }
}

function overviewProjection(strategies, products, correlations, evidenceRecords, footprint) {
  const strategyEvidence = strategies.map((entry) => entry.detail.evidence).filter(Boolean);
  const productEvidence = products.flatMap((entry) => entry.detail.evidence);
  const periods = evidenceRecords.map((item) => item.period);
  const asOf = evidenceRecords.map((item) => item.as_of).sort();
  return {
    strategy_summary: {
      published_count: strategies.length,
      used_in_product_count: strategies.filter((entry) => entry.card.public_stage.key === "used_in_product").length,
      with_approved_evidence_count: strategyEvidence.length,
      with_monthly_returns_count: strategyEvidence.filter((item) => item.monthly_returns.availability === "available").length,
      stages: distribution(strategies.map((entry) => entry.card.public_stage)),
      families: distribution(strategies.map((entry) => entry.card.family)),
      markets: distribution(strategies.flatMap((entry) => entry.card.markets)),
      horizons: distribution(strategies.map((entry) => entry.card.horizon)),
      evidence_modes: distribution(strategyEvidence.map((item) => evidenceModeValue(item.mode))),
      sharpe_ratio_distribution: buildSharpeRatioDistribution(strategies)
    },
    product_summary: {
      published_count: products.length,
      categories: distribution(products.map((entry) => ({ key: entry.card.category, label: entry.card.category_label }))),
      providers: distribution(products.map((entry) => entry.card.provider)),
      construction_kinds: distribution(products.map((entry) => ({ key: entry.card.construction.kind, label: entry.card.construction.label }))),
      markets: distribution(products.flatMap((entry) => entry.card.markets)),
      with_track_record_count: productEvidence.filter((item) => item.scope === "product_track_record").length * 2
    },
    correlation_summary: {
      eligible_strategy_count: correlations.strategies.length,
      expected_pair_count: correlations.summary.expected_pair_count,
      available_pair_count: correlations.cells.length,
      coverage_pct: correlations.summary.coverage_pct,
      average_abs_correlation: correlations.summary.average_abs_correlation,
      data_through: correlations.cells.length ? correlations.data_through : null
    },
    evidence_summary: {
      earliest_period_start: periods.length ? periods.map((item) => item.start).sort()[0] : null,
      latest_period_end: periods.length ? periods.map((item) => item.end).sort().at(-1) : null,
      latest_as_of: asOf.length ? asOf.at(-1) : null,
      published_curve_count: evidenceRecords.filter((item) => item.curve.availability === "available").length,
      published_monthly_series_count: evidenceRecords.filter((item) => item.monthly_returns.availability === "available").length
    },
    research_footprint: structuredClone(footprint),
    featured: {
      strategy_slugs: strategies.filter((entry) => entry.card.featured).map((entry) => entry.card.slug),
      product_slugs: products.filter((entry) => entry.card.featured).map((entry) => entry.card.slug)
    }
  };
}

export function buildSharpeRatioDistribution(strategies) {
  const buckets = [
    { key: "below_0", label: "Below 0", lower_bound_inclusive: null, upper_bound_exclusive: 0, count: 0 },
    { key: "0_to_0_5", label: "0 to under 0.5", lower_bound_inclusive: 0, upper_bound_exclusive: 0.5, count: 0 },
    { key: "0_5_to_1", label: "0.5 to under 1", lower_bound_inclusive: 0.5, upper_bound_exclusive: 1, count: 0 },
    { key: "1_to_1_5", label: "1 to under 1.5", lower_bound_inclusive: 1, upper_bound_exclusive: 1.5, count: 0 },
    { key: "1_5_to_2", label: "1.5 to under 2", lower_bound_inclusive: 1.5, upper_bound_exclusive: 2, count: 0 },
    { key: "2_to_3", label: "2 to under 3", lower_bound_inclusive: 2, upper_bound_exclusive: 3, count: 0 },
    { key: "3_plus", label: "3+", lower_bound_inclusive: 3, upper_bound_exclusive: null, count: 0 }
  ];
  const chartBins = Array.from({ length: 8 }, (_, index) => {
    const lower = -1 + index * 0.5;
    const upper = lower + 0.5;
    return {
      key: `${numberKey(lower)}_to_${numberKey(upper)}`,
      label: `${lower} to under ${upper}`,
      plot_value: round((lower + upper) / 2, 2),
      lower_bound_inclusive: lower,
      upper_bound_exclusive: upper,
      count: 0
    };
  });
  const underflow = { key: "below_minus_1", upper_bound_exclusive: -1, count: 0 };
  const overflow = { key: "3_plus", lower_bound_inclusive: 3, count: 0 };
  let computed = 0;
  for (const entry of strategies) {
    const metrics = entry?.detail?.evidence?.metrics;
    const sharpeRatio = metrics?.sharpe_ratio;
    if (!Number.isFinite(sharpeRatio)) continue;
    const bucket = buckets.find((item) => (item.lower_bound_inclusive === null || sharpeRatio >= item.lower_bound_inclusive)
      && (item.upper_bound_exclusive === null || sharpeRatio < item.upper_bound_exclusive));
    if (!bucket) continue;
    bucket.count += 1;
    if (sharpeRatio < -1) underflow.count += 1;
    else if (sharpeRatio >= 3) overflow.count += 1;
    else chartBins.find((item) => sharpeRatio >= item.lower_bound_inclusive && sharpeRatio < item.upper_bound_exclusive).count += 1;
    computed += 1;
  }
  for (const bucket of buckets) bucket.share_pct = computed ? round(100 * bucket.count / computed, 1) : 0;
  for (const bin of chartBins) bin.share_pct = computed ? round(100 * bin.count / computed, 1) : 0;
  underflow.share_pct = computed ? round(100 * underflow.count / computed, 1) : 0;
  overflow.share_pct = computed ? round(100 * overflow.count / computed, 1) : 0;
  return {
    label: "Annualized Sharpe ratio",
    formula: SHARPE_RATIO_FORMULA,
    definition: SHARPE_RATIO_DEFINITION,
    return_frequency: "monthly",
    annualization_factor: SHARPE_RATIO_PERIODS_PER_YEAR,
    risk_free_rate_annual_pct: SHARPE_RATIO_RISK_FREE_RATE_ANNUAL_PCT,
    minimum_month_count: SHARPE_RATIO_MINIMUM_MONTHS,
    population: "published_strategies",
    total_strategy_count: strategies.length,
    computed_strategy_count: computed,
    unavailable_strategy_count: strategies.length - computed,
    buckets,
    continuous_histogram: {
      scale: { min: -1, max: 3, tick_interval: 0.5 },
      bin_width: 0.5,
      share_denominator: "computed_strategies",
      bins: chartBins,
      underflow,
      overflow
    }
  };
}

function methodologyProjection(approvedMethodologies) {
  const metricDefinitions = [
    ["total_return_pct", "Total return", "percent", "context_only", "Percentage change across the normalized historical curve."],
    ["annualized_return_pct", "Annualized return", "percent", "context_only", "Compounded annualized change when at least one year of normalized curve data is available."],
    ["max_drawdown_pct", "Maximum drawdown", "percent", "lower_is_not_always_better", "Largest peak-to-trough drawdown on the published normalized historical curve."],
    ["profit_factor", "Profit factor", "ratio", "higher_is_not_always_better", "Gross historical profit divided by gross historical loss when available."],
    ["trade_count", "Trade count", "count", "context_only", "Number of trades represented by the selected historical evaluation."],
    ["sharpe_ratio", "Annualized Sharpe ratio", "ratio", "higher_is_not_always_better", SHARPE_RATIO_DEFINITION],
    ["win_rate_pct", "Win rate", "percent", "higher_is_not_always_better", "Percentage of evaluated trades that were profitable."],
    ["positive_months_pct", "Positive months", "percent", "context_only", "Share of published calendar months with a positive net return."],
    ["return_over_max_drawdown", "Return over drawdown", "ratio", "higher_is_not_always_better", "Total normalized return divided by maximum normalized drawdown."]
  ].map(([key, label, unit, direction, definition]) => ({ key, label, unit, direction, definition }));
  return {
    metric_definitions: metricDefinitions,
    evidence_mode_definitions: [
      { key: "backtest", label: "Backtest", definition: "Historical evaluation; not live performance." },
      { key: "simulated", label: "Simulated", definition: "Non-live model or environment that is not represented as a historical backtest." },
      { key: "paper", label: "Paper", definition: "Forward or paper operation without real capital." },
      { key: "live", label: "Live", definition: "Evidence sourced from actual product operation, subject to its stated delay and source." }
    ],
    correlation_definition: {
      method: "pearson_monthly_return",
      label: "Monthly-return correlation",
      definition: "Pearson correlation over aligned approved calendar-month return observations.",
      minimum_common_months: 12,
      interpretation: "Values describe historical similarity during the shared observation period.",
      limitation: "Observed correlation can change and does not guarantee future diversification."
    },
    methodologies: structuredClone(approvedMethodologies)
  };
}

function validateFootprintInput(value) {
  if (!Array.isArray(value)) throw new PublicationBuildError("The four required research-footprint metrics are unavailable.");
  const actual = value.map((item) => item?.key);
  if (REQUIRED_FOOTPRINT_KEYS.some((key, index) => actual[index] !== key)) {
    throw new PublicationBuildError("The required research-footprint metrics are missing or out of contract order.");
  }
  return value;
}

function uniqueMethodologies(rows) {
  const byId = new Map();
  for (const row of rows) {
    if (!row.approved_evidence) continue;
    const methodology = normalizeSharpeMethodology(row.approved_methodology);
    if (!methodology?.id) throw new PublicationBuildError("Approved evidence is missing its approved methodology.", [privateValidation(row.strategy_id, ["approved_methodology"])]);
    const existing = byId.get(methodology.id);
    if (existing && JSON.stringify(existing) !== JSON.stringify(methodology)) {
      throw new PublicationBuildError("Approved methodology metadata is inconsistent across evidence selections.");
    }
    byId.set(methodology.id, methodology);
  }
  return [...byId.values()].sort((left, right) => left.id.localeCompare(right.id));
}

function uniqueMonthlyReturnMethodology(rows) {
  const ids = new Set(rows
    .filter((row) => row.approved_evidence?.monthly_returns?.availability === "available")
    .map((row) => row.monthly_return_methodology_id ? SHARPE_METHODOLOGY_ID : null)
    .filter(Boolean));
  if (ids.size > 1) throw new PublicationBuildError("Approved monthly-return evidence uses more than one methodology.");
  if (rows.some((row) => row.approved_evidence?.monthly_returns?.availability === "available" && !row.monthly_return_methodology_id)) {
    throw new PublicationBuildError("Approved monthly-return evidence lacks an immutable methodology identifier.");
  }
  return ids.size ? SHARPE_METHODOLOGY_ID : null;
}

function normalizeSharpeMethodology(value) {
  if (!value?.id) return value;
  const methodology = structuredClone(value);
  methodology.id = SHARPE_METHODOLOGY_ID;
  methodology.label = "MetaMind monthly historical evaluation";
  methodology.summary = SHARPE_METHODOLOGY_SUMMARY;
  methodology.assumptions = [...new Set([...(methodology.assumptions || []).filter((item) => !/robust factor/i.test(item)), SHARPE_METHODOLOGY_ASSUMPTION])];
  methodology.limitations = [...new Set([...(methodology.limitations || []), SHARPE_METHODOLOGY_LIMITATION])];
  methodology.effective_from = "2026-09-24";
  return methodology;
}

function automaticSourceMissingFields(row) {
  const missing = [];
  if (!String(row?.public_slug || "").trim()) missing.push("public_identity.public_slug");
  if (!String(row?.strategy_id || "").trim()) missing.push("strategy.strategy_id");
  if (!STRATEGY_FAMILIES.includes(String(row?.strategy_family || "").trim())) missing.push("strategy.strategy_family");
  if (!String(row?.symbol || "").trim()) missing.push("strategy.symbol");
  if (!String(row?.timeframe || "").trim()) missing.push("strategy.timeframe");
  if (!row?.updated_at) missing.push("strategy.updated_at");
  return missing;
}

function automaticMetadata(row) {
  const override = row.public_metadata || {};
  const identity = publicStrategyIdentity(row);
  return {
    slug: identity.slug,
    name: identity.name,
    family: automaticTaxonomy(row.strategy_family),
    markets: Array.isArray(override.markets) && override.markets.length ? structuredClone(override.markets) : [automaticMarket(row.symbol)],
    horizon: override.horizon?.key && override.horizon?.label ? structuredClone(override.horizon) : automaticHorizon(row.timeframe),
    archived: override.archived ?? String(row.current_status || "").toLowerCase() === "retired",
    featured: Boolean(override.featured),
    display_order: Number.isInteger(Number(override.display_order)) ? Number(override.display_order) : 1000,
    stage_as_of: String(override.stage_as_of || row.updated_at).slice(0, 10),
    updated_at: utcTimestamp(override.updated_at || row.updated_at)
  };
}

/**
 * Build the only strategy identity allowed across the public website boundary.
 *
 * The code is derived from the stable internal ID, never from the proprietary
 * strategy name. Instrument and timeframe remain visible because they are
 * useful public conditions and are already allowlisted elsewhere in the API.
 */
export function publicStrategyIdentity(row) {
  const strategyId = String(row?.strategy_id || "").trim();
  const instrument = publicConditionPart(row?.symbol);
  const timeframe = publicConditionPart(row?.timeframe);
  if (!strategyId || !instrument || !timeframe) {
    throw new PublicationBuildError("A public strategy identity requires strategy_id, symbol, and timeframe.");
  }
  const code = publicStrategyCode(strategyId);
  return {
    code,
    slug: `s-${code.toLowerCase()}`,
    name: `${code}_${instrument}_${timeframe}`
  };
}

export function publicStrategyCode(strategyId) {
  const digest = createHash("sha256")
    .update(`tiro-public-strategy-v1|${String(strategyId || "").trim()}`)
    .digest();
  let accumulator = 0;
  let bitCount = 0;
  let output = "";
  for (const byte of digest) {
    accumulator = (accumulator << 8) | byte;
    bitCount += 8;
    while (bitCount >= 5 && output.length < PUBLIC_STRATEGY_CODE_LENGTH) {
      bitCount -= 5;
      output += PUBLIC_STRATEGY_CODE_ALPHABET[(accumulator >>> bitCount) & 31];
      accumulator &= (1 << bitCount) - 1;
    }
    if (output.length === PUBLIC_STRATEGY_CODE_LENGTH) return output;
  }
  throw new PublicationBuildError("Could not derive a public strategy code.");
}

function publicConditionPart(value) {
  return String(value || "").toUpperCase().trim().replace(/[^A-Z0-9].*$/, "");
}

function automaticTaxonomy(value) {
  const raw = String(value || "").trim();
  const key = slugValue(raw) || "systematic";
  const label = raw.replace(/[_-]+/g, " ").replace(/\b\w/g, (letter) => letter.toUpperCase()) || "Systematic";
  return { key, label };
}

function automaticMarket(value) {
  const instrument = String(value || "").toUpperCase().trim().replace(/[^A-Z0-9].*$/, "");
  if (/^(XAU|XAG)/.test(instrument)) return { key: "precious-metals", label: "Precious metals", instruments: [instrument] };
  if (/^(BTC|ETH)/.test(instrument)) return { key: "digital-assets", label: "Digital assets", instruments: [instrument] };
  if (/^(USTEC|US100|NAS100|US500|SPX500|US30|DE40|GER40|UK100|JP225)$/.test(instrument)) return { key: "equity-indices", label: "Equity indices", instruments: [instrument] };
  if (/^[A-Z]{6}$/.test(instrument)) return { key: "foreign-exchange", label: "Foreign exchange", instruments: [instrument] };
  return { key: "other-market", label: "Other market", instruments: instrument ? [instrument] : [] };
}

function automaticHorizon(value) {
  const timeframe = String(value || "").toUpperCase().trim();
  if (/^M\d+$/.test(timeframe)) return { key: "intraday", label: "Intraday" };
  if (/^H[1-4]$/.test(timeframe)) return { key: "short-term", label: "Short term" };
  if (/^(H(6|8|12)|D1)$/.test(timeframe)) return { key: "swing", label: "Swing" };
  if (/^(W1|MN1)$/.test(timeframe)) return { key: "long-term", label: "Long term" };
  return { key: "systematic", label: "Systematic" };
}

function suppressionMissingFields(value) {
  const missing = [];
  if (!String(value?.private_reason || "").trim()) missing.push("private_reason");
  if (!String(value?.approved_by || "").trim()) missing.push("approved_by");
  if (!value?.approved_at) missing.push("approved_at");
  return missing;
}

function privateValidation(strategyId, missingFields) {
  return { strategy_id: String(strategyId || "unknown"), missing_fields: missingFields };
}

function publicStage(key, asOf) {
  const labels = { validated: "Validated", used_in_product: "Used in product", monitored: "Monitored", archived: "Archived" };
  return { key, label: labels[key], as_of: String(asOf).slice(0, 10) };
}

function evidenceSummary(evidence) {
  return Object.fromEntries([
    "availability", "evidence_id", "mode", "freshness", "label", "period", "as_of", "delay_minutes", "metrics", "methodology_id", "disclosure"
  ].map((key) => [key, structuredClone(evidence[key])]));
}

function cardCurve(value) {
  const curve = structuredClone(value || unavailableCurve("insufficient_data"));
  if (curve.points.length <= MAX_CARD_CURVE_POINTS) return curve;
  const sampled = lttb(curve.points, MAX_CARD_CURVE_POINTS);
  curve.points = sampled;
  curve.sampling.returned_point_count = sampled.length;
  curve.sampling.downsampled = true;
  curve.sampling.method = "lttb";
  return curve;
}

function unavailableEvidence() {
  return {
    availability: "not_published",
    evidence_id: null,
    mode: null,
    freshness: null,
    label: null,
    period: null,
    as_of: null,
    delay_minutes: null,
    metrics: emptyMetrics(),
    methodology_id: null,
    disclosure: null
  };
}

function unavailableCurve(availability = "not_published") {
  return {
    availability,
    basis: "normalized_index",
    unit: "index_points",
    base_value: 100,
    sampling: { source_point_count: 0, returned_point_count: 0, downsampled: false, method: "none" },
    points: []
  };
}

function emptyMetrics() {
  return {
    total_return_pct: null,
    annualized_return_pct: null,
    max_drawdown_pct: null,
    profit_factor: null,
    trade_count: null,
    sharpe_ratio: null,
    win_rate_pct: null,
    positive_months_pct: null,
    return_over_max_drawdown: null
  };
}

function emptyCorrelationSummary() {
  return { available: false, peer_count: 0, average_abs_correlation: null, max_abs_correlation: null, data_through: null };
}

function distribution(items) {
  const buckets = new Map();
  for (const item of items || []) {
    if (!item?.key || !item?.label) continue;
    const current = buckets.get(item.key) || { key: item.key, label: item.label, count: 0 };
    current.count += 1;
    buckets.set(item.key, current);
  }
  const total = [...buckets.values()].reduce((sum, item) => sum + item.count, 0);
  return [...buckets.values()]
    .sort((left, right) => left.label.localeCompare(right.label) || left.key.localeCompare(right.key))
    .map((item) => ({ ...item, share_pct: total ? round(100 * item.count / total, 1) : 0 }));
}

function correlationSummary(strategyCount, cells) {
  const values = cells.map((item) => item.correlation);
  const absolute = values.map(Math.abs).sort((a, b) => a - b);
  const expected = strategyCount * (strategyCount - 1) / 2;
  return {
    strategy_count: strategyCount,
    expected_pair_count: expected,
    available_pair_count: cells.length,
    coverage_pct: expected ? round(100 * cells.length / expected, 1) : 0,
    average_correlation: values.length ? round(average(values), 4) : null,
    average_abs_correlation: absolute.length ? round(average(absolute), 4) : null,
    median_abs_correlation: absolute.length ? round(median(absolute), 4) : null,
    minimum_correlation: values.length ? Math.min(...values) : null,
    maximum_correlation: values.length ? Math.max(...values) : null
  };
}

function correlateMonthly(leftPoints = [], rightPoints = []) {
  const right = new Map(rightPoints.map((point) => [point.month, point.return_pct]));
  const aligned = leftPoints.filter((point) => right.has(point.month)).map((point) => ({ month: point.month, left: point.return_pct, right: right.get(point.month) }));
  if (aligned.length < 2) return null;
  const leftAverage = average(aligned.map((item) => item.left));
  const rightAverage = average(aligned.map((item) => item.right));
  let numerator = 0;
  let leftSquares = 0;
  let rightSquares = 0;
  for (const item of aligned) {
    const leftDelta = item.left - leftAverage;
    const rightDelta = item.right - rightAverage;
    numerator += leftDelta * rightDelta;
    leftSquares += leftDelta ** 2;
    rightSquares += rightDelta ** 2;
  }
  const denominator = Math.sqrt(leftSquares * rightSquares);
  if (!(denominator > 0)) return null;
  return {
    correlation: numerator / denominator,
    common_month_count: aligned.length,
    start_month: aligned[0].month,
    end_month: aligned.at(-1).month
  };
}

function lttb(points, threshold) {
  if (threshold >= points.length || threshold === 0) return points;
  const sampled = [points[0]];
  const bucketSize = (points.length - 2) / (threshold - 2);
  let anchor = 0;
  for (let bucket = 0; bucket < threshold - 2; bucket += 1) {
    const averageStart = Math.floor((bucket + 1) * bucketSize) + 1;
    const averageEnd = Math.min(Math.floor((bucket + 2) * bucketSize) + 1, points.length);
    const averageBucket = points.slice(averageStart, averageEnd);
    const averageX = averageBucket.length ? average(averageBucket.map((point) => Date.parse(`${point.date}T00:00:00Z`))) : Date.parse(`${points.at(-1).date}T00:00:00Z`);
    const averageY = averageBucket.length ? average(averageBucket.map((point) => point.value)) : points.at(-1).value;
    const rangeStart = Math.floor(bucket * bucketSize) + 1;
    const rangeEnd = Math.min(Math.floor((bucket + 1) * bucketSize) + 1, points.length - 1);
    const anchorPoint = points[anchor];
    const anchorX = Date.parse(`${anchorPoint.date}T00:00:00Z`);
    let selected = rangeStart;
    let maxArea = -1;
    for (let index = rangeStart; index < rangeEnd; index += 1) {
      const point = points[index];
      const pointX = Date.parse(`${point.date}T00:00:00Z`);
      const area = Math.abs((anchorX - averageX) * (point.value - anchorPoint.value) - (anchorX - pointX) * (averageY - anchorPoint.value));
      if (area > maxArea) { maxArea = area; selected = index; }
    }
    sampled.push(points[selected]);
    anchor = selected;
  }
  sampled.push(points.at(-1));
  return sampled;
}

function sourceDataTimestamp({ strategies, products, footprint, builtAt }) {
  const candidates = [
    ...strategies.map((entry) => entry.card.updated_at),
    ...strategies.map((entry) => entry.card.edge_factor.updated_at),
    ...strategies.map((entry) => entry.detail.evidence?.as_of),
    ...products.map((entry) => entry.card.updated_at),
    ...products.flatMap((entry) => entry.detail.evidence.map((item) => item.as_of)),
    ...footprint.map((item) => `${item.through}T23:59:59.999Z`)
  ];
  const builtTime = Date.parse(builtAt);
  const times = candidates.map(Date.parse).filter((value) => Number.isFinite(value) && value <= builtTime);
  return times.length ? new Date(Math.max(...times)).toISOString() : builtAt;
}

function evidenceModeValue(mode) {
  const labels = { backtest: "Backtest", simulated: "Simulated", paper: "Paper", live: "Live" };
  return { key: mode, label: labels[mode] || "Evidence" };
}

function compareApprovedRows(left, right) {
  const leftMetadata = automaticMetadata(left);
  const rightMetadata = automaticMetadata(right);
  return leftMetadata.display_order - rightMetadata.display_order
    || leftMetadata.slug.localeCompare(rightMetadata.slug);
}

function publicHash(value) { return createHash("sha256").update(String(value || "unknown")).digest("hex"); }
function slugValue(value) { return String(value || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 80).replace(/-+$/g, ""); }
function round(value, places = 6) { const scale = 10 ** places; return Math.round((value + Number.EPSILON) * scale) / scale; }
function average(values) { return values.reduce((sum, value) => sum + value, 0) / values.length; }
function median(sortedValues) { const middle = Math.floor(sortedValues.length / 2); return sortedValues.length % 2 ? sortedValues[middle] : (sortedValues[middle - 1] + sortedValues[middle]) / 2; }
function endOfMonth(month) { const [year, monthNumber] = month.split("-").map(Number); return new Date(Date.UTC(year, monthNumber, 0)).toISOString().slice(0, 10); }
function utcTimestamp(value) { const date = value instanceof Date ? value : new Date(value); if (Number.isNaN(date.getTime())) throw new Error("Invalid publication timestamp."); return date.toISOString(); }
function latestTimestamp(values, fallback) { const times = values.map(Date.parse).filter(Number.isFinite); return times.length ? new Date(Math.max(...times)).toISOString() : fallback; }
