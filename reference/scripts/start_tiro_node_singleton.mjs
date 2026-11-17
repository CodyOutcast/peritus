import { appendFileSync, existsSync, mkdirSync, readFileSync } from "node:fs";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { spawn } from "node:child_process";
import { createConnection } from "node:net";

const args = parseArgs(process.argv.slice(2));
const workspaceRoot = resolve(args.workspaceRoot || args["workspace-root"] || join(import.meta.dirname, ".."));
const scriptPath = resolvePath(args.script || args.scriptPath || args["script-path"]);
const serviceEnv = { ...process.env, ...readEnvFile(args.envFile || args["env-file"]) };
const localWorkRoot = resolve(serviceEnv.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));

if (!scriptPath) {
  logEvent({ ok: false, error: "missing_script_path" });
  process.exit(2);
}

const service = serviceName(scriptPath);
if (service === "management_api" && await managementApiRunning()) {
  logEvent({ ok: true, skipped: true, service, reason: "management_api_port_already_listening" });
  process.exit(0);
}

if (service === "website_api" && await websiteApiRunning()) {
  logEvent({ ok: true, skipped: true, service, reason: "website_api_port_already_listening" });
  process.exit(0);
}

if (service === "autonomous_loop" && autonomousLoopRunning()) {
  logEvent({ ok: true, skipped: true, service, reason: "autonomous_loop_already_running" });
  process.exit(0);
}

const child = spawn(process.execPath, [scriptPath], {
  cwd: workspaceRoot,
  detached: true,
  windowsHide: true,
  stdio: "ignore",
  env: {
    ...serviceEnv,
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: localWorkRoot
  }
});
child.unref();

logEvent({ ok: true, skipped: false, service, spawned_pid: child.pid, script: scriptPath });
process.exit(0);

function parseArgs(argv) {
  const parsed = {};
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (!arg.startsWith("--")) continue;
    const key = arg.slice(2);
    const next = argv[index + 1];
    if (next && !next.startsWith("--")) {
      parsed[key] = next;
      index += 1;
    } else {
      parsed[key] = true;
    }
  }
  return parsed;
}

function resolvePath(value) {
  if (!value) return null;
  return isAbsolute(value) ? resolve(value) : resolve(workspaceRoot, value);
}

function serviceName(path) {
  const normalized = path.replaceAll("\\", "/").toLowerCase();
  if (normalized.endsWith("/services/management_api/server.mjs")) return "management_api";
  if (normalized.endsWith("/services/website_api/server.mjs")) return "website_api";
  if (normalized.endsWith("/services/autonomous_loop/runner.mjs")) return "autonomous_loop";
  return "node_service";
}

async function managementApiRunning() {
  const port = Number(serviceEnv.TIRO_MANAGEMENT_PORT || dotEnvValue("TIRO_MANAGEMENT_PORT") || 18888);
  if (!Number.isInteger(port) || port <= 0) return false;
  return tcpPortListening(port);
}

async function websiteApiRunning() {
  const port = Number(serviceEnv.TIRO_WEBSITE_PORT || 18889);
  if (!Number.isInteger(port) || port <= 0) return false;
  return tcpPortListening(port);
}

function autonomousLoopRunning() {
  const lockPath = join(localWorkRoot, "control", "autonomous_loop.lock");
  const heartbeatPath = join(localWorkRoot, "control", "autonomous_loop_heartbeat.json");
  const lockPid = jsonPid(lockPath);
  if (loopProcessAlive(lockPid)) return true;
  const heartbeat = readJson(heartbeatPath);
  const heartbeatAgeMs = Date.now() - Date.parse(heartbeat?.checked_at || "");
  const heartbeatFresh = Number.isFinite(heartbeatAgeMs) && heartbeatAgeMs < 10 * 60 * 1000;
  return heartbeatFresh && loopProcessAlive(Number(heartbeat?.pid));
}

function jsonPid(path) {
  const pid = Number(readJson(path)?.pid);
  return Number.isInteger(pid) ? pid : 0;
}

function readJson(path) {
  try {
    if (!existsSync(path)) return null;
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return null;
  }
}

function readEnvFile(value) {
  if (!value) return {};
  const path = isAbsolute(value) ? resolve(value) : resolve(workspaceRoot, value);
  if (!existsSync(path)) throw new Error(`Service environment file not found: ${path}`);
  const parsed = {};
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const match = line.match(/^\s*([A-Z][A-Z0-9_]*)\s*=\s*(.*?)\s*$/);
    if (!match || match[1] in process.env) continue;
    parsed[match[1]] = match[2].trim().replace(/^['"]|['"]$/g, "");
  }
  return parsed;
}

function loopProcessAlive(pid) {
  return Number.isInteger(pid) && pid > 0 && processAlive(pid);
}

function processAlive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

function tcpPortListening(port) {
  return new Promise((resolveProbe) => {
    const socket = createConnection({ host: "127.0.0.1", port });
    let settled = false;
    const finish = (listening) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      socket.destroy();
      resolveProbe(listening);
    };
    const timer = setTimeout(() => finish(false), 3000);
    socket.once("connect", () => finish(true));
    socket.once("error", () => finish(false));
  });
}

function dotEnvValue(name) {
  const envPath = join(workspaceRoot, ".env");
  if (!existsSync(envPath)) return null;
  const pattern = new RegExp(`^\\s*${escapeRegExp(name)}\\s*=\\s*(.+?)\\s*$`);
  for (const line of readFileSync(envPath, "utf8").split(/\r?\n/)) {
    const match = line.match(pattern);
    if (match) return match[1].trim().replace(/^['"]|['"]$/g, "");
  }
  return null;
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function logEvent(payload) {
  const at = new Date();
  const day = at.toISOString().slice(0, 10).replace(/-/g, "");
  const logPath = join(localWorkRoot, "logs", "scheduled_task_wrapper", `${day}.jsonl`);
  try {
    mkdirSync(dirname(logPath), { recursive: true });
    appendFileSync(logPath, `${JSON.stringify({ at: at.toISOString(), ...payload })}\n`);
  } catch {
    // Task wrapper logging must never block supervision.
  }
}
