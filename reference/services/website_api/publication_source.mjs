import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";

import pg from "pg";
import { operatorMetricWindow, percentagePoints } from "../performance_metrics.mjs";
import {
  calculateAnnualizedSharpe,
  completeCalendarMonthlyReturns,
  PUBLIC_MONTHLY_RETURN_SOURCE_METHOD,
  SHARPE_METHODOLOGY_ASSUMPTION,
  SHARPE_METHODOLOGY_ID,
  SHARPE_METHODOLOGY_LIMITATION,
  SHARPE_METHODOLOGY_SUMMARY
} from "./sharpe_ratio.mjs";

export const PUBLICATION_SOURCE_VERSION = "website-publication-source-v12";
export const FOOTPRINT_SOURCE_VERSION = "website-research-footprint-v3";

export const STRATEGY_SOURCE_QUERY = `
  SELECT
    s.strategy_id,
    NULLIF(btrim(s.name), '') AS canonical_name,
    CASE WHEN s.research_stopped AND s.current_status IN ('rejected','retired') THEN s.current_status
      ELSE COALESCE(condition.result_status,s.current_status) END AS current_status,
    s.strategy_family,
    s.deleted_at,
    s.updated_at,
    identity.public_slug,
    product_identity.public_slug AS product_public_slug,
    scope.is_wrapper,
    COALESCE(NULLIF(condition.asset, ''), NULLIF(variant.intended_asset, ''), NULLIF(latest_run.symbol, '')) AS symbol,
    COALESCE(NULLIF(condition.timeframe, ''), NULLIF(variant.intended_timeframe, ''), NULLIF(latest_run.timeframe, '')) AS timeframe,
    CASE WHEN metadata.strategy_id IS NULL THEN NULL ELSE jsonb_build_object(
      'name', metadata.public_name,
      'family', jsonb_build_object('key', metadata.family_key, 'label', metadata.family_label),
      'markets', metadata.markets_json,
      'horizon', jsonb_build_object('key', metadata.horizon_key, 'label', metadata.horizon_label),
      'archived', metadata.archived,
      'featured', metadata.featured,
      'display_order', metadata.display_order,
      'stage_as_of', metadata.stage_as_of,
      'approved_at', metadata.approved_at,
      'approved_by', metadata.approved_by,
      'updated_at', metadata.updated_at
    ) END AS public_metadata,
    selection.evidence_json AS approved_evidence,
    selection.methodology_json AS approved_methodology,
    selection.monthly_return_methodology_id,
    monthly_series.from_date AS series_from_date,
    monthly_series.to_date AS series_to_date,
    monthly_series.return_method AS series_return_method,
    monthly_series.monthly_returns_json,
    monthly_series.updated_at AS series_updated_at,
    COALESCE(
      CASE WHEN condition.status = 'stored_for_review' THEN final_metric.profit_factor END,
      weekly.full_window_profit_factor,
      metric.profit_factor,
      final_metric.profit_factor,
      condition.forward_profit_factor,
      condition.in_sample_profit_factor,
      condition.broad_profit_factor
    ) AS profit_factor,
    COALESCE(
      CASE WHEN condition.status = 'stored_for_review' THEN final_metric.trade_count END,
      weekly.full_window_trade_count,
      metric.trade_count,
      final_metric.trade_count,
      condition.forward_trade_count,
      condition.in_sample_trade_count,
      condition.broad_trade_count
    ) AS trade_count,
    COALESCE(
      NULLIF(weekly.full_window_metrics_json, '{}'::jsonb),
      metric.metrics_json,
      condition.forward_metrics_json,
      condition.in_sample_metrics_json,
      condition.broad_metrics_json,
      '{}'::jsonb
    ) AS metrics_json,
    weekly.recent_3m_profit_factor,
    weekly.recent_3m_trade_count,
    weekly.recent_3m_metrics_json,
    weekly.recent_12m_profit_factor,
    weekly.recent_12m_trade_count,
    weekly.recent_12m_metrics_json,
    weekly.created_at AS weekly_metrics_updated_at,
    latest_run.from_date AS run_from_date,
    latest_run.to_date AS run_to_date,
    latest_run.completed_at AS run_completed_at,
    CASE WHEN suppression.strategy_id IS NULL THEN NULL ELSE jsonb_build_object(
      'active', suppression.active,
      'private_reason', suppression.private_reason,
      'approved_at', suppression.approved_at,
      'approved_by', suppression.approved_by
    ) END AS exceptional_suppression
  FROM strategy AS s
  LEFT JOIN website_strategy_public_identity AS identity ON identity.strategy_id = s.strategy_id
  LEFT JOIN website_product_public_identity AS product_identity ON product_identity.portfolio_strategy_id = s.strategy_id
  LEFT JOIN website_strategy_public_metadata AS metadata ON metadata.strategy_id = s.strategy_id
  LEFT JOIN website_strategy_evidence_selection AS selection ON selection.strategy_id = s.strategy_id
  LEFT JOIN website_exceptional_strategy_suppression AS suppression ON suppression.strategy_id = s.strategy_id
  CROSS JOIN LATERAL (
    SELECT lower(btrim(s.strategy_family))='portfolio_ea' OR EXISTS (
      SELECT 1 FROM portfolio_ea_component component WHERE component.portfolio_strategy_id=s.strategy_id
    ) AS is_wrapper
  ) scope
  LEFT JOIN LATERAL (
    SELECT v.*
    FROM strategy_variant AS v
    WHERE v.strategy_id = s.strategy_id
    ORDER BY (v.variant_id = COALESCE((SELECT variant_id FROM strategy_condition WHERE condition_id=selection.selected_condition_id),s.current_variant_id)) DESC NULLS LAST, v.created_at DESC
    LIMIT 1
  ) AS candidate_variant ON true
  LEFT JOIN LATERAL (
    SELECT c.*
    FROM strategy_condition AS c
    WHERE c.strategy_id = s.strategy_id
      AND NOT scope.is_wrapper
      AND (selection.selected_condition_id IS NULL OR c.condition_id=selection.selected_condition_id)
      AND (
        c.status IN ('stored_for_review', 'forward_passed', 'optimized_passed', 'broad_approved', 'broad_candidate')
        OR candidate_variant.variant_id IS NULL
        OR c.variant_id = candidate_variant.variant_id
        OR c.variant_id IS NULL
      )
    ORDER BY
      CASE WHEN c.result_selected AND c.result_status IN ('active','standby','under_review','watchlist') THEN 0 ELSE 1 END,
      CASE WHEN c.result_selected THEN CASE c.result_status WHEN 'active' THEN 0 WHEN 'standby' THEN 1 WHEN 'under_review' THEN 2 WHEN 'watchlist' THEN 3 ELSE 4 END ELSE 4 END,
      CASE c.status
        WHEN 'stored_for_review' THEN 5
        WHEN 'forward_passed' THEN 4
        WHEN 'optimized_passed' THEN 3
        WHEN 'broad_approved' THEN 2
        WHEN 'broad_candidate' THEN 1
        ELSE 0
      END DESC,
      (c.variant_id = candidate_variant.variant_id) DESC NULLS LAST,
      c.updated_at DESC
    LIMIT 1
  ) AS condition ON true
  LEFT JOIN strategy_variant AS variant ON variant.strategy_id=s.strategy_id
    AND variant.variant_id=CASE WHEN condition.condition_id IS NOT NULL THEN condition.variant_id ELSE candidate_variant.variant_id END
  LEFT JOIN LATERAL (
    SELECT
      CASE WHEN raw.profit_factor_text ~ '^[+-]?[0-9]+([.][0-9]+)?$' THEN raw.profit_factor_text::numeric END AS profit_factor,
      CASE WHEN raw.trade_count_text ~ '^[+-]?[0-9]+([.][0-9]+)?$' THEN ROUND(raw.trade_count_text::numeric)::int END AS trade_count
    FROM (
      SELECT
        condition.final_reoptimization_metrics_json->>'profit_factor' AS profit_factor_text,
        COALESCE(
          condition.final_reoptimization_metrics_json->>'trade_count',
          condition.final_reoptimization_metrics_json->>'total_trades',
          condition.final_reoptimization_metrics_json->>'deal_count'
        ) AS trade_count_text
    ) raw
  ) AS final_metric ON true
  LEFT JOIN strategy_monthly_return_series AS monthly_series ON monthly_series.strategy_id = s.strategy_id
    AND monthly_series.condition_id IS NOT DISTINCT FROM condition.condition_id
  LEFT JOIN LATERAL (
    SELECT r.run_id, r.symbol, r.timeframe, r.from_date, r.to_date, r.completed_at
    FROM run AS r
    WHERE r.strategy_id = s.strategy_id
      AND r.status = 'completed'
      AND (scope.is_wrapper OR (
        (NULLIF(COALESCE(condition.asset,variant.intended_asset),'') IS NULL OR r.symbol=COALESCE(condition.asset,variant.intended_asset))
        AND (NULLIF(COALESCE(condition.timeframe,variant.intended_timeframe),'') IS NULL OR r.timeframe=COALESCE(condition.timeframe,variant.intended_timeframe))))
      AND r.run_type <> 'manual_fixture'
      AND (variant.variant_id IS NULL OR r.variant_id = variant.variant_id)
      AND EXISTS (
        SELECT 1
        FROM metric_snapshot run_metric
        WHERE run_metric.run_id = r.run_id
      )
    ORDER BY
      CASE
        WHEN condition.status = 'stored_for_review'
          AND r.run_id = monthly_series.source_run_id
          AND EXISTS (
            SELECT 1
            FROM artifact equity_source
            WHERE equity_source.run_id = r.run_id
              AND equity_source.kind = 'parsed_mt5_report'
              AND lower(equity_source.uri) LIKE '%equity_curve.json%'
          )
          THEN -2
        WHEN condition.status = 'stored_for_review'
          AND EXISTS (
            SELECT 1
            FROM artifact equity_source
            WHERE equity_source.run_id = r.run_id
              AND equity_source.kind = 'parsed_mt5_report'
              AND lower(equity_source.uri) LIKE '%equity_curve.json%'
          )
          THEN -1
        ELSE 0
      END,
      CASE
        WHEN r.from_date <= DATE '2020-01-01' AND r.to_date >= CURRENT_DATE THEN 0
        WHEN r.from_date <= DATE '2020-01-01' THEN 1
        ELSE 2
      END,
      COALESCE(r.completed_at, r.created_at) DESC
    LIMIT 1
  ) AS latest_run ON true
  LEFT JOIN LATERAL (
    SELECT m.profit_factor, m.trade_count, m.metrics_json
    FROM metric_snapshot AS m
    WHERE m.strategy_id = s.strategy_id
      AND m.run_id=latest_run.run_id
      AND (variant.variant_id IS NULL OR m.variant_id = variant.variant_id)
    ORDER BY
      (m.run_id = latest_run.run_id) DESC NULLS LAST,
      CASE WHEN m.window_label IN ('full', 'full_window', '2020-now', '2020_to_now') THEN 0 ELSE 1 END,
      m.created_at DESC
    LIMIT 1
  ) AS metric ON true
  LEFT JOIN LATERAL (
    SELECT w.*
    FROM weekly_metric_snapshot AS w
    WHERE w.strategy_id = s.strategy_id
      AND w.condition_id IS NOT DISTINCT FROM condition.condition_id
      AND (variant.variant_id IS NULL OR w.variant_id = variant.variant_id)
    ORDER BY w.created_at DESC
    LIMIT 1
  ) AS weekly ON true
  ORDER BY s.strategy_id
`;

export const PORTFOLIO_COMPONENT_SOURCE_QUERY = `
  SELECT portfolio_strategy_id, component_strategy_id
  FROM portfolio_ea_component
  WHERE enabled = true
  ORDER BY portfolio_strategy_id, display_order, component_strategy_id
`;

const INDIVIDUAL_STRATEGY_PREDICATE = `
  lower(btrim(s.strategy_family)) <> 'portfolio_ea'
  AND NOT EXISTS (
    SELECT 1
    FROM portfolio_ea_component AS component
    WHERE component.portfolio_strategy_id = s.strategy_id
  )
`;

export const FOOTPRINT_QUERIES = Object.freeze({
  strategies_evaluated: `
    SELECT count(DISTINCT r.strategy_id)::integer AS raw_value
    FROM run AS r
    JOIN strategy AS s USING (strategy_id)
    WHERE r.status = 'completed'
      AND r.run_type <> 'manual_fixture'
      AND COALESCE(r.completed_at, r.created_at) < $1::timestamptz
      AND ${INDIVIDUAL_STRATEGY_PREDICATE}
  `,
  completed_backtest_runs: `
    SELECT count(DISTINCT r.run_id)::integer AS raw_value
    FROM run AS r
    JOIN strategy AS s USING (strategy_id)
    WHERE r.status = 'completed'
      AND r.run_type <> 'manual_fixture'
      AND COALESCE(r.completed_at, r.created_at) < $1::timestamptz
      AND ${INDIVIDUAL_STRATEGY_PREDICATE}
  `,
  test_months_analyzed: `
    SELECT COALESCE(sum(
      (
        date_part('year', age(date_trunc('month', r.to_date), date_trunc('month', r.from_date))) * 12
        + date_part('month', age(date_trunc('month', r.to_date), date_trunc('month', r.from_date)))
        + 1
      )::integer
    ), 0)::integer AS raw_value
    FROM run AS r
    JOIN strategy AS s USING (strategy_id)
    WHERE r.status = 'completed'
      AND r.run_type <> 'manual_fixture'
      AND COALESCE(r.completed_at, r.created_at) < $1::timestamptz
      AND ${INDIVIDUAL_STRATEGY_PREDICATE}
  `,
  correlation_pairs_analyzed: `
    SELECT count(*)::integer AS raw_value
    FROM strategy_monthly_return_correlation AS correlation
    JOIN strategy_monthly_return_series AS series_a ON series_a.series_id = correlation.series_a_id
    JOIN strategy_monthly_return_series AS series_b ON series_b.series_id = correlation.series_b_id
    WHERE GREATEST(series_a.created_at, series_b.created_at) < $1::timestamptz
      AND correlation.common_month_count >= 2
      AND correlation.correlation IS NOT NULL
  `
});

const FOOTPRINT_DEFINITIONS = Object.freeze([
  {
    key: "strategies_evaluated",
    label: "Strategies tested",
    unit: "strategies",
    precision: "exact",
    definition: "Distinct individual strategies with at least one completed historical evaluation."
  },
  {
    key: "completed_backtest_runs",
    label: "Completed evaluation runs",
    unit: "runs",
    precision: "nearest_100",
    definition: "Completed historical evaluation runs recorded by MetaMind."
  },
  {
    key: "test_months_analyzed",
    label: "Test-months analyzed",
    unit: "months",
    precision: "nearest_1000",
    definition: "Calendar-month spans summed across completed evaluation runs."
  },
  {
    key: "correlation_pairs_analyzed",
    label: "Correlation pairs analyzed",
    unit: "pairs",
    precision: "nearest_100",
    definition: "Completed unordered strategy-pair correlation calculations meeting the source minimum-data rule."
  }
]);

const PRECISION_STEP = Object.freeze({ exact: 1, nearest_10: 10, nearest_100: 100, nearest_1000: 1000 });

export async function loadOperationalPublicationSource(options = {}) {
  const workspaceRoot = resolve(options.workspaceRoot || process.env.TIRO_WORKSPACE_ROOT || join(import.meta.dirname, "..", ".."));
  loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));
  if (!process.env.POSTGRES_DSN?.trim()) throw new Error("POSTGRES_DSN is not configured for the private website publisher.");

  const now = utcTimestamp(options.now || new Date());
  const client = options.client || new pg.Client(postgresClientConfig(process.env.POSTGRES_DSN));
  const ownsClient = !options.client;
  if (ownsClient) await client.connect();
  try {
    await ensureWebsitePublicIdentities(client);
    await client.query("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY");
    try {
      const strategyResult = await client.query(STRATEGY_SOURCE_QUERY);
      const componentResult = await client.query(PORTFOLIO_COMPONENT_SOURCE_QUERY);
      const footprint = await calculateResearchFootprint(client, { now });
      await client.query("COMMIT");
      const strategies = strategyResult.rows.map((row) => normalizeSourceRow(row, now));
      return {
        source_version: PUBLICATION_SOURCE_VERSION,
        captured_at: now,
        strategies,
        products: automaticPortfolioProducts(strategies, componentResult.rows),
        research_footprint: footprint.public_metrics,
        footprint_provenance: footprint.provenance
      };
    } catch (error) {
      await client.query("ROLLBACK");
      throw error;
    }
  } finally {
    if (ownsClient) await client.end();
  }
}

export async function ensureWebsitePublicIdentities(client) {
  await client.query("BEGIN");
  try {
    const source = await client.query(`
      SELECT
        s.strategy_id,
        COALESCE(NULLIF(btrim(s.name), ''), NULLIF(btrim(v.strategy_name), '')) AS canonical_name,
        lower(btrim(COALESCE(s.strategy_family, ''))) = 'portfolio_ea'
          OR EXISTS (
            SELECT 1 FROM portfolio_ea_component component
            WHERE component.portfolio_strategy_id = s.strategy_id
          ) AS is_product
      FROM strategy s
      LEFT JOIN LATERAL (
        SELECT strategy_name
        FROM strategy_variant
        WHERE strategy_id = s.strategy_id
        ORDER BY (variant_id = s.current_variant_id) DESC NULLS LAST, created_at DESC
        LIMIT 1
      ) v ON true
      WHERE s.current_status NOT IN ('candidate', 'rejected')
        AND s.deleted_at IS NULL
      ORDER BY s.strategy_id
    `);
    const [strategyIdentities, productIdentities] = await Promise.all([
      client.query("SELECT strategy_id AS source_id, public_slug FROM website_strategy_public_identity"),
      client.query("SELECT portfolio_strategy_id AS source_id, public_slug FROM website_product_public_identity")
    ]);
    await allocatePublicIdentities(client, source.rows.filter((row) => !row.is_product), strategyIdentities.rows, {
      table: "website_strategy_public_identity",
      idColumn: "strategy_id",
      fallback: "strategy"
    });
    await allocatePublicIdentities(client, source.rows.filter((row) => row.is_product), productIdentities.rows, {
      table: "website_product_public_identity",
      idColumn: "portfolio_strategy_id",
      fallback: "portfolio"
    });
    await client.query("COMMIT");
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  }
}

export async function calculateResearchFootprint(client, { now = new Date() } = {}) {
  const calculatedAt = utcTimestamp(now);
  const exclusiveCutoff = footprintExclusiveCutoff(calculatedAt);
  const through = new Date(Date.parse(exclusiveCutoff) - 1).toISOString().slice(0, 10);
  const publicMetrics = [];
  const provenance = [];

  for (const definition of FOOTPRINT_DEFINITIONS) {
    const query = FOOTPRINT_QUERIES[definition.key];
    const result = await client.query(query, [exclusiveCutoff]);
    const rawValue = Number(result.rows[0]?.raw_value);
    if (!Number.isSafeInteger(rawValue) || rawValue < 0) throw new Error(`Research footprint source returned an invalid value for ${definition.key}.`);
    if (definition.precision !== "exact" && rawValue > 0 && rawValue < 10) throw new Error(`Research footprint private cohort is too small to publish for ${definition.key}.`);
    const roundedValue = roundHalfUp(rawValue, PRECISION_STEP[definition.precision]);
    publicMetrics.push({
      ...definition,
      value: roundedValue,
      through,
      window: "cumulative"
    });
    provenance.push({
      key: definition.key,
      source_version: FOOTPRINT_SOURCE_VERSION,
      query_sha256: sha256(query),
      raw_value: rawValue,
      public_value: roundedValue,
      precision: definition.precision,
      exclusive_cutoff: exclusiveCutoff,
      through,
      calculated_at: calculatedAt
    });
  }
  return { public_metrics: publicMetrics, provenance };
}

export function footprintExclusiveCutoff(now = new Date()) {
  const date = new Date(now);
  if (Number.isNaN(date.getTime())) throw new Error("Invalid website publication cutoff time.");
  return new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate() - 1)).toISOString();
}

export function roundHalfUp(value, step) {
  if (!Number.isSafeInteger(value) || value < 0 || !Number.isSafeInteger(step) || step < 1) throw new Error("Invalid research-footprint rounding input.");
  return Math.floor((value + step / 2) / step) * step;
}

function normalizeSourceRow(row, now) {
  const publicSlug = String(row.public_slug || "");
  const automatic = buildAutomaticPublicationEvidence(row, publicationEvidenceSlug(row), now);
  return {
    strategy_id: String(row.strategy_id || ""),
    public_slug: publicSlug,
    product_public_slug: String(row.product_public_slug || ""),
    canonical_name: String(row.canonical_name || ""),
    current_status: String(row.current_status || ""),
    strategy_family: String(row.strategy_family || ""),
    symbol: String(row.symbol || ""),
    timeframe: String(row.timeframe || ""),
    deleted_at: row.deleted_at ? utcTimestamp(row.deleted_at) : null,
    updated_at: utcTimestamp(row.updated_at),
    is_wrapper: Boolean(row.is_wrapper),
    public_metadata: row.public_metadata || null,
    approved_evidence: row.approved_evidence || automatic.evidence,
    approved_methodology: row.approved_methodology || automatic.methodology,
    monthly_return_methodology_id: row.monthly_return_methodology_id || automatic.monthly_return_methodology_id,
    edge_factor: buildAutomaticEdgeFactor(row),
    exceptional_suppression: row.exceptional_suppression || null
  };
}

export function publicationEvidenceSlug(row) {
  return String((row?.is_wrapper ? row?.product_public_slug : row?.public_slug) || "");
}

export function buildAutomaticEdgeFactor(row) {
  const recent = nonNegativeNumber(row?.recent_3m_profit_factor);
  const longTerm = nonNegativeNumber(row?.recent_12m_profit_factor);
  const updatedAt = row?.weekly_metrics_updated_at ? utcTimestamp(row.weekly_metrics_updated_at) : null;
  if (recent === null || longTerm === null || longTerm <= 0) {
    return {
      recent_window_months: 3,
      long_term_window_months: 12,
      recent_profit_factor: recent,
      long_term_profit_factor: longTerm,
      value: null,
      status: "unavailable",
      updated_at: updatedAt
    };
  }
  return {
    recent_window_months: 3,
    long_term_window_months: 12,
    recent_profit_factor: recent,
    long_term_profit_factor: longTerm,
    value: round(recent / longTerm, 6),
    status: "available",
    updated_at: updatedAt
  };
}

export function buildAutomaticPublicationEvidence(row, publicSlug, now) {
  const rawMonthlyPoints = normalizeMonthlyPoints(row.monthly_returns_json, row.series_return_method);
  if (!publicSlug || !rawMonthlyPoints.length || !row.series_from_date || !row.series_to_date || !row.series_updated_at) {
    return { evidence: null, methodology: null, monthly_return_methodology_id: null };
  }
  const period = { start: datePart(row.series_from_date), end: datePart(row.series_to_date) };
  const observedMonthlyPoints = rawMonthlyPoints.filter((point) => point.month >= period.start.slice(0, 7) && point.month <= period.end.slice(0, 7));
  if (!observedMonthlyPoints.length) return { evidence: null, methodology: null, monthly_return_methodology_id: null };
  const monthlyPoints = completeCalendarMonthlyReturns(period, observedMonthlyPoints);
  const curvePoints = normalizedCurveFromMonthly(period.start, period.end, monthlyPoints);
  const metrics = publicMetrics(row, curvePoints, monthlyPoints);
  const methodology = automaticMethodology(period.start);
  const sourceUpdatedAt = utcTimestamp(row.series_updated_at);
  const calculatedAt = new Date(Math.max(Date.parse(sourceUpdatedAt), Date.parse(`${period.end}T00:00:00.000Z`))).toISOString();
  const staleAfter = new Date(Date.parse(calculatedAt) + 365 * 86_400_000).toISOString();
  const evidence = {
    availability: "available",
    evidence_id: `evidence_${sha256(`${publicSlug}|${calculatedAt}`).slice(0, 24)}`,
    mode: "backtest",
    freshness: "snapshot",
    label: "Historical evaluation",
    period,
    as_of: calculatedAt,
    observed_through: `${period.end}T00:00:00.000Z`,
    calculated_at: calculatedAt,
    stale_after: staleAfter,
    delay_minutes: null,
    scope: "strategy",
    source: { provider: "metasignals_pro", label: "MetaMind historical evaluation" },
    benchmark: null,
    performance_basis: {
      return_basis: "net",
      fees: "unknown",
      costs: "unknown",
      reinvestment: "included",
      currency: null,
      leverage_note: null
    },
    metrics,
    metric_windows: [{ key: "full", label: "Full evaluation period", period, metrics: structuredClone(metrics) }],
    curve: {
      availability: "available",
      basis: "normalized_index",
      unit: "index_points",
      base_value: 100,
      sampling: { source_point_count: curvePoints.length, returned_point_count: curvePoints.length, downsampled: false, method: "none" },
      points: curvePoints
    },
    monthly_returns: { availability: "available", unit: "percent", method: "monthly_net_return", points: monthlyPoints },
    methodology_id: methodology.id,
    methodology_summary: methodology.summary,
    assumptions: ["Stored fractional monthly returns are converted to percentage points, then compounded into a normalized curve beginning at 100.", SHARPE_METHODOLOGY_ASSUMPTION],
    disclosure: "Historical evaluation is not live performance and does not predict future results."
  };
  return { evidence, methodology, monthly_return_methodology_id: methodology.id };
}

function automaticMethodology() {
  return {
    id: SHARPE_METHODOLOGY_ID,
    label: "MetaMind monthly historical evaluation",
    evidence_mode: "backtest",
    summary: SHARPE_METHODOLOGY_SUMMARY,
    return_basis: "net",
    fees: "unknown",
    costs: "unknown",
    reinvestment: "included",
    data_frequency: "monthly",
    curve_basis: "normalized_index",
    assumptions: ["The canonical stored fractional monthly return is multiplied by 100 for public percentage points before compounding; maximum drawdown is the largest drawdown on that normalized curve.", SHARPE_METHODOLOGY_ASSUMPTION],
    limitations: ["Historical results do not predict future outcomes.", SHARPE_METHODOLOGY_LIMITATION],
    disclosure: "Historical evaluation is provided for context and is not investment advice.",
    effective_from: "2026-09-24"
  };
}

function normalizeMonthlyPoints(value, returnMethod) {
  if (!Array.isArray(value) || String(returnMethod || "").trim().toLowerCase() !== PUBLIC_MONTHLY_RETURN_SOURCE_METHOD) return [];
  const byMonth = new Map();
  for (const item of value) {
    const verified = verifyPublicMonthlyPoint(item);
    if (!verified || byMonth.has(verified.month)) return [];
    byMonth.set(verified.month, verified.return_pct);
  }
  return [...byMonth.entries()].sort(([left], [right]) => left.localeCompare(right)).map(([month, return_pct]) => ({ month, return_pct }));
}

function verifyPublicMonthlyPoint(item) {
  if (!item || typeof item !== "object") return null;
  const month = String(item.month || "").match(/^(\d{4}-(?:0[1-9]|1[0-2]))(?:-\d{2})?$/)?.[1];
  const startBalance = finiteNumber(item.start_balance);
  const endBalance = finiteNumber(item.end_balance);
  const netPnl = finiteNumber(item.net_pnl);
  const storedReturn = finiteNumber(item.return);
  const pointCount = nonNegativeInteger(item.point_count);
  if (!month || startBalance === null || startBalance === 0 || endBalance === null || netPnl === null || storedReturn === null || !pointCount) return null;
  const expectedNetPnl = round(endBalance - startBalance, 2);
  const expectedReturn = round((endBalance - startBalance) / startBalance, 8);
  if (Math.abs(netPnl - expectedNetPnl) > 1e-8 || Math.abs(storedReturn - expectedReturn) > 1e-8) return null;
  return { month, return_pct: round(storedReturn * 100, 8) };
}

function normalizedCurveFromMonthly(periodStart, periodEnd, monthlyPoints) {
  let value = 100;
  let peak = 100;
  const points = [{ date: periodStart, value: 100, drawdown_pct: 0 }];
  for (const point of monthlyPoints) {
    value *= 1 + point.return_pct / 100;
    peak = Math.max(peak, value);
    const date = endOfMonth(point.month) > periodEnd ? periodEnd : endOfMonth(point.month);
    const normalized = round(value, 6);
    const drawdown = peak > 0 ? 100 * (peak - value) / peak : 0;
    if (date === points.at(-1).date) points[points.length - 1] = { date, value: normalized, drawdown_pct: round(drawdown, 6) };
    else points.push({ date, value: normalized, drawdown_pct: round(drawdown, 6) });
  }
  if (periodEnd > points.at(-1).date) {
    points.push({ ...points.at(-1), date: periodEnd });
  }
  return points;
}

function publicMetrics(row, curvePoints, monthlyPoints) {
  const operatorMetrics = operatorMetricWindow({
    profitFactor: row.profit_factor,
    tradeCount: row.trade_count,
    metrics: row.metrics_json
  });
  const first = curvePoints[0];
  const last = curvePoints.at(-1);
  const totalReturn = round(100 * (last.value / first.value - 1), 6);
  const maxDrawdown = Math.max(...curvePoints.map((point) => point.drawdown_pct));
  const elapsedDays = (Date.parse(`${last.date}T00:00:00Z`) - Date.parse(`${first.date}T00:00:00Z`)) / 86_400_000;
  return {
    total_return_pct: totalReturn,
    annualized_return_pct: elapsedDays >= 365 && last.value > 0 ? 100 * ((last.value / first.value) ** (365.2425 / elapsedDays) - 1) : null,
    max_drawdown_pct: maxDrawdown,
    profit_factor: nonNegativeNumber(operatorMetrics.profit_factor),
    trade_count: nonNegativeInteger(operatorMetrics.trade_count),
    sharpe_ratio: calculateAnnualizedSharpe(monthlyPoints),
    win_rate_pct: roundNullable(percentagePoints(operatorMetrics.win_rate), 6),
    positive_months_pct: monthlyPoints.length >= 12 ? 100 * monthlyPoints.filter((point) => point.return_pct > 0).length / monthlyPoints.length : null,
    return_over_max_drawdown: maxDrawdown > 0 ? totalReturn / maxDrawdown : null
  };
}

function automaticPortfolioProducts(strategies, componentRows) {
  const rowsById = new Map(strategies.map((row) => [row.strategy_id, row]));
  const componentsByPortfolio = new Map();
  for (const component of componentRows) {
    const list = componentsByPortfolio.get(component.portfolio_strategy_id) || [];
    list.push(String(component.component_strategy_id));
    componentsByPortfolio.set(component.portfolio_strategy_id, list);
  }
  return strategies.filter((row) => row.is_wrapper && !row.deleted_at && !["candidate", "rejected"].includes(row.current_status.toLowerCase())).map((row, index) => {
    const componentIds = componentsByPortfolio.get(row.strategy_id) || [];
    const componentRowsValue = componentIds.map((id) => rowsById.get(id)).filter(Boolean);
    const markets = uniqueTaxonomies(componentRowsValue.map((item) => automaticMarket(item.symbol)));
    const evidence = row.approved_evidence ? { ...structuredClone(row.approved_evidence), scope: "product_track_record" } : null;
    const classification = publicProductClassification(componentIds.length);
    const base = {
      slug: row.product_public_slug || row.public_slug,
      name: row.public_metadata?.name || row.canonical_name,
      ...classification,
      public_summary: "A monitored MetaMind multi-strategy portfolio system.",
      markets: markets.length ? markets : [{ key: "multi-market", label: "Multi-market", instruments: [] }],
      availability: { key: "monitoring", label: "Monitoring", as_of: row.updated_at.slice(0, 10) },
      destination: null,
      media: null,
      construction: {
        kind: "portfolio_system",
        label: "Portfolio system",
        total_strategy_count: componentIds.length,
        public_strategy_count: 0,
        public_strategies: [],
        family_distribution: [],
        market_distribution: []
      },
      featured: false,
      display_order: 10_000 + index,
      updated_at: row.updated_at
    };
    return {
      card: { ...structuredClone(base), evidence: evidence ? evidenceSummary(evidence) : unavailableEvidence(), curve: evidence ? structuredClone(evidence.curve) : unavailableCurve() },
      detail: { ...structuredClone(base), evidence: evidence ? [evidence] : [], primary_evidence_id: evidence?.evidence_id || null, public_notes: [], correlation: null },
      component_strategy_ids: componentIds
    };
  }).filter((product) => product.card.slug && product.card.name);
}

export function publicProductClassification(componentCount) {
  return componentCount >= 10
    ? { category: "darwinex_portfolio", category_label: "Darwinex portfolio", provider: { key: "darwinex", label: "Darwinex" } }
    : { category: "expert_advisor", category_label: "Expert Advisor", provider: { key: "metasignals_pro", label: "MetaSignals Pro" } };
}

function evidenceSummary(value) {
  return Object.fromEntries(["availability", "evidence_id", "mode", "freshness", "label", "period", "as_of", "delay_minutes", "metrics", "methodology_id", "disclosure"].map((key) => [key, structuredClone(value[key])]));
}

function unavailableEvidence() {
  return {
    availability: "not_published", evidence_id: null, mode: null, freshness: null, label: null, period: null, as_of: null, delay_minutes: null,
    metrics: { total_return_pct: null, annualized_return_pct: null, max_drawdown_pct: null, profit_factor: null, trade_count: null, sharpe_ratio: null, win_rate_pct: null, positive_months_pct: null, return_over_max_drawdown: null },
    methodology_id: null, disclosure: null
  };
}

function unavailableCurve() {
  return { availability: "not_published", basis: "normalized_index", unit: "index_points", base_value: 100, sampling: { source_point_count: 0, returned_point_count: 0, downsampled: false, method: "none" }, points: [] };
}

function automaticMarket(symbol) {
  const instrument = normalizeInstrument(symbol);
  if (!instrument) return { key: "multi-market", label: "Multi-market", instruments: [] };
  if (/^(XAU|XAG)/.test(instrument)) return { key: "precious-metals", label: "Precious metals", instruments: [instrument] };
  if (/^(BTC|ETH)/.test(instrument)) return { key: "digital-assets", label: "Digital assets", instruments: [instrument] };
  if (/^(USTEC|US100|NAS100|US500|SPX500|US30|DE40|GER40|UK100|JP225)$/.test(instrument)) return { key: "equity-indices", label: "Equity indices", instruments: [instrument] };
  if (/^[A-Z]{6}$/.test(instrument)) return { key: "foreign-exchange", label: "Foreign exchange", instruments: [instrument] };
  return { key: "other-market", label: "Other market", instruments: [instrument] };
}

function uniqueTaxonomies(values) {
  const byKey = new Map();
  for (const value of values) {
    if (!value) continue;
    const current = byKey.get(value.key) || { ...value, instruments: [] };
    current.instruments = [...new Set([...current.instruments, ...(value.instruments || [])])].sort();
    byKey.set(value.key, current);
  }
  return [...byKey.values()].sort((left, right) => left.key.localeCompare(right.key));
}

async function allocatePublicIdentities(client, sourceRows, existingRows, config) {
  const existingById = new Map(existingRows.map((row) => [String(row.source_id), String(row.public_slug)]));
  const occupied = new Set(existingRows.map((row) => String(row.public_slug)));
  for (const row of sourceRows) {
    const sourceId = String(row.strategy_id);
    if (existingById.has(sourceId)) continue;
    const base = slugify(row.canonical_name || config.fallback) || config.fallback;
    let publicSlug = base;
    if (occupied.has(publicSlug)) publicSlug = withSlugSuffix(base, sha256(sourceId).slice(0, 8));
    const result = await client.query(
      `INSERT INTO ${config.table} (${config.idColumn}, public_slug) VALUES ($1, $2) ON CONFLICT DO NOTHING RETURNING public_slug`,
      [sourceId, publicSlug]
    );
    if (!result.rowCount) {
      const current = await client.query(`SELECT public_slug FROM ${config.table} WHERE ${config.idColumn} = $1`, [sourceId]);
      if (!current.rowCount) {
        publicSlug = withSlugSuffix(base, sha256(`${sourceId}|public`).slice(0, 12));
        await client.query(`INSERT INTO ${config.table} (${config.idColumn}, public_slug) VALUES ($1, $2) ON CONFLICT (${config.idColumn}) DO NOTHING`, [sourceId, publicSlug]);
      }
    }
    occupied.add(publicSlug);
  }
}

function slugify(value) {
  const slugValue = String(value || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 80).replace(/-+$/g, "");
  return slugValue.length >= 3 ? slugValue : "";
}

function withSlugSuffix(base, suffix) {
  return `${base.slice(0, Math.max(3, 79 - suffix.length)).replace(/-+$/g, "")}-${suffix}`;
}

function normalizeInstrument(value) { return String(value || "").toUpperCase().trim().replace(/[^A-Z0-9].*$/, ""); }
function finiteNumber(value) { if (value === null || value === undefined || value === "") return null; const number = Number(value); return Number.isFinite(number) ? number : null; }
function nonNegativeNumber(value) { const number = finiteNumber(value); return number !== null && number >= 0 ? number : null; }
function nonNegativeInteger(value) { const number = finiteNumber(value); return number !== null && number >= 0 ? Math.round(number) : null; }
export function datePart(value) {
  const direct = String(value || "").trim().match(/^(\d{4}-\d{2}-\d{2})/);
  if (!(value instanceof Date) && direct) return direct[1];
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  // node-postgres materializes DATE as local midnight. UTC serialization can
  // subtract a calendar day in positive-offset time zones, so retain the local
  // calendar components for Date objects originating from DATE columns.
  if (value instanceof Date) {
    return `${String(date.getFullYear()).padStart(4, "0")}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
  }
  return date.toISOString().slice(0, 10);
}
function endOfMonth(month) { const [year, monthNumber] = month.split("-").map(Number); return new Date(Date.UTC(year, monthNumber, 0)).toISOString().slice(0, 10); }
function round(value, places) { const scale = 10 ** places; return Math.round((value + Number.EPSILON) * scale) / scale; }
function roundNullable(value, places) { return value === null ? null : round(value, places); }

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  for (const raw of readFileSync(path, "utf8").split(/\r?\n/)) {
    const match = raw.trim().match(/^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/);
    if (!match || process.env[match[1]] !== undefined) continue;
    let value = match[2].trim();
    const quote = value[0];
    if ((quote === '"' || quote === "'") && value.endsWith(quote)) value = value.slice(1, -1);
    process.env[match[1]] = value;
  }
}

function postgresClientConfig(dsn) {
  const trimmed = String(dsn || "").trim();
  if (/^postgres(?:ql)?:\/\//i.test(trimmed)) {
    return { connectionString: trimmed, ssl: sslConfig(trimmed), connectionTimeoutMillis: 10_000 };
  }
  const body = trimmed.replace(/^pgsql:\/\//i, "").replace(/^pgsql:/i, "").replace(/^postgres(?:ql)?:/i, "");
  const values = {};
  for (const part of body.split(";")) {
    const index = part.indexOf("=");
    if (index > 0) values[part.slice(0, index).trim().toLowerCase()] = part.slice(index + 1).trim();
  }
  return {
    host: values.host,
    port: Number(values.port || 5432),
    database: values.dbname || values.database,
    user: values.user || values.username,
    password: values.password,
    ssl: sslConfig(trimmed),
    connectionTimeoutMillis: 10_000
  };
}

function sslConfig(dsn) {
  return /sslmode=(require|verify-ca|verify-full)|ssl=true/i.test(dsn) ? { rejectUnauthorized: false } : undefined;
}

function utcTimestamp(value) {
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) throw new Error("Invalid source timestamp.");
  return date.toISOString();
}

function sha256(value) {
  return createHash("sha256").update(String(value)).digest("hex");
}
