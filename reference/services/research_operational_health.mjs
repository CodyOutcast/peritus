// Outcome telemetry survives worker restarts. Unrelated successes cannot
// resolve a condition's failed storage or prove refinement recovery.
export const researchStorageRecoverySql = `
  SELECT condition_id, strategy_id,
    (final_reoptimization_search_plan_json #>> '{failure_control,recovered_at}')::timestamptz AS at,
    'condition.final_reoptimization_completed' AS event
  FROM strategy_condition
  WHERE status='stored_for_review' AND result_selected
    AND result_source_verification_json->>'approved'='true'
    AND result_source_verification_json->>'source_sha256'=final_mq5_sha256
    AND NULLIF(final_reoptimization_search_plan_json #>> '{failure_control,recovered_at}','') IS NOT NULL
    AND (final_reoptimization_search_plan_json #>> '{failure_control,recovered_at}')::timestamptz BETWEEN $1 AND $2
`;

export function researchOperationalHealth(entries, { nowMs = Date.now() } = {}) {
  const rows = [...entries].filter(row => Number.isFinite(Date.parse(row.at || "")))
    .sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  const starts = new Map(), refinements = new Map(), storageSuccesses = new Map();
  const skippedRefinements = new Map();
  const progressEvents = new Set(["candidate.idea_generated", "candidate.generated", "condition.refinement_generated",
    "initial_scout.completed", "broad_expansion.completed", "condition.optimization_completed",
    "condition.forward_test_completed", "condition.final_reoptimization_completed", "strategy.evidence_persisted"]);
  let lastProgressAt = null;
  let skipsSinceProgress = [];
  let lastFreshAt = null;
  let speculativeSinceFresh = [];
  const storage = [];
  const isStorageFailure = row => /(?:strategy\.(?:update_condition|record_condition|record_strategy)|database|postgres|duplicate key|unique constraint|SQLSTATE|23505)/i.test(row.message || row.error || "");
  const identity = row => row.condition_id || (row.strategy_id && `${row.strategy_id}:${row.variant_id || ""}:${row.asset || ""}:${row.timeframe || ""}`) || row.work_item_id;
  for (const row of rows) {
    if (row.event === "allocator.selected" || (row.event === "cycle.start" && row.seed?.allocator)) {
      lastFreshAt = row.at;
      speculativeSinceFresh = [];
    }
    if (row.event === "cycle.work_selected" && row.work_kind === "rejected_near_miss_refinement") speculativeSinceFresh.push(row);
    if (progressEvents.has(row.event)) {
      lastProgressAt = row.at;
      skipsSinceProgress = [];
    }
    if (row.event === "condition.refinement_skipped") {
      skipsSinceProgress.push(row);
      skippedRefinements.set(row.condition_id, row);
    }
    if (row.event === "work_item.started" && row.work_item_id) starts.set(row.work_item_id, row);
    const start = starts.get(row.work_item_id);
    const item = { ...start, ...row };
    if (["work_item.completed", "work_item.failed"].includes(row.event)
      && item.kind === "rejected_near_miss_refinement" && row.work_item_id) {
      refinements.set(row.work_item_id, {
        ...item, failed: row.event === "work_item.failed",
        skipped: row.result_status === "skipped" || Boolean(start && skippedRefinements.get(item.condition_id)?.at >= start.at),
        duration_seconds: start ? Math.max(0, (Date.parse(row.at) - Date.parse(start.at)) / 1000) : 0
      });
    }
    if (["condition.final_reoptimization_completed", "strategy.evidence_persisted"].includes(row.event)) {
      const key = identity(row);
      if (key) storageSuccesses.set(key, Date.parse(row.at));
    }
    if (row.event === "condition.final_reoptimization_failed" && isStorageFailure(row)) {
      storage.push({ ...item, key: identity(item) });
    } else if (row.event === "work_item.failed" && isStorageFailure(row)) {
      // The stage error and its propagated work-item failure are one attempt.
      const propagated = storage.some(failure => failure.key === identity(item)
        && Math.abs(Date.parse(failure.at) - Date.parse(row.at)) <= 120000);
      if (!propagated) storage.push({ ...item, key: identity(item) });
    }
  }
  const unresolved = storage.filter(row => !row.key || (storageSuccesses.get(row.key) || 0) <= Date.parse(row.at));
  const skipped = [...refinements.values()].filter(row => row.skipped);
  const settled = [...refinements.values()].filter(row => !row.skipped);
  const failures = settled.filter(row => row.failed);
  const recent = settled.slice(-10);
  const recentFailures = recent.filter(row => row.failed).length;
  const failurePct = settled.length ? Number((100 * failures.length / settled.length).toFixed(1)) : 0;
  const historicallyDegraded = failures.length >= 3 && failurePct >= 25;
  const recentlyDegraded = recentFailures >= 3 && recentFailures / recent.length >= 0.25;
  const recovered = settled.length >= 5 && settled.slice(-5).every(row => !row.failed && !row.skipped);
  const refinementStatus = (historicallyDegraded || recentlyDegraded)
    ? recovered ? "recovered_degradation" : "degraded" : "normal";
  const storageStatus = unresolved.length >= 2 ? "degraded" : unresolved.length ? "constrained"
    : storage.length ? "recovered_degradation" : "normal";
  const ids = (records, key) => [...new Set(records.map(row => row[key]).filter(Boolean))];
  const firstSkip = skipsSinceProgress[0], lastSkip = skipsSinceProgress.at(-1);
  const stalledMinutes = firstSkip ? (Date.parse(lastSkip.at) - Date.parse(firstSkip.at)) / 60000 : 0;
  const stalled = skipsSinceProgress.length >= 10 && stalledMinutes >= 30
    && nowMs - Date.parse(lastSkip.at) <= 30 * 60000;
  const speculativeFirst = speculativeSinceFresh[0], speculativeLast = speculativeSinceFresh.at(-1);
  const starvedHours = speculativeFirst ? (Date.parse(speculativeLast.at) - Date.parse(lastFreshAt || speculativeFirst.at)) / 3600000 : 0;
  const freshStarved = speculativeSinceFresh.length >= 12 && starvedHours >= 6
    && nowMs - Date.parse(speculativeLast.at) <= 30 * 60000;
  return {
    research_health_policy_version: "research_outcomes_and_opportunities_v3",
    research_operational_status: stalled || freshStarved || [storageStatus, refinementStatus].includes("degraded") ? "degraded"
      : storageStatus === "constrained" ? "constrained"
      : [storageStatus, refinementStatus].includes("recovered_degradation") ? "recovered_degradation" : "normal",
    storage_pipeline_status: storageStatus,
    storage_failed_attempts: storage.length,
    storage_unresolved_attempts: unresolved.length,
    storage_unresolved_condition_count: ids(unresolved, "condition_id").length,
    storage_affected_strategy_count: ids(storage, "strategy_id").length,
    storage_affected_condition_ids: ids(storage, "condition_id").slice(0, 20),
    storage_unresolved_condition_ids: ids(unresolved, "condition_id").slice(0, 20),
    storage_affected_strategy_ids: ids(storage, "strategy_id").slice(0, 20),
    refinement_pipeline_status: refinementStatus,
    refinement_settled_attempts: settled.length,
    refinement_skipped_attempts: skipped.length,
    refinement_failed_attempts: failures.length,
    refinement_failure_pct: failurePct,
    refinement_recent_failed_attempts: recentFailures,
    refinement_lost_minutes: Number((failures.reduce((sum, row) => sum + row.duration_seconds, 0) / 60).toFixed(1)),
    refinement_affected_strategy_count: ids(failures, "strategy_id").length,
    refinement_affected_condition_ids: ids(failures, "condition_id").slice(0, 20),
    refinement_affected_strategy_ids: ids(failures, "strategy_id").slice(0, 20),
    last_storage_failure_at: storage.at(-1)?.at || null,
    last_refinement_failure_at: failures.at(-1)?.at || null,
    progress_status: stalled ? "stalled" : "normal",
    last_research_progress_at: lastProgressAt,
    skips_since_research_progress: skipsSinceProgress.length,
    stalled_minutes: stalled ? Number(stalledMinutes.toFixed(1)) : 0,
    stalled_condition_ids: stalled ? ids(skipsSinceProgress, "condition_id").slice(0, 20) : [],
    last_no_progress_skip_at: lastSkip?.at || null,
    fresh_research_status: freshStarved ? "starved" : "normal",
    last_fresh_allocation_at: lastFreshAt,
    speculative_selections_since_fresh: speculativeSinceFresh.length,
    fresh_research_starved_hours: freshStarved ? Number(starvedHours.toFixed(1)) : 0,
    last_speculative_selection_at: speculativeLast?.at || null
  };
}

export function researchOperationalProblems(health) {
  const problems = [];
  if (health.fresh_research_status === "starved") problems.push({
    key: "fresh_research_starved", category: "scheduler", title: "Fresh invention is being starved by refinements",
    latest_detail: `${health.speculative_selections_since_fresh} speculative selections over ${health.fresh_research_starved_hours} hour(s) without a fresh allocation. Completed older tests do not establish new invention.`,
    count: health.speculative_selections_since_fresh, affected_condition_ids: [], affected_strategy_ids: [],
    last_at: health.last_speculative_selection_at, resolution_status: "unresolved", solved: false, needs_human_intervention: true
  });
  if (health.progress_status === "stalled") problems.push({
    key: "research_progress_stalled", category: "scheduler", title: "Research is cycling without progress",
    latest_detail: `${health.skips_since_research_progress} refinement skips over ${health.stalled_minutes} minute(s) without a new idea, generated refinement or completed research evaluation. Selecting or completing a skipped work item is not research progress.`,
    count: health.skips_since_research_progress, affected_condition_ids: health.stalled_condition_ids,
    affected_strategy_ids: [], last_at: health.last_no_progress_skip_at,
    resolution_status: "unresolved", solved: false, needs_human_intervention: true
  });
  if (health.storage_unresolved_attempts) problems.push({
    key: "research_storage_failures", category: "database", title: "Research result storage is failing",
    latest_detail: `${health.storage_unresolved_attempts} unresolved storage attempt(s) affected ${health.storage_unresolved_condition_count} condition(s). A running worker or successful unrelated work does not resolve these failures.`,
    count: health.storage_unresolved_attempts, affected_strategy_count: health.storage_affected_strategy_count,
    affected_strategy_ids: health.storage_affected_strategy_ids, affected_condition_ids: health.storage_unresolved_condition_ids,
    last_at: health.last_storage_failure_at, resolution_status: "unresolved", solved: false,
    needs_human_intervention: health.storage_pipeline_status === "degraded"
  });
  if (health.refinement_pipeline_status === "degraded") problems.push({
    key: "research_refinement_failures", category: "model", title: "Refinement failures are losing research throughput",
    latest_detail: `${health.refinement_failed_attempts} of ${health.refinement_settled_attempts} refinement work item(s) failed (${health.refinement_failure_pct}%), consuming ${health.refinement_lost_minutes} minute(s). Recovery requires five consecutive completed refinements.`,
    count: health.refinement_failed_attempts, affected_strategy_count: health.refinement_affected_strategy_count,
    affected_strategy_ids: health.refinement_affected_strategy_ids, affected_condition_ids: health.refinement_affected_condition_ids,
    last_at: health.last_refinement_failure_at, resolution_status: "unresolved", solved: false, needs_human_intervention: true
  });
  return problems;
}
