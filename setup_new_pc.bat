@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================================
echo   Dump Truck Agent (18 CBM FB Groups) - One-Click Setup
echo ============================================================
echo.

where py >nul 2>&1
if %errorlevel%==0 (
    set "PY_BOOTSTRAP=py -3.12"
    py -3.12 --version >nul 2>&1 || set "PY_BOOTSTRAP=python"
) else (
    set "PY_BOOTSTRAP=python"
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creating Python virtual environment in .venv ...
    %PY_BOOTSTRAP% -m venv .venv
) else (
    echo [1/4] .venv already exists.
)

echo [2/4] Installing dependencies...
".venv\Scripts\python.exe" -m pip install -q --upgrade pip
".venv\Scripts\pip.exe" install -q -r requirements.txt

echo [3/4] Running pytest sanity check...
".venv\Scripts\pytest.exe" -q

echo [4/4] Setting up Hermes dump-truck-agent profile and crons...
powershell -ExecutionPolicy Bypass -File "%~dp0setup_dumptruck_crons.ps1"

echo.
echo Setup complete! Double-click open_hermes.bat or open_dashboard.bat to start.
pause
