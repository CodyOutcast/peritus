param(
  [string]$Domain = "api.quesx.com",
  [string]$ConfigurationRoot = "C:\ProgramData\Tiro\website-dns-https",
  [string]$WinAcmeRoot = "C:\ProgramData\Tiro\win-acme"
)

$ErrorActionPreference = "Stop"
if ($Domain -ne "api.quesx.com") { throw "This dry-run is restricted to api.quesx.com." }
$wacs = Join-Path $WinAcmeRoot "wacs.exe"
$workspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$challengeScript = Join-Path $workspaceRoot "scripts\cloudflare_website_dns_challenge.ps1"
$reloadScript = Join-Path $workspaceRoot "scripts\reload_website_dns_https_proxy.ps1"
$deploymentMetadata = Join-Path $ConfigurationRoot "deployment-metadata.json"
foreach ($path in @($wacs, $challengeScript, $reloadScript, $deploymentMetadata, (Join-Path $ConfigurationRoot "cloudflare-api-token.txt"), (Join-Path $ConfigurationRoot "cloudflare-zone-id.txt"))) { if (-not (Test-Path -LiteralPath $path)) { throw "ACME dry-run prerequisite missing: $path" } }
$operationsEmail = (Get-Content -Raw -LiteralPath $deploymentMetadata | ConvertFrom-Json).certificate_operations_email
if ($operationsEmail -notmatch '^[^@\s]+@[^@\s]+\.[^@\s]+$') { throw "Certificate operations email is missing or invalid." }

$dryRunRoot = Join-Path $ConfigurationRoot "acme-dry-run"
New-Item -ItemType Directory -Force -Path $dryRunRoot | Out-Null
$friendlyName = "Tiro Website DNS HTTPS dry run"
$stagingBaseUri = "https://acme-staging-v02.api.letsencrypt.org/"
$listOutput = (& $wacs --baseuri $stagingBaseUri --list --closeonfinish 2>&1 | Out-String)
if ($listOutput -match [regex]::Escape($friendlyName)) {
  & $wacs --baseuri $stagingBaseUri --renew --force --friendlyname $friendlyName --closeonfinish
} else {
  & $wacs --baseuri $stagingBaseUri --source manual --host $Domain --commonname $Domain --friendlyname $friendlyName --validationmode dns-01 --validation script --dnsscript $challengeScript --dnsscriptparallelism 0 --store pemfiles --pemfilespath $dryRunRoot --pemfilesname $Domain --installation script --script $reloadScript --emailaddress $operationsEmail --notaskscheduler --closeonfinish --accepttos
}
if ($LASTEXITCODE -ne 0) { throw "ACME DNS-01 staging dry-run failed with exit code $LASTEXITCODE." }

$metadataPath = Join-Path $ConfigurationRoot "renewal-metadata.json"
[ordered]@{ last_successful_staging_dry_run_at = (Get-Date).ToUniversalTime().ToString("o"); domain = $Domain; validation = "dns-01"; acme_server = "LetsEncrypt staging"; credential_value_recorded = $false } | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $metadataPath -Encoding utf8
[pscustomobject]@{ ok = $true; domain = $Domain; staging_dry_run = "passed"; metadata = $metadataPath; credential_returned = $false } | ConvertTo-Json
