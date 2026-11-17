import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import pg from "pg";
import { createBudgetManager } from "../openclaw/plugins/tiro-tools/budget.mjs";
import {
  alphaCorePolicyVersion,
  materializedAlphaCore
} from "../services/alpha_core_v3.mjs";

const workspaceRoot = resolve(process.env.TIRO_WORKSPACE_ROOT || process.cwd());
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));

const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
const budget = createBudgetManager({ localWorkRoot, env: process.env });
const apply = process.argv.includes("--apply");
const materializeAlphaCoresOnly = process.argv.includes("--materialize-alpha-cores-only");
const alphaCatalogMode = process.argv.includes("--alpha-catalog") || materializeAlphaCoresOnly;
const pruneLegacyAlpha = process.argv.includes("--prune-legacy-alpha");
const pruneLegacyAlphaOnly = process.argv.includes("--prune-legacy-alpha-only");
const limitArg = process.argv.find((arg) => arg.startsWith("--limit="));
const limit = limitArg ? Math.max(1, Number(limitArg.split("=")[1]) || 0) : 0;
const offsetArg = process.argv.find((arg) => arg.startsWith("--offset="));
const offset = offsetArg ? Math.max(0, Number(offsetArg.split("=")[1]) || 0) : 0;
const strategyIdsArg = process.argv.find((arg) => arg.startsWith("--strategy-ids="));
const strategyIds = strategyIdsArg
  ? [...new Set(strategyIdsArg.slice("--strategy-ids=".length).split(",").map((value) => value.trim()).filter(Boolean))]
  : [];
const vectorListPageSize = 1000;
const vectorListMaxAttempts = 3;
const vectorListPageDelayMs = 200;
const vectorListCursorExpiryGuardMs = 5000;
const vectorMutationWaitTimeoutMs = 120000;
const vectorMutationPollMs = 1000;

const metadataIndexes = [
  ["kind", "string"],
  ["asset", "string"],
  ["timeframe", "string"],
  ["stage", "string"],
  ["guidance_tier", "string"],
  ["guidance_score", "number"],
  ["core_policy_version", "string"]
];

const result = {
  ok: true,
  applied: apply,
  mode: materializeAlphaCoresOnly ? "alpha_core_materialization" : alphaCatalogMode ? "alpha_catalog" : "unsupported",
  cleanup_only: pruneLegacyAlphaOnly,
  materialize_alpha_cores_only: materializeAlphaCoresOnly,
  metadata_indexes: [],
  alpha_catalog_rows_seen: 0,
  alpha_catalog_vectors_planned: 0,
  alpha_catalog_vectors_reindexed: 0,
  alpha_catalog_duplicate_rows_collapsed: 0,
  alpha_core_materialization: {
    policy_version: alphaCorePolicyVersion,
    rows_seen: 0,
    current_before: 0,
    rows_planned: 0,
    rows_materialized: 0,
    coverage_complete: false
  },
  legacy_alpha_vectors_prune_requested: pruneLegacyAlpha || pruneLegacyAlphaOnly,
  legacy_alpha_vectors_found: 0,
  legacy_alpha_vectors_deleted: 0,
  stale_v3_alpha_vectors_found: 0,
  stale_v3_alpha_vectors_deleted: 0,
  alpha_catalog_final_mutation_id: null,
  alpha_catalog_mutation_settled: false,
  vector_list_attempts: 0,
  vector_list_pages: 0,
  vector_list_total_count: 0,
  strategy_ids: strategyIds,
  errors: []
};

try {
  if (!alphaCatalogMode) {
    throw new Error("Lesson Vectorize repair was retired; use memory:repair-lesson-projections so PostgreSQL, local, COS, and Vectorize state remain one projection bundle.");
  }
  if (pruneLegacyAlpha && (!apply || !alphaCatalogMode || limit || offset || strategyIds.length)) {
    throw new Error("--prune-legacy-alpha requires a full --apply --alpha-catalog run without limit, offset, or strategy scope.");
  }
  if (pruneLegacyAlphaOnly
    && (!apply || !alphaCatalogMode || pruneLegacyAlpha || limit || offset || strategyIds.length)) {
    throw new Error("--prune-legacy-alpha-only requires a full --apply --alpha-catalog run and cannot be combined with prune, limit, offset, or strategy scope.");
  }
  if (materializeAlphaCoresOnly && (pruneLegacyAlpha || pruneLegacyAlphaOnly)) {
    throw new Error("--materialize-alpha-cores-only cannot be combined with alpha-vector prune modes.");
  }
  requireEnv([
    "POSTGRES_DSN",
    ...(materializeAlphaCoresOnly
      ? []
      : ["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_VECTORIZE_INDEX"])
  ]);
  result.metadata_indexes = pruneLegacyAlphaOnly || materializeAlphaCoresOnly
    ? []
    : await ensureMetadataIndexes();
  if (alphaCatalogMode) {
    const alphaCatalog = await loadAlphaCatalog(limit, offset, strategyIds);
    result.alpha_catalog_rows_seen = alphaCatalog.rows_seen;
    result.alpha_catalog_vectors_planned = alphaCatalog.records.length;
    result.alpha_catalog_duplicate_rows_collapsed = alphaCatalog.duplicate_rows_collapsed;
    result.alpha_core_materialization = alphaCatalog.materialization;
    if (apply && !pruneLegacyAlphaOnly && !materializeAlphaCoresOnly) {
      let finalMutation = null;
      for (let index = 0; index < alphaCatalog.records.length; index += 25) {
        const batch = alphaCatalog.records.slice(index, index + 25);
        try {
          const mutation = await reindexAlphaCatalogBatch(batch);
          if (mutation?.mutation_id) finalMutation = mutation;
          result.alpha_catalog_vectors_reindexed += batch.length;
        } catch (error) {
          result.errors.push({
            record_ids: batch.map((row) => row.record_id),
            message: sanitizeError(error)
          });
        }
      }
      if (pruneLegacyAlpha && result.errors.length === 0
        && result.alpha_catalog_vectors_reindexed === result.alpha_catalog_vectors_planned) {
        if (!finalMutation?.mutation_id) {
          throw new Error("Cannot prune alpha-catalog vectors because the final Vectorize upsert mutation id was not returned.");
        }
        result.alpha_catalog_final_mutation_id = finalMutation.mutation_id;
        const mutationSettlement = await waitForVectorizeMutation(finalMutation);
        result.alpha_catalog_mutation_settled = mutationSettlement.settled === true;
        const prune = await pruneLegacyAlphaCatalogVectors(
          new Set(alphaCatalog.records.map((row) => row.record_id))
        );
        result.legacy_alpha_vectors_found = prune.legacy_found;
        result.legacy_alpha_vectors_deleted = prune.legacy_deleted;
        result.stale_v3_alpha_vectors_found = prune.stale_v3_found;
        result.stale_v3_alpha_vectors_deleted = prune.stale_v3_deleted;
        result.vector_list_attempts = prune.list_attempts;
        result.vector_list_pages = prune.list_pages;
        result.vector_list_total_count = prune.list_total_count;
      }
    }
    if (pruneLegacyAlphaOnly) {
      const prune = await pruneLegacyAlphaCatalogVectors(
        new Set(alphaCatalog.records.map((row) => row.record_id))
      );
      result.legacy_alpha_vectors_found = prune.legacy_found;
      result.legacy_alpha_vectors_deleted = prune.legacy_deleted;
      result.stale_v3_alpha_vectors_found = prune.stale_v3_found;
      result.stale_v3_alpha_vectors_deleted = prune.stale_v3_deleted;
      result.vector_list_attempts = prune.list_attempts;
      result.vector_list_pages = prune.list_pages;
      result.vector_list_total_count = prune.list_total_count;
    }
    if (apply && !pruneLegacyAlphaOnly && !result.alpha_core_materialization.coverage_complete) {
      result.errors.push({
        message: "Alpha-core materialization did not update every planned catalog row."
      });
    }
    if (materializeAlphaCoresOnly && !apply && !result.alpha_core_materialization.coverage_complete) {
      result.errors.push({
        message: `Alpha-core audit found ${result.alpha_core_materialization.rows_planned} stale or missing catalog row(s); run alpha-cores:backfill and audit again before restart.`
      });
    }
  }
  result.ok = result.errors.length === 0;
} catch (error) {
  result.ok = false;
  result.errors.push({ message: sanitizeError(error) });
}

console.log(JSON.stringify(result, null, 2));
process.exitCode = result.ok ? 0 : 1;

async function ensureMetadataIndexes() {
  const existing = await cloudflareVectorize("metadata_index/list", { method: "GET" }).catch(() => ({ result: { metadataIndexes: [] } }));
  const existingKeys = new Set((existing.result?.metadataIndexes || existing.result?.indexes || []).map((item) => String(item.propertyName || item.name || "")));
  const rows = [];
  for (const [propertyName, indexType] of metadataIndexes) {
    if (existingKeys.has(propertyName)) {
      rows.push({ propertyName, indexType, status: "exists" });
      continue;
    }
    if (!apply) {
      rows.push({ propertyName, indexType, status: "would_create" });
      continue;
    }
    try {
      await cloudflareVectorize("metadata_index/create", {
        method: "POST",
        body: JSON.stringify({ propertyName, indexType })
      });
      rows.push({ propertyName, indexType, status: "created" });
    } catch (error) {
      const message = sanitizeError(error);
      rows.push({ propertyName, indexType, status: /already exists/i.test(message) ? "exists" : "error", message });
    }
  }
  return rows;
}

async function loadAlphaCatalog(maxRows, offsetRows, scopedStrategyIds = []) {
  const client = new pg.Client(postgresClientConfig());
  await client.connect();
  try {
    const params = [];
    const strategyWhere = ["lower(COALESCE(s.strategy_family, '')) <> 'portfolio_ea'"];
    const variantWhere = ["lower(COALESCE(NULLIF(sv.strategy_family, ''), s.strategy_family, '')) <> 'portfolio_ea'"];
    if (scopedStrategyIds.length) {
      params.push(scopedStrategyIds);
      strategyWhere.push(`s.strategy_id = ANY($${params.length}::text[])`);
      variantWhere.push(`sv.strategy_id = ANY($${params.length}::text[])`);
    }
    const strategySql = `
      SELECT
        'strategy'::text AS record_kind,
        s.strategy_id,
        NULL::text AS variant_id,
        s.name AS strategy_name,
        s.strategy_family,
        s.logic_summary,
        s.rule_summary,
        s.backbone_name,
        s.backbone_rules_json,
        s.alpha_signature_json,
        s.alpha_core_policy_version,
        s.alpha_core_hash AS stored_alpha_core_hash,
        s.alpha_core_components_json,
        s.current_status AS strategy_status,
        s.updated_at AS source_updated_at
      FROM strategy s
      WHERE ${strategyWhere.join(" AND ")}
    `;
    const variantSql = `
      SELECT
        'strategy_variant'::text AS record_kind,
        sv.strategy_id,
        sv.variant_id,
        COALESCE(NULLIF(sv.strategy_name, ''), s.name) AS strategy_name,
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
          NULLIF(sv.backbone_filter_manifest_json->'backbone_rules', '{}'::jsonb),
          s.backbone_rules_json,
          '{}'::jsonb
        ) AS backbone_rules_json,
        sv.alpha_signature_json,
        sv.alpha_core_policy_version,
        sv.alpha_core_hash AS stored_alpha_core_hash,
        sv.alpha_core_components_json,
        s.current_status AS strategy_status,
        sv.created_at AS source_updated_at
      FROM strategy_variant sv
      LEFT JOIN strategy s ON s.strategy_id = sv.strategy_id
      WHERE ${variantWhere.join(" AND ")}
    `;
    const rows = (await client.query(
      `SELECT * FROM (${strategySql} UNION ALL ${variantSql}) catalog
       ORDER BY strategy_id, CASE WHEN record_kind = 'strategy' THEN 0 ELSE 1 END, variant_id NULLS FIRST`,
      params
    )).rows;
    const profiledCatalogRows = rows.map((row) => ({
      ...row,
      ...effectiveAlphaCatalogProfile(row)
    }));
    const materializationPlanned = profiledCatalogRows.filter((row) => !alphaCoreMaterializationCurrent(row));
    const rowsMaterialized = apply && !pruneLegacyAlphaOnly
      ? await materializeAlphaCatalogRows(client, materializationPlanned)
      : 0;
    const records = [];
    const uniqueCoreKeys = new Set();
    let duplicateRowsCollapsed = 0;
    const profiledRows = profiledCatalogRows
      .filter((row) => row.embedding_text)
      .sort((left, right) => (
        alphaLifecycleCohortRank(alphaLifecycleCohort(right.strategy_status))
          - alphaLifecycleCohortRank(alphaLifecycleCohort(left.strategy_status))
        || String(left.strategy_id || "").localeCompare(String(right.strategy_id || ""))
      ));
    for (const row of profiledRows) {
      if (uniqueCoreKeys.has(row.core_hash)) {
        duplicateRowsCollapsed += 1;
        continue;
      }
      uniqueCoreKeys.add(row.core_hash);
      records.push({
        ...row,
        record_id: `alpha_v3_${sha256(`${alphaCorePolicyVersion}:${row.core_hash}`).slice(0, 32)}`
      });
    }
    const sliced = records.slice(offsetRows, maxRows ? offsetRows + maxRows : undefined);
    return {
      rows_seen: rows.length,
      records: sliced,
      duplicate_rows_collapsed: duplicateRowsCollapsed,
      materialization: {
        policy_version: alphaCorePolicyVersion,
        rows_seen: profiledCatalogRows.length,
        current_before: profiledCatalogRows.length - materializationPlanned.length,
        rows_planned: materializationPlanned.length,
        rows_materialized: rowsMaterialized,
        coverage_complete: materializationPlanned.length === 0
          || (apply && rowsMaterialized === materializationPlanned.length)
      }
    };
  } finally {
    await client.end();
  }
}

function effectiveAlphaCatalogProfile(row) {
  const materialization = materializedAlphaCore(row.alpha_signature_json, {
    strategy_family: row.strategy_family,
    backbone_name: row.backbone_name,
    rule_summary: row.rule_summary,
    logic_summary: row.logic_summary,
    backbone_rules_json: row.backbone_rules_json
  });
  const core = materialization.core_components;
  return {
    family: core.family,
    backbone: core.backbone,
    reference_structure: core.reference,
    non_replaceable_setup: core.setup,
    entry_trigger: core.entry_trigger || core.logic,
    entry_rule: core.entry_trigger || core.logic,
    directional_behavior: core.direction,
    entry_time_structure: core.entry_time_structure,
    primary_exit_mode: core.primary_exit_mode,
    primary_exit_trigger: core.primary_exit_trigger,
    core_policy_version: materialization.policy_version,
    core_hash: materialization.core_hash,
    core_components: core,
    embedding_text: materialization.embedding_text
  };
}

function alphaCoreMaterializationCurrent(row) {
  return String(row.alpha_core_policy_version || "") === alphaCorePolicyVersion
    && String(row.stored_alpha_core_hash || "") === String(row.core_hash || "")
    && stableJson(row.alpha_core_components_json) === stableJson(row.core_components);
}

async function materializeAlphaCatalogRows(client, rows) {
  const pending = Array.isArray(rows) ? rows : [];
  if (!pending.length) return 0;
  await client.query("BEGIN");
  try {
    let updated = 0;
    for (const recordKind of ["strategy", "strategy_variant"]) {
      const selected = pending.filter((row) => row.record_kind === recordKind);
      for (let index = 0; index < selected.length; index += 250) {
        const batch = selected.slice(index, index + 250).map((row) => ({
          record_id: recordKind === "strategy" ? row.strategy_id : row.variant_id,
          policy_version: row.core_policy_version,
          core_hash: row.core_hash,
          core_components: row.core_components
        }));
        const targetTable = recordKind === "strategy" ? "strategy" : "strategy_variant";
        const targetId = recordKind === "strategy" ? "strategy_id" : "variant_id";
        const update = await client.query(
          `
            UPDATE ${targetTable} AS target
            SET alpha_core_policy_version = source.policy_version,
                alpha_core_hash = source.core_hash,
                alpha_core_components_json = source.core_components
            FROM jsonb_to_recordset($1::jsonb) AS source(
              record_id text,
              policy_version text,
              core_hash text,
              core_components jsonb
            )
            WHERE target.${targetId} = source.record_id
          `,
          [JSON.stringify(batch)]
        );
        updated += update.rowCount;
      }
    }
    await client.query("COMMIT");
    return updated;
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  }
}

async function reindexAlphaCatalogBatch(rows) {
  if (!rows.length) return;
  const embeddings = await embedTexts(rows.map((row) => row.embedding_text), {
    operation: "alpha_catalog_embedding",
    record_count: rows.length
  });
  const vectors = rows.map((row, index) => ({
    id: row.record_id,
    values: embeddings.vectors[index],
    metadata: alphaCatalogMetadata(row)
  }));
  const body = `${vectors.map((vector) => JSON.stringify(vector)).join("\n")}\n`;
  const submitted_at_ms = Date.now();
  const response = await budget.guard(
    {
      provider: "cloudflare",
      service: "vectorize",
      operation: "upsert",
      usage: {
        request_units: 1,
        vector_count: vectors.length,
        dimensions: embeddings.vectors[0]?.length || 0,
        body_bytes: Buffer.byteLength(body)
      },
      metadata: {
        index: process.env.CLOUDFLARE_VECTORIZE_INDEX,
        repair: "alpha_catalog",
        record_count: vectors.length
      }
    },
    () => cloudflareVectorize("upsert?unparsable-behavior=error", {
      method: "POST",
      headers: { "Content-Type": "application/x-ndjson" },
      body
    })
  );
  return {
    mutation_id: String(response.result?.mutationId || ""),
    submitted_at_ms
  };
}

async function waitForVectorizeMutation(mutation = {}) {
  const mutationId = String(mutation.mutation_id || "");
  const submittedAtMs = Number(mutation.submitted_at_ms || 0);
  if (!mutationId) throw new Error("Cannot wait for a Vectorize mutation without a mutation id.");
  const deadline = Date.now() + vectorMutationWaitTimeoutMs;
  let lastProcessedMutation = "";
  let lastProcessedAt = "";
  while (Date.now() < deadline) {
    const response = await cloudflareFetch(
      `/vectorize/v2/indexes/${process.env.CLOUDFLARE_VECTORIZE_INDEX}/info`,
      { method: "GET" }
    );
    lastProcessedMutation = String(response.result?.processedUpToMutation || "");
    lastProcessedAt = String(response.result?.processedUpToDatetime || "");
    const processedAtMs = Date.parse(lastProcessedAt);
    if (lastProcessedMutation === mutationId
      || (submittedAtMs > 0 && Number.isFinite(processedAtMs) && processedAtMs >= submittedAtMs)) {
      return {
        settled: true,
        processed_mutation_id: lastProcessedMutation || null,
        processed_at: lastProcessedAt || null
      };
    }
    await sleep(vectorMutationPollMs);
  }
  throw new Error(
    `Timed out waiting for final Vectorize mutation ${mutationId}; last processed mutation=${lastProcessedMutation || "unknown"}, processed_at=${lastProcessedAt || "unknown"}.`
  );
}

function validatedVectorListPage(response, state = {}) {
  const page = response?.result;
  if (!page || typeof page !== "object" || !Array.isArray(page.vectors)) {
    throw new Error("Vectorize list response omitted result.vectors.");
  }
  const ids = page.vectors.map((vector) => String(vector?.id || ""));
  if (ids.some((id) => !id)) throw new Error("Vectorize list response contained an empty vector id.");
  if (new Set(ids).size !== ids.length) throw new Error("Vectorize list response repeated a vector id within one page.");
  const count = Number(page.count);
  const totalCount = Number(page.totalCount);
  if (!Number.isInteger(count) || count !== ids.length) {
    throw new Error(`Vectorize list page count mismatch: advertised=${page.count}, received=${ids.length}.`);
  }
  if (!Number.isInteger(totalCount) || totalCount < 0) {
    throw new Error(`Vectorize list response has invalid totalCount=${page.totalCount}.`);
  }
  if (state.snapshot_total_count !== undefined && totalCount !== state.snapshot_total_count) {
    throw new Error(
      `Vectorize list snapshot total changed from ${state.snapshot_total_count} to ${totalCount}.`
    );
  }
  const isTruncated = page.isTruncated === true;
  const nextCursor = isTruncated ? String(page.nextCursor || "") : "";
  if (isTruncated && !nextCursor) {
    throw new Error("Vectorize list response was truncated but omitted nextCursor.");
  }
  if (nextCursor && state.seen_cursors?.has(nextCursor)) {
    throw new Error("Vectorize list response repeated a pagination cursor.");
  }
  const cursorExpiration = String(page.cursorExpirationTimestamp || "");
  const cursorExpirationMs = Date.parse(cursorExpiration);
  if (isTruncated && (!Number.isFinite(cursorExpirationMs)
    || cursorExpirationMs <= Number(state.now_ms ?? Date.now()) + vectorListCursorExpiryGuardMs)) {
    throw new Error(`Vectorize list cursor is expired or too close to expiry: ${cursorExpiration || "missing"}.`);
  }
  return {
    ids,
    count,
    total_count: totalCount,
    is_truncated: isTruncated,
    next_cursor: nextCursor,
    cursor_expiration: cursorExpiration || null
  };
}

function recoverableVectorListError(error) {
  const message = String(error?.message || error || "");
  if (/HTTP 401|HTTP 403/i.test(message)) return false;
  return /Vectorize list|cursor|expired|corrupt|HTTP 400|HTTP 409|HTTP 429|HTTP 5\d\d|fetch failed|abort/i.test(message);
}

async function listAllVectorIdsSnapshot({
  listPage = (query) => cloudflareVectorize(`list?${query.toString()}`, { method: "GET" }),
  wait = sleep,
  maxAttempts = vectorListMaxAttempts,
  pageDelayMs = vectorListPageDelayMs,
  expectedIds = new Set()
} = {}) {
  let lastError = null;
  const attempts = Math.max(1, Number(maxAttempts) || 1);
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    const uniqueIds = new Set();
    const seenCursors = new Set();
    let snapshotTotalCount;
    let cursor = "";
    let pages = 0;
    try {
      do {
        const query = new URLSearchParams();
        query.set("count", String(vectorListPageSize));
        if (cursor) query.set("cursor", cursor);
        const response = await listPage(query, { attempt, page: pages + 1 });
        const page = validatedVectorListPage(response, {
          snapshot_total_count: snapshotTotalCount,
          seen_cursors: seenCursors,
          now_ms: Date.now()
        });
        if (snapshotTotalCount === undefined) snapshotTotalCount = page.total_count;
        for (const id of page.ids) {
          if (uniqueIds.has(id)) throw new Error(`Vectorize list snapshot repeated vector id ${id}.`);
          uniqueIds.add(id);
        }
        pages += 1;
        cursor = page.next_cursor;
        if (cursor) {
          seenCursors.add(cursor);
          await wait(Math.max(0, pageDelayMs));
        }
      } while (cursor);
      const totalCount = Number(snapshotTotalCount || 0);
      if (uniqueIds.size !== totalCount) {
        throw new Error(
          `Vectorize list snapshot was incomplete: enumerated=${uniqueIds.size}, advertised=${totalCount}.`
        );
      }
      const missingExpectedIds = expectedIds instanceof Set
        ? [...expectedIds].filter((id) => !uniqueIds.has(id))
        : [];
      if (missingExpectedIds.length) {
        throw new Error(
          `Vectorize list snapshot omitted ${missingExpectedIds.length} expected vector(s); examples=${missingExpectedIds.slice(0, 5).join(",")}.`
        );
      }
      return {
        ids: uniqueIds,
        total_count: totalCount,
        pages,
        attempts: attempt
      };
    } catch (error) {
      lastError = error;
      if (attempt >= attempts || !recoverableVectorListError(error)) break;
      await wait(Math.min(2000, 250 * (2 ** (attempt - 1))));
    }
  }
  throw new Error(
    `Unable to complete a safe Vectorize list snapshot after ${attempts} attempt(s): ${sanitizeError(lastError)}`
  );
}

async function pruneLegacyAlphaCatalogVectors(expectedV3Ids = new Set()) {
  if (!(expectedV3Ids instanceof Set) || expectedV3Ids.size === 0) {
    throw new Error("Refusing alpha-catalog prune because the authoritative expected V3 id set is empty.");
  }
  const listed = await listAllVectorIdsSnapshot({ expectedIds: expectedV3Ids });
  const missingExpectedV3Ids = [...expectedV3Ids].filter((id) => !listed.ids.has(id));
  if (missingExpectedV3Ids.length) {
    throw new Error(
      `Refusing alpha-catalog prune because ${missingExpectedV3Ids.length} expected V3 vector(s) are absent from the completed snapshot; examples=${missingExpectedV3Ids.slice(0, 5).join(",")}.`
    );
  }
  const legacyIds = [...listed.ids].filter((id) => /^alpha_[a-f0-9]{32}$/i.test(id));
  const staleV3Ids = [...listed.ids].filter((id) => (
    /^alpha_v3_[a-f0-9]{32}$/i.test(id) && !expectedV3Ids.has(id)
  ));

  const deleteIds = async (ids, repair) => {
    let deleted = 0;
    for (let index = 0; index < ids.length; index += 100) {
      const chunk = ids.slice(index, index + 100);
      const response = await budget.guard(
        {
          provider: "cloudflare",
          service: "vectorize",
          operation: "delete_by_ids",
          usage: { request_units: 1, vector_count: chunk.length },
          metadata: { index: process.env.CLOUDFLARE_VECTORIZE_INDEX, repair }
        },
        () => cloudflareVectorize("delete_by_ids", {
          method: "POST",
          body: JSON.stringify({ ids: chunk })
        })
      );
      deleted += Number(response.result?.count ?? chunk.length);
    }
    return deleted;
  };
  const legacyDeleted = await deleteIds(legacyIds, "legacy_alpha_catalog_prune");
  const staleV3Deleted = await deleteIds(staleV3Ids, "stale_v3_alpha_catalog_prune");
  return {
    legacy_found: legacyIds.length,
    legacy_deleted: legacyDeleted,
    stale_v3_found: staleV3Ids.length,
    stale_v3_deleted: staleV3Deleted,
    list_attempts: listed.attempts,
    list_pages: listed.pages,
    list_total_count: listed.total_count
  };
}

function alphaCatalogMetadata(row) {
  return pruneNullish({
    kind: "alpha_catalog",
    record_kind: row.record_kind,
    strategy_id: row.strategy_id,
    variant_id: row.variant_id || null,
    core_policy_version: row.core_policy_version,
    strategy_status_at_index: row.strategy_status || null,
    lifecycle_cohort_at_index: alphaLifecycleCohort(row.strategy_status),
    strategy_family: row.family || null,
    backbone_name: row.backbone || null,
    reference_structure: row.reference_structure ? row.reference_structure.slice(0, 500) : null,
    non_replaceable_setup: row.non_replaceable_setup ? row.non_replaceable_setup.slice(0, 500) : null,
    entry_trigger: row.entry_trigger ? row.entry_trigger.slice(0, 500) : null,
    entry_rule: row.entry_rule ? row.entry_rule.slice(0, 500) : null,
    directional_behavior: row.directional_behavior ? row.directional_behavior.slice(0, 240) : null,
    entry_time_structure: row.entry_time_structure ? row.entry_time_structure.slice(0, 360) : null,
    primary_exit_mode: row.primary_exit_mode ? row.primary_exit_mode.slice(0, 120) : null,
    primary_exit_trigger: row.primary_exit_trigger ? row.primary_exit_trigger.slice(0, 500) : null,
    strategy_name: row.strategy_name ? String(row.strategy_name).slice(0, 240) : null,
    core_hash: row.core_hash,
    embedding_text_sha256: sha256(row.embedding_text),
    source_updated_at: row.source_updated_at || null,
    db_recorded: true
  });
}

async function embedTexts(texts, metadata = {}) {
  const model = process.env.CLOUDFLARE_EMBEDDING_MODEL || "@cf/baai/bge-m3";
  const cleanTexts = texts.map((text) => String(text || "").slice(0, 6000));
  const json = await budget.guard(
    {
      provider: "cloudflare",
      service: "workers_ai",
      operation: metadata.operation || "embedding",
      usage: {
        request_units: 1,
        text_chars: cleanTexts.reduce((sum, text) => sum + text.length, 0),
        record_count: cleanTexts.length
      },
      metadata: {
        model,
        repair: alphaCatalogMode ? "alpha_catalog" : "metadata_indexes",
        text_sha256: sha256(cleanTexts.join("\n---\n")).slice(0, 16),
        ...metadata
      }
    },
    () => cloudflareFetch(`/ai/run/${model}`, {
      method: "POST",
      body: JSON.stringify({ text: cleanTexts })
    })
  );
  const vectors = extractEmbeddingVectors(json, cleanTexts.length);
  return { model, vectors };
}

function extractEmbeddingVectors(json, expectedCount) {
  const candidates = [
    json?.result?.data,
    json?.result?.embeddings,
    json?.result,
    json?.data
  ];
  for (const candidate of candidates) {
    if (!Array.isArray(candidate)) continue;
    if (candidate.length === expectedCount && candidate.every(isNumericVector)) return candidate;
    const embedded = candidate.map((entry) => entry?.embedding).filter(isNumericVector);
    if (embedded.length === expectedCount) return embedded;
    if (expectedCount === 1 && isNumericVector(candidate)) return [candidate];
  }
  throw new Error(`Expected ${expectedCount} numeric embedding vector(s) but none were found.`);
}

function isNumericVector(value) {
  return Array.isArray(value) && value.length > 0 && value.every((entry) => typeof entry === "number" && Number.isFinite(entry));
}

function sleep(ms) {
  return new Promise((resolveDelay) => setTimeout(resolveDelay, Math.max(0, Number(ms) || 0)));
}

async function cloudflareVectorize(path, init = {}) {
  return cloudflareFetch(`/vectorize/v2/indexes/${process.env.CLOUDFLARE_VECTORIZE_INDEX}/${path}`, init);
}

async function cloudflareFetch(path, init = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 30000);
  try {
    const response = await fetch(`https://api.cloudflare.com/client/v4/accounts/${process.env.CLOUDFLARE_ACCOUNT_ID}${path}`, {
      ...init,
      signal: controller.signal,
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
  } finally {
    clearTimeout(timeout);
  }
}

function pruneNullish(value) {
  return Object.fromEntries(Object.entries(value).filter(([, entry]) => entry !== null && entry !== undefined && entry !== ""));
}

function plainObject(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

function stableJson(value) {
  const normalize = (entry) => {
    if (Array.isArray(entry)) return entry.map(normalize);
    if (entry && typeof entry === "object") {
      return Object.fromEntries(
        Object.keys(entry)
          .sort()
          .map((key) => [key, normalize(entry[key])])
      );
    }
    return entry;
  };
  return JSON.stringify(normalize(value));
}

function alphaLifecycleCohort(status) {
  const normalized = String(status || "").trim().toLowerCase();
  if (["under_review", "standby", "active", "watchlist", "retired"].includes(normalized)) {
    return "portfolio_reference";
  }
  if (normalized === "candidate") return "candidate";
  if (normalized === "rejected") return "rejected";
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

function uppercaseOrNull(value) {
  return value ? String(value).toUpperCase() : null;
}

function requireEnv(keys) {
  const missing = keys.filter((key) => !process.env[key]);
  if (missing.length > 0) throw new Error(`Missing env: ${missing.join(", ")}`);
}

function postgresClientConfig() {
  const dsn = process.env.POSTGRES_DSN || "";
  if (/^postgres(?:ql)?:\/\//i.test(dsn)) return { connectionString: dsn, ssl: sslConfig(dsn), connectionTimeoutMillis: 10000 };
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
    if ((value.startsWith("\"") && value.endsWith("\"")) || (value.startsWith("'") && value.endsWith("'"))) value = value.slice(1, -1);
    if (key && process.env[key] === undefined) process.env[key] = value;
  }
}

function sha256(value) {
  return createHash("sha256").update(String(value)).digest("hex");
}

function sanitizeError(error) {
  return error instanceof Error ? error.message : String(error);
}
