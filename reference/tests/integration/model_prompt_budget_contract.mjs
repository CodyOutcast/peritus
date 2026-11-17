import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  assembleCandidateIdeaUserMessage,
  boundedJsonExcerpt,
  boundedTextExcerpt,
  buildMql5RepairUserMessage,
  buildMql5FlashPreflightUserMessage,
  buildMql5SemanticReviewUserMessage,
  candidateIdeaPromptLimits,
  compactMql5SourceExcerpt,
  mql5FlashPreflightPromptLimits,
  mql5RepairPromptLimits,
  mql5SemanticReviewPromptLimits
} from "../../services/autonomous_loop/model_prompt_budget.mjs";

const candidateContext = boundedJsonExcerpt({
  occupied_alpha_cores: Array.from({ length: 100 }, (_, index) => ({
    id: `core-${index}`,
    narrative: "material lifecycle evidence ".repeat(100)
  }))
}, candidateIdeaPromptLimits.memory_guidance_chars);
assert.ok(candidateContext.length <= candidateIdeaPromptLimits.memory_guidance_chars);
assert.match(candidateContext, /core-0/);
assert.match(candidateContext, /core-7/);
assert.doesNotMatch(candidateContext, /core-8/);
assert.doesNotThrow(() => JSON.parse(candidateContext));
const searchYieldContext = boundedJsonExcerpt({
  occupied_alpha_cores: Array.from({ length: 12 }, (_, index) => ({
    strategy_id: `occupied-${index}`,
    core: { reference: `reference-${index}`, entry_trigger: `trigger-${index}` }
  }))
}, candidateIdeaPromptLimits.search_yield_chars, { maxArrayItems: 16, maxStringChars: 100 });
assert.match(searchYieldContext, /occupied-11/);
assert.doesNotThrow(() => JSON.parse(searchYieldContext));
const candidateMaximumContext = assembleCandidateIdeaUserMessage([
  "fixed candidate instructions and identifiers",
  ...Object.entries(candidateIdeaPromptLimits)
    .filter(([key]) => key.endsWith("_chars") && key !== "user_message_chars")
    .map(([, limit]) => "x".repeat(limit))
]);
assert.ok(candidateMaximumContext.length <= candidateIdeaPromptLimits.user_message_chars);
assert.throws(
  () => assembleCandidateIdeaUserMessage("x".repeat(candidateIdeaPromptLimits.user_message_chars + 1)),
  /candidate-idea prompt exceeded bounded payload policy/i
);

const longSource = Array.from({ length: 1200 }, (_, index) => (
  index % 10 === 0
    ? `// comment ${index} that should not consume the Flash prompt budget`
    : `double Rule${index}(){ return Close[${index % 4}] + ${index}; }`
)).join("\r\n");
const sourceExcerpt = compactMql5SourceExcerpt(longSource);
assert.ok(sourceExcerpt.length <= mql5FlashPreflightPromptLimits.source_chars);
assert.ok(sourceExcerpt.includes("Rule1"), "The bounded source excerpt must retain the source head.");
assert.ok(sourceExcerpt.includes("Rule1199"), "The bounded source excerpt must retain the source tail.");
assert.ok(!sourceExcerpt.includes("comment 0"), "Full-line comments should not spend Flash prompt budget.");

const userMessage = buildMql5FlashPreflightUserMessage({
  metadata: { rule_summary: "r".repeat(12000), filters: Array(30).fill("filter evidence") },
  evidence: {
    compiler: { errors: 0, warnings: 0, diagnostic_lines: Array(50).fill("diagnostic") },
    static_analysis: { ok: true, findings: Array(50).fill({ message: "m".repeat(1000) }) }
  },
  authoringRules: Array(100).fill("- Verify entry, exit, risk, stop, session, and CopyBuffer behavior.").join("\n"),
  source: longSource,
  requestedShape: { approved: false, issues: [] }
});
assert.ok(userMessage.length <= mql5FlashPreflightPromptLimits.user_message_chars);
assert.ok(userMessage.includes("MQL5 source excerpt"));
assert.equal(boundedTextExcerpt("short", 200), "short");

const semanticSource = Array.from(
  { length: 500 },
  (_, index) => `double SemanticRule${index}(){ return ${index}; }`
).join("\n");
const semanticMessage = buildMql5SemanticReviewUserMessage({
  metadata: { rule_summary: "r".repeat(12000), filters: Array(30).fill("filter evidence") },
  evidence: {
    compiler: { errors: 0, warnings: 0, diagnostic_lines: Array(50).fill("diagnostic") },
    static_analysis: {
      ok: true,
      api_calls: Array(100).fill({ name: "CopyBuffer", irrelevant_raw_call_detail: "x".repeat(1000) }),
      findings: Array(50).fill({ message: "m".repeat(1000) })
    }
  },
  authoringRules: Array(500).fill("- Verify entry, exit, risk, stop, session, and CopyBuffer behavior.").join("\n"),
  source: semanticSource,
  requestedShape: { approved: false, issues: [] }
});
assert.ok(semanticMessage.length <= mql5SemanticReviewPromptLimits.user_message_chars);
assert.ok(semanticMessage.includes(semanticSource), "Semantic review must retain the complete in-budget source.");
assert.ok(!semanticMessage.includes("irrelevant_raw_call_detail"), "Raw static-analysis call lists should not bloat semantic review.");
assert.throws(() => buildMql5SemanticReviewUserMessage({
  source: "x".repeat(mql5SemanticReviewPromptLimits.source_chars + 1)
}), /source exceeded semantic-review payload policy/i);

const repairSource = Array.from({ length: 900 }, (_, index) => `double RepairRule${index}(){ return ${index}; }`).join("\n");
const repairMessage = buildMql5RepairUserMessage({
  instructions: ["Repair the candidate.", "Return a compact patch."],
  issueKind: "source_semantic_verification",
  diagnostics: { issues: Array(100).fill({ message: "d".repeat(1000) }) },
  primitiveGuide: "p".repeat(20000),
  candidate: {
    strategy_id: "REPAIR-BUDGET",
    alpha_spec_locked: true,
    rule_summary: "r".repeat(12000),
    source: repairSource
  }
});
assert.ok(repairMessage.length <= mql5RepairPromptLimits.user_message_chars);
assert.ok(repairMessage.includes(repairSource), "Repair prompt must retain the complete in-budget source.");
assert.ok(repairMessage.includes('"source": "<complete repaired MQL5 source>"'));
assert.ok(!repairMessage.includes("same schema"));
assert.throws(() => buildMql5RepairUserMessage({
  candidate: { source: "x".repeat(mql5RepairPromptLimits.source_chars + 1) }
}), /source exceeded repair payload policy/i);

const runner = readFileSync(resolve("services/autonomous_loop/runner.mjs"), "utf8");
const longBuildPath = `C:\\Tiro\\${"build_directory\\".repeat(30)}source.mq5`;
const compileRepairMessage = buildMql5RepairUserMessage({
  issueKind: "compile",
  diagnostics: {
    errors: 1,
    warnings: 0,
    error_lines: [`${longBuildPath}(3,4) : error 199: wrong parameters count`],
    compile_log_tail: `${"including standard library\n".repeat(150)}${longBuildPath} : information: info    built-in: bool ArraySort(T&[...])`,
    failure_reason: "compile_errors"
  },
  candidate: { source: "void OnTick(){\n   double samples[3];\n   ArraySort(samples, 3, 0);\n}" }
});
assert.match(compileRepairMessage, /error 199: wrong parameters count/);
assert.match(compileRepairMessage, /built-in: bool ArraySort/);
assert.match(compileRepairMessage, /3: ArraySort\(samples, 3, 0\);/);
assert.ok(!compileRepairMessage.includes("build_directory"), "Paths must not displace actionable compiler evidence.");
assert.ok(compileRepairMessage.length < 2500);
const management = readFileSync(resolve("services/management_api/server.mjs"), "utf8");
assert.ok(runner.includes('retry_event: "model.call_length_retry"'));
assert.ok(runner.includes('recovered_event: "model.call_length_retry_recovered"'));
assert.ok(runner.includes('retry_event: "model.call_empty_retry"'));
assert.ok(runner.includes('recovered_event: "model.call_empty_retry_recovered"'));
assert.ok(runner.includes("function modelMissingContentRecovery"));
assert.ok(runner.includes("modelCallFailureDetails(error)"));
assert.ok(runner.includes("response_signature: modelOutputSignature(payload)"));
assert.ok(runner.includes("duplicateAdjudicationObligations(searchData)"));
assert.ok(runner.includes("enforceDuplicateAlphaAdjudicationPromptBudget(messages)"));
assert.ok(runner.includes("prompt_char_count: promptCharCount"));
assert.ok(runner.includes('model_payload_policy_version: "bounded_json_v8"'));
assert.ok(runner.includes("assembleCandidateIdeaUserMessage"));
assert.ok(runner.includes("candidate_idea_prompt_max_chars"));
assert.ok(runner.includes("modelThinkingEffortForPurpose(purpose, legacyRole)"));
assert.ok(runner.includes("deepSeekThinkingRequestFields(modelConfig.provider, modelConfig.thinking_effort)"));
assert.ok(runner.includes("modelProviderOverride: loopConfig.modelRetryProvider"));
assert.ok(runner.includes("retryLoopConfig"));
assert.ok(runner.includes('event: "model.call_completed"'));
assert.ok(runner.includes('mql5_semantic_flash_preflight_thinking_effort: "none"'));
assert.ok(runner.includes('event: "candidate.semantic_review_completed"'));
assert.ok(runner.includes('TIRO_AUTONOMOUS_REPAIR_MAX_TOKENS", 40000'));
assert.ok(runner.includes('payload_policy_version: "bounded_repair_patch_v1"'));
assert.ok(runner.includes('event: "candidate.repair_validation_retry"'));
assert.ok(runner.includes("repair_response_validation: sanitizeError(error)"));
assert.ok(management.includes("repairProblemHasLaterBoundedPolicy"));
assert.ok(management.includes("boundedRepairModelPayloadPolicyActive"));
assert.ok(management.includes("modelProblemHasLaterPurposeRecovery"));
assert.ok(management.includes("boundedJsonModelPayloadPolicyActive"));
assert.ok(management.includes("flashPreflightNonThinkingPolicyActive"));

console.log(JSON.stringify({
  ok: true,
  flash_user_message_chars: userMessage.length,
  flash_user_message_limit: mql5FlashPreflightPromptLimits.user_message_chars,
  semantic_user_message_chars: semanticMessage.length,
  semantic_user_message_limit: mql5SemanticReviewPromptLimits.user_message_chars,
  candidate_idea_user_message_limit: candidateIdeaPromptLimits.user_message_chars,
  redacted_length_retry_contract: true,
  purpose_recovery_contract: true
}, null, 2));
