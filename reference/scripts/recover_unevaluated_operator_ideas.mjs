import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import pg from "pg";
import { writeJsonAtomic } from "../services/local_state_io.mjs";

// Only recover explicitly failed manual ideas with no persisted evaluation.
// Default is a read-only audit. Preserve original evidence and append a correction.
const root = resolve(process.cwd());
const local = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(root, "local_work"));
const apply = process.argv.includes("--apply");
process.loadEnvFile(resolve(process.env.TIRO_DOTENV_PATH || join(root, ".env")));
const db = new pg.Client(postgresConfig(process.env.POSTGRES_DSN));
const read = path => JSON.parse(readFileSync(path, "utf8"));
const queue = join(local, "agent_queue");
const now = new Date().toISOString();
const report = { apply, generated_at: now, ideas: [], recovered: [] };
await db.connect();
try {
  const actions = readdirSync(queue).filter(name => name.endsWith(".json")).map(name => read(join(queue, name)));
  const items = readdirSync(join(local, "operator_inbox", "strategy_ideas")).filter(name => name.endsWith(".json"));
  for (const file of items) {
    const inboxPath = join(local, "operator_inbox", "strategy_ideas", file);
    const item = read(inboxPath);
    const counts = {};
    for (const table of ["strategy", "strategy_variant", "run", "strategy_condition", "artifact"]) {
      counts[table] = (await db.query(`SELECT count(*)::int AS count FROM ${table} WHERE strategy_id = $1`, [item.strategy_id])).rows[0].count;
    }
    const runs = (await db.query("SELECT run_id, status FROM run WHERE strategy_id = $1", [item.strategy_id])).rows;
    const events = (await db.query("SELECT event_id, state, status, payload_json, created_at FROM workflow_event WHERE event_id LIKE $1 OR strategy_id = $2 ORDER BY created_at", [`%${item.strategy_id}%`, item.strategy_id])).rows;
    const failure = events.filter(event => event.state === "autonomous_loop.candidate_terminal_failure" && event.status === "failed").at(-1);
    const active = actions.find(action => action.inbox_id === item.id && ["queued", "new", "running", "in_progress"].includes(action.status));
    const eligible = item.status === "tested" && Object.values(counts).every(count => count === 0) && Boolean(failure) && !active && !item.recovery_action_id;
    const entry = { inbox_id: item.id, title: item.title, submitted_at: item.created_at, strategy_id: item.strategy_id, status: item.status, counts, runs, eligible, failure: failure?.payload_json || null,
      disposition: eligible ? "recover_unevaluated_technical_failure" : active ? "already_queued_or_running" : runs.some(run => run.status === "completed") ? "evaluated_preserve" : "no_safe_recovery_evidence" };
    report.ideas.push(entry);
    if (!apply || !eligible) continue;
    const control = read(join(local, "control", "agent_state.json"));
    if (control.mode !== "paused") throw new Error("Pause selection before applying recovery so the old worker cannot claim recovery actions.");
    const workPath = join(local, "control", "current_work_item.json");
    const work = existsSync(workPath) ? read(workPath) : null;
    if (work?.kind === "operator_strategy_idea" && work.status === "in_progress") throw new Error("Wait for the current manual idea to finish before recovery.");
    const actionPath = resolve(root, item.agent_action_path);
    const action = read(actionPath);
    if (action.status !== "completed" || action.result_status !== "tested") throw new Error(`Action changed during audit: ${item.id}`);
    const recoveryId = `operator_idea_recovery_v1_${item.id}`;
    const recoveryPath = join(queue, `${recoveryId}.json`);
    if (existsSync(recoveryPath)) throw new Error(`Recovery already exists: ${item.id}`);
    const backup = join(local, "backups", "operator_idea_recovery_v1", item.id);
    mkdirSync(backup, { recursive: true });
    for (const path of [inboxPath, actionPath, item.agent_response_json_path && resolve(root, item.agent_response_json_path), item.agent_response_path && resolve(root, item.agent_response_path)].filter(Boolean)) {
      const destination = join(backup, relative(root, path).replace(/[\\/]/g, "__"));
      if (!existsSync(destination)) writeFileSync(destination, readFileSync(path), { flag: "wx" });
    }
    writeJsonAtomic(join(backup, "evidence.json"), { counts, runs, events });
    const error = failure.payload_json.message || "Previous candidate failed before evaluation.";
    const errorCode = failure.payload_json.error_code || "candidate_processing_failed";
    const correctionId = `operator_idea_correction_v1_${item.id}`;
    const jsonPath = join(local, "operator_responses", "strategy_ideas", `${correctionId}.json`);
    const markdownPath = join(local, "operator_responses", "strategy_ideas", `${correctionId}.md`);
    const response = { summary: "The previous tested/pass result was incorrect. Processing failed before a backtest, and a recovery attempt has been queued.", outcome: "failed", final_decision: "block", evaluated: false, error, error_code: errorCode, failure_stage: failure.payload_json.failure_stage, strategy_id: item.strategy_id, variant_id: item.variant_id, recovery_action_id: recoveryId, next_steps: ["Tiro will retry the original thesis and notes through the corrected research pipeline."] };
    writeJsonAtomic(jsonPath, { id: correctionId, action_id: action.id, inbox_id: item.id, kind: "strategy_ideas", title: item.title, created_at: now, response });
    writeFileSync(markdownPath, `# Agent Response: ${item.title}\n\n${response.summary}\n\nPrevious outcome: failed\nEvaluated: false\nFailure: ${errorCode}\nRecovery action: ${recoveryId}\n`, "utf8");
    const correctedPayload = { action_id: action.id, inbox_id: item.id, previous_outcome: "tested", outcome: "failed", final_decision: "block", evaluated: false, error, error_code: errorCode, failure_stage: failure.payload_json.failure_stage, recovery_action_id: recoveryId, supersedes_event_ids: events.filter(event => event.state === "operator.strategy_idea.research" && event.status === "completed").map(event => event.event_id) };
    // Never rewrite historical events: record a durable, explicitly linked correction.
    await db.query("INSERT INTO workflow_event(event_id,state,status,payload_json,created_at) VALUES($1,$2,'failed',$3::jsonb,$4) ON CONFLICT(event_id) DO NOTHING", [correctionId, "maintenance.operator_idea_outcome_corrected", JSON.stringify(correctedPayload), now]);
    appendFileSync(join(local, "workflow_events.jsonl"), `${JSON.stringify({ event_id: correctionId, strategy_id: null, variant_id: null, state: "maintenance.operator_idea_outcome_corrected", status: "failed", payload: correctedPayload, created_at: now })}\n`);
    writeJsonAtomic(actionPath, { ...action, status: "failed", result_status: "failed", error, error_code: errorCode, failure_stage: failure.payload_json.failure_stage, corrected_at: now, updated_at: now, recovery_action_id: recoveryId, response_json_path: relative(root, jsonPath), response_markdown_path: relative(root, markdownPath) });
    appendFileSync(join(queue, "queue_history.jsonl"), `${JSON.stringify({ at: now, action_id: action.id, inbox_id: item.id, intent: action.intent, kind: action.kind, status: "failed", corrected_at: now, recovery_action_id: recoveryId })}\n`);
    const workHistoryPath = join(local, "control", "work_item_history.jsonl");
    const previousWork = readFileSync(workHistoryPath, "utf8").split(/\r?\n/).filter(Boolean).map(line => JSON.parse(line)).filter(row => row.action_id === action.id).at(-1);
    if (previousWork) appendFileSync(workHistoryPath, `${JSON.stringify({ ...previousWork, status: "failed", updated_at: now, corrected_at: now, recovery_action_id: recoveryId, result: { ...previousWork.result, result: "failed", work_item_status: "failed", final_decision: "block", evaluated: false, error, error_code: errorCode, failure_stage: failure.payload_json.failure_stage } })}\n`);
    const seed = { ...item.strategy_seed };
    // Retain the last generated candidate's declared market when available.
    const logDate = item.created_at.slice(0, 10).replaceAll("-", "");
    const logPath = join(local, "logs", "autonomous_loop", `${logDate}.jsonl`);
    if (existsSync(logPath)) {
      const candidate = readFileSync(logPath, "utf8").split(/\r?\n/).filter(Boolean).map(line => JSON.parse(line)).find(row => row.event === "candidate.idea_generated" && row.strategy_id === item.strategy_id);
      if (candidate?.alpha_signature?.asset) seed.symbol = candidate.alpha_signature.asset;
      if (candidate?.alpha_signature?.timeframe) seed.timeframe = candidate.alpha_signature.timeframe;
    }
    const updatedItem = { ...item, status: "queued", agent_status: "queued", agent_error: null, agent_error_code: null, updated_at: now, previous_agent_action_id: action.id, agent_action_id: recoveryId, agent_action_path: relative(root, recoveryPath), recovery_action_id: recoveryId, recovery_reason: errorCode, strategy_seed: seed, agent_response_path: relative(root, markdownPath), agent_response_json_path: relative(root, jsonPath), previous_attempt: { outcome: "failed", evaluated: false, error_code: errorCode, failure_stage: failure.payload_json.failure_stage, corrected_at: now } };
    writeJsonAtomic(inboxPath, updatedItem);
    const recovery = { id: recoveryId, intent: "strategy_idea_research", kind: "strategy_ideas", status: "queued", priority: errorCode === "candidate_source_verification_failed" ? "urgent" : "high", title: item.title, inbox_id: item.id, inbox_json_path: relative(root, inboxPath), inbox_markdown_path: action.inbox_markdown_path, source: "operator_idea_failure_recovery_v1", requested_at: now, created_at: now, updated_at: now, strategy_id: item.strategy_id, variant_id: item.variant_id, strategy_seed: seed, previous_action_id: action.id, payload: updatedItem };
    // Publish the queued action last, after every correction is durable.
    writeJsonAtomic(recoveryPath, recovery);
    appendFileSync(join(queue, "queue_history.jsonl"), `${JSON.stringify({ at: now, action_id: recoveryId, inbox_id: item.id, intent: recovery.intent, kind: recovery.kind, status: "queued", previous_action_id: action.id })}\n`);
    report.recovered.push({ inbox_id: item.id, title: item.title, recovery_action_id: recoveryId, previous_error_code: errorCode });
  }
  if (apply) writeJsonAtomic(join(local, "operator_fixes", "operator_idea_recovery", "latest_report.json"), report);
  console.log(JSON.stringify(report, null, 2));
} finally { await db.end(); }

function postgresConfig(dsn) {
  if (!dsn) throw new Error("POSTGRES_DSN is required.");
  const config = { connectionTimeoutMillis: 10000, statement_timeout: 10000, application_name: "operator_idea_recovery_audit" };
  if (/^postgres(?:ql)?:\/\//i.test(dsn)) return { ...config, connectionString: dsn, ...(/sslmode=(require|verify-ca|verify-full)|ssl=true/i.test(dsn) ? { ssl: { rejectUnauthorized: false } } : {}) };
  const values = Object.fromEntries(dsn.replace(/^pgsql:\/\//i, "").replace(/^pgsql:/i, "").replace(/^postgres(?:ql)?:/i, "").split(";").filter(Boolean).map(part => { const i = part.indexOf("="); return [part.slice(0, i).trim().toLowerCase(), part.slice(i + 1).trim()]; }));
  return { ...config, host: values.host, port: Number(values.port) || 5432, database: values.dbname || values.database, user: values.user || values.username, password: values.password, ...(/^(require|verify-ca|verify-full|true)$/i.test(values.sslmode || values.ssl || "") ? { ssl: { rejectUnauthorized: false } } : {}) };
}
