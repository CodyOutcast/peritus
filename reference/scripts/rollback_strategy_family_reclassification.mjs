import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import pg from "pg";
import { materializedAlphaCore } from "../services/alpha_core_v3.mjs";
import { markLessonProjectionsPending } from "../services/lesson_projection_maintenance.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(process.env.TIRO_WORKSPACE_ROOT || join(__dirname, ".."));
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));

const reportPath = process.argv.slice(2).find((value) => !value.startsWith("--"));
const apply = process.argv.includes("--apply");
if (!reportPath) throw new Error("Usage: node scripts/rollback_strategy_family_reclassification.mjs <report.json> [--apply]");

const report = JSON.parse(readFileSync(resolve(reportPath), "utf8"));
const before = report.rollback_before;
if (!report.applied || !before || !Array.isArray(before.strategies)) {
  throw new Error("The report does not contain an applied reclassification rollback manifest.");
}

const summary = {
  ok: true,
  dry_run: !apply,
  source_run_id: report.run_id,
  strategies: before.strategies.length,
  variants: before.variants?.length || 0,
  lessons: before.lessons?.length || 0,
  lesson_projections_pending: 0,
  alpha_cores: (before.strategies?.length || 0) + (before.variants?.length || 0),
  local_metadata: before.local_metadata?.length || 0,
  vector_reindex_strategy_ids: before.strategies.map((row) => row.strategy_id)
};

if (apply) {
  const restored = await rollback(before, report.run_id);
  summary.alpha_cores = restored.alpha_cores;
  summary.lesson_projections_pending = restored.lesson_projections_pending;
  restoreLocalMetadata(before.local_metadata || []);
}
process.stdout.write(`${JSON.stringify(summary, null, 2)}\n`);

async function rollback(state, sourceRunId) {
  const client = new pg.Client(postgresClientConfig());
  await client.connect();
  try {
    await client.query("BEGIN");
    const restoredLessons = [];
    for (const row of state.strategies) {
      await client.query(
        `UPDATE strategy SET strategy_family = $2, alpha_signature_json = $3::jsonb, updated_at = now()
         WHERE strategy_id = $1`,
        [row.strategy_id, row.strategy_family, JSON.stringify(row.alpha_signature_json || {})]
      );
    }
    for (const row of state.variants || []) {
      await client.query(
        `UPDATE strategy_variant SET strategy_family = $2, alpha_signature_json = $3::jsonb
         WHERE variant_id = $1`,
        [row.variant_id, row.strategy_family, JSON.stringify(row.alpha_signature_json || {})]
      );
    }
    for (const row of state.lessons || []) {
      const restored = await client.query(
        `UPDATE lesson
         SET alpha_signature_json = $2::jsonb,
             evidence_json = $3::jsonb
         WHERE lesson_id = $1
         RETURNING lesson_id, strategy_id, variant_id, text, tags_json, alpha_signature_json,
                   similar_strategy_ids_json, duplicate_alpha_verdict, confidence, evidence_json`,
        [row.lesson_id, JSON.stringify(row.alpha_signature_json || {}), JSON.stringify(row.evidence_json || {})]
      );
      if (restored.rowCount !== 1) throw new Error(`Lesson rollback target is missing: ${row.lesson_id}`);
      restoredLessons.push({
        ...restored.rows[0],
        derived_evidence: {
          learning_profile: row.evidence_json?.learning_profile || {}
        }
      });
    }
    const lessonProjectionInvalidation = await markLessonProjectionsPending(client, restoredLessons);
    const alphaCores = await materializeStrategyAlphaCores(
      client,
      state.strategies.map((row) => row.strategy_id)
    );
    await client.query(
      `INSERT INTO workflow_event (event_id, state, status, payload_json)
       VALUES ($1, 'operator.strategy_family_reclassification.rollback', 'completed', $2::jsonb)
       ON CONFLICT (event_id) DO NOTHING`,
      [`event_family_rollback_${String(sourceRunId).replace(/[^A-Za-z0-9_-]/g, "_").slice(-48)}`, JSON.stringify({ source_run_id: sourceRunId })]
    );
    await client.query("COMMIT");
    return {
      alpha_cores: alphaCores,
      lesson_projections_pending: lessonProjectionInvalidation.updated
    };
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    await client.end();
  }
}

async function materializeStrategyAlphaCores(client, strategyIds) {
  if (!strategyIds.length) return 0;
  const rows = (await client.query(
    `SELECT *
     FROM (
       SELECT
         'strategy'::text AS record_kind,
         s.strategy_id,
         NULL::text AS variant_id,
         s.strategy_family,
         s.logic_summary,
         s.rule_summary,
         s.backbone_name,
         s.backbone_rules_json,
         s.alpha_signature_json
       FROM strategy s
       WHERE s.strategy_id = ANY($1::text[])

       UNION ALL

       SELECT
         'strategy_variant'::text AS record_kind,
         sv.strategy_id,
         sv.variant_id,
         COALESCE(NULLIF(sv.strategy_family, ''), s.strategy_family) AS strategy_family,
         s.logic_summary,
         COALESCE(NULLIF(sv.alpha_signature_json->>'entry_rule', ''), s.rule_summary) AS rule_summary,
         COALESCE(
           NULLIF(sv.alpha_signature_json->>'backbone', ''),
           NULLIF(sv.backbone_filter_manifest_json->>'backbone_name', ''),
           s.backbone_name
         ) AS backbone_name,
         COALESCE(
           NULLIF(sv.alpha_signature_json->'rules', '{}'::jsonb),
           NULLIF(sv.alpha_signature_json->'backbone_rules', '{}'::jsonb),
           NULLIF(sv.backbone_filter_manifest_json->'backbone_rules', '{}'::jsonb),
           s.backbone_rules_json,
           '{}'::jsonb
         ) AS backbone_rules_json,
         sv.alpha_signature_json
       FROM strategy_variant sv
       JOIN strategy s ON s.strategy_id = sv.strategy_id
       WHERE sv.strategy_id = ANY($1::text[])
     ) catalog
     ORDER BY strategy_id, record_kind, variant_id NULLS FIRST`,
    [strategyIds]
  )).rows;
  const changes = rows.map((row) => {
    const core = materializedAlphaCore(row.alpha_signature_json, {
      strategy_family: row.strategy_family,
      backbone_name: row.backbone_name,
      rule_summary: row.rule_summary,
      logic_summary: row.logic_summary,
      backbone_rules_json: row.backbone_rules_json
    });
    return {
      record_kind: row.record_kind,
      strategy_id: row.strategy_id,
      variant_id: row.variant_id,
      policy_version: core.policy_version,
      core_hash: core.core_hash,
      core_components: core.core_components
    };
  });
  if (!changes.length) return 0;
  const payload = JSON.stringify(changes);
  const strategies = await client.query(
    `UPDATE strategy s
     SET alpha_core_policy_version = x.policy_version,
         alpha_core_hash = x.core_hash,
         alpha_core_components_json = x.core_components
     FROM jsonb_to_recordset($1::jsonb) AS x(
       record_kind text,
       strategy_id text,
       variant_id text,
       policy_version text,
       core_hash text,
       core_components jsonb
     )
     WHERE x.record_kind = 'strategy'
       AND s.strategy_id = x.strategy_id`,
    [payload]
  );
  const variants = await client.query(
    `UPDATE strategy_variant sv
     SET alpha_core_policy_version = x.policy_version,
         alpha_core_hash = x.core_hash,
         alpha_core_components_json = x.core_components
     FROM jsonb_to_recordset($1::jsonb) AS x(
       record_kind text,
       strategy_id text,
       variant_id text,
       policy_version text,
       core_hash text,
       core_components jsonb
     )
     WHERE x.record_kind = 'strategy_variant'
       AND sv.variant_id = x.variant_id`,
    [payload]
  );
  const updated = strategies.rowCount + variants.rowCount;
  if (updated !== rows.length) {
    throw new Error(`Alpha-core materialization updated ${updated} of ${rows.length} rollback catalog rows.`);
  }
  return updated;
}

function restoreLocalMetadata(rows) {
  const strategyRoot = resolve(localWorkRoot, "strategies");
  for (const row of rows) {
    const metadataPath = resolve(row.metadata_path);
    const rel = relative(strategyRoot, metadataPath);
    if (!rel || rel.startsWith("..") || rel.includes(":")) {
      throw new Error(`Refusing unsafe local metadata rollback path: ${metadataPath}`);
    }
    if (!existsSync(metadataPath)) throw new Error(`Local metadata rollback target is missing: ${metadataPath}`);
    const metadata = JSON.parse(readFileSync(metadataPath, "utf8"));
    if (row.had_strategy_family) metadata.strategy_family = row.strategy_family;
    else delete metadata.strategy_family;
    writeFileSync(metadataPath, `${JSON.stringify(metadata, null, 2)}\n`, "utf8");
  }
}

function postgresClientConfig() {
  const dsn = String(process.env.POSTGRES_DSN || "");
  if (/^postgres(?:ql)?:\/\//i.test(dsn)) return { connectionString: dsn, ssl: sslConfig(dsn), connectionTimeoutMillis: 10000 };
  const body = dsn.replace(/^pgsql:\/\//i, "").replace(/^pgsql:/i, "").replace(/^postgres(?:ql)?:/i, "");
  const values = Object.fromEntries(body.split(";").map((part) => part.trim()).filter(Boolean).map((part) => {
    const index = part.indexOf("=");
    return index < 0 ? null : [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
  }).filter(Boolean));
  return {
    host: values.host,
    port: values.port ? Number(values.port) : 5432,
    database: values.dbname || values.database,
    user: values.user || values.username,
    password: values.password,
    ssl: /^(require|verify-ca|verify-full|true)$/i.test(values.sslmode || values.ssl || "") ? { rejectUnauthorized: false } : undefined,
    connectionTimeoutMillis: 10000
  };
}

function sslConfig(dsn) {
  return /sslmode=(require|verify-ca|verify-full)/i.test(dsn) || /ssl=true/i.test(dsn) ? { rejectUnauthorized: false } : undefined;
}

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const index = trimmed.indexOf("=");
    if (index < 0) continue;
    const key = trimmed.slice(0, index).trim();
    let value = trimmed.slice(index + 1).trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) value = value.slice(1, -1);
    if (key && process.env[key] === undefined) process.env[key] = value;
  }
}
