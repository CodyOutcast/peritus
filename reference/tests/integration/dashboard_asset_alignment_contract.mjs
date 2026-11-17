import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import pg from "pg";
import { assetResultKey } from "../../services/strategy_results.mjs";
import { STRATEGY_SOURCE_QUERY, FOOTPRINT_QUERIES } from "../../services/website_api/publication_source.mjs";
import { strategyDisplaySummary } from "../../services/idea_summary.mjs";

const source=readFileSync("services/management_api/server.mjs","utf8");
const sql=name=>vm.runInNewContext(source.match(new RegExp(`const ${name} = (\u0060[\\s\\S]*?\u0060);`))[1]);
const functionSource=(start,end)=>source.slice(source.indexOf(start),source.indexOf(end,source.indexOf(start)));
const numberOrNull=value=>value===null || value===undefined || value==="" ? null : Number(value);
const plain=value=>JSON.parse(JSON.stringify(value));
const correlationPayload=vm.runInNewContext(`${functionSource("function correlationPayload(","async function recomputePortfolioMonthlyReturnCorrelations(")}\ncorrelationPayload`,{
  numberOrNull,assetResultKey,datePart:value=>String(value).slice(0,10),normalizeIsoUtc:value=>value ? new Date(value).toISOString() : null
});
const portfolioComponentPayload=vm.runInNewContext(`${functionSource("function portfolioComponentPayload(","const portfolioComponentsSql")}\nportfolioComponentPayload`,{
  numberOrNull,assetResultKey,jsonObjectValue:value=>value,edgeFactorForValues:()=>({value:null})
});
assert.equal(portfolioComponentPayload({component_strategy_id:"idea",component_strategy_name:"ABC",symbol:"EURUSD",timeframe:"H1"}).display_name,"ABC_EURUSD_H1");

const idea={strategy_id:"idea",status:"active",logic_summary:"Shared latest gold logic",rule_summary:"Shared latest gold rules"};
let performance={strategy_id:"idea",condition_id:"eur",variant_id:"v1",status:"under_review",symbol:"EURUSD",timeframe:"H1",
  display_name:"ABC_EURUSD_H1",summary:"EURUSD summary",logic_summary:"EURUSD logic",rule_summary:"EURUSD rules",source_sha256:"verified",source_artifact:{uri:"cos://test/eur"}};
const insights=vm.runInNewContext(`${functionSource("async function strategyInsights(","async function strategyPipeline(")}\nstrategyInsights`,{
  URLSearchParams,nowIso:()=>new Date().toISOString(),strategyResearchHistory:async()=>({strategy:idea}),
  strategyPerformanceGallery:async()=>({rows:[performance]}),strategyInsightSummary:()=>({}),lifecycleStatuses:[],
  validationError:message=>new Error(message),controlConflict:message=>new Error(message)
});
const scoped=await insights("idea",new URLSearchParams({condition_id:"eur"}));
assert.equal(scoped.strategy.rule_summary,"EURUSD rules");
assert.equal(scoped.strategy.logic_summary,"EURUSD logic");
assert.equal(scoped.strategy.summary,scoped.performance.summary);
assert.equal(scoped.strategy.status,"under_review");
assert.equal(scoped.idea.rule_summary,"Shared latest gold rules");
assert.equal((await insights("idea",new URLSearchParams())).strategy,idea);
performance={...performance,summary:null,logic_summary:null,rule_summary:null};
const absent=await insights("idea",new URLSearchParams({condition_id:"eur"}));
assert.equal(absent.strategy.rule_summary,null,"A scoped missing description must not fall back to another asset's parent rules.");

// Reproduce the Summary/Logic modal duplication through the production
// serializer, then pass that exact result through the insight response mapper.
const serializeGallery=vm.runInNewContext(`${functionSource("async function strategyPerformanceGalleryRow(","function strategyConditionPayload(")}\nstrategyPerformanceGalleryRow`,{
  strategyDisplaySummary,assetResultKey,numberOrNull,monthlyReturnsForRow:()=>({}),isPortfolioEaStrategy:()=>false,
  normalizeIsoUtc:value=>value || null,strategyReportCoverage:()=>({}),strategyConditionPayload:()=>({}),
  sourceArtifactPayload:()=>({}),galleryMetrics:()=>({}),edgeFactorPayload:()=>({}),correlationPayload:()=>({})
});
const modalRow={strategy_id:"idea",condition_id:"eur",variant_id:"v1",symbol:"EURUSD",timeframe:"H1",
  rule_summary:"Trade the session range breakout and exit by server time.",
  logic_summary:"Place pending stop orders at the preceding range boundaries. Require ATR expansion and close at the session boundary. Final optimized defaults: LookbackBars=48."};
performance=await serializeGallery(modalRow,{},new Map(),new Map(),new Map());
assert.equal(performance.summary,modalRow.rule_summary);
assert.equal(performance.logic_summary,modalRow.logic_summary);
assert.notEqual(performance.summary,performance.logic_summary);
const modal=await insights("idea",new URLSearchParams({condition_id:"eur"}));
assert.equal(modal.strategy.summary,modalRow.rule_summary);
assert.equal(modal.strategy.logic_summary,modalRow.logic_summary);
assert.equal(modal.idea.logic_summary,idea.logic_summary,"The original idea description stays separate from the selected result.");

if(process.argv.includes("--db")) {
  process.loadEnvFile(".env");const d=process.env.POSTGRES_DSN;
  const values=Object.fromEntries(d.replace(/^pgsql:(?:\/\/)?/i,"").split(";").filter(Boolean).map(x=>{const i=x.indexOf("=");return[x.slice(0,i),x.slice(i+1)];}));
  const client=new pg.Client(/^postgres(?:ql)?:\/\//.test(d)?{connectionString:d}:{host:values.host,port:Number(values.port||5432),database:values.dbname,user:values.user,password:values.password});
  await client.connect();
  try {
    await client.query("BEGIN");
    const schema=`tiro_dashboard_alignment_${Date.now()}`;
    await client.query(`CREATE SCHEMA ${schema}`);
    await client.query(`SET LOCAL search_path TO ${schema}`);
    for(const name of ["001_initial_schema.sql","005_portfolio_ea_strategy.sql","010_website_publication_contract.sql","011_website_public_identity.sql","016_independent_asset_results.sql"])await client.query(readFileSync("db/migrations/"+name,"utf8"));
    await client.query(`INSERT INTO strategy(strategy_id,name,strategy_family,current_status,current_variant_id,hypothesis)
      VALUES('idea','ABC','momentum','active','v2','Original common hypothesis'),
      ('bare','NoConditions','momentum','candidate','bare-v1','Unfinished idea'),
      ('unbound','UnspecifiedMarket','momentum','candidate','unbound-v1','Unspecified idea'),
      ('wrapper','Portfolio','portfolio_ea','active','wrapper-v1','Portfolio hypothesis')`);
    await client.query(`INSERT INTO strategy_variant(variant_id,strategy_id,variant_name,intended_asset,intended_timeframe,mq5_cos_uri,mq5_sha256)
      VALUES('v1','idea','V1','EURUSD','H1','',''),('v2','idea','V2','XAUUSD','H1','',''),
      ('bare-v1','bare','V1','USDJPY','H1','',''),('unbound-v1','unbound','V1','','','',''),
      ('wrapper-v1','wrapper','V1','PORTFOLIO','MULTI','cos://test/wrapper','hash')`);
    await client.query(`INSERT INTO strategy_condition(condition_id,strategy_id,variant_id,asset,timeframe,status,result_selected,result_status,final_reoptimization_metrics_json)
      VALUES('eur','idea','v1','EURUSD','H1','stored_for_review',true,'active','{"profit_factor":1.5,"trade_count":500,"robust_factor":10}'),
      ('gold','idea','v2','XAUUSD','H1','stored_for_review',true,'under_review','{"profit_factor":9,"trade_count":900,"robust_factor":90}'),
      ('wrapper-c','wrapper','wrapper-v1','PORTFOLIO','MULTI','stored_for_review',false,NULL,'{}')`);
    const addRun=async(id,strategy,variant,symbol,timeframe,pf,date)=>{
      await client.query(`INSERT INTO run(run_id,strategy_id,variant_id,run_type,symbol,timeframe,from_date,to_date,model,status,completed_at)
        VALUES($1,$2,$3,'broad_characterization',$4,$5,'2020-01-01',current_date,'ohlc','completed',$6)`,[id,strategy,variant,symbol,timeframe,date]);
      await client.query(`INSERT INTO metric_snapshot(metric_snapshot_id,run_id,strategy_id,variant_id,window_label,profit_factor,trade_count,robust_factor,metrics_json,created_at)
        VALUES($1,$2,$3,$4,'broad',$5,500,10,'{}',$6)`,['metric-'+id,id,strategy,variant,pf,date]);
    };
    await addRun('run-eur','idea','v1','EURUSD','H1',1.6,'2026-01-01');
    await addRun('run-eur-m30','idea','v1','EURUSD','M30',8,'2026-01-02');
    await addRun('run-gold','idea','v2','XAUUSD','H1',9,'2026-01-03');
    await addRun('run-bare','bare','bare-v1','USDJPY','H1',1.7,'2026-01-01');
    await addRun('run-bare-other','bare','bare-v1','XAUUSD','H1',7,'2026-01-03');
    await addRun('run-unbound-old','unbound','unbound-v1','EURUSD','H1',2,'2026-01-01');
    await addRun('run-unbound','unbound','unbound-v1','USDJPY','M30',3,'2026-01-03');
    // A later snapshot from an older market must not contaminate the representative run.
    await client.query("UPDATE metric_snapshot SET created_at='2026-01-05' WHERE run_id='run-unbound-old'");
    await addRun('run-wrapper','wrapper','wrapper-v1','BTCUSD','M5',3.3,'2026-01-03');
    const pipeline=sql("strategyPipelineSql");
    const table=async()=>new Map((await client.query(pipeline,[20])).rows.map(row=>[row.strategy_id,row]));
    let rows=await table();const eur=rows.get('idea');
    assert.equal(eur.condition_id,'eur');assert.equal(eur.variant_id,'v1');assert.equal(eur.variant,'V1');
    assert.equal(eur.market,'EURUSD H1');assert.equal(eur.latest_run_id,'run-eur');
    assert.equal(eur.latest_run_symbol,'EURUSD');assert.equal(eur.latest_run_timeframe,'H1');
    assert.equal(Number(eur.profit_factor),1.5);assert.equal(eur.status,'active');
    assert.equal(eur.summary,'Original common hypothesis');
    assert.equal(rows.get('bare').latest_run_id,'run-bare');assert.equal(Number(rows.get('bare').profit_factor),1.7);
    assert.equal(rows.get('unbound').market,'USDJPY M30');assert.equal(Number(rows.get('unbound').profit_factor),3);
    assert.equal(rows.get('wrapper').market,'PORTFOLIO MULTI');assert.equal(rows.get('wrapper').latest_run_id,'run-wrapper');
    assert.equal(Number(rows.get('wrapper').profit_factor),3.3);
    await client.query("UPDATE strategy_condition SET final_reoptimization_metrics_json='{}' WHERE condition_id='eur'");
    assert.equal(Number((await table()).get('idea').profit_factor),1.6,"Fallback metrics must match the representative condition, including timeframe.");
    await client.query("DELETE FROM run WHERE run_id='run-eur'");
    rows=await table();assert.equal(rows.get('idea').latest_run_id,null);assert.equal(rows.get('idea').profit_factor,null);
    await client.query("UPDATE strategy_condition SET result_status='retired' WHERE condition_id='eur'");
    await client.query("UPDATE strategy SET current_status='under_review' WHERE strategy_id='idea'");
    assert.equal((await table()).get('idea').condition_id,'gold');
    await client.query("UPDATE strategy_condition SET result_status='active' WHERE condition_id='eur'");
    await client.query("UPDATE strategy SET current_status='retired',research_stopped=true WHERE strategy_id='idea'");
    assert.equal((await table()).get('idea').status,'retired',"A read must preserve the explicit whole-idea stop.");
    await client.query(`INSERT INTO strategy_monthly_return_series(series_id,strategy_id,variant_id,condition_id,to_date,month_count,updated_at)
      VALUES('series-eur','idea','v1','eur',current_date,24,'2026-01-01'),('series-gold','idea','v2','gold',current_date,24,'2026-01-01')`);
    await client.query(`INSERT INTO strategy_monthly_return_correlation(correlation_id,strategy_a_id,strategy_b_id,series_a_id,series_b_id,common_month_count,correlation,abs_correlation,computed_at)
      VALUES('corr','idea','idea','series-eur','series-gold',24,-0.2,0.2,'2026-01-02')`);
    const peers=await client.query(sql('strategyPerformanceCorrelationSql'),[['eur','gold'],['active','under_review'],'portfolio_ea']);
    const peerPayload=plain(correlationPayload(peers.rows,10));
    assert.deepEqual(peerPayload.top.map(row=>row.peer_display_name).sort(),['ABC_EURUSD_H1','ABC_XAUUSD_H1']);
    assert(peerPayload.top.every(row=>row.peer_strategy_name==='ABC'));
    assert.equal(new Set(peerPayload.top.map(row=>row.peer_result_key)).size,2);
    for(const [index,id,variant,symbol] of [[1,'eur','v1','EURUSD'],[2,'gold','v2','XAUUSD']]) {
      await client.query(`INSERT INTO portfolio_ea_component(portfolio_component_id,portfolio_strategy_id,portfolio_variant_id,component_strategy_id,component_variant_id,component_condition_id,display_order,slot_name,symbol,timeframe)
        VALUES($1,'wrapper','wrapper-v1','idea',$2,$3,$4,$5,$6,'H1')`,['component-'+id,variant,id,index,'S'+index,symbol]);
    }
    const pairs=await client.query(sql('portfolioComponentCorrelationSql'),[['wrapper'],12]);
    const pair=plain(correlationPayload(pairs.rows,10)).top[0];
    assert.equal(pair.component_display_name,'ABC_EURUSD_H1');assert.equal(pair.peer_display_name,'ABC_XAUUSD_H1');
    assert.equal(pair.correlation,-0.2);assert.notEqual(pair.component_result_key,pair.peer_result_key);
    await addRun('run-eur','idea','v1','EURUSD','H1',1.6,'2026-01-01');
    await client.query("UPDATE strategy SET current_status='active',research_stopped=false WHERE strategy_id='idea'");
    await client.query(`INSERT INTO weekly_metric_snapshot(weekly_snapshot_id,refresh_id,strategy_id,variant_id,condition_id,lifecycle_status,recent_3m_profit_factor,recent_12m_profit_factor)
      VALUES('weekly-eur','refresh-eur','idea','v1','eur','active',1.3,1.4),
      ('weekly-gold','refresh-gold','idea','v2','gold','under_review',8,9),
      ('weekly-wrapper','refresh-wrapper','wrapper','wrapper-v1',NULL,'active',2.2,2.4)`);
    await client.query(`INSERT INTO strategy_monthly_return_series(series_id,strategy_id,variant_id,to_date,source_run_id)
      VALUES('series-wrapper','wrapper','wrapper-v1',current_date,'run-wrapper')`);
    const publicSource=async()=>new Map((await client.query(STRATEGY_SOURCE_QUERY)).rows.map(row=>[row.strategy_id,row]));
    let publicationRows=await publicSource();
    assert.equal(publicationRows.get('idea').symbol,'EURUSD');
    assert.equal(publicationRows.get('idea').run_completed_at.toISOString(),(await client.query("SELECT completed_at FROM run WHERE run_id='run-eur'")).rows[0].completed_at.toISOString());
    assert.equal(Number(publicationRows.get('idea').recent_3m_profit_factor),1.3,"Public weekly evidence must use the representative result's variant, not the idea's latest variant.");
    assert.equal(Number(publicationRows.get('bare').profit_factor),1.7,"Legacy public results without conditions must not borrow another declared market's run.");
    assert.equal(publicationRows.get('wrapper').is_wrapper,true);
    assert.equal(Number(publicationRows.get('wrapper').recent_3m_profit_factor),2.2,"Wrapper evidence retains null condition scope.");
    assert.equal(publicationRows.get('wrapper').series_return_method,'monthly_net_pnl_div_month_start_balance');
    await client.query("DELETE FROM weekly_metric_snapshot WHERE weekly_snapshot_id='weekly-eur'");
    assert.equal((await publicSource()).get('idea').recent_3m_profit_factor,null,"Missing public weekly evidence must not borrow a sibling's snapshot.");
    await client.query(`INSERT INTO website_strategy_evidence_selection(strategy_id,source_run_id,evidence_json,methodology_json,approved_at,approved_by,selected_condition_id)
      VALUES('idea','run-gold','{}','{}',now(),'contract_test','gold')`);
    publicationRows=await publicSource();
    assert.equal(publicationRows.get('idea').symbol,'XAUUSD',"An explicit private publication pin wins over automatic representative selection.");
    assert.equal(Number(publicationRows.get('idea').recent_3m_profit_factor),8);
    for(const status of ['retired','rejected']) {
      await client.query("UPDATE strategy SET research_stopped=true,current_status=$1 WHERE strategy_id='idea'",[status]);
      assert.equal((await publicSource()).get('idea').current_status,status,"Explicit whole-idea stops must override a sibling's usable public lifecycle.");
    }
    assert.equal((await client.query(FOOTPRINT_QUERIES.strategies_evaluated,['2026-02-01'])).rows[0].raw_value,3,"Multi-asset/timeframe runs do not inflate the distinct ideas tested count.");
  } finally {await client.query("ROLLBACK");await client.end();}
}
console.log(JSON.stringify({ok:true,scoped_descriptions:true,component_labels:true,...(process.argv.includes('--db') ? {consistent_table_evidence:true,missing_evidence_preserved:true,aggregate_status_preserved:true,portfolio_wrapper_preserved:true,distinct_correlation_labels:true,public_evidence_scope:true,public_override_preserved:true,distinct_idea_footprint:true} : {})}));
