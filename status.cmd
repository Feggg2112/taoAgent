@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-service.ps1" -CheckOnly
set "result=%errorlevel%"
pause
exit /b %result%
