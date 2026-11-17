import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const dotenvPath = join(workspaceRoot, ".env");
loadDotEnv(dotenvPath);

const strategyId = process.env.TIRO_BACKFILL_SMOKE_STRATEGY_ID || "MANUAL-ORB_CLASSIC__XAUUSD_M30-F82CE559";
const variantId = process.env.TIRO_BACKFILL_SMOKE_VARIANT_ID || `${strategyId}-V1`;
const requiredToDate = process.env.TIRO_BACKFILL_SMOKE_TO_DATE || new Date().toISOString().slice(0, 10);
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const client = new Client({ name: "tiro-portfolio-evidence-backfill-smoke", version: "0.1.0" });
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
    name: "report.backfill_parsed_evidence",
    arguments: {
      strategy_id: strategyId,
      variant_id: variantId,
      required_to_date: requiredToDate,
      max_age_days: 35
    }
  }, undefined, { timeout: 120000 });
  const text = result.content.find((item) => item.type === "text")?.text;
  const payload = text ? JSON.parse(text) : null;
  if (!payload?.ok || !payload.data?.backfilled || !payload.data?.weekly_metric_snapshot?.recorded) {
    throw new Error(`Parsed evidence was not backfilled: ${text || "empty response"}`);
  }

  const recent3m = Number(payload.data.weekly_metric_snapshot.recent_3m_profit_factor);
  const recent12m = Number(payload.data.weekly_metric_snapshot.recent_12m_profit_factor);
  if (!Number.isFinite(recent3m) || !Number.isFinite(recent12m) || recent12m <= 0) {
    throw new Error(`Backfilled snapshot cannot produce EdgeFactor: ${JSON.stringify(payload.data.weekly_metric_snapshot)}`);
  }
  console.log(JSON.stringify({
    ok: true,
    strategy_id: strategyId,
    source_run_id: payload.data.source_run_id,
    source_to_date: payload.data.source_to_date,
    age_days: payload.data.age_days,
    trade_count: payload.data.trade_count,
    equity_point_count: payload.data.equity_point_count,
    recent_3m_profit_factor: recent3m,
    recent_12m_profit_factor: recent12m,
    edge_factor: Number((recent3m / recent12m).toFixed(6))
  }, null, 2));
} finally {
  await client.close();
}

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  for (const rawLine of readFileSync(path, "utf8").split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    const separator = line.indexOf("=");
    if (separator <= 0) continue;
    const key = line.slice(0, separator).trim();
    if (process.env[key] !== undefined) continue;
    let value = line.slice(separator + 1).trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
      value = value.slice(1, -1);
    }
    process.env[key] = value;
  }
}
