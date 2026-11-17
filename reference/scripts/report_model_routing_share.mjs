import { existsSync, readFileSync, readdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import {
  modelRoutingPolicy,
  modelRoutingTierForPurpose,
  publicModelRoutingPolicy
} from "../services/model_routing_policy.mjs";

const workspaceRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const env = { ...readDotEnv(join(workspaceRoot, ".env")), ...process.env };
const policy = modelRoutingPolicy(env);
const days = positiveInteger(argumentValue("days"), 7);
const usageRoot = resolve(env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"), "budget", "provider_usage");
const files = existsSync(usageRoot)
  ? readdirSync(usageRoot).filter((name) => /^\d{8}\.jsonl$/.test(name)).sort().reverse().slice(0, days)
  : [];
const totals = { routine: { calls: 0, tokens: 0 }, important: { calls: 0, tokens: 0 } };
const purposes = new Map();
const providers = new Map();
const operations = new Map();

for (const name of files) {
  for (const line of readFileSync(join(usageRoot, name), "utf8").split(/\r?\n/)) {
    if (!line.trim()) continue;
    let row;
    try { row = JSON.parse(line); } catch { continue; }
    if (row.provider !== "deepseek" || row.service !== "chat") continue;
    const purpose = String(row.metadata?.purpose || "unknown");
    const tier = ["routine", "important"].includes(row.metadata?.routing_tier)
      ? row.metadata.routing_tier
      : modelRoutingTierForPurpose(purpose, policy, row.metadata?.model_role);
    const tokens = nonNegativeNumber(
      row.usage?.total_tokens,
      nonNegativeNumber(row.usage?.input_tokens, 0) + nonNegativeNumber(row.usage?.output_tokens, 0)
    );
    totals[tier].calls += 1;
    totals[tier].tokens += tokens;
    const provider = row.route_provider || row.metadata?.route_provider || row.metadata?.provider || "unknown";
    const providerSummary = providers.get(provider) || { provider, calls: 0, errors: 0, tokens: 0, known_cost_usd: 0, unknown_cost_calls: 0 };
    const unknownCost = row.cost_source === "unknown" || (row.status === "error" && row.provider_reported_cost_usd == null);
    providerSummary.calls += 1;
    providerSummary.errors += row.status === "error" ? 1 : 0;
    providerSummary.tokens += tokens;
    providerSummary.known_cost_usd += unknownCost ? 0 : nonNegativeNumber(row.estimated_usd, 0);
    providerSummary.unknown_cost_calls += unknownCost ? 1 : 0;
    providers.set(provider, providerSummary);
    // Only new rows with explicit IDs can be combined into logical operations.
    if (row.metadata?.operation_id) {
      const operation = operations.get(row.metadata.operation_id) || { purpose, attempts: 0, cost: 0, unknown: 0, started: Infinity, ended: 0, completed: false };
      operation.attempts += 1;
      operation.cost += unknownCost ? 0 : nonNegativeNumber(row.estimated_usd, 0);
      operation.unknown += unknownCost ? 1 : 0;
      operation.started = Math.min(operation.started, Date.parse(row.created_at));
      const ended = Date.parse(row.created_at) + nonNegativeNumber(row.duration_ms, 0);
      if (ended >= operation.ended) { operation.ended = ended; operation.completed = row.status === "ok"; }
      operations.set(row.metadata.operation_id, operation);
    }
    const key = `${tier}:${purpose}`;
    const summary = purposes.get(key) || { tier, purpose, calls: 0, tokens: 0 };
    summary.calls += 1;
    summary.tokens += tokens;
    purposes.set(key, summary);
  }
}

const calls = totals.routine.calls + totals.important.calls;
const tokens = totals.routine.tokens + totals.important.tokens;
const routineCallShare = share(totals.routine.calls, calls);
const routineTokenShare = share(totals.routine.tokens, tokens);
const target = policy.target_routine_share;
console.log(JSON.stringify({
  ok: true,
  files,
  policy: publicModelRoutingPolicy(policy),
  totals,
  routine_share: {
    calls: routineCallShare,
    tokens: routineTokenShare,
    calls_in_target: inTarget(routineCallShare, target),
    tokens_in_target: inTarget(routineTokenShare, target)
  },
  providers: [...providers.values()].map((provider) => ({ ...provider,
    known_cost_usd: Number(provider.known_cost_usd.toFixed(9)),
    call_share: share(provider.calls, calls), token_share: share(provider.tokens, tokens)
  })),
  model_operations: { tracked: operations.size, http_completed: [...operations.values()].filter(o => o.completed).length,
    known_cost_usd: Number([...operations.values()].reduce((sum, o) => sum + o.cost, 0).toFixed(9)),
    unknown_cost_attempts: [...operations.values()].reduce((sum, o) => sum + o.unknown, 0),
    completed_mean_duration_ms: mean([...operations.values()].filter(o => o.completed).map(o => o.ended - o.started)),
    completed_mean_known_cost_usd: mean([...operations.values()].filter(o => o.completed).map(o => o.cost)),
    note: "Costs and durations include fallback attempts. HTTP completion is separate from downstream strategy validation."
  },
  purposes: [...purposes.values()].sort((left, right) => right.tokens - left.tokens)
}, null, 2));

function readDotEnv(path) {
  if (!existsSync(path)) return {};
  const values = {};
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const match = /^([^#=]+)=(.*)$/.exec(line);
    if (match) values[match[1].trim()] = match[2].trim();
  }
  return values;
}

function argumentValue(name) {
  const prefix = `--${name}=`;
  return process.argv.slice(2).find((item) => item.startsWith(prefix))?.slice(prefix.length);
}

function positiveInteger(value, fallback) {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : fallback;
}

function nonNegativeNumber(value, fallback) {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : fallback;
}

function share(value, total) {
  return total > 0 ? Number((value / total).toFixed(4)) : null;
}

function mean(values) {
  return values.length ? Number((values.reduce((sum, value) => sum + value, 0) / values.length).toFixed(9)) : null;
}

function inTarget(value, target) {
  return value === null ? null : value >= target.minimum && value <= target.maximum;
}
