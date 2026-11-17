import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { writeJsonAtomic } from "../local_state_io.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(process.env.TIRO_WORKSPACE_ROOT || join(__dirname, "..", ".."));
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));

const args = parseArgs(process.argv.slice(2));
const effectId = args["effect-id"] || `control_effect_${Date.now()}`;
const action = args.action || "";
const previousMode = args["previous-mode"] || "";
const targetMode = args["target-mode"] || "";
const stateUpdatedAt = args["state-updated-at"] || "";
const effectsPath = join(localWorkRoot, "control", "control_process_effects.json");
const effectsHistoryPath = join(localWorkRoot, "control", "control_process_effects.jsonl");

try {
  markEffect({ status: "running", started_at: nowIso(), worker_pid: process.pid });
  const stale = staleEffectReason();
  if (stale) {
    markEffect({
      status: "skipped_stale",
      completed_at: nowIso(),
      stale_reason: stale.reason,
      current_control: stale.current_control
    });
    process.exit(0);
  }
  const result = applyControlSideEffects(action, previousMode);
  markEffect({ status: "completed", completed_at: nowIso(), result });
} catch (error) {
  markEffect({
    status: "failed",
    completed_at: nowIso(),
    error: sanitizeText(error?.stack || error?.message || String(error))
  });
  process.exitCode = 1;
}

function parseArgs(values) {
  const parsed = {};
  for (let index = 0; index < values.length; index += 1) {
    const value = values[index];
    if (!value.startsWith("--")) continue;
    const key = value.slice(2);
    const next = values[index + 1];
    if (next && !next.startsWith("--")) {
      parsed[key] = next;
      index += 1;
    } else {
      parsed[key] = true;
    }
  }
  return parsed;
}

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  const lines = readFileSync(path, "utf8").split(/\r?\n/);
  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const match = trimmed.match(/^([A-Za-z_][A-Za-z0-9_]*)=(.*)$/);
    if (!match || process.env[match[1]] !== undefined) continue;
    process.env[match[1]] = normalizeEnvValue(match[2]);
  }
}

function normalizeEnvValue(value) {
  const trimmed = value.trim();
  if ((trimmed.startsWith("\"") && trimmed.endsWith("\"")) || (trimmed.startsWith("'") && trimmed.endsWith("'"))) {
    return trimmed.slice(1, -1);
  }
  return trimmed;
}

function nowIso() {
  return new Date().toISOString();
}

function ensureDir(path) {
  mkdirSync(path, { recursive: true });
}

function readJson(path, fallback = null) {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return fallback;
  }
}

function writeJson(path, data) {
  writeJsonAtomic(path, data);
}

function appendJsonLine(path, data) {
  ensureDir(dirname(path));
  writeFileSync(path, `${JSON.stringify(data)}\n`, { encoding: "utf8", flag: "a" });
}

function markEffect(patch) {
  const current = readJson(effectsPath, {});
  const base = current.id === effectId ? current : { id: effectId, action };
  const next = {
    ...base,
    ...patch,
    action,
    updated_at: nowIso()
  };
  if (!current.id || current.id === effectId) {
    writeJson(effectsPath, next);
  }
  appendJsonLine(effectsHistoryPath, next);
}

function sanitizeText(value) {
  return String(value ?? "")
    .replace(/(password|passwd|pwd|secret|token|api[_-]?key|authorization|auth|dsn|login|account)\s*[:=]\s*[^,\s;}]+/gi, "$1=<redacted>")
    .slice(0, 2000);
}

function psQuote(value) {
  return `'${String(value).replaceAll("'", "''")}'`;
}

function runPowerShell(script, timeout = 15000) {
  const result = spawnSync("powershell.exe", ["-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], {
    encoding: "utf8",
    windowsHide: true,
    timeout
  });
  return {
    ok: result.status === 0,
    status: result.status,
    stdout: sanitizeText(result.stdout || ""),
    stderr: sanitizeText(result.stderr || result.error?.message || "")
  };
}

function sleepSync(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

function controlPath() {
  return join(localWorkRoot, "control", "agent_state.json");
}

function staleEffectReason() {
  const state = readJson(controlPath(), {});
  const currentMode = String(state.mode || "");
  const currentUpdatedAt = String(state.updated_at || "");
  const expectedMode = String(targetMode || "");
  const expectedUpdatedAt = String(stateUpdatedAt || "");
  if (expectedMode && currentMode !== expectedMode) {
    return {
      reason: `control mode changed from expected ${expectedMode} to ${currentMode || "unknown"}`,
      current_control: summarizeControlState(state)
    };
  }
  if (expectedUpdatedAt && currentUpdatedAt !== expectedUpdatedAt) {
    return {
      reason: `control state timestamp changed from expected ${expectedUpdatedAt} to ${currentUpdatedAt || "unknown"}`,
      current_control: summarizeControlState(state)
    };
  }
  return null;
}

function summarizeControlState(state) {
  return {
    mode: state?.mode || null,
    power_state: state?.power_state || null,
    updated_at: state?.updated_at || null,
    boot_id: state?.boot_id || null
  };
}

function heartbeatPath() {
  return join(localWorkRoot, "control", "autonomous_loop_heartbeat.json");
}

function statePath() {
  return join(localWorkRoot, "control", "autonomous_loop_state.json");
}

function lockPath() {
  return join(localWorkRoot, "control", "autonomous_loop.lock");
}

function agentQueueDir() {
  return join(localWorkRoot, "agent_queue");
}

function agentTaskName() {
  return process.env.TIRO_AGENT_TASK_NAME || "TiroAutonomousLoop";
}

function agentProcessControlEnabled() {
  return !/^(0|false|no|off|disabled)$/i.test(String(process.env.TIRO_AGENT_PROCESS_CONTROL_ENABLED || "true"));
}

function agentStartWaitMs() {
  const seconds = Number(process.env.TIRO_AGENT_START_WAIT_SECONDS || 20);
  return Math.max(0, Math.min(120, Number.isFinite(seconds) ? seconds : 20)) * 1000;
}

function writeHeartbeat(details) {
  writeJson(heartbeatPath(), {
    ok: true,
    checked_at: nowIso(),
    workspace_root: workspaceRoot,
    ...details
  });
}

function writeStartingHeartbeat(message) {
  writeHeartbeat({
    phase: "starting",
    status: "started",
    message
  });
}

function writeOffHeartbeat() {
  writeHeartbeat({
    phase: "off",
    status: "off",
    message: "Agent is off by operator request."
  });
}

function safeRemoveWithinLocalWork(targetPath) {
  const resolved = resolve(targetPath);
  const root = resolve(localWorkRoot);
  const rel = relative(root, resolved);
  if (!rel || rel.startsWith("..") || rel.includes(":")) return { ok: false, path: targetPath, error: "Refused to remove path outside local_work." };
  rmSync(resolved, { recursive: true, force: true });
  return { ok: true, path: resolved };
}

function removeAutonomousLoopLock() {
  const path = lockPath();
  if (!existsSync(path)) return { skipped: true, reason: "lock file is absent" };
  return safeRemoveWithinLocalWork(path);
}

function scheduledTaskStatus(taskName = agentTaskName()) {
  if (!agentProcessControlEnabled()) return { enabled: false, skipped: true, reason: "process control disabled by env" };
  const result = runPowerShell(
    `Get-ScheduledTask -TaskName ${psQuote(taskName)} -ErrorAction SilentlyContinue | Select-Object TaskName,State,TaskPath | ConvertTo-Json -Compress`,
    10000
  );
  if (!result.ok || !result.stdout.trim()) return { enabled: true, exists: false, task_name: taskName, result };
  let parsed = null;
  try {
    parsed = JSON.parse(result.stdout);
  } catch {
    return { enabled: true, exists: false, task_name: taskName, result, error: "Could not parse scheduled task status." };
  }
  return {
    enabled: true,
    exists: true,
    task_name: parsed.TaskName || taskName,
    state: parsed.State ?? null,
    task_path: parsed.TaskPath || null
  };
}

function startScheduledAgentTask() {
  const taskName = agentTaskName();
  if (!agentProcessControlEnabled()) return { enabled: false, skipped: true, reason: "process control disabled by env" };
  const before = scheduledTaskStatus(taskName);
  if (before.exists === false) {
    return {
      enabled: true,
      task_name: taskName,
      task_before: before,
      start_task: { ok: false, skipped: true, reason: "scheduled task is not installed" }
    };
  }
  const result = runPowerShell(`Start-ScheduledTask -TaskName ${psQuote(taskName)} -ErrorAction Stop`, 15000);
  return { enabled: true, task_name: taskName, task_before: before, start_task: result, task_after: scheduledTaskStatus(taskName) };
}

function stopScheduledAgentTask() {
  const taskName = agentTaskName();
  if (!agentProcessControlEnabled()) return { enabled: false, skipped: true, reason: "process control disabled by env" };
  const before = scheduledTaskStatus(taskName);
  if (before.exists === false) {
    return {
      enabled: true,
      task_name: taskName,
      task_before: before,
      stop_task: { ok: true, skipped: true, reason: "scheduled task is not installed" }
    };
  }
  const result = runPowerShell(`Stop-ScheduledTask -TaskName ${psQuote(taskName)} -ErrorAction SilentlyContinue`, 15000);
  return { enabled: true, task_name: taskName, task_before: before, stop_task: result, task_after: scheduledTaskStatus(taskName) };
}

function autonomousLoopPids() {
  const script = [
    "Get-CimInstance Win32_Process |",
    "Where-Object { $_.Name -eq 'node.exe' -and $_.CommandLine -match 'services[\\\\/]autonomous_loop[\\\\/]runner\\.mjs' } |",
    "Select-Object -ExpandProperty ProcessId | ConvertTo-Json -Compress"
  ].join(" ");
  const result = runPowerShell(script, 10000);
  if (!result.ok) return { available: false, pids: [], result };
  const text = result.stdout.trim();
  if (!text) return { available: true, pids: [] };
  try {
    const parsed = JSON.parse(text);
    const pids = (Array.isArray(parsed) ? parsed : [parsed]).map((pid) => Number(pid)).filter(Number.isFinite);
    return { available: true, pids };
  } catch {
    return { available: false, pids: [], result, error: "Could not parse autonomous loop PID list." };
  }
}

function waitForAutonomousLoop(timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  let latest = autonomousLoopPids();
  while (latest.available && latest.pids.length === 0 && Date.now() < deadline) {
    sleepSync(250);
    latest = autonomousLoopPids();
  }
  return latest;
}

function waitForNoAutonomousLoop(timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  let latest = autonomousLoopPids();
  while (latest.available && latest.pids.length > 0 && Date.now() < deadline) {
    sleepSync(250);
    latest = autonomousLoopPids();
  }
  return latest;
}

function stopAutonomousLoopProcesses(force = false) {
  const snapshot = autonomousLoopPids();
  if (!snapshot.available || snapshot.pids.length === 0) return { ...snapshot, stopped: [], errors: [] };
  const ids = snapshot.pids.map((pid) => Number(pid));
  const script = [
    `$ids = @(${ids.join(",")});`,
    "$stopped = @(); $errors = @();",
    "foreach ($id in $ids) {",
    "  try {",
    force
      ? "    Stop-Process -Id $id -Force -ErrorAction Stop;"
      : "    Stop-Process -Id $id -ErrorAction Stop;",
    "    $stopped += $id;",
    "  } catch { $errors += [pscustomobject]@{ id=$id; message=$_.Exception.Message } }",
    "}",
    "[pscustomobject]@{ stopped=$stopped; errors=$errors } | ConvertTo-Json -Compress -Depth 4"
  ].join(" ");
  const result = runPowerShell(script, 15000);
  let parsed = { stopped: [], errors: [] };
  if (result.stdout) {
    try {
      parsed = JSON.parse(result.stdout);
    } catch {
      parsed.errors = [{ message: "Could not parse Stop-Process result." }];
    }
  }
  return {
    available: true,
    pids: ids,
    result,
    stopped: Array.isArray(parsed.stopped) ? parsed.stopped : parsed.stopped ? [parsed.stopped] : [],
    errors: Array.isArray(parsed.errors) ? parsed.errors : parsed.errors ? [parsed.errors] : []
  };
}

function isoDay(date = new Date()) {
  return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, "0")}-${String(date.getUTCDate()).padStart(2, "0")}`;
}

function resetRuntimeForFreshStart() {
  const resetAt = nowIso();
  const actions = [];
  const lockRemoved = removeAutonomousLoopLock();
  if (!lockRemoved.skipped) actions.push({ name: "remove_lock", ...lockRemoved });
  const tempBuildsPath = join(localWorkRoot, "temp_builds");
  if (existsSync(tempBuildsPath)) {
    actions.push({ name: "remove_temp_builds", ...safeRemoveWithinLocalWork(tempBuildsPath) });
    ensureDir(tempBuildsPath);
  }
  writeJson(statePath(), {
    current_day: isoDay(),
    daily_counts: {},
    total_cycles: 0,
    reset_at: resetAt,
    reset_reason: "operator_turn_on_fresh_session"
  });
  writeStartingHeartbeat("Agent was turned on for a fresh work session.");
  return {
    reset_at: resetAt,
    runtime_state_path: statePath(),
    heartbeat_path: heartbeatPath(),
    requeued_actions: requeueInterruptedAgentActions(),
    actions
  };
}

function requeueInterruptedAgentActions() {
  const dir = agentQueueDir();
  if (!existsSync(dir)) return [];
  const requeued = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith(".json")) continue;
    const path = join(dir, entry.name);
    const item = readJson(path, null);
    if (!item || !["in_progress", "running", "testing"].includes(String(item.status || "").toLowerCase())) continue;
    const next = {
      ...item,
      status: "queued",
      agent_status: "queued",
      requeued_after_power_cycle: true,
      requeued_at: nowIso(),
      updated_at: nowIso()
    };
    writeJson(path, next);
    const inboxPath = resolveStoredArtifactPath(item.inbox_json_path);
    if (inboxPath && existsSync(inboxPath)) {
      const inbox = readJson(inboxPath, null);
      if (inbox) {
        writeJson(inboxPath, {
          ...inbox,
          status: "queued",
          agent_status: "queued",
          requeued_after_power_cycle: true,
          updated_at: next.updated_at
        });
      }
    }
    requeued.push({ action_id: next.id, previous_status: item.status });
  }
  return requeued;
}

function resolveStoredArtifactPath(value) {
  if (!value) return null;
  const raw = String(value);
  const resolved = resolve(raw === resolve(raw) ? raw : resolve(workspaceRoot, raw));
  const roots = [resolve(workspaceRoot), resolve(localWorkRoot)];
  for (const root of roots) {
    const rel = relative(root, resolved);
    if (rel && !rel.startsWith("..") && !rel.includes(":")) return resolved;
  }
  return null;
}

function ensureResidentLoopRunning(reason) {
  const before = autonomousLoopPids();
  if (before.available && before.pids.length > 0) {
    return {
      process_control_required: false,
      processes_before: before,
      scheduled_task: { skipped: true, reason: "resident loop is already running" }
    };
  }
  const lock = removeAutonomousLoopLock();
  const requeuedActions = requeueInterruptedAgentActions();
  writeStartingHeartbeat(reason);
  const start = startScheduledAgentTask();
  const processesAfterStart = start?.start_task?.ok ? waitForAutonomousLoop(agentStartWaitMs()) : autonomousLoopPids();
  return {
    process_control_required: true,
    processes_before: before,
    lock,
    requeued_actions: requeuedActions,
    scheduled_task: start,
    start_wait_ms: agentStartWaitMs(),
    processes_after_start: processesAfterStart
  };
}

function applyControlSideEffects(selectedAction, selectedPreviousMode) {
  if (selectedAction === "pause") {
    return { action: selectedAction, process_control_required: false, note: "Pause is a control-file change; the resident loop observes it at task boundaries." };
  }

  if (selectedAction === "continue") {
    return {
      action: selectedAction,
      ...ensureResidentLoopRunning("Continuing agent session; resident loop was missing and is being started."),
      note: "Continue resumes from the existing runtime state. If the resident loop was offline, it is started without resetting research counters."
    };
  }

  if (selectedAction === "turn_off") {
    const gracefulWaitMs = Math.max(0, Math.min(30000, Number(process.env.TIRO_AGENT_TURNOFF_GRACE_MS || 3000)));
    const before = autonomousLoopPids();
    const waited = waitForNoAutonomousLoop(gracefulWaitMs);
    const task = stopScheduledAgentTask();
    const forced = waited.available && waited.pids.length > 0 ? stopAutonomousLoopProcesses(true) : { skipped: true, reason: "no autonomous loop process remained after graceful wait" };
    if (existsSync(lockPath())) safeRemoveWithinLocalWork(lockPath());
    writeOffHeartbeat();
    return {
      action: selectedAction,
      process_control_required: true,
      graceful_wait_ms: gracefulWaitMs,
      processes_before: before,
      processes_after_wait: waited,
      scheduled_task: task,
      forced_stop: forced,
      note: "Long-term memory, strategy artifacts, runs, lessons, and inbox files were not removed."
    };
  }

  if (selectedAction === "turn_on") {
    const wasOff = selectedPreviousMode === "off";
    const reset = wasOff ? resetRuntimeForFreshStart() : { skipped: true, reason: "agent was already on; fresh reset is only applied when turning on from off" };
    const start = wasOff
      ? ensureResidentLoopRunning("Agent was turned on for a fresh work session.")
      : { skipped: true, reason: "agent was already on" };
    return {
      action: selectedAction,
      process_control_required: wasOff,
      fresh_start: reset,
      resident_loop: start,
      processes_after_start: autonomousLoopPids(),
      note: "Fresh start resets runtime counters/temp build state only; long-term memory and durable research artifacts are preserved."
    };
  }

  throw new Error(`Unsupported control action: ${selectedAction}`);
}
