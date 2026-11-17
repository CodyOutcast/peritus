import { appendFileSync, closeSync, existsSync, mkdirSync, openSync, readFileSync, readdirSync, renameSync, statSync, unlinkSync, writeFileSync, writeSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { activatePublication, createPublicationStore } from "../services/website_api/publication_store.mjs";
import { publicContentSha256 } from "../services/website_api/publication_schema.mjs";
import { loadOperationalPublicationSource } from "../services/website_api/publication_source.mjs";
import { buildRuntimePublication, PublicationBuildError } from "../services/website_api/runtime_projection.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const defaultWorkspaceRoot = resolve(join(__dirname, ".."));
const args = parseArgs(process.argv.slice(2));
const workspaceRoot = resolve(args.workspaceRoot || process.env.TIRO_WORKSPACE_ROOT || defaultWorkspaceRoot);
const publicationRoot = resolve(args.publicationRoot || process.env.TIRO_WEBSITE_PUBLICATION_ROOT || join(workspaceRoot, "website_publications"));
const draftRoot = resolve(args.draftRoot || join(workspaceRoot, "local_work", "website_publication_drafts"));
const controlRoot = join(workspaceRoot, "local_work", "control");
const logPath = join(workspaceRoot, "local_work", "logs", "website_public_projection_refresh.jsonl");
const statusPath = resolve(args.statusFile || join(controlRoot, "website_public_projection_status.json"));
const validationDetailsPath = join(controlRoot, "website_public_projection_validation_details.json");
const lockPath = join(controlRoot, "website_public_projection_refresh.lock");
const serviceEnv = readEnvFile(join(controlRoot, "website_api.env"));
const destinationHosts = csv(serviceEnv.TIRO_WEBSITE_DESTINATION_HOSTS || process.env.TIRO_WEBSITE_DESTINATION_HOSTS);
const mediaHosts = csv(serviceEnv.TIRO_WEBSITE_MEDIA_HOSTS || process.env.TIRO_WEBSITE_MEDIA_HOSTS);

let lockHandle = null;
try {
  mkdirSync(controlRoot, { recursive: true });
  mkdirSync(dirname(logPath), { recursive: true });
  lockHandle = acquireLock(lockPath);
  if (args.activate && !args.approvedBy?.trim()) throw new Error("--approved-by is required with --activate.");
  const source = await loadOperationalPublicationSource({ workspaceRoot });
  const { projection, privateManifest } = buildRuntimePublication(source, { destinationHosts, mediaHosts });
  const store = createPublicationStore({ root: publicationRoot, destinationHosts, mediaHosts });
  let active = null;
  try { active = store.loadActive(); } catch { active = null; }
  const currentHash = active ? publicContentSha256(active) : null;
  const nextHash = publicContentSha256(projection);
  const contentChanged = currentHash !== nextHash;
  const contractUpgradePending = Boolean(
    active
    && contractMajor(active.publication.contract_version) !== contractMajor(projection.publication.contract_version)
    && !args.allowContractUpgrade
  );

  let action = "unchanged";
  let activation = null;
  if (contentChanged) {
    if (args.activate && !contractUpgradePending) {
      activation = activatePublication({
        root: publicationRoot,
        snapshot: projection,
        privateManifest,
        approvedBy: args.approvedBy,
        destinationHosts,
        mediaHosts
      });
      action = active ? "activated" : "initialized";
    } else {
      writeDraft(draftRoot, projection, privateManifest);
      pruneDrafts(draftRoot, args.keepPublications);
      action = contractUpgradePending ? "contract_upgrade_pending" : "draft_ready";
    }
  }

  const activeProjectionId = activation?.publication_id || active?.publication?.publication_id || projection.publication.publication_id;
  const activeDataAsOf = activation ? projection.publication.data_as_of : active?.publication?.data_as_of || projection.publication.data_as_of;
  if (activation) pruneRuntimePublications(publicationRoot, activeProjectionId, args.keepPublications);

  const status = {
    ok: true,
    checked_at: new Date().toISOString(),
    action,
    run_mode: contractUpgradePending ? "contract_upgrade_hold" : args.activate ? "automatic_publish" : "draft_only",
    publisher_identity: activation ? args.approvedBy.trim() : null,
    active_contract_version: active?.publication?.contract_version || null,
    built_contract_version: projection.publication.contract_version,
    contract_upgrade_pending: contractUpgradePending,
    content_changed: contentChanged,
    built_projection_id: projection.publication.publication_id,
    active_projection_id: activeProjectionId,
    projection_id: activeProjectionId,
    built_data_as_of: projection.publication.data_as_of,
    active_data_as_of: activeDataAsOf,
    data_as_of: activeDataAsOf,
    strategy_count: projection.strategies.length,
    product_count: projection.products.length,
    correlation_pair_count: projection.correlations.cells.length,
    public_curve_count: projection.overview.evidence_summary.published_curve_count,
    public_monthly_series_count: projection.overview.evidence_summary.published_monthly_series_count,
    eligible_strategy_count: privateManifest.eligibility.eligible_count,
    exceptional_suppression_count: privateManifest.eligibility.exceptional_suppression_count,
    research_footprint: projection.overview.research_footprint.map(({ key, value, precision, through }) => ({ key, value, precision, through })),
    source: "private-postgres-publication-source",
    approval_required: action === "draft_ready" || action === "contract_upgrade_pending",
    last_known_good_preserved: true
  };
  writeJsonAtomic(statusPath, status);
  removeIfPresent(validationDetailsPath);
  appendBoundedJsonLine(logPath, status);
  if (!args.quiet) process.stdout.write(`${JSON.stringify(status, null, 2)}\n`);
} catch (error) {
  const status = {
    ok: false,
    checked_at: new Date().toISOString(),
    action: "refresh_failed",
    error: safeError(error),
    validation_detail_count: error instanceof PublicationBuildError ? error.details.length : 0,
    validation_details_file: error instanceof PublicationBuildError ? "local_work/control/website_public_projection_validation_details.json" : null,
    last_known_good_preserved: existsSync(join(publicationRoot, "active.json"))
  };
  try {
    if (error instanceof PublicationBuildError) {
      writeJsonAtomic(validationDetailsPath, { checked_at: status.checked_at, error: status.error, details: error.details });
    }
    writeJsonAtomic(statusPath, status);
    appendBoundedJsonLine(logPath, status);
  } catch { /* preserve the original failure */ }
  if (!args.quiet) process.stderr.write(`${JSON.stringify(status, null, 2)}\n`);
  process.exitCode = 1;
} finally {
  if (lockHandle !== null) {
    closeSync(lockHandle);
    try { unlinkSync(lockPath); } catch (error) { if (error?.code !== "ENOENT") process.exitCode = 1; }
  }
}
process.exit(process.exitCode || 0);

function acquireLock(path) {
  try {
    const handle = openSync(path, "wx", 0o600);
    writeLock(handle, `${JSON.stringify({ pid: process.pid, started_at: new Date().toISOString() })}\n`);
    return handle;
  } catch (error) {
    if (error?.code !== "EEXIST") throw error;
    const ageMs = Date.now() - statSync(path).mtimeMs;
    const lockPid = readLockPid(path);
    if (processExists(lockPid) && ageMs <= 10 * 60_000) throw new Error("A website public projection refresh is already running.");
    unlinkSync(path);
    const handle = openSync(path, "wx", 0o600);
    writeLock(handle, `${JSON.stringify({ pid: process.pid, started_at: new Date().toISOString(), stale_lock_recovered: true })}\n`);
    return handle;
  }
}

function readLockPid(path) {
  try {
    const value = JSON.parse(readFileSync(path, "utf8"));
    const pid = Number(value?.pid);
    return Number.isInteger(pid) && pid > 0 ? pid : null;
  } catch {
    return null;
  }
}

function processExists(pid) {
  if (!pid) return false;
  try { process.kill(pid, 0); return true; }
  catch (error) { return error?.code === "EPERM"; }
}

function pruneRuntimePublications(root, activeId, keep) {
  const directory = join(root, "publications");
  if (!existsSync(directory)) return;
  const files = readdirSync(directory)
    .filter((name) => /^pub_runtime_[A-Za-z0-9_-]+\.json$/.test(name))
    .map((name) => ({ name, path: join(directory, name), mtime: statSync(join(directory, name)).mtimeMs }))
    .sort((left, right) => right.mtime - left.mtime);
  const retained = new Set(files.slice(0, Math.max(2, keep)).map((item) => item.name));
  retained.add(`${activeId}.json`);
  for (const file of files) {
    if (publicationUsesLegacyFamily(file.path)) retained.add(file.name);
  }
  const manifestDirectory = join(root, "manifests");
  for (const file of files) {
    if (retained.has(file.name)) continue;
    unlinkSync(file.path);
    removeIfPresent(join(manifestDirectory, file.name.replace(/\.json$/, ".private.json")));
  }
  if (existsSync(manifestDirectory)) {
    for (const name of readdirSync(manifestDirectory).filter((value) => /^pub_runtime_[A-Za-z0-9_-]+\.private\.json$/.test(value))) {
      const publicationName = name.replace(/\.private\.json$/, ".json");
      if (!existsSync(join(directory, publicationName))) unlinkSync(join(manifestDirectory, name));
    }
  }
}

function publicationUsesLegacyFamily(path) {
  const text = readFileSync(path, "utf8");
  return /"key"\s*:\s*"(?:opening-range-breakout|breakout-scalping|momentum-scalping)"/i.test(text);
}

function writeDraft(root, projection, privateManifest) {
  mkdirSync(root, { recursive: true });
  writeJsonAtomic(join(root, `${projection.publication.publication_id}.json`), projection);
  writeJsonAtomic(join(root, `${projection.publication.publication_id}.private.json`), privateManifest);
}

function pruneDrafts(root, keep) {
  if (!existsSync(root)) return;
  const groups = new Map();
  for (const name of readdirSync(root).filter((value) => /^pub_runtime_.+\.(?:json|private\.json)$/.test(value))) {
    const id = name.replace(/\.private\.json$|\.json$/g, "");
    const entry = groups.get(id) || { id, mtime: 0, files: [] };
    const path = join(root, name);
    entry.mtime = Math.max(entry.mtime, statSync(path).mtimeMs);
    entry.files.push(path);
    groups.set(id, entry);
  }
  const retained = new Set([...groups.values()].sort((left, right) => right.mtime - left.mtime).slice(0, Math.max(1, keep)).map((item) => item.id));
  for (const entry of groups.values()) if (!retained.has(entry.id)) for (const path of entry.files) unlinkSync(path);
}

function readEnvFile(path) {
  if (!existsSync(path)) return {};
  const result = {};
  for (const raw of readFileSync(path, "utf8").split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    const index = line.indexOf("=");
    if (index < 1) continue;
    result[line.slice(0, index).trim()] = line.slice(index + 1).trim();
  }
  return result;
}

function writeJsonAtomic(path, value) {
  mkdirSync(dirname(path), { recursive: true });
  const temporary = `${path}.${process.pid}.${Date.now()}.tmp`;
  writeFileSync(temporary, `${JSON.stringify(value, null, 2)}\n`, { encoding: "utf8", mode: 0o600 });
  renameSync(temporary, path);
}

function removeIfPresent(path) {
  try { unlinkSync(path); } catch (error) { if (error?.code !== "ENOENT") throw error; }
}

function appendBoundedJsonLine(path, value) {
  appendFileSync(path, `${JSON.stringify(value)}\n`, "utf8");
  const text = readFileSync(path, "utf8");
  const lines = text.split(/\r?\n/).filter(Boolean);
  if (lines.length > 2_000 || Buffer.byteLength(text) > 2 * 1024 * 1024) {
    writeFileSync(path, `${lines.slice(-1_000).join("\n")}\n`, "utf8");
  }
}

function writeLock(handle, value) {
  const buffer = Buffer.from(value, "utf8");
  let offset = 0;
  while (offset < buffer.length) offset += writeSync(handle, buffer, offset, buffer.length - offset);
}

function safeError(error) {
  const message = error instanceof Error ? error.message : String(error || "Projection refresh failed.");
  return message
    .replace(/[A-Za-z]:\\[^\s"']+/g, "[private-path]")
    .replace(/(?:Bearer\s+)?[A-Za-z0-9_-]{32,}/g, "[redacted]")
    .slice(0, 500);
}

function csv(value) { return String(value || "").split(",").map((item) => item.trim().toLowerCase()).filter(Boolean); }

function parseArgs(values) {
  const result = {};
  for (let index = 0; index < values.length; index += 1) {
    const value = values[index];
    if (value === "--quiet") result.quiet = true;
    else if (value === "--activate") result.activate = true;
    else if (value === "--allow-contract-upgrade") result.allow_contract_upgrade = true;
    else if (["--workspace-root", "--publication-root", "--draft-root", "--status-file", "--approved-by", "--keep-publications"].includes(value)) {
      const next = values[index + 1];
      if (!next || next.startsWith("--")) throw new Error(`${value} requires a value.`);
      result[value.slice(2).replaceAll("-", "_")] = next;
      index += 1;
    } else throw new Error(`Unknown argument: ${value}`);
  }
  return {
    quiet: Boolean(result.quiet),
    activate: Boolean(result.activate),
    allowContractUpgrade: Boolean(result.allow_contract_upgrade),
    approvedBy: result.approved_by,
    workspaceRoot: result.workspace_root,
    publicationRoot: result.publication_root,
    draftRoot: result.draft_root,
    statusFile: result.status_file,
    keepPublications: publicationRetentionCount(result.keep_publications)
  };
}

function contractMajor(value) {
  const match = /^(\d+)\./.exec(String(value || ""));
  return match ? Number(match[1]) : null;
}

function publicationRetentionCount(value) {
  if (value === undefined) return 4;
  const count = Number(value);
  if (!Number.isInteger(count) || count < 4 || count > 100) {
    throw new Error("--keep-publications must be an integer between 4 and 100.");
  }
  return count;
}
