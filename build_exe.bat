@echo off
rem Builds dist\RocketGroundStation.exe. Run once on any Windows PC with
rem Python 3.12, then copy that one .exe to the ground station laptop
rem (which does not need Python).
cd /d "%~dp0"
echo Building Rocket Ground Station .exe in %CD%
echo.

if exist ".venv\Scripts\python.exe" goto install
echo [1/3] Creating Python environment in .venv (silent, up to a minute)...
py -3.12 -m venv .venv
if not exist ".venv\Scripts\python.exe" (
    echo py -3.12 did not work, trying python...
    python -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
    echo.
    echo Could not create the environment. Install Python 3.12 from python.org first.
    pause
    exit /b 1
)

:install
echo.
echo [2/3] Installing packages (needs internet, a few minutes the first time)...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller==6.22.3
if errorlevel 1 (
    echo Package install failed. See the messages above.
    pause
    exit /b 1
)

echo.
echo [3/3] Building the .exe with PyInstaller (a few minutes)...
".venv\Scripts\python.exe" build_exe.py
if not exist "dist\RocketGroundStation.exe" (
    echo.
    echo Build failed. See the messages above.
    pause
    exit /b 1
)
echo.
echo Done: %CD%\dist\RocketGroundStation.exe
pause
