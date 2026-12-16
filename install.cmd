@echo off
rem Installs or updates the arcade web panel on your RetroPie arcade: double-click it.
rem (It runs tools\install.ps1; see there, or install.sh for Linux and macOS.)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\install.ps1" %*
echo.
pause
