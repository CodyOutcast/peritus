import { readFileSync } from "node:fs";
import { isolatePortfolioComponent, maskMqlNonCode } from "./portfolio_isolation.mjs";
import { buildSingleStrategyEaProduct } from "./single_strategy_ea.mjs";

// Keep the existing module assembler stable for rebalances and multi-strategy
// products. Only a newly created, single-component product uses the original EA.
export function buildPortfolioEaProduct(options) {
  if ((options.operation || "create") === "create" && options.components?.length === 1) {
    return buildSingleStrategyEaProduct({ component: options.components[0],
      requestedComponent: options.requestedComponents?.[0], magicNumberOverride: options.magicNumberOverride });
  }
  return { source: buildPortfolioEaSource(options), execution: "slot_modules",
    attach_chart: { symbol: "BTCUSD", timeframe: "M5" }, components: options.components };
}

const EVENT_NAMES = new Set(["OnInit", "OnDeinit", "OnTick", "OnTradeTransaction"]);
const MT5_TIMEFRAMES = new Set([
  "M1", "M2", "M3", "M4", "M5", "M6", "M10", "M12", "M15", "M20", "M30",
  "H1", "H2", "H3", "H4", "H6", "H8", "H12", "D1", "W1", "MN1"
]);
const GLOBAL_DECLARATION_TYPES = [
  "bool",
  "char",
  "uchar",
  "short",
  "ushort",
  "int",
  "uint",
  "long",
  "ulong",
  "float",
  "double",
  "string",
  "datetime",
  "color",
  "ENUM_TIMEFRAMES",
  "CTrade",
  "MqlDateTime",
  "MqlTick",
  "MqlRates",
  "MqlTradeTransaction",
  "MqlTradeRequest",
  "MqlTradeResult",
  "SignalDirection"
];
const RESERVED_IDENTIFIERS = new Set([
  "true",
  "false",
  "ArraySetAsSeries",
  "Ask",
  "Bid",
  "Bars",
  "Close",
  "CopyBuffer",
  "DateTime",
  "Digits",
  "DoubleToString",
  "ExpertRemove",
  "GetLastError",
  "High",
  "INIT_FAILED",
  "INIT_PARAMETERS_INCORRECT",
  "INIT_SUCCEEDED",
  "IndicatorRelease",
  "INVALID_HANDLE",
  "Low",
  "MathFloor",
  "MathMax",
  "MathMin",
  "MathPow",
  "NormalizeDouble",
  "Open",
  "OrdersTotal",
  "OrderGetDouble",
  "OrderGetInteger",
  "OrderGetString",
  "OrderGetTicket",
  "PERIOD_CURRENT",
  "PERIOD_M1",
  "PERIOD_M2",
  "PERIOD_M3",
  "PERIOD_M4",
  "PERIOD_M5",
  "PERIOD_M6",
  "PERIOD_M10",
  "PERIOD_M12",
  "PERIOD_M15",
  "PERIOD_M20",
  "PERIOD_M30",
  "PERIOD_H1",
  "PERIOD_H2",
  "PERIOD_H3",
  "PERIOD_H4",
  "PERIOD_H6",
  "PERIOD_H8",
  "PERIOD_H12",
  "PERIOD_D1",
  "PERIOD_W1",
  "PERIOD_MN1",
  "POSITION_COMMENT",
  "POSITION_MAGIC",
  "POSITION_SYMBOL",
  "PRICE_CLOSE",
  "PositionsTotal",
  "PositionGetInteger",
  "PositionGetString",
  "PositionGetTicket",
  "Print",
  "SELECT_BY_POS",
  "SYMBOL_ASK",
  "SYMBOL_BID",
  "SYMBOL_TRADE_CONTRACT_SIZE",
  "SYMBOL_TRADE_TICK_SIZE",
  "SYMBOL_TRADE_TICK_VALUE",
  "SYMBOL_VOLUME_MAX",
  "SYMBOL_VOLUME_MIN",
  "SYMBOL_VOLUME_STEP",
  "SymbolInfoDouble",
  "SymbolSelect",
  "TimeCurrent",
  "TimeToStruct",
  "TimeTradeServer",
  "iClose",
  "iHigh",
  "iLow",
  "iMA",
  "iOpen",
  "iRSI",
  "iTime"
]);

export function buildPortfolioEaSource({
  templatePath,
  portfolioName,
  portfolioStrategyId,
  portfolioVariantId,
  generatedAt = new Date().toISOString(),
  magicNumber = 4321,
  components
}) {
  const template = readFileSync(templatePath, "utf8");
  const cleanComponents = normalizeComponents(components);
  const ownershipKeys = new Set();
  for (const component of cleanComponents) {
    const key = JSON.stringify([component.symbol, component.strategy_comment]);
    if (ownershipKeys.has(key)) throw new Error(`Portfolio compatibility: ${component.strategy_id}: duplicate symbol/comment ownership after comment truncation; supply distinct strategy comments.`);
    ownershipKeys.add(key);
  }
  const modules = cleanComponents.map((component, index) => transformComponentSource(component, index + 1));
  const componentSummary = cleanComponents
    .map((component) => `${component.strategy_name || component.strategy_id}(${component.symbol || "MULTI"} ${component.timeframe || "MULTI"})`)
    .join("; ");

  return template
    .replaceAll("__PORTFOLIO_EA_NAME__", mq5CommentValue(portfolioName || portfolioStrategyId))
    .replaceAll("__PORTFOLIO_STRATEGY_ID__", mq5CommentValue(portfolioStrategyId))
    .replaceAll("__PORTFOLIO_VARIANT_ID__", mq5CommentValue(portfolioVariantId))
    .replaceAll("__GENERATED_AT__", mq5CommentValue(generatedAt))
    .replaceAll("__STRATEGY_COUNT__", String(cleanComponents.length))
    .replaceAll("__COMPONENT_SUMMARY__", mq5CommentValue(componentSummary || "No components"))
    .replace("input int PortfolioMagic = 4321;", `input int PortfolioMagic = ${positiveInteger(magicNumber, 4321)};`)
    .replace(strategyBlock("SETTINGS"), modules.map((module) => module.settings).join("\n\n"))
    .replace(strategyBlock("ONINIT_CALLS"), modules.map((module) => module.onInitCall).join("\n"))
    .replace(strategyBlock("ONDEINIT_CALLS"), modules.map((module) => module.onDeinitCall).join("\n"))
    .replace(strategyBlock("ONTICK_CALLS"), modules.map((module) => module.onTickCall).join("\n"))
    .replace(strategyBlock("ONTRADETRANSACTION_CALLS"), modules.map((module) => module.onTradeTransactionCall).join("\n"))
    .replace(strategyBlock("VALIDATE_CALLS"), modules.map((module) => module.validateCall).join("\n"))
    .replace("// __PORTFOLIO_RUNTIME__", readFileSync(new URL("../../templates/mql5/portfolio_runtime.mq5", import.meta.url), "utf8"))
    .replace(strategyBlock("MODULES"), modules.map((module) => module.source).join("\n\n"));
}

export function sourceRiskFraction(source, fallback = 0.01) {
  const text = String(source || "");
  const percentMatch = text.match(/^\s*input\s+double\s+RiskPercent\s*=\s*([0-9.]+)/im);
  const percent = Number(percentMatch?.[1]);
  if (Number.isFinite(percent) && percent > 0) return percent / 100;

  const fractionMatch = text.match(/^\s*input\s+double\s+(?:RiskFraction|RiskStopFraction)\s*=\s*([0-9.]+)/im);
  const fraction = Number(fractionMatch?.[1]);
  return Number.isFinite(fraction) && fraction > 0 ? fraction : fallback;
}

export function sourceStopLossFraction(source, fallback = sourceRiskFraction(source, 0.01)) {
  const text = String(source || "");
  const percentMatch = text.match(/^\s*input\s+double\s+StopLossPercent\s*=\s*([0-9.]+)/im);
  const percent = Number(percentMatch?.[1]);
  if (Number.isFinite(percent) && percent > 0) return percent / 100;

  const fractionMatch = text.match(/^\s*input\s+double\s+(?:StopLossFraction|RiskStopFraction)\s*=\s*([0-9.]+)/im);
  const fraction = Number(fractionMatch?.[1]);
  return Number.isFinite(fraction) && fraction > 0 ? fraction : fallback;
}

export function sourceRiskStopFraction(source, fallback = 0.01) {
  return sourceRiskFraction(source, fallback);
}

function strategyBlock(name) {
  return new RegExp(`// __STRATEGY_${name}_BEGIN__[\\s\\S]*?// __STRATEGY_${name}_END__`);
}

function normalizeComponents(components) {
  if (!Array.isArray(components) || !components.length) {
    throw new Error("At least one portfolio component is required.");
  }
  return components.map((component, index) => {
    const source = String(component.source || "").trim();
    const sourceRisk = sourceRiskFraction(source, 0.01);
    const sourceStopLoss = sourceStopLossFraction(source, sourceRisk);
    const requestedRiskPercent = Number(component.risk_percent ?? component.riskPercent);
    const requestedRiskFraction = Number(component.risk_stop_fraction ?? component.risk_fraction);
    const riskPercent = Number.isFinite(requestedRiskPercent) && requestedRiskPercent > 0
      ? requestedRiskPercent
      : Number.isFinite(requestedRiskFraction) && requestedRiskFraction > 0
        ? requestedRiskFraction * 100.0
        : sourceRisk * 100.0;
    const requestedStopLossPercent = Number(component.stop_loss_percent ?? component.stopLossPercent);
    const stopLossPercent = Number.isFinite(requestedStopLossPercent) && requestedStopLossPercent > 0
      ? requestedStopLossPercent
      : sourceStopLoss * 100.0;
    return {
      ...component,
      slot: slotName(index + 1),
      source,
      strategy_id: String(component.strategy_id || "").trim(),
      variant_id: String(component.variant_id || "").trim(),
      strategy_name: String(component.strategy_name || component.strategy_id || `Strategy ${index + 1}`).trim(),
      symbol: String(component.symbol || "BTCUSD").trim(),
      timeframe: normalizeTimeframe(component.timeframe),
      risk_percent: positiveNumber(riskPercent, 1.0),
      stop_loss_percent: positiveNumber(stopLossPercent, 1.0),
      risk_stop_fraction: positiveNumber(riskPercent / 100.0, 0.01),
      strategy_comment: String(component.strategy_comment || component.strategy_name || component.strategy_id || `Strategy${index + 1}`).slice(0, 31)
    };
  });
}

function transformComponentSource(component, ordinal) {
  if (!component.source) {
    throw new Error(`Component ${component.strategy_id || ordinal} has no MQ5 source.`);
  }
  const slot = component.slot || slotName(ordinal);
  const isolated = isolatePortfolioComponent(component.source, component);
  const normalizedSource = normalizeLegacyRiskStopSource(isolated.source);
  const stripped = stripPortfolioUnsafeLines(normalizedSource);
  const code = maskMqlNonCode(stripped);
  const hasOnInit = /\b(?:int|void)\s+OnInit\s*\(/.test(code);
  const initReturnsStatus = /\bint\s+OnInit\s*\(/.test(code);
  const hasOnDeinit = /\bvoid\s+OnDeinit\s*\(/.test(code);
  const hasOnTick = /\bvoid\s+OnTick\s*\(/.test(code);
  const hasOnTradeTransaction = /\bvoid\s+OnTradeTransaction\s*\(/.test(code);
  const identifiers = collectIdentifiers(code);
  const replacements = new Map();
  for (const identifier of identifiers) {
    if (EVENT_NAMES.has(identifier)) continue;
    if (RESERVED_IDENTIFIERS.has(identifier)) continue;
    replacements.set(identifier, `${slot}_${identifier}`);
  }
  replacements.set("OnInit", `${slot}_OnInit`);
  replacements.set("OnDeinit", `${slot}_OnDeinit`);
  replacements.set("OnTick", `${slot}_OnTick`);
  replacements.set("OnTradeTransaction", `${slot}_OnTradeTransaction`);
  replacements.set("CTrade", "TiroPortfolioTrade");
  replacements.set("Magic", "PortfolioMagic");
  replacements.set("RiskStopFraction", `${slot}_StopLossPercent`);
  replacements.set("RiskPercent", `${slot}_RiskPercent`);
  replacements.set("StopLossPercent", `${slot}_StopLossPercent`);
  replacements.set("RiskFraction", `${slot}_RiskPercent`);
  replacements.set("StopLossFraction", `${slot}_StopLossPercent`);
  replacements.set("StrategyComment", `${slot}_StrategyComment`);
  replacements.set("_Symbol", `${slot}_Symbol`);
  replacements.set("_Period", `${slot}_Timeframe`);
  replacements.set("_Digits", `(int)SymbolInfoInteger(${slot}_Symbol, SYMBOL_DIGITS)`);
  replacements.set("_Point", `SymbolInfoDouble(${slot}_Symbol, SYMBOL_POINT)`);
  replacements.set("PERIOD_CURRENT", `${slot}_Timeframe`);

  const transformed = replaceIdentifiers(stripped, replacements);
  const configureTrades = isolated.trades.map((name) => `${slot}_${name}.TiroConfigure(${slot}_Symbol, ${slot}_StrategyComment);`).join(" ");
  const initialize = hasOnInit ? initReturnsStatus ? `result = MergeInitStatus(result, ${slot}_OnInit());` : `${slot}_OnInit();` : "";
  return {
    settings: [
      `input bool ${slot}_Enabled = ${component.enabled === false ? "false" : "true"};`,
      `input double ${slot}_RiskPercent = ${formatNumber(component.risk_percent)};`,
      `input string ${slot}_StrategyComment = "${mq5String(component.strategy_comment)}";`,
      `const string ${slot}_Symbol = "${mq5String(component.symbol)}";`,
      `const ENUM_TIMEFRAMES ${slot}_Timeframe = ${component.timeframe};`,
      `const double ${slot}_StopLossPercent = ${formatNumber(component.stop_loss_percent)};`
    ].join("\n"),
    onInitCall: hasOnInit || configureTrades ? `   if(${slot}_Enabled) { ${configureTrades} ${initialize} }` : "",
    onDeinitCall: hasOnDeinit ? `   if(${slot}_Enabled) ${slot}_OnDeinit(reason);` : "",
    onTickCall: hasOnTick ? `   if(${slot}_Enabled) ${slot}_OnTick();` : "",
    onTradeTransactionCall: hasOnTradeTransaction ? `   if(${slot}_Enabled && TiroPortfolioOwnTransaction(trans, ${slot}_Symbol, ${slot}_StrategyComment)) ${slot}_OnTradeTransaction(trans, request, result);` : "",
    validateCall: `   ok = ValidatePortfolioStrategy(${slot}_Enabled, ${slot}_Symbol, ${slot}_RiskPercent, ${slot}_StrategyComment, symbols, comments) && ok;`,
    source: [
      `// Component ${ordinal}: ${mq5CommentValue(component.strategy_name)} (${component.strategy_id}${component.variant_id ? ` / ${component.variant_id}` : ""})`,
      transformed
    ].join("\n")
  };
}

function stripPortfolioUnsafeLines(source) {
  return String(source || "")
    .replace(/^\s*#\s*include\s+<Trade\/Trade\.mqh>\s*(?:(?:\/\/).*)?$/gmi, "")
    .replace(/^\s*(?:input\s+)?(?:const\s+)?(?:int|uint|long|ulong)\s+Magic\s*=\s*[^;]*;\s*(?:(?:\/\/).*)?$/gmi, "")
    .replace(/^\s*(?:input\s+)?(?:const\s+)?string\s+StrategyComment\s*=\s*[^;]*;\s*(?:(?:\/\/).*)?$/gmi, "")
    .replace(/^\s*input\s+double\s+RiskStopFraction\s*=\s*[^;]*;\s*(?:(?:\/\/).*)?$/gmi, "")
    .replace(/^\s*input\s+double\s+RiskPercent\s*=\s*[^;]*;\s*(?:(?:\/\/).*)?$/gmi, "")
    .replace(/^\s*input\s+double\s+StopLossPercent\s*=\s*[^;]*;\s*(?:(?:\/\/).*)?$/gmi, "")
    .replace(/^\s*input\s+double\s+RiskFraction\s*=\s*[^;]*;\s*(?:(?:\/\/).*)?$/gmi, "")
    .replace(/^\s*input\s+double\s+StopLossFraction\s*=\s*[^;]*;\s*(?:(?:\/\/).*)?$/gmi, "")
    .replace(/^\s*input\s+group\s+[^\r\n]*$/gmi, "")
    .replace(/^(\s*)input\s+/gmi, "$1const ")
    .trim();
}

function normalizeLegacyRiskStopSource(source) {
  const text = String(source || "");
  if (/^\s*input\s+double\s+RiskFraction\s*=/im.test(text) && !/^\s*input\s+double\s+RiskPercent\s*=/im.test(text)) {
    const riskPercent = formatNumber(sourceRiskFraction(text, 0.01) * 100.0);
    const stopLossPercent = formatNumber(sourceStopLossFraction(text, sourceRiskFraction(text, 0.01)) * 100.0);
    return text
      .replace(/^(\s*)input\s+double\s+RiskFraction\s*=\s*[^;]*;\s*(?:(?:\/\/).*)?$/im, `$1input double RiskPercent = ${riskPercent};`)
      .replace(/^(\s*)input\s+double\s+StopLossFraction\s*=\s*[^;]*;\s*(?:(?:\/\/).*)?$/im, `$1input double StopLossPercent = ${stopLossPercent};`)
      .replace(/\bRiskFraction\s*<=\s*0\.0/g, "RiskPercent <= 0.0")
      .replace(/\bStopLossFraction\s*<=\s*0\.0/g, "StopLossPercent <= 0.0")
      .replace(/\bRiskFraction\b/g, "RiskPercent")
      .replace(/\bStopLossFraction\b/g, "StopLossPercent")
      .replace(
        /void\s+(Execute(?:Buy|Sell)(?:Market|Stop|Limit))\s*\(\s*double\s+riskFraction\s*,\s*double\s+stopLossFraction\s*,\s*string\s+comment\s*\)/g,
        "void $1(double riskPercent, double stopLossPercent, string comment)"
      )
      .replace(/\briskFraction\b/g, "(riskPercent / 100.0)")
      .replace(/\bstopLossFraction\b/g, "(stopLossPercent / 100.0)");
  }
  if (!/^\s*input\s+double\s+RiskStopFraction\s*=/im.test(text) || /^\s*input\s+double\s+RiskPercent\s*=/im.test(text)) {
    return text;
  }
  const percentDefault = formatNumber(sourceRiskFraction(text, 0.01) * 100.0);
  return text
    .replace(
      /^(\s*)input\s+double\s+RiskStopFraction\s*=\s*[^;]*;\s*(?:(?:\/\/).*)?$/im,
      `$1input double RiskPercent = ${percentDefault};\n$1input double StopLossPercent = ${percentDefault};`
    )
    .replace(/\bRiskStopFraction\s*<=\s*0\.0/g, "(RiskPercent <= 0.0 || StopLossPercent <= 0.0)")
    .replace(
      /\b(Execute(?:Buy|Sell)(?:Market|Stop|Limit)\s*\([^;\n]*?)\bRiskStopFraction\s*,\s*([^,\n;)]+)\s*\)/g,
      "$1RiskPercent, StopLossPercent, $2)"
    )
    .replace(
      /void\s+(Execute(?:Buy|Sell)(?:Market|Stop|Limit))\s*\(([^)]*?)double\s+riskStopFraction\s*,\s*string\s+comment\s*\)/g,
      "void $1($2double riskPercent, double stopLossPercent, string comment)"
    )
    .replace(/(double\s+sl\s*=\s*[^;\n]*?)\briskStopFraction\b([^;\n]*;)/g, "$1(stopLossPercent / 100.0)$2")
    .replace(/CalculateLotsByRisk\(([^;\n]+?),\s*riskStopFraction\)/g, "CalculateLotsByRisk($1, riskPercent / 100.0)")
    .replace(/\briskStopFraction\b/g, "(stopLossPercent / 100.0)");
}

function collectIdentifiers(source) {
  const ids = new Set();
  const enums = [...source.matchAll(/\benum\s+([A-Za-z_]\w*)\s*\{([\s\S]*?)\}/g)];
  const declarationTypePattern = [...GLOBAL_DECLARATION_TYPES, "ENUM_[A-Z0-9_]+", ...enums.map((match) => match[1])].join("|");
  const declaration = new RegExp(`\\b(?:input\\s+|const\\s+|static\\s+)*(?:${declarationTypePattern})(?:\\s*&\\s*|\\s+)([A-Za-z_][A-Za-z0-9_]*)`, "g");
  const fn = new RegExp(`\\b(?:${declarationTypePattern}|void)\\s+([A-Za-z_][A-Za-z0-9_]*)\\s*\\(`, "g");
  for (const regex of [declaration, fn]) {
    let match = regex.exec(source);
    while (match) {
      ids.add(match[1]);
      if (regex === declaration) collectCommaDeclarators(source, regex.lastIndex, ids);
      match = regex.exec(source);
    }
  }
  for (const enumMatch of enums) {
    ids.add(enumMatch[1]);
    for (const member of enumMatch[2].split(",")) {
      const name = member.trim().match(/^[A-Za-z_]\w*/)?.[0];
      if (name) ids.add(name);
    }
  }
  return ids;
}

function collectCommaDeclarators(source, start, ids) {
  if (/^\s*\(/.test(source.slice(start))) return; // Function declaration.
  let depth = 0;
  for (let i = start; i < source.length; i++) {
    const char = source[i];
    if (!depth && /[;)}]/.test(char)) return;
    if (!depth && char === ",") {
      const name = source.slice(i + 1).match(/^\s*([A-Za-z_]\w*)\s*(?=[=,;\[)])/);
      if (name) ids.add(name[1]);
    }
    if ("([{".includes(char)) depth++;
    if (")]}".includes(char)) depth--;
  }
}

function replaceIdentifiers(source, replacements) {
  let out = "";
  let i = 0;
  while (i < source.length) {
    const next = source.slice(i);
    if (next.startsWith("//")) {
      const end = source.indexOf("\n", i);
      if (end === -1) return `${out}${source.slice(i)}`;
      out += source.slice(i, end + 1);
      i = end + 1;
      continue;
    }
    if (next.startsWith("/*")) {
      const end = source.indexOf("*/", i + 2);
      if (end === -1) return `${out}${source.slice(i)}`;
      out += source.slice(i, end + 2);
      i = end + 2;
      continue;
    }
    if (source[i] === "\"" || source[i] === "'") {
      const quote = source[i];
      let j = i + 1;
      while (j < source.length) {
        if (source[j] === "\\" && j + 1 < source.length) {
          j += 2;
          continue;
        }
        if (source[j] === quote) {
          j += 1;
          break;
        }
        j += 1;
      }
      out += source.slice(i, j);
      i = j;
      continue;
    }
    const match = /^[A-Za-z_][A-Za-z0-9_]*/.exec(next);
    if (match) {
      const memberAccess = i > 0 && source[i - 1] === ".";
      out += memberAccess ? match[0] : (replacements.get(match[0]) || match[0]);
      i += match[0].length;
      continue;
    }
    out += source[i];
    i += 1;
  }
  return out;
}

function slotName(ordinal) {
  return `S${String(ordinal).padStart(2, "0")}`;
}

function normalizeTimeframe(value) {
  const raw = String(value || "M5").toUpperCase().replace(/^PERIOD_/, "");
  return `PERIOD_${MT5_TIMEFRAMES.has(raw) ? raw : "M5"}`;
}

function positiveNumber(value, fallback) {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? number : fallback;
}

function positiveInteger(value, fallback) {
  const number = Number(value);
  return Number.isInteger(number) && number > 0 ? number : fallback;
}

function formatNumber(value) {
  const number = Number(value);
  return Number.isFinite(number) ? String(Number(number.toFixed(8))) : "0.01";
}

function mq5String(value) {
  return String(value || "").replace(/\\/g, "\\\\").replace(/"/g, "\\\"");
}

function mq5CommentValue(value) {
  return String(value || "").replace(/\r?\n/g, " ").trim();
}
