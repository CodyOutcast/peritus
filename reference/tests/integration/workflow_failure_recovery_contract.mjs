import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { conditionSourcePaths } from "../../services/strategy_results.mjs";
import { selectBroadCondition, selectForwardCondition } from "../../services/autonomous_loop/workflow_policy.mjs";

const source = fs.readFileSync("services/autonomous_loop/runner.mjs", "utf8");
const pending = source.slice(source.indexOf("async function fetchPendingCondition"), source.indexOf("function finalReoptimizationFailureControl"));
for (const failureAt of [1, 2, 3, 4]) {
  let calls = 0;
  const unavailable = new Error("Pending queue unavailable");
  const fetch = vm.runInNewContext(`${pending}\nfetchPendingCondition`, {
    callTool: async () => { if (++calls === failureAt) throw unavailable; return { data: { conditions: [] } }; },
    safeCallTool: async () => null, forwardTestRetryEligible: () => true, rejectedNearMissToolArgs: () => ({}),
    selectBroadCondition, selectForwardCondition, fetchRiskSizingAuditCondition: async () => null
  });
  await assert.rejects(fetch({}, {}), error => error === unavailable);
  assert.equal(calls, failureAt);
}

const deferFn = source.slice(source.indexOf("async function deferConditionForwardTest"), source.indexOf("async function finishConditionForwardTest"));
const eligibleFn = source.slice(source.indexOf("function forwardTestRetryEligible"), source.indexOf("async function fetchRiskSizingAuditCondition"));
let update;
const context = { objectOrDefault: (value, fallback) => value || fallback, nowIso: () => new Date().toISOString(),
  callTool: async (_client, name, patch) => { assert.equal(name, "strategy.update_condition"); update = patch; }, appendLog: () => {} };
const defer = vm.runInNewContext(`${deferFn}\ndeferConditionForwardTest`, context);
const eligible = vm.runInNewContext(`${eligibleFn}\nforwardTestRetryEligible`);
const condition = { condition_id: "fixture", strategy_id: "fixture", parameter_search_plan_json: { method: "native_optimizer", selected_run: "original" } };
const failure = await defer({}, { finalReoptimizationRetryCooldownMinutes: 1 }, condition, "Forward MT5 run failed: report missing.");
assert.equal(failure.work_item_status, "failed");
assert.equal(update.status, "optimized_passed");
assert.equal(update.parameter_search_plan.selected_run, "original");
assert.equal(update.forward_metrics, undefined);
assert.equal(update.in_sample_metrics, undefined);
assert.equal(update.evaluation.empirical, false);
assert.equal(eligible({ parameter_search_plan_json: update.parameter_search_plan }), false);
assert.equal(eligible({ parameter_search_plan_json: update.parameter_search_plan }, Date.now() + 120000), true);
await defer({}, {}, condition, "Forward compile failed.");
condition.parameter_search_plan_json = update.parameter_search_plan;
const blocked = await defer({}, {}, condition, "Forward compile failed.");
assert.equal(blocked.operator_source_review_required, true);
assert.equal(eligible({ parameter_search_plan_json: update.parameter_search_plan }, Date.now() + 86400000), false);

const workFn = source.slice(source.indexOf("async function runPendingConditionWorkItem"), source.indexOf("async function fetchPendingCondition"));
let serialResult;
const run = vm.runInNewContext(`${workFn}\nrunPendingConditionWorkItem`, {
  conditionWorkKind: () => "condition_forward_test", markWorkSelection: () => {}, writeLoopState: () => {},
  runSerialWorkItem: async (_client, _kind, _details, callback) => { serialResult = await callback(); },
  callTool:async()=>({ok:true,data:{source_sha256:"verified"}}),
  runConditionForwardTestCycle: async () => failure
});
await run({}, {}, {}, { cycle_number: 1 }, { processing_stage: "forward_test" });
assert.equal(serialResult.work_item_status, "failed");
const inputFns = source.slice(source.indexOf("function extractMqlInputs"), source.indexOf("function buildOptimizationSearchPlan"));
const expertFn = source.slice(source.indexOf("function forwardExpertParameters"), source.indexOf("async function runForwardBacktest"));
const experts = vm.runInNewContext(`${inputFns}\n${expertFn}\nforwardExpertParameters`);
const approvedSource = "input double StopLossPercent=0.5;\ninput bool UseFilters=true;\nvoid OnTick(){}";
assert.equal(experts(approvedSource, { StopLossPercent: 2 })[0].value, 2);
assert.equal(experts(approvedSource, {})[1].value, true);
assert.throws(() => experts(approvedSource, { stoplosspercent: 2 }), /unknown optimized input/);
assert.throws(() => experts(approvedSource, { StopLossPercent: null }), /invalid optimized input/);
const forwardFn = source.slice(source.indexOf("async function runForwardBacktest"), source.indexOf("async function maybeRunFilterEfficiencyEvaluation"));
let compiledSource, generatedInputs;
const forwardContext = {
  conditionSourcePaths,
  safeId: value => value, dateTimeStamp: () => "fixture", resolve: (...parts) => parts.join("/"),
  join: (...parts) => parts.join("/"), dirname: value => value, localWorkRoot: "fixture", mkdirSync: () => {},
  readJson: () => ({ source_verification: { approved: true }, source_verified_sha256: "approved-hash" }),
  fullHash: value => value === approvedSource ? "approved-hash" : "tampered-hash", forwardExpertParameters: experts,
  compileMcpTimeoutMs: () => 1000, testStandardParseArgs: () => ({}), cleanupTemporaryCompileArtifacts: () => {},
  callTool: async (_client, name, args) => {
    if (name === "mt5.compile_mq5_temp") { compiledSource = args.source; return { data: { ok: true, mt5_expert_path: "fixture.ex5" } }; }
    if (name === "mt5.generate_ini") { generatedInputs = args.expert_parameters; return { data: { ini_path: "fixture.ini" } }; }
    if (name === "report.parse_backtest_xml") return { data: { metrics: {} } };
    return { data: {} };
  },
  callMt5RunTest: async () => ({ data: { report_exists: true, exit_status: 0, report_path: "fixture.xml" } })
};
const forward = vm.runInNewContext(`${forwardFn}\nrunForwardBacktest`, forwardContext);
await forward({}, {}, { strategy_id: "fixture", variant_id: "fixture" }, approvedSource, { StopLossPercent: 2 });
assert.equal(compiledSource, approvedSource);
assert.equal(generatedInputs.find(input => input.name === "StopLossPercent").value, 2);
await assert.rejects(forward({}, {}, {}, `${approvedSource}\n//tampered`, {}), /attestation missing or hash mismatch/);
const apiSource = fs.readFileSync("services/management_api/server.mjs", "utf8");
const payloadFn = apiSource.slice(apiSource.indexOf("function strategyConditionPayload"), apiSource.indexOf("const researchHistoryStages"));
const payload = vm.runInNewContext(`${payloadFn}\nstrategyConditionPayload`, {
  jsonObjectValue: value => value, compactObject: value => value,
  normalizeIsoUtc: (value, fallback) => value || fallback,
  numberOrNull: value => value == null ? null : Number(value), sanitizeText: value => value
});
const deferredPayload = payload({ condition_status: "optimized_passed", forward_test_failure_control: { retry_after: "fixture", failure_count: 2, operator_source_review_required: true } });
assert.equal(deferredPayload.agent_handling_state, "operator_source_review_required");
assert.equal(deferredPayload.forward_test.failure_count, 2);
assert.equal(deferredPayload.forward_test.retry_after, "fixture");
console.log(JSON.stringify({ ok: true, queue_outage_stops_selection: true, technical_failures_preserve_condition: true, durable_cooldown: true, failed_result_propagates: true }));
