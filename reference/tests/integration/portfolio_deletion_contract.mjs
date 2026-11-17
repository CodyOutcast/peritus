import assert from "node:assert/strict";
import { timingSafeEqual } from "node:crypto";
import { createServer } from "node:http";
import { mkdtempSync, readFileSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import vm from "node:vm";
import pg from "pg";
import { deletePortfolio, assertPortfolioNotDeleted, activePortfolioDeletionActions } from "../../services/management_api/portfolio_deletion.mjs";

// Reuse the API's connection parsing without printing or copying credentials.
const source = readFileSync(resolve("services/management_api/server.mjs"), "utf8");
const env = { ...process.env };
for (const line of readFileSync(resolve(".env"), "utf8").split(/\r?\n/)) {
  const match = line.trim().match(/^([A-Za-z_][A-Za-z0-9_]*)=(.*)$/);
  if (match && env[match[1]] === undefined) env[match[1]] = match[2].trim().replace(/^(['"])(.*)\1$/, "$2");
}
assert.ok(env.POSTGRES_DSN, "POSTGRES_DSN is required");
const config = vm.runInNewContext(`${source.slice(source.indexOf("function sslConfig()"), source.indexOf("async function dbStatus()"))}\npostgresClientConfig()`, { process: { env } });
const db = new pg.Client(config);
const stamp = Date.now();
const id = name => `SMOKE_DELETE_${name}_${stamp}`;
const variant = name => `${id(name)}_V1`;
const condition = name => `${id(name)}_result`;
const body = { reason: "Portfolio deletion regression check.", approved_by: "contract_test" };
const queueDir = mkdtempSync(join(tmpdir(), "tiro-portfolio-deletion-"));
let http;
let failAudit = false;
// Keep all fixtures and all endpoint commits inside one outer rollback. The
// production function still exercises real PostgreSQL cascades and savepoints.
const client = { query: (sql, args) => {
  if (sql === "BEGIN") return db.query("SAVEPOINT deletion_call");
  if (sql === "COMMIT") return db.query("RELEASE SAVEPOINT deletion_call");
  if (sql === "ROLLBACK") return db.query("ROLLBACK TO SAVEPOINT deletion_call");
  if (failAudit && sql.includes("'operator.portfolio_deleted'" ) && sql.startsWith("INSERT")) throw new Error("Injected audit failure");
  return db.query(sql, args);
} };
const remove = (name, options) => deletePortfolio(client, id(name), body, options);
const exists = async name => (await db.query("SELECT 1 FROM strategy WHERE strategy_id=$1", [id(name)])).rowCount > 0;
const status = async name => (await db.query("SELECT current_status FROM strategy WHERE strategy_id=$1", [id(name)])).rows[0].current_status;
const resultStatus = async name => (await db.query("SELECT result_status FROM strategy_condition WHERE condition_id=$1", [condition(name)])).rows[0].result_status;
const expectError = (promise, code) => assert.rejects(promise, error => error.statusCode === code);

await db.connect();
try {
  await db.query("BEGIN");
  await db.query("SET LOCAL statement_timeout=15000");
  for (const name of ["mql5", "darwinex", "empty", "nested", "rollback", "work"]) await strategy(name, "portfolio_ea");
  for (const [name, current] of [["solo", "active"], ["shared", "active"], ["review", "watchlist"], ["stopped", "active"], ["unrelated", "active"], ["rollback_only", "active"]]) await strategy(name, "momentum", current);
  await db.query("UPDATE strategy SET research_stopped=true WHERE strategy_id=$1", [id("stopped")]);
  for (const name of ["solo", "shared", "review", "stopped"]) await component("mql5", name);
  await component("darwinex", "shared");
  await component("rollback", "rollback_only");

  // Missing/invalid input and misleading portfolio ID prefixes never authorize
  // individual deletion, even if the strategy has no dependencies.
  await expectError(deletePortfolio(client, id("solo"), body), 400);
  await expectError(deletePortfolio(client, id("empty"), {}), 400);
  await expectError(deletePortfolio(client, id("empty"), []), 400);
  await expectError(deletePortfolio(client, id("unknown"), body), 404);
  const spoof = `PORTFOLIO-${id("spoof")}`;
  await db.query("INSERT INTO strategy(strategy_id,name,strategy_family) VALUES($1,'Spoof','momentum')", [spoof]);
  await expectError(deletePortfolio(client, spoof, body), 400);

  // Another portfolio's membership is never silently cascaded away.
  await component("nested", "mql5");
  await expectError(remove("mql5"), 409);
  await db.query("DELETE FROM portfolio_ea_component WHERE portfolio_strategy_id=$1", [id("nested")]);
  await db.query("UPDATE strategy_variant SET parent_variant_id=$1 WHERE variant_id=$2", [variant("mql5"), variant("nested")]);
  await expectError(remove("mql5"), 409);
  await db.query("UPDATE strategy_variant SET parent_variant_id=NULL WHERE variant_id=$1", [variant("nested")]);

  // An outstanding durable rebalance or queue action blocks deletion.
  const eventId = `${id("pending")}_event`;
  await db.query(`INSERT INTO workflow_event(event_id,strategy_id,state,status,payload_json)
    VALUES($1,$2,'portfolio_ea.rebalance','started','{"action_id":"pending_delete_test","job_status":"queued"}')`, [eventId, id("work")]);
  await expectError(remove("work"), 409);
  await db.query("UPDATE workflow_event SET status='failed' WHERE event_id=$1", [eventId]);
  const actionPath = join(queueDir, "work.json");
  writeFileSync(actionPath, JSON.stringify({ id: "work_action", intent: "portfolio_evidence_refresh", status: "in_progress", payload: { strategy_id: id("work") } }));
  const activeActions = portfolio => activePortfolioDeletionActions(queueDir, portfolio);
  await expectError(remove("work", { activeActions }), 409);
  assert.ok(await exists("work"));
  writeFileSync(actionPath, JSON.stringify({ id: "work_action", status: "completed", strategy_id: id("work") }));
  await db.query(`INSERT INTO run(run_id,strategy_id,variant_id,run_type,symbol,timeframe,from_date,to_date,model,status)
    VALUES($1,$2,$3,'manual_fixture','EURUSD','H1','2025-01-01','2025-12-31','fixture','running')`, [id("work_run"), id("work"), variant("work")]);
  await expectError(remove("work", { activeActions }), 409);
  await db.query("UPDATE run SET status='completed' WHERE run_id=$1", [id("work_run")]);
  assert.equal((await remove("work", { activeActions })).deleted, true);

  // A failed audit insert rolls back cascades and component status changes.
  failAudit = true;
  await assert.rejects(remove("rollback"), /Injected audit failure/);
  failAudit = false;
  assert.ok(await exists("rollback"));
  assert.equal(await status("rollback_only"), "active");
  assert.equal(await resultStatus("rollback_only"), "active");
  await db.query("DELETE FROM portfolio_ea_component WHERE portfolio_strategy_id=$1", [id("rollback")]);

  // Seed owned evidence and a version chain to exercise actual FK rules.
  await db.query(`INSERT INTO strategy_variant(variant_id,strategy_id,parent_variant_id,mq5_cos_uri,mq5_sha256)
    VALUES($1,$2,$3,'fixture://version2','hash')`, [`${id("mql5")}_V2`, id("mql5"), variant("mql5")]);
  await db.query(`INSERT INTO run(run_id,strategy_id,variant_id,run_type,symbol,timeframe,from_date,to_date,model,status)
    VALUES($1,$2,$3,'manual_fixture','EURUSD','H1','2025-01-01','2025-12-31','fixture','completed')`, [id("run"), id("mql5"), variant("mql5")]);
  await db.query(`INSERT INTO artifact(artifact_id,strategy_id,variant_id,kind,uri,sha256)
    VALUES($1,$2,$3,'mq5_source','fixture://portfolio','hash')`, [id("artifact"), id("mql5"), variant("mql5")]);
  await db.query("INSERT INTO website_product_public_identity(portfolio_strategy_id,public_slug) VALUES($1,$2)", [id("mql5"), `delete-fixture-${stamp}`]);
  await db.query(`INSERT INTO website_strategy_evidence_selection(strategy_id,source_run_id,evidence_json,methodology_json,approved_at,approved_by)
    VALUES($1,$2,'{}','{}',now(),'contract_test')`, [id("mql5"), id("run")]);
  await db.query(`INSERT INTO website_strategy_evidence_selection(strategy_id,source_run_id,evidence_json,methodology_json,approved_at,approved_by)
    VALUES($1,$2,'{}','{}',now(),'contract_test')`, [id("unrelated"), id("run")]);
  await expectError(remove("mql5"), 409);
  assert.ok(await exists("mql5"));
  assert.equal((await db.query("SELECT 1 FROM website_strategy_evidence_selection WHERE strategy_id=$1", [id("mql5")])).rowCount, 1);
  await db.query("DELETE FROM website_strategy_evidence_selection WHERE strategy_id=$1", [id("unrelated")]);
  const deleted = await remove("mql5");
  assert.equal(deleted.deleted, true);
  assert.equal(await exists("mql5"), false);
  assert.equal(await status("solo"), "standby");
  assert.equal(await resultStatus("solo"), "standby");
  assert.equal(await status("shared"), "active");
  assert.equal(await resultStatus("shared"), "active");
  assert.equal(await status("review"), "watchlist");
  assert.equal(await status("stopped"), "active");
  assert.equal(await status("unrelated"), "active");
  assert.ok(await exists("darwinex"));
  for (const table of ["strategy_variant", "strategy_condition", "run"]) assert.equal((await db.query(`SELECT 1 FROM ${table} WHERE strategy_id=$1`, [id("mql5")])).rowCount, 0);
  assert.equal((await db.query("SELECT 1 FROM website_product_public_identity WHERE portfolio_strategy_id=$1", [id("mql5")])).rowCount, 0);
  const artifact = (await db.query("SELECT strategy_id,variant_id,uri FROM artifact WHERE artifact_id=$1", [id("artifact")])).rows[0];
  assert.deepEqual(artifact, { strategy_id: null, variant_id: null, uri: "fixture://portfolio" });
  const retry = await remove("mql5");
  assert.equal(retry.deleted, false);
  assert.equal(retry.already_deleted, true);
  assert.equal(retry.workflow_event_id, deleted.workflow_event_id);
  await expectError(assertPortfolioNotDeleted(db, id("mql5")), 409);
  await assertPortfolioNotDeleted(db, id("darwinex"));

  // Run the actual API router and authentication over a local HTTP socket.
  const routeStart = source.indexOf("async function route(req, res)");
  const routeEnd = source.indexOf("\nconst server = createServer", routeStart);
  const authStart = source.indexOf("function jsonResponse(");
  const authEnd = source.indexOf("\nfunction safeId(", authStart);
  const route = vm.runInNewContext(`${source.slice(authStart, authEnd)}\n${source.slice(routeStart, routeEnd)}\nroute`, {
    Buffer, URL, timingSafeEqual, token: "deletion-test-token", allowedIps: new Set(["127.0.0.1"]), maxJsonBodyBytes: 1024,
    operatorPortfolioDeletion: (strategyId, data, context) => deletePortfolio(client, strategyId, data, { context, activeActions })
  });
  http = createServer((req, res) => route(req, res).catch(error => {
    res.writeHead(error.statusCode || 500, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ ok: false, error: { message: error.message } }));
  }));
  await new Promise(resolveReady => http.listen(0, "127.0.0.1", resolveReady));
  const base = `http://127.0.0.1:${http.address().port}`;
  const request = (path, auth = true, data = body) => fetch(`${base}${path}`, {
    method: "DELETE", headers: { "Content-Type": "application/json", ...(auth ? { Authorization: "Bearer deletion-test-token" } : {}) }, body: JSON.stringify(data)
  });
  assert.equal((await request(`/api/portfolio-eas/${id("darwinex")}`, false)).status, 401);
  const response = await request(`/api/ui/portfolio-eas/${id("darwinex")}/`);
  assert.equal(response.status, 200);
  assert.equal((await response.json()).deleted, true);
  assert.equal(await status("shared"), "standby");
  assert.equal((await request(`/api/portfolio-eas/${id("darwinex")}`)).status, 200);
  assert.equal((await request(`/api/portfolio-eas/${id("solo")}`)).status, 400);
  assert.equal((await fetch(`${base}/api/portfolio-eas/${id("empty")}`, {
    method: "DELETE", headers: { Authorization: "Bearer deletion-test-token", "Content-Type": "application/json" }, body: "{bad-json"
  })).status, 400);
  const empty = await request(`/api/portfolio-eas/${id("empty")}`);
  assert.equal((await empty.json()).portfolio_status_sync, null);
  assert.equal(await status("unrelated"), "active", "empty portfolios must never trigger global sync");

  console.log("Portfolio deletion contract passed: HTTP aliases/auth, portfolio-only scope, cascades, preserved components/evidence, blockers, rollback and idempotency.");
} finally {
  if (http) await new Promise(done => http.close(done));
  await db.query("ROLLBACK");
  await db.end();
  assert.ok(resolve(queueDir).startsWith(resolve(tmpdir()) + "\\") || resolve(queueDir).startsWith(resolve(tmpdir()) + "/"));
  rmSync(queueDir, { recursive: true, force: true });
}

async function strategy(name, family, currentStatus = "active") {
  await db.query("INSERT INTO strategy(strategy_id,name,strategy_family,current_status,current_variant_id) VALUES($1,$2,$3,$4,$5)", [id(name), `${name} deletion fixture`, family, currentStatus, variant(name)]);
  await db.query("INSERT INTO strategy_variant(variant_id,strategy_id,mq5_cos_uri,mq5_sha256) VALUES($1,$2,'fixture://source','hash')", [variant(name), id(name)]);
  await db.query(`INSERT INTO strategy_condition(condition_id,strategy_id,variant_id,asset,timeframe,status,result_status,result_selected)
    VALUES($1,$2,$3,'EURUSD','H1','stored_for_review',$4,true)`, [condition(name), id(name), variant(name), currentStatus]);
}

async function component(portfolio, name) {
  await db.query(`INSERT INTO portfolio_ea_component(portfolio_component_id,portfolio_strategy_id,portfolio_variant_id,
    component_strategy_id,component_variant_id,component_condition_id,display_order,slot_name)
    VALUES($1,$2,$3,$4,$5,$6,1,$7)`, [id(`${portfolio}_${name}`), id(portfolio), variant(portfolio), id(name), variant(name), condition(name), name]);
}
