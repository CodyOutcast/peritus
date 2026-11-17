import { createRequire } from "node:module";
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import pg from "pg";

const require = createRequire(import.meta.url);
const workspaceRoot = resolve(process.env.TIRO_WORKSPACE_ROOT || process.cwd());
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));

const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
const apply = process.argv.includes("--apply");
const quiet = process.argv.includes("--quiet");
const includeCos = !process.argv.includes("--no-cos");

const result = {
  ok: true,
  dry_run: !apply,
  database: null,
  cos: null,
  vectorize: null,
  local_work: null,
  budget_ledgers: null
};

try {
  const db = await cleanupDatabase();
  result.database = db.summary;
  result.cos = await cleanupCos(db.cos_uris);
  result.vectorize = await cleanupVectorize(db.vectorize_ids);
  result.local_work = cleanupLocalWork();
  result.budget_ledgers = cleanupBudgetLedgers();
  const cleanupErrors = [result.cos, result.vectorize, result.local_work]
    .flatMap((section) => Array.isArray(section?.errors) ? section.errors : []);
  if (cleanupErrors.length > 0) {
    result.ok = false;
    result.error = {
      message: "Smoke cleanup left provider or local residue.",
      cleanup_errors: cleanupErrors
    };
    process.exitCode = 1;
  }
} catch (error) {
  result.ok = false;
  result.error = serializeError(error);
  process.exitCode = 1;
}

if (!quiet || !result.ok) {
  console.log(JSON.stringify(result, null, 2));
}

async function cleanupDatabase() {
  if (!process.env.POSTGRES_DSN) {
    return { summary: { configured: false, skipped: true }, cos_uris: [] };
  }

  const client = new pg.Client(postgresClientConfig());
  await client.connect();
  try {
    await client.query("BEGIN");
    await createSmokeTempTables(client);
    const cosRows = await client.query(`
      SELECT DISTINCT uri
      FROM (
        SELECT uri
        FROM artifact
        WHERE uri LIKE 'cos://%'
          AND (
            COALESCE(strategy_id, '') IN (SELECT strategy_id FROM smoke_strategy_ids)
            OR COALESCE(variant_id, '') IN (SELECT variant_id FROM smoke_variant_ids)
            OR COALESCE(run_id, '') IN (SELECT run_id FROM smoke_run_ids)
            OR uri ILIKE '%SMOKE_%'
            OR uri ILIKE '%/smoke/%'
            OR uri ILIKE '%provider-smoke%'
          )
        UNION ALL
        SELECT evidence_json->>'cos_uri' AS uri
        FROM lesson
        WHERE COALESCE(evidence_json->>'cos_uri', '') LIKE 'cos://%'
          AND (
            lesson_id ILIKE '%smoke%'
            OR text ILIKE '%smoke%'
            OR tags_json::text ILIKE '%smoke%'
            OR evidence_json::text ILIKE '%smoke%'
          )
      ) smoke_cos
      WHERE uri IS NOT NULL
      ORDER BY uri
    `);

    const vectorizeRows = await client.query(`
      SELECT DISTINCT vectorize_id
      FROM lesson
      WHERE vectorize_id IS NOT NULL
        AND (lesson_id ILIKE '%smoke%' OR text ILIKE '%smoke%' OR tags_json::text ILIKE '%smoke%' OR evidence_json::text ILIKE '%smoke%')
    `);
    const before = await databaseMarkerCounts(client);
    const deleted = apply ? await deleteSmokeRows(client) : {};
    const after = apply ? await databaseMarkerCounts(client) : before;

    if (apply) {
      await client.query("COMMIT");
    } else {
      await client.query("ROLLBACK");
    }

    return {
      summary: {
        configured: true,
        applied: apply,
        before,
        deleted,
        after
      },
      cos_uris: cosRows.rows.map((row) => row.uri).filter(Boolean),
      vectorize_ids: vectorizeRows.rows.map((row) => row.vectorize_id).filter(Boolean)
    };
  } catch (error) {
    await client.query("ROLLBACK").catch(() => {});
    throw error;
  } finally {
    await client.end();
  }
}

async function createSmokeTempTables(client) {
  await client.query(`
    CREATE TEMP TABLE smoke_strategy_ids ON COMMIT DROP AS
    SELECT strategy_id
    FROM strategy
    WHERE strategy_id LIKE 'SMOKE\\_%' ESCAPE '\\'
       OR name ILIKE 'SMOKE\\_%' ESCAPE '\\'
       OR name ILIKE '%smoke strategy%'
  `);
  await client.query(`
    CREATE TEMP TABLE smoke_variant_ids ON COMMIT DROP AS
    SELECT variant_id
    FROM strategy_variant
    WHERE strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids)
       OR variant_id LIKE 'SMOKE\\_%' ESCAPE '\\'
       OR strategy_name ILIKE 'SMOKE\\_%' ESCAPE '\\'
  `);
  await client.query(`
    CREATE TEMP TABLE smoke_run_ids ON COMMIT DROP AS
    SELECT run_id
    FROM run
    WHERE strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids)
       OR variant_id IN (SELECT variant_id FROM smoke_variant_ids)
       OR run_id LIKE 'SMOKE\\_%' ESCAPE '\\'
       OR run_id ILIKE 'smoke\\_%' ESCAPE '\\'
       OR run_id IN ('fixture_simple_report', 'fixture_simple_optimization', 'fixture_trait_sheet', 'smoke_template_run')
  `);
  await client.query(`
    CREATE TEMP TABLE smoke_refresh_ids ON COMMIT DROP AS
    SELECT DISTINCT refresh_id
    FROM substitution_recommendation
    WHERE refresh_id LIKE 'SMOKE\\_%' ESCAPE '\\'
       OR reason ILIKE '%smoke%'
       OR evidence_json::text ILIKE '%smoke%'
    UNION
    SELECT DISTINCT run_id
    FROM artifact
    WHERE COALESCE(run_id, '') LIKE 'SMOKE\\_%' ESCAPE '\\'
  `);
  await client.query(`
    CREATE TEMP TABLE smoke_source_ids ON COMMIT DROP AS
    SELECT source_id
    FROM research_source
    WHERE query ILIKE '%smoke%'
       OR request_id ILIKE '%smoke%'
       OR metadata_json::text ILIKE '%smoke%'
  `);
}

async function databaseMarkerCounts(client) {
  const queries = {
    strategy: "SELECT count(*)::int AS count FROM strategy WHERE strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids)",
    strategy_variant: "SELECT count(*)::int AS count FROM strategy_variant WHERE variant_id IN (SELECT variant_id FROM smoke_variant_ids)",
    run: "SELECT count(*)::int AS count FROM run WHERE run_id IN (SELECT run_id FROM smoke_run_ids)",
    artifact: `
      SELECT count(*)::int AS count
      FROM artifact
      WHERE COALESCE(strategy_id, '') IN (SELECT strategy_id FROM smoke_strategy_ids)
         OR COALESCE(variant_id, '') IN (SELECT variant_id FROM smoke_variant_ids)
         OR COALESCE(run_id, '') IN (SELECT run_id FROM smoke_run_ids)
         OR uri ILIKE '%SMOKE_%'
         OR uri ILIKE '%/smoke/%'
         OR uri ILIKE '%provider-smoke%'
    `,
    workflow_event: `
      SELECT count(*)::int AS count
      FROM workflow_event
      WHERE COALESCE(strategy_id, '') IN (SELECT strategy_id FROM smoke_strategy_ids)
         OR COALESCE(variant_id, '') IN (SELECT variant_id FROM smoke_variant_ids)
         OR event_id LIKE 'SMOKE-%'
         OR event_id LIKE 'SMOKE\\_%' ESCAPE '\\'
         OR state ILIKE '%smoke%'
         OR payload_json::text ILIKE '%SMOKE_%'
         OR payload_json::text ILIKE '%smoke%'
    `,
    metric_snapshot: "SELECT count(*)::int AS count FROM metric_snapshot WHERE run_id IN (SELECT run_id FROM smoke_run_ids) OR strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR variant_id IN (SELECT variant_id FROM smoke_variant_ids)",
    trade: "SELECT count(*)::int AS count FROM trade WHERE run_id IN (SELECT run_id FROM smoke_run_ids) OR strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids)",
    trait_sheet: "SELECT count(*)::int AS count FROM trait_sheet WHERE run_id IN (SELECT run_id FROM smoke_run_ids) OR strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR trait_sheet_id ILIKE '%smoke%'",
    substitution_recommendation: "SELECT count(*)::int AS count FROM substitution_recommendation WHERE refresh_id IN (SELECT refresh_id FROM smoke_refresh_ids) OR reason ILIKE '%smoke%' OR evidence_json::text ILIKE '%smoke%'",
    lesson: "SELECT count(*)::int AS count FROM lesson WHERE lesson_id ILIKE '%smoke%' OR text ILIKE '%smoke%' OR tags_json::text ILIKE '%smoke%' OR evidence_json::text ILIKE '%smoke%'",
    research_source: "SELECT count(*)::int AS count FROM research_source WHERE source_id IN (SELECT source_id FROM smoke_source_ids)",
    research_note: "SELECT count(*)::int AS count FROM research_note WHERE source_id IN (SELECT source_id FROM smoke_source_ids) OR summary ILIKE '%smoke%' OR reliability_notes ILIKE '%smoke%' OR extracted_ideas_json::text ILIKE '%smoke%'"
  };
  const counts = {};
  for (const [name, sql] of Object.entries(queries)) {
    const rows = await client.query(sql);
    counts[name] = rows.rows[0]?.count || 0;
  }
  return counts;
}

async function deleteSmokeRows(client) {
  const statements = [
    ["artifact", `DELETE FROM artifact WHERE COALESCE(strategy_id, '') IN (SELECT strategy_id FROM smoke_strategy_ids) OR COALESCE(variant_id, '') IN (SELECT variant_id FROM smoke_variant_ids) OR COALESCE(run_id, '') IN (SELECT run_id FROM smoke_run_ids) OR uri ILIKE '%SMOKE_%' OR uri ILIKE '%/smoke/%' OR uri ILIKE '%provider-smoke%'`],
    ["workflow_event", `DELETE FROM workflow_event WHERE COALESCE(strategy_id, '') IN (SELECT strategy_id FROM smoke_strategy_ids) OR COALESCE(variant_id, '') IN (SELECT variant_id FROM smoke_variant_ids) OR event_id LIKE 'SMOKE-%' OR event_id LIKE 'SMOKE\\_%' ESCAPE '\\' OR state ILIKE '%smoke%' OR payload_json::text ILIKE '%SMOKE_%' OR payload_json::text ILIKE '%smoke%'`],
    ["substitution_recommendation", `DELETE FROM substitution_recommendation WHERE refresh_id IN (SELECT refresh_id FROM smoke_refresh_ids) OR reason ILIKE '%smoke%' OR evidence_json::text ILIKE '%smoke%'`],
    ["active_under_review_comparison", `DELETE FROM active_under_review_comparison WHERE refresh_id IN (SELECT refresh_id FROM smoke_refresh_ids) OR active_strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR under_review_strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids)`],
    ["weekly_metric_snapshot", `DELETE FROM weekly_metric_snapshot WHERE refresh_id IN (SELECT refresh_id FROM smoke_refresh_ids) OR strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR variant_id IN (SELECT variant_id FROM smoke_variant_ids)`],
    ["strategy_ranking", `DELETE FROM strategy_ranking WHERE refresh_id IN (SELECT refresh_id FROM smoke_refresh_ids) OR strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids)`],
    ["strategy_report_slot", `DELETE FROM strategy_report_slot WHERE strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR COALESCE(variant_id, '') IN (SELECT variant_id FROM smoke_variant_ids) OR COALESCE(run_id, '') IN (SELECT run_id FROM smoke_run_ids)`],
    ["strategy_monthly_return_correlation", `DELETE FROM strategy_monthly_return_correlation WHERE strategy_a_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR strategy_b_id IN (SELECT strategy_id FROM smoke_strategy_ids)`],
    ["strategy_monthly_return_series", `DELETE FROM strategy_monthly_return_series WHERE strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR COALESCE(variant_id, '') IN (SELECT variant_id FROM smoke_variant_ids) OR COALESCE(source_run_id, '') IN (SELECT run_id FROM smoke_run_ids)`],
    ["decision", `DELETE FROM decision WHERE strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR COALESCE(variant_id, '') IN (SELECT variant_id FROM smoke_variant_ids)`],
    ["forward_test_result", `DELETE FROM forward_test_result WHERE strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR variant_id IN (SELECT variant_id FROM smoke_variant_ids)`],
    ["filter_evaluation", `DELETE FROM filter_evaluation WHERE strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR variant_id IN (SELECT variant_id FROM smoke_variant_ids)`],
    ["optimization_result", `DELETE FROM optimization_result WHERE run_id IN (SELECT run_id FROM smoke_run_ids) OR strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR variant_id IN (SELECT variant_id FROM smoke_variant_ids)`],
    ["metric_snapshot", `DELETE FROM metric_snapshot WHERE run_id IN (SELECT run_id FROM smoke_run_ids) OR strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR variant_id IN (SELECT variant_id FROM smoke_variant_ids)`],
    ["trade", `DELETE FROM trade WHERE run_id IN (SELECT run_id FROM smoke_run_ids) OR strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids)`],
    ["trait_sheet", `DELETE FROM trait_sheet WHERE run_id IN (SELECT run_id FROM smoke_run_ids) OR strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR trait_sheet_id ILIKE '%smoke%'`],
    ["run", `DELETE FROM run WHERE run_id IN (SELECT run_id FROM smoke_run_ids) OR strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR variant_id IN (SELECT variant_id FROM smoke_variant_ids)`],
    ["strategy_status_history", `DELETE FROM strategy_status_history WHERE strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids)`],
    ["portfolio_ea_component", `DELETE FROM portfolio_ea_component WHERE portfolio_strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR component_strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR component_variant_id IN (SELECT variant_id FROM smoke_variant_ids)`],
    ["strategy_condition", `DELETE FROM strategy_condition WHERE strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids) OR COALESCE(variant_id, '') IN (SELECT variant_id FROM smoke_variant_ids)`],
    ["strategy_variant", `DELETE FROM strategy_variant WHERE variant_id IN (SELECT variant_id FROM smoke_variant_ids)`],
    ["strategy", `DELETE FROM strategy WHERE strategy_id IN (SELECT strategy_id FROM smoke_strategy_ids)`],
    ["research_note", `DELETE FROM research_note WHERE source_id IN (SELECT source_id FROM smoke_source_ids) OR summary ILIKE '%smoke%' OR reliability_notes ILIKE '%smoke%' OR extracted_ideas_json::text ILIKE '%smoke%'`],
    ["research_source", `DELETE FROM research_source WHERE source_id IN (SELECT source_id FROM smoke_source_ids)`],
    ["lesson", `DELETE FROM lesson WHERE lesson_id ILIKE '%smoke%' OR text ILIKE '%smoke%' OR tags_json::text ILIKE '%smoke%' OR evidence_json::text ILIKE '%smoke%'`]
  ];
  const deleted = {};
  for (const [name, sql] of statements) {
    const res = await client.query(sql);
    deleted[name] = res.rowCount;
  }
  return deleted;
}

async function cleanupCos(cosUris = []) {
  const databaseKeys = new Set(cosUris.map(cosKeyFromUri).filter(Boolean));
  const keys = new Set(databaseKeys);
  const summary = { configured: false, applied: apply, candidates: keys.size, deleted: 0, errors: [] };
  if (!includeCos) return { ...summary, skipped: true, reason: "COS cleanup disabled" };
  if (!process.env.TENCENTCLOUD_SECRET_ID || !process.env.TENCENTCLOUD_SECRET_KEY || !process.env.TENCENT_COS_BUCKET || !process.env.TENCENT_COS_REGION) {
    return { ...summary, skipped: true, reason: "Tencent COS env is not configured" };
  }
  summary.configured = true;
  if (apply) {
    for (const prefix of ["smoke/", "memory/notes/smoke_"]) {
      for (const key of await listCosKeys(prefix)) keys.add(key);
    }
  }
  summary.candidates = keys.size;
  if (!apply || keys.size === 0) return summary;

  const COS = require("cos-nodejs-sdk-v5");
  const cos = new COS({
    SecretId: process.env.TENCENTCLOUD_SECRET_ID,
    SecretKey: process.env.TENCENTCLOUD_SECRET_KEY
  });
  const bucket = normalizeCosBucket(process.env.TENCENT_COS_BUCKET);
  const region = process.env.TENCENT_COS_REGION;
  for (const key of keys) {
    if (!databaseKeys.has(key) && !isSmokeCosKey(key)) continue;
    try {
      await new Promise((resolveDelete, reject) => {
        cos.deleteObject({ Bucket: bucket, Region: region, Key: key }, (error, data) => (error ? reject(error) : resolveDelete(data)));
      });
      summary.deleted += 1;
    } catch (error) {
      summary.errors.push({ key, message: sanitizeError(error) });
    }
  }
  return summary;
}

async function cleanupVectorize(explicitIds = []) {
  const summary = { configured: false, applied: apply, candidates: 0, deleted: 0, errors: [] };
  if (!process.env.CLOUDFLARE_ACCOUNT_ID || !process.env.CLOUDFLARE_API_TOKEN || !process.env.CLOUDFLARE_VECTORIZE_INDEX) {
    return { ...summary, skipped: true, reason: "Cloudflare Vectorize env is not configured" };
  }
  summary.configured = true;
  const ids = [...new Set([...(explicitIds || []), ...await listSmokeVectorIds()])];
  summary.candidates = ids.length;
  if (!apply || ids.length === 0) return summary;
  for (let index = 0; index < ids.length; index += 100) {
    const chunk = ids.slice(index, index + 100);
    try {
      const response = await cloudflareVectorizeFetch("delete_by_ids", {
        method: "POST",
        body: JSON.stringify({ ids: chunk })
      });
      summary.deleted += Number(response?.result?.count || chunk.length);
    } catch (error) {
      summary.errors.push({ ids: chunk, message: sanitizeError(error) });
    }
  }
  return summary;
}

async function listSmokeVectorIds() {
  const ids = [];
  let cursor = "";
  try {
    do {
      const query = new URLSearchParams();
      if (cursor) query.set("cursor", cursor);
      const response = await cloudflareVectorizeFetch(`list${query.toString() ? `?${query.toString()}` : ""}`, { method: "GET" });
      const vectors = response?.result?.vectors || [];
      for (const vector of vectors) {
        const id = String(vector?.id || "");
        if (/^smoke[-_]/i.test(id) || /^smoke_memory_/i.test(id)) ids.push(id);
      }
      cursor = response?.result?.nextCursor || "";
      if (!response?.result?.isTruncated) break;
    } while (cursor);
  } catch {
    return ids;
  }
  return ids;
}

async function cloudflareVectorizeFetch(path, init = {}) {
  const accountId = process.env.CLOUDFLARE_ACCOUNT_ID;
  const indexName = process.env.CLOUDFLARE_VECTORIZE_INDEX;
  const response = await fetch(`https://api.cloudflare.com/client/v4/accounts/${accountId}/vectorize/v2/indexes/${indexName}/${path}`, {
    ...init,
    headers: {
      "Authorization": `Bearer ${process.env.CLOUDFLARE_API_TOKEN}`,
      "Content-Type": "application/json",
      ...(init.headers || {})
    }
  });
  const json = await response.json().catch(() => ({}));
  if (!response.ok || json.success === false) {
    throw new Error(`HTTP ${response.status}: ${JSON.stringify(json.errors || json).slice(0, 300)}`);
  }
  return json;
}

async function listCosKeys(prefix) {
  const keys = [];
  try {
    const COS = require("cos-nodejs-sdk-v5");
    const cos = new COS({
      SecretId: process.env.TENCENTCLOUD_SECRET_ID,
      SecretKey: process.env.TENCENTCLOUD_SECRET_KEY
    });
    const bucket = normalizeCosBucket(process.env.TENCENT_COS_BUCKET);
    const region = process.env.TENCENT_COS_REGION;
    let marker = "";
    do {
      const data = await new Promise((resolveList, reject) => {
        cos.getBucket({ Bucket: bucket, Region: region, Prefix: prefix, Marker: marker, MaxKeys: 1000 }, (error, result) => (error ? reject(error) : resolveList(result)));
      });
      for (const item of data.Contents || []) {
        if (item.Key && isSmokeCosKey(item.Key)) keys.push(item.Key);
      }
      marker = data.NextMarker || "";
      if (!data.IsTruncated) break;
    } while (marker);
  } catch {
    return keys;
  }
  return keys;
}

function cleanupLocalWork() {
  const specs = [
    [localWorkRoot, /^(budget_guard_smoke_|validation_.*smoke)/i],
    [join(localWorkRoot, "strategies"), /^SMOKE_/i],
    [join(localWorkRoot, "parsed_reports"), /^(SMOKE_|smoke_|fixture_)/i],
    [join(localWorkRoot, "optimization_reports"), /^(SMOKE_|smoke_|fixture_)/i],
    [join(localWorkRoot, "trait_sheets"), /^(SMOKE_|smoke_|fixture_)/i],
    [join(localWorkRoot, "review_bundles"), /SMOKE_/i],
    [join(localWorkRoot, "weekly_refresh"), /SMOKE_/i],
    [join(localWorkRoot, "temp_builds"), /^(SMOKE_|smoke_|report_probe_)/i],
    [join(localWorkRoot, "runs"), /^(SMOKE_|smoke_|fixture_)/i],
    [join(localWorkRoot, "memory"), /^smoke/i]
  ];
  const candidates = [];
  const removed = [];
  const errors = [];
  for (const [root, pattern] of specs) {
    if (!existsSync(root)) continue;
    for (const entry of readdirSync(root, { withFileTypes: true })) {
      if (!pattern.test(entry.name)) continue;
      const path = join(root, entry.name);
      if (!isSafeChild(root, path)) continue;
      candidates.push(relative(workspaceRoot, path));
      if (!apply) continue;
      try {
        rmSync(path, { recursive: true, force: true });
        removed.push(relative(workspaceRoot, path));
      } catch (error) {
        errors.push({ path: relative(workspaceRoot, path), message: sanitizeError(error) });
      }
    }
  }
  const lessonRoot = join(localWorkRoot, "memory", "lessons");
  if (existsSync(lessonRoot)) {
    for (const entry of readdirSync(lessonRoot, { withFileTypes: true })) {
      if (!entry.isFile() || !entry.name.endsWith(".json")) continue;
      const path = join(lessonRoot, entry.name);
      if (!isSafeChild(lessonRoot, path)) continue;
      let text = "";
      try {
        text = readFileSync(path, "utf8");
      } catch (error) {
        errors.push({ path: relative(workspaceRoot, path), message: sanitizeError(error) });
        continue;
      }
      if (!/smoke/i.test(entry.name) && !/smoke/i.test(text)) continue;
      candidates.push(relative(workspaceRoot, path));
      if (!apply) continue;
      try {
        rmSync(path, { force: true });
        removed.push(relative(workspaceRoot, path));
      } catch (error) {
        errors.push({ path: relative(workspaceRoot, path), message: sanitizeError(error) });
      }
    }
  }
  return { applied: apply, candidates: candidates.length, removed: removed.length, errors };
}

function cleanupBudgetLedgers() {
  const ledgerRoot = join(localWorkRoot, "budget", "provider_usage");
  const summary = { applied: apply, files_checked: 0, rows_removed: 0, files_rewritten: 0 };
  if (!existsSync(ledgerRoot)) return summary;
  for (const entry of readdirSync(ledgerRoot, { withFileTypes: true })) {
    if (!entry.isFile() || !/^\d{8}\.jsonl$/.test(entry.name)) continue;
    const path = join(ledgerRoot, entry.name);
    if (!isSafeChild(ledgerRoot, path)) continue;
    summary.files_checked += 1;
    const lines = readFileSync(path, "utf8").split(/\r?\n/).filter(Boolean);
    const kept = [];
    let removed = 0;
    for (const line of lines) {
      if (isSmokeJsonLine(line)) {
        removed += 1;
      } else {
        kept.push(line);
      }
    }
    summary.rows_removed += removed;
    if (apply && removed > 0) {
      writeFileSync(path, kept.length ? `${kept.join("\n")}\n` : "", "utf8");
      summary.files_rewritten += 1;
    }
  }
  return summary;
}

function isSmokeJsonLine(line) {
  try {
    const entry = JSON.parse(line);
    return /smoke/i.test(String(entry.operation || ""))
      || /smoke/i.test(String(entry.service || ""))
      || /smoke/i.test(String(entry.usage_event_id || ""))
      || hasSmokeValue(entry.metadata);
  } catch {
    return /smoke/i.test(line);
  }
}

function hasSmokeValue(value) {
  if (value === null || value === undefined) return false;
  if (typeof value === "string") return /smoke/i.test(value);
  if (Array.isArray(value)) return value.some((item) => hasSmokeValue(item));
  if (typeof value === "object") return Object.values(value).some((item) => hasSmokeValue(item));
  return false;
}

function cosKeyFromUri(uri) {
  const match = String(uri || "").match(/^cos:\/\/[^/]+\/(.+)$/i);
  return match?.[1] || "";
}

function isSmokeCosKey(key) {
  return /(^|\/)(SMOKE_|smoke\/|provider-smoke|smoke_)/i.test(String(key || ""));
}

function normalizeCosBucket(value) {
  try {
    const url = new URL(value);
    return url.hostname.split(".")[0];
  } catch {
    return value;
  }
}

function isSafeChild(root, path) {
  const resolvedRoot = resolve(root);
  const resolvedPath = resolve(path);
  const rel = relative(resolvedRoot, resolvedPath);
  return Boolean(rel) && !rel.startsWith("..") && !rel.includes(":");
}

function postgresClientConfig() {
  const dsn = process.env.POSTGRES_DSN || "";
  if (/^postgres(?:ql)?:\/\//i.test(dsn)) {
    return { connectionString: dsn, ssl: sslConfig(dsn), connectionTimeoutMillis: 10000 };
  }
  const body = dsn
    .replace(/^pgsql:\/\//i, "")
    .replace(/^pgsql:/i, "")
    .replace(/^postgres(?:ql)?:/i, "");
  const values = Object.fromEntries(
    body.split(";")
      .map((part) => part.trim())
      .filter(Boolean)
      .map((part) => {
        const index = part.indexOf("=");
        return index < 0 ? null : [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
      })
      .filter(Boolean)
  );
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
  return /sslmode=(require|verify-ca|verify-full)/i.test(dsn) || /ssl=true/i.test(dsn) ? { rejectUnauthorized: false } : undefined;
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
    if ((value.startsWith("\"") && value.endsWith("\"")) || (value.startsWith("'") && value.endsWith("'"))) {
      value = value.slice(1, -1);
    }
    if (key && process.env[key] === undefined) process.env[key] = value;
  }
}

function serializeError(error) {
  if (!(error instanceof Error)) return { message: String(error) };
  return {
    name: error.name,
    message: error.message,
    stack: error.stack
  };
}

function sanitizeError(error) {
  return error instanceof Error ? error.message : String(error);
}
