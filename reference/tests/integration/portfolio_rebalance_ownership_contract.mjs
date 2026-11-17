import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import pg from "pg";
import {
  assertPortfolioRebalanceOwnership,
  lockPortfolioRebalanceMembership,
  pendingPortfolioRebalanceReservationsSql
} from "../../services/portfolio_rebalance_ownership.mjs";

for (const line of readFileSync(".env", "utf8").split(/\r?\n/)) {
  const match = line.trim().match(/^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/);
  if (!match || process.env[match[1]] !== undefined) continue;
  const raw = match[2].trim();
  process.env[match[1]] = /^["']/.test(raw) && raw.endsWith(raw[0]) ? raw.slice(1, -1) : raw;
}
const dsn = process.env.POSTGRES_DSN;
let config;
if (/^postgres(?:ql)?:\/\//i.test(dsn)) config = { connectionString: dsn };
else {
  const values = Object.fromEntries(dsn.replace(/^pgsql:\/\/|^pgsql:|^postgres(?:ql)?:/i, "").split(";").map((part) => {
    const index = part.indexOf("=");
    return [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
  }));
  config = { host: values.host, port: Number(values.port) || 5432, database: values.dbname || values.database, user: values.user || values.username, password: values.password };
}
if (/sslmode=(require|verify-ca|verify-full)|ssl=true/i.test(dsn)) config.ssl = { rejectUnauthorized: false };
config.connectionTimeoutMillis = 10000;
config.statement_timeout = 10000;
const first = new pg.Client(config);
const second = new pg.Client(config);
const prefix = `SMOKE_OWNERSHIP_${Date.now()}`;
const schema = `tiro_ownership_contract_${Date.now()}`;
const owner = `${prefix}_OWNER`;
const consumer = `${prefix}_CONSUMER`;
const pendingId = `${prefix}_PENDING`;
const freeId = `${prefix}_FREE`;
const activeIds = Array.from({ length: 10 }, (_, index) => `${prefix}_ACTIVE_${index}`);
const eventId = `${prefix}_EVENT`;
await first.connect();
await second.connect();
try {
  // Both admissions must see committed fixtures, but the live worker must not.
  await first.query(`CREATE SCHEMA ${schema}`);
  await first.query(`SET search_path TO ${schema}`);
  await second.query(`SET search_path TO ${schema}`);
  for (const migration of ["001_initial_schema.sql", "005_portfolio_ea_strategy.sql", "016_independent_asset_results.sql"]) {
    await first.query(readFileSync(`db/migrations/${migration}`, "utf8"));
  }
  await first.query("BEGIN");
  await lockPortfolioRebalanceMembership(first);
  for (const id of [owner, consumer, pendingId, freeId, ...activeIds]) {
    const family = [owner, consumer].includes(id) ? "portfolio_ea" : "ownership_smoke";
    await first.query("INSERT INTO strategy(strategy_id,name,strategy_family,current_status) VALUES($1,$1,$2,'active')", [id, family]);
    await first.query("INSERT INTO strategy_variant(variant_id,strategy_id,mq5_cos_uri,mq5_sha256) VALUES($1,$2,'cos://smoke/ownership.mq5','smoke')", [`${id}_V1`, id]);
    await first.query("UPDATE strategy SET current_variant_id=$2 WHERE strategy_id=$1",[id,`${id}_V1`]);
    if (family!=="portfolio_ea") await first.query(`INSERT INTO strategy_condition
      (condition_id,strategy_id,variant_id,asset,timeframe,status,result_selected,result_status,final_mq5_cos_uri,final_mq5_sha256)
      VALUES($1,$2,$3,'EURUSD','M15','stored_for_review',true,'active','cos://smoke/ownership.mq5','smoke')`,[`${id}_C`,id,`${id}_V1`]);
  }
  for (const id of [pendingId, freeId]) {
    await first.query(`INSERT INTO weekly_metric_snapshot(weekly_snapshot_id,refresh_id,strategy_id,variant_id,lifecycle_status,full_window_robust_factor,recent_3m_profit_factor,recent_12m_profit_factor)
      VALUES($1,$1,$2,$3,'active',100000,1,1)`, [`${id}_WEEKLY`, id, `${id}_V1`]);
  }
  await first.query("UPDATE weekly_metric_snapshot SET condition_id=strategy_id||'_C' WHERE strategy_id=ANY($1::text[])",[[pendingId,freeId]]);
  for (const [index, id] of activeIds.entries()) {
    await first.query(`INSERT INTO portfolio_ea_component(portfolio_component_id,portfolio_strategy_id,portfolio_variant_id,component_strategy_id,component_variant_id,display_order,slot_name)
      VALUES($1,$2,$3,$4,$5,$6,$7)`, [`${prefix}_COMP_${index}`, owner, `${owner}_V1`, id, `${id}_V1`, index + 1, `S${index + 1}`]);
  }
  await first.query(`INSERT INTO workflow_event(event_id,strategy_id,state,status,payload_json)
    VALUES($1,$2,'portfolio_ea.rebalance','started',$3::jsonb)`, [eventId, owner, JSON.stringify({ action_id: `${prefix}_ACTION`, job_status: "queued", selection: { selected_strategy_ids: [pendingId] } })]);

  // A second admission waits until the first selection/reservation commits.
  await second.query("BEGIN");
  let acquired = false;
  const waiting = lockPortfolioRebalanceMembership(second).then(() => { acquired = true; });
  await new Promise((resolve) => setTimeout(resolve, 150));
  assert.equal(acquired, false, "Concurrent admission bypassed the shared lock");
  await first.query("COMMIT");
  await waiting;
  const reservations = await second.query(pendingPortfolioRebalanceReservationsSql, [consumer]);
  assert(reservations.rows.some((row) => row.strategy_id === pendingId), "Committed reservation was not visible to the next admission");
  const source = readFileSync("services/management_api/server.mjs", "utf8");
  const candidateSqlLiteral = source.match(/const portfolioRebalanceCandidatesSql = (`[\s\S]*?`);/);
  assert(candidateSqlLiteral, "Could not locate the production candidate query");
  const candidateSql = runInNewContext(candidateSqlLiteral[1], { pendingPortfolioRebalanceReservationsSql });
  const candidates = () => second.query(candidateSql, [consumer, 10, ["active", "standby"], "portfolio_ea", 0.8, ["BTCUSD"]]);
  const eligible = (await candidates()).rows;
  assert(eligible.some((row) => row.strategy_id === freeId), "Unreserved eligible candidate disappeared");
  assert(!eligible.some((row) => row.strategy_id === pendingId), "Production selection admitted a reserved strategy");
  await assert.rejects(assertPortfolioRebalanceOwnership(second, { portfolioStrategyId: consumer, strategyIds: [pendingId] }), /conflicts/);
  await assert.rejects(assertPortfolioRebalanceOwnership(second, { portfolioStrategyId: consumer, strategyIds: [activeIds[0]] }), /conflicts/);
  await assertPortfolioRebalanceOwnership(second, { portfolioStrategyId: owner, strategyIds: [pendingId, activeIds[0]] });
  // Explicit creates may share active assignments, but cannot steal reservations.
  await assertPortfolioRebalanceOwnership(second, { portfolioStrategyId: consumer, strategyIds: [activeIds[0]], includeActive: false });
  await assert.rejects(assertPortfolioRebalanceOwnership(second, { portfolioStrategyId: consumer, strategyIds: [pendingId], includeActive: false }), /conflicts/);
  await second.query("COMMIT");

  // A fresh connection can still see reservations; terminal durable states release
  // them even if the old file queue still says queued or in_progress.
  for (const [status, jobStatus] of [["failed", "failed"], ["skipped", "cancelled"], ["completed", "completed"]]) {
    await first.query("UPDATE workflow_event SET status=$2,payload_json=jsonb_set(payload_json,'{job_status}',to_jsonb($3::text)) WHERE event_id=$1", [eventId, status, jobStatus]);
    await assertPortfolioRebalanceOwnership(second, { portfolioStrategyId: consumer, strategyIds: [pendingId] });
    assert((await candidates()).rows.some((row) => row.strategy_id === pendingId), "Terminal job did not release the candidate for selection");
  }
  // Small and rejected portfolios retain the existing exclusion policy.
  await first.query("DELETE FROM portfolio_ea_component WHERE portfolio_strategy_id=$1 AND component_strategy_id=$2", [owner, activeIds[9]]);
  await assertPortfolioRebalanceOwnership(second, { portfolioStrategyId: consumer, strategyIds: [activeIds[0]] });
  await first.query("UPDATE strategy SET current_status='rejected' WHERE strategy_id=$1", [owner]);
  await first.query("UPDATE workflow_event SET status='started',payload_json=jsonb_set(payload_json,'{job_status}','\"queued\"'::jsonb) WHERE event_id=$1", [eventId]);
  await assertPortfolioRebalanceOwnership(second, { portfolioStrategyId: consumer, strategyIds: [pendingId] });
  console.log(JSON.stringify({ ok: true, concurrent_admission: true, pending_and_active_guards: true, terminal_release: true, existing_scope_preserved: true, private_schema: true }));
} finally {
  await first.query("ROLLBACK").catch(() => {});
  await second.query("ROLLBACK").catch(() => {});
  await first.query("SET statement_timeout = 120000");
  await first.query(`DROP SCHEMA IF EXISTS ${schema} CASCADE`);
  await first.end();
  await second.end();
}
