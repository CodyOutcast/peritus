import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const sqzSourcePath = join(
  workspaceRoot,
  "local_work",
  "strategies",
  "STRAT-20260621050956-A5D9CE",
  "STRAT-20260621050956-A5D9CE-V6",
  "source.mq5"
);

if (!existsSync(sqzSourcePath)) {
  throw new Error(`Missing SQZ V6 source for optimizer scaffold smoke: ${sqzSourcePath}`);
}

function sourceWithMinimalOptimizerScaffold(source) {
  const text = String(source || "");
  if (/\bOnTesterInit\s*\(/.test(text) || /\bOnTesterDeinit\s*\(/.test(text)) {
    throw new Error("Smoke source already defines MT5 tester optimizer hooks.");
  }
  return [
    text.trimEnd(),
    "",
    "int OnTesterInit()",
    "{",
    "   bool ok = true;",
    '   ok = ParameterSetRange("SqueezeBBDeviation",true,2.0,1.0,0.5,3.0) && ok;',
    '   ok = ParameterSetRange("EntryStartHour",true,8,7,1,9) && ok;',
    '   ok = ParameterSetRange("EntryEndHour",true,19,18,1,20) && ok;',
    '   if(!ok) Print("Tiro optimizer ParameterSetRange failed; check input names and ranges.");',
    "   return ok ? INIT_SUCCEEDED : INIT_FAILED;",
    "}",
    "",
    "void OnTesterDeinit()",
    "{",
    "}",
    ""
  ].join("\n");
}

const source = sourceWithMinimalOptimizerScaffold(readFileSync(sqzSourcePath, "utf8"));
const client = new Client({ name: "tiro-mt5-optimizer-scaffold-smoke", version: "0.1.0" });
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: dotenvPath,
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: join(workspaceRoot, "local_work")
  }
});

try {
  await client.connect(transport);
  const result = await client.callTool({
    name: "mt5.compile_mq5_temp",
    arguments: {
      build_id: `optimizer_scaffold_smoke_${Date.now()}`,
      source,
      file_name: "optimizer_scaffold_smoke_STRAT-20260621050956-A5D9CE_V6",
      terminal_profile_id: "mt5-portable-01",
      timeout_ms: 60000
    }
  }, undefined, { timeout: 180000 });

  const text = result.content.find((part) => part.type === "text")?.text;
  const payload = text ? JSON.parse(text) : null;
  const data = payload?.data || {};
  if (!payload?.ok || data.ok !== true) {
    throw new Error(`Optimizer scaffold compile smoke failed: ${text || "missing result text"}`);
  }
  if (Number(data.diagnostics?.errors || 0) !== 0 || Number(data.diagnostics?.warnings || 0) !== 0) {
    throw new Error(`Optimizer scaffold compile was not clean: ${JSON.stringify(data.diagnostics, null, 2)}`);
  }

  console.log(JSON.stringify({
    ok: true,
    request_id: payload.request_id,
    mq5_path: data.mq5_path,
    temporary_ex5_path: data.temporary_ex5_path,
    mt5_expert_path: data.mt5_expert_path,
    compile_log_path: data.compile_log_path,
    diagnostics: {
      errors: data.diagnostics.errors,
      warnings: data.diagnostics.warnings,
      compile_log_has_result: data.diagnostics.compile_log_has_result,
      ex5_exists: data.diagnostics.ex5_exists,
      duration_ms: data.duration_ms
    }
  }, null, 2));
} finally {
  await client.close();
}
