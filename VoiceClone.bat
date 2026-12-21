@echo off
setlocal DisableDelayedExpansion
set "PYTHONUTF8=1"
set "PATH=%~dp0ffmpeg;%PATH%"
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo Run run_VoiceCloneStudio.bat once to set up Voice Clone Studio. 1>&2
    exit /b 1
)
"%~dp0.venv\Scripts\python.exe" "%~dp0cli.py" %*
exit /b %errorlevel%
