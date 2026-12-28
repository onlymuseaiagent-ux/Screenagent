@echo off
setlocal
pushd "%~dp0" || exit /b 1
if exist ".venv" (
    echo Existing .venv found. No changes made. See README.md for manual setup.
    goto failed
)
py -3.12 -c "import struct, sys; sys.exit(struct.calcsize('P') != 8)" >nul 2>&1
if errorlevel 1 (
    echo Python 3.12 x64 with the Python Launcher is required.
    echo https://www.python.org/downloads/windows/
    goto failed
)
echo This will create a local .venv and install PySide6 6.8.3
echo with its dependencies from https://pypi.org/simple/
choice /C YN /N /M "Continue? [Y/N] "
if not "%errorlevel%"=="1" goto failed
py -3.12 -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip --isolated --disable-pip-version-check install --index-url https://pypi.org/simple/ --only-binary=:all: PySide6==6.8.3
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -B -c "from PySide6 import QtWidgets, QtMultimedia, QtTextToSpeech"
if errorlevel 1 goto failed
echo Ready. Run Check-Windows.cmd or Start-Screenagent.cmd.
popd
pause
exit /b 0

:failed
popd
pause
exit /b 1
