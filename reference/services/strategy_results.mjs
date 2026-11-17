import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { writeJsonAtomic } from "./local_state_io.mjs";

export const sourceHash = source => createHash("sha256").update(source).digest("hex");

// (Vincent) identifies the author under the internal naming protocol. It is not
// a variant label or a hashable uniqueness token, even after asset/timeframe.
const authorMarker = name => String(name).match(/\(Vincent\)/i)?.[0] || "";

export function generalIdeaName(record) {
  const name=String(record.strategy_name || record.strategy_id || "").trim();
  const asset=String(record.intended_asset || record.asset || record.symbol || "").trim();
  if (!asset) return name;
  const offset=`${name.toUpperCase()}_`.indexOf(`_${asset.toUpperCase()}_`);
  if (offset<=0) return name;
  const prefix=name.slice(0,offset);
  const author=authorMarker(name);
  return author && !authorMarker(prefix) ? `${prefix}${author}` : prefix;
}

export function strategyNameWithConflictSuffix(baseName, strategyId, attempt) {
  const hash=sourceHash(`${strategyId}:${attempt}`).slice(0,8).toUpperCase();
  const author=authorMarker(baseName);
  let prefix=baseName.slice(0,180);
  if (author && !authorMarker(prefix)) {
    prefix=baseName.replace(/\(Vincent\)/ig, "").slice(0,180-author.length)+author;
  }
  return `${prefix}__${hash}`;
}

export const assetResultKey = (strategyId, conditionId) => conditionId ? `${strategyId}::${conditionId}` : String(strategyId);

// Parent review/activity is a summary, not an end to other assets' authorized research.
export const conditionResearchEligibilitySql = `
  NOT s.research_stopped AND s.current_status <> 'retired'
  AND sc.research_blocked_reason IS NULL
  AND (sc.research_source_sha256 IS NOT NULL OR s.current_status IN ('candidate','rejected'))
  AND NOT EXISTS (SELECT 1 FROM strategy_condition approved
    WHERE approved.strategy_id=sc.strategy_id AND approved.asset=sc.asset
      AND approved.result_selected AND approved.condition_id<>sc.condition_id)
`;

export async function assertAssetResultRevisionAvailable(client,{strategy_id,variant_id,asset,timeframe,source_sha256}) {
  const existing=await client.query(`SELECT condition_id,variant_id,timeframe,final_mq5_sha256 FROM strategy_condition
    WHERE strategy_id=$1 AND asset=$2 AND result_selected`,[strategy_id,asset]);
  if (existing.rows.some(row=>row.variant_id!==variant_id || row.timeframe!==timeframe || row.final_mq5_sha256!==source_sha256)) {
    const error=new Error("This asset already has a selected result. A replacement must use a separate strategy identity so existing source and portfolio evidence remain intact.");
    error.statusCode=409;throw error;
  }
}

export async function selectConditionResult(client, conditionId) {
  const result = await client.query(`UPDATE strategy_condition SET result_selected=true,
    result_status=COALESCE(result_status,'under_review') WHERE condition_id=$1
      AND status='stored_for_review' AND NULLIF(final_mq5_cos_uri,'') IS NOT NULL
      AND result_source_verification_json->>'approved'='true'
      AND result_source_verification_json->>'source_sha256'=final_mq5_sha256 RETURNING *`,[conditionId]);
  if (!result.rowCount) throw new Error("Review readiness requires an exact verified condition artifact.");
  return result.rows[0];
}

export function frozenResearchPaths(root, strategyId, variantId) {
  const dir = join(root, "strategies", strategyId, variantId);
  return { source: join(dir, "research_source.mq5"), metadata: join(dir, "research_metadata.json") };
}

export function freezeResearchSource(root, strategyId, variantId, source, metadata) {
  const hash = sourceHash(source);
  if (metadata.source_verification?.approved !== true || metadata.source_verified_sha256 !== hash) {
    throw new Error("Research baseline requires exact source approval.");
  }
  const paths = frozenResearchPaths(root, strategyId, variantId);
  if (existsSync(paths.source)) {
    if (sourceHash(readFileSync(paths.source, "utf8")) !== hash) throw new Error("An existing research baseline cannot be overwritten.");
    if (!existsSync(paths.metadata)) writeJsonAtomic(paths.metadata,metadata);
    return paths;
  }
  mkdirSync(join(root, "strategies", strategyId, variantId), { recursive: true });
  writeFileSync(paths.source, source, { encoding: "utf8", flag: "wx" });
  writeJsonAtomic(paths.metadata, { ...metadata, source_verified_sha256: hash });
  return paths;
}

export function conditionSourcePaths(root, condition) {
  const frozen = frozenResearchPaths(root, condition.strategy_id, condition.variant_id);
  const dir = join(root, "strategies", condition.strategy_id, condition.variant_id);
  const paths = existsSync(frozen.source) ? frozen : { source: join(dir, "source.mq5"), metadata: join(dir, "metadata.json") };
  if (condition.research_source_sha256 && existsSync(paths.source)
      && sourceHash(readFileSync(paths.source, "utf8")) !== condition.research_source_sha256) {
    throw new Error("Condition source does not match its measured research baseline.");
  }
  return paths;
}

export function conditionArtifactPaths(root, strategyId, variantId, conditionId, hash) {
  for (const value of [strategyId,variantId,conditionId,hash]) {
    if (!/^[A-Za-z0-9_-]+$/.test(value || "")) throw new Error("Invalid result artifact identity.");
  }
  const dir = join(root, "strategies", strategyId, variantId, "results", conditionId, hash);
  return { dir, source: join(dir,"source.mq5"), metadata: join(dir,"metadata.json"),
    key: `strategies/${strategyId}/${variantId}/results/${conditionId}/${hash}/source.mq5` };
}

export async function resolveResultCondition(client, { strategy_id, variant_id, symbol, timeframe, condition_id, required = false }) {
  const result = await client.query(`SELECT * FROM strategy_condition WHERE strategy_id=$1
    AND ($2::text IS NULL OR variant_id=$2) AND ($3::text IS NULL OR asset=$3)
    AND ($4::text IS NULL OR timeframe=$4) AND ($5::text IS NULL OR condition_id=$5)`,
  [strategy_id,variant_id || null,symbol || null,timeframe || null,condition_id || null]);
  if (result.rows.length === 1) return result.rows[0];
  if (condition_id || required || result.rows.length > 1) throw new Error("An exact, unambiguous condition is required for this result.");
  return null;
}

export async function evidenceCondition(client, record) {
  const run = await client.query("SELECT r.symbol,r.timeframe,s.strategy_family FROM run r JOIN strategy s USING(strategy_id) WHERE run_id=$1",[record.run_id]);
  if (String(run.rows[0]?.strategy_family || "").toLowerCase()==="portfolio_ea") return null;
  return resolveResultCondition(client,{ ...record,symbol:record.symbol || run.rows[0]?.symbol,
    timeframe:record.timeframe || run.rows[0]?.timeframe });
}

export async function recomputeResultCorrelations(client, strategyId, compute, excludedStatuses, excludedFamily) {
  const eligible = await client.query(`SELECT series.* FROM strategy_monthly_return_series series
    JOIN strategy s ON s.strategy_id=series.strategy_id
    LEFT JOIN strategy_condition c ON c.condition_id=series.condition_id
    WHERE COALESCE(c.result_status,s.current_status) <> ALL($1::text[])
      AND lower(s.strategy_family)<>$2 AND (c.result_selected OR (series.condition_id IS NULL AND NOT EXISTS(SELECT 1 FROM strategy_condition ready WHERE ready.strategy_id=s.strategy_id AND ready.result_selected)))`,[excludedStatuses,excludedFamily]);
  const targets = eligible.rows.filter(row=>row.strategy_id===strategyId);
  await client.query("DELETE FROM strategy_monthly_return_correlation WHERE strategy_a_id=$1 OR strategy_b_id=$1",[strategyId]);
  let compared=0;
  const seen=new Set();
  for (const target of targets) for (const peer of eligible.rows) {
    if (target.series_id===peer.series_id) continue;
    const [a,b]=[target,peer].sort((x,y)=>x.series_id.localeCompare(y.series_id));
    const key=`${a.series_id}|${b.series_id}`;
    if (seen.has(key)) continue;
    seen.add(key);
    const value=compute(a.monthly_returns_json,b.monthly_returns_json);
    if (!value || value.common_month_count<2) continue;
    await client.query(`INSERT INTO strategy_monthly_return_correlation
      (correlation_id,strategy_a_id,strategy_b_id,series_a_id,series_b_id,method,common_month_count,
       correlation,abs_correlation,overlap_start_month,overlap_end_month,computed_at)
      VALUES ($1,$2,$3,$4,$5,'pearson_monthly_return',$6,$7,$8,$9::date,$10::date,now())
      ON CONFLICT (series_a_id,series_b_id) DO UPDATE SET common_month_count=EXCLUDED.common_month_count,
        correlation=EXCLUDED.correlation,abs_correlation=EXCLUDED.abs_correlation,
        overlap_start_month=EXCLUDED.overlap_start_month,overlap_end_month=EXCLUDED.overlap_end_month,computed_at=now()`,
      [`monthly_corr_${sourceHash(key).slice(0,24)}`,a.strategy_id,b.strategy_id,a.series_id,b.series_id,
        value.common_month_count,value.correlation,Math.abs(value.correlation),
        `${value.overlap_start_month}-01`,`${value.overlap_end_month}-01`]);
    compared++;
  }
  return {compared,...(!targets.length ? {reason:"strategy_not_portfolio_correlation_eligible"} : {})};
}
