import {
  authoritativeLessonEvidence,
  lessonProjectionInputSha256,
  pendingLessonProjection
} from "./lesson_projection_state.mjs";

function plainObject(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

export function lessonProjectionRepairProgressCount(repair) {
  const value = plainObject(repair);
  return Math.max(0, Number(value.completed || 0))
    + Math.max(0, Number(value.adopted_existing_projection || 0));
}

export async function mapWithConcurrency(values, concurrency, mapper) {
  const items = Array.isArray(values) ? values : [];
  if (!items.length) return [];
  if (typeof mapper !== "function") throw new TypeError("mapWithConcurrency requires a mapper function.");
  const workerCount = Math.max(1, Math.min(items.length, Math.floor(Number(concurrency) || 1)));
  const results = new Array(items.length);
  let cursor = 0;
  await Promise.all(Array.from({ length: workerCount }, async () => {
    while (cursor < items.length) {
      const index = cursor;
      cursor += 1;
      results[index] = await mapper(items[index]);
    }
  }));
  return results;
}

export async function withLessonProjectionLock(client, lessonId, operation) {
  const lockKey = `lesson_projection:${String(lessonId)}`;
  const lock = await client.query(
    "SELECT pg_try_advisory_lock(hashtextextended($1::text, 0)) AS acquired",
    [lockKey]
  );
  if (lock.rows[0]?.acquired !== true) return { acquired: false, value: null };
  try {
    return { acquired: true, value: await operation() };
  } finally {
    await client.query(
      "SELECT pg_advisory_unlock(hashtextextended($1::text, 0)) AS released",
      [lockKey]
    );
  }
}

export function pendingLessonProjectionMutation(record, options = {}) {
  const sourceEvidence = plainObject(record.evidence ?? record.evidence_json);
  const projectionInputSha256 = lessonProjectionInputSha256({
    lesson_id: record.lesson_id,
    strategy_id: record.strategy_id,
    variant_id: record.variant_id,
    text: record.text,
    tags: record.tags ?? record.tags_json,
    alpha_signature: record.alpha_signature ?? record.alpha_signature_json,
    similar_strategy_ids: record.similar_strategy_ids ?? record.similar_strategy_ids_json,
    duplicate_alpha_verdict: record.duplicate_alpha_verdict,
    confidence: record.confidence,
    evidence: sourceEvidence
  });
  const projection = pendingLessonProjection(
    options.previous_projection ?? sourceEvidence.projection,
    projectionInputSha256,
    null,
    options.at || new Date().toISOString()
  ).projection;
  return {
    lesson_id: record.lesson_id,
    input_sha256: projectionInputSha256,
    evidence_json: {
      ...authoritativeLessonEvidence(sourceEvidence),
      ...plainObject(record.derived_evidence),
      ...plainObject(options.derived_evidence),
      projection
    }
  };
}

export async function markLessonProjectionsPending(client, records, options = {}) {
  const mutations = records.map((record) => pendingLessonProjectionMutation(record, options));
  if (!mutations.length) return { updated: 0, lesson_ids: [] };
  const result = await client.query(
    `UPDATE lesson l
     SET vectorize_id = NULL,
         evidence_json = x.evidence_json
     FROM jsonb_to_recordset($1::jsonb) AS x(lesson_id text, evidence_json jsonb)
     WHERE l.lesson_id = x.lesson_id`,
    [JSON.stringify(mutations)]
  );
  if (result.rowCount !== mutations.length) {
    throw new Error(`Lesson projection invalidation updated ${result.rowCount} of ${mutations.length} rows.`);
  }
  return {
    updated: result.rowCount,
    lesson_ids: mutations.map((item) => item.lesson_id)
  };
}
