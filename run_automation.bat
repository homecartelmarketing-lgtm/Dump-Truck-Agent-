@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_EXE%" (
    echo [ERROR] .venv not found. Run setup_new_pc.bat first.
    pause
    exit /b 1
)

set "PATH=%LOCALAPPDATA%\hermes\bin;%PATH%"

if not "%~1"=="" goto :dispatch_arg

:menu
cls
echo ============================================================
echo   Dump Truck Agent (18 CBM FB Groups) - Control Panel
echo ============================================================
echo.
"%PY_EXE%" "%~dp0dumptruck_agent.py" status
echo.
if exist "%~dp0data\PAUSE_AUTOMATION" (
    echo [STATUS] Kill Switch: PAUSED ^(data\PAUSE_AUTOMATION exists^)
) else (
    echo [STATUS] Kill Switch: ACTIVE ^(live sends allowed when logged in^)
)
"%PY_EXE%" -c "import dumptruck_state; st = dumptruck_state.load_state(); cd, why = dumptruck_state.is_cooldown_active(st); print('[STATUS] Cooldown: ' + why + ' (choose [8] after resolving)' if cd else '[STATUS] Cooldown: none')"
echo.
echo   1. Launch Chrome :9227 ^& Check Facebook Login / Status
echo   2. Discover ALL PH Dump Truck Facebook Groups
echo   3. Search FB Groups for 18 CBM Dump Trucks For Rent
echo   4. Run Autopilot LIVE ^(search + Comment ^& Messenger DM, 5/day cap^)
echo   5. Run Autopilot DRY-RUN ^(preview/fill 1 lead, NO send^)
echo   6. Watch ^& Reply to Facebook Messenger Inbox ^(LIVE^)
echo   7. Pause / Resume Live Sends ^(toggle PAUSE_AUTOMATION^)
echo   8. Clear Login Cooldown ^(use --force only after resolving checkpoint^)
echo   9. Open Interactive Hermes Agent ^(hermes -p dump-truck-agent^)
echo   D. Open Local Operations Dashboard ^(http://127.0.0.1:8789^)
echo   L. Watch Live Log ^(Ctrl+C to stop^)
echo   0. Exit
echo.
set /p "CHOICE=Choose an option [0-9, D, L]: "

if "%CHOICE%"=="1" (call :do_start & pause & goto :menu)
if "%CHOICE%"=="2" (call :do_discover & pause & goto :menu)
if "%CHOICE%"=="3" (call :do_search & pause & goto :menu)
if "%CHOICE%"=="4" (call :do_drive & pause & goto :menu)
if "%CHOICE%"=="5" (call :do_dry & pause & goto :menu)
if "%CHOICE%"=="6" (call :do_inbox & pause & goto :menu)
if "%CHOICE%"=="7" (call :do_toggle_pause & pause & goto :menu)
if "%CHOICE%"=="8" (call :do_clear_cooldown & pause & goto :menu)
if "%CHOICE%"=="9" (call :do_hermes & goto :menu)
if /I "%CHOICE%"=="D" (call :do_dashboard & goto :menu)
if /I "%CHOICE%"=="L" (call :do_logs & goto :menu)
if "%CHOICE%"=="0" exit /b 0
goto :menu

:dispatch_arg
set "CMD=%~1"
if /I "%CMD%"=="start" (call :do_start & goto :eof)
if /I "%CMD%"=="discover" (call :do_discover & goto :eof)
if /I "%CMD%"=="search" (call :do_search & goto :eof)
if /I "%CMD%"=="drive" (call :do_drive & goto :eof)
if /I "%CMD%"=="dry" (call :do_dry & goto :eof)
if /I "%CMD%"=="inbox" (call :do_inbox & goto :eof)
if /I "%CMD%"=="inbox-dry" (call :do_inbox_dry & goto :eof)
if /I "%CMD%"=="status" (call :do_status & goto :eof)
if /I "%CMD%"=="logs" (call :do_logs & goto :eof)
if /I "%CMD%"=="pause" (call :do_pause & goto :eof)
if /I "%CMD%"=="resume" (call :do_resume & goto :eof)
if /I "%CMD%"=="clear-cooldown" (call :do_clear_cooldown "%~2" & goto :eof)
if /I "%CMD%"=="hermes" (call :do_hermes & goto :eof)
if /I "%CMD%"=="dashboard" (call :do_dashboard & goto :eof)
echo Unknown command: %CMD%
echo Usage: run_automation.bat [start^|discover^|search^|drive^|dry^|inbox^|inbox-dry^|status^|logs^|pause^|resume^|clear-cooldown [--force]^|hermes^|dashboard]
exit /b 1

:do_start
call "%~dp0run_agent.bat" launch
timeout /t 3 /nobreak >nul
"%PY_EXE%" "%~dp0dumptruck_agent.py" check-login
"%PY_EXE%" "%~dp0dumptruck_jobs.py" watchdog
call "%~dp0run_agent.bat" status
exit /b 0

:do_status
"%PY_EXE%" "%~dp0dumptruck_jobs.py" watchdog
call "%~dp0run_agent.bat" status
exit /b 0

:do_discover
"%PY_EXE%" "%~dp0dumptruck_agent.py" check-login
if errorlevel 1 exit /b %errorlevel%
"%PY_EXE%" "%~dp0dumptruck_jobs.py" discover --max-queries 5 --scrolls 3
exit /b %errorlevel%

:do_search
"%PY_EXE%" "%~dp0dumptruck_agent.py" check-login
if errorlevel 1 exit /b %errorlevel%
"%PY_EXE%" "%~dp0dumptruck_jobs.py" harvest --max-groups 5 --scrolls 3
exit /b %errorlevel%

:do_drive
"%PY_EXE%" "%~dp0dumptruck_agent.py" check-login
if errorlevel 1 exit /b %errorlevel%
"%PY_EXE%" "%~dp0dumptruck_jobs.py" drive --send
exit /b %errorlevel%

:do_dry
"%PY_EXE%" "%~dp0dumptruck_agent.py" check-login
if errorlevel 1 exit /b %errorlevel%
"%PY_EXE%" "%~dp0dumptruck_jobs.py" drive
exit /b %errorlevel%

:do_inbox
"%PY_EXE%" "%~dp0dumptruck_agent.py" check-login
if errorlevel 1 exit /b %errorlevel%
"%PY_EXE%" "%~dp0dumptruck_jobs.py" watch --limit 15 --max-replies 6 --send
exit /b %errorlevel%

:do_inbox_dry
"%PY_EXE%" "%~dp0dumptruck_agent.py" check-login
if errorlevel 1 exit /b %errorlevel%
call "%~dp0run_agent.bat" inbox --limit 15
exit /b %errorlevel%

:do_logs
powershell -NoProfile -Command "if (Test-Path '.\data\dumptruck_live.log') { Get-Content '.\data\dumptruck_live.log' -Tail 40 -Wait } else { Write-Host 'No log file yet.' }"
exit /b 0

:do_toggle_pause
if exist "%~dp0data\PAUSE_AUTOMATION" (call :do_resume) else (call :do_pause)
exit /b 0

:do_pause
if not exist "%~dp0data" mkdir "%~dp0data"
echo paused> "%~dp0data\PAUSE_AUTOMATION"
echo [PAUSED] Created data\PAUSE_AUTOMATION - live outbound sends are blocked.
exit /b 0

:do_resume
if exist "%~dp0data\PAUSE_AUTOMATION" del /f /q "%~dp0data\PAUSE_AUTOMATION"
call :do_clear_cooldown
if errorlevel 2 (
    echo [RESUMED] Removed PAUSE_AUTOMATION, but Facebook checkpoint cooldown remains active.
    exit /b 2
)
echo [RESUMED] Live outbound sends are enabled.
exit /b 0

:do_clear_cooldown
set "FORCE_FLAG=False"
if /I "%~1"=="--force" set "FORCE_FLAG=True"
"%PY_EXE%" -c "import sys, dumptruck_state; s = dumptruck_state.load_state(); ok, msg = dumptruck_state.clear_cooldown_safe(s, force=%FORCE_FLAG%); dumptruck_state.save_state(s) if ok else None; print(('[OK] ' if ok else '[LOCKED] ') + msg); sys.exit(0 if ok else 2)"
exit /b %errorlevel%

:do_hermes
call "%~dp0open_hermes.bat"
exit /b %errorlevel%

:do_dashboard
call "%~dp0open_dashboard.bat"
exit /b %errorlevel%
