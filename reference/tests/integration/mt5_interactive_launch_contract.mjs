import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const source = readFileSync(join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs"), "utf8");

if (!source.includes('MT5_SCHEDULED_START_TIMEOUT_SECONDS || 45')) {
  throw new Error("Scheduled interactive MT5 startup must fall back after 45 seconds by default.");
}
if (!source.includes('MT5_DIRECT_FALLBACK_ON_SCHEDULED_TIMEOUT ?? "true"')) {
  throw new Error("A scheduled start or overall timeout must retain its instrumented direct fallback.");
}
if (!source.includes("MT5_DIRECT_FALLBACK_TIMEOUT_MS") || !source.includes("directFallbackTimeoutMs")) {
  throw new Error("A scheduled-session timeout must grant its direct fallback a fresh bounded runtime budget.");
}
if (!source.includes('const optimizerDirectFallbackBlocked = run_type === "optimization"')
  || !source.includes("!optimizerDirectFallbackBlocked &&")) {
  throw new Error("Optimization must never launch the session-0 fallback; its bounded retry is owned by the autonomous loop.");
}
if (!source.includes('mt5.run_test.direct_fallback_skipped')) {
  throw new Error("Skipping the unsafe direct fallback after a scheduled stall must be visible to operators.");
}
if (!source.includes('MT5_DIRECT_FALLBACK_ON_SCHEDULED_LAUNCH_FAILURE ?? "true"')) {
  throw new Error("An unavailable interactive session must fall back to instrumented session-0 testing.");
}
if (!source.includes('"interactive_session_unavailable", "scheduled_task_create_failed", "scheduled_task_run_failed"')) {
  throw new Error("All pre-launch interactive task failures must use the direct fallback path.");
}
if (!source.includes("launch_fallback: result.launch_fallback || null")) {
  throw new Error("MT5 run results must expose whether direct fallback was used.");
}
if (!source.includes("prepareMt5AutomatedChartProfile(profile, context)")) {
  throw new Error("Automated MT5 launches must compact an oversized default chart profile.");
}
if (!source.includes('/MemoryException/i')) {
  throw new Error("MT5 memory exceptions must terminate the run through the fatal-log guard.");
}
if (!source.includes('MT5_DIRECT_REPORT_FALLBACK ?? "false"')) {
  throw new Error("A missing interactive report must not trigger a session-0 rerun by default.");
}
if (!source.includes('&& run_type !== "optimization"')) {
  throw new Error("Optimization must also be excluded from the optional direct report fallback.");
}
if (!source.includes("mt5.scheduled_task.silent_terminal_active")) {
  throw new Error("A silent but active MT5 terminal must not be killed as a stalled scheduled task.");
}
if (!source.includes("function readScheduledMt5TesterCompletionState(logPath, offset)")
  || !source.includes("MT5_SCHEDULED_REPORT_SETTLE_SECONDS || 15")
  || !source.includes('context.logStep?.("mt5.scheduled_task.report_complete"')
  || !source.includes("firstExistingMt5ReportPath(expectedMt5ReportPath, startedAt - 1000)")) {
  throw new Error("A completed scheduled test with a fresh native report must stop its lingering terminal without waiting for the full timeout or rerunning the test.");
}
if (!source.includes("MT5_COMPLETION_EVIDENCE_SETTLE_SECONDS || 15")
  || !source.includes('context.logStep?.("mt5.direct_test.evidence_complete"')
  || !source.includes("completedEvidenceObserved ? 0 : exitStatus")
  || !source.includes("isFreshFile(testerEvidencePath, startedAt - 1000)")) {
  throw new Error("A direct test with fresh native or tester evidence must stop its lingering terminal and return success without waiting for the full timeout.");
}
if (!source.includes("function mt5ProfileProcessProbe(profile)")
  || !source.includes("mt5.scheduled_task.process_probe_failed")
  || !source.includes("MT5_SCHEDULED_MISSING_PROCESS_CONFIRMATIONS || 3")
  || !source.includes("mt5.scheduled_task.process_absent_pending")) {
  throw new Error("Scheduled MT5 stall detection must distinguish a failed process probe and require repeated confirmed absence before termination.");
}
if (!source.includes("ensureWindowsInteractiveSession(runAsUser, context)")) {
  throw new Error("Scheduled MT5 launch must verify and reconnect the interactive Windows session.");
}
if (!source.includes('context.logStep?.("mt5.run_test.terminal_cleanup"') || !source.includes("const stoppedTerminalPids = terminateMt5ProfileProcesses(profile)")) {
  throw new Error("Every MT5 run must clean up lingering processes for its dedicated terminal profile before releasing the lock.");
}
if (!source.includes("[IO.Path]::GetDirectoryName($_.ExecutablePath), $profileDirectory") || !source.includes("terminal64|metatester64|metaeditor64")) {
  throw new Error("MT5 profile cleanup must include tester/editor children in the dedicated portable profile directory.");
}

console.log(JSON.stringify({
  ok: true,
  scheduled_start_timeout_seconds: 45,
  direct_start_fallback_default: true,
  optimizer_direct_fallback_blocked: true,
  direct_launch_failure_fallback_default: true,
  direct_report_fallback_default: false,
  silent_active_terminal_preserved: true,
  completed_report_stops_lingering_terminal: true,
  completed_direct_evidence_stops_lingering_terminal: true,
  failed_process_probe_preserved: true,
  confirmed_process_absence_required: true,
  interactive_session_recovery: true,
  post_run_terminal_cleanup: true
}, null, 2));
