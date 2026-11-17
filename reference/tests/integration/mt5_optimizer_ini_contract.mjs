import { existsSync, readFileSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const runId = "fixture_optimizer_ini_contract";
const isolatedLocalWorkRoot = join(workspaceRoot, "local_work", "test_harness", "mt5_optimizer_ini_contract");
let mt5SetPath = null;

const client = new Client({ name: "tiro-mt5-optimizer-ini-contract", version: "0.1.0" });
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: dotenvPath,
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: isolatedLocalWorkRoot
  }
});

try {
  await client.connect(transport);
  const result = await client.callTool(
    {
      name: "mt5.generate_ini",
      arguments: {
        run_id: runId,
        variant_id: "fixture-V1",
        temporary_ex5_path: "TiroTemp/fixture_optimizer_ini_contract/fixture.ex5",
        symbol: "EURUSD",
        timeframe: "M5",
        from_date: "2020.01.01",
        to_date: "2020.02.01",
        model: "ohlc",
        optimization: true,
        terminal_profile_id: "mt5-portable-01",
        report_path: join(workspaceRoot, "local_work", "runs", runId, "optimization.xml"),
        expert_parameters: [
          { name: "EntryStartHour", value: 8, start: 7, step: 1, stop: 9, optimize: true },
          { name: "EntryEndHour", value: 16, start: 15, step: 1, stop: 17, optimize: true }
        ],
        upload_to_cos: false
      }
    },
    undefined,
    { timeout: 60000 }
  );
  const text = result.content.find((part) => part.type === "text")?.text;
  const payload = text ? JSON.parse(text) : null;
  if (!payload?.ok) throw new Error(`mt5.generate_ini failed: ${text || "missing result text"}`);

  const data = payload.data || {};
  mt5SetPath = data.mt5_expert_parameters_path || null;
  const iniText = readFileSync(data.ini_path, "utf8");
  const setText = readFileSync(data.expert_parameters_path, "utf8");
  if (!/Optimization=1/.test(iniText)) throw new Error("Generated tester.ini did not enable optimization.");
  if (!/^Deposit=10000$/m.test(iniText)) throw new Error("Generated tester.ini did not use the 10k_v1 default deposit.");
  if (!/ExpertParameters=/.test(iniText)) throw new Error("Generated tester.ini did not reference ExpertParameters.");
  if (!/EntryStartHour=8\|\|7\|\|1\|\|9\|\|Y/.test(setText)) throw new Error("Local set file did not mark EntryStartHour for optimization.");
  if (!mt5SetPath || !existsSync(mt5SetPath)) throw new Error("MT5 profile set file was not written.");

  const forwardResult = await client.callTool({ name: "mt5.generate_ini", arguments: {
    run_id: runId, variant_id: "fixture-V1", temporary_ex5_path: "TiroTemp/fixture_optimizer_ini_contract/fixture.ex5",
    symbol: "EURUSD", timeframe: "M5", from_date: "2025.01.01", to_date: "2025.02.01",
    model: "ohlc", optimization: false, terminal_profile_id: "mt5-portable-01",
    expert_parameters: [{ name: "StopLossPercent", value: 2, optimize: false }, { name: "UseFilters", value: true, optimize: false }]
  } });
  const forwardPayload = JSON.parse(forwardResult.content.find(part => part.type === "text").text);
  if (!forwardPayload.ok) throw new Error("Native forward input generation failed.");
  const forwardIni = readFileSync(forwardPayload.data.ini_path, "utf8");
  const forwardSet = readFileSync(forwardPayload.data.mt5_expert_parameters_path, "utf8");
  if (!/^Optimization=0$/m.test(forwardIni) || !/^ExpertParameters=.+\.set$/m.test(forwardIni)
    || !/^StopLossPercent=2$/m.test(forwardSet) || !/^UseFilters=true$/m.test(forwardSet)) {
    throw new Error("Forward inputs must reach a native tester .set file with optimization disabled.");
  }

  console.log(JSON.stringify({
    ok: true,
    request_id: payload.request_id,
    ini_path: data.ini_path,
    expert_parameters_path: data.expert_parameters_path,
    mt5_expert_parameters_path: data.mt5_expert_parameters_path,
    mt5_expert_parameters_ini_value: data.mt5_expert_parameters_ini_value,
    initial_deposit: 10000
  }, null, 2));
} finally {
  await client.close();
  if (mt5SetPath) rmSync(mt5SetPath, { force: true });
  rmSync(isolatedLocalWorkRoot, { recursive: true, force: true });
}
