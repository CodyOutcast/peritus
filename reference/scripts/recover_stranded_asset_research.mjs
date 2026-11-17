import { existsSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import pg from "pg";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { writeJsonAtomic } from "../services/local_state_io.mjs";
import { researchPlanSummary } from "../services/autonomous_loop/research_plan.mjs";
import { freezeResearchSource, sourceHash } from "../services/strategy_results.mjs";
import { recoverVerifiedResearchSource } from "../services/autonomous_loop/research_source_recovery.mjs";

process.loadEnvFile(".env");
const apply=process.argv.includes("--apply");
const dsn=process.env.POSTGRES_DSN;
const values=Object.fromEntries(dsn.replace(/^pgsql:(?:\/\/)?/i,"").split(";").filter(Boolean).map(x=>{const i=x.indexOf("=");return [x.slice(0,i),x.slice(i+1)];}));
const db=new pg.Client(/^postgres(?:ql)?:\/\//.test(dsn)?{connectionString:dsn}:{host:values.host,port:Number(values.port || 5432),database:values.dbname,user:values.user,password:values.password});
const localRoot=resolve("local_work");
const read=path=>existsSync(path)?JSON.parse(readFileSync(path,"utf8")):null;
const outcomes=[];
let tools;
await db.connect();
try {
  const rows=await db.query(`SELECT v.*,s.current_status,s.research_stopped,plan.progress AS latest_progress FROM strategy_variant v
    JOIN strategy s USING(strategy_id)
    LEFT JOIN LATERAL(SELECT payload_json->'research_plan' AS progress FROM workflow_event
      WHERE variant_id=v.variant_id AND state='autonomous_loop.research_plan' ORDER BY created_at DESC LIMIT 1) plan ON true
    WHERE s.current_status IN ('candidate','under_review') AND NOT s.research_stopped AND (
      EXISTS(SELECT 1 FROM strategy_condition c WHERE c.variant_id=v.variant_id
        AND c.status IN ('broad_approved','optimized_passed','forward_passed') AND NOT c.result_selected
        AND NOT EXISTS(SELECT 1 FROM strategy_condition selected WHERE selected.strategy_id=c.strategy_id
          AND selected.asset=c.asset AND selected.result_selected))
      OR (plan.progress IS NOT NULL AND EXISTS(SELECT 1 FROM jsonb_array_elements(plan.progress->'cells') cell
        WHERE cell->>'status' NOT IN ('completed','skipped')
          AND (cell->>'attempts')::int < (plan.progress->'definition'->>'max_attempts_per_condition')::int)
        AND (plan.progress->>'attempts')::int < (plan.progress->'definition'->>'max_attempts')::int))
    ORDER BY v.created_at LIMIT 300`);
  for (const variant of rows.rows) {
    const dir=join(localRoot,"strategies",variant.strategy_id,variant.variant_id);
    const progress=read(join(dir,"research_plan.json")) || variant.latest_progress;
    const first=await db.query(`SELECT payload_json->>'working_source_sha256' AS hash FROM workflow_event
      WHERE strategy_id=$1 AND variant_id=$2 AND state='strategy.record_candidate_metadata'
        AND payload_json->>'source_verification_approved'='true' ORDER BY created_at LIMIT 1`,[variant.strategy_id,variant.variant_id]);
    const expected=variant.research_source_sha256 || progress?.source_sha256 || first.rows[0]?.hash;
    const metadata=read(join(dir,"research_metadata.json")) || read(join(dir,"metadata.json"));
    const verification=(expected ? read(join(localRoot,"source_verifications",variant.strategy_id,variant.variant_id,`${expected}.json`)) : null)
      || (variant.source_verified_sha256===expected ? variant.source_verification_json : null);
    const primary=progress?.definition?.initial_conditions?.[0] || (metadata && {asset:metadata.intended_asset,timeframe:metadata.intended_timeframe});
    let recovered=null;
    if (expected && metadata && verification?.approved===true && verification.source_sha256===expected) {
      const original=await db.query("SELECT default_parameters_json FROM strategy_condition WHERE strategy_id=$1 AND variant_id=$2 AND asset=$3 AND timeframe=$4",[variant.strategy_id,variant.variant_id,primary.asset,primary.timeframe]);
      const defaults=original.rows[0]?.default_parameters_json?.inputs;
      const path=existsSync(join(dir,"research_source.mq5"))?join(dir,"research_source.mq5"):join(dir,"source.mq5");
      if (existsSync(path)) recovered=recoverVerifiedResearchSource(readFileSync(path,"utf8"),metadata,primary,defaults,expected);
    }
    const identity={strategy_id:variant.strategy_id,variant_id:variant.variant_id};
    let reason=recovered ? null : "Original verified research source is unavailable or does not reproduce its recorded hash; existing evidence is preserved.";
    if (apply) {
      if (recovered) {
        try {
        if (!tools) {
          tools=new Client({name:"tiro-stranded-asset-recovery",version:"1"});
          await tools.connect(new StdioClientTransport({command:process.execPath,args:["openclaw/plugins/tiro-tools/server.mjs"],env:{...process.env,TIRO_WORKSPACE_ROOT:process.cwd(),TIRO_LOCAL_WORK_ROOT:localRoot}}));
        }
        const originalMetadata={...recovered.metadata,source_verification:verification,source_verified_sha256:expected,
          ...(progress ? {parameter_manifest:{...metadata.parameter_manifest,research_plan:progress.definition}} : {})};
        freezeResearchSource(localRoot,variant.strategy_id,variant.variant_id,recovered.source,originalMetadata);
        // The archive and source approval are verified through the production path.
        await db.query("UPDATE strategy_variant SET research_source_sha256=$2,research_metadata_json=$3::jsonb WHERE variant_id=$1",[variant.variant_id,expected,JSON.stringify(originalMetadata)]);
        const raw=await tools.callTool({name:"strategy.restore_research_source",arguments:{...identity,expected_source_sha256:expected}},undefined,{timeout:120000});
        const payload=JSON.parse(raw.content.find(x=>x.type==="text").text);
        if (!payload.ok) throw new Error(payload.data?.message || payload.errors?.[0]?.message || payload.error?.message || "Research source recovery failed.");
        } catch(error) {
          await db.query("UPDATE strategy_variant SET research_source_sha256=$2,research_source_cos_uri=$3,research_metadata_json=$4::jsonb WHERE variant_id=$1",
            [variant.variant_id,variant.research_source_sha256,variant.research_source_cos_uri,JSON.stringify(variant.research_metadata_json)]);
          recovered=null;
          reason=`Original verified research source is unavailable under the current approval contract: ${String(error.message).slice(0,240)}`;
        }
      }
      await db.query("BEGIN");
      try {
        await db.query(`UPDATE strategy_condition c SET research_source_sha256=CASE WHEN $2::text IS NOT NULL THEN $2 ELSE research_source_sha256 END,
          research_blocked_reason=CASE WHEN $3::text IS NOT NULL OR research_blocked_reason IS NULL
            OR research_blocked_reason LIKE 'Original verified research source is unavailable%' THEN $3 ELSE research_blocked_reason END WHERE c.variant_id=$1 AND c.status IN ('broad_approved','optimized_passed','forward_passed')
          AND NOT c.result_selected AND NOT EXISTS(SELECT 1 FROM strategy_condition selected WHERE selected.strategy_id=c.strategy_id
            AND selected.asset=c.asset AND selected.result_selected)`,[variant.variant_id,recovered?expected:null,reason]);
        await db.query(`INSERT INTO workflow_event(event_id,strategy_id,variant_id,state,status,payload_json)
          VALUES($1,$2,$3,'strategy.stranded_asset_recovery',$4,$5::jsonb) ON CONFLICT(event_id) DO NOTHING`,
          [`asset_recovery_${sourceHash(`${variant.variant_id}|${expected}|${reason}`).slice(0,24)}`,variant.strategy_id,variant.variant_id,recovered?"completed":"skipped",
            JSON.stringify({...identity,source_sha256:expected,recovered:Boolean(recovered),reason,budgets_reset:false,completed_tests_repeated:false})]);
        await db.query("COMMIT");
      } catch(error) {await db.query("ROLLBACK");throw error;}
    }
    let continuationQueued=false;
    if (apply && recovered && progress) {
      if (/persisted working metadata|original research provenance|baseline cannot be recovered|Condition source does not match/i.test(progress.blocked_reason || "")) delete progress.blocked_reason;
      if (!researchPlanSummary(progress).terminal) {
        writeJsonAtomic(join(dir,"research_plan.json"),progress);
        const id=`research_plan_${variant.strategy_id}_${variant.variant_id}`.replace(/[^A-Za-z0-9_.-]/g,"_");
        const path=join(localRoot,"agent_queue",`${id}.json`);
        const previous=read(path);
        if (!previous || (!["queued","in_progress","running","cancelled"].includes(previous.status)
          && /source|metadata|baseline|provenance/i.test(previous.error || ""))) {
          writeJsonAtomic(path,{...previous,id,intent:"research_plan_continuation",kind:"research_plan_continuation",status:"queued",priority:"low",
            strategy_id:variant.strategy_id,variant_id:variant.variant_id,title:`Continue verified research: ${variant.strategy_id}`,
            source:"verified_stranded_asset_recovery",created_at:previous?.created_at || new Date().toISOString(),updated_at:new Date().toISOString(),
            error:null,completed_at:null,retry_after:null,worker:null,result_status:null,
            ...(progress.definition.origin?.inbox_id ? {inbox_id:progress.definition.origin.inbox_id} : {})});
          continuationQueued=true;
        }
      }
    }
    outcomes.push({...identity,status:recovered?"verified_source_recovered":"source_review_required",continuation_queued:continuationQueued,reason});
  }
  console.log(JSON.stringify({ok:true,apply,recovered:outcomes.filter(x=>x.status==="verified_source_recovered").length,blocked:outcomes.filter(x=>x.status==="source_review_required").length,outcomes},null,2));
} finally {if(tools)await tools.close();await db.end();}
