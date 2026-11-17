import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { approvedSourceVerification } from "./source_verification_fixture.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const workspaceRoot = resolve(__dirname, "..", "..");
const source = "void OnTick() {}\n";
const client = new Client({ name: "tiro-source-verification-persistence-gate", version: "0.1.0" });
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [join(workspaceRoot, "openclaw", "plugins", "tiro-tools", "server.mjs")],
  env: {
    ...process.env,
    TIRO_DOTENV_PATH: join(workspaceRoot, ".env"),
    TIRO_WORKSPACE_ROOT: workspaceRoot,
    TIRO_LOCAL_WORK_ROOT: join(workspaceRoot, "local_work")
  }
});

function parse(result) {
  const text = result.content.find((part) => part.type === "text")?.text;
  return text ? JSON.parse(text) : null;
}

try {
  await client.connect(transport);
  const missing = parse(await client.callTool({
    name: "strategy.record_candidate_metadata",
    arguments: {
      strategy_id: `VERIFY_GATE_MISSING_${Date.now()}`,
      variant_id: `VERIFY_GATE_MISSING_${Date.now()}_V1`,
      source
    }
  }));
  if (missing?.ok !== false || !JSON.stringify(missing).includes("Source verification is required")) {
    throw new Error(`Missing source verification must be rejected: ${JSON.stringify(missing, null, 2)}`);
  }

  const staleVerification = approvedSourceVerification(source);
  staleVerification.source_sha256 = "0".repeat(64);
  const stale = parse(await client.callTool({
    name: "strategy.record_candidate_metadata",
    arguments: {
      strategy_id: `VERIFY_GATE_STALE_${Date.now()}`,
      variant_id: `VERIFY_GATE_STALE_${Date.now()}_V1`,
      source,
      source_verification: staleVerification
    }
  }));
  if (stale?.ok !== false || !JSON.stringify(stale).includes("hash mismatch")) {
    throw new Error(`Stale source verification must be rejected: ${JSON.stringify(stale, null, 2)}`);
  }

  const missingFamilyEvidence = parse(await client.callTool({
    name: "strategy.record_candidate_metadata",
    arguments: {
      strategy_id: `VERIFY_GATE_FAMILY_MISSING_${Date.now()}`,
      variant_id: `VERIFY_GATE_FAMILY_MISSING_${Date.now()}_V1`,
      source,
      strategy_family: "momentum",
      source_verification: approvedSourceVerification(source)
    }
  }));
  if (missingFamilyEvidence?.ok !== false || !JSON.stringify(missingFamilyEvidence).includes("family evidence is required")) {
    throw new Error(`Persistence without semantic family evidence must be rejected: ${JSON.stringify(missingFamilyEvidence, null, 2)}`);
  }

  const mismatchedFamilyEvidence = parse(await client.callTool({
    name: "strategy.record_candidate_metadata",
    arguments: {
      strategy_id: `VERIFY_GATE_FAMILY_MISMATCH_${Date.now()}`,
      variant_id: `VERIFY_GATE_FAMILY_MISMATCH_${Date.now()}_V1`,
      source,
      strategy_family: "momentum",
      source_verification: approvedSourceVerification(source, "breakout")
    }
  }));
  if (mismatchedFamilyEvidence?.ok !== false || !JSON.stringify(mismatchedFamilyEvidence).includes("does not match persisted strategy_family")) {
    throw new Error(`Mismatched semantic family evidence must be rejected: ${JSON.stringify(mismatchedFamilyEvidence, null, 2)}`);
  }

  const mismatchedFamilyPreflight = parse(await client.callTool({
    name: "strategy.assert_source_verification",
    arguments: {
      source,
      strategy_family: "momentum",
      source_verification: approvedSourceVerification(source, "breakout")
    }
  }));
  if (mismatchedFamilyPreflight?.ok !== false || !JSON.stringify(mismatchedFamilyPreflight).includes("does not match persisted strategy_family")) {
    throw new Error(`Backtest preflight must reject mismatched semantic family evidence: ${JSON.stringify(mismatchedFamilyPreflight, null, 2)}`);
  }

  const matchingFamilyPreflight = parse(await client.callTool({
    name: "strategy.assert_source_verification",
    arguments: {
      source,
      strategy_family: "momentum",
      source_verification: approvedSourceVerification(source, "momentum")
    }
  }));
  if (matchingFamilyPreflight?.ok !== true) {
    throw new Error(`Backtest preflight must accept matching semantic family evidence: ${JSON.stringify(matchingFamilyPreflight, null, 2)}`);
  }

  // Runtime timeframe exceptions must never admit a known wrong calendar
  // anchor, even when an earlier reviewer marked its overall verdict approved.
  const anchorSource = "double Anchor(){ return iClose(_Symbol, PERIOD_CURRENT, 1); }\n";
  const anchorVerification = approvedSourceVerification(anchorSource);
  anchorVerification.model_review.issues = [{
    severity: "warning", code: "ANCHOR_BAR_NOT_FIRST_OF_DAY",
    message: "The declared first completed M30 bar of the current server day is replaced by iBarShift at midnight with PERIOD_CURRENT, which can select the prior session and the wrong primary-exit reference.",
    suggested_fix: "Find the oldest completed bar inside the current server day."
  }];
  const badAnchor = parse(await client.callTool({
    name: "strategy.assert_source_verification",
    arguments: { source: anchorSource, source_verification: anchorVerification }
  }));
  if (badAnchor?.ok !== false || !JSON.stringify(badAnchor).includes("blocking issues=1")) {
    throw new Error(`Known day-anchor defects must block persistence and backtest preflight: ${JSON.stringify(badAnchor)}`);
  }

  const cosmeticVerification = approvedSourceVerification(source);
  cosmeticVerification.model_review.issues = [{
    severity: "warning",
    code: "logic_summary_phrasing",
    line: 1,
    message: "The summary says at window start rather than during the window. No trading behavior change.",
    suggested_fix: "Update documentation wording only."
  }];
  const cosmetic = parse(await client.callTool({
    name: "strategy.assert_source_verification",
    arguments: {
      source,
      source_verification: cosmeticVerification
    }
  }));
  if (cosmetic?.ok !== true || cosmetic?.data?.approved !== true) {
    throw new Error(`Explicitly cosmetic no-behavior wording must not block verified source: ${JSON.stringify(cosmetic, null, 2)}`);
  }

  const cosmeticTimeframeMetadataVerification = approvedSourceVerification(source);
  cosmeticTimeframeMetadataVerification.model_review.issues = [{
    severity: "warning",
    code: "TIMEFRAME_MISMATCH",
    line: 1,
    message: "Source header and file name indicate intended timeframe H1, but declared strategy metadata specifies M15. Code uses PERIOD_CURRENT so it is not functionally broken, but documentation and metadata do not agree.",
    suggested_fix: "Update the header and file name to match the declared intended timeframe (M15) if that is authoritative."
  }];
  const cosmeticTimeframeMetadata = parse(await client.callTool({
    name: "strategy.assert_source_verification",
    arguments: {
      source,
      source_verification: cosmeticTimeframeMetadataVerification
    }
  }));
  if (cosmeticTimeframeMetadata?.ok !== true || cosmeticTimeframeMetadata?.data?.approved !== true) {
    throw new Error(`Non-functional timeframe metadata mismatch must not block verified source: ${JSON.stringify(cosmeticTimeframeMetadata, null, 2)}`);
  }

  const modelApprovedFalseForCosmeticVerification = approvedSourceVerification(source);
  modelApprovedFalseForCosmeticVerification.model_review.approved = false;
  modelApprovedFalseForCosmeticVerification.model_review.issues = [{
    severity: "warning",
    code: "comment_mismatch",
    line: 1,
    message: "StrategyComment contains the wrong timeframe, but this has no functional impact.",
    suggested_fix: "Update the comment text only."
  }, {
    severity: "note",
    code: "unused_helpers",
    line: 1,
    message: "Functions ExecuteBuyStop and ExecuteSellStop are never called; they add no functionality to the current strategy.",
    suggested_fix: "Remove dead code when convenient."
  }];
  const modelApprovedFalseForCosmetic = parse(await client.callTool({
    name: "strategy.assert_source_verification",
    arguments: {
      source,
      source_verification: modelApprovedFalseForCosmeticVerification
    }
  }));
  if (modelApprovedFalseForCosmetic?.ok !== true || modelApprovedFalseForCosmetic?.data?.approved !== true) {
    throw new Error(`Model approved=false caused only by non-blocking issues must not block verified source: ${JSON.stringify(modelApprovedFalseForCosmetic, null, 2)}`);
  }

  const finalOptimizationProseVerification = approvedSourceVerification(source);
  finalOptimizationProseVerification.model_review.issues = [{
    severity: "warning",
    code: "entry_window_prose_discrepancy",
    line: 1,
    message: "The EntryEndHour input default is 15, while the strategy narrative and rule summary still mention 08:00-17:00. This is an expected result of final reoptimization of a tunable parameter but creates a documentation mismatch.",
    suggested_fix: "Update prose to match the optimized parameter value."
  }];
  const finalOptimizationProse = parse(await client.callTool({
    name: "strategy.assert_source_verification",
    arguments: {
      source,
      source_verification: finalOptimizationProseVerification
    }
  }));
  if (finalOptimizationProse?.ok !== true || finalOptimizationProse?.data?.approved !== true) {
    throw new Error(`Final reoptimization prose drift must not block verified source: ${JSON.stringify(finalOptimizationProse, null, 2)}`);
  }

  const materialWarningVerification = approvedSourceVerification(source);
  materialWarningVerification.model_review.issues = [{
    severity: "warning",
    code: "THRESHOLD_BASE_MISMATCH",
    line: 83,
    message: "Threshold is calculated using the prior close instead of the prior high for buy and prior low for sell.",
    suggested_fix: "Use the declared breakout price references."
  }];
  const materialWarning = parse(await client.callTool({
    name: "strategy.assert_source_verification",
    arguments: {
      source,
      source_verification: materialWarningVerification
    }
  }));
  if (materialWarning?.ok !== false || !JSON.stringify(materialWarning).includes("blocking issues=1")) {
    throw new Error(`Material behavior warning must remain blocking: ${JSON.stringify(materialWarning, null, 2)}`);
  }

  const materialVerification = approvedSourceVerification(source);
  materialVerification.model_review.issues = [{
    severity: "note",
    code: "logic_mismatch",
    line: 1,
    message: "The actual code does not match the declared order behavior.",
    suggested_fix: "Correct the executable order logic."
  }];
  const material = parse(await client.callTool({
    name: "strategy.assert_source_verification",
    arguments: {
      source,
      source_verification: materialVerification
    }
  }));
  if (material?.ok !== false || !JSON.stringify(material).includes("blocking issues=1")) {
    throw new Error(`Material semantic notes must remain blocking: ${JSON.stringify(material, null, 2)}`);
  }

  console.log(JSON.stringify({
    ok: true,
    missing_rejected: true,
    stale_hash_rejected: true,
    cosmetic_wording_allowed: true,
    cosmetic_timeframe_metadata_allowed: true,
    cosmetic_model_approved_false_allowed: true,
    final_optimization_prose_drift_allowed: true,
    material_warning_rejected: true,
    material_note_rejected: true
  }, null, 2));
} finally {
  await client.close();
}
