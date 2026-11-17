param(
  [string]$TaskName = "TiroReverseTunnel",
  [string]$WorkspaceRoot = "",
  [string]$CredentialFile = ""
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($WorkspaceRoot)) {
  $WorkspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
} else {
  $WorkspaceRoot = (Resolve-Path $WorkspaceRoot).Path
}
if ([string]::IsNullOrWhiteSpace($CredentialFile)) {
  $CredentialFile = Join-Path $WorkspaceRoot "local_work\control\reverse_tunnel_credential.xml"
}

$starter = Join-Path $WorkspaceRoot "scripts\start_reverse_tunnel.ps1"
if (-not (Test-Path -LiteralPath $starter)) { throw "Tunnel starter not found: $starter" }
if (-not (Test-Path -LiteralPath $CredentialFile)) { throw "Tunnel credential not found: $CredentialFile" }

$powershell = (Get-Command powershell.exe).Source
$arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$starter`" -WorkspaceRoot `"$WorkspaceRoot`" -CredentialFile `"$CredentialFile`""
$action = New-ScheduledTaskAction -Execute $powershell -Argument $arguments -WorkingDirectory $WorkspaceRoot
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$watchdogTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 3650)
$triggers = @((New-ScheduledTaskTrigger -AtStartup), (New-ScheduledTaskTrigger -AtLogOn -User $identity), $watchdogTrigger)
$principal = New-ScheduledTaskPrincipal -UserId $identity -RunLevel Highest -LogonType Interactive
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Days 0) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Principal $principal -Settings $settings -Description "Maintains the private reverse SSH tunnel from the frontend VPS to the Tiro management API." -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

[pscustomobject]@{ ok=$true; task_name=$TaskName; principal=$identity; workspace_root=$WorkspaceRoot; credential_file=$CredentialFile } | ConvertTo-Json -Depth 3
