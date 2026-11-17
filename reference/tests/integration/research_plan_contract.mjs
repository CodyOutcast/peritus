import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { createHash } from "node:crypto";
import { STRATEGY_FAMILIES } from "../../services/strategy_family_classifier.mjs";
import { candidateIdeaPromptLimits, completeResponseShape } from "../../services/autonomous_loop/model_prompt_budget.mjs";
import { normalizeResearchPlan, candidateResearchPlan, historicalResearchManifest, createResearchProgress, researchCellKey, startResearchCell, finishResearchCell, eligibleResearchCells, closeUnpromisingFollowups, researchPlanSummary, researchCellDefaults, researchSummaryText } from "../../services/autonomous_loop/research_plan.mjs";
import { selectInitialScoutCells, transferabilityAllowsCell, hasRunnableAgentActionIntent } from "../../services/autonomous_loop/workflow_policy.mjs";

const candidate = { strategy_id: "fixture", variant_id: "fixture-V1", intended_asset: "US500", intended_timeframe: "M15", symbol: "US500", timeframe: "M15", transferability_scope: "condition_specific", source: "verified source", parameter_manifest: { thesis_inputs: ["BaselineBars"], risk_execution_inputs: ["RiskPercent", "StopLossPercent"] }, alpha_signature: { directional_behavior: "long_only" } };
const raw = { thesis: "Cash-open high volatility long-only indices", applicability: { assets: ["US500", "US30", "USTEC"], timeframes: ["M15", "M30"], session_constraints: "US cash open", rationale: "Shared session mechanism on sibling equity indices", timeframe_compatibility: "A 24-hour baseline is 96 M15 bars or 48 M30 bars; opening-range clock boundaries stay fixed" }, initial_conditions: ["US500", "US30", "USTEC"].map(asset => ({ asset, timeframe: "M15", reason: "Independent index representative", parameters: {} })), followup_conditions: [{ asset: "US500", timeframe: "M30", reason: "Nearby horizon with preserved clock baseline", parameters: { BaselineBars: 48 } }] };
const options = { symbols: ["US500", "US30", "USTEC", "EURUSD"], timeframes: ["M15", "M30"], initialCap: 5, followupCap: 5, operatorIdea: { inbox_id: "inbox", title: "Original", thesis: "US stock open volatility", notes: "Only try this for US30, US500, USTEC long only." } };
const plan = normalizeResearchPlan(raw, candidate, options);
candidate.parameter_manifest.research_plan = plan;
assert(plan.thesis.includes(options.operatorIdea.notes));
assert.equal(plan.origin.inbox_id, "inbox");
assert.deepEqual(selectInitialScoutCells({ candidate }).map(researchCellKey), ["US500|M15", "US30|M15", "USTEC|M15"]);
assert.equal(transferabilityAllowsCell(candidate, { asset: "US30", timeframe: "M30" }), true);
assert.equal(transferabilityAllowsCell(candidate, { asset: "EURUSD", timeframe: "M15" }), false);
assert.throws(() => selectInitialScoutCells({ candidate, symbols: ["EURUSD"] }), /conflicts/);
assert.equal(hasRunnableAgentActionIntent("research_plan_continuation"), true);
assert.equal(normalizeResearchPlan(null, candidate), null);
assert.throws(() => normalizeResearchPlan(null, candidate, { required: true }), /require/);
assert.throws(() => normalizeResearchPlan({ ...raw, initial_conditions: raw.initial_conditions.slice(0, 1) }, candidate, options), /independent initial/);
assert.throws(() => normalizeResearchPlan({ ...raw, applicability: { ...raw.applicability, assets: [...raw.applicability.assets, "EURUSD"] } }, candidate, options), /Long-only/);
assert.throws(() => normalizeResearchPlan({ ...raw, applicability: { ...raw.applicability, timeframes: ["H4"] } }, candidate, options), /primary/);
assert.throws(() => normalizeResearchPlan({ ...raw, applicability: { ...raw.applicability, timeframes: ["M15", "M30", "H4"] } }, candidate, options), /unconfigured.*H4.*Use configured markets.*timeframes \[M15, M30\]/);
assert.throws(() => normalizeResearchPlan({ ...raw, applicability: { ...raw.applicability, timeframe_compatibility: "" } }, candidate, options), /compatibility/);
assert.throws(() => normalizeResearchPlan({ ...raw, initial_conditions: [raw.initial_conditions[0], raw.initial_conditions[0]] }, candidate, options), /Duplicate/);
const inputs = [{ name: "BaselineBars", type: "int", value: 96 }, { name: "RiskPercent", type: "double", value: 1 }];
assert.equal(researchCellDefaults(candidate, plan.followup_conditions[0], inputs).BaselineBars, 48);
for (const parameters of [{ RiskPercent: 10 }, { Unknown: 1 }, { BaselineBars: 1.5 }]) assert.throws(() => researchCellDefaults(candidate, { parameters }, inputs));

let progress = createResearchProgress(plan, "hash");
progress = startResearchCell(progress, progress.cells[0]);
progress = finishResearchCell(progress, { asset: "US500", timeframe: "M15", run_id: "run-first", broad_outcome: "rejected", evaluation: { passed: false, metrics: { profit_factor: 0.97, trade_count: 545 } } });
assert.equal(researchPlanSummary(progress).status, "pending");
assert.deepEqual(eligibleResearchCells(progress).map(researchCellKey), ["US30|M15", "USTEC|M15"]);
assert.equal(createResearchProgress(plan, "hash", JSON.parse(JSON.stringify(progress))).cells[0].result.run_id, "run-first");
assert.throws(() => createResearchProgress(plan, "changed", progress), /cannot be reused/);
assert.throws(() => startResearchCell(progress, progress.cells[0]), /finished/);

// Exercise the real multi-scout runner with durable progress and mixed outcomes.
const source = fs.readFileSync("services/autonomous_loop/runner.mjs", "utf8");
assert(source.includes('Configured research markets:') && source.includes('Configured research timeframes:'), "Plan authoring must declare the configured universe before requiring exact identifiers.");
const conditionSource = source.slice(source.indexOf("function candidateFromConditionSource"), source.indexOf("function candidateWithFinalReoptimizationParameters"));
const retarget = vm.runInNewContext(`${conditionSource}\ncandidateFromConditionSource`, {
  operationalConditionStrategyFamily: () => "breakout", retargetConditionDescription: value => value,
  strategyNameForCondition: value => value, normalizeTransferabilityScope: value => value,
  defaultTransferabilityRationale: () => "legacy", objectOrDefault: (value, fallback) => value || fallback,
  historicalResearchManifest
});
const metadata = { ...candidate, parameter_manifest: candidate.parameter_manifest, intended_asset: "US500", intended_timeframe: "M15" };
const selectedCondition = retarget({ strategy_id: "fixture", variant_id: "fixture-V1", asset: "US30", timeframe: "M30" }, metadata, candidate.source);
assert.equal(candidateResearchPlan(selectedCondition), null, "Later selected-condition work must not rerun the primary broad plan.");
assert.equal(selectedCondition.parameter_manifest.research_plan_provenance.thesis, plan.thesis);
assert.equal(selectedCondition.symbol, "US30");
assert.equal(retarget({ strategy_id: "fixture", variant_id: "fixture-V1", asset: "US30", timeframe: "M30" }, { ...metadata, transferability_scope: "universal_candidate" }, candidate.source).transferability_scope, "condition_specific", "A selected-condition refinement must not regain an unconstrained legacy basket.");
assert.equal(candidateResearchPlan(retarget({ strategy_id: "fixture", variant_id: "fixture-V1", asset: "US500", timeframe: "M15" }, metadata, candidate.source, { activateResearchPlan: true })).version, 1);
const shapeSource = source.slice(source.indexOf("function candidateJsonShape"), source.indexOf("function nearMissRefinementJsonSchema"));
const candidateShape = vm.runInNewContext(`${shapeSource}\ncandidateJsonShape`, { STRATEGY_FAMILIES });
for (const compact of [false, true]) {
  const shape = candidateShape(compact); delete shape.source;
  assert(completeResponseShape(shape, candidateIdeaPromptLimits.response_shape_chars).includes('"research_plan"'));
}
const fn = source.slice(source.indexOf("async function researchCellAllowed"), source.indexOf("async function recordBroadScoutResult"));
const attempts = [];
const defaults = [];
let failUS30 = true;
let allowPass = false;
const run = vm.runInNewContext(`${fn}\nrunInitialScoutBacktests`, {
  candidateResearchPlan, eligibleResearchCells, researchCellKey, researchCellDefaults,
  callTool: async () => ({data:{allowed:true}}),
  saveResearchProgress: async (_client,_candidate,next) => {progress=next;},
  readResearchProgress: () => progress, extractMqlInputs: () => inputs,
  beginResearchCondition: async (_client, _candidate, cell) => { progress = startResearchCell(progress, cell); },
  recordResearchCondition: async (_client, _candidate, result) => { progress = finishResearchCell(progress, result); },
  runBacktest: async (_client, _config, cellCandidate, _compile, settings) => {
    attempts.push(cellCandidate.symbol);
    defaults.push(settings.expertParameters);
    if (cellCandidate.symbol === "US30" && failUS30) throw new Error("Report missing");
    return { asset: cellCandidate.symbol };
  },
  recordBroadScoutResult: async (_client, _config, cellCandidate) => ({ asset: cellCandidate.symbol, timeframe: cellCandidate.timeframe, run_id: `run-${cellCandidate.symbol}`, broad_outcome: allowPass && cellCandidate.symbol === "US30" ? "broad_approved" : "rejected", evaluation: { passed: allowPass && cellCandidate.symbol === "US30", metrics: { profit_factor: allowPass && cellCandidate.symbol === "US30" ? 1.2 : 0.95, trade_count: 500 } } }),
  safeWriteEvent: async () => {}, appendLog: () => {}, sanitizeError: error => error.message
});
await run({}, {}, candidate, {}, { scoutCells: plan.initial_conditions });
assert.deepEqual(attempts, ["US30", "USTEC"]);
assert.equal(progress.cells[1].status, "failed");
assert.equal(progress.cells[2].status, "completed");
assert.equal(researchPlanSummary(closeUnpromisingFollowups(progress, false)).terminal, false);
failUS30 = false;
await run({}, {}, candidate, {}, { scoutCells: plan.initial_conditions });
assert.deepEqual(attempts, ["US30", "USTEC", "US30"]);
progress = closeUnpromisingFollowups(progress, false);
assert.equal(researchPlanSummary(progress).status, "no_support_within_plan");
assert.equal(researchPlanSummary(progress).completed_conditions, 3);
assert.equal(researchPlanSummary(progress).attempts, 4);
assert.equal(defaults[0].find(input => input.name === "BaselineBars").value, 96);

let failed = createResearchProgress(plan, "hash");
for (const cell of plan.initial_conditions) for (let i = 0; i < 2; i++) { failed = startResearchCell(failed, cell); failed = finishResearchCell(failed, { ...cell, broad_outcome: "failed", message: "Technical failure" }); }
failed = closeUnpromisingFollowups(failed, false);
assert.equal(researchPlanSummary(failed).status, "incomplete_technical_failure");
assert.equal(researchPlanSummary(failed).complete, false);
assert.equal(researchPlanSummary(failed).terminal, true);
assert.equal(researchPlanSummary(failed).completed_conditions, 0);

// Resume a mixed-result plan through the real queue handler. Its semantic
// approval is reused only when both the frozen source and plan digest match.
progress = createResearchProgress(plan, "hash");
progress = finishResearchCell(startResearchCell(progress, progress.cells[0]), { asset: "US500", timeframe: "M15", run_id: "run-original", broad_outcome: "rejected", evaluation: { passed: false, metrics: { profit_factor: 0.97, trade_count: 545 } } });
failUS30 = true; allowPass = true;
let reviewCalls = 0;
const writes = new Map();
const actionWrites = [];
let workingSourceAvailable = true;
const stateIdentityHash = value => value === "verified source" ? "hash" : createHash("sha256").update(value).digest("hex");
const expansionSource = source.slice(source.indexOf("async function runBroadExpansionBacktests"), source.indexOf("function isBroadScoutExpansionEligible"));
const expansion = vm.runInNewContext(`${expansionSource}\nrunBroadExpansionBacktests`, {
  candidateResearchPlan, researchCellDefaults, eligibleResearchCells, researchCellKey,
  researchCellAllowed: async () => true,
  readResearchProgress: () => progress, extractMqlInputs: () => inputs,
  beginResearchCondition: async (_client, _candidate, cell) => { progress = startResearchCell(progress, cell); },
  recordResearchCondition: async (_client, _candidate, result) => { progress = finishResearchCell(progress, result); },
  isBroadScoutExpansionEligible: evaluation => evaluation.passed,
  readJson: () => null, searchYieldSummaryPath: "summary", selectBroadExpansionCells: () => plan.followup_conditions,
  runBacktest: async (_client, _config, cellCandidate, _compile, settings) => { attempts.push(`${cellCandidate.symbol}|${cellCandidate.timeframe}`); defaults.push(settings.expertParameters); return {}; },
  recordBroadScoutResult: async (_client, _config, cellCandidate) => ({ asset: cellCandidate.symbol, timeframe: cellCandidate.timeframe, run_id: "run-followup", broad_outcome: "rejected", evaluation: { passed: false, metrics: { profit_factor: 0.9, trade_count: 400 } } }),
  safeWriteEvent: async () => {}, appendLog: () => {}, sanitizeError: error => error.message
});
const continuationSource = source.slice(source.indexOf("async function runResearchPlanContinuation"), source.indexOf("async function runSourceReverificationAction"));
const continuePlan = vm.runInNewContext(`${continuationSource}\nrunResearchPlanContinuation`, {
  claimAgentAction: queued => queued.record, localWorkRoot: "fixture", join: (...parts) => parts.join("/"), safeId: value => value,
  readJson: (path, fallback) => { if (path.endsWith("metadata.json")) { assert(workingSourceAvailable, "Completed research must publish without current working metadata."); return { intended_asset: "US500", intended_timeframe: "M15", source_verified_sha256: "hash", source_verification: { approved: true } }; } return writes.get(path) || fallback; },
  readFileSync: () => { assert(workingSourceAvailable, "Memory-only retries must not read a replaced working source."); return "verified source"; }, candidateFromConditionSource: () => candidate,
  candidateResearchPlan, normalizeResearchPlan, createResearchProgress, readResearchProgress: () => progress, researchPlanSummary,
  conditionSourcePaths: () => ({source:"source.mq5",metadata:"metadata.json"}),
  fullHash: stateIdentityHash, eligibleResearchCells, extractMqlInputs: () => inputs,
  dateTimeStamp: () => "fixture", compileMcpTimeoutMs: () => 1000,
  writeHeartbeat: () => {}, shortHash: (...values) => createHash("sha256").update(values.join("|")).digest("hex"),
  callTool: async (_client, name, args) => { if (name === "mt5.compile_mq5_temp") { assert(args.file_name.length < 40); assert(args.build_id.length < 60); } return { data: { ok: true } }; },
  verifyCompiledCandidateSource: async () => { reviewCalls++; return { approved: true, source_sha256: "hash", research_plan_definition_sha256: progress.definition_sha256 }; },
  writeJson: (path, value) => { writes.set(path, value); },
  runInitialScoutBacktests: run, selectExpansionAnchorScout: results => results.find(result => result.evaluation.passed),
  runBroadExpansionBacktests: expansion,
  finishResearchPlanWork: async (_client, _config, currentCandidate) => { assert.equal(candidateResearchPlan(currentCandidate).thesis, plan.thesis); progress = closeUnpromisingFollowups(progress, progress.cells.some(cell => cell.result?.evaluation.passed)); return researchPlanSummary(progress); },
  safeCallTool: async () => ({ data: { lifecycle: { new_status: "candidate" } } }),
  completeAgentAction: (_action, value) => actionWrites.push(value), cleanupTemporaryCompileArtifacts: () => {},
  sanitizeError: error => error.message, safeWriteEvent: async () => {}, saveResearchProgress: async (_client, _candidate, value) => { progress = value; }
});
await continuePlan({}, {}, { record: { id: "continue", strategy_id: "fixture", variant_id: "fixture-V1" } });
assert.equal(actionWrites.at(-1).status, "queued");
assert.equal(progress.cells[1].status, "failed");
assert.equal(progress.cells[2].status, "completed");
assert.equal(reviewCalls, 1);
failUS30 = false;
await continuePlan({}, {}, { record: { id: "continue", strategy_id: "fixture", variant_id: "fixture-V1" } });
assert.equal(reviewCalls, 1, "Restart reuses the exact plan/source approval.");
assert.equal(researchPlanSummary(progress).status, "promising_conditions_found");
assert.equal(researchPlanSummary(progress).completed_conditions, 4);
assert.equal(progress.cells[0].result.run_id, "run-original");
assert.equal(defaults.at(-1).find(input => input.name === "BaselineBars").value, 48);
const completedAttemptCount = attempts.length;
workingSourceAvailable = false;
const memoryOnly = await continuePlan({}, {}, { record: { id: "continue", strategy_id: "fixture", variant_id: "fixture-V1" } });
assert.equal(memoryOnly.result, "completed", "Completed frozen research still publishes after source/metadata replacement.");
assert.equal(attempts.length, completedAttemptCount, "Publishing memory must not launch another test.");
assert.equal(reviewCalls, 1, "Memory publication must not re-review changed source.");
const validProgress = structuredClone(progress);
progress.definition_sha256 = "corrupted";
assert.equal((await continuePlan({}, {}, { record: { id: "continue", strategy_id: "fixture", variant_id: "fixture-V1" } })).result, "failed", "Frozen definitions must still match their saved digest.");
progress = validProgress;
const finishSource = source.slice(source.indexOf("async function finishResearchPlanWork"), source.indexOf("async function runResearchPlanContinuation"));
let memoryNote;
let noteCalls = 0;
let memoryRetries = 0;
const publish = vm.runInNewContext(`${finishSource}\nfinishResearchPlanWork`, {
  candidateResearchPlan, readResearchProgress: () => structuredClone(progress),
  selectExpansionAnchorScout: results => results.find(result => result.evaluation.passed),
  closeUnpromisingFollowups, saveResearchProgress: async () => {}, researchPlanSummary,
  researchContinuationId: () => "continue", join: (...parts) => parts.join("/"), agentQueueDir: "queue", readJson: () => null,
  fullHash: stateIdentityHash, researchSummaryText, researchCellKey, researchProgressPath: () => "progress",
  writeJson: (_path, value) => { progress = value; },
  queueResearchContinuation: () => { memoryRetries++; },
  safeCallTool: async (_client, name, args) => { assert.equal(name, "memory.upsert_note"); memoryNote = args; noteCalls++; return noteCalls === 1 ? null : { data: {} }; }
});
const memoryPending = await publish({}, { memoryWriteTimeoutMs: 1000 }, candidate);
assert.equal(memoryPending.memory_summary_pending, true);
assert.equal(memoryRetries, 1);
const memoryDone = await publish({}, { memoryWriteTimeoutMs: 1000 }, candidate);
assert.equal(memoryDone.memory_summary_published, true);
assert.equal(memoryDone.memory_summary_pending, false);
assert(Buffer.byteLength(memoryNote.memory_id) <= 64);
assert(memoryNote.text.includes("run-original"));
assert(memoryNote.metadata.text_preview.includes("PF 0.97"));
assert.equal(memoryNote.kind, "research_note");
console.log(JSON.stringify({ ok: true, weak_first_test_continues: true, restart_skips_completed_conditions: true, technical_retry_bounded: true, operator_scope_preserved: true, parameter_defaults_validated: true, legacy_scopes_preserved: true }));
