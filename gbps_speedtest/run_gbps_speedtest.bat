@echo off
setlocal

set SCRIPT_DIR=%~dp0
set VENV_PY=%SCRIPT_DIR%..\.venv\Scripts\python.exe

if exist "%VENV_PY%" (
    "%VENV_PY%" "%SCRIPT_DIR%gbps_speedtest.py" %*
) else (
    py "%SCRIPT_DIR%gbps_speedtest.py" %*
)

endlocal
