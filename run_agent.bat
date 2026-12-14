@echo off
setlocal
set "LOCAL_PY=%~dp0.venv\Scripts\python.exe"
if exist "%LOCAL_PY%" (
    "%LOCAL_PY%" "%~dp0dumptruck_agent.py" %*
) else (
    python "%~dp0dumptruck_agent.py" %*
)
