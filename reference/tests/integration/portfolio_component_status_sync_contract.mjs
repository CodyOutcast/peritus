import { readFileSync, existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import assert from "node:assert/strict";
import vm from "node:vm";
import pg from "pg";
import { z } from "zod";
import { syncPortfolioComponentStrategyStatuses, syncPortfolioComponentStatusesForPortfolio } from "../../services/portfolio_component_status_sync.mjs";
import { lockPortfolioRebalanceMembership } from "../../services/portfolio_rebalance_ownership.mjs";
import { rejectOperatorStrategyConditions } from "../../services/operator_condition_rejection.mjs";

loadDotEnv(resolve(".env"));

if (!process.env.POSTGRES_DSN) {
  throw new Error("POSTGRES_DSN is required for portfolio component status sync contract test.");
}

const stamp = Date.now();
const ids = {
  portfolioA: `SMOKE_STATUS_SYNC_PORTFOLIO_A_${stamp}`,
  portfolioB: `SMOKE_STATUS_SYNC_PORTFOLIO_B_${stamp}`,
  rejectedPortfolio: `SMOKE_STATUS_SYNC_REJECTED_PORTFOLIO_${stamp}`,
  standbyOnPortfolio: `SMOKE_STATUS_SYNC_STANDBY_ON_${stamp}`,
  activeOffPortfolio: `SMOKE_STATUS_SYNC_ACTIVE_OFF_${stamp}`,
  activeOnOtherPortfolio: `SMOKE_STATUS_SYNC_ACTIVE_OTHER_${stamp}`,
  activeOnRejectedPortfolio: `SMOKE_STATUS_SYNC_ACTIVE_REJECTED_${stamp}`,
  underReviewOnPortfolio: `SMOKE_STATUS_SYNC_UNDER_REVIEW_${stamp}`,
  watchlistOnPortfolio: `SMOKE_STATUS_SYNC_WATCHLIST_${stamp}`,
  wrapperNoMembership: `SMOKE_STATUS_SYNC_WRAPPER_${stamp}`
};

const client = new pg.Client(postgresClientConfig());
await client.connect();
try {
  await client.query("BEGIN");
  await insertStrategy(client, ids.portfolioA, "portfolio_ea", "active");
  await insertStrategy(client, ids.portfolioB, "portfolio_ea", "active");
  await insertStrategy(client, ids.rejectedPortfolio, "portfolio_ea", "rejected");
  await insertStrategy(client, ids.wrapperNoMembership, "portfolio_ea", "active");
  await insertStrategy(client, ids.standbyOnPortfolio, "sync_component", "standby");
  await insertStrategy(client, ids.activeOffPortfolio, "sync_component", "active");
  await insertStrategy(client, ids.activeOnOtherPortfolio, "sync_component", "active");
  await insertStrategy(client, ids.activeOnRejectedPortfolio, "sync_component", "active");
  await insertStrategy(client, ids.underReviewOnPortfolio, "sync_component", "under_review");
  await insertStrategy(client, ids.watchlistOnPortfolio, "sync_component", "watchlist");

  await insertComponent(client, ids.portfolioA, ids.standbyOnPortfolio, 1);
  await insertComponent(client, ids.portfolioA, ids.underReviewOnPortfolio, 2);
  await insertComponent(client, ids.portfolioA, ids.watchlistOnPortfolio, 3);
  await insertComponent(client, ids.portfolioB, ids.activeOnOtherPortfolio, 1);
  await insertComponent(client, ids.rejectedPortfolio, ids.activeOnRejectedPortfolio, 1);

  const result = await syncPortfolioComponentStrategyStatuses(client, {
    strategyIds: [
      ids.standbyOnPortfolio,
      ids.activeOffPortfolio,
      ids.activeOnOtherPortfolio,
      ids.activeOnRejectedPortfolio,
      ids.underReviewOnPortfolio,
      ids.watchlistOnPortfolio,
      ids.wrapperNoMembership
    ],
    reason: "Smoke portfolio membership status sync.",
    source: "portfolio_component_status_sync_contract",
    approvedBy: "contract_test"
  });

  const statuses = await currentStatuses(client, Object.values(ids));
  assertStatus(statuses, ids.standbyOnPortfolio, "active");
  assertStatus(statuses, ids.activeOffPortfolio, "standby");
  assertStatus(statuses, ids.activeOnOtherPortfolio, "active");
  assertStatus(statuses, ids.activeOnRejectedPortfolio, "standby");
  assertStatus(statuses, ids.underReviewOnPortfolio, "under_review");
  assertStatus(statuses, ids.watchlistOnPortfolio, "watchlist");
  assertStatus(statuses, ids.wrapperNoMembership, "active");

  if (result.changed_count !== 3) {
    throw new Error(`Expected exactly 3 status changes, received ${result.changed_count}: ${JSON.stringify(result)}`);
  }
  const history = await client.query(
    `
      SELECT strategy_id, old_status, new_status, reason, approved_by
      FROM strategy_status_history
      WHERE strategy_id = ANY($1::text[])
      ORDER BY strategy_id
    `,
    [[ids.standbyOnPortfolio, ids.activeOffPortfolio, ids.activeOnRejectedPortfolio]]
  );
  if (history.rowCount !== 3 || history.rows.some((row) => row.reason !== "Smoke portfolio membership status sync." || row.approved_by !== "contract_test")) {
    throw new Error(`Status history was not recorded correctly: ${JSON.stringify(history.rows)}`);
  }

  await checkPortfolioStatusDecisions(client);
  await checkExplicitActivationScope(client);

  // A result-only repair is still a completed sync even if its parent was correct.
  await client.query(`INSERT INTO strategy_condition
    (condition_id,strategy_id,variant_id,asset,timeframe,status,result_status,result_selected)
    VALUES($1,$2,$3,'EURUSD','M15','stored_for_review','active',true)`,
  [`${ids.activeOffPortfolio}_result`, ids.activeOffPortfolio, `${ids.activeOffPortfolio}_V1`]);
  const resultOnly = await syncPortfolioComponentStrategyStatuses(client, { strategyIds: [ids.activeOffPortfolio] });
  assert.equal(resultOnly.changed_count, 0);
  assert.equal(resultOnly.result_changes.length, 1);
  const resultOnlyEvent = (await client.query("SELECT status,payload_json FROM workflow_event WHERE event_id=$1", [resultOnly.workflow_event_id])).rows[0];
  assert.equal(resultOnlyEvent.status, "completed");
  assert.equal(resultOnlyEvent.payload_json.result_changed_count, 1);
  assert.equal(resultOnlyEvent.payload_json.result_changes[0].new_status, "standby");

  // Permanent removal captures the affected IDs before cascading membership rows.
  const removedComponents = await client.query("SELECT component_strategy_id FROM portfolio_ea_component WHERE portfolio_strategy_id=$1", [ids.portfolioB]);
  await client.query("UPDATE strategy SET current_status='active' WHERE strategy_id=ANY($1::text[])", [[ids.portfolioB, ids.activeOnOtherPortfolio]]);
  await client.query("UPDATE strategy_condition SET result_status='active' WHERE strategy_id=$1 AND result_selected", [ids.activeOnOtherPortfolio]);
  await client.query("DELETE FROM strategy WHERE strategy_id=$1", [ids.portfolioB]);
  const deletedSync = await syncPortfolioComponentStrategyStatuses(client, { strategyIds: removedComponents.rows.map(row => row.component_strategy_id) });
  assert.equal(deletedSync.changed_count, 1);
  assert.equal(deletedSync.result_changes.length, 1);
  assertStatus(await currentStatuses(client, [ids.activeOnOtherPortfolio]), ids.activeOnOtherPortfolio, "standby");

  await client.query("ROLLBACK");
  console.log(JSON.stringify({
    ok: true,
    changed_count: result.changed_count,
    portfolio_status_decisions_checked: true,
    checked_strategy_count: Object.keys(statuses).length
  }, null, 2));
} catch (error) {
  await client.query("ROLLBACK").catch(() => {});
  throw error;
} finally {
  await client.end();
}

async function checkPortfolioStatusDecisions(db) {
  const server = readFileSync(resolve("services/management_api/server.mjs"), "utf8");
  const start = server.indexOf("async function operatorStrategyStatusDecision(");
  const end = server.indexOf("async function operatorResultStatusDecision(", start);
  assert.ok(start >= 0 && end > start);
  let failStatusSync = false;
  let eventSequence = 0;
  // Run the real handler inside the test's rollback-only transaction.
  const transactionClient = {
    async query(sql, params) {
      if (sql === "BEGIN") return db.query("SAVEPOINT operator_status_test");
      if (sql === "COMMIT") return db.query("RELEASE SAVEPOINT operator_status_test");
      if (sql === "ROLLBACK") {
        await db.query("ROLLBACK TO SAVEPOINT operator_status_test");
        return db.query("RELEASE SAVEPOINT operator_status_test");
      }
      return db.query(sql, params);
    },
    async end() {}
  };
  const decide = vm.runInNewContext(`${server.slice(start, end)}\noperatorStrategyStatusDecision`, {
    dbClient: async () => transactionClient,
    portfolioStatusTargets: ["candidate", "under_review", "standby", "active", "watchlist", "retired", "rejected"],
    validationError: (message) => new Error(message),
    controlConflict: (message) => new Error(message),
    lockPortfolioRebalanceMembership,
    rejectOperatorStrategyConditions,
    syncPortfolioComponentStatusesForPortfolio: async (...args) => {
      const result = await syncPortfolioComponentStatusesForPortfolio(...args);
      if (failStatusSync) throw new Error("Injected component sync failure");
      return result;
    },
    idFromParts: (prefix) => `${prefix}_status_decision_${stamp}_${++eventSequence}`,
    nowIso: () => new Date().toISOString(),
    jsonb: JSON.stringify,
    recomputePortfolioMonthlyReturnCorrelations: async () => ({}),
    normalizeIsoUtc: (value, fallback) => value ? new Date(value).toISOString() : fallback,
    markPortfolioReadinessSummaryStatusChange: () => ({ updated: true }),
    enqueuePortfolioEvidenceRefresh: () => ({ scheduled: true }),
    strategyStatusPolicy: () => ({}),
    sanitizeText: String
  });
  const changeStatus = (id, status) => decide(id, {
    new_status: status, reason: "Portfolio lifecycle regression check.", approved_by: "contract_test"
  }, {});
  const resultId = (id) => `${id}_result`;
  const selectedStatus = async (id) => (await db.query(
    "SELECT result_status FROM strategy_condition WHERE condition_id=$1", [resultId(id)]
  )).rows[0].result_status;

  // A second portfolio keeps a shared component active when the first leaves active.
  await insertComponent(db, ids.portfolioA, ids.activeOnOtherPortfolio, 4);
  for (const [id, status] of [
    [ids.standbyOnPortfolio, "active"], [ids.activeOnOtherPortfolio, "active"],
    [ids.underReviewOnPortfolio, "under_review"], [ids.watchlistOnPortfolio, "watchlist"]
  ]) {
    await db.query(`INSERT INTO strategy_condition
      (condition_id,strategy_id,variant_id,asset,timeframe,status,result_status,result_selected)
      VALUES($1,$2,$3,'EURUSD','M15','stored_for_review',$4,true)`,
    [resultId(id), id, `${id}_V1`, status]);
    await db.query("UPDATE portfolio_ea_component SET component_condition_id=$2 WHERE component_strategy_id=$1", [id, resultId(id)]);
  }
  await db.query(`INSERT INTO strategy_condition
    (condition_id,strategy_id,variant_id,asset,timeframe,status,result_status,result_selected)
    VALUES($1,$2,$3,'EURUSD','H1','stored_for_review','active',false)`,
  [`${ids.standbyOnPortfolio}_historical`, ids.standbyOnPortfolio, `${ids.standbyOnPortfolio}_V1`]);
  const stoppedId = `SMOKE_STATUS_SYNC_STOPPED_${stamp}`;
  await insertStrategy(db, stoppedId, "sync_component", "active");
  await db.query("UPDATE strategy SET research_stopped=true WHERE strategy_id=$1", [stoppedId]);
  await insertComponent(db, ids.portfolioA, stoppedId, 5);

  // Empty portfolios must not pass an empty scope to the global sync.
  await db.query("UPDATE strategy SET current_status='active' WHERE strategy_id=$1", [ids.activeOffPortfolio]);
  const empty = await changeStatus(ids.wrapperNoMembership, "rejected");
  assert.equal(empty.portfolio_status_sync, null);
  assertStatus(await currentStatuses(db, [ids.activeOffPortfolio]), ids.activeOffPortfolio, "active");
  await db.query("UPDATE strategy SET current_status='standby' WHERE strategy_id=$1", [ids.activeOffPortfolio]);

  for (const inactiveStatus of ["standby", "watchlist", "under_review", "candidate", "retired", "rejected"]) {
    if (inactiveStatus !== "standby") {
      await changeStatus(ids.portfolioA, "active");
      for (const id of [ids.underReviewOnPortfolio, ids.watchlistOnPortfolio]) {
        assert.equal(await selectedStatus(id), "active", "Explicit portfolio activation restores review/watchlist results.");
        assertStatus(await currentStatuses(db, [id]), id, "active");
      }
      // A later manual decision must survive deactivation/reconciliation.
      for (const [id, status] of [[ids.underReviewOnPortfolio, "under_review"], [ids.watchlistOnPortfolio, "watchlist"]]) {
        await db.query("UPDATE strategy SET current_status=$2 WHERE strategy_id=$1", [id, status]);
        await db.query("UPDATE strategy_condition SET result_status=$2 WHERE strategy_id=$1 AND result_selected", [id, status]);
      }
    }
    assert.equal(await selectedStatus(ids.standbyOnPortfolio), "active");
    const response = await changeStatus(ids.portfolioA, inactiveStatus);
    assert.equal(response.portfolio_status_sync.changed_count, 1);
    const statuses = await currentStatuses(db, [ids.standbyOnPortfolio, ids.activeOnOtherPortfolio, stoppedId]);
    assertStatus(statuses, ids.standbyOnPortfolio, "standby");
    assertStatus(statuses, ids.activeOnOtherPortfolio, "active");
    assertStatus(statuses, stoppedId, "active");
    assert.equal(await selectedStatus(ids.standbyOnPortfolio), "standby");
    assert.equal(await selectedStatus(ids.activeOnOtherPortfolio), "active");
    assert.equal(await selectedStatus(ids.underReviewOnPortfolio), "under_review");
    assert.equal(await selectedStatus(ids.watchlistOnPortfolio), "watchlist");
    const event = await db.query("SELECT payload_json FROM workflow_event WHERE event_id=$1", [response.workflow_event_id]);
    assert.equal(event.rows[0].payload_json.portfolio_status_sync.changed_count, 1);
  }
  const historical = await db.query("SELECT result_status FROM strategy_condition WHERE condition_id=$1", [`${ids.standbyOnPortfolio}_historical`]);
  assert.equal(historical.rows[0].result_status, "active");
  await changeStatus(ids.portfolioB, "rejected");
  assert.equal(await selectedStatus(ids.activeOnOtherPortfolio), "standby");
  assertStatus(await currentStatuses(db, [ids.activeOnOtherPortfolio]), ids.activeOnOtherPortfolio, "standby");

  // A sync failure must roll back the portfolio, asset results, and history together.
  const countBefore = (await db.query("SELECT count(*) FROM strategy_status_history WHERE strategy_id=$1", [ids.portfolioB])).rows[0].count;
  failStatusSync = true;
  await assert.rejects(changeStatus(ids.portfolioB, "active"), /Injected component sync failure/);
  assertStatus(await currentStatuses(db, [ids.portfolioB]), ids.portfolioB, "rejected");
  assert.equal(await selectedStatus(ids.activeOnOtherPortfolio), "standby");
  assert.equal((await db.query("SELECT count(*) FROM strategy_status_history WHERE strategy_id=$1", [ids.portfolioB])).rows[0].count, countBefore);

  const toolSource = readFileSync(resolve("openclaw/plugins/tiro-tools/server.mjs"), "utf8");
  const normalizedToolSource = toolSource.replace(/\r\n/g, "\n");
  const normalizedStart = normalizedToolSource.indexOf('registerTool(\n  "strategy.update_status",');
  const toolEnd = normalizedToolSource.indexOf("\nregisterTool(", normalizedStart + 1);
  assert.ok(normalizedStart >= 0 && toolEnd > normalizedStart);
  const transactionStart = toolSource.indexOf("async function withDbTransaction(");
  const transactionEnd = toolSource.indexOf("async function dbRowExists(", transactionStart);
  assert.ok(transactionStart >= 0 && transactionEnd > transactionStart);
  let updateStatusTool;
  const localHistory = [];
  const toolContext = {
    z, join, dirname, localWorkRoot: "unused",
    registerTool: (_name, _schema, handler) => { updateStatusTool = handler; },
    withDb: async (fn) => fn(transactionClient),
    lockPortfolioRebalanceMembership,
    syncPortfolioComponentStatusesForPortfolio: async (...args) => {
      const result = await syncPortfolioComponentStatusesForPortfolio(...args);
      if (failStatusSync) throw new Error("Injected tool sync failure");
      return result;
    },
    idFromParts: (prefix) => `${prefix}_status_tool_${stamp}_${++eventSequence}`,
    nowIso: () => new Date().toISOString(),
    dbWriteWorkflowEvent: async (client, event) => client.query(`INSERT INTO workflow_event
      (event_id,strategy_id,state,status,payload_json) VALUES($1,$2,$3,$4,$5::jsonb)`,
    [event.event_id,event.strategy_id,event.state,event.status,JSON.stringify(event.payload_json)]),
    recomputeMonthlyReturnCorrelations: async () => ({}),
    ensureDir() {},
    writeFileSync: (_path, data) => { localHistory.push(JSON.parse(data)); },
    localArtifact: (path) => path,
    ok: (data) => data
  };
  vm.runInNewContext(`${toolSource.slice(transactionStart, transactionEnd)}\n${normalizedToolSource.slice(normalizedStart, toolEnd)}`, toolContext);
  failStatusSync = false;
  const toolDecision = (status) => updateStatusTool({
    strategy_id: ids.portfolioA, new_status: status, reason: "Tool portfolio lifecycle regression check."
  });
  const toolActivated = await toolDecision("active");
  assert.equal(toolActivated.old_status, "rejected", "The tool must record the actual previous status even when it was not supplied.");
  assert.equal(toolActivated.db.portfolio_status_sync.changed_count, 4);
  assert.equal(await selectedStatus(ids.standbyOnPortfolio), "active");
  assert.equal(await selectedStatus(ids.underReviewOnPortfolio), "active");
  assert.equal(await selectedStatus(ids.watchlistOnPortfolio), "active");
  const toolRejected = await toolDecision("rejected");
  assert.equal(toolRejected.db.portfolio_status_sync.changed_count, 4);
  assert.equal(await selectedStatus(ids.standbyOnPortfolio), "standby");
  assert.equal(await selectedStatus(ids.activeOnOtherPortfolio), "standby");
  const localCountBefore = localHistory.length;
  failStatusSync = true;
  await assert.rejects(toolDecision("active"), /Injected tool sync failure/);
  assertStatus(await currentStatuses(db, [ids.portfolioA]), ids.portfolioA, "rejected");
  assert.equal(await selectedStatus(ids.standbyOnPortfolio), "standby");
  assert.equal(localHistory.length, localCountBefore, "Failed tool status changes must not append successful local history.");
}

async function checkExplicitActivationScope(db) {
  await db.query("SAVEPOINT activation_scope");
  try {
    const portfolioId = `SMOKE_ACTIVATION_PORTFOLIO_${stamp}`;
    const unrelatedPortfolioId = `${portfolioId}_other_portfolio`;
    await insertStrategy(db, portfolioId, "portfolio_ea", "active");
    await insertStrategy(db, unrelatedPortfolioId, "portfolio_ea", "active");
    const cases = [
      ["review", "under_review", true], ["watch", "watchlist", true],
      ["retired", "retired", false], ["rejected", "rejected", false], ["stopped", "watchlist", false],
      ["disabled", "watchlist", false], ["historical", "watchlist", false], ["other", "watchlist", false]
    ];
    for (const [index, [suffix, status]] of cases.entries()) {
      const id = `${portfolioId}_${suffix}`;
      await insertStrategy(db, id, "sync_component", status);
      await insertComponent(db, suffix === "other" ? unrelatedPortfolioId : portfolioId, id, index + 1);
      await db.query(`INSERT INTO strategy_condition
        (condition_id,strategy_id,variant_id,asset,timeframe,status,result_status,result_selected)
        VALUES($1,$2,$3,'EURUSD','M15','stored_for_review',$4,true)`, [id, id, `${id}_V1`, status]);
      await db.query("UPDATE portfolio_ea_component SET component_condition_id=$1 WHERE component_strategy_id=$1", [id]);
      if (suffix === "stopped") await db.query("UPDATE strategy SET research_stopped=true WHERE strategy_id=$1", [id]);
      if (suffix === "disabled") await db.query("UPDATE portfolio_ea_component SET enabled=false WHERE component_strategy_id=$1", [id]);
      if (suffix === "historical") {
        await db.query("INSERT INTO strategy_variant(variant_id,strategy_id,mq5_cos_uri,mq5_sha256) VALUES($1,$2,'cos://smoke/new','new')", [`${portfolioId}_V2`, portfolioId]);
        await db.query("UPDATE portfolio_ea_component SET portfolio_variant_id=$2 WHERE component_strategy_id=$1", [id, `${portfolioId}_V2`]);
      }
    }
    // Passing a broad strategy scope must not override decisions outside this portfolio.
    const scope = cases.map(([suffix]) => `${portfolioId}_${suffix}`);
    await syncPortfolioComponentStrategyStatuses(db, { strategyIds: scope });
    for (const [suffix, status] of cases) assertStatus(await currentStatuses(db, scope), `${portfolioId}_${suffix}`, status);
    await db.query("UPDATE strategy SET current_status='standby' WHERE strategy_id=$1", [portfolioId]);
    await syncPortfolioComponentStrategyStatuses(db, { strategyIds: scope, activatePortfolioStrategyId: portfolioId });
    for (const [suffix, status] of cases) assertStatus(await currentStatuses(db, scope), `${portfolioId}_${suffix}`, status);
    await db.query("UPDATE strategy SET current_status='active' WHERE strategy_id=$1", [portfolioId]);
    const activated = await syncPortfolioComponentStrategyStatuses(db, { strategyIds: scope, activatePortfolioStrategyId: portfolioId });
    assert.equal(activated.changed_count, 2);
    assert.equal(activated.result_changes.length, 2);
    for (const [suffix, status, promote] of cases) {
      const id = `${portfolioId}_${suffix}`;
      assertStatus(await currentStatuses(db, scope), id, promote ? "active" : status);
      assert.equal((await db.query("SELECT result_status FROM strategy_condition WHERE condition_id=$1", [id])).rows[0].result_status, promote ? "active" : status);
    }
  } finally {
    await db.query("ROLLBACK TO SAVEPOINT activation_scope");
    await db.query("RELEASE SAVEPOINT activation_scope");
  }
}

async function insertStrategy(db, strategyId, family, status) {
  const variantId = `${strategyId}_V1`;
  await db.query(
    `
      INSERT INTO strategy (
        strategy_id, current_variant_id, name, strategy_family, hypothesis, logic_summary,
        rule_summary, symbols, timeframes, current_status, updated_at
      )
      VALUES ($1, $2, $1, $3, 'smoke status sync fixture', 'smoke status sync fixture',
        'smoke status sync fixture', '["EURUSD"]'::jsonb, '["M15"]'::jsonb, $4, now())
    `,
    [strategyId, variantId, family, status]
  );
  await db.query(
    `
      INSERT INTO strategy_variant (
        variant_id, strategy_id, variant_name, strategy_name, strategy_family, intended_asset, intended_timeframe,
        mq5_cos_uri, mq5_sha256
      )
      VALUES ($1, $2, 'V1', $2, $3, 'EURUSD', 'M15', $4, $5)
    `,
    [variantId, strategyId, family, `cos://smoke/status-sync/${strategyId}.mq5`, `sha256-${strategyId}`]
  );
}

async function insertComponent(db, portfolioStrategyId, componentStrategyId, index) {
  await db.query(
    `
      INSERT INTO portfolio_ea_component (
        portfolio_component_id, portfolio_strategy_id, portfolio_variant_id,
        component_strategy_id, component_variant_id, display_order, slot_name,
        strategy_name, symbol, timeframe, risk_stop_fraction, strategy_comment, enabled, settings_json
      )
      VALUES ($1, $2, $3, $4, $5, $6, $7, $4, 'EURUSD', 'M15', 0.01, $4, true, '{}'::jsonb)
    `,
    [
      `SMOKE_STATUS_SYNC_COMPONENT_${portfolioStrategyId}_${componentStrategyId}_${index}`,
      portfolioStrategyId,
      `${portfolioStrategyId}_V1`,
      componentStrategyId,
      `${componentStrategyId}_V1`,
      index,
      `S${String(index).padStart(2, "0")}`
    ]
  );
}

async function currentStatuses(db, strategyIds) {
  const rows = await db.query(
    "SELECT strategy_id, current_status FROM strategy WHERE strategy_id = ANY($1::text[])",
    [strategyIds]
  );
  return Object.fromEntries(rows.rows.map((row) => [row.strategy_id, row.current_status]));
}

function assertStatus(statuses, strategyId, expected) {
  if (statuses[strategyId] !== expected) {
    throw new Error(`${strategyId} expected status ${expected}, received ${statuses[strategyId] || "missing"}`);
  }
}

function loadDotEnv(path) {
  if (!existsSync(path)) return;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const match = trimmed.match(/^([A-Za-z_][A-Za-z0-9_]*)=(.*)$/);
    if (!match || process.env[match[1]] !== undefined) continue;
    process.env[match[1]] = normalizeEnvValue(match[2]);
  }
}

function normalizeEnvValue(value) {
  const trimmed = value.trim();
  if ((trimmed.startsWith("\"") && trimmed.endsWith("\"")) || (trimmed.startsWith("'") && trimmed.endsWith("'"))) {
    return trimmed.slice(1, -1);
  }
  return trimmed;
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
