import {
  STRATEGY_FAMILIES,
  canonicalStrategyFamily
} from "../strategy_family_classifier.mjs";

export const DEFAULT_SEARCH_FAMILIES = [...STRATEGY_FAMILIES];
export const SEARCH_ALLOCATION_MODES = Object.freeze({
  EXPLOIT: "exploit",
  COVERAGE: "coverage",
  MECHANISM_DISCOVERY: "mechanism_discovery"
});
const SEARCH_ALLOCATION_WINDOW = 100;
const EXPLOIT_COMPETITIVE_SCORE_BAND_PCT = 15;
const EXPLOIT_SATURATION_WINDOW = 30;
const EXPLOIT_SATURATION_MIN_SELECTIONS = 12;
const EXPLOIT_SATURATION_DUPLICATE_RATE = 0.60;

export function exploitSaturationWindow(coveragePct = 30, mechanismDiscoveryPct = 10) {
  const coverageSlots = Math.floor(normalizedPct(coveragePct));
  const discoverySlots = Math.min(100 - coverageSlots, Math.floor(normalizedPct(mechanismDiscoveryPct)));
  const exploitSlots = 100 - coverageSlots - discoverySlots;
  // Preserve the sampling depth of 30 allocations at the original 60% exploitation share.
  return exploitSlots > 0
    ? Math.ceil(EXPLOIT_SATURATION_WINDOW * 60 / exploitSlots)
    : EXPLOIT_SATURATION_WINDOW;
}

function normalizedList(values, transform = (value) => value) {
  return [...new Set((Array.isArray(values) ? values : [])
    .map((value) => transform(String(value || "").trim()))
    .filter(Boolean))];
}

function normalizedPct(value) {
  return Math.max(0, Math.min(100, Number(value) || 0));
}

function allocationWindowPosition(allocationNumber) {
  const allocation = Math.max(1, Math.trunc(Number(allocationNumber) || 1));
  return ((allocation - 1) % SEARCH_ALLOCATION_WINDOW) + 1;
}

function mechanismDiscoverySlots(coveragePct, mechanismDiscoveryPct) {
  const coverageSlots = new Set(
    Array.from({ length: SEARCH_ALLOCATION_WINDOW }, (_, index) => index + 1)
      .filter((allocationNumber) => scheduledCoverageOrdinal(allocationNumber, coveragePct) !== null)
  );
  const discoveryCount = Math.min(
    SEARCH_ALLOCATION_WINDOW - coverageSlots.size,
    Math.floor(normalizedPct(mechanismDiscoveryPct))
  );
  if (!discoveryCount) return [];

  const availableSlots = Array.from(
    { length: SEARCH_ALLOCATION_WINDOW },
    (_, index) => index + 1
  ).filter((slot) => !coverageSlots.has(slot));
  const selectedSlots = [];

  for (let ordinal = 0; ordinal < discoveryCount; ordinal += 1) {
    const idealSlot = ((ordinal + 0.5) * SEARCH_ALLOCATION_WINDOW) / discoveryCount;
    availableSlots.sort((left, right) =>
      Math.abs(left - idealSlot) - Math.abs(right - idealSlot) ||
      left - right
    );
    selectedSlots.push(availableSlots.shift());
  }

  return selectedSlots.sort((left, right) => left - right);
}

export function scheduledCoverageOrdinal(allocationNumber, coveragePct) {
  const allocation = Math.max(1, Math.trunc(Number(allocationNumber) || 1));
  const pct = normalizedPct(coveragePct);
  const completedSlots = Math.floor((allocation * pct) / 100);
  const previousSlots = Math.floor(((allocation - 1) * pct) / 100);
  return completedSlots > previousSlots ? completedSlots - 1 : null;
}

export function scheduledMechanismDiscoveryOrdinal(
  allocationNumber,
  mechanismDiscoveryPct,
  coveragePct
) {
  const allocation = Math.max(1, Math.trunc(Number(allocationNumber) || 1));
  const slots = mechanismDiscoverySlots(coveragePct, mechanismDiscoveryPct);
  const slotIndex = slots.indexOf(allocationWindowPosition(allocation));
  if (slotIndex === -1) return null;
  const completedWindows = Math.floor((allocation - 1) / SEARCH_ALLOCATION_WINDOW);
  return completedWindows * slots.length + slotIndex;
}

export function scheduledSearchAllocationMode({
  allocationNumber,
  coveragePct,
  mechanismDiscoveryPct
}) {
  if (scheduledCoverageOrdinal(allocationNumber, coveragePct) !== null) {
    return SEARCH_ALLOCATION_MODES.COVERAGE;
  }
  if (
    scheduledMechanismDiscoveryOrdinal(
      allocationNumber,
      mechanismDiscoveryPct,
      coveragePct
    ) !== null
  ) {
    return SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY;
  }
  return SEARCH_ALLOCATION_MODES.EXPLOIT;
}

export function selectCoverageSearchCell({
  allocationNumber,
  coveragePct,
  symbols,
  timeframes,
  families = DEFAULT_SEARCH_FAMILIES,
  assetEvidence = null,
  minBroadEvidencePerAsset = 0,
  minPrimaryBroadEvidencePerAsset = 0
}) {
  const coverageOrdinal = scheduledCoverageOrdinal(allocationNumber, coveragePct);
  if (coverageOrdinal === null) return null;

  const assets = normalizedList(symbols, (value) => value.toUpperCase());
  const frames = normalizedList(timeframes, (value) => value.toUpperCase());
  const strategyFamilies = normalizedList(families, canonicalStrategyFamily);
  if (!assets.length || !frames.length || !strategyFamilies.length) return null;

  const scheduledAssetIndex = coverageOrdinal % assets.length;
  const evidenceFloor = Math.max(0, Math.trunc(Number(minBroadEvidencePerAsset) || 0));
  const primaryEvidenceFloor = Math.max(0, Math.trunc(Number(minPrimaryBroadEvidencePerAsset) || 0));
  const evidenceAvailable = Array.isArray(assetEvidence);
  const evidenceByAsset = new Map(
    (evidenceAvailable ? assetEvidence : [])
      .map((row) => {
        const asset = String(row?.asset || "").trim().toUpperCase();
        if (!asset) return null;
        return [asset, {
          valid_broad_tests: Math.max(0, Math.trunc(Number(row?.valid_broad_tests) || 0)),
          primary_broad_tests: Math.max(0, Math.trunc(Number(row?.primary_broad_tests) || 0)),
          transferability_broad_tests: Math.max(0, Math.trunc(Number(row?.transferability_broad_tests) || 0)),
          unattributed_broad_tests: Math.max(0, Math.trunc(Number(row?.unattributed_broad_tests) || 0)),
          last_valid_broad_at: row?.last_valid_broad_at || null,
          last_primary_broad_at: row?.last_primary_broad_at || null
        }];
      })
      .filter(Boolean)
  );
  const evidenceCandidates = assets.map((asset, assetIndex) => {
    const evidence = evidenceByAsset.get(asset) || {
      valid_broad_tests: 0,
      primary_broad_tests: 0,
      transferability_broad_tests: 0,
      unattributed_broad_tests: 0,
      last_valid_broad_at: null,
      last_primary_broad_at: null
    };
    const primaryDeficit = Math.max(0, primaryEvidenceFloor - evidence.primary_broad_tests);
    const parsedLastValidAt = Date.parse((primaryDeficit > 0 ? evidence.last_primary_broad_at : evidence.last_valid_broad_at) || "");
    return {
      asset,
      assetIndex,
      ...evidence,
      totalDeficit: Math.max(0, evidenceFloor - evidence.valid_broad_tests),
      primaryDeficit,
      deficit: Math.max(0, evidenceFloor - evidence.valid_broad_tests, primaryEvidenceFloor - evidence.primary_broad_tests),
      lastValidAtMs: Number.isFinite(parsedLastValidAt) ? parsedLastValidAt : Number.NEGATIVE_INFINITY,
      scheduledDistance: (assetIndex - scheduledAssetIndex + assets.length) % assets.length
    };
  });
  const deficitCandidates = evidenceAvailable && (evidenceFloor > 0 || primaryEvidenceFloor > 0)
    ? evidenceCandidates
      .filter((candidate) => candidate.deficit > 0)
      .sort((left, right) =>
        right.deficit - left.deficit ||
        left.lastValidAtMs - right.lastValidAtMs ||
        left.scheduledDistance - right.scheduledDistance
      )
    : [];
  const selectedEvidence = deficitCandidates[0] || evidenceCandidates[scheduledAssetIndex];
  const asset = selectedEvidence.asset;
  const strategyFamily = strategyFamilies[coverageOrdinal % strategyFamilies.length];
  const timeframeIndex = (coverageOrdinal + Math.floor(coverageOrdinal / strategyFamilies.length)) % frames.length;
  const timeframe = frames[timeframeIndex];

  return {
    asset,
    timeframe,
    strategy_family: strategyFamily,
    cell_id: [asset, timeframe, strategyFamily].join("|"),
    coverage_ordinal: coverageOrdinal,
    mode: "coverage",
    reason: deficitCandidates.length
      ? selectedEvidence.primaryDeficit > 0 ? "primary_evidence_coverage_deficit" : "evidence_coverage_deficit"
      : "scheduled_diversity_floor",
    coverage_evidence_available: evidenceAvailable,
    coverage_evidence_floor: evidenceFloor,
    coverage_primary_evidence_floor: primaryEvidenceFloor,
    coverage_primary_evidence_deficit: evidenceAvailable ? selectedEvidence.primaryDeficit : null,
    coverage_total_evidence_deficit: evidenceAvailable ? selectedEvidence.totalDeficit : null,
    coverage_valid_broad_tests: evidenceAvailable ? selectedEvidence.valid_broad_tests : null,
    coverage_evidence_deficit: evidenceAvailable ? selectedEvidence.deficit : null,
    coverage_primary_broad_tests: evidenceAvailable ? selectedEvidence.primary_broad_tests : null,
    coverage_transferability_broad_tests: evidenceAvailable ? selectedEvidence.transferability_broad_tests : null,
    coverage_unattributed_broad_tests: evidenceAvailable ? selectedEvidence.unattributed_broad_tests : null,
    coverage_last_valid_broad_at: evidenceAvailable ? selectedEvidence.last_valid_broad_at : null,
    coverage_last_primary_broad_at: evidenceAvailable ? selectedEvidence.last_primary_broad_at : null
  };
}

function numericCellValue(cell, key, fallback = 0) {
  const value = Number(cell?.[key]);
  return Number.isFinite(value) ? value : fallback;
}

function compareSearchCells(left, right) {
  const scoreDifference =
    numericCellValue(right, "score", Number.NEGATIVE_INFINITY) -
    numericCellValue(left, "score", Number.NEGATIVE_INFINITY);
  if (scoreDifference) return scoreDifference;

  const broadPassRateDifference =
    numericCellValue(right, "broad_pass_rate") -
    numericCellValue(left, "broad_pass_rate");
  if (broadPassRateDifference) return broadPassRateDifference;

  const attemptsDifference =
    numericCellValue(right, "attempts") -
    numericCellValue(left, "attempts");
  if (attemptsDifference) return attemptsDifference;

  const leftId = String(left?.cell_id || "");
  const rightId = String(right?.cell_id || "");
  return leftId < rightId ? -1 : leftId > rightId ? 1 : 0;
}

function recentAllocationCellId(entry) {
  if (typeof entry === "string") return entry.trim();
  return String(entry?.cell_id || entry?.selected_cell?.cell_id || "").trim();
}

function recentAllocationAsset(entry) {
  const cellId = recentAllocationCellId(entry);
  return cellId.split("|")[0]?.trim().toUpperCase() || "";
}

function cellAsset(cell) {
  return String(cell?.asset || String(cell?.cell_id || "").split("|")[0] || "")
    .trim()
    .toUpperCase();
}

function scoreBandCells(ranked, scoreBandPct) {
  const leader = ranked[0];
  if (!leader) return [];
  const leaderScore = Number(leader.score);
  const minimumScore = leaderScore - Math.abs(leaderScore) * (normalizedPct(scoreBandPct) / 100);
  return ranked.filter((cell) => Number(cell.score) >= minimumScore);
}

function lastUsedIndexByAsset(recentAllocations, mode = "") {
  const indexes = new Map();
  for (const [index, entry] of (Array.isArray(recentAllocations) ? recentAllocations : []).entries()) {
    if (mode && typeof entry === "object" && entry?.mode && entry.mode !== mode) continue;
    const asset = recentAllocationAsset(entry);
    if (asset) indexes.set(asset, index);
  }
  return indexes;
}

export function selectExploitSearchCell({ cells, recentAllocations = [], coveragePct = 30, mechanismDiscoveryPct = 10, nowMs = Date.now() }) {
  const allRanked = (Array.isArray(cells) ? cells : [])
    .filter((cell) => cell?.cell_id && Number.isFinite(Number(cell.score)))
    .slice()
    .sort(compareSearchCells);
  const originalLeader = allRanked[0];
  const ranked = allRanked.filter(cell => {
    const until = Date.parse(cell.forward_failure_evidence?.cooldown_until || "");
    return !Number.isFinite(until) || until <= nowMs;
  });
  if (!ranked.length && originalLeader) {
    // Discovery remains available when every measured exploitation cell is cooling.
    return { ...selectMechanismDiscoverySearchCell({ cells: allRanked, recentAllocations }),
      reason: "forward_failure_all_cells_discovery", leader_cell_id: originalLeader.cell_id,
      forward_failure_rotation: originalLeader.forward_failure_evidence };
  }
  const leader = ranked[0];
  if (!leader) return null;
  const forwardRotated = leader.cell_id !== originalLeader.cell_id;

  const saturationWindow = exploitSaturationWindow(coveragePct, mechanismDiscoveryPct);
  const recentWindow = (Array.isArray(recentAllocations) ? recentAllocations : [])
    .slice(-saturationWindow);
  const leaderRecent = recentWindow.filter((entry) => recentAllocationCellId(entry) === leader.cell_id);
  const duplicateCount = leaderRecent.filter((entry) => entry?.outcome === "duplicate_block").length;
  const duplicateRate = leaderRecent.length ? duplicateCount / leaderRecent.length : 0;
  const saturated =
    leaderRecent.length >= EXPLOIT_SATURATION_MIN_SELECTIONS
    && duplicateRate >= EXPLOIT_SATURATION_DUPLICATE_RATE;
  const competitive = scoreBandCells(ranked, EXPLOIT_COMPETITIVE_SCORE_BAND_PCT);

  if (!saturated || competitive.length < 2) {
    return {
      ...leader,
      mode: SEARCH_ALLOCATION_MODES.EXPLOIT,
      reason: forwardRotated ? "forward_failure_rotation" : null,
      leader_cell_id: originalLeader.cell_id,
      forward_failure_rotation: forwardRotated ? originalLeader.forward_failure_evidence : null,
      competitive_cell_count: competitive.length,
      competitive_score_band_pct: EXPLOIT_COMPETITIVE_SCORE_BAND_PCT,
      saturation_triggered: false,
      saturation_recent_selections: leaderRecent.length,
      saturation_duplicate_rate: Number(duplicateRate.toFixed(6)),
      saturation_window: saturationWindow
    };
  }

  const lastUsedAsset = lastUsedIndexByAsset(recentAllocations);
  const rotated = competitive
    .filter((cell) => cell.cell_id !== leader.cell_id)
    .sort((left, right) => {
      const leftIndex = lastUsedAsset.get(cellAsset(left)) ?? -1;
      const rightIndex = lastUsedAsset.get(cellAsset(right)) ?? -1;
      return leftIndex - rightIndex || compareSearchCells(left, right);
    })[0];

  return {
    ...(rotated || leader),
    mode: SEARCH_ALLOCATION_MODES.EXPLOIT,
    reason: rotated ? "duplicate_saturation_rotation" : forwardRotated ? "forward_failure_rotation" : null,
    leader_cell_id: originalLeader.cell_id,
    forward_failure_rotation: forwardRotated ? originalLeader.forward_failure_evidence : null,
    competitive_cell_count: competitive.length,
    competitive_score_band_pct: EXPLOIT_COMPETITIVE_SCORE_BAND_PCT,
    saturation_triggered: Boolean(rotated),
    saturation_recent_selections: leaderRecent.length,
    saturation_duplicate_rate: Number(duplicateRate.toFixed(6)),
    saturation_window: saturationWindow
  };
}

export function selectMechanismDiscoverySearchCell({
  cells,
  recentAllocations = [],
  lastDiscoveryAllocationByAsset = null
}) {
  const ranked = (Array.isArray(cells) ? cells : [])
    .filter((cell) => cell?.cell_id && Number.isFinite(Number(cell.score)))
    .slice()
    .sort(compareSearchCells);
  if (!ranked.length) return null;

  const leader = ranked[0];
  const bestCellByAsset = new Map();
  for (const cell of ranked) {
    const asset = cellAsset(cell);
    if (asset && !bestCellByAsset.has(asset)) bestCellByAsset.set(asset, cell);
  }
  const lastUsedAsset = lastDiscoveryAllocationByAsset && typeof lastDiscoveryAllocationByAsset === "object"
    ? new Map(Object.entries(lastDiscoveryAllocationByAsset)
      .filter(([, allocation]) => Number.isFinite(Number(allocation)) && Number(allocation) > 0)
      .map(([asset, allocation]) => [asset.trim().toUpperCase(), Number(allocation)]))
    : lastUsedIndexByAsset(recentAllocations, SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY);
  const assetCandidates = [...bestCellByAsset.values()];
  const leastRecent = assetCandidates.slice().sort((left, right) => {
    const leftIndex = lastUsedAsset.get(cellAsset(left)) ?? -1;
    const rightIndex = lastUsedAsset.get(cellAsset(right)) ?? -1;
    return leftIndex - rightIndex || compareSearchCells(left, right);
  })[0] || leader;
  const selectedAssetWasUnseen = !lastUsedAsset.has(cellAsset(leastRecent));

  return {
    ...leastRecent,
    mode: SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY,
    reason: selectedAssetWasUnseen ? "asset_rotation_unseen" : "asset_rotation_least_recent",
    discovery_asset_count: assetCandidates.length,
    leader_cell_id: leader.cell_id
  };
}

export function discoveryAllocationHistory(recentAllocations = []) {
  const history = {};
  for (const [index, entry] of recentAllocations.entries()) {
    if (entry?.mode !== SEARCH_ALLOCATION_MODES.MECHANISM_DISCOVERY) continue;
    const asset = recentAllocationAsset(entry);
    const allocation = Number(entry.allocation_number) || index + 1;
    if (asset && Number.isFinite(allocation) && allocation > 0) history[asset] = allocation;
  }
  return history;
}
