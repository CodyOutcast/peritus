import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { writeJsonAtomic } from "./local_state_io.mjs";

// Generated operational metadata can be refreshed without touching immutable
// research metadata or source bytes. Preserve any locally authored text too.
export function synchronizeSingleStrategyDescriptions(localWorkRoot, rows, { apply = false } = {}) {
  const result = { updated: 0, unchanged: 0, unavailable: 0, source_mismatch: 0, authored_fields_preserved: 0 };
  for (const row of rows) {
    if (![row.strategy_id,row.current_variant_id].every(id=>typeof id === "string" && /^[A-Za-z0-9_-][A-Za-z0-9_.-]*$/.test(id))) {
      result.unavailable++;continue;
    }
    const root=join(localWorkRoot,"strategies",row.strategy_id,row.current_variant_id);
    const metadataPath=join(root,"metadata.json"),sourcePath=join(root,"source.mq5");
    if (!existsSync(metadataPath) || !existsSync(sourcePath)) {result.unavailable++;continue;}
    const metadata=JSON.parse(readFileSync(metadataPath,"utf8"));
    if (metadata.execution !== "single_strategy_original" || metadata.mq5_sha256 !== row.mq5_sha256
      || createHash("sha256").update(readFileSync(sourcePath)).digest("hex") !== row.mq5_sha256) {
      result.source_mismatch++;continue;
    }
    const generic=`Portfolio EA that executes 1 selected strategies: ${metadata.components?.[0]?.strategy_name || ""}.`;
    let changed=false;
    for (const field of ["hypothesis","logic_summary","rule_summary"]) {
      const current=typeof metadata[field] === "string" ? metadata[field].trim() : "";
      const target=typeof row[field] === "string" ? row[field] : "";
      if (!target || metadata[field] === target) continue;
      if (!["",generic,"Generated portfolio EA that executes selected active strategy modules in one Expert Advisor.",target.trim()].includes(current)) {
        result.authored_fields_preserved++;continue;
      }
      metadata[field]=target;changed=true;
    }
    if (!changed) {result.unchanged++;continue;}
    if (apply) writeJsonAtomic(metadataPath,metadata);
    result.updated++;
  }
  return result;
}
