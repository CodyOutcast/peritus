import { X509Certificate } from "node:crypto";
import { Resolver } from "node:dns/promises";
import { appendFile, mkdir, readFile } from "node:fs/promises";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import { spawnSync } from "node:child_process";
import { resolve } from "node:path";
import tls from "node:tls";
import { fileURLToPath } from "node:url";

const defaults = {
  workspaceRoot: resolve(fileURLToPath(new URL("..", import.meta.url))),
  nginxRoot: "C:\\ProgramData\\Tiro\\nginx",
  configurationRoot: "C:\\ProgramData\\Tiro\\website-dns-https",
  domain: "api.quesx.com",
  expectedPublicIp: "43.173.72.35",
  appendLog: false,
  quiet: false,
  requireReady: false
};

const options = parseArgs(process.argv.slice(2), defaults);
const certificateRoot = resolve(options.configurationRoot, "certificates");
const fullChain = resolve(certificateRoot, `${options.domain}-chain.pem`);
const privateKey = resolve(certificateRoot, `${options.domain}-key.pem`);
const activePointer = resolve(options.workspaceRoot, "website_publications", "active.json");
const projectionStatusPath = resolve(options.workspaceRoot, "local_work", "control", "website_public_projection_status.json");
const nginx = resolve(options.nginxRoot, "nginx.exe");
const nginxConfig = resolve(options.nginxRoot, "conf", "nginx.conf");

const resolver = new Resolver();
resolver.setServers(["1.1.1.1"]);
const dnsAddresses = await bounded(resolver.resolve4(options.domain), 5_000, () => resolver.cancel()).catch(() => []);
const dnsExact = dnsAddresses.length === 1 && dnsAddresses[0] === options.expectedPublicIp;
const applicationListener = await tcpProbe("127.0.0.1", 18889, 2_000);
const httpsListener = await tcpProbe("172.26.0.5", 443, 2_000);
const frontendFirewallExact = checkExactFirewallRule();
const credentialConfigured = existsSync(resolve(options.configurationRoot, "cloudflare-api-token.txt"))
  && existsSync(resolve(options.configurationRoot, "cloudflare-zone-id.txt"));

let certificate = null;
let certificateRemainingDays = null;
let certificateHostnameValid = false;
if (existsSync(fullChain)) {
  try {
    certificate = new X509Certificate(await readFile(fullChain));
    certificateHostnameValid = Boolean(certificate.checkHost(options.domain));
    certificateRemainingDays = Math.floor((Date.parse(certificate.validTo) - Date.now()) / 86_400_000);
  } catch {
    certificate = null;
  }
}

const nginxConfigValid = Boolean(certificate)
  && existsSync(nginx)
  && existsSync(nginxConfig)
  && run(nginx, ["-p", `${options.nginxRoot}\\`, "-c", "conf\\nginx.conf", "-t"], 15_000).status === 0;
const loopbackV2Status = await httpStatus("http://127.0.0.1:18889/api/website/v2/overview", 5_000);
const loopbackApiStatus = loopbackV2Status === 200
  ? loopbackV2Status
  : await httpStatus("http://127.0.0.1:18889/api/website/v1/overview", 5_000);
const tlsProbe = httpsListener ? await trustedTlsStatus("172.26.0.5", 443, options.domain, 7_500) : { trusted: false, status: null, notAfter: null };
const renewalTaskHealthy = checkRenewalTask();
const dryRunPassed = existsSync(resolve(options.configurationRoot, "renewal-metadata.json"));
const activeProjectionId = await readPublicationId(activePointer);
const projectionRefresh = await readJson(projectionStatusPath);
const projectionRefreshAgeMinutes = ageMinutes(projectionRefresh?.checked_at);
const projectionRefreshCadenceHours = 12;
const projectionRefreshFreshnessGraceMinutes = 30;
const projectionRefreshFresh = projectionRefreshAgeMinutes !== null
  && projectionRefreshAgeMinutes <= projectionRefreshCadenceHours * 60 + projectionRefreshFreshnessGraceMinutes;
const projectionTask = checkProjectionPublisherTask("TiroWebsitePublicProjectionRefresh");
const projectionTaskHealthy = projectionTask.enabled
  && projectionTask.twelveHourCadence
  && projectionTask.automaticActivation;
const projectionRefreshPublished = projectionRefresh?.run_mode === "automatic_publish"
  && projectionRefresh?.approval_required === false
  && projectionRefresh?.active_projection_id === activeProjectionId;

const transportReady = dnsExact
  && applicationListener
  && httpsListener
  && frontendFirewallExact
  && Boolean(certificate)
  && certificateHostnameValid
  && certificateRemainingDays >= 21
  && nginxConfigValid
  && tlsProbe.trusted
  && tlsProbe.status === 403
  && renewalTaskHealthy
  && dryRunPassed;
const ready = transportReady
  && Boolean(activeProjectionId)
  && projectionRefresh?.ok === true
  && projectionRefreshFresh
  && projectionRefreshPublished
  && projectionTaskHealthy;
const result = {
  checked_at: new Date().toISOString(),
  ok: ready,
  transport_ready: transportReady,
  origin: `https://${options.domain}`,
  website_api_authentication: "intentionally_disabled",
  public_dns_a_records: dnsAddresses,
  public_dns_exact: dnsExact,
  application_listener: applicationListener,
  loopback_api_status: loopbackApiStatus,
  https_listener: httpsListener,
  tls_hostname_trusted: tlsProbe.trusted,
  backend_self_https_status: tlsProbe.status,
  backend_self_denied_by_nginx_allowlist: tlsProbe.status === 403,
  frontend_https_api_status: null,
  frontend_firewall_exact: frontendFirewallExact,
  dns_credential_configured: credentialConfigured,
  certificate_present: Boolean(certificate),
  private_key_present: existsSync(privateKey),
  certificate_hostname_valid: certificateHostnameValid,
  certificate_not_after: certificate ? new Date(certificate.validTo).toISOString() : null,
  certificate_remaining_days: certificateRemainingDays,
  nginx_config_valid: nginxConfigValid,
  renewal_task_healthy: renewalTaskHealthy,
  acme_staging_dry_run_passed: dryRunPassed,
  active_projection_id: activeProjectionId,
  projection_refresh_ok: projectionRefresh?.ok === true,
  projection_refresh_checked_at: projectionRefresh?.checked_at || null,
  projection_refresh_age_minutes: projectionRefreshAgeMinutes,
  projection_refresh_cadence_hours: projectionRefreshCadenceHours,
  projection_refresh_freshness_grace_minutes: projectionRefreshFreshnessGraceMinutes,
  projection_refresh_fresh: projectionRefreshFresh,
  projection_refresh_action: projectionRefresh?.action || null,
  projection_strategy_count: projectionRefresh?.strategy_count ?? null,
  projection_product_count: projectionRefresh?.product_count ?? null,
  projection_correlation_pair_count: projectionRefresh?.correlation_pair_count ?? null,
  projection_task_healthy: projectionTaskHealthy,
  projection_task_enabled: projectionTask.enabled,
  projection_task_twelve_hour_cadence: projectionTask.twelveHourCadence,
  projection_task_automatic_activation: projectionTask.automaticActivation,
  projection_refresh_published: projectionRefreshPublished,
  blocking_reasons: [
    ...(!dnsExact ? ["public_dns_a_record_missing_or_not_dns_only"] : []),
    ...(!credentialConfigured ? ["cloudflare_dns_credential_missing"] : []),
    ...(!applicationListener ? ["application_listener_missing"] : []),
    ...(!frontendFirewallExact ? ["frontend_firewall_rule_missing_or_broad"] : []),
    ...(!certificate ? ["public_certificate_missing"] : []),
    ...(certificate && !certificateHostnameValid ? ["certificate_hostname_invalid"] : []),
    ...(certificate && certificateRemainingDays < 21 ? ["certificate_expiring_within_21_days"] : []),
    ...(!renewalTaskHealthy ? ["automatic_renewal_task_missing_or_disabled"] : []),
    ...(!dryRunPassed ? ["acme_staging_dry_run_not_passed"] : []),
    ...(!httpsListener ? ["https_listener_missing"] : []),
    ...(httpsListener && !tlsProbe.trusted ? ["tls_trust_or_hostname_probe_failed"] : []),
    ...(httpsListener && tlsProbe.trusted && tlsProbe.status !== 403 ? ["nginx_frontend_only_allowlist_probe_failed"] : []),
    ...(!activeProjectionId ? ["runtime_public_projection_missing"] : []),
    ...(activeProjectionId && projectionRefresh?.ok !== true ? ["runtime_public_projection_refresh_unhealthy"] : []),
    ...(activeProjectionId && projectionRefresh?.ok === true && !projectionRefreshFresh ? ["runtime_public_projection_refresh_stale"] : []),
    ...(activeProjectionId && projectionRefresh?.ok === true && projectionRefreshFresh && !projectionRefreshPublished ? ["runtime_public_projection_not_automatically_published"] : []),
    ...(!projectionTask.enabled ? ["runtime_public_projection_task_missing_or_disabled"] : []),
    ...(projectionTask.enabled && !projectionTask.twelveHourCadence ? ["runtime_public_projection_task_cadence_invalid"] : []),
    ...(projectionTask.enabled && !projectionTask.automaticActivation ? ["runtime_public_projection_task_not_configured_to_publish"] : [])
  ]
};

if (options.appendLog) {
  const logRoot = resolve(options.workspaceRoot, "local_work", "logs");
  await mkdir(logRoot, { recursive: true });
  await appendFile(resolve(logRoot, "website_dns_https_monitor.jsonl"), `${JSON.stringify(result)}\r\n`, "utf8");
}
if (!options.quiet) await new Promise((done) => process.stdout.write(`${JSON.stringify(result, null, 2)}\n`, done));
process.exit(options.requireReady && !ready ? 1 : 0);

function parseArgs(args, initial) {
  const parsed = { ...initial };
  const values = new Map([
    ["--workspace-root", "workspaceRoot"],
    ["--nginx-root", "nginxRoot"],
    ["--configuration-root", "configurationRoot"],
    ["--domain", "domain"],
    ["--expected-public-ip", "expectedPublicIp"]
  ]);
  for (let index = 0; index < args.length; index += 1) {
    const arg = args[index];
    if (arg === "--append-log") parsed.appendLog = true;
    else if (arg === "--quiet") parsed.quiet = true;
    else if (arg === "--require-ready") parsed.requireReady = true;
    else if (values.has(arg)) {
      const value = args[index + 1];
      if (!value || value.startsWith("--")) throw new Error(`Missing value for ${arg}.`);
      parsed[values.get(arg)] = resolveValue(values.get(arg), value);
      index += 1;
    } else throw new Error(`Unknown argument: ${arg}`);
  }
  if (parsed.domain !== "api.quesx.com" || parsed.expectedPublicIp !== "43.173.72.35") throw new Error("Monitor identity is restricted to api.quesx.com.");
  return parsed;
}

function resolveValue(key, value) {
  return key.endsWith("Root") ? resolve(value) : value;
}

function run(command, args, timeout) {
  return spawnSync(command, args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"], timeout, maxBuffer: 8 * 1024 * 1024 });
}

function checkExactFirewallRule() {
  const metadataPath = resolve(options.configurationRoot, "firewall-metadata.json");
  if (!existsSync(metadataPath)) return false;
  let metadata;
  try { metadata = JSON.parse(readFileSync(metadataPath, "utf8").replace(/^\uFEFF/, "")); } catch { return false; }
  if (metadata.rule_name !== "Tiro Website DNS HTTPS from frontend CVM"
    || !/^\{[0-9a-f-]+\}$/i.test(metadata.registry_value_name || "")
    || metadata.local_address !== "172.26.0.5"
    || metadata.remote_address !== "172.26.0.16/32"
    || metadata.local_port !== 443
    || metadata.protocol !== "TCP"
    || metadata.action !== "Allow") return false;
  const key = "HKLM\\SYSTEM\\CurrentControlSet\\Services\\SharedAccess\\Parameters\\FirewallPolicy\\FirewallRules";
  const output = run("C:\\Windows\\System32\\reg.exe", ["query", key, "/v", metadata.registry_value_name], 5_000);
  if (output.status !== 0) return false;
  const matches = output.stdout.split(/\r?\n/).filter((line) => line.includes("Name=Tiro Website DNS HTTPS from frontend CVM|"));
  if (matches.length !== 1) return false;
  const rule = matches[0];
  return rule.includes("|Action=Allow|")
    && rule.includes("|Active=TRUE|")
    && rule.includes("|Dir=In|")
    && rule.includes("|Protocol=6|")
    && rule.includes("|LPort=443|")
    && rule.includes("|LA4=172.26.0.5|")
    && rule.includes("|RA4=172.26.0.16|");
}

function checkRenewalTask() {
  const taskRoot = "C:\\Windows\\System32\\Tasks";
  const matches = findTaskFiles(taskRoot).filter((path) => /(?:^|\\)win-acme renew[^\\]*$/i.test(path));
  if (matches.length !== 1) return false;
  try {
    const bytes = readFileSync(matches[0]);
    const xml = bytes.includes(0) ? bytes.toString("utf16le") : bytes.toString("utf8");
    return !/<Enabled>\s*false\s*<\/Enabled>/i.test(xml);
  } catch {
    return false;
  }
}

function findTaskFiles(root) {
  const files = [];
  const visit = (directory) => {
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      const path = resolve(directory, entry.name);
      if (entry.isDirectory()) visit(path);
      else if (entry.isFile()) files.push(path);
    }
  };
  try { visit(root); } catch { return []; }
  return files;
}

async function readPublicationId(path) {
  if (!existsSync(path)) return null;
  try {
    const value = JSON.parse(await readFile(path, "utf8"));
    return typeof value.publication_id === "string" && value.publication_id.trim() ? value.publication_id : null;
  } catch {
    return null;
  }
}

async function readJson(path) {
  if (!existsSync(path)) return null;
  try { return JSON.parse(await readFile(path, "utf8")); }
  catch { return null; }
}

function ageMinutes(value) {
  const timestamp = Date.parse(String(value || ""));
  if (!Number.isFinite(timestamp)) return null;
  return Math.max(0, Math.round(((Date.now() - timestamp) / 60_000) * 10) / 10);
}

function checkNamedTask(taskName) {
  const path = resolve("C:\\Windows\\System32\\Tasks", taskName);
  if (!existsSync(path)) return false;
  try {
    const bytes = readFileSync(path);
    const xml = bytes.includes(0) ? bytes.toString("utf16le") : bytes.toString("utf8");
    return !/<Enabled>\s*false\s*<\/Enabled>/i.test(xml);
  } catch {
    return false;
  }
}

function checkProjectionPublisherTask(taskName) {
  const path = resolve("C:\\Windows\\System32\\Tasks", taskName);
  const result = { enabled: false, twelveHourCadence: false, automaticActivation: false };
  if (!existsSync(path)) return result;
  try {
    const bytes = readFileSync(path);
    const xml = bytes.includes(0) ? bytes.toString("utf16le") : bytes.toString("utf8");
    result.enabled = !/<Enabled>\s*false\s*<\/Enabled>/i.test(xml);
    result.twelveHourCadence = /<Interval>\s*PT12H\s*<\/Interval>/i.test(xml);
    const argumentsText = xml.match(/<Arguments>([\s\S]*?)<\/Arguments>/i)?.[1] || "";
    result.automaticActivation = /refresh_website_public_projection\.mjs/i.test(argumentsText)
      && /(?:^|\s)--activate(?:\s|$)/i.test(argumentsText)
      && /(?:^|\s)--approved-by\s+(?:&quot;[^&]+&quot;|"[^"]+"|[^\s<]+)/i.test(argumentsText);
    return result;
  } catch {
    return result;
  }
}

function tcpProbe(host, port, timeout) {
  return new Promise((resolveProbe) => {
    const socket = net.connect({ host, port });
    const done = (value) => { socket.destroy(); resolveProbe(value); };
    socket.setTimeout(timeout, () => done(false));
    socket.once("connect", () => done(true));
    socket.once("error", () => done(false));
  });
}

function httpStatus(url, timeout) {
  return new Promise((resolveStatus) => {
    const request = http.get(url, { timeout }, (response) => {
      response.resume();
      resolveStatus(response.statusCode ?? null);
    });
    request.once("timeout", () => { request.destroy(); resolveStatus(null); });
    request.once("error", () => resolveStatus(null));
  });
}

function trustedTlsStatus(host, port, servername, timeout) {
  return new Promise((resolveStatus) => {
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      socket.destroy();
      resolveStatus(value);
    };
    const socket = tls.connect({ host, port, servername, rejectUnauthorized: true });
    socket.setTimeout(timeout, () => finish({ trusted: false, status: null, notAfter: null }));
    socket.once("secureConnect", () => {
      const peer = socket.getPeerCertificate();
      socket.write(`GET /api/website/v1/overview HTTP/1.1\r\nHost: ${servername}\r\nConnection: close\r\n\r\n`);
      socket.once("data", (chunk) => {
        const match = chunk.toString("ascii").match(/^HTTP\/\d(?:\.\d)?\s+(\d{3})/);
        finish({ trusted: true, status: match ? Number(match[1]) : null, notAfter: peer.valid_to ? new Date(peer.valid_to).toISOString() : null });
      });
    });
    socket.once("error", () => finish({ trusted: false, status: null, notAfter: null }));
  });
}

async function bounded(promise, timeout, onTimeout) {
  let timer;
  try {
    return await Promise.race([
      promise,
      new Promise((_, reject) => { timer = setTimeout(() => { onTimeout?.(); reject(new Error("timeout")); }, timeout); })
    ]);
  } finally {
    clearTimeout(timer);
  }
}
