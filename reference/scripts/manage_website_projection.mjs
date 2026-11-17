import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { activatePublication, createPublicationStore, describePublicationDiff, rollbackPublication, SnapshotUnavailableError } from "../services/website_api/publication_store.mjs";
import { PublicationValidationError, publicContentSha256, validateWebsitePublication } from "../services/website_api/publication_schema.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(process.env.TIRO_WORKSPACE_ROOT || join(__dirname, ".."));
const args = parseArgs(process.argv.slice(2));
const publicationRoot = resolve(args.root || process.env.TIRO_WEBSITE_PUBLICATION_ROOT || join(workspaceRoot, "website_publications"));
const serviceEnv = readEnvFile(join(workspaceRoot, "local_work", "control", "website_api.env"));
const destinationHosts = csv(process.env.TIRO_WEBSITE_DESTINATION_HOSTS || serviceEnv.TIRO_WEBSITE_DESTINATION_HOSTS);
const mediaHosts = csv(process.env.TIRO_WEBSITE_MEDIA_HOSTS || serviceEnv.TIRO_WEBSITE_MEDIA_HOSTS);

try {
  if (args.rollback) {
    if (args.source || args.activate) throw new Error("--rollback cannot be combined with --source or --activate.");
    const result = rollbackPublication({ root: publicationRoot, publicationId: args.rollback, destinationHosts, mediaHosts });
    process.stdout.write(`${JSON.stringify({ ok: true, action: "rollback", ...result }, null, 2)}\n`);
  } else {
    if (!args.source) throw new Error("--source <projection.json> is required.");
    const sourcePath = resolve(args.source);
    const projection = validateWebsitePublication(JSON.parse(readFileSync(sourcePath, "utf8")), { destinationHosts, mediaHosts });
    const privateManifest = args.manifest ? JSON.parse(readFileSync(resolve(args.manifest), "utf8")) : null;
    if (!args.activate) {
      let active = null;
      try { active = createPublicationStore({ root: publicationRoot, destinationHosts, mediaHosts }).loadActive(); }
      catch (error) { if (!(error instanceof SnapshotUnavailableError)) throw error; }
      process.stdout.write(`${JSON.stringify({
        ok: true,
        action: "validate",
        projection_id: projection.publication.publication_id,
        content_sha256: publicContentSha256(projection),
        strategy_count: projection.strategies.length,
        product_count: projection.products.length,
        projection_diff: describePublicationDiff(active, projection)
      }, null, 2)}\n`);
    } else {
      const result = activatePublication({
        root: publicationRoot,
        snapshot: projection,
        privateManifest,
        approvedBy: "emergency-runtime-projection",
        destinationHosts,
        mediaHosts
      });
      process.stdout.write(`${JSON.stringify({ ok: true, action: "activate", ...result }, null, 2)}\n`);
    }
  }
} catch (error) {
  const details = error instanceof PublicationValidationError ? error.errors : [error.message];
  process.stderr.write(`${JSON.stringify({ ok: false, error: "Website runtime projection command failed.", details }, null, 2)}\n`);
  process.exitCode = 1;
}

function parseArgs(values) {
  const result = {};
  for (let index = 0; index < values.length; index += 1) {
    const value = values[index];
    if (value === "--activate") result.activate = true;
    else if (["--source", "--manifest", "--root", "--rollback"].includes(value)) {
      const next = values[index + 1];
      if (!next || next.startsWith("--")) throw new Error(`${value} requires a value.`);
      result[value.slice(2).replaceAll("-", "_")] = next;
      index += 1;
    } else throw new Error(`Unknown argument: ${value}`);
  }
  return { source: result.source, manifest: result.manifest, root: result.root, rollback: result.rollback, activate: Boolean(result.activate) };
}

function csv(value) {
  return String(value || "").split(",").map((item) => item.trim().toLowerCase()).filter(Boolean);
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
