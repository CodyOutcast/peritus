import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { validateMql5CleanStyle } from "../../services/mql5_validation/mql5_clean_style_validator.mjs";
import { replaceMql5SourceHeader } from "../../services/mql5_validation/source_header.mjs";

const workspaceRoot = resolve(process.cwd());
const template = readFileSync(resolve(workspaceRoot, "templates", "mql5", "tiro_strategy_template.mq5"), "utf8");
const templateResult = validateMql5CleanStyle(template);
assert.equal(templateResult.ok, true, JSON.stringify(templateResult, null, 2));

// The 450th line remains the 450th line when artifact writers terminate it.
const boundary = Array.from({ length: 450 }, () => "int line;").join("\n");
for (const ending of ["", "\n", "\r\n"]) {
  const result = validateMql5CleanStyle(boundary + ending);
  assert.equal(result.metrics.line_count, 450);
  assert.equal(result.checks.keeps_source_compact, true);
}
assert.equal(validateMql5CleanStyle(boundary + "\nint extra;\n").checks.keeps_source_compact, false);

const header = template.match(/^\/\*[\s\S]*?\*\//)[0];
const staleLineHeader = `// Strategy ID: OLD
// Variant ID: OLD-V1
// Strategy Name: Old_XAUUSD_H1
// Strategy Family: momentum
// Intended Asset: XAUUSD
// Intended Timeframe: H1
// Rule: Trade gold.
`;
const staleBlockHeader = `/*
 * Strategy ID: OLD
 * Strategy Name: Old_XAUUSD_H1
 * Intended Asset: XAUUSD
 * Intended Timeframe: H1
 */`;
const executable = `const string example = "// Intended Asset: XAUUSD";
const string blockExample = "/* Strategy ID: literal */";
// Explain the completed-bar entry.
/* Keep this implementation note. */
void Example() { Print(example); }
`;
for (const oldHeader of [staleLineHeader, staleBlockHeader, `${staleBlockHeader}\n${staleLineHeader}`]) {
  const dirty = `${header}\n${oldHeader}\n${executable}`;
  assert.equal(validateMql5CleanStyle(dirty).checks.has_single_source_header, false);
  const normalized = replaceMql5SourceHeader(dirty, header);
  assert.equal(validateMql5CleanStyle(normalized).ok, true);
  assert(normalized.endsWith(executable), "Executable code and unrelated comments must remain unchanged.");
  assert.doesNotMatch(normalized, /Old_XAUUSD_H1/);
  assert.equal(replaceMql5SourceHeader(normalized, header), normalized);
}
const onlyLineHeader = replaceMql5SourceHeader(`${staleLineHeader}${executable}`, header);
assert.equal(validateMql5CleanStyle(onlyLineHeader).ok, true);
assert(onlyLineHeader.endsWith(executable));
const crlfExecutable = executable.replace(/\n/g, "\r\n");
assert(replaceMql5SourceHeader(`${staleLineHeader.replace(/\n/g, "\r\n")}${crlfExecutable}`, header).endsWith(crlfExecutable));
assert.equal(validateMql5CleanStyle(header.replace("Intended Asset: XAUUSD", "Intended Asset: XAUUSD\nIntended Asset: USDJPY")).checks.has_single_source_header, false);
assert.match(replaceMql5SourceHeader(`int${staleBlockHeader} value = 1;`, header), /int  value = 1;/);
const legacyIdentity = `// Strategy: Old_USDJPY_H1 | ID: OLD | Variant: OLD-V1
// Family: momentum | Asset: USDJPY | Intended timeframe: H1 (runtime PERIOD_CURRENT)
// magic: 202610231
`;
const legacyNormalized = replaceMql5SourceHeader(`${header}\n${legacyIdentity}${executable}`, header);
assert.doesNotMatch(legacyNormalized, /Old_USDJPY_H1|202610231|Variant: OLD-V1/);
assert(legacyNormalized.endsWith(executable));
assert.equal(replaceMql5SourceHeader(legacyNormalized, header), legacyNormalized);

const noisy = `${template}
int noisyHandle = INVALID_HANDLE;
bool NoisyIndicatorRead()
  {
   double values[1];
   if(CopyBuffer(noisyHandle, 0, 1, 1, values) != 1)
      return false;
   return true;
  }
`;
const noisyResult = validateMql5CleanStyle(noisy);
assert.equal(noisyResult.ok, false);
assert(noisyResult.errors.includes("avoids_invalid_handle_boilerplate"));
assert(noisyResult.errors.includes("uses_direct_copy_calls"));

const exactMinuteTrigger = `${template}
int CurrentServerMinutes() { return 0; }
void BadExactMinuteTrigger()
  {
   if(CurrentServerMinutes() == 23 * 60 + 0)
      return;
  }
`;
const exactMinuteResult = validateMql5CleanStyle(exactMinuteTrigger);
assert.equal(exactMinuteResult.ok, false);
assert(exactMinuteResult.errors.includes("avoids_exact_minute_time_triggers"));

const namedMinuteTrigger = `${template}
int CurrentServerMinutes() { return 0; }
void BadNamedMinuteTrigger()
  {
   int currentMinuteOfDay = CurrentServerMinutes();
   if(currentMinuteOfDay == 23 * 60 + 0)
      return;
  }
`;
const namedMinuteResult = validateMql5CleanStyle(namedMinuteTrigger);
assert.equal(namedMinuteResult.ok, false);
assert(namedMinuteResult.errors.includes("avoids_exact_minute_time_triggers"));

console.log(JSON.stringify({
  ok: true,
  template_metrics: templateResult.metrics,
  rejected_patterns: [...new Set([...noisyResult.errors, ...exactMinuteResult.errors, ...namedMinuteResult.errors])]
}, null, 2));
