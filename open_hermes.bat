@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================================
echo   Dump Truck Agent - Facebook Chrome :9227 + Hermes Chat
echo ============================================================
echo.

set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_EXE%" (
    echo [ERROR] .venv not found. Run setup_new_pc.bat first.
    pause
    exit /b 1
)

set "PATH=%LOCALAPPDATA%\hermes\bin;%PATH%"
where hermes >nul 2>&1
if errorlevel 1 (
    echo [ERROR] hermes CLI not found in %LOCALAPPDATA%\hermes\bin.
    pause
    exit /b 1
)

echo [1/3] Launching dedicated Facebook Chrome (:9227)...
call "%~dp0run_agent.bat" launch
powershell -NoProfile -Command "Start-Sleep -Seconds 3"

echo [2/3] Checking Facebook login ^& 18 CBM pipeline status...
"%PY_EXE%" "%~dp0dumptruck_agent.py" check-login
if errorlevel 1 (
    echo.
    echo [NOTE] Sign in to Facebook inside the Chrome :9227 window that opened,
    echo        then tell Hermes to run group discovery / search or resume live sends.
)
echo.
"%PY_EXE%" "%~dp0dumptruck_agent.py" status

echo.
echo [3/3] Starting Hermes interactive chat (profile: dump-truck-agent)...
echo       Type your instructions in Taglish/English. Type /exit to quit.
echo ============================================================
echo.
hermes -p dump-truck-agent -s dumptruck-sourcing %*
set "HERMES_RC=%errorlevel%"
if not "%HERMES_RC%"=="0" (
    echo.
    echo [ERROR] Hermes exited with code %HERMES_RC%.
    pause
)
exit /b %HERMES_RC%
