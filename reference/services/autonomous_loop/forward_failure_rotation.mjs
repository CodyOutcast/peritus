import { canonicalStrategyFamily } from "../strategy_family_classifier.mjs";

export const FORWARD_FAILURE_MIN_HYPOTHESES = 5;
export const FORWARD_FAILURE_COOLDOWN_MS = 24 * 60 * 60 * 1000;

// Read actual economic decisions, excluding technical failures and orchestration copies.
// Root identity keeps sibling variants together even if their later metadata changes.
export const forwardFailureEvidenceSql = `
  SELECT upper(sc.asset) AS asset, upper(sc.timeframe) AS timeframe,
    COALESCE(NULLIF(sv.strategy_family, ''), s.strategy_family) AS strategy_family,
    w.strategy_id, COALESCE(root.alpha_core_hash, NULLIF(s.alpha_core_hash, ''),
      NULLIF(sv.alpha_core_hash, '')) AS alpha_core_hash,
    w.created_at AS completed_at, w.payload_json->>'outcome' AS outcome
  FROM workflow_event w
  JOIN strategy_condition sc ON sc.condition_id=w.payload_json->>'condition_id'
    AND sc.strategy_id=w.strategy_id
  JOIN strategy s ON s.strategy_id=w.strategy_id
  LEFT JOIN strategy_variant sv ON sv.variant_id=w.variant_id AND sv.strategy_id=w.strategy_id
  LEFT JOIN LATERAL (
    SELECT NULLIF(v.alpha_core_hash, '') AS alpha_core_hash FROM strategy_variant v
    WHERE v.strategy_id=w.strategy_id AND v.parent_variant_id IS NULL
    ORDER BY v.created_at, v.variant_id LIMIT 1
  ) root ON true
  WHERE w.created_at >= now() - ($1::integer * interval '1 day')
    AND w.state='autonomous_loop.condition_forward_test' AND w.status='completed'
    AND w.payload_json->>'outcome' IN ('forward_passed', 'rejected')
  ORDER BY w.created_at DESC, w.event_id DESC
`;

export function summarizeForwardFailureEvidence(rows, nowMs = Date.now()) {
  const cells = new Map();
  const sorted = rows.slice().sort((a, b) => Date.parse(b.completed_at) - Date.parse(a.completed_at));
  for (const row of sorted) {
    const family = canonicalStrategyFamily(row.strategy_family);
    const at = Date.parse(row.completed_at);
    if (!family || !row.asset || !row.timeframe || !row.strategy_id || !Number.isFinite(at)
      || at > nowMs || !["forward_passed", "rejected"].includes(row.outcome)) continue;
    const cellId = [row.asset.toUpperCase(), row.timeframe.toUpperCase(), family].join("|");
    const hypotheses = cells.get(cellId) || new Map();
    cells.set(cellId, hypotheses);
    const identity = row.alpha_core_hash ? `core:${row.alpha_core_hash}` : `strategy:${row.strategy_id}`;
    if (!hypotheses.has(identity)) hypotheses.set(identity, { outcome: row.outcome, at });
  }
  return new Map([...cells].map(([cellId, hypotheses]) => {
    const recent = [...hypotheses.values()].slice(0, FORWARD_FAILURE_MIN_HYPOTHESES);
    const failures = recent.filter(row => row.outcome === "rejected").length;
    const until = recent.length === FORWARD_FAILURE_MIN_HYPOTHESES && failures === recent.length
      ? recent[0].at + FORWARD_FAILURE_COOLDOWN_MS : null;
    return [cellId, {
      distinct_hypotheses: recent.length, rejected: failures,
      passed: recent.length - failures,
      cooldown_until: until && until > nowMs ? new Date(until).toISOString() : null
    }];
  }));
}
