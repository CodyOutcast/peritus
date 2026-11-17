import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { operatorIdeaOutcome } from "../../services/autonomous_loop/operator_idea_outcome.mjs";

const source = fs.readFileSync("services/autonomous_loop/runner.mjs", "utf8");
const handlerSource = source.slice(source.indexOf("async function runStrategyIdeaAction"), source.indexOf("async function runSourceReverificationAction"));
const seed = { strategy_id: "fixture", variant_id: "fixture-V1", from_date: "2020.01.01", to_date: "2025.01.01" };
for (const [research, expected] of [
  [{ result: "failed", work_item_status: "failed", error: "Unsafe source", error_code: "candidate_source_verification_failed", failure_stage: "source_verification", terminal: true }, "failed"],
  [{ result: "failed", error: "HTTP 429", error_code: "candidate_idea_generation_failed" }, "failed"],
  [{ result: "completed", strategy_status: "compiled_skip_mt5" }, "failed"],
  [{ result: "completed", strategy_status: "candidate" }, "failed"],
  [{ result: "completed", strategy_status: "candidate", scout: { run_id: "run-partial" }, research_plan: { terminal: true, complete: false, status: "incomplete_technical_failure" } }, "failed"],
  [null, "failed"],
  [{ scout: { run_id: "run-incomplete" } }, "failed"],
  [{ result: "completed", strategy_status: "duplicate_skipped" }, "duplicate_skipped"],
  [{ result: "completed", strategy_status: "duplicate_check_failed" }, "duplicate_check_failed"],
  [{ result: "completed", strategy_status: "rejected", scout: { run_id: "run-fixture" } }, "tested"],
  [{ result: "completed", strategy_status: "under_review", initial_scouts: [{ run_id: "run-fixture" }] }, "tested"]
]) {
  const writes = { events: [] };
  const handler = vm.runInNewContext(`${handlerSource}\nrunStrategyIdeaAction`, {
    operatorIdeaOutcome,
    claimAgentAction: () => ({ id: "action", inbox_id: "inbox" }),
    readInboxItemForAction: () => ({ title: "Fixture" }), buildStrategyIdeaSeed: () => seed,
    updateAgentAction: (action, patch) => ({ ...action, ...patch }),
    updateInboxForAction: (_action, patch) => { writes.inbox = patch; },
    writeHeartbeat: () => {}, appendLog: () => {}, nowIso: () => "fixture",
    safeWriteEvent: async (_client, event) => { writes.events.push(event); },
    runResearchCycle: async () => research,
    writeOperatorResponse: (_kind, _action, _item, response) => { writes.response = response; return { jsonPath: "response.json", markdownPath: "response.md" }; },
    completeAgentAction: (_action, patch) => { writes.action = patch; }, artifactPath: value => value,
    sanitizeError: error => error.message
  });
  const result = await handler({}, {}, {}, 1, {});
  assert.equal(writes.response.outcome, expected);
  assert.equal(writes.action.result_status, expected);
  assert.equal(writes.inbox.status, expected === "duplicate_check_failed" ? "failed" : expected);
  if (expected === "failed") {
    assert.equal(result.work_item_status, "failed");
    assert.equal(writes.action.status, "failed");
    assert.equal(writes.events.at(-1).status, "failed");
    assert.equal(writes.response.evaluated, research?.scout?.run_id === "run-partial");
    if (research?.scout?.run_id === "run-partial") {
      assert.equal(result.error_code, "candidate_research_plan_incomplete");
      assert.equal(writes.inbox.agent_failure_stage, "broad_characterization");
      assert.deepEqual(Array.from(writes.response.run_ids), ["run-partial"]);
      assert(writes.response.next_steps[0].includes("preserve completed tests"));
    }
    assert.equal(writes.response.final_decision, "block");
    assert(writes.response.error);
    if (research?.error_code) assert.equal(result.error_code, research.error_code);
    if (research?.failure_stage) assert.equal(writes.inbox.agent_failure_stage, research.failure_stage);
  } else {
    assert.equal(result.work_item_status, "completed");
    assert.equal(writes.response.evaluated, expected === "tested");
    if (expected === "tested") assert.equal(writes.response.run_ids[0], "run-fixture");
    if (research.strategy_status === "rejected") assert(!writes.response.next_steps.some(value => value.includes("Promote")));
  }
}
console.log(JSON.stringify({ ok: true, failure_propagates_to_all_operator_surfaces: true, backtest_evidence_required: true, legitimate_rejection_preserved: true }));
