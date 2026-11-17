import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  deepSeekChatCompletionsUrl,
  deepSeekPricingPeriod,
  deepSeekProviderConfig,
  deepSeekProviderName,
  deepSeekRedactionValues,
  deepSeekRequestMaxTokens,
  deepSeekThinkingRequestFields
} from "../../services/deepseek_provider.mjs";
import {
  modelThinkingEffortForPurpose,
  modelThinkingPolicySummary,
  normalizeModelThinkingEffort
} from "../../services/autonomous_loop/model_thinking_policy.mjs";
import {
  modelRouteForPurpose,
  modelRoutingPolicy,
  modelRoutingTierForPurpose,
  publicModelRoutingPolicy
} from "../../services/model_routing_policy.mjs";

const autoEnv = {
  TIRO_DEEPSEEK_PROVIDER: "cost_optimized",
  DEEPSEEK_API_KEY: "official-key",
  DEEPINFRA_API_KEY: "deepinfra-key"
};

assert.equal(deepSeekProviderName({}), "deepseek", "An unset selector must retain backward compatibility.");
assert.equal(deepSeekProviderName({ TIRO_DEEPSEEK_PROVIDER: "official" }), "deepseek");
assert.equal(deepSeekProviderName({ TIRO_DEEPSEEK_PROVIDER: "deep_infra" }), "deepinfra");
assert.equal(deepSeekProviderName({ TIRO_DEEPSEEK_PROVIDER: "novita.ai" }), "novita");

for (const instant of [
  "2026-08-20T01:00:00Z",
  "2026-08-20T03:59:59Z",
  "2026-08-20T06:00:00Z",
  "2026-08-20T09:59:59Z"
]) {
  assert.equal(deepSeekPricingPeriod(instant, autoEnv), "peak", `${instant} should be peak.`);
  assert.equal(deepSeekProviderConfig(autoEnv, { modelRole: "reasoning", now: instant }).provider, "deepinfra");
}

for (const instant of [
  "2026-08-20T00:59:59Z",
  "2026-08-20T04:00:00Z",
  "2026-08-20T05:59:59Z",
  "2026-08-20T10:00:00Z",
  "2026-08-20T23:59:59Z"
]) {
  assert.equal(deepSeekPricingPeriod(instant, autoEnv), "off_peak", `${instant} should be off-peak.`);
  assert.equal(deepSeekProviderConfig(autoEnv, { modelRole: "reasoning", now: instant }).provider, "deepseek");
}

const flash = deepSeekProviderConfig(autoEnv, {
  modelRole: "routine",
  now: "2026-08-20T12:00:00Z"
});
assert.deepEqual(
  {
    provider: flash.provider,
    model: flash.model,
    baseUrl: flash.base_url,
    apiKey: flash.api_key
  },
  {
    provider: "deepinfra",
    model: "deepseek-ai/DeepSeek-V4.1-Flash-1017",
    baseUrl: "https://api.deepinfra.com/v1/openai",
    apiKey: "deepinfra-key"
  }
);
assert.equal(flash.max_output_tokens, 131072);

const peakPro = deepSeekProviderConfig(autoEnv, {
  modelRole: "reasoning",
  now: "2026-08-20T02:00:00Z"
});
assert.equal(peakPro.model, "deepseek-ai/DeepSeek-V4.1-Flash-1017");
assert.equal(peakPro.pricing_period, "peak");

const offPeakPro = deepSeekProviderConfig(autoEnv, {
  modelRole: "reasoning",
  now: "2026-08-20T05:00:00Z"
});
assert.equal(offPeakPro.model, "deepseek-v4-pro");
assert.equal(offPeakPro.api_key, "official-key");
assert.equal(offPeakPro.pricing_period, "off_peak");
assert.equal(offPeakPro.max_output_tokens, null);

const fixedDeepInfraEnv = {
  ...autoEnv,
  TIRO_DEEPSEEK_PROVIDER: "deepinfra"
};
const fixedDeepInfraPro = deepSeekProviderConfig(fixedDeepInfraEnv, {
  modelRole: "reasoning",
  now: "2026-08-20T05:00:00Z"
});
const fixedDeepInfraFlash = deepSeekProviderConfig(fixedDeepInfraEnv, {
  modelRole: "routine",
  now: "2026-08-20T05:00:00Z"
});
assert.equal(fixedDeepInfraPro.provider, "deepinfra");
assert.equal(fixedDeepInfraPro.model, "deepseek-ai/DeepSeek-V4.1-Flash-1017");
assert.equal(fixedDeepInfraFlash.provider, "deepinfra");
assert.equal(fixedDeepInfraFlash.model, "deepseek-ai/DeepSeek-V4.1-Flash-1017");
assert.equal(fixedDeepInfraPro.model, fixedDeepInfraFlash.model);

const v41Flash = deepSeekProviderConfig({
  ...autoEnv,
  TIRO_DEEPSEEK_PROVIDER: "deepinfra",
  TIRO_AUTONOMOUS_REASONING_MODEL: "deepseek-v4.1-flash",
  TIRO_AUTONOMOUS_ROUTINE_MODEL: "deepseek-v4.1-flash"
}, { modelRole: "reasoning" });
assert.equal(v41Flash.requested_model, "deepseek-v4.1-flash");
assert.equal(v41Flash.model, "deepseek-ai/DeepSeek-V4.1-Flash-1017");
assert.equal(deepSeekRequestMaxTokens(v41Flash, 8000), 131072);

const v4Flash0731 = deepSeekProviderConfig({
  ...autoEnv,
  TIRO_DEEPSEEK_PROVIDER: "deepinfra",
  DEEPINFRA_DEEPSEEK_ROUTINE_MODEL: "stale/role-override"
}, {
  modelRole: "routine",
  model: "deepseek-v4-flash-0731",
  useProviderModelOverride: false
});
assert.equal(v4Flash0731.model, "deepseek-ai/DeepSeek-V4-Flash-0731");

const officialV41Flash = deepSeekProviderConfig({
  ...autoEnv,
  TIRO_DEEPSEEK_PROVIDER: "deepseek",
  TIRO_AUTONOMOUS_ROUTINE_MODEL: "deepseek-v4.1-flash"
}, { modelRole: "routine" });
assert.equal(officialV41Flash.requested_model, "deepseek-v4.1-flash");
assert.equal(officialV41Flash.model, "deepseek-flash");
assert.equal(deepSeekRequestMaxTokens(officialV41Flash, 30000), 30000);

// Both primary and fallback routes must resolve every portable Flash alias to
// the same release, while keeping each provider's documented API model ID.
for (const model of ["deepseek-flash", "deepseek-v4-flash", "deepseek-v4.1-flash", "deepseek-v4.1-flash-1017"]) {
  for (const modelRole of ["routine", "reasoning"]) {
    assert.equal(deepSeekProviderConfig(autoEnv, {
      provider: "deepinfra", model, modelRole, useProviderModelOverride: false
    }).model, "deepseek-ai/DeepSeek-V4.1-Flash-1017");
    assert.equal(deepSeekProviderConfig(autoEnv, {
      provider: "deepseek", model, modelRole
    }).model, "deepseek-flash");
  }
}
const pinnedFlash = deepSeekProviderConfig(autoEnv, {
  provider: "deepinfra", model: "deepseek-ai/DeepSeek-V4.1-Flash", useProviderModelOverride: false
});
assert.equal(pinnedFlash.model, "deepseek-ai/DeepSeek-V4.1-Flash");
assert.equal(deepSeekProviderConfig({
  ...autoEnv, DEEPINFRA_DEEPSEEK_ROUTINE_MODEL: "custom/flash"
}, { provider: "deepinfra", model: "deepseek-flash" }).model, "custom/flash");

const overridden = deepSeekProviderConfig({
  ...autoEnv,
  TIRO_DEEPSEEK_ROUTINE_PROVIDER: "novita",
  NOVITA_API_KEY: "novita-key",
  NOVITA_DEEPSEEK_ROUTINE_MODEL: "custom/flash"
}, { modelRole: "routine" });
assert.equal(overridden.provider, "novita");
assert.equal(overridden.model, "custom/flash");

const crossMidnightEnv = {
  TIRO_DEEPSEEK_PEAK_WINDOWS_UTC: "22:30-02:15"
};
assert.equal(deepSeekPricingPeriod("2026-08-20T23:00:00Z", crossMidnightEnv), "peak");
assert.equal(deepSeekPricingPeriod("2026-08-20T01:00:00Z", crossMidnightEnv), "peak");
assert.equal(deepSeekPricingPeriod("2026-08-20T03:00:00Z", crossMidnightEnv), "off_peak");

assert.equal(
  deepSeekChatCompletionsUrl("https://api.deepinfra.com/v1/openai/").href,
  "https://api.deepinfra.com/v1/openai/chat/completions"
);
assert.equal(deepSeekChatCompletionsUrl("https://api.deepseek.com").href,
  "https://api.deepseek.com/chat/completions");
assert.deepEqual(deepSeekRedactionValues(autoEnv), ["official-key", "deepinfra-key"]);
assert.throws(
  () => deepSeekProviderName({ TIRO_DEEPSEEK_PROVIDER: "typo" }),
  /Unsupported DeepSeek provider selector/
);

const expectedTaskEffort = {
  candidate_idea_generation: "high",
  candidate_source_generation: "high",
  near_miss_refinement: "high",
  mql5_semantic_flash_preflight: "none",
  mql5_semantic_review: "high",
  source_repair: "high",
  repair_compile: "high",
  duplicate_alpha_binary_adjudication: "none",
  operator_correction_reflection: "high"
};
for (const [purpose, effort] of Object.entries(expectedTaskEffort)) {
  assert.equal(modelThinkingEffortForPurpose(purpose, "routine"), effort, purpose);
}
assert.equal(modelThinkingEffortForPurpose("routine_summary", "routine"), "low");
assert.equal(modelThinkingEffortForPurpose("unknown_reasoning_task", "reasoning"), "high");
assert.deepEqual(modelThinkingPolicySummary().canonical_efforts, ["none", "low", "high"]);
assert.equal(normalizeModelThinkingEffort(" HIGH "), "high");
assert.throws(() => normalizeModelThinkingEffort("medium"), /Unsupported model thinking effort/);

assert.deepEqual(deepSeekThinkingRequestFields("deepinfra", "none"), { reasoning_effort: "none" });
assert.deepEqual(deepSeekThinkingRequestFields("deepinfra", "low"), { reasoning_effort: "low" });
assert.deepEqual(deepSeekThinkingRequestFields("deepinfra", "high"), { reasoning_effort: "high" });
assert.deepEqual(deepSeekThinkingRequestFields("deepseek", "none"), { thinking: { type: "disabled" } });
assert.deepEqual(deepSeekThinkingRequestFields("deepseek", "low"), {
  thinking: { type: "enabled" },
  reasoning_effort: "low"
});
assert.deepEqual(deepSeekThinkingRequestFields("deepseek", "high"), {
  thinking: { type: "enabled" },
  reasoning_effort: "high"
});
assert.throws(() => deepSeekThinkingRequestFields("deepinfra", "medium"), /Unsupported DeepSeek thinking effort/);

const tieredPolicy = modelRoutingPolicy({ TIRO_MODEL_ROUTING_MODE: "task_tiered" });
for (const [purpose, legacyRole] of [
  ["candidate_idea_generation", "reasoning"],
  ["mql5_semantic_flash_preflight", "routine"],
  ["manual_mq5_upload_summary", "routine"],
  ["duplicate_alpha_binary_adjudication", "routine"]
]) {
  assert.equal(modelRoutingTierForPurpose(purpose, tieredPolicy, legacyRole), "routine", purpose);
}
for (const purpose of [
  "mql5_semantic_review",
  "candidate_source_generation",
  "near_miss_refinement",
  "source_repair",
  "repair_compile",
  "repair_validation",
  "operator_correction_reflection",
  "strategy_family_reclassification"
]) {
  assert.equal(modelRoutingTierForPurpose(purpose, tieredPolicy, "routine"), "important", purpose);
}
const routineRoute = modelRouteForPurpose(tieredPolicy, "candidate_idea_generation", "reasoning");
assert.deepEqual(routineRoute.primary, { provider: "deepinfra", model: "deepseek-v4.1-flash" });
assert.deepEqual(routineRoute.fallback, { provider: "deepseek", model: "deepseek-v4.1-flash" });
assert.equal(routineRoute.max_output_tokens, 131072);
for (const purpose of ["candidate_source_generation", "near_miss_refinement", "source_repair", "repair_compile", "repair_validation"]) {
  const route = modelRouteForPurpose(tieredPolicy, purpose, "routine");
  assert.equal(route.tier, "important");
  assert.equal(route.model_role, "reasoning");
  assert.equal(route.primary.provider, "deepinfra");
  assert.equal(route.fallback.provider, "deepseek");
  assert.equal(modelThinkingEffortForPurpose(purpose, "routine"), "high");
}
for (const instant of ["2026-08-22T01:00:00Z", "2026-08-23T06:00:00Z", "2026-10-07T01:00:00Z", "2026-10-10T06:00:00Z"]) {
  assert.equal(deepSeekPricingPeriod(instant, autoEnv), "off_peak", instant);
}
assert.equal(deepSeekPricingPeriod("2026-10-08T01:00:00Z", autoEnv), "peak");
assert.equal(deepSeekPricingPeriod("2027-01-01T01:00:00Z", { TIRO_DEEPSEEK_OFF_PEAK_HOLIDAY_RANGES: "2027-01-01:2027-01-03" }), "off_peak");
const importantRoute = modelRouteForPurpose(tieredPolicy, "mql5_semantic_review", "reasoning");
assert.deepEqual(importantRoute.primary, { provider: "deepseek", model: "deepseek-v4.1-flash" });
assert.deepEqual(importantRoute.fallback, { provider: "deepinfra", model: "deepseek-v4.1-flash" });
const escalatedIdeaRetryRoute = modelRouteForPurpose(
  tieredPolicy,
  "candidate_idea_generation",
  "reasoning",
  "important"
);
assert.equal(escalatedIdeaRetryRoute.tier, "important");
assert.deepEqual(escalatedIdeaRetryRoute.primary, { provider: "deepseek", model: "deepseek-v4.1-flash" });
assert.deepEqual(escalatedIdeaRetryRoute.fallback, { provider: "deepinfra", model: "deepseek-v4.1-flash" });
assert.equal(escalatedIdeaRetryRoute.max_output_tokens, undefined);
assert.deepEqual(publicModelRoutingPolicy(tieredPolicy).target_routine_share, { minimum: 0.6, maximum: 0.8 });
assert.equal(modelRoutingTierForPurpose("future_reasoning_gate", tieredPolicy, "reasoning"), "important");
assert.equal(modelRoutingTierForPurpose("future_routine_summary", tieredPolicy, "routine"), "routine");
const customizedPolicy = modelRoutingPolicy({
  TIRO_MODEL_ROUTING_MODE: "task_tiered",
  TIRO_MODEL_ROUTING_IMPORTANT_PURPOSES: "repair_*,custom_gate",
  TIRO_MODEL_ROUTING_ROUTINE_MODEL: "future-routine-model"
});
assert.equal(modelRoutingTierForPurpose("repair_compile", customizedPolicy), "important");
assert.equal(modelRoutingTierForPurpose("mql5_semantic_review", customizedPolicy), "routine");
assert.equal(customizedPolicy.routine.primary.model, "future-routine-model");
assert.throws(
  () => modelRoutingPolicy({
    TIRO_MODEL_ROUTING_MODE: "task_tiered",
    TIRO_MODEL_ROUTING_ROUTINE_TARGET_MIN_SHARE: "0.9",
    TIRO_MODEL_ROUTING_ROUTINE_TARGET_MAX_SHARE: "0.8"
  }),
  /minimum cannot exceed/
);

const providerSource = readFileSync(resolve("services", "deepseek_provider.mjs"), "utf8");
const frameworkSource = readFileSync(resolve("agent_framework.md"), "utf8");
for (const removedLegacyHelper of ["novitaModelForRole", "novitaDeepSeekModel"]) {
  assert.doesNotMatch(providerSource, new RegExp(`function\\s+${removedLegacyHelper}\\b`));
}
assert.doesNotMatch(providerSource, /if\s*\(provider\s*===\s*["']novita["']\)/);
assert.doesNotMatch(frameworkSource, /Runtime routing is role-based, not provider-specific/);
assert.match(frameworkSource, /TIRO_MODEL_ROUTING_IMPORTANT_PURPOSES/);
assert.match(frameworkSource, /DeepSeek-V4\.1-Flash/);

console.log(JSON.stringify({
  ok: true,
  policy: {
    important_primary: "deepseek:deepseek-v4.1-flash",
    important_fallback: "deepinfra:deepseek-v4.1-flash",
    routine_primary: "deepinfra:deepseek-v4.1-flash",
    portable_thinking_efforts: ["none", "low", "high"],
    task_tiered_routine_model: "deepseek-ai/DeepSeek-V4.1-Flash-1017"
  }
}, null, 2));
