import { createHash } from "node:crypto";
import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createBudgetManager } from "../../openclaw/plugins/tiro-tools/budget.mjs";
import {
  deepSeekChatCompletionsUrl,
  deepSeekProviderConfig,
  deepSeekRedactionValues,
  deepSeekRequestMaxTokens,
  deepSeekThinkingRequestFields
} from "../../services/deepseek_provider.mjs";
import { deepSeekCompatibleActualUsage } from "../../services/model_usage.mjs";
import { cleanupSmokeResidue } from "./smoke_cleanup_helper.mjs";
import { modelRouteForPurpose, modelRoutingPolicy } from "../../services/model_routing_policy.mjs";

const require = createRequire(import.meta.url);
const COS = require("cos-nodejs-sdk-v5");

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
process.on("exit", () => cleanupSmokeResidue(workspaceRoot));
loadDotEnv(join(workspaceRoot, ".env"));
const budget = createBudgetManager({ localWorkRoot: join(workspaceRoot, "local_work"), env: process.env });

const now = new Date().toISOString().replace(/[:.]/g, "-");
const smokeText = `Tiro provider smoke ${now}`;

const checks = [];
let embeddingVector = null;

await checked("deepseek.route_config", [], async () => {
  const policy = modelRoutingPolicy(process.env);
  const importantRoute = modelRouteForPurpose(policy, "mql5_semantic_review", "reasoning");
  const routineRoute = modelRouteForPurpose(policy, "candidate_idea_generation", "routine");
  const reasoning = routeConfig(importantRoute.primary, importantRoute.model_role);
  const routine = routeConfig(routineRoute.primary, routineRoute.model_role);
  const fallback = importantRoute.fallback ? routeConfig(importantRoute.fallback, importantRoute.model_role) : null;
  return {
    provider: reasoning.provider,
    mode: policy.mode,
    important: routeSummary(reasoning),
    important_fallback: fallback ? routeSummary(fallback) : null,
    routine: routeSummary(routine)
  };
});

const smokePolicy = modelRoutingPolicy(process.env);
const smokeRoute = modelRouteForPurpose(smokePolicy, "provider_smoke", "routine");
const deepSeekSmokeConfig = process.env.DEEPSEEK_SMOKE_MODEL
  ? deepSeekProviderConfig(process.env, {
    provider: process.env.DEEPSEEK_SMOKE_PROVIDER,
    modelRole: process.env.DEEPSEEK_SMOKE_MODEL_ROLE || "routine",
    model: process.env.DEEPSEEK_SMOKE_MODEL
  })
  : routeConfig(smokeRoute.primary, smokeRoute.model_role);
const deepSeekSmokeThinkingEffort = process.env.DEEPSEEK_SMOKE_THINKING_EFFORT || "none";
const deepSeekSmokeMaxTokens = deepSeekRequestMaxTokens(
  deepSeekSmokeConfig, deepSeekSmokeThinkingEffort === "none" ? 64 : 1024
);

function routeConfig(route, modelRole) {
  return deepSeekProviderConfig(process.env, {
    provider: route?.provider,
    modelRole,
    model: route?.model,
    useProviderModelOverride: false
  });
}

await checked("deepseek.chat", [() => deepSeekSmokeConfig.api_key ? null : `${deepSeekSmokeConfig.provider.toUpperCase()} API key`], async () => {
  const model = deepSeekSmokeConfig.model;
  const body = JSON.stringify({
    model,
    messages: [
      { role: "system", content: "Return strict JSON only." },
      { role: "user", content: "Return exactly this JSON object: {\"ok\":true}" }
    ],
    max_tokens: deepSeekSmokeMaxTokens,
    temperature: 0,
    response_format: deepSeekSmokeConfig.provider === "deepinfra"
      ? {
          type: "json_schema",
          json_schema: {
            name: "provider_smoke",
            strict: true,
            schema: {
              type: "object",
              properties: { ok: { type: "boolean" } },
              required: ["ok"],
              additionalProperties: false
            }
          }
        }
      : { type: "json_object" },
    ...deepSeekThinkingRequestFields(deepSeekSmokeConfig.provider, deepSeekSmokeThinkingEffort)
  });
  const json = await budget.guard(
    {
      provider: "deepseek",
      service: "chat",
      operation: "smoke",
      usage: {
        request_units: 1,
        input_chars: body.length,
        max_output_tokens: deepSeekSmokeMaxTokens
      },
      metadata: {
        model,
        model_role: deepSeekSmokeConfig.model_role,
        provider: deepSeekSmokeConfig.provider,
        route_provider: deepSeekSmokeConfig.provider,
        requested_model: deepSeekSmokeConfig.requested_model,
        thinking_effort: deepSeekSmokeThinkingEffort,
        base_url: deepSeekSmokeConfig.base_url
      }
    },
    () => fetchJson(deepSeekChatCompletionsUrl(deepSeekSmokeConfig.base_url), {
      method: "POST",
      headers: {
        "Authorization": `Bearer ${deepSeekSmokeConfig.api_key}`,
        "Content-Type": "application/json"
      },
      body
    }),
    {
      actualUsage: deepSeekCompatibleActualUsage
    }
  );
  const content = json.choices?.[0]?.message?.content || "";
  const parsedContent = JSON.parse(content);
  if (parsedContent?.ok !== true) {
    throw new Error(`Unexpected DeepSeek smoke JSON content: ${content.slice(0, 120)}`);
  }
  return {
    provider: deepSeekSmokeConfig.provider,
    base_url: deepSeekSmokeConfig.base_url,
    model_role: deepSeekSmokeConfig.model_role,
    pricing_period: deepSeekSmokeConfig.pricing_period,
    requested_model: deepSeekSmokeConfig.requested_model,
    model: json.model || null,
    requested_max_tokens: deepSeekSmokeMaxTokens,
    thinking_effort: deepSeekSmokeThinkingEffort,
    choice_count: Array.isArray(json.choices) ? json.choices.length : 0,
    response_present: Boolean(content),
    json_content_ok: true
  };
});

if (providerSmokeOnly("deepseek")) {
  finishAndExit();
}

await checked("unifuncs.search", ["UNIFUNCS_API_KEY"], async () => {
  const baseUrl = trimTrailingSlash(process.env.UNIFUNCS_BASE_URL || "https://api.unifuncs.com");
  const configuredPath = process.env.UNIFUNCS_SEARCH_PATH;
  const candidates = configuredPath
    ? [configuredPath]
    : [
        "/api/web-search/search",
        "/api/web_search/search",
        "/v1/web-search/search",
        "/v1/search",
        "/search"
      ];
  const attempts = [];
  for (const path of candidates) {
    const url = new URL(`${baseUrl}${path.startsWith("/") ? path : `/${path}`}`);
    url.searchParams.set("query", "MQL5 Expert Advisor backtest");
    url.searchParams.set("q", "MQL5 Expert Advisor backtest");
    url.searchParams.set("limit", "1");
    const result = await budget.guard(
      {
        provider: "unifuncs",
        service: "web_search",
        operation: "smoke_search",
        usage: {
          request_units: 1,
          query_chars: "MQL5 Expert Advisor backtest".length,
          limit: 1
        },
        metadata: {
          endpoint_path_sha256: sha256(path).slice(0, 16)
        }
      },
      () => fetchMaybeJson(url, {
        method: "GET",
        headers: {
          "Authorization": `Bearer ${process.env.UNIFUNCS_API_KEY}`,
          "Accept": "application/json"
        }
      })
    );
    attempts.push({ path, status: result.status, ok: result.ok, content_type: result.contentType });
    if (result.ok) {
      return {
        endpoint_path: path,
        status: result.status,
        result_shape: shapeOf(result.body),
        text_sha256: sha256(JSON.stringify(result.body)).slice(0, 16)
      };
    }
  }
  const summary = attempts.map((item) => `${item.path}:${item.status}`).join(", ");
  throw new Error(`No UniFuncs search endpoint accepted request (${summary})`);
});

await checked("cloudflare.workers_ai.embedding", ["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"], async () => {
  const accountId = process.env.CLOUDFLARE_ACCOUNT_ID;
  const model = process.env.CLOUDFLARE_EMBEDDING_MODEL || "@cf/baai/bge-m3";
  const json = await budget.guard(
    {
      provider: "cloudflare",
      service: "workers_ai",
      operation: "embedding",
      usage: {
        request_units: 1,
        text_chars: smokeText.length
      },
      metadata: {
        model,
        text_sha256: sha256(smokeText).slice(0, 16)
      }
    },
    () => fetchJson(`https://api.cloudflare.com/client/v4/accounts/${accountId}/ai/run/${model}`, {
      method: "POST",
      headers: {
        "Authorization": `Bearer ${process.env.CLOUDFLARE_API_TOKEN}`,
        "Content-Type": "application/json"
      },
      body: JSON.stringify({ text: [smokeText] })
    })
  );
  embeddingVector = extractEmbeddingVector(json);
  return {
    success: Boolean(json.success),
    vector_dimensions: embeddingVector.length,
    result_shape: shapeOf(json.result)
  };
});

await checked("cloudflare.vectorize", ["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_VECTORIZE_INDEX"], async () => {
  if (!embeddingVector?.length) {
    throw new Error("Embedding vector unavailable; Workers AI check must pass first");
  }
  const accountId = process.env.CLOUDFLARE_ACCOUNT_ID;
  const indexName = process.env.CLOUDFLARE_VECTORIZE_INDEX;
  const ensureIndex = await ensureVectorizeIndex(accountId, indexName, embeddingVector.length);
  const vectorId = `smoke-${sha256(smokeText).slice(0, 24)}`;
  const vector = {
    id: vectorId,
    values: embeddingVector,
    metadata: {
      source: "provider_smoke",
      created_at: now,
      text_sha256: sha256(smokeText)
    }
  };
  const upsertBody = `${JSON.stringify(vector)}\n`;
  const upsert = await budget.guard(
    {
      provider: "cloudflare",
      service: "vectorize",
      operation: "upsert",
      usage: {
        request_units: 1,
        vector_count: 1,
        dimensions: embeddingVector.length,
        body_bytes: Buffer.byteLength(upsertBody)
      },
      metadata: {
        index: indexName,
        vector_id_sha256: sha256(vectorId).slice(0, 16)
      }
    },
    () => fetchJson(
      `https://api.cloudflare.com/client/v4/accounts/${accountId}/vectorize/v2/indexes/${indexName}/upsert?unparsable-behavior=error`,
      {
        method: "POST",
        headers: {
          "Authorization": `Bearer ${process.env.CLOUDFLARE_API_TOKEN}`,
          "Content-Type": "application/x-ndjson"
        },
        body: upsertBody
      }
    )
  );
  const query = await budget.guard(
    {
      provider: "cloudflare",
      service: "vectorize",
      operation: "query",
      usage: {
        request_units: 1,
        dimensions: embeddingVector.length,
        top_k: 1
      },
      metadata: {
        index: indexName,
        top_k: 1
      }
    },
    () => fetchJson(
      `https://api.cloudflare.com/client/v4/accounts/${accountId}/vectorize/v2/indexes/${indexName}/query`,
      {
        method: "POST",
        headers: {
          "Authorization": `Bearer ${process.env.CLOUDFLARE_API_TOKEN}`,
          "Content-Type": "application/json"
        },
        body: JSON.stringify({
          vector: embeddingVector,
          topK: 1,
          returnMetadata: "all"
        })
      }
    )
  );
  const deleted = await deleteVectorizeIds(accountId, indexName, [vectorId]);
  return {
    index_created: ensureIndex.created,
    index_exists: ensureIndex.exists,
    upsert_success: Boolean(upsert.success),
    mutation_id_present: Boolean(upsert.result?.mutationId),
    query_success: Boolean(query.success),
    match_count: query.result?.count ?? query.result?.matches?.length ?? 0,
    vector_id: vectorId,
    smoke_vector_deleted: deleted
  };
});

await checked("tencent.cos.put_object", ["TENCENTCLOUD_SECRET_ID", "TENCENTCLOUD_SECRET_KEY", "TENCENT_COS_BUCKET", "TENCENT_COS_REGION"], async () => {
  const bucket = normalizeCosBucket(process.env.TENCENT_COS_BUCKET);
  const region = process.env.TENCENT_COS_REGION;
  const key = `smoke/provider-smoke-${now}.txt`;
  const cos = new COS({
    SecretId: process.env.TENCENTCLOUD_SECRET_ID,
    SecretKey: process.env.TENCENTCLOUD_SECRET_KEY
  });
  const result = await new Promise((resolvePromise, reject) => {
    cos.putObject(
      {
        Bucket: bucket,
        Region: region,
        Key: key,
        Body: Buffer.from(smokeText, "utf8"),
        ContentType: "text/plain; charset=utf-8"
      },
      (error, data) => (error ? reject(error) : resolvePromise(data))
    );
  });
  return {
    bucket,
    region,
    key,
    status_code: result.statusCode || result.status || null,
    request_id_present: Boolean(result.headers?.["x-cos-request-id"] || result.RequestId),
    etag_present: Boolean(result.ETag || result.ETag)
  };
});

finishAndExit();

async function checked(name, requiredEnv, fn) {
  const missing = requiredEnv
    .map((key) => typeof key === "function" ? key() : (!process.env[key] ? key : null))
    .filter(Boolean);
  if (missing.length > 0) {
    checks.push({ name, ok: false, skipped: true, missing_env: missing });
    return;
  }
  const startedAt = Date.now();
  try {
    const data = await fn();
    checks.push({ name, ok: true, duration_ms: Date.now() - startedAt, data });
  } catch (error) {
    checks.push({
      name,
      ok: false,
      duration_ms: Date.now() - startedAt,
      error: sanitizeError(error)
    });
  }
}

function providerSmokeOnly(provider) {
  const only = String(process.env.TIRO_PROVIDER_SMOKE_ONLY || "").trim().toLowerCase();
  return only && only !== "all" && only === provider;
}

function finishAndExit() {
  const ok = checks.every((check) => check.ok || check.skipped);
  console.log(JSON.stringify({ ok, checks, budget: budget.status() }, null, 2));
  process.exitCode = ok ? 0 : 1;
  process.exit();
}

async function fetchJson(url, init) {
  const result = await fetchMaybeJson(url, init);
  if (!result.ok) {
    throw new Error(`HTTP ${result.status}: ${result.preview}`);
  }
  return result.body;
}

async function fetchMaybeJson(url, init) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 30000);
  try {
    const response = await fetch(url, { ...init, signal: controller.signal });
    const text = await response.text();
    const contentType = response.headers.get("content-type") || "";
    let body = null;
    if (contentType.includes("json") || looksJson(text)) {
      try {
        body = JSON.parse(text);
      } catch {
        body = null;
      }
    }
    return {
      ok: response.ok,
      status: response.status,
      contentType,
      body,
      preview: redactPreview(body ? JSON.stringify(body) : text)
    };
  } finally {
    clearTimeout(timeout);
  }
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
    throw new Error(`No numeric embedding vector found in result shape ${shapeOf(json)}`);
  }
  return vector;
}

async function ensureVectorizeIndex(accountId, indexName, dimensions) {
  const indexUrl = `https://api.cloudflare.com/client/v4/accounts/${accountId}/vectorize/v2/indexes/${indexName}`;
  const current = await budget.guard(
    {
      provider: "cloudflare",
      service: "vectorize",
      operation: "index.lookup",
      usage: {
        request_units: 1,
        dimensions
      },
      metadata: {
        index: indexName
      }
    },
    () => fetchMaybeJson(indexUrl, {
      method: "GET",
      headers: {
        "Authorization": `Bearer ${process.env.CLOUDFLARE_API_TOKEN}`,
        "Accept": "application/json"
      }
    })
  );
  if (current.ok) {
    return { exists: true, created: false };
  }
  const missing = current.status === 404 || current.preview.includes("index was not found");
  if (!missing) {
    throw new Error(`Vectorize index lookup failed HTTP ${current.status}: ${current.preview}`);
  }
  const created = await budget.guard(
    {
      provider: "cloudflare",
      service: "vectorize",
      operation: "index.create",
      usage: {
        request_units: 1,
        dimensions
      },
      metadata: {
        index: indexName
      }
    },
    () => fetchJson(`https://api.cloudflare.com/client/v4/accounts/${accountId}/vectorize/v2/indexes`, {
      method: "POST",
      headers: {
        "Authorization": `Bearer ${process.env.CLOUDFLARE_API_TOKEN}`,
        "Content-Type": "application/json"
      },
      body: JSON.stringify({
        name: indexName,
        description: "Tiro strategy semantic memory",
        config: {
          dimensions,
          metric: "cosine"
        }
      })
    })
  );
  if (!created.success) {
    throw new Error(`Vectorize index creation failed: ${JSON.stringify(created.errors || created)}`);
  }
  await sleep(3000);
  return { exists: true, created: true };
}

async function deleteVectorizeIds(accountId, indexName, ids) {
  if (!ids.length) return false;
  try {
    const deleted = await fetchJson(
      `https://api.cloudflare.com/client/v4/accounts/${accountId}/vectorize/v2/indexes/${indexName}/delete_by_ids`,
      {
        method: "POST",
        headers: {
          "Authorization": `Bearer ${process.env.CLOUDFLARE_API_TOKEN}`,
          "Content-Type": "application/json"
        },
        body: JSON.stringify({ ids })
      }
    );
    return Boolean(deleted.success);
  } catch {
    return false;
  }
}

function normalizeCosBucket(value) {
  try {
    const url = new URL(value);
    return url.hostname.split(".")[0];
  } catch {
    return value;
  }
}

function loadDotEnv(path) {
  try {
    const { readFileSync } = require("node:fs");
    const text = readFileSync(path, "utf8");
    for (const line of text.split(/\r?\n/)) {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith("#") || !trimmed.includes("=")) continue;
      const index = trimmed.indexOf("=");
      const key = trimmed.slice(0, index).trim();
      let value = trimmed.slice(index + 1).trim();
      if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
        value = value.slice(1, -1);
      }
      if (key && !Object.prototype.hasOwnProperty.call(process.env, key)) {
        process.env[key] = value;
      }
    }
  } catch {
    // Missing .env is reported by individual checks.
  }
}

function sanitizeError(error) {
  const code = error?.code || error?.name || "Error";
  const message = redactPreview(String(error?.message || error));
  return { code, message };
}

function redactPreview(text) {
  let redacted = String(text);
  for (const value of deepSeekRedactionValues(process.env)) {
    redacted = redacted.replaceAll(value, "[redacted]");
  }
  return redacted
    .replaceAll(process.env.UNIFUNCS_API_KEY || "\0", "[redacted]")
    .replaceAll(process.env.CLOUDFLARE_API_TOKEN || "\0", "[redacted]")
    .replaceAll(process.env.TENCENTCLOUD_SECRET_ID || "\0", "[redacted]")
    .replaceAll(process.env.TENCENTCLOUD_SECRET_KEY || "\0", "[redacted]")
    .slice(0, 500);
}

function shapeOf(value) {
  if (Array.isArray(value)) return `array(${value.length})`;
  if (value && typeof value === "object") return `object(${Object.keys(value).slice(0, 8).join(",")})`;
  return typeof value;
}

function looksJson(text) {
  const trimmed = text.trim();
  return trimmed.startsWith("{") || trimmed.startsWith("[");
}

function trimTrailingSlash(value) {
  return value.replace(/\/+$/, "");
}

function routeSummary(config) {
  return {
    route_provider: config.provider,
    model_role: config.model_role,
    pricing_period: config.pricing_period,
    requested_model: config.requested_model,
    model: config.model,
    base_url: config.base_url
  };
}

function sha256(value) {
  return createHash("sha256").update(value).digest("hex");
}

function sleep(ms) {
  return new Promise((resolvePromise) => setTimeout(resolvePromise, ms));
}
