import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync } from "node:fs";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { execFileSync, spawn } from "node:child_process";
import { createConnection } from "node:net";

const args = parseArgs(process.argv.slice(2));
const workspaceRoot = resolve(args.workspaceRoot || args["workspace-root"] || join(import.meta.dirname, ".."));
const gatewayCommand = resolvePath(args.gatewayCommand || args["gateway-command"]);
const gatewayPort = Number(args.port || process.env.OPENCLAW_GATEWAY_PORT || 18789);
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));

if (!gatewayCommand || !existsSync(gatewayCommand)) {
  logEvent({ ok: false, service: "openclaw_gateway", error: "missing_gateway_command", gateway_command: gatewayCommand });
  process.exit(2);
}
if (!Number.isInteger(gatewayPort) || gatewayPort <= 0 || gatewayPort > 65535) {
  logEvent({ ok: false, service: "openclaw_gateway", error: "invalid_gateway_port", gateway_port: gatewayPort });
  process.exit(2);
}

if (await tcpPortListening(gatewayPort)) {
  logEvent({ ok: true, skipped: true, service: "openclaw_gateway", reason: "gateway_port_already_listening", gateway_port: gatewayPort });
  process.exit(0);
}

const existingGateway = gatewayLockSnapshot();
if (existingGateway?.alive && existingGateway.age_seconds < 5 * 60) {
  logEvent({
    ok: true,
    skipped: true,
    service: "openclaw_gateway",
    reason: "gateway_start_in_progress",
    gateway_port: gatewayPort,
    existing_pid: existingGateway.pid,
    existing_age_seconds: existingGateway.age_seconds
  });
  process.exit(0);
}

if (existingGateway?.alive) {
  if (!gatewayOwnerCommandVerified(existingGateway.pid)) {
    logEvent({
      ok: false,
      service: "openclaw_gateway",
      error: "unhealthy_gateway_owner_unverified",
      gateway_port: gatewayPort,
      existing_pid: existingGateway.pid,
      existing_age_seconds: existingGateway.age_seconds
    });
    process.exit(1);
  }
  try {
    process.kill(existingGateway.pid);
    logEvent({
      ok: true,
      service: "openclaw_gateway",
      action: "terminated_unhealthy_gateway",
      gateway_port: gatewayPort,
      terminated_pid: existingGateway.pid,
      existing_age_seconds: existingGateway.age_seconds
    });
    await new Promise((resolveWait) => setTimeout(resolveWait, 1000));
  } catch (error) {
    logEvent({
      ok: false,
      service: "openclaw_gateway",
      error: "failed_to_terminate_unhealthy_gateway",
      gateway_port: gatewayPort,
      existing_pid: existingGateway.pid,
      detail: String(error?.message || error)
    });
    process.exit(1);
  }
}

const child = spawn(gatewayCommand, [], {
  cwd: workspaceRoot,
  detached: true,
  windowsHide: true,
  stdio: "ignore",
  shell: true,
  env: process.env
});
child.unref();

logEvent({
  ok: true,
  skipped: false,
  service: "openclaw_gateway",
  spawned_pid: child.pid,
  gateway_command: gatewayCommand,
  gateway_port: gatewayPort
});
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

function gatewayLockSnapshot() {
  try {
    const tempRoot = process.env.TMPDIR || process.env.TEMP || process.env.TMP;
    if (!tempRoot) return null;
    const lockDir = join(tempRoot, "openclaw");
    const lockPaths = readdirSync(lockDir)
      .filter((name) => /^gateway\.[a-f0-9]+\.lock$/i.test(name))
      .map((name) => join(lockDir, name));
    const locks = lockPaths.map((path) => {
      try {
        return JSON.parse(readFileSync(path, "utf8"));
      } catch {
        return null;
      }
    }).filter(Boolean).sort((a, b) => Date.parse(b.createdAt || "") - Date.parse(a.createdAt || ""));
    const parsed = locks[0];
    if (!parsed) return null;
    const normalizedCreatedAt = Date.parse(parsed.createdAt || "");
    const pid = Number(parsed.pid);
    return {
      pid,
      created_at: parsed.createdAt,
      age_seconds: Number.isFinite(normalizedCreatedAt) ? Math.max(0, Math.round((Date.now() - normalizedCreatedAt) / 1000)) : 0,
      alive: Number.isInteger(pid) && pid > 0 && processAlive(pid)
    };
  } catch {
    return null;
  }
}

function gatewayOwnerCommandVerified(pid) {
  const command = `$process = Get-CimInstance Win32_Process -Filter "ProcessId = ${pid}"; if ($process) { $process.CommandLine }`;
  try {
    const output = execFileSync("powershell.exe", ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command], {
      encoding: "utf8",
      timeout: 5000,
      windowsHide: true
    });
    return /node_modules[\\/]openclaw[\\/]dist[\\/]index\.js\s+gateway(?:\s|$)/i.test(output);
  } catch {
    return false;
  }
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
