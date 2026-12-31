@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
REM ============================================================
REM  Local 4-service launcher (Windows Cmd):
REM    frontend        8080  -> /api/v1/* to 8081/8090, /agent/* to 8093
REM    api             8081  -> booking-api
REM    message-service 8090  -> message-service
REM    ai-agent        8093  -> Java Spring Boot Agent
REM
REM  Usage:
REM    deploy\local\run-stack.cmd              start all (4 windows)
REM    deploy\local\run-stack.cmd stop         stop all 4 ports
REM    deploy\local\run-stack.cmd status       port status
REM
REM  Env overrides (optional):
REM    DEV_PORT=8080  DEV_TLS=0  API_PORT=8081  MSG_PORT=8090  AGENT_PORT=8093
REM    AGENT_QUEUE_MODE=auto|stream|list  BUILD=0|1
REM    DB_USERNAME=lesson / DB_PASSWORD=<local dev password>  (business DBs + Agent main DB)
REM    AGENT_DB_USER=agent_app / AGENT_DB_PASSWORD=<local dev password>  (agent_center only)
REM    JWT_SECRET / AES_KEY / AGENT_API_HMAC_KEY / ADMIN_JWT_SECRET
REM
REM  Note: use run-stack.sh (Git Bash) for log files, PID tracking,
REM        health waits, auto port shift and auto build.
REM  2026-12-28 initial version.
REM ============================================================
set "ROOT=%~dp0..\.."
set "ACTION=%~1"
if not defined ACTION set "ACTION=start"

set "API_PORT=%API_PORT%"
if not defined API_PORT set "API_PORT=8081"
set "MSG_PORT=%MSG_PORT%"
if not defined MSG_PORT set "MSG_PORT=8090"
set "AGENT_PORT=%AGENT_PORT%"
if not defined AGENT_PORT set "AGENT_PORT=8093"
set "DEV_PORT=%DEV_PORT%"
if not defined DEV_PORT set "DEV_PORT=8080"
set "DEV_TLS=%DEV_TLS%"
if not defined DEV_TLS set "DEV_TLS=0"
set "CLASSROOM_PORT=%CLASSROOM_PORT%"
if not defined CLASSROOM_PORT set "CLASSROOM_PORT=0"
set "AGENT_QUEUE_MODE=%AGENT_QUEUE_MODE%"
if not defined AGENT_QUEUE_MODE set "AGENT_QUEUE_MODE=auto"
set "BUILD=%BUILD%"
if not defined BUILD set "BUILD=0"

if /i "%ACTION%"=="stop" goto :do_stop
if /i "%ACTION%"=="status" goto :do_status
if /i "%ACTION%"=="start" goto :do_start
echo Usage: run-stack.cmd [start^|stop^|status]
exit /b 1

:do_status
echo Local 4-service status:
for %%P in ("%DEV_PORT%:frontend" "%API_PORT%:api" "%MSG_PORT%:message-service" "%AGENT_PORT%:ai-agent") do (
  for /f "tokens=1,2 delims=:" %%A in ("%%~P") do (
    set "P=%%A"
    set "L=%%B"
    netstat -ano | findstr "LISTENING" | findstr ":!P! " >nul 2>&1
    if errorlevel 1 (echo   - !L! :!P! not running) else (echo   + !L! :!P! LISTENING)
  )
)
exit /b 0

:do_stop
echo Stopping local 4-service ports...
for %%P in (%DEV_PORT% %API_PORT% %MSG_PORT% %AGENT_PORT%) do (
  for /f "tokens=5" %%A in ('netstat -ano ^| findstr "LISTENING" ^| findstr ":%%P "') do (
    taskkill /PID %%A /F >nul 2>&1
    echo   - stopped PID %%A on %%P
  )
)
exit /b 0

:do_start
REM --- locate jars (deploy\docker\target > deploy\jars > module target) ---
set "BK_JAR="
set "MS_JAR="
set "AG_JAR="
for /f "delims=" %%F in ('dir /b /o-d "%ROOT%\deploy\docker\target\booking-api-*.jar" 2^>nul') do if not defined BK_JAR set "BK_JAR=%ROOT%\deploy\docker\target\%%F"
for /f "delims=" %%F in ('dir /b /o-d "%ROOT%\deploy\jars\booking-api-*.jar" 2^>nul') do if not defined BK_JAR set "BK_JAR=%ROOT%\deploy\jars\%%F"
for /f "delims=" %%F in ('dir /b /o-d "%ROOT%\api\target\booking-api-*.jar" 2^>nul') do if not defined BK_JAR set "BK_JAR=%ROOT%\api\target\%%F"
for /f "delims=" %%F in ('dir /b /o-d "%ROOT%\deploy\docker\target\message-service-*.jar" 2^>nul') do if not defined MS_JAR set "MS_JAR=%ROOT%\deploy\docker\target\%%F"
for /f "delims=" %%F in ('dir /b /o-d "%ROOT%\deploy\jars\message-service-*.jar" 2^>nul') do if not defined MS_JAR set "MS_JAR=%ROOT%\deploy\jars\%%F"
for /f "delims=" %%F in ('dir /b /o-d "%ROOT%\api\message-service\target\message-service-*.jar" 2^>nul') do if not defined MS_JAR set "MS_JAR=%ROOT%\api\message-service\target\%%F"
for /f "delims=" %%F in ('dir /b /o-d "%ROOT%\ai-agent\spring-boot\target\agent-spring-boot-*.jar" 2^>nul') do if not defined AG_JAR set "AG_JAR=%ROOT%\ai-agent\spring-boot\target\%%F"

if "%BUILD%"=="1" (
  if not defined BK_JAR if not defined MS_JAR call "%ROOT%\deploy\build-backends.sh" --only booking,message --no-clean
  if not defined AG_JAR (cd /d "%ROOT%\ai-agent\spring-boot" && mvn -B package -DskipTests -q)
)

if not defined BK_JAR (echo [X] booking-api jar not found, run BUILD=1 or deploy\build-all.bat & exit /b 1)
if not defined MS_JAR (echo [X] message-service jar not found, run BUILD=1 or deploy\build-all.bat & exit /b 1)
if not defined AG_JAR (echo [X] ai-agent jar not found, run BUILD=1 or mvn package in ai-agent\spring-boot & exit /b 1)

REM --- align local secrets with api/src/main/resources/application.properties ---
set "PROPS=%ROOT%\api\src\main\resources\application.properties"
set "DEF_JWT="
set "DEF_AES="
for /f "usebackq tokens=1,2 delims=:" %%A in (`findstr /b "jwt.secret=" "%PROPS%"`) do if not defined DEF_JWT set "DEF_JWT=%%B"
for /f "usebackq tokens=1,2 delims=:" %%A in (`findstr /b "crypto.aes-key=" "%PROPS%"`) do if not defined DEF_AES set "DEF_AES=%%B"
if defined DEF_JWT set "DEF_JWT=%DEF_JWT:~0,-1%"
if defined DEF_AES set "DEF_AES=%DEF_AES:~0,-1%"
if not defined JWT_SECRET set "JWT_SECRET=%DEF_JWT%"
if not defined AGENT_CONTENT_ENCRYPT_KEY set "AGENT_CONTENT_ENCRYPT_KEY=%DEF_AES%"
if not defined ADMIN_JWT_SECRET set "ADMIN_JWT_SECRET=%JWT_SECRET%"
if not defined MESSAGE_CENTER_JWT_SECRET set "MESSAGE_CENTER_JWT_SECRET=%JWT_SECRET%"
if not defined AGENT_API_HMAC_KEY (
  for /f "usebackq delims=" %%K in (`powershell -NoProfile -Command "[Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))"`) do set "AGENT_API_HMAC_KEY=%%K"
)

REM  Business DBs + Agent main DB use lesson; agent_center uses dedicated agent_app (DML only)
if not defined DB_USERNAME set "DB_USERNAME=lesson"
if not defined DB_PASSWORD set "DB_PASSWORD=txLesson@001"
if not defined AGENT_DB_USER set "AGENT_DB_USER=agent_app"
if not defined AGENT_DB_PASSWORD set "AGENT_DB_PASSWORD=ai_tx_agent@001"
if not defined AGENT_MAIN_DB_ENABLED set "AGENT_MAIN_DB_ENABLED=true"
if not defined AGENT_MAIN_DB_HOST set "AGENT_MAIN_DB_HOST=%MYSQL_HOST%"
if not defined AGENT_MAIN_DB_HOST set "AGENT_MAIN_DB_HOST=127.0.0.1"
if not defined AGENT_MAIN_DB_USER set "AGENT_MAIN_DB_USER=%DB_USERNAME%"
if not defined AGENT_MAIN_DB_PASSWORD set "AGENT_MAIN_DB_PASSWORD=%DB_PASSWORD%"
if not defined AGENT_MAIN_DB_NAME set "AGENT_MAIN_DB_NAME=lesson_appointment"
if not defined AGENT_DB_ENABLED set "AGENT_DB_ENABLED=true"
if not defined AGENT_DB_HOST set "AGENT_DB_HOST=%AGENT_MAIN_DB_HOST%"
if not defined AGENT_DB_NAME set "AGENT_DB_NAME=agent_center"
set "JAVA_API_BASE_URL=http://127.0.0.1:%API_PORT%"
set "MESSAGE_CENTER_BASE_URL=http://127.0.0.1:%MSG_PORT%"
set "APP_PORT=%AGENT_PORT%"

if "%AGENT_QUEUE_MODE%"=="auto" (
  set "RVER="
  for /f "usebackq tokens=2 delims=:" %%V in (`redis-cli INFO server 2^>nul ^| findstr /b "redis_version:"`) do set "RVER=%%V"
  if defined RVER (
    for /f "tokens=1 delims=." %%M in ("!RVER!") do set "RMAJOR=%%M"
    if defined RMAJOR if !RMAJOR! LSS 5 set "AGENT_QUEUE_MODE=list"
  )
)
if "%AGENT_QUEUE_MODE%"=="auto" set "AGENT_QUEUE_MODE=stream"
echo Agent queue mode: %AGENT_QUEUE_MODE%

REM --- check ports ---
set "BUSY8081="
set "BUSY8090="
set "BUSY8093="
set "BUSYFRONT="
netstat -ano | findstr "LISTENING" | findstr ":%API_PORT% " >nul 2>&1 && set "BUSY8081=1"
netstat -ano | findstr "LISTENING" | findstr ":%MSG_PORT% " >nul 2>&1 && set "BUSY8090=1"
netstat -ano | findstr "LISTENING" | findstr ":%AGENT_PORT% " >nul 2>&1 && set "BUSY8093=1"
netstat -ano | findstr "LISTENING" | findstr ":%DEV_PORT% " >nul 2>&1 && set "BUSYFRONT=1"

echo Starting local stack:
if defined BUSY8081 (echo   ~ api :%API_PORT% already running) else (
  start "api-%API_PORT%" java -Dfile.encoding=UTF-8 -jar "%BK_JAR%" --server.port=%API_PORT%
  echo   + api :%API_PORT%
)
if defined BUSY8090 (echo   ~ message-service :%MSG_PORT% already running) else (
  start "message-%MSG_PORT%" java -Dfile.encoding=UTF-8 -jar "%MS_JAR%" --server.port=%MSG_PORT%
  echo   + message-service :%MSG_PORT%
)
if defined BUSY8093 (echo   ~ ai-agent :%AGENT_PORT% already running) else (
  start "ai-agent-%AGENT_PORT%" java -Dfile.encoding=UTF-8 -jar "%AG_JAR%" --server.port=%AGENT_PORT%
  echo   + ai-agent :%AGENT_PORT%
)
if defined BUSYFRONT (echo   ~ frontend :%DEV_PORT% already running, set DEV_PORT to change) else (
  start "frontend-%DEV_PORT%" node "%ROOT%\doc-develop\90-tools\dev-frontend-local-src.js"
  echo   + frontend :%DEV_PORT%
)
echo.
echo Open: http://127.0.0.1:%DEV_PORT%/login.html
echo Stop: deploy\local\run-stack.cmd stop
exit /b 0
