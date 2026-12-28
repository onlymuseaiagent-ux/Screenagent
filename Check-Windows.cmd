@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Create the Python 3.12 virtual environment first. See README.md.
    popd
    pause
    exit /b 2
)
".venv\Scripts\python.exe" -B -m screenagent --check-windows
set "result=%errorlevel%"
popd
if not "%result%"=="0" pause
exit /b %result%
