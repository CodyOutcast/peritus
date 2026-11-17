import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const reclassify = readFileSync(resolve("scripts/reclassify_operator_strategy_families.mjs"), "utf8");
const rollback = readFileSync(resolve("scripts/rollback_strategy_family_reclassification.mjs"), "utf8");
const vectorRepair = readFileSync(resolve("scripts/repair_vectorize_memory_indexes.mjs"), "utf8");

const checks = {
  scope_excludes_candidate_rejected: reclassify.includes("s.current_status NOT IN ('candidate', 'rejected')"),
  scope_excludes_portfolio_wrappers: reclassify.includes("<> 'portfolio_ea'"),
  source_is_classified_by_model: reclassify.includes("source: classificationSource")
    && reclassify.includes("classifySourceWithModel")
    && reclassify.includes("redactStrategyFamilyClassificationSource"),
  classifier_uses_complete_source_or_fails: reclassify.includes("exceeds the complete-source classifier limit")
    && !reclassify.includes("source: source.slice("),
  no_classifier_fallback: !reclassify.includes("inferStrategyFamily")
    && reclassify.includes("requireCanonicalStrategyFamily(response.strategy_family"),
  transient_provider_errors_use_bounded_fallback: reclassify.includes("TIRO_STRATEGY_FAMILY_CLASSIFIER_ATTEMPTS")
    && reclassify.includes("await modelProviderFallback(activeConfig")
    && reclassify.includes("throw lastError || new Error"),
  classifier_reserves_answer_tokens: reclassify.includes('TIRO_STRATEGY_FAMILY_CLASSIFIER_MAX_TOKENS", 4000')
    && reclassify.includes('TIRO_STRATEGY_FAMILY_CLASSIFIER_RECOVERY_MAX_TOKENS", 8000')
    && reclassify.includes("deepSeekThinkingRequestFields(activeConfig.provider, activeConfig.thinking_effort)")
    && reclassify.includes('choice?.finish_reason === "length"'),
  dry_run_result_can_be_frozen: reclassify.includes("classificationsFromReport")
    && reclassify.includes("Current MQ5 source changed after classification"),
  rollback_manifest_precedes_write: reclassify.indexOf("writeJson(reportPath, report);")
    < reclassify.indexOf("report.database_updates = await applyClassifications"),
  updates_all_linked_records: reclassify.includes("UPDATE strategy\n")
    && reclassify.includes("UPDATE strategy_variant\n")
    && reclassify.includes("UPDATE lesson\n")
    && reclassify.includes("applyLocalMetadataClassifications"),
  variant_only_lessons_are_included: reclassify.includes("COALESCE(l.strategy_id, sv.strategy_id)")
    && reclassify.includes("SELECT sv.strategy_id FROM strategy_variant sv WHERE sv.variant_id = lesson.variant_id"),
  post_apply_consistency_check_exists: reclassify.includes("verifyAppliedClassifications")
    && reclassify.includes("verifyLocalMetadataClassifications")
    && reclassify.includes("Post-apply verification"),
  reclassification_materializes_alpha_cores: reclassify.includes('from "../services/alpha_core_v3.mjs"')
    && reclassify.includes("materializeStrategyAlphaCores")
    && reclassify.includes("alpha_core_policy_version = x.policy_version")
    && reclassify.includes("stableJson(row.alpha_core_components_json)"),
  reclassification_invalidates_lesson_projections: reclassify.includes('from "../services/lesson_projection_maintenance.mjs"')
    && reclassify.includes("markLessonProjectionsPending")
    && reclassify.includes("lesson_projections_pending"),
  rollback_restores_complete_lesson_evidence: rollback.includes("evidence_json = $3::jsonb")
    && rollback.includes("JSON.stringify(row.evidence_json || {})"),
  rollback_restores_local_metadata_family: rollback.includes("restoreLocalMetadata")
    && rollback.includes("had_strategy_family")
    && rollback.includes("delete metadata.strategy_family"),
  rollback_rematerializes_alpha_cores: rollback.includes('from "../services/alpha_core_v3.mjs"')
    && rollback.includes("materializeStrategyAlphaCores")
    && rollback.includes("alpha_core_components_json = x.core_components"),
  rollback_invalidates_restored_lesson_projections: rollback.includes('from "../services/lesson_projection_maintenance.mjs"')
    && rollback.includes("markLessonProjectionsPending")
    && rollback.includes("lesson_projections_pending"),
  duplicate_lesson_vector_repair_is_retired: vectorRepair.includes("Lesson Vectorize repair was retired")
    && !vectorRepair.includes("async function reindexLesson")
    && !vectorRepair.includes("function lessonMetadata")
};

const failures = Object.entries(checks).filter(([, passed]) => !passed).map(([name]) => name);
assert.deepEqual(failures, [], `Reclassification safety checks failed: ${failures.join(", ")}`);

console.log(JSON.stringify({
  ok: true,
  contract: "strategy_family_reclassification",
  checks
}, null, 2));
