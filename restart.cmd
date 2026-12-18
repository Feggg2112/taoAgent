@echo off
cd /d "%~dp0"
call "%~dp0stop.cmd"
if errorlevel 1 exit /b 1
call "%~dp0start.cmd"
