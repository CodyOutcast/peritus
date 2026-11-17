param(
  [string]$TaskName = "TiroWebsiteDnsHttpsProxy",
  [string]$WorkspaceRoot = "",
  [string]$NginxRoot = "C:\ProgramData\Tiro\nginx",
  [string]$CertificateRoot = "C:\ProgramData\Tiro\website-dns-https\certificates",
  [string]$Domain = "api.quesx.com",
  [string]$ExpectedPublicIp = "43.173.72.35"
)

$ErrorActionPreference = "Stop"

function Test-NginxConfiguration {
  param([string]$Executable, [string]$Root)
  $previousPreference = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try { & $Executable -p "$Root\" -c "conf\nginx.conf" -t 2>$null; return $LASTEXITCODE -eq 0 }
  finally { $ErrorActionPreference = $previousPreference }
}

if ([string]::IsNullOrWhiteSpace($WorkspaceRoot)) { $WorkspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path }
else { $WorkspaceRoot = (Resolve-Path $WorkspaceRoot).Path }
if ($Domain -ne "api.quesx.com") { throw "The proxy hostname must be api.quesx.com." }
$dns = @(Resolve-DnsName $Domain -Type A -Server 1.1.1.1 -DnsOnly -ErrorAction SilentlyContinue | Where-Object { $_.Type -eq "A" } | Select-Object -ExpandProperty IPAddress)
if ($dns.Count -ne 1 -or $dns[0] -ne $ExpectedPublicIp) { throw "The required DNS-only A record is not active." }

$nginx = Join-Path $NginxRoot "nginx.exe"
$fullChain = Join-Path $CertificateRoot "$Domain-chain.pem"
$privateKey = Join-Path $CertificateRoot "$Domain-key.pem"
$openssl = "C:\Program Files\Git\usr\bin\openssl.exe"
foreach ($path in @($nginx, $fullChain, $privateKey, $openssl)) { if (-not (Test-Path -LiteralPath $path)) { throw "Required DNS HTTPS file not found: $path" } }

$previousPreference = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try { & $openssl x509 -in $fullChain -noout -checkhost $Domain 2>$null; $hostValid = $LASTEXITCODE -eq 0 }
finally { $ErrorActionPreference = $previousPreference }
if (-not $hostValid) { throw "The certificate is not valid for $Domain." }

$repoConfig = Join-Path $WorkspaceRoot "config\website_dns_https\nginx.conf"
$repoHeaders = Join-Path $WorkspaceRoot "config\website_dns_https\website-dns-proxy-headers.conf"
$targetConfig = Join-Path $NginxRoot "conf\nginx.conf"
$targetHeaders = Join-Path $NginxRoot "conf\website-dns-proxy-headers.conf"
Copy-Item -LiteralPath $repoConfig -Destination $targetConfig -Force
Copy-Item -LiteralPath $repoHeaders -Destination $targetHeaders -Force
New-Item -ItemType Directory -Force -Path (Join-Path $NginxRoot "logs"),(Join-Path $NginxRoot "temp\client_body"),(Join-Path $NginxRoot "temp\proxy") | Out-Null
if (-not (Test-NginxConfiguration -Executable $nginx -Root $NginxRoot)) { throw "NGINX DNS HTTPS configuration validation failed." }

$websiteEnv = Join-Path $WorkspaceRoot "local_work\control\website_api.env"
if (-not (Test-Path -LiteralPath $websiteEnv)) { throw "Website API service environment not found: $websiteEnv" }
$lines = @(Get-Content -LiteralPath $websiteEnv | Where-Object { $_ -notmatch '^TIRO_WEBSITE_TRUST_PROXY=' })
$lines += "TIRO_WEBSITE_TRUST_PROXY=true"
Set-Content -LiteralPath $websiteEnv -Value $lines -Encoding ascii
$restartScript = Join-Path $WorkspaceRoot "scripts\restart_website_api_service.ps1"
$restartResult = & $restartScript -WorkspaceRoot $WorkspaceRoot | ConvertFrom-Json
if (-not $restartResult.ok) { throw "Website API restart failed while enabling trusted proxy mode." }

$firewallInstaller = Join-Path $WorkspaceRoot "scripts\install_website_dns_https_firewall.ps1"
$firewallResult = & $firewallInstaller | ConvertFrom-Json
if (-not $firewallResult.ok) { throw "DNS HTTPS firewall installation failed." }

$starter = Join-Path $WorkspaceRoot "scripts\start_website_dns_https_proxy.mjs"
$node = (Get-Command node.exe -ErrorAction Stop).Source
$action = New-ScheduledTaskAction -Execute $node -Argument "`"$starter`" --nginx-root `"$NginxRoot`" --certificate-root `"$CertificateRoot`"" -WorkingDirectory $WorkspaceRoot
$watchdogTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 3650)
$triggers = @((New-ScheduledTaskTrigger -AtStartup),$watchdogTrigger)
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -RunLevel Highest -LogonType ServiceAccount
$settings = New-ScheduledTaskSettingsSet -Hidden -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Principal $principal -Settings $settings -Description "Runs the private-network api.quesx.com HTTPS proxy." -Force | Out-Null
$reloadScript = Join-Path $WorkspaceRoot "scripts\reload_website_dns_https_proxy.ps1"
$reloadResult = & $reloadScript -NginxRoot $NginxRoot -CertificateRoot $CertificateRoot -Domain $Domain | ConvertFrom-Json
if (-not $reloadResult.ok) { throw "DNS HTTPS proxy reload failed." }
Start-ScheduledTask -TaskName $TaskName

$monitorInstaller = Join-Path $WorkspaceRoot "scripts\install_website_dns_https_monitor_task.ps1"
$monitorResult = & $monitorInstaller -WorkspaceRoot $WorkspaceRoot | ConvertFrom-Json
if (-not $monitorResult.ok) { throw "DNS HTTPS monitoring task installation failed." }

[pscustomobject]@{ ok = $true; task_name = $TaskName; origin = "https://$Domain"; listener = "172.26.0.5:443"; upstream = "127.0.0.1:18889"; allowed_client = "172.26.0.16/32"; monitor_task = $monitorResult.task_name; certificate_private_key_returned = $false } | ConvertTo-Json -Depth 4
