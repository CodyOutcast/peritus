import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import vm from "node:vm";
import assert from "node:assert/strict";

const source = readFileSync(resolve("services/management_api/server.mjs"), "utf8");
const runner = readFileSync(resolve("services/autonomous_loop/runner.mjs"), "utf8");

const categoryFunction = source.slice(source.indexOf("function problemCategoryFromText"), source.indexOf("function problemTitleFromText"));
const category = vm.runInNewContext(`${categoryFunction}\nproblemCategoryFromText`);
assert.equal(category("precompile_semantic_validation_failed"), "validation");
assert.equal(category("source_semantic_verification_failed"), "validation");
assert.equal(category("Parameter-only cross-condition adaptation requires source_semantic_verification source repair."), "validation");
assert.equal(category("Model response contains invalid parameters for the timeframe."), "model");
assert.equal(category("RAM usage is high"), "resource");
assert.equal(category("Disk free space is low"), "resource");
assert.equal(category("compile_errors"), "compile");
assert.equal(category("compiled_ex5_missing"), "compile");
assert.equal(category("Broad characterization postflight failed"), "repair");

const checks = {
  work_summary_route_is_registered: source.includes('url.pathname === "/api/agent/work-summary"')
    && source.includes("await agentWorkSummary(url.searchParams)"),
  daily_update_parameters_are_bounded_and_cache_keyed: source.includes('boundedNumberParam(query, "window_hours", 24, 1, 168)')
    && source.includes('boundedNumberParam(query, "cadence_hours", 12, 1, 72)')
    && source.includes("cache?.window_hours === windowHours")
    && source.includes("cache?.cadence_hours === cadenceHours")
    && source.includes("cache?.limit === limit"),
  explicit_period_end_bypasses_cache: source.includes('const cacheable = !query.get("period_end")')
    && source.includes('!booleanParam(query, "refresh")'),
  cached_summary_has_live_intervention_guard: source.includes("function guardCachedAgentWorkSummary")
    && source.includes("const guarded = guardCachedAgentWorkSummary(cache, windowHours)")
    && source.includes("if (!guarded.refresh) return guarded.payload")
    && source.includes("if (previousSignature !== currentSignature) return { refresh: true }"),
  human_intervention_uses_live_runtime_signals: source.includes('reason: "Autonomous loop is not running while control mode is on."')
    && source.includes("database.configured && !database.ok")
    && source.includes('heartbeat?.status === "failed"')
    && source.includes("problems.filter((item) => item.needs_human_intervention)"),
  frontend_contract_fields_are_present: source.includes('needs_human_intervention: intervention.level !== "none"')
    && source.includes("human_intervention: intervention")
    && source.includes("operational_health: operationalHealth")
    && source.includes("next_update_after: slot.next_update_after")
    && source.includes("operatorFixBriefForSummary"),
  problem_visibility_respects_bounded_summary_limit: source.includes("const allProblems = summarizeAgentProblems")
    && source.includes("const problems = allProblems.slice(0, limit)")
    && source.includes("problems: allProblems"),
  intervention_summary_respects_requested_window: source.includes("windowHours = 24")
    && source.includes("the last ${Number(windowHours) || 24} hours"),
  broad_characterization_events_are_operator_visible: source.includes('"autonomous_loop.initial_scout"')
    && source.includes('"autonomous_loop.broad_characterization"')
    && source.includes('"autonomous_loop.fresh_candidate_broad_characterization"')
    && source.includes('"autonomous_loop.broad_expansion"')
    && source.includes('"condition.optimization_run_failed"'),
  strategy_timeline_rows_are_humanized: source.includes("function workflowEventTitle")
    && source.includes("title: workflowEventTitle(row)")
    && source.includes("reason: eventReasonWithSummary(row)"),
  known_agent_step_events_do_not_fall_through_to_unknown_status: source.includes('event === "condition.final_reoptimization_deferred"')
    && source.includes('event === "mt5.scheduled_task.silent_terminal_active"')
    && source.includes('event === "mt5.scheduled_task.process_absent_pending"')
    && source.includes('event === "mt5.scheduled_task.process_probe_failed"')
    && source.includes('event === "mt5.run_test.direct_fallback_skipped"')
    && source.includes('event === "mt5.memory_headroom_ready"')
    && source.includes('event === "mt5.stale_terminal_processes_stopped"'),
  mt5_optimizer_fallback_is_not_compile_operator_issue: source.includes('event === "condition.mt5_optimizer_failed"')
    && source.includes("entry.fallback_to_sequential_sweep === true")
    && source.includes('"MT5 optimizer fallback used"'),
  mt5_recovery_requires_later_mt5_success: source.includes('if (group.category === "mt5")')
    && source.includes('if (laterMt5Recovery) return "solved"')
    && source.includes('if (heartbeatFresh && heartbeat?.status !== "failed") return "monitoring"')
    && /const agentWorkSummaryCacheVersion = (2[1-9]|[3-9]\d)/.test(source),
  covered_compile_failures_resolve_only_after_deployed_preflight: source.includes("function compileProblemHasLaterPreflightPolicy")
    && source.includes('compile_preflight_policy_version === "canonical_runtime_preamble_v1"')
    && source.includes("coveredKinds.has(compileFailureKind"),
  recovered_compile_retries_require_distinct_candidates: source.includes(
    'resolution === "agent_recovered" && group.category === "compile"'
  ) && source.includes('Number(group.strategies?.size || 0) >= 3'),
  precompile_semantic_failures_are_classified_as_validation: source.includes(
    'event === "candidate.precompile_semantic_failed"'
  ) && source.includes('title: "MQL5 precompile semantic validation failed"'),
  optional_research_budget_recovery_requires_real_fallback: source.includes("const recoveryDeadlineMs = lastFailureMs + 5 * 60 * 1000")
    && source.includes('tool === "research.local_lookup"')
    && source.includes("Number(entry?.fallback_source_count || entry?.payload?.fallback_source_count || 0) > 0")
    && runner.includes("const cacheFallbackUsed = !providerOk")
    && runner.includes("const ok = providerOk || cacheFallbackUsed")
    && runner.includes("completeResearchBacklogTopic(loopConfig, topic, { ok: providerOk, sourceCount })"),
  postflight_failures_require_matching_recovery: source.includes("function postflightProblemKind")
    && source.includes("function postflightRecoveryMatches")
    && source.includes('return event === "strategy.evidence_persisted"')
    && source.includes('return event === "condition.final_reoptimization_completed"')
    && source.includes('broad_postflight_policy_version === "preserved_monthly_series_v1"'),
  postflight_brief_reasons_preserve_repair_category: source.includes('if (reasonValue.includes("postflight failed")) return "repair";'),
  duplicate_alpha_failures_are_counted_from_terminal_events: source.includes(
    'duplicate_alpha_check_retries: (counts["candidate.duplicate_check_retry"] || 0)'
  ) && source.includes(
    '+ (counts["candidate.duplicate_adjudication_retry"] || 0)'
  ) && source.includes(
    'duplicate_alpha_check_failures: counts["candidate.duplicate_check_failed"] || 0'
  ),
  duplicate_adjudication_recovery_requires_a_successful_decision: source.includes(
    'String(entry.decision_source || "").toLowerCase() === "binary_adjudication"'
  ),
  duplicate_alpha_raw_tool_failures_are_not_double_reported: source.includes(
    'if (event === "tool.call" && toolName === "memory.search_similar_alpha" && entry.ok === false)'
  ) && source.includes(
    'if (event === "candidate.duplicate_check_failed")'
  ) && source.includes(
    '`memory:duplicate_alpha_check_unavailable:'
  ),
  duplicate_alpha_terminal_policy_is_operator_visible: source.includes(
    "idea(s) were discarded before source generation after bounded duplicate checks; no retry work was queued."
  ) && source.includes(
    'if (isDuplicateCheckProblem(group)) return resolution !== "solved" && Number(group.count || 0) >= 3;'
  ),
  resource_guard_throughput_impact_is_operator_visible: source.includes("function agentWorkOperationalHealth")
    && source.includes("resource_guard_blocked_attempts")
    && source.includes("Operational impact: the resource guard blocked")
    && source.includes("resource guard blocked ${blockedAttempts} cycle attempt(s)")
};

const failures = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({ ok: true, checks }, null, 2));

const healthStart = source.indexOf("function agentWorkOperationalHealth(");
const healthEnd = source.indexOf("\nfunction agentWorkNarrative(", healthStart);
const health = new Function(`${source.slice(healthStart, healthEnd)}; return agentWorkOperationalHealth;`)();
const resourcesRecovered = [{ category: "resource", title: "Resource guard skipped work", solved: false, resolution_status: "agent_recovered" }];
const recoveredHealth = health({ cycles_started: 3, cycles_completed: 3, cycles_skipped_resource_guard: 3 }, resourcesRecovered);
if (!recoveredHealth.resource_guard_recovered || recoveredHealth.throughput_status !== "recovered_degradation") throw new Error("Recovered resource blocks must retain impact and report recovery.");
if (health({ cycles_skipped_resource_guard: 3 }, []).resource_guard_recovered) throw new Error("Missing evidence cannot confirm resource recovery.");
