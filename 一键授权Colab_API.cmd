@echo off
chcp 65001 >nul
setlocal
set "PY=%LOCALAPPDATA%\PrismStudioRuntime\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0scripts\auth_colab_api.py"
echo.
pause
