import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { validateFilterToggleSourceContract } from "../../services/mql5_validation/filter_toggle_contract.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const runnerPath = join(workspaceRoot, "services", "autonomous_loop", "runner.mjs");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const runner = readFileSync(runnerPath, "utf8");
const server = readFileSync(serverPath, "utf8");

assert.match(runner, /input bool UseFilters = true/);
assert.match(runner, /if\(!UseFilters\) return true/);
assert.match(runner, /filter_evaluation_inputs\s*=\s*\["UseFilters"\]/);
assert.match(runner, /legacy_missing_manifest_contract/);
assert.match(runner, /source_toggle_contract_missing/);
assert.match(runner, /exactFinalSource,[\s\S]*?persistParsedEvidence:\s*false/);
assert.match(runner, /runType:\s*"manual_fixture"/);
assert.match(runner, /windowLabel:\s*"filter_evaluation_backbone_only"/);
assert.match(runner, /expertParameters/);
assert.match(runner, /strategy_id:\s*persistParsedEvidence\s*\?\s*strategyId\s*:\s*undefined/);
assert.match(runner, /variant_id:\s*persistParsedEvidence\s*\?\s*variantId\s*:\s*undefined/);
assert.match(runner, /condition\.filter_evaluation_failed/);
assert.match(runner, /finalCandidate\.filters\.length && filterEvaluation\.status !== "completed"/);
assert.match(runner, /exact-source filter evidence is/);
assert.match(runner, /return summary;\s*\}\s*\}\s*async function runFinalBacktest/);

const approvedTunables = runner.match(/function approvedTunableNames[\s\S]*?\n\}/)?.[0] || "";
assert.ok(approvedTunables, "approvedTunableNames must exist.");
assert.doesNotMatch(
  approvedTunables,
  /filter_evaluation_inputs/,
  "UseFilters must remain outside optimization."
);

assert.match(server, /"strategy\.record_filter_evaluation"/);
assert.match(server, /INSERT INTO filter_evaluation/);
assert.match(server, /ON CONFLICT \(filter_evaluation_id\)/);
assert.match(server, /backbonePlusFilterProfitFactor - backboneOnlyProfitFactor/);
assert.match(server, /backboneOnlyDrawdown - backbonePlusFilterDrawdown/);
assert.match(server, /\(tradesBefore - tradesAfter\) \/ tradesBefore/);

const validToggleSource = `
input bool UseFilters = true;
int atrHandle;
int OnInit() { atrHandle = iATR(_Symbol, PERIOD_CURRENT, 14); return INIT_SUCCEEDED; }
void OnDeinit(const int reason) { IndicatorRelease(atrHandle); }
bool PassesFilters() { if(!UseFilters) return true; return true; }
`;
assert.equal(validateFilterToggleSourceContract(validToggleSource).ok, true);
assert.equal(validateFilterToggleSourceContract(validToggleSource.replace(
  "if(!UseFilters) return true;",
  "if(!UseFilters) { return true; }"
)).ok, true);

const conditionalHandleSource = validToggleSource.replace(
  "atrHandle = iATR(_Symbol, PERIOD_CURRENT, 14);",
  "if(UseFilters) atrHandle = iATR(_Symbol, PERIOD_CURRENT, 14);"
);
assert.deepEqual(
  validateFilterToggleSourceContract(conditionalHandleSource).errors,
  ["use_filters_outside_passes_filters"]
);

const client = new Client({
  name: "tiro-filter-evaluation-contract",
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
  assert.ok(
    tools.tools.some((tool) => tool.name === "strategy.record_filter_evaluation"),
    "Filter-evaluation writer must be exposed by the MCP server."
  );
  console.log(JSON.stringify({
    ok: true,
    contract: "evidence_only_filter_evaluation",
    writer_registered: true
  }, null, 2));
} finally {
  await client.close();
}
