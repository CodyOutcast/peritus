param(
  [string]$InstallRoot = "C:\ProgramData\Tiro\win-acme"
)

$ErrorActionPreference = "Stop"
$version = "2.2.9.1701"
$uri = "https://github.com/win-acme/win-acme/releases/download/v$version/win-acme.v$version.x64.trimmed.zip"
$expectedSha256 = "f4dc3b144841ffdba391ce168c273d7a686d45a359075e30ee4bf4ee186857d6"
$programDataTiro = [System.IO.Path]::GetFullPath("C:\ProgramData\Tiro")
$InstallRoot = [System.IO.Path]::GetFullPath($InstallRoot)
if (-not $InstallRoot.StartsWith("$programDataTiro\", [System.StringComparison]::OrdinalIgnoreCase)) {
  throw "InstallRoot must remain under $programDataTiro."
}

$wacs = Join-Path $InstallRoot "wacs.exe"
if (Test-Path -LiteralPath $wacs) {
  $installedVersion = (Get-Item -LiteralPath $wacs).VersionInfo.FileVersion
  if ($installedVersion -like "$version*") {
    [pscustomobject]@{ ok = $true; installed = $false; version = $version; executable = $wacs; source_sha256 = $expectedSha256 } | ConvertTo-Json
    exit 0
  }
  throw "A different win-acme version is already installed at $wacs."
}

$zip = Join-Path $programDataTiro "win-acme.$version.$PID.zip"
$staging = Join-Path $programDataTiro "win-acme-install.$PID"
try {
  Invoke-WebRequest -UseBasicParsing -Uri $uri -OutFile $zip
  $actualHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLowerInvariant()
  if ($actualHash -ne $expectedSha256) { throw "win-acme archive SHA-256 verification failed." }
  Expand-Archive -LiteralPath $zip -DestinationPath $staging
  if (-not (Test-Path -LiteralPath (Join-Path $staging "wacs.exe"))) { throw "win-acme archive did not contain wacs.exe." }
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $InstallRoot) | Out-Null
  Move-Item -LiteralPath $staging -Destination $InstallRoot
} finally {
  if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
  if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
}

$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$acl = New-Object System.Security.AccessControl.DirectorySecurity
$acl.SetAccessRuleProtection($true, $false)
$acl.SetOwner([System.Security.Principal.NTAccount]::new($identity))
$inheritance = [System.Security.AccessControl.InheritanceFlags]"ContainerInherit, ObjectInherit"
$propagation = [System.Security.AccessControl.PropagationFlags]::None
$acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new($identity, "FullControl", $inheritance, $propagation, "Allow"))
$acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new("SYSTEM", "FullControl", $inheritance, $propagation, "Allow"))
Set-Acl -LiteralPath $InstallRoot -AclObject $acl

[pscustomobject]@{ ok = $true; installed = $true; version = $version; executable = $wacs; source_sha256 = $expectedSha256 } | ConvertTo-Json
