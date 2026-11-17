export const ROBUST_FACTOR_FORMULA = "sqrt_trade_count_x_profit_factor_minus_one";
export const ROBUST_FACTOR_DEFINITION = "RF = √(total trades) × (profit factor − 1).";

const metricAliases = Object.freeze({
  profit_factor: ["profit_factor"],
  trade_count: ["total_trades", "trade_count", "deal_count"],
  robust_factor: ["robust_factor"],
  max_drawdown_percent: ["equity_drawdown_relative", "balance_drawdown_relative", "relative_drawdown_pct", "max_relative_drawdown_pct"],
  win_rate: ["win_rate", "winning_trades_pct", "win_percentage"],
  total_net_profit: ["total_net_profit", "net_profit"],
  expected_payoff: ["expected_payoff"]
});

export function operatorMetricWindow({ profitFactor, tradeCount, robustFactor, metrics } = {}) {
  const parsedMetrics = metrics && typeof metrics === "object" && !Array.isArray(metrics) ? metrics : {};
  return {
    profit_factor: finiteNumber(profitFactor) ?? metricValue(parsedMetrics, metricAliases.profit_factor),
    trade_count: finiteNumber(tradeCount) ?? metricValue(parsedMetrics, metricAliases.trade_count),
    robust_factor: finiteNumber(robustFactor) ?? metricValue(parsedMetrics, metricAliases.robust_factor),
    max_drawdown_percent: metricValue(parsedMetrics, metricAliases.max_drawdown_percent),
    win_rate: metricValue(parsedMetrics, metricAliases.win_rate),
    total_net_profit: metricValue(parsedMetrics, metricAliases.total_net_profit),
    expected_payoff: metricValue(parsedMetrics, metricAliases.expected_payoff)
  };
}

export function percentagePoints(value) {
  const number = finiteNumber(value);
  if (number === null) return null;
  const normalized = number >= 0 && number <= 1 ? number * 100 : number;
  return normalized >= 0 && normalized <= 100 ? normalized : null;
}

function metricValue(metrics, keys) {
  for (const key of keys) {
    const parsed = finiteNumber(metrics?.[key]);
    if (parsed !== null) return parsed;
  }
  return null;
}

function finiteNumber(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(String(value).replace(/[%\s]/g, ""));
  return Number.isFinite(number) ? number : null;
}
