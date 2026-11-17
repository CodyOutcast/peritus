import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  configuredMt5TerminalPaths,
  isTiroOwnedMt5Process
} from "../../services/autonomous_loop/mt5_process_ownership.mjs";

const fixtureRoot = mkdtempSync(join(tmpdir(), "tiro-mt5-process-ownership-"));
const profilePath = join(fixtureRoot, "terminal_profiles.json");
const terminalPath = join(fixtureRoot, "mt5-01", "terminal64.exe");
const workspaceRoot = join(fixtureRoot, "workspace");
const localWorkRoot = join(workspaceRoot, "local_work");

try {
  writeFileSync(profilePath, JSON.stringify({
    profiles: [{ id: "owned-profile", terminal_path: terminalPath }]
  }));
  const configuredTerminalPaths = configuredMt5TerminalPaths({
    workspaceRoot,
    env: { MT5_TERMINAL_PROFILE_PATH: profilePath }
  });
  const configuredExecutableOnly = isTiroOwnedMt5Process({
    commandLine: `"${terminalPath}" /portable`,
    executablePath: terminalPath.toUpperCase().replaceAll("\\", "/"),
    workspaceRoot,
    localWorkRoot,
    configuredTerminalPaths
  });
  const workspaceConfigCommand = isTiroOwnedMt5Process({
    commandLine: `"C:\\unrelated\\terminal64.exe" /config:${join(localWorkRoot, "runs", "run-1", "tester.ini")}`,
    executablePath: "C:\\unrelated\\terminal64.exe",
    workspaceRoot,
    localWorkRoot,
    configuredTerminalPaths
  });
  const configuredProfileTester = isTiroOwnedMt5Process({
    commandLine: `"${join(fixtureRoot, "mt5-01", "metatester64.exe")}" /local`,
    executablePath: join(fixtureRoot, "mt5-01", "metatester64.exe"),
    workspaceRoot,
    localWorkRoot,
    configuredTerminalPaths
  });
  const unrelated = isTiroOwnedMt5Process({
    commandLine: '"C:\\unrelated\\terminal64.exe" /portable',
    executablePath: "C:\\unrelated\\terminal64.exe",
    workspaceRoot,
    localWorkRoot,
    configuredTerminalPaths
  });
  if (!configuredExecutableOnly || !configuredProfileTester || !workspaceConfigCommand || unrelated) {
    throw new Error(JSON.stringify({ configuredExecutableOnly, configuredProfileTester, workspaceConfigCommand, unrelated }));
  }
  console.log(JSON.stringify({
    ok: true,
    configured_executable_only: configuredExecutableOnly,
    configured_profile_tester: configuredProfileTester,
    workspace_config_command: workspaceConfigCommand,
    unrelated_process_rejected: !unrelated
  }, null, 2));
} finally {
  rmSync(fixtureRoot, { recursive: true, force: true });
}
