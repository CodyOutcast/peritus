export function researchThroughput(entries) {
  const candidates = new Map();
  const verified = new Set();
  let failures = 0;
  let unexplained = 0;
  for (const entry of entries) {
    const id = entry.strategy_id || entry.seed?.strategy_id;
    const key = id ? `${id}:${entry.variant_id || entry.seed?.variant_id || ""}` : null;
    if (entry.event === "candidate.generated" && key) candidates.set(key, { id, at: entry.at, outcome: null });
    if (entry.event === "candidate.source_verification_passed" && key) verified.add(key);
    if (entry.event === "candidate.source_verification_failed") {
      failures++;
      if (!entry.rule_error_count && !entry.static_issue_count && !entry.model_issue_count && !entry.compiler_warnings) unexplained++;
    }
    if (entry.event === "candidate.terminal_failed" && candidates.has(key)) {
      candidates.get(key).outcome = "failed";
      candidates.get(key).at = entry.at;
    }
    if (entry.event === "cycle.completed" && candidates.has(key)) {
      candidates.get(key).outcome = "decided";
      candidates.get(key).at = entry.at;
    }
  }
  const settled = [...candidates.values()].filter((candidate) => candidate.outcome);
  const decisions = settled.filter((candidate) => candidate.outcome === "decided").length;
  const pct = settled.length ? Number((100 * decisions / settled.length).toFixed(1)) : 0;
  const recent = settled.slice(-10);
  const recentDecisions = recent.filter((candidate) => candidate.outcome === "decided").length;
  const recovered = recent.length === 10 && recentDecisions >= 5;
  const degraded = settled.length >= 10 && (pct < 25 || recentDecisions < 3);
  return {
    source_candidates_generated: candidates.size,
    source_candidates_verified: [...verified].filter((key) => candidates.has(key)).length,
    settled_source_candidates: settled.length,
    candidates_with_broad_decisions: decisions,
    candidate_decision_pct: pct,
    recent_settled_source_candidates: recent.length,
    recent_candidates_with_broad_decisions: recentDecisions,
    source_verification_failures: failures,
    unexplained_source_verification_failures: unexplained,
    source_pipeline_status: degraded ? recovered ? "recovered_degradation" : "degraded" : "normal",
    affected_strategy_count: settled.filter((candidate) => candidate.outcome === "failed").length,
    affected_strategy_ids: settled.filter((candidate) => candidate.outcome === "failed").slice(-10).map((candidate) => candidate.id),
    last_at: settled.at(-1)?.at || null
  };
}

export function researchThroughputProblem(throughput) {
  if (throughput.source_pipeline_status !== "degraded") return null;
  return {
    key: "research_source_pipeline_degraded", category: "validation",
    title: "Source pipeline is losing research throughput",
    latest_detail: `${throughput.candidates_with_broad_decisions} of ${throughput.settled_source_candidates} settled source candidates reached a broad decision (${throughput.candidate_decision_pct}%); ${throughput.source_verification_failures} source-verification failures, including ${throughput.unexplained_source_verification_failures} with no issue diagnostics.`,
    count: throughput.settled_source_candidates - throughput.candidates_with_broad_decisions,
    affected_strategy_count: throughput.affected_strategy_count,
    affected_strategy_ids: throughput.affected_strategy_ids.slice(-10), last_at: throughput.last_at,
    resolution_status: "unresolved", solved: false, needs_human_intervention: true
  };
}
