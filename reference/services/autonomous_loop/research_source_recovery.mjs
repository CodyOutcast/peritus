import { sourceHash } from "../strategy_results.mjs";
import { replaceMql5SourceHeader } from "../mql5_validation/source_header.mjs";
import { normalizeGeneratedTradePreamble } from "./validation_repairs.mjs";

// Legacy finalization changed headers/default literals without retaining the baseline.
// Accept reconstruction only when it reproduces the already verified original bytes.
export function recoverVerifiedResearchSource(source, metadata, primary, defaults, expectedHash, maxAttempts = 4096) {
  if (sourceHash(source)===expectedHash) return {source,metadata,attempts:1};
  if (!primary?.asset || !primary?.timeframe || !defaults || !expectedHash) return null;
  const suffix=`_${metadata.intended_asset}_${metadata.intended_timeframe}`;
  const prefix=String(metadata.strategy_name || "").endsWith(suffix)
    ? metadata.strategy_name.slice(0,-suffix.length)
    : `${metadata.backbone_name}(${metadata.variant_name || "V1"})`;
  const original={...metadata,intended_asset:primary.asset,intended_timeframe:primary.timeframe,
    strategy_name:`${prefix}_${primary.asset}_${primary.timeframe}`};
  const header=["/*",`Strategy ID: ${original.strategy_id}`,`Variant ID: ${original.variant_id}`,
    `Strategy Name: ${original.strategy_name}`,`Strategy Family: ${original.strategy_family}`,
    `Intended Asset: ${original.intended_asset}`,`Intended Timeframe: ${original.intended_timeframe}`,
    `Rule: ${String(original.rule_summary || "").replace(/\r?\n/g," ")}`,"*/"].join("\n");
  let restored=replaceMql5SourceHeader(source,header);
  const magic=restored.match(/\bconst\s+(?:int|long|ulong)\s+Magic\s*=\s*(\d+)\s*;/)?.[1];
  if (magic) restored=normalizeGeneratedTradePreamble(restored,{magic:Number(magic),
    strategyComment:original.strategy_name.replace(/[^A-Za-z0-9_.-]+/g,"_").slice(0,30)});
  const declarations=[];
  for (const [name,value] of Object.entries(defaults)) {
    if (!/^[A-Za-z_]\w*$/.test(name)) return null;
    const pattern=new RegExp(`(\\binput\\s+(int|double|bool|string|long|uint|ulong)\\s+${name}\\s*=\\s*)([^;]+)(;)`);
    const match=restored.match(pattern);
    if (!match) return null;
    const literal=typeof value==="boolean" ? String(value) : typeof value==="string" ? JSON.stringify(value) : String(value);
    const choices=match[2]==="double" && Number.isFinite(value)
      ? [...new Set([literal,Number(value).toFixed(1),Number(value).toFixed(2),Number(value).toFixed(6)])]
      : [literal];
    declarations.push({pattern,choices});
  }
  let attempts=0;
  let result=null;
  function visit(index,current) {
    if (result || attempts>=maxAttempts) return;
    if (index===declarations.length) {
      attempts++;
      if (sourceHash(current)===expectedHash) result={source:current,metadata:original,attempts};
      return;
    }
    const {pattern,choices}=declarations[index];
    for (const literal of choices) visit(index+1,current.replace(pattern,(_,prefix,_type,_old,end)=>`${prefix}${literal}${end}`));
  }
  visit(0,restored);
  return result;
}
