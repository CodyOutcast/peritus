import { appendFileSync, mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const localWorkRoot = mkdtempSync(join(tmpdir(), "tiro-health-failure-contract-"));
const runnerPid = 424242;
const now = new Date();
const day = [
  now.getUTCFullYear(),
  String(now.getUTCMonth() + 1).padStart(2, "0"),
  String(now.getUTCDate()).padStart(2, "0")
].join("");

mkdirSync(join(localWorkRoot, "control"), { recursive: true });
mkdirSync(join(localWorkRoot, "logs", "autonomous_loop"), { recursive: true });
writeFileSync(join(localWorkRoot, "control", "autonomous_loop_heartbeat.json"), JSON.stringify({
  ok: true,
  pid: runnerPid,
  checked_at: now.toISOString(),
  phase: "sleeping",
  status: "started"
}, null, 2));
writeFileSync(join(localWorkRoot, "logs", "autonomous_loop", `${day}.jsonl`), [
  ...[1, 2, 3].map((offset) => ({
    at: new Date(now.getTime() - offset * 60 * 1000).toISOString(),
    pid: runnerPid,
    event: "cycle.failed",
    message: "synthetic repeated failure"
  })),
  ...[4, 5, 6].map((offset) => ({
    at: new Date(now.getTime() - offset * 60 * 1000).toISOString(),
    pid: runnerPid,
    event: "tool.call",
    tool: "mt5.run_test",
    ok: false,
    failure_reason: "synthetic interactive session unavailable"
  }))
].map((row) => JSON.stringify(row)).join("\n") + "\n");

const client = new Client({ name: "tiro-health-failure-contract", version: "0.1.0" });
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    POSTGRES_DSN: "",
    TIRO_DOTENV_PATH: join(localWorkRoot, "absent.env"),
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: localWorkRoot
  }
});

try {
  await client.connect(transport);
  const result = await client.callTool({
    name: "system.health_audit",
    arguments: {
      deep: false,
      work_item_stale_seconds: 7200,
      tool_progress_stale_seconds: 1800
    }
  });
  const text = result.content.find((part) => part.type === "text")?.text;
  const payload = text ? JSON.parse(text) : null;
  const repeated = payload?.data?.issues?.find((issue) => issue.title === "Repeated autonomous cycle failures");
  const repeatedMt5 = payload?.data?.issues?.find((issue) => issue.title === "Repeated unresolved MT5 run failures");
  if (!payload?.ok || !repeated || !repeatedMt5 || payload.data.recent_cycle_failures?.count !== 3 || payload.data.recent_mt5_failures?.count !== 3) {
    throw new Error(`Health audit did not detect repeated current-runner failures: ${text}`);
  }
  appendFileSync(join(localWorkRoot, "logs", "autonomous_loop", `${day}.jsonl`), `${JSON.stringify({
    at: new Date(now.getTime() + 1000).toISOString(),
    pid: runnerPid,
    event: "tool.call",
    tool: "mt5.run_test",
    ok: true
  })}\n`);
  const recoveredResult = await client.callTool({
    name: "system.health_audit",
    arguments: {
      deep: false,
      work_item_stale_seconds: 7200,
      tool_progress_stale_seconds: 1800
    }
  });
  const recoveredText = recoveredResult.content.find((part) => part.type === "text")?.text;
  const recoveredPayload = recoveredText ? JSON.parse(recoveredText) : null;
  const staleMt5Issue = recoveredPayload?.data?.issues?.find((issue) => /MT5 run failure/.test(issue.title));
  if (recoveredPayload?.data?.recent_mt5_failures?.count !== 0 || staleMt5Issue) {
    throw new Error(`Health audit did not clear MT5 failures after a later successful run: ${recoveredText}`);
  }
  const operationalRows = [];
  let tick = now.getTime() - 30 * 60 * 1000;
  const add = entry => operationalRows.push({ at: new Date(tick += 1000).toISOString(), pid: runnerPid - 1, ...entry });
  for (let i = 0; i < 3; i++) {
    add({ event: "work_item.started", work_item_id: `refine-${i}`, kind: "rejected_near_miss_refinement", strategy_id: "S", condition_id: `RC${i}` });
    add({ event: "work_item.failed", work_item_id: `refine-${i}`, kind: "rejected_near_miss_refinement", message: "Incomplete EA" });
  }
  for (let i = 0; i < 2; i++) add({ event: "condition.final_reoptimization_failed", condition_id: "EUR", strategy_id: "S", message: "strategy.update_condition failed: unique constraint 23505" });
  appendFileSync(join(localWorkRoot, "logs", "autonomous_loop", `${day}.jsonl`), operationalRows.map(JSON.stringify).join("\n") + "\n");
  const operationalResult = await client.callTool({ name: "system.health_audit", arguments: { deep: false } });
  const operationalPayload = JSON.parse(operationalResult.content.find(part => part.type === "text").text);
  if (operationalPayload.data.research_operational_health.refinement_failed_attempts !== 3
    || operationalPayload.data.research_operational_health.storage_unresolved_attempts !== 2
    || !operationalPayload.data.issues.some(issue => issue.title === "Refinement failures are losing research throughput")
    || !operationalPayload.data.issues.some(issue => issue.title === "Research result storage is failing")) {
    throw new Error("Basic health audit must detect storage/refinement losses even from the previous worker PID.");
  }
  const skipRows = [];
  for (let i = 0; i < 12; i++) {
    const at = new Date(now.getTime() - (48 - i * 4) * 60000).toISOString();
    skipRows.push({ at, pid: runnerPid - 1, event: "condition.refinement_skipped", condition_id: "exhausted", reason: "refinement_variant_cap_reached" });
    skipRows.push({ at, pid: runnerPid - 1, event: "cycle.work_selected", productive: true });
  }
  appendFileSync(join(localWorkRoot, "logs", "autonomous_loop", `${day}.jsonl`), skipRows.map(JSON.stringify).join("\n") + "\n");
  const stalledResult = await client.callTool({ name: "system.health_audit", arguments: { deep: false } });
  const stalledPayload = JSON.parse(stalledResult.content.find(part => part.type === "text").text);
  if (stalledPayload.data.research_operational_health.progress_status !== "stalled"
    || !stalledPayload.data.issues.some(issue => issue.title === "Research is cycling without progress" && issue.severity === "error")) {
    throw new Error("Health audit must detect skipped-work starvation across worker restarts.");
  }
  const starvedRows=Array.from({length:20},(_,i)=>[
    {at:new Date(now.getTime()-(9.5-i*0.5)*3600000).toISOString(),event:"cycle.work_selected",work_kind:"rejected_near_miss_refinement"},
    {at:new Date(now.getTime()-(9.5-i*0.5)*3600000).toISOString(),event:"condition.optimization_completed"}
  ]).flat();
  appendFileSync(join(localWorkRoot,"logs","autonomous_loop",`${day}.jsonl`),starvedRows.map(JSON.stringify).join("\n")+"\n");
  const starvedResult=await client.callTool({name:"system.health_audit",arguments:{deep:false}});
  const starvedPayload=JSON.parse(starvedResult.content.find(part=>part.type==="text").text);
  if(!starvedPayload.data.issues.some(issue=>issue.title==="Fresh invention is being starved by refinements"&&issue.severity==="error"))
    throw new Error("Successful older tests must not conceal invention starvation.");
  console.log(JSON.stringify({
    ok: true,
    detected_failures: payload.data.recent_cycle_failures.count,
    detected_mt5_failures: payload.data.recent_mt5_failures.count,
    cleared_after_success: true,
    research_failures_survive_restart: true,
    severity: repeated.severity
  }, null, 2));
} finally {
  await client.close();
  rmSync(localWorkRoot, { recursive: true, force: true });
}
