import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

const frameworkPath = resolve("agent_framework.md");
const serverPath = resolve("openclaw", "plugins", "tiro-tools", "server.mjs");
const framework = readFileSync(frameworkPath, "utf8");
const server = readFileSync(serverPath, "utf8");

const inventoryMatch = framework.match(
  /These tools are registered now:\s*([\s\S]*?)\nNot currently registered as separate tools:/
);
if (!inventoryMatch) {
  throw new Error("Could not find the registered MCP tool inventory in agent_framework.md.");
}

const documentedTools = [
  ...inventoryMatch[1].matchAll(/^\| `([^`]+)` \|/gm)
].map((match) => match[1]);
const registeredTools = [
  ...server.matchAll(/registerTool\(\s*"([^"]+)"/g)
].map((match) => match[1]);

const documentedSet = new Set(documentedTools);
const registeredSet = new Set(registeredTools);
const duplicateDocumentedTools = documentedTools.filter(
  (name, index) => documentedTools.indexOf(name) !== index
);
const duplicateRegisteredTools = registeredTools.filter(
  (name, index) => registeredTools.indexOf(name) !== index
);
const documentedButNotRegistered = documentedTools.filter(
  (name) => !registeredSet.has(name)
);
const registeredButNotDocumented = registeredTools.filter(
  (name) => !documentedSet.has(name)
);

const referencedFiles = [
  ...framework.matchAll(/`((?:config|services|scripts|openclaw|db|templates)\/[^`]+)`/g)
]
  .map((match) => match[1])
  .filter((path) => !path.includes("*"));
const missingReferencedFiles = [...new Set(referencedFiles)]
  .filter((path) => !existsSync(resolve(path)));

const failures = {
  duplicate_documented_tools: [...new Set(duplicateDocumentedTools)],
  duplicate_registered_tools: [...new Set(duplicateRegisteredTools)],
  documented_but_not_registered: documentedButNotRegistered,
  registered_but_not_documented: registeredButNotDocumented,
  missing_referenced_files: missingReferencedFiles
};
const hasFailures = Object.values(failures).some((items) => items.length > 0);

if (hasFailures) {
  console.error(JSON.stringify({ ok: false, failures }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({
  ok: true,
  documented_tool_count: documentedTools.length,
  registered_tool_count: registeredTools.length,
  referenced_file_count: new Set(referencedFiles).size
}, null, 2));
