import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { canonicalAlphaRuleText } from "../../services/alpha_core_v3.mjs";
import {
  duplicateAlphaAdjudicationPolicy, duplicateAlphaAdjudicationMaxTokens,
  duplicateAlphaAdjudicationEvidenceKey, enforceDuplicateAlphaAdjudicationPromptBudget,
  normalizeDuplicateAdjudicationCases, runDuplicateAlphaCheckWithRetry,
  duplicateAlphaAdjudicationFailureClass
} from "../../services/autonomous_loop/duplicate_alpha_policy.mjs";

const source = readFileSync(new URL("../../services/autonomous_loop/runner.mjs", import.meta.url), "utf8");
let captured, omitCase = false, invalidReason = false;
const context = {
  canonicalAlphaRuleText, duplicateAlphaAdjudicationPolicy, duplicateAlphaAdjudicationMaxTokens,
  duplicateAlphaAdjudicationEvidenceKey, enforceDuplicateAlphaAdjudicationPromptBudget,
  normalizeDuplicateAdjudicationCases,
  routineModelConfig: (_, __, options) => ({ api_key: "mock-only", ...options }),
  isRetryableModelProviderFailure: () => false,
  sanitizeError: error => String(error?.message || error),
  deepSeekJson: async (_, messages) => {
    captured = { messages, body: JSON.parse(messages[1].content) };
    const cases = captured.body.cases.map(item => ({ case_id: item.case_id, same_core_alpha: false,
      material_difference: "trigger", reason: "A different executable trigger addresses the prior uncertainty." }));
    if (invalidReason) {
      cases[0].reason = "Only the timeframe and parameter values differ.";
      invalidReason = false;
    }
    return { cases: omitCase ? cases.slice(0, -1) : cases,
      mechanism_reason: "Change the trigger mechanism to address the failed continuation assumption.",
      expected_effect: "Improve stability under independently tested market conditions." };
  }
};
vm.createContext(context);
for (const name of ["objectOrDefault", "cleanObject", "sanitizeResearchText", "compactAlphaCore", "compactAdjudicationCore",
  "compactAdjudicationDimensionScores", "duplicateAdjudicationMatches", "duplicateAdjudicationObligation",
  "duplicateAdjudicationObligations", "duplicateAdjudicationEvidenceError", "adjudicateDuplicateAlpha"]) {
  const match = new RegExp(`(?:async )?function ${name}\\(`).exec(source);
  assert.ok(match, `Missing actual runner function ${name}`);
  vm.runInContext(source.slice(match.index, source.indexOf("\n}", match.index) + 2), context);
}
const measurements = [];
for (const text of ["complete economic evidence ".repeat(100), 'economic \\"quoted" evidence '.repeat(100)]) {
  const signature = { family: "momentum", reference_structure: text, non_replaceable_setup: text,
    entry_trigger: text, directional_behavior: text, entry_time_structure: text, rules: { entry: text },
    primary_exit: { mode: "price_invalidation", trigger: text } };
  const matches = Array.from({ length: 6 }, (_, i) => ({ id: `record_${i}`, score: 0.8, metadata: {
    strategy_id: `owner_${i}`, variant_id: `owner_${i}_V1`, lifecycle_authority: "postgres_live",
    record_kind: "strategy_variant", lifecycle_cohort: i < 5 ? "portfolio_reference" : "rejected",
    alpha_signature: signature, core_components: { rules: canonicalAlphaRuleText(signature) },
    core_fingerprint: `core_${i}`, core_score: 0.8,
    dimension_scores: { reference: 0.8, setup: 0.8, entry_trigger: 0.8, direction: 0.8,
      entry_time_structure: 0.8, rules: 0.8, primary_exit: 0.8 },
    prior_learning_outcome: { result: "rejected", terminal_stage: "forward_test", reason: text }
  } }));
  const search = { decision_matches: matches, adjudication_mode: "learning_delta", match_cohort: "rejected",
    matched_strategy_id: "owner_5" };
  for (const attempt of [1, 2]) {
    const result = await context.adjudicateDuplicateAlpha({ duplicateAdjudicationMaxTokens: 8000,
      duplicateAdjudicationTimeoutMs: 90000 }, { alpha_signature: signature }, search, { attempt });
    assert.equal(result.case_count, 6);
    assert.equal(result.portfolio_case_count, 5);
    assert.equal(result.research_parent_case_count, 1);
    assert.ok(result.prompt_char_count <= duplicateAlphaAdjudicationPolicy.prompt_max_chars);
    assert.equal(captured.body.cases.length, 6);
    for (const item of captured.body.cases) assert.ok(item.historical_core.rules && item.historical_core.primary_exit.trigger);
    assert.ok(captured.body.cases.at(-1).parent_evidence.observation);
    measurements.push(result.prompt_char_count);
  }
  omitCase = true;
  await assert.rejects(() => context.adjudicateDuplicateAlpha({}, { alpha_signature: signature }, search));
  omitCase = false;
  invalidReason = true;
  let retriedError;
  const recovered = await runDuplicateAlphaCheckWithRetry({
    check: (attempt, previousError) => context.adjudicateDuplicateAlpha({
      duplicateAdjudicationMaxTokens: 8000, duplicateAdjudicationTimeoutMs: 90000
    }, { alpha_signature: signature }, search, { attempt, previousError }),
    onRetry: ({ error }) => { retriedError = error; }
  });
  assert.equal(recovered.ok, true);
  assert.equal(recovered.attempt_count, 2);
  assert.equal(duplicateAlphaAdjudicationFailureClass(retriedError), "response_invalid");
  assert.equal(retriedError.failure_stage, "model_response_validation");
  assert.ok(captured.messages[0].content.includes(retriedError.message));
  assert.match(captured.messages[0].content, /Case portfolio_1:/);
  assert.match(captured.messages[0].content, /compare the candidate rule with the historical rule/);
  assert.match(captured.messages[0].content, /material_difference=none/);
  assert.equal(captured.body.cases.length, 6);
  await assert.rejects(() => context.adjudicateDuplicateAlpha({}, { alpha_signature: signature }, {
    ...search, decision_matches: [...matches, { ...matches[0], id: "extra", metadata: { ...matches[0].metadata,
      strategy_id: "extra_owner", variant_id: "extra_V1", core_fingerprint: "extra_core" } }]
  }), /more relevant portfolio cases/);
}
assert.ok(Math.max(...measurements) > 6000, "Exercise a real bounded request that exceeded the old allowance");
assert.throws(() => enforceDuplicateAlphaAdjudicationPromptBudget([{ role: "user", content: "x".repeat(64000) }]));
console.log(JSON.stringify({ ok: true, prompt_char_counts: measurements, all_six_cases_preserved: true,
  missing_case_fails_closed: true, excess_cases_fail_closed: true, real_model_calls: 0 }));
