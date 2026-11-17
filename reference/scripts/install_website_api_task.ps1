param(
  [string]$TaskName = "TiroWebsiteApi",
  [string]$WorkspaceRoot = "",
  [int]$Port = 18889,
  [string]$PublicationRoot = "",
  [string]$ServiceEnvFile = "",
  [string]$AllowedOrigins = "https://metamind.metasignalspro.com,https://metasignalspro.com,https://www.metasignalspro.com",
  [string]$DestinationHosts = "metasignalspro.com,www.metasignalspro.com,metamind.metasignalspro.com,darwinex.com,www.darwinex.com",
  [string]$MediaHosts = ""
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($WorkspaceRoot)) {
  $WorkspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
} else {
  $WorkspaceRoot = (Resolve-Path $WorkspaceRoot).Path
}

$node = (Get-Command node.exe).Source
$server = Join-Path $WorkspaceRoot "services\website_api\server.mjs"
$wrapper = Join-Path $WorkspaceRoot "scripts\start_tiro_node_singleton.mjs"
if (-not (Test-Path -LiteralPath $server)) { throw "Website API server not found: $server" }
if (-not (Test-Path -LiteralPath $wrapper)) { throw "Singleton task wrapper not found: $wrapper" }
if ($Port -lt 1 -or $Port -gt 65535) { throw "Port must be between 1 and 65535." }

$controlRoot = Join-Path $WorkspaceRoot "local_work\control"
if ([string]::IsNullOrWhiteSpace($PublicationRoot)) { $PublicationRoot = Join-Path $WorkspaceRoot "website_publications" }
if ([string]::IsNullOrWhiteSpace($ServiceEnvFile)) { $ServiceEnvFile = Join-Path $controlRoot "website_api.env" }
$PublicationRoot = [System.IO.Path]::GetFullPath($PublicationRoot)
$ServiceEnvFile = [System.IO.Path]::GetFullPath($ServiceEnvFile)
New-Item -ItemType Directory -Force -Path $PublicationRoot,(Split-Path -Parent $ServiceEnvFile) | Out-Null

$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
foreach ($obsoleteCredential in @("website_api_token.txt","website_api_token.previous.txt","website_api_security_metadata.json")) {
  $obsoletePath = Join-Path $controlRoot $obsoleteCredential
  if (Test-Path -LiteralPath $obsoletePath) { Remove-Item -LiteralPath $obsoletePath -Force }
}

$serviceEnv = @(
  "TIRO_WEBSITE_BIND=127.0.0.1"
  "TIRO_WEBSITE_PORT=$Port"
  "TIRO_WEBSITE_PUBLICATION_ROOT=$PublicationRoot"
  "TIRO_WEBSITE_ALLOWED_ORIGINS=$AllowedOrigins"
  "TIRO_WEBSITE_DESTINATION_HOSTS=$DestinationHosts"
)
if (-not [string]::IsNullOrWhiteSpace($MediaHosts)) { $serviceEnv += "TIRO_WEBSITE_MEDIA_HOSTS=$MediaHosts" }
Set-Content -LiteralPath $ServiceEnvFile -Value $serviceEnv -Encoding ascii
$action = New-ScheduledTaskAction `
  -Execute $node `
  -Argument "`"$wrapper`" --script `"$server`" --workspace-root `"$WorkspaceRoot`" --env-file `"$ServiceEnvFile`"" `
  -WorkingDirectory $WorkspaceRoot

$watchdogTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 3650)
$triggers = @(
  (New-ScheduledTaskTrigger -AtStartup),
  (New-ScheduledTaskTrigger -AtLogOn -User $identity),
  $watchdogTrigger
)
$principal = New-ScheduledTaskPrincipal -UserId $identity -RunLevel Highest -LogonType Interactive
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
  -Description "Runs the isolated, read-only MetaMind website API continuously." `
  -Force | Out-Null

Start-ScheduledTask -TaskName $TaskName

[pscustomobject]@{
  ok = $true
  task_name = $TaskName
  principal = $identity
  workspace_root = $WorkspaceRoot
  server = $server
  publication_root = $PublicationRoot
  authentication = "intentionally_disabled"
  service_env_file = $ServiceEnvFile
  port = $Port
  node = $node
  wrapper = $wrapper
} | ConvertTo-Json -Depth 4
