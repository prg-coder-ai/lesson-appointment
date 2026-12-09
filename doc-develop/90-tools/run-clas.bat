@echo off
chcp 65001 >nul 2>&1
REM %~dp0 = 本 bat 所在目录(doc-develop\90-tools\)
REM ---------------------------------------------------------------------------
REM 2026-11-30 产物落点统一：优先跑 deploy\docker\target 下的 jar
REM   1) deploy\docker\target   <- deploy\build-all.bat / build-latest.ps1 的统一产物，
REM                                与 docker 镜像同源（Dockerfile.cloudbase-* 也从这里 COPY）
REM   2) deploy\jars            <- collect-artifacts 收口（上传服务器 / 自建镜像用）
REM   3) api\classroom-service\target             <- 只在 mvn 构建后、尚未收口时兜底
REM 每个目录内按修改时间取最新的一个；命中哪个会在启动前打印出来，
REM 避免"改了代码却跑了旧包"（2026-11-30 排查 403 时踩过）。
REM ---------------------------------------------------------------------------
setlocal
set "ROOT=%~dp0..\.."
rem 规范化成绝对路径（否则日志里会看到 doc-develop\90-tools\..\..\... 这种难读路径）
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
set "JAR="
for %%D in ("%ROOT%\deploy\docker\target" "%ROOT%\deploy\jars" "%ROOT%\api\classroom-service\target") do (
    if not defined JAR (
        for /f "delims=" %%F in ('dir /b /o-d "%%~D\classroom-service-*.jar" 2^>nul') do (
            if not defined JAR set "JAR=%%~D\%%F"
        )
    )
)
if not defined JAR (
    echo [X] 找不到 classroom-service-*.jar，请先跑 deploy\build-all.bat（或 bash deploy\build-backends.sh）
    exit /b 1
)
echo [run] %JAR%
java -jar "%JAR%" %*
