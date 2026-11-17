import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { BudgetExceededError, createBudgetManager } from "../../openclaw/plugins/tiro-tools/budget.mjs";
import { cleanupSmokeResidue } from "./smoke_cleanup_helper.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
process.on("exit", () => cleanupSmokeResidue(workspaceRoot));
const localWorkRoot = join(workspaceRoot, "local_work", `budget_guard_smoke_${Date.now()}`);

const budget = createBudgetManager({
  localWorkRoot,
  env: {
    TIRO_BUDGET_ENABLED: "1",
    TIRO_BUDGET_CLOUDFLARE_DAILY_USD: "1",
    TIRO_BUDGET_CLOUDFLARE_MONTHLY_USD: "1",
    TIRO_BUDGET_CLOUDFLARE_DAILY_REQUESTS: "1",
    TIRO_BUDGET_CLOUDFLARE_MONTHLY_REQUESTS: "10",
    TIRO_CLOUDFLARE_WORKERS_PLAN: "paid",
    TIRO_CLOUDFLARE_WORKERS_AI_INCLUDED_NEURONS_PER_DAY: "0",
    TIRO_COST_CLOUDFLARE_WORKERS_AI_EMBED_USD_PER_REQUEST: "0.0001",
    TIRO_COST_CLOUDFLARE_WORKERS_AI_EMBED_USD_PER_1K_CHARS: "0"
  }
});

let executed = 0;
const first = await budget.guard(
  {
    provider: "cloudflare",
    service: "workers_ai",
    operation: "embedding",
    usage: {
      request_units: 1,
      text_chars: 100
    },
    metadata: {
      source: "budget_guard_smoke"
    }
  },
  async () => {
    executed += 1;
    return { ok: true };
  }
);

if (!first?.ok || executed !== 1) {
  throw new Error("Expected first budget-guarded call to execute.");
}

let blocked = false;
try {
  await budget.guard(
    {
      provider: "cloudflare",
      service: "workers_ai",
      operation: "embedding",
      usage: {
        request_units: 1,
        text_chars: 100
      },
      metadata: {
        source: "budget_guard_smoke"
      }
    },
    async () => {
      executed += 1;
      return { ok: true };
    }
  );
} catch (error) {
  blocked = error instanceof BudgetExceededError;
}

if (!blocked) {
  throw new Error("Expected second Cloudflare call to be blocked by the daily request cap.");
}
if (executed !== 1) {
  throw new Error("Budget cap should block before the provider function executes.");
}

const status = budget.status({ provider: "cloudflare" });
if (status.usage.daily.request_units !== 1 || status.usage.daily.estimated_usd <= 0) {
  throw new Error(`Unexpected budget usage summary: ${JSON.stringify(status.usage.daily)}`);
}
if (!existsSync(status.paths.today_ledger_path)) {
  throw new Error(`Expected budget ledger to exist: ${status.paths.today_ledger_path}`);
}

const vectorizeRoot = join(workspaceRoot, "local_work", `budget_guard_smoke_vectorize_${Date.now()}`);
const vectorizeBudget = createBudgetManager({
  localWorkRoot: vectorizeRoot,
  env: {
    TIRO_BUDGET_ENABLED: "1",
    TIRO_BUDGET_CLOUDFLARE_DAILY_USD: "0.001",
    TIRO_BUDGET_CLOUDFLARE_MONTHLY_USD: "0.001",
    TIRO_CLOUDFLARE_WORKERS_PLAN: "paid"
  },
  now: () => new Date("2026-07-30T01:00:00.000Z")
});
const queryUsage = {
  request_units: 1,
  dimensions: 1024,
  index_vector_count: 5435,
  index_stored_dimensions: 5_565_440
};
const perQueryEstimate = vectorizeBudget.estimate("cloudflare", "vectorize", "query", queryUsage);
if (perQueryEstimate.estimated_usd !== 0.00001024) {
  throw new Error(`A query must price only its query vector, not the entire index: ${JSON.stringify(perQueryEstimate)}`);
}
for (let index = 0; index < 180; index += 1) {
  vectorizeBudget.recordUsage({
    provider: "cloudflare",
    service: "vectorize",
    operation: "query",
    status: "ok",
    ...(index === 0
      ? {
        estimated_usd: 0.05566464,
        estimate_components: [
          { kind: "query_vector_dimensions", units: 1024, usd: 0 },
          { kind: "index_stored_dimensions", units: 5_565_440, usd: 0 },
          { kind: "queried_dimensions", units: 5_566_464, usd: 0.05566464 }
        ]
      }
      : {}),
    usage: queryUsage,
    metadata: { index: "smoke-index" }
  });
}
const vectorizeStatus = vectorizeBudget.status({ provider: "cloudflare" });
const vectorizeMonthly = vectorizeStatus.usage.monthly;
if (vectorizeMonthly.cloudflare.workers_plan !== "paid") {
  throw new Error(`Expected explicit Workers Paid billing: ${JSON.stringify(vectorizeMonthly.cloudflare)}`);
}
if (vectorizeMonthly.cloudflare.vectorize_queried_dimensions !== 5_749_760) {
  throw new Error(`Stored dimensions must be counted once per billing period: ${JSON.stringify(vectorizeMonthly.cloudflare)}`);
}
if (vectorizeMonthly.estimated_usd !== 0 || vectorizeMonthly.gross_estimated_usd <= 0.001) {
  throw new Error(`Included Vectorize usage must remain $0 billable despite non-zero gross usage: ${JSON.stringify(vectorizeMonthly)}`);
}
if (!vectorizeBudget.check({
  provider: "cloudflare",
  service: "vectorize",
  operation: "query",
  usage: queryUsage,
  metadata: { index: "smoke-index" }
}).ok) {
  throw new Error("Included Vectorize usage must not trip a gross-cost hard cap.");
}

const billableVectorize = createBudgetManager({
  localWorkRoot: join(workspaceRoot, "local_work", `budget_guard_smoke_vectorize_billable_${Date.now()}`),
  env: {
    TIRO_BUDGET_ENABLED: "1",
    TIRO_BUDGET_CLOUDFLARE_DAILY_USD: "0.001",
    TIRO_BUDGET_CLOUDFLARE_MONTHLY_USD: "0.001",
    TIRO_CLOUDFLARE_WORKERS_PLAN: "paid",
    TIRO_CLOUDFLARE_VECTORIZE_INCLUDED_QUERIED_DIMENSIONS: "0",
    TIRO_CLOUDFLARE_VECTORIZE_INCLUDED_STORED_DIMENSIONS: "0"
  },
  now: () => new Date("2026-07-30T01:00:00.000Z")
});
if (billableVectorize.check({
  provider: "cloudflare",
  service: "vectorize",
  operation: "query",
  usage: {
    request_units: 1,
    dimensions: 1024,
    index_stored_dimensions: 1_024_000
  },
  metadata: { index: "billable-smoke-index" }
}).ok) {
  throw new Error("Vectorize usage above an explicit zero allowance must still be blocked by the USD cap.");
}

const unifuncsStatusBefore = budget.providerStatus("unifuncs");
if (unifuncsStatusBefore.caps.daily_usd_cap !== null || unifuncsStatusBefore.caps.daily_request_cap !== null) {
  throw new Error(`UniFuncs should be tracking-only by default: ${JSON.stringify(unifuncsStatusBefore.caps)}`);
}
await budget.guard(
  {
    provider: "unifuncs",
    service: "deep_research",
    operation: "deep_research",
    usage: { request_units: 1 },
    metadata: { source: "budget_guard_smoke" }
  },
  async () => ({ ok: true })
);

const trackingOnlyRoot = join(workspaceRoot, "local_work", `budget_guard_smoke_force_record_${Date.now()}`);
const trackingOnlyBudget = createBudgetManager({
  localWorkRoot: trackingOnlyRoot,
  env: {
    TIRO_BUDGET_ENABLED: "0",
    TIRO_COST_UNIFUNCS_DEEP_SEARCH_USD_PER_REQUEST: "0.1"
  }
});
await trackingOnlyBudget.guard(
  {
    provider: "unifuncs",
    service: "deep_search",
    operation: "deep_search",
    force_record: true,
    usage: { request_units: 1 },
    metadata: { source: "budget_guard_force_record_smoke" }
  },
  async () => ({ ok: true })
);
const trackingStatus = trackingOnlyBudget.status({ provider: "unifuncs" });
if (!existsSync(trackingStatus.paths.today_ledger_path)) {
  throw new Error(`Expected force-record ledger when budget is disabled: ${trackingStatus.paths.today_ledger_path}`);
}
const trackingRows = readFileSync(trackingStatus.paths.today_ledger_path, "utf8")
  .split(/\r?\n/)
  .filter(Boolean)
  .map((line) => JSON.parse(line));
if (!trackingRows.some((entry) => entry.provider === "unifuncs" && entry.service === "deep_search" && entry.status === "ok")) {
  throw new Error(`Expected forced UniFuncs usage row: ${JSON.stringify(trackingRows)}`);
}

console.log(JSON.stringify({
  ok: true,
  executed,
  blocked,
  daily: status.usage.daily,
  vectorize_monthly: vectorizeMonthly,
  ledger_path: status.paths.today_ledger_path
}, null, 2));
