export const SHARPE_RATIO_MINIMUM_MONTHS = 12;
export const SHARPE_RATIO_PERIODS_PER_YEAR = 12;
export const SHARPE_RATIO_RISK_FREE_RATE_ANNUAL_PCT = 0;
export const SHARPE_RATIO_FORMULA = "mean_monthly_excess_return_div_sample_stddev_x_sqrt_12";
export const SHARPE_RATIO_DEFINITION = "Annualized ex-post Sharpe ratio from calendar-month net returns using a 0% annual risk-free rate and sample standard deviation.";
export const PUBLIC_MONTHLY_RETURN_SOURCE_METHOD = "first_last_observed_balance_calendar_month_v1";
export const SHARPE_METHODOLOGY_ID = "methodology_public_monthly_snapshot_v4";
export const SHARPE_METHODOLOGY_SUMMARY = "Historical evaluation compounded from verified first-to-last observed monthly balance returns, with annualized Sharpe ratio calculated from the same frozen calendar-month series.";
export const SHARPE_METHODOLOGY_ASSUMPTION = "Each observed month uses (last observed balance - first observed balance) / first observed balance; calendar months without observations inside the evidence period are represented as 0% no-change months.";
export const SHARPE_METHODOLOGY_LIMITATION = "Square-root-of-12 annualization may be less representative when monthly returns are serially correlated.";

export function calculateAnnualizedSharpe(monthlyPoints, options = {}) {
  const minimumMonths = Number(options.minimumMonths ?? SHARPE_RATIO_MINIMUM_MONTHS);
  const annualRiskFreePct = Number(options.annualRiskFreePct ?? SHARPE_RATIO_RISK_FREE_RATE_ANNUAL_PCT);
  const returns = (monthlyPoints || [])
    .map((point) => Number(point?.return_pct))
    .filter(Number.isFinite);
  if (!Number.isInteger(minimumMonths) || minimumMonths < 2 || returns.length < minimumMonths || !Number.isFinite(annualRiskFreePct) || annualRiskFreePct <= -100) return null;

  const monthlyRiskFreePct = 100 * ((1 + annualRiskFreePct / 100) ** (1 / SHARPE_RATIO_PERIODS_PER_YEAR) - 1);
  const excessReturns = returns.map((value) => value - monthlyRiskFreePct);
  const mean = excessReturns.reduce((sum, value) => sum + value, 0) / excessReturns.length;
  const variance = excessReturns.reduce((sum, value) => sum + (value - mean) ** 2, 0) / (excessReturns.length - 1);
  const standardDeviation = Math.sqrt(variance);
  if (!Number.isFinite(standardDeviation) || standardDeviation <= Number.EPSILON) return null;
  return round(mean / standardDeviation * Math.sqrt(SHARPE_RATIO_PERIODS_PER_YEAR), 6);
}

export function completeCalendarMonthlyReturns(period, monthlyPoints) {
  const start = monthValue(period?.start);
  const end = monthValue(period?.end);
  if (!start || !end || start > end) return [];
  const supplied = new Map((monthlyPoints || []).map((point) => [String(point?.month || ""), Number(point?.return_pct)]));
  const completed = [];
  for (let cursor = start; cursor <= end; cursor = nextMonth(cursor)) {
    const value = supplied.get(cursor);
    completed.push({ month: cursor, return_pct: Number.isFinite(value) ? value : 0 });
  }
  return completed;
}

export function monthlyReturnsWithinPeriod(monthlyPoints, period) {
  const start = monthValue(period?.start);
  const end = monthValue(period?.end);
  if (!start || !end) return [];
  return (monthlyPoints || []).filter((point) => point.month >= start && point.month <= end);
}

function monthValue(value) {
  const match = String(value || "").match(/^(\d{4})-(0[1-9]|1[0-2])/);
  return match ? `${match[1]}-${match[2]}` : null;
}

function nextMonth(value) {
  const [year, month] = value.split("-").map(Number);
  const date = new Date(Date.UTC(year, month, 1));
  return date.toISOString().slice(0, 7);
}

function round(value, places) {
  const scale = 10 ** places;
  return Math.round((value + Number.EPSILON) * scale) / scale;
}
