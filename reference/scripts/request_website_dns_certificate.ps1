param(
  [Parameter(Mandatory = $true)][ValidatePattern('^[^@\s]+@[^@\s]+\.[^@\s]+$')][string]$CertificateOperationsEmail,
  [Parameter(Mandatory = $true)][string]$CloudflareApiTokenFile,
  [Parameter(Mandatory = $true)][ValidatePattern('^[a-fA-F0-9]{32}$')][string]$CloudflareZoneId,
  [string]$Domain = "api.quesx.com",
  [string]$ExpectedPublicIp = "43.173.72.35",
  [string]$ConfigurationRoot = "C:\ProgramData\Tiro\website-dns-https",
  [string]$WinAcmeRoot = "C:\ProgramData\Tiro\win-acme"
)

$ErrorActionPreference = "Stop"
if ($Domain -ne "api.quesx.com") { throw "This deployment is restricted to api.quesx.com." }
if (-not (Test-Path -LiteralPath $CloudflareApiTokenFile)) { throw "Cloudflare API token file not found." }
$sourceToken = (Get-Content -Raw -LiteralPath $CloudflareApiTokenFile).Trim()
if ($sourceToken.Length -lt 20) { throw "Cloudflare API token file is empty or invalid." }

$resolved = @(Resolve-DnsName $Domain -Type A -Server 1.1.1.1 -DnsOnly -ErrorAction SilentlyContinue | Where-Object { $_.Type -eq "A" } | Select-Object -ExpandProperty IPAddress)
if ($resolved.Count -ne 1 -or $resolved[0] -ne $ExpectedPublicIp) {
  throw "Public DNS must contain one DNS-only A record for $Domain -> $ExpectedPublicIp before certificate issuance."
}
$nameServers = @(Resolve-DnsName "quesx.com" -Type NS -ErrorAction Stop | Select-Object -ExpandProperty NameHost)
if (-not ($nameServers | Where-Object { $_ -like "*.ns.cloudflare.com" })) { throw "quesx.com is not currently delegated to Cloudflare nameservers." }

$wacs = Join-Path $WinAcmeRoot "wacs.exe"
$workspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$challengeScript = Join-Path $workspaceRoot "scripts\cloudflare_website_dns_challenge.ps1"
$reloadScript = Join-Path $workspaceRoot "scripts\reload_website_dns_https_proxy.ps1"
foreach ($path in @($wacs, $challengeScript, $reloadScript)) { if (-not (Test-Path -LiteralPath $path)) { throw "Required ACME deployment file not found: $path" } }

$certificateRoot = Join-Path $ConfigurationRoot "certificates"
New-Item -ItemType Directory -Force -Path $ConfigurationRoot,$certificateRoot | Out-Null
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$directoryAcl = New-Object System.Security.AccessControl.DirectorySecurity
$directoryAcl.SetAccessRuleProtection($true, $false)
$directoryAcl.SetOwner([System.Security.Principal.NTAccount]::new($identity))
$inheritance = [System.Security.AccessControl.InheritanceFlags]"ContainerInherit, ObjectInherit"
$propagation = [System.Security.AccessControl.PropagationFlags]::None
$directoryAcl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new($identity, "FullControl", $inheritance, $propagation, "Allow"))
$directoryAcl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new("SYSTEM", "FullControl", $inheritance, $propagation, "Allow"))
Set-Acl -LiteralPath $ConfigurationRoot -AclObject $directoryAcl

$tokenDestination = Join-Path $ConfigurationRoot "cloudflare-api-token.txt"
$zoneDestination = Join-Path $ConfigurationRoot "cloudflare-zone-id.txt"
Set-Content -LiteralPath $tokenDestination -Value $sourceToken -Encoding ascii -NoNewline
Set-Content -LiteralPath $zoneDestination -Value $CloudflareZoneId.ToLowerInvariant() -Encoding ascii -NoNewline
foreach ($path in @($tokenDestination, $zoneDestination)) {
  $fileAcl = New-Object System.Security.AccessControl.FileSecurity
  $fileAcl.SetAccessRuleProtection($true, $false)
  $fileAcl.SetOwner([System.Security.Principal.NTAccount]::new($identity))
  $fileAcl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new($identity, "FullControl", "Allow"))
  $fileAcl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new("SYSTEM", "FullControl", "Allow"))
  Set-Acl -LiteralPath $path -AclObject $fileAcl
}

$friendlyName = "Tiro Website DNS HTTPS api.quesx.com"
$arguments = @(
  "--source", "manual", "--host", $Domain, "--commonname", $Domain,
  "--friendlyname", $friendlyName,
  "--validationmode", "dns-01", "--validation", "script", "--dnsscript", $challengeScript, "--dnsscriptparallelism", "0",
  "--store", "pemfiles", "--pemfilespath", $certificateRoot, "--pemfilesname", $Domain,
  "--installation", "script", "--script", $reloadScript,
  "--emailaddress", $CertificateOperationsEmail, "--accepttos"
)
& $wacs @arguments
if ($LASTEXITCODE -ne 0) { throw "win-acme certificate request failed with exit code $LASTEXITCODE." }

$fullChain = Join-Path $certificateRoot "$Domain-chain.pem"
$privateKey = Join-Path $certificateRoot "$Domain-key.pem"
foreach ($path in @($fullChain, $privateKey)) { if (-not (Test-Path -LiteralPath $path)) { throw "Expected ACME certificate output not found: $path" } }

[ordered]@{
  configured_at = (Get-Date).ToUniversalTime().ToString("o")
  domain = $Domain
  dns_provider = "Cloudflare"
  dns_validation = "DNS-01 automated script"
  public_a_record = $ExpectedPublicIp
  certificate_operations_email = $CertificateOperationsEmail
  certificate_root = $certificateRoot
  renewal_owner = "backend infrastructure owner"
  cloudflare_credential_value_recorded = $false
  cloudflare_zone_id_recorded_in_public_output = $false
} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $ConfigurationRoot "deployment-metadata.json") -Encoding utf8

[pscustomobject]@{ ok = $true; domain = $Domain; certificate = $fullChain; private_key = $privateKey; renewal_task = "win-acme renew*"; credential_returned = $false } | ConvertTo-Json -Depth 4
