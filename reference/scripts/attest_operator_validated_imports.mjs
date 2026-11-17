import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import pg from "pg";
import {
  buildSourceReadinessAttestation,
  sourceReadinessAssurance
} from "../services/source_readiness_attestation.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..");
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
const dotenvPath = resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env"));
loadDotEnv(dotenvPath);

const apply = process.argv.includes("--apply");
const refreshSummary = apply && !process.argv.includes("--no-refresh-summary");
const approvedBy = argumentValue("--approved-by") || "operator_user";
const reason = argumentValue("--reason")
  || "Operator confirmed existing manual imports and portfolio strategies are valid.";

if (!process.env.POSTGRES_DSN) throw new Error("POSTGRES_DSN is not configured.");

const db = new pg.Client(postgresClientConfig());
await db.connect();
let candidates = [];
let updated = [];
try {
  const result = await db.query(`
    SELECT
      s.strategy_id,
      s.name AS strategy_name,
      s.current_variant_id,
      sv.mq5_sha256,
      sv.source_verification_json,
      sv.source_verified_sha256,
      sv.source_verified_at,
      sv.validation_json
    FROM strategy s
    JOIN strategy_variant sv ON sv.variant_id = s.current_variant_id
    WHERE (s.strategy_id LIKE 'MANUAL-%' OR s.strategy_id LIKE 'PORTFOLIO-%')
      AND COALESCE(sv.mq5_sha256, '') <> ''
      AND EXISTS (
        SELECT 1
        FROM strategy_condition sc
        WHERE sc.strategy_id = s.strategy_id
          AND sc.status = 'stored_for_review'
      )
    ORDER BY s.strategy_id
  `);
  candidates = result.rows.filter((row) => !sourceReadinessAssurance({
    mq5Sha256: row.mq5_sha256,
    sourceVerification: row.source_verification_json,
    sourceVerifiedSha256: row.source_verified_sha256,
    sourceVerifiedAt: row.source_verified_at,
    validation: row.validation_json
  }).ready);

  if (apply && candidates.length) {
    await db.query("BEGIN");
    try {
      for (const row of candidates) {
        const attestation = buildSourceReadinessAttestation({
          sourceSha256: row.mq5_sha256,
          method: "operator_attestation",
          attestedBy: approvedBy,
          origin: "operator_confirmed_existing_import_or_portfolio"
        });
        const update = await db.query(`
          UPDATE strategy_variant
          SET validation_json = COALESCE(validation_json, '{}'::jsonb)
            || jsonb_build_object('source_readiness_attestation', $3::jsonb)
          WHERE variant_id = $1
            AND mq5_sha256 = $2
          RETURNING variant_id
        `, [row.current_variant_id, row.mq5_sha256, JSON.stringify(attestation)]);
        if (!update.rowCount) {
          throw new Error(`Source changed while attesting ${row.strategy_id}; no update was applied.`);
        }
        const eventId = `event_operator_source_attestation_${sha256Text([
          row.strategy_id,
          row.current_variant_id,
          row.mq5_sha256,
          approvedBy
        ].join("|")).slice(0, 24)}`;
        await db.query(`
          INSERT INTO workflow_event (
            event_id, strategy_id, variant_id, state, status, payload_json
          )
          VALUES ($1, $2, $3, 'operator.source_readiness_attestation', 'completed', $4::jsonb)
          ON CONFLICT (event_id)
          DO UPDATE SET payload_json = EXCLUDED.payload_json
        `, [eventId, row.strategy_id, row.current_variant_id, JSON.stringify({
          source_sha256: row.mq5_sha256,
          approved_by: approvedBy,
          reason,
          attestation
        })]);
        updated.push({
          strategy_id: row.strategy_id,
          strategy_name: row.strategy_name,
          variant_id: row.current_variant_id,
          source_sha256: row.mq5_sha256,
          attestation
        });
      }
      await db.query("COMMIT");
    } catch (error) {
      await db.query("ROLLBACK");
      throw error;
    }
  }
} finally {
  await db.end();
}

let localMetadataUpdated = 0;
if (apply) {
  for (const row of updated) {
    const metadataPath = join(
      localWorkRoot,
      "strategies",
      row.strategy_id,
      row.variant_id,
      "metadata.json"
    );
    if (!existsSync(metadataPath)) continue;
    const metadata = JSON.parse(readFileSync(metadataPath, "utf8"));
    metadata.validation = {
      ...(metadata.validation || {}),
      source_readiness_attestation: row.attestation
    };
    metadata.source_readiness_attestation = row.attestation;
    writeJson(metadataPath, metadata);
    localMetadataUpdated += 1;
  }
}

const refreshed = refreshSummary
  ? await refreshPortfolioReadinessSummary()
  : null;

console.log(JSON.stringify({
  ok: true,
  apply,
  candidate_count: candidates.length,
  updated_count: updated.length,
  local_metadata_updated_count: localMetadataUpdated,
  approved_by: approvedBy,
  reason,
  strategy_ids: (apply ? updated : candidates).map((row) => row.strategy_id),
  portfolio_readiness: refreshed
}, null, 2));

async function refreshPortfolioReadinessSummary() {
  const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
  const summaryPath = join(localWorkRoot, "control", "portfolio_readiness_summary.json");
  const previous = existsSync(summaryPath)
    ? JSON.parse(readFileSync(summaryPath, "utf8"))
    : {};
  const maxAgeHours = Number(previous?.data?.max_age_hours || 24 * 14);
  const client = new Client({
    name: "tiro-operator-source-attestation-refresh",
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
    const result = await client.callTool({
      name: "system.portfolio_readiness",
      arguments: { max_age_hours: maxAgeHours }
    });
    const text = result.content.find((part) => part.type === "text")?.text || "";
    if (!text) throw new Error("Portfolio readiness refresh returned no text payload.");
    const payload = JSON.parse(text);
    if (!payload.ok || !payload.data) {
      throw new Error(`Portfolio readiness refresh failed: ${text.slice(0, 1000)}`);
    }
    const summary = {
      generated_at: new Date().toISOString(),
      cycle_number: previous.cycle_number ?? null,
      ok: payload.data.ok !== false,
      data: payload.data
    };
    writeJson(summaryPath, summary);
    return {
      refreshed: true,
      summary_path: summaryPath,
      strategy_count: Number(payload.data.strategy_count || 0),
      ready_count: Number(payload.data.ready_count || 0),
      issue_count: Number(payload.data.issue_count || 0)
    };
  } finally {
    await client.close();
  }
}

function argumentValue(name) {
  const prefix = `${name}=`;
  return process.argv.find((arg) => arg.startsWith(prefix))?.slice(prefix.length) || "";
}

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const match = trimmed.match(/^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/);
    if (!match || process.env[match[1]] !== undefined) continue;
    let value = match[2].trim();
    const quote = value[0];
    if ((quote === "\"" || quote === "'") && value.endsWith(quote)) {
      value = value.slice(1, -1);
    }
    process.env[match[1]] = value;
  }
}

function postgresClientConfig() {
  const dsn = String(process.env.POSTGRES_DSN || "").trim();
  if (/^postgres(?:ql)?:\/\//i.test(dsn)) {
    return {
      connectionString: dsn,
      ssl: /sslmode=(require|verify-ca|verify-full)/i.test(dsn)
        ? { rejectUnauthorized: false }
        : undefined,
      connectionTimeoutMillis: 10000
    };
  }
  const body = dsn
    .replace(/^pgsql:\/\//i, "")
    .replace(/^pgsql:/i, "")
    .replace(/^postgres(?:ql)?:/i, "");
  const values = Object.fromEntries(body.split(";")
    .map((part) => part.trim())
    .filter(Boolean)
    .map((part) => {
      const index = part.indexOf("=");
      return index > 0
        ? [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()]
        : null;
    })
    .filter(Boolean));
  return {
    host: values.host,
    port: values.port ? Number(values.port) : undefined,
    database: values.dbname || values.database,
    user: values.user || values.username,
    password: values.password,
    ssl: /^(require|verify-ca|verify-full|true)$/i.test(values.sslmode || values.ssl || "")
      ? { rejectUnauthorized: false }
      : undefined,
    connectionTimeoutMillis: 10000
  };
}

function writeJson(path, value) {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

function sha256Text(value) {
  return createHash("sha256").update(String(value)).digest("hex");
}
