param(
  [string]$NginxRoot = "C:\ProgramData\Tiro\nginx",
  [string]$CertificateRoot = "C:\ProgramData\Tiro\website-dns-https\certificates",
  [string]$Domain = "api.quesx.com"
)

$ErrorActionPreference = "Stop"

function Invoke-NginxReloadAsSystem {
  param(
    [string]$NginxRoot,
    [string]$NginxExecutable
  )
  $taskName = "TiroWebsiteDnsHttpsProxyReload"
  $argument = "-p `"$NginxRoot`" -c `"conf\nginx.conf`" -s reload"
  $action = New-ScheduledTaskAction -Execute $NginxExecutable -Argument $argument -WorkingDirectory $NginxRoot
  $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5)
  $principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -RunLevel Highest -LogonType ServiceAccount
  $settings = New-ScheduledTaskSettingsSet -Hidden -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
  Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
  try {
    Start-ScheduledTask -TaskName $taskName
    $deadline = (Get-Date).AddSeconds(30)
    do {
      Start-Sleep -Milliseconds 200
      $task = Get-ScheduledTask -TaskName $taskName
    } while ($task.State -in @("Running", "Queued") -and (Get-Date) -lt $deadline)
    $info = Get-ScheduledTaskInfo -TaskName $taskName
    if ($task.State -in @("Running", "Queued") -or $info.LastTaskResult -ne 0) {
      throw "NGINX reload failed in the SYSTEM deployment task."
    }
  } finally {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
  }
}

$nginx = Join-Path $NginxRoot "nginx.exe"
$config = Join-Path $NginxRoot "conf\nginx.conf"
$fullChain = Join-Path $CertificateRoot "$Domain-chain.pem"
$privateKey = Join-Path $CertificateRoot "$Domain-key.pem"
if (-not (Test-Path -LiteralPath $config) -or
    -not (Select-String -LiteralPath $config -SimpleMatch "listen 172.26.0.5:443 ssl;" -Quiet) -or
    -not (Select-String -LiteralPath $config -SimpleMatch "location ^~ /api/website/v1/" -Quiet) -or
    -not (Select-String -LiteralPath $config -SimpleMatch "location ^~ /api/website/v2/" -Quiet)) {
  [pscustomobject]@{ ok = $true; reloaded = $false; reason = "proxy_not_installed_yet" } | ConvertTo-Json
  exit 0
}
foreach ($path in @($nginx, $fullChain, $privateKey)) { if (-not (Test-Path -LiteralPath $path)) { throw "Required renewal deployment file not found: $path" } }

$previousPreference = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try { & $nginx -p "$NginxRoot\" -c "conf\nginx.conf" -t 2>$null; $valid = $LASTEXITCODE -eq 0 }
finally { $ErrorActionPreference = $previousPreference }
if (-not $valid) { throw "Refusing certificate deployment because nginx -t failed." }

$listener = Get-NetTCPConnection -State Listen -LocalAddress 172.26.0.5 -LocalPort 443 -ErrorAction SilentlyContinue
if ($listener) {
  Invoke-NginxReloadAsSystem -NginxRoot $NginxRoot -NginxExecutable $nginx
} else {
  $starter = Join-Path (Resolve-Path (Join-Path $PSScriptRoot "..")).Path "scripts\start_website_dns_https_proxy.mjs"
  $node = (Get-Command node.exe -ErrorAction Stop).Source
  & $node $starter --nginx-root $NginxRoot --certificate-root $CertificateRoot
  if ($LASTEXITCODE -ne 0) { throw "NGINX start failed after certificate issuance." }
}

[pscustomobject]@{ ok = $true; reloaded = [bool]$listener; hostname = $Domain; certificate_private_key_returned = $false } | ConvertTo-Json
