import { validateMql5ApiSemantics } from "../../services/mql5_validation/mql5_semantic_validator.mjs";
import assert from "node:assert/strict";

// Production repair output must not trigger another paid repair for an int
// cast, or for the second series read following the same early-exit guard.
for (const shift of ["(int)MathMax(1, shift)", "int(MathMax(1, shift))", "(int)MathMax(1, shift) + 1"]) {
  assert.equal(validateMql5ApiSemantics(`double Read(int shift) { return iClose(_Symbol, PERIOD_CURRENT, ${shift}); }`).ok, true, shift);
}
for (const shift of ["(int)MathMax(0, shift)", "(int)shift", "(int)MathMax(1, wideShift)", "(int)4294967296", "(short)MathMax(1, shift)"]) {
  assert.equal(validateMql5ApiSemantics(`double Read(int shift, long wideShift) { return iClose(_Symbol, PERIOD_CURRENT, ${shift}); }`).ok, false, shift);
}
const guardedReads = `
double Read(int shift) {
  if(shift < 1) return 0.0;
  double high = iHigh(_Symbol, PERIOD_CURRENT, shift);
  double low = iLow(_Symbol, PERIOD_CURRENT, shift);
  return iClose(_Symbol, PERIOD_CURRENT, shift) + high - low;
}`;
assert.equal(validateMql5ApiSemantics(guardedReads).ok, true);
for (const unsafe of [
  guardedReads.replace("double low", "shift = 0; double low"),
  guardedReads.replace("double low", "Mutate(shift); double low"),
  guardedReads.replace("iHigh(_Symbol, PERIOD_CURRENT, shift)", "iHigh(_Symbol, shift = 0, 1)"),
  guardedReads.replace("if(shift < 1)", "if(ready) if(shift < 1)"),
  guardedReads.replace("if(shift < 1) return 0.0;", "if(ready) { if(shift < 1) return 0.0; }")
]) assert.equal(validateMql5ApiSemantics(unsafe).ok, false);
assert.equal(validateMql5ApiSemantics(`void Read(int shift) { if(shift < 1) return; double high = iHigh(_Symbol, PERIOD_CURRENT, shift); double low = iLow(_Symbol, PERIOD_CURRENT, shift); }`).ok, true);

const incorrect = `
const int BandsPeriod = 20;
const double BandsDeviation = 2.0;
int handleBB;
int OnInit() {
  handleBB = iBands(_Symbol, PERIOD_CURRENT, BandsPeriod, BandsDeviation, 0, PRICE_CLOSE);
  return INIT_SUCCEEDED;
}
`;

const correct = `
const int BandsPeriod = 20;
const double BandsDeviation = 2.0;
int handleBB;
int OnInit() {
  handleBB = iBands(_Symbol, PERIOD_CURRENT, BandsPeriod, 0, BandsDeviation, PRICE_CLOSE);
  return INIT_SUCCEEDED;
}
`;

const badResult = validateMql5ApiSemantics(incorrect);
const goodResult = validateMql5ApiSemantics(correct);
const tradeSelectionResult = validateMql5ApiSemantics(`
void DeleteStrategyOrders() {
  for(int i = OrdersTotal() - 1; i >= 0; --i) {
    ulong ticket = OrderGetTicket(i);
    if(ticket == 0) continue;
    string symbol = OrderGetString(ORDER_SYMBOL);
  }
}
`);
const dealPropertyResult = validateMql5ApiSemantics(`
void OnTradeTransaction(const MqlTradeTransaction &trans,
                        const MqlTradeRequest &request,
                        const MqlTradeResult &result) {
  long magic = HistoryDealGetInteger(trans.deal, DEAL_MAGIC);
  long entry = HistoryDealGetInteger(trans.deal, DEAL_ENTRY);
  string comment = HistoryDealGetString(trans.deal, DEAL_COMMENT);
}
`);
const historyOrderPropertyResult = validateMql5ApiSemantics(`
void OnTradeTransaction(const MqlTradeTransaction &trans,
                        const MqlTradeRequest &request,
                        const MqlTradeResult &result) {
  if(trans.type == TRADE_TRANSACTION_DEAL_ADD) {
    long magic = HistoryOrderGetInteger(trans.order, ORDER_MAGIC);
    string comment = HistoryOrderGetString(trans.order, ORDER_COMMENT);
  }
}
`);
const badTransactionTypeResult = validateMql5ApiSemantics(`
void OnTradeTransaction(const MqlTradeTransaction &trans,
                        const MqlTradeRequest &request,
                        const MqlTradeResult &result) {
  if(trans.type == TRADE_TRANSACTION_ORDER_FILLED) {}
}
`);
const mql4StyleAtrResult = validateMql5ApiSemantics(`
double CurrentAtr() {
  return iATR(_Symbol, PERIOD_CURRENT, 14, 1);
}
`);
const mql4StyleTimeResult = validateMql5ApiSemantics(`
int CurrentHour() {
  return TimeHour(TimeTradeServer());
}
`);
const unsupportedRocResult = validateMql5ApiSemantics(`
double CurrentRoc() {
  return iROC(_Symbol, PERIOD_CURRENT, 12, PRICE_CLOSE, 1);
}
`);
const customRocResult = validateMql5ApiSemantics(`
double iROC() {
  double current = iClose(_Symbol, PERIOD_CURRENT, 1);
  double previous = iClose(_Symbol, PERIOD_CURRENT, 13);
  return previous == 0.0 ? 0.0 : 100.0 * (current - previous) / previous;
}
double CurrentRoc() {
  return iROC();
}
`);
const unsupportedVwapResult = validateMql5ApiSemantics(`
int handleVwap;
int OnInit() {
  handleVwap = iVWAP(_Symbol, PERIOD_CURRENT, PRICE_TYPICAL, VOLUME_TICK);
  return INIT_SUCCEEDED;
}
`);
const customVwapResult = validateMql5ApiSemantics(`
double iVWAP() {
  return iClose(_Symbol, PERIOD_CURRENT, 1);
}
double CurrentVwap() {
  return iVWAP();
}
`);
const currentCloseResult = validateMql5ApiSemantics(`
double SignalClose() {
  return iClose(_Symbol, PERIOD_CURRENT, 0);
}
`);
const completedCloseResult = validateMql5ApiSemantics(`
const int LatestCompletedShift = 1;
double SignalClose() {
  return iClose(_Symbol, PERIOD_CURRENT, LatestCompletedShift);
}
`);
const hiddenCurrentCloseResult = validateMql5ApiSemantics(`
const int CurrentShift = 0;
double SignalClose() {
  return iClose(_Symbol, PERIOD_CURRENT, CurrentShift);
}
`);
const unresolvedCloseResult = validateMql5ApiSemantics(`
double SignalClose(int shift) {
  return iClose(_Symbol, PERIOD_CURRENT, shift);
}
`);
const shadowedUnresolvedCloseResult = validateMql5ApiSemantics(`
int shift = 1;
double SignalClose(int shift) {
  return iClose(_Symbol, PERIOD_CURRENT, shift);
}
`);
const currentBufferResult = validateMql5ApiSemantics(`
double SignalValue() {
  double values[1];
  CopyBuffer(handleRsi, 0, 0, 1, values);
  return values[0];
}
`);
const completedBufferResult = validateMql5ApiSemantics(`
double SignalValue() {
  double values[1];
  CopyBuffer(handleRsi, 0, 1, 1, values);
  return values[0];
}
`);
const completedHelperResult = validateMql5ApiSemantics(`
double ReadIndicatorValue(int handle, int bufferIndex, int shift) {
  double values[1];
  CopyBuffer(handle, bufferIndex, shift, 1, values);
  return values[0];
}
double SignalValue() {
  return ReadIndicatorValue(handleRsi, 0, 1);
}
`);
const currentHelperResult = validateMql5ApiSemantics(`
double ReadIndicatorValue(int handle, int bufferIndex, int shift) {
  double values[1];
  CopyBuffer(handle, bufferIndex, shift, 1, values);
  return values[0];
}
double SignalValue() {
  return ReadIndicatorValue(handleRsi, 0, 0);
}
`);
const newBarCurrentTimeResult = validateMql5ApiSemantics(`
bool IsNewBar() {
  datetime currentBarTime = iTime(_Symbol, PERIOD_CURRENT, 0);
  return currentBarTime > 0;
}
`);
const nonCanonicalCurrentTimeResult = validateMql5ApiSemantics(`
datetime SignalTime() {
  return iTime(_Symbol, PERIOD_CURRENT, 0);
}
`);
const datetimeCopyResult = validateMql5ApiSemantics(`
void HistoricalIndicatorValues() {
  datetime startTime = D'2020.01.01';
  double values[];
  CopyBuffer(handleRsi, 0, startTime, 2, values);
}
`);
const implicitCurrentHighestResult = validateMql5ApiSemantics(`
int RangeHighShift() {
  return iHighest(_Symbol, PERIOD_CURRENT, MODE_HIGH, 20);
}
`);
const completedHighestResult = validateMql5ApiSemantics(`
int RangeHighShift() {
  return iHighest(_Symbol, PERIOD_CURRENT, MODE_HIGH, 20, 1);
}
`);
const completedLoopResult = validateMql5ApiSemantics(`
double CompletedMomentum(int lookback) {
  double total = 0.0;
  for(int i = 0; i < lookback; i++) {
    total += iClose(_Symbol, PERIOD_CURRENT, i + 1);
  }
  for(int shift = 1; shift <= lookback; shift++) {
    total += iOpen(_Symbol, PERIOD_CURRENT, shift);
  }
  return total;
}
`);
// Session anchors returned by iBarShift are valid only behind an early-exit
// guard. datetime destinations must not hide that guard from the validator.
for (const declaration of ["datetime", "const datetime"]) {
  const guardedAnchor = `datetime SessionAnchor(datetime sessionStart) {
    int anchorShift = iBarShift(_Symbol, PERIOD_CURRENT, sessionStart, false);
    if(anchorShift < 1) return 0;
    ${declaration} anchorTime = iTime(_Symbol, PERIOD_CURRENT, anchorShift);
    return anchorTime;
  }`;
  const guardedResult = validateMql5ApiSemantics(guardedAnchor);
  if (!guardedResult.ok) throw new Error(`Guarded datetime anchor rejected: ${JSON.stringify(guardedResult.errors)}`);
  for (const replacement of [
    "if(anchorShift < 0) return 0;",
    "if(anchorShift < 1) return 0; anchorShift = 0;",
    "if(false) { if(anchorShift < 1) return 0; }",
    "if(false) if(anchorShift < 1) return 0;",
    "// if(anchorShift < 1) return 0;"
  ]) {
    const unsafe = validateMql5ApiSemantics(guardedAnchor.replace("if(anchorShift < 1) return 0;", replacement));
    if (!unsafe.errors.some(item => item.code === "completed_bar_source_required")) throw new Error(`Unsafe anchor accepted: ${replacement}`);
  }
}
const currentLoopResult = validateMql5ApiSemantics(`
double CurrentMomentum(int lookback) {
  double total = 0.0;
  for(int i = 0; i < lookback; i++) {
    total += iClose(_Symbol, PERIOD_CURRENT, i);
  }
  return total;
}
`);
const completedDynamicRangeResult = validateMql5ApiSemantics(`
double CompletedRangeHigh() {
  return iHigh(_Symbol, PERIOD_CURRENT, iHighest(_Symbol, PERIOD_CURRENT, MODE_HIGH, 20, 1));
}
`);
const boundedDynamicShiftResult = validateMql5ApiSemantics(`
double BoundedClose(int requestedShift) {
  return iClose(_Symbol, PERIOD_CURRENT, MathMax(1, 1 + requestedShift));
}
`);
const commentOnlyCurrentBarResult = validateMql5ApiSemantics(`
// iClose(_Symbol, PERIOD_CURRENT, 0) is documented here but not executed.
double SignalClose() {
  return iClose(_Symbol, PERIOD_CURRENT, 1);
}
`);
const invalidDateTimeMemberResult = validateMql5ApiSemantics(`
datetime ServerDay() {
  MqlDateTime parts;
  TimeToStruct(TimeTradeServer(), parts);
  return parts.date;
}
`);
const invalidDateTimeReferenceMemberResult = validateMql5ApiSemantics(`
datetime ServerDay(MqlDateTime &parts) {
  return parts.date;
}
`);
const validDateTimeMembersResult = validateMql5ApiSemantics(`
int ServerDateParts() {
  MqlDateTime parts;
  TimeToStruct(TimeTradeServer(), parts);
  return parts.year + parts.mon + parts.day + parts.hour + parts.min + parts.sec + parts.day_of_week + parts.day_of_year;
}
`);
const ignoredDateTimeMemberResult = validateMql5ApiSemantics(`
// MqlDateTime ignored; ignored.date must not be inspected.
string note = "parts.date";
void OnTick() {}
`);
const extraClosingBraceResult = validateMql5ApiSemantics("void OnTick() {}\n}");
const missingClosingBraceResult = validateMql5ApiSemantics("void OnTick() {\n  if(true) {}\n");
const ignoredBraceResult = validateMql5ApiSemantics(`
// }
string brace = "{";
void OnTick() { /* } */ }
`);
const positionalCopyApis = ["CopyOpen", "CopyHigh", "CopyLow", "CopyClose", "CopyRates", "CopyTime"];
const positionalCopyResults = positionalCopyApis.map((api) => validateMql5ApiSemantics(`
void SignalValues() {
  double values[];
  ${api}(_Symbol, PERIOD_CURRENT, 0, 2, values);
}
`));

if (badResult.ok) throw new Error("Incorrect iBands parameter order must fail semantic validation.");
if (!badResult.errors.some((item) => item.code === "api_parameter_order_mismatch")) {
  throw new Error(`Expected API parameter-order finding: ${JSON.stringify(badResult, null, 2)}`);
}
if (badResult.errors[0]?.documentation_url !== "https://www.mql5.com/en/docs/indicators/ibands") {
  throw new Error("Semantic finding must carry official MQL5 documentation evidence.");
}
if (!goodResult.ok) throw new Error(`Correct iBands parameter order should pass: ${JSON.stringify(goodResult, null, 2)}`);
const orderTicketEvidence = tradeSelectionResult.documentation_evidence.find((item) => item.api === "OrderGetTicket");
if (!tradeSelectionResult.ok || !orderTicketEvidence?.notes?.includes("automatically selects")) {
  throw new Error(`Trade-selection semantics must include official OrderGetTicket behavior: ${JSON.stringify(tradeSelectionResult, null, 2)}`);
}
if (!dealPropertyResult.ok) {
  throw new Error(`HistoryDeal property enums must not be confused with deal tickets: ${JSON.stringify(dealPropertyResult, null, 2)}`);
}
if (!historyOrderPropertyResult.ok) {
  throw new Error(`HistoryOrder property getters must accept ticket-first MQL5 signatures: ${JSON.stringify(historyOrderPropertyResult, null, 2)}`);
}
if (!badTransactionTypeResult.errors.some((item) => item.code === "unsupported_trade_transaction_type")) {
  throw new Error(`Unsupported transaction enum must be flagged before compile repair: ${JSON.stringify(badTransactionTypeResult, null, 2)}`);
}
if (!mql4StyleAtrResult.errors.some((item) => item.code === "api_argument_count")) {
  throw new Error(`MQL4-style shifted iATR calls must be flagged before MetaEditor compile: ${JSON.stringify(mql4StyleAtrResult, null, 2)}`);
}
if (!mql4StyleTimeResult.errors.some((item) => item.code === "mql4_time_component_helper")) {
  throw new Error(`MQL4-style TimeHour calls must be flagged before MetaEditor compile: ${JSON.stringify(mql4StyleTimeResult, null, 2)}`);
}
if (!unsupportedRocResult.errors.some((item) => item.code === "unsupported_indicator_identifier")) {
  throw new Error(`Undefined iROC calls must be flagged before MetaEditor compile: ${JSON.stringify(unsupportedRocResult, null, 2)}`);
}
if (!customRocResult.ok) {
  throw new Error(`A locally implemented iROC helper must remain valid: ${JSON.stringify(customRocResult, null, 2)}`);
}
if (!unsupportedVwapResult.errors.some((item) => item.code === "unsupported_indicator_identifier")) {
  throw new Error(`Undefined iVWAP calls must be flagged before MetaEditor compile: ${JSON.stringify(unsupportedVwapResult, null, 2)}`);
}
for (const unsupportedCall of [
  "int handle = iEMA(_Symbol, PERIOD_CURRENT, 20, 0, PRICE_CLOSE);",
  "int handle = iDonchian(_Symbol, PERIOD_CURRENT, 20);"
]) {
  const result = validateMql5ApiSemantics(unsupportedCall);
  if (!result.errors.some((item) => item.code === "unsupported_indicator_identifier")) {
    throw new Error(`Unsupported indicator constructor must be flagged before MetaEditor compile: ${unsupportedCall}`);
  }
}
const unsupportedPositionType = validateMql5ApiSemantics("ENUM_POSITION_TYPE type = POSITION_TYPE_NONE;");
if (!unsupportedPositionType.errors.some((item) => item.code === "unsupported_position_type")) {
  throw new Error("POSITION_TYPE_NONE must be flagged before MetaEditor compile.");
}
if (!customVwapResult.ok) {
  throw new Error(`A locally implemented iVWAP helper must remain valid: ${JSON.stringify(customVwapResult, null, 2)}`);
}
if (!currentCloseResult.errors.some((item) => item.code === "completed_bar_source_required")) {
  throw new Error(`Current-bar iClose must be rejected: ${JSON.stringify(currentCloseResult, null, 2)}`);
}
if (!completedCloseResult.ok) {
  throw new Error(`A const shift resolving to the latest completed bar must pass: ${JSON.stringify(completedCloseResult, null, 2)}`);
}
if (!hiddenCurrentCloseResult.errors.some((item) => item.code === "completed_bar_source_required")
  || !unresolvedCloseResult.errors.some((item) => item.code === "completed_bar_source_required")
  || !shadowedUnresolvedCloseResult.errors.some((item) => item.code === "completed_bar_source_required")) {
  throw new Error(`Const-zero and unresolvable source shifts must fail: ${JSON.stringify({ hiddenCurrentCloseResult, unresolvedCloseResult, shadowedUnresolvedCloseResult }, null, 2)}`);
}
if (!currentBufferResult.errors.some((item) => item.code === "completed_bar_source_required")) {
  throw new Error(`Current-bar CopyBuffer must be rejected independently of values[0]: ${JSON.stringify(currentBufferResult, null, 2)}`);
}
if (!completedBufferResult.ok) {
  throw new Error(`CopyBuffer source shift 1 with destination values[0] must pass: ${JSON.stringify(completedBufferResult, null, 2)}`);
}
if (!completedHelperResult.ok || !currentHelperResult.errors.some((item) => item.code === "completed_bar_source_required")) {
  throw new Error(`ReadIndicatorValue calls must enforce the completed-bar shift at the call site: ${JSON.stringify({ completedHelperResult, currentHelperResult }, null, 2)}`);
}
if (!newBarCurrentTimeResult.ok || !nonCanonicalCurrentTimeResult.errors.some((item) => item.code === "completed_bar_source_required")) {
  throw new Error(`Only canonical IsNewBar may read iTime shift 0: ${JSON.stringify({ newBarCurrentTimeResult, nonCanonicalCurrentTimeResult }, null, 2)}`);
}
if (!datetimeCopyResult.ok) {
  throw new Error(`Datetime CopyBuffer overloads must not be treated as positional shifts: ${JSON.stringify(datetimeCopyResult, null, 2)}`);
}
if (!implicitCurrentHighestResult.errors.some((item) => item.code === "completed_bar_source_required") || !completedHighestResult.ok) {
  throw new Error(`iHighest must start at completed-bar offset 1 or later: ${JSON.stringify({ implicitCurrentHighestResult, completedHighestResult }, null, 2)}`);
}
if (!completedLoopResult.ok || !currentLoopResult.errors.some((item) => item.code === "completed_bar_source_required")) {
  throw new Error(`Loop-derived shifts must pass only when their lower bound selects a completed bar: ${JSON.stringify({ completedLoopResult, currentLoopResult }, null, 2)}`);
}
if (!completedDynamicRangeResult.ok) {
  throw new Error(`A completed-range iHighest result must be valid as a series selector: ${JSON.stringify(completedDynamicRangeResult, null, 2)}`);
}
if (!boundedDynamicShiftResult.ok) {
  throw new Error(`A MathMax-bounded dynamic shift must pass completed-bar validation: ${JSON.stringify(boundedDynamicShiftResult, null, 2)}`);
}
if (!commentOnlyCurrentBarResult.ok) {
  throw new Error(`Current-bar examples in comments must not trigger source validation: ${JSON.stringify(commentOnlyCurrentBarResult, null, 2)}`);
}
if (!invalidDateTimeMemberResult.errors.some((item) => item.code === "invalid_mqldatetime_member" && item.member === "date")) {
  throw new Error(`Invalid MqlDateTime members must fail before compile: ${JSON.stringify(invalidDateTimeMemberResult, null, 2)}`);
}
if (!invalidDateTimeReferenceMemberResult.errors.some((item) => item.code === "invalid_mqldatetime_member" && item.member === "date")) {
  throw new Error(`Invalid referenced MqlDateTime members must fail before compile: ${JSON.stringify(invalidDateTimeReferenceMemberResult, null, 2)}`);
}
if (!validDateTimeMembersResult.ok || !ignoredDateTimeMemberResult.ok) {
  throw new Error(`Valid or non-code MqlDateTime member text must pass: ${JSON.stringify({ validDateTimeMembersResult, ignoredDateTimeMemberResult }, null, 2)}`);
}
if (!extraClosingBraceResult.errors.some((item) => item.code === "unbalanced_closing_brace")) {
  throw new Error(`An unmatched closing brace must fail before compile: ${JSON.stringify(extraClosingBraceResult, null, 2)}`);
}
if (!missingClosingBraceResult.errors.some((item) => item.code === "unclosed_opening_brace")) {
  throw new Error(`An unmatched opening brace must fail before compile: ${JSON.stringify(missingClosingBraceResult, null, 2)}`);
}
if (!ignoredBraceResult.ok) {
  throw new Error(`Braces in comments and strings must not affect structure validation: ${JSON.stringify(ignoredBraceResult, null, 2)}`);
}
if (positionalCopyResults.some((result) => !result.errors.some((item) => item.code === "completed_bar_source_required"))) {
  throw new Error(`All positional Copy* APIs must reject source position zero: ${JSON.stringify(positionalCopyResults, null, 2)}`);
}

console.log(JSON.stringify({
  ok: true,
  incorrect_finding_codes: badResult.errors.map((item) => item.code),
  correct_api_names: goodResult.api_names,
  trade_selection_documented: true,
  history_deal_property_ids_valid: true,
  history_order_property_ids_valid: true,
  mql4_style_iatr_flagged_precompile: true,
  mql4_style_timehour_flagged_precompile: true,
  undefined_iroc_flagged_precompile: true,
  custom_iroc_helper_allowed: true,
  undefined_ivwap_flagged_precompile: true,
  custom_ivwap_helper_allowed: true,
  unsupported_transaction_type_flagged: true,
  current_bar_series_reads_rejected: true,
  destination_array_zero_allowed: true,
  canonical_new_bar_shift_zero_allowed: true,
  datetime_copy_overload_preserved: true,
  const_and_unresolved_shifts_checked: true,
  loop_and_range_shifts_checked: true,
  comments_ignored: true,
  mqldatetime_members_checked: true,
  source_braces_checked: true,
  positional_copy_apis_checked: positionalCopyApis
}, null, 2));
