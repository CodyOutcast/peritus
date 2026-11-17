import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { blockingMql5SemanticModelIssues, mql5SemanticModelFailedChecks } from "../../services/mql5_validation/source_verification_policy.mjs";
import { buildMql5SemanticReviewUserMessage, buildMql5RepairUserMessage, completeResponseShape } from "../../services/autonomous_loop/model_prompt_budget.mjs";
import { semanticCorrectnessChecks, semanticReviewResponseContractErrors, repairTransportRetryDelay } from "../../services/autonomous_loop/semantic_review_contract.mjs";
import { researchThroughput, researchThroughputProblem } from "../../services/management_api/research_throughput.mjs";
import { STRATEGY_FAMILIES } from "../../services/strategy_family_classifier.mjs";
import { candidateResearchPlan } from "../../services/autonomous_loop/research_plan.mjs";

// Exercise the actual senior review response shape, whose middle used to be cut.
const runner = fs.readFileSync("services/autonomous_loop/runner.mjs", "utf8").replace(/\r\n/g, "\n");
const lengthRecoveryFunction = runner.slice(runner.indexOf("function modelLengthRecovery"), runner.indexOf("function modelMissingContentRecovery"));
const lengthRecovery = vm.runInNewContext(`${lengthRecoveryFunction}\nmodelLengthRecovery`);
const expanded = lengthRecovery({ finish_reason: "length" }, { purpose: "mql5_semantic_review", max_tokens: 30000 }, [{ role: "system", content: "Review source." }]);
assert.equal(expanded.modelConfig.max_tokens, 60000);
assert.equal(lengthRecovery({ finish_reason: "length" }, { purpose: "mql5_semantic_review", max_tokens: 60000 }, []), null);
const correctionRecovery = lengthRecovery({ finish_reason: "length" }, { purpose: "operator_correction_reflection", max_tokens: 12000 }, [{ role: "system", content: "Reflect." }]);
assert.equal(correctionRecovery.modelConfig.max_tokens, 20000);
assert.match(correctionRecovery.messages[0].content, /Conclude the correction reflection/);
const candidateRetryFunction = runner.slice(runner.indexOf("function modelAttemptLoopConfig"), runner.indexOf("function modelGenerationRetryDelayMs"));
const candidateRetry = vm.runInNewContext(`${candidateRetryFunction}\nmodelAttemptLoopConfig`, {
  isRetryableModelProviderFailure: (error) => error?.failure_stage === "transport",
  isModelTruncationError: (error) => /truncated/i.test(String(error?.message || error || ""))
});
const truncation = new Error("truncated");
truncation.purpose = "candidate_idea_generation";
const candidateExpanded = candidateRetry({ modelMaxTokens: 30000, modelRetryMaxTokens: 60000 }, truncation);
assert.equal(candidateExpanded.modelMaxTokens, 60000);
assert.equal(candidateExpanded.compactModelRetry, true);
assert.equal(candidateExpanded.modelRoutingTierOverride, "important");
const transportRetry = candidateRetry({ modelRetryProvider: "deepinfra" }, {
  purpose: "candidate_idea_generation",
  failure_stage: "transport"
});
assert.equal(transportRetry.modelRoutingTierOverride, "important");
assert.equal(transportRetry.modelProviderOverride, null);
const emptyRetry = candidateRetry({}, {
  purpose: "candidate_idea_generation",
  model_response_signature: { missing_content: true }
});
assert.equal(emptyRetry.modelRoutingTierOverride, "important");
const validationRetry = candidateRetry({}, {
  purpose: "candidate_idea_generation",
  failure_stage: "model_response_validation"
});
assert.equal(validationRetry.modelRoutingTierOverride, undefined);
const sourceTransportRetry = candidateRetry({ modelRetryProvider: "deepinfra" }, {
  purpose: "candidate_source_generation",
  failure_stage: "transport"
});
assert.equal(sourceTransportRetry.modelRoutingTierOverride, undefined);
assert.equal(sourceTransportRetry.modelProviderOverride, "deepinfra");
const retryDelayFunction = runner.slice(runner.indexOf("function modelGenerationRetryDelayMs"), runner.indexOf("function isModelTruncationError"));
const retryDelay = vm.runInNewContext(`${retryDelayFunction}\nmodelGenerationRetryDelayMs`);
assert.equal(retryDelay({ http_status: 429, fail_fast: true }, 0, { modelRetryBaseDelayMs: 5000 }), 0);
assert.equal(retryDelay({ http_status: 429 }, 0, { modelRetryBaseDelayMs: 5000 }), 30000);
assert.match(runner, /candidateIdeaMaxTokens: intEnv\("TIRO_AUTONOMOUS_CANDIDATE_IDEA_MAX_TOKENS", 40000\)/);
assert.match(runner, /deepInfraCandidateFailFast: truthyEnv\("TIRO_AUTONOMOUS_DEEPINFRA_CANDIDATE_FAIL_FAST", true\)/);
assert.ok(runner.slice(runner.indexOf("async function runMql5SemanticModelReview"), runner.indexOf("function normalizeMql5SemanticModelReview")).includes("maxTokens: loopConfig.mql5SemanticReviewMaxTokens"));
// Exercise the real orchestration: preflight cannot skip or overrule senior review.
const verificationFunction = runner.slice(runner.indexOf("async function verifyCompiledCandidateSource"), runner.indexOf("function summarizeSemanticIssueCodes"));
let seniorCalls = 0;
const cleanReview = { approved: true, confidence: "high", ...Object.fromEntries(semanticCorrectnessChecks.map((key) => [key, true])), issues: [], summary: "Complete source satisfies the runtime contracts." };
const context = {
  candidateResearchPlan,
  callTool: async () => ({ data: { ok: true, errors: [], findings: [] } }),
  validationArgs: (candidate) => candidate,
  extractMqlInputs: () => [], objectOrDefault: (value, fallback) => value || fallback,
  runMql5SemanticFlashPreflight: async () => ({ approved: false, confidence: "high", issues: [{ severity: "error", code: "COPY_RETURN_CHECK_MISSING", message: "Add a prohibited return check." }] }),
  runMql5SemanticModelReview: async (_config, _candidate, evidence) => {
    seniorCalls++;
    assert.equal(evidence.flash_preflight_findings[0].code, "COPY_RETURN_CHECK_MISSING");
    return cleanReview;
  }, blockingMql5SemanticModelIssues, mql5SemanticModelFailedChecks,
  fullHash: () => "test-source-hash", nowIso: () => new Date().toISOString(),
  safeWriteEvent: async () => {}, appendLog: () => {}, summarizeSemanticIssueCodes: () => [], summarizeSemanticIssues: () => []
};
const verify = vm.runInNewContext(`${verificationFunction}\nverifyCompiledCandidateSource`, context);
const verdict = await verify({}, { mql5SemanticReviewEnabled: true, mql5DocsMcpEnabled: false, mql5SemanticFlashPreflightCanBlock: true },
  { source: "void OnTick(){}", strategy_id: "S", variant_id: "V" }, { data: { ok: true, diagnostics: { errors: 0, warnings: 0 } } });
assert.equal(seniorCalls, 1); assert.equal(verdict.approved, true);
context.runMql5SemanticModelReview = async () => ({ ...cleanReview, approved: false, api_usage_correct: false, issues: [{ severity: "error", code: "WRONG_BUFFER", message: "Wrong buffer changes the signal." }] });
const blocked = await verify({}, { mql5SemanticReviewEnabled: true, mql5DocsMcpEnabled: false }, { source: "void OnTick(){}" }, { data: { ok: true, diagnostics: {} } });
assert.equal(blocked.approved, false);
const senior = runner.slice(runner.indexOf("async function runMql5SemanticModelReview"));
const literal = senior.slice(senior.indexOf("const requestedShape = ") + "const requestedShape = ".length, senior.indexOf(";\n  const userMessage"));
const shape = new Function("declaredStrategyFamily", "STRATEGY_FAMILIES", `return ${literal}`)("momentum", STRATEGY_FAMILIES);
assert.equal(shape.observed_strategy_family, STRATEGY_FAMILIES.join(" | "));
const message = buildMql5SemanticReviewUserMessage({ requestedShape: shape, source: "void OnTick(){}" });
const delivered = JSON.parse(message.split("Required JSON shape:\n")[1]);
for (const key of semanticCorrectnessChecks) assert.equal(delivered[key], true);
assert.throws(() => completeResponseShape({ contract: "x".repeat(5000) }, 4000), /never be truncated/);
const clean = { approved: true, confidence: "high", ...Object.fromEntries(semanticCorrectnessChecks.map((key) => [key, true])), issues: [], summary: "No defect found." };
assert.deepEqual(semanticReviewResponseContractErrors(clean), []);
const malformed = { ...clean }; delete malformed.api_usage_correct;
assert.match(semanticReviewResponseContractErrors(malformed).join(";"), /api_usage_correct/);
assert.match(semanticReviewResponseContractErrors({
  ...clean,
  direction_bearing_mechanisms: [{ mechanism: "finite_recent_impulse" }]
}).join(";"), /directional_magnitude_threshold_required/);
assert.deepEqual(semanticReviewResponseContractErrors({
  ...clean,
  direction_bearing_mechanisms: [{
    mechanism: "finite_recent_impulse",
    directional_magnitude_threshold_required: true
  }]
}), []);
assert.match(semanticReviewResponseContractErrors({ ...clean, api_usage_correct: false }).join(";"), /evidenced issue/);
assert.deepEqual(semanticReviewResponseContractErrors({ ...clean, api_usage_correct: false, approved: false, issues: [{ code: "WRONG_API", message: "wrong parameter order" }] }), []);
const repair = buildMql5RepairUserMessage({ diagnostics: { verification: {
  rule_validation: { checks: Object.fromEntries(Array.from({ length: 300 }, (_, i) => [`ok_check_${i}`, true])) },
  static_analysis: { documentation_evidence: "x".repeat(10000), findings: [] },
  failed_model_checks: ["api_usage_correct"],
  model_review: { api_assessments: "x".repeat(12000), issues: [{ code: "ROOT_DEFECT", message: "Use the correct buffer index", suggested_fix: "Read buffer 1" }] }
} }, candidate: { source: "void OnTick(){}" } });
assert.match(repair, /ROOT_DEFECT/); assert.match(repair, /Read buffer 1/); assert.match(repair, /api_usage_correct/);
assert.ok(!repair.includes("ok_check_299"));
assert.equal(repairTransportRetryDelay({ failure_stage: "transport" }, 0), 1000);
assert.equal(repairTransportRetryDelay({ failure_stage: "transport" }, 1), null);
assert.equal(repairTransportRetryDelay({ failure_stage: "http_response", http_status: 429, retry_after_ms: 5000 }, 0), 5000);
assert.equal(repairTransportRetryDelay({ failure_stage: "http_response", http_status: 401 }, 0), null);
assert.equal(repairTransportRetryDelay({ failure_stage: "model_json_parse" }, 0), null);
const rows = [];
for (let i = 0; i < 20; i++) rows.push({ event: "candidate.generated", strategy_id: `S${i}` }, { event: "candidate.terminal_failed", strategy_id: `S${i}` }, { event: "health_audit.completed" });
assert.equal(researchThroughput(rows).source_pipeline_status, "degraded");
assert.equal(researchThroughputProblem(researchThroughput(rows)).needs_human_intervention, true);
for (let i = 20; i < 30; i++) rows.push({ event: "candidate.generated", strategy_id: `S${i}` }, { event: "cycle.completed", strategy_id: `S${i}`, broad_outcome: "rejected" });
assert.equal(researchThroughput(rows).source_pipeline_status, "normal");
assert.equal(researchThroughput(rows).candidates_with_broad_decisions, 10);
const failed = rows.slice(0, 60); for (let i = 20; i < 30; i++) failed.push({ event: "candidate.generated", strategy_id: `S${i}` }, { event: i < 25 ? "cycle.completed" : "candidate.terminal_failed", strategy_id: `S${i}` });
assert.equal(researchThroughput(failed).source_pipeline_status, "recovered_degradation");
assert.equal(researchThroughputProblem(researchThroughput(failed)), null);
assert.equal(researchThroughput([
  { event: "candidate.generated", strategy_id: "SAME", variant_id: "V1" },
  { event: "cycle.completed", strategy_id: "SAME", variant_id: "V1" },
  { event: "candidate.generated", strategy_id: "SAME", variant_id: "V2" },
  { event: "candidate.terminal_failed", strategy_id: "SAME", variant_id: "V2" }
]).settled_source_candidates, 2);
console.log(JSON.stringify({ ok: true, complete_response_contract: true, actionable_repair_diagnostics: true, bounded_transport_recovery: true, throughput_alert: true }));
