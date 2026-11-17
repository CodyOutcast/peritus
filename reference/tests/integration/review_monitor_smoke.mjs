import { readFileSync } from "node:fs";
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
const strategyId = `SMOKE_REVIEW_${stamp}`;
const variantId = `${strategyId}_V1`;
const refreshId = `${strategyId}_WEEKLY`;
const source = readFileSync(join(workspaceRoot, "templates", "mql5", "tiro_strategy_template.mq5"), "utf8")
  .replaceAll("STRAT-template-V1", variantId)
  .replaceAll("STRAT-template", strategyId)
  .replaceAll("TEMPLATE(Variant)_ASSET_TIMEFRAME", `${strategyId}(V1)_EURUSD_M15`)
  .replaceAll("TEMPLATE", strategyId)
  .replaceAll("XAUUSD", "EURUSD");

const client = new Client({
  name: "tiro-review-monitor-smoke",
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

async function call(name, args, timeout = 90000) {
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
    strategy_name: `${strategyId}(V1)_EURUSD_M15`,
    strategy_family: "momentum",
    intended_asset: "EURUSD",
    intended_timeframe: "M15",
    rule_summary: "During the server-time entry window, trade the completed-candle backbone signal in both directions when filters pass.",
    logic_summary: "Smoke strategy persistence check for review bundle and weekly monitor artifacts.",
    backbone_name: "TemplateBackbone",
    backbone_narrative: "Template persistence smoke.",
    backbone_rules: { buy: "template buy rule", sell: "template sell rule" },
    backbone_tunables: { BackboneLookbackBars: [10, 20, 30] },
    filters: [],
    filter_rationale: "",
    parameter_manifest: { BackboneLookbackBars: "thesis", BackboneThreshold: "thesis" },
    source_verification: approvedSourceVerification(source, "momentum"),
    allow_metricless_db_write: true
  });
  if (!write?.ok || !write.data?.db?.strategy_recorded) {
    throw new Error(`strategy.write_mq5 failed: ${JSON.stringify(write, null, 2)}`);
  }

  const bundle = await call("review_bundle.build", {
    strategy_id: strategyId,
    variant_id: variantId,
    summary: "Review smoke bundle for COS and DB artifact persistence.",
    upload_to_cos: true
  });
  if (!bundle?.ok || !bundle.data?.db?.artifact_ids?.length) {
    throw new Error(`review_bundle.build failed to persist artifacts: ${JSON.stringify(bundle, null, 2)}`);
  }

  const monitor = await call("monitor.substitution_report", {
    refresh_id: refreshId,
    active_strategy_ids: [strategyId],
    active_notes: ["Active strategy is being monitored during smoke verification."],
    under_review_notes: ["No replacement candidate supplied in this smoke."],
    recommendations: [
      {
        recommendation_type: "monitor_active",
        active_strategy_id: strategyId,
        reason: "Smoke keeps the seeded strategy under observation.",
        evidence: { smoke: true, source: "review_monitor_smoke" }
      }
    ],
    upload_to_cos: true
  });
  if (!monitor?.ok || monitor.data?.db?.recommendation_count !== 1) {
    throw new Error(`monitor.substitution_report failed: ${JSON.stringify(monitor, null, 2)}`);
  }

  const db = new pg.Client(postgresClientConfig());
  await db.connect();
  try {
    const rows = await db.query(
      `
        SELECT
          (SELECT count(*)::int FROM artifact WHERE variant_id = $1 AND kind = 'review_bundle_manifest') AS review_manifests,
          (SELECT count(*)::int FROM workflow_event WHERE variant_id = $1 AND state = 'review_bundle.ready') AS review_events,
          (SELECT count(*)::int FROM artifact WHERE run_id = $2 AND kind = 'substitution_report') AS substitution_reports,
          (SELECT count(*)::int FROM substitution_recommendation WHERE refresh_id = $2) AS substitution_recommendations,
          (SELECT count(*)::int FROM workflow_event WHERE state = 'weekly_refresh.substitution_report' AND payload_json->>'refresh_id' = $2) AS substitution_events
      `,
      [variantId, refreshId]
    );
    const row = rows.rows[0];
    if (row.review_manifests < 1 || row.review_events < 1 || row.substitution_reports < 1 || row.substitution_recommendations !== 1 || row.substitution_events < 1) {
      throw new Error(`Unexpected DB row counts: ${JSON.stringify(row)}`);
    }
    console.log(
      JSON.stringify(
        {
          ok: true,
          strategy_id: strategyId,
          variant_id: variantId,
          refresh_id: refreshId,
          bundle_manifest_cos_uri: bundle.data.manifest_cos_uri,
          substitution_cos_uris: monitor.data.cos_uris,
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
    if ((value.startsWith("\"") && value.endsWith("\"")) || (value.startsWith("'") && value.endsWith("'"))) {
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
