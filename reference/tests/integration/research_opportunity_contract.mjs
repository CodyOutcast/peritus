import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { freshResearchDue, recordResearchOpportunity } from "../../services/autonomous_loop/research_scheduling.mjs";
import { scheduledSearchAllocationMode } from "../../services/autonomous_loop/search_allocation_policy.mjs";
import { canonicalAlphaFingerprint } from "../../services/alpha_core_v3.mjs";

const runner = fs.readFileSync("services/autonomous_loop/runner.mjs", "utf8").replace(/\r\n/g,"\n");
const definition = name => {
  const match = new RegExp(`^(?:async )?function ${name}\\(`,"m").exec(runner);
  return runner.slice(match.index,runner.indexOf("\n}\n",match.index)+2);
};
const at="2026-11-16T00:00:00Z";
const ancient={search_recent_allocations:[{selected_at:"2026-11-13T00:00:00Z"}]};
assert.equal(freshResearchDue(ancient,Date.parse(at)),true,"An upgrade immediately protects already-starved invention");
assert.equal(freshResearchDue({},Date.parse(at)),false);

// Execute the production dispatch, with unlimited speculative work and changing
// mature cohorts. Restart state after every cycle; health/maintenance cannot
// reset credits. This test does not contact models, MT5 or production storage.
const start=runner.indexOf("      const pendingCondition = loopConfig.processPendingConditions");
const end=runner.indexOf("\n    }\n    return {",start);
const dispatch=runner.slice(start,end);
let state={},mature=false,fresh=0,speculative=0,duplicatesReady=true;
const lanes={coverage:0,exploit:0,mechanism_discovery:0};
const context={client:{},loopConfig:{processPendingConditions:true,healthAuditIntervalCycles:6},reserve:{cycle_number:1},state,
  writeLoopState:()=>{},writeHeartbeat:()=>{},releaseDailyCycleReservationCount:()=>{},
  markWorkSelection:(st,_cycle,kind)=>recordResearchOpportunity(st,kind,at),
  fetchPendingCondition:async(_client,_config,options={})=>mature?{processing_stage:"optimization"}
    :options.matureOnly?null:{processing_stage:"near_miss_refinement"},
  runPendingConditionWorkItem:async(_client,_config,st,_reserve,condition)=>{
    const kind=condition.processing_stage==="optimization"?"condition_optimization":"rejected_near_miss_refinement";
    if(kind==="rejected_near_miss_refinement")speculative++;
    recordResearchOpportunity(st,kind,at);
  },
  ensureDuplicateGateReadyForFreshCandidate:async()=>({ready:duplicatesReady}),
  runSerialWorkItem:async(_client,_kind,_details,fn)=>fn(),
  runResearchCycle:async()=>{fresh++;lanes[scheduledSearchAllocationMode({allocationNumber:fresh,coveragePct:70,mechanismDiscoveryPct:10})]++;}
};
vm.createContext(context);
vm.runInContext(`async function dispatchCycle(){${dispatch}\n}`,context);
for(let cycle=1;cycle<=400;cycle++){
  context.state=JSON.parse(JSON.stringify(context.state));
  context.freshOpportunityDue=freshResearchDue(context.state);
  await context.dispatchCycle();
  recordResearchOpportunity(context.state,"health_audit",at);
}
assert.equal(fresh,100);assert.equal(speculative,300);
assert.deepEqual(lanes,{coverage:70,exploit:20,mechanism_discovery:10});
const verifiedLanes={...lanes};
for(let i=0;i<3;i++)recordResearchOpportunity(context.state,"rejected_near_miss_refinement",at);
assert.equal(freshResearchDue(context.state),true);
mature=true;context.freshOpportunityDue=true;
await context.dispatchCycle();assert.equal(fresh,100,"Due invention must not preempt a mature evaluation");
assert.equal(freshResearchDue(context.state),true,"Mature work cannot erase the fresh turn");
mature=false;duplicatesReady=false;
const priorSpeculative=speculative;
await context.dispatchCycle();assert.equal(fresh,100,"A due fresh turn cannot bypass the duplicate backend gate");
assert.equal(speculative,priorSpeculative+1,"Unavailable duplicate service does not freeze existing work");
assert.equal(freshResearchDue(context.state),true);
duplicatesReady=true;
await context.dispatchCycle();assert.equal(fresh,101);assert.equal(freshResearchDue(context.state),false);
assert.match(runner,/!freshOpportunityDue[\s\S]*?fetchRiskSizingAuditCondition/);

// Real metadata normalization on both sides resolves legacy representation
// differences without changing the global canonical alpha policy or results.
const legacy={strategy_id:"S",variant_id:"S-V1",strategy_name:"Legacy(Vincent)",strategy_family:"breakout",
  symbol:"EURUSD",timeframe:"H1",intended_asset:"EURUSD",intended_timeframe:"H1",transferability_scope:"condition_specific",
  rule_summary:"Close beyond yesterday high or low",backbone_name:"Daily range breakout",source:"fixture",
  backbone_rules:{buy:"Close > prior high",sell:"Close < prior low",exit:"Server time exit"},
  alpha_signature:{family:"breakout",backbone:"Daily range breakout",entry_rule:"On close beyond yesterday range during session",exits:["Server time exit"]},
  filters:[],parameter_manifest:{}};
const normalizer={
  assertGeneratedCandidateShape:()=>{},stringOrDefault:(v,d)=>typeof v==="string"&&v.trim()?v:d,
  objectOrDefault:(v,d)=>v&&typeof v==="object"&&!Array.isArray(v)?v:d,requireCanonicalStrategyFamily:v=>v,
  normalizeSource:v=>v,candidateUsesIndexLongOnly:()=>false,normalizeTransferabilityScope:v=>v,
  simpleRuleSummary:v=>v,normalizeFilters:v=>v,sanitizeResearchText:(v,n)=>String(v||"").slice(0,n),
  deriveAlphaSignature:()=>({}),applyHeaderMetadata:v=>v,defaultTransferabilityRationale:()=>"Condition specific"
};
vm.createContext(normalizer);vm.runInContext(definition("normalizeCandidate"),normalizer);
const seed={strategy_id:"S",symbol:"EURUSD",timeframe:"H1"};
const parent=normalizer.normalizeCandidate(structuredClone(legacy),{...seed,variant_id:"S-V1"},{requireSource:false});
const child=normalizer.normalizeCandidate({...structuredClone(legacy),source:"refined"},{...seed,variant_id:"S-V2"});
assert.notEqual(canonicalAlphaFingerprint(legacy.alpha_signature),canonicalAlphaFingerprint(child.alpha_signature),"Reproduce the legacy raw-versus-normalized mismatch");
assert.equal(canonicalAlphaFingerprint(parent.alpha_signature),canonicalAlphaFingerprint(child.alpha_signature));
const changed=normalizer.normalizeCandidate({...structuredClone(legacy),alpha_signature:{...legacy.alpha_signature,entry_trigger:"Fade a failed range break"}},{...seed,variant_id:"S-V2"});
assert.notEqual(canonicalAlphaFingerprint(parent.alpha_signature),canonicalAlphaFingerprint(changed.alpha_signature),"Material thesis changes remain different");
assert.match(runner,/const parentAlphaSignature = normalizeCandidate\(/);
console.log(JSON.stringify({ok:true,restart_safe_fairness:true,mature_priority:true,duplicate_gate_preserved:true,lanes:verifiedLanes,legacy_normalization:true}));
