import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import pg from "pg";
import { syncPortfolioComponentStrategyStatuses } from "../services/portfolio_component_status_sync.mjs";
import { lockPortfolioRebalanceMembership } from "../services/portfolio_rebalance_ownership.mjs";

loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || ".env"));

const apply = process.argv.includes("--apply");
const strategyIds = process.argv
  .filter((arg) => arg.startsWith("--strategy-id="))
  .map((arg) => arg.slice("--strategy-id=".length).trim())
  .filter(Boolean);

if (!process.env.POSTGRES_DSN) {
  throw new Error("POSTGRES_DSN is required for portfolio component status sync.");
}

const client = new pg.Client(postgresClientConfig());
await client.connect();
try {
  await client.query("BEGIN");
  await lockPortfolioRebalanceMembership(client);
  const result = await syncPortfolioComponentStrategyStatuses(client, {
    strategyIds,
    reason: "Portfolio membership status reconciliation.",
    source: "manual_status_sync_script",
    approvedBy: "system"
  });
  if (apply) {
    await client.query("COMMIT");
  } else {
    await client.query("ROLLBACK");
  }
  console.log(JSON.stringify({
    ok: true,
    applied: apply,
    ...result
  }, null, 2));
} catch (error) {
  await client.query("ROLLBACK").catch(() => {});
  throw error;
} finally {
  await client.end();
}

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const match = trimmed.match(/^([A-Za-z_][A-Za-z0-9_]*)=(.*)$/);
    if (!match || process.env[match[1]] !== undefined) continue;
    process.env[match[1]] = normalizeEnvValue(match[2]);
  }
}

function normalizeEnvValue(value) {
  const trimmed = value.trim();
  if ((trimmed.startsWith("\"") && trimmed.endsWith("\"")) || (trimmed.startsWith("'") && trimmed.endsWith("'"))) {
    return trimmed.slice(1, -1);
  }
  return trimmed;
}

function postgresClientConfig() {
  const dsn = process.env.POSTGRES_DSN || "";
  const normalized = normalizePostgresDsn(dsn);
  if (typeof normalized === "string") {
    return {
      connectionString: normalized,
      ssl: sslConfig(dsn),
      connectionTimeoutMillis: 10000
    };
  }
  return {
    ...normalized,
    ssl: normalized.ssl || sslConfig(dsn),
    connectionTimeoutMillis: 10000
  };
}

function normalizePostgresDsn(dsn) {
  const trimmed = dsn.trim();
  if (/^postgres(?:ql)?:\/\//i.test(trimmed)) return trimmed;
  const keyValueBody = trimmed
    .replace(/^pgsql:\/\//i, "")
    .replace(/^pgsql:/i, "")
    .replace(/^postgres(?:ql)?:/i, "");
  if (!/(^|;)host\s*=/.test(keyValueBody)) return trimmed;
  const values = Object.fromEntries(
    keyValueBody
      .split(";")
      .map((part) => part.trim())
      .filter(Boolean)
      .map((part) => {
        const index = part.indexOf("=");
        if (index < 0) return null;
        return [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
      })
      .filter(Boolean)
  );
  return {
    host: values.host,
    port: values.port ? Number(values.port) : undefined,
    database: values.dbname || values.database,
    user: values.user || values.username,
    password: values.password,
    ssl: /^(require|verify-ca|verify-full|true)$/i.test(values.sslmode || values.ssl || "")
      ? { rejectUnauthorized: false }
      : undefined
  };
}

function sslConfig(dsn) {
  if (/sslmode=(require|verify-ca|verify-full)/i.test(dsn) || /ssl=true/i.test(dsn)) {
    return { rejectUnauthorized: false };
  }
  return undefined;
}
