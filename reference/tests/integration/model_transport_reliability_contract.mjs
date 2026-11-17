import assert from "node:assert/strict";
import { createServer } from "node:http";
import { Agent } from "undici";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { modelHttpRequest, modelTransportErrorCode, createModelProviderFallback, isRetryableModelProviderFailure, parseModelProviderEnvelope } from "../../services/model_http_transport.mjs";
import { modelProblemEvidence } from "../../services/management_api/model_problem_evidence.mjs";
import { deepSeekProviderConfig, deepSeekRequestMaxTokens, deepSeekChatCompletionsUrl, deepSeekThinkingRequestFields } from "../../services/deepseek_provider.mjs";
import { modelRoutingPolicy, modelRouteForPurpose } from "../../services/model_routing_policy.mjs";
import { modelThinkingEffortForPurpose, normalizeModelThinkingEffort } from "../../services/autonomous_loop/model_thinking_policy.mjs";
import { deepSeekCompatibleActualUsage } from "../../services/model_usage.mjs";

const server = createServer((req, res) => {
  if (req.url === "/body") { res.writeHead(200); res.write("{"); return; }
  setTimeout(() => { res.writeHead(200, { "content-type": "application/json" }); res.end('{"ok":true}'); }, 100);
});
await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
const url = `http://127.0.0.1:${server.address().port}`;
const dispatcher = new Agent({ headersTimeout: 20, bodyTimeout: 20 });
try {
  // Explicit request timeout must override a shorter HTTP-client default.
  const response = await modelHttpRequest(url, { dispatcher, timeoutMs: 1000, method: "GET", signal: AbortSignal.timeout(1000) });
  assert.equal(response.ok, true);
  assert.deepEqual(JSON.parse(await response.text()), { ok: true });
  await assert.rejects(modelHttpRequest(url, { dispatcher, timeoutMs: 1000, signal: AbortSignal.timeout(25) }));
  const body = await modelHttpRequest(`${url}/body`, { dispatcher, timeoutMs: 1000, signal: AbortSignal.timeout(50) });
  await assert.rejects(body.text());
  assert.equal(modelTransportErrorCode({ message: "secret", cause: { code: "UND_ERR_HEADERS_TIMEOUT" } }), "UND_ERR_HEADERS_TIMEOUT");
  assert.equal(modelTransportErrorCode({ code: "https://secret", cause: { code: "ECONNRESET" } }), "ECONNRESET");
} finally {
  await dispatcher.destroy();
  server.closeAllConnections();
  await new Promise(resolve => server.close(resolve));
}
const failure = { at: "2026-09-16T00:00:00Z", event: "model.call_failed", purpose: "candidate_idea_generation", message: "DeepSeek request ended before a model response was received (fetch failed).", request_signature: { sha256_16: "a" } };
const propagated = { ...failure, at: "2026-09-16T00:00:01Z", event: "cycle.failed", strategy_id: "affected-strategy" };
const retry = { ...failure, at: "2026-09-16T00:06:00Z" };
const different = { ...failure, purpose: "near_miss_refinement" };
const evidence = modelProblemEvidence([failure, { ...failure }, propagated, retry, different], {
  eventOf: e => e.event, timeOf: e => e.at, purposeOf: e => e.purpose
});
assert.equal(evidence.length, 3);
assert.deepEqual(evidence[0].related_strategy_ids, ["affected-strategy"]);
const runner = readFileSync("services/autonomous_loop/runner.mjs", "utf8");
const code = runner.slice(runner.indexOf("function modelLengthRecovery"), runner.indexOf("function modelMissingContentRecovery"));
const recover = vm.runInNewContext(`${code}\nmodelLengthRecovery`);
const recovery = recover({ finish_reason: "length" }, { purpose: "near_miss_refinement", max_tokens: 30000 }, [{ role: "system", content: "Refine" }]);
assert.equal(recovery.modelConfig.max_tokens, 60000);
assert.match(recovery.messages[0].content, /change_rationale/);
assert.match(recovery.messages[0].content, /bounded edits/);
assert.match(recovery.messages[0].content, /Never return full source/);
assert.equal(recover({ finish_reason: "length" }, { purpose: "near_miss_refinement", max_tokens: 60000 }, []), null);
let clock = 1;
const run = createModelProviderFallback({ now: () => clock });
const config = {
  provider: "deepinfra", base_url: "https://deepinfra.test", model: "flash",
  max_tokens: 131072, thinking_effort: "high", timeout_ms: 420000,
  route_fallback: { provider: "deepseek", base_url: "https://official.test", model: "deepseek-flash", max_tokens: 40000 }
};
const attempts = [];
const unavailable = async active => {
  attempts.push(active);
  if (active.provider === "deepinfra") throw Object.assign(new Error("Capacity"), { http_status: 429 });
  return "recovered";
};
for (let i = 0; i < 3; i++) {
  const result = await run(config, unavailable);
  assert.equal(result.modelConfig.provider, "deepseek");
  assert.equal(result.modelConfig.thinking_effort, "high");
  assert.equal(result.modelConfig.max_tokens, 40000);
  assert.equal(result.modelConfig.timeout_ms, 420000);
  assert.equal(result.modelConfig.route_fallback, null);
  assert.equal(attempts.at(-2).max_tokens, 131072);
  assert.equal(attempts.at(-2).operation_id, attempts.at(-1).operation_id);
}
attempts.length = 0;
await run(config, unavailable);
assert.deepEqual(attempts.map(a => a.provider), ["deepseek"], "cooldown must bypass DeepInfra across tasks");
clock += 5 * 60 * 1000;
let finishProbe;
const probe = run(config, () => new Promise(resolve => { finishProbe = resolve; }));
attempts.length = 0;
await run(config, unavailable);
assert.deepEqual(attempts.map(a => a.provider), ["deepseek"], "only one half-open probe may run");
finishProbe("healthy");
assert.equal((await probe).modelConfig.provider, "deepinfra");
assert.equal((await run(config, async () => "healthy")).modelConfig.max_tokens, 131072);
const rolling = createModelProviderFallback({ now: () => clock });
for (let i = 0; i < 3; i++) { await rolling(config, unavailable); clock += 9 * 60 * 1000; }
attempts.length = 0;
await rolling(config, unavailable);
assert.deepEqual(attempts.map(a => a.provider), ["deepinfra", "deepseek"], "failures spread across more than ten minutes must not open the circuit");

const isolated = createModelProviderFallback({ now: () => clock });
let authAttempts = 0;
await assert.rejects(isolated(config, async () => {
  authAttempts++;
  throw Object.assign(new Error("Auth"), { http_status: 401, failure_stage: "http_response" });
}), /Auth/);
assert.equal(authAttempts, 1, "authentication errors must not trigger provider fallback");
let exhaustedAttempts = 0;
await assert.rejects(isolated(config, async () => {
  exhaustedAttempts++;
  throw Object.assign(new Error("Network"), { failure_stage: "response_body_read" });
}), error => error.route_fallback_exhausted === true && error.retryable === false && !isRetryableModelProviderFailure(error));
assert.equal(exhaustedAttempts, 2, "a provider chain must be exhausted after primary and fallback");
const reverse = await createModelProviderFallback()( {
  ...config.route_fallback, route_fallback: { ...config, route_fallback: undefined }
}, async active => {
  if (active.provider === "deepseek") throw Object.assign(new Error("Server"), { http_status: 503 });
  return "review";
});
assert.equal(reverse.modelConfig.max_tokens, 131072, "official review fallback must retain DeepInfra's full allowance");
function functionSource(source, name) {
  const start = new RegExp(`(?:async )?function ${name}\\(`).exec(source)?.index;
  assert.notEqual(start, undefined, name);
  const next = /\n(?:async )?function \w+\(/g;
  next.lastIndex = start + 10;
  return source.slice(start, next.exec(source)?.index || source.length);
}
const env = { TIRO_MODEL_ROUTING_MODE: "task_tiered", DEEPSEEK_API_KEY: "official-fixture", DEEPINFRA_API_KEY: "infra-fixture" };
const globals = {
  process: { env }, deepSeekProviderConfig, deepSeekRequestMaxTokens, deepSeekChatCompletionsUrl,
  deepSeekThinkingRequestFields, modelRoutingPolicy, modelRouteForPurpose,
  modelThinkingEffortForPurpose, normalizeModelThinkingEffort, deepSeekCompatibleActualUsage,
  parseModelProviderEnvelope,
  randomBytes: () => ({ toString: () => "fixture-operation" })
};
const taskConfig = vm.runInNewContext([
  "taskModelConfig", "modelConfigMaxTokens", "modelConfigTimeoutMs"
].map(name => functionSource(runner, name)).join("\n") + "\ntaskModelConfig", globals);
for (const purpose of ["candidate_source_generation", "near_miss_refinement", "source_repair", "repair_validation"]) {
  const task = taskConfig({ modelRoutingPolicy: modelRoutingPolicy(env), modelMaxTokens: 30000,
    modelTimeoutMs: 420000, deepInfraCandidateFailFast: true }, 0, { purpose }, "routine");
  assert.equal(task.provider, "deepinfra");
  assert.equal(task.max_tokens, 131072);
  assert.equal(task.thinking_effort, "high");
  assert.equal(task.route_fallback.provider, "deepseek");
  assert.equal(task.route_fallback.max_tokens, 5000); // Preserve the existing caller's official limit.
}
// Inspect the production source generator's actual provider requests before any
// paid call. Complete-source output needs the larger allowance on fallback too.
let sourceTask;
const configured = new Error("Source route configured");
const sourceGenerator = vm.runInNewContext(`${functionSource(runner, "generateCandidateSource")}\ngenerateCandidateSource`, {
  readText: () => "", authoringRulesPath: "fixture", mql5PrimitivePromptGuide: () => "",
  mq5SourceJsonSchema: () => ({}),
  modelConfigMaxTokens: (value, fallback) => Number(value) > 0 ? Number(value) : fallback,
  routineModelConfig: (loop, temperature, options) => {
    sourceTask = taskConfig(loop, temperature, options, "routine");
    throw configured;
  }
});
for (const [modelMaxTokens, modelRetryMaxTokens, expected] of [[30000, undefined, 60000], [30000, 50000, 50000], [80000, 60000, 80000]]) {
  await assert.rejects(sourceGenerator({ modelRoutingPolicy: modelRoutingPolicy(env), modelMaxTokens,
    modelRetryMaxTokens, modelTimeoutMs: 420000 }, {}), error => error === configured);
  assert.equal(sourceTask.max_tokens, 131072);
  assert.equal(sourceTask.route_fallback.max_tokens, expected);
  assert.equal(sourceTask.timeout_ms, 420000);
}
const management = readFileSync("services/management_api/server.mjs", "utf8");
const requests = [];
const manual = vm.runInNewContext([
  "manualSummaryModelConfig", "deepSeekManualJson", "deepSeekManualJsonAttempt"
].map(name => functionSource(management, name)).join("\n") + "\n({ config: manualSummaryModelConfig, run: deepSeekManualJson })", {
  ...globals, AbortController, setTimeout, clearTimeout,
  managementIntEnv: (_name, fallback) => fallback, managementNumberEnv: (_name, fallback) => fallback,
  modelProviderFallback: createModelProviderFallback(), extractJsonObjectFromText: JSON.parse,
  budget: { guard: async (_entry, fn) => fn() },
  modelHttpRequest: async (url, options) => {
    const body = JSON.parse(options.body);
    requests.push({ host: url.host, body });
    if (url.host === "api.deepinfra.com") return { status: 429, ok: false, text: async () => "overloaded" };
    const truncated = body.max_tokens === 8000;
    return { status: 200, ok: true, headers_received_at: Date.now(), text: async () => JSON.stringify({
      choices: [{ finish_reason: truncated ? "length" : "stop", message: { content: truncated ? "" : '{"summary":"complete"}' } }]
    }) };
  }
});
assert.equal((await manual.run(manual.config(), [{ role: "user", content: "Summarize" }])).summary, "complete");
assert.deepEqual(requests.map(r => r.body.max_tokens), [131072, 8000, 16000]);
assert.deepEqual(requests.map(r => r.body.reasoning_effort), ["low", "low", "low"]);
assert.equal(requests[0].body.fail_fast, true);
assert.deepEqual(requests[1].body.thinking, { type: "enabled" });
assert.deepEqual(requests.map(r => r.host), ["api.deepinfra.com", "api.deepseek.com", "api.deepseek.com"]);

// Replay the HTTP-200 null envelope that aborted production semantic review.
// Exercise both callers through their real response handling and bounded fallback.
let envelope = "null";
let invalidOnBoth = false;
const envelopeRequests = [];
const envelopeGlobals = {
  ...globals, AbortController, setTimeout, clearTimeout,
  budget: { guard: async (_entry, fn) => fn() },
  modelRequestSignature: () => ({ sha256_16: "fixture" }),
  modelOutputSignature: text => ({ char_count: text.length }),
  modelTokenLimitEnvForPurpose: () => "fixture", sanitizeError: error => error.message,
  modelHttpRequest: async url => {
    envelopeRequests.push(url.host);
    return { status: 200, ok: true, headers_received_at: Date.now(), text: async () =>
      invalidOnBoth || url.host === "official.test" ? envelope : JSON.stringify({
        choices: [{ finish_reason: "stop", message: { content: '{"approved":true}' } }]
      }) };
  }
};
const workerChat = vm.runInNewContext(`${functionSource(runner, "deepSeekChat")}\ndeepSeekChat`, envelopeGlobals);
const manualAttempt = vm.runInNewContext(`${functionSource(management, "deepSeekManualJsonAttempt")}\ndeepSeekManualJsonAttempt`, {
  ...envelopeGlobals, extractJsonObjectFromText: JSON.parse
});
const envelopeConfig = { ...config.route_fallback, timeout_ms: 1000, thinking_effort: "high",
  route_fallback: { ...config, route_fallback: undefined } };
for (const caller of [workerChat, manualAttempt]) {
  for (envelope of ["null", "[]", "{}", '{"choices":[]}', '{"choices":[null]}', '{"error":"fixture-secret"}', '{"broken":']) {
    envelopeRequests.length = 0;
    const result = await createModelProviderFallback()(envelopeConfig, active => caller(active, []));
    assert.deepEqual(envelopeRequests, ["official.test", "deepinfra.test"]);
    assert.equal(result.modelConfig.provider, "deepinfra");
    assert.equal(typeof result.payload === "string" ? JSON.parse(result.payload).approved : result.payload.approved, true);
  }
  invalidOnBoth = true;
  envelopeRequests.length = 0;
  await assert.rejects(createModelProviderFallback()(envelopeConfig, active => caller(active, [])), error => {
    assert.equal(error.failure_stage, "provider_envelope_parse");
    assert.equal(error.route_fallback_exhausted, true);
    assert.equal(isRetryableModelProviderFailure(error), false);
    assert.doesNotMatch(error.message, /fixture-secret|TypeError/);
    return true;
  });
  assert.equal(envelopeRequests.length, 2, "Invalid envelopes must not cause unbounded route retries.");
  invalidOnBoth = false;
}
assert.equal(isRetryableModelProviderFailure({ failure_stage: "model_json_parse" }), false,
  "Malformed generated content must remain distinct from a broken provider envelope.");
const classifierSource = readFileSync("scripts/reclassify_operator_strategy_families.mjs", "utf8");
const classifierRequests = [];
const classifier = vm.runInNewContext(["modelJson", "modelJsonOnce"].map(name => functionSource(classifierSource, name)).join("\n") + "\nmodelJson", {
  ...globals, AbortController, setTimeout, clearTimeout,
  modelConfig: { ...config.route_fallback, max_tokens: 4000, recovery_max_tokens: 8000,
    thinking_effort: "low", timeout_ms: 90000, route_fallback: { provider: "deepinfra", base_url: "https://deepinfra.test", model: "flash", max_tokens: 131072, recovery_max_tokens: 131072 } },
  intEnv: (_name, fallback) => fallback, modelProviderFallback: createModelProviderFallback(),
  extractJsonObject: JSON.parse, budget: { guard: async (_entry, fn) => fn() },
  modelHttpRequest: async (url, options) => {
    classifierRequests.push(JSON.parse(options.body));
    if (url.host === "official.test") return { status: 503, ok: false, text: async () => "unavailable" };
    return { status: 200, ok: true, headers_received_at: Date.now(), text: async () => JSON.stringify({
      choices: [{ finish_reason: "stop", message: { content: '{"strategy_family":"trend_following"}' } }]
    }) };
  }
});
assert.equal((await classifier([{ role: "user", content: "Classify complete source" }])).strategy_family, "trend_following");
assert.deepEqual(classifierRequests.map(r => r.max_tokens), [4000, 131072]);
assert.deepEqual(classifierRequests.map(r => r.reasoning_effort), ["low", "low"]);
console.log(JSON.stringify({ ok: true, checks: ["explicit_headers_timeout", "abort_before_headers", "abort_during_body", "safe_nested_error_codes", "failure_evidence_deduplication", "bounded_refinement_length_recovery", "provider_fallback_modes_and_limits", "cooldown_and_single_probe", "manual_summary_fallback_length_recovery", "invalid_provider_envelope_fallback", "invalid_envelope_retry_limit"] }));
