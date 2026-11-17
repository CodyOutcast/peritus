param(
  [string]$TaskName = "TiroAutonomousLoop",
  [string]$WorkspaceRoot = ""
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($WorkspaceRoot)) {
  $WorkspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
} else {
  $WorkspaceRoot = (Resolve-Path $WorkspaceRoot).Path
}

$node = (Get-Command node.exe).Source
$runner = Join-Path $WorkspaceRoot "services\autonomous_loop\runner.mjs"
$wrapper = Join-Path $WorkspaceRoot "scripts\start_tiro_node_singleton.mjs"
if (-not (Test-Path -LiteralPath $runner)) {
  throw "Autonomous loop runner not found: $runner"
}
if (-not (Test-Path -LiteralPath $wrapper)) {
  throw "Singleton task wrapper not found: $wrapper"
}

$action = New-ScheduledTaskAction `
  -Execute $node `
  -Argument "`"$wrapper`" --script `"$runner`" --workspace-root `"$WorkspaceRoot`"" `
  -WorkingDirectory $WorkspaceRoot

$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$watchdogTrigger = New-ScheduledTaskTrigger `
  -Once `
  -At (Get-Date).Date `
  -RepetitionInterval (New-TimeSpan -Minutes 1) `
  -RepetitionDuration (New-TimeSpan -Days 3650)
$triggers = @(
  (New-ScheduledTaskTrigger -AtStartup),
  (New-ScheduledTaskTrigger -AtLogOn -User $identity),
  $watchdogTrigger
)
$principal = New-ScheduledTaskPrincipal `
  -UserId $identity `
  -RunLevel Highest `
  -LogonType Interactive
$settings = New-ScheduledTaskSettingsSet `
  -AllowStartIfOnBatteries `
  -DontStopIfGoingOnBatteries `
  -StartWhenAvailable `
  -MultipleInstances IgnoreNew `
  -ExecutionTimeLimit (New-TimeSpan -Days 0) `
  -RestartCount 999 `
  -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask `
  -TaskName $TaskName `
  -Action $action `
  -Trigger $triggers `
  -Principal $principal `
  -Settings $settings `
  -Description "Runs the Tiro autonomous MT5 research loop continuously." `
  -Force | Out-Null

Start-ScheduledTask -TaskName $TaskName

[pscustomobject]@{
  ok = $true
  task_name = $TaskName
  principal = $identity
  workspace_root = $WorkspaceRoot
  runner = $runner
  node = $node
  wrapper = $wrapper
} | ConvertTo-Json -Depth 4
