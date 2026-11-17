import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const localWorkRoot = join(workspaceRoot, "local_work");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const toolProgressPath = join(localWorkRoot, "control", "tool_progress.json");

function toolText(result) {
  return result.content.find((part) => part.type === "text")?.text || "";
}

function parseToolPayload(result) {
  const text = toolText(result);
  if (!text) throw new Error("Tool did not return text content.");
  return JSON.parse(text);
}

const client = new Client({
  name: "tiro-serial-workflow-smoke",
  version: "0.1.0"
});

const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: dotenvPath,
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: localWorkRoot
  }
});

try {
  await client.connect(transport);
  const tools = await client.listTools();
  const names = new Set(tools.tools.map((tool) => tool.name));
  for (const name of ["system.health_audit", "system.portfolio_readiness"]) {
    if (!names.has(name)) throw new Error(`${name} is not registered.`);
  }

  const health = parseToolPayload(await client.callTool({
    name: "system.health_audit",
    arguments: {
      deep: false,
      work_item_stale_seconds: 7200,
      tool_progress_stale_seconds: 1800
    }
  }));
  if (!health.ok || !health.data || !Number.isFinite(Number(health.data.issue_count))) {
    throw new Error(`system.health_audit returned an invalid payload: ${JSON.stringify(health, null, 2)}`);
  }

  const portfolio = parseToolPayload(await client.callTool({
    name: "system.portfolio_readiness",
    arguments: {
      max_age_hours: 24 * 14
    }
  }));
  if (!portfolio.ok || !portfolio.data || !Number.isFinite(Number(portfolio.data.issue_count))) {
    throw new Error(`system.portfolio_readiness returned an invalid payload: ${JSON.stringify(portfolio, null, 2)}`);
  }
  if (!Array.isArray(portfolio.data.strategies)) {
    throw new Error("system.portfolio_readiness must expose its strategy rows at data.strategies.");
  }

  if (!existsSync(toolProgressPath)) {
    throw new Error(`Tool progress file was not written: ${toolProgressPath}`);
  }
  const toolProgress = JSON.parse(readFileSync(toolProgressPath, "utf8"));
  if (!toolProgress.request_id || !toolProgress.tool_name || !toolProgress.updated_at) {
    throw new Error(`Tool progress file has an invalid shape: ${JSON.stringify(toolProgress, null, 2)}`);
  }

  console.log(JSON.stringify({
    ok: true,
    health_issue_count: Number(health.data.issue_count),
    portfolio_issue_count: Number(portfolio.data.issue_count),
    last_progress_tool: toolProgress.tool_name,
    last_progress_status: toolProgress.status
  }, null, 2));
} finally {
  await client.close();
}
