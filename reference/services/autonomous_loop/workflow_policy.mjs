import { candidateResearchPlan, researchPlanAllowsCell } from "./research_plan.mjs";

const HUMAN_CONTROLLED_STATUSES = new Set(["active", "standby", "watchlist", "retired"]);
const PENDING_CONDITION_STATUSES = new Set(["broad_candidate", "broad_approved", "optimized_passed", "forward_passed"]);
const RUNNABLE_AGENT_ACTION_INTENTS = new Set([
  "operator_correction_reflection",
  "strategy_idea_research",
  "research_plan_continuation",
  "source_reverification",
  "portfolio_ea_generation",
  "portfolio_evidence_refresh"
]);
const TRANSFERABILITY_SCOPES = new Set([
  "condition_specific",
  "asset_specific",
  "timeframe_specific",
  "universal_candidate"
]);
const DEFAULT_INITIAL_UNIVERSAL_SCOUT_CELLS = [
  { asset: "EURUSD", timeframe: "M15" },
  { asset: "XAUUSD", timeframe: "M15" },
  { asset: "USDJPY", timeframe: "H1" },
  { asset: "USTEC", timeframe: "M15" },
  { asset: "BTCUSD", timeframe: "M30" }
];
const DEFAULT_REPRESENTATIVE_ASSETS = ["EURUSD", "XAUUSD", "USDJPY", "USTEC", "BTCUSD", "GBPUSD", "US500", "US30"];

export const BROAD_CONDITION_AGING_THRESHOLD_HOURS = 72;

export function auditToolOutcomeOk(result) {
  return result?.ok === true && result?.data?.ok !== false;
}

export function normalizeTransferabilityScope(value) {
  const normalized = String(value || "")
    .trim()
    .toLowerCase()
    .replace(/[\s-]+/g, "_");
  const aliases = {
    condition: "condition_specific",
    condition_only: "condition_specific",
    exact_condition: "condition_specific",
    asset: "asset_specific",
    asset_only: "asset_specific",
    timeframe: "timeframe_specific",
    timeframe_only: "timeframe_specific",
    all_conditions: "universal_candidate",
    universal: "universal_candidate",
    broad: "universal_candidate",
    generic: "universal_candidate"
  };
  const scope = aliases[normalized] || normalized;
  return TRANSFERABILITY_SCOPES.has(scope) ? scope : "condition_specific";
}

export function selectInitialScoutCells({
  candidate = {},
  symbols = [],
  timeframes = [],
  maxCells = 5,
  universalScoutCells = DEFAULT_INITIAL_UNIVERSAL_SCOUT_CELLS,
  representativeAssets = DEFAULT_REPRESENTATIVE_ASSETS
} = {}) {
  const researchPlan = candidateResearchPlan(candidate);
  if (researchPlan) {
    const allowedAssets = new Set(normalizeStringList(symbols));
    const allowedFrames = new Set(normalizeStringList(timeframes));
    if (researchPlan.initial_conditions.some(cell => (allowedAssets.size && !allowedAssets.has(cell.asset)) || (allowedFrames.size && !allowedFrames.has(cell.timeframe)))) throw new Error("Frozen research plan conflicts with current configured conditions.");
    return researchPlan.initial_conditions.slice(0, Math.max(1, maxCells)).map(cell => ({ ...cell, transferability_scope: candidate.transferability_scope }));
  }
  const scope = normalizeTransferabilityScope(candidate.transferability_scope);
  const symbolList = normalizeStringList(symbols);
  const timeframeList = normalizeStringList(timeframes);
  const allowedSymbols = new Set(symbolList);
  const allowedTimeframes = new Set(timeframeList);
  const scoutAsset = normalizeComparableText(candidate.symbol || candidate.intended_asset || symbolList[0] || "EURUSD");
  const scoutTimeframe = normalizeComparableText(candidate.timeframe || candidate.intended_timeframe || timeframeList[0] || "M15");
  const cappedMax = scope === "condition_specific" ? 1 : Math.max(1, Number(maxCells) || 1);
  const cells = [];
  const seen = new Set();

  const addCell = (asset, timeframe, reason) => {
    const normalizedAsset = normalizeComparableText(asset);
    const normalizedTimeframe = normalizeComparableText(timeframe);
    if (!normalizedAsset || !normalizedTimeframe) return;
    if (allowedSymbols.size && !allowedSymbols.has(normalizedAsset)) return;
    if (allowedTimeframes.size && !allowedTimeframes.has(normalizedTimeframe)) return;
    if (!transferabilityAllowsCell(candidate, { asset: normalizedAsset, timeframe: normalizedTimeframe })) return;
    const key = `${normalizedAsset}|${normalizedTimeframe}`;
    if (seen.has(key) || cells.length >= cappedMax) return;
    seen.add(key);
    cells.push({
      asset: normalizedAsset,
      timeframe: normalizedTimeframe,
      reason,
      transferability_scope: scope
    });
  };

  addCell(scoutAsset, scoutTimeframe, "primary_scout");

  if (scope === "asset_specific") {
    const scoutIndex = timeframeList.indexOf(scoutTimeframe);
    if (scoutIndex >= 0) {
      addCell(scoutAsset, timeframeList[scoutIndex - 1], "asset_scope_adjacent_timeframe");
      addCell(scoutAsset, timeframeList[scoutIndex + 1], "asset_scope_adjacent_timeframe");
    }
  } else if (scope === "timeframe_specific") {
    for (const asset of representativeAssets) addCell(asset, scoutTimeframe, "timeframe_scope_representative_asset");
    for (const asset of symbolList) addCell(asset, scoutTimeframe, "timeframe_scope_configured_asset");
  } else if (scope === "universal_candidate") {
    for (const cell of Array.isArray(universalScoutCells) ? universalScoutCells : []) {
      addCell(cell.asset, cell.timeframe, "universal_diversity_basket");
    }
    for (const asset of representativeAssets) addCell(asset, scoutTimeframe, "universal_representative_asset");
    const scoutIndex = timeframeList.indexOf(scoutTimeframe);
    if (scoutIndex >= 0) {
      addCell(scoutAsset, timeframeList[scoutIndex - 1], "universal_adjacent_timeframe");
      addCell(scoutAsset, timeframeList[scoutIndex + 1], "universal_adjacent_timeframe");
    }
  }

  if (!cells.length && symbolList.length && timeframeList.length) {
    addCell(symbolList[0], timeframeList[0], "configured_fallback");
  }

  return cells;
}

export function transferabilityAllowsCell(candidate, cell) {
  const asset = normalizeComparableText(candidate.intended_asset || candidate.symbol);
  const timeframe = normalizeComparableText(candidate.intended_timeframe || candidate.timeframe);
  const targetAsset = normalizeComparableText(cell.asset);
  const targetTimeframe = normalizeComparableText(cell.timeframe);
  const scope = normalizeTransferabilityScope(candidate.transferability_scope);
  if (!asset || !timeframe || !targetAsset || !targetTimeframe) return false;
  const researchPlan = candidateResearchPlan(candidate);
  if (researchPlan) return researchPlanAllowsCell(researchPlan, cell);
  if (scope === "condition_specific" && (targetAsset !== asset || targetTimeframe !== timeframe)) return false;
  if (scope === "asset_specific" && targetAsset !== asset) return false;
  if (scope === "timeframe_specific" && targetTimeframe !== timeframe) return false;
  if (targetAsset !== asset) {
    if (!String(candidate.transferability_rationale || "").trim()) return false;
    const longOnly = candidate.index_long_only === true
      || /^long[_ ]only\b/i.test(String(candidate.alpha_signature?.directional_behavior || ""));
    if (longOnly && !["US500", "US30", "USTEC"].includes(targetAsset)) return false;
  }
  return true;
}

export function desiredLifecycleStatus(currentStatus, conditionStatuses = []) {
  const current = String(currentStatus || "candidate").toLowerCase();
  if (HUMAN_CONTROLLED_STATUSES.has(current)) return current;

  const statuses = conditionStatuses.map((value) => String(value || "").toLowerCase()).filter(Boolean);
  if (statuses.includes("stored_for_review")) return "under_review";
  if (statuses.some((status) => PENDING_CONDITION_STATUSES.has(status))) return "candidate";
  if (statuses.length && statuses.every((status) => status === "rejected")) return "rejected";
  return current;
}

export function localReoptimizationValues(input, selectedValue, maxValues = 3) {
  const selected = Number(selectedValue);
  if (!Number.isFinite(selected)) return [selectedValue];

  const type = String(input?.type || "double").toLowerCase();
  const name = String(input?.name || "");
  const integerType = ["int", "long", "uint", "ulong"].includes(type);
  let step;

  if (/minute/i.test(name)) step = 15;
  else if (/hour/i.test(name)) step = 1;
  else if (/lookback|bars|length|period/i.test(name)) step = Math.max(1, Math.round(Math.abs(selected) * 0.2));
  else if (/threshold/i.test(name) && Math.abs(selected) >= 10) step = Math.max(1, Math.round(Math.abs(selected) * 0.1));
  else step = Math.max(Math.abs(selected) * 0.15, integerType ? 1 : 0.001);

  const candidates = [selected - step, selected, selected + step]
    .map((value) => integerType ? Math.round(value) : Number(value.toPrecision(10)))
    .filter((value) => Number.isFinite(value))
    .filter((value) => {
      if (/minute/i.test(name)) return value >= 0 && value <= 59;
      if (/hour/i.test(name)) return value >= 0 && value <= 23;
      if (/lookback|bars|length|period/i.test(name)) return value >= 1;
      return value > 0;
    });

  return [...new Set(candidates)]
    .sort((a, b) => Math.abs(a - selected) - Math.abs(b - selected) || a - b)
    .slice(0, Math.max(1, Number(maxValues) || 1))
    .sort((a, b) => a - b);
}

export function isBetterFinalCandidate(candidate, incumbent) {
  if (!candidate?.passed_gates) return false;
  if (!incumbent?.passed_gates) return true;
  const candidateMetrics = candidate.metrics || {};
  const incumbentMetrics = incumbent.metrics || {};
  const comparison = compareMetric(candidateMetrics.robust_factor, incumbentMetrics.robust_factor, "desc")
    || compareMetric(candidateMetrics.profit_factor, incumbentMetrics.profit_factor, "desc")
    || compareMetric(candidateMetrics.trade_count, incumbentMetrics.trade_count, "desc")
    || compareMetric(candidateMetrics.relative_drawdown_pct, incumbentMetrics.relative_drawdown_pct, "asc");
  return comparison > 0;
}

export function hasRunnableAgentActionIntent(intent) {
  return RUNNABLE_AGENT_ACTION_INTENTS.has(String(intent || "").toLowerCase());
}

export function broadConditionPriority(condition, nowMs = Date.now()) {
  const updatedMs = Date.parse(condition?.updated_at || condition?.created_at || "");
  const ageHours = Number.isFinite(updatedMs)
    ? Math.max(0, (nowMs - updatedMs) / (60 * 60 * 1000))
    : 0;
  const profitFactor = finiteOrNull(condition?.broad_profit_factor) ?? 0;
  const robustFactor = Math.max(0, Math.min(20, finiteOrNull(condition?.broad_robust_factor) ?? 0));
  const tradeCount = Math.max(0, finiteOrNull(condition?.broad_trade_count) ?? 0);
  const qualityScore =
    profitFactor * 100
    + robustFactor * 1.5
    + Math.min(tradeCount / 400, 3) * 2
    + Math.min(ageHours, BROAD_CONDITION_AGING_THRESHOLD_HOURS) * 0.1;
  return {
    age_hours: Number(ageHours.toFixed(3)),
    aged: ageHours >= BROAD_CONDITION_AGING_THRESHOLD_HOURS,
    quality_score: Number(qualityScore.toFixed(6))
  };
}

export function selectBroadCondition(conditions, nowMs = Date.now()) {
  return [...(Array.isArray(conditions) ? conditions : [])]
    .sort((left, right) => compareBroadConditions(left, right, nowMs))[0] || null;
}

export function selectForwardCondition(optimizedConditions, broadConditions = []) {
  const pendingCohorts = new Set(
    (Array.isArray(broadConditions) ? broadConditions : []).map(conditionCohortKey)
  );
  const groups = new Map();
  for (const condition of Array.isArray(optimizedConditions) ? optimizedConditions : []) {
    const key = conditionCohortKey(condition);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(condition);
  }

  const winners = [];
  const rejected = [];
  const blocked = [];
  for (const [key, group] of groups.entries()) {
    const ranked = group.slice().sort(compareForwardConditions);
    if (pendingCohorts.has(key)) {
      blocked.push(...ranked);
      continue;
    }
    if (ranked[0]) winners.push(ranked[0]);
    rejected.push(...ranked.slice(1));
  }

  winners.sort((left, right) => {
    const leftUpdated = Date.parse(left?.updated_at || left?.condition_updated_at || "");
    const rightUpdated = Date.parse(right?.updated_at || right?.condition_updated_at || "");
    if (Number.isFinite(leftUpdated) && Number.isFinite(rightUpdated) && leftUpdated !== rightUpdated) {
      return leftUpdated - rightUpdated;
    }
    return compareForwardConditions(left, right);
  });

  return {
    selected: winners[0] || null,
    rejected,
    blocked,
    blocked_cohort_keys: [...new Set(blocked.map(conditionCohortKey))]
  };
}

export function conditionCohortKey(condition) {
  const strategyId = String(condition?.strategy_id || "UNKNOWN_STRATEGY").toUpperCase();
  const asset = String(condition?.asset || "UNKNOWN_ASSET").toUpperCase();
  return `${strategyId}::${asset}`;
}

export function buildConditionAlphaSignature({ condition = {}, metadata = {}, filters = [] } = {}) {
  const suppliedAlpha = metadata.alpha_signature
    && typeof metadata.alpha_signature === "object"
    && !Array.isArray(metadata.alpha_signature)
    ? metadata.alpha_signature
    : {};
  const backbone = nonEmptyText(
    metadata.backbone_name,
    nonEmptyText(condition.backbone_name, nonEmptyText(condition.variant_name, condition.strategy_name || ""))
  );
  const suppliedExits = Array.isArray(suppliedAlpha.exits)
    ? suppliedAlpha.exits.map((value) => String(value || "").trim()).filter(Boolean)
    : [];
  const declaredExit = nonEmptyText(metadata.backbone_rules?.exit, "");
  return {
    ...suppliedAlpha,
    asset: String(condition.asset || metadata.intended_asset || "").toUpperCase(),
    timeframe: String(condition.timeframe || metadata.intended_timeframe || "").toUpperCase(),
    family: nonEmptyText(metadata.strategy_family, condition.strategy_family || ""),
    backbone,
    entry_rule: nonEmptyText(metadata.rule_summary, nonEmptyText(metadata.logic_summary, condition.change_rationale || "")),
    exits: suppliedExits.length ? suppliedExits : declaredExit ? [declaredExit] : [],
    filters: Array.isArray(filters) ? filters : []
  };
}

function compareBroadConditions(left, right, nowMs) {
  const leftPriority = broadConditionPriority(left, nowMs);
  const rightPriority = broadConditionPriority(right, nowMs);
  if (leftPriority.aged !== rightPriority.aged) return leftPriority.aged ? -1 : 1;

  if (leftPriority.aged && rightPriority.aged) {
    const leftUpdated = Date.parse(left?.updated_at || left?.created_at || "");
    const rightUpdated = Date.parse(right?.updated_at || right?.created_at || "");
    if (Number.isFinite(leftUpdated) && Number.isFinite(rightUpdated) && leftUpdated !== rightUpdated) {
      return leftUpdated - rightUpdated;
    }
  }

  if (leftPriority.quality_score !== rightPriority.quality_score) {
    return rightPriority.quality_score - leftPriority.quality_score;
  }
  return String(left?.condition_id || "").localeCompare(String(right?.condition_id || ""));
}

function compareForwardConditions(left, right) {
  const robustDelta = compareMetric(left?.in_sample_robust_factor, right?.in_sample_robust_factor, "desc");
  if (robustDelta) return -robustDelta;
  const profitFactorDelta = compareMetric(left?.in_sample_profit_factor, right?.in_sample_profit_factor, "desc");
  if (profitFactorDelta) return -profitFactorDelta;
  const tradeDelta = compareMetric(left?.in_sample_trade_count, right?.in_sample_trade_count, "desc");
  if (tradeDelta) return -tradeDelta;
  return String(left?.condition_id || "").localeCompare(String(right?.condition_id || ""));
}

function nonEmptyText(value, fallback = "") {
  const text = String(value || "").trim();
  return text || String(fallback || "").trim();
}

function normalizeStringList(values) {
  return (Array.isArray(values) ? values : [])
    .map((value) => normalizeComparableText(value))
    .filter(Boolean);
}

function normalizeComparableText(value) {
  return String(value || "").trim().toUpperCase();
}

function compareMetric(left, right, direction) {
  const a = finiteOrNull(left);
  const b = finiteOrNull(right);
  if (a === null && b === null) return 0;
  if (a !== null && b === null) return 1;
  if (a === null) return -1;
  if (a === b) return 0;
  if (direction === "asc") return a < b ? 1 : -1;
  return a > b ? 1 : -1;
}

function finiteOrNull(value) {
  if (!["number", "string"].includes(typeof value) || (typeof value === "string" && !value.trim())) return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}
