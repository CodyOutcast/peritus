export function portfolioEvidenceFreshness(series, options = {}) {
  const maxAgeHours = Math.max(1, Number(options.maxAgeHours || 24 * 7));
  const nowMs = Number.isFinite(Number(options.nowMs)) ? Number(options.nowMs) : Date.now();
  const cutoffDate = new Date(nowMs - maxAgeHours * 60 * 60 * 1000).toISOString().slice(0, 10);
  const coverageToDate = dateOnly(series?.to_date);
  const updatedAtMs = Date.parse(series?.updated_at || "");

  if (!coverageToDate) {
    return {
      due: true,
      reason: "evidence_coverage_missing",
      coverage_to_date: null,
      cutoff_date: cutoffDate,
      updated_at: Number.isFinite(updatedAtMs) ? new Date(updatedAtMs).toISOString() : null
    };
  }

  const due = coverageToDate < cutoffDate;
  return {
    due,
    reason: due ? "evidence_coverage_stale" : "weekly_evidence_fresh",
    coverage_to_date: coverageToDate,
    cutoff_date: cutoffDate,
    updated_at: Number.isFinite(updatedAtMs) ? new Date(updatedAtMs).toISOString() : null
  };
}

export function portfolioEvidenceTargetDate(explicitValue, nowMs = Date.now()) {
  const explicit = dateOnly(explicitValue);
  if (explicit) return explicit;
  if (String(explicitValue || "").trim()) {
    throw new Error(`Invalid explicit portfolio evidence target date: ${explicitValue}`);
  }
  const date = new Date(nowMs);
  if (!Number.isFinite(date.getTime())) throw new Error("Invalid portfolio evidence target time.");
  return date.toISOString().slice(0, 10);
}

function dateOnly(value) {
  const match = String(value || "").trim().match(/^(\d{4})[.-](\d{2})[.-](\d{2})/);
  if (!match) return null;
  const result = `${match[1]}-${match[2]}-${match[3]}`;
  const parsed = new Date(`${result}T00:00:00.000Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === result ? result : null;
}
