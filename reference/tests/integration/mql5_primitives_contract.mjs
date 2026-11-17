import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import {
  extractMql5Functions,
  loadMql5PrimitiveRegistry,
  mql5PrimitivePromptGuide,
  validateMql5PrimitiveUsage
} from "../../services/mql5_validation/mql5_primitives.mjs";
import {
  blockingMql5SemanticModelIssues,
  mql5SemanticModelFailedChecks
} from "../../services/mql5_validation/source_verification_policy.mjs";

const workspaceRoot = resolve(process.cwd());
const template = readFileSync(join(workspaceRoot, "templates", "mql5", "tiro_strategy_template.mq5"), "utf8");

const registry = loadMql5PrimitiveRegistry();
assert.equal(registry.catalog.version, 7);
assert(registry.functions_by_name.has("CalculateLotsByRisk"));
assert(registry.functions_by_name.has("OnTradeTransaction"));
assert(registry.functions_by_name.has("MinimumOrderDistance"));
assert(registry.functions_by_name.has("NormalizePriceDown"));
assert(registry.functions_by_name.has("NormalizePriceUp"));
assert(registry.functions_by_name.has("ReadLatestCompletedServerSessionRange"));
assert(registry.functions_by_name.has("IsSafeBrokerEntryTime"));

const guide = mql5PrimitivePromptGuide({ maxSourceChars: 17000 });
assert.match(guide, /Canonical MQL5 primitive registry/);
assert.match(guide, /Portfolio compatibility: use global CTrade objects/);
assert.match(guide, /Do not emit portfolio slot names/);
assert.match(guide, /not that the strategy's trading thesis failed/);
assert.match(guide, /TRADE_TRANSACTION_DEAL_ADD/);
assert.match(guide, /CalculateLotsByRisk/);
assert.match(guide, /ReadLatestCompletedServerSessionRange/);
const sessionRangePrimitive = registry.functions_by_name.get("ReadLatestCompletedServerSessionRange")?.source || "";
assert(guide.includes(sessionRangePrimitive.trim()), "The compact/repair prompt budget must include the canonical session-range implementation.");
assert.match(sessionRangePrimitive, /TimeTradeServer\s*\(\s*\)/);
assert.match(sessionRangePrimitive, /MathMax\(1, newestShift\)/);
assert.match(sessionRangePrimitive, /calendarOffset < 8/);
assert.match(sessionRangePrimitive, /barTime < candidateStart \|\| barTime >= candidateEnd/);
const serverWindowPrimitive = registry.functions_by_name.get("IsServerTimeInWindow")?.source || "";
assert.match(serverWindowPrimitive, /currentMinutes\s*>=\s*startMinutes\s*&&\s*currentMinutes\s*<\s*endMinutes/);
assert.match(serverWindowPrimitive, /currentMinutes\s*>=\s*startMinutes\s*\|\|\s*currentMinutes\s*<\s*endMinutes/);
assert.match(serverWindowPrimitive, /if\s*\(startMinutes\s*>\s*endMinutes\)/);
assert.doesNotMatch(serverWindowPrimitive, /currentMinutes\s*<=\s*endMinutes/);
const safeEntryPrimitive = registry.functions_by_name.get("IsSafeBrokerEntryTime")?.source || "";
assert(guide.includes(safeEntryPrimitive.trim()), "The compact/repair prompt budget must include the broker-session entry guard.");
assert.match(safeEntryPrimitive, /entryBufferSeconds\s*=\s*20\s*\*\s*60/);
assert.match(safeEntryPrimitive, /SymbolInfoSessionTrade\s*\(/);
assert.match(safeEntryPrimitive, /TimeTradeServer\s*\(\s*\)/);
assert.match(safeEntryPrimitive, /dayOffset\s*<=\s*1/);

const templateUsage = validateMql5PrimitiveUsage(template);
assert.equal(templateUsage.ok, true, JSON.stringify(templateUsage, null, 2));
assert(templateUsage.matched_primitive_functions.some((item) => item.function_name === "CalculateLotsByRisk"));
const coreHelperSource = readFileSync(
  join(workspaceRoot, "templates", "mql5", "primitives", "core_helpers.mq5"),
  "utf8"
);
assert.match(template, /lots\s*=\s*MathMax\s*\(\s*lots\s*,\s*minLot\s*\)\s*;/);
assert.match(template, /SYMBOL_TRADE_STOPS_LEVEL/);
assert.match(template, /SYMBOL_TRADE_TICK_SIZE/);
assert.match(coreHelperSource, /price\s*-\s*ask\s*<\s*minimumDistance/);
assert.match(coreHelperSource, /bid\s*-\s*price\s*<\s*minimumDistance/);
assert.match(coreHelperSource, /ask\s*-\s*price\s*<\s*minimumDistance/);
assert.match(coreHelperSource, /price\s*-\s*bid\s*<\s*minimumDistance/);
assert.doesNotMatch(template, /ResultRetcode|SetTypeFillingBySymbol/);

const canonicalMinimumLotIssue = {
  severity: "warning",
  code: "min_lot_risk_override",
  message: "The minimum-lot floor can exceed calculated percentage risk.",
  suggested_fix: "Skip the trade below minimum lot."
};
const canonicalContext = { source: template };
assert.equal(blockingMql5SemanticModelIssues([canonicalMinimumLotIssue], canonicalContext).length, 0);
assert.equal(blockingMql5SemanticModelIssues([{ ...canonicalMinimumLotIssue, line: 1 }], canonicalContext).length, 1);
assert.deepEqual(mql5SemanticModelFailedChecks({
  approved: false,
  strategy_logic_matches_intent: true,
  api_usage_correct: true,
  trade_direction_logic_correct: true,
  risk_and_order_logic_correct: false,
  data_and_time_rules_correct: true,
  issues: [canonicalMinimumLotIssue]
}, [], canonicalContext), []);

const driftedRiskHelper = template.replace(
  "double riskAmount = AccountInfoDouble(ACCOUNT_BALANCE) * riskFraction;",
  "double riskAmount = AccountInfoDouble(ACCOUNT_EQUITY) * riskFraction;"
);
const driftedUsage = validateMql5PrimitiveUsage(driftedRiskHelper);
assert.equal(driftedUsage.ok, false);
assert(driftedUsage.findings.some((item) => item.code === "primitive_implementation_drift" && item.function_name === "CalculateLotsByRisk"));
assert.equal(blockingMql5SemanticModelIssues([canonicalMinimumLotIssue], { source: driftedRiskHelper }).length, 1);

const aliasUsage = validateMql5PrimitiveUsage(`${template}
bool HasOpenPosition()
  {
   return false;
  }
`);
assert.equal(aliasUsage.ok, false);
assert(aliasUsage.findings.some((item) => item.code === "discouraged_helper_alias" && item.preferred === "HasStrategyExposure"));

const missingReferencedPrimitive = validateMql5PrimitiveUsage(
  `${template}\ndatetime TestScheduleDay() { return ServerDayStart(TimeTradeServer()); }\n`
);
assert.equal(missingReferencedPrimitive.ok, false);
assert(missingReferencedPrimitive.findings.some((item) => (
  item.code === "referenced_primitive_missing" && item.function_name === "ServerDayStart"
)));
assert.equal(
  validateMql5PrimitiveUsage(`${template}\n// ServerDayStart() is intentionally not used by this strategy.\n`).ok,
  true
);

const functions = extractMql5Functions(template);
assert(functions.has("IsNewBar"));
assert(functions.has("ExecuteBuyMarket"));
assert.equal(functions.has("ExecuteBuyStop"), false);
assert(registry.functions_by_name.has("ExecuteBuyStop"));

console.log(JSON.stringify({
  ok: true,
  registry_version: registry.catalog.version,
  primitive_function_count: registry.functions_by_name.size,
  template_matched_functions: templateUsage.matched_primitive_functions.length,
  drift_detection: true,
  alias_detection: true,
  missing_referenced_primitive_detection: true,
  comment_only_primitive_reference_ignored: true,
  order_geometry_normalization: true,
  half_open_server_time_window: true,
  broker_session_entry_buffer: true,
  completed_server_session_range_primitive: true,
  trade_result_handling_unchanged: true
}, null, 2));
