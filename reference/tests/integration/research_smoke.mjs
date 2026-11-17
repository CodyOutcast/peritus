import { existsSync, mkdirSync, readFileSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import pg from "pg";
import { cleanupSmokeResidue } from "./smoke_cleanup_helper.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const localWorkRoot = join(workspaceRoot, "local_work", `budget_guard_smoke_research_${Date.now()}`);
loadDotEnv(dotenvPath);
mkdirSync(localWorkRoot, { recursive: true });

const query = `MQL5 Expert Advisor backtest smoke ${Date.now()}`;
const client = new Client({
  name: "tiro-research-smoke",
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
  const blockedDeepResearch = await client.callTool(
    {
      name: "research.web_search",
      arguments: {
        query: "quick easy lookup",
        research_depth: "deep_research"
      }
    },
    undefined,
    { timeout: 60000 }
  );
  const blockedText = blockedDeepResearch.content.find((part) => part.type === "text")?.text;
  const blockedPayload = blockedText ? JSON.parse(blockedText) : null;
  if (blockedPayload?.ok !== false) {
    throw new Error(`Expected unjustified deep_research to be blocked: ${JSON.stringify(blockedPayload, null, 2)}`);
  }

  const result = await client.callTool(
    {
      name: "research.web_search",
      arguments: { query, limit: 3 }
    },
    undefined,
    { timeout: 90000 }
  );
  const text = result.content.find((part) => part.type === "text")?.text;
  const payload = text ? JSON.parse(text) : null;
  if (!payload?.ok || !payload.data?.db?.source_ids?.length) {
    throw new Error(`research.web_search did not persist sources: ${JSON.stringify(payload, null, 2)}`);
  }

  const cachedResult = await client.callTool(
    {
      name: "research.web_search",
      arguments: { query, limit: 2 }
    },
    undefined,
    { timeout: 90000 }
  );
  const cachedText = cachedResult.content.find((part) => part.type === "text")?.text;
  const cachedPayload = cachedText ? JSON.parse(cachedText) : null;
  if (!cachedPayload?.ok || cachedPayload.data?.paid_provider_called !== false || cachedPayload.data?.provider !== "local_cache") {
    throw new Error(`research.web_search did not reuse cached sources: ${JSON.stringify(cachedPayload, null, 2)}`);
  }

  const localLookupResult = await client.callTool(
    {
      name: "research.local_lookup",
      arguments: { query, limit: 2, exact_only: true }
    },
    undefined,
    { timeout: 60000 }
  );
  const localLookupText = localLookupResult.content.find((part) => part.type === "text")?.text;
  const localLookupPayload = localLookupText ? JSON.parse(localLookupText) : null;
  if (!localLookupPayload?.ok || localLookupPayload.data?.source_count < 1 || localLookupPayload.data?.paid_provider_called !== false) {
    throw new Error(`research.local_lookup did not find cached sources: ${JSON.stringify(localLookupPayload, null, 2)}`);
  }

  const db = new pg.Client(postgresClientConfig());
  await db.connect();
  try {
    const rows = await db.query("SELECT count(*)::int AS sources FROM research_source WHERE query = $1", [query]);
    if (rows.rows[0].sources < 1) {
      throw new Error(`Expected persisted research_source rows for ${query}`);
    }
    console.log(
      JSON.stringify(
        {
          ok: true,
          query,
          request_id: payload.data.request_id,
          source_ids: payload.data.db.source_ids,
          source_count: rows.rows[0].sources,
          cached_provider: cachedPayload.data.provider,
          cached_paid_provider_called: cachedPayload.data.paid_provider_called,
          local_lookup_count: localLookupPayload.data.source_count
        },
        null,
        2
      )
    );
  } finally {
    await db.end();
  }
} finally {
  await client.close();
  process.env.TIRO_LOCAL_WORK_ROOT = localWorkRoot;
  cleanupSmokeResidue(workspaceRoot);
  if (existsSync(localWorkRoot)) rmSync(localWorkRoot, { recursive: true, force: true });
}

function loadDotEnv(path) {
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const index = trimmed.indexOf("=");
    if (index < 0) continue;
    const key = trimmed.slice(0, index).trim();
    let value = trimmed.slice(index + 1).trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
      value = value.slice(1, -1);
    }
    if (key && process.env[key] === undefined) process.env[key] = value;
  }
}

function postgresClientConfig() {
  const dsn = process.env.POSTGRES_DSN || "";
  if (/^postgres(?:ql)?:\/\//i.test(dsn)) {
    return { connectionString: dsn, connectionTimeoutMillis: 10000 };
  }
  const body = dsn
    .replace(/^pgsql:\/\//i, "")
    .replace(/^pgsql:/i, "")
    .replace(/^postgres(?:ql)?:/i, "");
  const values = Object.fromEntries(
    body.split(";")
      .map((part) => part.trim())
      .filter(Boolean)
      .map((part) => {
        const index = part.indexOf("=");
        return index < 0 ? null : [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
      })
      .filter(Boolean)
  );
  return {
    host: values.host,
    port: values.port ? Number(values.port) : 5432,
    database: values.dbname || values.database,
    user: values.user || values.username,
    password: values.password,
    connectionTimeoutMillis: 10000
  };
}
