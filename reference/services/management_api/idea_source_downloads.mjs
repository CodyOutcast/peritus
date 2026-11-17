import { createHash } from "node:crypto";
import { existsSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { crc32, deflateRawSync } from "node:zlib";
import { conditionArtifactPaths } from "../strategy_results.mjs";

const hash=value=>createHash("sha256").update(value).digest("hex");
const safe=value=>String(value || "source").replace(/[^A-Za-z0-9_()-]/g,"_").slice(0,100);
const maxSourceBytes=2*1024*1024;
const maxArchiveBytes=16*1024*1024;
const isPortfolio=row=>String(row.strategy_family).toLowerCase()==="portfolio_ea" || String(row.strategy_id).startsWith("PORTFOLIO-");

export const eligibleIdeaSourcesSql=`SELECT c.strategy_id,c.variant_id,c.condition_id,c.asset,c.timeframe,
  c.final_mq5_cos_uri AS uri,c.final_mq5_sha256 AS sha256
  FROM strategy_condition c JOIN strategy s USING(strategy_id)
  WHERE c.strategy_id=ANY($1::text[]) AND lower(s.strategy_family)<>'portfolio_ea' AND s.strategy_id NOT LIKE 'PORTFOLIO-%'
    AND NOT s.research_stopped AND s.current_status<>'retired'
    AND c.result_selected AND c.status='stored_for_review'
    AND c.result_status IN ('under_review','active','standby','watchlist')
    AND NULLIF(c.final_mq5_cos_uri,'') IS NOT NULL AND c.final_mq5_sha256 ~ '^[a-f0-9]{64}$'
    AND c.result_source_verification_json->>'approved'='true'
    AND c.result_source_verification_json->>'source_sha256'=c.final_mq5_sha256
  ORDER BY c.strategy_id,c.asset,c.timeframe,c.condition_id`;

// Deterministic, UTF-8 ZIP using Node's built-in compression and CRC32.
// Small source bundles need neither ZIP64 nor temporary build files.
export function sourceZip(entries) {
  if (!entries.length || entries.length>65) throw new Error("Source bundle has an unsupported file count.");
  const chunks=[],directory=[],names=new Set();let offset=0,total=0;
  for (const {name,body} of entries) {
    if (!name || /[\\/\x00]/.test(name) || names.has(name)) throw new Error("Invalid or duplicate source filename.");
    names.add(name);
    const filename=Buffer.from(name,"utf8"),bytes=Buffer.from(body);
    total+=bytes.length;
    if (filename.length>65535 || total>maxArchiveBytes) throw new Error("Source bundle exceeds its size limit.");
    const compressed=deflateRawSync(bytes),crc=crc32(bytes);
    const local=Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50,0);local.writeUInt16LE(20,4);local.writeUInt16LE(0x800,6);
    local.writeUInt16LE(8,8);local.writeUInt16LE(33,12);local.writeUInt32LE(crc,14);
    local.writeUInt32LE(compressed.length,18);local.writeUInt32LE(bytes.length,22);local.writeUInt16LE(filename.length,26);
    chunks.push(local,filename,compressed);
    const central=Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50,0);central.writeUInt16LE(20,4);central.writeUInt16LE(20,6);
    central.writeUInt16LE(0x800,8);central.writeUInt16LE(8,10);central.writeUInt16LE(33,14);
    central.writeUInt32LE(crc,16);central.writeUInt32LE(compressed.length,20);central.writeUInt32LE(bytes.length,24);
    central.writeUInt16LE(filename.length,28);central.writeUInt32LE(offset,42);directory.push(central,filename);
    offset+=local.length+filename.length+compressed.length;
  }
  const central=Buffer.concat(directory),end=Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50,0);end.writeUInt16LE(entries.length,8);end.writeUInt16LE(entries.length,10);
  end.writeUInt32LE(central.length,12);end.writeUInt32LE(offset,16);
  return Buffer.concat([...chunks,central,end]);
}

export async function readVerifiedIdeaSource(root,result,downloadText) {
  const paths=[conditionArtifactPaths(root,result.strategy_id,result.variant_id,result.condition_id,result.sha256).source,
    join(root,"strategies",result.strategy_id,result.variant_id,"source.mq5")];
  for (const path of paths) {
    if (existsSync(path) && statSync(path).size<=maxSourceBytes) {
      const body=readFileSync(path);if(hash(body)===result.sha256) return body;
    }
  }
  const body=Buffer.from(await downloadText(result.uri),"utf8");
  if (!body.length || body.length>maxSourceBytes || hash(body)!==result.sha256) throw new Error("A finalized asset source is missing or does not match its approved hash.");
  return body;
}

export function createIdeaSourceDownloads({localWorkRoot,downloadText,uploadBuffer,openArtifactClient,prepareWaitMs=1500}) {
  const inFlight=new Map(),failures=new Map();
  let buildTail=Promise.resolve();
  async function bundle(client,row,sources) {
    if (sources.length>64) throw new Error("Too many finalized sources for one idea.");
    const fingerprint=hash(JSON.stringify({strategy_id:row.strategy_id,name:row.strategy_name,sources:sources.map(s=>({
      condition_id:s.condition_id,variant_id:s.variant_id,asset:s.asset,timeframe:s.timeframe,sha256:s.sha256}))}));
    const artifactId=`idea_sources_${fingerprint}`;
    const existing=await client.query("SELECT uri FROM artifact WHERE artifact_id=$1 AND kind='source_bundle' AND NOT temporary",[artifactId]);
    if (existing.rows[0]?.uri) return {uri:existing.rows[0].uri};
    if (failures.get(artifactId)>Date.now()) throw new Error("Source bundle preparation will retry shortly.");
    if (inFlight.has(artifactId)) return {promise:inFlight.get(artifactId)};
    const build=buildTail.then(async()=>{
      const files=[],manifest=[];
      for (const source of sources) {
        const filename=`${safe(row.strategy_name).slice(0,80)}_${safe(source.asset).slice(0,40)}_${safe(source.timeframe).slice(0,10)}_${safe(source.variant_id).slice(0,70)}_${source.condition_id.slice(-8)}.mq5`;
        files.push({name:filename,body:await readVerifiedIdeaSource(localWorkRoot,source,downloadText)});
        manifest.push({...source,uri:undefined,filename});
      }
      files.push({name:"manifest.json",body:JSON.stringify({strategy_id:row.strategy_id,idea_name:row.strategy_name,sources:manifest},null,2)});
      const body=sourceZip(files),digest=hash(body);
      const upload=await uploadBuffer({key:`strategy_source_bundles/${safe(row.strategy_id)}/${fingerprint}/${safe(row.strategy_name)}_sources.zip`,
        body,contentType:"application/zip",sha256:digest});
      if (!upload.cos_uri) throw new Error("The source bundle could not be stored.");
      // Preparation can outlive the table request; never retain its DB connection.
      const storage=openArtifactClient ? await openArtifactClient() : client;
      try {
        await storage.query(`INSERT INTO artifact(artifact_id,strategy_id,kind,uri,sha256,temporary)
          VALUES($1,$2,'source_bundle',$3,$4,false) ON CONFLICT(artifact_id) DO NOTHING`,[artifactId,row.strategy_id,upload.cos_uri,digest]);
      } finally {if(openArtifactClient)await storage.end();}
      return upload.cos_uri;
    });
    const preparation=build.catch(error=>{failures.set(artifactId,Date.now()+30000);throw error;})
      .finally(()=>inFlight.delete(artifactId));
    buildTail=preparation.catch(()=>{});
    inFlight.set(artifactId,preparation);
    return {promise:preparation};
  }
  return async function applyIdeaSourceDownloads(client,rows) {
    const individuals=rows.filter(row=>!isPortfolio(row));
    if (!individuals.length) return;
    const result=await client.query(eligibleIdeaSourcesSql,[individuals.map(row=>row.strategy_id)]);
    const deadline=Date.now()+prepareWaitMs;
    const grouped=new Map();for(const source of result.rows) {
      if(!grouped.has(source.strategy_id))grouped.set(source.strategy_id,[]);
      grouped.get(source.strategy_id).push(source);
    }
    // One serial builder bounds memory and storage traffic on the small host.
    for(const row of individuals) {
      const sources=grouped.get(row.strategy_id) || [];
      row.artifact=null;row.artifact_kind=null;row.artifact_scope=null;row.artifact_count=sources.length;
      row.artifact_status=sources.length ? "ready" : "unavailable";
      if (!sources.length) continue;
      try {
        if (sources.length===1) row.artifact=sources[0].uri;
        else {
          const state=await bundle(client,row,sources);
          if(state.uri) row.artifact=state.uri;
          else {
            const completion=state.promise.then(uri=>({uri}),error=>({error}));
            const remaining=Math.max(0,deadline-Date.now());let timer;
            const outcome=await Promise.race([completion,new Promise(resolve=>{timer=setTimeout(()=>resolve({pending:true}),remaining);})]);
            clearTimeout(timer);
            if(outcome.pending){row.artifact_status="preparing";continue;}
            if(outcome.error)throw outcome.error;
            row.artifact=outcome.uri;
          }
        }
        row.artifact_kind=sources.length===1 ? "mq5_source" : "source_bundle";
        row.artifact_scope="strategy_source";
      } catch(error) {row.artifact_status="unavailable";row.artifact_error=String(error.message).slice(0,300);}
    }
  };
}
