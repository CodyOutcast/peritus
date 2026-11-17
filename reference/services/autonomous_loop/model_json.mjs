import { createHash } from "node:crypto";

export class ModelJsonParseError extends Error {
  constructor(message, signature) {
    super(message);
    this.name = "ModelJsonParseError";
    this.signature = signature;
    this.model_response_signature = signature;
  }
}

export function extractJsonObject(text) {
  const trimmed = String(text || "").trim();
  const unfenced = trimmed
    .replace(/^```(?:json)?\s*/i, "")
    .replace(/\s*```$/i, "")
    .trim();
  const candidates = [unfenced];
  const start = unfenced.indexOf("{");
  const end = unfenced.lastIndexOf("}");
  if (start >= 0 && end > start) candidates.push(unfenced.slice(start, end + 1));
  let lastError = null;
  for (const candidate of candidates) {
    for (const body of [candidate, escapeControlCharactersInsideJsonStrings(candidate)]) {
      try {
        const parsed = JSON.parse(body);
        if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
          throw new ModelJsonParseError("Model output must be a JSON object.", modelOutputSignature(unfenced));
        }
        return parsed;
      } catch (error) {
        if (error instanceof ModelJsonParseError) throw error;
        lastError = error;
      }
    }
  }
  const parseMessage = String(lastError?.message || lastError || "unknown parse error").slice(0, 300);
  throw new ModelJsonParseError(
    `Model output was not parseable JSON: ${parseMessage}`,
    modelOutputSignature(unfenced, { parse_error: parseMessage })
  );
}

export function modelOutputSignature(text, extra = {}) {
  const value = String(text || "");
  const trimmed = value.trim();
  const scan = scanJsonShape(trimmed);
  return {
    sha256_16: createHash("sha256").update(value).digest("hex").slice(0, 16),
    char_count: value.length,
    trimmed_char_count: trimmed.length,
    starts_with: classifyBoundaryChar(trimmed[0]),
    ends_with: classifyBoundaryChar(trimmed[trimmed.length - 1]),
    has_markdown_fence: /^```/i.test(trimmed) || /```$/i.test(trimmed),
    first_object_offset: trimmed.indexOf("{"),
    last_object_offset: trimmed.lastIndexOf("}"),
    object_opens: scan.objectOpens,
    object_closes: scan.objectCloses,
    array_opens: scan.arrayOpens,
    array_closes: scan.arrayCloses,
    unterminated_string: scan.inString,
    dangling_escape: scan.escaped,
    ...extra
  };
}

function escapeControlCharactersInsideJsonStrings(value) {
  let output = "";
  let inString = false;
  let escaped = false;
  for (const char of String(value || "")) {
    if (!inString) {
      output += char;
      if (char === "\"") inString = true;
      continue;
    }
    if (escaped) {
      output += char;
      escaped = false;
      continue;
    }
    if (char === "\\") {
      output += char;
      escaped = true;
      continue;
    }
    if (char === "\"") {
      output += char;
      inString = false;
      continue;
    }
    const code = char.charCodeAt(0);
    if (code < 0x20) {
      const replacements = { "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t" };
      output += replacements[char] || `\\u${code.toString(16).padStart(4, "0")}`;
      continue;
    }
    output += char;
  }
  return output;
}

function scanJsonShape(value) {
  const shape = {
    objectOpens: 0,
    objectCloses: 0,
    arrayOpens: 0,
    arrayCloses: 0,
    inString: false,
    escaped: false
  };
  for (const char of String(value || "")) {
    if (shape.inString) {
      if (shape.escaped) {
        shape.escaped = false;
      } else if (char === "\\") {
        shape.escaped = true;
      } else if (char === "\"") {
        shape.inString = false;
      }
      continue;
    }
    if (char === "\"") {
      shape.inString = true;
    } else if (char === "{") {
      shape.objectOpens += 1;
    } else if (char === "}") {
      shape.objectCloses += 1;
    } else if (char === "[") {
      shape.arrayOpens += 1;
    } else if (char === "]") {
      shape.arrayCloses += 1;
    }
  }
  return shape;
}

function classifyBoundaryChar(char) {
  if (!char) return "empty";
  if (/[A-Za-z]/.test(char)) return "letter";
  if (/[0-9]/.test(char)) return "digit";
  if (/\s/.test(char)) return "space";
  return char;
}
