param(
  [string]$TaskName = "OpenClaw Gateway",
  [string]$WorkspaceRoot = "",
  [int]$GatewayPort = 18789,
  [int]$StartupTimeoutSeconds = 90,
  [switch]$ForceOpenClawInstall,
  [bool]$EnableTaskHistory = $true
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($WorkspaceRoot)) {
  $WorkspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
} else {
  $WorkspaceRoot = (Resolve-Path $WorkspaceRoot).Path
}

if ($GatewayPort -le 0 -or $GatewayPort -gt 65535) {
  throw "GatewayPort must be between 1 and 65535."
}
if ($StartupTimeoutSeconds -lt 10) {
  throw "StartupTimeoutSeconds must be at least 10."
}

$openclaw = Join-Path $WorkspaceRoot "node_modules\.bin\openclaw.cmd"
if (-not (Test-Path -LiteralPath $openclaw)) {
  throw "OpenClaw CLI not found: $openclaw"
}

$existingTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($ForceOpenClawInstall -or -not $existingTask) {
  & $env:ComSpec /d /s /c "`"$openclaw`" gateway install --force --port $GatewayPort"
  if ($LASTEXITCODE -ne 0) {
    throw "OpenClaw gateway service installation failed with exit code $LASTEXITCODE."
  }
  $existingTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop
}

$generatedAction = @($existingTask.Actions)[0]
if (-not $generatedAction -or [string]::IsNullOrWhiteSpace($generatedAction.Execute)) {
  throw "Scheduled task '$TaskName' has no executable action to preserve."
}
$gatewayCommand = $generatedAction.Execute
if ($generatedAction.Arguments -match '--gateway-command\s+"([^"]+)"') {
  $gatewayCommand = $Matches[1]
}
if (-not (Test-Path -LiteralPath $gatewayCommand)) {
  throw "OpenClaw generated gateway command not found: $gatewayCommand"
}
$node = (Get-Command node.exe).Source
$wrapper = Join-Path $WorkspaceRoot "scripts\start_openclaw_gateway_singleton.mjs"
if (-not (Test-Path -LiteralPath $wrapper)) {
  throw "OpenClaw gateway singleton wrapper not found: $wrapper"
}
$action = New-ScheduledTaskAction `
  -Execute $node `
  -Argument "`"$wrapper`" --gateway-command `"$gatewayCommand`" --workspace-root `"$WorkspaceRoot`" --port $GatewayPort" `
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

if ($existingTask.State -eq "Running") {
  Stop-ScheduledTask -TaskName $TaskName
  $stopDeadline = (Get-Date).AddSeconds(15)
  do {
    Start-Sleep -Milliseconds 250
    $existingTask = Get-ScheduledTask -TaskName $TaskName
  } while ($existingTask.State -eq "Running" -and (Get-Date) -lt $stopDeadline)
  if ($existingTask.State -eq "Running") {
    throw "Scheduled task '$TaskName' did not stop within 15 seconds."
  }
}

Register-ScheduledTask `
  -TaskName $TaskName `
  -Action $action `
  -Trigger $triggers `
  -Principal $principal `
  -Settings $settings `
  -Description "Runs the OpenClaw gateway continuously with one-minute recovery supervision." `
  -Force | Out-Null

if ($EnableTaskHistory) {
  & wevtutil.exe sl "Microsoft-Windows-TaskScheduler/Operational" /e:true
  if ($LASTEXITCODE -ne 0) {
    throw "Failed to enable Task Scheduler operational history (exit code $LASTEXITCODE)."
  }
}

Start-ScheduledTask -TaskName $TaskName

$deadline = (Get-Date).AddSeconds($StartupTimeoutSeconds)
$listening = $false
do {
  Start-Sleep -Seconds 1
  $listening = [bool](Get-NetTCPConnection -LocalPort $GatewayPort -State Listen -ErrorAction SilentlyContinue)
} while (-not $listening -and (Get-Date) -lt $deadline)

$task = Get-ScheduledTask -TaskName $TaskName
$taskInfo = Get-ScheduledTaskInfo -TaskName $TaskName
if (-not $listening) {
  throw "OpenClaw gateway did not listen on port $GatewayPort within $StartupTimeoutSeconds seconds. Task state=$($task.State), last result=$($taskInfo.LastTaskResult)."
}

[pscustomobject]@{
  ok = $true
  task_name = $TaskName
  task_state = [string]$task.State
  principal = $identity
  workspace_root = $WorkspaceRoot
  gateway_port = $GatewayPort
  gateway_listening = $listening
  gateway_command = $gatewayCommand
  node = $node
  wrapper = $wrapper
  restart_count = $task.Settings.RestartCount
  restart_interval = $task.Settings.RestartInterval
  start_when_available = $task.Settings.StartWhenAvailable
  trigger_count = @($task.Triggers).Count
  task_history_enabled = (Get-WinEvent -ListLog "Microsoft-Windows-TaskScheduler/Operational").IsEnabled
} | ConvertTo-Json -Depth 4
