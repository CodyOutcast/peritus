param(
  [string]$TaskName = "TiroInteractiveMemoryCleanup",
  [string]$WorkspaceRoot = "",
  [string]$CleanupAt = "04:00",
  [UInt64]$PrivateMemoryThresholdBytes = 1GB
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [System.Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw "Run this installer from an elevated PowerShell session."
}

if ([string]::IsNullOrWhiteSpace($WorkspaceRoot)) {
  $WorkspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
} else {
  $WorkspaceRoot = (Resolve-Path $WorkspaceRoot).Path
}

$cleanupScript = Join-Path $WorkspaceRoot "scripts\cleanup_interactive_memory.ps1"
if (-not (Test-Path -LiteralPath $cleanupScript)) {
  throw "Interactive memory cleanup script not found: $cleanupScript"
}

$cleanupTimeSpan = [TimeSpan]::ParseExact($CleanupAt, "hh\:mm", $null)
$cleanupTime = (Get-Date).Date.Add($cleanupTimeSpan)
$powershell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$arguments = "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$cleanupScript`" -PrivateMemoryThresholdBytes $PrivateMemoryThresholdBytes"

$action = New-ScheduledTaskAction `
  -Execute $powershell `
  -Argument $arguments `
  -WorkingDirectory $WorkspaceRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $cleanupTime
$taskPrincipal = New-ScheduledTaskPrincipal `
  -UserId "SYSTEM" `
  -RunLevel Highest `
  -LogonType ServiceAccount
$settings = New-ScheduledTaskSettingsSet `
  -Hidden `
  -AllowStartIfOnBatteries `
  -DontStopIfGoingOnBatteries `
  -StartWhenAvailable `
  -MultipleInstances IgnoreNew `
  -ExecutionTimeLimit (New-TimeSpan -Minutes 2)

Register-ScheduledTask `
  -TaskName $TaskName `
  -Action $action `
  -Trigger $trigger `
  -Principal $taskPrincipal `
  -Settings $settings `
  -Description "Reclaims runaway Windows Terminal or ctfmon memory without stopping Tiro, MT5, SSH, or the interactive session." `
  -Force | Out-Null

$service = Get-Service -Name "sshd" -ErrorAction Stop
Set-Service -Name "sshd" -StartupType Automatic

$sc = Join-Path $env:SystemRoot "System32\sc.exe"
& $sc failure sshd reset= 86400 actions= restart/15000/restart/60000/restart/300000 | Out-Null
if ($LASTEXITCODE -ne 0) {
  throw "Failed to configure sshd service recovery actions."
}
& $sc failureflag sshd 1 | Out-Null
if ($LASTEXITCODE -ne 0) {
  throw "Failed to enable sshd recovery for non-crash failures."
}

if ($service.Status -ne "Running") {
  Start-Service -Name "sshd"
}

Start-ScheduledTask -TaskName $TaskName

[pscustomobject]@{
  ok = $true
  task_name = $TaskName
  cleanup_at = $CleanupAt
  threshold_bytes = $PrivateMemoryThresholdBytes
  principal = "SYSTEM"
  cleanup_script = $cleanupScript
  sshd_startup_type = "Automatic"
  sshd_recovery_delays_ms = @(15000, 60000, 300000)
} | ConvertTo-Json -Depth 4
