import { createHash } from "node:crypto";
import { existsSync, readFileSync, renameSync, writeFileSync, mkdirSync, unlinkSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { publicContentSha256, validateWebsitePublication } from "./publication_schema.mjs";

const ACTIVE_POINTER = "active.json";

export class SnapshotUnavailableError extends Error {
  constructor(message = "No valid website runtime projection is available.") {
    super(message);
    this.name = "SnapshotUnavailableError";
  }
}

export function createPublicationStore({ root, destinationHosts = [], mediaHosts = [] }) {
  const publicationRoot = resolve(root);
  let cachedPointer = null;
  let cachedSnapshot = null;

  return {
    root: publicationRoot,
    loadActive() {
      try {
        const pointerPath = join(publicationRoot, ACTIVE_POINTER);
        if (!existsSync(pointerPath)) throw new SnapshotUnavailableError();
        let pointerText;
        let pointer;
        pointerText = readFileSync(pointerPath, "utf8");
        if (pointerText === cachedPointer && cachedSnapshot) return cachedSnapshot;
        pointer = JSON.parse(pointerText);
        if (!/^pub_[a-zA-Z0-9_-]{8,80}$/.test(String(pointer?.publication_id || ""))) throw new SnapshotUnavailableError();
        const snapshotPath = join(publicationRoot, "publications", `${pointer.publication_id}.json`);
        const snapshot = validateWebsitePublication(JSON.parse(readFileSync(snapshotPath, "utf8")), { destinationHosts, mediaHosts, allowLegacySingleTrackRecordCount: true });
        if (snapshot.publication.publication_id !== pointer.publication_id || snapshot.publication.state !== "active") throw new SnapshotUnavailableError();
        if (snapshot.publication.content_sha256 !== publicContentSha256(snapshot)) throw new SnapshotUnavailableError();

        cachedPointer = pointerText;
        cachedSnapshot = deepFreeze(snapshot);
        return cachedSnapshot;
      } catch {
        // Once this process has validated a runtime projection, a transient or
        // partial publisher failure must not take the public site down.
        if (cachedSnapshot) return cachedSnapshot;
        throw new SnapshotUnavailableError();
      }
    },
    clearCache() {
      cachedPointer = null;
      cachedSnapshot = null;
    }
  };
}

export function activatePublication({ root, snapshot, privateManifest = null, approvedBy, destinationHosts = [], mediaHosts = [] }) {
  if (!approvedBy?.trim()) throw new Error("approvedBy is required for activation.");
  if (!snapshot || !["draft", "approved"].includes(snapshot.publication?.state)) throw new Error("Only draft or approved publications can be activated.");
  const now = new Date().toISOString();
  const candidate = structuredClone(snapshot);
  candidate.publication.state = "active";
  candidate.publication.approved_at ||= now;
  candidate.publication.published_at = now;
  candidate.publication.approved_by = approvedBy.trim();
  candidate.publication.content_sha256 = publicContentSha256(candidate);
  const validated = validateWebsitePublication(candidate, { destinationHosts, mediaHosts });
  validateActivationChronology(validated);
  validatePrivateManifest(validated, privateManifest);

  const publicationRoot = resolve(root);
  const previous = readActiveForPublisher(publicationRoot, destinationHosts, mediaHosts);
  validateCumulativeFootprint(previous, validated);
  const diff = describePublicationDiff(previous, validated);
  const publicationPath = join(publicationRoot, "publications", `${validated.publication.publication_id}.json`);
  const manifestPath = validated.publication.private_manifest_sha256
    ? join(publicationRoot, "manifests", `${validated.publication.publication_id}.private.json`)
    : null;
  mkdirSync(dirname(publicationPath), { recursive: true });
  const pointerPath = join(publicationRoot, ACTIVE_POINTER);
  const temporaryPointer = `${pointerPath}.${process.pid}.${Date.now()}.tmp`;
  try {
    if (manifestPath) {
      mkdirSync(dirname(manifestPath), { recursive: true });
      writeFileSync(manifestPath, `${JSON.stringify(privateManifest, null, 2)}\n`, { encoding: "utf8", flag: "wx", mode: 0o600 });
    }
    writeFileSync(publicationPath, `${JSON.stringify(validated, null, 2)}\n`, { encoding: "utf8", flag: "wx", mode: 0o600 });
    writeFileSync(temporaryPointer, `${JSON.stringify({ publication_id: validated.publication.publication_id })}\n`, { encoding: "utf8", mode: 0o600 });
    atomicReplace(temporaryPointer, pointerPath);
  } catch (error) {
    removeIfPresent(temporaryPointer);
    removeIfPresent(publicationPath);
    if (manifestPath) removeIfPresent(manifestPath);
    throw error;
  }
  return {
    publication_id: validated.publication.publication_id,
    publication_path: publicationPath,
    manifest_path: manifestPath,
    pointer_path: pointerPath,
    diff,
    private_diff: privateManifest ? {
      exceptional_suppression_count: privateManifest.eligibility?.exceptional_suppression_count || 0,
      exceptional_suppressions: privateManifest.eligibility?.exceptional_suppressions || []
    } : null
  };
}

export function rollbackPublication({ root, publicationId, destinationHosts = [], mediaHosts = [] }) {
  if (!/^pub_[a-zA-Z0-9_-]{8,80}$/.test(String(publicationId || ""))) throw new Error("Invalid publication ID.");
  const publicationRoot = resolve(root);
  const publicationPath = join(publicationRoot, "publications", `${publicationId}.json`);
  const snapshot = validateWebsitePublication(JSON.parse(readFileSync(publicationPath, "utf8")), { destinationHosts, mediaHosts, allowLegacySingleTrackRecordCount: true });
  if (snapshot.publication.state !== "active" || snapshot.publication.content_sha256 !== publicContentSha256(snapshot)) {
    throw new Error("Rollback target is not a valid previously active publication.");
  }
  if (snapshot.publication.private_manifest_sha256) {
    const manifestPath = join(publicationRoot, "manifests", `${publicationId}.private.json`);
    const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
    validatePrivateManifest(snapshot, manifest);
  }
  const pointerPath = join(publicationRoot, ACTIVE_POINTER);
  const temporaryPointer = `${pointerPath}.${process.pid}.${Date.now()}.tmp`;
  try {
    writeFileSync(temporaryPointer, `${JSON.stringify({ publication_id: publicationId })}\n`, { encoding: "utf8", mode: 0o600 });
    atomicReplace(temporaryPointer, pointerPath);
  } catch (error) {
    removeIfPresent(temporaryPointer);
    throw error;
  }
  return { publication_id: publicationId, pointer_path: pointerPath };
}

function validateActivationChronology(snapshot) {
  const header = snapshot.publication;
  if (!header.approved_at || !header.published_at || !header.approved_by) throw new Error("Approval metadata is incomplete.");
  const dataAsOf = Date.parse(header.data_as_of);
  const publishedAt = Date.parse(header.published_at);
  const staleAfter = Date.parse(header.stale_after);
  if (dataAsOf > publishedAt) throw new Error("data_as_of must not be later than published_at.");
  if (publishedAt >= staleAfter) throw new Error("stale_after must be later than published_at.");
}

function validatePrivateManifest(snapshot, manifest) {
  const expected = snapshot.publication.private_manifest_sha256;
  if (!expected) {
    if (manifest) throw new Error("A legacy publication cannot attach an unreferenced private manifest.");
    return;
  }
  if (!manifest || manifest.publication_id !== snapshot.publication.publication_id) {
    throw new Error("The private publication manifest is missing or belongs to another publication.");
  }
  const actual = createHash("sha256").update(JSON.stringify(manifest)).digest("hex");
  if (actual !== expected) throw new Error("The private publication manifest checksum is invalid.");
  const publicByKey = new Map(snapshot.overview.research_footprint.map((item) => [item.key, item]));
  const provenanceRecords = manifest.research_footprint || [];
  const requiredKeys = ["strategies_evaluated", "completed_backtest_runs", "test_months_analyzed", "correlation_pairs_analyzed"];
  if (provenanceRecords.length < requiredKeys.length
      || requiredKeys.some((key, index) => provenanceRecords[index]?.key !== key)) {
    throw new Error("The private publication manifest lacks required research-footprint provenance.");
  }
  const seenKeys = new Set();
  for (const provenance of provenanceRecords) {
    if (seenKeys.has(provenance.key)) throw new Error(`Research footprint provenance is duplicated for ${provenance.key}.`);
    seenKeys.add(provenance.key);
    if (!/^[a-f0-9]{64}$/.test(String(provenance.query_sha256 || "")) || !String(provenance.source_version || "").trim()) {
      throw new Error(`Research footprint provenance source metadata is invalid for ${provenance.key}.`);
    }
    if (!Number.isSafeInteger(provenance.raw_value) || provenance.raw_value < 0) {
      throw new Error(`Research footprint provenance raw value is invalid for ${provenance.key}.`);
    }
    const item = publicByKey.get(provenance.key);
    if (!item || item.value !== provenance.public_value || item.precision !== provenance.precision || item.through !== provenance.through) {
      throw new Error(`Research footprint provenance does not reproduce ${provenance.key}.`);
    }
    const steps = { exact: 1, nearest_10: 10, nearest_100: 100, nearest_1000: 1000 };
    const step = steps[provenance.precision];
    const expectedValue = Math.floor((provenance.raw_value + step / 2) / step) * step;
    if (expectedValue !== provenance.public_value) throw new Error(`Research footprint rounding does not reproduce ${provenance.key}.`);
  }
  const eligibility = manifest.eligibility || {};
  if (eligibility.public_count + eligibility.exceptional_suppression_count !== eligibility.eligible_count) {
    throw new Error("Private eligibility reconciliation is inconsistent.");
  }
  if (eligibility.public_count !== snapshot.strategies.length) throw new Error("Private and public strategy counts do not reconcile.");
  const suppressions = eligibility.exceptional_suppressions || [];
  if (suppressions.length !== eligibility.exceptional_suppression_count) throw new Error("Private exceptional-suppression details are incomplete.");
  if (new Set(suppressions.map((item) => item.strategy_id)).size !== suppressions.length
      || suppressions.some((item) => !String(item.private_reason || "").trim() || !String(item.approved_by || "").trim() || !Number.isFinite(Date.parse(item.approved_at)))) {
    throw new Error("Private exceptional-suppression approval metadata is invalid.");
  }
}

export function describePublicationDiff(previous, next) {
  return {
    from_publication_id: previous?.publication.publication_id || null,
    to_publication_id: next.publication.publication_id,
    strategies: diffEntries(previous?.strategies || [], next.strategies),
    products: diffEntries(previous?.products || [], next.products),
    overview_changed: !sameJson(previous?.overview, next.overview),
    correlations_changed: !sameJson(previous?.correlations, next.correlations),
    methodology_changed: !sameJson(previous?.methodology, next.methodology)
  };
}

function readActiveForPublisher(root, destinationHosts, mediaHosts) {
  const pointerPath = join(root, ACTIVE_POINTER);
  if (!existsSync(pointerPath)) return null;
  let pointer;
  try { pointer = JSON.parse(readFileSync(pointerPath, "utf8")); }
  catch { throw new Error("The existing active publication pointer is invalid; activation was not attempted."); }
  if (!/^pub_[a-zA-Z0-9_-]{8,80}$/.test(String(pointer?.publication_id || ""))) throw new Error("The existing active publication pointer is invalid; activation was not attempted.");
  const path = join(root, "publications", `${pointer.publication_id}.json`);
  let snapshot;
  try {
    const stored = JSON.parse(readFileSync(path, "utf8"));
    try {
      snapshot = validateWebsitePublication(stored, { destinationHosts, mediaHosts, allowLegacySingleTrackRecordCount: true });
    } catch (error) {
      // A strict new validator must be able to replace the last-known-good
      // snapshot that exposed the correlation-date defect it now rejects.
      // No other validation failure receives this one-way migration allowance.
      if (!isReplaceableLegacyCorrelationDateSnapshot(stored, error)) throw error;
      snapshot = stored;
    }
  } catch { throw new Error("The existing active publication is invalid; activation was not attempted."); }
  if (snapshot.publication.state !== "active" || snapshot.publication.content_sha256 !== publicContentSha256(snapshot)) throw new Error("The existing active publication is invalid; activation was not attempted.");
  return snapshot;
}

function isReplaceableLegacyCorrelationDateSnapshot(snapshot, error) {
  const errors = Array.isArray(error?.errors) ? error.errors : [];
  if (snapshot?.publication?.contract_version !== "2.0" || !errors.length) return false;
  return errors.every((message) => /^Correlation pair .* (?:is future-dated|overlap dates are inconsistent)\.$/.test(message)
    || message === "Correlation matrix data_through is future-dated.");
}

function validateCumulativeFootprint(previous, next) {
  if (!previous) return;
  const previousByKey = new Map(previous.overview.research_footprint.map((item) => [item.key, item]));
  for (const item of next.overview.research_footprint) {
    const old = previousByKey.get(item.key);
    if (old && old.definition === item.definition && item.value < old.value) throw new Error(`Cumulative research footprint decreased for ${item.key}.`);
  }
}

function diffEntries(previousEntries, nextEntries) {
  const previous = new Map(previousEntries.map((entry) => [entry.card.slug, entry]));
  const next = new Map(nextEntries.map((entry) => [entry.card.slug, entry]));
  return {
    added: [...next.keys()].filter((key) => !previous.has(key)).sort(),
    removed: [...previous.keys()].filter((key) => !next.has(key)).sort(),
    changed: [...next.keys()].filter((key) => previous.has(key) && !sameJson(previous.get(key), next.get(key))).sort(),
    unchanged_count: [...next.keys()].filter((key) => previous.has(key) && sameJson(previous.get(key), next.get(key))).length
  };
}

function sameJson(left, right) { return JSON.stringify(left) === JSON.stringify(right); }

function atomicReplace(source, destination) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      renameSync(source, destination);
      return;
    } catch (error) {
      if (!["EPERM", "EBUSY", "EACCES"].includes(error?.code) || attempt >= 20) throw error;
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 25);
    }
  }
}

function removeIfPresent(path) {
  try { unlinkSync(path); } catch (error) { if (error?.code !== "ENOENT") throw error; }
}

function deepFreeze(value) {
  if (!value || typeof value !== "object" || Object.isFrozen(value)) return value;
  Object.freeze(value);
  for (const child of Object.values(value)) deepFreeze(child);
  return value;
}
