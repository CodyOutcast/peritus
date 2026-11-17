param(
  [string]$TaskName = "TiroWebsiteApi",
  [string]$WorkspaceRoot = ""
)

$ErrorActionPreference = "Stop"
if ([string]::IsNullOrWhiteSpace($WorkspaceRoot)) { $WorkspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path }
else { $WorkspaceRoot = (Resolve-Path $WorkspaceRoot).Path }
$serverPath = [System.IO.Path]::GetFullPath((Join-Path $WorkspaceRoot "services\website_api\server.mjs"))
$wrapperPath = [System.IO.Path]::GetFullPath((Join-Path $WorkspaceRoot "scripts\start_tiro_node_singleton.mjs"))
$serviceEnvPath = [System.IO.Path]::GetFullPath((Join-Path $WorkspaceRoot "local_work\control\website_api.env"))
$node = (Get-Command node.exe).Source
foreach ($path in @($serverPath, $wrapperPath, $serviceEnvPath, $node)) {
  if (-not (Test-Path -LiteralPath $path)) { throw "Required website API restart file not found: $path" }
}

$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop
Disable-ScheduledTask -TaskName $TaskName | Out-Null
$wrappers = @(Get-CimInstance Win32_Process | Where-Object {
  $_.Name -eq "node.exe" -and $_.CommandLine -match [regex]::Escape($wrapperPath) -and $_.CommandLine -match [regex]::Escape($serverPath)
})
foreach ($wrapper in $wrappers) { Stop-Process -Id $wrapper.ProcessId -Force -ErrorAction SilentlyContinue }
$targets = @(Get-CimInstance Win32_Process | Where-Object {
  $_.Name -eq "node.exe" -and $_.CommandLine -match [regex]::Escape($serverPath) -and $_.CommandLine -notmatch "start_tiro_node_singleton"
})
if ($targets.Count -gt 1) { throw "Refusing to restart: found $($targets.Count) website API server processes." }
$oldPid = if ($targets.Count) { $targets[0].ProcessId } else { $null }
if ($oldPid) { Stop-Process -Id $oldPid -Force }

$stopDeadline = (Get-Date).AddSeconds(10)
while ($oldPid -and (Get-Process -Id $oldPid -ErrorAction SilentlyContinue) -and (Get-Date) -lt $stopDeadline) {
  Start-Sleep -Milliseconds 200
}
if ($oldPid -and (Get-Process -Id $oldPid -ErrorAction SilentlyContinue)) {
  Enable-ScheduledTask -TaskName $TaskName | Out-Null
  throw "Website API process $oldPid did not stop cleanly."
}

try {
  & $node $wrapperPath --script $serverPath --workspace-root $WorkspaceRoot --env-file $serviceEnvPath
  if ($LASTEXITCODE -ne 0) { throw "Website API singleton wrapper failed with exit code $LASTEXITCODE." }
} finally {
  Enable-ScheduledTask -TaskName $TaskName | Out-Null
}
$deadline = (Get-Date).AddSeconds(90)
do {
  Start-Sleep -Milliseconds 250
  $newTargets = @(Get-CimInstance Win32_Process | Where-Object {
    $_.Name -eq "node.exe" -and $_.CommandLine -match [regex]::Escape($serverPath) -and $_.CommandLine -notmatch "start_tiro_node_singleton"
  })
  $listener = @(Get-NetTCPConnection -State Listen -LocalAddress 127.0.0.1 -LocalPort 18889 -ErrorAction SilentlyContinue)
  $newPid = if ($newTargets.Count -eq 1) { [int]$newTargets[0].ProcessId } else { 0 }
  $ready = $newTargets.Count -eq 1 -and $newPid -ne $oldPid -and $listener.Count -eq 1 -and [int]$listener[0].OwningProcess -eq $newPid
} while (-not $ready -and (Get-Date) -lt $deadline)
if (-not $ready) { throw "Website API did not restart with one new process owning 127.0.0.1:18889." }

# Do not report success for a process that only survived its initial bind.
Start-Sleep -Seconds 2
$stableTarget = Get-CimInstance Win32_Process -Filter "ProcessId = $newPid" -ErrorAction SilentlyContinue
$stableListener = @(Get-NetTCPConnection -State Listen -LocalAddress 127.0.0.1 -LocalPort 18889 -ErrorAction SilentlyContinue)
if (-not $stableTarget -or $stableListener.Count -ne 1 -or [int]$stableListener[0].OwningProcess -ne $newPid) {
  throw "Website API failed the post-restart stability check."
}

[pscustomobject]@{
  ok = $true
  task_name = $TaskName
  old_pid = $oldPid
  new_pid = $newPid
  listener = "127.0.0.1:18889"
} | ConvertTo-Json -Depth 4
