import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import pg from "pg";
import { boundOptimizerParameters, coarseOptimizerValues } from "../services/autonomous_loop/optimizer_ranges.mjs";

const workspaceRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
const apply = process.argv.includes("--apply");
if (process.argv.slice(2).some((arg) => arg !== "--apply")) throw new Error("Only --apply is supported; the recovery targets are fixed.");
const strategyId = "STRAT-20260921114430-430467";
const recoveryId = "optimizer_budget_recovery_20261001";
const conditionIds = [
  "condition_6841724d967bb0004c29abcd",
  "condition_c75cf076f10a02d44e309a2d",
  "condition_80f1f36f76e0ef06d911bc9f"
];
const reason = "Operator-approved recovery after fixing fractional-hour incumbent-inclusive optimizer values and pre-launch pass budgeting; rerun normal optimization, forward and final gates.";
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));
if (apply) {
  const control = JSON.parse(readFileSync(join(localWorkRoot, "control", "agent_state.json"), "utf8"));
  const heartbeat = JSON.parse(readFileSync(join(localWorkRoot, "control", "autonomous_loop_heartbeat.json"), "utf8"));
  if (control.mode !== "paused" || heartbeat.phase !== "paused") throw new Error("Recovery requires the resident loop paused at a task boundary.");
}
const client = new pg.Client({ ...postgresConfig(process.env.POSTGRES_DSN || ""), connectionTimeoutMillis: 10000, statement_timeout: 30000 });
const report = { recovery_id: recoveryId, generated_at: new Date().toISOString(), applied: false, recovered: [], skipped: [], before: [] };
const reportPath = join(localWorkRoot, "investigations", "asset_diversity_20261001", `optimizer_recovery_${apply ? "apply" : "dry_run"}_${Date.now()}.json`);
await client.connect();
try {
  await client.query(apply ? "BEGIN" : "BEGIN TRANSACTION READ ONLY");
  const rows = (await client.query(`
    SELECT sc.*, s.current_status AS lifecycle_status, s.current_variant_id,
      sv.source_verified_sha256, sv.source_verification_json
    FROM strategy_condition sc
    JOIN strategy s USING (strategy_id)
    JOIN strategy_variant sv ON sv.variant_id = sc.variant_id
    WHERE sc.strategy_id = $1 AND sc.condition_id = ANY($2::text[])
    ORDER BY sc.condition_id
    ${apply ? "FOR UPDATE OF sc, s" : ""}
  `, [strategyId, conditionIds])).rows;
  if (rows.length !== conditionIds.length) throw new Error("All three approved recovery conditions must exist.");
  for (const row of rows) {
    const eventId = `${recoveryId}_${row.condition_id}`;
    if ((await client.query("SELECT 1 FROM workflow_event WHERE event_id = $1", [eventId])).rowCount) {
      report.skipped.push({ condition_id: row.condition_id, status: row.status, reason: "already_recovered" });
      continue;
    }
    const failure = row.parameter_search_plan_json?.failure_control;
    if (row.asset !== "US500" || !["M10", "M15", "M30"].includes(row.timeframe)
      || row.status !== "rejected" || !["rejected", "candidate"].includes(row.lifecycle_status)
      || row.variant_id !== row.current_variant_id
      || failure?.terminal !== true || !/^MT5 optimizer range estimate 144 exceeds configured cap 125\./.test(failure.last_error || "")
      || row.in_sample_profit_factor !== null || row.forward_profit_factor !== null) {
      throw new Error(`Recovery evidence changed or is not the approved planning-only failure: ${row.condition_id}.`);
    }
    const thresholds = row.broad_traits_json?.evaluation?.thresholds || {};
    if (Number(row.broad_profit_factor) < Number(thresholds.min_profit_factor || 1.1)
      || Number(row.broad_trade_count) < Number(thresholds.min_trade_count || 400)) {
      throw new Error(`Condition no longer satisfies its existing broad gates: ${row.condition_id}.`);
    }
    const sourcePath = join(localWorkRoot, "strategies", strategyId, row.variant_id, "source.mq5");
    if (!existsSync(sourcePath)) throw new Error(`Verified source is missing: ${row.condition_id}.`);
    const sourceHash = createHash("sha256").update(readFileSync(sourcePath, "utf8")).digest("hex");
    if (row.source_verification_json?.approved !== true || sourceHash !== row.source_verified_sha256) {
      throw new Error(`Source differs from its approved hash: ${row.condition_id}.`);
    }
    const budget = boundOptimizerParameters(row.parameter_search_plan_json.parameters.map((parameter) => ({
      ...parameter,
      values: coarseOptimizerValues({ name: parameter.name, type: parameter.type, value: parameter.default_value }, 5)
    })), { maxValues: 5, maxPasses: 125 });
    report.before.push(row);
    report.recovered.push({ condition_id: row.condition_id, timeframe: row.timeframe, source_sha256: sourceHash, replanned_passes: budget.estimated_passes });
    if (apply) {
      await client.query(`UPDATE strategy_condition
        SET status = 'broad_approved', parameter_search_plan_json = '{}'::jsonb, updated_at = now()
        WHERE condition_id = $1 AND status = 'rejected'`, [row.condition_id]);
      await client.query(`INSERT INTO workflow_event (event_id, strategy_id, variant_id, state, status, payload_json)
        VALUES ($1, $2, $3, 'strategy.optimizer_budget_recovery', 'completed', $4::jsonb)`, [
        eventId, strategyId, row.variant_id,
        JSON.stringify({ condition_id: row.condition_id, asset: row.asset, timeframe: row.timeframe,
          old_status: row.status, new_status: "broad_approved", reason, empirical_evaluation: false,
          previous_search_plan: row.parameter_search_plan_json, corrected_budget: budget,
          source_sha256: sourceHash, promotion_gates_unchanged: true })
      ]);
    }
  }
  if (apply && report.recovered.length) {
    const changed = await client.query(`UPDATE strategy SET current_status = 'candidate', updated_at = now()
      WHERE strategy_id = $1 AND current_status = 'rejected' RETURNING strategy_id`, [strategyId]);
    if (changed.rowCount) await client.query(`INSERT INTO strategy_status_history
      (status_event_id, strategy_id, old_status, new_status, reason, approved_by)
      VALUES ($1, $2, 'rejected', 'candidate', $3, 'operator_approved_asset_diversity_fix')`, [recoveryId, strategyId, reason]);
  }
  // Preserve rollback/evidence before committing, and retain original failure
  // plans in durable workflow events rather than overwriting their history.
  mkdirSync(dirname(reportPath), { recursive: true });
  writeFileSync(reportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
  await client.query(apply ? "COMMIT" : "ROLLBACK");
  report.applied = apply;
  writeFileSync(reportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
  console.log(JSON.stringify({ ok: true, applied: apply, recovered: report.recovered, skipped: report.skipped, report_path: reportPath }, null, 2));
} catch (error) {
  await client.query("ROLLBACK");
  throw error;
} finally {
  await client.end();
}

function loadDotEnv(path) {
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const match = line.trim().match(/^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/);
    if (!match || process.env[match[1]] !== undefined) continue;
    let value = match[2].trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) value = value.slice(1, -1);
    process.env[match[1]] = value;
  }
}

function postgresConfig(dsn) {
  if (/^postgres(?:ql)?:\/\//i.test(dsn)) {
    return { connectionString: dsn, ssl: /sslmode=(require|verify-ca|verify-full)|ssl=true/i.test(dsn) ? { rejectUnauthorized: false } : undefined };
  }
  const values = Object.fromEntries(dsn.replace(/^(?:pgsql|postgres(?:ql)?):(?:\/\/)?/i, "").split(";")
    .filter((part) => part.includes("="))
    .map((part) => { const index = part.indexOf("="); return [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()]; }));
  return { host: values.host, port: Number(values.port || 5432), database: values.dbname || values.database,
    user: values.user || values.username, password: values.password,
    ssl: /^(require|verify-ca|verify-full|true)$/i.test(values.sslmode || values.ssl || "") ? { rejectUnauthorized: false } : undefined };
}
