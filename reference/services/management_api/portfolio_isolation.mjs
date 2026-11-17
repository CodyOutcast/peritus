import { extractMql5Functions } from "../mql5_validation/mql5_primitives.mjs";

const SCOPED_APIS = new Set([
  "PositionsTotal", "PositionGetTicket", "PositionGetSymbol", "PositionSelect", "PositionSelectByTicket",
  "PositionGetInteger", "PositionGetDouble", "PositionGetString",
  "OrdersTotal", "OrderGetTicket", "OrderSelect", "OrderGetInteger", "OrderGetDouble", "OrderGetString",
  "Symbol", "Period", "Digits", "Point"
]);
const SUPPORTED_EVENTS = new Set(["OnInit", "OnDeinit", "OnTick", "OnTradeTransaction"]);
const NATIVE_EVENTS = new Set([...SUPPORTED_EVENTS, "OnStart", "OnTimer", "OnTrade", "OnBookEvent", "OnChartEvent", "OnTester", "OnTesterInit", "OnTesterPass", "OnTesterDeinit", "OnCalculate"]);
const SHARED_STATE_API = /\b(?:OrderSend(?:Async)?|MqlTradeRequest|History(?:Select(?:ByPosition)?|Order(?:Select|GetTicket|Get(?:Integer|Double|String))|OrdersTotal|Deal(?:Select|GetTicket|Get(?:Integer|Double|String))|DealsTotal)|GlobalVariable(?:Check|Time|Del|Get|Name|Set|SetOnCondition|Temp)|GlobalVariables(?:Total|Flush|DeleteAll)|File(?:Open|Close|Read(?:Array|Bool|Datetime|Double|Float|Integer|Long|Number|String|Struct)|Write(?:Array|Double|Float|Integer|Long|String|Struct)?|Seek|Tell|Size|Flush|Delete|Copy|Move|FindFirst|FindNext|FindClose|IsEnding|IsLineEnding|IsExist|GetInteger|GetString|Save|Load)|ExpertRemove|ChartSet\w+|ChartApplyTemplate|EventSet\w+|EventKillTimer)\b/;

// This is a bounded adapter, not an MQL interpreter. Unknown ways to reach shared
// account state must be reviewed rather than silently attested as portfolio safe.
export function isolatePortfolioComponent(source, component) {
  source = normalizeLiteralDefines(source);
  const code = maskMqlNonCode(source);
  const reject = (message) => {
    throw new Error(`Portfolio compatibility: ${component.strategy_id || component.strategy_name}: ${message}`);
  };
  if (/\b(?:TiroPortfolio\w*|PortfolioMagic)\b/.test(code)) reject("source uses reserved portfolio identifiers.");
  if (/^\s*#\s*(?:define|undef|import|include|if|ifdef|ifndef|elif|else|endif)\b/m.test(code.replace(/^\s*#\s*include\s+<Trade\/Trade\.mqh>\s*$/gm, ""))) {
    reject("custom includes, imports, nonliteral macros, and conditional compilation require an explicit portfolio adapter.");
  }
  if (/\b(?:class|struct|CPositionInfo|COrderInfo|CHistoryOrderInfo|CDealInfo)\b/.test(code)) {
    reject("custom types or account-access classes require an explicit portfolio adapter.");
  }
  for (const match of code.matchAll(/\b(?:void|int|double|bool|long)\s+(On[A-Z]\w*)\s*\(/g)) {
    if (NATIVE_EVENTS.has(match[1]) && !SUPPORTED_EVENTS.has(match[1])) reject(`${match[1]} is not supported by portfolio dispatch.`);
  }

  let accountCode = code;
  if (/\bvoid\s+OnTradeTransaction\s*\(/.test(code)) {
    const handler = extractMql5Functions(code).get("OnTradeTransaction");
    const handlerCode = handler?.source;
    const transactionName = handlerCode?.match(/MqlTradeTransaction\s*&?\s*(\w+)/)?.[1];
    if (!handler || !transactionName || !dealAddOnlyHandler(handlerCode, transactionName)
      || [...handlerCode.matchAll(/\bTRADE_TRANSACTION_\w+\b/g)].some((match) => match[0] !== "TRADE_TRANSACTION_DEAL_ADD")) {
      reject("custom OnTradeTransaction requires review; use a DEAL_ADD-only handler or the approved trade-transaction helper.");
    }
    const start = code.indexOf(handler.source);
    // The dispatcher establishes ownership of trans.order before calling this
    // handler. Permit direct reads of that order/deal, keeping other history
    // enumeration and raw requests subject to the normal gate.
    let safeHandler = handlerCode.slice(0, handlerCode.indexOf("{")).replace(/[^\r\n]/g, " ") + handlerCode.slice(handlerCode.indexOf("{"));
    const scopedHistory = new RegExp(`\\b(?:HistoryOrderGet(?:Integer|Double|String)\\s*\\(\\s*${transactionName}\\s*\\.\\s*order|HistoryDealGet(?:Integer|Double|String)\\s*\\(\\s*${transactionName}\\s*\\.\\s*deal)\\s*,[^()]*\\)`, "g");
    safeHandler = safeHandler.replace(scopedHistory, (call) => call.replace(/[^\r\n]/g, " "));
    accountCode = code.slice(0, start) + safeHandler + code.slice(start + handler.source.length);
  }
  const unsupported = accountCode.match(SHARED_STATE_API);
  if (unsupported) reject(`${unsupported[0].replace(/\s*\($/, "")} accesses shared state or lifecycle outside the supported adapter.`);
  // Scoping changes the actual magic/comment. A legacy comparison to another
  // constant could otherwise suppress exits or defeat an exposure guard.
  const ownershipAccessors = [];
  for (const [property, expected] of [["MAGIC", "Magic"], ["COMMENT", "StrategyComment"]]) {
    const accessor = new RegExp(`\\b(?:Position|Order)Get(?:Integer|String)\\s*\\(\\s*(?:POSITION|ORDER)_${property}\\s*\\)`, "g");
    for (const match of accountCode.matchAll(accessor)) {
      const before = accountCode.slice(0, match.index);
      const after = accountCode.slice(match.index + match[0].length);
      const diagnosticRead = /\b(?:Print|PrintFormat)\s*\([^;{}]*$/.test(before);
      if (!diagnosticRead && !new RegExp(`^[\\s)]*[!=]=[\\s(]*${expected}\\b`).test(after)
        && !new RegExp(`\\b${expected}[\\s)]*[!=]=[\\s(]*$`).test(before)) {
        reject(`${property} ownership comparisons must use ${expected}; other identity logic requires review.`);
      }
      ownershipAccessors.push([match.index, match.index + match[0].length]);
    }
  }
  for (const match of accountCode.matchAll(/\b(?:POSITION|ORDER)_(?:MAGIC|COMMENT)\b/g)) {
    if (!ownershipAccessors.some(([start, end]) => start <= match.index && match.index < end)) {
      reject("indirect magic/comment property access requires review; use direct Magic and StrategyComment comparisons.");
    }
  }

  const trades = [];
  for (const match of code.matchAll(/\bCTrade\b/g)) {
    const declaration = code.slice(match.index).match(/^CTrade\s+([A-Za-z_]\w*)\s*;/);
    const before = code.slice(0, match.index);
    const depth = [...before].reduce((n, char) => n + (char === "{" ? 1 : char === "}" ? -1 : 0), 0);
    if (!declaration || depth !== 0) reject("CTrade must be a simple global object so its ownership context can be initialized.");
    trades.push(declaration[1]);
  }
  // Insert scope arguments without touching comments, strings, or nested calls.
  const edits = [];
  for (const match of code.matchAll(/\b([A-Za-z_]\w*)\s*\(/g)) {
    if (!SCOPED_APIS.has(match[1])) continue;
    if (/(?:\.|::)\s*$/.test(code.slice(0, match.index))) reject(`member access to ${match[1]} is not supported.`);
    if (/\b(?:bool|int|long|ulong|double|string)\s*$/.test(code.slice(0, match.index))) reject(`source shadows native ${match[1]}.`);
    const open = match.index + match[0].lastIndexOf("(");
    const hasArguments = code.slice(open + 1).trimStart()[0] !== ")";
    const scope = match[1] === "Period" ? "PERIOD_CURRENT" : "_Symbol, StrategyComment";
    edits.push({ start: match.index, end: open + 1, text: `TiroPortfolio${match[1]}(${scope}${hasArguments ? ", " : ""}` });
  }
  // Reject non-call references that could alias a native API and bypass scoping.
  for (const name of SCOPED_APIS) {
    const references = [...code.matchAll(new RegExp(`\\b${name}\\b`, "g"))];
    if (references.some((match) => !edits.some((edit) => edit.start === match.index))) reject(`indirect reference to ${name} is not supported.`);
  }
  let adapted = source;
  for (const edit of edits.reverse()) adapted = adapted.slice(0, edit.start) + edit.text + adapted.slice(edit.end);
  return { source: adapted, trades };
}

export function maskMqlNonCode(source) {
  return source.replace(
    /\/\/[^\r\n]*|\/\*[\s\S]*?\*\/|"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*'/g,
    (token) => token.replace(/[^\r\n]/g, " ")
  );
}

function dealAddOnlyHandler(code, name) {
  const body = code.slice(code.indexOf("{") + 1, code.lastIndexOf("}")).trim();
  const firstIf = body.match(/^if\s*\(/);
  if (!firstIf) return false;
  let depth = 1;
  let end = firstIf[0].length;
  for (; end < body.length; end++) {
    if (body[end] === "(") depth++;
    if (body[end] === ")" && --depth === 0) break;
  }
  if (depth) return false;
  const condition = body.slice(firstIf[0].length, end).replace(/[()\s]/g, "");
  const tail = body.slice(end + 1).trim();
  const comparison = (operator) => [`${name}.type${operator}TRADE_TRANSACTION_DEAL_ADD`, `TRADE_TRANSACTION_DEAL_ADD${operator}${name}.type`];
  if (!condition.includes("&&") && condition.split("||").some((part) => comparison("!=").includes(part))) {
    return /^(?:return\s*;|\{\s*return\s*;\s*\})/.test(tail);
  }
  if (condition.includes("||") || !condition.split("&&").some((part) => comparison("==").includes(part)) || tail[0] !== "{") return false;
  depth = 1;
  for (let i = 1; i < tail.length; i++) {
    if (tail[i] === "{") depth++;
    if (tail[i] === "}" && --depth === 0) return !tail.slice(i + 1).trim();
  }
  return false;
}

// Literal object-like defines can become ordinary slot-local constants. Leave
// expressions/function-like macros for review; never change conditional builds.
function normalizeLiteralDefines(source) {
  const code = maskMqlNonCode(source);
  if (/^\s*#\s*(?:if|ifdef|ifndef|elif|else|endif)\b/m.test(code)) return source;
  const edits = [];
  for (const match of code.matchAll(/^[ \t]*#\s*define\b[^\r\n]*/gm)) {
    const line = source.slice(match.index, match.index + match[0].length);
    const literal = line.match(/^\s*#\s*define\s+([A-Za-z_]\w*)[ \t]+([+-]?(?:0[xX][\da-fA-F]+|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)|true|false|"(?:\\.|[^"\\])*")[ \t]*(?:\/\/.*)?$/);
    if (!literal) continue;
    const [, name, value] = literal;
    const type = value.startsWith('"') ? "string" : /^(?:true|false)$/.test(value) ? "bool"
      : /[.eE]/.test(value.replace(/^[+-]?0[xX][\da-fA-F]+$/, "0")) ? "double"
      : Number(value) >= -2147483648 && Number(value) <= 2147483647 ? "int" : "long";
    edits.push({ start: match.index, end: match.index + match[0].length, text: `const ${type} ${name} = ${value};` });
  }
  for (const edit of edits.reverse()) source = source.slice(0, edit.start) + edit.text + source.slice(edit.end);
  return source;
}
