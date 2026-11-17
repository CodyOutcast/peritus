import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";

const DAY_MS = 24 * 60 * 60 * 1000;
const BUDGET_RETENTION_DAYS = 370;

export class BudgetExceededError extends Error {
  constructor(message, details = {}) {
    super(message);
    this.name = "BudgetExceededError";
    this.details = details;
  }
}

export function createBudgetManager({ localWorkRoot, env = process.env, now = () => new Date() }) {
  const budgetRootPath = join(localWorkRoot, "budget");
  const ledgerRootPath = join(budgetRootPath, "provider_usage");
  const providerBillingRootPath = join(budgetRootPath, "provider_billing");
  const alertsPath = join(budgetRootPath, "budget_alerts.jsonl");
  const config = readBudgetConfig(env);

  function ensureBudgetLayout() {
    ensureDir(budgetRootPath);
    ensureDir(ledgerRootPath);
  }

  function estimate(provider, service, operation, usage = {}, metadata = {}) {
    return estimateProviderUsage(config, provider, service, operation, usage, metadata);
  }

  function check(entry) {
    const normalized = normalizeUsageEntry({ ...entry, created_at: entry.created_at || now().toISOString() }, config);
    if (!config.enabled) {
      return { ok: true, enabled: false, entry: normalized, messages: [] };
    }

    const providerConfig = config.providers[normalized.provider] || {};
    const at = now();
    const entries = readLedgerEntries(normalized.provider);
    const current = buildUsageSummary(entries, {
      provider: normalized.provider,
      at,
      config
    });
    const projected = buildUsageSummary([...entries, normalized], {
      provider: normalized.provider,
      at,
      config
    });
    const projectedDailyUsd = projected.daily.estimated_usd + projected.daily.unknown_cost_reserved_usd;
    const projectedMonthlyUsd = projected.monthly.estimated_usd + projected.monthly.unknown_cost_reserved_usd;
    const projectedDailyRequests = projected.daily.request_units;
    const projectedMonthlyRequests = projected.monthly.request_units;
    const messages = [];

    if (providerConfig.daily_usd_cap !== null && projectedDailyUsd > providerConfig.daily_usd_cap) {
      messages.push(`daily USD cap would be exceeded for ${normalized.provider}: ${projectedDailyUsd} > ${providerConfig.daily_usd_cap}`);
    }
    if (providerConfig.monthly_usd_cap !== null && projectedMonthlyUsd > providerConfig.monthly_usd_cap) {
      messages.push(`monthly USD cap would be exceeded for ${normalized.provider}: ${projectedMonthlyUsd} > ${providerConfig.monthly_usd_cap}`);
    }
    if (providerConfig.daily_request_cap !== null && projectedDailyRequests > providerConfig.daily_request_cap) {
      messages.push(`daily request cap would be exceeded for ${normalized.provider}: ${projectedDailyRequests} > ${providerConfig.daily_request_cap}`);
    }
    if (providerConfig.monthly_request_cap !== null && projectedMonthlyRequests > providerConfig.monthly_request_cap) {
      messages.push(`monthly request cap would be exceeded for ${normalized.provider}: ${projectedMonthlyRequests} > ${providerConfig.monthly_request_cap}`);
    }

    return {
      ok: messages.length === 0,
      enabled: true,
      entry: normalized,
      messages,
      current,
      projected: {
        daily_estimated_usd: projectedDailyUsd,
        monthly_estimated_usd: projectedMonthlyUsd,
        daily_request_units: projectedDailyRequests,
        monthly_request_units: projectedMonthlyRequests
      },
      caps: providerConfig
    };
  }

  async function guard(entry, fn, options = {}) {
    const startedAt = Date.now();
    const estimated = normalizeUsageEntry({
      ...entry,
      created_at: now().toISOString(),
      status: "preflight"
    }, config);
    const budgetCheck = check(estimated);
    if (!budgetCheck.ok) {
      const alert = {
        created_at: now().toISOString(),
        event: "budget.blocked",
        provider: estimated.provider,
        service: estimated.service,
        operation: estimated.operation,
        request_units: estimated.request_units,
        estimated_usd: estimated.estimated_usd,
        messages: budgetCheck.messages,
        projected: budgetCheck.projected,
        caps: budgetCheck.caps
      };
      recordAlert(alert);
      throw new BudgetExceededError("Provider budget cap would be exceeded.", alert);
    }

    try {
      const result = await fn();
      let actualEstimate = {};
      if (typeof options.actualUsage === "function") {
        actualEstimate = options.actualUsage(result) || {};
      }
      const actualEntry = {
        ...estimated,
        ...actualEstimate,
        force_record: Boolean(entry.force_record),
        status: "ok",
        duration_ms: Date.now() - startedAt
      };
      // Actual usage must be repriced. Keeping the preflight fields here would
      // silently charge the prompt-size/max-output estimate after a successful call.
      if (
        Object.hasOwn(actualEstimate, "usage")
        && !Object.hasOwn(actualEstimate, "estimated_usd")
      ) {
        delete actualEntry.estimated_usd;
        delete actualEntry.estimate_components;
        delete actualEntry.provider_reported_cost_usd;
        delete actualEntry.cost_source;
        delete actualEntry.pricing_source;
      }
      recordUsage(actualEntry);
      return result;
    } catch (error) {
      const unknownModelCost = estimated.provider === "deepseek" && estimated.service === "chat";
      recordUsage({
        ...estimated,
        ...(unknownModelCost ? {
          estimated_usd: null, estimate_components: [], cost_source: "unknown",
          pricing_source: null, reserved_estimated_usd: estimated.estimated_usd
        } : {}),
        force_record: Boolean(entry.force_record),
        status: "error",
        duration_ms: Date.now() - startedAt,
        error: sanitizeError(error)
      });
      throw error;
    }
  }

  function recordUsage(entry) {
    if (!config.enabled && !entry.force_record) return null;
    ensureBudgetLayout();
    cleanupOldBudgetLedgers();
    const normalized = normalizeUsageEntry({ ...entry, created_at: entry.created_at || now().toISOString() }, config);
    const path = ledgerPathForDate(new Date(normalized.created_at));
    appendJsonLine(path, normalized);
    return normalized;
  }

  function recordAlert(alert) {
    ensureBudgetLayout();
    appendJsonLine(alertsPath, alert);
  }

  function usageSummary({ provider = null, at = now() } = {}) {
    return buildUsageSummary(readLedgerEntries(provider), {
      provider,
      at,
      config
    });
  }

  function status({ provider = null } = {}) {
    return {
      enabled: config.enabled,
      paths: {
        budget_root_path: budgetRootPath,
        ledger_root_path: ledgerRootPath,
        provider_billing_root_path: providerBillingRootPath,
        today_ledger_path: ledgerPathForDate(now()),
        alerts_path: alertsPath
      },
      providers: provider
        ? { [provider]: config.providers[provider] || null }
        : config.providers,
      cloudflare_billing: config.cloudflare_billing,
      cost_model: config.cost_model,
      usage: usageSummary({ provider, at: now() })
    };
  }

  function providerStatus(provider) {
    const providerConfig = config.providers[provider] || null;
    const usage = usageSummary({ provider, at: now() });
    return {
      budget_enabled: config.enabled,
      hard_cap_configured: Boolean(providerConfig && (
        providerConfig.daily_usd_cap !== null ||
        providerConfig.monthly_usd_cap !== null ||
        providerConfig.daily_request_cap !== null ||
        providerConfig.monthly_request_cap !== null
      )),
      caps: providerConfig,
      today_estimated_usd: usage.daily.estimated_usd,
      today_provider_reported_usd: usage.daily.provider_reported_usd,
      today_rate_card_estimated_usd: usage.daily.rate_card_estimated_usd,
      today_request_units: usage.daily.request_units,
      month_estimated_usd: usage.monthly.estimated_usd,
      month_provider_reported_usd: usage.monthly.provider_reported_usd,
      month_rate_card_estimated_usd: usage.monthly.rate_card_estimated_usd,
      month_request_units: usage.monthly.request_units
    };
  }

  function ledgerPathForDate(date) {
    return join(ledgerRootPath, `${dateStamp(date)}.jsonl`);
  }

  function readLedgerEntries(provider = null) {
    if (!existsSync(ledgerRootPath)) return [];
    const root = resolve(ledgerRootPath);
    const entries = [];
    for (const file of readdirSync(root, { withFileTypes: true })) {
      if (!file.isFile() || !/^\d{8}\.jsonl$/.test(file.name)) continue;
      const path = join(root, file.name);
      const resolved = resolve(path);
      const relativeToRoot = relative(root, resolved);
      if (!relativeToRoot || relativeToRoot.startsWith("..") || relativeToRoot.includes(":")) continue;
      for (const line of readFileLines(path)) {
        try {
          const entry = JSON.parse(line);
          if (!entry?.provider) continue;
          if (provider && entry.provider !== provider) continue;
          entries.push(entry);
        } catch {
          // Skip malformed ledger rows; status should not fail because of one bad line.
        }
      }
    }
    return entries;
  }

  function cleanupOldBudgetLedgers() {
    if (!existsSync(ledgerRootPath)) return;
    const cutoffMs = Date.now() - BUDGET_RETENTION_DAYS * DAY_MS;
    const root = resolve(ledgerRootPath);
    for (const file of readdirSync(root, { withFileTypes: true })) {
      if (!file.isFile() || !/^\d{8}\.jsonl$/.test(file.name)) continue;
      const path = join(root, file.name);
      const resolved = resolve(path);
      const relativeToRoot = relative(root, resolved);
      if (!relativeToRoot || relativeToRoot.startsWith("..") || relativeToRoot.includes(":")) continue;
      try {
        if (statSync(path).mtimeMs < cutoffMs) unlinkSync(path);
      } catch {
        // Budget cleanup must never break provider calls.
      }
    }
  }

  return {
    config,
    paths: {
      budgetRootPath,
      ledgerRootPath,
      providerBillingRootPath,
      alertsPath
    },
    estimate,
    check,
    guard,
    recordUsage,
    status,
    providerStatus,
    usageSummary
  };
}

function readBudgetConfig(env) {
  return {
    enabled: envFlag(env.TIRO_BUDGET_ENABLED, true),
    providers: {
      deepseek: {
        daily_usd_cap: nullableNumber(env.TIRO_BUDGET_DEEPSEEK_DAILY_USD),
        monthly_usd_cap: nullableNumber(env.TIRO_BUDGET_DEEPSEEK_MONTHLY_USD),
        daily_request_cap: nullableInteger(env.TIRO_BUDGET_DEEPSEEK_DAILY_REQUESTS),
        monthly_request_cap: nullableInteger(env.TIRO_BUDGET_DEEPSEEK_MONTHLY_REQUESTS)
      },
      unifuncs: {
        daily_usd_cap: nullableNumber(env.TIRO_BUDGET_UNIFUNCS_DAILY_USD),
        monthly_usd_cap: nullableNumber(env.TIRO_BUDGET_UNIFUNCS_MONTHLY_USD),
        daily_request_cap: nullableInteger(env.TIRO_BUDGET_UNIFUNCS_DAILY_REQUESTS),
        monthly_request_cap: nullableInteger(env.TIRO_BUDGET_UNIFUNCS_MONTHLY_REQUESTS)
      },
      cloudflare: {
        daily_usd_cap: envNumber(env.TIRO_BUDGET_CLOUDFLARE_DAILY_USD, 10),
        monthly_usd_cap: envNumber(env.TIRO_BUDGET_CLOUDFLARE_MONTHLY_USD, 100),
        daily_request_cap: envInteger(env.TIRO_BUDGET_CLOUDFLARE_DAILY_REQUESTS, 5000),
        monthly_request_cap: envInteger(env.TIRO_BUDGET_CLOUDFLARE_MONTHLY_REQUESTS, 100000)
      }
    },
    cloudflare_billing: {
      workers_plan: envEnum(env.TIRO_CLOUDFLARE_WORKERS_PLAN, ["auto", "free", "paid"], "auto"),
      vectorize_included_queried_dimensions_override: nullableInteger(
        env.TIRO_CLOUDFLARE_VECTORIZE_INCLUDED_QUERIED_DIMENSIONS
      ),
      vectorize_included_stored_dimensions_override: nullableInteger(
        env.TIRO_CLOUDFLARE_VECTORIZE_INCLUDED_STORED_DIMENSIONS
      ),
      vectorize_free_included_queried_dimensions: envInteger(
        env.TIRO_CLOUDFLARE_VECTORIZE_FREE_INCLUDED_QUERIED_DIMENSIONS,
        30_000_000
      ),
      vectorize_paid_included_queried_dimensions: envInteger(
        env.TIRO_CLOUDFLARE_VECTORIZE_PAID_INCLUDED_QUERIED_DIMENSIONS,
        50_000_000
      ),
      vectorize_free_included_stored_dimensions: envInteger(
        env.TIRO_CLOUDFLARE_VECTORIZE_FREE_INCLUDED_STORED_DIMENSIONS,
        5_000_000
      ),
      vectorize_paid_included_stored_dimensions: envInteger(
        env.TIRO_CLOUDFLARE_VECTORIZE_PAID_INCLUDED_STORED_DIMENSIONS,
        10_000_000
      ),
      workers_ai_included_neurons_per_day: envNumber(
        env.TIRO_CLOUDFLARE_WORKERS_AI_INCLUDED_NEURONS_PER_DAY,
        10_000
      ),
      workers_ai_usd_per_1k_neurons: envNumber(
        env.TIRO_COST_CLOUDFLARE_WORKERS_AI_USD_PER_1K_NEURONS,
        0.011
      )
    },
    cost_model: {
      deepseek_request_usd: envNumber(env.TIRO_COST_DEEPSEEK_REQUEST_USD, 0),
      deepseek_v4_flash_off_peak_cache_hit_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPSEEK_V4_FLASH_OFF_PEAK_CACHE_HIT_USD_PER_MILLION_TOKENS,
        0.003
      ),
      deepseek_v4_flash_off_peak_cache_miss_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPSEEK_V4_FLASH_OFF_PEAK_CACHE_MISS_USD_PER_MILLION_TOKENS,
        0.15
      ),
      deepseek_v4_flash_off_peak_output_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPSEEK_V4_FLASH_OFF_PEAK_OUTPUT_USD_PER_MILLION_TOKENS,
        0.6
      ),
      deepseek_v4_flash_peak_cache_hit_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPSEEK_V4_FLASH_PEAK_CACHE_HIT_USD_PER_MILLION_TOKENS,
        0.006
      ),
      deepseek_v4_flash_peak_cache_miss_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPSEEK_V4_FLASH_PEAK_CACHE_MISS_USD_PER_MILLION_TOKENS,
        0.3
      ),
      deepseek_v4_flash_peak_output_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPSEEK_V4_FLASH_PEAK_OUTPUT_USD_PER_MILLION_TOKENS,
        1.2
      ),
      deepseek_v4_pro_off_peak_cache_hit_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPSEEK_V4_PRO_OFF_PEAK_CACHE_HIT_USD_PER_MILLION_TOKENS,
        0.022
      ),
      deepseek_v4_pro_off_peak_cache_miss_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPSEEK_V4_PRO_OFF_PEAK_CACHE_MISS_USD_PER_MILLION_TOKENS,
        0.66
      ),
      deepseek_v4_pro_off_peak_output_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPSEEK_V4_PRO_OFF_PEAK_OUTPUT_USD_PER_MILLION_TOKENS,
        1.98
      ),
      deepseek_v4_pro_peak_cache_hit_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPSEEK_V4_PRO_PEAK_CACHE_HIT_USD_PER_MILLION_TOKENS,
        0.044
      ),
      deepseek_v4_pro_peak_cache_miss_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPSEEK_V4_PRO_PEAK_CACHE_MISS_USD_PER_MILLION_TOKENS,
        1.32
      ),
      deepseek_v4_pro_peak_output_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPSEEK_V4_PRO_PEAK_OUTPUT_USD_PER_MILLION_TOKENS,
        3.96
      ),
      // V4.1-Flash-1017 standard tier, including the current 51% promotion.
      // https://deepinfra.com/deepseek-ai/DeepSeek-V4.1-Flash-1017/api
      deepinfra_v4_flash_1017_cache_hit_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPINFRA_V4_FLASH_1017_CACHE_HIT_USD_PER_MILLION_TOKENS,
        0.00294
      ),
      deepinfra_v4_flash_1017_cache_miss_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPINFRA_V4_FLASH_1017_CACHE_MISS_USD_PER_MILLION_TOKENS,
        0.098
      ),
      deepinfra_v4_flash_1017_output_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPINFRA_V4_FLASH_1017_OUTPUT_USD_PER_MILLION_TOKENS,
        0.294
      ),
      deepinfra_v4_flash_1017_pricing_checked_at: "2026-10-19",
      deepinfra_v4_flash_cache_hit_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPINFRA_V4_FLASH_CACHE_HIT_USD_PER_MILLION_TOKENS,
        0.0042
      ),
      deepinfra_v4_flash_cache_miss_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPINFRA_V4_FLASH_CACHE_MISS_USD_PER_MILLION_TOKENS,
        0.14
      ),
      deepinfra_v4_flash_output_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPINFRA_V4_FLASH_OUTPUT_USD_PER_MILLION_TOKENS,
        0.42
      ),
      deepinfra_v4_flash_0731_cache_hit_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPINFRA_V4_FLASH_0731_CACHE_HIT_USD_PER_MILLION_TOKENS,
        0.015
      ),
      deepinfra_v4_flash_0731_cache_miss_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPINFRA_V4_FLASH_0731_CACHE_MISS_USD_PER_MILLION_TOKENS,
        0.06
      ),
      deepinfra_v4_flash_0731_output_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPINFRA_V4_FLASH_0731_OUTPUT_USD_PER_MILLION_TOKENS,
        0.18
      ),
      deepinfra_v4_pro_cache_hit_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPINFRA_V4_PRO_CACHE_HIT_USD_PER_MILLION_TOKENS,
        0.1
      ),
      deepinfra_v4_pro_cache_miss_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPINFRA_V4_PRO_CACHE_MISS_USD_PER_MILLION_TOKENS,
        1.3
      ),
      deepinfra_v4_pro_output_usd_per_million_tokens: envNumber(
        env.TIRO_COST_DEEPINFRA_V4_PRO_OUTPUT_USD_PER_MILLION_TOKENS,
        2.6
      ),
      deepseek_pricing_version: "2026-10-07",
      deepinfra_pricing_checked_at: "2026-10-07",
      deepseek_input_usd_per_million_tokens: envNumber(env.TIRO_COST_DEEPSEEK_INPUT_USD_PER_MILLION_TOKENS, 0.55),
      deepseek_output_usd_per_million_tokens: envNumber(env.TIRO_COST_DEEPSEEK_OUTPUT_USD_PER_MILLION_TOKENS, 2.19),
      unifuncs_web_search_usd_per_request: envNumber(env.TIRO_COST_UNIFUNCS_WEB_SEARCH_USD_PER_REQUEST, 0.01),
      unifuncs_deep_search_usd_per_request: envNumber(env.TIRO_COST_UNIFUNCS_DEEP_SEARCH_USD_PER_REQUEST, 0.1),
      unifuncs_deep_research_usd_per_request: envNumber(env.TIRO_COST_UNIFUNCS_DEEP_RESEARCH_USD_PER_REQUEST, 0.5),
      cloudflare_workers_ai_embedding_usd_per_request: envNumber(env.TIRO_COST_CLOUDFLARE_WORKERS_AI_EMBED_USD_PER_REQUEST, 0),
      cloudflare_workers_ai_embedding_usd_per_1k_chars: envNumber(env.TIRO_COST_CLOUDFLARE_WORKERS_AI_EMBED_USD_PER_1K_CHARS, 0.000003),
      cloudflare_vectorize_upsert_usd_per_request: envNumber(env.TIRO_COST_CLOUDFLARE_VECTORIZE_UPSERT_USD_PER_REQUEST, 0),
      cloudflare_vectorize_query_usd_per_request: envNumber(env.TIRO_COST_CLOUDFLARE_VECTORIZE_QUERY_USD_PER_REQUEST, 0),
      cloudflare_vectorize_index_usd_per_request: envNumber(env.TIRO_COST_CLOUDFLARE_VECTORIZE_INDEX_USD_PER_REQUEST, 0),
      cloudflare_vectorize_query_usd_per_million_dimensions: envNumber(env.TIRO_COST_CLOUDFLARE_VECTORIZE_QUERY_USD_PER_MILLION_DIMENSIONS, 0.01),
      cloudflare_vectorize_stored_usd_per_100m_dimensions: envNumber(env.TIRO_COST_CLOUDFLARE_VECTORIZE_STORED_USD_PER_100M_DIMENSIONS, 0.05),
      cloudflare_vectorize_estimated_vector_count: envInteger(env.TIRO_CLOUDFLARE_VECTORIZE_ESTIMATED_VECTOR_COUNT, 0)
    }
  };
}

function estimateProviderUsage(config, provider, service, operation, usage = {}, metadata = {}) {
  const normalizedProvider = normalizeProvider(provider);
  const requestUnits = positiveInteger(usage.request_units, 1);
  const cost = config.cost_model;
  const components = [];
  let estimatedUsd = 0;
  let providerReportedCostUsd = null;
  let costSource = "rate_card";
  let pricingSource = null;
  let routeProvider = normalizedProvider;

  if (normalizedProvider === "cloudflare" && service === "workers_ai" && operation === "embedding") {
    const textChars = positiveNumber(usage.text_chars, 0);
    estimatedUsd += cost.cloudflare_workers_ai_embedding_usd_per_request * requestUnits;
    components.push({ kind: "request", units: requestUnits, usd: cost.cloudflare_workers_ai_embedding_usd_per_request * requestUnits });
    estimatedUsd += (textChars / 1000) * cost.cloudflare_workers_ai_embedding_usd_per_1k_chars;
    components.push({ kind: "input_chars", units: textChars, usd: (textChars / 1000) * cost.cloudflare_workers_ai_embedding_usd_per_1k_chars });
  } else if (normalizedProvider === "cloudflare" && service === "vectorize" && operation === "upsert") {
    const dimensions = positiveNumber(usage.dimensions, 0);
    const vectorCount = positiveInteger(usage.vector_count, requestUnits);
    const storedDimensions = dimensions * vectorCount;
    const requestUsd = cost.cloudflare_vectorize_upsert_usd_per_request * requestUnits;
    const storedUsd = (storedDimensions / 100_000_000) * cost.cloudflare_vectorize_stored_usd_per_100m_dimensions;
    estimatedUsd += requestUsd + storedUsd;
    components.push({ kind: "request", units: requestUnits, usd: requestUsd });
    components.push({ kind: "stored_dimensions", units: storedDimensions, usd: storedUsd });
  } else if (normalizedProvider === "cloudflare" && service === "vectorize" && operation === "query") {
    const dimensions = positiveNumber(usage.dimensions, 0);
    const indexStoredDimensions = positiveNumber(
      usage.index_stored_dimensions,
      dimensions * positiveInteger(usage.index_vector_count, cost.cloudflare_vectorize_estimated_vector_count)
    );
    const queryDimensions = dimensions * requestUnits;
    const requestUsd = cost.cloudflare_vectorize_query_usd_per_request * requestUnits;
    const queryUsd = (queryDimensions / 1_000_000) * cost.cloudflare_vectorize_query_usd_per_million_dimensions;
    estimatedUsd += requestUsd + queryUsd;
    components.push({ kind: "request", units: requestUnits, usd: requestUsd });
    components.push({ kind: "query_vector_dimensions", units: queryDimensions, usd: 0 });
    if (indexStoredDimensions > 0) components.push({ kind: "index_stored_dimensions", units: indexStoredDimensions, usd: 0 });
    components.push({ kind: "queried_dimensions", units: queryDimensions, usd: queryUsd });
  } else if (normalizedProvider === "cloudflare" && service === "vectorize" && operation.startsWith("index.")) {
    estimatedUsd += cost.cloudflare_vectorize_index_usd_per_request * requestUnits;
    components.push({ kind: "request", units: requestUnits, usd: estimatedUsd });
  } else if (normalizedProvider === "unifuncs") {
    const unitCost = service === "deep_research" || operation === "deep_research"
      ? cost.unifuncs_deep_research_usd_per_request
      : service === "deep_search" || operation === "deep_search"
        ? cost.unifuncs_deep_search_usd_per_request
        : cost.unifuncs_web_search_usd_per_request;
    estimatedUsd += unitCost * requestUnits;
    components.push({ kind: "request", units: requestUnits, usd: estimatedUsd });
  } else if (normalizedProvider === "deepseek" && service === "chat") {
    const modelEstimate = estimateDeepSeekCompatibleUsage(config, operation, usage, metadata);
    estimatedUsd = modelEstimate.estimated_usd;
    components.push(...modelEstimate.estimate_components);
    providerReportedCostUsd = modelEstimate.provider_reported_cost_usd;
    costSource = modelEstimate.cost_source;
    pricingSource = modelEstimate.pricing_source;
    routeProvider = modelEstimate.route_provider;
  }

  return {
    request_units: requestUnits,
    estimated_usd: roundUsd(estimatedUsd),
    estimate_components: components.map((component) => ({ ...component, usd: roundUsd(component.usd) })),
    route_provider: routeProvider,
    provider_reported_cost_usd: providerReportedCostUsd === null ? null : roundUsd(providerReportedCostUsd),
    cost_source: costSource,
    pricing_source: pricingSource
  };
}

function estimateDeepSeekCompatibleUsage(config, operation, usage, metadata) {
  const cost = config.cost_model;
  const requestUnits = positiveInteger(usage.request_units, 1);
  const routeProvider = normalizeModelRouteProvider(
    metadata.route_provider || metadata.provider || "deepseek"
  );
  const providerReportedCostUsd = finiteNonNegativeOrNull(
    usage.provider_reported_cost_usd ?? usage.estimated_cost
  );
  if (providerReportedCostUsd !== null) {
    return {
      estimated_usd: providerReportedCostUsd,
      estimate_components: [{
        kind: "provider_reported_cost",
        units: requestUnits,
        usd: providerReportedCostUsd
      }],
      provider_reported_cost_usd: providerReportedCostUsd,
      cost_source: "provider_reported",
      pricing_source: routeProvider === "deepinfra"
        ? "deepinfra_response_usage.estimated_cost"
        : `${routeProvider}_response_reported_cost`,
      route_provider: routeProvider
    };
  }

  const modelRole = deepSeekCostModelRole(metadata, operation);
  const pricingPeriod = metadata.pricing_period === "peak" ? "peak" : "off_peak";
  const rateCard = deepSeekCompatibleRateCard(
    cost,
    routeProvider,
    modelRole,
    pricingPeriod,
    metadata.model || operation
  );
  const inputTokens = positiveNumber(
    usage.input_tokens,
    approximateTokensFromChars(usage.input_chars || 0)
  );
  const cacheTokens = normalizedCacheTokens(usage, inputTokens);
  const outputTokens = positiveNumber(usage.output_tokens, usage.max_output_tokens || 0);
  const requestUsd = cost.deepseek_request_usd * requestUnits;
  const cacheHitUsd = (cacheTokens.hit / 1_000_000) * rateCard.cache_hit;
  const cacheMissUsd = (cacheTokens.miss / 1_000_000) * rateCard.cache_miss;
  const outputUsd = (outputTokens / 1_000_000) * rateCard.output;
  return {
    estimated_usd: requestUsd + cacheHitUsd + cacheMissUsd + outputUsd,
    estimate_components: [
      { kind: "request", units: requestUnits, usd: requestUsd },
      { kind: "input_cache_hit_tokens", units: cacheTokens.hit, usd: cacheHitUsd },
      { kind: "input_cache_miss_tokens", units: cacheTokens.miss, usd: cacheMissUsd },
      { kind: "output_tokens", units: outputTokens, usd: outputUsd }
    ],
    provider_reported_cost_usd: null,
    cost_source: "rate_card",
    pricing_source: rateCard.source,
    route_provider: routeProvider
  };
}

function deepSeekCompatibleRateCard(cost, routeProvider, modelRole, pricingPeriod, routedModel = "") {
  if (routeProvider === "deepinfra") {
    const normalizedModel = String(routedModel || "").toLowerCase();
    const isFlash1017 = normalizedModel.includes("flash-1017");
    const prefix = isFlash1017 ? "deepinfra_v4_flash_1017" : normalizedModel.includes("flash-0731")
      ? "deepinfra_v4_flash_0731"
      : modelRole === "reasoning" ? "deepinfra_v4_pro" : "deepinfra_v4_flash";
    return {
      cache_hit: cost[`${prefix}_cache_hit_usd_per_million_tokens`],
      cache_miss: cost[`${prefix}_cache_miss_usd_per_million_tokens`],
      output: cost[`${prefix}_output_usd_per_million_tokens`],
      source: `deepinfra_model_catalog_checked_${isFlash1017 ? cost.deepinfra_v4_flash_1017_pricing_checked_at : cost.deepinfra_pricing_checked_at}`
    };
  }
  if (routeProvider === "deepseek") {
    const role = modelRole === "reasoning" ? "pro" : "flash";
    const prefix = `deepseek_v4_${role}_${pricingPeriod}`;
    return {
      cache_hit: cost[`${prefix}_cache_hit_usd_per_million_tokens`],
      cache_miss: cost[`${prefix}_cache_miss_usd_per_million_tokens`],
      output: cost[`${prefix}_output_usd_per_million_tokens`],
      source: `deepseek_official_rate_card_${cost.deepseek_pricing_version}_${pricingPeriod}`
    };
  }
  return {
    cache_hit: cost.deepseek_input_usd_per_million_tokens,
    cache_miss: cost.deepseek_input_usd_per_million_tokens,
    output: cost.deepseek_output_usd_per_million_tokens,
    source: `legacy_${routeProvider}_configured_rate`
  };
}

function normalizedCacheTokens(usage, inputTokens) {
  const rawHit = finiteNonNegativeOrNull(usage.input_cache_hit_tokens);
  const rawMiss = finiteNonNegativeOrNull(usage.input_cache_miss_tokens);
  if (rawHit === null && rawMiss === null) return { hit: 0, miss: inputTokens };
  const hit = rawHit ?? Math.max(0, inputTokens - rawMiss);
  const miss = rawMiss ?? Math.max(0, inputTokens - hit);
  const unclassified = Math.max(0, inputTokens - hit - miss);
  return { hit, miss: miss + unclassified };
}

function deepSeekCostModelRole(metadata, operation) {
  const routedModel = String(metadata.model || operation || "").toLowerCase();
  if (routedModel.includes("flash")) return "routine";
  if (routedModel.includes("pro")) return "reasoning";
  const configured = String(metadata.model_role || "").trim().toLowerCase();
  if (["reasoning", "pro", "heavy"].includes(configured)) return "reasoning";
  if (["routine", "flash", "cheap"].includes(configured)) return "routine";
  const model = String(metadata.requested_model || "").toLowerCase();
  return model.includes("pro") ? "reasoning" : "routine";
}

function normalizeModelRouteProvider(value) {
  const provider = String(value || "deepseek").trim().toLowerCase();
  if (["deepinfra", "deep_infra"].includes(provider)) return "deepinfra";
  if (["deepseek", "official", "deepseek_official"].includes(provider)) return "deepseek";
  if (["novita", "novita.ai", "novita_ai"].includes(provider)) return "novita";
  return safeName(provider);
}

function normalizeUsageEntry(entry, config) {
  const provider = normalizeProvider(entry.provider);
  const service = safeName(entry.service || provider);
  const operation = safeName(entry.operation || "request");
  const estimate = entry.estimated_usd === undefined || entry.estimate_components === undefined
    ? estimateProviderUsage(config, provider, service, operation, entry.usage || entry, entry.metadata || {})
    : {};
  const routeProvider = normalizeModelRouteProvider(
    entry.route_provider
      || estimate.route_provider
      || entry.metadata?.route_provider
      || entry.metadata?.provider
      || provider
  );
  const providerReportedCostUsd = finiteNonNegativeOrNull(
    entry.provider_reported_cost_usd ?? estimate.provider_reported_cost_usd
  );

  return {
    usage_event_id: entry.usage_event_id || idFromParts("provider_usage", [
      entry.created_at || new Date().toISOString(),
      provider,
      service,
      operation,
      JSON.stringify(entry.metadata || {})
    ]),
    created_at: entry.created_at || new Date().toISOString(),
    provider,
    service,
    operation,
    route_provider: routeProvider,
    status: safeName(entry.status || "ok"),
    request_units: positiveInteger(entry.request_units ?? estimate.request_units, 1),
    estimated_usd: entry.cost_source === "unknown" ? null : roundUsd(positiveNumber(entry.estimated_usd ?? estimate.estimated_usd, 0)),
    reserved_estimated_usd: finiteNonNegativeOrNull(entry.reserved_estimated_usd),
    estimate_components: entry.estimate_components || estimate.estimate_components || [],
    provider_reported_cost_usd: providerReportedCostUsd === null ? null : roundUsd(providerReportedCostUsd),
    cost_source: safeName(entry.cost_source || estimate.cost_source || "legacy_estimate"),
    pricing_source: entry.pricing_source || estimate.pricing_source || null,
    usage: redactBudgetMetadata(entry.usage || {}),
    metadata: redactBudgetMetadata(entry.metadata || {}),
    duration_ms: Number.isFinite(Number(entry.duration_ms)) ? Number(entry.duration_ms) : null,
    headers_latency_ms: finiteNonNegativeOrNull(entry.headers_latency_ms),
    provider_request_id: entry.provider_request_id ? String(entry.provider_request_id).slice(0, 120) : null,
    error: entry.error ? sanitizeError(entry.error) : null
  };
}

function buildUsageSummary(entries, { provider = null, at = new Date(), config } = {}) {
  const dailyPrefix = dateStamp(at);
  const monthlyPrefix = dailyPrefix.slice(0, 6);
  const validEntries = (Array.isArray(entries) ? entries : []).filter((entry) => entry?.provider);
  const dailyEntries = validEntries.filter((entry) => dateStamp(new Date(entry.created_at)) === dailyPrefix);
  const monthlyEntries = validEntries.filter((entry) => dateStamp(new Date(entry.created_at)).startsWith(monthlyPrefix));
  const byProvider = {};

  for (const entry of validEntries) {
    byProvider[entry.provider] ||= [];
    byProvider[entry.provider].push(entry);
  }

  return {
    provider,
    daily: summarizeUsageEntries(dailyEntries, {
      config,
      scope: "daily",
      contextEntries: monthlyEntries,
      dailyPrefix
    }),
    monthly: summarizeUsageEntries(monthlyEntries, {
      config,
      scope: "monthly"
    }),
    all: summarizeUsageEntries(validEntries, {
      config,
      scope: "all"
    }),
    by_provider: Object.fromEntries(
      Object.entries(byProvider).map(([key, providerEntries]) => [
        key,
        summarizeUsageEntries(providerEntries, { config, scope: "all" })
      ])
    )
  };
}

function summarizeUsageEntries(entries, {
  config,
  scope = "all",
  contextEntries = entries,
  dailyPrefix = null
} = {}) {
  const total = emptyUsageTotals();
  const cloudflareEntries = [];

  for (const entry of entries || []) {
    total.events += 1;
    total.request_units += positiveInteger(entry.request_units, 0);
    if (entry.status === "ok") total.ok_events += 1;
    if (entry.status === "error") total.error_events += 1;
    if (entry.provider === "cloudflare") {
      cloudflareEntries.push(entry);
      continue;
    }
    // Historical interrupted model estimates are reservations too; preserve their rows.
    if (entry.provider === "deepseek" && entry.service === "chat"
      && (entry.cost_source === "unknown" || (entry.status === "error" && entry.provider_reported_cost_usd == null))) {
      total.unknown_cost_events += 1;
      total.unknown_cost_reserved_usd += positiveNumber(entry.reserved_estimated_usd ?? entry.estimated_usd, 0);
      continue;
    }
    const estimatedUsd = positiveNumber(entry.estimated_usd, 0);
    const costSource = safeName(entry.cost_source || "legacy_estimate");
    total.by_cost_source[costSource] = roundUsd(
      positiveNumber(total.by_cost_source[costSource], 0) + estimatedUsd
    );
    if (costSource === "provider_reported") {
      total.provider_reported_usd += estimatedUsd;
      total.provider_reported_events += 1;
    } else {
      total.rate_card_estimated_usd += estimatedUsd;
      total.rate_card_estimated_events += 1;
    }
    total.estimated_usd += estimatedUsd;
    total.gross_estimated_usd += estimatedUsd;
  }

  if (cloudflareEntries.length) {
    let cloudflare;
    if (scope === "daily") {
      const cloudflareContext = (contextEntries || []).filter((entry) => entry.provider === "cloudflare");
      const throughDay = cloudflareContext.filter(
        (entry) => dateStamp(new Date(entry.created_at)) <= dailyPrefix
      );
      const beforeDay = cloudflareContext.filter(
        (entry) => dateStamp(new Date(entry.created_at)) < dailyPrefix
      );
      cloudflare = subtractCloudflareBilling(
        cloudflareBillingForMonth(throughDay, config),
        cloudflareBillingForMonth(beforeDay, config)
      );
    } else if (scope === "monthly") {
      cloudflare = cloudflareBillingForMonth(cloudflareEntries, config);
    } else {
      cloudflare = cloudflareBillingAcrossMonths(cloudflareEntries, config);
    }
    total.estimated_usd += cloudflare.billable_estimated_usd;
    total.gross_estimated_usd += cloudflare.gross_estimated_usd;
    total.cloudflare = cloudflare;
  }

  return finalizeUsageTotals(total);
}

function cloudflareBillingAcrossMonths(entries, config) {
  const byMonth = {};
  for (const entry of entries || []) {
    const month = dateStamp(new Date(entry.created_at)).slice(0, 6);
    byMonth[month] ||= [];
    byMonth[month].push(entry);
  }
  return combineCloudflareBillings(
    Object.values(byMonth).map((monthEntries) => cloudflareBillingForMonth(monthEntries, config))
  );
}

function cloudflareBillingForMonth(entries, config) {
  const successful = (entries || [])
    .filter((entry) => ["ok", "preflight"].includes(entry.status))
    .sort((left, right) => Date.parse(left.created_at) - Date.parse(right.created_at));
  const cost = config.cost_model;
  const billingConfig = config.cloudflare_billing;
  const indexUsage = new Map();
  const workersAiGrossByDay = new Map();
  let queryVectorDimensions = 0;
  let vectorizeRequestUsd = 0;
  let workersAiGrossUsd = 0;

  for (const entry of successful) {
    if (entry.service === "workers_ai" && entry.operation === "embedding") {
      const gross = estimateProviderUsage(
        config,
        "cloudflare",
        entry.service,
        entry.operation,
        entry.usage || {}
      ).estimated_usd;
      const day = dateStamp(new Date(entry.created_at));
      workersAiGrossByDay.set(day, (workersAiGrossByDay.get(day) || 0) + gross);
      workersAiGrossUsd += gross;
      continue;
    }
    if (entry.service !== "vectorize") continue;

    const requestUnits = positiveInteger(entry.request_units, 1);
    const index = safeName(entry.metadata?.index || "default");
    const state = indexUsage.get(index) || {
      observed_stored_dimensions: 0,
      upserted_dimensions: 0
    };
    if (entry.operation === "query") {
      const dimensions = positiveNumber(entry.usage?.dimensions, componentUnits(entry, "query_vector_dimensions"));
      queryVectorDimensions += dimensions * requestUnits;
      state.observed_stored_dimensions = Math.max(
        state.observed_stored_dimensions,
        positiveNumber(
          entry.usage?.index_stored_dimensions,
          componentUnits(entry, "index_stored_dimensions")
        )
      );
      vectorizeRequestUsd += cost.cloudflare_vectorize_query_usd_per_request * requestUnits;
    } else if (entry.operation === "upsert") {
      const dimensions = positiveNumber(entry.usage?.dimensions, 0);
      const vectorCount = positiveInteger(entry.usage?.vector_count, requestUnits);
      state.upserted_dimensions += dimensions * vectorCount;
      vectorizeRequestUsd += cost.cloudflare_vectorize_upsert_usd_per_request * requestUnits;
    } else if (entry.operation.startsWith("index.")) {
      vectorizeRequestUsd += cost.cloudflare_vectorize_index_usd_per_request * requestUnits;
    }
    indexUsage.set(index, state);
  }

  const storedDimensions = [...indexUsage.values()].reduce(
    (sum, state) => sum + Math.max(state.observed_stored_dimensions, state.upserted_dimensions),
    0
  );
  const queriedDimensions = storedDimensions + queryVectorDimensions;
  const plan = effectiveCloudflareWorkersPlan(billingConfig, {
    queriedDimensions,
    storedDimensions
  });
  const includedQueriedDimensions = cloudflareIncludedDimensions(
    billingConfig,
    plan,
    "queried"
  );
  const includedStoredDimensions = cloudflareIncludedDimensions(
    billingConfig,
    plan,
    "stored"
  );
  const billableQueriedDimensions = plan === "paid"
    ? Math.max(0, queriedDimensions - includedQueriedDimensions)
    : 0;
  const billableStoredDimensions = plan === "paid"
    ? Math.max(0, storedDimensions - includedStoredDimensions)
    : 0;
  const vectorizeQueryGrossUsd = (
    queriedDimensions / 1_000_000
  ) * cost.cloudflare_vectorize_query_usd_per_million_dimensions;
  const vectorizeStorageGrossUsd = (
    storedDimensions / 100_000_000
  ) * cost.cloudflare_vectorize_stored_usd_per_100m_dimensions;
  const vectorizeBillableUsd = vectorizeRequestUsd
    + (billableQueriedDimensions / 1_000_000)
      * cost.cloudflare_vectorize_query_usd_per_million_dimensions
    + (billableStoredDimensions / 100_000_000)
      * cost.cloudflare_vectorize_stored_usd_per_100m_dimensions;
  const workersAiIncludedUsdPerDay = (
    billingConfig.workers_ai_included_neurons_per_day / 1000
  ) * billingConfig.workers_ai_usd_per_1k_neurons;
  const workersAiBillableUsd = plan === "paid"
    ? [...workersAiGrossByDay.values()].reduce(
      (sum, gross) => sum + Math.max(0, gross - workersAiIncludedUsdPerDay),
      0
    )
    : 0;
  const grossEstimatedUsd = vectorizeRequestUsd
    + vectorizeQueryGrossUsd
    + vectorizeStorageGrossUsd
    + workersAiGrossUsd;
  const billableEstimatedUsd = vectorizeBillableUsd + workersAiBillableUsd;

  return {
    workers_plan: plan,
    gross_estimated_usd: roundUsd(grossEstimatedUsd),
    included_usage_credit_usd: roundUsd(Math.max(0, grossEstimatedUsd - billableEstimatedUsd)),
    billable_estimated_usd: roundUsd(billableEstimatedUsd),
    vectorize_queried_dimensions: queriedDimensions,
    vectorize_query_vector_dimensions: queryVectorDimensions,
    vectorize_stored_dimensions: storedDimensions,
    vectorize_included_queried_dimensions: includedQueriedDimensions,
    vectorize_included_stored_dimensions: includedStoredDimensions,
    vectorize_billable_queried_dimensions: billableQueriedDimensions,
    vectorize_billable_stored_dimensions: billableStoredDimensions,
    workers_ai_gross_estimated_usd: roundUsd(workersAiGrossUsd),
    workers_ai_included_usd_per_day: roundUsd(workersAiIncludedUsdPerDay),
    workers_ai_billable_estimated_usd: roundUsd(workersAiBillableUsd)
  };
}

function effectiveCloudflareWorkersPlan(config, { queriedDimensions = 0, storedDimensions = 0 } = {}) {
  if (config.workers_plan !== "auto") return config.workers_plan;
  if (
    queriedDimensions > config.vectorize_free_included_queried_dimensions
    || storedDimensions > config.vectorize_free_included_stored_dimensions
  ) {
    return "paid";
  }
  return "free";
}

function cloudflareIncludedDimensions(config, plan, kind) {
  const override = kind === "queried"
    ? config.vectorize_included_queried_dimensions_override
    : config.vectorize_included_stored_dimensions_override;
  if (override !== null) return override;
  return config[`vectorize_${plan}_included_${kind}_dimensions`];
}

function subtractCloudflareBilling(after, before) {
  const differenceFields = [
    "gross_estimated_usd",
    "included_usage_credit_usd",
    "billable_estimated_usd",
    "vectorize_queried_dimensions",
    "vectorize_query_vector_dimensions",
    "vectorize_stored_dimensions",
    "vectorize_billable_queried_dimensions",
    "vectorize_billable_stored_dimensions",
    "workers_ai_gross_estimated_usd",
    "workers_ai_billable_estimated_usd"
  ];
  const result = { ...after };
  for (const field of differenceFields) {
    result[field] = Math.max(0, positiveNumber(after[field], 0) - positiveNumber(before[field], 0));
    if (field.endsWith("_usd")) result[field] = roundUsd(result[field]);
  }
  return result;
}

function combineCloudflareBillings(values) {
  const combined = {
    workers_plan: null,
    gross_estimated_usd: 0,
    included_usage_credit_usd: 0,
    billable_estimated_usd: 0,
    vectorize_queried_dimensions: 0,
    vectorize_query_vector_dimensions: 0,
    vectorize_stored_dimensions: 0,
    vectorize_included_queried_dimensions: 0,
    vectorize_included_stored_dimensions: 0,
    vectorize_billable_queried_dimensions: 0,
    vectorize_billable_stored_dimensions: 0,
    workers_ai_gross_estimated_usd: 0,
    workers_ai_included_usd_per_day: 0,
    workers_ai_billable_estimated_usd: 0
  };
  const plans = new Set();
  for (const value of values || []) {
    if (value.workers_plan) plans.add(value.workers_plan);
    for (const [key, number] of Object.entries(value)) {
      if (key === "workers_plan") continue;
      combined[key] = positiveNumber(combined[key], 0) + positiveNumber(number, 0);
    }
  }
  combined.workers_plan = plans.size === 1 ? [...plans][0] : plans.size ? "mixed" : null;
  for (const key of Object.keys(combined)) {
    if (key.endsWith("_usd")) combined[key] = roundUsd(combined[key]);
  }
  return combined;
}

function componentUnits(entry, kind) {
  return positiveNumber(
    (entry.estimate_components || []).find((component) => component?.kind === kind)?.units,
    0
  );
}

function emptyUsageTotals() {
  return {
    events: 0,
    ok_events: 0,
    error_events: 0,
    request_units: 0,
    estimated_usd: 0,
    gross_estimated_usd: 0,
    provider_reported_usd: 0,
    provider_reported_events: 0,
    rate_card_estimated_usd: 0,
    rate_card_estimated_events: 0,
    by_cost_source: {},
    unknown_cost_events: 0,
    unknown_cost_reserved_usd: 0,
    included_usage_credit_usd: 0,
    cloudflare: null
  };
}

function finalizeUsageTotals(total) {
  const estimatedUsd = roundUsd(total.estimated_usd);
  const grossEstimatedUsd = roundUsd(total.gross_estimated_usd);
  return {
    ...total,
    estimated_usd: estimatedUsd,
    gross_estimated_usd: grossEstimatedUsd,
    provider_reported_usd: roundUsd(total.provider_reported_usd),
    unknown_cost_reserved_usd: roundUsd(total.unknown_cost_reserved_usd),
    rate_card_estimated_usd: roundUsd(total.rate_card_estimated_usd),
    by_cost_source: Object.fromEntries(
      Object.entries(total.by_cost_source || {}).map(([source, usd]) => [source, roundUsd(usd)])
    ),
    included_usage_credit_usd: roundUsd(Math.max(
      total.included_usage_credit_usd,
      grossEstimatedUsd - estimatedUsd
    ))
  };
}

function readFileLines(path) {
  try {
    return readFileSync(path, "utf8")
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
  } catch {
    return [];
  }
}

function appendJsonLine(path, entry) {
  ensureDir(dirname(path));
  writeFileSync(path, `${JSON.stringify(entry)}\n`, { flag: "a" });
}

function ensureDir(path) {
  mkdirSync(path, { recursive: true });
}

function normalizeProvider(provider) {
  const value = safeName(provider || "unknown").toLowerCase();
  if (value.startsWith("cloudflare")) return "cloudflare";
  if (value.startsWith("deepseek")) return "deepseek";
  if (value.startsWith("unifuncs")) return "unifuncs";
  return value;
}

function safeName(value) {
  return String(value || "unknown").replace(/[^A-Za-z0-9_.-]/g, "_").slice(0, 80);
}

function dateStamp(date = new Date()) {
  const value = date instanceof Date ? date : new Date(date);
  return [
    value.getUTCFullYear(),
    String(value.getUTCMonth() + 1).padStart(2, "0"),
    String(value.getUTCDate()).padStart(2, "0")
  ].join("");
}

function envFlag(value, fallback) {
  if (value === undefined || value === null || value === "") return fallback;
  return !/^(0|false|no|off)$/i.test(String(value).trim());
}

function envEnum(value, allowed, fallback) {
  const normalized = String(value || "").trim().toLowerCase();
  return allowed.includes(normalized) ? normalized : fallback;
}

function nullableNumber(value) {
  if (value === undefined || value === null || String(value).trim() === "") return null;
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : null;
}

function nullableInteger(value) {
  const number = nullableNumber(value);
  return number === null ? null : Math.floor(number);
}

function envNumber(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : fallback;
}

function envInteger(value, fallback) {
  return Math.floor(envNumber(value, fallback));
}

function positiveNumber(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : fallback;
}

function finiteNonNegativeOrNull(value) {
  if (value === undefined || value === null || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : null;
}

function positiveInteger(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? Math.floor(number) : fallback;
}

function approximateTokensFromChars(chars) {
  return Math.ceil(positiveNumber(chars, 0) / 4);
}

function roundUsd(value) {
  return Math.round(positiveNumber(value, 0) * 1_000_000_000) / 1_000_000_000;
}

function idFromParts(prefix, parts) {
  return `${safeName(prefix)}_${sha256Text(parts.map((part) => String(part ?? "")).join("|")).slice(0, 24)}`;
}

function sha256Text(value) {
  return createHash("sha256").update(String(value)).digest("hex");
}

function redactBudgetMetadata(value) {
  if (Array.isArray(value)) return value.map((item) => redactBudgetMetadata(item));
  if (!value || typeof value !== "object") {
    if (typeof value === "string") return value.length > 160 ? `<string:${value.length}:sha256:${sha256Text(value).slice(0, 16)}>` : value;
    return value;
  }

  return Object.fromEntries(
    Object.entries(value).map(([key, child]) => {
      if (isSensitiveBudgetKey(key)) {
        return [key, "<redacted>"];
      }
      return [key, redactBudgetMetadata(child)];
    })
  );
}

function isSensitiveBudgetKey(key) {
  const text = String(key);
  if (/(^|[_-])(input|output|prompt|completion|max[_-]?output)[_-]?tokens?$/i.test(text)) {
    return false;
  }
  return /(password|passwd|pwd|secret|api[_-]?key|authorization|auth|dsn|connection[_-]?string|login|account|bearer[_-]?token|access[_-]?token|refresh[_-]?token)/i.test(text);
}

function sanitizeError(error) {
  if (!error) return null;
  const message = typeof error === "string" ? error : error.message || String(error);
  return {
    name: typeof error === "object" && error.name ? String(error.name).slice(0, 80) : "Error",
    message: String(message)
      .replace(/(password|passwd|pwd|secret|token|api[_-]?key|authorization|auth|dsn|login|account)\s*[:=]\s*[^,\s;}]+/gi, "$1=<redacted>")
      .slice(0, 500)
  };
}
