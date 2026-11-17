import { hasSingleMql5SourceHeader } from "./source_header.mjs";

const COPY_FUNCTION = String.raw`Copy(?:Buffer|Rates|Open|High|Low|Close|Time|Spread|TickVolume|RealVolume)`;

export function validateMql5CleanStyle(source) {
  const text = String(source || "");
  // A final line terminator does not introduce another source line. Validation
  // must agree before compilation and after artifact writers add that terminator.
  const lines = text.replace(/\r?\n$/, "").split(/\r?\n/);
  const metadataHeader = findMetadataHeader(text);
  const onTick = functionBody(text, "OnTick");
  const commentLineCount = lines.filter((line) => /^\s*\/\//.test(line)).length;
  const conditionalCopyCall =
    new RegExp(String.raw`\bif\s*\([^\r\n;]{0,260}\b${COPY_FUNCTION}\s*\(`, "i").test(text) ||
    new RegExp(String.raw`\b${COPY_FUNCTION}\s*\([^\r\n;]*\)\s*(?:!=|==|<=|>=|<|>)`, "i").test(text) ||
    new RegExp(String.raw`\b(?:bool|int|long|uint|ulong)\s+\w+\s*=\s*${COPY_FUNCTION}\s*\(`, "i").test(text);

  const checks = {
    has_single_source_header: hasSingleMql5SourceHeader(text),
    has_compact_source_header:
      Boolean(metadataHeader) &&
      metadataHeader.line_count <= 12 &&
      metadataHeader.character_count <= 1600,
    keeps_source_compact: lines.length <= 450,
    keeps_ontick_compact: !onTick || onTick.line_count <= 100,
    avoids_comment_sprawl: commentLineCount <= Math.max(24, Math.ceil(lines.length * 0.1)),
    avoids_banner_comment_boilerplate: !/^\s*\/\/[+\-=*]{6,}/m.test(text),
    avoids_empty_property_boilerplate: !/^\s*#property\s+(?:copyright|link)\s+""\s*$/mi.test(text),
    avoids_invalid_handle_boilerplate: !/\bINVALID_HANDLE\b/.test(text),
    uses_direct_copy_calls: !conditionalCopyCall,
    avoids_exact_minute_time_triggers: !hasExactMinuteTimeTrigger(text)
  };
  const errors = Object.entries(checks)
    .filter(([, passed]) => !passed)
    .map(([name]) => name);

  return {
    ok: errors.length === 0,
    checks,
    errors,
    metrics: {
      line_count: lines.length,
      comment_line_count: commentLineCount,
      metadata_header_line_count: metadataHeader?.line_count || 0,
      metadata_header_character_count: metadataHeader?.character_count || 0,
      on_tick_line_count: onTick?.line_count || 0
    }
  };
}

function hasExactMinuteTimeTrigger(source) {
  const code = stripMql5CommentsAndStrings(source);
  return [
    /\bIsExactServerTime\s*\(/i,
    /\bCurrentServerMinutes\s*\(\s*\)\s*==/i,
    /==\s*CurrentServerMinutes\s*\(\s*\)/i,
    /\bif\s*\([^)]*\b(?:current|now|server)[A-Za-z0-9_]*Minutes?[A-Za-z0-9_]*\b\s*==/i,
    /\bif\s*\([^)]*==\s*\b(?:current|now|server)[A-Za-z0-9_]*Minutes?[A-Za-z0-9_]*\b/i,
    /\bif\s*\([^)]*\.\s*min\s*==/i,
    /\bif\s*\([^)]*==\s*[^)]*\.\s*min\b/i
  ].some((pattern) => pattern.test(code));
}

function stripMql5CommentsAndStrings(source) {
  return String(source || "")
    .replace(/\/\*[\s\S]*?\*\//g, " ")
    .replace(/(^|[^:])\/\/.*$/gm, "$1 ")
    .replace(/"(?:\\.|[^"\\])*"/g, "\"\"")
    .replace(/'(?:\\.|[^'\\])*'/g, "''");
}

function findMetadataHeader(source) {
  const prefix = source.slice(0, 5000);
  for (const match of prefix.matchAll(/\/\*([\s\S]*?)\*\//g)) {
    if (!/Strategy (?:ID|Name)\s*:/i.test(match[1])) continue;
    return {
      line_count: match[0].split(/\r?\n/).length,
      character_count: match[0].length
    };
  }
  return null;
}

function functionBody(source, name) {
  const signature = new RegExp(String.raw`\bvoid\s+${name}\s*\(\s*\)\s*\{`, "i");
  const match = signature.exec(source);
  if (!match) return null;
  const open = source.indexOf("{", match.index);
  let depth = 0;
  for (let index = open; index < source.length; index += 1) {
    if (source[index] === "{") depth += 1;
    if (source[index] === "}") depth -= 1;
    if (depth === 0) {
      return { line_count: source.slice(open + 1, index).split(/\r?\n/).length };
    }
  }
  return null;
}
