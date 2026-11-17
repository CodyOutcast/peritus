param(
  [Parameter(Mandatory = $true)][ValidateSet("create", "delete")][string]$Action,
  [Parameter(Mandatory = $true)][string]$Identifier,
  [Parameter(Mandatory = $true)][string]$RecordName,
  [Parameter(Mandatory = $true)][string]$Token,
  [string]$ConfigurationRoot = "C:\ProgramData\Tiro\website-dns-https"
)

$ErrorActionPreference = "Stop"
$expectedIdentifier = "api.quesx.com"
$expectedRecord = "_acme-challenge.api.quesx.com"
if ($Identifier.TrimEnd('.').ToLowerInvariant() -ne $expectedIdentifier) { throw "Refusing DNS challenge for an unexpected identifier." }
if ($RecordName.TrimEnd('.').ToLowerInvariant() -ne $expectedRecord) { throw "Refusing DNS challenge update outside the expected record." }
if ($Token.Length -lt 20 -or $Token.Length -gt 512 -or $Token -notmatch '^[A-Za-z0-9_-]+$') { throw "The DNS challenge token has an invalid shape." }

$tokenPath = Join-Path $ConfigurationRoot "cloudflare-api-token.txt"
$zoneIdPath = Join-Path $ConfigurationRoot "cloudflare-zone-id.txt"
foreach ($path in @($tokenPath, $zoneIdPath)) { if (-not (Test-Path -LiteralPath $path)) { throw "DNS challenge configuration is incomplete." } }
$apiToken = (Get-Content -Raw -LiteralPath $tokenPath).Trim()
$zoneId = (Get-Content -Raw -LiteralPath $zoneIdPath).Trim()
if ($apiToken.Length -lt 20) { throw "Cloudflare API token file is empty or invalid." }
if ($zoneId -notmatch '^[a-fA-F0-9]{32}$') { throw "Cloudflare zone ID is invalid." }

$headers = @{ Authorization = "Bearer $apiToken"; "Content-Type" = "application/json" }
$baseUri = "https://api.cloudflare.com/client/v4/zones/$zoneId/dns_records"
$escapedName = [uri]::EscapeDataString($expectedRecord)
$records = Invoke-RestMethod -UseBasicParsing -Method Get -Uri "${baseUri}?type=TXT&name=$escapedName" -Headers $headers
if (-not $records.success) { throw "Cloudflare DNS record lookup failed." }
$matching = @($records.result | Where-Object { $_.type -eq "TXT" -and $_.name.TrimEnd('.').ToLowerInvariant() -eq $expectedRecord -and $_.content -eq $Token })

if ($Action -eq "create" -and -not $matching.Count) {
  $body = @{ type = "TXT"; name = $expectedRecord; content = $Token; ttl = 120 } | ConvertTo-Json -Compress
  $created = Invoke-RestMethod -UseBasicParsing -Method Post -Uri $baseUri -Headers $headers -Body $body
  if (-not $created.success) { throw "Cloudflare DNS challenge creation failed." }
} elseif ($Action -eq "delete") {
  foreach ($record in $matching) {
    $deleted = Invoke-RestMethod -UseBasicParsing -Method Delete -Uri "$baseUri/$($record.id)" -Headers $headers
    if (-not $deleted.success) { throw "Cloudflare DNS challenge cleanup failed." }
  }
}

[pscustomobject]@{
  ok = $true
  action = $Action
  identifier = $expectedIdentifier
  record_name = $expectedRecord
  matching_records = $matching.Count
  credential_returned = $false
  challenge_value_returned = $false
} | ConvertTo-Json -Compress
