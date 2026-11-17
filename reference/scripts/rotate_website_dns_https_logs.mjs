import { existsSync } from "node:fs";
import { mkdir, readFile, readdir, rename, rm, stat } from "node:fs/promises";
import { spawnSync } from "node:child_process";
import { resolve } from "node:path";

const options = parseArgs(process.argv.slice(2));
if (options.maximumBytes < 1_048_576) throw new Error("maximum-bytes must be at least 1 MiB.");
if (options.retainedArchives < 1 || options.retainedArchives > 90) throw new Error("retained-archives must be between 1 and 90.");

const nginx = resolve(options.nginxRoot, "nginx.exe");
const logRoot = resolve(options.nginxRoot, "logs");
if (!existsSync(nginx)) throw new Error("NGINX executable is missing.");
await mkdir(logRoot, { recursive: true });

const nginxRunning = await isNginxRunning(resolve(logRoot, "nginx.pid"));
const rotatedFiles = [];
const stamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\.\d{3}Z$/, "Z");
for (const name of ["website-dns-api.access.log", "website-dns-api.error.log"]) {
  const path = resolve(logRoot, name);
  if (!existsSync(path) || (await stat(path)).size < options.maximumBytes) continue;
  const archive = resolve(logRoot, `${name}.${stamp}`);
  await rename(path, archive);
  rotatedFiles.push(name + "." + stamp);
}

if (rotatedFiles.length && nginxRunning) {
  const result = spawnSync(nginx, ["-p", `${options.nginxRoot}\\`, "-c", "conf\\nginx.conf", "-s", "reopen"], { stdio: "ignore", timeout: 15_000 });
  if (result.status !== 0) throw new Error("NGINX failed to reopen logs after rotation.");
}

for (const name of ["website-dns-api.access.log", "website-dns-api.error.log"]) {
  const archives = [];
  for (const entry of await readdir(logRoot, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.startsWith(`${name}.`)) continue;
    const path = resolve(logRoot, entry.name);
    archives.push({ path, modified: (await stat(path)).mtimeMs });
  }
  archives.sort((left, right) => right.modified - left.modified);
  for (const archive of archives.slice(options.retainedArchives)) await rm(archive.path, { force: true });
}

if (!options.quiet) {
  const result = { ok: true, maximum_bytes: options.maximumBytes, retained_archives_per_log: options.retainedArchives, rotated_files: rotatedFiles };
  await new Promise((done) => process.stdout.write(`${JSON.stringify(result, null, 2)}\n`, done));
}
process.exit(0);

function parseArgs(args) {
  const parsed = { nginxRoot: "C:\\ProgramData\\Tiro\\nginx", maximumBytes: 20_971_520, retainedArchives: 14, quiet: false };
  const values = new Map([["--nginx-root", "nginxRoot"], ["--maximum-bytes", "maximumBytes"], ["--retained-archives", "retainedArchives"]]);
  for (let index = 0; index < args.length; index += 1) {
    const arg = args[index];
    if (arg === "--quiet") parsed.quiet = true;
    else if (values.has(arg)) {
      const value = args[index + 1];
      if (!value || value.startsWith("--")) throw new Error(`Missing value for ${arg}.`);
      const key = values.get(arg);
      parsed[key] = key === "nginxRoot" ? resolve(value) : Number(value);
      index += 1;
    } else throw new Error(`Unknown argument: ${arg}`);
  }
  return parsed;
}

async function isNginxRunning(pidPath) {
  if (!existsSync(pidPath)) return false;
  const pid = Number((await readFile(pidPath, "utf8")).trim());
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try { process.kill(pid, 0); return true; } catch { return false; }
}
