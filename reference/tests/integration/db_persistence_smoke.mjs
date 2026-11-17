import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import pg from "pg";
import { cleanupSmokeResidue } from "./smoke_cleanup_helper.mjs";
import { approvedSourceVerification } from "./source_verification_fixture.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
loadDotEnv(dotenvPath);

const stamp = Date.now();
const strategyId = `SMOKE_DB_${stamp}`;
const variantId = `${strategyId}_V1`;
const duplicateStrategyId = `SMOKE_DB_DUP_${stamp}`;
const duplicateVariantId = `${duplicateStrategyId}_V1`;
const runId = `${strategyId}_REPORT`;
const strategyName = `${strategyId}(V1)_EURUSD_M15`;
const duplicateAlphaCheck = {
  duplicate_alpha_verdict: "not_duplicate",
  check_status: "postgres_fallback",
  attempt_count: 2,
  retry_count: 1,
  fallback_used: true
};
const source = readFileSync(join(workspaceRoot, "templates", "mql5", "tiro_strategy_template.mq5"), "utf8")
  .replaceAll("STRAT-template-V1", variantId)
  .replaceAll("STRAT-template", strategyId)
  .replaceAll("TEMPLATE(Variant)_ASSET_TIMEFRAME", strategyName)
  .replaceAll("TEMPLATE", strategyId)
  .replaceAll("XAUUSD", "EURUSD");
const duplicateSource = source
  .replace(`Strategy ID: ${strategyId}`, `Strategy ID: ${duplicateStrategyId}`)
  .replace(`Variant ID: ${variantId}`, `Variant ID: ${duplicateVariantId}`);

const client = new Client({
  name: "tiro-db-persistence-smoke",
  version: "0.1.0"
});

const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: dotenvPath,
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: join(workspaceRoot, "local_work")
  }
});

async function call(name, args, timeout = 60000) {
  const result = await client.callTool({ name, arguments: args }, undefined, { timeout });
  const textResult = result.content.find((part) => part.type === "text")?.text;
  return textResult ? JSON.parse(textResult) : null;
}

try {
  await client.connect(transport);
  const write = await call("strategy.write_mq5", {
    strategy_id: strategyId,
    variant_id: variantId,
    source,
    strategy_name: strategyName,
    strategy_family: "momentum",
    intended_asset: "EURUSD",
    intended_timeframe: "M15",
    rule_summary: "During the server-time entry window, trade the completed-candle backbone signal in both directions when filters pass.",
    logic_summary: "Smoke strategy persistence check using the template source.",
    backbone_name: "TemplateBackbone",
    backbone_narrative: "Template persistence smoke.",
    backbone_rules: { buy: "template buy rule", sell: "template sell rule" },
    backbone_tunables: { BackboneLookbackBars: [10, 20, 30] },
    filters: [],
    filter_rationale: "",
    parameter_manifest: { BackboneLookbackBars: "thesis", BackboneThreshold: "thesis" },
    alpha_signature: { family: "momentum", asset: "EURUSD", timeframe: "M15", entry_shape: "template" },
    duplicate_alpha_check: duplicateAlphaCheck,
    source_verification: approvedSourceVerification(source, "momentum"),
    allow_metricless_db_write: true
  }, 90000);

  if (!write?.ok || !write.data?.db?.strategy_recorded) {
    throw new Error(`strategy.write_mq5 did not persist: ${JSON.stringify(write, null, 2)}`);
  }
  if (!write.data?.metadata_path || !existsSync(write.data.metadata_path)) {
    throw new Error(`strategy.write_mq5 did not return a readable metadata_path: ${JSON.stringify(write, null, 2)}`);
  }
  const writtenMetadata = JSON.parse(readFileSync(write.data.metadata_path, "utf8"));
  if (writtenMetadata.canonical_artifact !== true || writtenMetadata.mq5_sha256 !== write.data.mq5_sha256) {
    throw new Error(`strategy.write_mq5 metadata was not canonical: ${JSON.stringify(writtenMetadata, null, 2)}`);
  }
  if (writtenMetadata.alpha_signature?.family !== "momentum" || writtenMetadata.alpha_signature?.entry_shape !== "template") {
    throw new Error(`strategy.write_mq5 did not preserve alpha_signature in local metadata: ${JSON.stringify(writtenMetadata, null, 2)}`);
  }
  if (
    writtenMetadata.duplicate_alpha_check?.duplicate_alpha_verdict !== "not_duplicate"
    || writtenMetadata.duplicate_alpha_check?.attempt_count !== 2
  ) {
    throw new Error(`strategy.write_mq5 did not preserve the duplicate-alpha check in local metadata: ${JSON.stringify(writtenMetadata, null, 2)}`);
  }

  const selfExcludedSearch = await call("memory.search_similar_alpha", {
    summary: "Template persistence smoke alpha used to verify self-exclusion.",
    alpha_signature: {
      family: "momentum",
      asset: "EURUSD",
      timeframe: "M15",
      backbone: "TemplateBackbone",
      entry_rule: "During the server-time entry window, trade the completed-candle backbone signal in both directions when filters pass.",
      rules: { buy: "template buy rule", sell: "template sell rule" }
    },
    exclude_strategy_id: strategyId,
    exclude_variant_id: variantId,
    top_k: 5
  }, 90000);
  if (!selfExcludedSearch?.ok || selfExcludedSearch.data?.search_health?.postgres?.status !== "ok") {
    throw new Error(`Self-excluded duplicate-alpha search failed: ${JSON.stringify(selfExcludedSearch, null, 2)}`);
  }
  const selfMatches = [
    ...(selfExcludedSearch.data?.matches || []),
    ...(selfExcludedSearch.data?.structured_matches || [])
  ].filter((match) => (
    match.metadata?.strategy_id === strategyId
    || match.metadata?.variant_id === variantId
  ));
  if (selfMatches.length) {
    throw new Error(`Duplicate-alpha search matched the excluded strategy/variant: ${JSON.stringify(selfMatches, null, 2)}`);
  }

  const duplicate = await call("strategy.record_candidate_metadata", {
    strategy_id: duplicateStrategyId,
    variant_id: duplicateVariantId,
    source: duplicateSource,
    strategy_name: strategyName,
    strategy_family: "momentum",
    intended_asset: "EURUSD",
    intended_timeframe: "M15",
    rule_summary: "During the server-time entry window, trade the completed-candle backbone signal in both directions when filters pass.",
    logic_summary: "Smoke duplicate-name persistence check using the template source.",
    backbone_name: "TemplateBackbone",
    backbone_narrative: "Template duplicate-name smoke.",
    backbone_rules: { buy: "template buy rule", sell: "template sell rule" },
    backbone_tunables: { BackboneLookbackBars: [10, 20, 30] },
    filters: [],
    filter_rationale: "",
    parameter_manifest: { BackboneLookbackBars: "thesis", BackboneThreshold: "thesis" },
    source_verification: approvedSourceVerification(duplicateSource, "momentum")
  }, 90000);

  if (duplicate?.ok !== false || !JSON.stringify(duplicate).includes("already used")) {
    throw new Error(`Duplicate strategy name should be rejected: ${JSON.stringify(duplicate, null, 2)}`);
  }

  const parsed = await call("report.parse_backtest_xml", {
    report_path: join(workspaceRoot, "tests", "fixtures", "mt5_reports", "simple_report.xml"),
    run_id: runId,
    strategy_id: strategyId,
    variant_id: variantId,
    symbol: "EURUSD",
    timeframe: "M15",
    from_date: "2026.06.01",
    to_date: "2026.06.02",
    model: "ohlc",
    upload_to_cos: true
  }, 90000);

  if (!parsed?.ok || !parsed.data?.db?.run_recorded) {
    throw new Error(`report.parse_backtest_xml did not persist run: ${JSON.stringify(parsed, null, 2)}`);
  }

  const db = new pg.Client(postgresClientConfig());
  await db.connect();
  try {
    const rows = await db.query(
      `
        SELECT
          (SELECT count(*)::int FROM strategy WHERE strategy_id = $1) AS strategies,
          (SELECT count(*)::int FROM strategy_variant WHERE variant_id = $2) AS variants,
          (SELECT count(*)::int FROM artifact WHERE variant_id = $2 AND kind = 'mq5_source') AS artifacts,
          (SELECT count(*)::int FROM workflow_event WHERE variant_id = $2 AND state = 'strategy.write_mq5') AS events,
          (SELECT count(*)::int FROM run WHERE run_id = $3) AS runs,
          (SELECT count(*)::int FROM metric_snapshot WHERE run_id = $3) AS metric_snapshots,
          (SELECT count(*)::int FROM weekly_metric_snapshot WHERE refresh_id = $3) AS weekly_metric_snapshots,
          (SELECT count(*)::int FROM trade WHERE run_id = $3) AS trades,
          (SELECT count(*)::int FROM artifact WHERE run_id = $3 AND kind = 'parsed_mt5_report') AS report_artifacts,
          (SELECT count(*)::int FROM strategy WHERE lower(btrim(name)) = lower(btrim($4::text))) AS strategy_name_rows,
          (SELECT alpha_signature_json->>'family' FROM strategy WHERE strategy_id = $1) AS strategy_alpha_family,
          (SELECT alpha_signature_json->>'entry_shape' FROM strategy_variant WHERE variant_id = $2) AS variant_alpha_entry_shape,
          (SELECT duplicate_alpha_check_json->>'duplicate_alpha_verdict' FROM strategy_variant WHERE variant_id = $2) AS duplicate_alpha_verdict,
          (SELECT (duplicate_alpha_check_json->>'attempt_count')::int FROM strategy_variant WHERE variant_id = $2) AS duplicate_alpha_attempt_count
      `,
      [strategyId, variantId, runId, strategyName]
    );
    const row = rows.rows[0];
    if (row.strategies !== 1 || row.variants !== 1 || row.artifacts < 1 || row.events < 1 || row.runs !== 1 || row.metric_snapshots < 1 || row.weekly_metric_snapshots < 1 || row.trades < 1 || row.report_artifacts < 1 || row.strategy_name_rows !== 1) {
      throw new Error(`Unexpected DB row counts: ${JSON.stringify(row)}`);
    }
    if (row.strategy_alpha_family !== "momentum" || row.variant_alpha_entry_shape !== "template") {
      throw new Error(`Alpha signature did not persist to strategy and variant rows: ${JSON.stringify(row)}`);
    }
    if (row.duplicate_alpha_verdict !== "not_duplicate" || row.duplicate_alpha_attempt_count !== 2) {
      throw new Error(`Duplicate-alpha check did not persist to the strategy variant: ${JSON.stringify(row)}`);
    }
    console.log(
      JSON.stringify(
        {
          ok: true,
          strategy_id: strategyId,
          variant_id: variantId,
          run_id: runId,
          mq5_cos_uri: write.data.mq5_cos_uri,
          report_cos_uris: parsed.data.cos_uris,
          row_counts: row
        },
        null,
        2
      )
    );
  } finally {
    await db.end();
  }
} finally {
  await client.close();
  cleanupSmokeResidue(workspaceRoot);
}

function loadDotEnv(path) {
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const index = trimmed.indexOf("=");
    if (index < 0) continue;
    const key = trimmed.slice(0, index).trim();
    let value = trimmed.slice(index + 1).trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
      value = value.slice(1, -1);
    }
    if (key && process.env[key] === undefined) process.env[key] = value;
  }
}

function postgresClientConfig() {
  const dsn = process.env.POSTGRES_DSN || "";
  const body = dsn
    .replace(/^pgsql:\/\//i, "")
    .replace(/^pgsql:/i, "")
    .replace(/^postgres(?:ql)?:/i, "");
  if (/^postgres(?:ql)?:\/\//i.test(dsn)) {
    return { connectionString: dsn, connectionTimeoutMillis: 10000 };
  }
  const values = Object.fromEntries(
    body.split(";")
      .map((part) => part.trim())
      .filter(Boolean)
      .map((part) => {
        const index = part.indexOf("=");
        return index < 0 ? null : [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
      })
      .filter(Boolean)
  );
  return {
    host: values.host,
    port: values.port ? Number(values.port) : 5432,
    database: values.dbname || values.database,
    user: values.user || values.username,
    password: values.password,
    connectionTimeoutMillis: 10000
  };
}
