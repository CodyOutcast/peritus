import { existsSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";

function normalizedWindowsPath(value) {
  return String(value || "").trim().replaceAll("/", "\\").toLowerCase();
}

export function configuredMt5TerminalPaths({ workspaceRoot, env = process.env } = {}) {
  const root = resolve(workspaceRoot || ".");
  const configuredPath = env.MT5_TERMINAL_PROFILE_PATH
    ? resolve(root, env.MT5_TERMINAL_PROFILE_PATH)
    : join(root, "config", "mt5", "terminal_profiles.json");
  if (!existsSync(configuredPath)) return new Set();

  try {
    const payload = JSON.parse(readFileSync(configuredPath, "utf8"));
    const profiles = Array.isArray(payload) ? payload : Array.isArray(payload?.profiles) ? payload.profiles : [];
    return new Set(profiles
      .map((profile) => profile?.terminal_path)
      .filter(Boolean)
      .map((terminalPath) => normalizedWindowsPath(resolve(root, terminalPath))));
  } catch {
    return new Set();
  }
}

export function isTiroOwnedMt5Process({
  commandLine,
  executablePath,
  workspaceRoot,
  localWorkRoot,
  configuredTerminalPaths = new Set()
} = {}) {
  const command = normalizedWindowsPath(commandLine);
  const executable = normalizedWindowsPath(executablePath);
  const workspace = normalizedWindowsPath(workspaceRoot);
  const localWork = normalizedWindowsPath(localWorkRoot);
  if (command && ((workspace && command.includes(workspace)) || (localWork && command.includes(localWork)))) {
    return true;
  }
  if (!executable) return false;
  for (const terminalPath of configuredTerminalPaths) {
    if (executable === terminalPath) return true;
    const terminalDirectory = terminalPath.slice(0, terminalPath.lastIndexOf("\\"));
    const executableDirectory = executable.slice(0, executable.lastIndexOf("\\"));
    if (terminalDirectory && executableDirectory === terminalDirectory) return true;
  }
  return false;
}
