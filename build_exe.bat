@echo off
rem Builds dist\RocketGroundStation.exe. Run once on any Windows PC with
rem Python 3.12, then copy that one .exe to the ground station laptop
rem (which does not need Python).
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv 2>nul
    if not exist ".venv\Scripts\python.exe" python -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
    echo Could not find Python 3.12. Install it from python.org first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller==6.22.3
if errorlevel 1 (
    echo Package install failed.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" build_exe.py
if errorlevel 1 (
    echo Build failed. run_ground_station.bat still works without the .exe.
    pause
    exit /b 1
)
echo.
echo Done: dist\RocketGroundStation.exe
pause
