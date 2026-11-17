import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { extractMql5Functions } from "../../services/mql5_validation/mql5_primitives.mjs";

// Execute the production helper bodies against a mixed account, without a
// terminal or broker connection. Only MQL type syntax is removed; MT5 compile
// verification remains in portfolio_isolation_contract.mjs --compile.
const runtime = readFileSync(new URL("../../templates/mql5/portfolio_runtime.mq5", import.meta.url), "utf8");
const functions = extractMql5Functions(runtime.replace("virtual bool OrderSend", "bool OrderSend"));
function executable(source) {
  const open = source.indexOf("{");
  const signature = source.slice(0, open).match(/\b(\w+)\s*\(([^)]*)\)/);
  const args = signature[2].split(",").map((arg) => arg.trim().split(/[\s&]+/).at(-1)).join(",");
  const body = source.slice(open)
    .replace(/\((?:ulong|int)\)/g, "")
    .replace(/MqlTradeRequest scoped = request;/g, "let scoped = {...request};")
    .replace(/\b(?:ulong|long|int|double|string|bool)\s+(\w+)\s*=/g, "let $1 =")
    .replace(/CTrade::OrderSend/g, "nativeSend");
  return `function ${signature[1]}(${args}) ${body}`;
}
const positions = [
  { ticket: 101, magic: 4321, symbol: "EURUSD", comment: "B" },
  { ticket: 102, magic: 4321, symbol: "EURUSD", comment: "A" },
  { ticket: 103, magic: 9999, symbol: "EURUSD", comment: "A" },
  { ticket: 104, magic: 4321, symbol: "USDJPY", comment: "A" },
  { ticket: 105, magic: 4321, symbol: "EURUSD", comment: "A" }
];
const orders = positions.map((position) => ({ ...position, ticket: position.ticket + 100 }));
let selectedPosition;
let selectedOrder;
const sent = [];
const context = {
  PortfolioMagic: 4321, m_owner_symbol: "EURUSD", m_owner_comment: "A",
  PositionsTotal: () => positions.length, OrdersTotal: () => orders.length,
  PositionSelectByTicket: (ticket) => Boolean(selectedPosition = positions.find((p) => p.ticket === ticket)),
  OrderSelect: (ticket) => Boolean(selectedOrder = orders.find((o) => o.ticket === ticket)),
  PositionGetTicket: (index) => (selectedPosition = positions[index])?.ticket || 0,
  OrderGetTicket: (index) => (selectedOrder = orders[index])?.ticket || 0,
  PositionGetInteger: (property) => selectedPosition?.[property] || 0,
  PositionGetDouble: (property) => selectedPosition?.[property] || 0,
  PositionGetString: (property) => selectedPosition?.[property] || "",
  OrderGetInteger: (property) => selectedOrder?.[property] || 0,
  OrderGetDouble: (property) => selectedOrder?.[property] || 0,
  OrderGetString: (property) => selectedOrder?.[property] || "",
  nativeSend: (request) => { sent.push({ ...request }); return true; }
};
context.ZeroMemory = (value) => { for (const key of Object.keys(value)) delete value[key]; };
context.TRADE_RETCODE_INVALID_ORDER = 10035;
context.HistoryOrderGetInteger = (ticket, property) => orders.find((order) => order.ticket === ticket)?.[property] || 0;
context.HistoryOrderGetString = (ticket, property) => orders.find((order) => order.ticket === ticket)?.[property] || "";
context.TRADE_TRANSACTION_DEAL_ADD = "DEAL_ADD";
for (const kind of ["POSITION", "ORDER"]) {
  for (const property of ["MAGIC", "SYMBOL", "COMMENT", "TICKET"]) context[`${kind}_${property}`] = property.toLowerCase();
}
for (const action of ["DEAL", "PENDING", "SLTP", "CLOSE_BY", "MODIFY", "REMOVE"]) context[`TRADE_ACTION_${action}`] = action;
const names = [
  "TiroPortfolioSelectedPositionOwned", "TiroPortfolioSelectedOrderOwned",
  "TiroPortfolioOwnPosition", "TiroPortfolioOwnOrder", "TiroPortfolioPositionGetTicket", "TiroPortfolioOrderGetTicket",
  "TiroPortfolioPositionsTotal", "TiroPortfolioOrdersTotal", "TiroPortfolioPositionSelect", "TiroPortfolioPositionSelectByTicket",
  "TiroPortfolioOrderSelect", "TiroPortfolioPositionGetSymbol", "TiroPortfolioOwnTransaction", "TiroDeny", "OrderSend"
];
const getters = ["TiroPortfolioPositionGetInteger", "TiroPortfolioPositionGetString", "TiroPortfolioOrderGetInteger", "TiroPortfolioOrderGetString"];
const snippets = names.map((name) => executable(functions.get(name).source));
for (const name of getters) {
  // Choose the value-returning overload; the bool/output overload is compiled
  // by MetaEditor along with the rest of the generated EA.
  snippets.push(executable(runtime.match(new RegExp(`(?:long|string) ${name}\\([^)]*\\)\\s*\\{[^}]*\\}`))[0]));
}
runInNewContext(snippets.join("\n"), context);
const scope = ["EURUSD", "A"];
context.PositionSelectByTicket(101);
context.OrderSelect(201);
assert.equal(context.TiroPortfolioPositionsTotal(...scope), 2);
assert.equal(context.TiroPortfolioOrdersTotal(...scope), 2);
assert.equal(selectedPosition.ticket, 101, "counting restores the previous selection");
assert.equal(selectedOrder.ticket, 201);
assert.equal(context.TiroPortfolioPositionGetInteger(...scope, "magic"), 0, "stale foreign selections cannot be read");
assert.equal(context.TiroPortfolioOrderGetString(...scope, "comment"), "");
assert.equal(context.TiroPortfolioPositionGetTicket(...scope, 0), 102);
assert.equal(context.TiroPortfolioPositionGetTicket(...scope, 1), 105);
assert.equal(context.TiroPortfolioPositionGetTicket(...scope, 2), 0);
assert.equal(context.TiroPortfolioPositionGetTicket(...scope, -1), 0);
assert.equal(context.TiroPortfolioOrderGetTicket(...scope, 0), 202);
assert.equal(context.TiroPortfolioOrderGetTicket(...scope, 1), 205);
assert.equal(context.TiroPortfolioPositionSelect(...scope, "EURUSD"), true);
assert.equal(selectedPosition.ticket, 102, "symbol selection skips another component's first position");
assert.equal(context.TiroPortfolioPositionSelect(...scope, "USDJPY"), false);
for (const ticket of [101, 103, 104, 999]) assert.equal(context.TiroPortfolioPositionSelectByTicket(...scope, ticket), false);
assert.equal(context.TiroPortfolioPositionSelectByTicket(...scope, 102), true);
assert.equal(context.TiroPortfolioPositionGetInteger(...scope, "magic"), 4321);
assert.equal(context.TiroPortfolioPositionGetString(...scope, "comment"), "A");
assert.equal(context.TiroPortfolioOwnTransaction({ type: "DEAL_ADD", order: 202 }, ...scope), true);
for (const order of [201, 203, 204]) assert.equal(context.TiroPortfolioOwnTransaction({ type: "DEAL_ADD", order }, ...scope), false);

const request = (overrides) => ({ action: "DEAL", symbol: "EURUSD", position: 0, position_by: 0, order: 0, magic: 999, comment: "legacy", ...overrides });
const original = request({});
assert.equal(context.OrderSend(original, {}), true);
assert.equal(sent.at(-1).magic, 4321);
assert.equal(sent.at(-1).comment, "A");
assert.equal(original.magic, 999, "scoping does not mutate the caller's request");
for (const overrides of [
  { symbol: "USDJPY" }, { position: 101 }, { action: "SLTP", position: 103 },
  { action: "CLOSE_BY", position: 102, position_by: 101 }, { action: "REMOVE", order: 201 },
  { action: "MODIFY", order: 204 }, { action: "UNSUPPORTED" }
]) assert.equal(context.OrderSend(request(overrides), {}), false, JSON.stringify(overrides));
for (const overrides of [
  { action: "PENDING" }, { position: 102 }, { action: "SLTP", position: 105 },
  { action: "CLOSE_BY", position: 102, position_by: 105 }, { action: "REMOVE", order: 202 }, { action: "MODIFY", order: 205 }
]) assert.equal(context.OrderSend(request(overrides), {}), true, JSON.stringify(overrides));
context.m_owner_symbol = "";
assert.equal(context.OrderSend(request({}), {}), false, "unconfigured trade objects fail closed");
const priorSuccess = { retcode: 10009, deal: 123, comment: "success" };
assert.equal(context.OrderSend(request({}), priorSuccess), false);
assert.equal(priorSuccess.retcode, 10035, "a rejected request cannot retain a stale success code");
assert.equal(priorSuccess.deal, undefined);
assert.match(priorSuccess.comment, /ownership guard/);
console.log(JSON.stringify({ ok: true, mixed_account_isolation: true, stale_selection_blocked: true, cross_strategy_mutations_blocked: true, entry_identity_pinned: true }));
