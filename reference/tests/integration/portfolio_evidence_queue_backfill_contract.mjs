import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { spawn } from "node:child_process";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const localWorkRoot = mkdtempSync(join(tmpdir(), "tiro-portfolio-backfill-queue-"));
const queueDir = join(localWorkRoot, "agent_queue");
const controlDir = join(localWorkRoot, "control");
const actionId = `portfolio_backfill_contract_${Date.now()}`;
const actionPath = join(queueDir, `${actionId}.json`);
const strategyId = "MANUAL-ORB_CLASSIC__XAUUSD_M30-F82CE559";
const variantId = `${strategyId}-V1`;

mkdirSync(queueDir, { recursive: true });
mkdirSync(controlDir, { recursive: true });
writeJson(join(controlDir, "agent_state.json"), {
  mode: "running",
  power_state: "on",
  updated_at: new Date().toISOString()
});
writeJson(actionPath, {
  id: actionId,
  intent: "portfolio_evidence_refresh",
  kind: "portfolio_evidence_refresh",
  status: "queued",
  priority: "high",
  strategy_id: strategyId,
  variant_id: variantId,
  source: "contract_test",
  requested_at: new Date().toISOString(),
  created_at: new Date().toISOString(),
  payload: {
    strategy_id: strategyId,
    variant_id: variantId,
    strategy_name: "ORB(Classic)_XAUUSD_M30",
    symbol: "XAUUSD",
    timeframe: "M30",
    source_path: join(localWorkRoot, "intentionally_missing_source.mq5"),
    triggered_by: "portfolio_evidence_queue_backfill_contract"
  }
});

const child = spawn(process.execPath, [join(workspaceRoot, "services", "autonomous_loop", "runner.mjs"), "--once"], {
  cwd: workspaceRoot,
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: join(workspaceRoot, ".env"),
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: localWorkRoot,
    TIRO_AUTONOMOUS_MIN_FREE_MEMORY_GB: "100",
    // This contract exercises the optional historical-artifact reuse path. Production defaults to exact target-date coverage.
    TIRO_AUTONOMOUS_PORTFOLIO_EVIDENCE_REUSE_MAX_AGE_DAYS: "90",
    TIRO_AUTONOMOUS_AUTO_CLEANUP_LOCAL_WORK: "false",
    TIRO_AUTONOMOUS_AUTO_CLEANUP_MT5_PROFILE: "false"
  },
  stdio: ["ignore", "pipe", "pipe"]
});
let stdout = "";
let stderr = "";
child.stdout.on("data", (chunk) => { stdout += chunk.toString(); });
child.stderr.on("data", (chunk) => { stderr += chunk.toString(); });

try {
  const exit = await new Promise((resolveExit, reject) => {
    const timer = setTimeout(() => {
      child.kill();
      reject(new Error(`Queue backfill runner timed out. stdout=${stdout} stderr=${stderr}`));
    }, 180000);
    child.on("close", (code, signal) => {
      clearTimeout(timer);
      resolveExit({ code, signal });
    });
  });
  if (exit.code !== 0) throw new Error(`Queue backfill runner failed: ${JSON.stringify({ exit, stdout, stderr })}`);

  const action = JSON.parse(readFileSync(actionPath, "utf8"));
  if (action.status !== "completed" || action.result_status !== "portfolio_evidence_backfilled") {
    throw new Error(`Queue action was not backfilled: ${JSON.stringify(action, null, 2)}`);
  }
  const logRoot = join(localWorkRoot, "logs", "autonomous_loop");
  const logText = existsSync(logRoot)
    ? readFileSync(join(logRoot, `${new Date().toISOString().slice(0, 10).replaceAll("-", "")}.jsonl`), "utf8")
    : "";
  if (!logText.includes("portfolio_evidence_refresh.backfilled")) {
    throw new Error(`Backfill completion was not logged: ${logText.slice(-2000)}`);
  }
  if (logText.includes("cycle.resource_skipped")) {
    throw new Error("Queue backfill incorrectly waited behind the heavy-work resource guard.");
  }
  console.log(JSON.stringify({
    ok: true,
    action_status: action.status,
    result_status: action.result_status,
    source_run_id: action.run_id,
    source_file_present: existsSync(action.payload.source_path),
    resource_guard_threshold_gb: 100
  }, null, 2));
} finally {
  if (!child.killed && child.exitCode === null) child.kill();
  rmSync(localWorkRoot, { recursive: true, force: true });
}

function writeJson(path, value) {
  writeFileSync(path, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}
