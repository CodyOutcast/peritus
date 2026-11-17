import { spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import net from "node:net";
import os from "node:os";
import { join, resolve } from "node:path";

const workspaceRoot = resolve(process.cwd());
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));

const dsn = process.env.POSTGRES_DSN || "";
const target = parsePostgresTarget(dsn);
const interfaces = localIpv4Interfaces();
const metadata = await readTencentMetadata();
const tcp = target.host ? await tcpProbe(target.host, target.port || 5432, 10000) : null;
const route = routeSnapshot(target.host);
const diagnosis = diagnose(target, interfaces, tcp, route);

console.log(
  JSON.stringify(
    {
      ok: Boolean(tcp?.connected),
      target,
      local_interfaces: interfaces,
      tencent_metadata: metadata,
      tcp_probe: tcp,
      route,
      diagnosis
    },
    null,
    2
  )
);

process.exitCode = tcp?.connected ? 0 : 1;

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const match = trimmed.match(/^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/);
    if (!match || process.env[match[1]] !== undefined) continue;
    process.env[match[1]] = normalizeDotEnvValue(match[2]);
  }
}

function normalizeDotEnvValue(rawValue) {
  let value = rawValue.trim();
  const quote = value[0];
  if ((quote === "\"" || quote === "'") && value.endsWith(quote)) {
    value = value.slice(1, -1);
  }
  return value;
}

function parsePostgresTarget(value) {
  const trimmed = value.trim();
  if (!trimmed) {
    return { configured: false };
  }

  if (/^postgres(?:ql)?:\/\//i.test(trimmed)) {
    const url = new URL(trimmed);
    return {
      configured: true,
      host: url.hostname,
      port: url.port ? Number(url.port) : 5432,
      database: url.pathname.replace(/^\//, "") || null,
      ssl_requested: url.searchParams.get("sslmode") || url.searchParams.get("ssl") || null
    };
  }

  const body = trimmed
    .replace(/^pgsql:\/\//i, "")
    .replace(/^pgsql:/i, "")
    .replace(/^postgres(?:ql)?:/i, "");
  const values = Object.fromEntries(
    body
      .split(";")
      .map((part) => part.trim())
      .filter(Boolean)
      .map((part) => {
        const index = part.indexOf("=");
        return index < 0 ? null : [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
      })
      .filter(Boolean)
  );
  return {
    configured: true,
    host: values.host || null,
    port: values.port ? Number(values.port) : 5432,
    database: values.dbname || values.database || null,
    ssl_requested: values.sslmode || values.ssl || null
  };
}

function localIpv4Interfaces() {
  return Object.entries(os.networkInterfaces())
    .flatMap(([name, addresses]) =>
      (addresses || [])
        .filter((address) => address.family === "IPv4" && !address.internal)
        .map((address) => ({
          name,
          address: address.address,
          netmask: address.netmask,
          cidr: `${address.address}/${maskToCidr(address.netmask)}`,
          private: isPrivateIpv4(address.address)
        }))
    );
}

async function readTencentMetadata() {
  const endpoints = {
    instance_id: "http://metadata.tencentyun.com/latest/meta-data/instance-id",
    public_ipv4: "http://metadata.tencentyun.com/latest/meta-data/public-ipv4",
    macs: "http://metadata.tencentyun.com/latest/meta-data/network/interfaces/macs/"
  };
  const result = {};
  for (const [key, url] of Object.entries(endpoints)) {
    result[key] = await fetchText(url, 3000);
  }
  return result;
}

async function fetchText(url, timeoutMs) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, { signal: controller.signal });
    if (!response.ok) return { ok: false, status: response.status };
    return { ok: true, value: (await response.text()).trim() };
  } catch (error) {
    return { ok: false, error: error.message };
  } finally {
    clearTimeout(timeout);
  }
}

function tcpProbe(host, port, timeoutMs) {
  return new Promise((resolveProbe) => {
    const socket = new net.Socket();
    const startedAt = Date.now();
    let finished = false;
    const finish = (result) => {
      if (finished) return;
      finished = true;
      socket.destroy();
      resolveProbe({
        host,
        port,
        duration_ms: Date.now() - startedAt,
        ...result
      });
    };
    socket.setTimeout(timeoutMs);
    socket.once("connect", () => finish({ connected: true, local_address: socket.localAddress, local_port: socket.localPort }));
    socket.once("timeout", () => finish({ connected: false, error: "timeout" }));
    socket.once("error", (error) => finish({ connected: false, error: error.message, code: error.code }));
    socket.connect(port, host);
  });
}

function routeSnapshot(host) {
  const routePrint = spawnSync("route", ["print", "-4"], { encoding: "utf8" });
  const output = `${routePrint.stdout || ""}${routePrint.stderr || ""}`;
  const lines = output.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  const defaultRoute = lines.find((line) => /^0\.0\.0\.0\s+0\.0\.0\.0\s+/.test(line)) || null;
  const hostRoute = host ? lines.find((line) => line.startsWith(`${host} `)) || null : null;
  const tenRoute = lines.find((line) => /^10\.0\.0\.0\s+/.test(line) || /^10\.0\.0\.0\s+255\.0\.0\.0\s+/.test(line)) || null;
  return {
    command_ok: routePrint.status === 0,
    default_route: defaultRoute,
    host_route: hostRoute,
    ten_dot_route: tenRoute
  };
}

function diagnose(target, interfaces, tcp, route) {
  const messages = [];
  if (!target.configured) {
    messages.push("POSTGRES_DSN is not configured.");
  }
  if (target.host && isPrivateIpv4(target.host)) {
    messages.push(`POSTGRES_DSN points to a private IPv4 address (${target.host}).`);
  }
  if (target.host && /^10\./.test(target.host) && !interfaces.some((item) => /^10\./.test(item.address))) {
    messages.push("No CVM interface has a 10.x private address; this CVM is currently on a different private range.");
  }
  if (target.host && /^10\./.test(target.host) && !route.ten_dot_route) {
    messages.push("The Windows route table has no explicit 10.0.0.0 private route.");
  }
  if (tcp && !tcp.connected) {
    messages.push(`TCP ${target.host}:${target.port} did not connect (${tcp.error || tcp.code || "unknown failure"}).`);
  }
  if (messages.length === 0) {
    messages.push("TCP connectivity is available.");
  }
  return {
    likely_issue: tcp?.connected ? "none" : "private_network_or_vpc_reachability",
    messages
  };
}

function isPrivateIpv4(address) {
  return /^10\./.test(address) || /^192\.168\./.test(address) || /^172\.(1[6-9]|2\d|3[0-1])\./.test(address);
}

function maskToCidr(mask) {
  return mask
    .split(".")
    .map((octet) => Number(octet).toString(2).padStart(8, "0"))
    .join("")
    .split("1").length - 1;
}
