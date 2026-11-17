import { conditionResearchEligibilitySql } from "../strategy_results.mjs";
import { usableAssetPoolSql } from "./asset_exploitation_policy.mjs";
import { createHash } from "node:crypto";

export function crossConditionAdaptationClaimId(condition) {
  const key = [condition.strategy_id, String(condition.asset).toUpperCase()].join("|");
  return `cross_adaptation_asset_${createHash("sha256").update(key).digest("hex").slice(0,32)}`;
}

// Atomic and compatible with historical strategy-wide claims. An old claim
// with no recoverable target stays conservatively spent for every asset.
export const claimCrossConditionAdaptationSql = `
  INSERT INTO workflow_event(event_id,strategy_id,variant_id,state,status,payload_json)
  SELECT $1,$2,$3,$4,$5,$6::jsonb WHERE NOT EXISTS (
    SELECT 1 FROM workflow_event e
    LEFT JOIN strategy_condition original ON original.condition_id=e.payload_json->>'condition_id'
    WHERE e.strategy_id=$2 AND e.state='autonomous_loop.cross_condition_adaptation'
      AND (COALESCE(NULLIF(e.payload_json->>'target_asset',''),original.asset) IS NULL
        OR upper(COALESCE(NULLIF(e.payload_json->>'target_asset',''),original.asset))=upper($6::jsonb->>'target_asset'))
  ) ON CONFLICT(event_id) DO NOTHING RETURNING event_id
`;
// Uses existing condition evidence, variant limits and durable workflow events.
// One attempt per hypothesis/target asset; the total variant cap still applies.
export const crossConditionAdaptationQuery = `
  WITH usable_pool AS MATERIALIZED (${usableAssetPoolSql}),
  spent_targets AS MATERIALIZED (
    SELECT e.strategy_id, upper(COALESCE(NULLIF(e.payload_json->>'target_asset',''),original.asset)) AS asset
    FROM workflow_event e
    LEFT JOIN strategy_condition original ON original.condition_id=e.payload_json->>'condition_id'
    WHERE e.state='autonomous_loop.cross_condition_adaptation'
      OR (e.state='autonomous_loop.refinement' AND e.payload_json->>'stage'='cross_condition_adaptation')
  ),
  recent_failed_targets AS MATERIALIZED (
    SELECT e.strategy_id,e.payload_json->>'condition_id' AS condition_id FROM workflow_event e
    WHERE e.state='autonomous_loop.refinement' AND e.status='failed'
      AND e.created_at >= now() - ($3 * interval '1 hour')
  )
  SELECT sc.*, s.name AS strategy_name, s.current_status AS lifecycle_status,
    sv.strategy_family, COALESCE(sv.research_metadata_json->'parameter_manifest',sv.parameter_manifest_json) AS parameter_manifest_json, sv.backbone_filter_manifest_json,
    sv.mq5_sha256, COALESCE(sv.research_source_sha256,sv.source_verified_sha256) AS source_verified_sha256, COALESCE(sv.research_metadata_json->'source_verification',sv.source_verification_json) AS source_verification_json,
    COALESCE(pool.usable_strategies,0) AS target_usable_strategies,
    jsonb_build_object('condition_id', peer.condition_id, 'asset', peer.asset,
      'timeframe', peer.timeframe, 'status', peer.status,
      'broad_metrics', peer.broad_metrics_json,
      'in_sample_metrics', peer.in_sample_metrics_json,
      'parameters', peer.default_parameters_json->'inputs') AS adaptation_peer
  FROM strategy_condition sc
  JOIN strategy s ON s.strategy_id = sc.strategy_id
  JOIN strategy_variant sv ON sv.variant_id = sc.variant_id AND sv.strategy_id = sc.strategy_id
  LEFT JOIN usable_pool pool ON pool.asset=upper(sc.asset)
  JOIN LATERAL (
    SELECT p.* FROM strategy_condition p
    WHERE p.strategy_id = sc.strategy_id AND p.variant_id = sc.variant_id
      AND p.asset <> sc.asset
      AND p.status IN ('optimized_passed', 'forward_passed', 'stored_for_review')
      AND p.broad_profit_factor >= $1 AND p.broad_trade_count >= $2
      AND p.in_sample_profit_factor >= $5 AND p.in_sample_trade_count >= $6
      AND COALESCE(NULLIF(p.in_sample_metrics_json->>'relative_drawdown_pct','')::numeric,0) <= $7
    ORDER BY CASE p.status WHEN 'stored_for_review' THEN 0 WHEN 'forward_passed' THEN 1 ELSE 2 END,
      p.in_sample_robust_factor DESC NULLS LAST, p.condition_id
    LIMIT 1
  ) peer ON true
  WHERE sc.status = 'rejected' AND (${conditionResearchEligibilitySql})
    AND sc.broad_profit_factor IS NOT NULL AND sc.broad_trade_count IS NOT NULL
    AND ((sc.broad_profit_factor >= 0.8 AND sc.broad_trade_count >= GREATEST(30, CEIL($2 * 0.1)))
      OR (sc.broad_profit_factor = 0 AND sc.broad_trade_count = 0
        AND sc.broad_metrics_json->>'profit_factor' = '0'
        AND sc.broad_metrics_json->>'trade_count' = '0'))
    AND sc.in_sample_profit_factor IS NULL AND sc.forward_profit_factor IS NULL
    AND COALESCE(sc.parameter_search_plan_json, '{}'::jsonb) = '{}'::jsonb
    AND COALESCE(sv.research_source_sha256,sv.source_verified_sha256) = COALESCE(sv.research_source_sha256,NULLIF(sv.mq5_sha256,''),sv.source_verified_sha256)
    AND COALESCE(sv.research_metadata_json->'source_verification',sv.source_verification_json)->>'approved' = 'true'
    AND ($8::integer IS NULL OR $8 < 1 OR NOT EXISTS (
      SELECT 1 FROM strategy_variant used WHERE used.strategy_id=sc.strategy_id
        AND COALESCE(substring(used.variant_id FROM '(?i)V([0-9]+)$')::integer,0) >= $8
    ))
    AND NOT EXISTS (SELECT 1 FROM spent_targets spent WHERE spent.strategy_id=sc.strategy_id
      AND (spent.asset IS NULL OR spent.asset=upper(sc.asset)))
    AND NOT EXISTS (SELECT 1 FROM recent_failed_targets failed WHERE failed.strategy_id=sc.strategy_id
      AND failed.condition_id=sc.condition_id)
  ORDER BY (sc.broad_profit_factor / sqrt(1.0+COALESCE(pool.usable_strategies,0))) DESC,
    peer.in_sample_robust_factor DESC NULLS LAST, sc.updated_at, sc.condition_id
  LIMIT $4
`;
