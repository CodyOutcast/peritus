import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import {
  fetchDeepInfraBillingUsage,
  fetchDeepInfraRequestCosts,
  normalizeDeepInfraBillingPeriod,
  summarizeDeepInfraBillingUsage,
  summarizeDeepInfraRequestCosts
} from "../services/provider_billing.mjs";

const workspaceRoot = resolve(process.env.TIRO_WORKSPACE_ROOT || join(import.meta.dirname, ".."));
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
const args = parseArgs(process.argv.slice(2));
const period = normalizePeriodForReport(args.period || currentPeriod());
const providerPayload = await fetchDeepInfraBillingUsage({
  apiKey: process.env.DEEPINFRA_API_KEY,
  from: period.replace("-", "."),
  baseUrl: process.env.DEEPINFRA_BILLING_BASE_URL || "https://api.deepinfra.com"
});
const account = summarizeDeepInfraBillingUsage(providerPayload, { period: period.replace("-", ".") });
const ledgerRows = readTiroDeepInfraLedger(localWorkRoot, period);
const ledger = summarizeTiroDeepInfraLedger(ledgerRows);
const exactRequestCosts = args.exactRequests
  ? await tryReconcileDeepInfraRequestCosts({
      apiKey: process.env.DEEPINFRA_API_KEY,
      baseUrl: process.env.DEEPINFRA_BILLING_BASE_URL || "https://api.deepinfra.com",
      rows: ledgerRows,
      batchSize: args.batchSize,
      maxRequestIds: args.maxRequestIds
    })
  : null;
const report = {
  ok: true,
  generated_at: new Date().toISOString(),
  provider: "deepinfra",
  period,
  account,
  tiro_ledger: ledger,
  exact_request_costs: exactRequestCosts,
  difference_usd: roundUsd(account.total_cost_usd - ledger.total_cost_usd),
  comparison_scope: "DeepInfra billing is account-level; the difference can include OpenClaw or other calls that do not write Tiro provider_usage rows.",
  cost_policy: args.exactRequests
    ? "Per-request Tiro rows prefer response usage.estimated_cost and are cross-checked by request ID against DeepInfra costNanoUsd; the account comparison uses billing cents converted to USD."
    : "Per-request Tiro rows prefer response usage.estimated_cost; the account comparison uses DeepInfra billing cents converted to USD. Pass --exact-requests for request-ID costNanoUsd reconciliation."
};

if (!args.noWrite) {
  const reportPath = join(localWorkRoot, "budget", "provider_billing", `deepinfra-${period}.json`);
  mkdirSync(dirname(reportPath), { recursive: true });
  writeFileSync(reportPath, `${JSON.stringify(report, null, 2)}\n`, "utf8");
  report.report_path = reportPath;
}

console.log(JSON.stringify(report, null, 2));

function readTiroDeepInfraLedger(root, month) {
  const ledgerRoot = join(root, "budget", "provider_usage");
  const prefix = month.replace("-", "");
  const rows = [];
  if (existsSync(ledgerRoot)) {
    for (const file of readdirSync(ledgerRoot, { withFileTypes: true })) {
      if (!file.isFile() || !file.name.startsWith(prefix) || !/^\d{8}\.jsonl$/.test(file.name)) continue;
      for (const line of readFileSync(join(ledgerRoot, file.name), "utf8").split(/\r?\n/).filter(Boolean)) {
        try {
          const row = JSON.parse(line);
          const routeProvider = String(row.route_provider || row.metadata?.route_provider || row.metadata?.provider || "").toLowerCase();
          if (row.provider === "deepseek" && routeProvider === "deepinfra" && row.status === "ok") rows.push(row);
        } catch {
          // One malformed historical row must not prevent account reconciliation.
        }
      }
    }
  }
  return rows;
}

function summarizeTiroDeepInfraLedger(rows) {
  const providerReportedRows = rows.filter((row) => row.cost_source === "provider_reported");
  return {
    successful_events: rows.length,
    provider_reported_events: providerReportedRows.length,
    rate_card_estimated_events: rows.length - providerReportedRows.length,
    total_cost_usd: roundUsd(rows.reduce((sum, row) => sum + nonNegative(row.estimated_usd), 0)),
    provider_reported_cost_usd: roundUsd(
      providerReportedRows.reduce((sum, row) => sum + nonNegative(row.provider_reported_cost_usd ?? row.estimated_usd), 0)
    ),
    request_id_events: rows.filter((row) => String(row.provider_request_id || "").trim()).length
  };
}

async function reconcileDeepInfraRequestCosts({ apiKey, baseUrl, rows, batchSize, maxRequestIds }) {
  const availableRequestIds = [...new Set(rows
    .map((row) => String(row.provider_request_id || "").trim())
    .filter(Boolean))];
  const requestIds = maxRequestIds === null
    ? availableRequestIds
    : availableRequestIds.slice(-maxRequestIds);
  const requests = [];
  for (let offset = 0; offset < requestIds.length; offset += batchSize) {
    const payload = await fetchDeepInfraRequestCosts({
      apiKey,
      baseUrl,
      requestIds: requestIds.slice(offset, offset + batchSize)
    });
    requests.push(...summarizeDeepInfraRequestCosts(payload).requests);
  }
  const exactById = new Map(requests.map((request) => [request.request_id, request.cost_usd]));
  const coveredRows = rows.filter((row) => exactById.has(String(row.provider_request_id || "").trim()));
  const providerReportedCoveredUsd = roundUsd(coveredRows.reduce(
    (sum, row) => sum + nonNegative(row.provider_reported_cost_usd ?? row.estimated_usd),
    0
  ));
  const exactTotalUsd = roundUsd(coveredRows.reduce(
    (sum, row) => sum + nonNegative(exactById.get(String(row.provider_request_id || "").trim())),
    0
  ));
  return {
    source: "deepinfra_v1_request_costs.costNanoUsd",
    available_unique_ids: availableRequestIds.length,
    requested_unique_ids: requestIds.length,
    matched_unique_ids: exactById.size,
    unmatched_unique_ids: Math.max(0, requestIds.length - exactById.size),
    covered_ledger_events: coveredRows.length,
    exact_total_usd: exactTotalUsd,
    provider_reported_covered_usd: providerReportedCoveredUsd,
    difference_usd: roundUsd(exactTotalUsd - providerReportedCoveredUsd),
    batch_size: batchSize,
    max_request_ids: maxRequestIds,
    coverage_limited: requestIds.length < availableRequestIds.length
  };
}

async function tryReconcileDeepInfraRequestCosts(options) {
  try {
    return {
      available: true,
      ...await reconcileDeepInfraRequestCosts(options)
    };
  } catch (error) {
    return {
      available: false,
      source: "deepinfra_v1_request_costs.costNanoUsd",
      reason: safeDiagnostic(error),
      fallback: "Tiro response usage.estimated_cost and account billing remain available."
    };
  }
}

function parseArgs(values) {
  const parsed = {
    period: null,
    noWrite: false,
    exactRequests: false,
    batchSize: 100,
    maxRequestIds: null
  };
  for (const value of values) {
    if (value === "--no-write") parsed.noWrite = true;
    else if (value === "--exact-requests") parsed.exactRequests = true;
    else if (value.startsWith("--period=")) parsed.period = value.slice("--period=".length);
    else if (value.startsWith("--request-cost-batch-size=")) {
      const batchSize = Number(value.slice("--request-cost-batch-size=".length));
      if (!Number.isInteger(batchSize) || batchSize < 1 || batchSize > 1000) {
        throw new Error(`Invalid request-cost batch size: ${value}`);
      }
      parsed.batchSize = batchSize;
    } else if (value.startsWith("--max-request-ids=")) {
      const maxRequestIds = Number(value.slice("--max-request-ids=".length));
      if (!Number.isInteger(maxRequestIds) || maxRequestIds < 1) {
        throw new Error(`Invalid maximum request ID count: ${value}`);
      }
      parsed.maxRequestIds = maxRequestIds;
    }
  }
  return parsed;
}

function normalizePeriodForReport(value) {
  const text = String(value || "").trim().replace(".", "-");
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(text)) throw new Error(`Invalid reconciliation month: ${value}`);
  return text;
}

function currentPeriod(now = new Date()) {
  return `${now.getUTCFullYear()}-${String(now.getUTCMonth() + 1).padStart(2, "0")}`;
}

function nonNegative(value) {
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : 0;
}

function roundUsd(value) {
  const number = Number(value);
  return Math.round((Number.isFinite(number) ? number : 0) * 1_000_000_000) / 1_000_000_000;
}

function safeDiagnostic(error) {
  return String(error?.message || error || "Unknown request-cost reconciliation error")
    .replace(/(authorization|api[_-]?key|token)\s*[:=]\s*[^,\s;}]+/gi, "$1=<redacted>")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 500);
}

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const match = line.trim().match(/^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/);
    if (!match || process.env[match[1]] !== undefined) continue;
    let value = match[2].trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) value = value.slice(1, -1);
    process.env[match[1]] = value;
  }
}
