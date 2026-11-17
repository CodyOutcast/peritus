import { createHash } from "node:crypto";
import { closeSync, copyFileSync, existsSync, mkdirSync, openSync, readFileSync, readdirSync, readSync, renameSync, rmSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { writeJsonAtomic } from "../../../services/local_state_io.mjs";
import { originalIdeaSummary, selectedStrategyDescriptions } from "../../../services/idea_summary.mjs";
import { generalIdeaName, strategyNameWithConflictSuffix, conditionArtifactPaths, freezeResearchSource, frozenResearchPaths, resolveResultCondition, conditionResearchEligibilitySql, selectConditionResult, evidenceCondition, recomputeResultCorrelations } from "../../../services/strategy_results.mjs";
import { assertLegacyAssetRecoveryEligible, legacyRecoverySourceFiles } from "../../../services/autonomous_loop/legacy_asset_recovery.mjs";
import { hasRiskStopInitGuard, percentRiskRatioUsesHalfStep } from "../../../services/mql5_validation/mql5_risk_inputs.mjs";
import { spawn, spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { cpus, freemem, homedir, totalmem } from "node:os";
import { basename, dirname, extname, join, relative, resolve } from "node:path";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { XMLParser } from "fast-xml-parser";
import pg from "pg";
import { z } from "zod";
import { createBudgetManager } from "./budget.mjs";
import { buildPortfolioEaProduct, sourceRiskFraction, sourceRiskStopFraction, sourceStopLossFraction } from "../../../services/management_api/portfolio_ea_generator.mjs";
import { syncPortfolioComponentStrategyStatuses, syncPortfolioComponentStatusesForPortfolio } from "../../../services/portfolio_component_status_sync.mjs";
import { assertPortfolioNotDeleted } from "../../../services/management_api/portfolio_deletion.mjs";
import {
  buildPortfolioRebalanceChangeSet,
  portfolioComponentKeys
} from "../../../services/portfolio_rebalance_change_set.mjs";
import { memoryHeadroomStatus } from "../../../services/mt5_tools/resource_guard.mjs";
import { desiredLifecycleStatus } from "../../../services/autonomous_loop/workflow_policy.mjs";
import { crossConditionAdaptationQuery, crossConditionAdaptationClaimId, claimCrossConditionAdaptationSql } from "../../../services/autonomous_loop/cross_condition_adaptation.mjs";
import { ASSET_ALLOCATION_EVIDENCE_VERSION, usableAssetPoolSql } from "../../../services/autonomous_loop/asset_exploitation_policy.mjs";
import { forwardFailureEvidenceSql, summarizeForwardFailureEvidence } from "../../../services/autonomous_loop/forward_failure_rotation.mjs";
import { researchOperationalHealth, researchOperationalProblems, researchStorageRecoverySql } from "../../../services/research_operational_health.mjs";
import { refinementRetryEligibilitySql } from "../../../services/autonomous_loop/research_scheduling.mjs";
import { deepSeekProviderConfig } from "../../../services/deepseek_provider.mjs";
import {
  modelRouteForPurpose,
  modelRoutingPolicy,
  publicModelRoutingPolicy
} from "../../../services/model_routing_policy.mjs";
import { validateMql5ApiSemantics } from "../../../services/mql5_validation/mql5_semantic_validator.mjs";
import { validateMql5CleanStyle } from "../../../services/mql5_validation/mql5_clean_style_validator.mjs";
import { readMql5SourceHeader } from "../../../services/mql5_validation/source_header.mjs";
import { validateFilterToggleSourceContract } from "../../../services/mql5_validation/filter_toggle_contract.mjs";
import { validateIntradayEntryGuard } from "../../../services/mql5_validation/intraday_entry_guard.mjs";
import {
  blockingMql5SemanticModelIssues,
  mql5SemanticModelFailedChecks
} from "../../../services/mql5_validation/source_verification_policy.mjs";
import {
  extractMql5Functions,
  mql5PrimitiveCatalogSummary,
  normalizeMql5FunctionSource,
  validateMql5PrimitiveUsage
} from "../../../services/mql5_validation/mql5_primitives.mjs";
import { portfolioEvidenceFreshness } from "../../../services/portfolio_evidence_freshness.mjs";
import {
  assertPortfolioRebalanceOwnership,
  lockPortfolioRebalanceMembership
} from "../../../services/portfolio_rebalance_ownership.mjs";
import {
  buildSourceReadinessAttestation,
  sourceReadinessAssurance
} from "../../../services/source_readiness_attestation.mjs";
import {
  legacyCandidateRejectedFamily,
  requireCanonicalStrategyFamily
} from "../../../services/strategy_family_classifier.mjs";
import {
  isEmpiricalLearningOutcome,
  learningLineageFromDuplicateCheck,
  normalizeLearningLineage,
  normalizeLearningOutcome
} from "../../../services/autonomous_loop/learning_lineage.mjs";
import {
  duplicateAlphaCatalogHydrationKey,
  resolveDuplicateAlphaVariantLifecycleEvidence,
  selectDuplicateAlphaLifecycleConflict
} from "../../../services/autonomous_loop/duplicate_alpha_policy.mjs";
import {
  adoptedLessonProjection,
  authoritativeLessonEvidence,
  completedLessonProjection,
  failedLessonProjection,
  lessonProjectionInputSha256,
  pendingLessonProjection
} from "../../../services/lesson_projection_state.mjs";
import {
  mapWithConcurrency,
  withLessonProjectionLock
} from "../../../services/lesson_projection_maintenance.mjs";
import {
  alphaCorePolicyVersion,
  canonicalAlphaCoreComponents,
  canonicalAlphaCoreText,
  canonicalAlphaFingerprint,
  canonicalAlphaText,
  canonicalAlphaTokenCount,
  effectiveAlphaSignature,
  hasNontrivialAlphaCore,
  materializedAlphaCore
} from "../../../services/alpha_core_v3.mjs";

const require = createRequire(import.meta.url);
const dotenvLoad = loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(process.cwd(), ".env")));
const workspaceRoot = resolve(process.env.TIRO_WORKSPACE_ROOT || process.cwd());
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
const riskProfilePath = join(workspaceRoot, "config", "risk_profiles", "RISK-001.json");
const budget = createBudgetManager({ localWorkRoot, env: process.env });
const logRootPath = join(localWorkRoot, "logs");
const legacyToolLogPath = join(logRootPath, "tool_calls.jsonl");
const logRetentionDays = positiveNumber(process.env.TIRO_LOG_RETENTION_DAYS, 3);
const logCleanupIntervalMs = 60 * 60 * 1000;
let requestSequence = 0;
let lastLogCleanupAt = 0;
let lastLogCleanupResult = null;

const requiredEnvKeys = [
  "DEEPSEEK_API_KEY",
  "DEEPINFRA_API_KEY",
  "UNIFUNCS_API_KEY",
  "TENCENTCLOUD_SECRET_ID",
  "TENCENTCLOUD_SECRET_KEY",
  "TENCENT_COS_BUCKET",
  "TENCENT_COS_REGION",
  "POSTGRES_DSN",
  "CLOUDFLARE_ACCOUNT_ID",
  "CLOUDFLARE_API_TOKEN",
  "CLOUDFLARE_VECTORIZE_INDEX"
];

const portfolioCorrelationExcludedStatuses = ["candidate", "rejected"];
const portfolioCorrelationExcludedFamily = "portfolio_ea";
const alphaPortfolioReferenceStatuses = new Set([
  "under_review",
  "standby",
  "active",
  "watchlist",
  "retired"
]);
const alphaLifecycleCohorts = Object.freeze([
  "portfolio_reference",
  "candidate",
  "rejected",
  "unknown"
]);
const legacyFamilyCompatibilityStatuses = new Set(["candidate", "rejected"]);
const legacyCandidateRejectedFamilyNames = Object.freeze([
  "opening range breakout",
  "breakout scalping",
  "momentum scalping"
]);
const legacyCandidateRejectedFamilyAliases = Object.freeze(
  legacyCandidateRejectedFamilyNames.map((family) => Object.freeze([
    family,
    legacyCandidateRejectedFamily(family)
  ]))
);

const plannedLocalWorkDirs = [
  "strategies",
  "temp_builds",
  "runs",
  "parsed_reports",
  "optimization_reports",
  "trait_sheets",
  "memory",
  "weekly_refresh",
  "review_bundles",
  "source_verifications",
  "operator_summaries",
  "control",
  "control/mt5_locks",
  "operator_inbox",
  "operator_inbox/strategy_ideas",
  "operator_inbox/corrections",
  "agent_queue",
  "operator_responses",
  "operator_responses/strategy_ideas",
  "operator_responses/corrections",
  "resource_reports",
  "budget",
  "budget/provider_usage",
  "logs",
  "logs/agent_steps",
  "logs/tool_calls"
];

function ensureDir(path) {
  mkdirSync(path, { recursive: true });
}

function positiveNumber(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? number : fallback;
}

function positiveInteger(value, fallback) {
  const number = Number(value);
  return Number.isInteger(number) && number > 0 ? number : fallback;
}

function loadDotEnv(path) {
  const result = {
    path,
    exists: existsSync(path),
    loaded_keys: [],
    skipped_existing_keys: []
  };

  if (!result.exists) return result;

  const lines = readFileSync(path, "utf8").split(/\r?\n/);
  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;

    const match = trimmed.match(/^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/);
    if (!match) continue;

    const [, key, rawValue] = match;
    if (process.env[key] !== undefined) {
      result.skipped_existing_keys.push(key);
      continue;
    }

    process.env[key] = normalizeDotEnvValue(rawValue);
    result.loaded_keys.push(key);
  }

  return result;
}

function normalizeDotEnvValue(rawValue) {
  let value = rawValue.trim();
  const quote = value[0];
  if ((quote === "\"" || quote === "'") && value.endsWith(quote)) {
    value = value.slice(1, -1);
  }
  if (quote === "\"") {
    value = value.replace(/\\n/g, "\n").replace(/\\r/g, "\r").replace(/\\"/g, "\"");
  }
  return value;
}

function readJson(path) {
  return JSON.parse(readFileSync(path, "utf8"));
}

function readTextFileAuto(path) {
  return decodeMt5LogBuffer(readFileSync(path)).replace(/^\uFEFF/, "");
}

function readTerminalProfiles() {
  const profilePath = process.env.MT5_TERMINAL_PROFILE_PATH || join(workspaceRoot, "config", "mt5", "terminal_profiles.json");
  const fallbackPath = join(workspaceRoot, "config", "mt5", "terminal_profiles.example.json");
  const resolvedPath = existsSync(profilePath) ? profilePath : fallbackPath;
  const config = existsSync(resolvedPath) ? readJson(resolvedPath) : { profiles: [] };
  return {
    path: resolvedPath,
    profiles: Array.isArray(config.profiles) ? config.profiles : []
  };
}

function selectTerminalProfile(profileId) {
  const { path, profiles } = readTerminalProfiles();
  const profile = profileId ? profiles.find((item) => item.id === profileId) : profiles[0];
  return {
    path,
    profile
  };
}

function writeJson(path, value) {
  writeJsonAtomic(path, value);
}

function writeText(path, value) {
  ensureDir(dirname(path));
  writeFileSync(path, value);
}

function sha256Text(value) {
  return createHash("sha256").update(value).digest("hex");
}

function sha256File(path) {
  return createHash("sha256").update(readFileSync(path)).digest("hex");
}

function nowIso() {
  return new Date().toISOString();
}

function sleep(ms) {
  return new Promise((resolveSleep) => setTimeout(resolveSleep, ms));
}

function nextRequestId() {
  requestSequence += 1;
  return `REQ-${Date.now()}-${String(requestSequence).padStart(4, "0")}`;
}

function ok(data = {}, artifacts = [], requestId = nextRequestId()) {
  return {
    content: [
      {
        type: "text",
        text: JSON.stringify(
          {
            ok: true,
            request_id: requestId,
            data,
            artifacts,
            errors: []
          },
          null,
          2
        )
      }
    ]
  };
}

function fail(message, details = {}, requestId = nextRequestId()) {
  return {
    content: [
      {
        type: "text",
        text: JSON.stringify(
          {
            ok: false,
            request_id: requestId,
            data: details,
            artifacts: [],
            errors: [{ message }]
          },
          null,
          2
        )
      }
    ],
    isError: true
  };
}

function localArtifact(path) {
  return {
    uri: `local://${path}`,
    path,
    sha256: existsSync(path) && statSync(path).isFile() ? sha256File(path) : null
  };
}

function cosArtifact(upload) {
  return {
    uri: upload.cos_uri,
    path: upload.key,
    sha256: upload.sha256,
    etag: upload.etag || null,
    request_id: upload.request_id || null
  };
}

function safeId(value, fallback = "item") {
  return String(value || fallback).replace(/[^A-Za-z0-9_.-]/g, "_");
}

function withMq5Extension(value) {
  return value.toLowerCase().endsWith(".mq5") ? value : `${value}.mq5`;
}

function normalizeTesterExpertPath(value) {
  return String(value)
    .replace(/^Experts[\\/]/i, "")
    .replace(/\.ex5$/i, "")
    .replaceAll("/", "\\");
}

function normalizeTesterModel(value) {
  const model = String(value).toLowerCase();
  const models = {
    every_tick: "0",
    everytick: "0",
    ticks: "0",
    ohlc: "1",
    m1_ohlc: "1",
    "1_minute_ohlc": "1",
    open_price: "2",
    open_prices: "2",
    math: "3",
    math_calculations: "3",
    real_ticks: "4"
  };
  return models[model] || String(value);
}

function normalizeTesterModelLabel(value) {
  const model = String(value || "").toLowerCase();
  const models = {
    "0": "every_tick",
    every_tick: "every_tick",
    everytick: "every_tick",
    ticks: "every_tick",
    "1": "ohlc",
    ohlc: "ohlc",
    m1_ohlc: "ohlc",
    "1_minute_ohlc": "ohlc",
    "2": "open_price",
    open_price: "open_price",
    open_prices: "open_price",
    "3": "math_calculations",
    math: "math_calculations",
    math_calculations: "math_calculations",
    "4": "real_ticks",
    real_ticks: "real_ticks"
  };
  return models[model] || String(value || "ohlc");
}

function boolIni(value) {
  return value ? "1" : "0";
}

function truthyEnvValue(value) {
  return /^(1|true|yes|on)$/i.test(String(value || ""));
}

function normalizeCosBucket(value) {
  try {
    const url = new URL(value);
    return url.hostname.split(".")[0];
  } catch {
    return value;
  }
}

function cosPublicEndpoint(bucket, region, key) {
  return `https://${bucket}.cos.${region}.myqcloud.com/${encodeCosKey(key)}`;
}

function encodeCosKey(key) {
  return String(key)
    .split("/")
    .map((part) => encodeURIComponent(part))
    .join("/");
}

function requireCosConfig() {
  const missing = ["TENCENTCLOUD_SECRET_ID", "TENCENTCLOUD_SECRET_KEY", "TENCENT_COS_BUCKET", "TENCENT_COS_REGION"].filter((key) => !process.env[key]);
  if (missing.length > 0) {
    throw new Error(`Missing Tencent COS env: ${missing.join(", ")}`);
  }
  return {
    secretId: process.env.TENCENTCLOUD_SECRET_ID,
    secretKey: process.env.TENCENTCLOUD_SECRET_KEY,
    bucket: normalizeCosBucket(process.env.TENCENT_COS_BUCKET),
    region: process.env.TENCENT_COS_REGION
  };
}

function createCosClient() {
  const COS = require("cos-nodejs-sdk-v5");
  const config = requireCosConfig();
  return {
    config,
    cos: new COS({
      SecretId: config.secretId,
      SecretKey: config.secretKey
    })
  };
}

async function uploadBufferToCos({ key, body, contentType = "application/octet-stream", sha256 }) {
  const { config, cos } = createCosClient();
  const data = await new Promise((resolveUpload, reject) => {
    cos.putObject(
      {
        Bucket: config.bucket,
        Region: config.region,
        Key: key,
        Body: Buffer.isBuffer(body) ? body : Buffer.from(String(body)),
        ContentType: contentType
      },
      (error, result) => (error ? reject(error) : resolveUpload(result))
    );
  });
  return {
    provider: "tencent_cos",
    bucket: config.bucket,
    region: config.region,
    key,
    cos_uri: `cos://${config.bucket}/${key}`,
    https_url: cosPublicEndpoint(config.bucket, config.region, key),
    sha256,
    etag: data.ETag || data.ETag,
    request_id: data.headers?.["x-cos-request-id"] || data.RequestId || null,
    status_code: data.statusCode || data.status || null
  };
}

async function downloadTextFromCosUri(uri) {
  const key = cosKeyFromUri(uri);
  if (!key) throw new Error(`Invalid COS URI: ${uri}`);
  const { config, cos } = createCosClient();
  const data = await new Promise((resolveDownload, reject) => {
    cos.getObject(
      {
        Bucket: config.bucket,
        Region: config.region,
        Key: key
      },
      (error, result) => (error ? reject(error) : resolveDownload(result))
    );
  });
  return Buffer.isBuffer(data.Body) ? data.Body.toString("utf8") : String(data.Body || "");
}

async function uploadFileToCos(path, key, kind = "artifact") {
  const body = readFileSync(path);
  return uploadBufferToCos({
    key,
    body,
    contentType: contentTypeForPath(path, kind),
    sha256: sha256File(path)
  });
}

async function uploadFileToCosDedupedByArtifact(path, key, kind, artifactKind) {
  const sha256 = sha256File(path);
  const existing = await findExistingCosArtifactBySha(artifactKind, sha256);
  if (existing?.uri) {
    const { config } = createCosClient();
    return {
      provider: "tencent_cos",
      bucket: config.bucket,
      region: config.region,
      key,
      cos_uri: existing.uri,
      https_url: cosPublicEndpoint(config.bucket, config.region, cosKeyFromUri(existing.uri) || key),
      sha256,
      etag: null,
      request_id: null,
      status_code: null,
      deduplicated: true,
      deduplicated_from_artifact_id: existing.artifact_id || null
    };
  }
  return uploadFileToCos(path, key, kind);
}

async function findExistingCosArtifactBySha(kind, sha256) {
  if (!process.env.POSTGRES_DSN || !kind || !sha256) return null;
  try {
    return await withDb(async (client) => {
      const result = await client.query(
        `
          SELECT artifact_id, uri
          FROM artifact
          WHERE kind = $1
            AND sha256 = $2
            AND uri LIKE 'cos://%'
          ORDER BY created_at ASC
          LIMIT 1
        `,
        [kind, sha256]
      );
      return result.rows[0] || null;
    });
  } catch {
    return null;
  }
}

function cosKeyFromUri(uri) {
  const match = String(uri || "").match(/^cos:\/\/[^/]+\/(.+)$/i);
  return match?.[1] || "";
}

function contentTypeForPath(path, kind) {
  const lower = path.toLowerCase();
  if (lower.endsWith(".mq5") || lower.endsWith(".set") || lower.endsWith(".log") || lower.endsWith(".txt")) return "text/plain; charset=utf-8";
  if (lower.endsWith(".json")) return "application/json";
  if (lower.endsWith(".xml")) return "application/xml";
  if (lower.endsWith(".md")) return "text/markdown; charset=utf-8";
  if (kind === "chart") return "image/png";
  return "application/octet-stream";
}

function artifactKey(kind, path) {
  const base = basename(path).replace(/[^A-Za-z0-9_.-]/g, "_");
  const stamp = new Date().toISOString().replace(/[:.]/g, "-");
  return `artifacts/${safeId(kind)}/${stamp}-${base}`;
}

function explicitArtifactKey(value) {
  const key = String(value || "").trim().replace(/\\/g, "/").replace(/^\/+/, "");
  if (!key || key.includes("\0")) return "";
  if (key.split("/").some((part) => part === "..")) return "";
  return key;
}

function jsonb(value, fallback = {}) {
  return JSON.stringify(value ?? fallback);
}

function idFromParts(prefix, parts) {
  return `${safeId(prefix)}_${sha256Text(parts.map((part) => String(part ?? "")).join("|")).slice(0, 24)}`;
}

function postgresClientConfig() {
  const dsn = process.env.POSTGRES_DSN || "";
  const normalized = normalizePostgresDsn(dsn);
  if (typeof normalized === "string") {
    return {
      connectionString: normalized,
      ssl: sslConfig(dsn),
      connectionTimeoutMillis: 10000
    };
  }
  return {
    ...normalized,
    ssl: normalized.ssl || sslConfig(dsn),
    connectionTimeoutMillis: 10000
  };
}

function normalizePostgresDsn(dsn) {
  const trimmed = dsn.trim();
  if (/^postgres(?:ql)?:\/\//i.test(trimmed)) {
    return trimmed;
  }

  const keyValueBody = trimmed
    .replace(/^pgsql:\/\//i, "")
    .replace(/^pgsql:/i, "")
    .replace(/^postgres(?:ql)?:/i, "");

  if (!/(^|;)host\s*=/.test(keyValueBody)) {
    return trimmed;
  }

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

function sslConfig(dsn) {
  if (/sslmode=(require|verify-ca|verify-full)/i.test(dsn) || /ssl=true/i.test(dsn)) {
    return { rejectUnauthorized: false };
  }
  return undefined;
}

async function withDb(fn) {
  if (!process.env.POSTGRES_DSN) {
    return null;
  }
  const client = new pg.Client(postgresClientConfig());
  await client.connect();
  try {
    return await fn(client);
  } finally {
    await client.end();
  }
}

async function withDbTransaction(fn) {
  return withDb(async (client) => {
    await client.query("BEGIN");
    try {
      const result = await fn(client);
      await client.query("COMMIT");
      return result;
    } catch (error) {
      await client.query("ROLLBACK").catch(() => {});
      throw error;
    }
  });
}

async function dbRowExists(client, table, column, value) {
  if (!value) return false;
  const result = await client.query(`SELECT 1 FROM ${table} WHERE ${column} = $1 LIMIT 1`, [value]);
  return result.rowCount > 0;
}

async function optionalExistingStrategyId(client, strategyId) {
  return await dbRowExists(client, "strategy", "strategy_id", strategyId) ? strategyId : null;
}

async function optionalExistingVariantId(client, variantId) {
  return await dbRowExists(client, "strategy_variant", "variant_id", variantId) ? variantId : null;
}

async function dbWriteWorkflowEvent(client, { event_id, strategy_id, variant_id, state, status, payload_json }) {
  await client.query(
    `
      INSERT INTO workflow_event (event_id, strategy_id, variant_id, state, status, payload_json)
      VALUES ($1, $2, $3, $4, $5, $6::jsonb)
      ON CONFLICT (event_id)
      DO UPDATE SET status = EXCLUDED.status, payload_json = EXCLUDED.payload_json
    `,
    [event_id, strategy_id || null, variant_id || null, state, status, jsonb(payload_json)]
  );
  return event_id;
}

function portfolioRebalanceActionFromEvent(row) {
  if (!row) return null;
  const payload = plainObject(row.payload_json);
  const jobStatus = String(payload.job_status || "").trim().toLowerCase()
    || (row.status === "started" ? "queued" : row.status === "skipped" ? "cancelled" : row.status);
  return {
    event_id: row.event_id,
    action_id: payload.action_id || null,
    strategy_id: row.strategy_id || null,
    variant_id: row.variant_id || null,
    status: jobStatus,
    database_status: row.status,
    state: row.state,
    created_at: row.created_at,
    ...payload
  };
}

async function dbPortfolioRebalanceAction(client, actionId, { forUpdate = false } = {}) {
  const result = await client.query(
    `
      SELECT event_id, strategy_id, variant_id, state, status, payload_json, created_at
      FROM workflow_event
      WHERE state IN ('portfolio_ea.rebalance', 'portfolio_ea.rebalanced')
        AND payload_json->>'action_id' = $1
      ORDER BY
        CASE status WHEN 'completed' THEN 0 WHEN 'failed' THEN 1 WHEN 'skipped' THEN 2 ELSE 3 END,
        created_at DESC,
        event_id DESC
      LIMIT 1
      ${forUpdate ? "FOR UPDATE" : ""}
    `,
    [actionId]
  );
  return result.rows[0] || null;
}

async function dbFinalizePortfolioRebalanceFailure(client, { actionId, status, error, completedAt }) {
  const existing = await dbPortfolioRebalanceAction(client, actionId, { forUpdate: true });
  if (!existing) throw new Error(`Portfolio rebalance action was not found: ${actionId}.`);
  if (["completed", "failed", "skipped"].includes(existing.status)) {
    return portfolioRebalanceActionFromEvent(existing);
  }
  const payload = {
    ...plainObject(existing.payload_json),
    job_status: status,
    result_status: "portfolio_ea_rebalance_failed",
    completed_at: completedAt,
    error,
    canonical_state: "previous_variant_unchanged",
    artifact: { status }
  };
  const updated = await client.query(
    `
      UPDATE workflow_event
      SET status = $2,
          payload_json = $3::jsonb
      WHERE event_id = $1
      RETURNING event_id, strategy_id, variant_id, state, status, payload_json, created_at
    `,
    [existing.event_id, status === "cancelled" ? "skipped" : "failed", jsonb(payload)]
  );
  return portfolioRebalanceActionFromEvent(updated.rows[0]);
}

async function dbUpsertFilterEvaluation(client, record) {
  const backboneOnly = plainObject(record.backbone_only_metrics);
  const backbonePlusFilter = plainObject(record.backbone_plus_filter_metrics);
  const tradesBefore = integerOrNull(metricValue(backboneOnly, ["total_trades", "trade_count", "deal_count"]));
  const tradesAfter = integerOrNull(metricValue(backbonePlusFilter, ["total_trades", "trade_count", "deal_count"]));
  const tradesRemovedPct = Number.isFinite(tradesBefore) && tradesBefore > 0 && Number.isFinite(tradesAfter)
    ? Number((((tradesBefore - tradesAfter) / tradesBefore) * 100).toFixed(6))
    : null;
  const backboneOnlyProfitFactor = metricValue(backboneOnly, ["profit_factor"]);
  const backbonePlusFilterProfitFactor = metricValue(backbonePlusFilter, ["profit_factor"]);
  const profitFactorImprovement = Number.isFinite(backboneOnlyProfitFactor) && Number.isFinite(backbonePlusFilterProfitFactor)
    ? Number((backbonePlusFilterProfitFactor - backboneOnlyProfitFactor).toFixed(6))
    : null;
  const drawdownKeys = [
    "equity_drawdown_relative",
    "balance_drawdown_relative",
    "relative_drawdown_pct",
    "max_relative_drawdown_pct",
    "drawdown"
  ];
  const backboneOnlyDrawdown = metricValue(backboneOnly, drawdownKeys);
  const backbonePlusFilterDrawdown = metricValue(backbonePlusFilter, drawdownKeys);
  const drawdownImprovement = Number.isFinite(backboneOnlyDrawdown) && Number.isFinite(backbonePlusFilterDrawdown)
    ? Number((backboneOnlyDrawdown - backbonePlusFilterDrawdown).toFixed(6))
    : null;
  const sourceSha256 = String(record.threshold_stability?.source_sha256 || "");
  const filterEvaluationId = idFromParts("filter_eval", [
    record.strategy_id,
    record.variant_id,
    record.condition_id || "",
    record.filter_name,
    record.threshold_tested,
    sourceSha256
  ]);

  await client.query(
    `
      INSERT INTO filter_evaluation (
        filter_evaluation_id, strategy_id, variant_id, filter_name, threshold_tested,
        backbone_only_metrics_json, backbone_plus_filter_metrics_json,
        trades_before, trades_after, trades_removed_pct, profit_factor_improvement,
        drawdown_improvement, threshold_stability_json, accepted, rationale
      )
      VALUES (
        $1, $2, $3, $4, $5, $6::jsonb, $7::jsonb,
        $8, $9, $10, $11, $12, $13::jsonb, $14, $15
      )
      ON CONFLICT (filter_evaluation_id)
      DO UPDATE SET
        backbone_only_metrics_json = EXCLUDED.backbone_only_metrics_json,
        backbone_plus_filter_metrics_json = EXCLUDED.backbone_plus_filter_metrics_json,
        trades_before = EXCLUDED.trades_before,
        trades_after = EXCLUDED.trades_after,
        trades_removed_pct = EXCLUDED.trades_removed_pct,
        profit_factor_improvement = EXCLUDED.profit_factor_improvement,
        drawdown_improvement = EXCLUDED.drawdown_improvement,
        threshold_stability_json = EXCLUDED.threshold_stability_json,
        accepted = EXCLUDED.accepted,
        rationale = EXCLUDED.rationale
    `,
    [
      filterEvaluationId,
      record.strategy_id,
      record.variant_id,
      record.filter_name,
      record.threshold_tested || "",
      jsonb(backboneOnly),
      jsonb(backbonePlusFilter),
      tradesBefore,
      tradesAfter,
      tradesRemovedPct,
      profitFactorImprovement,
      drawdownImprovement,
      jsonb(record.threshold_stability),
      Boolean(record.accepted),
      record.rationale || ""
    ]
  );

  return {
    filter_evaluation_id: filterEvaluationId,
    trades_before: tradesBefore,
    trades_after: tradesAfter,
    trades_removed_pct: tradesRemovedPct,
    profit_factor_improvement: profitFactorImprovement,
    drawdown_improvement: drawdownImprovement
  };
}

async function dbWriteArtifact(client, { artifact_id, strategy_id, variant_id, run_id, kind, uri, sha256, temporary = false }) {
  await client.query(
    `
      INSERT INTO artifact (artifact_id, strategy_id, variant_id, run_id, kind, uri, sha256, temporary)
      VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
      ON CONFLICT (artifact_id)
      DO UPDATE SET
        strategy_id = EXCLUDED.strategy_id,
        variant_id = EXCLUDED.variant_id,
        run_id = EXCLUDED.run_id,
        kind = EXCLUDED.kind,
        uri = EXCLUDED.uri,
        sha256 = EXCLUDED.sha256,
        temporary = EXCLUDED.temporary
    `,
    [artifact_id, strategy_id || null, variant_id || null, run_id || null, kind, uri, sha256, temporary]
  );
  return artifact_id;
}

function variantDisplayName(variantId, explicitName = "") {
  const explicit = String(explicitName || "").trim();
  if (explicit) return explicit;
  const value = String(variantId || "").trim();
  const suffix = value.match(/(?:^|[-_])(V\d+)$/i);
  return suffix ? suffix[1].toUpperCase() : value;
}

function normalizeStrategyName(value, fallback) {
  const normalized = String(value || fallback || "").replace(/\s+/g, "").trim();
  return normalized || String(fallback || "Strategy").trim() || "Strategy";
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

  throw new Error(`Could not find a unique strategy name for ${baseName}.`);
}

function defaultBrokerProfile() {
  return {
    broker: "IC Markets",
    account_type: "Raw",
    server_time: "GMT+2/GMT+3"
  };
}

function defaultDataPolicy() {
  return {
    allowed_data: ["broker_price_series", "broker_time_series"],
    forbidden_data: ["volume", "tick_volume", "real_volume", "external_data", "machine_learning", "news", "sentiment", "economic_calendar"]
  };
}

function normalizedStrategyAlphaSignature(value, record = {}) {
  const strategyFamily = String(record.strategy_family || "").trim();
  const alpha = value && typeof value === "object" && !Array.isArray(value) ? value : {};
  return {
    ...alpha,
    ...(strategyFamily ? { family: strategyFamily } : {}),
    ...(record.intended_asset ? { asset: record.intended_asset } : {}),
    ...(record.intended_timeframe ? { timeframe: record.intended_timeframe } : {}),
    ...(record.backbone_name ? { backbone: record.backbone_name } : {}),
    ...(record.rule_summary ? { entry_rule: record.rule_summary } : {}),
    ...(hasObjectKeys(plainObject(record.backbone_rules)) ? { rules: plainObject(record.backbone_rules) } : {}),
    ...(Array.isArray(record.filters)
      ? {
        filters: record.filters
          .map((filter) => typeof filter === "string"
            ? filter
            : filter?.name || filter?.rule || filter?.condition || "")
          .filter(Boolean)
      }
      : {})
  };
}

async function dbWriteStrategyVariant(client, record) {
  const variantName = variantDisplayName(record.variant_id, record.variant_name);
  const existingName = (await client.query("SELECT name FROM strategy WHERE strategy_id=$1",[record.strategy_id])).rows[0]?.name;
  const requestedName = generalIdeaName(record);
  const strategyName = existingName || (await resolveUniqueStrategyName(client,record.strategy_id,requestedName)).strategy_name;
  const alphaSignature = normalizedStrategyAlphaSignature(record.alpha_signature, record);
  const alphaCore = materializedAlphaCore(alphaSignature, record);
  const duplicateAlphaCheck = plainObject(record.duplicate_alpha_check);
  await assertFreshAlphaCoreClaimAvailable(client, {
    ...record,
    duplicate_alpha_check: duplicateAlphaCheck
  }, alphaCore);
  await client.query(
    `
      INSERT INTO strategy (
        strategy_id, current_variant_id, name, strategy_family, hypothesis, logic_summary,
        rule_summary, backbone_name, backbone_narrative, backbone_rules_json,
        backbone_tunables_json, alpha_signature_json, alpha_core_policy_version,
        alpha_core_hash, alpha_core_components_json, filters_json, filter_rationale,
        symbols, timeframes, updated_at
      )
      VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11::jsonb,
              $12::jsonb, $13, $14, $15::jsonb, $16::jsonb, $17, $18::jsonb,
              $19::jsonb, now())
      ON CONFLICT (strategy_id)
      DO UPDATE SET
        current_variant_id = EXCLUDED.current_variant_id,
        name = strategy.name,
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
        filters_json = EXCLUDED.filters_json,
        filter_rationale = EXCLUDED.filter_rationale,
        symbols = EXCLUDED.symbols,
        timeframes = EXCLUDED.timeframes,
        updated_at = now()
    `,
    [
      record.strategy_id,
      record.variant_id,
      strategyName,
      record.strategy_family || "",
      originalIdeaSummary(record),
      record.logic_summary || "",
      record.rule_summary || "",
      record.backbone_name || "",
      record.backbone_narrative || "",
      jsonb(record.backbone_rules),
      jsonb(record.backbone_tunables),
      jsonb(alphaSignature),
      alphaCore.policy_version,
      alphaCore.core_hash,
      jsonb(alphaCore.core_components),
      jsonb(record.filters, []),
      record.filter_rationale || "",
      jsonb(record.intended_asset ? [record.intended_asset] : [], []),
      jsonb(record.intended_timeframe ? [record.intended_timeframe] : [], [])
    ]
  );

  await client.query(
    `
      INSERT INTO strategy_variant (
        variant_id, strategy_id, parent_variant_id, variant_name, strategy_name, strategy_family, intended_asset, intended_timeframe,
        mq5_cos_uri, mq5_sha256, parameter_manifest_json, alpha_signature_json,
        alpha_core_policy_version, alpha_core_hash, alpha_core_components_json,
        duplicate_alpha_check_json, backbone_filter_manifest_json,
        broker_profile_json, data_policy_json, time_source, validation_json, source_verification_json,
        source_verified_sha256, source_verified_at, change_rationale
      )
      VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb,
              $12::jsonb, $13, $14, $15::jsonb, $16::jsonb, $17::jsonb,
              $18::jsonb, $19::jsonb, $20, $21::jsonb, $22::jsonb, $23, $24, $25)
      ON CONFLICT (variant_id)
      DO UPDATE SET
        parent_variant_id = COALESCE(EXCLUDED.parent_variant_id, strategy_variant.parent_variant_id),
        variant_name = EXCLUDED.variant_name,
        strategy_name = EXCLUDED.strategy_name,
        strategy_family = EXCLUDED.strategy_family,
        intended_asset = EXCLUDED.intended_asset,
        intended_timeframe = EXCLUDED.intended_timeframe,
        mq5_cos_uri = COALESCE(NULLIF(EXCLUDED.mq5_cos_uri, ''), strategy_variant.mq5_cos_uri),
        mq5_sha256 = COALESCE(NULLIF(EXCLUDED.mq5_sha256, ''), strategy_variant.mq5_sha256),
        parameter_manifest_json = EXCLUDED.parameter_manifest_json,
        alpha_signature_json = EXCLUDED.alpha_signature_json,
        alpha_core_policy_version = EXCLUDED.alpha_core_policy_version,
        alpha_core_hash = EXCLUDED.alpha_core_hash,
        alpha_core_components_json = EXCLUDED.alpha_core_components_json,
        duplicate_alpha_check_json = CASE
          WHEN EXCLUDED.duplicate_alpha_check_json = '{}'::jsonb THEN strategy_variant.duplicate_alpha_check_json
          ELSE EXCLUDED.duplicate_alpha_check_json
        END,
        backbone_filter_manifest_json = EXCLUDED.backbone_filter_manifest_json,
        broker_profile_json = EXCLUDED.broker_profile_json,
        data_policy_json = EXCLUDED.data_policy_json,
        time_source = EXCLUDED.time_source,
        validation_json = EXCLUDED.validation_json,
        source_verification_json = EXCLUDED.source_verification_json,
        source_verified_sha256 = EXCLUDED.source_verified_sha256,
        source_verified_at = EXCLUDED.source_verified_at,
        change_rationale = EXCLUDED.change_rationale
    `,
    [
      record.variant_id,
      record.strategy_id,
      record.parent_variant_id || null,
      variantName,
      strategyName,
      record.strategy_family || "",
      record.intended_asset || "",
      record.intended_timeframe || "",
      record.mq5_cos_uri,
      record.mq5_sha256,
      jsonb(record.parameter_manifest),
      jsonb(alphaSignature),
      alphaCore.policy_version,
      alphaCore.core_hash,
      jsonb(alphaCore.core_components),
      jsonb(duplicateAlphaCheck),
      jsonb({
        backbone_name: record.backbone_name || "",
        backbone_rules: record.backbone_rules || {},
        backbone_tunables: record.backbone_tunables || {},
        filters: record.filters || [],
        filter_rationale: record.filter_rationale || "",
        transferability_scope: record.transferability_scope || "condition_specific",
        transferability_rationale: record.transferability_rationale || "",
        alpha_signature: alphaSignature
      }),
      jsonb(record.broker_profile),
      jsonb(record.data_policy),
      record.time_source || "TimeTradeServer",
      jsonb(record.validation),
      jsonb(record.source_verification),
      record.source_verified_sha256 || "",
      record.source_verified_at || null,
      record.change_rationale || ""
    ]
  );
}

async function assertFreshAlphaCoreClaimAvailable(client, record, alphaCore) {
  if (!acceptedV1AlphaCatalogEligible(record)) return { checked: false, reason: "not_accepted_fresh_v1" };
  const core = plainObject(alphaCore?.core_components);
  const coreHash = String(alphaCore?.core_hash || "");
  if (alphaCore?.policy_version !== alphaCorePolicyVersion
    || !coreHash
    || !hasNontrivialAlphaCore(core)) {
    throw new Error("Accepted fresh strategy is missing a nontrivial lifecycle core.");
  }

  await client.query(
    "SELECT pg_advisory_xact_lock(hashtextextended($1::text, 0))",
    [`${alphaCorePolicyVersion}:${coreHash}`]
  );
  await assertAlphaCoreMaterializationComplete(client);
  const existing = await client.query(
    `
      SELECT
        catalog.*,
        COALESCE((
          SELECT sc.status
          FROM strategy_condition sc
          WHERE sc.strategy_id = catalog.strategy_id
            AND sc.variant_id = catalog.variant_id
          ORDER BY CASE sc.status
            WHEN 'stored_for_review' THEN 5
            WHEN 'forward_passed' THEN 4
            WHEN 'optimized_passed' THEN 3
            WHEN 'broad_approved' THEN 2
            WHEN 'broad_candidate' THEN 1
            ELSE 0
          END DESC, sc.updated_at DESC, sc.condition_id
          LIMIT 1
        ), '') AS best_condition_status,
        COALESCE((
          SELECT l.evidence_json->'learning_outcome'
          FROM lesson l
          WHERE l.strategy_id = catalog.strategy_id
            AND l.variant_id = catalog.variant_id
            AND l.evidence_json->'learning_outcome' IS NOT NULL
          ORDER BY l.created_at DESC, l.lesson_id DESC
          LIMIT 1
        ), '{}'::jsonb) AS learning_outcome_json
      FROM (
        SELECT
          'strategy'::text AS record_kind,
          s.strategy_id,
          s.current_variant_id AS variant_id,
          s.current_variant_id,
          s.current_status AS strategy_status
        FROM strategy s
        WHERE s.strategy_id <> $1
          AND s.alpha_core_policy_version = $2
          AND s.alpha_core_hash = $3
          AND lower(COALESCE(s.strategy_family, '')) <> 'portfolio_ea'

        UNION ALL

        SELECT
          'strategy_variant'::text AS record_kind,
          sv.strategy_id,
          sv.variant_id,
          s.current_variant_id,
          s.current_status AS strategy_status
        FROM strategy_variant sv
        JOIN strategy s ON s.strategy_id = sv.strategy_id
        WHERE sv.strategy_id <> $1
          AND sv.alpha_core_policy_version = $2
          AND sv.alpha_core_hash = $3
          AND lower(COALESCE(s.strategy_family, '')) <> 'portfolio_ea'
      ) catalog
    `,
    [record.strategy_id, alphaCorePolicyVersion, coreHash]
  );
  const conflicts = existing.rows.map((row) => {
    const inheritedCohort = alphaLifecycleCohort(row.strategy_status, row.best_condition_status);
    const lifecycle = row.record_kind === "strategy_variant"
      ? resolveDuplicateAlphaVariantLifecycleEvidence({
        variant_id: row.variant_id,
        current_variant_id: row.current_variant_id,
        inherited_cohort: inheritedCohort,
        best_condition_status: row.best_condition_status,
        learning_outcome: normalizeLearningOutcome(row.learning_outcome_json)
      })
      : {
        lifecycle_cohort: inheritedCohort,
        lifecycle_basis: "current_strategy"
      };
    return { ...row, ...lifecycle };
  });
  const row = selectDuplicateAlphaLifecycleConflict(conflicts);
  if (row) {
    const error = new Error(
      `Atomic lifecycle-core claim conflict with ${row.strategy_id}${row.variant_id ? `/${row.variant_id}` : ""}.`
    );
    error.code = "ALPHA_CORE_CLAIM_CONFLICT";
    error.conflict = {
      strategy_id: row.strategy_id,
      variant_id: row.variant_id || null,
      strategy_status: row.strategy_status || null,
      lifecycle_cohort: row.lifecycle_cohort,
      lifecycle_basis: row.lifecycle_basis,
      core_policy_version: alphaCorePolicyVersion,
      core_hash: coreHash
    };
    throw error;
  }
  return { checked: true, core_hash: coreHash };
}

async function assertAlphaCoreMaterializationComplete(client) {
  const coverageGap = await client.query(
    `
      SELECT record_kind, strategy_id, variant_id
      FROM (
        SELECT
          'strategy'::text AS record_kind,
          s.strategy_id,
          s.current_variant_id AS variant_id
        FROM strategy s
        WHERE lower(COALESCE(s.strategy_family, '')) <> 'portfolio_ea'
          AND (
            s.alpha_core_policy_version <> $1
            OR s.alpha_core_hash = ''
            OR s.alpha_core_components_json = '{}'::jsonb
          )

        UNION ALL

        SELECT
          'strategy_variant'::text AS record_kind,
          sv.strategy_id,
          sv.variant_id
        FROM strategy_variant sv
        JOIN strategy s ON s.strategy_id = sv.strategy_id
        WHERE lower(COALESCE(s.strategy_family, '')) <> 'portfolio_ea'
          AND (
            sv.alpha_core_policy_version <> $1
            OR sv.alpha_core_hash = ''
            OR sv.alpha_core_components_json = '{}'::jsonb
          )
      ) gaps
      LIMIT 1
    `,
    [alphaCorePolicyVersion]
  );
  if (coverageGap.rows[0]) {
    const gap = coverageGap.rows[0];
    const error = new Error(
      `Alpha-core materialization is incomplete at ${gap.record_kind}:${gap.variant_id || gap.strategy_id}; run the V3 alpha-catalog backfill before accepting a fresh strategy.`
    );
    error.code = "ALPHA_CORE_INDEX_INCOMPLETE";
    error.coverage_gap = gap;
    throw error;
  }
  return { complete: true, policy_version: alphaCorePolicyVersion };
}

async function dbWriteRunAndMetrics(client, record) {
  await client.query(
    `
      INSERT INTO run (
        run_id, strategy_id, variant_id, run_type, symbol, timeframe, from_date, to_date,
        model, status, failure_category, manifest_json, completed_at
      )
      VALUES ($1, $2, $3, $4, $5, $6, $7::date, $8::date, $9, $10, $11, $12::jsonb, $13)
      ON CONFLICT (run_id)
      DO UPDATE SET
        run_type = EXCLUDED.run_type,
        symbol = EXCLUDED.symbol,
        timeframe = EXCLUDED.timeframe,
        from_date = EXCLUDED.from_date,
        to_date = EXCLUDED.to_date,
        model = EXCLUDED.model,
        status = EXCLUDED.status,
        failure_category = EXCLUDED.failure_category,
        manifest_json = EXCLUDED.manifest_json,
        completed_at = EXCLUDED.completed_at
    `,
    [
      record.run_id,
      record.strategy_id,
      record.variant_id,
      record.run_type || "manual_fixture",
      record.symbol || "",
      record.timeframe || "",
      normalizePgDate(record.from_date || "2020.01.01"),
      normalizePgDate(record.to_date || todayPgDate()),
      normalizeTesterModelLabel(record.model || "ohlc"),
      record.status || "completed",
      record.failure_category || null,
      jsonb(record.manifest_json),
      record.completed_at || new Date()
    ]
  );

  if (record.metrics) {
    const metricSnapshotId = idFromParts("metric", [record.run_id, record.window_label || "full"]);
    await client.query(
      `
        INSERT INTO metric_snapshot (
          metric_snapshot_id, run_id, strategy_id, variant_id, window_label,
          profit_factor, trade_count, robust_factor, metrics_json
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb)
        ON CONFLICT (metric_snapshot_id)
        DO UPDATE SET
          metrics_json = EXCLUDED.metrics_json,
          profit_factor = EXCLUDED.profit_factor,
          trade_count = EXCLUDED.trade_count,
          robust_factor = EXCLUDED.robust_factor
      `,
      [
        metricSnapshotId,
        record.run_id,
        record.strategy_id,
        record.variant_id,
        record.window_label || "full",
        numericOrNull(record.metrics.profit_factor),
        integerOrNull(record.metrics.total_trades ?? record.metrics.trade_count ?? record.metrics.deal_count),
        numericOrNull(record.metrics.robust_factor),
        jsonb(record.metrics)
      ]
    );
  }
}

async function dbWriteTrades(client, { run_id, strategy_id, symbol, trades }) {
  for (const [index, trade] of trades.entries()) {
    const tradeId = idFromParts("trade", [run_id, trade.ticket || trade.order || trade.deal || index, JSON.stringify(trade)]);
    const direction = String(trade.type || trade.direction || trade.side || "").toLowerCase() || "unknown";
    await client.query(
      `
        INSERT INTO trade (trade_id, run_id, strategy_id, symbol, direction, open_time, close_time, volume, pnl, raw_json)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb)
        ON CONFLICT (trade_id) DO NOTHING
      `,
      [
        tradeId,
        run_id,
        strategy_id,
        String(trade.symbol || symbol || ""),
        direction,
        normalizePgTimestamp(trade.open_time || trade.time || trade.open || null),
        normalizePgTimestamp(trade.close_time || trade.close || null),
        numericOrNull(trade.lots ?? trade.volume),
        numericOrNull(trade.profit ?? trade.pnl),
        jsonb(trade)
      ]
    );
  }
}

function normalizePgDate(value) {
  return String(value).slice(0, 10).replaceAll(".", "-");
}

function normalizePgTimestamp(value) {
  if (!value) return null;
  return String(value).replace(/^(\d{4})\.(\d{2})\.(\d{2})/, "$1-$2-$3");
}

function todayPgDate() {
  return new Date().toISOString().slice(0, 10);
}

function numericOrNull(value) {
  if (!["number", "string"].includes(typeof value) || (typeof value === "string" && !value.trim())) return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function integerOrNull(value) {
  if (!["number", "string"].includes(typeof value) || (typeof value === "string" && !value.trim())) return null;
  const number = Number(value);
  return Number.isInteger(number) ? number : null;
}

function metricValue(metrics, keys) {
  if (!metrics || typeof metrics !== "object") return null;
  for (const key of keys) {
    const value = metrics[key];
    if (value === undefined || value === null || value === "") continue;
    const number = Number(String(value).replace(/[%\s]/g, ""));
    if (Number.isFinite(number)) return number;
  }
  return null;
}

function conditionMetricSummary(metrics = {}) {
  const profitFactor = metricValue(metrics, ["profit_factor"]);
  const tradeCount = metricValue(metrics, ["total_trades", "trade_count", "deal_count"]);
  const robustFactor = metricValue(metrics, ["robust_factor"]);
  const relativeDrawdown = metricValue(metrics, [
    "equity_drawdown_relative",
    "balance_drawdown_relative",
    "relative_drawdown_pct",
    "max_relative_drawdown_pct",
    "drawdown"
  ]);
  return {
    profit_factor: profitFactor === null ? null : numericOrNull(profitFactor),
    trade_count: tradeCount === null ? null : integerOrNull(tradeCount),
    robust_factor: robustFactor === null ? null : numericOrNull(robustFactor),
    relative_drawdown_pct: relativeDrawdown === null ? null : numericOrNull(relativeDrawdown)
  };
}

function compareNullableMetric(left, right, direction = "desc") {
  const leftNumber = numericOrNull(left);
  const rightNumber = numericOrNull(right);
  if (leftNumber === null && rightNumber === null) return 0;
  if (leftNumber === null) return -1;
  if (rightNumber === null) return 1;
  if (Math.abs(leftNumber - rightNumber) < 1e-9) return 0;
  return direction === "asc"
    ? (leftNumber < rightNumber ? 1 : -1)
    : (leftNumber > rightNumber ? 1 : -1);
}

function isBetterFinalIncumbent(candidate, incumbent) {
  if (!candidate) return false;
  if (!incumbent) return true;
  const candidateSummary = conditionMetricSummary(candidate.metrics || {});
  const incumbentSummary = conditionMetricSummary(incumbent.metrics || {});
  const comparison = compareNullableMetric(candidateSummary.robust_factor, incumbentSummary.robust_factor, "desc")
    || compareNullableMetric(candidateSummary.profit_factor, incumbentSummary.profit_factor, "desc")
    || compareNullableMetric(candidateSummary.trade_count, incumbentSummary.trade_count, "desc")
    || compareNullableMetric(candidateSummary.relative_drawdown_pct, incumbentSummary.relative_drawdown_pct, "asc");
  return comparison > 0;
}

function parseMqlInputDefaults(source) {
  const defaults = {};
  const pattern = /^\s*input\s+(int|double|bool|string|long|uint|ulong)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^;]+);/gim;
  let match;
  while ((match = pattern.exec(String(source || ""))) !== null) {
    defaults[match[2]] = parseMqlLiteral(match[1], match[3]);
  }
  return defaults;
}

function parseMqlLiteral(type, rawValue) {
  const value = String(rawValue || "").replace(/\/\/.*$/g, "").trim();
  const normalizedType = String(type || "").toLowerCase();
  if (normalizedType === "bool") return /^(true|1)$/i.test(value);
  if (normalizedType === "string") return value.replace(/^"|"$/g, "").replace(/\\"/g, "\"");
  const number = Number(value);
  if (!Number.isFinite(number)) return value;
  return ["int", "long", "uint", "ulong"].includes(normalizedType) ? Math.round(number) : number;
}

function resolveMaybeLocalPath(pathValue) {
  const raw = String(pathValue || "").trim();
  if (!raw) return "";
  const withoutScheme = raw.startsWith("local://") ? raw.slice("local://".length) : raw;
  if (/^[A-Za-z]:[\\/]/.test(withoutScheme) || withoutScheme.startsWith("\\\\")) {
    return resolve(withoutScheme);
  }
  return resolve(workspaceRoot, withoutScheme);
}

function firstExistingLocalPath(candidates) {
  for (const candidate of candidates) {
    const resolved = resolveMaybeLocalPath(candidate);
    if (resolved && existsSync(resolved)) return resolved;
  }
  return "";
}

function finalIncumbentSourceCandidates(payload = {}) {
  const reviewBundle = payload.review_bundle && typeof payload.review_bundle === "object" ? payload.review_bundle : {};
  const candidates = [
    reviewBundle.source_path,
    reviewBundle.manifest_path ? readReviewBundleManifestSourcePath(reviewBundle.manifest_path) : "",
    reviewBundle.bundle_dir ? join(resolveMaybeLocalPath(reviewBundle.bundle_dir), "source.mq5") : ""
  ];
  return candidates.filter(Boolean);
}

function readReviewBundleManifestSourcePath(manifestPath) {
  const resolved = resolveMaybeLocalPath(manifestPath);
  if (!resolved || !existsSync(resolved)) return "";
  try {
    const manifest = readJson(resolved);
    return manifest?.source_path || "";
  } catch {
    return "";
  }
}

async function sourceTextFromFinalIncumbentPayload(payload = {}) {
  const sourcePath = firstExistingLocalPath(finalIncumbentSourceCandidates(payload));
  if (sourcePath) {
    return {
      source_text: readTextFileAuto(sourcePath),
      source_path: sourcePath,
      source_sha256: sha256File(sourcePath),
      source_origin: "local_review_bundle"
    };
  }
  const sourceUri = payload.final_mq5_cos_uri || payload.review_bundle?.source_cos_uri || "";
  if (sourceUri) {
    const sourceText = await downloadTextFromCosUri(sourceUri);
    return {
      source_text: sourceText,
      source_path: "",
      source_sha256: sha256Text(sourceText),
      source_origin: "cos"
    };
  }
  return {
    source_text: "",
    source_path: "",
    source_sha256: "",
    source_origin: "missing"
  };
}

function sqlTextLiteral(value) {
  return `'${String(value ?? "").replaceAll("'", "''")}'`;
}

function statusScopedLegacyFamilySql(familyExpression, statusExpression) {
  const aliasCases = legacyCandidateRejectedFamilyAliases
    .map(([legacyFamily, canonicalFamily]) => (
      `WHEN ${sqlTextLiteral(legacyFamily)} THEN ${sqlTextLiteral(canonicalFamily)}`
    ))
    .join("\n                ");
  return `
            CASE
              WHEN lower(btrim(COALESCE(${statusExpression}, ''))) IN ('candidate', 'rejected') THEN
                CASE lower(btrim(${familyExpression}))
                  ${aliasCases}
                  ELSE ${familyExpression}
                END
              ELSE ${familyExpression}
            END
  `.trim();
}

function searchYieldThresholds() {
  const riskProfile = existsSync(riskProfilePath) ? readJson(riskProfilePath) : {};
  const broadMinProfitFactor = numericOrNull(process.env.TIRO_AUTONOMOUS_MIN_PROFIT_FACTOR)
    ?? numericOrNull(riskProfile.broad_characterization_min_profit_factor)
    ?? 1.1;
  const broadMinTradeCount = integerOrNull(process.env.TIRO_AUTONOMOUS_MIN_TRADE_COUNT)
    ?? integerOrNull(riskProfile.broad_characterization_min_trade_count)
    ?? 400;
  const optimizationMinProfitFactor = numericOrNull(process.env.TIRO_AUTONOMOUS_OPTIMIZATION_MIN_PROFIT_FACTOR)
    ?? numericOrNull(riskProfile.in_sample_min_profit_factor)
    ?? 1.3;
  const optimizationMinTradeCount = integerOrNull(process.env.TIRO_AUTONOMOUS_OPTIMIZATION_MIN_TRADE_COUNT)
    ?? integerOrNull(riskProfile.in_sample_min_trade_count)
    ?? 400;
  const forwardMinProfitFactor = numericOrNull(process.env.TIRO_AUTONOMOUS_FORWARD_MIN_PROFIT_FACTOR)
    ?? numericOrNull(riskProfile.forward_min_profit_factor)
    ?? 1.3;
  const maxRelativeDrawdownPct = numericOrNull(process.env.TIRO_AUTONOMOUS_MAX_RELATIVE_DRAWDOWN_PCT)
    ?? numericOrNull(riskProfile.max_relative_drawdown_pct)
    ?? 40;
  return {
    broad_min_profit_factor: broadMinProfitFactor,
    broad_min_trade_count: broadMinTradeCount,
    optimization_min_profit_factor: optimizationMinProfitFactor,
    optimization_min_trade_count: optimizationMinTradeCount,
    forward_min_profit_factor: forwardMinProfitFactor,
    max_relative_drawdown_pct: maxRelativeDrawdownPct
  };
}

function numberFromDb(value, fallback = 0) {
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function nullableNumberFromDb(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function rate(part, whole) {
  const denominator = Number(whole);
  if (!Number.isFinite(denominator) || denominator <= 0) return 0;
  return Number((Number(part || 0) / denominator).toFixed(6));
}

function isoTimestampFromDb(value) {
  const timestamp = Date.parse(value || "");
  return Number.isFinite(timestamp) ? new Date(timestamp).toISOString() : null;
}

function normalizeSearchYieldCell(row, thresholds) {
  const attempts = numberFromDb(row.attempts);
  const broadPass = numberFromDb(row.broad_pass);
  const optimizedPass = numberFromDb(row.optimized_pass);
  const forwardPass = numberFromDb(row.forward_pass);
  const storedForReview = numberFromDb(row.stored_for_review);
  const freshIdeas = numberFromDb(row.fresh_ideas);
  const dedupePass = numberFromDb(row.dedupe_pass);
  const dedupeBlock = numberFromDb(row.dedupe_block);
  const dedupeFailure = numberFromDb(row.dedupe_failure);
  const duplicateSkip = numberFromDb(row.duplicate_skip);
  const validationFailure = numberFromDb(row.validation_failure);
  const compileFailure = numberFromDb(row.compile_failure);
  const lowSignalBroadReject = numberFromDb(row.low_signal_broad_reject);
  const validBroadTests = numberFromDb(row.valid_broad_tests);
  const primaryBroadTests = numberFromDb(row.primary_broad_tests);
  const transferabilityBroadTests = numberFromDb(row.transferability_broad_tests);
  const unattributedBroadTests = numberFromDb(row.unattributed_broad_tests);
  return {
    cell_id: [row.asset || "UNKNOWN", row.timeframe || "UNKNOWN", row.strategy_family || "unknown"].join("|"),
    asset: row.asset || "UNKNOWN",
    timeframe: row.timeframe || "UNKNOWN",
    strategy_family: row.strategy_family || "unknown",
    attempts,
    independent_hypotheses: numberFromDb(row.independent_hypotheses),
    broad_pass: broadPass,
    optimized_pass: optimizedPass,
    forward_pass: forwardPass,
    stored_for_review: storedForReview,
    fresh_ideas: freshIdeas,
    dedupe_pass: dedupePass,
    dedupe_block: dedupeBlock,
    dedupe_failure: dedupeFailure,
    broad_pass_rate: rate(broadPass, attempts),
    optimization_pass_rate: rate(optimizedPass, attempts),
    forward_pass_rate: rate(forwardPass, attempts),
    stored_for_review_rate: rate(storedForReview, attempts),
    median_broad_profit_factor: nullableNumberFromDb(row.median_broad_profit_factor),
    median_broad_trade_count: nullableNumberFromDb(row.median_broad_trade_count),
    median_broad_robust_factor: nullableNumberFromDb(row.median_broad_robust_factor),
    valid_broad_tests: validBroadTests,
    primary_broad_tests: primaryBroadTests,
    transferability_broad_tests: transferabilityBroadTests,
    unattributed_broad_tests: unattributedBroadTests,
    last_valid_broad_at: isoTimestampFromDb(row.last_valid_broad_at),
    last_primary_broad_at: isoTimestampFromDb(row.last_primary_broad_at),
    forward_failure_evidence: row.forward_failure_evidence || null,
    score_inputs: {
      duplicate_skip: duplicateSkip,
      validation_failure: validationFailure,
      compile_failure: compileFailure,
      low_signal_broad_reject: lowSignalBroadReject,
      thresholds
    }
  };
}

function summarizeBroadEvidenceByAsset(cells) {
  const byAsset = new Map();
  for (const cell of Array.isArray(cells) ? cells : []) {
    const asset = String(cell?.asset || "UNKNOWN").trim().toUpperCase();
    if (!asset || asset === "UNKNOWN") continue;
    const current = byAsset.get(asset) || {
      asset,
      valid_broad_tests: 0,
      primary_broad_tests: 0,
      transferability_broad_tests: 0,
      unattributed_broad_tests: 0,
      last_valid_broad_at: null,
      last_primary_broad_at: null
    };
    current.valid_broad_tests += numberFromDb(cell.valid_broad_tests);
    current.primary_broad_tests += numberFromDb(cell.primary_broad_tests);
    current.transferability_broad_tests += numberFromDb(cell.transferability_broad_tests);
    current.unattributed_broad_tests += numberFromDb(cell.unattributed_broad_tests);
    const cellTimestamp = Date.parse(cell.last_valid_broad_at || "");
    const currentTimestamp = Date.parse(current.last_valid_broad_at || "");
    if (Number.isFinite(cellTimestamp) && (!Number.isFinite(currentTimestamp) || cellTimestamp > currentTimestamp)) {
      current.last_valid_broad_at = new Date(cellTimestamp).toISOString();
    }
    const primaryTimestamp = Date.parse(cell.last_primary_broad_at || "");
    const currentPrimaryTimestamp = Date.parse(current.last_primary_broad_at || "");
    if (Number.isFinite(primaryTimestamp) && (!Number.isFinite(currentPrimaryTimestamp) || primaryTimestamp > currentPrimaryTimestamp)) {
      current.last_primary_broad_at = new Date(primaryTimestamp).toISOString();
    }
    byAsset.set(asset, current);
  }
  return [...byAsset.values()].sort((left, right) => left.asset.localeCompare(right.asset));
}

function compactText(value, maxLength = 500) {
  const text = String(value ?? "").replace(/\s+/g, " ").trim();
  if (!text) return "";
  return text.length > maxLength ? `${text.slice(0, Math.max(0, maxLength - 3))}...` : text;
}

function compactLocalWorkflowValue(value, depth = 0, key = "") {
  if (/^(?:source|original_source|repaired_source|mq5_source|report_xml|raw_response|model_response|prompt|messages)$/i.test(key)) {
    return undefined;
  }
  if (typeof value === "string") return compactText(value, 1200);
  if (value === null || typeof value !== "object") return value;
  if (depth >= 4) return "[nested evidence retained in PostgreSQL]";
  if (Array.isArray(value)) {
    return value
      .slice(0, 20)
      .map((item) => compactLocalWorkflowValue(item, depth + 1))
      .filter((item) => item !== undefined);
  }
  const entries = Object.entries(value);
  const compacted = Object.fromEntries(entries
    .slice(0, 60)
    .map(([childKey, child]) => [childKey, compactLocalWorkflowValue(child, depth + 1, childKey)])
    .filter(([, child]) => child !== undefined));
  if (entries.length > 60) compacted._omitted_field_count = entries.length - 60;
  return compacted;
}

function stringList(value, limit = 12) {
  const source = Array.isArray(value) ? value : value === undefined || value === null ? [] : [value];
  return [...new Set(source.map((item) => compactText(item, 120)).filter(Boolean))].slice(0, limit);
}

function plainObject(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

function hasObjectKeys(value) {
  return Object.keys(plainObject(value)).length > 0;
}

function localStrategyMetadata(strategyId, variantId) {
  if (!strategyId || !variantId) return {};
  const metadataPath = join(localWorkRoot, "strategies", safeId(strategyId), safeId(variantId), "metadata.json");
  if (!existsSync(metadataPath)) return {};
  try {
    return readJson(metadataPath);
  } catch {
    return {};
  }
}

function alphaSignatureFromMetadata(metadata = {}, evidence = {}) {
  const filters = stringList(
    Array.isArray(metadata.filters)
      ? metadata.filters.map((filter) => typeof filter === "string" ? filter : filter?.name || filter?.rule || filter?.condition)
      : evidence.filters,
    8
  );
  const exits = stringList([
    metadata.backbone_rules?.exit,
    ...(Array.isArray(evidence.exits) ? evidence.exits : [])
  ], 6);
  return Object.fromEntries(Object.entries({
    asset: compactText(metadata.intended_asset || metadata.symbol || evidence.asset || evidence.symbol, 40).toUpperCase(),
    timeframe: compactText(metadata.intended_timeframe || metadata.timeframe || evidence.timeframe, 20).toUpperCase(),
    family: compactText(metadata.strategy_family || evidence.strategy_family, 120),
    backbone: compactText(metadata.backbone_name || evidence.backbone_name, 160),
    entry_rule: compactText(metadata.rule_summary || metadata.logic_summary || evidence.entry_rule, 300),
    exits,
    filters
  }).filter(([, value]) => Array.isArray(value) ? value.length : Boolean(value)));
}

function hydrateLessonAlphaSignature(alphaSignature, strategyId, variantId, evidence = {}) {
  const alpha = plainObject(alphaSignature);
  if (hasObjectKeys(alpha)) return alpha;
  return alphaSignatureFromMetadata(localStrategyMetadata(strategyId, variantId), evidence);
}

function firstFiniteMetric(objects, keys) {
  for (const object of objects) {
    const number = metricValue(plainObject(object), keys);
    if (number !== null) return number;
  }
  return null;
}

function normalizeComparableText(value) {
  return compactText(value, 500)
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

function strategyFamilyForLifecycleStatus(value, lifecycleStatus) {
  const family = compactText(value, 120);
  const status = String(lifecycleStatus || "").trim().toLowerCase();
  if (!legacyFamilyCompatibilityStatuses.has(status)) return family;
  const comparableFamily = normalizeComparableText(family);
  if (!legacyCandidateRejectedFamilyNames.includes(comparableFamily)) return family;
  return legacyCandidateRejectedFamily(family);
}

function alphaSignatureForLifecycleStatus(alphaSignature, lifecycleStatus) {
  const alpha = plainObject(alphaSignature);
  const status = String(lifecycleStatus || "").trim().toLowerCase();
  if (!legacyFamilyCompatibilityStatuses.has(status)) return alpha;
  let normalized = alpha;
  for (const key of ["family", "strategy_family"]) {
    if (!Object.hasOwn(alpha, key)) continue;
    const family = strategyFamilyForLifecycleStatus(alpha[key], status);
    if (family === alpha[key]) continue;
    if (normalized === alpha) normalized = { ...alpha };
    normalized[key] = family;
  }
  return normalized;
}

function alphaLifecycleCohort(lifecycleStatus, bestConditionStatus = "") {
  const status = String(lifecycleStatus || "").trim().toLowerCase();
  const conditionStatus = String(bestConditionStatus || "").trim().toLowerCase();
  if (alphaPortfolioReferenceStatuses.has(status) || conditionStatus === "stored_for_review") {
    return "portfolio_reference";
  }
  if (status === "candidate") return "candidate";
  if (status === "rejected") return "rejected";
  return "unknown";
}

function alphaLifecycleCohortRank(value) {
  return {
    portfolio_reference: 4,
    candidate: 3,
    rejected: 2,
    unknown: 1
  }[String(value || "").trim().toLowerCase()] || 0;
}

function alphaEvidenceStage(bestConditionStatus, inferredStage = "") {
  const conditionStatus = String(bestConditionStatus || "").trim().toLowerCase();
  const explicit = {
    stored_for_review: "stored_for_review",
    forward_passed: "forward_test",
    optimized_passed: "optimization",
    broad_approved: "broad_characterization",
    broad_candidate: "broad_candidate"
  }[conditionStatus];
  return explicit || compactText(inferredStage, 80) || "unobserved";
}

function tokenSet(value) {
  return new Set(normalizeComparableText(value).split(/\s+/).filter((token) => token.length > 1));
}

function jaccardText(a, b) {
  const left = tokenSet(a);
  const right = tokenSet(b);
  if (!left.size || !right.size) return 0;
  let intersection = 0;
  for (const token of left) {
    if (right.has(token)) intersection += 1;
  }
  return intersection / (left.size + right.size - intersection);
}

function arrayOverlapScore(leftValue, rightValue) {
  const left = new Set(stringList(leftValue).map(normalizeComparableText).filter(Boolean));
  const right = new Set(stringList(rightValue).map(normalizeComparableText).filter(Boolean));
  if (!left.size && !right.size) return 1;
  if (!left.size || !right.size) return 0;
  let intersection = 0;
  for (const value of left) {
    if (right.has(value)) intersection += 1;
  }
  return intersection / Math.max(left.size, right.size);
}

function lessonTypeFromTags(tags) {
  if (tags.includes("learning_delta_outcome")) return "learning_delta_outcome";
  if (tags.includes("near_miss")) return "near_miss";
  if (tags.includes("broad_characterization")) return "broad_characterization";
  if (tags.includes("research_note")) return "research_note";
  return tags[0] || "lesson";
}

function lessonStageFrom(tags, evidence) {
  const learningOutcome = normalizeLearningOutcome(evidence?.learning_outcome);
  if (learningOutcome?.terminal_stage) return learningOutcome.terminal_stage;
  const explicit = compactText(evidence?.stage, 80);
  if (explicit) return explicit;
  return ["optimization", "forward_test", "final_reoptimization", "broad_characterization"]
    .find((tag) => tags.includes(tag)) || "";
}

function lessonMetricsFromEvidence(evidence = {}) {
  const metricsObjects = [
    evidence.observed_metrics,
    evidence.in_sample_metrics,
    evidence.forward_metrics,
    evidence.final_reoptimization_metrics,
    evidence.broad_metrics,
    evidence.metrics
  ].map(plainObject);
  const profitFactor = firstFiniteMetric(metricsObjects, ["profit_factor"]);
  const tradeCount = firstFiniteMetric(metricsObjects, ["trade_count", "total_trades", "deal_count"]);
  const robustFactor = firstFiniteMetric(metricsObjects, ["robust_factor"]);
  const relativeDrawdown = firstFiniteMetric(metricsObjects, [
    "relative_drawdown_pct",
    "equity_drawdown_relative",
    "balance_drawdown_relative",
    "max_relative_drawdown_pct"
  ]);
  const top5Profit = firstFiniteMetric(metricsObjects, [
    "top_5pct_profit_contribution_pct",
    "profit_from_top_5pct_trades_pct",
    "top_5_percent_profit_pct"
  ]);
  return {
    profit_factor: profitFactor === null ? null : numericOrNull(profitFactor),
    trade_count: tradeCount === null ? null : integerOrNull(tradeCount),
    robust_factor: robustFactor === null ? null : numericOrNull(robustFactor),
    relative_drawdown_pct: relativeDrawdown === null ? null : numericOrNull(relativeDrawdown),
    top_5pct_profit_contribution_pct: top5Profit === null ? null : numericOrNull(top5Profit)
  };
}

function lessonLearningScore({ tags, evidence, metrics, duplicateAlphaVerdict }) {
  const type = lessonTypeFromTags(tags);
  const stage = lessonStageFrom(tags, evidence);
  let score = 20;
  if (type === "learning_delta_outcome") score = 82;
  if (type === "near_miss") score = 78;
  if (stage === "forward_test") score += 8;
  if (stage === "final_reoptimization") score += 10;
  if (duplicateAlphaVerdict === "possible_duplicate") score += 20;

  const profitFactor = Number(metrics.profit_factor);
  const tradeCount = Number(metrics.trade_count);
  const robustFactor = Number(metrics.robust_factor);
  const drawdown = Number(metrics.relative_drawdown_pct);
  if (type === "broad_characterization") {
    score = 18;
    if (Number.isFinite(profitFactor) && profitFactor >= 1.05) score += 18;
    if (Number.isFinite(profitFactor) && profitFactor >= 1.1) score += 16;
    if (Number.isFinite(tradeCount) && tradeCount >= 320) score += 10;
    if (Number.isFinite(tradeCount) && tradeCount >= 400) score += 8;
    if (Number.isFinite(robustFactor) && robustFactor > 0) score += 8;
    if (Number.isFinite(drawdown) && drawdown <= 40) score += 6;
  }

  return Math.max(0, Math.min(100, Math.round(score)));
}

function lessonGuidanceTier(score) {
  if (score >= 75) return "high";
  if (score >= 45) return "medium";
  return "low";
}

function buildLessonProfile({ lesson_id, strategy_id, variant_id, current_variant_id, strategy_status, best_condition_status, text, tags, alpha_signature, duplicate_alpha_verdict, confidence, evidence }) {
  const normalizedTags = stringList(tags, 20);
  const normalizedEvidence = plainObject(evidence);
  const alpha = hydrateLessonAlphaSignature(alpha_signature, strategy_id, variant_id, normalizedEvidence);
  const metrics = lessonMetricsFromEvidence(normalizedEvidence);
  const learningLineage = normalizeLearningLineage(normalizedEvidence.learning_lineage);
  const learningOutcome = normalizeLearningOutcome(normalizedEvidence.learning_outcome);
  const inheritedLifecycleCohort = strategy_id
    ? alphaLifecycleCohort(strategy_status, best_condition_status)
    : "unknown";
  const variantLifecycleEvidence = strategy_id && variant_id && current_variant_id !== undefined
    ? resolveDuplicateAlphaVariantLifecycleEvidence({
      variant_id,
      current_variant_id,
      inherited_cohort: inheritedLifecycleCohort,
      best_condition_status,
      learning_outcome: learningOutcome
    })
    : null;
  const score = lessonLearningScore({
    tags: normalizedTags,
    evidence: normalizedEvidence,
    metrics,
    duplicateAlphaVerdict: duplicate_alpha_verdict || ""
  });
  const filters = stringList(alpha.filters || evidence?.filters, 8);
  const exits = stringList(alpha.exits || alpha.exit_rules, 6);
  const profile = {
    lesson_id: lesson_id || null,
    strategy_id: strategy_id || null,
    variant_id: variant_id || null,
    strategy_status: compactText(strategy_status, 40) || null,
    lifecycle_cohort: variantLifecycleEvidence?.lifecycle_cohort || inheritedLifecycleCohort,
    lifecycle_basis: variantLifecycleEvidence?.lifecycle_basis
      || (strategy_id ? "current_strategy" : "unowned"),
    lesson_type: lessonTypeFromTags(normalizedTags),
    stage: lessonStageFrom(normalizedTags, plainObject(evidence)),
    guidance_score: score,
    guidance_tier: lessonGuidanceTier(score),
    tags: normalizedTags,
    asset: compactText(alpha.asset || evidence?.asset || evidence?.symbol, 40).toUpperCase(),
    timeframe: compactText(alpha.timeframe || evidence?.timeframe, 20).toUpperCase(),
    family: strategyFamilyForLifecycleStatus(
      alpha.family || alpha.strategy_family || evidence?.strategy_family,
      strategy_status
    ),
    backbone: compactText(alpha.backbone || alpha.backbone_name || evidence?.backbone_name, 160),
    entry_rule: compactText(alpha.entry_rule || alpha.entry || evidence?.entry_rule, 300),
    exits,
    filters,
    metrics,
    learning_lineage: learningLineage,
    learning_outcome: learningOutcome,
    duplicate_alpha_verdict: duplicate_alpha_verdict || "",
    confidence: confidence || "observed_once",
    reason: compactText(evidence?.reason || evidence?.rejection_reason || text, 350)
  };
  return {
    profile,
    metadata: lessonVectorMetadata(profile, text)
  };
}

function lessonVectorMetadata(profile, text) {
  const lineage = plainObject(profile.learning_lineage);
  const outcome = plainObject(profile.learning_outcome);
  const metadata = {
    kind: "lesson",
    strategy_id: profile.strategy_id || null,
    variant_id: profile.variant_id || null,
    strategy_status_at_index: profile.strategy_status || null,
    lifecycle_cohort_at_index: profile.lifecycle_cohort || "unknown",
    lifecycle_basis_at_index: profile.lifecycle_basis || null,
    lesson_type: profile.lesson_type,
    stage: profile.stage || null,
    guidance_score: profile.guidance_score,
    guidance_tier: profile.guidance_tier,
    tags: profile.tags.join(","),
    asset: profile.asset || null,
    timeframe: profile.timeframe || null,
    strategy_family: profile.family || null,
    backbone_name: profile.backbone || null,
    filter_names: profile.filters.join(","),
    exit_names: profile.exits.join(","),
    profit_factor: profile.metrics.profit_factor,
    trade_count: profile.metrics.trade_count,
    robust_factor: profile.metrics.robust_factor,
    relative_drawdown_pct: profile.metrics.relative_drawdown_pct,
    learning_experiment_id: outcome.experiment_id || null,
    learning_parent_strategy_id: lineage.parent_strategy_id || null,
    learning_changed_component: lineage.changed_component || null,
    learning_result: outcome.result || null,
    learning_terminal_stage: outcome.terminal_stage || null,
    duplicate_alpha_verdict: profile.duplicate_alpha_verdict || null,
    confidence: profile.confidence || null,
    text_preview: compactText(text, 500)
  };
  return Object.fromEntries(Object.entries(metadata).filter(([, value]) => value !== undefined && value !== ""));
}

function lessonEmbeddingText(profile, text) {
  const lineage = plainObject(profile.learning_lineage);
  const outcome = plainObject(profile.learning_outcome);
  const lines = [
    `Lesson: ${compactText(text, 900)}`,
    Object.keys(lineage).length ? [
      "Learning delta:",
      `parent=${lineage.parent_strategy_id}`,
      `parent_stage=${lineage.evidence_stage}`,
      `changed=${lineage.changed_component}`,
      `parent_evidence=${lineage.observed_failure_or_uncertainty}`,
      `mechanism=${lineage.mechanism_reason}`,
      `expected=${lineage.expected_effect}`
    ].filter(Boolean).join(" ") : "",
    Object.keys(outcome).length ? [
      "Learning outcome:",
      `result=${outcome.result}`,
      `terminal_stage=${outcome.terminal_stage}`,
      outcome.condition_id ? `condition=${outcome.condition_id}` : "",
      outcome.reason ? `reason=${outcome.reason}` : ""
    ].filter(Boolean).join(" ") : "",
    `Type: ${profile.lesson_type}${profile.stage ? ` stage=${profile.stage}` : ""} guidance=${profile.guidance_tier}/${profile.guidance_score}`,
    [
      "Alpha:",
      profile.asset ? `asset=${profile.asset}` : "",
      profile.timeframe ? `timeframe=${profile.timeframe}` : "",
      profile.family ? `family=${profile.family}` : "",
      profile.backbone ? `backbone=${profile.backbone}` : "",
      profile.entry_rule ? `entry=${profile.entry_rule}` : "",
      profile.exits.length ? `exits=${profile.exits.join(" | ")}` : "",
      profile.filters.length ? `filters=${profile.filters.join(" | ")}` : ""
    ].filter(Boolean).join(" "),
    [
      "Metrics:",
      profile.metrics.profit_factor !== null ? `pf=${profile.metrics.profit_factor}` : "",
      profile.metrics.trade_count !== null ? `trades=${profile.metrics.trade_count}` : "",
      profile.metrics.robust_factor !== null ? `rf=${profile.metrics.robust_factor}` : "",
      profile.metrics.relative_drawdown_pct !== null ? `drawdown_pct=${profile.metrics.relative_drawdown_pct}` : ""
    ].filter(Boolean).join(" "),
    profile.reason ? `Reason: ${profile.reason}` : "",
    profile.tags.length ? `Tags: ${profile.tags.join(", ")}` : ""
  ].filter(Boolean);
  return lines.join("\n").slice(0, 6000);
}

function existingLessonProjectionAdoptionAssessment({
  lesson_id,
  vectorize_id,
  evidence,
  projection_input_sha256,
  embedding_text_sha256
}) {
  const storedEvidence = plainObject(evidence);
  if (!vectorize_id) return { adoptable: false, reason: "missing_vectorize_id" };
  if (!storedEvidence.cos_uri) return { adoptable: false, reason: "missing_cos_uri" };
  if (storedEvidence.embedding_text_sha256 !== embedding_text_sha256) {
    return { adoptable: false, reason: "database_embedding_hash_mismatch" };
  }
  try {
    const localLesson = readJson(join(localWorkRoot, "memory", "lessons", `${safeId(lesson_id)}.json`));
    if (localLesson.embedding_text_sha256 !== embedding_text_sha256) {
      return { adoptable: false, reason: "local_embedding_hash_mismatch" };
    }
    if (lessonProjectionInputSha256(localLesson) !== projection_input_sha256) {
      return { adoptable: false, reason: "local_input_hash_mismatch" };
    }
    return { adoptable: true, reason: "artifacts_match" };
  } catch {
    return { adoptable: false, reason: "local_lesson_missing_or_invalid" };
  }
}

async function dbUpsertAuthoritativeLesson(client, record) {
  const lessonId = safeId(record.lesson_id || idFromParts("lesson", [record.text]));
  const existing = await client.query(
    "SELECT strategy_id, variant_id, vectorize_id, evidence_json FROM lesson WHERE lesson_id = $1 FOR UPDATE",
    [lessonId]
  );
  const requestedStrategyId = await optionalExistingStrategyId(client, record.strategy_id);
  const requestedVariantId = await optionalExistingVariantId(client, record.variant_id);
  const strategyId = requestedStrategyId || existing.rows[0]?.strategy_id || null;
  const variantId = requestedVariantId || existing.rows[0]?.variant_id || null;
  const tags = stringList(record.tags, 30);
  const alphaSignature = plainObject(record.alpha_signature);
  const similarStrategyIds = stringList(record.similar_strategy_ids, 100);
  const confidence = compactText(record.confidence || "observed_once", 80);
  const duplicateAlphaVerdict = compactText(record.duplicate_alpha_verdict, 80);
  const evidence = authoritativeLessonEvidence(record.evidence);
  const context = (await client.query(
    `SELECT s.current_status AS strategy_status,
            s.current_variant_id,
            COALESCE((
              SELECT sc.status FROM strategy_condition sc
              WHERE sc.strategy_id = resolved.strategy_id
                AND sc.variant_id = $2
              ORDER BY CASE sc.status
                WHEN 'stored_for_review' THEN 5
                WHEN 'forward_passed' THEN 4
                WHEN 'optimized_passed' THEN 3
                WHEN 'broad_approved' THEN 2
                WHEN 'broad_candidate' THEN 1
                ELSE 0
              END DESC, sc.updated_at DESC, sc.condition_id
              LIMIT 1
            ), '') AS best_condition_status
     FROM (
       SELECT COALESCE(
         $1::text,
         (SELECT sv.strategy_id FROM strategy_variant sv WHERE sv.variant_id = $2)
       ) AS strategy_id
     ) resolved
     LEFT JOIN strategy s ON s.strategy_id = resolved.strategy_id`,
    [strategyId, variantId]
  )).rows[0] || {};
  const { profile } = buildLessonProfile({
    lesson_id: lessonId,
    strategy_id: strategyId,
    variant_id: variantId,
    current_variant_id: context.current_variant_id,
    strategy_status: context.strategy_status,
    best_condition_status: context.best_condition_status,
    text: record.text,
    tags,
    alpha_signature: alphaSignature,
    duplicate_alpha_verdict: duplicateAlphaVerdict,
    confidence,
    evidence
  });
  const projectionInputSha256 = lessonProjectionInputSha256({
    lesson_id: lessonId,
    strategy_id: strategyId,
    variant_id: variantId,
    text: record.text,
    tags,
    alpha_signature: alphaSignature,
    similar_strategy_ids: similarStrategyIds,
    duplicate_alpha_verdict: duplicateAlphaVerdict,
    confidence,
    evidence
  });
  const previousEvidence = plainObject(existing.rows[0]?.evidence_json);
  const previousProjection = plainObject(previousEvidence.projection);
  const projectionAt = nowIso();
  const canonicalEmbeddingTextSha256 = sha256Text(lessonEmbeddingText(profile, record.text));
  const adoptExistingProjection = record.adopt_existing_projection === true
    && record.force_projection !== true
    && !previousProjection.status
    && existingLessonProjectionAdoptionAssessment({
      lesson_id: lessonId,
      vectorize_id: existing.rows[0]?.vectorize_id,
      evidence: previousEvidence,
      projection_input_sha256: projectionInputSha256,
      embedding_text_sha256: canonicalEmbeddingTextSha256
    }).adoptable;
  const projectionState = adoptExistingProjection
    ? { current: true, projection: adoptedLessonProjection(projectionInputSha256, projectionAt) }
    : pendingLessonProjection(
        previousProjection,
        projectionInputSha256,
        record.force_projection === true ? null : existing.rows[0]?.vectorize_id,
        projectionAt
      );
  const projectionCurrent = projectionState.current;
  const projection = projectionState.projection;
  const storedEvidence = {
    ...previousEvidence,
    ...evidence,
    learning_profile: profile,
    projection
  };
  if (!projectionCurrent) {
    delete storedEvidence.cos_uri;
    delete storedEvidence.embedding_text_sha256;
    delete storedEvidence.vectorize_mutation_id;
  }
  await client.query(
    `
      INSERT INTO lesson (
        lesson_id, strategy_id, variant_id, text, tags_json, alpha_signature_json,
        similar_strategy_ids_json, duplicate_alpha_verdict, confidence, vectorize_id, evidence_json
      )
      VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb, $7::jsonb, $8, $9, $10, $11::jsonb)
      ON CONFLICT (lesson_id)
      DO UPDATE SET
        strategy_id = COALESCE(EXCLUDED.strategy_id, lesson.strategy_id),
        variant_id = COALESCE(EXCLUDED.variant_id, lesson.variant_id),
        text = EXCLUDED.text,
        tags_json = EXCLUDED.tags_json,
        alpha_signature_json = EXCLUDED.alpha_signature_json,
        similar_strategy_ids_json = EXCLUDED.similar_strategy_ids_json,
        duplicate_alpha_verdict = EXCLUDED.duplicate_alpha_verdict,
        confidence = EXCLUDED.confidence,
        vectorize_id = EXCLUDED.vectorize_id,
        evidence_json = EXCLUDED.evidence_json
    `,
    [
      lessonId,
      strategyId,
      variantId,
      record.text,
      jsonb(tags, []),
      jsonb(alphaSignature),
      jsonb(similarStrategyIds, []),
      duplicateAlphaVerdict,
      confidence,
      projectionCurrent ? existing.rows[0].vectorize_id : null,
      jsonb(storedEvidence)
    ]
  );
  return {
    lesson_id: lessonId,
    recorded: true,
    strategy_id_recorded: strategyId,
    variant_id_recorded: variantId,
    projection_required: !projectionCurrent,
    projection_adopted_existing: adoptExistingProjection,
    projection_status: projection.status,
    projection_input_sha256: projectionInputSha256,
    learning_profile: profile
  };
}

async function loadLessonForProjection(lessonId, lockedClient = null) {
  const load = async (client) => {
    const result = await client.query(
      `
        SELECT l.lesson_id, COALESCE(l.strategy_id, sv.strategy_id) AS strategy_id,
               l.variant_id, l.text, l.tags_json,
               l.alpha_signature_json, l.similar_strategy_ids_json,
               l.duplicate_alpha_verdict, l.confidence, l.vectorize_id, l.evidence_json,
               s.current_status AS strategy_status,
               s.current_variant_id,
               COALESCE((
                 SELECT sc.status FROM strategy_condition sc
                 WHERE sc.strategy_id = COALESCE(l.strategy_id, sv.strategy_id)
                   AND sc.variant_id = l.variant_id
                 ORDER BY CASE sc.status
                   WHEN 'stored_for_review' THEN 5
                   WHEN 'forward_passed' THEN 4
                   WHEN 'optimized_passed' THEN 3
                   WHEN 'broad_approved' THEN 2
                   WHEN 'broad_candidate' THEN 1
                   ELSE 0
                 END DESC, sc.updated_at DESC, sc.condition_id
                 LIMIT 1
               ), '') AS best_condition_status
        FROM lesson l
        LEFT JOIN strategy_variant sv ON sv.variant_id = l.variant_id
        LEFT JOIN strategy s ON s.strategy_id = COALESCE(l.strategy_id, sv.strategy_id)
        WHERE l.lesson_id = $1
      `,
      [lessonId]
    );
    return result.rows[0] || null;
  };
  return lockedClient ? load(lockedClient) : withDb(load);
}

async function markLessonProjectionFailure(lessonId, projection, error, lockedClient = null) {
  const failedProjection = failedLessonProjection(
    projection,
    sanitizeLogText(error instanceof Error ? error.message : String(error)),
    nowIso()
  );
  const mark = async (client) => client.query(
      `
        UPDATE lesson
        SET evidence_json = jsonb_set(evidence_json, '{projection}', $2::jsonb, true)
        WHERE lesson_id = $1
          AND evidence_json #>> '{projection,input_sha256}' = $3
      `,
      [lessonId, jsonb(failedProjection), projection.input_sha256]
    );
  if (lockedClient) await mark(lockedClient).catch(() => {});
  else await withDb(mark).catch(() => {});
  return failedProjection;
}

async function projectAuthoritativeLesson(lessonId, lockedClient = null) {
  if (!lockedClient) {
    try {
      return await withDb(async (client) => {
        const locked = await withLessonProjectionLock(
          client,
          lessonId,
          () => projectAuthoritativeLesson(lessonId, client)
        );
        return locked.acquired
          ? locked.value
          : { lesson_id: lessonId, status: "busy", authoritative_recorded: true };
      });
    } catch (error) {
      return {
        lesson_id: lessonId,
        status: "failed",
        authoritative_recorded: true,
        error: sanitizeLogText(error instanceof Error ? error.message : String(error)).slice(0, 700)
      };
    }
  }
  let row;
  try {
    row = await loadLessonForProjection(lessonId, lockedClient);
  } catch (error) {
    return {
      lesson_id: lessonId,
      status: "failed",
      authoritative_recorded: true,
      error: sanitizeLogText(error instanceof Error ? error.message : String(error)).slice(0, 700)
    };
  }
  if (!row) return { lesson_id: lessonId, status: "missing" };
  const evidence = plainObject(row.evidence_json);
  const projection = plainObject(evidence.projection);
  if (projection.status === "completed" && row.vectorize_id) {
    return {
      lesson_id: lessonId,
      status: "completed",
      already_current: true,
      vectorize_id: row.vectorize_id,
      cos_uri: evidence.cos_uri || null,
      learning_profile: evidence.learning_profile || null
    };
  }
  if (!projection.input_sha256) {
    return { lesson_id: lessonId, status: "not_managed" };
  }

  try {
    const { profile, metadata } = buildLessonProfile({
      lesson_id: row.lesson_id,
      strategy_id: row.strategy_id,
      variant_id: row.variant_id,
      current_variant_id: row.current_variant_id,
      strategy_status: row.strategy_status,
      best_condition_status: row.best_condition_status,
      text: row.text,
      tags: row.tags_json,
      alpha_signature: row.alpha_signature_json,
      duplicate_alpha_verdict: row.duplicate_alpha_verdict,
      confidence: row.confidence,
      evidence
    });
    const embeddingText = lessonEmbeddingText(profile, row.text);
    const embedding = await embedText(embeddingText);
    const createdAt = nowIso();
    const note = {
      lesson_id: row.lesson_id,
      strategy_id: row.strategy_id || null,
      variant_id: row.variant_id || null,
      text: row.text,
      tags: row.tags_json,
      alpha_signature: row.alpha_signature_json,
      similar_strategy_ids: row.similar_strategy_ids_json,
      duplicate_alpha_verdict: row.duplicate_alpha_verdict,
      confidence: row.confidence,
      evidence,
      learning_profile: profile,
      embedding_text_sha256: sha256Text(embeddingText),
      embedding_model: embedding.model,
      embedding_dimensions: embedding.dimensions,
      created_at: createdAt
    };
    const notePath = join(localWorkRoot, "memory", "lessons", `${row.lesson_id}.json`);
    writeJson(notePath, note);
    const upload = await uploadFileToCos(notePath, `memory/lessons/${row.lesson_id}.json`, "lesson");
    const upsert = await vectorizeUpsert({
      id: row.lesson_id,
      values: embedding.vector,
      metadata: {
        ...metadata,
        kind: "lesson",
        text_sha256: sha256Text(row.text),
        embedding_text_sha256: sha256Text(embeddingText),
        cos_uri: upload.cos_uri,
        strategy_id: row.strategy_id || null,
        variant_id: row.variant_id || null,
        created_at: createdAt
      }
    });
    const completedProjection = completedLessonProjection(projection, createdAt);
    const completedEvidence = {
      ...evidence,
      cos_uri: upload.cos_uri,
      learning_profile: profile,
      embedding_text_sha256: sha256Text(embeddingText),
      vectorize_mutation_id: upsert.result?.mutationId || null,
      projection: completedProjection
    };
    const updated = await lockedClient.query(
      `
        UPDATE lesson
        SET vectorize_id = $2, evidence_json = $3::jsonb
        WHERE lesson_id = $1
          AND evidence_json #>> '{projection,input_sha256}' = $4
        RETURNING lesson_id
      `,
      [row.lesson_id, row.lesson_id, jsonb(completedEvidence), projection.input_sha256]
    );
    if (!updated?.rowCount) {
      return { lesson_id: row.lesson_id, status: "superseded", local_path: notePath, upload };
    }
    return {
      lesson_id: row.lesson_id,
      status: "completed",
      already_current: false,
      vectorize_id: row.lesson_id,
      cos_uri: upload.cos_uri,
      embedding_text_sha256: sha256Text(embeddingText),
      embedding_dimensions: embedding.dimensions,
      learning_profile: profile,
      local_path: notePath,
      upload
    };
  } catch (error) {
    const failedProjection = await markLessonProjectionFailure(row.lesson_id, projection, error, lockedClient);
    return {
      lesson_id: row.lesson_id,
      status: "failed",
      authoritative_recorded: true,
      error: failedProjection.last_error
    };
  }
}

async function repairPendingLessonProjections(limit = 2) {
  if (!process.env.POSTGRES_DSN) return { attempted: 0, completed: 0, failed: 0, lessons: [] };
  const repairLimit = Math.max(1, Math.min(20, Number(limit) || 2));
  const loadPendingIds = async (rowLimit, excludedIds = []) => withDb(async (client) => {
    if (rowLimit <= 0) return [];
    const result = await client.query(
      `
        SELECT lesson_id
        FROM lesson
        WHERE evidence_json #>> '{projection,status}' IN ('pending', 'failed')
          AND NOT (lesson_id = ANY($2::text[]))
        ORDER BY
          CASE evidence_json #>> '{projection,status}' WHEN 'pending' THEN 0 ELSE 1 END,
          CASE
            WHEN evidence_json #>> '{projection,status}' = 'failed'
            THEN NULLIF(evidence_json #>> '{projection,last_attempt_at}', '')::timestamptz
          END NULLS FIRST,
          created_at,
          lesson_id
        LIMIT $1
      `,
      [rowLimit, excludedIds]
    );
    return result.rows.map((item) => item.lesson_id);
  });
  const prepareUnmanaged = async (projectionCapacity) => {
    if (projectionCapacity <= 0) return { projection_ids: [], adopted_ids: [] };
    const scanLimit = Math.min(500, Math.max(projectionCapacity, projectionCapacity * 10));
    return withDbTransaction(async (client) => {
      const result = await client.query(
        `SELECT lesson_id, strategy_id, variant_id, text, tags_json, alpha_signature_json,
                similar_strategy_ids_json, duplicate_alpha_verdict, confidence, evidence_json
         FROM lesson
         WHERE COALESCE(evidence_json #>> '{projection,status}', '') NOT IN ('pending', 'failed')
           AND NOT (
             COALESCE(evidence_json #>> '{projection,status}', '') = 'completed'
             AND COALESCE(vectorize_id, '') <> ''
           )
         ORDER BY created_at, lesson_id
         LIMIT $1
         FOR UPDATE SKIP LOCKED`,
        [scanLimit]
      );
      const projectionIds = [];
      const adoptedIds = [];
      for (const row of result.rows) {
        if (projectionIds.length >= projectionCapacity) break;
        const recorded = await dbUpsertAuthoritativeLesson(client, {
          lesson_id: row.lesson_id,
          strategy_id: row.strategy_id,
          variant_id: row.variant_id,
          text: row.text,
          tags: row.tags_json,
          alpha_signature: row.alpha_signature_json,
          similar_strategy_ids: row.similar_strategy_ids_json,
          duplicate_alpha_verdict: row.duplicate_alpha_verdict,
          confidence: row.confidence,
          evidence: row.evidence_json,
          adopt_existing_projection: true
        });
        if (recorded.projection_adopted_existing) adoptedIds.push(row.lesson_id);
        else if (recorded.projection_required) projectionIds.push(row.lesson_id);
      }
      return { projection_ids: projectionIds, adopted_ids: adoptedIds };
    });
  };
  const lessons = [];
  const projectIds = async (ids) => mapWithConcurrency(
    ids,
    4,
    (lessonId) => projectAuthoritativeLesson(lessonId)
  );
  const preferredPendingLimit = repairLimit > 1 ? repairLimit - 1 : repairLimit;
  const firstPendingIds = await loadPendingIds(preferredPendingLimit);
  lessons.push(...await projectIds(firstPendingIds));
  const pendingRepairHealthy = lessons.every((item) => item.status === "completed");
  const unmanaged = pendingRepairHealthy
    ? await prepareUnmanaged(repairLimit - lessons.length)
    : { projection_ids: [], adopted_ids: [] };
  const unmanagedIds = unmanaged.projection_ids;
  lessons.push(...await projectIds(unmanagedIds));
  const remaining = repairLimit - lessons.length;
  if (remaining > 0) {
    const attemptedIds = [...firstPendingIds, ...unmanagedIds];
    const finalPendingIds = await loadPendingIds(remaining, attemptedIds);
    lessons.push(...await projectIds(finalPendingIds));
  }
  return {
    attempted: lessons.length,
    completed: lessons.filter((item) => item.status === "completed").length,
    failed: lessons.filter((item) => item.status === "failed").length,
    adopted_unmanaged: unmanaged.adopted_ids.length,
    adopted_existing_projection: unmanaged.adopted_ids.length,
    marked_pending_unmanaged: unmanagedIds.length,
    reprojected_unmanaged: lessons.filter((item) => unmanagedIds.includes(item.lesson_id) && item.status === "completed").length,
    lessons: lessons.map(({ upload, ...item }) => item)
  };
}

async function enrichMemoryMatches(matches) {
  const ids = [...new Set((matches || []).map((match) => String(match.id || match.vector_id || "")).filter(Boolean))];
  if (!ids.length || !process.env.POSTGRES_DSN) return matches || [];
  try {
    const rows = await withDb(async (client) => {
      const result = await client.query(
        `
          SELECT l.lesson_id, COALESCE(l.strategy_id, lesson_variant.strategy_id) AS strategy_id,
                 l.variant_id, l.text, l.tags_json, l.alpha_signature_json,
                 l.duplicate_alpha_verdict, l.confidence, l.evidence_json, l.created_at,
                  s.current_status AS strategy_status,
                  s.current_variant_id,
                  COALESCE((
                    SELECT sc.status FROM strategy_condition sc
                    WHERE sc.strategy_id = COALESCE(l.strategy_id, lesson_variant.strategy_id)
                      AND sc.variant_id = l.variant_id
                    ORDER BY CASE sc.status
                      WHEN 'stored_for_review' THEN 5
                      WHEN 'forward_passed' THEN 4
                      WHEN 'optimized_passed' THEN 3
                      WHEN 'broad_approved' THEN 2
                      WHEN 'broad_candidate' THEN 1
                      ELSE 0
                    END DESC, sc.updated_at DESC, sc.condition_id
                    LIMIT 1
                  ), '') AS best_condition_status
          FROM lesson l
          LEFT JOIN strategy_variant lesson_variant ON lesson_variant.variant_id = l.variant_id
          LEFT JOIN strategy s ON s.strategy_id = COALESCE(l.strategy_id, lesson_variant.strategy_id)
          WHERE l.lesson_id = ANY($1)
        `,
        [ids]
      );
      return result.rows;
    });
    const byId = new Map((rows || []).map((row) => [row.lesson_id, row]));
    return (matches || []).map((match) => {
      const id = String(match.id || match.vector_id || "");
      const row = byId.get(id);
      if (!row) return match;
      const { profile, metadata } = buildLessonProfile({
        lesson_id: row.lesson_id,
        strategy_id: row.strategy_id,
        variant_id: row.variant_id,
        current_variant_id: row.current_variant_id,
        strategy_status: row.strategy_status,
        best_condition_status: row.best_condition_status,
        text: row.text,
        tags: row.tags_json,
        alpha_signature: row.alpha_signature_json,
        duplicate_alpha_verdict: row.duplicate_alpha_verdict,
        confidence: row.confidence,
        evidence: row.evidence_json
      });
      return {
        ...match,
        metadata: {
          ...(match.metadata || {}),
          ...metadata,
          strategy_id: row.strategy_id || match.metadata?.strategy_id || null,
          variant_id: row.variant_id || match.metadata?.variant_id || null,
          strategy_status: row.strategy_status || null,
          lifecycle_cohort: profile.lifecycle_cohort,
          lifecycle_basis: profile.lifecycle_basis,
          lifecycle_authority: "postgres_live",
          created_at: row.created_at || match.metadata?.created_at || null,
          db_recorded: true
        },
        learning_profile: profile
      };
    });
  } catch {
    return matches || [];
  }
}

function normalizeMemorySearchFilters(filters = {}) {
  const input = plainObject(filters);
  return {
    tags: stringList(input.tags || input.all_tags, 20),
    any_tags: stringList(input.any_tags, 20),
    asset: compactText(input.asset, 40).toUpperCase(),
    timeframe: compactText(input.timeframe, 20).toUpperCase(),
    family: normalizeComparableText(input.family),
    backbone: normalizeComparableText(input.backbone),
    kind: compactText(input.kind, 40),
    core_policy_version: compactText(input.core_policy_version, 80),
    stage: compactText(input.stage, 80),
    min_guidance_score: numericOrNull(input.min_guidance_score),
    guidance_tier: compactText(input.guidance_tier, 20)
  };
}

function memoryMatchPassesFilters(match, rawFilters = {}) {
  const filters = normalizeMemorySearchFilters(rawFilters);
  const metadata = match.metadata || {};
  const tags = new Set(stringList(String(metadata.tags || "").split(","), 30));
  if (filters.tags.length && !filters.tags.every((tag) => tags.has(tag))) return false;
  if (filters.any_tags.length && !filters.any_tags.some((tag) => tags.has(tag))) return false;
  if (filters.asset && String(metadata.asset || "").toUpperCase() !== filters.asset) return false;
  if (filters.timeframe && String(metadata.timeframe || "").toUpperCase() !== filters.timeframe) return false;
  if (filters.family && !normalizeComparableText(metadata.strategy_family).includes(filters.family)) return false;
  if (filters.backbone && !normalizeComparableText(metadata.backbone_name).includes(filters.backbone)) return false;
  if (filters.kind && String(metadata.kind || "") !== filters.kind) return false;
  if (filters.core_policy_version && String(metadata.core_policy_version || "") !== filters.core_policy_version) return false;
  if (filters.stage && String(metadata.stage || "") !== filters.stage) return false;
  if (filters.guidance_tier && String(metadata.guidance_tier || "") !== filters.guidance_tier) return false;
  if (filters.min_guidance_score !== null && Number(metadata.guidance_score || 0) < filters.min_guidance_score) return false;
  return true;
}

async function fallbackLessonMatchesFromDb(query, filters, limit, excludeIds = []) {
  if (!process.env.POSTGRES_DSN || limit <= 0) return [];
  const excluded = new Set((excludeIds || []).map((id) => String(id || "")).filter(Boolean));
  const queryText = compactText(query, 2000);
  try {
    const rows = await withDb(async (client) => {
      const result = await client.query(
        `
          SELECT l.lesson_id, COALESCE(l.strategy_id, lesson_variant.strategy_id) AS strategy_id,
                 l.variant_id, l.text, l.tags_json, l.alpha_signature_json,
                 l.duplicate_alpha_verdict, l.confidence, l.evidence_json, l.created_at,
                  s.current_status AS strategy_status,
                  s.current_variant_id,
                  COALESCE((
                    SELECT sc.status FROM strategy_condition sc
                    WHERE sc.strategy_id = COALESCE(l.strategy_id, lesson_variant.strategy_id)
                      AND sc.variant_id = l.variant_id
                    ORDER BY CASE sc.status
                      WHEN 'stored_for_review' THEN 5
                      WHEN 'forward_passed' THEN 4
                      WHEN 'optimized_passed' THEN 3
                      WHEN 'broad_approved' THEN 2
                      WHEN 'broad_candidate' THEN 1
                      ELSE 0
                    END DESC, sc.updated_at DESC, sc.condition_id
                    LIMIT 1
                  ), '') AS best_condition_status
          FROM lesson l
          LEFT JOIN strategy_variant lesson_variant ON lesson_variant.variant_id = l.variant_id
          LEFT JOIN strategy s ON s.strategy_id = COALESCE(l.strategy_id, lesson_variant.strategy_id)
          ORDER BY l.created_at DESC
          LIMIT 1500
        `
      );
      return result.rows;
    });
    return (rows || [])
      .filter((row) => !excluded.has(row.lesson_id))
      .map((row) => {
        const { profile, metadata } = buildLessonProfile({
          lesson_id: row.lesson_id,
          strategy_id: row.strategy_id,
          variant_id: row.variant_id,
          current_variant_id: row.current_variant_id,
          strategy_status: row.strategy_status,
          best_condition_status: row.best_condition_status,
          text: row.text,
          tags: row.tags_json,
          alpha_signature: row.alpha_signature_json,
          duplicate_alpha_verdict: row.duplicate_alpha_verdict,
          confidence: row.confidence,
          evidence: row.evidence_json
        });
        const searchable = [
          row.text,
          profile.lesson_type,
          profile.stage,
          profile.asset,
          profile.timeframe,
          profile.family,
          profile.backbone,
          profile.entry_rule,
          profile.filters.join(" "),
          profile.exits.join(" "),
          profile.tags.join(" ")
        ].filter(Boolean).join(" ");
        const textScore = jaccardText(queryText, searchable);
        const guidanceScore = Number(profile.guidance_score || 0) / 100;
        const score = Number(Math.min(0.99, (textScore * 0.65) + (guidanceScore * 0.35)).toFixed(6));
        return {
          id: row.lesson_id,
          score,
          source: "postgres_lesson_fallback",
          metadata: {
            ...metadata,
            strategy_id: row.strategy_id || null,
            variant_id: row.variant_id || null,
            strategy_status: row.strategy_status || null,
            lifecycle_cohort: profile.lifecycle_cohort,
            lifecycle_basis: profile.lifecycle_basis,
            lifecycle_authority: "postgres_live",
            created_at: row.created_at || null,
            db_recorded: true,
            fallback_ranker: "text_guidance"
          },
          learning_profile: profile
        };
      })
      .filter((match) => memoryMatchPassesFilters(match, filters))
      .sort((a, b) => b.score - a.score)
      .slice(0, Math.max(0, Math.min(20, limit)));
  } catch {
    return [];
  }
}

async function structuredAlphaMatches(alphaSignature, summary, topK = 5, exclusions = {}) {
  if (!process.env.POSTGRES_DSN) throw new Error("POSTGRES_DSN is not configured for structured alpha search.");
  const queryAlpha = effectiveAlphaSignature(alphaSignature);
  const querySummary = compactText(summary, 500);
  if (!Object.keys(queryAlpha).length && !querySummary) {
    return {
      matches: [],
      catalog_matches: [],
      lesson_matches: [],
      scan_counts: { strategy: 0, strategy_variant: 0, lesson: 0 },
      coverage: alphaCatalogCoverage([])
    };
  }
  const excludeStrategyId = compactText(exclusions.exclude_strategy_id, 160) || null;
  const excludeVariantId = compactText(exclusions.exclude_variant_id, 160) || null;
  const rows = await withDb(async (client) => {
    await assertAlphaCoreMaterializationComplete(client);
    // authoritative_full_catalog_scan: keep fuzzy scoring over every live
    // PostgreSQL core. Vector projection is best-effort, so hydrating only
    // returned vector hashes could silently miss an unprojected fuzzy match.
    const result = await client.query(
      `
        WITH condition_evidence AS (
          SELECT
            sc.strategy_id,
            sc.variant_id,
            CASE MAX(CASE sc.status
              WHEN 'stored_for_review' THEN 5
              WHEN 'forward_passed' THEN 4
              WHEN 'optimized_passed' THEN 3
              WHEN 'broad_approved' THEN 2
              WHEN 'broad_candidate' THEN 1
              ELSE 0
            END)
              WHEN 5 THEN 'stored_for_review'
              WHEN 4 THEN 'forward_passed'
              WHEN 3 THEN 'optimized_passed'
              WHEN 2 THEN 'broad_approved'
              WHEN 1 THEN 'broad_candidate'
              ELSE 'rejected'
            END AS best_condition_status,
            COUNT(*)::int AS condition_count,
            COUNT(*) FILTER (WHERE sc.status = 'rejected')::int AS rejected_condition_count,
            jsonb_build_object(
              'broad_candidate', COUNT(*) FILTER (WHERE sc.status = 'broad_candidate'),
              'broad_approved', COUNT(*) FILTER (WHERE sc.status = 'broad_approved'),
              'optimized_passed', COUNT(*) FILTER (WHERE sc.status = 'optimized_passed'),
              'forward_passed', COUNT(*) FILTER (WHERE sc.status = 'forward_passed'),
              'stored_for_review', COUNT(*) FILTER (WHERE sc.status = 'stored_for_review'),
              'rejected', COUNT(*) FILTER (WHERE sc.status = 'rejected')
            ) AS condition_status_counts_json,
            CASE
              WHEN bool_or(sc.final_reoptimization_metrics_json <> '{}'::jsonb) THEN 'final_reoptimization'
              WHEN bool_or(sc.forward_metrics_json <> '{}'::jsonb) THEN 'forward_test'
              WHEN bool_or(sc.in_sample_metrics_json <> '{}'::jsonb) THEN 'optimization'
              WHEN bool_or(sc.broad_metrics_json <> '{}'::jsonb) THEN 'broad_characterization'
              ELSE 'unobserved'
            END AS inferred_evidence_stage
          FROM strategy_condition sc
          WHERE sc.variant_id IS NOT NULL
          GROUP BY sc.strategy_id, sc.variant_id
        ),
        lifecycle_reason AS (
          SELECT DISTINCT ON (ssh.strategy_id)
            ssh.strategy_id,
            ssh.reason AS lifecycle_reason
          FROM strategy_status_history ssh
          ORDER BY ssh.strategy_id, ssh.created_at DESC, ssh.status_event_id DESC
        ),
        latest_learning_outcome AS (
          SELECT DISTINCT ON (l.strategy_id, l.variant_id)
            l.strategy_id,
            l.variant_id,
            l.evidence_json->'learning_lineage' AS learning_lineage_json,
            l.evidence_json->'learning_outcome' AS learning_outcome_json
          FROM lesson l
          WHERE l.strategy_id IS NOT NULL
            AND l.variant_id IS NOT NULL
            AND l.evidence_json->'learning_lineage' IS NOT NULL
            AND l.evidence_json->'learning_outcome' IS NOT NULL
          ORDER BY l.strategy_id, l.variant_id, l.created_at DESC, l.lesson_id DESC
        ),
        alpha_catalog AS (
          SELECT
            'strategy:' || s.strategy_id AS record_id,
            'strategy'::text AS record_kind,
            s.strategy_id,
            s.current_variant_id AS variant_id,
            s.current_variant_id,
            concat_ws(' ', s.name, s.logic_summary, s.rule_summary, s.backbone_name, s.backbone_narrative) AS text,
            '[]'::jsonb AS tags_json,
            s.alpha_signature_json,
            ''::text AS duplicate_alpha_verdict,
            'catalog'::text AS confidence,
            jsonb_build_object(
              'prior_learning_delta',
              COALESCE(
                current_variant.duplicate_alpha_check_json #> '{adjudication,learning_delta}',
                current_variant.duplicate_alpha_check_json->'learning_lineage',
                '{}'::jsonb
              ),
              'prior_learning_lineage',
              COALESCE(current_variant.duplicate_alpha_check_json->'learning_lineage', current_learning.learning_lineage_json, '{}'::jsonb),
              'prior_learning_outcome',
              COALESCE(current_learning.learning_outcome_json, '{}'::jsonb)
            ) AS evidence_json,
            s.updated_at AS created_at,
            s.current_status AS strategy_status,
            COALESCE(ce.best_condition_status, '') AS best_condition_status,
            COALESCE(ce.condition_count, 0)::int AS condition_count,
            COALESCE(ce.rejected_condition_count, 0)::int AS rejected_condition_count,
            COALESCE(ce.condition_status_counts_json, '{}'::jsonb) AS condition_status_counts_json,
            COALESCE(ce.inferred_evidence_stage, 'unobserved') AS inferred_evidence_stage,
            COALESCE(lr.lifecycle_reason, '') AS lifecycle_reason,
            s.backbone_rules_json,
            s.strategy_family AS alpha_strategy_family,
            COALESCE(s.alpha_signature_json->>'asset', s.symbols->>0, '') AS alpha_intended_asset,
            COALESCE(s.alpha_signature_json->>'timeframe', s.timeframes->>0, '') AS alpha_intended_timeframe,
            s.backbone_name AS alpha_backbone_name,
            s.rule_summary AS alpha_rule_summary,
            s.filters_json AS alpha_filters_json,
            s.logic_summary AS alpha_logic_summary,
            (s.alpha_signature_json <> '{}'::jsonb) AS stored_signature_present
          FROM strategy s
          LEFT JOIN strategy_variant current_variant ON current_variant.variant_id = s.current_variant_id
          LEFT JOIN condition_evidence ce
            ON ce.strategy_id = s.strategy_id
           AND ce.variant_id = s.current_variant_id
          LEFT JOIN lifecycle_reason lr ON lr.strategy_id = s.strategy_id
          LEFT JOIN latest_learning_outcome current_learning
            ON current_learning.strategy_id = s.strategy_id
           AND current_learning.variant_id = s.current_variant_id
          WHERE ($1::text IS NULL OR s.strategy_id <> $1)
            AND lower(COALESCE(s.strategy_family, '')) <> 'portfolio_ea'

          UNION ALL

          SELECT
            'strategy_variant:' || sv.variant_id AS record_id,
            'strategy_variant'::text AS record_kind,
            sv.strategy_id,
            sv.variant_id,
            s.current_variant_id,
            concat_ws(' ', sv.strategy_name, sv.variant_name, s.logic_summary, s.rule_summary, s.backbone_name) AS text,
            '[]'::jsonb AS tags_json,
            sv.alpha_signature_json,
            ''::text AS duplicate_alpha_verdict,
            'catalog'::text AS confidence,
            jsonb_build_object(
              'prior_learning_delta',
              COALESCE(
                sv.duplicate_alpha_check_json #> '{adjudication,learning_delta}',
                sv.duplicate_alpha_check_json->'learning_lineage',
                '{}'::jsonb
              ),
              'prior_learning_lineage',
              COALESCE(sv.duplicate_alpha_check_json->'learning_lineage', variant_learning.learning_lineage_json, '{}'::jsonb),
              'prior_learning_outcome',
              COALESCE(variant_learning.learning_outcome_json, '{}'::jsonb)
            ) AS evidence_json,
            sv.created_at,
            s.current_status AS strategy_status,
            COALESCE(ce.best_condition_status, '') AS best_condition_status,
            COALESCE(ce.condition_count, 0)::int AS condition_count,
            COALESCE(ce.rejected_condition_count, 0)::int AS rejected_condition_count,
            COALESCE(ce.condition_status_counts_json, '{}'::jsonb) AS condition_status_counts_json,
            COALESCE(ce.inferred_evidence_stage, 'unobserved') AS inferred_evidence_stage,
            COALESCE(lr.lifecycle_reason, '') AS lifecycle_reason,
            COALESCE(NULLIF(sv.backbone_filter_manifest_json->'backbone_rules', '{}'::jsonb), s.backbone_rules_json, '{}'::jsonb) AS backbone_rules_json,
            COALESCE(NULLIF(sv.strategy_family, ''), s.strategy_family, '') AS alpha_strategy_family,
            COALESCE(NULLIF(sv.alpha_signature_json->>'asset', ''), NULLIF(sv.intended_asset, ''), s.symbols->>0, '') AS alpha_intended_asset,
            COALESCE(NULLIF(sv.alpha_signature_json->>'timeframe', ''), NULLIF(sv.intended_timeframe, ''), s.timeframes->>0, '') AS alpha_intended_timeframe,
            COALESCE(
              NULLIF(sv.alpha_signature_json->>'backbone', ''),
              NULLIF(sv.backbone_filter_manifest_json->>'backbone_name', ''),
              s.backbone_name,
              ''
            ) AS alpha_backbone_name,
            COALESCE(
              NULLIF(sv.alpha_signature_json->>'entry_trigger', ''),
              NULLIF(sv.alpha_signature_json->>'entry_rule', ''),
              NULLIF(s.rule_summary, ''),
              s.logic_summary,
              ''
            ) AS alpha_rule_summary,
            COALESCE(
              NULLIF(sv.alpha_signature_json->'filters', '[]'::jsonb),
              sv.backbone_filter_manifest_json->'filters',
              s.filters_json,
              '[]'::jsonb
            ) AS alpha_filters_json,
            s.logic_summary AS alpha_logic_summary,
            (sv.alpha_signature_json <> '{}'::jsonb) AS stored_signature_present
          FROM strategy_variant sv
          LEFT JOIN strategy s ON s.strategy_id = sv.strategy_id
          LEFT JOIN condition_evidence ce
            ON ce.strategy_id = sv.strategy_id
           AND ce.variant_id = sv.variant_id
          LEFT JOIN lifecycle_reason lr ON lr.strategy_id = sv.strategy_id
          LEFT JOIN latest_learning_outcome variant_learning
            ON variant_learning.strategy_id = sv.strategy_id
           AND variant_learning.variant_id = sv.variant_id
          WHERE ($1::text IS NULL OR sv.strategy_id <> $1)
            AND ($2::text IS NULL OR sv.variant_id <> $2)
            AND lower(COALESCE(s.strategy_family, '')) <> 'portfolio_ea'
        ),
        recent_lessons AS (
          SELECT
            'lesson:' || l.lesson_id AS record_id,
            'lesson'::text AS record_kind,
            COALESCE(l.strategy_id, lesson_variant.strategy_id) AS strategy_id,
            l.variant_id,
            s.current_variant_id,
            l.text,
            l.tags_json,
            l.alpha_signature_json,
            l.duplicate_alpha_verdict,
            l.confidence,
            l.evidence_json,
            l.created_at,
            s.current_status AS strategy_status,
            COALESCE(ce.best_condition_status, '') AS best_condition_status,
            COALESCE(ce.condition_count, 0)::int AS condition_count,
            COALESCE(ce.rejected_condition_count, 0)::int AS rejected_condition_count,
            COALESCE(ce.condition_status_counts_json, '{}'::jsonb) AS condition_status_counts_json,
            COALESCE(ce.inferred_evidence_stage, 'unobserved') AS inferred_evidence_stage,
            COALESCE(lr.lifecycle_reason, '') AS lifecycle_reason,
            COALESCE(l.alpha_signature_json->'rules', '{}'::jsonb) AS backbone_rules_json,
            COALESCE(l.alpha_signature_json->>'family', '') AS alpha_strategy_family,
            COALESCE(l.alpha_signature_json->>'asset', '') AS alpha_intended_asset,
            COALESCE(l.alpha_signature_json->>'timeframe', '') AS alpha_intended_timeframe,
            COALESCE(l.alpha_signature_json->>'backbone', '') AS alpha_backbone_name,
            COALESCE(l.alpha_signature_json->>'entry_rule', '') AS alpha_rule_summary,
            COALESCE(l.alpha_signature_json->'filters', '[]'::jsonb) AS alpha_filters_json,
            ''::text AS alpha_logic_summary,
            true AS stored_signature_present
          FROM lesson l
          LEFT JOIN strategy_variant lesson_variant ON lesson_variant.variant_id = l.variant_id
          LEFT JOIN strategy s ON s.strategy_id = COALESCE(l.strategy_id, lesson_variant.strategy_id)
          LEFT JOIN condition_evidence ce
            ON ce.strategy_id = COALESCE(l.strategy_id, lesson_variant.strategy_id)
           AND ce.variant_id = l.variant_id
          LEFT JOIN lifecycle_reason lr ON lr.strategy_id = COALESCE(l.strategy_id, lesson_variant.strategy_id)
          WHERE l.alpha_signature_json <> '{}'::jsonb
            AND ($1::text IS NULL OR COALESCE(l.strategy_id, lesson_variant.strategy_id) IS DISTINCT FROM $1)
            AND ($2::text IS NULL OR l.variant_id IS DISTINCT FROM $2)
            AND lower(COALESCE(s.strategy_family, '')) <> 'portfolio_ea'
          ORDER BY l.created_at DESC
          LIMIT 1500
        )
        SELECT * FROM alpha_catalog
        UNION ALL
        SELECT * FROM recent_lessons
      `,
      [excludeStrategyId, excludeVariantId]
    );
    return result.rows;
  });
  const hydrated = (rows || [])
    .map((row) => {
      const rowAlpha = alphaSignatureForLifecycleStatus(
        effectiveAlphaSignature(row.alpha_signature_json, {
          strategy_family: row.alpha_strategy_family,
          intended_asset: row.alpha_intended_asset,
          intended_timeframe: row.alpha_intended_timeframe,
          backbone_name: row.alpha_backbone_name,
          rule_summary: row.alpha_rule_summary,
          logic_summary: row.alpha_logic_summary,
          backbone_rules: row.backbone_rules_json,
          filters: row.alpha_filters_json
        }),
        row.strategy_status
      );
      const scoreEvidence = structuredAlphaEvidence(queryAlpha, rowAlpha, querySummary, row.text);
      const priorLearningOutcome = normalizeLearningOutcome(
        row.evidence_json?.prior_learning_outcome || row.evidence_json?.learning_outcome
      );
      const inheritedLifecycleCohort = alphaLifecycleCohort(row.strategy_status, row.best_condition_status);
      const variantLifecycleEvidence = ["strategy_variant", "lesson"].includes(row.record_kind)
        ? resolveDuplicateAlphaVariantLifecycleEvidence({
          variant_id: row.variant_id,
          current_variant_id: row.current_variant_id,
          inherited_cohort: inheritedLifecycleCohort,
          best_condition_status: row.best_condition_status,
          learning_outcome: priorLearningOutcome
        })
        : null;
      const lifecycleCohort = variantLifecycleEvidence?.lifecycle_cohort || inheritedLifecycleCohort;
      const evidenceStage = variantLifecycleEvidence?.evidence_stage
        || alphaEvidenceStage(row.best_condition_status, row.inferred_evidence_stage);
      const lifecycleReason = variantLifecycleEvidence?.lifecycle_reason
        || compactText(row.lifecycle_reason, 500)
        || null;
      const { profile, metadata } = buildLessonProfile({
        lesson_id: row.record_id,
        strategy_id: row.strategy_id,
        variant_id: row.variant_id,
        current_variant_id: row.current_variant_id,
        strategy_status: row.strategy_status,
        best_condition_status: row.best_condition_status,
        text: row.text,
        tags: row.tags_json,
        alpha_signature: rowAlpha,
        duplicate_alpha_verdict: row.duplicate_alpha_verdict,
        confidence: row.confidence,
        evidence: row.evidence_json
      });
      return {
        row,
        row_alpha: rowAlpha,
        score_evidence: scoreEvidence,
        effective_core_present: hasNontrivialAlphaCore(
          canonicalAlphaCoreComponents(rowAlpha, row.alpha_logic_summary)
        ),
        match: {
        id: row.record_id,
        score: scoreEvidence.core_score,
        source: row.record_kind === "lesson"
          ? "postgres_structured_alpha"
          : `postgres_${row.record_kind}_alpha`,
        metadata: {
          ...metadata,
          record_kind: row.record_kind,
          strategy_id: row.strategy_id || null,
          variant_id: row.variant_id || null,
          created_at: row.created_at || null,
          strategy_status: row.strategy_status || null,
          lifecycle_cohort: lifecycleCohort,
          lifecycle_basis: variantLifecycleEvidence?.lifecycle_basis || "current_strategy",
          best_condition_status: row.best_condition_status || null,
          evidence_stage: evidenceStage,
          condition_count: Number(row.condition_count || 0),
          rejected_condition_count: Number(row.rejected_condition_count || 0),
          condition_status_counts: plainObject(row.condition_status_counts_json),
          lifecycle_reason: lifecycleReason,
          prior_learning_delta: plainObject(row.evidence_json?.prior_learning_delta),
          prior_learning_lineage: normalizeLearningLineage(row.evidence_json?.prior_learning_lineage),
          prior_learning_outcome: priorLearningOutcome,
          lifecycle_authority: "postgres_live",
          decision_eligible: row.record_kind !== "lesson" && lifecycleCohort !== "unknown",
          core_policy_version: alphaCorePolicyVersion,
          alpha_signature: rowAlpha,
          structured_alpha_score: scoreEvidence.core_score,
          core_score: scoreEvidence.core_score,
          context_score: scoreEvidence.context_score,
          exact_core_match: scoreEvidence.exact_core_match,
          core_fingerprint: scoreEvidence.row_fingerprint,
          comparable_core_fields: scoreEvidence.comparable_core_fields,
          material_core_fields: scoreEvidence.material_core_fields,
          core_components: scoreEvidence.core_components.row,
          stored_signature_present: row.stored_signature_present === true
        },
        learning_profile: profile
        }
      };
    })
    .sort((left, right) => (
      right.match.score - left.match.score
      || alphaLifecycleCohortRank(right.match.metadata?.lifecycle_cohort)
        - alphaLifecycleCohortRank(left.match.metadata?.lifecycle_cohort)
      || String(left.match.id || "").localeCompare(String(right.match.id || ""))
    ));
  const catalogHydration = new Map();
  for (const { row, match } of hydrated) {
    const key = duplicateAlphaCatalogHydrationKey(row);
    if (key) catalogHydration.set(key, match);
  }
  const seenCatalogCores = new Set();
  let duplicateRepresentationsCollapsed = 0;
  const scored = hydrated
    .filter(({ match, row, score_evidence: scoreEvidence }) => {
      if (match.score <= 0) return false;
      if (row.record_kind === "lesson" || !scoreEvidence.row_fingerprint) return true;
      const representationKey = `${alphaCorePolicyVersion}:${scoreEvidence.row_fingerprint}`;
      if (seenCatalogCores.has(representationKey)) {
        duplicateRepresentationsCollapsed += 1;
        return false;
      }
      seenCatalogCores.add(representationKey);
      return true;
    })
    .map(({ match }) => match);
  const limit = Math.max(1, Math.min(20, topK));
  const catalogMatches = scored.filter((match) => match.metadata.record_kind !== "lesson").slice(0, limit);
  const lessonMatches = scored.filter((match) => match.metadata.record_kind === "lesson").slice(0, limit);
  const cohortCatalogMatches = Object.fromEntries(alphaLifecycleCohorts.map((cohort) => [
    cohort,
    scored
      .filter((match) => match.metadata.record_kind !== "lesson" && match.metadata.lifecycle_cohort === cohort)
      .slice(0, limit)
  ]));
  return {
    matches: scored.slice(0, limit),
    catalog_matches: catalogMatches,
    lesson_matches: lessonMatches,
    cohort_catalog_matches: cohortCatalogMatches,
    catalog_hydration: catalogHydration,
    scan_counts: {
      strategy: rows.filter((row) => row.record_kind === "strategy").length,
      strategy_variant: rows.filter((row) => row.record_kind === "strategy_variant").length,
      lesson: rows.filter((row) => row.record_kind === "lesson").length
    },
    coverage: alphaCatalogCoverage(hydrated, duplicateRepresentationsCollapsed)
  };
}

function alphaCatalogCoverage(hydratedRows, duplicateRepresentationsCollapsed = 0) {
  const rows = Array.isArray(hydratedRows) ? hydratedRows : [];
  const coverageFor = (recordKind) => {
    const selected = rows.filter(({ row }) => row?.record_kind === recordKind);
    const stored = selected.filter(({ row }) => row?.stored_signature_present === true).length;
    const effective = selected.filter(({ effective_core_present: present }) => present).length;
    return {
      rows: selected.length,
      stored_signature_rows: stored,
      effective_core_rows: effective,
      stored_signature_ratio: selected.length ? Number((stored / selected.length).toFixed(6)) : 0,
      effective_core_ratio: selected.length ? Number((effective / selected.length).toFixed(6)) : 0
    };
  };
  const strategy = coverageFor("strategy");
  const strategyVariant = coverageFor("strategy_variant");
  const lesson = coverageFor("lesson");
  const catalogRows = strategy.rows + strategyVariant.rows;
  const catalogStored = strategy.stored_signature_rows + strategyVariant.stored_signature_rows;
  const catalogEffective = strategy.effective_core_rows + strategyVariant.effective_core_rows;
  return {
    full_history_included: true,
    strategy,
    strategy_variant: strategyVariant,
    lesson,
    catalog: {
      rows: catalogRows,
      stored_signature_rows: catalogStored,
      effective_core_rows: catalogEffective,
      stored_signature_ratio: catalogRows ? Number((catalogStored / catalogRows).toFixed(6)) : 0,
      effective_core_ratio: catalogRows ? Number((catalogEffective / catalogRows).toFixed(6)) : 0
    },
    duplicate_representations_collapsed: Math.max(0, Number(duplicateRepresentationsCollapsed) || 0)
  };
}

function structuredAlphaEvidence(queryAlpha, rowAlpha, querySummary = "", rowText = "") {
  const queryCore = canonicalAlphaCoreComponents(queryAlpha, querySummary);
  const rowCore = canonicalAlphaCoreComponents(rowAlpha, rowText);
  const ruleStructureScore = queryCore.rules && rowCore.rules
    ? (queryCore.rules === rowCore.rules ? 1 : jaccardText(queryCore.rules, rowCore.rules))
    : 0;
  const primaryExitScore = queryCore.primary_exit_mode && rowCore.primary_exit_mode
    && queryCore.primary_exit_trigger && rowCore.primary_exit_trigger
    ? (
      (queryCore.primary_exit_mode === rowCore.primary_exit_mode ? 0.4 : 0)
      + (queryCore.primary_exit_trigger === rowCore.primary_exit_trigger
        ? 0.6
        : 0.6 * jaccardText(queryCore.primary_exit_trigger, rowCore.primary_exit_trigger))
    )
    : 0;
  const dimensions = [
    { name: "family", weight: 0.06, query: queryCore.family, row: rowCore.family },
    { name: "backbone", weight: 0.12, query: queryCore.backbone, row: rowCore.backbone },
    { name: "reference", weight: 0.18, query: queryCore.reference, row: rowCore.reference },
    { name: "setup", weight: 0.10, query: queryCore.setup, row: rowCore.setup },
    { name: "entry_trigger", weight: 0.17, query: queryCore.entry_trigger || queryCore.logic, row: rowCore.entry_trigger || rowCore.logic },
    { name: "rules", weight: 0.12, query: queryCore.rules, row: rowCore.rules, fixed_score: ruleStructureScore },
    { name: "direction", weight: 0.04, query: queryCore.direction, row: rowCore.direction },
    { name: "entry_time_structure", weight: 0.07, query: queryCore.entry_time_structure, row: rowCore.entry_time_structure },
    {
      name: "primary_exit",
      weight: 0.14,
      query: [queryCore.primary_exit_mode, queryCore.primary_exit_trigger].filter(Boolean).join(" "),
      row: [rowCore.primary_exit_mode, rowCore.primary_exit_trigger].filter(Boolean).join(" "),
      fixed_score: primaryExitScore
    }
  ];
  const comparable = dimensions
    .filter((dimension) => dimension.query && dimension.row)
    .map((dimension) => ({
      ...dimension,
      score: dimension.fixed_score ?? (dimension.query === dimension.row ? 1 : jaccardText(dimension.query, dimension.row))
    }));
  const comparableWeight = comparable.reduce((sum, dimension) => sum + dimension.weight, 0);
  let coreScore = comparableWeight
    ? comparable.reduce((sum, dimension) => sum + (dimension.score * dimension.weight), 0) / comparableWeight
    : 0;
  const materialCoreFields = comparable
    .filter((dimension) => !["family", "backbone"].includes(dimension.name))
    .map((dimension) => dimension.name);
  if (!materialCoreFields.length) {
    coreScore = Math.min(coreScore, 0.35);
  } else if (
    materialCoreFields.length === 1
    && canonicalAlphaTokenCount(comparable.find((dimension) => dimension.name === materialCoreFields[0])?.row) < 2
  ) {
    coreScore = Math.min(coreScore, 0.7);
  }

  const queryFingerprint = canonicalAlphaFingerprint(queryAlpha, querySummary);
  const rowFingerprint = canonicalAlphaFingerprint(rowAlpha, rowText);
  const exactCoreMatch = Boolean(
    queryFingerprint
      && queryFingerprint === rowFingerprint
      && hasNontrivialAlphaCore(queryCore)
      && hasNontrivialAlphaCore(rowCore)
  );
  if (exactCoreMatch) coreScore = 1;

  const queryEffective = effectiveAlphaSignature(queryAlpha);
  const rowEffective = effectiveAlphaSignature(rowAlpha);
  const contextDimensions = [
    {
      name: "asset",
      weight: 0.35,
      query: normalizeComparableText(queryEffective.asset),
      row: normalizeComparableText(rowEffective.asset),
      score: normalizeComparableText(queryEffective.asset) === normalizeComparableText(rowEffective.asset) ? 1 : 0
    },
    {
      name: "timeframe",
      weight: 0.25,
      query: normalizeComparableText(queryEffective.timeframe),
      row: normalizeComparableText(rowEffective.timeframe),
      score: normalizeComparableText(queryEffective.timeframe) === normalizeComparableText(rowEffective.timeframe) ? 1 : 0
    },
    {
      name: "filters",
      weight: 0.20,
      query: stringList(queryEffective.filters, 12),
      row: stringList(rowEffective.filters, 12),
      score: arrayOverlapScore(queryEffective.filters, rowEffective.filters)
    },
  ].filter((dimension) => (
    Array.isArray(dimension.query)
      ? dimension.query.length > 0 && dimension.row.length > 0
      : Boolean(dimension.query && dimension.row)
  ));
  const contextWeight = contextDimensions.reduce((sum, dimension) => sum + dimension.weight, 0);
  const contextScore = contextWeight
    ? contextDimensions.reduce((sum, dimension) => sum + (dimension.score * dimension.weight), 0) / contextWeight
    : 0;

  return {
    core_score: Number(coreScore.toFixed(6)),
    context_score: Number(contextScore.toFixed(6)),
    exact_core_match: exactCoreMatch,
    query_fingerprint: queryFingerprint,
    row_fingerprint: rowFingerprint,
    comparable_core_fields: comparable.map((dimension) => dimension.name),
    material_core_fields: materialCoreFields,
    core_components: {
      query: queryCore,
      row: rowCore
    },
    dimension_scores: Object.fromEntries(
      comparable.map((dimension) => [dimension.name, Number(dimension.score.toFixed(6))])
    )
  };
}

function hasCoreBacktestMetrics(metrics) {
  if (!metrics || typeof metrics !== "object") return false;
  const summary = conditionMetricSummary(metrics);
  return summary.profit_factor !== null && summary.trade_count !== null && summary.trade_count > 0;
}

function conditionStatusRank(status) {
  return {
    broad_candidate: 0,
    broad_approved: 1,
    optimized_passed: 2,
    forward_passed: 3,
    stored_for_review: 4,
    rejected: 5
  }[status] ?? 0;
}

function shouldReplaceConditionStatus(currentStatus, nextStatus) {
  if (!currentStatus) return true;
  if (nextStatus === "rejected") return !["forward_passed", "stored_for_review"].includes(currentStatus);
  return conditionStatusRank(nextStatus) >= conditionStatusRank(currentStatus) || currentStatus === "rejected";
}

async function dbUpsertStrategyCondition(client, record) {
  const strategyId = await optionalExistingStrategyId(client, record.strategy_id);
  if (!strategyId) {
    throw new Error(`strategy_id does not reference an existing PostgreSQL record: ${record.strategy_id}`);
  }
  const variantId = await optionalExistingVariantId(client, record.variant_id);
  const asset = String(record.asset || "").toUpperCase();
  const timeframe = String(record.timeframe || "").toUpperCase();
  const conditionId = safeId(record.condition_id || idFromParts("condition", [strategyId, asset, timeframe]));
  const existing = await client.query(
    `
      SELECT *
      FROM strategy_condition
      WHERE strategy_id = $1 AND asset = $2 AND timeframe = $3
      LIMIT 1
    `,
    [strategyId, asset, timeframe]
  );
  const current = existing.rows[0] || null;
  if (current?.result_selected) return current;
  const replacingRevision = Boolean(current && variantId && current.variant_id !== variantId);
  const status = replacingRevision || shouldReplaceConditionStatus(current?.status, record.status || "broad_candidate")
    ? (record.status || "broad_candidate")
    : current.status;
  const broad = conditionMetricSummary(record.broad_metrics);
  const inSample = conditionMetricSummary(record.in_sample_metrics);
  const forward = conditionMetricSummary(record.forward_metrics);
  const result = await client.query(
    `
      INSERT INTO strategy_condition (
        condition_id, strategy_id, variant_id, asset, timeframe, status,
        default_parameters_json, optimized_parameters_json, final_parameters_json,
        parameter_search_plan_json, parameter_trait_curves_json, filters_json,
        broad_metrics_json, broad_profit_factor, broad_trade_count, broad_robust_factor, broad_traits_json,
        in_sample_metrics_json, in_sample_profit_factor, in_sample_trade_count, in_sample_robust_factor, in_sample_traits_json,
        forward_metrics_json, forward_profit_factor, forward_trade_count, forward_robust_factor, forward_traits_json,
        final_reoptimization_metrics_json, final_mq5_cos_uri, final_mq5_sha256, final_file_name, updated_at
      )
      VALUES (
        $1, $2, $3, $4, $5, $6,
        $7::jsonb, $8::jsonb, $9::jsonb,
        $10::jsonb, $11::jsonb, $12::jsonb,
        $13::jsonb, $14, $15, $16, $17::jsonb,
        $18::jsonb, $19, $20, $21, $22::jsonb,
        $23::jsonb, $24, $25, $26, $27::jsonb,
        $28::jsonb, $29, $30, $31, now()
      )
      ON CONFLICT (strategy_id, asset, timeframe)
      DO UPDATE SET
        variant_id = COALESCE(EXCLUDED.variant_id, strategy_condition.variant_id),
        status = EXCLUDED.status,
        final_reoptimization_search_plan_json = CASE WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN '{}'::jsonb ELSE strategy_condition.final_reoptimization_search_plan_json END,
        final_reoptimization_trait_curves_json = CASE WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN '{}'::jsonb ELSE strategy_condition.final_reoptimization_trait_curves_json END,
        default_parameters_json = CASE WHEN EXCLUDED.default_parameters_json = '{}'::jsonb THEN strategy_condition.default_parameters_json ELSE EXCLUDED.default_parameters_json END,
        optimized_parameters_json = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.optimized_parameters_json
          WHEN EXCLUDED.optimized_parameters_json = '{}'::jsonb THEN strategy_condition.optimized_parameters_json
          ELSE EXCLUDED.optimized_parameters_json
        END,
        final_parameters_json = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.final_parameters_json
          WHEN EXCLUDED.final_parameters_json = '{}'::jsonb THEN strategy_condition.final_parameters_json
          ELSE EXCLUDED.final_parameters_json
        END,
        parameter_search_plan_json = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.parameter_search_plan_json
          WHEN EXCLUDED.parameter_search_plan_json = '{}'::jsonb THEN strategy_condition.parameter_search_plan_json
          ELSE EXCLUDED.parameter_search_plan_json
        END,
        parameter_trait_curves_json = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.parameter_trait_curves_json
          WHEN EXCLUDED.parameter_trait_curves_json = '{}'::jsonb THEN strategy_condition.parameter_trait_curves_json
          ELSE EXCLUDED.parameter_trait_curves_json
        END,
        filters_json = CASE WHEN EXCLUDED.filters_json = '[]'::jsonb THEN strategy_condition.filters_json ELSE EXCLUDED.filters_json END,
        broad_metrics_json = CASE WHEN EXCLUDED.broad_metrics_json = '{}'::jsonb THEN strategy_condition.broad_metrics_json ELSE EXCLUDED.broad_metrics_json END,
        broad_profit_factor = COALESCE(EXCLUDED.broad_profit_factor, strategy_condition.broad_profit_factor),
        broad_trade_count = COALESCE(EXCLUDED.broad_trade_count, strategy_condition.broad_trade_count),
        broad_robust_factor = COALESCE(EXCLUDED.broad_robust_factor, strategy_condition.broad_robust_factor),
        broad_traits_json = CASE WHEN EXCLUDED.broad_traits_json = '{}'::jsonb THEN strategy_condition.broad_traits_json ELSE EXCLUDED.broad_traits_json END,
        in_sample_metrics_json = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.in_sample_metrics_json
          WHEN EXCLUDED.in_sample_metrics_json = '{}'::jsonb THEN strategy_condition.in_sample_metrics_json
          ELSE EXCLUDED.in_sample_metrics_json
        END,
        in_sample_profit_factor = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.in_sample_profit_factor
          ELSE COALESCE(EXCLUDED.in_sample_profit_factor, strategy_condition.in_sample_profit_factor)
        END,
        in_sample_trade_count = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.in_sample_trade_count
          ELSE COALESCE(EXCLUDED.in_sample_trade_count, strategy_condition.in_sample_trade_count)
        END,
        in_sample_robust_factor = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.in_sample_robust_factor
          ELSE COALESCE(EXCLUDED.in_sample_robust_factor, strategy_condition.in_sample_robust_factor)
        END,
        in_sample_traits_json = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.in_sample_traits_json
          WHEN EXCLUDED.in_sample_traits_json = '{}'::jsonb THEN strategy_condition.in_sample_traits_json
          ELSE EXCLUDED.in_sample_traits_json
        END,
        forward_metrics_json = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.forward_metrics_json
          WHEN EXCLUDED.forward_metrics_json = '{}'::jsonb THEN strategy_condition.forward_metrics_json
          ELSE EXCLUDED.forward_metrics_json
        END,
        forward_profit_factor = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.forward_profit_factor
          ELSE COALESCE(EXCLUDED.forward_profit_factor, strategy_condition.forward_profit_factor)
        END,
        forward_trade_count = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.forward_trade_count
          ELSE COALESCE(EXCLUDED.forward_trade_count, strategy_condition.forward_trade_count)
        END,
        forward_robust_factor = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.forward_robust_factor
          ELSE COALESCE(EXCLUDED.forward_robust_factor, strategy_condition.forward_robust_factor)
        END,
        forward_traits_json = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.forward_traits_json
          WHEN EXCLUDED.forward_traits_json = '{}'::jsonb THEN strategy_condition.forward_traits_json
          ELSE EXCLUDED.forward_traits_json
        END,
        final_reoptimization_metrics_json = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.final_reoptimization_metrics_json
          WHEN EXCLUDED.final_reoptimization_metrics_json = '{}'::jsonb THEN strategy_condition.final_reoptimization_metrics_json
          ELSE EXCLUDED.final_reoptimization_metrics_json
        END,
        final_mq5_cos_uri = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.final_mq5_cos_uri
          ELSE COALESCE(NULLIF(EXCLUDED.final_mq5_cos_uri, ''), strategy_condition.final_mq5_cos_uri)
        END,
        final_mq5_sha256 = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.final_mq5_sha256
          ELSE COALESCE(NULLIF(EXCLUDED.final_mq5_sha256, ''), strategy_condition.final_mq5_sha256)
        END,
        final_file_name = CASE
          WHEN EXCLUDED.variant_id IS NOT NULL AND strategy_condition.variant_id IS DISTINCT FROM EXCLUDED.variant_id THEN EXCLUDED.final_file_name
          ELSE COALESCE(NULLIF(EXCLUDED.final_file_name, ''), strategy_condition.final_file_name)
        END,
        updated_at = now()
      RETURNING *
    `,
    [
      current?.condition_id || conditionId,
      strategyId,
      variantId,
      asset,
      timeframe,
      status,
      jsonb(record.default_parameters),
      jsonb(record.optimized_parameters),
      jsonb(record.final_parameters),
      jsonb(record.parameter_search_plan),
      jsonb(record.parameter_trait_curves),
      jsonb(record.filters, []),
      jsonb(record.broad_metrics),
      broad.profit_factor,
      broad.trade_count,
      broad.robust_factor,
      jsonb(record.broad_traits),
      jsonb(record.in_sample_metrics),
      inSample.profit_factor,
      inSample.trade_count,
      inSample.robust_factor,
      jsonb(record.in_sample_traits),
      jsonb(record.forward_metrics),
      forward.profit_factor,
      forward.trade_count,
      forward.robust_factor,
      jsonb(record.forward_traits),
      jsonb(record.final_reoptimization_metrics),
      record.final_mq5_cos_uri || null,
      record.final_mq5_sha256 || null,
      record.final_file_name || null
    ]
  );
  const condition = result.rows[0];
  const baseline = await client.query("SELECT COALESCE(research_source_sha256,source_verified_sha256) AS source_verified_sha256 FROM strategy_variant WHERE variant_id=$1",[variantId]);
  if (baseline.rows[0]?.source_verified_sha256) await client.query(
    "UPDATE strategy_condition SET research_source_sha256=CASE WHEN $3 THEN $2 ELSE COALESCE(research_source_sha256,$2) END WHERE condition_id=$1",
    [condition.condition_id,baseline.rows[0].source_verified_sha256,Boolean(current && current.variant_id!==variantId)]);
  return condition;
}

async function reconcileBroadApprovedConditions(client) {
  const result = await client.query(
    `
      SELECT DISTINCT ON (we.strategy_id, COALESCE(NULLIF(sv.intended_asset, ''), ''), COALESCE(NULLIF(sv.intended_timeframe, ''), ''))
        we.strategy_id,
        COALESCE(we.variant_id, s.current_variant_id) AS variant_id,
        COALESCE(NULLIF(sv.intended_asset, ''), '') AS asset,
        COALESCE(NULLIF(sv.intended_timeframe, ''), '') AS timeframe,
        COALESCE(sv.parameter_manifest_json, '{}'::jsonb) AS parameter_manifest_json,
        COALESCE(s.filters_json, '[]'::jsonb) AS filters_json,
        we.payload_json
      FROM workflow_event we
      JOIN strategy s ON s.strategy_id = we.strategy_id
      LEFT JOIN strategy_variant sv ON sv.variant_id = COALESCE(we.variant_id, s.current_variant_id)
      WHERE we.state = 'autonomous_loop.broad_characterization'
        AND we.status = 'completed'
        AND we.payload_json->>'outcome' = 'broad_approved'
        AND s.current_status = 'candidate'
        AND COALESCE(NULLIF(sv.intended_asset, ''), '') <> ''
        AND COALESCE(NULLIF(sv.intended_timeframe, ''), '') <> ''
        AND NOT EXISTS (
          SELECT 1
          FROM strategy_condition sc
          WHERE sc.strategy_id = we.strategy_id
            AND sc.asset = COALESCE(NULLIF(sv.intended_asset, ''), '')
            AND sc.timeframe = COALESCE(NULLIF(sv.intended_timeframe, ''), '')
        )
      ORDER BY we.strategy_id, COALESCE(NULLIF(sv.intended_asset, ''), ''), COALESCE(NULLIF(sv.intended_timeframe, ''), ''), we.created_at DESC
      LIMIT 20
    `
  );
  const recorded = [];
  for (const row of result.rows) {
    const condition = await dbUpsertStrategyCondition(client, {
      strategy_id: row.strategy_id,
      variant_id: row.variant_id,
      asset: row.asset,
      timeframe: row.timeframe,
      status: "broad_approved",
      default_parameters: row.parameter_manifest_json,
      filters: row.filters_json,
      broad_metrics: row.payload_json?.evaluation?.metrics || {},
      broad_traits: row.payload_json?.evaluation || {}
    });
    await client.query("UPDATE strategy SET updated_at = now() WHERE strategy_id = $1", [condition.strategy_id]);
    recorded.push(condition.condition_id);
  }
  return recorded;
}

async function dbReconcileStrategyLifecycle(client, strategyId, reason = "Condition-stage lifecycle reconciliation.") {
  const strategyResult = await client.query(
    "SELECT current_status FROM strategy WHERE strategy_id = $1 FOR UPDATE",
    [strategyId]
  );
  if (!strategyResult.rowCount) return { recorded: false, reason: "strategy_not_found" };

  const currentStatus = strategyResult.rows[0].current_status;
  const conditionResult = await client.query(
    "SELECT status,result_status,result_selected FROM strategy_condition WHERE strategy_id = $1 ORDER BY created_at, condition_id",
    [strategyId]
  );
  const conditionStatuses = conditionResult.rows.map((row) => row.result_selected && ["retired","rejected"].includes(row.result_status) ? "rejected" : row.status);
  if (currentStatus === "candidate" && conditionStatuses.length === 0) {
    const conditionless = await dbRejectConditionlessFailedCandidates(client, {
      strategyId,
      minAgeMinutes: 0,
      reason: `${reason} No condition rows were produced and the broad-characterization run failed.`
    });
    if (conditionless.length) {
      return {
        recorded: true,
        status_event_id: conditionless[0].status_event_id,
        strategy_id: strategyId,
        old_status: currentStatus,
        new_status: "rejected",
        condition_statuses: conditionStatuses,
        reason: conditionless[0].reason,
        conditionless_failed_candidate: true
      };
    }
  }
  const desiredStatus = desiredLifecycleStatus(currentStatus, conditionStatuses);
  if (desiredStatus === currentStatus) {
    return {
      recorded: false,
      strategy_id: strategyId,
      old_status: currentStatus,
      new_status: currentStatus,
      condition_statuses: conditionStatuses,
      reason: "already_reconciled"
    };
  }

  const statusEventId = idFromParts("status", [strategyId, currentStatus, desiredStatus, reason, Date.now()]);
  await client.query(
    "UPDATE strategy SET current_status = $2, updated_at = now() WHERE strategy_id = $1",
    [strategyId, desiredStatus]
  );
  await client.query(
    `
      INSERT INTO strategy_status_history (status_event_id, strategy_id, old_status, new_status, reason)
      VALUES ($1, $2, $3, $4, $5)
      ON CONFLICT (status_event_id) DO NOTHING
    `,
    [statusEventId, strategyId, currentStatus, desiredStatus, reason]
  );
  await dbWriteWorkflowEvent(client, {
    event_id: idFromParts("event", ["strategy.lifecycle_reconciled", statusEventId]),
    strategy_id: strategyId,
    state: "strategy.lifecycle_reconciled",
    status: "completed",
    payload_json: {
      old_status: currentStatus,
      new_status: desiredStatus,
      condition_statuses: conditionStatuses,
      reason
    }
  });
  return {
    recorded: true,
    status_event_id: statusEventId,
    strategy_id: strategyId,
    old_status: currentStatus,
    new_status: desiredStatus,
    condition_statuses: conditionStatuses,
    reason
  };
}

async function dbRejectConditionlessFailedCandidates(client, options = {}) {
  const strategyId = String(options.strategyId || "").trim() || null;
  const minAgeMinutes = Math.max(0, Number(options.minAgeMinutes ?? 30) || 0);
  const reason = String(options.reason || "Rejected conditionless failed candidate: broad characterization failed before any condition row was produced.").slice(0, 500);
  const result = await client.query(
    `
      WITH eligible AS (
        SELECT s.strategy_id, s.current_status AS old_status
        FROM strategy s
        WHERE s.current_status = 'candidate'
          AND ($1::text IS NULL OR s.strategy_id = $1)
          AND s.created_at <= now() - ($2::numeric * interval '1 minute')
          AND NOT EXISTS (
            SELECT 1
            FROM strategy_condition sc
            WHERE sc.strategy_id = s.strategy_id
          )
          AND EXISTS (
            SELECT 1
            FROM run r
            WHERE r.strategy_id = s.strategy_id
              AND r.run_type = 'broad_characterization'
              AND r.status = 'failed'
          )
        FOR UPDATE OF s
      )
      UPDATE strategy s
      SET current_status = 'rejected', updated_at = now()
      FROM eligible e
      WHERE s.strategy_id = e.strategy_id
      RETURNING s.strategy_id, e.old_status, s.current_status AS new_status
    `,
    [strategyId, minAgeMinutes]
  );
  const rejected = [];
  for (const row of result.rows) {
    const statusEventId = idFromParts("status", [row.strategy_id, row.old_status, row.new_status, reason, Date.now()]);
    await client.query(
      `
        INSERT INTO strategy_status_history (status_event_id, strategy_id, old_status, new_status, reason)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (status_event_id) DO NOTHING
      `,
      [statusEventId, row.strategy_id, row.old_status, row.new_status, reason]
    );
    await dbWriteWorkflowEvent(client, {
      event_id: idFromParts("event", ["strategy.conditionless_candidate_rejected", statusEventId]),
      strategy_id: row.strategy_id,
      state: "strategy.conditionless_candidate_rejected",
      status: "completed",
      payload_json: {
        old_status: row.old_status,
        new_status: row.new_status,
        reason
      }
    });
    rejected.push({
      strategy_id: row.strategy_id,
      old_status: row.old_status,
      new_status: row.new_status,
      status_event_id: statusEventId,
      reason
    });
  }
  return rejected;
}

function extractResearchSourceCandidates(value, limit, out = []) {
  if (out.length >= limit || value === null || value === undefined) return out;
  if (Array.isArray(value)) {
    for (const item of value) {
      extractResearchSourceCandidates(item, limit, out);
      if (out.length >= limit) break;
    }
    return out;
  }
  if (typeof value !== "object") return out;

  const url = value.url || value.link || value.href || value.source_url;
  const title = value.title || value.name || value.heading || value.source_title;
  if (url || title) {
    out.push({
      url: url ? String(url) : null,
      title: title ? String(title) : null,
      metadata: value
    });
  }

  for (const child of Object.values(value)) {
    if (out.length >= limit) break;
    if (child && typeof child === "object") extractResearchSourceCandidates(child, limit, out);
  }
  return out;
}

function shapeOf(value) {
  if (Array.isArray(value)) return `array(${value.length})`;
  if (value && typeof value === "object") return `object(${Object.keys(value).slice(0, 8).join(",")})`;
  return typeof value;
}

function requireEnv(keys) {
  const missing = keys.filter((key) => !process.env[key]);
  if (missing.length > 0) {
    throw new Error(`Missing env: ${missing.join(", ")}`);
  }
}

async function fetchJson(url, init, timeoutMs = 30000) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, { ...init, signal: controller.signal });
    const text = await response.text();
    let json = null;
    try {
      json = text ? JSON.parse(text) : null;
    } catch {
      throw new Error(`HTTP ${response.status}: non-JSON response ${text.slice(0, 200)}`);
    }
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}: ${JSON.stringify(json).slice(0, 300)}`);
    }
    return json;
  } finally {
    clearTimeout(timeout);
  }
}

let vectorizeIndexInfoCache = null;
let vectorizeMetadataIndexCache = null;
const alphaCoreEmbeddingCache = new Map();
const alphaCoreEmbeddingCacheMaxEntries = 32;
const alphaCoreEmbeddingCacheMaxAgeMs = 15 * 60 * 1000;

async function vectorizeIndexInfo(maxAgeMs = 600000) {
  if (vectorizeIndexInfoCache && Date.now() - vectorizeIndexInfoCache.fetched_at_ms < maxAgeMs) {
    return vectorizeIndexInfoCache.info;
  }
  requireEnv(["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_VECTORIZE_INDEX"]);
  try {
    const json = await fetchJson(
      `https://api.cloudflare.com/client/v4/accounts/${process.env.CLOUDFLARE_ACCOUNT_ID}/vectorize/v2/indexes/${process.env.CLOUDFLARE_VECTORIZE_INDEX}/info`,
      {
        method: "GET",
        headers: {
          "Authorization": `Bearer ${process.env.CLOUDFLARE_API_TOKEN}`,
          "Accept": "application/json"
        }
      },
      10000
    );
    const info = json?.result || {};
    vectorizeIndexInfoCache = { fetched_at_ms: Date.now(), info };
    return info;
  } catch {
    const dimensions = positiveInteger(process.env.TIRO_CLOUDFLARE_VECTORIZE_DIMENSIONS, 0);
    const vectorCount = positiveInteger(process.env.TIRO_CLOUDFLARE_VECTORIZE_ESTIMATED_VECTOR_COUNT, 0);
    return { dimensions, vectorCount, from_env_hint: true };
  }
}

function buildVectorizeMetadataFilter(rawFilters = {}) {
  const filters = normalizeMemorySearchFilters(rawFilters);
  const filter = {};
  if (filters.asset) filter.asset = filters.asset;
  if (filters.timeframe) filter.timeframe = filters.timeframe;
  if (filters.kind) filter.kind = filters.kind;
  if (filters.core_policy_version) filter.core_policy_version = filters.core_policy_version;
  if (filters.stage) filter.stage = filters.stage;
  if (filters.guidance_tier) filter.guidance_tier = filters.guidance_tier;
  if (filters.min_guidance_score !== null) filter.guidance_score = { $gte: filters.min_guidance_score };
  return filter;
}

async function vectorizeMetadataIndexNames(maxAgeMs = 600000) {
  if (vectorizeMetadataIndexCache && Date.now() - vectorizeMetadataIndexCache.fetched_at_ms < maxAgeMs) {
    return vectorizeMetadataIndexCache.names;
  }
  requireEnv(["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_VECTORIZE_INDEX"]);
  try {
    const json = await fetchJson(
      `https://api.cloudflare.com/client/v4/accounts/${process.env.CLOUDFLARE_ACCOUNT_ID}/vectorize/v2/indexes/${process.env.CLOUDFLARE_VECTORIZE_INDEX}/metadata_index/list`,
      {
        method: "GET",
        headers: {
          "Authorization": `Bearer ${process.env.CLOUDFLARE_API_TOKEN}`,
          "Accept": "application/json"
        }
      },
      10000
    );
    const names = new Set((json?.result?.metadataIndexes || json?.result?.indexes || []).map((item) => String(item.propertyName || item.name || "")));
    vectorizeMetadataIndexCache = { fetched_at_ms: Date.now(), names };
    return names;
  } catch {
    return new Set();
  }
}

async function embedText(text) {
  requireEnv(["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"]);
  const model = process.env.CLOUDFLARE_EMBEDDING_MODEL || "@cf/baai/bge-m3";
  const json = await budget.guard(
    {
      provider: "cloudflare",
      service: "workers_ai",
      operation: "embedding",
      usage: {
        request_units: 1,
        text_chars: text.length
      },
      metadata: {
        model,
        text_sha256: sha256Text(text).slice(0, 24)
      }
    },
    () => fetchJson(
      `https://api.cloudflare.com/client/v4/accounts/${process.env.CLOUDFLARE_ACCOUNT_ID}/ai/run/${model}`,
      {
        method: "POST",
        headers: {
          "Authorization": `Bearer ${process.env.CLOUDFLARE_API_TOKEN}`,
          "Content-Type": "application/json"
        },
        body: JSON.stringify({ text: [text] })
      },
      positiveInteger(process.env.TIRO_CLOUDFLARE_EMBEDDING_TIMEOUT_MS, 60000)
    )
  );
  const vector = extractEmbeddingVector(json);
  return {
    model,
    vector,
    dimensions: vector.length
  };
}

async function embedAlphaCoreText(text) {
  const embeddingText = String(text || "").slice(0, 6000);
  if (!embeddingText) throw new Error("Alpha-catalog embedding text is empty.");
  const cacheKey = sha256Text(embeddingText);
  const cached = alphaCoreEmbeddingCache.get(cacheKey);
  if (cached && Date.now() - cached.cached_at_ms < alphaCoreEmbeddingCacheMaxAgeMs) {
    return { ...cached.embedding, reused: true };
  }
  const embedding = await embedText(embeddingText);
  alphaCoreEmbeddingCache.set(cacheKey, {
    cached_at_ms: Date.now(),
    embedding
  });
  while (alphaCoreEmbeddingCache.size > alphaCoreEmbeddingCacheMaxEntries) {
    alphaCoreEmbeddingCache.delete(alphaCoreEmbeddingCache.keys().next().value);
  }
  return { ...embedding, reused: false };
}

function alphaCatalogProfile(alphaSignature, record = {}) {
  const effectiveAlpha = effectiveAlphaSignature(alphaSignature, record);
  const core = canonicalAlphaCoreComponents(effectiveAlpha, record.logic_summary || record.summary || "");
  const embeddingText = canonicalAlphaCoreText(effectiveAlpha, record.logic_summary || record.summary || "");
  return {
    alpha_signature: effectiveAlpha,
    family: core.family,
    backbone: core.backbone,
    reference_structure: core.reference,
    non_replaceable_setup: core.setup,
    entry_trigger: core.entry_trigger || core.logic,
    directional_behavior: core.direction,
    entry_time_structure: core.entry_time_structure,
    primary_exit_mode: core.primary_exit_mode,
    primary_exit_trigger: core.primary_exit_trigger,
    core_policy_version: alphaCorePolicyVersion,
    core_hash: canonicalAlphaFingerprint(effectiveAlpha, record.logic_summary || record.summary || ""),
    embedding_text: embeddingText
  };
}

function alphaCatalogVectorId(recordKind, strategyId, variantId = "", coreHash = "") {
  const identity = coreHash || `${recordKind}:${variantId || strategyId}`;
  return `alpha_v3_${sha256Text(`${alphaCorePolicyVersion}:${identity}`).slice(0, 32)}`;
}

function alphaCatalogVectorMetadata(profile, record = {}) {
  return Object.fromEntries(Object.entries({
    kind: "alpha_catalog",
    record_kind: record.record_kind === "strategy_variant" ? "strategy_variant" : "strategy",
    strategy_id: record.strategy_id || null,
    variant_id: record.record_kind === "strategy_variant" ? record.variant_id || null : null,
    core_policy_version: profile.core_policy_version,
    strategy_status_at_index: record.strategy_status || "candidate",
    lifecycle_cohort_at_index: alphaLifecycleCohort(record.strategy_status || "candidate"),
    strategy_family: profile.family || null,
    backbone_name: profile.backbone || null,
    reference_structure: profile.reference_structure ? profile.reference_structure.slice(0, 500) : null,
    non_replaceable_setup: profile.non_replaceable_setup ? profile.non_replaceable_setup.slice(0, 500) : null,
    entry_trigger: profile.entry_trigger ? profile.entry_trigger.slice(0, 500) : null,
    entry_rule: profile.entry_trigger ? profile.entry_trigger.slice(0, 500) : null,
    directional_behavior: profile.directional_behavior ? profile.directional_behavior.slice(0, 240) : null,
    entry_time_structure: profile.entry_time_structure ? profile.entry_time_structure.slice(0, 360) : null,
    primary_exit_mode: profile.primary_exit_mode ? profile.primary_exit_mode.slice(0, 120) : null,
    primary_exit_trigger: profile.primary_exit_trigger ? profile.primary_exit_trigger.slice(0, 500) : null,
    strategy_name: record.strategy_name ? String(record.strategy_name).slice(0, 240) : null,
    core_hash: profile.core_hash,
    embedding_text_sha256: sha256Text(profile.embedding_text),
    source_updated_at: record.source_updated_at || nowIso(),
    db_recorded: true
  }).filter(([, value]) => value !== undefined && value !== null && value !== ""));
}

async function upsertAlphaCatalogEntry(record = {}) {
  const profile = alphaCatalogProfile(record.alpha_signature, record);
  if (
    !profile.embedding_text
    || !profile.core_hash
    || !hasNontrivialAlphaCore(canonicalAlphaCoreComponents(profile.alpha_signature, record.logic_summary || record.summary || ""))
  ) {
    return {
      status: "skipped",
      reason: "effective_alpha_core_not_nontrivial"
    };
  }
  const embedding = await embedAlphaCoreText(profile.embedding_text);
  const vectorId = alphaCatalogVectorId(record.record_kind, record.strategy_id, record.variant_id, profile.core_hash);
  const upsert = await vectorizeUpsert({
    id: vectorId,
    values: embedding.vector,
    metadata: alphaCatalogVectorMetadata(profile, record)
  });
  return {
    status: "ok",
    vectorize_id: vectorId,
    core_hash: profile.core_hash,
    embedding_model: embedding.model,
    embedding_dimensions: embedding.dimensions,
    embedding_reused: embedding.reused,
    vectorize_mutation_id: upsert.result?.mutationId || null
  };
}

function acceptedV1AlphaCatalogEligible(record = {}) {
  const duplicateCheck = plainObject(record.duplicate_alpha_check);
  const finalDecision = String(duplicateCheck.final_decision || "").trim().toLowerCase();
  const verdict = String(duplicateCheck.duplicate_alpha_verdict || "").trim().toLowerCase();
  return !compactText(record.parent_variant_id, 160)
    && (finalDecision === "pass" || verdict === "not_duplicate");
}

async function persistAcceptedV1AlphaCatalogEntry(record = {}) {
  let outcome;
  try {
    outcome = await upsertAlphaCatalogEntry({
      ...record,
      record_kind: "strategy"
    });
  } catch (error) {
    outcome = {
      status: "failed",
      error: sanitizeLogText(error instanceof Error ? error.message : error),
      persistence_policy: "strategy_db_commit_preserved"
    };
  }

  let audit;
  try {
    audit = await withDb(async (client) => {
      const eventId = await dbWriteWorkflowEvent(client, {
        event_id: idFromParts("event", [
          "strategy.alpha_catalog_vector",
          record.strategy_id,
          outcome.core_hash || record.variant_id || "v1"
        ]),
        strategy_id: record.strategy_id,
        variant_id: record.variant_id || null,
        state: "strategy.alpha_catalog_vector",
        status: outcome.status === "ok" ? "completed" : outcome.status === "skipped" ? "skipped" : "failed",
        payload_json: {
          policy_version: "v3",
          core_policy_version: alphaCorePolicyVersion,
          vector_kind: "alpha_catalog",
          vectorize_id: outcome.vectorize_id || null,
          core_hash: outcome.core_hash || null,
          embedding_reused: outcome.embedding_reused === true,
          mutation_id: outcome.vectorize_mutation_id || null,
          error: outcome.error || null,
          reason: outcome.reason || null,
          strategy_db_commit_preserved: true,
          human_attention_required: false
        }
      });
      return { recorded: true, workflow_event_id: eventId };
    });
  } catch (error) {
    audit = {
      recorded: false,
      error: sanitizeLogText(error instanceof Error ? error.message : error)
    };
  }
  return {
    ...outcome,
    audit: audit || {
      recorded: false,
      reason: "POSTGRES_DSN_not_configured"
    }
  };
}

function extractEmbeddingVector(json) {
  const candidates = [
    json?.result?.data?.[0],
    json?.result?.data?.[0]?.embedding,
    json?.result?.embeddings?.[0],
    json?.result?.[0],
    json?.data?.[0]?.embedding
  ];
  const vector = candidates.find((candidate) => Array.isArray(candidate) && candidate.every((value) => typeof value === "number"));
  if (!vector) {
    throw new Error("No numeric embedding vector found in Workers AI response.");
  }
  return vector;
}

async function vectorizeUpsert(vector) {
  requireEnv(["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_VECTORIZE_INDEX"]);
  const body = `${JSON.stringify(vector)}\n`;
  return budget.guard(
    {
      provider: "cloudflare",
      service: "vectorize",
      operation: "upsert",
      usage: {
        request_units: 1,
        vector_count: 1,
        dimensions: Array.isArray(vector?.values) ? vector.values.length : 0,
        body_bytes: Buffer.byteLength(body)
      },
      metadata: {
        index: process.env.CLOUDFLARE_VECTORIZE_INDEX,
        vector_id_sha256: sha256Text(vector?.id || "").slice(0, 24)
      }
    },
    () => fetchJson(
      `https://api.cloudflare.com/client/v4/accounts/${process.env.CLOUDFLARE_ACCOUNT_ID}/vectorize/v2/indexes/${process.env.CLOUDFLARE_VECTORIZE_INDEX}/upsert?unparsable-behavior=error`,
      {
        method: "POST",
        headers: {
          "Authorization": `Bearer ${process.env.CLOUDFLARE_API_TOKEN}`,
          "Content-Type": "application/x-ndjson"
        },
        body
      },
      positiveInteger(process.env.TIRO_CLOUDFLARE_VECTORIZE_TIMEOUT_MS, 60000)
    )
  );
}

async function vectorizeQuery(vector, topK, filters = {}) {
  requireEnv(["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_VECTORIZE_INDEX"]);
  const indexInfo = await vectorizeIndexInfo();
  const dimensions = Array.isArray(vector) ? vector.length : 0;
  const vectorCount = positiveInteger(indexInfo.vectorCount, 0);
  const metadataFilter = buildVectorizeMetadataFilter(filters);
  const metadataFilterKeys = Object.keys(metadataFilter);
  const metadataIndexNames = metadataFilterKeys.length ? await vectorizeMetadataIndexNames() : new Set();
  const hasMetadataFilter = metadataFilterKeys.length > 0 && metadataFilterKeys.every((key) => metadataIndexNames.has(key));
  return budget.guard(
    {
      provider: "cloudflare",
      service: "vectorize",
      operation: "query",
      usage: {
        request_units: 1,
        dimensions,
        index_vector_count: vectorCount,
        index_stored_dimensions: dimensions && vectorCount ? dimensions * vectorCount : 0,
        top_k: topK,
        metadata_filter: hasMetadataFilter
      },
      metadata: {
        index: process.env.CLOUDFLARE_VECTORIZE_INDEX,
        top_k: topK,
        index_vector_count: vectorCount,
        metadata_filter_keys: hasMetadataFilter ? metadataFilterKeys : [],
        metadata_filter_skipped_keys: hasMetadataFilter ? [] : metadataFilterKeys
      }
    },
    () => fetchJson(
      `https://api.cloudflare.com/client/v4/accounts/${process.env.CLOUDFLARE_ACCOUNT_ID}/vectorize/v2/indexes/${process.env.CLOUDFLARE_VECTORIZE_INDEX}/query`,
      {
        method: "POST",
        headers: {
          "Authorization": `Bearer ${process.env.CLOUDFLARE_API_TOKEN}`,
          "Content-Type": "application/json"
        },
        body: JSON.stringify({
          vector,
          topK,
          returnMetadata: "all",
          ...(hasMetadataFilter ? { filter: metadataFilter } : {})
        })
      },
      positiveInteger(process.env.TIRO_CLOUDFLARE_VECTORIZE_TIMEOUT_MS, 60000)
    )
  );
}

function ensureLocalWorkLayout() {
  ensureDir(localWorkRoot);
  for (const relativeDir of plannedLocalWorkDirs) {
    ensureDir(join(localWorkRoot, relativeDir));
  }
}

function envStatus(keys = requiredEnvKeys) {
  return Object.fromEntries(
    keys.map((key) => [
      key,
      {
        present: Boolean(process.env[key])
      }
    ])
  );
}

function pathStatus(path) {
  return {
    path,
    exists: Boolean(path) && existsSync(path)
  };
}

function findFirstExisting(paths) {
  return paths.find((path) => path && existsSync(path)) || null;
}

function runtimeStatus() {
  return {
    node: pathStatus(process.execPath),
    python: pathStatus(
      findFirstExisting([
        process.env.PYTHON_PATH,
        "C:/Users/Administrator/AppData/Local/Programs/Python/Python312/python.exe",
        "C:/Program Files/Python312/python.exe"
      ])
    ),
    git: pathStatus(
      findFirstExisting([
        process.env.GIT_PATH,
        "C:/Program Files/Git/cmd/git.exe",
        "C:/Program Files/Git/bin/git.exe"
      ])
    ),
    psql: pathStatus(
      findFirstExisting([
        process.env.PSQL_PATH,
        "C:/Program Files/PostgreSQL/18/bin/psql.exe",
        "C:/Program Files/PostgreSQL/17/bin/psql.exe",
        "C:/Program Files/PostgreSQL/16/bin/psql.exe"
      ])
    )
  };
}

function providerStatus() {
  const routingPolicy = modelRoutingPolicy(process.env);
  const importantRoute = modelRouteForPurpose(routingPolicy, "mql5_semantic_review", "reasoning");
  const routineRoute = modelRouteForPurpose(routingPolicy, "candidate_idea_generation", "routine");
  const deepseekReasoningConfig = providerConfigForPolicyRoute(importantRoute.primary, importantRoute.model_role);
  const deepseekRoutineConfig = providerConfigForPolicyRoute(routineRoute.primary, routineRoute.model_role);
  const importantFallbackConfig = importantRoute.fallback
    ? providerConfigForPolicyRoute(importantRoute.fallback, importantRoute.model_role)
    : null;
  return {
    deepseek: {
      configured: Boolean(
        deepseekReasoningConfig.api_key
        && deepseekRoutineConfig.api_key
        && (!importantFallbackConfig || importantFallbackConfig.api_key)
      ),
      status: "not_checked",
      route_provider: deepseekReasoningConfig.provider,
      model: deepseekReasoningConfig.model,
      base_url: deepseekReasoningConfig.base_url,
      pricing_period: deepseekReasoningConfig.pricing_period,
      task_routing: publicModelRoutingPolicy(routingPolicy),
      important: {
        route_provider: deepseekReasoningConfig.provider,
        model: deepseekReasoningConfig.model,
        requested_model: deepseekReasoningConfig.requested_model,
        model_role: deepseekReasoningConfig.model_role,
        pricing_period: deepseekReasoningConfig.pricing_period,
        base_url: deepseekReasoningConfig.base_url,
        fallback: importantFallbackConfig ? {
          route_provider: importantFallbackConfig.provider,
          model: importantFallbackConfig.model,
          requested_model: importantFallbackConfig.requested_model,
          max_output_tokens: importantFallbackConfig.max_output_tokens,
          base_url: importantFallbackConfig.base_url
        } : null
      },
      routine: {
        route_provider: deepseekRoutineConfig.provider,
        model: deepseekRoutineConfig.model,
        requested_model: deepseekRoutineConfig.requested_model,
        model_role: deepseekRoutineConfig.model_role,
        max_output_tokens: deepseekRoutineConfig.max_output_tokens,
        pricing_period: deepseekRoutineConfig.pricing_period,
        base_url: deepseekRoutineConfig.base_url
      },
      // Compatibility aliases for consumers that have not adopted task-tier names.
      reasoning: {
        route_provider: deepseekReasoningConfig.provider,
        model: deepseekReasoningConfig.model,
        requested_model: deepseekReasoningConfig.requested_model,
        model_role: deepseekReasoningConfig.model_role,
        pricing_period: deepseekReasoningConfig.pricing_period,
        base_url: deepseekReasoningConfig.base_url
      },
      budget: budget.providerStatus("deepseek")
    },
    unifuncs: {
      configured: Boolean(process.env.UNIFUNCS_API_KEY),
      status: "not_checked",
      budget: budget.providerStatus("unifuncs")
    },
    postgres: {
      configured: Boolean(process.env.POSTGRES_DSN),
      status: "not_checked"
    },
    tencent_cos: {
      configured: Boolean(process.env.TENCENTCLOUD_SECRET_ID && process.env.TENCENTCLOUD_SECRET_KEY && process.env.TENCENT_COS_BUCKET && process.env.TENCENT_COS_REGION),
      status: "not_checked"
    },
    cloudflare_workers_ai: {
      configured: Boolean(process.env.CLOUDFLARE_ACCOUNT_ID && process.env.CLOUDFLARE_API_TOKEN),
      status: "not_checked",
      budget: budget.providerStatus("cloudflare")
    },
    cloudflare_vectorize: {
      configured: Boolean(process.env.CLOUDFLARE_ACCOUNT_ID && process.env.CLOUDFLARE_API_TOKEN && process.env.CLOUDFLARE_VECTORIZE_INDEX),
      status: "not_checked",
      budget: budget.providerStatus("cloudflare")
    }
  };
}

function providerConfigForPolicyRoute(route, modelRole) {
  return deepSeekProviderConfig(process.env, {
    provider: route?.provider,
    modelRole,
    model: route?.model,
    useProviderModelOverride: false
  });
}

function normalizeToolResult(result, requestId) {
  const textPart = result?.content?.find((part) => part.type === "text");
  if (!textPart?.text) return result;

  try {
    const payload = JSON.parse(textPart.text);
    payload.request_id = requestId;
    textPart.text = JSON.stringify(payload, null, 2);
  } catch {
    textPart.text = JSON.stringify(
      {
        ok: false,
        request_id: requestId,
        data: {},
        artifacts: [],
        errors: [{ message: "Tool returned non-JSON text." }]
      },
      null,
      2
    );
    result.isError = true;
  }

  return result;
}

function toolResultText(result) {
  return result?.content?.map((part) => part.text || "").join("\n") || "";
}

function parseToolPayload(result) {
  const text = toolResultText(result);
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

function toolErrorMessages(result) {
  const payload = parseToolPayload(result);
  return Array.isArray(payload?.errors)
    ? payload.errors.map((error) => sanitizeLogText(error?.message || error)).filter(Boolean).slice(0, 5)
    : [];
}

function dateStamp(date = new Date()) {
  return [
    date.getFullYear(),
    String(date.getMonth() + 1).padStart(2, "0"),
    String(date.getDate()).padStart(2, "0")
  ].join("");
}

function dailyLogPath(kind, date = new Date()) {
  return join(logRootPath, kind, `${dateStamp(date)}.jsonl`);
}

function appendJsonLine(path, entry) {
  ensureDir(dirname(path));
  writeFileSync(path, `${JSON.stringify(entry)}\n`, { flag: "a" });
}

function cleanupOldLogsIfNeeded({ force = false } = {}) {
  const now = Date.now();
  if (!force && now - lastLogCleanupAt < logCleanupIntervalMs) return lastLogCleanupResult;
  lastLogCleanupAt = now;
  lastLogCleanupResult = cleanupOldLogs();
  return lastLogCleanupResult;
}

function cleanupOldLogs() {
  const result = {
    retention_days: logRetentionDays,
    cutoff_at: new Date(Date.now() - logRetentionDays * 24 * 60 * 60 * 1000).toISOString(),
    deleted_files: 0,
    kept_files: 0,
    locked_files: 0,
    errors: []
  };
  if (!existsSync(logRootPath)) return result;

  const cutoffMs = Date.now() - logRetentionDays * 24 * 60 * 60 * 1000;
  const root = resolve(logRootPath);
  const walk = (currentDir) => {
    for (const entry of readdirSync(currentDir, { withFileTypes: true })) {
      const path = join(currentDir, entry.name);
      const resolved = resolve(path);
      const relativeToRoot = relative(root, resolved);
      if (!relativeToRoot || relativeToRoot.startsWith("..") || relativeToRoot.includes(":")) continue;

      if (entry.isDirectory()) {
        walk(path);
        continue;
      }
      if (!entry.isFile() || entry.name === ".gitkeep") continue;

      try {
        const stats = statSync(path);
        if (stats.mtimeMs < cutoffMs) {
          unlinkSync(path);
          result.deleted_files += 1;
        } else {
          result.kept_files += 1;
        }
      } catch (error) {
        if (error?.code === "EBUSY" || error?.code === "EPERM") {
          result.kept_files += 1;
          result.locked_files += 1;
          continue;
        }
        result.errors.push({
          path: relativeToRoot,
          message: sanitizeLogText(error instanceof Error ? error.message : String(error))
        });
      }
    }
  };

  try {
    walk(root);
  } catch (error) {
    result.errors.push({
      path: ".",
      message: sanitizeLogText(error instanceof Error ? error.message : String(error))
    });
  }
  return result;
}

function logAgentStep(entry) {
  try {
    cleanupOldLogsIfNeeded();
    appendJsonLine(dailyLogPath("agent_steps"), {
      created_at: nowIso(),
      agent: "tiro",
      ...entry
    });
  } catch {
    // Logging must never break the tool response path.
  }
}

function logToolCall(entry) {
  try {
    cleanupOldLogsIfNeeded();
    appendJsonLine(dailyLogPath("tool_calls"), {
      created_at: nowIso(),
      agent: "tiro",
      ...entry
    });
  } catch {
    // Tool logging must never break the tool response path.
  }
}

function logInputSummary(input) {
  const shape = redactForLog(input ?? null);
  return {
    input_fingerprint_sha256: sha256Text(JSON.stringify(shape)),
    input_keys: input && typeof input === "object" && !Array.isArray(input)
      ? Object.keys(input).sort()
      : []
  };
}

function redactForLog(value) {
  if (Array.isArray(value)) return value.map((item) => redactForLog(item));
  if (!value || typeof value !== "object") {
    if (typeof value === "string") return `<string:${value.length}>`;
    if (typeof value === "number") return "<number>";
    if (typeof value === "boolean") return "<boolean>";
    return value === null ? null : `<${typeof value}>`;
  }

  return Object.fromEntries(
    Object.entries(value).map(([key, child]) => {
      if (isSensitiveLogKey(key)) return [key, "<redacted>"];
      return [key, redactForLog(child)];
    })
  );
}

function isSensitiveLogKey(key) {
  return /(password|passwd|pwd|secret|token|api[_-]?key|authorization|auth|dsn|connection[_-]?string|login|account)/i.test(String(key));
}

function sanitizeLogText(value) {
  return String(value ?? "")
    .replace(/(password|passwd|pwd|secret|token|api[_-]?key|authorization|auth|dsn|login|account)\s*[:=]\s*[^,\s;}]+/gi, "$1=<redacted>")
    .slice(0, 500);
}

function logFilesOverview() {
  const result = {
    root_path: logRootPath,
    file_count: 0,
    total_bytes: 0,
    files: []
  };
  if (!existsSync(logRootPath)) return result;

  const root = resolve(logRootPath);
  const walk = (currentDir) => {
    for (const entry of readdirSync(currentDir, { withFileTypes: true })) {
      const path = join(currentDir, entry.name);
      if (entry.isDirectory()) {
        walk(path);
        continue;
      }
      if (!entry.isFile()) continue;
      const stats = statSync(path);
      const relativePath = relative(root, resolve(path));
      result.file_count += 1;
      result.total_bytes += stats.size;
      result.files.push({
        path: relativePath,
        bytes: stats.size,
        last_write_at: stats.mtime.toISOString()
      });
    }
  };
  walk(root);
  result.files.sort((a, b) => b.last_write_at.localeCompare(a.last_write_at));
  result.files = result.files.slice(0, 30);
  return result;
}

function loggingStatus({ forceCleanup = false } = {}) {
  const cleanup = cleanupOldLogsIfNeeded({ force: forceCleanup });
  return {
    retention_days: logRetentionDays,
    cleanup_interval_ms: logCleanupIntervalMs,
    log_root_path: logRootPath,
    daily_agent_steps_path: dailyLogPath("agent_steps"),
    daily_tool_calls_path: dailyLogPath("tool_calls"),
    legacy_tool_calls_path: legacyToolLogPath,
    last_cleanup: cleanup,
    files: logFilesOverview()
  };
}

function controlFilePath(name) {
  return join(localWorkRoot, "control", name);
}

function readOptionalJson(path, fallback = null) {
  try {
    return existsSync(path) ? readJson(path) : fallback;
  } catch {
    return fallback;
  }
}

function secondsSinceIso(value) {
  const time = Date.parse(value || "");
  return Number.isFinite(time) ? Math.max(0, Math.round((Date.now() - time) / 1000)) : null;
}

function safeProgressDetails(value, depth = 0) {
  if (depth > 4) return "<truncated>";
  if (value instanceof Date) return value.toISOString();
  if (Array.isArray(value)) return value.slice(0, 30).map((item) => safeProgressDetails(item, depth + 1));
  if (!value || typeof value !== "object") {
    if (typeof value === "string") return sanitizeLogText(value);
    return value;
  }
  return Object.fromEntries(
    Object.entries(value).slice(0, 60).map(([key, child]) => {
      if (isSensitiveLogKey(key)) return [key, "<redacted>"];
      return [key, safeProgressDetails(child, depth + 1)];
    })
  );
}

function writeToolProgress(entry) {
  try {
    writeJson(controlFilePath("tool_progress.json"), {
      updated_at: nowIso(),
      ...safeProgressDetails(entry)
    });
  } catch {
    // Progress files are operator-facing telemetry and must not break tool calls.
  }
}

function healthIssue(severity, title, detail, extra = {}) {
  return {
    severity,
    title,
    detail,
    ...safeProgressDetails(extra)
  };
}

function utcDateStamp(date = new Date()) {
  return [
    date.getUTCFullYear(),
    String(date.getUTCMonth() + 1).padStart(2, "0"),
    String(date.getUTCDate()).padStart(2, "0")
  ].join("");
}

function recentResearchOperationalHealth({ windowHours = 24, nowMs = Date.now(), recoveries = [] } = {}) {
  const cutoff = nowMs - windowHours * 3600000;
  const rows = [];
  const logDir = join(logRootPath, "autonomous_loop");
  for (const date of [new Date(nowMs), new Date(nowMs - 86400000)]) {
    const path = join(logDir, `${utcDateStamp(date)}.jsonl`);
    if (!existsSync(path)) continue;
    for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
      try {
        const row = JSON.parse(line);
        const at = Date.parse(row.at || "");
        if (at >= cutoff && at <= nowMs) rows.push(row);
      } catch { /* Partial telemetry must not stop a health audit. */ }
    }
  }
  return { window_hours: windowHours, ...researchOperationalHealth([...rows, ...recoveries], { nowMs }) };
}

function recentAutonomousCycleFailures(runnerPid, { windowMinutes = 360, nowMs = Date.now() } = {}) {
  const pid = Number(runnerPid || 0);
  if (!Number.isFinite(pid) || pid <= 0) return { runner_pid: null, count: 0, messages: [], recent: [] };
  const cutoffMs = nowMs - Math.max(1, Number(windowMinutes) || 360) * 60 * 1000;
  const logDir = join(logRootPath, "autonomous_loop");
  const dates = [new Date(nowMs), new Date(nowMs - 24 * 60 * 60 * 1000)];
  const rows = [];
  for (const date of dates) {
    const path = join(logDir, `${utcDateStamp(date)}.jsonl`);
    if (!existsSync(path)) continue;
    for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
      if (!line.trim()) continue;
      try {
        const row = JSON.parse(line);
        const atMs = Date.parse(row.at || "");
        if (row.event !== "cycle.failed" || Number(row.pid || 0) !== pid || !Number.isFinite(atMs) || atMs < cutoffMs) continue;
        rows.push({
          at: row.at,
          message: sanitizeLogText(row.message || "Autonomous cycle failed.")
        });
      } catch {
        // A malformed telemetry row should not break the health audit.
      }
    }
  }
  rows.sort((a, b) => String(a.at).localeCompare(String(b.at)));
  const messages = Object.entries(rows.reduce((counts, row) => {
    counts[row.message] = (counts[row.message] || 0) + 1;
    return counts;
  }, {}))
    .map(([message, count]) => ({ message, count }))
    .sort((a, b) => b.count - a.count || a.message.localeCompare(b.message));
  return {
    runner_pid: pid,
    window_minutes: windowMinutes,
    count: rows.length,
    messages,
    recent: rows.slice(-10)
  };
}

function recentAutonomousMt5Failures(runnerPid, { windowMinutes = 360, nowMs = Date.now() } = {}) {
  const pid = Number(runnerPid || 0);
  if (!Number.isFinite(pid) || pid <= 0) {
    return { runner_pid: null, count: 0, latest_success_at: null, failure_reasons: [], recent: [] };
  }
  const cutoffMs = nowMs - Math.max(1, Number(windowMinutes) || 360) * 60 * 1000;
  const logDir = join(logRootPath, "autonomous_loop");
  const dates = [new Date(nowMs), new Date(nowMs - 24 * 60 * 60 * 1000)];
  const calls = [];
  for (const date of dates) {
    const path = join(logDir, `${utcDateStamp(date)}.jsonl`);
    if (!existsSync(path)) continue;
    for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
      if (!line.trim()) continue;
      try {
        const row = JSON.parse(line);
        const atMs = Date.parse(row.at || "");
        if (row.event !== "tool.call" || row.tool !== "mt5.run_test" || Number(row.pid || 0) !== pid || !Number.isFinite(atMs) || atMs < cutoffMs) continue;
        calls.push({
          at: row.at,
          at_ms: atMs,
          ok: row.ok === true,
          reason: sanitizeLogText(row.failure_reason || row.message || "MT5 run_test failed.")
        });
      } catch {
        // A malformed telemetry row should not break the health audit.
      }
    }
  }
  calls.sort((a, b) => a.at_ms - b.at_ms);
  const latestSuccess = [...calls].reverse().find((row) => row.ok) || null;
  const failures = calls.filter((row) => !row.ok && (!latestSuccess || row.at_ms > latestSuccess.at_ms));
  const failureReasons = Object.entries(failures.reduce((counts, row) => {
    counts[row.reason] = (counts[row.reason] || 0) + 1;
    return counts;
  }, {}))
    .map(([reason, count]) => ({ reason, count }))
    .sort((a, b) => b.count - a.count || a.reason.localeCompare(b.reason));
  return {
    runner_pid: pid,
    window_minutes: windowMinutes,
    count: failures.length,
    latest_success_at: latestSuccess?.at || null,
    failure_reasons: failureReasons,
    recent: failures.slice(-10).map(({ at, reason }) => ({ at, reason }))
  };
}

async function dbHealthAudit({ deep }) {
  if (!process.env.POSTGRES_DSN) return { configured: false, ok: false, error: "POSTGRES_DSN is not configured." };
  try {
    return await withDb(async (client) => {
      const duplicateNames = await client.query(`
        SELECT lower(btrim(name)) AS normalized_name, count(*)::int AS count, array_agg(strategy_id ORDER BY strategy_id) AS strategy_ids
        FROM strategy
        GROUP BY lower(btrim(name))
        HAVING count(*) > 1
        ORDER BY count(*) DESC, normalized_name
        LIMIT 20
      `);
      const conditionCounts = await client.query(`
        SELECT status, count(*)::int AS count
        FROM strategy_condition
        GROUP BY status
        ORDER BY status
      `);
      const strategyCounts = await client.query(`
        SELECT current_status, count(*)::int AS count
        FROM strategy
        GROUP BY current_status
        ORDER BY current_status
      `);
      const strongRejected = await client.query(`
        SELECT sc.condition_id, sc.strategy_id, sc.variant_id, sc.asset, sc.timeframe,
               sc.broad_profit_factor::float8 AS broad_profit_factor,
               sc.broad_trade_count, sc.broad_robust_factor::float8 AS broad_robust_factor, sc.updated_at
        FROM strategy_condition sc
        WHERE sc.status = 'rejected'
          AND sc.broad_profit_factor >= 1.2
          AND sc.broad_trade_count >= 400
          AND COALESCE(sc.broad_traits_json->'evaluation'->>'passed', 'false') <> 'true'
          AND NOT EXISTS (
            SELECT 1
            FROM run r
            WHERE r.strategy_id = sc.strategy_id
              AND r.variant_id = sc.variant_id
              AND r.run_type IN ('optimization', 'forward_test', 'final_reoptimization')
              AND r.status = 'completed'
          )
        ORDER BY sc.broad_robust_factor DESC NULLS LAST, sc.updated_at DESC
        LIMIT 20
      `);
      const recentRuns = await client.query(`
        SELECT status, count(*)::int AS count, max(created_at) AS latest_created_at
        FROM run
        GROUP BY status
        ORDER BY status
      `);
      const lifecycleMismatches = await client.query(`
        SELECT
          s.strategy_id,
          s.current_status,
          array_agg(sc.status ORDER BY sc.created_at, sc.condition_id) AS condition_statuses
        FROM strategy s
        JOIN (
          SELECT strategy_id, created_at, condition_id,
            CASE WHEN result_selected AND result_status IN ('retired', 'rejected')
              THEN 'rejected' ELSE status END AS status
          FROM strategy_condition
        ) sc ON sc.strategy_id = s.strategy_id
        WHERE NOT s.research_stopped
          AND s.current_status NOT IN ('active', 'standby', 'watchlist', 'retired')
        GROUP BY s.strategy_id, s.current_status
        HAVING
          (
            bool_or(sc.status = 'stored_for_review')
            AND s.current_status <> 'under_review'
          )
          OR (
            NOT bool_or(sc.status = 'stored_for_review')
            AND bool_or(sc.status IN ('broad_candidate', 'broad_approved', 'optimized_passed', 'forward_passed'))
            AND s.current_status <> 'candidate'
          )
          OR (
            bool_and(sc.status = 'rejected')
            AND s.current_status <> 'rejected'
          )
        ORDER BY s.strategy_id
        LIMIT 50
      `);
      const underReviewSources = await client.query(`
        SELECT
          s.strategy_id,
          s.current_variant_id,
          COALESCE(c.final_mq5_sha256,sv.mq5_sha256) AS mq5_sha256,
          COALESCE(c.final_mq5_sha256,sv.source_verified_sha256) AS source_verified_sha256,
          COALESCE((c.result_source_verification_json->>'verified_at')::timestamptz,sv.source_verified_at) AS source_verified_at,
          COALESCE(c.result_source_verification_json,sv.source_verification_json) AS source_verification_json,
          COALESCE(c.result_metadata_json->'validation',sv.validation_json) AS validation_json
        FROM strategy s
        LEFT JOIN strategy_variant sv ON sv.variant_id = s.current_variant_id
        LEFT JOIN strategy_condition c ON c.strategy_id=s.strategy_id AND c.result_selected AND c.result_status='under_review'
        WHERE s.current_status = 'under_review' OR c.condition_id IS NOT NULL
        ORDER BY s.strategy_id
        LIMIT 300
      `);
      const sourceVerificationIssues = {
        rows: underReviewSources.rows
          .filter((row) => !sourceReadinessAssurance({
            mq5Sha256: row.mq5_sha256,
            sourceVerification: row.source_verification_json,
            sourceVerifiedSha256: row.source_verified_sha256,
            sourceVerifiedAt: row.source_verified_at,
            validation: row.validation_json
          }).ready)
          .slice(0, 50)
      };
      const learningOutcomeCoverage = await client.query(`
        WITH terminal_lanes AS (
          SELECT DISTINCT
            we.strategy_id,
            we.variant_id,
            we.payload_json->>'condition_id' AS condition_id
          FROM workflow_event we
          JOIN strategy_variant sv ON sv.variant_id = we.variant_id
          CROSS JOIN LATERAL (
            SELECT COALESCE(
              we.payload_json->'metrics',
              we.payload_json->'broad_metrics',
              we.payload_json->'in_sample_metrics',
              we.payload_json #> '{evaluation,metrics}',
              '{}'::jsonb
            ) AS metrics_json
          ) empirical
          WHERE jsonb_typeof(sv.duplicate_alpha_check_json->'learning_lineage') = 'object'
            AND COALESCE(sv.duplicate_alpha_check_json #>> '{learning_lineage,origin_variant_id}', '') <> ''
            AND we.status = 'completed'
            AND (
              (
                we.state IN ('strategy.record_condition', 'strategy.update_condition')
                AND COALESCE(we.payload_json->>'learning_outcome_required', 'false') = 'true'
                AND we.payload_json->>'outcome' IN ('rejected', 'stored_for_review')
              )
              OR (
                (
                  (we.state = 'strategy.record_condition' AND we.payload_json->>'condition_status' = 'rejected')
                  OR (we.state = 'autonomous_loop.condition_optimization' AND we.payload_json->>'outcome' = 'rejected')
                  OR (we.state = 'autonomous_loop.condition_forward_test' AND we.payload_json->>'outcome' = 'rejected')
                  OR (we.state = 'autonomous_loop.final_reoptimization' AND we.payload_json->>'outcome' IN ('rejected', 'stored_for_review'))
                  OR (we.state = 'autonomous_loop.test_standard_rebaseline' AND we.payload_json->>'outcome' = 'rejected')
                )
                AND jsonb_typeof(empirical.metrics_json) = 'object'
                AND jsonb_typeof(empirical.metrics_json->'profit_factor') = 'number'
                AND (
                  (
                    jsonb_typeof(empirical.metrics_json->'trade_count') = 'number'
                    AND (empirical.metrics_json->>'trade_count')::numeric > 0
                  )
                  OR (
                    jsonb_typeof(empirical.metrics_json->'total_trades') = 'number'
                    AND (empirical.metrics_json->>'total_trades')::numeric > 0
                  )
                  OR (
                    jsonb_typeof(empirical.metrics_json->'deal_count') = 'number'
                    AND (empirical.metrics_json->>'deal_count')::numeric > 0
                  )
                )
              )
            )
        ),
        gaps AS (
          SELECT tl.strategy_id, tl.variant_id, tl.condition_id
          FROM terminal_lanes tl
          WHERE NOT EXISTS (
            SELECT 1
            FROM lesson l
            WHERE l.strategy_id = tl.strategy_id
              AND l.variant_id = tl.variant_id
              AND l.evidence_json->'learning_lineage' IS NOT NULL
              AND l.evidence_json->'learning_outcome' IS NOT NULL
              AND l.evidence_json #>> '{learning_outcome,condition_id}' = tl.condition_id
          )
        )
        SELECT
          (SELECT count(*)::int FROM gaps) AS gap_count,
          CASE WHEN $1::boolean THEN COALESCE((
            SELECT jsonb_agg(sample ORDER BY sample.strategy_id, sample.variant_id, sample.condition_id)
            FROM (
              SELECT strategy_id, variant_id, condition_id
              FROM gaps
              ORDER BY strategy_id, variant_id, condition_id
              LIMIT 50
            ) sample
          ), '[]'::jsonb) ELSE '[]'::jsonb END AS samples
      `, [deep]);
      const lessonProjectionHealth = await client.query(`
        SELECT
          count(*) FILTER (WHERE evidence_json #>> '{projection,status}' IN ('pending', 'failed'))::int AS pending_count,
          count(*) FILTER (WHERE evidence_json #>> '{projection,status}' = 'failed')::int AS failed_count,
          count(*) FILTER (WHERE
            COALESCE(evidence_json #>> '{projection,status}', '') NOT IN ('pending', 'failed')
            AND NOT (
              COALESCE(evidence_json #>> '{projection,status}', '') = 'completed'
              AND COALESCE(vectorize_id, '') <> ''
            )
          )::int AS unmanaged_count,
          min(created_at) FILTER (WHERE
            evidence_json #>> '{projection,status}' IN ('pending', 'failed')
            OR (
              COALESCE(evidence_json #>> '{projection,status}', '') NOT IN ('pending', 'failed')
              AND NOT (
                COALESCE(evidence_json #>> '{projection,status}', '') = 'completed'
                AND COALESCE(vectorize_id, '') <> ''
              )
            )
          ) AS oldest_pending_at,
          CASE WHEN $1::boolean THEN COALESCE((
            SELECT jsonb_agg(sample ORDER BY sample.created_at, sample.lesson_id)
            FROM (
              SELECT lesson_id, strategy_id, variant_id,
                     COALESCE(evidence_json #>> '{projection,status}', 'unmanaged') AS status,
                     evidence_json #>> '{projection,last_error}' AS last_error,
                     created_at
              FROM lesson
              WHERE evidence_json #>> '{projection,status}' IN ('pending', 'failed')
                 OR (
                   COALESCE(evidence_json #>> '{projection,status}', '') NOT IN ('pending', 'failed')
                   AND NOT (
                     COALESCE(evidence_json #>> '{projection,status}', '') = 'completed'
                     AND COALESCE(vectorize_id, '') <> ''
                   )
                 )
              ORDER BY created_at, lesson_id
              LIMIT 50
            ) sample
          ), '[]'::jsonb) ELSE '[]'::jsonb END AS samples
        FROM lesson
      `, [deep]);
      const learningCoverageRow = learningOutcomeCoverage.rows[0] || { gap_count: 0, samples: [] };
      const lessonProjectionRow = lessonProjectionHealth.rows[0] || { pending_count: 0, failed_count: 0, unmanaged_count: 0, samples: [] };
      const storageRecoveries = await client.query(researchStorageRecoverySql, [new Date(Date.now() - 86400000).toISOString(), nowIso()]);
      const indexes = deep ? await client.query(`
        SELECT indexname, indexdef
        FROM pg_indexes
        WHERE tablename = 'strategy'
          AND indexname = 'uq_strategy_name_normalized'
      `) : { rows: [] };
      return {
        configured: true,
        ok: true,
        duplicate_strategy_names: duplicateNames.rows,
        condition_counts: conditionCounts.rows,
        strategy_counts: strategyCounts.rows,
        rejected_conditions_with_strong_broad_metrics: strongRejected.rows,
        lifecycle_mismatches: lifecycleMismatches.rows,
        source_verification_issues: sourceVerificationIssues.rows,
        research_storage_recoveries: storageRecoveries.rows.map(row => ({ ...row, at: new Date(row.at).toISOString() })),
        learning_outcome_coverage_gap_count: Number(learningCoverageRow.gap_count || 0),
        learning_outcome_coverage_gaps: Array.isArray(learningCoverageRow.samples) ? learningCoverageRow.samples : [],
        lesson_projection_pending_count: Number(lessonProjectionRow.pending_count || 0),
        lesson_projection_failed_count: Number(lessonProjectionRow.failed_count || 0),
        lesson_projection_unmanaged_count: Number(lessonProjectionRow.unmanaged_count || 0),
        lesson_projection_backlog_count:
          Number(lessonProjectionRow.pending_count || 0) + Number(lessonProjectionRow.unmanaged_count || 0),
        lesson_projection_oldest_pending_at: lessonProjectionRow.oldest_pending_at || null,
        lesson_projection_pending: Array.isArray(lessonProjectionRow.samples) ? lessonProjectionRow.samples : [],
        run_counts: recentRuns.rows,
        unique_strategy_name_index_present: deep ? indexes.rowCount > 0 : null
      };
    });
  } catch (error) {
    return { configured: true, ok: false, error: sanitizeLogText(error instanceof Error ? error.message : String(error)) };
  }
}

async function dbPortfolioReadiness({ maxAgeHours }) {
  if (!process.env.POSTGRES_DSN) return { configured: false, ok: false, error: "POSTGRES_DSN is not configured.", strategies: [] };
  try {
    return await withDb(async (client) => {
      const rows = await client.query(
        `
          WITH portfolio_strategy AS (
            SELECT s.strategy_id,s.result_condition_id
            FROM strategy_asset_result s
            WHERE s.current_status <> ALL($1::text[]) AND s.current_status<>'retired'
          )
          SELECT
            s.strategy_id,
            s.name AS strategy_name,
            s.current_status,
            s.current_variant_id,
            CASE WHEN lower(s.strategy_family)='portfolio_ea' THEN NULL ELSE sc.condition_id END AS condition_id,
            sc.status AS condition_status,
            sc.asset,
            sc.timeframe,
            sc.final_mq5_cos_uri,
            sc.final_mq5_sha256,
            CASE WHEN lower(s.strategy_family)='portfolio_ea' THEN sv.source_verification_json ELSE COALESCE(sc.result_source_verification_json,sv.source_verification_json) END AS source_verification_json,
            COALESCE(sc.final_mq5_sha256,sv.source_verified_sha256) AS source_verified_sha256,
            COALESCE((sc.result_metadata_json->>'source_verified_at')::timestamptz,(sc.result_source_verification_json->>'verified_at')::timestamptz,sv.source_verified_at) AS source_verified_at,
            COALESCE(sc.result_metadata_json->'validation',sv.validation_json) AS validation_json,
            COALESCE(sc.final_mq5_sha256,sv.mq5_sha256) AS variant_mq5_sha256,
            series.series_id,
            series.month_count,
            series.to_date::text AS series_to_date,
            series.updated_at AS series_updated_at,
            COALESCE(corr.correlation_count, 0)::int AS correlation_count,
            latest_run.run_id AS latest_run_id,
            latest_run.status AS latest_run_status,
            latest_run.run_type AS latest_run_type,
            latest_run.created_at AS latest_run_created_at
          FROM portfolio_strategy ps
          JOIN strategy_asset_result s ON s.strategy_id = ps.strategy_id AND s.result_condition_id IS NOT DISTINCT FROM ps.result_condition_id
          LEFT JOIN strategy_variant sv ON sv.variant_id = s.current_variant_id
          LEFT JOIN LATERAL (
            SELECT *
            FROM strategy_condition sc
            WHERE sc.strategy_id = s.strategy_id AND (s.result_condition_id IS NULL OR sc.condition_id=s.result_condition_id)
            ORDER BY
              CASE WHEN sc.status = 'stored_for_review' THEN 0 ELSE 1 END,
              sc.updated_at DESC NULLS LAST
            LIMIT 1
          ) sc ON true
          LEFT JOIN strategy_monthly_return_series series ON series.strategy_id = s.strategy_id AND series.condition_id IS NOT DISTINCT FROM (CASE WHEN lower(s.strategy_family)='portfolio_ea' THEN NULL ELSE sc.condition_id END)
          LEFT JOIN LATERAL (
            SELECT count(*) AS correlation_count
            FROM strategy_monthly_return_correlation c
            WHERE c.series_a_id = series.series_id OR c.series_b_id = series.series_id
          ) corr ON true
          LEFT JOIN LATERAL (
            SELECT r.*
            FROM run r
            WHERE r.strategy_id = s.strategy_id AND (sc.condition_id IS NULL OR lower(s.strategy_family)='portfolio_ea' OR (r.symbol=sc.asset AND r.timeframe=sc.timeframe))
            ORDER BY r.created_at DESC
            LIMIT 1
          ) latest_run ON true
          ORDER BY s.updated_at DESC NULLS LAST, s.strategy_id
          LIMIT 300
        `,
        [portfolioCorrelationExcludedStatuses]
      );
      const strategies = rows.rows.map((row) => {
        const issues = [];
        const sourceAssurance = sourceReadinessAssurance({
          mq5Sha256: row.variant_mq5_sha256,
          sourceVerification: row.source_verification_json,
          sourceVerifiedSha256: row.source_verified_sha256,
          sourceVerifiedAt: row.source_verified_at,
          validation: row.validation_json
        });
        const evidenceFreshness = portfolioEvidenceFreshness({
          to_date: row.series_to_date,
          updated_at: row.series_updated_at
        }, { maxAgeHours });
        if (!row.series_id) issues.push("missing_monthly_return_series");
        if (Number(row.month_count || 0) < 2) issues.push("insufficient_monthly_return_months");
        if (row.series_id && evidenceFreshness.due) issues.push("stale_monthly_return_series");
        if (!row.final_mq5_cos_uri && row.condition_status === "stored_for_review") issues.push("stored_condition_missing_final_mq5_uri");
        if (row.condition_status === "stored_for_review" && !sourceAssurance.ready) {
          issues.push("source_semantic_verification_missing_or_stale");
        }
        if (row.latest_run_status === "failed") issues.push("latest_run_failed");
        return {
          strategy_id: row.strategy_id,
          strategy_name: row.strategy_name,
          current_status: row.current_status,
          current_variant_id: row.current_variant_id,
          condition_id: row.condition_id,
          condition_status: row.condition_status,
          final_mq5_sha256:row.final_mq5_sha256,
          final_mq5_cos_uri:row.final_mq5_cos_uri,
          asset: row.asset,
          timeframe: row.timeframe,
          source_assurance: sourceAssurance,
          monthly_return_series: {
            available: Boolean(row.series_id),
            series_id: row.series_id,
            month_count: Number(row.month_count || 0),
            to_date: row.series_to_date,
            updated_at: row.series_updated_at,
            freshness: evidenceFreshness
          },
          correlation_count: Number(row.correlation_count || 0),
          latest_run: {
            run_id: row.latest_run_id,
            status: row.latest_run_status,
            run_type: row.latest_run_type,
            created_at: row.latest_run_created_at
          },
          issues
        };
      });
      const readyStrategies = strategies.filter((strategy) => strategy.issues.length === 0);
      return {
        configured: true,
        ok: true,
        max_age_hours: maxAgeHours,
        strategy_count: strategies.length,
        ready_count: readyStrategies.length,
        issue_count: strategies.reduce((sum, strategy) => sum + strategy.issues.length, 0),
        strategies
      };
    });
  } catch (error) {
    return { configured: true, ok: false, error: sanitizeLogText(error instanceof Error ? error.message : String(error)), strategies: [] };
  }
}

function agentControlPath() {
  return join(localWorkRoot, "control", "agent_state.json");
}

function defaultAgentControlState() {
  return {
    mode: "running",
    power_state: "on",
    reason: "Default state. Autonomous agent is on.",
    current_focus: "",
    updated_at: nowIso(),
    updated_by: "system",
    boot_id: `agent_boot_${new Date().toISOString().slice(0, 10).replaceAll("-", "")}`
  };
}

function readAgentControlState() {
  const path = agentControlPath();
  if (!existsSync(path)) return defaultAgentControlState();
  try {
    return normalizeAgentControlState({ ...defaultAgentControlState(), ...readJson(path) });
  } catch {
    return { ...defaultAgentControlState(), reason: "Control state file was unreadable; defaulted to running." };
  }
}

function normalizeAgentControlState(raw) {
  const state = { ...raw };
  if (state.mode === "stopped") state.mode = "off";
  if (!["running", "paused", "off"].includes(state.mode)) state.mode = defaultAgentControlState().mode;
  state.power_state = state.mode === "off" ? "off" : "on";
  state.reason = String(state.reason || "");
  state.current_focus = String(state.current_focus || "");
  state.boot_id = String(state.boot_id || defaultAgentControlState().boot_id);
  state.updated_at = state.updated_at || nowIso();
  state.updated_by = String(state.updated_by || "system");
  delete state.last_action;
  delete state.restarted_at;
  delete state.stop_after_current_item;
  delete state.run_after;
  return state;
}

function writeAgentControlState(nextState, event = {}) {
  const path = agentControlPath();
  const historyPath = join(localWorkRoot, "control", "control_history.jsonl");
  const state = {
    ...defaultAgentControlState(),
    ...normalizeAgentControlState(nextState),
    updated_at: nowIso()
  };
  writeJson(path, state);
  appendJsonLine(historyPath, {
    event_id: idFromParts("control", [state.mode, state.updated_at, event.reason || state.reason || ""]),
    ...event,
    mode: state.mode,
    state,
    created_at: state.updated_at
  });
  return { state, state_path: path, history_path: historyPath };
}

function applyControlAction(current, action, { reason = "", current_focus = "" } = {}) {
  const state = normalizeAgentControlState({ ...current });
  assertAgentControlTransition(state, action);
  if (action === "turn_on") {
    state.mode = "running";
    state.power_state = "on";
    state.reason = reason || "Operator turned the agent on for a fresh work session.";
    state.current_focus = current_focus || "fresh_agent_session";
    state.boot_id = `agent_boot_${new Date().toISOString().replace(/[-:.TZ]/g, "").slice(0, 14)}`;
    state.fresh_start_requested_at = nowIso();
    state.shutdown_requested_at = null;
    state.paused_at = null;
  } else if (action === "continue") {
    state.mode = "running";
    state.power_state = "on";
    state.reason = reason || "Operator continued the paused agent session.";
    state.continued_at = nowIso();
    state.shutdown_requested_at = null;
    state.paused_at = null;
  } else if (action === "pause") {
    state.mode = "paused";
    state.power_state = "on";
    state.reason = reason || "Operator requested a pause after the current task.";
    state.paused_at = nowIso();
  } else if (action === "turn_off") {
    state.mode = "off";
    state.power_state = "off";
    state.reason = reason || "Operator turned the agent off.";
    state.current_focus = "";
    state.shutdown_requested_at = nowIso();
  }
  if (current_focus) state.current_focus = current_focus;
  state.updated_by = "operator";
  return state;
}

function assertAgentControlTransition(current, action) {
  const allowed = {
    running: ["pause", "turn_off"],
    paused: ["continue", "turn_off"],
    off: ["turn_on"]
  };
  if (!allowed[current.mode]?.includes(action)) {
    throw new Error(`Invalid agent control transition: cannot ${action} while mode is ${current.mode}.`);
  }
}

function inboxCounts() {
  const roots = {
    strategy_ideas: join(localWorkRoot, "operator_inbox", "strategy_ideas"),
    corrections: join(localWorkRoot, "operator_inbox", "corrections")
  };
  return Object.fromEntries(
    Object.entries(roots).map(([name, path]) => [
      name,
      existsSync(path)
        ? readdirSync(path, { withFileTypes: true }).filter((entry) => entry.isFile() && entry.name.endsWith(".json")).length
        : 0
    ])
  );
}

function writeOperatorInboxItem(kind, payload, markdownText) {
  const id = safeId(`${kind}_${Date.now()}_${sha256Text(JSON.stringify(payload)).slice(0, 10)}`);
  const dir = join(localWorkRoot, "operator_inbox", kind);
  const jsonPath = join(dir, `${id}.json`);
  const markdownPath = join(dir, `${id}.md`);
  const createdAt = nowIso();
  const record = {
    id,
    kind,
    status: "queued",
    agent_status: "queued",
    agent_action_required: true,
    ...payload,
    created_at: createdAt,
    updated_at: createdAt
  };
  writeJson(jsonPath, record);
  writeText(markdownPath, markdownText.endsWith("\n") ? markdownText : `${markdownText}\n`);
  const action = enqueueAgentAction(kind, record, jsonPath, markdownPath);
  record.agent_action_id = action.id;
  record.agent_action_path = artifactPath(action.path);
  writeJson(jsonPath, record);
  appendJsonLine(join(localWorkRoot, "operator_inbox", "inbox_history.jsonl"), {
    event_id: `inbox_${record.id}`,
    kind,
    id: record.id,
    agent_action_id: action.id,
    created_at: record.created_at,
    source: "tiro_tools_mcp"
  });
  return {
    record,
    json_path: jsonPath,
    markdown_path: markdownPath,
    agent_action: action.record,
    agent_action_path: action.path
  };
}

function artifactPath(path) {
  const resolved = resolve(path);
  const relativeToWorkspace = relative(workspaceRoot, resolved);
  if (relativeToWorkspace && !relativeToWorkspace.startsWith("..") && !relativeToWorkspace.includes(":")) {
    return relativeToWorkspace;
  }
  return resolved;
}

function enqueueAgentAction(kind, item, jsonPath, markdownPath) {
  const intent = kind === "strategy_ideas" ? "strategy_idea_research" : "operator_correction_reflection";
  const id = safeId(`agent_action_${Date.now()}_${item.id}`);
  const record = {
    id,
    intent,
    kind,
    status: "queued",
    priority: item.priority || "normal",
    title: item.title || item.summary || "Untitled",
    inbox_id: item.id,
    inbox_json_path: artifactPath(jsonPath),
    inbox_markdown_path: artifactPath(markdownPath),
    source: "tiro_tools_mcp",
    requested_at: item.created_at || nowIso(),
    created_at: nowIso(),
    updated_at: nowIso(),
    payload: item
  };
  const dir = join(localWorkRoot, "agent_queue");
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

const allowedRulebookFiles = new Set([
  "config/strategy_idea_rules.md",
  "config/strategy_authoring_rules.md",
  "config/mql5_strategy_style.md",
  "config/parameter_tuning_rules.md",
  "config/optimization_rules.md",
  "config/evaluation_pipeline_rules.md",
  "config/weekly_refresh_rules.md",
  "config/status_workflow.md"
]);

function appendRulebookCorrection(relativeFile, { title, correction_text, mistake_context, tags }) {
  const normalized = String(relativeFile || "").replaceAll("\\", "/");
  if (!allowedRulebookFiles.has(normalized)) {
    throw new Error(`Unsupported rulebook target: ${relativeFile}`);
  }
  const path = resolve(workspaceRoot, normalized);
  const root = resolve(workspaceRoot, "config");
  const relativeToRoot = relative(root, path);
  if (!relativeToRoot || relativeToRoot.startsWith("..") || relativeToRoot.includes(":")) {
    throw new Error(`Rulebook target is outside config/: ${relativeFile}`);
  }
  const block = [
    "",
    "",
    `## Operator Correction - ${new Date().toISOString().slice(0, 10)}`,
    "",
    `Title: ${title || "Untitled correction"}`,
    "",
    mistake_context ? `Context: ${mistake_context}` : "Context: Not supplied.",
    "",
    `Correction: ${correction_text}`,
    "",
    tags?.length ? `Tags: ${tags.join(", ")}` : "Tags: operator_correction",
    ""
  ].join("\n");
  writeFileSync(path, block, { flag: "a" });
  return path;
}

function bytesToGb(bytes) {
  return Number((Number(bytes || 0) / 1024 / 1024 / 1024).toFixed(3));
}

function relativePathInside(rootPath, childPath, { allowSelf = false } = {}) {
  const relativePath = relative(resolve(rootPath), resolve(childPath));
  if (!allowSelf && !relativePath) return null;
  if (relativePath.startsWith("..") || relativePath.includes(":")) return null;
  return relativePath;
}

function isPathInsideOrSelf(rootPath, childPath) {
  return relativePathInside(rootPath, childPath, { allowSelf: true }) !== null;
}

function systemMemoryStatus() {
  const result = spawnSync("powershell.exe", [
    "-NoProfile",
    "-Command",
    "Get-CimInstance Win32_OperatingSystem | Select-Object TotalVisibleMemorySize,FreePhysicalMemory | ConvertTo-Json -Compress"
  ], { encoding: "utf8", windowsHide: true, timeout: 10000 });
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
      // Fall through to Node's OS values.
    }
  }

  const total = totalmem();
  const free = freemem();
  return {
    total_gb: bytesToGb(total),
    free_gb: bytesToGb(free),
    used_gb: bytesToGb(total - free),
    used_pct: total ? Number((100 * (total - free) / total).toFixed(2)) : null,
    free_pct: total ? Number((100 * free / total).toFixed(2)) : null,
    cpu_count: cpus().length,
    source: "node_os_fallback"
  };
}

function directorySize(rootPath, maxFiles = 25000) {
  const result = {
    path: rootPath,
    exists: existsSync(rootPath),
    bytes: 0,
    gb: 0,
    files: 0,
    directories: 0,
    truncated: false,
    errors: []
  };
  if (!result.exists) return result;

  const root = resolve(rootPath);
  const walk = (current) => {
    if (result.files >= maxFiles) {
      result.truncated = true;
      return;
    }
    for (const entry of readdirSync(current, { withFileTypes: true })) {
      const path = join(current, entry.name);
      const resolved = resolve(path);
      const relativeToRoot = relative(root, resolved);
      if (!relativeToRoot || relativeToRoot.startsWith("..") || relativeToRoot.includes(":")) continue;
      try {
        if (entry.isDirectory()) {
          result.directories += 1;
          walk(path);
        } else if (entry.isFile()) {
          const stats = statSync(path);
          result.files += 1;
          result.bytes += stats.size;
        }
      } catch (error) {
        result.errors.push({
          path: relativeToRoot,
          message: sanitizeLogText(error instanceof Error ? error.message : String(error))
        });
      }
      if (result.truncated) break;
    }
  };
  try {
    walk(root);
  } catch (error) {
    result.errors.push({ path: ".", message: sanitizeLogText(error instanceof Error ? error.message : String(error)) });
  }
  result.gb = bytesToGb(result.bytes);
  return result;
}

function localWorkStorageOverview() {
  const topDirs = existsSync(localWorkRoot)
    ? readdirSync(localWorkRoot, { withFileTypes: true }).filter((entry) => entry.isDirectory()).map((entry) => entry.name)
    : [];
  const directories = topDirs.map((name) => directorySize(join(localWorkRoot, name), 12000));
  directories.sort((a, b) => b.bytes - a.bytes);
  return {
    root: directorySize(localWorkRoot, 60000),
    top_directories: directories.slice(0, 20)
  };
}

function diskStatusForPath(path) {
  const match = resolve(path).match(/^([A-Za-z]):\\/);
  if (!match) return { available: false, reason: "disk_status_only_supports_windows_drive_paths" };
  const drive = match[1];
  const result = spawnSync(
    "powershell.exe",
    ["-NoProfile", "-Command", `Get-PSDrive -Name ${drive} | Select-Object Name,Used,Free | ConvertTo-Json -Compress`],
    { encoding: "utf8", windowsHide: true, timeout: 10000 }
  );
  if (result.status !== 0 || !result.stdout.trim()) {
    return {
      available: false,
      drive,
      exit_status: result.status,
      error: sanitizeLogText(result.stderr || result.error?.message || "")
    };
  }
  try {
    const row = JSON.parse(result.stdout);
    const used = Number(row.Used || 0);
    const free = Number(row.Free || 0);
    const total = used + free;
    return {
      available: true,
      drive,
      used_gb: bytesToGb(used),
      free_gb: bytesToGb(free),
      total_gb: bytesToGb(total),
      free_pct: total ? Number((100 * free / total).toFixed(2)) : null,
      used_pct: total ? Number((100 * used / total).toFixed(2)) : null
    };
  } catch (error) {
    return { available: false, drive, error: sanitizeLogText(error instanceof Error ? error.message : String(error)) };
  }
}

function processSnapshot() {
  const result = spawnSync(
    "powershell.exe",
    [
      "-NoProfile",
      "-Command",
      "Get-Process | Where-Object { $_.ProcessName -match '^(terminal64|metaeditor64|metatester64|node|python|openclaw)$' } | Select-Object Id,ProcessName,CPU,WorkingSet64,StartTime | ConvertTo-Json -Compress"
    ],
    { encoding: "utf8", windowsHide: true, timeout: 10000 }
  );
  if (result.status !== 0) {
    return {
      available: false,
      exit_status: result.status,
      error: sanitizeLogText(result.stderr || result.error?.message || "")
    };
  }
  const text = result.stdout.trim();
  if (!text) return { available: true, processes: [], count: 0 };
  try {
    const rows = JSON.parse(text);
    const processes = (Array.isArray(rows) ? rows : [rows]).map((row) => ({
      id: row.Id,
      name: row.ProcessName,
      cpu_seconds: row.CPU ?? null,
      working_set_mb: Number((Number(row.WorkingSet64 || 0) / 1024 / 1024).toFixed(1)),
      start_time: row.StartTime || null
    }));
    return { available: true, count: processes.length, processes };
  } catch (error) {
    return { available: false, error: sanitizeLogText(error instanceof Error ? error.message : String(error)) };
  }
}

function openclawRuntimeProcessSnapshot() {
  const command = [
    "$now = Get-Date;",
    "Get-CimInstance Win32_Process -Filter \"Name='node.exe'\" |",
    "Where-Object { $_.CommandLine -and ($_.CommandLine -match 'openclaw.*gateway' -or $_.CommandLine -match 'tiro-tools[\\\\/]server\\.mjs' -or $_.CommandLine -match 'autonomous_loop[\\\\/]runner\\.mjs') } |",
    "Select-Object @{n='id';e={$_.ProcessId}},@{n='parent_id';e={$_.ParentProcessId}},@{n='name';e={$_.Name}},@{n='command_line';e={$_.CommandLine}},@{n='created_at';e={$_.CreationDate.ToUniversalTime().ToString('o')}},@{n='age_seconds';e={[int]($now.ToUniversalTime() - $_.CreationDate.ToUniversalTime()).TotalSeconds}},@{n='working_set_mb';e={[math]::Round([double]$_.WorkingSetSize / 1MB, 1)}} |",
    "ConvertTo-Json -Compress -Depth 4"
  ].join(" ");
  const result = spawnSync("powershell.exe", ["-NoProfile", "-Command", command], {
    encoding: "utf8",
    windowsHide: true,
    timeout: 10000
  });
  if (result.status !== 0) {
    return {
      available: false,
      exit_status: result.status,
      error: sanitizeLogText(result.stderr || result.error?.message || "")
    };
  }
  const text = result.stdout.trim();
  if (!text) return { available: true, processes: [], count: 0 };
  try {
    const rows = JSON.parse(text);
    const processes = (Array.isArray(rows) ? rows : [rows]).map((row) => ({
      id: Number(row.id),
      parent_id: Number(row.parent_id),
      name: row.name || "node.exe",
      command_line: sanitizeLogText(row.command_line || ""),
      created_at: row.created_at || null,
      age_seconds: Number(row.age_seconds || 0),
      working_set_mb: Number(row.working_set_mb || 0)
    }));
    return { available: true, count: processes.length, processes };
  } catch (error) {
    return { available: false, error: sanitizeLogText(error instanceof Error ? error.message : String(error)) };
  }
}

function openclawRuntimeProcessReport({ min_age_seconds = 300 } = {}) {
  const snapshot = openclawRuntimeProcessSnapshot();
  if (!snapshot.available) return snapshot;
  const gatewayProcesses = snapshot.processes.filter((item) => /openclaw.*gateway/i.test(item.command_line));
  const gatewayPids = new Set(gatewayProcesses.map((item) => Number(item.id)));
  const tiroToolProcesses = snapshot.processes.filter((item) => /tiro-tools[\\/]server\.mjs/i.test(item.command_line));
  const autonomousLoopProcesses = snapshot.processes.filter((item) => /autonomous_loop[\\/]runner\.mjs/i.test(item.command_line));
  const cleanupCandidates = tiroToolProcesses.filter((item) => (
    item.id !== process.pid
    && gatewayPids.has(Number(item.parent_id))
    && Number(item.age_seconds || 0) >= min_age_seconds
  ));
  return {
    ...snapshot,
    self_pid: process.pid,
    gateway_process_count: gatewayProcesses.length,
    gateway_pids: [...gatewayPids],
    tiro_tool_process_count: tiroToolProcesses.length,
    autonomous_loop_process_count: autonomousLoopProcesses.length,
    autonomous_loop_processes: autonomousLoopProcesses,
    cleanup_min_age_seconds: min_age_seconds,
    cleanup_candidate_count: cleanupCandidates.length,
    cleanup_candidates: cleanupCandidates
  };
}

function resourceRecommendations({ memory, disk, storage, processes }) {
  const recommendations = [];
  if (memory.used_pct !== null && memory.used_pct >= 85) {
    recommendations.push("RAM usage is high; pause new MT5 runs and inspect node/terminal processes.");
  }
  if (disk.available && disk.free_pct !== null && disk.free_pct <= 5) {
    recommendations.push("Disk free space is low; run system.cleanup_local_work and mt5.cleanup_terminal_profile in dry-run mode, then prune old temporary run artifacts.");
  }
  const tempBuilds = storage.top_directories.find((item) => basename(item.path) === "temp_builds");
  if (tempBuilds?.gb >= 5) {
    recommendations.push("temp_builds is large; dry-run cleanup of old temporary builds is recommended.");
  }
  const mt5Processes = processes.available
    ? processes.processes.filter((process) => /^(terminal64|metaeditor64|metatester64)(\.exe)?$/i.test(process.name))
    : [];
  if (mt5Processes.length > 2) {
    recommendations.push("Multiple MT5/MetaEditor processes are running; inspect whether any are stale before launching new jobs.");
  }
  if (processes.openclaw_runtime?.available && processes.openclaw_runtime.cleanup_candidate_count > 0) {
    recommendations.push("Multiple Tiro MCP child processes are running; use system.cleanup_runtime_processes in dry-run mode when no agent turns are active.");
  }
  return recommendations;
}

const cleanupTargets = new Set(["temp_builds", "runs", "parsed_reports", "optimization_reports", "trait_sheets", "operator_summaries"]);

function cleanupLocalWorkCandidates({ targets, older_than_days }) {
  const cutoffMs = Date.now() - older_than_days * 24 * 60 * 60 * 1000;
  const candidates = [];
  for (const target of targets) {
    if (!cleanupTargets.has(target)) continue;
    const targetRoot = resolve(localWorkRoot, target);
    if (!existsSync(targetRoot)) continue;
    for (const entry of readdirSync(targetRoot, { withFileTypes: true })) {
      if (entry.name === ".gitkeep") continue;
      const path = join(targetRoot, entry.name);
      const resolved = resolve(path);
      const relativeToLocalWork = relative(resolve(localWorkRoot), resolved);
      if (!relativeToLocalWork || relativeToLocalWork.startsWith("..") || relativeToLocalWork.includes(":")) continue;
      const stats = statSync(path);
      if (stats.mtimeMs >= cutoffMs) continue;
      candidates.push({
        target,
        path,
        relative_path: relativeToLocalWork,
        type: entry.isDirectory() ? "directory" : "file",
        last_write_at: stats.mtime.toISOString(),
        bytes: entry.isDirectory() ? directorySize(path, 12000).bytes : stats.size
      });
    }
  }
  candidates.sort((a, b) => b.bytes - a.bytes);
  return candidates;
}

const mt5CleanupTargetNames = [
  "tiro_reports",
  "tester_logs",
  "tester_cache",
  "tester_agent_files",
  "mt5_temp_experts",
  "root_probe_artifacts"
];
const mt5CleanupTargets = new Set(mt5CleanupTargetNames);
const defaultMt5CleanupTargets = [
  "tiro_reports",
  "tester_logs",
  "tester_cache",
  "tester_agent_files",
  "mt5_temp_experts",
  "root_probe_artifacts"
];

function mt5ProfileDataPath(profile) {
  const dataPath = profile?.data_path || (profile?.terminal_path ? dirname(profile.terminal_path) : null);
  return dataPath ? resolve(dataPath) : null;
}

function cleanupCutoffHours(hours) {
  const requestedHours = Number(hours);
  const retention = Number.isFinite(requestedHours) && requestedHours > 0 ? requestedHours : 1;
  return Date.now() - retention * 60 * 60 * 1000;
}

function retentionHours({ older_than_hours, older_than_days, fallback_hours }) {
  if (Number.isFinite(older_than_hours) && older_than_hours > 0) return older_than_hours;
  if (Number.isFinite(older_than_days) && older_than_days > 0) return older_than_days * 24;
  return fallback_hours;
}

function activeMt5Processes(snapshot = processSnapshot()) {
  if (!snapshot?.available) {
    return { available: false, processes: [], snapshot };
  }
  const processes = (snapshot.processes || []).filter((item) => (
    /^(terminal64|metaeditor64|metatester64)(\.exe)?$/i.test(String(item.name || ""))
  ));
  return { available: true, processes, snapshot };
}

function cleanupCandidateSummary(candidates) {
  const byTarget = {};
  for (const candidate of candidates) {
    if (!byTarget[candidate.target]) {
      byTarget[candidate.target] = { count: 0, bytes: 0, gb: 0 };
    }
    byTarget[candidate.target].count += 1;
    byTarget[candidate.target].bytes += Number(candidate.bytes || 0);
  }
  for (const value of Object.values(byTarget)) {
    value.gb = bytesToGb(value.bytes);
  }
  return byTarget;
}

function vscodeServerRootPath() {
  return resolve(process.env.TIRO_VSCODE_SERVER_ROOT || join(homedir(), ".vscode-server"));
}

function activeVscodeCommandLines() {
  if (process.platform !== "win32") return [];
  const result = spawnSync(
    "powershell.exe",
    [
      "-NoProfile",
      "-Command",
      "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '\\\\.vscode-server[\\\\/]' } | Select-Object -ExpandProperty CommandLine | ConvertTo-Json -Compress"
    ],
    { encoding: "utf8", windowsHide: true, timeout: 10000 }
  );
  if (result.status !== 0 || !result.stdout.trim()) return [];
  try {
    const rows = JSON.parse(result.stdout.trim());
    return (Array.isArray(rows) ? rows : [rows]).map((value) => String(value).toLowerCase());
  } catch {
    return [];
  }
}

function vscodeExtensionFamily(name) {
  const match = String(name).match(/^(.+)-\d[\w.-]*$/);
  return match?.[1] || String(name);
}

function vscodeCleanupCandidates({ keep_versions, min_age_hours }) {
  const root = vscodeServerRootPath();
  const cutoffMs = cleanupCutoffHours(min_age_hours);
  const activeCommands = activeVscodeCommandLines();
  const candidates = [];
  const kept = [];
  const errors = [];

  if (!existsSync(root)) {
    return { root, candidates, kept, errors, missing: true };
  }

  const isActive = (path) => {
    const normalized = resolve(path).toLowerCase();
    return activeCommands.some((command) => command.includes(normalized));
  };
  const inspectGroup = ({ target, entries, family = () => target }) => {
    const groups = new Map();
    for (const entry of entries) {
      const key = family(entry.name);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(entry);
    }
    for (const groupEntries of groups.values()) {
      groupEntries.sort((a, b) => b.stats.mtimeMs - a.stats.mtimeMs);
      groupEntries.forEach((entry, index) => {
        const protectedByCount = index < keep_versions;
        const protectedByActivity = isActive(entry.path);
        const protectedByAge = entry.stats.mtimeMs >= cutoffMs;
        const record = {
          target,
          path: entry.path,
          relative_path: relative(root, entry.path),
          type: entry.type,
          last_write_at: entry.stats.mtime.toISOString(),
          bytes: entry.type === "directory" ? directorySize(entry.path, 60000).bytes : entry.stats.size
        };
        if (protectedByCount || protectedByActivity || protectedByAge) {
          kept.push({
            ...record,
            reason: protectedByActivity ? "active" : protectedByCount ? "retained_version" : "minimum_age"
          });
        } else {
          candidates.push(record);
        }
      });
    }
  };
  const readEntries = (directory, filter) => {
    if (!existsSync(directory)) return [];
    const entries = [];
    for (const dirent of readdirSync(directory, { withFileTypes: true })) {
      if (dirent.isSymbolicLink?.() || !filter(dirent)) continue;
      const path = join(directory, dirent.name);
      try {
        entries.push({
          name: dirent.name,
          path,
          type: dirent.isDirectory() ? "directory" : "file",
          stats: statSync(path)
        });
      } catch (error) {
        errors.push({ path, message: sanitizeLogText(error instanceof Error ? error.message : String(error)) });
      }
    }
    return entries;
  };

  inspectGroup({
    target: "server_versions",
    entries: readEntries(join(root, "cli", "servers"), (entry) => entry.isDirectory())
  });
  inspectGroup({
    target: "extension_versions",
    entries: readEntries(join(root, "extensions"), (entry) => entry.isDirectory()),
    family: vscodeExtensionFamily
  });
  inspectGroup({
    target: "cached_extension_packages",
    entries: readEntries(join(root, "data", "CachedExtensionVSIXs"), (entry) => entry.isFile()),
    family: vscodeExtensionFamily
  });
  inspectGroup({
    target: "server_launchers",
    entries: readEntries(root, (entry) => entry.isFile() && /^code-[a-f0-9]+\.exe$/i.test(entry.name))
  });
  candidates.sort((a, b) => a.last_write_at.localeCompare(b.last_write_at));
  return { root, candidates, kept, errors, missing: false };
}

function mt5CleanupCandidates({
  profile,
  targets,
  older_than_hours,
  older_than_days,
  cache_older_than_hours,
  cache_older_than_days
}) {
  const dataRoot = mt5ProfileDataPath(profile);
  const candidates = [];
  const errors = [];
  const skippedTargets = [];
  const selectedTargets = [...new Set((targets || defaultMt5CleanupTargets).filter((target) => mt5CleanupTargets.has(target)))];
  const standardRetentionHours = retentionHours({ older_than_hours, older_than_days, fallback_hours: 12 });
  const cacheRetentionHours = retentionHours({
    older_than_hours: cache_older_than_hours,
    older_than_days: cache_older_than_days,
    fallback_hours: standardRetentionHours
  });
  const cutoffMs = cleanupCutoffHours(standardRetentionHours);
  const cacheCutoffMs = cleanupCutoffHours(cacheRetentionHours);
  let truncated = false;
  const maxScanCount = 50000;

  if (!dataRoot) {
    return {
      data_path: null,
      candidates,
      errors: [{ path: ".", message: "Terminal profile has no data_path or terminal_path." }],
      skipped_targets: selectedTargets,
      truncated
    };
  }

  const canScanRoot = (root, target) => {
    const resolvedRoot = resolve(root);
    if (!existsSync(resolvedRoot)) {
      skippedTargets.push({ target, root: resolvedRoot, reason: "missing" });
      return false;
    }
    if (!isPathInsideOrSelf(dataRoot, resolvedRoot)) {
      errors.push({ target, path: resolvedRoot, message: "Skipped target outside terminal profile data path." });
      return false;
    }
    return true;
  };

  const addCandidate = ({ target, path, targetRoot, stats, type }) => {
    if (truncated) return;
    const resolvedPath = resolve(path);
    const resolvedTargetRoot = resolve(targetRoot);
    const relativeToData = relativePathInside(dataRoot, resolvedPath);
    const relativeToTarget = relativePathInside(resolvedTargetRoot, resolvedPath);
    if (!relativeToData || !relativeToTarget) {
      errors.push({ target, path: resolvedPath, message: "Skipped unsafe cleanup path." });
      return;
    }
    let bytes = stats.size;
    if (type === "directory") {
      try {
        bytes = directorySize(resolvedPath, 60000).bytes;
      } catch (error) {
        errors.push({
          target,
          path: relativeToData,
          message: sanitizeLogText(error instanceof Error ? error.message : String(error))
        });
        bytes = 0;
      }
    }
    candidates.push({
      target,
      path: resolvedPath,
      target_root: resolvedTargetRoot,
      relative_path: relativeToData,
      type,
      last_write_at: stats.mtime.toISOString(),
      bytes
    });
    if (candidates.length >= maxScanCount) truncated = true;
  };

  const scanTopLevel = ({ target, root, cutoff, filter = () => true }) => {
    if (!canScanRoot(root, target)) return;
    const resolvedRoot = resolve(root);
    for (const entry of readdirSync(resolvedRoot, { withFileTypes: true })) {
      if (truncated) break;
      if (entry.name === ".gitkeep" || entry.isSymbolicLink?.()) continue;
      if (!filter(entry)) continue;
      const path = join(resolvedRoot, entry.name);
      try {
        const stats = statSync(path);
        if (stats.mtimeMs >= cutoff) continue;
        addCandidate({
          target,
          path,
          targetRoot: resolvedRoot,
          stats,
          type: entry.isDirectory() ? "directory" : "file"
        });
      } catch (error) {
        errors.push({
          target,
          path: relativePathInside(dataRoot, path, { allowSelf: true }) || path,
          message: sanitizeLogText(error instanceof Error ? error.message : String(error))
        });
      }
    }
  };

  const scanFilesRecursive = ({ target, root, cutoff }) => {
    if (!canScanRoot(root, target)) return;
    const resolvedRoot = resolve(root);
    const walk = (current) => {
      if (truncated) return;
      for (const entry of readdirSync(current, { withFileTypes: true })) {
        if (truncated) break;
        if (entry.name === ".gitkeep" || entry.isSymbolicLink?.()) continue;
        const path = join(current, entry.name);
        try {
          if (entry.isDirectory()) {
            walk(path);
          } else if (entry.isFile()) {
            const stats = statSync(path);
            if (stats.mtimeMs < cutoff) {
              addCandidate({ target, path, targetRoot: resolvedRoot, stats, type: "file" });
            }
          }
        } catch (error) {
          errors.push({
            target,
            path: relativePathInside(dataRoot, path, { allowSelf: true }) || path,
            message: sanitizeLogText(error instanceof Error ? error.message : String(error))
          });
        }
      }
    };
    walk(resolvedRoot);
  };

  for (const target of selectedTargets) {
    if (target === "tiro_reports") {
      scanTopLevel({ target, root: join(dataRoot, "TiroReports"), cutoff: cutoffMs });
    } else if (target === "tester_logs") {
      scanTopLevel({
        target,
        root: join(dataRoot, "Tester", "logs"),
        cutoff: cutoffMs,
        filter: (entry) => entry.isFile()
      });
    } else if (target === "tester_cache") {
      scanFilesRecursive({ target, root: join(dataRoot, "Tester", "cache"), cutoff: cacheCutoffMs });
    } else if (target === "tester_agent_files") {
      const testerRoot = join(dataRoot, "Tester");
      if (!canScanRoot(testerRoot, target)) continue;
      for (const entry of readdirSync(testerRoot, { withFileTypes: true })) {
        if (truncated) break;
        if (!entry.isDirectory() || !/^Agent-/i.test(entry.name)) continue;
        scanFilesRecursive({ target, root: join(testerRoot, entry.name), cutoff: cacheCutoffMs });
      }
    } else if (target === "mt5_temp_experts") {
      scanTopLevel({ target, root: join(dataRoot, "MQL5", "Experts", "TiroTemp"), cutoff: cutoffMs });
    } else if (target === "root_probe_artifacts") {
      scanTopLevel({
        target,
        root: dataRoot,
        cutoff: cutoffMs,
        filter: (entry) => entry.isFile() && /^tiro_report_probe/i.test(entry.name)
      });
    }
  }

  candidates.sort((a, b) => b.bytes - a.bytes);
  return {
    data_path: dataRoot,
    candidates,
    errors,
    skipped_targets: skippedTargets,
    truncated
  };
}

function registerTool(name, schema, handler) {
  server.tool(name, schema, async (input = {}) => {
    const requestId = nextRequestId();
    const startedAt = Date.now();
    const startedAtIso = nowIso();
    const inputSummary = logInputSummary(input);
    let result;

    logAgentStep({
      event: "tool.start",
      request_id: requestId,
      tool_name: name,
      status: "started",
      ...inputSummary
    });
    writeToolProgress({
      request_id: requestId,
      tool_name: name,
      status: "running",
      step: "started",
      started_at: startedAtIso,
      elapsed_seconds: 0,
      input: inputSummary
    });

    try {
      result = normalizeToolResult(await handler(input, {
        request_id: requestId,
        logStep: (event, details = {}) => logAgentStep({
          event,
          request_id: requestId,
          tool_name: name,
          ...details
        }),
        progress: (step, details = {}) => writeToolProgress({
          request_id: requestId,
          tool_name: name,
          status: "running",
          step,
          started_at: startedAtIso,
          elapsed_seconds: Math.round((Date.now() - startedAt) / 1000),
          details
        })
      }), requestId);
    } catch (error) {
      result = fail("Tool execution failed.", {
        message: error instanceof Error ? error.message : String(error),
        ...(error?.code ? { error_code: String(error.code) } : {}),
        ...(error?.conflict ? { conflict: error.conflict } : {}),
        ...(error?.coverage_gap ? { coverage_gap: error.coverage_gap } : {})
      }, requestId);
    }

    const outputText = toolResultText(result);
    const status = result?.isError ? "error" : "ok";
    const outputSha256 = sha256Text(outputText);
    const durationMs = Date.now() - startedAt;
    logToolCall({
      request_id: requestId,
      tool_name: name,
      ...inputSummary,
      output_sha256: outputSha256,
      duration_ms: durationMs,
      status
    });
    logAgentStep({
      event: status === "error" ? "tool.error" : "tool.end",
      request_id: requestId,
      tool_name: name,
      status,
      output_sha256: outputSha256,
      duration_ms: durationMs,
      errors: status === "error" ? toolErrorMessages(result) : []
    });
    writeToolProgress({
      request_id: requestId,
      tool_name: name,
      status,
      step: status === "error" ? "failed" : "completed",
      started_at: startedAtIso,
      finished_at: nowIso(),
      elapsed_seconds: Math.round(durationMs / 1000),
      output_sha256: outputSha256,
      errors: status === "error" ? toolErrorMessages(result) : []
    });

    return result;
  });
}

const server = new McpServer({
  name: "tiro-tools",
  version: "0.1.0"
});

registerTool("system.health_check", {}, async () => {
  const paths = {
    workspace_root: workspaceRoot,
    local_work_root: localWorkRoot,
    environment_config: join(workspaceRoot, "config/environment.example.json"),
    providers_config: join(workspaceRoot, "config/providers.example.json"),
    tester_profile: join(workspaceRoot, "config/mt5/tester_profiles.example.json"),
    risk_profile: join(workspaceRoot, "config/risk_profiles/RISK-001.json")
  };

  ensureLocalWorkLayout();

  return ok({
    mode: "production",
    dotenv: dotenvLoad,
    paths: Object.fromEntries(
      Object.entries(paths).map(([key, path]) => [key, { path, exists: existsSync(path) }])
    ),
    runtime: runtimeStatus(),
    mt5: {
      metaeditor: pathStatus(process.env.MT5_METAEDITOR_PATH),
      terminal_profile: pathStatus(process.env.MT5_TERMINAL_PROFILE_PATH),
      account: {
        login_present: Boolean(process.env.MT5_LOGIN),
        password_present: Boolean(process.env.MT5_PASSWORD),
        server_present: Boolean(process.env.MT5_SERVER)
      }
    },
    providers: providerStatus(),
    budget: budget.status(),
    logging: loggingStatus(),
    env: {
      required: envStatus(),
      optional: envStatus(["TIRO_WORKSPACE_ROOT", "TIRO_LOCAL_WORK_ROOT", "MT5_METAEDITOR_PATH", "MT5_TERMINAL_PROFILE_PATH", "MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"])
    }
  });
});

registerTool("system.noop", {}, async () => ok({ noop: true, checked_at: nowIso() }));

registerTool("system.log_status", {}, async () => ok({
  logging: loggingStatus({ forceCleanup: true })
}));

registerTool(
  "system.health_audit",
  {
    deep: z.boolean().default(false),
    work_item_stale_seconds: z.number().int().positive().default(7200),
    tool_progress_stale_seconds: z.number().int().positive().default(1800),
    repair_lesson_projections: z.boolean().default(true),
    lesson_projection_repair_limit: z.number().int().positive().max(20).default(2)
  },
  async ({ deep, work_item_stale_seconds, tool_progress_stale_seconds, repair_lesson_projections, lesson_projection_repair_limit }) => {
    ensureLocalWorkLayout();
    const heartbeat = readOptionalJson(controlFilePath("autonomous_loop_heartbeat.json"), null);
    const currentWorkItem = readOptionalJson(controlFilePath("current_work_item.json"), null);
    const toolProgress = readOptionalJson(controlFilePath("tool_progress.json"), null);
    const resource = {
      checked_at: nowIso(),
      memory: systemMemoryStatus(),
      disk: diskStatusForPath(localWorkRoot),
      processes: { ...processSnapshot(), openclaw_runtime: openclawRuntimeProcessReport({ min_age_seconds: 300 }) }
    };
    const lessonProjectionRepair = repair_lesson_projections
      ? await repairPendingLessonProjections(lesson_projection_repair_limit).catch((error) => ({
          attempted: 0,
          completed: 0,
          failed: 1,
          lessons: [],
          error: sanitizeLogText(error instanceof Error ? error.message : String(error))
        }))
      : { attempted: 0, completed: 0, failed: 0, lessons: [] };
    const database = await dbHealthAudit({ deep });
    const issues = [];
    const heartbeatAge = secondsSinceIso(heartbeat?.checked_at);
    const workItemAge = secondsSinceIso(currentWorkItem?.updated_at || currentWorkItem?.started_at);
    const toolProgressAge = secondsSinceIso(toolProgress?.updated_at);
    const recentCycleFailures = recentAutonomousCycleFailures(heartbeat?.pid);
    const recentMt5Failures = recentAutonomousMt5Failures(heartbeat?.pid);
    const researchHealth = recentResearchOperationalHealth({ recoveries: database.research_storage_recoveries || [] });
    for (const problem of researchOperationalProblems(researchHealth)) {
      issues.push(healthIssue(problem.needs_human_intervention ? "error" : "warn", problem.title, problem.latest_detail, {
        affected_condition_ids: problem.affected_condition_ids,
        affected_strategy_ids: problem.affected_strategy_ids,
        research_operational_health: researchHealth
      }));
    }

    if (!heartbeat) issues.push(healthIssue("warn", "Missing heartbeat", "Autonomous loop heartbeat file is missing."));
    if (heartbeatAge !== null && heartbeatAge > Math.max(300, work_item_stale_seconds)) {
      issues.push(healthIssue("warn", "Stale heartbeat", `Heartbeat is ${heartbeatAge} seconds old.`, { heartbeat_age_seconds: heartbeatAge }));
    }
    if (currentWorkItem?.status === "in_progress" && workItemAge !== null && workItemAge > work_item_stale_seconds) {
      issues.push(healthIssue("error", "Stale work item", `Current work item is stale after ${workItemAge} seconds.`, {
        work_item_id: currentWorkItem.work_item_id,
        kind: currentWorkItem.kind,
        work_item_age_seconds: workItemAge
      }));
    }
    if (toolProgress?.status === "running" && toolProgressAge !== null && toolProgressAge > tool_progress_stale_seconds) {
      issues.push(healthIssue("warn", "Stale tool progress", `Tool progress is stale after ${toolProgressAge} seconds.`, {
        request_id: toolProgress.request_id,
        tool_name: toolProgress.tool_name,
        step: toolProgress.step,
        tool_progress_age_seconds: toolProgressAge
      }));
    }
    if (recentCycleFailures.count >= 3) {
      issues.push(healthIssue("error", "Repeated autonomous cycle failures", `${recentCycleFailures.count} cycle failures were recorded by the current resident process.`, {
        recent_cycle_failures: recentCycleFailures
      }));
    } else if (recentCycleFailures.count > 0) {
      issues.push(healthIssue("warn", "Recent autonomous cycle failure", `${recentCycleFailures.count} cycle failure(s) were recorded by the current resident process.`, {
        recent_cycle_failures: recentCycleFailures
      }));
    }
    if (recentMt5Failures.count >= 3) {
      issues.push(healthIssue("error", "Repeated unresolved MT5 run failures", `${recentMt5Failures.count} MT5 run_test failures occurred after the latest successful MT5 run.`, {
        recent_mt5_failures: recentMt5Failures
      }));
    } else if (recentMt5Failures.count > 0) {
      issues.push(healthIssue("warn", "Recent unresolved MT5 run failure", `${recentMt5Failures.count} MT5 run_test failure(s) occurred after the latest successful MT5 run.`, {
        recent_mt5_failures: recentMt5Failures
      }));
    }
    if (resource.memory.used_pct >= 90) {
      issues.push(healthIssue("warn", "RAM usage is very high", `RAM used is ${Math.round(resource.memory.used_pct)}%.`));
    }
    if (resource.disk.available && resource.disk.free_pct !== null && resource.disk.free_pct <= 5) {
      issues.push(healthIssue("warn", "Disk space is low", `Disk free space is ${resource.disk.free_pct}%.`));
    }
    if (database.ok && database.duplicate_strategy_names?.length) {
      issues.push(healthIssue("error", "Duplicate strategy names", "Strategy name uniqueness invariant is violated.", {
        duplicate_groups: database.duplicate_strategy_names
      }));
    }
    if (database.ok && database.rejected_conditions_with_strong_broad_metrics?.length) {
      issues.push(healthIssue("warn", "Strong broad metrics rejected", "Rejected conditions exist with broad metrics above the audit threshold.", {
        conditions: database.rejected_conditions_with_strong_broad_metrics
      }));
    }
    if (database.ok && database.lifecycle_mismatches?.length) {
      issues.push(healthIssue("error", "Strategy lifecycle mismatch", "Strategy lifecycle status does not agree with its condition stages.", {
        strategies: database.lifecycle_mismatches
      }));
    }
    if (database.ok && database.source_verification_issues?.length) {
      issues.push(healthIssue("error", "Under-review source verification missing", "Under-review strategies must have a current zero-warning compiler, static API, and DeepSeek semantic verification record.", {
        strategies: database.source_verification_issues
      }));
    }
    if (database.ok && Number(database.learning_outcome_coverage_gap_count || 0) > 0) {
      issues.push(healthIssue("warn", "Learning outcome coverage gap", "Empirically terminated learning-delta variants are missing causal outcome lessons.", {
        gap_count: database.learning_outcome_coverage_gap_count,
        variants: deep ? database.learning_outcome_coverage_gaps : []
      }));
    }
    if (database.ok && Number(database.lesson_projection_backlog_count || 0) > 0) {
      issues.push(healthIssue("warn", "Lesson projection backlog", "Authoritative PostgreSQL lessons are unmanaged or waiting for local/COS/Vectorize projection.", {
        backlog_count: database.lesson_projection_backlog_count,
        pending_count: database.lesson_projection_pending_count,
        failed_count: database.lesson_projection_failed_count,
        unmanaged_count: database.lesson_projection_unmanaged_count,
        oldest_pending_at: database.lesson_projection_oldest_pending_at,
        lessons: deep ? database.lesson_projection_pending : []
      }));
    }
    if (!database.ok) {
      issues.push(healthIssue("error", "Database health check failed", database.error || "Database audit did not complete."));
    }
    if (deep && database.ok && database.unique_strategy_name_index_present === false) {
      issues.push(healthIssue("error", "Missing unique strategy-name index", "uq_strategy_name_normalized was not found."));
    }

    return ok({
      checked_at: nowIso(),
      deep,
      ok: issues.filter((issue) => issue.severity === "error").length === 0,
      issue_count: issues.length,
      issues,
      heartbeat: {
        present: Boolean(heartbeat),
        age_seconds: heartbeatAge,
        phase: heartbeat?.phase || null,
        status: heartbeat?.status || null
      },
      current_work_item: currentWorkItem,
      tool_progress: toolProgress,
      recent_cycle_failures: recentCycleFailures,
      recent_mt5_failures: recentMt5Failures,
      research_operational_health: researchHealth,
      resource,
      lesson_projection_repair: lessonProjectionRepair,
      database
    });
  }
);

registerTool(
  "system.portfolio_readiness",
  {
    max_age_hours: z.number().int().positive().max(24 * 365).default(24 * 14)
  },
  async ({ max_age_hours }) => {
    ensureLocalWorkLayout();
    const database = await dbPortfolioReadiness({ maxAgeHours: max_age_hours });
    const issueRows = (database.strategies || []).filter((strategy) => strategy.issues?.length);
    return ok({
      checked_at: nowIso(),
      max_age_hours,
      ok: Boolean(database.ok) && issueRows.length === 0,
      strategy_count: Number(database.strategy_count || 0),
      ready_count: Number(database.ready_count || 0),
      issue_count: Number(database.issue_count || 0),
      issue_strategies: issueRows.slice(0, 50),
      strategies: Array.isArray(database.strategies) ? database.strategies : [],
      database
    });
  }
);

registerTool(
  "system.budget_status",
  {
    provider: z.enum(["deepseek", "unifuncs", "cloudflare"]).optional()
  },
  async ({ provider }) => ok({
    budget: budget.status({ provider })
  })
);

registerTool("system.control_status", {}, async () => {
  ensureLocalWorkLayout();
  return ok({
    control: readAgentControlState(),
    inbox_counts: inboxCounts(),
    control_path: agentControlPath(),
    guidance: "The orchestrator should check this before starting each new work item. running=continue work, paused=wait without losing unfinished work, off=halt and do not start new work."
  });
});

registerTool(
  "system.control_update",
  {
    action: z.enum(["turn_on", "pause", "continue", "turn_off"]),
    reason: z.string().default(""),
    current_focus: z.string().default("")
  },
  async ({ action, reason, current_focus }) => {
    ensureLocalWorkLayout();
    const current = readAgentControlState();
    const nextState = applyControlAction(current, action, { reason, current_focus });
    const written = writeAgentControlState(nextState, { action, reason, current_focus });
    const dbResult = await withDb(async (client) => {
      await dbWriteWorkflowEvent(client, {
        event_id: idFromParts("event", ["system.control_update", action, written.state.updated_at]),
        state: "system.control_update",
        status: "completed",
        payload_json: {
          action,
          reason,
          current_focus,
          mode: written.state.mode,
          power_state: written.state.power_state,
          control_path: written.state_path
        }
      });
      return { recorded: true };
    });
    return ok({
      action,
      control: written.state,
      state_path: written.state_path,
      history_path: written.history_path,
      db: dbResult
    }, [localArtifact(written.state_path), localArtifact(written.history_path)]);
  }
);

registerTool(
  "system.resource_status",
  {
    include_processes: z.boolean().default(true),
    include_local_work_storage: z.boolean().default(true),
    persist_report: z.boolean().default(false)
  },
  async ({ include_processes, include_local_work_storage, persist_report }) => {
    ensureLocalWorkLayout();
    const memory = systemMemoryStatus();
    const disk = diskStatusForPath(localWorkRoot);
    const storage = include_local_work_storage ? localWorkStorageOverview() : null;
    const processes = include_processes
      ? { ...processSnapshot(), openclaw_runtime: openclawRuntimeProcessReport({ min_age_seconds: 300 }) }
      : { available: false, reason: "not_requested" };
    const report = {
      checked_at: nowIso(),
      memory,
      disk,
      local_work_storage: storage,
      processes,
      recommendations: resourceRecommendations({
        memory,
        disk,
        storage: storage || { top_directories: [] },
        processes
      })
    };
    const artifacts = [];
    let reportPath = null;
    if (persist_report) {
      reportPath = join(localWorkRoot, "resource_reports", `${dateStamp()}_${Date.now()}.json`);
      writeJson(reportPath, report);
      artifacts.push(localArtifact(reportPath));
    }
    return ok({ ...report, report_path: reportPath }, artifacts);
  }
);

registerTool(
  "system.cleanup_runtime_processes",
  {
    dry_run: z.boolean().default(true),
    min_age_seconds: z.number().int().min(30).max(86400).default(300),
    max_kill_count: z.number().int().positive().max(50).default(10)
  },
  async ({ dry_run, min_age_seconds, max_kill_count }) => {
    const runtime = openclawRuntimeProcessReport({ min_age_seconds });
    if (!runtime.available) {
      return ok({
        dry_run,
        min_age_seconds,
        max_kill_count,
        runtime,
        stopped_count: 0,
        errors: []
      });
    }

    const candidates = runtime.cleanup_candidates.slice(0, max_kill_count);
    const stopped = [];
    const errors = [];
    if (!dry_run) {
      for (const candidate of candidates) {
        try {
          process.kill(Number(candidate.id));
          stopped.push(candidate);
        } catch (error) {
          errors.push({
            id: candidate.id,
            message: sanitizeLogText(error instanceof Error ? error.message : String(error))
          });
        }
      }
    }

    return ok({
      dry_run,
      min_age_seconds,
      max_kill_count,
      gateway_pids: runtime.gateway_pids,
      self_pid: runtime.self_pid,
      tiro_tool_process_count: runtime.tiro_tool_process_count,
      candidate_count: candidates.length,
      stopped_count: stopped.length,
      errors,
      candidates,
      stopped,
      note: "Cleanup only targets old tiro-tools/server.mjs child processes whose parent is the OpenClaw gateway. The current MCP server process is always excluded."
    });
  }
);

registerTool(
  "system.cleanup_local_work",
  {
    targets: z.array(z.enum(["temp_builds", "runs", "parsed_reports", "optimization_reports", "trait_sheets", "operator_summaries"])).default(["temp_builds"]),
    older_than_days: z.number().int().positive().max(365).default(1),
    dry_run: z.boolean().default(true),
    max_delete_count: z.number().int().positive().max(1000).default(1000)
  },
  async ({ targets, older_than_days, dry_run, max_delete_count }) => {
    ensureLocalWorkLayout();
    const allCandidates = cleanupLocalWorkCandidates({ targets, older_than_days });
    const candidates = allCandidates.slice(0, max_delete_count);
    const deleted = [];
    const errors = [];
    if (!dry_run) {
      for (const candidate of candidates) {
        const resolved = resolve(candidate.path);
        const relativeToLocalWork = relative(resolve(localWorkRoot), resolved);
        const targetRoot = resolve(localWorkRoot, candidate.target);
        const relativeToTarget = relative(targetRoot, resolved);
        if (!relativeToLocalWork || relativeToLocalWork.startsWith("..") || relativeToLocalWork.includes(":") || !relativeToTarget || relativeToTarget.startsWith("..") || relativeToTarget.includes(":")) {
          errors.push({ path: candidate.relative_path, message: "Skipped unsafe cleanup path." });
          continue;
        }
        try {
          rmSync(resolved, { recursive: true, force: true });
          deleted.push(candidate);
        } catch (error) {
          errors.push({
            path: candidate.relative_path,
            message: sanitizeLogText(error instanceof Error ? error.message : String(error))
          });
        }
      }
    }
    const remainingCandidates = dry_run
      ? allCandidates.slice(candidates.length)
      : cleanupLocalWorkCandidates({ targets, older_than_days });
    const candidateBytes = allCandidates.reduce((sum, candidate) => sum + Number(candidate.bytes || 0), 0);
    const selectedBytes = candidates.reduce((sum, candidate) => sum + Number(candidate.bytes || 0), 0);
    const remainingBytes = remainingCandidates.reduce((sum, candidate) => sum + Number(candidate.bytes || 0), 0);
    return ok({
      dry_run,
      targets,
      older_than_days,
      candidate_count: allCandidates.length,
      candidate_bytes: candidateBytes,
      candidate_gb: bytesToGb(candidateBytes),
      selected_count: candidates.length,
      selected_bytes: selectedBytes,
      selected_gb: bytesToGb(selectedBytes),
      deleted_count: deleted.length,
      deleted_gb: bytesToGb(deleted.reduce((sum, candidate) => sum + Number(candidate.bytes || 0), 0)),
      remaining_count: remainingCandidates.length,
      remaining_bytes: remainingBytes,
      remaining_gb: bytesToGb(remainingBytes),
      errors,
      candidates,
      note: "Cleanup only targets selected temporary local_work directories. Strategy sources, memory, review bundles, budget ledgers, and COS artifacts are not touched."
    });
  }
);

registerTool(
  "system.cleanup_database_history",
  {
    retention_days: z.number().int().min(1).max(365).default(7),
    dry_run: z.boolean().default(true),
    max_trade_delete_count: z.number().int().positive().max(500000).default(250000),
    max_correlation_delete_count: z.number().int().positive().max(100000).default(50000)
  },
  async ({ retention_days, dry_run, max_trade_delete_count, max_correlation_delete_count }) => {
    const result = await withDb(async (client) => {
      const before = await client.query(`
        SELECT
          pg_total_relation_size('trade'::regclass)::bigint AS trade_bytes,
          pg_total_relation_size('strategy_monthly_return_correlation'::regclass)::bigint AS correlation_bytes
      `);
      const tradeCandidates = await client.query(
        `
          SELECT count(*)::bigint AS count
          FROM trade t
          JOIN run r ON r.run_id = t.run_id
          WHERE COALESCE(r.completed_at, r.created_at) < now() - make_interval(days => $1)
        `,
        [retention_days]
      );
      const correlationCandidates = await client.query(
        `
          SELECT count(*)::bigint AS count
          FROM strategy_monthly_return_correlation c
          WHERE c.computed_at < now() - make_interval(days => $1)
            AND (
              NOT (
                EXISTS (
                  SELECT 1 FROM strategy sa
                  WHERE sa.strategy_id = c.strategy_a_id
                    AND sa.current_status <> ALL($2::text[])
                    AND lower(COALESCE(sa.strategy_family, '')) <> $3
                )
              )
              OR NOT (
                EXISTS (
                  SELECT 1 FROM strategy sb
                  WHERE sb.strategy_id = c.strategy_b_id
                    AND sb.current_status <> ALL($2::text[])
                    AND lower(COALESCE(sb.strategy_family, '')) <> $3
                )
              )
            )
        `,
        [retention_days, portfolioCorrelationExcludedStatuses, portfolioCorrelationExcludedFamily]
      );

      let deletedTrades = 0;
      let deletedCorrelations = 0;
      if (!dry_run) {
        const trades = await client.query(
          `
            WITH selected AS (
              SELECT t.ctid
              FROM trade t
              JOIN run r ON r.run_id = t.run_id
              WHERE COALESCE(r.completed_at, r.created_at) < now() - make_interval(days => $1)
              LIMIT $2
            )
            DELETE FROM trade t
            USING selected
            WHERE t.ctid = selected.ctid
          `,
          [retention_days, max_trade_delete_count]
        );
        deletedTrades = trades.rowCount || 0;

        const correlations = await client.query(
          `
            WITH selected AS (
              SELECT c.ctid
              FROM strategy_monthly_return_correlation c
              WHERE c.computed_at < now() - make_interval(days => $1)
                AND (
                  NOT (
                    EXISTS (
                      SELECT 1 FROM strategy sa
                      WHERE sa.strategy_id = c.strategy_a_id
                        AND sa.current_status <> ALL($2::text[])
                        AND lower(COALESCE(sa.strategy_family, '')) <> $3
                    )
                  )
                  OR NOT (
                    EXISTS (
                      SELECT 1 FROM strategy sb
                      WHERE sb.strategy_id = c.strategy_b_id
                        AND sb.current_status <> ALL($2::text[])
                        AND lower(COALESCE(sb.strategy_family, '')) <> $3
                    )
                  )
                )
              LIMIT $4
            )
            DELETE FROM strategy_monthly_return_correlation c
            USING selected
            WHERE c.ctid = selected.ctid
          `,
          [retention_days, portfolioCorrelationExcludedStatuses, portfolioCorrelationExcludedFamily, max_correlation_delete_count]
        );
        deletedCorrelations = correlations.rowCount || 0;
      }

      const tradeCandidateCount = Number(tradeCandidates.rows[0]?.count || 0);
      const correlationCandidateCount = Number(correlationCandidates.rows[0]?.count || 0);
      const remainingTrades = dry_run ? tradeCandidateCount : Math.max(0, tradeCandidateCount - deletedTrades);
      const remainingCorrelations = dry_run
        ? correlationCandidateCount
        : Math.max(0, correlationCandidateCount - deletedCorrelations);
      if (!dry_run && (deletedTrades > 0 || deletedCorrelations > 0) && remainingTrades === 0 && remainingCorrelations === 0) {
        await client.query("ANALYZE trade, strategy_monthly_return_correlation");
      }
      const tableStats = await client.query(`
        SELECT relname, n_live_tup::bigint AS estimated_live_rows, n_dead_tup::bigint AS estimated_dead_rows
        FROM pg_stat_user_tables
        WHERE relname IN ('trade', 'strategy_monthly_return_correlation')
      `);
      const statsByTable = Object.fromEntries(tableStats.rows.map((row) => [row.relname, row]));
      return {
        configured: true,
        dry_run,
        retention_days,
        trade: {
          bytes_before: Number(before.rows[0]?.trade_bytes || 0),
          candidate_count: tradeCandidateCount,
          selected_count: Math.min(tradeCandidateCount, max_trade_delete_count),
          deleted_count: deletedTrades,
          remaining_count: remainingTrades,
          estimated_live_rows: Number(statsByTable.trade?.estimated_live_rows || 0),
          estimated_dead_rows: Number(statsByTable.trade?.estimated_dead_rows || 0)
        },
        correlation: {
          bytes_before: Number(before.rows[0]?.correlation_bytes || 0),
          candidate_count: correlationCandidateCount,
          selected_count: Math.min(correlationCandidateCount, max_correlation_delete_count),
          deleted_count: deletedCorrelations,
          remaining_count: remainingCorrelations,
          estimated_live_rows: Number(statsByTable.strategy_monthly_return_correlation?.estimated_live_rows || 0),
          estimated_dead_rows: Number(statsByTable.strategy_monthly_return_correlation?.estimated_dead_rows || 0)
        },
        preserved: [
          "run metadata and manifests",
          "metric snapshots",
          "trait sheets",
          "lessons",
          "workflow evidence",
          "portfolio-relevant monthly correlations"
        ],
        note: "Detailed trade rows expire after the configured retention period. Stale correlation rows are removed only when either strategy is outside the portfolio-relevant lifecycle. PostgreSQL reuses freed table space; physical relation bytes may not fall without a locking VACUUM FULL."
      };
    });
    return ok(result || {
      configured: false,
      dry_run,
      retention_days,
      note: "POSTGRES_DSN is not configured; no database cleanup was performed."
    });
  }
);

registerTool(
  "system.cleanup_vscode_server",
  {
    keep_versions: z.number().int().min(1).max(5).default(2),
    min_age_hours: z.number().positive().max(24 * 365).default(24),
    dry_run: z.boolean().default(true),
    max_delete_count: z.number().int().positive().max(1000).default(100)
  },
  async ({ keep_versions, min_age_hours, dry_run, max_delete_count }) => {
    const scan = vscodeCleanupCandidates({ keep_versions, min_age_hours });
    const candidates = scan.candidates.slice(0, max_delete_count);
    const deleted = [];
    const errors = [...scan.errors];
    if (!dry_run) {
      for (const candidate of candidates) {
        const resolvedPath = resolve(candidate.path);
        const relativeToRoot = relative(scan.root, resolvedPath);
        if (!relativeToRoot || relativeToRoot.startsWith("..") || relativeToRoot.includes(":")) {
          errors.push({ path: candidate.relative_path, message: "Skipped unsafe cleanup path." });
          continue;
        }
        try {
          rmSync(resolvedPath, { recursive: true, force: true });
          deleted.push(candidate);
        } catch (error) {
          errors.push({
            path: candidate.relative_path,
            message: sanitizeLogText(error instanceof Error ? error.message : String(error))
          });
        }
      }
    }
    const remainingScan = dry_run
      ? scan
      : vscodeCleanupCandidates({ keep_versions, min_age_hours });
    const candidateBytes = scan.candidates.reduce((sum, item) => sum + Number(item.bytes || 0), 0);
    const deletedBytes = deleted.reduce((sum, item) => sum + Number(item.bytes || 0), 0);
    const remainingBytes = remainingScan.candidates.reduce((sum, item) => sum + Number(item.bytes || 0), 0);
    return ok({
      dry_run,
      vscode_server_root: scan.root,
      missing: scan.missing,
      keep_versions,
      min_age_hours,
      max_delete_count,
      candidate_count: scan.candidates.length,
      candidate_bytes: candidateBytes,
      candidate_gb: bytesToGb(candidateBytes),
      candidate_by_target: cleanupCandidateSummary(scan.candidates),
      selected_count: candidates.length,
      deleted_count: deleted.length,
      deleted_bytes: deletedBytes,
      deleted_gb: bytesToGb(deletedBytes),
      remaining_count: remainingScan.candidates.length,
      remaining_bytes: remainingBytes,
      remaining_gb: bytesToGb(remainingBytes),
      kept_count: scan.kept.length,
      errors,
      candidates,
      note: "Cleanup is limited to stale VS Code Server versions, stale extension versions, cached extension packages, and stale server launchers under the configured .vscode-server root. Active paths and the newest retained versions are protected."
    });
  }
);

registerTool(
  "mt5.cleanup_terminal_profile",
  {
    terminal_profile_id: z.string().optional(),
    targets: z.array(z.enum([
      "tiro_reports",
      "tester_logs",
      "tester_cache",
      "tester_agent_files",
      "mt5_temp_experts",
      "root_probe_artifacts"
    ])).default(defaultMt5CleanupTargets),
    older_than_hours: z.number().positive().max(24 * 365).optional(),
    older_than_days: z.number().int().positive().max(365).optional(),
    cache_older_than_hours: z.number().positive().max(24 * 365).optional(),
    cache_older_than_days: z.number().int().positive().max(365).optional(),
    dry_run: z.boolean().default(true),
    require_no_mt5_processes: z.boolean().default(true),
    max_delete_count: z.number().int().positive().max(10000).default(5000)
  },
  async ({
    terminal_profile_id,
    targets,
    older_than_hours,
    older_than_days,
    cache_older_than_hours,
    cache_older_than_days,
    dry_run,
    require_no_mt5_processes,
    max_delete_count
  }) => {
    const { path: terminalProfilePath, profile } = selectTerminalProfile(terminal_profile_id);
    if (!profile) {
      return fail("Missing MT5 terminal profile.", {
        terminal_profile_path: terminalProfilePath,
        terminal_profile_id
      });
    }

    const dataPath = mt5ProfileDataPath(profile);
    if (!dataPath || !existsSync(dataPath)) {
      return fail("MT5 terminal profile data path does not exist.", {
        terminal_profile_path: terminalProfilePath,
        terminal_profile_id: profile.id || terminal_profile_id || null,
        data_path: dataPath
      });
    }

    const effectiveOlderThanHours = retentionHours({ older_than_hours, older_than_days, fallback_hours: 12 });
    const effectiveCacheOlderThanHours = retentionHours({
      older_than_hours: cache_older_than_hours,
      older_than_days: cache_older_than_days,
      fallback_hours: effectiveOlderThanHours
    });
    const scan = mt5CleanupCandidates({
      profile,
      targets,
      older_than_hours: effectiveOlderThanHours,
      cache_older_than_hours: effectiveCacheOlderThanHours
    });
    const allCandidates = scan.candidates;
    const candidates = allCandidates.slice(0, max_delete_count);
    const active = activeMt5Processes();
    const blockedByActiveProcesses = !dry_run && require_no_mt5_processes && active.available && active.processes.length > 0;
    const blockedByUnknownProcesses = !dry_run && require_no_mt5_processes && !active.available;
    const skipReason = blockedByActiveProcesses
      ? "mt5_processes_active"
      : blockedByUnknownProcesses
        ? "mt5_process_snapshot_unavailable"
        : null;
    const deleted = [];
    const errors = [...scan.errors];

    if (!dry_run && !skipReason) {
      for (const candidate of candidates) {
        const resolvedPath = resolve(candidate.path);
        const relativeToData = relativePathInside(dataPath, resolvedPath);
        const relativeToTarget = relativePathInside(candidate.target_root, resolvedPath);
        if (!relativeToData || !relativeToTarget) {
          errors.push({ path: candidate.relative_path, message: "Skipped unsafe cleanup path." });
          continue;
        }
        try {
          rmSync(resolvedPath, { recursive: true, force: true });
          deleted.push(candidate);
        } catch (error) {
          errors.push({
            path: candidate.relative_path,
            message: sanitizeLogText(error instanceof Error ? error.message : String(error))
          });
        }
      }
    }

    const remainingScan = dry_run || skipReason
      ? { candidates: allCandidates.slice(candidates.length), errors: [] }
      : mt5CleanupCandidates({
        profile,
        targets,
        older_than_hours: effectiveOlderThanHours,
        cache_older_than_hours: effectiveCacheOlderThanHours
      });
    const remainingCandidates = remainingScan.candidates;
    const candidateBytes = allCandidates.reduce((sum, candidate) => sum + Number(candidate.bytes || 0), 0);
    const selectedBytes = candidates.reduce((sum, candidate) => sum + Number(candidate.bytes || 0), 0);
    const deletedBytes = deleted.reduce((sum, candidate) => sum + Number(candidate.bytes || 0), 0);
    const remainingBytes = remainingCandidates.reduce((sum, candidate) => sum + Number(candidate.bytes || 0), 0);
    return ok({
      dry_run,
      skipped: Boolean(skipReason),
      skip_reason: skipReason,
      terminal_profile_id: profile.id || terminal_profile_id || null,
      terminal_profile_path: terminalProfilePath,
      data_path: dataPath,
      targets,
      older_than_hours: effectiveOlderThanHours,
      older_than_days,
      cache_older_than_hours: effectiveCacheOlderThanHours,
      cache_older_than_days,
      require_no_mt5_processes,
      max_delete_count,
      active_mt5_processes: active.processes,
      process_snapshot_available: active.available,
      candidate_count: allCandidates.length,
      candidate_bytes: candidateBytes,
      candidate_gb: bytesToGb(candidateBytes),
      candidate_by_target: cleanupCandidateSummary(allCandidates),
      selected_count: candidates.length,
      selected_bytes: selectedBytes,
      selected_gb: bytesToGb(selectedBytes),
      selected_by_target: cleanupCandidateSummary(candidates),
      deleted_count: deleted.length,
      deleted_bytes: deletedBytes,
      deleted_gb: bytesToGb(deletedBytes),
      deleted_by_target: cleanupCandidateSummary(deleted),
      remaining_count: remainingCandidates.length,
      remaining_bytes: remainingBytes,
      remaining_gb: bytesToGb(remainingBytes),
      remaining_by_target: cleanupCandidateSummary(remainingCandidates),
      scan_truncated: Boolean(scan.truncated || remainingScan.truncated),
      skipped_targets: scan.skipped_targets,
      errors,
      candidates,
      note: "Cleanup targets MT5-generated report copies, tester logs, tester cache files, tester agent temp files, and old TiroTemp expert copies inside the selected terminal profile. It does not touch Tester/Bases broker history, strategy source, local_work evidence, PostgreSQL rows, or COS artifacts."
    });
  }
);

registerTool(
  "operator.submit_strategy_idea",
  {
    title: z.string().min(1),
    thesis: z.string().min(1),
    priority: z.enum(["low", "normal", "high"]).default("normal"),
    assets: z.array(z.string()).default([]),
    timeframes: z.array(z.string()).default([]),
    tags: z.array(z.string()).default([]),
    notes: z.string().default("")
  },
  async ({ title, thesis, priority, assets, timeframes, tags, notes }) => {
    ensureLocalWorkLayout();
    const inbox = writeOperatorInboxItem(
      "strategy_ideas",
      { title, thesis, priority, assets, timeframes, tags, notes },
      [
        `# Strategy Idea: ${title}`,
        "",
        `Priority: ${priority}`,
        assets.length ? `Assets: ${assets.join(", ")}` : "Assets: Not specified",
        timeframes.length ? `Timeframes: ${timeframes.join(", ")}` : "Timeframes: Not specified",
        tags.length ? `Tags: ${tags.join(", ")}` : "Tags: strategy_idea",
        "",
        "## Thesis",
        "",
        thesis,
        "",
        "## Notes",
        "",
        notes || "None."
      ].join("\n")
    );
    const dbResult = await withDb(async (client) => {
      await dbWriteWorkflowEvent(client, {
        event_id: idFromParts("event", ["operator.strategy_idea", inbox.record.id]),
        state: "operator.strategy_idea.submitted",
        status: "completed",
        payload_json: inbox.record
      });
      return { recorded: true };
    });
    return ok({
      idea_id: inbox.record.id,
      inbox_item: inbox.record,
      json_path: inbox.json_path,
      markdown_path: inbox.markdown_path,
      db: dbResult
    }, [localArtifact(inbox.json_path), localArtifact(inbox.markdown_path)]);
  }
);

registerTool(
  "operator.submit_correction",
  {
    correction_text: z.string().min(1),
    title: z.string().default(""),
    mistake_context: z.string().default(""),
    tags: z.array(z.string()).default(["operator_correction"]),
    target_rule_file: z.enum([
      "config/strategy_idea_rules.md",
      "config/strategy_authoring_rules.md",
      "config/mql5_strategy_style.md",
      "config/parameter_tuning_rules.md",
      "config/optimization_rules.md",
      "config/evaluation_pipeline_rules.md",
      "config/weekly_refresh_rules.md",
      "config/status_workflow.md"
    ]).optional(),
    apply_to_rulebook: z.boolean().default(false)
  },
  async ({ correction_text, title, mistake_context, tags, target_rule_file, apply_to_rulebook }) => {
    ensureLocalWorkLayout();
    if (apply_to_rulebook && !target_rule_file) {
      return fail("target_rule_file is required when apply_to_rulebook is true.", {
        allowed_rule_files: [...allowedRulebookFiles]
      });
    }
    let appendedRulebookPath = null;
    if (apply_to_rulebook) {
      appendedRulebookPath = appendRulebookCorrection(target_rule_file, {
        title,
        correction_text,
        mistake_context,
        tags
      });
    }
    const inbox = writeOperatorInboxItem(
      "corrections",
      { title, correction_text, mistake_context, tags, target_rule_file: target_rule_file || null, apply_to_rulebook, appended_rulebook_path: appendedRulebookPath },
      [
        `# Operator Correction: ${title || "Untitled"}`,
        "",
        tags.length ? `Tags: ${tags.join(", ")}` : "Tags: operator_correction",
        target_rule_file ? `Target rule file: ${target_rule_file}` : "Target rule file: Not specified",
        `Applied to rulebook: ${apply_to_rulebook ? "yes" : "no"}`,
        "",
        "## Context",
        "",
        mistake_context || "Not supplied.",
        "",
        "## Correction",
        "",
        correction_text
      ].join("\n")
    );
    const dbResult = await withDb(async (client) => {
      await dbWriteWorkflowEvent(client, {
        event_id: idFromParts("event", ["operator.correction", inbox.record.id]),
        state: apply_to_rulebook ? "operator.correction.applied" : "operator.correction.submitted",
        status: "completed",
        payload_json: inbox.record
      });
      return { recorded: true };
    });
    const artifacts = [localArtifact(inbox.json_path), localArtifact(inbox.markdown_path)];
    if (appendedRulebookPath) artifacts.push(localArtifact(appendedRulebookPath));
    return ok({
      correction_id: inbox.record.id,
      inbox_item: inbox.record,
      json_path: inbox.json_path,
      markdown_path: inbox.markdown_path,
      appended_rulebook_path: appendedRulebookPath,
      db: dbResult
    }, artifacts);
  }
);

registerTool(
  "strategy.resolve_unique_name",
  {
    strategy_id: z.string().min(1),
    strategy_name: z.string().optional()
  },
  async ({ strategy_id, strategy_name }) => {
    const requestedName = normalizeStrategyName(strategy_name, strategy_id);
    const dbResult = await withDb(async (client) => {
      await client.query("BEGIN");
      try {
        const result = await resolveUniqueStrategyName(client, strategy_id, requestedName);
        await client.query("COMMIT");
        return {
          configured: true,
          ...result
        };
      } catch (error) {
        await client.query("ROLLBACK");
        throw error;
      }
    });

    return ok(dbResult || {
      configured: false,
      strategy_id,
      requested_strategy_name: requestedName,
      strategy_name: requestedName,
      renamed: false,
      conflict: null
    });
  }
);

registerTool(
  "strategy.record_candidate_metadata",
  {
    strategy_id: z.string().min(1),
    variant_id: z.string().min(1),
    parent_variant_id: z.string().optional(),
    source: z.string().optional(),
    variant_name: z.string().optional(),
    strategy_name: z.string().optional(),
    strategy_family: z.string().optional(),
    transferability_scope: z.string().optional(),
    transferability_rationale: z.string().optional(),
    intended_asset: z.string().optional(),
    intended_timeframe: z.string().optional(),
    rule_summary: z.string().optional(),
    logic_summary: z.string().optional(),
    backbone_name: z.string().optional(),
    backbone_narrative: z.string().optional(),
    backbone_rules: z.record(z.unknown()).optional(),
    backbone_tunables: z.record(z.unknown()).optional(),
    filters: z.array(z.record(z.unknown())).optional(),
    filter_rationale: z.string().optional(),
    parameter_manifest: z.record(z.unknown()).optional(),
    alpha_signature: z.record(z.unknown()).optional(),
    duplicate_alpha_check: z.record(z.unknown()).optional(),
    source_verification: z.record(z.unknown()).optional(),
    change_rationale: z.string().optional(),
    persist_db: z.boolean().default(true)
  },
  async ({ strategy_id, variant_id, parent_variant_id, source, variant_name, strategy_name, strategy_family, transferability_scope, transferability_rationale, intended_asset, intended_timeframe, rule_summary, logic_summary, backbone_name, backbone_narrative, backbone_rules, backbone_tunables, filters, filter_rationale, parameter_manifest, alpha_signature, duplicate_alpha_check, source_verification, change_rationale, persist_db }) => {
    const variantDir = join(localWorkRoot, "strategies", strategy_id, variant_id);
    const sourcePath = join(variantDir, "source.mq5");
    const metadataPath = join(variantDir, "metadata.json");
    const sourceBody = source ? (source.endsWith("\n") ? source : `${source}\n`) : "";
    const sourceHash = sourceBody ? sha256Text(sourceBody) : "";
    if (sourceBody) assertApprovedSourceVerification(sourceHash, source_verification, strategy_family, sourceBody);
    if (!sourceBody && strategy_family && !isPersistableStrategyFamily(strategy_family)) {
      return fail("Refusing to record a non-canonical strategy family.", {
        strategy_id,
        variant_id,
        strategy_family
      });
    }
    const sourceVerificationPath = sourceHash
      ? join(localWorkRoot, "source_verifications", safeId(strategy_id), safeId(variant_id), `${sourceHash}.json`)
      : null;
    const validation = sourceBody
      ? validateMq5Source(sourceBody, {
          strategy_id,
          variant_id,
          strategy_name,
          strategy_family,
          intended_asset,
          intended_timeframe,
          rule_summary,
          backbone_name,
          backbone_narrative,
          backbone_rules,
          filters,
          filter_rationale,
          parameter_manifest
        })
      : { ok: true, checks: {}, errors: [], skipped: true };
    if (!validation.ok) {
      return fail("Refusing to record candidate source that failed MQL5 rule/style validation.", {
        strategy_id,
        variant_id,
        validation
      });
    }
    const brokerProfile = defaultBrokerProfile();
    const dataPolicy = defaultDataPolicy();
    const alphaSignature = normalizedStrategyAlphaSignature(alpha_signature, {
      strategy_family,
      intended_asset,
      intended_timeframe,
      backbone_name,
      rule_summary,
      filters
    });

    const localMetadata = {
      strategy_id,
      variant_id,
      parent_variant_id: parent_variant_id || null,
      variant_name: variantDisplayName(variant_id, variant_name),
      strategy_name: strategy_name || strategy_id,
      strategy_family: strategy_family || "",
      transferability_scope: transferability_scope || "condition_specific",
      transferability_rationale: transferability_rationale || "",
      intended_asset: intended_asset || "",
      intended_timeframe: intended_timeframe || "",
      rule_summary: rule_summary || "",
      logic_summary: logic_summary || "",
      backbone_name: backbone_name || "",
      backbone_narrative: backbone_narrative || "",
      backbone_rules: backbone_rules || {},
      backbone_tunables: backbone_tunables || {},
      filters: filters || [],
      filter_rationale: filter_rationale || "",
      change_rationale: change_rationale || "",
      broker_profile: brokerProfile,
      data_policy: dataPolicy,
      time_source: "TimeTradeServer",
      parameter_manifest: parameter_manifest || {},
      alpha_signature: alphaSignature,
      duplicate_alpha_check: plainObject(duplicate_alpha_check),
      validation,
      source_verification: source_verification || {},
      source_verified_sha256: sourceHash || null,
      source_verified_at: source_verification?.verified_at || null,
      working_source_path: sourceBody ? sourcePath : null,
      working_source_sha256: sourceHash || null,
      canonical_artifact: false,
      mq5_cos_uri: null,
      mq5_sha256: null,
      created_at: nowIso()
    };
    const writeLocalWorkingState = async (client = null) => {
      if (sourceBody) {
        const baseline=frozenResearchPaths(localWorkRoot,strategy_id,variant_id);
        if (existsSync(baseline.source) && sha256Text(readFileSync(baseline.source,"utf8"))!==sourceHash) throw new Error("An existing research baseline cannot be overwritten.");
      }
      if (sourceBody && client) {
        const upload=await uploadBufferToCos({key:`research_sources/${safeId(strategy_id)}/${safeId(variant_id)}/${sourceHash}/source.mq5`,body:sourceBody,contentType:"text/plain; charset=utf-8",sha256:sourceHash});
        localMetadata.research_source_cos_uri=upload.cos_uri;
        await client.query("UPDATE strategy_variant SET research_source_cos_uri=$2,research_source_sha256=$3,research_metadata_json=$4::jsonb WHERE variant_id=$1",[variant_id,upload.cos_uri,sourceHash,jsonb(localMetadata)]);
      }
      if (sourceBody) {
        freezeResearchSource(localWorkRoot, strategy_id, variant_id, sourceBody, localMetadata);
        writeText(sourcePath, sourceBody);
        writeJson(sourceVerificationPath, source_verification);
      }
      writeJson(metadataPath, localMetadata);
    };

    const dbResult = persist_db ? await withDb(async (client) => {
      await client.query("BEGIN");
      try {
        await dbWriteStrategyVariant(client, {
          strategy_id,
          variant_id,
          parent_variant_id,
          variant_name,
          strategy_name,
          strategy_family,
          transferability_scope,
          transferability_rationale,
          intended_asset,
          intended_timeframe,
          rule_summary,
          logic_summary,
          backbone_name,
          backbone_narrative,
          backbone_rules,
          backbone_tunables,
          filters,
          filter_rationale,
          parameter_manifest,
          alpha_signature: alphaSignature,
          duplicate_alpha_check,
          change_rationale,
          broker_profile: brokerProfile,
          data_policy: dataPolicy,
          validation,
          source_verification,
          source_verified_sha256: sourceHash,
          source_verified_at: source_verification?.verified_at || null,
          mq5_cos_uri: "",
          mq5_sha256: ""
        });
        // The indexed lifecycle-core claim is made by dbWriteStrategyVariant. Keep
        // candidate-local files behind that claim so a losing concurrent proposal
        // cannot leave an untracked source/metadata directory behind.
        await writeLocalWorkingState(client);
        const eventId = await dbWriteWorkflowEvent(client, {
          event_id: idFromParts("event", ["strategy.record_candidate_metadata", strategy_id, variant_id, sourceHash || "metadata"]),
          strategy_id,
          variant_id,
          state: "strategy.record_candidate_metadata",
          status: "completed",
          payload_json: {
            validation_ok: validation.ok,
            source_verification_approved: source_verification?.approved === true,
            transferability_scope: transferability_scope || "condition_specific",
            working_source_sha256: sourceHash || null,
            mq5_artifact_recorded: false
          }
        });
        await client.query("COMMIT");
        return {
          strategy_recorded: true,
          variant_recorded: true,
          workflow_event_id: eventId,
          mq5_artifact_recorded: false
        };
      } catch (error) {
        await client.query("ROLLBACK");
        throw error;
      }
    }) : {
      strategy_recorded: false,
      variant_recorded: false,
      skipped: true,
      reason: "persist_db=false"
    };
    if (!persist_db) await writeLocalWorkingState();
    const alphaCatalogVector = persist_db
      && dbResult?.strategy_recorded
      && acceptedV1AlphaCatalogEligible({ parent_variant_id, duplicate_alpha_check })
      ? await persistAcceptedV1AlphaCatalogEntry({
        strategy_id,
        variant_id,
        parent_variant_id,
        strategy_name: strategy_name || strategy_id,
        strategy_family,
        backbone_name,
        rule_summary,
        logic_summary,
        backbone_rules,
        filters,
        alpha_signature: alphaSignature,
        duplicate_alpha_check,
        source_updated_at: nowIso()
      })
      : {
        status: "skipped",
        reason: !persist_db || !dbResult?.strategy_recorded
          ? "strategy_not_persisted"
          : parent_variant_id
            ? "not_v1"
            : "duplicate_gate_pass_not_confirmed"
      };

    return ok(
      {
        strategy_id,
        variant_id,
        metadata_path: metadataPath,
        working_source_path: sourceBody ? sourcePath : null,
        working_source_sha256: sourceHash || null,
        validation,
        db: dbResult,
        alpha_catalog_vector: alphaCatalogVector,
        note: "Candidate metadata and local working source recorded without creating a canonical mq5_source artifact."
      },
      [
        localArtifact(metadataPath),
        ...(sourceVerificationPath ? [localArtifact(sourceVerificationPath)] : [])
      ]
    );
  }
);

registerTool(
  "strategy.write_mq5",
  {
    strategy_id: z.string().min(1),
    variant_id: z.string().min(1),
    condition_id: z.string().optional(),
    parent_variant_id: z.string().optional(),
    source: z.string().min(1),
    variant_name: z.string().optional(),
    strategy_name: z.string().optional(),
    strategy_family: z.string().optional(),
    transferability_scope: z.string().optional(),
    transferability_rationale: z.string().optional(),
    intended_asset: z.string().optional(),
    intended_timeframe: z.string().optional(),
    rule_summary: z.string().optional(),
    logic_summary: z.string().optional(),
    backbone_name: z.string().optional(),
    backbone_narrative: z.string().optional(),
    backbone_rules: z.record(z.unknown()).optional(),
    backbone_tunables: z.record(z.unknown()).optional(),
    filters: z.array(z.record(z.unknown())).optional(),
    filter_rationale: z.string().optional(),
    parameter_manifest: z.record(z.unknown()).optional(),
    alpha_signature: z.record(z.unknown()).optional(),
    duplicate_alpha_check: z.record(z.unknown()).optional(),
    source_verification: z.record(z.unknown()),
    change_rationale: z.string().optional(),
    persist_db: z.boolean().default(true),
    allow_metricless_db_write: z.boolean().default(false),
    run_id: z.string().optional(),
    run_type: z.enum(["broad_characterization", "optimization", "forward_test", "final_reoptimization", "weekly_refresh", "manual_fixture"]).optional(),
    symbol: z.string().optional(),
    timeframe: z.string().optional(),
    from_date: z.string().optional(),
    to_date: z.string().optional(),
    model: z.string().optional(),
    metrics: z.record(z.unknown()).optional(),
    run_manifest: z.record(z.unknown()).optional(),
    window_label: z.string().optional()
  },
  async ({ strategy_id, variant_id, condition_id, parent_variant_id, source, variant_name, strategy_name, strategy_family, transferability_scope, transferability_rationale, intended_asset, intended_timeframe, rule_summary, logic_summary, backbone_name, backbone_narrative, backbone_rules, backbone_tunables, filters, filter_rationale, parameter_manifest, alpha_signature, duplicate_alpha_check, source_verification, change_rationale, persist_db, allow_metricless_db_write, run_id, run_type, symbol, timeframe, from_date, to_date, model, metrics, run_manifest, window_label }) => {
    if (condition_id) return writeConditionResult({ strategy_id,variant_id,condition_id,source,variant_name,strategy_name,strategy_family,
      intended_asset,intended_timeframe,rule_summary,logic_summary,backbone_name,backbone_narrative,backbone_rules,
      backbone_tunables,filters,filter_rationale,parameter_manifest,alpha_signature,source_verification,
      change_rationale,run_id,run_type,symbol,timeframe,from_date,to_date,model,metrics,run_manifest,window_label,persist_db });
    if (persist_db) {
      const protectedResults=await withDb(async client=>(await client.query("SELECT 1 FROM strategy_condition WHERE strategy_id=$1 AND result_selected LIMIT 1",[strategy_id])).rowCount);
      if (protectedResults) throw new Error("Canonical writes for an existing asset result require condition_id.");
    }
    const variantDir = join(localWorkRoot, "strategies", strategy_id, variant_id);
    const sourcePath = join(variantDir, "source.mq5");
    const metadataPath = join(variantDir, "metadata.json");
    const validation = validateMq5Source(source, {
      strategy_id,
      variant_id,
      strategy_name,
      strategy_family,
      intended_asset,
      intended_timeframe,
      rule_summary,
      backbone_name,
      backbone_narrative,
      backbone_rules,
      filters,
      filter_rationale,
      parameter_manifest
    });
    const sourceBody = source.endsWith("\n") ? source : `${source}\n`;
    const sourceHash = sha256Text(sourceBody);
    assertApprovedSourceVerification(sourceHash, source_verification, strategy_family, sourceBody);
    const sourceVerificationPath = join(localWorkRoot, "source_verifications", safeId(strategy_id), safeId(variant_id), `${sourceHash}.json`);
    if (!validation.ok) {
      return fail("Refusing to store canonical source that failed MQL5 rule/style validation.", {
        strategy_id,
        variant_id,
        validation
      });
    }
    if (persist_db && !allow_metricless_db_write && !hasCoreBacktestMetrics(metrics)) {
      return fail("Refusing to store strategy without core backtest metrics.", {
        strategy_id,
        variant_id,
        required_metrics: ["profit_factor", "trade_count"],
        supplied_metric_keys: metrics && typeof metrics === "object" ? Object.keys(metrics).sort() : []
      });
    }
    const sourceKey = `strategies/${safeId(strategy_id)}/${safeId(variant_id)}/source.mq5`;
    const brokerProfile = defaultBrokerProfile();
    const dataPolicy = defaultDataPolicy();
    const alphaSignature = normalizedStrategyAlphaSignature(alpha_signature, {
      strategy_family,
      intended_asset,
      intended_timeframe,
      backbone_name,
      rule_summary,
      filters
    });
    const existingMetadata = existsSync(metadataPath) ? readJson(metadataPath) : {};
    const effectiveParentVariantId = parent_variant_id || existingMetadata.parent_variant_id || null;
    const effectiveDuplicateAlphaCheck = hasObjectKeys(duplicate_alpha_check)
      ? plainObject(duplicate_alpha_check)
      : plainObject(existingMetadata.duplicate_alpha_check);

    writeText(sourcePath, sourceBody);
    writeJson(sourceVerificationPath, source_verification);
    const sourceUpload = await uploadBufferToCos({
      key: sourceKey,
      body: sourceBody,
      contentType: "text/plain; charset=utf-8",
      sha256: sourceHash
    });
    writeJson(metadataPath, {
      strategy_id,
      variant_id,
      parent_variant_id: effectiveParentVariantId,
      variant_name: variantDisplayName(variant_id, variant_name),
      strategy_name: strategy_name || strategy_id,
      strategy_family: strategy_family || "",
      transferability_scope: transferability_scope || "condition_specific",
      transferability_rationale: transferability_rationale || "",
      intended_asset: intended_asset || "",
      intended_timeframe: intended_timeframe || "",
      rule_summary: rule_summary || "",
      logic_summary: logic_summary || "",
      backbone_name: backbone_name || "",
      backbone_narrative: backbone_narrative || "",
      backbone_rules: backbone_rules || {},
      backbone_tunables: backbone_tunables || {},
      filters: filters || [],
      filter_rationale: filter_rationale || "",
      change_rationale: change_rationale || "",
      broker_profile: brokerProfile,
      data_policy: dataPolicy,
      time_source: "TimeTradeServer",
      parameter_manifest: parameter_manifest || {},
      alpha_signature: alphaSignature,
      duplicate_alpha_check: effectiveDuplicateAlphaCheck,
      validation,
      source_verification,
      source_verified_sha256: sourceHash,
      source_verified_at: source_verification.verified_at || null,
      mq5_path: sourcePath,
      mq5_sha256: sourceHash,
      mq5_cos_uri: sourceUpload.cos_uri,
      mq5_cos_key: sourceUpload.key,
      canonical_artifact: true,
      created_at: nowIso()
    });
    const dbResult = persist_db ? await withDb(async (client) => {
      await client.query("BEGIN");
      try {
        await dbWriteStrategyVariant(client, {
          strategy_id,
          variant_id,
          parent_variant_id,
          variant_name,
          strategy_name,
          strategy_family,
          transferability_scope,
          transferability_rationale,
          intended_asset,
          intended_timeframe,
          rule_summary,
          logic_summary,
          backbone_name,
          backbone_narrative,
          backbone_rules,
          backbone_tunables,
          filters,
          filter_rationale,
          parameter_manifest,
          alpha_signature: alphaSignature,
          duplicate_alpha_check: effectiveDuplicateAlphaCheck,
          change_rationale,
          broker_profile: brokerProfile,
          data_policy: dataPolicy,
          validation,
          source_verification,
          source_verified_sha256: sourceHash,
          source_verified_at: source_verification.verified_at || null,
          mq5_cos_uri: sourceUpload.cos_uri,
          mq5_sha256: sourceHash
        });
        const artifactId = await dbWriteArtifact(client, {
          artifact_id: idFromParts("artifact", ["mq5_source", strategy_id, variant_id, sourceHash]),
          strategy_id,
          variant_id,
          kind: "mq5_source",
          uri: sourceUpload.cos_uri,
          sha256: sourceHash,
          temporary: false
        });
        const eventId = await dbWriteWorkflowEvent(client, {
          event_id: idFromParts("event", ["strategy.write_mq5", strategy_id, variant_id, sourceHash]),
          strategy_id,
          variant_id,
          state: "strategy.write_mq5",
          status: "completed",
          payload_json: {
            mq5_cos_uri: sourceUpload.cos_uri,
            mq5_sha256: sourceHash,
            validation_ok: validation.ok,
            source_verification_approved: true,
            artifact_id: artifactId,
            metrics_recorded: Boolean(run_id && metrics)
          }
        });
        let metricSnapshotRecorded = false;
        if (run_id && metrics) {
          await dbWriteRunAndMetrics(client, {
            run_id,
            strategy_id,
            variant_id,
            run_type: run_type || "broad_characterization",
            symbol: symbol || intended_asset || "",
            timeframe: timeframe || intended_timeframe || "",
            from_date: from_date || "2020.01.01",
            to_date: to_date || todayPgDate(),
            model: model || "ohlc",
            status: "completed",
            failure_category: null,
            manifest_json: run_manifest || {},
            metrics,
            window_label: window_label || "full"
          });
          metricSnapshotRecorded = true;
        }
        await client.query("COMMIT");
        return {
          strategy_recorded: true,
          variant_recorded: true,
          artifact_id: artifactId,
          workflow_event_id: eventId,
          run_id_recorded: run_id || null,
          metric_snapshot_recorded: metricSnapshotRecorded
        };
      } catch (error) {
        await client.query("ROLLBACK");
        throw error;
      }
    }) : {
      strategy_recorded: false,
      variant_recorded: false,
      skipped: true,
      reason: "persist_db=false"
    };

    return ok(
      {
        strategy_id,
        variant_id,
        mq5_path: sourcePath,
        metadata_path: metadataPath,
        mq5_cos_uri: sourceUpload.cos_uri,
        mq5_cos_key: sourceUpload.key,
        mq5_sha256: sourceHash,
        validation,
        db: dbResult,
        note: ".mq5 is the only long-term strategy artifact."
      },
      [cosArtifact(sourceUpload), localArtifact(sourcePath), localArtifact(metadataPath), localArtifact(sourceVerificationPath)]
    );
  }
);

async function writeConditionResult(record) {
  if (!record.persist_db || !record.run_id || !hasCoreBacktestMetrics(record.metrics)) throw new Error("Final condition storage requires persisted run metrics.");
  const body = record.source.endsWith("\n") ? record.source : `${record.source}\n`;
  const hash = sha256Text(body);
  assertApprovedSourceVerification(hash, record.source_verification, record.strategy_family, body);
  const validation = validateMq5Source(body,record);
  if (!validation.ok) return fail("Final condition source failed validation.", { validation });
  return withDbTransaction(async client => {
    const parent=await client.query("SELECT strategy_id,research_stopped,current_status FROM strategy WHERE strategy_id=$1 FOR UPDATE", [record.strategy_id]);
    if (!parent.rowCount || parent.rows[0].research_stopped || parent.rows[0].current_status==='retired') throw new Error("Research stopped by operator.");
    const condition = await resolveResultCondition(client,{ ...record, required:true });
    const testedRun=await client.query("SELECT * FROM run WHERE run_id=$1",[record.run_id]);
    const actual=testedRun.rows[0];
    if (!actual || actual.strategy_id!==record.strategy_id || actual.variant_id!==record.variant_id
      || actual.symbol!==condition.asset || actual.timeframe!==condition.timeframe || actual.status!=="completed") {
      throw new Error("Final evidence run does not belong to the exact condition.");
    }
    if (!["forward_passed","stored_for_review"].includes(condition.status)) throw new Error("Final result requires forward-passed evidence.");
    if (condition.result_selected && condition.final_mq5_sha256 && condition.final_mq5_sha256 !== hash) {
      throw new Error("A selected result cannot be overwritten; retain its approved revision.");
    }
    const other = await client.query("SELECT condition_id FROM strategy_condition WHERE strategy_id=$1 AND asset=$2 AND result_selected AND condition_id<>$3",[record.strategy_id,condition.asset,condition.condition_id]);
    if (other.rowCount) throw new Error("This asset already has a selected result; explicit replacement review is required.");
    const paths = conditionArtifactPaths(localWorkRoot,record.strategy_id,record.variant_id,record.condition_id,hash);
    if (existsSync(paths.source) && sha256Text(readFileSync(paths.source,"utf8")) !== hash) throw new Error("Immutable result source is corrupt.");
    writeText(paths.source,body);
    const upload = await uploadBufferToCos({ key:paths.key, body,contentType:"text/plain; charset=utf-8",sha256:hash });
    const metadata = { ...record,source:undefined,source_verification:record.source_verification,source_verified_sha256:hash,
      mq5_sha256:hash,mq5_cos_uri:upload.cos_uri,mq5_path:paths.source,canonical_artifact:true,validation };
    writeJson(paths.metadata,metadata);
    const artifactId = await dbWriteArtifact(client,{ artifact_id:idFromParts("artifact",["mq5_source",record.condition_id,hash]),
      strategy_id:record.strategy_id,variant_id:record.variant_id,run_id:record.run_id,kind:"mq5_source",uri:upload.cos_uri,sha256:hash });
    await dbWriteRunAndMetrics(client,{ ...record,run_type:"final_reoptimization",status:"completed",failure_category:null,
      manifest_json:{ ...record.run_manifest,condition_id:record.condition_id,source_sha256:hash },window_label:"final_reoptimization" });
    await client.query(`UPDATE strategy_condition SET final_mq5_cos_uri=$2,final_mq5_sha256=$3,
      result_source_verification_json=$4::jsonb,result_metadata_json=$5::jsonb WHERE condition_id=$1`,
      [record.condition_id,upload.cos_uri,hash,jsonb(record.source_verification),jsonb(metadata)]);
    await dbWriteWorkflowEvent(client,{ event_id:idFromParts("event",["strategy.write_mq5",record.condition_id,hash]),
      strategy_id:record.strategy_id,variant_id:record.variant_id,state:"strategy.write_mq5",status:"completed",
      payload_json:{ condition_id:record.condition_id,mq5_cos_uri:upload.cos_uri,mq5_sha256:hash,artifact_id:artifactId,source_verification_approved:true,metrics_recorded:true } });
    return ok({ strategy_id:record.strategy_id,variant_id:record.variant_id,condition_id:record.condition_id,
      mq5_path:paths.source,metadata_path:paths.metadata,mq5_cos_uri:upload.cos_uri,mq5_cos_key:upload.key,mq5_sha256:hash,validation,
      db:{ strategy_recorded:true,variant_recorded:true,artifact_id:artifactId,metric_snapshot_recorded:true,run_id_recorded:record.run_id } },
      [cosArtifact(upload),localArtifact(paths.source),localArtifact(paths.metadata)]);
  });
}

registerTool("strategy.assert_research_allowed",{strategy_id:z.string().min(1),asset:z.string().min(1)},async ({strategy_id,asset})=>{
  const value=await withDb(async client=>(await client.query(`SELECT s.research_stopped,s.current_status,
    EXISTS(SELECT 1 FROM strategy_condition c WHERE c.strategy_id=s.strategy_id AND c.asset=$2 AND c.result_selected) AS selected
    FROM strategy s WHERE s.strategy_id=$1`,[strategy_id,asset.toUpperCase()])).rows[0]);
  if (!value) throw new Error("Research strategy is not available.");
  return ok({allowed:!value.research_stopped && value.current_status!=="retired" && !value.selected,
    reason:value.research_stopped || value.current_status==="retired" ? "operator_stop" : value.selected ? "selected_asset_preserved" : null});
});

registerTool("strategy.block_condition_research",{condition_id:z.string().min(1),reason:z.string().min(1)},async ({condition_id,reason})=>{
  return withDbTransaction(async client=>{
    const rows=await client.query("UPDATE strategy_condition SET research_blocked_reason=$2 WHERE condition_id=$1 RETURNING strategy_id,variant_id",[condition_id,reason]);
    if (!rows.rowCount) throw new Error("Unknown condition.");
    await dbWriteWorkflowEvent(client,{event_id:idFromParts("event",["research_block",condition_id,reason]),...rows.rows[0],
      state:"strategy.research_source_blocked",status:"failed",payload_json:{condition_id,reason,technical:true}});
    return ok({condition_id,blocked:true,reason});
  });
});

registerTool("strategy.prepare_legacy_asset_recovery", {
  strategy_id:z.string().min(1),condition_id:z.string().min(1),variant_id:z.string().min(1),
  next_variant_id:z.string().min(1),source_sha256:z.string().min(1)
}, async ({strategy_id,condition_id,variant_id,next_variant_id,source_sha256}) => withDbTransaction(async client => {
  const condition=(await client.query(`SELECT c.*,s.current_status,s.research_stopped,
    EXISTS(SELECT 1 FROM strategy_condition selected WHERE selected.strategy_id=c.strategy_id AND selected.asset=c.asset AND selected.result_selected) AS asset_result_selected,
    EXISTS(SELECT 1 FROM workflow_event e WHERE e.variant_id=c.variant_id AND e.state='strategy.stranded_asset_recovery') AS legacy_recovery_attempted
    FROM strategy_condition c JOIN strategy s USING(strategy_id)
    WHERE c.condition_id=$1 AND c.strategy_id=$2 FOR UPDATE OF c,s`,[condition_id,strategy_id])).rows[0];
  if (condition?.variant_id===next_variant_id) {
    const prior=(await client.query(`SELECT 1 FROM workflow_event WHERE strategy_id=$1 AND variant_id=$2
      AND state='strategy.legacy_asset_recovery_prepared' AND payload_json->>'condition_id'=$3 AND payload_json->>'next_variant_id'=$4`,
      [strategy_id,variant_id,condition_id,next_variant_id])).rowCount;
    if (prior) return ok({resume_completion:true,condition});
  }
  if (condition?.variant_id!==variant_id) throw new Error("Legacy recovery requires the unchanged forward-passed condition.");
  assertLegacyAssetRecoveryEligible(condition);
  if (next_variant_id===variant_id || !next_variant_id.startsWith(`${strategy_id}-V`) || !/^\d+$/.test(next_variant_id.slice(strategy_id.length+2))) throw new Error("Recovery requires a separate child variant identity.");
  const dir=join(localWorkRoot,"strategies",strategy_id,variant_id);
  const files=legacyRecoverySourceFiles(dir,existsSync);
  const source=readFileSync(files.source,"utf8");
  if (sha256Text(source)!==source_sha256) throw new Error("Recovery source changed after it was queued; review the new revision.");
  const eventId=idFromParts("event",["legacy_asset_recovery",condition_id,next_variant_id]);
  await dbWriteWorkflowEvent(client,{event_id:eventId,strategy_id,variant_id,
    state:"strategy.legacy_asset_recovery_prepared",status:"completed",
    payload_json:{condition_id,next_variant_id,source_sha256,previous_condition:condition,
      policy:"Fresh child source approval and all research gates; preserve historical run evidence."}});
  return ok({condition,metadata:readJson(files.metadata),source_path:artifactPath(files.source),source_sha256});
}));

registerTool("strategy.complete_legacy_asset_recovery", {
  strategy_id:z.string().min(1),condition_id:z.string().min(1),variant_id:z.string().min(1),parent_variant_id:z.string().min(1)
}, async ({strategy_id,condition_id,variant_id,parent_variant_id}) => withDbTransaction(async client => {
  const row=(await client.query(`SELECT c.*,s.research_stopped,s.current_status,v.research_metadata_json,v.research_source_sha256,
    EXISTS(SELECT 1 FROM strategy_condition selected WHERE selected.strategy_id=c.strategy_id AND selected.asset=c.asset AND selected.result_selected) AS asset_result_selected
    FROM strategy_condition c JOIN strategy s USING(strategy_id) JOIN strategy_variant v ON v.variant_id=c.variant_id
    WHERE c.condition_id=$1 AND c.strategy_id=$2 AND c.variant_id=$3 AND v.parent_variant_id=$4 FOR UPDATE OF c,s`,
    [condition_id,strategy_id,variant_id,parent_variant_id])).rows[0];
  if (!row || row.research_stopped || row.current_status==='retired' || row.asset_result_selected) throw new Error("Recovery condition is no longer eligible.");
  const prepared=(await client.query(`SELECT 1 FROM workflow_event WHERE strategy_id=$1 AND variant_id=$2
    AND state='strategy.legacy_asset_recovery_prepared' AND payload_json->>'condition_id'=$3 AND payload_json->>'next_variant_id'=$4`,
    [strategy_id,parent_variant_id,condition_id,variant_id])).rowCount;
  const measured=(await client.query(`SELECT 1 FROM run WHERE variant_id=$1 AND symbol=$2 AND timeframe=$3 AND run_type='broad_characterization' AND status='completed' LIMIT 1`,[variant_id,row.asset,row.timeframe])).rowCount;
  if (!prepared || !measured || !['broad_approved','rejected'].includes(row.status)) throw new Error("Recovery requires fresh measured broad evidence for its prepared child revision.");
  const source=readFileSync(frozenResearchPaths(localWorkRoot,strategy_id,variant_id).source,"utf8");
  const metadata=row.research_metadata_json;
  assertApprovedSourceVerification(sha256Text(source),metadata.source_verification,metadata.strategy_family,source);
  if (sha256Text(source)!==row.research_source_sha256) throw new Error("Recovery source does not match its measured revision.");
  await client.query("UPDATE strategy_condition SET research_blocked_reason=NULL WHERE condition_id=$1",[condition_id]);
  await dbWriteWorkflowEvent(client,{event_id:idFromParts("event",["legacy_asset_recovery_completed",condition_id,variant_id]),strategy_id,variant_id,
    state:"strategy.legacy_asset_recovery",status:"completed",payload_json:{condition_id,parent_variant_id,source_sha256:row.research_source_sha256,broad_outcome:row.status,previous_evidence_preserved:true}});
  return ok({condition_id,variant_id,broad_outcome:row.status,research_released:row.status==='broad_approved'});
}));

registerTool("strategy.restore_research_source", {
  strategy_id:z.string().min(1),variant_id:z.string().min(1),expected_source_sha256:z.string().optional()
}, async ({strategy_id,variant_id,expected_source_sha256}) => {
  const variant=await withDb(async client=>(await client.query(`SELECT v.*,s.research_stopped,s.current_status,
    EXISTS(SELECT 1 FROM strategy_condition c WHERE c.strategy_id=s.strategy_id AND c.result_selected) AS has_selected_results
    FROM strategy_variant v JOIN strategy s USING(strategy_id) WHERE v.strategy_id=$1 AND v.variant_id=$2`,[strategy_id,variant_id])).rows[0]);
  if (!variant) throw new Error("Research variant is not available.");
  if (variant.research_stopped || variant.current_status==='retired') throw new Error("Research stopped by operator.");
  if (!variant.research_source_sha256 && variant.has_selected_results) throw new Error("Original research provenance must be recovered before resuming sibling assets.");
  const expected=variant.research_source_sha256 || variant.source_verified_sha256;
  if (!expected || (expected_source_sha256 && expected_source_sha256!==expected)) throw new Error("Research source provenance is missing or conflicting.");
  const frozen=frozenResearchPaths(localWorkRoot,strategy_id,variant_id);
  const dir=join(localWorkRoot,"strategies",strategy_id,variant_id);
  const existing=existsSync(frozen.source) ? readFileSync(frozen.source,"utf8")
    : existsSync(join(dir,"source.mq5")) ? readFileSync(join(dir,"source.mq5"),"utf8") : "";
  const source=sha256Text(existing)===expected ? existing : variant.research_source_cos_uri ? await downloadTextFromCosUri(variant.research_source_cos_uri) : "";
  if (!source || sha256Text(source)!==expected) throw new Error("The verified research baseline cannot be recovered; final sibling artifacts cannot replace it.");
  const metadata=existsSync(frozen.metadata) ? readJson(frozen.metadata)
    : hasObjectKeys(variant.research_metadata_json) ? variant.research_metadata_json
    : readOptionalJson(join(dir,"metadata.json"),{});
  assertApprovedSourceVerification(expected,metadata.source_verification,metadata.strategy_family,source);
  freezeResearchSource(localWorkRoot,strategy_id,variant_id,source,{...metadata,source_verified_sha256:expected});
  if (!variant.research_source_sha256 || !variant.research_source_cos_uri) {
    const upload=await uploadBufferToCos({key:`research_sources/${safeId(strategy_id)}/${safeId(variant_id)}/${expected}/source.mq5`,body:source,contentType:"text/plain; charset=utf-8",sha256:expected});
    await withDbTransaction(async client=>{
      await client.query("UPDATE strategy_variant SET research_source_sha256=$2,research_source_cos_uri=$3,research_metadata_json=$4::jsonb WHERE variant_id=$1 AND (research_source_sha256 IS NULL OR research_source_sha256=$2)",[variant_id,expected,upload.cos_uri,jsonb(metadata)]);
      await client.query("UPDATE strategy_condition SET research_source_sha256=COALESCE(research_source_sha256,$2) WHERE variant_id=$1 AND NOT result_selected",[variant_id,expected]);
    });
  }
  return ok({source_path:artifactPath(frozen.source),metadata_path:artifactPath(frozen.metadata),source_sha256:expected});
});

registerTool("strategy.get_asset_result", {
  strategy_id:z.string().min(1),variant_id:z.string().optional(),condition_id:z.string().optional(),
  hydrate_source:z.boolean().default(false)
}, async ({strategy_id,variant_id,condition_id,hydrate_source}) => {
  const value = await withDb(async client => {
    const rows = await client.query(`SELECT c.*,s.strategy_family,s.name AS strategy_name FROM strategy_condition c
      JOIN strategy s ON s.strategy_id=c.strategy_id WHERE c.strategy_id=$1 AND c.result_selected
      AND ($2::text IS NULL OR c.variant_id=$2) AND ($3::text IS NULL OR c.condition_id=$3)`,
      [strategy_id,variant_id || null,condition_id || null]);
    if (rows.rowCount!==1) throw new Error("An exact condition_id is required to resolve the selected asset result.");
    return rows.rows[0];
  });
  if (!value) throw new Error("PostgreSQL is required to resolve an asset result.");
  const paths = conditionArtifactPaths(localWorkRoot,strategy_id,value.variant_id,value.condition_id,value.final_mq5_sha256);
  if (hydrate_source) {
    const source = existsSync(paths.source) ? readFileSync(paths.source,"utf8") : await downloadTextFromCosUri(value.final_mq5_cos_uri);
    if (sha256Text(source)!==value.final_mq5_sha256) throw new Error("Selected asset artifact does not match its approved source hash.");
    // Monitoring an already approved result retains its existing approval contract.
    // New research and final writes still pass the current semantic persistence gate.
    if (value.result_source_verification_json?.approved!==true || value.result_source_verification_json.source_sha256!==value.final_mq5_sha256) throw new Error("Stored result approval hash does not match its source.");
    const assurance=sourceReadinessAssurance({mq5Sha256:value.final_mq5_sha256,
      sourceVerification:value.result_source_verification_json,sourceVerifiedSha256:value.final_mq5_sha256,
      sourceVerifiedAt:value.result_source_verification_json?.verified_at || value.result_metadata_json?.source_verified_at,
      validation:{...value.result_metadata_json?.validation,
        ...(value.result_source_verification_json?.method==="operator_attestation" ? {source_readiness_attestation:value.result_source_verification_json} : {})}});
    if (!assurance.ready) throw new Error("Stored result approval does not match its exact source revision.");
    writeText(paths.source,source);
    if (!existsSync(paths.metadata)) writeJson(paths.metadata,{ ...value.result_metadata_json,strategy_id,variant_id:value.variant_id,
      condition_id:value.condition_id,strategy_name:value.strategy_name,strategy_family:value.strategy_family,
      intended_asset:value.asset,intended_timeframe:value.timeframe,source_verification:value.result_source_verification_json,
      source_verified_sha256:value.final_mq5_sha256,mq5_sha256:value.final_mq5_sha256,mq5_cos_uri:value.final_mq5_cos_uri });
  }
  return ok({ ...value,source_path:artifactPath(paths.source),metadata_path:artifactPath(paths.metadata),source_sha256:value.final_mq5_sha256 });
});

function portfolioStrategyIdFrom(seed, portfolioName) {
  const name = safeId(portfolioName || "portfolio_ea").toUpperCase().slice(0, 42);
  return `PORTFOLIO-${name}-${sha256Text(seed).slice(0, 8).toUpperCase()}`;
}

function portfolioVariantIdFrom(strategyId) {
  return `${safeId(strategyId)}_V1`;
}

function cleanMq5Comment(value, fallback) {
  const text = String(value || fallback || "").replace(/\s+/g, "").trim();
  return (text || String(fallback || "Strategy")).slice(0, 31);
}

async function resolvePortfolioComponents(client, requestedComponents, { preserveSingleSource = false } = {}) {
  const resolved = [];
  const seenComponents = new Set();
  for (const [index, requested] of requestedComponents.entries()) {
    const strategyId = String(requested.strategy_id || "").trim();
    const variantId = String(requested.variant_id || "").trim();
    if (!strategyId) throw new Error(`components[${index}].strategy_id is required.`);
    const conditionId=String(requested.condition_id || requested.component_condition_id || "").trim();
    const selected=await client.query(`SELECT c.*,s.name AS strategy_name,s.strategy_family,
      s.hypothesis AS source_hypothesis,s.logic_summary AS source_logic_summary,s.rule_summary AS source_rule_summary,
      v.research_metadata_json AS variant_metadata
      FROM strategy_condition c JOIN strategy s USING(strategy_id)
      LEFT JOIN strategy_variant v ON v.variant_id=c.variant_id AND v.strategy_id=c.strategy_id
      WHERE c.strategy_id=$1 AND c.result_selected AND ($2::text IS NULL OR c.variant_id=$2)
      AND ($3::text IS NULL OR c.condition_id=$3)`,[strategyId,variantId || null,conditionId || null]);
    if (selected.rowCount>1 || (conditionId && selected.rowCount!==1)) throw new Error("Portfolio components require an exact condition_id.");
    const exact=selected.rows[0];
    const componentKey = `${strategyId}\u0000${exact?.condition_id || variantId}`;
    if (seenComponents.has(componentKey)) throw new Error(`Duplicate portfolio component: ${strategyId}${variantId ? `/${variantId}` : ""}.`);
    seenComponents.add(componentKey);
    if (exact) {
      if (preserveSingleSource && String(exact.strategy_family).toLowerCase() === "portfolio_ea") throw new Error("Nested portfolio EAs are not supported.");
      if (["retired","rejected"].includes(exact.result_status)) throw new Error("The selected asset result is not portfolio eligible.");
      const source=await downloadTextFromCosUri(exact.final_mq5_cos_uri);
      if (sha256Text(source)!==exact.final_mq5_sha256) throw new Error("Portfolio component source differs from its approved result.");
      const defaultRisk=sourceRiskFraction(source,sourceRiskStopFraction(source,0.01));
      const riskPercent=Number(requested.risk_percent ?? requested.riskPercent ?? (Number(requested.risk_stop_fraction ?? requested.risk_fraction) * 100)) || defaultRisk*100;
      resolved.push({strategy_id:strategyId,variant_id:exact.variant_id,condition_id:exact.condition_id,
        strategy_name:exact.strategy_name,current_status:exact.result_status,symbol:exact.asset,timeframe:exact.timeframe,
        risk_percent:riskPercent,stop_loss_percent:sourceStopLossFraction(source,defaultRisk)*100,risk_stop_fraction:riskPercent/100,
        strategy_comment:cleanMq5Comment(requested.strategy_comment,exact.strategy_name),enabled:requested.enabled!==false,
        source,source_cos_uri:exact.final_mq5_cos_uri,source_sha256:exact.final_mq5_sha256,
        ...(preserveSingleSource ? {descriptions:selectedStrategyDescriptions({hypothesis:exact.source_hypothesis,
          logicSummary:exact.source_logic_summary,ruleSummary:exact.source_rule_summary,
          resultMetadata:exact.result_metadata_json || {},variantMetadata:exact.variant_metadata || {}})} : {})});
      continue;
    }
    const result = await client.query(
      `
        SELECT
          s.strategy_id,
          s.name AS strategy_name,
          s.current_status,
          s.strategy_family,
          s.hypothesis AS source_hypothesis,
          s.logic_summary AS source_logic_summary,
          s.rule_summary AS source_rule_summary,
          sv.research_metadata_json AS variant_metadata,
          lc.result_metadata_json AS result_metadata,
          lc.final_mq5_sha256 AS result_source_sha256,
          COALESCE(NULLIF(sv.variant_id, ''), NULLIF(s.current_variant_id, '')) AS variant_id,
          sv.variant_id AS resolved_variant_id,
          COALESCE(NULLIF(sv.strategy_name, ''), NULLIF(s.name, ''), s.strategy_id) AS variant_strategy_name,
          COALESCE(NULLIF(lc.asset, ''), NULLIF(sv.intended_asset, ''), '') AS symbol,
          COALESCE(NULLIF(lc.timeframe, ''), NULLIF(sv.intended_timeframe, ''), '') AS timeframe,
          COALESCE(NULLIF(sv.mq5_cos_uri, ''), NULLIF(source_artifact.uri, '')) AS mq5_cos_uri,
          sv.mq5_sha256
        FROM strategy s
        LEFT JOIN LATERAL (
          SELECT v.*
          FROM strategy_variant v
          WHERE v.strategy_id = s.strategy_id
            AND ($2::text IS NULL OR v.variant_id = $2::text)
          ORDER BY (v.variant_id = s.current_variant_id) DESC NULLS LAST, v.created_at DESC
          LIMIT 1
        ) sv ON true
        LEFT JOIN LATERAL (
          SELECT sc.*
          FROM strategy_condition sc
          WHERE sc.strategy_id = s.strategy_id
            AND (sv.variant_id IS NULL OR sc.variant_id = sv.variant_id OR sc.variant_id IS NULL)
          ORDER BY (sc.variant_id = sv.variant_id) DESC NULLS LAST, sc.updated_at DESC
          LIMIT 1
        ) lc ON true
        LEFT JOIN LATERAL (
          SELECT a.*
          FROM artifact a
          WHERE a.strategy_id = s.strategy_id
            AND (sv.variant_id IS NULL OR a.variant_id = sv.variant_id)
            AND a.kind = 'mq5_source'
          ORDER BY a.created_at DESC
          LIMIT 1
        ) source_artifact ON true
        WHERE s.strategy_id = $1
        LIMIT 1
      `,
      [strategyId, variantId || null]
    );
    const row = result.rows[0];
    if (!row) throw new Error(`Strategy not found: ${strategyId}`);
    if (!row.variant_id) throw new Error(`Strategy has no variant: ${strategyId}`);
    if (preserveSingleSource && !row.resolved_variant_id) throw new Error("The exact selected strategy version is unavailable.");
    if (preserveSingleSource && variantId && row.variant_id !== variantId) throw new Error("The exact selected strategy version is unavailable.");
    if (preserveSingleSource && (!row.symbol || !row.timeframe)) throw new Error("The selected strategy version requires an exact symbol and timeframe.");
    if (!row.mq5_cos_uri) throw new Error(`Strategy has no canonical mq5_source artifact: ${strategyId}`);
    if (String(row.strategy_family || "").toLowerCase() === "portfolio_ea") {
      throw new Error(`Nested portfolio EAs are not supported: ${strategyId}`);
    }
    if (["retired", "rejected", "candidate"].includes(String(row.current_status || "").toLowerCase())) {
      throw new Error(`Strategy is not portfolio-visible: ${strategyId} status=${row.current_status}`);
    }
    const source = await downloadTextFromCosUri(row.mq5_cos_uri);
    if (preserveSingleSource && (!row.mq5_sha256 || sha256Text(source) !== row.mq5_sha256)) throw new Error("Single-strategy source does not match the selected version's canonical source hash.");
    const defaultRisk = sourceRiskFraction(source, sourceRiskStopFraction(source, 0.01));
    const defaultStopLoss = sourceStopLossFraction(source, defaultRisk);
    const requestedRiskPercent = Number(requested.risk_percent ?? requested.riskPercent);
    const requestedRiskFraction = Number(requested.risk_stop_fraction ?? requested.risk_fraction);
    const riskPercent = Number.isFinite(requestedRiskPercent) && requestedRiskPercent > 0
      ? requestedRiskPercent
      : Number.isFinite(requestedRiskFraction) && requestedRiskFraction > 0
        ? requestedRiskFraction * 100.0
        : defaultRisk * 100.0;
    resolved.push({
      strategy_id: row.strategy_id,
      variant_id: row.variant_id,
      strategy_name: row.strategy_name || row.variant_strategy_name || row.strategy_id,
      current_status: row.current_status,
      symbol: row.symbol || "BTCUSD",
      timeframe: row.timeframe || "M5",
      risk_percent: riskPercent,
      stop_loss_percent: defaultStopLoss * 100.0,
      risk_stop_fraction: riskPercent / 100.0,
      strategy_comment: cleanMq5Comment(requested.strategy_comment, row.strategy_name || row.strategy_id),
      enabled: requested.enabled === undefined ? true : Boolean(requested.enabled),
      source,
      source_cos_uri: row.mq5_cos_uri,
      source_sha256: row.mq5_sha256 || sha256Text(source),
      ...(preserveSingleSource ? {descriptions:selectedStrategyDescriptions({hypothesis:row.source_hypothesis,
        logicSummary:row.source_logic_summary,ruleSummary:row.source_rule_summary,
        resultMetadata:row.result_source_sha256 === row.mq5_sha256 ? row.result_metadata || {} : {},
        variantMetadata:row.variant_metadata || {}})} : {})
    });
  }
  return resolved;
}

registerTool(
  "portfolio.rebalance_action_status",
  {
    action_id: z.string().min(1)
  },
  async ({ action_id }) => {
    const action = await withDb(async (client) => (
      portfolioRebalanceActionFromEvent(await dbPortfolioRebalanceAction(client, action_id))
    ));
    if (!action) return fail(`Portfolio rebalance action was not found: ${action_id}.`);
    return ok({ action });
  }
);

registerTool(
  "portfolio.finalize_rebalance_action",
  {
    action_id: z.string().min(1),
    status: z.enum(["failed", "cancelled"]),
    error: z.string().min(1),
    completed_at: z.string().optional()
  },
  async ({ action_id, status, error, completed_at }) => {
    const action = await withDbTransaction(async (client) => dbFinalizePortfolioRebalanceFailure(client, {
      actionId: action_id,
      status,
      error,
      completedAt: completed_at || nowIso()
    }));
    if (!action) return fail("POSTGRES_DSN is required to finalize a portfolio rebalance action.");
    return ok({ action });
  }
);

registerTool(
  "portfolio.write_ea",
  {
    action_id: z.string().optional(),
    operation: z.enum(["create", "rebalance"]).default("create"),
    portfolio_name: z.string().min(1),
    strategy_id: z.string().optional(),
    variant_id: z.string().optional(),
    magic_number: z.number().int().positive().optional(),
    magic_number_explicit: z.boolean().optional(),
    components: z.array(z.object({
      strategy_id: z.string().min(1),
      condition_id:z.string().optional().nullable(),
      variant_id: z.string().optional().nullable(),
      risk_percent: z.number().positive().optional().nullable(),
      riskPercent: z.number().positive().optional().nullable(),
      risk_fraction: z.number().positive().optional().nullable(),
      risk_stop_fraction: z.number().positive().optional().nullable(),
      strategy_comment: z.string().optional().nullable(),
      enabled: z.boolean().optional()
    })).min(1),
    persist_db: z.boolean().default(true),
    generated_at: z.string().optional(),
    expected_source_sha256: z.string().optional(),
    compile_diagnostics: z.record(z.unknown()).optional(),
    rebalance_context: z.record(z.unknown()).optional()
  },
  async ({ action_id, operation, portfolio_name, strategy_id, variant_id, magic_number: requestedMagicNumber, magic_number_explicit, components, persist_db, generated_at, expected_source_sha256, compile_diagnostics, rebalance_context }) => {
    const magic_number = requestedMagicNumber ?? 4321;
    if (operation === "rebalance" && (!strategy_id || !variant_id)) {
      throw new Error("Portfolio rebalance requires strategy_id and a new target variant_id.");
    }
    if (operation === "rebalance" && !action_id) {
      throw new Error("Portfolio rebalance requires an action_id for durable lifecycle tracking.");
    }
    const actionSeed = action_id || `${portfolio_name}:${JSON.stringify(components)}`;
    const portfolioStrategyId = strategy_id || portfolioStrategyIdFrom(actionSeed, portfolio_name);
    const portfolioVariantId = variant_id || portfolioVariantIdFrom(portfolioStrategyId);
    const rebalanceContext = plainObject(rebalance_context);
    const previousVariantId = String(rebalanceContext.previous_variant_id || "").trim() || null;
    if (operation === "rebalance" && !previousVariantId) {
      throw new Error("Portfolio rebalance requires rebalance_context.previous_variant_id.");
    }
    if (operation === "rebalance" && portfolioVariantId === previousVariantId) {
      throw new Error("Portfolio rebalance target variant must differ from the previous variant.");
    }
    if (persist_db && (compile_diagnostics?.ok !== true || compile_diagnostics?.skipped === true)) {
      throw new Error(operation === "rebalance"
        ? "Portfolio rebalance activation requires successful MT5 compile diagnostics."
        : "Portfolio activation requires successful MT5 compile diagnostics.");
    }
    const expectedSourceSha256 = String(expected_source_sha256 || "").trim().toLowerCase() || null;
    if (persist_db && !/^[a-f0-9]{64}$/.test(expectedSourceSha256 || "")) {
      throw new Error("Portfolio activation requires the compiled source hash.");
    }
    const generatedAt = String(generated_at || "").trim() || nowIso();
    const templatePath = join(workspaceRoot, "templates", "mql5", "tiro_portfolio_ea_template.mq5");
    const brokerProfile = defaultBrokerProfile();
    const dataPolicy = defaultDataPolicy();
    const result = await withDb(async (client) => {
      const preserveSingleSource = operation === "create" && components.length === 1;
      const resolved = await resolvePortfolioComponents(client, components, { preserveSingleSource });
      const product = buildPortfolioEaProduct({
        operation,
        templatePath,
        portfolioName: portfolio_name,
        portfolioStrategyId,
        portfolioVariantId,
        generatedAt,
        magicNumber: magic_number,
        components: resolved,
        requestedComponents: components,
        magicNumberOverride: magic_number_explicit === false ? undefined : requestedMagicNumber
      });
      const resolvedComponents = product.components;
      const { source, attach_chart: attachChart, execution } = product;
      const productMetadata = { execution, attach_chart: attachChart,
        ...(preserveSingleSource ? { source_defaults: product.source_defaults, original_source_sha256: product.original_source_sha256,
          trade_validation: product.trade_validation } : {}) };
      const executionMagic = preserveSingleSource ? product.source_defaults.magic_number : magic_number;
      const sourceBody = source.endsWith("\n") ? source : `${source}\n`;
      const sourceHash = sha256Text(sourceBody);
      if (expectedSourceSha256 && expectedSourceSha256 !== sourceHash.toLowerCase()) {
        throw new Error(`Rendered portfolio source changed after compilation: expected ${expectedSourceSha256}, received ${sourceHash}.`);
      }
      const sourceReadinessAttestation = buildSourceReadinessAttestation({
        sourceSha256: sourceHash,
        method: "portfolio_generator_attestation",
        attestedBy: "tiro_portfolio_generator",
        origin: operation === "rebalance" ? "portfolio.write_ea.rebalance" : "portfolio.write_ea"
      });
      const variantDir = join(localWorkRoot, "strategies", portfolioStrategyId, portfolioVariantId);
      const sourcePath = join(variantDir, "source.mq5");
      const metadataPath = join(variantDir, "metadata.json");
      writeText(sourcePath, sourceBody);
      writeJson(metadataPath, {
        strategy_id: portfolioStrategyId,
        variant_id: portfolioVariantId,
        portfolio_name,
        strategy_family: "portfolio_ea",
        magic_number: executionMagic,
        ...productMetadata,
        intended_asset: attachChart.symbol,
        intended_timeframe: attachChart.timeframe,
        ...(preserveSingleSource ? product.descriptions : {}),
        generated_at: generatedAt,
        component_count: resolvedComponents.length,
        components: resolvedComponents.map(({ source, ...component }) => component),
        operation,
        rebalance_context: operation === "rebalance" ? rebalanceContext : null,
        compile_diagnostics: compile_diagnostics || {},
        source_readiness_attestation: sourceReadinessAttestation,
        mq5_path: sourcePath,
        mq5_sha256: sourceHash
      });
      if (!persist_db) {
        return {
          strategy_id: portfolioStrategyId,
          variant_id: portfolioVariantId,
          mq5_path: sourcePath,
          metadata_path: metadataPath,
          mq5_sha256: sourceHash,
          generated_at: generatedAt,
          component_count: resolvedComponents.length,
          ...productMetadata,
          operation,
          persisted: false
        };
      }

      const sourceKey = operation === "rebalance"
        ? `strategies/${safeId(portfolioStrategyId)}/${safeId(portfolioVariantId)}/source-${sourceHash}.mq5`
        : `strategies/${safeId(portfolioStrategyId)}/${safeId(portfolioVariantId)}/source.mq5`;
      const sourceUpload = await uploadBufferToCos({
        key: sourceKey,
        body: sourceBody,
        contentType: "text/plain; charset=utf-8",
        sha256: sourceHash
      });
      const uniqueName = await resolveUniqueStrategyName(client, portfolioStrategyId, portfolio_name);
      await client.query("BEGIN");
      try {
        await lockPortfolioRebalanceMembership(client);
        await assertPortfolioNotDeleted(client, portfolioStrategyId);
        const rebalanceActionEvent = operation === "rebalance"
          ? await dbPortfolioRebalanceAction(client, action_id, { forUpdate: true })
          : null;
        if (operation === "rebalance" && !rebalanceActionEvent) {
          throw new Error(`Portfolio rebalance action was not found: ${action_id}.`);
        }
        if (operation === "rebalance" && rebalanceActionEvent.status !== "started") {
          throw new Error(`Portfolio rebalance action is already terminal: ${action_id} status=${rebalanceActionEvent.status}.`);
        }
        if (operation === "rebalance") {
          const canonicalPortfolio = await client.query(
            `
              SELECT current_variant_id
              FROM strategy
              WHERE strategy_id = $1
              FOR UPDATE
            `,
            [portfolioStrategyId]
          );
          if (!canonicalPortfolio.rows[0]) {
            throw new Error(`Portfolio strategy no longer exists: ${portfolioStrategyId}.`);
          }
          if (canonicalPortfolio.rows[0].current_variant_id !== previousVariantId) {
            throw new Error(
              `Portfolio canonical variant changed after rebalance was queued: expected ${previousVariantId}, `
              + `received ${canonicalPortfolio.rows[0].current_variant_id || "none"}.`
            );
          }
        }
        const previousComponents = await client.query(
          `
            SELECT
              portfolio_variant_id, component_strategy_id, component_variant_id, component_condition_id, display_order, slot_name,
              strategy_name, symbol, timeframe, risk_stop_fraction, strategy_comment, enabled
            FROM portfolio_ea_component
            WHERE portfolio_strategy_id = $1
            ORDER BY display_order ASC, portfolio_component_id ASC
            FOR UPDATE
          `,
          [portfolioStrategyId]
        );
        const persistedChangeSet = operation === "rebalance"
          ? buildPortfolioRebalanceChangeSet(previousComponents.rows, resolvedComponents)
          : null;
        if (operation === "rebalance") {
          if (previousComponents.rows.some((component) => component.portfolio_variant_id !== previousVariantId)) {
            throw new Error("Portfolio component rows do not belong to the queued previous variant.");
          }
          const plannedBeforeKeys = Array.isArray(rebalanceContext.change_set?.before_component_keys)
            ? rebalanceContext.change_set.before_component_keys
            : [];
          const plannedAfterKeys = Array.isArray(rebalanceContext.change_set?.after_component_keys)
            ? rebalanceContext.change_set.after_component_keys
            : [];
          const currentBeforeKeys = portfolioComponentKeys(previousComponents.rows);
          const resolvedAfterKeys = portfolioComponentKeys(resolvedComponents);
          const matchesPlannedKeys=(planned,current)=>JSON.stringify(planned)===JSON.stringify(current)
            || (planned.every(key=>key.split("::").length===2)
              && JSON.stringify(planned)===JSON.stringify(current.map(key=>key.split("::").slice(0,2).join("::"))));
          if (!matchesPlannedKeys(plannedBeforeKeys,currentBeforeKeys)) {
            throw new Error("Portfolio membership changed after rebalance was queued; refusing to overwrite a stale baseline.");
          }
          if (!matchesPlannedKeys(plannedAfterKeys,resolvedAfterKeys)) {
            throw new Error("Resolved rebalance components do not match the queued selection.");
          }
          const reservedIds = rebalanceActionEvent.payload_json?.selection?.selected_strategy_ids || [];
          if (JSON.stringify([...reservedIds].sort()) !== JSON.stringify(resolvedComponents.map((component) => component.strategy_id).sort())) {
            throw new Error("Resolved rebalance components do not match the durable reserved selection.");
          }
          await assertPortfolioRebalanceOwnership(client, {
            portfolioStrategyId,
            strategyIds: resolvedComponents.map((component) => component.strategy_id),
            conditionIds:resolvedComponents.map(component=>component.condition_id).filter(Boolean)
          });
        } else if (resolvedComponents.length >= 10) {
          // Explicit portfolio creation may share existing components, but cannot
          // claim a pending rebalance's reserved selection before it activates.
          await assertPortfolioRebalanceOwnership(client, {
            portfolioStrategyId,
            strategyIds: resolvedComponents.map((component) => component.strategy_id),
            conditionIds:resolvedComponents.map(component=>component.condition_id).filter(Boolean),
            includeActive: false
          });
        }
        const componentSymbols = [...new Set(resolvedComponents.map((component) => component.symbol).filter(Boolean))];
        const componentTimeframes = [...new Set(resolvedComponents.map((component) => component.timeframe).filter(Boolean))];
        const summary = `Portfolio EA that executes ${resolvedComponents.length} selected strategies: ${resolvedComponents.map((component) => component.strategy_name).join(", ")}.`;
        const descriptions = preserveSingleSource ? {
          hypothesis: product.descriptions.hypothesis || summary,
          logic_summary: product.descriptions.logic_summary || summary,
          rule_summary: product.descriptions.rule_summary || summary
        } : { hypothesis: "Generated portfolio EA that executes selected active strategy modules in one Expert Advisor.",
          logic_summary: summary, rule_summary: summary };
        const completedAt = nowIso();
        const backboneRules = {
          portfolio_ea: true,
          component_count: resolvedComponents.length,
          ...productMetadata,
          ...(operation === "rebalance" ? {
            last_rebalance_at: completedAt,
            last_rebalance_action_id: action_id || null,
            last_rebalance_from_variant_id: previousVariantId,
            last_rebalance_selection_metric: rebalanceContext.policy?.selection_metric || null,
            last_rebalance_change_counts: {
              added: persistedChangeSet.added_count,
              removed: persistedChangeSet.removed_count,
              retained: persistedChangeSet.retained_count,
              moved: persistedChangeSet.moved_count
            }
          } : {})
        };
        await dbWriteStrategyVariant(client, {
          strategy_id: portfolioStrategyId,
          variant_id: portfolioVariantId,
          parent_variant_id: operation === "rebalance" ? previousVariantId : null,
          variant_name: "Portfolio EA",
          strategy_name: uniqueName.strategy_name,
          strategy_family: "portfolio_ea",
          intended_asset: attachChart.symbol,
          intended_timeframe: attachChart.timeframe,
          ...descriptions,
          backbone_name: "Portfolio EA",
          backbone_narrative: preserveSingleSource ? "Original single-strategy EA with trade request validation." : "Generated portfolio EA that executes selected active strategy modules in one Expert Advisor.",
          backbone_rules: backboneRules,
          backbone_tunables: preserveSingleSource ? { ...product.source_defaults, defaults_preserved: true }
            : { magic_number, risk_percent: "per_component_input", strategy_comment: "per_component_input" },
          filters: [],
          filter_rationale: "Component filters are preserved inside each selected strategy module.",
          parameter_manifest: {
            portfolio_magic: executionMagic,
            ...productMetadata,
            components: resolvedComponents.map((component, index) => ({
              slot_name: `S${String(index + 1).padStart(2, "0")}`,
              strategy_id: component.strategy_id,
              variant_id: component.variant_id,
              condition_id:component.condition_id || null,
              risk_percent: component.risk_percent,
              stop_loss_percent: component.stop_loss_percent,
              risk_stop_fraction: component.risk_stop_fraction,
              strategy_comment: component.strategy_comment,
              symbol: component.symbol,
              timeframe: component.timeframe
            }))
          },
          change_rationale: operation === "rebalance"
            ? `Rebalanced from ${previousVariantId}; source regenerated and compiled before activation.`
            : "Created from frontend portfolio EA generator.",
          broker_profile: brokerProfile,
          data_policy: dataPolicy,
          validation: {
            ok: true,
            portfolio_ea: true,
            ...productMetadata,
            component_count: resolvedComponents.length,
            operation,
            ...(operation === "rebalance" ? {
              previous_variant_id: previousVariantId,
              rebalance_action_id: action_id || null,
              change_set: persistedChangeSet
            } : {}),
            source_readiness_attestation: sourceReadinessAttestation
          },
          mq5_cos_uri: sourceUpload.cos_uri,
          mq5_sha256: sourceHash
        });
        await client.query(
          `
            UPDATE strategy
            SET current_status = 'active',
                hypothesis = $2,
                logic_summary = $3,
                rule_summary = $8,
                backbone_rules_json = $4::jsonb,
                symbols = $5::jsonb,
                timeframes = $6::jsonb,
                human_notes = $7,
                updated_at = now(),
                last_reviewed_at = COALESCE(last_reviewed_at, now())
            WHERE strategy_id = $1
          `,
          [
            portfolioStrategyId,
            descriptions.hypothesis,
            descriptions.logic_summary,
            jsonb(backboneRules),
            jsonb(componentSymbols, []),
            jsonb(componentTimeframes, []),
            operation === "rebalance"
              ? `Rebalanced by portfolio EA builder from ${previousVariantId}; ${persistedChangeSet.added_count} added and ${persistedChangeSet.removed_count} removed.`
              : "Generated by portfolio EA builder from selected strategies.",
            descriptions.rule_summary
          ]
        );
        if (operation === "create") await client.query(
          `
            INSERT INTO strategy_status_history (status_event_id, strategy_id, old_status, new_status, reason, approved_by)
            VALUES ($1, $2, $3, 'active', $4, $5)
            ON CONFLICT (status_event_id) DO NOTHING
          `,
          [
            idFromParts("status", ["portfolio_ea", portfolioStrategyId, "active"]),
            portfolioStrategyId,
            "candidate",
            "Created from frontend portfolio EA generator.",
            "management_api"
          ]
        );
        const artifactId = await dbWriteArtifact(client, {
          artifact_id: idFromParts("artifact", ["mq5_source", portfolioStrategyId, portfolioVariantId, sourceHash]),
          strategy_id: portfolioStrategyId,
          variant_id: portfolioVariantId,
          kind: "mq5_source",
          uri: sourceUpload.cos_uri,
          sha256: sourceHash,
          temporary: false
        });
        await client.query(
          `
            INSERT INTO strategy_condition (
              condition_id, strategy_id, variant_id, asset, timeframe, status,
              default_parameters_json, final_parameters_json, filters_json,
              final_mq5_cos_uri, final_mq5_sha256, final_file_name, updated_at
            )
            VALUES ($1, $2, $3, 'PORTFOLIO', 'MULTI', 'stored_for_review', $4::jsonb, $5::jsonb, '[]'::jsonb, $6, $7, $8, now())
            ON CONFLICT (strategy_id, asset, timeframe)
            DO UPDATE SET
              variant_id = EXCLUDED.variant_id,
              status = EXCLUDED.status,
              default_parameters_json = EXCLUDED.default_parameters_json,
              final_parameters_json = EXCLUDED.final_parameters_json,
              final_mq5_cos_uri = EXCLUDED.final_mq5_cos_uri,
              final_mq5_sha256 = EXCLUDED.final_mq5_sha256,
              final_file_name = EXCLUDED.final_file_name,
              updated_at = now()
          `,
          [
            idFromParts("condition", ["portfolio_ea", portfolioStrategyId, portfolioVariantId]),
            portfolioStrategyId,
            portfolioVariantId,
            jsonb({
              magic_number: executionMagic,
              ...productMetadata,
              attach_symbol: attachChart.symbol,
              attach_timeframe: attachChart.timeframe,
              ...(operation === "rebalance" ? { rebalance_policy: rebalanceContext.policy || {} } : {})
            }),
            jsonb({
              components: resolvedComponents.map(({ source, ...component }) => component),
              ...(operation === "rebalance" ? {
                rebalance: {
                  action_id: action_id || null,
                  previous_variant_id: previousVariantId,
                  target_variant_id: portfolioVariantId,
                  requested_at: rebalanceContext.requested_at || null,
                  completed_at: completedAt,
                  policy: rebalanceContext.policy || {},
                  selection: rebalanceContext.selection || {},
                  change_set: persistedChangeSet,
                  artifact: {
                    status: "ready",
                    artifact_id: artifactId,
                    mq5_cos_uri: sourceUpload.cos_uri,
                    mq5_sha256: sourceHash,
                    compile_diagnostics: compile_diagnostics || {}
                  }
                }
              } : {})
            }),
            sourceUpload.cos_uri,
            sourceHash,
            `${portfolioStrategyId}.mq5`
          ]
        );
        await client.query("DELETE FROM portfolio_ea_component WHERE portfolio_strategy_id = $1", [portfolioStrategyId]);
        for (const [index, component] of resolvedComponents.entries()) {
          const slotName = `S${String(index + 1).padStart(2, "0")}`;
          const selectionEvidence = operation === "rebalance" && Array.isArray(rebalanceContext.selection?.selected_strategies)
            ? rebalanceContext.selection.selected_strategies.find((candidate) => (
                candidate?.strategy_id === component.strategy_id && candidate?.variant_id === component.variant_id
              )) || null
            : null;
          await client.query(
            `
              INSERT INTO portfolio_ea_component (
                portfolio_component_id, portfolio_strategy_id, portfolio_variant_id,
                component_strategy_id, component_variant_id, component_condition_id, display_order, slot_name,
                strategy_name, symbol, timeframe, risk_stop_fraction, strategy_comment, enabled, settings_json, updated_at
              )
              VALUES ($1, $2, $3, $4, $5, $15, $6, $7, $8, $9, $10, $11, $12, $13, $14::jsonb, now())
              ON CONFLICT (portfolio_component_id)
              DO UPDATE SET
                display_order = EXCLUDED.display_order,
                slot_name = EXCLUDED.slot_name,
                strategy_name = EXCLUDED.strategy_name,
                symbol = EXCLUDED.symbol,
                timeframe = EXCLUDED.timeframe,
                risk_stop_fraction = EXCLUDED.risk_stop_fraction,
                strategy_comment = EXCLUDED.strategy_comment,
                enabled = EXCLUDED.enabled,
                component_condition_id = EXCLUDED.component_condition_id,
                settings_json = EXCLUDED.settings_json,
                updated_at = now()
            `,
            [
              idFromParts("portfolio_component", [portfolioStrategyId, portfolioVariantId, component.strategy_id, component.variant_id, index]),
              portfolioStrategyId,
              portfolioVariantId,
              component.strategy_id,
              component.variant_id,
              index + 1,
              slotName,
              component.strategy_name,
              component.symbol,
              component.timeframe,
              component.risk_stop_fraction,
              component.strategy_comment,
              component.enabled,
              jsonb({
                source_cos_uri: component.source_cos_uri,
                source_sha256: component.source_sha256,
                ...(operation === "rebalance" ? {
                  rebalance: {
                    action_id: action_id || null,
                    selected_at: completedAt,
                    selection_rank: index + 1,
                    ranking_metric: rebalanceContext.policy?.ranking_metric || null,
                    selection_metric: rebalanceContext.policy?.selection_metric || null,
                    robust_factor: selectionEvidence?.robust_factor ?? null,
                    edge_factor: selectionEvidence?.edge_factor ?? null,
                    average_pairwise_correlation: rebalanceContext.selection?.average_pairwise_correlation ?? null,
                    average_pairwise_absolute_correlation: rebalanceContext.selection?.average_pairwise_absolute_correlation ?? null,
                    maximum_pairwise_absolute_correlation: rebalanceContext.selection?.maximum_pairwise_absolute_correlation ?? null,
                    minimum_common_month_count: rebalanceContext.selection?.minimum_common_month_count ?? null
                  }
                } : {})
              }),
              component.condition_id || null
            ]
          );
        }
        const portfolioStatusSync = await syncPortfolioComponentStrategyStatuses(client, {
          activatePortfolioStrategyId: portfolioStrategyId,
          strategyIds: [
            ...previousComponents.rows.map((row) => row.component_strategy_id),
            ...resolvedComponents.map((component) => component.strategy_id)
          ],
          reason: operation === "rebalance"
            ? `Portfolio membership sync after compiled rebalance of ${portfolioStrategyId}.`
            : `Portfolio membership sync after portfolio EA generation of ${portfolioStrategyId}.`,
          source: operation === "rebalance" ? "portfolio_write_ea_rebalance" : "portfolio_write_ea",
          approvedBy: "tiro_tools"
        });
        const artifactEvidence = {
          status: "ready",
          artifact_id: artifactId,
          mq5_cos_uri: sourceUpload.cos_uri,
          mq5_sha256: sourceHash,
          generated_at: generatedAt,
          compile_diagnostics: compile_diagnostics || {}
        };
        const completedPayload = {
          operation,
          action_id: action_id || null,
          job_status: "completed",
          result_status: operation === "rebalance" ? "portfolio_ea_rebalanced" : "portfolio_ea_created",
          portfolio_name,
          previous_variant_id: operation === "rebalance" ? previousVariantId : null,
          target_variant_id: portfolioVariantId,
          requested_at: operation === "rebalance" ? rebalanceContext.requested_at || null : null,
          completed_at: completedAt,
          component_count: resolvedComponents.length,
          ...productMetadata,
          components: resolvedComponents.map(({ source, ...component }) => component),
          ...(operation === "rebalance" ? {
            policy: rebalanceContext.policy || {},
            selection: rebalanceContext.selection || {},
            change_set: persistedChangeSet,
            canonical_state: "new_variant_active"
          } : {}),
          artifact: artifactEvidence,
          artifact_id: artifactId,
          mq5_cos_uri: sourceUpload.cos_uri,
          mq5_sha256: sourceHash,
          compile_diagnostics: compile_diagnostics || {},
          portfolio_status_sync: portfolioStatusSync
        };
        let eventId;
        if (operation === "rebalance") {
          const finalizedEvent = await client.query(
            `
              UPDATE workflow_event
              SET variant_id = $2,
                  state = 'portfolio_ea.rebalanced',
                  status = 'completed',
                  payload_json = $3::jsonb
              WHERE event_id = $1
                AND status = 'started'
              RETURNING event_id
            `,
            [rebalanceActionEvent.event_id, portfolioVariantId, jsonb(completedPayload)]
          );
          if (finalizedEvent.rowCount !== 1) {
            throw new Error(`Portfolio rebalance action could not be finalized atomically: ${action_id}.`);
          }
          eventId = finalizedEvent.rows[0].event_id;
        } else {
          eventId = await dbWriteWorkflowEvent(client, {
            event_id: idFromParts("event", ["portfolio_ea.created", portfolioStrategyId, portfolioVariantId, sourceHash]),
            strategy_id: portfolioStrategyId,
            variant_id: portfolioVariantId,
            state: "portfolio_ea.created",
            status: "completed",
            payload_json: completedPayload
          });
        }
        await client.query(
          `
            INSERT INTO decision (decision_id, strategy_id, variant_id, decision_type, verdict, reasons_json, evidence_json)
            VALUES ($1, $2, $3, $4, 'approved', $5::jsonb, $6::jsonb)
            ON CONFLICT (decision_id) DO NOTHING
          `,
          [
            idFromParts("decision", [operation === "rebalance" ? "portfolio_ea_rebalance" : "portfolio_ea_creation", portfolioStrategyId, portfolioVariantId]),
            portfolioStrategyId,
            portfolioVariantId,
            operation === "rebalance" ? "portfolio_ea_rebalance" : "portfolio_ea_creation",
            jsonb([
              "Selected component strategies resolved to canonical mq5_source artifacts.",
              operation === "rebalance"
                ? "A new versioned portfolio source compiled successfully before canonical membership was switched."
                : "Portfolio EA source was generated and stored as the canonical mq5_source artifact.",
              "Portfolio component strategy statuses were synced from portfolio membership."
            ], []),
            jsonb({
              operation,
              previous_variant_id: operation === "rebalance" ? previousVariantId : null,
              artifact: artifactEvidence,
              change_set: persistedChangeSet,
              portfolio_status_sync: portfolioStatusSync
            })
          ]
        );
        await client.query("COMMIT");
        return {
          strategy_id: portfolioStrategyId,
          variant_id: portfolioVariantId,
          strategy_name: uniqueName.strategy_name,
          mq5_path: sourcePath,
          metadata_path: metadataPath,
          mq5_cos_uri: sourceUpload.cos_uri,
          mq5_cos_key: sourceUpload.key,
          mq5_sha256: sourceHash,
          artifact_id: artifactId,
          workflow_event_id: eventId,
          component_count: resolvedComponents.length,
          ...productMetadata,
          operation,
          previous_variant_id: operation === "rebalance" ? previousVariantId : null,
          change_set: persistedChangeSet,
          portfolio_status_sync: portfolioStatusSync,
          persisted: true
        };
      } catch (error) {
        await client.query("ROLLBACK");
        throw error;
      }
    });
    if (!result) return fail("POSTGRES_DSN is required for portfolio EA generation.");
    return ok(result, [localArtifact(result.mq5_path), localArtifact(result.metadata_path)]);
  }
);

function isUsEquityIndexSymbol(value) {
  return ["US500", "US30", "USTEC"].includes(String(value || "").toUpperCase().trim());
}

function inferTradeDirectionsFromSource(source) {
  const text = String(source || "");
  return {
    hasLong: /\b(ExecuteBuy[A-Za-z0-9_]*|ORDER_TYPE_BUY(?:_STOP|_LIMIT)?|POSITION_TYPE_BUY|trade\.Buy|BuyStop|SIGNAL_BUY|OP_BUY)\b/i.test(text),
    hasShort: /\b(ExecuteSell[A-Za-z0-9_]*|ORDER_TYPE_SELL(?:_STOP|_LIMIT)?|POSITION_TYPE_SELL|trade\.Sell|SellStop|SIGNAL_SELL|OP_SELL)\b/i.test(text)
  };
}

function isPersistableStrategyFamily(value) {
  const family = String(value || "").trim();
  if (family === "portfolio_ea") return true;
  try {
    return requireCanonicalStrategyFamily(family) === family;
  } catch {
    return false;
  }
}

function declaredStrategyFamilyHeaders(source) {
  const values = [];
  const pattern = /^\s*(?:(?:\/\/+|\*+)\s*)?Strategy Family\s*:\s*(.*?)\s*$/gim;
  for (const match of String(source || "").matchAll(pattern)) {
    values.push(
      String(match[1] || "")
        .replace(/\s*\*\/\s*$/, "")
        .replace(/^\|\s*|\s*\|$/g, "")
        .trim()
    );
  }
  return values;
}

function hasExactDeclaredStrategyFamily(source, expectedFamily) {
  const family = String(expectedFamily || "").trim();
  if (family === "portfolio_ea") return true;
  const declarations = declaredStrategyFamilyHeaders(source);
  return Boolean(family) && declarations.length > 0 && declarations.every((value) => value === family);
}

function validateMq5Source(source, expected = {}) {
  const header = readMql5SourceHeader(source);
  const strategyName = expected.strategy_name || "";
  const strategyFamily = expected.strategy_family || "";
  const intendedAsset = expected.intended_asset || "";
  const intendedTimeframe = expected.intended_timeframe || "";
  const ruleSummary = expected.rule_summary || "";
  const filters = Array.isArray(expected.filters) ? expected.filters : [];
  const hasBackboneRules =
    expected.backbone_rules && typeof expected.backbone_rules === "object" && Object.keys(expected.backbone_rules).length > 0;
  const hasFilterRationale = filters.length === 0 || Boolean(expected.filter_rationale);
  const cleanStyle = validateMql5CleanStyle(source);
  const tradeDirections = inferTradeDirectionsFromSource(source);
  const allowsIndexLongOnly = isUsEquityIndexSymbol(intendedAsset) && tradeDirections.hasLong && !tradeDirections.hasShort;
  const forbiddenVolumeData = /\b(iVolume|CopyTickVolume|CopyRealVolume|tick_volume|real_volume|VOLUME_TICK|VOLUME_REAL)\b/i;
  const forbiddenExternalData = /\b(WebRequest|CalendarValue|CalendarEvent|CalendarCountry|FileOpen|FileRead|Socket|DatabaseOpen|#import)\b/i;
  const forbiddenExternalIndicatorDependency = /\biCustom\s*\(/i;
  const forbiddenMachineLearning = /\b(Onnx|TensorFlow|PyTorch|XGBoost|RandomForest|LSTM|neural_network|model_predict)\b/i;
  const forbiddenStrategyBundle = /\b(input\s+\w+\s+StrategyMode|enum\s+StrategyMode|switch\s*\([^)]*StrategyMode|multi[-\s]?strategy|multiple\s+backbones|unrelated\s+backbones)\b/i;
  const forbiddenStrategyFamily = /\b(Grid|Martingale|AntiMartingale|PairTrading|StatArb|StatisticalArbitrage|Cointegration|SpreadTrade|SpreadTrading)\b/i;
  const forbiddenAlternateTimeframe = /\bPERIOD_(M1|M2|M3|M4|M5|M6|M10|M12|M15|M20|M30|H1|H2|H3|H4|H6|H8|H12|D1|W1|MN1)\b/;
  const forbiddenSplitRiskInputs = /\binput\s+(double|int)\s+(RiskStopFraction|RiskFraction|StopLossFraction)\b/i;
  const forbiddenRiskDivideBy100 = /\b(riskStopFraction|RiskStopFraction|riskFraction|RiskFraction)\s*\/\s*100(?:\.0)?\b/i;
  const forbiddenFixedLotFallback = /\b(FixedLot|lotpoint)\b/i;
  const forbiddenTickDrivenLogic = /\b(CopyTicks|CopyTicksRange|SymbolInfoTick|MqlTick)\b/i;
  const forbiddenUnknownTradeTransactionType = /\bTRADE_TRANSACTION_ORDER_FILLED\b/i;
  const forbiddenMql4OrderSelectMode = /\bSELECT_BY_TICKET\b/i;
  const usesServerTimeMechanics = /\b(CurrentServerMinutes|IsServerTimeAtOrAfter|IsServerTimeInWindow|ServerDayStart|ShouldRunDailySchedule|TimeCurrent|TimeLocal)\b/i.test(source);
  const hasPercentRiskInputs = /\binput\s+double\s+RiskPercent\b/.test(source) && /\binput\s+double\s+StopLossPercent\b/.test(source);
  const hasPercentRiskInitGuard = hasRiskStopInitGuard(source);
  const normalizedOnTick = normalizeMql5FunctionSource(extractMql5Functions(source).get("OnTick")?.source || "");
  const hasOnTickNewBarGuard = /^void OnTick\(\)\{(?:bool safeBrokerEntryTime=IsSafeBrokerEntryTime\(\);if\(!safeBrokerEntryTime\)DeleteStrategyOrders\(\);)?if\(!IsNewBar\(\)\)(?:return;|\{return;\})/i.test(normalizedOnTick);
  const primitiveUsage = validateMql5PrimitiveUsage(source);
  const intradayEntryGuard = validateIntradayEntryGuard(source, expected);
  const executionUsage = validateSingleExecutionImplementation(source);
  const hasFilterEvaluationContract = filters.length === 0
    || validateFilterToggleSourceContract(source).ok;
  const checks = {
    ...cleanStyle.checks,
    has_strategy_id: expected.strategy_id ? header["strategy id"] === expected.strategy_id : Boolean(header["strategy id"]),
    has_variant_id: expected.variant_id ? header["variant id"] === expected.variant_id : Boolean(header["variant id"]),
    has_strategy_name: strategyName ? header["strategy name"] === strategyName : Boolean(header["strategy name"]),
    has_intended_asset: intendedAsset ? header["intended asset"] === intendedAsset : Boolean(header["intended asset"]),
    has_intended_timeframe: intendedTimeframe ? header["intended timeframe"] === intendedTimeframe : Boolean(header["intended timeframe"]),
    has_simple_rule_summary: ruleSummary ? isOneSentenceRuleSummary(ruleSummary) : /^(?:one[-\s]sentence\s+rule\s+summary|rule)\s*:/im.test(source),
    has_strategy_family: hasExactDeclaredStrategyFamily(source, strategyFamily),
    has_canonical_strategy_family: isPersistableStrategyFamily(strategyFamily),
    has_backbone_name: !strategyName || Boolean(expected.backbone_name),
    has_backbone_narrative: !strategyName || Boolean(expected.backbone_narrative),
    has_backbone_rules: !strategyName || hasBackboneRules,
    has_single_strategy_scope: !forbiddenStrategyBundle.test(source),
    has_long_short_symmetry_policy: allowsIndexLongOnly || (tradeDirections.hasLong && tradeDirections.hasShort),
    has_parameter_manifest:
      !strategyName ||
      (expected.parameter_manifest &&
        typeof expected.parameter_manifest === "object" &&
        Object.keys(expected.parameter_manifest).length > 0),
    has_max_two_filters: allowsIndexLongOnly ? filters.length <= 1 : filters.length <= 2,
    has_simple_index_long_only_filter_count: !allowsIndexLongOnly || filters.length <= 1,
    has_filter_rationale: hasFilterRationale || /filter\s+rationale/i.test(source),
    has_filter_evaluation_contract: hasFilterEvaluationContract,
    has_intraday_entry_session_guard: intradayEntryGuard.ok,
    has_risk_stop_fraction: hasPercentRiskInputs,
    has_risk_stop_fraction_init_guard: hasPercentRiskInitGuard,
    has_split_risk_ratio_half_step: percentRiskRatioUsesHalfStep(source),
    has_calculate_lots_by_risk: /\bCalculateLotsByRisk\s*\(/.test(source),
    uses_period_current: source.includes("PERIOD_CURRENT"),
    avoids_alternate_timeframes: !forbiddenAlternateTimeframe.test(source),
    uses_time_trade_server: !usesServerTimeMechanics || source.includes("TimeTradeServer"),
    has_new_bar_gate: source.includes("lastBarTime") && hasOnTickNewBarGuard,
    avoids_tick_driven_logic: !forbiddenTickDrivenLogic.test(source),
    avoids_volume_data: !forbiddenVolumeData.test(source),
    avoids_external_data: !forbiddenExternalData.test(source),
    avoids_external_indicator_dependencies: !forbiddenExternalIndicatorDependency.test(source),
    avoids_machine_learning: !forbiddenMachineLearning.test(source),
    uses_canonical_mql5_primitives: primitiveUsage.ok,
    uses_single_execution_implementation: executionUsage.ok,
    avoids_unknown_trade_transaction_type: !forbiddenUnknownTradeTransactionType.test(source),
    avoids_mql4_order_select_mode: !forbiddenMql4OrderSelectMode.test(source),
    avoids_active_order_getters_with_ticket: !hasActiveOrderGetterTicketPattern(source),
    avoids_strategy_bundle: !forbiddenStrategyBundle.test(source),
    avoids_forbidden_strategy_family: !forbiddenStrategyFamily.test(source),
    avoids_split_risk_inputs: !forbiddenSplitRiskInputs.test(source),
    avoids_risk_fraction_divide_by_100: !forbiddenRiskDivideBy100.test(source),
    avoids_fixed_lot_fallback: !forbiddenFixedLotFallback.test(source),
    has_long_path: tradeDirections.hasLong,
    has_short_path: tradeDirections.hasShort || allowsIndexLongOnly,
    avoids_unapproved_long_only: tradeDirections.hasShort || allowsIndexLongOnly,
    avoids_short_only_directional_bias: tradeDirections.hasLong || !tradeDirections.hasShort,
    has_stop_loss: /\b(stoploss|stop_loss|stop loss|\bsl\b)/i.test(source),
    has_no_take_profit: !/\b(takeprofit|take_profit|\btp\b)/i.test(source)
  };
  const errors = Object.entries(checks)
    .filter(([, passed]) => !passed)
    .map(([name]) => name);
  return {
    ok: errors.length === 0,
    checks,
    errors,
    clean_style: cleanStyle,
    primitive_usage: primitiveUsage,
    intraday_entry_guard: intradayEntryGuard,
    execution_usage: executionUsage
  };
}

function validateSingleExecutionImplementation(source) {
  const functions = extractMql5Functions(source);
  const modes = {
    market: ["ExecuteBuyMarket", "ExecuteSellMarket"],
    stop: ["ExecuteBuyStop", "ExecuteSellStop"],
    limit: ["ExecuteBuyLimit", "ExecuteSellLimit"]
  };
  let withoutDefinitions = String(source || "");
  for (const names of Object.values(modes)) {
    for (const name of names) {
      const definition = functions.get(name)?.source;
      if (definition) withoutDefinitions = withoutDefinitions.replace(definition, "");
    }
  }
  const defined = Object.values(modes).flat().filter((name) => functions.has(name));
  const called = defined.filter((name) => new RegExp(`\\b${name}\\s*\\(`).test(withoutDefinitions));
  const unused = defined.filter((name) => !called.includes(name));
  const activeModes = Object.entries(modes)
    .filter(([, names]) => names.some((name) => called.includes(name)))
    .map(([mode]) => mode);
  return {
    ok: unused.length === 0 && activeModes.length <= 1,
    active_modes: activeModes,
    called_helpers: called,
    unused_helpers: unused
  };
}

function hasActiveOrderGetterTicketPattern(source) {
  const text = String(source || "");
  if (/\bOrderGet(?:Integer|String)\s*\(\s*(?:trans\.order|ticket|orderTicket)\s*,/i.test(text)) return true;
  return /\bOrderGet(?:Integer|String)\s*\(\s*ORDER_(?:MAGIC|COMMENT|SYMBOL)\s*,\s*(?:trans\.order|ticket|orderTicket)\s*\)/i.test(text);
}

function isOneSentenceRuleSummary(text) {
  const trimmed = text.trim();
  if (!trimmed || trimmed.includes("\n")) {
    return false;
  }
  const wordCount = trimmed.split(/\s+/).filter(Boolean).length;
  const sentenceEndings = trimmed.match(/[.!?]+(?:\s|$)/g) || [];
  return wordCount <= 45 && sentenceEndings.length <= 1;
}

registerTool(
  "strategy.validate_mq5_rules",
  {
    source: z.string().min(1),
    strategy_id: z.string().optional(),
    variant_id: z.string().optional(),
    strategy_name: z.string().optional(),
    strategy_family: z.string().optional(),
    intended_asset: z.string().optional(),
    intended_timeframe: z.string().optional(),
    rule_summary: z.string().optional(),
    backbone_name: z.string().optional(),
    backbone_narrative: z.string().optional(),
    backbone_rules: z.record(z.unknown()).optional(),
    filters: z.array(z.record(z.unknown())).optional(),
    filter_rationale: z.string().optional(),
    parameter_manifest: z.record(z.unknown()).optional()
  },
  async ({ source, strategy_id, variant_id, strategy_name, strategy_family, intended_asset, intended_timeframe, rule_summary, backbone_name, backbone_narrative, backbone_rules, filters, filter_rationale, parameter_manifest }) => {
    const validation = validateMq5Source(source, {
      strategy_id,
      variant_id,
      strategy_name,
      strategy_family,
      intended_asset,
      intended_timeframe,
      rule_summary,
      backbone_name,
      backbone_narrative,
      backbone_rules,
      filters,
      filter_rationale,
      parameter_manifest
    });
    return ok(validation);
  }
);

registerTool(
  "strategy.list_mql5_primitives",
  {},
  async () => ok(mql5PrimitiveCatalogSummary())
);

registerTool(
  "strategy.validate_mq5_semantics",
  {
    source: z.string().min(1)
  },
  async ({ source }) => ok(validateMql5ApiSemantics(source))
);

registerTool(
  "strategy.assert_source_verification",
  {
    source: z.string().min(1),
    strategy_family: z.string().optional(),
    source_verification: z.record(z.unknown())
  },
  async ({ source, strategy_family, source_verification }) => {
    const sourceHash = sha256Text(source.endsWith("\n") ? source : `${source}\n`);
    assertApprovedSourceVerification(sourceHash, source_verification, strategy_family, source);
    return ok({
      approved: true,
      source_sha256: sourceHash,
      verified_at: source_verification.verified_at || null
    });
  }
);

function assertApprovedSourceVerification(sourceHash, verification, expectedStrategyFamily = "", source = "") {
  if (!verification || verification.approved !== true) {
    throw new Error("Source verification is required and must be approved before strategy persistence.");
  }
  if (verification.source_sha256 !== sourceHash) {
    throw new Error(`Source verification hash mismatch: expected ${sourceHash}, received ${verification.source_sha256 || "missing"}.`);
  }
  const compiler = verification.compiler || {};
  if (compiler.clean !== true || Number(compiler.errors || 0) !== 0 || Number(compiler.warnings || 0) !== 0) {
    throw new Error("Source verification requires a clean MetaEditor compile with zero errors and zero warnings.");
  }
  if (verification.static_analysis?.ok !== true) {
    throw new Error("Source verification static MQL5 API analysis did not pass.");
  }
  const review = verification.model_review || {};
  const semanticPolicyContext = { source };
  const blockingIssues = blockingMql5SemanticModelIssues(review.issues, semanticPolicyContext);
  const failedChecks = mql5SemanticModelFailedChecks(review, blockingIssues, semanticPolicyContext);
  if (failedChecks.length || blockingIssues.length) {
    throw new Error(`Source verification model review did not pass: failed checks=${failedChecks.join(",") || "none"}, blocking issues=${blockingIssues.length}.`);
  }
  const expectedFamily = String(expectedStrategyFamily || "").trim();
  if (expectedFamily && expectedFamily !== "portfolio_ea") {
    const canonicalExpectedFamily = requireCanonicalStrategyFamily(expectedFamily, "persisted strategy_family");
    let observedFamily;
    try {
      observedFamily = requireCanonicalStrategyFamily(review.observed_strategy_family, "source verification observed_strategy_family");
    } catch {
      throw new Error("Source verification family evidence is required before strategy persistence.");
    }
    if (observedFamily !== canonicalExpectedFamily || review.strategy_family_matches_source !== true) {
      throw new Error(
        `Source verification family evidence does not match persisted strategy_family: expected ${canonicalExpectedFamily}, observed ${observedFamily}.`
      );
    }
  }
}

registerTool(
  "strategy.update_status",
  {
    strategy_id: z.string().min(1),
    old_status: z.string().optional(),
    new_status: z.enum(["candidate", "under_review", "standby", "active", "watchlist", "retired", "rejected"]),
    reason: z.string().min(1)
  },
  async ({ strategy_id, old_status, new_status, reason }) => {
    const statusPath = join(localWorkRoot, "status_history.jsonl");
    const statusEventId = idFromParts("status", [strategy_id, old_status || "", new_status, reason, Date.now()]);
    const row = {
      status_event_id: statusEventId,
      strategy_id,
      old_status: old_status || null,
      new_status,
      reason,
      changed_at: nowIso()
    };
    const dbResult = await withDbTransaction(async (client) => {
      await lockPortfolioRebalanceMembership(client);
      const existing = await client.query("SELECT current_status FROM strategy WHERE strategy_id = $1 FOR UPDATE", [strategy_id]);
      if (!existing.rowCount) throw new Error(`Strategy was not found: ${strategy_id}.`);
      row.old_status = existing.rows[0].current_status;
      await client.query(
        `
          UPDATE strategy
          SET current_status = $2, updated_at = now()
          WHERE strategy_id = $1
        `,
        [strategy_id, new_status]
      );
      await client.query(
        `
          INSERT INTO strategy_status_history (status_event_id, strategy_id, old_status, new_status, reason)
          VALUES ($1, $2, $3, $4, $5)
          ON CONFLICT (status_event_id) DO NOTHING
        `,
        [statusEventId, strategy_id, row.old_status, new_status, reason]
      );
      const portfolioStatusSync = await syncPortfolioComponentStatusesForPortfolio(client, strategy_id, {
        activatePortfolioStrategyId: new_status === "active" ? strategy_id : null,
        reason: `Portfolio membership sync after ${strategy_id} changed from ${row.old_status} to ${new_status}.`,
        source: "strategy_update_status",
        approvedBy: "tiro_tools"
      });
      await dbWriteWorkflowEvent(client, {
        event_id: idFromParts("event", ["strategy.update_status", statusEventId]),
        strategy_id,
        state: "strategy.update_status",
        status: "completed",
        payload_json: { ...row, portfolio_status_sync: portfolioStatusSync }
      });
      const correlationResult = await recomputeMonthlyReturnCorrelations(client, strategy_id);
      return {
        status_event_id: statusEventId,
        recorded: true,
        portfolio_status_sync: portfolioStatusSync,
        monthly_return_correlation: correlationResult
      };
    });
    row.db = dbResult;
    ensureDir(dirname(statusPath));
    writeFileSync(statusPath, `${JSON.stringify(row)}\n`, { flag: "a" });
    return ok(row, [localArtifact(statusPath)]);
  }
);

registerTool(
  "strategy.reconcile_lifecycle",
  {
    strategy_id: z.string().min(1),
    reason: z.string().default("Explicit lifecycle reconciliation from condition stages.")
  },
  async ({ strategy_id, reason }) => {
    const dbResult = await withDb((client) => dbReconcileStrategyLifecycle(client, strategy_id, reason));
    return ok({ lifecycle: dbResult });
  }
);

registerTool(
  "strategy.reject_conditionless_failed_candidates",
  {
    strategy_id: z.string().optional(),
    min_age_minutes: z.number().nonnegative().default(30),
    reason: z.string().default("Rejected conditionless failed candidate: broad characterization failed before any condition row was produced.")
  },
  async ({ strategy_id, min_age_minutes, reason }) => {
    const dbResult = await withDb(async (client) => dbRejectConditionlessFailedCandidates(client, {
      strategyId: strategy_id,
      minAgeMinutes: min_age_minutes,
      reason
    }));
    return ok({ rejected: dbResult, rejected_count: dbResult.length });
  }
);

const conditionStatusSchema = z.enum(["broad_candidate", "broad_approved", "optimized_passed", "forward_passed", "stored_for_review", "rejected"]);
const conditionEvaluationSchema = z.object({
  stage: z.string().min(1).max(80).optional(),
  reason: z.string().max(4000).default(""),
  metrics: z.record(z.unknown()).default({}),
  traits: z.record(z.unknown()).default({}),
  near_miss: z.boolean().default(false),
  record_lesson: z.boolean().default(false),
  empirical: z.boolean().optional()
}).optional();

function conditionEvaluation(record, condition, defaultStage) {
  const supplied = plainObject(record.evaluation);
  let fallbackMetrics = {};
  let fallbackTraits = {};
  if (defaultStage === "broad_characterization") {
    fallbackMetrics = plainObject(record.broad_metrics || condition.broad_metrics_json);
    fallbackTraits = plainObject(record.broad_traits || condition.broad_traits_json);
  } else if (defaultStage === "optimization" || defaultStage === "optimization_risk_sizing") {
    fallbackMetrics = plainObject(record.in_sample_metrics || condition.in_sample_metrics_json);
    fallbackTraits = plainObject(record.in_sample_traits || condition.in_sample_traits_json);
  } else if (defaultStage === "forward_test") {
    fallbackMetrics = plainObject(record.forward_metrics || condition.forward_metrics_json);
    fallbackTraits = plainObject(record.forward_traits || condition.forward_traits_json);
  } else if (defaultStage === "final_reoptimization") {
    fallbackMetrics = plainObject(record.final_reoptimization_metrics || condition.final_reoptimization_metrics_json);
    fallbackTraits = plainObject(record.final_reoptimization_trait_curves || condition.final_reoptimization_trait_curves_json);
  }
  const stage = compactText(supplied.stage || defaultStage || "condition_update", 80).toLowerCase();
  const metrics = hasObjectKeys(supplied.metrics) ? supplied.metrics : fallbackMetrics;
  const empirical = isEmpiricalLearningOutcome({
    stage,
    metrics,
    empirical: supplied.empirical
  });
  return {
    stage,
    reason: compactText(supplied.reason || record.reason || `${condition.status} at ${defaultStage || "condition_update"}`, 2000),
    metrics,
    traits: hasObjectKeys(supplied.traits) ? supplied.traits : fallbackTraits,
    near_miss: supplied.near_miss === true,
    record_lesson: supplied.record_lesson === true,
    empirical
  };
}

function inferredConditionUpdateStage(patch, condition) {
  const supplied = compactText(plainObject(patch.evaluation).stage, 80).toLowerCase();
  if (supplied) return supplied;
  if (patch.final_reoptimization_metrics !== undefined
    || patch.final_reoptimization_search_plan !== undefined
    || condition.status === "stored_for_review") return "final_reoptimization";
  if (patch.forward_metrics !== undefined) return "forward_test";
  if (patch.in_sample_metrics !== undefined) return "optimization";
  return "condition_update";
}

function learningOutcomeExperimentId(lineage) {
  return `learning_${sha256Text([
    lineage.origin_strategy_id,
    lineage.origin_variant_id,
    lineage.parent_strategy_id
  ].join(":")).slice(0, 32)}`;
}

function conditionStageMetrics(condition, evaluation) {
  if (hasObjectKeys(evaluation.metrics)) return evaluation.metrics;
  if (evaluation.stage === "broad_characterization") return plainObject(condition.broad_metrics_json);
  if (evaluation.stage === "optimization" || evaluation.stage === "optimization_risk_sizing") {
    return plainObject(condition.in_sample_metrics_json);
  }
  if (evaluation.stage === "forward_test") return plainObject(condition.forward_metrics_json);
  if (evaluation.stage === "final_reoptimization") return plainObject(condition.final_reoptimization_metrics_json);
  return {};
}

async function dbWriteConditionEvaluationLesson(client, condition, evaluation) {
  if (!condition?.strategy_id || !condition?.variant_id) return null;
  const terminal = ["rejected", "stored_for_review"].includes(condition.status);
  const context = await client.query(
    `
      SELECT s.name AS strategy_name, s.alpha_signature_json AS strategy_alpha_signature_json,
             sv.alpha_signature_json AS variant_alpha_signature_json,
             sv.duplicate_alpha_check_json
      FROM strategy_variant sv
      JOIN strategy s ON s.strategy_id = sv.strategy_id
      WHERE sv.variant_id = $1 AND sv.strategy_id = $2
      LIMIT 1
    `,
    [condition.variant_id, condition.strategy_id]
  );
  const row = context.rows[0];
  if (!row) return null;
  const lineage = learningLineageFromDuplicateCheck(row.duplicate_alpha_check_json, {
    strategy_id: condition.strategy_id,
    variant_id: condition.variant_id
  });
  const causalOutcomeRequired = Boolean(lineage && terminal && evaluation.empirical);
  if (!causalOutcomeRequired && !(evaluation.record_lesson && evaluation.near_miss && evaluation.empirical)) return null;

  const result = String(condition.status || "rejected").trim().toLowerCase();
  const experimentId = lineage ? learningOutcomeExperimentId(lineage) : "";
  const learningOutcome = lineage ? normalizeLearningOutcome({
    experiment_id: experimentId,
    tested_strategy_id: condition.strategy_id,
    tested_variant_id: condition.variant_id,
    condition_id: condition.condition_id,
    terminal_stage: evaluation.stage,
    result,
    near_miss: evaluation.near_miss,
    reason: evaluation.reason
  }) : null;
  const metrics = conditionStageMetrics(condition, evaluation);
  const alphaSignature = {
    ...plainObject(row.strategy_alpha_signature_json),
    ...plainObject(row.variant_alpha_signature_json),
    asset: condition.asset,
    timeframe: condition.timeframe
  };
  const text = [
    `${evaluation.near_miss ? "Near-miss" : "Terminal"} ${evaluation.stage} evaluation for ${row.strategy_name || condition.strategy_id} ${condition.variant_id} on ${condition.asset} ${condition.timeframe}.`,
    lineage ? `Learning experiment against ${lineage.parent_strategy_id}: changed ${lineage.changed_component}.` : "",
    lineage ? `Parent evidence at ${lineage.evidence_stage}: ${lineage.observed_failure_or_uncertainty}.` : "",
    lineage ? `Mechanism: ${lineage.mechanism_reason}. Expected effect: ${lineage.expected_effect}.` : "",
    `Observed result: ${result}. Reason: ${evaluation.reason}`,
    lineage && result !== "stored_for_review"
      ? "Do not repeat this learning delta unchanged; a related attempt needs new evidence or a different material lifecycle-core change."
      : ""
  ].filter(Boolean).join(" ");
  const lessonId = lineage
    ? `lesson_${sha256Text([experimentId, condition.variant_id, condition.condition_id, "outcome"].join(":")).slice(0, 32)}`
    : `lesson_${sha256Text([condition.strategy_id, condition.variant_id, condition.condition_id, evaluation.stage, "near_miss"].join(":")).slice(0, 32)}`;
  const lesson = await dbUpsertAuthoritativeLesson(client, {
    lesson_id: lessonId,
    strategy_id: condition.strategy_id,
    variant_id: condition.variant_id,
    text,
    tags: [
      "autonomous_loop",
      lineage ? "learning_delta_outcome" : "",
      evaluation.near_miss ? "near_miss" : "",
      evaluation.stage,
      result,
      evaluation.near_miss ? "refinement_candidate" : ""
    ].filter(Boolean),
    alpha_signature: alphaSignature,
    similar_strategy_ids: lineage ? [lineage.parent_strategy_id] : [],
    duplicate_alpha_verdict: row.duplicate_alpha_check_json?.duplicate_alpha_verdict || "",
    confidence: "observed_once",
    evidence: {
      condition_id: condition.condition_id,
      stage: evaluation.stage,
      result,
      reason: evaluation.reason,
      broad_metrics: plainObject(condition.broad_metrics_json),
      in_sample_metrics: plainObject(condition.in_sample_metrics_json),
      forward_metrics: plainObject(condition.forward_metrics_json),
      final_reoptimization_metrics: plainObject(condition.final_reoptimization_metrics_json),
      observed_metrics: metrics,
      traits: evaluation.traits,
      learning_lineage: lineage,
      learning_outcome: learningOutcome
    }
  });
  return {
    ...lesson,
    causal_outcome_required: causalOutcomeRequired,
    evaluation_stage: evaluation.stage,
    result
  };
}

registerTool(
  "strategy.search_yield_summary",
  {
    window_days: z.number().int().positive().max(365).default(14),
    min_attempts_per_cell: z.number().int().nonnegative().max(1000).default(3),
    limit: z.number().int().positive().max(1000).default(200)
  },
  async ({ window_days, min_attempts_per_cell, limit }) => {
    const thresholds = searchYieldThresholds();
    const empty = {
      configured: Boolean(process.env.POSTGRES_DSN),
      generated_at: nowIso(),
      window_days,
      thresholds,
      totals: {
        conditions: 0,
        broad_pass: 0,
        optimized_pass: 0,
        forward_pass: 0,
        stored_for_review: 0,
        fresh_ideas: 0,
        dedupe_pass: 0,
        dedupe_block: 0,
        dedupe_failure: 0,
        duplicate_skip: 0,
        validation_failure: 0,
        compile_failure: 0,
        low_signal_broad_reject: 0,
        valid_broad_tests: 0,
        primary_broad_tests: 0,
        transferability_broad_tests: 0,
        unattributed_broad_tests: 0
      },
      asset_evidence: [],
      occupied_alpha_cores: [],
      forward_failure_evidence_version: 1,
      asset_allocation_evidence_version: ASSET_ALLOCATION_EVIDENCE_VERSION,
      usable_asset_pool: [],
      cells: []
    };
    if (!process.env.POSTGRES_DSN) return ok(empty);

    const dbResult = await withDb(async (client) => {
      const storedFamilyExpression = "COALESCE(NULLIF(sv.strategy_family, ''), NULLIF(s.strategy_family, ''), 'unknown')";
      const lifecycleScopedFamilyExpression = statusScopedLegacyFamilySql(storedFamilyExpression, "s.current_status");
      const conditionRows = await client.query(
        `
          WITH condition_rows AS (
            SELECT
              UPPER(COALESCE(NULLIF(sc.asset, ''), NULLIF(sv.intended_asset, ''), 'UNKNOWN')) AS asset,
              UPPER(COALESCE(NULLIF(sc.timeframe, ''), NULLIF(sv.intended_timeframe, ''), 'UNKNOWN')) AS timeframe,
              UPPER(COALESCE(NULLIF(sv.intended_asset, ''), NULLIF(current_sv.intended_asset, ''), 'UNKNOWN')) AS intended_asset,
              ${lifecycleScopedFamilyExpression} AS strategy_family,
              sc.status,
              COALESCE(NULLIF(root.alpha_core_hash,''),NULLIF(s.alpha_core_hash,''),sc.strategy_id) AS hypothesis_id,
              sc.created_at AS broad_test_created_at,
              sc.broad_profit_factor,
              sc.broad_trade_count,
              sc.broad_robust_factor,
              sc.in_sample_profit_factor,
              sc.in_sample_trade_count,
              sc.forward_profit_factor,
              NULLIF(COALESCE(
                sc.in_sample_metrics_json->>'relative_drawdown_pct',
                sc.in_sample_metrics_json->>'equity_drawdown_relative',
                sc.in_sample_metrics_json->>'balance_drawdown_relative',
                sc.in_sample_metrics_json->>'max_relative_drawdown_pct'
              ), '')::numeric AS in_sample_drawdown
            FROM strategy_condition sc
            JOIN strategy s ON s.strategy_id = sc.strategy_id
            LEFT JOIN strategy_variant sv ON sv.variant_id = sc.variant_id
            LEFT JOIN strategy_variant current_sv ON current_sv.variant_id = s.current_variant_id
            LEFT JOIN LATERAL (
              SELECT v.alpha_core_hash FROM strategy_variant v
              WHERE v.strategy_id=sc.strategy_id AND v.parent_variant_id IS NULL
              ORDER BY v.created_at,v.variant_id LIMIT 1
            ) root ON true
            WHERE sc.created_at >= now() - ($1::integer * interval '1 day')
              AND sc.broad_profit_factor IS NOT NULL
          )
          SELECT
            asset,
            timeframe,
            strategy_family,
            count(*)::integer AS attempts,
            count(DISTINCT hypothesis_id)::integer AS independent_hypotheses,
            count(*) FILTER (
              WHERE broad_trade_count > 0
            )::integer AS valid_broad_tests,
            count(*) FILTER (
              WHERE broad_trade_count > 0
                AND intended_asset = asset
            )::integer AS primary_broad_tests,
            count(*) FILTER (
              WHERE broad_trade_count > 0
                AND intended_asset <> 'UNKNOWN'
                AND intended_asset <> asset
            )::integer AS transferability_broad_tests,
            count(*) FILTER (
              WHERE broad_trade_count > 0
                AND intended_asset = 'UNKNOWN'
            )::integer AS unattributed_broad_tests,
            max(broad_test_created_at) FILTER (
              WHERE broad_trade_count > 0
            ) AS last_valid_broad_at,
            max(broad_test_created_at) FILTER (
              WHERE broad_trade_count > 0 AND intended_asset = asset
            ) AS last_primary_broad_at,
            count(*) FILTER (
              WHERE broad_profit_factor >= $2::numeric
                AND broad_trade_count >= $3::integer
            )::integer AS broad_pass,
            count(*) FILTER (
              WHERE in_sample_profit_factor >= $4::numeric
                AND in_sample_trade_count >= $5::integer
                AND (in_sample_drawdown IS NULL OR in_sample_drawdown <= $6::numeric)
            )::integer AS optimized_pass,
            count(*) FILTER (
              WHERE forward_profit_factor >= $7::numeric
            )::integer AS forward_pass,
            count(*) FILTER (
              WHERE status = 'stored_for_review'
            )::integer AS stored_for_review,
            count(*) FILTER (
              WHERE status = 'rejected'
                AND NOT (
                  broad_profit_factor >= $2::numeric
                  AND broad_trade_count >= $3::integer
                )
                AND (
                  broad_profit_factor < 1.05
                  OR broad_trade_count < floor($3::integer * 0.8)
                )
            )::integer AS low_signal_broad_reject,
            percentile_disc(0.5) WITHIN GROUP (ORDER BY broad_profit_factor) AS median_broad_profit_factor,
            percentile_disc(0.5) WITHIN GROUP (ORDER BY broad_trade_count) AS median_broad_trade_count,
            percentile_disc(0.5) WITHIN GROUP (ORDER BY broad_robust_factor) AS median_broad_robust_factor
          FROM condition_rows
          GROUP BY 1, 2, 3
        `,
        [
          window_days,
          thresholds.broad_min_profit_factor,
          thresholds.broad_min_trade_count,
          thresholds.optimization_min_profit_factor,
          thresholds.optimization_min_trade_count,
          thresholds.max_relative_drawdown_pct,
          thresholds.forward_min_profit_factor
        ]
      );

      const eventRows = await client.query(
        `
          WITH raw_events AS (
            SELECT
              we.event_id,
              we.strategy_id,
              we.variant_id,
              we.state,
              we.status,
              we.payload_json,
              COALESCE(
                NULLIF(sv.intended_asset, ''),
                NULLIF(we.payload_json #>> '{alpha_signature,asset}', ''),
                NULLIF(we.payload_json #>> '{candidate,alpha_signature,asset}', ''),
                NULLIF(we.payload_json #>> '{candidate,asset}', ''),
                NULLIF(we.payload_json #>> '{candidate,symbol}', ''),
                NULLIF(we.payload_json #>> '{seed,asset}', ''),
                NULLIF(we.payload_json #>> '{seed,symbol}', ''),
                NULLIF(we.payload_json->>'asset', ''),
                NULLIF(we.payload_json->>'symbol', '')
              ) AS direct_asset,
              COALESCE(
                NULLIF(sv.intended_timeframe, ''),
                NULLIF(we.payload_json #>> '{alpha_signature,timeframe}', ''),
                NULLIF(we.payload_json #>> '{candidate,alpha_signature,timeframe}', ''),
                NULLIF(we.payload_json #>> '{candidate,timeframe}', ''),
                NULLIF(we.payload_json #>> '{seed,timeframe}', ''),
                NULLIF(we.payload_json->>'timeframe', '')
              ) AS direct_timeframe,
              ${lifecycleScopedFamilyExpression} AS strategy_family,
              COALESCE(
                NULLIF(we.payload_json #>> '{alpha_signature,family}', ''),
                NULLIF(we.payload_json #>> '{alpha_signature,strategy_family}', ''),
                NULLIF(we.payload_json #>> '{candidate,alpha_signature,family}', ''),
                NULLIF(we.payload_json #>> '{candidate,alpha_signature,strategy_family}', ''),
                NULLIF(we.payload_json #>> '{candidate,strategy_family}', ''),
                NULLIF(we.payload_json #>> '{seed,required_family}', ''),
                NULLIF(we.payload_json #>> '{seed,strategy_family}', ''),
                NULLIF(we.payload_json #>> '{seed,family}', ''),
                NULLIF(we.payload_json->>'strategy_family', ''),
                NULLIF(we.payload_json->>'family', '')
              ) AS payload_strategy_family,
              COALESCE(
                NULLIF(we.strategy_id, ''),
                NULLIF(we.payload_json #>> '{candidate,strategy_id}', ''),
                NULLIF(we.payload_json #>> '{seed,strategy_id}', ''),
                NULLIF(we.payload_json->>'strategy_id', ''),
                NULLIF(substring(we.event_id FROM '^autonomous_(STRAT-[A-Za-z0-9-]+)_'), ''),
                we.event_id
              ) AS candidate_key
            FROM workflow_event we
            LEFT JOIN strategy_variant sv ON sv.variant_id = we.variant_id
            LEFT JOIN strategy s ON s.strategy_id = COALESCE(we.strategy_id, sv.strategy_id)
            WHERE we.created_at >= now() - ($1::integer * interval '1 day')
              AND (
                state = 'autonomous_loop.cycle'
                OR (state ILIKE '%duplicate_alpha%' AND status = 'skipped')
                OR (state ILIKE '%validation%' AND status = 'failed')
                OR (state ILIKE '%compile%' AND status = 'failed')
              )
          ),
          contextual_events AS (
            SELECT
              event_id,
              strategy_id,
              variant_id,
              state,
              status,
              payload_json,
              candidate_key,
              UPPER(COALESCE(
                direct_asset,
                max(direct_asset) OVER (PARTITION BY candidate_key),
                'UNKNOWN'
              )) AS asset,
              UPPER(COALESCE(
                direct_timeframe,
                max(direct_timeframe) OVER (PARTITION BY candidate_key),
                'UNKNOWN'
              )) AS timeframe,
              lower(COALESCE(
                NULLIF(strategy_family, 'unknown'),
                payload_strategy_family,
                max(NULLIF(strategy_family, 'unknown')) OVER (PARTITION BY candidate_key),
                max(payload_strategy_family) OVER (PARTITION BY candidate_key),
                'unknown'
              )) AS strategy_family,
              bool_or(
                state = 'autonomous_loop.cycle' AND status = 'started'
              ) OVER (PARTITION BY candidate_key) AS has_fresh_idea
            FROM raw_events
          )
          SELECT
            asset,
            timeframe,
            strategy_family,
            count(*) FILTER (
              WHERE state ILIKE '%duplicate_alpha%'
                AND status = 'skipped'
            )::integer AS duplicate_skip,
            count(*) FILTER (
              WHERE state ILIKE '%validation%'
                AND status = 'failed'
            )::integer AS validation_failure,
            count(*) FILTER (
              WHERE state ILIKE '%compile%'
                AND status = 'failed'
            )::integer AS compile_failure,
            count(*) FILTER (
              WHERE state = 'autonomous_loop.cycle'
                AND status = 'started'
            )::integer AS fresh_ideas,
            count(*) FILTER (
              WHERE has_fresh_idea
                AND (
                  (state = 'autonomous_loop.cycle' AND status = 'completed')
                  OR (
                    state IN (
                      'autonomous_loop.validation',
                      'autonomous_loop.compile'
                    )
                    AND status = 'failed'
                  )
                )
            )::integer AS dedupe_pass,
            count(*) FILTER (
              WHERE state ILIKE '%duplicate_alpha%'
                AND status = 'skipped'
                AND COALESCE(payload_json->>'reason_code', '') <> 'block_gate_failure'
                AND COALESCE(payload_json->>'error_code', '') <> 'duplicate_alpha_check_unavailable'
            )::integer AS dedupe_block,
            count(*) FILTER (
              WHERE state ILIKE '%duplicate_alpha%'
                AND status = 'skipped'
                AND (
                  payload_json->>'reason_code' = 'block_gate_failure'
                  OR payload_json->>'error_code' = 'duplicate_alpha_check_unavailable'
                )
            )::integer AS dedupe_failure
          FROM contextual_events
          WHERE (
            (state ILIKE '%duplicate_alpha%' AND status = 'skipped')
            OR (state ILIKE '%validation%' AND status = 'failed')
            OR (state ILIKE '%compile%' AND status = 'failed')
            OR (
              state = 'autonomous_loop.cycle'
              AND status IN ('started', 'completed')
            )
          )
          GROUP BY 1, 2, 3
        `,
        [window_days]
      );

      const occupiedCoreRows = await client.query(
        `
          SELECT
            s.strategy_id,
            sv.variant_id,
            UPPER(COALESCE(NULLIF(sv.intended_asset, ''), NULLIF(s.symbols->>0, ''), 'UNKNOWN')) AS asset,
            UPPER(COALESCE(NULLIF(sv.intended_timeframe, ''), NULLIF(s.timeframes->>0, ''), 'UNKNOWN')) AS timeframe,
            lower(COALESCE(NULLIF(sv.strategy_family, ''), NULLIF(s.strategy_family, ''), 'unknown')) AS strategy_family,
            sv.alpha_core_hash,
            sv.alpha_core_components_json
          FROM strategy s
          JOIN strategy_variant sv ON sv.variant_id = s.current_variant_id
          WHERE (
              s.current_status IN ('under_review', 'standby', 'active', 'watchlist', 'retired')
              OR EXISTS (
                SELECT 1
                FROM strategy_condition sc
                WHERE sc.strategy_id = s.strategy_id
                  AND sc.variant_id = sv.variant_id
                  AND sc.status = 'stored_for_review'
              )
            )
            AND COALESCE(sv.alpha_core_hash, '') <> ''
            AND sv.alpha_core_components_json <> '{}'::jsonb
          ORDER BY s.updated_at DESC, s.strategy_id
          LIMIT $1
        `,
        [limit]
      );

      const forwardEvidenceRows = await client.query(forwardFailureEvidenceSql, [window_days]);
      const usableAssetPool = await client.query(usableAssetPoolSql);
      const forwardEvidence = summarizeForwardFailureEvidence(forwardEvidenceRows.rows);
      const conditionByCell = new Map(conditionRows.rows.map((row) => [
        [row.asset || "UNKNOWN", row.timeframe || "UNKNOWN", row.strategy_family || "unknown"].join("|"),
        row
      ]));
      const eventByCell = new Map(eventRows.rows.map((row) => [
        [row.asset || "UNKNOWN", row.timeframe || "UNKNOWN", row.strategy_family || "unknown"].join("|"),
        row
      ]));
      const allCellKeys = new Set([...conditionByCell.keys(), ...eventByCell.keys()]);
      const allCells = [...allCellKeys]
        .map((key) => {
          const row = conditionByCell.get(key) || {};
          const events = eventByCell.get(key) || {};
          return normalizeSearchYieldCell({
            ...row,
            forward_failure_evidence: forwardEvidence.get(key) || null,
            asset: row.asset || events.asset || "UNKNOWN",
            timeframe: row.timeframe || events.timeframe || "UNKNOWN",
            strategy_family: row.strategy_family || events.strategy_family || "unknown",
            fresh_ideas: events.fresh_ideas || 0,
            dedupe_pass: events.dedupe_pass || 0,
            dedupe_block: events.dedupe_block || 0,
            dedupe_failure: events.dedupe_failure || 0,
            duplicate_skip: events.duplicate_skip || 0,
            validation_failure: events.validation_failure || 0,
            compile_failure: events.compile_failure || 0
          }, thresholds);
        });
      const cells = allCells
        .filter((cell) => cell.attempts >= min_attempts_per_cell)
        .sort((a, b) => {
          const rewardA = 2 * a.broad_pass + 8 * a.optimized_pass + 30 * a.forward_pass + 120 * a.stored_for_review;
          const rewardB = 2 * b.broad_pass + 8 * b.optimized_pass + 30 * b.forward_pass + 120 * b.stored_for_review;
          return (rewardB / Math.max(1, b.attempts)) - (rewardA / Math.max(1, a.attempts)) ||
            b.broad_pass_rate - a.broad_pass_rate ||
            b.attempts - a.attempts;
        })
        .slice(0, limit);
      const assetEvidence = summarizeBroadEvidenceByAsset(allCells);

      const totals = allCells.reduce((acc, cell) => {
        acc.conditions += cell.attempts;
        acc.broad_pass += cell.broad_pass;
        acc.optimized_pass += cell.optimized_pass;
        acc.forward_pass += cell.forward_pass;
        acc.stored_for_review += cell.stored_for_review;
        acc.fresh_ideas += cell.fresh_ideas;
        acc.dedupe_pass += cell.dedupe_pass;
        acc.dedupe_block += cell.dedupe_block;
        acc.dedupe_failure += cell.dedupe_failure;
        acc.duplicate_skip += cell.score_inputs.duplicate_skip;
        acc.validation_failure += cell.score_inputs.validation_failure;
        acc.compile_failure += cell.score_inputs.compile_failure;
        acc.low_signal_broad_reject += cell.score_inputs.low_signal_broad_reject;
        acc.valid_broad_tests += cell.valid_broad_tests;
        acc.primary_broad_tests += cell.primary_broad_tests;
        acc.transferability_broad_tests += cell.transferability_broad_tests;
        acc.unattributed_broad_tests += cell.unattributed_broad_tests;
        return acc;
      }, {
        conditions: 0,
        broad_pass: 0,
        optimized_pass: 0,
        forward_pass: 0,
        stored_for_review: 0,
        fresh_ideas: 0,
        dedupe_pass: 0,
        dedupe_block: 0,
        dedupe_failure: 0,
        duplicate_skip: 0,
        validation_failure: 0,
        compile_failure: 0,
        low_signal_broad_reject: 0,
        valid_broad_tests: 0,
        primary_broad_tests: 0,
        transferability_broad_tests: 0,
        unattributed_broad_tests: 0
      });

      return {
        configured: true,
        generated_at: nowIso(),
        window_days,
        thresholds,
        totals,
        asset_evidence: assetEvidence,
        asset_allocation_evidence_version: ASSET_ALLOCATION_EVIDENCE_VERSION,
        usable_asset_pool: usableAssetPool.rows,
        occupied_alpha_cores: occupiedCoreRows.rows.map((row) => ({
          strategy_id: row.strategy_id,
          variant_id: row.variant_id,
          asset: row.asset,
          timeframe: row.timeframe,
          strategy_family: row.strategy_family,
          alpha_core_hash: row.alpha_core_hash,
          core: plainObject(row.alpha_core_components_json)
        })),
        forward_failure_evidence_version: 1,
        cells
      };
    });

    return ok(dbResult || empty);
  }
);

registerTool(
  "strategy.record_filter_evaluation",
  {
    strategy_id: z.string().min(1),
    variant_id: z.string().min(1),
    condition_id: z.string().optional(),
    filter_name: z.string().min(1).default("combined_filter_package"),
    threshold_tested: z.string().default("UseFilters=true vs false"),
    backbone_only_metrics: z.record(z.unknown()),
    backbone_plus_filter_metrics: z.record(z.unknown()),
    threshold_stability: z.record(z.unknown()).default({}),
    accepted: z.boolean().default(false),
    rationale: z.string().default("")
  },
  async (record) => {
    const dbResult = await withDb(async (client) => {
      const strategyId = await optionalExistingStrategyId(client, record.strategy_id);
      const variantId = await optionalExistingVariantId(client, record.variant_id);
      if (!strategyId || !variantId) {
        throw new Error("strategy_id and variant_id must reference existing PostgreSQL records.");
      }
      const comparison = await dbUpsertFilterEvaluation(client, {
        ...record,
        strategy_id: strategyId,
        variant_id: variantId
      });
      return {
        configured: true,
        filter_evaluation_id: comparison.filter_evaluation_id,
        comparison
      };
    });
    return ok(dbResult || {
      configured: false,
      filter_evaluation_id: null,
      comparison: null
    });
  }
);

registerTool(
  "strategy.record_condition",
  {
    condition_id: z.string().optional(),
    strategy_id: z.string().min(1),
    variant_id: z.string().optional(),
    asset: z.string().min(1),
    timeframe: z.string().min(1),
    status: conditionStatusSchema.default("broad_approved"),
    default_parameters: z.record(z.unknown()).default({}),
    optimized_parameters: z.record(z.unknown()).default({}),
    final_parameters: z.record(z.unknown()).default({}),
    parameter_search_plan: z.record(z.unknown()).default({}),
    parameter_trait_curves: z.record(z.unknown()).default({}),
    filters: z.array(z.unknown()).default([]),
    broad_metrics: z.record(z.unknown()).default({}),
    broad_traits: z.record(z.unknown()).default({}),
    in_sample_metrics: z.record(z.unknown()).default({}),
    in_sample_traits: z.record(z.unknown()).default({}),
    forward_metrics: z.record(z.unknown()).default({}),
    forward_traits: z.record(z.unknown()).default({}),
    final_reoptimization_metrics: z.record(z.unknown()).default({}),
    final_mq5_cos_uri: z.string().default(""),
    final_mq5_sha256: z.string().default(""),
    final_file_name: z.string().default(""),
    evaluation: conditionEvaluationSchema
  },
  async (record) => {
    const dbResult = await withDbTransaction(async (client) => {
      const condition = await dbUpsertStrategyCondition(client, record);
      await client.query("UPDATE strategy SET updated_at = now() WHERE strategy_id = $1", [condition.strategy_id]);
      const evaluation = conditionEvaluation(record, condition, "broad_characterization");
      const lifecycle = await dbReconcileStrategyLifecycle(
        client,
        condition.strategy_id,
        `Condition ${condition.condition_id} recorded as ${condition.status}.`
      );
      const lesson = await dbWriteConditionEvaluationLesson(client, condition, evaluation);
      await dbWriteWorkflowEvent(client, {
        event_id: idFromParts("event", [
          "strategy.record_condition",
          condition.condition_id,
          condition.variant_id,
          condition.status,
          evaluation.stage
        ]),
        strategy_id: condition.strategy_id,
        variant_id: condition.variant_id,
        state: "strategy.record_condition",
        status: "completed",
        payload_json: {
          condition_id: condition.condition_id,
          asset: condition.asset,
          timeframe: condition.timeframe,
          condition_status: condition.status,
          broad_metrics: record.broad_metrics,
          in_sample_metrics: record.in_sample_metrics,
          evaluation_stage: evaluation.stage,
          outcome: condition.status,
          reason: evaluation.reason,
          metrics: evaluation.metrics,
          empirical_evaluation: evaluation.empirical,
          learning_outcome_required: lesson?.causal_outcome_required === true,
          learning_outcome_lesson_id: lesson?.lesson_id || null
        }
      });
      return { condition, lifecycle, lesson };
    });
    const lessonProjection = dbResult?.lesson
      ? await projectAuthoritativeLesson(dbResult.lesson.lesson_id)
      : null;
    return ok({ ...dbResult, lesson_projection: lessonProjection });
  }
);

registerTool(
  "strategy.next_condition",
  {
    statuses: z.array(conditionStatusSchema).default(["broad_approved"]),
    limit: z.number().int().positive().max(1000).default(1),
    reconcile_broad_approved: z.boolean().default(true),
    include_rejected_lifecycle: z.boolean().default(false),
    near_miss_min_profit_factor: z.number().optional(),
    near_miss_broad_min_profit_factor: z.number().optional(),
    near_miss_broad_min_trade_count: z.number().int().positive().optional(),
    near_miss_optimization_min_profit_factor: z.number().optional(),
    near_miss_optimization_min_trade_count: z.number().int().positive().optional(),
    near_miss_forward_min_profit_factor: z.number().optional(),
    optimization_min_profit_factor: z.number().optional(),
    max_relative_drawdown_pct: z.number().optional(),
    risk_sizing_drawdown_max_multiplier: z.number().positive().optional(),
    risk_sizing_max_relative_drawdown_pct: z.number().positive().optional(),
    risk_sizing_only: z.boolean().default(false),
    cross_condition_adaptation_only: z.boolean().default(false),
    failed_refinement_cooldown_hours: z.number().nonnegative().default(0),
    failed_refinement_stage: z.string().min(1).optional(),
    max_refinement_variants_per_strategy: z.number().int().positive().max(1000).optional()
  },
  async ({
    statuses,
    limit,
    reconcile_broad_approved,
    include_rejected_lifecycle,
    near_miss_min_profit_factor,
    near_miss_broad_min_profit_factor,
    near_miss_broad_min_trade_count,
    near_miss_optimization_min_profit_factor,
    near_miss_optimization_min_trade_count,
    near_miss_forward_min_profit_factor,
    optimization_min_profit_factor,
    max_relative_drawdown_pct,
    risk_sizing_drawdown_max_multiplier,
    risk_sizing_max_relative_drawdown_pct,
    risk_sizing_only,
    cross_condition_adaptation_only,
    failed_refinement_cooldown_hours,
    failed_refinement_stage,
    max_refinement_variants_per_strategy
  }) => {
    const dbResult = await withDb(async (client) => {
      const reconciled_conditionless_strategy_ids = (await dbRejectConditionlessFailedCandidates(client, {
        minAgeMinutes: 30,
        reason: "Automatic lifecycle cleanup: candidate has no condition rows and broad characterization failed."
      })).map((item) => item.strategy_id);
      const reconciled_condition_ids = reconcile_broad_approved
        ? await reconcileBroadApprovedConditions(client)
        : [];
      const refinementCap = Number.isFinite(max_refinement_variants_per_strategy)
        ? Number(max_refinement_variants_per_strategy)
        : null;
      if (cross_condition_adaptation_only) {
        const candidates = await client.query(crossConditionAdaptationQuery, [
          near_miss_broad_min_profit_factor ?? 1.1,
          near_miss_broad_min_trade_count ?? 400,
          failed_refinement_cooldown_hours,
          Math.min(limit * 25, 250),
          near_miss_optimization_min_profit_factor ?? 1.3,
          near_miss_optimization_min_trade_count ?? 400,
          max_relative_drawdown_pct ?? 40,
          refinementCap
        ]);
        return {
          reconciled_conditionless_strategy_ids, reconciled_condition_ids,
          conditions: candidates.rows.filter(condition => canRefineRejectedCondition(condition, refinementCap)).slice(0, limit)
        };
      }
      const broadFloor = Number.isFinite(near_miss_broad_min_trade_count)
        ? Number(near_miss_broad_min_trade_count)
        : 400;
      const optimizationFloor = Number.isFinite(near_miss_optimization_min_trade_count)
        ? Number(near_miss_optimization_min_trade_count)
        : 400;
      const maxRelativeDrawdown = Number.isFinite(max_relative_drawdown_pct) ? Number(max_relative_drawdown_pct) : 40;
      const riskSizingMaxDrawdown = Number.isFinite(risk_sizing_max_relative_drawdown_pct)
        ? Math.max(maxRelativeDrawdown, Number(risk_sizing_max_relative_drawdown_pct))
        : maxRelativeDrawdown * Math.max(1, Number.isFinite(risk_sizing_drawdown_max_multiplier) ? Number(risk_sizing_drawdown_max_multiplier) : 2.5);
      const failedRefinementCooldownHours = Number.isFinite(failed_refinement_cooldown_hours)
        ? Math.max(0, Number(failed_refinement_cooldown_hours))
        : 0;
      const failedRefinementStage = typeof failed_refinement_stage === "string" && failed_refinement_stage.trim()
        ? failed_refinement_stage.trim()
        : null;
      const nearMissThresholds = {
        broad_min_profit_factor: Number.isFinite(near_miss_broad_min_profit_factor) ? Number(near_miss_broad_min_profit_factor) : 1.1,
        broad_trade_floor: Math.max(1, Math.floor(broadFloor * 0.8)),
        broad_promotion_trade_floor: broadFloor,
        optimization_min_profit_factor: Number.isFinite(optimization_min_profit_factor) ? Number(optimization_min_profit_factor) : 1.3,
        optimization_near_miss_min_profit_factor: Number.isFinite(near_miss_optimization_min_profit_factor)
          ? Number(near_miss_optimization_min_profit_factor)
          : 1.2,
        optimization_trade_floor: Math.max(1, Math.floor(optimizationFloor * 0.8)),
        forward_near_miss_min_profit_factor: Number.isFinite(near_miss_forward_min_profit_factor)
          ? Number(near_miss_forward_min_profit_factor)
          : (Number.isFinite(near_miss_min_profit_factor) ? Number(near_miss_min_profit_factor) : 1.05),
        max_relative_drawdown_pct: maxRelativeDrawdown,
        risk_sizing_max_relative_drawdown_pct: riskSizingMaxDrawdown
      };
      // Overfetch rejected rows so capped refinements do not crowd out eligible near-miss work.
      const queryLimit = include_rejected_lifecycle && refinementCap
        ? Math.min(Math.max(limit * 25, limit), 250)
        : limit;
      const result = await client.query(
        `
          SELECT
            sc.*,
            s.name AS strategy_name,
            s.current_status AS lifecycle_status,
            sv.parent_variant_id,
            sv.variant_name,
            sv.strategy_family,
            sv.change_rationale,
            COALESCE(sv.research_metadata_json->'parameter_manifest',sv.parameter_manifest_json) AS parameter_manifest_json,
            sv.backbone_filter_manifest_json,
            sv.mq5_cos_uri,
            sv.mq5_sha256,
            COALESCE(sv.research_metadata_json->'source_verification',sv.source_verification_json) AS source_verification_json,
            COALESCE(sv.research_source_sha256,sv.source_verified_sha256) AS source_verified_sha256,
            sv.source_verified_at
          FROM strategy_condition sc
          JOIN strategy s ON s.strategy_id = sc.strategy_id
          LEFT JOIN strategy_variant sv ON sv.variant_id = sc.variant_id
          WHERE sc.status = ANY($1)
            AND (
              (${conditionResearchEligibilitySql})
              AND (sc.status <> 'rejected' OR $3::boolean)
            )
            AND (
              NOT $3::boolean
              OR $4::numeric IS NULL
              OR sc.in_sample_profit_factor >= $4::numeric
              OR sc.forward_profit_factor >= $4::numeric
              OR sc.broad_profit_factor >= $4::numeric
            )
            AND (
              NOT $14::boolean
              OR (
                (sc.forward_profit_factor IS NULL OR sc.forward_trade_count IS NULL OR sc.forward_trade_count <= 0)
                AND sc.in_sample_profit_factor >= $6::numeric
                AND sc.in_sample_trade_count >= $8::integer
                AND NULLIF(COALESCE(
                  sc.in_sample_metrics_json->>'relative_drawdown_pct',
                  sc.in_sample_metrics_json->>'equity_drawdown_relative',
                  sc.in_sample_metrics_json->>'balance_drawdown_relative',
                  sc.in_sample_metrics_json->>'max_relative_drawdown_pct'
                ), '')::numeric > $9::numeric
                AND NULLIF(COALESCE(
                  sc.in_sample_metrics_json->>'relative_drawdown_pct',
                  sc.in_sample_metrics_json->>'equity_drawdown_relative',
                  sc.in_sample_metrics_json->>'balance_drawdown_relative',
                  sc.in_sample_metrics_json->>'max_relative_drawdown_pct'
                ), '')::numeric <= $13::numeric
              )
            )
            AND (
              NOT $3::boolean
              OR (
                sc.forward_profit_factor >= $5::numeric
                AND sc.forward_trade_count > 0
                AND (
                  sc.in_sample_profit_factor >= $6::numeric
                  OR sc.in_sample_robust_factor > 0
                )
              )
              OR (
                (sc.forward_profit_factor IS NULL OR sc.forward_trade_count IS NULL OR sc.forward_trade_count <= 0)
                AND sc.in_sample_profit_factor >= $7::numeric
                AND sc.in_sample_trade_count >= $8::integer
                AND (
                  NULLIF(COALESCE(
                    sc.in_sample_metrics_json->>'relative_drawdown_pct',
                    sc.in_sample_metrics_json->>'equity_drawdown_relative',
                    sc.in_sample_metrics_json->>'balance_drawdown_relative',
                    sc.in_sample_metrics_json->>'max_relative_drawdown_pct'
                  ), '')::numeric IS NULL
                  OR NULLIF(COALESCE(
                    sc.in_sample_metrics_json->>'relative_drawdown_pct',
                    sc.in_sample_metrics_json->>'equity_drawdown_relative',
                    sc.in_sample_metrics_json->>'balance_drawdown_relative',
                    sc.in_sample_metrics_json->>'max_relative_drawdown_pct'
                  ), '')::numeric <= $9::numeric
                )
              )
              OR (
                (sc.forward_profit_factor IS NULL OR sc.forward_trade_count IS NULL OR sc.forward_trade_count <= 0)
                AND sc.in_sample_profit_factor >= $6::numeric
                AND sc.in_sample_trade_count >= $8::integer
                AND NULLIF(COALESCE(
                  sc.in_sample_metrics_json->>'relative_drawdown_pct',
                  sc.in_sample_metrics_json->>'equity_drawdown_relative',
                  sc.in_sample_metrics_json->>'balance_drawdown_relative',
                  sc.in_sample_metrics_json->>'max_relative_drawdown_pct'
                ), '')::numeric > $9::numeric
                AND NULLIF(COALESCE(
                  sc.in_sample_metrics_json->>'relative_drawdown_pct',
                  sc.in_sample_metrics_json->>'equity_drawdown_relative',
                  sc.in_sample_metrics_json->>'balance_drawdown_relative',
                  sc.in_sample_metrics_json->>'max_relative_drawdown_pct'
                ), '')::numeric <= $13::numeric
              )
              OR (
                (sc.forward_profit_factor IS NULL OR sc.forward_trade_count IS NULL OR sc.forward_trade_count <= 0)
                AND (sc.in_sample_profit_factor IS NULL OR sc.in_sample_trade_count IS NULL OR sc.in_sample_trade_count <= 0)
                AND sc.broad_profit_factor >= $10::numeric
                AND sc.broad_trade_count >= $11::integer
                AND sc.broad_trade_count < $12::integer
                AND (sc.broad_robust_factor IS NULL OR sc.broad_robust_factor > 0)
                AND (
                  NULLIF(COALESCE(
                    sc.broad_metrics_json->>'relative_drawdown_pct',
                    sc.broad_metrics_json->>'equity_drawdown_relative',
                    sc.broad_metrics_json->>'balance_drawdown_relative',
                    sc.broad_metrics_json->>'max_relative_drawdown_pct'
                  ), '')::numeric IS NULL
                  OR NULLIF(COALESCE(
                    sc.broad_metrics_json->>'relative_drawdown_pct',
                    sc.broad_metrics_json->>'equity_drawdown_relative',
                    sc.broad_metrics_json->>'balance_drawdown_relative',
                    sc.broad_metrics_json->>'max_relative_drawdown_pct'
                  ), '')::numeric <= $9::numeric
                )
              )
            )
            AND (
              NOT $3::boolean
              OR NOT EXISTS (
                SELECT 1
                FROM strategy_variant child
                WHERE child.parent_variant_id = sc.variant_id
              )
            )
            AND (
              NOT $3::boolean OR $17::integer IS NULL OR $17 < 1
              OR NOT EXISTS (
                SELECT 1 FROM strategy_variant used
                WHERE used.strategy_id = sc.strategy_id
                  AND COALESCE(substring(used.variant_id FROM '(?i)V([0-9]+)$')::integer, 0) >= $17
              )
            )
            AND (
              $15::numeric <= 0
              OR NOT EXISTS (
                SELECT 1
                FROM workflow_event failed_refinement
                WHERE failed_refinement.strategy_id = sc.strategy_id
                  AND failed_refinement.state = 'autonomous_loop.refinement'
                  AND failed_refinement.status IN ('failed','skipped')
                  AND failed_refinement.payload_json->>'condition_id' = sc.condition_id
                  AND ($16::text IS NULL OR failed_refinement.payload_json->>'stage' = $16::text)
                  AND failed_refinement.created_at >= now() - ($15::numeric * interval '1 hour')
              )
            )
            AND (${refinementRetryEligibilitySql})
          ORDER BY
            CASE
              WHEN $3::boolean AND sc.forward_profit_factor >= $5::numeric AND sc.forward_trade_count > 0 THEN 0
              WHEN $3::boolean AND sc.in_sample_profit_factor >= $7::numeric AND sc.in_sample_trade_count >= $8::integer THEN 1
              WHEN $3::boolean THEN 2
              ELSE 0
            END ASC,
            CASE
              WHEN $3::boolean THEN COALESCE(sc.forward_robust_factor, sc.in_sample_robust_factor, sc.broad_robust_factor, 0)
              ELSE 0
            END DESC,
            CASE
              WHEN NOT $3::boolean AND sc.status = 'broad_approved'
                THEN CASE WHEN sc.updated_at <= now() - interval '72 hours' THEN 0 ELSE 1 END
              ELSE 0
            END ASC,
            CASE
              WHEN NOT $3::boolean AND sc.status = 'broad_approved' AND sc.updated_at <= now() - interval '72 hours'
                THEN sc.updated_at
              ELSE NULL
            END ASC NULLS LAST,
            CASE
              WHEN NOT $3::boolean AND sc.status = 'broad_approved' AND sc.updated_at > now() - interval '72 hours'
                THEN
                  COALESCE(sc.broad_profit_factor, 0) * 100
                  + LEAST(GREATEST(COALESCE(sc.broad_robust_factor, 0), 0), 20) * 1.5
                  + LEAST(COALESCE(sc.broad_trade_count, 0)::numeric / 400, 3) * 2
                  + LEAST(EXTRACT(EPOCH FROM (now() - sc.updated_at)) / 3600, 72) * 0.1
              ELSE NULL
            END DESC NULLS LAST,
            CASE
              WHEN NOT $3::boolean AND sc.status = 'optimized_passed' THEN sc.in_sample_robust_factor
              ELSE NULL
            END DESC NULLS LAST,
            CASE
              WHEN NOT $3::boolean AND sc.status = 'optimized_passed' THEN sc.in_sample_profit_factor
              ELSE NULL
            END DESC NULLS LAST,
            CASE
              WHEN NOT $3::boolean AND sc.status = 'optimized_passed' THEN sc.in_sample_trade_count
              ELSE NULL
            END DESC NULLS LAST,
            sc.updated_at ASC,
            sc.created_at ASC
          LIMIT $2
        `,
        [
          statuses,
          queryLimit,
          include_rejected_lifecycle,
          near_miss_min_profit_factor ?? null,
          nearMissThresholds.forward_near_miss_min_profit_factor,
          nearMissThresholds.optimization_min_profit_factor,
          nearMissThresholds.optimization_near_miss_min_profit_factor,
          nearMissThresholds.optimization_trade_floor,
          nearMissThresholds.max_relative_drawdown_pct,
          nearMissThresholds.broad_min_profit_factor,
          nearMissThresholds.broad_trade_floor,
          nearMissThresholds.broad_promotion_trade_floor,
          nearMissThresholds.risk_sizing_max_relative_drawdown_pct,
          risk_sizing_only,
          failedRefinementCooldownHours,
          failedRefinementStage,
          refinementCap
        ]
      );
      const conditions = include_rejected_lifecycle && refinementCap
        ? result.rows.filter((condition) => canRefineRejectedCondition(condition, refinementCap)).slice(0, limit)
        : result.rows;
      return {
        reconciled_conditionless_strategy_ids,
        reconciled_condition_ids,
        conditions
      };
    });
    return ok(dbResult || { reconciled_condition_ids: [], conditions: [] });
  }
);

function nextVariantIdLocal(variantId) {
  const value = String(variantId || "");
  const separated = value.match(/^(.*[-_])V(\d+)$/i);
  if (separated) return `${separated[1]}V${Number(separated[2]) + 1}`;
  const compact = value.match(/^(.*)V(\d+)$/i);
  if (compact) return `${compact[1]}V${Number(compact[2]) + 1}`;
  return `${value || "variant"}-V2`;
}

function variantNumberLocal(variantId) {
  const value = String(variantId || "");
  const separated = value.match(/(?:^|[-_])V(\d+)$/i);
  if (separated) return Number(separated[1]);
  const compact = value.match(/V(\d+)$/i);
  return compact ? Number(compact[1]) : null;
}

function canRefineRejectedCondition(condition, maxVariantsPerStrategy) {
  if (String(condition?.status || "").toLowerCase() !== "rejected") return true;
  const cap = Number(maxVariantsPerStrategy);
  if (!Number.isFinite(cap) || cap < 1) return true;
  const nextNumber = variantNumberLocal(nextVariantIdLocal(condition?.variant_id));
  return Number.isFinite(nextNumber) && nextNumber <= cap;
}

function runIdFromReportCosUri(uri) {
  const match = String(uri || "").match(/\/mt5_reports\/([^/]+)\//i);
  return match?.[1] || null;
}

registerTool(
  "strategy.final_reoptimization_incumbent",
  {
    strategy_id: z.string().min(1),
    condition_id: z.string().optional(),
    include_source: z.boolean().default(false)
  },
  async ({ strategy_id, condition_id, include_source }) => {
    const dbResult = await withDb(async (client) => {
      const result = await client.query(
        `
          SELECT event_id, variant_id, created_at, payload_json
          FROM workflow_event
          WHERE strategy_id = $1
            AND state = 'autonomous_loop.final_reoptimization'
            AND status = 'completed'
            AND payload_json->>'outcome' = 'stored_for_review'
            AND ($2::text IS NULL OR payload_json->>'condition_id' = $2)
          ORDER BY created_at ASC
        `,
        [strategy_id, condition_id || null]
      );

      let best = null;
      let skipped = 0;
      for (const row of result.rows) {
        const payload = row.payload_json && typeof row.payload_json === "object" ? row.payload_json : {};
        let sourceData;
        try {
          sourceData = await sourceTextFromFinalIncumbentPayload(payload);
        } catch (error) {
          sourceData = {
            source_text: "",
            source_path: "",
            source_sha256: "",
            source_origin: "unreadable",
            source_error: error instanceof Error ? error.message : String(error)
          };
        }
        const parameters = parseMqlInputDefaults(sourceData.source_text);
        if (!Object.keys(parameters).length) {
          skipped += 1;
          continue;
        }
        const reviewBundle = payload.review_bundle && typeof payload.review_bundle === "object" ? payload.review_bundle : {};
        const finalReport = payload.final_report_xml_artifact && typeof payload.final_report_xml_artifact === "object"
          ? payload.final_report_xml_artifact
          : {};
        const candidate = {
          event_id: row.event_id,
          strategy_id,
          condition_id: payload.condition_id || condition_id || null,
          variant_id: row.variant_id || reviewBundle.variant_id || null,
          created_at: row.created_at instanceof Date ? row.created_at.toISOString() : row.created_at,
          outcome: payload.outcome || "stored_for_review",
          reason: payload.reason || "",
          metrics: payload.metrics || {},
          metrics_summary: conditionMetricSummary(payload.metrics || {}),
          parameters,
          source_path: sourceData.source_path || null,
          source_origin: sourceData.source_origin,
          source_sha256: sourceData.source_sha256 || payload.final_mq5_sha256 || null,
          final_mq5_cos_uri: payload.final_mq5_cos_uri || null,
          final_mq5_sha256: payload.final_mq5_sha256 || sourceData.source_sha256 || null,
          final_file_name: payload.final_file_name || null,
          source_run_id: runIdFromReportCosUri(finalReport.cos_uri) || null,
          final_report_xml_artifact: finalReport.cos_uri ? finalReport : null,
          review_bundle: {
            source_cos_uri: reviewBundle.source_cos_uri || null,
            manifest_path: reviewBundle.manifest_path || null,
            bundle_dir: reviewBundle.bundle_dir || null
          }
        };
        if (include_source) candidate.source_text = sourceData.source_text;
        if (isBetterFinalIncumbent(candidate, best)) best = candidate;
      }

      return {
        incumbent: best,
        candidate_count: result.rowCount,
        considered_count: result.rowCount - skipped,
        skipped_count: skipped,
        selection_policy: "stored_for_review final events ranked by robust factor, profit factor, trade count, then lower relative drawdown"
      };
    });
    return ok(dbResult || {
      incumbent: null,
      candidate_count: 0,
      considered_count: 0,
      skipped_count: 0,
      reason: "database_not_configured"
    });
  }
);

registerTool(
  "strategy.update_condition",
  {
    condition_id: z.string().min(1),
    status: conditionStatusSchema.optional(),
    force_status: z.boolean().default(false),
    optimized_parameters: z.record(z.unknown()).optional(),
    final_parameters: z.record(z.unknown()).optional(),
    parameter_search_plan: z.record(z.unknown()).optional(),
    parameter_trait_curves: z.record(z.unknown()).optional(),
    in_sample_metrics: z.record(z.unknown()).optional(),
    in_sample_traits: z.record(z.unknown()).optional(),
    forward_metrics: z.record(z.unknown()).optional(),
    forward_traits: z.record(z.unknown()).optional(),
    final_reoptimization_metrics: z.record(z.unknown()).optional(),
    final_reoptimization_search_plan: z.record(z.unknown()).optional(),
    final_reoptimization_trait_curves: z.record(z.unknown()).optional(),
    final_mq5_cos_uri: z.string().optional(),
    final_mq5_sha256: z.string().optional(),
    final_file_name: z.string().optional(),
    reason: z.string().default(""),
    evaluation: conditionEvaluationSchema
  },
  async (patch) => {
    const dbResult = await withDbTransaction(async (client) => {
      const existing = await client.query("SELECT * FROM strategy_condition WHERE condition_id = $1 FOR UPDATE", [patch.condition_id]);
      if (!existing.rowCount) throw new Error(`condition_id not found: ${patch.condition_id}`);
      const current = existing.rows[0];
      if (current.result_selected && patch.status && patch.status !== "stored_for_review") {
        throw new Error("Selected result research evidence cannot be reset by an automatic condition update.");
      }
      const status = patch.status && (patch.force_status || shouldReplaceConditionStatus(current.status, patch.status))
        ? patch.status
        : current.status;
      const inSample = conditionMetricSummary(patch.in_sample_metrics);
      const forward = conditionMetricSummary(patch.forward_metrics);
      const result = await client.query(
        `
          UPDATE strategy_condition
          SET
            status = $2,
            optimized_parameters_json = CASE WHEN $3 THEN $4::jsonb ELSE optimized_parameters_json END,
            final_parameters_json = CASE WHEN $5 THEN $6::jsonb ELSE final_parameters_json END,
            parameter_search_plan_json = CASE WHEN $7 THEN $8::jsonb ELSE parameter_search_plan_json END,
            parameter_trait_curves_json = CASE WHEN $9 THEN $10::jsonb ELSE parameter_trait_curves_json END,
            in_sample_metrics_json = CASE WHEN $11 THEN $12::jsonb ELSE in_sample_metrics_json END,
            in_sample_profit_factor = CASE WHEN $11 THEN $13 ELSE in_sample_profit_factor END,
            in_sample_trade_count = CASE WHEN $11 THEN $14 ELSE in_sample_trade_count END,
            in_sample_robust_factor = CASE WHEN $11 THEN $15 ELSE in_sample_robust_factor END,
            in_sample_traits_json = CASE WHEN $16 THEN $17::jsonb ELSE in_sample_traits_json END,
            forward_metrics_json = CASE WHEN $18 THEN $19::jsonb ELSE forward_metrics_json END,
            forward_profit_factor = CASE WHEN $18 THEN $20 ELSE forward_profit_factor END,
            forward_trade_count = CASE WHEN $18 THEN $21 ELSE forward_trade_count END,
            forward_robust_factor = CASE WHEN $18 THEN $22 ELSE forward_robust_factor END,
            forward_traits_json = CASE WHEN $23 THEN $24::jsonb ELSE forward_traits_json END,
            final_reoptimization_metrics_json = CASE WHEN $25 THEN $26::jsonb ELSE final_reoptimization_metrics_json END,
            final_reoptimization_search_plan_json = CASE WHEN $27 THEN $28::jsonb ELSE final_reoptimization_search_plan_json END,
            final_reoptimization_trait_curves_json = CASE WHEN $29 THEN $30::jsonb ELSE final_reoptimization_trait_curves_json END,
            final_mq5_cos_uri = COALESCE($31, final_mq5_cos_uri),
            final_mq5_sha256 = COALESCE($32, final_mq5_sha256),
            final_file_name = COALESCE($33, final_file_name),
            updated_at = now()
          WHERE condition_id = $1
          RETURNING *
        `,
        [
          patch.condition_id,
          status,
          patch.optimized_parameters !== undefined,
          jsonb(patch.optimized_parameters),
          patch.final_parameters !== undefined,
          jsonb(patch.final_parameters),
          patch.parameter_search_plan !== undefined,
          jsonb(patch.parameter_search_plan),
          patch.parameter_trait_curves !== undefined,
          jsonb(patch.parameter_trait_curves),
          patch.in_sample_metrics !== undefined,
          jsonb(patch.in_sample_metrics),
          inSample.profit_factor,
          inSample.trade_count,
          inSample.robust_factor,
          patch.in_sample_traits !== undefined,
          jsonb(patch.in_sample_traits),
          patch.forward_metrics !== undefined,
          jsonb(patch.forward_metrics),
          forward.profit_factor,
          forward.trade_count,
          forward.robust_factor,
          patch.forward_traits !== undefined,
          jsonb(patch.forward_traits),
          patch.final_reoptimization_metrics !== undefined,
          jsonb(patch.final_reoptimization_metrics),
          patch.final_reoptimization_search_plan !== undefined,
          jsonb(patch.final_reoptimization_search_plan),
          patch.final_reoptimization_trait_curves !== undefined,
          jsonb(patch.final_reoptimization_trait_curves),
          patch.final_mq5_cos_uri || null,
          patch.final_mq5_sha256 || null,
          patch.final_file_name || null
        ]
      );
      let condition = result.rows[0];
      if (condition.status === "stored_for_review") {
        condition = await selectConditionResult(client,condition.condition_id);
        await recomputeMonthlyReturnCorrelations(client,condition.strategy_id);
      }
      await client.query("UPDATE strategy SET updated_at = now() WHERE strategy_id = $1", [condition.strategy_id]);
      const evaluation = conditionEvaluation(patch, condition, inferredConditionUpdateStage(patch, condition));
      const lifecycle = await dbReconcileStrategyLifecycle(
        client,
        condition.strategy_id,
        `Condition ${condition.condition_id} updated from ${current.status} to ${condition.status}. ${patch.reason || ""}`.trim()
      );
      const lesson = await dbWriteConditionEvaluationLesson(client, condition, evaluation);
      await dbWriteWorkflowEvent(client, {
        event_id: idFromParts("event", [
          "strategy.update_condition",
          condition.condition_id,
          condition.variant_id,
          condition.status,
          evaluation.stage
        ]),
        strategy_id: condition.strategy_id,
        variant_id: condition.variant_id,
        state: "strategy.update_condition",
        status: "completed",
        payload_json: {
          condition_id: condition.condition_id,
          old_status: current.status,
          new_status: condition.status,
          condition_status: condition.status,
          outcome: condition.status,
          evaluation_stage: evaluation.stage,
          reason: patch.reason,
          in_sample_metrics: patch.in_sample_metrics || null,
          forward_metrics: patch.forward_metrics || null,
          metrics: evaluation.metrics,
          empirical_evaluation: evaluation.empirical,
          learning_outcome_required: lesson?.causal_outcome_required === true,
          learning_outcome_lesson_id: lesson?.lesson_id || null
        }
      });
      return { condition, lifecycle, lesson };
    });
    const lessonProjection = dbResult?.lesson
      ? await projectAuthoritativeLesson(dbResult.lesson.lesson_id)
      : null;
    const correlationResult = dbResult?.condition?.strategy_id
      ? await withDb(async (client) => recomputeMonthlyReturnCorrelations(client, dbResult.condition.strategy_id))
          .catch((error) => ({ updated: false, error: sanitizeLogText(error instanceof Error ? error.message : String(error)) }))
      : null;
    return ok({
      ...dbResult,
      lesson_projection: lessonProjection,
      monthly_return_correlation: correlationResult
    });
  }
);

function researchSourceRow(row) {
  return {
    source_id: row.source_id,
    provider: row.provider,
    request_id: row.request_id,
    query: row.query,
    source_category: row.source_category,
    url: row.url,
    title: row.title,
    metadata: row.metadata_json || {},
    created_at: row.created_at instanceof Date ? row.created_at.toISOString() : row.created_at
  };
}

function researchQueryTerms(query) {
  const stopwords = new Set(["the", "and", "for", "with", "from", "that", "this", "are", "you", "what", "how", "why", "can", "into", "about"]);
  return [...new Set(
    String(query)
      .toLowerCase()
      .replace(/[^a-z0-9\s.-]/g, " ")
      .split(/\s+/)
      .map((term) => term.trim())
      .filter((term) => term.length >= 3 && !stopwords.has(term))
  )].slice(0, 6);
}

async function lookupResearchSources({ query, limit, maxAgeHours = 168, exactOnly = false, sourceCategory = null }) {
  const sources = await withDb(async (client) => {
    const params = [query, Math.max(1, Math.floor(maxAgeHours)), limit];
    const conditions = ["lower(query) = lower($1)"];
    let sourceCategoryClause = "";
    if (sourceCategory) {
      params.push(sourceCategory);
      sourceCategoryClause = `AND source_category = $${params.length}`;
    }
    if (!exactOnly) {
      for (const term of researchQueryTerms(query)) {
        params.push(`%${term}%`);
        const index = params.length;
        conditions.push(`query ILIKE $${index} OR title ILIKE $${index} OR url ILIKE $${index}`);
      }
    }
    const result = await client.query(
      `
        SELECT source_id, provider, request_id, query, source_category, url, title, metadata_json, created_at
        FROM research_source
        WHERE created_at >= now() - ($2::int * interval '1 hour')
          ${sourceCategoryClause}
          AND NOT (
            provider = 'unifuncs'
            AND source_category IN ('deep_search', 'deep_research')
            AND url IS NULL
            AND (
              COALESCE(metadata_json->>'response_shape', '') = 'object(error)'
              OR COALESCE(metadata_json->>'response_text_preview', '') = ''
            )
          )
          AND (${conditions.map((condition) => `(${condition})`).join(" OR ")})
        ORDER BY
          CASE WHEN lower(query) = lower($1) THEN 0 ELSE 1 END,
          created_at DESC
        LIMIT $3
      `,
      params
    );
    return result.rows.map(researchSourceRow);
  });
  return sources || [];
}

function unifuncsEfficiencyAdvice({ query, limit, cachedCount, paidProviderCalled, researchDepth }) {
  const terms = researchQueryTerms(query);
  const easyLookup = terms.length <= 4 && !/(latest|recent|current|today|yesterday|news|pricing|regulation|release|changelog|compare|comparison|deep|survey|sources?)/i.test(query);
  const expensiveDepth = researchDepth === "deep_search" || researchDepth === "deep_research";
  return {
    paid_provider_called: paidProviderCalled,
    cached_source_count: cachedCount,
    research_depth: researchDepth,
    estimated_reference_cost_usd: unifuncsEstimatedReferenceCost(researchDepth),
    easy_lookup_detected: easyLookup,
    recommendation: paidProviderCalled
      ? expensiveDepth
        ? "Use this only for strategy-relevant research that needs breadth, freshness, or multiple independent sources."
        : easyLookup
          ? "Prefer research.local_lookup or memory search for repeat/simple lookups before another UniFuncs call."
          : "Provider call was made; reuse persisted sources on follow-up queries when freshness is not required."
      : "Reused local research sources; no UniFuncs spend for this request."
  };
}

function unifuncsEstimatedReferenceCost(researchDepth) {
  if (researchDepth === "deep_research") return positiveNumber(process.env.TIRO_COST_UNIFUNCS_DEEP_RESEARCH_USD_PER_REQUEST, 0.5);
  if (researchDepth === "deep_search") return positiveNumber(process.env.TIRO_COST_UNIFUNCS_DEEP_SEARCH_USD_PER_REQUEST, 0.1);
  return null;
}

const UNIFUNCS_DEFAULT_DEEP_SEARCH_MODEL = "s3-pro";
const UNIFUNCS_DEFAULT_DEEP_RESEARCH_MODEL = "u3-pro";
const UNIFUNCS_DEFAULT_MAX_DEPTH = 5;

function unifuncsDepthConfig(researchDepth, modelOverride) {
  const baseUrl = (process.env.UNIFUNCS_BASE_URL || "https://api.unifuncs.com").replace(/\/+$/, "");
  if (researchDepth === "deep_search") {
    const transport = String(process.env.UNIFUNCS_DEEP_SEARCH_TRANSPORT || "async_task").trim().toLowerCase() === "legacy_chat"
      ? "legacy_chat"
      : "async_task";
    const model = modelOverride
      || (transport === "async_task" ? process.env.UNIFUNCS_DEEP_SEARCH_ASYNC_MODEL : null)
      || process.env.UNIFUNCS_DEEP_SEARCH_MODEL
      || UNIFUNCS_DEFAULT_DEEP_SEARCH_MODEL;
    return {
      baseUrl,
      method: "POST",
      path: transport === "async_task"
        ? process.env.UNIFUNCS_DEEP_SEARCH_CREATE_PATH || "/deepsearch/v1/create_task"
        : process.env.UNIFUNCS_DEEP_SEARCH_PATH || "/deepsearch/v1/chat/completions",
      queryPath: transport === "async_task"
        ? process.env.UNIFUNCS_DEEP_SEARCH_QUERY_PATH || "/deepsearch/v1/query_task"
        : null,
      transport,
      service: "deep_search",
      operation: "deep_search",
      sourceCategory: "deep_search",
      model,
      maxDepth: unifuncsMaxDepth(),
      timeoutMs: unifuncsTimeoutMs("UNIFUNCS_DEEP_SEARCH_TIMEOUT_MS", "UNIFUNCS_DEEP_SEARCH_TIMEOUT_SECONDS", 20 * 60 * 1000),
      createTimeoutMs: unifuncsTimeoutMs("UNIFUNCS_DEEP_SEARCH_CREATE_TIMEOUT_MS", "UNIFUNCS_DEEP_SEARCH_CREATE_TIMEOUT_SECONDS", 60 * 1000),
      pollRequestTimeoutMs: unifuncsTimeoutMs("UNIFUNCS_DEEP_SEARCH_POLL_REQUEST_TIMEOUT_MS", "UNIFUNCS_DEEP_SEARCH_POLL_REQUEST_TIMEOUT_SECONDS", 30 * 1000),
      pollIntervalMs: Math.max(10, positiveInteger(process.env.UNIFUNCS_DEEP_SEARCH_POLL_INTERVAL_MS, 5000)),
      maxPollErrors: positiveInteger(process.env.UNIFUNCS_DEEP_SEARCH_MAX_POLL_ERRORS, 3)
    };
  }
  if (researchDepth === "deep_research") {
    const model = modelOverride || process.env.UNIFUNCS_DEEP_RESEARCH_MODEL || UNIFUNCS_DEFAULT_DEEP_RESEARCH_MODEL;
    return {
      baseUrl,
      method: "POST",
      path: process.env.UNIFUNCS_DEEP_RESEARCH_PATH || "/deepresearch/v1/chat/completions",
      service: "deep_research",
      operation: "deep_research",
      sourceCategory: "deep_research",
      model,
      maxDepth: unifuncsMaxDepth(),
      timeoutMs: unifuncsTimeoutMs("UNIFUNCS_DEEP_RESEARCH_TIMEOUT_MS", "UNIFUNCS_DEEP_RESEARCH_TIMEOUT_SECONDS", 15 * 60 * 1000)
    };
  }
  return {
    baseUrl,
    method: "GET",
    path: process.env.UNIFUNCS_SEARCH_PATH || "/api/web-search/search",
    service: "web_search",
    operation: "search",
    sourceCategory: "web_search",
    model: null,
    timeoutMs: unifuncsTimeoutMs("UNIFUNCS_SEARCH_TIMEOUT_MS", "UNIFUNCS_SEARCH_TIMEOUT_SECONDS", 30 * 1000)
  };
}

function unifuncsMaxDepth() {
  const configured = Number(process.env.UNIFUNCS_MAX_DEPTH || process.env.UNIFUNCS_DEEP_MAX_DEPTH || UNIFUNCS_DEFAULT_MAX_DEPTH);
  if (!Number.isFinite(configured) || configured <= 0) return UNIFUNCS_DEFAULT_MAX_DEPTH;
  return Math.max(1, Math.min(UNIFUNCS_DEFAULT_MAX_DEPTH, Math.floor(configured)));
}

function unifuncsEffectiveMaxDepth(config, requestedMaxDepth) {
  if (config.service !== "deep_search" && config.service !== "deep_research") return undefined;
  const maxDepth = Number(config.maxDepth || UNIFUNCS_DEFAULT_MAX_DEPTH);
  const requested = Number(requestedMaxDepth);
  if (!Number.isFinite(requested) || requested <= 0) return maxDepth;
  return Math.max(1, Math.min(maxDepth, Math.floor(requested)));
}

function unifuncsTimeoutMs(msKey, secondsKey, fallbackMs) {
  const explicitMs = Number(process.env[msKey]);
  if (Number.isFinite(explicitMs) && explicitMs > 0) return Math.floor(explicitMs);
  const explicitSeconds = Number(process.env[secondsKey]);
  if (Number.isFinite(explicitSeconds) && explicitSeconds > 0) return Math.floor(explicitSeconds * 1000);
  return fallbackMs;
}

function unifuncsUrl(config) {
  return new URL(`${config.baseUrl}${config.path.startsWith("/") ? config.path : `/${config.path}`}`);
}

function addOptionalBodyField(body, key, value) {
  const normalized = Array.isArray(value)
    ? value.map((item) => String(item).trim()).filter(Boolean)
    : value;
  if (normalized === undefined || normalized === null || normalized === "") return;
  if (Array.isArray(normalized) && normalized.length === 0) return;
  body[key] = normalized;
}

class UniFuncsProviderResponseError extends Error {
  constructor(message, data = {}) {
    super(message);
    this.name = "UniFuncsProviderResponseError";
    this.data = data;
  }
}

function unifuncsRequest(config, {
  query,
  limit,
  freshness,
  include_images,
  introduction,
  language,
  reference_style,
  max_depth,
  domain_scope,
  domain_blacklist,
  output_prompt,
  important_urls,
  important_keywords,
  important_prompt,
  output_type,
  output_length,
  plan_approval
}) {
  const url = unifuncsUrl(config);
  const headers = {
    "Authorization": `Bearer ${process.env.UNIFUNCS_API_KEY}`,
    "Accept": "application/json"
  };
  if (config.service === "web_search") {
    url.searchParams.set("query", query);
    url.searchParams.set("q", query);
    url.searchParams.set("limit", String(limit));
    url.searchParams.set("count", String(limit));
    if (freshness) url.searchParams.set("freshness", freshness);
    if (include_images !== undefined) url.searchParams.set("includeImages", include_images ? "true" : "false");
    return {
      url,
      init: { method: "GET", headers }
    };
  }

  const body = {
    model: config.model,
    messages: [
      {
        role: "user",
        content: query
      }
    ]
  };
  if (config.transport !== "async_task") body.stream = false;
  const effectiveMaxDepth = unifuncsEffectiveMaxDepth(config, max_depth);
  if (config.transport === "async_task") {
    addOptionalBodyField(body, "introduction", introduction);
    if (language && language !== "auto") addOptionalBodyField(body, "language", language);
    addOptionalBodyField(body, "reference_style", reference_style || "link");
    addOptionalBodyField(body, "content_verification", true);
    addOptionalBodyField(body, "max_depth", effectiveMaxDepth);
    addOptionalBodyField(body, "domain_scope", domain_scope);
    addOptionalBodyField(body, "domain_blacklist", domain_blacklist);
    addOptionalBodyField(body, "output_prompt", output_prompt);
    addOptionalBodyField(body, "important_urls", important_urls);
    addOptionalBodyField(body, "important_keywords", important_keywords);
    addOptionalBodyField(body, "important_prompt", important_prompt);
    if (output_length !== undefined) addOptionalBodyField(body, "output_length", Math.max(1000, Number(output_length)));
  } else {
    addOptionalBodyField(body, "introduction", introduction);
    if (language && language !== "auto") addOptionalBodyField(body, "language", language);
    addOptionalBodyField(body, "reference_style", reference_style);
    addOptionalBodyField(body, "max_depth", effectiveMaxDepth);
    addOptionalBodyField(body, "domain_scope", domain_scope);
    addOptionalBodyField(body, "domain_blacklist", domain_blacklist);
    addOptionalBodyField(body, "output_prompt", output_prompt);
    addOptionalBodyField(body, "important_urls", important_urls);
    addOptionalBodyField(body, "important_keywords", important_keywords);
    addOptionalBodyField(body, "important_prompt", important_prompt);
    if (config.service === "deep_research") {
      addOptionalBodyField(body, "output_type", output_type);
      addOptionalBodyField(body, "output_length", output_length);
      if (plan_approval !== undefined) addOptionalBodyField(body, "plan_approval", Boolean(plan_approval));
    }
  }
  return {
    url,
    init: {
      method: "POST",
      headers: {
        ...headers,
        "Content-Type": "application/json"
      },
      body: JSON.stringify(body)
    }
  };
}

async function unifuncsExecuteRequest(config, request, context = {}) {
  if (config.transport !== "async_task") {
    return fetchJson(request.url, request.init, config.timeoutMs);
  }

  const created = await fetchJson(request.url, request.init, Math.min(config.createTimeoutMs, config.timeoutMs));
  const createProblem = unifuncsProviderProblem(created);
  if (createProblem) {
    throw new UniFuncsProviderResponseError("UniFuncs provider returned an error response.", {
      provider_error: createProblem,
      response_shape: shapeOf(created?.data ?? created)
    });
  }
  const taskId = created?.data?.task_id || created?.data?.taskId || created?.task_id || created?.taskId;
  if (!taskId) {
    throw new UniFuncsProviderResponseError("UniFuncs Deep Search did not return a task ID.", {
      response_shape: shapeOf(created?.data ?? created)
    });
  }

  const queryPath = config.queryPath.startsWith("/") ? config.queryPath : `/${config.queryPath}`;
  const queryUrl = new URL(`${config.baseUrl}${queryPath}`);
  queryUrl.searchParams.set("task_id", String(taskId));
  const deadline = Date.now() + config.timeoutMs;
  let pollErrors = 0;
  let pollCount = 0;
  while (Date.now() < deadline) {
    if (pollCount > 0) {
      await new Promise((resolveWait) => setTimeout(resolveWait, Math.min(config.pollIntervalMs, Math.max(1, deadline - Date.now()))));
    }
    pollCount += 1;
    let polled;
    try {
      polled = await fetchJson(
        queryUrl,
        { method: "GET", headers: request.init.headers },
        Math.min(config.pollRequestTimeoutMs, Math.max(1, deadline - Date.now()))
      );
      pollErrors = 0;
    } catch (error) {
      pollErrors += 1;
      if (pollErrors >= config.maxPollErrors || Date.now() >= deadline) throw error;
      continue;
    }

    const providerProblem = unifuncsProviderProblem(polled);
    if (providerProblem) {
      throw new UniFuncsProviderResponseError("UniFuncs provider returned an error response.", {
        provider_error: providerProblem,
        task_id: String(taskId),
        response_shape: shapeOf(polled?.data ?? polled)
      });
    }
    const status = String(polled?.data?.status || polled?.status || "").trim().toLowerCase();
    context.progress?.("research.provider_poll", {
      service: config.service,
      task_id: String(taskId),
      status: status || "unknown",
      poll_count: pollCount
    });
    if (["completed", "complete", "succeeded", "success", "done"].includes(status)) return polled;
    if (["failed", "failure", "error", "cancelled", "canceled", "expired"].includes(status)) {
      throw new UniFuncsProviderResponseError(`UniFuncs Deep Search task ended with status ${status}.`, {
        task_id: String(taskId),
        task_status: status,
        response_shape: shapeOf(polled?.data ?? polled)
      });
    }
    if (!status && unifuncsTextOutput(polled)) return polled;
  }

  throw new UniFuncsProviderResponseError("UniFuncs Deep Search task timed out while polling.", {
    task_id: String(taskId),
    timeout_ms: config.timeoutMs
  });
}

function unifuncsProviderRequestId(json, query) {
  return json.requestId || json.request_id || json.id || json.data?.requestId || json.data?.request_id || json.data?.task_id || json.task_id || idFromParts("unifuncs_request", [query, nowIso()]);
}

function unifuncsTextOutput(value) {
  if (!value) return "";
  if (typeof value === "string") return value;
  const direct = value.output_text || value.answer || value.content || value.text || value.summary || value.report;
  if (typeof direct === "string") return direct;
  const choiceContent = value.choices?.[0]?.message?.content || value.data?.choices?.[0]?.message?.content;
  if (typeof choiceContent === "string") return choiceContent;
  const dataText = value.data?.answer
    || value.data?.content
    || value.data?.text
    || value.data?.summary
    || value.data?.report
    || value.data?.result?.content
    || value.data?.result?.answer
    || value.data?.result?.text;
  if (typeof dataText === "string") return dataText;
  return "";
}

function unifuncsProviderProblem(json) {
  const data = json?.data ?? json;
  const error = json?.error || json?.errors || data?.error || data?.errors;
  if (error) {
    return typeof error === "string" ? error : JSON.stringify(error).slice(0, 500);
  }
  const code = json?.code ?? data?.code;
  if (code !== undefined && code !== null && ![0, "0", 200, "200", "ok", "OK", "success"].includes(code)) {
    return `provider returned non-success code ${code}`;
  }
  return "";
}

function urlsFromText(text, limit) {
  const urls = [];
  const seen = new Set();
  for (const match of String(text || "").matchAll(/https?:\/\/[^\s)\]}>,"]+/gi)) {
    const url = match[0].replace(/[.,;:!?]+$/g, "");
    if (!url || seen.has(url)) continue;
    seen.add(url);
    urls.push(url);
    if (urls.length >= limit) break;
  }
  return urls;
}

function hostTitle(url) {
  try {
    return new URL(url).hostname;
  } catch {
    return url;
  }
}

function unifuncsSourceCandidates(json, config, query, limit) {
  const data = json.data ?? json;
  const directCandidates = extractResearchSourceCandidates(data, limit);
  if (directCandidates.length > 0) return directCandidates;
  const text = unifuncsTextOutput(json);
  const urls = urlsFromText(text, limit);
  if (urls.length > 0) {
    return urls.map((url) => ({
      url,
      title: `${config.service} cited source: ${hostTitle(url)}`,
      metadata: {
        extracted_from: "provider_response_text",
        response_shape: shapeOf(data),
        response_text_preview: text.slice(0, 1200)
      }
    }));
  }
  return [{
    url: null,
    title: `UniFuncs ${config.service} response: ${query}`,
    metadata: {
      extracted_from: "provider_response",
      response_shape: shapeOf(data),
      response_text_preview: text ? text.slice(0, 4000) : null
    }
  }];
}

function unifuncsResponseQuality(sourceCandidates, { query, researchDepth, language, researchGoal = "strategy_design" }) {
  const scored = (sourceCandidates || []).map((source) => unifuncsSourceQuality(source, query, language, researchGoal));
  const minScore = positiveNumber(process.env.TIRO_UNIFUNCS_MIN_SOURCE_QUALITY_SCORE, 2);
  const minUsable = researchDepth === "deep_research"
    ? positiveInteger(process.env.TIRO_UNIFUNCS_DEEP_RESEARCH_MIN_USABLE_SOURCES, positiveInteger(process.env.TIRO_UNIFUNCS_MIN_USABLE_SOURCES, 2))
    : positiveInteger(process.env.TIRO_UNIFUNCS_DEEP_SEARCH_MIN_USABLE_SOURCES, positiveInteger(process.env.TIRO_UNIFUNCS_MIN_USABLE_SOURCES, 2));
  const usable = scored.filter((item) => item.score >= minScore);
  const targetMet = usable.length >= minUsable;
  return {
    accepted: usable.length > 0,
    target_met: targetMet,
    partially_accepted: usable.length > 0 && !targetMet,
    min_source_quality_score: minScore,
    min_usable_sources: minUsable,
    usable_source_count: usable.length,
    source_count: scored.length,
    average_score: scored.length
      ? Number((scored.reduce((sum, item) => sum + item.score, 0) / scored.length).toFixed(3))
      : 0,
    sources: scored
  };
}

function unifuncsSourceQuality(source, query, language = "auto", researchGoal = "strategy_design") {
  const metadata = plainObject(source?.metadata);
  const url = source?.url || metadata.url || metadata.link || "";
  const host = hostTitle(url).toLowerCase();
  const text = [
    source?.title,
    metadata.title,
    metadata.name,
    metadata.snippet,
    metadata.summary,
    metadata.content,
    metadata.response_text_preview
  ].filter(Boolean).join("\n");
  const lower = text.toLowerCase();
  const lowerQuery = String(query || "").toLowerCase();
  const reasons = [];
  let score = 0;
  const observationGoal = researchGoal === "market_observations";

  if (!observationGoal && /mql5\.com|strategyquant\.com|arxiv\.org|ssrn\.com|quantpedia|quantstart|pyquantlab/i.test(host)) {
    score += 2;
    reasons.push("credible_strategy_or_research_domain");
  }
  if (/youtube\.com|reddit\.com|tradingview\.com|fxroboteasy\.com|wemastertrade\.com|nurp\.com|capital\.com|investing\.com|indicatorvault\.com|mondfx\.com/i.test(host)) {
    score -= 2;
    reasons.push("generic_vendor_social_or_low_signal_domain");
  }
  if (observationGoal) {
    if (/\b(empirical|observations?|evidence|inventory|liquidity|participation|order flow|price discovery|price adjustment|price impact|market microstructure|transaction costs?|forced execution)\b/i.test(lower)) {
      score += 1.5;
      reasons.push("contains_market_observation_terms");
    } else reasons.push("missing_market_observation_terms");
    if (/\b(sample|dataset|methodology|regression|measured|experiment|statistical|transaction records?)\b/i.test(lower)) {
      score += 0.5;
      reasons.push("describes_empirical_evidence_or_method");
    }
  } else if (/\b(entry|exit|filter|stop|session|atr|adx|rsi|bollinger|breakout|retest|mean reversion|range|backtest|mql5|expert advisor)\b/i.test(lower)) {
    score += 1.5;
    reasons.push("contains_rule_or_backtest_terms");
  } else {
    reasons.push("missing_rule_or_backtest_terms");
  }
  for (const term of ["mt5", "mql5", "expert advisor", "backtest", "spread", "session", "volatility", "mean reversion", "breakout", "retest"]) {
    if (lowerQuery.includes(term) && lower.includes(term)) score += 0.35;
  }
  const queryAsset = lowerQuery.match(/\b(xauusd|eurusd|gbpusd|usdjpy|ustec|us500|us30|btcusd)\b/i)?.[1]?.toLowerCase();
  if (queryAsset && lower.includes(queryAsset)) score += 0.5;
  const textLength = text.trim().length;
  if (textLength >= 900) score += 0.5;
  if (textLength < 180) {
    score -= 1;
    reasons.push("too_little_source_text");
  }
  if (language === "en" && nonLatinLetterRatio(text) > positiveNumber(process.env.TIRO_UNIFUNCS_NON_LATIN_LETTER_RATIO_LIMIT, 0.2)) {
    score -= 1;
    reasons.push("non_english_heavy_content");
  }

  return {
    url: url || null,
    title: source?.title || metadata.title || metadata.name || url || null,
    score: Number(score.toFixed(3)),
    reasons
  };
}

function unifuncsActionableSummary(source, query, maxLength = 900) {
  const metadata = plainObject(source?.metadata);
  const text = [
    metadata.actionable_summary,
    metadata.summary,
    metadata.snippet,
    metadata.content,
    metadata.response_text_preview,
    source?.title
  ].filter(Boolean).join("\n");
  const clean = compactText(text, 8000);
  if (!clean) return "";
  const queryTerms = researchQueryTerms(query);
  const sentences = clean
    .split(/(?<=[.!?])\s+|\n+/)
    .map((line) => line.replace(/\s+/g, " ").trim())
    .filter(Boolean);
  const ranked = sentences
    .map((sentence) => ({
      sentence,
      score: actionableSentenceScore(sentence, queryTerms)
    }))
    .sort((a, b) => b.score - a.score);
  const selected = ranked
    .filter((item) => item.score > 0)
    .slice(0, 5)
    .map((item) => item.sentence);
  return compactText((selected.length ? selected : sentences.slice(0, 3)).join(" "), maxLength);
}

function actionableSentenceScore(sentence, queryTerms) {
  const lower = sentence.toLowerCase();
  let score = 0;
  for (const term of queryTerms || []) {
    if (lower.includes(term.toLowerCase())) score += 1;
  }
  if (/\b(entry|exit|filter|stop|session|atr|adx|rsi|bollinger|breakout|retest|mean reversion|range|backtest|drawdown|profit factor|spread)\b/i.test(sentence)) {
    score += 2;
  }
  if (sentence.length > 500) score -= 1;
  return score;
}

function nonLatinLetterRatio(value) {
  const text = String(value || "");
  if (!text) return 0;
  const letters = text.match(/\p{L}/gu) || [];
  if (letters.length < 20) return 0;
  const nonLatinLetters = letters.filter((char) => !/\p{Script=Latin}/u.test(char)).length;
  return nonLatinLetters / letters.length;
}

const commaListInputSchema = z.union([z.string(), z.array(z.string())]).optional();

registerTool(
  "research.local_lookup",
  {
    query: z.string().min(1),
    limit: z.number().int().positive().max(20).default(5),
    max_age_hours: z.number().int().positive().max(24 * 90).default(24 * 14),
    exact_only: z.boolean().default(false)
  },
  async ({ query, limit, max_age_hours, exact_only }) => {
    const sources = await lookupResearchSources({ query, limit, maxAgeHours: max_age_hours, exactOnly: exact_only });
    return ok({
      query,
      limit,
      max_age_hours,
      exact_only,
      paid_provider_called: false,
      source_ids: sources.map((source) => source.source_id),
      source_count: sources.length,
      sources,
      advice: unifuncsEfficiencyAdvice({
        query,
        limit,
        cachedCount: sources.length,
        paidProviderCalled: false,
        researchDepth: "local_lookup"
      })
    });
  }
);

registerTool(
  "research.web_search",
  {
    query: z.string().min(1),
    limit: z.number().int().positive().max(20).default(5),
    reuse_cache: z.boolean().default(true),
    force_refresh: z.boolean().default(false),
    cache_ttl_hours: z.number().int().positive().max(24 * 90).default(24 * 7),
    min_cached_sources: z.number().int().nonnegative().max(20).default(1),
    research_depth: z.enum(["web_search", "deep_search", "deep_research"]).default("web_search"),
    research_goal: z.enum(["strategy_design", "market_observations"]).default("strategy_design"),
    cost_justification: z.string().optional(),
    model: z.string().min(1).optional(),
    freshness: z.enum(["Day", "Week", "Month", "Year"]).optional(),
    include_images: z.boolean().optional(),
    introduction: z.string().optional(),
    language: z.enum(["auto", "zh", "en"]).default("auto"),
    reference_style: z.enum(["link", "character", "hidden"]).optional(),
    max_depth: z.number().int().positive().max(100).optional(),
    domain_scope: commaListInputSchema,
    domain_blacklist: commaListInputSchema,
    output_prompt: z.string().optional(),
    important_urls: commaListInputSchema,
    important_keywords: commaListInputSchema,
    important_prompt: z.string().optional(),
    output_type: z.enum(["report", "summary", "wechat-article", "xiaohongshu-article", "toutiao-article", "zhihu-article", "zhihu-answer", "weibo-article"]).optional(),
    output_length: z.number().int().positive().max(50000).optional(),
    plan_approval: z.boolean().optional()
  },
  async ({
    query,
    limit,
    reuse_cache,
    force_refresh,
    cache_ttl_hours,
    min_cached_sources,
    research_depth,
    research_goal,
    cost_justification,
    model,
    freshness,
    include_images,
    introduction,
    language,
    reference_style,
    max_depth,
    domain_scope,
    domain_blacklist,
    output_prompt,
    important_urls,
    important_keywords,
    important_prompt,
    output_type,
    output_length,
    plan_approval
  }, context = {}) => {
    context.progress?.("research.prepare", { query, limit, research_depth });
    const researchConfig = unifuncsDepthConfig(research_depth, model);
    if ((research_depth === "deep_search" || research_depth === "deep_research") && (!cost_justification || cost_justification.trim().length < 20)) {
      return fail("Expensive UniFuncs research requires a short cost justification.", {
        research_depth,
        estimated_reference_cost_usd: unifuncsEstimatedReferenceCost(research_depth),
        guidance: "Use research.local_lookup and ordinary web_search first unless freshness or breadth genuinely matters."
      });
    }
    if (reuse_cache && !force_refresh && min_cached_sources > 0) {
      context.progress?.("research.cache_lookup", { query, limit, research_depth, cache_ttl_hours });
      const cachedSources = await lookupResearchSources({
        query,
        limit,
        maxAgeHours: cache_ttl_hours,
        exactOnly: true,
        sourceCategory: researchConfig.sourceCategory
      });
      if (cachedSources.length >= Math.min(limit, min_cached_sources)) {
        return ok({
          query,
          limit,
          provider: "local_cache",
          service: researchConfig.service,
          source_category: researchConfig.sourceCategory,
          research_depth,
          paid_provider_called: false,
          request_id: cachedSources[0]?.request_id || null,
          source_ids: cachedSources.map((source) => source.source_id),
          source_count: cachedSources.length,
          data: cachedSources,
          efficiency: unifuncsEfficiencyAdvice({
            query,
            limit,
            cachedCount: cachedSources.length,
            paidProviderCalled: false,
            researchDepth: research_depth
          })
        });
      }
    }
    requireEnv(["UNIFUNCS_API_KEY"]);
    const effectiveMaxDepth = unifuncsEffectiveMaxDepth(researchConfig, max_depth);
    context.progress?.("research.provider_request", {
      query,
      limit,
      research_depth,
      service: researchConfig.service,
      model: researchConfig.model || null,
      transport: researchConfig.transport || null,
      max_depth: effectiveMaxDepth || null,
      timeout_ms: researchConfig.timeoutMs
    });
    const request = unifuncsRequest(researchConfig, {
      query,
      limit,
      freshness,
      include_images,
      introduction,
      language,
      reference_style,
      max_depth: effectiveMaxDepth,
      domain_scope,
      domain_blacklist,
      output_prompt,
      important_urls,
      important_keywords,
      important_prompt,
      output_type,
      output_length,
      plan_approval
    });
    let json;
    try {
      json = await budget.guard(
        {
          provider: "unifuncs",
          service: researchConfig.service,
          operation: researchConfig.operation,
          force_record: true,
          usage: {
            request_units: 1,
            query_chars: query.length,
            limit,
            model: researchConfig.model || undefined
          },
          metadata: {
            query_sha256: sha256Text(query).slice(0, 24),
            limit,
            research_depth,
            model: researchConfig.model || null,
            transport: researchConfig.transport || null,
            max_depth: effectiveMaxDepth || null,
            endpoint_path_sha256: sha256Text(researchConfig.path).slice(0, 16),
            smoke_marker: /smoke/i.test(query) ? "smoke_query" : null,
            cost_justification_sha256: cost_justification ? sha256Text(cost_justification).slice(0, 24) : null
          }
        },
        async () => {
          const response = await unifuncsExecuteRequest(researchConfig, request, context);
          const providerProblem = unifuncsProviderProblem(response);
          if (providerProblem) {
            throw new UniFuncsProviderResponseError("UniFuncs provider returned an error response.", {
              provider_error: providerProblem,
              response_shape: shapeOf(response.data ?? response)
            });
          }
          const responseSourceCandidates = unifuncsSourceCandidates(response, researchConfig, query, limit);
          if ((research_depth === "deep_search" || research_depth === "deep_research")
            && !responseSourceCandidates.some((source) => source.url)) {
            throw new UniFuncsProviderResponseError("UniFuncs deep research returned no source URLs.", {
              response_shape: shapeOf(response.data ?? response),
              response_text_preview: unifuncsTextOutput(response).slice(0, 1000)
            });
          }
          const quality = unifuncsResponseQuality(responseSourceCandidates, { query, researchDepth: research_depth, language });
          if ((research_depth === "deep_search" || research_depth === "deep_research")
            && !/smoke/i.test(query)
            && !quality.accepted) {
            throw new UniFuncsProviderResponseError("UniFuncs deep research response returned no individually usable sources.", {
              response_shape: shapeOf(response.data ?? response),
              response_quality: quality,
              response_text_preview: unifuncsTextOutput(response).slice(0, 1000)
            });
          }
          return response;
        },
        {
          actualUsage: (response) => ({
            provider_request_id: response?.requestId
              || response?.request_id
              || response?.id
              || response?.data?.request_id
              || response?.data?.task_id
              || response?.task_id
              || null
          })
        }
      );
    } catch (error) {
      if (error instanceof UniFuncsProviderResponseError) {
        return fail(error.message, {
          provider: "unifuncs",
          service: researchConfig.service,
          research_depth,
          model: researchConfig.model || null,
          max_depth: effectiveMaxDepth || null,
          ...error.data
        });
      }
      throw error;
    }
    context.progress?.("research.provider_response", { query, research_depth });
    const providerRequestId = unifuncsProviderRequestId(json, query);
    const sourceCandidates = unifuncsSourceCandidates(json, researchConfig, query, limit);
    const responseQuality = unifuncsResponseQuality(sourceCandidates, { query, researchDepth: research_depth, language, researchGoal: research_goal });
    const shouldFilterByQuality = (research_depth === "deep_search" || research_depth === "deep_research") && !/smoke/i.test(query);
    const persistedCandidates = shouldFilterByQuality
      ? sourceCandidates.filter((_source, index) => responseQuality.sources[index]?.score >= responseQuality.min_source_quality_score)
      : sourceCandidates;
    context.progress?.("research.persist_sources", { query, research_depth, source_count: persistedCandidates.length });
    const dbResult = await withDb(async (client) => {
      const sourceIds = [];
      for (const row of persistedCandidates.slice(0, limit)) {
        const sourceQuality = unifuncsSourceQuality(row, query, language, research_goal);
        const metadata = {
          ...(row.metadata || {}),
          actionable_summary: unifuncsActionableSummary(row, query),
          quality_score: sourceQuality.score,
          quality_reasons: sourceQuality.reasons,
          response_quality: responseQuality,
          research_goal,
          research_depth,
          source_category: researchConfig.sourceCategory,
          model: researchConfig.model || null,
          transport: researchConfig.transport || null,
          max_depth: effectiveMaxDepth || null,
          endpoint_path: researchConfig.path,
          provider_response_shape: shapeOf(json.data ?? json)
        };
        const rowIdentity = row.url || row.title || JSON.stringify(row.metadata || {}).slice(0, 200);
        const sourceId = idFromParts("source", ["unifuncs", providerRequestId, query, rowIdentity]);
        await client.query(
          `
            INSERT INTO research_source (source_id, provider, request_id, query, source_category, url, title, metadata_json)
            VALUES ($1, 'unifuncs', $2, $3, $4, $5, $6, $7::jsonb)
            ON CONFLICT (source_id)
            DO UPDATE SET
              source_category = EXCLUDED.source_category,
              url = EXCLUDED.url,
              title = EXCLUDED.title,
              metadata_json = EXCLUDED.metadata_json
          `,
          [sourceId, providerRequestId, query, researchConfig.sourceCategory, row.url, row.title, jsonb(metadata)]
        );
        sourceIds.push(sourceId);
      }
      return { request_id: providerRequestId, source_ids: sourceIds };
    });
    return ok({
      query,
      limit,
      provider: "unifuncs",
      service: researchConfig.service,
      operation: researchConfig.operation,
      source_category: researchConfig.sourceCategory,
      research_depth,
      model: researchConfig.model || null,
      max_depth: effectiveMaxDepth || null,
      paid_provider_called: true,
      request_id: providerRequestId,
      code: json.code ?? null,
      message: json.message || null,
      db: dbResult,
      source_ids: dbResult?.source_ids || [],
      source_count: dbResult?.source_ids?.length || persistedCandidates.length,
      response_quality: responseQuality,
      endpoint: {
        method: researchConfig.method,
        path: researchConfig.path,
        transport: researchConfig.transport || null,
        query_path: researchConfig.queryPath || null
      },
      data: json.data ?? json,
      efficiency: unifuncsEfficiencyAdvice({
        query,
        limit,
        cachedCount: 0,
        paidProviderCalled: true,
        researchDepth: research_depth
      })
    });
  }
);

registerTool(
  "memory.upsert_note",
  {
    memory_id: z.string().optional(),
    kind: z.string().default("research_note"),
    text: z.string().min(1),
    metadata: z.record(z.unknown()).default({})
  },
  async ({ memory_id, kind, text, metadata }) => {
    if (kind === "lesson" || metadata.record_lesson) {
      throw new Error("Lesson writes must use memory.write_lesson so PostgreSQL is committed before external projections.");
    }
    const id = safeId(memory_id || `${kind}_${sha256Text(text).slice(0, 24)}`);
    const embedding = await embedText(text);
    const note = {
      memory_id: id,
      kind,
      text,
      metadata,
      text_sha256: sha256Text(text),
      embedding_model: embedding.model,
      embedding_dimensions: embedding.dimensions,
      created_at: nowIso()
    };
    const notePath = join(localWorkRoot, "memory", `${id}.json`);
    writeJson(notePath, note);
    const noteUpload = await uploadFileToCos(notePath, `memory/notes/${id}.json`, "memory_note");
    const vector = {
      id,
      values: embedding.vector,
      metadata: {
        kind,
        text_sha256: note.text_sha256,
        text_preview: text.slice(0, 500),
        cos_uri: noteUpload.cos_uri,
        created_at: note.created_at,
        ...metadata
      }
    };
    const upsert = await vectorizeUpsert(vector);
    const dbResult = await withDb(async (client) => {
      const metadataSourceId = typeof metadata.source_id === "string" ? metadata.source_id : null;
      const sourceId = metadataSourceId && await dbRowExists(client, "research_source", "source_id", metadataSourceId)
        ? metadataSourceId
        : null;
      if (kind === "research_note" || metadata.record_research_note) {
        await client.query(
          `
            INSERT INTO research_note (note_id, source_id, summary, source_category, extracted_ideas_json, reliability_notes, vectorize_id)
            VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7)
            ON CONFLICT (note_id)
            DO UPDATE SET summary = EXCLUDED.summary, vectorize_id = EXCLUDED.vectorize_id
          `,
          [
            idFromParts("research_note", [id]),
            sourceId,
            text,
            metadata.source_category || kind,
            jsonb(metadata.extracted_ideas || [], []),
            metadata.reliability_notes || "",
            id
          ]
        );
      }
      return {
        lesson_recorded: false,
        lesson_id: null,
        research_note_recorded: kind === "research_note" || Boolean(metadata.record_research_note)
      };
    });
    return ok(
      {
        memory_id: id,
        kind,
        text_sha256: note.text_sha256,
        embedding_model: embedding.model,
        embedding_dimensions: embedding.dimensions,
        cos_uri: noteUpload.cos_uri,
        vectorize_mutation_id: upsert.result?.mutationId || null,
        db: dbResult
      },
      [cosArtifact(noteUpload), localArtifact(notePath)]
    );
  }
);

registerTool(
  "memory.query",
  {
    query: z.string().min(1),
    top_k: z.number().int().positive().max(20).default(5)
  },
  async ({ query, top_k }) => {
    const embedding = await embedText(query);
    const result = await vectorizeQuery(embedding.vector, top_k);
    const matches = await enrichMemoryMatches(result.result?.matches || []);
    return ok({
      query,
      top_k,
      embedding_model: embedding.model,
      embedding_dimensions: embedding.dimensions,
      matches,
      count: result.result?.count ?? matches.length
    });
  }
);

registerTool(
  "memory.search",
  {
    query: z.string().min(1),
    top_k: z.number().int().positive().max(20).default(5),
    filters: z.record(z.unknown()).default({})
  },
  async ({ query, top_k, filters }) => {
    const embedding = await embedText(query);
    const hasFilters = Object.keys(plainObject(filters)).length > 0;
    const queryTopK = hasFilters ? Math.min(20, Math.max(top_k * 3, top_k)) : top_k;
    const result = await vectorizeQuery(embedding.vector, queryTopK, filters);
    const enrichedMatches = await enrichMemoryMatches(result.result?.matches || []);
    let matches = enrichedMatches
      .filter((match) => memoryMatchPassesFilters(match, filters))
      .slice(0, top_k);
    if (hasFilters && matches.length < top_k) {
      const fallbackMatches = await fallbackLessonMatchesFromDb(
        query,
        filters,
        top_k - matches.length,
        matches.map((match) => match.id || match.vector_id)
      );
      matches = [...matches, ...fallbackMatches].slice(0, top_k);
    }
    return ok({
      query,
      top_k,
      filters,
      embedding_model: embedding.model,
      embedding_dimensions: embedding.dimensions,
      matches,
      count: matches.length,
      raw_count: result.result?.count ?? enrichedMatches.length
    });
  }
);

function settledFailureMessage(result) {
  if (!result || result.status !== "rejected") return "";
  return sanitizeLogText(result.reason instanceof Error ? result.reason.message : result.reason);
}

function normalizedAlphaCatalogVectorMatches(matches, queryFingerprint, exclusions = {}, limit = 5) {
  const excludedStrategyId = compactText(exclusions.exclude_strategy_id, 160);
  const excludedVariantId = compactText(exclusions.exclude_variant_id, 160);
  return (Array.isArray(matches) ? matches : [])
    .filter((match) => String(match.metadata?.kind || "") === "alpha_catalog")
    .filter((match) => String(match.metadata?.core_policy_version || "") === alphaCorePolicyVersion)
    .filter((match) => !excludedStrategyId || String(match.metadata?.strategy_id || "") !== excludedStrategyId)
    .filter((match) => !excludedVariantId || String(match.metadata?.variant_id || "") !== excludedVariantId)
    .map((match) => {
      const metadata = plainObject(match.metadata);
      const alphaSignature = effectiveAlphaSignature({
        family: metadata.strategy_family,
        backbone: metadata.backbone_name,
        reference_structure: metadata.reference_structure,
        non_replaceable_setup: metadata.non_replaceable_setup,
        entry_trigger: metadata.entry_trigger || metadata.entry_rule,
        direction: metadata.directional_behavior,
        entry_time_structure: metadata.entry_time_structure,
        primary_exit: {
          mode: metadata.primary_exit_mode,
          trigger: metadata.primary_exit_trigger
        }
      });
      const indexedPolicyCurrent = true;
      return {
        ...match,
        score: Number(match.score || 0),
        source: "vectorize_alpha_catalog",
        metadata: {
          ...metadata,
          kind: "alpha_catalog",
          record_kind: metadata.record_kind || "strategy",
          alpha_signature: alphaSignature,
          core_policy_version: alphaCorePolicyVersion,
          indexed_policy_current: indexedPolicyCurrent,
          lifecycle_authority: "vector_index_only",
          exact_core_match: Boolean(
            indexedPolicyCurrent
              && queryFingerprint
              && metadata.core_hash
              && String(metadata.core_hash) === queryFingerprint
              && hasNontrivialAlphaCore(canonicalAlphaCoreComponents(alphaSignature))
          )
        }
      };
    })
    .sort((left, right) => right.score - left.score)
    .slice(0, Math.max(1, Math.min(20, limit)));
}

function hydrateAlphaCatalogVectorMatches(matches, catalogHydration, queryFingerprint) {
  const hydration = catalogHydration instanceof Map ? catalogHydration : new Map();
  return (Array.isArray(matches) ? matches : []).map((match) => {
    const metadata = plainObject(match?.metadata);
    const keys = [
      metadata.variant_id ? `strategy_variant:${metadata.variant_id}` : "",
      metadata.strategy_id ? `strategy:${metadata.strategy_id}` : ""
    ].filter(Boolean);
    const live = keys.map((key) => hydration.get(key)).find(Boolean);
    if (!live) {
      return {
        ...match,
        metadata: {
          ...metadata,
          lifecycle_authority: "unresolved",
          lifecycle_cohort: "unknown",
          decision_eligible: false,
          exact_core_match: false
        }
      };
    }
    const liveMetadata = plainObject(live.metadata);
    return {
      ...match,
      metadata: {
        ...metadata,
        ...liveMetadata,
        vector_index_core_hash: metadata.core_hash || null,
        vector_index_policy_version: metadata.core_policy_version || "legacy_unversioned",
        lifecycle_authority: "postgres_live",
        decision_eligible: liveMetadata.lifecycle_cohort !== "unknown",
        exact_core_match: Boolean(
          queryFingerprint
            && liveMetadata.core_fingerprint
            && String(liveMetadata.core_fingerprint) === String(queryFingerprint)
            && liveMetadata.stored_signature_present !== false
        )
      }
    };
  });
}

function mergedAlphaEvidenceMatches(matchGroups, limit = 5) {
  const combined = (Array.isArray(matchGroups) ? matchGroups : [])
    .flatMap((matches) => Array.isArray(matches) ? matches : [])
    .sort((left, right) => Number(right?.score || 0) - Number(left?.score || 0));
  const seen = new Set();
  const merged = [];
  for (const match of combined) {
    const metadata = plainObject(match?.metadata);
    const coreFingerprint = metadata.core_fingerprint || metadata.core_hash;
    const key = coreFingerprint
      ? `${metadata.strategy_id || ""}:${coreFingerprint}`
      : `${metadata.strategy_id || ""}:${metadata.variant_id || ""}:${match?.id || match?.vector_id || ""}`;
    if (seen.has(key)) continue;
    seen.add(key);
    merged.push(match);
    if (merged.length >= Math.max(1, Math.min(20, limit))) break;
  }
  return merged;
}

registerTool(
  "memory.search_similar_alpha",
  {
    alpha_signature: z.record(z.unknown()).default({}),
    summary: z.string().default(""),
    top_k: z.number().int().positive().max(20).default(5),
    duplicate_threshold: z.number().positive().max(1).default(0.88),
    exclude_strategy_id: z.string().optional(),
    exclude_variant_id: z.string().optional()
  },
  async ({ alpha_signature, summary, top_k, duplicate_threshold, exclude_strategy_id, exclude_variant_id }) => {
    const excludedStrategyId = compactText(exclude_strategy_id, 160);
    const excludedVariantId = compactText(exclude_variant_id, 160);
    const exclusions = {
      exclude_strategy_id: excludedStrategyId,
      exclude_variant_id: excludedVariantId
    };
    const queryCatalogProfile = alphaCatalogProfile(alpha_signature, { summary });
    const queryText = queryCatalogProfile.embedding_text || canonicalAlphaText(summary || JSON.stringify(alpha_signature));
    const [structuredResult, embeddingResult] = await Promise.allSettled([
      structuredAlphaMatches(alpha_signature, summary, top_k, exclusions),
      embedAlphaCoreText(queryText)
    ]);
    const semanticTopK = Math.min(20, Math.max(top_k, top_k * 4));
    let alphaVectorResult;
    let lessonVectorResult;
    if (embeddingResult.status === "fulfilled") {
      [alphaVectorResult, lessonVectorResult] = await Promise.allSettled([
        (async () => {
          const result = await vectorizeQuery(embeddingResult.value.vector, semanticTopK, {
            kind: "alpha_catalog",
            core_policy_version: alphaCorePolicyVersion
          });
          return normalizedAlphaCatalogVectorMatches(
            result.result?.matches || [],
            queryCatalogProfile.core_hash,
            exclusions,
            top_k
          );
        })(),
        (async () => {
          const result = await vectorizeQuery(embeddingResult.value.vector, semanticTopK, { kind: "lesson" });
          const enriched = await enrichMemoryMatches(result.result?.matches || []);
          return enriched
            .filter((match) => String(match.metadata?.kind || "") === "lesson")
            .filter((match) => !excludedStrategyId || String(match.metadata?.strategy_id || "") !== excludedStrategyId)
            .filter((match) => !excludedVariantId || String(match.metadata?.variant_id || "") !== excludedVariantId)
            .slice(0, top_k);
        })()
      ]);
    } else {
      alphaVectorResult = { status: "rejected", reason: embeddingResult.reason };
      lessonVectorResult = { status: "rejected", reason: embeddingResult.reason };
    }

    const structuredSearch = structuredResult.status === "fulfilled"
      ? structuredResult.value
      : {
        matches: [],
        catalog_matches: [],
        lesson_matches: [],
        cohort_catalog_matches: Object.fromEntries(alphaLifecycleCohorts.map((cohort) => [cohort, []])),
        catalog_hydration: new Map(),
        scan_counts: {},
        coverage: { full_history_included: false }
      };
    const structuredMatches = structuredSearch.matches || [];
    const catalogMatches = structuredSearch.catalog_matches || [];
    const lessonMatches = structuredSearch.lesson_matches || [];
    const alphaCatalogMatches = hydrateAlphaCatalogVectorMatches(
      alphaVectorResult.status === "fulfilled" ? alphaVectorResult.value : [],
      structuredSearch.catalog_hydration,
      queryCatalogProfile.core_hash
    );
    const vectorMatches = lessonVectorResult.status === "fulfilled" ? lessonVectorResult.value : [];
    const cohortCatalogMatches = Object.fromEntries(alphaLifecycleCohorts.map((cohort) => [
      cohort,
      Array.isArray(structuredSearch.cohort_catalog_matches?.[cohort])
        ? structuredSearch.cohort_catalog_matches[cohort]
        : []
    ]));
    const bestCoreScore = Math.max(
      0,
      ...structuredMatches.map((match) => Number(match.metadata?.core_score ?? match.score ?? 0)).filter(Number.isFinite)
    );
    const bestContextScore = Math.max(
      0,
      ...structuredMatches.map((match) => Number(match.metadata?.context_score || 0)).filter(Number.isFinite)
    );
    const bestAlphaVectorScore = Math.max(
      0,
      ...alphaCatalogMatches.map((match) => Number(match.score || 0)).filter(Number.isFinite)
    );
    const bestLessonVectorScore = Math.max(
      0,
      ...vectorMatches.map((match) => Number(match.score || 0)).filter(Number.isFinite)
    );
    const bestVectorScore = Math.max(bestAlphaVectorScore, bestLessonVectorScore);
    const bestStructuredScore = bestCoreScore;
    const bestCatalogScore = Math.max(
      0,
      ...catalogMatches.map((match) => Number(match.score || 0)).filter(Number.isFinite)
    );
    const bestLessonScore = Math.max(
      0,
      ...lessonMatches.map((match) => Number(match.score || 0)).filter(Number.isFinite)
    );
    const bestScore = Math.max(bestVectorScore, bestStructuredScore);
    const structuredDuplicateThreshold = Math.min(
      duplicate_threshold,
      positiveNumber(process.env.TIRO_STRUCTURED_DUPLICATE_THRESHOLD, 0.72)
    );
    const strongCoreThreshold = positiveNumber(
      process.env.TIRO_V3_STRONG_CORE_THRESHOLD,
      0.82
    );
    const clearPassCoreMax = positiveNumber(
      process.env.TIRO_V3_CLEAR_PASS_CORE_MAX,
      0.35
    );
    const clearPassAlphaMax = positiveNumber(
      process.env.TIRO_V3_CLEAR_PASS_ALPHA_MAX,
      0.68
    );
    const postgresOk = structuredResult.status === "fulfilled";
    const alphaVectorOk = alphaVectorResult.status === "fulfilled";
    const lessonVectorOk = lessonVectorResult.status === "fulfilled";
    const retrievalComplete = postgresOk && alphaVectorOk;
    const vectorMatchesByCohort = Object.fromEntries(alphaLifecycleCohorts.map((cohort) => [
      cohort,
      alphaCatalogMatches.filter((match) => (
        match.metadata?.lifecycle_authority === "postgres_live"
        && match.metadata?.lifecycle_cohort === cohort
      ))
    ]));
    const matchIsStrong = (match) => (
      Number(match?.metadata?.core_score ?? match?.score ?? 0) >= strongCoreThreshold
      && Array.isArray(match?.metadata?.material_core_fields)
      && match.metadata.material_core_fields.length >= 2
    );
    const vectorMatchIsStrong = (match) => (
      Number(match?.score || 0) >= duplicate_threshold
      && String(match?.metadata?.vector_index_policy_version || "") === alphaCorePolicyVersion
      && match?.metadata?.decision_eligible === true
      && hasNontrivialAlphaCore(canonicalAlphaCoreComponents(match.metadata?.alpha_signature || {}))
    );
    const cohortEvidence = Object.fromEntries(alphaLifecycleCohorts.map((cohort) => {
      const structured = cohortCatalogMatches[cohort];
      const semantic = vectorMatchesByCohort[cohort];
      const exactMatch = structured.find((match) => match.metadata?.exact_core_match === true) || null;
      const strongMatch = structured.find(matchIsStrong)
        || semantic.find(vectorMatchIsStrong)
        || null;
      return [cohort, {
        exact_match: exactMatch,
        strong_match: strongMatch,
        review_matches: mergedAlphaEvidenceMatches([structured, semantic], Math.min(5, top_k))
      }];
    }));
    const exactCoreMatch = alphaLifecycleCohorts.some((cohort) => Boolean(cohortEvidence[cohort].exact_match));
    const strongCoreMatch = alphaLifecycleCohorts.some((cohort) => Boolean(cohortEvidence[cohort].strong_match));
    const strongAlphaVectorMatch = alphaCatalogMatches.some(vectorMatchIsStrong);
    const selectedMatch = (cohort, strength) => cohortEvidence[cohort]?.[`${strength}_match`] || null;
    let matchCohort = null;
    let matchedStrategyId = null;
    let adjudicationMode = null;
    let candidateDisposition = "proceed";
    let decisionSignal;
    let binaryRecommendation;
    if (selectedMatch("portfolio_reference", "exact")) {
      matchCohort = "portfolio_reference";
      decisionSignal = "block_exact_core_portfolio_reference";
      binaryRecommendation = "block";
      candidateDisposition = "discard_duplicate";
      matchedStrategyId = selectedMatch(matchCohort, "exact").metadata?.strategy_id || null;
    } else if (selectedMatch("portfolio_reference", "strong")) {
      matchCohort = "portfolio_reference";
      decisionSignal = "block_strong_portfolio_reference_match";
      binaryRecommendation = "block";
      candidateDisposition = "discard_duplicate";
      matchedStrategyId = selectedMatch(matchCohort, "strong").metadata?.strategy_id || null;
    } else if (selectedMatch("candidate", "exact")) {
      matchCohort = "candidate";
      decisionSignal = "block_exact_core_candidate";
      binaryRecommendation = "block";
      candidateDisposition = "route_existing_candidate";
      matchedStrategyId = selectedMatch(matchCohort, "exact").metadata?.strategy_id || null;
    } else if (selectedMatch("rejected", "exact")) {
      matchCohort = "rejected";
      decisionSignal = "block_exact_core_rejected";
      binaryRecommendation = "block";
      candidateDisposition = "route_rejected_refinement";
      matchedStrategyId = selectedMatch(matchCohort, "exact").metadata?.strategy_id || null;
    } else if (selectedMatch("unknown", "exact") || selectedMatch("unknown", "strong")) {
      matchCohort = "unknown";
      decisionSignal = "block_inconclusive";
      binaryRecommendation = "block";
      candidateDisposition = "discard_gate_failure";
    } else if (!retrievalComplete) {
      decisionSignal = "block_inconclusive";
      binaryRecommendation = "block";
      candidateDisposition = "discard_gate_failure";
    } else if (selectedMatch("candidate", "strong") || selectedMatch("rejected", "strong")) {
      matchCohort = selectedMatch("candidate", "strong") ? "candidate" : "rejected";
      decisionSignal = "adjudicate_learning_delta";
      binaryRecommendation = "adjudicate";
      adjudicationMode = "learning_delta";
      candidateDisposition = "proceed_if_learning_delta";
      matchedStrategyId = selectedMatch(matchCohort, "strong").metadata?.strategy_id || null;
    } else if (bestCoreScore < clearPassCoreMax && bestAlphaVectorScore < clearPassAlphaMax) {
      decisionSignal = "pass_clear";
      binaryRecommendation = "pass";
    } else {
      const reviewCohort = ["portfolio_reference", "candidate", "rejected"]
        .find((cohort) => cohortEvidence[cohort].review_matches.some((match) => (
          Number(match.metadata?.core_score ?? match.score ?? 0) >= clearPassCoreMax
          || Number(match.score || 0) >= clearPassAlphaMax
        ))) || null;
      matchCohort = reviewCohort;
      matchedStrategyId = reviewCohort
        ? cohortEvidence[reviewCohort].review_matches[0]?.metadata?.strategy_id || null
        : null;
      adjudicationMode = ["candidate", "rejected"].includes(reviewCohort)
        ? "learning_delta"
        : "material_difference";
      decisionSignal = adjudicationMode === "learning_delta"
        ? "adjudicate_learning_delta"
        : "adjudicate_material_difference";
      binaryRecommendation = "adjudicate";
      candidateDisposition = adjudicationMode === "learning_delta"
        ? "proceed_if_learning_delta"
        : "proceed_if_material_difference";
    }
    const legacyDuplicateAlpha = bestVectorScore >= duplicate_threshold
      || bestStructuredScore >= structuredDuplicateThreshold;
    const duplicateAlphaVerdict = binaryRecommendation === "pass"
      ? "not_duplicate"
      : binaryRecommendation === "block" && decisionSignal !== "block_inconclusive"
        ? "possible_duplicate"
        : binaryRecommendation === "adjudicate"
          ? "possible_duplicate"
          : "inconclusive";
    const checkStatus = retrievalComplete
      ? "complete"
      : postgresOk
        ? "postgres_fallback"
        : (strongAlphaVectorMatch || legacyDuplicateAlpha)
          ? "semantic_match_only"
          : "inconclusive";
    const searchHealth = {
      postgres: {
        status: postgresOk ? "ok" : "failed",
        ...(postgresOk ? {} : { error: settledFailureMessage(structuredResult) })
      },
      embedding: {
        status: embeddingResult.status === "fulfilled" ? "ok" : "failed",
        ...(embeddingResult.status === "fulfilled"
          ? {
            model: embeddingResult.value.model,
            dimensions: embeddingResult.value.dimensions,
            reused: embeddingResult.value.reused === true
          }
          : { error: settledFailureMessage(embeddingResult) })
      },
      alpha_catalog_vector: {
        status: alphaVectorOk ? "ok" : "failed",
        ...(alphaVectorOk ? {} : { error: settledFailureMessage(alphaVectorResult) })
      },
      lesson_vector: {
        status: lessonVectorOk ? "ok" : "failed",
        supplemental: true,
        ...(lessonVectorOk ? {} : { error: settledFailureMessage(lessonVectorResult) })
      },
      vectorize: {
        status: alphaVectorOk ? "ok" : "failed",
        ...(alphaVectorOk ? {} : { error: settledFailureMessage(alphaVectorResult) })
      }
    };
    const coverage = {
      ...(structuredSearch.coverage || {}),
      alpha_catalog_vector: {
        query_status: alphaVectorOk ? "ok" : "failed",
        matches_returned: alphaCatalogMatches.length,
        exact_core_matches: alphaCatalogMatches.filter((match) => match.metadata?.exact_core_match === true).length
      }
    };
    const topMatches = mergedAlphaEvidenceMatches(
      [
        ...(matchCohort && cohortEvidence[matchCohort]
          ? [cohortEvidence[matchCohort].review_matches]
          : []),
        cohortEvidence.portfolio_reference.review_matches,
        cohortEvidence.candidate.review_matches,
        cohortEvidence.rejected.review_matches,
        alphaCatalogMatches,
        catalogMatches,
        structuredMatches,
        vectorMatches
      ],
      top_k
    );
    // Preserve bounded evidence from every lifecycle cohort before any display-level
    // ranking so a populous research cohort cannot hide a portfolio reference.
    const decisionEvidenceLimit = Math.min(5, top_k);
    const decisionMatches = alphaLifecycleCohorts.flatMap((cohort) => (
      mergedAlphaEvidenceMatches([cohortEvidence[cohort].review_matches], decisionEvidenceLimit)
    ));
    const bestCoreScoreForCohort = (cohort) => Math.max(
      0,
      ...cohortEvidence[cohort].review_matches
        .map((match) => Number(match.metadata?.core_score ?? match.score ?? 0))
        .filter(Number.isFinite)
    );
    return ok({
      policy_version: "v3",
      lifecycle_policy_version: "lifecycle_aware_v1",
      core_policy_version: alphaCorePolicyVersion,
      query_core_hash: queryCatalogProfile.core_hash,
      query_core_components: {
        family: queryCatalogProfile.family,
        backbone: queryCatalogProfile.backbone,
        reference_structure: queryCatalogProfile.reference_structure,
        non_replaceable_setup: queryCatalogProfile.non_replaceable_setup,
        entry_trigger: queryCatalogProfile.entry_trigger,
        directional_behavior: queryCatalogProfile.directional_behavior,
        entry_time_structure: queryCatalogProfile.entry_time_structure,
        primary_exit: {
          mode: queryCatalogProfile.primary_exit_mode,
          trigger: queryCatalogProfile.primary_exit_trigger
        }
      },
      top_k,
      duplicate_threshold,
      structured_duplicate_threshold: structuredDuplicateThreshold,
      strong_core_threshold: strongCoreThreshold,
      clear_pass_core_max: clearPassCoreMax,
      clear_pass_alpha_max: clearPassAlphaMax,
      decision_signal: decisionSignal,
      binary_recommendation: binaryRecommendation,
      match_cohort: matchCohort,
      adjudication_mode: adjudicationMode,
      candidate_disposition: candidateDisposition,
      matched_strategy_id: matchedStrategyId,
      exact_core_match: exactCoreMatch,
      strong_core_match: strongCoreMatch,
      exact_core_match_by_cohort: Object.fromEntries(alphaLifecycleCohorts.map((cohort) => [
        cohort,
        Boolean(cohortEvidence[cohort].exact_match)
      ])),
      best_core_score_by_cohort: Object.fromEntries(alphaLifecycleCohorts.map((cohort) => [
        cohort,
        bestCoreScoreForCohort(cohort)
      ])),
      retrieval_complete: retrievalComplete,
      check_status: checkStatus,
      fallback_used: !retrievalComplete,
      search_health: searchHealth,
      duplicate_alpha_verdict: duplicateAlphaVerdict,
      best_score: bestScore,
      best_vector_score: bestVectorScore,
      best_structured_score: bestStructuredScore,
      best_core_score: bestCoreScore,
      best_context_score: bestContextScore,
      best_alpha_vector_score: bestAlphaVectorScore,
      best_alpha_catalog_score: bestAlphaVectorScore,
      best_lesson_vector_score: bestLessonVectorScore,
      best_catalog_score: bestCatalogScore,
      best_lesson_score: bestLessonScore,
      scan_counts: structuredSearch.scan_counts || {},
      coverage,
      cohort_evidence: cohortEvidence,
      decision_matches: decisionMatches,
      top_matches: topMatches,
      matches: vectorMatches,
      structured_matches: structuredMatches,
      catalog_matches: catalogMatches,
      alpha_catalog_matches: alphaCatalogMatches,
      lesson_matches: lessonMatches
    });
  }
);

registerTool(
  "memory.compare_alpha_cores",
  {
    left_alpha_signature: z.record(z.unknown()).default({}),
    right_alpha_signature: z.record(z.unknown()).default({}),
    left_summary: z.string().default(""),
    right_summary: z.string().default("")
  },
  async ({ left_alpha_signature, right_alpha_signature, left_summary, right_summary }) => {
    const evidence = structuredAlphaEvidence(
      left_alpha_signature,
      right_alpha_signature,
      left_summary,
      right_summary
    );
    return ok({
      core_policy_version: alphaCorePolicyVersion,
      same_core: evidence.exact_core_match === true,
      core_score: evidence.core_score,
      exact_core_match: evidence.exact_core_match,
      left_core_hash: evidence.query_fingerprint,
      right_core_hash: evidence.row_fingerprint,
      comparable_core_fields: evidence.comparable_core_fields,
      material_core_fields: evidence.material_core_fields,
      dimension_scores: evidence.dimension_scores,
      core_components: evidence.core_components
    });
  }
);

registerTool(
  "memory.write_event",
  {
    event_id: z.string().optional(),
    claim_once: z.boolean().default(false),
    strategy_id: z.string().optional(),
    variant_id: z.string().optional(),
    state: z.string().min(1),
    status: z.enum(["started", "completed", "failed", "skipped"]),
    payload: z.record(z.unknown()).default({})
  },
  async ({ event_id, claim_once, strategy_id, variant_id, state, status, payload }) => {
    if (claim_once && (state !== 'autonomous_loop.cross_condition_adaptation' || status !== 'started'
      || !strategy_id || !payload.target_asset || !event_id)) throw new Error("Asset adaptation claims require an explicit hypothesis, target asset and event ID.");
    if (claim_once && event_id !== crossConditionAdaptationClaimId({strategy_id,asset:payload.target_asset})) {
      throw new Error("Asset adaptation claim ID must match its hypothesis and target asset.");
    }
    const eventId = safeId(event_id || idFromParts("event", [state, status, Date.now()]));
    const eventsPath = join(localWorkRoot, "workflow_events.jsonl");
    const row = {
      event_id: eventId,
      strategy_id: strategy_id || null,
      variant_id: variant_id || null,
      state,
      status,
      payload,
      created_at: nowIso()
    };
    const localRow = {
      ...row,
      payload: compactLocalWorkflowValue(payload)
    };
    ensureDir(dirname(eventsPath));
    writeFileSync(eventsPath, `${JSON.stringify(localRow)}\n`, { flag: "a" });
    const dbResult = await withDb(async (client) => {
      const dbStrategyId = await optionalExistingStrategyId(client, strategy_id);
      const dbVariantId = await optionalExistingVariantId(client, variant_id);
      if (claim_once) {
        if (!dbStrategyId || !dbVariantId) throw new Error("Asset adaptation claims require persisted research provenance.");
        const claimed = await client.query(claimCrossConditionAdaptationSql,
        [eventId,dbStrategyId,dbVariantId,state,status,jsonb(payload)]);
        return { event_id:eventId,recorded:true,claimed:claimed.rowCount===1,
          strategy_id_recorded:dbStrategyId,variant_id_recorded:dbVariantId };
      }
      await dbWriteWorkflowEvent(client, {
        event_id: eventId,
        strategy_id: dbStrategyId,
        variant_id: dbVariantId,
        state,
        status,
        payload_json: payload
      });
      return { event_id: eventId, recorded: true, strategy_id_recorded: dbStrategyId, variant_id_recorded: dbVariantId };
    });
    return ok({ ...localRow, db: dbResult }, [localArtifact(eventsPath)]);
  }
);

registerTool(
  "memory.write_run",
  {
    run_id: z.string().min(1),
    strategy_id: z.string().min(1),
    variant_id: z.string().min(1),
    run_type: z.enum(["broad_characterization", "optimization", "forward_test", "final_reoptimization", "weekly_refresh", "manual_fixture"]),
    symbol: z.string().min(1),
    timeframe: z.string().min(1),
    from_date: z.string().min(1),
    to_date: z.string().min(1),
    model: z.string().default("ohlc"),
    status: z.enum(["queued", "running", "completed", "failed"]),
    failure_category: z.string().optional(),
    metrics: z.record(z.unknown()).optional(),
    manifest: z.record(z.unknown()).default({}),
    window_label: z.string().default("full")
  },
  async ({ run_id, strategy_id, variant_id, run_type, symbol, timeframe, from_date, to_date, model, status, failure_category, metrics, manifest, window_label }) => {
    const dbResult = await withDb(async (client) => {
      const dbStrategyId = await optionalExistingStrategyId(client, strategy_id);
      const dbVariantId = await optionalExistingVariantId(client, variant_id);
      if (!dbStrategyId || !dbVariantId) {
        throw new Error("strategy_id and variant_id must reference existing PostgreSQL records.");
      }
      await dbWriteRunAndMetrics(client, {
        run_id,
        strategy_id: dbStrategyId,
        variant_id: dbVariantId,
        run_type,
        symbol,
        timeframe,
        from_date,
        to_date,
        model,
        status,
        failure_category,
        manifest_json: manifest,
        metrics,
        window_label,
        completed_at: status === "completed" || status === "failed" ? new Date() : null
      });
      return { run_id, recorded: true };
    });
    return ok({ run_id, strategy_id, variant_id, status, db: dbResult });
  }
);

registerTool(
  "memory.write_lesson",
  {
    lesson_id: z.string().optional(),
    strategy_id: z.string().optional(),
    variant_id: z.string().optional(),
    text: z.string().min(1),
    tags: z.array(z.string()).default([]),
    alpha_signature: z.record(z.unknown()).default({}),
    similar_strategy_ids: z.array(z.string()).default([]),
    duplicate_alpha_verdict: z.string().default(""),
    confidence: z.string().default("observed_once"),
    evidence: z.record(z.unknown()).default({})
  },
  async ({ lesson_id, strategy_id, variant_id, text, tags, alpha_signature, similar_strategy_ids, duplicate_alpha_verdict, confidence, evidence }) => {
    const lessonId = safeId(lesson_id || idFromParts("lesson", [text]));
    const dbResult = await withDbTransaction(async (client) => dbUpsertAuthoritativeLesson(client, {
      lesson_id: lessonId,
      strategy_id,
      variant_id,
      text,
      tags,
      alpha_signature,
      similar_strategy_ids,
      duplicate_alpha_verdict,
      confidence,
      evidence
    }));
    if (!dbResult?.recorded) throw new Error("PostgreSQL is required for authoritative lesson persistence.");
    const projection = await projectAuthoritativeLesson(lessonId);
    const artifacts = [];
    if (projection.upload) artifacts.push(cosArtifact(projection.upload));
    if (projection.local_path) artifacts.push(localArtifact(projection.local_path));
    return ok(
      {
        lesson_id: lessonId,
        authoritative_recorded: true,
        projection_status: projection.status,
        projection_error: projection.error || null,
        vectorize_id: projection.status === "completed" ? lessonId : null,
        cos_uri: projection.cos_uri || null,
        text_sha256: sha256Text(text),
        embedding_text_sha256: projection.embedding_text_sha256 || null,
        learning_profile: projection.learning_profile || dbResult.learning_profile,
        embedding_dimensions: projection.embedding_dimensions || null,
        db: dbResult
      },
      artifacts
    );
  }
);

registerTool(
  "memory.rebuild_lesson_profiles",
  {
    apply: z.boolean().default(false),
    limit: z.number().int().positive().max(5000).default(1000),
    rewrite_local_files: z.boolean().default(true)
  },
  async ({ apply, limit, rewrite_local_files }) => {
    const effectiveLimit = apply ? Math.min(limit, 20) : limit;
    const runDb = apply ? withDbTransaction : withDb;
    const result = await runDb(async (client) => {
      const rows = await client.query(
        `
          SELECT l.lesson_id, COALESCE(l.strategy_id, sv.strategy_id) AS strategy_id,
                 l.variant_id, l.text, l.tags_json, l.alpha_signature_json,
                 l.similar_strategy_ids_json, l.duplicate_alpha_verdict, l.confidence,
                 l.vectorize_id, l.evidence_json, s.current_status AS strategy_status,
                  s.current_variant_id,
                  COALESCE((
                    SELECT sc.status FROM strategy_condition sc
                    WHERE sc.strategy_id = COALESCE(l.strategy_id, sv.strategy_id)
                      AND sc.variant_id = l.variant_id
                    ORDER BY CASE sc.status
                      WHEN 'stored_for_review' THEN 5
                      WHEN 'forward_passed' THEN 4
                      WHEN 'optimized_passed' THEN 3
                      WHEN 'broad_approved' THEN 2
                      WHEN 'broad_candidate' THEN 1
                      ELSE 0
                    END DESC, sc.updated_at DESC, sc.condition_id
                    LIMIT 1
                  ), '') AS best_condition_status
          FROM lesson l
          LEFT JOIN strategy_variant sv ON sv.variant_id = l.variant_id
          LEFT JOIN strategy s ON s.strategy_id = COALESCE(l.strategy_id, sv.strategy_id)
          ORDER BY l.created_at DESC
          LIMIT $1
        `,
        [effectiveLimit]
      );
      const summary = {
        requested_limit: limit,
        effective_limit: effectiveLimit,
        apply_batch_capped: apply && effectiveLimit < limit,
        scanned: rows.rowCount,
        updated_db: 0,
        updated_local_files: 0,
        missing_local_files: 0,
        projection_required: 0,
        projection_ids: [],
        unmanaged_projection_rows: 0,
        adoptable_existing_projections: 0,
        unmanaged_reprojection_required: 0,
        unmanaged_adoption_blockers: {},
        by_type: {},
        by_tier: {},
        hydrated_alpha_signatures: 0,
        low_signal_broad_characterization: 0
      };
      for (const row of rows.rows) {
        const evidence = plainObject(row.evidence_json);
        const hydratedAlpha = hydrateLessonAlphaSignature(row.alpha_signature_json, row.strategy_id, row.variant_id, evidence);
        const shouldHydrateAlpha = !hasObjectKeys(row.alpha_signature_json) && hasObjectKeys(hydratedAlpha);
        const { profile } = buildLessonProfile({
          lesson_id: row.lesson_id,
          strategy_id: row.strategy_id,
          variant_id: row.variant_id,
          current_variant_id: row.current_variant_id,
          strategy_status: row.strategy_status,
          best_condition_status: row.best_condition_status,
          text: row.text,
          tags: row.tags_json,
          alpha_signature: hydratedAlpha,
          duplicate_alpha_verdict: row.duplicate_alpha_verdict,
          confidence: row.confidence,
          evidence
        });
        const canonicalProfile = shouldHydrateAlpha
          ? buildLessonProfile({
              lesson_id: row.lesson_id,
              strategy_id: row.strategy_id,
              variant_id: row.variant_id,
              current_variant_id: row.current_variant_id,
              strategy_status: row.strategy_status,
              best_condition_status: row.best_condition_status,
              text: row.text,
              tags: row.tags_json,
              alpha_signature: row.alpha_signature_json,
              duplicate_alpha_verdict: row.duplicate_alpha_verdict,
              confidence: row.confidence,
              evidence
            }).profile
          : profile;
        const canonicalProjectionInputSha256 = lessonProjectionInputSha256({
          lesson_id: row.lesson_id,
          strategy_id: row.strategy_id,
          variant_id: row.variant_id,
          text: row.text,
          tags: row.tags_json,
          alpha_signature: row.alpha_signature_json,
          similar_strategy_ids: row.similar_strategy_ids_json,
          duplicate_alpha_verdict: row.duplicate_alpha_verdict,
          confidence: row.confidence,
          evidence
        });
        const projectionStatus = String(evidence.projection?.status || "");
        const unmanagedProjection = !["pending", "failed"].includes(projectionStatus)
          && !(projectionStatus === "completed" && row.vectorize_id);
        if (unmanagedProjection) {
          summary.unmanaged_projection_rows += 1;
          const adoption = existingLessonProjectionAdoptionAssessment({
            lesson_id: row.lesson_id,
            vectorize_id: row.vectorize_id,
            evidence,
            projection_input_sha256: canonicalProjectionInputSha256,
            embedding_text_sha256: sha256Text(lessonEmbeddingText(canonicalProfile, row.text))
          });
          if (adoption.adoptable) summary.adoptable_existing_projections += 1;
          else {
            summary.unmanaged_reprojection_required += 1;
            summary.unmanaged_adoption_blockers[adoption.reason] =
              (summary.unmanaged_adoption_blockers[adoption.reason] || 0) + 1;
          }
        }
        summary.by_type[profile.lesson_type] = (summary.by_type[profile.lesson_type] || 0) + 1;
        summary.by_tier[profile.guidance_tier] = (summary.by_tier[profile.guidance_tier] || 0) + 1;
        if (profile.lesson_type === "broad_characterization" && profile.guidance_tier === "low") {
          summary.low_signal_broad_characterization += 1;
        }
        if (!apply) continue;

        const recorded = await dbUpsertAuthoritativeLesson(client, {
          lesson_id: row.lesson_id,
          strategy_id: row.strategy_id,
          variant_id: row.variant_id,
          text: row.text,
          tags: row.tags_json,
          alpha_signature: shouldHydrateAlpha ? hydratedAlpha : row.alpha_signature_json,
          similar_strategy_ids: row.similar_strategy_ids_json,
          duplicate_alpha_verdict: row.duplicate_alpha_verdict,
          confidence: row.confidence,
          evidence,
          force_projection: true
        });
        summary.updated_db += 1;
        if (shouldHydrateAlpha) summary.hydrated_alpha_signatures += 1;
        if (recorded.projection_required) {
          summary.projection_required += 1;
          summary.projection_ids.push(row.lesson_id);
        }
      }
      return summary;
    });
    const projectionResults = [];
    for (const lessonId of result?.projection_ids || []) {
      projectionResults.push(await projectAuthoritativeLesson(lessonId));
    }
    const completed = projectionResults.filter((item) => item.status === "completed").length;
    const failed = projectionResults.filter((item) => item.status === "failed").length;
    const response = result || { scanned: 0, updated_db: 0, updated_local_files: 0, missing_local_files: 0 };
    delete response.projection_ids;
    response.projection_attempted = projectionResults.length;
    response.projection_completed = completed;
    response.projection_failed = failed;
    response.projection_outstanding = Math.max(0, Number(response.projection_required || 0) - completed);
    response.updated_local_files = projectionResults
      .filter((item) => item.status === "completed" && item.local_path).length;
    response.rewrite_local_files_requested = rewrite_local_files;
    response.projections_are_authoritative_bundle = true;
    return ok(response);
  }
);

registerTool(
  "mt5.compile_mq5_temp",
  {
    build_id: z.string().optional(),
    strategy_id: z.string().optional(),
    variant_id: z.string().optional(),
    source_path: z.string().optional(),
    source: z.string().optional(),
    file_name: z.string().optional(),
    terminal_profile_id: z.string().optional(),
    allow_warnings: z.boolean().default(false),
    timeout_ms: z.number().int().positive().default(60000)
  },
  async ({ build_id, strategy_id, variant_id, source_path, source, file_name, terminal_profile_id, allow_warnings, timeout_ms }) => {
    const metaeditorPath = process.env.MT5_METAEDITOR_PATH || "C:/Program Files/MetaTrader 5/metaeditor64.exe";
    if (!existsSync(metaeditorPath)) {
      return fail("MetaEditor path does not exist.", { metaeditor_path: metaeditorPath });
    }

    const buildId = safeId(build_id || `${strategy_id || "manual"}_${variant_id || Date.now()}`);
    const buildDir = join(localWorkRoot, "temp_builds", buildId);
    const sourceFileName = withMq5Extension(safeId(file_name || `${strategy_id || "source"}_${variant_id || "temp"}`));
    const tempSourcePath = join(buildDir, sourceFileName);
    const compileLogPath = join(buildDir, "compile.log");
    const expectedEx5Path = tempSourcePath.replace(/\.mq5$/i, ".ex5");

    ensureDir(buildDir);

    let sourceText;
    if (source) {
      sourceText = source;
    } else {
      const resolvedSourcePath = source_path
        ? resolve(workspaceRoot, source_path)
        : strategy_id && variant_id
          ? join(localWorkRoot, "strategies", strategy_id, variant_id, "source.mq5")
          : null;

      if (!resolvedSourcePath || !existsSync(resolvedSourcePath)) {
        return fail("Missing source input for temporary compile.", {
          source_path: resolvedSourcePath
        });
      }
      sourceText = readTextFileAuto(resolvedSourcePath);
    }
    const instrumentedSource = instrumentMt5TesterEvidence(sourceText, buildId);
    writeText(tempSourcePath, instrumentedSource.endsWith("\n") ? instrumentedSource : `${instrumentedSource}\n`);

    const args = [`/compile:${tempSourcePath}`, `/log:${compileLogPath}`];
    const startedAt = Date.now();
    const result = spawnSync(metaeditorPath, args, {
      cwd: buildDir,
      encoding: "utf8",
      timeout: timeout_ms,
      windowsHide: true
    });
    const durationMs = Date.now() - startedAt;
    const settle = await waitForMetaEditorCompileSettle({
      buildDir,
      compileLogPath,
      expectedEx5Path,
      spawnResult: result
    });
    const logText = settle.log_text;
    const ex5Candidates = settle.ex5_candidates;
    const actualEx5Path = existsSync(expectedEx5Path) ? expectedEx5Path : (ex5Candidates[0] || expectedEx5Path);
    const ex5Exists = existsSync(actualEx5Path);
    const diagnostics = {
      ...parseCompileDiagnostics(logText, result),
      ex5_exists: ex5Exists,
      expected_ex5_path: expectedEx5Path,
      actual_ex5_path: ex5Exists ? actualEx5Path : null,
      ex5_candidates: ex5Candidates,
      compile_log_exists: existsSync(compileLogPath),
      compile_log_bytes: existsSync(compileLogPath) ? statSync(compileLogPath).size : 0,
      compile_log_has_result: hasCompileResult(logText),
      compile_log_tail: tailLines(logText, 12),
      settle_elapsed_ms: settle.elapsed_ms,
      source_bytes: existsSync(tempSourcePath) ? statSync(tempSourcePath).size : 0,
      warnings_allowed: allow_warnings,
      build_dir_files: listDirectBuildFiles(buildDir)
    };
    if (diagnostics.errors > 0) {
      diagnostics.failure_reason = "compile_errors";
    } else if (!ex5Exists && !diagnostics.timed_out) {
      diagnostics.failure_reason = "compiled_ex5_missing";
    } else if (diagnostics.warnings > 0 && !allow_warnings) {
      diagnostics.failure_reason = "compile_warnings";
    }
    const compileOk = ex5Exists &&
      !diagnostics.timed_out &&
      diagnostics.errors === 0 &&
      (allow_warnings || diagnostics.warnings === 0);
    const mt5ExpertArtifact = compileOk ? copyEx5ToTerminalExperts(actualEx5Path, buildId, terminal_profile_id) : null;

    return ok(
      {
        build_id: buildId,
        ok: compileOk,
        metaeditor_path: metaeditorPath,
        mq5_path: tempSourcePath,
        temporary_ex5_path: actualEx5Path,
        mt5_expert_path: mt5ExpertArtifact?.expert_path || null,
        mt5_expert_absolute_path: mt5ExpertArtifact?.absolute_path || null,
        terminal_profile_id: mt5ExpertArtifact?.terminal_profile_id || null,
        compile_log_path: compileLogPath,
        exit_status: result.status,
        signal: result.signal,
        duration_ms: durationMs,
        diagnostics
      },
      [
        localArtifact(tempSourcePath),
        localArtifact(actualEx5Path),
        ...(mt5ExpertArtifact ? [localArtifact(mt5ExpertArtifact.absolute_path)] : []),
        localArtifact(compileLogPath)
      ]
    );
  }
);

function instrumentMt5TesterEvidence(source, buildId) {
  let text = String(source || "");
  if (text.includes("TiroWriteTesterEvidence") || text.includes("MetaMindWriteTesterEvidence")) return text;
  const brand = text.includes("bool MetaMindSinglePreflight(") ? "MetaMind" : "Tiro";
  let originalCall = "0.0";
  if (/\bdouble\s+OnTester\s*\(/.test(text)) {
    text = text.replace(/\bdouble\s+OnTester\s*\(/, `double ${brand}OriginalOnTester(`);
    originalCall = `${brand}OriginalOnTester()`;
  }
  const evidenceName = `${safeId(buildId)}.csv`;
  const harness = mt5TesterEvidenceHarness(evidenceName, originalCall);
  return `${text}\n\n${brand === "MetaMind" ? harness.replace(/\bTiroWriteTester/g, "MetaMindWriteTester") : harness}\n`;
}

function mt5TesterEvidenceHarness(evidenceName, originalCall) {
  return `
void TiroWriteTesterMetric(const int handle,const string name,const double value)
{
   FileWrite(handle,"METRIC",name,DoubleToString(value,8));
}

void TiroWriteTesterEvidence()
{
   FolderCreate("TiroEvidence",FILE_COMMON);
   int handle=FileOpen("TiroEvidence\\\\${evidenceName}",FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_COMMON,'|');
   if(handle==INVALID_HANDLE) return;
   FileWrite(handle,"TIRO_TESTER_EVIDENCE","1");
   TiroWriteTesterMetric(handle,"initial_deposit",TesterStatistics(STAT_INITIAL_DEPOSIT));
   TiroWriteTesterMetric(handle,"total_net_profit",TesterStatistics(STAT_PROFIT));
   TiroWriteTesterMetric(handle,"gross_profit",TesterStatistics(STAT_GROSS_PROFIT));
   TiroWriteTesterMetric(handle,"gross_loss",TesterStatistics(STAT_GROSS_LOSS));
   TiroWriteTesterMetric(handle,"profit_factor",TesterStatistics(STAT_PROFIT_FACTOR));
   TiroWriteTesterMetric(handle,"expected_payoff",TesterStatistics(STAT_EXPECTED_PAYOFF));
   TiroWriteTesterMetric(handle,"total_trades",TesterStatistics(STAT_TRADES));
   TiroWriteTesterMetric(handle,"deal_count",TesterStatistics(STAT_DEALS));
   TiroWriteTesterMetric(handle,"short_trades",TesterStatistics(STAT_SHORT_TRADES));
   TiroWriteTesterMetric(handle,"long_trades",TesterStatistics(STAT_LONG_TRADES));
   TiroWriteTesterMetric(handle,"profit_trades",TesterStatistics(STAT_PROFIT_TRADES));
   TiroWriteTesterMetric(handle,"loss_trades",TesterStatistics(STAT_LOSS_TRADES));
   TiroWriteTesterMetric(handle,"balance_drawdown_maximal",TesterStatistics(STAT_BALANCE_DD));
   TiroWriteTesterMetric(handle,"balance_drawdown_relative",TesterStatistics(STAT_BALANCE_DDREL_PERCENT));
   TiroWriteTesterMetric(handle,"equity_drawdown_maximal",TesterStatistics(STAT_EQUITY_DD));
   TiroWriteTesterMetric(handle,"equity_drawdown_relative",TesterStatistics(STAT_EQUITY_DDREL_PERCENT));
   if(HistorySelect(0,TimeCurrent()))
   {
      int total=HistoryDealsTotal();
      for(int index=0;index<total;index++)
      {
         ulong ticket=HistoryDealGetTicket(index);
         if(ticket==0) continue;
         FileWrite(handle,"DEAL",(string)ticket,
            (string)HistoryDealGetInteger(ticket,DEAL_TIME),
            HistoryDealGetString(ticket,DEAL_SYMBOL),
            (string)HistoryDealGetInteger(ticket,DEAL_TYPE),
            (string)HistoryDealGetInteger(ticket,DEAL_ENTRY),
            DoubleToString(HistoryDealGetDouble(ticket,DEAL_VOLUME),8),
            DoubleToString(HistoryDealGetDouble(ticket,DEAL_PRICE),8),
            DoubleToString(HistoryDealGetDouble(ticket,DEAL_COMMISSION),8),
            DoubleToString(HistoryDealGetDouble(ticket,DEAL_SWAP),8),
            DoubleToString(HistoryDealGetDouble(ticket,DEAL_PROFIT),8),
            DoubleToString(HistoryDealGetDouble(ticket,DEAL_FEE),8));
      }
   }
   FileWrite(handle,"COMPLETE","1");
   FileFlush(handle);
   FileClose(handle);
}

double OnTester()
{
   TiroWriteTesterEvidence();
   return(${originalCall});
}`.trim();
}

function listDirectFilesByExtension(dir, extension) {
  if (!existsSync(dir)) return [];
  const wanted = String(extension || "").toLowerCase();
  return readdirSync(dir, { withFileTypes: true })
    .filter((entry) => entry.isFile() && entry.name.toLowerCase().endsWith(wanted))
    .map((entry) => join(dir, entry.name));
}

function listDirectBuildFiles(dir) {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true })
    .filter((entry) => entry.isFile())
    .map((entry) => {
      const path = join(dir, entry.name);
      return {
        name: entry.name,
        bytes: statSync(path).size
      };
    })
    .slice(0, 30);
}

async function waitForMetaEditorCompileSettle({ buildDir, compileLogPath, expectedEx5Path, spawnResult }) {
  const maxMs = Math.min(Math.max(positiveInteger(process.env.TIRO_MT5_COMPILE_SETTLE_MS, 10000), 1000), 60000);
  const pollMs = Math.min(Math.max(positiveInteger(process.env.TIRO_MT5_COMPILE_SETTLE_POLL_MS, 200), 50), 2000);
  const startedAt = Date.now();
  let logText = readCompileLogText(compileLogPath);
  let ex5Candidates = listDirectFilesByExtension(buildDir, ".ex5");

  if (spawnResult.error || existsSync(expectedEx5Path) || ex5Candidates.length > 0 || compileLogHasNonZeroErrors(logText)) {
    return {
      log_text: logText,
      ex5_candidates: ex5Candidates,
      elapsed_ms: Date.now() - startedAt
    };
  }

  while (Date.now() - startedAt < maxMs) {
    await sleep(pollMs);
    logText = readCompileLogText(compileLogPath);
    ex5Candidates = listDirectFilesByExtension(buildDir, ".ex5");
    if (existsSync(expectedEx5Path) || ex5Candidates.length > 0 || hasCompileResult(logText)) break;
  }

  return {
    log_text: logText,
    ex5_candidates: ex5Candidates,
    elapsed_ms: Date.now() - startedAt
  };
}

function readCompileLogText(path) {
  if (!existsSync(path)) return "";
  try {
    return readTextFileAuto(path);
  } catch {
    return "";
  }
}

function hasCompileResult(logText) {
  return /Result:\s*\d+\s+errors?,\s*\d+\s+warnings?/i.test(String(logText || ""));
}

function compileLogHasNonZeroErrors(logText) {
  const diagnostics = parseCompileDiagnostics(String(logText || ""), {});
  return Number(diagnostics.errors || 0) > 0;
}

function tailLines(value, maxLines) {
  const lines = String(value || "").split(/\r?\n/).filter(Boolean);
  return lines.slice(-Math.max(1, maxLines)).join("\n");
}

function copyEx5ToTerminalExperts(ex5Path, buildId, terminalProfileId) {
  const { profile } = selectTerminalProfile(terminalProfileId);
  if (!profile?.data_path || !existsSync(ex5Path)) return null;

  const expertRelativePath = join("TiroTemp", safeId(buildId), basename(ex5Path));
  const expertAbsolutePath = join(profile.data_path, "MQL5", "Experts", expertRelativePath);
  ensureDir(dirname(expertAbsolutePath));
  copyFileSync(ex5Path, expertAbsolutePath);

  return {
    terminal_profile_id: profile.id,
    expert_path: expertRelativePath.replaceAll("\\", "/"),
    absolute_path: expertAbsolutePath
  };
}

function parseCompileDiagnostics(logText, result) {
  const summaryMatch = logText.match(/(\d+)\s+errors?,\s+(\d+)\s+warnings?/i);
  const errorLineMatches = logText.match(/\berror\b/gi) || [];
  const warningLineMatches = logText.match(/\bwarning\b/gi) || [];
  const diagnosticLines = String(logText || "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .filter((line) => !/^Result:/i.test(line) && /\b(error|warning)\b/i.test(line));
  return {
    errors: summaryMatch ? Number(summaryMatch[1]) : errorLineMatches.length,
    warnings: summaryMatch ? Number(summaryMatch[2]) : warningLineMatches.length,
    error_lines: diagnosticLines.filter((line) => /\berror\b/i.test(line)).slice(0, 100),
    warning_lines: diagnosticLines.filter((line) => /\bwarning\b/i.test(line)).slice(0, 100),
    diagnostic_lines: diagnosticLines.slice(0, 200),
    timed_out: Boolean(result.error && result.error.code === "ETIMEDOUT"),
    process_error: result.error ? result.error.message : null,
    stdout: result.stdout || "",
    stderr: result.stderr || ""
  };
}

function prepareMt5ReportTarget(profile, runId, requestedReportPath) {
  const localReportPath = resolve(workspaceRoot, requestedReportPath);
  ensureDir(dirname(localReportPath));

  if (!profile?.data_path) {
    return {
      local_report_path: localReportPath,
      mt5_report_path: localReportPath,
      ini_value: localReportPath,
      copy_back_required: false
    };
  }

  const dataPath = resolve(profile.data_path);
  const relativeToData = relative(dataPath, localReportPath);
  const insideDataPath = relativeToData && !relativeToData.startsWith("..") && !relativeToData.includes(":");
  if (insideDataPath) {
    return {
      local_report_path: localReportPath,
      mt5_report_path: localReportPath,
      ini_value: relativeToData,
      copy_back_required: false
    };
  }

  const localReportName = basename(localReportPath) || "report.xml";
  const mt5ReportName = localReportName.replace(/\.xml$/i, "") || "report";
  // MT5 silently drops reports when the relative Report value is too long.
  // Keep the native path fixed-length; test_spec.json preserves the readable run ID mapping.
  const mt5ReportDirectory = `run_${sha256Text(runId).slice(0, 24)}`;
  const mt5ReportPath = join(dataPath, "TiroReports", mt5ReportDirectory, mt5ReportName);
  ensureDir(dirname(mt5ReportPath));
  return {
    local_report_path: localReportPath,
    mt5_report_path: mt5ReportPath,
    ini_value: relative(dataPath, mt5ReportPath),
    copy_back_required: true
  };
}

function readMt5ReportPathFromIni(iniPath, profile) {
  if (!existsSync(iniPath)) return null;
  const reportLine = readFileSync(iniPath, "utf8")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .find((line) => /^Report\s*=/i.test(line));
  if (!reportLine) return null;
  const value = reportLine.slice(reportLine.indexOf("=") + 1).trim();
  if (!value) return null;
  const dataPath = profile?.data_path || dirname(profile?.terminal_path || iniPath);
  return resolve(dataPath, value);
}

function mt5ReportCandidatePaths(path) {
  if (!path) return [];
  const extension = extname(path).toLowerCase();
  const candidates = [path];

  if (!extension) {
    candidates.push(`${path}.htm`, `${path}.html`);
    candidates.push(`${path}.xml`);
  } else if (extension === ".xml") {
    candidates.push(path.replace(/\.xml$/i, ""));
    candidates.push(`${path}.htm`, `${path}.html`);
    candidates.push(path.replace(/\.xml$/i, ".htm"), path.replace(/\.xml$/i, ".html"));
  } else if (![".htm", ".html"].includes(extension)) {
    candidates.push(`${path}.htm`, `${path}.html`);
  }

  return [...new Set(candidates)];
}

function cleanupMt5ReportArtifacts(reportTarget) {
  const paths = [
    ...mt5ReportCandidatePaths(reportTarget?.local_report_path),
    ...mt5ReportCandidatePaths(reportTarget?.mt5_report_path)
  ].filter(Boolean);
  const seen = new Set();
  for (const path of paths) {
    if (seen.has(path)) continue;
    seen.add(path);
    try {
      rmSync(path, { force: true });
    } catch {
      // Best-effort stale report cleanup.
    }
    try {
      const dir = dirname(path);
      const base = basename(path);
      if (!existsSync(dir)) continue;
      for (const entry of readdirSync(dir, { withFileTypes: true })) {
        if (entry.isFile() && entry.name.startsWith(`${base}-`)) {
          rmSync(join(dir, entry.name), { force: true });
        }
      }
    } catch {
      // Best-effort stale report sidecar cleanup.
    }
  }
}

function isFreshFile(path, minMtimeMs = 0) {
  if (!path || !existsSync(path)) return false;
  const stats = statSync(path);
  return stats.isFile() && stats.size > 0 && stats.mtimeMs >= minMtimeMs;
}

function firstExistingMt5ReportPath(path, minMtimeMs = 0) {
  return mt5ReportCandidatePaths(path).find((candidate) => isFreshFile(candidate, minMtimeMs)) || null;
}

async function waitForExistingMt5ReportPath(path, minMtimeMs = 0) {
  const maxMs = Math.min(Math.max(positiveInteger(process.env.TIRO_MT5_REPORT_SETTLE_MS, 10000), 0), 60000);
  const pollMs = Math.min(Math.max(positiveInteger(process.env.TIRO_MT5_REPORT_SETTLE_POLL_MS, 250), 50), 2000);
  const startedAt = Date.now();
  let reportPath = firstExistingMt5ReportPath(path, minMtimeMs);

  while (!reportPath && Date.now() - startedAt < maxMs) {
    await sleep(pollMs);
    reportPath = firstExistingMt5ReportPath(path, minMtimeMs);
  }

  return reportPath;
}

function mt5RunFailureDiagnostics({ reportExists, result, recentTerminalLogLines, recentTesterLogLines }) {
  if (reportExists) {
    if (result?.fatal_log_match) {
      return {
        failure_reason: "MT5 fatal log match",
        failure_category: "mt5_fatal_log_match"
      };
    }
    if (result?.timed_out) {
      return {
        failure_reason: "MT5 timed out after report was produced",
        failure_category: "mt5_timed_out_with_report"
      };
    }
    if (Number(result?.status || 0) !== 0) {
      return {
        failure_reason: "MT5 terminal exit status",
        failure_category: "mt5_terminal_exit_status"
      };
    }
    return {
      failure_reason: null,
      failure_category: null
    };
  }

  const logText = [...(recentTerminalLogLines || []), ...(recentTesterLogLines || [])].join("\n");
  if (result?.fatal_log_match) {
    return {
      failure_reason: "MT5 native report missing after fatal log match",
      failure_category: "missing_native_mt5_report_after_fatal_log_match"
    };
  }
  if (/last test passed with result|test passed|automatical testing finished/i.test(logText)) {
    return {
      failure_reason: "MT5 native report missing after successful test",
      failure_category: "missing_native_mt5_report_after_successful_test"
    };
  }
  if (result?.timed_out || result?.killed_reason) {
    return {
      failure_reason: "MT5 native report missing after terminal timeout",
      failure_category: "missing_native_mt5_report_after_timeout"
    };
  }
  return {
    failure_reason: "MT5 native report missing",
    failure_category: "missing_native_mt5_report"
  };
}

function mt5LockRoot() {
  const root = join(localWorkRoot, "control", "mt5_locks");
  ensureDir(root);
  return root;
}

function mt5ProfileLockPath(profile) {
  return join(mt5LockRoot(), `${safeId(profile?.id || profile?.terminal_path || "default")}.lock.json`);
}

async function waitForMt5MemoryHeadroom(context, runId) {
  const minFreeGb = positiveNumber(process.env.TIRO_MT5_MIN_FREE_MEMORY_GB, 0.3);
  const timeoutMs = positiveInteger(process.env.TIRO_MT5_MEMORY_WAIT_MS, 60000);
  const startedAt = Date.now();
  let status = memoryHeadroomStatus(systemMemoryStatus(), { minFreeGb });
  while (!status.ok && Date.now() - startedAt < timeoutMs) {
    context.progress?.("mt5.waiting_for_memory", {
      run_id: runId,
      free_gb: status.free_gb,
      min_free_gb: status.min_free_gb,
      waited_ms: Date.now() - startedAt
    });
    await sleep(1000);
    status = memoryHeadroomStatus(systemMemoryStatus(), { minFreeGb });
  }
  if (!status.ok) {
    context.logStep?.("mt5.memory_headroom_insufficient", {
      run_id: runId,
      free_gb: status.free_gb,
      used_pct: status.used_pct,
      min_free_gb: status.min_free_gb,
      waited_ms: Date.now() - startedAt
    });
    throw new Error(`MT5 launch deferred: ${status.reason}`);
  }
  return { ...status, waited_ms: Date.now() - startedAt };
}

function processIsAlive(pid) {
  const number = Number(pid);
  if (!Number.isFinite(number) || number <= 0) return false;
  try {
    process.kill(number, 0);
    return true;
  } catch {
    return false;
  }
}

async function acquireMt5ProfileLock({ profile, runId, timeoutMs, context }) {
  const startedAt = Date.now();
  const lockPath = mt5ProfileLockPath(profile);
  const waitMs = positiveNumber(process.env.TIRO_MT5_PROFILE_LOCK_WAIT_MS, Math.max(30000, timeoutMs || 300000));
  const staleMs = positiveNumber(process.env.TIRO_MT5_PROFILE_LOCK_STALE_MS, Math.max(waitMs + 60000, 10 * 60 * 1000));
  const lockRecord = {
    pid: process.pid,
    run_id: runId,
    profile_id: profile?.id || null,
    terminal_path: profile?.terminal_path || null,
    started_at: nowIso()
  };

  while (Date.now() - startedAt <= waitMs) {
    try {
      writeFileSync(lockPath, `${JSON.stringify(lockRecord, null, 2)}\n`, { flag: "wx" });
      const waitedMs = Date.now() - startedAt;
      if (waitedMs > 0) {
        context?.logStep?.("mt5.profile_lock.acquired", {
          run_id: runId,
          terminal_profile_id: profile?.id || null,
          lock_path: lockPath,
          waited_ms: waitedMs
        });
      }
      return {
        ...lockRecord,
        lock_path: lockPath,
        waited_ms: waitedMs
      };
    } catch (error) {
      if (error?.code !== "EEXIST") throw error;
      let existing = null;
      try {
        existing = readJson(lockPath);
      } catch {
        existing = null;
      }
      const existingStartedMs = Date.parse(existing?.started_at || "") || 0;
      const staleByAge = existingStartedMs && Date.now() - existingStartedMs > staleMs;
      const staleByPid = existing?.pid && !processIsAlive(existing.pid);
      if (!existing || staleByAge || staleByPid) {
        try {
          unlinkSync(lockPath);
          context?.logStep?.("mt5.profile_lock.stale_removed", {
            run_id: runId,
            terminal_profile_id: profile?.id || null,
            lock_path: lockPath,
            stale_by_age: Boolean(staleByAge),
            stale_by_pid: Boolean(staleByPid)
          });
          continue;
        } catch {
          // Another caller may have removed or replaced the lock first.
        }
      }
      await sleep(1000);
    }
  }

  throw new Error(`Timed out waiting for MT5 terminal profile lock: ${profile?.id || "default"}`);
}

function releaseMt5ProfileLock(lock, context) {
  if (!lock?.lock_path) return;
  try {
    const current = readJson(lock.lock_path);
    if (Number(current?.pid) === Number(lock.pid) && current?.run_id === lock.run_id) {
      unlinkSync(lock.lock_path);
      context?.logStep?.("mt5.profile_lock.released", {
        run_id: lock.run_id,
        terminal_profile_id: lock.profile_id,
        lock_path: lock.lock_path
      });
    }
  } catch {
    // Lock cleanup should not mask the MT5 result.
  }
}

function readTesterIniFields(iniPath) {
  if (!existsSync(iniPath)) return {};
  const fields = {};
  for (const line of readFileSync(iniPath, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("[") || !trimmed.includes("=")) continue;
    const index = trimmed.indexOf("=");
    const key = trimmed.slice(0, index).trim().toLowerCase();
    const value = trimmed.slice(index + 1).trim();
    fields[key] = value;
  }
  return fields;
}

registerTool(
  "mt5.generate_ini",
  {
    run_id: z.string().min(1),
    variant_id: z.string().min(1),
    temporary_ex5_path: z.string().min(1),
    symbol: z.string().min(1),
    timeframe: z.string().min(1),
    from_date: z.string().min(1),
    to_date: z.string().min(1),
    model: z.string().default("ohlc"),
    optimization: z.boolean().default(false),
    deposit: z.number().default(10000),
    currency: z.string().default("USD"),
    leverage: z.number().default(100),
    ini_path: z.string().optional(),
    report_path: z.string().optional(),
    login: z.string().optional(),
    password: z.string().optional(),
    server: z.string().optional(),
    terminal_profile_id: z.string().optional(),
    visual: z.boolean().default(false),
    use_local: z.boolean().default(true),
    use_remote: z.boolean().default(false),
    use_cloud: z.boolean().default(false),
    shutdown_terminal: z.boolean().default(true),
    replace_report: z.boolean().default(true),
    expert_parameters: z.array(z.object({
      name: z.string().min(1),
      value: z.union([z.string(), z.number(), z.boolean()]),
      start: z.union([z.string(), z.number(), z.boolean()]).optional(),
      step: z.union([z.string(), z.number(), z.boolean()]).optional(),
      stop: z.union([z.string(), z.number(), z.boolean()]).optional(),
      optimize: z.boolean().default(false)
    })).optional()
  },
  async (spec) => {
    const runDir = join(localWorkRoot, "runs", spec.run_id);
    const iniPath = spec.ini_path ? resolve(workspaceRoot, spec.ini_path) : join(runDir, "tester.ini");
    const reportPath = spec.report_path || join(runDir, "report.xml");
    const { profile } = selectTerminalProfile(spec.terminal_profile_id);
    const reportTarget = prepareMt5ReportTarget(profile, spec.run_id, reportPath);
    if (spec.replace_report) {
      cleanupMt5ReportArtifacts(reportTarget);
    }
    const mappingPath =
      existsSync(join(workspaceRoot, "config/mt5/ini_mapping.json"))
        ? join(workspaceRoot, "config/mt5/ini_mapping.json")
        : join(workspaceRoot, "config/mt5/ini_mapping.example.json");
    const mapping = existsSync(mappingPath) ? readJson(mappingPath) : { tester_section: "Tester", key_map: {} };
    const keys = mapping.key_map || {};
    const login = spec.login || process.env.MT5_LOGIN;
    const password = spec.password || process.env.MT5_PASSWORD;
    const server = spec.server || process.env.MT5_SERVER;
    const expertParameters = buildMt5ExpertParameters(spec.expert_parameters);
    const expertParametersPath = expertParameters.length
      ? writeMt5ExpertParametersFile(runDir, profile, spec.run_id, expertParameters)
      : null;
    const lines = [
      ...(login || password || server
        ? [
            "[Common]",
            ...(login ? [`${keys.login || "Login"}=${login}`] : []),
            ...(server ? [`${keys.server || "Server"}=${server}`] : []),
            ...(password ? [`${keys.password || "Password"}=${password}`] : []),
            `${keys.keep_private || "KeepPrivate"}=1`,
            "",
          ]
        : []),
      `[${mapping.tester_section || "Tester"}]`,
      ...(login ? [`${keys.login || "Login"}=${login}`] : []),
      `${keys.expert || "Expert"}=${normalizeTesterExpertPath(spec.temporary_ex5_path)}`,
      `${keys.symbol || "Symbol"}=${spec.symbol}`,
      `${keys.period || "Period"}=${spec.timeframe}`,
      `${keys.model || "Model"}=${normalizeTesterModel(spec.model)}`,
      `${keys.from_date || "FromDate"}=${spec.from_date}`,
      `${keys.to_date || "ToDate"}=${spec.to_date}`,
      `${keys.optimization || "Optimization"}=${spec.optimization ? "1" : "0"}`,
      `${keys.deposit || "Deposit"}=${spec.deposit}`,
      `${keys.currency || "Currency"}=${spec.currency}`,
      `${keys.leverage || "Leverage"}=${spec.leverage}`,
      ...(expertParametersPath ? [`${keys.expert_parameters || "ExpertParameters"}=${expertParametersPath.ini_value}`] : []),
      `${keys.report || "Report"}=${reportTarget.ini_value}`,
      `${keys.replace_report || "ReplaceReport"}=${boolIni(spec.replace_report)}`,
      `${keys.shutdown_terminal || "ShutdownTerminal"}=${boolIni(spec.shutdown_terminal)}`,
      `${keys.visual || "Visual"}=${boolIni(spec.visual)}`,
      `${keys.use_local || "UseLocal"}=${boolIni(spec.use_local)}`,
      `${keys.use_remote || "UseRemote"}=${boolIni(spec.use_remote)}`,
      `${keys.use_cloud || "UseCloud"}=${boolIni(spec.use_cloud)}`,
      ""
    ];

    writeText(iniPath, lines.join("\n"));
    writeJson(join(runDir, "test_spec.json"), {
      ...spec,
      login: login || null,
      password_present: Boolean(password),
      password: undefined,
      server: server || null,
      expert_parameters_path: expertParametersPath?.local_path || null,
      mt5_expert_parameters_path: expertParametersPath?.mt5_path || null,
      mt5_expert_parameters_ini_value: expertParametersPath?.ini_value || null,
      report_path: reportTarget.local_report_path,
      mt5_report_path: reportTarget.mt5_report_path,
      report_copy_back_required: reportTarget.copy_back_required,
      ini_path: iniPath
    });

    return ok(
      {
        run_id: spec.run_id,
        ini_path: iniPath,
        report_path: reportTarget.local_report_path,
        mt5_report_path: reportTarget.mt5_report_path,
        mt5_report_ini_value: reportTarget.ini_value,
        expert_parameters_path: expertParametersPath?.local_path || null,
        mt5_expert_parameters_path: expertParametersPath?.mt5_path || null,
        mt5_expert_parameters_ini_value: expertParametersPath?.ini_value || null,
        mt5_report_candidate_paths: mt5ReportCandidatePaths(reportTarget.mt5_report_path),
        mapping_path: mappingPath,
        account: {
          login_present: Boolean(login),
          password_present: Boolean(password),
          server_present: Boolean(server)
        },
        note: "This only generates .ini. It does not run MT5."
      },
      [localArtifact(iniPath), localArtifact(join(runDir, "test_spec.json"))]
    );
  }
);

function buildMt5ExpertParameters(parameters) {
  const rows = [];
  for (const parameter of Array.isArray(parameters) ? parameters : []) {
    const name = String(parameter?.name || "").trim();
    if (!name || name.includes("\0") || /[\r\n=]/.test(name)) continue;
    rows.push({
      name,
      value: parameter.value,
      start: parameter.start,
      step: parameter.step,
      stop: parameter.stop,
      optimize: Boolean(parameter.optimize)
    });
  }
  return rows;
}

function writeMt5ExpertParametersFile(runDir, profile, runId, parameters) {
  const localPath = join(runDir, "expert_parameters.set");
  const text = [
    `; generated by Tiro for ${safeId(runId)}`,
    "; temporary MT5 tester input parameters",
    "; name=value||start||step||stop||selected",
    ...parameters.map((parameter) => mt5SetParameterLine(parameter)),
    ""
  ].join("\n");
  writeText(localPath, text);

  if (!profile?.data_path) {
    return { local_path: localPath, mt5_path: localPath, ini_value: localPath };
  }

  const dataPath = resolve(profile.data_path);
  const testerDir = join(dataPath, "MQL5", "Profiles", "Tester");
  const setName = `${safeId(runId).slice(0, 80)}.set`;
  const mt5Path = join(testerDir, setName);
  writeText(mt5Path, text);
  return { local_path: localPath, mt5_path: mt5Path, ini_value: setName };
}

function mt5ExpertParametersProfileFile(profile, runId, iniFields) {
  const value = String(iniFields?.expertparameters || "").trim();
  if (!value || !profile?.data_path) return null;

  const expectedName = `${safeId(runId).slice(0, 80)}.set`;
  if (basename(value) !== expectedName) return null;

  const testerDir = join(resolve(profile.data_path), "MQL5", "Profiles", "Tester");
  const candidate = /^[A-Za-z]:[\\/]/.test(value) || value.includes("\\") || value.includes("/")
    ? resolve(value)
    : join(testerDir, value);

  if (!isPathInsideOrSelf(testerDir, candidate)) return null;
  return candidate;
}

function cleanupMt5ExpertParametersProfileFile(profile, runId, iniFields, context) {
  const candidate = mt5ExpertParametersProfileFile(profile, runId, iniFields);
  if (!candidate || !existsSync(candidate)) return null;

  try {
    rmSync(candidate, { force: true });
    context?.logStep?.("mt5.expert_parameters.cleaned", {
      run_id: runId,
      path: candidate
    });
    return candidate;
  } catch (error) {
    context?.logStep?.("mt5.expert_parameters.cleanup_failed", {
      run_id: runId,
      path: candidate,
      error: String(error?.message || error)
    });
    return null;
  }
}

function mt5SetParameterLine(parameter) {
  const value = mt5SetValue(parameter.value);
  if (!parameter.optimize) return `${parameter.name}=${value}`;
  const start = mt5SetValue(parameter.start ?? parameter.value);
  const step = mt5SetValue(parameter.step ?? 1);
  const stop = mt5SetValue(parameter.stop ?? parameter.value);
  return `${parameter.name}=${value}||${start}||${step}||${stop}||Y`;
}

function mt5SetValue(value) {
  if (typeof value === "boolean") return value ? "true" : "false";
  if (typeof value === "number" && Number.isFinite(value)) return Number.isInteger(value) ? String(value) : Number(value).toFixed(10).replace(/\.?0+$/, "");
  return String(value ?? "").replace(/[\r\n]/g, " ").slice(0, 240);
}

registerTool(
  "mt5.run_test",
  {
    run_id: z.string().min(1),
    ini_path: z.string().min(1),
    terminal_profile_id: z.string().optional(),
    timeout_ms: z.number().int().positive().default(300000),
    report_path: z.string().optional(),
    strategy_id: z.string().optional(),
    variant_id: z.string().optional(),
    run_type: z.enum(["broad_characterization", "optimization", "forward_test", "final_reoptimization", "weekly_refresh", "manual_fixture"]).default("manual_fixture")
  },
  async ({ run_id, ini_path, terminal_profile_id, timeout_ms, report_path, strategy_id, variant_id, run_type }, context = {}) => {
    const { path: profilePath, profile } = selectTerminalProfile(terminal_profile_id);
    if (!profile) {
      return fail("Missing MT5 terminal profile.", {
        terminal_profile_path: profilePath,
        terminal_profile_id
      });
    }

    if (!existsSync(profile.terminal_path)) {
      return fail("MT5 terminal path does not exist.", {
        terminal_profile_path: profilePath,
        terminal_path: profile.terminal_path
      });
    }

    const resolvedIniPath = resolve(workspaceRoot, ini_path);
    if (!existsSync(resolvedIniPath)) {
      return fail("MT5 tester .ini path does not exist.", {
        ini_path: resolvedIniPath
      });
    }

    const runDir = join(localWorkRoot, "runs", safeId(run_id));
    ensureDir(runDir);

    const args = ["/portable", `/config:${resolvedIniPath}`];
    const startedAt = Date.now();
    const launchMode = process.env.MT5_TERMINAL_LAUNCH_MODE || profile.launch_mode || "direct";
    const profileLock = await acquireMt5ProfileLock({ profile, runId: run_id, timeoutMs: timeout_ms, context });
    let result;
    let durationMs;
    let terminalLogPath;
    let testerLogPath;
    let testerLogFilePath;
    let expectedReportPath;
    let mt5ReportPath;
    let actualMt5ReportPath;
    let reportExists;
    let recentTerminalLogLines;
    let recentTesterLogLines;
    let failureDiagnostics;
    const testerEvidencePath = testerEvidencePathFromIni(resolvedIniPath);
    const iniFields = readTesterIniFields(resolvedIniPath);
    if (testerEvidencePath) rmSync(testerEvidencePath, { force: true });
    let reportSource = "native_mt5_report";
    try {
      context.logStep?.("mt5.run_test.launch", {
        run_id,
        launch_mode: launchMode,
        terminal_profile_id: profile.id,
        lock_path: profileLock.lock_path,
        lock_wait_ms: profileLock.waited_ms
      });
      context.progress?.("mt5.launch", {
        run_id,
        launch_mode: launchMode,
        terminal_profile_id: profile.id,
        lock_wait_ms: profileLock.waited_ms,
        timeout_ms
      });
      const staleTerminalPids = terminateMt5ProfileProcesses(profile);
      if (staleTerminalPids.length > 0) {
        context.logStep?.("mt5.stale_terminal_processes_stopped", {
          run_id,
          terminal_profile_id: profile.id,
          process_ids: staleTerminalPids
        });
        await sleep(1000);
      }
      prepareMt5AutomatedChartProfile(profile, context);
      const memoryHeadroom = await waitForMt5MemoryHeadroom(context, run_id);
      context.logStep?.("mt5.memory_headroom_ready", {
        run_id,
        free_gb: memoryHeadroom.free_gb,
        min_free_gb: memoryHeadroom.min_free_gb,
        waited_ms: memoryHeadroom.waited_ms
      });
      if (launchMode === "scheduled_interactive") {
        result = await runMt5TerminalScheduled(profile, args, timeout_ms, context);
        const scheduledStall = result.killed_reason === "scheduled_task_stalled";
        const scheduledTimeout = ["scheduled_task_start_timeout", "timeout"].includes(result.killed_reason);
        const scheduledLaunchFailure = ["interactive_session_unavailable", "scheduled_task_create_failed", "scheduled_task_run_failed"].includes(result.killed_reason);
        const optimizerDirectFallbackBlocked = run_type === "optimization";
        const directFallbackAllowed = !optimizerDirectFallbackBlocked && ((scheduledStall && truthyEnvValue(process.env.MT5_DIRECT_FALLBACK_ON_SCHEDULED_STALL ?? "true"))
          || (scheduledTimeout && truthyEnvValue(process.env.MT5_DIRECT_FALLBACK_ON_SCHEDULED_TIMEOUT ?? "true"))
          || (scheduledLaunchFailure && truthyEnvValue(process.env.MT5_DIRECT_FALLBACK_ON_SCHEDULED_LAUNCH_FAILURE ?? "true")));
        if (directFallbackAllowed) {
          context.logStep?.("mt5.run_test.direct_fallback", {
            run_id,
            scheduled_task_name: result.scheduled_task_name || null,
            reason: result.killed_reason
          });
          terminateMt5ProfileProcesses(profile);
          await sleep(1000);
          const configuredFallbackTimeoutMs = Number(process.env.MT5_DIRECT_FALLBACK_TIMEOUT_MS || timeout_ms);
          const directFallbackTimeoutMs = Math.max(
            60000,
            Math.min(3600000, Number.isFinite(configuredFallbackTimeoutMs) ? configuredFallbackTimeoutMs : timeout_ms)
          );
          const fallbackReason = result.killed_reason || "scheduled_launch_failure";
          result = await runMt5Terminal(profile, args, directFallbackTimeoutMs, context);
          result.launch_fallback = `direct_after_${fallbackReason}`;
        } else if (optimizerDirectFallbackBlocked && (scheduledStall || scheduledTimeout || scheduledLaunchFailure)) {
          context.logStep?.("mt5.run_test.direct_fallback_skipped", {
            run_id,
            scheduled_task_name: result.scheduled_task_name || null,
            reason: result.killed_reason,
            policy: "optimizer_retry_owned_by_autonomous_loop_no_session0_fallback"
          });
        }
      } else {
        result = await runMt5Terminal(profile, args, timeout_ms, context);
      }
      context.logStep?.("mt5.run_test.terminal_finished", {
        run_id,
        launch_mode: launchMode,
        launch_fallback: result.launch_fallback || null,
        exit_status: result.status,
        timed_out: Boolean(result.timed_out),
        killed_reason: result.killed_reason || null,
        fatal_log_match_present: Boolean(result.fatal_log_match)
      });
      let reportFreshAfterMs = startedAt - 1000;
      durationMs = Date.now() - startedAt;
      context.progress?.("mt5.collect_report", { run_id, duration_ms: durationMs });
      terminalLogPath = join(profile.data_path || dirname(profile.terminal_path), "logs");
      testerLogPath = join(profile.data_path || dirname(profile.terminal_path), "Tester", "logs");
      testerLogFilePath = todayTesterLogPath(profile.data_path || dirname(profile.terminal_path));
      expectedReportPath = resolve(workspaceRoot, report_path || join(runDir, "report.xml"));
      mt5ReportPath = readMt5ReportPathFromIni(resolvedIniPath, profile);
      actualMt5ReportPath = await waitForExistingMt5ReportPath(mt5ReportPath, reportFreshAfterMs);
      if (actualMt5ReportPath) {
        ensureDir(dirname(expectedReportPath));
        copyFileSync(actualMt5ReportPath, expectedReportPath);
      }
      reportExists = isFreshFile(expectedReportPath, reportFreshAfterMs);
      if (!reportExists
        && launchMode === "scheduled_interactive"
        && run_type !== "optimization"
        && Number(result?.status) === 0
        && !result?.timed_out
        && !result?.fatal_log_match
        && truthyEnvValue(process.env.MT5_DIRECT_REPORT_FALLBACK ?? "false")) {
        context.logStep?.("mt5.run_test.direct_report_fallback", {
          run_id,
          terminal_profile_id: profile.id,
          reason: "scheduled_run_completed_without_report"
        });
        terminateMt5ProfileProcesses(profile);
        await sleep(1000);
        for (const candidatePath of [
          ...mt5ReportCandidatePaths(mt5ReportPath),
          ...mt5ReportCandidatePaths(expectedReportPath)
        ]) {
          try {
            rmSync(candidatePath, { force: true });
          } catch {
            // Best-effort cleanup before the direct fallback.
          }
        }
        reportFreshAfterMs = Date.now() - 1000;
        const remainingTimeoutMs = Math.max(60000, timeout_ms - (Date.now() - startedAt));
        result = await runMt5Terminal(profile, args, remainingTimeoutMs, context);
        actualMt5ReportPath = await waitForExistingMt5ReportPath(mt5ReportPath, reportFreshAfterMs);
        if (actualMt5ReportPath) {
          ensureDir(dirname(expectedReportPath));
          copyFileSync(actualMt5ReportPath, expectedReportPath);
        }
        reportExists = isFreshFile(expectedReportPath, reportFreshAfterMs);
        durationMs = Date.now() - startedAt;
      }
      const freshTesterEvidence = testerEvidencePath && isFreshFile(testerEvidencePath, startedAt - 1000);
      if (reportExists && freshTesterEvidence && truthyEnvValue(process.env.TIRO_MT5_FORCE_TESTER_EVIDENCE_RECOVERY ?? "false")) {
        rmSync(expectedReportPath, { force: true });
        reportExists = false;
        actualMt5ReportPath = null;
      }
      if (!reportExists && freshTesterEvidence) {
        const recovered = buildReportFromTesterEvidence(testerEvidencePath, result.tester_log_file_path || testerLogFilePath);
        if (recovered?.html) {
          ensureDir(dirname(expectedReportPath));
          writeText(expectedReportPath, recovered.html);
          reportExists = isFreshFile(expectedReportPath, startedAt - 1000);
          reportSource = "tester_statistics_evidence";
          result.status = 0;
          result.timed_out = false;
          result.killed_reason = result.killed_reason === "timeout" ? "tester_evidence_recovered_after_timeout" : result.killed_reason;
          context.logStep?.("mt5.run_test.tester_evidence_recovered", {
            run_id,
            tester_evidence_path: testerEvidencePath,
            deal_count: recovered.deal_count,
            metric_count: recovered.metric_count
          });
        }
      }
      recentTerminalLogLines = readRecentMt5LogLines(result.terminal_log_file_path, 30);
      recentTesterLogLines = readRecentMt5LogLines(result.tester_log_file_path || testerLogFilePath, 60);
      failureDiagnostics = mt5RunFailureDiagnostics({
        reportExists,
        result,
        recentTerminalLogLines,
        recentTesterLogLines
      });
      context.logStep?.("mt5.run_test.report_checked", {
        run_id,
        report_exists: reportExists,
        native_report_missing: !reportExists,
        mt5_report_found: Boolean(actualMt5ReportPath),
        failure_reason: failureDiagnostics.failure_reason
      });
      context.progress?.("mt5.report_checked", {
        run_id,
        report_exists: reportExists,
        mt5_report_found: Boolean(actualMt5ReportPath),
        failure_reason: failureDiagnostics.failure_reason
      });
    } finally {
      cleanupMt5ExpertParametersProfileFile(profile, run_id, iniFields, context);
      const stoppedTerminalPids = terminateMt5ProfileProcesses(profile);
      if (stoppedTerminalPids.length > 0) {
        context.logStep?.("mt5.run_test.terminal_cleanup", {
          run_id,
          terminal_profile_id: profile.id,
          process_ids: stoppedTerminalPids
        });
      }
      releaseMt5ProfileLock(profileLock, context);
    }
    const artifacts = [];
    const dbResult = await withDb(async (client) => {
      const dbStrategyId = await optionalExistingStrategyId(client, strategy_id);
      const dbVariantId = await optionalExistingVariantId(client, variant_id);
      if (!dbStrategyId || !dbVariantId) {
        return { run_recorded: false, reason: "strategy_id_and_variant_id_required" };
      }
      await dbWriteRunAndMetrics(client, {
        run_id,
        strategy_id: dbStrategyId,
        variant_id: dbVariantId,
        run_type,
        symbol: iniFields.symbol || "",
        timeframe: iniFields.period || "",
        from_date: iniFields.fromdate || "2020.01.01",
        to_date: iniFields.todate || todayPgDate(),
        model: iniFields.model || "ohlc",
        status: reportExists && result.status === 0 && !result.timed_out ? "completed" : "failed",
        failure_category: reportExists ? null : failureDiagnostics.failure_category,
        manifest_json: {
          ini_path: resolvedIniPath,
          report_path: expectedReportPath,
          mt5_report_path: mt5ReportPath,
          terminal_log_file_path: result.terminal_log_file_path,
          tester_log_file_path: result.tester_log_file_path || testerLogFilePath,
          native_report_missing: !reportExists,
          failure_reason: failureDiagnostics.failure_reason,
          failure_category: failureDiagnostics.failure_category
        },
        metrics: null,
        window_label: "mt5_run"
      });
      return {
        run_recorded: true,
        strategy_id_recorded: dbStrategyId,
        variant_id_recorded: dbVariantId
      };
    });

    const data = {
      run_id,
      terminal_profile_id: profile.id,
      terminal_profile_path: profilePath,
      terminal_path: profile.terminal_path,
      launch_mode: launchMode,
      launch_fallback: result.launch_fallback || null,
      ini_path: resolvedIniPath,
      report_path: expectedReportPath,
      report_exists: reportExists,
      native_report_missing: !reportExists,
      report_source: reportSource,
      tester_evidence_path: testerEvidencePath,
      failure_reason: failureDiagnostics.failure_reason,
      failure_category: failureDiagnostics.failure_category,
      mt5_report_path: mt5ReportPath,
      mt5_report_actual_path: actualMt5ReportPath,
      mt5_report_candidate_paths: mt5ReportCandidatePaths(mt5ReportPath),
      mt5_report_exists: Boolean(actualMt5ReportPath),
      mt5_profile_lock: {
        lock_path: profileLock.lock_path,
        waited_ms: profileLock.waited_ms
      },
      db: dbResult,
      terminal_log_path: terminalLogPath,
      terminal_log_file_path: result.terminal_log_file_path,
      tester_log_path: testerLogPath,
      tester_log_file_path: result.tester_log_file_path || testerLogFilePath,
      exit_status: result.status,
      signal: result.signal,
      duration_ms: durationMs,
      timed_out: result.timed_out,
      killed_reason: result.killed_reason,
      fatal_log_match: result.fatal_log_match,
      recent_terminal_log_lines: recentTerminalLogLines,
      recent_tester_log_lines: recentTesterLogLines.slice(-30),
      process_error: result.error ? result.error.message : null,
      stdout: result.stdout || "",
      stderr: result.stderr || ""
    };
    if (result.status !== 0 || result.timed_out || result.fatal_log_match || !reportExists) {
      return fail("MT5 run did not complete with a fresh native report.", data);
    }
    return ok(data, artifacts);
  }
);

function testerEvidencePathFromIni(iniPath) {
  const text = existsSync(iniPath) ? readTextFileAuto(iniPath) : "";
  const expert = text.match(/^Expert\s*=\s*(.+)$/im)?.[1]?.trim().replaceAll("/", "\\");
  const buildId = expert?.match(/^TiroTemp\\([^\\]+)\\/i)?.[1];
  const appData = process.env.APPDATA || join(process.env.USERPROFILE || "", "AppData", "Roaming");
  return buildId && appData
    ? join(appData, "MetaQuotes", "Terminal", "Common", "Files", "TiroEvidence", `${safeId(buildId)}.csv`)
    : null;
}

function buildReportFromTesterEvidence(path, testerLogPath) {
  const lines = readTextFileAuto(path).split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  if (!lines.some((line) => line === "COMPLETE|1") || !lines.some((line) => line === "TIRO_TESTER_EVIDENCE|1")) return null;
  const metrics = {};
  const deals = [];
  for (const line of lines) {
    const fields = line.split("|");
    if (fields[0] === "METRIC" && fields[1]) metrics[fields[1]] = Number(fields[2]);
    if (fields[0] === "DEAL" && fields.length >= 12) {
      deals.push({
        ticket: fields[1],
        time: Number(fields[2]),
        symbol: fields[3],
        type: Number(fields[4]),
        entry: Number(fields[5]),
        volume: Number(fields[6]),
        price: Number(fields[7]),
        commission: Number(fields[8]),
        swap: Number(fields[9]),
        profit: Number(fields[10]),
        fee: Number(fields[11])
      });
    }
  }
  if (!Number.isFinite(metrics.initial_deposit) || !deals.length) return null;
  let realizedBalance = Number(metrics.initial_deposit);
  let minimumRealizedBalance = realizedBalance;
  for (const deal of deals) {
    if (deal.type === 2) continue;
    realizedBalance += finiteOrZero(deal.commission) + finiteOrZero(deal.swap) + finiteOrZero(deal.profit) + finiteOrZero(deal.fee);
    minimumRealizedBalance = Math.min(minimumRealizedBalance, realizedBalance);
  }
  metrics.balance_drawdown_absolute = Math.max(0, Number(metrics.initial_deposit) - minimumRealizedBalance);
  const testerText = testerLogPath && existsSync(testerLogPath) ? readTextFileAuto(testerLogPath) : "";
  const generationMatches = [...testerText.matchAll(/(\d+)\s+ticks,\s+(\d+)\s+bars generated/gi)];
  const generation = generationMatches.at(-1);
  if (generation) {
    metrics.generated_ticks = Number(generation[1]);
    metrics.generated_bars = Number(generation[2]);
  }
  const metricLabels = {
    initial_deposit: "Initial Deposit",
    generated_bars: "Bars",
    generated_ticks: "Ticks",
    total_net_profit: "Total Net Profit",
    gross_profit: "Gross Profit",
    gross_loss: "Gross Loss",
    profit_factor: "Profit Factor",
    expected_payoff: "Expected Payoff",
    total_trades: "Total Trades",
    deal_count: "Total Deals",
    short_trades: "Short Trades",
    long_trades: "Long Trades",
    profit_trades: "Profit Trades",
    loss_trades: "Loss Trades",
    balance_drawdown_absolute: "Balance Drawdown Absolute",
    balance_drawdown_maximal: "Balance Drawdown Maximal",
    balance_drawdown_relative: "Balance Drawdown Relative",
    equity_drawdown_absolute: "Equity Drawdown Absolute",
    equity_drawdown_maximal: "Equity Drawdown Maximal",
    equity_drawdown_relative: "Equity Drawdown Relative"
  };
  const metricRows = Object.entries(metricLabels)
    .filter(([key]) => Number.isFinite(metrics[key]))
    .map(([key, label]) => `<tr><td>${escapeHtmlText(label)}:</td><td>${escapeHtmlText(metrics[key])}</td></tr>`)
    .join("\n");
  let balance = Number(metrics.initial_deposit);
  const dealRows = deals.map((deal) => {
    const isBalance = deal.type === 2;
    if (!isBalance) balance += finiteOrZero(deal.commission) + finiteOrZero(deal.swap) + finiteOrZero(deal.profit) + finiteOrZero(deal.fee);
    const cells = [
      formatMt5EvidenceTime(deal.time),
      deal.ticket,
      deal.symbol,
      mt5DealTypeName(deal.type),
      mt5DealEntryName(deal.entry),
      deal.volume,
      deal.price,
      deal.ticket,
      deal.commission,
      deal.swap,
      deal.profit,
      Number(balance.toFixed(8)),
      "Tiro tester evidence"
    ];
    return `<tr>${cells.map((value) => `<td>${escapeHtmlText(value)}</td>`).join("")}</tr>`;
  }).join("\n");
  return {
    metric_count: Object.keys(metrics).length,
    deal_count: deals.length,
    html: `<!doctype html><html><body><table>${metricRows}</table><table><tr><th>Deals</th></tr><tr><th>Time</th><th>Deal</th><th>Symbol</th><th>Type</th><th>Direction</th><th>Volume</th><th>Price</th><th>Order</th><th>Commission</th><th>Swap</th><th>Profit</th><th>Balance</th><th>Comment</th></tr>${dealRows}</table></body></html>`
  };
}

function finiteOrZero(value) {
  return Number.isFinite(Number(value)) ? Number(value) : 0;
}

function formatMt5EvidenceTime(seconds) {
  const date = new Date(Number(seconds) * 1000);
  if (!Number.isFinite(date.getTime())) return "";
  return date.toISOString().slice(0, 19).replace("T", " ").replaceAll("-", ".");
}

function mt5DealTypeName(type) {
  return ({ 0: "buy", 1: "sell", 2: "balance", 3: "credit", 4: "charge", 5: "correction", 6: "bonus", 7: "commission" })[type] || String(type);
}

function mt5DealEntryName(entry) {
  return ({ 0: "in", 1: "out", 2: "inout", 3: "out by" })[entry] || String(entry);
}

function escapeHtmlText(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function runMt5Terminal(profile, args, timeoutMs, context = {}) {
  const dataPath = profile.data_path || dirname(profile.terminal_path);
  const terminalLogFilePath = todayTerminalLogPath(dataPath);
  const testerLogFilePath = todayTesterLogPath(dataPath);
  const initialLogSize = existsSync(terminalLogFilePath) ? statSync(terminalLogFilePath).size : 0;
  const initialTesterLogSize = existsSync(testerLogFilePath) ? statSync(testerLogFilePath).size : 0;
  const child = spawn(profile.terminal_path, args, {
    cwd: dataPath,
    windowsHide: true,
    stdio: ["ignore", "pipe", "pipe"]
  });
  const stdout = [];
  const stderr = [];
  let status = null;
  let signal = null;
  let timedOut = false;
  let killedReason = null;
  let fatalLogMatch = null;
  let completedEvidenceObserved = false;
  let testerCompletionObservedAt = 0;
  const expectedIniPath = scheduledMt5IniPath(args);
  const expectedMt5ReportPath = expectedIniPath ? readMt5ReportPathFromIni(expectedIniPath, profile) : null;
  const testerEvidencePath = expectedIniPath ? testerEvidencePathFromIni(expectedIniPath) : null;
  const completionEvidenceSettleMs = Math.max(
    5000,
    Math.min(60000, Number(process.env.MT5_COMPLETION_EVIDENCE_SETTLE_SECONDS || 15) * 1000)
  );

  child.stdout?.on("data", (chunk) => stdout.push(chunk.toString()));
  child.stderr?.on("data", (chunk) => stderr.push(chunk.toString()));
  child.on("exit", (exitStatus, exitSignal) => {
    status = completedEvidenceObserved ? 0 : exitStatus;
    signal = exitSignal;
  });

  const startedAt = Date.now();
  let lastProgressAt = 0;
  while (status === null && signal === null) {
    if (Date.now() - lastProgressAt >= 15000) {
      lastProgressAt = Date.now();
      context.progress?.("mt5.terminal_running", {
        terminal_path: profile.terminal_path,
        elapsed_seconds: Math.round((Date.now() - startedAt) / 1000),
        timeout_seconds: Math.round(timeoutMs / 1000)
      });
    }
    if (Date.now() - startedAt > timeoutMs) {
      timedOut = true;
      killedReason = "timeout";
      child.kill();
      break;
    }

    fatalLogMatch =
      readFatalMt5LogMatch(terminalLogFilePath, initialLogSize) ||
      readFatalMt5LogMatch(testerLogFilePath, initialTesterLogSize);
    if (fatalLogMatch) {
      killedReason = "fatal_log_match";
      child.kill();
      break;
    }

    if (!testerCompletionObservedAt && readScheduledMt5TesterCompletionState(testerLogFilePath, initialTesterLogSize).completion_observed) {
      testerCompletionObservedAt = Date.now();
      context.logStep?.("mt5.direct_test.tester_completed", {
        report_settle_seconds: Math.round(completionEvidenceSettleMs / 1000)
      });
    }
    if (testerCompletionObservedAt && Date.now() - testerCompletionObservedAt >= completionEvidenceSettleMs) {
      const completedReportPath = expectedMt5ReportPath
        ? firstExistingMt5ReportPath(expectedMt5ReportPath, startedAt - 1000)
        : null;
      const completedTesterEvidencePath = testerEvidencePath && isFreshFile(testerEvidencePath, startedAt - 1000)
        ? testerEvidencePath
        : null;
      if (completedReportPath || completedTesterEvidencePath) {
        completedEvidenceObserved = true;
        status = 0;
        child.kill();
        context.logStep?.("mt5.direct_test.evidence_complete", {
          report_path: completedReportPath || null,
          tester_evidence_path: completedTesterEvidencePath || null,
          lingering_terminal_stopped: true
        });
        break;
      }
    }

    await sleep(1000);
  }

  if (killedReason) {
    await sleep(1000);
  }

  if (!fatalLogMatch) {
    fatalLogMatch =
      readFatalMt5LogMatch(terminalLogFilePath, initialLogSize) ||
      readFatalMt5LogMatch(testerLogFilePath, initialTesterLogSize);
  }

  return {
    status,
    signal,
    timed_out: timedOut,
    killed_reason: killedReason,
    fatal_log_match: fatalLogMatch,
    terminal_log_file_path: terminalLogFilePath,
    tester_log_file_path: testerLogFilePath,
    stdout: stdout.join(""),
    stderr: stderr.join(""),
    error: null
  };
}

async function runMt5TerminalScheduled(profile, args, timeoutMs, context = {}) {
  const dataPath = profile.data_path || dirname(profile.terminal_path);
  const terminalLogFilePath = todayTerminalLogPath(dataPath);
  const testerLogFilePath = todayTesterLogPath(dataPath);
  const initialLogSize = existsSync(terminalLogFilePath) ? statSync(terminalLogFilePath).size : 0;
  const initialTesterLogSize = existsSync(testerLogFilePath) ? statSync(testerLogFilePath).size : 0;
  const taskName = `TiroMT5_${safeId(profile.id || "profile")}_${Date.now()}`;
  const runAsUser = profile.run_as_user || process.env.MT5_INTERACTIVE_RUN_AS || "Administrator";
  const interactiveSession = await ensureWindowsInteractiveSession(runAsUser, context);
  if (!interactiveSession.ok) {
    return {
      status: 1,
      signal: null,
      timed_out: false,
      killed_reason: "interactive_session_unavailable",
      fatal_log_match: null,
      terminal_log_file_path: terminalLogFilePath,
      tester_log_file_path: testerLogFilePath,
      stdout: interactiveSession.stdout || "",
      stderr: interactiveSession.error || "No active interactive Windows session is available.",
      error: new Error(interactiveSession.error || "No active interactive Windows session is available.")
    };
  }
  const commandLine = [quoteWindowsCommandArg(profile.terminal_path), ...args.map(formatScheduledMt5Arg)].join(" ");
  const expectedIniPath = scheduledMt5IniPath(args);
  context.logStep?.("mt5.scheduled_task.create", {
    task_name: taskName,
    terminal_profile_id: profile.id || null,
    run_as_user: runAsUser
  });
  const createResult = spawnSync(
    "schtasks.exe",
    ["/Create", "/TN", taskName, "/SC", "ONCE", "/ST", windowsTaskTime(), "/TR", commandLine, "/RU", runAsUser, "/IT", "/F"],
    { encoding: "utf8" }
  );
  if (createResult.status !== 0) {
    context.logStep?.("mt5.scheduled_task.create_failed", {
      task_name: taskName,
      exit_status: createResult.status,
      stderr: sanitizeLogText(createResult.stderr || createResult.error?.message || "")
    });
    return {
      status: createResult.status,
      signal: null,
      timed_out: false,
      killed_reason: "scheduled_task_create_failed",
      fatal_log_match: null,
      terminal_log_file_path: terminalLogFilePath,
      tester_log_file_path: testerLogFilePath,
      stdout: createResult.stdout || "",
      stderr: createResult.stderr || "",
      error: createResult.error || new Error(createResult.stderr || "Failed to create scheduled MT5 task")
    };
  }

  const runResult = spawnSync("schtasks.exe", ["/Run", "/TN", taskName], { encoding: "utf8" });
  const stdout = [createResult.stdout || "", runResult.stdout || ""];
  const stderr = [createResult.stderr || "", runResult.stderr || ""];
  if (runResult.status !== 0) {
    context.logStep?.("mt5.scheduled_task.run_failed", {
      task_name: taskName,
      exit_status: runResult.status,
      stderr: sanitizeLogText(runResult.stderr || runResult.error?.message || "")
    });
    cleanupScheduledTask(taskName);
    return {
      status: runResult.status,
      signal: null,
      timed_out: false,
      killed_reason: "scheduled_task_run_failed",
      fatal_log_match: null,
      terminal_log_file_path: terminalLogFilePath,
      tester_log_file_path: testerLogFilePath,
      stdout: stdout.join(""),
      stderr: stderr.join(""),
      error: runResult.error || new Error(runResult.stderr || "Failed to run scheduled MT5 task")
    };
  }
  context.logStep?.("mt5.scheduled_task.started", {
    task_name: taskName
  });

  const startedAt = Date.now();
  let status = null;
  let timedOut = false;
  let killedReason = null;
  let fatalLogMatch = null;
  let taskStatus = null;
  let launchObserved = false;
  let lastProgressAt = 0;
  const launchStartTimeoutMs = Math.max(5000, Number(process.env.MT5_SCHEDULED_START_TIMEOUT_SECONDS || 45) * 1000);
  const stallTimeoutMs = Math.max(30000, Number(process.env.MT5_SCHEDULED_STALL_TIMEOUT_SECONDS || 60) * 1000);
  let lastTerminalLogSize = initialLogSize;
  let lastTesterLogSize = initialTesterLogSize;
  let lastLogActivityAt = Date.now();
  let missingProcessConfirmations = 0;
  let testerCompletionObservedAt = 0;
  const expectedMt5ReportPath = expectedIniPath ? readMt5ReportPathFromIni(expectedIniPath, profile) : null;
  const completionReportSettleMs = Math.max(
    5000,
    Math.min(60000, Number(process.env.MT5_SCHEDULED_REPORT_SETTLE_SECONDS || 15) * 1000)
  );
  const configuredMissingProcessConfirmations = Number(process.env.MT5_SCHEDULED_MISSING_PROCESS_CONFIRMATIONS || 3);
  const requiredMissingProcessConfirmations = Number.isFinite(configuredMissingProcessConfirmations)
    ? Math.max(2, Math.floor(configuredMissingProcessConfirmations))
    : 3;
  while (status === null) {
    if (Date.now() - lastProgressAt >= 15000) {
      lastProgressAt = Date.now();
      context.progress?.("mt5.scheduled_task_running", {
        task_name: taskName,
        task_status: taskStatus?.status || null,
        elapsed_seconds: Math.round((Date.now() - startedAt) / 1000),
        timeout_seconds: Math.round(timeoutMs / 1000)
      });
    }
    if (Date.now() - startedAt > timeoutMs) {
      timedOut = true;
      killedReason = "timeout";
      spawnSync("schtasks.exe", ["/End", "/TN", taskName], { encoding: "utf8" });
      terminateMt5ProfileProcesses(profile);
      break;
    }

    const runLogState = readScheduledMt5RunLogState(terminalLogFilePath, initialLogSize, expectedIniPath);
    launchObserved ||= runLogState.launch_observed;
    const terminalLogSize = fileSizeOrZero(terminalLogFilePath);
    const testerLogSize = fileSizeOrZero(testerLogFilePath);
    if (terminalLogSize > lastTerminalLogSize || testerLogSize > lastTesterLogSize) {
      lastLogActivityAt = Date.now();
      lastTerminalLogSize = terminalLogSize;
      lastTesterLogSize = testerLogSize;
    }
    if (launchObserved) {
      fatalLogMatch =
        readFatalMt5LogMatch(terminalLogFilePath, initialLogSize) ||
        readFatalMt5LogMatch(testerLogFilePath, initialTesterLogSize);
      if (fatalLogMatch) {
        killedReason = "fatal_log_match";
        spawnSync("schtasks.exe", ["/End", "/TN", taskName], { encoding: "utf8" });
        terminateMt5ProfileProcesses(profile);
        break;
      }
      if (!testerCompletionObservedAt && readScheduledMt5TesterCompletionState(testerLogFilePath, initialTesterLogSize).completion_observed) {
        testerCompletionObservedAt = Date.now();
        context.logStep?.("mt5.scheduled_task.tester_completed", {
          task_name: taskName,
          report_settle_seconds: Math.round(completionReportSettleMs / 1000)
        });
      }
      if (testerCompletionObservedAt && Date.now() - testerCompletionObservedAt >= completionReportSettleMs) {
        const completedReportPath = expectedMt5ReportPath
          ? firstExistingMt5ReportPath(expectedMt5ReportPath, startedAt - 1000)
          : null;
        if (completedReportPath) {
          status = 0;
          spawnSync("schtasks.exe", ["/End", "/TN", taskName], { encoding: "utf8" });
          terminateMt5ProfileProcesses(profile);
          context.logStep?.("mt5.scheduled_task.report_complete", {
            task_name: taskName,
            report_path: completedReportPath,
            lingering_terminal_stopped: true
          });
          break;
        }
      }
    }
    if (runLogState.exit_status !== null) {
      status = runLogState.exit_status;
      break;
    }
    if (launchObserved && Date.now() - lastLogActivityAt > stallTimeoutMs) {
      const processProbe = mt5ProfileProcessProbe(profile);
      if (!processProbe.ok) {
        missingProcessConfirmations = 0;
        lastLogActivityAt = Date.now();
        context.logStep?.("mt5.scheduled_task.process_probe_failed", {
          task_name: taskName,
          no_log_activity_seconds: Math.round(stallTimeoutMs / 1000),
          reason: processProbe.reason || "process_query_failed"
        });
        continue;
      }
      if (processProbe.ids.length) {
        missingProcessConfirmations = 0;
        lastLogActivityAt = Date.now();
        context.logStep?.("mt5.scheduled_task.silent_terminal_active", {
          task_name: taskName,
          active_pids: processProbe.ids,
          no_log_activity_seconds: Math.round(stallTimeoutMs / 1000)
        });
        continue;
      }
      missingProcessConfirmations += 1;
      if (missingProcessConfirmations < requiredMissingProcessConfirmations) {
        lastLogActivityAt = Date.now();
        context.logStep?.("mt5.scheduled_task.process_absent_pending", {
          task_name: taskName,
          confirmation: missingProcessConfirmations,
          required_confirmations: requiredMissingProcessConfirmations
        });
        continue;
      }
      killedReason = "scheduled_task_stalled";
      status = 1;
      spawnSync("schtasks.exe", ["/End", "/TN", taskName], { encoding: "utf8" });
      terminateMt5ProfileProcesses(profile);
      break;
    }

    taskStatus = queryScheduledTask(taskName);
    if (!launchObserved && Date.now() - startedAt > launchStartTimeoutMs) {
      killedReason = "scheduled_task_start_timeout";
      status = 1;
      spawnSync("schtasks.exe", ["/End", "/TN", taskName], { encoding: "utf8" });
      terminateMt5ProfileProcesses(profile);
      break;
    }
    if (taskStatus?.last_result && taskStatus.status && !/running/i.test(taskStatus.status) && Date.now() - startedAt > 2000) {
      const numericResult = Number(taskStatus.last_result);
      if (Number.isFinite(numericResult) && numericResult !== 267009 && (launchObserved || numericResult !== 0)) {
        status = numericResult;
        break;
      }
    }

    await sleep(1000);
  }

  cleanupScheduledTask(taskName);
  context.logStep?.("mt5.scheduled_task.finished", {
    task_name: taskName,
    exit_status: status,
    timed_out: timedOut,
    killed_reason: killedReason || null,
    task_status: taskStatus?.status || null,
    task_last_result: taskStatus?.last_result || null,
    launch_observed: launchObserved
  });
  if (!fatalLogMatch) {
    fatalLogMatch =
      readFatalMt5LogMatch(terminalLogFilePath, initialLogSize) ||
      readFatalMt5LogMatch(testerLogFilePath, initialTesterLogSize);
  }

  return {
    status,
    signal: null,
    timed_out: timedOut,
    killed_reason: killedReason,
    fatal_log_match: fatalLogMatch,
    terminal_log_file_path: terminalLogFilePath,
    tester_log_file_path: testerLogFilePath,
    stdout: stdout.join(""),
    stderr: stderr.join(""),
    error: null,
    scheduled_task_name: taskName,
    scheduled_task_status: taskStatus,
    launch_observed: launchObserved
  };
}

function terminateMt5ProfileProcesses(profile) {
  const ids = mt5ProfileProcessIds(profile);
  if (!ids.length) return [];
  const escapedIds = ids.join(",");
  const script = [
    `$ids = @(${escapedIds})`,
    "$ids | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }",
    "$ids -join ','"
  ].join("; ");
  const result = spawnSync("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", script], {
    encoding: "utf8",
    windowsHide: true,
    timeout: 15000
  });
  if (result.status !== 0 || !String(result.stdout || "").trim()) return [];
  return String(result.stdout)
    .trim()
    .split(",")
    .map((value) => Number(value.trim()))
    .filter((value) => Number.isInteger(value) && value > 0);
}

function mt5ProfileProcessIds(profile) {
  return mt5ProfileProcessProbe(profile).ids;
}

function mt5ProfileProcessProbe(profile) {
  const terminalPath = profile?.terminal_path ? resolve(profile.terminal_path) : null;
  if (!terminalPath) return { ok: false, ids: [], reason: "terminal_path_missing" };

  const escapedPath = terminalPath.replaceAll("'", "''");
  const script = [
    `$target = '${escapedPath}'`,
    "$profileDirectory = [IO.Path]::GetDirectoryName($target)",
    "$processes = Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and ([string]::Equals($_.ExecutablePath, $target, [StringComparison]::OrdinalIgnoreCase) -or ($_.Name -match '^(terminal64|metatester64|metaeditor64)\\.exe$' -and [string]::Equals([IO.Path]::GetDirectoryName($_.ExecutablePath), $profileDirectory, [StringComparison]::OrdinalIgnoreCase))) }",
    "$ids = @($processes | ForEach-Object { $_.ProcessId })",
    "$ids -join ','"
  ].join("; ");
  const result = spawnSync("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", script], {
    encoding: "utf8",
    windowsHide: true,
    timeout: 15000
  });
  if (result.status !== 0) {
    return {
      ok: false,
      ids: [],
      reason: result.error?.code === "ETIMEDOUT" ? "process_query_timeout" : "process_query_failed"
    };
  }
  const output = String(result.stdout || "").trim();
  if (!output) return { ok: true, ids: [], reason: null };
  return {
    ok: true,
    ids: output
      .split(",")
      .map((value) => Number(value.trim()))
      .filter((value) => Number.isInteger(value) && value > 0),
    reason: null
  };
}

function scheduledMt5IniPath(args) {
  const configArg = args.find((value) => /^\/config:/i.test(String(value)));
  if (!configArg) return null;
  return String(configArg).replace(/^\/config:/i, "").replace(/^"|"$/g, "");
}

function readScheduledMt5RunLogState(logPath, offset, expectedIniPath) {
  if (!logPath || !expectedIniPath || !existsSync(logPath)) {
    return { launch_observed: false, exit_status: null };
  }

  const text = decodeMt5LogBuffer(readLogTailBuffer(logPath, { offset, maxBytes: 4 * 1024 * 1024 }));
  const normalizedText = text.toLowerCase().replaceAll("\\", "/");
  const normalizedIniPath = String(expectedIniPath).toLowerCase().replaceAll("\\", "/");
  const launchIndex = normalizedText.indexOf(normalizedIniPath);
  if (launchIndex < 0) return { launch_observed: false, exit_status: null };

  const launchedText = text.slice(launchIndex + expectedIniPath.length);
  const matches = [...launchedText.matchAll(/(?:exit with code|shutdown with)\s+(-?\d+)/gi)];
  return {
    launch_observed: true,
    exit_status: matches.length ? Number(matches[matches.length - 1][1]) : null
  };
}

function readScheduledMt5TesterCompletionState(logPath, offset) {
  if (!logPath || !existsSync(logPath)) return { completion_observed: false };
  const text = decodeMt5LogBuffer(readLogTailBuffer(logPath, { offset, maxBytes: 4 * 1024 * 1024 }));
  return {
    completion_observed: /automatical testing finished/i.test(text)
  };
}

function fileSizeOrZero(path) {
  try {
    return path && existsSync(path) ? statSync(path).size : 0;
  } catch {
    return 0;
  }
}

function windowsTaskTime() {
  const date = new Date(Date.now() + 60000);
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

async function ensureWindowsInteractiveSession(runAsUser, context = {}) {
  if (process.platform !== "win32") return { ok: true, state: "not_windows" };
  const query = () => spawnSync("quser.exe", [runAsUser], { encoding: "utf8" });
  let result = query();
  let session = parseQuserSession(result.stdout, runAsUser);
  if (!session) {
    return {
      ok: false,
      error: `No Windows logon session found for ${runAsUser}.`,
      stdout: result.stdout || ""
    };
  }
  if (/^active$/i.test(session.state)) return { ok: true, ...session };
  if (!/^disc$/i.test(session.state)) {
    return { ok: false, error: `Windows session ${session.id} for ${runAsUser} is ${session.state}.` };
  }

  context.logStep?.("mt5.interactive_session.reconnect", {
    run_as_user: runAsUser,
    session_id: session.id,
    previous_state: session.state
  });
  const reconnect = spawnSync("tscon.exe", [String(session.id), "/dest:console"], { encoding: "utf8" });
  if (reconnect.status !== 0) {
    return {
      ok: false,
      error: reconnect.stderr || reconnect.stdout || `tscon failed with status ${reconnect.status}.`
    };
  }
  await sleep(1000);
  result = query();
  session = parseQuserSession(result.stdout, runAsUser);
  if (!session || !/^active$/i.test(session.state)) {
    return { ok: false, error: `Windows session for ${runAsUser} did not become active after tscon.` };
  }
  context.logStep?.("mt5.interactive_session.ready", {
    run_as_user: runAsUser,
    session_id: session.id,
    state: session.state,
    session_name: session.session_name || null
  });
  return { ok: true, ...session, reconnected: true };
}

function parseQuserSession(output, runAsUser) {
  const expected = String(runAsUser || "").trim().toLowerCase();
  for (const rawLine of String(output || "").split(/\r?\n/).slice(1)) {
    const tokens = rawLine.replace(/^\s*>\s*/, "").trim().split(/\s+/).filter(Boolean);
    if (!tokens.length || tokens[0].toLowerCase() !== expected) continue;
    const stateIndex = tokens.findIndex((token, index) => index > 0 && /^(active|disc)$/i.test(token));
    if (stateIndex < 2 || !/^\d+$/.test(tokens[stateIndex - 1])) continue;
    return {
      username: tokens[0],
      session_name: stateIndex > 2 ? tokens.slice(1, stateIndex - 1).join(" ") : "",
      id: Number(tokens[stateIndex - 1]),
      state: tokens[stateIndex]
    };
  }
  return null;
}

function quoteWindowsCommandArg(value) {
  return `"${String(value).replace(/"/g, '\\"')}"`;
}

function formatScheduledMt5Arg(value) {
  const text = String(value);
  const configMatch = text.match(/^\/config:(.+)$/i);
  if (configMatch) return `/config:${quoteWindowsCommandArg(configMatch[1])}`;
  return /\s/.test(text) ? quoteWindowsCommandArg(text) : text;
}

function queryScheduledTask(taskName) {
  const result = spawnSync("schtasks.exe", ["/Query", "/TN", taskName, "/V", "/FO", "LIST"], { encoding: "utf8" });
  if (result.status !== 0) return null;
  const fields = {};
  for (const line of result.stdout.split(/\r?\n/)) {
    const index = line.indexOf(":");
    if (index < 0) continue;
    fields[line.slice(0, index).trim().toLowerCase().replace(/\s+/g, "_")] = line.slice(index + 1).trim();
  }
  return {
    status: fields.status || null,
    last_result: fields.last_result || null,
    last_run_time: fields.last_run_time || null
  };
}

function cleanupScheduledTask(taskName) {
  spawnSync("schtasks.exe", ["/Delete", "/TN", taskName, "/F"], { encoding: "utf8" });
}

function todayTerminalLogPath(dataPath) {
  const now = new Date();
  const yyyy = String(now.getFullYear());
  const mm = String(now.getMonth() + 1).padStart(2, "0");
  const dd = String(now.getDate()).padStart(2, "0");
  return join(dataPath, "logs", `${yyyy}${mm}${dd}.log`);
}

function todayTesterLogPath(dataPath) {
  const now = new Date();
  const yyyy = String(now.getFullYear());
  const mm = String(now.getMonth() + 1).padStart(2, "0");
  const dd = String(now.getDate()).padStart(2, "0");
  return join(dataPath, "Tester", "logs", `${yyyy}${mm}${dd}.log`);
}

function readRecentMt5LogLines(logPath, limit = 30) {
  if (!logPath || !existsSync(logPath)) return [];
  const text = decodeMt5LogBuffer(readLogTailBuffer(logPath, { maxBytes: 1024 * 1024 }));
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .slice(-limit);
}

function readFatalMt5LogMatch(logPath, offset) {
  if (!existsSync(logPath)) return null;
  const buffer = readLogTailBuffer(logPath, { offset, maxBytes: 2 * 1024 * 1024 });
  const text = decodeMt5LogBuffer(buffer);
  const fatalPatterns = [
    /tester not started because the account is not specified/i,
    /Experts\\.+\.ex5 not found/i,
    /program file .+\.ex5 read error/i,
    /loading of .+ failed/i,
    /expert file .+ open error/i,
    /authorization failed/i,
    /invalid account/i,
    /no connection/i,
    /crashlog generated/i,
    /MemoryException/i,
    /preliminary downloading of .+ history canceled/i,
    /history synchronization interrupted/i,
    /no history data/i
  ];
  const pattern = fatalPatterns.find((item) => item.test(text));
  if (!pattern) return null;
  const line = text
    .split(/\r?\n/)
    .find((item) => pattern.test(item));
  return line || String(pattern);
}

function prepareMt5AutomatedChartProfile(profile, context = {}) {
  const dataPath = profile.data_path || dirname(profile.terminal_path);
  const chartsRoot = join(dataPath, "MQL5", "Profiles", "Charts");
  const defaultProfile = join(chartsRoot, "Default");
  if (!existsSync(defaultProfile)) return { changed: false, chart_count: 0 };
  let chartCount = 0;
  try {
    chartCount = readdirSync(defaultProfile, { withFileTypes: true }).filter((entry) => entry.isFile() && /\.chr$/i.test(entry.name)).length;
  } catch {
    return { changed: false, chart_count: 0 };
  }
  const maxCharts = Math.max(0, Number(process.env.MT5_AUTOMATED_MAX_DEFAULT_CHARTS ?? 10));
  if (chartCount <= maxCharts) return { changed: false, chart_count: chartCount };

  const backupProfile = join(chartsRoot, "Default.tiro-backup");
  if (!existsSync(backupProfile)) renameSync(defaultProfile, backupProfile);
  else rmSync(defaultProfile, { recursive: true, force: true });
  mkdirSync(defaultProfile, { recursive: true });
  context.logStep?.("mt5.chart_profile.compacted", {
    terminal_profile_id: profile.id || null,
    chart_count_before: chartCount,
    max_chart_count: maxCharts,
    backup_created: existsSync(backupProfile)
  });
  return { changed: true, chart_count: chartCount, backup_path: backupProfile };
}

function readLogTailBuffer(logPath, { offset = 0, maxBytes = 1024 * 1024 } = {}) {
  const size = statSync(logPath).size;
  if (size <= 0) return Buffer.alloc(0);
  let start = Math.max(0, Number(offset || 0), size - maxBytes);
  if (start % 2 === 1) start -= 1;
  const length = Math.max(0, size - start);
  if (length === 0) return Buffer.alloc(0);
  const fd = openSync(logPath, "r");
  try {
    const buffer = Buffer.allocUnsafe(Math.min(length, maxBytes + 2));
    const bytesRead = readSync(fd, buffer, 0, buffer.length, start);
    return buffer.subarray(0, bytesRead);
  } finally {
    closeSync(fd);
  }
}

function decodeMt5LogBuffer(buffer, offset = 0) {
  const startsUtf16Le = buffer[0] === 0xff && buffer[1] === 0xfe;
  const sample = buffer.subarray(0, Math.min(buffer.length, 200));
  const zeroByteCount = sample.filter((byte) => byte === 0).length;
  const encoding = startsUtf16Le || zeroByteCount > sample.length / 4 ? "utf16le" : "utf8";
  const safeOffset = encoding === "utf16le" && offset % 2 === 1 ? offset - 1 : offset;
  return buffer.subarray(Math.max(0, safeOffset)).toString(encoding);
}

const metricAliases = {
  initial_deposit: [/initial\s+deposit/i, /^deposit$/i],
  generated_bars: [/^bars$/i],
  generated_ticks: [/^ticks$/i],
  history_quality_percent: [/history\s+quality/i],
  total_net_profit: [/total\s+net\s+profit/i, /^net\s+profit$/i],
  gross_profit: [/gross\s+profit/i],
  gross_loss: [/gross\s+loss/i],
  profit_factor: [/profit\s+factor/i],
  expected_payoff: [/expected\s+payoff/i],
  total_trades: [/total\s+trades/i],
  deal_count: [/total\s+deals/i],
  short_trades: [/short\s+trades/i],
  long_trades: [/long\s+trades/i],
  profit_trades: [/profit\s+trades/i, /winning\s+trades/i],
  loss_trades: [/loss\s+trades/i, /losing\s+trades/i],
  balance_drawdown_absolute: [/balance\s+drawdown\s+absolute/i],
  balance_drawdown_maximal: [/balance\s+drawdown\s+maximal/i],
  balance_drawdown_relative: [/balance\s+drawdown\s+relative/i],
  equity_drawdown_absolute: [/equity\s+drawdown\s+absolute/i],
  equity_drawdown_maximal: [/equity\s+drawdown\s+maximal/i],
  equity_drawdown_relative: [/equity\s+drawdown\s+relative/i]
};

function withBacktestTestStandard(metrics, { version = "", expectedInitialDeposit = null } = {}) {
  const source = metrics && typeof metrics === "object" ? metrics : {};
  const reportedDeposit = Number(source.initial_deposit);
  const requestedDeposit = Number(expectedInitialDeposit);
  const initialDeposit = Number.isFinite(reportedDeposit) && reportedDeposit > 0
    ? reportedDeposit
    : Number.isFinite(requestedDeposit) && requestedDeposit > 0
      ? requestedDeposit
      : null;
  const resolvedVersion = String(version || source.test_standard_version || "").trim()
    || (initialDeposit === 10000 ? "10k_v1" : "");
  return {
    ...source,
    ...(initialDeposit !== null ? { initial_deposit: initialDeposit, test_standard_initial_deposit: initialDeposit } : {}),
    ...(resolvedVersion ? { test_standard_version: resolvedVersion } : {})
  };
}

function backtestTestStandard(metrics) {
  const source = metrics && typeof metrics === "object" ? metrics : {};
  const initialDeposit = Number(source.test_standard_initial_deposit ?? source.initial_deposit);
  return {
    version: String(source.test_standard_version || "").trim() || null,
    initial_deposit: Number.isFinite(initialDeposit) && initialDeposit > 0 ? initialDeposit : null
  };
}

registerTool(
  "report.backfill_parsed_evidence",
  {
    strategy_id: z.string().min(1),
    variant_id: z.string().min(1),
    condition_id:z.string().optional(),
    required_to_date: z.string().optional(),
    max_age_days: z.number().int().min(0).max(365).default(35),
    required_initial_deposit: z.number().positive().optional(),
    test_standard_version: z.string().min(1).optional()
  },
  async ({ strategy_id, variant_id, condition_id, required_to_date, max_age_days, required_initial_deposit, test_standard_version }, context = {}) => {
    context.progress?.("report.find_parsed_evidence", { strategy_id, variant_id });
    const result = await withDb(async (client) => {
      const selectedCondition = condition_id ? await resolveResultCondition(client,{strategy_id,variant_id,condition_id,required:true}) : null;
      const runs = await client.query(
        `
          SELECT DISTINCT r.run_id, r.run_type, latest_metric.window_label,
            r.from_date::text AS from_date, r.to_date::text AS to_date,
            r.completed_at, r.created_at,
            CASE
              WHEN r.run_type = 'final_reoptimization' OR lower(COALESCE(latest_metric.window_label, '')) LIKE '%final_reoptimization%' THEN 50
              WHEN r.run_type = 'weekly_refresh' OR lower(COALESCE(latest_metric.window_label, '')) IN ('portfolio_full', 'full_window', 'full', '2020-now', '2020_to_now') THEN 45
              WHEN r.run_type = 'forward_test' OR lower(COALESCE(latest_metric.window_label, '')) LIKE '%forward%' THEN 20
              WHEN r.run_type = 'optimization' OR lower(COALESCE(latest_metric.window_label, '')) LIKE '%optimization%' THEN 10
              WHEN r.run_type = 'broad_characterization' OR lower(COALESCE(latest_metric.window_label, '')) ~ '(broad|scout)' THEN 5
              ELSE 0
            END AS source_evidence_rank,
            (r.to_date - r.from_date) AS source_window_days
          FROM run r
          JOIN artifact a ON a.run_id = r.run_id
          LEFT JOIN LATERAL (
            SELECT ms.window_label
            FROM metric_snapshot ms
            WHERE ms.run_id = r.run_id
            ORDER BY ms.created_at DESC
            LIMIT 1
          ) latest_metric ON true
          WHERE r.strategy_id = $1
            AND r.variant_id = $2
            AND r.status = 'completed'
            AND ($3::text IS NULL OR (r.symbol=$4 AND r.timeframe=$5 AND r.manifest_json->>'source_sha256'=$6))
            AND a.kind = 'parsed_mt5_report'
            AND a.uri LIKE 'cos://%'
          ORDER BY source_evidence_rank DESC, source_window_days DESC NULLS LAST, r.completed_at DESC NULLS LAST, r.created_at DESC
          LIMIT 25
        `,
        [strategy_id,variant_id,condition_id || null,selectedCondition?.asset || null,selectedCondition?.timeframe || null,selectedCondition?.final_mq5_sha256 || null]
      );
      const requiredDate = normalizePgDate(required_to_date || todayPgDate());

      for (const run of runs.rows) {
        const evidenceToDate = normalizePgDate(run.to_date);
        const ageDays = wholeDaysBetween(evidenceToDate, requiredDate);
        if (ageDays > max_age_days) continue;

        const artifacts = await client.query(
          `
            SELECT uri
            FROM artifact
            WHERE run_id = $1
              AND strategy_id = $2
              AND variant_id = $3
              AND kind = 'parsed_mt5_report'
              AND uri LIKE 'cos://%'
            ORDER BY created_at DESC
          `,
          [run.run_id, strategy_id, variant_id]
        );
        const uris = parsedEvidenceUris(artifacts.rows.map((row) => row.uri));
        if (!uris.metrics || !uris.trades || !uris.equity_curve) continue;

        let metrics;
        let trades;
        let equityCurve;
        try {
          [metrics, trades, equityCurve] = await Promise.all([
            downloadJsonFromCosUri(uris.metrics),
            downloadJsonFromCosUri(uris.trades),
            downloadJsonFromCosUri(uris.equity_curve)
          ]);
        } catch (error) {
          context.logStep?.("report.parsed_evidence_unreadable", {
            run_id: run.run_id,
            message: error instanceof Error ? error.message : String(error)
          });
          continue;
        }
        const evidenceDeposit = Number(metrics?.test_standard_initial_deposit ?? metrics?.initial_deposit);
        const evidenceStandardVersion = String(metrics?.test_standard_version || "").trim();
        const depositMismatch = Number.isFinite(required_initial_deposit) &&
          (!Number.isFinite(evidenceDeposit) || Math.abs(evidenceDeposit - required_initial_deposit) > 0.01);
        const versionMismatch = Boolean(test_standard_version) && evidenceStandardVersion !== test_standard_version;
        if (depositMismatch || versionMismatch) {
          context.logStep?.("report.parsed_evidence_standard_mismatch", {
            run_id: run.run_id,
            required_initial_deposit,
            evidence_initial_deposit: Number.isFinite(evidenceDeposit) ? evidenceDeposit : null,
            required_test_standard_version: test_standard_version || null,
            evidence_test_standard_version: evidenceStandardVersion || null
          });
          continue;
        }
        metrics = withBacktestTestStandard(metrics, {
          version: test_standard_version,
          expectedInitialDeposit: required_initial_deposit
        });
        const parsed = { metrics, trades, equity_curve: equityCurve };
        const diagnostics = usableBacktestEvidenceDiagnostics(parsed);
        if (!diagnostics.ok) {
          context.logStep?.("report.parsed_evidence_unusable", { run_id: run.run_id, diagnostics });
          continue;
        }

        context.progress?.("report.backfill_database", { run_id: run.run_id, strategy_id, variant_id });
        const monthlyReturnSeries = await dbUpsertMonthlyReturnSeriesAndCorrelations(client, {
          strategy_id,
          variant_id,
          run_id: run.run_id,
          run_type: run.run_type,
          window_label: run.window_label,
          from_date: normalizePgDate(run.from_date),
          to_date: evidenceToDate,
          equity_curve: equityCurve
        });
        const weeklyMetricSnapshot = await dbWriteWeeklyMetricSnapshotFromParsedReport(client, {
          strategy_id,
          variant_id,
          run_id: run.run_id,
          from_date: normalizePgDate(run.from_date),
          to_date: evidenceToDate,
          metrics,
          trades
        });
        return {
          backfilled: true,
          source_run_id: run.run_id,
          source_to_date: evidenceToDate,
          age_days: ageDays,
          artifact_uris: uris,
          trade_count: trades.length,
          equity_point_count: equityCurve.length,
          monthly_return_series: monthlyReturnSeries,
          weekly_metric_snapshot: weeklyMetricSnapshot
        };
      }

      return {
        backfilled: false,
        reason: runs.rows.length ? "no_complete_fresh_same_standard_parsed_evidence" : "no_parsed_evidence",
        required_to_date: requiredDate,
        max_age_days,
        required_initial_deposit: required_initial_deposit || null,
        test_standard_version: test_standard_version || null
      };
    });
    return ok(result);
  }
);

function parsedEvidenceUris(uris) {
  const result = { metrics: null, trades: null, equity_curve: null };
  for (const uri of uris) {
    const path = String(uri || "").toLowerCase();
    if (path.endsWith("/metrics.json") && !result.metrics) result.metrics = uri;
    if (path.endsWith("/trades.json") && !result.trades) result.trades = uri;
    if (path.endsWith("/equity_curve.json") && !result.equity_curve) result.equity_curve = uri;
  }
  return result;
}

async function downloadJsonFromCosUri(uri) {
  const text = await downloadTextFromCosUri(uri);
  return JSON.parse(text);
}

function wholeDaysBetween(fromDate, toDate) {
  const from = Date.parse(`${normalizePgDate(fromDate)}T00:00:00Z`);
  const to = Date.parse(`${normalizePgDate(toDate)}T00:00:00Z`);
  if (!Number.isFinite(from) || !Number.isFinite(to)) return Number.POSITIVE_INFINITY;
  return Math.max(0, Math.floor((to - from) / 86400000));
}

registerTool(
  "report.parse_backtest_xml",
  {
    report_path: z.string().min(1),
    run_id: z.string().optional(),
    strategy_id: z.string().optional(),
    variant_id: z.string().optional(),
    condition_id:z.string().optional(),
    source_sha256:z.string().optional(),
    symbol: z.string().optional(),
    timeframe: z.string().optional(),
    from_date: z.string().optional(),
    to_date: z.string().optional(),
    model: z.string().default("ohlc"),
    run_type: z.enum(["broad_characterization", "optimization", "forward_test", "final_reoptimization", "weekly_refresh", "manual_fixture"]).default("manual_fixture"),
    window_label: z.string().default("full"),
    expected_initial_deposit: z.number().positive().optional(),
    test_standard_version: z.string().min(1).optional(),
    require_usable_evidence: z.boolean().default(false),
    upload_to_cos: z.boolean().default(true)
  },
  async ({ report_path, run_id, strategy_id, variant_id, condition_id, source_sha256, symbol, timeframe, from_date, to_date, model, run_type, window_label, expected_initial_deposit, test_standard_version, require_usable_evidence, upload_to_cos }, context = {}) => {
    const resolvedReportPath = resolve(workspaceRoot, report_path);
    if (!existsSync(resolvedReportPath)) {
      return fail("Backtest XML report does not exist.", { report_path: resolvedReportPath });
    }

    context.progress?.("report.read_xml", { report_path: resolvedReportPath, run_id: run_id || null });
    const xml = readTextFileAuto(resolvedReportPath);
    context.progress?.("report.parse_xml", { report_path: resolvedReportPath, bytes: Buffer.byteLength(xml, "utf8") });
    const parsed = parseBacktestXml(xml);
    if (Object.keys(parsed.metrics).length === 0) {
      return fail("Backtest XML did not contain recognizable MT5 metrics.", {
        report_path: resolvedReportPath,
        discovered_pair_count: parsed.discovered_pair_count
      });
    }
    const actualInitialDeposit = Number(parsed.metrics.initial_deposit);
    if (Number.isFinite(expected_initial_deposit) &&
        (!Number.isFinite(actualInitialDeposit) || Math.abs(actualInitialDeposit - expected_initial_deposit) > 0.01)) {
      return fail("Backtest report initial deposit does not match the requested test standard.", {
        report_path: resolvedReportPath,
        failure_reason: "initial_deposit_standard_mismatch",
        expected_initial_deposit,
        actual_initial_deposit: Number.isFinite(actualInitialDeposit) ? actualInitialDeposit : null,
        test_standard_version: test_standard_version || null
      });
    }
    parsed.metrics = withBacktestTestStandard(parsed.metrics, {
      version: test_standard_version,
      expectedInitialDeposit: expected_initial_deposit
    });
    if (require_usable_evidence) {
      const usable = usableBacktestEvidenceDiagnostics(parsed);
      if (!usable.ok) {
        return fail("Backtest report is not usable portfolio evidence.", {
          report_path: resolvedReportPath,
          failure_reason: "unusable_portfolio_evidence",
          diagnostics: usable
        });
      }
    }

    const parserRunId = safeId(run_id || basename(dirname(resolvedReportPath)) || "manual_report");
    const outputDir = join(localWorkRoot, "parsed_reports", parserRunId);
    const metricsPath = join(outputDir, "metrics.json");
    const tradesPath = join(outputDir, "trades.json");
    const equityPath = join(outputDir, "equity_curve.json");
    const manifestPath = join(outputDir, "manifest.json");
    const manifest = {
      run_id: parserRunId,
      report_path: resolvedReportPath,
      report_sha256: sha256File(resolvedReportPath),
      metrics_path: metricsPath,
      trades_path: tradesPath,
      equity_curve_path: equityPath,
      metric_keys: Object.keys(parsed.metrics).sort(),
      trade_count: parsed.trades.length,
      equity_point_count: parsed.equity_curve.length,
      test_standard: backtestTestStandard(parsed.metrics),
      parsed_at: nowIso()
    };

    context.progress?.("report.write_local_artifacts", {
      run_id: parserRunId,
      trade_count: parsed.trades.length,
      equity_point_count: parsed.equity_curve.length
    });
    writeJson(metricsPath, parsed.metrics);
    writeJson(tradesPath, parsed.trades);
    writeJson(equityPath, parsed.equity_curve);
    writeJson(manifestPath, manifest);

    const artifacts = [localArtifact(metricsPath), localArtifact(tradesPath), localArtifact(equityPath), localArtifact(manifestPath)];
    const cosUploads = [];
    if (upload_to_cos) {
      context.progress?.("report.upload_artifacts", { run_id: parserRunId, artifact_count: 4 });
      for (const [path, name] of [
        [metricsPath, "metrics.json"],
        [tradesPath, "trades.json"],
        [equityPath, "equity_curve.json"],
        [manifestPath, "manifest.json"]
      ]) {
        const upload = await uploadFileToCosDedupedByArtifact(path, `mt5_reports/${parserRunId}/${name}`, "mt5_report", "parsed_mt5_report");
        cosUploads.push(upload);
        artifacts.unshift(cosArtifact(upload));
      }
    }
    context.progress?.("report.persist_database", {
      run_id: parserRunId,
      strategy_id: strategy_id || null,
      variant_id: variant_id || null
    });
    const dbResult = await withDb(async (client) => {
      const dbStrategyId = await optionalExistingStrategyId(client, strategy_id);
      const dbVariantId = await optionalExistingVariantId(client, variant_id);
      const artifactIds = [];
      for (const upload of cosUploads) {
        const artifactId = await dbWriteArtifact(client, {
          artifact_id: idFromParts("artifact", ["parsed_report", parserRunId, upload.key, upload.sha256]),
          strategy_id: dbStrategyId,
          variant_id: dbVariantId,
          run_id: parserRunId,
          kind: "parsed_mt5_report",
          uri: upload.cos_uri,
          sha256: upload.sha256,
          temporary: false
        });
        artifactIds.push(artifactId);
      }
      if (dbStrategyId && dbVariantId) {
        let monthlySeriesResult = { recorded: false, reason: "not_attempted" };
        let weeklySnapshotResult = { recorded: false, reason: "not_attempted" };
        await dbWriteRunAndMetrics(client, {
          run_id: parserRunId,
          strategy_id: dbStrategyId,
          variant_id: dbVariantId,
          run_type,
          symbol: symbol || parsed.trades[0]?.symbol || "",
          timeframe: timeframe || "",
          from_date: from_date || "2020.01.01",
          to_date: to_date || todayPgDate(),
          model,
          status: "completed",
          manifest_json: {...manifest,...(condition_id ? {condition_id,source_sha256} : {})},
          metrics: parsed.metrics,
          window_label
        });
        await dbWriteTrades(client, {
          run_id: parserRunId,
          strategy_id: dbStrategyId,
          symbol: symbol || parsed.trades[0]?.symbol || "",
          trades: parsed.trades
        });
        monthlySeriesResult = await dbUpsertMonthlyReturnSeriesAndCorrelations(client, {
          strategy_id: dbStrategyId,
          variant_id: dbVariantId,
          run_id: parserRunId,
          run_type,
          window_label,
          from_date: from_date || "2020.01.01",
          to_date: to_date || todayPgDate(),
          equity_curve: parsed.equity_curve
        });
        weeklySnapshotResult = await dbWriteWeeklyMetricSnapshotFromParsedReport(client, {
          strategy_id: dbStrategyId,
          variant_id: dbVariantId,
          run_id: parserRunId,
          from_date: from_date || "2020.01.01",
          to_date: to_date || todayPgDate(),
          metrics: parsed.metrics,
          trades: parsed.trades
        });
        return {
          artifact_ids: artifactIds,
          run_recorded: true,
          strategy_id_recorded: dbStrategyId,
          variant_id_recorded: dbVariantId,
          monthly_return_series: monthlySeriesResult,
          weekly_metric_snapshot: weeklySnapshotResult
        };
      }
      return {
        artifact_ids: artifactIds,
        run_recorded: Boolean(dbStrategyId && dbVariantId),
        strategy_id_recorded: dbStrategyId,
        variant_id_recorded: dbVariantId,
        monthly_return_series: { recorded: false, reason: "strategy_id_and_variant_id_required" },
        weekly_metric_snapshot: { recorded: false, reason: "strategy_id_and_variant_id_required" }
      };
    });

    return ok(
      {
        run_id: parserRunId,
        report_path: resolvedReportPath,
        report_sha256: manifest.report_sha256,
        metrics_path: metricsPath,
        trades_path: tradesPath,
        equity_curve_path: equityPath,
        manifest_path: manifestPath,
        metrics: parsed.metrics,
        trade_count: parsed.trades.length,
        equity_point_count: parsed.equity_curve.length,
        cos_uris: cosUploads.map((upload) => upload.cos_uri),
        db: dbResult
      },
      artifacts
    );
  }
);

function parseBacktestXml(xml) {
  if (/<html[\s>]|<!doctype\s+html/i.test(xml)) {
    return parseBacktestHtml(xml);
  }

  const parser = new XMLParser({
    ignoreAttributes: false,
    attributeNamePrefix: "@",
    textNodeName: "#text",
    trimValues: true,
    parseTagValue: false,
    parseAttributeValue: false
  });
  const document = parser.parse(xml);
  const pairs = [];
  const records = [];
  collectXmlPairs(document, pairs);
  collectXmlRecords(document, records);
  const metrics = extractMetrics(pairs);
  const trades = extractTradeRows(records);
  const equityCurve = extractEquityRows(records);
  addDerivedBacktestMetrics(metrics, trades);
  return {
    metrics,
    trades,
    equity_curve: equityCurve,
    discovered_pair_count: pairs.length
  };
}

function parseBacktestHtml(html) {
  const rows = extractHtmlTableRows(html);
  const pairs = extractHtmlMetricPairs(rows);
  const metrics = extractMetrics(pairs);
  const dealRows = extractMt5HtmlDealRows(rows);
  const trades = extractMt5ClosedTrades(dealRows);
  const equityCurve = dealRows
    .map((deal) => ({
      time: deal.time,
      balance: parseMetricNumber(deal.balance),
      equity: parseMetricNumber(deal.balance)
    }))
    .filter((point) => point.time && Number.isFinite(point.balance));

  addDerivedBacktestMetrics(metrics, trades);
  return {
    metrics,
    trades,
    equity_curve: equityCurve,
    discovered_pair_count: pairs.length,
    discovered_deal_count: dealRows.length,
    report_format: "mt5_html"
  };
}

function usableBacktestEvidenceDiagnostics(parsed) {
  const metrics = parsed?.metrics && typeof parsed.metrics === "object" ? parsed.metrics : {};
  const checks = {
    initial_deposit_positive: Number(metrics.initial_deposit || 0) > 0,
    generated_bars_positive: Number(metrics.generated_bars || 0) > 0,
    generated_ticks_positive: Number(metrics.generated_ticks || 0) > 0,
    trade_count_positive: Number(metrics.total_trades || parsed?.trades?.length || 0) > 0,
    equity_curve_present: Array.isArray(parsed?.equity_curve) && parsed.equity_curve.length > 0
  };
  return {
    ok: Object.values(checks).every(Boolean),
    checks,
    metrics: {
      initial_deposit: Number(metrics.initial_deposit || 0),
      generated_bars: Number(metrics.generated_bars || 0),
      generated_ticks: Number(metrics.generated_ticks || 0),
      total_trades: Number(metrics.total_trades || parsed?.trades?.length || 0),
      equity_point_count: Array.isArray(parsed?.equity_curve) ? parsed.equity_curve.length : 0
    }
  };
}

function addDerivedBacktestMetrics(metrics, trades) {
  if (!metrics.total_trades && trades.length) metrics.total_trades = trades.length;
  if (metrics.profit_factor !== undefined && metrics.total_trades !== undefined) {
    metrics.robust_factor = Number((Math.sqrt(Number(metrics.total_trades)) * (Number(metrics.profit_factor) - 1)).toFixed(6));
  }
  if (metrics.profit_trades !== undefined && metrics.loss_trades !== undefined) {
    const total = Number(metrics.profit_trades) + Number(metrics.loss_trades);
    if (total > 0) metrics.win_rate = Number((Number(metrics.profit_trades) / total).toFixed(6));
  } else if (trades.length) {
    const wins = trades.filter((trade) => Number(trade.profit ?? trade.pnl ?? 0) > 0).length;
    metrics.win_rate = Number((wins / trades.length).toFixed(6));
  }
}

function monthlySeriesEvidenceRank(record = {}) {
  const runType = String(record.run_type || "").toLowerCase();
  const windowLabel = String(record.window_label || "").toLowerCase();
  const monthCount = Number(record.month_count || 0);
  let rank = 0;
  if (/final_reoptimization/.test(runType) || /final_reoptimization/.test(windowLabel)) rank = 50;
  else if (/weekly_refresh|portfolio/.test(runType) || /portfolio_full|weekly|full_window|full|2020-now|2020_to_now/.test(windowLabel)) rank = 45;
  else if (/forward_test/.test(runType) || /forward/.test(windowLabel)) rank = 20;
  else if (/optimization/.test(runType) || /optimization/.test(windowLabel)) rank = 10;
  else if (/broad|scout/.test(runType) || /broad|scout/.test(windowLabel)) rank = 5;
  return {
    rank,
    run_type: runType || null,
    window_label: windowLabel || null,
    month_count: Number.isFinite(monthCount) ? monthCount : 0
  };
}

async function dbUpsertMonthlyReturnSeriesAndCorrelations(client, record) {
  const monthlyReturns = monthlyReturnsFromEquityCurve(record.equity_curve);
  if (!monthlyReturns.length) return { recorded: false, reason: "no_monthly_returns" };
  const condition = await evidenceCondition(client,record);
  const conditionId = condition?.condition_id || null;
  const seriesId = idFromParts("monthly_series", [record.strategy_id,conditionId || ""]);
  const fromDate = normalizePgDate(record.from_date || `${monthlyReturns[0].month}-01`);
  const toDate = normalizePgDate(record.to_date || monthEndDate(monthlyReturns.at(-1).month));
  const incomingEvidence = monthlySeriesEvidenceRank({
    run_type: record.run_type,
    window_label: record.window_label,
    month_count: monthlyReturns.length
  });
  const existing = await client.query(
    `
      SELECT
        series.series_id,
        series.source_run_id,
        series.from_date::text AS from_date,
        series.to_date::text AS to_date,
        series.month_count,
        source_run.run_type,
        metric.window_label
      FROM strategy_monthly_return_series series
      LEFT JOIN run source_run ON source_run.run_id = series.source_run_id
      LEFT JOIN LATERAL (
        SELECT window_label
        FROM metric_snapshot
        WHERE run_id = series.source_run_id
        ORDER BY created_at DESC
        LIMIT 1
      ) metric ON true
      WHERE series.strategy_id = $1 AND series.condition_id IS NOT DISTINCT FROM $2::text
      LIMIT 1
    `,
    [record.strategy_id,conditionId]
  );
    const existingRow = existing.rows[0] || null;
    if (existingRow) {
      const existingEvidence = monthlySeriesEvidenceRank(existingRow);
      const existingMonthCount = Number(existingRow.month_count || 0);
      const incomingCoversFullHistory = fromDate <= String(existingRow.from_date || fromDate);
      const incomingHasNewerCoverage = incomingCoversFullHistory
        && toDate > String(existingRow.to_date || toDate);
      // Month count measures months containing report points, not calendar coverage.
      // A full-window run can legitimately contain fewer active-trade months while
      // still extending the tested-through date, so only preserve a longer series
      // when the incoming run does not advance calendar coverage.
      const incomingIsShorterWithoutNewCoverage = monthlyReturns.length < existingMonthCount
        && !incomingHasNewerCoverage;
      const incomingIsWeakerWithoutNewCoverage = incomingEvidence.rank < existingEvidence.rank
        && !incomingHasNewerCoverage;
      if (incomingIsShorterWithoutNewCoverage || incomingIsWeakerWithoutNewCoverage) {
        const correlationResult = await recomputeMonthlyReturnCorrelations(client, record.strategy_id);
        return {
          recorded: false,
          preserved_existing: true,
          reason: incomingIsShorterWithoutNewCoverage ? "existing_monthly_series_has_longer_window" : "existing_monthly_series_has_stronger_evidence_stage",
        series_id: existingRow.series_id || seriesId,
        source_run_id: existingRow.source_run_id || null,
        existing_month_count: existingMonthCount,
        incoming_month_count: monthlyReturns.length,
        existing_evidence_rank: existingEvidence.rank,
        incoming_evidence_rank: incomingEvidence.rank,
        correlations_compared: correlationResult.compared,
        correlation_skipped_reason: correlationResult.reason || null
      };
    }
  }
  const seriesResult = await client.query(
    `
      INSERT INTO strategy_monthly_return_series (
        series_id, strategy_id, variant_id, source_run_id, from_date, to_date, condition_id,
        return_method, monthly_returns_json, month_count, locked_after_review_upload, updated_at
      )
      VALUES ($1, $2, $3, $4, $5::date, $6::date, $9, 'first_last_observed_balance_calendar_month_v1', $7::jsonb, $8, true, now())
      ON CONFLICT (strategy_id,(COALESCE(condition_id,'')))
      DO UPDATE SET
        variant_id = EXCLUDED.variant_id,
        source_run_id = EXCLUDED.source_run_id,
        from_date = EXCLUDED.from_date,
        to_date = EXCLUDED.to_date,
        return_method = EXCLUDED.return_method,
        monthly_returns_json = EXCLUDED.monthly_returns_json,
        month_count = EXCLUDED.month_count,
        locked_after_review_upload = EXCLUDED.locked_after_review_upload,
        updated_at = now()
      RETURNING series_id
    `,
    [
      seriesId,
      record.strategy_id,
      record.variant_id,
      record.run_id,
      fromDate,
      toDate,
      jsonb(monthlyReturns, []),
      monthlyReturns.length,
      conditionId
    ]
  );

  const correlationResult = await recomputeMonthlyReturnCorrelations(client, record.strategy_id);
  return {
    recorded: true,
    series_id: seriesResult.rows[0]?.series_id || seriesId,
    month_count: monthlyReturns.length,
    correlations_compared: correlationResult.compared,
    correlation_skipped_reason: correlationResult.reason || null
  };
}

async function dbWriteWeeklyMetricSnapshotFromParsedReport(client, record) {
  const condition = await evidenceCondition(client,record);
  const fullWindow = metricWindowFromMetrics(record.metrics, record.trades);
  const toDate = normalizePgDate(record.to_date || latestTradeDate(record.trades) || todayPgDate());
  const recent3m = metricWindowFromTrades(record.trades, toDate, 3);
  const recent6m = metricWindowFromTrades(record.trades, toDate, 6);
  const recent12m = metricWindowFromTrades(record.trades, toDate, 12);
  const statusResult = await client.query("SELECT current_status FROM strategy WHERE strategy_id = $1", [record.strategy_id]);
  const lifecycleStatus = condition?.result_status || statusResult.rows[0]?.current_status || "under_review";
  const snapshotId = idFromParts("weekly_snapshot", [record.run_id, record.strategy_id, record.variant_id, toDate]);
  await client.query(
    `
      INSERT INTO weekly_metric_snapshot (
        weekly_snapshot_id, refresh_id, strategy_id, variant_id, lifecycle_status, condition_id,
        full_window_metrics_json, full_window_profit_factor, full_window_trade_count, full_window_robust_factor,
        recent_3m_metrics_json, recent_3m_profit_factor, recent_3m_trade_count, recent_3m_robust_factor,
        recent_6m_metrics_json, recent_6m_profit_factor, recent_6m_trade_count, recent_6m_robust_factor,
        recent_12m_metrics_json, recent_12m_profit_factor, recent_12m_trade_count, recent_12m_robust_factor,
        week_over_week_delta_json, original_vs_current_delta_json
      )
      VALUES (
        $1, $2, $3, $4, $5, $22,
        $6::jsonb, $7, $8, $9,
        $10::jsonb, $11, $12, $13,
        $14::jsonb, $15, $16, $17,
        $18::jsonb, $19, $20, $21,
        '{}'::jsonb, '{}'::jsonb
      )
      ON CONFLICT (weekly_snapshot_id)
      DO UPDATE SET
        condition_id = EXCLUDED.condition_id,
        lifecycle_status = EXCLUDED.lifecycle_status,
        full_window_metrics_json = EXCLUDED.full_window_metrics_json,
        full_window_profit_factor = EXCLUDED.full_window_profit_factor,
        full_window_trade_count = EXCLUDED.full_window_trade_count,
        full_window_robust_factor = EXCLUDED.full_window_robust_factor,
        recent_3m_metrics_json = EXCLUDED.recent_3m_metrics_json,
        recent_3m_profit_factor = EXCLUDED.recent_3m_profit_factor,
        recent_3m_trade_count = EXCLUDED.recent_3m_trade_count,
        recent_3m_robust_factor = EXCLUDED.recent_3m_robust_factor,
        recent_6m_metrics_json = EXCLUDED.recent_6m_metrics_json,
        recent_6m_profit_factor = EXCLUDED.recent_6m_profit_factor,
        recent_6m_trade_count = EXCLUDED.recent_6m_trade_count,
        recent_6m_robust_factor = EXCLUDED.recent_6m_robust_factor,
        recent_12m_metrics_json = EXCLUDED.recent_12m_metrics_json,
        recent_12m_profit_factor = EXCLUDED.recent_12m_profit_factor,
        recent_12m_trade_count = EXCLUDED.recent_12m_trade_count,
        recent_12m_robust_factor = EXCLUDED.recent_12m_robust_factor
    `,
    [
      snapshotId,
      record.run_id,
      record.strategy_id,
      record.variant_id,
      lifecycleStatus,
      jsonb(fullWindow.metrics),
      fullWindow.profit_factor,
      fullWindow.trade_count,
      fullWindow.robust_factor,
      jsonb(recent3m.metrics),
      recent3m.profit_factor,
      recent3m.trade_count,
      recent3m.robust_factor,
      jsonb(recent6m.metrics),
      recent6m.profit_factor,
      recent6m.trade_count,
      recent6m.robust_factor,
      jsonb(recent12m.metrics),
      recent12m.profit_factor,
      recent12m.trade_count,
      recent12m.robust_factor,
      condition?.condition_id || null
    ]
  );
  return {
    recorded: true,
    weekly_snapshot_id: snapshotId,
    refresh_id: record.run_id,
    lifecycle_status: lifecycleStatus,
    recent_3m_profit_factor: recent3m.profit_factor,
    recent_12m_profit_factor: recent12m.profit_factor
  };
}

function metricWindowFromMetrics(metrics, trades) {
  const tradeCount = integerOrNull(metrics?.trade_count) ?? integerOrNull(metrics?.total_trades) ?? (Array.isArray(trades) ? trades.length : 0);
  const profitFactor = numericOrNull(metrics?.profit_factor);
  const robustFactor = profitFactor !== null && tradeCount > 0 ? Number((Math.sqrt(tradeCount) * (profitFactor - 1)).toFixed(6)) : numericOrNull(metrics?.robust_factor);
  return {
    profit_factor: profitFactor,
    trade_count: tradeCount,
    robust_factor: robustFactor,
    metrics: {
      ...(metrics && typeof metrics === "object" ? metrics : {}),
      profit_factor: profitFactor,
      trade_count: tradeCount,
      robust_factor: robustFactor
    }
  };
}

function metricWindowFromTrades(trades, anchorDate, months) {
  const anchor = parsePgDate(anchorDate) || new Date();
  const start = new Date(Date.UTC(anchor.getUTCFullYear(), anchor.getUTCMonth() - Number(months), anchor.getUTCDate() + 1));
  const selected = (Array.isArray(trades) ? trades : []).filter((trade) => {
    const date = tradeCloseDate(trade);
    return date && date >= start && date <= anchor;
  });
  const profits = selected.map((trade) => numericOrNull(trade.profit ?? trade.pnl)).filter((value) => value !== null);
  const grossProfit = profits.filter((value) => value > 0).reduce((sum, value) => sum + value, 0);
  const grossLossAbs = Math.abs(profits.filter((value) => value < 0).reduce((sum, value) => sum + value, 0));
  const netProfit = profits.reduce((sum, value) => sum + value, 0);
  const profitFactor = grossLossAbs > 0 ? Number((grossProfit / grossLossAbs).toFixed(6)) : null;
  const tradeCount = profits.length;
  const robustFactor = profitFactor !== null && tradeCount > 0 ? Number((Math.sqrt(tradeCount) * (profitFactor - 1)).toFixed(6)) : null;
  const winCount = profits.filter((value) => value > 0).length;
  const metrics = {
    window_months: Number(months),
    profit_factor: profitFactor,
    trade_count: tradeCount,
    robust_factor: robustFactor,
    gross_profit: Number(grossProfit.toFixed(2)),
    gross_loss: Number((-grossLossAbs).toFixed(2)),
    net_profit: Number(netProfit.toFixed(2)),
    win_rate: tradeCount > 0 ? Number((winCount / tradeCount).toFixed(6)) : null
  };
  return { profit_factor: profitFactor, trade_count: tradeCount, robust_factor: robustFactor, metrics };
}

function latestTradeDate(trades) {
  const dates = (Array.isArray(trades) ? trades : [])
    .map((trade) => tradeCloseDate(trade))
    .filter(Boolean)
    .sort((a, b) => a - b);
  return dates.length ? dates.at(-1).toISOString().slice(0, 10) : null;
}

function tradeCloseDate(trade) {
  return parsePgDateTime(trade?.close_time || trade?.time || trade?.close || trade?.date || null);
}

function parsePgDate(value) {
  const text = String(value || "").slice(0, 10).replaceAll(".", "-");
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return null;
  const date = new Date(`${text}T00:00:00.000Z`);
  return Number.isFinite(date.getTime()) ? date : null;
}

function parsePgDateTime(value) {
  if (!value) return null;
  const text = String(value).replace(/^(\d{4})\.(\d{2})\.(\d{2})/, "$1-$2-$3").replace(" ", "T");
  const date = new Date(text.includes("T") ? `${text.replace(/Z$/, "")}Z` : `${text}T00:00:00.000Z`);
  return Number.isFinite(date.getTime()) ? date : null;
}

function monthlyReturnsFromEquityCurve(equityCurve) {
  const points = Array.isArray(equityCurve)
    ? equityCurve
        .map((point) => normalizeEquityCurvePoint(point))
        .filter(Boolean)
        .sort((a, b) => a.time.localeCompare(b.time))
    : [];
  if (!points.length) return [];
  const buckets = new Map();
  for (const point of points) {
    const month = point.time.slice(0, 7);
    const bucket = buckets.get(month) || { month, first: point, last: point };
    if (point.time < bucket.first.time) bucket.first = point;
    if (point.time >= bucket.last.time) bucket.last = point;
    buckets.set(month, bucket);
  }
  return [...buckets.values()]
    .sort((a, b) => a.month.localeCompare(b.month))
    .map((bucket) => {
      const startBalance = bucket.first.balance;
      const endBalance = bucket.last.balance;
      const netPnl = Number((endBalance - startBalance).toFixed(2));
      const monthlyReturn = startBalance !== 0 ? Number((netPnl / startBalance).toFixed(8)) : null;
      return {
        month: bucket.month,
        return: monthlyReturn,
        net_pnl: netPnl,
        start_balance: Number(startBalance.toFixed(2)),
        end_balance: Number(endBalance.toFixed(2)),
        point_count: points.filter((point) => point.time.slice(0, 7) === bucket.month).length
      };
    });
}

function normalizeEquityCurvePoint(point) {
  if (!point || typeof point !== "object") return null;
  const time = normalizeReportDateTime(point.time || point.date || point.timestamp);
  const balance = numericOrNull(point.balance ?? point.equity);
  if (!time || balance === null) return null;
  return { time, balance };
}

function normalizeReportDateTime(value) {
  if (!value) return null;
  const text = String(value).trim();
  const match = text.match(/^(\d{4})[.-](\d{2})[.-](\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?/);
  if (!match) return null;
  const [, year, month, day, hour = "00", minute = "00", second = "00"] = match;
  return `${year}-${month}-${day}T${hour}:${minute}:${second}Z`;
}

function monthEndDate(month) {
  const [year, monthNumber] = String(month).split("-").map(Number);
  if (!Number.isInteger(year) || !Number.isInteger(monthNumber)) return todayPgDate();
  return new Date(Date.UTC(year, monthNumber, 0)).toISOString().slice(0, 10);
}

async function recomputeMonthlyReturnCorrelations(client, strategyId) {
  return recomputeResultCorrelations(client,strategyId,monthlyReturnCorrelation,
    portfolioCorrelationExcludedStatuses,portfolioCorrelationExcludedFamily);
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
    if (!row || typeof row !== "object") continue;
    const month = String(row.month || "").slice(0, 7);
    const monthlyReturn = numericOrNull(row.return ?? row.monthly_return ?? row.monthly_return_pct ?? row.value);
    if (/^\d{4}-\d{2}$/.test(month) && monthlyReturn !== null) map.set(month, monthlyReturn);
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

function collectXmlPairs(value, pairs, keyHint = "") {
  if (Array.isArray(value)) {
    for (const item of value) collectXmlPairs(item, pairs, keyHint);
    return;
  }
  if (!value || typeof value !== "object") return;

  const cells = toArray(value.Cell || value.cell);
  if (cells.length >= 2) {
    const label = scalarText(cells[0]);
    const metricValue = scalarText(cells[1]);
    if (label && metricValue) pairs.push({ label, value: metricValue });
  }

  const label = value["@name"] || value["@Name"] || value["@label"] || value["@Label"] || value["@title"] || value["@Title"];
  const metricValue = value["@value"] || value["@Value"] || value.value || value.Value;
  if (label && metricValue !== undefined) {
    pairs.push({ label: String(label), value: scalarText(metricValue) });
  }

  for (const [key, child] of Object.entries(value)) {
    if (key.startsWith("@") || key === "#text") continue;
    if (isScalar(child)) {
      pairs.push({ label: humanizeXmlKey(keyHint ? `${keyHint} ${key}` : key), value: scalarText(child) });
    } else {
      collectXmlPairs(child, pairs, key);
    }
  }
}

function collectXmlRecords(value, records, parentKey = "") {
  if (Array.isArray(value)) {
    for (const item of value) collectXmlRecords(item, records, parentKey);
    return;
  }
  if (!value || typeof value !== "object") return;

  const attrs = Object.fromEntries(
    Object.entries(value)
      .filter(([key, child]) => key.startsWith("@") && isScalar(child))
      .map(([key, child]) => [key.slice(1), scalarText(child)])
  );
  const scalarChildren = Object.fromEntries(
    Object.entries(value)
      .filter(([key, child]) => !key.startsWith("@") && key !== "#text" && isScalar(child))
      .map(([key, child]) => [key, scalarText(child)])
  );
  const record = { ...attrs, ...scalarChildren };
  if (Object.keys(record).length >= 2) {
    records.push({ type_hint: parentKey, ...record });
  }

  for (const [key, child] of Object.entries(value)) {
    if (key.startsWith("@") || key === "#text") continue;
    collectXmlRecords(child, records, key);
  }
}

function extractMetrics(pairs) {
  const metrics = {};
  for (const [metricKey, aliases] of Object.entries(metricAliases)) {
    const found = pairs.find((pair) => aliases.some((alias) => alias.test(pair.label)));
    if (found) {
      metrics[metricKey] = parseMetricNumber(found.value);
    }
  }
  return metrics;
}

function extractTradeRows(records) {
  return records
    .filter((row) => /trade|deal|order/i.test(row.type_hint || "") || hasAnyKey(row, ["ticket", "order", "deal", "profit", "lots", "volume"]))
    .map((row) => normalizeRecord(row))
    .filter((row) => hasAnyKey(row, ["ticket", "order", "deal", "profit"]));
}

function extractEquityRows(records) {
  return records
    .filter((row) => /equity|balance|curve|point/i.test(row.type_hint || "") && hasAnyKey(row, ["time", "date", "balance", "equity"]))
    .map((row) => normalizeRecord(row));
}

function normalizeRecord(row) {
  const normalized = {};
  for (const [key, value] of Object.entries(row)) {
    if (key === "type_hint") continue;
    const normalizedKey = key
      .replace(/^@/, "")
      .replace(/%/g, " pct")
      .replace(/([a-z])([A-Z])/g, "$1_$2")
      .replace(/[^A-Za-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .toLowerCase();
    normalized[normalizedKey] = isNumericLike(value) ? parseMetricNumber(value) : value;
  }
  return normalized;
}

function hasAnyKey(row, keys) {
  const normalizedKeys = Object.keys(row).map((key) => key.toLowerCase());
  return keys.some((key) => normalizedKeys.includes(key.toLowerCase()));
}

function toArray(value) {
  if (value === undefined || value === null) return [];
  return Array.isArray(value) ? value : [value];
}

function isScalar(value) {
  return value === null || ["string", "number", "boolean"].includes(typeof value);
}

function scalarText(value) {
  if (isScalar(value)) return String(value);
  if (value && typeof value === "object" && isScalar(value["#text"])) return String(value["#text"]);
  return "";
}

function humanizeXmlKey(key) {
  return String(key)
    .replace(/[_-]+/g, " ")
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .trim();
}

function isNumericLike(value) {
  return /^-?[\d\s,]+(?:\.\d+)?%?$/.test(String(value).trim()) || /^\(-?[\d\s,]+(?:\.\d+)?\)$/.test(String(value).trim());
}

function parseMetricNumber(value) {
  const text = String(value).trim();
  const negative = /^\(.+\)$/.test(text);
  const match = text.match(/-?\d[\d\s,]*(?:\.\d+)?/);
  if (!match) return text;
  const number = Number(match[0].replace(/[\s,]/g, ""));
  if (!Number.isFinite(number)) return text;
  return negative ? -number : number;
}

function extractHtmlTableRows(html) {
  return [...html.matchAll(/<tr\b[^>]*>([\s\S]*?)<\/tr>/gi)]
    .map((match) => ({
      raw: match[0],
      cells: [...match[1].matchAll(/<t[dh]\b[^>]*>([\s\S]*?)<\/t[dh]>/gi)]
        .map((cellMatch) => htmlCellText(cellMatch[1]))
    }))
    .filter((row) => row.cells.some((cell) => cell !== ""));
}

function extractHtmlMetricPairs(rows) {
  const pairs = [];
  for (const row of rows) {
    for (let index = 0; index < row.cells.length - 1; index += 1) {
      const label = row.cells[index];
      if (!/:$/.test(label)) continue;
      const value = row.cells[index + 1];
      if (!value || /:$/.test(value)) continue;
      pairs.push({ label: label.replace(/:$/, ""), value });
    }
  }
  return pairs;
}

function extractMt5HtmlDealRows(rows) {
  let section = "";
  let headers = [];
  const deals = [];
  for (const row of rows) {
    if (row.cells.some((cell) => /^deals$/i.test(cell))) {
      section = "deals";
      headers = [];
      continue;
    }
    if (section !== "deals") continue;
    if (row.cells.some((cell) => /^time$/i.test(cell)) && row.cells.some((cell) => /^deal$/i.test(cell))) {
      headers = row.cells.map((cell) => normalizeHtmlHeader(cell));
      continue;
    }
    if (!headers.length || row.cells.length < headers.length) continue;
    const record = {};
    headers.forEach((header, index) => {
      record[header] = row.cells[index] || "";
    });
    if (!record.time || !record.deal || /^total$/i.test(record.time)) continue;
    const normalized = normalizeRecord(record);
    if (String(normalized.type || "").toLowerCase() === "balance") {
      deals.push(normalizeMt5DealRecord(normalized));
      continue;
    }
    if (normalized.symbol || normalized.profit !== undefined) {
      deals.push(normalizeMt5DealRecord(normalized));
    }
  }
  return deals;
}

function normalizeMt5DealRecord(record) {
  const normalized = { ...record };
  for (const key of ["volume", "price", "commission", "swap", "profit", "balance"]) {
    if (normalized[key] !== undefined && normalized[key] !== "") {
      normalized[key] = parseMetricNumber(normalized[key]);
    }
  }
  return normalized;
}

function extractMt5ClosedTrades(deals) {
  const openDeals = [];
  const trades = [];
  for (const deal of deals) {
    const type = String(deal.type || "").toLowerCase();
    if (type === "balance") continue;
    const direction = String(deal.direction || "").toLowerCase();
    if (direction === "in" || (!direction && Number(deal.profit || 0) === 0)) {
      openDeals.push(deal);
      continue;
    }
    if (direction === "out" || Number(deal.profit || 0) !== 0) {
      const openIndex = openDeals.findLastIndex((candidate) =>
        (!deal.symbol || !candidate.symbol || candidate.symbol === deal.symbol) &&
        (!deal.volume || !candidate.volume || Number(candidate.volume) === Number(deal.volume))
      );
      const open = openIndex >= 0 ? openDeals.splice(openIndex, 1)[0] : null;
      trades.push({
        ticket: deal.deal,
        order: deal.order,
        symbol: deal.symbol || open?.symbol || "",
        type: open?.type || deal.type || "",
        direction: open?.type || deal.type || "",
        lots: deal.volume || open?.volume || null,
        open_time: open?.time || null,
        close_time: deal.time,
        open_price: open?.price || null,
        close_price: deal.price || null,
        commission: deal.commission,
        swap: deal.swap,
        profit: deal.profit,
        balance: deal.balance,
        comment: deal.comment || open?.comment || ""
      });
    }
  }
  return trades;
}

function normalizeHtmlHeader(value) {
  return value
    .replace(/\s*\/\s*/g, "_")
    .replace(/\s+/g, "_")
    .replace(/[^\w]/g, "")
    .toLowerCase();
}

function htmlCellText(html) {
  return decodeHtmlEntities(
    html
      .replace(/<br\s*\/?>/gi, " ")
      .replace(/<[^>]+>/g, "")
      .replace(/\s+/g, " ")
      .trim()
  );
}

function decodeHtmlEntities(value) {
  return value
    .replace(/&nbsp;/gi, " ")
    .replace(/&amp;/gi, "&")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&quot;/gi, "\"")
    .replace(/&#39;/gi, "'")
    .replace(/&#(\d+);/g, (_, code) => String.fromCharCode(Number(code)));
}

registerTool(
  "report.build_trait_sheet",
  {
    run_id: z.string().min(1),
    strategy_id: z.string().optional(),
    metrics_path: z.string().optional(),
    trades_path: z.string().optional(),
    equity_curve_path: z.string().optional(),
    metrics: z.record(z.unknown()).optional(),
    trades: z.array(z.record(z.unknown())).optional(),
    equity_curve: z.array(z.record(z.unknown())).optional(),
    summary: z.string().default(""),
    upload_to_cos: z.boolean().default(true)
  },
  async ({ run_id, strategy_id, metrics_path, trades_path, equity_curve_path, metrics, trades, equity_curve, summary, upload_to_cos }) => {
    const resolvedMetrics = metrics || (metrics_path ? readJson(resolve(workspaceRoot, metrics_path)) : {});
    const resolvedTrades = trades || (trades_path ? readJson(resolve(workspaceRoot, trades_path)) : []);
    const resolvedEquity = equity_curve || (equity_curve_path ? readJson(resolve(workspaceRoot, equity_curve_path)) : []);
    const traitSheet = buildTraitSheet({
      run_id,
      metrics: resolvedMetrics,
      trades: Array.isArray(resolvedTrades) ? resolvedTrades : [],
      equity_curve: Array.isArray(resolvedEquity) ? resolvedEquity : [],
      summary
    });
    const outputDir = join(localWorkRoot, "trait_sheets", safeId(run_id));
    const traitPath = join(outputDir, "trait_sheet.json");
    writeJson(traitPath, traitSheet);

    const artifacts = [localArtifact(traitPath)];
    let upload = null;
    if (upload_to_cos) {
      upload = await uploadFileToCos(traitPath, `trait_sheets/${safeId(run_id)}/trait_sheet.json`, "trait_sheet");
      artifacts.unshift(cosArtifact(upload));
    }

    const traitSheetId = idFromParts("trait", [run_id, sha256File(traitPath)]);
    const dbResult = await withDb(async (client) => {
      const runExists = await dbRowExists(client, "run", "run_id", run_id);
      const dbStrategyId = await optionalExistingStrategyId(client, strategy_id);
      if (!runExists || !dbStrategyId) {
        return { recorded: false, reason: "run_id_and_strategy_id_required" };
      }
      await client.query(
        `
          INSERT INTO trait_sheet (trait_sheet_id, run_id, strategy_id, traits_json, summary, vectorize_id)
          VALUES ($1, $2, $3, $4::jsonb, $5, $6)
          ON CONFLICT (trait_sheet_id)
          DO UPDATE SET traits_json = EXCLUDED.traits_json, summary = EXCLUDED.summary, vectorize_id = EXCLUDED.vectorize_id
        `,
        [traitSheetId, run_id, dbStrategyId, jsonb(traitSheet.traits), traitSheet.summary, null]
      );
      if (upload) {
        await dbWriteArtifact(client, {
          artifact_id: idFromParts("artifact", ["trait_sheet", run_id, upload.sha256]),
          strategy_id: dbStrategyId,
          run_id,
          kind: "trait_sheet",
          uri: upload.cos_uri,
          sha256: upload.sha256,
          temporary: false
        });
      }
      return { recorded: true, trait_sheet_id: traitSheetId };
    });

    return ok(
      {
        run_id,
        trait_sheet_id: traitSheetId,
        trait_sheet_path: traitPath,
        trait_sheet_cos_uri: upload?.cos_uri || null,
        traits: traitSheet.traits,
        summary: traitSheet.summary,
        db: dbResult
      },
      artifacts
    );
  }
);

registerTool(
  "report.parse_optimization",
  {
    report_path: z.string().min(1),
    run_id: z.string().optional(),
    strategy_id: z.string().optional(),
    variant_id: z.string().optional(),
    symbol: z.string().optional(),
    timeframe: z.string().optional(),
    from_date: z.string().optional(),
    to_date: z.string().optional(),
    model: z.string().default("optimization"),
    expected_initial_deposit: z.number().positive().optional(),
    test_standard_version: z.string().min(1).optional(),
    upload_to_cos: z.boolean().default(true)
  },
  async ({ report_path, run_id, strategy_id, variant_id, symbol, timeframe, from_date, to_date, model, expected_initial_deposit, test_standard_version, upload_to_cos }) => {
    const resolvedReportPath = resolve(workspaceRoot, report_path);
    if (!existsSync(resolvedReportPath)) {
      return fail("Optimization report does not exist.", { report_path: resolvedReportPath });
    }
    const xml = readTextFileAuto(resolvedReportPath);
    const parsed = parseOptimizationXml(xml);
    if (!parsed.rows.length) {
      return fail("Optimization report did not contain recognizable rows.", { report_path: resolvedReportPath });
    }
    parsed.rows = parsed.rows.map((row) => ({
      ...row,
      metrics: withBacktestTestStandard(row.metrics, {
        version: test_standard_version,
        expectedInitialDeposit: expected_initial_deposit
      })
    }));
    parsed.pareto_candidates = parsed.pareto_candidates.map((row) => ({
      ...row,
      metrics: withBacktestTestStandard(row.metrics, {
        version: test_standard_version,
        expectedInitialDeposit: expected_initial_deposit
      })
    }));
    const parserRunId = safeId(run_id || basename(dirname(resolvedReportPath)) || "manual_optimization");
    const outputDir = join(localWorkRoot, "optimization_reports", parserRunId);
    const rowsPath = join(outputDir, "optimization_rows.json");
    const candidatesPath = join(outputDir, "pareto_candidates.json");
    const manifestPath = join(outputDir, "manifest.json");
    const manifest = {
      run_id: parserRunId,
      report_path: resolvedReportPath,
      report_sha256: sha256File(resolvedReportPath),
      row_count: parsed.rows.length,
      candidate_count: parsed.pareto_candidates.length,
      test_standard: {
        version: test_standard_version || null,
        initial_deposit: Number.isFinite(expected_initial_deposit) ? expected_initial_deposit : null
      },
      parsed_at: nowIso()
    };
    writeJson(rowsPath, parsed.rows);
    writeJson(candidatesPath, parsed.pareto_candidates);
    writeJson(manifestPath, manifest);

    const artifacts = [localArtifact(rowsPath), localArtifact(candidatesPath), localArtifact(manifestPath)];
    const cosUploads = [];
    if (upload_to_cos) {
      for (const [path, name] of [
        [rowsPath, "optimization_rows.json"],
        [candidatesPath, "pareto_candidates.json"],
        [manifestPath, "manifest.json"]
      ]) {
        const upload = await uploadFileToCos(path, `optimization_reports/${parserRunId}/${name}`, "optimization_report");
        cosUploads.push(upload);
        artifacts.unshift(cosArtifact(upload));
      }
    }

    const dbResult = await withDb(async (client) => {
      const dbStrategyId = await optionalExistingStrategyId(client, strategy_id);
      const dbVariantId = await optionalExistingVariantId(client, variant_id);
      const artifactIds = [];
      for (const upload of cosUploads) {
        artifactIds.push(await dbWriteArtifact(client, {
          artifact_id: idFromParts("artifact", ["optimization_report", parserRunId, upload.key, upload.sha256]),
          strategy_id: dbStrategyId,
          variant_id: dbVariantId,
          run_id: parserRunId,
          kind: "optimization_report",
          uri: upload.cos_uri,
          sha256: upload.sha256,
          temporary: false
        }));
      }
      if (dbStrategyId && dbVariantId) {
        await dbWriteRunAndMetrics(client, {
          run_id: parserRunId,
          strategy_id: dbStrategyId,
          variant_id: dbVariantId,
          run_type: "optimization",
          symbol: symbol || "unknown",
          timeframe: timeframe || "unknown",
          from_date: from_date || "2020.01.01",
          to_date: to_date || todayPgDate(),
          model,
          status: "completed",
          manifest_json: manifest
        });
        let rank = 0;
        for (const row of parsed.rows) {
          rank += 1;
          await client.query(
            `
              INSERT INTO optimization_result (
                optimization_result_id, run_id, strategy_id, variant_id, params_json,
                profit_factor, trade_count, robust_factor, metrics_json, rank
              )
              VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7, $8, $9::jsonb, $10)
              ON CONFLICT (optimization_result_id)
              DO UPDATE SET metrics_json = EXCLUDED.metrics_json, rank = EXCLUDED.rank
            `,
            [
              idFromParts("opt", [parserRunId, rank, JSON.stringify(row)]),
              parserRunId,
              dbStrategyId,
              dbVariantId,
              jsonb(row.params),
              numericOrNull(row.metrics.profit_factor),
              integerOrNull(row.metrics.trade_count),
              numericOrNull(row.metrics.robust_factor),
              jsonb(row.metrics),
              rank
            ]
          );
        }
      }
      return {
        artifact_ids: artifactIds,
        optimization_rows_recorded: Boolean(dbStrategyId && dbVariantId) ? parsed.rows.length : 0,
        strategy_id_recorded: dbStrategyId,
        variant_id_recorded: dbVariantId
      };
    });

    return ok(
      {
        run_id: parserRunId,
        rows_path: rowsPath,
        pareto_candidates_path: candidatesPath,
        manifest_path: manifestPath,
        row_count: parsed.rows.length,
        pareto_candidate_count: parsed.pareto_candidates.length,
        cos_uris: cosUploads.map((upload) => upload.cos_uri),
        db: dbResult
      },
      artifacts
    );
  }
);

function parseOptimizationXml(xml) {
  const parser = new XMLParser({
    ignoreAttributes: false,
    attributeNamePrefix: "@",
    textNodeName: "#text",
    trimValues: true,
    parseTagValue: false,
    parseAttributeValue: false
  });
  const document = parser.parse(xml);
  const records = [];
  collectXmlRecords(document, records);
  const rows = [...extractSpreadsheetRecords(document), ...records]
    .map((record) => normalizeOptimizationRecord(record))
    .filter((record) => Object.keys(record.metrics).length);
  const sorted = [...rows].sort((a, b) =>
    Number(b.metrics.robust_factor || 0) - Number(a.metrics.robust_factor || 0) ||
    Number(b.metrics.profit_factor || 0) - Number(a.metrics.profit_factor || 0)
  );
  return {
    rows,
    pareto_candidates: sorted.slice(0, Math.min(10, sorted.length))
  };
}

function normalizeOptimizationRecord(record) {
  const normalized = normalizeRecord(record);
  const metrics = {};
  const params = {};
  for (const [key, value] of Object.entries(normalized)) {
    const lower = key.toLowerCase();
    if (["pass", "result", "profit", "profit_factor", "expected_payoff", "drawdown", "equity_dd_pct", "trade_count", "trades", "total_trades", "robust_factor"].includes(lower)) {
      const metricKey = lower === "trades" || lower === "total_trades" ? "trade_count" : lower;
      metrics[metricKey === "equity_dd_pct" ? "drawdown" : metricKey] = isNumericLike(value) ? parseMetricNumber(value) : value;
    } else if (!["type_hint"].includes(lower)) {
      params[key] = value;
    }
  }
  if (metrics.profit_factor !== undefined && metrics.trade_count !== undefined && metrics.robust_factor === undefined) {
    metrics.robust_factor = Number((Math.sqrt(Number(metrics.trade_count)) * (Number(metrics.profit_factor) - 1)).toFixed(6));
  }
  return { params, metrics };
}

function extractSpreadsheetRecords(document) {
  const records = [];
  collectSpreadsheetTables(document, records);
  return records;
}

function collectSpreadsheetTables(value, records) {
  if (Array.isArray(value)) {
    for (const item of value) collectSpreadsheetTables(item, records);
    return;
  }
  if (!value || typeof value !== "object") return;

  const rows = toArray(value.Row || value.row);
  if (rows.length) {
    records.push(...spreadsheetRowsToRecords(rows));
  }

  for (const [key, child] of Object.entries(value)) {
    if (key.startsWith("@") || key === "#text" || key === "Row" || key === "row") continue;
    collectSpreadsheetTables(child, records);
  }
}

function spreadsheetRowsToRecords(rows) {
  let headers = null;
  const records = [];
  for (const row of rows) {
    const values = spreadsheetRowValues(row);
    if (!values.length) continue;
    if (!headers) {
      if (values.some((value) => /profit|trade|pass|result|drawdown|dd/i.test(value))) {
        headers = values.map((value) => humanizeXmlKey(value));
      }
      continue;
    }
    const record = {};
    values.forEach((value, index) => {
      const header = headers[index];
      if (header) record[header] = value;
    });
    if (Object.keys(record).length >= 2) records.push(record);
  }
  return records;
}

function spreadsheetRowValues(row) {
  const cells = toArray(row?.Cell || row?.cell);
  const values = [];
  for (const cell of cells) {
    const rawIndex = cell?.["@ss:Index"] ?? cell?.["@Index"] ?? cell?.["@index"];
    const targetIndex = Number(rawIndex);
    if (Number.isFinite(targetIndex) && targetIndex > 0) {
      while (values.length < targetIndex - 1) values.push("");
    }
    values.push(scalarText(cell?.Data ?? cell?.data ?? cell));
  }
  return values;
}

function buildTraitSheet({ run_id, metrics = {}, trades = [], equity_curve = [], summary = "" }) {
  const profits = trades.map((trade) => Number(trade.profit ?? trade.pnl ?? 0)).filter(Number.isFinite);
  const positiveTrades = profits.filter((profit) => profit > 0);
  const negativeTrades = profits.filter((profit) => profit < 0);
  const directions = trades.map((trade) => String(trade.type || trade.direction || trade.side || "").toLowerCase());
  const buyCount = directions.filter((direction) => direction.includes("buy") || direction.includes("long")).length;
  const sellCount = directions.filter((direction) => direction.includes("sell") || direction.includes("short")).length;
  const holdMinutes = trades
    .map((trade) => minutesBetween(trade.open_time || trade.open, trade.close_time || trade.close))
    .filter((value) => value !== null);
  const sortedProfits = [...profits].sort((a, b) => b - a);
  const topCount = Math.max(1, Math.ceil(sortedProfits.length * 0.05));
  const totalProfit = profits.reduce((sum, value) => sum + value, 0);
  const topProfit = sortedProfits.slice(0, topCount).reduce((sum, value) => sum + value, 0);
  const timeDistribution = bucketTradesByHour(trades);
  const dayDistribution = bucketTradesByDay(trades);
  const traitSummary = summary || [
    `Trades: ${trades.length || metrics.total_trades || 0}.`,
    `Win rate: ${formatPct(metrics.win_rate ?? (profits.length ? positiveTrades.length / profits.length : null))}.`,
    `Net profit: ${metrics.total_net_profit ?? totalProfit}.`,
    `Buy/Sell count: ${buyCount}/${sellCount}.`
  ].join(" ");

  return {
    run_id,
    summary: traitSummary,
    traits: {
      trade_count: trades.length || Number(metrics.total_trades || 0),
      win_percentage: metrics.win_rate !== undefined ? Number((Number(metrics.win_rate) * 100).toFixed(2)) : (profits.length ? Number((positiveTrades.length / profits.length * 100).toFixed(2)) : null),
      buy_trade_count: buyCount,
      sell_trade_count: sellCount,
      buy_sell_trade_count_balance: buyCount + sellCount ? Number((1 - Math.abs(buyCount - sellCount) / (buyCount + sellCount)).toFixed(6)) : null,
      average_hold_minutes: average(holdMinutes),
      median_hold_minutes: median(holdMinutes),
      gross_profit_from_trades: roundNumber(positiveTrades.reduce((sum, value) => sum + value, 0)),
      gross_loss_from_trades: roundNumber(negativeTrades.reduce((sum, value) => sum + value, 0)),
      profit_concentration_top_5_pct: totalProfit ? Number((topProfit / totalProfit).toFixed(6)) : null,
      equity_point_count: equity_curve.length,
      time_of_day_distribution: timeDistribution,
      day_of_week_distribution: dayDistribution,
      core_metrics: metrics
    },
    created_at: nowIso()
  };
}

function minutesBetween(start, end) {
  const startDate = parseLooseDate(start);
  const endDate = parseLooseDate(end);
  if (!startDate || !endDate) return null;
  return Number(((endDate.getTime() - startDate.getTime()) / 60000).toFixed(2));
}

function parseLooseDate(value) {
  if (!value) return null;
  const normalized = String(value).replace(/^(\d{4})\.(\d{2})\.(\d{2})/, "$1-$2-$3");
  const date = new Date(normalized);
  return Number.isNaN(date.getTime()) ? null : date;
}

function average(values) {
  if (!values.length) return null;
  return roundNumber(values.reduce((sum, value) => sum + value, 0) / values.length);
}

function median(values) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return roundNumber(sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2);
}

function roundNumber(value, digits = 6) {
  const number = Number(value);
  return Number.isFinite(number) ? Number(number.toFixed(digits)) : null;
}

function bucketTradesByHour(trades) {
  const buckets = {};
  for (const trade of trades) {
    const date = parseLooseDate(trade.open_time || trade.time || trade.open);
    if (!date) continue;
    const key = String(date.getUTCHours()).padStart(2, "0");
    buckets[key] = (buckets[key] || 0) + 1;
  }
  return buckets;
}

function bucketTradesByDay(trades) {
  const names = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
  const buckets = {};
  for (const trade of trades) {
    const date = parseLooseDate(trade.open_time || trade.time || trade.open);
    if (!date) continue;
    const key = names[date.getUTCDay()];
    buckets[key] = (buckets[key] || 0) + 1;
  }
  return buckets;
}

function formatPct(value) {
  const number = Number(value);
  return Number.isFinite(number) ? `${(number * 100).toFixed(1)}%` : "n/a";
}

registerTool(
  "monitor.substitution_report",
  {
    refresh_id: z.string().min(1),
    active_notes: z.array(z.string()).default([]),
    under_review_notes: z.array(z.string()).default([]),
    active_strategy_ids: z.array(z.string()).default([]),
    under_review_strategy_ids: z.array(z.string()).default([]),
    recommendations: z.array(z.object({
      recommendation_type: z.enum(["keep_active", "monitor_active", "sub_out_candidate", "sub_in_candidate", "retire_candidate"]),
      active_strategy_id: z.string().optional(),
      under_review_strategy_id: z.string().optional(),
      reason: z.string().min(1),
      evidence: z.record(z.unknown()).default({})
    })).default([]),
    upload_to_cos: z.boolean().default(true)
  },
  async ({ refresh_id, active_notes, under_review_notes, active_strategy_ids, under_review_strategy_ids, recommendations, upload_to_cos }) => {
    const reportPath = join(localWorkRoot, "weekly_refresh", refresh_id, "substitution_report.md");
    const manifestPath = join(localWorkRoot, "weekly_refresh", refresh_id, "substitution_manifest.json");
    const text = [
      `# Sub-In / Sub-Out Report ${refresh_id}`,
      "",
      "This report is advisory only. The human operator manually changes the real portfolio.",
      "",
      "## Active Strategies",
      ...(active_strategy_ids.length ? active_strategy_ids.map((id) => `- ${id}`) : ["- No active strategy ids supplied."]),
      "",
      "## Active Strategy Notes",
      ...(active_notes.length ? active_notes.map((note) => `- ${note}`) : ["- No active strategy notes supplied."]),
      "",
      "## Under-Review Strategies",
      ...(under_review_strategy_ids.length ? under_review_strategy_ids.map((id) => `- ${id}`) : ["- No under-review strategy ids supplied."]),
      "",
      "## Under-Review Strategy Notes",
      ...(under_review_notes.length ? under_review_notes.map((note) => `- ${note}`) : ["- No under-review strategy notes supplied."]),
      "",
      "## Recommendations",
      ...(recommendations.length
        ? recommendations.map((item) => {
            const pair = [item.active_strategy_id, item.under_review_strategy_id].filter(Boolean).join(" -> ");
            return `- ${item.recommendation_type}${pair ? ` (${pair})` : ""}: ${item.reason}`;
          })
        : ["- No structured recommendations supplied."]),
      ""
    ].join("\n");
    const manifest = {
      refresh_id,
      report_path: reportPath,
      active_strategy_ids,
      under_review_strategy_ids,
      active_notes,
      under_review_notes,
      recommendations,
      generated_at: nowIso()
    };
    writeText(reportPath, text);
    writeJson(manifestPath, manifest);

    const artifacts = [localArtifact(reportPath), localArtifact(manifestPath)];
    const cosUploads = [];
    if (upload_to_cos) {
      for (const [path, name, kind] of [
        [reportPath, "substitution_report.md", "substitution_report"],
        [manifestPath, "substitution_manifest.json", "substitution_manifest"]
      ]) {
        const upload = await uploadFileToCos(path, `weekly_refresh/${safeId(refresh_id)}/${name}`, kind);
        cosUploads.push({ ...upload, kind });
        artifacts.unshift(cosArtifact(upload));
      }
    }

    const dbResult = await withDb(async (client) => {
      const artifactIds = [];
      for (const upload of cosUploads) {
        artifactIds.push(await dbWriteArtifact(client, {
          artifact_id: idFromParts("artifact", [upload.kind, refresh_id, upload.key, upload.sha256]),
          run_id: refresh_id,
          kind: upload.kind,
          uri: upload.cos_uri,
          sha256: upload.sha256,
          temporary: false
        }));
      }
      let recommendationCount = 0;
      for (const [index, recommendation] of recommendations.entries()) {
        const dbActiveId = await optionalExistingStrategyId(client, recommendation.active_strategy_id);
        const dbUnderReviewId = await optionalExistingStrategyId(client, recommendation.under_review_strategy_id);
        const recommendationId = idFromParts("recommendation", [
          refresh_id,
          index,
          recommendation.recommendation_type,
          recommendation.active_strategy_id || "",
          recommendation.under_review_strategy_id || "",
          recommendation.reason
        ]);
        await client.query(
          `
            INSERT INTO substitution_recommendation (
              recommendation_id, refresh_id, recommendation_type, active_strategy_id,
              under_review_strategy_id, reason, evidence_json
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)
            ON CONFLICT (recommendation_id)
            DO UPDATE SET reason = EXCLUDED.reason, evidence_json = EXCLUDED.evidence_json
          `,
          [
            recommendationId,
            refresh_id,
            recommendation.recommendation_type,
            dbActiveId,
            dbUnderReviewId,
            recommendation.reason,
            jsonb(recommendation.evidence)
          ]
        );
        recommendationCount += 1;
      }
      const workflowEventId = await dbWriteWorkflowEvent(client, {
        event_id: idFromParts("event", ["monitor.substitution_report", refresh_id, sha256Text(text)]),
        state: "weekly_refresh.substitution_report",
        status: "completed",
        payload_json: {
          refresh_id,
          report_sha256: sha256Text(text),
          recommendation_count: recommendationCount,
          cos_uris: cosUploads.map((upload) => upload.cos_uri)
        }
      });
      return {
        artifact_ids: artifactIds,
        recommendation_count: recommendationCount,
        workflow_event_id: workflowEventId
      };
    });

    return ok({
      refresh_id,
      report_path: reportPath,
      manifest_path: manifestPath,
      cos_uris: cosUploads.map((upload) => upload.cos_uri),
      db: dbResult
    }, artifacts);
  }
);

registerTool(
  "artifact.put",
  {
    path: z.string().min(1),
    kind: z.string().min(1),
    strategy_id: z.string().optional(),
    variant_id: z.string().optional(),
    run_id: z.string().optional(),
    cos_key: z.string().optional(),
    temporary: z.boolean().default(false)
  },
  async ({ path, kind, strategy_id, variant_id, run_id, cos_key, temporary }) => {
    const resolved = resolve(workspaceRoot, path);
    if (!existsSync(resolved)) return fail("Artifact path does not exist.", { path: resolved });
    const targetKey = cos_key ? explicitArtifactKey(cos_key) : artifactKey(kind, resolved);
    if (!targetKey) return fail("Invalid COS artifact key.", { cos_key });
    const upload = await uploadFileToCos(resolved, targetKey, kind);
    const artifactId = idFromParts("artifact", [kind, upload.cos_uri, upload.sha256]);
    const dbResult = await withDb(async (client) => {
      const dbStrategyId = await optionalExistingStrategyId(client, strategy_id);
      const dbVariantId = await optionalExistingVariantId(client, variant_id);
      await dbWriteArtifact(client, {
        artifact_id: artifactId,
        strategy_id: dbStrategyId,
        variant_id: dbVariantId,
        run_id,
        kind,
        uri: upload.cos_uri,
        sha256: upload.sha256,
        temporary
      });
      return {
        artifact_id: artifactId,
        recorded: true,
        strategy_id_recorded: dbStrategyId,
        variant_id_recorded: dbVariantId
      };
    });
    return ok({
      kind,
      artifact_id: artifactId,
      local_uri: `local://${resolved}`,
      cos_uri: upload.cos_uri,
      cos_key: upload.key,
      https_url: upload.https_url,
      path: resolved,
      sha256: sha256File(resolved),
      provider: upload.provider,
      db: dbResult
    }, [cosArtifact(upload), localArtifact(resolved)]);
  }
);

registerTool(
  "review_bundle.build",
  {
    strategy_id: z.string().min(1),
    variant_id: z.string().min(1),
    condition_id: z.string().optional(),
    source_sha256: z.string().optional(),
    summary: z.string().default(""),
    upload_to_cos: z.boolean().default(true)
  },
  async ({ strategy_id, variant_id, condition_id, source_sha256, summary, upload_to_cos }) => {
    const resultPaths = condition_id ? conditionArtifactPaths(localWorkRoot,strategy_id,variant_id,condition_id,source_sha256) : null;
    const bundleKey = condition_id
      ? `review_bundles/${safeId(strategy_id)}/${safeId(variant_id)}/${safeId(condition_id)}/${source_sha256}`
      : `review_bundles/${safeId(strategy_id)}/${safeId(variant_id)}`;
    const sourcePath = resultPaths?.source || join(localWorkRoot, "strategies", strategy_id, variant_id, "source.mq5");
    if (!existsSync(sourcePath)) return fail("Missing .mq5 source for review bundle.", { source_path: sourcePath });
    const bundleDir = condition_id ? join(localWorkRoot,"review_bundles",strategy_id,variant_id,condition_id,source_sha256) : join(localWorkRoot, "review_bundles", `${strategy_id}_${variant_id}`);
    const bundleSourcePath = join(bundleDir, "source.mq5");
    const summaryPath = join(bundleDir, "summary.md");
    const manifestPath = join(bundleDir, "manifest.json");
    const source = readFileSync(sourcePath, "utf8");
    const sourceSha256 = sha256Text(source);
    if (condition_id && sourceSha256 !== source_sha256) throw new Error("Review source revision mismatch.");
    writeText(bundleSourcePath, source);
    writeText(
      summaryPath,
      [
        `# Review Bundle ${strategy_id} / ${variant_id}`,
        "",
        "The .mq5 file is the canonical strategy artifact.",
        "",
        `Source hash: ${sourceSha256}`,
        "",
        summary || "No summary supplied yet.",
        ""
      ].join("\n")
    );
    const uploads = [];
    if (upload_to_cos) {
      const sourceUpload = await uploadFileToCos(
        bundleSourcePath,
        `${bundleKey}/source.mq5`,
        "mq5_source"
      );
      const summaryUpload = await uploadFileToCos(
        summaryPath,
        `${bundleKey}/summary.md`,
        "review_summary"
      );
      uploads.push(
        { ...sourceUpload, kind: "mq5_source" },
        { ...summaryUpload, kind: "review_summary" }
      );
    }
    const manifest = {
      condition_id: condition_id || null,
      strategy_id,
      variant_id,
      source_path: bundleSourcePath,
      summary_path: summaryPath,
      source_sha256: sourceSha256,
      summary_sha256: sha256File(summaryPath),
      uploads: uploads.map((upload) => ({
        kind: upload.kind,
        cos_uri: upload.cos_uri,
        key: upload.key,
        sha256: upload.sha256
      })),
      created_at: nowIso()
    };
    writeJson(manifestPath, manifest);
    if (upload_to_cos) {
      const manifestUpload = await uploadFileToCos(
        manifestPath,
        `${bundleKey}/manifest.json`,
        "review_bundle_manifest"
      );
      uploads.push({ ...manifestUpload, kind: "review_bundle_manifest" });
    }

    const dbResult = await withDb(async (client) => {
      const dbStrategyId = await optionalExistingStrategyId(client, strategy_id);
      const dbVariantId = await optionalExistingVariantId(client, variant_id);
      const artifactIds = [];
      for (const upload of uploads) {
        artifactIds.push(await dbWriteArtifact(client, {
          artifact_id: idFromParts("artifact", [upload.kind, strategy_id, variant_id, condition_id || "", upload.sha256]),
          strategy_id: dbStrategyId,
          variant_id: dbVariantId,
          kind: upload.kind,
          uri: upload.cos_uri,
          sha256: upload.sha256,
          temporary: false
        }));
      }
      const workflowEventId = await dbWriteWorkflowEvent(client, {
        event_id: idFromParts("event", ["review_bundle.build", strategy_id, variant_id, condition_id || "", sourceSha256]),
        strategy_id: dbStrategyId,
        variant_id: dbVariantId,
        state: "review_bundle.ready",
        status: "completed",
        payload_json: manifest
      });
      return {
        artifact_ids: artifactIds,
        workflow_event_id: workflowEventId,
        strategy_id_recorded: dbStrategyId,
        variant_id_recorded: dbVariantId
      };
    });

    return ok(
      {
        strategy_id,
        variant_id,
        bundle_dir: bundleDir,
        manifest_path: manifestPath,
        source_cos_uri: uploads.find((upload) => upload.kind === "mq5_source")?.cos_uri || null,
        summary_cos_uri: uploads.find((upload) => upload.kind === "review_summary")?.cos_uri || null,
        manifest_cos_uri: uploads.find((upload) => upload.kind === "review_bundle_manifest")?.cos_uri || null,
        db: dbResult
      },
      [
        ...uploads.map((upload) => cosArtifact(upload)),
        localArtifact(bundleSourcePath),
        localArtifact(summaryPath),
        localArtifact(manifestPath)
      ]
    );
  }
);

if (process.argv.includes("--self-check")) {
  ensureLocalWorkLayout();
  console.log(
    JSON.stringify(
      {
        ok: true,
        workspaceRoot,
        localWorkRoot,
        package: "tiro-tools",
        mode: "self-check",
        dotenv: dotenvLoad,
        runtime: runtimeStatus(),
        mt5: {
          metaeditor: pathStatus(process.env.MT5_METAEDITOR_PATH),
          terminal_profile: pathStatus(process.env.MT5_TERMINAL_PROFILE_PATH),
          account: {
            login_present: Boolean(process.env.MT5_LOGIN),
            password_present: Boolean(process.env.MT5_PASSWORD),
            server_present: Boolean(process.env.MT5_SERVER)
          }
        },
        providers: providerStatus(),
        budget: budget.status(),
        logging: loggingStatus({ forceCleanup: true }),
        env: {
          required: envStatus(),
          optional: envStatus(["TIRO_WORKSPACE_ROOT", "TIRO_LOCAL_WORK_ROOT", "MT5_METAEDITOR_PATH", "MT5_TERMINAL_PROFILE_PATH", "MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"])
        }
      },
      null,
      2
    )
  );
} else {
  const transport = new StdioServerTransport();
  await server.connect(transport);
}
