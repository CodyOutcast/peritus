import { createHash } from "node:crypto";

function plainObject(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

function canonicalJsonValue(value) {
  if (Array.isArray(value)) return value.map(canonicalJsonValue);
  if (!value || typeof value !== "object") return value;
  return Object.fromEntries(
    Object.keys(value).sort().map((key) => [key, canonicalJsonValue(value[key])])
  );
}

export function canonicalJsonSha256(value) {
  return createHash("sha256").update(JSON.stringify(canonicalJsonValue(value))).digest("hex");
}

export function authoritativeLessonEvidence(value) {
  const evidence = { ...plainObject(value) };
  delete evidence.projection;
  delete evidence.cos_uri;
  delete evidence.learning_profile;
  delete evidence.embedding_text_sha256;
  delete evidence.vectorize_mutation_id;
  return evidence;
}

export function lessonProjectionInputSha256(record) {
  const input = canonicalJsonValue({
    lesson_id: record.lesson_id,
    strategy_id: record.strategy_id || null,
    variant_id: record.variant_id || null,
    text: record.text,
    tags: Array.isArray(record.tags) ? record.tags : [],
    alpha_signature: plainObject(record.alpha_signature),
    similar_strategy_ids: Array.isArray(record.similar_strategy_ids) ? record.similar_strategy_ids : [],
    duplicate_alpha_verdict: record.duplicate_alpha_verdict || "",
    confidence: record.confidence || "observed_once",
    evidence: authoritativeLessonEvidence(record.evidence)
  });
  return canonicalJsonSha256(input);
}

export function adoptedLessonProjection(inputSha256, at) {
  return {
    status: "completed",
    input_sha256: inputSha256,
    attempts: 0,
    completed_at: at,
    adopted_existing_at: at
  };
}

export function pendingLessonProjection(previousValue, inputSha256, vectorizeId, at) {
  const previous = plainObject(previousValue);
  const current = previous.status === "completed"
    && previous.input_sha256 === inputSha256
    && Boolean(vectorizeId);
  if (current) return { current: true, projection: previous };
  const sameInput = previous.input_sha256 === inputSha256;
  return {
    current: false,
    projection: {
      status: "pending",
      input_sha256: inputSha256,
      attempts: sameInput ? Math.max(0, Number(previous.attempts || 0)) : 0,
      pending_since: sameInput ? previous.pending_since || at : at
    }
  };
}

export function completedLessonProjection(previousValue, at) {
  const completed = {
    ...plainObject(previousValue),
    status: "completed",
    attempts: Math.max(0, Number(plainObject(previousValue).attempts || 0)) + 1,
    last_attempt_at: at,
    completed_at: at
  };
  delete completed.last_error;
  return completed;
}

export function failedLessonProjection(previousValue, error, at) {
  return {
    ...plainObject(previousValue),
    status: "failed",
    attempts: Math.max(0, Number(plainObject(previousValue).attempts || 0)) + 1,
    last_attempt_at: at,
    last_error: String(error || "Projection failed.").slice(0, 700)
  };
}
