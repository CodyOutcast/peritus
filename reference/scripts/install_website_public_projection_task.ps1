param(
  [string]$TaskName = "TiroWebsitePublicProjectionRefresh",
  [string]$WorkspaceRoot = "",
  [int]$RefreshHours = 12,
  [string]$PublisherIdentity = "tiro-website-scheduled-publisher",
  [switch]$SkipImmediateRun
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($WorkspaceRoot)) {
  $WorkspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
} else {
  $WorkspaceRoot = (Resolve-Path $WorkspaceRoot).Path
}
if ($RefreshHours -lt 12 -or $RefreshHours -gt 168) { throw "RefreshHours must be between 12 and 168 to preserve the website publication contract." }
if ($PublisherIdentity -notmatch '^[A-Za-z0-9][A-Za-z0-9:._-]{0,119}$') { throw "PublisherIdentity must be a stable 1-120 character service identity." }

$node = (Get-Command node.exe -ErrorAction Stop).Source
$refresher = Join-Path $WorkspaceRoot "scripts\refresh_website_public_projection.mjs"
if (-not (Test-Path -LiteralPath $refresher)) { throw "Website public projection refresher not found: $refresher" }

$action = New-ScheduledTaskAction `
  -Execute $node `
  -Argument "`"$refresher`" --workspace-root `"$WorkspaceRoot`" --activate --approved-by `"$PublisherIdentity`" --quiet" `
  -WorkingDirectory $WorkspaceRoot
$periodicTrigger = New-ScheduledTaskTrigger `
  -Once `
  -At (Get-Date).AddHours($RefreshHours) `
  -RepetitionInterval (New-TimeSpan -Hours $RefreshHours) `
  -RepetitionDuration (New-TimeSpan -Days 3650)
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $identity -RunLevel Highest -LogonType Interactive
$settings = New-ScheduledTaskSettingsSet `
  -Hidden `
  -AllowStartIfOnBatteries `
  -DontStopIfGoingOnBatteries `
  -StartWhenAvailable `
  -MultipleInstances IgnoreNew `
  -ExecutionTimeLimit (New-TimeSpan -Minutes 8) `
  -RestartCount 2 `
  -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask `
  -TaskName $TaskName `
  -Action $action `
  -Trigger $periodicTrigger `
  -Principal $principal `
  -Settings $settings `
  -Description "Builds, validates, and atomically publishes the sanitized Tiro website projection every $RefreshHours hours." `
  -Force | Out-Null

if (-not $SkipImmediateRun) {
  Start-ScheduledTask -TaskName $TaskName
}

[pscustomobject]@{
  ok = $true
  task_name = $TaskName
  principal = $identity
  hidden = $true
  refresh_hours = $RefreshHours
  automatic_activation = $true
  publisher_identity = $PublisherIdentity
  started_immediately = -not $SkipImmediateRun
  workspace_root = $WorkspaceRoot
  refresher = $refresher
  status_file = (Join-Path $WorkspaceRoot "local_work\control\website_public_projection_status.json")
  log_file = (Join-Path $WorkspaceRoot "local_work\logs\website_public_projection_refresh.jsonl")
} | ConvertTo-Json -Depth 4
