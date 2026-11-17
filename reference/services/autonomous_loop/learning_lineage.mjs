const lineageVersion = 1;
const empiricalLearningOutcomeStages = new Set([
  "broad_characterization",
  "test_standard_rebaseline",
  "optimization",
  "optimization_risk_sizing",
  "forward_test",
  "final_reoptimization"
]);

function plainObject(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

function compactText(value, maxLength = 2000) {
  const text = String(value ?? "").replace(/\s+/g, " ").trim();
  if (!text) return "";
  return text.length > maxLength ? `${text.slice(0, Math.max(0, maxLength - 3))}...` : text;
}

function cleanObject(value) {
  return Object.fromEntries(
    Object.entries(plainObject(value)).filter(([, item]) => item !== undefined && item !== null && item !== "")
  );
}

export function normalizeLearningLineage(value) {
  const raw = plainObject(value);
  const nestedDelta = plainObject(raw.learning_delta);
  const lineage = cleanObject({
    version: lineageVersion,
    origin_strategy_id: compactText(raw.origin_strategy_id, 160),
    origin_variant_id: compactText(raw.origin_variant_id, 160),
    parent_strategy_id: compactText(raw.parent_strategy_id || nestedDelta.parent_strategy_id, 160),
    match_cohort: compactText(raw.match_cohort, 40).toLowerCase(),
    core_policy_version: compactText(raw.core_policy_version, 80),
    evidence_stage: compactText(raw.evidence_stage || nestedDelta.evidence_stage, 80),
    observed_failure_or_uncertainty: compactText(
      raw.observed_failure_or_uncertainty || nestedDelta.observed_failure_or_uncertainty,
      2000
    ),
    changed_component: compactText(raw.changed_component || nestedDelta.changed_component, 80).toLowerCase(),
    mechanism_reason: compactText(raw.mechanism_reason || nestedDelta.mechanism_reason, 2000),
    expected_effect: compactText(raw.expected_effect || nestedDelta.expected_effect, 2000)
  });
  return hasCompleteLearningLineage(lineage) ? lineage : null;
}

function hasCompleteLearningLineage(value) {
  const lineage = plainObject(value);
  return Boolean(
    compactText(lineage.origin_strategy_id, 160)
    && compactText(lineage.origin_variant_id, 160)
    && compactText(lineage.parent_strategy_id, 160)
    && compactText(lineage.evidence_stage, 80)
    && compactText(lineage.observed_failure_or_uncertainty, 2000)
    && compactText(lineage.changed_component, 80)
    && compactText(lineage.mechanism_reason, 2000)
    && compactText(lineage.expected_effect, 2000)
  );
}

export function learningLineageFromDuplicateCheck(duplicateCheck, context = {}) {
  const check = plainObject(duplicateCheck);
  const existing = normalizeLearningLineage(check.learning_lineage);
  if (existing) return existing;

  const delta = plainObject(plainObject(check.adjudication).learning_delta);
  return normalizeLearningLineage({
    origin_strategy_id: context.strategy_id,
    origin_variant_id: context.variant_id,
    parent_strategy_id: delta.parent_strategy_id,
    match_cohort: check.match_cohort,
    core_policy_version: check.core_policy_version,
    evidence_stage: delta.evidence_stage,
    observed_failure_or_uncertainty: delta.observed_failure_or_uncertainty,
    changed_component: delta.changed_component,
    mechanism_reason: delta.mechanism_reason,
    expected_effect: delta.expected_effect
  });
}

export function duplicateCheckWithLearningLineage(duplicateCheck, context = {}) {
  const check = plainObject(duplicateCheck);
  const lineage = learningLineageFromDuplicateCheck(check, context);
  if (!lineage) return check;
  return {
    ...check,
    gate_executed: check.gate_executed !== false,
    learning_lineage: lineage
  };
}

export function inheritedLearningDuplicateCheck(parentDuplicateCheck, context = {}) {
  const lineage = learningLineageFromDuplicateCheck(parentDuplicateCheck, {
    strategy_id: context.strategy_id,
    variant_id: context.parent_variant_id
  });
  if (!lineage) return {};
  return cleanObject({
    gate_executed: false,
    inherited: true,
    inherited_from_variant_id: compactText(context.parent_variant_id, 160),
    learning_lineage: lineage
  });
}

export function normalizeLearningOutcome(value) {
  const raw = plainObject(value);
  const result = compactText(raw.result, 80).toLowerCase();
  const terminalStage = compactText(raw.terminal_stage, 80).toLowerCase();
  if (!result || !terminalStage) return null;
  return cleanObject({
    version: lineageVersion,
    experiment_id: compactText(raw.experiment_id, 160),
    tested_strategy_id: compactText(raw.tested_strategy_id, 160),
    tested_variant_id: compactText(raw.tested_variant_id, 160),
    condition_id: compactText(raw.condition_id, 200),
    terminal_stage: terminalStage,
    result,
    near_miss: raw.near_miss === true,
    reason: compactText(raw.reason, 2000)
  });
}

export function isEmpiricalLearningOutcome({ stage, metrics, empirical } = {}) {
  if (empirical === false) return false;
  const normalizedStage = compactText(stage, 80).toLowerCase();
  if (!empiricalLearningOutcomeStages.has(normalizedStage)) return false;
  const observed = plainObject(metrics);
  const profitFactor = observed.profit_factor;
  const tradeCount = observed.trade_count ?? observed.total_trades ?? observed.deal_count;
  return typeof profitFactor === "number" && Number.isFinite(profitFactor)
    && typeof tradeCount === "number" && Number.isFinite(tradeCount) && tradeCount > 0;
}

export function learningLineageKey(value, fallback = "") {
  const lineage = normalizeLearningLineage(value);
  if (!lineage) return compactText(fallback, 240);
  return [lineage.origin_strategy_id, lineage.origin_variant_id, lineage.parent_strategy_id].join("|");
}
