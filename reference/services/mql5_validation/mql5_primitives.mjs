import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const defaultPrimitiveRoot = join(workspaceRoot, "templates", "mql5", "primitives");
const registryCache = new Map();

export function loadMql5PrimitiveRegistry(options = {}) {
  const root = resolve(options.root || defaultPrimitiveRoot);
  if (registryCache.has(root)) return registryCache.get(root);

  const catalogPath = join(root, "catalog.json");
  if (!existsSync(catalogPath)) {
    throw new Error(`Missing MQL5 primitive catalog: ${catalogPath}`);
  }
  const catalog = JSON.parse(readFileSync(catalogPath, "utf8"));
  const primitiveFiles = Array.isArray(catalog.primitive_files) ? catalog.primitive_files : [];
  const functionsByName = new Map();
  const files = primitiveFiles.map((entry) => {
    const path = join(root, entry.path);
    const source = readFileSync(path, "utf8");
    const functions = extractMql5Functions(source);
    for (const name of entry.function_names || []) {
      const fn = functions.get(name);
      if (!fn) {
        throw new Error(`Primitive ${entry.id} declares missing function ${name} in ${entry.path}`);
      }
      functionsByName.set(name, {
        primitive_id: entry.id,
        category: entry.category || "general",
        source_file: entry.path,
        name,
        source: fn.source,
        normalized_source: normalizeMql5FunctionSource(fn.source)
      });
    }
    return { ...entry, source, functions: [...functions.values()] };
  });

  const registry = {
    root,
    catalog,
    files,
    functions_by_name: functionsByName,
    required_function_names: uniqueStrings(primitiveFiles.flatMap((entry) => entry.required_function_names || [])),
    discouraged_aliases: Array.isArray(catalog.discouraged_aliases) ? catalog.discouraged_aliases : []
  };
  registryCache.set(root, registry);
  return registry;
}

export function mql5PrimitiveCatalogSummary(options = {}) {
  const registry = loadMql5PrimitiveRegistry(options);
  return {
    version: registry.catalog.version || 1,
    description: registry.catalog.description || "",
    principles: registry.catalog.principles || [],
    primitive_files: registry.files.map((file) => ({
      id: file.id,
      category: file.category,
      function_names: file.function_names || [],
      required_function_names: file.required_function_names || [],
      preferred_for: file.preferred_for || [],
      notes: file.notes || []
    })),
    discouraged_aliases: registry.discouraged_aliases
  };
}

export function mql5PrimitivePromptGuide(options = {}) {
  const registry = loadMql5PrimitiveRegistry(options);
  const maxSourceChars = Math.max(1000, Number(options.maxSourceChars || 24000));
  const lines = [
    "Canonical MQL5 primitive registry:",
    registry.catalog.description || "Approved reusable helper primitives.",
    "",
    "Rules:",
    "- Copy approved helper functions verbatim when their mechanics are needed; only strategy-specific signal/filter logic should vary.",
    "- Keep generated EAs one-file; do not add #include references to this registry.",
    "- Do not invent alternate helper names for exposure, risk, execution, order cleanup, or time mechanics.",
    "- If a helper name from the registry appears in source, its implementation must match the registry.",
    "- Portfolio compatibility: use global CTrade objects and Magic/StrategyComment ownership checks. Keep _Symbol and PERIOD_CURRENT; the portfolio generator supplies each component's context and shared isolation helpers.",
    "- Use the approved exposure, cleanup, and DEAL_ADD transaction primitives. Raw OrderSend, account-wide history counters, terminal globals/files, timers, and custom account-access classes need a reviewed portfolio adapter. Reconstruct restart-sensitive exits from owned open-position and completed-bar data where possible; never change the thesis to bypass compatibility.",
    "- Author standalone strategy code only. Do not emit portfolio slot names, TiroPortfolio helpers, or portfolio wrappers; assembly supplies them. A portfolio compatibility hold means adaptation is needed, not that the strategy's trading thesis failed.",
    "",
    "Primitive groups:"
  ];

  for (const file of registry.files) {
    lines.push(`- ${file.id}: ${(file.function_names || []).join(", ")}`);
    if (file.preferred_for?.length) lines.push(`  Use for: ${file.preferred_for.join("; ")}.`);
    if (file.notes?.length) lines.push(`  Notes: ${file.notes.join(" ")}`);
  }

  if (registry.discouraged_aliases.length) {
    lines.push("", "Discouraged aliases:");
    for (const alias of registry.discouraged_aliases) {
      lines.push(`- ${alias.pattern} -> ${alias.preferred}: ${alias.reason}`);
    }
  }

  if (options.includeSource !== false) {
    lines.push("", "Approved source snippets:");
    let used = 0;
    for (const file of registry.files) {
      const block = [`// ${file.id}`, file.source.trim(), ""].join("\n");
      if (used + block.length > maxSourceChars) break;
      lines.push(block);
      used += block.length;
    }
  }

  return lines.join("\n").trim();
}

export function validateMql5PrimitiveUsage(source, options = {}) {
  const registry = loadMql5PrimitiveRegistry(options);
  const text = String(source || "");
  const codeText = stripMql5Comments(text);
  const sourceFunctions = extractMql5Functions(text);
  const findings = [];
  const matched = [];
  const missingRequired = [];

  for (const alias of registry.discouraged_aliases) {
    const pattern = safeRegExp(alias.pattern);
    if (pattern && pattern.test(text)) {
      findings.push({
        severity: "error",
        code: "discouraged_helper_alias",
        alias_pattern: alias.pattern,
        preferred: alias.preferred,
        message: `${alias.preferred} is the approved helper; ${alias.reason || "avoid alternate helper names."}`
      });
    }
  }

  for (const required of registry.required_function_names) {
    if (!sourceFunctions.has(required)) missingRequired.push(required);
  }

  for (const [name, primitive] of registry.functions_by_name.entries()) {
    if (sourceFunctions.has(name)) continue;
    const callPattern = new RegExp(`\\b${name}\\s*\\(`);
    if (!callPattern.test(codeText)) continue;
    findings.push({
      severity: "error",
      code: "referenced_primitive_missing",
      primitive_id: primitive.primitive_id,
      function_name: name,
      source_file: primitive.source_file,
      message: `${name} is called but is not defined in this one-file EA. Copy the registry implementation verbatim.`
    });
  }

  for (const [name, sourceFunction] of sourceFunctions.entries()) {
    const primitive = registry.functions_by_name.get(name);
    if (!primitive) continue;
    const normalized = normalizeMql5FunctionSource(sourceFunction.source);
    if (normalized !== primitive.normalized_source) {
      findings.push({
        severity: "error",
        code: "primitive_implementation_drift",
        primitive_id: primitive.primitive_id,
        function_name: name,
        source_file: primitive.source_file,
        message: `${name} differs from approved primitive ${primitive.primitive_id}. Copy the registry implementation verbatim or use a strategy-specific function name for alpha logic.`
      });
    } else {
      matched.push({ primitive_id: primitive.primitive_id, function_name: name });
    }
  }

  for (const name of missingRequired) {
    findings.push({
      severity: "error",
      code: "required_primitive_missing",
      function_name: name,
      message: `${name} is required for generated strategy mechanics.`
    });
  }

  const errors = findings.filter((finding) => finding.severity === "error");
  return {
    ok: errors.length === 0,
    catalog_version: registry.catalog.version || 1,
    checked_function_count: sourceFunctions.size,
    matched_primitive_functions: matched,
    missing_required_functions: missingRequired,
    findings,
    errors: errors.map((finding) => finding.code)
  };
}

export function extractMql5Functions(source) {
  const text = String(source || "");
  const functions = new Map();
  const signatureRegex = /(^|\n)([ \t]*(?:[A-Za-z_][A-Za-z0-9_]*)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^;{}]*\)\s*)\{/g;
  let match;
  while ((match = signatureRegex.exec(text))) {
    const start = match.index + match[1].length;
    const open = signatureRegex.lastIndex - 1;
    const close = matchingBrace(text, open);
    if (close < 0) continue;
    const name = match[3];
    functions.set(name, {
      name,
      signature: match[2].trim(),
      source: text.slice(start, close + 1)
    });
    signatureRegex.lastIndex = close + 1;
  }
  return functions;
}

export function normalizeMql5FunctionSource(source) {
  return stripMql5Comments(String(source || ""))
    .replace(/\s+/g, " ")
    .replace(/\s*([{}()[\],;=+\-*/<>!&|?:])\s*/g, "$1")
    .trim();
}

function stripMql5Comments(source) {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/(^|[^:])\/\/.*$/gm, "$1");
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

function safeRegExp(pattern) {
  try {
    return new RegExp(pattern, "i");
  } catch {
    return null;
  }
}

function uniqueStrings(values) {
  return [...new Set(values.map((value) => String(value || "").trim()).filter(Boolean))];
}
