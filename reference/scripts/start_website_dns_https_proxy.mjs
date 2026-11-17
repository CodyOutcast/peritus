import { existsSync, readFileSync } from "node:fs";
import { spawn, spawnSync } from "node:child_process";
import net from "node:net";
import { resolve } from "node:path";

const options = parseArgs(process.argv.slice(2));
const nginx = resolve(options.nginxRoot, "nginx.exe");
const config = resolve(options.nginxRoot, "conf", "nginx.conf");
const fullChain = resolve(options.certificateRoot, "api.quesx.com-chain.pem");
const privateKey = resolve(options.certificateRoot, "api.quesx.com-key.pem");
for (const path of [nginx, config, fullChain, privateKey]) {
  if (!existsSync(path)) throw new Error("A required DNS HTTPS runtime file is missing.");
}

if (await tcpProbe(options.backendIp, options.port, 750)) process.exit(0);
if (nginxMasterIsRunning(options.nginxRoot)) {
  throw new Error("NGINX master is running but the private HTTPS listener probe failed; refusing to start a duplicate instance.");
}
const validation = spawnSync(nginx, ["-p", `${options.nginxRoot}\\`, "-c", "conf\\nginx.conf", "-t"], { cwd: options.nginxRoot, stdio: "ignore", timeout: 15_000 });
if (validation.status !== 0) throw new Error("NGINX DNS HTTPS configuration validation failed.");

const child = spawn(nginx, ["-p", `${options.nginxRoot}\\`, "-c", "conf\\nginx.conf"], {
  cwd: options.nginxRoot,
  detached: true,
  windowsHide: true,
  stdio: "ignore"
});
child.unref();

const deadline = Date.now() + 60_000;
while (Date.now() < deadline) {
  await new Promise((done) => setTimeout(done, 250));
  if (await tcpProbe(options.backendIp, options.port, 750)) process.exit(0);
}
throw new Error("NGINX did not bind the private HTTPS listener.");

function parseArgs(args) {
  const parsed = {
    nginxRoot: "C:\\ProgramData\\Tiro\\nginx",
    certificateRoot: "C:\\ProgramData\\Tiro\\website-dns-https\\certificates",
    backendIp: "172.26.0.5",
    port: 443
  };
  const values = new Map([["--nginx-root", "nginxRoot"], ["--certificate-root", "certificateRoot"]]);
  for (let index = 0; index < args.length; index += 1) {
    const arg = args[index];
    if (!values.has(arg) || !args[index + 1]) throw new Error(`Unknown or incomplete argument: ${arg}`);
    parsed[values.get(arg)] = resolve(args[index + 1]);
    index += 1;
  }
  return parsed;
}

function tcpProbe(host, port, timeout) {
  return new Promise((resolveProbe) => {
    const socket = net.connect({ host, port });
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      socket.destroy();
      resolveProbe(value);
    };
    socket.setTimeout(timeout, () => finish(false));
    socket.once("connect", () => finish(true));
    socket.once("error", () => finish(false));
  });
}

function nginxMasterIsRunning(nginxRoot) {
  const pidFile = resolve(nginxRoot, "logs", "nginx.pid");
  if (!existsSync(pidFile)) return false;
  const pid = Number.parseInt(readFileSync(pidFile, "utf8").trim(), 10);
  if (!Number.isSafeInteger(pid) || pid <= 0) return false;
  const result = spawnSync("tasklist.exe", ["/FI", `PID eq ${pid}`, "/FO", "CSV", "/NH"], {
    encoding: "utf8",
    windowsHide: true,
    timeout: 5_000
  });
  return result.status === 0 && result.stdout.toLowerCase().includes(`"nginx.exe","${pid}"`);
}
