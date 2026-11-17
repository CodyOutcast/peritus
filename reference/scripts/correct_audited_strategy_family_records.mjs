import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import pg from "pg";

import { materializedAlphaCore } from "../services/alpha_core_v3.mjs";
import { markLessonProjectionsPending } from "../services/lesson_projection_maintenance.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(process.env.TIRO_WORKSPACE_ROOT || join(__dirname, ".."));
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));

const TARGETS = Object.freeze([
  { strategy_id: "STRAT-20260831053916-579C5E", old_family: "momentum", variants: ["STRAT-20260831053916-579C5E-V1"] },
  { strategy_id: "STRAT-20260901002300-37BAA7", old_family: "momentum", variants: ["STRAT-20260901002300-37BAA7-V1"] },
  { strategy_id: "STRAT-20260901032818-DE1AC0", old_family: "trend following", variants: ["STRAT-20260901032818-DE1AC0-V1"] },
  { strategy_id: "STRAT-20260902084026-4E1930", old_family: "trend following", variants: ["STRAT-20260902084026-4E1930-V1", "STRAT-20260902084026-4E1930-V2"] },
  { strategy_id: "STRAT-20260902165528-84C817", old_family: "momentum", variants: ["STRAT-20260902165528-84C817-V1"] },
  { strategy_id: "STRAT-20260902225750-E74C97", old_family: "volatility", variants: ["STRAT-20260902225750-E74C97-V1"] },
  { strategy_id: "STRAT-20260903033515-75598F", old_family: "momentum", variants: ["STRAT-20260903033515-75598F-V1"] }
]);
const NEW_FAMILY = "breakout";
const AUDIT_ID = "TIRO_ACTIVITY_AUDIT_2026-09-03";
const args = process.argv.slice(2);
const apply = args.includes("--apply");
const rollbackIndex = args.indexOf("--rollback");
const rollbackSource = rollbackIndex >= 0 ? args[rollbackIndex + 1] : "";
if (apply && rollbackSource) throw new Error("Use either --apply or --rollback <report>, not both.");
if (rollbackIndex >= 0 && !rollbackSource) throw new Error("--rollback requires a correction report path.");

const reportRoot = resolve(localWorkRoot, "strategy_family_corrections");
mkdirSync(reportRoot, { recursive: true });

if (rollbackSource) {
  const result = await rollbackCorrection(resolve(rollbackSource));
  process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
} else {
  const runId = `audited_family_correction_${utcStamp()}_${sha256(String(Date.now())).slice(0, 8)}`;
  const reportPath = join(reportRoot, `${runId}.json`);
  const report = {
    ok: false,
    run_id: runId,
    audit_id: AUDIT_ID,
    generated_at: new Date().toISOString(),
    applied: false,
    dry_run: !apply,
    target_family: NEW_FAMILY,
    targets: TARGETS,
    rollback_before: null,
    database_updates: null,
    local_metadata_updates: null,
    post_apply_verification: null,
    errors: []
  };
  try {
    const before = await loadCorrectionState();
    validateCorrectionState(before);
    report.rollback_before = before;
    writeJson(reportPath, report);
    if (apply) {
      report.database_updates = await applyDatabaseCorrection(runId);
      report.applied = true;
      report.local_metadata_updates = applyLocalMetadataCorrection(before.local_metadata);
      report.post_apply_verification = await verifyCorrection();
      if (!report.post_apply_verification.ok) {
        throw new Error(`Post-apply verification failed: ${report.post_apply_verification.problems.join(", ")}`);
      }
    }
    report.ok = true;
  } catch (error) {
    report.errors.push({ message: sanitizeError(error) });
  } finally {
    writeJson(reportPath, report);
  }
  process.stdout.write(`${JSON.stringify({
    ok: report.ok,
    applied: report.applied,
    dry_run: report.dry_run,
    run_id: report.run_id,
    target_count: TARGETS.length,
    variant_count: TARGETS.flatMap((row) => row.variants).length,
    database_updates: report.database_updates,
    local_metadata_updates: report.local_metadata_updates,
    post_apply_verification: report.post_apply_verification,
    errors: report.errors,
    report_path: reportPath
  }, null, 2)}\n`);
  if (!report.ok) process.exitCode = 1;
}

async function loadCorrectionState() {
  const strategyIds = TARGETS.map((row) => row.strategy_id);
  const client = new pg.Client(postgresClientConfig());
  await client.connect();
  try {
    const strategies = (await client.query(
      `SELECT strategy_id, current_variant_id, current_status, strategy_family,
              alpha_signature_json, alpha_core_policy_version, alpha_core_hash, alpha_core_components_json
       FROM strategy WHERE strategy_id = ANY($1::text[]) ORDER BY strategy_id`,
      [strategyIds]
    )).rows;
    const variants = (await client.query(
      `SELECT variant_id, strategy_id, strategy_family, source_verification_json,
              alpha_signature_json, alpha_core_policy_version, alpha_core_hash, alpha_core_components_json
       FROM strategy_variant WHERE strategy_id = ANY($1::text[]) ORDER BY strategy_id, variant_id`,
      [strategyIds]
    )).rows;
    const conditions = (await client.query(
      `SELECT strategy_id, status, count(*)::int AS count
       FROM strategy_condition WHERE strategy_id = ANY($1::text[])
       GROUP BY strategy_id, status ORDER BY strategy_id, status`,
      [strategyIds]
    )).rows;
    const lessons = (await client.query(
      `SELECT lesson_id, strategy_id, variant_id, alpha_signature_json, evidence_json
       FROM lesson
       WHERE COALESCE(strategy_id, (SELECT sv.strategy_id FROM strategy_variant sv WHERE sv.variant_id = lesson.variant_id)) = ANY($1::text[])
       ORDER BY lesson_id`,
      [strategyIds]
    )).rows;
    return { strategies, variants, conditions, lessons, local_metadata: loadLocalMetadata() };
  } finally {
    await client.end();
  }
}

function validateCorrectionState(before) {
  const expectedVariantIds = new Set(TARGETS.flatMap((row) => row.variants));
  if (before.strategies.length !== TARGETS.length) {
    throw new Error(`Expected ${TARGETS.length} strategies but found ${before.strategies.length}.`);
  }
  if (before.variants.length !== expectedVariantIds.size || before.variants.some((row) => !expectedVariantIds.has(row.variant_id))) {
    throw new Error("The audited strategy variant set changed; refusing correction.");
  }
  for (const target of TARGETS) {
    const strategy = before.strategies.find((row) => row.strategy_id === target.strategy_id);
    if (!strategy) throw new Error(`Missing strategy ${target.strategy_id}.`);
    if (strategy.current_status !== "rejected") throw new Error(`${target.strategy_id} is no longer rejected.`);
    if (strategy.strategy_family !== target.old_family) {
      throw new Error(`${target.strategy_id} family changed from the audited value ${target.old_family}.`);
    }
    for (const variantId of target.variants) {
      const variant = before.variants.find((row) => row.variant_id === variantId);
      if (!variant || variant.strategy_family !== target.old_family) {
        throw new Error(`${variantId} is missing or no longer has audited family ${target.old_family}.`);
      }
    }
  }
  const liveCondition = before.conditions.find((row) => row.status !== "rejected");
  if (liveCondition) {
    throw new Error(`Correction target ${liveCondition.strategy_id} has non-rejected condition status ${liveCondition.status}.`);
  }
}

async function applyDatabaseCorrection(runId) {
  const client = new pg.Client(postgresClientConfig());
  await client.connect();
  const summary = { strategies: 0, variants: 0, lessons: 0, lesson_projections_pending: 0, alpha_cores: 0, events: 0 };
  try {
    await client.query("BEGIN");
    for (const target of TARGETS) {
      const correctedAt = new Date().toISOString();
      const correction = familyCorrectionPayload(target.old_family, correctedAt, runId);
      const strategyResult = await client.query(
        `UPDATE strategy
         SET strategy_family = $3,
             alpha_signature_json = jsonb_set(COALESCE(alpha_signature_json, '{}'::jsonb), '{family}', to_jsonb($3::text), true),
             updated_at = now()
         WHERE strategy_id = $1 AND current_status = 'rejected' AND strategy_family = $2`,
        [target.strategy_id, target.old_family, NEW_FAMILY]
      );
      if (strategyResult.rowCount !== 1) throw new Error(`Strategy correction precondition failed: ${target.strategy_id}.`);
      summary.strategies += strategyResult.rowCount;

      const variantResult = await client.query(
        `UPDATE strategy_variant
         SET strategy_family = $3,
             alpha_signature_json = jsonb_set(COALESCE(alpha_signature_json, '{}'::jsonb), '{family}', to_jsonb($3::text), true),
             source_verification_json = COALESCE(source_verification_json, '{}'::jsonb)
               || jsonb_build_object('family_verdict_correction', $4::jsonb)
         WHERE strategy_id = $1 AND strategy_family = $2 AND variant_id = ANY($5::text[])`,
        [target.strategy_id, target.old_family, NEW_FAMILY, JSON.stringify(correction), target.variants]
      );
      if (variantResult.rowCount !== target.variants.length) {
        throw new Error(`Variant correction precondition failed: ${target.strategy_id}.`);
      }
      summary.variants += variantResult.rowCount;

      const lessonResult = await client.query(
        `UPDATE lesson
         SET alpha_signature_json = jsonb_set(COALESCE(alpha_signature_json, '{}'::jsonb), '{family}', to_jsonb($2::text), true),
             evidence_json = COALESCE(evidence_json, '{}'::jsonb)
               || jsonb_build_object(
                    'learning_profile', COALESCE(evidence_json->'learning_profile', '{}'::jsonb)
                      || jsonb_build_object('family', $2::text, 'family_reclassified_at', now(), 'family_correction_audit', $3::text)
                  )
         WHERE COALESCE(strategy_id, (SELECT sv.strategy_id FROM strategy_variant sv WHERE sv.variant_id = lesson.variant_id)) = $1
         RETURNING lesson_id, strategy_id, variant_id, text, tags_json, alpha_signature_json,
                   similar_strategy_ids_json, duplicate_alpha_verdict, confidence, evidence_json`,
        [target.strategy_id, NEW_FAMILY, AUDIT_ID]
      );
      summary.lessons += lessonResult.rowCount;
      const projectionResult = await markLessonProjectionsPending(
        client,
        lessonResult.rows.map((lesson) => ({
          ...lesson,
          derived_evidence: { learning_profile: lesson.evidence_json?.learning_profile || {} }
        }))
      );
      summary.lesson_projections_pending += projectionResult.updated;

      const event = await client.query(
        `INSERT INTO workflow_event(event_id, strategy_id, variant_id, state, status, payload_json)
         VALUES($1, $2, $3, 'operator.strategy_family_correction', 'completed', $4::jsonb)
         ON CONFLICT(event_id) DO NOTHING`,
        [
          `event_${sha256(`${runId}|${target.strategy_id}`).slice(0, 24)}`,
          target.strategy_id,
          target.variants[0],
          JSON.stringify(correction)
        ]
      );
      summary.events += event.rowCount;
    }
    summary.alpha_cores = await materializeAlphaCores(client, TARGETS.map((row) => row.strategy_id));
    await client.query("COMMIT");
    return summary;
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    await client.end();
  }
}

async function materializeAlphaCores(client, strategyIds) {
  const rows = (await client.query(
    `SELECT 'strategy'::text AS record_kind, s.strategy_id, NULL::text AS variant_id,
            s.strategy_family, s.logic_summary, s.rule_summary, s.backbone_name,
            s.backbone_rules_json, s.alpha_signature_json
     FROM strategy s WHERE s.strategy_id = ANY($1::text[])
     UNION ALL
     SELECT 'strategy_variant'::text, sv.strategy_id, sv.variant_id,
            sv.strategy_family, s.logic_summary,
            COALESCE(NULLIF(sv.alpha_signature_json->>'entry_rule', ''), s.rule_summary),
            COALESCE(NULLIF(sv.alpha_signature_json->>'backbone', ''), s.backbone_name),
            COALESCE(NULLIF(sv.alpha_signature_json->'rules', '{}'::jsonb), s.backbone_rules_json),
            sv.alpha_signature_json
     FROM strategy_variant sv JOIN strategy s ON s.strategy_id = sv.strategy_id
     WHERE sv.strategy_id = ANY($1::text[])
     ORDER BY strategy_id, record_kind, variant_id NULLS FIRST`,
    [strategyIds]
  )).rows;
  for (const row of rows) {
    const core = materializedAlphaCore(row.alpha_signature_json, {
      strategy_family: row.strategy_family,
      backbone_name: row.backbone_name,
      rule_summary: row.rule_summary,
      logic_summary: row.logic_summary,
      backbone_rules_json: row.backbone_rules_json
    });
    if (row.record_kind === "strategy") {
      await client.query(
        `UPDATE strategy SET alpha_core_policy_version=$2, alpha_core_hash=$3, alpha_core_components_json=$4::jsonb WHERE strategy_id=$1`,
        [row.strategy_id, core.policy_version, core.core_hash, JSON.stringify(core.core_components)]
      );
    } else {
      await client.query(
        `UPDATE strategy_variant SET alpha_core_policy_version=$2, alpha_core_hash=$3, alpha_core_components_json=$4::jsonb WHERE variant_id=$1`,
        [row.variant_id, core.policy_version, core.core_hash, JSON.stringify(core.core_components)]
      );
    }
  }
  return rows.length;
}

function applyLocalMetadataCorrection(rows) {
  let updated = 0;
  for (const row of rows) {
    const path = safeMetadataPath(row.metadata_path);
    const metadata = JSON.parse(readFileSync(path, "utf8"));
    const target = TARGETS.find((item) => item.strategy_id === row.strategy_id);
    if (!target || !target.variants.includes(row.variant_id)) continue;
    const correctedAt = new Date().toISOString();
    const correction = familyCorrectionPayload(target.old_family, correctedAt, "local_metadata");
    metadata.strategy_family = NEW_FAMILY;
    metadata.alpha_signature = { ...(metadata.alpha_signature || {}), family: NEW_FAMILY };
    metadata.family_verdict_correction = correction;
    if (metadata.source_verification && typeof metadata.source_verification === "object") {
      metadata.source_verification.family_verdict_correction = correction;
    }
    writeJson(path, metadata);
    updated++;
  }
  return { updated };
}

async function verifyCorrection() {
  const state = await loadCorrectionState();
  const problems = [];
  for (const row of state.strategies) {
    if (row.strategy_family !== NEW_FAMILY) problems.push(`${row.strategy_id}:strategy_family`);
    if (row.alpha_signature_json?.family !== NEW_FAMILY) problems.push(`${row.strategy_id}:strategy_alpha_signature`);
    if (row.alpha_core_components_json?.family !== NEW_FAMILY) problems.push(`${row.strategy_id}:strategy_alpha_core`);
  }
  for (const row of state.variants) {
    if (row.strategy_family !== NEW_FAMILY) problems.push(`${row.variant_id}:variant_family`);
    if (row.alpha_signature_json?.family !== NEW_FAMILY) problems.push(`${row.variant_id}:variant_alpha_signature`);
    if (row.alpha_core_components_json?.family !== NEW_FAMILY) problems.push(`${row.variant_id}:variant_alpha_core`);
    if (row.source_verification_json?.family_verdict_correction?.status !== "superseded") {
      problems.push(`${row.variant_id}:verification_correction`);
    }
  }
  for (const row of state.local_metadata) {
    const metadata = JSON.parse(readFileSync(safeMetadataPath(row.metadata_path), "utf8"));
    if (metadata.strategy_family !== NEW_FAMILY || metadata.alpha_signature?.family !== NEW_FAMILY) {
      problems.push(`${row.variant_id}:local_metadata_family`);
    }
  }
  return {
    ok: problems.length === 0,
    strategies: state.strategies.length,
    variants: state.variants.length,
    lessons: state.lessons.length,
    problems
  };
}

async function rollbackCorrection(reportPath) {
  const report = JSON.parse(readFileSync(reportPath, "utf8"));
  if (!report.applied || !report.rollback_before) throw new Error("Correction report has no applied rollback state.");
  const before = report.rollback_before;
  const client = new pg.Client(postgresClientConfig());
  await client.connect();
  try {
    await client.query("BEGIN");
    for (const row of before.strategies) {
      await client.query(
        `UPDATE strategy SET strategy_family=$2, alpha_signature_json=$3::jsonb,
          alpha_core_policy_version=$4, alpha_core_hash=$5, alpha_core_components_json=$6::jsonb, updated_at=now()
         WHERE strategy_id=$1`,
        [row.strategy_id, row.strategy_family, JSON.stringify(row.alpha_signature_json || {}), row.alpha_core_policy_version, row.alpha_core_hash, JSON.stringify(row.alpha_core_components_json || {})]
      );
    }
    for (const row of before.variants) {
      await client.query(
        `UPDATE strategy_variant SET strategy_family=$2, source_verification_json=$3::jsonb,
          alpha_signature_json=$4::jsonb, alpha_core_policy_version=$5, alpha_core_hash=$6, alpha_core_components_json=$7::jsonb
         WHERE variant_id=$1`,
        [row.variant_id, row.strategy_family, JSON.stringify(row.source_verification_json || {}), JSON.stringify(row.alpha_signature_json || {}), row.alpha_core_policy_version, row.alpha_core_hash, JSON.stringify(row.alpha_core_components_json || {})]
      );
    }
    const restoredLessons = [];
    for (const row of before.lessons) {
      const restored = await client.query(
        `UPDATE lesson SET alpha_signature_json=$2::jsonb, evidence_json=$3::jsonb WHERE lesson_id=$1
         RETURNING lesson_id, strategy_id, variant_id, text, tags_json, alpha_signature_json,
                   similar_strategy_ids_json, duplicate_alpha_verdict, confidence, evidence_json`,
        [row.lesson_id, JSON.stringify(row.alpha_signature_json || {}), JSON.stringify(row.evidence_json || {})]
      );
      restoredLessons.push(...restored.rows.map((lesson) => ({
        ...lesson,
        derived_evidence: { learning_profile: lesson.evidence_json?.learning_profile || {} }
      })));
    }
    await markLessonProjectionsPending(client, restoredLessons);
    await client.query(
      `INSERT INTO workflow_event(event_id, state, status, payload_json)
       VALUES($1, 'operator.strategy_family_correction.rollback', 'completed', $2::jsonb)
       ON CONFLICT(event_id) DO NOTHING`,
      [`event_${sha256(`rollback|${report.run_id}`).slice(0, 24)}`, JSON.stringify({ source_run_id: report.run_id, audit_id: AUDIT_ID })]
    );
    await client.query("COMMIT");
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    await client.end();
  }
  for (const row of before.local_metadata) {
    writeFileSync(safeMetadataPath(row.metadata_path), row.content, "utf8");
  }
  const rollbackReport = {
    ok: true,
    rolled_back: true,
    source_report: reportPath,
    source_run_id: report.run_id,
    rolled_back_at: new Date().toISOString(),
    strategies: before.strategies.length,
    variants: before.variants.length,
    lessons: before.lessons.length,
    local_metadata: before.local_metadata.length
  };
  const outputPath = join(reportRoot, `rollback_${report.run_id}_${utcStamp()}.json`);
  writeJson(outputPath, rollbackReport);
  return { ...rollbackReport, report_path: outputPath };
}

function loadLocalMetadata() {
  const rows = [];
  for (const target of TARGETS) {
    for (const variantId of target.variants) {
      const metadataPath = safeMetadataPath(join(localWorkRoot, "strategies", target.strategy_id, variantId, "metadata.json"));
      if (!existsSync(metadataPath)) continue;
      rows.push({
        strategy_id: target.strategy_id,
        variant_id: variantId,
        metadata_path: metadataPath,
        content: readFileSync(metadataPath, "utf8")
      });
    }
  }
  return rows;
}

function safeMetadataPath(path) {
  const root = resolve(localWorkRoot, "strategies");
  const resolved = resolve(path);
  const rel = relative(root, resolved);
  if (!rel || rel.startsWith("..") || rel.includes(":")) throw new Error(`Unsafe metadata path: ${resolved}`);
  return resolved;
}

function familyCorrectionPayload(oldFamily, correctedAt, runId) {
  return {
    status: "superseded",
    audit_id: AUDIT_ID,
    run_id: runId,
    old_strategy_family: oldFamily,
    strategy_family: NEW_FAMILY,
    reason: "Canonical precedence: a fresh outward breach of a pre-entry structural boundary is breakout; momentum, trend, and volatility conditions are confirmation or filters.",
    corrected_at: correctedAt,
    source_and_historical_review_preserved: true
  };
}

function postgresClientConfig() {
  const dsn = String(process.env.POSTGRES_DSN || "");
  if (!dsn) throw new Error("POSTGRES_DSN is required.");
  if (/^postgres(?:ql)?:\/\//i.test(dsn)) {
    return { connectionString: dsn, ssl: sslConfig(dsn), connectionTimeoutMillis: 10000 };
  }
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
  return /sslmode=(require|verify-ca|verify-full)/i.test(dsn) || /ssl=true/i.test(dsn)
    ? { rejectUnauthorized: false }
    : undefined;
}

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const index = trimmed.indexOf("=");
    if (index < 0) continue;
    const key = trimmed.slice(0, index).trim();
    if (!key || process.env[key] !== undefined) continue;
    let value = trimmed.slice(index + 1).trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) value = value.slice(1, -1);
    process.env[key] = value;
  }
}

function writeJson(path, value) {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

function sha256(value) {
  return createHash("sha256").update(String(value)).digest("hex");
}

function utcStamp() {
  return new Date().toISOString().replace(/[-:]/g, "").replace(/\.\d{3}Z$/, "Z");
}

function sanitizeError(error) {
  return String(error?.message || error || "Unknown error").replace(/\s+/g, " ").trim().slice(0, 4000);
}
