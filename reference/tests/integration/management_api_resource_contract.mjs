import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const source = readFileSync(resolve("services/management_api/server.mjs"), "utf8");

const checks = {
  default_resources_use_quick_dashboard_snapshot: source.includes("function dashboardResourceStatus")
    && source.includes("quick: true")
    && source.includes("dashboardResourceStatus({ refresh })"),
  lightweight_status_avoids_blocking_os_resource_scan: source.includes("function lightweightStatus()")
    && source.includes("const resources = cachedResourceStatus(Math.max(resourceStatusCacheMs, 5 * 60 * 1000))")
    && source.includes("return processIsAlive(heartbeatPid);")
    && source.includes("loopRunning || activeToolEvidence || autonomousHeartbeatLooksHealthy")
    && source.includes("agent: normalizedAgent(controlState, resources, generatedAt)"),
  quick_runtime_avoids_cim_process_scan: source.includes("function quickRuntimeProcesses")
    && !source.match(/function quickRuntimeProcesses[\s\S]*?function runtimeProcesses/)?.[0]?.includes("quickProcessRowsByPid(")
    && !source.match(/function quickRuntimeProcesses[\s\S]*?function runtimeProcesses/)?.[0]?.includes("tasklistImageRows(")
    && !source.match(/function quickRuntimeProcesses[\s\S]*?function runtimeProcesses/)?.[0]?.includes("gatewayPidsFromNetstat(")
    && source.includes("if (quick) return quickRuntimeProcesses({ minAgeSeconds, timeoutMs });"),
  explicit_full_resources_bypass_quick_cache: source.includes("full")
    && source.includes("resourceStatus({ preferCache: false, quick: false, commandTimeoutMs: 10000 })"),
  quick_disk_uses_lightweight_drive_probe: source.includes("function quickDiskStatus")
    && source.includes("statfsSync(root)")
    && source.includes("source: \"node_statfs_quick\"")
    && source.includes("let disk = quick ? quickDiskStatus({ timeoutMs: commandTimeoutMs }) : diskStatus({ timeoutMs: commandTimeoutMs })"),
  quick_runtime_infers_loop_owned_mcp_child: source.includes("counts.tiro_mcp_child = 1")
    && source.includes('inferred.tiro_mcp_child = "fresh_autonomous_loop_heartbeat"'),
  quick_runtime_uses_background_gateway_probe: source.includes("async function refreshGatewayRuntimeProbe()")
    && source.includes('inferred.openclaw_gateway = "background_tcp_probe"')
    && source.includes('inferred.mt5_terminal = "active_mt5_tool_progress"')
};

const failures = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({ ok: true, checks }, null, 2));
