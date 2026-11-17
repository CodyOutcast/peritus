import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const server = readFileSync(resolve("openclaw/plugins/tiro-tools/server.mjs"), "utf8");
const runner = readFileSync(resolve("services/autonomous_loop/runner.mjs"), "utf8");

const checks = {
  exposes_cleanup_tool: server.includes('"strategy.reject_conditionless_failed_candidates"'),
  has_db_cleanup_helper: server.includes("async function dbRejectConditionlessFailedCandidates"),
  only_rejects_candidate_lifecycle: server.includes("s.current_status = 'candidate'"),
  requires_no_condition_rows: server.includes("NOT EXISTS (\n            SELECT 1\n            FROM strategy_condition sc"),
  requires_failed_broad_run: server.includes("r.run_type = 'broad_characterization'")
    && server.includes("r.status = 'failed'"),
  next_condition_runs_stale_cleanup: server.includes("reconciled_conditionless_strategy_ids")
    && server.includes("Automatic lifecycle cleanup: candidate has no condition rows and broad characterization failed."),
  reconcile_lifecycle_handles_conditionless_failure: server.includes("conditionless_failed_candidate: true"),
  runner_reconciles_broad_failure: runner.includes("rejectConditionlessCandidateAfterPipelineFailure")
    && runner.includes('"strategy.reject_conditionless_failed_candidates"')
};

const failures = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({ ok: true, checks }, null, 2));
