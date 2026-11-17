import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import pg from "pg";
import { cleanupSmokeResidue } from "./smoke_cleanup_helper.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "services", "management_api", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const testLocalWorkRoot = mkdtempSync(join(tmpdir(), "tiro-portfolio-rebalance-"));
const port = 29200 + Math.floor(Math.random() * 700);
const token = "test-portfolio-rebalance-token-000000";
const stamp = Date.now();
const portfolioId = `SMOKE_REBALANCE_PORTFOLIO_${stamp}`;
const portfolioVariantId = `${portfolioId}_V1`;
const blockedPortfolioId = `SMOKE_REBALANCE_BLOCKED_PORTFOLIO_${stamp}`;
const blockedPortfolioVariantId = `${blockedPortfolioId}_V1`;
const rejectedPortfolioId = `SMOKE_REBALANCE_REJECTED_PORTFOLIO_${stamp}`;
const rejectedPortfolioVariantId = `${rejectedPortfolioId}_V1`;
const candidateIds = Array.from({ length: 15 }, (_, index) => `SMOKE_REBALANCE_C${String(index + 1).padStart(2, "0")}_${stamp}`);
const blockerIds = Array.from({ length: 9 }, (_, index) => `SMOKE_REBALANCE_BLOCKER_${String(index + 1).padStart(2, "0")}_${stamp}`);
const rejectedBlockerIds = Array.from({ length: 9 }, (_, index) => `SMOKE_REBALANCE_REJECTED_BLOCKER_${String(index + 1).padStart(2, "0")}_${stamp}`);

loadDotEnv(dotenvPath);
if (!process.env.POSTGRES_DSN) {
  throw new Error("POSTGRES_DSN is required for portfolio rebalance backend contract test.");
}

let child = null;
let childClosed = false;
let stdout = "";
let stderr = "";

try {
  assertArtifactActivationImplementation();
  await seedContractData();
  child = spawn(process.execPath, [serverPath], {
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
      TIRO_PORTFOLIO_REBALANCE_MIN_COMMON_MONTH_COUNT: "12",
      TIRO_PORTFOLIO_REBALANCE_MAX_ABS_CORRELATION: "0.8"
    },
    stdio: ["ignore", "pipe", "pipe"]
  });
  child.stdout.on("data", (chunk) => {
    stdout += chunk.toString();
  });
  child.stderr.on("data", (chunk) => {
    stderr += chunk.toString();
  });
  child.on("close", () => {
    childClosed = true;
  });

  await waitForServer();
  const body = {};
  const uiRebalance = await fetchJson(`/api/ui/portfolio-eas/${encodeURIComponent(portfolioId)}/rebalance`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(body)
  });
  assertRebalanceResponse(uiRebalance, "UI rebalance route");
  await assertDuplicateAndValidationResponses(uiRebalance.payload.action_id);
  const rebalanceStatus = await fetchJson(`/api/portfolio-eas/${encodeURIComponent(portfolioId)}/rebalance`, {
    headers: authHeaders()
  });
  assertRebalanceStatus(rebalanceStatus, uiRebalance.payload.action_id);

  const queuedAction = JSON.parse(readFileSync(join(testLocalWorkRoot, "agent_queue", `${uiRebalance.payload.action_id}.json`), "utf8"));
  assertQueuedRebalanceAction(queuedAction, uiRebalance.payload);
  const storedComponentIds = await selectedComponentStrategyIds();
  const originalIds = candidateIds.slice(0, 10);
  if (JSON.stringify(storedComponentIds) !== JSON.stringify(originalIds)) {
    throw new Error(`Queued rebalance must leave canonical components unchanged: expected=${JSON.stringify(originalIds)} actual=${JSON.stringify(storedComponentIds)}`);
  }
  const statuses = await strategyStatuses(candidateIds);
  if (statuses[candidateIds[12]] !== "standby") {
    throw new Error(`Queued rebalance must not activate selected standby strategies before artifact activation: ${candidateIds[12]}=${statuses[candidateIds[12]]}`);
  }
  const queuedEvent = await latestQueuedRebalanceEvent();
  if (
    queuedEvent?.status !== "started"
    || queuedEvent?.payload_json?.job_status !== "queued"
    || queuedEvent?.payload_json?.action_id !== uiRebalance.payload.action_id
    || queuedEvent?.payload_json?.canonical_state !== "unchanged_until_artifact_ready"
    || Number(queuedEvent?.payload_json?.change_set?.added_count) !== 4
    || Number(queuedEvent?.payload_json?.change_set?.removed_count) !== 4
  ) throw new Error(`Queued rebalance workflow event violated contract: ${JSON.stringify(queuedEvent, null, 2)}`);

  await assertDashboardReadModels(uiRebalance.payload.action_id);
  await simulateCommittedCompletion(uiRebalance.payload);
  await assertCommittedCompletion(uiRebalance.payload.action_id, uiRebalance.payload.change_set);
  await assertDurableFailureFinalization();

  console.log(JSON.stringify({
    ok: true,
    portfolio_strategy_id: portfolioId,
    action_id: uiRebalance.payload.action_id,
    canonical_component_ids: storedComponentIds,
    queued_selected_strategy_ids: uiRebalance.payload.selected_strategy_ids,
    change_set: uiRebalance.payload.change_set,
    eligible_strategy_count: uiRebalance.payload.eligible_strategy_count,
    shortlisted_strategy_count: uiRebalance.payload.shortlisted_strategy_count,
    average_pairwise_correlation: uiRebalance.payload.average_pairwise_correlation,
    average_pairwise_absolute_correlation: uiRebalance.payload.average_pairwise_absolute_correlation,
    maximum_pairwise_absolute_correlation: uiRebalance.payload.maximum_pairwise_absolute_correlation,
    minimum_common_month_count: uiRebalance.payload.minimum_common_month_count
  }, null, 2));
} finally {
  if (child && !childClosed) {
    const closed = new Promise((resolveClose) => child.once("close", resolveClose));
    child.kill();
    await closed;
  }
  cleanupSmokeResidue(workspaceRoot);
  rmSync(testLocalWorkRoot, { recursive: true, force: true });
}

function assertArtifactActivationImplementation() {
  const runnerSource = readFileSync(join(workspaceRoot, "services", "autonomous_loop", "runner.mjs"), "utf8");
  const toolSource = readFileSync(join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs"), "utf8");
  const requiredRunnerEvidence = [
    "expected_source_sha256: rendered.data.mq5_sha256",
    "generated_at: rendered.data.generated_at",
    "Portfolio rebalance requires MT5 compilation before activation",
    '"portfolio.rebalance_action_status"',
    '"portfolio.finalize_rebalance_action"',
    "portfolio_ea_rebalance.recovered_committed_completion"
  ];
  const requiredToolEvidence = [
    "Portfolio rebalance activation requires successful MT5 compile diagnostics.",
    "Rendered portfolio source changed after compilation",
    "Portfolio canonical variant changed after rebalance was queued",
    "Portfolio membership changed after rebalance was queued",
    "source-${sourceHash}.mq5",
    "canonical_state: \"new_variant_active\"",
    "Portfolio rebalance requires an action_id for durable lifecycle tracking.",
    "Portfolio rebalance action could not be finalized atomically"
  ];
  for (const evidence of requiredRunnerEvidence) {
    if (!runnerSource.includes(evidence)) throw new Error(`Runner is missing rebalance activation guard: ${evidence}`);
  }
  for (const evidence of requiredToolEvidence) {
    if (!toolSource.includes(evidence)) throw new Error(`Portfolio writer is missing rebalance activation guard: ${evidence}`);
  }
}

function assertRebalanceResponse(result, label) {
  if (!result.response.ok || result.payload?.ok !== true) {
    throw new Error(`${label} failed: status=${result.response.status} payload=${JSON.stringify(result.payload)}`);
  }
  const selectedIds = result.payload.selected_strategy_ids || [];
  const expectedIds = candidateIds.slice(4, 14);
  const diagnostics = result.payload.selection?.correlation_diagnostics || {};
  if (
    result.response.status !== 202 ||
    result.payload.status !== "processing" ||
    result.payload.operation !== "rebalance" ||
    !result.payload.action_id ||
    result.payload.portfolio_strategy_id !== portfolioId ||
    result.payload.previous_variant_id !== portfolioVariantId ||
    result.payload.target_variant_id !== `${portfolioId}_V2` ||
    Number(result.payload.eligible_strategy_count) < 11 ||
    Number(result.payload.shortlisted_strategy_count) < 11 ||
    Number(result.payload.shortlisted_strategy_count) > 20 ||
    JSON.stringify(selectedIds) !== JSON.stringify(expectedIds) ||
    selectedIds.includes(candidateIds[0]) ||
    selectedIds.includes(candidateIds[1]) ||
    selectedIds.includes(candidateIds[2]) ||
    selectedIds.includes(candidateIds[3]) ||
    selectedIds.includes(candidateIds[14]) ||
    Math.abs(Number(result.payload.average_pairwise_correlation) - 0.1) > 1e-9 ||
    Math.abs(Number(result.payload.average_pairwise_absolute_correlation) - 0.1) > 1e-9 ||
    Math.abs(Number(result.payload.maximum_pairwise_absolute_correlation) - 0.1) > 1e-9 ||
    Number(result.payload.minimum_common_month_count) !== 12 ||
    Number(result.payload.correlation_pair_count) !== 45 ||
    result.payload.policy?.selection_metric !== "average_pairwise_absolute_correlation" ||
    Number(result.payload.policy?.min_common_month_count) !== 12 ||
    Number(result.payload.policy?.max_pairwise_absolute_correlation) !== 0.8 ||
    diagnostics.selection_metric !== "average_pairwise_absolute_correlation" ||
    Number(diagnostics.min_common_month_count_required) !== 12 ||
    Number(diagnostics.minimum_common_month_count_observed) !== 12 ||
    Number(diagnostics.max_pairwise_absolute_correlation_allowed) !== 0.8 ||
    Math.abs(Number(diagnostics.maximum_pairwise_absolute_correlation_observed) - 0.1) > 1e-9 ||
    Math.abs(Number(diagnostics.average_pairwise_absolute_correlation) - 0.1) > 1e-9 ||
    Number(diagnostics.pair_count) !== 45 ||
    Number(result.payload.selection?.valid_combination_count) < 1 ||
    Number(result.payload.selection?.insufficient_sample_combination_count) < 1 ||
    Number(result.payload.selection?.correlation_limit_exceeded_combination_count) < 1 ||
    result.payload.artifact?.status !== "queued" ||
    result.payload.artifact?.canonical_state !== "unchanged_until_artifact_ready" ||
    result.payload.change_set?.schema_version !== 1 ||
    Number(result.payload.change_set?.added_count) !== 4 ||
    Number(result.payload.change_set?.removed_count) !== 4 ||
    Number(result.payload.change_set?.retained_count) !== 6 ||
    result.payload.change_set?.added?.map((row) => row.strategy_id).join(",") !== candidateIds.slice(10, 14).join(",") ||
    result.payload.change_set?.removed?.map((row) => row.strategy_id).join(",") !== candidateIds.slice(0, 4).join(",")
  ) {
    throw new Error(`${label} response violated contract: ${JSON.stringify(result.payload, null, 2)}`);
  }
}

function assertRebalanceStatus(result, actionId) {
  if (
    !result.response.ok
    || result.payload?.ok !== true
    || result.payload?.active?.action_id !== actionId
    || result.payload?.active?.status !== "queued"
    || result.payload?.active?.canonical_state !== "unchanged_until_artifact_ready"
    || result.payload?.latest?.target_variant_id !== `${portfolioId}_V2`
    || Number(result.payload?.latest?.change_set?.added_count) !== 4
  ) throw new Error(`Rebalance status response violated contract: ${JSON.stringify(result.payload, null, 2)}`);
}

async function assertDuplicateAndValidationResponses(actionId) {
  const duplicate = await fetchJson(`/api/portfolio-eas/${encodeURIComponent(portfolioId)}/rebalance`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: "{}"
  });
  if (
    duplicate.response.status !== 409
    || duplicate.payload?.error?.message !== "A rebalance is already queued or running for this portfolio."
    || duplicate.payload?.details?.action_id !== actionId
  ) throw new Error(`Duplicate rebalance response violated contract: ${JSON.stringify(duplicate.payload, null, 2)}`);

  const missingId = `SMOKE_REBALANCE_MISSING_${stamp}`;
  const invalid = await fetchJson(`/api/portfolio-eas/${encodeURIComponent(missingId)}/rebalance`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: "{}"
  });
  if (
    invalid.response.status !== 400
    || !/does not exist/i.test(invalid.payload?.error?.message || "")
    || invalid.payload?.details?.portfolio_strategy_id !== missingId
  ) throw new Error(`Validation error response violated contract: ${JSON.stringify(invalid.payload, null, 2)}`);
  const missingStatus = await fetchJson(`/api/portfolio-eas/${encodeURIComponent(missingId)}/rebalance`, {
    headers: authHeaders()
  });
  if (missingStatus.payload?.active !== null || missingStatus.payload?.latest !== null || missingStatus.payload?.recent?.length) {
    throw new Error(`Validation failure created an action: ${JSON.stringify(missingStatus.payload, null, 2)}`);
  }
}

function assertQueuedRebalanceAction(action, response) {
  const context = action?.payload?.rebalance_context || {};
  if (
    action?.intent !== "portfolio_ea_generation"
    || action?.status !== "queued"
    || action?.payload?.operation !== "rebalance"
    || action?.payload?.strategy_id !== portfolioId
    || action?.payload?.variant_id !== `${portfolioId}_V2`
    || action?.payload?.previous_variant_id !== portfolioVariantId
    || action?.payload?.components?.map((row) => row.strategy_id).join(",") !== response.selected_strategy_ids.join(",")
    || context.canonical_switch_policy !== "after_compile_upload_and_db_commit"
    || Number(context.change_set?.added_count) !== 4
    || Number(context.change_set?.removed_count) !== 4
  ) throw new Error(`Queued rebalance action violated contract: ${JSON.stringify(action, null, 2)}`);
}

async function assertDashboardReadModels(actionId) {
  const pipeline = await fetchJson("/api/backtests/strategy-pipeline?limit=1", { headers: authHeaders() });
  const pipelineRow = pipeline.payload?.rows?.find((row) => row.strategy_id === portfolioId);
  if (
    !pipeline.response.ok
    || pipelineRow?.latest_rebalance?.status !== "queued"
    || pipelineRow?.latest_rebalance?.action_id !== actionId
    || Number(pipelineRow?.latest_rebalance?.change_set?.added_count) !== 4
    || Number(pipelineRow?.latest_rebalance?.change_set?.removed_count) !== 4
  ) throw new Error(`Strategy pipeline rebalance context violated contract: ${JSON.stringify({
    http_status: pipeline.response.status,
    payload: pipeline.payload,
    row: pipelineRow
  }, null, 2)}`);

  const history = await fetchJson(
    `/api/strategies/${encodeURIComponent(portfolioId)}/research-history?event_limit=20&run_limit=5&timeline_limit=20`,
    { headers: authHeaders() }
  );
  const timelineItem = history.payload?.timeline?.find((row) => row.context?.action_id === actionId);
  if (
    !history.response.ok
    || timelineItem?.title !== "Portfolio rebalance queued"
    || timelineItem?.status !== "queued"
    || timelineItem?.context?.canonical_state !== "unchanged_until_artifact_ready"
    || Number(timelineItem?.context?.change_set?.added_count) !== 4
    || timelineItem?.context?.change_set?.added?.map((row) => row.strategy_id).join(",") !== candidateIds.slice(10, 14).join(",")
    || timelineItem?.context?.change_set?.removed?.map((row) => row.strategy_id).join(",") !== candidateIds.slice(0, 4).join(",")
  ) throw new Error(`Research timeline rebalance context violated contract: ${JSON.stringify(timelineItem, null, 2)}`);

  const gallery = await fetchJson(
    `/api/strategies/performance-gallery?strategy_id=${encodeURIComponent(portfolioId)}&statuses=active&limit=1&include_equity=false&include_monthly_returns=false&correlation_limit=1&auto_queue_edge_backfill=false`,
    { headers: authHeaders() }
  );
  const galleryRow = gallery.payload?.rows?.[0];
  if (
    !gallery.response.ok
    || galleryRow?.strategy_id !== portfolioId
    || galleryRow?.portfolio?.latest_rebalance?.status !== "queued"
    || galleryRow?.portfolio?.latest_rebalance?.action_id !== actionId
    || Number(galleryRow?.portfolio?.latest_rebalance?.change_set?.added_count) !== 4
    || Number(galleryRow?.portfolio?.latest_rebalance?.change_set?.removed_count) !== 4
  ) throw new Error(`Performance card rebalance context violated contract: ${JSON.stringify(galleryRow, null, 2)}`);
}

async function simulateCommittedCompletion(queuedResponse) {
  const db = new pg.Client(postgresClientConfig());
  await db.connect();
  const targetVariantId = queuedResponse.target_variant_id;
  const artifactId = `SMOKE_REBALANCE_ARTIFACT_${stamp}`;
  const artifactUri = `cos://smoke/rebalance/${portfolioId}/${targetVariantId}/source-smoke-${stamp}.mq5`;
  const artifactHash = `smoke-rebalance-sha256-${stamp}`;
  try {
    await db.query("BEGIN");
    await db.query(
      `
        INSERT INTO strategy_variant (
          variant_id, strategy_id, parent_variant_id, variant_name, strategy_name, strategy_family,
          intended_asset, intended_timeframe, mq5_cos_uri, mq5_sha256, compile_status
        )
        VALUES ($1, $2, $3, 'V2', 'Smoke Rebalance Portfolio', 'portfolio_ea', 'EURUSD', 'M15', $4, $5, 'passed')
      `,
      [targetVariantId, portfolioId, portfolioVariantId, artifactUri, artifactHash]
    );
    await db.query(
      "UPDATE strategy SET current_variant_id = $2, updated_at = now() WHERE strategy_id = $1",
      [portfolioId, targetVariantId]
    );
    await db.query("DELETE FROM portfolio_ea_component WHERE portfolio_strategy_id = $1", [portfolioId]);
    for (const [index, strategyId] of candidateIds.slice(4, 14).entries()) {
      const selected = queuedResponse.selection?.selected_strategies?.find((row) => row.strategy_id === strategyId) || {};
      await insertPortfolioComponent(db, portfolioId, targetVariantId, strategyId, `${strategyId}_V1`, index, {
        rebalance: {
          action_id: queuedResponse.action_id,
          selected_at: new Date().toISOString(),
          selection_rank: index + 1,
          ranking_metric: queuedResponse.policy?.ranking_metric,
          edge_factor: selected.edge_factor,
          robust_factor: selected.robust_factor,
          selection_metric: queuedResponse.policy?.selection_metric
        }
      });
    }
    await db.query(
      `
        INSERT INTO strategy_condition (condition_id, strategy_id, variant_id, asset, timeframe, status)
        VALUES ($1, $2, $3, 'EURUSD', 'M15', 'stored_for_review')
      `,
      [`SMOKE_REBALANCE_CONDITION_${stamp}`, portfolioId, targetVariantId]
    );
    await db.query(
      `
        INSERT INTO artifact (artifact_id, strategy_id, variant_id, kind, uri, sha256, temporary)
        VALUES ($1, $2, $3, 'mq5_source', $4, $5, false)
      `,
      [artifactId, portfolioId, targetVariantId, artifactUri, artifactHash]
    );
    const queuedEvent = await db.query(
      `
        SELECT event_id, payload_json
        FROM workflow_event
        WHERE strategy_id = $1
          AND state = 'portfolio_ea.rebalance'
          AND payload_json->>'action_id' = $2
        FOR UPDATE
      `,
      [portfolioId, queuedResponse.action_id]
    );
    if (queuedEvent.rowCount !== 1) throw new Error("Expected exactly one durable queued rebalance event.");
    const completedAt = new Date().toISOString();
    const payload = {
      ...queuedEvent.rows[0].payload_json,
      job_status: "completed",
      result_status: "portfolio_ea_rebalanced",
      completed_at: completedAt,
      target_variant_id: targetVariantId,
      canonical_state: "new_variant_active",
      change_set: queuedResponse.change_set,
      artifact: {
        status: "ready",
        artifact_id: artifactId,
        mq5_cos_uri: artifactUri,
        mq5_sha256: artifactHash,
        compile_diagnostics: { ok: true, diagnostics: [] }
      }
    };
    await db.query(
      `
        UPDATE workflow_event
        SET variant_id = $2,
            state = 'portfolio_ea.rebalanced',
            status = 'completed',
            payload_json = $3::jsonb
        WHERE event_id = $1
      `,
      [queuedEvent.rows[0].event_id, targetVariantId, JSON.stringify(payload)]
    );
    await db.query("COMMIT");
  } catch (error) {
    await db.query("ROLLBACK").catch(() => {});
    throw error;
  } finally {
    await db.end();
  }
}

async function assertCommittedCompletion(actionId, expectedChangeSet) {
  const status = await fetchJson(`/api/portfolio-eas/${encodeURIComponent(portfolioId)}/rebalance`, {
    headers: authHeaders()
  });
  if (
    !status.response.ok
    || status.payload?.active !== null
    || status.payload?.latest?.status !== "completed"
    || status.payload?.latest?.action_id !== actionId
    || status.payload?.latest?.canonical_state !== "new_variant_active"
    || !status.payload?.latest?.artifact?.mq5_sha256
    || stableJson(status.payload?.latest?.change_set) !== stableJson(expectedChangeSet)
  ) throw new Error(`Durable completion did not override stale queue state: ${JSON.stringify(status.payload, null, 2)}`);

  const pipeline = await fetchJson("/api/backtests/strategy-pipeline?limit=1", { headers: authHeaders() });
  const pipelineRow = pipeline.payload?.rows?.find((row) => row.strategy_id === portfolioId);
  if (
    pipelineRow?.variant_id !== `${portfolioId}_V2`
    || pipelineRow?.latest_rebalance?.status !== "completed"
    || pipelineRow?.latest_rebalance?.action_id !== actionId
    || pipelineRow?.latest_rebalance?.artifact?.mq5_sha256 !== status.payload.latest.artifact.mq5_sha256
  ) throw new Error(`Completed pipeline projection violated contract: ${JSON.stringify(pipelineRow, null, 2)}`);

  const gallery = await fetchJson(
    `/api/strategies/performance-gallery?strategy_id=${encodeURIComponent(portfolioId)}&statuses=active&limit=1&include_equity=false&include_monthly_returns=false&correlation_limit=1&auto_queue_edge_backfill=false`,
    { headers: authHeaders() }
  );
  const galleryRow = gallery.payload?.rows?.[0];
  const canonicalComponents = galleryRow?.portfolio?.components || [];
  const rankedComponents = galleryRow?.portfolio?.components_ranked_by_edge || [];
  const firstComponent = canonicalComponents[0];
  if (
    galleryRow?.variant_id !== `${portfolioId}_V2`
    || galleryRow?.portfolio?.latest_rebalance?.status !== "completed"
    || galleryRow?.portfolio?.latest_rebalance?.action_id !== actionId
    || galleryRow?.portfolio?.latest_rebalance?.artifact?.mq5_sha256 !== status.payload.latest.artifact.mq5_sha256
    || galleryRow?.portfolio?.portfolio_variant_id !== `${portfolioId}_V2`
    || galleryRow?.portfolio?.component_count !== 10
    || canonicalComponents.map((row) => row.strategy_id).join(",") !== candidateIds.slice(4, 14).join(",")
    || new Set(rankedComponents.map((row) => row.strategy_id)).size !== 10
    || firstComponent?.asset !== "EURUSD"
    || firstComponent?.symbol !== "EURUSD"
    || firstComponent?.timeframe !== "M15"
    || firstComponent?.selection_rank !== 1
    || firstComponent?.selection_snapshot?.action_id !== actionId
    || !Number.isFinite(firstComponent?.edge_factor_at_rebalance)
    || !Number.isFinite(firstComponent?.robust_factor_at_rebalance)
    || firstComponent?.edge_factor?.status !== "available"
    || galleryRow?.correlation?.available !== true
    || galleryRow?.correlation?.count !== 45
    || galleryRow?.correlation?.max_abs_correlation !== 0.1
    || galleryRow?.correlation?.average_abs_correlation !== 0.1
    || galleryRow?.correlation?.top?.length !== 1
  ) throw new Error(`Completed gallery projection violated contract: ${JSON.stringify({
    variant_id: galleryRow?.variant_id,
    portfolio_variant_id: galleryRow?.portfolio?.portfolio_variant_id,
    component_count: galleryRow?.portfolio?.component_count,
    component_ids: canonicalComponents.map((row) => row.strategy_id),
    ranked_count: new Set(rankedComponents.map((row) => row.strategy_id)).size,
    first_component: firstComponent,
    latest_rebalance: { status: galleryRow?.portfolio?.latest_rebalance?.status, action_id: galleryRow?.portfolio?.latest_rebalance?.action_id, artifact: galleryRow?.portfolio?.latest_rebalance?.artifact }
  }, null, 2)}`);

  const insights = await fetchJson(`/api/strategies/${encodeURIComponent(portfolioId)}/insights`, { headers: authHeaders() });
  const timelineItem = insights.payload?.history?.timeline?.find((row) => row.context?.action_id === actionId);
  if (
    timelineItem?.status !== "completed"
    || timelineItem?.context?.artifact?.mq5_sha256 !== status.payload.latest.artifact.mq5_sha256
    || stableJson(timelineItem?.context?.change_set) !== stableJson(expectedChangeSet)
    || insights.payload?.performance?.portfolio?.latest_rebalance?.action_id !== actionId
    || insights.payload?.performance?.correlation?.available !== true
    || insights.payload?.insight?.correlation_status !== "ready"
  ) throw new Error(`Completed insights projection violated contract: ${JSON.stringify(insights.payload, null, 2)}`);

  const compactInsights = await fetchJson(
    `/api/strategies/${encodeURIComponent(portfolioId)}/insights?include_equity=false&include_monthly_returns=false&correlation_limit=0&auto_queue_edge_backfill=false&event_limit=2&run_limit=2&timeline_limit=2`,
    { headers: authHeaders() }
  );
  if (compactInsights.payload?.performance?.correlation?.available !== true
    || compactInsights.payload?.performance?.correlation?.count !== 45
    || compactInsights.payload?.performance?.correlation?.top?.length !== 0
    || compactInsights.payload?.insight?.correlation_status !== "ready") {
    throw new Error(`Compact portfolio card incorrectly reports component correlations as pending: ${JSON.stringify(compactInsights.payload?.performance?.correlation)}`);
  }
}

async function assertDurableFailureFinalization() {
  const queued = await fetchJson(`/api/portfolio-eas/${encodeURIComponent(portfolioId)}/rebalance`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: "{}"
  });
  assertRebalanceResponseForPortfolio(queued, portfolioId, `${portfolioId}_V2`);
  const finalized = await callMcpTool("portfolio.finalize_rebalance_action", {
    action_id: queued.payload.action_id,
    status: "failed",
    error: "Simulated compile failure.",
    completed_at: new Date().toISOString()
  });
  if (
    finalized?.ok !== true
    || finalized?.data?.action?.status !== "failed"
    || finalized?.data?.action?.canonical_state !== "previous_variant_unchanged"
  ) throw new Error(`Durable failure finalization violated contract: ${JSON.stringify(finalized, null, 2)}`);

  const status = await fetchJson(`/api/portfolio-eas/${encodeURIComponent(portfolioId)}/rebalance`, {
    headers: authHeaders()
  });
  if (
    status.payload?.active !== null
    || status.payload?.latest?.status !== "failed"
    || status.payload?.latest?.error !== "Simulated compile failure."
    || status.payload?.latest?.canonical_state !== "previous_variant_unchanged"
    || status.payload?.latest?.action_id !== queued.payload.action_id
  ) throw new Error(`Failed action status violated contract: ${JSON.stringify(status.payload, null, 2)}`);

  const db = new pg.Client(postgresClientConfig());
  await db.connect();
  try {
    const rows = await db.query(
      "SELECT status FROM workflow_event WHERE payload_json->>'action_id' = $1",
      [queued.payload.action_id]
    );
    if (rows.rowCount !== 1 || rows.rows[0].status !== "failed") {
      throw new Error(`Failure lifecycle must use exactly one durable event: ${JSON.stringify(rows.rows)}`);
    }
  } finally {
    await db.end();
  }
}

function assertRebalanceResponseForPortfolio(result, expectedPortfolioId, expectedPreviousVariantId) {
  if (
    result.response.status !== 202
    || result.payload?.ok !== true
    || result.payload?.status !== "processing"
    || result.payload?.portfolio_strategy_id !== expectedPortfolioId
    || result.payload?.previous_variant_id !== expectedPreviousVariantId
    || !result.payload?.action_id
  ) throw new Error(`Portfolio rebalance response violated contract: ${JSON.stringify(result.payload, null, 2)}`);
}

async function callMcpTool(name, args) {
  const client = new Client({ name: "portfolio-rebalance-contract", version: "1.0.0" });
  const transport = new StdioClientTransport({
    command: process.execPath,
    args: [join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs")],
    env: {
      ...process.env,
      TIRO_DOTENV_PATH: dotenvPath,
      TIRO_WORKSPACE_ROOT: workspaceRoot,
      TIRO_LOCAL_WORK_ROOT: testLocalWorkRoot
    }
  });
  await client.connect(transport);
  try {
    const result = await client.callTool({ name, arguments: args });
    const text = result.content.find((part) => part.type === "text")?.text;
    return text ? JSON.parse(text) : null;
  } finally {
    await client.close();
  }
}

async function seedContractData() {
  const db = new pg.Client(postgresClientConfig());
  await db.connect();
  try {
    await db.query("BEGIN");
    await insertStrategy(db, portfolioId, portfolioVariantId, "Smoke Rebalance Portfolio", "portfolio_ea", "active");
    await insertStrategy(db, blockedPortfolioId, blockedPortfolioVariantId, "Smoke Rebalance Blocked Portfolio", "portfolio_ea", "active");
    await insertStrategy(db, rejectedPortfolioId, rejectedPortfolioVariantId, "Smoke Rebalance Rejected Portfolio", "portfolio_ea", "rejected");

    for (const [index, strategyId] of candidateIds.entries()) {
      const variantId = `${strategyId}_V1`;
      const status = index % 3 === 0 ? "standby" : "active";
      const asset = index === 0 ? "BTCUSD / M15" : "EURUSD";
      await insertStrategy(db, strategyId, variantId, `Smoke Rebalance Candidate ${String(index + 1).padStart(2, "0")}`, "rebalance_smoke", status, asset);
      await insertWeeklyMetrics(db, strategyId, variantId, 100000 - index);
      await insertMonthlySeries(db, strategyId, variantId);
    }
    for (const [index, strategyId] of blockerIds.entries()) {
      await insertStrategy(db, strategyId, `${strategyId}_V1`, `Smoke Rebalance Blocker ${String(index + 1).padStart(2, "0")}`, "rebalance_smoke_blocker", "active");
    }
    for (const [index, strategyId] of rejectedBlockerIds.entries()) {
      await insertStrategy(db, strategyId, `${strategyId}_V1`, `Smoke Rebalance Rejected Blocker ${String(index + 1).padStart(2, "0")}`, "rebalance_smoke_rejected_blocker", "active");
    }

    for (let left = 0; left < candidateIds.length; left += 1) {
      for (let right = left + 1; right < candidateIds.length; right += 1) {
        const includesBlocked = left === candidateIds.length - 1 || right === candidateIds.length - 1;
        const includesBtcusd = left === 0 || right === 0;
        const includesHighAbsoluteCorrelation = left === 1 || right === 1;
        const includesLowSample = left === 3 || right === 3;
        const includesNegativeCorrelation = left === 2 || right === 2;
        let correlation = 0.1;
        let commonMonthCount = 12;
        if (includesBlocked || includesBtcusd) correlation = 0.0;
        else if (includesHighAbsoluteCorrelation) correlation = -0.9;
        else if (includesLowSample) {
          correlation = 0.05;
          commonMonthCount = 6;
        } else if (includesNegativeCorrelation) correlation = -0.7;
        await insertCorrelation(db, candidateIds[left], candidateIds[right], correlation, commonMonthCount);
      }
    }

    for (const [index, strategyId] of candidateIds.slice(0, 10).entries()) {
      await insertPortfolioComponent(db, portfolioId, portfolioVariantId, strategyId, `${strategyId}_V1`, index);
    }
    const blockedCandidateId = candidateIds.at(-1);
    await insertPortfolioComponent(db, blockedPortfolioId, blockedPortfolioVariantId, blockedCandidateId, `${blockedCandidateId}_V1`, 0);
    for (const [index, strategyId] of blockerIds.entries()) {
      await insertPortfolioComponent(db, blockedPortfolioId, blockedPortfolioVariantId, strategyId, `${strategyId}_V1`, index + 1);
    }
    await insertPortfolioComponent(db, rejectedPortfolioId, rejectedPortfolioVariantId, candidateIds[13], `${candidateIds[13]}_V1`, 0);
    for (const [index, strategyId] of rejectedBlockerIds.entries()) {
      await insertPortfolioComponent(db, rejectedPortfolioId, rejectedPortfolioVariantId, strategyId, `${strategyId}_V1`, index + 1);
    }
    await db.query("COMMIT");
  } catch (error) {
    await db.query("ROLLBACK").catch(() => {});
    throw error;
  } finally {
    await db.end();
  }
}

async function insertStrategy(db, strategyId, variantId, name, family, status, asset = "EURUSD") {
  await db.query(
    `
      INSERT INTO strategy (
        strategy_id, current_variant_id, name, strategy_family, hypothesis, logic_summary,
        rule_summary, symbols, timeframes, current_status, updated_at
      )
      VALUES ($1, $2, $3, $4, 'smoke rebalance fixture', 'Smoke rebalance fixture.', 'Smoke rebalance fixture.', $6::jsonb, '["M15"]'::jsonb, $5, now())
    `,
    [strategyId, variantId, name, family, status, JSON.stringify([asset])]
  );
  await db.query(
    `
      INSERT INTO strategy_variant (
        variant_id, strategy_id, variant_name, strategy_name, strategy_family,
        intended_asset, intended_timeframe, mq5_cos_uri, mq5_sha256
      )
      VALUES ($1, $2, 'V1', $3, $4, $7, 'M15', $5, $6)
    `,
    [variantId, strategyId, name, family, `cos://smoke/rebalance/${strategyId}.mq5`, `sha256-${strategyId}`, asset]
  );
  if (family!=="portfolio_ea") await db.query(`INSERT INTO strategy_condition
    (condition_id,strategy_id,variant_id,asset,timeframe,status,result_selected,result_status,final_mq5_cos_uri,final_mq5_sha256)
    VALUES($1,$2,$3,$4,'M15','stored_for_review',true,$5,$6,$7)`,
    [`${strategyId}_C`,strategyId,variantId,asset,status,`cos://smoke/rebalance/${strategyId}.mq5`,`sha256-${strategyId}`]);
}

async function insertWeeklyMetrics(db, strategyId, variantId, robustFactor) {
  await db.query(
    `
      INSERT INTO weekly_metric_snapshot (
        weekly_snapshot_id, refresh_id, strategy_id, variant_id, lifecycle_status,condition_id,
        full_window_robust_factor, recent_3m_profit_factor, recent_12m_profit_factor, created_at
      )
      VALUES ($1, $2, $3, $4, 'active', $3||'_C', $5, 1.0, 1.0, now())
    `,
    [`SMOKE_REBALANCE_WMS_${strategyId}`, `SMOKE_REBALANCE_REFRESH_${stamp}`, strategyId, variantId, robustFactor]
  );
}

async function insertMonthlySeries(db, strategyId, variantId) {
  await db.query(
    `
      INSERT INTO strategy_monthly_return_series (
        series_id, strategy_id, variant_id, condition_id,to_date, monthly_returns_json, month_count
      )
      VALUES ($1, $2, $3, $2||'_C',DATE '2026-06-30', '[]'::jsonb, 12)
    `,
    [seriesId(strategyId), strategyId, variantId]
  );
}

async function insertCorrelation(db, leftId, rightId, correlation, commonMonthCount) {
  const [strategyAId, strategyBId] = [leftId, rightId].sort();
  await db.query(
    `
      INSERT INTO strategy_monthly_return_correlation (
        correlation_id, strategy_a_id, strategy_b_id, series_a_id, series_b_id,
        common_month_count, correlation, abs_correlation, overlap_start_month, overlap_end_month
      )
      VALUES ($1, $2, $3, $4, $5, $6, $7, $8, DATE '2026-01-01', DATE '2026-06-01')
    `,
    [
      `SMOKE_REBALANCE_CORR_${strategyAId}_${strategyBId}`,
      strategyAId,
      strategyBId,
      seriesId(strategyAId),
      seriesId(strategyBId),
      commonMonthCount,
      correlation,
      Math.abs(correlation)
    ]
  );
}

async function insertPortfolioComponent(db, portfolioStrategyId, portfolioVariantId, strategyId, variantId, index, settings = {}) {
  await db.query(
    `
      INSERT INTO portfolio_ea_component (
        portfolio_component_id, portfolio_strategy_id, portfolio_variant_id,
        component_strategy_id, component_variant_id, component_condition_id,display_order, slot_name,
        strategy_name, symbol, timeframe, risk_stop_fraction, strategy_comment, enabled, settings_json
      )
      VALUES ($1, $2, $3, $4, $5, $4||'_C',$6, $7, $8, 'EURUSD', 'M15', 0.01, $9, true, $10::jsonb)
    `,
    [
      `SMOKE_REBALANCE_COMPONENT_${portfolioStrategyId}_${strategyId}_${index}`,
      portfolioStrategyId,
      portfolioVariantId,
      strategyId,
      variantId,
      index + 1,
      `S${String(index + 1).padStart(2, "0")}`,
      strategyId,
      strategyId.slice(0, 31),
      JSON.stringify(settings || {})
    ]
  );
}

async function selectedComponentStrategyIds() {
  const db = new pg.Client(postgresClientConfig());
  await db.connect();
  try {
    const result = await db.query(
      `
        SELECT component_strategy_id
        FROM portfolio_ea_component
        WHERE portfolio_strategy_id = $1
        ORDER BY display_order ASC
      `,
      [portfolioId]
    );
    return result.rows.map((row) => row.component_strategy_id);
  } finally {
    await db.end();
  }
}

async function strategyStatuses(strategyIds) {
  const db = new pg.Client(postgresClientConfig());
  await db.connect();
  try {
    const result = await db.query(
      "SELECT strategy_id, current_status FROM strategy WHERE strategy_id = ANY($1::text[])",
      [strategyIds]
    );
    return Object.fromEntries(result.rows.map((row) => [row.strategy_id, row.current_status]));
  } finally {
    await db.end();
  }
}

async function latestQueuedRebalanceEvent() {
  const db = new pg.Client(postgresClientConfig());
  await db.connect();
  try {
    const result = await db.query(
      `
        SELECT state, status, payload_json, created_at
        FROM workflow_event
        WHERE strategy_id = $1 AND state = 'portfolio_ea.rebalance'
        ORDER BY created_at DESC
        LIMIT 1
      `,
      [portfolioId]
    );
    return result.rows[0] || null;
  } finally {
    await db.end();
  }
}

function seriesId(strategyId) {
  return `SMOKE_REBALANCE_SERIES_${strategyId}`;
}

function stableJson(value) {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  if (value && typeof value === "object") {
    return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${stableJson(value[key])}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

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

function authHeaders(extra = {}) {
  return {
    Authorization: `Bearer ${token}`,
    ...extra
  };
}

function loadDotEnv(path) {
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const index = trimmed.indexOf("=");
    if (index < 0) continue;
    const key = trimmed.slice(0, index).trim();
    let value = trimmed.slice(index + 1).trim();
    if ((value.startsWith("\"") && value.endsWith("\"")) || (value.startsWith("'") && value.endsWith("'"))) {
      value = value.slice(1, -1);
    }
    if (key && process.env[key] === undefined) process.env[key] = value;
  }
}

function postgresClientConfig() {
  const dsn = process.env.POSTGRES_DSN || "";
  const normalized = normalizePostgresDsn(dsn);
  if (typeof normalized === "string") {
    return {
      connectionString: normalized,
      ssl: sslConfig(dsn),
      connectionTimeoutMillis: 10000
    };
  }
  return {
    ...normalized,
    ssl: normalized.ssl || sslConfig(dsn),
    connectionTimeoutMillis: 10000
  };
}

function normalizePostgresDsn(dsn) {
  const trimmed = dsn.trim();
  if (/^postgres(?:ql)?:\/\//i.test(trimmed)) return trimmed;
  const keyValueBody = trimmed
    .replace(/^pgsql:\/\//i, "")
    .replace(/^pgsql:/i, "")
    .replace(/^postgres(?:ql)?:/i, "");
  if (!/(^|;)host\s*=/.test(keyValueBody)) return trimmed;
  const values = Object.fromEntries(
    keyValueBody
      .split(";")
      .map((part) => part.trim())
      .filter(Boolean)
      .map((part) => {
        const index = part.indexOf("=");
        if (index < 0) return null;
        return [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
      })
      .filter(Boolean)
  );
  return {
    host: values.host,
    port: values.port ? Number(values.port) : undefined,
    database: values.dbname || values.database,
    user: values.user || values.username,
    password: values.password,
    ssl: /^(require|verify-ca|verify-full|true)$/i.test(values.sslmode || values.ssl || "")
      ? { rejectUnauthorized: false }
      : undefined
  };
}

function sslConfig(dsn) {
  if (/sslmode=(require|verify-ca|verify-full)/i.test(dsn) || /ssl=true/i.test(dsn)) {
    return { rejectUnauthorized: false };
  }
  return undefined;
}
