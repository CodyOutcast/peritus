import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { terminalCandidateFailure } from "../../services/autonomous_loop/candidate_failure_policy.mjs";
import { buildMql5RepairUserMessage, compactRepairDiagnostics } from "../../services/autonomous_loop/model_prompt_budget.mjs";
import {
  applyDeterministicSemanticReviewRepairs,
  applyDeterministicValidationRepairs
} from "../../services/autonomous_loop/validation_repairs.mjs";
import { validateMql5ApiSemantics } from "../../services/mql5_validation/mql5_semantic_validator.mjs";

const runner = readFileSync("services/autonomous_loop/runner.mjs", "utf8").replace(/\r\n/g, "\n");
function definition(name) {
  const match = new RegExp(`^(?:async )?function ${name}\\(`, "m").exec(runner);
  assert(match, name);
  const rest = runner.slice(match.index);
  const end = /\n(?:async )?function \w+\(/.exec(rest);
  return end ? rest.slice(0, end.index) : rest;
}
function fixture(extra = {}) {
  const logs = [];
  const context = {
    fullHash: value => createHash("sha256").update(value).digest("hex"),
    safeId: value => value, terminalCandidateFailure,
    applyHeaderMetadata: source => source,
    validationArgs: candidate => ({ source: candidate.source }),
    appendLog: event => logs.push(event), safeWriteEvent: async () => {}, writeHeartbeat: () => {},
    applyDeterministicValidationRepairs, applyDeterministicSemanticReviewRepairs,
    summarizeSemanticIssueCodes: issues => issues.map(issue => issue.code),
    summarizeSemanticIssues: issues => issues,
    cleanupTemporaryCompileArtifacts: () => {},
    relabelFreeCandidateFromSemanticReview: () => null,
    isCompiledEx5Missing: () => false, compileMcpTimeoutMs: () => 1000,
    isFamilyOnlyVerificationFailure: () => false,
    verifyCompiledCandidateSource: async () => ({ approved: true }),
    callTool: async (_client, name, args) => {
      if (name === "strategy.validate_mq5_semantics") return { data: validateMql5ApiSemantics(args.source) };
      return { data: { ok: true, diagnostics: { errors: 0, warnings: 0 } } };
    },
    ...extra
  };
  const names = ["validateWithRepairs", "compileWithRepairs", "createRepairHistory", "rememberRepairState",
    "requireRepairProgress", "repairFailureFingerprint"];
  const functions = vm.runInNewContext(`${names.map(definition).join("\n")}\n({${names.join(",")}})`, context);
  return { context, functions, logs };
}
const config = { maxRepairAttempts: 2, mql5SourceVerificationMaxRepairAttempts: 2, compileArtifactRetryCount: 0 };
const candidate = source => ({ strategy_id: "TEST", variant_id: "TEST-V1", source });

// An advisory dead-clamp note must not instruct the next source repair to undo
// completed-bar guards while it fixes the material entry-boundary defect.
const boxDiagnostics = { verification: { model_review: { issues: [
  { severity: "error", code: "EXIT_BOUNDARY_NOT_STORED", message: "The primary exit reconstructs a rolling box instead of the immutable entry box." },
  { severity: "note", code: "DEAD_CLAMP_IN_BOX_SEARCH", message: "The bounded shifts are already positive; clamping branches are unreachable." }
] } } };
assert.deepEqual(compactRepairDiagnostics(boxDiagnostics).model_review.issues.map(issue => issue.code), ["EXIT_BOUNDARY_NOT_STORED"]);
const precompileDiagnostics = compactRepairDiagnostics({ failure_reason: "precompile_semantic_validation_failed", static_analysis: {
  api_calls: Array.from({ length: 100 }, () => ({ name: "iHigh", documentation: "Successful API evidence" })),
  findings: [{ code: "completed_bar_source_required", line: 230, message: "Preserve the completed-bar guard." }]
} });
assert.equal(precompileDiagnostics.static_findings[0].line, 230);
assert.equal(JSON.stringify(precompileDiagnostics).includes("Successful API evidence"), false);

let compiledBytes;
const exactSource = fixture({
  callTool: async (_client, name, args) => {
    if (name === "mt5.compile_mq5_temp") compiledBytes = args.source;
    return { data: { ok: true } };
  },
  verifyCompiledCandidateSource: async (_client, _config, current) => {
    assert.equal(current.source, compiledBytes);
    assert(current.source.endsWith("\n"));
    return { approved: true };
  }
});
await exactSource.functions.compileWithRepairs({}, config, candidate("void OnTick() {}"));

// Safe production selectors go directly through compilation and mandatory
// review, without buying a source repair just to restate their bounds.
let unnecessaryRepairs = 0;
let cleanReviews = 0;
const safeSelectors = fixture({
  repairCandidate: async () => { unnecessaryRepairs++; throw new Error("Unnecessary paid repair"); },
  verifyCompiledCandidateSource: async () => { cleanReviews++; return { approved: true }; }
});
for (const source of [
  "double Read(int shift) { return iHigh(_Symbol, PERIOD_CURRENT, (int)MathMax(1, shift)); }",
  "double Read(int shift) { if(shift < 1) return 0.0; double high = iHigh(_Symbol, PERIOD_CURRENT, shift); double low = iLow(_Symbol, PERIOD_CURRENT, shift); return high - low; }"
]) await safeSelectors.functions.compileWithRepairs({}, config, candidate(source));
assert.equal(unnecessaryRepairs, 0);
assert.equal(cleanReviews, 2);

// A time-selected anchor remains exact even when its lookup is in a helper.
const anchor = `int DayShift() {
  return iBarShift(_Symbol, PERIOD_CURRENT, ServerDayStart(TimeTradeServer()), false);
}
double DayOpenAnchor() {
  int shift = DayShift();
  return iOpen(_Symbol, PERIOD_CURRENT, shift);
}`;
const guardedAnchor = anchor.replace("  return iOpen", "  if(shift < 1) return 0.0;\n  return iOpen");
assert.equal(validateMql5ApiSemantics(guardedAnchor).ok, true);
let repairs = 0;
const compiledSources = [];
const anchorFixture = fixture({
  repairCandidate: async (_config, current, issue) => {
    repairs++;
    assert.equal(current.source, `${anchor}\n`);
    assert.equal(issue.diagnostics.static_analysis.errors[0].code, "completed_bar_source_required");
    return { ...current, source: guardedAnchor };
  }
});
const originalCall = anchorFixture.context.callTool;
anchorFixture.context.callTool = async (client, name, args) => {
  if (name === "mt5.compile_mq5_temp") compiledSources.push(args.source);
  return originalCall(client, name, args);
};
await anchorFixture.functions.compileWithRepairs({}, config, candidate(anchor));
assert.equal(repairs, 1);
assert.deepEqual(compiledSources, [`${guardedAnchor}\n`]);
await assert.rejects(anchorFixture.functions.compileWithRepairs({}, {
  ...config, mql5SourceVerificationMaxRepairAttempts: 0
}, candidate(anchor)), error => error.tiro_error_code === "candidate_source_verification_failed");
assert.equal(repairs, 1);
assert.equal(compiledSources.length, 1, "Unresolved selectors must never reach compilation without repair.");

// The semantic model undoes an initial deterministic cleanup. Nested validation
// must see the initial history and stop before repeating that cleanup.
const initial = `input double RiskPercent = 1.0;
input double StopLossPercent = 0.5;
int OnInit() { return INIT_SUCCEEDED; }
void OnTick() {}`;
let undoCalls = 0;
const undoFixture = fixture({
  callTool: async (_client, name, args) => {
    if (name === "strategy.validate_mq5_rules") return { data: {
      ok: args.source.includes("RiskPercent <= 0.0"), errors: ["has_risk_stop_fraction_init_guard"]
    } };
    return { data: { ok: true, diagnostics: { errors: 0, warnings: 0 } } };
  },
  verifyCompiledCandidateSource: async () => ({ approved: false, model_review: { issues: [{ code: "TEST_DEFECT" }] } }),
  repairCandidate: async () => { undoCalls++; return candidate(initial); }
});
const history = undoFixture.functions.createRepairHistory();
const cleaned = await undoFixture.functions.validateWithRepairs({}, config, candidate(initial), history);
await assert.rejects(undoFixture.functions.compileWithRepairs({}, config, cleaned, history), error => (
  error.tiro_failure_scope === "candidate" && error.tiro_error_code === "candidate_validation_repair_no_progress"
));
assert.equal(undoCalls, 1);
assert.equal(undoFixture.logs.filter(event => event.event === "candidate.validation_repaired").length, 1);

// Different source states may legitimately fail the same check more than once.
let reviewCalls = 0;
let correctionCalls = 0;
const progressing = fixture({
  verifyCompiledCandidateSource: async () => ({
    approved: ++reviewCalls === 3, model_review: { issues: [{ code: "SAME_CODE" }] }
  }),
  repairCandidate: async (_config, current) => ({
    ...current, source: `${current.source}\nint correction${++correctionCalls} = ${correctionCalls};`
  })
});
await progressing.functions.compileWithRepairs({}, config, candidate("void OnTick() {}"));
assert.equal(correctionCalls, 2);

// A deterministic repair may keep producing unique states without converging.
let cleanupCalls = 0;
const bounded = fixture({
  callTool: async () => ({ data: { ok: false, errors: ["TEST_CLEANUP"] } }),
  applyDeterministicValidationRepairs: current => ({ ...current, source: `${current.source}\nint pass${++cleanupCalls};` })
});
await assert.rejects(bounded.functions.validateWithRepairs({}, config, candidate("void OnTick() {}")),
  error => error.tiro_error_code === "candidate_deterministic_repair_limit");
assert.equal(bounded.logs.filter(event => event.event === "candidate.validation_repaired").length, 8);

const unchanged = fixture({
  verifyCompiledCandidateSource: async () => ({ approved: false }),
  repairCandidate: async (_config, current) => current
});
await assert.rejects(unchanged.functions.compileWithRepairs({}, config, candidate("void OnTick() {}")),
  error => error.tiro_error_code === "candidate_source_verification_repair_unchanged_source");

// Exercise the actual repair function and normalizer. Provider output may only
// replace source; all backend stage context and specification fields survive.
const owned = {
  ...candidate("void OnTick() {}"), strategy_name: "Test", strategy_family: "momentum",
  intended_asset: "EURUSD", intended_timeframe: "H1", rule_summary: "Test rule", logic_summary: "Test logic",
  backbone_name: "Test", backbone_narrative: "Test intent", backbone_rules: { buy: "Buy", sell: "Sell", exit: "Exit" },
  backbone_tunables: {}, filters: [], filter_rationale: "No filters", parameter_manifest: {},
  primary_exit_mode: "other", alpha_signature: { exits: ["Exit"], primary_exit: { mode: "other", trigger: "Exit" } },
  source_origin: "test", selected_parameters: { SessionEndHour: 19 }, final_parameters: { SessionEndHour: 19 },
  parameter_verification_context: { stage: "final_reoptimization", approved_tunable_inputs: ["SessionEndHour"] }
};
const modelContext = {
  routineModelConfig: () => ({ api_key: "fixture", purpose: "source_repair" }), mq5SourceJsonSchema: () => ({}),
  magicNumber: () => 123456, safeId: value => value, filterEvaluationManifestEnabled: () => false,
  intradayEntryGuardPrompt: () => "", mql5PrimitivePromptGuide: () => "", buildMql5RepairUserMessage,
  MQL5_PERIOD_CURRENT_RUNTIME_CONTRACT: "", MQL5_PRIMARY_EXIT_RUNTIME_CONTRACT: "", MQL5_SESSION_FILTER_RUNTIME_CONTRACT: "",
  appendLog: () => {}, sanitizeError: error => error.message, modelCallFailureDetails: () => ({}), terminalCandidateFailure,
  repairModelJson: async () => ({ source: "void OnTick() { int corrected = 1; }", strategy_name: "Tampered",
    selected_parameters: { SessionEndHour: 20 }, parameter_verification_context: { stage: "wrong" },
    backbone_rules: { buy: "Different strategy" }, filters: [{ type: "ADX" }] }),
  requireNonEmptyString: (value, label) => { assert.equal(typeof value, "string", label); assert(value.trim(), label); return value; },
  requirePlainObject: value => value,
  stringOrDefault: (value, fallback) => String(value || fallback), requireCanonicalStrategyFamily: value => value,
  normalizeTransferabilityScope: value => value || "condition_specific", normalizeSource: value => value,
  candidateUsesIndexLongOnly: () => false, simpleRuleSummary: value => value, normalizeFilters: value => value,
  objectOrDefault: (value, fallback) => value || fallback, sanitizeResearchText: value => value,
  defaultTransferabilityRationale: () => "", deriveAlphaSignature: () => ({}), applyHeaderMetadata: source => source
};
const repair = vm.runInNewContext(["repairCandidate", "normalizeCandidate", "assertGeneratedCandidateShape",
  "isFilterEvaluationSourceContractError"].map(definition).join("\n") + "\nrepairCandidate", modelContext);
for (const locked of [false, true]) {
  const current = { ...owned, alpha_spec_locked: locked };
  const result = await repair({}, current, { issue_kind: "source_semantic_verification", diagnostics: {} });
  assert.equal(result.source, "void OnTick() { int corrected = 1; }");
  assert.equal(result.source_origin, "test+repair");
  for (const key of Object.keys(current).filter(key => !["source", "source_origin"].includes(key))) {
    assert.deepEqual(result[key], current[key], key);
  }
  const nextReview = fixture({
    verifyCompiledCandidateSource: async (_client, _config, next) => {
      assert.deepEqual(next.selected_parameters, owned.selected_parameters);
      assert.deepEqual(next.parameter_verification_context, owned.parameter_verification_context);
      return { approved: true };
    }
  });
  await nextReview.functions.compileWithRepairs({}, config, result);
}
console.log(JSON.stringify({ ok: true, helper_anchor_preserved: true, cross_stage_cycle_stopped: true,
  repeated_codes_with_progress_allowed: true, deterministic_passes_bounded: true,
  unchanged_source_stopped: true, backend_context_preserved_through_next_review: true }));
