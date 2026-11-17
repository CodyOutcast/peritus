// Retain compiler evidence before generic prompt compaction strips log tails.
export function compactCompileDiagnostics(diagnostics = {}, source = "") {
  diagnostics = diagnostics && typeof diagnostics === "object" ? diagnostics : {};
  const lines = String(source).split(/\r?\n/);
  const logLines = String(diagnostics.compile_log_tail || "").split(/\r?\n/);
  const raw = [...new Set([
    ...stringLines(diagnostics.error_lines),
    ...stringLines(diagnostics.warning_lines),
    ...stringLines(diagnostics.diagnostic_lines),
    ...logLines.filter((line) => /\b(?:error|warning) \d+:/i.test(line))
  ])];
  return {
    failure_reason: diagnostics.failure_reason,
    errors: diagnostics.errors,
    warnings: diagnostics.warnings,
    built_in_signatures: [...new Set([
      ...stringLines(diagnostics.built_in_signatures),
      ...logLines.filter((line) => /\bbuilt-in:/i.test(line))
        .map((line) => line.slice(line.search(/\bbuilt-in:/i)).trim())
    ])].slice(0, 8),
    diagnostics: raw.slice(0, 8).map((line) => {
      const match = /\((\d+),(\d+)\)\s*:\s*((?:error|warning)\s+\d+:.*)/i.exec(line);
      const lineNumber = Number(match?.[1]);
      return {
        line: lineNumber || undefined,
        column: Number(match?.[2]) || undefined,
        message: (match?.[3] || String(line).replace(/^.*[\\/]/, "")).trim(),
        source_context: lineNumber > 0 && lineNumber <= lines.length
          ? lines.slice(Math.max(0, lineNumber - 3), lineNumber + 2)
            .map((text, index) => `${Math.max(1, lineNumber - 2) + index}: ${text}`)
          : []
      };
    }),
    omitted_diagnostic_count: Math.max(0, raw.length - 8),
    timed_out: diagnostics.timed_out,
    process_error: diagnostics.process_error,
    ex5_exists: diagnostics.ex5_exists
  };
}

export function compileDiagnosticKinds(diagnostics = {}) {
  diagnostics = diagnostics && typeof diagnostics === "object" ? diagnostics : {};
  const errorLines = stringLines(diagnostics.error_lines);
  const lines = errorLines.length ? errorLines : stringLines(diagnostics.diagnostic_lines);
  const log = [diagnostics.compile_log_tail || "", ...stringLines(diagnostics.built_in_signatures)].join("\n");
  return [...new Set(lines.map((line) => {
    if (/CTrade|undeclared identifier '(?:trade|Magic|StrategyComment)'|'\d+' - member function not defined/i.test(line)) return "generated_trade_preamble_invalid";
    if (/undeclared identifier '(?:iEMA|iDonchian)'/i.test(line)) return "unsupported_indicator_constructor";
    if (/undeclared identifier 'POSITION_TYPE_NONE'/i.test(line)) return "unsupported_position_type";
    if (/undeclared identifier 'lastBarTime'/i.test(line)) return "missing_new_bar_state";
    if (/error 175: '\}' - expressions are not allowed on a global scope/i.test(line)) return "unexpected_global_closing_brace";
    if (/wrong parameters count/i.test(line) && /built-in:\s*bool\s+ArraySort\(/i.test(log)) return "arraysort_argument_count";
    if (/undeclared identifier 'date'/i.test(line)) return "undeclared_date_identifier";
    return diagnostics.failure_reason || "compile_errors";
  }))];
}

// A later unrelated candidate is evidence of liveness, not repair of this one.
export function compileProblemRecovered(group, entries) {
  const kind = String(group.latest_detail || "");
  const supported = new Set(["unexpected_global_closing_brace", "arraysort_argument_count", "undeclared_date_identifier"]);
  if (!supported.has(kind) || !group.strategies?.size) return false;
  return [...group.strategies].every((strategyId) => {
    const last = [...group.events].reverse().find((entry) => entry.strategy_id === strategyId);
    if (!last) return false;
    return entries.some((entry) => {
      if (entry.strategy_id !== strategyId || Date.parse(entry.at) <= Date.parse(last.at)) return false;
      if (entry.variant_id && last.variant_id && entry.variant_id !== last.variant_id) return false;
      if (entry.event === "candidate.compile_ok") return true;
      const d = entry.diagnostics;
      // Complete subsequent diagnostics can prove this specific error was fixed
      // even if an independent error still prevents compilation.
      return entry.event === "candidate.compile_failed"
        && Number(d?.errors) > 0 && Array.isArray(d.error_lines) && d.error_lines.length === Number(d.errors)
        && !compileDiagnosticKinds(d).includes(kind);
    });
  });
}

function stringLines(value) {
  return Array.isArray(value) ? value.filter((line) => typeof line === "string") : [];
}
