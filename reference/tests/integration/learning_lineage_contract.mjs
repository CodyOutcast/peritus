import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  duplicateCheckWithLearningLineage,
  inheritedLearningDuplicateCheck,
  isEmpiricalLearningOutcome,
  learningLineageFromDuplicateCheck,
  learningLineageKey,
  normalizeLearningOutcome
} from "../../services/autonomous_loop/learning_lineage.mjs";
import {
  adoptedLessonProjection,
  authoritativeLessonEvidence,
  completedLessonProjection,
  failedLessonProjection,
  lessonProjectionInputSha256,
  pendingLessonProjection
} from "../../services/lesson_projection_state.mjs";
import {
  lessonProjectionRepairProgressCount,
  mapWithConcurrency,
  markLessonProjectionsPending,
  pendingLessonProjectionMutation,
  withLessonProjectionLock
} from "../../services/lesson_projection_maintenance.mjs";

const runner = readFileSync(resolve("services/autonomous_loop/runner.mjs"), "utf8");
const server = readFileSync(resolve("openclaw/plugins/tiro-tools/server.mjs"), "utf8");
const repair = readFileSync(resolve("scripts/repair_learning_lineage.mjs"), "utf8");
const projectionState = readFileSync(resolve("services/lesson_projection_state.mjs"), "utf8");

const duplicateCheck = {
  policy_version: "v3",
  core_policy_version: "v3_exit_lifecycle_r1",
  match_cohort: "rejected",
  duplicate_alpha_verdict: "not_duplicate",
  adjudication: {
    learning_delta: {
      parent_strategy_id: "STRAT-PARENT",
      evidence_stage: "broad_characterization",
      observed_failure_or_uncertainty: "Profit factor failed the broad gate.",
      changed_component: "primary_exit",
      mechanism_reason: "Exit on thesis invalidation instead of a fixed clock.",
      expected_effect: "Reduce late reversals while retaining valid trends."
    }
  }
};

const original = duplicateCheckWithLearningLineage(duplicateCheck, {
  strategy_id: "STRAT-CHILD",
  variant_id: "STRAT-CHILD-V1"
});
assert.equal(original.gate_executed, true);
assert.deepEqual(original.learning_lineage, {
  version: 1,
  origin_strategy_id: "STRAT-CHILD",
  origin_variant_id: "STRAT-CHILD-V1",
  parent_strategy_id: "STRAT-PARENT",
  match_cohort: "rejected",
  core_policy_version: "v3_exit_lifecycle_r1",
  evidence_stage: "broad_characterization",
  observed_failure_or_uncertainty: "Profit factor failed the broad gate.",
  changed_component: "primary_exit",
  mechanism_reason: "Exit on thesis invalidation instead of a fixed clock.",
  expected_effect: "Reduce late reversals while retaining valid trends."
});

const inherited = inheritedLearningDuplicateCheck(original, {
  strategy_id: "STRAT-CHILD",
  parent_variant_id: "STRAT-CHILD-V1"
});
assert.deepEqual(inherited.learning_lineage, original.learning_lineage);
assert.equal(inherited.gate_executed, false);
assert.equal(inherited.inherited, true);
assert.equal(inherited.inherited_from_variant_id, "STRAT-CHILD-V1");
assert.equal(Object.hasOwn(inherited, "duplicate_alpha_verdict"), false);
assert.equal(
  learningLineageKey(inherited.learning_lineage),
  "STRAT-CHILD|STRAT-CHILD-V1|STRAT-PARENT"
);

assert.equal(
  learningLineageFromDuplicateCheck({
    adjudication: { learning_delta: { parent_strategy_id: "incomplete" } }
  }, { strategy_id: "S", variant_id: "V" }),
  null,
  "An incomplete model delta must never become durable causal lineage."
);

assert.deepEqual(normalizeLearningOutcome({
  experiment_id: "learning-1",
  tested_strategy_id: "STRAT-CHILD",
  tested_variant_id: "STRAT-CHILD-V1",
  condition_id: "condition-1",
  terminal_stage: "forward_test",
  result: "rejected",
  near_miss: true,
  reason: "Forward PF missed the gate."
}), {
  version: 1,
  experiment_id: "learning-1",
  tested_strategy_id: "STRAT-CHILD",
  tested_variant_id: "STRAT-CHILD-V1",
  condition_id: "condition-1",
  terminal_stage: "forward_test",
  result: "rejected",
  near_miss: true,
  reason: "Forward PF missed the gate."
});

assert.equal(isEmpiricalLearningOutcome({
  stage: "optimization",
  metrics: { profit_factor: 1.05, trade_count: 500 }
}), true);
assert.equal(isEmpiricalLearningOutcome({
  stage: "source_reverification",
  metrics: { profit_factor: 1.05, trade_count: 500 }
}), false);
assert.equal(isEmpiricalLearningOutcome({
  stage: "final_reoptimization",
  metrics: {}
}), false);

const projectionInput = {
  lesson_id: "lesson-idempotent",
  strategy_id: "STRAT-CHILD",
  variant_id: "STRAT-CHILD-V1",
  text: "Observed empirical result.",
  tags: ["learning_delta_outcome"],
  alpha_signature: { timeframe: "H1", asset: "EURUSD" },
  similar_strategy_ids: ["STRAT-PARENT"],
  confidence: "observed_once",
  evidence: { reason: "PF gate", observed_metrics: { trade_count: 500, profit_factor: 1.05 } }
};
const firstProjectionHash = lessonProjectionInputSha256(projectionInput);
const managedReplay = {
  ...projectionInput,
  alpha_signature: { asset: "EURUSD", timeframe: "H1" },
  evidence: {
    ...projectionInput.evidence,
    projection: { status: "failed", attempts: 9, input_sha256: firstProjectionHash },
    cos_uri: "cos://derived",
    learning_profile: { guidance_score: 82 },
    embedding_text_sha256: "derived",
    vectorize_mutation_id: "derived"
  }
};
assert.equal(lessonProjectionInputSha256(managedReplay), firstProjectionHash);
assert.deepEqual(authoritativeLessonEvidence(managedReplay.evidence), projectionInput.evidence);
const pendingProjection = pendingLessonProjection({}, firstProjectionHash, null, "2026-08-11T00:00:00.000Z");
assert.equal(pendingProjection.current, false);
assert.equal(pendingProjection.projection.status, "pending");
const failedProjection = failedLessonProjection(pendingProjection.projection, "synthetic failure", "2026-08-11T00:01:00.000Z");
assert.equal(failedProjection.status, "failed");
assert.equal(failedProjection.attempts, 1);
const completedProjection = completedLessonProjection(failedProjection, "2026-08-11T00:02:00.000Z");
assert.equal(completedProjection.status, "completed");
assert.equal(completedProjection.attempts, 2);
assert.equal(Object.hasOwn(completedProjection, "last_error"), false);
assert.equal(
  pendingLessonProjection(completedProjection, firstProjectionHash, "lesson-idempotent", "2026-08-11T00:03:00.000Z").current,
  true
);
const maintenanceRow = {
  lesson_id: projectionInput.lesson_id,
  strategy_id: projectionInput.strategy_id,
  variant_id: projectionInput.variant_id,
  text: projectionInput.text,
  tags_json: projectionInput.tags,
  alpha_signature_json: { ...projectionInput.alpha_signature, family: "reclassified" },
  similar_strategy_ids_json: projectionInput.similar_strategy_ids,
  confidence: projectionInput.confidence,
  evidence_json: managedReplay.evidence,
  derived_evidence: { learning_profile: { family: "reclassified" } }
};
const maintenanceMutation = pendingLessonProjectionMutation(maintenanceRow, {
  at: "2026-08-11T00:04:00.000Z"
});
assert.equal(maintenanceMutation.evidence_json.projection.status, "pending");
assert.equal(maintenanceMutation.evidence_json.learning_profile.family, "reclassified");
assert.equal(Object.hasOwn(maintenanceMutation.evidence_json, "cos_uri"), false);
assert.equal(Object.hasOwn(maintenanceMutation.evidence_json, "embedding_text_sha256"), false);
assert.notEqual(maintenanceMutation.input_sha256, firstProjectionHash);
const invalidationQueries = [];
const invalidation = await markLessonProjectionsPending({
  async query(sql, params) {
    invalidationQueries.push({ sql: String(sql), mutations: JSON.parse(params[0]) });
    return { rowCount: 1 };
  }
}, [maintenanceRow], { at: "2026-08-11T00:04:00.000Z" });
assert.equal(invalidation.updated, 1);
assert.match(invalidationQueries[0].sql, /SET vectorize_id = NULL/);
assert.equal(invalidationQueries[0].mutations[0].evidence_json.projection.status, "pending");
assert.deepEqual(
  adoptedLessonProjection(firstProjectionHash, "2026-08-11T00:05:00.000Z"),
  {
    status: "completed",
    input_sha256: firstProjectionHash,
    attempts: 0,
    completed_at: "2026-08-11T00:05:00.000Z",
    adopted_existing_at: "2026-08-11T00:05:00.000Z"
  }
);

let activeProjectionWorkers = 0;
let maximumProjectionWorkers = 0;
const projectionWorkerInputs = Array.from({ length: 8 }, (_, index) => index + 1);
const boundedProjectionResults = await mapWithConcurrency(projectionWorkerInputs, 4, async (value, unexpectedIndex) => {
  assert.equal(unexpectedIndex, undefined, "The mapper must not receive an accidental optional-client argument.");
  activeProjectionWorkers += 1;
  maximumProjectionWorkers = Math.max(maximumProjectionWorkers, activeProjectionWorkers);
  await new Promise((resolveDelay) => setTimeout(resolveDelay, 5));
  activeProjectionWorkers -= 1;
  return value * 2;
});
assert.deepEqual(boundedProjectionResults, projectionWorkerInputs.map((value) => value * 2));
assert.equal(maximumProjectionWorkers, 4, "Independent lesson repairs should use bounded concurrency without changing result order.");
let projectionLocked = false;
let releaseFirstProjection;
let firstProjectionEntered;
const firstEntered = new Promise((resolveEntered) => { firstProjectionEntered = resolveEntered; });
const releaseFirst = new Promise((resolveRelease) => { releaseFirstProjection = resolveRelease; });
const lockEvents = [];
const lockClient = {
  async query(sql) {
    if (String(sql).includes("pg_try_advisory_lock")) {
      if (projectionLocked) return { rows: [{ acquired: false }] };
      projectionLocked = true;
      return { rows: [{ acquired: true }] };
    }
    if (String(sql).includes("pg_advisory_unlock")) {
      projectionLocked = false;
      lockEvents.push("unlocked");
      return { rows: [{ released: true }] };
    }
    throw new Error(`Unexpected lock query: ${sql}`);
  }
};
const firstWorker = withLessonProjectionLock(lockClient, projectionInput.lesson_id, async () => {
  lockEvents.push("first_started");
  firstProjectionEntered();
  await releaseFirst;
  lockEvents.push("first_finished");
  return "first";
});
await firstEntered;
const secondWorker = await withLessonProjectionLock(lockClient, projectionInput.lesson_id, async () => {
  lockEvents.push("second_started");
  return "second";
});
assert.equal(secondWorker.acquired, false);
releaseFirstProjection();
assert.deepEqual(await firstWorker, { acquired: true, value: "first" });
assert.deepEqual(lockEvents, ["first_started", "first_finished", "unlocked"]);
assert.deepEqual(
  [
    { completed: 0, adopted_existing_projection: 200 },
    { completed: 0, adopted_existing_projection: 200 },
    { completed: 0, adopted_existing_projection: 35 }
  ].map(lessonProjectionRepairProgressCount),
  [200, 200, 35],
  "Adoption-only catalog batches must remain progress and cannot trip the no-completion guard."
);

assert.ok(
  runner.includes("candidateWithInheritedLearningLineage(candidate, parentVariantId)")
    && runner.includes("duplicateCheckWithLearningLineage(duplicate")
    && runner.includes("gate_executed: false") === false
    && !runner.includes("writeConditionEvaluationLesson")
    && runner.includes('stage: "broad_characterization"')
    && runner.includes('stage: "forward_test"')
    && runner.includes('stage: "final_reoptimization"')
    && runner.match(/"strategy\.record_condition"/g)?.length === 1
    && runner.includes("const recorded = await recordBroadScoutResult(client, loopConfig, expandedCandidate"),
  "The runner must centralize lineage inheritance and route every scout and terminal evaluation through the server-owned condition boundary."
);

assert.ok(
  runner.includes("!learningLineageFromDuplicateCheck(duplicate || candidate.duplicate_alpha_check")
    && runner.includes("(duplicate || candidate.duplicate_alpha_check)?.duplicate_alpha_verdict"),
  "Refinement evaluations must honor inherited causal lineage instead of writing redundant generic broad-reject lessons."
);

assert.ok(
  runner.includes("learning_lineage: match.learning_profile?.learning_lineage || null")
    && runner.includes("learning_outcome: match.learning_profile?.learning_outcome || null")
    && runner.includes('any_tags: ["learning_delta_outcome", "near_miss", "broad_characterization", "research_plan_summary"]')
    && runner.includes("diversifiedMemoryGuidance([...research, ...guidance.filter(item => !protectedIds.has(item.id))], 8, 2)")
    && runner.includes("do not generalize across conditions without evidence")
    && runner.includes("prior_learning_outcome"),
  "Generation and adjudication must consume structured outcomes while bounding repeated lineage evidence."
);

assert.ok(
  server.includes('tags.includes("learning_delta_outcome")')
    && server.includes('type === "learning_delta_outcome"')
    && server.includes("learning_experiment_id")
    && server.includes("latest_learning_outcome AS")
    && server.includes("prior_learning_lineage")
    && server.includes("prior_learning_outcome")
    && server.includes("learning_outcome_coverage_gap_count")
    && server.includes("dbWriteConditionEvaluationLesson")
    && server.includes("withDbTransaction")
    && server.includes("dbUpsertAuthoritativeLesson")
    && projectionState.includes('status: "pending"')
    && server.includes("projectAuthoritativeLesson")
    && server.includes("repairPendingLessonProjections")
    && server.includes("lesson_projection_unmanaged_count")
    && server.includes("adopted_unmanaged"),
  "Condition transitions, causal outcomes, projection recovery, and normal health coverage must be server-owned."
);

const writeLessonStart = server.indexOf('"memory.write_lesson"');
const writeLessonEnd = server.indexOf('"memory.rebuild_lesson_profiles"', writeLessonStart);
const writeLesson = server.slice(writeLessonStart, writeLessonEnd);
assert.ok(
  writeLesson.indexOf("withDbTransaction") >= 0
    && writeLesson.indexOf("withDbTransaction") < writeLesson.indexOf("projectAuthoritativeLesson")
    && writeLesson.includes("authoritative_recorded: true")
    && writeLesson.includes("projection_status: projection.status"),
  "memory.write_lesson must commit PostgreSQL before best-effort projections and report projection failure without losing authoritative success."
);

const authoritativeUpsertStart = server.indexOf("async function dbUpsertAuthoritativeLesson");
const authoritativeUpsertEnd = server.indexOf("async function loadLessonForProjection", authoritativeUpsertStart);
const authoritativeUpsert = server.slice(authoritativeUpsertStart, authoritativeUpsertEnd);
assert.ok(
  authoritativeUpsert.indexOf("SELECT strategy_id, variant_id, vectorize_id, evidence_json")
      < authoritativeUpsert.indexOf("lessonProjectionInputSha256")
    && authoritativeUpsert.includes("requestedStrategyId || existing.rows[0]?.strategy_id")
    && authoritativeUpsert.includes("requestedVariantId || existing.rows[0]?.variant_id"),
  "Authoritative lesson replays must hash the foreign keys that PostgreSQL will retain when callers omit them."
);

const upsertNoteStart = server.indexOf('"memory.upsert_note"');
const upsertNoteEnd = server.indexOf('"memory.query"', upsertNoteStart);
const upsertNote = server.slice(upsertNoteStart, upsertNoteEnd);
assert.ok(
  upsertNote.includes("Lesson writes must use memory.write_lesson")
    && !upsertNote.includes("INSERT INTO lesson"),
  "The legacy projection-first note path must not remain as an alternate lesson writer."
);

const transactionStart = server.indexOf("async function withDbTransaction");
const transactionEnd = server.indexOf("async function dbRowExists", transactionStart);
const transactionSource = server.slice(transactionStart, transactionEnd);
const transactionQueries = [];
const transactionClient = {
  async query(sql) {
    transactionQueries.push(String(sql));
    return { rowCount: 0, rows: [] };
  }
};
const withDbTransaction = new Function(
  "withDb",
  `${transactionSource}\nreturn withDbTransaction;`
)(async (fn) => fn(transactionClient));
await assert.rejects(
  withDbTransaction(async () => {
    throw new Error("synthetic authoritative write failure");
  }),
  /synthetic authoritative write failure/
);
assert.deepEqual(transactionQueries, ["BEGIN", "ROLLBACK"]);
transactionQueries.length = 0;
await withDbTransaction(async () => "committed");
assert.deepEqual(transactionQueries, ["BEGIN", "COMMIT"]);

assert.ok(
  server.includes("NULLIF(evidence_json #>> '{projection,last_attempt_at}', '')::timestamptz")
    && server.includes("END NULLS FIRST")
    && server.includes("FOR UPDATE SKIP LOCKED")
    && server.includes('healthIssue("warn", "Lesson projection backlog"'),
  "Projection repair must adopt unmanaged rows, fairly rotate failed rows, and keep a transient backlog visible but non-fatal."
);

assert.ok(
  server.includes("isEmpiricalLearningOutcome")
    && server.includes("empirical_evaluation: evaluation.empirical")
    && repair.includes("terminalEventRequiresLearningOutcome")
    && repair.includes("isEmpiricalLearningOutcome"),
  "Technical terminal events must remain audit evidence without becoming high-guidance causal alpha outcomes or false coverage gaps."
);

assert.ok(
  !runner.includes("learning_delta_reward")
    && !runner.includes("learning_delta_penalty")
    && !runner.includes("learning_saturation"),
  "Causal learning evidence must not introduce allocator rewards, penalties, or saturation workflow changes."
);

assert.ok(
  repair.includes('.includes("Learning experiment against ")'),
  "The repair must recognize causal text written by the live runner without creating perpetual update churn."
);

console.log(JSON.stringify({
  ok: true,
  contract: "learning_lineage",
  checks: {
    immutable_complete_lineage: true,
    honest_inherited_gate_metadata: true,
    factual_terminal_outcomes: true,
    atomic_authoritative_outcomes: true,
    repairable_projections: true,
    retrieval_and_adjudication_consumption: true,
    bounded_guidance_diversity: true,
    deep_health_coverage: true,
    no_allocator_feedback: true
  }
}, null, 2));
