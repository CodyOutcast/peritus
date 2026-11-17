function numberOrNull(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function normalizedParameterKey(value) {
  return String(value || "").replace(/[^A-Za-z0-9]/g, "").toLowerCase();
}

export function canonicalOptimizationParameterName(rowName, parameters) {
  const raw = String(rowName || "").trim();
  if (!raw) return null;
  const list = Array.isArray(parameters) ? parameters : [];

  const exact = list.find((parameter) => parameter?.name === raw);
  if (exact?.name) return exact.name;

  const lower = raw.toLowerCase();
  const caseInsensitive = list.filter((parameter) => String(parameter?.name || "").toLowerCase() === lower);
  if (caseInsensitive.length === 1) return caseInsensitive[0].name;

  const normalized = normalizedParameterKey(raw);
  const normalizedMatches = list.filter((parameter) => normalizedParameterKey(parameter?.name) === normalized);
  if (normalizedMatches.length === 1) return normalizedMatches[0].name;

  return null;
}

function metricNumber(metrics, keys) {
  for (const key of keys) {
    const value = numberOrNull(metrics?.[key]);
    if (value !== null) return value;
  }
  return null;
}

function tradeCount(row) {
  return metricNumber(row?.metrics || {}, ["total_trades", "trade_count", "deal_count"]);
}

function profitFactor(row) {
  return metricNumber(row?.metrics || {}, ["profit_factor"]);
}

function robustFactor(row) {
  return metricNumber(row?.metrics || {}, ["robust_factor"]);
}

function relativeDrawdown(row) {
  return metricNumber(row?.metrics || {}, [
    "equity_drawdown_relative",
    "balance_drawdown_relative",
    "relative_drawdown_pct",
    "max_relative_drawdown_pct",
    "drawdown"
  ]);
}

function numericDesc(left, right) {
  const a = numberOrNull(left);
  const b = numberOrNull(right);
  if (a !== null && b !== null && a !== b) return a > b ? 1 : -1;
  if (a !== null && b === null) return 1;
  if (a === null && b !== null) return -1;
  return 0;
}

function compareByRobustThenProfitThenTrades(candidate, incumbent) {
  return numericDesc(robustFactor(candidate), robustFactor(incumbent)) ||
    numericDesc(profitFactor(candidate), profitFactor(incumbent)) ||
    numericDesc(tradeCount(candidate), tradeCount(incumbent));
}

function compareBySampleThenProfitThenRobust(candidate, incumbent) {
  return numericDesc(tradeCount(candidate), tradeCount(incumbent)) ||
    numericDesc(profitFactor(candidate), profitFactor(incumbent)) ||
    numericDesc(robustFactor(candidate), robustFactor(incumbent));
}

function riskGatesPass(row, loopConfig) {
  const drawdown = relativeDrawdown(row);
  return drawdown === null || drawdown <= loopConfig.maxRelativeDrawdownPct;
}

function riskSizingMaxDrawdownPct(loopConfig) {
  const profileMax = Number(loopConfig.maxRelativeDrawdownPct || 0);
  const explicitMax = numberOrNull(loopConfig.riskSizingMaxRelativeDrawdownPct);
  if (explicitMax !== null && explicitMax > 0) return Math.max(profileMax, explicitMax);
  const multiplier = numberOrNull(loopConfig.riskSizingDrawdownMaxMultiplier) ?? 2.5;
  return profileMax * Math.max(1, multiplier);
}

export function optimizationNearMissTradeFloor(loopConfig) {
  return Math.max(1, Math.floor(Number(loopConfig.optimizationMinTradeCount || 0) * 0.8));
}

export function isOptimizationNearMissRow(row, loopConfig) {
  const pf = profitFactor(row);
  const trades = tradeCount(row);
  return pf !== null &&
    trades !== null &&
    pf >= Number(loopConfig.nearMissOptimizationMinProfitFactor || 0) &&
    trades >= optimizationNearMissTradeFloor(loopConfig) &&
    riskGatesPass(row, loopConfig);
}

export function isOptimizationRiskSizingRow(row, loopConfig) {
  const pf = profitFactor(row);
  const trades = tradeCount(row);
  const drawdown = relativeDrawdown(row);
  return pf !== null &&
    trades !== null &&
    drawdown !== null &&
    pf >= Number(loopConfig.optimizationMinProfitFactor || 0) &&
    trades >= Number(loopConfig.optimizationMinTradeCount || 0) &&
    drawdown > Number(loopConfig.maxRelativeDrawdownPct || 0) &&
    drawdown <= riskSizingMaxDrawdownPct(loopConfig);
}

export function optimizationDiagnosticTier(row, loopConfig) {
  if (!row?.metrics) return -1;
  const trades = tradeCount(row);
  if (row.passed_gates === true) return 4;
  if (isOptimizationNearMissRow(row, loopConfig)) return 3;
  if (isOptimizationRiskSizingRow(row, loopConfig)) return 3;
  if (trades !== null && trades >= Number(loopConfig.optimizationMinTradeCount || 0)) return 2;
  if (trades !== null && trades >= optimizationNearMissTradeFloor(loopConfig)) return 1;
  return 0;
}

export function isBetterOptimizationPromotionRow(candidate, incumbent) {
  if (!candidate?.metrics || candidate.passed_gates !== true) return false;
  if (!incumbent?.metrics || incumbent.passed_gates !== true) return true;
  return compareByRobustThenProfitThenTrades(candidate, incumbent) > 0;
}

export function isBetterOptimizationDiagnosticRow(candidate, incumbent, loopConfig) {
  if (!candidate?.metrics) return false;
  if (!incumbent?.metrics) return true;
  const candidateTier = optimizationDiagnosticTier(candidate, loopConfig);
  const incumbentTier = optimizationDiagnosticTier(incumbent, loopConfig);
  if (candidateTier !== incumbentTier) return candidateTier > incumbentTier;
  const comparison = candidateTier <= 0
    ? compareBySampleThenProfitThenRobust(candidate, incumbent)
    : compareByRobustThenProfitThenTrades(candidate, incumbent);
  return comparison > 0;
}
