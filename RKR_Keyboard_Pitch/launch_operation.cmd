@echo off
setlocal
set "RKR_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%RKR_PYTHON%" (
    echo Project .venv is missing. Follow the Windows setup in README.md.
    pause
    exit /b 1
)
"%RKR_PYTHON%" "%~dp0keyboard_control.py" --mode operation %*
set "RKR_RESULT=%ERRORLEVEL%"
if not "%RKR_RESULT%"=="0" pause
exit /b %RKR_RESULT%
