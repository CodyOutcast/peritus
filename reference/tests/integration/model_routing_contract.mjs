import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const runner = readFileSync(resolve("services", "autonomous_loop", "runner.mjs"), "utf8");

function functionSource(name) {
  const declaration = new RegExp(`(?:async\\s+)?function\\s+${name}\\s*\\(`, "g");
  const match = declaration.exec(runner);
  assert.ok(match, `Missing function ${name}.`);
  const nextDeclaration = /\n(?:async\s+)?function\s+[A-Za-z0-9_]+\s*\(/g;
  nextDeclaration.lastIndex = match.index + match[0].length;
  const next = nextDeclaration.exec(runner);
  return runner.slice(match.index, next?.index || runner.length);
}

const idea = functionSource("generateCandidateIdea");
const ideaNameFallback = functionSource("generatedCandidateStrategyName");
const ideaConfig = functionSource("ideaGenerationModelConfig");
const reasoningConfig = functionSource("reasoningModelConfig");
const taskConfig = functionSource("taskModelConfig");
const source = functionSource("generateCandidateSource");
const refinement = functionSource("generateRefinementCandidate");
const repair = functionSource("repairCandidate");
const semanticReview = functionSource("runMql5SemanticModelReview");
const correctionReflection = functionSource("reflectOnCorrection");
const chat = functionSource("deepSeekChat");
const routeFallback = functionSource("deepSeekChatWithRouteFallback");
const refinementSchema = functionSource("nearMissRefinementJsonSchema");
const sourceSchema = functionSource("mq5SourceJsonSchema");
const ideaSchema = functionSource("candidateIdeaJsonSchema");

assert.match(idea, /ideaGenerationModelConfig\(loopConfig, loopConfig\.modelTemperature\)/);
assert.match(ideaConfig, /reasoningModelConfig\(loopConfig, temperature/);
assert.match(ideaConfig, /purpose: "candidate_idea_generation"/);
assert.match(ideaConfig, /jsonSchema: candidateIdeaJsonSchema\(\)/);
assert.match(reasoningConfig, /taskModelConfig\(loopConfig, temperature, options, "reasoning"\)/);
assert.match(taskConfig, /modelRouteForPurpose\([\s\S]*loopConfig\.modelRoutingPolicy,[\s\S]*purpose,[\s\S]*legacyRole,[\s\S]*loopConfig\.modelRoutingTierOverride[\s\S]*\)/);
assert.match(taskConfig, /routing_tier: route\.tier/);
assert.match(taskConfig, /route_fallback:/);
assert.match(taskConfig, /json_schema: options\.jsonSchema \|\| null/);
assert.match(taskConfig, /primaryProviderConfig\.provider === "deepinfra"[\s\S]*loopConfig\.deepInfraCandidateFailFast === true/);
assert.match(idea, /candidate\.model_output_normalized/);
assert.match(idea, /request_signature: modelRequestSignature\(modelConfig, messages\)/);
assert.match(idea, /const rawResponseSignature = modelOutputSignature\(JSON\.stringify\(response\)/);
assert.match(idea, /response_signature: responseSignature/);
assert.match(idea, /failure_stage = "model_response_validation"/);
assert.match(ideaNameFallback, /backbone_name/);
assert.match(ideaNameFallback, /seed\?\.symbol/);

assert.match(source, /routineModelConfig\(loopConfig, loopConfig\.modelTemperature/);
assert.match(source, /purpose: "candidate_source_generation"/);
assert.match(source, /jsonSchema: mq5SourceJsonSchema\("candidate_source_generation"\)/);
assert.doesNotMatch(source, /reasoningModelConfig|ideaGenerationModelConfig/);

assert.match(refinement, /routineModelConfig\(loopConfig, 0\.15/);
assert.match(refinement, /purpose: "near_miss_refinement"/);
assert.match(refinement, /jsonSchema: nearMissRefinementJsonSchema\(\)/);
assert.match(refinement, /candidateFromConditionSource\(condition, metadata, parentSource\)/);
assert.match(refinement, /strategy_name: inheritedCandidate\.strategy_name/);
assert.match(refinement, /source: response\?\.source/);
assert.doesNotMatch(refinement, /reasoningModelConfig|ideaGenerationModelConfig/);

assert.match(repair, /routineModelConfig\(loopConfig, 0\.1/);
assert.match(repair, /maxTokens: loopConfig\.repairModelMaxTokens/);
assert.match(repair, /jsonSchema: mq5SourceJsonSchema\("candidate_source_repair"\)/);
assert.doesNotMatch(repair, /modelRole: "reasoning"|loopConfig\.reasoningModel/);

assert.match(semanticReview, /reasoningModelConfig\(loopConfig, 0/);
assert.match(semanticReview, /purpose: "mql5_semantic_review"/);
assert.match(correctionReflection, /reasoningModelConfig\(loopConfig, 0\.1/);
assert.match(correctionReflection, /purpose: "operator_correction_reflection"/);
assert.match(chat, /modelConfig\.provider === "deepinfra" && modelConfig\.json_schema/);
assert.match(chat, /type: "json_schema", json_schema: modelConfig\.json_schema/);
assert.match(chat, /deepSeekThinkingRequestFields\(modelConfig\.provider, modelConfig\.thinking_effort\)/);
assert.match(chat, /modelConfig\.fail_fast === true[\s\S]*\{ fail_fast: true \}/);
assert.match(chat, /routing_tier: modelConfig\.routing_tier/);
assert.match(routeFallback, /modelProviderFallback\(modelConfig/);
assert.match(routeFallback, /event: "model\.route_fallback"/);
assert.match(chat, /modelConfig\.thinking_effort === "none" \? \{ temperature: modelConfig\.temperature \} : \{\}/);
assert.match(refinementSchema, /required: \["edits", "change_rationale"\]/);
assert.match(refinementSchema, /additionalProperties: false/);
assert.match(sourceSchema, /required: \["source"\]/);
assert.match(sourceSchema, /additionalProperties: false/);
assert.match(ideaSchema, /required: Object\.keys\(properties\)/);
assert.match(ideaSchema, /additionalProperties: false/);

console.log(JSON.stringify({
  ok: true,
  important: ["mql5_semantic_review", "candidate_source_generation", "near_miss_refinement", "source_repair", "repair_*", "operator_correction_reflection"],
  routine: ["candidate_idea_generation", "duplicate_alpha_binary_adjudication"]
}, null, 2));
