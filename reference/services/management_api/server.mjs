import { generalIdeaName, strategyNameWithConflictSuffix, assertAssetResultRevisionAvailable, assetResultKey, resolveResultCondition, conditionArtifactPaths, recomputeResultCorrelations } from "../strategy_results.mjs";
import { originalIdeaSummary, strategyDisplaySummary } from "../idea_summary.mjs";
import { createIdeaSourceDownloads } from "./idea_source_downloads.mjs";
import { createHash, randomBytes, timingSafeEqual } from "node:crypto";
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statfsSync, statSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { createConnection } from "node:net";
import { cpus, freemem, totalmem } from "node:os";
import { basename, dirname, extname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import pg from "pg";
import { createBudgetManager } from "../../openclaw/plugins/tiro-tools/budget.mjs";
import {
  deepSeekChatCompletionsUrl,
  deepSeekProviderConfig,
  deepSeekRequestMaxTokens,
  deepSeekThinkingRequestFields
} from "../deepseek_provider.mjs";
import { deepSeekCompatibleActualUsage } from "../model_usage.mjs";
import { readUtf8Tail, writeJsonAtomic } from "../local_state_io.mjs";
import { compactCompileDiagnostics, compileDiagnosticKinds, compileProblemRecovered } from "../mql5_validation/compile_diagnostics.mjs";
import { operatorMetricWindow } from "../performance_metrics.mjs";
import {
  buildPortfolioRebalanceChangeSet
} from "../portfolio_rebalance_change_set.mjs";
import { buildSourceReadinessAttestation } from "../source_readiness_attestation.mjs";
import {
  lockPortfolioRebalanceMembership,
  pendingPortfolioRebalanceReservationsSql
} from "../portfolio_rebalance_ownership.mjs";
import {
  STRATEGY_FAMILIES,
  redactStrategyFamilyClassificationSource,
  requireCanonicalStrategyFamily,
  strategyFamilyClassifierInstructions
} from "../strategy_family_classifier.mjs";
import { materializedAlphaCore } from "../alpha_core_v3.mjs";
import { rejectOperatorStrategyConditions } from "../operator_condition_rejection.mjs";
import { syncPortfolioComponentStatusesForPortfolio } from "../portfolio_component_status_sync.mjs";
import { deletePortfolio, activePortfolioDeletionActions } from "./portfolio_deletion.mjs";
import { researchThroughput, researchThroughputProblem } from "./research_throughput.mjs";
import { researchOperationalHealth, researchOperationalProblems, researchStorageRecoverySql } from "../research_operational_health.mjs";
import { modelProblemEvidence } from "./model_problem_evidence.mjs";
import { modelHttpRequest, modelProviderFallback, parseModelProviderEnvelope } from "../model_http_transport.mjs";
import {
  modelThinkingEffortForPurpose,
  normalizeModelThinkingEffort
} from "../autonomous_loop/model_thinking_policy.mjs";
import { modelRouteForPurpose, modelRoutingPolicy } from "../model_routing_policy.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const workspaceRoot = resolve(process.env.TIRO_WORKSPACE_ROOT || join(__dirname, "..", ".."));
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));

const bindHost = process.env.TIRO_MANAGEMENT_BIND || "127.0.0.1";
const port = Number(process.env.TIRO_MANAGEMENT_PORT || 18888);
const token = loadManagementToken();
const allowedIps = new Set(
  (process.env.TIRO_MANAGEMENT_ALLOWED_IPS || "127.0.0.1,::1,::ffff:127.0.0.1")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean)
);
const maxJsonBodyBytes = Number(process.env.TIRO_MANAGEMENT_MAX_JSON_BODY_BYTES || 5 * 1024 * 1024);
const logKinds = new Map([
  ["agent_steps", join(localWorkRoot, "logs", "agent_steps")],
  ["tool_calls", join(localWorkRoot, "logs", "tool_calls")]
]);
const autonomousLoopLogDir = join(localWorkRoot, "logs", "autonomous_loop");
const providerUsageLogDir = join(localWorkRoot, "budget", "provider_usage");
const agentWorkSummaryCachePath = join(localWorkRoot, "control", "agent_work_summary_cache.json");
const agentWorkSummaryCacheVersion = 34;
const autonomousLoopRecoveryPath = join(localWorkRoot, "control", "autonomous_loop_recovery.json");
const currentWorkItemPath = join(localWorkRoot, "control", "current_work_item.json");
const toolProgressPath = join(localWorkRoot, "control", "tool_progress.json");
const latestOperatorSummaryPath = join(localWorkRoot, "control", "latest_operator_summary.json");
const agentHealthSummaryPath = join(localWorkRoot, "control", "agent_health_summary.json");
const portfolioReadinessSummaryPath = join(localWorkRoot, "control", "portfolio_readiness_summary.json");
const controlEffectsPath = join(localWorkRoot, "control", "control_process_effects.json");
const controlEffectsHistoryPath = join(localWorkRoot, "control", "control_process_effects.jsonl");
const cleanupCandidateMinSeconds = 30;
const resourceStatusCacheMs = Math.max(1000, Number(process.env.TIRO_MANAGEMENT_RESOURCE_CACHE_MS || 5000));
const resourceCommandTimeoutMs = Math.max(750, Number(process.env.TIRO_MANAGEMENT_RESOURCE_COMMAND_TIMEOUT_MS || 2500));
let resourceStatusCache = null;
const gatewayRuntimeProbe = { running: null, checked_at: null };
let gatewayRuntimeProbeInFlight = false;
const budget = createBudgetManager({ localWorkRoot });
const applyIdeaSourceDownloads=createIdeaSourceDownloads({localWorkRoot,downloadText:downloadTextFromCosUri,uploadBuffer:uploadBufferToCos,openArtifactClient:dbClient});

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  const lines = readFileSync(path, "utf8").split(/\r?\n/);
  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const match = trimmed.match(/^([A-Za-z_][A-Za-z0-9_]*)=(.*)$/);
    if (!match || process.env[match[1]] !== undefined) continue;
    process.env[match[1]] = normalizeEnvValue(match[2]);
  }
}

function normalizeEnvValue(value) {
  const trimmed = value.trim();
  if ((trimmed.startsWith("\"") && trimmed.endsWith("\"")) || (trimmed.startsWith("'") && trimmed.endsWith("'"))) {
    return trimmed.slice(1, -1);
  }
  return trimmed;
}

function ensureDir(path) {
  mkdirSync(path, { recursive: true });
}

function nowIso() {
  return new Date().toISOString();
}

function serverClock(date = new Date()) {
  const offsetMinutes = -date.getTimezoneOffset();
  const sign = offsetMinutes >= 0 ? "+" : "-";
  const abs = Math.abs(offsetMinutes);
  const offset = `${sign}${String(Math.trunc(abs / 60)).padStart(2, "0")}:${String(abs % 60).padStart(2, "0")}`;
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || "local";
  return {
    utc: date.toISOString(),
    local: localIso(date, offset),
    timezone,
    utc_offset: offset,
    utc_offset_minutes: offsetMinutes
  };
}

function localIso(date, offset) {
  const pad = (value, length = 2) => String(value).padStart(length, "0");
  return [
    date.getFullYear(),
    "-",
    pad(date.getMonth() + 1),
    "-",
    pad(date.getDate()),
    "T",
    pad(date.getHours()),
    ":",
    pad(date.getMinutes()),
    ":",
    pad(date.getSeconds()),
    ".",
    pad(date.getMilliseconds(), 3),
    offset
  ].join("");
}

function normalizeIsoUtc(value, fallback = null) {
  if (!value) return fallback;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? fallback : date.toISOString();
}

function sha256Text(text) {
  return createHash("sha256").update(String(text)).digest("hex");
}

function loadManagementToken() {
  const envToken = process.env.TIRO_MANAGEMENT_TOKEN || "";
  if (envToken.length >= 24) return envToken;

  const tokenPath = join(localWorkRoot, "control", "management_api_token.txt");
  ensureDir(dirname(tokenPath));
  if (existsSync(tokenPath)) {
    const fileToken = readFileSync(tokenPath, "utf8").trim();
    if (fileToken.length >= 24) return fileToken;
  }

  const generated = randomBytes(32).toString("base64url");
  writeFileSync(tokenPath, `${generated}\n`, { encoding: "utf8", mode: 0o600 });
  return generated;
}

function jsonResponse(res, statusCode, payload) {
  const body = JSON.stringify(payload, null, 2);
  res.writeHead(statusCode, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Expires": "0",
    "Content-Length": Buffer.byteLength(body)
  });
  res.end(body);
}

function errorResponse(res, statusCode, message, details = {}) {
  jsonResponse(res, statusCode, {
    ok: false,
    error: {
      message,
      ...details
    },
    details
  });
}

function validationError(message) {
  const error = new Error(message);
  error.statusCode = 400;
  return error;
}

function controlConflict(message) {
  const error = new Error(message);
  error.statusCode = 409;
  return error;
}

function parseRequestUrl(req) {
  return new URL(req.url || "/", `http://${req.headers.host || "127.0.0.1"}`);
}

function normalizeRemoteAddress(req) {
  const address = req.socket.remoteAddress || "";
  return address === "::ffff:127.0.0.1" ? "::ffff:127.0.0.1" : address;
}

function isAllowedIp(req) {
  const remote = normalizeRemoteAddress(req);
  return allowedIps.has(remote);
}

function authTokenFromRequest(req) {
  const auth = req.headers.authorization || "";
  if (auth.toLowerCase().startsWith("bearer ")) return auth.slice(7).trim();
  return String(req.headers["x-tiro-token"] || "").trim();
}

function secureTokenEqual(a, b) {
  const left = Buffer.from(String(a));
  const right = Buffer.from(String(b));
  if (left.length !== right.length) return false;
  return timingSafeEqual(left, right);
}

function authorize(req, res, url) {
  if (url.pathname === "/healthz") return true;
  if (!url.pathname.startsWith("/api/")) return true;
  if (!isAllowedIp(req)) {
    errorResponse(res, 403, "IP address is not allowed for Tiro management API.");
    return false;
  }
  if (!secureTokenEqual(authTokenFromRequest(req), token)) {
    errorResponse(res, 401, "Missing or invalid bearer token.");
    return false;
  }
  return true;
}

function requestContext(req) {
  return {
    remote_address: normalizeRemoteAddress(req),
    user_agent: String(req.headers["user-agent"] || "").slice(0, 200)
  };
}

async function readJsonBody(req) {
  const chunks = [];
  let total = 0;
  for await (const chunk of req) {
    total += chunk.length;
    if (total > maxJsonBodyBytes) throw new Error("JSON body is too large.");
    chunks.push(chunk);
  }
  const text = Buffer.concat(chunks).toString("utf8").trim();
  if (!text) return {};
  return JSON.parse(text);
}

function safeId(value) {
  return String(value || "item")
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 120) || "item";
}

function readJsonFile(path, fallback = null) {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return fallback;
  }
}

function writeJson(path, payload) {
  writeJsonAtomic(path, payload);
}

function appendJsonLine(path, payload) {
  ensureDir(dirname(path));
  writeFileSync(path, `${JSON.stringify(payload)}\n`, { flag: "a", encoding: "utf8" });
}

function idFromParts(prefix, parts) {
  return `${safeId(prefix)}_${sha256Text(parts.map((part) => String(part ?? "")).join("|")).slice(0, 24)}`;
}

function jsonb(value, fallback = {}) {
  return JSON.stringify(value ?? fallback);
}

function normalizeCosBucket(bucket) {
  const trimmed = String(bucket || "").trim();
  try {
    return new URL(trimmed).hostname.split(".")[0];
  } catch {
    return trimmed.includes(".cos.") ? trimmed.split(".cos.")[0] : trimmed;
  }
}

function encodeCosKey(key) {
  return String(key)
    .split("/")
    .map((part) => encodeURIComponent(part))
    .join("/");
}

function cosPublicEndpoint(bucket, region, key) {
  return `https://${bucket}.cos.${region}.myqcloud.com/${encodeCosKey(key)}`;
}

function cosErrorDetails(error) {
  return {
    provider: "tencent_cos",
    code: sanitizeText(error?.code || error?.Code || ""),
    status_code: error?.statusCode || error?.status || null,
    message: sanitizeText(error?.message || error?.Message || error?.error || String(error)),
    request_id: sanitizeText(error?.headers?.["x-cos-request-id"] || error?.RequestId || "")
  };
}

let cosClientCache = null;

function cosConfig() {
  const missing = ["TENCENTCLOUD_SECRET_ID", "TENCENTCLOUD_SECRET_KEY", "TENCENT_COS_BUCKET", "TENCENT_COS_REGION"].filter((key) => !process.env[key]);
  if (missing.length) {
    throw validationError(`Missing Tencent COS env: ${missing.join(", ")}`);
  }
  return {
    secretId: process.env.TENCENTCLOUD_SECRET_ID,
    secretKey: process.env.TENCENTCLOUD_SECRET_KEY,
    bucket: normalizeCosBucket(process.env.TENCENT_COS_BUCKET),
    region: process.env.TENCENT_COS_REGION
  };
}

function cosClient() {
  if (cosClientCache) return cosClientCache;
  const COS = require("cos-nodejs-sdk-v5");
  const config = cosConfig();
  cosClientCache = {
    config,
    cos: new COS({
      SecretId: config.secretId,
      SecretKey: config.secretKey
    })
  };
  return cosClientCache;
}

async function uploadBufferToCos({ key, body, contentType = "application/octet-stream", sha256 }) {
  const { cos, config } = cosClient();
  const buffer = Buffer.isBuffer(body) ? body : Buffer.from(String(body), "utf8");
  const digest = sha256 || sha256Text(buffer);
  const timeoutMs = managementIntEnv("TIRO_COS_UPLOAD_TIMEOUT_MS", 25000);
  const result = await new Promise((resolvePromise, rejectPromise) => {
    let settled = false;
    const finish = (fn, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      fn(value);
    };
    const timer = setTimeout(() => {
      const wrapped = new Error(`Tencent COS upload timed out after ${timeoutMs}ms.`);
      wrapped.statusCode = 502;
      wrapped.details = { cos_error: { code: "timeout", timeout_ms: timeoutMs } };
      finish(rejectPromise, wrapped);
    }, timeoutMs);
    cos.putObject(
      {
        Bucket: config.bucket,
        Region: config.region,
        Key: key,
        Body: buffer,
        ContentType: contentType
      },
      (error, data) => {
        if (error) {
          const details = cosErrorDetails(error);
          const wrapped = new Error(`Tencent COS upload failed: ${details.message || details.code || "unknown error"}`);
          wrapped.statusCode = 502;
          wrapped.details = { cos_error: details };
          finish(rejectPromise, wrapped);
          return;
        }
        finish(resolvePromise, data);
      }
    );
  });
  return {
    provider: "tencent_cos",
    bucket: config.bucket,
    region: config.region,
    key,
    cos_uri: `cos://${config.bucket}/${key}`,
    https_url: cosPublicEndpoint(config.bucket, config.region, key),
    sha256: digest,
    etag: result?.ETag || result?.etag || null,
    request_id: result?.headers?.["x-cos-request-id"] || null
  };
}

function cosUriKey(uri) {
  const text = String(uri || "").trim();
  if (!text.startsWith("cos://")) return null;
  const withoutScheme = text.slice("cos://".length);
  const slash = withoutScheme.indexOf("/");
  if (slash < 0) return null;
  return withoutScheme.slice(slash + 1);
}

async function downloadJsonFromCosUri(uri) {
  const key = cosUriKey(uri);
  if (!key) return null;
  const { cos, config } = cosClient();
  const timeoutMs = managementIntEnv("TIRO_COS_DOWNLOAD_TIMEOUT_MS", 25000);
  const result = await new Promise((resolvePromise, rejectPromise) => {
    let settled = false;
    const finish = (fn, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      fn(value);
    };
    const timer = setTimeout(() => {
      const wrapped = new Error(`Tencent COS download timed out after ${timeoutMs}ms.`);
      wrapped.statusCode = 502;
      finish(rejectPromise, wrapped);
    }, timeoutMs);
    cos.getObject(
      {
        Bucket: config.bucket,
        Region: config.region,
        Key: key
      },
      (error, data) => (error ? finish(rejectPromise, error) : finish(resolvePromise, data))
    );
  });
  const body = result?.Body;
  const text = Buffer.isBuffer(body) ? body.toString("utf8") : String(body || "");
  return text ? JSON.parse(text) : null;
}

async function downloadTextFromCosUri(uri) {
  const key = cosUriKey(uri);
  if (!key) return null;
  const { cos, config } = cosClient();
  const timeoutMs = managementIntEnv("TIRO_COS_DOWNLOAD_TIMEOUT_MS", 25000);
  const result = await new Promise((resolvePromise, rejectPromise) => {
    let settled = false;
    const finish = (fn, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      fn(value);
    };
    const timer = setTimeout(() => {
      const wrapped = new Error(`Tencent COS download timed out after ${timeoutMs}ms.`);
      wrapped.statusCode = 502;
      finish(rejectPromise, wrapped);
    }, timeoutMs);
    cos.getObject(
      {
        Bucket: config.bucket,
        Region: config.region,
        Key: key
      },
      (error, data) => (error ? finish(rejectPromise, error) : finish(resolvePromise, data))
    );
  });
  const body = result?.Body;
  return Buffer.isBuffer(body) ? body.toString("utf8") : String(body || "");
}

const lifecycleStatuses = ["candidate", "under_review", "watchlist", "standby", "active", "retired", "rejected"];
const portfolioStatusTargets = lifecycleStatuses;
const humanApprovalStatuses = ["watchlist", "standby", "active", "retired"];
const manualUploadInitialStatuses = ["under_review", "watchlist", "standby", "active"];
const knownSymbols = ["XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "USTEC", "US500", "US30", "BTCUSD"];
const knownTimeframes = ["M1", "M5", "M10", "M15", "M30", "H1", "H4", "D1"];

function strategyStatusPolicy() {
  return {
    portfolio_status_targets: [...portfolioStatusTargets],
    manual_upload_initial_statuses: [...manualUploadInitialStatuses]
  };
}

function manualStrategyStatusPolicy() {
  const statusPolicy = strategyStatusPolicy();
  return {
    status_policy: statusPolicy,
    lifecycle_statuses: lifecycleStatuses.map((status) => ({
      status,
      owner: humanApprovalStatuses.includes(status) ? "human_required" : "agent_or_workflow"
    })),
    portfolio_status_targets: statusPolicy.portfolio_status_targets,
    manual_upload_initial_statuses: statusPolicy.manual_upload_initial_statuses,
    requires_human_approval: humanApprovalStatuses,
    note: "Portfolio status changes are initiated from the portfolio insight dialog; accepted statuses match status_policy.portfolio_status_targets."
  };
}

function sourceFromManualBody(body) {
  if (typeof body.source === "string" && body.source.trim()) return body.source.replace(/^\uFEFF/, "");
  if (typeof body.source_base64 === "string" && body.source_base64.trim()) {
    return Buffer.from(body.source_base64.trim(), "base64").toString("utf8").replace(/^\uFEFF/, "");
  }
  throw validationError("source or source_base64 is required.");
}

function filenameStem(fileName) {
  const raw = basename(String(fileName || "manual_strategy.mq5"));
  return raw.slice(0, raw.length - extname(raw).length) || "manual_strategy";
}

function titleFromFilename(fileName) {
  return filenameStem(fileName)
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function headerValue(source, labels) {
  for (const label of labels) {
    const escaped = label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const match = source.match(new RegExp(`^\\s*(?:\\/\\/\\s*)?${escaped}\\s*:\\s*(.+)$`, "im"));
    if (match?.[1]) return match[1].trim();
  }
  return "";
}

function inferSymbol(text) {
  const upper = String(text || "").toUpperCase();
  for (const symbol of knownSymbols) {
    if (new RegExp(`(^|[^A-Z0-9])${symbol}([^A-Z0-9]|$)`).test(upper)) return symbol;
  }
  const forex = upper.match(/\b(AUD|CAD|CHF|EUR|GBP|JPY|NZD|USD)(AUD|CAD|CHF|EUR|GBP|JPY|NZD|USD)\b/);
  if (forex && forex[1] !== forex[2]) return forex[0];
  return "";
}

function inferTimeframe(text) {
  const upper = String(text || "").toUpperCase();
  for (const timeframe of knownTimeframes) {
    if (new RegExp(`(^|[^A-Z0-9])${timeframe}([^A-Z0-9]|$)`).test(upper)) return timeframe;
  }
  return "";
}

function extractMq5Inputs(source) {
  const inputs = [];
  for (const match of String(source || "").matchAll(/^\s*input\s+([A-Za-z_][A-Za-z0-9_:<>]*)\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:=\s*([^;]+))?;/gm)) {
    inputs.push({
      type: match[1],
      name: match[2],
      default_value: match[3] ? match[3].trim() : null
    });
  }
  return inputs;
}

function normalizeManualSource(source) {
  const text = String(source || "").replace(/^\uFEFF/, "");
  return text.endsWith("\n") ? text : `${text}\n`;
}

function manualUploadOperatorRequiredFields() {
  return ["intended_asset", "intended_timeframe"];
}

function managementIntEnv(key, fallback) {
  const value = Number(process.env[key]);
  return Number.isFinite(value) ? Math.trunc(value) : fallback;
}

function managementNumberEnv(key, fallback) {
  const value = Number(process.env[key]);
  return Number.isFinite(value) ? value : fallback;
}

function truthyManagementEnv(key, fallback = false) {
  const raw = process.env[key];
  if (raw === undefined || raw === "") return fallback;
  return /^(1|true|yes|on)$/i.test(raw);
}

function compactText(value, maxLength = 500) {
  return String(value || "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, maxLength);
}

function compactList(values, limit = 12) {
  if (!Array.isArray(values)) return [];
  return values
    .map((value) => compactText(value, 120))
    .filter(Boolean)
    .slice(0, limit);
}

function mq5AnalysisPromptSource(source) {
  const text = redactStrategyFamilyClassificationSource(source);
  const maxChars = Math.max(1000, managementIntEnv("TIRO_MANUAL_UPLOAD_ANALYSIS_SOURCE_CHARS", 120000));
  if (text.length > maxChars) {
    throw new Error(`Manual upload source exceeds the complete-source model analysis limit of ${maxChars} characters.`);
  }
  return text;
}

function normalizeGeneratedManualMq5Analysis(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    throw new Error("Manual upload model response must be a JSON object.");
  }
  const requiredTextFields = [
    "rule_summary",
    "logic_summary",
    "backbone_name",
    "backbone_narrative",
    "entry_logic",
    "exit_logic",
    "risk_logic",
    "time_filters",
    "filter_rationale"
  ];
  for (const field of requiredTextFields) {
    if (typeof raw[field] !== "string" || !raw[field].trim()) {
      throw new Error(`Manual upload model response is missing ${field}.`);
    }
  }
  for (const field of ["indicators", "trade_directions", "warnings", "filters"]) {
    if (!Array.isArray(raw[field])) {
      throw new Error(`Manual upload model response must include ${field} as an array.`);
    }
  }
  if (!raw.backbone_tunables || typeof raw.backbone_tunables !== "object" || Array.isArray(raw.backbone_tunables)) {
    throw new Error("Manual upload model response must include backbone_tunables as an object.");
  }
  const confidence = String(raw.confidence || "").trim().toLowerCase();
  if (!["low", "medium", "high"].includes(confidence)) {
    throw new Error("Manual upload model response confidence must be low, medium, or high.");
  }
  const analysis = {
    strategy_family: requireCanonicalStrategyFamily(raw.strategy_family, "model strategy_family"),
    rule_summary: compactText(raw.rule_summary, 320),
    logic_summary: compactText(raw.logic_summary, 900),
    backbone_name: compactText(raw.backbone_name, 160),
    backbone_narrative: compactText(raw.backbone_narrative, 900),
    entry_logic: compactText(raw.entry_logic, 600),
    exit_logic: compactText(raw.exit_logic, 600),
    risk_logic: compactText(raw.risk_logic, 600),
    time_filters: compactText(raw.time_filters, 600),
    indicators: compactList(raw.indicators),
    trade_directions: compactList(raw.trade_directions, 4),
    warnings: compactList(raw.warnings, 8),
    backbone_tunables: raw.backbone_tunables,
    filters: raw.filters.slice(0, 2),
    filter_rationale: compactText(raw.filter_rationale, 600),
    confidence
  };
  return {
    ...analysis,
    backbone_rules: {
      entry_logic: analysis.entry_logic,
      exit_logic: analysis.exit_logic,
      risk_logic: analysis.risk_logic,
      time_filters: analysis.time_filters,
      indicators: analysis.indicators,
      trade_directions: analysis.trade_directions,
      warnings: analysis.warnings,
      confidence: analysis.confidence
    }
  };
}

function manualSummaryModelConfig() {
  const purpose = "manual_mq5_upload_summary";
  const route = modelRouteForPurpose(modelRoutingPolicy(process.env), purpose, "routine");
  const maxTokens = Math.max(1000, managementIntEnv("TIRO_MANUAL_UPLOAD_SUMMARY_MAX_TOKENS", 8000));
  const recoveryMaxTokens = Math.max(
    maxTokens,
    managementIntEnv("TIRO_MANUAL_UPLOAD_SUMMARY_RECOVERY_MAX_TOKENS", 16000)
  );
  const providerConfig = deepSeekProviderConfig(process.env, {
    provider: route.primary?.provider,
    modelRole: route.model_role,
    model: process.env.TIRO_MANUAL_UPLOAD_SUMMARY_MODEL
      || route.primary?.model
      || process.env.TIRO_AUTONOMOUS_ROUTINE_MODEL,
    useProviderModelOverride: !route.primary
  });
  return {
    ...providerConfig,
    purpose,
    fail_fast: providerConfig.provider === "deepinfra",
    route_fallback: route.fallback ? (() => {
      const fallback = deepSeekProviderConfig(process.env, {
        provider: route.fallback.provider, modelRole: route.model_role,
        model: process.env.TIRO_MANUAL_UPLOAD_SUMMARY_MODEL || route.fallback.model,
        useProviderModelOverride: false
      });
      return { ...fallback, max_tokens: deepSeekRequestMaxTokens(fallback, maxTokens),
        recovery_max_tokens: deepSeekRequestMaxTokens(fallback, recoveryMaxTokens),
        fail_fast: fallback.provider === "deepinfra" };
    })() : null,
    routing_tier: route.tier,
    temperature: managementNumberEnv("TIRO_MANUAL_UPLOAD_SUMMARY_TEMPERATURE", 0.05),
    max_tokens: deepSeekRequestMaxTokens(providerConfig, maxTokens),
    recovery_max_tokens: deepSeekRequestMaxTokens(providerConfig, recoveryMaxTokens),
    timeout_ms: managementIntEnv("TIRO_MANUAL_UPLOAD_SUMMARY_TIMEOUT_MS", 90000),
    thinking_effort: normalizeModelThinkingEffort(
      process.env.TIRO_MANUAL_UPLOAD_SUMMARY_THINKING_EFFORT
      || modelThinkingEffortForPurpose(purpose, "routine")
    )
  };
}

async function deepSeekManualJson(modelConfig, messages) {
  const run = async (config, input) => {
    const result = await modelProviderFallback(config, (active) => deepSeekManualJsonAttempt(active, input), {
      onAttempt: (active) => { modelConfig = active; }
    });
    return result.payload;
  };
  try {
    return await run(modelConfig, messages);
  } catch (error) {
    if (
      String(error?.finish_reason || "").toLowerCase() !== "length"
      || modelConfig.recovery_max_tokens <= modelConfig.max_tokens
    ) {
      throw error;
    }
    const recoveryInstruction = "A prior attempt exhausted its combined reasoning and answer allowance. Complete the analysis now and emit only the requested compact JSON. Keep every string concise and include only source inputs that materially tune the strategy.";
    const recoveryMessages = (Array.isArray(messages) ? messages : []).map((message, index) => index === 0
      ? { ...message, content: `${String(message?.content || "")}\n${recoveryInstruction}` }
      : message);
    return run(
      { ...modelConfig, max_tokens: modelConfig.recovery_max_tokens, route_fallback: null },
      recoveryMessages
    );
  }
}

async function deepSeekManualJsonAttempt(modelConfig, messages) {
  const url = deepSeekChatCompletionsUrl(modelConfig.base_url);
  let requestStartedAt = 0, headersLatencyMs = null;
  const requestBody = {
    model: modelConfig.model,
    messages,
    ...(modelConfig.thinking_effort === "none" ? { temperature: modelConfig.temperature } : {}),
    max_tokens: modelConfig.max_tokens,
    response_format: { type: "json_object" },
    ...(modelConfig.provider === "deepinfra" && modelConfig.fail_fast ? { fail_fast: true } : {}),
    ...deepSeekThinkingRequestFields(modelConfig.provider, modelConfig.thinking_effort)
  };
  const json = await budget.guard(
    {
      provider: "deepseek",
      service: "chat",
      operation: modelConfig.model,
      usage: {
        input_chars: JSON.stringify(messages).length,
        max_output_tokens: modelConfig.max_tokens
      },
      metadata: {
        purpose: "manual_mq5_upload_summary",
        model: modelConfig.model,
        model_role: modelConfig.model_role,
        routing_tier: modelConfig.routing_tier,
        operation_id: modelConfig.operation_id,
        fallback_from_provider: modelConfig.fallback_from_provider || null,
        provider: modelConfig.provider,
        route_provider: modelConfig.provider,
        pricing_period: modelConfig.pricing_period,
        requested_model: modelConfig.requested_model,
        thinking_effort: modelConfig.thinking_effort,
        base_url: modelConfig.base_url
      }
    },
    async () => {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), modelConfig.timeout_ms);
      try {
        let response;
        requestStartedAt = Date.now();
        try { response = await modelHttpRequest(url, {
          timeoutMs: modelConfig.timeout_ms,
          method: "POST",
          headers: {
            Authorization: `Bearer ${modelConfig.api_key}`,
            "Content-Type": "application/json"
          },
          body: JSON.stringify(requestBody),
          signal: controller.signal
        }); } catch (error) { error.failure_stage = "transport"; throw error; }
        headersLatencyMs = response.headers_received_at - requestStartedAt;
        let text;
        try { text = await response.text(); }
        catch (error) { error.failure_stage = "response_body_read"; error.http_status = response.status; throw error; }
        if (!response.ok) {
          const error = new Error(`DeepSeek HTTP ${response.status}.`);
          error.failure_stage = "http_response";
          error.http_status = response.status;
          throw error;
        }
        return parseModelProviderEnvelope(text);
      } finally {
        clearTimeout(timeout);
      }
    },
    {
      actualUsage: (json) => ({ ...deepSeekCompatibleActualUsage(json), headers_latency_ms: headersLatencyMs })
    }
  );
  const choice = json.choices?.[0];
  if (choice?.finish_reason === "length") {
    const error = new Error(
      `DeepSeek manual upload summary response was truncated at ${modelConfig.max_tokens} tokens. `
      + "Increase TIRO_MANUAL_UPLOAD_SUMMARY_RECOVERY_MAX_TOKENS if this persists."
    );
    error.finish_reason = choice.finish_reason;
    error.failure_stage = "model_completion";
    throw error;
  }
  const content = choice?.message?.content;
  if (!content) throw new Error("DeepSeek manual upload summary response did not contain message content.");
  return extractJsonObjectFromText(content);
}

function extractJsonObjectFromText(text) {
  const trimmed = String(text || "")
    .trim()
    .replace(/^```(?:json)?\s*/i, "")
    .replace(/\s*```$/i, "")
    .trim();
  try {
    return JSON.parse(trimmed);
  } catch {
    const start = trimmed.indexOf("{");
    const end = trimmed.lastIndexOf("}");
    if (start >= 0 && end > start) return JSON.parse(trimmed.slice(start, end + 1));
    throw new Error("Model output was not parseable JSON.");
  }
}

async function analyzeManualMq5Source(source) {
  const sourceHash = sha256Text(source);
  const modelConfig = manualSummaryModelConfig();
  const aiDisabled = truthyManagementEnv("TIRO_MANUAL_UPLOAD_SUMMARY_DISABLE_AI", false);
  if (aiDisabled) {
    throw manualUploadSummaryProviderError("Manual upload model analysis is required, but TIRO_MANUAL_UPLOAD_SUMMARY_DISABLE_AI is enabled.", modelConfig, sourceHash);
  }
  if (!modelConfig.api_key) {
    throw manualUploadSummaryProviderError("Manual upload model analysis is required, but no DeepSeek/OpenAI API key is configured.", modelConfig, sourceHash);
  }
  try {
    const modelAnalysis = await deepSeekManualJson(modelConfig, [
        {
          role: "system",
          content: [
            "You analyze MQL5 Expert Advisor source code for a trading research system.",
            "Return strict JSON only. Do not provide investment advice.",
            "Summarize and classify what the executable code actually does.",
            "Never use the filename, strategy name, operator metadata, or a declared source-code family/header as classification evidence.",
            "Keep summaries concise and suitable for database display.",
            "Use a stable mechanism-based backbone_name derived only from the mandatory executable entry sequence. Use the same concise title-cased wording for the same mechanism regardless of asset, timeframe, or input defaults.",
            "Populate filters consistently: include each condition that gates an otherwise complete backbone entry without determining its direction or entry location, including entry-session or entry-time gates. Exclude integral backbone preconditions, exit-only rules, and risk controls; use a source identifier or function name as the filter name when available.",
            "Classification standard:",
            strategyFamilyClassifierInstructions()
          ].join("\n")
        },
        {
          role: "user",
          content: JSON.stringify({
            task: "Analyze this uploaded .mq5 source and write backend metadata for frontend manual upload.",
            allowed_strategy_families: STRATEGY_FAMILIES,
            required_json_shape: {
              strategy_family: "exactly one allowed lowercase family",
              rule_summary: "one sentence, max 45 words",
              logic_summary: "2-4 sentences, max 120 words",
              backbone_name: "stable concise title-cased mechanism name derived from the mandatory executable entry sequence",
              backbone_narrative: "short paragraph describing the core trading idea",
              backbone_tunables: { "source input name": "source default and/or concise purpose" },
              filters: ["0 to 2 filter objects for gates on an otherwise complete entry; include entry-session/time gates and use source names when available; empty when none"],
              filter_rationale: "why each gate is separate from the direction/location-defining backbone, or state that no filters are used",
              entry_logic: "plain English entry conditions",
              exit_logic: "plain English exit/position-management behavior",
              risk_logic: "plain English sizing/stop behavior",
              time_filters: "server-time/session filters, or state that none are present",
              indicators: ["indicator or price feature names"],
              trade_directions: ["long", "short"],
              warnings: ["policy or uncertainty notes"],
              confidence: "low | medium | high"
            },
            source: mq5AnalysisPromptSource(source)
          })
        }
    ]);
    const generation = {
      provider: modelConfig.provider || "deepseek",
      model: modelConfig.model,
      model_role: modelConfig.model_role,
      status: "generated",
      source_sha256: sourceHash
    };
    return {
      ...normalizeGeneratedManualMq5Analysis(modelAnalysis),
      provider: generation.provider,
      model: generation.model,
      status: generation.status,
      source: "ai_provider",
      summary_generation: generation
    };
  } catch (error) {
    throw manualUploadSummaryProviderError(
      `Manual upload model analysis failed: ${error instanceof Error ? error.message : String(error)}`,
      modelConfig,
      sourceHash
    );
  }
}

function manualUploadSummaryProviderError(message, modelConfig, sourceHash) {
  const error = new Error(message);
  error.statusCode = 502;
  error.details = {
    summary_generation: {
      provider: modelConfig?.provider || "deepseek",
      model: modelConfig?.model || "unknown",
      status: "error",
      source_sha256: sourceHash,
      error: sanitizeText(message)
    }
  };
  return error;
}

async function manualStrategyMetadata(body, source) {
  const analysis = await analyzeManualMq5Source(source);
  return inferManualStrategyMetadata(body, source, analysis);
}

function inferManualStrategyMetadata(body, source, analysis = {}) {
  const fileName = String(body.file_name || body.filename || "manual_strategy.mq5");
  const filenameTitle = titleFromFilename(fileName);
  const sourceHeaderText = source.slice(0, 12000);
  const combined = `${fileName}\n${sourceHeaderText}`;
  const strategyName = String(body.strategy_name || headerValue(source, ["Strategy Name", "Name"]) || filenameTitle || "Manual Strategy").trim();
  const strategyId = String(body.strategy_id || `MANUAL-${safeId(strategyName).toUpperCase().slice(0, 48)}-${sha256Text(source).slice(0, 8).toUpperCase()}`).trim();
  const variantId = String(body.variant_id || `${strategyId}-V1`).trim();
  const variantName = String(body.variant_name || "V1").trim();
  const intendedAsset = String(body.intended_asset || body.symbol || headerValue(source, ["Intended Asset", "Symbol", "Asset"]) || inferSymbol(combined)).toUpperCase().trim();
  const intendedTimeframe = String(body.intended_timeframe || body.timeframe || headerValue(source, ["Intended Timeframe", "Timeframe"]) || inferTimeframe(combined)).toUpperCase().trim();
  const strategyFamily = analysis.strategy_family
    ? requireCanonicalStrategyFamily(analysis.strategy_family, "analysis strategy_family")
    : "";
  const ruleSummary = String(analysis.rule_summary || "").trim();
  const logicSummary = String(analysis.logic_summary || "").trim();
  const backboneName = String(analysis.backbone_name || "").trim();
  const backboneNarrative = String(analysis.backbone_narrative || "").trim();
  const inputs = extractMq5Inputs(source);
  const parameterManifest = {
    thesis_inputs: inputs.map((input) => input.name).filter((name) => !/risk|stop|lot|magic/i.test(name)).slice(0, 20),
    risk_execution_inputs: inputs.map((input) => input.name).filter((name) => /risk|stop|lot/i.test(name)).slice(0, 20),
    fixed_standard_parameters: ["PERIOD_CURRENT", "PRICE_CLOSE"]
  };
  return {
    file_name: fileName,
    strategy_id: strategyId,
    variant_id: variantId,
    variant_name: variantName,
    strategy_name: strategyName,
    strategy_family: strategyFamily,
    intended_asset: intendedAsset,
    intended_timeframe: intendedTimeframe,
    rule_summary: ruleSummary,
    logic_summary: logicSummary,
    backbone_name: backboneName,
    backbone_narrative: backboneNarrative,
    backbone_rules: analysis.backbone_rules && typeof analysis.backbone_rules === "object" ? analysis.backbone_rules : {},
    backbone_tunables: analysis.backbone_tunables && typeof analysis.backbone_tunables === "object" ? analysis.backbone_tunables : {},
    filters: Array.isArray(analysis.filters) ? analysis.filters.slice(0, 2) : [],
    filter_rationale: String(analysis.filter_rationale || "").trim(),
    parameter_manifest: parameterManifest,
    alpha_signature: {
      origin: "manual_frontend_upload",
      family: strategyFamily,
      asset: intendedAsset,
      timeframe: intendedTimeframe,
      backbone: backboneName,
      entry_rule: ruleSummary,
      filters: (Array.isArray(analysis.filters) ? analysis.filters : [])
        .map((filter) => filter?.name || filter?.rule || filter?.condition || "")
        .filter(Boolean)
    },
    broker_profile: {
      broker: "IC Markets",
      account_type: "Raw",
      server_time: "GMT+2/GMT+3"
    },
    data_policy: {
      allowed_data: ["broker_price_series", "broker_time_series"],
      forbidden_data: ["volume", "tick_volume", "real_volume", "external_data", "machine_learning", "news", "sentiment", "economic_calendar"]
    },
    time_source: "TimeTradeServer",
    human_notes: String(body.human_notes || "").trim(),
    initial_status: String(body.initial_status || "under_review").trim(),
    source_analysis: analysis && typeof analysis === "object" ? analysis : {},
    summary_generation: analysis?.summary_generation || {
      provider: "not_run",
      status: "not_run"
    }
  };
}

async function lockStrategyNameNamespace(client) {
  await client.query("SELECT pg_advisory_xact_lock($1::bigint)", ["72461306123891"]);
}

async function findStrategyNameConflict(client, strategyName, strategyId) {
  const result = await client.query(
    `
      SELECT strategy_id, name
      FROM strategy
      WHERE lower(btrim(name)) = lower(btrim($1::text))
        AND strategy_id <> $2
      ORDER BY created_at NULLS FIRST, strategy_id
      LIMIT 1
    `,
    [strategyName, strategyId]
  );
  return result.rows[0] || null;
}

function normalizeStrategyName(value, fallback) {
  const normalized = String(value || fallback || "").replace(/\s+/g, "").trim();
  return normalized || String(fallback || "Strategy").trim() || "Strategy";
}

async function resolveUniqueStrategyName(client, strategyId, requestedName) {
  await lockStrategyNameNamespace(client);
  const baseName = normalizeStrategyName(requestedName, strategyId);
  const initialConflict = await findStrategyNameConflict(client, baseName, strategyId);
  if (!initialConflict) {
    return {
      strategy_id: strategyId,
      requested_strategy_name: baseName,
      strategy_name: baseName,
      renamed: false,
      conflict: null
    };
  }

  for (let attempt = 1; attempt <= 25; attempt += 1) {
    const candidateName = strategyNameWithConflictSuffix(baseName, strategyId, attempt);
    const conflict = await findStrategyNameConflict(client, candidateName, strategyId);
    if (!conflict) {
      return {
        strategy_id: strategyId,
        requested_strategy_name: baseName,
        strategy_name: candidateName,
        renamed: true,
        conflict: initialConflict
      };
    }
  }

  throw validationError(`Could not resolve a unique strategy name for "${baseName}".`);
}

async function assertStrategyNameAvailable(client, strategyName, strategyId) {
  await lockStrategyNameNamespace(client);
  const normalizedName = String(strategyName || "").trim();
  const conflict = await findStrategyNameConflict(client, normalizedName, strategyId);
  if (!conflict) return normalizedName;
  const error = controlConflict(`Strategy name "${normalizedName}" is already used.`);
  error.details = {
    strategy_name: normalizedName,
    strategy_id: strategyId,
    conflict_strategy_id: conflict.strategy_id,
    conflict_strategy_name: conflict.name
  };
  throw error;
}

async function preflightManualStrategyName(metadata) {
  const client = await dbClient();
  try {
    await client.query("BEGIN");
    const result = await resolveUniqueStrategyName(client, metadata.strategy_id, metadata.strategy_name);
    await client.query("COMMIT");
    metadata.requested_strategy_name = result.requested_strategy_name;
    metadata.strategy_name = result.strategy_name;
    metadata.strategy_name_renamed = result.renamed;
    metadata.strategy_name_conflict = result.conflict;
    return result;
  } catch (error) {
    try {
      await client.query("ROLLBACK");
    } catch {
      // ignore rollback failure
    }
    throw error;
  } finally {
    await client.end();
  }
}

function manualUploadMissingFields(metadata) {
  return manualUploadOperatorRequiredFields()
    .filter((field) => !String(metadata[field] || "").trim());
}

function validateManualMq5Source(source, metadata) {
  const checks = {
    file_extension_mq5: /\.mq5$/i.test(metadata.file_name || ""),
    has_source_text: source.trim().length > 0,
    has_on_init_or_on_tick: /\bvoid\s+OnTick\s*\(|\bint\s+OnInit\s*\(/i.test(source),
    has_strategy_name: Boolean(metadata.strategy_name),
    has_strategy_family: Boolean(metadata.strategy_family),
    has_intended_asset: Boolean(metadata.intended_asset),
    has_intended_timeframe: Boolean(metadata.intended_timeframe),
    has_rule_summary: Boolean(metadata.rule_summary),
    has_logic_summary: Boolean(metadata.logic_summary),
    avoids_external_web_or_imports: !/\b(WebRequest|Socket|DatabaseOpen|#import)\b/i.test(source),
    avoids_ml_keywords: !/\b(Onnx|TensorFlow|PyTorch|XGBoost|RandomForest|LSTM|neural_network|model_predict)\b/i.test(source)
  };
  const warnings = [];
  if (!/PERIOD_CURRENT/.test(source)) warnings.push("Source does not visibly use PERIOD_CURRENT; review multi-timeframe assumptions.");
  if (!/TimeTradeServer/.test(source)) warnings.push("Source does not visibly use TimeTradeServer; review time-source policy.");
  const errors = Object.entries(checks).filter(([, ok]) => !ok).map(([key]) => key);
  return {
    ok: errors.length === 0,
    checks,
    errors,
    warnings,
    inferred_only: manualUploadMissingFields(metadata).length === 0
  };
}

async function manualStrategyPreview(body) {
  const source = normalizeManualSource(sourceFromManualBody(body));
  const metadata = await manualStrategyMetadata(body, source);
  const { alpha_signature: _alphaSignature, ...frontendMetadata } = metadata;
  const missingFields = manualUploadMissingFields(metadata);
  const validation = validateManualMq5Source(source, metadata);
  let nameResolution = null;
  let nameResolutionError = null;
  try {
    nameResolution = await preflightManualStrategyName(metadata);
  } catch (error) {
    nameResolutionError = sanitizeText(error instanceof Error ? error.message : String(error));
  }
  return {
    inferred: frontendMetadata,
    name_resolution: nameResolution || {
      available: false,
      error: nameResolutionError
    },
    missing_required_fields: missingFields,
    required_fields: manualUploadOperatorRequiredFields(),
    operator_controlled_fields: [
      "source",
      "source_base64",
      "file_name",
      "strategy_name",
      "intended_asset",
      "intended_timeframe",
      "initial_status",
      "approved_by",
      "portfolio_acknowledged",
      "reason",
      "human_notes"
    ],
    optional_operator_fields: [
      "strategy_name",
      "intended_asset",
      "intended_timeframe",
      "initial_status",
      "approved_by",
      "portfolio_acknowledged",
      "reason",
      "human_notes"
    ],
    auto_generated_fields: [
      "strategy_family",
      "rule_summary",
      "logic_summary",
      "backbone_name",
      "backbone_narrative",
      "backbone_rules",
      "backbone_tunables",
      "filters",
      "filter_rationale",
      "source_analysis",
      "source_analysis.entry_logic",
      "source_analysis.exit_logic",
      "source_analysis.risk_logic",
      "source_analysis.time_filters",
      "source_analysis.indicators",
      "source_analysis.trade_directions",
      "source_analysis.confidence",
      "source_analysis.warnings"
    ],
    summary_generation: metadata.summary_generation,
    validation,
    can_submit: missingFields.length === 0 && validation.ok && !nameResolutionError,
    status_policy: strategyStatusPolicy()
  };
}

async function manualStrategyUpload(body, context) {
  const source = normalizeManualSource(sourceFromManualBody(body));
  const preliminaryMetadata = inferManualStrategyMetadata(body, source, {});
  const missingPreflightFields = manualUploadMissingFields(preliminaryMetadata);
  if (missingPreflightFields.length) {
    const error = validationError("Manual strategy metadata is incomplete.");
    error.details = { missing_required_fields: missingPreflightFields };
    throw error;
  }
  const metadata = await manualStrategyMetadata(body, source);
  const missingFields = manualUploadMissingFields(metadata);
  if (missingFields.length) {
    const error = validationError("Manual strategy metadata is incomplete.");
    error.details = { missing_required_fields: missingFields };
    throw error;
  }
  if (!manualUploadInitialStatuses.includes(metadata.initial_status)) {
    throw validationError(`initial_status must be one of: ${manualUploadInitialStatuses.join(", ")}.`);
  }
  const approvedBy = String(body.approved_by || body.operator || "").trim();
  if (metadata.initial_status === "active" && (!approvedBy || body.portfolio_acknowledged !== true)) {
    throw validationError("approved_by and portfolio_acknowledged=true are required when initial_status is active.");
  }

  const sourceBody = source;
  const sourceHash = sha256Text(sourceBody);
  const preflightClient=await dbClient();
  try { await assertAssetResultRevisionAvailable(preflightClient,{strategy_id:metadata.strategy_id,variant_id:metadata.variant_id,
    asset:metadata.intended_asset,timeframe:metadata.intended_timeframe,source_sha256:sourceHash}); }
  finally { await preflightClient.end(); }
  const variantDir = join(localWorkRoot, "strategies", metadata.strategy_id, metadata.variant_id);
  const sourcePath = join(variantDir, "source.mq5");
  const metadataPath = join(variantDir, "metadata.json");
  const validation = {
    ...validateManualMq5Source(sourceBody, metadata),
    source_readiness_attestation: buildSourceReadinessAttestation({
      sourceSha256: sourceHash,
      method: "operator_attestation",
      attestedBy: approvedBy || "authenticated_frontend_operator",
      origin: "manual_frontend_upload"
    })
  };
  if (!validation.ok) {
    const error = validationError("Manual strategy source did not pass validation.");
    error.details = { validation };
    throw error;
  }
  const nameResolution = await preflightManualStrategyName(metadata);
  const sourceKey = `strategies/${safeId(metadata.strategy_id)}/${safeId(metadata.variant_id)}/source.mq5`;
  const upload = await uploadBufferToCos({
    key: sourceKey,
    body: sourceBody,
    contentType: "text/plain; charset=utf-8",
    sha256: sourceHash
  });

  ensureDir(variantDir);
  writeFileSync(sourcePath, sourceBody, "utf8");
  writeJson(metadataPath, {
    ...metadata,
    origin: "manual_frontend_upload",
    mq5_path: sourcePath,
    mq5_sha256: sourceHash,
    mq5_cos_uri: upload.cos_uri,
    mq5_cos_key: upload.key,
    source_analysis: metadata.source_analysis,
    summary_generation: metadata.summary_generation,
    validation,
    uploaded_at: nowIso(),
    uploaded_by: approvedBy || "frontend_operator"
  });

  const result = await persistManualStrategyUpload({
    metadata,
    validation,
    upload,
    sourceHash,
    sourcePath,
    metadataPath,
    approvedBy,
    context,
    reason: String(body.reason || "Manual frontend strategy upload.").trim()
  });
  const portfolioEvidenceRefresh = enqueuePortfolioEvidenceRefresh({
    strategyId: metadata.strategy_id,
    variantId: metadata.variant_id,
    strategyName: metadata.strategy_name,
    status: metadata.initial_status,
    symbol: metadata.intended_asset,
    timeframe: metadata.intended_timeframe,
    sourcePath,
    triggeredBy: "manual_strategy_upload",
    reason: `Manual strategy upload with status ${metadata.initial_status} needs portfolio metrics/equity evidence.`,
    priority: metadata.initial_status === "active" ? "high" : "normal",
    requestedBy: approvedBy || "frontend_operator"
  });
  return {
    strategy_id: metadata.strategy_id,
    variant_id: metadata.variant_id,
    strategy_name: metadata.strategy_name,
    requested_strategy_name: nameResolution.requested_strategy_name,
    strategy_name_renamed: nameResolution.renamed,
    strategy_name_conflict: nameResolution.conflict,
    status: metadata.initial_status,
    strategy_family: metadata.strategy_family,
    rule_summary: metadata.rule_summary,
    logic_summary: metadata.logic_summary,
    backbone_name: metadata.backbone_name,
    backbone_narrative: metadata.backbone_narrative,
    backbone_rules: metadata.backbone_rules,
    backbone_tunables: metadata.backbone_tunables,
    filters: metadata.filters,
    filter_rationale: metadata.filter_rationale,
    source_analysis: metadata.source_analysis,
    mq5_sha256: sourceHash,
    mq5_cos_uri: upload.cos_uri,
    mq5_cos_key: upload.key,
    local_source_path: artifactPath(sourcePath),
    local_metadata_path: artifactPath(metadataPath),
    validation,
    summary_generation: metadata.summary_generation,
    portfolio_evidence_refresh: portfolioEvidenceRefresh,
    db: result,
    status_policy: strategyStatusPolicy()
  };
}

async function persistManualStrategyUpload({ metadata, validation, upload, sourceHash, sourcePath, metadataPath, approvedBy, context, reason }) {
  const client = await dbClient();
  const artifactId = idFromParts("artifact", ["manual_mq5_source", metadata.strategy_id, metadata.variant_id, sourceHash]);
  const statusEventId = idFromParts("status", ["manual_upload", metadata.strategy_id, metadata.initial_status, sourceHash]);
  const workflowEventId = idFromParts("event", ["operator.manual_strategy_upload", metadata.strategy_id, metadata.variant_id, sourceHash]);
  const conditionId = idFromParts("condition", [metadata.strategy_id, metadata.intended_asset, metadata.intended_timeframe]);
  const alphaCore = materializedAlphaCore(metadata.alpha_signature, {
    strategy_family: metadata.strategy_family,
    intended_asset: metadata.intended_asset,
    intended_timeframe: metadata.intended_timeframe,
    backbone_name: metadata.backbone_name,
    rule_summary: metadata.rule_summary,
    logic_summary: metadata.logic_summary,
    backbone_rules: metadata.backbone_rules,
    filters: metadata.filters
  });
  try {
    await client.query("BEGIN");
    const parent=await client.query("SELECT strategy_id,name FROM strategy WHERE strategy_id=$1 FOR UPDATE",[metadata.strategy_id]);
    await assertAssetResultRevisionAvailable(client,{strategy_id:metadata.strategy_id,variant_id:metadata.variant_id,
      asset:metadata.intended_asset,timeframe:metadata.intended_timeframe,source_sha256:sourceHash});
    const requestedIdeaName=String(metadata.strategy_family || "").toLowerCase()==="portfolio_ea" ? metadata.strategy_name : generalIdeaName(metadata);
    const ideaName=parent.rows[0]?.name || (await resolveUniqueStrategyName(client,metadata.strategy_id,requestedIdeaName)).strategy_name;
    await assertStrategyNameAvailable(client, ideaName, metadata.strategy_id);
    await client.query(
      `
        INSERT INTO strategy (
          strategy_id, current_variant_id, name, strategy_family, hypothesis, logic_summary,
          rule_summary, backbone_name, backbone_narrative, backbone_rules_json,
          backbone_tunables_json, alpha_signature_json, alpha_core_policy_version,
          alpha_core_hash, alpha_core_components_json, similarity_evidence_json, filters_json,
          filter_rationale, symbols, timeframes, current_status, human_notes, updated_at, last_reviewed_at
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11::jsonb,
                $12::jsonb, $13, $14, $15::jsonb, $16::jsonb, $17::jsonb, $18,
                $19::jsonb, $20::jsonb, $21, $22, now(),
                CASE WHEN $21 IN ('active', 'under_review') THEN now() ELSE NULL END)
        ON CONFLICT (strategy_id)
        DO UPDATE SET
          current_variant_id = EXCLUDED.current_variant_id,
          name = EXCLUDED.name,
          hypothesis = COALESCE(NULLIF(btrim(strategy.hypothesis),''),EXCLUDED.hypothesis),
          strategy_family = EXCLUDED.strategy_family,
          logic_summary = EXCLUDED.logic_summary,
          rule_summary = EXCLUDED.rule_summary,
          backbone_name = EXCLUDED.backbone_name,
          backbone_narrative = EXCLUDED.backbone_narrative,
          backbone_rules_json = EXCLUDED.backbone_rules_json,
          backbone_tunables_json = EXCLUDED.backbone_tunables_json,
          alpha_signature_json = EXCLUDED.alpha_signature_json,
          alpha_core_policy_version = EXCLUDED.alpha_core_policy_version,
          alpha_core_hash = EXCLUDED.alpha_core_hash,
          alpha_core_components_json = EXCLUDED.alpha_core_components_json,
          similarity_evidence_json = EXCLUDED.similarity_evidence_json,
          filters_json = EXCLUDED.filters_json,
          filter_rationale = EXCLUDED.filter_rationale,
          symbols = EXCLUDED.symbols,
          timeframes = EXCLUDED.timeframes,
          current_status = EXCLUDED.current_status,
          human_notes = EXCLUDED.human_notes,
          updated_at = now(),
          last_reviewed_at = COALESCE(EXCLUDED.last_reviewed_at, strategy.last_reviewed_at)
      `,
      [
        metadata.strategy_id,
        metadata.variant_id,
        ideaName,
        metadata.strategy_family,
        originalIdeaSummary(metadata),
        metadata.logic_summary,
        metadata.rule_summary,
        metadata.backbone_name,
        metadata.backbone_narrative,
        jsonb(metadata.backbone_rules),
        jsonb(metadata.backbone_tunables),
        jsonb(metadata.alpha_signature),
        alphaCore.policy_version,
        alphaCore.core_hash,
        jsonb(alphaCore.core_components),
        jsonb({ origin: "manual_frontend_upload", validation }),
        jsonb(metadata.filters, []),
        metadata.filter_rationale,
        jsonb([metadata.intended_asset], []),
        jsonb([metadata.intended_timeframe], []),
        metadata.initial_status,
        metadata.human_notes
      ]
    );
    await client.query(
      `
        INSERT INTO strategy_variant (
          variant_id, strategy_id, parent_variant_id, variant_name, strategy_name, strategy_family, intended_asset, intended_timeframe,
          mq5_cos_uri, mq5_sha256, parameter_manifest_json, alpha_signature_json,
          alpha_core_policy_version, alpha_core_hash, alpha_core_components_json, backbone_filter_manifest_json,
          broker_profile_json, data_policy_json, time_source, validation_json, change_rationale
        )
        VALUES ($1, $2, NULL, $3, $4, $5, $6, $7, $8, $9, $10::jsonb,
                $11::jsonb, $12, $13, $14::jsonb, $15::jsonb, $16::jsonb,
                $17::jsonb, $18, $19::jsonb, $20)
        ON CONFLICT (variant_id)
        DO UPDATE SET
          variant_name = EXCLUDED.variant_name,
          strategy_name = EXCLUDED.strategy_name,
          strategy_family = EXCLUDED.strategy_family,
          intended_asset = EXCLUDED.intended_asset,
          intended_timeframe = EXCLUDED.intended_timeframe,
          mq5_cos_uri = EXCLUDED.mq5_cos_uri,
          mq5_sha256 = EXCLUDED.mq5_sha256,
          parameter_manifest_json = EXCLUDED.parameter_manifest_json,
          alpha_signature_json = EXCLUDED.alpha_signature_json,
          alpha_core_policy_version = EXCLUDED.alpha_core_policy_version,
          alpha_core_hash = EXCLUDED.alpha_core_hash,
          alpha_core_components_json = EXCLUDED.alpha_core_components_json,
          backbone_filter_manifest_json = EXCLUDED.backbone_filter_manifest_json,
          broker_profile_json = EXCLUDED.broker_profile_json,
          data_policy_json = EXCLUDED.data_policy_json,
          time_source = EXCLUDED.time_source,
          validation_json = EXCLUDED.validation_json,
          change_rationale = EXCLUDED.change_rationale
      `,
      [
        metadata.variant_id,
        metadata.strategy_id,
        metadata.variant_name,
        metadata.strategy_name,
        metadata.strategy_family,
        metadata.intended_asset,
        metadata.intended_timeframe,
        upload.cos_uri,
        sourceHash,
        jsonb(metadata.parameter_manifest),
        jsonb(metadata.alpha_signature),
        alphaCore.policy_version,
        alphaCore.core_hash,
        jsonb(alphaCore.core_components),
        jsonb({
          backbone_name: metadata.backbone_name,
          backbone_rules: metadata.backbone_rules,
          backbone_tunables: metadata.backbone_tunables,
          filters: metadata.filters,
          filter_rationale: metadata.filter_rationale,
          alpha_signature: metadata.alpha_signature
        }),
        jsonb(metadata.broker_profile),
        jsonb(metadata.data_policy),
        metadata.time_source,
        jsonb({ ...validation, origin: "manual_frontend_upload", file_name: metadata.file_name, summary_generation: metadata.summary_generation }),
        "Manual frontend upload."
      ]
    );
    await client.query(
      `
        INSERT INTO artifact (artifact_id, strategy_id, variant_id, run_id, kind, uri, sha256, temporary)
        VALUES ($1, $2, $3, NULL, 'mq5_source', $4, $5, false)
        ON CONFLICT (artifact_id)
        DO UPDATE SET uri = EXCLUDED.uri, sha256 = EXCLUDED.sha256, temporary = EXCLUDED.temporary
      `,
      [artifactId, metadata.strategy_id, metadata.variant_id, upload.cos_uri, sourceHash]
    );
    await client.query(
      `
        INSERT INTO strategy_condition (
          condition_id, strategy_id, variant_id, asset, timeframe, status,
          default_parameters_json, filters_json, final_mq5_cos_uri, final_mq5_sha256, final_file_name, result_selected, result_status, result_source_verification_json, result_metadata_json, updated_at
        )
        VALUES ($1, $2, $3, $4, $5, 'stored_for_review', $6::jsonb, $7::jsonb, $8, $9, $10, true, $11, $12::jsonb, $13::jsonb, now())
        ON CONFLICT (strategy_id, asset, timeframe)
        DO UPDATE SET
          variant_id = EXCLUDED.variant_id,
          status = EXCLUDED.status,
          default_parameters_json = EXCLUDED.default_parameters_json,
          filters_json = EXCLUDED.filters_json,
          final_mq5_cos_uri = EXCLUDED.final_mq5_cos_uri,
          final_mq5_sha256 = EXCLUDED.final_mq5_sha256,
          final_file_name = EXCLUDED.final_file_name,
          result_selected=true,result_status=EXCLUDED.result_status,result_source_verification_json=EXCLUDED.result_source_verification_json,result_metadata_json=EXCLUDED.result_metadata_json,
          updated_at = now()
      `,
      [
        conditionId,
        metadata.strategy_id,
        metadata.variant_id,
        metadata.intended_asset,
        metadata.intended_timeframe,
        jsonb({ inputs: metadata.backbone_tunables, parameter_manifest: metadata.parameter_manifest }),
        jsonb(metadata.filters, []),
        upload.cos_uri,
        sourceHash,
        metadata.file_name,
        metadata.initial_status,
        jsonb(validation.source_readiness_attestation),
        jsonb({...metadata,validation})
      ]
    );
    await client.query(
      `
        INSERT INTO strategy_status_history (status_event_id, strategy_id, old_status, new_status, reason, approved_by)
        VALUES ($1, $2, NULL, $3, $4, $5)
        ON CONFLICT (status_event_id) DO NOTHING
      `,
      [statusEventId, metadata.strategy_id, metadata.initial_status, reason, approvedBy || null]
    );
    await client.query(
      `
        INSERT INTO workflow_event (event_id, strategy_id, variant_id, state, status, payload_json)
        VALUES ($1, $2, $3, 'operator.manual_strategy_upload', 'completed', $4::jsonb)
        ON CONFLICT (event_id)
        DO UPDATE SET payload_json = EXCLUDED.payload_json
      `,
      [workflowEventId, metadata.strategy_id, metadata.variant_id, jsonb({
        source_path: artifactPath(sourcePath),
        metadata_path: artifactPath(metadataPath),
        mq5_cos_uri: upload.cos_uri,
        mq5_sha256: sourceHash,
        initial_status: metadata.initial_status,
        requested_strategy_name: metadata.requested_strategy_name || metadata.strategy_name,
        strategy_name: metadata.strategy_name,
        strategy_name_renamed: Boolean(metadata.strategy_name_renamed),
        strategy_name_conflict: metadata.strategy_name_conflict || null,
        summary_generation: metadata.summary_generation,
        rule_summary: metadata.rule_summary,
        logic_summary: metadata.logic_summary,
        approved_by: approvedBy || null,
        remote_address: context.remote_address,
        user_agent: context.user_agent,
        validation
      })]
    );
    await client.query("COMMIT");
    return {
      strategy_recorded: true,
      variant_recorded: true,
      condition_id: conditionId,
      artifact_id: artifactId,
      status_event_id: statusEventId,
      workflow_event_id: workflowEventId
    };
  } catch (error) {
    try {
      await client.query("ROLLBACK");
    } catch {
      // ignore rollback failure
    }
    throw error;
  } finally {
    await client.end();
  }
}

async function operatorStrategyStatusDecision(strategyId, body, context) {
  if (body.condition_id) return operatorResultStatusDecision(strategyId,body,context);
  if (body.scope === "idea" && !["retired","rejected","candidate"].includes(String(body.new_status || body.status || ""))) throw validationError("Whole-idea actions are limited to explicit research stop or restart. Review an asset result by condition_id.");
  if (body.scope !== "idea") {
    const selectionClient = await dbClient();
    try {
      const selected = await selectionClient.query(`SELECT c.condition_id FROM strategy_condition c
        JOIN strategy s ON s.strategy_id=c.strategy_id WHERE c.strategy_id=$1 AND c.result_selected
          AND lower(s.strategy_family)<>'portfolio_ea'`,[strategyId]);
      if (selected.rowCount > 1) throw controlConflict("condition_id is required when a strategy has multiple asset results.");
      if (selected.rowCount === 1) return operatorResultStatusDecision(strategyId,{...body,condition_id:selected.rows[0].condition_id},context,true);
    } finally { await selectionClient.end(); }
  }
  const newStatus = String(body.new_status || body.status || "").trim();
  if (!portfolioStatusTargets.includes(newStatus)) {
    throw validationError(`Portfolio status must be one of: ${portfolioStatusTargets.join(", ")}.`);
  }
  const previousStatus = String(body.previous_status || body.old_status || "").trim();
  if (previousStatus && !portfolioStatusTargets.includes(previousStatus)) {
    throw validationError(`previous_status must be one of: ${portfolioStatusTargets.join(", ")}.`);
  }
  const reason = String(body.reason || "").trim();
  const approvedBy = String(body.approved_by || body.operator || "").trim();
  const source = String(body.source || "").trim() || null;
  if (!reason || reason.length < 5) throw validationError("reason is required for a human status decision.");
  if (!approvedBy) throw validationError("approved_by is required for a human status decision.");

  const client = await dbClient();
  try {
    await client.query("BEGIN");
    // Use the same lock order as portfolio creation/rebalancing so overlapping
    // memberships cannot race a portfolio status change.
    await lockPortfolioRebalanceMembership(client);
    const existing = await client.query("SELECT strategy_id, strategy_family, current_status, current_variant_id FROM strategy WHERE strategy_id = $1 FOR UPDATE", [strategyId]);
    const strategy = existing.rows[0];
    if (!strategy) throw validationError("strategy_id was not found.");
    if (previousStatus && previousStatus !== strategy.current_status) {
      const error = controlConflict("previous_status does not match current_status.");
      error.details = {
        strategy_id: strategyId,
        previous_status: previousStatus,
        current_status: strategy.current_status
      };
      throw error;
    }
    if (newStatus === "active") {
      const activeSourceResult = await client.query(
        `
          SELECT 1
          FROM strategy_variant sv
          LEFT JOIN artifact a ON a.strategy_id = sv.strategy_id AND (a.variant_id = sv.variant_id OR a.variant_id IS NULL) AND a.kind = 'mq5_source'
          WHERE sv.strategy_id = $1
            AND (sv.variant_id = $2 OR $2 IS NULL)
            AND (NULLIF(sv.mq5_cos_uri, '') IS NOT NULL OR a.artifact_id IS NOT NULL)
          LIMIT 1
        `,
        [strategyId, strategy.current_variant_id]
      );
      if (!activeSourceResult.rowCount) throw controlConflict("Cannot mark active before a canonical .mq5 source artifact exists.");
    }
    const updatedResult = await client.query(
      "UPDATE strategy SET current_status = $2, research_stopped = CASE WHEN $2 IN ('retired','rejected') THEN true WHEN $2='candidate' THEN false ELSE research_stopped END, updated_at = now(), last_reviewed_at = now() WHERE strategy_id = $1 RETURNING current_status, updated_at, last_reviewed_at",
      [strategyId, newStatus]
    );
    const updated = updatedResult.rows[0] || { current_status: newStatus, updated_at: null };
    if (["retired","rejected"].includes(newStatus)) await client.query(
      "UPDATE strategy_condition SET result_status=$2,last_reviewed_at=now(),updated_at=now() WHERE strategy_id=$1 AND result_selected",[strategyId,newStatus]);
    const conditionCascadeResult = newStatus === "rejected"
      ? { rows: await rejectOperatorStrategyConditions(client, strategyId) }
      : { rows: [] };
    let portfolioStatusSync = null;
    if (String(strategy.strategy_family || "").trim().toLowerCase() === "portfolio_ea") {
      portfolioStatusSync = await syncPortfolioComponentStatusesForPortfolio(client, strategyId, {
        activatePortfolioStrategyId: newStatus === "active" ? strategyId : null,
        reason: `Portfolio membership sync after ${strategyId} changed from ${strategy.current_status} to ${newStatus}.`,
        source: "operator_portfolio_status_decision",
        approvedBy
      });
    }
    const statusEventId = idFromParts("status", ["operator_status", strategyId, strategy.current_status, newStatus, nowIso()]);
    const workflowEventId = idFromParts("event", ["operator.strategy_status", strategyId, newStatus, statusEventId]);
    const statusHistoryResult = await client.query(
      `
        INSERT INTO strategy_status_history (status_event_id, strategy_id, old_status, new_status, reason, approved_by)
        VALUES ($1, $2, $3, $4, $5, $6)
        RETURNING created_at
      `,
      [statusEventId, strategyId, strategy.current_status, newStatus, reason, approvedBy]
    );
    await client.query(
      `
        INSERT INTO workflow_event (event_id, strategy_id, variant_id, state, status, payload_json)
        VALUES ($1, $2, $3, 'operator.strategy_status_decision', 'completed', $4::jsonb)
      `,
      [workflowEventId, strategyId, strategy.current_variant_id, jsonb({
        old_status: strategy.current_status,
        previous_status: previousStatus || null,
        new_status: newStatus,
        reason,
        approved_by: approvedBy,
        portfolio_acknowledged: body.portfolio_acknowledged === true,
        source,
        portfolio_status_sync: portfolioStatusSync,
        cascaded_condition_status_updates: conditionCascadeResult.rows.map((row) => ({
          condition_id: row.condition_id,
          variant_id: row.variant_id,
          asset: row.asset,
          timeframe: row.timeframe,
          old_status: row.old_status,
          new_status: "rejected"
        })),
        remote_address: context.remote_address,
        user_agent: context.user_agent
      })]
    );
    const monthlyReturnCorrelation = await recomputePortfolioMonthlyReturnCorrelations(client, strategyId);
    await client.query("COMMIT");
    const updatedAt = normalizeIsoUtc(updated.updated_at, nowIso());
    const statusChangedAt = normalizeIsoUtc(statusHistoryResult.rows[0]?.created_at, updatedAt);
    let portfolioReadinessSummary = { updated: false, reason: "not_attempted" };
    try {
      portfolioReadinessSummary = markPortfolioReadinessSummaryStatusChange({
        strategyId,
        newStatus,
        changedAt: statusChangedAt,
        statusEventId
      });
    } catch (error) {
      portfolioReadinessSummary = {
        updated: false,
        reason: "update_failed",
        error: sanitizeText(error instanceof Error ? error.message : String(error))
      };
    }
    const shouldQueuePortfolioEvidenceRefresh = ["under_review", "watchlist", "standby", "active"].includes(newStatus);
    const portfolioEvidenceRefresh = shouldQueuePortfolioEvidenceRefresh
      ? enqueuePortfolioEvidenceRefresh({
          strategyId,
          variantId: strategy.current_variant_id,
          status: newStatus,
          triggeredBy: "operator_strategy_status_decision",
          reason: `Strategy was marked ${newStatus} from the portfolio insight dialog.`,
          priority: newStatus === "active" ? "high" : "normal",
          requestedBy: approvedBy
        })
      : { scheduled: false, reason: "new_status_does_not_require_portfolio_evidence_refresh", status: newStatus };
    return {
      strategy_id: strategyId,
      old_status: strategy.current_status,
      previous_status: strategy.current_status,
      new_status: newStatus,
      status: updated.current_status || newStatus,
      current_status: updated.current_status || newStatus,
      updated_at: updatedAt,
      status_changed_at: statusChangedAt,
      approved_by: approvedBy,
      status_event_id: statusEventId,
      workflow_event_id: workflowEventId,
      portfolio_readiness_summary: portfolioReadinessSummary,
      portfolio_evidence_refresh: portfolioEvidenceRefresh,
      portfolio_status_sync: portfolioStatusSync,
      monthly_return_correlation: monthlyReturnCorrelation,
      status_policy: strategyStatusPolicy()
    };
  } catch (error) {
    try {
      await client.query("ROLLBACK");
    } catch {
      // ignore rollback failure
    }
    throw error;
  } finally {
    await client.end();
  }
}

async function operatorResultStatusDecision(strategyId, body, context, legacy = false) {
  const newStatus = String(body.new_status || body.status || "").trim();
  if (!["under_review","active","standby","watchlist","retired","rejected"].includes(newStatus)) throw validationError("Invalid asset result status.");
  if (String(body.reason || "").trim().length<5 || !String(body.approved_by || "").trim()) throw validationError("reason and approved_by are required.");
  if (!legacy && (!body.previous_status || !body.expected_source_sha256 || !body.variant_id)) {
    throw validationError("Asset decisions require previous_status, variant_id and expected_source_sha256.");
  }
  const client = await dbClient();
  let condition;
  let changedAt;
  let ideaStatus;
  try {
    await client.query("BEGIN");
    // Portfolio sync locks results before their parent strategies. Serialize
    // result decisions before taking the parent lock to avoid the reverse order.
    await lockPortfolioRebalanceMembership(client);
    const parent=await client.query("SELECT strategy_id,research_stopped FROM strategy WHERE strategy_id=$1 FOR UPDATE",[strategyId]);
    if (parent.rows[0]?.research_stopped && !["retired","rejected"].includes(newStatus)) throw controlConflict("Restart the explicitly stopped idea before reopening its asset results.");
    condition = await resolveResultCondition(client,{strategy_id:strategyId,condition_id:body.condition_id,required:true});
    if (!condition.result_selected || condition.status!=="stored_for_review") throw controlConflict("The requested condition is not a selected validated result.");
    if ((body.previous_status && condition.result_status!==body.previous_status)
      || (body.variant_id && condition.variant_id!==body.variant_id)
      || (body.expected_source_sha256 && condition.final_mq5_sha256!==body.expected_source_sha256)) throw controlConflict("Asset result changed; reload its evidence before deciding.");
    if (newStatus==="active" && (!condition.final_mq5_cos_uri || condition.result_source_verification_json?.approved!==true
      || condition.result_source_verification_json.source_sha256!==condition.final_mq5_sha256)) throw controlConflict("Activation requires the exact verified result source.");
    const update = await client.query("UPDATE strategy_condition SET result_status=$2,last_reviewed_at=now(),updated_at=now() WHERE condition_id=$1 RETURNING updated_at",[condition.condition_id,newStatus]);
    changedAt=normalizeIsoUtc(update.rows[0].updated_at,nowIso());
    await client.query(`UPDATE strategy SET current_status=COALESCE((SELECT result_status FROM strategy_condition
      WHERE strategy_id=$1 AND result_selected AND result_status NOT IN ('rejected','retired')
      ORDER BY CASE result_status WHEN 'active' THEN 0 WHEN 'standby' THEN 1 WHEN 'under_review' THEN 2 ELSE 3 END LIMIT 1),
      CASE WHEN EXISTS(SELECT 1 FROM strategy_condition WHERE strategy_id=$1 AND status IN ('broad_candidate','broad_approved','optimized_passed','forward_passed'))
        THEN 'candidate' ELSE $2 END),last_reviewed_at=now(),updated_at=now()
      WHERE strategy_id=$1 AND NOT research_stopped`,[strategyId,newStatus]);
    await client.query(`INSERT INTO workflow_event(event_id,strategy_id,variant_id,state,status,payload_json)
      VALUES($1,$2,$3,'operator.asset_result_status_decision','completed',$4::jsonb)`,
      [idFromParts("event",["asset_status",condition.condition_id,changedAt]),strategyId,condition.variant_id,jsonb({
        condition_id:condition.condition_id,old_status:condition.result_status,new_status:newStatus,
        source_sha256:condition.final_mq5_sha256,reason:body.reason,approved_by:body.approved_by,scope:"condition",
        remote_address:context.remote_address })]);
    ideaStatus=(await client.query("SELECT current_status FROM strategy WHERE strategy_id=$1",[strategyId])).rows[0].current_status;
    await recomputePortfolioMonthlyReturnCorrelations(client,strategyId);
    await client.query("COMMIT");
  } catch (error) { await client.query("ROLLBACK").catch(()=>{}); throw error; }
  finally { await client.end(); }
  const refresh = ["under_review","watchlist","standby","active"].includes(newStatus)
    ? enqueuePortfolioEvidenceRefresh({strategyId,variantId:condition.variant_id,conditionId:condition.condition_id,
        sourceSha256:condition.final_mq5_sha256,status:newStatus,symbol:condition.asset,timeframe:condition.timeframe,
        sourcePath:conditionArtifactPaths(localWorkRoot,strategyId,condition.variant_id,condition.condition_id,condition.final_mq5_sha256).source,
        mq5CosUri:condition.final_mq5_cos_uri,requestedBy:body.approved_by})
    : {scheduled:false,reason:"status_not_portfolio_visible"};
  return {strategy_id:strategyId,condition_id:condition.condition_id,result_key:assetResultKey(strategyId,condition.condition_id),
    variant_id:condition.variant_id,old_status:condition.result_status,previous_status:condition.result_status,
    new_status:newStatus,status:newStatus,current_status:newStatus,updated_at:changedAt,status_changed_at:changedAt,
    idea_status:ideaStatus,source_sha256:condition.final_mq5_sha256,portfolio_evidence_refresh:refresh};
}

function defaultControlState() {
  return {
    mode: "running",
    power_state: "on",
    reason: "Default state. Autonomous agent is on.",
    current_focus: "",
    updated_at: nowIso(),
    updated_by: "system",
    boot_id: `agent_boot_${dateStamp()}`
  };
}

function controlPath() {
  return join(localWorkRoot, "control", "agent_state.json");
}

function readControlState() {
  return normalizeControlState({
    ...defaultControlState(),
    ...readJsonFile(controlPath(), {})
  });
}

function normalizeControlState(raw) {
  const state = { ...raw };
  if (state.mode === "stopped") state.mode = "off";
  if (!["running", "paused", "off"].includes(state.mode)) state.mode = defaultControlState().mode;
  state.power_state = state.mode === "off" ? "off" : "on";
  state.reason = String(state.reason || "");
  state.current_focus = String(state.current_focus || "");
  state.updated_at = normalizeIsoUtc(state.updated_at, nowIso());
  state.updated_by = String(state.updated_by || "system");
  state.boot_id = String(state.boot_id || `agent_boot_${dateStamp()}`);
  delete state.last_action;
  delete state.restarted_at;
  delete state.stop_after_current_item;
  delete state.run_after;
  return state;
}

function autonomousHeartbeatPath() {
  return join(localWorkRoot, "control", "autonomous_loop_heartbeat.json");
}

function autonomousStatePath() {
  return join(localWorkRoot, "control", "autonomous_loop_state.json");
}

function readAutonomousHeartbeat() {
  return readJsonFile(autonomousHeartbeatPath(), null);
}

function readAutonomousState() {
  return readJsonFile(autonomousStatePath(), { current_day: dateStamp(), daily_counts: {}, total_cycles: 0 });
}

function readCurrentWorkItem() {
  return readJsonFile(currentWorkItemPath, null);
}

function readToolProgress() {
  return readJsonFile(toolProgressPath, null);
}

function readLatestOperatorSummary() {
  return readJsonFile(latestOperatorSummaryPath, null);
}

function readAgentHealthSummary() {
  return readJsonFile(agentHealthSummaryPath, null);
}

function readPortfolioReadinessSummary() {
  return readJsonFile(portfolioReadinessSummaryPath, null);
}

function markPortfolioReadinessSummaryStatusChange({ strategyId, newStatus, changedAt, statusEventId }) {
  const summary = readPortfolioReadinessSummary();
  if (!summary || typeof summary !== "object") return { updated: false, reason: "summary_missing" };
  const strategies = Array.isArray(summary?.data?.strategies) ? summary.data.strategies : [];
  let matched = false;
  for (const strategy of strategies) {
    if (String(strategy?.strategy_id || "") !== strategyId) continue;
    strategy.current_status = newStatus;
    strategy.status_changed_at = changedAt;
    matched = true;
  }
  summary.status_cache_adjusted_at = nowIso();
  summary.status_cache_adjustment = {
    strategy_id: strategyId,
    current_status: newStatus,
    status_changed_at: changedAt,
    status_event_id: statusEventId,
    matched
  };
  summary.stale_after_status_change = true;
  summary.stale_reason = "strategy_status_changed_after_portfolio_readiness_refresh";
  writeJson(portfolioReadinessSummaryPath, summary);
  return { updated: true, matched };
}

async function operatorPortfolioDeletion(strategyId, body, context) {
  const client = await dbClient();
  let result;
  try {
    result = await deletePortfolio(client, strategyId, body, {
      context, activeActions: portfolio => activePortfolioDeletionActions(agentQueueDir(), portfolio)
    });
  } finally {
    await client.end();
  }
  // Gallery/pipeline rows are read from PostgreSQL. Invalidate the separate
  // readiness snapshot so it cannot continue to advertise the removed product.
  try {
    rmSync(portfolioReadinessSummaryPath, { force: true });
    result.portfolio_readiness_summary = { invalidated: true };
  } catch (error) {
    result.portfolio_readiness_summary = { invalidated: false, error: sanitizeText(error.message) };
  }
  return result;
}

function autonomousHeartbeatLooksHealthy(heartbeat = readAutonomousHeartbeat(), maxAgeMs = 5 * 60 * 1000, options = {}) {
  const checkedAt = Date.parse(heartbeat?.checked_at || "");
  if (!Number.isFinite(checkedAt) || Date.now() - checkedAt > maxAgeMs) return false;
  const heartbeatPid = Number(heartbeat?.pid);
  if (!Number.isFinite(heartbeatPid)) return false;
  const status = String(heartbeat?.status || "").toLowerCase();
  const phase = String(heartbeat?.phase || "").toLowerCase();
  if (["failed", "fatal", "off", "stopped"].includes(status)) return false;
  if (["fatal", "off", "stopped", "starting"].includes(phase)) return false;
  if (options.check_pid === false) return true;
  return processIsAlive(heartbeatPid);
}

function autonomousMaxCyclesPerDay() {
  const value = Number(process.env.TIRO_AUTONOMOUS_MAX_CYCLES_PER_DAY || 300);
  return Number.isFinite(value) && value > 0 ? Math.trunc(value) : null;
}

function normalizedAgent(control = readControlState(), resources = null, snapshotAt = nowIso()) {
  const heartbeat = readAutonomousHeartbeat();
  const currentWorkItem = readCurrentWorkItem();
  const toolProgress = readToolProgress();
  const latestSummary = readLatestOperatorSummary();
  const loopRunning = resources?.process_summary?.running?.tiro_autonomous_loop ?? null;
  const heartbeatMs = heartbeat?.checked_at ? Date.parse(heartbeat.checked_at) : NaN;
  const heartbeatAgeSeconds = Number.isNaN(heartbeatMs) ? null : Math.max(0, Math.round((Date.now() - heartbeatMs) / 1000));
  const heartbeatFresh = heartbeatAgeSeconds !== null ? heartbeatAgeSeconds < 5 * 60 : false;
  const toolProgressMs = Date.parse(toolProgress?.updated_at || "");
  const activeToolEvidence = toolProgress?.status === "running"
    && Number.isFinite(toolProgressMs)
    && Date.now() - toolProgressMs < 2 * 60 * 1000
    && processIsAlive(Number(heartbeat?.pid));
  const heartbeatPidCheck = resources === null;
  const healthyLoopEvidence = loopRunning === false
    ? false
    : loopRunning || activeToolEvidence || autonomousHeartbeatLooksHealthy(heartbeat, 5 * 60 * 1000, { check_pid: heartbeatPidCheck });
  const mode = normalizeShortStatus(control.mode, "unknown");
  const currentTask = currentWorkItem?.status === "in_progress"
    ? `${currentWorkItem.kind || "work item"}: ${currentWorkItem.step || "in progress"}`
    : heartbeat?.message
    ? heartbeat.message
    : loopRunning
      ? "Autonomous loop is running."
      : mode === "off"
        ? "Autonomous agent is off."
        : "Autonomous loop is not running.";
  return {
    mode,
    power_state: control.power_state || (mode === "off" ? "off" : "on"),
    current_focus: String(control.current_focus || ""),
    current_task: currentTask,
    reason: String(control.reason || ""),
    snapshot_at: normalizeIsoUtc(snapshotAt, nowIso()),
    updated_at: normalizeIsoUtc(control.updated_at, nowIso()),
    status_updated_at: normalizeIsoUtc(control.updated_at, nowIso()),
    heartbeat_at: normalizeIsoUtc(heartbeat?.checked_at, null),
    heartbeat_age_seconds: heartbeatAgeSeconds,
    heartbeat_phase: heartbeat?.phase || null,
    current_work_item: currentWorkItem,
    tool_progress: toolProgress,
    latest_operator_summary: latestSummary,
    status: mode === "off" ? "off" : healthyLoopEvidence || heartbeatFresh && loopRunning !== false ? "healthy" : loopRunning === false ? "degraded" : "unknown"
  };
}

function normalizedProgress() {
  const state = readAutonomousState();
  const maxCycles = autonomousMaxCyclesPerDay();
  const day = dateStamp();
  const isoDay = `${day.slice(0, 4)}-${day.slice(4, 6)}-${day.slice(6, 8)}`;
  const done = Number(state.daily_counts?.[isoDay] ?? state.daily_counts?.[day] ?? 0);
  const total = maxCycles || Math.max(done, 1);
  const percent = total ? Math.max(0, Math.min(100, Math.round(100 * done / total))) : null;
  return {
    summary: maxCycles ? `${done} of ${maxCycles} daily cycles reserved` : `${done} cycles reserved today`,
    items_done: done,
    items_total: maxCycles,
    percent
  };
}

function operatorAttention({ control, resources, database, inbox_counts, current_work_item, tool_progress, health_summary, portfolio_summary }) {
  const items = [];
  const correctionCount = Number(inbox_counts?.corrections || 0);
  const ideaCount = Number(inbox_counts?.strategy_ideas || 0);
  if (correctionCount > 0 || ideaCount > 0) {
    items.push({
      severity: correctionCount > 0 ? "warn" : "info",
      title: "Inbox needs review",
      detail: `${correctionCount} corrections and ${ideaCount} strategy ideas are open`,
      action: "review_inbox"
    });
  }
  if (database && !database.ok) {
    items.push({
      severity: "error",
      title: "Database unavailable",
      detail: database.error || "PostgreSQL status check failed",
      action: "check_database"
    });
  }
  const workItemUpdatedMs = Date.parse(current_work_item?.updated_at || "");
  const workItemAgeSeconds = Number.isFinite(workItemUpdatedMs)
    ? Math.max(0, Math.round((Date.now() - workItemUpdatedMs) / 1000))
    : null;
  if (current_work_item?.status === "failed") {
    items.push({
      severity: "error",
      title: "Serial work item failed",
      detail: `${current_work_item.kind || "work item"} failed: ${sanitizeText(current_work_item.error || "").slice(0, 160)}`,
      action: "review_agent_summary"
    });
  } else if (current_work_item?.status === "in_progress" && workItemAgeSeconds !== null && workItemAgeSeconds > 2 * 60 * 60) {
    items.push({
      severity: "warn",
      title: "Serial work item is stale",
      detail: `${current_work_item.kind || "work item"} has not updated for ${Math.round(workItemAgeSeconds / 60)} minutes.`,
      action: "review_agent_status"
    });
  }
  const toolProgressUpdatedMs = Date.parse(tool_progress?.updated_at || "");
  const toolProgressAgeSeconds = Number.isFinite(toolProgressUpdatedMs)
    ? Math.max(0, Math.round((Date.now() - toolProgressUpdatedMs) / 1000))
    : null;
  if (tool_progress?.status === "running" && toolProgressAgeSeconds !== null && toolProgressAgeSeconds > 30 * 60) {
    items.push({
      severity: "warn",
      title: "Tool progress is stale",
      detail: `${tool_progress.tool_name || "tool"} has not updated for ${Math.round(toolProgressAgeSeconds / 60)} minutes.`,
      action: "review_agent_status"
    });
  }
  if (Number(health_summary?.data?.issue_count || 0) > 0) {
    items.push({
      severity: health_summary?.data?.issues?.some?.((issue) => issue.severity === "error") ? "error" : "warn",
      title: "Agent health audit has issues",
      detail: `${health_summary.data.issue_count} health issue(s) reported.`,
      action: "review_health_audit"
    });
  }
  if (Number(portfolio_summary?.data?.issue_count || 0) > 0) {
    items.push({
      severity: "info",
      title: "Portfolio readiness has gaps",
      detail: `${portfolio_summary.data.issue_count} portfolio readiness issue(s) reported.`,
      action: "review_portfolio_readiness"
    });
  }
  if (control?.mode === "off") {
    items.push({
      severity: "info",
      title: "Agent is off",
      detail: "The autonomous agent was turned off by the operator.",
      action: "turn_on_agent"
    });
  } else if (control?.mode !== "running") {
    items.push({
      severity: "warn",
      title: "Agent is paused",
      detail: `Control mode is ${control?.mode || "unknown"}`,
      action: "update_control"
    });
  }
  if (control?.mode !== "off" && resources?.process_summary?.running?.tiro_autonomous_loop === false && !autonomousHeartbeatLooksHealthy()) {
    items.push({
      severity: "error",
      title: "Autonomous loop is offline",
      detail: "No Tiro autonomous loop process is running.",
      action: "review_agent_control"
    });
  }
  if (resources?.process_summary?.running?.openclaw_gateway === false) {
    items.push({
      severity: "error",
      title: "Gateway is offline",
      detail: "No OpenClaw gateway process is running.",
      action: "review_gateway"
    });
  }
  const memoryHigh = resources?.memory?.used_pct >= 85;
  if (memoryHigh) {
    items.push({
      severity: "warn",
      title: "RAM usage is high",
      detail: `RAM used is ${Math.round(resources.memory.used_pct)}%.`,
      action: "review_resources"
    });
  }
  for (const recommendation of resources?.recommendations || []) {
    const detail = String(recommendation);
    if (memoryHigh && detail.toLowerCase().startsWith("ram usage is high")) continue;
    items.push({
      severity: "warn",
      title: "Resource recommendation",
      detail,
      action: "review_resources"
    });
  }
  return items;
}

function lightweightStatus() {
  const generatedAt = nowIso();
  const controlState = readControlState();
  const counts = inboxCounts();
  const totalCounts = inboxCounts({ openOnly: false });
  // Keep the frontend heartbeat route strictly in-process. A fresh resource
  // snapshot shells out to Windows utilities and can block the Node event loop
  // for several command timeouts when a small CVM is under MT5 load. Reuse a
  // recent snapshot when one exists; normalizedAgent() falls back to the
  // heartbeat PID when it does not.
  const resources = cachedResourceStatus(Math.max(resourceStatusCacheMs, 5 * 60 * 1000));
  return {
    ok: true,
    generated_at: generatedAt,
    updated_at: generatedAt,
    snapshot_at: generatedAt,
    server_time: serverClock(new Date(generatedAt)),
    lightweight: true,
    agent: normalizedAgent(controlState, resources, generatedAt),
    progress: normalizedProgress(),
    serial_workflow: {
      current_work_item: readCurrentWorkItem(),
      tool_progress: readToolProgress(),
      latest_operator_summary: readLatestOperatorSummary(),
      health_summary: readAgentHealthSummary(),
      portfolio_readiness_summary: readPortfolioReadinessSummary()
    },
    control: {
      state: controlState,
      inbox_counts: counts,
      inbox_total_counts: totalCounts
    }
  };
}

function applyControlAction(current, body) {
  const action = String(body.action || "");
  if (!["turn_on", "pause", "continue", "turn_off"].includes(action)) {
    throw validationError("action must be one of turn_on, pause, continue, turn_off.");
  }
  assertControlTransition(normalizeControlState(current), action);
  const now = nowIso();
  const next = normalizeControlState({ ...current });
  const suppliedReason = String(body.reason || "").trim().slice(0, 500);
  if (action === "turn_on") {
    next.mode = "running";
    next.power_state = "on";
    next.reason = suppliedReason || "Operator turned the agent on for a fresh work session.";
    next.current_focus = "fresh_agent_session";
    next.boot_id = `agent_boot_${dateStamp()}_${sha256Text(now).slice(0, 8)}`;
    next.fresh_start_requested_at = now;
    next.shutdown_requested_at = null;
    next.paused_at = null;
  } else if (action === "continue") {
    next.mode = "running";
    next.power_state = "on";
    next.reason = suppliedReason || "Operator continued the paused agent session.";
    next.continued_at = now;
    next.shutdown_requested_at = null;
    next.paused_at = null;
  } else if (action === "pause") {
    next.mode = "paused";
    next.power_state = "on";
    next.reason = suppliedReason || "Operator requested a pause after the current task.";
    next.paused_at = now;
  } else if (action === "turn_off") {
    next.mode = "off";
    next.power_state = "off";
    next.reason = suppliedReason || "Operator turned the agent off.";
    next.current_focus = "";
    next.shutdown_requested_at = now;
  }
  if (body.current_focus) next.current_focus = String(body.current_focus).slice(0, 200);
  next.updated_by = "management_api";
  next.updated_at = now;
  return { action, state: next };
}

function assertControlTransition(current, action) {
  const mode = current.mode;
  const allowed = {
    running: ["pause", "turn_off"],
    paused: ["continue", "turn_off"],
    off: ["turn_on"]
  };
  if (!allowed[mode]?.includes(action)) {
    throw controlConflict(`Invalid agent control transition: cannot ${action} while mode is ${mode}.`);
  }
}

function allowedControlActions(state) {
  const mode = normalizeControlState(state).mode;
  return {
    running: ["pause", "turn_off"],
    paused: ["continue", "turn_off"],
    off: ["turn_on"]
  }[mode] || [];
}

function writeControlState(action, state, body, caller = {}) {
  writeJson(controlPath(), state);
  const historyPath = join(localWorkRoot, "control", "control_history.jsonl");
  appendJsonLine(historyPath, {
    event_id: `control_${state.mode}_${sha256Text(`${state.updated_at}:${body.reason || ""}`).slice(0, 12)}`,
    action,
    reason: body.reason || state.reason || "",
    current_focus: body.current_focus || state.current_focus || "",
    mode: state.mode,
    power_state: state.power_state,
    caller: caller && typeof caller === "object" ? caller : {},
    state,
    created_at: state.updated_at
  });
  return historyPath;
}

function controlResponse(state, extras = {}) {
  const mode = normalizeShortStatus(state.mode, "unknown");
  const action = extras.action || state.action || mode;
  return {
    mode,
    action,
    power_state: state.power_state || (mode === "off" ? "off" : "on"),
    reason: String(state.reason || ""),
    current_focus: String(state.current_focus || ""),
    updated_at: normalizeIsoUtc(state.updated_at, nowIso()),
    boot_id: state.boot_id || null,
    allowed_actions: allowedControlActions(state),
    status: extras.status || mode,
    message: extras.message || `Agent control mode is ${mode}.`,
    ...extras
  };
}

function currentControlProcessEffect(state) {
  const effect = readJsonFile(controlEffectsPath, null);
  if (!effect || typeof effect !== "object") return null;
  if (!effect.state_updated_at) return null;
  if (normalizeIsoUtc(effect.state_updated_at, null) !== normalizeIsoUtc(state.updated_at, null)) return null;
  if (effect.mode && normalizeShortStatus(effect.mode, "") !== normalizeShortStatus(state.mode, "")) return null;
  return effect;
}

function inboxDir(kind) {
  return join(localWorkRoot, "operator_inbox", kind);
}

function agentQueueDir() {
  return join(localWorkRoot, "agent_queue");
}

function artifactPath(path) {
  const resolved = resolve(path);
  const relativeToWorkspace = relative(workspaceRoot, resolved);
  if (relativeToWorkspace && !relativeToWorkspace.startsWith("..") && !relativeToWorkspace.includes(":")) {
    return relativeToWorkspace;
  }
  return resolved;
}

const openInboxStatuses = new Set(["new", "open", "queued", "in_progress", "testing", "failed", "needs_clarification"]);

function inboxItemIsOpen(item) {
  return openInboxStatuses.has(normalizeInboxStatus(item.agent_status || item.status));
}

function inboxCounts({ openOnly = true } = {}) {
  const roots = {
    strategy_ideas: inboxDir("strategy_ideas"),
    corrections: inboxDir("corrections")
  };
  return Object.fromEntries(
    Object.entries(roots).map(([name, path]) => [
      name,
      existsSync(path)
        ? readdirSync(path, { withFileTypes: true })
          .filter((entry) => entry.isFile() && entry.name.endsWith(".json"))
          .map((entry) => readJsonFile(join(path, entry.name), {}))
          .filter((item) => !openOnly || inboxItemIsOpen(item))
          .length
        : 0
    ])
  );
}

function latestInboxItems(kind, limit = 20) {
  const dir = inboxDir(kind);
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true })
    .filter((entry) => entry.isFile() && entry.name.endsWith(".json"))
    .map((entry) => {
      const path = join(dir, entry.name);
      const stats = statSync(path);
      const item = readJsonFile(path, {});
      return {
        id: item.id || entry.name.replace(/\.json$/i, ""),
        title: item.title || item.summary || "",
        priority: item.priority || "normal",
        status: item.status || "new",
        agent_status: item.agent_status || item.status || "new",
        agent_action_id: item.agent_action_id || null,
        agent_response_path: item.agent_response_path || null,
        research_plan: item.research_plan || null,
        strategy_status: item.strategy_status || null,
        created_at: item.created_at || stats.mtime.toISOString(),
        updated_at: item.updated_at || item.created_at || stats.mtime.toISOString(),
        kind,
        type: kind,
        summary: item.summary || item.thesis || item.correction || item.correction_text || item.notes || item.context || item.mistake_context || ""
      };
    })
    .sort((a, b) => b.created_at.localeCompare(a.created_at))
    .slice(0, limit);
}

function normalizeInboxType(kind) {
  if (kind === "strategy_ideas") return "strategy_idea";
  if (kind === "corrections") return "correction";
  return String(kind || "item");
}

function normalizeInboxStatus(status) {
  const value = String(status || "open").toLowerCase();
  if (value === "new") return "open";
  if (["queued", "in_progress", "reflected", "testing", "tested", "applied", "failed", "needs_clarification"].includes(value)) return value;
  if (["open", "closed", "done", "archived"].includes(value)) return value;
  return value || "open";
}

function normalizeInboxItem(item) {
  return {
    id: item.id || null,
    item_id: item.id || null,
    created_at: normalizeIsoUtc(item.created_at, nowIso()),
    type: normalizeInboxType(item.kind || item.type),
    priority: String(item.priority || "normal"),
    status: normalizeInboxStatus(item.status),
    agent_status: normalizeInboxStatus(item.agent_status || item.status),
    agent_action_id: item.agent_action_id || null,
    agent_response_path: item.agent_response_path || null,
    research_plan: item.research_plan || null,
    strategy_status: item.strategy_status || null,
    title: String(item.title || "Untitled"),
    summary: sanitizeText(item.summary || item.thesis || item.correction || item.correction_text || item.notes || item.context || item.mistake_context || item.title || "")
  };
}

function normalizedInbox(limit = 20) {
  return [
    ...latestInboxItems("corrections", limit),
    ...latestInboxItems("strategy_ideas", limit)
  ]
    .map((item) => normalizeInboxItem(item))
    .sort((a, b) => b.created_at.localeCompare(a.created_at))
    .slice(0, limit);
}

function writeStrategyIdeaInboxItem(body) {
  const title = String(body.title || "").trim();
  const thesis = String(body.thesis || "").trim();
  const notes = String(body.notes || "").trim();
  const priority = String(body.priority || "normal").trim() || "normal";
  if (!title) throw validationError("title is required.");
  if (!thesis) throw validationError("thesis is required.");

  const identity = {
    title,
    priority,
    thesis,
    notes
  };
  const payload = {
    id: safeId(`strategy_ideas_${Date.now()}_${sha256Text(JSON.stringify(identity)).slice(0, 10)}`),
    kind: "strategy_ideas",
    status: "queued",
    agent_status: "queued",
    agent_action_required: true,
    title: title.slice(0, 200),
    priority: priority.slice(0, 40),
    source: "management_api",
    created_at: nowIso(),
    updated_at: nowIso(),
    thesis: thesis.slice(0, 4000),
    notes: notes.slice(0, 4000)
  };

  const dir = inboxDir("strategy_ideas");
  ensureDir(dir);
  const jsonPath = join(dir, `${payload.id}.json`);
  const mdPath = join(dir, `${payload.id}.md`);
  writeJson(jsonPath, payload);
  const markdown = [`# ${payload.title}`, "", `Priority: ${payload.priority}`, "", "## Thesis", payload.thesis, "", "## Notes", payload.notes || "", ""].join("\n");
  writeFileSync(mdPath, markdown, "utf8");
  const action = enqueueStrategyIdeaAction(payload, jsonPath, mdPath);
  payload.agent_action_id = action.id;
  payload.agent_action_path = artifactPath(action.path);
  writeJson(jsonPath, payload);
  appendJsonLine(join(localWorkRoot, "operator_inbox", "inbox_history.jsonl"), {
    event_id: `inbox_${payload.id}`,
    kind: payload.kind,
    id: payload.id,
    agent_action_id: action.id,
    created_at: payload.created_at,
    source: "management_api"
  });
  return { item: payload, json_path: jsonPath, markdown_path: mdPath, agent_action: action.record, agent_action_path: action.path };
}

function enqueueStrategyIdeaAction(item, jsonPath, markdownPath) {
  const kind = "strategy_ideas";
  const intent = "strategy_idea_research";
  const id = safeId(`agent_action_${Date.now()}_${item.id}`);
  const record = {
    id,
    intent,
    kind,
    status: "queued",
    priority: item.priority || "normal",
    title: item.title,
    inbox_id: item.id,
    inbox_json_path: artifactPath(jsonPath),
    inbox_markdown_path: artifactPath(markdownPath),
    source: item.source || "management_api",
    requested_at: item.created_at || nowIso(),
    created_at: nowIso(),
    updated_at: nowIso(),
    payload: item
  };
  const dir = agentQueueDir();
  ensureDir(dir);
  const path = join(dir, `${id}.json`);
  writeJson(path, record);
  appendJsonLine(join(dir, "queue_history.jsonl"), {
    event_id: `agent_queue_${id}`,
    action_id: id,
    inbox_id: item.id,
    kind,
    intent,
    status: "queued",
    created_at: record.created_at
  });
  return { id, record, path };
}

function enqueuePortfolioEvidenceRefresh({
  strategyId,
  variantId,
  conditionId = null,
  sourceSha256 = "",
  strategyName = "",
  status = "",
  symbol = "",
  timeframe = "",
  sourcePath = "",
  triggeredBy = "management_api",
  reason = "Portfolio-visible strategy needs performance evidence.",
  priority = "normal",
  requestedBy = "",
  mq5CosUri = "",
  dedupeRecentHours = 0
}) {
  const cleanStrategyId = String(strategyId || "").trim();
  const cleanVariantId = String(variantId || "").trim();
  if (!cleanStrategyId || !cleanVariantId) {
    return { scheduled: false, reason: "strategy_id_and_variant_id_required" };
  }
  if (status === "retired" || status === "rejected" || status === "candidate") {
    return { scheduled: false, reason: "status_not_portfolio_visible", status };
  }

  const existing = existingPortfolioEvidenceAction(cleanStrategyId, cleanVariantId, conditionId);
  if (existing) {
    return {
      scheduled: false,
      reason: "portfolio_evidence_refresh_already_queued",
      action_id: existing.id,
      agent_action_path: artifactPath(existing.path),
      status: existing.status
    };
  }
  const recent = Number(dedupeRecentHours) > 0
    ? recentPortfolioEvidenceAction(cleanStrategyId, cleanVariantId, Number(dedupeRecentHours),conditionId)
    : null;
  if (recent) {
    return {
      scheduled: false,
      reason: "portfolio_evidence_refresh_recently_attempted",
      action_id: recent.id,
      agent_action_path: artifactPath(recent.path),
      status: recent.status,
      last_attempt_at: recent.last_attempt_at
    };
  }

  const id = safeId(`portfolio_evidence_${Date.now()}_${cleanStrategyId}_${conditionId || cleanVariantId}`);
  const record = {
    id,
    intent: "portfolio_evidence_refresh",
    kind: "portfolio_evidence_refresh",
    status: "queued",
    priority,
    title: `Portfolio evidence refresh for ${strategyName || cleanStrategyId}`,
    strategy_id: cleanStrategyId,
    variant_id: cleanVariantId,
    condition_id: conditionId,
    source: "management_api",
    requested_at: nowIso(),
    created_at: nowIso(),
    updated_at: nowIso(),
    payload: compactObject({
      condition_id:conditionId,
      source_sha256:sourceSha256 || null,
      strategy_id: cleanStrategyId,
      variant_id: cleanVariantId,
      strategy_name: strategyName || cleanStrategyId,
      lifecycle_status: status || null,
      symbol: symbol || null,
      timeframe: timeframe || null,
      source_path: sourcePath ? artifactPath(sourcePath) : null,
      mq5_cos_uri: mq5CosUri || null,
      triggered_by: triggeredBy,
      reason,
      requested_by: requestedBy || null
    })
  };
  const dir = agentQueueDir();
  ensureDir(dir);
  const path = join(dir, `${id}.json`);
  writeJson(path, record);
  appendJsonLine(join(dir, "queue_history.jsonl"), {
    event_id: `agent_queue_${id}`,
    action_id: id,
    kind: record.kind,
    intent: record.intent,
    status: "queued",
    strategy_id: cleanStrategyId,
    variant_id: cleanVariantId,
    created_at: record.created_at
  });
  return {
    scheduled: true,
    action_id: id,
    agent_action_path: artifactPath(path),
    intent: record.intent,
    priority,
    reason
  };
}

function portfolioEaComponentInput(component, index) {
  const strategyId = String(component?.strategy_id || component?.strategyId || "").trim();
  if (!strategyId) throw validationError(`strategies[${index}].strategy_id is required.`);
  const variantId = String(component?.variant_id || component?.variantId || "").trim();
  const riskPercentValue = component?.risk_percent ?? component?.riskPercent;
  const riskPercent = Number(riskPercentValue);
  const riskFractionValue = component?.risk_stop_fraction ?? component?.risk_fraction ?? component?.risk_percentage ?? component?.risk;
  const riskFraction = Number(riskFractionValue);
  const cleanRiskPercent = Number.isFinite(riskPercent) && riskPercent > 0 ? riskPercent : null;
  const cleanRiskFraction = Number.isFinite(riskFraction) && riskFraction > 0 ? riskFraction : null;
  const strategyComment = String(component?.strategy_comment || component?.comment || "").trim();
  return compactObject({
    strategy_id: strategyId,
    condition_id:String(component?.condition_id || "").trim() || null,
    variant_id: variantId || null,
    risk_percent: cleanRiskPercent,
    risk_stop_fraction: cleanRiskFraction,
    strategy_comment: strategyComment || null,
    enabled: component?.enabled === undefined ? true : Boolean(component.enabled)
  });
}

function normalizePortfolioEaRequest(body) {
  const componentsRaw = Array.isArray(body?.strategies)
    ? body.strategies
    : Array.isArray(body?.components)
      ? body.components
      : Array.isArray(body?.selected_strategies)
        ? body.selected_strategies
        : [];
  if (!componentsRaw.length) throw validationError("At least one selected strategy is required.");
  if (componentsRaw.length > 50) throw validationError("A portfolio EA can contain at most 50 strategies.");
  const components = componentsRaw.map((component, index) => portfolioEaComponentInput(component, index));
  const seenComponents = new Set();
  for (const component of components) {
    const key = `${component.strategy_id}\u0000${component.condition_id || component.variant_id || ""}`;
    if (seenComponents.has(key)) {
      throw validationError(`Duplicate portfolio component: ${component.strategy_id}${component.variant_id ? `/${component.variant_id}` : ""}.`);
    }
    seenComponents.add(key);
  }
  const magicNumber = Number(body?.magic_number ?? body?.magicNumber ?? 4321);
  if (!Number.isInteger(magicNumber) || magicNumber <= 0) throw validationError("magic_number must be a positive integer.");
  const requestedName = String(body?.portfolio_name || body?.name || "").trim();
  const idSeed = sha256Text(JSON.stringify({ components, magicNumber, requestedName, at: nowIso() })).slice(0, 10);
  return {
    portfolio_name: requestedName || `PortfolioEA_${new Date().toISOString().slice(0, 10).replace(/-/g, "")}_${idSeed.slice(0, 6)}`,
    magic_number: magicNumber,
    // The existing frontend always supplies the portfolio default, including
    // for a single strategy. It is a container setting, not a source override.
    magic_number_explicit: (body?.magic_number != null || body?.magicNumber != null)
      && !(components.length === 1 && magicNumber === 4321),
    components
  };
}

function enqueuePortfolioEaGeneration(body, context = {}) {
  const payload = normalizePortfolioEaRequest(body);
  const queued = writePortfolioEaAction({
    payload: {
      ...payload,
      operation: "create",
      requested_by: compactObject(context)
    },
    priority: String(body?.priority || "normal").trim() || "normal",
    title: `Generate portfolio EA ${payload.portfolio_name}`,
    idPrefix: "portfolio_ea_generation"
  });
  return {
    status: "processing",
    operation: "create",
    action_id: queued.record.id,
    agent_action_path: artifactPath(queued.path),
    portfolio_name: payload.portfolio_name,
    magic_number: payload.magic_number,
    component_count: payload.components.length,
    poll: {
      strategy_table: "GET /api/backtests/strategy-pipeline",
      performance_gallery: "GET /api/strategies/performance-gallery"
    }
  };
}

function writePortfolioEaAction({ payload, priority, title, idPrefix }) {
  const id = safeId(`${idPrefix}_${Date.now()}_${sha256Text(JSON.stringify(payload)).slice(0, 10)}`);
  const record = {
    id,
    intent: "portfolio_ea_generation",
    kind: "portfolio_ea_generation",
    status: "queued",
    priority,
    title,
    source: "management_api",
    requested_at: nowIso(),
    created_at: nowIso(),
    updated_at: nowIso(),
    payload
  };
  const dir = agentQueueDir();
  ensureDir(dir);
  const path = join(dir, `${id}.json`);
  writeJson(path, record);
  appendJsonLine(join(dir, "queue_history.jsonl"), {
    event_id: `agent_queue_${id}`,
    action_id: id,
    kind: record.kind,
    intent: record.intent,
    status: "queued",
    operation: payload.operation || "create",
    strategy_id: payload.strategy_id || null,
    variant_id: payload.variant_id || null,
    portfolio_name: payload.portfolio_name,
    component_count: payload.components.length,
    created_at: record.created_at
  });
  return { record, path };
}

function enqueuePortfolioEaRebalance(payload, context = {}) {
  const queued = writePortfolioEaAction({
    payload: {
      ...payload,
      operation: "rebalance",
      requested_by: compactObject(context)
    },
    priority: "high",
    title: `Rebalance portfolio EA ${payload.portfolio_name}`,
    idPrefix: "portfolio_ea_rebalance"
  });
  return {
    action_id: queued.record.id,
    action_path: queued.path,
    agent_action_path: artifactPath(queued.path),
    portfolio_name: payload.portfolio_name,
    magic_number: payload.magic_number,
    component_count: payload.components.length
  };
}

const portfolioRebalancePolicy = Object.freeze({
  target_size: 10,
  edge_factor_min: 0.8,
  shortlist_size: 20,
  ranking_metric: "RF",
  selection_metric: "average_pairwise_absolute_correlation",
  min_common_month_count: portfolioRebalanceEnvNumber(
    "TIRO_PORTFOLIO_REBALANCE_MIN_COMMON_MONTH_COUNT",
    12,
    { min: 12, max: 120, integer: true }
  ),
  max_pairwise_absolute_correlation: portfolioRebalanceEnvNumber(
    "TIRO_PORTFOLIO_REBALANCE_MAX_ABS_CORRELATION",
    0.8,
    { min: 0, max: 0.8 }
  ),
  source: "portfolio_ui",
  excluded_assets: ["BTCUSD"]
});

const portfolioRebalanceCandidateStatuses = ["active", "standby"];

function assetLikeTokens(value) {
  return String(value || "")
    .toUpperCase()
    .split(/[^A-Z0-9]+/)
    .map((token) => token.trim())
    .filter(Boolean);
}

function normalizePortfolioRebalanceExcludedAssets(body = {}) {
  const requested = Array.isArray(body?.excluded_assets)
    ? body.excluded_assets
    : Array.isArray(body?.excludedAssets)
      ? body.excludedAssets
      : [];
  const tokens = new Set(portfolioRebalancePolicy.excluded_assets);
  for (const value of requested) {
    for (const token of assetLikeTokens(value)) tokens.add(token);
  }
  return [...tokens];
}

function portfolioRebalanceContractValue(body, field, expected) {
  const raw = body?.[field];
  if (raw === undefined || raw === null || raw === "") return expected;
  if (typeof expected === "number") {
    const value = Number(raw);
    if (!Number.isFinite(value)) throw validationError(`${field} must be ${expected}.`);
    if (value !== expected) throw validationError(`${field} must be ${expected}.`);
    return value;
  }
  const value = String(raw).trim();
  if (value !== expected) throw validationError(`${field} must be ${expected}.`);
  return value;
}

function portfolioRebalanceEnvNumber(name, fallback, { min, max, integer = false } = {}) {
  const raw = String(process.env[name] ?? "").trim();
  if (!raw) return fallback;
  const parsed = Number(raw);
  if (!Number.isFinite(parsed)) return fallback;
  const normalized = integer ? Math.trunc(parsed) : parsed;
  return Math.max(min, Math.min(max, normalized));
}

function normalizePortfolioRebalanceSelectionMetric(body = {}) {
  const requested = String(body.selection_metric || portfolioRebalancePolicy.selection_metric).trim();
  if (["average_pairwise_correlation", portfolioRebalancePolicy.selection_metric].includes(requested)) {
    return portfolioRebalancePolicy.selection_metric;
  }
  throw validationError(
    `selection_metric must be ${portfolioRebalancePolicy.selection_metric} `
    + "(legacy average_pairwise_correlation is also accepted)."
  );
}

function normalizePortfolioRebalanceRequest(body = {}) {
  const excludedAssets = normalizePortfolioRebalanceExcludedAssets(body);
  const policy = {
    target_size: portfolioRebalanceContractValue(body, "target_size", portfolioRebalancePolicy.target_size),
    edge_factor_min: portfolioRebalanceContractValue(body, "edge_factor_min", portfolioRebalancePolicy.edge_factor_min),
    shortlist_size: portfolioRebalanceContractValue(body, "shortlist_size", portfolioRebalancePolicy.shortlist_size),
    ranking_metric: portfolioRebalanceContractValue(body, "ranking_metric", portfolioRebalancePolicy.ranking_metric),
    selection_metric: normalizePortfolioRebalanceSelectionMetric(body),
    min_common_month_count: portfolioRebalanceContractValue(
      body,
      "min_common_month_count",
      portfolioRebalancePolicy.min_common_month_count
    ),
    max_pairwise_absolute_correlation: portfolioRebalanceContractValue(
      body,
      "max_pairwise_absolute_correlation",
      portfolioRebalancePolicy.max_pairwise_absolute_correlation
    ),
    source: portfolioRebalanceContractValue(body, "source", portfolioRebalancePolicy.source),
    excluded_assets: excludedAssets
  };
  return policy;
}

function portfolioRebalanceValidationError(message, details = {}) {
  const error = validationError(message);
  error.details = details;
  return error;
}

const portfolioRebalancePortfolioSql = `
  SELECT
    s.strategy_id,
    s.current_variant_id,
    s.name AS portfolio_name,
    s.strategy_family,
    s.backbone_tunables_json,
    COALESCE(NULLIF(sv.variant_id, ''), NULLIF(s.current_variant_id, '')) AS variant_id
  FROM strategy s
  LEFT JOIN LATERAL (
    SELECT v.*
    FROM strategy_variant v
    WHERE v.strategy_id = s.strategy_id
    ORDER BY (v.variant_id = s.current_variant_id) DESC NULLS LAST, v.created_at DESC
    LIMIT 1
  ) sv ON true
  WHERE s.strategy_id = $1
  FOR UPDATE OF s
`;

const portfolioRebalanceComponentsSql = `
  SELECT
    pec.portfolio_component_id,
    pec.portfolio_strategy_id,
    pec.portfolio_variant_id,
    pec.component_strategy_id,
    pec.component_variant_id, pec.component_condition_id,
    pec.display_order,
    pec.slot_name,
    pec.strategy_name,
    pec.symbol,
    pec.timeframe,
    pec.risk_stop_fraction,
    pec.strategy_comment,
    pec.enabled,
    pec.settings_json
  FROM portfolio_ea_component pec
  WHERE pec.portfolio_strategy_id = $1
  ORDER BY pec.display_order ASC, pec.portfolio_component_id
  FOR UPDATE OF pec
`;

const portfolioRebalanceCandidatesSql = `
  WITH pending_reservations AS (${pendingPortfolioRebalanceReservationsSql}),
  full_portfolios AS (
    SELECT pec.portfolio_strategy_id
    FROM portfolio_ea_component pec
    JOIN strategy portfolio
      ON portfolio.strategy_id = pec.portfolio_strategy_id
    WHERE pec.portfolio_strategy_id <> $1
      AND portfolio.current_status = 'active'
      AND lower(btrim(COALESCE(portfolio.strategy_family, ''))) = $4
    GROUP BY pec.portfolio_strategy_id
    HAVING COUNT(DISTINCT pec.component_strategy_id) >= $2::int
  )
  SELECT
    s.strategy_id,
    s.result_condition_id AS condition_id,
    s.result_source_sha256 AS source_sha256,
    COALESCE(NULLIF(s.name, ''), NULLIF(sv.strategy_name, ''), s.strategy_id) AS strategy_name,
    s.current_status AS status,
    COALESCE(NULLIF(sv.variant_id, ''), NULLIF(s.current_variant_id, '')) AS variant_id,
    COALESCE(NULLIF(lc.asset, ''), NULLIF(sv.intended_asset, ''), NULLIF(lr.symbol, '')) AS symbol,
    COALESCE(NULLIF(lc.timeframe, ''), NULLIF(sv.intended_timeframe, ''), '') AS timeframe,
    rf.robust_factor,
    ef.edge_factor,
    wms.created_at AS edge_factor_updated_at,
    NULLIF(GREATEST(
      COALESCE(s.updated_at, '-infinity'::timestamptz),
      COALESCE(sv.created_at, '-infinity'::timestamptz),
      COALESCE(lc.updated_at, '-infinity'::timestamptz),
      COALESCE(lm.created_at, '-infinity'::timestamptz),
      COALESCE(wms.created_at, '-infinity'::timestamptz)
    ), '-infinity'::timestamptz) AS updated_at
  FROM strategy_asset_result s
  LEFT JOIN LATERAL (
    SELECT v.*
    FROM strategy_variant v
    WHERE v.strategy_id = s.strategy_id
    ORDER BY (v.variant_id = s.current_variant_id) DESC NULLS LAST, v.created_at DESC
    LIMIT 1
  ) sv ON true
  LEFT JOIN LATERAL (
    SELECT sc.*
    FROM strategy_condition sc
    WHERE sc.strategy_id = s.strategy_id AND sc.condition_id=s.result_condition_id
      AND (sv.variant_id IS NULL OR sc.variant_id = sv.variant_id OR sc.variant_id IS NULL)
    ORDER BY
      (sc.variant_id = sv.variant_id) DESC NULLS LAST,
      CASE sc.status
        WHEN 'stored_for_review' THEN 5
        WHEN 'forward_passed' THEN 4
        WHEN 'optimized_passed' THEN 3
        WHEN 'broad_approved' THEN 2
        WHEN 'broad_candidate' THEN 1
        ELSE 0
      END DESC,
      sc.updated_at DESC
    LIMIT 1
  ) lc ON true
  LEFT JOIN LATERAL (
    SELECT ms.*
    FROM metric_snapshot ms
    WHERE ms.strategy_id = s.strategy_id AND EXISTS(SELECT 1 FROM run scope WHERE scope.run_id=ms.run_id AND scope.symbol=lc.asset AND scope.timeframe=lc.timeframe)
      AND (sv.variant_id IS NULL OR ms.variant_id = sv.variant_id)
    ORDER BY
      CASE WHEN ms.window_label IN ('full', 'full_window', '2020-now', '2020_to_now') THEN 0 ELSE 1 END,
      ms.created_at DESC
    LIMIT 1
  ) lm ON true
  LEFT JOIN LATERAL (
    SELECT r.*
    FROM run r
    WHERE r.strategy_id = s.strategy_id AND r.symbol=lc.asset AND r.timeframe=lc.timeframe
      AND (sv.variant_id IS NULL OR r.variant_id = sv.variant_id)
    ORDER BY COALESCE(r.completed_at, r.created_at) DESC NULLS LAST
    LIMIT 1
  ) lr ON true
  LEFT JOIN LATERAL (
    SELECT w.*
    FROM weekly_metric_snapshot w
    WHERE w.strategy_id = s.strategy_id AND w.condition_id=s.result_condition_id
      AND (sv.variant_id IS NULL OR w.variant_id = sv.variant_id)
    ORDER BY w.created_at DESC
    LIMIT 1
  ) wms ON true
  LEFT JOIN LATERAL (
    SELECT COALESCE(
      wms.full_window_robust_factor,
      lm.robust_factor,
      lc.forward_robust_factor,
      lc.in_sample_robust_factor,
      lc.broad_robust_factor
    ) AS robust_factor
  ) rf ON true
  LEFT JOIN LATERAL (
    SELECT CASE
      WHEN wms.recent_3m_profit_factor IS NULL
        OR wms.recent_12m_profit_factor IS NULL
        OR wms.recent_12m_profit_factor <= 0
      THEN NULL
      ELSE wms.recent_3m_profit_factor / wms.recent_12m_profit_factor
    END AS edge_factor
  ) ef ON true
  WHERE s.current_status = ANY($3::text[])
    AND lower(COALESCE(s.strategy_family, '')) <> $4
    AND NOT EXISTS (
      SELECT 1 FROM pending_reservations reserved
      WHERE reserved.strategy_id = s.strategy_id AND (reserved.condition_id IS NULL OR reserved.condition_id=s.result_condition_id)
    )
    AND NOT EXISTS (
      SELECT 1
      FROM portfolio_ea_component assigned
      JOIN full_portfolios fp ON fp.portfolio_strategy_id = assigned.portfolio_strategy_id
      WHERE assigned.component_strategy_id = s.strategy_id AND (assigned.component_condition_id IS NULL OR assigned.component_condition_id=s.result_condition_id)
        AND assigned.portfolio_variant_id=(SELECT current_variant_id FROM strategy WHERE strategy_id=assigned.portfolio_strategy_id)
    )
    AND rf.robust_factor IS NOT NULL
    AND ef.edge_factor IS NOT NULL
    AND ef.edge_factor >= $5::numeric
    AND NOT EXISTS (
      SELECT 1
      FROM (
        VALUES
          (lc.asset),
          (lc.asset),
          (lr.symbol),
          (CONCAT_WS(' / ',
            COALESCE(NULLIF(lc.asset, ''), NULLIF(sv.intended_asset, ''), NULLIF(lr.symbol, '')),
            COALESCE(NULLIF(lc.timeframe, ''), NULLIF(sv.intended_timeframe, ''), NULLIF(lr.timeframe, ''))
          ))
      ) asset_value(value)
      CROSS JOIN LATERAL regexp_split_to_table(upper(COALESCE(asset_value.value, '')), '[^A-Z0-9]+') asset_token(token)
      WHERE asset_token.token = ANY($6::text[])
    )
    AND NOT EXISTS (
      SELECT 1
      FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(s.symbols) = 'array' THEN s.symbols ELSE '[]'::jsonb END) symbol_value(value)
      CROSS JOIN LATERAL regexp_split_to_table(upper(COALESCE(symbol_value.value, '')), '[^A-Z0-9]+') symbol_token(token)
      WHERE s.result_condition_id IS NULL AND symbol_token.token = ANY($6::text[])
    )
  ORDER BY rf.robust_factor DESC NULLS LAST, ef.edge_factor DESC NULLS LAST, updated_at DESC NULLS LAST, s.strategy_id
`;

const portfolioRebalanceCorrelationSql = `
  SELECT c.*,a.condition_id AS condition_a_id,b.condition_id AS condition_b_id
  FROM strategy_monthly_return_correlation c
  JOIN strategy_monthly_return_series a ON a.series_id=c.series_a_id
  JOIN strategy_monthly_return_series b ON b.series_id=c.series_b_id
  WHERE c.strategy_a_id=ANY($1::text[]) AND c.strategy_b_id=ANY($1::text[])
`;

function portfolioComponentKey(strategyId, variantId = null,conditionId = null) {
  return `${String(strategyId || "").trim()}\u0000${String(conditionId || variantId || "").trim()}`;
}

function portfolioPairKey(left, right) {
  const a = String(left || "");
  const b = String(right || "");
  return a < b ? `${a}\u0000${b}` : `${b}\u0000${a}`;
}

function randomIndex(maxExclusive) {
  const max = Math.trunc(Number(maxExclusive) || 0);
  if (max <= 1) return 0;
  return randomBytes(4).readUInt32BE(0) % max;
}

function portfolioRebalanceCandidates(rows) {
  return (rows || [])
    .map((row) => ({
      strategy_id: row.strategy_id,
      condition_id:row.condition_id || null,
      result_key:assetResultKey(row.strategy_id,row.condition_id),
      source_sha256:row.source_sha256 || null,
      strategy_name: row.strategy_name || row.strategy_id,
      status: row.status,
      variant_id: row.variant_id || null,
      symbol: row.symbol || null,
      timeframe: row.timeframe || null,
      robust_factor: numberOrNull(row.robust_factor),
      edge_factor: numberOrNull(row.edge_factor),
      edge_factor_updated_at: normalizeIsoUtc(row.edge_factor_updated_at, null),
      updated_at: normalizeIsoUtc(row.updated_at, null)
    }))
    .filter((row) => row.strategy_id && row.robust_factor !== null && row.edge_factor !== null);
}

function correlationMapFromRows(rows) {
  const map = new Map();
  for (const row of rows || []) {
    const correlation = numberOrNull(row.correlation);
    if (correlation === null) continue;
    const commonMonthCount = numberOrNull(row.common_month_count);
    map.set(portfolioPairKey(assetResultKey(row.strategy_a_id,row.condition_a_id),assetResultKey(row.strategy_b_id,row.condition_b_id)), {
      strategy_a_id: row.strategy_a_id,
      strategy_b_id: row.strategy_b_id,
      correlation,
      absolute_correlation: Math.abs(correlation),
      common_month_count: commonMonthCount === null ? null : Math.max(0, Math.trunc(commonMonthCount))
    });
  }
  return map;
}

function portfolioCorrelationEvidence(strategies, correlationByPair, policy) {
  let pairCount = 0;
  let completePairCount = 0;
  let missingPairCount = 0;
  let insufficientSamplePairCount = 0;
  let correlationLimitExceededPairCount = 0;
  let signedCorrelationSum = 0;
  let absoluteCorrelationSum = 0;
  let minimumCommonMonthCount = null;
  let maximumPair = null;
  for (let left = 0; left < strategies.length; left += 1) {
    for (let right = left + 1; right < strategies.length; right += 1) {
      pairCount += 1;
      const leftId = strategies[left].result_key || strategies[left].strategy_id;
      const rightId = strategies[right].result_key || strategies[right].strategy_id;
      const evidence = correlationByPair.get(portfolioPairKey(leftId, rightId));
      if (!evidence || !Number.isFinite(evidence.correlation)) {
        missingPairCount += 1;
        continue;
      }
      completePairCount += 1;
      signedCorrelationSum += evidence.correlation;
      absoluteCorrelationSum += evidence.absolute_correlation;
      if (
        minimumCommonMonthCount === null
        || Number(evidence.common_month_count) < minimumCommonMonthCount
      ) {
        minimumCommonMonthCount = evidence.common_month_count;
      }
      if (
        !maximumPair
        || evidence.absolute_correlation > maximumPair.absolute_correlation
      ) {
        maximumPair = {
          strategy_a_id: leftId,
          strategy_b_id: rightId,
          correlation: evidence.correlation,
          absolute_correlation: evidence.absolute_correlation,
          common_month_count: evidence.common_month_count
        };
      }
      if (
        evidence.common_month_count === null
        || evidence.common_month_count < policy.min_common_month_count
      ) {
        insufficientSamplePairCount += 1;
      }
      if (
        evidence.absolute_correlation
        > policy.max_pairwise_absolute_correlation + Number.EPSILON
      ) {
        correlationLimitExceededPairCount += 1;
      }
    }
  }
  return {
    valid: pairCount > 0
      && missingPairCount === 0
      && insufficientSamplePairCount === 0
      && correlationLimitExceededPairCount === 0,
    pair_count: pairCount,
    complete_pair_count: completePairCount,
    missing_pair_count: missingPairCount,
    insufficient_sample_pair_count: insufficientSamplePairCount,
    correlation_limit_exceeded_pair_count: correlationLimitExceededPairCount,
    average_pairwise_correlation: completePairCount
      ? Number((signedCorrelationSum / completePairCount).toFixed(6))
      : null,
    average_pairwise_absolute_correlation: completePairCount
      ? Number((absoluteCorrelationSum / completePairCount).toFixed(6))
      : null,
    absolute_correlation_score: completePairCount
      ? absoluteCorrelationSum / completePairCount
      : null,
    minimum_common_month_count: minimumCommonMonthCount,
    maximum_pairwise_absolute_correlation: maximumPair?.absolute_correlation ?? null,
    maximum_pair: maximumPair
  };
}

function selectPortfolioRebalanceCombination(shortlist, correlationByPair, targetSize, policy) {
  const combination = [];
  const epsilon = 1e-12;
  let evaluatedCombinationCount = 0;
  let validCombinationCount = 0;
  let incompleteCombinationCount = 0;
  let insufficientSampleCombinationCount = 0;
  let correlationLimitExceededCombinationCount = 0;
  let bestScore = Infinity;
  let selected = null;
  let selectedEvidence = null;
  let tieCount = 0;

  function visit(startIndex) {
    if (combination.length === targetSize) {
      evaluatedCombinationCount += 1;
      const evidence = portfolioCorrelationEvidence(combination, correlationByPair, policy);
      if (evidence.missing_pair_count > 0) incompleteCombinationCount += 1;
      if (evidence.insufficient_sample_pair_count > 0) insufficientSampleCombinationCount += 1;
      if (evidence.correlation_limit_exceeded_pair_count > 0) correlationLimitExceededCombinationCount += 1;
      if (!evidence.valid) return;
      validCombinationCount += 1;
      const score = evidence.absolute_correlation_score;
      if (score < bestScore - epsilon) {
        bestScore = score;
        tieCount = 1;
        selected = combination.slice();
        selectedEvidence = evidence;
      } else if (Math.abs(score - bestScore) <= epsilon) {
        tieCount += 1;
        if (randomIndex(tieCount) === 0) {
          selected = combination.slice();
          selectedEvidence = evidence;
        }
      }
      return;
    }

    const needed = targetSize - combination.length;
    for (let index = startIndex; index <= shortlist.length - needed; index += 1) {
      if (combination.some(item=>item.strategy_id===shortlist[index].strategy_id)) continue;
      combination.push(shortlist[index]);
      visit(index + 1);
      combination.pop();
    }
  }

  visit(0);
  return {
    selected,
    average_pairwise_correlation: selectedEvidence?.average_pairwise_correlation ?? null,
    average_pairwise_absolute_correlation: selectedEvidence?.average_pairwise_absolute_correlation ?? null,
    maximum_pairwise_absolute_correlation: selectedEvidence?.maximum_pairwise_absolute_correlation ?? null,
    minimum_common_month_count: selectedEvidence?.minimum_common_month_count ?? null,
    correlation_pair_count: selectedEvidence?.pair_count ?? 0,
    maximum_correlation_pair: selectedEvidence?.maximum_pair ?? null,
    evaluated_combination_count: evaluatedCombinationCount,
    valid_combination_count: validCombinationCount,
    incomplete_combination_count: incompleteCombinationCount,
    insufficient_sample_combination_count: insufficientSampleCombinationCount,
    correlation_limit_exceeded_combination_count: correlationLimitExceededCombinationCount,
    tie_count: tieCount
  };
}

function portfolioComponentSettingsBySelection(rows) {
  const exact = new Map();
  const byStrategy = new Map();
  for (const row of rows || []) {
    exact.set(portfolioComponentKey(row.component_strategy_id, row.component_variant_id,row.component_condition_id), row);
    if (!byStrategy.has(row.component_strategy_id)) byStrategy.set(row.component_strategy_id, row);
  }
  return { exact, byStrategy };
}

function cleanPortfolioStrategyComment(value, fallback) {
  const text = String(value || fallback || "Strategy").replace(/\s+/g, "").trim();
  return (text || "Strategy").slice(0, 31);
}

function positiveRiskStopFraction(value) {
  const parsed = numberOrNull(value);
  return parsed !== null && parsed > 0 ? parsed : 0.01;
}

function selectedPortfolioComponentPayload(candidate, index, existing, policy, selection) {
  const previousSettings = jsonObjectValue(existing?.settings_json || {});
  const slotName = `S${String(index + 1).padStart(2, "0")}`;
  return {
    portfolio_component_id: idFromParts("portfolio_component", [
      selection.portfolio_strategy_id,
      selection.portfolio_variant_id,
      candidate.strategy_id,
      candidate.variant_id || "",
      index
    ]),
    component_strategy_id: candidate.strategy_id,
    component_variant_id: candidate.variant_id || null,
    component_condition_id:candidate.condition_id || null,
    display_order: index + 1,
    slot_name: slotName,
    strategy_name: candidate.strategy_name || candidate.strategy_id,
    symbol: candidate.symbol || existing?.symbol || "BTCUSD",
    timeframe: candidate.timeframe || existing?.timeframe || "M5",
    risk_stop_fraction: positiveRiskStopFraction(existing?.risk_stop_fraction),
    strategy_comment: cleanPortfolioStrategyComment(existing?.strategy_comment, candidate.strategy_name || candidate.strategy_id),
    enabled: existing?.enabled === undefined ? true : Boolean(existing.enabled),
    settings_json: {
      ...previousSettings,
      rebalance: compactObject({
        source: policy.source,
        selected_at: selection.updated_at,
        selection_rank: index + 1,
        ranking_metric: policy.ranking_metric,
        selection_metric: policy.selection_metric,
        robust_factor: candidate.robust_factor,
        edge_factor: candidate.edge_factor,
        edge_factor_updated_at: candidate.edge_factor_updated_at,
        average_pairwise_correlation: selection.average_pairwise_correlation,
        average_pairwise_absolute_correlation: selection.average_pairwise_absolute_correlation,
        maximum_pairwise_absolute_correlation: selection.maximum_pairwise_absolute_correlation,
        minimum_common_month_count: selection.minimum_common_month_count,
        previous_component_id: existing?.portfolio_component_id || null
      })
    }
  };
}

function plannedPortfolioRebalanceComponents({ portfolio, existingComponents, selected, policy, combination, targetVariantId, requestedAt }) {
  const selectionContext = {
    portfolio_strategy_id: portfolio.strategy_id,
    portfolio_variant_id: targetVariantId,
    updated_at: requestedAt,
    average_pairwise_correlation: combination.average_pairwise_correlation,
    average_pairwise_absolute_correlation: combination.average_pairwise_absolute_correlation,
    maximum_pairwise_absolute_correlation: combination.maximum_pairwise_absolute_correlation,
    minimum_common_month_count: combination.minimum_common_month_count
  };
  const existingBySelection = portfolioComponentSettingsBySelection(existingComponents);
  return selected.map((candidate, index) => {
    const existing = existingBySelection.exact.get(portfolioComponentKey(candidate.strategy_id, candidate.variant_id,candidate.condition_id))
      || existingBySelection.byStrategy.get(candidate.strategy_id)
      || null;
    return selectedPortfolioComponentPayload(candidate, index, existing, policy, selectionContext);
  });
}

function portfolioRebalanceSelectionEvidence({ selected, components, policy, combination }) {
  return {
    policy,
    selected_strategy_ids: selected.map((candidate) => candidate.strategy_id),
    selected_results:selected.map(candidate=>({strategy_id:candidate.strategy_id,condition_id:candidate.condition_id || null,variant_id:candidate.variant_id})),
    selected_strategies: selected.map((candidate, index) => compactObject({
      slot_name: components[index].slot_name,
      display_order: components[index].display_order,
      strategy_id: candidate.strategy_id,
      variant_id: candidate.variant_id,
      strategy_name: candidate.strategy_name,
      status: candidate.status,
      symbol: components[index].symbol,
      timeframe: components[index].timeframe,
      risk_stop_fraction: components[index].risk_stop_fraction,
      robust_factor: candidate.robust_factor,
      edge_factor: candidate.edge_factor
    })),
    average_pairwise_correlation: combination.average_pairwise_correlation,
    average_pairwise_absolute_correlation: combination.average_pairwise_absolute_correlation,
    maximum_pairwise_absolute_correlation: combination.maximum_pairwise_absolute_correlation,
    minimum_common_month_count: combination.minimum_common_month_count,
    correlation_pair_count: combination.correlation_pair_count,
    maximum_correlation_pair: combination.maximum_correlation_pair,
    evaluated_combination_count: combination.evaluated_combination_count,
    valid_combination_count: combination.valid_combination_count,
    incomplete_combination_count: combination.incomplete_combination_count,
    insufficient_sample_combination_count: combination.insufficient_sample_combination_count,
    correlation_limit_exceeded_combination_count: combination.correlation_limit_exceeded_combination_count,
    correlation_diagnostics: {
      selection_metric: policy.selection_metric,
      min_common_month_count_required: policy.min_common_month_count,
      minimum_common_month_count_observed: combination.minimum_common_month_count,
      max_pairwise_absolute_correlation_allowed: policy.max_pairwise_absolute_correlation,
      maximum_pairwise_absolute_correlation_observed: combination.maximum_pairwise_absolute_correlation,
      average_pairwise_correlation: combination.average_pairwise_correlation,
      average_pairwise_absolute_correlation: combination.average_pairwise_absolute_correlation,
      pair_count: combination.correlation_pair_count,
      maximum_correlation_pair: combination.maximum_correlation_pair
    },
    tie_count: combination.tie_count
  };
}

function portfolioRebalanceQueueComponents(components) {
  return components.map((component) => ({
    strategy_id: component.component_strategy_id,
    variant_id: component.component_variant_id,
    condition_id:component.component_condition_id || null,
    risk_stop_fraction: component.risk_stop_fraction,
    strategy_comment: component.strategy_comment,
    enabled: component.enabled
  }));
}

function portfolioMagicNumber(portfolio) {
  const tunables = jsonObjectValue(portfolio?.backbone_tunables_json || {});
  const value = Number(tunables.magic_number ?? tunables.portfolio_magic ?? 4321);
  return Number.isInteger(value) && value > 0 ? value : 4321;
}

async function nextPortfolioRebalanceVariantId(client, portfolioStrategyId) {
  const result = await client.query("SELECT variant_id FROM strategy_variant WHERE strategy_id = $1", [portfolioStrategyId]);
  const prefix = `${portfolioStrategyId}_V`;
  let maximum = 0;
  for (const row of result.rows) {
    const variantId = String(row.variant_id || "");
    if (!variantId.startsWith(prefix)) continue;
    const suffix = variantId.slice(prefix.length);
    if (/^\d+$/.test(suffix)) maximum = Math.max(maximum, Number(suffix));
  }
  return `${prefix}${maximum + 1}`;
}

function cancelPortfolioEaAction(path, reason) {
  if (!path || !existsSync(path)) return;
  const record = readJsonFile(path, null);
  if (!record) return;
  const completedAt = nowIso();
  writeJson(path, {
    ...record,
    status: "cancelled",
    result_status: "queue_transaction_cancelled",
    error: sanitizeText(reason),
    updated_at: completedAt,
    completed_at: completedAt
  });
}

async function rebalancePortfolioEa(portfolioStrategyId, body = {}, context = {}) {
  const cleanPortfolioStrategyId = String(portfolioStrategyId || "").trim();
  if (!cleanPortfolioStrategyId) throw validationError("portfolio_strategy_id is required.");
  const policy = normalizePortfolioRebalanceRequest(body);
  const client = await dbClient();
  let queuedAction = null;
  try {
    await client.query("BEGIN");
    await lockPortfolioRebalanceMembership(client);
    const portfolioResult = await client.query(portfolioRebalancePortfolioSql, [cleanPortfolioStrategyId]);
    const portfolio = portfolioResult.rows[0];
    if (!portfolio) {
      throw portfolioRebalanceValidationError("Selected portfolio does not exist.", {
        portfolio_strategy_id: cleanPortfolioStrategyId
      });
    }
    const lockedActiveAction = activePortfolioRebalanceAction(cleanPortfolioStrategyId);
    const lockedDatabaseAction = lockedActiveAction
      ? await portfolioRebalanceDatabaseActionById(client, lockedActiveAction.id)
      : null;
    const lockedDatabaseStatus = String(lockedDatabaseAction?.status || "").toLowerCase();
    const queueActionIsDurablyTerminal = ["completed", "failed", "cancelled"].includes(lockedDatabaseStatus);
    if (lockedActiveAction && !queueActionIsDurablyTerminal) {
      const error = portfolioRebalanceValidationError("A rebalance is already queued or running for this portfolio.", {
        portfolio_strategy_id: cleanPortfolioStrategyId,
        action_id: lockedActiveAction.id,
        status: lockedActiveAction.status
      });
      error.statusCode = 409;
      throw error;
    }
    const databaseActiveAction = await activePortfolioRebalanceDatabaseAction(client, cleanPortfolioStrategyId);
    if (databaseActiveAction) {
      const error = portfolioRebalanceValidationError("A rebalance is already queued or running for this portfolio.", {
        portfolio_strategy_id: cleanPortfolioStrategyId,
        action_id: databaseActiveAction.action_id,
        status: databaseActiveAction.status
      });
      error.statusCode = 409;
      throw error;
    }
    if (String(portfolio.strategy_family || "").toLowerCase() !== portfolioCorrelationExcludedFamily) {
      throw portfolioRebalanceValidationError("Selected portfolio is not a portfolio_ea record.", {
        portfolio_strategy_id: cleanPortfolioStrategyId,
        strategy_family: portfolio.strategy_family || null
      });
    }

    const existingComponentsResult = await client.query(portfolioRebalanceComponentsSql, [cleanPortfolioStrategyId]);
    const existingComponents = existingComponentsResult.rows;
    if (existingComponents.length < policy.target_size) {
      throw portfolioRebalanceValidationError("Selected portfolio has fewer than 10 strategies.", {
        portfolio_strategy_id: cleanPortfolioStrategyId,
        current_strategy_count: existingComponents.length,
        target_size: policy.target_size
      });
    }

    const eligibleResult = await client.query(portfolioRebalanceCandidatesSql, [
      cleanPortfolioStrategyId,
      policy.target_size,
      portfolioRebalanceCandidateStatuses,
      portfolioCorrelationExcludedFamily,
      policy.edge_factor_min,
      policy.excluded_assets
    ]);
    const eligible = portfolioRebalanceCandidates(eligibleResult.rows);
    if (eligible.length < policy.target_size) {
      throw portfolioRebalanceValidationError("Fewer than 10 eligible strategies exist.", {
        eligible_strategy_count: eligible.length,
        target_size: policy.target_size,
        statuses: portfolioRebalanceCandidateStatuses,
        edge_factor_min: policy.edge_factor_min,
        excluded_assets: policy.excluded_assets
      });
    }

    const shortlist = eligible.slice(0, policy.shortlist_size);
    const correlationResult = await client.query(portfolioRebalanceCorrelationSql, [shortlist.map((candidate) => candidate.strategy_id)]);
    const correlationByPair = correlationMapFromRows(correlationResult.rows);
    const combination = selectPortfolioRebalanceCombination(
      shortlist,
      correlationByPair,
      policy.target_size,
      policy
    );
    if (!combination.selected) {
      throw portfolioRebalanceValidationError(
        "No 10-strategy combination satisfies correlation coverage, sample, and maximum-absolute-correlation requirements.",
        {
          eligible_strategy_count: eligible.length,
          shortlisted_strategy_count: shortlist.length,
          evaluated_combination_count: combination.evaluated_combination_count,
          valid_combination_count: combination.valid_combination_count,
          incomplete_combination_count: combination.incomplete_combination_count,
          insufficient_sample_combination_count: combination.insufficient_sample_combination_count,
          correlation_limit_exceeded_combination_count: combination.correlation_limit_exceeded_combination_count,
          min_common_month_count: policy.min_common_month_count,
          max_pairwise_absolute_correlation: policy.max_pairwise_absolute_correlation
        }
      );
    }

    const previousVariantId = portfolio.variant_id || existingComponents[0]?.portfolio_variant_id || portfolio.current_variant_id;
    if (!previousVariantId) {
      throw portfolioRebalanceValidationError("Selected portfolio has no variant to rebalance.", {
        portfolio_strategy_id: portfolio.strategy_id
      });
    }
    const targetVariantId = await nextPortfolioRebalanceVariantId(client, cleanPortfolioStrategyId);
    const requestedAt = nowIso();
    const plannedComponents = plannedPortfolioRebalanceComponents({
      portfolio,
      existingComponents,
      selected: combination.selected,
      policy,
      combination,
      targetVariantId,
      requestedAt
    });
    const selection = portfolioRebalanceSelectionEvidence({
      selected: combination.selected,
      components: plannedComponents,
      policy,
      combination
    });
    const changeSet = buildPortfolioRebalanceChangeSet(existingComponents, plannedComponents);
    queuedAction = enqueuePortfolioEaRebalance({
      portfolio_name: portfolio.portfolio_name || portfolio.strategy_id,
      strategy_id: portfolio.strategy_id,
      variant_id: targetVariantId,
      previous_variant_id: previousVariantId,
      magic_number: portfolioMagicNumber(portfolio),
      components: portfolioRebalanceQueueComponents(plannedComponents),
      rebalance_context: {
        requested_at: requestedAt,
        previous_variant_id: previousVariantId,
        target_variant_id: targetVariantId,
        policy,
        selection,
        change_set: changeSet,
        canonical_switch_policy: "after_compile_upload_and_db_commit"
      }
    }, context);
    const workflowEventId = idFromParts("event", ["portfolio_ea.rebalance", portfolio.strategy_id, targetVariantId, queuedAction.action_id]);
    await client.query(
      `
        INSERT INTO workflow_event (event_id, strategy_id, variant_id, state, status, payload_json)
        VALUES ($1, $2, $3, 'portfolio_ea.rebalance', 'started', $4::jsonb)
      `,
      [
        workflowEventId,
        portfolio.strategy_id,
        previousVariantId,
        jsonb({
          operation: "rebalance",
          job_status: "queued",
          action_id: queuedAction.action_id,
          previous_variant_id: previousVariantId,
          target_variant_id: targetVariantId,
          requested_at: requestedAt,
          policy,
          selection,
          change_set: changeSet,
          artifact: { status: "queued" },
          canonical_state: "unchanged_until_artifact_ready"
        })
      ]
    );
    await client.query("COMMIT");
    return {
      ok: true,
      status: "processing",
      operation: "rebalance",
      action_id: queuedAction.action_id,
      agent_action_path: queuedAction.agent_action_path,
      portfolio_strategy_id: cleanPortfolioStrategyId,
      previous_variant_id: previousVariantId,
      target_variant_id: targetVariantId,
      selected_strategy_ids: combination.selected.map((candidate) => candidate.strategy_id),
      selected_results:combination.selected.map(candidate=>({strategy_id:candidate.strategy_id,condition_id:candidate.condition_id || null,variant_id:candidate.variant_id})),
      eligible_strategy_count: eligible.length,
      shortlisted_strategy_count: shortlist.length,
      average_pairwise_correlation: combination.average_pairwise_correlation,
      average_pairwise_absolute_correlation: combination.average_pairwise_absolute_correlation,
      maximum_pairwise_absolute_correlation: combination.maximum_pairwise_absolute_correlation,
      minimum_common_month_count: combination.minimum_common_month_count,
      correlation_pair_count: combination.correlation_pair_count,
      requested_at: requestedAt,
      policy,
      selection,
      change_set: changeSet,
      artifact: {
        status: "queued",
        canonical_state: "unchanged_until_artifact_ready"
      },
      workflow_event_id: workflowEventId,
      requested_by: compactObject(context),
      poll: {
        rebalance: `GET /api/portfolio-eas/${encodeURIComponent(cleanPortfolioStrategyId)}/rebalance`,
        strategy_context: `GET /api/strategies/${encodeURIComponent(cleanPortfolioStrategyId)}/insights`
      }
    };
  } catch (error) {
    try {
      await client.query("ROLLBACK");
    } catch {
      // ignore rollback failure
    }
    if (queuedAction?.action_path) {
      cancelPortfolioEaAction(queuedAction.action_path, error instanceof Error ? error.message : String(error));
    }
    throw error;
  } finally {
    await client.end();
  }
}

function portfolioRebalanceActions(strategyId) {
  const dir = agentQueueDir();
  if (!existsSync(dir)) return [];
  const actions = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith(".json")) continue;
    const path = join(dir, entry.name);
    const record = readJsonFile(path, null);
    if (!record || record.intent !== "portfolio_ea_generation") continue;
    const payload = record.payload || {};
    if (payload.operation !== "rebalance" || payload.strategy_id !== strategyId) continue;
    actions.push({ ...record, path });
  }
  return actions.sort((left, right) => String(right.created_at || right.requested_at || "").localeCompare(String(left.created_at || left.requested_at || "")));
}

function activePortfolioRebalanceAction(strategyId) {
  const activeStatuses = new Set(["new", "queued", "in_progress", "running"]);
  return portfolioRebalanceActions(strategyId).find((record) => activeStatuses.has(String(record.status || "queued").toLowerCase())) || null;
}

function portfolioRebalanceActionResponse(record) {
  if (!record) return null;
  const payload = record.payload || {};
  const status = String(record.status || "queued").toLowerCase();
  const canonicalState = status === "completed"
    ? "new_variant_active"
    : ["failed", "cancelled"].includes(status)
      ? "previous_variant_unchanged"
      : payload.rebalance_context?.canonical_state || "unchanged_until_artifact_ready";
  return compactObject({
    action_id: record.id,
    operation: "rebalance",
    status,
    result_status: record.result_status || null,
    error: record.error ? sanitizeText(record.error) : null,
    portfolio_strategy_id: payload.strategy_id,
    previous_variant_id: payload.previous_variant_id || payload.rebalance_context?.previous_variant_id || null,
    target_variant_id: payload.variant_id || payload.rebalance_context?.target_variant_id || null,
    requested_at: record.requested_at || record.created_at || null,
    started_at: record.started_at || null,
    completed_at: record.completed_at || null,
    canonical_state: canonicalState,
    change_set: record.change_set || payload.rebalance_context?.change_set || null,
    selection: payload.rebalance_context?.selection || null,
    artifact: record.mq5_cos_uri || record.mq5_sha256
      ? {
          status: status === "completed" ? "ready" : status,
          artifact_id: record.artifact_id || null,
          mq5_cos_uri: record.mq5_cos_uri || null,
          mq5_sha256: record.mq5_sha256 || null,
          compile_diagnostics: record.compile_diagnostics || null
        }
      : { status }
  });
}

function portfolioRebalanceEventStatus(row, payload) {
  const payloadStatus = String(payload.job_status || "").trim().toLowerCase();
  if (payloadStatus) return payloadStatus;
  const databaseStatus = String(row.status || "").trim().toLowerCase();
  if (databaseStatus === "started") return "queued";
  if (databaseStatus === "skipped") return "cancelled";
  return databaseStatus || "queued";
}

function portfolioRebalanceEventActionResponse(row) {
  const payload = row.payload_json && typeof row.payload_json === "object" ? row.payload_json : {};
  const status = portfolioRebalanceEventStatus(row, payload);
  const legacyEvidence = !payload.action_id;
  const actionId = payload.action_id || `legacy_rebalance_${row.event_id}`;
  const canonicalState = payload.canonical_state
    || (legacyEvidence
      ? "legacy_state_unknown"
      : status === "completed"
      ? "new_variant_active"
      : ["failed", "cancelled"].includes(status)
        ? "previous_variant_unchanged"
        : "unchanged_until_artifact_ready");
  return compactObject({
    action_id: actionId,
    operation: "rebalance",
    status,
    result_status: payload.result_status || null,
    error: payload.error || payload.message || null,
    portfolio_strategy_id: row.strategy_id,
    previous_variant_id: payload.previous_variant_id || null,
    target_variant_id: payload.target_variant_id || row.variant_id || null,
    requested_at: normalizeIsoUtc(payload.requested_at || row.created_at, null),
    started_at: normalizeIsoUtc(payload.started_at, null),
    completed_at: normalizeIsoUtc(payload.completed_at, null),
    recorded_at: normalizeIsoUtc(row.created_at, null),
    canonical_state: canonicalState,
    change_set: payload.change_set || null,
    selection: payload.selection || null,
    artifact: payload.artifact || { status: legacyEvidence ? "legacy_incomplete" : status },
    evidence_state: legacyEvidence ? "legacy_incomplete" : "recorded"
  });
}

async function activePortfolioRebalanceDatabaseAction(client, portfolioStrategyId) {
  const result = await client.query(
    `
      SELECT event_id, strategy_id, variant_id, status, payload_json, created_at
      FROM workflow_event
      WHERE strategy_id = $1
        AND state IN ('portfolio_ea.rebalance', 'portfolio_ea.rebalanced')
        AND status = 'started'
        AND COALESCE(payload_json->>'job_status', 'queued') IN ('processing', 'new', 'queued', 'in_progress', 'running')
      ORDER BY created_at DESC, event_id DESC
      LIMIT 1
    `,
    [portfolioStrategyId]
  );
  return result.rows[0] ? portfolioRebalanceEventActionResponse(result.rows[0]) : null;
}

async function portfolioRebalanceDatabaseActionById(client, actionId) {
  const result = await client.query(
    `
      SELECT event_id, strategy_id, variant_id, status, payload_json, created_at
      FROM workflow_event
      WHERE state IN ('portfolio_ea.rebalance', 'portfolio_ea.rebalanced')
        AND payload_json->>'action_id' = $1
      ORDER BY created_at DESC, event_id DESC
      LIMIT 1
    `,
    [actionId]
  );
  return result.rows[0] ? portfolioRebalanceEventActionResponse(result.rows[0]) : null;
}

async function databasePortfolioRebalanceActions(portfolioStrategyId) {
  const client = await dbClient();
  try {
    const result = await client.query(
      `
        SELECT event_id, strategy_id, variant_id, state, status, payload_json, created_at
        FROM workflow_event
        WHERE strategy_id = $1
          AND state IN ('portfolio_ea.rebalance', 'portfolio_ea.rebalanced')
        ORDER BY created_at DESC, event_id DESC
        LIMIT 10
      `,
      [portfolioStrategyId]
    );
    return result.rows.map(portfolioRebalanceEventActionResponse);
  } finally {
    await client.end();
  }
}

function mergePortfolioRebalanceActions(queueActions, databaseActions) {
  const terminalStatuses = new Set(["completed", "failed", "cancelled"]);
  const byActionId = new Map();
  for (const action of queueActions) byActionId.set(action.action_id, action);
  for (const databaseAction of databaseActions) {
    const queuedAction = byActionId.get(databaseAction.action_id);
    if (!queuedAction) {
      byActionId.set(databaseAction.action_id, databaseAction);
      continue;
    }
    const databaseIsTerminal = terminalStatuses.has(databaseAction.status);
    const queueIsTerminal = terminalStatuses.has(queuedAction.status);
    byActionId.set(databaseAction.action_id, databaseIsTerminal || queueIsTerminal
      ? compactObject({ ...queuedAction, ...databaseAction, started_at: queuedAction.started_at || databaseAction.started_at || null })
      : compactObject({ ...databaseAction, ...queuedAction, evidence_state: databaseAction.evidence_state }));
  }
  return [...byActionId.values()].sort((left, right) => {
    const leftTime = left.completed_at || left.started_at || left.requested_at || left.recorded_at || "";
    const rightTime = right.completed_at || right.started_at || right.requested_at || right.recorded_at || "";
    return String(rightTime).localeCompare(String(leftTime));
  });
}

async function portfolioRebalanceStatus(portfolioStrategyId) {
  const cleanPortfolioStrategyId = String(portfolioStrategyId || "").trim();
  if (!cleanPortfolioStrategyId) throw validationError("portfolio_strategy_id is required.");
  const queueActions = portfolioRebalanceActions(cleanPortfolioStrategyId).map(portfolioRebalanceActionResponse);
  const databaseActions = await databasePortfolioRebalanceActions(cleanPortfolioStrategyId);
  const actions = mergePortfolioRebalanceActions(queueActions, databaseActions);
  const activeStatuses = new Set(["processing", "new", "queued", "in_progress", "running"]);
  return {
    portfolio_strategy_id: cleanPortfolioStrategyId,
    active: actions.find((record) => activeStatuses.has(String(record.status || "").toLowerCase())) || null,
    latest: actions[0] || null,
    recent: actions.slice(0, 10)
  };
}

function existingPortfolioEvidenceAction(strategyId, variantId, conditionId = null) {
  const dir = agentQueueDir();
  if (!existsSync(dir)) return null;
  const activeStatuses = new Set(["new", "queued", "in_progress", "running"]);
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith(".json")) continue;
    const path = join(dir, entry.name);
    const record = readJsonFile(path, null);
    if (!record || record.intent !== "portfolio_evidence_refresh") continue;
    const payload = record.payload || {};
    if (payload.strategy_id !== strategyId || payload.variant_id !== variantId
      || (payload.condition_id || null)!==conditionId) continue;
    if (activeStatuses.has(String(record.status || "queued").toLowerCase())) {
      return { ...record, path };
    }
  }
  return null;
}

function recentPortfolioEvidenceAction(strategyId, variantId, maxAgeHours, conditionId = null) {
  const dir = agentQueueDir();
  if (!existsSync(dir)) return null;
  const cutoffMs = Date.now() - Math.max(0, Number(maxAgeHours) || 0) * 60 * 60 * 1000;
  let latest = null;
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith(".json")) continue;
    const path = join(dir, entry.name);
    const record = readJsonFile(path, null);
    if (!record || record.intent !== "portfolio_evidence_refresh") continue;
    const payload = record.payload || {};
    if (payload.strategy_id !== strategyId || payload.variant_id !== variantId
      || (payload.condition_id || null)!==conditionId) continue;
    const lastAttemptAt = record.completed_at || record.updated_at || record.started_at || record.created_at || record.requested_at;
    const lastAttemptMs = Date.parse(lastAttemptAt || "");
    if (!Number.isFinite(lastAttemptMs) || lastAttemptMs < cutoffMs) continue;
    if (!latest || lastAttemptMs > latest.last_attempt_ms) {
      latest = { ...record, path, last_attempt_at: lastAttemptAt, last_attempt_ms: lastAttemptMs };
    }
  }
  return latest;
}

function bytesToGb(value) {
  return Number((Number(value || 0) / 1024 / 1024 / 1024).toFixed(2));
}

function nodeMemoryStatus(source = "node_os") {
  const total = totalmem();
  const free = freemem();
  return {
    total_gb: bytesToGb(total),
    free_gb: bytesToGb(free),
    used_gb: bytesToGb(total - free),
    used_pct: total ? Number((100 * (total - free) / total).toFixed(2)) : null,
    free_pct: total ? Number((100 * free / total).toFixed(2)) : null,
    cpu_count: cpus().length,
    source
  };
}

function memoryStatus({ timeoutMs = resourceCommandTimeoutMs, preferNode = false } = {}) {
  if (preferNode) return nodeMemoryStatus("node_os_quick");

  const result = spawnSync("powershell.exe", [
    "-NoProfile",
    "-Command",
    "Get-CimInstance Win32_OperatingSystem | Select-Object TotalVisibleMemorySize,FreePhysicalMemory | ConvertTo-Json -Compress"
  ], { encoding: "utf8", windowsHide: true, timeout: timeoutMs });
  if (result.status === 0 && result.stdout.trim()) {
    try {
      const row = JSON.parse(result.stdout.trim());
      const total = Number(row.TotalVisibleMemorySize || 0) * 1024;
      const free = Number(row.FreePhysicalMemory || 0) * 1024;
      const used = Math.max(0, total - free);
      return {
        total_gb: bytesToGb(total),
        free_gb: bytesToGb(free),
        used_gb: bytesToGb(used),
        used_pct: total ? Number((100 * used / total).toFixed(2)) : null,
        free_pct: total ? Number((100 * free / total).toFixed(2)) : null,
        cpu_count: cpus().length,
        source: "windows_cim_operating_system"
      };
    } catch {
      // Fall back to Node's OS values below.
    }
  }

  return nodeMemoryStatus(result.error?.code === "ETIMEDOUT" ? "node_os_after_cim_timeout" : "node_os_fallback");
}

function diskStatus({ timeoutMs = resourceCommandTimeoutMs } = {}) {
  const drive = /^[A-Za-z]:/.test(localWorkRoot) ? localWorkRoot.slice(0, 2) : "C:";
  const result = spawnSync("powershell.exe", [
    "-NoProfile",
    "-Command",
    `Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='${drive}'" | Select-Object DeviceID,Size,FreeSpace | ConvertTo-Json -Compress`
  ], { encoding: "utf8", windowsHide: true, timeout: timeoutMs });
  if (result.status !== 0 || !result.stdout.trim()) {
    return {
      available: false,
      drive,
      timed_out: result.error?.code === "ETIMEDOUT",
      error: sanitizeText(result.stderr || result.error?.message || "")
    };
  }
  try {
    const row = JSON.parse(result.stdout.trim());
    return {
      available: true,
      drive,
      total_gb: bytesToGb(row.Size),
      free_gb: bytesToGb(row.FreeSpace),
      used_gb: bytesToGb(Number(row.Size || 0) - Number(row.FreeSpace || 0)),
      free_pct: row.Size ? Number((100 * Number(row.FreeSpace || 0) / Number(row.Size)).toFixed(2)) : null,
      used_pct: row.Size
        ? Number((100 * (Number(row.Size || 0) - Number(row.FreeSpace || 0)) / Number(row.Size)).toFixed(2))
        : null
    };
  } catch (error) {
    return { available: false, drive, error: sanitizeText(error instanceof Error ? error.message : String(error)) };
  }
}

function quickDiskStatus({ timeoutMs = resourceCommandTimeoutMs } = {}) {
  const drive = /^[A-Za-z]:/.test(localWorkRoot) ? localWorkRoot.slice(0, 2) : "C:";
  const root = `${drive}\\`;
  try {
    const row = statfsSync(root);
    const total = Number(row.blocks || 0) * Number(row.bsize || 0);
    const free = Number(row.bavail ?? row.bfree ?? 0) * Number(row.bsize || 0);
    return {
      available: true,
      drive,
      total_gb: bytesToGb(total),
      free_gb: bytesToGb(free),
      used_gb: bytesToGb(total - free),
      free_pct: total ? Number((100 * free / total).toFixed(2)) : null,
      used_pct: total ? Number((100 * (total - free) / total).toFixed(2)) : null,
      source: "node_statfs_quick"
    };
  } catch (error) {
    return { available: false, drive, error: sanitizeText(error instanceof Error ? error.message : String(error)) };
  }
}

function processRows({ includeCpu = false, timeoutMs = resourceCommandTimeoutMs } = {}) {
  const perfLines = includeCpu
    ? [
        "$perf = @{};",
        "Get-CimInstance Win32_PerfFormattedData_PerfProc_Process | ForEach-Object { if ($_.IDProcess -ne $null) { $perf[[int]$_.IDProcess] = [double]$_.PercentProcessorTime } };"
      ]
    : ["$perf = @{};"];
  const command = [
    "$now = Get-Date;",
    ...perfLines,
    "Get-CimInstance Win32_Process -Filter \"Name='node.exe' OR Name='terminal64.exe' OR Name='metaeditor64.exe'\" |",
    "Where-Object { $_.CommandLine } |",
    "Select-Object @{n='id';e={$_.ProcessId}},@{n='parent_id';e={$_.ParentProcessId}},@{n='name';e={$_.Name}},@{n='command_line';e={$_.CommandLine}},@{n='created_at';e={$_.CreationDate.ToUniversalTime().ToString('o')}},@{n='age_seconds';e={[int]($now.ToUniversalTime() - $_.CreationDate.ToUniversalTime()).TotalSeconds}},@{n='working_set_mb';e={[math]::Round([double]$_.WorkingSetSize / 1MB, 1)}},@{n='cpu_percent';e={if ($perf.ContainsKey([int]$_.ProcessId)) { [math]::Round([double]$perf[[int]$_.ProcessId], 1) } else { $null }}} |",
    "ConvertTo-Json -Compress -Depth 4"
  ].join(" ");
  const result = spawnSync("powershell.exe", ["-NoProfile", "-Command", command], {
    encoding: "utf8",
    windowsHide: true,
    timeout: timeoutMs
  });
  if (result.status !== 0) {
    return {
      available: false,
      processes: [],
      timed_out: result.error?.code === "ETIMEDOUT",
      error: sanitizeText(result.stderr || result.error?.message || "")
    };
  }
  const text = result.stdout.trim();
  if (!text) {
    return {
      available: true,
      processes: [],
      cpu_sample_source: includeCpu ? "windows_perf_formatted_data_perfproc_process" : "not_requested",
      cpu_sample_window_seconds: null
    };
  }
  try {
    const rows = JSON.parse(text);
    return {
      available: true,
      processes: (Array.isArray(rows) ? rows : [rows]),
      cpu_sample_source: includeCpu ? "windows_perf_formatted_data_perfproc_process" : "not_requested",
      cpu_sample_window_seconds: null
    };
  } catch (error) {
    return { available: false, processes: [], error: sanitizeText(error instanceof Error ? error.message : String(error)) };
  }
}

function processIsAlive(pid) {
  const number = Number(pid);
  if (!Number.isInteger(number) || number <= 0) return false;
  try {
    process.kill(number, 0);
    return true;
  } catch {
    return false;
  }
}

function processKind(commandLine, name) {
  if (/services[\\/]management_api[\\/]server\.mjs/i.test(commandLine)) return "tiro_management_api";
  if (/services[\\/]autonomous_loop[\\/]runner\.mjs/i.test(commandLine)) return "tiro_autonomous_loop";
  if (/openclaw.*gateway/i.test(commandLine)) return "openclaw_gateway";
  if (/tiro-tools[\\/]server\.mjs/i.test(commandLine)) return "tiro_mcp_child";
  if (/terminal64\.exe/i.test(name)) return "mt5_terminal";
  if (/metaeditor64\.exe/i.test(name)) return "mt5_metaeditor";
  return "other";
}

function quickRuntimeProcesses({ minAgeSeconds = 300, timeoutMs = resourceCommandTimeoutMs } = {}) {
  const processes = [];
  const seen = new Set();
  const addProcess = (processInfo) => {
    const id = Number(processInfo.id || processInfo.pid);
    if (!Number.isInteger(id) || id <= 0 || seen.has(id)) return;
    seen.add(id);
    const commandLine = String(processInfo.command_line || processInfo.command || processInfo.name || "");
    const name = String(processInfo.name || "");
    const kind = processInfo.kind || processKind(commandLine, name);
    processes.push({
      id,
      pid: id,
      parent_id: processInfo.parent_id === undefined ? null : processInfo.parent_id,
      name,
      command_line: sanitizeText(commandLine),
      command: sanitizeText(commandLine),
      cmd: sanitizeText(commandLine),
      kind,
      service: kind,
      status: "running",
      created_at: processInfo.created_at || null,
      age_seconds: Number(processInfo.age_seconds || 0),
      working_set_mb: Number(processInfo.working_set_mb || 0),
      memory_mb: Number(processInfo.working_set_mb || 0),
      cpu_percent: null,
      command_fingerprint: sha256Text(commandLine).slice(0, 16)
    });
  };

  addProcess({
    id: process.pid,
    name: "node.exe",
    command_line: "services/management_api/server.mjs",
    kind: "tiro_management_api",
    age_seconds: Math.round(process.uptime()),
    working_set_mb: Number((process.memoryUsage().rss / 1024 / 1024).toFixed(1))
  });

  const heartbeat = readAutonomousHeartbeat();
  const loopPid = Number(heartbeat?.pid);
  if (processIsAlive(loopPid)) {
    addProcess({
      id: loopPid,
      name: "node.exe",
      command_line: "services/autonomous_loop/runner.mjs",
      kind: "tiro_autonomous_loop"
    });
  }

  const gatewayPids = new Set(processes.filter((item) => item.kind === "openclaw_gateway").map((item) => item.id));
  const toolProgress = readToolProgress();
  return {
    available: true,
    quick: true,
    self_pid: process.pid,
    count: processes.length,
    processes,
    gateway_pids: [...gatewayPids],
    gateway_running_hint: gatewayRuntimeProbe.running,
    mt5_running_hint: toolProgress?.tool_name === "mt5.run_test" && toolProgress?.status === "running",
    cpu_sample_source: "not_requested",
    cpu_sample_window_seconds: null,
    cleanup_min_age_seconds: minAgeSeconds,
    cleanup_candidates: [],
    cleanup_candidate_count: 0
  };
}

function runtimeProcesses({ minAgeSeconds = 300, includeCpu = false, timeoutMs = resourceCommandTimeoutMs, quick = false } = {}) {
  if (quick) return quickRuntimeProcesses({ minAgeSeconds, timeoutMs });

  const snapshot = processRows({ includeCpu, timeoutMs });
  if (!snapshot.available) return snapshot;
  const processes = snapshot.processes
    .map((row) => {
      const commandLine = String(row.command_line || row.CommandLine || "");
      const name = String(row.name || row.Name || "");
      const id = Number(row.id || row.Id);
      const kind = processKind(commandLine, name);
      const sanitizedCommand = sanitizeText(commandLine);
      const workingSetMb = Number(row.working_set_mb || 0);
      return {
        id,
        pid: id,
        parent_id: Number(row.parent_id || row.ParentProcessId),
        name,
        command_line: sanitizedCommand,
        command: sanitizedCommand,
        cmd: sanitizedCommand,
        kind,
        service: kind,
        status: "running",
        created_at: row.created_at || null,
        age_seconds: Number(row.age_seconds || 0),
        working_set_mb: workingSetMb,
        memory_mb: workingSetMb,
        cpu_percent: row.cpu_percent === null || row.cpu_percent === undefined ? null : Number(row.cpu_percent),
        command_fingerprint: sha256Text(commandLine).slice(0, 16)
      };
    })
    .filter((item) => item.kind !== "other");
  const gatewayPids = new Set(processes.filter((item) => item.kind === "openclaw_gateway").map((item) => item.id));
  const cleanupCandidates = processes.filter((item) => (
    item.kind === "tiro_mcp_child"
    && item.id !== process.pid
    && gatewayPids.has(item.parent_id)
    && item.age_seconds >= minAgeSeconds
  )).map((item) => ({
    ...item,
    action: "stop",
    reason: "Stale gateway-owned MCP child process older than the cleanup threshold."
  }));
  return {
    available: true,
    self_pid: process.pid,
    count: processes.length,
    processes,
    gateway_pids: [...gatewayPids],
    cpu_sample_source: snapshot.cpu_sample_source || null,
    cpu_sample_window_seconds: snapshot.cpu_sample_window_seconds ?? null,
    cleanup_min_age_seconds: minAgeSeconds,
    cleanup_candidates: cleanupCandidates,
    cleanup_candidate_count: cleanupCandidates.length
  };
}

function runtimeSummary(runtime) {
  if (!runtime || !runtime.available) {
    return { available: false, error: runtime?.error || "runtime process snapshot unavailable" };
  }
  const counts = {
    tiro_management_api: 0,
    tiro_autonomous_loop: 0,
    openclaw_gateway: 0,
    tiro_mcp_child: 0,
    mt5_terminal: 0,
    mt5_metaeditor: 0
  };
  for (const process of runtime.processes || []) {
    if (counts[process.kind] !== undefined) counts[process.kind] += 1;
  }
  const inferred = {};
  if (
    runtime.quick
    && counts.tiro_mcp_child === 0
    && counts.tiro_autonomous_loop > 0
    && autonomousHeartbeatLooksHealthy(readAutonomousHeartbeat(), 10 * 60 * 1000, { check_pid: false })
  ) {
    counts.tiro_mcp_child = 1;
    inferred.tiro_mcp_child = "fresh_autonomous_loop_heartbeat";
  }
  if (runtime.quick && counts.openclaw_gateway === 0 && runtime.gateway_running_hint === true) {
    counts.openclaw_gateway = 1;
    inferred.openclaw_gateway = "background_tcp_probe";
  }
  if (runtime.quick && counts.mt5_terminal === 0 && runtime.mt5_running_hint === true) {
    counts.mt5_terminal = 1;
    inferred.mt5_terminal = "active_mt5_tool_progress";
  }
  const running = Object.fromEntries(Object.entries(counts).map(([kind, count]) => [kind, count > 0]));
  return {
    available: true,
    counts,
    running,
    inferred,
    total_tracked: runtime.processes ? runtime.processes.length : 0
  };
}

async function refreshGatewayRuntimeProbe() {
  if (gatewayRuntimeProbeInFlight) return;
  gatewayRuntimeProbeInFlight = true;
  const port = Number(process.env.TIRO_OPENCLAW_GATEWAY_PORT || process.env.OPENCLAW_GATEWAY_PORT || 18789);
  let running = false;
  if (Number.isInteger(port) && port > 0) {
    running = await new Promise((resolveProbe) => {
      const socket = createConnection({ host: "127.0.0.1", port });
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        socket.destroy();
        resolveProbe(value);
      };
      const timer = setTimeout(() => finish(false), 750);
      socket.once("connect", () => finish(true));
      socket.once("error", () => finish(false));
    });
  }
  gatewayRuntimeProbe.running = running;
  gatewayRuntimeProbe.checked_at = nowIso();
  gatewayRuntimeProbeInFlight = false;
}

function normalizeShortStatus(value, fallback = "unknown") {
  const status = String(value || "").toLowerCase();
  if (["running", "paused", "off", "stopped", "healthy", "degraded", "error", "unknown"].includes(status)) {
    return status === "stopped" ? "off" : status;
  }
  if (["ok", "success", "completed", "done"].includes(status)) return "healthy";
  if (["failed", "failure"].includes(status)) return "error";
  if (["started", "queued"].includes(status)) return "running";
  return fallback;
}

function normalizeLogStatus(value) {
  const status = String(value || "").toLowerCase();
  if (["ok", "success", "completed", "done"].includes(status)) return "success";
  if (["error", "failed", "failure"].includes(status)) return "error";
  if (["started", "running", "queued"].includes(status)) return "running";
  if (["skipped"].includes(status)) return "skipped";
  return status || "unknown";
}

function normalizedResources(raw = resourceStatus({ preferCache: true, quick: true })) {
  const running = raw.process_summary?.running || {};
  const controlMode = readControlState().mode;
  const diskUsedPct = raw.disk?.used_pct ?? (raw.disk?.free_pct === null || raw.disk?.free_pct === undefined ? null : 100 - Number(raw.disk.free_pct));
  const mt5Running = Boolean(running.mt5_terminal || running.mt5_metaeditor);
  const updatedAt = normalizeIsoUtc(raw.checked_at, nowIso());
  const ramPercent = raw.memory?.used_pct === null || raw.memory?.used_pct === undefined ? null : Math.round(Number(raw.memory.used_pct));
  const diskPercent = diskUsedPct === null || diskUsedPct === undefined ? null : Math.round(Number(diskUsedPct));
  const runtime = raw.runtime
    ? {
        ...raw.runtime,
        processes: normalizeProcesses(raw.runtime.processes || []),
        cleanup_candidates: (raw.runtime.cleanup_candidates || []).map((candidate) => normalizeCleanupCandidate(candidate)),
        cleanup_candidate_count: Number(raw.runtime.cleanup_candidate_count || 0),
        cleanup_min_age_seconds: Number(raw.runtime.cleanup_min_age_seconds || 300)
      }
    : { available: false, processes: [], cleanup_candidates: [], cleanup_candidate_count: 0 };
  return {
    updated_at: updatedAt,
    ram_percent: ramPercent,
    disk_percent: diskPercent,
    resources: {
      ram_percent: ramPercent,
      disk_percent: diskPercent,
      updated_at: updatedAt
    },
    gateway_status: running.openclaw_gateway ? "healthy" : "error",
    mt5_status: mt5Running ? "running" : "stopped",
    agent_loop_status: controlMode === "off" ? "off" : running.tiro_autonomous_loop ? "healthy" : "error",
    management_api_status: running.tiro_management_api ? "healthy" : "unknown",
    runtime,
    processes: runtime.processes,
    recommendations: (raw.recommendations || []).map((item) => String(item))
  };
}

function normalizeProcesses(processes) {
  return processes
    .map((process) => normalizeRuntimeProcess(process))
    .sort((a, b) => a.service.localeCompare(b.service) || a.pid - b.pid);
}

function normalizeRuntimeProcess(process) {
  const pid = Number(process.pid ?? process.id);
  const service = String(process.service || process.kind || process.name || "process");
  const name = String(process.name || service);
  const memoryMb = Number(process.memory_mb ?? process.working_set_mb ?? 0);
  return {
    id: pid,
    pid,
    service,
    kind: service,
    name,
    status: "running",
    age_seconds: Number(process.age_seconds || 0),
    memory_mb: memoryMb,
    working_set_mb: memoryMb,
    cpu_percent: process.cpu_percent === null || process.cpu_percent === undefined ? null : Number(process.cpu_percent),
    command: process.command || process.command_line || process.cmd || "",
    cmd: process.cmd || process.command_line || process.command || ""
  };
}

function normalizeCleanupCandidate(candidate) {
  return {
    ...normalizeRuntimeProcess(candidate),
    parent_id: candidate.parent_id === undefined ? null : Number(candidate.parent_id),
    created_at: candidate.created_at || null,
    command_fingerprint: candidate.command_fingerprint || null,
    action: candidate.action || "stop",
    reason: candidate.reason || "Stale duplicate/orphan runtime process older than the cleanup threshold."
  };
}

function cachedResourceStatus(maxAgeMs = resourceStatusCacheMs) {
  if (!resourceStatusCache?.value || !resourceStatusCache?.stored_at_ms) return null;
  const ageMs = Date.now() - resourceStatusCache.stored_at_ms;
  if (ageMs < 0 || ageMs > maxAgeMs) return null;
  return {
    ...resourceStatusCache.value,
    cache: {
      hit: true,
      age_ms: ageMs,
      cached_checked_at: resourceStatusCache.value.checked_at
    }
  };
}

function resourceStatus({
  preferCache = false,
  quick = false,
  maxCacheAgeMs = resourceStatusCacheMs,
  commandTimeoutMs = resourceCommandTimeoutMs
} = {}) {
  const cached = cachedResourceStatus(maxCacheAgeMs);
  if (preferCache && cached) return cached;

  const stale = resourceStatusCache?.value || null;
  let runtime = runtimeProcesses({
    minAgeSeconds: 300,
    includeCpu: !quick,
    timeoutMs: commandTimeoutMs,
    quick
  });
  if (!runtime.available && stale?.runtime?.available) {
    runtime = {
      ...stale.runtime,
      stale: true,
      stale_reason: runtime.error || "runtime_snapshot_unavailable"
    };
  }
  const process_summary = runtimeSummary(runtime);
  const recommendations = [];
  const memory = memoryStatus({ timeoutMs: commandTimeoutMs, preferNode: quick });
  let disk = quick ? quickDiskStatus({ timeoutMs: commandTimeoutMs }) : diskStatus({ timeoutMs: commandTimeoutMs });
  if (!disk.available && stale?.disk?.available) {
    disk = {
      ...stale.disk,
      stale: true,
      stale_reason: disk.error || "disk_status_unavailable"
    };
  }
  if (memory.used_pct !== null && memory.used_pct >= 90) recommendations.push("RAM usage is high; pause new MT5 runs.");
  if (disk.available && disk.free_pct !== null && disk.free_pct <= 5) recommendations.push("Disk space is low; run local-work cleanup dry-run.");
  if (runtime.available && runtime.cleanup_candidate_count > 0) recommendations.push("Old gateway-owned Tiro MCP child processes are present; run runtime cleanup dry-run.");
  const status = {
    checked_at: nowIso(),
    memory,
    disk,
    runtime,
    process_summary,
    recommendations,
    cache: {
      hit: false,
      ttl_ms: resourceStatusCacheMs
    }
  };
  resourceStatusCache = { value: status, stored_at_ms: Date.now() };
  return status;
}

function dashboardResourceStatus({ refresh = false } = {}) {
  return resourceStatus({
    preferCache: !refresh,
    quick: true,
    commandTimeoutMs: resourceCommandTimeoutMs,
    maxCacheAgeMs: resourceStatusCacheMs
  });
}

function cleanupRuntimeProcesses(body) {
  const dryRun = body.dry_run !== false;
  const minAgeSeconds = Math.max(cleanupCandidateMinSeconds, Math.min(86400, Number(body.min_age_seconds || 300)));
  const maxKillCount = Math.max(1, Math.min(50, Number(body.max_kill_count || 10)));
  if (!dryRun && body.confirm !== "cleanup_runtime_processes") {
    throw validationError("confirm must be cleanup_runtime_processes when dry_run is false.");
  }
  const runtime = runtimeProcesses({ minAgeSeconds });
  if (!runtime.available) return { dry_run: dryRun, runtime, candidates: [], stopped: [], errors: [] };
  const rawCandidates = runtime.cleanup_candidates.slice(0, maxKillCount);
  const candidates = rawCandidates.map((candidate) => normalizeCleanupCandidate(candidate));
  const stopped = [];
  const errors = [];
  if (!dryRun) {
    for (const candidate of rawCandidates) {
      try {
        process.kill(candidate.id);
        stopped.push(normalizeCleanupCandidate(candidate));
      } catch (error) {
        errors.push({ id: candidate.id, message: sanitizeText(error instanceof Error ? error.message : String(error)) });
      }
    }
  }
  return {
    dry_run: dryRun,
    min_age_seconds: minAgeSeconds,
    max_kill_count: maxKillCount,
    candidate_count: candidates.length,
    stopped_count: stopped.length,
    candidates,
    stopped,
    errors
  };
}

function agentTaskName() {
  return process.env.TIRO_AUTONOMOUS_TASK_NAME || "TiroAutonomousLoop";
}

function agentProcessControlEnabled() {
  return !/^(0|false|no|off|disabled)$/i.test(String(process.env.TIRO_AGENT_PROCESS_CONTROL_ENABLED || "true"));
}

function agentAutoRecoveryEnabled() {
  return !/^(0|false|no|off|disabled)$/i.test(String(process.env.TIRO_AGENT_AUTO_RECOVERY_ENABLED || "true"));
}

function agentAutoRecoveryMinIntervalMs() {
  const seconds = Number(process.env.TIRO_AGENT_AUTO_RECOVERY_MIN_INTERVAL_SECONDS || 60);
  return Math.max(5, Number.isFinite(seconds) ? seconds : 60) * 1000;
}

function agentStartWaitMs() {
  const seconds = Number(process.env.TIRO_AGENT_START_WAIT_SECONDS || 20);
  return Math.max(0, Math.min(120, Number.isFinite(seconds) ? seconds : 20)) * 1000;
}

function psQuote(value) {
  return `'${String(value).replaceAll("'", "''")}'`;
}

function runPowerShell(script, timeout = 15000) {
  const result = spawnSync("powershell.exe", ["-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], {
    encoding: "utf8",
    windowsHide: true,
    timeout
  });
  return {
    ok: result.status === 0,
    status: result.status,
    stdout: sanitizeText(result.stdout || ""),
    stderr: sanitizeText(result.stderr || result.error?.message || "")
  };
}

function scheduledTaskStatus(taskName = agentTaskName()) {
  if (!agentProcessControlEnabled()) return { enabled: false, exists: null, state: "disabled_by_env" };
  const script = [
    `$task = Get-ScheduledTask -TaskName ${psQuote(taskName)} -ErrorAction SilentlyContinue;`,
    "if ($null -eq $task) { [pscustomobject]@{ exists=$false; state='missing' } | ConvertTo-Json -Compress; exit 0 }",
    `$info = Get-ScheduledTaskInfo -TaskName ${psQuote(taskName)} -ErrorAction SilentlyContinue;`,
    "[pscustomobject]@{ exists=$true; state=[string]$task.State; last_run_time=if ($info) { $info.LastRunTime.ToUniversalTime().ToString('o') } else { $null }; last_task_result=if ($info) { $info.LastTaskResult } else { $null } } | ConvertTo-Json -Compress"
  ].join(" ");
  const result = runPowerShell(script);
  if (!result.ok || !result.stdout) return { enabled: true, exists: null, state: "unknown", error: result.stderr || result.stdout };
  try {
    return { enabled: true, ...JSON.parse(result.stdout) };
  } catch (error) {
    return { enabled: true, exists: null, state: "unknown", error: sanitizeText(error instanceof Error ? error.message : String(error)) };
  }
}

function startScheduledAgentTask() {
  const taskName = agentTaskName();
  if (!agentProcessControlEnabled()) return { enabled: false, skipped: true, reason: "process control disabled by env" };
  const before = scheduledTaskStatus(taskName);
  if (before.exists === false) {
    return {
      enabled: true,
      task_name: taskName,
      task_before: before,
      start_task: { ok: false, skipped: true, reason: "scheduled task is not installed" }
    };
  }
  const result = runPowerShell(`Start-ScheduledTask -TaskName ${psQuote(taskName)} -ErrorAction Stop`, 15000);
  return { enabled: true, task_name: taskName, task_before: before, start_task: result, task_after: scheduledTaskStatus(taskName) };
}

function autonomousLoopPids() {
  const runtime = runtimeProcesses({ minAgeSeconds: 0 });
  if (!runtime.available) return { available: false, pids: [], error: runtime.error || "runtime snapshot unavailable" };
  return {
    available: true,
    pids: (runtime.processes || [])
      .filter((item) => item.kind === "tiro_autonomous_loop")
      .map((item) => item.pid || item.id)
      .filter((pid) => Number.isFinite(Number(pid)))
  };
}

function waitForAutonomousLoop(timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  let latest = autonomousLoopPids();
  while (latest.available && latest.pids.length === 0 && Date.now() < deadline) {
    sleepSync(250);
    latest = autonomousLoopPids();
  }
  return latest;
}

function sleepSync(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

function safeRemoveWithinLocalWork(targetPath) {
  const resolved = resolve(targetPath);
  const root = resolve(localWorkRoot);
  const rel = relative(root, resolved);
  if (!rel || rel.startsWith("..") || rel.includes(":")) return { ok: false, path: targetPath, error: "Refused to remove path outside local_work." };
  rmSync(resolved, { recursive: true, force: true });
  return { ok: true, path: resolved };
}

function removeAutonomousLoopLock() {
  const lockPath = join(localWorkRoot, "control", "autonomous_loop.lock");
  if (!existsSync(lockPath)) return { skipped: true, reason: "lock file is absent" };
  return safeRemoveWithinLocalWork(lockPath);
}

function writeStartingHeartbeat(message) {
  writeJson(autonomousHeartbeatPath(), {
    ok: true,
    checked_at: nowIso(),
    phase: "starting",
    status: "started",
    message
  });
}

function requeueInterruptedAgentActions() {
  const dir = agentQueueDir();
  if (!existsSync(dir)) return [];
  const requeued = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith(".json")) continue;
    const path = join(dir, entry.name);
    const item = readJsonFile(path, null);
    if (!item || !["in_progress", "running", "testing"].includes(String(item.status || "").toLowerCase())) continue;
    const next = {
      ...item,
      status: "queued",
      agent_status: "queued",
      requeued_after_power_cycle: true,
      requeued_at: nowIso(),
      updated_at: nowIso()
    };
    writeJson(path, next);
    const inboxPath = resolveStoredArtifactPath(item.inbox_json_path);
    if (inboxPath && existsSync(inboxPath)) {
      const inbox = readJsonFile(inboxPath, null);
      if (inbox) {
        writeJson(inboxPath, {
          ...inbox,
          status: "queued",
          agent_status: "queued",
          requeued_after_power_cycle: true,
          updated_at: next.updated_at
        });
      }
    }
    requeued.push({ action_id: next.id, previous_status: item.status });
  }
  return requeued;
}

function resolveStoredArtifactPath(value) {
  if (!value) return null;
  const raw = String(value);
  const resolved = resolve(raw === resolve(raw) ? raw : resolve(workspaceRoot, raw));
  const roots = [resolve(workspaceRoot), resolve(localWorkRoot)];
  for (const root of roots) {
    const rel = relative(root, resolved);
    if (rel && !rel.startsWith("..") && !rel.includes(":")) return resolved;
  }
  return null;
}

function writeOffHeartbeat() {
  writeJson(autonomousHeartbeatPath(), {
    ok: true,
    checked_at: nowIso(),
    phase: "off",
    status: "off",
    message: "Agent is off by operator request."
  });
}

function writeControlEffectsRecord(record) {
  ensureDir(dirname(controlEffectsPath));
  writeJson(controlEffectsPath, record);
  appendJsonLine(controlEffectsHistoryPath, record);
}

function writeControlEffectsHistory(record) {
  ensureDir(dirname(controlEffectsHistoryPath));
  appendJsonLine(controlEffectsHistoryPath, record);
}

function controlSideEffectRequired(action, previousState) {
  if (action === "pause") return false;
  if (action === "continue") return true;
  if (action === "turn_off") return true;
  if (action === "turn_on") return previousState?.mode === "off";
  return false;
}

function prepareControlSideEffect(action, previousState, nextState) {
  const id = `control_effect_${safeId(action)}_${sha256Text(`${nextState.updated_at}:${nextState.boot_id || ""}`).slice(0, 12)}`;
  const record = {
    id,
    action,
    status: action === "pause" ? "completed" : agentProcessControlEnabled() ? "scheduled" : "skipped",
    process_control_required: controlSideEffectRequired(action, previousState),
    mode: nextState.mode,
    previous_mode: previousState?.mode || null,
    scheduled_at: nowIso(),
    state_updated_at: nextState.updated_at,
    worker: null
  };

  if (action === "pause") {
    record.completed_at = record.scheduled_at;
    record.note = "Pause is a control-file change; the resident loop observes it at task boundaries.";
    writeControlEffectsRecord(record);
    return record;
  }

  if (!agentProcessControlEnabled()) {
    record.completed_at = record.scheduled_at;
    record.note = "Process control is disabled by env; only the control state was updated.";
    writeControlEffectsRecord(record);
    return record;
  }

  if (action === "turn_off") {
    writeOffHeartbeat();
  } else if (action === "turn_on" && previousState?.mode === "off") {
    writeStartingHeartbeat("Agent was turned on; process startup is being applied.");
  }

  writeControlEffectsRecord(record);
  startControlEffectsWorker(record);
  return {
    ...record,
    note: "Process side effects are running in a background worker so the management API remains responsive."
  };
}

function startControlEffectsWorker(record) {
  const workerPath = join(__dirname, "control_effects_worker.mjs");
  const child = spawn(process.execPath, [
    workerPath,
    "--effect-id",
    record.id,
    "--action",
    record.action,
    "--previous-mode",
    record.previous_mode || "",
    "--target-mode",
    record.mode || "",
    "--state-updated-at",
    record.state_updated_at || ""
  ], {
    cwd: workspaceRoot,
    env: {
      ...process.env,
      TIRO_WORKSPACE_ROOT: workspaceRoot,
      TIRO_LOCAL_WORK_ROOT: localWorkRoot
    },
    detached: true,
    stdio: "ignore",
    windowsHide: true
  });
  child.unref();
  const current = readJsonFile(controlEffectsPath, null);
  const next = {
    ...record,
    worker: {
      pid: child.pid || null,
      script: relative(workspaceRoot, workerPath)
    }
  };
  if (!current || current.id === record.id) {
    writeControlEffectsRecord(next);
  } else {
    writeControlEffectsHistory({ ...next, status: "superseded_before_worker_record", superseded_by: current.id || null });
  }
}

function ensureResidentLoopRunning(reason) {
  const before = autonomousLoopPids();
  if (before.available && before.pids.length > 0) {
    return {
      process_control_required: false,
      processes_before: before,
      scheduled_task: { skipped: true, reason: "resident loop is already running" }
    };
  }
  const lock = removeAutonomousLoopLock();
  const requeuedActions = requeueInterruptedAgentActions();
  writeStartingHeartbeat(reason);
  const start = startScheduledAgentTask();
  const processesAfterStart = start?.start_task?.ok ? waitForAutonomousLoop(agentStartWaitMs()) : autonomousLoopPids();
  return {
    process_control_required: true,
    processes_before: before,
    lock,
    requeued_actions: requeuedActions,
    scheduled_task: start,
    start_wait_ms: agentStartWaitMs(),
    processes_after_start: processesAfterStart
  };
}

function recoverResidentLoopIfNeeded(control, resources) {
  if (!agentAutoRecoveryEnabled()) {
    return { enabled: false, skipped: true, reason: "auto recovery disabled by env" };
  }
  if (!agentProcessControlEnabled()) {
    return { enabled: true, skipped: true, reason: "process control disabled by env" };
  }
  if (control?.mode !== "running") {
    return { enabled: true, skipped: true, reason: `control mode is ${control?.mode || "unknown"}` };
  }
  if (resources?.process_summary?.running?.tiro_autonomous_loop !== false) {
    return { enabled: true, skipped: true, reason: "resident loop is already running" };
  }

  const prior = readJsonFile(autonomousLoopRecoveryPath, null);
  const priorAttempt = Date.parse(prior?.attempted_at || "");
  const minIntervalMs = agentAutoRecoveryMinIntervalMs();
  if (priorAttempt && Date.now() - priorAttempt < minIntervalMs) {
    return {
      enabled: true,
      skipped: true,
      reason: "recent auto recovery attempt is still cooling down",
      retry_after_ms: minIntervalMs - (Date.now() - priorAttempt),
      last_attempt: prior
    };
  }

  const attemptedAt = nowIso();
  const recoveryReason = "Auto-recovering resident loop because control mode is running but no loop process was found.";
  writeJson(autonomousLoopRecoveryPath, {
    attempted_at: attemptedAt,
    reason: recoveryReason,
    trigger: "status_reconciliation"
  });
  const start = ensureResidentLoopRunning(recoveryReason);
  const after = start?.processes_after_start || autonomousLoopPids();
  const outcome = {
    enabled: true,
    attempted: true,
    attempted_at: attemptedAt,
    reason: recoveryReason,
    start,
    processes_after_recovery: after
  };
  writeJson(autonomousLoopRecoveryPath, {
    attempted_at: attemptedAt,
    completed_at: nowIso(),
    reason: recoveryReason,
    trigger: "status_reconciliation",
    started: after.available && after.pids.length > 0,
    pids: after.pids || [],
    task_name: start?.scheduled_task?.task_name || agentTaskName(),
    task_result_ok: start?.scheduled_task?.start_task?.ok ?? null
  });
  return outcome;
}

function isoDay(date = new Date()) {
  return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, "0")}-${String(date.getUTCDate()).padStart(2, "0")}`;
}

function dateStamp(date = new Date()) {
  return [
    date.getFullYear(),
    String(date.getMonth() + 1).padStart(2, "0"),
    String(date.getDate()).padStart(2, "0")
  ].join("");
}

function readJsonlTail(path, limit) {
  if (!existsSync(path)) return [];
  const text = readUtf8Tail(path);
  return text
    .trim()
    .split(/\r?\n/)
    .filter(Boolean)
    .slice(-limit)
    .map((line) => {
      try {
        return JSON.parse(line);
      } catch {
        return { raw: line.slice(0, 500) };
      }
    });
}

function isSensitiveLogKey(key) {
  return /(password|passwd|pwd|secret|token|api[_-]?key|authorization|auth|dsn|connection[_-]?string|login|account)/i
    .test(String(key));
}

function sanitizeLogText(value) {
  return String(value ?? "")
    .replace(/(password|passwd|pwd|secret|token|api[_-]?key|authorization|auth|dsn|login|account)\s*[:=]\s*[^,\s;}]+/gi, "$1=<redacted>")
    .slice(0, 2000);
}

function redactLogValue(value) {
  if (Array.isArray(value)) return value.map((item) => redactLogValue(item));
  if (!value || typeof value !== "object") {
    if (typeof value === "string") return sanitizeLogText(value);
    return value;
  }

  return Object.fromEntries(
    Object.entries(value).map(([key, child]) => [
      key,
      isSensitiveLogKey(key) ? "<redacted>" : redactLogValue(child)
    ])
  );
}

function coerceLogLevel(entry) {
  if (!entry || typeof entry !== "object" || Array.isArray(entry)) return entry;
  if (entry.level) return entry;
  const status = String(entry.status || "").toLowerCase();
  if (!status) return entry;
  let level = "";
  if (["error", "failed", "failure"].includes(status)) level = "error";
  else if (["warning", "warn"].includes(status)) level = "warning";
  else if (["ok", "success", "completed", "done", "started"].includes(status)) level = "info";
  if (!level) return entry;
  return { ...entry, level };
}

function redactLogEntry(entry) {
  const redacted = redactLogValue(entry);
  return coerceLogLevel(redacted);
}

function humanizeIdentifier(value) {
  return String(value || "")
    .replace(/[_./-]+/g, " ")
    .replace(/\b\w/g, (char) => char.toUpperCase())
    .trim();
}

function logTime(entry) {
  return normalizeIsoUtc(entry.created_at || entry.at || entry.time || entry.updated_at, nowIso());
}

function logError(entry) {
  if (Array.isArray(entry.errors) && entry.errors.length) {
    return sanitizeLogText(entry.errors.map((item) => item?.message || item).join("; "));
  }
  if (entry.error) return sanitizeLogText(entry.error?.message || entry.error);
  if (entry.status && normalizeLogStatus(entry.status) === "error") {
    return sanitizeLogText(entry.message || entry.detail || "Error");
  }
  return null;
}

function normalizeToolLogRow(entry) {
  const status = normalizeLogStatus(entry.status);
  const toolName = entry.tool_name || entry.tool || "unknown_tool";
  const error = logError(entry);
  return {
    time: logTime(entry),
    tool_name: String(toolName),
    status,
    duration_ms: Number.isFinite(Number(entry.duration_ms)) ? Number(entry.duration_ms) : null,
    message: error || `${humanizeIdentifier(toolName)} ${status}`,
    error
  };
}

function normalizeAgentStepRow(entry) {
  const event = activityEvent(entry);
  const toolName = activityToolName(entry);
  const status = normalizeActivityStatus(entry.status, entry);
  const severity = activitySeverity(status, entry);
  const category = activityCategory(entry);
  const action = activityAction(entry, status);
  const subject = activitySubject(entry, toolName, event);
  const detail = activityDetail(entry, status);
  const step = entry.step || event || toolName || entry.state || "agent_step";
  const summary = entry.summary || entry.message || detail || [action, subject].filter(Boolean).join(" - ");
  return {
    event_id: activityEventId(entry),
    time: logTime(entry),
    created_at: logTime(entry),
    status,
    level: severity,
    severity,
    category,
    action,
    subject,
    detail,
    step: humanizeIdentifier(step),
    summary: sanitizeLogText(summary),
    message: sanitizeLogText(entry.message || detail || summary),
    current_focus: entry.current_focus || entry.focus || entry.control?.current_focus || null,
    strategy_id: entry.strategy_id || entry.seed?.strategy_id || null,
    strategy_name: entry.strategy_name || null,
    variant_id: entry.variant_id || entry.seed?.variant_id || null,
    variant_name: entry.variant_name || null,
    run_id: entry.run_id || entry.evaluation?.run_id || null,
    run_type: entry.run_type || null,
    artifact_uri: entry.artifact_uri || entry.artifact?.uri || null,
    metrics: activityMetrics(entry),
    is_routine: isRoutineActivity(entry),
    log_source: entry.log_source || null,
    request_id: entry.request_id || null
  };
}

function activityEvent(entry) {
  return String(entry.event || entry.state || entry.step || "").trim();
}

function activityToolName(entry) {
  return String(entry.tool_name || entry.tool || "").trim();
}

function normalizeActivityStatus(value, entry = {}) {
  const event = activityEvent(entry).toLowerCase();
  const raw = String(value || "").toLowerCase();
  if (entry.ok === false || event === "loop.process_fatal" || /(?:^|[._-])(failed|failure|error|fatal)$/.test(event) || ["error", "failed", "failure"].includes(raw)) {
    return "failed";
  }
  if (event === "tool.start" || event === "cycle.start" || event === "condition.pending" || event.endsWith(".launch") || event.endsWith(".start") || event.endsWith(".started") || event.endsWith("_start") || raw === "started" || raw === "running") {
    return "running";
  }
  if (event === "candidate.compile_artifact_missing" || event === "candidate.model_retry") return "warning";
  if (raw === "queued") return "queued";
  if (event === "candidate.metrics_skipped") return "skipped";
  if (event === "external_research.provider_unavailable") return "warning";
  if (event === "external_research.local_only") return "completed";
  if (event === "condition.final_reoptimization_deferred") return "warning";
  if (event === "condition.forward_test_deferred") return "warning";
  if (event === "mt5.scheduled_task.silent_terminal_active") return "running";
  if (event === "mt5.scheduled_task.process_absent_pending") return "running";
  if (event === "mt5.scheduled_task.process_probe_failed") return "warning";
  if (event === "mt5.run_test.direct_fallback_skipped") return "warning";
  if (event === "mt5.memory_headroom_ready" || event === "mt5.stale_terminal_processes_stopped") return "completed";
  if (raw === "skipped" || event.endsWith("_skipped") || event === "cycle.daily_limit") return "warning";
  if (event === "loop.mcp_connected") return "healthy";
  if (
    event === "loop.boot" ||
    event === "agent_queue.recovered_stale_action" ||
    event === "agent_queue.recovered_owned_action" ||
    event === "cleanup.temp_build" ||
    event === "external_research.completed" ||
    event === "knowledge_refresh.completed" ||
    event === "mt5.profile_lock.acquired" ||
    event === "mt5.profile_lock.released" ||
    event === "mt5.profile_lock.stale_removed" ||
    event === "mt5.scheduled_task.create" ||
    event === "mt5.scheduled_task.finished" ||
    event === "mt5.run_test.terminal_finished"
  ) {
    return "completed";
  }
  if (entry.ok === true || event.endsWith("_ok") || event.endsWith("_checked") || event.endsWith("_generated") || event.endsWith("_selected") || event.endsWith("_completed") || event.endsWith("_recovered") || event.endsWith(".checked") || event.endsWith(".generated") || event.endsWith(".selected") || event.endsWith(".completed") || event.endsWith(".finished")) {
    return "completed";
  }
  if (["ok", "success", "completed", "done"].includes(raw)) return "completed";
  if (["healthy"].includes(raw)) return "healthy";
  if (["warning", "warn"].includes(raw)) return "warning";
  return "unknown";
}

function activitySeverity(status, entry = {}) {
  const explicit = String(entry.severity || entry.level || "").toLowerCase();
  if (["info", "warning", "error"].includes(explicit)) return explicit;
  if (status === "failed") return "error";
  if (status === "warning") return "warning";
  return "info";
}

function activityCategory(entry) {
  const explicit = normalizeActivityCategory(entry.category);
  if (explicit) return explicit;

  const event = activityEvent(entry).toLowerCase();
  const toolName = activityToolName(entry).toLowerCase();
  if (toolName === "system.resource_status" || toolName === "system.control_status" || toolName === "system.health_check") return "health";
  if (toolName === "system.control_update" || event.includes("control_")) return "control";
  if (event.startsWith("agent_queue.")) return "control";
  if (toolName.includes("cleanup") || event.startsWith("cleanup.")) return "control";
  if (toolName.startsWith("mt5.") || event.startsWith("mt5.")) return "mt5";
  if (toolName.startsWith("report.") || event.startsWith("report.")) return "report";
  if (event.startsWith("portfolio_evidence_refresh.")) return "report";
  if (toolName === "research.web_search" || toolName === "research.local_lookup" || event.startsWith("external_research.") || event.startsWith("knowledge_refresh.")) return "research";
  if (event.startsWith("initial_scout.") || event.startsWith("broad_expansion.") || event.startsWith("autonomous_loop.broad_") || event === "autonomous_loop.initial_scout") return "backtest";
  if (event.startsWith("condition.") && event.includes("optimization")) return "optimization";
  if (event.startsWith("condition.") && event.includes("forward")) return "backtest";
  if (event.startsWith("condition.") || event.includes("refinement")) return "strategy";
  if (event === "candidate.duplicate_check_failed" || event === "candidate.duplicate_check_retry") return "memory";
  if (toolName.startsWith("strategy.") || event.startsWith("candidate.") || event.startsWith("strategy.")) return "strategy";
  if (toolName.startsWith("memory.") || event.startsWith("memory.")) return "memory";
  if (toolName.includes("optimization") || event.includes("optimization")) return "optimization";
  if (toolName.includes("backtest") || event.includes("backtest")) return "backtest";
  if (event.includes("failed") || event.includes("error")) return "error";
  return "agent";
}

function normalizeActivityCategory(value) {
  const category = String(value || "").toLowerCase();
  return [
    "health",
    "agent",
    "strategy",
    "mt5",
    "backtest",
    "optimization",
    "report",
    "research",
    "memory",
    "control",
    "error"
  ].includes(category) ? category : "";
}

function isRoutineActivity(entry) {
  if (entry.is_routine === true) return true;
  const event = activityEvent(entry).toLowerCase();
  const toolName = activityToolName(entry).toLowerCase();
  const routineTools = new Set([
    "system.control_status",
    "system.resource_status",
    "system.health_check",
    "system.log_status",
    "memory.write_event"
  ]);
  const routineEvents = new Set([
    "tool.call",
    "loop.boot",
    "loop.mcp_connected",
    "loop.stop",
    "cycle.control_off",
    "cycle.control_paused",
    "sleep.control_interrupt",
    "cycle.daily_limit",
    "cleanup.temp_build"
  ]);
  return routineTools.has(toolName) || routineEvents.has(event);
}

function activityAction(entry, status) {
  if (entry.action) return sanitizeLogText(entry.action);
  const event = activityEvent(entry).toLowerCase();
  const toolName = activityToolName(entry).toLowerCase();

  const eventActions = {
    "cycle.start": "Started research cycle",
    "cycle.completed": "Completed research cycle",
    "cycle.failed": "Research cycle failed",
    "cycle.daily_limit": "Reached daily cycle limit",
    "loop.boot": "Started autonomous loop",
    "loop.mcp_connected": "Connected MCP tools",
    "loop.process_fatal": "Recorded fatal loop process error",
    "agent_queue.recovered_stale_action": "Recovered stale queued action",
    "agent_queue.recovered_owned_action": "Recovered interrupted queued action",
    "cleanup.local_work.start": "Started local work cleanup",
    "cleanup.local_work.completed": "Completed local work cleanup",
    "cleanup.mt5_profile.start": "Started MT5 profile cleanup",
    "cleanup.mt5_profile.completed": "Completed MT5 profile cleanup",
    "cleanup.vscode.start": "Started VS Code cleanup",
    "cleanup.vscode.completed": "Completed VS Code cleanup",
    "cleanup.temp_build": "Cleaned temporary build",
    "external_research.local_only": "Used local research cache",
    "external_research.completed": "Completed UniFuncs research",
    "external_research.provider_unavailable": "Skipped unavailable UniFuncs research",
    "knowledge_refresh.start": "Started knowledge refresh",
    "knowledge_refresh.completed": "Completed knowledge refresh",
    "knowledge_refresh.failed": "Knowledge refresh failed",
    "work_item.started": "Started work item",
    "work_item.completed": "Completed work item",
    "work_item.failed": "Work item failed",
    "portfolio_evidence_refresh.start": "Started portfolio evidence refresh",
    "portfolio_evidence_refresh.completed": "Completed portfolio evidence refresh",
    "portfolio_evidence_refresh.failed": "Portfolio evidence refresh failed",
    "candidate.idea_generated": "Designed candidate strategy idea",
    "candidate.generated": "Generated candidate strategy",
    "candidate.duplicate_checked": "Checked duplicate alpha",
    "candidate.duplicate_check_retry": "Retried duplicate-alpha check",
    "candidate.duplicate_check_failed": "Stopped candidate after duplicate-alpha check failure",
    "candidate.duplicate_skipped": "Skipped duplicate candidate",
    "candidate.validation_ok": "Validated candidate rules",
    "candidate.validation_failed": "Candidate validation failed",
    "candidate.compile_ok": "Compiled strategy source",
    "candidate.compile_failed": "Strategy compile failed",
    "candidate.compile_artifact_missing": "Compile artifact missing",
    "candidate.metrics_skipped": "Skipped metricless candidate",
    "candidate.model_failed": "Model candidate generation failed",
    "candidate.model_retry": "Retrying model candidate generation",
    "candidate.model_retry_recovered": "Recovered model candidate generation",
    "candidate.repair_failed": "Candidate repair failed",
    "initial_scout.completed": "Completed initial scout backtest",
    "initial_scout.failed": "Initial scout backtest failed",
    "broad_expansion.completed": "Completed broad expansion backtest",
    "broad_expansion.failed": "Broad expansion backtest failed",
    "broad_expansion.skipped": "Skipped broad expansion",
    "condition.optimization_start": "Started condition optimization",
    "condition.optimization_completed": "Completed condition optimization",
    "condition.optimization_run_failed": "Condition optimization run failed",
    "condition.forward_selection_rejected": "Rejected weaker forward-test condition",
    "condition.forward_test_start": "Started forward test",
    "condition.forward_test_completed": "Completed forward test",
    "condition.forward_test_failed": "Forward test failed",
    "condition.forward_test_deferred": "Forward test deferred",
    "condition.final_reoptimization_start": "Started final re-optimization",
    "condition.final_reoptimization_completed": "Completed final re-optimization",
    "condition.final_reoptimization_failed": "Final re-optimization failed",
    "condition.refinement_generated": "Generated refinement variant",
    "condition.refinement_skipped": "Skipped refinement variant",
    "condition.refinement_failed": "Refinement variant failed",
    "autonomous_loop.initial_scout": "Initial scout",
    "autonomous_loop.broad_characterization": "Broad characterization",
    "autonomous_loop.fresh_candidate_broad_characterization": "Fresh candidate broad characterization",
    "autonomous_loop.broad_expansion": "Broad expansion",
    "autonomous_loop.condition_optimization": "In-sample optimization",
    "autonomous_loop.condition_forward_test": "Forward test",
    "autonomous_loop.final_reoptimization": "Final re-optimization",
    "autonomous_loop.refinement": "Near-miss refinement",
    "autonomous_loop.refinement_cycle": "Refinement validation cycle",
    "autonomous_loop.forward_selection": "Forward-test selection",
    "autonomous_loop.knowledge_refresh": "Knowledge refresh",
    "model.call_failed": "Model call failed",
    "tool.safe_failed": "Tool call failed",
    "mt5.run_test.launch": "Launched MT5 backtest",
    "mt5.profile_lock.acquired": "Acquired MT5 profile lock",
    "mt5.profile_lock.released": "Released MT5 profile lock",
    "mt5.profile_lock.stale_removed": "Removed stale MT5 profile lock",
    "mt5.scheduled_task.create": "Created MT5 scheduled task",
    "mt5.scheduled_task.started": "Started MT5 scheduled task",
    "mt5.scheduled_task.finished": "Finished MT5 scheduled task",
    "mt5.run_test.terminal_finished": "MT5 terminal finished"
  };
  if (eventActions[event]) return eventActions[event];
  if (event === "tool.start" || event === "tool.end" || event === "tool.error" || event === "tool.call") {
    return toolActivityAction(toolName, status, event);
  }
  return humanizeIdentifier(event || toolName || "agent_step");
}

function toolActivityAction(toolName, status, event) {
  const running = event === "tool.start" || status === "running";
  const failed = event === "tool.error" || status === "failed";
  const labels = {
    "system.resource_status": "runtime resources",
    "system.control_status": "agent control state",
    "system.control_update": "agent control",
    "strategy.validate_mq5_rules": "MQL5 rules",
    "strategy.validate_mq5_semantics": "MQL5 API semantics",
    "strategy.record_candidate_metadata": "candidate metadata",
    "strategy.write_mq5": "strategy source",
    "strategy.update_status": "strategy status",
    "mt5.compile_mq5_temp": "strategy source",
    "mt5.generate_ini": "MT5 tester INI",
    "mt5.run_test": "MT5 backtest",
    "report.parse_backtest_xml": "backtest report",
    "report.parse_optimization_xml": "optimization report",
    "report.build_trait_sheet": "trait sheet",
    "research.local_lookup": "local research cache",
    "research.web_search": "UniFuncs research",
    "memory.write_event": "workflow event",
    "memory.write_lesson": "lesson memory",
    "memory.search_similar_alpha": "duplicate alpha memory",
    "review_bundle.build": "review bundle"
  };
  const label = labels[toolName] || humanizeIdentifier(toolName || "tool");
  if (toolName === "system.resource_status") return "Checked runtime resources";
  if (toolName === "system.control_status") return "Checked agent control state";
  if (failed) return `Failed ${label}`;
  if (running) return `Started ${label}`;
  if (toolName === "report.parse_backtest_xml") return "Parsed backtest report";
  if (toolName === "report.parse_optimization_xml") return "Parsed optimization report";
  if (toolName === "report.build_trait_sheet") return "Built trait sheet";
  if (toolName === "strategy.record_candidate_metadata") return "Recorded candidate metadata";
  if (toolName === "strategy.update_status") return "Updated strategy status";
  if (toolName === "memory.write_lesson") return "Saved lesson memory";
  if (toolName === "memory.write_event") return "Recorded workflow event";
  return `Completed ${label}`;
}

function activitySubject(entry, toolName, event) {
  if (entry.subject) return sanitizeLogText(entry.subject);
  if (toolName === "system.resource_status") return "Runtime resources";
  if (toolName === "system.control_status") return "Agent control";
  if (event === "cycle.daily_limit") return "Daily cycle budget";
  if (event === "loop.boot" || event === "loop.mcp_connected") return "Autonomous loop";
  if (event.startsWith("cleanup.")) return "Local work cleanup";
  if (event.startsWith("portfolio_evidence_refresh.")) return "Portfolio evidence";
  if (event.startsWith("external_research.") || event.startsWith("knowledge_refresh.")) {
    const depth = researchDepthForRow(entry);
    return depth ? `UniFuncs ${humanizeIdentifier(depth)}` : "Research refresh";
  }
  if (event.startsWith("mt5.profile_lock.")) return entry.terminal_profile_id ? `MT5 ${entry.terminal_profile_id}` : "MT5 profile lock";
  if (event.startsWith("mt5.scheduled_task.")) return entry.task_name || "MT5 scheduled task";
  return sanitizeLogText(
    firstNonEmptyString(
      entry.strategy_name,
      entry.seed?.strategy_id,
      entry.strategy_id,
      entry.variant_name,
      entry.variant_id,
      entry.action_id,
      entry.kind,
      entry.run_id,
      entry.tool,
      toolName ? humanizeIdentifier(toolName) : "",
      event ? humanizeIdentifier(event) : ""
    )
  );
}

function activityDetail(entry, status) {
  if (entry.detail) return sanitizeLogText(entry.detail);
  const error = logError(entry);
  if (error) return error;

  const event = activityEvent(entry).toLowerCase();
  if (event === "cycle.start" && entry.seed) {
    return sanitizeLogText([
      entry.seed.symbol && entry.seed.timeframe ? `${entry.seed.symbol} ${entry.seed.timeframe}` : "",
      entry.seed.from_date && entry.seed.to_date ? `${entry.seed.from_date} to ${entry.seed.to_date}` : ""
    ].filter(Boolean).join(", "));
  }
  if (event === "candidate.idea_generated") {
    return sanitizeLogText(`Idea ${entry.source || "unknown"}${entry.strategy_name ? `; ${entry.strategy_name}` : ""}`);
  }
  if (event === "candidate.generated") {
    return sanitizeLogText(`Source ${entry.source || "unknown"}${entry.strategy_name ? `; ${entry.strategy_name}` : ""}`);
  }
  if (event === "candidate.duplicate_checked") {
    return sanitizeLogText(`Verdict ${entry.verdict || "unknown"}; best score ${formatMetric(entry.best_score)}`);
  }
  if (event === "candidate.duplicate_check_retry") {
    return sanitizeLogText(`Attempt ${entry.attempt || 1} failed; retrying once as attempt ${entry.next_attempt || 2}. ${entry.message || ""}`);
  }
  if (event === "candidate.duplicate_check_failed") {
    return sanitizeLogText(`Failed after ${entry.attempt_count || 2} attempts; candidate skipped before source generation. ${entry.message || ""}`);
  }
  if (event === "candidate.validation_failed" && Array.isArray(entry.errors)) {
    return sanitizeLogText(entry.errors.join("; "));
  }
  if (event === "candidate.compile_failed" || event === "candidate.compile_artifact_missing") {
    if (event === "candidate.compile_artifact_missing" && entry.will_retry_artifact) {
      return sanitizeLogText(`MetaEditor produced no .ex5; retrying compile. ${JSON.stringify(entry.diagnostics || {})}`);
    }
    return sanitizeLogText(JSON.stringify(entry.diagnostics || {}));
  }
  if (event === "cycle.completed") {
    return sanitizeLogText(entry.evaluation?.reason || `Strategy status ${entry.strategy_status || "unknown"}`);
  }
  if (event.startsWith("autonomous_loop.")) {
    const payload = entry.payload && typeof entry.payload === "object" ? entry.payload : {};
    const metrics = workflowEventMetrics(payload);
    const metricSummary = compactMetricSummary(metrics);
    const parts = [
      payload.asset && payload.timeframe ? `${payload.asset} ${payload.timeframe}` : "",
      payload.outcome || payload.broad_outcome ? `Outcome ${payload.outcome || payload.broad_outcome}` : "",
      payload.strategy_status ? `Strategy ${payload.strategy_status}` : "",
      payload.condition_id ? `Condition ${payload.condition_id}` : "",
      payload.selected_condition_id ? `Selected ${payload.selected_condition_id}` : "",
      payload.reason || payload.message || "",
      metricSummary,
      payload.next_variant_id ? `Next ${payload.next_variant_id}` : ""
    ].filter(Boolean);
    if (parts.length) return sanitizeLogText(parts.join("; "));
  }
  if (event.startsWith("initial_scout.") || event.startsWith("broad_expansion.")) {
    const metrics = workflowEventMetrics(entry);
    const metricSummary = compactMetricSummary(metrics);
    const parts = [
      entry.asset && entry.timeframe ? `${entry.asset} ${entry.timeframe}` : "",
      entry.outcome || entry.broad_outcome ? `Outcome ${entry.outcome || entry.broad_outcome}` : "",
      entry.condition_id ? `Condition ${entry.condition_id}` : "",
      entry.reason || entry.message || "",
      metricSummary
    ].filter(Boolean);
    if (parts.length) return sanitizeLogText(parts.join("; "));
  }
  if (event.startsWith("portfolio_evidence_refresh.")) {
    const parts = [
      entry.strategy_id || "",
      entry.variant_id || "",
      entry.symbol && entry.timeframe ? `${entry.symbol} ${entry.timeframe}` : "",
      entry.result_status ? `Result ${humanizeIdentifier(entry.result_status)}` : "",
      entry.run_id ? `Run ${entry.run_id}` : "",
      entry.metric_snapshot_recorded === true ? "Metric snapshot recorded" : "",
      entry.monthly_return_series?.recorded === true ? `${entry.monthly_return_series.month_count || "monthly"} returns recorded` : ""
    ].filter(Boolean);
    if (parts.length) return sanitizeLogText(parts.join("; "));
  }
  if (event.startsWith("external_research.") || event.startsWith("knowledge_refresh.")) {
    const parts = [
      researchDepthForRow(entry) ? `Depth ${researchDepthForRow(entry)}` : "",
      entry.provider ? `Provider ${entry.provider}` : "",
      entry.paid_provider_called === true ? "Paid provider called" : "",
      entry.reason ? `Reason ${entry.reason}` : "",
      entry.provider_slot !== undefined ? `Slot ${entry.provider_slot}` : "",
      entry.provider_sequence !== undefined ? `Sequence ${entry.provider_sequence}` : "",
      entry.source_count !== undefined ? `Sources ${entry.source_count}` : "",
      entry.topic_id ? `Topic ${entry.topic_id}` : "",
      entry.message || ""
    ].filter(Boolean);
    if (parts.length) return sanitizeLogText(parts.join("; "));
  }
  if (event.startsWith("cleanup.")) {
    const parts = [
      entry.trigger ? `Trigger ${entry.trigger}` : "",
      entry.path ? `Path ${entry.path}` : "",
      entry.deleted_count !== undefined ? `Deleted ${entry.deleted_count}` : "",
      entry.candidate_count !== undefined ? `Candidates ${entry.candidate_count}` : "",
      entry.free_pct_before !== undefined ? `Free ${formatMetric(entry.free_pct_before)}%` : "",
      entry.ok === false ? "Cleanup reported failure" : ""
    ].filter(Boolean);
    if (parts.length) return sanitizeLogText(parts.join("; "));
  }
  if (event.startsWith("mt5.profile_lock.")) {
    return sanitizeLogText([entry.terminal_profile_id, entry.run_id, entry.waited_ms !== undefined ? `Waited ${entry.waited_ms} ms` : ""].filter(Boolean).join("; "));
  }
  if (event.startsWith("mt5.scheduled_task.")) {
    return sanitizeLogText([
      entry.task_name || "",
      entry.task_last_result !== undefined ? `Last result ${entry.task_last_result}` : "",
      entry.timed_out === true ? "Timed out" : "",
      entry.killed_reason || ""
    ].filter(Boolean).join("; "));
  }
  if (event === "mt5.run_test.terminal_finished") {
    return sanitizeLogText([entry.run_id, entry.exit_status !== undefined ? `Exit ${entry.exit_status}` : "", entry.timed_out === true ? "Timed out" : ""].filter(Boolean).join("; "));
  }
  if (event.startsWith("condition.") && (event.endsWith("_start") || event.endsWith("_completed") || event.endsWith("_failed") || event.endsWith("_skipped"))) {
    const parts = [
      entry.asset && entry.timeframe ? `${entry.asset} ${entry.timeframe}` : "",
      entry.condition_status ? `Condition ${entry.condition_status}` : "",
      entry.strategy_status ? `Strategy ${entry.strategy_status}` : "",
      entry.reason || entry.message || "",
      entry.next_variant_id ? `Next ${entry.next_variant_id}` : ""
    ].filter(Boolean);
    if (parts.length) return sanitizeLogText(parts.join("; "));
  }
  if (Array.isArray(entry.reasons) && entry.reasons.length) {
    return sanitizeLogText(entry.reasons.join("; "));
  }
  if (entry.duration_ms !== undefined) {
    return sanitizeLogText(`Finished in ${entry.duration_ms} ms.`);
  }
  if (entry.message) return sanitizeLogText(entry.message);
  if (status === "running" && entry.request_id) return `Request ${entry.request_id} is running.`;
  return "";
}

function firstNonEmptyString(...values) {
  for (const value of values) {
    if (value === undefined || value === null) continue;
    const text = String(value).trim();
    if (text) return text;
  }
  return "";
}

function formatMetric(value) {
  const number = Number(value);
  return Number.isFinite(number) ? Number(number.toFixed(4)).toString() : "unknown";
}

function activityMetrics(entry) {
  const source = entry.metrics || entry.evaluation?.metrics || {};
  if (!source || typeof source !== "object" || Array.isArray(source)) return null;
  const metrics = {};
  for (const key of ["profit_factor", "trade_count", "robust_factor", "relative_drawdown", "max_drawdown_percent"]) {
    const value = finiteMetric(source[key]);
    if (value !== null) metrics[key] = value;
  }
  return Object.keys(metrics).length ? metrics : null;
}

function finiteMetric(value) {
  if (value === undefined || value === null || value === "") return null;
  const number = Number(String(value).replace(/[%\s]/g, ""));
  return Number.isFinite(number) ? number : null;
}

function activityEventId(entry) {
  if (entry.event_id) return String(entry.event_id);
  const stableParts = [
    entry.log_source || "agent_steps",
    entry.request_id || "",
    activityEvent(entry),
    activityToolName(entry),
    entry.created_at || entry.at || entry.time || "",
    entry.strategy_id || entry.seed?.strategy_id || "",
    entry.variant_id || entry.seed?.variant_id || "",
    entry.run_id || ""
  ].join("|");
  return `activity_${sha256Text(stableParts || JSON.stringify(entry)).slice(0, 20)}`;
}

function normalizeLogRow(kind, entry) {
  return kind === "tool_calls" ? normalizeToolLogRow(entry) : normalizeAgentStepRow(entry);
}

function readLogs(kind, query) {
  if (!logKinds.has(kind)) throw validationError("Unknown log kind.");
  const limit = Math.max(1, Math.min(500, Number(query.get("limit") || 100)));
  const date = String(query.get("date") || dateStamp()).replace(/[^0-9]/g, "").slice(0, 8);
  const sources = logSources(kind, date || dateStamp());
  const rawEntries = sources
    .flatMap((source) => readJsonlTail(source.path, limit).map((entry) => redactLogEntry({
      log_source: source.name,
      ...entry
    })))
    .sort((a, b) => Date.parse(logTime(b)) - Date.parse(logTime(a)))
    .slice(0, limit);
  return {
    kind,
    date: date || dateStamp(),
    limit,
    path: relative(workspaceRoot, sources[0].path),
    paths: sources.map((source) => ({ source: source.name, path: relative(workspaceRoot, source.path) })),
    rows: rawEntries.map((entry) => normalizeLogRow(kind, entry)),
    entries: rawEntries
  };
}

function boundedNumberParam(query, name, fallback, min, max) {
  const value = Number(query.get(name) || fallback);
  if (!Number.isFinite(value)) return fallback;
  return Math.max(min, Math.min(max, value));
}

function booleanParam(query, name, fallback = false) {
  const value = query.get(name);
  if (value === null) return fallback;
  return /^(1|true|yes|on)$/i.test(value);
}

function parseOptionalIsoParam(query, name) {
  const value = query.get(name);
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) throw validationError(`${name} must be an ISO timestamp.`);
  return date;
}

function compactUtcDay(date = new Date()) {
  return [
    date.getUTCFullYear(),
    String(date.getUTCMonth() + 1).padStart(2, "0"),
    String(date.getUTCDate()).padStart(2, "0")
  ].join("");
}

function utcDateStampsBetween(start, end) {
  const dayMs = 24 * 60 * 60 * 1000;
  const cursor = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth(), start.getUTCDate()));
  const final = Date.UTC(end.getUTCFullYear(), end.getUTCMonth(), end.getUTCDate());
  const stamps = [];
  while (cursor.getTime() <= final) {
    stamps.push(compactUtcDay(cursor));
    cursor.setTime(cursor.getTime() + dayMs);
  }
  return stamps;
}

function readJsonlFile(path, maxBytes = 20 * 1024 * 1024) {
  if (!existsSync(path)) return [];
  const boundedText = readUtf8Tail(path, maxBytes);
  return boundedText
    .trim()
    .split(/\r?\n/)
    .filter(Boolean)
    .map((line) => {
      try {
        return JSON.parse(line);
      } catch {
        return { raw: line.slice(0, 500) };
      }
    });
}

function readAutonomousLoopWindow(start, end) {
  const startMs = start.getTime();
  const endMs = end.getTime();
  return utcDateStampsBetween(start, end)
    .flatMap((stamp) => {
      const path = join(autonomousLoopLogDir, `${stamp}.jsonl`);
      return readJsonlFile(path).map((entry) => redactLogEntry({
        log_source: "autonomous_loop",
        ...entry,
        ...(entry.event === "candidate.compile_failed" && entry.diagnostics ? {
          diagnostics: {
            ...entry.diagnostics,
            built_in_signatures: compactCompileDiagnostics(entry.diagnostics).built_in_signatures
          }
        } : {})
      }));
    })
    .filter((entry) => {
      const time = Date.parse(logTime(entry));
      return Number.isFinite(time) && time >= startMs && time <= endMs;
    })
    .sort((a, b) => Date.parse(logTime(a)) - Date.parse(logTime(b)));
}

function readProviderUsageWindow(start, end) {
  const startMs = start.getTime();
  const endMs = end.getTime();
  return utcDateStampsBetween(start, end)
    .flatMap((stamp) => {
      const path = join(providerUsageLogDir, `${stamp}.jsonl`);
      return readJsonlFile(path).map((entry) => redactLogEntry({
        log_source: "provider_usage",
        ...entry
      }));
    })
    .filter((entry) => {
      const time = Date.parse(logTime(entry));
      return Number.isFinite(time) && time >= startMs && time <= endMs;
    })
    .sort((a, b) => Date.parse(logTime(a)) - Date.parse(logTime(b)));
}

function summarySlot(date, cadenceHours) {
  const cadenceMs = cadenceHours * 60 * 60 * 1000;
  const startMs = Math.floor(date.getTime() / cadenceMs) * cadenceMs;
  const endMs = startMs + cadenceMs;
  return {
    slot_id: `agent_work_${new Date(startMs).toISOString().replace(/[-:.]/g, "").slice(0, 13)}_${cadenceHours}h`,
    slot_start_at: new Date(startMs).toISOString(),
    next_update_after: new Date(endMs).toISOString()
  };
}

async function agentWorkSummary(query) {
  const windowHours = Math.trunc(boundedNumberParam(query, "window_hours", 24, 1, 168));
  const cadenceHours = Math.trunc(boundedNumberParam(query, "cadence_hours", 12, 1, 72));
  const limit = Math.trunc(boundedNumberParam(query, "limit", 20, 1, 100));
  const periodEnd = parseOptionalIsoParam(query, "period_end") || new Date();
  const periodStart = new Date(periodEnd.getTime() - windowHours * 60 * 60 * 1000);
  const slot = summarySlot(periodEnd, cadenceHours);
  const cacheable = !query.get("period_end");
  const cache = cacheable && !booleanParam(query, "refresh")
    ? readJsonFile(agentWorkSummaryCachePath, null)
    : null;
  if (
    cache?.cache_version === agentWorkSummaryCacheVersion &&
    cache?.slot_id === slot.slot_id &&
    cache?.window_hours === windowHours &&
    cache?.cadence_hours === cadenceHours &&
    cache?.limit === limit
  ) {
    const guarded = guardCachedAgentWorkSummary(cache, windowHours);
    if (!guarded.refresh) return guarded.payload;
  }

  const entries = readAutonomousLoopWindow(periodStart, periodEnd);
  let database;
  try {
    database = await dbAgentWorkSummary(periodStart, periodEnd, limit);
  } catch (error) {
    database = {
      configured: Boolean(process.env.POSTGRES_DSN),
      ok: false,
      error: sanitizeText(error instanceof Error ? error.message : String(error)),
      workflow_events: [],
      runs: []
    };
  }

  const payload = buildAgentWorkSummaryPayload({
    entries,
    database,
    periodStart,
    periodEnd,
    windowHours,
    cadenceHours,
    slot,
    limit
  });
  if (cacheable) writeJson(agentWorkSummaryCachePath, payload);
  return payload;
}

async function dbAgentWorkSummary(start, end, limit) {
  if (!process.env.POSTGRES_DSN) {
    return {
      configured: false,
      ok: false,
      error: "POSTGRES_DSN is not configured.",
      workflow_events: [],
      runs: []
    };
  }
  const client = await dbClient();
  try {
    const storageRecoveries = await client.query(researchStorageRecoverySql, [start.toISOString(), end.toISOString()]);
    const workflow = await client.query(`
      SELECT event_id, strategy_id, variant_id, state, status, payload_json, created_at
      FROM workflow_event
      WHERE created_at >= $1::timestamptz AND created_at <= $2::timestamptz
      ORDER BY created_at DESC
      LIMIT $3
    `, [start.toISOString(), end.toISOString(), Math.max(50, limit * 5)]);
    const runs = await client.query(`
      SELECT
        r.run_id, r.strategy_id, r.variant_id, r.run_type, r.symbol, r.timeframe,
        r.status, r.failure_category, r.created_at, r.completed_at,
        COALESCE(NULLIF(s.name, ''), NULLIF(sv.strategy_name, ''), r.strategy_id) AS strategy_name,
        COALESCE(NULLIF(sv.variant_name, ''), NULLIF(sv.variant_id, ''), r.variant_id) AS variant_name,
        ms.profit_factor, ms.trade_count, ms.robust_factor, ms.metrics_json
      FROM run r
      LEFT JOIN strategy s ON s.strategy_id = r.strategy_id
      LEFT JOIN strategy_variant sv ON sv.variant_id = r.variant_id
      LEFT JOIN LATERAL (
        SELECT profit_factor, trade_count, robust_factor, metrics_json
        FROM metric_snapshot
        WHERE run_id = r.run_id
        ORDER BY created_at DESC
        LIMIT 1
      ) ms ON true
      WHERE COALESCE(r.completed_at, r.created_at) >= $1::timestamptz
        AND COALESCE(r.completed_at, r.created_at) <= $2::timestamptz
      ORDER BY COALESCE(r.completed_at, r.created_at) DESC
      LIMIT $3
    `, [start.toISOString(), end.toISOString(), Math.max(50, limit * 5)]);
    return {
      configured: true,
      ok: true,
      workflow_event_count: workflow.rows.length,
      run_count: runs.rows.length,
      research_storage_recoveries: storageRecoveries.rows.map(row => ({ ...row, at: normalizeIsoUtc(row.at, null) })),
      workflow_events: workflow.rows.map((row) => ({
        event_id: row.event_id,
        strategy_id: row.strategy_id,
        variant_id: row.variant_id,
        state: row.state,
        status: row.status,
        payload: row.payload_json || {},
        created_at: normalizeIsoUtc(row.created_at, null)
      })),
      runs: runs.rows.map((row) => ({
        run_id: row.run_id,
        strategy_id: row.strategy_id,
        variant_id: row.variant_id,
        strategy_name: row.strategy_name,
        variant_name: row.variant_name,
        run_type: row.run_type,
        symbol: row.symbol,
        timeframe: row.timeframe,
        status: row.status,
        failure_category: row.failure_category,
        created_at: normalizeIsoUtc(row.created_at, null),
        completed_at: normalizeIsoUtc(row.completed_at, null),
        metrics: {
          profit_factor: numberOrNull(row.profit_factor) ?? metricValue(row.metrics_json || {}, ["profit_factor"]),
          trade_count: numberOrNull(row.trade_count) ?? metricValue(row.metrics_json || {}, ["total_trades", "trade_count", "deal_count"]),
          robust_factor: numberOrNull(row.robust_factor) ?? metricValue(row.metrics_json || {}, ["robust_factor"])
        }
      }))
    };
  } finally {
    await client.end();
  }
}

function buildAgentWorkSummaryPayload({ entries, database, periodStart, periodEnd, windowHours, cadenceHours, slot, limit }) {
  const generatedAt = nowIso();
  const control = readControlState();
  let heartbeat = readAutonomousHeartbeat();
  let resources = null;
  try {
    resources = dashboardResourceStatus();
    const recovery = recoverResidentLoopIfNeeded(control, resources);
    if (recovery.attempted) {
      resources = dashboardResourceStatus({ refresh: true });
      heartbeat = readAutonomousHeartbeat();
    }
  } catch {
      resources = null;
  }
  const providerUsage = readProviderUsageWindow(periodStart, periodEnd);
  const research = agentResearchSummary(entries, providerUsage);
  const progress = agentWorkProgress(entries, database, research);
  const allProblems = summarizeAgentProblems(entries, database, heartbeat, resources);
  const throughput = researchThroughput(entries);
  const throughputProblem = researchThroughputProblem(throughput);
  if (throughputProblem) allProblems.unshift(throughputProblem);
  const researchHealth = researchOperationalHealth([...entries, ...(database.research_storage_recoveries || [])]);
  allProblems.unshift(...researchOperationalProblems(researchHealth));
  const problems = allProblems.slice(0, limit);
  const intervention = humanInterventionSummary({ problems: allProblems, control, heartbeat, resources, database, windowHours });
  const operationalHealth = { ...agentWorkOperationalHealth(progress, allProblems), ...throughput, ...researchHealth };
  if (throughput.source_pipeline_status === "degraded" || researchHealth.research_operational_status === "degraded") operationalHealth.throughput_status = "degraded";
  else if (researchHealth.research_operational_status === "constrained" && operationalHealth.throughput_status === "normal") operationalHealth.throughput_status = "constrained";
  const recentWork = recentAgentWork(entries, database, limit);
  const summary = agentWorkNarrative(progress, problems, intervention, operationalHealth);
  const operatorFixBrief = operatorFixBriefForSummary({
    intervention,
    problems: allProblems,
    periodStart,
    periodEnd,
    summary
  });
  const strategyIds = uniqueStrings([
    ...entries.flatMap((entry) => [entry.strategy_id, entry.seed?.strategy_id]),
    ...(database.runs || []).map((run) => run.strategy_id),
    ...(database.workflow_events || []).map((event) => event.strategy_id)
  ]);

  const payload = {
    ok: true,
    cache_version: agentWorkSummaryCacheVersion,
    report_id: `${slot.slot_id}_${sha256Text(`${periodStart.toISOString()}:${periodEnd.toISOString()}:${entries.length}:${database.workflow_event_count || 0}`).slice(0, 10)}`,
    slot_id: slot.slot_id,
    generated_at: generatedAt,
    cached: false,
    cadence_hours: cadenceHours,
    window_hours: windowHours,
    limit,
    period: {
      start_at: periodStart.toISOString(),
      end_at: periodEnd.toISOString()
    },
    next_update_after: slot.next_update_after,
    headline: summary.headline,
    summary: summary.text,
    needs_human_intervention: intervention.level !== "none",
    human_intervention: intervention,
    progress,
    operational_health: operationalHealth,
    strategy_development: {
      strategy_count: strategyIds.length,
      recent_strategy_ids: strategyIds.slice(0, 20),
      recent_work: recentWork
    },
    research,
    problems,
    data_sources: {
      autonomous_loop_log_rows: entries.length,
      autonomous_loop_log_dir: relative(workspaceRoot, autonomousLoopLogDir),
      provider_usage_log_rows: providerUsage.length,
      provider_usage_log_dir: relative(workspaceRoot, providerUsageLogDir),
      database: {
        configured: database.configured,
        ok: database.ok,
        error: database.error || null,
        workflow_event_count: database.workflow_event_count || 0,
        run_count: database.run_count || 0
      },
      heartbeat_at: normalizeIsoUtc(heartbeat?.checked_at, null),
      control_mode: control.mode
    }
  };
  if (operatorFixBrief) payload.operator_fix_brief = operatorFixBrief;
  return payload;
}

function guardCachedAgentWorkSummary(cache, windowHours) {
  let heartbeat = readAutonomousHeartbeat();
  const control = readControlState();
  let resources = null;
  try {
    resources = dashboardResourceStatus();
    const recovery = recoverResidentLoopIfNeeded(control, resources);
    if (recovery.attempted) {
      resources = dashboardResourceStatus({ refresh: true });
      heartbeat = readAutonomousHeartbeat();
    }
  } catch {
    resources = null;
  }
  const database = cache?.data_sources?.database || { configured: false, ok: true };
  const problems = Array.isArray(cache?.problems) ? cache.problems : [];
  const intervention = humanInterventionSummary({ problems, control, heartbeat, resources, database, windowHours });
  const previousSignature = humanInterventionSignature(cache?.human_intervention);
  const currentSignature = humanInterventionSignature(intervention);
  if (previousSignature !== currentSignature) return { refresh: true };
  return {
    refresh: false,
    payload: {
      ...cache,
      cached: true,
      intervention_checked_at: nowIso(),
      needs_human_intervention: intervention.level !== "none",
      human_intervention: intervention,
      data_sources: {
        ...(cache.data_sources || {}),
        heartbeat_at: normalizeIsoUtc(heartbeat?.checked_at, null),
        control_mode: control.mode
      }
    }
  };
}

function humanInterventionSignature(intervention) {
  return JSON.stringify({
    level: intervention?.level || "none",
    reasons: Array.isArray(intervention?.reasons)
      ? intervention.reasons.map((item) => ({
        severity: item?.severity || "",
        reason: item?.reason || "",
        action: item?.action || ""
      }))
      : []
  });
}

function agentResearchSummary(entries, providerUsageRows = []) {
  const externalRows = entries.filter((entry) => activityEvent(entry).toLowerCase().startsWith("external_research."));
  const knowledgeRows = entries.filter((entry) => activityEvent(entry).toLowerCase().startsWith("knowledge_refresh."));
  const researchToolRows = entries.filter((entry) => (
    activityEvent(entry).toLowerCase() === "tool.call" &&
    activityToolName(entry).toLowerCase() === "research.web_search"
  ));
  const unifuncsRows = providerUsageRows.filter((row) => String(row.provider || "").toLowerCase() === "unifuncs");
  const unifuncsSucceededRows = unifuncsRows.filter((row) => providerUsageStatus(row) === "ok");
  const unifuncsFailedRows = unifuncsRows.filter((row) => providerUsageStatus(row) === "failed");
  const unifuncsEventRows = unifuncsProviderToolRows(researchToolRows);
  const unifuncsEventSucceededRows = unifuncsEventRows.filter((row) => providerUsageStatus(row) === "ok");
  const unifuncsEventFailedRows = unifuncsEventRows.filter((row) => providerUsageStatus(row) === "failed");
  const ledgerByService = providerUsageByService(unifuncsRows);
  const eventByService = providerUsageByService(unifuncsEventRows);
  const mergedByService = mergeProviderUsageByService(ledgerByService, eventByService);
  const missingByService = missingProviderUsageByService(ledgerByService, eventByService);
  const missingCalls = Object.values(missingByService).reduce((sum, row) => sum + Number(row.calls || 0), 0);
  const estimatedUntrackedUsd = roundUsd(Object.entries(missingByService).reduce((sum, [service, row]) => {
    return sum + Number(row.calls || 0) * unifuncsReferenceCost(service);
  }, 0));
  const lastUnifuncs = latestTimedRow(unifuncsSucceededRows);
  const lastUnifuncsEvent = latestTimedRow(unifuncsEventSucceededRows);
  const lastUnifuncsAttempt = latestTimedRow([...unifuncsRows, ...unifuncsEventRows]);
  const externalPaidRows = externalRows.filter((entry) => (
    activityEvent(entry).toLowerCase() === "external_research.completed" &&
    entry.paid_provider_called === true
  ));
  const knowledgePaidRows = knowledgeRows.filter((entry) => entry.paid_provider_called === true);
  const ledgerEstimatedUsd = roundUsd(unifuncsRows.reduce((sum, row) => sum + Number(row.estimated_usd || 0), 0));
  const successfulEstimatedUsd = roundUsd(unifuncsSucceededRows.reduce((sum, row) => sum + Number(row.estimated_usd || 0), 0));

  return {
    source_of_truth: "provider_usage ledger for billable cost; autonomous_loop tool.call rows reconcile paid UniFuncs calls when ledger data lags",
    note: "The MCP tool name remains research.web_search; use provider/service/research_depth to tell UniFuncs deep_search and deep_research apart from shallow web search.",
    unifuncs: {
      calls: sumServiceStat(mergedByService, "calls"),
      attempts: sumServiceStat(mergedByService, "attempts"),
      succeeded: sumServiceStat(mergedByService, "succeeded"),
      failed: sumServiceStat(mergedByService, "failed"),
      ledger_calls: unifuncsSucceededRows.length,
      event_confirmed_calls: unifuncsEventSucceededRows.length,
      ledger_missing_calls: missingCalls,
      estimated_usd: ledgerEstimatedUsd,
      successful_estimated_usd: successfulEstimatedUsd,
      estimated_untracked_usd: estimatedUntrackedUsd,
      estimated_total_with_untracked_usd: roundUsd(ledgerEstimatedUsd + estimatedUntrackedUsd),
      by_service: mergedByService,
      ledger_missing_by_service: missingByService,
      last_call_at: latestTimedRow([lastUnifuncs, lastUnifuncsEvent].filter(Boolean)) ? logTime(latestTimedRow([lastUnifuncs, lastUnifuncsEvent].filter(Boolean))) : null,
      last_attempt_at: lastUnifuncsAttempt ? logTime(lastUnifuncsAttempt) : null,
      last_service: (lastUnifuncs || lastUnifuncsEvent) ? providerUsageService(latestTimedRow([lastUnifuncs, lastUnifuncsEvent].filter(Boolean))) : null
    },
    external_research: {
      events: externalRows.length,
      local_only: externalRows.filter((entry) => activityEvent(entry).toLowerCase() === "external_research.local_only").length,
      provider_completed: externalRows.filter((entry) => activityEvent(entry).toLowerCase() === "external_research.completed").length,
      provider_paid_calls: externalPaidRows.length,
      provider_unavailable: externalRows.filter((entry) => activityEvent(entry).toLowerCase() === "external_research.provider_unavailable").length,
      by_depth: countBy(externalRows.map((entry) => researchDepthForRow(entry))),
      by_reason: countBy(externalRows.map((entry) => entry.reason)),
      last_provider_call_at: latestTimedRow(externalPaidRows) ? logTime(latestTimedRow(externalPaidRows)) : null
    },
    knowledge_refresh: {
      started: knowledgeRows.filter((entry) => activityEvent(entry).toLowerCase() === "knowledge_refresh.start").length,
      completed: knowledgeRows.filter((entry) => activityEvent(entry).toLowerCase() === "knowledge_refresh.completed").length,
      failed: knowledgeRows.filter((entry) => activityEvent(entry).toLowerCase() === "knowledge_refresh.failed").length,
      paid_provider_calls: knowledgePaidRows.length,
      by_depth: countBy(knowledgeRows.map((entry) => researchDepthForRow(entry))),
      last_provider_call_at: latestTimedRow(knowledgePaidRows) ? logTime(latestTimedRow(knowledgePaidRows)) : null
    },
    tool_calls: {
      research_web_search: researchToolRows.length,
      paid_provider_marked: researchToolRows.filter((entry) => entry.paid_provider_called === true).length,
      by_depth: countBy(researchToolRows.map((entry) => researchDepthForRow(entry)))
    }
  };
}

function unifuncsProviderToolRows(researchToolRows) {
  const rows = [];
  const seen = new Set();
  for (const row of researchToolRows) {
    if (String(row.provider || "").toLowerCase() !== "unifuncs") continue;
    if (row.paid_provider_called !== true) continue;
    const key = row.request_id || `${logTime(row)}:${row.service || row.research_depth || ""}`;
    if (seen.has(key)) continue;
    seen.add(key);
    rows.push({
      created_at: logTime(row),
      provider: "unifuncs",
      service: researchDepthForRow(row) || row.service || "unknown",
      operation: researchDepthForRow(row) || row.service || "request",
      status: row.ok === false ? "error" : "ok",
      request_units: 1,
      estimated_usd: 0,
      metadata: {
        research_depth: researchDepthForRow(row),
        source: "autonomous_loop_tool_call"
      },
      duration_ms: row.duration_ms ?? null,
      provider_request_id: row.request_id || null
    });
  }
  return rows;
}

function missingProviderUsageByService(ledgerByService, eventByService) {
  const missing = {};
  for (const [service, eventStats] of Object.entries(eventByService || {})) {
    const ledgerStats = ledgerByService?.[service] || {};
    const calls = Math.max(0, Number(eventStats.calls || 0) - Number(ledgerStats.calls || 0));
    if (!calls) continue;
    missing[service] = {
      calls,
      estimated_usd: roundUsd(calls * unifuncsReferenceCost(service)),
      last_call_at: eventStats.last_call_at || null
    };
  }
  return missing;
}

function mergeProviderUsageByService(ledgerByService, eventByService) {
  const services = {};
  for (const service of new Set([...Object.keys(ledgerByService || {}), ...Object.keys(eventByService || {})])) {
    const ledger = ledgerByService?.[service] || {};
    const events = eventByService?.[service] || {};
    services[service] = {
      calls: Math.max(Number(ledger.calls || 0), Number(events.calls || 0)),
      attempts: Math.max(Number(ledger.attempts || 0), Number(events.attempts || 0)),
      succeeded: Math.max(Number(ledger.succeeded || 0), Number(events.succeeded || 0)),
      failed: Math.max(Number(ledger.failed || 0), Number(events.failed || 0)),
      estimated_usd: roundUsd(Number(ledger.estimated_usd || 0)),
      successful_estimated_usd: roundUsd(Number(ledger.successful_estimated_usd || 0)),
      ledger_calls: Number(ledger.calls || 0),
      event_confirmed_calls: Number(events.calls || 0),
      last_call_at: latestIso(ledger.last_call_at, events.last_call_at),
      last_attempt_at: latestIso(ledger.last_attempt_at, events.last_attempt_at)
    };
  }
  return services;
}

function sumServiceStat(byService, key) {
  return Object.values(byService || {}).reduce((sum, row) => sum + Number(row?.[key] || 0), 0);
}

function unifuncsReferenceCost(service) {
  const normalized = String(service || "").toLowerCase();
  if (normalized === "deep_research") return positiveEnvNumber("TIRO_COST_UNIFUNCS_DEEP_RESEARCH_USD_PER_REQUEST", 0.5);
  if (normalized === "deep_search") return positiveEnvNumber("TIRO_COST_UNIFUNCS_DEEP_SEARCH_USD_PER_REQUEST", 0.1);
  return positiveEnvNumber("TIRO_COST_UNIFUNCS_WEB_SEARCH_USD_PER_REQUEST", 0.01);
}

function positiveEnvNumber(key, fallback) {
  const number = Number(process.env[key]);
  return Number.isFinite(number) && number >= 0 ? number : fallback;
}

function latestIso(...values) {
  return values
    .filter(Boolean)
    .sort((a, b) => Date.parse(b) - Date.parse(a))[0] || null;
}

function providerUsageByService(rows) {
  const services = {};
  for (const row of rows) {
    const service = providerUsageService(row);
    services[service] ||= {
      calls: 0,
      attempts: 0,
      succeeded: 0,
      failed: 0,
      estimated_usd: 0,
      successful_estimated_usd: 0,
      last_call_at: null,
      last_attempt_at: null
    };
    services[service].attempts += 1;
    services[service].estimated_usd += Number(row.estimated_usd || 0);
    const status = providerUsageStatus(row);
    if (status === "ok") {
      services[service].calls += 1;
      services[service].succeeded += 1;
      services[service].successful_estimated_usd += Number(row.estimated_usd || 0);
    } else if (status === "failed") {
      services[service].failed += 1;
    }
    const time = logTime(row);
    if (!services[service].last_attempt_at || time > services[service].last_attempt_at) services[service].last_attempt_at = time;
    if (status === "ok" && (!services[service].last_call_at || time > services[service].last_call_at)) services[service].last_call_at = time;
  }
  for (const service of Object.keys(services)) {
    services[service].estimated_usd = roundUsd(services[service].estimated_usd);
    services[service].successful_estimated_usd = roundUsd(services[service].successful_estimated_usd);
  }
  return services;
}

function providerUsageStatus(row) {
  const status = String(row.status || "").toLowerCase();
  if (["ok", "success", "completed", "done"].includes(status)) return "ok";
  if (["failed", "failure", "error", "blocked", "timeout"].includes(status)) return "failed";
  return "unknown";
}

function providerUsageService(row) {
  return String(row.service || row.operation || row.metadata?.research_depth || "unknown").toLowerCase();
}

function researchDepthForRow(row) {
  return String(row.research_depth || row.service || row.source_category || row.metadata?.research_depth || "").toLowerCase();
}

function latestTimedRow(rows) {
  return rows.reduce((latest, row) => {
    if (!latest) return row;
    return Date.parse(logTime(row)) > Date.parse(logTime(latest)) ? row : latest;
  }, null);
}

function roundUsd(value) {
  const number = Number(value || 0);
  return Number.isFinite(number) ? Number(number.toFixed(6)) : 0;
}

function agentWorkProgress(entries, database, research = null) {
  const counts = countBy(entries.map((entry) => activityEvent(entry).toLowerCase()).filter(Boolean));
  const modelEvidence = modelProblemEvidence(entries, {
    eventOf: entry => activityEvent(entry).toLowerCase(), timeOf: logTime, purposeOf: modelProblemPurpose
  });
  const modelFailures = modelEvidence.filter(entry => (
    ["model.call_failed", "candidate.model_failed"].includes(activityEvent(entry).toLowerCase())
  ));
  const modelCallFailures = modelEvidence.filter(entry => activityEvent(entry).toLowerCase() === "model.call_failed");
  const modelCallsCompleted = counts["model.call_completed"] || 0;
  const modelCallAttempts = modelCallsCompleted + modelCallFailures.length;
  const modelRetryRecoveries = (counts["candidate.model_retry_recovered"] || 0)
    + (counts["model.call_length_retry_recovered"] || 0)
    + (counts["model.call_empty_retry_recovered"] || 0);
  const toolCalls = entries.filter((entry) => activityEvent(entry).toLowerCase() === "tool.call");
  const completedCycles = entries.filter((entry) => activityEvent(entry).toLowerCase() === "cycle.completed");
  const serialWorkRecorded = (counts["cycle.work_selected"] || 0) > 0;
  const dbRuns = database.runs || [];
  const completedRuns = dbRuns.filter((run) => run.status === "completed");
  const failedRuns = dbRuns.filter((run) => run.status === "failed");
  const unifuncs = research?.unifuncs || {};
  const externalResearch = research?.external_research || {};
  const knowledgeRefresh = research?.knowledge_refresh || {};
  return {
    cycles_started: serialWorkRecorded ? counts["cycle.work_selected"] || 0 : counts["cycle.start"] || 0,
    cycles_completed: serialWorkRecorded ? counts["work_item.completed"] || 0 : counts["cycle.completed"] || 0,
    cycles_failed: serialWorkRecorded ? counts["work_item.failed"] || 0 : counts["cycle.failed"] || 0,
    cycles_skipped_resource_guard: counts["cycle.resource_skipped"] || 0,
    candidate_ideas_generated: counts["candidate.idea_generated"] || 0,
    candidates_generated: counts["candidate.generated"] || 0,
    duplicate_alpha_checks: counts["candidate.duplicate_checked"] || 0,
    duplicate_alpha_check_retries: (counts["candidate.duplicate_check_retry"] || 0)
      + (counts["candidate.duplicate_adjudication_retry"] || 0),
    duplicate_alpha_check_failures: counts["candidate.duplicate_check_failed"] || 0,
    duplicate_alpha_skipped: counts["candidate.duplicate_skipped"] || 0,
    validation_failures: counts["candidate.validation_failed"] || 0,
    compile_failures: counts["candidate.compile_failed"] || 0,
    compile_successes: counts["candidate.compile_ok"] || 0,
    model_failures: modelFailures.length,
    model_call_failures: modelCallFailures.length,
    model_calls_completed: modelCallsCompleted,
    model_call_attempts: modelCallAttempts,
    model_call_failure_rate_pct: modelCallAttempts > 0
      ? Number(((modelCallFailures.length / modelCallAttempts) * 100).toFixed(1))
      : 0,
    model_retry_recoveries: modelRetryRecoveries,
    terminal_model_failures: counts["candidate.model_failed"] || 0,
    mt5_runs: toolCalls.filter((entry) => entry.tool === "mt5.run_test" && entry.ok !== false).length,
    reports_parsed: toolCalls.filter((entry) => entry.tool === "report.parse_backtest_xml" && entry.ok !== false).length,
    trait_sheets_built: toolCalls.filter((entry) => entry.tool === "report.build_trait_sheet" && entry.ok !== false).length,
    lessons_written: toolCalls.filter((entry) => entry.tool === "memory.write_lesson" && entry.ok !== false).length,
    unifuncs_provider_attempts: Number(unifuncs.attempts || 0),
    unifuncs_provider_calls: Number(unifuncs.calls || 0),
    unifuncs_provider_successes: Number(unifuncs.succeeded || 0),
    unifuncs_provider_failures: Number(unifuncs.failed || 0),
    unifuncs_deep_provider_calls: Number(unifuncs.by_service?.deep_search?.calls || 0) + Number(unifuncs.by_service?.deep_research?.calls || 0),
    legacy_unifuncs_web_search_calls: Number(unifuncs.by_service?.web_search?.calls || 0),
    unifuncs_deep_search_calls: Number(unifuncs.by_service?.deep_search?.calls || 0),
    unifuncs_deep_research_calls: Number(unifuncs.by_service?.deep_research?.calls || 0),
    unifuncs_deep_search_attempts: Number(unifuncs.by_service?.deep_search?.attempts || 0),
    unifuncs_deep_research_attempts: Number(unifuncs.by_service?.deep_research?.attempts || 0),
    external_research_provider_calls: Number(externalResearch.provider_paid_calls || 0),
    external_research_local_only: Number(externalResearch.local_only || 0),
    knowledge_refresh_provider_calls: Number(knowledgeRefresh.paid_provider_calls || 0),
    broad_approved: completedCycles.filter((entry) => entry.broad_outcome === "broad_approved").length,
    broad_rejected: completedCycles.filter((entry) => entry.broad_outcome === "rejected").length,
    condition_optimizations_started: counts["condition.optimization_start"] || 0,
    condition_optimizations_completed: counts["condition.optimization_completed"] || 0,
    forward_tests_started: counts["condition.forward_test_start"] || 0,
    forward_tests_completed: counts["condition.forward_test_completed"] || 0,
    final_reoptimizations_started: counts["condition.final_reoptimization_start"] || 0,
    final_reoptimizations_completed: counts["condition.final_reoptimization_completed"] || 0,
    refinement_variants_generated: counts["condition.refinement_generated"] || 0,
    refinement_variants_failed: counts["condition.refinement_failed"] || 0,
    refinement_variants_skipped: counts["condition.refinement_skipped"] || 0,
    db_runs_completed: completedRuns.length,
    db_runs_failed: failedRuns.length
  };
}

function recentAgentWork(entries, database, limit) {
  const local = entries
    .filter((entry) => {
      const event = activityEvent(entry).toLowerCase();
      return [
        "cycle.completed",
        "cycle.failed",
        "cycle.start",
        "candidate.idea_generated",
        "candidate.generated",
        "candidate.duplicate_check_failed",
        "candidate.duplicate_skipped",
        "initial_scout.completed",
        "initial_scout.failed",
        "broad_expansion.completed",
        "broad_expansion.failed",
        "broad_expansion.skipped",
        "condition.optimization_start",
        "condition.optimization_completed",
        "condition.optimization_run_failed",
        "condition.forward_selection_rejected",
        "condition.forward_test_start",
        "condition.forward_test_completed",
        "condition.forward_test_failed",
        "condition.forward_test_deferred",
        "condition.final_reoptimization_start",
        "condition.final_reoptimization_completed",
        "condition.final_reoptimization_failed",
        "condition.refinement_generated",
        "condition.refinement_skipped",
        "condition.refinement_failed",
        "operator_correction.completed",
        "operator_strategy_idea.start"
      ].includes(event);
    })
    .map((entry) => {
      const row = normalizeAgentStepRow(entry);
      return {
        time: row.time,
        type: activityEvent(entry) || "agent_step",
        status: row.status,
        title: row.action,
        summary: row.detail || row.summary,
        strategy_id: row.strategy_id,
        variant_id: row.variant_id,
        run_id: row.run_id,
        metrics: row.metrics
      };
    });
  const dbWorkflowEvents = (database.workflow_events || [])
    .filter((event) => [
      "autonomous_loop.initial_scout",
      "autonomous_loop.duplicate_alpha",
      "autonomous_loop.broad_characterization",
      "autonomous_loop.fresh_candidate_broad_characterization",
      "autonomous_loop.broad_expansion",
      "autonomous_loop.condition_optimization",
      "autonomous_loop.condition_forward_test",
      "autonomous_loop.final_reoptimization",
      "autonomous_loop.refinement",
      "autonomous_loop.refinement_cycle",
      "autonomous_loop.forward_selection",
      "autonomous_loop.knowledge_refresh"
    ].includes(String(event.state || "").toLowerCase()))
    .map((event) => {
      const row = normalizeAgentStepRow({
        ...event,
        at: event.created_at,
        log_source: "workflow_event"
      });
      return {
        time: row.time,
        type: event.state || "workflow_event",
        status: row.status,
        title: row.action,
        summary: row.detail || row.summary,
        strategy_id: row.strategy_id,
        variant_id: row.variant_id,
        run_id: row.run_id,
        metrics: row.metrics
      };
    });
  const dbRuns = (database.runs || []).map((run) => ({
    time: run.completed_at || run.created_at,
    type: `db.${run.run_type || "run"}`,
    status: run.status,
    title: `${humanizeIdentifier(run.run_type || "run")} ${run.status || "recorded"}`,
    summary: [
      run.symbol && run.timeframe ? `${run.symbol} ${run.timeframe}` : "",
      run.metrics?.profit_factor !== null && run.metrics?.profit_factor !== undefined ? `PF ${formatMetric(run.metrics.profit_factor)}` : "",
      run.metrics?.trade_count !== null && run.metrics?.trade_count !== undefined ? `${run.metrics.trade_count} trades` : "",
      run.failure_category ? `Failure ${humanizeIdentifier(run.failure_category)}` : ""
    ].filter(Boolean).join(", "),
    strategy_id: run.strategy_id,
    variant_id: run.variant_id,
    run_id: run.run_id,
    metrics: compactObject(run.metrics || {})
  }));
  const seen = new Set();
  return [...local, ...dbWorkflowEvents, ...dbRuns]
    .filter((item) => item.time)
    .sort((a, b) => Date.parse(b.time) - Date.parse(a.time))
    .filter((item) => {
      const key = [item.type, item.strategy_id, item.variant_id, item.run_id, item.time].join("|");
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .slice(0, limit);
}

function summarizeAgentProblems(entries, database, heartbeat, resources = null) {
  // Older work-item failures omitted candidate identity, but retained the
  // exact failed source hash in their bounded semantic diagnostics.
  entries = entries.map((entry) => {
    if (activityEvent(entry) !== "work_item.failed" || entry.kind !== "source_reverification"
      || (entry.strategy_id && entry.variant_id)) return entry;
    const hash = String(entry.message || "").match(/"source_sha256"\s*:\s*"([a-f0-9]{64})"/i)?.[1];
    const matches = new Map(hash ? entries
      .filter((row) => row.source_sha256 === hash && row.strategy_id && row.variant_id)
      .map((row) => [`${row.strategy_id}:${row.variant_id}`, row]) : []);
    const match = matches.size === 1 ? [...matches.values()][0] : null;
    return match && (!entry.strategy_id || entry.strategy_id === match.strategy_id)
      && (!entry.variant_id || entry.variant_id === match.variant_id)
      ? { ...entry, strategy_id: match.strategy_id, variant_id: match.variant_id } : entry;
  });
  const hasLocalResourceSkips = entries.some((entry) => activityEvent(entry).toLowerCase() === "cycle.resource_skipped");
  const syntheticDbEvents = (database.workflow_events || [])
    .filter((event) => ["failed", "skipped"].includes(event.status))
    .filter((event) => !(hasLocalResourceSkips && String(event.state || "").toLowerCase() === "autonomous_loop.resource_guard"))
    .map((event) => {
      // Pre-persistence reviews can have null foreign keys. Recover identity
      // only from an unambiguous local verification of the exact source hash.
      const hash = event.state === "autonomous_loop.source_verification"
        ? event.payload?.source_sha256 || event.payload?.diagnostics?.verification?.source_sha256
        : null;
      const matches = new Map(hash ? entries
        .filter((entry) => entry.source_sha256 === hash && entry.strategy_id && entry.variant_id)
        .map((entry) => [`${entry.strategy_id}:${entry.variant_id}`, entry]) : []);
      const match = matches.size === 1 ? [...matches.values()][0] : null;
      const identity = match && (!event.strategy_id || event.strategy_id === match.strategy_id)
        && (!event.variant_id || event.variant_id === match.variant_id) ? match : null;
      return {
        at: event.created_at,
        event: event.state,
        status: event.status,
        strategy_id: event.strategy_id || identity?.strategy_id || null,
        variant_id: event.variant_id || identity?.variant_id || null,
        message: event.payload?.message || event.payload?.reason || event.payload?.note || "",
        payload: event.payload,
        log_source: "workflow_event"
      };
    });
  const allEntries = [...entries, ...syntheticDbEvents].sort((a, b) => Date.parse(logTime(a)) - Date.parse(logTime(b)));
  const groups = new Map();
  for (const entry of modelProblemEvidence(allEntries, {
    eventOf: entry => activityEvent(entry).toLowerCase(),
    timeOf: logTime,
    purposeOf: modelProblemPurpose
  })) {
    const problem = classifyProblem(entry, allEntries);
    if (!problem) continue;
    const current = groups.get(problem.key) || {
      category: problem.category,
      title: problem.title,
      latest_detail: "",
      tried: new Set(),
      strategies: new Set(),
      events: [],
      count: 0,
      first_at: null,
      last_at: null
    };
    current.count += 1;
    current.latest_detail = problem.detail || current.latest_detail;
    for (const tried of problem.tried) current.tried.add(tried);
    if (problem.strategy_id) current.strategies.add(problem.strategy_id);
    for (const strategy of entry.related_strategy_ids || []) current.strategies.add(strategy);
    current.events.push(problem.strategy_id && !entry.strategy_id
      ? { ...entry, strategy_id: problem.strategy_id }
      : entry);
    const time = logTime(entry);
    current.first_at = current.first_at && current.first_at < time ? current.first_at : time;
    current.last_at = current.last_at && current.last_at > time ? current.last_at : time;
    groups.set(problem.key, current);
  }
  return mergeSimilarProblemGroups([...groups.values()])
    .map((group) => {
      const resolution = resolveProblemGroup(group, allEntries, heartbeat, resources);
      const needsHuman = problemNeedsHumanAttention(group, resolution, allEntries);
      return {
        category: group.category,
        title: group.title,
        count: group.count,
        affected_strategy_count: group.strategies.size,
        affected_strategy_ids: [...group.strategies].slice(0, 10),
        first_at: group.first_at,
        last_at: group.last_at,
        latest_detail: sanitizeLogText(group.latest_detail),
        tried: [...group.tried].slice(0, 5),
        resolution_status: resolution,
        solved: resolution === "solved",
        handled: resolution === "solved" || resolution === "agent_recovered",
        needs_human_intervention: needsHuman
      };
    })
    .sort((a, b) => {
      if (a.needs_human_intervention !== b.needs_human_intervention) return a.needs_human_intervention ? -1 : 1;
      if (a.count !== b.count) return b.count - a.count;
      return String(b.last_at || "").localeCompare(String(a.last_at || ""));
    });
}

function mergeSimilarProblemGroups(groups) {
  const merged = new Map();
  for (const group of groups) {
    const key = problemGroupMergeKey(group);
    const current = merged.get(key);
    if (!current) {
      merged.set(key, {
        ...group,
        tried: new Set(group.tried || []),
        strategies: new Set(group.strategies || []),
        events: [...(group.events || [])]
      });
      continue;
    }

    current.count = Math.max(Number(current.count || 0), Number(group.count || 0));
    if (group.latest_detail) current.latest_detail = group.latest_detail;
    for (const tried of group.tried || []) current.tried.add(tried);
    for (const strategy of group.strategies || []) current.strategies.add(strategy);
    current.events.push(...(group.events || []));
    if (!current.first_at || (group.first_at && group.first_at < current.first_at)) current.first_at = group.first_at;
    if (!current.last_at || (group.last_at && group.last_at > current.last_at)) current.last_at = group.last_at;
  }
  return [...merged.values()].map((group) => ({
    ...group,
    events: (group.events || []).sort((a, b) => Date.parse(logTime(a)) - Date.parse(logTime(b)))
  }));
}

function problemGroupMergeKey(group) {
  if (group?.category === "model") {
    const events = Array.isArray(group.events) ? group.events : [];
    const purpose = events.map((entry) => modelProblemPurpose(entry)).find(Boolean);
    const message = [...events]
      .reverse()
      .map((entry) => entry?.message || entry?.payload?.message || "")
      .find(Boolean) || group.latest_detail;
    return [
      "model",
      purpose || "unknown_purpose",
      normalizeProblemGroupText(modelProblemMessageForPurpose(purpose, message))
    ].join(":");
  }
  const detail = normalizeProblemGroupText(group.latest_detail);
  const title = normalizeProblemGroupText(group.title);
  // Source-verification failures require an exact candidate verification pass
  // to resolve. Do not merge them with earlier rule failures merely because
  // both report the same rule code; a local cleanup is not semantic approval.
  if (group.title === "MQL5 semantic verification failed") {
    return [group.category || "validation", "source_verification", detail || title].join(":");
  }
  return [group.category || "agent", detail || title || "problem"].join(":");
}

function normalizeProblemGroupText(value) {
  return sanitizeLogText(value)
    .toLowerCase()
    .replace(/\bwork_[a-f0-9]{12,}\b/g, "work_<id>")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 240);
}

function classifyProblem(entry, entries = []) {
  const event = activityEvent(entry).toLowerCase();
  const rawStatus = String(entry.status || "").toLowerCase();
  const status = normalizeActivityStatus(entry.status, entry);
  let strategyId = entry.strategy_id || entry.seed?.strategy_id || entry.payload?.strategy_id || null;
  const message = sanitizeLogText(entry.message || entry.detail || entry.payload?.message || "");
  const toolName = String(entry.tool || entry.tool_name || "");
  const errorCode = String(
    entry.error_code
    || entry.payload?.error_code
    || entry.payload?.result?.error_code
    || ""
  );

  if (event === "tool.call" && toolName === "memory.search_similar_alpha" && entry.ok === false) {
    return null;
  }
  if (event !== "candidate.duplicate_check_failed" && errorCode === "duplicate_alpha_check_unavailable") {
    return null;
  }
  if (event === "candidate.duplicate_check_failed") {
    const inputBudgetFailure = /adjudication evidence exceeded \d+ characters/i.test(message);
    const invalidResponse = entry.failure_class === "response_invalid"
      || /A duplicate-alpha pass reason must evidence the stated core difference/i.test(message);
    const retries = Math.max(0, Number(entry.retry_count ?? entry.payload?.retry_count ?? 0));
    return {
      key: invalidResponse
        ? "model:duplicate_alpha_response_invalid"
        : `memory:duplicate_alpha_check_unavailable:${inputBudgetFailure ? "input_budget" : entry.failure_class || "unavailable"}`,
      category: invalidResponse ? "model" : "memory",
      title: invalidResponse ? "Duplicate-alpha adjudication response invalid" : "Duplicate-alpha check unavailable",
      detail: message || "Duplicate-alpha check failed after one retry; candidate skipped before source generation.",
      strategy_id: strategyId,
      tried: [retries > 0
        ? `Retried ${retries} time(s) inline, discarded this candidate, and continued without a retry queue.`
        : "No retry was made; discarded this candidate before source generation and continued without a retry queue."]
    };
  }
  if (event === "candidate.precompile_semantic_failed") {
    const issueCodes = uniqueStrings(Array.isArray(entry.issue_codes) ? entry.issue_codes : []);
    return {
      key: `validation:precompile_semantic:${issueCodes.join(";") || "failed"}`,
      category: "validation",
      title: "MQL5 precompile semantic validation failed",
      detail: issueCodes.join("; ") || "precompile semantic validation failed",
      strategy_id: strategyId,
      tried: ["Routed the static API diagnostics through bounded source repair before MetaEditor compilation."]
    };
  }
  if (event === "candidate.compile_failed") {
    const reason = compileFailureKind(entry.diagnostics);
    return {
      key: `compile:${reason}`,
      category: "compile",
      title: reason === "compiled_ex5_missing" ? "Compiled EX5 was missing" : "Strategy compile failed",
      detail: reason,
      strategy_id: strategyId,
      tried: ["Retried compilation after model repair."]
    };
  }
  if (/Stopped paid compile repair because/i.test(message)) {
    // A work-item failure may propagate the terminal candidate error without
    // its strategy ID. Match only an unambiguous, immediate terminal event.
    if (!strategyId) {
      const terminals = entries.filter((item) => (
        activityEvent(item).toLowerCase() === "candidate.terminal_failed"
        && item.strategy_id && item.message === message
        && (!entry.pid || item.pid === entry.pid)
        && Date.parse(logTime(entry)) >= Date.parse(logTime(item))
        && Date.parse(logTime(entry)) - Date.parse(logTime(item)) <= 5000
      ));
      if (terminals.length === 1) strategyId = terminals[0].strategy_id;
    }
  }
  if (/Stopped paid compile repair because/i.test(message) && strategyId) {
    const previousCompile = [...entries].reverse().find((item) => (
      item.strategy_id === strategyId
      && activityEvent(item).toLowerCase() === "candidate.compile_failed"
      && Date.parse(logTime(item)) <= Date.parse(logTime(entry))
    ));
    const kind = compileFailureKind(previousCompile?.diagnostics);
    return {
      key: `compile:no_progress:${event}:${kind}`,
      category: "compile",
      title: "Strategy compile repair made no progress",
      detail: `${message} (${kind})`,
      strategy_id: strategyId,
      tried: ["Stopped bounded paid repair, rejected the candidate, and continued with the next work item."]
    };
  }
  if (event === "candidate.validation_failed") {
    const detail = Array.isArray(entry.errors) ? entry.errors.join("; ") : message || "validation failed";
    return {
      key: `validation:${detail.slice(0, 120)}`,
      category: "validation",
      title: "Candidate failed MQL5 rule validation",
      detail,
      strategy_id: strategyId,
      tried: ["Sent diagnostics back through the repair path and revalidated."]
    };
  }
  if (event === "autonomous_loop.validation" && status === "failed") {
    const detail = Array.isArray(entry.payload?.errors) && entry.payload.errors.length
      ? entry.payload.errors.join("; ")
      : message || "validation failed";
    return {
      // Keep this key distinct so mergeSimilarProblemGroups retains the larger
      // local attempt count instead of double-counting its terminal DB record.
      key: `validation:workflow_event:${detail.slice(0, 120)}`,
      category: "validation",
      title: "Candidate failed MQL5 rule validation",
      detail,
      strategy_id: strategyId,
      tried: ["Sent diagnostics back through the repair path and revalidated."]
    };
  }
  if (errorCode === "candidate_validation_failed" || /^Strategy validation failed:/i.test(message)) {
    const detail = message.replace(/^Strategy validation failed:\s*/i, "").trim() || "validation failed";
    return {
      // Terminal/cycle/work-item events propagate the detailed local failure.
      // A per-event key lets the later merge use the highest source count.
      key: `validation:propagated:${event}:${detail.slice(0, 120)}`,
      category: "validation",
      title: "Candidate failed MQL5 rule validation",
      detail,
      strategy_id: strategyId,
      tried: ["Sent diagnostics back through the repair path and revalidated."]
    };
  }
  if (event.includes("source_verification") && (
    event.includes("passed") ||
    ["completed", "ok", "success", "succeeded"].includes(rawStatus) ||
    status === "completed"
  )) {
    return null;
  }
  if (event === "candidate.source_verification_failed" || event.includes("source_verification")) {
    // This is the terminal wrapper of a previously reported review, rather
    // than another semantic-review attempt. Keep it as resolution evidence.
    if (event === "autonomous_loop.source_verification" && entry.payload?.diagnostics?.verification) return null;
    const issues = entry.verification?.model_review?.issues
      || entry.payload?.model_review?.issues
      || entry.payload?.verification?.model_review?.issues
      || entry.payload?.diagnostics?.verification?.model_review?.issues
      || [];
    const issueCodes = uniqueStrings([
      ...issues.map((issue) => issue?.code).filter(Boolean),
      ...(Array.isArray(entry.model_issue_codes) ? entry.model_issue_codes : []),
      ...(Array.isArray(entry.payload?.model_issue_codes) ? entry.payload.model_issue_codes : []),
      ...(Array.isArray(entry.rule_error_codes) ? entry.rule_error_codes : []),
      ...(Array.isArray(entry.payload?.rule_validation?.errors) ? entry.payload.rule_validation.errors : []),
      ...(Array.isArray(entry.verification?.rule_validation?.errors) ? entry.verification.rule_validation.errors : []),
      ...(Array.isArray(entry.static_issue_codes) ? entry.static_issue_codes : []),
      ...(Array.isArray(entry.payload?.static_analysis?.findings) ? entry.payload.static_analysis.findings.map((issue) => issue?.code) : [])
    ]);
    const issueSummaries = Array.isArray(entry.model_issue_summaries)
      ? entry.model_issue_summaries
      : Array.isArray(entry.payload?.model_issue_summaries)
      ? entry.payload.model_issue_summaries
      : [];
    const failedChecks = uniqueStrings([
      ...(Array.isArray(entry.failed_model_checks) ? entry.failed_model_checks : []),
      ...(Array.isArray(entry.payload?.failed_model_checks) ? entry.payload.failed_model_checks : [])
    ]);
    const detail = issueCodes.length
      ? issueCodes.sort().join("; ")
      : issueSummaries.length
      ? issueSummaries.map((issue) => issue?.code || issue?.message).filter(Boolean).join("; ")
      : failedChecks.length
      ? failedChecks.sort().join("; ")
      : message || "compiler-clean source did not pass semantic verification";
    return {
      // Merge local attempts with their persisted workflow records by issue,
      // using the larger source count rather than counting each attempt twice.
      key: `validation:source_verification:${event}:${detail.slice(0, 160)}`,
      category: "validation",
      title: "MQL5 semantic verification failed",
      detail,
      strategy_id: strategyId,
      tried: ["Checked compiled source against rule, API, and strategy-semantic gates; source repair is bounded and parameter-only adaptations prohibit structural rewrites."]
    };
  }
  if (event === "cycle.failed") {
    const reason = extractFailureReason(message) || message || "cycle failed";
    return {
      key: `cycle:${problemCategoryFromText(reason)}:${reason.slice(0, 160)}`,
      category: problemCategoryFromText(reason),
      title: problemTitleFromText(reason),
      detail: reason,
      strategy_id: strategyId,
      tried: attemptedFixesForText(reason)
    };
  }
  if (event === "candidate.model_failed" || event === "model.call_failed") {
    const purpose = modelProblemPurpose(entry);
    const detail = modelProblemDetail(entry, message);
    return {
      key: modelProblemKey(entry, message, event, purpose),
      category: "model",
      title: modelProblemTitle(purpose),
      detail,
      strategy_id: strategyId,
      tried: modelAttemptedFixesForPurpose(purpose)
    };
  }
  if (event === "candidate.repair_failed") {
    return {
      key: `repair:${message.slice(0, 160) || "repair_failed"}`,
      category: "repair",
      title: "Candidate repair failed",
      detail: message || "repair failed",
      strategy_id: strategyId,
      tried: ["Stopped the repair chain and recorded the failure."]
    };
  }
  if (event === "cycle.resource_skipped") {
    const detail = Array.isArray(entry.reasons) ? entry.reasons.join("; ") : message || "resource guard skipped cycle";
    return {
      key: `resource:${detail.slice(0, 160)}`,
      category: "resource",
      title: "Resource guard skipped work",
      detail,
      strategy_id: strategyId,
      tried: ["Backed off instead of starting new MT5 work under unsafe resource conditions."]
    };
  }
  if (rawStatus === "skipped" && event.includes("resource_guard")) {
    const detail = Array.isArray(entry.payload?.reasons)
      ? entry.payload.reasons.join("; ")
      : message || "resource guard skipped cycle";
    return {
      key: `resource:${detail.slice(0, 160)}`,
      category: "resource",
      title: "Resource guard skipped work",
      detail,
      strategy_id: strategyId,
      tried: ["Backed off instead of starting new MT5 work under unsafe resource conditions."]
    };
  }
  if (event === "cycle.budget_blocked") {
    return {
      key: "budget:provider_budget_cap",
      category: "budget",
      title: "Provider budget cap blocked work",
      detail: message || "provider budget cap reached",
      strategy_id: strategyId,
      tried: ["Waited for the next UTC budget window."]
    };
  }
  if (rawStatus === "skipped" && event.includes("budget_guard")) {
    return {
      key: "budget:provider_budget_cap",
      category: "budget",
      title: "Provider budget cap blocked work",
      detail: message || "provider budget cap reached",
      strategy_id: strategyId,
      tried: ["Waited for the next UTC budget window."]
    };
  }
  if (event === "operator_action.failed" || event === "operator_correction.model_failed") {
    return {
      key: `operator:${message.slice(0, 160) || event}`,
      category: "operator",
      title: "Operator action processing failed",
      detail: message || event,
      strategy_id: strategyId,
      tried: ["Recorded the failed inbox action for review."]
    };
  }
  if (event === "condition.optimization_run_failed") {
    return {
      key: `optimization:${message.slice(0, 160) || "optimization_run_failed"}`,
      category: "optimization",
      title: "Condition optimization run failed",
      detail: message || "optimization run failed",
      strategy_id: strategyId,
      tried: ["Continued the parameter sweep when possible."]
    };
  }
  if (event === "condition.mt5_optimizer_failed" && entry.fallback_to_sequential_sweep === true) {
    const detail = extractFailureReason(message) || message || "MT5 optimizer failed; sequential fallback enabled";
    return {
      key: `optimization:mt5_optimizer_fallback:${detail.slice(0, 160)}`,
      category: "optimization",
      title: "MT5 optimizer fallback used",
      detail,
      strategy_id: strategyId,
      tried: ["Fell back to sequential parameter sweeps and continued optimization."]
    };
  }
  if ((entry.ok === false || status === "failed") && toolName.startsWith("memory.")) {
    return {
      key: `memory:${toolName}`,
      category: "memory",
      title: "Memory operation failed",
      detail: message || `${toolName} failed`,
      strategy_id: strategyId,
      tried: ["Preserved local evidence and continued the cycle so the idempotent memory write can be retried."]
    };
  }
  if (entry.ok === false || status === "failed") {
    const detail = extractFailureReason(message || toolName || event) || message || toolName || event;
    const category = problemCategoryFromText(detail);
    return {
      key: `${category}:${event}:${detail.slice(0, 160)}`,
      category,
      title: problemTitleFromText(detail),
      detail,
      strategy_id: strategyId,
      tried: attemptedFixesForText(message || event)
    };
  }
  return null;
}

function extractFailureReason(text) {
  const value = String(text || "");
  const payload = extractJsonPayload(value);
  const data = payload?.data || payload || null;
  const explicitReportExists = typeof data?.report_exists === "boolean" ? data.report_exists : null;
  const explicitNativeReportMissing = typeof data?.native_report_missing === "boolean" ? data.native_report_missing : null;
  const failureReason = data?.failure_reason || data?.diagnostics?.failure_reason || data?.failure_category;
  if (failureReason) return String(failureReason);
  if (explicitNativeReportMissing === true || explicitReportExists === false) return "MT5 native report missing";
  if (data && /mt5\.run_test|MT5 run/i.test(value)) {
    if (data.fatal_log_match) return "MT5 fatal log match";
    if (data.timed_out) return explicitReportExists ? "MT5 timed out after report was produced" : "MT5 run timed out before report";
    if (Number(data.exit_status || 0) !== 0) return "MT5 terminal exit status";
    if (explicitNativeReportMissing === false || explicitReportExists === true) return "MT5 run failed after report was produced";
  }
  const jsonReason = value.match(/"failure_reason"\s*:\s*"([^"]+)"/i);
  if (jsonReason) return jsonReason[1];
  if (/missing candidate alpha_signature/i.test(value)) return "model response missing candidate alpha_signature";
  if (/compiled_ex5_missing/i.test(value)) return "compiled_ex5_missing";
  if (/budget/i.test(value) && /cap|exceed/i.test(value)) return "provider budget cap reached";
  if (/mt5/i.test(value) && /report/i.test(value) && /not produced|missing/i.test(value) && !/"native_report_missing"\s*:\s*false/i.test(value)) return "MT5 native report missing";
  if (/compile failed/i.test(value)) return "compile failed";
  return "";
}

function compileFailureKind(diagnostics = {}) {
  const kinds = compileDiagnosticKinds(diagnostics);
  const kind = kinds.find((value) => !["compile_errors", "compile_failed"].includes(value)) || kinds[0];
  if (kind) return kind;
  return diagnostics?.failure_reason || extractFailureReason(JSON.stringify(diagnostics || {})) || "compile_failed";
}

function extractJsonPayload(value) {
  const text = String(value || "");
  const start = text.indexOf("{");
  if (start < 0) return null;
  try {
    return JSON.parse(text.slice(start));
  } catch {
    return null;
  }
}

function problemCategoryFromText(text) {
  const value = String(text || "").toLowerCase();
  if (value.includes("postflight failed")) return "repair";
  if (/(?:precompile[_ ]semantic[_ ]validation|source[_ ]semantic[_ ]verification)/.test(value)) return "validation";
  if (value.includes("budget")) return "budget";
  if (value.includes("resource") || /\bram\b/.test(value) || value.includes("disk")) return "resource";
  if (value.includes("compile") || value.includes("ex5")) return "compile";
  if (value.includes("mt5") || value.includes("report")) return "mt5";
  if (value.includes("model") || value.includes("alpha_signature") || value.includes("json")) return "model";
  if (value.includes("validation") || value.includes("mql5 rule")) return "validation";
  if (value.includes("optimization")) return "optimization";
  if (value.includes("memory") || value.includes("embedding") || value.includes("vectorize")) return "memory";
  return "agent";
}

function problemTitleFromText(text) {
  const category = problemCategoryFromText(text);
  const titles = {
    budget: "Provider budget blocked work",
    resource: "Resource guard blocked work",
    compile: "Strategy compile problem",
    mt5: "MT5 run or report problem",
    model: "Model output problem",
    validation: "Strategy validation problem",
    optimization: "Optimization problem",
    memory: "Memory operation problem",
    repair: "Postflight integrity check failed",
    agent: "Agent cycle problem"
  };
  return titles[category] || "Agent cycle problem";
}

function attemptedFixesForText(text) {
  const category = problemCategoryFromText(text);
  const payload = extractJsonPayload(text);
  const data = payload?.data || payload || null;
  const fixes = {
    budget: ["Paused new model work until the next UTC budget window."],
    resource: ["Skipped the cycle and backed off before launching more MT5 work."],
    compile: ["Ran compile repair attempts before giving up on the candidate."],
    mt5: data?.report_exists === true
      ? ["Recorded the MT5 terminal status/log failure with the produced report path."]
      : ["Failed the run when native report evidence was missing."],
    model: ["Rejected malformed model output rather than substituting a fake strategy."],
    validation: ["Used the candidate repair path and re-ran validation."],
    optimization: ["Recorded the failed optimization run and continued when possible."],
    repair: ["Stopped the affected workflow because its postflight evidence contract did not pass."],
    agent: ["Recorded the failed cycle and returned to the normal backoff loop."]
  };
  return fixes[category] || fixes.agent;
}

function modelProblemPurpose(entry) {
  const explicitPurpose = String(entry?.purpose || entry?.payload?.purpose || "").trim();
  if (explicitPurpose) return explicitPurpose;
  const event = activityEvent(entry).toLowerCase();
  if (event === "candidate.semantic_flash_preflight_failed") return "mql5_semantic_flash_preflight";
  if (["candidate.model_failed", "candidate.model_retry", "candidate.model_retry_recovered"].includes(event)) {
    const stage = String(entry?.stage || entry?.payload?.stage || "").trim().toLowerCase();
    if (["idea", "source"].includes(stage)) return `candidate_${stage}_generation`;
  }
  const text = String(
    entry?.message
    || entry?.detail
    || entry?.payload?.message
    || ""
  ).toLowerCase();
  return [
    "mql5_semantic_flash_preflight",
    "mql5_semantic_review",
    "duplicate_alpha_binary_adjudication",
    "candidate_idea_generation",
    "candidate_source_generation",
    "near_miss_refinement",
    "source_repair",
    "repair_validation"
  ].find((purpose) => text.includes(purpose)) || "";
}

function modelProblemKey(entry, message, event, purpose) {
  const stableMessage = modelProblemMessageForPurpose(purpose, message)
    .replace(/\([^)]*(?:terminated|fetch failed|socket hang up|network|timeout|abort)[^)]*\)/ig, "")
    .replace(/\bsha256_16=[a-f0-9]+\b/ig, "sha256_16=<hash>")
    .replace(/\bchars=\d+\b/ig, "chars=<n>")
    .replace(/\bmax_message_chars=\d+\b/ig, "max_message_chars=<n>")
    .replace(/\btimeout_ms=\d+\b/ig, "timeout_ms=<n>")
    .replace(/\s+/g, " ")
    .trim();
  const failureStage = String(entry?.failure_stage || entry?.payload?.failure_stage || "").trim();
  const transportError = String(
    entry?.response_signature?.transport_error ||
    entry?.payload?.response_signature?.transport_error ||
    ""
  ).trim();
  return [
    "model",
    purpose || event,
    failureStage || "unknown_stage",
    transportError || "",
    stableMessage || "model_failed"
  ].filter(Boolean).join(":").slice(0, 240);
}

function modelProblemDetail(entry, message) {
  const purpose = modelProblemPurpose(entry);
  const maxTokensEnv = String(entry?.max_tokens_env || entry?.payload?.max_tokens_env || "").trim();
  const maxTokens = Number(entry?.max_tokens ?? entry?.payload?.max_tokens);
  const failureStage = String(entry?.failure_stage || entry?.payload?.failure_stage || "").trim();
  const httpStatus = Number(entry?.http_status ?? entry?.payload?.http_status);
  const finishReason = String(entry?.finish_reason || entry?.payload?.finish_reason || "").trim();
  const requestSignature = entry?.request_signature || entry?.payload?.request_signature || null;
  const responseSignature = entry?.response_signature || entry?.payload?.response_signature || null;
  const parts = [modelProblemMessageForPurpose(purpose, message)];
  if (purpose && !parts[0].toLowerCase().includes(purpose.toLowerCase())) parts.push(`purpose=${purpose}`);
  if (failureStage) parts.push(`failure_stage=${failureStage}`);
  if (Number.isFinite(httpStatus) && httpStatus > 0) parts.push(`http_status=${httpStatus}`);
  if (finishReason) parts.push(`finish_reason=${finishReason}`);
  if (maxTokensEnv && !parts[0].includes(maxTokensEnv)) parts.push(`max_tokens_env=${maxTokensEnv}`);
  if (Number.isFinite(maxTokens) && maxTokens > 0) parts.push(`max_tokens=${maxTokens}`);
  const responseSummary = modelResponseSignatureBrief(responseSignature);
  if (responseSummary) parts.push(`response_signature=${responseSummary}`);
  const requestSummary = modelRequestSignatureBrief(requestSignature);
  if (requestSummary) parts.push(`request_signature=${requestSummary}`);
  return parts.join("; ");
}

function modelProblemMessageForPurpose(purpose, message) {
  const fallback = message || "model call failed";
  const replacements = {
    mql5_semantic_flash_preflight: "DeepSeek response for mql5_semantic_flash_preflight was truncated before valid JSON. Reduce the flash-preflight review payload or increase TIRO_AUTONOMOUS_MQL5_SEMANTIC_FLASH_PREFLIGHT_MAX_TOKENS.",
    mql5_semantic_review: "DeepSeek response for mql5_semantic_review was truncated before valid JSON. Reduce the semantic-review payload or increase TIRO_AUTONOMOUS_MQL5_SEMANTIC_REVIEW_MAX_TOKENS."
  };
  if (/truncated before valid json/i.test(fallback) && replacements[purpose]) return replacements[purpose];
  if (/ended before a model response was received/i.test(fallback)) {
    return purpose
      ? `DeepSeek request for ${purpose} ended before a model response was received.`
      : "DeepSeek request ended before a model response was received.";
  }
  return fallback;
}

function modelProblemTitle(purpose) {
  const labels = {
    candidate_generation: "Candidate generation",
    candidate_idea_generation: "Candidate idea generation",
    candidate_source_generation: "Candidate source generation",
    mql5_semantic_flash_preflight: "MQL5 semantic Flash preflight",
    mql5_semantic_review: "MQL5 semantic review"
  };
  return purpose ? `Model call failed (${labels[purpose] || humanizeIdentifier(purpose)})` : "Model call failed";
}

function modelAttemptedFixesForPurpose(purpose) {
  if (purpose === "mql5_semantic_flash_preflight") {
    return ["Skipped the non-authoritative Flash preflight and continued to mandatory semantic review when possible."];
  }
  if (purpose === "mql5_semantic_review") {
    return ["Failed closed until the mandatory semantic review can return valid JSON."];
  }
  if (["candidate_generation", "candidate_idea_generation", "candidate_source_generation"].includes(purpose)) {
    return ["Retried the candidate generation stage with the same schema requirements and recorded redacted request/response signatures."];
  }
  return ["Failed the current cycle instead of inventing a deterministic replacement."];
}

function modelResponseSignatureBrief(signature) {
  if (!signature || typeof signature !== "object") return "";
  const parts = [];
  if (signature.no_response_received) parts.push("none_received");
  if (signature.sha256_16) parts.push(`sha256_16=${signature.sha256_16}`);
  if (Number.isFinite(Number(signature.char_count))) parts.push(`chars=${Number(signature.char_count)}`);
  if (Number.isFinite(Number(signature.object_opens)) || Number.isFinite(Number(signature.object_closes))) {
    parts.push(`objects=${Number(signature.object_opens || 0)}/${Number(signature.object_closes || 0)}`);
  }
  if (Number.isFinite(Number(signature.array_opens)) || Number.isFinite(Number(signature.array_closes))) {
    parts.push(`arrays=${Number(signature.array_opens || 0)}/${Number(signature.array_closes || 0)}`);
  }
  if (signature.unterminated_string) parts.push("unterminated_string=true");
  if (signature.dangling_escape) parts.push("dangling_escape=true");
  if (signature.finish_reason) parts.push(`finish_reason=${signature.finish_reason}`);
  if (signature.transport_error) parts.push(`transport_error=${signature.transport_error}`);
  if (signature.transport_error_code) parts.push(`transport_error_code=${signature.transport_error_code}`);
  if (signature.parse_error) parts.push(`parse_error=${sanitizeLogText(signature.parse_error).slice(0, 120)}`);
  return parts.join(",");
}

function modelRequestSignatureBrief(signature) {
  if (!signature || typeof signature !== "object") return "";
  const parts = [];
  if (signature.sha256_16) parts.push(`sha256_16=${signature.sha256_16}`);
  if (Number.isFinite(Number(signature.message_count))) parts.push(`messages=${Number(signature.message_count)}`);
  if (Number.isFinite(Number(signature.total_char_count))) parts.push(`chars=${Number(signature.total_char_count)}`);
  if (Number.isFinite(Number(signature.max_message_char_count))) parts.push(`max_message_chars=${Number(signature.max_message_char_count)}`);
  if (["none", "low", "high"].includes(signature.thinking_effort)) parts.push(`thinking=${signature.thinking_effort}`);
  if (Number.isFinite(Number(signature.timeout_ms))) parts.push(`timeout_ms=${Number(signature.timeout_ms)}`);
  return parts.join(",");
}

function resolveSemanticProblemGroup(group, entries) {
  // Groups can span strategies and variants. Every failed candidate needs its
  // own outcome; another variant's success cannot clear this candidate's issue.
  const outcomes = group.events.map((failure) => {
    const strategyId = failure.strategy_id || failure.seed?.strategy_id;
    const variantId = failure.variant_id || failure.seed?.variant_id;
    if (!strategyId) return "monitoring";
    const laterEntries = entries.filter((entry) => (
      (entry.strategy_id || entry.seed?.strategy_id) === strategyId
      && (!variantId || (entry.variant_id || entry.seed?.variant_id) === variantId)
      && Date.parse(logTime(entry)) > Date.parse(logTime(failure))
    )).sort((a, b) => Date.parse(logTime(a)) - Date.parse(logTime(b)));
    // A subsequent storage/backtest failure cannot undo a passed source review.
    // A new failed review of this variant does require another explicit pass.
    const latestReview = laterEntries.filter((entry) => (
      ["candidate.source_verification_passed", "candidate.source_verification_failed"].includes(activityEvent(entry).toLowerCase())
      || (activityEvent(entry).toLowerCase() === "autonomous_loop.source_verification"
        && (entry.status === "completed" || typeof entry.payload?.approved === "boolean"))
    )).at(-1);
    if (latestReview && (activityEvent(latestReview).toLowerCase() === "candidate.source_verification_passed"
      || (activityEvent(latestReview).toLowerCase() === "autonomous_loop.source_verification"
        && latestReview.status === "completed"))) return "solved";
    const outcome = laterEntries.filter((entry) => !latestReview || Date.parse(logTime(entry)) >= Date.parse(logTime(latestReview)))
      .filter((entry) => {
        const event = activityEvent(entry).toLowerCase();
        return event === "candidate.source_verification_passed"
          || (event === "autonomous_loop.source_verification" && entry.status === "completed")
          || ["candidate.terminal_failed", "cycle.failed", "condition.refinement_failed"].includes(event)
          || (event === "work_item.failed" && entry.kind === "source_reverification")
          || (["autonomous_loop.source_verification", "autonomous_loop.refinement"].includes(event)
            && entry.status === "failed" && entry.payload?.approved !== false);
      }).at(-1);
    if (!outcome) return "monitoring";
    return (activityEvent(outcome).toLowerCase() === "candidate.source_verification_passed"
      || (activityEvent(outcome).toLowerCase() === "autonomous_loop.source_verification" && outcome.status === "completed"))
      ? "solved" : "not_solved_for_candidate";
  });
  if (!outcomes.length || outcomes.includes("monitoring")) return "monitoring";
  return outcomes.includes("not_solved_for_candidate") ? "not_solved_for_candidate" : "solved";
}

function isDuplicateCheckProblem(group) {
  return (group.category === "memory" && group.title === "Duplicate-alpha check unavailable")
    || (group.category === "model" && group.title === "Duplicate-alpha adjudication response invalid");
}

function resolveDuplicateCheckProblem(group, entries) {
  const lastMs = Date.parse(group.last_at);
  const successes = entries.filter(entry => Date.parse(logTime(entry)) > lastMs
    && activityEvent(entry).toLowerCase() === "candidate.duplicate_checked"
    && entry.adjudication_used === true
    && String(entry.decision_source || "").toLowerCase() === "binary_adjudication");
  if (group.category === "model" && group.title === "Duplicate-alpha adjudication response invalid") {
    const fixLoaded = entries.some(entry => Date.parse(logTime(entry)) > lastMs
      && activityEvent(entry).toLowerCase() === "loop.boot"
      && entry.config?.duplicate_adjudication_reason_policy_version === "component_evidence_retry_v1"
      && successes.some(success => Date.parse(logTime(success)) > Date.parse(logTime(entry))));
    if (fixLoaded) return "solved";
  }
  const ceilings = group.events.map(entry => String(entry.message || entry.payload?.message || "")
    .match(/adjudication evidence exceeded (\d+) characters/i));
  if (ceilings.length && ceilings.every(Boolean)) {
    const failedCeiling = Math.max(...ceilings.map(match => Number(match[1])));
    const fixLoaded = entries.some(entry => Date.parse(logTime(entry)) > lastMs
      && activityEvent(entry).toLowerCase() === "loop.boot"
      && entry.config?.duplicate_adjudication_policy_version === "compact_cases_v2"
      && Number(entry.config?.duplicate_adjudication_prompt_max_chars) > failedCeiling
      && successes.some(success => Date.parse(logTime(success)) > Date.parse(logTime(entry))));
    if (fixLoaded) return "solved";
  }
  return successes.length ? "agent_recovered" : "unresolved";
}

function resolveProblemGroup(group, entries, heartbeat, resources = null) {
  if (isDuplicateCheckProblem(group)) return resolveDuplicateCheckProblem(group, entries);
  const latest = group.events[group.events.length - 1] || {};
  const strategyId = latest.strategy_id || latest.seed?.strategy_id || null;
  const lastMs = Date.parse(group.last_at || logTime(latest));
  if (group.title === "MQL5 semantic verification failed") return resolveSemanticProblemGroup(group, entries);
  if (group.category === "compile" && compileProblemRecovered(group, entries)) return "solved";
  if (group.category === "model" && modelProblemHasLaterPurposeRecovery(group, entries, lastMs)) {
    return "solved";
  }
  if (group.category === "model") {
    const purpose = group.events.map(modelProblemPurpose).find(Boolean);
    if (purpose && entries.some(entry => (
      Date.parse(logTime(entry)) > lastMs
      && activityEvent(entry).toLowerCase() === "model.call_completed"
      && modelProblemPurpose(entry) === purpose
    ))) return "agent_recovered";
  }
  if (group.category === "model" && modelProblemHasActiveBoundedRetry(group, entries)) {
    return "monitoring";
  }
  if (["model", "repair"].includes(group.category) && repairProblemHasLaterBoundedPolicy(group, entries, lastMs)) {
    return "solved";
  }
  if (group.category === "compile" && compileProblemHasLaterPreflightPolicy(group, entries, lastMs)) {
    return "solved";
  }
  if (group.category === "repair" && repairProblemHasLaterFilterContractPolicy(group, entries, lastMs)) {
    return "solved";
  }
  if (group.category === "budget" && optionalResearchBudgetProblemRecovered(group, entries, lastMs)) {
    return "agent_recovered";
  }
  const postflightKind = postflightProblemKind(group);
  if (postflightKind) {
    return entries.some((entry) => (
      Date.parse(logTime(entry)) > lastMs
      && postflightRecoveryMatches(group, entry, postflightKind)
    )) ? "solved" : "unresolved";
  }
  if (group.category === "resource") {
    const stillActive = resourceProblemStillActive(group.latest_detail, resources);
    if (stillActive === false) return "agent_recovered";
  }
  if (strategyId) {
    const laterSameStrategy = entries.filter((entry) => {
      const entryStrategy = entry.strategy_id || entry.seed?.strategy_id || null;
      return entryStrategy === strategyId && Date.parse(logTime(entry)) > lastMs;
    });
    if (laterSameStrategy.some((entry) => [
      "candidate.compile_ok",
      "cycle.completed",
      "condition.optimization_completed",
      "condition.forward_test_completed",
      "condition.final_reoptimization_completed",
      "condition.refinement_generated"
    ].includes(activityEvent(entry).toLowerCase()))) {
      return "solved";
    }
    if (laterSameStrategy.some((entry) => activityEvent(entry).toLowerCase() === "cycle.failed")) {
      return "not_solved_for_candidate";
    }
  }
  const laterProgress = entries.some((entry) => (
    Date.parse(logTime(entry)) > lastMs &&
    [
      "cycle.start",
      "candidate.generated",
      "cycle.completed",
      "condition.optimization_start",
      "condition.forward_test_start",
      "condition.final_reoptimization_start",
      "condition.refinement_generated",
      "work_item.completed",
      "health_audit.completed",
      "portfolio_refresh.completed",
      "cleanup.local_work.completed"
    ].includes(activityEvent(entry).toLowerCase())
  ));
  if (group.category === "resource") {
    const laterResourceRecovery = entries.some((entry) => {
      if (Date.parse(logTime(entry)) <= lastMs) return false;
      const event = activityEvent(entry).toLowerCase();
      const tool = activityToolName(entry).toLowerCase();
      return event === "resource_guard.stale_mt5_cleanup" ||
        event === "cleanup.mt5_profile.completed" ||
        event === "condition.optimization_start" ||
        event === "condition.optimization_completed" ||
        (event === "tool.call" && entry.ok === true && [
          "mt5.compile_mq5_temp",
          "mt5.generate_ini",
          "mt5.run_test",
          "report.parse_backtest_xml"
        ].includes(tool));
    });
    if (laterResourceRecovery) return "agent_recovered";
  }
  if (group.category === "mt5") {
    const laterMt5Recovery = entries.some((entry) => {
      if (Date.parse(logTime(entry)) <= lastMs) return false;
      const event = activityEvent(entry).toLowerCase();
      const tool = activityToolName(entry).toLowerCase();
      return event === "portfolio_evidence_refresh.completed" ||
        event === "condition.forward_test_completed" ||
        event === "condition.final_reoptimization_completed" ||
        event === "broad_expansion.completed" ||
        event === "cycle.completed" ||
        (event === "tool.call" && entry.ok === true && [
          "mt5.run_test",
          "report.parse_backtest_xml",
          "report.build_trait_sheet"
        ].includes(tool));
    });
    if (laterMt5Recovery) return "solved";
    const heartbeatFresh = heartbeat?.checked_at && Date.now() - Date.parse(heartbeat.checked_at) < 10 * 60 * 1000;
    if (heartbeatFresh && heartbeat?.status !== "failed") return "monitoring";
    return "unresolved";
  }
  if (laterProgress) return "agent_recovered";
  const heartbeatFresh = heartbeat?.checked_at && Date.now() - Date.parse(heartbeat.checked_at) < 10 * 60 * 1000;
  if (heartbeatFresh && heartbeat?.status !== "failed") return "monitoring";
  return "unresolved";
}

function postflightProblemKind(group) {
  const text = [
    group?.title,
    group?.latest_detail,
    ...(Array.isArray(group?.events) ? group.events.map((entry) => entry?.message || entry?.payload?.message || "") : [])
  ].join(" ");
  if (/broad characterization postflight failed/i.test(text)) return "broad";
  if (/final (?:pass|fail) postflight failed/i.test(text)) return "final";
  return null;
}

function postflightRecoveryMatches(group, entry, kind) {
  const groupEvents = Array.isArray(group?.events) ? group.events : [];
  const groupText = [group?.latest_detail, ...groupEvents.map((item) => item?.message || item?.payload?.message || "")].join(" ");
  const event = activityEvent(entry).toLowerCase();
  if (
    kind === "broad"
    && /monthly_return_series_not_recorded/i.test(groupText)
    && event === "loop.boot"
    && entry?.config?.broad_postflight_policy_version === "preserved_monthly_series_v1"
  ) {
    return true;
  }
  const strategyIds = new Set(groupEvents.flatMap((item) => [item?.strategy_id, item?.seed?.strategy_id]).filter(Boolean));
  const variantIds = new Set(groupEvents.flatMap((item) => [item?.variant_id, item?.seed?.variant_id]).filter(Boolean));
  const conditionIds = new Set(groupEvents.flatMap((item) => [item?.condition_id, item?.payload?.condition_id]).filter(Boolean));
  const entryStrategyId = entry?.strategy_id || entry?.seed?.strategy_id || null;
  const entryVariantId = entry?.variant_id || entry?.seed?.variant_id || null;
  const entryConditionId = entry?.condition_id || entry?.payload?.condition_id || null;
  if (strategyIds.size && (!entryStrategyId || !strategyIds.has(entryStrategyId))) return false;
  if (variantIds.size && entryVariantId && !variantIds.has(entryVariantId)) return false;
  if (conditionIds.size && entryConditionId && !conditionIds.has(entryConditionId)) return false;
  if (kind === "broad") return event === "strategy.evidence_persisted";
  return event === "condition.final_reoptimization_completed"
    || (event === "autonomous_loop.final_reoptimization" && String(entry.status || "").toLowerCase() === "completed");
}

function modelProblemHasLaterPurposeRecovery(group, entries, lastFailureMs) {
  const purpose = (Array.isArray(group?.events) ? group.events : [])
    .map((entry) => modelProblemPurpose(entry))
    .find(Boolean);
  if (!purpose) return false;
  return entries.some((entry) => {
    if (Date.parse(logTime(entry)) <= lastFailureMs) return false;
    const event = activityEvent(entry).toLowerCase();
    if (
      event === "loop.boot"
      && purpose === "mql5_semantic_review"
      && semanticReviewPayloadPolicyActive(entry?.config)
      && modelProblemWasLengthTruncation(group)
    ) {
      return true;
    }
    if (
      event === "loop.boot"
      && purpose === "mql5_semantic_flash_preflight"
      && flashPreflightNonThinkingPolicyActive(entry?.config)
    ) {
      return true;
    }
    if (
      event === "loop.boot"
      && boundedJsonModelPayloadPolicyActive(entry?.config)
      && ["duplicate_alpha_binary_adjudication", "source_repair", "repair_validation"].includes(purpose)
    ) {
      return true;
    }
    if ([
      "model.call_length_retry_recovered",
      "model.call_empty_retry_recovered",
      "model.response_validation_retry_recovered"
    ].includes(event)) {
      return modelProblemPurpose(entry) === purpose;
    }
    if (event === "candidate.model_retry_recovered") {
      return modelProblemPurpose(entry) === purpose;
    }
    if (purpose === "mql5_semantic_flash_preflight") {
      return event === "candidate.semantic_flash_preflight_completed";
    }
    if (purpose === "mql5_semantic_review") {
      return event === "candidate.semantic_review_completed";
    }
    if (purpose === "duplicate_alpha_binary_adjudication") {
      return event === "candidate.duplicate_checked"
        && entry.adjudication_used === true
        && String(entry.decision_source || "").toLowerCase() === "binary_adjudication";
    }
    return false;
  });
}

function modelProblemWasLengthTruncation(group) {
  return /truncated before valid json|finish_reason\s*[=:]\s*length/i.test([
    group?.latest_detail,
    ...(Array.isArray(group?.events) ? group.events.map((entry) => [
      entry?.message,
      entry?.finish_reason,
      entry?.payload?.message,
      entry?.payload?.finish_reason
    ].filter(Boolean).join(" ")) : [])
  ].filter(Boolean).join(" "));
}

function semanticReviewPayloadPolicyActive(config = {}) {
  return ["bounded_json_v5", "bounded_json_v6", "bounded_json_v7", "bounded_json_v8"].includes(config?.model_payload_policy_version)
    && Number(config?.mql5_semantic_review_max_tokens) >= 30000;
}

function flashPreflightNonThinkingPolicyActive(config = {}) {
  return ["bounded_json_v6", "bounded_json_v7", "bounded_json_v8"].includes(config?.model_payload_policy_version)
    && (
      config?.mql5_semantic_flash_preflight_thinking === "disabled"
      || config?.mql5_semantic_flash_preflight_thinking_effort === "none"
    )
    && Number(config?.mql5_semantic_flash_preflight_max_tokens) >= 30000;
}

function repairProblemHasLaterBoundedPolicy(group, entries, lastFailureMs) {
  const repairWasTruncated = /truncated before valid json/i.test([
    group?.latest_detail,
    ...(Array.isArray(group?.events) ? group.events.map((entry) => entry?.message || "") : [])
  ].join(" "));
  if (!repairWasTruncated) return false;
  return entries.some((entry) => (
    Date.parse(logTime(entry)) > lastFailureMs
    && activityEvent(entry).toLowerCase() === "loop.boot"
    && boundedRepairModelPayloadPolicyActive(entry?.config)
  ));
}

function compileProblemHasLaterPreflightPolicy(group, entries, lastFailureMs) {
  const coveredKinds = new Set([
    "generated_trade_preamble_invalid",
    "unsupported_indicator_constructor",
    "unsupported_position_type",
    "missing_new_bar_state"
  ]);
  let covered = coveredKinds.has(String(group?.latest_detail || ""));
  if (!covered && /compile repair|compile failed/i.test([
    group?.title,
    group?.latest_detail,
    ...(Array.isArray(group?.events) ? group.events.map((entry) => entry?.message || "") : [])
  ].join(" "))) {
    const strategyIds = [...(group?.strategies || [])];
    covered = strategyIds.length > 0 && strategyIds.every((strategyId) => {
      const failures = entries.filter((entry) => (
        activityEvent(entry).toLowerCase() === "candidate.compile_failed"
        && entry.strategy_id === strategyId
        && Date.parse(logTime(entry)) <= lastFailureMs
      ));
      return failures.length > 0 && coveredKinds.has(compileFailureKind(failures[failures.length - 1]?.diagnostics));
    });
  }
  if (!covered) return false;
  return entries.some((entry) => (
    Date.parse(logTime(entry)) > lastFailureMs
    && activityEvent(entry).toLowerCase() === "loop.boot"
    && entry?.config?.compile_preflight_policy_version === "canonical_runtime_preamble_v1"
  ));
}

function repairProblemHasLaterFilterContractPolicy(group, entries, lastFailureMs) {
  const detail = [
    group?.latest_detail,
    ...(Array.isArray(group?.events) ? group.events.map((entry) => entry?.message || "") : [])
  ].join(" ");
  if (!/Filtered candidate source (?:must declare input bool UseFilters|PassesFilters\(\) must bypass)/i.test(detail)) {
    return false;
  }
  return entries.some((entry) => (
    Date.parse(logTime(entry)) > lastFailureMs
    && activityEvent(entry).toLowerCase() === "loop.boot"
    && ["bounded_json_v4", "bounded_json_v5", "bounded_json_v6", "bounded_json_v7", "bounded_json_v8"].includes(entry?.config?.model_payload_policy_version)
    && Number(entry?.config?.repair_response_validation_max_attempts) >= 2
  ));
}

function optionalResearchBudgetProblemRecovered(group, entries, lastFailureMs) {
  const problemEvents = Array.isArray(group?.events) ? group.events : [];
  if (!problemEvents.length || !problemEvents.every((entry) => {
    const tool = activityToolName(entry).toLowerCase();
    const logicalTool = String(entry?.logical_tool || entry?.payload?.logical_tool || "").toLowerCase();
    return tool === "research.web_search" || logicalTool.startsWith("research.");
  })) {
    return false;
  }
  const recoveryDeadlineMs = lastFailureMs + 5 * 60 * 1000;
  return entries.some((entry) => {
    const entryMs = Date.parse(logTime(entry));
    if (entryMs < lastFailureMs || entryMs > recoveryDeadlineMs) return false;
    const event = activityEvent(entry).toLowerCase();
    if (event === "external_research.provider_unavailable") {
      return Number(entry?.fallback_source_count || entry?.payload?.fallback_source_count || 0) > 0;
    }
    const tool = activityToolName(entry).toLowerCase();
    return event === "tool.call"
      && tool === "research.local_lookup"
      && entry?.ok === true
      && Number(entry?.source_count || entry?.payload?.source_count || 0) > 0;
  });
}

function boundedJsonModelPayloadPolicyActive(config = {}) {
  if (["bounded_json_v2", "bounded_json_v3", "bounded_json_v4", "bounded_json_v5", "bounded_json_v6", "bounded_json_v7", "bounded_json_v8"].includes(config?.model_payload_policy_version)) return true;
  // Rolling-deployment compatibility: this release raised the duplicate default
  // from 2k to 3k in the same boot that activated the bounded Flash payload.
  return Number(config?.duplicate_adjudication_max_tokens) >= 3000
    && Number(config?.mql5_semantic_flash_preflight_max_tokens) >= 20000;
}

function boundedRepairModelPayloadPolicyActive(config = {}) {
  return ["bounded_json_v3", "bounded_json_v4", "bounded_json_v5", "bounded_json_v6", "bounded_json_v7", "bounded_json_v8"].includes(config?.model_payload_policy_version);
}

function resourceProblemStillActive(detail, resources) {
  if (!resources) return null;
  const value = String(detail || "").toLowerCase();
  if (value.includes("disk_free_pct")) {
    const freePct = Number(resources.disk?.free_pct);
    return Number.isFinite(freePct) ? freePct <= 5 : null;
  }
  if (value.includes("memory_used_pct")) {
    const usedPct = Number(resources.memory?.used_pct);
    const freeGb = Number(resources.memory?.free_gb);
    if (!Number.isFinite(usedPct)) return null;
    return usedPct >= 92 || (usedPct >= 85 && (!Number.isFinite(freeGb) || freeGb <= 0.5));
  }
  if (value.includes("mt5_processes_active")) {
    const counts = resources.process_summary?.counts || {};
    return Number(counts.mt5_terminal || 0) + Number(counts.mt5_metaeditor || 0) > 0;
  }
  return null;
}

function problemNeedsHumanAttention(group, resolution, entries = []) {
  if (isDuplicateCheckProblem(group)) return resolution !== "solved" && Number(group.count || 0) >= 3;
  if (resolution === "solved") return false;
  if (modelProblemHasActiveBoundedRetry(group, entries)) return false;
  if (resolution === "unresolved") return true;
  if (resolution === "agent_recovered" && group.category === "model" && modelProblemIsRecoveredTransportOnly(group)) return false;
  if (resolution === "agent_recovered" && group.category === "compile") {
    return Number(group.strategies?.size || 0) >= 3;
  }
  if (["compile", "mt5", "model", "repair"].includes(group.category) && group.count >= 3) return true;
  if (resolution === "agent_recovered") return false;
  if (["budget", "resource"].includes(group.category)) return true;
  return false;
}

function modelProblemHasActiveBoundedRetry(group, entries) {
  if (group?.category !== "model") return false;
  const purpose = (Array.isArray(group?.events) ? group.events : [])
    .map((entry) => modelProblemPurpose(entry))
    .find(Boolean);
  if (purpose !== "duplicate_alpha_binary_adjudication") return false;
  const lastFailureMs = Date.parse(group.last_at || "");
  if (!Number.isFinite(lastFailureMs)) return false;
  const retry = (Array.isArray(entries) ? entries : []).find((entry) => {
    const entryMs = Date.parse(logTime(entry));
    return entryMs > lastFailureMs
      && entryMs - lastFailureMs <= 5000
      && activityEvent(entry).toLowerCase() === "candidate.duplicate_adjudication_retry";
  });
  if (!retry) return false;
  const retryMs = Date.parse(logTime(retry));
  return !(Array.isArray(entries) ? entries : []).some((entry) => (
    Date.parse(logTime(entry)) > retryMs
    && [
      "candidate.duplicate_checked",
      "candidate.duplicate_check_failed",
      "model.call_failed",
      "cycle.failed",
      "work_item.failed"
    ].includes(activityEvent(entry).toLowerCase())
  ));
}

function modelProblemIsRecoveredTransportOnly(group) {
  const events = Array.isArray(group?.events) ? group.events : [];
  const text = [
    group?.latest_detail,
    group?.title,
    ...events.map((entry) => [
      entry?.message,
      entry?.failure_stage,
      entry?.response_signature?.transport_error,
      entry?.payload?.failure_stage,
      entry?.payload?.response_signature?.transport_error
    ].filter(Boolean).join(" "))
  ].filter(Boolean).join(" ").toLowerCase();
  if (!/(terminated|transport|network|fetch failed|socket hang up|econnreset|etimedout|timeout|abort|ended before a model response was received|connection_terminated|timeout_or_abort)/i.test(text)) {
    return false;
  }
  return !/(truncated before valid json|bad control character|unexpected (?:token|end).*json|json.*(?:parse|position)|schema|missing candidate|missing .*field|not parseable json)/i.test(text);
}

function humanInterventionSummary({ problems, control, heartbeat, resources, database, windowHours = 24 }) {
  const reasons = [];
  if (control.mode !== "off" && resources?.process_summary?.running?.tiro_autonomous_loop === false && !autonomousHeartbeatLooksHealthy(heartbeat)) {
    reasons.push({
      severity: "required",
      reason: "Autonomous loop is not running while control mode is on.",
      action: "Restart or turn the agent off and on from the control panel."
    });
  }
  if (database.configured && !database.ok) {
    reasons.push({
      severity: "recommended",
      reason: `Database summary enrichment failed: ${database.error || "unknown database error"}`,
      action: "Check PostgreSQL connectivity if the dashboard is missing workflow/run details."
    });
  }
  if (heartbeat?.status === "failed") {
    reasons.push({
      severity: "recommended",
      reason: `Latest heartbeat is failed: ${sanitizeText(heartbeat.message || "no message")}`,
      action: "Review the latest autonomous loop log entry."
    });
  }
  for (const problem of problems.filter((item) => item.needs_human_intervention).slice(0, 5)) {
    reasons.push({
      severity: ["budget", "resource"].includes(problem.category) || problem.resolution_status === "unresolved" ? "recommended" : "watch",
      reason: `${problem.title}: ${problem.latest_detail || `${problem.count} occurrence(s)`}`,
      action: interventionActionForProblem(problem)
    });
  }
  const required = reasons.some((item) => item.severity === "required");
  const recommended = required || reasons.some((item) => ["recommended", "watch"].includes(item.severity));
  const level = required ? "required" : recommended ? "recommended" : "none";
  const windowLabel = Number(windowHours) === 1 ? "the last hour" : `the last ${Number(windowHours) || 24} hours`;
  return {
    level,
    required,
    recommended,
    summary: level === "none"
      ? `No human intervention looks necessary from ${windowLabel}.`
      : "Human review is recommended for the listed items.",
    reasons
  };
}

function interventionActionForProblem(problem) {
  if (problem.category === "model" && problem.title === "Duplicate-alpha adjudication response invalid") {
    return recommendedFixForBriefCategory("model", problem.latest_detail);
  }
  if (isDuplicateCheckProblem(problem) && /adjudication evidence exceeded \d+ characters/i.test(problem.latest_detail || "")) {
    return "Check the duplicate-adjudication input allowance against the full bounded case set; run npm run smoke:duplicate-adjudication-budget. Preserve every required comparison.";
  }
  if (problem.key === "research_source_pipeline_degraded") return recommendedFixForBriefCategory("validation", problem.latest_detail);
  if (problem.category === "model") return recommendedFixForBriefCategory("model", problem.latest_detail);
  const actions = {
    budget: "Review or raise provider budget caps if this was expected work.",
    resource: "Check RAM/disk/MT5 process state before restarting heavy work.",
    compile: "Inspect the latest generated source and MetaEditor output if this repeats.",
    mt5: "Check MT5 scheduled interactive task and report output paths.",
    model: "Review the prompt/model response quality if malformed candidates repeat.",
    memory: "Check PostgreSQL, Workers AI, and Vectorize health; verify with npm run smoke:memory.",
    validation: "Review the rulebook or generated source if validation failures repeat.",
    optimization: "Inspect the condition and parameter search plan."
  };
  return actions[problem.category] || "Review the latest autonomous loop log entries.";
}

function operatorFixBriefForSummary({ intervention, problems, periodStart, periodEnd, summary }) {
  const items = operatorFixBriefItems(intervention, problems);
  if (!items.length) return null;
  return {
    summary: "Copy this brief into Codex on the backend server.",
    copy_markdown: operatorFixBriefMarkdown({
      intervention,
      items,
      periodStart,
      periodEnd,
      summary
    }),
    items
  };
}

function operatorFixBriefItems(intervention, problems) {
  const byKey = new Map();
  for (const problem of problems.filter((item) => item.needs_human_intervention)) {
    addOperatorFixBriefItem(byKey, operatorFixBriefItemFromProblem(problem));
  }
  for (const reason of intervention.reasons || []) {
    const item = operatorFixBriefItemFromReason(reason);
    const existingKey = findOperatorFixBriefMatch(byKey, item);
    if (existingKey) addOperatorFixBriefItem(byKey, item, existingKey);
    else addOperatorFixBriefItem(byKey, item);
  }
  return [...byKey.values()]
    .sort((a, b) => {
      const severityDelta = severityRank(a.severity) - severityRank(b.severity);
      if (severityDelta) return severityDelta;
      if (a.resolution_status !== b.resolution_status) {
        if (a.resolution_status === "unresolved") return -1;
        if (b.resolution_status === "unresolved") return 1;
      }
      if (a.count !== b.count) return b.count - a.count;
      return String(b.last_at || "").localeCompare(String(a.last_at || ""));
    });
}

function operatorFixBriefItemFromProblem(problem) {
  return {
    severity: severityForProblem(problem),
    title: sanitizeBriefLine(problem.title),
    detail: sanitizeBriefLine(problem.latest_detail || `${problem.count} occurrence(s)`),
    recommended_fix: recommendedFixForBriefCategory(problem.category, problem.latest_detail),
    category: problem.category || "agent",
    resolution_status: problem.resolution_status || "unresolved",
    count: Number(problem.count || 1),
    affected_strategy_count: Number(problem.affected_strategy_count || 0),
    affected_strategy_ids: Array.isArray(problem.affected_strategy_ids) ? problem.affected_strategy_ids.slice(0, 10) : [],
    last_at: normalizeIsoUtc(problem.last_at, null),
    source: "problem"
  };
}

function operatorFixBriefItemFromReason(reason) {
  const category = operatorFixBriefCategoryFromReason(reason);
  return {
    severity: normalizeBriefSeverity(reason.severity),
    title: sanitizeBriefLine(operatorFixBriefTitleFromReason(reason.reason, category)),
    detail: sanitizeBriefLine(reason.reason || "Human review is recommended."),
    recommended_fix: sanitizeBriefLine(reason.action || recommendedFixForBriefCategory(category, reason.reason)),
    category,
    resolution_status: "unresolved",
    count: 1,
    affected_strategy_count: 0,
    affected_strategy_ids: [],
    last_at: null,
    source: "human_intervention"
  };
}

function findOperatorFixBriefMatch(byKey, item) {
  const normalizedTitle = normalizeBriefKey(item.title);
  const normalizedDetail = normalizeBriefKey(item.detail);
  for (const [key, existing] of byKey.entries()) {
    if (existing.category !== item.category) continue;
    if (normalizeBriefKey(existing.title) === normalizedTitle) return key;
    const existingDetail = normalizeBriefKey(existing.detail);
    if (normalizedDetail && existingDetail && (existingDetail.includes(normalizedDetail) || normalizedDetail.includes(existingDetail))) {
      return key;
    }
  }
  return null;
}

function addOperatorFixBriefItem(byKey, item, forcedKey = null) {
  const key = forcedKey || [
    item.category,
    normalizeBriefKey(item.title),
    normalizeBriefKey(item.detail).slice(0, 120)
  ].join(":");
  const existing = byKey.get(key);
  if (!existing) {
    byKey.set(key, item);
    return;
  }
  if (severityRank(item.severity) < severityRank(existing.severity)) existing.severity = item.severity;
  if (item.source === "problem") existing.source = "problem";
  existing.count = Math.max(Number(existing.count || 0), Number(item.count || 0));
  existing.affected_strategy_count = Math.max(Number(existing.affected_strategy_count || 0), Number(item.affected_strategy_count || 0));
  existing.affected_strategy_ids = uniqueStrings([
    ...(existing.affected_strategy_ids || []),
    ...(item.affected_strategy_ids || [])
  ]).slice(0, 10);
  if (!existing.last_at || (item.last_at && item.last_at > existing.last_at)) existing.last_at = item.last_at;
  if (!existing.recommended_fix && item.recommended_fix) existing.recommended_fix = item.recommended_fix;
}

function severityForProblem(problem) {
  if (problem.resolution_status === "unresolved") return "recommended";
  if (["budget", "resource"].includes(problem.category)) return "recommended";
  return "watch";
}

function normalizeBriefSeverity(value) {
  return ["required", "recommended", "watch"].includes(value) ? value : "recommended";
}

function severityRank(value) {
  return { required: 0, recommended: 1, watch: 2 }[normalizeBriefSeverity(value)] ?? 1;
}

function operatorFixBriefCategoryFromReason(reason) {
  const reasonValue = String(reason.reason || "").toLowerCase();
  if (reasonValue.startsWith("duplicate-alpha adjudication response invalid:")) return "model";
  if (reasonValue.startsWith("duplicate-alpha check unavailable:")) return "memory";
  if (reasonValue.startsWith("source pipeline is losing research throughput:")) return "validation";
  if (reasonValue.includes("postflight failed")) return "repair";
  if (reasonValue.includes("candidate repair failed")) return "repair";
  if (reasonValue.includes("model call failed") || reasonValue.includes("model output problem")) return "model";
  const value = `${reason.reason || ""} ${reason.action || ""}`.toLowerCase();
  if (value.includes("autonomous loop") || value.includes("control panel")) return "service";
  if (value.includes("database") || value.includes("postgres")) return "database";
  if (value.includes("heartbeat")) return "health";
  return problemCategoryFromText(value);
}

function operatorFixBriefTitleFromReason(reason, category) {
  const value = sanitizeBriefLine(reason || "");
  const beforeColon = value.split(":")[0]?.trim();
  if (beforeColon && beforeColon.length <= 90) return beforeColon;
  const titles = {
    service: "Autonomous loop service needs attention",
    database: "Database summary enrichment needs attention",
    health: "Autonomous loop heartbeat needs attention"
  };
  return titles[category] || "Backend operator issue needs attention";
}

function recommendedFixForBriefCategory(category, detail = "") {
  const value = String(detail || "").toLowerCase();
  if (/duplicate-alpha (?:pass reason|adjudication response invalid)/i.test(value)) {
    return "Inspect duplicate-alpha response validation and case-specific retry feedback in services/autonomous_loop/runner.mjs; require a concrete economic core difference, preserve the bounded retry and fail-closed gate, and verify with npm run smoke:duplicate-alpha and npm run smoke:duplicate-adjudication-budget.";
  }
  if (category === "memory" && /adjudication evidence exceeded \d+ characters/i.test(value)) {
    return "Check the duplicate-adjudication input allowance against the complete bounded evidence; run npm run smoke:duplicate-adjudication-budget without dropping required comparison cases.";
  }
  if (category === "validation" && value.includes("settled source candidates")) {
    return "Inspect the complete semantic-review JSON response contract, response validation, failed correctness checks, and actionable repair diagnostics; verify generated sources reach actual broad decisions before declaring throughput recovered.";
  }
  const fixes = {
    budget: "Inspect provider budget settings in the OpenClaw/Tiro budget config, confirm intended caps versus tracking-only providers, then retry the work-summary with refresh=true.",
    resource: "Inspect stale terminal64.exe/metaeditor64.exe processes, resource guard thresholds in services/autonomous_loop/runner.mjs, and system.resource_status output before restarting heavy MT5 work.",
    compile: "Inspect MetaEditor diagnostics and source context in services/autonomous_loop/model_prompt_budget.mjs, the repair flow in services/autonomous_loop/runner.mjs, and compilation in openclaw/plugins/tiro-tools/server.mjs; verify with npm run smoke:mt5:compile.",
    mt5: "Inspect the MT5 scheduled interactive task, report output paths, and report parser flow in openclaw/plugins/tiro-tools/server.mjs; verify a fresh report XML is produced and parsed.",
    model: "Inspect the failing model purpose, response parsing, and schema validation; capture the malformed response signature without copying raw provider secrets.",
    validation: "Inspect the MQL5 rule validator and candidate repair path, then re-run validation on the latest generated source.",
    optimization: "Inspect the condition optimization handoff in services/autonomous_loop/runner.mjs and verify the optimization worker records completion or timeout recovery evidence.",
    repair: "Inspect the candidate repair chain and the diagnostics passed back into the model before retrying the failed candidate.",
    operator: "Inspect the operator inbox action handler and the latest inbox artifact for the failed action.",
    memory: "Check PostgreSQL connectivity and Cloudflare Workers AI/Vectorize health, then run npm run smoke:memory before manually resubmitting any skipped idea.",
    service: "Restart the TiroAutonomousLoop scheduled task or send POST /api/control with action=turn_on, then confirm /api/status reports a running loop and a fresh heartbeat.",
    database: "Check POSTGRES_DSN and PostgreSQL connectivity with npm run db:diagnose; confirm workflow_event/run enrichment returns in the next work-summary.",
    health: "Inspect local_work/control/autonomous_loop_heartbeat.json and the latest local_work/logs/autonomous_loop/*.jsonl entry, then restart the loop if the heartbeat remains failed.",
    agent: "Inspect services/autonomous_loop/runner.mjs and the latest autonomous loop log entry, then continue the loop and verify the next summary clears this issue."
  };
  if (category === "resource" && value.includes("mt5")) {
    return "Inspect stale MT5 Terminal/MetaEditor processes and the resource guard process-count logic before restarting heavy work.";
  }
  if (category === "model" && (value.includes("mql5_semantic_flash_preflight") || value.includes("semantic flash preflight") || value.includes("tiro_autonomous_mql5_semantic_flash_preflight_max_tokens"))) {
    return "Inspect the MQL5 semantic Flash preflight prompt/payload in services/autonomous_loop/runner.mjs, confirm TIRO_AUTONOMOUS_MQL5_SEMANTIC_FLASH_PREFLIGHT_MAX_TOKENS, and verify the redacted response signature is logged without raw provider output.";
  }
  if (category === "model" && (value.includes("mql5_semantic_review") || value.includes("semantic review") || value.includes("tiro_autonomous_mql5_semantic_review_max_tokens"))) {
    return "Inspect the mandatory MQL5 semantic review prompt/payload in services/autonomous_loop/runner.mjs, confirm TIRO_AUTONOMOUS_MQL5_SEMANTIC_REVIEW_MAX_TOKENS, and verify the redacted response signature is logged without raw provider output.";
  }
  if (category === "model" && (value.includes("duplicate_alpha_binary_adjudication") || value.includes("duplicate alpha binary adjudication"))) {
    return "Inspect the duplicate-alpha adjudication payload in services/autonomous_loop/runner.mjs, confirm TIRO_AUTONOMOUS_DUPLICATE_ADJUDICATION_MAX_TOKENS and TIRO_AUTONOMOUS_DUPLICATE_ADJUDICATION_TIMEOUT_SECONDS, and verify only redacted response signatures are logged.";
  }
  if (category === "model" && /candidate_(?:idea_|source_)?generation/.test(value)) {
    return "Inspect the DeepSeek candidate-generation transport path in services/autonomous_loop/runner.mjs, confirm TIRO_AUTONOMOUS_MODEL_TIMEOUT_SECONDS and TIRO_AUTONOMOUS_MODEL_MAX_TOKENS, and verify request/response signatures are logged without raw prompt or provider output.";
  }
  if (category === "repair" && value.includes("monthly_return_series_not_recorded")) {
    return "Inspect the broad-characterization monthly-series persistence result in services/autonomous_loop/runner.mjs; preserved_existing=true is valid evidence and should not fail postflight.";
  }
  if (category === "repair" && value.includes("postflight failed")) {
    return "Inspect the failing postflight contract and require a later matching workflow success before marking the issue recovered.";
  }
  return fixes[category] || fixes.agent;
}

function operatorFixBriefMarkdown({ intervention, items, periodStart, periodEnd, summary }) {
  const issueLines = items.map((item, index) => {
    const lines = [
      `${index + 1}. [${capitalizeBrief(item.severity)}] ${item.title}`,
      `- Recommended fix: ${item.recommended_fix}`,
      `- Detail: ${item.detail}`,
      `- Category: ${item.category}`,
      `- Resolution status: ${item.resolution_status}`,
      `- Count: ${item.count}`
    ];
    if (item.affected_strategy_count) {
      lines.push(`- Affected strategies: ${item.affected_strategy_ids.join(", ")}`);
    }
    if (item.last_at) lines.push(`- Last seen: ${formatBriefTimestamp(item.last_at)}`);
    return lines.join("\n");
  }).join("\n\n");
  return [
    "Please inspect and fix these Tiro backend/operator issues from the latest agent work summary.",
    "",
    `Operator state: ${intervention.level === "required" ? "Review required" : "Review recommended"}`,
    `Report window: ${formatBriefTimestamp(periodStart)} to ${formatBriefTimestamp(periodEnd)}`,
    "",
    "Summary:",
    sanitizeBriefLine(summary.text || summary.headline || "Human review is recommended for the listed backend/operator items."),
    "",
    "Issues to fix or review:",
    "",
    issueLines,
    "",
    "Verification:",
    "- Restart or continue the autonomous loop after the fix.",
    "- Call GET /api/agent/work-summary?window_hours=24&cadence_hours=12&refresh=true and confirm operator_fix_brief is absent or lower urgency.",
    "- Check GET /api/status and the latest local_work/logs/autonomous_loop/*.jsonl entry for a fresh healthy cycle."
  ].join("\n");
}

function sanitizeBriefLine(value) {
  return sanitizeLogText(value).replace(/\s+/g, " ").trim().slice(0, 2400);
}

function normalizeBriefKey(value) {
  return sanitizeBriefLine(value).toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
}

function capitalizeBrief(value) {
  const text = normalizeBriefSeverity(value);
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function formatBriefTimestamp(value) {
  const date = value instanceof Date ? value : new Date(value);
  return Number.isFinite(date.getTime()) ? date.toISOString().replace(".000Z", "Z") : "unknown";
}

function agentWorkOperationalHealth(progress, problems) {
  const started = Number(progress.cycles_started || 0);
  const completed = Number(progress.cycles_completed || 0);
  const resourceGuardBlocked = Number(progress.cycles_skipped_resource_guard || 0);
  const observedAttempts = started + resourceGuardBlocked;
  const resourceGuardBlockedPct = observedAttempts > 0
    ? Number((resourceGuardBlocked / observedAttempts * 100).toFixed(1))
    : 0;
  const productiveCompletionPct = observedAttempts > 0
    ? Number((completed / observedAttempts * 100).toFixed(1))
    : 0;
  const resourceProblem = problems.find((problem) => problem.category === "resource" && problem.title === "Resource guard skipped work") || null;
  const resourceRecovered = resourceProblem?.solved === true
    || resourceProblem?.resolution_status === "agent_recovered";
  const materiallyDegraded = resourceGuardBlocked >= 3 && resourceGuardBlockedPct >= 25;
  const throughputStatus = materiallyDegraded
    ? resourceRecovered ? "recovered_degradation" : "degraded"
    : resourceGuardBlocked > 0
    ? "constrained"
    : "normal";
  return {
    throughput_status: throughputStatus,
    observed_cycle_attempts: observedAttempts,
    resource_guard_blocked_attempts: resourceGuardBlocked,
    resource_guard_blocked_pct: resourceGuardBlockedPct,
    productive_completion_pct: productiveCompletionPct,
    resource_guard_resolution_status: resourceProblem?.resolution_status || null,
    resource_guard_recovered: resourceRecovered
  };
}

function agentWorkNarrative(progress, problems, intervention, operationalHealth = {}) {
  const workCount = progress.cycles_started || progress.candidate_ideas_generated || progress.candidates_generated || progress.db_runs_completed || 0;
  if (!workCount) {
    return {
      headline: "No autonomous strategy-development work was recorded in this window.",
      text: `${intervention.summary} The endpoint checked logs and database workflow data, but did not find a completed strategy-development cycle in the selected period.`
    };
  }
  const outcomeParts = [];
  if (progress.broad_approved) outcomeParts.push(`${progress.broad_approved} broad condition(s) approved`);
  if (progress.broad_rejected) outcomeParts.push(`${progress.broad_rejected} broad condition(s) rejected`);
  if (progress.duplicate_alpha_skipped) outcomeParts.push(`${progress.duplicate_alpha_skipped} duplicate alpha idea(s) skipped before source generation`);
  if (progress.db_runs_completed && !progress.cycles_completed) outcomeParts.push(`${progress.db_runs_completed} DB run(s) completed`);
  const researchParts = [];
  if (progress.unifuncs_provider_attempts) {
    const unifuncsModes = [
      progress.unifuncs_deep_search_attempts ? `${progress.unifuncs_deep_search_attempts} deep_search attempt(s)` : "",
      progress.unifuncs_deep_research_attempts ? `${progress.unifuncs_deep_research_attempts} deep_research attempt(s)` : "",
    ].filter(Boolean);
    researchParts.push(`${progress.unifuncs_provider_attempts} UniFuncs paid provider attempt(s): ${progress.unifuncs_provider_successes} succeeded, ${progress.unifuncs_provider_failures} failed${unifuncsModes.length ? ` (${unifuncsModes.join(", ")})` : ""}`);
    if (progress.legacy_unifuncs_web_search_calls) {
      researchParts.push(`${progress.legacy_unifuncs_web_search_calls} legacy shallow UniFuncs call(s) in the historical window`);
    }
  }
  if (progress.external_research_local_only) researchParts.push(`${progress.external_research_local_only} local/cache-only research opportunity(s)`);
  if (progress.knowledge_refresh_provider_calls) researchParts.push(`${progress.knowledge_refresh_provider_calls} knowledge refresh provider call(s)`);
  const leadingProblemTitles = uniqueStrings(problems.map((item) => item.title.toLowerCase())).slice(0, 3);
  const problemText = problems.length
    ? `I hit ${problems.length} notable problem type(s), led by ${leadingProblemTitles.join(", ")}.`
    : "No notable errors surfaced.";
  const blockedAttempts = Number(operationalHealth.resource_guard_blocked_attempts || 0);
  const operationalImpact = blockedAttempts > 0
    ? `Operational impact: the resource guard blocked ${blockedAttempts} cycle attempt(s) (${formatMetric(operationalHealth.resource_guard_blocked_pct)}% of observed attempts)${operationalHealth.resource_guard_recovered ? "; the blocker is now marked recovered, but the lost throughput remains part of this update window" : "; the blocker is not yet confirmed recovered"}.`
    : "";
  const duplicateCheckImpact = progress.duplicate_alpha_check_failures
    ? `De-duplication availability: ${progress.duplicate_alpha_check_failures} idea(s) were discarded before source generation after bounded duplicate checks; no retry work was queued.`
    : "";
  const modelReliability = progress.model_call_attempts > 0
    ? `Model reliability: ${progress.model_call_failures} failed call(s) out of ${progress.model_call_attempts} attempt(s) (${progress.model_call_failure_rate_pct}%); ${progress.model_retry_recoveries} retry recovery event(s); ${progress.terminal_model_failures} model-backed generation stage(s) ended terminally.`
    : "";
  const researchImpact = [
    operationalHealth.storage_failed_attempts ? `Result storage: ${operationalHealth.storage_failed_attempts} failed attempt(s), ${operationalHealth.storage_unresolved_attempts} still unresolved.` : "",
    operationalHealth.refinement_failed_attempts ? `Refinement: ${operationalHealth.refinement_failed_attempts} of ${operationalHealth.refinement_settled_attempts} settled work item(s) failed (${operationalHealth.refinement_failure_pct}%), costing ${operationalHealth.refinement_lost_minutes} recorded minute(s); status=${operationalHealth.refinement_pipeline_status}.` : ""
  ].filter(Boolean).join(" ");
  const researchHeadline = operationalHealth.research_operational_status === "degraded" ? "; research throughput is degraded by storage or refinement failures" : "";
  const headline = `Worked ${progress.cycles_started} autonomous work item(s), designed ${progress.candidate_ideas_generated} idea(s), generated ${progress.candidates_generated} source candidate(s), completed ${progress.cycles_completed} work item(s)${blockedAttempts > 0 ? `; resource guard blocked ${blockedAttempts} cycle attempt(s)` : ""}${researchHeadline}.`;
  const text = [
    `I worked on ${progress.cycles_started} autonomous work item(s), designed ${progress.candidate_ideas_generated} strategy idea(s), generated ${progress.candidates_generated} source candidate(s), compiled ${progress.compile_successes} source file(s), and ran ${progress.mt5_runs} MT5 backtest(s).`,
    modelReliability,
    outcomeParts.length ? `Outcomes: ${outcomeParts.join("; ")}.` : "",
    operationalHealth.settled_source_candidates ? `Source pipeline: ${operationalHealth.candidates_with_broad_decisions} of ${operationalHealth.settled_source_candidates} settled source candidates reached a broad decision (${operationalHealth.candidate_decision_pct}%); status=${operationalHealth.source_pipeline_status}.` : "",
    researchParts.length ? `Research usage: ${researchParts.join("; ")}.` : "",
    operationalImpact,
    researchImpact,
    duplicateCheckImpact,
    problemText,
    intervention.summary
  ].filter(Boolean).join(" ");
  return { headline, text };
}

function countBy(values) {
  const counts = {};
  for (const value of values) {
    const key = String(value || "");
    if (!key) continue;
    counts[key] = (counts[key] || 0) + 1;
  }
  return counts;
}

function uniqueStrings(values) {
  return [...new Set(values.map((value) => String(value || "").trim()).filter(Boolean))];
}

function compactObject(value) {
  return Object.fromEntries(
    Object.entries(value || {}).filter(([, child]) => child !== null && child !== undefined)
  );
}

function logSources(kind, date) {
  const sources = [{ name: kind, path: join(logKinds.get(kind), `${date}.jsonl`) }];
  if (kind === "agent_steps") {
    sources.push({ name: "autonomous_loop", path: join(autonomousLoopLogDir, `${date}.jsonl`) });
  }
  return sources;
}

async function dbClient() {
  if (!process.env.POSTGRES_DSN) throw new Error("POSTGRES_DSN is not configured.");
  const client = new pg.Client(postgresClientConfig());
  await client.connect();
  await client.query("set statement_timeout = 5000");
  return client;
}

function sslConfig() {
  const dsn = process.env.POSTGRES_DSN || "";
  if (/sslmode=(require|verify-ca|verify-full)/i.test(dsn) || /ssl=true/i.test(dsn)) {
    return { rejectUnauthorized: false };
  }
  return undefined;
}

function postgresClientConfig() {
  const dsn = process.env.POSTGRES_DSN || "";
  const normalized = normalizePostgresDsn(dsn);
  if (typeof normalized === "string") {
    return {
      connectionString: normalized,
      ssl: sslConfig(),
      connectionTimeoutMillis: 10000
    };
  }

  return {
    ...normalized,
    ssl: normalized.ssl || sslConfig(),
    connectionTimeoutMillis: 10000
  };
}

function normalizePostgresDsn(dsn) {
  const trimmed = dsn.trim();
  if (/^postgres(?:ql)?:\/\//i.test(trimmed)) return trimmed;

  const keyValueBody = trimmed
    .replace(/^pgsql:\/\//i, "")
    .replace(/^pgsql:/i, "")
    .replace(/^postgres(?:ql)?:/i, "");

  if (!/(^|;)host\s*=/.test(keyValueBody)) return trimmed;

  const values = Object.fromEntries(
    keyValueBody
      .split(";")
      .map((part) => part.trim())
      .filter(Boolean)
      .map((part) => {
        const index = part.indexOf("=");
        if (index < 0) return null;
        return [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
      })
      .filter(Boolean)
  );

  return {
    host: values.host,
    port: values.port ? Number(values.port) : undefined,
    database: values.dbname || values.database,
    user: values.user || values.username,
    password: values.password,
    ssl: /^(require|verify-ca|verify-full|true)$/i.test(values.sslmode || values.ssl || "")
      ? { rejectUnauthorized: false }
      : undefined
  };
}

async function dbStatus() {
  if (!process.env.POSTGRES_DSN) return { configured: false, ok: false };
  const client = await dbClient();
  try {
    const result = await client.query("select now() as now");
    return { configured: true, ok: true, now: result.rows[0]?.now || null };
  } finally {
    await client.end();
  }
}

async function dbTables() {
  const client = await dbClient();
  try {
    const result = await client.query(`
      select table_name
      from information_schema.tables
      where table_schema = 'public' and table_type = 'BASE TABLE'
      order by table_name
    `);
    return result.rows.map((row) => row.table_name);
  } finally {
    await client.end();
  }
}

function quoteIdentifier(name) {
  if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) throw validationError("Invalid table name.");
  return `"${name.replace(/"/g, "\"\"")}"`;
}

async function dbTableRows(table, query) {
  const limit = Math.max(1, Math.min(200, Number(query.get("limit") || 50)));
  const offset = Math.max(0, Math.min(100000, Number(query.get("offset") || 0)));
  const tables = await dbTables();
  if (!tables.includes(table)) throw validationError("Table is not available.");
  const client = await dbClient();
  try {
    const result = await client.query(`select * from public.${quoteIdentifier(table)} limit $1 offset $2`, [limit, offset]);
    return { table, limit, offset, row_count: result.rows.length, rows: result.rows };
  } finally {
    await client.end();
  }
}

async function dbReadOnlyQuery(body) {
  const sql = String(body.sql || "").trim();
  if (!/^(select|with)\b/i.test(sql)) throw validationError("Only SELECT/WITH read-only queries are allowed.");
  if (/;\s*\S/.test(sql) || sql.length > 5000) throw validationError("Query must be a single read-only statement under 5000 characters.");
  const cleanedSql = sql.replace(/;\s*$/, "");
  const client = await dbClient();
  try {
    await client.query("begin transaction read only");
    const result = await client.query(`select * from (${cleanedSql}) as tiro_readonly_query limit 500`);
    await client.query("commit");
    return { row_count: result.rows.length, rows: result.rows, truncated: result.rows.length === 500 };
  } catch (error) {
    try {
      await client.query("rollback");
    } catch {
      // ignore rollback failure
    }
    throw error;
  } finally {
    await client.end();
  }
}

function numberOrNull(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function metricValue(metrics, keys) {
  for (const key of keys) {
    if (metrics?.[key] === undefined || metrics?.[key] === null || metrics?.[key] === "") continue;
    const parsed = Number(String(metrics[key]).replace(/[%\s]/g, ""));
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

function latestRunSummary(row) {
  if (!row) return null;
  const metrics = row.metrics_json || {};
  const profitFactor = numberOrNull(row.profit_factor) ?? metricValue(metrics, ["profit_factor"]);
  const tradeCount = numberOrNull(row.trade_count) ?? metricValue(metrics, ["total_trades", "trade_count", "deal_count"]);
  const robustFactor = numberOrNull(row.robust_factor) ?? metricValue(metrics, ["robust_factor"]);
  const summaryParts = [
    row.symbol && row.timeframe ? `${row.symbol} ${row.timeframe}` : null,
    profitFactor !== null ? `PF ${profitFactor}` : null,
    tradeCount !== null ? `${tradeCount} trades` : null
  ].filter(Boolean);
  return {
    id: row.run_id,
    run_id: row.run_id,
    time: normalizeIsoUtc(row.completed_at || row.created_at, null),
    status: row.status || "unknown",
    created_at: normalizeIsoUtc(row.created_at, null),
    completed_at: normalizeIsoUtc(row.completed_at, null),
    strategy_id: row.strategy_id,
    strategy_name: row.strategy_name || null,
    variant_id: row.variant_id,
    run_type: row.run_type,
    symbol: row.symbol,
    timeframe: row.timeframe,
    summary: summaryParts.length ? summaryParts.join(", ") : `${row.run_type || "Backtest"} ${row.status || "recorded"}`
  };
}

function keyMetricsFromRow(row) {
  if (!row) return [];
  const metrics = row.metrics_json || {};
  const values = [
    ["profit_factor", numberOrNull(row.profit_factor) ?? metricValue(metrics, ["profit_factor"])],
    ["trade_count", numberOrNull(row.trade_count) ?? metricValue(metrics, ["total_trades", "trade_count", "deal_count"])],
    ["robust_factor", numberOrNull(row.robust_factor) ?? metricValue(metrics, ["robust_factor"])],
    ["max_drawdown_percent", metricValue(metrics, ["equity_drawdown_relative", "balance_drawdown_relative", "relative_drawdown_pct", "max_relative_drawdown_pct"])]
  ];
  return values
    .filter(([, value]) => value !== null && value !== undefined)
    .map(([name, value]) => ({ name, value }));
}

function rowsToCountObject(rows, keyColumn = "status") {
  return Object.fromEntries(
    (rows || []).map((row) => [
      String(row[keyColumn] || "unknown"),
      Number(row.count || 0)
    ])
  );
}

function sumCounts(counts) {
  return Object.values(counts || {}).reduce((sum, value) => sum + Number(value || 0), 0);
}

const performanceGalleryDefaultFromDate = "2020-01-01";
const performanceGalleryExcludedStatuses = new Set(["candidate", "rejected"]);
const performanceGalleryStatuses = lifecycleStatuses.filter((status) => !performanceGalleryExcludedStatuses.has(status));
const portfolioCorrelationExcludedFamily = "portfolio_ea";

function isPortfolioEaStrategy(row) {
  return String(row.strategy_family || "").toLowerCase() === "portfolio_ea"
    || String(row.strategy_id || "").startsWith("PORTFOLIO-");
}

function parseBooleanQuery(query, name, defaultValue = false) {
  const value = query.get(name);
  if (value === null || value === undefined || value === "") return defaultValue;
  return /^(1|true|yes|on)$/i.test(value);
}

function parseDateQueryValue(value, fallback, fieldName) {
  const text = String(value || fallback || "").trim().replaceAll(".", "-");
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) throw validationError(`${fieldName} must be YYYY-MM-DD.`);
  return text;
}

function parsePerformanceStatuses(query, options = {}) {
  const allowExcluded = options.allowExcluded === true;
  const defaultStatuses = Array.isArray(options.defaultStatuses) && options.defaultStatuses.length
    ? options.defaultStatuses
    : performanceGalleryStatuses;
  const raw = [
    ...query.getAll("status"),
    ...query.getAll("statuses").flatMap((value) => String(value).split(","))
  ]
    .map((value) => String(value || "").trim())
    .filter(Boolean);
  if (!raw.length) return defaultStatuses;
  const invalid = raw.filter((status) => !lifecycleStatuses.includes(status));
  if (invalid.length) throw validationError(`Unknown strategy status for performance gallery: ${invalid.join(", ")}`);
  const blocked = raw.filter((status) => performanceGalleryExcludedStatuses.has(status));
  if (blocked.length && !allowExcluded) throw validationError("Performance gallery excludes candidate and rejected strategies.");
  return [...new Set(raw)];
}

function queryInt(query, name, defaultValue, minValue, maxValue) {
  const value = Number(query.get(name) || defaultValue);
  if (!Number.isFinite(value)) return defaultValue;
  return Math.max(minValue, Math.min(maxValue, Math.trunc(value)));
}

function normalizeReportDateText(value) {
  if (!value) return null;
  if (value instanceof Date) {
    return Number.isNaN(value.getTime()) ? null : value.toISOString();
  }
  const text = String(value).trim();
  const normalized = text
    .replace(/^(\d{4})\.(\d{2})\.(\d{2})/, "$1-$2-$3")
    .replace(/^(\d{4}-\d{2}-\d{2})\s+/, "$1T");
  if (/^\d{4}-\d{2}-\d{2}/.test(normalized)) return normalized;
  const parsed = new Date(text);
  return Number.isNaN(parsed.getTime()) ? null : parsed.toISOString();
}

function datePart(value) {
  if (value instanceof Date) {
    if (Number.isNaN(value.getTime())) return null;
    const pad = (part) => String(part).padStart(2, "0");
    return `${value.getFullYear()}-${pad(value.getMonth() + 1)}-${pad(value.getDate())}`;
  }
  const normalized = normalizeReportDateText(value);
  return normalized ? normalized.slice(0, 10) : null;
}

function valueWithinDateWindow(value, fromDate, toDate) {
  const pointDate = datePart(value);
  if (!pointDate) return true;
  return pointDate >= fromDate && pointDate <= toDate;
}

function safeReadableLocalPath(path) {
  if (!path || typeof path !== "string") return null;
  const resolved = resolve(workspaceRoot, path);
  const allowedRoots = [workspaceRoot, localWorkRoot].map((root) => resolve(root).toLowerCase());
  const lowerResolved = resolved.toLowerCase();
  const allowed = allowedRoots.some((root) => lowerResolved === root || lowerResolved.startsWith(`${root}\\`) || lowerResolved.startsWith(`${root}/`));
  if (!allowed || !existsSync(resolved) || !statSync(resolved).isFile()) return null;
  return resolved;
}

function firstExistingPath(paths) {
  for (const path of paths) {
    const safePath = safeReadableLocalPath(path);
    if (safePath) return safePath;
  }
  return null;
}

function normalizeEquityPoint(point) {
  if (!point || typeof point !== "object") return null;
  const time = normalizeReportDateText(point.time || point.date || point.datetime || point.timestamp || point.t);
  const balance = numberOrNull(point.balance);
  const equity = numberOrNull(point.equity ?? point.value ?? point.balance);
  if (!time || (balance === null && equity === null)) return null;
  return compactObject({
    time,
    balance,
    equity,
    drawdown: numberOrNull(point.drawdown ?? point.dd)
  });
}

function downsamplePoints(points, maxPoints) {
  if (points.length <= maxPoints) return { points, downsampled: false };
  if (maxPoints <= 1) return { points: points.slice(0, 1), downsampled: true };
  const selected = [];
  const used = new Set();
  for (let index = 0; index < maxPoints; index += 1) {
    const sourceIndex = Math.round(index * (points.length - 1) / (maxPoints - 1));
    if (used.has(sourceIndex)) continue;
    used.add(sourceIndex);
    selected.push(points[sourceIndex]);
  }
  return { points: selected, downsampled: true };
}

async function localEquityCurveForRow(row, { fromDate, toDate, maxPoints }) {
  const manifest = row.run_manifest_json && typeof row.run_manifest_json === "object" ? row.run_manifest_json : {};
  const path = firstExistingPath([
    manifest.equity_curve_path,
    row.run_id ? join(localWorkRoot, "parsed_reports", safeId(row.run_id), "equity_curve.json") : null
  ]);
  let source = "local_parser_artifact";
  let raw = null;
  if (path) {
    raw = readJsonFile(path, []);
  } else if (row.equity_curve_uri) {
    try {
      raw = await downloadJsonFromCosUri(row.equity_curve_uri);
      source = "cos_parser_artifact";
    } catch {
      raw = null;
    }
  }
  if (!raw) {
    return {
      available: false,
      source: null,
      source_uri: row.equity_curve_uri || null,
      local_path: path || null,
      point_count: 0,
      returned_point_count: 0,
      downsampled: false,
      coverage_to_date: row.run_to_date ? datePart(row.run_to_date) : null,
      coverage_anchor_added: false,
      points: []
    };
  }
  const normalized = Array.isArray(raw)
    ? raw.map((point) => normalizeEquityPoint(point)).filter(Boolean).filter((point) => valueWithinDateWindow(point.time, fromDate, toDate))
    : [];
  const runToDate = row.run_to_date ? datePart(row.run_to_date) : null;
  const coverageToDate = runToDate && runToDate < toDate ? runToDate : toDate;
  const lastPoint = normalized.at(-1) || null;
  const coverageAnchorAdded = Boolean(
    lastPoint
    && coverageToDate
    && coverageToDate >= fromDate
    && datePart(lastPoint.time) < coverageToDate
  );
  const covered = coverageAnchorAdded
    ? [...normalized, { ...lastPoint, time: `${coverageToDate}T23:59:59`, coverage_anchor: true }]
    : normalized;
  const sampled = downsamplePoints(covered, maxPoints);
  return {
    available: covered.length > 0,
    source,
    source_uri: row.equity_curve_uri || null,
    local_path: path || null,
    point_count: covered.length,
    returned_point_count: sampled.points.length,
    downsampled: sampled.downsampled,
    coverage_to_date: coverageToDate,
    coverage_anchor_added: coverageAnchorAdded,
    points: sampled.points
  };
}

function normalizeMonthlyReturn(row) {
  if (!row || typeof row !== "object") return null;
  const month = datePart(row.month || row.date || row.period || row.time || row.timestamp);
  if (!month) return null;
  return compactObject({
    month: month.slice(0, 7),
    return: numberOrNull(row.return ?? row.monthly_return ?? row.monthly_return_pct ?? row.value),
    net_pnl: numberOrNull(row.net_pnl ?? row.pnl ?? row.profit),
    start_balance: numberOrNull(row.start_balance ?? row.month_start_balance ?? row.balance)
  });
}

function monthlyReturnsForRow(row, { fromDate, toDate, includeMonthlyReturns }) {
  const raw = Array.isArray(row.monthly_returns_json) ? row.monthly_returns_json : [];
  const points = includeMonthlyReturns
    ? raw
        .map((item) => normalizeMonthlyReturn(item))
        .filter(Boolean)
        .filter((item) => `${item.month}-01` >= fromDate && `${item.month}-01` <= toDate)
    : [];
  return {
    available: Boolean(row.series_id),
    series_id: row.series_id || null,
    from_date: row.series_from_date ? datePart(row.series_from_date) : null,
    to_date: row.series_to_date ? datePart(row.series_to_date) : null,
    return_method: row.return_method || null,
    month_count: numberOrNull(row.month_count) || raw.length,
    returned_month_count: points.length,
    locked_after_review_upload: row.locked_after_review_upload ?? null,
    points
  };
}

function metricWindowPayload({ profitFactor, tradeCount, robustFactor, metrics }) {
  return compactObject(operatorMetricWindow({ profitFactor, tradeCount, robustFactor, metrics }));
}

function galleryMetrics(row) {
  const fullMetricsJson = row.full_window_metrics_json && Object.keys(row.full_window_metrics_json).length
    ? row.full_window_metrics_json
    : row.metrics_json || row.forward_metrics_json || row.in_sample_metrics_json || row.broad_metrics_json || {};
  const full = metricWindowPayload({
    profitFactor: row.profit_factor,
    tradeCount: row.trade_count,
    robustFactor: row.robust_factor,
    metrics: fullMetricsJson
  });
  return {
    ...full,
    source: row.metric_source || null,
    ranking: compactObject({
      rank: numberOrNull(row.ranking_rank),
      robust_factor: numberOrNull(row.ranking_robust_factor),
      standalone_quality_score: numberOrNull(row.standalone_quality_score),
      recent_performance_score: numberOrNull(row.recent_performance_score),
      replacement_suitability_score: numberOrNull(row.replacement_suitability_score)
    }),
    windows: {
      full,
      recent_3m: metricWindowPayload({
        profitFactor: row.recent_3m_profit_factor,
        tradeCount: row.recent_3m_trade_count,
        robustFactor: row.recent_3m_robust_factor,
        metrics: row.recent_3m_metrics_json || {}
      }),
      recent_6m: metricWindowPayload({
        profitFactor: row.recent_6m_profit_factor,
        tradeCount: row.recent_6m_trade_count,
        robustFactor: row.recent_6m_robust_factor,
        metrics: row.recent_6m_metrics_json || {}
      }),
      recent_12m: metricWindowPayload({
        profitFactor: row.recent_12m_profit_factor,
        tradeCount: row.recent_12m_trade_count,
        robustFactor: row.recent_12m_robust_factor,
        metrics: row.recent_12m_metrics_json || {}
      })
    }
  };
}

async function backtestSummary() {
  const client = await dbClient();
  try {
    const latest = await client.query(`
      SELECT
        r.run_id, r.status, r.created_at, r.completed_at, r.strategy_id, r.variant_id,
        r.run_type, r.symbol, r.timeframe,
        COALESCE(NULLIF(s.name, ''), NULLIF(sv.strategy_name, ''), r.strategy_id) AS strategy_name,
        ms.profit_factor, ms.trade_count, ms.robust_factor, ms.metrics_json
      FROM run r
      LEFT JOIN strategy s ON s.strategy_id = r.strategy_id
      LEFT JOIN strategy_variant sv ON sv.variant_id = r.variant_id
      LEFT JOIN LATERAL (
        SELECT profit_factor, trade_count, robust_factor, metrics_json
        FROM metric_snapshot
        WHERE run_id = r.run_id
        ORDER BY created_at DESC
        LIMIT 1
      ) ms ON true
      ORDER BY COALESCE(r.completed_at, r.created_at) DESC
      LIMIT 1
    `);
    const row = latest.rows[0] || null;
    const runId = row?.run_id || null;
    const [metricsCount, artifactsCount] = runId
      ? await Promise.all([
          client.query("SELECT count(*)::int AS count FROM metric_snapshot WHERE run_id = $1", [runId]),
          client.query("SELECT count(*)::int AS count FROM artifact WHERE run_id = $1", [runId])
        ])
      : [{ rows: [{ count: 0 }] }, { rows: [{ count: 0 }] }];
    const [
      strategyStatusResult,
      runStatusResult
    ] = await Promise.all([
      client.query(`
        SELECT current_status AS status, count(*)::int AS count
        FROM strategy
        GROUP BY current_status
      `),
      client.query(`
        SELECT status, count(*)::int AS count
        FROM run
        GROUP BY status
      `)
    ]);
    const strategyStatusCounts = rowsToCountObject(strategyStatusResult.rows, "status");
    const runStatusCounts = rowsToCountObject(runStatusResult.rows, "status");
    const strategyTotal = sumCounts(strategyStatusCounts);
    const runTotal = sumCounts(runStatusCounts);
    return {
      ok: true,
      strategy_total: strategyTotal,
      run_total: runTotal,
      strategy_status_counts: strategyStatusCounts,
      run_status_counts: runStatusCounts,
      latest_run: latestRunSummary(row),
      metrics_count: metricsCount.rows[0]?.count || 0,
      artifacts_count: artifactsCount.rows[0]?.count || 0,
      latest_run_metric_snapshot_count: metricsCount.rows[0]?.count || 0,
      latest_run_artifact_count: artifactsCount.rows[0]?.count || 0,
      key_metrics: keyMetricsFromRow(row)
    };
  } finally {
    await client.end();
  }
}

function boundedQueryLimit(query, defaultLimit = 500, maxLimit = 500) {
  return Math.max(1, Math.min(maxLimit, Number(query.get("limit") || defaultLimit)));
}

const strategyPipelineSql = `
  WITH pipeline_limit AS (
    SELECT
      $1::int AS row_limit,
      LEAST(GREATEST($1::int * 25, 100), 1000) AS candidate_limit
  ),
  recent_strategy_touch AS (
    SELECT strategy_id, touched_at
    FROM (
      SELECT s.strategy_id, s.updated_at AS touched_at
      FROM strategy s
      WHERE s.strategy_id IS NOT NULL
      ORDER BY s.updated_at DESC NULLS LAST, s.strategy_id
      LIMIT (SELECT candidate_limit FROM pipeline_limit)
    ) recent_strategy
    UNION ALL
    SELECT strategy_id, touched_at
    FROM (
      SELECT v.strategy_id, v.created_at AS touched_at
      FROM strategy_variant v
      WHERE v.strategy_id IS NOT NULL
      ORDER BY v.created_at DESC NULLS LAST, v.strategy_id
      LIMIT (SELECT candidate_limit FROM pipeline_limit)
    ) recent_variant
    UNION ALL
    SELECT strategy_id, touched_at
    FROM (
      SELECT sc.strategy_id, sc.updated_at AS touched_at
      FROM strategy_condition sc
      WHERE sc.strategy_id IS NOT NULL
      ORDER BY sc.updated_at DESC NULLS LAST, sc.strategy_id
      LIMIT (SELECT candidate_limit FROM pipeline_limit)
    ) recent_condition
    UNION ALL
    SELECT strategy_id, touched_at
    FROM (
      SELECT r.strategy_id, COALESCE(r.completed_at, r.created_at) AS touched_at
      FROM run r
      WHERE r.strategy_id IS NOT NULL
      ORDER BY COALESCE(r.completed_at, r.created_at) DESC NULLS LAST, r.strategy_id
      LIMIT (SELECT candidate_limit FROM pipeline_limit)
    ) recent_run
    UNION ALL
    SELECT strategy_id, touched_at
    FROM (
      SELECT we.strategy_id, we.created_at AS touched_at
      FROM workflow_event we
      WHERE we.strategy_id IS NOT NULL
        AND we.state IN ('portfolio_ea.rebalance', 'portfolio_ea.rebalanced')
      ORDER BY we.created_at DESC NULLS LAST, we.strategy_id
      LIMIT (SELECT candidate_limit FROM pipeline_limit)
    ) recent_rebalance
  ),
  recent_strategy AS (
    SELECT strategy_id
    FROM recent_strategy_touch
    GROUP BY strategy_id
    ORDER BY MAX(touched_at) DESC NULLS LAST, strategy_id
    LIMIT (SELECT candidate_limit FROM pipeline_limit)
  )
  SELECT
    s.strategy_id,
    s.name AS idea_name,
    EXISTS(SELECT 1 FROM strategy_condition pending WHERE pending.strategy_id=s.strategy_id AND pending.status IN ('broad_candidate','broad_approved','optimized_passed','forward_passed')) AS research_pending,
    s.strategy_family,
    COALESCE(NULLIF(s.name, ''), NULLIF(sv.strategy_name, ''), s.strategy_id) AS strategy,
    COALESCE(NULLIF(s.name, ''), NULLIF(sv.strategy_name, ''), s.strategy_id) AS strategy_name,
    evidence.variant_id,
    s.current_status AS status,
    evidence.variant_name AS variant,
    evidence.variant_name,
    NULLIF(TRIM(CONCAT_WS(' ',
      COALESCE(NULLIF(lc.asset, ''), CASE WHEN NOT scope.is_portfolio_ea THEN NULLIF(lr.symbol, '') END, NULLIF(evidence.asset, ''), NULLIF(lr.symbol, '')),
      COALESCE(NULLIF(lc.timeframe, ''), CASE WHEN NOT scope.is_portfolio_ea THEN NULLIF(lr.timeframe, '') END, NULLIF(evidence.timeframe, ''), NULLIF(lr.timeframe, ''))
    )), '') AS market,
    lc.condition_id,
    lc.research_blocked_reason,
    lc.variant_id AS condition_variant_id,
    lc.status AS condition_status,
    NULLIF(CONCAT_WS(' | ',
      CASE WHEN lc.status IS NOT NULL THEN CONCAT('Condition: ', REPLACE(lc.status, '_', ' ')) END,
      CASE WHEN lr.run_id IS NOT NULL THEN CONCAT('Latest run: ', REPLACE(lr.run_type, '_', ' '), ' ', lr.status) END,
      CASE WHEN lr.failure_category IS NOT NULL THEN CONCAT('Failure: ', REPLACE(lr.failure_category, '_', ' ')) END,
      CASE WHEN lc.final_file_name IS NOT NULL THEN CONCAT('Final file: ', lc.final_file_name) END
    ), '') AS backtest,
    NULLIF(CONCAT_WS(' / ',
      CASE WHEN mv.profit_factor IS NOT NULL THEN CONCAT('PF ', ROUND(mv.profit_factor::numeric, 2)::text) END,
      CASE WHEN mv.trade_count IS NOT NULL THEN CONCAT(mv.trade_count::text, ' trades') END,
      CASE WHEN mv.robust_factor IS NOT NULL THEN CONCAT('RF ', ROUND(mv.robust_factor::numeric, 2)::text) END
    ), '') AS metrics,
    COALESCE(
      CASE WHEN lower(s.strategy_family)<>'portfolio_ea' THEN NULLIF(s.hypothesis,'') END,
      NULLIF(s.logic_summary, ''),
      NULLIF(s.rule_summary, ''),
      NULLIF(sv.strategy_name, ''),
      NULLIF(s.name, '')
    ) AS summary,
    NULLIF(s.rule_summary, '') AS rule_summary,
    NULLIF(s.logic_summary, '') AS logic_summary,
    NULL::text AS trait_summary,
    NULL::text AS trait,
    CASE WHEN source_choice.visible AND source_choice.uri IS NOT NULL THEN source_choice.uri ELSE NULL END AS artifact,
    CASE WHEN source_choice.visible AND source_choice.uri IS NOT NULL THEN source_choice.kind ELSE NULL END AS artifact_kind,
    CASE WHEN source_choice.visible AND source_choice.uri IS NOT NULL THEN 'strategy_source' ELSE NULL END AS artifact_scope,
    mv.profit_factor,
    mv.trade_count,
    mv.robust_factor,
    lr.run_id AS latest_run_id,
    lr.symbol AS latest_run_symbol,
    lr.timeframe AS latest_run_timeframe,
    lr.status AS latest_run_status,
    lr.run_type AS latest_run_type,
    lc.final_reoptimization_search_plan_json->'failure_control' AS final_reoptimization_failure_control,
    lc.parameter_search_plan_json->'forward_failure_control' AS forward_test_failure_control,
    CASE WHEN rebalance_event.state IS NULL THEN NULL ELSE jsonb_build_object(
      'state', rebalance_event.state,
      'status', COALESCE(rebalance_event.payload_json->>'job_status', rebalance_event.status),
      'recorded_at', rebalance_event.created_at,
      'action_id', COALESCE(rebalance_event.payload_json->>'action_id', 'legacy_rebalance_' || rebalance_event.event_id),
      'evidence_state', CASE WHEN rebalance_event.payload_json ? 'action_id' THEN 'recorded' ELSE 'legacy_incomplete' END,
      'previous_variant_id', rebalance_event.payload_json->>'previous_variant_id',
      'target_variant_id', rebalance_event.payload_json->>'target_variant_id',
      'canonical_state', rebalance_event.payload_json->>'canonical_state',
      'change_set', rebalance_event.payload_json->'change_set',
      'artifact', rebalance_event.payload_json->'artifact'
    ) END AS latest_rebalance,
    CASE
      WHEN lc.status = 'rejected'
        AND lc.final_reoptimization_search_plan_json->'failure_control'->>'terminal' = 'true'
        THEN 'terminal_error_reported'
      WHEN lc.status = 'forward_passed'
        AND lc.final_reoptimization_search_plan_json->'failure_control'->>'operator_source_review_required' = 'true'
        THEN 'operator_source_review_required'
      WHEN lc.status = 'optimized_passed'
        AND lc.parameter_search_plan_json->'forward_failure_control'->>'operator_source_review_required' = 'true'
        THEN 'operator_source_review_required'
      WHEN lc.status = 'forward_passed'
        THEN 'agent_final_reoptimization_pending'
      WHEN lc.status IN ('broad_approved', 'optimized_passed')
        THEN 'agent_pipeline_pending'
      WHEN lc.status = 'stored_for_review'
        THEN 'operator_review_ready'
      ELSE NULL
    END AS agent_handling_state,
    NULLIF(GREATEST(
      COALESCE(s.updated_at, '-infinity'::timestamptz),
      COALESCE(sv.created_at, '-infinity'::timestamptz),
      COALESCE(lc.updated_at, '-infinity'::timestamptz),
      COALESCE(lr.completed_at, lr.created_at, '-infinity'::timestamptz),
      COALESCE(source_artifact.created_at, '-infinity'::timestamptz),
      COALESCE(rebalance_event.created_at, '-infinity'::timestamptz)
    ), '-infinity'::timestamptz) AS updated_at
  FROM recent_strategy rs
  JOIN strategy s ON s.strategy_id = rs.strategy_id
  CROSS JOIN LATERAL (
    SELECT lower(COALESCE(s.strategy_family,''))='portfolio_ea' OR s.strategy_id LIKE 'PORTFOLIO-%' AS is_portfolio_ea
  ) scope
  LEFT JOIN LATERAL (
    SELECT v.*
    FROM strategy_variant v
    WHERE v.strategy_id = s.strategy_id
    ORDER BY (v.variant_id = s.current_variant_id) DESC NULLS LAST, v.created_at DESC
    LIMIT 1
  ) sv ON true
  LEFT JOIN LATERAL (
    SELECT sc.*
    FROM strategy_condition sc
    WHERE sc.strategy_id = s.strategy_id
      AND (
        sc.status IN ('stored_for_review', 'forward_passed', 'optimized_passed', 'broad_approved', 'broad_candidate')
        OR sv.variant_id IS NULL
        OR sc.variant_id = sv.variant_id
        OR sc.variant_id IS NULL
      )
    ORDER BY
      CASE WHEN sc.result_selected AND sc.result_status IN ('active','standby','under_review','watchlist') THEN 0 ELSE 1 END,
      CASE WHEN sc.result_selected THEN CASE sc.result_status WHEN 'active' THEN 0 WHEN 'standby' THEN 1 WHEN 'under_review' THEN 2 WHEN 'watchlist' THEN 3 ELSE 4 END ELSE 4 END,
      CASE sc.status
        WHEN 'stored_for_review' THEN 5
        WHEN 'forward_passed' THEN 4
        WHEN 'optimized_passed' THEN 3
        WHEN 'broad_approved' THEN 2
        WHEN 'broad_candidate' THEN 1
        ELSE 0
      END DESC,
      (sc.variant_id = sv.variant_id) DESC NULLS LAST,
      sc.updated_at DESC
    LIMIT 1
  ) lc ON true
  LEFT JOIN strategy_variant cv ON cv.variant_id=lc.variant_id AND cv.strategy_id=s.strategy_id
  CROSS JOIN LATERAL (
    SELECT
      CASE WHEN NOT scope.is_portfolio_ea AND lc.condition_id IS NOT NULL THEN lc.variant_id
        ELSE COALESCE(NULLIF(sv.variant_id,''),NULLIF(s.current_variant_id,'')) END AS variant_id,
      CASE WHEN NOT scope.is_portfolio_ea AND lc.condition_id IS NOT NULL
        THEN COALESCE(NULLIF(cv.variant_name,''),NULLIF(lc.variant_id,''),'-')
        ELSE COALESCE(NULLIF(sv.variant_name,''),NULLIF(sv.variant_id,''),NULLIF(s.current_variant_id,''),'-') END AS variant_name,
      CASE WHEN NOT scope.is_portfolio_ea AND lc.condition_id IS NOT NULL THEN lc.asset ELSE sv.intended_asset END AS asset,
      CASE WHEN NOT scope.is_portfolio_ea AND lc.condition_id IS NOT NULL THEN lc.timeframe ELSE sv.intended_timeframe END AS timeframe
  ) evidence
  LEFT JOIN LATERAL (
    SELECT r.*
    FROM run r
    WHERE r.strategy_id = s.strategy_id
      AND CASE WHEN scope.is_portfolio_ea OR lc.condition_id IS NULL
        THEN evidence.variant_id IS NULL OR r.variant_id=evidence.variant_id
        ELSE r.variant_id IS NOT DISTINCT FROM evidence.variant_id END
      AND (scope.is_portfolio_ea OR (
        (NULLIF(evidence.asset,'') IS NULL OR r.symbol=evidence.asset)
        AND (NULLIF(evidence.timeframe,'') IS NULL OR r.timeframe=evidence.timeframe)))
    ORDER BY COALESCE(r.completed_at, r.created_at) DESC, r.run_id
    LIMIT 1
  ) lr ON true
  LEFT JOIN LATERAL (
    SELECT ms.*
    FROM metric_snapshot ms
    LEFT JOIN run mr ON mr.run_id=ms.run_id AND mr.strategy_id=s.strategy_id
    WHERE ms.strategy_id = s.strategy_id
      AND CASE WHEN scope.is_portfolio_ea THEN sv.variant_id IS NULL OR ms.variant_id=sv.variant_id
        WHEN lc.condition_id IS NULL THEN ms.run_id=lr.run_id AND ms.variant_id=mr.variant_id
        ELSE ms.variant_id IS NOT DISTINCT FROM evidence.variant_id
          AND mr.variant_id IS NOT DISTINCT FROM evidence.variant_id
          AND mr.symbol=evidence.asset AND mr.timeframe=evidence.timeframe END
    ORDER BY ms.created_at DESC, ms.metric_snapshot_id
    LIMIT 1
  ) lm ON true
  LEFT JOIN LATERAL (
    SELECT
      CASE WHEN raw.profit_factor_text ~ '^[+-]?[0-9]+([.][0-9]+)?$' THEN raw.profit_factor_text::numeric END AS profit_factor,
      CASE WHEN raw.trade_count_text ~ '^[+-]?[0-9]+([.][0-9]+)?$' THEN ROUND(raw.trade_count_text::numeric)::int END AS trade_count,
      CASE WHEN raw.robust_factor_text ~ '^[+-]?[0-9]+([.][0-9]+)?$' THEN raw.robust_factor_text::numeric END AS robust_factor
    FROM (
      SELECT
        lc.final_reoptimization_metrics_json->>'profit_factor' AS profit_factor_text,
        COALESCE(
          lc.final_reoptimization_metrics_json->>'trade_count',
          lc.final_reoptimization_metrics_json->>'total_trades',
          lc.final_reoptimization_metrics_json->>'deal_count'
        ) AS trade_count_text,
        lc.final_reoptimization_metrics_json->>'robust_factor' AS robust_factor_text
    ) raw
  ) fm ON true
  LEFT JOIN LATERAL (
    SELECT
      COALESCE(CASE WHEN lc.status = 'stored_for_review' THEN fm.profit_factor END, lm.profit_factor, fm.profit_factor, lc.forward_profit_factor, lc.in_sample_profit_factor, lc.broad_profit_factor) AS profit_factor,
      COALESCE(CASE WHEN lc.status = 'stored_for_review' THEN fm.trade_count END, lm.trade_count, fm.trade_count, lc.forward_trade_count, lc.in_sample_trade_count, lc.broad_trade_count) AS trade_count,
      COALESCE(CASE WHEN lc.status = 'stored_for_review' THEN fm.robust_factor END, lm.robust_factor, fm.robust_factor, lc.forward_robust_factor, lc.in_sample_robust_factor, lc.broad_robust_factor) AS robust_factor
  ) mv ON true
  LEFT JOIN LATERAL (
    SELECT a.*
    FROM artifact a
    WHERE a.strategy_id = s.strategy_id
      AND (sv.variant_id IS NULL OR a.variant_id = sv.variant_id OR a.variant_id IS NULL)
      AND a.kind = 'mq5_source'
    ORDER BY a.created_at DESC
    LIMIT 1
  ) source_artifact ON true
  LEFT JOIN LATERAL (
    SELECT we.event_id, we.state, we.status, we.payload_json, we.created_at
    FROM workflow_event we
    WHERE we.strategy_id = s.strategy_id
      AND we.state IN ('portfolio_ea.rebalance', 'portfolio_ea.rebalanced')
    ORDER BY we.created_at DESC, we.event_id DESC
    LIMIT 1
  ) rebalance_event ON true
  LEFT JOIN LATERAL (
    SELECT
      (lc.status = 'stored_for_review' OR s.current_status NOT IN ('candidate', 'rejected')) AS visible,
      COALESCE(
        NULLIF(source_artifact.uri, ''),
        NULLIF(lc.final_mq5_cos_uri, ''),
        NULLIF(sv.mq5_cos_uri, ''),
        NULLIF(lc.final_file_name, '')
      ) AS uri,
      CASE
        WHEN COALESCE(
          NULLIF(source_artifact.uri, ''),
          NULLIF(lc.final_mq5_cos_uri, ''),
          NULLIF(sv.mq5_cos_uri, ''),
          NULLIF(lc.final_file_name, '')
        ) IS NULL THEN NULL
        ELSE COALESCE(NULLIF(source_artifact.kind, ''), 'mq5_source')
      END AS kind
  ) source_choice ON true
  ORDER BY updated_at DESC NULLS LAST, s.strategy_id
  LIMIT (SELECT row_limit FROM pipeline_limit)
`;

const backtestHistorySql = `
  WITH history_limit AS (
    SELECT
      $1::int AS row_limit,
      LEAST(GREATEST($1::int * 25, 100), 1000) AS candidate_limit
  ),
  recent_run AS (
    SELECT r.run_id
    FROM run r
    ORDER BY COALESCE(r.completed_at, r.created_at) DESC NULLS LAST, r.run_id
    LIMIT (SELECT candidate_limit FROM history_limit)
  )
  SELECT
    COALESCE(r.completed_at, r.created_at) AS time,
    r.strategy_id,
    r.variant_id,
    COALESCE(NULLIF(s.name, ''), NULLIF(sv.strategy_name, ''), r.strategy_id) AS strategy,
    COALESCE(NULLIF(s.name, ''), NULLIF(sv.strategy_name, ''), r.strategy_id) AS strategy_name,
    COALESCE(NULLIF(sv.variant_name, ''), NULLIF(sv.variant_id, ''), r.variant_id) AS variant,
    COALESCE(NULLIF(sv.variant_name, ''), NULLIF(sv.variant_id, ''), r.variant_id) AS variant_name,
    r.run_type,
    r.status,
    NULLIF(TRIM(CONCAT_WS(' ', NULLIF(r.symbol, ''), NULLIF(r.timeframe, ''))), '') AS market,
    CONCAT(r.from_date::text, ' to ', r.to_date::text) AS window,
    NULLIF(CONCAT_WS(' / ',
      CASE WHEN mv.profit_factor IS NOT NULL THEN CONCAT('PF ', ROUND(mv.profit_factor::numeric, 2)::text) END,
      CASE WHEN mv.trade_count IS NOT NULL THEN CONCAT(mv.trade_count::text, ' trades') END,
      CASE WHEN mv.robust_factor IS NOT NULL THEN CONCAT('RF ', ROUND(mv.robust_factor::numeric, 2)::text) END,
      CASE WHEN opt.rank IS NOT NULL THEN CONCAT('Rank ', opt.rank::text) END,
      CASE WHEN opt.stability_score IS NOT NULL THEN CONCAT('Stability ', ROUND(opt.stability_score::numeric, 2)::text) END
    ), '') AS result,
    la.uri AS artifact,
    la.kind AS artifact_kind,
    CASE WHEN la.uri IS NULL THEN NULL ELSE 'run_output' END AS artifact_scope,
    NULLIF(REPLACE(COALESCE(r.failure_category, ''), '_', ' '), '') AS note,
    r.run_id,
    mv.profit_factor,
    mv.trade_count,
    mv.robust_factor
  FROM recent_run rr
  JOIN run r ON r.run_id = rr.run_id
  LEFT JOIN strategy s ON s.strategy_id = r.strategy_id
  LEFT JOIN strategy_variant sv ON sv.variant_id = r.variant_id
  LEFT JOIN LATERAL (
    SELECT ms.*
    FROM metric_snapshot ms
    WHERE ms.run_id = r.run_id
    ORDER BY ms.created_at DESC
    LIMIT 1
  ) lm ON true
  LEFT JOIN LATERAL (
    SELECT opt_row.*
    FROM optimization_result opt_row
    WHERE opt_row.run_id = r.run_id
    ORDER BY opt_row.rank ASC NULLS LAST, opt_row.created_at DESC
    LIMIT 1
  ) opt ON true
  LEFT JOIN LATERAL (
    SELECT
      COALESCE(lm.profit_factor, opt.profit_factor) AS profit_factor,
      COALESCE(lm.trade_count, opt.trade_count) AS trade_count,
      COALESCE(lm.robust_factor, opt.robust_factor) AS robust_factor
  ) mv ON true
  LEFT JOIN LATERAL (
    SELECT a.*
    FROM artifact a
    WHERE a.run_id = r.run_id
    ORDER BY a.created_at DESC
    LIMIT 1
  ) la ON true
  ORDER BY COALESCE(r.completed_at, r.created_at) DESC
  LIMIT (SELECT row_limit FROM history_limit)
`;

const strategyPerformanceGallerySql = `
  WITH page AS MATERIALIZED (
    SELECT s.strategy_id
    FROM strategy s
    WHERE s.current_status = ANY($1::text[])
      AND ($5::text IS NULL OR s.strategy_id = $5)
      AND ($9::text IS NULL OR
        (lower(COALESCE(s.strategy_family, '')) = 'portfolio_ea' OR s.strategy_id LIKE 'PORTFOLIO-%')
          = ($9::text = 'portfolio_ea'))
    ORDER BY s.strategy_id
    LIMIT $4 OFFSET $6
  )
  SELECT
    s.strategy_id,
    s.name AS idea_name,
    COALESCE(NULLIF(s.name, ''), NULLIF(sv.strategy_name, ''), s.strategy_id) AS strategy_name,
    s.current_status AS status,
    NULLIF(s.strategy_family, '') AS strategy_family,
    COALESCE(NULLIF(lc.result_metadata_json->>'rule_summary',''),NULLIF(result_variant.research_metadata_json->>'rule_summary',''),NULLIF(sv.research_metadata_json->>'rule_summary',''),NULLIF(s.rule_summary, '')) AS rule_summary,
    COALESCE(NULLIF(lc.result_metadata_json->>'logic_summary',''),NULLIF(result_variant.research_metadata_json->>'logic_summary',''),NULLIF(sv.research_metadata_json->>'logic_summary',''),NULLIF(s.logic_summary, '')) AS logic_summary,
    NULLIF(s.human_notes, '') AS human_notes,
    COALESCE(NULLIF(lc.variant_id,''),NULLIF(sv.variant_id,''),NULLIF(s.current_variant_id,'')) AS variant_id,
    COALESCE(NULLIF(result_variant.variant_name,''),NULLIF(lc.variant_id,''),NULLIF(sv.variant_name,''),NULLIF(s.current_variant_id,''),'') AS variant_name,
    COALESCE(NULLIF(lc.final_mq5_cos_uri,''),NULLIF(sv.mq5_cos_uri,'')) AS variant_mq5_cos_uri,
    COALESCE(NULLIF(lc.asset, ''), NULLIF(sv.intended_asset, ''), NULLIF(lr.symbol, '')) AS symbol,
    COALESCE(NULLIF(lc.timeframe, ''), NULLIF(sv.intended_timeframe, ''), NULLIF(lr.timeframe, '')) AS timeframe,
    NULLIF(TRIM(CONCAT_WS(' ',
      COALESCE(NULLIF(lc.asset, ''), NULLIF(sv.intended_asset, ''), NULLIF(lr.symbol, '')),
      COALESCE(NULLIF(lc.timeframe, ''), NULLIF(sv.intended_timeframe, ''), NULLIF(lr.timeframe, ''))
    )), '') AS market,
    lc.condition_id,
    lc.variant_id AS condition_variant_id,
    lc.status AS condition_status,
    lc.final_mq5_sha256 AS result_source_sha256,
    lr.run_id,
    lr.run_type,
    lr.status AS run_status,
    lr.from_date AS run_from_date,
    lr.to_date AS run_to_date,
    lr.model AS run_model,
    lr.manifest_json AS run_manifest_json,
    lr.created_at AS run_created_at,
    lr.completed_at AS run_completed_at,
    report_manifest.uri AS report_manifest_uri,
    equity_artifact.uri AS equity_curve_uri,
    lm.metric_snapshot_id,
    lm.window_label AS metric_window_label,
    lm.metrics_json,
    wms.weekly_snapshot_id,
    wms.refresh_id AS weekly_refresh_id,
    wms.created_at AS weekly_snapshot_created_at,
    wms.full_window_metrics_json,
    wms.full_window_profit_factor,
    wms.full_window_trade_count,
    wms.full_window_robust_factor,
    wms.recent_3m_metrics_json,
    wms.recent_3m_profit_factor,
    wms.recent_3m_trade_count,
    wms.recent_3m_robust_factor,
    wms.recent_6m_metrics_json,
    wms.recent_6m_profit_factor,
    wms.recent_6m_trade_count,
    wms.recent_6m_robust_factor,
    wms.recent_12m_metrics_json,
    wms.recent_12m_profit_factor,
    wms.recent_12m_trade_count,
    wms.recent_12m_robust_factor,
    lc.broad_metrics_json,
    lc.in_sample_metrics_json,
    lc.forward_metrics_json,
    lc.final_reoptimization_metrics_json,
    lc.final_reoptimization_search_plan_json->'failure_control' AS final_reoptimization_failure_control,
    COALESCE(CASE WHEN lc.status = 'stored_for_review' THEN fm.profit_factor END, wms.full_window_profit_factor, lm.profit_factor, fm.profit_factor, lc.forward_profit_factor, lc.in_sample_profit_factor, lc.broad_profit_factor) AS profit_factor,
    COALESCE(CASE WHEN lc.status = 'stored_for_review' THEN fm.trade_count END, wms.full_window_trade_count, lm.trade_count, fm.trade_count, lc.forward_trade_count, lc.in_sample_trade_count, lc.broad_trade_count) AS trade_count,
    COALESCE(CASE WHEN lc.status = 'stored_for_review' THEN fm.robust_factor END, wms.full_window_robust_factor, lm.robust_factor, fm.robust_factor, lc.forward_robust_factor, lc.in_sample_robust_factor, lc.broad_robust_factor) AS robust_factor,
    CASE
      WHEN lc.status = 'stored_for_review' AND fm.profit_factor IS NOT NULL THEN 'strategy_condition.final_reoptimization'
      WHEN wms.weekly_snapshot_id IS NOT NULL THEN 'weekly_metric_snapshot.full_window'
      WHEN lm.metric_snapshot_id IS NOT NULL THEN 'metric_snapshot'
      WHEN fm.profit_factor IS NOT NULL THEN 'strategy_condition.final_reoptimization'
      WHEN lc.forward_metrics_json IS NOT NULL AND lc.forward_metrics_json <> '{}'::jsonb THEN 'strategy_condition.forward'
      WHEN lc.in_sample_metrics_json IS NOT NULL AND lc.in_sample_metrics_json <> '{}'::jsonb THEN 'strategy_condition.in_sample'
      WHEN lc.broad_metrics_json IS NOT NULL AND lc.broad_metrics_json <> '{}'::jsonb THEN 'strategy_condition.broad'
      ELSE NULL
    END AS metric_source,
    series.series_id,
    series.from_date AS series_from_date,
    series.to_date AS series_to_date,
    series.return_method,
    series.monthly_returns_json,
    series.month_count,
    series.locked_after_review_upload,
    source_artifact.artifact_id AS mq5_artifact_id,
    source_artifact.kind AS mq5_artifact_kind,
    source_artifact.uri AS mq5_artifact_uri,
    source_artifact.sha256 AS mq5_artifact_sha256,
    source_artifact.temporary AS mq5_artifact_temporary,
    source_artifact.created_at AS mq5_artifact_created_at,
    rebalance_event.event_id AS latest_rebalance_event_id,
    rebalance_event.state AS latest_rebalance_state,
    rebalance_event.status AS latest_rebalance_status,
    rebalance_event.payload_json AS latest_rebalance_payload_json,
    rebalance_event.created_at AS latest_rebalance_created_at,
    ranking.rank AS ranking_rank,
    ranking.robust_factor AS ranking_robust_factor,
    ranking.full_window_robust_factor AS ranking_full_window_robust_factor,
    ranking.recent_window_robust_factor AS ranking_recent_window_robust_factor,
    ranking.standalone_quality_score,
    ranking.recent_performance_score,
    ranking.edge_decay_score,
    ranking.drawdown_deterioration_score,
    ranking.trade_frequency_stability_score,
    ranking.replacement_suitability_score,
    NULLIF(GREATEST(
      COALESCE(s.updated_at, '-infinity'::timestamptz),
      COALESCE(sv.created_at, '-infinity'::timestamptz),
      COALESCE(lc.updated_at, '-infinity'::timestamptz),
      COALESCE(lr.completed_at, lr.created_at, '-infinity'::timestamptz),
      COALESCE(lm.created_at, '-infinity'::timestamptz),
      COALESCE(wms.created_at, '-infinity'::timestamptz),
      COALESCE(series.updated_at, '-infinity'::timestamptz),
      COALESCE(ranking.created_at, '-infinity'::timestamptz),
      COALESCE(rebalance_event.created_at, '-infinity'::timestamptz)
    ), '-infinity'::timestamptz) AS updated_at
  FROM page
  JOIN strategy s ON s.strategy_id = page.strategy_id
  LEFT JOIN LATERAL (
    SELECT v.*
    FROM strategy_variant v
    WHERE v.strategy_id = s.strategy_id
    ORDER BY (v.variant_id = s.current_variant_id) DESC NULLS LAST, v.created_at DESC
    LIMIT 1
  ) sv ON true
  LEFT JOIN LATERAL (
    SELECT sc.*
    FROM strategy_condition sc
    WHERE sc.strategy_id = s.strategy_id
      AND (
        sc.status IN ('stored_for_review', 'forward_passed', 'optimized_passed', 'broad_approved', 'broad_candidate')
        OR sv.variant_id IS NULL
        OR sc.variant_id = sv.variant_id
        OR sc.variant_id IS NULL
      )
    ORDER BY
      CASE WHEN lower(s.strategy_family)='portfolio_ea' AND sc.variant_id=s.current_variant_id THEN 0 ELSE 1 END,
      CASE WHEN sc.result_selected THEN CASE sc.result_status WHEN 'active' THEN 0 WHEN 'standby' THEN 1 WHEN 'under_review' THEN 2 WHEN 'watchlist' THEN 3 WHEN 'retired' THEN 4 ELSE 5 END ELSE 6 END,
      CASE sc.status
        WHEN 'stored_for_review' THEN 5
        WHEN 'forward_passed' THEN 4
        WHEN 'optimized_passed' THEN 3
        WHEN 'broad_approved' THEN 2
        WHEN 'broad_candidate' THEN 1
        ELSE 0
      END DESC,
      (sc.variant_id = sv.variant_id) DESC NULLS LAST,
      sc.updated_at DESC
    LIMIT 1
  ) lc ON true
  LEFT JOIN strategy_variant result_variant ON result_variant.variant_id=lc.variant_id
  LEFT JOIN LATERAL (
    SELECT r.*
    FROM run r
    WHERE r.strategy_id = s.strategy_id
      AND (COALESCE(lc.variant_id,sv.variant_id) IS NULL OR r.variant_id=COALESCE(lc.variant_id,sv.variant_id))
      AND r.status = 'completed'
      AND (lc.condition_id IS NULL OR lower(s.strategy_family)='portfolio_ea' OR (r.symbol=lc.asset AND r.timeframe=lc.timeframe))
      AND EXISTS (
        SELECT 1
        FROM metric_snapshot run_metric
        WHERE run_metric.run_id = r.run_id
      )
    ORDER BY
      CASE
        WHEN lc.status = 'stored_for_review'
          AND r.run_id = (
            SELECT series.source_run_id
            FROM strategy_monthly_return_series series
            WHERE series.strategy_id = s.strategy_id AND series.condition_id IS NOT DISTINCT FROM (CASE WHEN lower(s.strategy_family)='portfolio_ea' THEN NULL ELSE lc.condition_id END)
            LIMIT 1
          )
          AND EXISTS (
            SELECT 1
            FROM artifact equity_source
            WHERE equity_source.run_id = r.run_id
              AND equity_source.kind = 'parsed_mt5_report'
              AND lower(equity_source.uri) LIKE '%equity_curve.json%'
          )
          THEN -2
        WHEN lc.status = 'stored_for_review'
          AND EXISTS (
            SELECT 1
            FROM artifact equity_source
            WHERE equity_source.run_id = r.run_id
              AND equity_source.kind = 'parsed_mt5_report'
              AND lower(equity_source.uri) LIKE '%equity_curve.json%'
          )
          THEN -1
        ELSE 0
      END,
      CASE
        WHEN r.from_date <= $2::date AND r.to_date >= $3::date THEN 0
        WHEN r.from_date <= $2::date THEN 1
        ELSE 2
      END,
      COALESCE(r.completed_at, r.created_at) DESC
    LIMIT 1
  ) lr ON true
  LEFT JOIN LATERAL (
    SELECT ms.*
    FROM metric_snapshot ms
    WHERE ms.strategy_id = s.strategy_id AND ms.run_id=lr.run_id
      AND (COALESCE(lc.variant_id,sv.variant_id) IS NULL OR ms.variant_id=COALESCE(lc.variant_id,sv.variant_id))
    ORDER BY
      (ms.run_id = lr.run_id) DESC NULLS LAST,
      CASE WHEN ms.window_label IN ('full', 'full_window', '2020-now', '2020_to_now') THEN 0 ELSE 1 END,
      ms.created_at DESC
    LIMIT 1
  ) lm ON true
  LEFT JOIN LATERAL (
    SELECT w.*
    FROM weekly_metric_snapshot w
    WHERE w.strategy_id = s.strategy_id AND w.condition_id IS NOT DISTINCT FROM (CASE WHEN lower(s.strategy_family)='portfolio_ea' THEN NULL ELSE lc.condition_id END)
      AND (COALESCE(lc.variant_id,sv.variant_id) IS NULL OR w.variant_id=COALESCE(lc.variant_id,sv.variant_id))
    ORDER BY w.created_at DESC
    LIMIT 1
  ) wms ON true
  LEFT JOIN LATERAL (
    SELECT
      CASE WHEN raw.profit_factor_text ~ '^[+-]?[0-9]+([.][0-9]+)?$' THEN raw.profit_factor_text::numeric END AS profit_factor,
      CASE WHEN raw.trade_count_text ~ '^[+-]?[0-9]+([.][0-9]+)?$' THEN ROUND(raw.trade_count_text::numeric)::int END AS trade_count,
      CASE WHEN raw.robust_factor_text ~ '^[+-]?[0-9]+([.][0-9]+)?$' THEN raw.robust_factor_text::numeric END AS robust_factor
    FROM (
      SELECT
        lc.final_reoptimization_metrics_json->>'profit_factor' AS profit_factor_text,
        COALESCE(
          lc.final_reoptimization_metrics_json->>'trade_count',
          lc.final_reoptimization_metrics_json->>'total_trades',
          lc.final_reoptimization_metrics_json->>'deal_count'
        ) AS trade_count_text,
        lc.final_reoptimization_metrics_json->>'robust_factor' AS robust_factor_text
    ) raw
  ) fm ON true
  LEFT JOIN LATERAL (
    SELECT a.*
    FROM artifact a
    WHERE a.run_id = lr.run_id
      AND a.kind = 'parsed_mt5_report'
      AND lower(a.uri) LIKE '%equity_curve.json%'
      AND $7::boolean
    ORDER BY a.created_at DESC
    LIMIT 1
  ) equity_artifact ON true
  LEFT JOIN LATERAL (
    SELECT a.*
    FROM artifact a
    WHERE a.run_id = lr.run_id
      AND a.kind = 'parsed_mt5_report'
      AND lower(a.uri) LIKE '%manifest.json%'
    ORDER BY a.created_at DESC
    LIMIT 1
  ) report_manifest ON true
  LEFT JOIN strategy_monthly_return_series series ON series.strategy_id = s.strategy_id AND series.condition_id IS NOT DISTINCT FROM (CASE WHEN lower(s.strategy_family)='portfolio_ea' THEN NULL ELSE lc.condition_id END) AND $8::boolean
  LEFT JOIN LATERAL (
    SELECT a.*
    FROM artifact a
    WHERE a.strategy_id = s.strategy_id
      AND (COALESCE(lc.variant_id,sv.variant_id) IS NULL OR a.variant_id=COALESCE(lc.variant_id,sv.variant_id))
      AND a.kind = 'mq5_source'
      AND (lc.final_mq5_sha256 IS NULL OR (a.sha256=lc.final_mq5_sha256 AND a.uri=lc.final_mq5_cos_uri))
    ORDER BY a.created_at DESC
    LIMIT 1
  ) source_artifact ON true
  LEFT JOIN LATERAL (
    SELECT sr.*
    FROM strategy_ranking sr
    WHERE sr.strategy_id = s.strategy_id
    ORDER BY sr.created_at DESC
    LIMIT 1
  ) ranking ON true
  LEFT JOIN LATERAL (
    SELECT we.event_id, we.state, we.status, we.payload_json, we.created_at
    FROM workflow_event we
    WHERE we.strategy_id = s.strategy_id
      AND we.state IN ('portfolio_ea.rebalance', 'portfolio_ea.rebalanced')
    ORDER BY we.created_at DESC, we.event_id DESC
    LIMIT 1
  ) rebalance_event ON true
  ORDER BY page.strategy_id
`;

const strategyPerformanceGalleryCountSql = `
  SELECT s.current_status AS status,
    COUNT(*)::int AS status_count,
    COUNT(*) FILTER (WHERE $3::text IS NULL OR
      (lower(COALESCE(s.strategy_family, '')) = 'portfolio_ea' OR s.strategy_id LIKE 'PORTFOLIO-%')
        = ($3::text = 'portfolio_ea'))::int AS scoped_count
  FROM strategy s
  WHERE s.current_status = ANY($1::text[])
    AND ($2::text IS NULL OR s.strategy_id = $2)
  GROUP BY s.current_status
`;

function assetGallerySql() {
  return strategyPerformanceGallerySql
    .replace("SELECT s.strategy_id\n    FROM strategy s", "SELECT s.strategy_id,s.result_condition_id\n    FROM strategy_asset_result s")
    .replace("AND ($5::text IS NULL OR s.strategy_id = $5)", "AND ($5::text IS NULL OR s.strategy_id = $5) AND ($10::text IS NULL OR s.result_condition_id=$10)")
    .replace("ORDER BY s.strategy_id\n    LIMIT", "ORDER BY s.strategy_id,s.result_condition_id NULLS FIRST\n    LIMIT")
    .replace("JOIN strategy s ON s.strategy_id = page.strategy_id", "JOIN strategy_asset_result s ON s.strategy_id = page.strategy_id AND s.result_condition_id IS NOT DISTINCT FROM page.result_condition_id")
    .replace("WHERE sc.strategy_id = s.strategy_id", "WHERE sc.strategy_id = s.strategy_id AND (s.result_condition_id IS NULL OR sc.condition_id=s.result_condition_id)")
    .replace("ORDER BY page.strategy_id", "ORDER BY page.strategy_id,page.result_condition_id NULLS FIRST");
}

const assetGalleryCountSql = strategyPerformanceGalleryCountSql
  .replace("FROM strategy s", "FROM strategy_asset_result s")
  .replace("AND ($2::text IS NULL OR s.strategy_id = $2)", "AND ($2::text IS NULL OR s.strategy_id = $2) AND ($4::text IS NULL OR s.result_condition_id=$4)");

const strategyPerformanceCorrelationSql = `
  WITH edges AS (
    SELECT a.strategy_id,a.condition_id,b.strategy_id AS peer_strategy_id,b.condition_id AS peer_condition_id,
      c.method,c.common_month_count,c.correlation,c.abs_correlation,c.overlap_start_month,c.overlap_end_month,c.computed_at
    FROM strategy_monthly_return_correlation c
    JOIN strategy_monthly_return_series a ON a.series_id=c.series_a_id
    JOIN strategy_monthly_return_series b ON b.series_id=c.series_b_id
    WHERE a.condition_id=ANY($1::text[])
    UNION ALL
    SELECT b.strategy_id,b.condition_id,a.strategy_id,a.condition_id,
      c.method,c.common_month_count,c.correlation,c.abs_correlation,c.overlap_start_month,c.overlap_end_month,c.computed_at
    FROM strategy_monthly_return_correlation c
    JOIN strategy_monthly_return_series a ON a.series_id=c.series_a_id
    JOIN strategy_monthly_return_series b ON b.series_id=c.series_b_id
    WHERE b.condition_id=ANY($1::text[])
  ) SELECT e.*,peer.name AS peer_strategy_name,pc.result_status AS peer_status,
    pc.asset AS peer_symbol,pc.timeframe AS peer_timeframe
  FROM edges e JOIN strategy peer ON peer.strategy_id=e.peer_strategy_id
  JOIN strategy_condition pc ON pc.condition_id=e.peer_condition_id AND pc.result_selected
  WHERE pc.result_status=ANY($2::text[]) AND lower(peer.strategy_family)<>$3
  ORDER BY e.abs_correlation DESC NULLS LAST,e.common_month_count DESC NULLS LAST
`;

const portfolioComponentCorrelationSql = `
  WITH components AS (
    SELECT pec.* FROM portfolio_ea_component pec
    JOIN strategy portfolio ON portfolio.strategy_id=pec.portfolio_strategy_id
      AND portfolio.current_variant_id=pec.portfolio_variant_id
    WHERE pec.portfolio_strategy_id=ANY($1::text[])
  )
  SELECT a.portfolio_strategy_id,a.component_strategy_id,a.component_condition_id,
    left_strategy.name AS component_strategy_name,b.component_strategy_id AS peer_strategy_id,
    b.component_condition_id AS peer_condition_id,right_strategy.name AS peer_strategy_name,
    a.symbol AS component_symbol,a.timeframe AS component_timeframe,
    b.symbol AS peer_symbol,b.timeframe AS peer_timeframe,
    COALESCE(right_condition.result_status,right_strategy.current_status) AS peer_status,
    c.method,c.common_month_count,c.correlation,c.abs_correlation,c.overlap_start_month,c.overlap_end_month,c.computed_at
  FROM components a JOIN components b ON b.portfolio_strategy_id=a.portfolio_strategy_id
    AND a.portfolio_component_id<b.portfolio_component_id
  JOIN strategy left_strategy ON left_strategy.strategy_id=a.component_strategy_id
  JOIN strategy right_strategy ON right_strategy.strategy_id=b.component_strategy_id
  LEFT JOIN strategy_condition right_condition ON right_condition.condition_id=b.component_condition_id
  JOIN strategy_monthly_return_series left_series ON left_series.strategy_id=a.component_strategy_id
    AND left_series.condition_id IS NOT DISTINCT FROM a.component_condition_id
    AND (a.component_variant_id IS NULL OR left_series.variant_id=a.component_variant_id)
  JOIN strategy_monthly_return_series right_series ON right_series.strategy_id=b.component_strategy_id
    AND right_series.condition_id IS NOT DISTINCT FROM b.component_condition_id
    AND (b.component_variant_id IS NULL OR right_series.variant_id=b.component_variant_id)
  JOIN strategy_monthly_return_correlation c
    ON c.series_a_id=LEAST(left_series.series_id,right_series.series_id)
    AND c.series_b_id=GREATEST(left_series.series_id,right_series.series_id)
  WHERE c.correlation IS NOT NULL AND c.abs_correlation IS NOT NULL
    AND c.common_month_count >= $2::int
    AND c.computed_at >= GREATEST(left_series.updated_at,right_series.updated_at)
`;

async function portfolioComponentCorrelationsByStrategy(client, componentsByStrategy, limit) {
  const ids = [...componentsByStrategy.keys()];
  if (!ids.length) return new Map();
  // Compact cards read only stored aggregates. They do not load pair lists,
  // calculate Pearson correlations, or queue any evidence work.
  const sql = limit === 0
    ? `SELECT portfolio_strategy_id, COUNT(*)::int AS count,
        MAX(abs_correlation) AS max_abs_correlation,
        AVG(abs_correlation) AS average_abs_correlation
       FROM (${portfolioComponentCorrelationSql}) pairs GROUP BY portfolio_strategy_id`
    : `${portfolioComponentCorrelationSql}
       ORDER BY a.portfolio_strategy_id, c.abs_correlation DESC, c.common_month_count DESC,
                a.component_strategy_id, b.component_strategy_id`;
  const result = await client.query(sql, [ids, portfolioRebalancePolicy.min_common_month_count]);
  const rowsByStrategy = new Map(ids.map((id) => [id, []]));
  for (const row of result.rows) {
    rowsByStrategy.get(row.portfolio_strategy_id)?.push(row);
  }
  return new Map(ids.map((id) => {
    const rows = rowsByStrategy.get(id);
    const summary = rows[0];
    const average = numberOrNull(summary?.average_abs_correlation);
    const payload = limit === 0 ? {
      available: false,
      count: numberOrNull(summary?.count) || 0,
      max_abs_correlation: numberOrNull(summary?.max_abs_correlation),
      average_abs_correlation: average === null ? null : Number(average.toFixed(6)),
      top: []
    } : correlationPayload(rows, limit);
    const componentCount = new Set((componentsByStrategy.get(id) || []).map((component) => component.result_key || component.strategy_id)).size;
    const expectedPairs = componentCount * (componentCount - 1) / 2;
    payload.available = expectedPairs > 0 && payload.count === expectedPairs;
    return [id, payload];
  }));
}

function correlationPayload(rows, limit) {
  const normalized = rows.map((row) => ({
    ...(row.component_strategy_id ? {
      component_strategy_id: row.component_strategy_id,
      component_strategy_name: row.component_strategy_name,
      component_display_name: [row.component_strategy_name || row.component_strategy_id,row.component_symbol,row.component_timeframe].filter(Boolean).join("_"),
      component_symbol: row.component_symbol || null,
      component_timeframe: row.component_timeframe || null
    } : {}),
    peer_strategy_id: row.peer_strategy_id,
    peer_condition_id:row.peer_condition_id || null,
    peer_result_key:assetResultKey(row.peer_strategy_id,row.peer_condition_id),
    ...(row.component_strategy_id ? {component_condition_id:row.component_condition_id || null,component_result_key:assetResultKey(row.component_strategy_id,row.component_condition_id)} : {}),
    peer_strategy_name: row.peer_strategy_name,
    peer_display_name: [row.peer_strategy_name || row.peer_strategy_id,row.peer_symbol,row.peer_timeframe].filter(Boolean).join("_"),
    peer_symbol: row.peer_symbol || null,
    peer_timeframe: row.peer_timeframe || null,
    peer_status: row.peer_status,
    method: row.method,
    common_month_count: numberOrNull(row.common_month_count),
    correlation: numberOrNull(row.correlation),
    abs_correlation: numberOrNull(row.abs_correlation),
    overlap_start_month: row.overlap_start_month ? datePart(row.overlap_start_month) : null,
    overlap_end_month: row.overlap_end_month ? datePart(row.overlap_end_month) : null,
    computed_at: normalizeIsoUtc(row.computed_at, null)
  }));
  const absValues = normalized.map((row) => row.abs_correlation).filter((value) => value !== null);
  return {
    available: normalized.length > 0,
    count: normalized.length,
    max_abs_correlation: absValues.length ? Math.max(...absValues) : null,
    average_abs_correlation: absValues.length ? Number((absValues.reduce((sum, value) => sum + value, 0) / absValues.length).toFixed(6)) : null,
    top: normalized.slice(0, limit)
  };
}

async function recomputePortfolioMonthlyReturnCorrelations(client, strategyId) {
  return recomputeResultCorrelations(client,strategyId,monthlyReturnCorrelation,
    ["candidate","rejected"],portfolioCorrelationExcludedFamily);
}

function monthlyReturnCorrelation(left, right) {
  const leftMap = monthlyReturnMap(left);
  const rightMap = monthlyReturnMap(right);
  const months = [...leftMap.keys()].filter((month) => rightMap.has(month)).sort();
  const pairs = months
    .map((month) => [month, leftMap.get(month), rightMap.get(month)])
    .filter(([, a, b]) => Number.isFinite(a) && Number.isFinite(b));
  if (pairs.length < 2) return null;
  const xs = pairs.map(([, value]) => value);
  const ys = pairs.map(([, , value]) => value);
  const pairMonths = pairs.map(([month]) => month);
  const correlation = pearsonCorrelation(xs, ys);
  if (correlation === null) return null;
  return {
    common_month_count: pairs.length,
    correlation,
    overlap_start_month: pairMonths[0],
    overlap_end_month: pairMonths[pairMonths.length - 1]
  };
}

function monthlyReturnMap(value) {
  const rows = Array.isArray(value) ? value : [];
  const map = new Map();
  for (const row of rows) {
    const normalized = normalizeMonthlyReturn(row);
    if (normalized?.month && normalized.return !== null && normalized.return !== undefined) {
      map.set(normalized.month, normalized.return);
    }
  }
  return map;
}

function pearsonCorrelation(xs, ys) {
  if (xs.length !== ys.length || xs.length < 2) return null;
  const meanX = xs.reduce((sum, value) => sum + value, 0) / xs.length;
  const meanY = ys.reduce((sum, value) => sum + value, 0) / ys.length;
  let numerator = 0;
  let denomX = 0;
  let denomY = 0;
  for (let index = 0; index < xs.length; index += 1) {
    const dx = xs[index] - meanX;
    const dy = ys[index] - meanY;
    numerator += dx * dy;
    denomX += dx * dx;
    denomY += dy * dy;
  }
  const denominator = Math.sqrt(denomX * denomY);
  if (!denominator) return null;
  return Number((numerator / denominator).toFixed(6));
}

function strategyReportCoverage(row, fromDate, toDate) {
  const runFrom = row.run_from_date ? datePart(row.run_from_date) : null;
  const runTo = row.run_to_date ? datePart(row.run_to_date) : null;
  return {
    requested_from: fromDate,
    requested_to: toDate,
    run_from: runFrom,
    run_to: runTo,
    covers_requested_window: Boolean(runFrom && runTo && runFrom <= fromDate && runTo >= toDate)
  };
}

function edgeFactorForValues(recentProfitFactor, longTermProfitFactor, updatedAt = null) {
  const recent = numberOrNull(recentProfitFactor);
  const longTerm = numberOrNull(longTermProfitFactor);
  if (recent === null || longTerm === null || longTerm <= 0) {
    return {
      recent_window_months: 3,
      long_term_window_months: 12,
      recent_profit_factor: recent,
      long_term_profit_factor: longTerm,
      value: null,
      status: "unavailable",
      updated_at: normalizeIsoUtc(updatedAt, null)
    };
  }
  return {
    recent_window_months: 3,
    long_term_window_months: 12,
    recent_profit_factor: recent,
    long_term_profit_factor: longTerm,
    value: Number((recent / longTerm).toFixed(6)),
    status: "available",
    updated_at: normalizeIsoUtc(updatedAt, null)
  };
}

function edgeFactorPayload(row) {
  return edgeFactorForValues(row.recent_3m_profit_factor, row.recent_12m_profit_factor, row.weekly_snapshot_created_at);
}

function sourceArtifactPayload(row) {
  const uri=row.mq5_artifact_uri || (row.condition_id ? row.variant_mq5_cos_uri : null);
  if (!uri) return null;
  return {
    artifact_id: row.mq5_artifact_id || null,
    artifact_kind: row.mq5_artifact_kind || "mq5_source",
    uri,
    sha256: row.result_source_sha256 || row.mq5_artifact_sha256 || null,
    temporary: row.mq5_artifact_temporary === null || row.mq5_artifact_temporary === undefined ? null : Boolean(row.mq5_artifact_temporary),
    created_at: normalizeIsoUtc(row.mq5_artifact_created_at, null)
  };
}

function canonicalMq5CosUri(row) {
  return row.mq5_artifact_uri || row.variant_mq5_cos_uri || row.mq5_cos_uri || "";
}

function localStrategySourcePath(strategyId, variantId) {
  if (!strategyId || !variantId) return "";
  return join(localWorkRoot, "strategies", strategyId, variantId, "source.mq5");
}

async function ensureLocalMq5SourceForRefresh({ strategy_id, variant_id, condition_id, mq5_cos_uri, source_sha256 }) {
  const sourcePath = condition_id ? conditionArtifactPaths(localWorkRoot,strategy_id,variant_id,condition_id,source_sha256).source : localStrategySourcePath(strategy_id, variant_id);
  if (!sourcePath) return { ok: false, reason: "strategy_id_and_variant_id_required" };
  if (existsSync(sourcePath) && (!source_sha256 || sha256Text(readFileSync(sourcePath,"utf8"))===source_sha256)) return { ok: true, source_path: sourcePath, hydrated: false };
  if (!mq5_cos_uri) return { ok: false, source_path: sourcePath, reason: "missing_mq5_cos_uri" };
  const source = await downloadTextFromCosUri(mq5_cos_uri);
  if (!String(source || "").trim()) return { ok: false, source_path: sourcePath, reason: "empty_mq5_cos_source" };
  if (source_sha256 && sha256Text(source)!==source_sha256) throw controlConflict("Asset refresh source hash mismatch.");
  ensureDir(dirname(sourcePath));
  writeFileSync(sourcePath, source.endsWith("\n") ? source : `${source}\n`, "utf8");
  return { ok: true, source_path: sourcePath, hydrated: true };
}

function edgeSnapshotState(row, maxAgeDays) {
  const edge = edgeFactorForValues(row.recent_3m_profit_factor, row.recent_12m_profit_factor, row.weekly_snapshot_created_at);
  if (edge.status !== "available") return { needs_refresh: true, reason: "missing_edge_factor_snapshot", edge_factor: edge };
  const updatedMs = Date.parse(edge.updated_at || "");
  const maxAgeMs = Math.max(1, Number(maxAgeDays) || 35) * 24 * 60 * 60 * 1000;
  if (!Number.isFinite(updatedMs) || Date.now() - updatedMs > maxAgeMs) {
    return { needs_refresh: true, reason: "stale_edge_factor_snapshot", edge_factor: edge };
  }
  return { needs_refresh: false, reason: "edge_factor_snapshot_current", edge_factor: edge };
}

function refreshSymbolForCandidate(candidate) {
  if (String(candidate.strategy_family || "").toLowerCase() === "portfolio_ea") return "BTCUSD";
  const symbol = String(candidate.symbol || "").toUpperCase().trim();
  return symbol && symbol !== "PORTFOLIO" ? symbol : "";
}

function refreshTimeframeForCandidate(candidate) {
  if (String(candidate.strategy_family || "").toLowerCase() === "portfolio_ea") return "M5";
  const timeframe = String(candidate.timeframe || "").toUpperCase().trim();
  return timeframe && timeframe !== "MULTI" ? timeframe : "";
}

async function scheduleEdgeFactorBackfills(galleryRows, componentCandidates, options) {
  if (!options.autoQueueEdgeBackfill) {
    return { enabled: false, scheduled_count: 0, skipped_count: 0, actions: [] };
  }
  const maxQueue = Math.max(0, Number(options.edgeBackfillLimit) || 0);
  if (maxQueue <= 0) return { enabled: true, scheduled_count: 0, skipped_count: 0, actions: [], reason: "limit_zero" };
  const maxAgeDays = Math.max(1, Number(options.edgeBackfillMaxAgeDays) || 35);
  const cooldownHours = Math.max(0, Number(options.edgeBackfillCooldownHours) || 12);
  const candidates = [];
  for (const row of galleryRows || []) {
    candidates.push({
      strategy_id: row.strategy_id,
      condition_id:row.condition_id || null,
      source_sha256:row.mq5_artifact_sha256 || null,
      variant_id: row.variant_id,
      strategy_name: row.strategy_name,
      status: row.status,
      strategy_family: row.strategy_family,
      symbol: row.symbol,
      timeframe: row.timeframe,
      mq5_cos_uri: canonicalMq5CosUri(row),
      recent_3m_profit_factor: row.recent_3m_profit_factor,
      recent_12m_profit_factor: row.recent_12m_profit_factor,
      weekly_snapshot_created_at: row.weekly_snapshot_created_at,
      refresh_scope: "gallery_row"
    });
  }
  candidates.push(...(componentCandidates || []));

  const seen = new Set();
  const actions = [];
  let skippedCount = 0;
  for (const candidate of candidates) {
    if (actions.length >= maxQueue) {
      skippedCount += 1;
      continue;
    }
    const key = `${candidate.strategy_id}|${candidate.variant_id}`;
    if (!candidate.strategy_id || !candidate.variant_id || seen.has(key)) {
      skippedCount += 1;
      continue;
    }
    seen.add(key);
    const state = edgeSnapshotState(candidate, maxAgeDays);
    if (!state.needs_refresh) {
      skippedCount += 1;
      continue;
    }
    const symbol = refreshSymbolForCandidate(candidate);
    const timeframe = refreshTimeframeForCandidate(candidate);
    if (!symbol || !timeframe) {
      actions.push({ scheduled: false, strategy_id: candidate.strategy_id, variant_id: candidate.variant_id, reason: "missing_symbol_or_timeframe" });
      continue;
    }
    let source = null;
    try {
      source = await ensureLocalMq5SourceForRefresh(candidate);
    } catch (error) {
      actions.push({
        scheduled: false,
        strategy_id: candidate.strategy_id,
        variant_id: candidate.variant_id,
        reason: "source_hydration_failed",
        message: sanitizeText(error instanceof Error ? error.message : String(error))
      });
      continue;
    }
    if (!source.ok) {
      actions.push({ scheduled: false, strategy_id: candidate.strategy_id, variant_id: candidate.variant_id, reason: source.reason });
      continue;
    }
    const queued = enqueuePortfolioEvidenceRefresh({
      strategyId: candidate.strategy_id,
      variantId: candidate.variant_id,
      conditionId:candidate.condition_id || null,
      sourceSha256:candidate.source_sha256 || "",
      strategyName: candidate.strategy_name,
      status: candidate.status,
      symbol,
      timeframe,
      sourcePath: source.source_path,
      mq5CosUri: candidate.mq5_cos_uri,
      triggeredBy: "edge_factor_backfill",
      reason: `${state.reason}: weekly_metric_snapshot needs recent_3m_profit_factor and recent_12m_profit_factor for EdgeFactor.`,
      priority: "low",
      requestedBy: "performance_gallery_auto_backfill",
      dedupeRecentHours: cooldownHours
    });
    actions.push({
      ...queued,
      strategy_id: candidate.strategy_id,
      variant_id: candidate.variant_id,
      refresh_scope: candidate.refresh_scope,
      edge_snapshot_reason: state.reason,
      source_hydrated_from_cos: Boolean(source.hydrated)
    });
  }
  return {
    enabled: true,
    max_age_days: maxAgeDays,
    cooldown_hours: cooldownHours,
    limit: maxQueue,
    scheduled_count: actions.filter((action) => action.scheduled).length,
    skipped_count: skippedCount + actions.filter((action) => action.scheduled === false).length,
    actions
  };
}

function portfolioComponentPayload(row) {
  const settings = jsonObjectValue(row.settings_json || {});
  const rebalance = jsonObjectValue(settings.rebalance || {});
  const liveEdgeFactor = edgeFactorForValues(
    row.recent_3m_profit_factor,
    row.recent_12m_profit_factor,
    row.weekly_snapshot_created_at
  );
  const selectionRank = numberOrNull(rebalance.selection_rank);
  const selectionEdgeFactor = numberOrNull(rebalance.edge_factor);
  const selectionRobustFactor = numberOrNull(rebalance.robust_factor);
  return {
    portfolio_component_id: row.portfolio_component_id,
    portfolio_strategy_id: row.portfolio_strategy_id,
    portfolio_variant_id: row.portfolio_variant_id,
    strategy_id: row.component_strategy_id,
    variant_id: row.component_variant_id,
    condition_id:row.component_condition_id || null,
    component_condition_id:row.component_condition_id || null,
    result_key:assetResultKey(row.component_strategy_id,row.component_condition_id),
    component_strategy_id: row.component_strategy_id,
    component_variant_id: row.component_variant_id,
    strategy_name: row.component_strategy_name || row.strategy_name || row.component_strategy_id,
    display_name: [row.component_strategy_name || row.strategy_name || row.component_strategy_id,row.symbol,row.timeframe].filter(Boolean).join("_"),
    status: row.component_status || null,
    slot_name: row.slot_name,
    display_order: numberOrNull(row.display_order),
    rank: selectionRank,
    selection_rank: selectionRank,
    asset: row.symbol || null,
    symbol: row.symbol || null,
    timeframe: row.timeframe || null,
    risk_percent: numberOrNull(row.risk_stop_fraction) === null ? null : numberOrNull(row.risk_stop_fraction) * 100.0,
    risk_stop_fraction: numberOrNull(row.risk_stop_fraction),
    strategy_comment: row.strategy_comment || null,
    enabled: Boolean(row.enabled),
    edge_factor: liveEdgeFactor,
    edge_factor_value: liveEdgeFactor.value,
    edge_factor_at_rebalance: selectionEdgeFactor,
    robust_factor: selectionRobustFactor,
    robust_factor_at_rebalance: selectionRobustFactor,
    selection_snapshot: Object.keys(rebalance).length
      ? compactObject({
          action_id: rebalance.action_id || null,
          selected_at: normalizeIsoUtc(rebalance.selected_at, null),
          rank: selectionRank,
          ranking_metric: rebalance.ranking_metric || null,
          edge_factor: selectionEdgeFactor,
          robust_factor: selectionRobustFactor,
          selection_metric: rebalance.selection_metric || null,
          average_pairwise_correlation: numberOrNull(rebalance.average_pairwise_correlation),
          average_pairwise_absolute_correlation: numberOrNull(rebalance.average_pairwise_absolute_correlation),
          maximum_pairwise_absolute_correlation: numberOrNull(rebalance.maximum_pairwise_absolute_correlation),
          minimum_common_month_count: numberOrNull(rebalance.minimum_common_month_count)
        })
      : null
  };
}

const portfolioComponentsSql = `
  SELECT
    pec.portfolio_component_id,
    pec.portfolio_strategy_id,
    pec.portfolio_variant_id,
    pec.component_strategy_id,
    pec.component_variant_id, pec.component_condition_id,
    pec.display_order,
    pec.slot_name,
    pec.strategy_name,
    pec.symbol,
    pec.timeframe,
    pec.risk_stop_fraction,
    pec.strategy_comment,
    pec.enabled,
    pec.settings_json,
    s.name AS component_strategy_name,
    COALESCE(selected.result_status,s.current_status) AS component_status,
    selected.final_mq5_sha256 AS component_source_sha256,
    COALESCE(NULLIF(selected.final_mq5_cos_uri,''),NULLIF(sv.mq5_cos_uri,''),NULLIF(source_artifact.uri,'')) AS component_mq5_cos_uri,
    wms.recent_3m_profit_factor,
    wms.recent_12m_profit_factor,
    wms.created_at AS weekly_snapshot_created_at
  FROM portfolio_ea_component pec
  JOIN strategy portfolio
    ON portfolio.strategy_id = pec.portfolio_strategy_id
   AND portfolio.current_variant_id = pec.portfolio_variant_id
  LEFT JOIN strategy s ON s.strategy_id = pec.component_strategy_id
  LEFT JOIN strategy_condition selected ON selected.condition_id=pec.component_condition_id
  LEFT JOIN LATERAL (
    SELECT v.*
    FROM strategy_variant v
    WHERE v.strategy_id = pec.component_strategy_id
      AND (pec.component_variant_id IS NULL OR v.variant_id = pec.component_variant_id)
    ORDER BY (v.variant_id = pec.component_variant_id) DESC NULLS LAST, v.created_at DESC
    LIMIT 1
  ) sv ON true
  LEFT JOIN LATERAL (
    SELECT a.*
    FROM artifact a
    WHERE a.strategy_id = pec.component_strategy_id
      AND (pec.component_variant_id IS NULL OR a.variant_id = pec.component_variant_id)
      AND a.kind = 'mq5_source'
    ORDER BY a.created_at DESC
    LIMIT 1
  ) source_artifact ON true
  LEFT JOIN LATERAL (
    SELECT w.*
    FROM weekly_metric_snapshot w
    WHERE w.strategy_id = pec.component_strategy_id AND w.condition_id IS NOT DISTINCT FROM pec.component_condition_id
      AND (pec.component_variant_id IS NULL OR w.variant_id = pec.component_variant_id)
    ORDER BY w.created_at DESC
    LIMIT 1
  ) wms ON true
  WHERE pec.portfolio_strategy_id = ANY($1::text[])
  ORDER BY
    pec.portfolio_strategy_id,
    CASE
      WHEN wms.recent_3m_profit_factor IS NULL OR wms.recent_12m_profit_factor IS NULL OR wms.recent_12m_profit_factor <= 0 THEN NULL
      ELSE wms.recent_3m_profit_factor / wms.recent_12m_profit_factor
    END DESC NULLS LAST,
    pec.display_order ASC
`;

const compactPortfolioComponentsSql = `
  SELECT pec.portfolio_strategy_id, pec.portfolio_variant_id,
    pec.component_strategy_id, pec.component_variant_id, pec.component_condition_id,
    pec.display_order, pec.slot_name
  FROM portfolio_ea_component pec
  JOIN strategy portfolio
    ON portfolio.strategy_id = pec.portfolio_strategy_id
   AND portfolio.current_variant_id = pec.portfolio_variant_id
  WHERE pec.portfolio_strategy_id = ANY($1::text[])
  ORDER BY pec.portfolio_strategy_id, pec.display_order, pec.component_strategy_id
`;

async function portfolioComponentsByStrategy(client, portfolioStrategyIds, { compact = false } = {}) {
  const ids = [...new Set((portfolioStrategyIds || []).map((id) => String(id || "").trim()).filter(Boolean))];
  const byStrategy = new Map(ids.map((id) => [id, []]));
  const refreshCandidates = [];
  if (!ids.length) return { byStrategy, refreshCandidates };
  try {
    const result = await client.query(compact ? compactPortfolioComponentsSql : portfolioComponentsSql, [ids]);
    for (const row of result.rows) {
      const list = byStrategy.get(row.portfolio_strategy_id) || [];
      list.push(compact ? {
        strategy_id: row.component_strategy_id,
        variant_id: row.component_variant_id,
        condition_id:row.component_condition_id || null,
        component_condition_id:row.component_condition_id || null,
        result_key:assetResultKey(row.component_strategy_id,row.component_condition_id),
        component_strategy_id: row.component_strategy_id,
        component_variant_id: row.component_variant_id,
        portfolio_variant_id: row.portfolio_variant_id,
        slot_name: row.slot_name,
        display_order: numberOrNull(row.display_order)
      } : portfolioComponentPayload(row));
      byStrategy.set(row.portfolio_strategy_id, list);
      if (compact) continue;
      refreshCandidates.push({
        strategy_id: row.component_strategy_id,
        variant_id: row.component_variant_id,
        condition_id:row.component_condition_id || null,
        component_condition_id:row.component_condition_id || null,
        result_key:assetResultKey(row.component_strategy_id,row.component_condition_id),
        strategy_name: row.component_strategy_name || row.strategy_name || row.component_strategy_id,
        status: row.component_status,
        strategy_family: null,
        symbol: row.symbol,
        timeframe: row.timeframe,
        mq5_cos_uri: row.component_mq5_cos_uri,
        source_sha256:row.component_source_sha256 || null,
        recent_3m_profit_factor: row.recent_3m_profit_factor,
        recent_12m_profit_factor: row.recent_12m_profit_factor,
        weekly_snapshot_created_at: row.weekly_snapshot_created_at,
        refresh_scope: "portfolio_component"
      });
    }
  } catch (error) {
    if (error?.code !== "42P01") throw error;
  }
  return { byStrategy, refreshCandidates };
}

function latestPortfolioRebalancePayload(row) {
  if (!row.latest_rebalance_state) return null;
  const payload = jsonObjectValue(row.latest_rebalance_payload_json || {});
  return compactObject({
    state: row.latest_rebalance_state,
    status: payload.job_status || row.latest_rebalance_status || null,
    action_id: payload.action_id || `legacy_rebalance_${row.latest_rebalance_event_id}`,
    evidence_state: payload.action_id ? "recorded" : "legacy_incomplete",
    previous_variant_id: payload.previous_variant_id || null,
    target_variant_id: payload.target_variant_id || null,
    requested_at: payload.requested_at || null,
    completed_at: payload.completed_at || null,
    recorded_at: normalizeIsoUtc(row.latest_rebalance_created_at, null),
    canonical_state: payload.canonical_state || null,
    change_set: payload.change_set || null,
    selection: payload.selection || null,
    artifact: payload.artifact || null
  });
}

async function strategyPerformanceGalleryRow(row, options, correlationsByStrategy, portfolioComponentsById, portfolioCorrelationsById) {
  const equityCurve = options.includeEquity
    ? await localEquityCurveForRow(row, options)
    : {
        available: null,
        source: "not_loaded",
        source_uri: row.equity_curve_uri || null,
        point_count: 0,
        returned_point_count: 0,
        downsampled: false,
        points: []
      };
  const monthlyReturns = monthlyReturnsForRow(row, options);
  const isPortfolioEa = isPortfolioEaStrategy(row);
  const rankedPortfolioComponents = portfolioComponentsById.get(row.strategy_id) || [];
  const canonicalPortfolioComponents = [...rankedPortfolioComponents]
    .sort((left, right) => (numberOrNull(left.display_order) ?? Number.MAX_SAFE_INTEGER)
      - (numberOrNull(right.display_order) ?? Number.MAX_SAFE_INTEGER));
  return {
    strategy_id: row.strategy_id,
    condition_id: isPortfolioEa ? null : row.condition_id || null,
    source_sha256: row.result_source_sha256 || row.mq5_artifact_sha256 || null,
    result_key: assetResultKey(row.strategy_id,isPortfolioEa ? null : row.condition_id),
    idea_name: row.idea_name || row.strategy_name,
    display_name: isPortfolioEa ? row.strategy_name : [row.idea_name || row.strategy_name,row.symbol,row.timeframe].filter(Boolean).join("_"),
    strategy_name: row.strategy_name,
    status: row.status,
    strategy_family: row.strategy_family,
    is_portfolio_ea: isPortfolioEa,
    variant_id: row.variant_id,
    variant_name: row.variant_name,
    symbol: row.symbol,
    timeframe: row.timeframe,
    market: row.market,
    summary: strategyDisplaySummary(row),
    rule_summary: row.rule_summary,
    logic_summary: row.logic_summary,
    human_notes: row.human_notes,
    updated_at: normalizeIsoUtc(row.updated_at, null),
    report: {
      run_id: row.run_id,
      run_type: row.run_type,
      status: row.run_status,
      model: row.run_model,
      created_at: normalizeIsoUtc(row.run_created_at, null),
      completed_at: normalizeIsoUtc(row.run_completed_at, null),
      manifest_uri: row.report_manifest_uri || null,
      equity_curve_uri: row.equity_curve_uri || null,
      coverage: strategyReportCoverage(row, options.fromDate, options.toDate)
    },
    condition: strategyConditionPayload(row),
    source_artifact: sourceArtifactPayload(row),
    metrics: galleryMetrics(row),
    edge_factor: edgeFactorPayload(row),
    equity_curve: equityCurve,
    monthly_returns: monthlyReturns,
    correlation: isPortfolioEa
      ? portfolioCorrelationsById.get(row.strategy_id) || correlationPayload([], 0)
      : correlationPayload(correlationsByStrategy.get(assetResultKey(row.strategy_id,row.condition_id)) || [], options.correlationLimit),
    portfolio: isPortfolioEa
      ? {
          portfolio_variant_id: row.variant_id,
          component_count: canonicalPortfolioComponents.length,
          components: canonicalPortfolioComponents,
          components_ranked_by_edge: options.compactCards ? [] : rankedPortfolioComponents,
          latest_rebalance: latestPortfolioRebalancePayload(row)
        }
      : null
  };
}

function strategyConditionPayload(row) {
  const status = row.condition_status || null;
  const failureControl = jsonObjectValue(row.final_reoptimization_failure_control || {});
  const forwardControl = jsonObjectValue(row.forward_test_failure_control || {});
  const forwardSourceReviewRequired = forwardControl.operator_source_review_required === true ||
    String(forwardControl.operator_source_review_required || "").toLowerCase() === "true";
  const operatorSourceReviewRequired = failureControl.operator_source_review_required === true ||
    String(failureControl.operator_source_review_required || "").toLowerCase() === "true";
  const terminalErrorReported = failureControl.terminal === true ||
    String(failureControl.terminal || "").toLowerCase() === "true";
  let agentHandlingState = null;
  if (row.research_blocked_reason) agentHandlingState = "operator_source_review_required";
  else if (status === "rejected" && terminalErrorReported) agentHandlingState = "terminal_error_reported";
  else if (status === "forward_passed" && operatorSourceReviewRequired) agentHandlingState = "operator_source_review_required";
  else if (status === "optimized_passed" && forwardSourceReviewRequired) agentHandlingState = "operator_source_review_required";
  else if (status === "forward_passed") agentHandlingState = "agent_final_reoptimization_pending";
  else if (status === "broad_approved" || status === "optimized_passed") agentHandlingState = "agent_pipeline_pending";
  else if (status === "stored_for_review") agentHandlingState = "operator_review_ready";
  return {
    condition_id: row.condition_id,
    variant_id: row.condition_variant_id || null,
    status,
    agent_handling_state: agentHandlingState,
    research_blocked_reason: row.research_blocked_reason || null,
    forward_test: compactObject({
      retry_after: normalizeIsoUtc(forwardControl.retry_after, null),
      failure_count: numberOrNull(forwardControl.failure_count),
      operator_source_review_required: forwardSourceReviewRequired,
      last_error_summary: forwardControl.last_error ? sanitizeText(forwardControl.last_error).slice(0, 500) : null
    }),
    final_reoptimization: compactObject({
      retry_after: normalizeIsoUtc(failureControl.retry_after, null),
      failure_count: numberOrNull(failureControl.failure_count),
      source_failure: failureControl.source_failure === true || String(failureControl.source_failure || "").toLowerCase() === "true",
      operator_source_review_required: operatorSourceReviewRequired,
      terminal_error_reported: terminalErrorReported,
      source_review_strategy: failureControl.source_review_strategy || null,
      last_error_summary: failureControl.last_error ? sanitizeText(failureControl.last_error).slice(0, 500) : null
    })
  };
}

const researchHistoryStages = [
  "generation",
  "duplicate_alpha",
  "validation",
  "compile",
  "broad_characterization",
  "optimization",
  "forward_selection",
  "forward_test",
  "final_reoptimization",
  "review_storage",
  "manual_review",
  "weekly_monitoring",
  "refinement",
  "lifecycle_status"
];

const researchStageLabels = {
  generation: "Generation",
  duplicate_alpha: "Duplicate alpha",
  validation: "Validation",
  compile: "Compile",
  broad_characterization: "Broad characterization",
  optimization: "In-sample optimization",
  forward_selection: "Forward selection",
  forward_test: "Forward test",
  final_reoptimization: "Final re-optimization",
  review_storage: "Review storage",
  manual_review: "Manual review",
  weekly_monitoring: "Weekly monitoring",
  refinement: "Near-miss refinement",
  lifecycle_status: "Lifecycle status"
};

function jsonObjectValue(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

function jsonArrayValue(value) {
  return Array.isArray(value) ? value : [];
}

function hasJsonEvidence(value) {
  if (!value) return false;
  if (Array.isArray(value)) return value.length > 0;
  if (typeof value === "object") return Object.keys(value).length > 0;
  return String(value).trim().length > 0;
}

function strategyResearchOptions(query) {
  return {
    variantId: String(query.get("variant_id") || query.get("variant") || "").trim() || null,
    eventLimit: queryInt(query, "event_limit", 350, 1, 1000),
    runLimit: queryInt(query, "run_limit", 200, 1, 500),
    conditionLimit: queryInt(query, "condition_limit", 100, 1, 500),
    artifactLimit: queryInt(query, "artifact_limit", 100, 1, 500),
    evidenceLimit: queryInt(query, "evidence_limit", 100, 1, 500),
    timelineLimit: queryInt(query, "timeline_limit", 350, 1, 1000)
  };
}

function stageFromRunType(runType) {
  const value = String(runType || "");
  if (value === "broad_characterization") return "broad_characterization";
  if (value === "optimization") return "optimization";
  if (value === "forward_test") return "forward_test";
  if (value === "final_reoptimization") return "final_reoptimization";
  if (value === "weekly_refresh") return "weekly_monitoring";
  return "lifecycle_status";
}

function stageFromReason(reason) {
  const value = String(reason || "").toLowerCase();
  if (/duplicate/.test(value)) return "duplicate_alpha";
  if (/validat/.test(value)) return "validation";
  if (/compile|metaeditor|ex5/.test(value)) return "compile";
  if (/broad characterization|missing core metrics/.test(value)) return "broad_characterization";
  if (/forward selection/.test(value)) return "forward_selection";
  if (/forward test/.test(value)) return "forward_test";
  if (/final re-?optimization|full-window|stored for review/.test(value)) return "final_reoptimization";
  if (/in-sample|optimization|optimi[sz]ed/.test(value)) return "optimization";
  if (/manual|operator|human/.test(value)) return "manual_review";
  return null;
}

function stageFromEvent(row) {
  const state = String(row?.state || "").toLowerCase();
  const payload = jsonObjectValue(row?.payload_json || row?.payload || {});
  const conditionStatus = String(payload.new_status || payload.condition_status || payload.outcome || payload.broad_outcome || "").toLowerCase();
  const reasonStage = stageFromReason(eventReason(row));
  if (/strategy\.(record_condition|update_condition)/.test(state)) {
    if (conditionStatus === "broad_approved" || conditionStatus === "broad_candidate") return "broad_characterization";
    if (conditionStatus === "optimized_passed") return "optimization";
    if (conditionStatus === "forward_passed") return "forward_test";
    if (conditionStatus === "stored_for_review") return "final_reoptimization";
    if (conditionStatus === "rejected") return reasonStage || "broad_characterization";
  }
  if (/operator\.manual_strategy_upload/.test(state)) return "manual_review";
  if (/operator\.strategy_status/.test(state)) return "manual_review";
  if (/strategy\.update_status/.test(state)) return reasonStage || "lifecycle_status";
  if (/review_bundle|write_mq5/.test(state)) return "review_storage";
  if (/weekly_refresh|monitor/.test(state)) return "weekly_monitoring";
  if (/refinement/.test(state)) return "refinement";
  if (/duplicate_alpha/.test(state)) return "duplicate_alpha";
  if (/validation/.test(state)) return "validation";
  if (/compile/.test(state)) return "compile";
  if (/metrics_gate|broad_characterization/.test(state)) return "broad_characterization";
  if (/forward_selection/.test(state)) return "forward_selection";
  if (/final_reoptimization/.test(state)) return "final_reoptimization";
  if (/forward_test/.test(state)) return "forward_test";
  if (/condition_optimization|optimization/.test(state)) return "optimization";
  if (/lifecycle/.test(state)) return reasonStage || "lifecycle_status";
  if (/(^|[._-])(candidate|cycle|research)([._-]|$)/.test(state)) return "generation";
  return reasonStage || "lifecycle_status";
}

function eventReason(row) {
  const payload = jsonObjectValue(row?.payload_json || row?.payload || {});
  const candidates = [
    payload.reason,
    payload.message,
    payload.error,
    payload.failure_reason,
    payload.rejection_reason,
    payload.refinement_reason,
    payload.evaluation?.reason,
    payload.diagnostics?.failure_reason,
    payload.diagnostics?.message,
    payload.duplicate?.reason
  ];
  const value = candidates.find((item) => String(item || "").trim());
  return value ? sanitizeText(value) : null;
}

function eventOutcome(row) {
  const payload = jsonObjectValue(row?.payload_json || row?.payload || {});
  const status = String(row?.status || "").toLowerCase();
  const outcome = String(payload.outcome || payload.broad_outcome || payload.strategy_status || payload.new_status || payload.condition_status || "").toLowerCase();
  if (status === "failed") return "failed";
  if (status === "skipped") return "skipped";
  if (outcome === "rejected" || outcome.endsWith("_rejected")) return "rejected";
  if (outcome.includes("passed") || outcome.includes("approved") || outcome === "stored_for_review" || outcome === "under_review") return "passed";
  if (status === "completed") return "completed";
  return status || "recorded";
}

function compactMetricSummary(metrics) {
  const clean = jsonObjectValue(metrics);
  const parts = [];
  if (clean.profit_factor !== null && clean.profit_factor !== undefined) parts.push(`PF ${formatMetric(clean.profit_factor)}`);
  if (clean.trade_count !== null && clean.trade_count !== undefined) parts.push(`${clean.trade_count} trades`);
  if (clean.robust_factor !== null && clean.robust_factor !== undefined) parts.push(`RF ${formatMetric(clean.robust_factor)}`);
  if (clean.max_drawdown_percent !== null && clean.max_drawdown_percent !== undefined) parts.push(`DD ${formatMetric(clean.max_drawdown_percent)}%`);
  return parts.join(" / ");
}

function workflowEventMetrics(payload) {
  const evaluation = jsonObjectValue(payload.evaluation);
  const payloadMetrics = jsonObjectValue(payload.metrics);
  const evaluationMetrics = jsonObjectValue(evaluation.metrics);
  const snapshotMetrics = jsonObjectValue(payload.metric_snapshot?.metrics);
  return metricWindowPayload({
    profitFactor: payload.profit_factor ?? evaluation.profit_factor,
    tradeCount: payload.trade_count ?? evaluation.trade_count,
    robustFactor: payload.robust_factor ?? evaluation.robust_factor,
    metrics: hasJsonEvidence(payloadMetrics)
      ? payloadMetrics
      : hasJsonEvidence(evaluationMetrics)
        ? evaluationMetrics
        : snapshotMetrics
  });
}

function workflowEventMarket(payload) {
  return [payload.asset || payload.symbol, payload.timeframe]
    .map((value) => String(value || "").trim())
    .filter(Boolean)
    .join(" ");
}

function workflowEventSummary(row) {
  const payload = jsonObjectValue(row?.payload_json || row?.payload || {});
  const parts = [];
  const market = workflowEventMarket(payload);
  if (market) parts.push(market);
  if (payload.condition_id) parts.push(`condition ${payload.condition_id}`);
  if (payload.selected_condition_id) parts.push(`selected ${payload.selected_condition_id}`);
  const approvedScoutCount = Number(payload.approved_initial_scout_count);
  const approvedExpansionCount = Number(payload.approved_expansion_count);
  if (Number.isFinite(approvedScoutCount) || Number.isFinite(approvedExpansionCount)) {
    parts.push(`${Number.isFinite(approvedScoutCount) ? approvedScoutCount : 0} scout / ${Number.isFinite(approvedExpansionCount) ? approvedExpansionCount : 0} expansion approved`);
  }
  const metrics = workflowEventMetrics(payload);
  const metricsSummary = compactMetricSummary(metrics);
  if (metricsSummary) parts.push(metricsSummary);
  const fallback = firstNonEmptyString(payload.note, payload.summary, payload.detail);
  if (!parts.length && fallback) parts.push(fallback);
  return parts.length ? sanitizeText(parts.join(", ")) : null;
}

function eventReasonWithSummary(row) {
  return eventReason(row) || workflowEventSummary(row);
}

function workflowOutcomeLabel(row) {
  const outcome = String(row?.outcome || eventOutcome(row)).toLowerCase();
  const status = String(row?.status || "").toLowerCase();
  if (outcome === "passed") return "passed";
  if (outcome === "rejected") return "rejected";
  if (outcome === "failed" || status === "failed") return "failed";
  if (outcome === "skipped" || status === "skipped") return "skipped";
  if (status === "started" || status === "running") return "started";
  if (outcome === "completed" || status === "completed") return "completed";
  return outcome || status || "recorded";
}

function workflowEventTitle(row) {
  const payload = jsonObjectValue(row?.payload_json || row?.payload || {});
  if (payload.operation === "rebalance" || String(row?.state || "").includes("portfolio_ea.rebalance")) {
    const jobStatus = payload.job_status || row?.status || row?.outcome || "recorded";
    return `Portfolio rebalance ${String(jobStatus).trim().toLowerCase().replace(/[_-]+/g, " ")}`;
  }
  const stage = row?.stage || stageFromEvent(row);
  const label = researchStageLabels[stage] || humanizeIdentifier(row?.state || "workflow event");
  const suffix = workflowOutcomeLabel(row);
  const market = workflowEventMarket(payload);
  return `${label} ${suffix}${market ? ` (${market})` : ""}`;
}

function runTimelineTitle(row) {
  const label = researchStageLabels[row.stage] || humanizeIdentifier(row.run_type || "run");
  const status = String(row.status || "recorded").toLowerCase();
  const market = [row.symbol, row.timeframe].map((value) => String(value || "").trim()).filter(Boolean).join(" ");
  return `${label} ${status}${market ? ` (${market})` : ""}`;
}

function conditionStageMetricPayload(row, stage) {
  const field = {
    broad_characterization: {
      metrics: "broad_metrics_json",
      profitFactor: "broad_profit_factor",
      tradeCount: "broad_trade_count",
      robustFactor: "broad_robust_factor"
    },
    optimization: {
      metrics: "in_sample_metrics_json",
      profitFactor: "in_sample_profit_factor",
      tradeCount: "in_sample_trade_count",
      robustFactor: "in_sample_robust_factor"
    },
    forward_test: {
      metrics: "forward_metrics_json",
      profitFactor: "forward_profit_factor",
      tradeCount: "forward_trade_count",
      robustFactor: "forward_robust_factor"
    },
    final_reoptimization: {
      metrics: "final_reoptimization_metrics_json"
    }
  }[stage];
  if (!field) return {};
  return metricWindowPayload({
    profitFactor: field.profitFactor ? row[field.profitFactor] : null,
    tradeCount: field.tradeCount ? row[field.tradeCount] : null,
    robustFactor: field.robustFactor ? row[field.robustFactor] : null,
    metrics: jsonObjectValue(row[field.metrics])
  });
}

function conditionStageTraits(row, stage) {
  const field = {
    broad_characterization: "broad_traits_json",
    optimization: "in_sample_traits_json",
    forward_test: "forward_traits_json"
  }[stage];
  return field ? jsonObjectValue(row[field]) : {};
}

function conditionStageHasEvidence(row, stage, metrics, traits) {
  if (hasJsonEvidence(metrics) || hasJsonEvidence(traits)) return true;
  if (stage === "optimization") {
    return hasJsonEvidence(row.optimized_parameters_json) || hasJsonEvidence(row.parameter_search_plan_json) || hasJsonEvidence(row.parameter_trait_curves_json);
  }
  if (stage === "forward_test") return hasJsonEvidence(row.final_parameters_json);
  if (stage === "final_reoptimization") return hasJsonEvidence(row.final_mq5_cos_uri) || hasJsonEvidence(row.final_file_name);
  return false;
}

function conditionStageStatus(row, stage, metrics, traits) {
  const evaluation = jsonObjectValue(traits.evaluation);
  if (typeof evaluation.passed === "boolean") return evaluation.passed ? "passed" : "rejected";
  const conditionStatus = String(row.status || "");
  if (stage === "broad_characterization") {
    if (["broad_approved", "optimized_passed", "forward_passed", "stored_for_review"].includes(conditionStatus)) return "passed";
    if (conditionStatus === "rejected" && conditionStageHasEvidence(row, stage, metrics, traits)) return "rejected";
  }
  if (stage === "optimization") {
    if (["optimized_passed", "forward_passed", "stored_for_review"].includes(conditionStatus)) return "passed";
    if (conditionStatus === "rejected" && conditionStageHasEvidence(row, stage, metrics, traits)) return "rejected";
  }
  if (stage === "forward_test") {
    if (["forward_passed", "stored_for_review"].includes(conditionStatus)) return "passed";
    if (conditionStatus === "rejected" && conditionStageHasEvidence(row, stage, metrics, traits)) return "rejected";
  }
  if (stage === "final_reoptimization") {
    if (conditionStatus === "stored_for_review") return "passed";
    if (conditionStatus === "rejected" && conditionStageHasEvidence(row, stage, metrics, traits)) return "rejected";
  }
  return conditionStageHasEvidence(row, stage, metrics, traits) ? "recorded" : "not_started";
}

function latestConditionEvent(events, conditionId, stage) {
  if (!conditionId) return null;
  return events.find((event) => (
    jsonObjectValue(event.payload_json).condition_id === conditionId &&
    stageFromEvent(event) === stage
  )) || null;
}

function conditionStagePayload(row, stage, events) {
  const metrics = conditionStageMetricPayload(row, stage);
  const traits = conditionStageTraits(row, stage);
  const evaluation = jsonObjectValue(traits.evaluation);
  const event = latestConditionEvent(events, row.condition_id, stage);
  const reason = sanitizeText(evaluation.reason || eventReasonWithSummary(event) || traits.reason || "");
  return compactObject({
    stage,
    label: researchStageLabels[stage],
    status: conditionStageStatus(row, stage, metrics, traits),
    reason: reason || null,
    metrics,
    thresholds: hasJsonEvidence(evaluation.thresholds) ? evaluation.thresholds : null,
    run_id: traits.run_id || jsonObjectValue(event?.payload_json).run_id || null,
    report_path: traits.report_path || null,
    trait_sheet_path: traits.trait_sheet_path || null,
    traits: hasJsonEvidence(traits) ? traits : null
  });
}

function conditionPrimaryReason(stages) {
  const orderedStages = ["final_reoptimization", "forward_test", "optimization", "broad_characterization"];
  for (const stage of orderedStages) {
    const item = stages?.[stage];
    if (item?.status === "rejected" && item.reason) return item.reason;
  }
  for (const stage of orderedStages) {
    const item = stages?.[stage];
    if (item?.reason) return item.reason;
  }
  return null;
}

function strategyResearchConditionPayload(row, events) {
  const stages = {
    broad_characterization: conditionStagePayload(row, "broad_characterization", events),
    optimization: conditionStagePayload(row, "optimization", events),
    forward_test: conditionStagePayload(row, "forward_test", events),
    final_reoptimization: conditionStagePayload(row, "final_reoptimization", events)
  };
  return {
    condition_id: row.condition_id,
    result_status:row.result_status || null,
    result_selected:Boolean(row.result_selected),
    research_blocked_reason:row.research_blocked_reason || null,
    strategy_id: row.strategy_id,
    variant_id: row.variant_id,
    asset: row.asset,
    timeframe: row.timeframe,
    status: row.status,
    reason: conditionPrimaryReason(stages),
    created_at: normalizeIsoUtc(row.created_at, null),
    updated_at: normalizeIsoUtc(row.updated_at, null),
    parameters: {
      default: jsonObjectValue(row.default_parameters_json),
      optimized: jsonObjectValue(row.optimized_parameters_json),
      final: jsonObjectValue(row.final_parameters_json),
      search_plan: jsonObjectValue(row.parameter_search_plan_json),
      trait_curves: jsonObjectValue(row.parameter_trait_curves_json)
    },
    filters: jsonArrayValue(row.filters_json),
    final_source: compactObject({
      mq5_cos_uri: row.final_mq5_cos_uri || null,
      mq5_sha256: row.final_mq5_sha256 || null,
      file_name: row.final_file_name || null
    }),
    stages
  };
}

function strategyResearchRunPayload(row) {
  const metrics = metricWindowPayload({
    profitFactor: row.profit_factor,
    tradeCount: row.trade_count,
    robustFactor: row.robust_factor,
    metrics: jsonObjectValue(row.metrics_json)
  });
  return {
    run_id: row.run_id,
    strategy_id: row.strategy_id,
    variant_id: row.variant_id,
    stage: stageFromRunType(row.run_type),
    run_type: row.run_type,
    status: row.status,
    failure_category: row.failure_category || null,
    symbol: row.symbol,
    timeframe: row.timeframe,
    window: {
      from: row.from_date ? datePart(row.from_date) : null,
      to: row.to_date ? datePart(row.to_date) : null
    },
    model: row.model,
    created_at: normalizeIsoUtc(row.created_at, null),
    completed_at: normalizeIsoUtc(row.completed_at, null),
    metric_snapshot: compactObject({
      metric_snapshot_id: row.metric_snapshot_id || null,
      window_label: row.window_label || null,
      metrics
    }),
    trait_sheet: compactObject({
      trait_sheet_id: row.trait_sheet_id || null,
      summary: row.trait_summary || null
    }),
    manifest: jsonObjectValue(row.manifest_json),
    artifacts: jsonArrayValue(row.artifacts)
  };
}

function strategyResearchWorkflowEventPayload(row) {
  return {
    event_id: row.event_id,
    strategy_id: row.strategy_id,
    variant_id: row.variant_id,
    stage: stageFromEvent(row),
    state: row.state,
    status: row.status,
    outcome: eventOutcome(row),
    reason: eventReasonWithSummary(row),
    condition_id: jsonObjectValue(row.payload_json).condition_id || null,
    run_id: jsonObjectValue(row.payload_json).run_id || null,
    payload: jsonObjectValue(row.payload_json),
    created_at: normalizeIsoUtc(row.created_at, null)
  };
}

function strategyResearchStatusPayload(row) {
  return {
    status_event_id: row.status_event_id,
    strategy_id: row.strategy_id,
    stage: stageFromReason(row.reason) || "lifecycle_status",
    old_status: row.old_status || null,
    new_status: row.new_status,
    reason: row.reason || null,
    approved_by: row.approved_by || null,
    created_at: normalizeIsoUtc(row.created_at, null)
  };
}

function strategyResearchArtifactPayload(row) {
  return {
    artifact_id: row.artifact_id,
    strategy_id: row.strategy_id,
    variant_id: row.variant_id,
    run_id: row.run_id || null,
    kind: row.kind,
    uri: row.uri,
    sha256: row.sha256,
    temporary: row.temporary,
    created_at: normalizeIsoUtc(row.created_at, null)
  };
}

function strategyResearchOptimizationPayload(row) {
  return {
    optimization_result_id: row.optimization_result_id,
    run_id: row.run_id,
    strategy_id: row.strategy_id,
    variant_id: row.variant_id,
    search_group: row.search_group || null,
    parameter_name: row.parameter_name || null,
    search_values: jsonArrayValue(row.search_values_json),
    params: jsonObjectValue(row.params_json),
    trait_curve: jsonObjectValue(row.trait_curve_json),
    metrics: metricWindowPayload({
      profitFactor: row.profit_factor,
      tradeCount: row.trade_count,
      robustFactor: row.robust_factor,
      metrics: jsonObjectValue(row.metrics_json)
    }),
    rank: numberOrNull(row.rank),
    stability_score: numberOrNull(row.stability_score),
    created_at: normalizeIsoUtc(row.created_at, null)
  };
}

function strategyResearchFilterPayload(row) {
  return {
    filter_evaluation_id: row.filter_evaluation_id,
    strategy_id: row.strategy_id,
    variant_id: row.variant_id,
    filter_name: row.filter_name,
    threshold_tested: row.threshold_tested,
    accepted: row.accepted,
    rationale: row.rationale || null,
    trades_before: numberOrNull(row.trades_before),
    trades_after: numberOrNull(row.trades_after),
    trades_removed_pct: numberOrNull(row.trades_removed_pct),
    profit_factor_improvement: numberOrNull(row.profit_factor_improvement),
    drawdown_improvement: numberOrNull(row.drawdown_improvement),
    backbone_only_metrics: jsonObjectValue(row.backbone_only_metrics_json),
    backbone_plus_filter_metrics: jsonObjectValue(row.backbone_plus_filter_metrics_json),
    threshold_stability: jsonObjectValue(row.threshold_stability_json),
    created_at: normalizeIsoUtc(row.created_at, null)
  };
}

function strategyResearchForwardPayload(row) {
  return {
    forward_test_result_id: row.forward_test_result_id,
    strategy_id: row.strategy_id,
    variant_id: row.variant_id,
    condition_id: row.condition_id || null,
    forward_window_label: row.forward_window_label,
    verdict: row.verdict,
    metrics: metricWindowPayload({
      profitFactor: row.forward_profit_factor,
      tradeCount: row.forward_trade_count,
      robustFactor: row.forward_robust_factor,
      metrics: jsonObjectValue(row.forward_metrics_json)
    }),
    in_sample_reference_metrics: jsonObjectValue(row.in_sample_reference_metrics_json),
    created_at: normalizeIsoUtc(row.created_at, null)
  };
}

function strategyResearchDecisionPayload(row) {
  return {
    decision_id: row.decision_id,
    strategy_id: row.strategy_id,
    variant_id: row.variant_id || null,
    decision_type: row.decision_type,
    verdict: row.verdict,
    reasons: jsonArrayValue(row.reasons_json),
    evidence: jsonObjectValue(row.evidence_json),
    created_at: normalizeIsoUtc(row.created_at, null)
  };
}

function strategyResearchLessonPayload(row) {
  return {
    lesson_id: row.lesson_id,
    strategy_id: row.strategy_id || null,
    variant_id: row.variant_id || null,
    text: row.text,
    tags: jsonArrayValue(row.tags_json),
    duplicate_alpha_verdict: row.duplicate_alpha_verdict || null,
    confidence: row.confidence,
    evidence: jsonObjectValue(row.evidence_json),
    created_at: normalizeIsoUtc(row.created_at, null)
  };
}

function strategyResearchWeeklySnapshotPayload(row) {
  return {
    weekly_snapshot_id: row.weekly_snapshot_id,
    refresh_id: row.refresh_id,
    strategy_id: row.strategy_id,
    variant_id: row.variant_id,
    lifecycle_status: row.lifecycle_status,
    created_at: normalizeIsoUtc(row.created_at, null),
    windows: {
      full: metricWindowPayload({
        profitFactor: row.full_window_profit_factor,
        tradeCount: row.full_window_trade_count,
        robustFactor: row.full_window_robust_factor,
        metrics: jsonObjectValue(row.full_window_metrics_json)
      }),
      recent_3m: metricWindowPayload({
        profitFactor: row.recent_3m_profit_factor,
        tradeCount: row.recent_3m_trade_count,
        robustFactor: row.recent_3m_robust_factor,
        metrics: jsonObjectValue(row.recent_3m_metrics_json)
      }),
      recent_6m: metricWindowPayload({
        profitFactor: row.recent_6m_profit_factor,
        tradeCount: row.recent_6m_trade_count,
        robustFactor: row.recent_6m_robust_factor,
        metrics: jsonObjectValue(row.recent_6m_metrics_json)
      }),
      recent_12m: metricWindowPayload({
        profitFactor: row.recent_12m_profit_factor,
        tradeCount: row.recent_12m_trade_count,
        robustFactor: row.recent_12m_robust_factor,
        metrics: jsonObjectValue(row.recent_12m_metrics_json)
      })
    },
    diagnostics: compactObject({
      edge_decay_score: numberOrNull(row.edge_decay_score),
      drawdown_deterioration_score: numberOrNull(row.drawdown_deterioration_score),
      trade_frequency_change_pct: numberOrNull(row.trade_frequency_change_pct),
      week_over_week_delta: jsonObjectValue(row.week_over_week_delta_json),
      original_vs_current_delta: jsonObjectValue(row.original_vs_current_delta_json)
    })
  };
}

function conditionStageSummaryRows(conditions) {
  const rows = [];
  for (const condition of conditions) {
    for (const stage of ["broad_characterization", "optimization", "forward_test", "final_reoptimization"]) {
      rows.push({
        stage,
        status: condition.stages[stage]?.status || "not_started",
        reason: condition.stages[stage]?.reason || null,
        metrics: condition.stages[stage]?.metrics || {},
        time: condition.updated_at,
        condition_id: condition.condition_id
      });
    }
  }
  return rows;
}

function stageSummaryStatus(passCount, rejectCount, recordCount, startedCount) {
  if (passCount && rejectCount) return "mixed";
  if (rejectCount) return "rejected";
  if (passCount) return "passed";
  if (recordCount) return "recorded";
  if (startedCount) return "started";
  return "not_started";
}

function bestStageMetrics(rows) {
  const candidates = rows
    .map((row) => ({ row, robust: numberOrNull(row.metrics?.robust_factor), pf: numberOrNull(row.metrics?.profit_factor), trades: numberOrNull(row.metrics?.trade_count) }))
    .filter((item) => hasJsonEvidence(item.row.metrics));
  candidates.sort((a, b) => (
    (b.robust ?? -Infinity) - (a.robust ?? -Infinity) ||
    (b.pf ?? -Infinity) - (a.pf ?? -Infinity) ||
    (b.trades ?? -Infinity) - (a.trades ?? -Infinity)
  ));
  return candidates[0]?.row.metrics || {};
}

function buildStrategyStageSummary({ conditions, runs, workflowEvents, weeklySnapshots, statusHistory }) {
  const conditionRows = conditionStageSummaryRows(conditions);
  return researchHistoryStages
    .map((stage) => {
      const rows = [
        ...conditionRows.filter((row) => row.stage === stage),
        ...runs.filter((row) => row.stage === stage).map((row) => ({
          stage,
          status: row.status === "completed" ? "recorded" : row.status === "failed" ? "rejected" : row.status,
          reason: row.failure_category,
          metrics: row.metric_snapshot?.metrics || {},
          time: row.completed_at || row.created_at,
          run_id: row.run_id
        })),
        ...workflowEvents.filter((row) => row.stage === stage).map((row) => ({
          stage,
          status: ["failed", "skipped", "rejected"].includes(row.outcome) ? "rejected" : row.outcome === "passed" ? "passed" : "recorded",
          reason: row.reason,
          metrics: jsonObjectValue(row.payload?.metrics || row.payload?.evaluation?.metrics),
          time: row.created_at,
          event_id: row.event_id
        })),
        ...statusHistory.filter((row) => row.stage === stage).map((row) => ({
          stage,
          status: row.new_status === "rejected" ? "rejected" : "recorded",
          reason: row.reason,
          metrics: {},
          time: row.created_at,
          status_event_id: row.status_event_id
        })),
        ...(stage === "weekly_monitoring" ? weeklySnapshots.map((row) => ({
          stage,
          status: "recorded",
          reason: null,
          metrics: row.windows?.full || {},
          time: row.created_at,
          weekly_snapshot_id: row.weekly_snapshot_id
        })) : [])
      ];
      const meaningfulRows = rows.filter((row) => row.status !== "not_started" || hasJsonEvidence(row.metrics));
      const passCount = meaningfulRows.filter((row) => row.status === "passed").length;
      const rejectCount = meaningfulRows.filter((row) => row.status === "rejected").length;
      const recordCount = meaningfulRows.filter((row) => row.status === "recorded" || row.status === "completed").length;
      const startedCount = meaningfulRows.filter((row) => row.status === "started" || row.status === "running").length;
      const latest = meaningfulRows
        .filter((row) => row.time)
        .sort((a, b) => String(b.time).localeCompare(String(a.time)))[0] || null;
      return {
        stage,
        label: researchStageLabels[stage],
        status: stageSummaryStatus(passCount, rejectCount, recordCount, startedCount),
        reason: latest?.reason || null,
        at: latest?.time || null,
        passed_count: passCount,
        rejected_count: rejectCount,
        record_count: recordCount,
        latest_at: latest?.time || null,
        latest_reason: latest?.reason || null,
        best_metrics: bestStageMetrics(meaningfulRows)
      };
    })
    .filter((row) => row.status !== "not_started");
}

function strategyResearchTimelineItem(source, row) {
  if (source === "status") {
    return {
      id: row.status_event_id,
      source: "strategy_status_history",
      time: row.created_at,
      at: row.created_at,
      type: "status_change",
      stage: row.stage,
      status: row.new_status,
      title: `Status changed to ${row.new_status}`,
      reason: row.reason,
      strategy_id: row.strategy_id
    };
  }
  if (source === "workflow_event") {
    const payload = jsonObjectValue(row.payload || {});
    const isPortfolioRebalance = payload.operation === "rebalance" || String(row.state || "").includes("portfolio_ea.rebalance");
    const displayedStatus = isPortfolioRebalance ? payload.job_status || row.status : row.status;
    return {
      id: row.event_id,
      source: "workflow_event",
      time: row.created_at,
      at: row.created_at,
      type: "workflow_event",
      stage: row.stage,
      status: displayedStatus,
      outcome: row.outcome,
      title: workflowEventTitle(row),
      reason: row.reason,
      strategy_id: row.strategy_id,
      variant_id: row.variant_id,
      condition_id: row.condition_id,
      run_id: row.run_id,
      ...(isPortfolioRebalance ? {
        context: compactObject({
          operation: "rebalance",
          action_id: payload.action_id || `legacy_rebalance_${row.event_id}`,
          evidence_state: payload.action_id ? "recorded" : "legacy_incomplete",
          previous_variant_id: payload.previous_variant_id || null,
          target_variant_id: payload.target_variant_id || row.variant_id || null,
          requested_at: payload.requested_at || null,
          completed_at: payload.completed_at || null,
          canonical_state: payload.canonical_state || null,
          change_set: payload.change_set || null,
          selection: payload.selection || null,
          artifact: payload.artifact || null
        })
      } : {})
    };
  }
  if (source === "run") {
    return {
      id: row.run_id,
      source: "run",
      time: row.completed_at || row.created_at,
      at: row.completed_at || row.created_at,
      type: "run",
      stage: row.stage,
      status: row.status,
      title: runTimelineTitle(row),
      reason: row.failure_category,
      strategy_id: row.strategy_id,
      variant_id: row.variant_id,
      run_id: row.run_id,
      metrics: row.metric_snapshot?.metrics || {}
    };
  }
  if (source === "lesson") {
    return {
      id: row.lesson_id,
      source: "lesson",
      time: row.created_at,
      at: row.created_at,
      type: "lesson",
      stage: stageFromReason(row.text) || "refinement",
      status: "recorded",
      title: "Lesson recorded",
      reason: sanitizeText(row.text),
      strategy_id: row.strategy_id,
      variant_id: row.variant_id
    };
  }
  if (source === "decision") {
    return {
      id: row.decision_id,
      source: "decision",
      time: row.created_at,
      at: row.created_at,
      type: "decision",
      stage: stageFromReason(`${row.decision_type} ${row.verdict}`) || "lifecycle_status",
      status: row.verdict,
      title: row.decision_type,
      reason: jsonArrayValue(row.reasons).join("; ") || null,
      strategy_id: row.strategy_id,
      variant_id: row.variant_id
    };
  }
  return null;
}

function buildStrategyResearchTimeline({ statusHistory, workflowEvents, runs, lessons, decisions }, limit) {
  return [
    ...statusHistory.map((row) => strategyResearchTimelineItem("status", row)),
    ...workflowEvents.map((row) => strategyResearchTimelineItem("workflow_event", row)),
    ...runs.map((row) => strategyResearchTimelineItem("run", row)),
    ...lessons.map((row) => strategyResearchTimelineItem("lesson", row)),
    ...decisions.map((row) => strategyResearchTimelineItem("decision", row))
  ]
    .filter(Boolean)
    .filter((row) => row.time)
    .sort((a, b) => String(b.time).localeCompare(String(a.time)))
    .slice(0, limit);
}

function buildStrategyResearchOutcome({ strategy, conditions, statusHistory, stageSummary, workflowEvents }) {
  const latestStatus = statusHistory[0] || null;
  const latestRejection = statusHistory.find((row) => row.new_status === "rejected") || null;
  const latestRejectEvent = workflowEvents.find((row) => ["failed", "skipped", "rejected"].includes(row.outcome)) || null;
  const passedStages = stageSummary.filter((row) => row.status === "passed" || row.status === "mixed").map((row) => row.stage);
  const rejectedStages = stageSummary.filter((row) => row.status === "rejected" || row.status === "mixed").map((row) => row.stage);
  const reachedStageRows = stageSummary.filter((row) => !["lifecycle_status", "manual_review", "weekly_monitoring"].includes(row.stage));
  const reachedStage = reachedStageRows.length
    ? reachedStageRows.slice().sort((a, b) => researchHistoryStages.indexOf(b.stage) - researchHistoryStages.indexOf(a.stage))[0].stage
    : null;
  const storedForReview = conditions.some((row) => row.status === "stored_for_review");
  const lifecycleStatus = strategy.status;
  const automatedResult = storedForReview || ["under_review", "standby", "active"].includes(lifecycleStatus)
    ? "passed"
    : lifecycleStatus === "rejected"
      ? "rejected"
      : lifecycleStatus === "candidate"
        ? "in_progress"
        : "operator_managed";
  const rejectionReason = latestRejection?.reason || latestRejectEvent?.reason || null;
  return {
    lifecycle_status: lifecycleStatus,
    automated_result: automatedResult,
    latest_status_reason: latestStatus?.reason || null,
    latest_status_changed_at: latestStatus?.created_at || null,
    reached_stage: reachedStage,
    passed_stages: passedStages,
    rejected_stages: rejectedStages,
    latest_rejection: rejectionReason ? {
      stage: latestRejection?.stage || latestRejectEvent?.stage || stageFromReason(rejectionReason) || null,
      reason: rejectionReason,
      at: latestRejection?.created_at || latestRejectEvent?.created_at || null,
      source: latestRejection ? "strategy_status_history" : "workflow_event"
    } : null
  };
}

async function strategyResearchHistory(strategyId, query) {
  const options = strategyResearchOptions(query);
  const client = await dbClient();
  try {
    const base = await client.query(
      `
        SELECT
          s.strategy_id,
          s.current_variant_id,
          COALESCE(NULLIF(s.name, ''), s.strategy_id) AS strategy_name,
          s.current_status AS status,
          NULLIF(s.strategy_family, '') AS strategy_family,
          NULLIF(s.hypothesis, '') AS hypothesis,
          NULLIF(s.logic_summary, '') AS logic_summary,
          NULLIF(s.rule_summary, '') AS rule_summary,
          NULLIF(s.backbone_name, '') AS backbone_name,
          NULLIF(s.backbone_narrative, '') AS backbone_narrative,
          s.backbone_rules_json,
          s.backbone_tunables_json,
          s.alpha_signature_json,
          s.similarity_evidence_json,
          s.filters_json,
          NULLIF(s.filter_rationale, '') AS filter_rationale,
          s.symbols,
          s.timeframes,
          NULLIF(s.human_notes, '') AS human_notes,
          s.created_at,
          s.updated_at,
          s.last_reviewed_at,
          s.last_weekly_refresh_at
        FROM strategy s
        WHERE s.strategy_id = $1
      `,
      [strategyId]
    );
    const strategyRow = base.rows[0];
    if (!strategyRow) {
      const error = validationError("strategy_id was not found.");
      error.statusCode = 404;
      throw error;
    }

    const variantsResult = await client.query(
      `
        SELECT
          variant_id, strategy_id, parent_variant_id, variant_name, strategy_name,
          strategy_family, intended_asset, intended_timeframe, mq5_cos_uri, mq5_sha256,
          parameter_manifest_json, backbone_filter_manifest_json, broker_profile_json,
          data_policy_json, time_source, validation_json, change_rationale,
          alpha_signature_json, duplicate_alpha_check_json, compile_status, created_at
        FROM strategy_variant
        WHERE strategy_id = $1
          AND ($2::text IS NULL OR variant_id = $2)
        ORDER BY created_at ASC, variant_id ASC
      `,
      [strategyId, options.variantId]
    );
    const statusResult = await client.query(
      `
        SELECT status_event_id, strategy_id, old_status, new_status, reason, approved_by, created_at
        FROM strategy_status_history
        WHERE strategy_id = $1
        ORDER BY created_at DESC
        LIMIT $2
      `,
      [strategyId, options.evidenceLimit]
    );
    const workflowResult = await client.query(
      `
        SELECT event_id, strategy_id, variant_id, state, status, payload_json, created_at
        FROM workflow_event
        WHERE strategy_id = $1
          AND ($2::text IS NULL OR variant_id = $2 OR variant_id IS NULL)
        ORDER BY created_at DESC
        LIMIT $3
      `,
      [strategyId, options.variantId, options.eventLimit]
    );
    const conditionResult = await client.query(
      `
        SELECT *
        FROM strategy_condition
        WHERE strategy_id = $1
          AND ($2::text IS NULL OR variant_id = $2 OR variant_id IS NULL)
        ORDER BY updated_at DESC, created_at DESC, condition_id
        LIMIT $3
      `,
      [strategyId, options.variantId, options.conditionLimit]
    );
    const runResult = await client.query(
      `
        SELECT
          r.*,
          lm.metric_snapshot_id,
          lm.window_label,
          lm.profit_factor,
          lm.trade_count,
          lm.robust_factor,
          lm.metrics_json,
          lt.trait_sheet_id,
          lt.summary AS trait_summary,
          COALESCE(artifact_summary.artifacts, '[]'::jsonb) AS artifacts
        FROM run r
        LEFT JOIN LATERAL (
          SELECT ms.*
          FROM metric_snapshot ms
          WHERE ms.run_id = r.run_id
          ORDER BY ms.created_at DESC
          LIMIT 1
        ) lm ON true
        LEFT JOIN LATERAL (
          SELECT ts.*
          FROM trait_sheet ts
          WHERE ts.run_id = r.run_id
          ORDER BY ts.created_at DESC
          LIMIT 1
        ) lt ON true
        LEFT JOIN LATERAL (
          SELECT jsonb_agg(jsonb_build_object(
            'artifact_id', a.artifact_id,
            'kind', a.kind,
            'uri', a.uri,
            'sha256', a.sha256,
            'temporary', a.temporary,
            'created_at', a.created_at
          ) ORDER BY a.created_at DESC) AS artifacts
          FROM artifact a
          WHERE a.run_id = r.run_id
        ) artifact_summary ON true
        WHERE r.strategy_id = $1
          AND ($2::text IS NULL OR r.variant_id = $2)
        ORDER BY COALESCE(r.completed_at, r.created_at) DESC
        LIMIT $3
      `,
      [strategyId, options.variantId, options.runLimit]
    );
    const optimizationResult = await client.query(
      `
        SELECT *
        FROM optimization_result
        WHERE strategy_id = $1
          AND ($2::text IS NULL OR variant_id = $2)
        ORDER BY created_at DESC, rank ASC NULLS LAST
        LIMIT $3
      `,
      [strategyId, options.variantId, options.evidenceLimit]
    );
    const filterResult = await client.query(
      `
        SELECT *
        FROM filter_evaluation
        WHERE strategy_id = $1
          AND ($2::text IS NULL OR variant_id = $2)
        ORDER BY created_at DESC
        LIMIT $3
      `,
      [strategyId, options.variantId, options.evidenceLimit]
    );
    const forwardResult = await client.query(
      `
        SELECT *
        FROM forward_test_result
        WHERE strategy_id = $1
          AND ($2::text IS NULL OR variant_id = $2)
        ORDER BY created_at DESC
        LIMIT $3
      `,
      [strategyId, options.variantId, options.evidenceLimit]
    );
    const decisionResult = await client.query(
      `
        SELECT *
        FROM decision
        WHERE strategy_id = $1
          AND ($2::text IS NULL OR variant_id = $2 OR variant_id IS NULL)
        ORDER BY created_at DESC
        LIMIT $3
      `,
      [strategyId, options.variantId, options.evidenceLimit]
    );
    const lessonResult = await client.query(
      `
        SELECT *
        FROM lesson
        WHERE strategy_id = $1
          AND ($2::text IS NULL OR variant_id = $2 OR variant_id IS NULL)
        ORDER BY created_at DESC
        LIMIT $3
      `,
      [strategyId, options.variantId, options.evidenceLimit]
    );
    const artifactResult = await client.query(
      `
        SELECT *
        FROM artifact
        WHERE strategy_id = $1
          AND ($2::text IS NULL OR variant_id = $2 OR variant_id IS NULL)
        ORDER BY created_at DESC
        LIMIT $3
      `,
      [strategyId, options.variantId, options.artifactLimit]
    );
    const weeklyResult = await client.query(
      `
        SELECT *
        FROM weekly_metric_snapshot
        WHERE strategy_id = $1
          AND ($2::text IS NULL OR variant_id = $2)
        ORDER BY created_at DESC
        LIMIT $3
      `,
      [strategyId, options.variantId, options.evidenceLimit]
    );

    const workflowEvents = workflowResult.rows.map(strategyResearchWorkflowEventPayload);
    const statusHistory = statusResult.rows.map(strategyResearchStatusPayload);
    const conditions = conditionResult.rows.map((row) => strategyResearchConditionPayload(row, workflowResult.rows));
    const runs = runResult.rows.map(strategyResearchRunPayload);
    const lessons = lessonResult.rows.map(strategyResearchLessonPayload);
    const decisions = decisionResult.rows.map(strategyResearchDecisionPayload);
    const weeklySnapshots = weeklyResult.rows.map(strategyResearchWeeklySnapshotPayload);
    const stageSummary = buildStrategyStageSummary({ conditions, runs, workflowEvents, weeklySnapshots, statusHistory });
    const strategy = {
      strategy_id: strategyRow.strategy_id,
      strategy_name: strategyRow.strategy_name,
      current_variant_id: strategyRow.current_variant_id,
      status: strategyRow.status,
      strategy_family: strategyRow.strategy_family,
      hypothesis: strategyRow.hypothesis,
      summary: strategyDisplaySummary(strategyRow),
      logic_summary: strategyRow.logic_summary,
      rule_summary: strategyRow.rule_summary,
      backbone: compactObject({
        name: strategyRow.backbone_name,
        narrative: strategyRow.backbone_narrative,
        rules: jsonObjectValue(strategyRow.backbone_rules_json),
        tunables: jsonObjectValue(strategyRow.backbone_tunables_json)
      }),
      alpha_signature: jsonObjectValue(strategyRow.alpha_signature_json),
      similarity_evidence: jsonObjectValue(strategyRow.similarity_evidence_json),
      filters: jsonArrayValue(strategyRow.filters_json),
      filter_rationale: strategyRow.filter_rationale,
      symbols: jsonArrayValue(strategyRow.symbols),
      timeframes: jsonArrayValue(strategyRow.timeframes),
      human_notes: strategyRow.human_notes,
      created_at: normalizeIsoUtc(strategyRow.created_at, null),
      updated_at: normalizeIsoUtc(strategyRow.updated_at, null),
      last_reviewed_at: normalizeIsoUtc(strategyRow.last_reviewed_at, null),
      last_weekly_refresh_at: normalizeIsoUtc(strategyRow.last_weekly_refresh_at, null)
    };
    const variants = variantsResult.rows.map((row) => ({
      variant_id: row.variant_id,
      strategy_id: row.strategy_id,
      parent_variant_id: row.parent_variant_id || null,
      variant_name: row.variant_name || null,
      strategy_name: row.strategy_name || null,
      strategy_family: row.strategy_family || null,
      intended_asset: row.intended_asset || null,
      intended_timeframe: row.intended_timeframe || null,
      mq5_cos_uri: row.mq5_cos_uri || null,
      mq5_sha256: row.mq5_sha256 || null,
      parameter_manifest: jsonObjectValue(row.parameter_manifest_json),
      backbone_filter_manifest: jsonObjectValue(row.backbone_filter_manifest_json),
      broker_profile: jsonObjectValue(row.broker_profile_json),
      data_policy: jsonObjectValue(row.data_policy_json),
      time_source: row.time_source || null,
      validation: jsonObjectValue(row.validation_json),
      change_rationale: row.change_rationale || null,
      alpha_signature: jsonObjectValue(row.alpha_signature_json),
      duplicate_alpha_check: jsonObjectValue(row.duplicate_alpha_check_json),
      compile_status: row.compile_status || null,
      created_at: normalizeIsoUtc(row.created_at, null)
    }));

    return {
      generated_at: nowIso(),
      strategy_id: strategyId,
      variant_id_filter: options.variantId,
      limits: {
        event_limit: options.eventLimit,
        run_limit: options.runLimit,
        condition_limit: options.conditionLimit,
        artifact_limit: options.artifactLimit,
        evidence_limit: options.evidenceLimit,
        timeline_limit: options.timelineLimit
      },
      strategy,
      outcome: buildStrategyResearchOutcome({ strategy, conditions, statusHistory, stageSummary, workflowEvents }),
      stage_summary: stageSummary,
      variants,
      conditions,
      runs,
      optimization_results: optimizationResult.rows.map(strategyResearchOptimizationPayload),
      filter_evaluations: filterResult.rows.map(strategyResearchFilterPayload),
      forward_test_results: forwardResult.rows.map(strategyResearchForwardPayload),
      decisions,
      lessons,
      status_history: statusHistory,
      workflow_events: workflowEvents,
      artifacts: artifactResult.rows.map(strategyResearchArtifactPayload),
      weekly_snapshots: weeklySnapshots,
      timeline: buildStrategyResearchTimeline({ statusHistory, workflowEvents, runs, lessons, decisions }, options.timelineLimit)
    };
  } finally {
    await client.end();
  }
}

function strategyInsightNotes(history) {
  const notes = [];
  if (history.strategy?.human_notes) {
    notes.push({
      source: "human_notes",
      text: history.strategy.human_notes,
      created_at: history.strategy.updated_at || history.strategy.created_at || null
    });
  }
  for (const lesson of history.lessons.slice(0, 10)) {
    notes.push({
      source: "lesson",
      lesson_id: lesson.lesson_id,
      text: lesson.text,
      tags: lesson.tags || [],
      confidence: lesson.confidence ?? null,
      created_at: lesson.created_at || null
    });
  }
  for (const decision of history.decisions.slice(0, 5)) {
    const text = Array.isArray(decision.reasons) && decision.reasons.length
      ? decision.reasons.join("; ")
      : null;
    if (!text) continue;
    notes.push({
      source: "decision",
      decision_id: decision.decision_id,
      decision_type: decision.decision_type,
      verdict: decision.verdict,
      text,
      created_at: decision.created_at || null
    });
  }
  return notes;
}

function strategyInsightSummary(history, performance) {
  const exact=Boolean(performance?.condition_id && !performance?.is_portfolio_ea);
  const scopedRuns=exact ? history.runs.filter(run=>run.variant_id===performance.variant_id && run.symbol===performance.symbol && run.timeframe===performance.timeframe) : history.runs;
  const runIds=new Set(scopedRuns.map(run=>run.run_id));
  const matches=item=>item.condition_id===performance.condition_id || item.payload?.condition_id===performance.condition_id || runIds.has(item.run_id);
  const latestRun = scopedRuns[0] || null;
  const latestTimelineItem = exact ? history.timeline.find(matches) || null : history.timeline[0] || null;
  const latestDecision = exact ? history.decisions.find(matches) || null : history.decisions[0] || null;
  const evidenceReady = Boolean(performance?.report?.run_id && performance?.metrics?.source);
  const scopedRejection=exact && !matches(history.outcome?.latest_rejection || {}) ? null : history.outcome?.latest_rejection;
  const latestRejection = staleRejectionSupersededByReadyEvidence(scopedRejection, latestRun, evidenceReady)
    ? null : scopedRejection || null;
  return {
    evidence_status: evidenceReady ? "ready" : "pending",
    equity_curve_status: performance?.equity_curve?.available === true ? "ready" : "pending",
    monthly_returns_status: performance?.monthly_returns?.available === true ? "ready" : "pending",
    correlation_status: performance?.correlation?.available === true ? "ready" : "pending",
    lifecycle_status: exact ? performance.status : history.strategy.status,
    automated_result: exact ? performance.condition?.status || null : history.outcome?.automated_result || null,
    reached_stage: exact ? "review_storage" : history.outcome?.reached_stage || null,
    latest_status_reason: exact ? latestTimelineItem?.reason || null : history.outcome?.latest_status_reason || null,
    latest_rejection: latestRejection,
    latest_activity: latestTimelineItem || null,
    latest_decision: latestDecision ? compactObject({
      decision_id: latestDecision.decision_id,
      decision_type: latestDecision.decision_type,
      verdict: latestDecision.verdict,
      reasons: latestDecision.reasons,
      created_at: latestDecision.created_at
    }) : null,
    latest_run: latestRun ? compactObject({
      run_id: latestRun.run_id,
      run_type: latestRun.run_type,
      status: latestRun.status,
      stage: latestRun.stage,
      symbol: latestRun.symbol,
      timeframe: latestRun.timeframe,
      window: latestRun.window,
      metrics: latestRun.metric_snapshot?.metrics || {},
      completed_at: latestRun.completed_at,
      created_at: latestRun.created_at
    }) : null,
    notes: strategyInsightNotes(history)
  };
}

function staleRejectionSupersededByReadyEvidence(rejection, latestRun, evidenceReady) {
  if (!evidenceReady || !rejection || !latestRun || latestRun.status !== "completed") return false;
  const rejectionTime = Date.parse(rejection.at || rejection.created_at || "");
  const runTime = Date.parse(latestRun.completed_at || latestRun.created_at || "");
  return Number.isFinite(rejectionTime) && Number.isFinite(runTime) && runTime >= rejectionTime;
}

async function strategyInsights(strategyId, query) {
  const history = await strategyResearchHistory(strategyId, query);
  const performanceQuery = new URLSearchParams(query);
  performanceQuery.set("limit", "1");
  performanceQuery.set("offset", "0");
  const gallery = await strategyPerformanceGallery(performanceQuery, {
    strategyId,
    allowExcludedStatuses: true,
    defaultStatuses: lifecycleStatuses
  });
  const performance = gallery.rows[0] || null;
  if (query.get("condition_id") && !performance) throw validationError("The selected asset result was not found.");
  if (query.get("condition_id") && query.get("variant_id") && performance.variant_id!==query.get("variant_id")) throw controlConflict("Condition and variant selectors disagree.");
  return {
    generated_at: nowIso(),
    strategy_id: strategyId,
    variant_id_filter: history.variant_id_filter,
    limits: history.limits,
    evidence_window: gallery.window,
    performance_filters: gallery.filters,
    idea:history.strategy,
    condition_id:performance?.condition_id || null,
    strategy: query.get("condition_id") ? {...history.strategy,status:performance.status,current_status:performance.status,
      summary:performance.summary || null,logic_summary:performance.logic_summary || null,rule_summary:performance.rule_summary || null,
      condition_id:performance.condition_id,current_variant_id:performance.variant_id,
      symbols:[performance.symbol],timeframes:[performance.timeframe],intended_asset:performance.symbol,intended_timeframe:performance.timeframe,
      mq5_cos_uri:performance.source_artifact?.uri || null,mq5_sha256:performance.source_sha256,
      source_artifact:performance.source_artifact,display_name:performance.display_name} : history.strategy,
    insight: strategyInsightSummary(history, performance),
    performance,
    history: {
      outcome: history.outcome,
      stage_summary: history.stage_summary,
      timeline: history.timeline,
      status_history: history.status_history,
      workflow_events: history.workflow_events
    },
    details: {
      variants: history.variants,
      conditions: history.conditions,
      runs: history.runs,
      optimization_results: history.optimization_results,
      filter_evaluations: history.filter_evaluations,
      forward_test_results: history.forward_test_results,
      decisions: history.decisions,
      lessons: history.lessons,
      weekly_snapshots: history.weekly_snapshots,
      artifacts: history.artifacts
    }
  };
}

async function strategyPipeline(query) {
  const limit = boundedQueryLimit(query);
  const client = await dbClient();
  try {
    const result = await client.query(strategyPipelineSql, [limit]);
    await applyIdeaSourceDownloads(client,result.rows);
    return { limit, row_count: result.rows.length, rows: result.rows };
  } finally {
    await client.end();
  }
}

async function strategyPerformanceGallery(query, options = {}) {
  const statuses = parsePerformanceStatuses(query, {
    allowExcluded: options.allowExcludedStatuses === true,
    defaultStatuses: options.defaultStatuses
  });
  const fromDate = parseDateQueryValue(query.get("from") || query.get("from_date"), performanceGalleryDefaultFromDate, "from");
  const toDate = parseDateQueryValue(query.get("to") || query.get("to_date"), new Date().toISOString().slice(0, 10), "to");
  if (fromDate > toDate) throw validationError("from must be earlier than or equal to to.");
  const limit = queryInt(query, "limit", 200, 1, 500);
  const offset = queryInt(query, "offset", 0, 0, 2147483647);
  const scope = String(query.get("scope") || "").trim() || null;
  if (scope && scope !== "portfolio_ea" && scope !== "individual") {
    throw validationError("scope must be portfolio_ea or individual.");
  }
  const strategyId = String(options.strategyId || query.get("strategy_id") || "").trim() || null;
  const conditionId = String(query.get("condition_id") || "").trim() || null;
  const assetResults = query.get("view") === "asset_results" || Boolean(conditionId);
  if (query.has("view") && !["asset_results","strategies"].includes(query.get("view"))) throw validationError("Unknown gallery view.");
  const maxPoints = queryInt(query, "max_points_per_strategy", 750, 10, 5000);
  const correlationLimit = queryInt(query, "correlation_limit", 5000, 0, 5000);
  const includeEquity = parseBooleanQuery(query, "include_equity", true);
  const includeMonthlyReturns = parseBooleanQuery(query, "include_monthly_returns", true);
  const compactCards = !includeMonthlyReturns && correlationLimit === 0;
  const autoQueueEdgeBackfill = parseBooleanQuery(query, "auto_queue_edge_backfill", !compactCards);
  const edgeBackfillLimit = queryInt(query, "edge_backfill_limit", managementIntEnv("TIRO_EDGE_BACKFILL_MAX_QUEUE_PER_GALLERY", 25), 0, 100);
  const edgeBackfillMaxAgeDays = queryInt(query, "edge_backfill_max_age_days", managementIntEnv("TIRO_EDGE_BACKFILL_MAX_AGE_DAYS", 35), 1, 365);
  const edgeBackfillCooldownHours = queryInt(query, "edge_backfill_cooldown_hours", managementIntEnv("TIRO_EDGE_BACKFILL_COOLDOWN_HOURS", 12), 0, 168);
  const generatedAt = nowIso();
  const client = await dbClient();
  try {
    const countResult = await client.query(assetResults ? assetGalleryCountSql : strategyPerformanceGalleryCountSql, assetResults ? [statuses,strategyId,scope,conditionId] : [statuses,strategyId,scope]);
    const statusCounts = Object.fromEntries(performanceGalleryStatuses.map((status) => [status, 0]));
    let galleryTotal = 0;
    let total = 0;
    for (const row of countResult.rows) {
      const statusCount = Number(row.status_count || 0);
      statusCounts[row.status] = statusCount;
      galleryTotal += statusCount;
      total += Number(row.scoped_count || 0);
    }
    const result = offset >= total
      ? { rows: [] }
      : await client.query(assetResults ? assetGallerySql() : strategyPerformanceGallerySql, [statuses,fromDate,toDate,limit,strategyId,offset,includeEquity,includeMonthlyReturns,scope,...(assetResults ? [conditionId] : [])]);
    const strategyIds = result.rows.map((row) => row.strategy_id);
    const correlationStrategyIds = result.rows
      .filter((row) => !isPortfolioEaStrategy(row))
      .map((row) => row.condition_id).filter(Boolean);
    const correlationsByStrategy = new Map(result.rows.map(row=>[assetResultKey(row.strategy_id,row.condition_id),[]]));
    if (correlationStrategyIds.length && correlationLimit > 0) {
      const correlationResult = await client.query(strategyPerformanceCorrelationSql, [
        correlationStrategyIds,
        performanceGalleryStatuses,
        portfolioCorrelationExcludedFamily
      ]);
      for (const row of correlationResult.rows) {
        const bucket = correlationsByStrategy.get(assetResultKey(row.strategy_id,row.condition_id));
        if (bucket) bucket.push(row);
      }
    }
    const portfolioStrategyIds = result.rows
      .filter(isPortfolioEaStrategy)
      .map((row) => row.strategy_id);
    const portfolioComponents = await portfolioComponentsByStrategy(client, portfolioStrategyIds, { compact: compactCards });
    const portfolioComponentsById = portfolioComponents.byStrategy;
    const portfolioCorrelationsById = await portfolioComponentCorrelationsByStrategy(client, portfolioComponentsById, correlationLimit);
    const edgeFactorBackfill = await scheduleEdgeFactorBackfills(result.rows, portfolioComponents.refreshCandidates, {
      autoQueueEdgeBackfill,
      edgeBackfillLimit,
      edgeBackfillMaxAgeDays,
      edgeBackfillCooldownHours
    });
    const galleryOptions = { fromDate, toDate, maxPoints, correlationLimit, includeEquity, includeMonthlyReturns, compactCards };
    const rows = await Promise.all(result.rows.map((row) => strategyPerformanceGalleryRow(row, galleryOptions, correlationsByStrategy, portfolioComponentsById, portfolioCorrelationsById)));
    return {
      generated_at: generatedAt,
      view: assetResults ? "asset_results" : "strategies",
      window: {
        from: fromDate,
        to: toDate,
        default_from: performanceGalleryDefaultFromDate
      },
      filters: {
        statuses,
        excluded_statuses: options.allowExcludedStatuses === true ? [] : [...performanceGalleryExcludedStatuses],
        allow_excluded_statuses: options.allowExcludedStatuses === true,
        strategy_id: strategyId,
        scope,
        limit,
        offset,
        max_points_per_strategy: maxPoints,
        correlation_limit: correlationLimit,
        include_equity: includeEquity,
        include_monthly_returns: includeMonthlyReturns,
        auto_queue_edge_backfill: autoQueueEdgeBackfill,
        edge_backfill_limit: edgeBackfillLimit,
        edge_backfill_max_age_days: edgeBackfillMaxAgeDays,
        edge_backfill_cooldown_hours: edgeBackfillCooldownHours
      },
      availability: {
        strategy_count: rows.length,
        portfolio_ea_count: rows.filter((row) => row.is_portfolio_ea).length,
        edge_factor_count: rows.filter((row) => row.edge_factor?.status === "available").length,
        inline_equity_curve_count: rows.filter((row) => row.equity_curve.available === true).length,
        missing_equity_curve_count: rows.filter((row) => row.equity_curve.available === false).length,
        monthly_return_series_count: rows.filter((row) => row.monthly_returns.available).length,
        strategies_with_correlations_count: rows.filter((row) => row.correlation.available).length
      },
      edge_factor_backfill: edgeFactorBackfill,
      scope,
      total,
      gallery_total: galleryTotal,
      status_counts: statusCounts,
      limit,
      offset,
      row_count: rows.length,
      rows
    };
  } finally {
    await client.end();
  }
}

async function backtestHistory(query) {
  const limit = boundedQueryLimit(query);
  const client = await dbClient();
  try {
    const result = await client.query(backtestHistorySql, [limit]);
    return { limit, row_count: result.rows.length, rows: result.rows };
  } finally {
    await client.end();
  }
}

async function overview() {
  let database;
  try {
    database = await dbStatus();
  } catch (error) {
    database = { configured: Boolean(process.env.POSTGRES_DSN), ok: false, error: sanitizeText(error instanceof Error ? error.message : String(error)) };
  }
  let resources = dashboardResourceStatus();
  const controlState = readControlState();
  const runtimeRecovery = recoverResidentLoopIfNeeded(controlState, resources);
  if (runtimeRecovery.attempted) {
    resources = dashboardResourceStatus({ refresh: true });
  }
  const counts = inboxCounts();
  const totalCounts = inboxCounts({ openOnly: false });
  const generatedAt = nowIso();
  const resourceDashboard = normalizedResources(resources);
  const currentWorkItem = readCurrentWorkItem();
  const toolProgress = readToolProgress();
  const latestOperatorSummary = readLatestOperatorSummary();
  const healthSummary = readAgentHealthSummary();
  const portfolioSummary = readPortfolioReadinessSummary();
  return {
    ok: true,
    generated_at: generatedAt,
    updated_at: generatedAt,
    snapshot_at: generatedAt,
    server_time: serverClock(new Date(generatedAt)),
    agent: normalizedAgent(controlState, resources, generatedAt),
    progress: normalizedProgress(),
    operator_attention: operatorAttention({
      control: controlState,
      resources,
      database,
      inbox_counts: counts,
      current_work_item: currentWorkItem,
      tool_progress: toolProgress,
      health_summary: healthSummary,
      portfolio_summary: portfolioSummary
    }),
    serial_workflow: {
      current_work_item: currentWorkItem,
      tool_progress: toolProgress,
      latest_operator_summary: latestOperatorSummary,
      health_summary: healthSummary,
      portfolio_readiness_summary: portfolioSummary
    },
    workspace_root: workspaceRoot,
    local_work_root: localWorkRoot,
    control: {
      state: controlState,
      inbox_counts: counts,
      inbox_total_counts: totalCounts
    },
    resources: {
      ...resources,
      ...resourceDashboard
    },
    resource_dashboard: resourceDashboard,
    runtime_recovery: runtimeRecovery,
    database,
    recent: {
      tool_calls: readLogs("tool_calls", new URLSearchParams("limit=20")).entries,
      agent_steps: readLogs("agent_steps", new URLSearchParams("limit=20")).entries
    }
  };
}

function sanitizeText(value) {
  return String(value ?? "")
    .replace(/(password|passwd|pwd|secret|token|api[_-]?key|authorization|auth|dsn|login|account)\s*[:=]\s*[^,\s;}]+/gi, "$1=<redacted>")
    .slice(0, 500);
}

async function route(req, res) {
  const url = parseRequestUrl(req);
  if (!authorize(req, res, url)) return;

  if (req.method === "GET" && url.pathname === "/healthz") {
    jsonResponse(res, 200, { ok: true, service: "tiro-management-api", time: nowIso() });
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/status") {
    if (/^(1|true|yes)$/i.test(url.searchParams.get("lite") || "")) {
      jsonResponse(res, 200, lightweightStatus());
    } else {
      jsonResponse(res, 200, await overview());
    }
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/control") {
    const state = readControlState();
    const includeDiagnostics = /^(1|true|yes)$/i.test(url.searchParams.get("diagnostics") || "");
    jsonResponse(res, 200, {
      ok: true,
      ...controlResponse(state),
      state,
      inbox_counts: inboxCounts(),
      process_control_enabled: agentProcessControlEnabled(),
      process_control: currentControlProcessEffect(state),
      ...(includeDiagnostics ? { scheduled_task: scheduledTaskStatus() } : {})
    });
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/control") {
    const body = await readJsonBody(req);
    const current = readControlState();
    const { action, state } = applyControlAction(current, body);
    const historyPath = writeControlState(action, state, body, requestContext(req));
    const processControl = prepareControlSideEffect(action, current, state);
    jsonResponse(res, 200, {
      ok: true,
      ...controlResponse(state, {
        action,
        status: "completed",
        message: `Control action ${action} applied; agent mode is ${state.mode}.`
      }),
      state,
      history_path: relative(workspaceRoot, historyPath),
      process_control: processControl
    });
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/resources") {
    const full = /^(1|true|yes)$/i.test(url.searchParams.get("full") || "");
    const refresh = /^(1|true|yes)$/i.test(url.searchParams.get("refresh") || "");
    const resources = full
      ? resourceStatus({ preferCache: false, quick: false, commandTimeoutMs: 10000 })
      : dashboardResourceStatus({ refresh });
    jsonResponse(res, 200, { ok: true, ...resources, ...normalizedResources(resources) });
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/runtime/cleanup") {
    jsonResponse(res, 200, { ok: true, ...cleanupRuntimeProcesses(await readJsonBody(req)) });
    return;
  }
  if (req.method === "GET" && (url.pathname === "/api/inbox" || url.pathname === "/api/control/inbox")) {
    const limit = Math.max(1, Math.min(100, Number(url.searchParams.get("limit") || 50)));
    jsonResponse(res, 200, {
      ok: true,
      counts: inboxCounts(),
      total_counts: inboxCounts({ openOnly: false }),
      items: normalizedInbox(limit),
      strategy_ideas: latestInboxItems("strategy_ideas"),
      corrections: latestInboxItems("corrections")
    });
    return;
  }
  if (req.method === "POST" && (url.pathname === "/api/inbox/strategy-ideas" || url.pathname === "/api/control/inbox/strategy-ideas")) {
    const written = writeStrategyIdeaInboxItem(await readJsonBody(req));
    jsonResponse(res, 201, {
      ok: true,
      ...written,
      json_path: artifactPath(written.json_path),
      markdown_path: artifactPath(written.markdown_path),
      agent_action_path: artifactPath(written.agent_action_path)
    });
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/agent/work-summary") {
    jsonResponse(res, 200, await agentWorkSummary(url.searchParams));
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/strategies/status-policy") {
    jsonResponse(res, 200, { ok: true, ...manualStrategyStatusPolicy() });
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/portfolio-eas") {
    jsonResponse(res, 202, { ok: true, ...enqueuePortfolioEaGeneration(await readJsonBody(req), requestContext(req)) });
    return;
  }
  const portfolioDeleteMatch = url.pathname.match(/^\/api(?:\/ui)?\/portfolio-eas\/([^/]+)\/?$/);
  if (req.method === "DELETE" && portfolioDeleteMatch) {
    const body = await readJsonBody(req).catch(error => {
      if (error instanceof SyntaxError) throw validationError("Invalid JSON body.");
      throw error;
    });
    jsonResponse(res, 200, { ok: true, ...(await operatorPortfolioDeletion(
      decodeURIComponent(portfolioDeleteMatch[1]), body, requestContext(req)
    )) });
    return;
  }
  const portfolioRebalanceMatch = url.pathname.match(/^\/api(?:\/ui)?\/portfolio-eas\/([^/]+)\/rebalance\/?$/);
  if (req.method === "POST" && portfolioRebalanceMatch) {
    jsonResponse(res, 202, await rebalancePortfolioEa(decodeURIComponent(portfolioRebalanceMatch[1]), await readJsonBody(req), requestContext(req)));
    return;
  }
  if (req.method === "GET" && portfolioRebalanceMatch) {
    jsonResponse(res, 200, { ok: true, ...(await portfolioRebalanceStatus(decodeURIComponent(portfolioRebalanceMatch[1]))) });
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/strategies/manual-upload/preview") {
    jsonResponse(res, 200, { ok: true, ...(await manualStrategyPreview(await readJsonBody(req))) });
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/strategies/manual-upload") {
    jsonResponse(res, 201, { ok: true, ...(await manualStrategyUpload(await readJsonBody(req), requestContext(req))) });
    return;
  }
  const statusDecisionMatch = url.pathname.match(/^\/api\/strategies\/([^/]+)\/status$/);
  if (req.method === "POST" && statusDecisionMatch) {
    jsonResponse(res, 200, {
      ok: true,
      ...(await operatorStrategyStatusDecision(decodeURIComponent(statusDecisionMatch[1]), await readJsonBody(req), requestContext(req)))
    });
    return;
  }
  const insightsMatch = url.pathname.match(/^\/api\/strategies\/([^/]+)\/insights$/);
  if (req.method === "GET" && insightsMatch) {
    jsonResponse(res, 200, {
      ok: true,
      ...(await strategyInsights(decodeURIComponent(insightsMatch[1]), url.searchParams))
    });
    return;
  }
  const researchHistoryMatch = url.pathname.match(/^\/api\/strategies\/([^/]+)\/research-history$/);
  if (req.method === "GET" && researchHistoryMatch) {
    jsonResponse(res, 200, {
      ok: true,
      ...(await strategyResearchHistory(decodeURIComponent(researchHistoryMatch[1]), url.searchParams))
    });
    return;
  }
  if (req.method === "GET" && url.pathname.startsWith("/api/logs/")) {
    const kind = url.pathname.split("/").pop();
    jsonResponse(res, 200, { ok: true, ...readLogs(kind, url.searchParams) });
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/strategies/performance-gallery") {
    jsonResponse(res, 200, { ok: true, ...(await strategyPerformanceGallery(url.searchParams)) });
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/backtests/summary") {
    jsonResponse(res, 200, await backtestSummary());
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/backtests/strategy-pipeline") {
    jsonResponse(res, 200, { ok: true, ...(await strategyPipeline(url.searchParams)) });
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/backtests/history") {
    jsonResponse(res, 200, { ok: true, ...(await backtestHistory(url.searchParams)) });
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/db/tables") {
    jsonResponse(res, 200, { ok: true, tables: await dbTables() });
    return;
  }
  if (req.method === "GET" && url.pathname.startsWith("/api/db/table/")) {
    const table = decodeURIComponent(url.pathname.slice("/api/db/table/".length));
    jsonResponse(res, 200, { ok: true, ...(await dbTableRows(table, url.searchParams)) });
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/db/query") {
    jsonResponse(res, 200, { ok: true, ...(await dbReadOnlyQuery(await readJsonBody(req))) });
    return;
  }

  errorResponse(res, 404, "Route not found.");
}

const server = createServer((req, res) => {
  route(req, res).catch((error) => {
    const details = error?.details && typeof error.details === "object" ? error.details : {};
    errorResponse(res, error?.statusCode || 500, sanitizeText(error instanceof Error ? error.message : String(error)), details);
  });
});

server.listen(port, bindHost, () => {
  console.log(JSON.stringify({
    ok: true,
    service: "tiro-management-api",
    bind: bindHost,
    port: server.address().port,
    token_source: process.env.TIRO_MANAGEMENT_TOKEN ? "env" : "local_work/control/management_api_token.txt"
  }));
});

void refreshGatewayRuntimeProbe();
const gatewayRuntimeProbeTimer = setInterval(() => void refreshGatewayRuntimeProbe(), 5000);
gatewayRuntimeProbeTimer.unref();
