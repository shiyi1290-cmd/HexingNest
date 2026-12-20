@echo off
setlocal
cd /d "%~dp0"
start "" "%~dp0HexingNest.exe" %*
exit /b %errorlevel%
