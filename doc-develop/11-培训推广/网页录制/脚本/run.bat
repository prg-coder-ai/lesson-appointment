@echo off
setlocal
set SCRIPT_DIR=%~dp0
 
python "%SCRIPT_DIR%record.py" %*
set RC=%ERRORLEVEL%
echo Exit code: %RC%
pause
exit /b %RC%