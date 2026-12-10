@echo off
rem Banjo Displaie launcher (source mode). Sets up .venv on first run.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" goto setup
".venv\Scripts\python.exe" -c "import PySide6.QtWidgets" >nul 2>&1
if errorlevel 1 goto setup
goto run

:setup
echo [Banjo Displaie] First-time setup / Initial setup...
echo Downloading required components (internet connection required, may take a few minutes).
set "PY=py -3"
%PY% -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if not errorlevel 1 goto make
set "PY=python"
%PY% -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 goto nopython

:make
%PY% -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed

:run
start "" ".venv\Scripts\pythonw.exe" -X utf8 jiggy_display.py
exit /b 0

:nopython
echo.
echo [Error] Python 3.11 or newer was not found.
echo Please install Python 3.11+ from https://www.python.org/ (check "Add python.exe to PATH"),
echo or use the standalone BanjoDisplaie.exe release (no Python required).
echo.
pause
exit /b 1

:failed
echo.
echo [Error] Setup failed. Please check your internet connection and try again,
echo or send a screenshot of this window to the author.
echo.
pause
exit /b 1
