import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  blockingMql5SemanticModelIssues,
  isApprovedCompletedBarTrailingInitializationIssue,
  isApprovedRuntimeTimeframeProseIssue,
  isApprovedServerSessionContractIssue,
  mql5SemanticModelFailedChecks
} from "../../services/mql5_validation/source_verification_policy.mjs";

const runner = readFileSync(resolve("services/autonomous_loop/runner.mjs"), "utf8").replace(/\r\n/g, "\n");
const dotenv = readFileSync(resolve(".env"), "utf8");
const policy = readFileSync(resolve("services/mql5_validation/source_verification_policy.mjs"), "utf8");
const seniorReview = runner.slice(
  runner.indexOf("async function runMql5SemanticModelReview"),
  runner.indexOf("function normalizeMql5SemanticModelReview")
);
const flashReview = runner.slice(
  runner.indexOf("async function runMql5SemanticFlashPreflight"),
  runner.indexOf("async function runMql5SemanticModelReview")
);
const sourceRepair = runner.slice(
  runner.indexOf("async function repairCandidate"),
  runner.indexOf("function relabelFreeCandidateFromSemanticReview")
);
const sourceGeneration = runner.slice(
  runner.indexOf("async function generateCandidateSource"),
  runner.indexOf("function candidateSourceSpecification")
);
const compiledSourceVerification = runner.slice(
  runner.indexOf("async function verifyCompiledCandidateSource"),
  runner.indexOf("function summarizeSemanticIssueCodes")
);

const staleComment = { severity: "warning", code: "COMMENT_IDENTIFIER_MISMATCH", message: "StrategyComment retains a V1 suffix on V2. All exposure selectors use the same Magic and comment; trading behavior is unaffected." };
assert.deepEqual(blockingMql5SemanticModelIssues([staleComment]), []);
assert.deepEqual(mql5SemanticModelFailedChecks({ approved: false, strategy_logic_matches_intent: true, api_usage_correct: true, trade_direction_logic_correct: true, risk_and_order_logic_correct: true, data_and_time_rules_correct: true, issues: [staleComment] }), []);
assert.equal(blockingMql5SemanticModelIssues([{ ...staleComment, message: "Trade comments differ between entry and exposure selectors, so exposure detection is broken." }]).length, 1);
for (const message of [
  "The header retains the parent variant. Comment-only discrepancy with no effect on trading behavior.",
  "The header magic differs from the correct executable constant. The mismatch is confined to a comment and cannot change trading behavior."
]) {
  const issue = { severity: "warning", code: "STALE_HEADER_COMMENT", message, suggested_fix: "Update the header comment." };
  assert.deepEqual(blockingMql5SemanticModelIssues([issue]), []);
  assert.deepEqual(mql5SemanticModelFailedChecks({ approved: true, strategy_logic_matches_intent: true,
    api_usage_correct: true, trade_direction_logic_correct: true, risk_and_order_logic_correct: true,
    data_and_time_rules_correct: true, issues: [issue] }), []);
}
assert.equal(blockingMql5SemanticModelIssues([{ severity: "error", code: "STALE_HEADER_COMMENT",
  message: "The header describes a prior-hour range but executable code includes the confirmation bar, preventing all entries." }]).length, 1);
assert.equal(blockingMql5SemanticModelIssues([{ severity: "error", code: "ENTRY_RANGE_INCLUDES_CONFIRMATION_BAR",
  message: "The rolling range includes shift 1 at every evaluation; close1 cannot exceed its own high." }]).length, 1);

// Production reviews approved the source but emitted these advisory warnings.
for (const issue of [
  { severity: "warning", code: "COMMENT_IDENTITY_LABEL",
    message: "StrategyComment retains V1 on V3; matching magic makes the label safe, so it cannot change current or future trading behavior.",
    suggested_fix: "Cosmetic only: align the comment when regenerated." },
  { severity: "warning", code: "TUNABLE_METADATA_DISCREPANCY",
    message: "The source default correctly follows the research plan. The stale metadata value is informational only and does not require a source change.",
    suggested_fix: "No code change; align metadata when regenerated." },
  { severity: "warning", code: "EXIT_BOUNDARY_EQUALITY_DISMISSED",
    message: "The declared exit is exactly barClose <= rangeHigh. Flash preflight is dismissed; this is not a different exit mode and requires no code change.",
    suggested_fix: "None required; exit matches the declared structure-break rule." }
]) {
  assert.deepEqual(blockingMql5SemanticModelIssues([issue]), [], issue.code);
  const defect = { severity: "error", code: "WRONG_EXIT", message: "The exit uses the wrong comparison and never closes positions." };
  assert.deepEqual(blockingMql5SemanticModelIssues([issue, defect]), [defect]);
}

const checks = {
  imports_shared_source_verification_policy: runner.includes("../mql5_validation/source_verification_policy.mjs"),
  runs_static_api_semantics_before_metaeditor: runner.indexOf('event: "candidate.precompile_semantic_failed"') > 0
    && runner.indexOf('event: "candidate.precompile_semantic_failed"') < runner.indexOf('event: "candidate.compile_ok"')
    && runner.includes('failure_reason: "precompile_semantic_validation_failed"'),
  revalidates_exact_compiled_source_before_persistence: compiledSourceVerification.includes('"strategy.validate_mq5_rules"')
    && compiledSourceVerification.includes("validationArgs(candidate)")
    && compiledSourceVerification.includes("ruleValidation.ok === true")
    && compiledSourceVerification.includes("rule_validation: ruleValidation"),
  uses_shared_blocking_issue_helper: runner.includes("const blockingModelIssues = blockingMql5SemanticModelIssues(modelReview.issues, semanticPolicyContext);"),
  keeps_cosmetic_no_behavior_non_blocking: policy.includes("function blockingMql5SemanticModelIssues")
    && policy.includes("if (isNonBlockingMql5SemanticIssue(issue, context)) return false;"),
  allows_model_approved_false_for_nonblocking_issues: policy.includes("function mql5SemanticModelFailedChecks")
    && policy.includes("onlyNonBlockingIssueObjections")
    && policy.includes('if (review.approved !== true && !onlyNonBlockingIssueObjections) failedChecks.unshift("approved");'),
  final_reoptimization_parameter_context_reaches_reviewer: runner.includes("source_input_defaults: Object.fromEntries(extractMqlInputs(source)")
    && runner.includes("selected_parameters: objectOrDefault(candidate.selected_parameters || candidate.final_parameters, {})")
    && runner.includes("source input defaults that match selected_parameters for approved tunable inputs are authoritative optimized defaults"),
  variant_magic_is_backend_authoritative_for_both_reviews: flashReview.includes("expected_magic: magicNumber(candidate.strategy_id, candidate.variant_id)")
    && seniorReview.includes("expected_magic: magicNumber(candidate.strategy_id, candidate.variant_id)")
    && flashReview.includes("change_rationale and other prose are not authority for the variant magic")
    && seniorReview.includes("change_rationale and other prose are not authority for the variant magic"),
  period_current_runtime_contract_reaches_all_model_gates: policy.includes("MQL5_PERIOD_CURRENT_RUNTIME_CONTRACT")
    && policy.includes("intended_timeframe is selected externally by the chart or Strategy Tester")
    && policy.includes("any concrete PERIOD_* timeframe is a source defect")
    && flashReview.includes("MQL5_PERIOD_CURRENT_RUNTIME_CONTRACT")
    && seniorReview.includes("MQL5_PERIOD_CURRENT_RUNTIME_CONTRACT")
    && sourceRepair.includes("MQL5_PERIOD_CURRENT_RUNTIME_CONTRACT"),
  clock_hour_review_distinguishes_boundary_from_later_bars: policy.includes("shift 1 is inside that range at HH:00")
    && policy.includes("outside it at HH:10 through HH:50")
    && policy.includes("do not remove a reference bar or shift the window"),
  period_current_false_positive_is_source_scoped: policy.includes("isApprovedPeriodCurrentRuntimeIssue")
    && policy.includes("!concreteTimeframe.test(source)"),
  primary_exit_runtime_contract_reaches_generation_review_and_repair: policy.includes("MQL5_PRIMARY_EXIT_RUNTIME_CONTRACT")
    && policy.includes("all OnTick entry and exit evaluation must remain behind IsNewBar()")
    && policy.includes("PositionModify is a broker-enforced executable exit")
    && policy.includes("A separate safety flatten may coexist with the primary thesis exit")
    && sourceGeneration.includes("MQL5_PRIMARY_EXIT_RUNTIME_CONTRACT")
    && flashReview.includes("MQL5_PRIMARY_EXIT_RUNTIME_CONTRACT")
    && seniorReview.includes("MQL5_PRIMARY_EXIT_RUNTIME_CONTRACT")
    && sourceRepair.includes("MQL5_PRIMARY_EXIT_RUNTIME_CONTRACT")
    && sourceRepair.includes("Exact required primary-exit contract"),
  unsupported_vwap_is_preflighted_and_prohibited: sourceGeneration.includes("no built-in iROC() or iVWAP()")
    && sourceGeneration.includes("VWAP, VWMA, and all volume-derived calculations are prohibited")
    && sourceRepair.includes("no built-in iROC() or iVWAP()")
    && sourceRepair.includes("VWAP, VWMA, and all volume-derived calculations are prohibited")
    && sourceRepair.includes("error 116 (declaration without type)"),
  final_compile_failure_artifacts_are_preserved: runner.includes("const preserveFinalCompileFailure = !artifactMissing")
    && runner.includes("preserved_temp_build: preservedTempBuild")
    && runner.includes("!preserveFinalCompileFailure"),
  session_runtime_contract_reaches_generation_review_and_repair: policy.includes("MQL5_SESSION_FILTER_RUNTIME_CONTRACT")
    && sourceGeneration.includes("MQL5_SESSION_FILTER_RUNTIME_CONTRACT")
    && flashReview.includes("MQL5_SESSION_FILTER_RUNTIME_CONTRACT")
    && seniorReview.includes("MQL5_SESSION_FILTER_RUNTIME_CONTRACT")
    && sourceRepair.includes("MQL5_SESSION_FILTER_RUNTIME_CONTRACT"),
  final_condition_retargets_exit_and_nested_metadata: runner.includes("metadata.alpha_signature?.primary_exit?.mode")
    && runner.includes("backbone_tunables: retarget(objectOrDefault(metadata.backbone_tunables, {}))")
    && runner.includes("filters: retarget(Array.isArray(metadata.filters) ? metadata.filters : [])")
    && runner.includes("...retarget(objectOrDefault(metadata.alpha_signature, {}))"),
  filter_toggle_removal_is_described_as_expected: sourceGeneration.includes("Removing declared filters when UseFilters is false is expected")
    && flashReview.includes("Removing declared filters when UseFilters is false is expected")
    && seniorReview.includes("Removing declared filters when UseFilters is false is expected")
    && sourceRepair.includes("Removing those declared filters when UseFilters is false is expected"),
  dynamic_source_shifts_are_bounded_in_generation_and_repair: sourceGeneration.includes("MathMax(1, expression)")
    && sourceGeneration.includes("Never clamp a time-selected shift to another bar")
    && sourceGeneration.includes("if(shift < 1) return 0.0;")
    && sourceRepair.includes("MathMax(1, expression)")
    && sourceRepair.includes("Never clamp a time-selected shift to another bar")
    && sourceRepair.includes("if(shift < 1) return 0.0;"),
  treats_unused_no_behavior_helpers_as_nonblocking: policy.includes("unusedNoBehaviorCode")
    && policy.includes("add(?:s)? no functionality")
    && policy.includes("never called"),
  treats_final_reoptimization_prose_drift_as_nonblocking: policy.includes("finalOptimizationProseDrift")
    && policy.includes("final re-?optimization")
    && policy.includes("optimized parameter"),
  canonical_minimum_lot_floor_is_narrowly_nonblocking: policy.includes("isApprovedCanonicalMinimumLotIssue")
    && policy.includes("exactCanonicalRiskSizerLineRange")
    && runner.includes("This approved broker-minimum floor is not an arbitrary fixed-lot fallback")
    && runner.includes("Preserve the exact canonical CalculateLotsByRisk helper"),
  still_blocks_material_warnings_and_errors: policy.includes('["error", "warning"].includes(severity)'),
  still_blocks_material_notes: policy.includes('severity === "note"')
    && policy.includes("order behavior")
    && policy.includes("timing behavior"),
  semantic_review_uses_shared_family_standard: runner.includes("const familyClassifierInstructions = strategyFamilyClassifierInstructions();")
    && runner.includes("observed_strategy_family")
    && runner.includes("Independently classify the executable entry logic")
    && runner.includes("redactStrategyFamilyClassificationSource(candidate.source)")
    && !seniorReview.includes("redactStrategyFamilyClassificationSource(candidate.source).slice")
    && runner.includes("the backend intentionally withholds and compares the required family after your review")
    && !seniorReview.includes("strategy_family: candidate.strategy_family")
    && !seniorReview.includes("strategy_name: candidate.strategy_name"),
  semantic_review_blocks_family_mismatch: runner.includes('code: "strategy_family_source_mismatch"')
    && runner.includes('code: "strategy_family_label_mismatch"')
    && runner.includes("review.strategy_family_matches_source = review.observed_strategy_family === declaredStrategyFamily")
    && runner.includes("do not relabel an assigned candidate")
    && runner.includes("do not rewrite the operator-inspired executable thesis"),
  semantic_family_precedence_is_backend_enforced: runner.includes("canonicalFamilyFromDirectionMechanisms")
    && runner.includes("direction_bearing_mechanisms")
    && runner.includes("entry_predicates")
    && runner.includes("strategy_family_rationale")
    && runner.includes('code: "strategy_family_mechanisms_missing"')
    && runner.includes("review.observed_strategy_family = mechanismFamily || review.reported_observed_strategy_family")
    && runner.includes("family_tiebreak_applied"),
  contradictory_family_evidence_retries_review_without_repairing_source: runner.includes(
    '"strategy_family_evidence_inconsistent"'
  ) && runner.includes("if (familyEvidenceConsistent && review.observed_strategy_family")
    && runner.includes("including directional_magnitude_threshold_required")
    && runner.includes("do not repair source from contradictory review evidence"),
  free_family_relabel_is_bounded_and_budget_independent: runner.includes("const relabeled = verificationFailure")
    && runner.includes("candidate.family_label_repaired")
    && runner.includes("Strategy family classifier instability")
    && runner.includes("family_label_repaired: raw.family_label_repaired === true"),
  repair_limit_preserves_last_failure_class: runner.includes("let lastFailure = null")
    && runner.includes("lastFailure?.verification_failure === true")
    && runner.includes('errorCode: verificationFailure\n        ? "candidate_source_verification_failed"'),
  unchanged_paid_repairs_stop_immediately: runner.includes("const repairHistory = createRepairHistory()")
    && runner.includes("rememberRepairState(repairHistory, current, diagnostics")
    && runner.includes("requireRepairProgress(sourceBeforeRepair, current")
    && runner.includes('candidate.source = applyHeaderMetadata(String(candidate?.source || ""), candidate);'),
  deterministic_review_repairs_share_history_and_revalidate: runner.includes(
    "current = await validateWithRepairs(client, { ...loopConfig, maxRepairAttempts: 0 }, current, repairHistory);"
  ) && runner.includes('rememberRepairState(repairHistory, current, diagnostics, "source_verification", true)'),
  dead_same_bar_entry_guard_is_repaired_without_paid_retry: runner.includes(
    "applyDeterministicSemanticReviewRepairs(current, diagnostics)"
  ) && runner.includes('event: "candidate.semantic_review_repaired"')
    && sourceRepair.includes("currentBarOpenTime = lastBarTime")
    && sourceRepair.includes("Do not add iTime(..., 0) outside IsNewBar"),
  family_only_source_repairs_are_capped_once: runner.includes("isFamilyOnlyVerificationFailure(diagnostics)")
    && runner.includes("Math.min(1, maxSourceRepairAttempts)"),
  flash_preflight_is_adjudicated_by_complete_source_reviewer: dotenv.includes(
    "TIRO_AUTONOMOUS_MQL5_SEMANTIC_FLASH_PREFLIGHT_CAN_BLOCK=false"
  ) && !compiledSourceVerification.includes("approval_model_skipped")
    && compiledSourceVerification.includes("semanticEvidence.flash_preflight_findings")
    && compiledSourceVerification.includes("await runMql5SemanticModelReview"),
  source_repair_attempts_are_runtime_capped: dotenv.includes(
    "TIRO_AUTONOMOUS_MQL5_SOURCE_VERIFICATION_MAX_REPAIR_ATTEMPTS=2"
  ),
  source_prompts_use_primitives_without_full_template_payload: sourceGeneration.includes("mql5PrimitivePromptGuide")
    && runner.includes("const primitiveGuide = mql5PrimitivePromptGuide({ maxSourceChars: 18000 });")
    && !runner.includes('"Template reference:"')
    && !runner.includes('tiro_strategy_template.mq5'),
  intraday_entry_guard_reaches_generation_review_and_repair: runner.includes(
    'import { intradayEntryGuardPrompt } from "../mql5_validation/intraday_entry_guard.mjs";'
  ) && (runner.match(/intradayEntryGuardPrompt\(candidate\)/g) || []).length >= 4
    && runner.includes("intradayEntryGuardPrompt(inheritedCandidate)"),
  redundant_operational_history_is_compacted: runner.includes("result: compactOperationalLogValue(result)")
    && runner.includes("nested evidence omitted from operational log")
};

const failures = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks }, null, 2));
  process.exit(1);
}

const periodCurrentFalsePositive = {
  severity: "error",
  code: "TIMEFRAME_MISMATCH",
  line: 43,
  message: "Source uses PERIOD_CURRENT instead of declared intended timeframe M30; attaching to a different chart could use the wrong timeframe.",
  suggested_fix: "Hardcode PERIOD_M30."
};
const periodCurrentSource = "double close = iClose(_Symbol, PERIOD_CURRENT, 1);";
// The production day-anchor finding was incorrectly dismissed by the runtime
// timeframe exemption solely because it mentioned PERIOD_CURRENT and metadata.
const dayAnchorDefect = {
  severity: "warning", code: "ANCHOR_BAR_NOT_FIRST_OF_DAY", line: 60,
  message: "DayOpenAnchor resolves the declared equilibrium as iClose at iBarShift(_Symbol, PERIOD_CURRENT, ServerDayStart(TimeTradeServer()), false). The metadata defines A as the close of the first completed M30 bar of the current server day; those are the same bar only when a PERIOD_CURRENT bar opens exactly at 00:00. When the symbol is not trading across midnight, both the entry and the primary exit use the wrong reference price.",
  suggested_fix: "Scan completed PERIOD_CURRENT bars inside the current server day and take the oldest such bar close; return unavailable until one completes."
};
assert.equal(blockingMql5SemanticModelIssues([dayAnchorDefect], { source: periodCurrentSource }).length, 1);
assert.equal(blockingMql5SemanticModelIssues([{
  severity: "error", code: "WRONG_SHIFT",
  message: "The declared PERIOD_CURRENT lookback reads a different period instead of the intended completed reference bar.",
  suggested_fix: "Correct the lookback offset."
}], { source: periodCurrentSource }).length, 1);
const hardcodedWrongTimeframeSource = `${periodCurrentSource}\ndouble wrong = iClose(_Symbol, PERIOD_H1, 1);`;
assert.equal(blockingMql5SemanticModelIssues(
  [periodCurrentFalsePositive],
  { source: periodCurrentSource }
).length, 0);
assert.deepEqual(mql5SemanticModelFailedChecks({
  approved: false,
  strategy_logic_matches_intent: true,
  api_usage_correct: true,
  trade_direction_logic_correct: true,
  risk_and_order_logic_correct: true,
  data_and_time_rules_correct: false,
  issues: [periodCurrentFalsePositive]
}, [], { source: periodCurrentSource }), []);
const hardcodedBlockingIssues = blockingMql5SemanticModelIssues(
  [periodCurrentFalsePositive],
  { source: hardcodedWrongTimeframeSource }
);
assert.equal(hardcodedBlockingIssues.length, 1);
assert(mql5SemanticModelFailedChecks({
  approved: false,
  strategy_logic_matches_intent: true,
  api_usage_correct: true,
  trade_direction_logic_correct: true,
  risk_and_order_logic_correct: true,
  data_and_time_rules_correct: false,
  issues: [periodCurrentFalsePositive]
}, hardcodedBlockingIssues, { source: hardcodedWrongTimeframeSource }).includes("data_and_time_rules_correct"));

const wrongPriorDayRange = {
  severity: "error",
  code: "PRIOR_DAY_RANGE_WRONG_TIMEFRAME",
  message: "PriorCompletedDayRange reads PERIOD_CURRENT shift 1 instead of the prior completed day range required by the strategy; the previous H1 bar is not a day.",
  suggested_fix: "Use the completed server-day session range."
};
const wrongPriorDayIssues = blockingMql5SemanticModelIssues(
  [wrongPriorDayRange],
  { source: periodCurrentSource }
);
assert.equal(wrongPriorDayIssues.length, 1);
assert(mql5SemanticModelFailedChecks({
  approved: false,
  strategy_logic_matches_intent: false,
  api_usage_correct: true,
  trade_direction_logic_correct: true,
  risk_and_order_logic_correct: true,
  data_and_time_rules_correct: false,
  issues: [wrongPriorDayRange]
}, wrongPriorDayIssues, { source: periodCurrentSource }).includes("data_and_time_rules_correct"));

const selfContradictoryNoBlocker = {
  severity: "error",
  code: "EXIT_MODE_MISMATCH",
  message: "The time-boundary exit is present and primary, so this matches the declared exit mode. No blocker."
};
assert.equal(blockingMql5SemanticModelIssues([selfContradictoryNoBlocker]).length, 0);
assert.deepEqual(mql5SemanticModelFailedChecks({
  approved: false,
  strategy_logic_matches_intent: false,
  api_usage_correct: true,
  trade_direction_logic_correct: true,
  risk_and_order_logic_correct: true,
  data_and_time_rules_correct: true,
  issues: [selfContradictoryNoBlocker]
}, []), ["strategy_logic_matches_intent"]);

const explicitlyCorrectNoFixNeeded = {
  severity: "error",
  code: "EXIT_MODE_MISMATCH",
  message: "The exit runs on the first new bar at or after 20:00, which is correct and acceptable.",
  suggested_fix: "No fix needed; the exit is correctly implemented."
};
assert.equal(blockingMql5SemanticModelIssues([explicitlyCorrectNoFixNeeded]).length, 0);

const explicitNoDefectNoFixRequired = {
  severity: "error",
  code: "ENTRY_SIGNAL_SHIFT",
  message: "The completed-bar cloud shift is correctly aligned. No defect found.",
  suggested_fix: "No fix required. The existing shift is correct."
};
assert.equal(blockingMql5SemanticModelIssues([explicitNoDefectNoFixRequired]).length, 0);
assert.deepEqual(mql5SemanticModelFailedChecks({
  approved: false,
  strategy_logic_matches_intent: false,
  api_usage_correct: true,
  trade_direction_logic_correct: true,
  risk_and_order_logic_correct: true,
  data_and_time_rules_correct: true,
  issues: [explicitNoDefectNoFixRequired]
}, []), []);

const mixedRealAndSelfNegatingIssues = [explicitNoDefectNoFixRequired, {
  severity: "error",
  code: "ENTRY_SIGNAL_SHIFT",
  message: "The current-bar shift 0 leaks incomplete data and changes entries.",
  suggested_fix: "Use completed-bar shift 1."
}];
const mixedBlockingIssues = blockingMql5SemanticModelIssues(mixedRealAndSelfNegatingIssues);
assert.equal(mixedBlockingIssues.length, 1);
assert(mql5SemanticModelFailedChecks({
  approved: false,
  strategy_logic_matches_intent: false,
  api_usage_correct: true,
  trade_direction_logic_correct: true,
  risk_and_order_logic_correct: true,
  data_and_time_rules_correct: true,
  issues: mixedRealAndSelfNegatingIssues
}, mixedBlockingIssues).includes("strategy_logic_matches_intent"));

const realExitMismatch = {
  severity: "error",
  code: "EXIT_MODE_MISMATCH",
  message: "Declared primary exit is structure_break, but source only implements a daily safety flatten and has no structure-break exit."
};
assert.equal(blockingMql5SemanticModelIssues([realExitMismatch]).length, 1);

const structureBreakWithSeparateSafety = {
  severity: "error",
  code: "EXIT_MODE_MISMATCH",
  message: "The implementation only closes on opposite structure break; the daily 17:00 flatten is a separate safety flatten and does not satisfy the primary exit contract."
};
assert.equal(blockingMql5SemanticModelIssues([structureBreakWithSeparateSafety]).length, 0);
assert.deepEqual(mql5SemanticModelFailedChecks({
  approved: false,
  strategy_logic_matches_intent: false,
  api_usage_correct: true,
  trade_direction_logic_correct: true,
  risk_and_order_logic_correct: true,
  data_and_time_rules_correct: true,
  issues: [structureBreakWithSeparateSafety]
}, []), []);

const newBarTimeBoundaryFalsePositive = {
  severity: "error",
  code: "EXIT_MODE_MISMATCH",
  message: "Primary exit mode declared as time_boundary but the trigger executes on the first new-bar tick after 20:00, not on the first tick at or after 20:00.",
  suggested_fix: "Move exit evaluation outside IsNewBar()."
};
assert.equal(blockingMql5SemanticModelIssues([newBarTimeBoundaryFalsePositive]).length, 0);
assert.deepEqual(mql5SemanticModelFailedChecks({
  approved: false,
  strategy_logic_matches_intent: true,
  api_usage_correct: true,
  trade_direction_logic_correct: true,
  risk_and_order_logic_correct: true,
  data_and_time_rules_correct: false,
  issues: [newBarTimeBoundaryFalsePositive]
}, []), []);

const barCountTimeBoundaryFalsePositive = {
  severity: "error",
  code: "EXIT_MODE_MISMATCH",
  message: "Primary exit mode declared as time_boundary but ShouldExitPosition also exits after ExitAfterBars bar count, which is a bar-count boundary, not a pure time boundary.",
  suggested_fix: "Align exit logic or update metadata to bar_count."
};
assert.equal(blockingMql5SemanticModelIssues([barCountTimeBoundaryFalsePositive]).length, 0);

const differentTimeBoundaryExit = {
  severity: "error",
  code: "EXIT_MODE_MISMATCH",
  message: "Primary exit is declared as time_boundary, but the actual exit is an opposite signal and has no session boundary."
};
assert.equal(blockingMql5SemanticModelIssues([differentTimeBoundaryExit]).length, 1);

const filterToggleFalsePositive = {
  severity: "error",
  code: "FILTER_CONTRACT_VIOLATION",
  message: "UseFilters diagnostic contract violated: disabling filters removes session restriction, changing entry backbone."
};
const validFilterToggleContext = {
  source: `
input bool UseFilters = true;
bool PassesFilters(SignalDirection signal) {
  if(!UseFilters) return true;
  return SessionFilter();
}
`,
  filters: ["LiquidSessionFilter"],
  parameter_manifest: { filter_evaluation_inputs: ["UseFilters"] }
};
assert.equal(blockingMql5SemanticModelIssues([filterToggleFalsePositive], validFilterToggleContext).length, 0);
assert.deepEqual(mql5SemanticModelFailedChecks({
  approved: false,
  strategy_logic_matches_intent: false,
  api_usage_correct: true,
  trade_direction_logic_correct: true,
  risk_and_order_logic_correct: true,
  data_and_time_rules_correct: true,
  issues: [filterToggleFalsePositive]
}, [], validFilterToggleContext), []);
assert.equal(blockingMql5SemanticModelIssues(
  [filterToggleFalsePositive],
  { ...validFilterToggleContext, source: "input bool UseFilters = true; bool PassesFilters(){ return SessionFilter(); }" }
).length, 1);

const brokerStopFalsePositive = {
  severity: "error",
  code: "EXIT_MODE_MISMATCH",
  message: "UpdateTrailingStop only modifies SL and never closes positions; no exit trigger exists."
};
const brokerStopContext = {
  source: `
void OnTick() {
  if(IsNewBar()) UpdateTrailingStop();
}
void UpdateTrailingStop() {
  trade.PositionModify(ticket, newSL, 0.0);
}
`
};
assert.equal(blockingMql5SemanticModelIssues([brokerStopFalsePositive], brokerStopContext).length, 0);
assert.deepEqual(mql5SemanticModelFailedChecks({
  approved: false,
  strategy_logic_matches_intent: false,
  api_usage_correct: true,
  trade_direction_logic_correct: true,
  risk_and_order_logic_correct: false,
  data_and_time_rules_correct: true,
  issues: [brokerStopFalsePositive]
}, [], brokerStopContext), []);
assert.equal(blockingMql5SemanticModelIssues(
  [brokerStopFalsePositive],
  { source: "void UpdateTrailingStop() { double newSL = 0.0; }" }
).length, 1);

const serverSessionContext = {
  source: `
int CurrentServerMinutes() { datetime now = TimeTradeServer(); return 0; }
bool PassesFilters() {
  int currentMinutes = CurrentServerMinutes();
  bool inLondon = currentMinutes >= 480 && currentMinutes < 1020;
  bool inNewYork = currentMinutes >= 780 && currentMinutes < 1320;
  return inLondon || inNewYork;
}
double RuntimeClose() { return iClose(_Symbol, PERIOD_CURRENT, 1); }
`,
  filters: [{ logic: "Entry is allowed only when the current server hour is within the London or New York window." }],
  intended_timeframe: "M30",
  backbone_tunables: { HoldingBars: { description: "Number of completed M30 bars to hold before time exit" } }
};
const serverTimezoneFalsePositive = {
  severity: "error",
  code: "SESSION_FILTER_TIMING_MISMATCH",
  message: "London and New York labels use server time without converting the broker timezone offset to local time."
};
const declaredSessionOverlap = {
  severity: "warning",
  code: "SESSION_WINDOW_OVERLAP",
  message: "The windows overlap, but their OR expression matches the declared filter and may be intended."
};
const staleHoldingBarsProse = {
  severity: "warning",
  code: "HOLDING_BARS_DESCRIPTION_MISMATCH",
  message: "Older metadata describes H1 bars while intended_timeframe is M30."
};
assert.equal(isApprovedServerSessionContractIssue(serverTimezoneFalsePositive, serverSessionContext), true);
assert.equal(isApprovedServerSessionContractIssue(declaredSessionOverlap, serverSessionContext), true);
assert.equal(isApprovedRuntimeTimeframeProseIssue(staleHoldingBarsProse, serverSessionContext), true);
assert.equal(blockingMql5SemanticModelIssues(
  [serverTimezoneFalsePositive, declaredSessionOverlap, staleHoldingBarsProse],
  serverSessionContext
).length, 0);
assert.deepEqual(mql5SemanticModelFailedChecks({
  approved: false,
  strategy_logic_matches_intent: false,
  api_usage_correct: true,
  trade_direction_logic_correct: true,
  risk_and_order_logic_correct: true,
  data_and_time_rules_correct: false,
  issues: [serverTimezoneFalsePositive, declaredSessionOverlap, staleHoldingBarsProse]
}, [], serverSessionContext), []);
assert.equal(blockingMql5SemanticModelIssues(
  [serverTimezoneFalsePositive],
  { ...serverSessionContext, filters: [{ logic: "Convert London local time to server time." }] }
).length, 1);
assert.equal(blockingMql5SemanticModelIssues(
  [declaredSessionOverlap],
  { ...serverSessionContext, source: serverSessionContext.source.replace("return inLondon || inNewYork;", "return inLondon;") }
).length, 1);

const endMinuteContext = {
  ...serverSessionContext,
  source: `int CurrentServerMinutes() { datetime now = TimeTradeServer(); return 0; }\nbool IsServerTimeInWindow(int startHour, int startMinute, int endHour, int endMinute) { int currentMinutes = CurrentServerMinutes(); int startMinutes = startHour * 60 + startMinute; int endMinutes = endHour * 60 + endMinute; if(startMinutes < endMinutes) return currentMinutes >= startMinutes && currentMinutes < endMinutes; if(startMinutes > endMinutes) return currentMinutes >= startMinutes || currentMinutes < endMinutes; return false; }\nbool PassesFilters() { return IsServerTimeInWindow(12, 0, 20, 0); }`,
  filters: [{ logic: "Server time hour >= 12 and hour <= 19." }]
};
const reasonableEndMinute = {
  severity: "warning",
  code: "SESSION_FILTER_END_MINUTE",
  message: "Using an exclusive end at 20:00 includes the full 19:00-19:59 hour and is not a defect."
};
assert.equal(isApprovedServerSessionContractIssue(reasonableEndMinute, endMinuteContext), true);
assert.equal(blockingMql5SemanticModelIssues(
  [reasonableEndMinute],
  { ...endMinuteContext, source: endMinuteContext.source.replace("20, 0", "19, 0") }
).length, 1);
assert.equal(blockingMql5SemanticModelIssues(
  [reasonableEndMinute],
  { ...endMinuteContext, source: endMinuteContext.source.replaceAll("currentMinutes < endMinutes", "currentMinutes <= endMinutes") }
).length, 1);

const canonicalTemplate = readFileSync(resolve("templates/mql5/tiro_strategy_template.mq5"), "utf8");
const trailingContext = {
  source: `${canonicalTemplate}\nvoid UpdateTrailingStop() { double trail = iLow(_Symbol, PERIOD_CURRENT, 1); trade.PositionModify(ticket, trail, 0.0); }\nvoid CallTrail() { UpdateTrailingStop(); }`,
  primary_exit_mode: "completed_bar_trailing",
  backbone_rules: { exit: "Move the stop to the low or high of the most recent completed bar if that level is better." }
};
const protectiveStopFalsePositive = {
  severity: "error",
  code: "EXIT_MODE_MISMATCH",
  message: "The primary exit is implemented as a completed-bar trailing stop and is correct for subsequent bars, but the initial stop is percentage-based rather than the entry-bar low/high."
};
assert.equal(isApprovedCompletedBarTrailingInitializationIssue(protectiveStopFalsePositive, trailingContext), true);
assert.equal(blockingMql5SemanticModelIssues([protectiveStopFalsePositive], trailingContext).length, 0);
assert.deepEqual(mql5SemanticModelFailedChecks({
  approved: false,
  strategy_logic_matches_intent: false,
  api_usage_correct: true,
  trade_direction_logic_correct: true,
  risk_and_order_logic_correct: false,
  data_and_time_rules_correct: true,
  issues: [protectiveStopFalsePositive]
}, [], trailingContext), []);
assert.equal(blockingMql5SemanticModelIssues(
  [protectiveStopFalsePositive],
  { ...trailingContext, source: trailingContext.source.replace(
    "void UpdateTrailingStop() { double trail = iLow(_Symbol, PERIOD_CURRENT, 1);",
    "void UpdateTrailingStop() { double trail = iLow(_Symbol, PERIOD_CURRENT, 0);"
  ) }
).length, 1);

console.log(JSON.stringify({
  ok: true,
  checks,
  period_current_false_positive_ignored: true,
  hardcoded_wrong_timeframe_still_blocked: true,
  explicit_no_blocker_verdict_ignored: true,
  structure_break_with_separate_safety_accepted: true,
  new_bar_time_boundary_false_positive_ignored: true,
  filter_toggle_false_positive_ignored_only_for_valid_contract: true,
  broker_stop_false_positive_ignored_only_for_executable_stop_update: true,
  server_session_false_positive_ignored_only_for_declared_server_time_union: true,
  retargeted_runtime_timeframe_prose_is_nonblocking: true,
  protective_initial_stop_coexists_with_verified_completed_bar_trail: true,
  real_exit_mismatch_still_blocked: true
}, null, 2));
