@echo off
cd /d "%~dp0"
if not exist "bin\stockfish.exe" goto setup
if exist ".venv\ready" goto start
:setup
echo First start: installing what pocket-gm needs. This can take a few minutes.
powershell -NoProfile -ExecutionPolicy Bypass -File setup.ps1
if errorlevel 1 (
    pause
    exit /b 1
)
:start
start "" ".venv\Scripts\pythonw.exe" app.py
