import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const server = readFileSync(resolve("services/management_api/server.mjs"), "utf8").replace(/\r\n/g, "\n");

const decisionRelevantStatuses = "sc.status IN ('stored_for_review', 'forward_passed', 'optimized_passed', 'broad_approved', 'broad_candidate')";

const checks = {
  pipeline_exposes_condition_status: server.includes("lc.condition_id,\n    lc.variant_id AS condition_variant_id,\n    lc.status AS condition_status"),
  pipeline_exposes_agent_handling_state: server.includes("END AS agent_handling_state"),
  pipeline_distinguishes_operator_source_review: server.includes("operator_source_review_required")
    && server.includes("THEN 'operator_source_review_required'")
    && server.includes("THEN 'agent_final_reoptimization_pending'"),
  pipeline_exposes_terminal_source_errors_without_human_queue: server.includes("THEN 'terminal_error_reported'")
    && server.includes("terminal_error_reported: terminalErrorReported"),
  condition_selection_keeps_cross_variant_open_work_visible: server.includes(decisionRelevantStatuses)
    && server.includes("OR sc.variant_id = sv.variant_id")
    && server.includes("OR sc.variant_id IS NULL"),
  condition_selection_prioritizes_review_ready_and_forward_passed: server.includes("WHEN 'stored_for_review' THEN 5")
    && server.includes("WHEN 'forward_passed' THEN 4"),
  insight_condition_payload_exposes_variant_and_state: server.includes("variant_id: row.condition_variant_id || null")
    && server.includes("agent_handling_state: agentHandlingState"),
  insight_condition_payload_keeps_final_reoptimization_context: server.includes("final_reoptimization: compactObject")
    && server.includes("source_review_strategy")
    && server.includes("last_error_summary")
};

const failures = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({ ok: true, checks }, null, 2));
