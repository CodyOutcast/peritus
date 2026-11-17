import {
  extractMql5Functions,
  loadMql5PrimitiveRegistry,
  normalizeMql5FunctionSource
} from "./mql5_primitives.mjs";

export const MQL5_PERIOD_CURRENT_RUNTIME_CONTRACT = [
  "Runtime timeframe contract: intended_timeframe is selected externally by the chart or Strategy Tester; it is not a source-code timeframe enum.",
  "PERIOD_CURRENT resolves to that selected runtime timeframe and is required for strategy series and indicator calls, so it matches the declared intended_timeframe.",
  "A prior completed server day is not PERIOD_CURRENT shift 1 on an intraday chart. If the declared rule needs an exact prior-day range, calculate it from completed PERIOD_CURRENT bars within the prior server-day session using ReadLatestCompletedServerSessionRange; do not replace the day with one bar or request PERIOD_D1.",
  "For a prior clock-hour range [HourStart(currentBar)-3600, HourStart(currentBar)), evaluate bar membership at every eligible new-bar time. On M10, shift 1 is inside that range at HH:00, but outside it at HH:10 through HH:50, when breakouts can occur. A blocked hour-boundary entry alone does not prove an always-false signal. Preserve the declared clock-hour window; do not remove a reference bar or shift the window unless the actual rule requires it.",
  "Never require, suggest, or repair toward a concrete PERIOD_M1/M5/M15/M30/H1/etc. enum; any concrete PERIOD_* timeframe is a source defect, even when its label equals intended_timeframe."
].join(" ");

export const MQL5_PRIMARY_EXIT_RUNTIME_CONTRACT = [
  "Primary-exit runtime contract: all OnTick entry and exit evaluation must remain behind IsNewBar(), including time-boundary exits; a clock boundary therefore executes on the first new-bar tick at or after the boundary and must not be repaired into tick-driven evaluation.",
  "time_boundary may be a declared holding-period or bar-count boundary, or a declared server/session clock boundary; judge it against the supplied strategy metadata rather than assuming it must be an exact wall-clock tick.",
  "A stop loss submitted with an entry or updated through PositionModify is a broker-enforced executable exit; do not require a separate PositionClose call for price to trigger that stop.",
  "A separate safety flatten may coexist with the primary thesis exit and does not contradict it.",
  "For a trailing extreme declared as completed bars since entry (entry bar included), derive entryShift from the position time, skip while entryShift < 1, and scan shifts 1 through entryShift inclusive. entryShift + 1 includes a bar that closed before entry and violates that declaration.",
  "Only report EXIT_MODE_MISMATCH when the declared primary exit is absent or its actual trigger implements a different mode; closing the strategy's positions or pending orders after that trigger is execution cleanup, not a different exit mode."
].join(" ");

export const MQL5_SESSION_FILTER_RUNTIME_CONTRACT = [
  "Session-filter runtime contract: session-hour inputs declared as server-hour windows are evaluated with TimeTradeServer or CurrentServerMinutes; do not require a UTC or local-time conversion unless metadata explicitly declares one.",
  "IsServerTimeInWindow uses a half-open interval: start is included and end is excluded, including for overnight windows; an end argument of 20:00 means 20:00 itself is not eligible.",
  "Overlapping windows combined with the declared OR logic are their intentional union and are not a defect."
].join(" ");

export function blockingMql5SemanticModelIssues(issues, context = {}) {
  return (Array.isArray(issues) ? issues : []).filter((issue) => {
    if (isNonBlockingMql5SemanticIssue(issue, context)) return false;
    const severity = String(issue?.severity || "").toLowerCase();
    if (["error", "warning"].includes(severity)) return true;
    const materialText = semanticIssueText(issue);
    return severity === "note" &&
      /(bug|mismatch|discrep|incorrect|wrong|does not match|actual code|trading behavior|order behavior|risk behavior|timing behavior)/i.test(materialText);
  });
}

export function mql5SemanticModelFailedChecks(modelReview, blockingModelIssues, context = {}) {
  const review = modelReview || {};
  const requiredChecks = [
    "strategy_logic_matches_intent",
    "api_usage_correct",
    "trade_direction_logic_correct",
    "risk_and_order_logic_correct",
    "data_and_time_rules_correct"
  ];
  const failedChecks = requiredChecks.filter((key) => review[key] !== true);
  const issues = Array.isArray(review.issues) ? review.issues : [];
  const blockingCount = Array.isArray(blockingModelIssues)
    ? blockingModelIssues.length
    : blockingMql5SemanticModelIssues(issues, context).length;
  const canonicalMinimumLotPolicyOnly = issues.length > 0 &&
    issues.some((issue) => isApprovedCanonicalMinimumLotIssue(issue, context)) &&
    issues.every((issue) => isNonBlockingMql5SemanticIssue(issue, context));
  if (canonicalMinimumLotPolicyOnly) {
    const index = failedChecks.indexOf("risk_and_order_logic_correct");
    if (index >= 0) failedChecks.splice(index, 1);
  }
  const periodCurrentRuntimePolicyOnly = issues.length > 0 &&
    issues.some((issue) => isApprovedPeriodCurrentRuntimeIssue(issue, context)) &&
    issues.every((issue) => isNonBlockingMql5SemanticIssue(issue, context));
  if (periodCurrentRuntimePolicyOnly) {
    const index = failedChecks.indexOf("data_and_time_rules_correct");
    if (index >= 0) failedChecks.splice(index, 1);
  }
  const structureBreakSafetyCoexistenceOnly = issues.length > 0 &&
    issues.some((issue) => isApprovedStructureBreakSafetyCoexistenceIssue(issue)) &&
    issues.every((issue) => isNonBlockingMql5SemanticIssue(issue, context));
  if (structureBreakSafetyCoexistenceOnly) {
    const index = failedChecks.indexOf("strategy_logic_matches_intent");
    if (index >= 0) failedChecks.splice(index, 1);
  }
  const newBarTimeBoundaryOnly = issues.length > 0 &&
    issues.some((issue) => isApprovedNewBarTimeBoundaryIssue(issue)) &&
    issues.every((issue) => isNonBlockingMql5SemanticIssue(issue, context));
  if (newBarTimeBoundaryOnly) {
    for (const key of ["strategy_logic_matches_intent", "data_and_time_rules_correct"]) {
      const index = failedChecks.indexOf(key);
      if (index >= 0) failedChecks.splice(index, 1);
    }
  }
  const approvedFilterToggleOnly = issues.length > 0 &&
    issues.some((issue) => isApprovedFilterToggleBackboneIssue(issue, context)) &&
    issues.every((issue) => isNonBlockingMql5SemanticIssue(issue, context));
  if (approvedFilterToggleOnly) {
    const index = failedChecks.indexOf("strategy_logic_matches_intent");
    if (index >= 0) failedChecks.splice(index, 1);
  }
  const approvedBrokerStopOnly = issues.length > 0 &&
    issues.some((issue) => isApprovedBrokerStopExecutionIssue(issue, context)) &&
    issues.every((issue) => isNonBlockingMql5SemanticIssue(issue, context));
  if (approvedBrokerStopOnly) {
    for (const key of ["strategy_logic_matches_intent", "risk_and_order_logic_correct"]) {
      const index = failedChecks.indexOf(key);
      if (index >= 0) failedChecks.splice(index, 1);
    }
  }
  const approvedSessionContractOnly = issues.length > 0 &&
    issues.some((issue) => isApprovedServerSessionContractIssue(issue, context)) &&
    issues.every((issue) => isNonBlockingMql5SemanticIssue(issue, context));
  if (approvedSessionContractOnly) {
    const index = failedChecks.indexOf("data_and_time_rules_correct");
    if (index >= 0) failedChecks.splice(index, 1);
  }
  const approvedRuntimeProseOnly = issues.length > 0 &&
    issues.some((issue) => isApprovedRuntimeTimeframeProseIssue(issue, context)) &&
    issues.every((issue) => isNonBlockingMql5SemanticIssue(issue, context));
  if (approvedRuntimeProseOnly) {
    for (const key of ["strategy_logic_matches_intent", "data_and_time_rules_correct"]) {
      const index = failedChecks.indexOf(key);
      if (index >= 0) failedChecks.splice(index, 1);
    }
  }
  const approvedTrailingInitializationOnly = issues.length > 0 &&
    issues.some((issue) => isApprovedCompletedBarTrailingInitializationIssue(issue, context)) &&
    issues.every((issue) => isNonBlockingMql5SemanticIssue(issue, context));
  if (approvedTrailingInitializationOnly) {
    for (const key of ["strategy_logic_matches_intent", "risk_and_order_logic_correct"]) {
      const index = failedChecks.indexOf(key);
      if (index >= 0) failedChecks.splice(index, 1);
    }
  }
  const explicitlyCleanIssuesOnly = issues.length > 0 &&
    issues.every((issue) => isExplicitNoDefectReviewIssue(issue));
  if (explicitlyCleanIssuesOnly) failedChecks.length = 0;
  const onlyNonBlockingIssueObjections = review.approved !== true &&
    issues.length > 0 &&
    blockingCount === 0;
  if (review.approved !== true && !onlyNonBlockingIssueObjections) failedChecks.unshift("approved");
  return failedChecks;
}

export function isNonBlockingMql5SemanticIssue(issue, context = {}) {
  const text = semanticIssueText(issue);
  const explicitlyNoDefectVerdict = /(?:^|[.!?]\s+)no (?:behavior-changing )?(?:defect|blocker)[.!?]?\s*$/i.test(String(issue?.message || "").trim());
  const explicitlyNoFixNeeded = /\bno fix (?:is )?needed\b/i.test(text) &&
    /\b(?:correct(?:ly)?|acceptable|matches|satisf(?:y|ies))\b/i.test(text);
  const documentationOnly = /(phrasing|wording|prose|narrative|documentation|description|summary|rule summary|logic summary|comment|header|file name|filename|metadata)/i.test(text);
  const explicitlyNoBehaviorChange =
    /(no (?:functional|runtime|execution|trading) (?:behavior change|impact)|(?:no effect on|cannot (?:affect|change)) (?:(?:current|future)(?: or (?:current|future))? )?(?:runtime|execution|trading|strategy) behavior|does not (?:affect|change) (?:runtime|execution|trading|strategy) behavior|do not affect (?:runtime|execution|trading|strategy) behavior|(?:runtime|execution|trading) behavior is unaffected|not functionally broken|purely cosmetic|documentation only)/i.test(text);
  const finalOptimizationProseDrift =
    documentationOnly &&
    /(final re-?optimization|optimized parameter|selected parameter|tunable parameter|source input default|older prose|previous prose|expected result)/i.test(text) &&
    !/(structural|behavior defect|logic defect|wrong price|wrong buffer|wrong api|order behavior|risk behavior|timing behavior|trade direction)/i.test(text);
  const unusedNoBehaviorCode =
    /\b(unused|dead code|never called)\b/i.test(text) &&
    /(add(?:s)? no functionality|do(?:es)? not affect|no functional impact|no runtime impact|no trading impact)/i.test(text);
  return isExplicitNoDefectReviewIssue(issue) ||
    explicitlyNoDefectVerdict ||
    explicitlyNoFixNeeded ||
    (documentationOnly && explicitlyNoBehaviorChange) ||
    finalOptimizationProseDrift ||
    unusedNoBehaviorCode ||
    isApprovedFilterToggleBackboneIssue(issue, context) ||
    isApprovedBrokerStopExecutionIssue(issue, context) ||
    isApprovedServerSessionContractIssue(issue, context) ||
    isApprovedRuntimeTimeframeProseIssue(issue, context) ||
    isApprovedCompletedBarTrailingInitializationIssue(issue, context) ||
    isApprovedNewBarTimeBoundaryIssue(issue) ||
    isApprovedStructureBreakSafetyCoexistenceIssue(issue) ||
    isApprovedPeriodCurrentRuntimeIssue(issue, context) ||
    isApprovedCanonicalMinimumLotIssue(issue, context);
}

export function isExplicitNoDefectReviewIssue(issue) {
  const message = String(issue?.message || "").trim();
  const suggestedFix = String(issue?.suggested_fix || "").trim();
  const messageExplicitlyClean = /(?:^|[.!?]\s+)(?:this is (?:not a defect|acceptable behavior)|no (?:behavior-changing )?(?:defect|blocker)(?: (?:was )?found)?)(?:[.!?]|$)/i.test(message)
    || /\b(?:requires? no (?:code|source) change|informational only and does not require a (?:code|source) change)\b/i.test(message);
  const fixExplicitlyDeclinesChange = /\b(?:no (?:change|fix)(?: is)? (?:needed|required)|no (?:code|source) change|none required)\b/i.test(suggestedFix);
  const evidenceSaysCorrect = /\b(?:correct(?:ly)?|acceptable|matches|satisf(?:y|ies|ied)|not a defect|no defect)\b/i.test(`${message} ${suggestedFix}`);
  return messageExplicitlyClean && fixExplicitlyDeclinesChange && evidenceSaysCorrect;
}

export function isApprovedServerSessionContractIssue(issue, context = {}) {
  const code = String(issue?.code || "").toUpperCase();
  if (!["SESSION_FILTER_TIMING_MISMATCH", "SESSION_WINDOW_OVERLAP", "SESSION_OVERLAP_AMBIGUITY", "SESSION_OVERLAP_REDUNDANT", "SESSION_FILTER_END_MINUTE"].includes(code)) return false;
  const text = semanticIssueText(issue);
  const source = String(context?.source || "");
  const filtersText = JSON.stringify(Array.isArray(context?.filters) ? context.filters : []);
  const passesFilters = extractMql5Functions(source).get("PassesFilters")?.source || "";
  const declaredServerHours = /server(?: time)? hour/i.test(filtersText);
  const usesServerTime = /\b(?:TimeTradeServer|CurrentServerMinutes)\s*\(/i.test(source);
  if (!declaredServerHours || !usesServerTime) return false;

  if (code === "SESSION_FILTER_TIMING_MISMATCH") {
    return /(?:London|New York|session)[\s\S]{0,180}(?:convert|timezone|time zone|offset|local time|UTC)/i.test(text);
  }

  if (code === "SESSION_FILTER_END_MINUTE") {
    const declaredEnd = filtersText.match(/hour\s*<=\s*(\d{1,2})/i)?.[1];
    const exclusiveEndHour = declaredEnd === undefined ? null : (Number(declaredEnd) + 1) % 24;
    const fullHourImplementation = exclusiveEndHour !== null && new RegExp(`IsServerTimeInWindow\\s*\\([^;)]*,\\s*0\\s*,\\s*${exclusiveEndHour}\\s*,\\s*0\\s*\\)`, "i").test(passesFilters);
    const canonicalWindow = extractMql5Functions(source).get("IsServerTimeInWindow")?.source || "";
    const halfOpenImplementation = /currentMinutes\s*>=\s*startMinutes\s*&&\s*currentMinutes\s*<\s*endMinutes/i.test(canonicalWindow) &&
      /currentMinutes\s*>=\s*startMinutes\s*\|\|\s*currentMinutes\s*<\s*endMinutes/i.test(canonicalWindow);
    const confirmsReasonableFullHour = /(?:reasonable interpretation|not a defect|through the \d{1,2}(?:st|nd|rd|th) hour|include the full \d{1,2}:00-\d{1,2}:59 hour|exclusive end)/i.test(text);
    return Boolean(fullHourImplementation) && halfOpenImplementation && confirmsReasonableFullHour;
  }

  const declaredOrUnion = /\breturn\s+[A-Za-z_]\w*\s*\|\|\s*[A-Za-z_]\w*\s*;/i.test(passesFilters);
  const confirmsNoBehaviorDefect = /(?:matches? (?:the )?declared|handles? this correctly|does not (?:change|affect)|not a defect|cosmetic|may be intended|intentional union)/i.test(text);
  return declaredOrUnion && confirmsNoBehaviorDefect;
}

export function isApprovedCompletedBarTrailingInitializationIssue(issue, context = {}) {
  const code = String(issue?.code || "").toUpperCase();
  if (!["EXIT_MODE_MISMATCH", "TRAILING_STOP_INITIAL_REFERENCE"].includes(code)) return false;
  if (String(context?.primary_exit_mode || "").toLowerCase() !== "completed_bar_trailing") return false;
  const text = semanticIssueText(issue);
  const objectsOnlyToProtectiveInitialization = /initial stop[\s\S]{0,180}(?:percent|percentage)[\s\S]{0,240}(?:entry[- ]bar|first completed bar)|(?:entry[- ]bar|first completed bar)[\s\S]{0,180}initial stop[\s\S]{0,100}(?:percent|percentage)/i.test(text);
  const confirmsTrailingImplementation = /(?:correct(?:ly)? for subsequent bars|implementation does trail|primary exit is implemented as a completed-bar trailing stop|trailing stop uses iLow\/iHigh of shift 1)/i.test(text);
  if (!objectsOnlyToProtectiveInitialization || !confirmsTrailingImplementation) return false;

  const source = String(context?.source || "");
  const trailingSource = extractMql5Functions(source).get("UpdateTrailingStop")?.source || "";
  const rulesText = JSON.stringify(context?.backbone_rules || context?.alpha_signature?.primary_exit || {});
  const exactBuy = extractMql5Functions(source).get("ExecuteBuyMarket")?.source || "";
  const exactSell = extractMql5Functions(source).get("ExecuteSellMarket")?.source || "";
  const canonicalBuy = loadMql5PrimitiveRegistry().functions_by_name.get("ExecuteBuyMarket")?.source || "";
  const canonicalSell = loadMql5PrimitiveRegistry().functions_by_name.get("ExecuteSellMarket")?.source || "";
  const canonicalProtectiveStops = normalizeMql5FunctionSource(exactBuy) === normalizeMql5FunctionSource(canonicalBuy) &&
    normalizeMql5FunctionSource(exactSell) === normalizeMql5FunctionSource(canonicalSell);
  const completedBarTrail = /\bi(?:Low|High)\s*\(\s*_Symbol\s*,\s*PERIOD_CURRENT\s*,\s*1\s*\)/i.test(trailingSource) &&
    /\b(?:trade\s*\.\s*)?PositionModify\s*\(/i.test(trailingSource) &&
    /\bUpdateTrailingStop\s*\(\s*\)\s*;/i.test(source);
  const declaredImprovingCompletedBarTrail = /most recent completed|recent completed|if (?:that level )?(?:is )?better|if it improves/i.test(rulesText);
  const reportsMaterialTrailDefect = /(?:UpdateTrailingStop|PositionModify)[^.]{0,120}(?:never called|unreachable|wrong side|shift 0|current bar|fails?\b)/i.test(text);
  return canonicalProtectiveStops && completedBarTrail && declaredImprovingCompletedBarTrail && !reportsMaterialTrailDefect;
}

export function isApprovedRuntimeTimeframeProseIssue(issue, context = {}) {
  if (String(issue?.code || "").toUpperCase() !== "HOLDING_BARS_DESCRIPTION_MISMATCH") return false;
  const source = String(context?.source || "");
  const intendedTimeframe = String(context?.intended_timeframe || "").toUpperCase();
  const tunablesText = JSON.stringify(context?.backbone_tunables || {}).toUpperCase();
  const concreteTimeframe = /\bPERIOD_(?:M1|M2|M3|M4|M5|M6|M10|M12|M15|M20|M30|H1|H2|H3|H4|H6|H8|H12|D1|W1|MN1)\b/i;
  return Boolean(intendedTimeframe) &&
    tunablesText.includes(intendedTimeframe) &&
    /\bPERIOD_CURRENT\b/.test(source) &&
    !concreteTimeframe.test(source);
}

export function isApprovedFilterToggleBackboneIssue(issue, context = {}) {
  if (!/^FILTERS?_CONTRACT_VIOLATION$/i.test(String(issue?.code || ""))) return false;
  const text = semanticIssueText(issue);
  const objectsOnlyToExpectedFilterRemoval =
    /disabl\w* (?:the )?(?:declared )?(?:entry )?filters?[\s\S]{0,120}(?:remov|disabl)[\s\S]{0,100}(?:session|entry)[- ]?(?:restriction|filter)[\s\S]{0,120}(?:backbone|violat)/i.test(text) ||
    /UseFilters\s*=\s*false[\s\S]{0,160}(?:remov|disabl)[\s\S]{0,100}(?:session|entry)[- ]?(?:restriction|filter)[\s\S]{0,120}(?:backbone|violat)/i.test(text);
  if (!objectsOnlyToExpectedFilterRemoval) return false;

  const manifestInputs = Array.isArray(context?.parameter_manifest?.filter_evaluation_inputs)
    ? context.parameter_manifest.filter_evaluation_inputs.map((value) => String(value))
    : [];
  const declaredFilters = Array.isArray(context?.filters) ? context.filters.filter(Boolean) : [];
  const source = String(context?.source || "");
  const passesFilters = extractMql5Functions(source).get("PassesFilters")?.source || "";
  return declaredFilters.length > 0 &&
    manifestInputs.includes("UseFilters") &&
    /\binput\s+bool\s+UseFilters\s*=\s*true\s*;/i.test(source) &&
    /\bif\s*\(\s*!\s*UseFilters\s*\)\s*(?:\{\s*)?return\s+true\s*;/i.test(passesFilters);
}

export function isApprovedBrokerStopExecutionIssue(issue, context = {}) {
  if (String(issue?.code || "").toUpperCase() !== "EXIT_MODE_MISMATCH") return false;
  const text = semanticIssueText(issue);
  const deniesBrokerStopExecution =
    /(?:only\s+)?(?:modif(?:y|ies|ied)|moves?|trails?)[^.]{0,120}(?:\bSL\b|stop[- ]loss|stop)[^.]{0,180}(?:never|does not|no (?:explicit )?)[^.]{0,100}(?:exit|close|trigger)/i.test(text);
  if (!deniesBrokerStopExecution) return false;

  const source = String(context?.source || "");
  const trailingSource = extractMql5Functions(source).get("UpdateTrailingStop")?.source || "";
  const trailingIsCalled = /\bUpdateTrailingStop\s*\(\s*\)\s*;/i.test(source);
  const modifiesBrokerStop = /\b(?:trade\s*\.\s*)?PositionModify\s*\(/i.test(trailingSource);
  const reportsMaterialStopDefect =
    /(?:UpdateTrailingStop|PositionModify)[^.]{0,120}(?:never called|unreachable|invalid (?:price|level)|wrong side|fails?\b)/i.test(text);
  return trailingIsCalled && modifiesBrokerStop && !reportsMaterialStopDefect;
}

export function isApprovedNewBarTimeBoundaryIssue(issue) {
  if (String(issue?.code || "").toUpperCase() !== "EXIT_MODE_MISMATCH") return false;
  const text = semanticIssueText(issue);
  const objectsToNewBarBoundary = /(?:first )?new[- ]bar tick[^.]{0,120}(?:rather than|instead of|not (?:on|at)|violat|mismatch)|(?:time[- ]boundary|clock boundary)[^.]{0,160}(?:gated|behind|after) IsNewBar|Move exit evaluation outside IsNewBar/i.test(text);
  const objectsToBarCountBoundary = /(?:declared|primary exit mode)[^.]{0,80}time[-_ ]boundary[^.]{0,180}(?:bar[- ]count boundary|after \w* ?bars|ExitAfterBars)[^.]{0,120}(?:not (?:a )?(?:pure )?time boundary|mismatch|update metadata)/i.test(text);
  const confirmsTimeBoundary = /(?:time[- ]boundary|clock boundary|after \d{1,2}:\d{2}|server time|session)/i.test(text);
  const reportsDifferentExitMode = /(?:actual|implemented|implementation|primary) exit[^.]{0,100}(?:structure[- ]break|signal reversal|opposite signal|stop[- ]loss only|no (?:time|clock|session) boundary)/i.test(text);
  return (objectsToNewBarBoundary || objectsToBarCountBoundary) && confirmsTimeBoundary && !reportsDifferentExitMode;
}

export function isApprovedStructureBreakSafetyCoexistenceIssue(issue) {
  if (String(issue?.code || "").toUpperCase() !== "EXIT_MODE_MISMATCH") return false;
  const text = semanticIssueText(issue);
  const confirmsStructureBreakExit = /(?:implementation (?:only )?(?:closes|exits) on (?:the )?(?:opposite )?structure[- ]break|structure[- ]break exit (?:is )?(?:present|implemented))/i.test(text);
  const objectsOnlyToSeparateSafety = /(?:separate|additional|also|coexist\w*)[\s\S]{0,100}(?:safety|daily|scheduled|session|weekend)[- ]?(?:end )?flatten|(?:safety|daily|scheduled|session|weekend)[- ]?(?:end )?flatten[\s\S]{0,100}(?:separate|additional|also|coexist\w*)/i.test(text);
  const deniesStructureBreakExit = /structure[- ]break exit[\s\S]{0,40}(?:absent|missing|not implemented|incorrect|wrong)|(?:no|without) structure[- ]break exit/i.test(text);
  return confirmsStructureBreakExit && objectsOnlyToSeparateSafety && !deniesStructureBreakExit;
}

export function isApprovedPeriodCurrentRuntimeIssue(issue, context = {}) {
  const text = semanticIssueText(issue);
  // PERIOD_CURRENT in a finding is not evidence that the finding objects to
  // runtime timeframe selection. Calendar anchors and index errors also use it.
  if (/(?:\bPERIOD_D1\b|\b(?:prior|previous|completed|current|server|calendar)\s+(?:calendar\s+|server\s+)?day\b|\bdaily\s+(?:bar|range)\b|\bmidnight\b|\biBarShift\b)/i.test(text)) return false;
  const objectsToPeriodCurrent = /\bPERIOD_CURRENT\b/i.test(text) &&
    /(timeframe|period)/i.test(text) &&
    /(mismatch|instead of|declared|intended|different chart|hardcod)/i.test(text);
  if (!objectsToPeriodCurrent) return false;
  const source = String(context?.source || "");
  const concreteTimeframe = /\bPERIOD_(?:M1|M2|M3|M4|M5|M6|M10|M12|M15|M20|M30|H1|H2|H3|H4|H6|H8|H12|D1|W1|MN1)\b/i;
  const requestsHardcodedTimeframe = concreteTimeframe.test(String(issue?.suggested_fix || ""));
  return requestsHardcodedTimeframe && /\bPERIOD_CURRENT\b/.test(source) && !concreteTimeframe.test(source);
}

export function isApprovedCanonicalMinimumLotIssue(issue, context = {}) {
  const text = semanticIssueText(issue);
  const identifiesMinimumLotFloor = /(minimum|min)[-_\s]?lot|volume[_\s]?min|MathMax\s*\(\s*lots|lot[_\s]?(?:floor|clamp)/i.test(text) &&
    /(risk|exceed|override|clamp|floor|minimum|min[-_\s]?lot|volume[_\s]?min)/i.test(text);
  if (!identifiesMinimumLotFloor) return false;
  const canonicalRange = exactCanonicalRiskSizerLineRange(context?.source);
  if (!canonicalRange) return false;
  const issueLine = Number(issue?.line);
  return !Number.isFinite(issueLine) || issueLine <= 0 ||
    (issueLine >= canonicalRange.start && issueLine <= canonicalRange.end);
}

function exactCanonicalRiskSizerLineRange(source) {
  const text = String(source || "");
  if (!text) return null;
  const actual = extractMql5Functions(text).get("CalculateLotsByRisk")?.source || "";
  const canonical = loadMql5PrimitiveRegistry().functions_by_name.get("CalculateLotsByRisk")?.source || "";
  const exact = Boolean(actual) && Boolean(canonical) &&
    normalizeMql5FunctionSource(actual) === normalizeMql5FunctionSource(canonical) &&
    /lots\s*=\s*MathMax\s*\(\s*lots\s*,\s*minLot\s*\)\s*;/i.test(actual);
  if (!exact) return null;
  const startIndex = text.indexOf(actual);
  if (startIndex < 0) return null;
  const start = text.slice(0, startIndex).split(/\r?\n/).length;
  return { start, end: start + actual.split(/\r?\n/).length - 1 };
}

function semanticIssueText(issue) {
  return `${issue?.code || ""} ${issue?.message || ""} ${issue?.suggested_fix || ""}`;
}
