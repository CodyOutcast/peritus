import { spawn } from "node:child_process";
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import pg from "pg";
import { cleanupSmokeResidue } from "./smoke_cleanup_helper.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const managementServerPath = join(workspaceRoot, "services", "management_api", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const localWorkRoot = join(workspaceRoot, "local_work");
const fixtureRoot = join(localWorkRoot, "portfolio_report_smoke");
const stamp = Date.now();
const strategies = [
  {
    strategy_id: `SMOKE_PORTFOLIO_A_${stamp}`,
    variant_id: `SMOKE_PORTFOLIO_A_${stamp}_V1`,
    strategy_name: `SMOKE_PORTFOLIO_A_${stamp}(V1)_EURUSD_M15`,
    run_id: `SMOKE_PORTFOLIO_A_${stamp}_REPORT`,
    report_name: "portfolio_a.xml",
    status: "active",
    strategy_family: "momentum",
    balances: [
      ["2026.01.01 00:00", 10000],
      ["2026.01.31 23:00", 10100],
      ["2026.02.01 00:00", 10100],
      ["2026.02.28 23:00", 10200],
      ["2026.03.01 00:00", 10200],
      ["2026.03.31 23:00", 10150]
    ]
  },
  {
    strategy_id: `SMOKE_PORTFOLIO_B_${stamp}`,
    variant_id: `SMOKE_PORTFOLIO_B_${stamp}_V1`,
    strategy_name: `SMOKE_PORTFOLIO_B_${stamp}(V1)_EURUSD_M15`,
    run_id: `SMOKE_PORTFOLIO_B_${stamp}_REPORT`,
    report_name: "portfolio_b.xml",
    status: "active",
    strategy_family: "trend following",
    balances: [
      ["2026.01.01 00:00", 10000],
      ["2026.01.31 23:00", 10200],
      ["2026.02.01 00:00", 10200],
      ["2026.02.28 23:00", 10100],
      ["2026.03.01 00:00", 10100],
      ["2026.03.31 23:00", 10400]
    ]
  },
  {
    strategy_id: `SMOKE_PORTFOLIO_C_${stamp}`,
    variant_id: `SMOKE_PORTFOLIO_C_${stamp}_V1`,
    strategy_name: `SMOKE_PORTFOLIO_C_${stamp}(V1)_EURUSD_M15`,
    run_id: `SMOKE_PORTFOLIO_C_${stamp}_REPORT`,
    report_name: "portfolio_c.xml",
    status: "retired",
    status_after_parse: true,
    strategy_family: "mean reversion",
    balances: [
      ["2026.01.01 00:00", 10000],
      ["2026.01.31 23:00", 9900],
      ["2026.02.01 00:00", 9900],
      ["2026.02.28 23:00", 10050],
      ["2026.03.01 00:00", 10050],
      ["2026.03.31 23:00", 10020]
    ]
  },
  {
    strategy_id: `SMOKE_PORTFOLIO_EA_${stamp}`,
    variant_id: `SMOKE_PORTFOLIO_EA_${stamp}_V1`,
    strategy_name: `SMOKE_PORTFOLIO_EA_${stamp}(V1)_EURUSD_M15`,
    run_id: `SMOKE_PORTFOLIO_EA_${stamp}_REPORT`,
    report_name: "portfolio_ea.xml",
    status: "active",
    strategy_family: "portfolio_ea",
    balances: [
      ["2026.01.01 00:00", 10000],
      ["2026.01.31 23:00", 10080],
      ["2026.02.01 00:00", 10080],
      ["2026.02.28 23:00", 10120],
      ["2026.03.01 00:00", 10120],
      ["2026.03.31 23:00", 10100]
    ]
  }
];

loadDotEnv(dotenvPath);
mkdirSync(fixtureRoot, { recursive: true });

const client = new Client({
  name: "tiro-portfolio-report-pipeline-smoke",
  version: "0.1.0"
});

const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: dotenvPath,
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: localWorkRoot
  }
});

async function call(name, args, timeout = 90000) {
  const result = await client.callTool({ name, arguments: args }, undefined, { timeout });
  const textResult = result.content.find((part) => part.type === "text")?.text;
  return textResult ? JSON.parse(textResult) : null;
}

try {
  await client.connect(transport);
  for (const spec of strategies) {
    const reportPath = join(fixtureRoot, spec.report_name);
    writeFileSync(reportPath, reportXml(spec), "utf8");
    const metadata = await call("strategy.record_candidate_metadata", {
      strategy_id: spec.strategy_id,
      variant_id: spec.variant_id,
      strategy_name: spec.strategy_name,
      strategy_family: spec.strategy_family,
      intended_asset: "EURUSD",
      intended_timeframe: "M15",
      rule_summary: "Portfolio smoke strategy used to validate report parsing and monthly return preparation.",
      logic_summary: "Portfolio smoke strategy used to validate performance gallery data contracts.",
      backbone_name: "PortfolioSmoke",
      backbone_narrative: "Synthetic monthly equity path for portfolio validation.",
      backbone_rules: { signal: "fixture" },
      backbone_tunables: {},
      filters: [],
      filter_rationale: "",
      parameter_manifest: {}
    });
    if (!metadata?.ok || !metadata.data?.db?.strategy_recorded) {
      throw new Error(`Could not persist strategy metadata: ${JSON.stringify(metadata, null, 2)}`);
    }
    if (!spec.status_after_parse) await setStrategyStatus(spec.strategy_id, spec.status);

    const parsed = await call("report.parse_backtest_xml", {
      report_path: reportPath,
      run_id: spec.run_id,
      strategy_id: spec.strategy_id,
      variant_id: spec.variant_id,
      symbol: "EURUSD",
      timeframe: "M15",
      from_date: "2026.01.01",
      to_date: "2026.03.31",
      model: "ohlc",
      run_type: "weekly_refresh",
      window_label: "full",
      upload_to_cos: false
    });
    if (!parsed?.ok || !parsed.data?.db?.run_recorded || !parsed.data?.db?.monthly_return_series?.recorded) {
      throw new Error(`Report parse did not prepare portfolio data: ${JSON.stringify(parsed, null, 2)}`);
    }
    if (parsed.data.equity_point_count !== spec.balances.length) {
      throw new Error(`Unexpected equity point count for ${spec.strategy_id}: ${parsed.data.equity_point_count}`);
    }
    if (spec.status_after_parse) {
      const statusUpdate = await call("strategy.update_status", {
        strategy_id: spec.strategy_id,
        old_status: "candidate",
        new_status: spec.status,
        reason: "Portfolio smoke validates correlation recompute after visible status transition."
      });
      if (!statusUpdate?.ok || Number(statusUpdate.data?.db?.monthly_return_correlation?.compared || 0) < 2) {
        throw new Error(`Status transition did not recompute portfolio correlations: ${JSON.stringify(statusUpdate, null, 2)}`);
      }
    }
  }

  const db = new pg.Client(postgresClientConfig());
  await db.connect();
  try {
    const counts = await db.query(
      `
        SELECT
          (SELECT count(*)::int FROM strategy_monthly_return_series WHERE strategy_id = ANY($1::text[])) AS series_count,
          (SELECT coalesce(sum(month_count), 0)::int FROM strategy_monthly_return_series WHERE strategy_id = ANY($1::text[])) AS month_count,
          (
            SELECT count(*)::int
            FROM strategy_monthly_return_correlation c
            WHERE c.strategy_a_id = ANY($2::text[])
              AND c.strategy_b_id = ANY($2::text[])
          ) AS portfolio_correlation_count,
          (
            SELECT count(*)::int
            FROM strategy_monthly_return_correlation c
            WHERE c.strategy_a_id = $3 OR c.strategy_b_id = $3
          ) AS portfolio_ea_correlation_count,
          (SELECT correlation::float8 FROM strategy_monthly_return_correlation WHERE strategy_a_id = $4 AND strategy_b_id = $5) AS correlation
      `,
      [
        strategies.map((item) => item.strategy_id),
        strategies.filter((item) => item.strategy_family !== "portfolio_ea").map((item) => item.strategy_id),
        strategies.find((item) => item.strategy_family === "portfolio_ea").strategy_id,
        strategies[0].strategy_id,
        strategies[1].strategy_id
      ]
    );
    const row = counts.rows[0];
    if (row.series_count !== 4 || row.month_count !== 12 || row.portfolio_correlation_count !== 3 || row.portfolio_ea_correlation_count !== 0 || !Number.isFinite(row.correlation)) {
      throw new Error(`Portfolio DB preparation failed: ${JSON.stringify(row)}`);
    }

    const gallery = await fetchPerformanceGallery();
    const galleryRows = gallery.rows.filter((item) => strategies.some((spec) => spec.strategy_id === item.strategy_id));
    if (galleryRows.length !== 4) {
      throw new Error(`Performance gallery did not return smoke strategies: ${JSON.stringify(gallery, null, 2)}`);
    }
    for (const item of galleryRows) {
      const spec = strategies.find((candidate) => candidate.strategy_id === item.strategy_id);
      const expectCorrelation = spec.strategy_family !== "portfolio_ea";
      const expectedSmokePeerIds = strategies
        .filter((candidate) => candidate.strategy_family !== "portfolio_ea" && candidate.strategy_id !== item.strategy_id)
        .map((candidate) => candidate.strategy_id);
      const peerIds = new Set((item.correlation?.top || []).map((peer) => peer.peer_strategy_id));
      if (
        !item.equity_curve?.available ||
        item.equity_curve.point_count !== 6 ||
        item.monthly_returns?.returned_month_count !== 3 ||
        item.correlation?.available !== expectCorrelation ||
        (expectCorrelation && expectedSmokePeerIds.some((peerId) => !peerIds.has(peerId))) ||
        peerIds.has(strategies.find((candidate) => candidate.strategy_family === "portfolio_ea").strategy_id)
      ) {
        throw new Error(`Performance gallery row missing portfolio data: ${JSON.stringify(item, null, 2)}`);
      }
    }

    console.log(JSON.stringify({
      ok: true,
      strategy_ids: strategies.map((item) => item.strategy_id),
      series_count: row.series_count,
      month_count: row.month_count,
      portfolio_correlation_count: row.portfolio_correlation_count,
      portfolio_ea_correlation_count: row.portfolio_ea_correlation_count,
      correlation: Number(row.correlation.toFixed(6)),
      gallery_rows: galleryRows.length,
      equity_point_counts: galleryRows.map((item) => item.equity_curve.point_count),
      monthly_return_counts: galleryRows.map((item) => item.monthly_returns.returned_month_count)
    }, null, 2));
  } finally {
    await db.end();
  }
} finally {
  await client.close();
  cleanupSmokeResidue(workspaceRoot);
  rmSync(fixtureRoot, { recursive: true, force: true });
}

function reportXml(spec) {
  const points = spec.balances
    .map(([time, balance]) => `    <Point time="${time}" balance="${balance.toFixed(2)}" equity="${balance.toFixed(2)}"/>`)
    .join("\n");
  return `<?xml version="1.0" encoding="UTF-8"?>
<Report>
  <Results>
    <Metric name="Initial Deposit" value="10000.00"/>
    <Metric name="Total Net Profit" value="${(spec.balances.at(-1)[1] - spec.balances[0][1]).toFixed(2)}"/>
    <Metric name="Gross Profit" value="500.00"/>
    <Metric name="Gross Loss" value="-200.00"/>
    <Metric name="Profit Factor" value="1.50"/>
    <Metric name="Expected Payoff" value="10.00"/>
    <Metric name="Total Trades" value="20"/>
    <Metric name="Profit Trades" value="12"/>
    <Metric name="Loss Trades" value="8"/>
  </Results>
  <EquityCurve>
${points}
  </EquityCurve>
</Report>
`;
}

async function fetchPerformanceGallery() {
  const port = 28100 + Math.floor(Math.random() * 900);
  const token = `portfolio-smoke-token-${Date.now()}`;
  const child = spawn(process.execPath, [managementServerPath], {
    cwd: workspaceRoot,
    env: {
      ...process.env,
      TIRO_DOTENV_PATH: dotenvPath,
      TIRO_WORKSPACE_ROOT: workspaceRoot,
      TIRO_LOCAL_WORK_ROOT: localWorkRoot,
      TIRO_AGENT_PROCESS_CONTROL_ENABLED: "false",
      TIRO_MANAGEMENT_BIND: "127.0.0.1",
      TIRO_MANAGEMENT_PORT: String(port),
      TIRO_MANAGEMENT_TOKEN: token
    },
    stdio: ["ignore", "pipe", "pipe"]
  });
  let stdout = "";
  let stderr = "";
  child.stdout.on("data", (chunk) => {
    stdout += chunk.toString();
  });
  child.stderr.on("data", (chunk) => {
    stderr += chunk.toString();
  });
  try {
    await waitForServer(port, () => ({ stdout, stderr }));
    const response = await fetch(`http://127.0.0.1:${port}/api/strategies/performance-gallery?statuses=active,retired&limit=50&from=2026-01-01&to=2026-03-31&max_points_per_strategy=20`, {
      headers: { Authorization: `Bearer ${token}` }
    });
    const payload = await response.json();
    if (!response.ok || !payload?.ok) {
      throw new Error(`Performance gallery request failed: ${JSON.stringify(payload)}`);
    }
    return payload;
  } finally {
    child.kill();
    await new Promise((resolveClose) => child.once("close", resolveClose));
  }
}

async function setStrategyStatus(strategyId, status) {
  const db = new pg.Client(postgresClientConfig());
  await db.connect();
  try {
    await db.query("UPDATE strategy SET current_status = $2, updated_at = now() WHERE strategy_id = $1", [strategyId, status]);
  } finally {
    await db.end();
  }
}

async function waitForServer(port, diagnostics) {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/healthz`);
      if (response.ok) return;
    } catch {
      // keep polling
    }
    await new Promise((resolveWait) => setTimeout(resolveWait, 250));
  }
  const detail = diagnostics();
  throw new Error(`Management API did not start. stdout=${detail.stdout} stderr=${detail.stderr}`);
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
