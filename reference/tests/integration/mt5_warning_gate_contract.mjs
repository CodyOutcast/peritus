import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { normalizeGeneratedTradePreamble } from "../../services/autonomous_loop/validation_repairs.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const client = new Client({ name: "tiro-mt5-warning-gate-contract", version: "0.1.0" });
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs")],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: join(workspaceRoot, ".env"),
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: join(workspaceRoot, "local_work")
  }
});

const source = `
#property strict
const int BandsPeriod = 20;
const double BandsDeviation = 2.0;
int handleBB = INVALID_HANDLE;
int OnInit() {
  handleBB = iBands(_Symbol, PERIOD_CURRENT, BandsPeriod, BandsDeviation, 0, PRICE_CLOSE);
  return handleBB == INVALID_HANDLE ? INIT_FAILED : INIT_SUCCEEDED;
}
void OnDeinit(const int reason) {
  if(handleBB != INVALID_HANDLE) IndicatorRelease(handleBB);
}
void OnTick() {}
`;

try {
  await client.connect(transport);
  const result = await client.callTool({
    name: "mt5.compile_mq5_temp",
    arguments: {
      build_id: `warning_gate_${Date.now()}`,
      source,
      file_name: "warning_gate_contract",
      timeout_ms: 60000
    }
  }, undefined, { timeout: 180000 });
  const text = result.content.find((part) => part.type === "text")?.text;
  const payload = text ? JSON.parse(text) : null;
  const data = payload?.data || {};
  if (!payload?.ok || data.ok !== false) {
    throw new Error(`Warning-bearing source must be rejected: ${text}`);
  }
  if (Number(data.diagnostics?.warnings || 0) < 1 || data.diagnostics?.failure_reason !== "compile_warnings") {
    throw new Error(`Expected compile_warnings diagnostics: ${JSON.stringify(data.diagnostics, null, 2)}`);
  }
  if (!Array.isArray(data.diagnostics?.warning_lines) || !data.diagnostics.warning_lines.length) {
    throw new Error("Compiler warning lines must be preserved for repair and review.");
  }
  const errorResult = await client.callTool({
    name: "mt5.compile_mq5_temp",
    arguments: {
      build_id: `compile_error_reason_${Date.now()}`,
      source: source.replace("void OnTick() {}", `void OnTick() {
  double roc = iROC(_Symbol, PERIOD_CURRENT, 12, PRICE_CLOSE, 1);
}`),
      file_name: "compile_error_reason_contract",
      timeout_ms: 60000
    }
  }, undefined, { timeout: 180000 });
  const errorText = errorResult.content.find((part) => part.type === "text")?.text;
  const errorPayload = errorText ? JSON.parse(errorText) : null;
  const errorDiagnostics = errorPayload?.data?.diagnostics || {};
  if (Number(errorDiagnostics.errors || 0) < 1 || errorDiagnostics.failure_reason !== "compile_errors") {
    throw new Error(`Compiler errors must take precedence over incidental warnings: ${JSON.stringify(errorDiagnostics, null, 2)}`);
  }
  const normalizedPreambleSource = normalizeGeneratedTradePreamble(`
#property strict
#define Magic 2026090901
#define StrategyComment "unsafe"
#include <Trade\\Trade.mqh>
CTrade trade;
void OnTick() {}
`, { magic: 456789, strategyComment: "PreambleContract" });
  const normalizedResult = await client.callTool({
    name: "mt5.compile_mq5_temp",
    arguments: {
      build_id: `normalized_trade_preamble_${Date.now()}`,
      source: normalizedPreambleSource,
      file_name: "normalized_trade_preamble_contract",
      timeout_ms: 60000
    }
  }, undefined, { timeout: 180000 });
  const normalizedText = normalizedResult.content.find((part) => part.type === "text")?.text;
  const normalizedPayload = normalizedText ? JSON.parse(normalizedText) : null;
  if (!normalizedPayload?.ok || normalizedPayload?.data?.ok !== true) {
    throw new Error(`Canonicalized trade preamble must compile cleanly: ${normalizedText}`);
  }
  console.log(JSON.stringify({
    ok: true,
    warnings: data.diagnostics.warnings,
    failure_reason: data.diagnostics.failure_reason,
    warning_lines: data.diagnostics.warning_lines,
    mixed_error_warning_failure_reason: errorDiagnostics.failure_reason,
    normalized_trade_preamble_compiled: true
  }, null, 2));
} finally {
  await client.close();
}
