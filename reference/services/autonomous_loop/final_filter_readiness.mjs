import { createHash } from "node:crypto";
import { restoreMissingFilterToggleContract, assertFilterToggleSourceContract } from "../mql5_validation/filter_toggle_contract.mjs";

// A blocked prerequisite is retried only when its source, metadata or setting changes.
export function finalFilterReadinessFingerprint({ source, parameterManifest, filters, enabled }) {
  return createHash("sha256").update(JSON.stringify({ source, parameterManifest, filters, enabled })).digest("hex");
}

export function prepareFinalFilterCandidate(candidate, enabled) {
  if (!candidate.filters?.length) return { candidate, readiness: { status: "not_required" } };
  const blocked = (reason, message) => {
    const error = new Error(`Final filter readiness blocked: ${message}`);
    error.final_filter_readiness = { status: "blocked", reason };
    throw error;
  };
  if (!enabled) blocked("disabled", "filter evaluation is disabled for a filtered candidate.");
  if (/\binput\s+bool\s+UseFilters\s*=\s*false\s*;/i.test(candidate.source)) {
    blocked("source_toggle_contract_missing", "the measured source must keep its filters enabled.");
  }
  let source;
  try {
    // Only diagnostic wiring is recoverable: no enabled filter or signal is rewritten.
    source = restoreMissingFilterToggleContract(candidate.source);
    assertFilterToggleSourceContract(source);
  } catch (error) {
    blocked("source_toggle_contract_missing", error.message);
  }
  const manifest = candidate.parameter_manifest || {};
  const inputs = Array.isArray(manifest.filter_evaluation_inputs) ? manifest.filter_evaluation_inputs : [];
  return {
    candidate: {
      ...candidate, source,
      parameter_manifest: { ...manifest, filter_evaluation_inputs: [...new Set([...inputs, "UseFilters"])] }
    },
    readiness: {
      status: "ready",
      manifest_recovered: !inputs.includes("UseFilters"),
      diagnostic_wiring_restored: source !== candidate.source
    }
  };
}
