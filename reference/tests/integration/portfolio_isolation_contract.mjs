import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, existsSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";
import { setTimeout as delay } from "node:timers/promises";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { buildPortfolioEaSource } from "../../services/management_api/portfolio_ea_generator.mjs";
import { isolatePortfolioComponent, maskMqlNonCode } from "../../services/management_api/portfolio_isolation.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const templatePath = join(root, "templates/mql5/tiro_portfolio_ea_template.mq5");
const canonical = readFileSync(join(root, "templates/mql5/tiro_strategy_template.mq5"), "utf8");
const transaction = readFileSync(join(root, "templates/mql5/primitives/trade_transaction_hygiene.mq5"), "utf8");
const manual = `
#include <Trade/Trade.mqh>
#define ManualWindow 3
CTrade trade;
int fastHandle, slowHandle, adxHandle;
double leftValues[2] = {1.0, 2.0}, rightValues[2] = {3.0, 4.0};
enum LegacyDirection { LegacyBuy = POSITION_TYPE_BUY, LegacySell = POSITION_TYPE_SELL };
LegacyDirection GetLegacyDirection() { return LegacyBuy; }
bool HistoryReady() { return Bars(_Symbol, PERIOD_CURRENT) > ManualWindow; }
bool FileReady() { return true; }
void OnSignal() { Print("signal"); }
void OnTick() {
  if(!HistoryReady() || !FileReady()) return;
  OnSignal();
  if(PositionsTotal() > 0 || OrdersTotal() > 0) return;
  trade.Buy(0.01);
}
void Manage() {
  int count = true ? 0 : PositionsTotal();
  double point = _Point + Point();
  int digits = _Digits + Digits();
  ENUM_TIMEFRAMES timeframe = Period();
  Print(count, point, digits, timeframe, fastHandle, slowHandle, adxHandle, leftValues[0], rightValues[0], GetLegacyDirection());
  if(PositionSelect(Symbol())) trade.PositionModify(Symbol(), 1.0, 0.0);
  if(PositionSelectByTicket(PositionGetTicket(0))) trade.PositionClose(PositionGetTicket(0));
  if(OrderSelect(OrderGetTicket(0))) trade.OrderDelete(OrderGetTicket(0));
}
`;
const components = [
  { strategy_id: "CANONICAL", strategy_name: "Canonical", symbol: "EURUSD", timeframe: "M15", source: `${canonical}\n${transaction}` },
  { strategy_id: "MANUAL", strategy_name: "Manual", symbol: "EURUSD", timeframe: "H1", source: manual, enabled: false }
];
const build = (selected = components) => buildPortfolioEaSource({ templatePath, portfolioStrategyId: "ISOLATION", portfolioVariantId: "ISOLATION_V1", components: selected });
const assembled = build();
assert.equal(components[1].source, manual, "assembly must not modify canonical component sources");
assert.match(assembled, /if\(TiroPortfolioPositionsTotal\(S02_Symbol, S02_StrategyComment\) > 0 \|\| TiroPortfolioOrdersTotal\(S02_Symbol, S02_StrategyComment\) > 0\) return;/);
assert.match(assembled, /TiroPortfolioPositionSelectByTicket\(S02_Symbol, S02_StrategyComment, TiroPortfolioPositionGetTicket\(S02_Symbol, S02_StrategyComment, 0\)\)/);
assert.match(assembled, /input bool S02_Enabled = false;/);
assert.match(assembled, /int S02_fastHandle, S02_slowHandle, S02_adxHandle;/);
assert.match(assembled, /S02_rightValues\[2\]/);
assert.match(assembled, /S02_LegacyDirection S02_GetLegacyDirection\(\)/);
assert.doesNotMatch(assembled, /S02_POSITION_TYPE_BUY/);
assert.match(assembled, /S02_trade.TiroConfigure\(S02_Symbol, S02_StrategyComment\)/, "trade objects without OnInit still get configured");
assert.match(assembled, /if\(S01_Enabled && TiroPortfolioOwnTransaction\(trans, S01_Symbol, S01_StrategyComment\)\) S01_OnTradeTransaction\(trans, request, result\);/);
assert.equal((assembled.match(/class TiroPortfolioTrade/g) || []).length, 1, "all slots share one runtime");
const voidInit = build([{ ...components[1], source: "void OnInit(){}\nvoid OnTick(){}" }]);
assert.match(voidInit, /if\(S01_Enabled\) \{\s*S01_OnInit\(\);/);
assert.doesNotMatch(voidInit, /MergeInitStatus\(result, S01_OnInit/);
// Native account APIs are allowed only in the shared runtime, never in modules.
const modules = maskMqlNonCode(assembled.slice(assembled.indexOf("// Component 1:")));
assert.doesNotMatch(modules, /\b(?:PositionsTotal|OrdersTotal|PositionSelect|PositionSelectByTicket|PositionGet\w+|OrderSelect|OrderGet\w+)\s*\(/);

for (const [source, reason] of [
  ["void OnTick(){ OrderSend(request,result); }", /OrderSend/],
  ["void OnTick(){ OrderSendAsync(request,result); }", /OrderSendAsync/],
  ["void OnTick(){ HistoryDealsTotal(); }", /HistoryDealsTotal/],
  ["void OnTick(){ GlobalVariableSet(\"shared\",1); }", /GlobalVariableSet/],
  ["void OnTimer(){}", /OnTimer/],
  ["double OnTester(){return 1.0;}", /OnTester/],
  ["void OnTradeTransaction(){}", /custom OnTradeTransaction/],
  ["#include <Trade/PositionInfo.mqh>\nvoid OnTick(){}", /custom includes/],
  ["#define COUNT PositionsTotal\nvoid OnTick(){}", /macros/],
  ["void OnTick(){ CTrade local; }", /simple global/],
  ["void OnTick(){ PositionGetInteger(POSITION_MAGIC)==1234; }", /MAGIC ownership/],
  ["void OnTick(){ PositionGetString(POSITION_COMMENT)==\"old\"; }", /COMMENT ownership/],
  ["void OnTick(){ long magic; PositionGetInteger(POSITION_MAGIC,magic); }", /indirect magic\/comment/],
  ["void OnTick(){ auto callback=PositionsTotal; }", /indirect reference/]
]) {
  assert.throws(() => build([{ ...components[1], source }]), (error) => error.message.includes("MANUAL") && reason.test(error.message), source);
}
assert.throws(() => build(components.map((component) => ({ ...component, strategy_comment: "same" }))), /duplicate symbol\/comment/);
assert.throws(() => build(components.map((component, index) => ({ ...component, strategy_comment: "x".repeat(31) + index }))), /truncation/);
assert.doesNotThrow(() => build(components.map((component, index) => ({ ...component, symbol: index ? "USDJPY" : "EURUSD", strategy_comment: "same" }))));
const trivia = '/* PositionsTotal() OrderSend(a,b) */\nconst string note = "HistorySelect() OnTimer()";\nvoid OnTick(){ Print(note); }';
assert.equal(isolatePortfolioComponent(trivia, components[1]).source, trivia);
for (const source of [
  "void OnTick(){ if((PositionGetInteger(POSITION_MAGIC)) == (Magic)) return; }",
  "void OnTick(){ if((StrategyComment) != (PositionGetString(POSITION_COMMENT))) return; }",
  "void OnTick(){ Print(PositionGetInteger(POSITION_MAGIC), PositionGetString(POSITION_COMMENT)); }",
  '#define Magic 1234\n#define StrategyComment "Macro"\n#define Threshold 1.5\nvoid OnTick(){ if(PositionGetInteger(POSITION_MAGIC)==Magic) Print(Threshold); }',
  'void OnTradeTransaction(const MqlTradeTransaction &tx,const MqlTradeRequest &req,const MqlTradeResult &res) { if(tx.type == TRADE_TRANSACTION_DEAL_ADD) { Print(HistoryDealGetDouble(tx.deal,DEAL_PROFIT)); } }',
  'void OnTradeTransaction(const MqlTradeTransaction &tx,const MqlTradeRequest &req,const MqlTradeResult &res) { if((TRADE_TRANSACTION_DEAL_ADD == tx.type) && tx.order > 0) { Print("own fill"); } }',
  'void OnTradeTransaction(const MqlTradeTransaction &tx,const MqlTradeRequest &req,const MqlTradeResult &res) { if((TRADE_TRANSACTION_DEAL_ADD != tx.type) || tx.order == 0) return; Print("own fill"); }',
  'void OnTradeTransaction(const MqlTradeTransaction &tx,const MqlTradeRequest &req,const MqlTradeResult &res) { if(tx.type != TRADE_TRANSACTION_DEAL_ADD) { return; } if(OrderSelect(tx.order)) Print(OrderGetString(ORDER_COMMENT)); }'
]) assert.doesNotThrow(() => build([{ ...components[1], source }]));
for (const source of [
  '#define ENABLE 1\n#ifdef ENABLE\nvoid OnTick(){}\n#endif',
  'void OnTradeTransaction(const MqlTradeTransaction &tx,const MqlTradeRequest &req,const MqlTradeResult &res) { if(tx.type == TRADE_TRANSACTION_DEAL_ADD) {} Print("other event"); }',
  'void OnTradeTransaction(const MqlTradeTransaction &tx,const MqlTradeRequest &req,const MqlTradeResult &res) { if((tx.type == TRADE_TRANSACTION_DEAL_ADD && tx.order > 0) || tx.order == 0) {} }',
  'void OnTradeTransaction(const MqlTradeTransaction &tx,const MqlTradeRequest &req,const MqlTradeResult &res) { if(tx.type != TRADE_TRANSACTION_DEAL_ADD && tx.order > 0) return; Print("other events"); }',
  'void OnTradeTransaction(const MqlTradeTransaction &tx,const MqlTradeRequest &req,const MqlTradeResult &res) { if(tx.type != TRADE_TRANSACTION_DEAL_ADD) return; HistoryOrdersTotal(); }',
  'void OnTradeTransaction(const MqlTradeTransaction &tx,const MqlTradeRequest &req,const MqlTradeResult &res) { if(tx.type != TRADE_TRANSACTION_DEAL_ADD) return; HistoryOrderGetInteger(tx.deal,ORDER_MAGIC); }',
  'void OnTradeTransaction(const MqlTradeTransaction &tx,const MqlTradeRequest &req,const MqlTradeResult &res) { if(tx.type != TRADE_TRANSACTION_DEAL_ADD) return; OrderSend(req,res); }'
]) assert.throws(() => build([{ ...components[1], source }]), /Portfolio compatibility/);

// Exercise the actual persistence tool with no database or external services:
// neither creation nor rebalance may reach persistence without compile proof.
const gateDir = mkdtempSync(join(tmpdir(), "tiro-portfolio-activation-"));
const client = new Client({ name: "portfolio-activation-contract", version: "1.0.0" });
try {
  await client.connect(new StdioClientTransport({
    command: process.execPath,
    args: [join(root, "openclaw/plugins/tiro-tools/server.mjs")],
    env: { ...process.env, POSTGRES_DSN: "", TIRO_DOTENV_PATH: join(gateDir, "no-env"), TIRO_WORKSPACE_ROOT: root, TIRO_LOCAL_WORK_ROOT: gateDir }
  }));
  const base = { portfolio_name: "Contract", components: [{ strategy_id: "MANUAL" }], persist_db: true };
  for (const [extra, expected] of [
    [{}, /requires successful MT5 compile diagnostics/],
    [{ compile_diagnostics: { skipped: true } }, /requires successful MT5 compile diagnostics/],
    [{ compile_diagnostics: { ok: true, skipped: true }, expected_source_sha256: "a".repeat(64) }, /requires successful MT5 compile diagnostics/],
    [{ compile_diagnostics: { ok: true } }, /requires the compiled source hash/],
    [{ compile_diagnostics: { ok: true }, expected_source_sha256: "   " }, /requires the compiled source hash/],
    [{ compile_diagnostics: { ok: true }, expected_source_sha256: "not-a-sha256" }, /requires the compiled source hash/],
    [{ operation: "rebalance", action_id: "test", strategy_id: "P", variant_id: "P_V2", rebalance_context: { previous_variant_id: "P_V1" } }, /rebalance activation requires successful MT5 compile diagnostics/]
  ]) {
    const result = await client.callTool({ name: "portfolio.write_ea", arguments: { ...base, ...extra } });
    const text = result.content.filter((part) => part.type === "text").map((part) => part.text).join("\n");
    assert.match(text, expected);
  }
} finally {
  await client.close();
  assert.equal(dirname(gateDir), resolve(tmpdir()));
  rmSync(gateDir, { recursive: true, force: true });
}

// Optional real MT5 compilation. All build products are confined to a fresh
// temporary directory and removed even when the compiler fails.
if (process.argv.includes("--compile")) {
  const editor = process.env.MT5_METAEDITOR_PATH || "C:/Program Files/MetaTrader 5/MetaEditor64.exe";
  assert.ok(existsSync(editor), "MT5 compiler is required for --compile");
  const dir = mkdtempSync(join(tmpdir(), "tiro-portfolio-isolation-"));
  try {
    const sourcePath = join(dir, "portfolio.mq5");
    const logPath = join(dir, "compile.log");
    writeFileSync(sourcePath, assembled);
    const compiled = spawnSync(editor, [`/compile:${sourcePath}`, `/log:${logPath}`], { windowsHide: true, timeout: 45000 });
    if (compiled.error) throw compiled.error;
    let log = "";
    for (let attempt = 0; attempt < 15; attempt++) {
      if (existsSync(logPath)) {
        const data = readFileSync(logPath);
        log = data.toString(data[0] === 0xff ? "utf16le" : "utf8");
        if (/Result:/.test(log)) break;
      }
      await delay(1000);
    }
    assert.match(log, /0 errors, 0 warnings/, log);
    assert.ok(existsSync(join(dir, "portfolio.ex5")), "compiler must produce the EA");
  } finally {
    assert.equal(dirname(dir), resolve(tmpdir()));
    rmSync(dir, { recursive: true, force: true });
  }
}
console.log(JSON.stringify({ ok: true, scoped_manual_guards: true, canonical_transaction_dispatch: true, unsafe_patterns_blocked: true, compiled: process.argv.includes("--compile") }));
