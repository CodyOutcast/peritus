import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import vm from "node:vm";
import { compactCompileDiagnostics, compileDiagnosticKinds, compileProblemRecovered } from "../../services/mql5_validation/compile_diagnostics.mjs";
import { validateMql5ApiSemantics } from "../../services/mql5_validation/mql5_semantic_validator.mjs";

const brace = { errors: 1, error_lines: ["source.mq5(12,1) : error 175: '}' - expressions are not allowed on a global scope"] };
const sort = { errors: 1, error_lines: ["source.mq5(8,4) : error 199: wrong parameters count"], compile_log_tail: "information: info    built-in: bool ArraySort(T&[...])" };
const date = { errors: 1, error_lines: ["source.mq5(7,4) : error 256: undeclared identifier 'date'"] };
assert.deepEqual(compileDiagnosticKinds(brace), ["unexpected_global_closing_brace"]);
assert.deepEqual(compileDiagnosticKinds(sort), ["arraysort_argument_count"]);
assert.deepEqual(compileDiagnosticKinds(date), ["undeclared_date_identifier"]);
assert.equal(compactCompileDiagnostics(sort).built_in_signatures[0], "built-in: bool ArraySort(T&[...])");
assert.deepEqual(compileDiagnosticKinds(null), []);
assert.deepEqual(compileDiagnosticKinds({ error_lines: "malformed log field" }), []);
assert.deepEqual(compactCompileDiagnostics(null).diagnostics, []);

const failure = (strategy_id, at, diagnostics) => ({ event: "candidate.compile_failed", strategy_id, at, diagnostics });
const group = { latest_detail: "unexpected_global_closing_brace", strategies: new Set(["A", "B"]), events: [failure("A", "2026-09-09T01:00:00Z", brace), failure("B", "2026-09-09T01:01:00Z", brace)] };
const recovery = [{ event: "candidate.compile_ok", strategy_id: "A", at: "2026-09-09T01:02:00Z" }, failure("B", "2026-09-09T01:03:00Z", sort)];
assert.equal(compileProblemRecovered(group, recovery), true);
assert.equal(compileProblemRecovered(group, recovery.slice(0, 1)), false, "Every affected candidate needs evidence.");
assert.equal(compileProblemRecovered(group, [{ event: "cycle.start", strategy_id: "C", at: "2026-09-09T01:04:00Z" }]), false);
assert.equal(compileProblemRecovered(group, [recovery[0], failure("B", "2026-09-09T01:03:00Z", { ...sort, errors: 2 })]), false, "Incomplete diagnostics do not prove recovery.");

const invalid = validateMql5ApiSemantics("void OnTick(){ double values[3]; ArraySort(values, 3, 0); }");
assert.ok(invalid.findings.some((x) => x.code === "api_argument_count" && /ArraySort expects 1/.test(x.message)));
assert.equal(validateMql5ApiSemantics("void OnTick(){ double values[3]; ArraySort(values); }").ok, true);

// Exercise the actual report classifier without starting a server or database.
const server = readFileSync(new URL("../../services/management_api/server.mjs", import.meta.url), "utf8");
const context = vm.createContext({
  compileDiagnosticKinds,
  compactCompileDiagnostics,
  join,
  autonomousLoopLogDir: "test-logs",
  utcDateStampsBetween: () => ["20260909"],
  isSensitiveLogKey: (key) => key === "token",
  activityEvent: (e) => e.event || "",
  normalizeActivityStatus: (s) => s || "",
  sanitizeLogText: (s) => s || "",
  logTime: (e) => e.at,
  extractFailureReason: () => "compile_failed"
});
for (const name of ["sanitizeLogText", "redactLogValue", "coerceLogLevel", "redactLogEntry", "readAutonomousLoopWindow", "classifyProblem", "compileFailureKind", "problemNeedsHumanAttention", "problemCategoryFromText", "problemTitleFromText", "extractJsonPayload", "attemptedFixesForText"]) {
  const start = server.indexOf(`function ${name}(`);
  const end = server.indexOf("\nfunction ", start + 1);
  vm.runInContext(server.slice(start, end), context);
}
context.modelProblemHasActiveBoundedRetry = () => false;
const stopped = (strategy_id) => ({ at: "2026-09-09T02:00:00Z", strategy_id, event: "candidate.terminal_failed", message: "Stopped paid compile repair because it returned unchanged source." });
const a = context.classifyProblem(stopped("A"), [failure("A", "2026-09-09T01:00:00Z", sort)]);
const b = context.classifyProblem(stopped("B"), [failure("B", "2026-09-09T01:00:00Z", date)]);
assert.notEqual(a.key, b.key, "Unrelated repair defects must not trigger a single recurring-defect alert.");
const terminal = { ...stopped("A"), pid: 123 };
const propagated = { ...terminal, event: "work_item.failed", status: "failed", strategy_id: undefined, at: "2026-09-09T02:00:01Z" };
const history = [failure("A", "2026-09-09T01:59:00Z", sort), terminal];
const linked = context.classifyProblem(propagated, history);
assert.equal(linked.strategy_id, "A", "Immediate work-item propagation retains candidate ownership.");
assert.equal(linked.detail, a.detail);
assert.notEqual(linked.key, a.key, "Terminal and propagated groups remain separate until count-preserving merge.");
assert.equal(context.classifyProblem({ ...propagated, pid: 456 }, history).strategy_id, null, "Do not link another worker's failure.");
assert.equal(context.classifyProblem({ ...propagated, at: "2026-09-09T02:01:00Z" }, history).strategy_id, null, "Do not link a stale terminal event.");
assert.equal(context.classifyProblem(propagated, [...history, { ...terminal, strategy_id: "B" }]).strategy_id, null, "Ambiguous attribution must stay unknown.");

context.readJsonlFile = () => [{
  ...failure("A", "2026-09-09T01:59:00Z", {
    ...sort,
    compile_log_tail: `${"including standard library\n".repeat(150)}${sort.compile_log_tail}`
  }),
  token: "must-not-leak"
}];
const [redacted] = context.readAutonomousLoopWindow(new Date("2026-09-09T00:00:00Z"), new Date("2026-09-10T00:00:00Z"));
assert.equal(redacted.token, "<redacted>");
assert.equal(redacted.diagnostics.compile_log_tail.length, 2000);
assert.ok(!redacted.diagnostics.compile_log_tail.includes("ArraySort"));
assert.equal(context.compileFailureKind(redacted.diagnostics), "arraysort_argument_count", "Preserve the built-in signature before log redaction truncates the tail.");
assert.equal(context.problemNeedsHumanAttention({ category: "compile", strategies: new Set(["A", "B"]), count: 4 }, "agent_recovered"), false);
assert.equal(context.problemNeedsHumanAttention({ category: "compile", strategies: new Set(["A", "B", "C"]), count: 4 }, "agent_recovered"), true, "Real recurrence remains actionable.");
console.log(JSON.stringify({ ok: true, compiler_evidence_preserved: true, arraysort_preflight: true, per_candidate_recovery: true, distinct_defect_reporting: true }));
