const DEFAULT_DEEPINFRA_BILLING_BASE_URL = "https://api.deepinfra.com";

export async function fetchDeepInfraBillingUsage({
  apiKey,
  from,
  to = null,
  baseUrl = DEFAULT_DEEPINFRA_BILLING_BASE_URL,
  fetchImpl = fetch
} = {}) {
  if (!String(apiKey || "").trim()) throw new Error("DEEPINFRA_API_KEY is required for billing reconciliation.");
  const fromPeriod = normalizeDeepInfraBillingPeriod(from);
  const toPeriod = to ? normalizeDeepInfraBillingPeriod(to) : null;
  const url = new URL("/payment/usage", `${String(baseUrl).replace(/\/+$/, "")}/`);
  url.searchParams.set("from", fromPeriod);
  if (toPeriod) url.searchParams.set("to", toPeriod);
  const response = await fetchImpl(url, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${apiKey}`,
      Accept: "application/json"
    }
  });
  const text = await response.text();
  if (!response.ok) {
    throw new Error(`DeepInfra billing usage returned HTTP ${response.status}: ${safeProviderPreview(text)}`);
  }
  let payload;
  try {
    payload = JSON.parse(text);
  } catch (error) {
    throw new Error(`DeepInfra billing usage returned invalid JSON: ${error.message}`);
  }
  return payload;
}

export async function fetchDeepInfraRequestCosts({
  apiKey,
  requestIds,
  baseUrl = DEFAULT_DEEPINFRA_BILLING_BASE_URL,
  fetchImpl = fetch
} = {}) {
  if (!String(apiKey || "").trim()) throw new Error("DEEPINFRA_API_KEY is required for request-cost reconciliation.");
  const normalizedRequestIds = [...new Set((Array.isArray(requestIds) ? requestIds : [])
    .map((value) => String(value || "").trim())
    .filter(Boolean))];
  if (!normalizedRequestIds.length) throw new Error("At least one DeepInfra request ID is required.");
  const url = new URL("/v1/request-costs", `${String(baseUrl).replace(/\/+$/, "")}/`);
  const response = await fetchImpl(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${apiKey}`,
      Accept: "application/json",
      "Content-Type": "application/json"
    },
    body: JSON.stringify({ requestIds: normalizedRequestIds })
  });
  const text = await response.text();
  if (!response.ok) {
    throw new Error(`DeepInfra request costs returned HTTP ${response.status}: ${safeProviderPreview(text)}`);
  }
  let payload;
  try {
    payload = JSON.parse(text);
  } catch (error) {
    throw new Error(`DeepInfra request costs returned invalid JSON: ${error.message}`);
  }
  return payload;
}

export function summarizeDeepInfraRequestCosts(payload) {
  const requests = (Array.isArray(payload?.requests) ? payload.requests : [])
    .map((request) => {
      const requestId = String(request?.requestId || "").trim();
      const costNanoUsd = finiteNumber(request?.costNanoUsd);
      if (!requestId || costNanoUsd === null || costNanoUsd < 0) return null;
      return {
        request_id: requestId,
        cost_nano_usd: costNanoUsd,
        cost_usd: nanoUsdToUsd(costNanoUsd)
      };
    })
    .filter(Boolean);
  return {
    provider: "deepinfra",
    currency: "USD",
    source_unit: "nano_usd",
    requests,
    total_cost_usd: roundUsd(requests.reduce((sum, request) => sum + request.cost_usd, 0))
  };
}

export function summarizeDeepInfraBillingUsage(payload, { period = null } = {}) {
  const normalizedPeriod = period ? normalizeDeepInfraBillingPeriod(period) : null;
  const months = (Array.isArray(payload?.months) ? payload.months : [])
    .filter((month) => !normalizedPeriod || month?.period === normalizedPeriod)
    .map((month) => ({
      period: String(month?.period || ""),
      total_cost_cents: finiteNumber(month?.total_cost),
      total_cost_usd: centsToUsd(month?.total_cost),
      invoice_id: month?.invoice_id ? String(month.invoice_id).slice(0, 120) : null,
      finalized: Boolean(month?.invoice_id && month.invoice_id !== "NOT_FINAL"),
      interval: normalizedInterval(month?.interval),
      items: (Array.isArray(month?.items) ? month.items : []).map((item) => ({
        provider: item?.model?.provider ? String(item.model.provider).slice(0, 120) : null,
        model: item?.model?.model_name ? String(item.model.model_name).slice(0, 200) : null,
        task: item?.model?.task ? String(item.model.task).slice(0, 120) : null,
        plan_id: item?.model?.plan_id ? String(item.model.plan_id).slice(0, 120) : null,
        pricing_type: item?.pricing_type ? String(item.pricing_type).slice(0, 80) : null,
        units: finiteNumber(item?.units),
        rate_cents: finiteNumber(item?.rate),
        rate_usd: centsToUsd(item?.rate),
        cost_cents: finiteNumber(item?.cost),
        cost_usd: centsToUsd(item?.cost),
        interval: normalizedInterval(item?.interval),
        discount: item?.discount
          ? {
            name: String(item.discount.name || "").slice(0, 120),
            description: String(item.discount.description || "").slice(0, 300)
          }
          : null
      }))
    }));
  return {
    provider: "deepinfra",
    currency: "USD",
    source_unit: "cents",
    initial_month: payload?.initial_month ? String(payload.initial_month).slice(0, 20) : null,
    months,
    total_cost_usd: roundUsd(months.reduce((sum, month) => sum + month.total_cost_usd, 0))
  };
}

export function normalizeDeepInfraBillingPeriod(value, now = new Date()) {
  const text = String(value || "current").trim();
  if (/^current(?:-\d+)?$/.test(text)) return text;
  if (/^\d{4}\.\d{2}$/.test(text)) {
    const month = Number(text.slice(5));
    if (month >= 1 && month <= 12) return text;
  }
  if (text === "current") {
    return `${now.getUTCFullYear()}.${String(now.getUTCMonth() + 1).padStart(2, "0")}`;
  }
  throw new Error(`Invalid DeepInfra billing period: ${value}`);
}

function normalizedInterval(value) {
  if (!value || typeof value !== "object") return null;
  return {
    from_unix: finiteNumber(value.fr),
    to_unix: finiteNumber(value.to)
  };
}

function finiteNumber(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function centsToUsd(value) {
  const cents = finiteNumber(value);
  return cents === null ? null : roundUsd(cents / 100);
}

function nanoUsdToUsd(value) {
  const nanoUsd = finiteNumber(value);
  return nanoUsd === null ? null : roundUsd(nanoUsd / 1_000_000_000);
}

function roundUsd(value) {
  const number = Number(value);
  return Math.round((Number.isFinite(number) ? number : 0) * 1_000_000_000) / 1_000_000_000;
}

function safeProviderPreview(value) {
  return String(value || "")
    .replace(/(authorization|api[_-]?key|token)\s*[:=]\s*[^,\s;}]+/gi, "$1=<redacted>")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 500);
}
