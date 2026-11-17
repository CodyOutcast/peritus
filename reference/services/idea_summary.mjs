const description = value => typeof value === "string" && value.trim() !== "Manual frontend .mq5 upload." ? value.trim() : "";
const first = values => values.map(description).find(Boolean) || "";

// Display summaries describe the rule concisely. The original hypothesis stays
// on the idea, and logic_summary retains the full implementation explanation.
export function strategyDisplaySummary(record = {}) {
  return first([record.rule_summary, record.logic_summary]) || null;
}

export function researchPlanHypothesis(record = {}) {
  const manifests = [record.parameter_manifest, record.parameter_manifest_json].filter(Boolean);
  const plans = [...manifests.flatMap(manifest => [manifest.research_plan, manifest.research_plan_provenance]),
    record.research_plan, record.research_plan_provenance].filter(Boolean);
  // thesis is the current research-plan schema; hypothesis remains supported
  // for historical metadata. An empty current plan cannot hide provenance.
  return first(plans.flatMap(plan => [plan.thesis, plan.hypothesis]));
}

export function originalIdeaSummary(record = {}) {
  return first([researchPlanHypothesis(record), record.hypothesis, record.logic_summary, record.rule_summary, record.backbone_narrative]);
}

// Implementation descriptions belong to the exact selected asset result. The
// parent strategy retains the original idea hypothesis independently of it.
export function selectedStrategyDescriptions({ hypothesis, logicSummary, ruleSummary, resultMetadata = {}, variantMetadata = {} }) {
  return {
    hypothesis: first([hypothesis, originalIdeaSummary(variantMetadata), originalIdeaSummary(resultMetadata), logicSummary, ruleSummary]),
    logic_summary: first([resultMetadata.logic_summary, variantMetadata.logic_summary, logicSummary,
      resultMetadata.rule_summary, variantMetadata.rule_summary, ruleSummary]),
    rule_summary: first([resultMetadata.rule_summary, variantMetadata.rule_summary, ruleSummary,
      resultMetadata.logic_summary, variantMetadata.logic_summary, logicSummary])
  };
}
