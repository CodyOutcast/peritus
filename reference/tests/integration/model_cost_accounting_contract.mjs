import assert from "node:assert/strict";
import { existsSync, readFileSync, rmSync, writeFileSync, appendFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { join, resolve } from "node:path";
import { createBudgetManager } from "../../openclaw/plugins/tiro-tools/budget.mjs";
import { deepSeekCompatibleActualUsage } from "../../services/model_usage.mjs";

const workspaceRoot = resolve(import.meta.dirname, "..", "..");
const localWorkRoot = join(workspaceRoot, "local_work", `budget_guard_smoke_model_cost_${Date.now()}`);
process.on("exit", () => {
  assert.ok(localWorkRoot.startsWith(join(workspaceRoot, "local_work", "budget_guard_smoke_model_cost_")));
  rmSync(localWorkRoot, { recursive: true, force: true });
});
const budget = createBudgetManager({
  localWorkRoot,
  env: { TIRO_BUDGET_ENABLED: "1" },
  now: () => new Date("2026-08-29T02:30:00.000Z")
});

const officialPeakPro = budget.estimate(
  "deepseek",
  "chat",
  "deepseek-v4-pro",
  {
    request_units: 1,
    input_tokens: 1000,
    input_cache_hit_tokens: 400,
    input_cache_miss_tokens: 600,
    output_tokens: 200
  },
  {
    route_provider: "deepseek",
    model_role: "reasoning",
    pricing_period: "peak"
  }
);
assert.equal(officialPeakPro.estimated_usd, 0.0016016);
assert.equal(officialPeakPro.cost_source, "rate_card");
assert.equal(officialPeakPro.route_provider, "deepseek");
assert.match(officialPeakPro.pricing_source, /deepseek_official_rate_card_2026-10-07_peak/);

const deepinfraFlashFallback = budget.estimate(
  "deepseek",
  "chat",
  "deepseek-ai/DeepSeek-V4.1-Flash",
  {
    request_units: 1,
    input_tokens: 1000,
    input_cache_hit_tokens: 400,
    input_cache_miss_tokens: 600,
    output_tokens: 200
  },
  {
    route_provider: "deepinfra",
    model_role: "routine"
  }
);
assert.equal(deepinfraFlashFallback.estimated_usd, 0.00016968);
assert.equal(deepinfraFlashFallback.cost_source, "rate_card");
assert.match(deepinfraFlashFallback.pricing_source, /deepinfra_model_catalog_checked_2026-10-07/);

const flash1017Usage = {
  input_tokens: 1000, input_cache_hit_tokens: 400,
  input_cache_miss_tokens: 600, output_tokens: 200
};
const deepinfraFlash1017 = budget.estimate("deepseek", "chat",
  "deepseek-ai/DeepSeek-V4.1-Flash-1017", flash1017Usage,
  { route_provider: "deepinfra", model_role: "reasoning" });
assert.equal(deepinfraFlash1017.estimated_usd, 0.000118776);
assert.match(deepinfraFlash1017.pricing_source, /deepinfra_model_catalog_checked_2026-10-19/);
const overriddenFlash1017Budget = createBudgetManager({ localWorkRoot, env: {
  TIRO_COST_DEEPINFRA_V4_FLASH_1017_CACHE_HIT_USD_PER_MILLION_TOKENS: "0.006",
  TIRO_COST_DEEPINFRA_V4_FLASH_1017_CACHE_MISS_USD_PER_MILLION_TOKENS: "0.2",
  TIRO_COST_DEEPINFRA_V4_FLASH_1017_OUTPUT_USD_PER_MILLION_TOKENS: "0.6"
} });
assert.equal(overriddenFlash1017Budget.estimate("deepseek", "chat",
  "deepseek-ai/DeepSeek-V4.1-Flash-1017", flash1017Usage,
  { route_provider: "deepinfra" }).estimated_usd, 0.0002424);
assert.equal(budget.estimate("deepseek", "chat", "deepseek-ai/DeepSeek-V4.1-Flash-1017",
  { ...flash1017Usage, provider_reported_cost_usd: 0.000111 },
  { route_provider: "deepinfra" }).estimated_usd, 0.000111);
const deepinfra1017Extracted = deepSeekCompatibleActualUsage({
  id: "flash-1017-usage", usage: {
    prompt_tokens: 1000, prompt_tokens_details: { cached_tokens: 400 },
    completion_tokens: 200, completion_tokens_details: { reasoning_tokens: 150 },
    total_tokens: 1200, estimated_cost: 0.000111
  }
});
assert.equal(deepinfra1017Extracted.usage.input_cache_hit_tokens, 400);
assert.equal(deepinfra1017Extracted.usage.reasoning_tokens, 150);
assert.equal(deepinfra1017Extracted.usage.provider_reported_cost_usd, 0.000111);

const deepinfraFlash0731 = budget.estimate(
  "deepseek",
  "chat",
  "deepseek-ai/DeepSeek-V4-Flash-0731",
  {
    request_units: 1,
    input_tokens: 1000,
    input_cache_hit_tokens: 400,
    input_cache_miss_tokens: 600,
    output_tokens: 200
  },
  {
    route_provider: "deepinfra",
    model_role: "routine"
  }
);
assert.equal(deepinfraFlash0731.estimated_usd, 0.000078);
assert.match(deepinfraFlash0731.pricing_source, /deepinfra_model_catalog_checked_2026-10-07/);

await budget.guard(
  {
    provider: "deepseek",
    service: "chat",
    operation: "deepseek-ai/DeepSeek-V4-Pro-0813",
    usage: { input_chars: 400_000, max_output_tokens: 100_000 },
    metadata: {
      route_provider: "deepinfra",
      provider: "deepinfra",
      model_role: "reasoning",
      pricing_period: "peak"
    }
  },
  async () => ({
    id: "deepinfra-cost-contract",
    usage: {
      prompt_tokens: 1200,
      completion_tokens: 300,
      total_tokens: 1500,
      estimated_cost: 0.004321987654
    }
  }),
  { actualUsage: deepSeekCompatibleActualUsage }
);

const ledgerPath = budget.status({ provider: "deepseek" }).paths.today_ledger_path;
assert.equal(existsSync(ledgerPath), true);
const rows = readFileSync(ledgerPath, "utf8").trim().split(/\r?\n/).map((line) => JSON.parse(line));
assert.equal(rows.length, 1);
const [deepinfraRow] = rows;
assert.equal(deepinfraRow.estimated_usd, 0.004321988);
assert.equal(deepinfraRow.provider_reported_cost_usd, 0.004321988);
assert.equal(deepinfraRow.cost_source, "provider_reported");
assert.equal(deepinfraRow.pricing_source, "deepinfra_response_usage.estimated_cost");
assert.equal(deepinfraRow.route_provider, "deepinfra");
assert.equal(deepinfraRow.usage.input_tokens, 1200);
assert.equal(deepinfraRow.usage.output_tokens, 300);
assert.equal(deepinfraRow.estimate_components[0].kind, "provider_reported_cost");

const summary = budget.status({ provider: "deepseek" }).usage.daily;
assert.equal(summary.estimated_usd, 0.004321988);
assert.equal(summary.provider_reported_usd, 0.004321988);
assert.equal(summary.provider_reported_events, 1);
assert.equal(summary.rate_card_estimated_usd, 0);

const extracted = deepSeekCompatibleActualUsage({
  id: "official-usage-contract",
  usage: {
    prompt_tokens: 900,
    prompt_cache_hit_tokens: 500,
    prompt_cache_miss_tokens: 400,
    completion_tokens: 100,
    completion_tokens_details: { reasoning_tokens: 60 },
    total_tokens: 1000
  }
});
assert.deepEqual(extracted, {
  provider_request_id: "official-usage-contract",
  usage: {
    request_units: 1,
    input_tokens: 900,
    input_cache_hit_tokens: 500,
    input_cache_miss_tokens: 400,
    output_tokens: 100,
    reasoning_tokens: 60,
    total_tokens: 1000
  }
});

await assert.rejects(budget.guard({
  provider: "deepseek", service: "chat", operation: "deepseek-ai/DeepSeek-V4.1-Flash",
  usage: { input_chars: 55000, max_output_tokens: 131072 }, metadata: { route_provider: "deepinfra" }
}, async () => { throw new Error("Interrupted request"); }), /Interrupted/);
const interrupted = readFileSync(join(localWorkRoot, "budget", "provider_usage", "20260829.jsonl"), "utf8").trim().split("\n").map(JSON.parse).at(-1);
assert.equal(interrupted.cost_source, "unknown");
assert.equal(interrupted.estimated_usd, null);
assert.ok(interrupted.reserved_estimated_usd > 0);
const updatedSummary = budget.status({ provider: "deepseek" }).usage.daily;
assert.equal(updatedSummary.estimated_usd, summary.estimated_usd);
assert.equal(updatedSummary.unknown_cost_events, 1);
assert.equal(updatedSummary.unknown_cost_reserved_usd, interrupted.reserved_estimated_usd);
const crossing = { provider: "deepseek", service: "chat", route_provider: "deepinfra",
  metadata: { purpose: "repair_validation", operation_id: "midnight-operation" }, usage: {} };
writeFileSync(join(localWorkRoot, "budget", "provider_usage", "20260828.jsonl"), JSON.stringify({
  ...crossing, created_at: "2026-08-28T23:59:55Z", duration_ms: 15000,
  status: "error", cost_source: "unknown", estimated_usd: null
}) + "\n");
appendFileSync(join(localWorkRoot, "budget", "provider_usage", "20260829.jsonl"), JSON.stringify({
  ...crossing, route_provider: "deepseek", created_at: "2026-08-29T00:00:11Z", duration_ms: 1000,
  status: "ok", cost_source: "rate_card", estimated_usd: .1
}) + "\n");
const routingReport = spawnSync(process.execPath, ["scripts/report_model_routing_share.mjs", "--days=2"], {
  cwd: workspaceRoot, env: { ...process.env, TIRO_LOCAL_WORK_ROOT: localWorkRoot }, encoding: "utf8", timeout: 10000
});
assert.equal(routingReport.status, 0, routingReport.stderr);
const operationReport = JSON.parse(routingReport.stdout).model_operations;
assert.equal(operationReport.http_completed, 1, "fallback crossing midnight must remain completed");
assert.equal(operationReport.completed_mean_duration_ms, 17000);
assert.equal(operationReport.completed_mean_known_cost_usd, .1);
assert.equal(operationReport.unknown_cost_attempts, 1);
console.log(JSON.stringify({
  ok: true,
  official_peak_pro_usd: officialPeakPro.estimated_usd,
  deepinfra_flash_fallback_usd: deepinfraFlashFallback.estimated_usd,
  deepinfra_provider_reported_usd: deepinfraRow.provider_reported_cost_usd,
  actual_usage_repriced: true
}, null, 2));
