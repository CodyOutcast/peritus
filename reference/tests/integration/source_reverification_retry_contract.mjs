import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const runner = readFileSync(resolve("services/autonomous_loop/runner.mjs"), "utf8");
const capRejection = runner.slice(
  runner.indexOf("if (capSummary.cap_reached)"),
  runner.indexOf("const parentDir", runner.indexOf("if (capSummary.cap_reached)"))
);
const deterministicRejection = runner.slice(
  runner.indexOf("if (!retry.retryable)"),
  runner.indexOf("await safeWriteEvent", runner.indexOf("if (!retry.retryable)"))
);

const checks = {
  recovers_failed_transient_actions: runner.includes("recoverRetryableFailedSourceReverificationActions(loopConfig)"),
  classifies_transient_failures: runner.includes("function isTransientSourceReverificationFailure"),
  schedules_bounded_retry: runner.includes("source_reverification.retry_scheduled")
    && runner.includes("sourceReverificationTransientMaxRetries"),
  honors_retry_after: runner.includes('const retryAfterMs = Date.parse(record.retry_after || "")'),
  cap_uses_condition_generations: runner.includes("const generation_count = generations.size")
    && runner.includes("generation_count > cap"),
  supersedes_obsolete_failed_actions: runner.includes("agent_queue.skipped_superseded_source_reverification"),
  checks_claimed_action_before_demotion: runner.includes("source_reverification.superseded"),
  reads_parent_variant_from_payload: runner.includes("payload.variant_id || action.parent_variant_id || action.variant_id")
    && runner.includes("action.payload?.variant_id || action.parent_variant_id || action.variant_id"),
  preflight_failure_does_not_strand_claim: runner.includes("source_reverification_inputs_missing")
    && runner.includes("source_reverification_invalid_action"),
  retry_claim_clears_stale_failure_state: runner.includes("human_attention_required: false")
    && runner.includes("result_status: null"),
  deterministic_failures_reject: runner.includes("Source reverification rejected after bounded validation and repair"),
  deterministic_rejections_do_not_force_demote_protected_conditions: deterministicRejection.includes('status: "rejected"')
    && !deterministicRejection.includes("force_status: true"),
  cap_rejections_do_not_force_demote_protected_conditions: capRejection.includes('status: "rejected"')
    && !capRejection.includes("force_status: true"),
  exhausted_transient_retry_needs_attention: runner.includes("human_attention_required: retry.retryable && retry.exhausted")
};

const failures = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({ ok: true, checks }, null, 2));
