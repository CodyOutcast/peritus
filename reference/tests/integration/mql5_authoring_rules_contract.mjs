import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { loadMql5PrimitiveRegistry } from "../../services/mql5_validation/mql5_primitives.mjs";
import { applyDeterministicValidationRepairs } from "../../services/autonomous_loop/validation_repairs.mjs";

const workspaceRoot = resolve(process.cwd());
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const template = readFileSync(join(workspaceRoot, "templates", "mql5", "tiro_strategy_template.mq5"), "utf8");
const client = new Client({ name: "tiro-mql5-authoring-rules", version: "0.1.0" });
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: join(workspaceRoot, ".env"),
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: join(workspaceRoot, "local_work")
  }
});

const metadata = {
  strategy_id: "STRAT-template",
  variant_id: "STRAT-template-V1",
  strategy_name: "TEMPLATE(Variant)_ASSET_TIMEFRAME",
  strategy_family: "momentum",
  intended_asset: "XAUUSD",
  intended_timeframe: "M15",
  rule_summary: "Trade completed-candle direction without entry filters, then exit when a completed candle reverses the open-position premise.",
  backbone_name: "Template backbone",
  backbone_narrative: "A compact test narrative.",
  backbone_rules: { buy: "Buy completed-bar signal.", sell: "Sell mirrored completed-bar signal." },
  filters: [],
  filter_rationale: "No filter is required.",
  parameter_manifest: { thesis_inputs: [], risk_execution_inputs: ["RiskPercent", "StopLossPercent"] }
};

try {
  await client.connect(transport);
  const clean = await callValidation(template);
  assert.equal(clean.ok, true, JSON.stringify(clean, null, 2));
  assert.equal(clean.data.ok, true, JSON.stringify(clean, null, 2));
  assert.equal(clean.data.checks?.uses_period_current, true, JSON.stringify(clean.data.checks, null, 2));
  assert.equal(clean.data.checks?.avoids_alternate_timeframes, true, JSON.stringify(clean.data.checks, null, 2));
  assert.equal(clean.data.primitive_usage?.ok, true, JSON.stringify(clean.data.primitive_usage, null, 2));
  assert.equal(clean.data.intraday_entry_guard?.required, false, JSON.stringify(clean.data, null, 2));
  for (const stopPercent of [2, 5]) {
    const assetStop = await callValidation(template.replace("input double StopLossPercent = 1.0;", `input double StopLossPercent = ${stopPercent}.0;`));
    assert.equal(assetStop.data.ok, true, JSON.stringify(assetStop.data));
    assert.equal(assetStop.data.checks.has_split_risk_ratio_half_step, true);
  }

  const conflictingHeader = await callValidation(`${template}\n// Intended Asset: USDJPY\n// Intended Timeframe: H1\n`);
  assert.equal(conflictingHeader.data.ok, false);
  assert.equal(conflictingHeader.data.checks.has_single_source_header, false);
  const wrongHeader = await callValidation(template
    .replace("Intended Asset: XAUUSD", "Intended Asset: USDJPY")
    .replace("Intended Timeframe: M15", "Intended Timeframe: H1")
    + '\nconst string unrelatedMetadata = "XAUUSD M15";\n');
  assert.equal(wrongHeader.data.ok, false);
  assert.equal(wrongHeader.data.checks.has_intended_asset, false);
  assert.equal(wrongHeader.data.checks.has_intended_timeframe, false);

  const timedMetadata = {
    ...metadata,
    rule_summary: "Enter completed-candle direction only during the declared liquid server-time session, then exit when a completed candle reverses the premise.",
    backbone_rules: {
      buy: "Enter long on the completed-bar signal during the liquid server-time session.",
      sell: "Enter short on the mirrored signal during the liquid server-time session.",
      exit: "Exit when the completed candle reverses the position premise."
    }
  };
  const unguardedTimed = await callValidation(template, timedMetadata);
  assert.equal(unguardedTimed.data.ok, false, JSON.stringify(unguardedTimed, null, 2));
  assert.equal(unguardedTimed.data.intraday_entry_guard?.required, true);
  assert(unguardedTimed.data.errors.includes("has_intraday_entry_session_guard"));

  const safeEntryHelper = loadMql5PrimitiveRegistry().functions_by_name.get("IsSafeBrokerEntryTime")?.source || "";
  const guardedTimedSource = `${template
    .replace(
      "void OnTick()\n  {\n   if(!IsNewBar())",
      "void OnTick()\n  {\n   bool safeBrokerEntryTime = IsSafeBrokerEntryTime();\n   if(!safeBrokerEntryTime)\n      DeleteStrategyOrders();\n\n   if(!IsNewBar())"
    )
    .replace(
      "   if(HasStrategyExposure())",
      "   if(!safeBrokerEntryTime)\n      return;\n\n   if(HasStrategyExposure())"
    )}\n\n${safeEntryHelper}\n`;
  const guardedTimed = await callValidation(guardedTimedSource, timedMetadata);
  assert.equal(guardedTimed.data.ok, true, JSON.stringify(guardedTimed, null, 2));
  assert.equal(guardedTimed.data.checks?.has_intraday_entry_session_guard, true);
  assert.equal(guardedTimed.data.intraday_entry_guard?.buffer_minutes, 20);

  const distantButFirstNewBarGuard = await callValidation(template.replace(
    "   if(!IsNewBar())\n      return;",
    `${"\n".repeat(230)}   if(!IsNewBar())\n      return;`
  ));
  assert.equal(distantButFirstNewBarGuard.data.checks?.has_new_bar_gate, true);

  const bracedNewBarGuard = await callValidation(template.replace(
    "   if(!IsNewBar())\n      return;",
    "   if(!IsNewBar())\n     {\n      return;\n     }"
  ));
  assert.equal(bracedNewBarGuard.data.checks?.has_new_bar_gate, true);

  const tickDrivenExitBeforeGuard = await callValidation(template.replace(
    "   if(!IsNewBar())",
    "   ShouldExitOnCompletedBar();\n   if(!IsNewBar())"
  ));
  assert.equal(tickDrivenExitBeforeGuard.data.checks?.has_new_bar_gate, false);
  assert(tickDrivenExitBeforeGuard.data.errors.includes("has_new_bar_gate"));

  const hardcodedWrongTimeframe = await callValidation(
    template.replace(
      "iClose(_Symbol, PERIOD_CURRENT, 1)",
      "iClose(_Symbol, PERIOD_H1, 1)"
    )
  );
  assert.equal(hardcodedWrongTimeframe.data.ok, false);
  assert(hardcodedWrongTimeframe.data.errors.includes("avoids_alternate_timeframes"));

  const nonCanonicalFamily = await callValidation(template, { ...metadata, strategy_family: "momentum scalping" });
  assert.equal(nonCanonicalFamily.data.ok, false);
  assert(nonCanonicalFamily.data.errors.includes("has_canonical_strategy_family"));

  const inexactFamilyHeader = await callValidation(
    template.replace("Strategy Family: momentum", "Strategy Family: momentum scalping")
  );
  assert.equal(inexactFamilyHeader.data.ok, false);
  assert(inexactFamilyHeader.data.errors.includes("has_strategy_family"));

  const offGridRisk = await callValidation(template.replace("input double RiskPercent = 1.0;", "input double RiskPercent = 0.7;"));
  assert.equal(offGridRisk.data.ok, false);
  assert(offGridRisk.data.errors.includes("has_split_risk_ratio_half_step"));
  const sizingRepair = applyDeterministicValidationRepairs({ source: template.replace("input double RiskPercent = 1.0;", "input double RiskPercent = 0.7;") }, offGridRisk.data);
  const repairedSizing = await callValidation(sizingRepair.source);
  assert.equal(repairedSizing.data.ok, true, JSON.stringify(repairedSizing.data));
  for (const literal of [".5", "5e-1", "+0.5", "1."]) {
    const parsed = await callValidation(template.replace("input double RiskPercent = 1.0;", `input double RiskPercent = ${literal};`));
    assert.equal(parsed.data.ok, true, `${literal}: ${JSON.stringify(parsed.data)}`);
  }
  const integerZeroGuard = await callValidation(template.replace("RiskPercent <= 0.0 || StopLossPercent <= 0.0", "RiskPercent <= 0 || StopLossPercent <= 0"));
  assert.equal(integerZeroGuard.data.ok, true, JSON.stringify(integerZeroGuard.data));
  for (const literal of ["7e-1", "0.7 * 2", "-0.5", "1.234e-8"]) {
    const invalidRisk = await callValidation(template.replace("input double RiskPercent = 1.0;", `input double RiskPercent = ${literal};`));
    assert.equal(invalidRisk.data.checks.has_split_risk_ratio_half_step, false, literal);
  }
  const commentedRisk = await callValidation("// input double RiskPercent = 1.0;\n" + template.replace("input double RiskPercent = 1.0;", "input double RiskPercent = 0.7;"));
  assert.equal(commentedRisk.data.checks.has_split_risk_ratio_half_step, false);
  const commentedGuardSource = template.replace("   if(RiskPercent <= 0.0 || StopLossPercent <= 0.0)\n      return INIT_PARAMETERS_INCORRECT;", "   // if(RiskPercent <= 0.0 || StopLossPercent <= 0.0) return INIT_PARAMETERS_INCORRECT;");
  const commentedGuard = await callValidation(commentedGuardSource);
  assert.equal(commentedGuard.data.checks.has_risk_stop_fraction_init_guard, false);
  const guardRepair = applyDeterministicValidationRepairs({ source: commentedGuardSource }, commentedGuard.data);
  assert.equal((await callValidation(guardRepair.source)).data.ok, true);

  const legacyRisk = await callValidation(legacyRiskStopSource(template));
  assert.equal(legacyRisk.data.ok, false);
  assert(legacyRisk.data.errors.includes("avoids_split_risk_inputs"));

  const customIndicatorDependency = await callValidation(`${template}
int customIndicatorHandle = iCustom(_Symbol, PERIOD_CURRENT, "LinearRegressionSlope");
`);
  assert.equal(customIndicatorDependency.data.ok, false);
  assert(customIndicatorDependency.data.errors.includes("avoids_external_indicator_dependencies"));

  const noisySource = `${template}
int noisyHandle = INVALID_HANDLE;
bool NoisyIndicatorRead()
  {
   double values[1];
   if(CopyBuffer(noisyHandle, 0, 1, 1, values) != 1)
      return false;
   return true;
  }
`;
  const noisy = await callValidation(noisySource);
  assert.equal(noisy.data.ok, false);
  assert(noisy.data.errors.includes("avoids_invalid_handle_boilerplate"));
  assert(noisy.data.errors.includes("uses_direct_copy_calls"));

  const exactMinute = await callValidation(`${template}
int CurrentServerMinutes() { return 0; }
void BadExactMinuteTrigger()
  {
   if(CurrentServerMinutes() == 23 * 60 + 0)
      return;
  }
`);
  assert.equal(exactMinute.data.ok, false);
  assert(exactMinute.data.errors.includes("avoids_exact_minute_time_triggers"));

  const invalidTransactionRepair = await callValidation(`${template}
void OnTradeTransaction(const MqlTradeTransaction& trans, const MqlTradeRequest& request, const MqlTradeResult& result) {
   if(trans.type == TRADE_TRANSACTION_ORDER_FILLED && OrderGetInteger(trans.order, ORDER_MAGIC) == Magic) {}
}
`);
  assert.equal(invalidTransactionRepair.data.ok, false);
  assert(invalidTransactionRepair.data.errors.includes("avoids_unknown_trade_transaction_type"));
  assert(invalidTransactionRepair.data.errors.includes("avoids_active_order_getters_with_ticket"));
  assert(invalidTransactionRepair.data.errors.includes("uses_canonical_mql5_primitives"));

  const smokeId = `SMOKE_CLEAN_FAIL_${Date.now()}`;
  const smokeVariant = `${smokeId}-V1`;
  const verification = approvedVerification(noisySource);
  const candidateWrite = await callRaw("strategy.record_candidate_metadata", {
    ...metadata,
    strategy_id: smokeId,
    variant_id: smokeVariant,
    source: noisySource,
    source_verification: verification,
    persist_db: false
  });
  assert.equal(candidateWrite.ok, false);
  const canonicalWrite = await callRaw("strategy.write_mq5", {
    ...metadata,
    strategy_id: smokeId,
    variant_id: smokeVariant,
    source: noisySource,
    source_verification: verification,
    persist_db: false,
    allow_metricless_db_write: true
  });
  assert.equal(canonicalWrite.ok, false);
  assert.equal(existsSync(join(workspaceRoot, "local_work", "strategies", smokeId, smokeVariant, "source.mq5")), false);

  console.log(JSON.stringify({
    ok: true,
    clean_style: clean.data.clean_style,
    primitive_usage: clean.data.primitive_usage,
    conditional_intraday_entry_session_guard: true,
    robust_new_bar_gate_detection: true,
    period_current_allowed: true,
    hardcoded_wrong_timeframe_rejected: true,
    rejected_patterns: noisy.data.errors.filter((error) => error.includes("handle") || error.includes("copy")),
    invalid_candidate_write_rejected: true,
    invalid_canonical_write_rejected: true
  }, null, 2));
} finally {
  await client.close();
}

async function callValidation(source, metadataOverride = metadata) {
  return callRaw("strategy.validate_mq5_rules", { source, ...metadataOverride });
}

async function callRaw(name, arguments_) {
  const result = await client.callTool({ name, arguments: arguments_ });
  const text = result.content.find((part) => part.type === "text")?.text;
  return text ? JSON.parse(text) : null;
}

function approvedVerification(source) {
  const normalized = source.endsWith("\n") ? source : `${source}\n`;
  return {
    approved: true,
    verified_at: new Date().toISOString(),
    source_sha256: createHash("sha256").update(normalized).digest("hex"),
    compiler: { clean: true, errors: 0, warnings: 0 },
    static_analysis: { ok: true },
    model_review: {
      approved: true,
      strategy_logic_matches_intent: true,
      api_usage_correct: true,
      trade_direction_logic_correct: true,
      risk_and_order_logic_correct: true,
      data_and_time_rules_correct: true,
      observed_strategy_family: "momentum",
      strategy_family_matches_source: true,
      issues: []
    }
  };
}

function legacyRiskStopSource(source) {
  return source
    .replace("input double RiskPercent = 1.0;\ninput double StopLossPercent = 1.0;", "input double RiskStopFraction = 0.01;")
    .replace("if(RiskPercent <= 0.0 || StopLossPercent <= 0.0)", "if(RiskStopFraction <= 0.0)")
    .replace(
      /\b(Execute(?:Buy|Sell)(?:Market|Stop|Limit)\s*\([^;\n]*?)\bRiskPercent\s*,\s*StopLossPercent\s*,\s*([^,\n;)]+)\s*\)/g,
      "$1RiskStopFraction, $2)"
    )
    .replace(
      /void\s+(Execute(?:Buy|Sell)(?:Market|Stop|Limit))\s*\(\s*double\s+riskPercent\s*,\s*double\s+stopLossPercent\s*,\s*string\s+comment\s*\)/g,
      "void $1(double riskStopFraction, string comment)"
    )
    .replace(/double\s+stopLossFraction\s*=\s*stopLossPercent\s*\/\s*100\.0;\s*\r?\n\s*double\s+riskFraction\s*=\s*riskPercent\s*\/\s*100\.0;\s*/g, "")
    .replace(/stopLossFraction/g, "riskStopFraction")
    .replace(/riskFraction/g, "riskStopFraction");
}
