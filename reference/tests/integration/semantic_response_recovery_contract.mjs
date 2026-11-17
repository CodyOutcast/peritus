import fs from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";
import { ModelJsonParseError } from "../../services/autonomous_loop/model_json.mjs";
import { semanticReviewResponseContractErrors, semanticCorrectnessChecks } from "../../services/autonomous_loop/semantic_review_contract.mjs";
import { terminalCandidateFailure } from "../../services/autonomous_loop/candidate_failure_policy.mjs";
import { buildMql5SemanticReviewUserMessage } from "../../services/autonomous_loop/model_prompt_budget.mjs";
import { memoryHeadroomStatus } from "../../services/mt5_tools/resource_guard.mjs";
import { candidateResearchPlan } from "../../services/autonomous_loop/research_plan.mjs";

const source = fs.readFileSync("services/autonomous_loop/runner.mjs", "utf8");
const fn = source.slice(source.indexOf("async function runMql5SemanticModelReview"), source.indexOf("function normalizeMql5SemanticModelReview"));
const valid = { approved: true, confidence: "high", ...Object.fromEntries(semanticCorrectnessChecks.map(key => [key, true])), issues: [], summary: "Correct." };
let count = 0;
const context = {
  candidateResearchPlan,
  reasoningModelConfig: () => ({ api_key: "fixture", purpose: "mql5_semantic_review" }),
  mql5SemanticReviewJsonSchema: () => ({}), readText: () => "", authoringRulesPath: "fixture",
  magicNumber: () => 123456,
  strategyFamilyClassifierInstructions: () => "", buildMql5SemanticReviewUserMessage,
  redactStrategyFamilyClassificationSource: value => value,
  MQL5_PERIOD_CURRENT_RUNTIME_CONTRACT: "", MQL5_PRIMARY_EXIT_RUNTIME_CONTRACT: "", MQL5_SESSION_FILTER_RUNTIME_CONTRACT: "",
  filterEvaluationManifestEnabled: () => false, intradayEntryGuardPrompt: () => "",
  normalizeMql5SemanticModelReview: value => ({ ...value, issues: [...value.issues] }),
  semanticReviewResponseContractErrors, ModelJsonParseError, terminalCandidateFailure,
  appendLog: () => {}, sanitizeError: error => error.message, modelCallFailureDetails: () => ({}), summarizeSemanticIssueCodes: () => []
};
const review = vm.runInNewContext(`${fn}\nrunMql5SemanticModelReview`, context);
const candidate = { strategy_family: "portfolio_ea", source: "void OnTick(){}" };
context.deepSeekJson = async () => { if (++count === 1) throw new ModelJsonParseError("Malformed", { char_count: 1 }); return valid; };
assert.equal((await review({}, candidate, {})).approved, true);
assert.equal(count, 2);

context.deepSeekJson = async (_config, messages) => {
  assert.match(messages[0].content, /research_plan_provenance preserves the original baseline as history/);
  assert.match(messages[1].content, /near_miss_refinement/);
  assert.match(messages[1].content, /"Lookback":\s*18/);
  return valid;
};
assert.equal((await review({}, { ...candidate, selected_parameters: { Lookback: 18 },
  parameter_verification_context: { stage: "near_miss_refinement", approved_tunable_inputs: ["Lookback"] }
}, {})).approved, true);

for (const issues of [[null], [{}], ["unexplained"], [{ message: " " }]]) {
  count = 0;
  context.deepSeekJson = async () => { count++; return { ...valid, approved: false, api_usage_correct: false, issues }; };
  await assert.rejects(review({}, candidate, {}), error => error.tiro_error_code === "candidate_semantic_review_response_failed");
  assert.equal(count, 2);
}

for (const failure of [new ModelJsonParseError("Malformed", { char_count: 1 }), Object.assign(new Error("Incomplete"), { failure_stage: "model_completion", finish_reason: "length" })]) {
  count = 0;
  context.deepSeekJson = async () => { count++; throw failure; };
  await assert.rejects(review({}, candidate, {}), error => error.tiro_failure_scope === "candidate" && error.tiro_error_code === "candidate_semantic_review_response_failed");
  assert.equal(count, 2);
}
count = 0;
context.deepSeekJson = async () => { count++; return { ...valid, api_usage_correct: false, approved: false, issues: [{ severity: "error", code: "WRONG_BUFFER", message: "Signal reads the wrong buffer." }] }; };
assert.equal((await review({}, candidate, {})).approved, false);
assert.equal(count, 1);
const outage = Object.assign(new Error("Unavailable"), { failure_stage: "transport" });
context.deepSeekJson = async () => { throw outage; };
await assert.rejects(review({}, candidate, {}), error => error === outage);
assert.equal(terminalCandidateFailure(new ModelJsonParseError("Malformed", { char_count: 1 })).model_response_signature.char_count, 1);
const diagnosticFailure = terminalCandidateFailure(Object.assign(new Error("Incomplete"), {
  model_provider: "fixture", max_tokens: 30000, max_tokens_env: "TIRO_MQL5_SEMANTIC_REVIEW_MAX_TOKENS",
  request_signature: { sha256: "redacted" }
}));
assert.equal(diagnosticFailure.model_provider, "fixture");
assert.equal(diagnosticFailure.max_tokens, 30000);
assert.equal(diagnosticFailure.request_signature.sha256, "redacted");

const server = fs.readFileSync("openclaw/plugins/tiro-tools/server.mjs", "utf8");
const numeric = server.slice(server.indexOf("function numericOrNull"), server.indexOf("function metricValue"));
const converters = vm.runInNewContext(`${numeric}\n({numericOrNull,integerOrNull})`);
for (const value of [null, undefined, "", " ", false, [], [1], {}, Infinity, NaN]) {
  assert.equal(converters.numericOrNull(value), null);
  assert.equal(converters.integerOrNull(value), null);
  assert.equal(memoryHeadroomStatus({ free_gb: value, used_pct: 60 }).ok, true);
}
assert.equal(converters.numericOrNull(0), 0);
assert.equal(converters.integerOrNull("7"), 7);
console.log(JSON.stringify({ ok: true, bounded_same_source_response_retry: true, candidate_failure_scope: true, missing_metrics_preserved: true }));
