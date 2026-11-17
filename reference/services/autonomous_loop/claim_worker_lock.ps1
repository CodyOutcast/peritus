param([Parameter(Mandatory = $true)][string]$LockPath,
      [Parameter(Mandatory = $true)][string]$MutexName)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$mutex = $null
$acquired = $false
$exitCode = 1
try {
    $payload = [Console]::In.ReadToEnd()
    $owner = $payload | ConvertFrom-Json
    if ([int]$owner.pid -le 0 -or -not $owner.started_at) { throw 'Invalid worker lock owner.' }
    $mutex = New-Object System.Threading.Mutex($false, $MutexName)
    try { $acquired = $mutex.WaitOne(10000) }
    catch [System.Threading.AbandonedMutexException] { $acquired = $true }
    if (-not $acquired) { throw 'Timed out waiting for the worker lock mutex.' }
    if ([System.IO.File]::Exists($LockPath)) {
        $prior = $null
        try { $prior = [System.IO.File]::ReadAllText($LockPath) | ConvertFrom-Json } catch {}
        $priorPid = 0
        $validPrior = $prior -is [PSCustomObject] -and [int]::TryParse([string]$prior.pid, [ref]$priorPid) -and $priorPid -gt 0
        if ($validPrior -and (Get-Process -Id $priorPid -ErrorAction SilentlyContinue)) {
            [Console]::WriteLine((@{ok = $false; code = 'EEXIST'; error = "Autonomous loop already running with PID $($prior.pid)."} | ConvertTo-Json -Compress))
            $exitCode = 2
        } elseif (-not $validPrior -and ([DateTime]::UtcNow - [System.IO.File]::GetLastWriteTimeUtc($LockPath)).TotalSeconds -lt 30) {
            throw 'A newly written worker lock is unreadable; refusing to replace a possible live owner.'
        } else {
            [System.IO.File]::Delete($LockPath)
        }
    }
    if ($exitCode -ne 2) {
        $stream = [System.IO.File]::Open($LockPath, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::Read)
        try {
            $bytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($payload + "`n")
            $stream.Write($bytes, 0, $bytes.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose() }
        [Console]::WriteLine('{"ok":true}')
        $exitCode = 0
    }
} catch {
    [Console]::WriteLine((@{ok = $false; code = 'WORKER_LOCK_FAILED'; error = $_.Exception.Message} | ConvertTo-Json -Compress))
} finally {
    if ($acquired) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
exit $exitCode
