# Start Salfa (backend + web UI) on Windows. Extra arguments go to `salfa serve`.
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Py = Join-Path $Root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
  Write-Host "backend\.venv is missing - run .\scripts\install.ps1 first." -ForegroundColor Red
  exit 1
}
& $Py -m salfa serve @args
