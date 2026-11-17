import assert from "node:assert/strict";
import { existsSync, readFileSync, writeFileSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import vm from "node:vm";
import pg from "pg";
import { assetResultKey, conditionArtifactPaths, conditionSourcePaths, freezeResearchSource,
  generalIdeaName, sourceHash, conditionResearchEligibilitySql, selectConditionResult, resolveResultCondition,
  recomputeResultCorrelations, evidenceCondition, assertAssetResultRevisionAvailable } from "../../services/strategy_results.mjs";
import { recoverVerifiedResearchSource } from "../../services/autonomous_loop/research_source_recovery.mjs";
import { selectForwardCondition } from "../../services/autonomous_loop/workflow_policy.mjs";
import { lockPortfolioRebalanceMembership } from "../../services/portfolio_rebalance_ownership.mjs";

const root = mkdtempSync(join(tmpdir(),"tiro-asset-contract-"));
try {
  const source="input int Period = 24;\n";
  const metadata={source_verification:{approved:true},source_verified_sha256:sourceHash(source)};
  const paths=freezeResearchSource(root,"idea","v1",source,metadata);
  assert.equal(conditionSourcePaths(root,{strategy_id:"idea",variant_id:"v1",research_source_sha256:sourceHash(source)}).source,paths.source);
  assert.throws(()=>freezeResearchSource(root,"idea","v1","changed",{...metadata,source_verified_sha256:sourceHash("changed")}),/overwritten/);
  const a=conditionArtifactPaths(root,"idea","v1","eur",sourceHash(source));
  const b=conditionArtifactPaths(root,"idea","v1","gold",sourceHash(source));
  assert.notEqual(a.source,b.source);
  assert.notEqual(a.key,b.key);
  assert.notEqual(assetResultKey("idea","eur"),assetResultKey("idea","gold"));
  assert.throws(()=>conditionArtifactPaths(root,"../escape","v1","eur","hash"),/identity/);
  writeFileSync(paths.source,"corrupt");
  assert.throws(()=>conditionSourcePaths(root,{strategy_id:"idea",variant_id:"v1",research_source_sha256:sourceHash(source)}),/baseline/);
} finally { rmSync(root,{recursive:true,force:true}); }

assert.equal(generalIdeaName({strategy_name:"ABC(V1)_EURUSD_H1",backbone_name:"ABC",variant_name:"V1",intended_asset:"EURUSD",intended_timeframe:"H1"}),"ABC(V1)");
assert.equal(generalIdeaName({strategy_name:"VolatilityClusteringOnset(V1)_USDJPY_H1__C3A3DDFF",intended_asset:"USDJPY"}),"VolatilityClusteringOnset(V1)");
assert.equal(generalIdeaName({strategy_name:"ABC_eurusd__HASH",intended_asset:"EURUSD"}),"ABC");
assert.equal(generalIdeaName({strategy_name:"ABC_EURUSD",intended_asset:"EURUSD"}),"ABC");
assert.equal(generalIdeaName({strategy_name:"ABC_EURUSDextra_H1",intended_asset:"EURUSD"}),"ABC_EURUSDextra_H1");
assert.equal(generalIdeaName({strategy_name:"_EURUSD_H1",intended_asset:"EURUSD"}),"_EURUSD_H1");
assert.equal(generalIdeaName({strategy_name:"Custom",intended_asset:"EURUSD",intended_timeframe:"H1"}),"Custom");
const originalMetadata={strategy_id:"idea",variant_id:"v1",strategy_name:"ABC(V1)_EURUSD_M30",strategy_family:"momentum",intended_asset:"EURUSD",intended_timeframe:"M30",rule_summary:"Use the same rule.",backbone_name:"ABC",variant_name:"V1"};
const originalBody="/*\nStrategy ID: idea\nVariant ID: v1\nStrategy Name: ABC(V1)_EURUSD_M30\nStrategy Family: momentum\nIntended Asset: EURUSD\nIntended Timeframe: M30\nRule: Use the same rule.\n*/\n\ninput double Ratio = 1.0;\nvoid OnTick(){}\n";
const finalBody=originalBody.replaceAll("EURUSD_M30","XAUUSD_H1").replace("Asset: EURUSD","Asset: XAUUSD").replace("Timeframe: M30","Timeframe: H1").replace("Ratio = 1.0","Ratio = 2.5");
const finalMeta={...originalMetadata,strategy_name:"ABC(V1)_XAUUSD_H1",intended_asset:"XAUUSD",intended_timeframe:"H1"};
assert.equal(recoverVerifiedResearchSource(finalBody,finalMeta,{asset:"EURUSD",timeframe:"M30"},{Ratio:1},sourceHash(originalBody))?.source,originalBody);
assert.equal(recoverVerifiedResearchSource(finalBody.replace("void OnTick(){}","void OnTick(){return;}"),finalMeta,{asset:"EURUSD",timeframe:"M30"},{Ratio:1},sourceHash(originalBody)),null,"Changed signal rules cannot masquerade as the original baseline.");

const selection=selectForwardCondition([
  {strategy_id:"idea",asset:"EURUSD",condition_id:"eur-m30",in_sample_robust_factor:4},
  {strategy_id:"idea",asset:"EURUSD",condition_id:"eur-h1",in_sample_robust_factor:8},
  {strategy_id:"idea",asset:"XAUUSD",condition_id:"gold-h1",in_sample_robust_factor:6}
]);
assert.deepEqual(selection.rejected.map(x=>x.condition_id),["eur-m30"]);
assert.ok(selection.selected);

if (process.argv.includes("--db")) {
  process.loadEnvFile(".env");
  const dsn=process.env.POSTGRES_DSN;
  const values=Object.fromEntries(dsn.replace(/^pgsql:(?:\/\/)?/i,"").split(";").filter(Boolean).map(x=>{const i=x.indexOf("=");return [x.slice(0,i),x.slice(i+1)];}));
  const client=new pg.Client(/^postgres(?:ql)?:\/\//.test(dsn)?{connectionString:dsn}:{host:values.host,port:Number(values.port || 5432),database:values.dbname,user:values.user,password:values.password});
  await client.connect();
  try {
    await client.query("BEGIN");
    const schema=`tiro_asset_contract_${Date.now()}`;
    await client.query(`CREATE SCHEMA ${schema}`);
    await client.query(`SET LOCAL search_path TO ${schema}`);
    await client.query(readFileSync("db/migrations/001_initial_schema.sql","utf8"));
    await client.query(readFileSync("db/migrations/005_portfolio_ea_strategy.sql","utf8"));
    await client.query(readFileSync("db/migrations/016_independent_asset_results.sql","utf8"));
    await client.query(readFileSync("db/migrations/019_asset_result_correlation_uniqueness.sql","utf8"));
    await client.query("CREATE UNIQUE INDEX uq_naming_contract ON strategy(lower(btrim(name)))");
    const namingCases=[
      ["naming_a","VolatilityClusteringOnset(V1)_USDJPY_H1__C3A3DDFF","momentum","USDJPY"],
      ["naming_b","VolatilityClusteringOnset(V1)_USDJPY_M5__OTHER","momentum","USDJPY"],
      ["naming_changed_asset","Earlier(V3)_EURUSD_M30__HASH","momentum","GBPUSD"],
      ["naming_custom","Custom_USDJPYextra_H1","momentum","USDJPY"],
      ["naming_portfolio","Portfolio_USDJPY_H1__HASH","portfolio_ea","USDJPY"]
    ];
    for (const [id,name,family,asset] of namingCases) {
      await client.query("INSERT INTO strategy(strategy_id,name,strategy_family,current_variant_id) VALUES($1,$2,$3,$1||'-v1')",[id,name,family]);
      await client.query("INSERT INTO strategy_variant(variant_id,strategy_id,intended_asset,mq5_cos_uri,mq5_sha256) VALUES($1||'-v1',$1,$2,'','')",[id,asset]);
    }
    await client.query("INSERT INTO strategy_variant(variant_id,strategy_id,intended_asset,mq5_cos_uri,mq5_sha256) VALUES('naming_changed_asset-original','naming_changed_asset','EURUSD','','')");
    await client.query(readFileSync("db/migrations/017_general_idea_name_asset_marker.sql","utf8"));
    const names=new Map((await client.query("SELECT strategy_id,name FROM strategy")).rows.map(x=>[x.strategy_id,x.name]));
    assert.equal(names.get("naming_a"),"VolatilityClusteringOnset(V1)");
    assert.match(names.get("naming_b"),/^VolatilityClusteringOnset\(V1\)__[A-F0-9]{8}$/);
    assert.equal(names.get("naming_changed_asset"),"Earlier(V3)");
    assert.equal(names.get("naming_custom"),"Custom_USDJPYextra_H1");
    assert.equal(names.get("naming_portfolio"),"Portfolio_USDJPY_H1__HASH");
    await client.query(readFileSync("db/migrations/017_general_idea_name_asset_marker.sql","utf8"));
    assert.deepEqual(new Map((await client.query("SELECT strategy_id,name FROM strategy")).rows.map(x=>[x.strategy_id,x.name])),names,"Asset-marker naming is repeatable.");
    await client.query("DELETE FROM strategy WHERE strategy_id=ANY($1::text[])",[namingCases.map(x=>x[0])]);
    const hash="a".repeat(64);
    await client.query("INSERT INTO strategy(strategy_id,name,current_variant_id,current_status,strategy_family) VALUES('idea','ABC','v1','under_review','momentum')");
    await client.query("INSERT INTO strategy_variant(variant_id,strategy_id,mq5_cos_uri,mq5_sha256) VALUES('v1','idea','','')");
    await client.query(`INSERT INTO strategy_condition(condition_id,strategy_id,variant_id,asset,timeframe,status,research_source_sha256)
      VALUES('eur','idea','v1','EURUSD','H1','stored_for_review',$1),('gold','idea','v1','XAUUSD','H1','optimized_passed',$1)`,[hash]);
    await client.query(`UPDATE strategy_condition SET final_mq5_cos_uri='cos://test/'||condition_id,final_mq5_sha256=$1,
      result_source_verification_json=jsonb_build_object('approved',true,'source_sha256',$1::text) WHERE condition_id='eur'`,[hash]);
    await selectConditionResult(client,"eur");
    await assertAssetResultRevisionAvailable(client,{strategy_id:"idea",variant_id:"v1",asset:"EURUSD",timeframe:"H1",source_sha256:hash});
    await assert.rejects(assertAssetResultRevisionAvailable(client,{strategy_id:"idea",variant_id:"v1",asset:"EURUSD",timeframe:"H1",source_sha256:"different"}),/selected result/);
    await assert.rejects(assertAssetResultRevisionAvailable(client,{strategy_id:"idea",variant_id:"v2",asset:"EURUSD",timeframe:"H1",source_sha256:hash}),/selected result/);
    for (const status of ["under_review","active"]) {
      await client.query("UPDATE strategy SET current_status=$1 WHERE strategy_id='idea'",[status]);
      const pending=await client.query(`SELECT sc.condition_id FROM strategy_condition sc JOIN strategy s USING(strategy_id)
        WHERE sc.status='optimized_passed' AND (${conditionResearchEligibilitySql})`);
      assert.deepEqual(pending.rows.map(x=>x.condition_id),["gold"],"A ready or active sibling does not stop the other asset.");
    }
    await client.query("UPDATE strategy SET research_stopped=true WHERE strategy_id='idea'");
    assert.equal((await client.query(`SELECT 1 FROM strategy_condition sc JOIN strategy s USING(strategy_id) WHERE (${conditionResearchEligibilitySql})`)).rowCount,0);
    await client.query("UPDATE strategy SET research_stopped=false WHERE strategy_id='idea'");
    await assert.rejects(resolveResultCondition(client,{strategy_id:"idea",variant_id:"v1",required:true}),/unambiguous/);
    assert.equal((await resolveResultCondition(client,{strategy_id:"idea",condition_id:"gold",required:true})).asset,"XAUUSD");
    await client.query(`UPDATE strategy_condition SET status='stored_for_review',final_mq5_cos_uri='cos://test/gold',final_mq5_sha256=$1,
      result_source_verification_json=jsonb_build_object('approved',true,'source_sha256',$1::text) WHERE condition_id='gold'`,[hash]);
    await selectConditionResult(client,"gold");
    assert.equal((await client.query("SELECT * FROM strategy_asset_result WHERE strategy_id='idea'")).rowCount,2);
    await client.query(`INSERT INTO run(run_id,strategy_id,variant_id,run_type,symbol,timeframe,from_date,to_date,model,status)
      VALUES('run-eur','idea','v1','final_reoptimization','EURUSD','H1','2020-01-01',current_date,'ohlc','completed'),
      ('run-gold','idea','v1','final_reoptimization','XAUUSD','H1','2020-01-01',current_date,'ohlc','completed')`);
    await client.query(`UPDATE strategy_condition SET final_reoptimization_metrics_json=jsonb_build_object(
      'profit_factor',CASE condition_id WHEN 'eur' THEN 1.5 ELSE 2.0 END,'trade_count',500,'robust_factor',10)
      WHERE strategy_id='idea'`);
    await client.query(`INSERT INTO metric_snapshot(metric_snapshot_id,run_id,strategy_id,variant_id,window_label,profit_factor,trade_count,robust_factor,metrics_json)
      SELECT 'metric-'||condition_id,'run-'||condition_id,strategy_id,variant_id,'final_reoptimization',
        (final_reoptimization_metrics_json->>'profit_factor')::numeric,500,10,final_reoptimization_metrics_json
      FROM strategy_condition WHERE strategy_id='idea'`);
    const management=readFileSync("services/management_api/server.mjs","utf8");
    const sqlLiteral=name=>vm.runInNewContext(management.match(new RegExp(`const ${name} = (\u0060[\\s\\S]*?\u0060);`))[1]);
    const gallery=sqlLiteral("strategyPerformanceGallerySql");
    const pipeline=sqlLiteral("strategyPipelineSql");
    const fnStart=management.indexOf("function assetGallerySql()");
    const fnEnd=management.indexOf("const assetGalleryCountSql",fnStart);
    const resultGallery=vm.runInNewContext(`${management.slice(fnStart,fnEnd)}\nassetGallerySql()`,{strategyPerformanceGallerySql:gallery});
    const parameters=[["under_review","active"],"2020-01-01",new Date().toISOString().slice(0,10),20,null,0,false,false,"individual"];
    const cards=await client.query(resultGallery,[...parameters,null]);
    assert.equal(cards.rowCount,2);
    const eur=cards.rows.find(row=>row.condition_id==="eur");
    const gold=cards.rows.find(row=>row.condition_id==="gold");
    assert.equal(eur.symbol,"EURUSD");
    assert.equal(gold.symbol,"XAUUSD");
    assert.equal(Number(eur.profit_factor),1.5);
    assert.equal(Number(gold.profit_factor),2);
    assert.equal(eur.run_id,"run-eur");
    assert.equal(gold.run_id,"run-gold");
    const legacyCards = await client.query(gallery,parameters);
    assert.equal(legacyCards.rowCount,1,"Legacy gallery retains one row per idea.");
    assert.equal(legacyCards.rows[0].status,"active","Strategy view must report the parent status used by its filter and count.");
    assert.ok(cards.rows.every(row=>row.status==="under_review"),"Asset view retains each selected result's independent status.");
    assert.equal((await client.query(pipeline,[20])).rowCount,1,"The research table remains one row per shared idea.");
    await client.query(`INSERT INTO strategy_monthly_return_series(series_id,strategy_id,variant_id,condition_id,to_date,monthly_returns_json,month_count)
      VALUES('series-eur','idea','v1','eur',current_date,'[{"month":"2026-01","return":0.1},{"month":"2026-02","return":0.2}]',2),
      ('series-gold','idea','v1','gold',current_date,'[{"month":"2026-01","return":0.2},{"month":"2026-02","return":0.3}]',2)`);
    const corr=await recomputeResultCorrelations(client,"idea",()=>({common_month_count:2,correlation:1,overlap_start_month:"2026-01",overlap_end_month:"2026-02"}),["candidate","rejected","retired"],"portfolio_ea");
    assert.equal(corr.compared,1,"Same-parent asset results have their own measured correlation pair.");
    await recomputeResultCorrelations(client,"idea",()=>({common_month_count:2,correlation:1,overlap_start_month:"2026-01",overlap_end_month:"2026-02"}),["candidate","rejected","retired"],"portfolio_ea");
    assert.equal((await client.query("SELECT * FROM strategy_monthly_return_correlation")).rowCount,1);
    await client.query("INSERT INTO strategy(strategy_id,name,current_variant_id,current_status,strategy_family) VALUES('peer','Peer','peer-v1','under_review','momentum')");
    await client.query("INSERT INTO strategy_variant(variant_id,strategy_id,mq5_cos_uri,mq5_sha256) VALUES('peer-v1','peer','','')");
    await client.query(`INSERT INTO strategy_monthly_return_series(series_id,strategy_id,variant_id,to_date,monthly_returns_json,month_count)
      VALUES('series-peer','peer','peer-v1',current_date,'[{"month":"2026-01","return":0.3},{"month":"2026-02","return":0.4}]',2)`);
    for (let attempt=0;attempt<2;attempt++) {
      const rebuilt=await recomputeResultCorrelations(client,"idea",()=>({common_month_count:2,correlation:1,overlap_start_month:"2026-01",overlap_end_month:"2026-02"}),["candidate","rejected","retired"],"portfolio_ea");
      assert.equal(rebuilt.compared,3,"Two asset results must independently correlate with the same peer strategy.");
      assert.equal((await client.query("SELECT * FROM strategy_monthly_return_correlation")).rowCount,3);
    }
    await client.query(readFileSync("db/migrations/019_asset_result_correlation_uniqueness.sql","utf8"));
    assert.equal((await client.query("SELECT * FROM strategy_monthly_return_correlation")).rowCount,3,"Repeating the correction preserves measured correlations.");
    const start=management.indexOf("async function operatorResultStatusDecision(");
    const end=management.indexOf("function defaultControlState()",start);
    const refreshes=[];
    let membershipLocked=false;
    const transactionClient={query:async(sql,params)=>{
      if (sql==="BEGIN") membershipLocked=false;
      if (sql.includes("FROM strategy WHERE strategy_id=$1 FOR UPDATE")) assert.ok(membershipLocked,"Result decisions must acquire the membership lock before the parent row lock.");
      return client.query(sql==="BEGIN" ? "SAVEPOINT result_decision" : sql==="COMMIT" ? "RELEASE SAVEPOINT result_decision" : sql==="ROLLBACK" ? "ROLLBACK TO SAVEPOINT result_decision" : sql,params);
    },end:async()=>{}};
    const decide=vm.runInNewContext(`${management.slice(start,end)}\noperatorResultStatusDecision`,{
      dbClient:async()=>transactionClient,resolveResultCondition,assetResultKey,conditionArtifactPaths,
      lockPortfolioRebalanceMembership:async db=>{await lockPortfolioRebalanceMembership(db);membershipLocked=true;},
      localWorkRoot:root,validationError:message=>new Error(message),controlConflict:message=>new Error(message),
      normalizeIsoUtc:value=>new Date(value).toISOString(),nowIso:()=>new Date().toISOString(),
      idFromParts:(prefix,parts)=>`${prefix}_${sourceHash(parts.join("|")).slice(0,24)}`,jsonb:JSON.stringify,
      recomputePortfolioMonthlyReturnCorrelations:async()=>{},enqueuePortfolioEvidenceRefresh:request=>{refreshes.push(request);return{scheduled:true};}
    });
    const decision={condition_id:"eur",variant_id:"v1",previous_status:"under_review",expected_source_sha256:hash,new_status:"active",reason:"Review exact asset evidence.",approved_by:"contract_test"};
    await assert.rejects(decide("idea",{...decision,expected_source_sha256:"stale"},{}),/changed/);
    const approved=await decide("idea",decision,{});
    assert.equal(approved.condition_id,"eur");assert.equal(approved.idea_status,"active");
    assert.equal(refreshes[0].conditionId,"eur");assert.equal(refreshes[0].sourceSha256,hash);
    assert.equal((await client.query("SELECT result_status FROM strategy_condition WHERE condition_id='gold'")).rows[0].result_status,"under_review");
    await client.query("UPDATE strategy SET research_stopped=true WHERE strategy_id='idea'");
    await assert.rejects(decide("idea",{...decision,condition_id:"gold"},{}),/Restart/);
    await client.query("UPDATE strategy SET research_stopped=false WHERE strategy_id='idea'");
    await client.query("UPDATE strategy_condition SET result_status='rejected' WHERE condition_id='eur'");
    assert.equal((await client.query("SELECT result_status FROM strategy_condition WHERE condition_id='gold'")).rows[0].result_status,"under_review");
    await client.query("INSERT INTO strategy(strategy_id,name,current_variant_id,current_status,strategy_family) VALUES('wrapper','Portfolio','wrapper-v1','active','portfolio_ea')");
    await client.query("INSERT INTO strategy_variant(variant_id,strategy_id,mq5_cos_uri,mq5_sha256) VALUES('wrapper-v1','wrapper','cos://test/wrapper',$1)",[hash]);
    await client.query(`INSERT INTO strategy_condition(condition_id,strategy_id,variant_id,asset,timeframe,status,final_mq5_cos_uri,final_mq5_sha256)
      VALUES('wrapper-c','wrapper','wrapper-v1','PORTFOLIO','MULTI','stored_for_review','cos://test/wrapper',$1)`,[hash]);
    await client.query(`INSERT INTO run(run_id,strategy_id,variant_id,run_type,symbol,timeframe,from_date,to_date,model,status)
      VALUES('run-wrapper','wrapper','wrapper-v1','weekly_refresh','BTCUSD','M5','2020-01-01',current_date,'ohlc','completed')`);
    await client.query(`INSERT INTO metric_snapshot(metric_snapshot_id,run_id,strategy_id,variant_id,window_label,profit_factor,trade_count,robust_factor,metrics_json)
      VALUES('metric-wrapper','run-wrapper','wrapper','wrapper-v1','portfolio',1.8,500,20,'{}')`);
    await client.query(`INSERT INTO strategy_monthly_return_series(series_id,strategy_id,variant_id,source_run_id,to_date,month_count)
      VALUES('series-wrapper','wrapper','wrapper-v1','run-wrapper',current_date,24)`);
    assert.equal(await evidenceCondition(client,{strategy_id:'wrapper',variant_id:'wrapper-v1',run_id:'run-wrapper'}),null,"Compiled portfolio evidence stays on its existing wrapper identity.");
    const wrapperCards=await client.query(resultGallery,[...parameters.slice(0,8),'portfolio_ea',null]);
    assert.equal(wrapperCards.rowCount,1);assert.equal(wrapperCards.rows[0].run_id,'run-wrapper');
    assert.equal(Number(wrapperCards.rows[0].profit_factor),1.8);
    await client.query(readFileSync("db/migrations/016_independent_asset_results.sql","utf8"));
    assert.equal((await client.query("SELECT * FROM strategy_asset_result WHERE strategy_id='idea'")).rowCount,2,"Migration is repeatable without reselecting assets.");
    const toolSource=readFileSync("openclaw/plugins/tiro-tools/server.mjs","utf8");
    const lifecycleAuditSql=toolSource.match(/const lifecycleMismatches = await client.query\(\s*`([\s\S]*?)`\s*\)/)[1];
    await client.query("SAVEPOINT lifecycle_audit_contract");
    await client.query("UPDATE strategy SET current_status='rejected' WHERE strategy_id='idea'");
    await client.query("UPDATE strategy_condition SET result_status='rejected' WHERE strategy_id='idea' AND result_selected");
    assert.ok(!(await client.query(lifecycleAuditSql)).rows.some(row=>row.strategy_id==='idea'),"Reviewed rejection of all selected assets is consistent with a rejected idea.");
    await client.query("UPDATE strategy_condition SET result_status='under_review' WHERE condition_id='gold'");
    assert.ok((await client.query(lifecycleAuditSql)).rows.some(row=>row.strategy_id==='idea'),"A genuine pending review on a rejected idea must still be flagged.");
    await client.query("UPDATE strategy SET research_stopped=true WHERE strategy_id='idea'");
    assert.ok(!(await client.query(lifecycleAuditSql)).rows.some(row=>row.strategy_id==='idea'),"Explicit operator stops are not active research lifecycle failures.");
    await client.query("ROLLBACK TO SAVEPOINT lifecycle_audit_contract");
  } finally { await client.query("ROLLBACK"); await client.end(); }
}
console.log(JSON.stringify({ok:true,checks:["frozen_source","isolated_artifacts","timeframe_cohorts","exact_identity",...(process.argv.includes("--db")?["review_active_continuation","operator_stop","separate_results","same_parent_correlation","repeatable_migration"]:[])]}));
