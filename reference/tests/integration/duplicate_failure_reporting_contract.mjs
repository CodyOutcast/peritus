import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { modelProblemEvidence } from "../../services/management_api/model_problem_evidence.mjs";
const source = readFileSync(new URL("../../services/management_api/server.mjs", import.meta.url), "utf8");
const context = {
  activityEvent: entry => entry.event || entry.state || "", logTime: entry => entry.at,
  normalizeActivityStatus: status => status, sanitizeLogText: value => String(value || ""),
  sanitizeBriefLine: value => String(value || ""), normalizeIsoUtc: value => value || null,
  uniqueStrings: values => [...new Set(values)],
  modelProblemEvidence,
  modelProblemHasActiveBoundedRetry: () => false, modelProblemIsRecoveredTransportOnly: () => false
};
vm.createContext(context);
for (const name of ["classifyProblem", "isDuplicateCheckProblem", "resolveDuplicateCheckProblem", "resolveProblemGroup", "problemNeedsHumanAttention", "interventionActionForProblem", "recommendedFixForBriefCategory",
  "operatorFixBriefCategoryFromReason", "operatorFixBriefItems", "operatorFixBriefItemFromProblem",
  "operatorFixBriefItemFromReason", "operatorFixBriefTitleFromReason", "findOperatorFixBriefMatch",
  "addOperatorFixBriefItem", "severityForProblem", "normalizeBriefSeverity", "severityRank", "normalizeBriefKey",
  "summarizeAgentProblems", "mergeSimilarProblemGroups", "problemGroupMergeKey", "normalizeProblemGroupText",
  "modelProblemPurpose", "modelProblemMessageForPurpose"]) {
  const start = source.indexOf(`function ${name}(`);
  assert.ok(start >= 0);
  vm.runInContext(source.slice(start, source.indexOf("\n}", start) + 2), context);
}
const failed = { at: "2026-10-12T01:00:00Z", event: "candidate.duplicate_check_failed", retry_count: 0,
  message: "Duplicate-alpha adjudication evidence exceeded 6000 characters.", failure_class: "evidence_truncated" };
const classification = context.classifyProblem(failed);
assert.match(classification.key, /input_budget$/);
assert.match(classification.tried[0], /No retry/);
assert.match(context.classifyProblem({ ...failed, retry_count: 1 }).tried[0], /Retried 1/);
const group = { ...classification, count: 3, events: [failed], last_at: failed.at };
const progress = { at: "2026-10-12T01:01:00Z", event: "work_item.completed" };
assert.equal(context.resolveProblemGroup(group, [failed, progress], { status: "started" }), "unresolved");
assert.equal(context.problemNeedsHumanAttention(group, "unresolved"), true);
assert.match(context.interventionActionForProblem({ ...group, latest_detail: failed.message }), /input allowance/);
assert.match(context.recommendedFixForBriefCategory("memory", failed.message), /input allowance/);
const boot = { at: "2026-10-12T01:02:00Z", event: "loop.boot", config: {
  duplicate_adjudication_policy_version: "compact_cases_v2", duplicate_adjudication_prompt_max_chars: 64000 } };
assert.equal(context.resolveProblemGroup(group, [failed, progress, boot], {}), "unresolved");
const success = { at: "2026-10-12T01:03:00Z", event: "candidate.duplicate_checked",
  adjudication_used: true, decision_source: "binary_adjudication" };
assert.equal(context.resolveProblemGroup(group, [failed, progress, success], {}), "agent_recovered");
assert.equal(context.problemNeedsHumanAttention(group, "agent_recovered"), true);
assert.equal(context.resolveProblemGroup(group, [failed, boot, success], {}), "solved");
assert.equal(context.problemNeedsHumanAttention(group, "solved"), false);
assert.equal(context.resolveProblemGroup(group, [failed, boot, { ...success, adjudication_used: false }], {}), "unresolved");
const newFailure = { ...failed, at: "2026-10-12T01:04:00Z", message: "Duplicate-alpha adjudication evidence exceeded 64000 characters." };
assert.equal(context.resolveProblemGroup({ ...group, events: [newFailure], last_at: newFailure.at }, [boot, success, newFailure], {}), "unresolved");
assert.ok(source.includes('solved: resolution === "solved",'));
assert.ok(source.includes('handled: resolution === "solved" || resolution === "agent_recovered",'));
const invalid = { ...failed, message: "A duplicate-alpha pass reason must evidence the stated core difference, not a context-only change.",
  failure_class: "adjudication_unavailable" };
const invalidClassification = context.classifyProblem(invalid);
assert.equal(invalidClassification.category, "model");
assert.equal(invalidClassification.key, "model:duplicate_alpha_response_invalid");
assert.equal(context.classifyProblem({ ...invalid, message: "Case portfolio_1: invalid comparison", failure_class: "response_invalid" }).category, "model");
const invalidGroup = { ...invalidClassification, events: [invalid], last_at: invalid.at, count: 3, latest_detail: invalid.message };
delete invalidGroup.key; // Summary groups and public problems carry category/title, not classification keys.
assert.equal(context.resolveProblemGroup(invalidGroup, [invalid, boot, success], {}), "agent_recovered");
const reasonBoot = { ...boot, config: { ...boot.config, duplicate_adjudication_reason_policy_version: "component_evidence_retry_v1" } };
assert.equal(context.resolveProblemGroup(invalidGroup, [invalid, reasonBoot], {}), "unresolved");
assert.equal(context.resolveProblemGroup(invalidGroup, [invalid, reasonBoot, success], {}), "solved");
const laterInvalid = { ...invalid, at: "2026-10-12T01:04:00Z" };
assert.equal(context.resolveProblemGroup({ ...invalidGroup, events: [laterInvalid], last_at: laterInvalid.at },
  [reasonBoot, success, laterInvalid], {}), "unresolved", "A new invalid response must remain visible after deployment.");
const action = context.interventionActionForProblem(invalidGroup);
assert.match(action, /case-specific retry/);
assert.doesNotMatch(action, /PostgreSQL|Cloudflare|Vectorize/);
const reasons = [{ severity: "watch", reason: `${invalidGroup.title}: ${invalid.message}`, action }];
const items = context.operatorFixBriefItems({ reasons }, [{ ...invalidGroup,
  needs_human_intervention: true, resolution_status: "agent_recovered", affected_strategy_count: 3,
  affected_strategy_ids: ["strategy_1", "strategy_2", "strategy_3"] }]);
assert.equal(items.length, 1, "The intervention reason must merge with its actual problem.");
assert.equal(items[0].category, "model");
assert.equal(items[0].count, 3);
assert.equal(items[0].resolution_status, "agent_recovered");
assert.equal(context.operatorFixBriefCategoryFromReason({ reason: "Duplicate-alpha check unavailable: retrieval failed", action: "Check PostgreSQL" }), "memory");
const history = [1,2,3].map(index => ({ ...invalid, strategy_id: `strategy_${index}` }));
const summaryProblems = context.summarizeAgentProblems([...history, reasonBoot, success], { workflow_events: [] }, {});
assert.equal(summaryProblems.length, 1);
assert.equal(summaryProblems[0].count, 3);
assert.equal(summaryProblems[0].resolution_status, "solved");
assert.equal(summaryProblems[0].needs_human_intervention, false);
assert.equal(context.operatorFixBriefItems({ reasons: [] }, summaryProblems).length, 0);
console.log(JSON.stringify({ ok: true, continuation_is_not_repair: true, actual_retries_reported: true,
  recurring_losses_visible: true, deployed_fix_requires_successful_adjudication: true }));
