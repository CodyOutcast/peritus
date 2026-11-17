import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const args = parseArgs(process.argv.slice(2));
const client = new Client({ name: "tiro-database-history-cleanup", version: "0.1.0" });
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")
  }
});

try {
  await client.connect(transport);
  const result = await client.callTool({
    name: "system.cleanup_database_history",
    arguments: {
      retention_days: args.retentionDays,
      dry_run: !args.apply,
      max_trade_delete_count: args.maxTradeDeleteCount,
      max_correlation_delete_count: args.maxCorrelationDeleteCount
    }
  });
  const text = result.content.find((part) => part.type === "text")?.text || "";
  const payload = text ? JSON.parse(text) : null;
  if (!payload?.ok) throw new Error(text || "Database history cleanup returned no payload.");
  console.log(JSON.stringify(payload.data, null, 2));
} finally {
  await client.close();
}

function parseArgs(argv) {
  const parsed = {
    apply: false,
    retentionDays: 7,
    maxTradeDeleteCount: 250000,
    maxCorrelationDeleteCount: 50000
  };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--apply") parsed.apply = true;
    else if (arg === "--retention-days") parsed.retentionDays = positiveInteger(argv[++index], arg);
    else if (arg === "--max-trades") parsed.maxTradeDeleteCount = positiveInteger(argv[++index], arg);
    else if (arg === "--max-correlations") parsed.maxCorrelationDeleteCount = positiveInteger(argv[++index], arg);
    else throw new Error(`Unknown argument: ${arg}`);
  }
  return parsed;
}

function positiveInteger(value, flag) {
  const number = Number(value);
  if (!Number.isInteger(number) || number < 1) throw new Error(`${flag} requires a positive integer.`);
  return number;
}
