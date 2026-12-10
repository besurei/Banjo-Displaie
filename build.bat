@echo off
cd /d "%~dp0"
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if "%PY%"=="" set "PY=python"
"%PY%" -X utf8 build_release.py
if errorlevel 1 (
    echo.
    echo Build failed. Make sure PyInstaller is installed: pip install pyinstaller
    pause
    exit /b 1
)
echo.
pause
