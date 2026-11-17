import assert from "node:assert/strict";
import { researchOperationalHealth, researchOperationalProblems } from "../../services/research_operational_health.mjs";

const rows = [];
let tick = Date.parse("2026-10-14T00:00:00Z");
const add = row => rows.push({ at: new Date(tick += 60000).toISOString(), ...row });
const finishRefinement = (id, failed) => {
  add({ event: "work_item.started", work_item_id: id, kind: "rejected_near_miss_refinement", strategy_id: `S${id}`, condition_id: `C${id}` });
  add({ event: failed ? "work_item.failed" : "work_item.completed", work_item_id: id, kind: "rejected_near_miss_refinement", message: failed ? "Incomplete EA" : undefined });
};
for (let i = 0; i < 4; i++) finishRefinement(String(i), i < 3);
for (let i = 0; i < 2; i++) {
  add({ event: "work_item.started", work_item_id: `storage${i}`, kind: "condition_final_reoptimization", condition_id: "EUR", strategy_id: "S", pid: 1 });
  add({ event: "condition.final_reoptimization_failed", condition_id: "EUR", strategy_id: "S", message: "strategy.update_condition failed: duplicate key 23505", pid: 1 });
  add({ event: "work_item.failed", work_item_id: `storage${i}`, kind: "condition_final_reoptimization", message: "strategy.update_condition failed: duplicate key 23505" });
}
add({ event: "loop.boot", pid: 2 });
add({ event: "condition.final_reoptimization_completed", condition_id: "JPY", strategy_id: "S", pid: 2 });
add({ event: "work_item.completed", work_item_id: "health", kind: "health_audit" });
const degraded = researchOperationalHealth(rows);
assert.equal(degraded.research_operational_status, "degraded");
assert.equal(degraded.storage_failed_attempts, 2, "Propagated failure must not double count the attempt.");
assert.equal(degraded.storage_unresolved_attempts, 2, "Unrelated success and worker restart cannot clear a condition failure.");
assert.equal(degraded.refinement_failure_pct, 75);
assert.equal(degraded.refinement_lost_minutes, 3);
assert.deepEqual(degraded.storage_unresolved_condition_ids, ["EUR"]);
assert.equal(researchOperationalProblems(degraded).length, 2);
add({ event: "condition.final_reoptimization_completed", condition_id: "EUR", strategy_id: "S", pid: 2 });
for (let i = 4; i < 9; i++) finishRefinement(String(i), false);
const recovered = researchOperationalHealth([...rows].reverse());
assert.equal(recovered.storage_unresolved_attempts, 0);
assert.equal(recovered.storage_failed_attempts, 2, "Recovered errors remain measurable window losses.");
assert.equal(recovered.refinement_pipeline_status, "recovered_degradation");
assert.equal(researchOperationalProblems(recovered).length, 0);
finishRefinement("9", true);
assert.equal(researchOperationalHealth(rows).refinement_pipeline_status, "degraded");
assert.equal(researchOperationalHealth([]).research_operational_status, "normal");

// Replay the observed V2-parent/V3-sibling failure pattern. Nominal completed
// work, fresh heartbeats and health work must not establish research progress.
const stallRows = [];
const stallStart = Date.parse("2026-11-14T00:00:00Z");
for (let i = 0; i < 12; i++) {
  const at = new Date(stallStart + i * 4 * 60000).toISOString();
  stallRows.push({ at, event: "work_item.started", work_item_id: `skip-${i}`, kind: "rejected_near_miss_refinement", condition_id: "exhausted", strategy_id: "S" });
  stallRows.push({ at, event: "condition.refinement_skipped", condition_id: "exhausted", reason: "refinement_variant_cap_reached" });
  stallRows.push({ at, event: "work_item.completed", work_item_id: `skip-${i}`, kind: "rejected_near_miss_refinement" });
  stallRows.push({ at, event: "cycle.work_selected", productive: true });
  stallRows.push({ at, event: "health_audit.completed", issue_count: 0 });
}
const stallNow = stallStart + 45 * 60000;
const stalled = researchOperationalHealth(stallRows, { nowMs: stallNow });
assert.equal(stalled.progress_status, "stalled");
assert.equal(stalled.research_operational_status, "degraded");
assert.equal(stalled.refinement_skipped_attempts, 12);
assert.equal(stalled.skips_since_research_progress, 12);
assert.equal(researchOperationalProblems(stalled)[0].key, "research_progress_stalled");
assert.deepEqual(stalled.stalled_condition_ids, ["exhausted"]);
assert.equal(researchOperationalHealth(stallRows.slice(0, 5), { nowMs: stallNow }).progress_status, "normal", "One skipped item is not a stalled pipeline");
assert.equal(researchOperationalHealth(stallRows, { nowMs: stallNow + 60 * 60000 }).progress_status, "normal", "Historical skips alone do not accuse a paused worker");
for (const event of ["candidate.idea_generated", "condition.optimization_completed", "condition.forward_test_completed"]) {
  assert.equal(researchOperationalHealth([...stallRows, { at: new Date(stallNow).toISOString(), event }], { nowMs: stallNow }).progress_status,
    "normal", "A real new idea or evaluation resolves the no-progress streak");
}
const falseRecovery = researchOperationalHealth([...rows, ...stallRows], { nowMs: stallNow });
assert.equal(falseRecovery.refinement_pipeline_status, "degraded", "Skipped completions cannot prove refinement recovery");
console.log(JSON.stringify({ ok: true, stage_failures_deduplicated: true, exact_condition_recovery: true, refinement_loss_quantified: true, restart_does_not_hide_failure: true }));

const starvedRows=[];
for(let i=0;i<20;i++){
  const at=new Date(stallStart+i*30*60000).toISOString();
  starvedRows.push({at,event:"cycle.work_selected",work_kind:"rejected_near_miss_refinement"});
  starvedRows.push({at,event:"condition.optimization_completed"});
}
const starvationNow=stallStart+20*30*60000;
const starvation=researchOperationalHealth(starvedRows,{nowMs:starvationNow});
assert.equal(starvation.progress_status,"normal");
assert.equal(starvation.fresh_research_status,"starved","Older successful tests cannot hide fresh-invention starvation");
assert.ok(researchOperationalProblems(starvation).some(p=>p.key==="fresh_research_starved"));
assert.equal(researchOperationalHealth([...starvedRows,{at:new Date(starvationNow).toISOString(),event:"allocator.selected"}],{nowMs:starvationNow}).fresh_research_status,"normal");
