@echo off
chcp 65001 >nul
cd /d "%~dp0"
powershell -ExecutionPolicy Bypass -File "scripts\start_studio.ps1" -LocalOnly -OpenBrowser
pause
