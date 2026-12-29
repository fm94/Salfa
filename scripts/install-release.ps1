# Install the latest standalone Salfa binary for Windows from GitHub Releases.
#
# Recommended (never blocked by the execution policy, no "not digitally signed" prompt):
#   irm https://github.com/fm94/Salfa/releases/latest/download/install.ps1 | iex
#   - or download install.cmd from the release and double-click it (runs this script with
#     -ExecutionPolicy Bypass).
# If you downloaded install.ps1 yourself and PowerShell refuses to run it
# ("cannot be loaded ... not digitally signed" / "running scripts is disabled"):
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
#   (or right-click the file -> Properties -> Unblock, then retry).
#
# Environment overrides: SALFA_INSTALL_DIR (default %LOCALAPPDATA%\Programs\Salfa),
# SALFA_DOWNLOAD_BASE (mirror / self-test).
$ErrorActionPreference = "Stop"
try {
  # Windows PowerShell 5.1 can still default to TLS 1.0/1.1; GitHub requires TLS 1.2+.
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch {}

$Repo = "fm94/Salfa"
$Base = if ($env:SALFA_DOWNLOAD_BASE) { $env:SALFA_DOWNLOAD_BASE } else { "https://github.com/$Repo/releases/latest/download" }
$Asset = "salfa-windows-x86_64.exe"
$Dir = if ($env:SALFA_INSTALL_DIR) { $env:SALFA_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA "Programs\Salfa" }
$Exe = Join-Path $Dir "salfa.exe"
$Tmp = Join-Path $env:TEMP ("salfa-dl-" + [guid]::NewGuid().ToString("N"))

function Say($msg) { Write-Host "> $msg" -ForegroundColor Magenta }
function Fail($msg) { Write-Host "x $msg" -ForegroundColor Red; exit 1 }

New-Item -ItemType Directory -Force -Path $Dir | Out-Null
New-Item -ItemType Directory -Force -Path $Tmp | Out-Null
try {
  Say "Downloading $Asset from GitHub Releases"
  try {
    Invoke-WebRequest -UseBasicParsing -Uri "$Base/$Asset" -OutFile (Join-Path $Tmp $Asset)
  } catch {
    Fail "download failed: $Base/$Asset"
  }
  try {
    Invoke-WebRequest -UseBasicParsing -Uri "$Base/SHA256SUMS.txt" -OutFile (Join-Path $Tmp "SHA256SUMS.txt")
  } catch {
    Fail "could not download SHA256SUMS.txt - refusing to install without checksum verification"
  }
  $Sums = Join-Path $Tmp "SHA256SUMS.txt"
  $Line = Get-Content $Sums | Where-Object { $_ -match ("^[0-9a-fA-F]{64}\s+\*?" + [regex]::Escape($Asset) + "$") } | Select-Object -First 1
  if (-not $Line) {
    Fail "SHA256SUMS.txt does not list $Asset - refusing to install without checksum verification"
  }
  $Want = ($Line -split "\s+")[0].ToLower()
  $Got = (Get-FileHash -Algorithm SHA256 (Join-Path $Tmp $Asset)).Hash.ToLower()
  if ($Want -ne $Got) { Fail "checksum verification failed for $Asset" }
  Say "Verified SHA-256 checksum"
  Copy-Item -Force (Join-Path $Tmp $Asset) $Exe
} finally {
  Remove-Item -Recurse -Force $Tmp -ErrorAction SilentlyContinue
}

# Put the install folder on the user PATH if it is not there yet.
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
$OnPath = $false
if ($UserPath) {
  foreach ($entry in $UserPath.Split(";")) {
    if ($entry.TrimEnd("\") -ieq $Dir.TrimEnd("\")) { $OnPath = $true }
  }
}
if (-not $OnPath) {
  $NewPath = if ($UserPath) { $UserPath.TrimEnd(";") + ";" + $Dir } else { $Dir }
  [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
  $env:Path = $env:Path.TrimEnd(";") + ";" + $Dir
  Say "Added $Dir to your user PATH (new terminals pick it up)"
}

Say ("Installed " + (& $Exe --version) + " -> " + $Exe)
Write-Host ""
Write-Host "  Salfa is ready." -ForegroundColor Green
Write-Host "  Start it:  salfa serve      (opens http://127.0.0.1:8788)"
Write-Host ("  Data:      " + (Join-Path $env:USERPROFILE ".salfa") + " (keep it across updates)")
Write-Host "  Update:    re-run this installer - it replaces the binary with the latest release"
