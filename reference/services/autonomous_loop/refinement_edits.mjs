import { extractMql5Functions } from "../mql5_validation/mql5_primitives.mjs";

// A refinement may change declared tunable defaults. Preserve their roles while
// keeping the child metadata aligned with its complete source, not the parent.
export function refinedBackboneTunables(tunables, inputs) {
  const defaults = new Map(inputs.map(input => [input.name, input.value]));
  return Object.fromEntries(Object.entries(tunables || {}).map(([name, spec]) => [name,
    !defaults.has(name) ? spec : spec && typeof spec === "object" && !Array.isArray(spec)
      ? { ...spec, default: defaults.get(name) } : defaults.get(name)
  ]));
}

// Apply named numeric input changes or exact, bounded replacements. Unchanged helpers
// never depend on the model reproducing them in its response.
export function applyRefinementEdits(parentSource, edits) {
  if (typeof parentSource !== "string" || !parentSource.trim() || parentSource.length > 60000) {
    throw new Error("Refinement requires the complete parent EA within the source limit.");
  }
  if (!Array.isArray(edits) || !edits.length || edits.length > 12) {
    throw new Error("Refinement requires between one and twelve bounded source edits.");
  }
  let source = parentSource;
  let editChars = 0;
  for (const [index, edit] of edits.entries()) {
    if (typeof edit?.replace === "string" && /(?:unchanged|remaining|rest of (?:the )?)\s*(?:code|source|helpers)?\s*(?:omitted|unchanged here)|\b(?:code|source) omitted\b/i.test(edit.replace)) {
      throw new Error("Refinement replacements must contain executable source, not omitted-code placeholders.");
    }
    if (edit && Object.hasOwn(edit, "function")) {
      if (Object.keys(edit).some(key => !["function", "replace"].includes(key))
        || typeof edit.function !== "string" || !/^[A-Za-z_]\w*$/.test(edit.function)
        || typeof edit.replace !== "string") throw new Error(`Refinement edit ${index + 1} requires a function name and complete replacement.`);
      const original = extractMql5Functions(source).get(edit.function);
      const definitions = source.match(new RegExp(`(?:^|\\n)[ \\t]*[A-Za-z_][A-Za-z0-9_]*\\s+${edit.function}\\s*\\([^;{}]*\\)\\s*\\{`, "g")) || [];
      const replacements = extractMql5Functions(edit.replace);
      const replacement = replacements.get(edit.function);
      if (!original || definitions.length !== 1 || replacements.size !== 1 || !replacement || replacement.source.trim() !== edit.replace.trim()) {
        throw new Error(`Refinement edit ${index + 1} must replace exactly one existing function with its complete same-named definition.`);
      }
      const offset = source.indexOf(original.source);
      if (offset < 0 || source.indexOf(original.source, offset + 1) >= 0) throw new Error("Named refinement function is ambiguous.");
      editChars += original.source.length + edit.replace.length;
      if (editChars > 20000) throw new Error("Refinement edits exceed the 20000-character change budget.");
      const ending = source.includes("\r\n") ? "\r\n" : "\n";
      source = source.slice(0, offset) + edit.replace.replace(/\r\n/g, "\n").replace(/\n/g, ending) + source.slice(offset + original.source.length);
      continue;
    }
    if (edit && Object.hasOwn(edit, "input")) {
      if (Object.keys(edit).some(key => !["input", "value"].includes(key))
        || typeof edit.input !== "string" || !/^[A-Za-z_]\w*$/.test(edit.input)
        || typeof edit.value !== "number" || !Number.isFinite(edit.value)) {
        throw new Error(`Refinement edit ${index + 1} requires an input name and finite numeric value.`);
      }
      const pattern = new RegExp(`^(\\s*input\\s+(int|double|long|uint|ulong)\\s+${edit.input}\\s*=\\s*)([^;\\r\\n]+)(;)`, "gm");
      const matches = [...source.matchAll(pattern)];
      if (matches.length !== 1) throw new Error(`Refinement edit ${index + 1} must name exactly one numeric input.`);
      const [, , type] = matches[0];
      if (type !== "double" && (!Number.isSafeInteger(edit.value)
        || (["uint", "ulong"].includes(type) && edit.value < 0)
        || (type === "int" && (edit.value < -2147483648 || edit.value > 2147483647))
        || (type === "uint" && edit.value > 4294967295))) {
        throw new Error(`Refinement edit ${index + 1} has an invalid ${type} input value.`);
      }
      // Preserve formatting for unchanged values; these often accompany a real edit.
      if (Number(matches[0][3].trim()) !== edit.value) {
        source = source.replace(pattern, (_, prefix, _type, _value, suffix) => `${prefix}${edit.value}${suffix}`);
      }
      continue;
    }
    if (!edit || Object.keys(edit).some(key => !["search", "replace"].includes(key))
      || typeof edit.search !== "string" || !edit.search.trim() || typeof edit.replace !== "string") {
      throw new Error(`Refinement edit ${index + 1} requires nonempty search and string replace fields.`);
    }
    editChars += edit.search.length + edit.replace.length;
    if (editChars > 20000) throw new Error("Refinement edits exceed the 20000-character change budget.");
    const lineEnding = source.includes("\r\n") ? "\r\n" : "\n";
    const normalizeNewlines = text => text.replace(/\r\n/g, "\n").replace(/\n/g, lineEnding);
    const search = normalizeNewlines(edit.search);
    const replacement = normalizeNewlines(edit.replace);
    const offset = source.indexOf(search);
    if (offset < 0 || source.indexOf(search, offset + 1) >= 0) {
      throw new Error(`Refinement edit ${index + 1} must match exactly once in the supplied parent source.`);
    }
    if (search === replacement) continue;
    if (/(?:unchanged|remaining|rest of (?:the )?)\s*(?:code|source|helpers)?\s*(?:omitted|unchanged here)|\b(?:code|source) omitted\b/i.test(edit.replace)) {
      throw new Error("Refinement replacements must contain executable source, not omitted-code placeholders.");
    }
    source = source.slice(0, offset) + replacement + source.slice(offset + search.length);
    if (source.length > 60000) throw new Error("Refined EA exceeds the complete-source limit.");
  }
  if (source.length > 60000) throw new Error("Refined EA exceeds the complete-source limit.");
  if (source === parentSource) throw new Error("Refinement edits leave the parent unchanged.");
  return source;
}
