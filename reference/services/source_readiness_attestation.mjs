const supportedAttestationMethods = new Set([
  "operator_attestation",
  "portfolio_generator_attestation"
]);

export function buildSourceReadinessAttestation({
  sourceSha256,
  method,
  attestedBy,
  origin,
  attestedAt = new Date().toISOString()
}) {
  const normalizedHash = String(sourceSha256 || "").trim().toLowerCase();
  const normalizedMethod = String(method || "").trim();
  const normalizedAttestedBy = String(attestedBy || "").trim();
  const normalizedOrigin = String(origin || "").trim();
  if (!/^[a-f0-9]{64}$/.test(normalizedHash)) {
    throw new Error("Source readiness attestation requires a SHA-256 source hash.");
  }
  if (!supportedAttestationMethods.has(normalizedMethod)) {
    throw new Error(`Unsupported source readiness attestation method: ${normalizedMethod || "<empty>"}.`);
  }
  if (!normalizedAttestedBy) {
    throw new Error("Source readiness attestation requires attestedBy.");
  }
  if (!normalizedOrigin) {
    throw new Error("Source readiness attestation requires origin.");
  }
  const normalizedAttestedAt = new Date(attestedAt).toISOString();
  return {
    schema_version: 1,
    approved: true,
    method: normalizedMethod,
    source_sha256: normalizedHash,
    attested_at: normalizedAttestedAt,
    attested_by: normalizedAttestedBy,
    origin: normalizedOrigin
  };
}

export function sourceReadinessAssurance({
  mq5Sha256,
  sourceVerification,
  sourceVerifiedSha256,
  sourceVerifiedAt,
  validation
}) {
  const currentHash = String(mq5Sha256 || "").trim().toLowerCase();
  const semanticHash = String(sourceVerifiedSha256 || "").trim().toLowerCase();
  const semanticReady = Boolean(
    currentHash
    && sourceVerification?.approved === true
    && sourceVerifiedAt
    && semanticHash === currentHash
  );
  if (semanticReady) {
    return {
      ready: true,
      method: "tiro_semantic_verification",
      source_sha256: currentHash,
      assured_at: sourceVerifiedAt,
      assured_by: sourceVerification?.provider || sourceVerification?.model || "tiro"
    };
  }

  const attestation = validation?.source_readiness_attestation;
  const attestationReady = Boolean(
    currentHash
    && attestation?.approved === true
    && supportedAttestationMethods.has(String(attestation?.method || ""))
    && String(attestation?.source_sha256 || "").trim().toLowerCase() === currentHash
    && String(attestation?.attested_by || "").trim()
    && Number.isFinite(Date.parse(attestation?.attested_at || ""))
  );
  if (attestationReady) {
    return {
      ready: true,
      method: attestation.method,
      source_sha256: currentHash,
      assured_at: attestation.attested_at,
      assured_by: attestation.attested_by,
      origin: attestation.origin || null
    };
  }

  return {
    ready: false,
    method: null,
    source_sha256: currentHash || null,
    reason: "current_source_has_no_valid_semantic_verification_or_attestation"
  };
}
