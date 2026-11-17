import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { cleanupSmokeResidue } from "./smoke_cleanup_helper.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const templatePath = join(workspaceRoot, "templates", "mql5", "tiro_strategy_template.mq5");

if (!existsSync(templatePath)) {
  throw new Error(`Missing template: ${templatePath}`);
}

const client = new Client({
  name: "tiro-mt5-compile-smoke",
  version: "0.1.0"
});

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
      build_id: "smoke_template_generated_name",
      source_path: templatePath,
      file_name: "STRAT-SMOKE-20260620-ABCDEF_STRAT-SMOKE-20260620-ABCDEF-V1",
      terminal_profile_id: "mt5-portable-01",
      timeout_ms: 60000
    }
  });
  const text = result.content.find((part) => part.type === "text")?.text;
  const payload = text ? JSON.parse(text) : null;

  if (!payload?.ok || !payload.data?.ok) {
    throw new Error(`MT5 compile smoke failed: ${text || "missing result text"}`);
  }

  console.log(
    JSON.stringify(
      {
        ok: true,
        request_id: payload.request_id,
        temporary_ex5_path: payload.data.temporary_ex5_path,
        mt5_expert_path: payload.data.mt5_expert_path,
        mt5_expert_absolute_path: payload.data.mt5_expert_absolute_path,
        compile_log_path: payload.data.compile_log_path,
        diagnostics: payload.data.diagnostics
      },
      null,
      2
    )
  );
} finally {
  await client.close();
  cleanupSmokeResidue(workspaceRoot);
}
