import { spawn } from "node:child_process";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "services", "management_api", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const testLocalWorkRoot = mkdtempSync(join(tmpdir(), "tiro-management-smoke-"));
const port = 28000 + Math.floor(Math.random() * 1000);
const token = "test-management-token-000000000000";
const manualSummaryMockRequests = [];
let autonomousLoopFixtureEndAt = "";

if (!existsSync(serverPath)) {
  throw new Error(`Missing management API server: ${serverPath}`);
}
const managementSource = readFileSync(serverPath, "utf8");
if (
  !managementSource.includes("parameter_manifest_json, alpha_signature_json") ||
  !managementSource.includes("alpha_core_policy_version, alpha_core_hash, alpha_core_components_json, backbone_filter_manifest_json") ||
  !managementSource.includes("alpha_signature_json = EXCLUDED.alpha_signature_json") ||
  !managementSource.includes("alpha_core_hash = EXCLUDED.alpha_core_hash") ||
  !managementSource.includes("materializedAlphaCore(metadata.alpha_signature") ||
  !managementSource.includes("jsonb(metadata.alpha_signature)")
) {
  throw new Error("Manual upload must persist its model-derived alpha signature and V3 core on strategy and variant records.");
}
for (const residue of ["localManualMq5Analysis", "manualUploadAnalysisDir", "scheduleManualUploadSummaryRefresh", "ai_summary_refresh"]) {
  if (managementSource.includes(residue)) throw new Error(`Removed manual classifier residue returned: ${residue}`);
}
if (managementSource.includes("cache_hit")) throw new Error("Manual classifier response must not expose obsolete cache metadata.");

writeAutonomousLoopFixture();
const deepSeekMock = createManualSummaryMockServer();
await listenHttpServer(deepSeekMock);
const deepSeekMockBaseUrl = `http://127.0.0.1:${deepSeekMock.address().port}`;

const child = spawn(process.execPath, [serverPath], {
  cwd: workspaceRoot,
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: dotenvPath,
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: testLocalWorkRoot,
    TIRO_AGENT_PROCESS_CONTROL_ENABLED: "false",
    TIRO_MANAGEMENT_BIND: "127.0.0.1",
    TIRO_MANAGEMENT_PORT: String(port),
    TIRO_MANAGEMENT_TOKEN: token,
    TIRO_DEEPSEEK_PROVIDER: "deepseek",
    TIRO_MODEL_ROUTING_MODE: "legacy_role",
    DEEPSEEK_API_KEY: "test-deepseek-key",
    DEEPSEEK_BASE_URL: deepSeekMockBaseUrl,
    TIRO_MANUAL_UPLOAD_SUMMARY_MODEL: "manual-summary-mock",
    TIRO_MANUAL_UPLOAD_SUMMARY_MAX_TOKENS: "8000",
    TIRO_MANUAL_UPLOAD_SUMMARY_RECOVERY_MAX_TOKENS: "16000",
    TIRO_MANUAL_UPLOAD_SUMMARY_THINKING_EFFORT: "low"
  },
  stdio: ["ignore", "pipe", "pipe"]
});

let stdout = "";
let stderr = "";
let childClosed = false;
child.stdout.on("data", (chunk) => {
  stdout += chunk.toString();
});
child.stderr.on("data", (chunk) => {
  stderr += chunk.toString();
});
child.on("close", () => {
  childClosed = true;
});

async function waitForServer() {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/healthz`);
      if (response.ok) return;
    } catch {
      // keep polling
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`Management API did not start. stdout=${stdout} stderr=${stderr}`);
}

async function fetchJson(path, options = {}) {
  const response = await fetch(`http://127.0.0.1:${port}${path}`, {
    ...options,
    headers: {
      ...(options.headers || {})
    }
  });
  const text = await response.text();
  let payload = null;
  try {
    payload = JSON.parse(text);
  } catch {
    payload = { raw: text };
  }
  return { response, payload };
}

function createManualSummaryMockServer() {
  return createServer(async (request, response) => {
    if (request.method !== "POST" || request.url !== "/chat/completions") {
      response.writeHead(404, { "Content-Type": "application/json" });
      response.end(JSON.stringify({ error: "not_found" }));
      return;
    }
    const body = await readRequestText(request);
    manualSummaryMockRequests.push(body);
    if (
      !body.includes("Classify the strategy into exactly one canonical strategy family") ||
      !body.includes("primary trade hypothesis") ||
      !["momentum", "trend following", "mean reversion", "breakout", "volatility"].every((family) => body.includes(family))
    ) {
      response.writeHead(400, { "Content-Type": "application/json" });
      response.end(JSON.stringify({ error: "missing canonical strategy-family instructions" }));
      return;
    }
    if (body.includes("MANUAL_AI_FAILURE_SENTINEL")) {
      response.writeHead(500, { "Content-Type": "application/json" });
      response.end(JSON.stringify({ error: "forced manual summary failure" }));
      return;
    }
    if (
      body.includes("MANUAL_LENGTH_RECOVERY_SENTINEL")
      && manualSummaryMockRequests.filter((item) => item.includes("MANUAL_LENGTH_RECOVERY_SENTINEL")).length === 1
    ) {
      response.writeHead(200, { "Content-Type": "application/json" });
      response.end(JSON.stringify({
        id: "manual-summary-mock-truncated",
        choices: [{ finish_reason: "length", message: { content: "" } }],
        usage: { prompt_tokens: 10, completion_tokens: 8000, completion_tokens_details: { reasoning_tokens: 8000 } }
      }));
      return;
    }
    response.writeHead(200, { "Content-Type": "application/json" });
    response.end(JSON.stringify({
      id: "manual-summary-mock-response",
      choices: [{
        finish_reason: "stop",
        message: {
          content: JSON.stringify({
            strategy_name: "MODEL_NAME_MUST_NOT_WIN",
            strategy_family: body.includes("MANUAL_INVALID_FAMILY_SENTINEL") ? "opening range breakout" : "trend following",
            rule_summary: "Trades continuation after the completed candle confirms trend direction.",
            logic_summary: "The EA waits for broker time and current-period ticks, then evaluates trend-continuation conditions before managing trades. This is generated by the mocked AI provider for the management API smoke test.",
            backbone_name: "Mocked AI Trend Continuation",
            backbone_narrative: "A current-period trend continuation expert advisor summarized by the provider.",
            backbone_tunables: {},
            filters: [],
            filter_rationale: "The source has no separate entry filters.",
            entry_logic: "Uses current-period tick handling and trend confirmation before entry.",
            exit_logic: "Uses the source-defined position management code.",
            risk_logic: "Uses source-defined lot, stop, or risk controls when present.",
            time_filters: "Uses broker server time when present.",
            indicators: ["price action"],
            trade_directions: ["long", "short"],
            warnings: [],
            confidence: "medium"
          })
        }
      }],
      usage: { prompt_tokens: 10, completion_tokens: 20 }
    }));
  });
}

function readRequestText(request) {
  return new Promise((resolve, reject) => {
    let text = "";
    request.setEncoding("utf8");
    request.on("data", (chunk) => {
      text += chunk;
    });
    request.on("end", () => resolve(text));
    request.on("error", reject);
  });
}

function listenHttpServer(server) {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      server.off("error", reject);
      resolve();
    });
  });
}

function closeHttpServer(server) {
  return new Promise((resolve, reject) => {
    server.close((error) => error ? reject(error) : resolve());
  });
}

function authHeaders(extra = {}) {
  return {
    Authorization: `Bearer ${token}`,
    ...extra
  };
}

function utcDateStamp(date = new Date()) {
  return [
    date.getUTCFullYear(),
    String(date.getUTCMonth() + 1).padStart(2, "0"),
    String(date.getUTCDate()).padStart(2, "0")
  ].join("");
}

function assertSameItems(actual, expected, label) {
  const left = Array.isArray(actual) ? [...actual].sort() : [];
  const right = [...expected].sort();
  if (JSON.stringify(left) !== JSON.stringify(right)) {
    throw new Error(`${label} mismatch: expected ${JSON.stringify(right)}, got ${JSON.stringify(actual)}`);
  }
}

function writeAutonomousLoopFixture() {
  const now = Date.now() - 10 * 60 * 1000;
  autonomousLoopFixtureEndAt = new Date(now + 30000).toISOString();
  const strategyId = "SMOKE-WORK-SUMMARY";
  const variantId = `${strategyId}-V1`;
  const finalPostflightMessage = `Final pass postflight failed for ${strategyId}: final_metadata_not_canonical`;
  const broadPostflightStrategyId = "SMOKE-BROAD-POSTFLIGHT-OPEN";
  const broadPostflightVariantId = `${broadPostflightStrategyId}-V2`;
  const broadPostflightMessage = `Broad characterization postflight failed for ${broadPostflightStrategyId}: monthly_return_series_not_recorded`;
  const rows = [
    {
      at: new Date(now).toISOString(),
      pid: 1,
      event: "cycle.start",
      seed: {
        strategy_id: strategyId,
        variant_id: variantId,
        symbol: "EURUSD",
        timeframe: "M15",
        from_date: "2020.01.01",
        to_date: "2025.01.01"
      }
    },
    {
      at: new Date(now + 1000).toISOString(),
      pid: 1,
      event: "candidate.generated",
      strategy_id: strategyId,
      variant_id: variantId,
      source: "model:smoke",
      strategy_name: "SmokeSummary(EURUSD_M15)"
    },
    {
      at: new Date(now + 2000).toISOString(),
      pid: 1,
      event: "candidate.compile_failed",
      strategy_id: strategyId,
      variant_id: variantId,
      attempt: 0,
      diagnostics: { failure_reason: "compiled_ex5_missing" }
    },
    {
      at: new Date(now + 3000).toISOString(),
      pid: 1,
      event: "candidate.compile_ok",
      strategy_id: strategyId,
      variant_id: variantId,
      attempt: 1
    },
    {
      at: new Date(now + 4000).toISOString(),
      pid: 1,
      event: "tool.call",
      tool: "mt5.run_test",
      ok: true,
      duration_ms: 1000
    },
    {
      at: new Date(now + 5000).toISOString(),
      pid: 1,
      event: "cycle.completed",
      strategy_id: strategyId,
      variant_id: variantId,
      run_id: "SMOKE-RUN-WORK-SUMMARY",
      strategy_status: "rejected",
      broad_outcome: "rejected",
      evaluation: {
        passed: false,
        reason: "Broad characterization rejected: smoke fixture.",
        metrics: { profit_factor: 0.9, trade_count: 100, robust_factor: -1 }
      }
    },
    {
      at: new Date(now + 6000).toISOString(),
      pid: 1,
      event: "cycle.resource_skipped",
      reasons: ["mt5_processes_active=1"]
    },
    {
      at: new Date(now + 7000).toISOString(),
      pid: 1,
      event: "cycle.resource_skipped",
      reasons: ["mt5_processes_active=1"]
    },
    {
      at: new Date(now + 7200).toISOString(),
      pid: 1,
      event: "candidate.compile_failed",
      strategy_id: "SMOKE-RECURRING-COMPILE-1",
      variant_id: "SMOKE-RECURRING-COMPILE-1-V1",
      attempt: 0,
      diagnostics: { failure_reason: "metaeditor_output_path_drift" }
    },
    {
      at: new Date(now + 7400).toISOString(),
      pid: 1,
      event: "candidate.compile_failed",
      strategy_id: "SMOKE-RECURRING-COMPILE-2",
      variant_id: "SMOKE-RECURRING-COMPILE-2-V1",
      attempt: 0,
      diagnostics: { failure_reason: "metaeditor_output_path_drift" }
    },
    {
      at: new Date(now + 7600).toISOString(),
      pid: 1,
      event: "candidate.compile_failed",
      strategy_id: "SMOKE-RECURRING-COMPILE-3",
      variant_id: "SMOKE-RECURRING-COMPILE-3-V1",
      attempt: 0,
      diagnostics: { failure_reason: "metaeditor_output_path_drift" }
    },
    {
      at: new Date(now + 7800).toISOString(),
      pid: 1,
      event: "cycle.start",
      seed: {
        strategy_id: "SMOKE-AFTER-RECURRING-COMPILE",
        variant_id: "SMOKE-AFTER-RECURRING-COMPILE-V1",
        symbol: "USDJPY",
        timeframe: "M10"
      }
    },
    {
      at: new Date(now + 7900).toISOString(),
      pid: 1,
      event: "candidate.source_verification_failed",
      strategy_id: "SMOKE-SEMANTIC-SOURCE",
      variant_id: "SMOKE-SEMANTIC-SOURCE-V1",
      model_issue_codes: ["ORDER_CANCEL_MISUSE"],
      model_issue_summaries: [{
        severity: "error",
        code: "ORDER_CANCEL_MISUSE",
        line: 113,
        message: "OnTradeTransaction selects the filled pending order after it has left the active order pool."
      }]
    },
    {
      at: new Date(now + 7950).toISOString(),
      pid: 1,
      event: "candidate.source_verification_passed",
      strategy_id: "SMOKE-SEMANTIC-PASSED",
      variant_id: "SMOKE-SEMANTIC-PASSED-V1",
      model_issue_codes: []
    },
    {
      at: new Date(now + 7960).toISOString(),
      pid: 1,
      event: "candidate.validation_failed",
      strategy_id: "SMOKE-VALIDATION-DEDUP",
      variant_id: "SMOKE-VALIDATION-DEDUP-V1",
      errors: ["smoke_has_new_bar_gate"]
    },
    {
      at: new Date(now + 7970).toISOString(),
      pid: 1,
      event: "autonomous_loop.validation",
      status: "failed",
      payload: { errors: ["smoke_has_new_bar_gate"], checks: { smoke_has_new_bar_gate: false } }
    },
    {
      at: new Date(now + 7975).toISOString(),
      pid: 1,
      event: "candidate.terminal_failed",
      strategy_id: "SMOKE-VALIDATION-DEDUP",
      variant_id: "SMOKE-VALIDATION-DEDUP-V1",
      error_code: "candidate_validation_failed",
      message: "Strategy validation failed: smoke_has_new_bar_gate"
    },
    {
      at: new Date(now + 7980).toISOString(),
      pid: 1,
      event: "work_item.failed",
      strategy_id: "SMOKE-VALIDATION-DEDUP",
      variant_id: "SMOKE-VALIDATION-DEDUP-V1",
      error_code: "candidate_validation_failed",
      message: "Strategy validation failed: smoke_has_new_bar_gate"
    },
    {
      at: new Date(now + 8000).toISOString(),
      pid: 1,
      event: "work_item.failed",
      work_item_id: "work_smoke_final_metadata_1",
      kind: "condition_final_reoptimization",
      strategy_id: strategyId,
      variant_id: variantId,
      message: finalPostflightMessage
    },
    {
      at: new Date(now + 8500).toISOString(),
      pid: 1,
      event: "cycle.failed",
      strategy_id: strategyId,
      variant_id: variantId,
      message: finalPostflightMessage
    },
    {
      at: new Date(now + 8750).toISOString(),
      pid: 1,
      event: "work_item.failed",
      work_item_id: "work_smoke_mt5_report_present_failure",
      kind: "fresh_candidate_broad_characterization",
      strategy_id: "SMOKE-MT5-REPORT-PRESENT",
      variant_id: "SMOKE-MT5-REPORT-PRESENT-V1",
      message: "mt5.run_test failed: {\"ok\":false,\"data\":{\"report_exists\":true,\"native_report_missing\":false,\"exit_status\":1,\"fatal_log_match\":{\"pattern\":\"tester stopped\"},\"report_path\":\"C:\\\\Tiro\\\\local_work\\\\runs\\\\smoke\\\\report.xml\",\"mt5_report_actual_path\":\"C:\\\\MT5Pool\\\\mt5-01\\\\TiroReports\\\\smoke\\\\report.xml.htm\"}}"
    },
    {
      at: new Date(now + 9000).toISOString(),
      pid: 1,
      event: "loop.mcp_connected"
    },
    {
      at: new Date(now + 10000).toISOString(),
      pid: 1,
      event: "cleanup.temp_build",
      path: "C:\\temp\\smoke_build"
    },
    {
      at: new Date(now + 10500).toISOString(),
      pid: 1,
      event: "condition.refinement_failed",
      strategy_id: broadPostflightStrategyId,
      variant_id: broadPostflightVariantId,
      condition_id: "condition_smoke_broad_postflight_open",
      stage: "optimization",
      message: broadPostflightMessage
    },
    {
      at: new Date(now + 10600).toISOString(),
      pid: 1,
      event: "cycle.start",
      seed: {
        strategy_id: "SMOKE-UNRELATED-LATER-PROGRESS",
        variant_id: "SMOKE-UNRELATED-LATER-PROGRESS-V1",
        symbol: "XAUUSD",
        timeframe: "M15"
      }
    },
    {
      at: new Date(now + 11000).toISOString(),
      pid: 1,
      event: "portfolio_evidence_refresh.start",
      strategy_id: strategyId,
      variant_id: variantId,
      symbol: "EURUSD",
      timeframe: "M15"
    },
    {
      at: new Date(now + 12000).toISOString(),
      pid: 1,
      event: "portfolio_evidence_refresh.completed",
      result_status: "portfolio_evidence_recorded",
      strategy_id: strategyId,
      variant_id: variantId,
      run_id: "SMOKE-PORTFOLIO-EVIDENCE-RUN",
      monthly_return_series: { recorded: true, month_count: 6 },
      metric_snapshot_recorded: true
    },
    {
      at: new Date(now + 13000).toISOString(),
      pid: 1,
      event: "mt5.profile_lock.acquired",
      tool: "mt5.run_test",
      terminal_profile_id: "mt5-smoke",
      waited_ms: 1
    },
    {
      at: new Date(now + 14000).toISOString(),
      pid: 1,
      event: "mt5.scheduled_task.finished",
      tool: "mt5.run_test",
      task_name: "TiroMT5_smoke",
      task_last_result: "0",
      timed_out: false
    },
    {
      at: new Date(now + 15000).toISOString(),
      pid: 1,
      event: "external_research.local_only",
      reason: "provider_not_due",
      research_depth: "deep_search",
      provider_slot: 2,
      provider_sequence: 42
    },
    {
      at: new Date(now + 16000).toISOString(),
      pid: 1,
      event: "tool.call",
      tool: "research.web_search",
      ok: true,
      request_id: "REQ-SMOKE-UNIFUNCS-DEEP-SEARCH",
      provider: "unifuncs",
      service: "deep_search",
      research_depth: "deep_search",
      paid_provider_called: true,
      duration_ms: 700
    },
    {
      at: new Date(now + 17000).toISOString(),
      pid: 1,
      event: "external_research.completed",
      provider: "unifuncs",
      paid_provider_called: true,
      research_depth: "deep_search",
      reason: "provider_duty_cycle",
      provider_slot: 6,
      provider_sequence: 46,
      source_count: 4
    },
    {
      at: new Date(now + 17500).toISOString(),
      pid: 1,
      event: "tool.call",
      tool: "research.web_search",
      ok: true,
      request_id: "REQ-SMOKE-UNIFUNCS-UNTRACKED",
      provider: "unifuncs",
      service: "deep_search",
      research_depth: "deep_search",
      paid_provider_called: true,
      duration_ms: 900
    },
    {
      at: new Date(now + 18000).toISOString(),
      pid: 1,
      event: "knowledge_refresh.completed",
      provider: "unifuncs",
      paid_provider_called: true,
      research_depth: "deep_research",
      topic_id: "smoke-research-topic"
    },
    {
      at: new Date(now + 18100).toISOString(),
      pid: 1,
      event: "candidate.idea_generated",
      strategy_id: "SMOKE-DUPLICATE-CHECK-FAILURE",
      variant_id: "SMOKE-DUPLICATE-CHECK-FAILURE-V1",
      source: "model:smoke",
      strategy_name: "SmokeDedupeFailure(EURUSD_M15)"
    },
    {
      at: new Date(now + 18200).toISOString(),
      pid: 1,
      event: "tool.call",
      tool: "memory.search_similar_alpha",
      ok: false,
      duration_ms: 50
    },
    {
      at: new Date(now + 18300).toISOString(),
      pid: 1,
      event: "candidate.duplicate_check_retry",
      status: "warning",
      strategy_id: "SMOKE-DUPLICATE-CHECK-FAILURE",
      variant_id: "SMOKE-DUPLICATE-CHECK-FAILURE-V1",
      attempt: 1,
      next_attempt: 2,
      max_attempts: 2,
      message: "PostgreSQL and Vectorize were unavailable."
    },
    {
      at: new Date(now + 18400).toISOString(),
      pid: 1,
      event: "tool.call",
      tool: "memory.search_similar_alpha",
      ok: false,
      duration_ms: 50
    },
    {
      at: new Date(now + 18500).toISOString(),
      pid: 1,
      event: "candidate.duplicate_check_failed",
      status: "failed",
      terminal: true,
      handled: true,
      action: "candidate_skipped",
      strategy_id: "SMOKE-DUPLICATE-CHECK-FAILURE",
      variant_id: "SMOKE-DUPLICATE-CHECK-FAILURE-V1",
      attempt_count: 2,
      retry_count: 1,
      error_code: "duplicate_alpha_check_unavailable",
      message: "Duplicate-alpha search remained unavailable after one retry.",
      next_action: "continue_with_next_candidate"
    },
    {
      at: new Date(now + 18600).toISOString(),
      pid: 1,
      event: "work_item.failed",
      work_item_id: "work_smoke_duplicate_check_failure",
      kind: "fresh_candidate_broad_characterization",
      status: "failed",
      handled: true,
      error_code: "duplicate_alpha_check_unavailable",
      result_status: "duplicate_check_failed",
      message: "Duplicate-alpha search remained unavailable after one retry."
    },
    ...Array.from({ length: 3 }, (_, index) => ({
      at: new Date(now + 19000 + index * 100).toISOString(),
      pid: 1,
      event: "model.call_failed",
      provider: "deepseek",
      model: "deepseek-v4-flash",
      model_role: "routine",
      purpose: "mql5_semantic_flash_preflight",
      message: "DeepSeek response for mql5_semantic_flash_preflight was truncated before valid JSON.",
      failure_stage: "model_completion",
      finish_reason: "length",
      max_tokens: 20000,
      max_tokens_env: "TIRO_AUTONOMOUS_MQL5_SEMANTIC_FLASH_PREFLIGHT_MAX_TOKENS",
      request_signature: { sha256_16: `flash-request-${index}`, total_char_count: 30000 },
      response_signature: { sha256_16: `flash-response-${index}`, char_count: 0, finish_reason: "length" }
    })),
    {
      at: new Date(now + 19400).toISOString(),
      pid: 1,
      event: "candidate.semantic_flash_preflight_completed",
      strategy_id: "SMOKE-MODEL-FLASH-RECOVERY",
      variant_id: "SMOKE-MODEL-FLASH-RECOVERY-V1",
      confidence: "low",
      issue_count: 0,
      issue_codes: []
    },
    ...Array.from({ length: 3 }, (_, index) => ({
      at: new Date(now + 19500 + index * 100).toISOString(),
      pid: 1,
      event: "model.call_failed",
      provider: "deepseek",
      model: "deepseek-v4-flash",
      model_role: "routine",
      purpose: "duplicate_alpha_binary_adjudication",
      message: "DeepSeek response for duplicate_alpha_binary_adjudication was truncated before valid JSON.",
      failure_stage: "model_completion",
      finish_reason: "length",
      max_tokens: 2000,
      max_tokens_env: "TIRO_AUTONOMOUS_DUPLICATE_ADJUDICATION_MAX_TOKENS",
      request_signature: { sha256_16: `duplicate-request-${index}`, total_char_count: 3800 },
      response_signature: { sha256_16: `duplicate-response-${index}`, char_count: 0, finish_reason: "length" }
    })),
    {
      at: new Date(now + 19800).toISOString(),
      pid: 1,
      event: "candidate.duplicate_adjudication_retry",
      status: "warning",
      strategy_id: "SMOKE-MODEL-DUPLICATE-RECOVERY",
      variant_id: "SMOKE-MODEL-DUPLICATE-RECOVERY-V1",
      attempt: 1,
      next_attempt: 2,
      max_attempts: 2,
      message: "Duplicate-alpha adjudication response was truncated."
    },
    {
      at: new Date(now + 19900).toISOString(),
      pid: 1,
      event: "candidate.duplicate_checked",
      strategy_id: "SMOKE-MODEL-DUPLICATE-RECOVERY",
      variant_id: "SMOKE-MODEL-DUPLICATE-RECOVERY-V1",
      policy_version: "v2",
      final_decision: "block",
      decision_source: "binary_adjudication",
      adjudication_used: true
    },
    ...Array.from({ length: 3 }, (_, index) => ({
      at: new Date(now + 20100 + index * 100).toISOString(),
      pid: 1,
      event: "model.call_failed",
      provider: "deepseek",
      model: "deepseek-v4-pro",
      model_role: "reasoning",
      purpose: "candidate_source_generation",
      message: "DeepSeek response for candidate_source_generation was truncated before valid JSON.",
      failure_stage: "model_completion",
      finish_reason: "length",
      max_tokens: 20000,
      max_tokens_env: "TIRO_AUTONOMOUS_MODEL_MAX_TOKENS",
      request_signature: { sha256_16: `source-request-${index}`, total_char_count: 38000 },
      response_signature: { sha256_16: `source-response-${index}`, char_count: 0, finish_reason: "length" }
    })),
    {
      at: new Date(now + 20500).toISOString(),
      pid: 1,
      event: "candidate.model_retry_recovered",
      strategy_id: "SMOKE-MODEL-SOURCE-RECOVERY",
      variant_id: "SMOKE-MODEL-SOURCE-RECOVERY-V1",
      stage: "source",
      attempt: 1
    },
    ...Array.from({ length: 3 }, (_, index) => ({
      at: new Date(now + 20700 + index * 100).toISOString(),
      pid: 1,
      event: "candidate.repair_failed",
      strategy_id: `SMOKE-FILTER-REPAIR-${index}`,
      variant_id: `SMOKE-FILTER-REPAIR-${index}-V1`,
      issue_kind: "source_semantic_verification",
      message: "Filtered candidate source must declare input bool UseFilters = true for evidence-only filter evaluation."
    })),
    ...Array.from({ length: 3 }, (_, index) => ([
      {
        at: new Date(now + 20800 + index * 100).toISOString(),
        pid: 1,
        event: "model.call_failed",
        provider: "deepseek",
        model: "deepseek-v4-pro",
        model_role: "reasoning",
        purpose: "mql5_semantic_review",
        message: "DeepSeek response for mql5_semantic_review was truncated before valid JSON.",
        failure_stage: "model_completion",
        finish_reason: "length",
        max_tokens: 20000,
        max_tokens_env: "TIRO_AUTONOMOUS_MQL5_SEMANTIC_REVIEW_MAX_TOKENS",
        request_signature: { sha256_16: `semantic-request-${index}`, total_char_count: 52000 },
        response_signature: { sha256_16: `semantic-response-${index}`, char_count: 0, finish_reason: "length" }
      },
      {
        at: new Date(now + 20850 + index * 100).toISOString(),
        pid: 1,
        event: "cycle.failed",
        status: "failed",
        strategy_id: `SMOKE-SEMANTIC-MODEL-${index}`,
        message: "DeepSeek response for mql5_semantic_review was truncated before valid JSON."
      }
    ])).flat(),
    {
      at: new Date(now + 21100).toISOString(),
      pid: 1,
      event: "loop.boot",
      config: {
        model_payload_policy_version: "bounded_json_v8",
        repair_response_validation_max_attempts: 2,
        mql5_semantic_flash_preflight_max_tokens: 30000,
        mql5_semantic_flash_preflight_thinking_effort: "none",
        mql5_semantic_review_max_tokens: 30000,
        model_max_tokens: 30000
      }
    },
    ...Array.from({ length: 3 }, (_, index) => ({
      at: new Date(now + 21400 + index * 100).toISOString(),
      pid: 1,
      event: "tool.safe_failed",
      tool: "research.web_search",
      logical_tool: "research.deep_search",
      provider: "unifuncs",
      service: "deep_search",
      message: "research.web_search failed: Provider budget cap would be exceeded."
    })),
    {
      at: new Date(now + 21600).toISOString(),
      pid: 1,
      event: "external_research.provider_unavailable",
      strategy_id: "SMOKE-OPTIONAL-RESEARCH-BUDGET",
      fallback_source_count: 2,
      research_depth: "deep_search"
    },
    {
      at: new Date(now + 21800).toISOString(),
      pid: 1,
      event: "model.call_failed",
      provider: "deepseek",
      model: "deepseek-v4-flash",
      model_role: "routine",
      purpose: "mql5_semantic_flash_preflight",
      message: "DeepSeek response did not contain message content.",
      failure_stage: "model_completion",
      finish_reason: "stop",
      max_tokens: 30000,
      max_tokens_env: "TIRO_AUTONOMOUS_MQL5_SEMANTIC_FLASH_PREFLIGHT_MAX_TOKENS",
      request_signature: { sha256_16: "empty-flash-request", total_char_count: 18000 },
      response_signature: { sha256_16: "e3b0c44298fc1c14", char_count: 0, finish_reason: "stop", missing_content: true }
    },
    {
      at: new Date(now + 21900).toISOString(),
      pid: 1,
      event: "model.call_empty_retry_recovered",
      provider: "deepseek",
      model: "deepseek-v4-flash",
      model_role: "routine",
      purpose: "mql5_semantic_flash_preflight",
      max_tokens: 30000,
      request_signature: { sha256_16: "empty-flash-retry-request", total_char_count: 18100 },
      response_signature: { sha256_16: "empty-flash-retry-response", char_count: 900, finish_reason: "stop" }
    }
  ];
  const providerRows = [
    {
      usage_event_id: "provider_usage_smoke_deep_search",
      created_at: new Date(now + 16000).toISOString(),
      provider: "unifuncs",
      service: "deep_search",
      operation: "deep_search",
      status: "ok",
      request_units: 1,
      estimated_usd: 0.1,
      metadata: { research_depth: "deep_search" },
      duration_ms: 700
    },
    {
      usage_event_id: "provider_usage_smoke_deep_research",
      created_at: new Date(now + 18000).toISOString(),
      provider: "unifuncs",
      service: "deep_research",
      operation: "deep_research",
      status: "ok",
      request_units: 1,
      estimated_usd: 0.5,
      metadata: { research_depth: "deep_research" },
      duration_ms: 1200
    }
  ];
  const dir = join(testLocalWorkRoot, "logs", "autonomous_loop");
  mkdirSync(dir, { recursive: true });
  writeFileSync(
    join(dir, `${utcDateStamp(new Date(now))}.jsonl`),
    `${rows.map((row) => JSON.stringify(row)).join("\n")}\n`,
    "utf8"
  );
  const providerDir = join(testLocalWorkRoot, "budget", "provider_usage");
  mkdirSync(providerDir, { recursive: true });
  writeFileSync(
    join(providerDir, `${utcDateStamp(new Date(now))}.jsonl`),
    `${providerRows.map((row) => JSON.stringify(row)).join("\n")}\n`,
    "utf8"
  );
}

function appendAutonomousLoopRows(rows) {
  const dir = join(testLocalWorkRoot, "logs", "autonomous_loop");
  mkdirSync(dir, { recursive: true });
  const groups = new Map();
  for (const row of rows) {
    const stamp = utcDateStamp(new Date(row.at));
    groups.set(stamp, [...(groups.get(stamp) || []), row]);
  }
  for (const [stamp, datedRows] of groups) {
    appendFileSync(
      join(dir, `${stamp}.jsonl`),
      `${datedRows.map((row) => JSON.stringify(row)).join("\n")}\n`,
      "utf8"
    );
  }
}

try {
  await waitForServer();

  const denied = await fetchJson("/api/status");
  if (denied.response.status !== 401) {
    throw new Error(`Expected unauthenticated /api/status to return 401, got ${denied.response.status}`);
  }

  const status = await fetchJson("/api/status", {
    headers: authHeaders()
  });
  if (!status.response.ok || !status.payload?.ok || !status.payload?.control?.state) {
    throw new Error(`Authenticated /api/status failed: ${JSON.stringify(status.payload)}`);
  }
  if (!status.response.headers.get("cache-control")?.includes("no-store")) {
    throw new Error(`Authenticated /api/status must not be cacheable, got Cache-Control=${status.response.headers.get("cache-control")}`);
  }
  if (!status.payload?.snapshot_at || !status.payload?.server_time?.utc || !status.payload?.server_time?.utc_offset || !status.payload?.agent?.snapshot_at) {
    throw new Error(`Authenticated /api/status missing explicit snapshot/server clock fields: ${JSON.stringify(status.payload)}`);
  }
  if (status.payload?.resources?.ram_percent === undefined || status.payload?.resources?.disk_percent === undefined || !status.payload?.resource_dashboard?.resources) {
    throw new Error(`Authenticated /api/status missing normalized resource dashboard fields: ${JSON.stringify(status.payload?.resources)}`);
  }

  const liteStatus = await fetchJson("/api/status?lite=true", {
    headers: authHeaders()
  });
  if (!liteStatus.response.ok || !liteStatus.payload?.ok || liteStatus.payload?.lightweight !== true || !liteStatus.payload?.agent?.snapshot_at) {
    throw new Error(`Authenticated lightweight /api/status contract failed: ${JSON.stringify(liteStatus.payload)}`);
  }
  if (liteStatus.payload?.resources || liteStatus.payload?.recent || liteStatus.payload?.database) {
    throw new Error(`Lightweight /api/status should not include heavy resource/log/database sections: ${JSON.stringify(Object.keys(liteStatus.payload || {}))}`);
  }

  const control = await fetchJson("/api/control", {
    headers: authHeaders()
  });
  if (!control.response.ok || !control.payload?.ok || !control.payload?.mode || !control.payload?.updated_at) {
    throw new Error(`Authenticated /api/control contract failed: ${JSON.stringify(control.payload)}`);
  }
  assertSameItems(control.payload.allowed_actions, ["pause", "turn_off"], "running control actions");

  const resources = await fetchJson("/api/resources", {
    headers: authHeaders()
  });
  if (!resources.response.ok || !resources.payload?.ok || resources.payload?.memory?.used_pct === undefined || !resources.payload?.process_summary) {
    throw new Error(`Authenticated /api/resources failed: ${JSON.stringify(resources.payload)}`);
  }
  if (!resources.payload?.resources || resources.payload.resources.ram_percent === undefined || !Array.isArray(resources.payload?.runtime?.processes)) {
    throw new Error(`Resource dashboard contract fields missing: ${JSON.stringify(resources.payload)}`);
  }
  for (const key of ["tiro_management_api", "tiro_autonomous_loop", "openclaw_gateway", "tiro_mcp_child", "mt5_terminal", "mt5_metaeditor"]) {
    if (!(key in resources.payload.process_summary.counts) || !(key in resources.payload.process_summary.running)) {
      throw new Error(`Resource process summary missing expected service ${key}: ${JSON.stringify(resources.payload.process_summary)}`);
    }
  }

  const logs = await fetchJson("/api/logs/tool_calls?limit=10", {
    headers: authHeaders()
  });
  if (!logs.response.ok || !logs.payload?.ok || !Array.isArray(logs.payload.entries)) {
    throw new Error(`Authenticated tool log request failed: ${JSON.stringify(logs.payload)}`);
  }

  const agentSteps = await fetchJson("/api/logs/agent_steps?limit=10", {
    headers: authHeaders()
  });
  if (!agentSteps.response.ok || !agentSteps.payload?.ok || !Array.isArray(agentSteps.payload.rows)) {
    throw new Error(`Authenticated agent steps request failed: ${JSON.stringify(agentSteps.payload)}`);
  }
  if (agentSteps.payload.rows.length > 0) {
    const row = agentSteps.payload.rows[0];
    if (!row.event_id || !row.category || !row.action || row.is_routine === undefined) {
      throw new Error(`Agent activity row missing semantic fields: ${JSON.stringify(row)}`);
    }
    const unknownRows = agentSteps.payload.rows.filter((item) => item.status === "unknown");
    if (unknownRows.length) {
      throw new Error(`Agent activity rows should only be unknown when genuinely unclassifiable: ${JSON.stringify(unknownRows)}`);
    }
  }

  // This smoke test also reads database events; include the full bounded list
  // so live failures cannot displace a fixture whose resolution is monitoring.
  const workSummary = await fetchJson(`/api/agent/work-summary?window_hours=1&cadence_hours=12&limit=100&refresh=true&period_end=${encodeURIComponent(autonomousLoopFixtureEndAt)}`, {
    headers: authHeaders()
  });
  if (!workSummary.response.ok || !workSummary.payload?.ok || !workSummary.payload?.progress || !Array.isArray(workSummary.payload?.problems)) {
    throw new Error(`Agent work summary endpoint failed: ${JSON.stringify(workSummary.payload)}`);
  }
  if (
    workSummary.payload.progress.cycles_started < 1
    || workSummary.payload.progress.candidate_ideas_generated !== 1
    || workSummary.payload.progress.candidates_generated < 1
    || workSummary.payload.progress.duplicate_alpha_check_retries !== 2
    || workSummary.payload.progress.duplicate_alpha_check_failures !== 1
  ) {
    throw new Error(`Agent work summary did not include autonomous loop fixture: ${JSON.stringify(workSummary.payload.progress)}`);
  }
  const modelProgress = workSummary.payload.progress;
  if (
    !Number.isInteger(modelProgress.model_call_failures)
    || !Number.isInteger(modelProgress.model_calls_completed)
    || !Number.isInteger(modelProgress.model_call_attempts)
    || modelProgress.model_call_attempts !== modelProgress.model_call_failures + modelProgress.model_calls_completed
    || !Number.isFinite(modelProgress.model_call_failure_rate_pct)
    || !Number.isInteger(modelProgress.model_retry_recoveries)
    || !Number.isInteger(modelProgress.terminal_model_failures)
  ) {
    throw new Error(`Agent work summary did not separate model call, recovery, and terminal metrics: ${JSON.stringify(modelProgress)}`);
  }
  if (
    workSummary.payload.progress.unifuncs_provider_attempts !== 3 ||
    workSummary.payload.progress.unifuncs_provider_calls !== 3 ||
    workSummary.payload.progress.unifuncs_deep_provider_calls !== 3 ||
    workSummary.payload.progress.legacy_unifuncs_web_search_calls !== 0 ||
    workSummary.payload.progress.unifuncs_deep_search_calls !== 2 ||
    workSummary.payload.progress.unifuncs_deep_research_calls !== 1 ||
    workSummary.payload.progress.external_research_provider_calls !== 1 ||
    workSummary.payload.progress.knowledge_refresh_provider_calls !== 1
  ) {
    throw new Error(`Agent work summary did not expose UniFuncs deep research usage: ${JSON.stringify(workSummary.payload.progress)}`);
  }
  if (
    workSummary.payload.research?.unifuncs?.calls !== 3 ||
    workSummary.payload.research?.unifuncs?.event_confirmed_calls !== 2 ||
    workSummary.payload.research?.unifuncs?.ledger_missing_calls !== 1 ||
    workSummary.payload.research?.unifuncs?.estimated_untracked_usd <= 0 ||
    workSummary.payload.research?.unifuncs?.by_service?.deep_search?.calls !== 2 ||
    workSummary.payload.research?.unifuncs?.by_service?.deep_research?.calls !== 1 ||
    !/research\.web_search/.test(workSummary.payload.research?.note || "")
  ) {
    throw new Error(`Agent work summary research block is missing provider ledger detail: ${JSON.stringify(workSummary.payload.research)}`);
  }
  if (!workSummary.payload.summary || !workSummary.payload.period?.start_at || !workSummary.payload.next_update_after) {
    throw new Error(`Agent work summary missing dashboard fields: ${JSON.stringify(workSummary.payload)}`);
  }
  if (!/UniFuncs paid provider attempt/i.test(workSummary.payload.summary)) {
    throw new Error(`Agent work summary narrative did not mention UniFuncs provider usage: ${workSummary.payload.summary}`);
  }
  if (!/Model reliability: \d+ failed call\(s\) out of \d+ attempt\(s\)/i.test(workSummary.payload.summary)) {
    throw new Error(`Agent work summary narrative did not explain model call reliability: ${workSummary.payload.summary}`);
  }
  if (
    !/discarded before source generation after bounded duplicate checks/i.test(workSummary.payload.summary)
    || !/no retry work was queued/i.test(workSummary.payload.summary)
  ) {
    throw new Error(`Agent work summary did not explain the bounded terminal de-duplication failure: ${workSummary.payload.summary}`);
  }
  if (
    !/resource guard blocked 2 cycle attempt/i.test(workSummary.payload.headline || "") ||
    !/Operational impact: the resource guard blocked 2 cycle attempt/i.test(workSummary.payload.summary || "") ||
    workSummary.payload.operational_health?.resource_guard_blocked_attempts !== 2
  ) {
    throw new Error(`Agent work summary hid resource-guard throughput impact: ${JSON.stringify(workSummary.payload.operational_health)}`);
  }
  if (workSummary.payload.limit !== 100 || workSummary.payload.window_hours !== 1 || workSummary.payload.cadence_hours !== 12) {
    throw new Error(`Agent work summary did not echo query contract fields: ${JSON.stringify(workSummary.payload)}`);
  }
  if (!workSummary.payload.problems.some((problem) => problem.category === "compile" && problem.solved === true)) {
    throw new Error(`Agent work summary did not classify the repaired compile problem: ${JSON.stringify(workSummary.payload.problems)}`);
  }
  const duplicateCheckProblem = workSummary.payload.problems.find((problem) => (
    problem.category === "memory"
    && problem.title === "Duplicate-alpha check unavailable"
  ));
  if (
    !duplicateCheckProblem
    || duplicateCheckProblem.count !== 1
    || !(duplicateCheckProblem.affected_strategy_ids || []).includes("SMOKE-DUPLICATE-CHECK-FAILURE")
    || duplicateCheckProblem.needs_human_intervention !== false
  ) {
    throw new Error(`Agent work summary did not keep the terminal de-duplication incident visible but autonomous: ${JSON.stringify(workSummary.payload.problems)}`);
  }
  const operatorBrief = workSummary.payload.operator_fix_brief;
  for (const purpose of ["MQL5 semantic Flash preflight", "Duplicate Alpha Binary Adjudication", "Candidate source generation"]) {
    const recoveredModelProblems = workSummary.payload.problems.filter((problem) => (
      problem.category === "model" && problem.title.includes(purpose)
    ));
    if (
      !recoveredModelProblems.length
      || !recoveredModelProblems.some((problem) => problem.count === 3)
      || recoveredModelProblems.some((problem) => problem.resolution_status !== "solved")
      || recoveredModelProblems.some((problem) => problem.needs_human_intervention !== false)
    ) {
      throw new Error(`Recovered ${purpose} failures should remain visible without requesting human review: ${JSON.stringify(recoveredModelProblems)}`);
    }
    if (operatorBrief?.items?.some((item) => item.title.includes(purpose))) {
      throw new Error(`Recovered ${purpose} failures must not remain in operator_fix_brief: ${JSON.stringify(operatorBrief.items)}`);
    }
  }
  const semanticReviewProblems = workSummary.payload.problems.filter((problem) => (
    problem.category === "model"
    && /MQL5 semantic review|mql5_semantic_review/i.test(`${problem.title} ${problem.latest_detail}`)
  ));
  if (
    semanticReviewProblems.length !== 1
    || semanticReviewProblems[0].count !== 3
    || semanticReviewProblems[0].resolution_status !== "solved"
    || semanticReviewProblems[0].needs_human_intervention !== false
    || !(semanticReviewProblems[0].affected_strategy_ids || []).includes("SMOKE-SEMANTIC-MODEL-0")
  ) {
    throw new Error(`Bounded semantic-review deployment should merge propagated cycle failures and resolve the incident: ${JSON.stringify(semanticReviewProblems)}`);
  }
  if (operatorBrief?.items?.some((item) => /MQL5 semantic review|mql5_semantic_review/i.test(`${item.title} ${item.detail}`))) {
    throw new Error(`Recovered mandatory semantic-review failures must not remain in operator_fix_brief: ${JSON.stringify(operatorBrief.items)}`);
  }
  const recoveredFilterRepairProblem = workSummary.payload.problems.find((problem) => (
    problem.category === "repair"
    && problem.title === "Candidate repair failed"
    && /UseFilters/i.test(problem.latest_detail || "")
  ));
  if (
    !recoveredFilterRepairProblem
    || recoveredFilterRepairProblem.count !== 3
    || recoveredFilterRepairProblem.resolution_status !== "solved"
    || recoveredFilterRepairProblem.needs_human_intervention !== false
  ) {
    throw new Error(`Deployed filter-contract retry policy should resolve historical repair failures: ${JSON.stringify(recoveredFilterRepairProblem)}`);
  }
  if (operatorBrief?.items?.some((item) => item.title === "Candidate repair failed" && /UseFilters/i.test(item.detail || ""))) {
    throw new Error(`Recovered filter-contract repair failures must not remain in operator_fix_brief: ${JSON.stringify(operatorBrief.items)}`);
  }
  const optionalResearchBudgetProblem = workSummary.payload.problems.find((problem) => (
    problem.category === "budget"
    && problem.title === "Provider budget blocked work"
  ));
  if (
    !optionalResearchBudgetProblem
    || optionalResearchBudgetProblem.count !== 3
    || optionalResearchBudgetProblem.resolution_status !== "agent_recovered"
    || optionalResearchBudgetProblem.needs_human_intervention !== false
  ) {
    throw new Error(`Handled optional-research budget fallback should not request human review: ${JSON.stringify(optionalResearchBudgetProblem)}`);
  }
  if (operatorBrief?.items?.some((item) => item.category === "budget")) {
    throw new Error(`Handled optional-research budget fallback must not remain in operator_fix_brief: ${JSON.stringify(operatorBrief.items)}`);
  }
  const failedAdjudicationAt = Date.now() - 1000;
  appendAutonomousLoopRows([
    {
      at: new Date(failedAdjudicationAt).toISOString(),
      pid: 1,
      event: "model.call_failed",
      provider: "deepseek",
      model: "deepseek-v4-flash",
      model_role: "routine",
      purpose: "duplicate_alpha_binary_adjudication",
      message: "DeepSeek response for duplicate_alpha_binary_adjudication was truncated before valid JSON.",
      failure_stage: "model_completion",
      finish_reason: "length",
      max_tokens: 5000,
      max_tokens_env: "TIRO_AUTONOMOUS_DUPLICATE_ADJUDICATION_MAX_TOKENS",
      request_signature: { sha256_16: "duplicate-request-failed", total_char_count: 3800 },
      response_signature: { sha256_16: "duplicate-response-failed", char_count: 0, finish_reason: "length" }
    },
    {
      at: new Date(failedAdjudicationAt + 100).toISOString(),
      pid: 1,
      event: "candidate.duplicate_adjudication_retry",
      status: "warning",
      strategy_id: "SMOKE-MODEL-DUPLICATE-FAILED",
      variant_id: "SMOKE-MODEL-DUPLICATE-FAILED-V1",
      attempt: 1,
      next_attempt: 2,
      max_attempts: 2
    }
  ]);
  const activeRetrySummary = await fetchJson(`/api/agent/work-summary?window_hours=1&cadence_hours=12&refresh=true&period_end=${encodeURIComponent(new Date(failedAdjudicationAt + 150).toISOString())}`, {
    headers: authHeaders()
  });
  const activeRetryProblem = activeRetrySummary.payload?.problems?.find((problem) => (
    problem.category === "model"
    && problem.title.includes("Duplicate Alpha Binary Adjudication")
  ));
  if (
    !activeRetrySummary.response.ok
    || !activeRetryProblem
    || activeRetryProblem.resolution_status !== "monitoring"
    || activeRetryProblem.needs_human_intervention !== false
    || activeRetrySummary.payload?.operator_fix_brief?.items?.some((item) => item.title.includes("Duplicate Alpha Binary Adjudication"))
  ) {
    throw new Error(`An active bounded duplicate-adjudication retry must not request operator intervention: ${JSON.stringify(activeRetryProblem)}`);
  }
  appendAutonomousLoopRows([
    {
      at: new Date(failedAdjudicationAt + 200).toISOString(),
      pid: 1,
      event: "candidate.duplicate_checked",
      strategy_id: "SMOKE-MODEL-DUPLICATE-FAILED",
      variant_id: "SMOKE-MODEL-DUPLICATE-FAILED-V1",
      policy_version: "v3",
      final_decision: "block",
      decision_source: "failure_policy",
      adjudication_used: true,
      failure_stage: "binary_adjudication",
      verdict: "check_failed",
      attempt_count: 2,
      retry_count: 1
    }
  ]);
  const failedAdjudicationSummary = await fetchJson(`/api/agent/work-summary?window_hours=1&cadence_hours=12&refresh=true&period_end=${encodeURIComponent(new Date(failedAdjudicationAt + 500).toISOString())}`, {
    headers: authHeaders()
  });
  const failedDuplicateAdjudicationProblem = failedAdjudicationSummary.payload?.problems?.find((problem) => (
    problem.category === "model"
    && problem.title.includes("Duplicate Alpha Binary Adjudication")
  ));
  if (
    !failedAdjudicationSummary.response.ok
    || !failedDuplicateAdjudicationProblem
    || failedDuplicateAdjudicationProblem.resolution_status === "solved"
  ) {
    throw new Error(`A failed duplicate adjudication must not masquerade as a recovered model call: ${JSON.stringify(failedDuplicateAdjudicationProblem)}`);
  }
  const resourceProblem = workSummary.payload.problems.find((problem) => (
    problem.category === "resource" &&
    problem.title === "Resource guard skipped work" &&
    problem.latest_detail === "mt5_processes_active=1"
  ));
  if (!resourceProblem || resourceProblem.count !== 2) {
    throw new Error(`Agent work summary did not dedupe resource guard issue: ${JSON.stringify(workSummary.payload.problems)}`);
  }
  if (resourceProblem.needs_human_intervention) {
    if (!operatorBrief || !Array.isArray(operatorBrief.items) || !operatorBrief.copy_markdown) {
      throw new Error(`Agent work summary did not include operator fix brief for actionable problems: ${JSON.stringify(operatorBrief)}`);
    }
    const resourceBriefItem = operatorBrief.items.find((item) => (
      item.category === "resource" &&
      item.title === "Resource guard skipped work" &&
      item.detail === "mt5_processes_active=1"
    ));
    if (!resourceBriefItem || resourceBriefItem.severity !== "recommended" || resourceBriefItem.resolution_status === "agent_recovered") {
      throw new Error(`Operator fix brief did not preserve actionable resource guard guidance: ${JSON.stringify(operatorBrief.items)}`);
    }
    if (!/MT5|resource guard/i.test(resourceBriefItem.recommended_fix) || !operatorBrief.copy_markdown.includes("Verification:")) {
      throw new Error(`Operator fix brief is missing backend-specific repair guidance: ${JSON.stringify(operatorBrief)}`);
    }
  } else if (resourceProblem.resolution_status !== "agent_recovered") {
    throw new Error(`Resolved resource guard issue should be marked agent_recovered: ${JSON.stringify(resourceProblem)}`);
  }
  const recurringCompileProblem = workSummary.payload.problems.find((problem) => (
    problem.category === "compile" &&
    problem.latest_detail === "metaeditor_output_path_drift"
  ));
  if (
    !recurringCompileProblem ||
    recurringCompileProblem.count !== 3 ||
    recurringCompileProblem.resolution_status !== "agent_recovered" ||
    recurringCompileProblem.needs_human_intervention !== true
  ) {
    throw new Error(`Recurring compile failures should still request human review after later progress: ${JSON.stringify(workSummary.payload.problems)}`);
  }
  const recurringCompileBriefItem = operatorBrief?.items?.find((item) => (
    item.category === "compile" &&
    item.detail === "metaeditor_output_path_drift"
  ));
  if (!recurringCompileBriefItem || !/MetaEditor|compile repair/i.test(recurringCompileBriefItem.recommended_fix || "")) {
    throw new Error(`Operator fix brief should include recurring compile repair guidance: ${JSON.stringify(operatorBrief)}`);
  }
  const semanticProblem = workSummary.payload.problems.find((problem) => (
    problem.category === "validation" &&
    problem.title === "MQL5 semantic verification failed" &&
    problem.latest_detail === "ORDER_CANCEL_MISUSE"
  ));
  if (!semanticProblem || !(semanticProblem.affected_strategy_ids || []).includes("SMOKE-SEMANTIC-SOURCE")) {
    throw new Error(`Agent work summary should expose semantic issue codes from source verification failures: ${JSON.stringify(workSummary.payload.problems)}`);
  }
  const passedSemanticProblem = workSummary.payload.problems.find((problem) => (
    problem.title === "MQL5 semantic verification failed" &&
    (problem.affected_strategy_ids || []).includes("SMOKE-SEMANTIC-PASSED")
  ));
  if (passedSemanticProblem) {
    throw new Error(`Passed semantic verification events must not be classified as problems: ${JSON.stringify(passedSemanticProblem)}`);
  }
  const newBarValidationProblems = workSummary.payload.problems.filter((problem) => (
    problem.category === "validation" && problem.latest_detail === "smoke_has_new_bar_gate"
  ));
  if (
    newBarValidationProblems.length !== 1
    || newBarValidationProblems[0].title !== "Candidate failed MQL5 rule validation"
    || newBarValidationProblems[0].count !== 1
    || !(newBarValidationProblems[0].affected_strategy_ids || []).includes("SMOKE-VALIDATION-DEDUP")
    || workSummary.payload.problems.some((problem) => problem.latest_detail === "autonomous_loop.validation")
  ) {
    throw new Error(`Workflow validation telemetry should merge into the detailed local problem: ${JSON.stringify(workSummary.payload.problems)}`);
  }
  const reportPresentMt5Problem = workSummary.payload.problems.find((problem) => (
    problem.category === "mt5" &&
    problem.latest_detail === "MT5 fatal log match"
  ));
  if (!reportPresentMt5Problem) {
    throw new Error(`MT5 report-present failures should keep their terminal/log reason: ${JSON.stringify(workSummary.payload.problems)}`);
  }
  const falseMissingReportProblem = workSummary.payload.problems.find((problem) => (
    problem.category === "mt5" &&
    problem.latest_detail === "MT5 native report missing" &&
    (problem.affected_strategy_ids || []).includes("SMOKE-MT5-REPORT-PRESENT")
  ));
  if (falseMissingReportProblem) {
    throw new Error(`MT5 report-present failures must not be grouped as missing native reports: ${JSON.stringify(falseMissingReportProblem)}`);
  }
  const finalPostflightProblems = workSummary.payload.problems.filter((problem) => (
    problem.category === "repair" &&
    problem.latest_detail === "Final pass postflight failed for SMOKE-WORK-SUMMARY: final_metadata_not_canonical"
  ));
  if (
    finalPostflightProblems.length !== 1
    || finalPostflightProblems[0].count !== 1
    || finalPostflightProblems[0].affected_strategy_count !== 1
    || finalPostflightProblems[0].resolution_status !== "unresolved"
    || finalPostflightProblems[0].needs_human_intervention !== true
  ) {
    throw new Error(`Agent work summary did not merge duplicate final postflight issue sources: ${JSON.stringify(workSummary.payload.problems)}`);
  }
  const broadPostflightProblem = workSummary.payload.problems.find((problem) => (
    problem.category === "repair"
    && problem.latest_detail === "Broad characterization postflight failed for SMOKE-BROAD-POSTFLIGHT-OPEN: monthly_return_series_not_recorded"
  ));
  if (
    !broadPostflightProblem
    || broadPostflightProblem.resolution_status !== "unresolved"
    || broadPostflightProblem.needs_human_intervention !== true
  ) {
    throw new Error(`Unrelated later progress must not hide an unresolved broad postflight failure: ${JSON.stringify(workSummary.payload.problems)}`);
  }
  const broadPostflightBriefItems = operatorBrief?.items?.filter((item) => (
    item.category === "repair"
    && item.detail === broadPostflightProblem.latest_detail
  ));
  if (broadPostflightBriefItems?.length !== 1 || !/preserved_existing=true/.test(broadPostflightBriefItems[0].recommended_fix || "")) {
    throw new Error(`Operator fix brief should explain the monthly-series preservation contract: ${JSON.stringify(operatorBrief)}`);
  }

  const statusPolicy = await fetchJson("/api/strategies/status-policy", {
    headers: authHeaders()
  });
  const expectedPortfolioTargets = ["candidate", "under_review", "watchlist", "standby", "active", "retired", "rejected"];
  const expectedManualUploadInitialStatuses = ["under_review", "watchlist", "standby", "active"];
  if (
    !statusPolicy.response.ok ||
    JSON.stringify(statusPolicy.payload?.status_policy?.portfolio_status_targets || []) !== JSON.stringify(expectedPortfolioTargets) ||
    JSON.stringify(statusPolicy.payload?.status_policy?.manual_upload_initial_statuses || []) !== JSON.stringify(expectedManualUploadInitialStatuses) ||
    JSON.stringify(statusPolicy.payload?.portfolio_status_targets || []) !== JSON.stringify(expectedPortfolioTargets) ||
    JSON.stringify(statusPolicy.payload?.manual_upload_initial_statuses || []) !== JSON.stringify(expectedManualUploadInitialStatuses)
  ) {
    throw new Error(`Strategy status policy does not match the portfolio dialog contract: ${JSON.stringify(statusPolicy.payload)}`);
  }
  if ("manual_table_status_targets" in (statusPolicy.payload || {}) || "blocked_from_frontend_table" in (statusPolicy.payload || {})) {
    throw new Error(`Strategy status policy still exposes the old table-only mutation contract: ${JSON.stringify(statusPolicy.payload)}`);
  }

  const portfolioEaGeneration = await fetchJson("/api/portfolio-eas", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      portfolio_name: "Smoke Portfolio EA",
      magic_number: 4321,
      strategies: [
        {
          strategy_id: "SMOKE-PORTFOLIO-EURUSD",
          variant_id: "SMOKE-PORTFOLIO-EURUSD-V1",
          risk_percentage: 0.01,
          strategy_comment: "Smoke EURUSD"
        },
        {
          strategy_id: "SMOKE-PORTFOLIO-USDJPY",
          variant_id: "SMOKE-PORTFOLIO-USDJPY-V1",
          risk_percentage: 0.02,
          strategy_comment: "Smoke USDJPY"
        }
      ]
    })
  });
  if (
    portfolioEaGeneration.response.status !== 202 ||
    portfolioEaGeneration.payload?.ok !== true ||
    portfolioEaGeneration.payload?.status !== "processing" ||
    portfolioEaGeneration.payload?.portfolio_name !== "Smoke Portfolio EA" ||
    portfolioEaGeneration.payload?.magic_number !== 4321 ||
    portfolioEaGeneration.payload?.component_count !== 2 ||
    !portfolioEaGeneration.payload?.action_id
  ) {
    throw new Error(`Portfolio EA generation route failed: ${JSON.stringify(portfolioEaGeneration.payload)}`);
  }

  const duplicatePortfolioComponent = await fetchJson("/api/portfolio-eas", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      strategies: [
        { strategy_id: "SMOKE-DUPLICATE", variant_id: "SMOKE-DUPLICATE-V1" },
        { strategy_id: "SMOKE-DUPLICATE", variant_id: "SMOKE-DUPLICATE-V1" }
      ]
    })
  });
  if (duplicatePortfolioComponent.response.status !== 400 || !/Duplicate portfolio component/.test(duplicatePortfolioComponent.payload?.error?.message || "")) {
    throw new Error(`Portfolio EA generation must reject duplicate components: ${JSON.stringify(duplicatePortfolioComponent.payload)}`);
  }

  const manualPreviewSource = `
bool BuildEntrySignal()
{
   // MANUAL_HELPER_ENTRY_SENTINEL proves helper bodies reach the model.
   return(true);
}

int OnInit()
{
   return(INIT_SUCCEEDED);
}

void OnTick()
{
   if(_Period != PERIOD_CURRENT) return;
   datetime serverNow = TimeTradeServer();
   if(!BuildEntrySignal()) return;
}
`;
  const manualPreviewAutoSummary = await fetchJson("/api/strategies/manual-upload/preview", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      file_name: "SmokeTrend_EURUSD_M15.mq5",
      source: manualPreviewSource
    })
  });
  if (
    !manualPreviewAutoSummary.response.ok ||
    manualPreviewAutoSummary.payload?.can_submit !== true ||
    manualPreviewAutoSummary.payload?.missing_required_fields?.length !== 0 ||
    manualPreviewAutoSummary.payload?.required_fields?.includes("rule_summary") ||
    manualPreviewAutoSummary.payload?.required_fields?.includes("strategy_family") ||
    manualPreviewAutoSummary.payload?.optional_operator_fields?.includes("strategy_family") ||
    !manualPreviewAutoSummary.payload?.auto_generated_fields?.includes("rule_summary") ||
    !manualPreviewAutoSummary.payload?.auto_generated_fields?.includes("strategy_family") ||
    !manualPreviewAutoSummary.payload?.auto_generated_fields?.includes("source_analysis") ||
    !manualPreviewAutoSummary.payload?.inferred?.rule_summary ||
    !manualPreviewAutoSummary.payload?.inferred?.logic_summary ||
    manualPreviewAutoSummary.payload?.inferred?.strategy_name !== "SmokeTrend EURUSD M15" ||
    manualPreviewAutoSummary.payload?.inferred?.strategy_family !== "trend following" ||
    manualPreviewAutoSummary.payload?.inferred?.intended_asset !== "EURUSD" ||
    manualPreviewAutoSummary.payload?.inferred?.intended_timeframe !== "M15" ||
    manualPreviewAutoSummary.payload?.summary_generation?.status !== "generated" ||
    manualPreviewAutoSummary.payload?.summary_generation?.provider !== "deepseek" ||
    manualPreviewAutoSummary.payload?.summary_generation?.model !== "manual-summary-mock"
  ) {
    throw new Error(`Manual strategy preview should infer filename fields and require AI-generated summaries: ${JSON.stringify(manualPreviewAutoSummary.payload)}`);
  }
  const expectedOperatorFields = [
    "source", "source_base64", "file_name", "strategy_name", "intended_asset", "intended_timeframe",
    "initial_status", "approved_by", "portfolio_acknowledged", "reason", "human_notes"
  ];
  const expectedOptionalOperatorFields = expectedOperatorFields.slice(3);
  const autoGeneratedFields = new Set(manualPreviewAutoSummary.payload?.auto_generated_fields || []);
  if (
    JSON.stringify(manualPreviewAutoSummary.payload?.operator_controlled_fields) !== JSON.stringify(expectedOperatorFields) ||
    JSON.stringify(manualPreviewAutoSummary.payload?.optional_operator_fields) !== JSON.stringify(expectedOptionalOperatorFields) ||
    expectedOperatorFields.some((field) => autoGeneratedFields.has(field))
  ) {
    throw new Error(`Manual upload ownership fields are inconsistent: ${JSON.stringify(manualPreviewAutoSummary.payload)}`);
  }
  if (/local_static_fallback|preview_static_no_ai/i.test(JSON.stringify(manualPreviewAutoSummary.payload))) {
    throw new Error(`Manual strategy preview must not expose local static fallback as a successful summary: ${JSON.stringify(manualPreviewAutoSummary.payload)}`);
  }
  const automaticPreviewModelRequest = manualSummaryMockRequests.at(-1) || "";
  if (
    !automaticPreviewModelRequest.includes("MANUAL_HELPER_ENTRY_SENTINEL") ||
    automaticPreviewModelRequest.includes("SmokeTrend_EURUSD_M15.mq5")
  ) {
    throw new Error("Manual classification must receive complete helper source without filename anchoring context.");
  }
  const manualPreviewLengthRecovery = await fetchJson("/api/strategies/manual-upload/preview", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      file_name: "SmokeLengthRecovery_EURUSD_M15.mq5",
      source: `// MANUAL_LENGTH_RECOVERY_SENTINEL\n${manualPreviewSource}`
    })
  });
  const lengthRecoveryRequests = manualSummaryMockRequests
    .filter((requestBody) => requestBody.includes("MANUAL_LENGTH_RECOVERY_SENTINEL"))
    .map((requestBody) => JSON.parse(requestBody));
  if (
    !manualPreviewLengthRecovery.response.ok
    || manualPreviewLengthRecovery.payload?.summary_generation?.status !== "generated"
    || lengthRecoveryRequests.length !== 2
    || lengthRecoveryRequests[0]?.max_tokens !== 8000
    || lengthRecoveryRequests[1]?.max_tokens !== 16000
    || lengthRecoveryRequests.some((requestBody) => requestBody?.thinking?.type !== "enabled")
    || lengthRecoveryRequests.some((requestBody) => requestBody?.reasoning_effort !== "low")
    || lengthRecoveryRequests.some((requestBody) => Object.hasOwn(requestBody, "temperature"))
    || !lengthRecoveryRequests[1]?.messages?.[0]?.content?.includes("combined reasoning and answer allowance")
  ) {
    throw new Error(`Manual strategy preview should recover once from a reasoning-token truncation: ${JSON.stringify({ payload: manualPreviewLengthRecovery.payload, requests: lengthRecoveryRequests })}`);
  }

  const manualPreviewAiFailure = await fetchJson("/api/strategies/manual-upload/preview", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      file_name: "SmokeAiFailure_EURUSD_M15.mq5",
      source: `// MANUAL_AI_FAILURE_SENTINEL\n${manualPreviewSource}`
    })
  });
  if (
    manualPreviewAiFailure.response.status !== 502 ||
    manualPreviewAiFailure.payload?.error?.summary_generation?.status !== "error" ||
    /local_static_fallback|preview_static_no_ai/i.test(JSON.stringify(manualPreviewAiFailure.payload))
  ) {
    throw new Error(`Manual strategy preview should fail hard when AI summary generation fails: ${JSON.stringify(manualPreviewAiFailure.payload)}`);
  }

  const manualUploadAiFailure = await fetchJson("/api/strategies/manual-upload", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      file_name: "SmokeAiFailure_EURUSD_M15.mq5",
      source: `// MANUAL_AI_FAILURE_SENTINEL\n${manualPreviewSource}`,
      intended_asset: "EURUSD",
      intended_timeframe: "M15"
    })
  });
  if (
    manualUploadAiFailure.response.status !== 502 ||
    manualUploadAiFailure.payload?.error?.summary_generation?.status !== "error"
  ) {
    throw new Error(`Manual strategy submission should call the model and fail before persistence when AI analysis fails: ${JSON.stringify(manualUploadAiFailure.payload)}`);
  }
  if (manualSummaryMockRequests.filter((requestBody) => requestBody.includes("MANUAL_AI_FAILURE_SENTINEL")).length !== 2) {
    throw new Error("Manual preview and submission must each make their own model request.");
  }

  const manualPreviewInvalidFamily = await fetchJson("/api/strategies/manual-upload/preview", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      file_name: "SmokeInvalidFamily_EURUSD_M15.mq5",
      source: `// MANUAL_INVALID_FAMILY_SENTINEL\n${manualPreviewSource}`
    })
  });
  if (
    manualPreviewInvalidFamily.response.status !== 502 ||
    manualPreviewInvalidFamily.payload?.error?.summary_generation?.status !== "error" ||
    !/must be exactly one of/i.test(manualPreviewInvalidFamily.payload?.error?.message || "")
  ) {
    throw new Error(`Manual strategy preview must reject non-canonical model families: ${JSON.stringify(manualPreviewInvalidFamily.payload)}`);
  }

  const manualPreviewComplete = await fetchJson("/api/strategies/manual-upload/preview", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      file_name: "SmokeTrend_EURUSD_M15.mq5",
      source: `/* Strategy Family: BLOCK_FAMILY_SENTINEL */\n//| Rule Summary: DECORATED_RULE_SENTINEL |\n// Strategy Family: DECLARED_FAMILY_SENTINEL\n// Rule Summary: operator supplied rule\n${manualPreviewSource}`,
      strategy_family: "mean reversion",
      intended_asset: "EURUSD",
      intended_timeframe: "M15",
      rule_summary: "Operator supplied rule that must be ignored.",
      logic_summary: "Operator supplied logic that must be ignored.",
      backbone_name: "Operator supplied backbone",
      backbone_narrative: "Operator supplied narrative that must be ignored.",
      backbone_tunables: { OperatorValue: 123 },
      filters: [{ name: "operator filter" }],
      filter_rationale: "Operator supplied rationale that must be ignored."
    })
  });
  if (
    !manualPreviewComplete.response.ok ||
    manualPreviewComplete.payload?.can_submit !== true ||
    manualPreviewComplete.payload?.missing_required_fields?.length !== 0 ||
    !manualPreviewComplete.payload?.validation?.checks?.has_on_init_or_on_tick ||
    manualPreviewComplete.payload?.summary_generation?.status !== "generated" ||
    manualPreviewComplete.payload?.inferred?.strategy_family !== "trend following" ||
    manualPreviewComplete.payload?.inferred?.rule_summary !== "Trades continuation after the completed candle confirms trend direction." ||
    manualPreviewComplete.payload?.inferred?.backbone_name !== "Mocked AI Trend Continuation" ||
    manualPreviewComplete.payload?.inferred?.filter_rationale !== "The source has no separate entry filters." ||
    manualPreviewComplete.payload?.inferred?.backbone_tunables?.OperatorValue !== undefined ||
    manualPreviewComplete.payload?.inferred?.filters?.length !== 0
  ) {
    throw new Error(`Manual strategy preview must ignore legacy operator/header values for model-owned metadata: ${JSON.stringify(manualPreviewComplete.payload)}`);
  }
  if (["DECLARED_FAMILY_SENTINEL", "BLOCK_FAMILY_SENTINEL", "DECORATED_RULE_SENTINEL", "operator supplied rule"]
    .some((sentinel) => (manualSummaryMockRequests.at(-1) || "").includes(sentinel))) {
    throw new Error("Manual classification must redact declared source identity and analysis headers before model analysis.");
  }

  const manualUploadMissing = await fetchJson("/api/strategies/manual-upload", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      file_name: "SmokeTrend.mq5",
      source: manualPreviewSource
    })
  });
  if (
    manualUploadMissing.response.status !== 400 ||
    manualUploadMissing.payload?.error?.missing_required_fields?.includes("rule_summary") ||
    !manualUploadMissing.payload?.error?.missing_required_fields?.includes("intended_asset") ||
    !manualUploadMissing.payload?.error?.missing_required_fields?.includes("intended_timeframe")
  ) {
    throw new Error(`Manual upload should not require summaries, but should still reject non-inferable asset/timeframe metadata: ${JSON.stringify(manualUploadMissing.payload)}`);
  }

  const invalidStatusDecision = await fetchJson("/api/strategies/SMOKE-MISSING-STATUS/status", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      new_status: "archived",
      reason: "Smoke test should reject statuses outside the portfolio dialog contract.",
      approved_by: "smoke",
      source: "portfolio_insight"
    })
  });
  if (invalidStatusDecision.response.status !== 400 || !/Portfolio status must be one of/.test(invalidStatusDecision.payload?.error?.message || "")) {
    throw new Error(`Strategy status endpoint should reject statuses outside the portfolio target list: ${JSON.stringify(invalidStatusDecision.payload)}`);
  }

  for (const acceptedTarget of ["under_review", "active"]) {
    const acceptedStatusProbe = await fetchJson(`/api/strategies/SMOKE-MISSING-STATUS-${acceptedTarget}/status`, {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        new_status: acceptedTarget,
        previous_status: "candidate",
        reason: `Smoke test probes accepted portfolio target ${acceptedTarget}.`,
        approved_by: "smoke",
        portfolio_acknowledged: false,
        source: "portfolio_insight"
      })
    });
    if (acceptedStatusProbe.response.status !== 400 || !/strategy_id was not found/.test(acceptedStatusProbe.payload?.error?.message || "")) {
      throw new Error(`Strategy status endpoint should accept ${acceptedTarget} before DB lookup: ${JSON.stringify(acceptedStatusProbe.payload)}`);
    }
  }

  const controlPause = await fetchJson("/api/control", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ action: "pause" })
  });
  if (!controlPause.response.ok || controlPause.payload?.state?.mode !== "paused") {
    throw new Error(`Control pause failed: ${JSON.stringify(controlPause.payload)}`);
  }
  assertSameItems(controlPause.payload.allowed_actions, ["continue", "turn_off"], "paused control actions");

  const controlContinue = await fetchJson("/api/control", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ action: "continue" })
  });
  if (!controlContinue.response.ok || controlContinue.payload?.state?.mode !== "running") {
    throw new Error(`Control continue failed: ${JSON.stringify(controlContinue.payload)}`);
  }
  assertSameItems(controlContinue.payload.allowed_actions, ["pause", "turn_off"], "continued control actions");

  const removedRestart = await fetchJson("/api/control", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ action: "restart" })
  });
  if (removedRestart.response.status !== 400) {
    throw new Error(`Expected removed restart action to fail, got ${removedRestart.response.status}`);
  }

  const invalidContinueWhileRunning = await fetchJson("/api/control", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ action: "continue" })
  });
  if (invalidContinueWhileRunning.response.status !== 409) {
    throw new Error(`Expected continue while running to fail with 409, got ${invalidContinueWhileRunning.response.status}`);
  }

  const removedStop = await fetchJson("/api/control", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ action: "stop" })
  });
  if (removedStop.response.status !== 400) {
    throw new Error(`Expected removed stop action to fail, got ${removedStop.response.status}`);
  }

  const turnOff = await fetchJson("/api/control", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ action: "turn_off" })
  });
  if (!turnOff.response.ok || turnOff.payload?.state?.mode !== "off" || turnOff.payload?.process_control?.process_control_required !== true) {
    throw new Error(`Control turn_off failed: ${JSON.stringify(turnOff.payload)}`);
  }
  assertSameItems(turnOff.payload.allowed_actions, ["turn_on"], "off control actions");

  const invalidPauseWhileOff = await fetchJson("/api/control", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ action: "pause" })
  });
  if (invalidPauseWhileOff.response.status !== 409) {
    throw new Error(`Expected pause while off to fail with 409, got ${invalidPauseWhileOff.response.status}`);
  }

  const turnOn = await fetchJson("/api/control", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ action: "turn_on" })
  });
  if (!turnOn.response.ok || turnOn.payload?.state?.mode !== "running" || turnOn.payload?.state?.boot_id === turnOff.payload?.state?.boot_id) {
    throw new Error(`Control turn_on failed: ${JSON.stringify(turnOn.payload)}`);
  }
  assertSameItems(turnOn.payload.allowed_actions, ["pause", "turn_off"], "turn_on control actions");

  const strategyIdea = await fetchJson("/api/inbox/strategy-ideas", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      title: "Smoke strategy idea",
      thesis: "Test a simple continuation idea after a completed candle.",
      notes: "Smoke test should only exercise the frontend contract fields.",
      priority: "high",
    })
  });
  if (!strategyIdea.response.ok || strategyIdea.payload?.item?.thesis !== "Test a simple continuation idea after a completed candle." || strategyIdea.payload?.item?.agent_status !== "queued" || !strategyIdea.payload?.agent_action?.id) {
    throw new Error(`Strategy idea did not create queued agent action: ${JSON.stringify(strategyIdea.payload)}`);
  }
  const strategyIdeaItem = strategyIdea.payload?.item || {};
  for (const removedField of ["assets", "symbols", "timeframes", "periods", "tags"]) {
    if (Object.prototype.hasOwnProperty.call(strategyIdeaItem, removedField)) {
      throw new Error(`Strategy idea response still exposes removed field ${removedField}: ${JSON.stringify(strategyIdeaItem)}`);
    }
  }

  const correction = await fetchJson("/api/control/inbox/corrections", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      title: "Smoke correction",
      correction_text: "Broad characterization dates must remain fixed to the approved historical window.",
      mistake_context: "Management API smoke test",
      priority: "urgent"
    })
  });
  if (correction.response.status !== 404) {
    throw new Error(`Correction submission should not be exposed by management API, got ${correction.response.status}: ${JSON.stringify(correction.payload)}`);
  }
  const canonicalCorrection = await fetchJson("/api/inbox/corrections", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ correction_text: "This route should remain unavailable to frontend callers." })
  });
  if (canonicalCorrection.response.status !== 404) {
    throw new Error(`Canonical correction submission should not be exposed by management API, got ${canonicalCorrection.response.status}: ${JSON.stringify(canonicalCorrection.payload)}`);
  }

  const inbox = await fetchJson("/api/control/inbox?limit=10", {
    headers: authHeaders()
  });
  if (!inbox.response.ok || !Array.isArray(inbox.payload?.items) || !inbox.payload.items.some((item) => item.type === "strategy_idea" && item.agent_status === "queued")) {
    throw new Error(`Inbox response does not expose agent queued status: ${JSON.stringify(inbox.payload)}`);
  }
  if (Number(inbox.payload?.counts?.strategy_ideas || 0) < 1 || Number(inbox.payload?.total_counts?.strategy_ideas || 0) < Number(inbox.payload?.counts?.strategy_ideas || 0)) {
    throw new Error(`Inbox counts should expose open and total strategy idea counts: ${JSON.stringify(inbox.payload)}`);
  }

  const cleanup = await fetchJson("/api/runtime/cleanup", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ dry_run: true, min_age_seconds: 30 })
  });
  if (!cleanup.response.ok || !cleanup.payload?.ok || cleanup.payload?.dry_run !== true) {
    throw new Error(`Runtime cleanup dry-run failed: ${JSON.stringify(cleanup.payload)}`);
  }

  const cleanupWithoutConfirm = await fetchJson("/api/runtime/cleanup", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ dry_run: false, min_age_seconds: 30 })
  });
  if (cleanupWithoutConfirm.response.status !== 400) {
    throw new Error(`Expected cleanup apply without confirm to fail, got ${cleanupWithoutConfirm.response.status}`);
  }

  const tables = await fetchJson("/api/db/tables", {
    headers: authHeaders()
  });
  if (!tables.response.ok || !tables.payload?.ok || !Array.isArray(tables.payload.tables)) {
    throw new Error(`DB tables request failed: ${JSON.stringify(tables.payload)}`);
  }

  const table = await fetchJson("/api/db/table/strategy?limit=5", {
    headers: authHeaders()
  });
  if (!table.response.ok || !table.payload?.ok || !Array.isArray(table.payload.rows)) {
    throw new Error(`DB table read failed: ${JSON.stringify(table.payload)}`);
  }

  const missingResearchHistory = await fetchJson("/api/strategies/SMOKE-MISSING-RESEARCH-HISTORY/research-history", {
    headers: authHeaders()
  });
  if (missingResearchHistory.response.status !== 404) {
    throw new Error(`Missing strategy research history should return 404, got ${missingResearchHistory.response.status}`);
  }

  const firstStrategyId = table.payload.rows[0]?.strategy_id;
  if (firstStrategyId) {
    const strategyResearchHistory = await fetchJson(`/api/strategies/${encodeURIComponent(firstStrategyId)}/research-history?event_limit=10&run_limit=5&timeline_limit=25`, {
      headers: authHeaders()
    });
    if (
      !strategyResearchHistory.response.ok ||
      !strategyResearchHistory.payload?.ok ||
      strategyResearchHistory.payload?.strategy?.strategy_id !== firstStrategyId ||
      !strategyResearchHistory.payload?.outcome?.automated_result ||
      !Array.isArray(strategyResearchHistory.payload?.stage_summary) ||
      !Array.isArray(strategyResearchHistory.payload?.timeline) ||
      !Array.isArray(strategyResearchHistory.payload?.conditions) ||
      !Array.isArray(strategyResearchHistory.payload?.workflow_events)
    ) {
      throw new Error(`Strategy research history endpoint failed: ${JSON.stringify(strategyResearchHistory.payload)}`);
    }
    if (strategyResearchHistory.payload.stage_summary.length > 0) {
      const stage = strategyResearchHistory.payload.stage_summary[0];
      if (!("at" in stage) || !("reason" in stage)) {
        throw new Error(`Strategy research history stage_summary missing frontend aliases: ${JSON.stringify(stage)}`);
      }
    }
    if (strategyResearchHistory.payload.timeline.length > 0) {
      const item = strategyResearchHistory.payload.timeline[0];
      if (!item.source || !("at" in item)) {
        throw new Error(`Strategy research history timeline missing source/at aliases: ${JSON.stringify(item)}`);
      }
    }
    if (strategyResearchHistory.payload.conditions.length > 0 && !("reason" in strategyResearchHistory.payload.conditions[0])) {
      throw new Error(`Strategy research history condition missing top-level reason alias: ${JSON.stringify(strategyResearchHistory.payload.conditions[0])}`);
    }

    const strategyInsights = await fetchJson(`/api/strategies/${encodeURIComponent(firstStrategyId)}/insights?event_limit=10&run_limit=5&timeline_limit=25&max_points_per_strategy=25`, {
      headers: authHeaders()
    });
    if (
      !strategyInsights.response.ok ||
      !strategyInsights.payload?.ok ||
      strategyInsights.payload?.strategy?.strategy_id !== firstStrategyId ||
      !strategyInsights.payload?.insight?.evidence_status ||
      !Array.isArray(strategyInsights.payload?.history?.stage_summary) ||
      !Array.isArray(strategyInsights.payload?.history?.timeline) ||
      !Array.isArray(strategyInsights.payload?.details?.runs) ||
      !("performance" in strategyInsights.payload)
    ) {
      throw new Error(`Strategy insights endpoint failed: ${JSON.stringify(strategyInsights.payload)}`);
    }
    const selectionInsights = await fetchJson(`/api/strategies/${encodeURIComponent(firstStrategyId)}/insights?include_equity=false&include_monthly_returns=true&correlation_limit=20&event_limit=2&run_limit=2&timeline_limit=2`, {
      headers: authHeaders()
    });
    if (!selectionInsights.response.ok || !selectionInsights.payload?.ok
      || selectionInsights.payload.performance_filters?.include_equity !== false
      || selectionInsights.payload.performance_filters?.include_monthly_returns !== true
      || selectionInsights.payload.performance_filters?.correlation_limit !== 20
      || selectionInsights.payload.limits?.event_limit !== 2
      || selectionInsights.payload.limits?.run_limit !== 2
      || selectionInsights.payload.limits?.timeline_limit !== 2
      || !selectionInsights.payload.performance?.monthly_returns
      || !selectionInsights.payload.performance?.correlation
      || selectionInsights.payload.performance?.equity_curve?.points?.length) {
      throw new Error(`Selection insights violated evidence limits: ${JSON.stringify(selectionInsights.payload)}`);
    }
    const cardInsights = await fetchJson(`/api/strategies/${encodeURIComponent(firstStrategyId)}/insights?include_equity=true&max_points_per_strategy=32&include_monthly_returns=false&correlation_limit=0&auto_queue_edge_backfill=false&event_limit=2&run_limit=2&timeline_limit=2`, {
      headers: authHeaders()
    });
    if (!cardInsights.response.ok || !cardInsights.payload?.ok
      || cardInsights.payload.performance_filters?.include_equity !== true
      || cardInsights.payload.performance_filters?.include_monthly_returns !== false
      || cardInsights.payload.performance_filters?.correlation_limit !== 0
      || cardInsights.payload.performance_filters?.auto_queue_edge_backfill !== false
      || cardInsights.payload.performance?.equity_curve?.points?.length > 32
      || cardInsights.payload.performance?.monthly_returns?.points?.length
      || cardInsights.payload.performance?.correlation?.top?.length
      || (firstStrategyId.startsWith("PORTFOLIO-") && !cardInsights.payload.performance?.is_portfolio_ea)) {
      throw new Error(`Scoped card insights violated evidence limits: ${JSON.stringify(cardInsights.payload)}`);
    }
  }

  const readonlyQuery = await fetchJson("/api/db/query", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ sql: "select 1 as ok" })
  });
  if (!readonlyQuery.response.ok || readonlyQuery.payload?.rows?.[0]?.ok !== 1) {
    throw new Error(`Read-only SQL query failed: ${JSON.stringify(readonlyQuery.payload)}`);
  }

  const destructiveQuery = await fetchJson("/api/db/query", {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ sql: "delete from strategy" })
  });
  if (destructiveQuery.response.status !== 400) {
    throw new Error(`Expected destructive SQL to fail, got ${destructiveQuery.response.status}`);
  }

  const backtestSummary = await fetchJson("/api/backtests/summary", {
    headers: authHeaders()
  });
  if (
    !backtestSummary.response.ok ||
    !backtestSummary.payload?.ok ||
    typeof backtestSummary.payload.strategy_total !== "number" ||
    typeof backtestSummary.payload.run_total !== "number" ||
    !backtestSummary.payload?.strategy_status_counts ||
    !backtestSummary.payload?.run_status_counts ||
    "summary_cards" in backtestSummary.payload ||
    "totals" in backtestSummary.payload
  ) {
    throw new Error(`Backtest summary endpoint missing canonical aggregate counts: ${JSON.stringify(backtestSummary.payload)}`);
  }
  if (backtestSummary.payload.latest_run && (!backtestSummary.payload.latest_run.run_id || !("time" in backtestSummary.payload.latest_run))) {
    throw new Error(`Backtest summary latest_run missing canonical fields: ${JSON.stringify(backtestSummary.payload.latest_run)}`);
  }

  const strategyPipeline = await fetchJson("/api/backtests/strategy-pipeline?limit=5", {
    headers: authHeaders()
  });
  if (!strategyPipeline.response.ok || !strategyPipeline.payload?.ok || !Array.isArray(strategyPipeline.payload.rows)) {
    throw new Error(`Strategy pipeline endpoint failed: ${JSON.stringify(strategyPipeline.payload)}`);
  }
  for (const row of strategyPipeline.payload.rows) {
    if (row.strategy && row.variant && row.strategy === row.variant) {
      throw new Error(`Strategy pipeline variant must not reuse strategy name: ${JSON.stringify(row)}`);
    }
    if (row.strategy_name && row.variant_name && row.strategy_name === row.variant_name) {
      throw new Error(`Strategy pipeline variant_name must not reuse strategy_name: ${JSON.stringify(row)}`);
    }
    if (row.trait || row.trait_summary) {
      throw new Error(`Strategy pipeline must stay compact and not include trait-sheet summaries: ${JSON.stringify(row)}`);
    }
    if (row.artifact_scope === "run_output") {
      throw new Error(`Strategy pipeline must not load run-output artifacts for table rows: ${JSON.stringify(row)}`);
    }
  }

  const performanceGallery = await fetchJson("/api/strategies/performance-gallery?limit=5&max_points_per_strategy=25&correlation_limit=500", {
    headers: authHeaders()
  });
  if (
    !performanceGallery.response.ok ||
    !performanceGallery.payload?.ok ||
    !Array.isArray(performanceGallery.payload.rows) ||
    !performanceGallery.payload?.window?.from ||
    performanceGallery.payload?.filters?.correlation_limit !== 500 ||
    !performanceGallery.payload?.filters?.excluded_statuses?.includes("candidate") ||
    !performanceGallery.payload?.filters?.excluded_statuses?.includes("rejected")
  ) {
    throw new Error(`Strategy performance gallery endpoint failed: ${JSON.stringify(performanceGallery.payload)}`);
  }
  for (const row of performanceGallery.payload.rows) {
    if (["candidate", "rejected"].includes(row.status)) {
      throw new Error(`Performance gallery must not expose candidate/rejected strategies: ${JSON.stringify(row)}`);
    }
    if (!row.metrics || !row.report || !row.equity_curve || !row.monthly_returns || !row.correlation) {
      throw new Error(`Performance gallery row missing visualization contract fields: ${JSON.stringify(row)}`);
    }
  }

  const galleryStatuses = ["active", "standby", "under_review", "watchlist", "retired"];
  const compactGalleryParams = "include_equity=true&max_points_per_strategy=32&include_monthly_returns=false&correlation_limit=0&auto_queue_edge_backfill=false";
  async function galleryPage(statuses, limit, offset, scope = null) {
    const scopeQuery = scope ? `&scope=${scope}` : "";
    const page = await fetchJson(`/api/strategies/performance-gallery?statuses=${statuses.join(",")}&limit=${limit}&offset=${offset}${scopeQuery}&${compactGalleryParams}`, {
      headers: authHeaders()
    });
    if (!page.response.ok || !page.payload?.ok || page.payload.limit !== limit || page.payload.offset !== offset
      || page.payload.scope !== scope || !Number.isInteger(page.payload.gallery_total)
      || !page.payload.status_counts || Object.values(page.payload.status_counts).reduce((sum, count) => sum + count, 0) !== page.payload.gallery_total
      || page.payload.filters?.include_equity !== true || page.payload.filters?.max_points_per_strategy !== 32
      || !Number.isInteger(page.payload.total) || !Array.isArray(page.payload.rows)) {
      throw new Error(`Paged gallery response violated contract: ${JSON.stringify(page.payload)}`);
    }
    for (const row of page.payload.rows) {
      if (row.strategy_id.startsWith("PORTFOLIO-") && !row.is_portfolio_ea) {
        throw new Error(`Legacy portfolio ID was not classified as a portfolio wrapper: ${row.strategy_id}`);
      }
      if (!Array.isArray(row.equity_curve?.points) || row.equity_curve.points.length > 32
        || row.monthly_returns?.points?.length || row.correlation?.top?.length) {
        throw new Error(`Card gallery evidence violated sampling contract: ${row.strategy_id}`);
      }
      if (row.is_portfolio_ea && (!Array.isArray(row.portfolio?.components)
        || row.portfolio.component_count !== row.portfolio.components.length
        || row.portfolio.components.some((component) => !component.strategy_id || !component.variant_id))) {
        throw new Error(`Compact portfolio membership violated contract: ${row.strategy_id}`);
      }
    }
    return page.payload;
  }
  const galleryFirst = await galleryPage(galleryStatuses, 16, 0);
  const gallerySecond = await galleryPage(galleryStatuses, 16, 16);
  const adjacentIds = [...galleryFirst.rows, ...gallerySecond.rows].map((row) => row.strategy_id);
  if (new Set(adjacentIds).size !== adjacentIds.length) throw new Error("Adjacent gallery pages repeated strategy IDs.");
  const galleryEnd = await galleryPage(galleryStatuses, 16, galleryFirst.total);
  if (galleryEnd.rows.length) throw new Error("Gallery returned rows beyond total.");
  let pagedCount = 0;
  const pagedIds = new Set();
  for (let offset = 0; offset < galleryFirst.total; offset += 500) {
    const page = await galleryPage(galleryStatuses, 500, offset);
    if (page.total !== galleryFirst.total) throw new Error("Gallery total changed while reading pages.");
    pagedCount += page.rows.length;
    for (const row of page.rows) {
      if (pagedIds.has(row.strategy_id)) throw new Error(`Gallery repeated strategy ID: ${row.strategy_id}`);
      pagedIds.add(row.strategy_id);
    }
  }
  if (pagedCount !== galleryFirst.total) throw new Error("Concatenated gallery page count differs from total.");
  const scopedIds = new Set();
  let scopedTotal = 0;
  for (const scope of ["portfolio_ea", "individual"]) {
    const firstPage = await galleryPage(galleryStatuses, 16, 0, scope);
    const secondPage = await galleryPage(galleryStatuses, 16, 16, scope);
    if (firstPage.gallery_total !== galleryFirst.total || secondPage.total !== firstPage.total) {
      throw new Error(`Scoped gallery totals differ for ${scope}.`);
    }
    const adjacentScopeIds = [...firstPage.rows, ...secondPage.rows].map((row) => row.strategy_id);
    if (new Set(adjacentScopeIds).size !== adjacentScopeIds.length) {
      throw new Error(`Adjacent ${scope} pages repeated strategy IDs.`);
    }
    let scopeCount = 0;
    for (let offset = 0; offset < firstPage.total; offset += 500) {
      const page = await galleryPage(galleryStatuses, 500, offset, scope);
      if (page.total !== firstPage.total) throw new Error(`${scope} total changed while reading pages.`);
      for (const row of page.rows) {
        if (row.is_portfolio_ea !== (scope === "portfolio_ea") || scopedIds.has(row.strategy_id)) {
          throw new Error(`Scoped gallery membership or uniqueness failed: ${row.strategy_id}`);
        }
        scopedIds.add(row.strategy_id);
      }
      scopeCount += page.rows.length;
    }
    if (scopeCount !== firstPage.total) throw new Error(`${scope} page count differs from total.`);
    const endPage = await galleryPage(galleryStatuses, 16, firstPage.total, scope);
    if (endPage.rows.length) throw new Error(`${scope} terminal page was not empty.`);
    scopedTotal += firstPage.total;
  }
  if (scopedTotal !== galleryFirst.total || scopedIds.size !== galleryFirst.total) {
    throw new Error("Scoped gallery totals or membership differ from the full gallery.");
  }
  for (const status of galleryStatuses) {
    const page = await galleryPage([status], 2, 0);
    if (page.rows.some((row) => row.status !== status)) throw new Error(`Gallery status filter failed for ${status}.`);
  }

  const backtestHistory = await fetchJson("/api/backtests/history?limit=5", {
    headers: authHeaders()
  });
  if (!backtestHistory.response.ok || !backtestHistory.payload?.ok || !Array.isArray(backtestHistory.payload.rows)) {
    throw new Error(`Backtest history endpoint failed: ${JSON.stringify(backtestHistory.payload)}`);
  }
  for (const row of backtestHistory.payload.rows) {
    if (row.strategy && row.variant && row.strategy === row.variant) {
      throw new Error(`Backtest history variant must not reuse strategy name: ${JSON.stringify(row)}`);
    }
    if (row.strategy_name && row.variant_name && row.strategy_name === row.variant_name) {
      throw new Error(`Backtest history variant_name must not reuse strategy_name: ${JSON.stringify(row)}`);
    }
  }

  console.log(JSON.stringify({
    ok: true,
    port,
    status_generated_at: status.payload.generated_at,
    control_mode: status.payload.control.state.mode,
    runtime_cleanup_candidates: cleanup.payload.candidate_count,
    gallery_total: galleryFirst.total,
    db_table_count: tables.payload.tables.length
  }, null, 2));
} finally {
  if (!childClosed) {
    child.kill();
    await new Promise((resolve) => child.once("close", resolve));
  }
  await closeHttpServer(deepSeekMock);
  rmSync(testLocalWorkRoot, { recursive: true, force: true });
}
