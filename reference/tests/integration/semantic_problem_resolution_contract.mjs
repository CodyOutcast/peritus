import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = readFileSync("services/management_api/server.mjs", "utf8");
const start = source.indexOf("function resolveSemanticProblemGroup(");
const end = source.indexOf("\nfunction resolveProblemGroup(", start);
assert.ok(start >= 0 && end > start);
const resolveGroup = new Function("logTime", "activityEvent",
  `${source.slice(start, end)}; return resolveSemanticProblemGroup;`
)(entry => entry.at, entry => entry.event || entry.state || "");
const event = (seconds, name, strategy = "A", variant = "A-V1", extra = {}) => ({
  at: new Date(Date.UTC(2026, 8, 26, 0, 0, seconds)).toISOString(),
  event: name, strategy_id: strategy, variant_id: variant, ...extra
});
const failure = event(0, "candidate.source_verification_failed");
const passed = event(10, "candidate.source_verification_passed");
const discarded = event(10, "condition.refinement_failed");
const group = { events: [failure] };
assert.equal(resolveGroup(group, [passed]), "solved");
assert.equal(resolveGroup(group, [discarded]), "not_solved_for_candidate");
assert.equal(resolveGroup(group, []), "monitoring");
assert.equal(resolveGroup(group, [event(-1, passed.event)]), "monitoring");
assert.equal(resolveGroup(group, [event(10, passed.event, "A", "A-V2")]), "monitoring");
assert.equal(resolveGroup(group, [event(10, discarded.event, "A", "A-V2")]), "monitoring");
assert.equal(resolveGroup(group, [event(10, "candidate.compile_ok")]), "monitoring");
assert.equal(resolveGroup(group, [event(10, "cycle.completed")]), "monitoring");
assert.equal(resolveGroup(group, [event(10, "autonomous_loop.refinement", "A", "A-V1", { status: "failed" })]), "not_solved_for_candidate");
assert.equal(resolveGroup(group, [event(10, "autonomous_loop.source_verification", "A", "A-V1", { status: "failed" })]), "not_solved_for_candidate");
const reviewFailure = event(10, "autonomous_loop.source_verification", "A", "A-V1", {
  status: "failed", payload: { approved: false, model_review: { issues: [{ code: "MAGIC_MISMATCH" }] } }
});
const workflowPass = event(20, "autonomous_loop.source_verification", "A", "A-V1", { status: "completed" });
assert.equal(resolveGroup(group, [reviewFailure]), "monitoring");
assert.equal(resolveGroup(group, [reviewFailure, workflowPass]), "solved");
assert.equal(resolveGroup(group, [discarded, workflowPass]), "solved");
assert.equal(resolveGroup(group, [workflowPass, event(30, discarded.event, "A", "A-V1", {
  message: 'strategy.record_candidate_metadata failed: An existing research baseline cannot be overwritten.'
})]), "solved");
// The latest conclusive outcome wins even when log sources are merged out of order.
assert.equal(resolveGroup(group, [event(20, discarded.event), passed]), "solved");
assert.equal(resolveGroup(group, [event(20, passed.event), discarded]), "solved");
const laterReviewFailure = event(30, failure.event);
assert.equal(resolveGroup(group, [passed, laterReviewFailure]), "monitoring");
assert.equal(resolveGroup(group, [passed, laterReviewFailure, event(40, "candidate.terminal_failed")]), "not_solved_for_candidate");
assert.equal(resolveGroup(group, [passed, laterReviewFailure, event(40, passed.event)]), "solved");
const otherFailure = event(1, failure.event, "B", "B-V1");
const combined = { events: [failure, otherFailure] };
assert.equal(resolveGroup(combined, [passed]), "monitoring");
assert.equal(resolveGroup(combined, [passed, event(11, discarded.event, "B", "B-V1")]), "not_solved_for_candidate");
assert.equal(resolveGroup(combined, [passed, event(11, passed.event, "B", "B-V1")]), "solved");
assert.equal(resolveGroup({ events: [failure, event(5, failure.event)] }, [discarded]), "not_solved_for_candidate");
assert.ok(source.includes('if (group.title === "MQL5 semantic verification failed") return resolveSemanticProblemGroup(group, entries);'));
console.log(JSON.stringify({ ok: true, checks: 22 }));

// Different failed check flags must not split the same evidenced issue, and
// persisted workflow copies must not double the local attempt count.
const classifyStart = source.indexOf("function classifyProblem(");
const classifyEnd = source.indexOf("\nfunction ", classifyStart + 1);
const classify = new Function("activityEvent", "uniqueStrings", "normalizeActivityStatus", "sanitizeLogText",
  `${source.slice(classifyStart, classifyEnd)}; return classifyProblem;`
)(entry => entry.event || entry.state || "", values => [...new Set(values.filter(Boolean))],
  status => status || "", value => String(value || ""));
const semanticFailure = (seconds, failedChecks) => event(seconds, "candidate.source_verification_failed", "A", "A-V1", {
  model_issue_codes: ["DAY_ANCHOR_SHIFT"], failed_model_checks: failedChecks
});
const first = semanticFailure(0, ["approved", "data_and_time_rules_correct"]);
const second = semanticFailure(5, ["approved", "strategy_logic_matches_intent", "data_and_time_rules_correct"]);
assert.equal(classify(first).detail, "DAY_ANCHOR_SHIFT");
assert.equal(classify(first).key, classify(second).key);
const persisted = event(0, "autonomous_loop.source_verification", "A", "A-V1", {
  status: "failed", payload: { model_review: { issues: [{ code: "DAY_ANCHOR_SHIFT" }] } }
});
assert.equal(classify(persisted).detail, "DAY_ANCHOR_SHIFT");
assert.notEqual(classify(persisted).key, classify(first).key);
const mergeStart = source.indexOf("function mergeSimilarProblemGroups(");
const mergeEnd = source.indexOf("\nfunction classifyProblem(", mergeStart);
const merge = new Function("logTime", "sanitizeLogText",
  `${source.slice(mergeStart, mergeEnd)}; return mergeSimilarProblemGroups;`
)(entry => entry.at, value => String(value || ""));
const groups = merge([
  { category: "validation", title: "MQL5 semantic verification failed", latest_detail: classify(first).detail,
    count: 2, events: [first, second], first_at: first.at, last_at: second.at },
  { category: "validation", title: "MQL5 semantic verification failed", latest_detail: classify(persisted).detail,
    count: 1, events: [persisted], first_at: persisted.at, last_at: persisted.at }
]);
assert.equal(groups.length, 1);
assert.equal(groups[0].count, 2);
const distinctGates = merge([
  { category: "validation", title: "Candidate failed MQL5 rule validation", latest_detail: "keeps_source_compact",
    count: 1, events: [event(-5, "candidate.validation_failed")], strategies: ["A"] },
  { category: "validation", title: "MQL5 semantic verification failed", latest_detail: "keeps_source_compact",
    count: 2, events: [failure], strategies: ["A"] }
]);
assert.equal(distinctGates.length, 2, "A rule-cleanup success must not settle a later source-verification failure.");
assert.equal(resolveGroup(distinctGates.find(group => group.title === "MQL5 semantic verification failed"), [discarded]), "not_solved_for_candidate");
assert.equal(resolveGroup(groups[0], [event(10, "candidate.terminal_failed")]), "not_solved_for_candidate");
assert.equal(resolveGroup(groups[0], [passed]), "solved");
assert.equal(classify(event(0, "candidate.source_verification_failed", "A", "A-V1", {
  failed_model_checks: ["approved", "api_usage_correct"]
})).detail, "api_usage_correct; approved");
assert.equal(classify(event(0, "candidate.source_verification_failed", "A", "A-V1", {
  rule_error_codes: ["keeps_source_compact"], model_issue_codes: []
})).detail, "keeps_source_compact");
assert.equal(classify(event(0, "autonomous_loop.source_verification", "A", "A-V1", {
  status: "failed", payload: { rule_validation: { errors: ["keeps_source_compact"] } }
})).detail, "keeps_source_compact");
console.log(JSON.stringify({ ok: true, semantic_issue_grouping: true, source_count_deduplication: true }));

const summarizeStart = source.indexOf("function summarizeAgentProblems(");
const summarizeEnd = source.indexOf("\nfunction mergeSimilarProblemGroups(", summarizeStart);
const summarize = new Function("activityEvent", "logTime", "modelProblemEvidence", "modelProblemPurpose",
  "classifyProblem", "mergeSimilarProblemGroups", "resolveProblemGroup", "problemNeedsHumanAttention", "sanitizeLogText",
  `${source.slice(summarizeStart, summarizeEnd)}; return summarizeAgentProblems;`
)(entry => entry.event || entry.state || "", entry => entry.at || entry.created_at,
  entries => entries, () => "", classify, merge, resolveGroup, () => false, value => String(value || ""));
const hashedFirst = { ...first, source_sha256: "first-source" };
const hashedSecond = { ...second, source_sha256: "second-source" };
const database = { workflow_events: [
  { created_at: event(-1, "").at, state: persisted.event, status: "failed",
    payload: { ...persisted.payload, approved: false, source_sha256: hashedFirst.source_sha256 } },
  { created_at: event(4, "").at, state: persisted.event, status: "failed",
    payload: { ...persisted.payload, approved: false, source_sha256: hashedSecond.source_sha256 } },
  { created_at: event(6, "").at, state: persisted.event, status: "failed",
    payload: { diagnostics: { verification: { source_sha256: hashedSecond.source_sha256,
      model_review: { issues: [{ code: "DAY_ANCHOR_SHIFT" }] } } } } }
] };
const attributed = summarize([hashedFirst, hashedSecond], database);
assert.equal(attributed.length, 1);
assert.equal(attributed[0].count, 2);
assert.equal(attributed[0].resolution_status, "not_solved_for_candidate");
assert.deepEqual(attributed[0].affected_strategy_ids, ["A"]);
const ambiguous = summarize([hashedFirst, hashedSecond,
  { ...hashedFirst, strategy_id: "B", variant_id: "B-V1" }], database);
assert.equal(ambiguous[0].resolution_status, "monitoring", "An ambiguous source hash cannot identify a candidate.");
console.log(JSON.stringify({ ok: true, pre_persistence_review_identity: true, terminal_wrapper_not_double_counted: true }));

// The bounded DB history can omit yesterday's terminal wrapper. Local serial
// work-item evidence must still settle the exact failed child, even when the
// historical failure log omitted its identity.
const legacyHash = "d".repeat(64);
const legacyFailure = { ...first, source_sha256: legacyHash };
const legacyTerminal = event(10, "work_item.failed", null, null, {
  kind: "source_reverification", handled: true,
  message: `Source semantic verification failed: {"verification":{"source_sha256":"${legacyHash}"}}`
});
const localOutcome = summarize([legacyFailure, legacyTerminal], { workflow_events: [] });
assert.equal(localOutcome[0].resolution_status, "not_solved_for_candidate");
assert.equal(localOutcome[0].count, 1);
assert.equal(summarize([legacyFailure, { ...legacyFailure, strategy_id: "B", variant_id: "B-V1" }, legacyTerminal],
  { workflow_events: [] })[0].resolution_status, "monitoring", "Shared hashes must not settle ambiguous candidates.");
assert.equal(summarize([legacyFailure, { ...legacyTerminal, kind: "portfolio_refresh" }],
  { workflow_events: [] })[0].resolution_status, "monitoring");
assert.equal(resolveGroup(group, [event(10, "work_item.failed", "A", "A-V2", { kind: "source_reverification" })]), "monitoring");
console.log(JSON.stringify({ ok: true, local_legacy_recovery_outcome: true, ambiguous_identity_preserved: true }));
