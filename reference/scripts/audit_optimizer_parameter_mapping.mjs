import { createReadStream, existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { createInterface } from "node:readline";
import { dirname, join, resolve } from "node:path";
import pg from "pg";
import { canonicalOptimizationParameterName } from "../services/autonomous_loop/optimization_selection.mjs";
import { desiredLifecycleStatus } from "../services/autonomous_loop/workflow_policy.mjs";

const workspaceRoot = resolve(process.cwd());
const localWorkRoot = resolve(process.env.TIRO_LOCAL_WORK_ROOT || join(workspaceRoot, "local_work"));
const apply = process.argv.includes("--apply");
const noWrite = process.argv.includes("--no-write");
const includeForwardSelection = process.argv.includes("--include-forward-selection");
const conditionFilter = argValue("--condition-id");
const strategyFilter = argValue("--strategy-id");
const reportPathArg = argValue("--report-path");
const useDbFallback = apply || process.argv.includes("--db-fallback");

loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));
let analysisDbClient = null;
if (useDbFallback && process.env.POSTGRES_DSN) {
  analysisDbClient = new pg.Client(postgresClientConfig(process.env.POSTGRES_DSN || ""));
  await analysisDbClient.connect();
}

const autonomousEvents = readAutonomousEvents();
const workflowEvents = await readWorkflowEvents();
const stageEvents = workflowEvents
  .filter((event) => [
    "autonomous_loop.forward_selection",
    "autonomous_loop.condition_forward_test",
    "autonomous_loop.final_reoptimization"
  ].includes(event.state))
  .filter((event) => event.status === "completed" || event.status === "failed")
  .sort(eventSort);

const optimizerEvents = autonomousEvents
  .filter((event) => [
    "condition.mt5_optimizer_completed",
    "condition.final_mt5_optimizer_completed"
  ].includes(event.event))
  .filter((event) => event.best_run_id)
  .filter((event) => !conditionFilter || event.condition_id === conditionFilter)
  .filter((event) => !strategyFilter || event.strategy_id === strategyFilter)
  .sort(eventSort);

const impacts = [];
const skipped = [];

for (const event of optimizerEvents) {
  const analysis = await analyzeOptimizerEvent(event);
  if (analysis.impact) {
    impacts.push(analysis.impact);
  } else if (analysis.skipped) {
    skipped.push(analysis.skipped);
  }
}

const historicalRequeueCandidates = await annotateRequeueCandidates(buildRequeueCandidates(impacts));
const requeueCandidates = historicalRequeueCandidates.filter((candidate) => candidate.pending_action !== false);
const ineligibleRequeueCandidates = historicalRequeueCandidates.filter((candidate) => candidate.requeue_state === "identity_mismatch");
const restoredRequeueCandidates = historicalRequeueCandidates.filter((candidate) => (
  candidate.pending_action === false && candidate.requeue_state !== "identity_mismatch"
));
const report = {
  generated_at: new Date().toISOString(),
  apply,
  filters: {
    strategy_id: strategyFilter,
    condition_id: conditionFilter,
    include_forward_selection: includeForwardSelection
  },
  summary: {
    optimizer_events_with_selected_rows: optimizerEvents.length,
    verified_impacted_events: impacts.length,
    skipped_events: skipped.length,
    skipped_missing_artifacts: skipped.filter((item) => item.reason === "missing_optimization_rows").length,
    historical_requeue_candidate_count: historicalRequeueCandidates.length,
    requeue_candidate_count: requeueCandidates.length,
    restored_requeue_candidate_count: restoredRequeueCandidates.length,
    ineligible_requeue_candidate_count: ineligibleRequeueCandidates.length,
    auto_apply_candidate_count: requeueCandidates.filter((item) => item.auto_apply_eligible).length,
    manual_review_candidate_count: historicalRequeueCandidates.filter((item) => item.requires_manual_review).length,
    requeue_candidates_by_target: countBy(requeueCandidates, "target_status"),
    requeue_candidates_by_priority: countBy(requeueCandidates, "priority"),
    impacted_events_by_stage: countBy(impacts, (item) => item.downstream_stage || "none")
  },
  requeue_candidates: requeueCandidates,
  restored_requeue_candidates: restoredRequeueCandidates,
  ineligible_requeue_candidates: ineligibleRequeueCandidates,
  historical_requeue_candidates: historicalRequeueCandidates,
  impacted_events: impacts,
  skipped_events: skipped
};

if (analysisDbClient) {
  await analysisDbClient.end();
  analysisDbClient = null;
}

if (apply) {
  report.apply_result = await applyRequeuePlan(requeueCandidates);
}

const reportPath = reportPathArg
  ? resolve(workspaceRoot, reportPathArg)
  : join(localWorkRoot, "operator_summaries", `optimizer_parameter_mapping_audit_${stamp()}.json`);
if (!noWrite) {
  mkdirSync(dirname(reportPath), { recursive: true });
  writeFileSync(reportPath, JSON.stringify(report, null, 2));
  report.report_path = reportPath;
}

console.log(JSON.stringify({
  report_path: noWrite ? null : reportPath,
  apply,
  summary: report.summary,
  apply_result: report.apply_result || null,
  top_requeue_candidates: requeueCandidates.slice(0, 20).map((item) => ({
    condition_id: item.condition_id,
    strategy_id: item.strategy_id,
    variant_id: item.variant_id,
    asset: item.asset,
    timeframe: item.timeframe,
    target_status: item.target_status,
    priority: item.priority,
    auto_apply_eligible: item.auto_apply_eligible,
    requires_manual_review: item.requires_manual_review || false,
    current_status: item.current_status || null,
    requeue_state: item.requeue_state || null,
    reason: item.reason
  }))
}, null, 2));

async function analyzeOptimizerEvent(event) {
  const rowsPath = join(localWorkRoot, "optimization_reports", event.run_id, "optimization_rows.json");
  const selectedIndex = optimizerRowIndex(event.best_run_id);
  let selectedRow = null;
  let rowSource = "local_optimization_rows";
  if (!existsSync(rowsPath)) {
    const dbRow = await selectedOptimizationRowFromDb(event, selectedIndex);
    if (!dbRow) {
      return {
        skipped: optimizerEventSummary(event, {
          reason: analysisDbClient ? "missing_optimization_rows_and_db_row" : "missing_optimization_rows",
          rows_path: rowsPath
        })
      };
    }
    selectedRow = dbRow;
    rowSource = "db_optimization_result";
  } else {
    const rows = readJson(rowsPath, []);
    selectedRow = Number.isInteger(selectedIndex) ? rows[selectedIndex] : null;
  }

  if (!selectedRow) {
    return {
      skipped: optimizerEventSummary(event, {
        reason: "selected_row_not_found",
        rows_path: rowsPath,
        selected_index: selectedIndex
      })
    };
  }

  const context = optimizerContext(event);
  if (!context.parameters.length) {
    return {
      skipped: optimizerEventSummary(event, {
        reason: "no_parameter_surface",
        rows_path: rowsPath,
        source_path: context.source_path
      })
    };
  }

  const correctedParameters = { ...context.defaults };
  const mappedRowParams = {};
  const droppedChanges = [];
  const ignoredRowParams = [];

  for (const [rawName, rawValue] of Object.entries(selectedRow.params || {})) {
    const canonicalName = canonicalOptimizationParameterName(rawName, context.parameters);
    if (!canonicalName) {
      ignoredRowParams.push(rawName);
      continue;
    }
    const parameter = context.parameters.find((item) => item.name === canonicalName);
    const parsedValue = parseMqlInputValue(parameter?.type || "double", String(rawValue));
    mappedRowParams[canonicalName] = parsedValue;
    correctedParameters[canonicalName] = parsedValue;
    if (rawName !== canonicalName && !sameValue(parsedValue, context.defaults[canonicalName])) {
      droppedChanges.push({
        raw_name: rawName,
        canonical_name: canonicalName,
        selected_value: parsedValue,
        old_runner_value: context.defaults[canonicalName]
      });
    }
  }

  if (!droppedChanges.length) return {};

  const downstreamEvents = downstreamFor(event);
  const downstream = summarizeDownstream(downstreamEvents);
  return {
    impact: optimizerEventSummary(event, {
      source_path: context.source_path,
      rows_path: existsSync(rowsPath) ? rowsPath : null,
      row_source: rowSource,
      test_spec_path: context.test_spec_path,
      optimizer_row_number: selectedIndex + 1,
      optimizer_metric_pass: selectedRow.metrics?.pass ?? null,
      optimizer_metrics: selectedRow.metrics || {},
      dropped_changes: droppedChanges,
      corrected_parameters: correctedParameters,
      mapped_row_parameters: mappedRowParams,
      ignored_row_params: ignoredRowParams,
      downstream_events: downstreamEvents.map(compactStageEvent),
      downstream_stage: downstream.stage,
      downstream_outcome: downstream.outcome,
      downstream_reason: downstream.reason,
      recommended_target_status: event.event === "condition.mt5_optimizer_completed" ? "optimized_passed" : "forward_passed",
      recommended_requeue_reason: requeueReason(event, downstream)
    })
  };
}

async function selectedOptimizationRowFromDb(event, selectedIndex) {
  if (!analysisDbClient || !Number.isInteger(selectedIndex)) return null;
  const result = await analysisDbClient.query(
    `
      SELECT params_json, metrics_json
      FROM optimization_result
      WHERE run_id = $1
        AND rank = $2
      LIMIT 1
    `,
    [event.run_id, selectedIndex + 1]
  );
  const row = result.rows[0];
  if (!row) return null;
  return {
    params: row.params_json || {},
    metrics: row.metrics_json || {}
  };
}

function optimizerContext(event) {
  const sourcePath = join(localWorkRoot, "strategies", event.strategy_id, event.variant_id, "source.mq5");
  const source = existsSync(sourcePath) ? readFileSync(sourcePath, "utf8") : "";
  const sourceInputs = extractMqlInputs(source);
  const testSpecPath = join(localWorkRoot, "runs", event.run_id, "test_spec.json");
  const testSpec = readJson(testSpecPath, {});
  const specInputs = Array.isArray(testSpec.expert_parameters)
    ? testSpec.expert_parameters.map((item) => ({
        name: item.name,
        type: sourceInputs.find((input) => input.name === item.name)?.type || inferMqlType(item.value),
        raw_value: String(item.value),
        value: parseMqlInputValue(sourceInputs.find((input) => input.name === item.name)?.type || inferMqlType(item.value), String(item.value))
      }))
    : [];
  const byName = new Map();
  for (const input of [...sourceInputs, ...specInputs]) {
    if (input?.name && !byName.has(input.name)) byName.set(input.name, input);
  }
  const parameters = [...byName.values()];
  const defaults = Object.fromEntries(parameters.map((input) => [input.name, input.value]));
  for (const input of specInputs) {
    defaults[input.name] = input.value;
  }
  return {
    source_path: sourcePath,
    test_spec_path: testSpecPath,
    parameters,
    defaults
  };
}

function downstreamFor(optimizerEvent) {
  const threshold = Number(optimizerEvent.__time || 0) - 120000;
  return stageEvents
    .filter((event) => event.__time >= threshold)
    .filter((event) => event.strategy_id === optimizerEvent.strategy_id)
    .filter((event) => !optimizerEvent.variant_id || !event.variant_id || event.variant_id === optimizerEvent.variant_id)
    .filter((event) => event.payload?.condition_id === optimizerEvent.condition_id)
    .sort(eventSort);
}

function summarizeDownstream(events) {
  if (!events.length) return { stage: null, outcome: null, reason: null };
  const rank = {
    "autonomous_loop.forward_selection": 1,
    "autonomous_loop.condition_forward_test": 2,
    "autonomous_loop.final_reoptimization": 3
  };
  const selected = [...events].sort((left, right) =>
    (rank[right.state] || 0) - (rank[left.state] || 0) ||
    Number(right.__time || 0) - Number(left.__time || 0)
  )[0];
  return {
    stage: selected.state,
    outcome: selected.payload?.outcome || selected.status || null,
    reason: selected.payload?.reason || selected.payload?.message || null
  };
}

function buildRequeueCandidates(impactEvents) {
  const groups = new Map();
  for (const impact of impactEvents) {
    const key = impact.condition_id;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(impact);
  }

  const candidates = [];
  for (const group of groups.values()) {
    const ordered = [...group].sort(eventSort);
    const initialImpacts = ordered.filter((item) => item.event === "condition.mt5_optimizer_completed");
    const finalImpacts = ordered.filter((item) => item.event === "condition.final_mt5_optimizer_completed");
    const primary = initialImpacts.at(-1) || finalImpacts.at(-1) || ordered.at(-1);
    const advanced = highestImpactStage(ordered);
    const targetStatus = initialImpacts.length ? "optimized_passed" : "forward_passed";
    const priority = requeuePriority(advanced);
    const reachedReview = advanced.stage === "autonomous_loop.final_reoptimization" && advanced.outcome === "stored_for_review";
    const autoApplyEligible = !reachedReview && (priority !== "review" || (includeForwardSelection && advanced.stage === "autonomous_loop.forward_selection"));

    candidates.push({
      condition_id: primary.condition_id,
      strategy_id: primary.strategy_id,
      variant_id: primary.variant_id,
      asset: primary.asset,
      timeframe: primary.timeframe,
      target_status: targetStatus,
      priority,
      auto_apply_eligible: autoApplyEligible,
      requires_manual_review: reachedReview,
      reason: requeueReason(primary, advanced),
      corrected_optimized_parameters: targetStatus === "optimized_passed" ? primary.corrected_parameters : null,
      selected_optimizer_run_id: primary.run_id,
      selected_optimizer_best_run_id: primary.best_run_id,
      selected_optimizer_metrics: primary.optimizer_metrics,
      impacted_event_count: ordered.length,
      impacted_events: ordered.map((item) => ({
        event: item.event,
        at: item.at,
        run_id: item.run_id,
        best_run_id: item.best_run_id,
        downstream_stage: item.downstream_stage,
        downstream_outcome: item.downstream_outcome,
        downstream_reason: item.downstream_reason,
        dropped_changes: item.dropped_changes
      }))
    });
  }

  return candidates
    .sort((left, right) =>
      priorityRank(right.priority) - priorityRank(left.priority) ||
      String(left.strategy_id).localeCompare(String(right.strategy_id)) ||
      String(left.condition_id).localeCompare(String(right.condition_id))
    );
}

async function annotateRequeueCandidates(candidates) {
  if (!analysisDbClient || !candidates.length) {
    return candidates.map((candidate) => ({
      ...candidate,
      pending_action: true,
      requeue_state: "not_checked"
    }));
  }
  const annotated = [];
  for (const candidate of candidates) {
    const current = await analysisDbClient.query(
      "SELECT condition_id, strategy_id, variant_id, status FROM strategy_condition WHERE condition_id = $1",
      [candidate.condition_id]
    );
    const row = current.rows[0] || null;
    const previousRequeue = await analysisDbClient.query(
      `
        SELECT count(*)::int AS count
        FROM workflow_event
        WHERE state = 'maintenance.optimizer_parameter_mapping_requeue'
          AND payload_json->>'condition_id' = $1
          AND payload_json->>'new_status' = $2
      `,
      [candidate.condition_id, candidate.target_status]
    );
    const previousRequeueCount = Number(previousRequeue.rows[0]?.count || 0);
    const atOrBeyondTarget = conditionStatusAtOrBeyond(row?.status, candidate.target_status);
    const identityMismatch = Boolean(row && (row.strategy_id !== candidate.strategy_id || row.variant_id !== candidate.variant_id));
    const alreadyRestored = previousRequeueCount > 0 && atOrBeyondTarget;
    const alreadyProcessed = previousRequeueCount > 0;
    annotated.push({
      ...candidate,
      current_status: row?.status || null,
      current_strategy_id: row?.strategy_id || null,
      current_variant_id: row?.variant_id || null,
      previous_requeue_count: previousRequeueCount,
      pending_action: !(alreadyProcessed || identityMismatch),
      requeue_state: identityMismatch
        ? "identity_mismatch"
        : alreadyRestored
        ? row.status === candidate.target_status
          ? "already_requeued"
          : "already_requeued_advanced"
        : alreadyProcessed
          ? "already_requeued_processed"
        : row
          ? "pending"
          : "condition_not_found"
    });
  }
  return annotated;
}

function highestImpactStage(impacts) {
  const rank = {
    "autonomous_loop.forward_selection": 1,
    "autonomous_loop.condition_forward_test": 2,
    "autonomous_loop.final_reoptimization": 3
  };
  const selected = [...impacts].sort((left, right) =>
    (rank[right.downstream_stage] || 0) - (rank[left.downstream_stage] || 0) ||
    Number(right.__time || 0) - Number(left.__time || 0)
  )[0];
  return {
    stage: selected?.downstream_stage || null,
    outcome: selected?.downstream_outcome || null,
    reason: selected?.downstream_reason || null
  };
}

function requeuePriority(downstream) {
  if (downstream.stage === "autonomous_loop.final_reoptimization" && downstream.outcome === "stored_for_review") return "critical";
  if (downstream.stage === "autonomous_loop.final_reoptimization") return "high";
  if (downstream.stage === "autonomous_loop.condition_forward_test") return "high";
  if (downstream.stage === "autonomous_loop.forward_selection") return "review";
  return "medium";
}

function priorityRank(priority) {
  return { critical: 4, high: 3, medium: 2, review: 1 }[priority] || 0;
}

function requeueReason(optimizerEvent, downstream) {
  const stage = downstream?.stage || "no downstream terminal stage";
  const outcome = downstream?.outcome ? `/${downstream.outcome}` : "";
  const parameterStage = optimizerEvent.event === "condition.mt5_optimizer_completed"
    ? "initial optimization"
    : "final MT5 re-optimization";
  return `Requeue because ${parameterStage} selected non-default MT5 row parameters that the old exact-name mapper would have dropped before ${stage}${outcome}.`;
}

async function applyRequeuePlan(candidates) {
  const actionable = candidates.filter((candidate) => candidate.auto_apply_eligible);
  const result = { attempted: actionable.length, updated: [], skipped: [] };
  if (!actionable.length) return result;

  const client = new pg.Client(postgresClientConfig(process.env.POSTGRES_DSN || ""));
  await client.connect();
  try {
    await client.query("BEGIN");
    for (const candidate of actionable) {
      const current = await client.query(
        "SELECT sc.condition_id, sc.strategy_id, sc.variant_id, sc.status, s.current_status FROM strategy_condition sc JOIN strategy s ON s.strategy_id = sc.strategy_id WHERE sc.condition_id = $1 FOR UPDATE OF sc, s",
        [candidate.condition_id]
      );
      if (!current.rowCount) {
        result.skipped.push({ ...candidateKey(candidate), reason: "condition_not_found" });
        continue;
      }
      const row = current.rows[0];
      if (["active", "standby", "watchlist", "retired"].includes(row.current_status)
        || (candidate.current_status && row.status !== candidate.current_status)) {
        result.skipped.push({ ...candidateKey(candidate), reason: "protected_or_changed_live_state", current_status: row.status });
        continue;
      }
      if (row.strategy_id !== candidate.strategy_id || row.variant_id !== candidate.variant_id) {
        result.skipped.push({
          ...candidateKey(candidate),
          reason: "current_condition_identity_mismatch",
          current_strategy_id: row.strategy_id,
          current_variant_id: row.variant_id,
          current_status: row.status
        });
        continue;
      }
      const previousRequeue = await client.query(
        `
          SELECT 1
          FROM workflow_event
          WHERE state = 'maintenance.optimizer_parameter_mapping_requeue'
            AND payload_json->>'condition_id' = $1
            AND payload_json->>'new_status' = $2
          LIMIT 1
        `,
        [candidate.condition_id, candidate.target_status]
      );
      if (previousRequeue.rowCount) {
        result.skipped.push({
          ...candidateKey(candidate),
          reason: conditionStatusAtOrBeyond(row.status, candidate.target_status)
            ? row.status === candidate.target_status ? "already_requeued" : "already_requeued_advanced"
            : "already_requeued_processed",
          current_status: row.status
        });
        continue;
      }
      if (candidate.target_status === "optimized_passed") {
        await client.query(
          `
            UPDATE strategy_condition
            SET
              status = 'optimized_passed',
              optimized_parameters_json = $2::jsonb,
              parameter_trait_curves_json = '{}'::jsonb,
              in_sample_metrics_json = $3::jsonb,
              in_sample_profit_factor = $4,
              in_sample_trade_count = $5,
              in_sample_robust_factor = $6,
              in_sample_traits_json = jsonb_build_object(
                'maintenance_requeue', 'optimizer_parameter_mapping',
                'selected_parameters', $2::jsonb,
                'selected_optimizer_run_id', $7::text,
                'selected_optimizer_best_run_id', $8::text
              ),
              final_parameters_json = '{}'::jsonb,
              forward_metrics_json = '{}'::jsonb,
              forward_profit_factor = NULL,
              forward_trade_count = NULL,
              forward_robust_factor = NULL,
              forward_traits_json = '{}'::jsonb,
              final_reoptimization_metrics_json = '{}'::jsonb,
              final_reoptimization_search_plan_json = '{}'::jsonb,
              final_reoptimization_trait_curves_json = '{}'::jsonb,
              final_mq5_cos_uri = NULL,
              final_mq5_sha256 = NULL,
              final_file_name = NULL,
              updated_at = now()
            WHERE condition_id = $1
          `,
          [
            candidate.condition_id,
            JSON.stringify(candidate.corrected_optimized_parameters || {}),
            JSON.stringify(candidate.selected_optimizer_metrics || {}),
            numericOrNull(candidate.selected_optimizer_metrics?.profit_factor),
            integerOrNull(candidate.selected_optimizer_metrics?.trade_count || candidate.selected_optimizer_metrics?.total_trades),
            numericOrNull(candidate.selected_optimizer_metrics?.robust_factor),
            candidate.selected_optimizer_run_id,
            candidate.selected_optimizer_best_run_id
          ]
        );
      } else {
        await client.query(
          `
            UPDATE strategy_condition
            SET
              status = 'forward_passed',
              final_parameters_json = '{}'::jsonb,
              final_reoptimization_metrics_json = '{}'::jsonb,
              final_reoptimization_search_plan_json = '{}'::jsonb,
              final_reoptimization_trait_curves_json = '{}'::jsonb,
              final_mq5_cos_uri = NULL,
              final_mq5_sha256 = NULL,
              final_file_name = NULL,
              updated_at = now()
            WHERE condition_id = $1
          `,
          [candidate.condition_id]
        );
      }
      await insertWorkflowEvent(client, candidate, row.status);
      result.updated.push({ ...candidateKey(candidate), old_status: row.status, new_status: candidate.target_status });
    }
    await reconcileStrategyStatuses(client);
    await client.query("COMMIT");
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    await client.end();
  }
  return result;
}

async function insertWorkflowEvent(client, candidate, oldStatus) {
  await client.query(
    `
      INSERT INTO workflow_event (event_id, strategy_id, variant_id, state, status, payload_json)
      VALUES ($1, $2, $3, 'maintenance.optimizer_parameter_mapping_requeue', 'completed', $4::jsonb)
      ON CONFLICT (event_id) DO NOTHING
    `,
    [
      idFromParts("event", [
        "optimizer_parameter_mapping_requeue",
        candidate.condition_id,
        candidate.target_status,
        Date.now()
      ]),
      candidate.strategy_id,
      candidate.variant_id,
      JSON.stringify({
        condition_id: candidate.condition_id,
        asset: candidate.asset,
        timeframe: candidate.timeframe,
        old_status: oldStatus,
        new_status: candidate.target_status,
        reason: candidate.reason,
        selected_optimizer_run_id: candidate.selected_optimizer_run_id,
        selected_optimizer_best_run_id: candidate.selected_optimizer_best_run_id,
        impacted_event_count: candidate.impacted_event_count
      })
    ]
  );
}

async function reconcileStrategyStatuses(client) {
  const result = await client.query(`
    SELECT
      s.strategy_id,
      s.current_status,
      COALESCE(array_agg(sc.status ORDER BY sc.created_at, sc.condition_id)
        FILTER (WHERE sc.condition_id IS NOT NULL), ARRAY[]::text[]) AS condition_statuses
    FROM strategy s
    LEFT JOIN strategy_condition sc ON sc.strategy_id = s.strategy_id
    GROUP BY s.strategy_id, s.current_status
  `);
  for (const row of result.rows) {
    const next = desiredLifecycleStatus(row.current_status, row.condition_statuses || []);
    if (next === row.current_status) continue;
    await client.query("UPDATE strategy SET current_status = $2, updated_at = now() WHERE strategy_id = $1", [row.strategy_id, next]);
    await client.query(
      `
        INSERT INTO strategy_status_history (status_event_id, strategy_id, old_status, new_status, reason)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (status_event_id) DO NOTHING
      `,
      [
        idFromParts("status", ["optimizer_parameter_mapping_requeue", row.strategy_id, row.current_status, next, Date.now()]),
        row.strategy_id,
        row.current_status,
        next,
        "Lifecycle reconciled after optimizer parameter mapping requeue."
      ]
    );
  }
}

function optimizerEventSummary(event, extra = {}) {
  const runParts = assetTimeframeFromRunId(event.run_id);
  return {
    event: event.event,
    at: event.at,
    source_file: event.__file || null,
    source_line: event.__line || null,
    condition_id: event.condition_id,
    strategy_id: event.strategy_id,
    variant_id: event.variant_id,
    asset: runParts.asset,
    timeframe: runParts.timeframe,
    run_id: event.run_id,
    best_run_id: event.best_run_id,
    row_count: event.row_count ?? null,
    __time: event.__time,
    ...extra
  };
}

function compactStageEvent(event) {
  return {
    state: event.state,
    status: event.status,
    created_at: event.created_at || event.at || null,
    variant_id: event.variant_id || null,
    outcome: event.payload?.outcome || null,
    reason: event.payload?.reason || event.payload?.message || null
  };
}

function readAutonomousEvents() {
  const logDir = join(localWorkRoot, "logs", "autonomous_loop");
  if (!existsSync(logDir)) return [];
  const events = [];
  for (const file of readdirSync(logDir).filter((name) => name.endsWith(".jsonl")).sort()) {
    const path = join(logDir, file);
    const lines = readFileSync(path, "utf8").split(/\r?\n/);
    lines.forEach((line, index) => {
      if (!line.trim()) return;
      const event = parseJsonLine(line, path, index + 1);
      if (!event) return;
      events.push({
        ...event,
        __file: path,
        __line: index + 1,
        __time: Date.parse(event.at || "")
      });
    });
  }
  return events;
}

async function readWorkflowEvents() {
  const path = join(localWorkRoot, "workflow_events.jsonl");
  if (!existsSync(path)) return [];
  const events = [];
  const lines = createInterface({ input: createReadStream(path), crlfDelay: Infinity });
  let lineNumber = 0;
  for await (const line of lines) {
      lineNumber++;
      if (!line.trim()) continue;
      const event = parseJsonLine(line, path, lineNumber);
      if (!event || !["autonomous_loop.forward_selection", "autonomous_loop.condition_forward_test", "autonomous_loop.final_reoptimization"].includes(event.state)) continue;
      events.push({
        ...event,
        payload: event.payload || event.payload_json || {},
        __file: path,
        __line: lineNumber,
        __time: Date.parse(event.created_at || event.at || "")
      });
  }
  return events;
}

function extractMqlInputs(source) {
  const inputs = [];
  const pattern = /\binput\s+(int|double|bool|string|long|uint|ulong)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^;]+);/g;
  let match;
  while ((match = pattern.exec(source || "")) !== null) {
    inputs.push({
      type: match[1],
      name: match[2],
      raw_value: match[3].trim(),
      value: parseMqlInputValue(match[1], match[3].trim())
    });
  }
  return inputs;
}

function parseMqlInputValue(type, rawValue) {
  if (type === "string") return String(rawValue).replace(/^"|"$/g, "");
  if (type === "bool") return /^(true|1)$/i.test(String(rawValue));
  const number = Number(String(rawValue).replace(/[^\d.+\-eE]/g, ""));
  return Number.isFinite(number) ? number : rawValue;
}

function inferMqlType(value) {
  if (typeof value === "boolean") return "bool";
  const number = Number(value);
  if (Number.isFinite(number)) return Number.isInteger(number) ? "int" : "double";
  return "string";
}

function optimizerRowIndex(bestRunId) {
  const match = String(bestRunId || "").match(/_pass_(\d+)$/);
  if (!match) return null;
  return Number(match[1]) - 1;
}

function assetTimeframeFromRunId(runId) {
  const match = String(runId || "").match(/^(?:optmt5|finaloptmt5)_(STRAT-\d+-[A-Z0-9]+)_(.+)_([A-Z0-9]+)_\d+$/);
  return {
    asset: match?.[2] || null,
    timeframe: match?.[3] || null
  };
}

function parseJsonLine(line, path, lineNumber) {
  try {
    return JSON.parse(line);
  } catch (error) {
    return {
      parse_error: error.message,
      __file: path,
      __line: lineNumber
    };
  }
}

function readJson(path, fallback) {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return fallback;
  }
}

function sameValue(left, right) {
  const leftNumber = Number(left);
  const rightNumber = Number(right);
  if (Number.isFinite(leftNumber) && Number.isFinite(rightNumber)) {
    return Math.abs(leftNumber - rightNumber) < 1e-9;
  }
  return String(left) === String(right);
}

function countBy(items, selector) {
  const out = {};
  for (const item of items) {
    const key = typeof selector === "function" ? selector(item) : item[selector];
    out[key || "unknown"] = (out[key || "unknown"] || 0) + 1;
  }
  return out;
}

function eventSort(left, right) {
  return Number(left.__time || 0) - Number(right.__time || 0) ||
    String(left.strategy_id || "").localeCompare(String(right.strategy_id || "")) ||
    String(left.condition_id || "").localeCompare(String(right.condition_id || "")) ||
    String(left.run_id || left.event_id || "").localeCompare(String(right.run_id || right.event_id || ""));
}

function candidateKey(candidate) {
  return {
    condition_id: candidate.condition_id,
    strategy_id: candidate.strategy_id,
    variant_id: candidate.variant_id,
    target_status: candidate.target_status
  };
}

function conditionStatusRank(status) {
  return {
    rejected: 0,
    broad_candidate: 1,
    broad_approved: 2,
    optimized_passed: 3,
    forward_passed: 4,
    stored_for_review: 5
  }[String(status || "")] ?? -1;
}

function conditionStatusAtOrBeyond(currentStatus, targetStatus) {
  const currentRank = conditionStatusRank(currentStatus);
  const targetRank = conditionStatusRank(targetStatus);
  return currentRank >= 0 && targetRank >= 0 && currentRank >= targetRank;
}

function numericOrNull(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function integerOrNull(value) {
  const number = Number(value);
  return Number.isInteger(number) ? number : null;
}

function argValue(name) {
  const prefix = `${name}=`;
  return process.argv.find((arg) => arg.startsWith(prefix))?.slice(prefix.length) || null;
}

function stamp() {
  return `${new Date().toISOString().replace(/[-:]/g, "").replace(/\.\d{3}Z$/, "Z")}_${process.pid}`;
}

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const index = trimmed.indexOf("=");
    if (index <= 0) continue;
    const key = trimmed.slice(0, index).trim();
    let value = trimmed.slice(index + 1).trim();
    value = value.replace(/^['"]|['"]$/g, "");
    if (process.env[key] === undefined) process.env[key] = value;
  }
}

function postgresClientConfig(dsn) {
  if (dsn) {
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
  return {
    host: process.env.POSTGRES_HOST || "127.0.0.1",
    port: Number(process.env.POSTGRES_PORT || 5432),
    database: process.env.POSTGRES_DB || "tiro",
    user: process.env.POSTGRES_USER || "postgres",
    password: process.env.POSTGRES_PASSWORD || "",
    connectionTimeoutMillis: 10000
  };
}

function sslConfig(dsn) {
  return /sslmode=(require|verify-ca|verify-full)/i.test(dsn) || /ssl=true/i.test(dsn)
    ? { rejectUnauthorized: false }
    : undefined;
}

function normalizePostgresDsn(dsn) {
  const trimmed = String(dsn || "").trim();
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

function idFromParts(prefix, parts) {
  return `${prefix}_${parts.map(safeId).join("_")}`.slice(0, 180);
}

function safeId(value) {
  return String(value || "none").replace(/[^A-Za-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 48) || "none";
}
