import { alphaCorePolicyVersion } from "../alpha_core_v3.mjs";

const DUPLICATE_ALPHA_MAX_ATTEMPTS = 2;
const DUPLICATE_ALPHA_ADJUDICATION_MIN_TOKENS = 600;
const DUPLICATE_ALPHA_ADJUDICATION_MAX_TOKENS = 8000;
const MATERIAL_DIFFERENCE_TYPES = new Set([
  "reference",
  "setup",
  "trigger",
  "direction",
  "entry_time_structure",
  "primary_exit"
]);

export const duplicateAlphaV3Policy = Object.freeze({
  policy_version: "v3",
  lifecycle_policy_version: "lifecycle_aware_v1",
  core_policy_version: alphaCorePolicyVersion,
  backend_failure_threshold: 2,
  backend_failure_cooldown_ms: 30 * 60 * 1000,
  recent_duplicate_concept_limit: 20
});

export const duplicateAlphaAdjudicationPolicy = Object.freeze({
  policy_version: "compact_cases_v2",
  reason_policy_version: "component_evidence_retry_v1",
  // One bounded request must accommodate five complete portfolio cases and one research parent.
  prompt_max_chars: 64000,
  portfolio_case_limit: 5
});

export function duplicateAlphaAdjudicationEvidenceKey(value = {}) {
  const cohort = normalizedToken(value.lifecycle_cohort) || "unknown";
  const strategyId = compactText(value.strategy_id, 160) || "unowned";
  const variantId = compactText(value.variant_id, 160);
  const coreFingerprint = compactText(value.core_fingerprint, 160);
  const fallbackId = compactText(value.record_id || value.id, 200)
    || compactText(JSON.stringify(value.core || {}), 500)
    || "unidentified";
  return [cohort, strategyId, variantId || coreFingerprint || fallbackId, coreFingerprint].join(":");
}

export function duplicateAlphaCatalogHydrationKey(value = {}) {
  const recordKind = normalizedToken(value.record_kind);
  const strategyId = compactText(value.strategy_id, 160);
  const variantId = compactText(value.variant_id, 160);
  if (recordKind === "strategy_variant" && variantId) return `strategy_variant:${variantId}`;
  if (recordKind === "strategy" && strategyId) return `strategy:${strategyId}`;
  return "";
}

export function selectDuplicateAlphaLifecycleConflict(values = []) {
  const cohortRank = {
    portfolio_reference: 4,
    candidate: 3,
    rejected: 2,
    unknown: 1
  };
  return [...(Array.isArray(values) ? values : [])]
    .sort((left, right) => (
      (cohortRank[normalizedToken(right?.lifecycle_cohort)] || 0)
        - (cohortRank[normalizedToken(left?.lifecycle_cohort)] || 0)
      || Number(normalizedToken(right?.record_kind) === "strategy")
        - Number(normalizedToken(left?.record_kind) === "strategy")
      || compactText(left?.strategy_id, 160).localeCompare(compactText(right?.strategy_id, 160))
      || compactText(left?.variant_id, 160).localeCompare(compactText(right?.variant_id, 160))
    ))[0] || null;
}

export function resolveDuplicateAlphaVariantLifecycleEvidence(value = {}) {
  const variantId = compactText(value.variant_id, 160);
  const currentVariantId = compactText(value.current_variant_id, 160);
  const inheritedCohort = normalizedToken(value.inherited_cohort) || "unknown";
  if (variantId && currentVariantId && variantId === currentVariantId) {
    return {
      lifecycle_cohort: inheritedCohort,
      evidence_stage: null,
      lifecycle_reason: null,
      lifecycle_basis: "current_variant"
    };
  }

  const conditionStatus = normalizedToken(value.best_condition_status);
  const learningOutcome = value.learning_outcome && typeof value.learning_outcome === "object"
    && !Array.isArray(value.learning_outcome)
    ? value.learning_outcome
    : {};
  const outcomeResult = normalizedToken(learningOutcome.result);
  const outcomeStage = compactText(learningOutcome.terminal_stage, 80);
  const outcomeReason = compactText(learningOutcome.reason, 360);
  if (conditionStatus === "stored_for_review" || outcomeResult === "stored_for_review") {
    return {
      lifecycle_cohort: "portfolio_reference",
      evidence_stage: outcomeStage || "stored_for_review",
      lifecycle_reason: outcomeReason
        || "This historical variant independently reached stored_for_review.",
      lifecycle_basis: "independent_stored_for_review"
    };
  }
  if (conditionStatus === "rejected" || outcomeResult === "rejected") {
    return {
      lifecycle_cohort: "rejected",
      evidence_stage: outcomeStage || "recorded_evaluation",
      lifecycle_reason: outcomeReason
        || "This historical variant has an empirical terminal rejection.",
      lifecycle_basis: "empirical_terminal_reject"
    };
  }

  const evidenceStage = outcomeStage || conditionStatus || "unobserved";
  return {
    lifecycle_cohort: "candidate",
    evidence_stage: evidenceStage,
    lifecycle_reason: evidenceStage === "unobserved"
      ? "This historical variant has no terminal empirical outcome; efficacy remains uncertain."
      : `This historical variant has no terminal empirical outcome after ${evidenceStage}; efficacy remains uncertain.`,
    lifecycle_basis: "historical_variant_uncertain"
  };
}

export async function runDuplicateAlphaCheckWithRetry({
  check,
  wait = async () => {},
  onRetry = async () => {},
  retryDelayMs = 1000
} = {}) {
  if (typeof check !== "function") {
    throw new TypeError("runDuplicateAlphaCheckWithRetry requires a check function.");
  }

  let lastError = null;
  let attemptCount = 0;
  for (let attempt = 1; attempt <= DUPLICATE_ALPHA_MAX_ATTEMPTS; attempt += 1) {
    attemptCount = attempt;
    try {
      const value = await check(attempt, lastError);
      return {
        ok: true,
        value,
        attempt_count: attempt,
        retry_count: attempt - 1
      };
    } catch (error) {
      lastError = error;
      if (error?.retryable === false || attempt >= DUPLICATE_ALPHA_MAX_ATTEMPTS) break;

      try {
        await onRetry({
          error,
          attempt,
          next_attempt: attempt + 1,
          max_attempts: DUPLICATE_ALPHA_MAX_ATTEMPTS
        });
      } catch {
        // Telemetry must not prevent the single bounded retry.
      }
      try {
        await wait(Math.max(0, Number(retryDelayMs) || 0));
      } catch {
        // A delay-hook failure must not prevent the actual retry.
      }
    }
  }

  return {
    ok: false,
    error: lastError,
    attempt_count: attemptCount,
    retry_count: Math.max(0, attemptCount - 1)
  };
}

export const duplicateAlphaRetryPolicy = Object.freeze({
  max_attempts: DUPLICATE_ALPHA_MAX_ATTEMPTS,
  max_retries: DUPLICATE_ALPHA_MAX_ATTEMPTS - 1
});

export function duplicateAlphaAttemptTelemetry(searchAudit = {}, adjudication = null) {
  const retrievalAttemptCount = Math.max(1, Math.trunc(finiteOr(searchAudit.attempt_count, 1)));
  const retrievalRetryCount = Math.max(0, Math.trunc(finiteOr(searchAudit.retry_count, 0)));
  if (!adjudication || typeof adjudication !== "object" || Array.isArray(adjudication)) {
    return {
      attempt_count: retrievalAttemptCount,
      retry_count: retrievalRetryCount
    };
  }

  const adjudicationAttemptCount = Math.max(1, Math.trunc(finiteOr(adjudication.attempt_count, 1)));
  const adjudicationRetryCount = Math.max(0, Math.trunc(finiteOr(adjudication.retry_count, 0)));
  return {
    attempt_count: adjudicationAttemptCount,
    retry_count: adjudicationRetryCount,
    retrieval_attempt_count: retrievalAttemptCount,
    retrieval_retry_count: retrievalRetryCount,
    adjudication_attempt_count: adjudicationAttemptCount,
    adjudication_retry_count: adjudicationRetryCount
  };
}

export function duplicateAlphaAdjudicationMaxTokens(
  configuredMaxTokens,
  { attempt = 1, previousError = null } = {}
) {
  const configured = Number(configuredMaxTokens);
  const base = Math.min(
    DUPLICATE_ALPHA_ADJUDICATION_MAX_TOKENS,
    Math.max(
      DUPLICATE_ALPHA_ADJUDICATION_MIN_TOKENS,
      Number.isFinite(configured) && configured > 0 ? Math.trunc(configured) : 8000
    )
  );
  if (Number(attempt) <= 1 || !isModelLengthTruncation(previousError)) return base;
  return Math.min(DUPLICATE_ALPHA_ADJUDICATION_MAX_TOKENS, base * 2);
}

export function isModelLengthTruncation(error) {
  return String(error?.finish_reason || "").toLowerCase() === "length"
    || (
      String(error?.failure_stage || "").toLowerCase() === "model_completion"
      && /\btruncated\b|\bfinish_reason\s*=?\s*length\b/i.test(String(error?.message || error || ""))
    );
}

export function resolveDuplicateAlphaGate(data = {}) {
  const signal = normalizedToken(data.decision_signal || data.suggested_band);
  const recommendation = normalizedToken(data.binary_recommendation);
  const exactCoreMatch = data.exact_core_match === true;
  const retrievalComplete = duplicateRetrievalComplete(data);
  const resolutionDetails = duplicateResolutionDetails(data);

  if (signal === "block_inconclusive") {
    return gateResolution("block", "gate_failure", false, "block_retrieval_inconclusive", "failure_policy", resolutionDetails);
  }
  if (exactCoreMatch || signal.startsWith("block_exact_core")) {
    return gateResolution(
      "block",
      resolutionDetails.match_cohort === "portfolio_reference" ? "duplicate" : "research_overlap",
      false,
      signal || "block_exact_core",
      "deterministic",
      resolutionDetails
    );
  }
  if (recommendation === "block" || signal.startsWith("block_strong")) {
    if (!retrievalComplete && !signal.startsWith("block_strong")) {
      return gateResolution("block", "gate_failure", false, "block_retrieval_incomplete", "failure_policy", resolutionDetails);
    }
    return gateResolution(
      "block",
      resolutionDetails.match_cohort === "portfolio_reference" ? "duplicate" : "research_overlap",
      false,
      signal || "block_strong_match",
      "deterministic",
      resolutionDetails
    );
  }
  if (recommendation === "pass" || signal === "pass_clear") {
    return retrievalComplete
      ? gateResolution("pass", null, false, "pass_clear", "deterministic", resolutionDetails)
      : gateResolution("block", "gate_failure", false, "block_retrieval_incomplete", "failure_policy", resolutionDetails);
  }
  if (recommendation === "adjudicate" || signal.startsWith("adjudicate")) {
    return retrievalComplete
      ? gateResolution(
        "adjudicate",
        null,
        true,
        signal || "adjudicate_middle_band",
        "retrieval",
        resolutionDetails
      )
      : gateResolution("block", "gate_failure", false, "block_retrieval_incomplete", "failure_policy", resolutionDetails);
  }

  return gateResolution(
    "block",
    "gate_failure",
    false,
    retrievalComplete ? "block_policy_signal_missing" : "block_retrieval_inconclusive",
    "failure_policy",
    resolutionDetails
  );
}

export function normalizeBinaryDuplicateAdjudication(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    throw new Error("Duplicate-alpha adjudication must return a JSON object.");
  }
  const decision = normalizedToken(raw.decision);
  if (!["block", "pass"].includes(decision)) {
    throw new Error("Duplicate-alpha adjudication decision must be block or pass.");
  }
  if (typeof raw.same_core_alpha !== "boolean") {
    throw new Error("Duplicate-alpha adjudication must include boolean same_core_alpha.");
  }
  const materialDifference = normalizedToken(raw.material_difference || "none");
  const reason = compactText(raw.reason, 360);
  if (!reason) {
    throw new Error("Duplicate-alpha adjudication must include a concise reason.");
  }
  if (decision === "pass") {
    if (raw.same_core_alpha !== false || !MATERIAL_DIFFERENCE_TYPES.has(materialDifference)) {
      throw new Error("A duplicate-alpha pass requires a material lifecycle-core difference.");
    }
    const allowedEvidence = {
      reference: /\b(reference|level|range|anchor|baseline|structure)\b/i,
      setup: /\b(setup|state|regime|condition|formation|pattern|structure)\b/i,
      trigger: /\b(trigger|entry|signal|cross|break|reversal)\b/i,
      direction: /\b(direction|directional|long|short|contrarian|trend)\b/i,
      entry_time_structure: /\b(entry time|time structure|timing|session structure|event time|sequence)\b/i,
      primary_exit: /\b(primary exit|thesis exit|price invalidation|realization|exit mode|structure break|volatility reversal|trailing|time[- ]boundary|time[- ]based (?:exit|realization)|holding[- ]period (?:exit|realization)|session[- ]close (?:exit|realization)|opposite[- ]signal)\b/i
    }[materialDifference];
    if (!allowedEvidence.test(reason)
      || /\b(?:only|solely|merely|just)\b.{0,100}\b(?:filter|exit (?:time|timing|hour)|asset|timeframe|parameter|period|session hour|stop(?: loss)?|safety flatten|risk)\b/i.test(reason)
      || /\b(?:only|solely|merely|just)\b.{0,100}\b(?:time[- ]boundary|time[- ]based exit|holding[- ]period|session[- ]close)\b.{0,80}\b(?:number|numeric|parameter|value|from\s+\d|to\s+\d|\d+\s*(?:bar|hour|minute|day)s?)\b/i.test(reason)) {
      throw new Error("A duplicate-alpha pass reason must evidence the stated core difference, not a context-only change.");
    }
  } else if (raw.same_core_alpha === false && MATERIAL_DIFFERENCE_TYPES.has(materialDifference)) {
    throw new Error("Duplicate-alpha block adjudication contradicts its material-difference evidence.");
  }
  return {
    decision,
    same_core_alpha: raw.same_core_alpha,
    material_difference: decision === "pass" ? materialDifference : "none",
    reason
  };
}

export function normalizeDuplicateAdjudicationCases(raw, options = {}) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    throw new Error("Duplicate-alpha adjudication must return a JSON object.");
  }
  const obligations = Array.isArray(options.obligations) ? options.obligations : [];
  if (!obligations.length) {
    throw new Error("Duplicate-alpha adjudication requires at least one evidence obligation.");
  }
  if (!Array.isArray(raw.cases) || raw.cases.length !== obligations.length) {
    throw new Error("Duplicate-alpha adjudication must return exactly one verdict for every evidence case.");
  }

  const obligationsById = new Map();
  for (const obligation of obligations) {
    const caseId = compactText(obligation?.case_id, 80);
    if (!caseId || obligationsById.has(caseId)) {
      throw new Error("Duplicate-alpha evidence obligations must have unique case IDs.");
    }
    obligationsById.set(caseId, obligation);
  }

  const seen = new Set();
  const cases = raw.cases.map((value) => {
    const caseId = compactText(value?.case_id, 80);
    const obligation = obligationsById.get(caseId);
    if (!obligation || seen.has(caseId)) {
      throw new Error("Duplicate-alpha adjudication returned an unknown or repeated evidence case.");
    }
    seen.add(caseId);
    const materialDifference = normalizedToken(value?.material_difference || "none");
    const decision = value?.same_core_alpha === false && MATERIAL_DIFFERENCE_TYPES.has(materialDifference)
      ? "pass"
      : "block";
    let verdict;
    try {
      verdict = normalizeBinaryDuplicateAdjudication({
        decision,
        same_core_alpha: value?.same_core_alpha,
        material_difference: materialDifference,
        reason: value?.reason
      });
    } catch (error) {
      error.code = "duplicate_adjudication_response_invalid";
      error.failure_stage = "model_response_validation";
      error.message = `Case ${caseId}: ${error.message}`;
      throw error;
    }
    return {
      case_id: caseId,
      role: normalizedToken(obligation.role),
      lifecycle_cohort: normalizedToken(obligation.lifecycle_cohort),
      matched_strategy_id: compactText(obligation.matched_strategy_id, 160) || null,
      ...verdict
    };
  });

  const blockingCase = cases.find((value) => value.decision === "block") || null;
  if (blockingCase) {
    return {
      decision: "block",
      same_core_alpha: blockingCase.same_core_alpha,
      material_difference: "none",
      reason: blockingCase.reason,
      blocking_case: {
        case_id: blockingCase.case_id,
        role: blockingCase.role,
        lifecycle_cohort: blockingCase.lifecycle_cohort,
        matched_strategy_id: blockingCase.matched_strategy_id
      },
      cases
    };
  }

  const adjudicationMode = normalizedToken(options.adjudication_mode);
  const researchCase = cases.find((value) => value.role === "research_parent") || null;
  const selectedCase = adjudicationMode === "learning_delta" ? researchCase : cases[0];
  if (!selectedCase) {
    throw new Error("Duplicate-alpha adjudication did not return the required research-parent verdict.");
  }
  const normalized = {
    decision: "pass",
    same_core_alpha: false,
    material_difference: selectedCase.material_difference,
    reason: selectedCase.reason,
    cases
  };
  if (adjudicationMode !== "learning_delta") return normalized;

  const parent = obligationsById.get(selectedCase.case_id) || {};
  const mechanismReason = compactText(raw.mechanism_reason, 360);
  const expectedEffect = compactText(raw.expected_effect, 360);
  const learningDelta = normalizedLearningDelta({
    parent_strategy_id: parent.parent_strategy_id,
    evidence_stage: parent.evidence_stage,
    observed_failure_or_uncertainty: parent.observed_failure_or_uncertainty,
    changed_component: selectedCase.material_difference,
    mechanism_reason: mechanismReason,
    expected_effect: expectedEffect
  });
  validateLearningDelta(
    learningDelta,
    selectedCase.material_difference,
    [parent.parent_strategy_id]
  );
  return {
    ...normalized,
    learning_delta: learningDelta
  };
}

export function duplicateAlphaAdjudicationFailureClass(error) {
  const message = String(error?.message || error || "");
  if (error?.code === "duplicate_adjudication_response_invalid"
    || /A duplicate-alpha pass reason must evidence the stated core difference/i.test(message)) {
    return "response_invalid";
  }
  const truncatedPayload = /\btruncated\b|unterminated\s+(?:json|string)|unexpected\s+end\s+of\s+json/i.test(message);
  if (isModelLengthTruncation(error)
    || normalizedToken(error?.code) === "duplicate_adjudication_evidence_truncated"
    || truncatedPayload) {
    return "evidence_truncated";
  }
  return "adjudication_unavailable";
}

export function enforceDuplicateAlphaAdjudicationPromptBudget(messages) {
  const promptCharCount = JSON.stringify(Array.isArray(messages) ? messages : []).length;
  if (promptCharCount <= duplicateAlphaAdjudicationPolicy.prompt_max_chars) return promptCharCount;
  const error = new Error(
    `Duplicate-alpha adjudication evidence exceeded ${duplicateAlphaAdjudicationPolicy.prompt_max_chars} characters.`
  );
  error.code = "duplicate_adjudication_evidence_truncated";
  error.failure_stage = "adjudication_evidence";
  error.prompt_char_count = promptCharCount;
  error.retryable = false;
  throw error;
}

export function duplicateGateBackendOutcome(duplicate = {}) {
  const failureClass = normalizedToken(duplicate.failure_class);
  const legacyRetrievalFailure = !failureClass
    && normalizedToken(duplicate.failure_stage) === "retrieval"
    && normalizedToken(duplicate.duplicate_alpha_verdict) === "check_failed";
  return failureClass === "retrieval_unavailable" || legacyRetrievalFailure
    ? "retrieval_unavailable"
    : "success";
}

export function duplicateGateCooldownStatus(gateState = {}, options = {}) {
  const nowMs = finiteOr(options.now_ms, Date.now());
  const probeRequired = gateState.probe_required === true;
  const cooldownUntilMs = Date.parse(String(gateState.cooldown_until || ""));
  if (!probeRequired) {
    return {
      ready: true,
      active: false,
      needs_probe: false,
      retry_after_ms: 0,
      cooldown_until: null
    };
  }
  if (Number.isFinite(cooldownUntilMs) && cooldownUntilMs > nowMs) {
    return {
      ready: false,
      active: true,
      needs_probe: false,
      retry_after_ms: Math.max(0, cooldownUntilMs - nowMs),
      cooldown_until: new Date(cooldownUntilMs).toISOString()
    };
  }
  return {
    ready: false,
    active: false,
    needs_probe: true,
    retry_after_ms: 0,
    cooldown_until: Number.isFinite(cooldownUntilMs) ? new Date(cooldownUntilMs).toISOString() : null
  };
}

export function updateDuplicateGateFailureState(gateState = {}, outcome, options = {}) {
  const nowMs = finiteOr(options.now_ms, Date.now());
  const threshold = Math.max(
    1,
    Math.trunc(finiteOr(options.failure_threshold, duplicateAlphaV3Policy.backend_failure_threshold))
  );
  const cooldownMs = Math.max(
    1000,
    finiteOr(options.cooldown_ms, duplicateAlphaV3Policy.backend_failure_cooldown_ms)
  );
  const normalizedOutcome = normalizedToken(outcome);

  if (["success", "probe_ok"].includes(normalizedOutcome)) {
    return {
      consecutive_failures: 0,
      cooldown_until: null,
      probe_required: false,
      last_success_at: new Date(nowMs).toISOString(),
      last_failure_at: gateState.last_failure_at || null
    };
  }
  if (!["retrieval_unavailable", "probe_failed"].includes(normalizedOutcome)) {
    return { ...gateState };
  }

  const consecutiveFailures = normalizedOutcome === "probe_failed"
    ? Math.max(threshold, Math.trunc(finiteOr(gateState.consecutive_failures, 0)) + 1)
    : Math.trunc(finiteOr(gateState.consecutive_failures, 0)) + 1;
  const cooldownActive = consecutiveFailures >= threshold;
  return {
    ...gateState,
    consecutive_failures: consecutiveFailures,
    cooldown_until: cooldownActive ? new Date(nowMs + cooldownMs).toISOString() : null,
    probe_required: cooldownActive,
    last_failure_at: new Date(nowMs).toISOString()
  };
}

export function selectRecentDuplicateConcepts(rows, limit = duplicateAlphaV3Policy.recent_duplicate_concept_limit) {
  const maxItems = Math.max(1, Math.min(50, Math.trunc(finiteOr(limit, 20))));
  const concepts = [];
  const seen = new Set();
  for (const row of Array.isArray(rows) ? rows : []) {
    if (row?.event !== "candidate.duplicate_skipped") continue;
    if (row.duplicate_concept_eligible === false) continue;
    if (normalizedToken(row.match_cohort) !== "portfolio_reference") continue;
    if (normalizedToken(row.reason_code).includes("failure")) continue;
    if (normalizedToken(row.reason_code).includes("no_material_difference")) continue;
    const concept = compactText(
      row.duplicate_concept
      || row.backbone_name
      || row.strategy_family
      || row.alpha_signature?.backbone
      || "",
      160
    );
    if (!concept) continue;
    const key = concept.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    concepts.push(concept);
    if (concepts.length >= maxItems) break;
  }
  return concepts;
}

function duplicateRetrievalComplete(data) {
  if (typeof data.retrieval_complete === "boolean") return data.retrieval_complete;
  const health = data.search_health || {};
  const postgres = normalizedToken(health.postgres?.status);
  const vectorize = normalizedToken(health.alpha_catalog_vector?.status || health.vectorize?.status);
  if (postgres || vectorize) return postgres === "ok" && vectorize === "ok";
  return normalizedToken(data.check_status) === "complete";
}

function gateResolution(action, blockKind, needsAdjudication, reasonCode, decisionSource, details = {}) {
  return {
    action,
    block_kind: blockKind,
    needs_adjudication: needsAdjudication,
    reason_code: reasonCode,
    decision_source: decisionSource,
    ...details
  };
}

function duplicateResolutionDetails(data) {
  const matchCohort = normalizedToken(data.match_cohort) || null;
  const action = normalizedToken(data.binary_recommendation);
  return {
    match_cohort: matchCohort,
    adjudication_mode: normalizedToken(data.adjudication_mode) || null,
    candidate_disposition: normalizedToken(data.candidate_disposition)
      || (action === "pass" ? "proceed" : "discard_duplicate"),
    matched_strategy_id: compactText(data.matched_strategy_id, 160) || null
  };
}

function validateLearningDelta(value, materialDifference, allowedStrategyIds = []) {
  const delta = normalizedLearningDelta(value);
  const allowed = new Set((Array.isArray(allowedStrategyIds) ? allowedStrategyIds : [])
    .map((item) => String(item || "").trim())
    .filter(Boolean));
  if (!delta.parent_strategy_id
    || !delta.evidence_stage
    || !delta.observed_failure_or_uncertainty
    || !delta.changed_component
    || !delta.mechanism_reason
    || !delta.expected_effect) {
    throw new Error("A research-overlap pass requires a complete learning_delta.");
  }
  if (delta.changed_component !== materialDifference) {
    throw new Error("learning_delta.changed_component must match material_difference.");
  }
  if (allowed.size && !allowed.has(delta.parent_strategy_id)) {
    throw new Error("learning_delta.parent_strategy_id must identify a presented research match.");
  }
}

function normalizedLearningDelta(value) {
  const delta = value && typeof value === "object" && !Array.isArray(value) ? value : {};
  return {
    parent_strategy_id: compactText(delta.parent_strategy_id, 160),
    evidence_stage: compactText(delta.evidence_stage, 80),
    observed_failure_or_uncertainty: compactText(delta.observed_failure_or_uncertainty, 360),
    changed_component: normalizedToken(delta.changed_component),
    mechanism_reason: compactText(delta.mechanism_reason, 360),
    expected_effect: compactText(delta.expected_effect, 360)
  };
}

function normalizedToken(value) {
  return String(value || "").trim().toLowerCase();
}

function compactText(value, maxLength) {
  return String(value || "").replace(/\s+/g, " ").trim().slice(0, maxLength);
}

function finiteOr(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}
