@echo off
setlocal
set SCRIPT_DIR=%~dp0
set PY=%SCRIPT_DIR%..\..\..\..\.venv-video\Scripts\python.exe
if not exist "%PY%" (
  echo Python venv not found: %PY%
  echo Create it first, then install playwright and imageio-ffmpeg.
  pause
  exit /b 3
)
"%PY%" "%SCRIPT_DIR%record.py" %*
set RC=%ERRORLEVEL%
echo Exit code: %RC%
pause
exit /b %RC%