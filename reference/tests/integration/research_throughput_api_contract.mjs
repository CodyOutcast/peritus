import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

const root = fs.mkdtempSync(path.join(os.tmpdir(), "tiro-throughput-api-"));
const port = 30000 + Math.floor(Math.random() * 1000);
const token = "throughput-test-token-000000000000";
const logDir = path.join(root, "logs", "autonomous_loop");
fs.mkdirSync(logDir, { recursive: true });
fs.mkdirSync(path.join(root, "control"), { recursive: true });
fs.writeFileSync(path.join(root, "control", "agent_state.json"), JSON.stringify({ mode: "off" }));
const base = Date.now() - 5 * 60 * 1000;
const rows = [];
function addCandidate(i, outcome) {
  const at = new Date(base + i * 2000).toISOString();
  rows.push({ at, event: "candidate.generated", strategy_id: `S${i}`, variant_id: `S${i}-V1` });
  rows.push({ at: new Date(base + i * 2000 + 500).toISOString(), event: outcome, strategy_id: `S${i}`, variant_id: `S${i}-V1`, broad_outcome: "rejected" });
  rows.push({ at, event: "work_item.completed", kind: "health_audit" });
}
function writeLogs() {
  const groups = new Map();
  for (const row of rows) {
    const day = row.at.slice(0, 10).replaceAll("-", "");
    groups.set(day, [...(groups.get(day) || []), row]);
  }
  for (const [day, entries] of groups) fs.writeFileSync(path.join(logDir, `${day}.jsonl`), entries.map(JSON.stringify).join("\n") + "\n");
}
for (let i = 0; i < 20; i++) addCandidate(i, "candidate.terminal_failed");
writeLogs();
const child = spawn(process.execPath, ["services/management_api/server.mjs"], {
  env: { ...process.env, TIRO_LOCAL_WORK_ROOT: root, TIRO_DOTENV_PATH: path.join(root, "absent.env"), POSTGRES_DSN: "", TIRO_AGENT_PROCESS_CONTROL_ENABLED: "false", TIRO_MANAGEMENT_PORT: String(port), TIRO_MANAGEMENT_TOKEN: token },
  stdio: "ignore"
});
try {
  let ready = false;
  for (let i = 0; i < 50; i++) {
    try { ready = (await fetch(`http://127.0.0.1:${port}/healthz`)).ok; } catch {}
    if (ready) break;
    await sleep(100);
  }
  assert.equal(ready, true);
  const summary = async () => {
    const response = await fetch(`http://127.0.0.1:${port}/api/agent/work-summary?window_hours=24&cadence_hours=12&refresh=true&limit=1`, { headers: { Authorization: `Bearer ${token}` } });
    assert.equal(response.status, 200);
    return response.json();
  };
  const degraded = await summary();
  assert.equal(degraded.operational_health.throughput_status, "degraded");
  assert.equal(degraded.operator_fix_brief.items.filter((item) => item.title === "Source pipeline is losing research throughput").length, 1);
  for (let i = 20; i < 30; i++) addCandidate(i, "cycle.completed");
  writeLogs();
  const healthy = await summary();
  assert.equal(healthy.operational_health.source_pipeline_status, "normal");
  assert.ok(!healthy.operator_fix_brief?.items.some((item) => item.title === "Source pipeline is losing research throughput"));
  let tick = base + 100000;
  const add = entry => rows.push({ at: new Date(tick += 1000).toISOString(), ...entry });
  for (let i = 0; i < 3; i++) {
    add({ event: "work_item.started", work_item_id: `refine-${i}`, kind: "rejected_near_miss_refinement", strategy_id: "RS", condition_id: `RC${i}` });
    add({ event: "work_item.failed", work_item_id: `refine-${i}`, kind: "rejected_near_miss_refinement", message: "Incomplete EA" });
  }
  for (let i = 0; i < 2; i++) add({ event: "condition.final_reoptimization_failed", condition_id: "EUR", strategy_id: "RS", message: "strategy.update_condition failed: unique constraint 23505" });
  writeLogs();
  const operationallyDegraded = await summary();
  assert.equal(operationallyDegraded.operational_health.throughput_status, "degraded");
  assert.equal(operationallyDegraded.operational_health.refinement_failed_attempts, 3);
  assert.equal(operationallyDegraded.operational_health.storage_unresolved_attempts, 2);
  assert.deepEqual(operationallyDegraded.operational_health.storage_unresolved_condition_ids, ["EUR"]);
  assert.match(operationallyDegraded.headline, /research throughput is degraded/);
  assert.match(operationallyDegraded.summary, /3 of 3 settled work item\(s\) failed/);
  assert.equal(operationallyDegraded.problems.length, 1);
  assert.ok(operationallyDegraded.operator_fix_brief.items.some(item => item.title === "Refinement failures are losing research throughput"), "The display limit cannot hide a throughput blocker from the fix brief.");
  add({ event: "condition.final_reoptimization_completed", condition_id: "EUR", strategy_id: "RS" });
  for (let i = 3; i < 8; i++) add({ event: "work_item.completed", work_item_id: `refine-${i}`, kind: "rejected_near_miss_refinement" });
  writeLogs();
  const operationallyRecovered = await summary();
  assert.equal(operationallyRecovered.operational_health.storage_unresolved_attempts, 0);
  assert.equal(operationallyRecovered.operational_health.refinement_pipeline_status, "recovered_degradation");
  assert.equal(operationallyRecovered.operational_health.throughput_status, "normal");
  console.log(JSON.stringify({ ok: true, http_degradation_alert: true, http_recovery_clears_alert: true, storage_and_refinement_visible: true, display_limit_preserves_health: true }));
} finally {
  child.kill();
  await new Promise((resolve) => child.once("close", resolve));
  assert.ok(path.resolve(root).startsWith(path.resolve(os.tmpdir()) + path.sep));
  fs.rmSync(root, { recursive: true, force: true });
}
