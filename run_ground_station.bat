@echo off
rem Starts the Rocket Ground Station. The first run sets up a private Python
rem environment in the .venv folder (needs internet once), later runs start fast.
cd /d "%~dp0"

if exist ".venv\Scripts\pythonw.exe" goto run

echo First run: creating the Python environment...
py -3.12 -m venv .venv 2>nul
if not exist ".venv\Scripts\python.exe" python -m venv .venv
if not exist ".venv\Scripts\python.exe" (
    echo.
    echo Could not find Python. Install Python 3.12 64-bit from python.org
    echo and tick "Add python.exe to PATH" in the installer, then run this again.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo Installing packages failed. Check the internet connection and run this again.
    rmdir /s /q .venv
    pause
    exit /b 1
)

:run
start "" ".venv\Scripts\pythonw.exe" rgs_launcher.py
