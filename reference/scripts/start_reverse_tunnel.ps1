param(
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

$runner = Join-Path $WorkspaceRoot "scripts\run_reverse_tunnel.py"
if (-not (Test-Path -LiteralPath $runner)) { throw "Tunnel runner not found: $runner" }
if (-not (Test-Path -LiteralPath $CredentialFile)) { throw "Tunnel credential not found: $CredentialFile" }

$existing = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -and $_.CommandLine.Replace('/', '\') -like "*$($runner.Replace('/', '\'))*" } |
  Select-Object -First 1
if ($existing) {
  Write-Output "reverse-tunnel-already-running pid=$($existing.ProcessId)"
  exit 0
}

$credential = Import-Clixml -LiteralPath $CredentialFile
$env:TIRO_TUNNEL_PASSWORD = $credential.GetNetworkCredential().Password
if ([string]::IsNullOrWhiteSpace($env:TIRO_TUNNEL_PASSWORD)) { throw "Tunnel credential is empty." }

$python = (Get-Command python.exe).Source
$logDir = Join-Path $WorkspaceRoot "local_work\logs\tunnel"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$outLog = Join-Path $logDir "reverse_tunnel.out.log"
$errLog = Join-Path $logDir "reverse_tunnel.err.log"

Set-Location -LiteralPath $WorkspaceRoot
$process = Start-Process `
  -FilePath $python `
  -ArgumentList @($runner) `
  -WorkingDirectory $WorkspaceRoot `
  -WindowStyle Hidden `
  -RedirectStandardOutput $outLog `
  -RedirectStandardError $errLog `
  -Wait `
  -PassThru
exit $process.ExitCode
