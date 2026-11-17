import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const runner = readFileSync(resolve("services/autonomous_loop/runner.mjs"), "utf8").replace(/\r\n/g, "\n");
const audit = readFileSync(resolve("scripts/audit_optimizer_parameter_mapping.mjs"), "utf8");
const tiroTools = readFileSync(resolve("openclaw/plugins/tiro-tools/server.mjs"), "utf8").replace(/\r\n/g, "\n");
const pendingConditionSelection = runner.slice(
  runner.indexOf("async function fetchPendingCondition"),
  runner.indexOf("function finalReoptimizationFailureControl")
);

const checks = {
  overfetches_forward_passed_conditions: /statuses:\s*\["forward_passed"\][\s\S]*?limit:\s*50/.test(runner),
  skips_conditions_in_retry_cooldown: runner.includes("finalReoptimizationRetryEligible(condition, Date.now(), loopConfig)"),
  does_not_relog_deferred_conditions_during_every_poll: !pendingConditionSelection.includes("condition.final_reoptimization_deferred"),
  preflights_condition_specific_source: runner.includes("sourceCandidate.strategy_name = strategyNameForCondition")
    && runner.includes("sourceCandidate = await validateWithRepairs")
    && runner.includes("const preflightCompile = await compileWithRepairs"),
  retargets_condition_metadata: runner.includes("retargetConditionDescription")
    && runner.includes("fromTimeframe: metadata.intended_timeframe")
    && runner.includes("rule_summary: retarget(metadata.rule_summary")
    && runner.includes("const targetTimeframe = String(replacements.toTimeframe"),
  normalizes_condition_strategy_name: runner.includes("const appendedConditionSuffix")
    && runner.includes("const beforeVariant"),
  confirms_exact_verified_source: runner.includes("const exactFinalSource = finalCandidate.source")
    && runner.includes("condition, exactFinalSource, selectedParameters"),
  records_handled_work_item_failure: runner.includes('work_item_status: "failed"'),
  final_source_gets_bounded_semantic_and_validation_repairs: runner.includes("mql5SourceVerificationMaxRepairAttempts: 1")
    && runner.includes("sourceRepairAttempts >= maxSourceRepairAttempts")
    && runner.includes("if (verificationFailure) sourceRepairAttempts += 1")
    && runner.includes("maxRepairAttempts: verificationFailure\n        ? 1"),
  final_source_failure_preserves_forward_pass_and_bounds_retry: runner.includes("const previousSourceFailureCount")
    && runner.includes("const sourceFailureCount = previousSourceFailureCount + (sourceFailure ? 1 : 0)")
    && runner.includes("const sourceRetryExhausted = sourceFailure && sourceFailureCount >= 2")
    && runner.includes("source_failure_count: sourceFailureCount")
    && runner.includes("const terminal = false")
    && runner.includes("const operatorSourceReviewRequired = sourceRetryExhausted")
    && runner.includes('status: condition.status || "forward_passed"')
    && runner.includes('"retry_from_verified_source_after_cooldown"')
    && runner.includes('"one_retry_then_operator_review"')
    && runner.includes("preserved the forward-passed condition and deferred one retry")
    && runner.includes("preserved the forward-passed condition for operator source review")
    && runner.includes("retry_after: failureControl.retry_after")
    && !runner.includes("marked terminal, rejected the condition, and reported the error"),
  rejects_over_cap_queued_reverification_actions: runner.includes("runSourceReverificationAction")
    && runner.includes("sourceReverificationCapSummary(strategyId, conditionId, nextVariant, loopConfig)")
    && runner.includes('result_status: "source_reverification_cap_reached"'),
  has_durable_retry_control: runner.includes("final_reoptimization_search_plan:")
    && runner.includes("failure_control: failureControl")
    && runner.includes("retry_after: retryable ? retryAfter : null"),
  final_metric_gate_defers_instead_of_rejecting: runner.includes("function deferConditionFinalReoptimization")
    && runner.includes("Final re-optimization did not produce a gate-passing confirmation; kept the condition at forward_passed.")
    && runner.includes("Final re-optimization confirmation below gate:")
    && runner.includes("options.finalOptimizer ? isBetterFinalCandidate : isBetterOptimizationPromotionRow")
    && runner.includes('outcome: terminal ? "terminal_error_reported" : "deferred"')
    && !runner.includes("Final re-optimization rejected:")
    && !runner.includes('status: evaluation.passed ? "stored_for_review" : "rejected"'),
  final_core_metric_failure_defers_instead_of_rejecting: runner.includes("parsed confirmation report did not produce usable core metrics; kept the condition at forward_passed")
    && !runner.includes("Final re-optimization rejected: parsed confirmation report did not produce usable core metrics."),
  final_source_verification_uses_selected_parameters: runner.includes("candidateWithFinalReoptimizationParameters(finalCandidate, selectedParameters, searchPlan)")
    && runner.includes("parameter_verification_context")
    && runner.includes("source input defaults that match selected_parameters for approved tunable inputs are authoritative optimized defaults"),
  final_reoptimization_uses_historical_incumbent: runner.includes('"strategy.final_reoptimization_incumbent"')
    && runner.includes("loadFinalReoptimizationIncumbent")
    && runner.includes("historical_final_reoptimization_incumbent")
    && runner.includes("includeFinalIncumbentValues")
    && runner.includes("incumbent_values_included"),
  final_incumbent_tool_ranks_stored_review_events: tiroTools.includes('registerTool(\n  "strategy.final_reoptimization_incumbent"')
    && tiroTools.includes("payload_json->>'outcome' = 'stored_for_review'")
    && tiroTools.includes("sourceTextFromFinalIncumbentPayload")
    && tiroTools.includes("parseMqlInputDefaults")
    && tiroTools.includes("isBetterFinalIncumbent(candidate, best)"),
  final_rule_summary_stays_one_sentence: runner.includes("const finalRuleSummary = ruleSummaryWithFinalParameters(candidate.rule_summary, finalParameters)")
    && runner.includes("rule_summary: finalRuleSummary")
    && runner.includes("stripFinalParameterNote")
    && runner.includes("timeFromParameterPair(finalParameters, \"EntryStartHour\", \"EntryStartMinute\")"),
  legacy_final_source_actions_preserve_forward_passed: runner.includes("isFinalReoptimizationSourceReverificationAction(action)")
    && runner.includes('result_status: "final_reoptimization_source_review_required"')
    && runner.includes("preserved the forward-passed condition instead of resetting downstream evidence"),
  stored_for_review_audit_requeue_requires_manual_review: audit.includes("const reachedReview = advanced.stage === \"autonomous_loop.final_reoptimization\" && advanced.outcome === \"stored_for_review\"")
    && audit.includes("requires_manual_review: reachedReview")
    && audit.includes("manual_review_candidate_count")
};

const failures = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({ ok: true, checks }, null, 2));
