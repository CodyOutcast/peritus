import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import pg from "pg";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { sourceHash, frozenResearchPaths } from "../../services/strategy_results.mjs";
import { assertLegacyAssetRecoveryEligible, legacyRecoverySourceFiles } from "../../services/autonomous_loop/legacy_asset_recovery.mjs";
import { canonicalFamilyFromDirectionMechanisms, normalizeDirectionMechanisms, requireCanonicalStrategyFamily } from "../../services/strategy_family_classifier.mjs";

const condition={strategy_id:"fixture",variant_id:"fixture-V1",condition_id:"target",status:"forward_passed",asset:"USDJPY",timeframe:"H1",
  current_status:"candidate",legacy_recovery_attempted:true,final_reoptimization_search_plan_json:{failure_control:{operator_source_review_required:true}}};
assertLegacyAssetRecoveryEligible(condition);
for (const change of [{research_stopped:true},{current_status:"retired"},{result_selected:true},{asset_result_selected:true},{legacy_recovery_attempted:false},{status:"rejected"},{final_reoptimization_search_plan_json:{}}]) {
  assert.throws(()=>assertLegacyAssetRecoveryEligible({...condition,...change}));
}
const files=new Set(["root/source.mq5","root/metadata.json","root/research_source.mq5"]);
assert.equal(legacyRecoverySourceFiles("root",x=>files.has(x)).source,"root/source.mq5","A source must use its matching metadata.");
files.add("root/research_metadata.json");
assert.equal(legacyRecoverySourceFiles("root",x=>files.has(x)).source,"root/research_source.mq5");

const runner=fs.readFileSync("services/autonomous_loop/runner.mjs","utf8");
const section=(text,start,end)=>text.slice(text.indexOf(start),text.indexOf(end,text.indexOf(start)+start.length));
let calls=[],completion,pipelineFailure=false,pipelineOptions,candidate;
const run=vm.runInNewContext(section(runner,"async function runLegacyAssetRecoveryAction","function isFinalReoptimizationSourceReverificationAction")+"\nrunLegacyAssetRecoveryAction",{
  workspaceRoot:"root",resolve:(_root,file)=>file,readText:()=>"source",fullHash:()=>"hash",
  extractMqlInputs:()=>[],conditionInputParameters:()=>({Period:14}),applyInputDefaults:()=>"restored defaults",
  candidateFromConditionSource:(_condition,_metadata,source)=>({source,strategy_family:"momentum",required_family:"momentum"}),variantDisplayNameLocal:x=>x,
  LEGACY_ASSET_RECOVERY_POLICY:"legacy_asset_recovery_v1",sanitizeError:error=>error.message,
  writeHeartbeat:()=>{},
  sourceReverificationRetryDecision:()=>({retryable:false}),completeAgentAction:(_action,result)=>{completion=result;},safeWriteEvent:async()=>{},
  callTool:async(_client,name)=>{calls.push(name);if(name==="strategy.prepare_legacy_asset_recovery")return {data:{condition,metadata:{},source_path:"file"}};return {data:{broad_outcome:"broad_approved"}};},
  processCandidatePipeline:async(_client,_config,input,options)=>{candidate=input;pipelineOptions=options;if(pipelineFailure)throw new Error("semantic review failed");return {candidate:{variant_id:"fixture-V2"},scout:{run_id:"new-run",broad_outcome:"broad_approved"}};}
});
const action={strategy_id:"fixture",condition_id:"target",variant_id:"fixture-V1",payload:{next_variant_id:"fixture-V2",source_sha256:"hash"}};
await run({}, {}, action);
assert.equal(completion.status,"completed");
assert.equal(candidate.transferability_scope,"condition_specific");
assert.equal(candidate.source,"restored defaults");
assert.equal(candidate.required_family,"", "An inherited family label must not force recovery to rewrite the old entry rule.");
const normalizeReview=vm.runInNewContext(section(runner,"function normalizeMql5SemanticModelReview","function normalizedSemanticIssueSeverity")+"\nnormalizeMql5SemanticModelReview",{
  canonicalFamilyFromDirectionMechanisms,normalizeDirectionMechanisms,requireCanonicalStrategyFamily,
  normalizedSemanticIssueSeverity:issue=>issue.severity,sanitizeError:error=>error.message
});
const observedBreakout={approved:true,confidence:"high",strategy_logic_matches_intent:true,
  observed_strategy_family:"breakout",strategy_family_rationale:"Entries breach a previously completed high/low.",
  entry_predicates:{buy:"Close[1] > High[2]",sell:"Close[1] < Low[2]"},
  direction_bearing_mechanisms:[{mechanism:"structural_boundary_breach",role:"backbone",boundary_formed_before_entry:true,direction_relation:"outward_breach"}],
  api_usage_correct:true,trade_direction_logic_correct:true,risk_and_order_logic_correct:true,data_and_time_rules_correct:true,
  issues:[],summary:"The executable breakout matches the inherited entry rule."};
const review=normalizeReview(observedBreakout,candidate.strategy_family,candidate.required_family);
assert.equal(review.issues[0].code,"strategy_family_label_mismatch");
assert.equal(review.strategy_logic_matches_intent,true);
assert.equal(normalizeReview(observedBreakout,"momentum","momentum").issues[0].code,"strategy_family_source_mismatch",
  "New assigned candidates must still meet their required family.");
const relabel=vm.runInNewContext(section(runner,"function relabelFreeCandidateFromSemanticReview","async function runBacktest")+"\nrelabelFreeCandidateFromSemanticReview",{
  requireCanonicalStrategyFamily,objectOrDefault:value=>value||{},applyHeaderMetadata:source=>source
});
const relabeled=relabel(candidate,{diagnostics:{model_review:review}});
assert.equal(relabeled.strategy_family,"breakout");
assert.equal(relabeled.source,candidate.source);
assert.equal(relabeled.family_label_repaired,true);
assert.equal(relabel({...candidate,required_family:"momentum"},{diagnostics:{model_review:review}}),null);
assert.equal(pipelineOptions.parentVariantId,"fixture-V1");
assert.equal(pipelineOptions.resetConditionDownstream,true);
assert.deepEqual(calls,["strategy.prepare_legacy_asset_recovery","strategy.complete_legacy_asset_recovery"]);
calls=[];pipelineFailure=true;
await run({}, {}, action);
assert.equal(completion.status,"failed");
assert.deepEqual(calls,["strategy.prepare_legacy_asset_recovery"],"Failed source approval must preserve the held historical condition.");

// A newer revision for another asset does not supersede this held condition.
const recoverAction={...action,intent:"source_reverification",source:"legacy_asset_recovery_v1",status:"failed"};
const recoveredWrites=[];
const recoverFailed=vm.runInNewContext(section(runner,"function recoverRetryableFailedSourceReverificationActions","function requeueOwnedInProgressAgentActions")+"\nrecoverRetryableFailedSourceReverificationActions",{
  agentQueueDir:"queue",existsSync:()=>true,readdirSync:()=>[{isFile:()=>true,name:"action.json"}],join:(...parts)=>parts.join("/"),
  readJson:()=>recoverAction,LEGACY_ASSET_RECOVERY_POLICY:"legacy_asset_recovery_v1",
  sourceReverificationSupersededSummary:()=>({superseded:true,latest_variant_id:"fixture-V3"}),
  sourceReverificationRetryDecision:()=>({retryable:false}),
  writeJson:(_path,value)=>recoveredWrites.push(value),publicActionRecord:x=>x,appendAgentQueueHistory:()=>{},appendLog:()=>{},nowIso:()=>"now"
});
recoverFailed({});
assert.equal(recoveredWrites.length,0,"A failed legacy recovery must retain its outcome and review hold.");
recoverAction.source="ordinary_reverification";
recoverFailed({});
assert.equal(recoveredWrites[0].result_status,"source_reverification_superseded","Ordinary supersession policy remains active.");

const scheduling=section(runner,"    const recoveryPendingCondition =","      const payload = sourceReverificationAction.record?.payload || {};");
const schedulingContext={sourceReverificationAction:{record:{source:"legacy_asset_recovery_v1"}},
  LEGACY_ASSET_RECOVERY_POLICY:"legacy_asset_recovery_v1",loopConfig:{processPendingConditions:true},client:{},state:{},reserve:{},
  fetchPendingCondition:async()=>condition,runPendingConditionWorkItem:async()=>{schedulingContext.matureRuns++;},matureRuns:0,recoveryRuns:0};
await vm.runInNewContext(`(async()=>{${scheduling}recoveryRuns++;}})()`,schedulingContext);
assert.equal(schedulingContext.matureRuns,1);
assert.equal(schedulingContext.recoveryRuns,0,"Mature work must finish before another recovery opens.");
schedulingContext.fetchPendingCondition=async()=>null;
await vm.runInNewContext(`(async()=>{${scheduling}recoveryRuns++;}})()`,schedulingContext);
assert.equal(schedulingContext.recoveryRuns,1);
let pendingBroad=[];
const pendingCalls=[];
const fetchMature=vm.runInNewContext(section(runner,"async function fetchPendingCondition","function finalReoptimizationFailureControl")+"\nfetchPendingCondition",{
  callTool:async(_client,_name,args)=>{pendingCalls.push(args.statuses);return {data:{conditions:args.statuses[0]==="broad_approved"?pendingBroad:[]}};},
  safeCallTool:async()=>{throw new Error("Speculative refinement must not precede legacy recovery.");},
  finalReoptimizationRetryEligible:()=>true,forwardTestRetryEligible:()=>true,conditionEvidenceMatchesTestStandard:()=>true,
  selectForwardCondition:()=>({selected:null,rejected:[],blocked_cohort_keys:[]}),selectBroadCondition:rows=>rows[0]||null,
  broadConditionPriority:()=>1,conditionCohortKey:()=>"fixture|USDJPY",appendLog:()=>{}
});
assert.equal(await fetchMature({}, {}, {matureOnly:true}),null);
assert.deepEqual(pendingCalls.map(x=>Array.from(x)),[["forward_passed"],["optimized_passed"],["broad_approved"]]);
pendingBroad=[{...condition,status:"broad_approved"}];
assert.equal((await fetchMature({}, {}, {matureOnly:true})).processing_stage,"optimization");

// Exercise the actual persistence function against an isolated schema. A new
// revision cannot inherit forward-passed status or a prior revision's retry hold.
if(process.argv.includes("--db")) {
  process.loadEnvFile(".env");
  const dsn=process.env.POSTGRES_DSN;
  const p=Object.fromEntries(dsn.replace(/^pgsql:(?:\/\/)?/i,"").split(";").filter(Boolean).map(x=>{const i=x.indexOf("=");return[x.slice(0,i),x.slice(i+1)];}));
  const db=new pg.Client(/^postgres(?:ql)?:\/\//.test(dsn)?{connectionString:dsn}:{host:p.host,port:Number(p.port||5432),database:p.dbname,user:p.user,password:p.password});
  const fixtureRoot=fs.mkdtempSync(join(tmpdir(),"tiro-legacy-recovery-"));
  await db.connect();
  try {
    await db.query("BEGIN");
    const schema=`tiro_legacy_recovery_contract_${Date.now()}`;
    await db.query(`CREATE SCHEMA ${schema}`);
    await db.query(`SET LOCAL search_path TO ${schema}`);
    await db.query(fs.readFileSync("db/migrations/001_initial_schema.sql","utf8"));
    await db.query(fs.readFileSync("db/migrations/005_portfolio_ea_strategy.sql","utf8"));
    await db.query(fs.readFileSync("db/migrations/016_independent_asset_results.sql","utf8"));
    await db.query("INSERT INTO strategy(strategy_id,name) VALUES('fixture','fixture')");
    await db.query("INSERT INTO strategy_variant(variant_id,strategy_id,mq5_cos_uri,mq5_sha256,research_source_sha256) VALUES('fixture-V1','fixture','test','old','old'),('fixture-V2','fixture','test','new','new')");
    await db.query(`INSERT INTO strategy_condition(condition_id,strategy_id,variant_id,asset,timeframe,status,final_reoptimization_search_plan_json,research_blocked_reason)
      VALUES('target','fixture','fixture-V1','USDJPY','H1','forward_passed','{"failure_control":{"operator_source_review_required":true}}','legacy hold')`);
    const server=fs.readFileSync("openclaw/plugins/tiro-tools/server.mjs","utf8");
    const handlers={};
    const z={string:()=>({min(){return this;}})};
    const source="original available source";
    const oldFiles=frozenResearchPaths(fixtureRoot,"fixture","fixture-V1");
    fs.mkdirSync(join(fixtureRoot,"strategies","fixture","fixture-V1"),{recursive:true});
    fs.writeFileSync(oldFiles.source,source);
    fs.writeFileSync(oldFiles.metadata,JSON.stringify({strategy_family:"momentum"}));
    vm.runInNewContext(section(server,'registerTool("strategy.prepare_legacy_asset_recovery"','registerTool("strategy.restore_research_source"'),{
      registerTool:(name,_schema,handler)=>{handlers[name]=handler;},z,withDbTransaction:fn=>fn(db),localWorkRoot:fixtureRoot,
      assertLegacyAssetRecoveryEligible,legacyRecoverySourceFiles,join,existsSync:fs.existsSync,readFileSync:fs.readFileSync,
      readJson:file=>JSON.parse(fs.readFileSync(file,"utf8")),sha256Text:sourceHash,frozenResearchPaths,
      artifactPath:x=>x,ok:data=>({data}),idFromParts:(_prefix,parts)=>parts.join("|"),
      assertApprovedSourceVerification:(hash,approval)=>{assert(approval?.approved===true && approval.source_sha256===hash,"fresh source approval required");},
      dbWriteWorkflowEvent:async(client,event)=>client.query(`INSERT INTO workflow_event(event_id,strategy_id,variant_id,state,status,payload_json)
        VALUES($1,$2,$3,$4,$5,$6::jsonb) ON CONFLICT(event_id) DO NOTHING`,[event.event_id,event.strategy_id,event.variant_id,event.state,event.status,JSON.stringify(event.payload_json)])
    });
    await db.query("INSERT INTO workflow_event(event_id,strategy_id,variant_id,state,status) VALUES('legacy','fixture','fixture-V1','strategy.stranded_asset_recovery','skipped')");
    const prepare=handlers["strategy.prepare_legacy_asset_recovery"];
    const complete=handlers["strategy.complete_legacy_asset_recovery"];
    const preparation={strategy_id:"fixture",condition_id:"target",variant_id:"fixture-V1",next_variant_id:"fixture-V2",source_sha256:sourceHash(source)};
    await assert.rejects(prepare({...preparation,source_sha256:"stale"}),/changed after it was queued/);
    await prepare(preparation);
    const snapshot=(await db.query("SELECT payload_json->'previous_condition' AS previous FROM workflow_event WHERE state='strategy.legacy_asset_recovery_prepared'")).rows[0].previous;
    assert.equal(snapshot.status,"forward_passed");
    const upsert=vm.runInNewContext(section(server,"function conditionStatusRank","async function reconcileBroadApprovedConditions")+"\ndbUpsertStrategyCondition",{
      optionalExistingStrategyId:async(_db,id)=>id,optionalExistingVariantId:async(_db,id)=>id,safeId:x=>x,
      conditionMetricSummary:metrics=>({profit_factor:metrics?.profit_factor??null,trade_count:metrics?.trade_count??null,robust_factor:metrics?.robust_factor??null}),
      jsonb:(value,fallback={})=>JSON.stringify(value||fallback)
    });
    const record={strategy_id:"fixture",condition_id:"target",asset:"USDJPY",timeframe:"H1",variant_id:"fixture-V1",status:"broad_approved"};
    await upsert(db,record);
    assert.equal((await db.query("SELECT status FROM strategy_condition WHERE condition_id='target'")).rows[0].status,"forward_passed","Same-revision broad observations preserve advanced evidence.");
    await upsert(db,{...record,variant_id:"fixture-V2",status:"rejected",broad_metrics:{profit_factor:0.9,trade_count:500}});
    const row=(await db.query("SELECT * FROM strategy_condition WHERE condition_id='target'")).rows[0];
    assert.equal(row.status,"rejected","Fresh failed evidence must not inherit old forward-passed status.");
    assert.deepEqual(row.final_reoptimization_search_plan_json,{});
    assert.equal(row.research_source_sha256,"new");
    assert.equal(row.research_blocked_reason,"legacy hold","Only explicit verified recovery completion may release the hold.");
    const completion={strategy_id:"fixture",condition_id:"target",variant_id:"fixture-V2",parent_variant_id:"fixture-V1"};
    await db.query("UPDATE strategy_variant SET parent_variant_id='fixture-V1' WHERE variant_id='fixture-V2'");
    await assert.rejects(complete(completion),/fresh measured broad evidence/);
    const freshFiles=frozenResearchPaths(fixtureRoot,"fixture","fixture-V2");
    fs.mkdirSync(join(fixtureRoot,"strategies","fixture","fixture-V2"),{recursive:true});
    fs.writeFileSync(freshFiles.source,source);
    await db.query(`INSERT INTO run(run_id,strategy_id,variant_id,run_type,symbol,timeframe,from_date,to_date,model,status)
      VALUES('fresh-run','fixture','fixture-V2','broad_characterization','USDJPY','H1',current_date,current_date,'ohlc','completed')`);
    await db.query("UPDATE strategy_variant SET research_metadata_json='{\"strategy_family\":\"momentum\",\"source_verification\":{\"approved\":false}}' WHERE variant_id='fixture-V2'");
    await assert.rejects(complete(completion),/fresh source approval/);
    await db.query("UPDATE strategy_variant SET research_source_sha256=$1,research_metadata_json=$2::jsonb WHERE variant_id='fixture-V2'",[sourceHash(source),JSON.stringify({strategy_family:"momentum",source_verification:{approved:true,source_sha256:sourceHash(source)}})]);
    await db.query("UPDATE strategy SET research_stopped=true WHERE strategy_id='fixture'");
    await assert.rejects(complete(completion),/no longer eligible/);
    await db.query("UPDATE strategy SET research_stopped=false WHERE strategy_id='fixture'");
    await db.query("UPDATE strategy_condition SET result_selected=true WHERE condition_id='target'");
    await assert.rejects(complete(completion),/no longer eligible/);
    await db.query("UPDATE strategy_condition SET result_selected=false WHERE condition_id='target'");
    const resumed=await prepare(preparation);
    assert.equal(resumed.data.resume_completion,true,"A crash after measurement resumes completion without retesting.");
    await complete(completion);
    assert.equal((await db.query("SELECT research_blocked_reason FROM strategy_condition WHERE condition_id='target'")).rows[0].research_blocked_reason,null);
    assert.equal((await db.query("SELECT payload_json->'previous_condition'->>'status' AS status FROM workflow_event WHERE state='strategy.legacy_asset_recovery_prepared'")).rows[0].status,"forward_passed");
  }finally{await db.query("ROLLBACK");await db.end();fs.rmSync(fixtureRoot,{recursive:true,force:true});}
}
console.log(JSON.stringify({ok:true,scope_preserved:true,failed_verification_preserves_evidence:true,database_fixture:process.argv.includes("--db")}));
