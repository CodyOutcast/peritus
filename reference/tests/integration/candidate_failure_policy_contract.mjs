import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  terminalCandidateFailure,
  terminalCandidateFailureDetails
} from "../../services/autonomous_loop/candidate_failure_policy.mjs";

const providerError = Object.assign(new Error("provider terminated"), {
  purpose: "candidate_source_generation",
  finish_reason: "terminated"
});
const terminal = terminalCandidateFailure(providerError, {
  errorCode: "candidate_source_generation_failed",
  stage: "source_generation"
});
assert.equal(terminal.message, providerError.message);
assert.equal(terminal.purpose, providerError.purpose);
assert.deepEqual(terminalCandidateFailureDetails(terminal), {
  error_code: "candidate_source_generation_failed",
  failure_stage: "source_generation",
  terminal: true
});
assert.equal(terminalCandidateFailure(terminal), terminal);
assert.equal(terminalCandidateFailureDetails(new Error("database unavailable")), null);

const runner = readFileSync(resolve("services/autonomous_loop/runner.mjs"), "utf8");
assert.match(runner, /event: "candidate\.terminal_failed"/);
assert.match(runner, /state: "autonomous_loop\.candidate_terminal_failure"/);
assert.match(runner, /work_item_status: "failed"/);
assert.match(runner, /next_action: "continue_with_next_candidate"/);
assert.match(runner, /if \(!terminalFailure\) throw error;/);
assert.match(runner, /recovery_reason: "superseded_by_next_serial_work_item"/);
assert.match(runner, /event: "work_item\.recovered_interrupted"/);
assert.match(runner, /status: "interrupted"/);

console.log(JSON.stringify({
  ok: true,
  handled_terminal_candidate_failure: true,
  infrastructure_errors_still_propagate: true,
  retry_queue_created: false
}, null, 2));
