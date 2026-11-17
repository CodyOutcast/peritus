import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import pg from "pg";
import {assetResultKey} from "../../services/strategy_results.mjs";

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
const client = new pg.Client({ ...config, connectionTimeoutMillis: 10000, statement_timeout: 10000 });
const source = readFileSync("services/management_api/server.mjs", "utf8");
const reportingSource = source.slice(source.indexOf("const portfolioComponentCorrelationSql ="), source.indexOf("async function recomputePortfolioMonthlyReturnCorrelations("));
const numberOrNull = (value) => value === null || value === undefined || value === "" ? null : Number.isFinite(Number(value)) ? Number(value) : null;
const reporting = runInNewContext(`${reportingSource}\n({ portfolioComponentCorrelationsByStrategy, correlationPayload })`, {
  portfolioRebalancePolicy: { min_common_month_count: 12 },
  numberOrNull,assetResultKey,
  datePart: (value) => value instanceof Date ? value.toISOString().slice(0, 10) : String(value).slice(0, 10),
  normalizeIsoUtc: (value) => value ? new Date(value).toISOString() : null
});
const plain = (value) => JSON.parse(JSON.stringify(value));
const prefix = `SMOKE_CORRELATION_REPORTING_${Date.now()}`;
const portfolio = `${prefix}_PORTFOLIO`;
const otherPortfolio = `${prefix}_OTHER`;
const components = ["A", "B", "C"].map((name) => `${prefix}_${name}`);
const outsider = `${prefix}_OUTSIDER`;
const membership = new Map([
  [portfolio, components.map((id) => ({ strategy_id: id, variant_id: `${id}_V1` }))],
  [otherPortfolio, components.slice(0, 2).map((id) => ({ strategy_id: id, variant_id: `${id}_V1` }))]
]);
const initialDate = "2026-10-11T00:00:00Z";
await client.connect();
try {
  // All fixtures stay uncommitted and invisible to the production worker.
  await client.query("BEGIN");
  for (const id of [portfolio, otherPortfolio, ...components, outsider]) {
    const family = [portfolio, otherPortfolio].includes(id) ? "portfolio_ea" : "correlation_smoke";
    await client.query("INSERT INTO strategy(strategy_id,current_variant_id,name,strategy_family,current_status) VALUES($1,$2,$1,$3,'active')", [id, `${id}_V1`, family]);
    for (const suffix of ["V1", "V2"]) {
      await client.query("INSERT INTO strategy_variant(variant_id,strategy_id,mq5_cos_uri,mq5_sha256) VALUES($1,$2,'cos://smoke/correlation.mq5','smoke')", [`${id}_${suffix}`, id]);
    }
    if (family !== "portfolio_ea") {
      await client.query(`INSERT INTO strategy_monthly_return_series(series_id,strategy_id,variant_id,to_date,month_count,updated_at)
        VALUES($1,$2,$3,DATE '2026-10-11',24,$4)`, [`${id}_SERIES`, id, `${id}_V1`, initialDate]);
    }
  }
  for (const [owner, list] of membership) {
    for (const [index, component] of list.entries()) {
      await client.query(`INSERT INTO portfolio_ea_component(portfolio_component_id,portfolio_strategy_id,portfolio_variant_id,component_strategy_id,component_variant_id,display_order,slot_name)
        VALUES($1,$2,$3,$4,$5,$6,$7)`, [`${owner}_${index}`, owner, `${owner}_V1`, component.strategy_id, component.variant_id, index + 1, `S${index + 1}`]);
    }
  }
  const pairs = [[components[0], components[1], 0.2], [components[0], components[2], -0.4], [components[1], components[2], 0.6], [components[0], outsider, 0.99]];
  for (const [left, right, value] of pairs) {
    await client.query(`INSERT INTO strategy_monthly_return_correlation(correlation_id,strategy_a_id,strategy_b_id,series_a_id,series_b_id,common_month_count,correlation,abs_correlation,computed_at)
      VALUES($1,$2,$3,$4,$5,24,$6,$7,TIMESTAMPTZ '2026-10-11T01:00:00Z')`, [`${left}_${right}`, left, right, `${left}_SERIES`, `${right}_SERIES`, value, Math.abs(value)]);
  }
  const report = async (limit) => (await reporting.portfolioComponentCorrelationsByStrategy(client, membership, limit)).get(portfolio);
  const detailed = plain(await report(1));
  assert.equal(detailed.available, true);
  assert.equal(detailed.count, 3, "Pairs were double counted or external peers leaked into the summary");
  assert.equal(detailed.max_abs_correlation, 0.6);
  assert.equal(detailed.average_abs_correlation, 0.4);
  assert.equal(detailed.top.length, 1);
  assert.equal(detailed.top[0].component_strategy_id, components[1]);
  assert.equal(detailed.top[0].peer_strategy_id, components[2]);
  const compact = plain(await report(0));
  assert.deepEqual(compact, { available: true, count: 3, max_abs_correlation: 0.6, average_abs_correlation: 0.4, top: [] });
  assert.equal((await reporting.portfolioComponentCorrelationsByStrategy(client, membership, 0)).get(otherPortfolio).count, 1, "Portfolio summaries were mixed together");

  const pairId = `${components[0]}_${components[1]}`;
  await client.query("UPDATE strategy_monthly_return_correlation SET common_month_count=1 WHERE correlation_id=$1", [pairId]);
  assert.equal((await report(0)).available, false, "Insufficient monthly overlap was called ready");
  assert.equal((await report(1)).count, 2);
  await client.query("UPDATE strategy_monthly_return_correlation SET common_month_count=24,correlation=NULL WHERE correlation_id=$1", [pairId]);
  assert.equal((await report(1)).available, false, "Missing pair correlation was called ready");
  await client.query("UPDATE strategy_monthly_return_correlation SET correlation=0.2 WHERE correlation_id=$1", [pairId]);
  await client.query("UPDATE strategy_monthly_return_series SET variant_id=$2 WHERE strategy_id=$1", [components[0], `${components[0]}_V2`]);
  assert.equal((await report(0)).count, 1, "Correlations from the wrong component variant were reported");
  assert.equal((await report(1)).available, false);
  await client.query("UPDATE strategy_monthly_return_series SET variant_id=$2,updated_at=TIMESTAMPTZ '2026-10-11T02:00:00Z' WHERE strategy_id=$1", [components[0], `${components[0]}_V1`]);
  assert.equal((await report(0)).available, false, "Stale correlation after a monthly-series update was called ready");
  await client.query("UPDATE strategy_monthly_return_series SET updated_at=$2 WHERE strategy_id=$1", [components[0], initialDate]);
  assert.equal((await report(0)).available, true);

  // Stale portfolio-variant membership must never inflate the pair set.
  await client.query(`INSERT INTO portfolio_ea_component(portfolio_component_id,portfolio_strategy_id,portfolio_variant_id,component_strategy_id,component_variant_id,display_order,slot_name)
    VALUES($1,$2,$3,$4,$5,4,'S04')`, [`${portfolio}_OLD_COMPONENT`, portfolio, `${portfolio}_V2`, outsider, `${outsider}_V1`]);
  assert.equal((await report(1)).count, 3);
  const individual = plain(reporting.correlationPayload([{ peer_strategy_id: outsider, peer_strategy_name: "Outside peer", peer_status: "active", method: "pearson_monthly_return", common_month_count: 24, correlation: -0.3, abs_correlation: 0.3 }], 1));
  assert.equal(individual.available, true);
  assert.equal(individual.average_abs_correlation, 0.3);
  assert(!Object.hasOwn(individual.top[0], "component_strategy_id"), "Individual correlation contract changed");
  console.log(JSON.stringify({ ok: true, compact_and_detailed: true, missing_and_insufficient_overlap: true, variant_and_freshness_guards: true, distinct_internal_pairs: true, individual_contract_preserved: true }));
} finally {
  await client.query("ROLLBACK");
  await client.end();
}
