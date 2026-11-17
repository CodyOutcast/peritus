// An unavailable historical baseline is never promoted by relabelling its old
// approval. Recovery researches one measured condition as a fresh child revision.
export const LEGACY_ASSET_RECOVERY_POLICY = "legacy_asset_recovery_v1";

export function assertLegacyAssetRecoveryEligible(condition) {
  if (!condition || !condition.legacy_recovery_attempted) throw new Error("No legacy asset recovery record exists for this condition.");
  if (condition.research_stopped || condition.current_status === "retired") throw new Error("Research stopped by operator.");
  if (condition.result_selected || condition.asset_result_selected) throw new Error("A selected asset result must be preserved.");
  if (condition.status !== "forward_passed") throw new Error("Legacy recovery requires the unchanged forward-passed condition.");
  const control = condition.final_reoptimization_search_plan_json?.failure_control || {};
  if (!control.operator_source_review_required && !condition.research_blocked_reason) throw new Error("The condition has no source-review hold to recover.");
  if (!condition.asset || !condition.timeframe || condition.asset === "PORTFOLIO") throw new Error("Recovery requires one individual asset and timeframe.");
}

export function legacyRecoverySourceFiles(directory, exists) {
  const frozen = { source: `${directory}/research_source.mq5`, metadata: `${directory}/research_metadata.json` };
  const working = { source: `${directory}/source.mq5`, metadata: `${directory}/metadata.json` };
  const files = exists(frozen.source) && exists(frozen.metadata) ? frozen : working;
  if (!exists(files.source) || !exists(files.metadata)) throw new Error("Legacy recovery source and matching metadata are unavailable.");
  return files;
}
