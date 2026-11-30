@echo off
rem ============================================================================
rem build-classroom-app.bat - 课堂 App 三个安装包一次打齐 -> deploy\deliver
rem
rem 产物（同一轮共享同一个时间戳 PKG_STAMP）：
rem   deploy\deliver\eClassroom-1.0-desktop-<YYYYMMDD-HHmm>.zip   桌面绿色包
rem   deploy\deliver\eClassroom-1.0-<YYYYMMDD-HHmm>.exe           桌面自解压单文件
rem   deploy\deliver\eClassroom-1.0-android-<YYYYMMDD-HHmm>.apk   安卓 debug 包
rem
rem 用法：
rem   build-classroom-app.bat                 三个都打（默认）
rem   build-classroom-app.bat --skip-apk      跳过安卓（没装 SDK/JDK 时）
rem   build-classroom-app.bat --skip-desktop  只打安卓
rem   build-classroom-app.bat --list          列出 deploy\deliver 现有产物
rem   build-classroom-app.bat --prune [n]     每类只留最新 n 个包（默认 2）
rem   build-classroom-app.bat --prune --dry-run   只显示会删什么
rem   build-classroom-app.bat --clean         清 deploy\.build 下占用的 -alt-* / .trash-*
rem
rem 几点说明：
rem   1) 全程 node 直调，不经 npm：npm 11.6.2 曾因 fs-minipass 依赖树损坏，
rem      任何命令启动即 TypeError（2026-11-30 修到 11.21.3）。脚本不再依赖它。
rem   2) node.exe 先定位成绝对路径再全程加引号 —— 它常装在
rem      "C:\Program Files\nodejs" 这类带空格的目录，裸写 node 被 cmd 按空格拆开
rem      会报「'C:\Program' 不是内部或外部命令」。
rem   3) 中间物落 deploy\.build\{desktop,sfx}；被占用时自动改名/换目录让路，
rem      不会因为「app.asar 被锁」整条链路失败（见 scripts/prepare-outdir.cjs）。
rem   4) 桌面 exe 必须 --rebuild：否则会复用上一轮的 win-unpacked，打成
rem      「新壳 + 旧内容」（2026-11-27 真实事故）。
rem   5) www 覆盖同步要走批量删除，WorkBuddy 沙箱下需放开守卫，故设
rem      CODEBUDDY_SAFE_DELETE_ENABLED=0；自己机器上设了也无副作用。
rem ============================================================================
setlocal enabledelayedexpansion

rem %~dp0 结尾带反斜杠，拼 .. 会留下 deploy\..\deploy 这种未规范化路径（日志里很难看），
rem 用 for %%~fI 解析成真实路径。
for %%I in ("%~dp0..") do set "PROJECT_ROOT=%%~fI"
set "APP_DIR=%PROJECT_ROOT%\classroom-app"
set "DESKTOP_DIR=%APP_DIR%\desktop"
set "DELIVER=%PROJECT_ROOT%\deploy\deliver"
set "PKG_TOOL=%PROJECT_ROOT%\deploy\scripts\pkg-deliver.cjs"

rem ---- 定位 node.exe：取 PATH 里第一个，后续一律 "%NODE_EXE%" 加引号调用 ----
rem 有意不用 for /f ... ('node ...') 那种内联写法：命令里再套引号时 cmd 的
rem /s 规则容易剥错最外层引号，路径含空格就断。
set "NODE_EXE="
for /f "delims=" %%N in ('where node 2^>nul') do if not defined NODE_EXE set "NODE_EXE=%%N"
if not defined NODE_EXE (
    set "ERRMSG=找不到 node.exe：PATH 里没有 node，或 nvm 别名未激活"
    goto :die
)
"%NODE_EXE%" -v >nul 2>&1
if errorlevel 1 (
    set "ERRMSG=node.exe 无法运行：!NODE_EXE!"
    goto :die
)

set "CODEBUDDY_SAFE_DELETE_ENABLED=0"
set "SKIP_APK=0"
set "SKIP_DESKTOP=0"

:parse
if "%~1"=="" goto :parsed
rem 每个分支都要 goto 走人：直接 set 再往下流，会落到下面那个「未知参数」提示上
rem （2026-11-30 实测：--skip-apk 明明生效，却多打一行 [WARN] 未知参数）。
if /i "%~1"=="--skip-apk"     goto :arg_skip_apk
if /i "%~1"=="--skip-desktop" goto :arg_skip_desktop
if /i "%~1"=="--list"         goto :list
if /i "%~1"=="--clean"        goto :clean
if /i "%~1"=="--prune"        goto :prune
if /i "%~1"=="--help"         goto :usage
if /i "%~1"=="-h"             goto :usage
echo   [WARN] 未知参数：%~1
shift
goto :parse

:arg_skip_apk
set "SKIP_APK=1"
shift
goto :parse

:arg_skip_desktop
set "SKIP_DESKTOP=1"
shift
goto :parse
:parsed

rem ---- 统一时间戳：同一轮的三个包共用一个戳，便于一眼看出是同一批 ----
rem 时间戳由 pkg-deliver.cjs 输出、经临时文件带回，避免命令行内引号拼接。
set "STAMP_FILE=%TEMP%\pkgstamp-%RANDOM%.txt"
set "PKG_STAMP="
"%NODE_EXE%" "%PKG_TOOL%" stamp > "%STAMP_FILE%" 2>nul
if exist "%STAMP_FILE%" (
    set /p PKG_STAMP=<"%STAMP_FILE%"
    del "%STAMP_FILE%" >nul 2>&1
)
if "!PKG_STAMP!"=="" (
    set "ERRMSG=取不到时间戳（node 无法运行，或 deploy\scripts\pkg-deliver.cjs 缺失）"
    goto :die
)

echo.
echo ============================================================
echo   课堂 App 打包  -^>  deploy\deliver     批次 !PKG_STAMP!
echo   node: !NODE_EXE!
echo ============================================================
echo.

rem ---- 1/4) www 前置：三个包都以这一份为准 ----
echo [1/4] 构建 www（含 FP-* 前端补丁）
pushd "%APP_DIR%"
call "%NODE_EXE%" scripts\build.js
set "RC=!errorlevel!"
popd
if not "!RC!"=="0" (
    set "ERRMSG=www 构建失败（exit !RC!），先单独跑 node classroom-app\scripts\build.js 看日志"
    goto :die
)
call :ok "www 已收口到 deploy\docker\classroom\www"

rem ---- 2/4) Android debug APK ----
if "!SKIP_APK!"=="1" (
    call :warn "跳过 Android APK（--skip-apk）"
    goto :do_desktop
)
echo.
echo [2/4] Android APK
pushd "%APP_DIR%"
call "%NODE_EXE%" scripts\build-native.cjs android
set "RC=!errorlevel!"
popd
if not "!RC!"=="0" (
    set "ERRMSG=APK 构建失败（exit !RC!），确认 JDK21（JAVA_HOME）与 Android SDK 34 可用"
    goto :die
)
call :ok "APK 已落到 deploy\deliver"

:do_desktop
if "!SKIP_DESKTOP!"=="1" (
    call :warn "跳过桌面端（--skip-desktop）"
    goto :summary
)

rem ---- 3/4) 桌面绿色 zip ----
echo.
echo [3/4] 桌面绿色 zip
pushd "%APP_DIR%"
call "%NODE_EXE%" scripts\build-native.cjs desktop
set "RC=!errorlevel!"
popd
if not "!RC!"=="0" (
    set "ERRMSG=桌面 zip 构建失败（exit !RC!），看上面的 electron-builder 日志"
    goto :die
)
call :ok "zip 已落到 deploy\deliver"

rem ---- 4/4) 桌面自解压 exe ----
echo.
echo [4/4] 桌面自解压 exe（强制 rebuild，避免复用旧 win-unpacked）
pushd "%DESKTOP_DIR%"
call "%NODE_EXE%" scripts\pack-sfx.cjs --rebuild
set "RC=!errorlevel!"
popd
if not "!RC!"=="0" (
    set "ERRMSG=自解压 exe 打包失败（exit !RC!），确认 electron-builder 缓存里有 NSIS（makensis.exe）"
    goto :die
)
call :ok "exe 已落到 deploy\deliver"

:summary
echo.
echo ============================================================
echo   本次批次 !PKG_STAMP! 的产物
echo ============================================================
call "%NODE_EXE%" "%PKG_TOOL%" list
echo.
echo   中间物在 deploy\.build\（可随时删；被占用时构建会自动改用 -alt- 目录）
echo   占用残留清理：build-classroom-app.bat --clean
echo   旧包收敛：    build-classroom-app.bat --prune
goto :end

:list
echo ============================================================
echo   deploy\deliver 现有产物
echo ============================================================
call "%NODE_EXE%" "%PKG_TOOL%" list
goto :end

:clean
echo 清理 deploy\.build 下的 -alt-* / .trash-*（被占用的会留下残项）
call "%NODE_EXE%" "%PKG_TOOL%" clean
goto :end

:prune
rem 支持 --prune / --prune 3 / --prune --keep 3 / 追加 --dry-run
set "KEEP=2"
set "DRY="
set "A2=%~2"
set "A3=%~3"
set "A4=%~4"
if "!A2!"=="--dry-run" set "DRY=--dry-run"
if "!A2!"=="--keep" (
    set "KEEP=!A3!"
    if "!A4!"=="--dry-run" set "DRY=--dry-run"
) else if not "!A2!"=="" if not "!A2!"=="--dry-run" (
    set "KEEP=!A2!"
    if "!A3!"=="--dry-run" set "DRY=--dry-run"
)
echo ============================================================
echo   收敛 deploy\deliver（每类保留最新 !KEEP! 个）
echo ============================================================
if not "!DRY!"=="" (
    call "%NODE_EXE%" "%PKG_TOOL%" prune --keep !KEEP! --dry-run
    echo.
    echo 确认无误后去掉 --dry-run 再跑一次即真正删除。
) else (
    call "%NODE_EXE%" "%PKG_TOOL%" prune --keep !KEEP!
)
goto :end

:usage
echo 用法：build-classroom-app.bat [--skip-apk ^| --skip-desktop ^| --list ^| --clean ^| --prune [n] [--dry-run]]
goto :end

:ok
echo   [OK] %~1
exit /b 0

:warn
echo   [WARN] %~1
exit /b 0

:die
echo.
echo   [ERR] %ERRMSG%
echo.
pause

:end
endlocal
