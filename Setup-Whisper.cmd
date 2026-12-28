@echo off
setlocal
pushd "%~dp0" || exit /b 1
py -3.12 -B -m screenagent.whisper_setup --check >nul 2>&1
if not errorlevel 1 (
    echo Whisper Tiny is already installed.
    popd
    pause
    exit /b 0
)
echo This installs the lightweight multilingual model and CPU-only Windows runtime.
echo Download sources: github.com/ggml-org/whisper.cpp and huggingface.co/ggerganov/whisper.cpp
choice /C YN /N /M "Install Whisper Tiny (36 MB)? [Y/N] "
if not "%errorlevel%"=="1" goto end
py -3.12 -B -m screenagent.whisper_setup
set "result=%errorlevel%"
popd
pause
exit /b %result%
:end
popd
exit /b 1
