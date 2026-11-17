param(
  [UInt64]$PrivateMemoryThresholdBytes = 1GB
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

# These are the only interactive processes that Windows identified as the
# dominant consumers during the server's recurring commit-memory exhaustion.
# Do not broaden this list: the Tiro loop, management API, and MT5 processes
# intentionally run in the interactive console session.
$targetProcessNames = @("WindowsTerminal", "ctfmon")
$results = @()

foreach ($processName in $targetProcessNames) {
  $processes = @(Get-Process -Name $processName -ErrorAction SilentlyContinue)
  foreach ($process in $processes) {
    $actualProcessName = $process.ProcessName
    $processId = $process.Id
    $sessionId = $process.SessionId
    $privateBytes = [UInt64]$process.PrivateMemorySize64
    $shouldStop = $sessionId -gt 0 -and $privateBytes -ge $PrivateMemoryThresholdBytes

    if ($shouldStop) {
      Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
    }

    $results += [pscustomobject]@{
      process = $actualProcessName
      pid = $processId
      session_id = $sessionId
      private_bytes = $privateBytes
      threshold_bytes = $PrivateMemoryThresholdBytes
      stopped = $shouldStop
    }
  }
}

[pscustomobject]@{
  ok = $true
  inspected_processes = $results.Count
  stopped_processes = @($results | Where-Object { $_.stopped }).Count
  results = $results
} | ConvertTo-Json -Depth 4 -Compress
