import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import { selectBalancedExploitSearchCell, smoothedExploitQuality } from "../../services/autonomous_loop/asset_exploitation_policy.mjs";
import { scheduledSearchAllocationMode, scheduledMechanismDiscoveryOrdinal, selectCoverageSearchCell, selectMechanismDiscoverySearchCell } from "../../services/autonomous_loop/search_allocation_policy.mjs";
import { compareTargetResearchContext } from "../../services/autonomous_loop/research_context_selection.mjs";
import { validateCrossConditionParameters } from "../../services/autonomous_loop/condition_parameters.mjs";
import { crossConditionAdaptationClaimId } from "../../services/autonomous_loop/cross_condition_adaptation.mjs";

const nowMs = Date.parse("2026-11-12T00:00:00Z");
const cell = (asset, extra = {}) => ({ asset, timeframe:"H1",strategy_family:"momentum",
  cell_id:`${asset}|H1|momentum`,score:10,attempts:20,independent_hypotheses:20,
  broad_pass:8,optimized_pass:4,forward_pass:1,stored_for_review:1,score_inputs:{},...extra });
const cells = [cell("A"),cell("B")];
const pool = [{asset:"A",usable_strategies:15},{asset:"B",usable_strategies:0}];
const run = (restart = false) => {
  let state = null;const selections=[];const counts={A:0,B:0};
  for(let n=1;n<=1000;n++){
    if(restart)state=JSON.parse(JSON.stringify(state));
    const selected=selectBalancedExploitSearchCell({cells,usableAssetPool:pool,rotationState:state,allocationNumber:n,nowMs});
    counts[selected.asset]++;selections.push(selected.cell_id);state=selected.exploit_rotation_state;
  }
  return {counts,selections,state};
};
assert.deepEqual(run().counts,{A:200,B:800},"Equal quality receives a soft representation adjustment, not an asset ban.");
assert.deepEqual(run(),run(true),"JSON restarts must preserve weighted allocation exactly.");
assert.equal(selectBalancedExploitSearchCell({cells,usableAssetPool:null,nowMs}),null,"Unknown pool evidence is not an empty pool.");
for(const extra of [{independent_hypotheses:2},{optimized_pass:0},{independent_hypotheses:undefined},
  {forward_failure_evidence:{cooldown_until:new Date(nowMs+1000).toISOString()}}]){
  const selected=selectBalancedExploitSearchCell({cells:[cell("A",extra),cell("B")],usableAssetPool:pool,nowMs});
  assert.equal(selected.asset,"B");
}
assert.equal(selectBalancedExploitSearchCell({cells:[cell("A",{forward_failure_evidence:{cooldown_until:new Date(nowMs+1000).toISOString()}})],usableAssetPool:pool,nowMs}),null);
assert.equal(selectBalancedExploitSearchCell({cells:[cell("A",{forward_failure_evidence:{cooldown_until:new Date(nowMs-1).toISOString()}})],usableAssetPool:pool,nowMs}).asset,"A");
assert(smoothedExploitQuality(cell("A",{attempts:3})) < (16+32+30+120)/3,"Thin evidence receives ten neutral observations.");
const renamed=selectBalancedExploitSearchCell({cells:[cell("USDJPY"),cell("XAUUSD")],
  usableAssetPool:[{asset:"USDJPY",usable_strategies:0},{asset:"XAUUSD",usable_strategies:15}],nowMs});
assert.equal(renamed.asset,"USDJPY","Asset names cannot determine the policy.");
const strong=selectBalancedExploitSearchCell({cells:[cell("A",{stored_for_review:100}),cell("B")],usableAssetPool:pool,nowMs});
assert.equal(strong.asset,"A","Strong evidence can outweigh existing representation.");
const alternative=cell("A",{cell_id:"A|M30|momentum",timeframe:"M30",stored_for_review:1.01});
const saturated=selectBalancedExploitSearchCell({cells:[cell("A"),alternative],usableAssetPool:pool,nowMs,
  recentAllocations:Array.from({length:12},()=>({cell_id:alternative.cell_id,outcome:"duplicate_block",mode:"exploit"}))});
assert.equal(saturated.cell_id,"A|H1|momentum");
assert.equal(saturated.saturation_triggered,true,"Existing bounded duplicate rotation remains available.");

const runner=fs.readFileSync(new URL("../../services/autonomous_loop/runner.mjs",import.meta.url),"utf8");
const extract=(start,end)=>runner.slice(runner.indexOf(start),runner.indexOf(end,runner.indexOf(start)+start.length));
const context={scheduledSearchAllocationMode,scheduledMechanismDiscoveryOrdinal,selectCoverageSearchCell,
  selectMechanismDiscoverySearchCell,selectBalancedExploitSearchCell,SEARCH_ALLOCATION_MODES:{COVERAGE:"coverage",MECHANISM_DISCOVERY:"mechanism_discovery"}};
vm.createContext(context);
vm.runInContext(extract("function selectSearchCell(","function recordSearchAllocationOutcome("),context);
const config={searchExplorationPct:70,mechanismDiscoveryPct:10,symbols:["A","B"],timeframes:["H1"],searchCoverageMinBroadTestsPerAsset:10,searchCoverageMinPrimaryBroadTestsPerAsset:10};
const lanes={coverage:0,exploit:0,mechanism_discovery:0};let rotation=null;
for(let n=1;n<=1600;n++){
  const selected=context.selectSearchCell(cells,config,n,[],[],{},pool,rotation);
  lanes[selected.mode]++;if(selected.exploit_rotation_state)rotation=JSON.parse(JSON.stringify(selected.exploit_rotation_state));
}
assert.deepEqual(lanes,{coverage:1120,exploit:320,mechanism_discovery:160});
const fallbackContext={scheduledSearchAllocationMode,buildCycleSeed:()=>({symbol:"A",timeframe:"H1",required_family:"momentum"})};
vm.createContext(fallbackContext);
vm.runInContext(extract("function fallbackAllocatedCycleSeed(","async function loadSearchYieldSummary("),fallbackContext);
for(let n=1;n<=100;n++){
  const seed=fallbackContext.fallbackAllocatedCycleSeed(config,{},n,n,"missing_evidence");
  assert.equal(seed.allocator.mode,scheduledSearchAllocationMode({allocationNumber:n,coveragePct:70,mechanismDiscoveryPct:10}));
  assert.equal(seed.allocator.selection_action,"fallback_fresh_research");
}
const pending=extract("async function fetchPendingCondition(","async function fetchCrossConditionAdaptation(");
assert(pending.indexOf("const adaptationCondition")>pending.indexOf("if (broadCondition)"),"Measured cohorts must advance before adaptation.");
const contextCells=[cell("A"),cell("B")];
assert.equal(contextCells.slice().sort(compareTargetResearchContext({symbol:"B",timeframe:"H1"}))[0].asset,"B");
assert.equal(contextCells[0].asset,"A","Evidence ordering must not mutate stored summaries.");
assert.equal(crossConditionAdaptationClaimId({strategy_id:"S",asset:"EURUSD"}),crossConditionAdaptationClaimId({strategy_id:"S",asset:"eurusd"}));
assert.notEqual(crossConditionAdaptationClaimId({strategy_id:"S",asset:"EURUSD"}),crossConditionAdaptationClaimId({strategy_id:"S",asset:"GBPUSD"}));
const response={parameters:{Lookback:12},change_rationale:"Preserve clock horizon."};
const inputs=[{name:"Lookback",type:"int",value:24}];const names=new Set(["Lookback"]);
assert.throws(()=>validateCrossConditionParameters(response,inputs,names,{requireDiagnosis:true}),/observed settings mismatch/);
validateCrossConditionParameters({...response,mismatch_diagnosis:{kind:"horizon_scale",observed_evidence:"Target bars are twice as long.",expected_effect:"Preserve the clock horizon."}},inputs,names,{requireDiagnosis:true});
console.log(JSON.stringify({ok:true,lanes,weighted_rotation:run().counts,restarts:true,gates:true,asset_names_neutral:true}));
