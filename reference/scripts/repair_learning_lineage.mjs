import { createHash } from "node:crypto";
import { existsSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { Client as McpClient } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import pg from "pg";
import {
  duplicateCheckWithLearningLineage,
  inheritedLearningDuplicateCheck,
  isEmpiricalLearningOutcome,
  learningLineageFromDuplicateCheck,
  normalizeLearningOutcome
} from "../services/autonomous_loop/learning_lineage.mjs";

const workspaceRoot = resolve(process.env.TIRO_WORKSPACE_ROOT || process.cwd());
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
const apply = process.argv.includes("--apply");
const db = new pg.Client(postgresClientConfig());

const summary = {
  ok: true,
  applied: apply,
  variants_scanned: 0,
  lineage_roots: 0,
  lineage_descendants: 0,
  variant_updates_planned: 0,
  variant_updates_applied: 0,
  local_metadata_updates: 0,
  existing_lessons_scanned: 0,
  existing_lessons_enriched: 0,
  terminal_events_scanned: 0,
  missing_outcome_lessons_created: 0,
  lesson_writes_planned: 0,
  lesson_writes_applied: 0,
  sample_variant_updates: [],
  sample_lesson_writes: [],
  errors: []
};

try {
  await db.connect();
  const variants = await loadVariants();
  summary.variants_scanned = variants.length;
  const variantById = new Map(variants.map((row) => [row.variant_id, row]));
  const lineageByVariant = new Map();

  for (const row of variants) {
    const lineage = learningLineageFromDuplicateCheck(row.duplicate_alpha_check_json, {
      strategy_id: row.strategy_id,
      variant_id: row.variant_id
    });
    if (!lineage) continue;
    lineageByVariant.set(row.variant_id, lineage);
    if (lineage.origin_variant_id === row.variant_id) summary.lineage_roots += 1;
  }

  let changed = true;
  while (changed) {
    changed = false;
    for (const row of variants) {
      if (lineageByVariant.has(row.variant_id) || !row.parent_variant_id) continue;
      const parent = variantById.get(row.parent_variant_id);
      const parentLineage = lineageByVariant.get(row.parent_variant_id);
      if (!parent || parent.strategy_id !== row.strategy_id || !parentLineage) continue;
      const inherited = inheritedLearningDuplicateCheck({ learning_lineage: parentLineage }, {
        strategy_id: row.strategy_id,
        parent_variant_id: row.parent_variant_id
      });
      const lineage = learningLineageFromDuplicateCheck(inherited, {
        strategy_id: row.strategy_id,
        variant_id: row.variant_id
      });
      if (!lineage) continue;
      lineageByVariant.set(row.variant_id, lineage);
      changed = true;
    }
  }
  summary.lineage_descendants = [...lineageByVariant.entries()]
    .filter(([variantId, lineage]) => lineage.origin_variant_id !== variantId)
    .length;

  const variantUpdates = [];
  for (const row of variants) {
    const lineage = lineageByVariant.get(row.variant_id);
    if (!lineage) continue;
    const current = plainObject(row.duplicate_alpha_check_json);
    const expected = lineage.origin_variant_id === row.variant_id
      ? duplicateCheckWithLearningLineage(current, {
          strategy_id: row.strategy_id,
          variant_id: row.variant_id
        })
      : inheritedLearningDuplicateCheck({ learning_lineage: lineage }, {
          strategy_id: row.strategy_id,
          parent_variant_id: row.parent_variant_id
        });
    if (sameJson(current, expected)) continue;
    variantUpdates.push({ ...row, duplicate_alpha_check_json: expected });
  }
  summary.variant_updates_planned = variantUpdates.length;
  summary.sample_variant_updates = variantUpdates.slice(0, 8).map((row) => ({
    strategy_id: row.strategy_id,
    variant_id: row.variant_id,
    origin_variant_id: row.duplicate_alpha_check_json?.learning_lineage?.origin_variant_id || null,
    inherited: row.duplicate_alpha_check_json?.inherited === true
  }));

  const existingLessons = await loadEvaluatedLessons();
  summary.existing_lessons_scanned = existingLessons.length;
  const lessonPlans = [];
  const coveredLanes = new Set();
  for (const lesson of existingLessons) {
    const lineage = lineageByVariant.get(lesson.variant_id);
    if (!lineage) continue;
    const stage = lessonStage(lesson);
    if (!stage) continue;
    const conditionId = lessonConditionId(lesson);
    if (!conditionId) continue;
    const result = lessonResult(lesson);
    const outcome = buildOutcome(lineage, {
      strategy_id: lesson.strategy_id,
      variant_id: lesson.variant_id,
      condition_id: conditionId,
      stage,
      result,
      near_miss: jsonArray(lesson.tags_json).includes("near_miss"),
      reason: plainObject(lesson.evidence_json).reason || lesson.text
    });
    if (!outcome) continue;
    coveredLanes.add(laneKey(lesson.variant_id, conditionId));
    const evidence = {
      ...plainObject(lesson.evidence_json),
      condition_id: conditionId,
      stage,
      result,
      learning_lineage: lineage,
      learning_outcome: outcome
    };
    const tags = uniqueStrings([
      ...jsonArray(lesson.tags_json),
      "learning_delta_outcome",
      stage,
      result
    ]);
    const text = causalLessonText(lineage, outcome, lesson.text);
    if (sameJson(evidence, plainObject(lesson.evidence_json))
      && sameJson(tags, jsonArray(lesson.tags_json))
      && text === lesson.text) continue;
    lessonPlans.push(lessonWriteArgs(lesson, { text, tags, evidence }));
    summary.existing_lessons_enriched += 1;
  }

  const terminalEvents = await loadTerminalEvents();
  summary.terminal_events_scanned = terminalEvents.length;
  for (const event of terminalEvents) {
    if (!terminalEventRequiresLearningOutcome(event)) continue;
    const lineage = lineageByVariant.get(event.variant_id);
    if (!lineage || !event.condition_id) continue;
    const key = laneKey(event.variant_id, event.condition_id);
    if (coveredLanes.has(key)) continue;
    const row = variantById.get(event.variant_id);
    if (!row) continue;
    const payload = plainObject(event.payload_json);
    const outcome = buildOutcome(lineage, {
      strategy_id: event.strategy_id,
      variant_id: event.variant_id,
      condition_id: event.condition_id,
      stage: event.terminal_stage,
      result: event.result,
      near_miss: false,
      reason: payload.reason || `${event.result} at ${event.terminal_stage}`
    });
    if (!outcome) continue;
    const observedMetrics = plainObject(
      payload.metrics || payload.broad_metrics || payload.in_sample_metrics
    );
    const evidence = {
      condition_id: event.condition_id,
      stage: event.terminal_stage,
      result: event.result,
      reason: outcome.reason,
      observed_metrics: observedMetrics,
      learning_lineage: lineage,
      learning_outcome: outcome,
      backfill_source_event_id: event.event_id
    };
    const lessonId = `lesson_${shortHash(outcome.experiment_id, event.variant_id, event.condition_id, "outcome")}`;
    const baseText = `${row.strategy_name || row.strategy_id} ${event.result} at ${event.terminal_stage} for ${event.condition_id}. Reason: ${outcome.reason}`;
    lessonPlans.push({
      lesson_id: lessonId,
      strategy_id: event.strategy_id,
      variant_id: event.variant_id,
      text: causalLessonText(lineage, outcome, baseText),
      tags: ["autonomous_loop", "learning_delta_outcome", event.terminal_stage, event.result, "causal_backfill"],
      alpha_signature: plainObject(row.alpha_signature_json),
      similar_strategy_ids: [],
      duplicate_alpha_verdict: "",
      confidence: "observed_once",
      evidence
    });
    coveredLanes.add(key);
    summary.missing_outcome_lessons_created += 1;
  }
  summary.lesson_writes_planned = lessonPlans.length;
  summary.sample_lesson_writes = lessonPlans.slice(0, 10).map((lesson) => ({
    lesson_id: lesson.lesson_id,
    strategy_id: lesson.strategy_id,
    variant_id: lesson.variant_id,
    condition_id: lesson.evidence?.learning_outcome?.condition_id || null,
    terminal_stage: lesson.evidence?.learning_outcome?.terminal_stage || null,
    result: lesson.evidence?.learning_outcome?.result || null,
    existing_lesson: !lesson.tags.includes("causal_backfill")
  }));

  if (apply) {
    await applyVariantUpdates(variantUpdates);
    await applyLessonWrites(lessonPlans);
  }
} catch (error) {
  summary.ok = false;
  summary.errors.push(sanitizeError(error));
} finally {
  await db.end().catch(() => {});
}

console.log(JSON.stringify(summary, null, 2));
if (!summary.ok || summary.errors.length) process.exitCode = 1;

async function loadVariants() {
  const result = await db.query(`
    SELECT
      sv.strategy_id,
      sv.variant_id,
      sv.parent_variant_id,
      sv.strategy_name,
      sv.alpha_signature_json,
      sv.duplicate_alpha_check_json
    FROM strategy_variant sv
    ORDER BY sv.created_at, sv.variant_id
  `);
  return result.rows;
}

async function loadEvaluatedLessons() {
  const result = await db.query(`
    SELECT
      l.lesson_id,
      l.strategy_id,
      l.variant_id,
      l.text,
      l.tags_json,
      l.alpha_signature_json,
      l.similar_strategy_ids_json,
      l.duplicate_alpha_verdict,
      l.confidence,
      l.evidence_json
    FROM lesson l
    WHERE l.strategy_id IS NOT NULL
      AND l.variant_id IS NOT NULL
      AND (
        l.tags_json ? 'near_miss'
        OR l.tags_json ? 'broad_characterization'
        OR l.tags_json ? 'learning_delta_outcome'
      )
    ORDER BY l.created_at, l.lesson_id
  `);
  return result.rows;
}

async function loadTerminalEvents() {
  const result = await db.query(`
    SELECT DISTINCT ON (we.strategy_id, we.variant_id, we.payload_json->>'condition_id')
      we.event_id,
      we.state AS event_state,
      we.strategy_id,
      we.variant_id,
      we.payload_json->>'condition_id' AS condition_id,
      CASE we.state
        WHEN 'strategy.record_condition' THEN COALESCE(NULLIF(we.payload_json->>'evaluation_stage', ''), 'broad_characterization')
        WHEN 'strategy.update_condition' THEN COALESCE(NULLIF(we.payload_json->>'evaluation_stage', ''), 'condition_update')
        WHEN 'autonomous_loop.condition_optimization' THEN 'optimization'
        WHEN 'autonomous_loop.condition_forward_test' THEN 'forward_test'
        WHEN 'autonomous_loop.final_reoptimization' THEN 'final_reoptimization'
        WHEN 'autonomous_loop.test_standard_rebaseline' THEN 'test_standard_rebaseline'
      END AS terminal_stage,
      CASE
        WHEN we.state IN ('strategy.record_condition', 'strategy.update_condition') THEN COALESCE(we.payload_json->>'outcome', we.payload_json->>'condition_status', we.payload_json->>'new_status')
        ELSE we.payload_json->>'outcome'
      END AS result,
      we.payload_json,
      we.created_at
    FROM workflow_event we
    WHERE we.strategy_id IS NOT NULL
      AND we.variant_id IS NOT NULL
      AND we.status = 'completed'
      AND (
        (we.state = 'strategy.record_condition' AND we.payload_json->>'condition_status' = 'rejected')
        OR (
          we.state IN ('strategy.record_condition', 'strategy.update_condition')
          AND COALESCE(we.payload_json->>'learning_outcome_required', 'false') = 'true'
          AND we.payload_json->>'outcome' IN ('rejected', 'stored_for_review')
        )
        OR (we.state = 'autonomous_loop.condition_optimization' AND we.payload_json->>'outcome' = 'rejected')
        OR (we.state = 'autonomous_loop.condition_forward_test' AND we.payload_json->>'outcome' = 'rejected')
        OR (we.state = 'autonomous_loop.final_reoptimization' AND we.payload_json->>'outcome' IN ('rejected', 'stored_for_review'))
        OR (we.state = 'autonomous_loop.test_standard_rebaseline' AND we.payload_json->>'outcome' = 'rejected')
      )
    ORDER BY we.strategy_id, we.variant_id, we.payload_json->>'condition_id', we.created_at DESC, we.event_id DESC
  `);
  return result.rows;
}

function terminalEventRequiresLearningOutcome(event) {
  const payload = plainObject(event.payload_json);
  const empiricalLegacyStates = new Set([
    "strategy.record_condition",
    "autonomous_loop.condition_optimization",
    "autonomous_loop.condition_forward_test",
    "autonomous_loop.final_reoptimization",
    "autonomous_loop.test_standard_rebaseline"
  ]);
  const serverOwnedOutcome = payload.learning_outcome_required === true || payload.learning_outcome_required === "true";
  if (!serverOwnedOutcome && !empiricalLegacyStates.has(event.event_state)) return false;
  const metrics = plainObject(payload.metrics || payload.broad_metrics || payload.in_sample_metrics || plainObject(payload.evaluation).metrics);
  return isEmpiricalLearningOutcome({
    stage: event.terminal_stage,
    metrics,
    empirical: payload.empirical_evaluation
  });
}

async function applyVariantUpdates(updates) {
  if (!updates.length) return;
  await db.query("BEGIN");
  try {
    for (const row of updates) {
      await db.query(
        "UPDATE strategy_variant SET duplicate_alpha_check_json = $2::jsonb WHERE variant_id = $1",
        [row.variant_id, JSON.stringify(row.duplicate_alpha_check_json)]
      );
      summary.variant_updates_applied += 1;
      const metadataPath = join(localWorkRoot, "strategies", row.strategy_id, row.variant_id, "metadata.json");
      if (!existsSync(metadataPath)) continue;
      const metadata = JSON.parse(readFileSync(metadataPath, "utf8"));
      metadata.duplicate_alpha_check = row.duplicate_alpha_check_json;
      const tempPath = `${metadataPath}.learning-lineage.tmp`;
      writeFileSync(tempPath, `${JSON.stringify(metadata, null, 2)}\n`, "utf8");
      renameSync(tempPath, metadataPath);
      summary.local_metadata_updates += 1;
    }
    await db.query("COMMIT");
  } catch (error) {
    await db.query("ROLLBACK");
    throw error;
  }
}

async function applyLessonWrites(plans) {
  if (!plans.length) return;
  const client = new McpClient({ name: "tiro-learning-lineage-repair", version: "0.1.0" });
  const transport = new StdioClientTransport({
    command: process.execPath,
    args: [join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs")],
    env: {
      ...process.env,
      TIRO_DOTENV_PATH: join(workspaceRoot, ".env"),
      TIRO_WORKSPACE_ROOT: workspaceRoot,
      TIRO_LOCAL_WORK_ROOT: localWorkRoot
    }
  });
  await client.connect(transport);
  try {
    for (const args of plans) {
      try {
        const result = await client.callTool({ name: "memory.write_lesson", arguments: args }, undefined, { timeout: 180000 });
        const text = result.content.find((part) => part.type === "text")?.text || "";
        const payload = text ? JSON.parse(text) : null;
        if (!payload?.ok) throw new Error(text || "memory.write_lesson failed without output");
        summary.lesson_writes_applied += 1;
      } catch (error) {
        summary.errors.push(`${args.lesson_id}: ${sanitizeError(error)}`);
      }
    }
  } finally {
    await client.close();
  }
}

function lessonWriteArgs(lesson, patch) {
  return {
    lesson_id: lesson.lesson_id,
    strategy_id: lesson.strategy_id,
    variant_id: lesson.variant_id,
    text: patch.text,
    tags: patch.tags,
    alpha_signature: plainObject(lesson.alpha_signature_json),
    similar_strategy_ids: jsonArray(lesson.similar_strategy_ids_json),
    duplicate_alpha_verdict: lesson.duplicate_alpha_verdict || "",
    confidence: lesson.confidence || "observed_once",
    evidence: patch.evidence
  };
}

function lessonStage(lesson) {
  const evidence = plainObject(lesson.evidence_json);
  const existing = normalizeLearningOutcome(evidence.learning_outcome);
  if (existing?.terminal_stage) return existing.terminal_stage;
  if (evidence.stage) return String(evidence.stage).trim().toLowerCase();
  return ["final_reoptimization", "forward_test", "optimization", "broad_characterization"]
    .find((stage) => jsonArray(lesson.tags_json).includes(stage)) || "";
}

function lessonResult(lesson) {
  const evidence = plainObject(lesson.evidence_json);
  const existing = normalizeLearningOutcome(evidence.learning_outcome);
  if (existing?.result) return existing.result;
  if (evidence.result) return String(evidence.result).trim().toLowerCase();
  return jsonArray(lesson.tags_json).includes("stored_for_review") ? "stored_for_review" : "rejected";
}

function lessonConditionId(lesson) {
  const evidence = plainObject(lesson.evidence_json);
  const existing = normalizeLearningOutcome(evidence.learning_outcome);
  if (existing?.condition_id) return existing.condition_id;
  if (evidence.condition_id) return String(evidence.condition_id);
  const alpha = plainObject(lesson.alpha_signature_json);
  if (!alpha.asset || !alpha.timeframe) return "";
  return idFromParts("condition", [lesson.strategy_id, String(alpha.asset).toUpperCase(), String(alpha.timeframe).toUpperCase()]);
}

function buildOutcome(lineage, details) {
  return normalizeLearningOutcome({
    experiment_id: `learning_${shortHash(lineage.origin_strategy_id, lineage.origin_variant_id, lineage.parent_strategy_id)}`,
    tested_strategy_id: details.strategy_id,
    tested_variant_id: details.variant_id,
    condition_id: details.condition_id,
    terminal_stage: details.stage,
    result: details.result,
    near_miss: details.near_miss,
    reason: details.reason
  });
}

function causalLessonText(lineage, outcome, originalText) {
  if (String(originalText || "").includes("Learning experiment against ")) return originalText;
  const instruction = outcome.result === "stored_for_review"
    ? "Treat this as positive review-stage evidence, not production proof or universal transferability."
    : "Do not repeat this learning delta unchanged; a related attempt needs new evidence or another material lifecycle-core change.";
  return [
    `Learning experiment against ${lineage.parent_strategy_id}: changed ${lineage.changed_component}.`,
    `Parent evidence at ${lineage.evidence_stage}: ${lineage.observed_failure_or_uncertainty}.`,
    `Mechanism: ${lineage.mechanism_reason}. Expected effect: ${lineage.expected_effect}.`,
    `Observed result: ${outcome.result} at ${outcome.terminal_stage}.`,
    originalText,
    instruction
  ].filter(Boolean).join(" ");
}

function laneKey(variantId, conditionId) {
  return `${variantId}|${conditionId}`;
}

function shortHash(...parts) {
  return createHash("sha256").update(parts.join(":")).digest("hex").slice(0, 32);
}

function idFromParts(prefix, parts) {
  return `${prefix}_${createHash("sha256").update(parts.map((part) => String(part ?? "")).join("|")).digest("hex").slice(0, 24)}`;
}

function plainObject(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

function jsonArray(value) {
  return Array.isArray(value) ? value : [];
}

function uniqueStrings(values) {
  return [...new Set(values.map((value) => String(value || "").trim()).filter(Boolean))];
}

function sameJson(left, right) {
  return JSON.stringify(stableJson(left)) === JSON.stringify(stableJson(right));
}

function stableJson(value) {
  if (Array.isArray(value)) return value.map(stableJson);
  if (!value || typeof value !== "object") return value;
  return Object.fromEntries(
    Object.keys(value).sort().map((key) => [key, stableJson(value[key])])
  );
}

function sanitizeError(error) {
  return String(error instanceof Error ? error.message : error).replace(/\s+/g, " ").trim().slice(0, 2000);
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
    if ((quote === '"' || quote === "'") && value.endsWith(quote)) value = value.slice(1, -1);
    process.env[match[1]] = value;
  }
}

function postgresClientConfig() {
  const dsn = String(process.env.POSTGRES_DSN || "").trim();
  if (!dsn) throw new Error("POSTGRES_DSN is not configured.");
  if (/^postgres(?:ql)?:\/\//i.test(dsn)) {
    return {
      connectionString: dsn,
      ssl: /sslmode=(require|verify-ca|verify-full)|ssl=true/i.test(dsn) ? { rejectUnauthorized: false } : undefined,
      connectionTimeoutMillis: 10000
    };
  }
  const body = dsn.replace(/^pgsql:\/\//i, "").replace(/^pgsql:/i, "").replace(/^postgres(?:ql)?:/i, "");
  const values = Object.fromEntries(body.split(";").map((part) => part.trim()).filter(Boolean).map((part) => {
    const index = part.indexOf("=");
    return index < 0 ? null : [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
  }).filter(Boolean));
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
