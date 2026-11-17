import assert from "node:assert/strict";
import { mkdtempSync, mkdirSync, readFileSync, writeFileSync, unlinkSync, rmdirSync, realpathSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname, sep } from "node:path";
import { spawnSync } from "node:child_process";
import vm from "node:vm";
import pg from "pg";
import { originalIdeaSummary } from "../../services/idea_summary.mjs";
import { createIdeaSourceDownloads, eligibleIdeaSourcesSql, sourceZip } from "../../services/management_api/idea_source_downloads.mjs";
import { conditionArtifactPaths, sourceHash } from "../../services/strategy_results.mjs";

assert.equal(originalIdeaSummary({parameter_manifest:{research_plan:{hypothesis:"Original market mechanism."}},logic_summary:"Latest EURUSD adaptation."}),"Original market mechanism.");
assert.equal(originalIdeaSummary({hypothesis:"Manual frontend .mq5 upload.",logic_summary:"Manual strategy's trading logic."}),"Manual strategy's trading logic.");
assert.throws(()=>sourceZip([{name:"../bad.mq5",body:""}]),/filename/);
const root=realpathSync(mkdtempSync(join(tmpdir(),"tiro-idea-sources-")));
const files=[],dirs=new Set();
const firstBody=Buffer.from("// EURUSD original source\nvoid OnTick(){}\n");
const secondBody=Buffer.from("// USDJPY source — exact Unicode and CRLF\r\nvoid OnTick(){}\r\n");
const sources=[
  {strategy_id:"idea",variant_id:"v1",condition_id:"eur",asset:"EURUSD",timeframe:"H1",uri:"cos://test/eur.mq5",sha256:sourceHash(firstBody)},
  {strategy_id:"idea",variant_id:"v2",condition_id:"yen",asset:"USDJPY",timeframe:"M30",uri:"cos://test/yen.mq5",sha256:sourceHash(secondBody)}
];
function fixture(result,body) {
  const path=conditionArtifactPaths(root,result.strategy_id,result.variant_id,result.condition_id,result.sha256).source;
  let dir=dirname(path);while(dir!==root){dirs.add(dir);dir=dirname(dir);}
  mkdirSync(dirname(path),{recursive:true});writeFileSync(path,body);files.push(path);return path;
}
let eligible=sources,uploads=0,downloads=0;
const cache=new Map(),uploaded=[];
const db={query:async(sql,args)=>{
  if(sql===eligibleIdeaSourcesSql)return {rows:eligible};
  if(sql.startsWith("SELECT uri FROM artifact"))return {rows:cache.has(args[0])?[{uri:cache.get(args[0])}]:[]};
  if(sql.startsWith("INSERT INTO artifact")){cache.set(args[0],args[2]);return {rows:[]};}
  throw Error("Unexpected query");
}};
const downloadText=async uri=>{downloads++;return uri===sources[0].uri?firstBody.toString():secondBody.toString();};
const uploadBuffer=async payload=>{uploads++;uploaded.push(payload);return {cos_uri:"cos://test/"+payload.key};};
const apply=createIdeaSourceDownloads({localWorkRoot:root,downloadText,uploadBuffer});
const row=()=>({strategy_id:"idea",strategy_name:"SharedIdea",strategy_family:"momentum",artifact:"cos://test/stale-draft.mq5"});
try {
  fixture(sources[0],firstBody);const secondPath=fixture(sources[1],secondBody);
  const rows=[row()];await apply(db,rows);
  assert.equal(rows[0].artifact_kind,"source_bundle");assert.equal(rows[0].artifact_count,2);assert.match(rows[0].artifact,/\.zip$/);
  assert.equal(uploads,1);assert.equal(downloads,0);
  const python=spawnSync("python",["-c",`import sys,io,base64,zipfile,json,hashlib
z=zipfile.ZipFile(io.BytesIO(base64.b64decode(sys.stdin.read())))
assert z.testzip() is None
manifest=json.loads(z.read('manifest.json'))
assert len(manifest['sources'])==2 and len(z.namelist())==3
for source in manifest['sources']:
 assert source['asset']+'_'+source['timeframe'] in source['filename']
 assert hashlib.sha256(z.read(source['filename'])).hexdigest()==source['sha256']
print('ZIP readable; source bytes and manifest match.')`],{input:uploaded[0].body.toString("base64"),encoding:"utf8"});
  assert.equal(python.status,0,python.stderr);
  await apply(db,[row()]);assert.equal(uploads,1,"Repeated reads reuse the stored archive.");
  const restarted=createIdeaSourceDownloads({localWorkRoot:root,downloadText,uploadBuffer});
  await restarted(db,[row()]);assert.equal(uploads,1,"Archive caching survives API restarts.");
  eligible=[sources[0]];const single=[row()];await apply(db,single);
  assert.equal(single[0].artifact,sources[0].uri);assert.equal(single[0].artifact_kind,"mq5_source");
  eligible=[];const empty=[row()];await apply(db,empty);assert.equal(empty[0].artifact,null);
  const wrapper=[{...row(),strategy_family:"portfolio_ea"}];await apply(db,wrapper);assert.equal(wrapper[0].artifact,"cos://test/stale-draft.mq5");
  const legacyWrapper=[{...row(),strategy_id:"PORTFOLIO-LEGACY",strategy_family:undefined}];
  await apply(db,legacyWrapper);assert.equal(legacyWrapper[0].artifact,"cos://test/stale-draft.mq5");
  eligible=sources;
  const concurrent=createIdeaSourceDownloads({localWorkRoot:root,downloadText,uploadBuffer});cache.clear();
  await Promise.all([concurrent(db,[row()]),concurrent(db,[row()])]);assert.equal(uploads,2,"Concurrent reads build one archive.");
  const changedBody=Buffer.from("// changed approved result\nvoid OnTick(){}\n");
  const changed={...sources[1],sha256:sourceHash(changedBody)};fixture(changed,changedBody);eligible=[sources[0],changed];
  await apply(db,[row()]);assert.equal(uploads,3,"Changed selected sources create a fresh archive.");
  writeFileSync(secondPath,"corrupt");cache.clear();eligible=sources;
  const fail=createIdeaSourceDownloads({localWorkRoot:root,downloadText:async()=>"incorrect source",uploadBuffer});
  const invalid=[row()];await fail(db,invalid);assert.equal(invalid[0].artifact,null);assert.equal(invalid[0].artifact_status,"unavailable");
  assert.equal(uploads,3,"An incomplete or corrupt archive is never uploaded.");
  let releaseUpload,finishStorage;
  const uploadGate=new Promise(resolve=>{releaseUpload=resolve;});
  const stored=new Promise(resolve=>{finishStorage=resolve;});
  const requestDb={query:async(sql,args)=>{
    assert.ok(!sql.startsWith("INSERT INTO artifact"),"A background upload must not use the request's DB connection.");
    return db.query(sql,args);
  }};
  const background=createIdeaSourceDownloads({localWorkRoot:root,downloadText,prepareWaitMs:5,
    uploadBuffer:async payload=>{await uploadGate;return uploadBuffer(payload);},
    openArtifactClient:async()=>({query:db.query,end:async()=>finishStorage()})});
  const pending=[row()];await background(requestDb,pending);
  assert.equal(pending[0].artifact,null);assert.equal(pending[0].artifact_status,"preparing");
  releaseUpload();await stored;
  const completed=[row()];await background(requestDb,completed);
  assert.equal(completed[0].artifact_kind,"source_bundle");assert.equal(completed[0].artifact_status,"ready");
} finally {
  for(const path of files){assert.ok(realpathSync(path).startsWith(root+sep));unlinkSync(path);}
  for(const dir of [...dirs].sort((a,b)=>b.length-a.length))rmdirSync(dir);
  rmdirSync(root);
}

if(process.argv.includes("--db")) {
  process.loadEnvFile(".env");const d=process.env.POSTGRES_DSN;
  const v=Object.fromEntries(d.replace(/^pgsql:(?:\/\/)?/i,"").split(";").filter(Boolean).map(x=>{const i=x.indexOf("=");return[x.slice(0,i),x.slice(i+1)];}));
  const client=new pg.Client(/^postgres(?:ql)?:\/\//.test(d)?{connectionString:d}:{host:v.host,port:Number(v.port||5432),database:v.dbname,user:v.user,password:v.password});
  await client.connect();
  try {
    const schema=`tiro_idea_table_${Date.now()}`;
    await client.query("BEGIN");await client.query(`CREATE SCHEMA ${schema}`);
    await client.query(`SET LOCAL search_path TO ${schema}`);
    for(const file of ["001_initial_schema.sql","005_portfolio_ea_strategy.sql","016_independent_asset_results.sql"])await client.query(readFileSync("db/migrations/"+file,"utf8"));
    await client.query("INSERT INTO strategy(strategy_id,name,strategy_family,logic_summary) VALUES('idea','SharedIdea','momentum','Latest asset explanation')");
    await client.query(`INSERT INTO strategy_variant(variant_id,strategy_id,mq5_cos_uri,mq5_sha256,parameter_manifest_json)
      VALUES('v1','idea','','','{"research_plan":{"hypothesis":"Original mechanism shared across assets."}}')`);
    await client.query(readFileSync("db/migrations/018_original_idea_summary.sql","utf8"));
    await client.query("UPDATE strategy SET logic_summary='New variant asset-specific description' WHERE strategy_id='idea'");
    await client.query(readFileSync("db/migrations/018_original_idea_summary.sql","utf8"));
    assert.equal((await client.query("SELECT hypothesis FROM strategy")).rows[0].hypothesis,"Original mechanism shared across assets.");
    for(const [id,asset,status,approved] of [["eur","EURUSD","active",true],["yen","USDJPY","under_review",false],["gold","XAUUSD","retired",true]]) {
      const sha=sourceHash(asset==="USDJPY" ? secondBody : firstBody);
      await client.query(`INSERT INTO strategy_condition(condition_id,strategy_id,variant_id,asset,timeframe,status,result_selected,result_status,final_mq5_cos_uri,final_mq5_sha256,result_source_verification_json)
        VALUES($1,'idea','v1',$2,'H1','stored_for_review',true,$3,'cos://test/'||$1,$4,jsonb_build_object('approved',$5::boolean,'source_sha256',$4::text))`,[id,asset,status,sha,approved]);
    }
    assert.deepEqual((await client.query(eligibleIdeaSourcesSql,[["idea"]])).rows.map(x=>x.asset),["EURUSD"]);
    await client.query("UPDATE strategy_condition SET result_source_verification_json=jsonb_set(result_source_verification_json,'{approved}','true') WHERE condition_id='yen'");
    assert.equal((await client.query(eligibleIdeaSourcesSql,[["idea"]])).rowCount,2);
    const server=readFileSync("services/management_api/server.mjs","utf8");
    const pipeline=vm.runInNewContext(server.match(/const strategyPipelineSql = (`[\s\S]*?`);/)[1]);
    assert.equal((await client.query(pipeline,[20])).rows[0].summary,"Original mechanism shared across assets.");
    let sqlUploads=0;
    const sqlDownloads=createIdeaSourceDownloads({localWorkRoot:root,
      downloadText:async uri=>(uri.endsWith('/eur') ? firstBody : secondBody).toString(),
      uploadBuffer:async()=>{sqlUploads++;return {cos_uri:"cos://test/sql-bundle.zip"};}});
    const sqlRows=(await client.query(pipeline,[20])).rows;await sqlDownloads(client,sqlRows);
    assert.equal(sqlRows[0].strategy_family,"momentum");
    assert.equal(sqlRows[0].artifact,"cos://test/sql-bundle.zip");
    assert.equal((await client.query("SELECT kind,temporary FROM artifact")).rows[0].kind,"source_bundle");
    await sqlDownloads(client,(await client.query(pipeline,[20])).rows);assert.equal(sqlUploads,1);
    await client.query(`UPDATE strategy_condition SET result_metadata_json=jsonb_build_object('logic_summary',asset||' finalized description.') WHERE condition_id IN ('eur','yen')`);
    const gallery=vm.runInNewContext(server.match(/const strategyPerformanceGallerySql = (`[\s\S]*?`);/)[1]);
    const start=server.indexOf("function assetGallerySql()"),end=server.indexOf("const assetGalleryCountSql",start);
    const assetGallery=vm.runInNewContext(`${server.slice(start,end)}\nassetGallerySql()`,{strategyPerformanceGallerySql:gallery});
    const assetCards=(await client.query(assetGallery,[["active","under_review"],"2020-01-01",new Date().toISOString().slice(0,10),20,null,0,false,false,"individual",null])).rows;
    assert.equal(assetCards.find(x=>x.condition_id==='eur').logic_summary,"EURUSD finalized description.");
    assert.equal(assetCards.find(x=>x.condition_id==='yen').logic_summary,"USDJPY finalized description.");
    await client.query("UPDATE strategy SET research_stopped=true WHERE strategy_id='idea'");
    assert.equal((await client.query(eligibleIdeaSourcesSql,[["idea"]])).rowCount,0);
  } finally {await client.query("ROLLBACK");await client.end();}
}
console.log(JSON.stringify({ok:true,stable_summary:true,verified_source_selection:true,zip_reader_verified:true,durable_cache:true,concurrent_build_deduplication:true,corrupt_source_blocked:true,bounded_background_preparation:true,portfolio_wrapper_preserved:true}));
