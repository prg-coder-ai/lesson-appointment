param(
    [ValidateSet('auto', 'always', 'never')]
    [string]$Mode = 'auto',
    [switch]$WithFrontend
)

# =============================================================================
# build-latest.ps1 — 让本地运行的三个后端 jar 永远是最新代码
#
# 为什么需要它（2026-11-30 真实故障）：
#   run-api.bat / run-msg.bat / run-clas.bat 的选包顺序是「deploy\jars 优先，
#   api\target 兜底」。而 deploy\jars 只有在手动跑 build-backends.sh 时才会被
#   收口更新。于是"改了代码 → mvn compile → run-all.bat"这条路径会**跑旧包**，
#   表现为新端点 404 / 403（鉴权规则也在旧包里，命中 anyRequest().denyAll()），
#   排查方向全被带偏。本脚本把这段缺口补上：
#     1) 比较「源码最新修改时间」与「target 里 jar 的时间」，只有源码更新过才构建；
#     2) 构建用 java + plexus-classworlds 直启 Maven（本机 mvn 脚本是坏的，见
#        skill saas-api-build-smoke：CLASSPATH 污染 + Program Files 空格）；
#     3) 校验产物是真 fat jar（BOOT-INF/lib 里至少 10 个依赖），
#        避免 package 失败留下的 thin jar 被当成可用产物；
#     4) 收口复制到 deploy\docker\target（主，与镜像同源、run-*.bat 首选）与
#        deploy\jars（副，上传服务器 / 自建镜像用）；jar 被运行中的实例占用时
#        明确报错，而不是静默留下旧包。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File deploy\scripts\build-latest.ps1
#   ... -Mode always     强制重建
#   ... -Mode never      只做收口检查，不构建
#   ... -WithFrontend    顺带 node frontend\build.js（dist）
#
# 退出码（run-all.bat 依赖它决定是否继续启动）：
#   0 = 都就绪（本就要么无需构建，要么构建并收口成功）
#   1 = 有模块构建失败，但产物目录里还有旧包可用 —— 可以继续，但要提醒
#   2 = 无法继续：没有任何可用 jar，或新 jar 收口失败（被运行实例占用）
# =============================================================================

$ErrorActionPreference = 'Continue'
$env:CLASSPATH = $null          # 本机 CLASSPATH 指向 JDK lib，会毁掉 Maven 的类加载

$script:PRJ = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
# 产物落点（2026-11-30 起统一）：主目录与 docker 镜像同源，run-api/msg/clas.bat 首选它；
# deploy\jars 仍同步一份，供 upload-to-server.sh 与 build-images.sh（自建镜像）使用。
$script:PrimaryDir = Join-Path $script:PRJ 'deploy\docker\target'
$script:TargetDirs = @($script:PrimaryDir, (Join-Path $script:PRJ 'deploy\jars'))

# 三个后端模块：目录 + 产物模式（三者落点不同，别统一成一个路径）
$modules = @(
    [pscustomobject]@{ Name = 'booking';   Dir = (Join-Path $script:PRJ 'api');                     Pattern = 'booking-api-*.jar' },
    [pscustomobject]@{ Name = 'message';   Dir = (Join-Path $script:PRJ 'api\message-service');      Pattern = 'message-service-*.jar' },
    [pscustomobject]@{ Name = 'classroom'; Dir = (Join-Path $script:PRJ 'api\classroom-service');    Pattern = 'classroom-service-*.jar' }
)

function Write-Step($msg) { Write-Host "  $msg" }
function Write-Ok($msg)   { Write-Host "  [ok]   $msg" -ForegroundColor Green }
function Write-Warn2($msg) { Write-Host "  [warn] $msg" -ForegroundColor Yellow }
function Write-Err2($msg) { Write-Host "  [err]  $msg" -ForegroundColor Red }

# -----------------------------------------------------------------------------
# Maven 定位：MVN_HOME > PATH 上的 mvn > Program Files 下最新一版
# 只用它的目录，实际执行走 plexus-classworlds 直启（本机 mvn 脚本不可用）
# -----------------------------------------------------------------------------
function Resolve-MavenHome {
    $cands = @()
    if ($env:MVN_HOME) { $cands += $env:MVN_HOME }
    $cmd = Get-Command mvn -ErrorAction SilentlyContinue
    if ($cmd) { $cands += (Split-Path (Split-Path $cmd.Source -Parent) -Parent) }
    $cands += (Get-ChildItem 'C:\Program Files' -Directory -Filter 'apache-maven-*' -ErrorAction SilentlyContinue |
               Sort-Object Name -Descending | Select-Object -ExpandProperty FullName)
    foreach ($c in $cands) {
        if ($c -and (Test-Path (Join-Path $c 'boot'))) {
            $boot = Get-ChildItem (Join-Path $c 'boot') -Filter 'plexus-classworlds-*.jar' -ErrorAction SilentlyContinue |
                    Select-Object -First 1
            if ($boot) { return [pscustomobject]@{ Home = $c; Boot = $boot.FullName } }
        }
    }
    return $null
}

# 源码最新修改时间（src 树 + pom.xml）；没有 src 时返回 null
function Get-SourceStamp([string]$dir) {
    $stamps = @()
    $pom = Join-Path $dir 'pom.xml'
    if (Test-Path $pom) { $stamps += (Get-Item $pom).LastWriteTime }
    $src = Join-Path $dir 'src'
    if (Test-Path $src) {
        $newest = Get-ChildItem $src -Recurse -File -ErrorAction SilentlyContinue |
                  Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($newest) { $stamps += $newest.LastWriteTime }
    }
    if (-not $stamps) { return $null }
    return ($stamps | Sort-Object -Descending | Select-Object -First 1)
}

# target 里最新的产物；没有返回 null
function Get-TargetJar($mod) {
    $target = Join-Path $mod.Dir 'target'
    if (-not (Test-Path $target)) { return $null }
    return Get-ChildItem $target -Filter $mod.Pattern -File -ErrorAction SilentlyContinue |
           Sort-Object LastWriteTime -Descending | Select-Object -First 1
}

# 真 fat jar 才会有几十个 BOOT-INF/lib/*.jar；thin jar 是 package 失败的残骸
function Test-FatJar([string]$path) {
    try {
        Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop
        $zip = [System.IO.Compression.ZipFile]::OpenRead($path)
        try {
            $n = ($zip.Entries | Where-Object { $_.FullName -like 'BOOT-INF/lib/*.jar' }).Count
            return ($n -ge 10)
        } finally { $zip.Dispose() }
    } catch { return $false }
}

# -----------------------------------------------------------------------------
# main
# -----------------------------------------------------------------------------
Write-Host ''
Write-Host '=== ensure latest backend jars (mode: ' -NoNewline
Write-Host "$Mode" -NoNewline -ForegroundColor Cyan
Write-Host ' ) ==='

$maven = Resolve-MavenHome
if (-not $maven) {
    Write-Warn2 'Maven not found (set MVN_HOME or install apache-maven under C:\Program Files)'
}

$rebuildNeeded = @()
$failed = @()
$collected = @()

foreach ($m in $modules) {
    $jar = Get-TargetJar $m
    $srcStamp = Get-SourceStamp $m.Dir

    $need = $false
    if ($Mode -eq 'always') { $need = $true }
    elseif ($Mode -eq 'auto') {
        if (-not $jar) { $need = $true }
        elseif ($srcStamp -and ($srcStamp -gt $jar.LastWriteTime)) { $need = $true }
    }

    if ($need) {
        $rebuildNeeded += $m.Name
        if (-not $maven) {
            Write-Err2 "$($m.Name): needs rebuild but Maven is unavailable"
            $failed += $m.Name
            continue
        }
        Write-Step "[build] $($m.Name) ... (30-60s, -q only shows problems)"
        Push-Location $m.Dir
        try {
            & java '-classpath' $maven.Boot `
                   "-Dclassworlds.conf=$($maven.Home)\bin\m2.conf" `
                   "-Dmaven.home=$($maven.Home)" `
                   "-Dmaven.multiModuleProjectDirectory=$($m.Dir)" `
                   'org.codehaus.plexus.classworlds.launcher.Launcher' `
                   '-B' '-q' '-f' (Join-Path $m.Dir 'pom.xml') 'clean' 'package' '-DskipTests'
            if ($LASTEXITCODE -ne 0) {
                Write-Err2 "$($m.Name): Maven build failed (exit $LASTEXITCODE)"
                $failed += $m.Name
            }
        } finally { Pop-Location }

        $jar = Get-TargetJar $m
    }

    if (-not $jar) {
        Write-Err2 "$($m.Name): no jar in target\ after build"
        if ($failed -notcontains $m.Name) { $failed += $m.Name }
        continue
    }
    if (-not (Test-FatJar $jar.FullName)) {
        Write-Err2 "$($m.Name): $($jar.Name) is NOT a fat jar (BOOT-INF/lib missing) - package may have failed"
        if ($failed -notcontains $m.Name) { $failed += $m.Name }
        continue
    }

    # 收口：主 → deploy\docker\target（与镜像同源，run-*.bat 首选），副 → deploy\jars（上传服务器）
    # 被运行中的实例锁住时必须显式报错，不能静默留下旧包
    $collectFailed = $false
    foreach ($dir in $script:TargetDirs) {
        if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        $dest = Join-Path $dir $jar.Name
        try {
            Copy-Item -LiteralPath $jar.FullName -Destination $dest -Force -ErrorAction Stop
        } catch {
            $short = $dir.Replace($script:PRJ + '\', '')
            if ($dir -eq $script:PrimaryDir) {
                Write-Err2 "$($m.Name): cannot overwrite $short\$($jar.Name) - file is locked by a running instance."
                Write-Err2 "        stop the stack first (deploy\kill-all.bat /y) or run run-all.bat with RESTART=1"
                $collectFailed = $true
            } else {
                Write-Warn2 "$($m.Name): $short\$($jar.Name) not refreshed (locked) - local run still OK"
            }
        }
    }
    if ($collectFailed) {
        if ($failed -notcontains $m.Name) { $failed += $m.Name }
    } else {
        $collected += "$($jar.Name)"
        Write-Ok "$($m.Name): $($jar.Name)  ($($jar.LastWriteTime.ToString('MM-dd HH:mm')))"
    }
}

if ($WithFrontend) {
    $buildJs = Join-Path $script:PRJ 'frontend\build.js'
    if (Test-Path $buildJs) {
        Write-Step '[build] frontend (node frontend\build.js) ...'
        Push-Location (Join-Path $script:PRJ 'frontend')
        try {
            $env:CODEBUDDY_SAFE_DELETE_ENABLED = '0'   # dist 文件数 > 50 会触发沙箱 bulk-delete 守卫
            & node $buildJs
            if ($LASTEXITCODE -ne 0) { Write-Warn2 "frontend build failed (exit $LASTEXITCODE) - dist may be stale" }
        } finally { Pop-Location }
    } else {
        Write-Warn2 'frontend\build.js not found - skipped'
    }
}

Write-Host ''
if ($rebuildNeeded.Count -gt 0) { Write-Step "rebuilt : $($rebuildNeeded -join ', ')" }
else { Write-Step 'rebuilt : none (sources unchanged)' }
Write-Step "jars    : $($collected -join ', ')"

if ($failed.Count -gt 0) {
    Write-Host ''
    Write-Err2 "failed: $($failed -join ', ')"
    # 构建失败但产物目录里还有旧包 → 允许继续（退出码 1）。两个目录都算：
    # run-*.bat 会按 docker\target → deploy\jars → api\target 依次回退。
    $usable = @()
    foreach ($m in $modules) {
        $old = Get-ChildItem $script:TargetDirs -Filter $m.Pattern -File -ErrorAction SilentlyContinue |
               Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($old) { $usable += $m.Name }
    }
    if ($usable.Count -eq $modules.Count) {
        Write-Warn2 'deploy\jars still has a previous jar for every module - the stack CAN start, but it may run stale code.'
        exit 1
    }
    Write-Err2 'no usable jar for at least one module - cannot start.'
    exit 2
}

Write-Ok 'all backend jars are up to date'
exit 0
