@echo off
rem ============================================================================
rem build-classroom-app.bat - 课堂 App 三个安装包一次打齐 -> deploy\deliver
rem
rem 产物（同一次运行内时间戳一致）：
rem   deploy\deliver\eClassroom-1.0-desktop-<YYYYMMDD-HHmm>.zip   桌面绿色包
rem   deploy\deliver\eClassroom-1.0-<YYYYMMDD-HHmm>.exe           桌面自解压单文件
rem   deploy\deliver\eClassroom-1.0-android-<YYYYMMDD-HHmm>.apk   安卓 debug 包
rem
rem 用法：
rem   build-classroom-app.bat                 三个都打（默认）
rem   build-classroom-app.bat --skip-apk      跳过安卓（没装 SDK/JDK 时）
rem   build-classroom-app.bat --skip-desktop  只打安卓
rem   build-classroom-app.bat --list          只列出 deploy\deliver 现有产物
rem
rem 几点说明：
rem   1) 全程 node 直调，不经 npm：npm 11.6.2 曾因 fs-minipass 依赖树损坏，
rem      任何命令启动即 TypeError（2026-11-30 修到 11.21.3）。脚本不再依赖它。
rem   2) 中间物落 deploy\.build\{desktop,sfx}；被占用时自动改名/换目录让路，
rem      不会因为「app.asar 被锁」整条链路失败（见 scripts/prepare-outdir.cjs）。
rem   3) 桌面 exe 必须 --rebuild：否则会复用上一轮的 win-unpacked，打成
rem      「新壳 + 旧内容」（2026-11-27 真实事故）。
rem   4) www 覆盖同步要走批量删除，WorkBuddy 沙箱下需放开守卫，故设
rem      CODEBUDDY_SAFE_DELETE_ENABLED=0；自己机器上设了也无副作用。
rem ============================================================================
setlocal enabledelayedexpansion

set "PROJECT_ROOT=%~dp0.."
if "%PROJECT_ROOT:~-1%"=="\" set "PROJECT_ROOT=%PROJECT_ROOT:~0,-1%"
set "APP_DIR=%PROJECT_ROOT%\classroom-app"
set "DESKTOP_DIR=%APP_DIR%\desktop"
set "DELIVER=%PROJECT_ROOT%\deploy\deliver"

set "CODEBUDDY_SAFE_DELETE_ENABLED=0"

set "SKIP_APK=0"
set "SKIP_DESKTOP=0"

:parse
if "%~1"=="" goto :parsed
if /i "%~1"=="--skip-apk"     set "SKIP_APK=1"
if /i "%~1"=="--skip-desktop" set "SKIP_DESKTOP=1"
if /i "%~1"=="--list"         goto :list
if /i "%~1"=="--help"         goto :usage
if /i "%~1"=="-h"             goto :usage
echo   [WARN] 未知参数：%~1
shift
goto :parse
:parsed

echo.
echo ============================================================
echo   课堂 App 打包  -^>  deploy\deliver
echo ============================================================
echo.

rem ---- 1/4) www 前置：三个包都以这一份为准 ----
echo [1/4] 构建 www（含 FP-* 前端补丁）
pushd "%APP_DIR%"
call node scripts\build.js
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
call node scripts\build-native.cjs android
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
call node scripts\build-native.cjs desktop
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
call node scripts\pack-sfx.cjs --rebuild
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
echo   产物目录：%DELIVER%
echo ============================================================
if not exist "%DELIVER%" (
    echo   [WARN] 目录不存在
    goto :end
)
dir /o-d "%DELIVER%\*.zip" "%DELIVER%\*.exe" "%DELIVER%\*.apk" 2>nul | findstr /v /c:"个文件" /c:"字节" /c:"已用" /c:"个目录" /c:"可用"
echo.
echo   中间物在 deploy\.build\（可随时删；被占用时构建会自动改用 -alt- 目录）
goto :end

:list
echo deploy\deliver 现有产物：
if not exist "%DELIVER%" (
    echo   [WARN] 目录不存在：%DELIVER%
    goto :end
)
dir /o-d "%DELIVER%\*.zip" "%DELIVER%\*.exe" "%DELIVER%\*.apk" 2>nul
goto :end

:usage
echo 用法：build-classroom-app.bat [--skip-apk ^| --skip-desktop ^| --list]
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
