@echo off
rem Salfa installer for Windows - double-click friendly wrapper around install.ps1.
rem Runs PowerShell with -ExecutionPolicy Bypass, so a downloaded install.ps1 is never blocked
rem by the default execution policy or an "unsigned script" prompt.
rem
rem   install.cmd                 (double-click, or run from cmd/PowerShell)
rem   SALFA_NO_PAUSE=1 install.cmd (skip the final "press any key")
rem
rem Environment overrides are passed through to install.ps1 (SALFA_INSTALL_DIR,
rem SALFA_DOWNLOAD_BASE).
setlocal
set "PS=powershell"
where pwsh >nul 2>&1 && set "PS=pwsh"
%PS% -NoProfile -ExecutionPolicy Bypass -Command "try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}; $ErrorActionPreference = 'Stop'; & ([scriptblock]::Create((Invoke-WebRequest -UseBasicParsing 'https://github.com/fm94/Salfa/releases/latest/download/install.ps1').Content))"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo Salfa install failed. If you downloaded install.ps1 next to this file, run:
  echo   powershell -ExecutionPolicy Bypass -File .\install.ps1
)
if not defined SALFA_NO_PAUSE pause
exit /b %RC%
