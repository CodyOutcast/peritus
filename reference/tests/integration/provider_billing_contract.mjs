import assert from "node:assert/strict";
import {
  fetchDeepInfraBillingUsage,
  fetchDeepInfraRequestCosts,
  normalizeDeepInfraBillingPeriod,
  summarizeDeepInfraBillingUsage,
  summarizeDeepInfraRequestCosts
} from "../../services/provider_billing.mjs";

let requestedUrl = null;
let authorizationPresent = false;
const payload = await fetchDeepInfraBillingUsage({
  apiKey: "contract-key",
  from: "2026.08",
  fetchImpl: async (url, options) => {
    requestedUrl = url;
    authorizationPresent = options.headers.Authorization === "Bearer contract-key";
    return new Response(JSON.stringify({
      initial_month: "2026.06",
      months: [
        {
          period: "2026.08",
          interval: { fr: 1785542400, to: 1788220800 },
          total_cost: 1234.56789012,
          invoice_id: "NOT_FINAL",
          items: [
            {
              model: {
                provider: "deepseek-ai",
                model_name: "DeepSeek-V4-Pro-0813",
                task: "text-generation",
                plan_id: "default"
              },
              units: 1000,
              rate: 0.00013,
              cost: 1.3,
              pricing_type: "tokens",
              interval: { fr: 1785542400, to: 1788220800 },
              discount: null
            }
          ]
        }
      ]
    }), { status: 200, headers: { "Content-Type": "application/json" } });
  }
});

assert.equal(requestedUrl.href, "https://api.deepinfra.com/payment/usage?from=2026.08");
assert.equal(authorizationPresent, true);
const summary = summarizeDeepInfraBillingUsage(payload, { period: "2026.08" });
assert.equal(summary.total_cost_usd, 12.345678901);
assert.equal(summary.source_unit, "cents");
assert.equal(summary.months[0].total_cost_cents, 1234.56789012);
assert.equal(summary.months[0].finalized, false);
assert.equal(summary.months[0].items[0].cost_usd, 0.013);
assert.equal(summary.months[0].items[0].cost_cents, 1.3);
assert.equal(summary.months[0].items[0].rate_usd, 0.0000013);
assert.equal(summary.months[0].items[0].model, "DeepSeek-V4-Pro-0813");
assert.equal(normalizeDeepInfraBillingPeriod("current-1"), "current-1");
assert.throws(() => normalizeDeepInfraBillingPeriod("2026.13"), /Invalid DeepInfra billing period/);

let requestCostBody = null;
const requestCostPayload = await fetchDeepInfraRequestCosts({
  apiKey: "contract-key",
  requestIds: ["req-1", "req-2", "req-1"],
  fetchImpl: async (url, options) => {
    assert.equal(url.href, "https://api.deepinfra.com/v1/request-costs");
    assert.equal(options.method, "POST");
    assert.equal(options.headers.Authorization, "Bearer contract-key");
    requestCostBody = JSON.parse(options.body);
    return new Response(JSON.stringify({
      requests: [
        { requestId: "req-1", costNanoUsd: 2460 },
        { requestId: "req-2", costNanoUsd: 1_234_567_890 }
      ]
    }), { status: 200, headers: { "Content-Type": "application/json" } });
  }
});
assert.deepEqual(requestCostBody, { requestIds: ["req-1", "req-2"] });
const requestCosts = summarizeDeepInfraRequestCosts(requestCostPayload);
assert.equal(requestCosts.source_unit, "nano_usd");
assert.equal(requestCosts.requests[0].cost_usd, 0.00000246);
assert.equal(requestCosts.total_cost_usd, 1.23457035);
await assert.rejects(
  fetchDeepInfraRequestCosts({ apiKey: "contract-key", requestIds: [] }),
  /At least one DeepInfra request ID/
);

console.log(JSON.stringify({
  ok: true,
  endpoint: requestedUrl.origin + requestedUrl.pathname,
  account_total_usd: summary.total_cost_usd,
  exact_request_total_usd: requestCosts.total_cost_usd,
  secret_persisted: false
}, null, 2));
