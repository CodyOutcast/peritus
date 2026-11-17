import { existsSync, readFileSync, mkdirSync, copyFileSync, appendFileSync } from "node:fs";
import { join, resolve, relative } from "node:path";
import { createHash } from "node:crypto";
import pg from "pg";
import { writeJsonAtomic } from "../services/local_state_io.mjs";
import { normalizeResearchPlan, createResearchProgress, startResearchCell, finishResearchCell, researchPlanSummary } from "../services/autonomous_loop/research_plan.mjs";

const root = resolve(process.cwd());
const local = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(root, "local_work"));
const arg = name => process.argv.find(value => value.startsWith(`--${name}=`))?.slice(name.length + 3);
const apply = process.argv.includes("--apply");
const strategyId = arg("strategy-id");
const variantId = arg("variant-id") || `${strategyId}-V1`;
const planPath = arg("plan-file");
const reuseRunId = arg("reuse-run-id");
if (!/^[A-Za-z0-9_-]+$/.test(strategyId || "") || !/^[A-Za-z0-9_-]+$/.test(variantId) || !planPath || !reuseRunId) throw new Error("Supply --strategy-id, --plan-file and an explicit --reuse-run-id; IDs must be safe local identifiers.");
process.loadEnvFile(join(root, ".env"));
const dsn = process.env.POSTGRES_DSN;
let cfg;
if (/^postgres(?:ql)?:\/\//i.test(dsn)) cfg = { connectionString: dsn };
else { const values = Object.fromEntries(dsn.replace(/^pgsql:\/\//i, "").replace(/^pgsql:/i, "").split(";").filter(Boolean).map(part => { const i = part.indexOf("="); return [part.slice(0, i).trim(), part.slice(i + 1).trim()]; })); cfg = { host: values.host, port: Number(values.port) || 5432, database: values.dbname || values.database, user: values.user || values.username, password: values.password, ssl: /^(require|verify-ca|verify-full|true)$/i.test(values.sslmode || values.ssl || "") ? { rejectUnauthorized: false } : undefined }; }
const db = new pg.Client({ ...cfg, connectionTimeoutMillis: 10000, statement_timeout: 10000 });
await db.connect();
try {
  const dir = join(local, "strategies", strategyId, variantId);
  const metadataPath = join(dir, "metadata.json");
  const metadata = JSON.parse(readFileSync(metadataPath, "utf8"));
  const source = readFileSync(join(dir, "source.mq5"), "utf8");
  const hash = createHash("sha256").update(source).digest("hex");
  const canonical = (await db.query("SELECT s.current_status,s.current_variant_id,sv.source_verified_sha256 FROM strategy s JOIN strategy_variant sv ON sv.strategy_id=s.strategy_id WHERE s.strategy_id=$1 AND sv.variant_id=$2", [strategyId, variantId])).rows[0];
  if (!canonical || !["candidate", "rejected"].includes(canonical.current_status) || canonical.current_variant_id !== variantId || canonical.source_verified_sha256 !== hash || metadata.source_verified_sha256 !== hash || metadata.source_verification?.approved !== true) throw new Error("Recovery requires the current non-portfolio variant and its exact approved working source.");
  const raw = JSON.parse(readFileSync(resolve(planPath), "utf8"));
  const inboxId = raw.origin?.inbox_id;
  const inboxPath = inboxId && join(local, "operator_inbox", "strategy_ideas", `${inboxId}.json`);
  const inbox = inboxPath && JSON.parse(readFileSync(inboxPath, "utf8"));
  const plan = normalizeResearchPlan(raw, metadata, {
    symbols: (process.env.TIRO_AUTONOMOUS_SYMBOLS || "EURUSD,GBPUSD,USDJPY,XAUUSD,US500,US30,USTEC,BTCUSD").split(","),
    timeframes: (process.env.TIRO_AUTONOMOUS_TIMEFRAMES || "M5,M10,M15,M30,H1").split(","),
    initialCap: Number(process.env.TIRO_AUTONOMOUS_INITIAL_SCOUT_MAX_CELLS || 5), followupCap: Number(process.env.TIRO_AUTONOMOUS_BROAD_EXPANSION_MAX_CELLS ?? 5),
    operatorIdea: inbox && { inbox_id: inbox.id, title: inbox.title, thesis: inbox.thesis, notes: inbox.notes }, required: true
  });
  const existing = existsSync(join(dir, "research_plan.json"));
  const run = (await db.query("SELECT r.run_id,r.symbol,r.timeframe,r.variant_id,m.profit_factor,m.trade_count FROM run r JOIN metric_snapshot m ON m.run_id=r.run_id WHERE r.run_id=$1 AND r.strategy_id=$2 AND r.variant_id=$3 AND r.status='completed' AND r.run_type='broad_characterization' ORDER BY m.created_at DESC LIMIT 1", [reuseRunId, strategyId, variantId])).rows[0];
  if (!run || run.symbol !== plan.initial_conditions[0].asset || run.timeframe !== plan.initial_conditions[0].timeframe || run.profit_factor == null || run.trade_count == null) throw new Error("The explicit reusable run must prove the original primary condition.");
  let progress = createResearchProgress(plan, hash);
  progress = startResearchCell(progress, plan.initial_conditions[0]);
  const passed = Number(run.profit_factor) >= 1.1 && Number(run.trade_count) >= 400;
  progress = finishResearchCell(progress, { asset: run.symbol, timeframe: run.timeframe, run_id: run.run_id, broad_outcome: passed ? "broad_approved" : "rejected", evaluation: { passed, metrics: { profit_factor: Number(run.profit_factor), trade_count: run.trade_count } } });
  const id = `research_plan_${strategyId}_${variantId}`;
  const queuePath = join(local, "agent_queue", `${id}.json`);
  const report = { apply, already_has_plan: existing, strategy_id: strategyId, variant_id: variantId, source_unchanged_sha256: hash, reuse_run_id: run.run_id, plan, progress: researchPlanSummary(progress), action_id: id };
  if (apply && !existing) {
    const control = JSON.parse(readFileSync(join(local, "control", "agent_state.json")));
    if (control.mode !== "paused" || existsSync(join(local, "control", "current_work_item.json"))) throw new Error("Apply only after the worker is paused at an empty task boundary.");
    if (existsSync(queuePath)) throw new Error("A continuation action already exists; do not overwrite it.");
    const backup = join(local, "backups", "research_plan_upgrade", strategyId, variantId);
    mkdirSync(backup, { recursive: true });
    if (!existsSync(join(backup, "metadata.json"))) copyFileSync(metadataPath, join(backup, "metadata.json"));
    if (inboxPath && !existsSync(join(backup, "inbox.json"))) copyFileSync(inboxPath, join(backup, "inbox.json"));
    const now = new Date().toISOString();
    await db.query("BEGIN");
    try {
      await db.query("UPDATE strategy_variant SET parameter_manifest_json=jsonb_set(parameter_manifest_json,'{research_plan}',$1::jsonb,true) WHERE variant_id=$2 AND source_verified_sha256=$3", [JSON.stringify(plan), variantId, hash]);
      await db.query("INSERT INTO workflow_event(event_id,strategy_id,variant_id,state,status,payload_json) VALUES($1,$2,$3,'maintenance.research_plan_recovered','completed',$4::jsonb)", [`research_plan_recovered_${strategyId}_${variantId}`, strategyId, variantId, JSON.stringify({ source_sha256: hash, research_plan: plan, reused_run_id: reuseRunId })]);
      await db.query("COMMIT");
    } catch (error) { await db.query("ROLLBACK"); throw error; }
    writeJsonAtomic(metadataPath, { ...metadata, parameter_manifest: { ...metadata.parameter_manifest, research_plan: plan } });
    writeJsonAtomic(join(dir, "research_plan.json"), progress);
    if (inboxPath) writeJsonAtomic(inboxPath, { ...inbox, status: "testing", agent_status: "testing", agent_action_id: id, agent_action_path: relative(root, queuePath), research_plan: researchPlanSummary(progress), updated_at: now });
    const record = { id, intent: "research_plan_continuation", kind: "research_plan_continuation", status: "queued", priority: "high", title: `Continue research on ${metadata.strategy_name}`, strategy_id: strategyId, variant_id: variantId, created_at: now, requested_at: now, updated_at: now, source: "research_plan_upgrade", ...(inboxId ? { inbox_id: inboxId, inbox_json_path: relative(root, inboxPath) } : {}) };
    writeJsonAtomic(queuePath, record);
    appendFileSync(join(local, "agent_queue", "queue_history.jsonl"), `${JSON.stringify({ at: now, action_id: id, intent: record.intent, status: "queued" })}\n`);
  }
  console.log(JSON.stringify(report, null, 2));
} finally { await db.end(); }
