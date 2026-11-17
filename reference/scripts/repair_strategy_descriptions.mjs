import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import pg from "pg";
import { synchronizeSingleStrategyDescriptions } from "../services/strategy_description_maintenance.mjs";

const root=resolve(import.meta.dirname,"..");
process.loadEnvFile(resolve(process.env.TIRO_DOTENV_PATH || resolve(root,".env")));
const localWorkRoot=resolve(process.env.TIRO_LOCAL_WORK_ROOT || resolve(root,"local_work"));
const apply=process.argv.includes("--apply");
const dsn=process.env.POSTGRES_DSN || "";
if (!dsn) throw new Error("POSTGRES_DSN is required.");
const values=Object.fromEntries(dsn.replace(/^pgsql:(?:\/\/)?/i,"").split(";").filter(Boolean).map(part=>{
  const i=part.indexOf("=");return [part.slice(0,i).trim().toLowerCase(),part.slice(i+1).trim()];
}));
const ssl=/sslmode=(require|verify-ca|verify-full)|ssl=true/i.test(dsn)?{rejectUnauthorized:false}:undefined;
const db=new pg.Client(/^postgres(?:ql)?:\/\//i.test(dsn)?{connectionString:dsn,ssl}:
  {host:values.host,port:Number(values.port||5432),database:values.dbname||values.database,user:values.user||values.username,
    password:values.password,ssl,connectionTimeoutMillis:10000});
const filename="migrations/020_strategy_description_provenance.sql";
const sql=readFileSync(resolve(root,"db",filename),"utf8");
const sha256=createHash("sha256").update(sql).digest("hex");
await db.connect();
try {
  await db.query("BEGIN");
  let repair;
  try {
    await db.query("SELECT pg_advisory_xact_lock(hashtext('tiro_strategy_description_repair'))");
    const existing=(await db.query("SELECT sha256 FROM tiro_schema_migration WHERE filename=$1",[filename])).rows[0];
    if(existing && existing.sha256 !== sha256) throw new Error("Applied description migration checksum differs; use a new migration for later changes.");
    if(existing) repair={already_applied:true,hypotheses_repaired:0,single_products_repaired:0};
    else {
      const statements=await db.query(sql);
      repair={already_applied:false,hypotheses_repaired:statements[0].rowCount,single_products_repaired:statements[1].rowCount};
      if(apply)await db.query("INSERT INTO tiro_schema_migration(filename,kind,sha256) VALUES($1,'migration',$2)",[filename,sha256]);
    }
    // Preview local metadata against the same post-repair database snapshot.
    const rows=(await db.query(`SELECT s.strategy_id,s.current_variant_id,s.hypothesis,s.logic_summary,s.rule_summary,v.mq5_sha256
      FROM strategy s JOIN strategy_variant v ON v.variant_id=s.current_variant_id
      WHERE s.backbone_rules_json->>'execution'='single_strategy_original' AND lower(s.strategy_family)='portfolio_ea'`)).rows;
    await db.query(apply?"COMMIT":"ROLLBACK");
    const localMetadata=synchronizeSingleStrategyDescriptions(localWorkRoot,rows,{apply});
    console.log(JSON.stringify({ok:true,applied:apply,...repair,local_metadata:localMetadata}));
  } catch(error) {await db.query("ROLLBACK");throw error;}
} finally {await db.end();}
