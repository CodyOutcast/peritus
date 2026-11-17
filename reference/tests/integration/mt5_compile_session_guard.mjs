import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { loadMql5PrimitiveRegistry } from "../../services/mql5_validation/mql5_primitives.mjs";
import { cleanupSmokeResidue } from "./smoke_cleanup_helper.mjs";

const workspaceRoot = resolve(process.cwd());
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const template = readFileSync(join(workspaceRoot, "templates", "mql5", "tiro_strategy_template.mq5"), "utf8");
const helper = loadMql5PrimitiveRegistry().functions_by_name.get("IsSafeBrokerEntryTime")?.source || "";
const guardedSource = `${template
  .replace(
    "void OnTick()\n  {\n   if(!IsNewBar())",
    "void OnTick()\n  {\n   bool safeBrokerEntryTime = IsSafeBrokerEntryTime();\n   if(!safeBrokerEntryTime)\n      DeleteStrategyOrders();\n\n   if(!IsNewBar())"
  )
  .replace(
    "   if(HasStrategyExposure())",
    "   if(!safeBrokerEntryTime)\n      return;\n\n   if(HasStrategyExposure())"
  )}\n\n${helper}\n`;
const temporaryRoot = mkdtempSync(join(tmpdir(), "tiro-session-guard-"));
const sourcePath = join(temporaryRoot, "session_guard_compile.mq5");
writeFileSync(sourcePath, guardedSource, "utf8");

const client = new Client({ name: "tiro-session-guard-compile", version: "0.1.0" });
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
  const result = await client.callTool({
    name: "mt5.compile_mq5_temp",
    arguments: {
      build_id: "smoke_session_entry_guard",
      source_path: sourcePath,
      file_name: "STRAT-SMOKE-SESSION-GUARD_STRAT-SMOKE-SESSION-GUARD-V1",
      terminal_profile_id: "mt5-portable-01",
      timeout_ms: 60000
    }
  });
  const text = result.content.find((part) => part.type === "text")?.text;
  const payload = text ? JSON.parse(text) : null;
  if (!payload?.ok || !payload.data?.ok) {
    throw new Error(`MT5 session-guard compile failed: ${text || "missing result text"}`);
  }
  console.log(JSON.stringify({
    ok: true,
    diagnostics: payload.data.diagnostics
  }, null, 2));
} finally {
  await client.close();
  rmSync(temporaryRoot, { recursive: true, force: true });
  cleanupSmokeResidue(workspaceRoot);
}
