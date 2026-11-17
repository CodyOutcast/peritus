import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const runnerPath = join(workspaceRoot, "services", "autonomous_loop", "runner.mjs");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const runner = readFileSync(runnerPath, "utf8");
const server = readFileSync(serverPath, "utf8");
const strategyTemplate = readFileSync(
  join(workspaceRoot, "templates", "mql5", "tiro_strategy_template.mq5"),
  "utf8"
);

function requireSource(source, snippet, message) {
  if (!source.includes(snippet)) throw new Error(message);
}

for (const snippet of [
  "input bool UseFilters = true;",
  "if(!UseFilters) return true;",
  'parameterManifest.filter_evaluation_inputs = ["UseFilters"]',
  'value: input.name === "UseFilters" ? false : input.value',
  'runType: "manual_fixture"',
  'windowLabel: "filter_evaluation_backbone_only"',
  "persistParsedEvidence: false",
  "fullHash(exactFinalSource) !== sourceSha256",
  '"strategy.record_filter_evaluation"'
]) {
  requireSource(runner, snippet, `Runner is missing filter-evaluation contract: ${snippet}.`);
}
requireSource(
  runner,
  "strategy_id: persistParsedEvidence ? strategyId : undefined",
  "Evidence-only parsing can still write canonical strategy run evidence."
);
requireSource(
  runner,
  "variant_id: persistParsedEvidence ? variantId : undefined",
  "Evidence-only parsing can still write canonical variant run evidence."
);

const tunableStart = runner.indexOf("function approvedTunableNames");
const tunableEnd = runner.indexOf("function fixedParameterNames", tunableStart);
const tunableSource = runner.slice(tunableStart, tunableEnd);
if (tunableSource.includes("filter_evaluation_inputs")) {
  throw new Error("UseFilters can incorrectly enter parameter optimization.");
}

const evaluationCall = runner.indexOf("const filterEvaluation = await maybeRunFilterEfficiencyEvaluation");
const finalizationCall = runner.indexOf("await finishConditionFinalReoptimization", evaluationCall);
if (evaluationCall < 0 || finalizationCall < evaluationCall) {
  throw new Error("Filter evaluation is not a late, evidence-only step before final storage.");
}
const evaluationFunctionStart = runner.indexOf("async function maybeRunFilterEfficiencyEvaluation");
const finalBacktestStart = runner.indexOf("async function runFinalBacktest", evaluationFunctionStart);
const evaluationFunction = runner.slice(evaluationFunctionStart, finalBacktestStart);
for (const status of ['status: "skipped"', 'status: "failed"', 'status: "completed"']) {
  requireSource(evaluationFunction, status, `Filter evaluation does not handle ${status}.`);
}
if (evaluationFunction.includes("throw error;")) {
  throw new Error("Evidence-only filter evaluation can propagate an error into final storage.");
}

for (const snippet of [
  "async function dbUpsertFilterEvaluation",
  "ON CONFLICT (filter_evaluation_id)",
  "backbonePlusFilterProfitFactor - backboneOnlyProfitFactor",
  "backboneOnlyDrawdown - backbonePlusFilterDrawdown",
  "tradesBefore - tradesAfter"
]) {
  requireSource(server, snippet, `Filter-evaluation persistence is missing: ${snippet}.`);
}

const client = new Client({
  name: "tiro-filter-efficiency-contract",
  version: "0.1.0"
});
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

try {
  await client.connect(transport);
  const tools = await client.listTools();
  if (!tools.tools.some((tool) => tool.name === "strategy.record_filter_evaluation")) {
    throw new Error("strategy.record_filter_evaluation is not registered.");
  }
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
    backbone_rules: {
      buy: "Buy completed-bar direction.",
      sell: "Sell completed-bar direction.",
      exit: "Exit on completed-bar direction reversal."
    },
    filters: [{ name: "diagnostic_filter", rule: "Test-only filter metadata." }],
    filter_rationale: "Contract validation fixture.",
    parameter_manifest: {
      thesis_inputs: [],
      risk_execution_inputs: ["RiskPercent", "StopLossPercent"],
      filter_evaluation_inputs: ["UseFilters"]
    }
  };
  const missingToggle = await callTool("strategy.validate_mq5_rules", {
    source: strategyTemplate,
    ...metadata
  });
  if (!missingToggle?.data?.errors?.includes("has_filter_evaluation_contract")) {
    throw new Error(`Missing filter toggle was not rejected: ${JSON.stringify(missingToggle)}.`);
  }
  const contractSource = strategyTemplate
    .replace(
      "input double StopLossPercent = 1.0;",
      "input double StopLossPercent = 1.0;\ninput bool UseFilters = true;"
    )
    .replace(
      "bool PassesFilters(SignalDirection signal)\n  {\n   return signal != SIGNAL_NONE;",
      "bool PassesFilters(SignalDirection signal)\n  {\n   if(!UseFilters) return true;\n   return signal != SIGNAL_NONE;"
    );
  const validToggle = await callTool("strategy.validate_mq5_rules", {
    source: contractSource,
    ...metadata
  });
  if (!validToggle?.data?.checks?.has_filter_evaluation_contract) {
    throw new Error(`Valid filter toggle contract was rejected: ${JSON.stringify(validToggle)}.`);
  }
  console.log(JSON.stringify({
    ok: true,
    writer_registered: true,
    invalid_toggle_rejected: true,
    valid_toggle_accepted: true
  }, null, 2));
} finally {
  await client.close();
}

async function callTool(name, arguments_) {
  const result = await client.callTool({ name, arguments: arguments_ });
  const text = result.content.find((part) => part.type === "text")?.text;
  return text ? JSON.parse(text) : null;
}
