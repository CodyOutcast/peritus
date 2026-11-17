import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import {
  buildSourceReadinessAttestation,
  sourceReadinessAssurance
} from "../../services/source_readiness_attestation.mjs";

const workspaceRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const hash = "a".repeat(64);
const attestation = buildSourceReadinessAttestation({
  sourceSha256: hash,
  method: "operator_attestation",
  attestedBy: "contract_operator",
  origin: "contract"
});
const operatorReady = sourceReadinessAssurance({
  mq5Sha256: hash,
  validation: { source_readiness_attestation: attestation }
});
if (!operatorReady.ready || operatorReady.method !== "operator_attestation") {
  throw new Error(`Operator attestation was not accepted: ${JSON.stringify(operatorReady)}.`);
}
const changedSource = sourceReadinessAssurance({
  mq5Sha256: "b".repeat(64),
  validation: { source_readiness_attestation: attestation }
});
if (changedSource.ready) {
  throw new Error("An operator attestation must not survive a source hash change.");
}
const semanticReady = sourceReadinessAssurance({
  mq5Sha256: hash,
  sourceVerification: { approved: true, provider: "contract" },
  sourceVerifiedSha256: hash,
  sourceVerifiedAt: new Date().toISOString(),
  validation: {}
});
if (!semanticReady.ready || semanticReady.method !== "tiro_semantic_verification") {
  throw new Error(`Tiro semantic verification stopped satisfying readiness: ${JSON.stringify(semanticReady)}.`);
}

const managementSource = readFileSync(join(workspaceRoot, "services", "management_api", "server.mjs"), "utf8");
const toolsSource = readFileSync(join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs"), "utf8");
const backfillSource = readFileSync(join(workspaceRoot, "scripts", "attest_operator_validated_imports.mjs"), "utf8");
for (const [source, snippet, label] of [
  [managementSource, 'method: "operator_attestation"', "manual upload"],
  [toolsSource, 'method: "portfolio_generator_attestation"', "portfolio generator"],
  [toolsSource, "sourceReadinessAssurance({", "portfolio readiness"],
  [backfillSource, "s.strategy_id LIKE 'MANUAL-%' OR s.strategy_id LIKE 'PORTFOLIO-%'", "scoped backfill"],
  [backfillSource, "Source changed while attesting", "hash-safe backfill"]
]) {
  if (!source.includes(snippet)) throw new Error(`${label} is missing source-readiness attestation support.`);
}

console.log(JSON.stringify({
  ok: true,
  checks: {
    operator_attestation_current_hash: true,
    changed_hash_invalidates_attestation: true,
    semantic_verification_remains_supported: true,
    future_manual_and_portfolio_paths_attest: true
  }
}, null, 2));
