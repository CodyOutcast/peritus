param(
  [string]$FrontendRuleName = "Tiro Website DNS HTTPS from frontend CVM",
  [string]$BackendIp = "172.26.0.5",
  [string]$FrontendIp = "172.26.0.16",
  [int]$Port = 443,
  [string]$ConfigurationRoot = "C:\ProgramData\Tiro\website-dns-https"
)

$ErrorActionPreference = "Stop"
foreach ($value in @($BackendIp, $FrontendIp)) {
  if (-not [System.Net.IPAddress]::TryParse($value, [ref]([System.Net.IPAddress]$null))) { throw "Invalid IP address: $value" }
}
if ($Port -lt 1 -or $Port -gt 65535) { throw "Port must be between 1 and 65535." }

# Remove both the superseded private-CA names and current DNS names idempotently.
foreach ($name in @(
  "Tiro Website API HTTPS from frontend CVM",
  "Tiro Website API HTTPS local verification",
  $FrontendRuleName,
  "Tiro Website DNS HTTPS local verification"
)) { Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule }

New-NetFirewallRule -DisplayName $FrontendRuleName -Description "Allow the frontend CVM to reach api.quesx.com on the backend private address." -Direction Inbound -Action Allow -Enabled True -Profile Any -Protocol TCP -LocalAddress $BackendIp -LocalPort $Port -RemoteAddress "$FrontendIp/32" | Out-Null
$installedRule = Get-NetFirewallRule -DisplayName $FrontendRuleName
New-Item -ItemType Directory -Force -Path $ConfigurationRoot | Out-Null
[ordered]@{
  rule_name = $FrontendRuleName
  registry_value_name = $installedRule.Name
  local_address = $BackendIp
  remote_address = "$FrontendIp/32"
  local_port = $Port
  protocol = "TCP"
  action = "Allow"
} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $ConfigurationRoot "firewall-metadata.json") -Encoding utf8
$result = foreach ($name in @($FrontendRuleName)) {
  $rule = Get-NetFirewallRule -DisplayName $name
  $portFilter = $rule | Get-NetFirewallPortFilter
  $addressFilter = $rule | Get-NetFirewallAddressFilter
  [pscustomobject]@{ display_name = $name; enabled = $rule.Enabled.ToString(); action = $rule.Action.ToString(); local_address = $addressFilter.LocalAddress; remote_address = $addressFilter.RemoteAddress; local_port = $portFilter.LocalPort; protocol = $portFilter.Protocol }
}
[pscustomobject]@{ ok = $true; rules = @($result); public_port_80_rule_created = $false } | ConvertTo-Json -Depth 5
