import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { maskMqlNonCode } from "./portfolio_isolation.mjs";

const hash = (source) => createHash("sha256").update(source).digest("hex");
const NUMBER = "[+-]?(?:\\d+(?:\\.\\d*)?|\\.\\d+)(?:[eE][+-]?\\d+)?";
const mqlString = (value) => JSON.stringify(String(value));

// Preserve quoted text (including URLs and trade identity strings) while
// removing comments. Spaces/newlines keep neighboring code tokens separate.
function withoutComments(source) {
  return source.replace(/\/\/[^\r\n]*|\/\*[\s\S]*?\*\/|"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*'/g,
    (token) => token.startsWith("//") || token.startsWith("/*") ? token.replace(/[^\r\n]+/g, " ") : token);
}

function presentationHeader(component, source) {
  const version = source.match(/^[ \t]*#[ \t]*property[ \t]+version[ \t]+"(\d+\.\d+)"[ \t]*$/m)?.[1] || "1.0";
  return [
    '#property copyright "Click here to contact us and get support."',
    '#property link "https://www.mql5.com/en/users/metasignalspro/seller"',
    `#property version ${mqlString(version)}`,
    ...[`Asset: ${component.symbol} | Time Frame: ${component.timeframe}`,
      "MetaSignalsPro Free Expert Advisor", "", "MQL5.com is an authorized site to sell our products.",
      "Sales on other sites not authorized by us are fraudulent, illegal and will be prosecuted by law.",
      "", "Trade safe.", "", "MetaSignalsPro | Making your trading easier, faster and safer."]
      .map((line) => `#property description ${mqlString(line)}`)
  ].join("\n");
}

// Read defaults only when they are unambiguous literals. Never evaluate MQL
// expressions or guess a setting when checking an explicit operator override.
export function singleStrategyDefaults(source) {
  const code = maskMqlNonCode(source);
  const number = (names) => {
    const declaration = new RegExp(`\\b(?:input\\s+|const\\s+|sinput\\s+)?(?:int|uint|long|ulong|double|float)\\s+(?:${names})\\s*=\\s*(${NUMBER})\\s*;`, "g");
    const values = [...code.matchAll(declaration)].map((match) => Number(match[1]));
    return values.length === 1 ? values[0] : null;
  };
  const comment = /\b(?:input\s+|const\s+|sinput\s+)?string\s+StrategyComment\s*=/g;
  const matches = [...code.matchAll(comment)];
  const literal = matches.length === 1
    ? source.slice(matches[0].index + matches[0][0].length).match(/^\s*"((?:\\.|[^"\\])*)"\s*;/)
    : null;
  const percent = number("RiskPercent");
  const fraction = number("RiskFraction|RiskStopFraction");
  return {
    magic_number: number("Magic|MagicNumber|ExpertMagicNumber"),
    risk_percent: percent ?? (fraction === null ? null : fraction * 100),
    strategy_comment: literal && !literal[1].includes("\\") ? literal[1] : null
  };
}

export function buildSingleStrategyEaProduct({ component, requestedComponent = {}, magicNumberOverride }) {
  const source = String(component.source || "");
  const reject = (reason) => { throw new Error(`Single-strategy EA ${component.strategy_id}: ${reason}`); };
  if (!source.trim()) reject("the selected version has no MQ5 source.");
  if (component.enabled === false || requestedComponent.enabled === false) reject("the only selected strategy must be enabled.");
  if (!component.symbol || !/^(?:M[1-6]|M10|M12|M15|M20|M30|H[1-4]|H6|H8|H12|D1|W1|MN1)$/.test(component.timeframe || "")) {
    reject("an exact symbol and supported timeframe are required.");
  }
  const defaults = singleStrategyDefaults(source);
  // Portfolio forms populate comments from display names, often with an
  // ellipsis. Recognize those labels without overwriting the EA's real comment.
  const requestedComment = requestedComponent.strategy_comment;
  const displayNames = [defaults.strategy_comment, component.strategy_name,
    component.strategy_name ? `${component.strategy_name}_${component.symbol}_${component.timeframe}` : null]
    .filter(Boolean).flatMap((name) => [name, name.replace(/\s+/g, "")]);
  const truncated = String(requestedComment || "").match(/^(.{24,28})(?:\.\.\.|\u2026)$/u);
  const displayComment = requestedComment && (displayNames.includes(requestedComment)
    || (truncated && displayNames.some((name) => name.startsWith(truncated[1]))));
  const requestedRisk = requestedComponent.risk_percent ?? requestedComponent.riskPercent
    ?? (requestedComponent.risk_stop_fraction == null && requestedComponent.risk_fraction == null
      ? null : Number(requestedComponent.risk_stop_fraction ?? requestedComponent.risk_fraction) * 100);
  for (const [name, value, original] of [
    ["magic_number", magicNumberOverride, defaults.magic_number],
    ["risk_percent", requestedRisk, defaults.risk_percent],
    ["strategy_comment", displayComment ? undefined : requestedComment, defaults.strategy_comment]
  ]) {
    if (value == null || value === "") continue;
    const same = typeof original === "number"
      ? Number.isFinite(Number(value)) && Math.abs(Number(value) - original) <= 1e-10
      : original !== null && value === original;
    if (!same) reject(`${name} override conflicts with, or cannot be verified against, the original EA default; omit the override to preserve the source.`);
  }

  const code = maskMqlNonCode(source);
  if (/\b(?:TiroSingle|MetaMindSingle)\w*\b/.test(code)) reject("source already contains a reserved single-strategy validation layer.");
  // An include may contain its own order submissions. Until it can be bundled
  // and inspected, fail explicitly instead of publishing an unguarded product.
  for (const match of code.matchAll(/^[ \t]*#[ \t]*include\b[^\r\n]*/gm)) {
    const line = source.slice(match.index, match.index + match[0].length);
    if (!/^\s*#\s*include\s*<Trade[\\/]Trade\.mqh>\s*(?:\/\/.*)?$/.test(line)) {
      reject("only the standard Trade/Trade.mqh include is supported by the self-contained validation layer; bundle other dependencies first.");
    }
  }
  if (/^\s*#\s*(?:define|undef)\b[^\r\n]*\b(?:CTrade|OrderSend|OrderSendAsync|(?:TiroSingle|MetaMindSingle)\w*)\b/m.test(code)
      || /\bclass\s+\w+\s*:\s*(?:public\s+)?CTrade\b/.test(code)
      || /\bCTrade\s*::/.test(code)) {
    reject("custom trade inheritance, qualified base calls, or trade macros require review to prevent bypassing validation.");
  }

  const edits = [];
  for (const match of code.matchAll(/\b(CTrade|OrderSendAsync|OrderSend)\b/g)) {
    const name = match[1];
    if (name !== "CTrade") {
      const before = code.slice(0, match.index);
      if (/[.]\s*$/.test(before) || /\b(?:bool|virtual)\s*$/.test(before)) reject("custom OrderSend methods require review.");
      if (!/^\s*\(/.test(code.slice(match.index + name.length))) reject(`indirect ${name} references require review.`);
    }
    edits.push({ start: match.index, end: match.index + name.length, replacement: name === "CTrade" ? "MetaMindSingleTrade" : `MetaMindSingle${name}` });
  }
  const identifiers = new Set(code.match(/\b[A-Za-z_]\w*\b/g));
  const renamed = new Map();
  for (const name of identifiers) {
    const replacement = name.replace(/Tiro/gi, "MetaMind");
    if (replacement === name) continue;
    if (identifiers.has(replacement) || (renamed.has(replacement) && renamed.get(replacement) !== name)) {
      reject(`renaming ${name} to ${replacement} would collide with another identifier.`);
    }
    renamed.set(replacement, name);
  }
  for (const match of code.matchAll(/\b[A-Za-z_]\w*\b/g)) {
    if (!/Tiro/i.test(match[0])) continue;
    edits.push({ start: match.index, end: match.index + match[0].length, replacement: match[0].replace(/Tiro/gi, "MetaMind") });
  }
  let instrumented = source;
  for (const edit of edits.sort((a, b) => b.start - a.start)) instrumented = instrumented.slice(0, edit.start) + edit.replacement + instrumented.slice(edit.end);
  instrumented = withoutComments(instrumented).replace(/^\uFEFF/, "");
  const header = presentationHeader(component, instrumented);
  // Replace presentation properties only; retain functional compiler settings.
  const propertyCode = maskMqlNonCode(instrumented);
  for (const match of [...propertyCode.matchAll(/^[ \t]*#[ \t]*property[ \t]+(?:copyright|link|icon|version|description)\b[^\r\n]*(?:\r?\n|$)/gm)].reverse()) {
    instrumented = instrumented.slice(0, match.index) + instrumented.slice(match.index + match[0].length);
  }
  const runtime = readFileSync(new URL("../../templates/mql5/single_strategy_validation.mq5", import.meta.url), "utf8");
  return {
    source: `${header}\n\n${withoutComments(runtime).trim()}\n\n${instrumented.trim()}\n`,
    execution: "single_strategy_original",
    attach_chart: { symbol: component.symbol, timeframe: component.timeframe },
    source_defaults: defaults,
    original_source_sha256: hash(source),
    descriptions: { hypothesis: component.descriptions?.hypothesis || "", logic_summary: component.descriptions?.logic_summary || "",
      rule_summary: component.descriptions?.rule_summary || "" },
    trade_validation: { version: 1, market_validation_status: "not_submitted", performance_evidence: "fresh_backtest_required" },
    components: [{ ...component, strategy_comment: defaults.strategy_comment ?? "", risk_percent: defaults.risk_percent ?? component.risk_percent,
      risk_stop_fraction: defaults.risk_percent === null ? component.risk_stop_fraction : defaults.risk_percent / 100 }]
  };
}
