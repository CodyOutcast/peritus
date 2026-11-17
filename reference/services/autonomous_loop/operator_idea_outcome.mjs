// A completed work item is not proof that a strategy was evaluated.
export function operatorIdeaOutcome(result) {
  const status = result?.strategy_status || "";
  const failed = !result || result.result === "failed" || result.work_item_status === "failed" || Boolean(result.error);
  const planIncomplete = result?.research_plan?.terminal === true && result.research_plan.complete === false;
  const duplicateSkipped = status === "duplicate_skipped";
  const duplicateCheckFailed = status === "duplicate_check_failed";
  const runIds = [...new Set([
    result?.scout?.run_id,
    ...(result?.initial_scouts || []).map(item => item.run_id),
    ...(result?.expanded_conditions || []).map(item => item.run_id)
  ].filter(Boolean))];
  const evaluated = !failed && result?.result === "completed" && status !== "compiled_skip_mt5"
    && !duplicateSkipped && !duplicateCheckFailed && runIds.length > 0;
  const incomplete = !failed && !duplicateSkipped && !duplicateCheckFailed && !evaluated;
  const blocked = failed || incomplete || planIncomplete;
  const error = planIncomplete
    ? "Research ended with incomplete technical evidence; completed backtests remain valid."
    : failed
    ? result?.error || result?.handled_error || "Strategy processing failed before evaluation completed."
    : incomplete ? "Strategy processing returned without completed backtest evidence." : null;
  return {
    outcome: blocked ? "failed" : duplicateCheckFailed ? "duplicate_check_failed" : duplicateSkipped ? "duplicate_skipped" : "tested",
    action_status: blocked ? "failed" : "completed",
    inbox_status: blocked || duplicateCheckFailed ? "failed" : duplicateSkipped ? "duplicate_skipped" : "tested",
    event_status: blocked ? "failed" : duplicateCheckFailed || duplicateSkipped ? "skipped" : "completed",
    final_decision: evaluated && !blocked ? result?.final_decision || "pass" : "block",
    strategy_status: status,
    evaluated,
    run_ids: runIds,
    error,
    error_code: planIncomplete ? "candidate_research_plan_incomplete"
      : failed ? result?.error_code || "candidate_processing_failed"
      : incomplete ? "operator_idea_evaluation_incomplete"
      : duplicateCheckFailed ? "duplicate_alpha_check_unavailable" : null,
    failure_stage: result?.failure_stage || (planIncomplete ? "broad_characterization" : incomplete ? "evaluation" : null),
    handled_error: duplicateCheckFailed ? result?.duplicate_alpha_check?.message || "Duplicate-alpha check unavailable after one retry." : null
  };
}
