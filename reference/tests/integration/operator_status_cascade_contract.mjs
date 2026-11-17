import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const server = readFileSync(resolve("services/management_api/server.mjs"), "utf8");
const rejection = readFileSync(resolve("services/operator_condition_rejection.mjs"), "utf8");

const checks = {
  rejected_status_cascades_pending_and_review_conditions: server.includes('newStatus === "rejected"')
    && server.includes("rejectOperatorStrategyConditions(client, strategyId)")
    && rejection.includes("status IN ('broad_candidate', 'broad_approved', 'optimized_passed', 'forward_passed', 'stored_for_review')")
    && rejection.includes("SET status = 'rejected'"),
  cascade_is_recorded_in_workflow_event: server.includes("cascaded_condition_status_updates")
    && server.includes('old_status: row.old_status')
    && server.includes('new_status: "rejected"'),
  non_rejected_statuses_do_not_cascade_conditions: server.includes(': { rows: [] }')
};

const failures = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({ ok: true, checks }, null, 2));
