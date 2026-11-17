import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { validateMql5CleanStyle } from "../../services/mql5_validation/mql5_clean_style_validator.mjs";
import {
  extractMql5Functions,
  validateMql5PrimitiveUsage
} from "../../services/mql5_validation/mql5_primitives.mjs";
import { validateMql5ApiSemantics } from "../../services/mql5_validation/mql5_semantic_validator.mjs";
import {
  applyDeterministicSemanticReviewRepairs,
  applyDeterministicValidationRepairs,
  normalizeGeneratedInitReturnConstants,
  normalizeGeneratedMagicDeclaration,
  normalizeGeneratedTradePreamble
} from "../../services/autonomous_loop/validation_repairs.mjs";

assert.equal(
  normalizeGeneratedInitReturnConstants("int OnInit(){ return INIT_PARAMETERS_INVALID; }"),
  "int OnInit(){ return INIT_PARAMETERS_INCORRECT; }"
);
assert.equal(
  normalizeGeneratedInitReturnConstants("int OnInit(){ return INIT_PARAMETERS_INCORRECT; }"),
  "int OnInit(){ return INIT_PARAMETERS_INCORRECT; }"
);

assert.equal(
  normalizeGeneratedMagicDeclaration("const int Magic = 684A5A;", 456789),
  "const int Magic = 456789;"
);
assert.equal(
  normalizeGeneratedMagicDeclaration("const int Magic = 1234;", 456789),
  "const int Magic = 456789;"
);
const normalizedTradePreamble = normalizeGeneratedTradePreamble(`/*
Strategy ID: TEST
*/
#define Magic 2026090901
static const long Magic = 42;
#define StrategyComment "unsafe"
static const string StrategyComment = "also unsafe";
#include <Trade\\Trade.mqh>
static CTrade trade;
static datetime lastBarTime = 17;
int OnInit() { return INIT_PARAMETERS_INVALID; }
void OnTick() { trade.PositionClose(_Symbol); }
`, { magic: 456789, strategyComment: "TestStrategy" });
assert.match(normalizedTradePreamble, /#include <Trade\/Trade\.mqh>/);
assert.match(normalizedTradePreamble, /CTrade trade;/);
assert.match(normalizedTradePreamble, /datetime lastBarTime = 0;/);
assert.match(normalizedTradePreamble, /const int Magic = 456789;/);
assert.match(normalizedTradePreamble, /const string StrategyComment = "TestStrategy";/);
assert.doesNotMatch(normalizedTradePreamble, /#define\s+(?:Magic|StrategyComment)/);
assert.doesNotMatch(normalizedTradePreamble, /\bINIT_PARAMETERS_INVALID\b/);
assert.equal(
  normalizeGeneratedTradePreamble(normalizedTradePreamble, { magic: 456789, strategyComment: "TestStrategy" }),
  normalizedTradePreamble
);

const source = `/*
Strategy ID: TEST
Variant ID: TEST-V1
Strategy Name: Test
Strategy Family: Test
Intended Asset: EURUSD
Intended Timeframe: M15
Rule Summary: Test
*/
#property copyright ""
//------------------------------
int handleFilter = INVALID_HANDLE;
int OnInit()
{
   handleFilter = iRSI(_Symbol, PERIOD_CURRENT, 14, PRICE_CLOSE);
   if(handleFilter == INVALID_HANDLE) return(INIT_FAILED);
   return(INIT_SUCCEEDED);
}
void OnDeinit(const int reason)
{
   if(handleFilter != INVALID_HANDLE) { IndicatorRelease(handleFilter); }
}
void OnTick() {}
`;

const repaired = applyDeterministicValidationRepairs(
  { source, source_origin: "model:test" },
  { errors: [
    "avoids_banner_comment_boilerplate",
    "avoids_empty_property_boilerplate",
    "avoids_invalid_handle_boilerplate",
    "has_new_bar_gate"
  ] }
);

assert(repaired);
assert.equal(/\bINVALID_HANDLE\b/.test(repaired.source), false);
assert.match(repaired.source, /int handleFilter\s*;/);
assert.match(repaired.source, /IndicatorRelease\(handleFilter\);/);
assert.equal(validateMql5CleanStyle(repaired.source).errors.includes("avoids_invalid_handle_boilerplate"), false);
assert.equal(validateMql5CleanStyle(repaired.source).errors.includes("avoids_banner_comment_boilerplate"), false);
assert.equal(validateMql5CleanStyle(repaired.source).errors.includes("avoids_empty_property_boilerplate"), false);
assert.deepEqual(repaired.validation_repair_kinds, [
  "invalid_handle_cleanup",
  "banner_comment_cleanup",
  "empty_property_cleanup"
]);

const misorderedNewBarSource = `datetime lastBarTime = 0;
void OnTick()
{
   ManageTimeExit();
   if(!IsNewBar())
      return;
   EvaluateSignals();
}
bool IsNewBar()
{
   datetime currentBarTime = iTime(_Symbol, PERIOD_CURRENT, 0);
   if(lastBarTime == currentBarTime)
      return false;
   lastBarTime = currentBarTime;
   return true;
}`;
const newBarRepaired = applyDeterministicValidationRepairs(
  { source: misorderedNewBarSource, source_origin: "model:semantic_repair" },
  { errors: ["has_new_bar_gate"] }
);
assert(newBarRepaired);
assert.match(
  newBarRepaired.source.replace(/\s+/g, ""),
  /voidOnTick\(\)\{if\(!IsNewBar\(\)\)return;ManageTimeExit\(\);EvaluateSignals\(\);\}/
);
assert.deepEqual(newBarRepaired.validation_repair_kinds, ["new_bar_gate_ordering"]);
assert.equal(
  applyDeterministicValidationRepairs({ source }, { errors: ["uses_direct_copy_calls"] }),
  null
);

const hardcodedWrongTimeframe = source.replace("PERIOD_CURRENT", "PERIOD_H1");
const timeframeRepaired = applyDeterministicValidationRepairs(
  { source: hardcodedWrongTimeframe, source_origin: "model:semantic_repair" },
  { errors: ["uses_period_current", "avoids_alternate_timeframes"] }
);
assert(timeframeRepaired);
assert.match(timeframeRepaired.source, /\bPERIOD_CURRENT\b/);
assert.doesNotMatch(timeframeRepaired.source, /\bPERIOD_H1\b/);
assert.deepEqual(timeframeRepaired.validation_repair_kinds, ["period_current_runtime_contract"]);

const timeAndRiskSource = `
input double RiskPercent = 1.0;
input double StopLossPercent = 1.0;
int OnInit()
{
   datetime now = TimeCurrent();
   return INIT_SUCCEEDED;
}
`;
const timeAndRiskRepaired = applyDeterministicValidationRepairs(
  { source: timeAndRiskSource, source_origin: "model:test" },
  { errors: ["uses_time_trade_server", "has_risk_stop_fraction_init_guard"] }
);
assert(timeAndRiskRepaired);
assert.doesNotMatch(timeAndRiskRepaired.source, /\bTimeCurrent\s*\(/);
assert.match(timeAndRiskRepaired.source, /\bTimeTradeServer\s*\(/);
assert.match(timeAndRiskRepaired.source, /RiskPercent <= 0\.0 \|\| StopLossPercent <= 0\.0/);
assert.match(timeAndRiskRepaired.source, /return INIT_PARAMETERS_INCORRECT/);
assert.deepEqual(timeAndRiskRepaired.validation_repair_kinds, [
  "server_time_runtime_contract",
  "risk_stop_init_guard"
]);

// Ratio cleanup is conservative: keep the stop and alpha, never increase risk,
// preserve backend metadata, and settle without another repair or provider call.
for (const [risk, stop, expectedRisk] of [[0.7, 1, 2 / 3], [1, 0.7, 0.7], [0.5, 1.3, 1.3 / 3]]) {
  const candidate = {
    source: timeAndRiskSource.replace("RiskPercent = 1.0", `RiskPercent = ${risk}`).replace("StopLossPercent = 1.0", `StopLossPercent = ${stop}`),
    parameter_manifest: { thesis_inputs: ["Lookback"], risk_execution_inputs: ["RiskPercent", "StopLossPercent"] },
    strategy_id: "TEST", alpha_signature: { frozen: true }
  };
  const repaired = applyDeterministicValidationRepairs(candidate, { errors: ["has_split_risk_ratio_half_step", "has_risk_stop_fraction_init_guard"] });
  assert(repaired);
  const repairedRisk = Number(repaired.source.match(/RiskPercent\s*=\s*([^;]+)/)[1]);
  assert(Math.abs(repairedRisk - expectedRisk) < 1e-12);
  assert(repairedRisk <= risk);
  assert.match(repaired.source, new RegExp(`StopLossPercent = ${stop};`));
  assert.equal(repaired.parameter_manifest.thesis_inputs, candidate.parameter_manifest.thesis_inputs);
  assert.equal(repaired.alpha_signature, candidate.alpha_signature);
  assert(Math.abs(repaired.parameter_manifest.risk_to_stop_loss_ratio - expectedRisk / stop) < 1e-12);
  assert.equal(applyDeterministicValidationRepairs(repaired, { errors: ["has_split_risk_ratio_half_step", "has_risk_stop_fraction_init_guard"] }), null);
}
for (const literal of ["0", "-0.5", "0.7 * 2", "UNKNOWN_RISK"]) {
  assert.equal(applyDeterministicValidationRepairs({ source: timeAndRiskSource.replace("RiskPercent = 1.0", `RiskPercent = ${literal}`) }, { errors: ["has_split_risk_ratio_half_step"] }), null);
}

const longCommentSource = `/* Strategy ID: TEST\nStrategy Name: TEST\n*/\n${Array.from({ length: 460 }, (_, index) => `// commentary ${index}`).join("\n")}\nvoid OnTick() {}`;
const compactedSource = applyDeterministicValidationRepairs(
  { source: longCommentSource, source_origin: "model:test" },
  { errors: ["keeps_source_compact"] }
);
assert(compactedSource);
assert(compactedSource.source.split(/\r?\n/).length < 20);
assert.match(compactedSource.source, /Strategy ID: TEST/);
assert.deepEqual(compactedSource.validation_repair_kinds, ["source_formatting_compaction"]);

// Padding alone must not require model repair. Preserve string literals and
// token boundaries when removing comments, and never minify executable code.
const paddedSource = `/* Strategy ID: TEST\nStrategy Name: TEST\n*/\n${Array.from({ length: 230 }, (_, index) => `int value${index} = ${index};\n`).join("\n")}\nconst string literal = "/* keep */ // keep";\nconst string escaped = "\\\"/* keep */";\nint/* separator */count = 1;\nvoid OnTick() {}`;
const paddingRepair = applyDeterministicValidationRepairs(
  { source: paddedSource }, { errors: ["keeps_source_compact"] }
);
assert(paddingRepair);
assert.equal(validateMql5CleanStyle(paddingRepair.source).checks.keeps_source_compact, true);
assert.match(paddingRepair.source, /"\/\* keep \*\/ \/\/ keep"/);
assert(paddingRepair.source.includes('"\\\"/* keep */"'));
assert.match(paddingRepair.source, /int +count = 1;/);
assert.equal(paddingRepair.source.match(/^int value\d+ = \d+;$/gm).length, 230);
assert.equal(applyDeterministicValidationRepairs(paddingRepair, { errors: ["keeps_source_compact"] }), null);
const continuedMacro = '#define Flag 1 \\\n\nint afterMacro = 1;';
const macroRepair = applyDeterministicValidationRepairs(
  { source: `${paddedSource}\n${continuedMacro}` }, { errors: ["keeps_source_compact"] }
);
assert(macroRepair.source.includes(continuedMacro), "An empty continuation line must still terminate the macro.");
const crlfRepair = applyDeterministicValidationRepairs(
  { source: paddedSource.replaceAll("\n", "\r\n") }, { errors: ["keeps_source_compact"] }
);
assert.equal(crlfRepair.source.replaceAll("\r\n", "\n"), paddingRepair.source);
const oversizedCode = `/* Strategy ID: TEST */\n${Array.from({ length: 460 }, (_, index) => `int value${index} = ${index};`).join("\n")}`;
assert.equal(applyDeterministicValidationRepairs({ source: oversizedCode }, { errors: ["keeps_source_compact"] }), null);

const template = readFileSync(join(resolve(), "templates", "mql5", "tiro_strategy_template.mq5"), "utf8");
const templateFunctions = extractMql5Functions(template);
let driftedPrimitiveSource = template;
for (const name of ["MinimumOrderDistance", "NormalizePriceDown", "NormalizePriceUp"]) {
  driftedPrimitiveSource = driftedPrimitiveSource.replace(templateFunctions.get(name).source, "");
}
driftedPrimitiveSource = driftedPrimitiveSource
  .replace(templateFunctions.get("ExecuteBuyMarket").source, `void ExecuteBuyMarket(double riskPercent, double stopLossPercent, string comment)
  {
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double sl = ask * (1.0 - stopLossPercent / 100.0);
   double lots = CalculateLotsByRisk(ask - sl, riskPercent / 100.0);
   if(lots > 0.0) trade.Buy(lots, _Symbol, ask, sl, 0.0, comment);
  }`)
  .replace(templateFunctions.get("ExecuteSellMarket").source, `void ExecuteSellMarket(double riskPercent, double stopLossPercent, string comment)
  {
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double sl = bid * (1.0 + stopLossPercent / 100.0);
   double lots = CalculateLotsByRisk(sl - bid, riskPercent / 100.0);
   if(lots > 0.0) trade.Sell(lots, _Symbol, bid, sl, 0.0, comment);
  }`);
const driftDiagnostics = validateMql5PrimitiveUsage(driftedPrimitiveSource);
assert.equal(driftDiagnostics.ok, false);
assert.equal(driftDiagnostics.findings.filter((finding) => finding.code === "primitive_implementation_drift").length, 2);
const primitiveRepaired = applyDeterministicValidationRepairs(
  { source: driftedPrimitiveSource, source_origin: "model:test" },
  { errors: ["uses_canonical_mql5_primitives"], primitive_usage: driftDiagnostics }
);
assert(primitiveRepaired);
assert.deepEqual(primitiveRepaired.validation_repair_kinds, ["canonical_primitive_registry_restore"]);
assert.equal(validateMql5PrimitiveUsage(primitiveRepaired.source).ok, true);
for (const name of ["ExecuteBuyMarket", "ExecuteSellMarket", "MinimumOrderDistance", "NormalizePriceDown", "NormalizePriceUp"]) {
  assert(extractMql5Functions(primitiveRepaired.source).has(name), `${name} should be restored from the registry.`);
}

const sourceWithUnusedExecution = `${template}\n${readFileSync(
  join(resolve(), "templates", "mql5", "primitives", "core_helpers.mq5"),
  "utf8"
).match(/void ExecuteBuyStop[\s\S]*?\n  \}\n\nvoid ExecuteSellStop[\s\S]*?\n  \}/)?.[0] || ""}`;
const executionPruned = applyDeterministicValidationRepairs(
  { source: sourceWithUnusedExecution, source_origin: "model:test" },
  {
    errors: ["uses_single_execution_implementation"],
    execution_usage: { unused_helpers: ["ExecuteBuyStop", "ExecuteSellStop"] }
  }
);
assert(executionPruned);
assert.doesNotMatch(executionPruned.source, /void ExecuteBuyStop/);
assert.doesNotMatch(executionPruned.source, /void ExecuteSellStop/);
assert.deepEqual(executionPruned.validation_repair_kinds, ["unused_execution_helper_cleanup"]);

const protectedSessionPrimitive = readFileSync(
  join(resolve(), "templates", "mql5", "primitives", "core_helpers.mq5"),
  "utf8"
);
const inclusiveSessionPrimitive = protectedSessionPrimitive
  .replace("if(startMinutes < endMinutes)", "if(startMinutes <= endMinutes)")
  .replaceAll("currentMinutes < endMinutes", "currentMinutes <= endMinutes");
const inclusiveSessionDiagnostics = validateMql5PrimitiveUsage(inclusiveSessionPrimitive);
assert(inclusiveSessionDiagnostics.findings.some((finding) => (
  finding.code === "primitive_implementation_drift" && finding.function_name === "IsServerTimeInWindow"
)));
const halfOpenSessionRepair = applyDeterministicValidationRepairs(
  { source: inclusiveSessionPrimitive, source_origin: "model:semantic_repair" },
  { errors: ["uses_canonical_mql5_primitives"], primitive_usage: inclusiveSessionDiagnostics }
);
assert(halfOpenSessionRepair);
assert.match(halfOpenSessionRepair.source, /currentMinutes >= startMinutes && currentMinutes < endMinutes/);
assert.doesNotMatch(
  extractMql5Functions(halfOpenSessionRepair.source).get("IsServerTimeInWindow")?.source || "",
  /currentMinutes <= endMinutes/
);
assert.equal(validateMql5PrimitiveUsage(halfOpenSessionRepair.source).ok, true);
const dayAnchorSource = `double DayOpenAnchor() {
  int shift = iBarShift(_Symbol, PERIOD_CURRENT, ServerDayStart(TimeTradeServer()), false);
  return iOpen(_Symbol, PERIOD_CURRENT, shift);
}`;
const dayAnchorDiagnostics = validateMql5ApiSemantics(dayAnchorSource);
assert(dayAnchorDiagnostics.errors.some(item => item.code === "completed_bar_source_required"));
const guardedDayAnchorSource = dayAnchorSource.replace(
  "  return iOpen", "  if(shift < 1) return 0.0;\n  return iOpen"
);
assert.equal(validateMql5ApiSemantics(guardedDayAnchorSource).ok, true);
for (const guard of [
  "if(shift <= 0) { return 0.0; }",
  "if(shift < 1) return 0.0; // completed anchor only"
]) {
  assert.equal(validateMql5ApiSemantics(dayAnchorSource.replace(
    "  return iOpen", `  ${guard}\n  return iOpen`
  )).ok, true);
}
for (const guard of [
  "if(shift < 0) return 0.0;",
  "if(false) if(shift < 1) return 0.0;",
  "if(false) { if(shift < 1) return 0.0; }",
  "if(shift < 1) return 0.0; shift = 0;",
  "// if(shift < 1) return 0.0;",
  "if(shift < 1) { double value = 0.0; }"
]) {
  assert(validateMql5ApiSemantics(dayAnchorSource.replace(
    "  return iOpen", `  ${guard}\n  return iOpen`
  )).errors.some(item => item.code === "completed_bar_source_required"), guard);
}
const blockedReentrySource = `datetime lastBarTime = 0;
datetime currentBarOpenTime = 0;
datetime lastExitBarTime = 0;
bool IsNewBar()
{
   datetime currentBarTime = iTime(_Symbol, PERIOD_CURRENT, 0);
   if(lastBarTime == currentBarTime) return false;
   lastBarTime = currentBarTime;
   return true;
}
void ManageExits()
{
   lastExitBarTime = currentBarOpenTime;
}
void OnTick()
{
   if(!IsNewBar())
      return;
   ManageExits();
   if(lastExitBarTime == currentBarOpenTime) return;
   EvaluateSignals();
}`;
const blockedReentryRepair = applyDeterministicSemanticReviewRepairs(
  { source: blockedReentrySource, source_origin: "model:source_repair" },
  { verification: { model_review: { issues: [{ code: "ENTRY_GUARD_ALWAYS_BLOCKS" }] } } }
);
assert(blockedReentryRepair);
assert.match(
  blockedReentryRepair.source.replace(/\s+/g, ""),
  /if\(!IsNewBar\(\)\)return;currentBarOpenTime=lastBarTime;ManageExits\(\);/
);
assert.equal(validateMql5ApiSemantics(blockedReentryRepair.source).ok, true);
assert.deepEqual(blockedReentryRepair.semantic_review_repair_kinds, ["initialize_same_bar_reentry_guard"]);
assert.equal(
  applyDeterministicSemanticReviewRepairs(
    { source: blockedReentryRepair.source },
    { verification: { model_review: { issues: [{ code: "ENTRY_GUARD_ALWAYS_BLOCKS" }] } } }
  ),
  null
);

console.log(JSON.stringify({
  ok: true,
  repaired_invalid_handle_boilerplate: true,
  repaired_safe_style_boilerplate: true,
  mixed_diagnostics_supported: true,
  malformed_magic_normalized: true,
  trade_preamble_normalized: true,
  new_bar_gate_ordering_repaired: true,
  hardcoded_timeframe_normalized: true,
  server_time_and_risk_guard_normalized: true,
  comment_only_source_sprawl_compacted: true,
  canonical_primitive_drift_restored_without_model_repair: true,
  inclusive_session_primitive_restored_to_half_open: true,
  unused_execution_helpers_removed_without_model: true,
  blocked_same_bar_reentry_guard_repaired_without_model: true
}, null, 2));
