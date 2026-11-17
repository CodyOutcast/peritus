import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const wrapper = readFileSync(resolve("scripts/start_tiro_node_singleton.mjs"), "utf8");
const gatewayWrapper = readFileSync(resolve("scripts/start_openclaw_gateway_singleton.mjs"), "utf8");
const gatewayInstaller = readFileSync(resolve("scripts/install_openclaw_gateway_task.ps1"), "utf8");
const managementInstaller = readFileSync(resolve("scripts/install_management_api_task.ps1"), "utf8");
const loopInstaller = readFileSync(resolve("scripts/install_autonomous_loop_task.ps1"), "utf8");
const websiteInstaller = readFileSync(resolve("scripts/install_website_api_task.ps1"), "utf8");

const checks = {
  wrapper_spawns_detached_node_service: wrapper.includes("spawn(process.execPath, [scriptPath]")
    && wrapper.includes("detached: true")
    && wrapper.includes("windowsHide: true")
    && wrapper.includes('stdio: "ignore"')
    && wrapper.includes("child.unref()"),
  management_api_guard_uses_port_probe: wrapper.includes('service === "management_api"')
    && wrapper.includes("await managementApiRunning()")
    && wrapper.includes('reason: "management_api_port_already_listening"')
    && wrapper.includes("tcpPortListening(port)")
    && wrapper.includes('createConnection({ host: "127.0.0.1", port })')
    && wrapper.includes("setTimeout(() => finish(false), 3000)"),
  website_api_guard_uses_port_probe: wrapper.includes('service === "website_api"')
    && wrapper.includes("await websiteApiRunning()")
    && wrapper.includes('reason: "website_api_port_already_listening"')
    && wrapper.includes("serviceEnv.TIRO_WEBSITE_PORT || 18889"),
  website_api_uses_dedicated_service_environment: wrapper.includes('args.envFile || args["env-file"]')
    && websiteInstaller.includes('--env-file `"$ServiceEnvFile`"')
    && websiteInstaller.includes('authentication = "intentionally_disabled"')
    && !websiteInstaller.includes("TIRO_WEBSITE_API_TOKEN")
    && !websiteInstaller.includes("RandomNumberGenerator"),
  autonomous_loop_guard_uses_live_lock_pid: wrapper.includes('service === "autonomous_loop"')
    && wrapper.includes("autonomousLoopRunning()")
    && wrapper.includes('join(localWorkRoot, "control", "autonomous_loop.lock")')
    && wrapper.includes("process.kill(pid, 0)")
    && wrapper.includes("Number.isInteger(pid) && pid > 0 && processAlive(pid)"),
  autonomous_loop_guard_uses_fresh_heartbeat_signal: wrapper.includes('join(localWorkRoot, "control", "autonomous_loop_heartbeat.json")')
    && wrapper.includes("heartbeatFresh && loopProcessAlive(Number(heartbeat?.pid))")
    && wrapper.includes("heartbeatAgeMs < 10 * 60 * 1000"),
  wrapper_logs_daily_without_blocking_supervision: wrapper.includes('join(localWorkRoot, "logs", "scheduled_task_wrapper", `${day}.jsonl`)')
    && gatewayWrapper.includes('join(localWorkRoot, "logs", "scheduled_task_wrapper", `${day}.jsonl`)')
    && wrapper.includes('toISOString().slice(0, 10).replace(/-/g, "")')
    && wrapper.includes("Task wrapper logging must never block supervision."),
  installers_call_node_wrapper_directly: managementInstaller.includes('start_tiro_node_singleton.mjs')
    && loopInstaller.includes('start_tiro_node_singleton.mjs')
    && websiteInstaller.includes('start_tiro_node_singleton.mjs')
    && managementInstaller.includes("-Execute $node")
    && loopInstaller.includes("-Execute $node")
    && websiteInstaller.includes("-Execute $node")
    && !managementInstaller.includes("start_tiro_node_singleton.ps1")
    && !loopInstaller.includes("start_tiro_node_singleton.ps1"),
  website_api_has_watchdog_trigger: websiteInstaller.includes("$watchdogTrigger = New-ScheduledTaskTrigger")
    && websiteInstaller.includes("-RepetitionInterval (New-TimeSpan -Minutes 1)")
    && websiteInstaller.includes("$watchdogTrigger"),
  management_api_has_watchdog_trigger: managementInstaller.includes("$watchdogTrigger = New-ScheduledTaskTrigger")
    && managementInstaller.includes("-RepetitionInterval (New-TimeSpan -Minutes 1)")
    && managementInstaller.includes("$watchdogTrigger"),
  autonomous_loop_has_watchdog_trigger: loopInstaller.includes("$watchdogTrigger = New-ScheduledTaskTrigger")
    && loopInstaller.includes("-RepetitionInterval (New-TimeSpan -Minutes 1)")
    && loopInstaller.includes("$watchdogTrigger"),
  gateway_installer_preserves_generated_command: gatewayInstaller.includes("$generatedAction = @($existingTask.Actions)[0]")
    && gatewayInstaller.includes("$gatewayCommand = $generatedAction.Execute")
    && gatewayInstaller.includes("$generatedAction.Arguments -match '--gateway-command")
    && gatewayInstaller.includes('--gateway-command `"$gatewayCommand`"')
    && gatewayInstaller.includes("& $env:ComSpec /d /s /c")
    && gatewayInstaller.includes("gateway install --force --port $GatewayPort"),
  gateway_wrapper_uses_port_and_startup_process_guards: gatewayWrapper.includes('reason: "gateway_port_already_listening"')
    && gatewayWrapper.includes('reason: "gateway_start_in_progress"')
    && gatewayWrapper.includes("gatewayLockSnapshot()")
    && gatewayWrapper.includes("processAlive(pid)")
    && gatewayWrapper.includes("tcpPortListening(gatewayPort)"),
  gateway_wrapper_spawns_generated_command_detached: gatewayWrapper.includes("spawn(gatewayCommand, []")
    && gatewayWrapper.includes("detached: true")
    && gatewayWrapper.includes("windowsHide: true")
    && gatewayWrapper.includes('stdio: "ignore"')
    && gatewayWrapper.includes("child.unref()"),
  gateway_has_watchdog_and_restart_recovery: gatewayInstaller.includes("$watchdogTrigger = New-ScheduledTaskTrigger")
    && gatewayInstaller.includes("-RepetitionInterval (New-TimeSpan -Minutes 1)")
    && gatewayInstaller.includes("-RestartCount 999")
    && gatewayInstaller.includes("-RestartInterval (New-TimeSpan -Minutes 1)")
    && gatewayInstaller.includes("-StartWhenAvailable"),
  gateway_installer_enables_task_history_and_verifies_port: gatewayInstaller.includes('wevtutil.exe sl "Microsoft-Windows-TaskScheduler/Operational" /e:true')
    && gatewayInstaller.includes("Get-NetTCPConnection -LocalPort $GatewayPort -State Listen")
};

const failures = Object.entries(checks).filter(([, ok]) => !ok).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({ ok: true, checks }, null, 2));
