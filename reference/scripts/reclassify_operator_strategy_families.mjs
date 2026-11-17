import { createHash } from "node:crypto";
import { createRequire } from "node:module";
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import pg from "pg";

import { createBudgetManager } from "../openclaw/plugins/tiro-tools/budget.mjs";
import {
  alphaCorePolicyVersion,
  materializedAlphaCore
} from "../services/alpha_core_v3.mjs";
import { markLessonProjectionsPending } from "../services/lesson_projection_maintenance.mjs";
import { extractJsonObject } from "../services/autonomous_loop/model_json.mjs";
import { modelThinkingEffortForPurpose, normalizeModelThinkingEffort } from "../services/autonomous_loop/model_thinking_policy.mjs";
import { modelRouteForPurpose, modelRoutingPolicy } from "../services/model_routing_policy.mjs";
import {
  deepSeekChatCompletionsUrl,
  deepSeekProviderConfig,
  deepSeekRequestMaxTokens,
  deepSeekThinkingRequestFields
} from "../services/deepseek_provider.mjs";
import { deepSeekCompatibleActualUsage } from "../services/model_usage.mjs";
import { modelHttpRequest, modelProviderFallback } from "../services/model_http_transport.mjs";
import {
  STRATEGY_FAMILIES,
  redactStrategyFamilyClassificationSource,
  requireCanonicalStrategyFamily,
  strategyFamilyClassifierInstructions
} from "../services/strategy_family_classifier.mjs";

const require = createRequire(import.meta.url);
const COS = require("cos-nodejs-sdk-v5");
const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(process.env.TIRO_WORKSPACE_ROOT || join(__dirname, ".."));
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));

const args = parseArgs(process.argv.slice(2));
const apply = args.apply === true;
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
const budget = createBudgetManager({ localWorkRoot, env: process.env });
const reportRoot = resolve(args.reportRoot || join(localWorkRoot, "strategy_family_reclassification"));
const runId = `strategy_family_reclassification_${utcStamp()}_${sha256(String(Date.now())).slice(0, 8)}`;
const reportPath = join(reportRoot, `${runId}.json`);
const classifierMaxTokens = Math.max(1000, intEnv("TIRO_STRATEGY_FAMILY_CLASSIFIER_MAX_TOKENS", 4000));
const modelPurpose = "strategy_family_reclassification";
const modelRoute = modelRouteForPurpose(modelRoutingPolicy(process.env), modelPurpose, "routine");
const requestedClassifierModel = process.env.TIRO_STRATEGY_FAMILY_CLASSIFIER_MODEL
  || modelRoute.primary?.model
  || process.env.TIRO_MANUAL_UPLOAD_SUMMARY_MODEL
  || process.env.TIRO_AUTONOMOUS_ROUTINE_MODEL
  || process.env.DEEPSEEK_ROUTINE_MODEL;
const primaryProviderConfig = deepSeekProviderConfig(process.env, {
  provider: modelRoute.primary?.provider,
  modelRole: modelRoute.model_role,
  model: requestedClassifierModel,
  useProviderModelOverride: !modelRoute.primary
});
const fallbackProviderConfig = modelRoute.fallback
  ? deepSeekProviderConfig(process.env, {
    provider: modelRoute.fallback.provider,
    modelRole: modelRoute.model_role,
    model: process.env.TIRO_STRATEGY_FAMILY_CLASSIFIER_MODEL || modelRoute.fallback.model,
    useProviderModelOverride: false
  })
  : null;
const classifierRecoveryMaxTokens = Math.max(
  classifierMaxTokens,
  intEnv("TIRO_STRATEGY_FAMILY_CLASSIFIER_RECOVERY_MAX_TOKENS", 8000)
);
const modelConfig = {
  ...primaryProviderConfig,
  routing_tier: modelRoute.tier,
  route_fallback: fallbackProviderConfig
    ? {
      ...fallbackProviderConfig,
      max_tokens: deepSeekRequestMaxTokens(fallbackProviderConfig, classifierMaxTokens),
      recovery_max_tokens: deepSeekRequestMaxTokens(fallbackProviderConfig, classifierRecoveryMaxTokens)
    }
    : null,
  temperature: numberEnv("TIRO_STRATEGY_FAMILY_CLASSIFIER_TEMPERATURE", 0),
  max_tokens: deepSeekRequestMaxTokens(primaryProviderConfig, classifierMaxTokens),
  recovery_max_tokens: deepSeekRequestMaxTokens(primaryProviderConfig, classifierRecoveryMaxTokens),
  timeout_ms: intEnv("TIRO_STRATEGY_FAMILY_CLASSIFIER_TIMEOUT_MS", 90000),
  thinking_effort: normalizeModelThinkingEffort(
    process.env.TIRO_STRATEGY_FAMILY_CLASSIFIER_THINKING_EFFORT
      || modelThinkingEffortForPurpose(modelPurpose, "routine")
  )
};

const report = {
  ok: false,
  run_id: runId,
  generated_at: new Date().toISOString(),
  applied: false,
  scope: "non_deleted_non_candidate_non_rejected_individual_strategies",
  canonical_families: STRATEGY_FAMILIES,
  model: {
    provider: modelConfig.provider,
    model: modelConfig.model,
    role: modelConfig.model_role
  },
  classification_source_report: null,
  strategy_count: 0,
  classifications: [],
  rollback_before: null,
  pre_apply_ready_at: null,
  database_updates: null,
  local_metadata_updates: null,
  post_apply_verification: null,
  vector_reindex_strategy_ids: [],
  errors: []
};

try {
  if (args.fromReport && !apply) throw new Error("--from-report requires --apply.");
  requireEnvironment({ requireModel: !args.fromReport });
  const strategies = await loadOperatorVisibleStrategies();
  report.strategy_count = strategies.length;
  if (!strategies.length) throw new Error("No operator-visible individual strategies were found.");

  const classifications = args.fromReport
    ? await classificationsFromReport(args.fromReport, strategies)
    : await mapWithConcurrency(
      strategies,
      Math.max(1, Math.min(4, Number(args.concurrency || 2))),
      classifyStrategy
    );
  report.classifications = classifications;

  const invalid = classifications.filter((row) => !row.strategy_family || row.error);
  if (invalid.length) {
    throw new Error(`Classification failed for ${invalid.length} of ${classifications.length} strategies; no database changes were made.`);
  }

  if (apply) {
    report.rollback_before = await loadRollbackState(classifications.map((row) => row.strategy_id));
    report.pre_apply_ready_at = new Date().toISOString();
    writeJson(reportPath, report);
    report.database_updates = await applyClassifications(classifications);
    report.applied = true;
    report.local_metadata_updates = applyLocalMetadataClassifications(classifications, report.rollback_before.local_metadata || []);
    report.vector_reindex_strategy_ids = classifications.map((row) => row.strategy_id);
    report.post_apply_verification = await verifyAppliedClassifications(classifications);
    if (!report.post_apply_verification.ok) {
      throw new Error(`Post-apply verification found ${report.post_apply_verification.problems.length} consistency problems; use the rollback manifest in this report if needed.`);
    }
  }

  report.ok = true;
} catch (error) {
  report.errors.push({ message: sanitizeError(error) });
} finally {
  mkdirSync(reportRoot, { recursive: true });
  writeJson(reportPath, report);
  process.stdout.write(`${JSON.stringify({
    ...report,
    rollback_before: report.rollback_before ? {
      available: true,
      strategies: report.rollback_before.strategies?.length || 0,
      variants: report.rollback_before.variants?.length || 0,
      lessons: report.rollback_before.lessons?.length || 0,
      local_metadata: report.rollback_before.local_metadata?.length || 0
    } : null,
    report_path: reportPath
  }, null, 2)}\n`);
  process.exitCode = report.ok ? 0 : 1;
}

async function loadOperatorVisibleStrategies() {
  const client = new pg.Client(postgresClientConfig());
  await client.connect();
  try {
    const result = await client.query(`
      SELECT
        s.strategy_id,
        s.name AS strategy_name,
        s.current_status,
        s.strategy_family AS old_strategy_family,
        COALESCE(NULLIF(current_variant.variant_id, ''), NULLIF(s.current_variant_id, '')) AS variant_id,
        NULLIF(current_variant.mq5_cos_uri, '') AS mq5_cos_uri,
        current_variant.intended_asset,
        current_variant.intended_timeframe,
        NULLIF(s.rule_summary, '') AS rule_summary,
        NULLIF(s.logic_summary, '') AS logic_summary,
        NULLIF(s.backbone_name, '') AS backbone_name,
        NULLIF(s.backbone_narrative, '') AS backbone_narrative,
        s.backbone_rules_json,
        s.filters_json
      FROM strategy s
      LEFT JOIN LATERAL (
        SELECT sv.*
        FROM strategy_variant sv
        WHERE sv.strategy_id = s.strategy_id
        ORDER BY (sv.variant_id = s.current_variant_id) DESC NULLS LAST, sv.created_at DESC
        LIMIT 1
      ) current_variant ON true
      WHERE s.current_status NOT IN ('candidate', 'rejected')
        AND lower(btrim(COALESCE(s.strategy_family, ''))) <> 'portfolio_ea'
        AND s.deleted_at IS NULL
      ORDER BY s.strategy_id
    `);
    return result.rows;
  } finally {
    await client.end();
  }
}

async function classifyStrategy(row) {
  try {
    if (!row.variant_id) throw new Error("Current variant is missing.");
    const source = await resolveStrategySource(row);
    if (!source.text.trim()) throw new Error("Canonical MQ5 source is empty.");
    const classification = await classifySourceWithModel(source.text);
    return {
      strategy_id: row.strategy_id,
      variant_id: row.variant_id,
      strategy_name: row.strategy_name,
      lifecycle_status: row.current_status,
      old_strategy_family: row.old_strategy_family,
      strategy_family: classification.strategy_family,
      changed: comparable(row.old_strategy_family) !== classification.strategy_family,
      confidence: classification.confidence,
      rationale: classification.rationale,
      source_origin: source.origin,
      source_sha256: sha256(source.text)
    };
  } catch (error) {
    return {
      strategy_id: row.strategy_id,
      variant_id: row.variant_id || null,
      strategy_name: row.strategy_name,
      lifecycle_status: row.current_status,
      old_strategy_family: row.old_strategy_family,
      strategy_family: null,
      changed: false,
      error: sanitizeError(error)
    };
  }
}

async function classificationsFromReport(inputPath, strategies) {
  const sourceReportPath = resolve(inputPath);
  const sourceReport = JSON.parse(readFileSync(sourceReportPath, "utf8"));
  if (!sourceReport.ok || sourceReport.applied || !Array.isArray(sourceReport.classifications)) {
    throw new Error("The classification source report must be a successful, unapplied dry run.");
  }
  if (JSON.stringify(sourceReport.canonical_families) !== JSON.stringify(STRATEGY_FAMILIES)) {
    throw new Error("The classification source report does not use the current canonical family set.");
  }
  if (sourceReport.classifications.length !== strategies.length) {
    throw new Error(`Classification report scope (${sourceReport.classifications.length}) no longer matches the live scope (${strategies.length}).`);
  }

  const liveById = new Map(strategies.map((row) => [row.strategy_id, row]));
  if (liveById.size !== strategies.length) throw new Error("The live reclassification scope contains duplicate strategy IDs.");
  const seen = new Set();
  const verified = await mapWithConcurrency(
    sourceReport.classifications,
    Math.max(1, Math.min(4, Number(args.concurrency || 2))),
    async (classification) => {
      const strategyId = String(classification.strategy_id || "");
      if (!strategyId || seen.has(strategyId)) throw new Error(`Duplicate or missing strategy ID in classification report: ${strategyId || "(missing)"}.`);
      seen.add(strategyId);
      const live = liveById.get(strategyId);
      if (!live) throw new Error(`Strategy left the live reclassification scope: ${strategyId}.`);
      if (classification.variant_id !== live.variant_id) throw new Error(`Current variant changed after classification: ${strategyId}.`);
      if (classification.lifecycle_status !== live.current_status) throw new Error(`Lifecycle status changed after classification: ${strategyId}.`);
      if (classification.old_strategy_family !== live.old_strategy_family) throw new Error(`Stored family changed after classification: ${strategyId}.`);
      const family = requireCanonicalStrategyFamily(classification.strategy_family, `classification report family for ${strategyId}`);
      const source = await resolveStrategySource(live);
      const sourceHash = sha256(source.text);
      if (sourceHash !== classification.source_sha256) throw new Error(`Current MQ5 source changed after classification: ${strategyId}.`);
      return {
        ...classification,
        strategy_family: family,
        changed: comparable(live.old_strategy_family) !== family,
        source_origin: source.origin,
        source_sha256: sourceHash
      };
    }
  );
  if (seen.size !== liveById.size) throw new Error("The classification source report does not cover every live strategy in scope.");
  report.classification_source_report = sourceReportPath;
  if (sourceReport.model && typeof sourceReport.model === "object") report.model = sourceReport.model;
  return verified;
}

async function resolveStrategySource(row) {
  const localPath = join(localWorkRoot, "strategies", row.strategy_id, row.variant_id, "source.mq5");
  if (existsSync(localPath)) {
    return { text: readFileSync(localPath, "utf8"), origin: "local_canonical_variant" };
  }
  if (!row.mq5_cos_uri) throw new Error("Current variant has neither local nor COS MQ5 source.");
  return { text: await downloadTextFromCosUri(row.mq5_cos_uri), origin: "cos_canonical_variant" };
}

async function classifySourceWithModel(source) {
  const sourceLimit = intEnv("TIRO_STRATEGY_FAMILY_CLASSIFIER_SOURCE_CHARS", 120000);
  const classificationSource = redactStrategyFamilyClassificationSource(source);
  if (classificationSource.length > sourceLimit) {
    throw new Error(`Strategy source exceeds the complete-source classifier limit of ${sourceLimit} characters.`);
  }
  const payload = {
    task: "Classify this MQL5 Expert Advisor into exactly one canonical strategy family.",
    allowed_strategy_families: STRATEGY_FAMILIES,
    classification_rules: strategyFamilyClassifierInstructions(),
    required_json_shape: {
      strategy_family: "exact lowercase canonical value",
      confidence: "low | medium | high",
      rationale: "one concise sentence naming every mandatory direction-bearing entry condition and explaining the applicable tie-break"
    },
    source: classificationSource
  };
  const response = await modelJson([
    {
      role: "system",
      content: "You classify trading strategy source code. Return strict JSON only. Classify what the executable entry logic actually does, not what names, comments, metadata, or headers claim."
    },
    { role: "user", content: JSON.stringify(payload) }
  ]);
  return {
    strategy_family: requireCanonicalStrategyFamily(response.strategy_family, "model strategy_family"),
    confidence: ["low", "medium", "high"].includes(comparable(response.confidence)) ? comparable(response.confidence) : "",
    rationale: String(response.rationale || "").trim().slice(0, 500)
  };
}

async function modelJson(messages) {
  const attempts = Math.max(1, intEnv("TIRO_STRATEGY_FAMILY_CLASSIFIER_ATTEMPTS", 3));
  let lastError = null;
  let activeConfig = modelConfig;
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    try {
      const result = await modelProviderFallback(activeConfig, config => modelJsonOnce(messages, config), {
        onAttempt: config => { activeConfig = config; }
      });
      return result.payload;
    } catch (error) {
      lastError = error;
      const lengthRecovery = String(error?.finish_reason || "").toLowerCase() === "length"
        && activeConfig.recovery_max_tokens > activeConfig.max_tokens;
      if (attempt >= attempts || (!lengthRecovery && error.retryable === false)) throw error;
      if (lengthRecovery) activeConfig = { ...activeConfig, max_tokens: activeConfig.recovery_max_tokens, route_fallback: null };
      await new Promise((resolveDelay) => setTimeout(resolveDelay, 500 * attempt));
    }
  }
  throw lastError || new Error("Classifier provider failed without diagnostics.");
}

async function modelJsonOnce(messages, activeConfig = modelConfig) {
  let requestStartedAt = 0, headersLatencyMs = null;
  const requestBody = {
    model: activeConfig.model,
    messages,
    ...(activeConfig.thinking_effort === "none" ? { temperature: activeConfig.temperature } : {}),
    max_tokens: activeConfig.max_tokens,
    response_format: { type: "json_object" },
    ...(activeConfig.provider === "deepinfra" ? { fail_fast: true } : {}),
    ...deepSeekThinkingRequestFields(activeConfig.provider, activeConfig.thinking_effort)
  };
  const json = await budget.guard(
    {
      provider: "deepseek",
      service: "chat",
      operation: activeConfig.model,
      usage: {
        input_chars: JSON.stringify(messages).length,
        max_output_tokens: activeConfig.max_tokens
      },
      metadata: {
        purpose: "strategy_family_reclassification",
        model: activeConfig.model,
        model_role: activeConfig.model_role,
        routing_tier: activeConfig.routing_tier,
        operation_id: activeConfig.operation_id,
        fallback_from_provider: activeConfig.fallback_from_provider || null,
        provider: activeConfig.provider,
        route_provider: activeConfig.provider,
        pricing_period: activeConfig.pricing_period,
        requested_model: activeConfig.requested_model,
        thinking_effort: activeConfig.thinking_effort,
        base_url: activeConfig.base_url
      }
    },
    async () => {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), activeConfig.timeout_ms);
      try {
        let response;
        requestStartedAt = Date.now();
        try { response = await modelHttpRequest(deepSeekChatCompletionsUrl(activeConfig.base_url), {
          timeoutMs: activeConfig.timeout_ms,
          method: "POST",
          headers: {
            Authorization: `Bearer ${activeConfig.api_key}`,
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
          const error = new Error(`Classifier provider returned HTTP ${response.status}.`);
          error.failure_stage = "http_response";
          error.http_status = response.status;
          throw error;
        }
        return JSON.parse(text);
      } finally {
        clearTimeout(timer);
      }
    },
    { actualUsage: json => ({ ...deepSeekCompatibleActualUsage(json), headers_latency_ms: headersLatencyMs }) }
  );
  const choice = json?.choices?.[0];
  if (choice?.finish_reason === "length") {
    const error = new Error(`Classifier response was truncated at ${activeConfig.max_tokens} tokens.`);
    error.finish_reason = choice.finish_reason;
    error.failure_stage = "model_completion";
    throw error;
  }
  const content = choice?.message?.content;
  if (!content) throw new Error("Classifier provider response contained no message content.");
  return extractJsonObject(content);
}

async function applyClassifications(classifications) {
  const client = new pg.Client(postgresClientConfig());
  await client.connect();
  const summary = {
    strategies: 0,
    variants: 0,
    lessons: 0,
    lesson_projections_pending: 0,
    events: 0,
    alpha_cores: 0
  };
  try {
    await client.query("BEGIN");
    for (const row of classifications) {
      const strategyResult = await client.query(
        `UPDATE strategy
         SET strategy_family = $2,
             alpha_signature_json = jsonb_set(COALESCE(alpha_signature_json, '{}'::jsonb), '{family}', to_jsonb($2::text), true),
             updated_at = now()
         WHERE strategy_id = $1
           AND current_status NOT IN ('candidate', 'rejected')
           AND lower(btrim(COALESCE(strategy_family, ''))) <> 'portfolio_ea'`,
        [row.strategy_id, row.strategy_family]
      );
      if (strategyResult.rowCount !== 1) throw new Error(`Strategy scope changed before apply: ${row.strategy_id}`);
      summary.strategies += strategyResult.rowCount;

      const variantResult = await client.query(
        `UPDATE strategy_variant
         SET strategy_family = $2,
             alpha_signature_json = jsonb_set(COALESCE(alpha_signature_json, '{}'::jsonb), '{family}', to_jsonb($2::text), true)
         WHERE strategy_id = $1`,
        [row.strategy_id, row.strategy_family]
      );
      summary.variants += variantResult.rowCount;

      const lessonResult = await client.query(
        `UPDATE lesson
         SET alpha_signature_json = jsonb_set(COALESCE(alpha_signature_json, '{}'::jsonb), '{family}', to_jsonb($2::text), true),
             evidence_json = COALESCE(evidence_json, '{}'::jsonb)
               || jsonb_build_object(
                    'learning_profile',
                    COALESCE(evidence_json->'learning_profile', '{}'::jsonb)
                      || jsonb_build_object('family', $2::text, 'family_reclassified_at', now())
                  )
         WHERE COALESCE(
           strategy_id,
           (SELECT sv.strategy_id FROM strategy_variant sv WHERE sv.variant_id = lesson.variant_id)
         ) = $1
         RETURNING lesson_id, strategy_id, variant_id, text, tags_json, alpha_signature_json,
                   similar_strategy_ids_json, duplicate_alpha_verdict, confidence, evidence_json`,
        [row.strategy_id, row.strategy_family]
      );
      summary.lessons += lessonResult.rowCount;
      const reclassifiedAt = new Date().toISOString();
      const projectionInvalidation = await markLessonProjectionsPending(
        client,
        lessonResult.rows.map((lesson) => ({
          ...lesson,
          derived_evidence: {
            learning_profile: {
              ...(lesson.evidence_json?.learning_profile || {}),
              family: row.strategy_family,
              family_reclassified_at: reclassifiedAt
            }
          }
        }))
      );
      summary.lesson_projections_pending += projectionInvalidation.updated;

      const eventResult = await client.query(
        `INSERT INTO workflow_event (event_id, strategy_id, variant_id, state, status, payload_json)
         VALUES ($1, $2, $3, 'operator.strategy_family_reclassification', 'completed', $4::jsonb)
         ON CONFLICT (event_id) DO NOTHING`,
        [
          `event_${sha256([runId, row.strategy_id, row.strategy_family].join("|")).slice(0, 24)}`,
          row.strategy_id,
          row.variant_id,
          JSON.stringify({
            run_id: runId,
            old_strategy_family: row.old_strategy_family,
            strategy_family: row.strategy_family,
            classifier_provider: modelConfig.provider,
            classifier_model: modelConfig.model,
            confidence: row.confidence,
            rationale: row.rationale,
            source_sha256: row.source_sha256
          })
        ]
      );
      summary.events += eventResult.rowCount;
    }
    summary.alpha_cores = await materializeStrategyAlphaCores(
      client,
      classifications.map((row) => row.strategy_id)
    );
    await client.query("COMMIT");
    return summary;
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    await client.end();
  }
}

async function loadStrategyAlphaCoreRows(client, strategyIds) {
  if (!strategyIds.length) return [];
  const result = await client.query(
    `SELECT *
     FROM (
       SELECT
         'strategy'::text AS record_kind,
         s.strategy_id,
         NULL::text AS variant_id,
         s.strategy_family,
         s.logic_summary,
         s.rule_summary,
         s.backbone_name,
         s.backbone_rules_json,
         s.alpha_signature_json,
         s.alpha_core_policy_version,
         s.alpha_core_hash,
         s.alpha_core_components_json
       FROM strategy s
       WHERE s.strategy_id = ANY($1::text[])

       UNION ALL

       SELECT
         'strategy_variant'::text AS record_kind,
         sv.strategy_id,
         sv.variant_id,
         COALESCE(NULLIF(sv.strategy_family, ''), s.strategy_family) AS strategy_family,
         s.logic_summary,
         COALESCE(NULLIF(sv.alpha_signature_json->>'entry_rule', ''), s.rule_summary) AS rule_summary,
         COALESCE(
           NULLIF(sv.alpha_signature_json->>'backbone', ''),
           NULLIF(sv.backbone_filter_manifest_json->>'backbone_name', ''),
           s.backbone_name
         ) AS backbone_name,
         COALESCE(
           NULLIF(sv.alpha_signature_json->'rules', '{}'::jsonb),
           NULLIF(sv.alpha_signature_json->'backbone_rules', '{}'::jsonb),
           NULLIF(sv.backbone_filter_manifest_json->'backbone_rules', '{}'::jsonb),
           s.backbone_rules_json,
           '{}'::jsonb
         ) AS backbone_rules_json,
         sv.alpha_signature_json,
         sv.alpha_core_policy_version,
         sv.alpha_core_hash,
         sv.alpha_core_components_json
       FROM strategy_variant sv
       JOIN strategy s ON s.strategy_id = sv.strategy_id
       WHERE sv.strategy_id = ANY($1::text[])
     ) catalog
     ORDER BY strategy_id, record_kind, variant_id NULLS FIRST`,
    [strategyIds]
  );
  return result.rows;
}

function expectedAlphaCoreForRow(row) {
  return materializedAlphaCore(row.alpha_signature_json, {
    strategy_family: row.strategy_family,
    backbone_name: row.backbone_name,
    rule_summary: row.rule_summary,
    logic_summary: row.logic_summary,
    backbone_rules_json: row.backbone_rules_json
  });
}

async function materializeStrategyAlphaCores(client, strategyIds) {
  const rows = await loadStrategyAlphaCoreRows(client, strategyIds);
  if (!rows.length) return 0;
  const changes = rows.map((row) => {
    const core = expectedAlphaCoreForRow(row);
    return {
      record_kind: row.record_kind,
      strategy_id: row.strategy_id,
      variant_id: row.variant_id,
      policy_version: core.policy_version,
      core_hash: core.core_hash,
      core_components: core.core_components
    };
  });
  const payload = JSON.stringify(changes);
  const strategies = await client.query(
    `UPDATE strategy s
     SET alpha_core_policy_version = x.policy_version,
         alpha_core_hash = x.core_hash,
         alpha_core_components_json = x.core_components
     FROM jsonb_to_recordset($1::jsonb) AS x(
       record_kind text,
       strategy_id text,
       variant_id text,
       policy_version text,
       core_hash text,
       core_components jsonb
     )
     WHERE x.record_kind = 'strategy'
       AND s.strategy_id = x.strategy_id`,
    [payload]
  );
  const variants = await client.query(
    `UPDATE strategy_variant sv
     SET alpha_core_policy_version = x.policy_version,
         alpha_core_hash = x.core_hash,
         alpha_core_components_json = x.core_components
     FROM jsonb_to_recordset($1::jsonb) AS x(
       record_kind text,
       strategy_id text,
       variant_id text,
       policy_version text,
       core_hash text,
       core_components jsonb
     )
     WHERE x.record_kind = 'strategy_variant'
       AND sv.variant_id = x.variant_id`,
    [payload]
  );
  const updated = strategies.rowCount + variants.rowCount;
  if (updated !== rows.length) {
    throw new Error(`Alpha-core materialization updated ${updated} of ${rows.length} reclassified catalog rows.`);
  }
  return updated;
}

function loadLocalMetadataState(strategyIds) {
  const rows = [];
  const strategyRoot = resolve(localWorkRoot, "strategies");
  for (const strategyId of strategyIds) {
    const strategyDir = resolve(strategyRoot, strategyId);
    assertPathWithin(strategyRoot, strategyDir, `strategy metadata directory for ${strategyId}`);
    if (!existsSync(strategyDir)) continue;
    for (const entry of readdirSync(strategyDir, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue;
      const metadataPath = resolve(strategyDir, entry.name, "metadata.json");
      assertPathWithin(strategyRoot, metadataPath, `strategy metadata for ${strategyId}`);
      if (!existsSync(metadataPath)) continue;
      const metadata = JSON.parse(readFileSync(metadataPath, "utf8"));
      rows.push({
        strategy_id: strategyId,
        variant_id: entry.name,
        metadata_path: metadataPath,
        had_strategy_family: Object.hasOwn(metadata, "strategy_family"),
        strategy_family: metadata.strategy_family ?? null
      });
    }
  }
  return rows;
}

function applyLocalMetadataClassifications(classifications, rollbackRows) {
  const expected = new Map(classifications.map((row) => [row.strategy_id, row.strategy_family]));
  let updated = 0;
  for (const row of rollbackRows) {
    const family = expected.get(row.strategy_id);
    if (!family) throw new Error(`Local metadata rollback row left the classification scope: ${row.strategy_id}.`);
    const metadataPath = resolve(row.metadata_path);
    assertPathWithin(resolve(localWorkRoot, "strategies"), metadataPath, `strategy metadata for ${row.strategy_id}`);
    const metadata = JSON.parse(readFileSync(metadataPath, "utf8"));
    if (metadata.strategy_family === family) continue;
    metadata.strategy_family = family;
    writeJson(metadataPath, metadata);
    updated += 1;
  }
  return { checked: rollbackRows.length, updated };
}

function verifyLocalMetadataClassifications(expected) {
  const rows = loadLocalMetadataState([...expected.keys()]);
  const problems = [];
  for (const row of rows) {
    const family = expected.get(row.strategy_id);
    if (row.strategy_family !== family) {
      problems.push({
        kind: "local_metadata",
        id: row.variant_id,
        strategy_id: row.strategy_id,
        expected: family,
        stored_family: row.strategy_family
      });
    }
  }
  return { checked: rows.length, problems };
}

function assertPathWithin(root, target, label) {
  const rel = relative(resolve(root), resolve(target));
  if (!rel || rel.startsWith("..") || rel.includes(":")) {
    throw new Error(`Refusing unsafe ${label} path: ${target}`);
  }
}

async function loadRollbackState(strategyIds) {
  const client = new pg.Client(postgresClientConfig());
  await client.connect();
  try {
    const strategies = await client.query(
      `SELECT strategy_id, strategy_family, alpha_signature_json
       FROM strategy WHERE strategy_id = ANY($1::text[]) ORDER BY strategy_id`,
      [strategyIds]
    );
    const variants = await client.query(
      `SELECT variant_id, strategy_id, strategy_family, alpha_signature_json
       FROM strategy_variant WHERE strategy_id = ANY($1::text[]) ORDER BY strategy_id, variant_id`,
      [strategyIds]
    );
    const lessons = await client.query(
      `SELECT l.lesson_id,
              COALESCE(l.strategy_id, sv.strategy_id) AS strategy_id,
              l.alpha_signature_json,
              l.evidence_json
       FROM lesson l
       LEFT JOIN strategy_variant sv ON sv.variant_id = l.variant_id
       WHERE COALESCE(l.strategy_id, sv.strategy_id) = ANY($1::text[])
       ORDER BY COALESCE(l.strategy_id, sv.strategy_id), l.lesson_id`,
      [strategyIds]
    );
    return {
      strategies: strategies.rows,
      variants: variants.rows,
      lessons: lessons.rows,
      local_metadata: loadLocalMetadataState(strategyIds)
    };
  } finally {
    await client.end();
  }
}

async function verifyAppliedClassifications(classifications) {
  const expected = new Map(classifications.map((row) => [row.strategy_id, row.strategy_family]));
  const strategyIds = [...expected.keys()];
  const client = new pg.Client(postgresClientConfig());
  await client.connect();
  try {
    const strategies = await client.query(
      `SELECT strategy_id, strategy_family, alpha_signature_json->>'family' AS alpha_family
       FROM strategy WHERE strategy_id = ANY($1::text[])`,
      [strategyIds]
    );
    const variants = await client.query(
      `SELECT variant_id, strategy_id, strategy_family, alpha_signature_json->>'family' AS alpha_family
       FROM strategy_variant WHERE strategy_id = ANY($1::text[])`,
      [strategyIds]
    );
    const lessons = await client.query(
      `SELECT l.lesson_id,
              COALESCE(l.strategy_id, sv.strategy_id) AS strategy_id,
              l.alpha_signature_json->>'family' AS alpha_family,
              l.evidence_json->'learning_profile'->>'family' AS profile_family
       FROM lesson l
       LEFT JOIN strategy_variant sv ON sv.variant_id = l.variant_id
       WHERE COALESCE(l.strategy_id, sv.strategy_id) = ANY($1::text[])`,
      [strategyIds]
    );
    const alphaCoreRows = await loadStrategyAlphaCoreRows(client, strategyIds);
    const problems = [];
    const seenStrategies = new Set();
    for (const row of strategies.rows) {
      seenStrategies.add(row.strategy_id);
      const family = expected.get(row.strategy_id);
      if (row.strategy_family !== family || row.alpha_family !== family) {
        problems.push({ kind: "strategy", id: row.strategy_id, expected: family, stored_family: row.strategy_family, alpha_family: row.alpha_family });
      }
    }
    for (const strategyId of strategyIds) {
      if (!seenStrategies.has(strategyId)) problems.push({ kind: "strategy_missing", id: strategyId });
    }
    for (const row of variants.rows) {
      const family = expected.get(row.strategy_id);
      if (row.strategy_family !== family || row.alpha_family !== family) {
        problems.push({ kind: "variant", id: row.variant_id, strategy_id: row.strategy_id, expected: family, stored_family: row.strategy_family, alpha_family: row.alpha_family });
      }
    }
    for (const row of lessons.rows) {
      const family = expected.get(row.strategy_id);
      if (row.alpha_family !== family || row.profile_family !== family) {
        problems.push({ kind: "lesson", id: row.lesson_id, strategy_id: row.strategy_id, expected: family, alpha_family: row.alpha_family, profile_family: row.profile_family });
      }
    }
    for (const row of alphaCoreRows) {
      const expectedCore = expectedAlphaCoreForRow(row);
      if (row.alpha_core_policy_version !== alphaCorePolicyVersion
        || row.alpha_core_hash !== expectedCore.core_hash
        || stableJson(row.alpha_core_components_json) !== stableJson(expectedCore.core_components)) {
        problems.push({
          kind: "alpha_core",
          id: row.variant_id || row.strategy_id,
          strategy_id: row.strategy_id,
          record_kind: row.record_kind,
          expected_policy_version: alphaCorePolicyVersion,
          stored_policy_version: row.alpha_core_policy_version,
          expected_hash: expectedCore.core_hash,
          stored_hash: row.alpha_core_hash
        });
      }
    }
    const localMetadata = verifyLocalMetadataClassifications(expected);
    problems.push(...localMetadata.problems);
    return {
      ok: problems.length === 0,
      strategies: strategies.rowCount,
      variants: variants.rowCount,
      lessons: lessons.rowCount,
      alpha_cores: alphaCoreRows.length,
      local_metadata: localMetadata.checked,
      problems: problems.slice(0, 100)
    };
  } finally {
    await client.end();
  }
}

async function downloadTextFromCosUri(uri) {
  const key = cosKeyFromUri(uri);
  if (!key) throw new Error(`Invalid COS URI: ${uri}`);
  const config = cosConfig();
  const cos = new COS({ SecretId: config.secretId, SecretKey: config.secretKey });
  const data = await new Promise((resolveDownload, rejectDownload) => {
    cos.getObject({ Bucket: config.bucket, Region: config.region, Key: key }, (error, result) => {
      if (error) rejectDownload(error);
      else resolveDownload(result);
    });
  });
  return Buffer.isBuffer(data.Body) ? data.Body.toString("utf8") : String(data.Body || "");
}

function cosConfig() {
  const required = ["TENCENTCLOUD_SECRET_ID", "TENCENTCLOUD_SECRET_KEY", "TENCENT_COS_BUCKET", "TENCENT_COS_REGION"];
  const missing = required.filter((key) => !process.env[key]);
  if (missing.length) throw new Error(`Missing Tencent COS configuration: ${missing.join(", ")}`);
  return {
    secretId: process.env.TENCENTCLOUD_SECRET_ID,
    secretKey: process.env.TENCENTCLOUD_SECRET_KEY,
    bucket: normalizeCosBucket(process.env.TENCENT_COS_BUCKET),
    region: process.env.TENCENT_COS_REGION
  };
}

function cosKeyFromUri(uri) {
  const value = String(uri || "").trim();
  if (!value.startsWith("cos://")) return "";
  const withoutScheme = value.slice("cos://".length);
  const slash = withoutScheme.indexOf("/");
  if (slash < 0) return "";
  return decodeURIComponent(withoutScheme.slice(slash + 1));
}

function normalizeCosBucket(value) {
  try { return new URL(value).hostname.split(".")[0]; }
  catch { return String(value || ""); }
}

async function mapWithConcurrency(values, concurrency, mapper) {
  const results = new Array(values.length);
  let next = 0;
  async function worker() {
    while (true) {
      const index = next;
      next += 1;
      if (index >= values.length) return;
      results[index] = await mapper(values[index], index);
    }
  }
  await Promise.all(Array.from({ length: Math.min(concurrency, values.length) }, () => worker()));
  return results;
}

function requireEnvironment({ requireModel = true } = {}) {
  const missing = ["POSTGRES_DSN"].filter((key) => !process.env[key]);
  if (requireModel && !modelConfig.api_key) {
    missing.push(modelConfig.provider === "novita"
      ? "NOVITA_API_KEY"
      : modelConfig.provider === "deepinfra"
      ? "DEEPINFRA_API_KEY"
      : "DEEPSEEK_API_KEY/OPENAI_API_KEY");
  }
  if (missing.length) throw new Error(`Missing required configuration: ${missing.join(", ")}`);
}

function postgresClientConfig() {
  const dsn = String(process.env.POSTGRES_DSN || "");
  if (/^postgres(?:ql)?:\/\//i.test(dsn)) {
    return { connectionString: dsn, ssl: sslConfig(dsn), connectionTimeoutMillis: 10000 };
  }
  const body = dsn.replace(/^pgsql:\/\//i, "").replace(/^pgsql:/i, "").replace(/^postgres(?:ql)?:/i, "");
  const values = Object.fromEntries(body.split(";").map((part) => part.trim()).filter(Boolean).map((part) => {
    const index = part.indexOf("=");
    return index < 0 ? null : [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
  }).filter(Boolean));
  return {
    host: values.host,
    port: values.port ? Number(values.port) : 5432,
    database: values.dbname || values.database,
    user: values.user || values.username,
    password: values.password,
    ssl: /^(require|verify-ca|verify-full|true)$/i.test(values.sslmode || values.ssl || "") ? { rejectUnauthorized: false } : undefined,
    connectionTimeoutMillis: 10000
  };
}

function sslConfig(dsn) {
  return /sslmode=(require|verify-ca|verify-full)/i.test(dsn) || /ssl=true/i.test(dsn)
    ? { rejectUnauthorized: false }
    : undefined;
}

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const index = trimmed.indexOf("=");
    if (index < 0) continue;
    const key = trimmed.slice(0, index).trim();
    let value = trimmed.slice(index + 1).trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) value = value.slice(1, -1);
    if (key && process.env[key] === undefined) process.env[key] = value;
  }
}

function parseArgs(values) {
  const result = {};
  for (const value of values) {
    if (value === "--apply") result.apply = true;
    else if (value.startsWith("--concurrency=")) result.concurrency = Number(value.slice("--concurrency=".length));
    else if (value.startsWith("--report-root=")) result.reportRoot = value.slice("--report-root=".length);
    else if (value.startsWith("--from-report=")) result.fromReport = value.slice("--from-report=".length);
  }
  return result;
}

function writeJson(path, value) {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

function intEnv(key, fallback) {
  const value = Number(process.env[key]);
  return Number.isFinite(value) ? Math.trunc(value) : fallback;
}

function numberEnv(key, fallback) {
  const value = Number(process.env[key]);
  return Number.isFinite(value) ? value : fallback;
}

function comparable(value) {
  return String(value || "").trim().toLowerCase().replace(/[_-]+/g, " ").replace(/\s+/g, " ");
}

function stableJson(value) {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  if (value && typeof value === "object") {
    return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${stableJson(value[key])}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

function utcStamp() {
  return new Date().toISOString().replace(/[-:TZ.]/g, "").slice(0, 14);
}

function sha256(value) {
  return createHash("sha256").update(String(value)).digest("hex");
}

function sanitizeError(error) {
  if (error?.name === "AbortError") return `Classifier request timed out after ${modelConfig.timeout_ms}ms.`;
  return error instanceof Error ? error.message : String(error);
}
