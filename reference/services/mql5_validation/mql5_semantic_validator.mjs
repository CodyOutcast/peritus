import { createHash } from "node:crypto";
import { MQL5_API_CATALOG } from "./mql5_api_catalog.mjs";

const INTEGER_TYPES = new Set(["int", "long", "uint", "ulong", "datetime"]);
const FLOAT_TYPES = new Set(["double", "float"]);
const MQL5_DATETIME_MEMBERS = new Set([
  "year",
  "mon",
  "day",
  "hour",
  "min",
  "sec",
  "day_of_week",
  "day_of_year"
]);
const COMPLETED_BAR_POSITIONAL_APIS = {
  iOpen: { argument_index: 2, url: "https://www.mql5.com/en/docs/series/iopen" },
  iHigh: { argument_index: 2, url: "https://www.mql5.com/en/docs/series/ihigh" },
  iLow: { argument_index: 2, url: "https://www.mql5.com/en/docs/series/ilow" },
  iClose: { argument_index: 2, url: "https://www.mql5.com/en/docs/series/iclose" },
  iTime: { argument_index: 2, url: "https://www.mql5.com/en/docs/series/itime", allow_current_bar_in: new Set(["IsNewBar"]) },
  CopyBuffer: { argument_index: 2, url: "https://www.mql5.com/en/docs/series/copybuffer", datetime_overload: true },
  CopyOpen: { argument_index: 2, url: "https://www.mql5.com/en/docs/series/copyopen", datetime_overload: true },
  CopyHigh: { argument_index: 2, url: "https://www.mql5.com/en/docs/series/copyhigh", datetime_overload: true },
  CopyLow: { argument_index: 2, url: "https://www.mql5.com/en/docs/series/copylow", datetime_overload: true },
  CopyClose: { argument_index: 2, url: "https://www.mql5.com/en/docs/series/copyclose", datetime_overload: true },
  CopyRates: { argument_index: 2, url: "https://www.mql5.com/en/docs/series/copyrates", datetime_overload: true },
  CopyTime: { argument_index: 2, url: "https://www.mql5.com/en/docs/series/copytime", datetime_overload: true },
  ReadIndicatorValue: { argument_index: 2, url: "https://www.mql5.com/en/docs/series/copybuffer" },
  iHighest: { argument_index: 4, url: "https://www.mql5.com/en/docs/series/ihighest", defaults_to_current_bar: true },
  iLowest: { argument_index: 4, url: "https://www.mql5.com/en/docs/series/ilowest", defaults_to_current_bar: true }
};

export function validateMql5ApiSemantics(source) {
  const text = String(source || "");
  const declarations = collectDeclarations(text);
  const calls = extractCatalogCalls(text);
  const findings = [
    ...sourceStructureFindings(text),
    ...mql5StructureMemberFindings(text),
    ...unsupportedIdentifierFindings(text),
    ...completedBarSourceFindings(text, declarations)
  ];
  const handleKinds = new Map();

  for (const call of calls) {
    const signature = MQL5_API_CATALOG[call.name];
    const expectedCount = signature.parameters.length;
    if (!signature.overloads && call.arguments.length !== expectedCount) {
      findings.push(finding("error", "api_argument_count", call, `${call.name} expects ${expectedCount} arguments but received ${call.arguments.length}.`, signature.url));
      continue;
    }
    if (signature.overloads && call.arguments.length < expectedCount) {
      findings.push(finding("error", "api_argument_count", call, `${call.name} requires at least ${expectedCount} arguments for the supported overload.`, signature.url));
      continue;
    }

    signature.parameters.forEach((parameter, index) => {
      const expression = call.arguments[index];
      if (expression === undefined) return;
      const inferred = inferExpression(expression, declarations);
      if (isHighConfidenceTypeMismatch(parameter.type, inferred.type)) {
        findings.push(finding(
          "error",
          "api_parameter_type_mismatch",
          call,
          `${call.name} argument ${index + 1} (${parameter.name}) expects ${parameter.type}, but ${expression.trim()} is declared/inferred as ${inferred.type}.`,
          signature.url,
          { argument_index: index, parameter: parameter.name, expression: expression.trim(), inferred_type: inferred.type }
        ));
      }

      const semanticMismatch = semanticParameterMismatch(signature.parameters, index, expression);
      if (semanticMismatch) {
        findings.push(finding(
          "error",
          "api_parameter_order_mismatch",
          call,
          `${call.name} argument ${index + 1} should be ${parameter.name}, but ${expression.trim()} looks like ${semanticMismatch.other.name}.`,
          signature.url,
          {
            argument_index: index,
            expected_parameter: parameter.name,
            apparent_parameter: semanticMismatch.other.name,
            expression: expression.trim()
          }
        ));
      }
    });

    const assignment = assignedIdentifierBefore(text, call.start);
    if (assignment && signature.returns === "int") handleKinds.set(assignment, call.name);
  }

  for (const call of calls.filter((item) => item.name === "CopyBuffer")) {
    const handleName = simpleIdentifier(call.arguments[0]);
    const indicatorName = handleKinds.get(handleName);
    const bufferIndex = integerLiteral(call.arguments[1]);
    if (!indicatorName || bufferIndex === null) continue;
    const buffers = MQL5_API_CATALOG[indicatorName]?.buffers || {};
    if (!(bufferIndex in buffers)) {
      findings.push(finding(
        "error",
        "indicator_buffer_index_invalid",
        call,
        `CopyBuffer uses buffer ${bufferIndex} for ${indicatorName}, whose documented buffers are ${Object.keys(buffers).join(", ")}.`,
        MQL5_API_CATALOG[indicatorName].url,
        { indicator: indicatorName, buffer_index: bufferIndex, documented_buffers: buffers }
      ));
    }
  }

  const unique = deduplicateFindings(findings);
  const errors = unique.filter((item) => item.severity === "error");
  const warnings = unique.filter((item) => item.severity === "warning");
  const apiNames = [...new Set(calls.map((call) => call.name))];
  return {
    ok: errors.length === 0 && warnings.length === 0,
    source_sha256: createHash("sha256").update(text).digest("hex"),
    checked_api_count: calls.length,
    api_names: apiNames,
    api_calls: calls.map((call) => ({
      name: call.name,
      line: call.line,
      column: call.column,
      argument_count: call.arguments.length,
      documentation_url: MQL5_API_CATALOG[call.name].url
    })),
    documentation_evidence: apiNames.map((name) => ({
      api: name,
      url: MQL5_API_CATALOG[name].url,
      signature: signatureText(name, MQL5_API_CATALOG[name]),
      ...(MQL5_API_CATALOG[name].notes ? { notes: MQL5_API_CATALOG[name].notes } : {})
    })),
    errors,
    warnings,
    findings: unique
  };
}

export function signatureText(name, signature) {
  return `${signature.returns} ${name}(${signature.parameters.map((parameter) => `${parameter.type} ${parameter.name}`).join(", ")})`;
}

function collectDeclarations(source) {
  const declarations = new Map();
  const regex = /\b(?:(?:input|const|static)\s+)?(ENUM_[A-Z0-9_]+|double|float|int|long|uint|ulong|datetime|bool|string)\s+([A-Za-z_][A-Za-z0-9_]*)\b/g;
  let match;
  while ((match = regex.exec(source))) declarations.set(match[2], match[1]);
  return declarations;
}

function completedBarSourceFindings(source, declarations) {
  const findings = [];
  const constants = collectIntegerConstants(source);
  const functions = collectFunctionRanges(source);
  const calls = extractNamedCalls(source, Object.keys(COMPLETED_BAR_POSITIONAL_APIS));

  for (const call of calls) {
    if (isFunctionDeclaration(source, call)) continue;
    const policy = COMPLETED_BAR_POSITIONAL_APIS[call.name];
    const containingFunction = containingFunctionName(functions, call.start);
    const expression = call.arguments[policy.argument_index];

    if (expression === undefined) {
      if (policy.defaults_to_current_bar) {
        findings.push(completedBarFinding(call, policy, "the omitted start offset defaults to the current bar (0)"));
      }
      continue;
    }

    if (policy.datetime_overload && isDatetimeExpression(expression, declarations)) continue;
    if (call.name === "CopyBuffer" && containingFunction === "ReadIndicatorValue") continue;
    const positionContext = { source, declarations, constants, callPosition: call.start };
    if (policy.allow_current_bar_in?.has(containingFunction) && resolvedIntegerValue(expression, constants) === 0) continue;

    const position = resolvedIntegerValue(expression, constants);
    if (position === null) {
      if (!completedBarExpressionIsSafe(expression, positionContext)) {
        findings.push(completedBarFinding(
          call,
          policy,
          `${expression.trim()} cannot be proven to stay at completed-bar position 1 or later`
        ));
      }
      continue;
    }
    if (position < 1) {
      findings.push(completedBarFinding(call, policy, `position ${position} selects the current bar or an invalid future position`));
    }
  }

  return findings;
}

function completedBarFinding(call, policy, reason) {
  return finding(
    "error",
    "completed_bar_source_required",
    call,
    `${call.name} must read completed-bar data with a positional shift/start of at least 1; ${reason}. Destination indexes such as values[0] are valid and are not source-bar selectors.`,
    policy.url,
    { argument_index: policy.argument_index, source_position_expression: call.arguments[policy.argument_index] || null }
  );
}

function collectIntegerConstants(source) {
  const constants = new Map();
  const regex = /\bconst\s+(?:int|long|uint|ulong)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([+-]?\d+)\s*;/g;
  let match;
  while ((match = regex.exec(source))) constants.set(match[1], Number(match[2]));
  return constants;
}

function resolvedIntegerValue(expression, constants) {
  const literal = integerLiteral(expression);
  if (literal !== null) return literal;
  const identifier = simpleIdentifier(expression);
  return identifier && constants.has(identifier) ? constants.get(identifier) : null;
}

function completedBarExpressionIsSafe(expression, context) {
  const lowerBound = integerExpressionLowerBound(expression, context);
  if (lowerBound !== null) return lowerBound >= 1;

  const value = stripOuterParens(expression);
  const selector = wholeNamedCall(value, ["iHighest", "iLowest"]);
  if (!selector) return false;
  const startExpression = selector.arguments[4];
  return startExpression !== undefined && completedBarExpressionIsSafe(startExpression, context);
}

function integerExpressionLowerBound(expression, context, seen = new Set()) {
  const value = stripOuterParens(expression);
  // Signed integer casts around an already bounded integer expression are
  // equivalent to the implicit conversion in an int/long local initializer.
  // Split addition first: (int)shift + 1 casts only shift, not the whole sum.
  if (splitTopLevelAdditive(value).length === 1) {
    const cast = value.match(/^\(\s*(int|long)\s*\)\s*(.+)$/s);
    const functionalCast = wholeNamedCall(value, ["int", "long"]);
    const operand = cast?.[2] || (functionalCast?.arguments.length === 1 ? functionalCast.arguments[0] : null);
    if (operand !== null) {
      const type = cast?.[1] || functionalCast.name;
      return signedIntegerExpressionFitsType(operand, type, context)
        ? integerExpressionLowerBound(operand, context, seen)
        : null;
    }
  }
  const resolved = resolvedIntegerValue(value, context.constants);
  if (resolved !== null) return resolved;

  const identifier = simpleIdentifier(value);
  if (identifier) {
    if (seen.has(identifier)) return null;
    if (hasImmediateCompletedBarGuard(identifier, context)) return 1;
    const nextSeen = new Set(seen).add(identifier);
    const loopBound = enclosingLoopVariableLowerBound(identifier, context, nextSeen);
    if (loopBound !== null) return loopBound;
    if (["uint", "ulong"].includes(context.declarations.get(identifier))) return 0;
    const initializer = stableIntegerInitializerBefore(identifier, context);
    return initializer === null ? null : integerExpressionLowerBound(initializer, context, nextSeen);
  }

  const maxCall = wholeNamedCall(value, ["MathMax"]);
  if (maxCall && maxCall.arguments.length === 2) {
    const bounds = maxCall.arguments
      .map((argument) => integerExpressionLowerBound(argument, context, seen))
      .filter((bound) => bound !== null);
    return bounds.length > 0 ? Math.max(...bounds) : null;
  }

  const terms = splitTopLevelAdditive(value);
  if (terms.length <= 1) return null;
  let lowerBound = 0;
  for (const term of terms) {
    const termBound = integerExpressionLowerBound(term.expression, context, seen);
    if (termBound === null || term.operator === "-") return null;
    lowerBound += termBound;
  }
  return lowerBound;
}

function signedIntegerExpressionFitsType(expression, type, context) {
  const value = stripOuterParens(expression);
  const literal = resolvedIntegerValue(value, context.constants);
  if (literal !== null) {
    const limit = type === "int" ? 2147483647 : Number.MAX_SAFE_INTEGER;
    return Number.isSafeInteger(literal) && literal >= -limit - 1 && literal <= limit;
  }
  const identifier = simpleIdentifier(value);
  if (identifier) return (type === "int" ? ["int"] : ["int", "long"]).includes(context.declarations.get(identifier));
  const maxCall = wholeNamedCall(value, ["MathMax"]);
  if (maxCall?.arguments.length === 2) return maxCall.arguments.every((argument) => signedIntegerExpressionFitsType(argument, type, context));
  const terms = splitTopLevelAdditive(value);
  return terms.length > 1 && terms.every((term) => signedIntegerExpressionFitsType(term.expression, type, context));
}

function hasImmediateCompletedBarGuard(identifier, context) {
  const range = collectFunctionRanges(context.source)
    .find((item) => context.callPosition >= item.start && context.callPosition < item.end);
  if (!range) return false;
  const prefix = maskMql5CommentsAndStrings(context.source.slice(range.start, context.callPosition));
  // A guard also protects consecutive built-in series reads. Keep the path
  // straight: no mutations, custom calls, branches, or scope changes.
  const escaped = escapeRegExp(identifier);
  const guard = `(?:^|[;{}])\\s*if\\s*\\(\\s*${escaped}\\s*(?:<\\s*1|<=\\s*0)\\s*\\)`;
  const exitStatement = `(?:return(?:\\s+[^;{}]+)?|continue)\\s*;`;
  const exit = `(?:${exitStatement}|\\{\\s*${exitStatement}\\s*\\})`;
  const priorRead = `(?:(?:const\\s+)?(?:double|float|int|long|datetime)\\s+(?!${escaped}\\b)\\w+\\s*=\\s*i(?:Open|High|Low|Close|Time)\\s*\\([^();{}]*\\)\\s*;\\s*)*`;
  const read = `(?:return\\s+|(?:const\\s+)?(?:double|float|int|long|uint|ulong|datetime)\\s+\\w+\\s*=\\s*|\\w+\\s*=\\s*)?`;
  const matched = prefix.match(new RegExp(`${guard}\\s*${exit}\\s*(${priorRead})${read}$`));
  if (!matched) return false;
  const mutation = new RegExp(`(?:\\+\\+|--)\\s*${escaped}\\b|\\b${escaped}\\s*(?:\\+\\+|--|[+\\-*/%]=|=(?!=))`);
  return !mutation.test(matched[1]);
}

function enclosingLoopVariableLowerBound(identifier, context, seen) {
  const searchable = maskMql5CommentsAndStrings(context.source);
  const loopRegex = /\bfor\s*\(([^;]*);([^;]*);([^)]*)\)\s*\{/g;
  let match;
  let best = null;
  while ((match = loopRegex.exec(searchable))) {
    const open = searchable.indexOf("{", match.index);
    const close = matchingBrace(searchable, open);
    if (close < 0 || context.callPosition <= open || context.callPosition >= close) continue;

    const initialization = match[1];
    const condition = match[2];
    const update = match[3];
    const escaped = escapeRegExp(identifier);
    const conditionBound = loopConditionLowerBound(condition, escaped, context, seen);
    if (conditionBound !== null) {
      best = best === null ? conditionBound : Math.max(best, conditionBound);
      continue;
    }

    const initializationMatch = initialization.match(new RegExp(`(?:\\b(?:int|long|uint|ulong)\\s+)?\\b${escaped}\\s*=\\s*(.+)$`));
    const increasesOnly = new RegExp(`(?:\\+\\+\\s*${escaped}\\b|\\b${escaped}\\s*\\+\\+|\\b${escaped}\\s*\\+=\\s*[1-9]\\d*)`).test(update);
    if (!initializationMatch || !increasesOnly) continue;
    const initialBound = integerExpressionLowerBound(initializationMatch[1], context, seen);
    if (initialBound !== null) best = best === null ? initialBound : Math.max(best, initialBound);
  }
  return best;
}

function loopConditionLowerBound(condition, escapedIdentifier, context, seen) {
  const direct = condition.match(new RegExp(`\\b${escapedIdentifier}\\s*(>=|>)\\s*([^&|]+)`));
  if (direct) {
    const bound = integerExpressionLowerBound(direct[2], context, seen);
    return bound === null ? null : bound + (direct[1] === ">" ? 1 : 0);
  }
  const reversed = condition.match(new RegExp(`([^&|]+?)\\s*(<=|<)\\s*\\b${escapedIdentifier}\\b`));
  if (!reversed) return null;
  const bound = integerExpressionLowerBound(reversed[1], context, seen);
  return bound === null ? null : bound + (reversed[2] === "<" ? 1 : 0);
}

function stableIntegerInitializerBefore(identifier, context) {
  const containingFunction = collectFunctionRanges(context.source)
    .find((range) => context.callPosition >= range.start && context.callPosition < range.end);
  const prefixStart = containingFunction?.start || 0;
  const prefix = maskMql5CommentsAndStrings(context.source.slice(prefixStart, context.callPosition));
  const escaped = escapeRegExp(identifier);
  const declaration = new RegExp(`\\b(?:const\\s+)?(?:int|long|uint|ulong)\\s+${escaped}\\s*=\\s*([^;]+);`, "g");
  let match;
  let latest = null;
  while ((match = declaration.exec(prefix))) {
    const before = prefix.slice(Math.max(0, match.index - 12), match.index);
    if (/\binput\s*$/.test(before)) continue;
    latest = { expression: match[1], end: declaration.lastIndex };
  }
  if (!latest) return null;
  const tail = prefix.slice(latest.end);
  const mutation = new RegExp(`(?:\\+\\+|--)\\s*${escaped}\\b|\\b${escaped}\\s*(?:\\+\\+|--|[+\\-*/%]=|=(?!=))`);
  return mutation.test(tail) ? null : latest.expression;
}

function splitTopLevelAdditive(expression) {
  const terms = [];
  let start = 0;
  let depth = 0;
  let operator = "+";
  for (let index = 0; index < expression.length; index += 1) {
    const char = expression[index];
    if ("([{".includes(char)) depth += 1;
    else if (")]}".includes(char)) depth -= 1;
    else if (depth === 0 && (char === "+" || char === "-") && index > start) {
      terms.push({ operator, expression: expression.slice(start, index).trim() });
      operator = char;
      start = index + 1;
    }
  }
  terms.push({ operator, expression: expression.slice(start).trim() });
  return terms;
}

function wholeNamedCall(expression, names) {
  const calls = extractNamedCalls(expression, names);
  return calls.find((call) => call.start === 0 && call.end === expression.length) || null;
}

function stripOuterParens(expression) {
  let value = String(expression || "").trim();
  while (value.startsWith("(") && matchingParen(value, 0) === value.length - 1) {
    value = value.slice(1, -1).trim();
  }
  return value;
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function isDatetimeExpression(expression, declarations) {
  const value = String(expression || "").trim();
  if (/^D\s*['\"]/i.test(value)) return true;
  const identifier = simpleIdentifier(value);
  return Boolean(identifier && declarations.get(identifier) === "datetime");
}

function collectFunctionRanges(source) {
  const ranges = [];
  const searchable = maskMql5CommentsAndStrings(source);
  const regex = /\b(?:void|bool|char|uchar|short|ushort|int|uint|long|ulong|float|double|string|datetime|color|[A-Z][A-Za-z0-9_]*)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^;{}]*\)\s*\{/g;
  let match;
  while ((match = regex.exec(searchable))) {
    const open = searchable.indexOf("{", match.index);
    const close = matchingBrace(searchable, open);
    if (close >= 0) ranges.push({ name: match[1], start: open + 1, end: close });
  }
  return ranges;
}

function containingFunctionName(functions, position) {
  return functions.find((item) => position >= item.start && position < item.end)?.name || "";
}

function isFunctionDeclaration(source, call) {
  const suffix = source.slice(call.end).match(/^\s*([;{])/);
  if (!suffix) return false;
  const prefix = source.slice(Math.max(0, call.start - 80), call.start);
  return /\b(?:bool|datetime|double|float|int|long|uint|ulong|void)\s+$/.test(prefix);
}

function extractCatalogCalls(source) {
  return extractNamedCalls(source, Object.keys(MQL5_API_CATALOG));
}

function extractNamedCalls(source, namesInput) {
  const calls = [];
  const searchable = maskMql5CommentsAndStrings(source);
  const names = [...namesInput].sort((a, b) => b.length - a.length);
  const regex = new RegExp(`\\b(${names.join("|")})\\s*\\(`, "g");
  let match;
  while ((match = regex.exec(searchable))) {
    const open = searchable.indexOf("(", match.index);
    const close = matchingParen(searchable, open);
    if (close < 0) continue;
    const location = lineColumn(source, match.index);
    calls.push({
      name: match[1],
      arguments: splitArguments(source.slice(open + 1, close)),
      start: match.index,
      end: close + 1,
      ...location
    });
    regex.lastIndex = close + 1;
  }
  return calls;
}

function maskMql5CommentsAndStrings(source) {
  const chars = [...String(source || "")];
  let state = "code";
  for (let index = 0; index < chars.length; index += 1) {
    const char = chars[index];
    const next = chars[index + 1];
    const previous = chars[index - 1];

    if (state === "code" && char === "/" && next === "/") {
      chars[index] = chars[index + 1] = " ";
      state = "line_comment";
      index += 1;
    } else if (state === "code" && char === "/" && next === "*") {
      chars[index] = chars[index + 1] = " ";
      state = "block_comment";
      index += 1;
    } else if (state === "code" && (char === "\"" || char === "'")) {
      chars[index] = " ";
      state = char === "\"" ? "double_quote" : "single_quote";
    } else if (state === "line_comment") {
      if (char === "\r" || char === "\n") state = "code";
      else chars[index] = " ";
    } else if (state === "block_comment") {
      if (char === "*" && next === "/") {
        chars[index] = chars[index + 1] = " ";
        state = "code";
        index += 1;
      } else if (char !== "\r" && char !== "\n") {
        chars[index] = " ";
      }
    } else if (state === "double_quote" || state === "single_quote") {
      const closing = state === "double_quote" ? "\"" : "'";
      if (char === closing && previous !== "\\") state = "code";
      if (char !== "\r" && char !== "\n") chars[index] = " ";
    }
  }
  return chars.join("");
}

function sourceStructureFindings(source) {
  const searchable = maskMql5CommentsAndStrings(source);
  const openBraces = [];
  const findings = [];
  for (let index = 0; index < searchable.length; index += 1) {
    if (searchable[index] === "{") {
      openBraces.push(index);
      continue;
    }
    if (searchable[index] !== "}") continue;
    if (openBraces.length) {
      openBraces.pop();
      continue;
    }
    findings.push(sourceLocationFinding(
      source,
      index,
      "unbalanced_closing_brace",
      "Closing brace has no matching opening brace."
    ));
  }
  for (const index of openBraces) {
    findings.push(sourceLocationFinding(
      source,
      index,
      "unclosed_opening_brace",
      "Opening brace has no matching closing brace."
    ));
  }
  return findings;
}

function mql5StructureMemberFindings(source) {
  const searchable = maskMql5CommentsAndStrings(source);
  const declarations = new Set();
  const declaration = /\bMqlDateTime\s+(?:&\s*)?([A-Za-z_][A-Za-z0-9_]*)\b/g;
  let match;
  while ((match = declaration.exec(searchable))) declarations.add(match[1]);
  if (!declarations.size) return [];

  const findings = [];
  for (const name of declarations) {
    const member = new RegExp(`\\b${escapeRegExp(name)}\\s*\\.\\s*([A-Za-z_][A-Za-z0-9_]*)\\b`, "g");
    while ((match = member.exec(searchable))) {
      if (MQL5_DATETIME_MEMBERS.has(match[1])) continue;
      findings.push({
        ...sourceLocationFinding(
          source,
          match.index,
          "invalid_mqldatetime_member",
          `MqlDateTime has no '${match[1]}' member. Use year/mon/day fields or convert the complete structure with StructToTime().`
        ),
        api: "MqlDateTime",
        member: match[1],
        documentation_url: "https://www.mql5.com/en/docs/constants/structures/mqldatetime"
      });
    }
  }
  return findings;
}

function sourceLocationFinding(source, index, code, message) {
  return {
    severity: "error",
    code,
    ...lineColumn(source, index),
    message
  };
}

function matchingBrace(source, openIndex) {
  let depth = 0;
  let quote = "";
  for (let index = openIndex; index < source.length; index += 1) {
    const char = source[index];
    const previous = source[index - 1];
    if (quote) {
      if (char === quote && previous !== "\\") quote = "";
      continue;
    }
    if (char === "\"" || char === "'") {
      quote = char;
      continue;
    }
    if (char === "{") depth += 1;
    if (char === "}") {
      depth -= 1;
      if (depth === 0) return index;
    }
  }
  return -1;
}

function matchingParen(source, openIndex) {
  let depth = 0;
  let quote = "";
  for (let index = openIndex; index < source.length; index += 1) {
    const char = source[index];
    const previous = source[index - 1];
    if (quote) {
      if (char === quote && previous !== "\\") quote = "";
      continue;
    }
    if (char === "\"" || char === "'") {
      quote = char;
      continue;
    }
    if (char === "(") depth += 1;
    if (char === ")") {
      depth -= 1;
      if (depth === 0) return index;
    }
  }
  return -1;
}

function splitArguments(body) {
  const args = [];
  let start = 0;
  let depth = 0;
  let quote = "";
  for (let index = 0; index < body.length; index += 1) {
    const char = body[index];
    const previous = body[index - 1];
    if (quote) {
      if (char === quote && previous !== "\\") quote = "";
      continue;
    }
    if (char === "\"" || char === "'") quote = char;
    else if ("([{".includes(char)) depth += 1;
    else if (")]}".includes(char)) depth -= 1;
    else if (char === "," && depth === 0) {
      args.push(body.slice(start, index).trim());
      start = index + 1;
    }
  }
  args.push(body.slice(start).trim());
  return args.filter((item, index) => item || index < args.length - 1);
}

function inferExpression(expression, declarations) {
  const value = expression.trim();
  if (/^[+-]?\d+$/.test(value)) return { type: "int" };
  if (/^[+-]?(?:\d+\.\d*|\d*\.\d+)(?:[eE][+-]?\d+)?$/.test(value)) return { type: "double" };
  if (/^".*"$/.test(value)) return { type: "string" };
  if (/^(true|false)$/i.test(value)) return { type: "bool" };
  if (/^PERIOD_[A-Z0-9_]+$/.test(value)) return { type: "ENUM_TIMEFRAMES" };
  if (/^PRICE_[A-Z0-9_]+$/.test(value)) return { type: "ENUM_APPLIED_PRICE" };
  if (/^MODE_[A-Z0-9_]+$/.test(value)) return { type: "ENUM_MA_METHOD" };
  if (/^STO_[A-Z0-9_]+$/.test(value)) return { type: "ENUM_STO_PRICE" };
  const identifier = simpleIdentifier(value);
  return { type: identifier ? declarations.get(identifier) || "unknown" : "unknown" };
}

function isHighConfidenceTypeMismatch(expected, actual) {
  if (!actual || actual === "unknown" || expected.includes("|") || expected.endsWith("[]")) return false;
  if (INTEGER_TYPES.has(expected) && FLOAT_TYPES.has(actual)) return true;
  if (expected.startsWith("ENUM_") && FLOAT_TYPES.has(actual)) return true;
  if (expected === "string" && actual !== "string") return true;
  return false;
}

function semanticParameterMismatch(parameters, index, expression) {
  const normalized = normalizeWords(expression);
  if (!normalized || /^[-+]?\d/.test(expression.trim()) || /^PRICE_|^PERIOD_|^MODE_|^STO_/.test(expression.trim())) return null;
  const expected = parameters[index];
  if (
    expected.name === "property_id" &&
    /^(?:DEAL|ORDER|POSITION|HISTORY_ORDER)_[A-Z0-9_]+$/.test(expression.trim())
  ) {
    return null;
  }
  if (matchesAliases(normalized, expected.aliases)) return null;
  for (let otherIndex = 0; otherIndex < parameters.length; otherIndex += 1) {
    if (otherIndex === index) continue;
    const other = parameters[otherIndex];
    if (matchesAliases(normalized, other.aliases) && hasDistinctAlias(other, expected)) return { other, otherIndex };
  }
  return null;
}

function matchesAliases(normalized, aliases = []) {
  return aliases.some((alias) => normalized.includes(normalizeWords(alias)));
}

function hasDistinctAlias(left, right) {
  return left.aliases.some((alias) => !right.aliases.map(normalizeWords).includes(normalizeWords(alias)));
}

function normalizeWords(value) {
  return String(value || "").replace(/[^A-Za-z0-9]/g, "").toLowerCase();
}

function assignedIdentifierBefore(source, callStart) {
  const prefix = source.slice(Math.max(0, callStart - 160), callStart);
  const match = prefix.match(/([A-Za-z_][A-Za-z0-9_]*)\s*=\s*$/);
  return match?.[1] || "";
}

function simpleIdentifier(value) {
  const match = String(value || "").trim().match(/^([A-Za-z_][A-Za-z0-9_]*)$/);
  return match?.[1] || "";
}

function integerLiteral(value) {
  const text = String(value || "").trim();
  return /^[-+]?\d+$/.test(text) ? Number(text) : null;
}

function unsupportedIdentifierFindings(source) {
  const findings = [];
  const searchable = maskMql5CommentsAndStrings(source);
  const declaredFunctions = new Set(collectFunctionRanges(source).map((item) => item.name));
  const unsupported = [
    {
      identifier: "TRADE_TRANSACTION_ORDER_FILLED",
      severity: "error",
      code: "unsupported_trade_transaction_type",
      message: "TRADE_TRANSACTION_ORDER_FILLED is not an MQL5 trade transaction type; use TRADE_TRANSACTION_DEAL_ADD for executed deals or TRADE_TRANSACTION_HISTORY_ADD for history-order events.",
      documentation_url: "https://www.mql5.com/en/docs/constants/tradingconstants/enum_trade_transaction_type"
    },
    {
      identifier: "SELECT_BY_TICKET",
      severity: "error",
      code: "mql4_order_select_mode",
      message: "SELECT_BY_TICKET is an MQL4 OrderSelect mode and is not valid for MQL5 OrderSelect(). MQL5 OrderSelect takes only the order ticket.",
      documentation_url: "https://www.mql5.com/en/docs/trading/orderselect"
    },
    {
      identifier: "TimeHour",
      severity: "error",
      code: "mql4_time_component_helper",
      message: "TimeHour() is not available in MQL5. Use TimeToStruct() or the canonical CurrentServerMinutes() time primitive.",
      documentation_url: "https://www.mql5.com/en/docs/dateandtime/timetostruct"
    },
    {
      identifier: "POSITION_TYPE_NONE",
      severity: "error",
      code: "unsupported_position_type",
      message: "POSITION_TYPE_NONE is not an MQL5 position type. Use a separate boolean to represent the absence of a selected position.",
      documentation_url: "https://www.mql5.com/en/docs/constants/tradingconstants/positionproperties"
    },
    {
      identifier: "iEMA",
      severity: "error",
      code: "unsupported_indicator_identifier",
      message: "iEMA() is not a built-in MQL5 indicator. Use iMA() with MODE_EMA.",
      documentation_url: "https://www.mql5.com/en/docs/indicators/ima"
    },
    {
      identifier: "iDonchian",
      severity: "error",
      code: "unsupported_indicator_identifier",
      message: "iDonchian() is not a built-in MQL5 indicator. Calculate Donchian bounds from completed price bars.",
      documentation_url: "https://www.mql5.com/en/docs/series/ihighest",
      allow_custom_declaration: true
    },
    {
      identifier: "iROC",
      severity: "error",
      code: "unsupported_indicator_identifier",
      message: "iROC() is not a built-in MQL5 indicator. Calculate rate of change from completed iClose() values or use an iMomentum() handle with 100-centered thresholds.",
      documentation_url: "https://www.mql5.com/en/docs/indicators/imomentum",
      allow_custom_declaration: true
    },
    {
      identifier: "iVWAP",
      severity: "error",
      code: "unsupported_indicator_identifier",
      message: "iVWAP() is not a built-in MQL5 indicator, and Tiro prohibits VWAP and other volume-derived mechanisms. Use an approved price/time hypothesis instead of a local volume calculation or iCustom().",
      documentation_url: "https://www.mql5.com/en/docs/series/copyrates",
      allow_custom_declaration: true
    }
  ];
  for (const item of unsupported) {
    if (item.allow_custom_declaration && declaredFunctions.has(item.identifier)) continue;
    const regex = new RegExp(`\\b${item.identifier}\\b`, "g");
    let match;
    while ((match = regex.exec(searchable))) {
      findings.push({
        severity: item.severity,
        code: item.code,
        api: item.identifier,
        ...lineColumn(source, match.index),
        message: item.message,
        documentation_url: item.documentation_url
      });
    }
  }
  return findings;
}

function lineColumn(source, index) {
  const before = source.slice(0, index);
  const lines = before.split(/\r?\n/);
  return { line: lines.length, column: lines.at(-1).length + 1 };
}

function finding(severity, code, call, message, documentationUrl, details = {}) {
  return { severity, code, api: call.name, line: call.line, column: call.column, message, documentation_url: documentationUrl, ...details };
}

function deduplicateFindings(findings) {
  const seen = new Set();
  return findings.filter((item) => {
    const key = `${item.code}|${item.line}|${item.argument_index ?? ""}|${item.message}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}
