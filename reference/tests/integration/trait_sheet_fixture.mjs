import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { cleanupSmokeResidue } from "./smoke_cleanup_helper.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const serverPath = join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs");
const dotenvPath = join(workspaceRoot, ".env");
const fixturePath = join(workspaceRoot, "tests", "fixtures", "mt5_reports", "simple_report.xml");

const client = new Client({
  name: "tiro-trait-sheet-smoke",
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
  const text = result.content.find((part) => part.type === "text")?.text;
  return text ? JSON.parse(text) : null;
}

try {
  await client.connect(transport);
  const parsed = await call("report.parse_backtest_xml", {
    report_path: fixturePath,
    run_id: "fixture_trait_sheet",
    upload_to_cos: false
  });
  if (!parsed?.ok) {
    throw new Error(`Parser failed before trait sheet: ${JSON.stringify(parsed, null, 2)}`);
  }
  const trait = await call("report.build_trait_sheet", {
    run_id: "fixture_trait_sheet",
    metrics_path: parsed.data.metrics_path,
    trades_path: parsed.data.trades_path,
    equity_curve_path: parsed.data.equity_curve_path,
    upload_to_cos: false
  });
  if (!trait?.ok || trait.data.traits.trade_count !== 2) {
    throw new Error(`Trait sheet failed: ${JSON.stringify(trait, null, 2)}`);
  }
  console.log(
    JSON.stringify(
      {
        ok: true,
        request_id: trait.request_id,
        trait_sheet_id: trait.data.trait_sheet_id,
        trait_sheet_path: trait.data.trait_sheet_path,
        trade_count: trait.data.traits.trade_count,
        win_percentage: trait.data.traits.win_percentage
      },
      null,
      2
    )
  );
} finally {
  await client.close();
  cleanupSmokeResidue(workspaceRoot);
}
