import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import pg from "pg";
import { rejectOperatorStrategyConditions } from "../../services/operator_condition_rejection.mjs";

if (existsSync(".env")) process.loadEnvFile(".env");
const dsn = process.env.POSTGRES_DSN || "";
assert.ok(dsn, "POSTGRES_DSN is required for the rejection evidence contract");
let config;
if (/^postgres(?:ql)?:\/\//i.test(dsn)) {
  config = { connectionString: dsn, ssl: /sslmode=(require|verify-ca|verify-full)|ssl=true/i.test(dsn) ? { rejectUnauthorized: false } : undefined };
} else {
  const fields = Object.fromEntries(dsn.replace(/^pgsql:\/\//i, "").replace(/^pgsql:/i, "").replace(/^postgres(?:ql)?:/i, "").split(";").map((part) => {
    const index = part.indexOf("=");
    return [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
  }));
  config = { host: fields.host, port: Number(fields.port || 5432), database: fields.dbname || fields.database, user: fields.user || fields.username, password: fields.password,
    ssl: /^(require|verify-ca|verify-full|true)$/i.test(fields.sslmode || fields.ssl || "") ? { rejectUnauthorized: false } : undefined };
}
const client = new pg.Client({ ...config, connectionTimeoutMillis: 10000, statement_timeout: 10000 });
try {
  await client.connect();
  await client.query("BEGIN");
  // The real cascade runs against a transaction-local table, never production rows.
  await client.query(`CREATE TEMP TABLE strategy_condition (
    condition_id text PRIMARY KEY, strategy_id text, variant_id text, asset text, timeframe text,
    status text, updated_at timestamptz DEFAULT '2026-01-01', metrics_json jsonb
  ) ON COMMIT DROP`);
  const stages = ["broad_candidate", "broad_approved", "optimized_passed", "forward_passed", "stored_for_review", "rejected"];
  for (const [index, status] of stages.entries()) {
    await client.query("INSERT INTO strategy_condition(condition_id,strategy_id,variant_id,asset,timeframe,status,metrics_json) VALUES($1,'target',$2,'XAUUSD','M5',$3,$4::jsonb)",
      [`stage_${index}`, `variant_${index}`, status, JSON.stringify({ profit_factor: 1.5, trades: 800, source_hash: "preserve-me" })]);
  }
  await client.query("INSERT INTO strategy_condition(condition_id,strategy_id,status,metrics_json) VALUES('other','other_strategy','broad_approved','{}')");
  const before = (await client.query("SELECT * FROM strategy_condition ORDER BY condition_id")).rows;
  const changes = await rejectOperatorStrategyConditions(client, "target");
  assert.equal(changes.length, 5);
  assert.deepEqual(changes.map(row => row.old_status).sort(), stages.filter(stage => stage !== "rejected").sort());
  const after = (await client.query("SELECT * FROM strategy_condition ORDER BY condition_id")).rows;
  for (const previous of before) {
    const row = after.find(item => item.condition_id === previous.condition_id);
    assert.deepEqual(row.metrics_json, previous.metrics_json);
    assert.equal(row.variant_id, previous.variant_id);
    if (previous.strategy_id === "target") assert.equal(row.status, "rejected");
    if (previous.strategy_id !== "target" || previous.status === "rejected") assert.deepEqual(row, previous);
  }
  assert.deepEqual(await rejectOperatorStrategyConditions(client, "target"), []);
  console.log(JSON.stringify({ ok: true, stages_closed: 5, evidence_preserved: true, other_strategies_unchanged: true, idempotent: true }));
} finally {
  await client.query("ROLLBACK").catch(() => {});
  await client.end();
}
