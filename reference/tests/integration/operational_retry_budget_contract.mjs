import { refinedBackboneTunables } from "../../services/autonomous_loop/refinement_edits.mjs";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { extractJsonObject, ModelJsonParseError } from "../../services/autonomous_loop/model_json.mjs";
import { repairTransportRetryDelay, semanticReviewResponseContractErrors } from "../../services/autonomous_loop/semantic_review_contract.mjs";
import { createModelProviderFallback } from "../../services/model_http_transport.mjs";
import { mt5RunAttemptLimit } from "../../services/autonomous_loop/optimizer_policy.mjs";
import { terminalCandidateFailure } from "../../services/autonomous_loop/candidate_failure_policy.mjs";
import { candidateResearchPlan } from "../../services/autonomous_loop/research_plan.mjs";
import { extractMql5Functions } from "../../services/mql5_validation/mql5_primitives.mjs";
import { validateCrossConditionParameters } from "../../services/autonomous_loop/condition_parameters.mjs";

const runner = readFileSync(new URL("../../services/autonomous_loop/runner.mjs", import.meta.url), "utf8").replace(/\r\n/g, "\n");
function definition(name) {
  const match = new RegExp(`^(?:async )?function ${name}\\(`, "m").exec(runner);
  assert.ok(match, name);
  const rest = runner.slice(match.index);
  const end = /\n(?:async )?function \w+\(/.exec(rest);
  return end ? rest.slice(0, end.index) : rest;
}
function fixture(responses, extra = {}) {
  const calls = [], logs = [];
  const fallback = createModelProviderFallback();
  const context = {
    extractJsonObject, ModelJsonParseError, repairTransportRetryDelay, terminalCandidateFailure, candidateResearchPlan,
    objectOrDefault: (value, fallback) => value || fallback,
    sanitizeError: error => error.message, appendLog: event => logs.push(event),
    annotateModelCallError: () => {}, modelCallFailureDetails: () => ({}),
    modelRequestSignature: () => ({}), modelOutputSignature: () => ({}), sleep: async () => {},
    deepSeekChatWithRouteFallback: (config, messages, onAttempt) => fallback(config, async active => {
      calls.push({ config: active, messages });
      const next = responses.shift();
      if (next instanceof Error) throw next;
      assert.notEqual(next, undefined, "No unexpected paid model attempt is permitted.");
      return JSON.stringify(next);
    }, { onAttempt }),
    ...extra
  };
  vm.createContext(context);
  for (const name of ["isFilterEvaluationSourceContractError", "modelLengthRecovery", "modelMissingContentRecovery", "deepSeekJson", "repairModelJson"]) {
    vm.runInContext(definition(name), context);
  }
  return { context, calls, logs };
}
const config = { provider: "deepseek", base_url: "mock", model: "mock", purpose: "near_miss_refinement", max_tokens: 30000 };
const messages = [{ role: "system", content: "Return JSON." }, { role: "user", content: "source" }];
const lengthError = () => Object.assign(new Error("Output truncated"), { finish_reason: "length", failure_stage: "model_completion" });
const filterError = () => new Error("Filtered candidate source violates the UseFilters contract");

// Length recovery followed by an invalid draft must not buy two more completions.
let test = fixture([lengthError(), { source: "private rejected draft", change_rationale: "refine" }]);
const budget = { remaining: 2 };
await assert.rejects(test.context.deepSeekJson({ ...config, validate_response: () => { throw filterError(); } }, messages, budget),
  error => error.failure_stage === "model_response_validation" && error.refinement_source === "private rejected draft"
    && !JSON.stringify(error).includes("private rejected draft"));
assert.equal(test.calls.length, 2);
assert.equal(budget.remaining, 0);
assert.equal(budget.modelConfig.max_tokens, 60000);
await assert.rejects(test.context.deepSeekJson(config, messages, budget), /exhausted/);
assert.equal(test.calls.length, 2);

// Length recovery uses the enlarged allowance within this task.
test = fixture([lengthError(), { ok: true }]);
const stickyBudget = { remaining: 2 };
await test.context.deepSeekJson(config, messages, stickyBudget);
assert.equal(test.calls[1].config.max_tokens, 60000);
assert.equal(stickyBudget.modelConfig.max_tokens, 60000);

// A second transport failure after length recovery cannot start a third call.
test = fixture([lengthError(), Object.assign(new Error("Network"), { failure_stage: "transport" })]);
await assert.rejects(test.context.repairModelJson({ ...config, purpose: "source_repair" }, messages), /Network/);
assert.equal(test.calls.length, 2);

// Exhausted primary/fallback transport chains must never be restarted by source repair.
test = fixture([Object.assign(new Error("Primary network"), { failure_stage: "transport" }),
  Object.assign(new Error("Fallback network"), { failure_stage: "transport" })]);
await assert.rejects(test.context.repairModelJson({ ...config, purpose: "source_repair", route_fallback: {
  provider: "deepseek", base_url: "fallback", model: "fallback"
} }, messages), error => error.route_fallback_exhausted && error.retryable === false);
assert.equal(test.calls.length, 2);
assert.equal(repairTransportRetryDelay({ failure_stage: "transport", retryable: false }, 0), null);
assert.equal(repairTransportRetryDelay({ failure_stage: "transport", route_fallback_exhausted: true }, 0), null);
assert.equal(repairTransportRetryDelay({ failure_stage: "transport" }, 0), 1000);

// An isolated transient transport error still recovers once.
test = fixture([Object.assign(new Error("Network"), { failure_stage: "transport" }), { source: "fixed" }]);
assert.equal((await test.context.repairModelJson({ ...config, purpose: "source_repair" }, messages)).source, "fixed");
assert.equal(test.calls.length, 2);

function refinementFixture(responses) {
  const metadata = { strategy_family: "momentum", strategy_name: "parent", filters: [], parameter_manifest: {} };
  const test = fixture(responses, {
    workspaceRoot: ".", authoringRulesPath: "unused", join: (...args) => args.join("/"), readText: () => "",
    mql5PrimitivePromptGuide: () => "", metadataForCondition: () => metadata,
    parentRefinementStrategyFamily: () => "momentum", candidateFromConditionSource: () => metadata,
    routineModelConfig: (_, __, options) => ({ ...config, api_key: "mock", purpose: options.purpose, validate_response: options.validateResponse }),
    nearMissRefinementJsonSchema: () => ({}), intradayEntryGuardPrompt: () => "",
    refinedBackboneTunables, extractMqlInputs: () => [], extractMql5Functions,
    filterEvaluationManifestEnabled: () => false, historicalResearchManifest: value => value,
    approvedTunableNames: () => new Set(), fixedParameterNames: () => new Set(), riskParameterNames: () => new Set(),
    objectOrDefault: (value, fallback) => value || fallback,
    normalizeCandidate: value => value,
    validateNearMissRefinementResponse: response => {
      if (response.source === "bad draft") throw filterError();
      return response;
    }
  });
  vm.runInContext(definition("generateRefinementCandidate"), test.context);
  test.run = () => test.context.generateRefinementCandidate({ modelMaxTokens: 30000 }, {
    strategy_id: "parent", variant_id: "V2", parent_variant_id: "V1", symbol: "US30", timeframe: "M15"
  }, { condition_id: "condition" }, "original parent", { stage: "forward", reason: "near miss" });
  return test;
}
test = refinementFixture([{ source: "bad draft", change_rationale: "refine" }, { source: "fixed draft", change_rationale: "wiring" }]);
assert.equal((await test.run()).source, "fixed draft");
assert.equal(test.calls.length, 2);
assert.match(test.calls[1].messages[1].content, /bad draft/);
assert.ok(!test.calls[1].messages[1].content.includes("original parent"));
test = refinementFixture([lengthError(), { source: "bad draft", change_rationale: "refine" }]);
await assert.rejects(test.run(), /UseFilters/);
assert.equal(test.calls.length, 2);
test = refinementFixture([{ source: "bad draft", change_rationale: "refine" }, lengthError()]);
await assert.rejects(test.run(), /truncated/);
assert.equal(test.calls.length, 2);

// A response repair stays on the working fallback instead of revisiting a failed provider.
test = refinementFixture([Object.assign(new Error("Primary network"), { failure_stage: "transport" }),
  { source: "bad draft", change_rationale: "refine" }, { source: "fixed draft", change_rationale: "wiring" }]);
test.context.routineModelConfig = (_, __, options) => ({ ...config, api_key: "mock", purpose: options.purpose,
  validate_response: options.validateResponse, route_fallback: { provider: "deepseek", base_url: "fallback", model: "fallback" } });
assert.equal((await test.run()).source, "fixed draft");
assert.deepEqual(test.calls.map(call => call.config.base_url), ["mock", "fallback", "fallback"]);

// Cross-condition response repair and generic length recovery share the same
// budget. A forbidden risk change must never trigger a third model completion.
const forbiddenRisk = { parameters: { RiskPercent: 2 }, change_rationale: "Invalid risk change" };
for (const responses of [[lengthError(), forbiddenRisk], [forbiddenRisk, lengthError()],
  [new ModelJsonParseError("Malformed response", {}), forbiddenRisk]]) {
  const metadata = { parameter_manifest: { thesis_inputs: ["Lookback"] } };
  test = fixture(responses, {
    metadataForCondition: () => metadata, candidateFromConditionSource: () => metadata,
    extractMqlInputs: () => [{ name: "Lookback", type: "int", value: 24 }, { name: "RiskPercent", type: "double", value: 1 }],
    fixedParameterNames: () => new Set(), riskParameterNames: () => new Set(["RiskPercent"]),
    collectNamedValues: (values, set) => { for (const value of values || []) set.add(value); },
    conditionInputParameters: () => ({}), validateCrossConditionParameters,
    routineModelConfig: (_, __, options) => ({ ...config, api_key: "mock", json_schema: options.jsonSchema, validate_response: options.validateResponse })
  });
  vm.runInContext(definition("generateCrossConditionAdaptationCandidate"), test.context);
  await assert.rejects(test.context.generateCrossConditionAdaptationCandidate({ modelMaxTokens: 30000 },
    { symbol: "EURUSD", timeframe: "M30" }, {}, "parent source"), /cannot change|truncated/);
  assert.equal(test.calls.length, 2);
}

// Source repair includes local normalization, transport and length under the same cap.
test = fixture([lengthError(), { source: "bad draft" }], {
  routineModelConfig: () => ({ ...config, api_key: "mock", purpose: "source_repair" }),
  safeId: value => value, magicNumber: () => 123, mq5SourceJsonSchema: () => ({}),
  buildMql5RepairUserMessage: () => "repair", mql5PrimitivePromptGuide: () => "",
  filterEvaluationManifestEnabled: () => false, intradayEntryGuardPrompt: () => "",
  MQL5_PERIOD_CURRENT_RUNTIME_CONTRACT: "", MQL5_PRIMARY_EXIT_RUNTIME_CONTRACT: "", MQL5_SESSION_FILTER_RUNTIME_CONTRACT: "",
  requireNonEmptyString: value => value, normalizeCandidate: () => { throw filterError(); }
});
vm.runInContext(definition("repairCandidate"), test.context);
await assert.rejects(test.context.repairCandidate({}, {
  strategy_id: "S", variant_id: "V", source: "parent", source_origin: "test", primary_exit_mode: "other"
}, { issue_kind: "validation" }), error => error.tiro_error_code === "candidate_validation_repair_failed");
assert.equal(test.calls.length, 2);

// Semantic review must fail closed after truncated then malformed output, with no hidden restart.
test = fixture([lengthError(), "not a JSON object"], {
  reasoningModelConfig: () => ({ ...config, api_key: "mock", purpose: "mql5_semantic_review" }),
  mql5SemanticReviewJsonSchema: () => ({}), readText: () => "", authoringRulesPath: "mock", magicNumber: () => 123,
  strategyFamilyClassifierInstructions: () => "", buildMql5SemanticReviewUserMessage: () => "review",
  redactStrategyFamilyClassificationSource: value => value, filterEvaluationManifestEnabled: () => false,
  MQL5_PERIOD_CURRENT_RUNTIME_CONTRACT: "", MQL5_PRIMARY_EXIT_RUNTIME_CONTRACT: "", MQL5_SESSION_FILTER_RUNTIME_CONTRACT: "",
  intradayEntryGuardPrompt: () => "", semanticReviewResponseContractErrors, summarizeSemanticIssueCodes: () => []
});
vm.runInContext(definition("runMql5SemanticModelReview"), test.context);
await assert.rejects(test.context.runMql5SemanticModelReview({}, {
  strategy_family: "portfolio_ea", source: "void OnTick(){}"
}, {}), error => error.tiro_error_code === "candidate_semantic_review_response_failed");
assert.equal(test.calls.length, 2);

// Portfolio report retries own the count; fatal/completed reports never repeat.
let mt5Calls = 0;
let result = { data: { native_report_missing: true, report_exists: false } };
const mt5Context = {
  process: { env: {} }, intEnv: (_key, fallback) => fallback, mt5RunAttemptLimit,
  mt5RunFailureSummary: () => ({}), appendLog: () => {}, sleep: async () => {},
  callToolResult: async () => { mt5Calls++; return structuredClone(result); }
};
vm.createContext(mt5Context);
for (const name of ["retryableMissingMt5Report", "callMt5RunTest", "runPortfolioEvidenceMt5WithRetries"]) {
  vm.runInContext(definition(name), mt5Context);
}
await mt5Context.runPortfolioEvidenceMt5WithRetries({}, {});
assert.equal(mt5Calls, 2);
mt5Calls = 0;
await mt5Context.callMt5RunTest({}, {});
assert.equal(mt5Calls, 2);
for (const data of [{ report_exists: true }, { native_report_missing: true, fatal_log_match: true },
  { native_report_missing: true, failure_category: "fatal" }, { native_report_missing: false }]) {
  mt5Calls = 0; result = { data };
  await mt5Context.runPortfolioEvidenceMt5WithRetries({}, {});
  assert.equal(mt5Calls, 1);
}
console.log(JSON.stringify({ ok: true, portfolio_total_tool_attempts: 2, combined_model_route_attempts: 2,
  exhausted_provider_chain_not_restarted: true, rejected_draft_preserved: true,
  semantic_review_fails_closed: true, live_model_or_mt5_calls: 0 }));
