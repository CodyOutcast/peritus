const TASK_THINKING_EFFORT = Object.freeze({
  candidate_idea_generation: "high",
  candidate_source_generation: "high",
  near_miss_refinement: "high",
  mql5_semantic_flash_preflight: "none",
  mql5_semantic_review: "high",
  source_repair: "high",
  duplicate_alpha_binary_adjudication: "none",
  operator_correction_reflection: "high"
});

const SUPPORTED_THINKING_EFFORTS = new Set(["none", "low", "high"]);

export function modelThinkingEffortForPurpose(purpose, modelRole = "routine") {
  const normalizedPurpose = String(purpose || "").trim().toLowerCase();
  if (TASK_THINKING_EFFORT[normalizedPurpose]) return TASK_THINKING_EFFORT[normalizedPurpose];
  if (normalizedPurpose.startsWith("repair_")) return "high";
  return String(modelRole || "").trim().toLowerCase() === "reasoning" ? "high" : "low";
}

export function normalizeModelThinkingEffort(value) {
  const normalized = String(value || "").trim().toLowerCase();
  if (!SUPPORTED_THINKING_EFFORTS.has(normalized)) {
    throw new Error(`Unsupported model thinking effort: ${value}`);
  }
  return normalized;
}

export function modelThinkingPolicySummary() {
  return {
    canonical_efforts: ["none", "low", "high"],
    task_effort: { ...TASK_THINKING_EFFORT },
    repair_prefix_effort: "high",
    reasoning_fallback_effort: "high",
    routine_fallback_effort: "low"
  };
}
