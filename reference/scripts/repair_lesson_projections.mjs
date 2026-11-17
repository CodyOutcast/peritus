import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { lessonProjectionRepairProgressCount } from "../services/lesson_projection_maintenance.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(process.env.TIRO_WORKSPACE_ROOT || join(__dirname, ".."));
const apply = process.argv.includes("--apply");
const batchSize = integerArg("--batch=", 20, 1, 20);
const maxCycles = integerArg("--max-cycles=", 500, 1, 5000);
const client = new Client({ name: "tiro-lesson-projection-repair", version: "0.1.0" });
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs")],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env"),
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work")
  }
});

let cycles = 0;
let completed = 0;
let adoptedUnmanaged = 0;
let adoptedExisting = 0;
let markedPendingUnmanaged = 0;
let reprojectedUnmanaged = 0;
let consecutiveNoCompletion = 0;
let firstDatabase = null;
let lastDatabase = null;

try {
  await client.connect(transport);
  while (cycles < (apply ? maxCycles : 1)) {
    const payload = await healthAudit(apply);
    cycles += 1;
    const database = payload.data?.database || {};
    const repair = payload.data?.lesson_projection_repair || {};
    if (!firstDatabase) firstDatabase = database;
    lastDatabase = database;
    completed += Number(repair.completed || 0);
    adoptedUnmanaged += Number(repair.adopted_unmanaged || 0);
    adoptedExisting += Number(repair.adopted_existing_projection || 0);
    markedPendingUnmanaged += Number(repair.marked_pending_unmanaged || 0);
    reprojectedUnmanaged += Number(repair.reprojected_unmanaged || 0);
    const backlog = Number(database.lesson_projection_backlog_count || 0);
    if (!apply || backlog === 0) break;
    consecutiveNoCompletion = lessonProjectionRepairProgressCount(repair) > 0
      ? 0
      : consecutiveNoCompletion + 1;
    if (consecutiveNoCompletion >= 3) break;
  }
  const remaining = Number(lastDatabase?.lesson_projection_backlog_count || 0);
  const adoptionAudit = !apply ? await lessonProjectionAdoptionAudit() : null;
  const result = {
    ok: !apply || remaining === 0,
    applied: apply,
    cycles,
    batch_size: batchSize,
    completed,
    adopted_unmanaged: adoptedUnmanaged,
    adopted_existing_projection: adoptedExisting,
    marked_pending_unmanaged: markedPendingUnmanaged,
    reprojected_unmanaged: reprojectedUnmanaged,
    dry_run_adoption_audit: adoptionAudit,
    initial: projectionCounts(firstDatabase),
    final: projectionCounts(lastDatabase),
    stopped_after_consecutive_no_completion: apply && remaining > 0 && consecutiveNoCompletion >= 3,
    next_command: remaining > 0
      ? `npm run memory:repair-lesson-projections -- --apply --batch=${batchSize}`
      : null
  };
  process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
  process.exitCode = result.ok ? 0 : 1;
} finally {
  await client.close();
}

async function healthAudit(repair) {
  const result = await client.callTool({
    name: "system.health_audit",
    arguments: {
      deep: false,
      repair_lesson_projections: repair,
      lesson_projection_repair_limit: batchSize
    }
  }, undefined, { timeout: 15 * 60_000 });
  const text = result.content.find((part) => part.type === "text")?.text || "";
  const payload = text ? JSON.parse(text) : null;
  if (!payload?.ok || !payload.data?.database?.ok) {
    throw new Error(`Lesson projection health audit failed: ${text.slice(0, 2000)}`);
  }
  return payload;
}

async function lessonProjectionAdoptionAudit() {
  const result = await client.callTool({
    name: "memory.rebuild_lesson_profiles",
    arguments: { apply: false, limit: 5000, rewrite_local_files: false }
  }, undefined, { timeout: 5 * 60_000 });
  const text = result.content.find((part) => part.type === "text")?.text || "";
  const payload = text ? JSON.parse(text) : null;
  if (!payload?.ok) throw new Error(`Lesson projection adoption audit failed: ${text.slice(0, 2000)}`);
  return {
    scanned: Number(payload.data?.scanned || 0),
    unmanaged: Number(payload.data?.unmanaged_projection_rows || 0),
    adoptable_existing: Number(payload.data?.adoptable_existing_projections || 0),
    reproject_required: Number(payload.data?.unmanaged_reprojection_required || 0),
    adoption_blockers: payload.data?.unmanaged_adoption_blockers || {}
  };
}

function projectionCounts(database) {
  return {
    backlog: Number(database?.lesson_projection_backlog_count || 0),
    unmanaged: Number(database?.lesson_projection_unmanaged_count || 0),
    pending: Number(database?.lesson_projection_pending_count || 0),
    failed: Number(database?.lesson_projection_failed_count || 0)
  };
}

function integerArg(prefix, fallback, min, max) {
  const value = process.argv.find((item) => item.startsWith(prefix));
  if (!value) return fallback;
  const parsed = Number(value.slice(prefix.length));
  if (!Number.isInteger(parsed) || parsed < min || parsed > max) {
    throw new Error(`${prefix}<integer> must be between ${min} and ${max}.`);
  }
  return parsed;
}
