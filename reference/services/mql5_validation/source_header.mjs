const IDENTITY_FIELD = /^(?:Strategy ID|Variant ID|Strategy Name|Strategy Family|Intended Asset|Intended Timeframe|Rule(?: Summary)?)\s*:/i;
const IDENTITY_BLOCK = /^\s*\*?\s*Strategy (?:ID|Name)\s*:/im;
const LEGACY_IDENTITY_FIELD = /^(?:Strategy|Variant|Family|Asset|Timeframe|Intended timeframe|Magic)\s*:/i;

// Match strings as well as comments so comment-like text inside strings is preserved.
function identityComments(source) {
  const comments = [];
  const tokens = /"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\/\/[^\r\n]*|\/\*[\s\S]*?\*\//g;
  for (const match of String(source || "").matchAll(tokens)) {
    const token = match[0];
    if (token.startsWith("/*") && IDENTITY_BLOCK.test(token.slice(2, -2))) {
      comments.push({ text: token, index: match.index, block: true });
    } else if (token.startsWith("//") && (IDENTITY_FIELD.test(token.slice(2).trimStart())
      || LEGACY_IDENTITY_FIELD.test(token.slice(2).trimStart()))) {
      comments.push({ text: token, index: match.index, block: false });
    }
  }
  return comments;
}

export function replaceMql5SourceHeader(source, header) {
  let text = String(source || "");
  for (const comment of identityComments(text).reverse()) {
    // A space keeps tokens separated when a metadata block occurs between code tokens.
    text = text.slice(0, comment.index) + " " + text.slice(comment.index + comment.text.length);
  }
  return `${header}\n\n${text.trimStart()}`;
}

export function hasSingleMql5SourceHeader(source) {
  const comments = identityComments(source);
  if (comments.length !== 1 || !comments[0].block) return false;
  const fields = comments[0].text.slice(2, -2).split(/\r?\n/)
    .map((line) => line.replace(/^\s*\*?\s*/, ""))
    .filter((line) => IDENTITY_FIELD.test(line))
    .map((line) => line.slice(0, line.indexOf(":")).trim().toLowerCase().replace(/^rule summary$/, "rule"));
  return new Set(fields).size === fields.length;
}

export function readMql5SourceHeader(source) {
  const block = identityComments(source).find((comment) => comment.block);
  const fields = {};
  for (const line of (block?.text.slice(2, -2) || "").split(/\r?\n/)) {
    const declaration = line.replace(/^\s*\*?\s*/, "");
    if (!IDENTITY_FIELD.test(declaration)) continue;
    const colon = declaration.indexOf(":");
    fields[declaration.slice(0, colon).trim().toLowerCase()] = declaration.slice(colon + 1).trim();
  }
  return fields;
}
