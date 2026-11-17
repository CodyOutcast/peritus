import { extractMql5Functions } from "./mql5_primitives.mjs";

export function validateFilterToggleSourceContract(source) {
  const text = String(source || "");
  const declaration = text.match(/\binput\s+bool\s+UseFilters\s*=\s*true\s*;/i)?.[0] || "";
  const passesFilters = extractMql5Functions(text).get("PassesFilters")?.source || "";
  const errors = [];

  if (!declaration) errors.push("missing_use_filters_input");
  if (!/\bif\s*\(\s*!\s*UseFilters\s*\)\s*(?:\{\s*)?return\s+true\s*;\s*(?:\})?/i.test(passesFilters)) {
    errors.push("missing_passes_filters_bypass");
  }

  const outsidePassesFilters = stripComments(
    text.replace(declaration, "").replace(passesFilters, "")
  );
  if (/\bUseFilters\b/.test(outsidePassesFilters)) {
    errors.push("use_filters_outside_passes_filters");
  }

  return { ok: errors.length === 0, errors };
}

export function assertFilterToggleSourceContract(source) {
  const result = validateFilterToggleSourceContract(source);
  if (result.ok) return;
  throw new Error(`Filtered candidate source violates the UseFilters contract: ${result.errors.join(", ")}.`);
}

// Restore only omitted diagnostic plumbing in a new draft. When enabled,
// the existing filter body and trading behavior remain unchanged.
export function restoreMissingFilterToggleContract(source) {
  const text = String(source || "");
  const validation = validateFilterToggleSourceContract(text);
  if (validation.ok) return text;
  const repairable = new Set(["missing_use_filters_input", "missing_passes_filters_bypass"]);
  const passesFilters = extractMql5Functions(text).get("PassesFilters")?.source;
  const input = /^[ \t]*input\s+(?:int|double|bool|string|long|uint|ulong)\s+/m.exec(text);
  if (!passesFilters || !input || validation.errors.some(error => !repairable.has(error))) {
    assertFilterToggleSourceContract(text);
  }
  let repaired = text;
  if (validation.errors.includes("missing_passes_filters_bypass")) {
    repaired = repaired.replace(passesFilters, passesFilters.replace("{", "{\n   if(!UseFilters) return true;"));
  }
  if (validation.errors.includes("missing_use_filters_input")) {
    repaired = `${repaired.slice(0, input.index)}input bool UseFilters = true;\n${repaired.slice(input.index)}`;
  }
  assertFilterToggleSourceContract(repaired);
  return repaired;
}

function stripComments(source) {
  return String(source || "")
    .replace(/\/\*[\s\S]*?\*\//g, " ")
    .replace(/(^|[^:])\/\/.*$/gm, "$1 ");
}
