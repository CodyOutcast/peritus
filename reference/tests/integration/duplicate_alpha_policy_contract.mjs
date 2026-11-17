import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import "./duplicate_alpha_v3_classification_contract.mjs";
import {
  duplicateAlphaAdjudicationFailureClass,
  duplicateAlphaAdjudicationEvidenceKey,
  duplicateAlphaAdjudicationMaxTokens,
  duplicateAlphaAdjudicationPolicy,
  duplicateAlphaAttemptTelemetry,
  duplicateAlphaCatalogHydrationKey,
  duplicateAlphaV3Policy,
  duplicateAlphaRetryPolicy,
  duplicateGateBackendOutcome,
  duplicateGateCooldownStatus,
  enforceDuplicateAlphaAdjudicationPromptBudget,
  normalizeBinaryDuplicateAdjudication,
  normalizeDuplicateAdjudicationCases,
  resolveDuplicateAlphaGate,
  resolveDuplicateAlphaVariantLifecycleEvidence,
  runDuplicateAlphaCheckWithRetry,
  isModelLengthTruncation,
  selectDuplicateAlphaLifecycleConflict,
  selectRecentDuplicateConcepts,
  updateDuplicateGateFailureState
} from "../../services/autonomous_loop/duplicate_alpha_policy.mjs";
import { alphaCorePolicyVersion } from "../../services/alpha_core_v3.mjs";

const runner = readFileSync(resolve("services/autonomous_loop/runner.mjs"), "utf8");
const server = readFileSync(resolve("openclaw/plugins/tiro-tools/server.mjs"), "utf8");
const alphaCoreSource = readFileSync(resolve("services/alpha_core_v3.mjs"), "utf8");

function sourceSection(source, startMarker, endMarker) {
  const start = source.indexOf(startMarker);
  const end = source.indexOf(endMarker, start + startMarker.length);
  assert.notEqual(start, -1, `Missing source marker: ${startMarker}`);
  assert.notEqual(end, -1, `Missing source marker: ${endMarker}`);
  return source.slice(start, end);
}

function assertOrdered(section, markers, message) {
  let previous = -1;
  for (const marker of markers) {
    const index = section.indexOf(marker);
    assert.notEqual(index, -1, `Missing ordered marker: ${marker}`);
    assert.ok(index > previous, message);
    previous = index;
  }
}

assert.equal(duplicateAlphaRetryPolicy.max_attempts, 2);
assert.equal(duplicateAlphaRetryPolicy.max_retries, 1);
assert.equal(Object.isFrozen(duplicateAlphaRetryPolicy), true);
assert.equal(duplicateAlphaV3Policy.policy_version, "v3");
assert.equal(duplicateAlphaV3Policy.lifecycle_policy_version, "lifecycle_aware_v1");
assert.equal(duplicateAlphaV3Policy.core_policy_version, alphaCorePolicyVersion);
assert.equal(Object.isFrozen(duplicateAlphaV3Policy), true);
assert.equal(duplicateAlphaAdjudicationPolicy.policy_version, "compact_cases_v2");
assert.equal(duplicateAlphaAdjudicationPolicy.prompt_max_chars, 64000);
assert.equal(duplicateAlphaAdjudicationPolicy.portfolio_case_limit, 5);
assert.equal(Object.isFrozen(duplicateAlphaAdjudicationPolicy), true);

{
  const telemetry = duplicateAlphaAttemptTelemetry(
    { attempt_count: 1, retry_count: 0 },
    { attempt_count: 2, retry_count: 1 }
  );
  assert.deepEqual(telemetry, {
    attempt_count: 2,
    retry_count: 1,
    retrieval_attempt_count: 1,
    retrieval_retry_count: 0,
    adjudication_attempt_count: 2,
    adjudication_retry_count: 1
  }, "A recovered adjudication retry must be visible in the final decision telemetry.");
}

{
  const firstPortfolioVariant = duplicateAlphaAdjudicationEvidenceKey({
    lifecycle_cohort: "portfolio_reference",
    strategy_id: "STRAT-SHARED",
    variant_id: "STRAT-SHARED-V1",
    core_fingerprint: "core-a"
  });
  const secondPortfolioVariant = duplicateAlphaAdjudicationEvidenceKey({
    lifecycle_cohort: "portfolio_reference",
    strategy_id: "STRAT-SHARED",
    variant_id: "STRAT-SHARED-V2",
    core_fingerprint: "core-b"
  });
  assert.notEqual(
    firstPortfolioVariant,
    secondPortfolioVariant,
    "Two distinct portfolio variants under one strategy must remain separate adjudication obligations."
  );
  assert.equal(
    firstPortfolioVariant,
    duplicateAlphaAdjudicationEvidenceKey({
      lifecycle_cohort: "portfolio_reference",
      strategy_id: "STRAT-SHARED",
      variant_id: "STRAT-SHARED-V1",
      core_fingerprint: "core-a",
      record_id: "another representation"
    }),
    "Repeated retrieval representations of the same variant/core must collapse."
  );
}

{
  const hydration = new Map();
  const currentRejected = {
    record_kind: "strategy",
    strategy_id: "STRAT-SHARED",
    variant_id: "V2",
    lifecycle_cohort: "rejected"
  };
  const historicalCandidate = {
    record_kind: "strategy_variant",
    strategy_id: "STRAT-SHARED",
    variant_id: "V1",
    lifecycle_cohort: "candidate"
  };
  for (const row of [currentRejected, historicalCandidate]) {
    hydration.set(duplicateAlphaCatalogHydrationKey(row), row);
  }
  assert.equal(hydration.get("strategy:STRAT-SHARED"), currentRejected);
  assert.equal(hydration.get("strategy_variant:V1"), historicalCandidate);
  assert.equal(hydration.size, 2, "A historical variant must not overwrite its strategy-level hydration row.");

  const portfolio = { record_kind: "strategy_variant", strategy_id: "P", variant_id: "P1", lifecycle_cohort: "portfolio_reference" };
  const candidate = { record_kind: "strategy_variant", strategy_id: "C", variant_id: "C1", lifecycle_cohort: "candidate" };
  const rejected = { record_kind: "strategy", strategy_id: "R", variant_id: "R1", lifecycle_cohort: "rejected" };
  for (const conflicts of [
    [rejected, candidate, portfolio],
    [candidate, portfolio, rejected],
    [portfolio, rejected, candidate]
  ]) {
    assert.equal(
      selectDuplicateAlphaLifecycleConflict(conflicts),
      portfolio,
      "Atomic conflicts must choose portfolio, then candidate, then rejected regardless of database row order."
    );
  }
  assert.equal(selectDuplicateAlphaLifecycleConflict([rejected, candidate]), candidate);
}

{
  const current = resolveDuplicateAlphaVariantLifecycleEvidence({
    variant_id: "V2",
    current_variant_id: "V2",
    inherited_cohort: "portfolio_reference",
    best_condition_status: "rejected"
  });
  assert.equal(current.lifecycle_cohort, "portfolio_reference");
  assert.equal(current.lifecycle_basis, "current_variant");

  const independentlyPassed = resolveDuplicateAlphaVariantLifecycleEvidence({
    variant_id: "V1",
    current_variant_id: "V2",
    inherited_cohort: "portfolio_reference",
    best_condition_status: "stored_for_review"
  });
  assert.equal(independentlyPassed.lifecycle_cohort, "portfolio_reference");
  assert.equal(independentlyPassed.lifecycle_basis, "independent_stored_for_review");

  const empiricallyRejected = resolveDuplicateAlphaVariantLifecycleEvidence({
    variant_id: "V1",
    current_variant_id: "V2",
    inherited_cohort: "portfolio_reference",
    learning_outcome: {
      terminal_stage: "forward_test",
      result: "rejected",
      reason: "Forward evidence failed."
    }
  });
  assert.equal(empiricallyRejected.lifecycle_cohort, "rejected");
  assert.equal(empiricallyRejected.evidence_stage, "forward_test");

  const unobserved = resolveDuplicateAlphaVariantLifecycleEvidence({
    variant_id: "V1",
    current_variant_id: "V2",
    inherited_cohort: "portfolio_reference"
  });
  assert.equal(unobserved.lifecycle_cohort, "candidate");
  assert.equal(unobserved.evidence_stage, "unobserved");
  assert.match(unobserved.lifecycle_reason, /efficacy remains uncertain/);
}
assert.equal(enforceDuplicateAlphaAdjudicationPromptBudget([
  { role: "user", content: "compact" }
]), 37);
assert.throws(
  () => enforceDuplicateAlphaAdjudicationPromptBudget([
    { role: "user", content: "x".repeat(duplicateAlphaAdjudicationPolicy.prompt_max_chars) }
  ]),
  (error) => error?.retryable === false
    && error.prompt_char_count > duplicateAlphaAdjudicationPolicy.prompt_max_chars
    && duplicateAlphaAdjudicationFailureClass(error) === "evidence_truncated",
  "Oversized adjudication evidence must fail closed locally without wasting the retry."
);
assert.ok(
  !runner.includes("TIRO_DEDUPE_POLICY_VERSION")
    && !runner.includes("TIRO_AUTONOMOUS_ALLOW_DUPLICATE_ALPHA")
    && !runner.includes('duplicatePolicyVersion === "v1"')
    && !server.includes("TIRO_V2_STRONG_CORE_THRESHOLD")
    && !server.includes("TIRO_V2_CLEAR_PASS_CORE_MAX")
    && !server.includes("TIRO_V2_CLEAR_PASS_ALPHA_MAX"),
  "The deployed lifecycle-aware V3 gate must not retain downgrade switches or V2 threshold fallbacks."
);

{
  const truncation = Object.assign(new Error("Model response was truncated."), {
    failure_stage: "model_completion",
    finish_reason: "length"
  });
  assert.equal(isModelLengthTruncation(truncation), true);
  assert.equal(duplicateAlphaAdjudicationFailureClass(truncation), "evidence_truncated");
  assert.equal(
    duplicateAlphaAdjudicationFailureClass(new Error("temporary network failure")),
    "adjudication_unavailable"
  );
  assert.equal(
    duplicateAlphaAdjudicationFailureClass(new Error("Unexpected end of JSON input")),
    "evidence_truncated"
  );
  assert.equal(isModelLengthTruncation(new Error("temporary network failure")), false);
  assert.equal(duplicateAlphaAdjudicationMaxTokens(undefined), 8000);
  assert.equal(duplicateAlphaAdjudicationMaxTokens(100), 600);
  assert.equal(duplicateAlphaAdjudicationMaxTokens(9000), 8000);
  assert.equal(
    duplicateAlphaAdjudicationMaxTokens(2000, { attempt: 2, previousError: truncation }),
    4000,
    "A length-truncated adjudication must retry once with a larger output allowance."
  );
  assert.equal(
    duplicateAlphaAdjudicationMaxTokens(5000, { attempt: 2, previousError: truncation }),
    8000,
    "The adaptive retry must remain bounded by the routine-model ceiling."
  );
  assert.equal(
    duplicateAlphaAdjudicationMaxTokens(2000, {
      attempt: 2,
      previousError: new Error("temporary network failure")
    }),
    2000,
    "Non-truncation retries must not spend a larger output allowance."
  );
}

{
  const obligations = [
    {
      case_id: "portfolio_1",
      role: "portfolio_reference",
      lifecycle_cohort: "portfolio_reference"
    },
    {
      case_id: "research_parent",
      role: "research_parent",
      lifecycle_cohort: "rejected",
      parent_strategy_id: "STRAT-REJECTED",
      evidence_stage: "forward_test",
      observed_failure_or_uncertainty: "The fixed time exit retained invalidated trades."
    }
  ];
  const adjudication = normalizeDuplicateAdjudicationCases({
    cases: [
      {
        case_id: "portfolio_1",
        same_core_alpha: false,
        material_difference: "trigger",
        reason: "The candidate uses a materially different entry trigger and signal."
      },
      {
        case_id: "research_parent",
        same_core_alpha: false,
        material_difference: "primary_exit",
        reason: "The primary thesis exit changes from time realization to price invalidation."
      }
    ],
    mechanism_reason: "Price invalidation directly addresses the observed persistence failure.",
    expected_effect: "Invalidated trades should terminate earlier without changing the entry thesis.",
    learning_delta: {
      parent_strategy_id: "MODEL-MUST-NOT-CHOOSE-PARENT",
      evidence_stage: "invented"
    }
  }, { obligations, adjudication_mode: "learning_delta" });
  assert.equal(adjudication.decision, "pass");
  assert.equal(adjudication.cases.length, 2);
  assert.deepEqual(adjudication.learning_delta, {
    parent_strategy_id: "STRAT-REJECTED",
    evidence_stage: "forward_test",
    observed_failure_or_uncertainty: "The fixed time exit retained invalidated trades.",
    changed_component: "primary_exit",
    mechanism_reason: "Price invalidation directly addresses the observed persistence failure.",
    expected_effect: "Invalidated trades should terminate earlier without changing the entry thesis."
  });
  assert.throws(
    () => normalizeDuplicateAdjudicationCases({ cases: [adjudication.cases[0]] }, {
      obligations,
      adjudication_mode: "learning_delta"
    }),
    /exactly one verdict for every evidence case/,
    "A partial multi-case response must fail closed."
  );
  const portfolioBlock = normalizeDuplicateAdjudicationCases({
    cases: [
      {
        case_id: "portfolio_1",
        same_core_alpha: true,
        material_difference: "none",
        reason: "Only the asset, timeframe, and parameter values differ."
      },
      {
        case_id: "research_parent",
        same_core_alpha: false,
        material_difference: "primary_exit",
        reason: "The primary thesis exit changes to price invalidation."
      }
    ]
  }, { obligations, adjudication_mode: "learning_delta" });
  assert.equal(portfolioBlock.decision, "block");
  assert.equal(portfolioBlock.same_core_alpha, true);
  assert.deepEqual(portfolioBlock.blocking_case, {
    case_id: "portfolio_1",
    role: "portfolio_reference",
    lifecycle_cohort: "portfolio_reference",
    matched_strategy_id: null
  });
  assert.equal(Object.hasOwn(portfolioBlock, "learning_delta"), false);
}

{
  assert.deepEqual(
    resolveDuplicateAlphaGate({
      decision_signal: "block_exact_core_portfolio_reference",
      binary_recommendation: "block",
      exact_core_match: true,
      retrieval_complete: true,
      match_cohort: "portfolio_reference",
      candidate_disposition: "discard_duplicate",
      matched_strategy_id: "STRAT-PASSED"
    }),
    {
      action: "block",
      block_kind: "duplicate",
      needs_adjudication: false,
      reason_code: "block_exact_core_portfolio_reference",
      decision_source: "deterministic",
      match_cohort: "portfolio_reference",
      adjudication_mode: null,
      candidate_disposition: "discard_duplicate",
      matched_strategy_id: "STRAT-PASSED"
    },
    "An exact portfolio-reference lifecycle core must hard-block without model adjudication."
  );

  for (const [cohort, disposition] of [
    ["candidate", "route_existing_candidate"],
    ["rejected", "route_rejected_refinement"]
  ]) {
    const resolution = resolveDuplicateAlphaGate({
      decision_signal: `block_exact_core_${cohort}`,
      binary_recommendation: "block",
      exact_core_match: true,
      retrieval_complete: true,
      match_cohort: cohort,
      candidate_disposition: disposition,
      matched_strategy_id: `STRAT-${cohort.toUpperCase()}`
    });
    assert.equal(resolution.action, "block");
    assert.equal(resolution.block_kind, "research_overlap");
    assert.equal(resolution.match_cohort, cohort);
    assert.equal(resolution.candidate_disposition, disposition);
  }

  assert.equal(
    resolveDuplicateAlphaGate({
      binary_recommendation: "pass",
      retrieval_complete: true
    }).action,
    "pass",
    "A clear pass may proceed only after complete retrieval."
  );

  const incompletePass = resolveDuplicateAlphaGate({
    binary_recommendation: "pass",
    retrieval_complete: false
  });
  assert.equal(incompletePass.action, "block");
  assert.equal(incompletePass.block_kind, "gate_failure");

  const middleBand = resolveDuplicateAlphaGate({
    decision_signal: "adjudicate_learning_delta",
    binary_recommendation: "adjudicate",
    retrieval_complete: true,
    match_cohort: "rejected",
    adjudication_mode: "learning_delta",
    candidate_disposition: "proceed_if_learning_delta",
    matched_strategy_id: "STRAT-REJECTED"
  });
  assert.equal(middleBand.action, "adjudicate");
  assert.equal(middleBand.needs_adjudication, true);
  assert.equal(middleBand.adjudication_mode, "learning_delta");
  assert.equal(middleBand.candidate_disposition, "proceed_if_learning_delta");

  const inconclusive = resolveDuplicateAlphaGate({
    decision_signal: "block_inconclusive",
    retrieval_complete: false
  });
  assert.equal(inconclusive.action, "block");
  assert.equal(inconclusive.block_kind, "gate_failure");

  const missingV3Signal = resolveDuplicateAlphaGate({
    duplicate_alpha_verdict: "not_duplicate",
    retrieval_complete: true
  });
  assert.equal(missingV3Signal.action, "block");
  assert.equal(missingV3Signal.block_kind, "gate_failure");
  assert.equal(missingV3Signal.reason_code, "block_policy_signal_missing");
}

{
  const materialDifferenceReasons = {
    reference: "The candidate uses a materially different reference level and market anchor.",
    setup: "The candidate requires a materially different setup regime and formation.",
    trigger: "The candidate uses a materially different entry trigger and signal.",
    direction: "The candidate has materially different directional behavior and trades contrarian.",
    entry_time_structure: "The candidate uses a different entry time structure and event sequence.",
    primary_exit: "The primary thesis exit changes to price invalidation instead of time realization."
  };
  for (const [materialDifference, reason] of Object.entries(materialDifferenceReasons)) {
    assert.deepEqual(
      normalizeBinaryDuplicateAdjudication({
        decision: "pass",
        same_core_alpha: false,
        material_difference: materialDifference,
        reason
      }),
      {
        decision: "pass",
        same_core_alpha: false,
        material_difference: materialDifference,
        reason
      },
      `A materially different ${materialDifference} may justify an autonomous pass.`
    );
  }
  for (const reason of [
    "The economic exit changes from a session-close time boundary to opposite-signal closure.",
    "The holding-period exit is replaced by thesis invalidation, changing economic realization rather than its numeric timing."
  ]) {
    assert.equal(
      normalizeBinaryDuplicateAdjudication({
        decision: "pass",
        same_core_alpha: false,
        material_difference: "primary_exit",
        reason
      }).decision,
      "pass",
      "An economically different time-boundary exit mode must be admissible as a primary-exit difference."
    );
  }
  for (const reason of [
    "Only the time boundary parameter changes from 8 to 12 completed bars.",
    "Merely the session-close exit hour changes from 20 to 21."
  ]) {
    assert.throws(
      () => normalizeBinaryDuplicateAdjudication({
        decision: "pass",
        same_core_alpha: false,
        material_difference: "primary_exit",
        reason
      }),
      /context-only change/,
      "A numeric time-exit adjustment must remain context-only."
    );
  }
  assert.deepEqual(
    normalizeBinaryDuplicateAdjudication({
      decision: "block",
      same_core_alpha: true,
      material_difference: "none",
      reason: "Only the asset, timeframe, and parameter values differ."
    }),
    {
      decision: "block",
      same_core_alpha: true,
      material_difference: "none",
      reason: "Only the asset, timeframe, and parameter values differ."
    }
  );
  assert.throws(
    () => normalizeBinaryDuplicateAdjudication({
      decision: "pass",
      same_core_alpha: false,
      material_difference: "filter",
      reason: "A volume filter was added."
    }),
    /material lifecycle-core difference/,
    "Filters, numeric exit changes, stops, parameters, asset, and timeframe must not justify a pass."
  );
  assert.throws(
    () => normalizeBinaryDuplicateAdjudication({
      decision: "pass",
      same_core_alpha: true,
      material_difference: "trigger",
      reason: "Contradictory evidence."
    }),
    /requires a material lifecycle-core difference/
  );
  assert.throws(
    () => normalizeBinaryDuplicateAdjudication({
      decision: "review",
      same_core_alpha: false,
      material_difference: "trigger",
      reason: "Human review requested."
    }),
    /must be block or pass/,
    "Adjudication must not introduce a human-review state."
  );

}

{
  const attempts = [];
  const malformedOutcome = await runDuplicateAlphaCheckWithRetry({
    check: async (attempt) => {
      attempts.push(attempt);
      return normalizeBinaryDuplicateAdjudication({
        decision: "pass",
        same_core_alpha: false,
        material_difference: "filter",
        reason: "Invalid pass evidence."
      });
    },
    retryDelayMs: 0
  });
  assert.equal(malformedOutcome.ok, false);
  assert.equal(malformedOutcome.retry_count, 1);
  assert.deepEqual(attempts, [1, 2]);
  const terminalResolution = resolveDuplicateAlphaGate({
    decision_signal: "block_inconclusive",
    retrieval_complete: false
  });
  assert.equal(terminalResolution.action, "block");
  assert.equal(terminalResolution.block_kind, "gate_failure");
}

{
  const nowMs = Date.parse("2026-07-29T00:00:00.000Z");
  const firstFailure = updateDuplicateGateFailureState({}, "retrieval_unavailable", {
    now_ms: nowMs,
    failure_threshold: 2,
    cooldown_ms: 60_000
  });
  assert.equal(firstFailure.consecutive_failures, 1);
  assert.equal(firstFailure.probe_required, false);

  const adjudicationOutcome = duplicateGateBackendOutcome({
    duplicate_alpha_verdict: "check_failed",
    failure_stage: "binary_adjudication",
    failure_class: "adjudication_unavailable"
  });
  assert.equal(adjudicationOutcome, "success");
  assert.equal(duplicateGateBackendOutcome({
    duplicate_alpha_verdict: "check_failed",
    failure_stage: "binary_adjudication",
    failure_class: "evidence_truncated"
  }), "success");
  const candidateLocal = updateDuplicateGateFailureState(firstFailure, adjudicationOutcome, {
    now_ms: nowMs + 500,
    failure_threshold: 2,
    cooldown_ms: 60_000
  });
  assert.equal(candidateLocal.consecutive_failures, 0);
  assert.equal(candidateLocal.probe_required, false);
  assert.equal(
    updateDuplicateGateFailureState(firstFailure, "adjudication_unavailable", {
      now_ms: nowMs + 500,
      failure_threshold: 2,
      cooldown_ms: 60_000
    }).consecutive_failures,
    1,
    "Even a misrouted adjudication outcome must not increment backend failures."
  );

  const secondFailure = updateDuplicateGateFailureState(firstFailure, "retrieval_unavailable", {
    now_ms: nowMs + 1_000,
    failure_threshold: 2,
    cooldown_ms: 60_000
  });
  assert.equal(secondFailure.consecutive_failures, 2);
  assert.equal(secondFailure.probe_required, true);
  assert.equal(duplicateGateBackendOutcome({
    duplicate_alpha_verdict: "check_failed",
    failure_stage: "retrieval",
    failure_class: "retrieval_unavailable"
  }), "retrieval_unavailable");
  assert.deepEqual(
    duplicateGateCooldownStatus(secondFailure, { now_ms: nowMs + 2_000 }),
    {
      ready: false,
      active: true,
      needs_probe: false,
      retry_after_ms: 59_000,
      cooldown_until: "2026-07-29T00:01:01.000Z"
    }
  );
  assert.equal(
    duplicateGateCooldownStatus(secondFailure, { now_ms: nowMs + 62_000 }).needs_probe,
    true,
    "A cooldown expiry must require a cheap health probe before more idea generation."
  );
  const recovered = updateDuplicateGateFailureState(secondFailure, "probe_ok", {
    now_ms: nowMs + 63_000
  });
  assert.equal(recovered.consecutive_failures, 0);
  assert.equal(recovered.probe_required, false);
  assert.equal(duplicateGateCooldownStatus(recovered, { now_ms: nowMs + 64_000 }).ready, true);
}

{
  assert.deepEqual(
    selectRecentDuplicateConcepts([
      {
        event: "candidate.duplicate_skipped",
        duplicate_concept: "NR7 breakout",
        reason_code: "block_exact_core_portfolio_reference",
        match_cohort: "portfolio_reference"
      },
      {
        event: "candidate.duplicate_skipped",
        duplicate_concept: "nr7 BREAKOUT",
        reason_code: "block_strong_portfolio_reference_match",
        match_cohort: "portfolio_reference"
      },
      {
        event: "candidate.duplicate_skipped",
        duplicate_concept: "Donchian contraction breakout",
        reason_code: "block_strong_portfolio_reference_match",
        match_cohort: "portfolio_reference"
      },
      {
        event: "candidate.duplicate_skipped",
        duplicate_concept: "Candidate research overlap",
        reason_code: "block_exact_core_candidate",
        match_cohort: "candidate"
      },
      {
        event: "candidate.duplicate_skipped",
        duplicate_concept: "Rejected refinement lineage",
        reason_code: "block_exact_core_rejected",
        match_cohort: "rejected"
      },
      {
        event: "candidate.duplicate_skipped",
        duplicate_concept: "Legacy unknown-cohort duplicate",
        reason_code: "block_exact_core"
      },
      {
        event: "candidate.duplicate_skipped",
        duplicate_concept: "Infrastructure failure",
        reason_code: "gate_failure"
      },
      {
        event: "candidate.duplicate_check_failed",
        duplicate_concept: "Not a duplicate concept",
        reason_code: "gate_failure"
      }
    ], 20),
    ["NR7 breakout", "Donchian contraction breakout"],
    "Only bounded, unique portfolio-reference duplicates should guide later fresh-idea exclusions."
  );
}

{
  const attempts = [];
  const waits = [];
  const retries = [];
  const outcome = await runDuplicateAlphaCheckWithRetry({
    check: async (attempt) => {
      attempts.push(attempt);
      return { duplicate_alpha_verdict: "not_duplicate" };
    },
    wait: async (delay) => waits.push(delay),
    onRetry: async (retry) => retries.push(retry)
  });

  assert.equal(outcome.ok, true);
  assert.equal(outcome.value.duplicate_alpha_verdict, "not_duplicate");
  assert.equal(outcome.attempt_count, 1);
  assert.equal(outcome.retry_count, 0);
  assert.deepEqual(attempts, [1]);
  assert.deepEqual(waits, []);
  assert.deepEqual(retries, []);
}

{
  const attempts = [];
  const previousErrors = [];
  const waits = [];
  const retries = [];
  const outcome = await runDuplicateAlphaCheckWithRetry({
    check: async (attempt, previousError) => {
      attempts.push(attempt);
      previousErrors.push(previousError?.message || null);
      if (attempt === 1) throw new Error("temporary backend outage");
      return { duplicate_alpha_verdict: "possible_duplicate" };
    },
    wait: async (delay) => waits.push(delay),
    onRetry: async ({ attempt, next_attempt, max_attempts }) => {
      retries.push({ attempt, next_attempt, max_attempts });
    },
    retryDelayMs: 37
  });

  assert.equal(outcome.ok, true);
  assert.equal(outcome.value.duplicate_alpha_verdict, "possible_duplicate");
  assert.equal(outcome.attempt_count, 2);
  assert.equal(outcome.retry_count, 1);
  assert.deepEqual(attempts, [1, 2]);
  assert.deepEqual(previousErrors, [null, "temporary backend outage"]);
  assert.deepEqual(waits, [37]);
  assert.deepEqual(retries, [{ attempt: 1, next_attempt: 2, max_attempts: 2 }]);
}

{
  const attempts = [];
  const outcome = await runDuplicateAlphaCheckWithRetry({
    check: async (attempt) => {
      attempts.push(attempt);
      throw new Error(`permanent backend outage ${attempt}`);
    }
  });

  assert.equal(outcome.ok, false);
  assert.equal(outcome.attempt_count, 2);
  assert.equal(outcome.retry_count, 1);
  assert.deepEqual(attempts, [1, 2]);
  assert.match(outcome.error.message, /permanent backend outage 2/);
}

{
  const attempts = [];
  const outcome = await runDuplicateAlphaCheckWithRetry({
    check: async (attempt) => {
      attempts.push(attempt);
      const error = new Error("deterministically incomplete adjudication evidence");
      error.retryable = false;
      throw error;
    }
  });
  assert.equal(outcome.ok, false);
  assert.equal(outcome.attempt_count, 1);
  assert.equal(outcome.retry_count, 0);
  assert.deepEqual(attempts, [1], "A deterministic evidence failure must not waste the model retry.");
}

{
  let attempts = 0;
  const outcome = await runDuplicateAlphaCheckWithRetry({
    check: async () => {
      attempts += 1;
      if (attempts === 1) throw new Error("retry me");
      return "recovered";
    },
    onRetry: async () => {
      throw new Error("telemetry unavailable");
    },
    wait: async () => {
      throw new Error("delay hook unavailable");
    }
  });

  assert.equal(outcome.ok, true);
  assert.equal(outcome.value, "recovered");
  assert.equal(attempts, 2, "Telemetry failures must not consume or prevent the one retry.");
}

await assert.rejects(
  () => runDuplicateAlphaCheckWithRetry(),
  /requires a check function/
);

const researchCycle = sourceSection(
  runner,
  "async function runResearchCycle",
  "async function processCandidatePipeline"
);
const candidatePipeline = sourceSection(
  runner,
  "async function processCandidatePipeline",
  "async function rejectConditionlessCandidateAfterPipelineFailure"
);
const duplicateCheck = sourceSection(
  runner,
  "async function checkDuplicateAlpha",
  "function compactDuplicateAlphaCheck"
);
const repairCandidate = sourceSection(
  runner,
  "async function repairCandidate",
  "function relabelFreeCandidateFromSemanticReview"
);
const structuredSearch = sourceSection(
  server,
  "async function structuredAlphaMatches",
  "function hasCoreBacktestMetrics"
);
const atomicCoreClaim = sourceSection(
  server,
  "async function assertFreshAlphaCoreClaimAvailable",
  "async function assertAlphaCoreMaterializationComplete"
);
const lessonProfile = sourceSection(
  server,
  "function buildLessonProfile",
  "function lessonEmbeddingText"
);
const enrichLessons = sourceSection(
  server,
  "async function enrichMemoryMatches",
  "function normalizeMemorySearchFilters"
);
const fallbackLessons = sourceSection(
  server,
  "async function fallbackLessonMatchesFromDb",
  "async function structuredAlphaMatches"
);
const hydrateCatalog = sourceSection(
  server,
  "function hydrateAlphaCatalogVectorMatches",
  "function mergedAlphaEvidenceMatches"
);
const memorySearch = sourceSection(
  server,
  '"memory.search_similar_alpha"',
  '"memory.write_event"'
);

assert.ok(
  researchCycle.includes("generateCandidateIdeaWithRetries")
    && !researchCycle.includes("generateCandidateSourceWithRetries"),
  "A research cycle must produce the source-free idea before entering the candidate pipeline."
);
assertOrdered(
  candidatePipeline,
  [
    "await checkDuplicateAlpha",
    "await ensureCandidateStrategyNameUnique",
    "await generateCandidateSourceWithRetries",
    "await validateWithRepairs",
    "await compileWithRepairs"
  ],
  "De-duplication must run before naming, source generation, validation, and compilation."
);
{
  const sourceGenerationIndex = candidatePipeline.indexOf("await generateCandidateSourceWithRetries");
  const terminalGateBranches = candidatePipeline.slice(0, sourceGenerationIndex);
  assert.ok(
    sourceGenerationIndex > 0
      && terminalGateBranches.includes('duplicate_alpha_verdict === "check_failed"')
      && terminalGateBranches.includes('duplicate_alpha_verdict === "possible_duplicate"')
      && terminalGateBranches.match(/return\s*\{/g)?.length >= 2,
    "Both binary block paths must return before source generation can begin."
  );
}
assert.ok(
  candidatePipeline.includes('duplicate_alpha_verdict === "check_failed"')
    && candidatePipeline.includes('strategy_status: "duplicate_check_failed"')
    && candidatePipeline.includes("no retry was queued"),
  "An exhausted check must terminate this candidate and record the handled failure."
);
assert.ok(
  candidatePipeline.includes('duplicate_alpha_verdict === "possible_duplicate"')
    && candidatePipeline.includes('strategy_status: "duplicate_skipped"'),
  "A possible duplicate must be skipped before source generation."
);
assert.ok(
  runner.includes("const { source: _source, ...shape } = candidateJsonShape(compact);")
    && runner.includes('Object.hasOwn(raw, "source")')
    && runner.includes("Candidate idea response must not include a source field")
    && runner.includes("const guardedRaw = applyCandidateIdeaFamilyGuard(raw, seed);")
    && /normalizeCandidate\(guardedRaw,\s*seed,\s*\{[\s\S]*?requireSource:\s*false,[\s\S]*?alphaSpecLocked:\s*true[\s\S]*?\}\)/.test(runner),
  "The idea schema must exclude and reject source, apply the pre-gate family guard, and then lock the approved alpha specification."
);
assert.ok(
  runner.includes('requirePlainObject(alpha.primary_exit, "candidate alpha_signature.primary_exit")')
    && runner.includes('"non_replaceable_setup"')
    && runner.includes('"entry_time_structure"')
    && runner.includes("alpha_signature.primary_exit.mode must equal candidate primary_exit_mode"),
  "Fresh ideas must declare a complete, internally consistent lifecycle core including setup, timing, and primary exit."
);
assert.ok(
  repairCandidate.includes('source: requireNonEmptyString(repaired?.source, "repaired candidate source")')
    && repairCandidate.includes("return { ...candidate, source: normalized.source, source_origin: normalized.source_origin }")
    && runner.includes("if (candidate.alpha_spec_locked) return null;"),
  "Post-gate repairs must not silently relabel or mutate the locked alpha specification."
);
assert.ok(
  duplicateCheck.includes("runDuplicateAlphaCheckWithRetry")
    && duplicateCheck.includes("resolveDuplicateAlphaGate")
    && duplicateCheck.includes("adjudicateDuplicateAlpha")
    && duplicateCheck.includes("normalizeDuplicateAdjudicationCases")
    && duplicateCheck.includes("adjudication_mode: adjudicationMode")
    && duplicateCheck.includes("obligations")
    && duplicateCheck.includes("learning_delta")
    && duplicateCheck.includes("primary_exit")
    && duplicateCheck.includes("Backbone rules are core evidence")
    && duplicateCheck.includes("...duplicateAlphaAttemptTelemetry(searchAudit, adjudication)")
    && duplicateCheck.includes("retrieval_attempt_count: duplicate.retrieval_attempt_count")
    && duplicateCheck.includes("adjudication_attempt_count: duplicate.adjudication_attempt_count")
    && duplicateCheck.includes('exclude_strategy_id: candidate.strategy_id')
    && duplicateCheck.includes('exclude_variant_id: candidate.variant_id')
    && duplicateCheck.includes("Duplicate-alpha search was inconclusive")
    && duplicateCheck.includes('failure_policy: "fail_closed"'),
  "The runner must preserve variant/core cases and rule evidence, expose stage-correct retry telemetry, exclude self-matches, validate lifecycle/learning deltas, and fail closed."
);
assert.ok(
  runner.includes('duplicateAlphaAdjudicationEvidenceKey({')
    && runner.includes('["rules", scores.rules]')
    && runner.includes("canonicalAlphaRuleText(alphaSignature)"),
  "Adjudication must deduplicate by variant/core identity and present the scorer's compact rule evidence."
);
assert.ok(
  runner.includes("duplicateAlphaAdjudicationMaxTokens")
    && runner.includes("enforceDuplicateAlphaAdjudicationPromptBudget(messages)")
    && runner.includes("duplicateAdjudicationObligations")
    && runner.includes("portfolioMatches.length > duplicateAlphaAdjudicationPolicy.portfolio_case_limit")
    && !runner.includes(".slice(0, duplicateAlphaAdjudicationPolicy.portfolio_case_limit)")
    && runner.includes('adjudication.blocking_case?.role === "portfolio_reference"')
    && runner.includes('"research_parent", "research_parent"')
    && runner.includes('failureClass: "retrieval_unavailable"')
    && runner.includes("duplicateGateBackendOutcome")
    && runner.includes('duplicateAdjudicationMaxTokens: intEnv("TIRO_AUTONOMOUS_DUPLICATE_ADJUDICATION_MAX_TOKENS", 8000)')
    && runner.includes('return "TIRO_AUTONOMOUS_DUPLICATE_ADJUDICATION_MAX_TOKENS"')
    && runner.includes("Reduce the duplicate-adjudication evidence payload"),
  "Binary adjudication must use its purpose-specific token setting, adaptive bounded retry, and accurate operator guidance."
);
{
  const lengthRecovery = sourceSection(runner, "function modelLengthRecovery", "function modelCallFailureDetails");
  assert.ok(
    lengthRecovery.includes('if (purpose === "duplicate_alpha_binary_adjudication") return null;')
      && !lengthRecovery.includes('nextMaxTokens = Math.min(5000'),
    "Duplicate adjudication must have only its one outer retry and at most two model calls."
  );
}
assert.ok(
  researchCycle.includes('work_item_status: "completed"')
    && researchCycle.includes("handled_error: duplicateCheckFailed")
    && runner.includes('error_code: duplicateCheckFailed ? "duplicate_alpha_check_unavailable" : null'),
  "An exhausted duplicate check must be a handled block: finish the work item and move on."
);
assert.ok(
  !candidatePipeline.includes("enqueue")
    && !candidatePipeline.includes("human_review")
    && !candidatePipeline.includes("needs_human")
    && candidatePipeline.includes("no retry was queued"),
  "A blocked or unavailable duplicate gate must not queue work or wait for a human decision."
);
assert.ok(
  duplicateCheck.includes("queue_retry: false")
    && duplicateCheck.includes("human_attention_required: false")
    && duplicateCheck.includes('candidate_action: "blocked_and_discarded"'),
  "Every lifecycle-aware gate failure must be a final autonomous block with no retry queue or human dependency."
);
assert.ok(
  runner.includes("ensureDuplicateGateReadyForFreshCandidate")
    && runner.includes("duplicateGateCooldownStatus")
    && runner.includes('"candidate.duplicate_gate_cooldown_started"')
    && runner.includes('"candidate.duplicate_gate_probe"')
    && runner.includes("Fresh idea generation is cooling down")
    && runner.includes("human_attention_required: false"),
  "Repeated backend failures must pause only fresh idea generation and recover through an autonomous health probe."
);
assert.ok(
  runner.includes("selectRecentDuplicateConcepts")
    && runner.includes("recent_duplicate_concepts")
    && runner.includes("duplicate_concept_eligible"),
  "Only genuine duplicate blocks should feed the bounded recent-concept exclusions for later idea generation."
);
assert.ok(
  structuredSearch.includes("FROM strategy s")
    && structuredSearch.includes("FROM strategy_variant sv")
    && structuredSearch.includes("FROM lesson l")
    && structuredSearch.includes("LIMIT 1500")
    && structuredSearch.includes("excludeStrategyId")
    && structuredSearch.includes("excludeVariantId")
    && structuredSearch.includes("WITH condition_evidence AS")
    && structuredSearch.includes("GROUP BY sc.strategy_id, sc.variant_id")
    && structuredSearch.includes("AND ce.variant_id = s.current_variant_id")
    && structuredSearch.includes("AND ce.variant_id = sv.variant_id")
    && structuredSearch.includes("best_condition_status")
    && structuredSearch.includes("condition_status_counts_json")
    && structuredSearch.includes("prior_learning_delta")
    && structuredSearch.includes("prior_learning_lineage")
    && structuredSearch.includes("prior_learning_outcome")
    && structuredSearch.includes("cohort_catalog_matches")
    && structuredSearch.includes("catalog_hydration"),
  "Structured de-duplication must scan full history and retain live lifecycle/condition evidence in separate decision cohorts."
);
assert.ok(
  structuredSearch.includes("resolveDuplicateAlphaVariantLifecycleEvidence({")
    && structuredSearch.includes("current_variant_id: row.current_variant_id")
    && structuredSearch.includes('lifecycle_basis: variantLifecycleEvidence?.lifecycle_basis || "current_strategy"'),
  "Historical variants must use their own condition/outcome evidence instead of inheriting the strategy aggregate cohort."
);
assert.ok(
  structuredSearch.includes("const key = duplicateAlphaCatalogHydrationKey(row)")
    && !structuredSearch.includes("catalogHydration.set(`strategy:${row.strategy_id}`")
    && hydrateCatalog.includes("metadata.variant_id ? `strategy_variant:${metadata.variant_id}`")
    && hydrateCatalog.includes("metadata.strategy_id ? `strategy:${metadata.strategy_id}`"),
  "Strategy and variant vector hydration must remain namespaced so a historical variant cannot replace the current strategy row."
);
assert.ok(
  atomicCoreClaim.includes("selectDuplicateAlphaLifecycleConflict(conflicts)")
    && atomicCoreClaim.includes("sc.variant_id = catalog.variant_id")
    && atomicCoreClaim.includes("learning_outcome_json")
    && atomicCoreClaim.includes("resolveDuplicateAlphaVariantLifecycleEvidence({")
    && !atomicCoreClaim.includes("LIMIT 1\n    `,"),
  "Atomic exact-core conflicts must derive live variant cohorts and select portfolio, candidate, then rejected deterministically."
);
assert.ok(
  lessonProfile.includes("current_variant_id !== undefined")
    && lessonProfile.includes("resolveDuplicateAlphaVariantLifecycleEvidence({")
    && lessonProfile.includes("lifecycle_basis_at_index")
    && enrichLessons.includes("sc.variant_id = l.variant_id")
    && enrichLessons.includes("current_variant_id: row.current_variant_id")
    && enrichLessons.includes("lifecycle_cohort: profile.lifecycle_cohort")
    && fallbackLessons.includes("sc.variant_id = l.variant_id")
    && fallbackLessons.includes("lifecycle_cohort: profile.lifecycle_cohort")
    && !enrichLessons.includes("has_stored_for_review")
    && !fallbackLessons.includes("has_stored_for_review"),
  "Lesson retrieval must label historical variants from their own outcome/condition evidence while keeping lessons supplemental."
);
assert.ok(
  runner.includes("duplicateCheckWithLearningLineage")
    && runner.includes("candidateWithInheritedLearningLineage")
    && runner.includes("learning_lineage")
    && runner.includes("learning_outcome"),
  "A passed research-side learning delta must survive same-core descendants and remain paired with its empirical outcome."
);
assert.ok(
  server.includes('from "../../../services/alpha_core_v3.mjs"')
    && alphaCoreSource.includes("canonicalAlphaRuleText")
    && alphaCoreSource.includes("canonicalAlphaPrimaryExit")
    && server.includes("structuredAlphaEvidence")
    && server.includes("materialCoreFields")
    && server.includes("backbone_rules_json")
    && server.includes("non_replaceable_setup")
    && server.includes("entry_time_structure")
    && server.includes("primary_exit_trigger"),
  "PostgreSQL fallback must compare the complete V3 lifecycle core rather than names or context."
);
assert.ok(
  structuredSearch.includes("authoritative_full_catalog_scan")
    && structuredSearch.includes("assertAlphaCoreMaterializationComplete")
    && server.includes("const decisionEvidenceLimit = Math.min(5, top_k)")
    && server.includes("mergedAlphaEvidenceMatches([cohortEvidence[cohort].review_matches], decisionEvidenceLimit)"),
  "Fuzzy de-duplication must retain the authoritative full catalog and preserve up to five live decision matches per cohort."
);
assert.ok(
  memorySearch.includes("Promise.allSettled")
    && memorySearch.includes('"postgres_fallback"')
    && memorySearch.includes('"semantic_match_only"')
    && memorySearch.includes('"inconclusive"')
    && memorySearch.includes("search_health")
    && memorySearch.includes("hydrateAlphaCatalogVectorMatches")
    && memorySearch.includes('lifecycle_authority === "postgres_live"')
    && memorySearch.includes("cohortCatalogMatches")
    && memorySearch.includes("cohortEvidence")
    && memorySearch.includes('decisionSignal = "adjudicate_learning_delta"')
    && !memorySearch.includes("structuredMatches.some((match) => match.metadata?.exact_core_match"),
  "Postgres/vector failures must remain independent, while only live-hydrated catalog cohorts—not lessons—may hard-block."
);
assert.ok(
  server.includes("duplicate_alpha_check_json")
    && server.includes("duplicate_alpha_check: z.record(z.unknown()).optional()"),
  "The compact duplicate check must be persisted with future strategy variants."
);

console.log(JSON.stringify({
  ok: true,
  contract: "duplicate_alpha_v3_policy",
  retry_policy: duplicateAlphaRetryPolicy,
  checks: {
    bounded_retry_behavior: true,
    binary_gate_and_material_pass_evidence: true,
    lifecycle_aware_gate_routing: true,
    learning_delta_validation: true,
    complete_exit_aware_core_contract: true,
    invalid_adjudication_blocks_after_one_retry: true,
    autonomous_cooldown_and_probe_recovery: true,
    bounded_recent_duplicate_concepts: true,
    idea_first_flow: true,
    fail_closed_candidate_handling: true,
    handled_failure_moves_on_without_queue_or_human: true,
    locked_alpha_repairs: true,
    full_catalog_hybrid_search: true,
    future_variant_audit_metadata: true
  }
}, null, 2));
