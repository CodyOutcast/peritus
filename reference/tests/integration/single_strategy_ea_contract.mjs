import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { spawnSync } from "node:child_process";
import { setTimeout as delay } from "node:timers/promises";
import vm from "node:vm";
import { z } from "zod";
import { buildPortfolioEaProduct, buildPortfolioEaSource } from "../../services/management_api/portfolio_ea_generator.mjs";
import { singleStrategyDefaults } from "../../services/management_api/single_strategy_ea.mjs";
import { extractMql5Functions } from "../../services/mql5_validation/mql5_primitives.mjs";
import { selectedStrategyDescriptions } from "../../services/idea_summary.mjs";

const root = resolve(".");
const canonical = readFileSync(join(root, "templates/mql5/tiro_strategy_template.mq5"), "utf8");
const runtime = readFileSync(join(root, "templates/mql5/single_strategy_validation.mq5"), "utf8");
const component = { strategy_id: "ORIGINAL", variant_id: "ORIGINAL-V2", condition_id: "ORIGINAL-EURUSD-H1",
  symbol: "EURUSD", timeframe: "H1", source: canonical, risk_percent: 1, risk_stop_fraction: 0.01, enabled: true };
const options = { templatePath: join(root, "templates/mql5/tiro_portfolio_ea_template.mq5"),
  portfolioName: "Single", portfolioStrategyId: "PORTFOLIO-SINGLE", portfolioVariantId: "PORTFOLIO-SINGLE_V1",
  generatedAt: "2026-10-30T00:00:00Z", magicNumber: 4321, components: [component] };
const product = buildPortfolioEaProduct(options);
assert.equal(product.execution, "single_strategy_original");
assert.deepEqual(product.attach_chart, { symbol: "EURUSD", timeframe: "H1" });
assert.deepEqual(product.source_defaults, { magic_number: 1234, risk_percent: 1, strategy_comment: "TEMPLATE" });
assert.equal(product.original_source_sha256, createHash("sha256").update(canonical).digest("hex"));
assert.equal(product.trade_validation.market_validation_status, "not_submitted");
const tokens = (text) => (text.match(/\/\/[^\r\n]*|\/\*[\s\S]*?\*\/|"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*'|[^\s]/g) || [])
  .filter((token) => !token.startsWith("//") && !token.startsWith("/*"));
const originalPart = product.source.slice(product.source.lastIndexOf("#include <Trade/Trade.mqh>"));
assert.deepEqual(tokens(originalPart.replace(/MetaMindSingleTrade/g, "CTrade")), tokens(canonical),
  "original code tokens and quoted defaults are preserved apart from presentation and trade bindings");
assert.equal(component.source, canonical, "the research artifact remains unchanged");
assert.doesNotMatch(product.source, /PortfolioMagic|S01_|TiroPortfolio/);
assert.ok(product.source.startsWith('#property copyright "Click here to contact us and get support."\n'));
assert.match(product.source, /^#property version "1\.0"$/m);
assert.match(product.source, /^#property link "https:\/\/www\.mql5\.com\/en\/users\/metasignalspro\/seller"$/m);
assert.match(product.source, /^#property description "Asset: EURUSD \| Time Frame: H1"$/m);
assert.match(product.source, /^#property description "MetaSignalsPro Free Expert Advisor"$/m);
assert.match(product.source, /^#property description "Trade safe\."$/m);
assert.equal((product.source.match(/^#property description /gm) || []).length, 9);
assert.equal((product.source.match(/^#property version /gm) || []).length, 1);
assert.doesNotMatch(product.source, /^\s*#property icon\b/m);
assert.deepEqual((product.source.match(/\/\/[^\r\n]*|\/\*[\s\S]*?\*\/|"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*'/g) || [])
  .filter((token) => token.startsWith("//") || token.startsWith("/*")), [], "generated source contains no comments");
assert.equal(buildPortfolioEaProduct({ ...options, generatedAt: "tomorrow" }).source, product.source, "rendering is deterministic between compile and persist");
for (const requested of [{ risk_percent: 2 }, { risk_fraction: 0.1 }, { strategy_comment: "changed" }, { enabled: false }]) {
  assert.throws(() => buildPortfolioEaProduct({ ...options, requestedComponents: [requested] }), /Single-strategy EA/);
}
assert.throws(() => buildPortfolioEaProduct({ ...options, magicNumberOverride: 4321 }), /magic_number override/);
assert.doesNotThrow(() => buildPortfolioEaProduct({ ...options, magicNumberOverride: 1234,
  requestedComponents: [{ risk_percent: 1, strategy_comment: "TEMPLATE" }] }));
assert.deepEqual(singleStrategyDefaults('input double RiskStopFraction = 0.025; const ulong MagicNumber = 55;'),
  { risk_percent: 2.5, magic_number: 55, strategy_comment: null });
assert.throws(() => buildPortfolioEaProduct({ ...options, components: [{ ...component, timeframe: "UNKNOWN" }] }), /exact symbol/);

// Raw sync/async submissions are covered too; lifecycle handlers and lexical
// trivia must stay intact, and unsupported dependencies must fail explicitly.
const raw = `/* Old identity and marketing block. */
#property copyright "Old copyright"
#property link "https://old.invalid"
#property icon "missing.ico"
#property version "2.3"
#property description "Old description"
#property strict
// CTrade OrderSend(a,b)
const string note="CTrade OrderSend(a,b) https://example.com/Tiro /* literal */";
int TiroCounter=0;
void OnTimer() { TiroCounter++; }
void OnTick(){ int/* separator */value=TiroCounter; MqlTradeRequest r={}; MqlTradeResult s={}; ::OrderSend(r,s); OrderSendAsync(r,s); }`;
const rawProduct = buildPortfolioEaProduct({ ...options, components: [{ ...component, source: raw }] });
assert.match(rawProduct.source, /::MetaMindSingleOrderSend\(r,s\); MetaMindSingleOrderSendAsync\(r,s\);/);
assert.match(rawProduct.source, /int MetaMindCounter=0;/);
assert.match(rawProduct.source, /void OnTimer\(\) \{ MetaMindCounter\+\+; \}/);
assert.match(rawProduct.source, /int +value=MetaMindCounter;/, "comment removal cannot join adjacent tokens");
assert.match(rawProduct.source, /const string note="CTrade OrderSend\(a,b\) https:\/\/example.com\/Tiro \/\* literal \*\/";/,
  "quoted strings, URLs, and identity values stay unchanged");
assert.match(rawProduct.source, /^#property strict$/m, "functional compiler properties remain intact");
assert.match(rawProduct.source, /^#property version "2\.3"$/m, "a valid existing version is retained");
assert.equal((rawProduct.source.match(/^#property version /gm) || []).length, 1);
assert.doesNotMatch(rawProduct.source, /Old copyright|old\.invalid|missing\.ico|Old description|Old identity|separator/);
assert.doesNotMatch(rawProduct.source, /^\s*#property icon\b/m, "an original icon property is removed too");
const bomProduct = buildPortfolioEaProduct({ ...options, components: [{ ...component, source: '\ufeff#property version "1.7"\nvoid OnTick(){}' }] });
assert.equal((bomProduct.source.match(/^#property version /gm) || []).length, 1, "a source BOM cannot hide an old property");
assert.match(bomProduct.source, /^#property version "1\.7"$/m);
for (const source of ['int TiroCount=0; int MetaMindCount=1; void OnTick(){}',
  'int TiroCount=0; int tiroCount=1; void OnTick(){}', 'void MetaMindSinglePreflight(){}', 'void TiroSinglePreflight(){}']) {
  assert.throws(() => buildPortfolioEaProduct({ ...options, components: [{ ...component, source }] }), /collide|reserved/);
}
for (const source of ['#include "unknown.mqh"\nvoid OnTick(){}', '#define SEND OrderSend\nvoid OnTick(){}',
  'void OnTick(){ auto send=OrderSend; }', 'class Unsafe : public CTrade {};', 'void OnTick(){ CTrade::OrderSend(r,s); }']) {
  assert.throws(() => buildPortfolioEaProduct({ ...options, components: [{ ...component, source }] }), /Single-strategy EA/);
}
for (const settings of [
  { ...options, operation: "rebalance" },
  { ...options, components: [component, { ...component, strategy_id: "OTHER", symbol: "USDJPY" }] }
]) {
  assert.equal(buildPortfolioEaProduct(settings).source, buildPortfolioEaSource(settings), "existing module generation stays byte-for-byte identical");
}

// Exercise production guard bodies with a broker simulator, rather than
// duplicating their decisions in a second implementation.
const functions = extractMql5Functions(runtime.replace(/\/\/[^\r\n]*/g, ""));
const constants = ["TRADE_ACTION_DEAL", "TRADE_ACTION_PENDING", "TRADE_ACTION_SLTP", "TRADE_ACTION_MODIFY", "TRADE_ACTION_REMOVE", "TRADE_ACTION_CLOSE_BY",
  "ORDER_TYPE_BUY", "ORDER_TYPE_SELL", "POSITION_TYPE_BUY", "POSITION_TYPE_SELL", "ACCOUNT_MARGIN_MODE", "ACCOUNT_MARGIN_MODE_RETAIL_HEDGING",
  "POSITION_TICKET", "POSITION_SYMBOL", "POSITION_VOLUME", "POSITION_TYPE", "POSITION_SL", "POSITION_TP", "ORDER_TICKET", "ORDER_PRICE_OPEN",
  "ORDER_SL", "ORDER_TP", "ORDER_PRICE_STOPLIMIT", "ORDER_TYPE_TIME", "ORDER_TIME_EXPIRATION"];
const context = Object.fromEntries(constants.map((name) => [name, name]));
Object.assign(context, { TRADE_RETCODE_ERROR: 10011, TRADE_RETCODE_DONE: 10009, TRADE_RETCODE_NO_MONEY: 10019,
  TRADE_RETCODE_NO_CHANGES: 10025 });
let position, order, selectedPosition, selectedOrder, hedging = true, checkCalls = 0, nativeCalls = 0;
let broker = { ok: true, retcode: 0, margin_free: 100, comment: "Done" };
const logs = [];
Object.assign(context, {
  ZeroMemory: (value) => { for (const key of Object.keys(value)) delete value[key]; },
  TimeCurrent: () => 1000, PrintFormat: (...args) => logs.push(args),
  AccountInfoInteger: () => hedging ? context.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING : "NETTING",
  PositionSelectByTicket: (ticket) => Boolean(selectedPosition = position?.ticket === ticket ? position : null),
  PositionSelect: (symbol) => Boolean(selectedPosition = position?.symbol === symbol ? position : null),
  PositionGetInteger: (property) => selectedPosition?.[property] ?? 0,
  PositionGetDouble: (property) => selectedPosition?.[property] ?? 0,
  PositionGetString: (property) => selectedPosition?.[property] ?? "",
  OrderSelect: (ticket) => Boolean(selectedOrder = order?.ticket === ticket ? order : null),
  OrderGetInteger: (property) => selectedOrder?.[property] ?? 0,
  OrderGetDouble: (property) => selectedOrder?.[property] ?? 0,
  OrderCheck: (request, check) => { checkCalls++; Object.assign(check, broker); return broker.ok; },
  nativeSync: () => { nativeCalls++; return true; }, nativeAsync: () => { nativeCalls++; return true; }
});
function executable(name) {
  const fn = functions.get(name).source;
  const open = fn.indexOf("{");
  const args = fn.slice(0, open).match(/\(([^)]*)\)/)[1].split(",").map((arg) => arg.trim().split(/[\s&]+/).at(-1));
  const body = fn.slice(open).replace(/\((?:ulong|datetime|ENUM_ORDER_TYPE_TIME)\)/g, "")
    .replace(/static (?:uint|string|datetime) (\w+) = ([^;]*);/g, "let $1 = $2;")
    .replace(/\b(?:MqlTradeCheckResult|ulong|uint|bool|datetime)\s+(\w+)\s*=/g, "let $1 =")
    .replace(/::OrderSendAsync/g, "nativeAsync").replace(/::OrderSend/g, "nativeSync");
  return `function ${name}(${args.join(",")})${body}`;
}
vm.runInNewContext(["MetaMindSingleReject", "MetaMindSingleReducesPosition", "MetaMindSingleUnchanged", "MetaMindSinglePreflight", "MetaMindSingleOrderSend", "MetaMindSingleOrderSendAsync"].map(executable).join("\n"), context);
const request = { action: context.TRADE_ACTION_DEAL, type: context.ORDER_TYPE_BUY, symbol: "EURUSD", volume: 1, position: 0 };
assert.equal(context.MetaMindSingleOrderSend(request, {}), true);
assert.equal(nativeCalls, 1);
for (const [retcode, reason] of [[10019, "No money"], [10014, "Invalid volume"], [10016, "Invalid stops"], [10034, "Volume limit"], [10029, "Frozen"]]) {
  broker = { ok: false, retcode, comment: reason };
  for (const send of [context.MetaMindSingleOrderSend, context.MetaMindSingleOrderSendAsync]) {
    const result = { retcode: 10009, deal: 123 };
    assert.equal(send(request, result), false);
    assert.equal(result.retcode, retcode);
    assert.equal(result.deal, undefined, "a rejected request cannot retain a stale successful fill");
  }
}
assert.equal(nativeCalls, 1, "invalid requests never reach native submission");
broker = { ok: true, retcode: 10019, comment: "No money" };
assert.equal(context.MetaMindSingleOrderSend(request, {}), false, "boolean success is not sufficient if the check retcode rejects the request");
broker = { ok: true, retcode: 0, margin_free: -1, comment: "Done" };
assert.equal(context.MetaMindSingleOrderSend({ ...request, action: context.TRADE_ACTION_PENDING }, {}), false);
position = { ticket: 5, symbol: "EURUSD", [context.POSITION_SYMBOL]: "EURUSD", [context.POSITION_VOLUME]: 1,
  [context.POSITION_TYPE]: context.POSITION_TYPE_SELL, [context.POSITION_TICKET]: 5,
  [context.POSITION_SL]: 1.1, [context.POSITION_TP]: 1.0 };
broker = { ok: false, retcode: 10019, comment: "No money" };
const previousCheckCalls = checkCalls;
for (const action of [context.TRADE_ACTION_REMOVE, context.TRADE_ACTION_CLOSE_BY]) {
  assert.equal(context.MetaMindSingleOrderSend({ ...request, action }, {}), true);
}
assert.equal(context.MetaMindSingleOrderSend({ ...request, position: 5 }, {}), true, "closing a hedged position remains possible without free margin");
hedging = false;
assert.equal(context.MetaMindSingleOrderSend(request, {}), true, "netting reductions also bypass entry margin checks");
assert.equal(checkCalls, previousCheckCalls + 4, "exits still receive broker validity checks, without being blocked by entry margin failures");
broker = { ok: false, retcode: 10014, comment: "Invalid volume" };
assert.equal(context.MetaMindSingleOrderSend({ ...request, position: 5, volume: 0.00001 }, {}), false, "invalid partial-close volumes are rejected before submission");
broker = { ok: false, retcode: 10019, comment: "No money" };
assert.equal(context.MetaMindSingleOrderSend({ ...request, volume: 2 }, {}), false, "a netting reversal with added exposure requires validation");
assert.equal(context.MetaMindSingleOrderSend({ ...request, position: 5, type: context.ORDER_TYPE_SELL }, {}), false, "same-direction additions are not exits");
const result = {};
assert.equal(context.MetaMindSingleOrderSend({ ...request, action: context.TRADE_ACTION_SLTP, position: 5, sl: 1.1, tp: 1.0 }, result), false);
assert.equal(result.retcode, 10025, "unchanged stops are skipped without an invalid broker request");
assert.equal(request.volume, 1, "validation never resizes caller volume");
assert.ok(logs.length > 0);

// Run the actual MCP render handler with in-memory database/artifact adapters.
// This covers the path the worker uses, including provenance and compile hash
// enforcement, without creating products in the operational database.
const toolsSource = readFileSync(join(root, "openclaw/plugins/tiro-tools/server.mjs"), "utf8").replace(/\r\n/g, "\n");
const instrumentStart = toolsSource.indexOf("function instrumentMt5TesterEvidence(");
const instrumentEnd = toolsSource.indexOf("\nfunction listDirectFilesByExtension", instrumentStart);
const instrument = vm.runInNewContext(`${toolsSource.slice(instrumentStart, instrumentEnd)}\ninstrumentMt5TesterEvidence`, { safeId: (value) => value });
const instrumented = instrument(`${product.source}\ndouble OnTester(){return 7.0;}`, "fixture");
assert.match(instrumented, /double MetaMindOriginalOnTester\(\)/);
assert.match(instrumented, /return\(MetaMindOriginalOnTester\(\)\)/);
assert.match(instrumented, /void MetaMindWriteTesterEvidence\(\)/);
assert.doesNotMatch(instrumented, /TiroWriteTester|TiroOriginalOnTester/);
assert.match(instrumented, /FolderCreate\("TiroEvidence",FILE_COMMON\)/, "evidence storage protocol remains compatible");
assert.equal(instrument(instrumented, "again"), instrumented, "instrumentation is idempotent");
assert.match(instrument(canonical, "legacy"), /void TiroWriteTesterEvidence\(\)/, "other compile paths keep their existing harness");
const resolverStart = toolsSource.indexOf("async function resolvePortfolioComponents(");
const resolverEnd = toolsSource.indexOf('\nregisterTool(', resolverStart);
const toolStart = toolsSource.indexOf('registerTool(\n  "portfolio.write_ea",');
assert.ok(toolStart >= 0 && resolverStart >= 0);
const toolEnd = toolsSource.indexOf("\nfunction isUsEquityIndexSymbol", toolStart);
const virtualFiles = new Map();
let handler, queries = [];
const originalHash = createHash("sha256").update(canonical).digest("hex");
const exactRow = { strategy_id: component.strategy_id, variant_id: component.variant_id, condition_id: component.condition_id,
  strategy_name: "Original", strategy_family: "momentum", result_status: "active", asset: "EURUSD", timeframe: "H1",
  final_mq5_cos_uri: "fixture://original", final_mq5_sha256: originalHash,
  source_hypothesis: "Original economic hypothesis.",source_logic_summary:"Other asset's latest summary.",source_rule_summary:"Other asset's latest rule.",
  result_metadata_json:{logic_summary:"Selected EURUSD implementation.",rule_summary:"Selected EURUSD rule."} };
const db = { query: async (sql, args) => { queries.push({ sql, args }); return { rowCount: 1, rows: [exactRow] }; } };
const serverContext = {
  z, registerTool: (name, schema, callback) => { handler = callback; }, withDb: async (callback) => callback(db),
  downloadTextFromCosUri: async () => canonical, sha256Text: (text) => createHash("sha256").update(text).digest("hex"),
  sourceRiskFraction: () => 0.01, sourceRiskStopFraction: () => 0.01, sourceStopLossFraction: () => 0.01,
  cleanMq5Comment: (value, fallback) => value || fallback, buildPortfolioEaProduct, selectedStrategyDescriptions,
  portfolioStrategyIdFrom: () => "PORTFOLIO-FIXTURE", portfolioVariantIdFrom: () => "PORTFOLIO-FIXTURE_V1",
  plainObject: (value) => value || {}, nowIso: () => "2026-10-30T00:00:00Z", join, workspaceRoot: root,
  localWorkRoot: "fixture", defaultBrokerProfile: () => ({}), defaultDataPolicy: () => ({}),
  buildSourceReadinessAttestation: (value) => value, writeText: (path, body) => virtualFiles.set(path, body),
  writeJson: (path, body) => virtualFiles.set(path, body), localArtifact: (path) => path,
  ok: (data) => ({ ok: true, data }), fail: (error) => { throw new Error(error); }
};
vm.runInNewContext(`${toolsSource.slice(resolverStart, resolverEnd)}\n${toolsSource.slice(toolStart, toolEnd)}`, serverContext);
const toolRequest = { operation: "create", portfolio_name: "Fixture", components: [{ strategy_id: component.strategy_id,
  variant_id: component.variant_id, condition_id: component.condition_id }], persist_db: false };
const rendered = await handler(toolRequest);
assert.equal(rendered.data.execution, "single_strategy_original");
assert.equal(rendered.data.attach_chart.symbol, "EURUSD");
assert.equal(virtualFiles.get(rendered.data.metadata_path).magic_number, 1234, "generic portfolio magic must not leak into source metadata");
assert.equal(virtualFiles.get(rendered.data.metadata_path).intended_timeframe, "H1");
assert.equal(virtualFiles.get(rendered.data.metadata_path).hypothesis,"Original economic hypothesis.");
assert.equal(virtualFiles.get(rendered.data.metadata_path).logic_summary,"Selected EURUSD implementation.");
assert.equal(virtualFiles.get(rendered.data.metadata_path).rule_summary,"Selected EURUSD rule.");
assert.equal(virtualFiles.get(rendered.data.mq5_path).trimEnd(), product.source.trimEnd());
assert.deepEqual(Array.from(queries[0].args), [component.strategy_id, component.variant_id, component.condition_id]);
await handler({ ...toolRequest, magic_number: 4321, magic_number_explicit: false, expected_source_sha256: rendered.data.mq5_sha256 });
await assert.rejects(handler({ ...toolRequest, magic_number: 4321 }), /magic_number override/);
await assert.rejects(handler({ ...toolRequest, expected_source_sha256: "0".repeat(64) }), /changed after compilation/);
await assert.rejects(handler({ ...toolRequest, persist_db: true }), /successful MT5 compile/);
await assert.rejects(handler({ ...toolRequest, persist_db: true, compile_diagnostics: { ok: true } }), /compiled source hash/);
exactRow.final_mq5_sha256 = "0".repeat(64);
await assert.rejects(handler(toolRequest), /differs from its approved result/);
exactRow.final_mq5_sha256 = originalHash;

// The manual endpoint records whether magic was actually requested, and the
// worker preserves that distinction through both render and activation.
const apiSource = readFileSync(join(root, "services/management_api/server.mjs"), "utf8").replace(/\r\n/g, "\n");
const apiStart = apiSource.indexOf("function portfolioEaComponentInput(");
const apiEnd = apiSource.indexOf("\nfunction enqueuePortfolioEaGeneration", apiStart);
const normalize = vm.runInNewContext(`${apiSource.slice(apiStart, apiEnd)}\nnormalizePortfolioEaRequest`, {
  compactObject: (value) => value, validationError: (message) => new Error(message),
  sha256Text: () => "abc123", nowIso: () => "2026-10-30T00:00:00Z"
});
assert.equal(normalize({ components: toolRequest.components }).magic_number_explicit, false);
assert.equal(normalize({ components: toolRequest.components, magic_number: 4321 }).magic_number_explicit, false,
  "the frontend's default portfolio magic is not a single-source override");
assert.equal(normalize({ components: toolRequest.components, magicNumber: 1234 }).magic_number_explicit, true);
assert.equal(normalize({ components: [...toolRequest.components, { strategy_id: "OTHER" }], magic_number: 4321 }).magic_number_explicit, true,
  "multi-strategy magic behavior remains unchanged");
const displayName = "RecencyWeightedImpulseMomentum";
const displaySource = canonical.replace('StrategyComment = "TEMPLATE"', `StrategyComment = "${displayName}"`);
const displayComponent = { ...component, strategy_name: displayName, source: displaySource };
const displayRequest = { ...toolRequest.components[0], strategy_comment: "RecencyWeightedImpulseMoment..." };
assert.doesNotThrow(() => buildPortfolioEaProduct({ ...options, components: [displayComponent], requestedComponents: [displayRequest] }));
assert.equal(buildPortfolioEaProduct({ ...options, components: [displayComponent], requestedComponents: [displayRequest] }).components[0].strategy_comment,
  displayName, "a shortened frontend label must not replace the original trade comment");
const runner = readFileSync(join(root, "services/autonomous_loop/runner.mjs"), "utf8").replace(/\r\n/g, "\n");
const definition = (name) => {
  const start = runner.indexOf(`function ${name}(`);
  return runner.slice(start, runner.indexOf("\nfunction ", start + 1));
};
const metadata = virtualFiles.get(rendered.data.metadata_path);
const spec = vm.runInNewContext(`${definition("portfolioEvidenceRefreshSpec")}\nportfolioEvidenceRefreshSpec`, {
  localWorkRoot: "fixture", join, readJson: () => metadata, existsSync: () => true,
  resolveWorkspacePath: (value) => value, readText: () => product.source,
  portfolioEvidenceSpecMarketValue: (value) => value, normalizeMt5Date: (value) => value,
  portfolioEvidenceTargetDate: () => "2026.10.30"
});
const refreshed = spec({ strategy_id: "P", variant_id: "P_V1", payload: { symbol: "BTCUSD", timeframe: "M5" } }, {});
assert.equal(refreshed.symbol, "EURUSD", "single EA evidence must not inherit a generic portfolio chart");
assert.equal(refreshed.timeframe, "H1");
assert.equal((runner.match(/magic_number_explicit: payload\.magic_number_explicit === true/g) || []).length, 2);

// Compile the actual product and native raw-order wrappers with MetaEditor.
// Every artifact is scoped to a verified fresh temp directory and removed.
if (process.argv.includes("--compile")) {
  const editor = process.env.MT5_METAEDITOR_PATH || "C:/Program Files/MetaTrader 5/MetaEditor64.exe";
  assert.ok(existsSync(editor), "MetaEditor is required for --compile");
  const dir = mkdtempSync(join(tmpdir(), "tiro-single-ea-"));
  try {
    for (const [name, source] of [["single", product.source], ["raw", rawProduct.source], ["tester", instrumented]]) {
      const path = join(dir, `${name}.mq5`), logPath = join(dir, `${name}.log`);
      writeFileSync(path, source);
      const compiled = spawnSync(editor, [`/compile:${path}`, `/log:${logPath}`], { windowsHide: true, timeout: 45000 });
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
      assert.ok(existsSync(join(dir, `${name}.ex5`)));
    }
  } finally {
    assert.equal(dirname(dir), resolve(tmpdir()));
    rmSync(dir, { recursive: true, force: true });
  }
}
console.log(JSON.stringify({ ok: true, original_logic_preserved: true, single_dispatch: true, multi_strategy_unchanged: true,
  invalid_trades_not_sent: true, exits_not_margin_blocked: true, compiled: process.argv.includes("--compile") }));
