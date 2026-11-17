// Mature evaluations retain priority. Speculative work shares its opportunities
// with fresh invention; maintenance and restarts cannot reset the rotation.
export const RESEARCH_SCHEDULING_VERSION = "bounded_speculation_v1";
export const MAX_SPECULATIVE_BEFORE_FRESH = 3;
export const REFINEMENT_RECOVERY_VERSION = "source_bound_recovery_v1";

export function freshResearchDue(state, nowMs = Date.now()) {
  const rotation = state.research_opportunity_rotation;
  if (rotation) return Number(rotation.speculative_since_fresh || 0) >= MAX_SPECULATIVE_BEFORE_FRESH;
  // Upgrade existing workers without perpetuating an already starved queue.
  const last = state.search_recent_allocations?.at(-1)?.selected_at;
  return Boolean(last && nowMs - Date.parse(last) >= 6 * 3600000);
}

export function recordResearchOpportunity(state, kind, at) {
  if (!["rejected_near_miss_refinement", "fresh_candidate_broad_characterization"].includes(kind)) return;
  const rotation = state.research_opportunity_rotation ||= { version: RESEARCH_SCHEDULING_VERSION, speculative_since_fresh: 0 };
  if (kind === "fresh_candidate_broad_characterization") {
    rotation.speculative_since_fresh = 0;
    rotation.last_fresh_at = at;
  } else {
    rotation.speculative_since_fresh = Number(rotation.speculative_since_fresh || 0) + 1;
  }
}

// Alias/parameter positions match strategy.next_condition. Two settled unsuccessful
// attempts on the same parent source exhaust recovery, not the market mechanism.
// Fresh source evidence or a new parent variant creates a new recovery budget.
export const refinementRetryEligibilitySql = `
  NOT $3::boolean OR NOT EXISTS (
    SELECT 1 FROM workflow_event retry
    WHERE retry.strategy_id=sc.strategy_id
      AND retry.state='autonomous_loop.refinement' AND retry.status IN ('failed','skipped')
      AND retry.payload_json->>'refinement_policy_version'='${REFINEMENT_RECOVERY_VERSION}'
      AND retry.payload_json->>'condition_id'=sc.condition_id
      AND COALESCE(retry.payload_json->>'parent_variant_id',retry.variant_id)=sc.variant_id
      AND COALESCE(retry.payload_json->>'parent_source_sha256',
        COALESCE(NULLIF(sv.research_source_sha256,''),NULLIF(sv.source_verified_sha256,''),sv.mq5_sha256,''))
          =COALESCE(NULLIF(sv.research_source_sha256,''),NULLIF(sv.source_verified_sha256,''),sv.mq5_sha256,'')
    GROUP BY retry.payload_json->>'condition_id' HAVING count(*) >= 2
  )
`;
