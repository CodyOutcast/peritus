import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import pg from "pg";

const workspaceRoot = resolve(process.cwd());
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
const queueDir = join(localWorkRoot, "agent_queue");
const apply = process.argv.includes("--apply");
const strategyFilter = process.argv.find((arg) => arg.startsWith("--strategy-id="))?.slice("--strategy-id=".length) || null;
const conditionFilter = process.argv.find((arg) => arg.startsWith("--condition-id="))?.slice("--condition-id=".length) || null;
const policy = process.argv.find((arg) => arg.startsWith("--policy="))?.slice("--policy=".length) || "source_verification_policy_upgrade";
const cleanTemplatePolicy = policy === "clean_template_source_convention";
const policyReason = cleanTemplatePolicy
  ? "Rewrite and rerun under the compact template convention: concise identity header, minimal comments, direct indicator handles, and direct Copy* calls."
  : "Re-run under zero-warning compile, deterministic MQL5 API validation, documentation-backed DeepSeek semantic review, and full research stages.";
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));
const maxRefinementVariantsPerStrategy = intEnv("TIRO_AUTONOMOUS_MAX_REFINEMENT_VARIANTS_PER_STRATEGY", 3);
const maxSourceReverificationVariantsPerStrategy = intEnv(
  "TIRO_AUTONOMOUS_MAX_SOURCE_REVERIFICATION_VARIANTS_PER_STRATEGY",
  maxRefinementVariantsPerStrategy + 2
);

const client = new pg.Client(postgresClientConfig(process.env.POSTGRES_DSN || ""));
await client.connect();
try {
  const result = await client.query(`
    SELECT
      s.strategy_id,
      s.name AS strategy_name,
      s.current_status,
      s.current_variant_id,
      sc.condition_id,
      sc.status AS condition_status,
      sc.asset,
      sc.timeframe,
      array_agg(sv.variant_id ORDER BY sv.created_at, sv.variant_id) AS variant_ids
    FROM strategy s
    JOIN strategy_condition sc
      ON sc.strategy_id = s.strategy_id
    LEFT JOIN strategy_variant sv ON sv.strategy_id = s.strategy_id
    WHERE (
      ($1::text IS NULL AND s.current_status = 'under_review' AND sc.status = 'stored_for_review')
      OR (
        $1::text IS NOT NULL
        AND s.strategy_id = $1
        AND s.current_status NOT IN ('active', 'rejected', 'standby')
        AND ($2::text IS NULL OR sc.condition_id = $2)
      )
    )
    GROUP BY s.strategy_id, s.name, s.current_status, s.current_variant_id, sc.condition_id, sc.status, sc.asset, sc.timeframe
    ORDER BY
      CASE WHEN s.name ILIKE '%BollingerSqueezeBreakout%' THEN 0 ELSE 1 END,
      s.updated_at DESC,
      s.strategy_id
  `, [strategyFilter, conditionFilter]);
  mkdirSync(queueDir, { recursive: true });
  const existing = existingSourceReverificationActions();
  const queued = [];
  const skipped = [];

  for (const row of result.rows) {
    const key = `${row.strategy_id}|${row.condition_id}`;
    if (existing.has(key)) {
      skipped.push({ strategy_id: row.strategy_id, condition_id: row.condition_id, reason: "already_queued" });
      continue;
    }
    const nextVariantId = allocateNextVariantId(row.strategy_id, row.variant_ids || []);
    const capSummary = sourceReverificationCapSummary(row.strategy_id, row.condition_id, nextVariantId);
    if (capSummary.cap_reached) {
      skipped.push({
        strategy_id: row.strategy_id,
        condition_id: row.condition_id,
        reason: "source_reverification_variant_cap_reached",
        next_variant_id: nextVariantId,
        variant_number: capSummary.variant_number,
        generation_count: capSummary.generation_count,
        max_source_reverification_variants_per_strategy: capSummary.cap
      });
      continue;
    }
    if (apply) await demoteForSourceReverification(client, row, policyReason, policy);
    const id = safeId(`source_reverification_${Date.now()}_${row.strategy_id}_${row.condition_id}`);
    const now = new Date().toISOString();
    const record = {
      id,
      intent: "source_reverification",
      kind: "source_reverification",
      status: "queued",
      priority: strategyFilter ? "urgent" : "high",
      title: `${cleanTemplatePolicy ? "Clean-template MQL5 rewrite" : "Mandatory MQL5 source reverification"} for ${row.strategy_name || row.strategy_id}`,
      strategy_id: row.strategy_id,
      variant_id: row.current_variant_id,
      condition_id: row.condition_id,
      source: policy,
      requested_at: now,
      created_at: now,
      updated_at: now,
      payload: {
        strategy_id: row.strategy_id,
        strategy_name: row.strategy_name,
        variant_id: row.current_variant_id,
        next_variant_id: nextVariantId,
        condition_id: row.condition_id,
        condition_status: row.condition_status,
        lifecycle_status: "candidate",
        previous_lifecycle_status: row.current_status,
        asset: row.asset,
        timeframe: row.timeframe,
        reason: policyReason
      }
    };
    queued.push(record);
    if (apply) {
      writeFileSync(join(queueDir, `${id}.json`), `${JSON.stringify(record, null, 2)}\n`, "utf8");
      writeFileSync(join(queueDir, "queue_history.jsonl"), `${JSON.stringify({
        event_id: `agent_queue_${id}`,
        action_id: id,
        kind: record.kind,
        intent: record.intent,
        status: record.status,
        strategy_id: record.strategy_id,
        variant_id: record.variant_id,
        condition_id: record.condition_id,
        created_at: now
      })}\n`, { encoding: "utf8", flag: "a" });
    }
  }

  console.log(JSON.stringify({
    apply,
    generated_at: new Date().toISOString(),
    under_review_count: result.rowCount,
    strategy_filter: strategyFilter,
    condition_filter: conditionFilter,
    policy,
    max_source_reverification_variants_per_strategy: maxSourceReverificationVariantsPerStrategy,
    queued_count: queued.length,
    skipped_count: skipped.length,
    queued: queued.map((record) => ({
      action_id: record.id,
      strategy_id: record.strategy_id,
      variant_id: record.variant_id,
      next_variant_id: record.payload.next_variant_id,
      condition_id: record.condition_id,
      condition_status: record.payload.condition_status,
      asset: record.payload.asset,
      timeframe: record.payload.timeframe
    })),
    skipped
  }, null, 2));
} finally {
  await client.end();
}

function existingSourceReverificationActions() {
  const keys = new Set();
  if (!existsSync(queueDir)) return keys;
  for (const entry of readdirSync(queueDir, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith(".json")) continue;
    try {
      const record = JSON.parse(readFileSync(join(queueDir, entry.name), "utf8"));
      if (record.intent !== "source_reverification") continue;
      if (!["queued", "new", "in_progress", "running"].includes(String(record.status || "").toLowerCase())) continue;
      keys.add(`${record.strategy_id || record.payload?.strategy_id}|${record.condition_id || record.payload?.condition_id}`);
    } catch {
      // Ignore malformed unrelated queue entries; the agent's queue recovery reports them separately.
    }
  }
  return keys;
}

function allocateNextVariantId(strategyId, variantIds) {
  let max = 0;
  for (const variantId of variantIds) {
    const match = String(variantId || "").match(/(?:^|[-_])V(\d+)$/i);
    if (match) max = Math.max(max, Number(match[1]));
  }
  return `${strategyId}-V${max + 1}`;
}

function variantNumber(variantId) {
  const match = String(variantId || "").match(/(?:^|[-_])V(\d+)$/i) || String(variantId || "").match(/V(\d+)$/i);
  return match ? Number(match[1]) : null;
}

function sourceReverificationCapSummary(strategyId, conditionId, variantId) {
  const cap = Number(maxSourceReverificationVariantsPerStrategy);
  const variant_number = variantNumber(variantId);
  const generations = new Set([String(variantId || "")].filter(Boolean));
  if (existsSync(queueDir)) {
    for (const entry of readdirSync(queueDir, { withFileTypes: true })) {
      if (!entry.isFile() || !entry.name.endsWith(".json")) continue;
      try {
        const action = JSON.parse(readFileSync(join(queueDir, entry.name), "utf8"));
        if (action.intent !== "source_reverification") continue;
        if (String(action.strategy_id || action.payload?.strategy_id || "") !== String(strategyId || "")) continue;
        if (String(action.condition_id || action.payload?.condition_id || "") !== String(conditionId || "")) continue;
        const nextVariant = String(action.payload?.next_variant_id || "").trim();
        if (nextVariant) generations.add(nextVariant);
      } catch {
        // Ignore malformed unrelated queue entries; queue recovery reports them separately.
      }
    }
  }
  const generation_count = generations.size;
  const cap_reached = Number.isFinite(cap)
    && cap > 0
    && generation_count > cap;
  return {
    cap: Number.isFinite(cap) && cap > 0 ? cap : null,
    variant_number,
    generation_count,
    cap_reached
  };
}

async function demoteForSourceReverification(client, row, reason, policyName) {
  const eventSuffix = safeId(`${row.strategy_id}_${row.condition_id}_${Date.now()}`);
  await client.query("BEGIN");
  try {
    await client.query(`
      UPDATE strategy_condition
      SET
        status = 'broad_candidate',
        optimized_parameters_json = '{}'::jsonb,
        final_parameters_json = '{}'::jsonb,
        parameter_search_plan_json = '{}'::jsonb,
        parameter_trait_curves_json = '{}'::jsonb,
        in_sample_metrics_json = '{}'::jsonb,
        in_sample_profit_factor = NULL,
        in_sample_trade_count = NULL,
        in_sample_robust_factor = NULL,
        in_sample_traits_json = '{}'::jsonb,
        forward_metrics_json = '{}'::jsonb,
        forward_profit_factor = NULL,
        forward_trade_count = NULL,
        forward_robust_factor = NULL,
        forward_traits_json = '{}'::jsonb,
        final_reoptimization_metrics_json = '{}'::jsonb,
        final_reoptimization_search_plan_json = '{}'::jsonb,
        final_reoptimization_trait_curves_json = '{}'::jsonb,
        final_mq5_cos_uri = NULL,
        final_mq5_sha256 = NULL,
        final_file_name = NULL,
        updated_at = now()
      WHERE condition_id = $1
    `, [row.condition_id]);
    await client.query(`
      UPDATE strategy
      SET current_status = 'candidate', updated_at = now()
      WHERE strategy_id = $1
    `, [row.strategy_id]);
    if (row.current_status !== "candidate") {
      await client.query(`
        INSERT INTO strategy_status_history
          (status_event_id, strategy_id, old_status, new_status, reason)
        VALUES ($1, $2, $3, 'candidate', $4)
        ON CONFLICT (status_event_id) DO NOTHING
      `, [
        `status_source_reverification_${eventSuffix}`,
        row.strategy_id,
        row.current_status,
        reason
      ]);
    }
    await client.query(`
      INSERT INTO workflow_event
        (event_id, strategy_id, variant_id, state, status, payload_json)
      VALUES ($1, $2, $3, $4, 'completed', $5::jsonb)
      ON CONFLICT (event_id) DO NOTHING
    `, [
      `event_source_reverification_${eventSuffix}`,
      row.strategy_id,
      row.current_variant_id,
      `${policyName}.requeue`,
      JSON.stringify({
        condition_id: row.condition_id,
        previous_strategy_status: row.current_status,
        previous_condition_status: row.condition_status,
        new_strategy_status: "candidate",
        new_condition_status: "broad_candidate",
        reason
      })
    ]);
    await client.query("COMMIT");
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  }
}

function safeId(value) {
  return String(value || "item").replace(/[^A-Za-z0-9_.-]/g, "_");
}

function intEnv(name, fallback) {
  const value = Number(process.env[name]);
  return Number.isFinite(value) ? Math.trunc(value) : fallback;
}

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const match = line.trim().match(/^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/);
    if (!match || process.env[match[1]] !== undefined) continue;
    let value = match[2].trim();
    if ((value.startsWith("\"") && value.endsWith("\"")) || (value.startsWith("'") && value.endsWith("'"))) value = value.slice(1, -1);
    process.env[match[1]] = value;
  }
}

function postgresClientConfig(dsn) {
  const body = String(dsn || "").trim()
    .replace(/^pgsql:\/\//i, "")
    .replace(/^pgsql:/i, "");
  if (/^postgres(?:ql)?:\/\//i.test(String(dsn || "").trim())) return { connectionString: String(dsn).trim() };
  const values = Object.fromEntries(body.split(";").map((part) => part.trim()).filter(Boolean).map((part) => {
    const index = part.indexOf("=");
    return [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
  }));
  return {
    host: values.host,
    port: values.port ? Number(values.port) : undefined,
    database: values.dbname || values.database,
    user: values.user || values.username,
    password: values.password,
    ssl: /^(require|verify-ca|verify-full|true)$/i.test(values.sslmode || values.ssl || "") ? { rejectUnauthorized: false } : undefined
  };
}
