// This module orders evidence only. It does not author prompts, change the
// generator's schema, widen applicability, or decide whether an idea is novel.
export function compareTargetResearchContext(target) {
  const asset = String(target.asset || target.symbol || "").toUpperCase();
  const timeframe = String(target.timeframe || "").toUpperCase();
  const family = String(target.strategy_family || target.required_family || "").toLowerCase();
  const relevance = item => (String(item.asset || "").toUpperCase() === asset ? 100 : 0)
    + (String(item.family || item.strategy_family || "").toLowerCase() === family ? 4 : 0)
    + (String(item.timeframe || "").toUpperCase() === timeframe ? 1 : 0);
  return (left, right) => relevance(right) - relevance(left);
}
