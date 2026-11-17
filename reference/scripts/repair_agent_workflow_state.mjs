import { createHash } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import pg from "pg";
import { desiredLifecycleStatus } from "../services/autonomous_loop/workflow_policy.mjs";

const workspaceRoot = resolve(process.cwd());
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));
const apply = process.argv.includes("--apply");
const client = new pg.Client(postgresClientConfig());

await client.connect();
try {
  const requeueResult = await client.query(`
    SELECT
      sc.condition_id,
      sc.strategy_id,
      sc.variant_id,
      sc.asset,
      sc.timeframe,
      s.current_status
    FROM strategy_condition sc
    JOIN strategy s ON s.strategy_id = sc.strategy_id
    WHERE sc.status = 'stored_for_review'
      AND sc.strategy_id LIKE 'STRAT-%'
      AND COALESCE(sc.final_reoptimization_search_plan_json, '{}'::jsonb) = '{}'::jsonb
      AND EXISTS (
        SELECT 1
        FROM workflow_event we
        WHERE we.strategy_id = sc.strategy_id
          AND we.variant_id = sc.variant_id
          AND we.state = 'autonomous_loop.final_reoptimization'
          AND we.status = 'completed'
      )
    ORDER BY sc.updated_at, sc.condition_id
  `);
  const statusResult = await client.query(`
    SELECT
      s.strategy_id,
      s.current_status,
      COALESCE(array_agg(sc.status ORDER BY sc.created_at, sc.condition_id)
        FILTER (WHERE sc.condition_id IS NOT NULL), ARRAY[]::text[]) AS condition_statuses
    FROM strategy s
    LEFT JOIN strategy_condition sc ON sc.strategy_id = s.strategy_id
    GROUP BY s.strategy_id, s.current_status
    ORDER BY s.strategy_id
  `);

  const lifecycleRepairs = statusResult.rows
    .map((row) => ({
      strategy_id: row.strategy_id,
      old_status: row.current_status,
      new_status: desiredLifecycleStatus(row.current_status, row.condition_statuses || []),
      condition_statuses: row.condition_statuses || []
    }))
    .filter((row) => row.old_status !== row.new_status);

  const report = {
    apply,
    generated_at: new Date().toISOString(),
    final_reoptimization_requeue_count: requeueResult.rowCount,
    final_reoptimization_requeues: requeueResult.rows,
    lifecycle_repair_count_before_requeue: lifecycleRepairs.length,
    lifecycle_repairs_before_requeue: lifecycleRepairs
  };

  if (!apply) {
    console.log(JSON.stringify(report, null, 2));
    process.exit(0);
  }

  await client.query("BEGIN");
  try {
    for (const row of requeueResult.rows) {
      await client.query(
        `
          UPDATE strategy_condition
          SET
            status = 'forward_passed',
            final_parameters_json = '{}'::jsonb,
            final_reoptimization_metrics_json = '{}'::jsonb,
            final_reoptimization_search_plan_json = '{}'::jsonb,
            final_reoptimization_trait_curves_json = '{}'::jsonb,
            final_mq5_cos_uri = NULL,
            final_mq5_sha256 = NULL,
            final_file_name = NULL,
            updated_at = now()
          WHERE condition_id = $1
        `,
        [row.condition_id]
      );
      await insertWorkflowEvent(client, {
        strategyId: row.strategy_id,
        variantId: row.variant_id,
        state: "maintenance.final_reoptimization_requeued",
        payload: {
          condition_id: row.condition_id,
          asset: row.asset,
          timeframe: row.timeframe,
          reason: "Requeued because the previous final stage performed validation without a bounded full-window parameter search.",
          previous_review_artifacts_superseded: true
        }
      });
    }

    const repairedStatuses = await reconcileAllLifecycles(client);
    await client.query("COMMIT");
    report.lifecycle_repair_count_after_requeue = repairedStatuses.length;
    report.lifecycle_repairs_after_requeue = repairedStatuses;
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  }

  resetMaintenanceSchedules();
  console.log(JSON.stringify(report, null, 2));
} finally {
  await client.end();
}

async function reconcileAllLifecycles(db) {
  const result = await db.query(`
    SELECT
      s.strategy_id,
      s.current_status,
      COALESCE(array_agg(sc.status ORDER BY sc.created_at, sc.condition_id)
        FILTER (WHERE sc.condition_id IS NOT NULL), ARRAY[]::text[]) AS condition_statuses
    FROM strategy s
    LEFT JOIN strategy_condition sc ON sc.strategy_id = s.strategy_id
    GROUP BY s.strategy_id, s.current_status
    ORDER BY s.strategy_id
  `);
  const repaired = [];
  for (const row of result.rows) {
    const next = desiredLifecycleStatus(row.current_status, row.condition_statuses || []);
    if (next === row.current_status) continue;
    const reason = `Lifecycle reconciled from condition stages: ${(row.condition_statuses || []).join(", ") || "none"}.`;
    const statusEventId = id("status", row.strategy_id, row.current_status, next, Date.now());
    await db.query("UPDATE strategy SET current_status = $2, updated_at = now() WHERE strategy_id = $1", [row.strategy_id, next]);
    await db.query(
      `
        INSERT INTO strategy_status_history (status_event_id, strategy_id, old_status, new_status, reason)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (status_event_id) DO NOTHING
      `,
      [statusEventId, row.strategy_id, row.current_status, next, reason]
    );
    await insertWorkflowEvent(db, {
      strategyId: row.strategy_id,
      variantId: null,
      state: "maintenance.lifecycle_reconciled",
      payload: {
        old_status: row.current_status,
        new_status: next,
        condition_statuses: row.condition_statuses || [],
        reason
      }
    });
    repaired.push({
      strategy_id: row.strategy_id,
      old_status: row.current_status,
      new_status: next,
      condition_statuses: row.condition_statuses || []
    });
  }
  return repaired;
}

async function insertWorkflowEvent(db, { strategyId, variantId, state, payload }) {
  const eventId = id("event", state, strategyId, variantId || "", Date.now(), Math.random());
  await db.query(
    `
      INSERT INTO workflow_event (event_id, strategy_id, variant_id, state, status, payload_json)
      VALUES ($1, $2, $3, $4, 'completed', $5::jsonb)
      ON CONFLICT (event_id) DO NOTHING
    `,
    [eventId, strategyId, variantId, state, JSON.stringify(payload || {})]
  );
}

function resetMaintenanceSchedules() {
  const statePath = join(localWorkRoot, "control", "autonomous_loop_state.json");
  if (!existsSync(statePath)) return;
  const state = JSON.parse(readFileSync(statePath, "utf8"));
  state.last_portfolio_refresh_cycle = 0;
  state.last_portfolio_refresh_at = null;
  if (state.knowledge_refresh && typeof state.knowledge_refresh === "object") {
    state.knowledge_refresh.last_cycle_number = 0;
  }
  writeFileSync(statePath, `${JSON.stringify(state, null, 2)}\n`, "utf8");
}

function id(prefix, ...parts) {
  const digest = createHash("sha256").update(parts.join("\u0000")).digest("hex").slice(0, 24);
  return `${prefix}_${digest}`;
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
    if ((value.startsWith("\"") && value.endsWith("\"")) || (value.startsWith("'") && value.endsWith("'"))) {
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
