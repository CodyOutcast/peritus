import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { buildPortfolioEaSource, sourceRiskFraction, sourceRiskStopFraction, sourceStopLossFraction } from "../../services/management_api/portfolio_ea_generator.mjs";

const workspaceRoot = resolve(fileURLToPath(new URL("../..", import.meta.url)));
const templatePath = resolve(workspaceRoot, "templates", "mql5", "tiro_portfolio_ea_template.mq5");
const timeframes = [
  "M1", "M2", "M3", "M4", "M5", "M6", "M10", "M12", "M15", "M20", "M30",
  "H1", "H2", "H3", "H4", "H6", "H8", "H12", "D1", "W1", "MN1"
];
const componentSource = `
input int Magic = 1234;
input double RiskPercent = 3.0;
input double StopLossPercent = 2.0;
input string StrategyComment = "Contract";
input int LookbackBars = 20;
CTrade trade;

int OnInit() { return INIT_SUCCEEDED; }
int ServerHour(int hour) { MqlDateTime dt; return dt.hour + hour; }
void OnTick() { double risk = RiskPercent / 100.0; iTime(_Symbol, PERIOD_CURRENT, 0); }
void CloseStrategyPositions() {
  for(int i = PositionsTotal() - 1; i >= 0; i--) {
    ulong ticket = PositionGetTicket(i);
    if(ticket > 0 && PositionGetString(POSITION_SYMBOL) == _Symbol && PositionGetInteger(POSITION_MAGIC) == Magic && PositionGetString(POSITION_COMMENT) == StrategyComment) {}
  }
}
void DeleteStrategyOrders() {
  for(int i = OrdersTotal() - 1; i >= 0; i--) {
    ulong ticket = OrderGetTicket(i);
    if(ticket > 0 && OrderGetString(ORDER_SYMBOL) == _Symbol && OrderGetInteger(ORDER_MAGIC) == Magic && OrderGetString(ORDER_COMMENT) == StrategyComment) {}
  }
}
void CloseLegacyWithoutComment() {
  string symbol = _Symbol;
  if(PositionGetInteger(POSITION_MAGIC) == Magic && symbol == _Symbol) {}
  if(OrderGetInteger(ORDER_MAGIC) == Magic && symbol == _Symbol) {}
  ulong ticket = PositionGetTicket(0);
  if(ticket != 0 && PositionGetInteger(POSITION_MAGIC) == Magic && symbol == _Symbol) {}
}
void CloseInlineWithoutComment() {
  string inlineSymbol = _Symbol;
  ulong inlinePosition = PositionGetTicket(0);
  if(PositionGetInteger(POSITION_MAGIC) == Magic && inlineSymbol == _Symbol) trade.PositionClose(inlinePosition);
}
`;
const legacyRiskStopSource = `
input int Magic = 7777;
input double RiskStopFraction = 0.01;
input string StrategyComment = "LegacyRisk";

void OnTick() {
  double previousHigh = iHigh(_Symbol, PERIOD_CURRENT, 1);
  double previousLow = iLow(_Symbol, PERIOD_CURRENT, 1);
  ExecuteBuyStop(previousHigh, RiskStopFraction, StrategyComment);
  ExecuteSellStop(previousLow, RiskStopFraction, StrategyComment);
}
void CloseIfNotOwned() {
  for(int i = PositionsTotal() - 1; i >= 0; i--) {
    ulong ticket = PositionGetTicket(i);
    if(PositionGetInteger(POSITION_MAGIC) != Magic || PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
  }
}
void ExecuteBuyStop(double price, double riskStopFraction, string comment) {
  double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
  if(price <= ask) return;
  double sl = price * (1.0 - riskStopFraction);
  double lots = CalculateLotsByRisk(price - sl, riskStopFraction);
}
void ExecuteSellStop(double price, double riskStopFraction, string comment) {
  double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
  if(price >= bid) return;
  double sl = price * (1.0 + riskStopFraction);
  double lots = CalculateLotsByRisk(sl - price, riskStopFraction);
}
double CalculateLotsByRisk(double stopLossDistance, double riskFraction) {
  return stopLossDistance > 0.0 && riskFraction > 0.0 ? 0.01 : 0.0;
}
`;

const components = [...timeframes, "UNKNOWN"].map((timeframe, index) => ({
  strategy_id: `CONTRACT-${timeframe}`,
  variant_id: `CONTRACT-${timeframe}-V1`,
  strategy_name: `Contract ${timeframe}`,
  symbol: "XAUUSD",
  timeframe,
  risk_percent: 3.0,
  source: componentSource
}));
const source = buildPortfolioEaSource({
  templatePath,
  portfolioName: "Timeframe Contract",
  portfolioStrategyId: "PORTFOLIO-TIMEFRAME-CONTRACT",
  portfolioVariantId: "PORTFOLIO-TIMEFRAME-CONTRACT-V1",
  components
});

for (const [index, timeframe] of timeframes.entries()) {
  const slot = `S${String(index + 1).padStart(2, "0")}`;
  const expected = `const ENUM_TIMEFRAMES ${slot}_Timeframe = PERIOD_${timeframe};`;
  if (!source.includes(expected)) throw new Error(`Missing exact timeframe mapping: ${expected}`);
}

const fallbackSlot = `S${String(components.length).padStart(2, "0")}`;
if (!source.includes(`const ENUM_TIMEFRAMES ${fallbackSlot}_Timeframe = PERIOD_M5;`)) {
  throw new Error("Unknown timeframe must fall back to PERIOD_M5.");
}
if (!source.includes("input double S01_RiskPercent = 3;")) {
  throw new Error("Portfolio risk input must use percentage notation.");
}
if (!source.includes("const double S01_StopLossPercent = 2;")) {
  throw new Error("Portfolio stop-loss percent must stay fixed from the component source.");
}
if (!source.includes("double S01_risk = S01_RiskPercent / 100.0;")) {
  throw new Error("Component RiskPercent references must use the slot-specific portfolio input.");
}
for (const expected of [
  "TiroPortfolioTrade S01_trade;",
  "S01_trade.TiroConfigure(S01_Symbol, S01_StrategyComment);",
  "TiroPortfolioPositionsTotal(S01_Symbol, S01_StrategyComment)",
  "TiroPortfolioPositionGetTicket(S01_Symbol, S01_StrategyComment, S01_i)",
  "TiroPortfolioPositionGetInteger(S01_Symbol, S01_StrategyComment, POSITION_MAGIC) == PortfolioMagic",
  "TiroPortfolioPositionGetString(S01_Symbol, S01_StrategyComment, POSITION_COMMENT) == S01_StrategyComment",
  "TiroPortfolioOrderGetString(S01_Symbol, S01_StrategyComment, ORDER_COMMENT) == S01_StrategyComment",
  "if(TiroPortfolioPositionGetInteger(S01_Symbol, S01_StrategyComment, POSITION_MAGIC) == PortfolioMagic && S01_inlineSymbol == S01_Symbol) S01_trade.PositionClose(S01_inlinePosition);"
]) {
  if (!source.includes(expected)) throw new Error(`Portfolio ownership adapter missing: ${expected}`);
}
if (!source.includes("return S01_dt.hour + S01_hour;")) {
  throw new Error("Component identifiers must be namespaced without renaming MQL struct fields.");
}
if (source.includes("S01_OnDeinit(reason)")) {
  throw new Error("Portfolio lifecycle must not call an event handler absent from the component source.");
}
if (source.includes("input double S01_StopLossPercent") || source.includes("input int S01_LookbackBars")) {
  throw new Error("Component implementation parameters must not leak into the portfolio EA input surface.");
}
if (!source.includes("const int S01_LookbackBars = 20;")) {
  throw new Error("Component implementation parameters must retain their source defaults as constants.");
}
if (sourceRiskFraction("input double RiskPercent = 3.0;") !== 0.03) {
  throw new Error("RiskPercent default must convert from percent units to a fraction.");
}
if (sourceStopLossFraction("input double StopLossPercent = 2.0;") !== 0.02) {
  throw new Error("StopLossPercent default must convert from percent units to a fraction.");
}
if (sourceRiskStopFraction("input double RiskStopFraction = 0.025;") !== 0.025) {
  throw new Error("Legacy RiskStopFraction default must remain backward-compatible.");
}

const legacyRiskStopPortfolio = buildPortfolioEaSource({
  templatePath,
  portfolioName: "Legacy Risk Contract",
  portfolioStrategyId: "PORTFOLIO-LEGACY-RISK-CONTRACT",
  portfolioVariantId: "PORTFOLIO-LEGACY-RISK-CONTRACT-V1",
  components: [{
    strategy_id: "LEGACY-RISK",
    variant_id: "LEGACY-RISK-V1",
    strategy_name: "Legacy Risk",
    symbol: "XAUUSD",
    timeframe: "M5",
    source: legacyRiskStopSource
  }]
});
if (!legacyRiskStopPortfolio.includes("void S01_ExecuteBuyStop(double S01_price, double S01_riskPercent, double S01_stopLossPercent, string S01_comment)")) {
  throw new Error("Legacy RiskStopFraction stop-order functions must receive split risk and stop-loss percent parameters.");
}
if (!legacyRiskStopPortfolio.includes("S01_ExecuteBuyStop(S01_previousHigh, S01_RiskPercent, S01_StopLossPercent, S01_StrategyComment);")) {
  throw new Error("Legacy RiskStopFraction stop-order calls must pass split portfolio risk and stop-loss inputs.");
}
if (!legacyRiskStopPortfolio.includes("double S01_sl = S01_price * (1.0 - (S01_stopLossPercent / 100.0));")) {
  throw new Error("Legacy RiskStopFraction stop-loss math must use the split stop-loss percent parameter.");
}
if (!legacyRiskStopPortfolio.includes("S01_CalculateLotsByRisk(S01_price - S01_sl, S01_riskPercent / 100.0)")) {
  throw new Error("Legacy RiskStopFraction risk sizing must use the split risk percent parameter.");
}
if (!legacyRiskStopPortfolio.includes("if(TiroPortfolioPositionGetInteger(S01_Symbol, S01_StrategyComment, POSITION_MAGIC) != PortfolioMagic || TiroPortfolioPositionGetString(S01_Symbol, S01_StrategyComment, POSITION_SYMBOL) != S01_Symbol) continue;")) {
  throw new Error("Legacy negative guards must preserve their logic within the scoped account view.");
}

if (
  legacyRiskStopPortfolio.includes("S01_price * (1.0 - (stopLossPercent / 100.0))")
  || legacyRiskStopPortfolio.includes("S01_CalculateLotsByRisk(S01_price - S01_sl, riskPercent / 100.0)")
) {
  throw new Error("Legacy split-risk transformation must not leave un-namespaced parameter references.");
}

const lexicalSource = String.raw`
/* Rule: short true-range average; int MathAbs; enum Fake { MathSqrt }; */
// bool false; double MathMax; void OnDeinit(int reason); int OnInit();
const string narrative = "double AccountInfoDouble; void OnTick(); // not a comment";
const string escaped = "\" int EnumToString; /* not a comment */";
const string slash = "\\";
const ushort quote = '\'';
const bool UseFilters = true;
double /* variable documentation */ baseline = 1.0;
bool HasSignal() { return false; }
enum SignalDirection { SignalNone = 0, SignalBuy = 1, SignalSell = -1 };
void OnTick() {
  SignalDirection direction = SignalBuy;
  double close = iClose(_Symbol, PERIOD_CURRENT, 1);
  double value = MathAbs(close) + MathSqrt(baseline) + AccountInfoDouble(ACCOUNT_BALANCE);
  string label = EnumToString(direction);
  if(UseFilters && HasSignal()) Print(narrative, escaped, slash, quote, baseline, direction, close);
}
`;
const lexicalPortfolio = buildPortfolioEaSource({
  templatePath,
  portfolioName: "Lexical Contract",
  portfolioStrategyId: "PORTFOLIO-LEXICAL-CONTRACT",
  portfolioVariantId: "PORTFOLIO-LEXICAL-CONTRACT-V1",
  components: [{ strategy_id: "LEXICAL", symbol: "USDJPY", timeframe: "M15", source: lexicalSource }]
});
for (const token of ["true", "false", "MathAbs", "MathSqrt", "MathMax", "AccountInfoDouble", "EnumToString"]) {
  if (lexicalPortfolio.includes(`S01_${token}`)) {
    throw new Error(`Comments and quoted text must not cause code token ${token} to be renamed.`);
  }
}
for (const handler of ["OnInit", "OnDeinit"]) {
  if (lexicalPortfolio.includes(`S01_${handler}(`)) {
    throw new Error(`Commented ${handler} must not create a portfolio lifecycle call.`);
  }
}
for (const expected of [
  "const bool S01_UseFilters = true;",
  "bool S01_HasSignal() { return false; }",
  "double /* variable documentation */ S01_baseline = 1.0;",
  "enum S01_SignalDirection { S01_SignalNone = 0, S01_SignalBuy = 1, S01_SignalSell = -1 };",
  "S01_SignalDirection S01_direction = S01_SignalBuy;",
  "if(S01_Enabled) S01_OnTick();",
  "MathAbs(S01_close) + MathSqrt(S01_baseline) + AccountInfoDouble(ACCOUNT_BALANCE)",
  "EnumToString(S01_direction)",
  '"double AccountInfoDouble; void OnTick(); // not a comment"',
  String.raw`"\" int EnumToString; /* not a comment */"`,
  "/* Rule: short true-range average; int MathAbs; enum Fake { MathSqrt }; */"
]) {
  if (!lexicalPortfolio.includes(expected)) throw new Error(`Lexical assembly must preserve: ${expected}`);
}

const quotedEventsPortfolio = buildPortfolioEaSource({
  templatePath,
  portfolioName: "Quoted Events Contract",
  portfolioStrategyId: "PORTFOLIO-QUOTED-EVENTS-CONTRACT",
  portfolioVariantId: "PORTFOLIO-QUOTED-EVENTS-CONTRACT-V1",
  components: [{ strategy_id: "QUOTED-EVENTS", source: 'const string note = "int OnInit(); void OnDeinit(int reason); void OnTick();";' }]
});
if (/S01_On(?:Init|Deinit|Tick)\(/.test(quotedEventsPortfolio)) {
  throw new Error("Quoted event names must not create portfolio lifecycle calls.");
}

console.log(JSON.stringify({ ok: true, checked_timeframes: timeframes, fallback: "M5", lexical_scanning: true }, null, 2));
