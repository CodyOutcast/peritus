const DEFAULT_IMPORTANT_PURPOSE_PATTERNS = Object.freeze([
  "mql5_semantic_review",
  "candidate_source_generation",
  "near_miss_refinement",
  "source_repair",
  "repair_*",
  "operator_correction_reflection",
  "strategy_family_reclassification"
]);
const DEFAULT_ROUTINE_PURPOSE_PATTERNS = Object.freeze([
  "candidate_idea_generation",
  "duplicate_alpha_binary_adjudication"
]);

const DEFAULT_ROUTINE_TARGET_MIN_SHARE = 0.6;
const DEFAULT_ROUTINE_TARGET_MAX_SHARE = 0.8;
const DEFAULT_ROUTINE_MAX_OUTPUT_TOKENS = 131072;
const DEFAULT_DEEPINFRA_PURPOSE_PATTERNS = Object.freeze([
  "candidate_idea_generation", "candidate_source_generation", "near_miss_refinement",
  "source_repair", "repair_*", "mql5_semantic_flash_preflight",
  "duplicate_alpha_binary_adjudication", "manual_mq5_upload_summary"
]);

export function modelRoutingPolicy(env = process.env) {
  const mode = normalizeRoutingMode(env.TIRO_MODEL_ROUTING_MODE || "legacy_role");
  const importantPurposePatterns = csvPatterns(
    env.TIRO_MODEL_ROUTING_IMPORTANT_PURPOSES,
    DEFAULT_IMPORTANT_PURPOSE_PATTERNS
  );
  const routinePurposePatterns = csvPatterns(
    env.TIRO_MODEL_ROUTING_ROUTINE_PURPOSES,
    DEFAULT_ROUTINE_PURPOSE_PATTERNS
  );
  const targetMinimum = boundedShare(
    env.TIRO_MODEL_ROUTING_ROUTINE_TARGET_MIN_SHARE,
    DEFAULT_ROUTINE_TARGET_MIN_SHARE
  );
  const targetMaximum = boundedShare(
    env.TIRO_MODEL_ROUTING_ROUTINE_TARGET_MAX_SHARE,
    DEFAULT_ROUTINE_TARGET_MAX_SHARE
  );
  if (targetMinimum > targetMaximum) {
    throw new Error("The routine model-routing target minimum cannot exceed its maximum.");
  }
  return {
    version: "task_provider_v2",
    mode,
    important_purpose_patterns: importantPurposePatterns,
    routine_purpose_patterns: routinePurposePatterns,
    deepinfra_purpose_patterns: csvPatterns(env.TIRO_MODEL_ROUTING_DEEPINFRA_PURPOSES, DEFAULT_DEEPINFRA_PURPOSE_PATTERNS),
    default_tier: "legacy_role",
    target_routine_share: {
      minimum: targetMinimum,
      maximum: targetMaximum
    },
    important: {
      model_role: "reasoning",
      primary: {
        provider: normalizedProvider(env.TIRO_MODEL_ROUTING_IMPORTANT_PRIMARY_PROVIDER || "deepseek"),
        model: String(env.TIRO_MODEL_ROUTING_IMPORTANT_MODEL || "deepseek-v4.1-flash").trim()
      },
      fallback: optionalRoute(
        env.TIRO_MODEL_ROUTING_IMPORTANT_FALLBACK_PROVIDER === undefined
          ? "deepinfra"
          : env.TIRO_MODEL_ROUTING_IMPORTANT_FALLBACK_PROVIDER,
        env.TIRO_MODEL_ROUTING_IMPORTANT_FALLBACK_MODEL || env.TIRO_MODEL_ROUTING_IMPORTANT_MODEL || "deepseek-v4.1-flash"
      )
    },
    routine: {
      model_role: "routine",
      max_output_tokens: positiveInteger(
        env.TIRO_MODEL_ROUTING_ROUTINE_MAX_OUTPUT_TOKENS,
        DEFAULT_ROUTINE_MAX_OUTPUT_TOKENS
      ),
      primary: {
        provider: normalizedProvider(env.TIRO_MODEL_ROUTING_ROUTINE_PROVIDER || "deepinfra"),
        model: String(env.TIRO_MODEL_ROUTING_ROUTINE_MODEL || "deepseek-v4.1-flash").trim()
      },
      fallback: optionalRoute(
        env.TIRO_MODEL_ROUTING_ROUTINE_FALLBACK_PROVIDER ?? "deepseek",
        env.TIRO_MODEL_ROUTING_ROUTINE_FALLBACK_MODEL || env.TIRO_MODEL_ROUTING_ROUTINE_MODEL || "deepseek-v4.1-flash"
      )
    }
  };
}

export function modelRoutingTierForPurpose(purpose, policy, legacyRole = "routine") {
  if (!policy || policy.mode !== "task_tiered") {
    return String(legacyRole || "").trim().toLowerCase() === "reasoning" ? "important" : "routine";
  }
  const normalizedPurpose = String(purpose || "").trim().toLowerCase();
  if (policy.important_purpose_patterns.some((pattern) => purposeMatches(normalizedPurpose, pattern))) {
    return "important";
  }
  if (policy.routine_purpose_patterns.some((pattern) => purposeMatches(normalizedPurpose, pattern))) {
    return "routine";
  }
  return String(legacyRole || "").trim().toLowerCase() === "reasoning" ? "important" : "routine";
}

export function modelRouteForPurpose(policy, purpose, legacyRole = "routine", tierOverride = "") {
  const normalizedOverride = String(tierOverride || "").trim().toLowerCase();
  const tier = policy?.mode === "task_tiered" && ["important", "routine"].includes(normalizedOverride)
    ? normalizedOverride
    : modelRoutingTierForPurpose(purpose, policy, legacyRole);
  if (policy?.mode === "task_tiered") {
    // Provider choice must not change task importance or reasoning effort.
    if (!normalizedOverride && policy.deepinfra_purpose_patterns?.some((pattern) => purposeMatches(String(purpose || "").trim().toLowerCase(), pattern))) {
      return {
        tier, ...policy[tier],
        primary: { provider: policy.routine.primary.provider, model: policy[tier].primary.model },
        fallback: policy.routine.fallback ? { provider: policy.routine.fallback.provider, model: policy[tier].primary.model } : null
      };
    }
    return { tier, ...policy[tier] };
  }
  return {
    tier,
    model_role: tier === "important" ? "reasoning" : "routine",
    primary: null,
    fallback: null
  };
}

export function publicModelRoutingPolicy(policy) {
  return {
    version: policy.version,
    mode: policy.mode,
    important_purpose_patterns: [...policy.important_purpose_patterns],
    routine_purpose_patterns: [...policy.routine_purpose_patterns],
    deepinfra_purpose_patterns: [...policy.deepinfra_purpose_patterns],
    default_tier: policy.default_tier,
    target_routine_share: { ...policy.target_routine_share },
    important: publicTier(policy.important),
    routine: publicTier(policy.routine)
  };
}

function publicTier(tier) {
  return {
    model_role: tier.model_role,
    ...(tier.max_output_tokens ? { max_output_tokens: tier.max_output_tokens } : {}),
    primary: { ...tier.primary },
    fallback: tier.fallback ? { ...tier.fallback } : null
  };
}

function purposeMatches(purpose, pattern) {
  const normalizedPattern = String(pattern || "").trim().toLowerCase();
  if (!normalizedPattern) return false;
  if (normalizedPattern.endsWith("*")) return purpose.startsWith(normalizedPattern.slice(0, -1));
  return purpose === normalizedPattern;
}

function csvPatterns(value, fallback) {
  if (value === undefined || value === null || String(value).trim() === "") return [...fallback];
  const patterns = String(value).split(",").map((item) => item.trim().toLowerCase()).filter(Boolean);
  if (!patterns.length) throw new Error("TIRO_MODEL_ROUTING_IMPORTANT_PURPOSES must contain at least one purpose pattern.");
  return [...new Set(patterns)];
}

function optionalRoute(provider, model) {
  if (String(provider || "").trim().toLowerCase() === "none") return null;
  return {
    provider: normalizedProvider(provider),
    model: String(model || "").trim()
  };
}

function normalizedProvider(value) {
  const normalized = String(value || "").trim().toLowerCase();
  const aliases = {
    official: "deepseek",
    deepseek_official: "deepseek",
    deep_infra: "deepinfra",
    "novita.ai": "novita",
    novita_ai: "novita"
  };
  const provider = aliases[normalized] || normalized;
  if (!["deepseek", "deepinfra", "novita"].includes(provider)) {
    throw new Error(`Unsupported task-routing provider: ${value}`);
  }
  return provider;
}

function normalizeRoutingMode(value) {
  const normalized = String(value || "").trim().toLowerCase();
  if (["task_tiered", "task-tiered", "importance"].includes(normalized)) return "task_tiered";
  if (["legacy_role", "legacy-role", "role_based", "role-based"].includes(normalized)) return "legacy_role";
  throw new Error(`Unsupported model routing mode: ${value}`);
}

function boundedShare(value, fallback) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return fallback;
  if (parsed < 0 || parsed > 1) throw new Error(`Model-routing target share must be between 0 and 1: ${value}`);
  return parsed;
}

function positiveInteger(value, fallback) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return fallback;
  if (parsed <= 0) throw new Error(`Model-routing token cap must be positive: ${value}`);
  return Math.trunc(parsed);
}
