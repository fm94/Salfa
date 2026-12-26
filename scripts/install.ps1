# Salfa installer for Windows (PowerShell 5+ / PowerShell 7+).
# Creates backend\.venv, installs the Python package and builds the web UI.
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root

function Say($msg) { Write-Host "> $msg" -ForegroundColor Magenta }
function Fail($msg) { Write-Host "x $msg" -ForegroundColor Red; exit 1 }

# --- Python ---------------------------------------------------------------
$py = if ($env:PYTHON) { $env:PYTHON } else { "python" }
$ver = & $py -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
if ($LASTEXITCODE -ne 0) { Fail "Python was not found. Install Python 3.11+ from https://www.python.org/downloads/ (tick 'Add python.exe to PATH')." }
$parts = $ver.Split(".")
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 11)) { Fail "Python 3.11+ is required (found $ver)." }
Say "Using Python $ver"

Say "Creating virtual environment at backend\.venv"
& $py -m venv backend\.venv
$VenvPy = Join-Path $Root "backend\.venv\Scripts\python.exe"
& $VenvPy -m pip install --quiet --upgrade pip
Say "Installing the salfa package (editable)"
& $VenvPy -m pip install --quiet -e "$Root\backend"

# --- Frontend -------------------------------------------------------------
$npm = Get-Command npm -ErrorAction SilentlyContinue
if ($npm) {
  Say "Installing frontend dependencies (npm install)"
  Push-Location frontend
  npm install --no-fund --no-audit --silent
  Say "Building the web UI (npm run build)"
  npm run build --silent
  Pop-Location
} else {
  Write-Host "! npm was not found - the web UI was not built." -ForegroundColor Yellow
  Write-Host "  Install Node.js 20+ from https://nodejs.org and run:  cd frontend; npm install; npm run build"
}

Write-Host ""
Write-Host "  Salfa is ready." -ForegroundColor Green
Write-Host ""
Write-Host "  Start it:       .\scripts\run.ps1        (or: backend\.venv\Scripts\salfa.exe serve)"
Write-Host "  Health check:   backend\.venv\Scripts\salfa.exe doctor"
Write-Host ""
Write-Host "  Then open http://127.0.0.1:8788 and add a provider in Settings -> Providers."
