import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import pg from "pg";
import { generalIdeaName, strategyNameWithConflictSuffix } from "../../services/strategy_results.mjs";

for (const name of ["slipStreak_USDJPY_H1(Vincent)","slipStreak(Vincent)_USDJPY_H1",
  "slipStreak_USDJPY_H1(Vincent)__ABCDEF12"]) {
  assert.equal(generalIdeaName({strategy_name:name,intended_asset:"USDJPY"}),"slipStreak(Vincent)");
}
assert.equal(generalIdeaName({strategy_name:"ABC(V1)_EURUSD_H1",intended_asset:"EURUSD"}),"ABC(V1)");
assert.equal(generalIdeaName({strategy_name:"ABC_EURUSD_H1",intended_asset:"EURUSD"}),"ABC");
assert.equal(generalIdeaName({strategy_name:"ABC_EURUSD_H1(Vincent2)",intended_asset:"EURUSD"}),"ABC");
assert.equal(generalIdeaName({strategy_name:"ABC_EURUSD_H1(vincent)",intended_asset:"EURUSD"}),"ABC(vincent)");
assert.equal(generalIdeaName({strategy_name:"Custom(Vincent)"}),"Custom(Vincent)");

for (const length of [5,170,175,180,250]) {
  const name="A".repeat(length)+"(Vincent)";
  const resolved=strategyNameWithConflictSuffix(name,"duplicate",1);
  assert.match(resolved,/\(Vincent\)__[A-F0-9]{8}$/);
  assert.equal((resolved.match(/\(Vincent\)/g) || []).length,1);
  assert.ok(resolved.length<=190);
  assert.equal(resolved,strategyNameWithConflictSuffix(name,"duplicate",1));
  assert.notEqual(resolved,strategyNameWithConflictSuffix(name,"other-duplicate",1));
}
const oldHash=createHash("sha256").update("duplicate:1").digest("hex").slice(0,8).toUpperCase();
assert.equal(strategyNameWithConflictSuffix("Unattributed","duplicate",1),`Unattributed__${oldHash}`);

if (process.argv.includes("--db")) {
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
    const schema=`tiro_author_naming_${Date.now()}`;
    await db.query(`CREATE SCHEMA ${schema}`);
    await db.query(`SET LOCAL search_path TO ${schema}`);
    await db.query(readFileSync("db/migrations/001_initial_schema.sql","utf8"));
    await db.query("CREATE UNIQUE INDEX author_name_unique ON strategy(lower(btrim(name)))");
    const legacyId="legacy-author";
    const legacyHash=createHash("md5").update(legacyId).digest("hex").slice(0,12);
    const fixtures=[
      ["first","slipStreak","slipStreak_XAUUSD_H1(Vincent)","XAUUSD","breakout"],
      ["duplicate","slipStreak__E51E608E","slipStreak_USDJPY_H1(Vincent)","USDJPY","breakout"],
      [legacyId,`IBS_${legacyHash}`,"IBS(Vincent)_USDJPY_H1","USDJPY","breakout"],
      ["existing","IBS(Vincent)","IBS(Vincent)_XAUUSD_H1","XAUUSD","breakout"],
      ["custom","OperatorRename","Old_USDJPY_H1(Vincent)","USDJPY","breakout"],
      ["unattributed","Anonymous","Anonymous_USDJPY_H1","USDJPY","breakout"],
      ["portfolio","Portfolio","Portfolio_USDJPY_H1(Vincent)","USDJPY","portfolio_ea"],
      ["near-match","Near","Near_USDJPY_H1(Vincent2)","USDJPY","breakout"],
      ["collision-owner","Other(Vincent)","Other(Vincent)_EURUSD_H1","EURUSD","breakout"],
      ["collision","Other","Other_USDJPY_H1(Vincent)","USDJPY","breakout"]
    ];
    for (const [id,name,original,asset,family] of fixtures) {
      await db.query("INSERT INTO strategy(strategy_id,name,current_variant_id,strategy_family) VALUES($1,$2,$1||'-V1',$3)",[id,name,family]);
      await db.query(`INSERT INTO strategy_variant(variant_id,strategy_id,strategy_name,intended_asset,mq5_cos_uri,mq5_sha256)
        VALUES($1||'-V1',$1,$2,$3,'cos://original/source','original-source-hash')`,[id,original,asset]);
    }
    const variantsBefore=(await db.query("SELECT * FROM strategy_variant ORDER BY variant_id")).rows;
    const migration=readFileSync("db/migrations/021_preserve_strategy_author_marker.sql","utf8");
    await db.query(migration);
    const names=new Map((await db.query("SELECT strategy_id,name FROM strategy")).rows.map(row=>[row.strategy_id,row.name]));
    assert.equal(names.get("first"),"slipStreak(Vincent)");
    assert.equal(names.get("duplicate"),"slipStreak(Vincent)__E51E608E");
    assert.equal(names.get(legacyId),`IBS(Vincent)_${legacyHash}`);
    assert.match(names.get("collision"),/^Other\(Vincent\)__[A-F0-9]{8}$/);
    for (const id of ["existing","custom","unattributed","portfolio","near-match","collision-owner"]) {
      assert.equal(names.get(id),fixtures.find(row=>row[0]===id)[1]);
    }
    assert.deepEqual((await db.query("SELECT * FROM strategy_variant ORDER BY variant_id")).rows,variantsBefore,
      "Original source names, artifact hashes, and variant identities remain intact.");
    assert.equal((await db.query("SELECT * FROM workflow_event")).rowCount,4);
    await db.query(migration);
    assert.deepEqual(new Map((await db.query("SELECT strategy_id,name FROM strategy")).rows.map(row=>[row.strategy_id,row.name])),names);
    assert.equal((await db.query("SELECT * FROM workflow_event")).rowCount,4,"Repeated migration creates no duplicate history.");
  } finally {
    await db.query("ROLLBACK");
    await db.end();
  }
}
console.log(JSON.stringify({ok:true,checks:["author_preservation","conflict_suffix","long_names",
  ...(process.argv.includes("--db")?["legacy_repair","attribution_scope","name_collision","source_preservation","repeatable_migration"]:[])]}));
