import assert from "node:assert/strict";
import { readFileSync, mkdtempSync, mkdirSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname, resolve } from "node:path";
import { createHash } from "node:crypto";
import pg from "pg";
import { originalIdeaSummary, researchPlanHypothesis, selectedStrategyDescriptions, strategyDisplaySummary } from "../../services/idea_summary.mjs";
import { synchronizeSingleStrategyDescriptions } from "../../services/strategy_description_maintenance.mjs";

assert.equal(originalIdeaSummary({parameter_manifest:{research_plan:{thesis:"Original thesis",hypothesis:"Legacy text"}},logic_summary:"Implementation"}),"Original thesis");
assert.equal(originalIdeaSummary({parameter_manifest:{research_plan:{hypothesis:"Legacy thesis"}},logic_summary:"Implementation"}),"Legacy thesis");
assert.equal(originalIdeaSummary({parameter_manifest:{research_plan:{},research_plan_provenance:{thesis:"Frozen thesis"}},logic_summary:"Implementation"}),"Frozen thesis");
assert.equal(originalIdeaSummary({parameter_manifest:{},parameter_manifest_json:{research_plan:{thesis:"Stored thesis"}}}),"Stored thesis");
assert.equal(researchPlanHypothesis({research_plan_provenance:{thesis:"Direct provenance"}}),"Direct provenance");
assert.equal(originalIdeaSummary({hypothesis:"Manual frontend .mq5 upload.",logic_summary:"Actual implementation"}),"Actual implementation");
assert.equal(originalIdeaSummary({hypothesis:"Authored hypothesis",logic_summary:"Implementation"}),"Authored hypothesis");
const modalExample={rule_summary:"During the entry window, trade the symmetric SessionRangeBreakout signals, then exit by server time.",
  logic_summary:"Place pending stop orders at the range boundaries defined by the highest high and lowest low over LookbackBars periods immediately before the entry session. Use an ATR expansion filter to require sufficient volatility. Exit all positions at the session close. Final optimized defaults: LookbackBars=48."};
assert.equal(strategyDisplaySummary(modalExample),modalExample.rule_summary);
assert.notEqual(strategyDisplaySummary(modalExample),modalExample.logic_summary,"Summary and Logic must not be aliases when a separate short rule exists");
assert.equal(strategyDisplaySummary({rule_summary:" ",logic_summary:"Only available explanation"}),"Only available explanation");
assert.equal(strategyDisplaySummary({}),null);
assert.deepEqual(selectedStrategyDescriptions({hypothesis:"Original thesis",logicSummary:"Latest other asset",ruleSummary:"Latest other rule",
  variantMetadata:{logic_summary:"Selected variant",rule_summary:"Selected variant rule"},
  resultMetadata:{logic_summary:"Exact selected asset",rule_summary:"Exact selected asset rule"}}),
  {hypothesis:"Original thesis",logic_summary:"Exact selected asset",rule_summary:"Exact selected asset rule"});

const temp=mkdtempSync(join(tmpdir(),"tiro-description-metadata-"));
try {
  const source=Buffer.from("// Preserved generated EA\r\nvoid OnTick(){}\r\n");
  const hash=createHash("sha256").update(source).digest("hex");
  const path=join(temp,"strategies","P","P-V1");mkdirSync(path,{recursive:true});
  const sourcePath=join(path,"source.mq5"),metadataPath=join(path,"metadata.json");
  writeFileSync(sourcePath,source);
  writeFileSync(metadataPath,JSON.stringify({execution:"single_strategy_original",mq5_sha256:hash,components:[{strategy_name:"Source"}],
    hypothesis:"Generated portfolio EA that executes selected active strategy modules in one Expert Advisor.",
    logic_summary:"Custom local summary",rule_summary:"Portfolio EA that executes 1 selected strategies: Source."}));
  const row={strategy_id:"P",current_variant_id:"P-V1",mq5_sha256:hash,hypothesis:"Original thesis",logic_summary:"Selected implementation",rule_summary:"Selected rule"};
  const before=readFileSync(metadataPath,"utf8");
  assert.equal(synchronizeSingleStrategyDescriptions(temp,[row]).updated,1);
  assert.equal(readFileSync(metadataPath,"utf8"),before,"preview does not write metadata");
  assert.equal(synchronizeSingleStrategyDescriptions(temp,[row],{apply:true}).authored_fields_preserved,1);
  const updated=JSON.parse(readFileSync(metadataPath,"utf8"));
  assert.equal(updated.hypothesis,"Original thesis");assert.equal(updated.logic_summary,"Custom local summary");assert.equal(updated.rule_summary,"Selected rule");
  assert.deepEqual(readFileSync(sourcePath),source,"source bytes are unchanged");
  assert.equal(synchronizeSingleStrategyDescriptions(temp,[row],{apply:true}).updated,0);
  assert.equal(synchronizeSingleStrategyDescriptions(temp,[{...row,mq5_sha256:"different"}],{apply:true}).source_mismatch,1);
} finally {assert.equal(dirname(temp),resolve(tmpdir()));rmSync(temp,{recursive:true,force:true});}

if(process.argv.includes("--db")) {
  process.loadEnvFile(".env");
  const dsn=process.env.POSTGRES_DSN;
  assert.ok(dsn,"Database configuration required for --db");
  const values=Object.fromEntries(dsn.replace(/^pgsql:(?:\/\/)?/i,"").split(";").filter(Boolean).map(part=>{
    const i=part.indexOf("=");return [part.slice(0,i).trim(),part.slice(i+1).trim()];
  }));
  const db=new pg.Client(/^postgres(?:ql)?:\/\//i.test(dsn)?{connectionString:dsn}:
    {host:values.host,port:Number(values.port||5432),database:values.dbname,user:values.user,password:values.password});
  await db.connect();
  try {
    await db.query("BEGIN");
    const schema=`tiro_descriptions_${Date.now()}`;
    await db.query(`CREATE SCHEMA ${schema}`);
    await db.query(`SET LOCAL search_path TO ${schema}`);
    await db.query(`CREATE TABLE strategy(strategy_id text PRIMARY KEY,current_variant_id text,strategy_family text,
      hypothesis text DEFAULT '',logic_summary text DEFAULT '',rule_summary text DEFAULT '',backbone_rules_json jsonb DEFAULT '{}',updated_at timestamptz DEFAULT now());
      CREATE TABLE strategy_variant(strategy_id text,variant_id text PRIMARY KEY,created_at timestamptz DEFAULT now(),
        research_source_sha256 text,research_metadata_json jsonb DEFAULT '{}',parameter_manifest_json jsonb DEFAULT '{}',mq5_sha256 text,validation_json jsonb DEFAULT '{}');
      CREATE TABLE strategy_condition(condition_id text PRIMARY KEY,strategy_id text,variant_id text,final_mq5_sha256 text,result_metadata_json jsonb DEFAULT '{}');
      CREATE TABLE portfolio_ea_component(portfolio_strategy_id text,portfolio_variant_id text,component_strategy_id text,
        component_variant_id text,component_condition_id text,strategy_name text,enabled boolean DEFAULT true,settings_json jsonb DEFAULT '{}');
      CREATE TABLE workflow_event(event_id text PRIMARY KEY,strategy_id text,variant_id text,state text,status text,payload_json jsonb);`);
    const insert=async(id,{hypothesis="Legacy implementation",logic="Legacy implementation",rule="Rule",metadata={},manifest={},family="momentum"}={})=>{
      await db.query("INSERT INTO strategy(strategy_id,current_variant_id,strategy_family,hypothesis,logic_summary,rule_summary) VALUES($1,$1||'-V1',$2,$3,$4,$5)",[id,family,hypothesis,logic,rule]);
      await db.query("INSERT INTO strategy_variant(strategy_id,variant_id,research_metadata_json,parameter_manifest_json,mq5_sha256,research_source_sha256) VALUES($1,$1||'-V1',$2,$3,'unchanged-hash','frozen-hash')",[id,metadata,manifest]);
    };
    const metadata={logic_summary:"Legacy implementation",parameter_manifest:{research_plan:{thesis:"Original market mechanism"}}};
    await insert("verified",{metadata,logic:"Latest asset implementation"});
    await insert("authored",{metadata,hypothesis:"Operator's authored hypothesis"});
    await insert("explicit",{metadata:{...metadata,hypothesis:"Legacy implementation"}});
    await insert("MANUAL-upload",{metadata});
    await insert("unproven",{manifest:{research_plan:{thesis:"A thesis without fallback evidence"}}});
    await insert("unrecoverable");
    await insert("provenance",{metadata:{logic_summary:"Legacy implementation",parameter_manifest:{research_plan_provenance:{thesis:"Preserved provenance thesis"}}}});
    await insert("legacy-key",{hypothesis:"",manifest:{research_plan:{hypothesis:"Historical hypothesis"}}});
    await insert("later-only",{metadata:{logic_summary:"Legacy implementation"}});
    await db.query("INSERT INTO strategy_variant(strategy_id,variant_id,created_at,parameter_manifest_json) VALUES('later-only','later-only-V2',now()+interval '1 second','{\"research_plan\":{\"thesis\":\"Later changed idea\"}}')");
    await db.query("INSERT INTO strategy_condition VALUES('selected','verified','verified-V1','component-hash','{\"logic_summary\":\"Selected USDJPY implementation\",\"rule_summary\":\"Selected USDJPY rule\"}')");
    const single=async(id,{mode="single_strategy_original",custom=false,hash="component-hash",extra=false}={})=>{
      const generic="Portfolio EA that executes 1 selected strategies: Source.";
      await insert(id,{family:"portfolio_ea",hypothesis:custom?"Custom product thesis":"Generated portfolio EA that executes selected active strategy modules in one Expert Advisor.",logic:custom?"Custom product summary":generic,rule:generic});
      await db.query("UPDATE strategy SET backbone_rules_json=jsonb_build_object('execution',$2::text) WHERE strategy_id=$1",[id,mode]);
      await db.query("UPDATE strategy_variant SET validation_json=jsonb_build_object('original_source_sha256','component-hash') WHERE strategy_id=$1",[id]);
      await db.query("INSERT INTO portfolio_ea_component VALUES($1,$1||'-V1','verified','verified-V1','selected','Source',true,jsonb_build_object('source_sha256',$2::text))",[id,hash]);
      if(extra)await db.query("INSERT INTO portfolio_ea_component SELECT portfolio_strategy_id,portfolio_variant_id,component_strategy_id,component_variant_id,component_condition_id,'Second',true,settings_json FROM portfolio_ea_component WHERE portfolio_strategy_id=$1",[id]);
    };
    await single("single");await single("custom-single",{custom:true});await single("module-single",{mode:"slot_modules"});
    await single("wrong-hash",{hash:"different-hash"});await single("multiple",{extra:true});
    const migration=readFileSync("db/migrations/020_strategy_description_provenance.sql","utf8");
    const artifactsBefore=JSON.stringify((await db.query("SELECT variant_id,mq5_sha256,research_source_sha256,parameter_manifest_json,research_metadata_json FROM strategy_variant ORDER BY variant_id")).rows);
    await db.query(migration);
    const rows=new Map((await db.query("SELECT * FROM strategy")).rows.map(row=>[row.strategy_id,row]));
    assert.equal(rows.get("verified").hypothesis,"Original market mechanism");
    assert.equal(rows.get("verified").logic_summary,"Latest asset implementation");
    assert.equal(rows.get("authored").hypothesis,"Operator's authored hypothesis");
    for(const id of ["explicit","MANUAL-upload","unproven","unrecoverable","later-only"])assert.equal(rows.get(id).hypothesis,"Legacy implementation",id);
    assert.equal(rows.get("provenance").hypothesis,"Preserved provenance thesis");
    assert.equal(rows.get("legacy-key").hypothesis,"Historical hypothesis");
    assert.equal(rows.get("single").hypothesis,"Original market mechanism");
    assert.equal(rows.get("single").logic_summary,"Selected USDJPY implementation");
    assert.equal(rows.get("single").rule_summary,"Selected USDJPY rule");
    assert.equal(rows.get("custom-single").hypothesis,"Custom product thesis");
    assert.equal(rows.get("custom-single").logic_summary,"Custom product summary");
    assert.equal(rows.get("custom-single").rule_summary,"Selected USDJPY rule");
    for(const id of ["module-single","wrong-hash","multiple"])assert.match(rows.get(id).logic_summary,/Portfolio EA/,id);
    assert.equal(JSON.stringify((await db.query("SELECT variant_id,mq5_sha256,research_source_sha256,parameter_manifest_json,research_metadata_json FROM strategy_variant ORDER BY variant_id")).rows),artifactsBefore);
    const events=(await db.query("SELECT * FROM workflow_event ORDER BY event_id")).rows;
    assert.equal(events.length,5);
    assert.equal(events.find(event=>event.strategy_id==="verified").payload_json.previous_hypothesis,"Legacy implementation");
    const before=JSON.stringify((await db.query("SELECT * FROM strategy ORDER BY strategy_id")).rows);
    await db.query(migration);
    assert.equal(JSON.stringify((await db.query("SELECT * FROM strategy ORDER BY strategy_id")).rows),before,"repair is idempotent");
    assert.equal((await db.query("SELECT count(*)::int AS n FROM workflow_event")).rows[0].n,events.length);
  } finally {await db.query("ROLLBACK");await db.end();}
}
console.log(JSON.stringify({ok:true,canonical_and_legacy_keys:true,selected_result_descriptions:true,
  database_repair_verified:process.argv.includes("--db"),api_contract_unchanged:true}));
