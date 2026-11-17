import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");

if (!existsSync(serverPath)) {
  throw new Error(`Missing MCP server: ${serverPath}`);
}

const client = new Client({
  name: "tiro-mcp-smoke",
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
  const tools = await client.listTools();
  const toolNames = tools.tools.map((tool) => tool.name);

  if (!toolNames.includes("system.health_check")) {
    throw new Error(`system.health_check is not registered. Tools: ${toolNames.join(", ")}`);
  }
  if (!toolNames.includes("system.log_status")) {
    throw new Error(`system.log_status is not registered. Tools: ${toolNames.join(", ")}`);
  }
  if (!toolNames.includes("system.budget_status")) {
    throw new Error(`system.budget_status is not registered. Tools: ${toolNames.join(", ")}`);
  }
  if (!toolNames.includes("research.local_lookup")) {
    throw new Error(`research.local_lookup is not registered. Tools: ${toolNames.join(", ")}`);
  }

  const result = await client.callTool({
    name: "system.health_check",
    arguments: {}
  });
  const text = result.content.find((part) => part.type === "text")?.text;
  const payload = text ? JSON.parse(text) : null;

  if (!payload?.ok) {
    throw new Error(`health_check failed: ${text || "missing result text"}`);
  }

  console.log(
    JSON.stringify(
      {
        ok: true,
        tool_count: toolNames.length,
        request_id: payload.request_id,
        providers_configured: Object.fromEntries(
          Object.entries(payload.data.providers || {}).map(([name, status]) => [name, Boolean(status.configured)])
        ),
        budget: payload.data.budget || null,
        logging: payload.data.logging || null
      },
      null,
      2
    )
  );
} finally {
  await client.close();
}
