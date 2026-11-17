import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { extractJsonObject, ModelJsonParseError, modelOutputSignature } from "../../services/autonomous_loop/model_json.mjs";

const malformedControlCharacter = "{\"source\":\"line one\nline two\tvalue\",\"approved\":true}";
const parsed = extractJsonObject(malformedControlCharacter);

if (parsed.source !== "line one\nline two\tvalue" || parsed.approved !== true) {
  throw new Error(`Control-character JSON recovery failed: ${JSON.stringify(parsed)}`);
}

const fenced = extractJsonObject("```json\n{\"ok\":true}\n```");
if (fenced.ok !== true) throw new Error("Fenced JSON extraction failed.");
for (const invalid of ["null", "true", "0", "[]", '[{"approved":true}]', '{"approved":true}{"approved":false}']) {
  let rejected = false;
  try { extractJsonObject(invalid); } catch (error) { rejected = error instanceof ModelJsonParseError; }
  if (!rejected) throw new Error(`Non-object or ambiguous model output must fail closed: ${invalid}`);
}

const rawSentinel = "raw_provider_payload_marker";
const malformed = `{"source":"${rawSentinel}`;
let signature = null;
try {
  extractJsonObject(malformed);
} catch (error) {
  if (!(error instanceof ModelJsonParseError)) {
    throw new Error(`Malformed JSON should throw ModelJsonParseError, got ${error?.name || typeof error}`);
  }
  signature = error.model_response_signature;
}

if (!signature || signature.sha256_16 !== modelOutputSignature(malformed).sha256_16) {
  throw new Error(`Malformed JSON signature missing expected hash: ${JSON.stringify(signature)}`);
}
if (JSON.stringify(signature).includes(rawSentinel)) {
  throw new Error(`Malformed JSON signature leaked raw provider output: ${JSON.stringify(signature)}`);
}
if (signature.char_count !== malformed.length || signature.object_opens !== 1 || signature.object_closes !== 0) {
  throw new Error(`Malformed JSON signature missing shape diagnostics: ${JSON.stringify(signature)}`);
}

const runnerSource = readFileSync(resolve("services/autonomous_loop/runner.mjs"), "utf8");
const managementSource = readFileSync(resolve("services/management_api/server.mjs"), "utf8");
if (!runnerSource.includes('extractJsonObject, ModelJsonParseError, modelOutputSignature')) {
  throw new Error("The autonomous runner must import ModelJsonParseError before using it in response recovery.");
}
if (
  !runnerSource.includes('TIRO_AUTONOMOUS_MQL5_SEMANTIC_FLASH_PREFLIGHT_MAX_TOKENS", 30000') ||
  !runnerSource.includes('TIRO_AUTONOMOUS_MQL5_SEMANTIC_REVIEW_MAX_TOKENS", 30000')
) {
  throw new Error("Semantic review token defaults should be 30k before bounded length recovery.");
}
if (
  !runnerSource.includes("function modelTruncationMessage") ||
  !runnerSource.includes("modelTokenLimitEnvForPurpose") ||
  !runnerSource.includes("function modelRequestSignature") ||
  !runnerSource.includes("function modelTransportError") ||
  !runnerSource.includes("function modelMissingContentRecovery") ||
  !runnerSource.includes("modelThinkingEffortForPurpose(purpose, legacyRole)") ||
  !runnerSource.includes("deepSeekThinkingRequestFields(modelConfig.provider, modelConfig.thinking_effort)") ||
  !runnerSource.includes('retry_event: "model.call_empty_retry"') ||
  !runnerSource.includes("no_response_received") ||
  !managementSource.includes("modelProblemPurpose") ||
  !managementSource.includes("modelResponseSignatureBrief") ||
  !managementSource.includes("modelRequestSignatureBrief") ||
  !managementSource.includes("TIRO_AUTONOMOUS_MQL5_SEMANTIC_FLASH_PREFLIGHT_MAX_TOKENS")
) {
  throw new Error("Model diagnostics should be purpose-aware, disable hidden reasoning for Flash preflight, and include redacted request/response signatures in logs and operator summaries.");
}

console.log(JSON.stringify({
  ok: true,
  recovered_unescaped_control_characters: true,
  fenced_json_supported: true,
  redacted_malformed_signature: true,
  purpose_aware_truncation_diagnostics: true,
  transport_failure_signatures: true
}, null, 2));
