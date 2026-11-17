const OFFICIAL_DEEPSEEK_BASE_URL = "https://api.deepseek.com";
const DEEPINFRA_DEEPSEEK_BASE_URL = "https://api.deepinfra.com/v1/openai";
const NOVITA_DEEPSEEK_BASE_URL = "https://api.novita.ai/openai/v1";
const DEFAULT_DEEPSEEK_REASONING_MODEL = "deepseek-v4-pro";
const DEFAULT_DEEPSEEK_ROUTINE_MODEL = "deepseek-v4.1-flash";
const DEFAULT_DEEPINFRA_MODEL = "deepseek-v4.1-flash";
// The model-specific metadata overrides the generic 16K limit in the chat guide.
// https://api.deepinfra.com/models/deepseek-ai/DeepSeek-V4.1-Flash-1017
export const DEEPINFRA_DEEPSEEK_MAX_OUTPUT_TOKENS = 131072;
// https://api-docs.deepseek.com/quick_start/pricing/ (checked 2026-10-07)
const DEFAULT_DEEPSEEK_PEAK_WINDOWS_UTC = "01:00-04:00,06:00-10:00";
// State Council 2026 holiday schedule, including the announced days off.
// https://www.beijing.gov.cn/cs/gncs/zcwj/202603/t20260327_4568275.html
const DEFAULT_OFF_PEAK_HOLIDAY_RANGES = "2026-01-01:2026-01-03,2026-02-15:2026-02-23,2026-04-04:2026-04-06,2026-05-01:2026-05-05,2026-06-19:2026-06-21,2026-09-25:2026-09-27,2026-10-01:2026-10-07";

// https://deepinfra.com/deepseek-ai/DeepSeek-V4.1-Flash-1017/api (checked 2026-10-19).
// Keep portable Flash aliases on the current release; explicit provider slugs
// still allow callers to pin another version.
const DEEPINFRA_MODEL_MAP = new Map([
  ["deepseek-v4-pro", "deepseek-ai/DeepSeek-V4-Pro-0813"],
  ["deepseek-v4-flash-0731", "deepseek-ai/DeepSeek-V4-Flash-0731"],
  ["deepseek-flash", "deepseek-ai/DeepSeek-V4.1-Flash-1017"],
  ["deepseek-v4-flash", "deepseek-ai/DeepSeek-V4.1-Flash-1017"],
  ["deepseek-v4.1-flash", "deepseek-ai/DeepSeek-V4.1-Flash-1017"],
  ["deepseek-v4.1-flash-1017", "deepseek-ai/DeepSeek-V4.1-Flash-1017"]
]);

// Official deepseek-flash serves V4.1-Flash-1017 without a versioned API ID.
const OFFICIAL_MODEL_MAP = new Map([
  ["deepseek-flash", "deepseek-flash"],
  ["deepseek-v4-flash", "deepseek-flash"],
  ["deepseek-v4.1-flash", "deepseek-flash"],
  ["deepseek-v4.1-flash-1017", "deepseek-flash"],
  ["deepseek-v4-pro", "deepseek-v4-pro"]
]);

const NOVITA_MODEL_MAP = new Map([
  ["deepseek-v4-pro", "deepseek/deepseek-v4-pro"],
  ["deepseek-v4-flash", "deepseek/deepseek-v4-flash"]
]);

const PROVIDER_ALIASES = new Map([
  ["deepseek", "deepseek"],
  ["official", "deepseek"],
  ["deepseek_official", "deepseek"],
  ["deepinfra", "deepinfra"],
  ["deep_infra", "deepinfra"],
  ["novita", "novita"],
  ["novita.ai", "novita"],
  ["novita_ai", "novita"]
]);

const AUTO_PROVIDER_ALIASES = new Set(["auto", "cost", "cost_optimized", "cost-optimized"]);

const PROVIDERS = Object.freeze({
  deepseek: {
    label: "DeepSeek official",
    apiKey: (env) => env.DEEPSEEK_API_KEY || env.OPENAI_API_KEY || "",
    baseUrl: (env) => env.DEEPSEEK_BASE_URL || OFFICIAL_DEEPSEEK_BASE_URL,
    model: (_env, _role, requestedModel) => mappedOfficialModel(requestedModel)
  },
  deepinfra: {
    label: "DeepInfra",
    apiKey: (env) => env.DEEPINFRA_API_KEY || "",
    baseUrl: (env) => env.DEEPINFRA_DEEPSEEK_BASE_URL || env.DEEPINFRA_BASE_URL || DEEPINFRA_DEEPSEEK_BASE_URL,
    model: (env, role, requestedModel, useProviderModelOverride = true) => (useProviderModelOverride
      ? providerModelOverride(env, "DEEPINFRA", role)
      : "")
      || mappedProviderModel(requestedModel, DEEPINFRA_MODEL_MAP, "deepseek-ai")
  },
  novita: {
    label: "novita.ai",
    apiKey: (env) => env.NOVITA_API_KEY || "",
    baseUrl: (env) => env.NOVITA_DEEPSEEK_BASE_URL || env.NOVITA_BASE_URL || NOVITA_DEEPSEEK_BASE_URL,
    model: (env, role, requestedModel, useProviderModelOverride = true) => (useProviderModelOverride
      ? providerModelOverride(env, "NOVITA", role)
      : "")
      || mappedProviderModel(requestedModel, NOVITA_MODEL_MAP, "deepseek")
  }
});

export function deepSeekProviderConfig(env = process.env, options = {}) {
  const modelRole = deepSeekModelRole(options.modelRole || options.role || modelRoleForModel(options.model));
  const provider = deepSeekProviderName(env, { ...options, modelRole });
  const adapter = PROVIDERS[provider];
  const requestedModel = String(
    options.model || deepSeekRequestedModelForProviderRole(env, provider, modelRole)
  ).trim();
  const explicitProviderModel = String(
    options.providerModel
      || options[`${provider}Model`]
      || ""
  ).trim();

  return {
    provider,
    provider_label: adapter.label,
    api_key: adapter.apiKey(env),
    base_url: adapter.baseUrl(env),
    model: explicitProviderModel || adapter.model(
      env,
      modelRole,
      requestedModel,
      options.useProviderModelOverride !== false
    ),
    requested_model: requestedModel,
    model_role: modelRole,
    max_output_tokens: provider === "deepinfra" ? deepInfraMaxOutputTokens(env) : null,
    pricing_period: deepSeekPricingPeriod(options.now, env),
    official_base_url: OFFICIAL_DEEPSEEK_BASE_URL
  };
}

export function deepSeekRequestMaxTokens(providerConfig, requestedMaxTokens) {
  const requested = positiveTokenLimit(requestedMaxTokens, 1);
  if (normalizeConcreteProvider(providerConfig?.provider) !== "deepinfra") return requested;
  return positiveTokenLimit(
    providerConfig?.max_output_tokens,
    DEEPINFRA_DEEPSEEK_MAX_OUTPUT_TOKENS
  );
}

export function deepSeekChatCompletionsUrl(baseUrl) {
  const normalized = String(baseUrl || OFFICIAL_DEEPSEEK_BASE_URL).replace(/\/+$/, "");
  return new URL("chat/completions", `${normalized}/`);
}

// Keep task intent provider-neutral. DeepInfra and DeepSeek official expose the
// same none/low/high effects through different OpenAI-compatible request fields.
export function deepSeekThinkingRequestFields(provider, effort) {
  const normalizedProvider = normalizeConcreteProvider(provider);
  const normalizedEffort = String(effort || "").trim().toLowerCase();
  if (!normalizedProvider) throw new Error(`Unsupported DeepSeek provider selector: ${provider}`);
  if (!["none", "low", "high"].includes(normalizedEffort)) {
    throw new Error(`Unsupported DeepSeek thinking effort: ${effort}`);
  }

  if (normalizedProvider === "deepseek") {
    return normalizedEffort === "none"
      ? { thinking: { type: "disabled" } }
      : { thinking: { type: "enabled" }, reasoning_effort: normalizedEffort };
  }
  if (normalizedProvider === "deepinfra") {
    return { reasoning_effort: normalizedEffort };
  }

  // Preserve the existing Novita behavior for explicit non-thinking calls.
  // Its configured models otherwise retain their provider default.
  return normalizedEffort === "none" ? { thinking: { type: "disabled" } } : {};
}

export function deepSeekProviderConfigured(env = process.env, options = {}) {
  return Boolean(deepSeekProviderConfig(env, options).api_key);
}

export function deepSeekRedactionValues(env = process.env) {
  return [
    env.DEEPSEEK_API_KEY,
    env.DEEPINFRA_API_KEY,
    env.NOVITA_API_KEY,
    env.OPENAI_API_KEY
  ].filter(Boolean);
}

export function deepSeekProviderName(env = process.env, options = {}) {
  const configured = String(
    options.provider
      || env.TIRO_DEEPSEEK_PROVIDER
      || env.DEEPSEEK_PROVIDER
      || ""
  ).trim().toLowerCase();

  // An unset selector retains the historical official-provider behavior.
  if (!configured) return "deepseek";
  const fixedProvider = normalizeConcreteProvider(configured);
  if (fixedProvider) return fixedProvider;
  if (!AUTO_PROVIDER_ALIASES.has(configured)) {
    throw new Error(`Unsupported DeepSeek provider selector: ${configured}`);
  }

  const modelRole = deepSeekModelRole(options.modelRole || options.role || modelRoleForModel(options.model));
  if (modelRole === "routine") {
    return configuredRouteProvider(env.TIRO_DEEPSEEK_ROUTINE_PROVIDER, "deepinfra", "routine");
  }

  const pricingPeriod = deepSeekPricingPeriod(options.now, env);
  if (pricingPeriod === "peak") {
    return configuredRouteProvider(env.TIRO_DEEPSEEK_REASONING_PEAK_PROVIDER, "deepinfra", "reasoning peak");
  }
  return configuredRouteProvider(env.TIRO_DEEPSEEK_REASONING_OFF_PEAK_PROVIDER, "deepseek", "reasoning off-peak");
}

export function deepSeekPricingPeriod(now = new Date(), env = process.env) {
  const instant = now instanceof Date ? now : new Date(now);
  if (Number.isNaN(instant.getTime())) throw new Error(`Invalid DeepSeek routing time: ${now}`);
  // Weekend make-up workdays remain off-peak under the provider's Mon–Fri rule.
  if ([0, 6].includes(instant.getUTCDay())) return "off_peak";
  const date = new Date(instant.getTime() + 8 * 3600000).toISOString().slice(0, 10);
  const holidays = env.TIRO_DEEPSEEK_OFF_PEAK_HOLIDAY_RANGES ?? DEFAULT_OFF_PEAK_HOLIDAY_RANGES;
  if (String(holidays).split(",").filter(Boolean).some((range) => {
    const [start, end = start] = range.trim().split(":");
    if (!/^\d{4}-\d{2}-\d{2}$/.test(start) || !/^\d{4}-\d{2}-\d{2}$/.test(end) || start > end) {
      throw new Error(`Invalid DeepSeek holiday range: ${range}`);
    }
    return date >= start && date <= end;
  })) return "off_peak";
  const minuteOfDay = (instant.getUTCHours() * 60) + instant.getUTCMinutes();
  const configuredWindows = env.TIRO_DEEPSEEK_PEAK_WINDOWS_UTC || DEFAULT_DEEPSEEK_PEAK_WINDOWS_UTC;
  const peak = parseUtcWindows(configuredWindows).some(({ start, end }) => (
    start < end
      ? minuteOfDay >= start && minuteOfDay < end
      : minuteOfDay >= start || minuteOfDay < end
  ));
  return peak ? "peak" : "off_peak";
}

export function deepSeekModelRole(value = "") {
  const normalized = String(value || "").trim().toLowerCase();
  if (["reasoning", "reason", "pro", "heavy", "authoring", "generation"].includes(normalized)) {
    return "reasoning";
  }
  if (["routine", "flash", "summary", "default", "cheap"].includes(normalized)) {
    return "routine";
  }
  return "routine";
}

export function deepSeekRequestedModelForRole(env = process.env, role = "routine") {
  const modelRole = deepSeekModelRole(role);
  if (modelRole === "reasoning") {
    return String(
      env.TIRO_AUTONOMOUS_REASONING_MODEL
        || env.DEEPSEEK_REASONING_MODEL
        || env.DEEPSEEK_MODEL
        || DEFAULT_DEEPSEEK_REASONING_MODEL
    ).trim();
  }
  return String(
    env.TIRO_AUTONOMOUS_ROUTINE_MODEL
      || env.DEEPSEEK_ROUTINE_MODEL
      || DEFAULT_DEEPSEEK_ROUTINE_MODEL
  ).trim();
}

function deepSeekRequestedModelForProviderRole(env, provider, role) {
  const modelRole = deepSeekModelRole(role);
  if (provider !== "deepinfra") return deepSeekRequestedModelForRole(env, modelRole);
  if (modelRole === "reasoning") {
    return String(
      env.TIRO_AUTONOMOUS_REASONING_MODEL
        || env.DEEPSEEK_REASONING_MODEL
        || env.DEEPSEEK_MODEL
        || DEFAULT_DEEPINFRA_MODEL
    ).trim();
  }
  return String(
    env.TIRO_AUTONOMOUS_ROUTINE_MODEL
      || env.DEEPSEEK_ROUTINE_MODEL
      || DEFAULT_DEEPINFRA_MODEL
  ).trim();
}

function modelRoleForModel(model) {
  const normalized = String(model || "").trim().toLowerCase();
  if (!normalized) return "";
  if (normalized.includes("pro")) return "reasoning";
  if (normalized.includes("flash")) return "routine";
  return "";
}

function providerModelOverride(env, providerPrefix, role) {
  const roleName = deepSeekModelRole(role) === "reasoning" ? "REASONING" : "ROUTINE";
  return String(env[`${providerPrefix}_DEEPSEEK_${roleName}_MODEL`] || "").trim();
}

function mappedProviderModel(model, modelMap, namespace) {
  const normalized = String(model || DEFAULT_DEEPSEEK_ROUTINE_MODEL).trim();
  if (normalized.includes("/")) return normalized;
  return modelMap.get(normalized.toLowerCase()) || `${namespace}/${normalized}`;
}

function mappedOfficialModel(model) {
  const normalized = String(model || DEFAULT_DEEPSEEK_ROUTINE_MODEL).trim();
  if (normalized.includes("/")) return normalized;
  return OFFICIAL_MODEL_MAP.get(normalized.toLowerCase()) || normalized;
}

function deepInfraMaxOutputTokens(env) {
  const configured = positiveTokenLimit(
    env.DEEPINFRA_DEEPSEEK_MAX_OUTPUT_TOKENS,
    DEEPINFRA_DEEPSEEK_MAX_OUTPUT_TOKENS
  );
  return Math.min(configured, DEEPINFRA_DEEPSEEK_MAX_OUTPUT_TOKENS);
}

function positiveTokenLimit(value, fallback) {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? Math.trunc(parsed) : fallback;
}

function normalizeConcreteProvider(value) {
  return PROVIDER_ALIASES.get(String(value || "").trim().toLowerCase()) || null;
}

function configuredRouteProvider(value, fallback, routeLabel) {
  const configured = String(value || "").trim();
  if (!configured) return fallback;
  const provider = normalizeConcreteProvider(configured);
  if (!provider) throw new Error(`Unsupported ${routeLabel} DeepSeek provider: ${configured}`);
  return provider;
}

function parseUtcWindows(value) {
  const windows = String(value || "")
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean)
    .map((part) => {
      const match = /^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$/.exec(part);
      if (!match) throw new Error(`Invalid UTC peak window: ${part}`);
      const start = utcClockMinutes(match[1], match[2], false, part);
      const end = utcClockMinutes(match[3], match[4], true, part);
      if (start === end) throw new Error(`UTC peak window cannot be empty: ${part}`);
      return { start, end: end === 1440 ? 0 : end };
    });
  if (windows.length === 0) throw new Error("At least one DeepSeek UTC peak window is required.");
  return windows;
}

function utcClockMinutes(hourValue, minuteValue, allowEndOfDay, source) {
  const hour = Number(hourValue);
  const minute = Number(minuteValue);
  const validEndOfDay = allowEndOfDay && hour === 24 && minute === 0;
  if (!validEndOfDay && (hour < 0 || hour > 23 || minute < 0 || minute > 59)) {
    throw new Error(`Invalid UTC clock time in peak window: ${source}`);
  }
  return (hour * 60) + minute;
}
