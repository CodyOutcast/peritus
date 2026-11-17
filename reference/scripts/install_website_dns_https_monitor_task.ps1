param(
  [string]$TaskName = "TiroWebsiteDnsHttpsMonitor",
  [string]$WorkspaceRoot = ""
)

$ErrorActionPreference = "Stop"
if ([string]::IsNullOrWhiteSpace($WorkspaceRoot)) { $WorkspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path } else { $WorkspaceRoot = (Resolve-Path $WorkspaceRoot).Path }
$monitor = Join-Path $WorkspaceRoot "scripts\check_website_dns_https_status.mjs"
$logRotation = Join-Path $WorkspaceRoot "scripts\rotate_website_dns_https_logs.mjs"
foreach ($path in @($monitor,$logRotation)) { if (-not (Test-Path -LiteralPath $path)) { throw "DNS HTTPS operations script not found: $path" } }

foreach ($oldName in @("TiroWebsiteHttpsMonitor","TiroWebsiteHttpsLogRotation")) { if (Get-ScheduledTask -TaskName $oldName -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $oldName -Confirm:$false } }
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -RunLevel Highest -LogonType ServiceAccount
$settings = New-ScheduledTaskSettingsSet -Hidden -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
$node = (Get-Command node.exe -ErrorAction Stop).Source
$monitorAction = New-ScheduledTaskAction -Execute $node -Argument "`"$monitor`" --workspace-root `"$WorkspaceRoot`" --append-log --quiet" -WorkingDirectory $WorkspaceRoot
Register-ScheduledTask -TaskName $TaskName -Action $monitorAction -Trigger @((New-ScheduledTaskTrigger -Daily -At "08:00"),(New-ScheduledTaskTrigger -AtStartup)) -Principal $principal -Settings $settings -Description "Checks api.quesx.com DNS, certificate, renewal, private listener, and runtime projection state." -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

$rotationTaskName = "TiroWebsiteDnsHttpsLogRotation"
$rotationAction = New-ScheduledTaskAction -Execute $node -Argument "`"$logRotation`" --quiet" -WorkingDirectory $WorkspaceRoot
Register-ScheduledTask -TaskName $rotationTaskName -Action $rotationAction -Trigger (New-ScheduledTaskTrigger -Daily -At "07:55") -Principal $principal -Settings $settings -Description "Bounds sanitized api.quesx.com Nginx logs." -Force | Out-Null
[pscustomobject]@{ ok = $true; task_name = $TaskName; schedule = "daily 08:00 plus startup"; log_rotation_task = $rotationTaskName; log_rotation_schedule = "daily 07:55"; log = (Join-Path $WorkspaceRoot "local_work\logs\website_dns_https_monitor.jsonl") } | ConvertTo-Json
