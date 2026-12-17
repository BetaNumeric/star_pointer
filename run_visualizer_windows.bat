@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Follow the Python setup instructions in README.md first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" orbit_visualizer.py %*
if errorlevel 1 pause
