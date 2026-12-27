@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Not set up yet. Start run.bat once first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" app.py
echo.
echo App exited with code %errorlevel%.
pause
