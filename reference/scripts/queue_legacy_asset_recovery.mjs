import { existsSync, readFileSync, readdirSync, appendFileSync, mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import pg from "pg";
import { writeJsonAtomic } from "../services/local_state_io.mjs";
import { sourceHash } from "../services/strategy_results.mjs";
import { LEGACY_ASSET_RECOVERY_POLICY, assertLegacyAssetRecoveryEligible, legacyRecoverySourceFiles } from "../services/autonomous_loop/legacy_asset_recovery.mjs";

process.loadEnvFile(".env");
if (process.argv.slice(2).some(arg=>arg!=="--apply")) throw new Error("Only --apply is supported; recovery is restricted to recorded legacy cases.");
const apply=process.argv.includes("--apply");
const root=resolve(process.env.TIRO_LOCAL_WORK_ROOT || "local_work");
const queue=join(root,"agent_queue");
const dsn=process.env.POSTGRES_DSN;
const p=Object.fromEntries(dsn.replace(/^pgsql:(?:\/\/)?/i,"").split(";").filter(Boolean).map(x=>{const i=x.indexOf("=");return [x.slice(0,i),x.slice(i+1)];}));
const db=new pg.Client({...(/^postgres(?:ql)?:\/\//.test(dsn)?{connectionString:dsn}:{host:p.host,port:Number(p.port||5432),database:p.dbname,user:p.user,password:p.password}),connectionTimeoutMillis:10000,statement_timeout:20000});
const read=file=>JSON.parse(readFileSync(file,"utf8"));
const actions=existsSync(queue)?readdirSync(queue).filter(x=>x.endsWith(".json")).flatMap(x=>{try{return [read(join(queue,x))];}catch{return [];}}):[];
const queued=[],skipped=[];
await db.connect();
try {
  const rows=(await db.query(`SELECT c.*,s.current_status,s.research_stopped,
    EXISTS(SELECT 1 FROM strategy_condition selected WHERE selected.strategy_id=c.strategy_id AND selected.asset=c.asset AND selected.result_selected) AS asset_result_selected,
    true AS legacy_recovery_attempted
    FROM strategy_condition c JOIN strategy s USING(strategy_id)
    WHERE c.status='forward_passed' AND EXISTS(SELECT 1 FROM workflow_event e WHERE e.variant_id=c.variant_id AND e.state='strategy.stranded_asset_recovery')
    ORDER BY c.updated_at DESC,c.condition_id`)).rows;
  for (const row of rows) {
    try {
      assertLegacyAssetRecoveryEligible(row);
      const id=`${LEGACY_ASSET_RECOVERY_POLICY}_${row.condition_id}`;
      if (actions.some(a=>a.id===id)) throw new Error("Recovery has already been queued; preserve its bounded outcome.");
      if (actions.some(a=>a.intent==='source_reverification' && (a.condition_id||a.payload?.condition_id)===row.condition_id && ['queued','in_progress','running','new'].includes(a.status))) throw new Error("Source reverification is already pending.");
      const directory=join(root,"strategies",row.strategy_id,row.variant_id);
      const files=legacyRecoverySourceFiles(directory,existsSync);
      const source=readFileSync(files.source,"utf8");
      const variantRows=(await db.query("SELECT variant_id FROM strategy_variant WHERE strategy_id=$1",[row.strategy_id])).rows;
      const strategyDir=join(root,"strategies",row.strategy_id);
      const ids=[...variantRows.map(x=>x.variant_id),...readdirSync(strategyDir,{withFileTypes:true}).filter(x=>x.isDirectory()).map(x=>x.name),...actions.filter(a=>a.strategy_id===row.strategy_id).map(a=>a.payload?.next_variant_id)];
      const number=id=>Number(String(id||"").match(/-V(\d+)$/)?.[1]||0);
      const nextVariant=`${row.strategy_id}-V${Math.max(...ids.map(number))+1}`;
      const generations=new Set(actions.filter(a=>a.intent==='source_reverification' && (a.condition_id||a.payload?.condition_id)===row.condition_id).map(a=>a.payload?.next_variant_id).filter(Boolean));
      generations.add(nextVariant);
      const cap=Number(process.env.TIRO_AUTONOMOUS_MAX_SOURCE_REVERIFICATION_VARIANTS_PER_STRATEGY || Number(process.env.TIRO_AUTONOMOUS_MAX_REFINEMENT_VARIANTS_PER_STRATEGY||3)+2);
      if (cap>0 && generations.size>cap) throw new Error("Source reverification generation cap reached.");
      const now=new Date().toISOString();
      const action={id,intent:"source_reverification",kind:"source_reverification",status:"queued",priority:"high",
        title:`Recover unfinished ${row.asset} ${row.timeframe}: ${row.strategy_id}`,source:LEGACY_ASSET_RECOVERY_POLICY,
        strategy_id:row.strategy_id,variant_id:row.variant_id,condition_id:row.condition_id,
        created_at:now,updated_at:now,requested_at:now,
        payload:{variant_id:row.variant_id,next_variant_id:nextVariant,condition_id:row.condition_id,asset:row.asset,timeframe:row.timeframe,
          source_sha256:sourceHash(source),condition_status:row.status,reason:"Operator requested recovery of unfinished legacy asset research. Use a fresh verified revision and repeat every research gate; retain historical evidence."}};
      if (apply) {
        mkdirSync(queue,{recursive:true});
        writeJsonAtomic(join(queue,`${id}.json`),action);
        appendFileSync(join(queue,"queue_history.jsonl"),`${JSON.stringify({at:now,action_id:id,intent:action.intent,status:"queued",strategy_id:row.strategy_id,condition_id:row.condition_id})}\n`);
      }
      queued.push({strategy_id:row.strategy_id,condition_id:row.condition_id,asset:row.asset,timeframe:row.timeframe,next_variant_id:nextVariant});
    } catch(error) {skipped.push({strategy_id:row.strategy_id,reason:error.message});}
  }
  // Close old adaptation claims using their already-recorded terminal evidence.
  // The original claim and the one-attempt budget remain intact.
  const stale=(await db.query(`WITH last_claim AS (
    SELECT DISTINCT ON(strategy_id) strategy_id,variant_id,status,payload_json,created_at FROM workflow_event
    WHERE state='autonomous_loop.cross_condition_adaptation' AND strategy_id IS NOT NULL ORDER BY strategy_id,created_at DESC
  ) SELECT claim.strategy_id,claim.variant_id,claim.payload_json->>'condition_id' AS condition_id,terminal.status,terminal.payload_json,terminal.created_at AS terminal_at
    FROM last_claim claim JOIN LATERAL(SELECT * FROM workflow_event e WHERE e.strategy_id=claim.strategy_id
      AND e.state='autonomous_loop.refinement' AND e.payload_json->>'stage'='cross_condition_adaptation'
      AND e.payload_json->>'condition_id'=claim.payload_json->>'condition_id' AND e.status IN('failed','skipped') AND e.created_at>=claim.created_at
      ORDER BY e.created_at DESC LIMIT 1) terminal ON true WHERE claim.status='started'`)).rows;
  if (apply) for (const row of stale) await db.query(`INSERT INTO workflow_event(event_id,strategy_id,variant_id,state,status,payload_json)
    VALUES($1,$2,$3,'autonomous_loop.cross_condition_adaptation',$4,$5::jsonb) ON CONFLICT(event_id) DO NOTHING`,
    [`cross_adaptation_terminal_reconcile_${row.strategy_id}`,row.strategy_id,row.variant_id,row.status,JSON.stringify({...row.payload_json,reconciled_from:"autonomous_loop.refinement",original_terminal_at:row.terminal_at})]);
  console.log(JSON.stringify({ok:true,apply,queued_count:queued.length,queued,skipped,adaptation_terminal_records:stale.map(x=>({strategy_id:x.strategy_id,status:x.status}))},null,2));
} finally {await db.end();}
