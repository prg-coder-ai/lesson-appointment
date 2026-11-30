#!/usr/bin/env node
/**
 * classroom-app 原生端打包入口
 * ==========================================================================
 * 用法：
 *   node scripts/build-native.cjs android          # 打 debug APK
 *   node scripts/build-native.cjs android --release # 打 release（需签名配置）
 *   node scripts/build-native.cjs ios              # 仅同步；真机构建必须 macOS
 *   node scripts/build-native.cjs desktop          # 提示桌面端入口
 *
 * android 构建成功后会自动把 APK 收口到 deploy/docker/classroom/apk
 * （Web 产物 www 由 scripts/build.js 收口到 deploy/docker/classroom/www）。
 * 只要产物、不要收口：SKIP_DEPLOY_COLLECT=1
 *
 * 为什么要这个脚本而不是直接敲 gradlew：
 *   2026-11-26 首次打包踩了三个坑，全部固化进自检，避免复发：
 *     ① Capacitor 6 要 compileSdk 34 / build-tools 34.0.0，本机 SDK 只到 30 → 构建立刻失败
 *     ② Capacitor 生成的 Gradle 8.2.1 **不支持在 JDK 21 上运行**，必须 ≥8.5
 *        （本机 JAVA_HOME 是 jdk-21.0.8.9，没有 JDK 17 可退）
 *     ③ sdkmanager 的命令行参数里带分号，在 Git Bash → cmd 的转义里会被吃掉
 *        （报 "此时不应有 android-34"），必须用 --package_file 传包列表
 */
'use strict';
const fs = require('fs');
const path = require('path');
const os = require('os');
const { spawnSync } = require('child_process');

const ROOT = path.resolve(__dirname, '..');
const REPO = path.resolve(ROOT, '..');   // 仓库根：所有交付产物都落到 <REPO>/deploy 下
const args = process.argv.slice(2);
const target = (args[0] || '').toLowerCase();
const isRelease = args.includes('--release');

function log(s) { console.log(s); }
function fail(msg, hints) {
  console.error('\n✗ ' + msg);
  if (hints) for (const h of hints) console.error('  · ' + h);
  process.exit(1);
}
/**
 * 拼 shell 命令行时给单个参数加引号。
 * 含空白或 cmd 元字符才加，内部的 " 双写（cmd 的转义规则）。
 */
function q(s) {
  s = String(s);
  if (!s) return '""';
  return /[\s"^&|<>()]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
}

/**
 * 执行外部命令。
 *
 * 为什么不能简单用 `shell: process.platform === 'win32'`：
 *   Node 的 shell 模式是把 [cmd, ...args] **按空格拼成一个字符串**再交给
 *   `cmd /c`，参数本身不做转义。于是 `C:\Program Files\nodejs\node.exe`
 *   会被切成 `C:\Program` + `Files\nodejs\node.exe`，cmd 报
 *   「'C:\Program' 不是内部或外部命令」——2026-11-30 用户机器上就是这个错
 *   （本机 node 恰好在无空格路径下，所以本地一直是通的）。
 *
 * 现在的策略：
 *   · 真 exe → 一律 shell:false，交给 Node 自己给每个参数加引号（最可靠）；
 *   · .bat/.cmd → Node 18+ 不能直接 spawn（EINVAL），必须经 cmd；
 *     此时自己把每个参数加好引号，再整体包一层 `cmd /d /s /c "…"`，
 *     /s 让 cmd 只剥掉最外层那一对引号，内的引号原样保留。
 */
function run(cmd, cmdArgs, opts) {
  const argv = cmdArgs || [];
  const isBatch = /\.(cmd|bat)$/i.test(cmd);
  log('\n$ ' + [cmd, ...argv].map(q).join(' '));

  let file = cmd;
  let spawnArgs = argv;
  let extra = {};
  if (process.platform === 'win32' && isBatch) {
    // windowsVerbatimArguments 是关键：否则 Node 会把我们拼好的引号再套一层、
    // 内部引号转义成 \"，cmd 反而认不出来（实测报「系统找不到指定的路径」）。
    file = process.env.ComSpec || 'cmd.exe';
    spawnArgs = ['/d', '/s', '/c', '"' + [cmd, ...argv].map(q).join(' ') + '"'];
    extra = { windowsVerbatimArguments: true };
  }

  const r = spawnSync(file, spawnArgs,
    Object.assign({ stdio: 'inherit', cwd: ROOT, shell: false }, extra, opts || {}));
  if (r.error) fail(`${cmd} 启动失败：${r.error.message}`, ['路径含空格时必须由 Node 加引号，检查是否误用了 shell:true']);
  if (r.status !== 0) fail(`${cmd} 执行失败（exit ${r.status}）`);
}

/**
 * 解析包内 CLI 入口文件，用 `node <entry>` 直接跑。
 *
 * 为什么不用 npx / npm run：
 *   本机 Node 是 v25.2.1，随装 npm 11.6.2 的内置依赖树是坏的 ——
 *   fs-minipass 里嵌套了 minipass@2.9.0（老版本是 `module.exports = Minipass`），
 *   而 fs-minipass 用的是 `const { Minipass } = require('minipass')` → undefined，
 *   于是启动即 `Class extends value undefined`，**任何** npm 命令都跑不起来。
 *   所以构建链路一律绕开 npm，只依赖 `node` 本体 + 已装好的 node_modules。
 */
function resolveBin(pkgDir, binName) {
  const pkgPath = path.join(pkgDir, 'package.json');
  if (!fs.existsSync(pkgPath)) return '';
  let pkg;
  try { pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf8')); } catch (e) { return ''; }
  const rel = typeof pkg.bin === 'string' ? pkg.bin : (pkg.bin && pkg.bin[binName]);
  if (!rel) return '';
  const abs = path.join(pkgDir, rel);
  return fs.existsSync(abs) ? abs : '';
}

const CAP_CLI = resolveBin(path.join(ROOT, 'node_modules', '@capacitor', 'cli'), 'cap');

/* ════════════ Gradle 兜底（版本 + 发行包）════════════ */
// Capacitor 6 生成 8.2.1；JDK 21 下必须 ≥8.5，否则 assembleDebug 直接失败。
// 由于 android/ 被 .gitignore 忽略（可随时 cap add 重建），这里的修正不能依赖
// "记得手工改"，必须在每次构建前自动补齐。
const GRADLE_VER = '8.7';
const GRADLE_DIST_URL = 'https://mirrors.aliyun.com/macports/distfiles/gradle/gradle-' + GRADLE_VER + '-bin.zip';
const GRADLE_MIN_FOR_JDK21 = 8.5;

function wrapperProps() {
  return path.join(ROOT, 'android', 'gradle', 'wrapper', 'gradle-wrapper.properties');
}

function gradleVersionInWrapper() {
  const p = wrapperProps();
  if (!fs.existsSync(p)) return 0;
  const m = fs.readFileSync(p, 'utf8').match(/gradle-(\d+)\.(\d+)-/);
  return m ? parseFloat(m[1] + '.' + m[2]) : 0;
}

/** JDK 21+ 时把 wrapper 拉到 8.7；返回当前版本 */
function ensureGradleWrapper(javaM) {
  const p = wrapperProps();
  if (!fs.existsSync(p)) return 0;          // android/ 没生成，由 checkAndroidEnv 报
  const cur = gradleVersionInWrapper();
  if (javaM < 21 || (cur && cur >= GRADLE_MIN_FOR_JDK21)) return cur;
  let txt = fs.readFileSync(p, 'utf8');
  txt = txt.replace(/distributionUrl=.*/, 'distributionUrl=' + GRADLE_DIST_URL.replace(':', '\\:'))
           .replace(/networkTimeout=\d+/, 'networkTimeout=60000');
  fs.writeFileSync(p, txt);
  log(`  · 已把 Gradle wrapper ${cur || '?'} → ${GRADLE_VER}（JDK ${javaM} 需要 ≥${GRADLE_MIN_FOR_JDK21}）`);
  return parseFloat(GRADLE_VER);
}

/** zip 是否完整：检查末尾是否有 EOCD 签名 PK\x05\x06（截断的包一定没有） */
function isZipComplete(p) {
  try {
    const st = fs.statSync(p);
    if (st.size < 4096) return false;
    const len = Math.min(66000, st.size);
    const fd = fs.openSync(p, 'r');
    const buf = Buffer.alloc(len);
    const read = fs.readSync(fd, buf, 0, len, st.size - len);
    fs.closeSync(fd);
    return buf.subarray(0, read).includes(Buffer.from([0x50, 0x4b, 0x05, 0x06]));
  } catch (e) { return false; }
}

/**
 * 确保 Gradle 发行包已在 wrapper 缓存里。
 * 缓存目录名 = base36(md5(distributionUrl))，与 Gradle 的 PathAssembler 一致
 * （已用腾讯 URL 实算比对过实际目录名，算法无误）。
 * 真实踩坑：腾讯镜像下到一半会截断 → "zip END header not found"，且这类失败
 * 发生在 gradlew 内部，报错信息不指向网络。所以这里先自己下好再交给 gradlew。
 */
function ensureGradleDist() {
  const hash = BigInt('0x' + require('crypto').createHash('md5').update(GRADLE_DIST_URL).digest('hex')).toString(36);
  const dir = path.join(os.homedir(), '.gradle', 'wrapper', 'dists', 'gradle-' + GRADLE_VER + '-bin', hash);
  const zip = path.join(dir, 'gradle-' + GRADLE_VER + '-bin.zip');
  if (fs.existsSync(zip) && isZipComplete(zip)) return;      // 已在且完整，不再联网

  fs.mkdirSync(dir, { recursive: true });
  if (fs.existsSync(zip)) {
    log('  · 缓存里的 Gradle 包不完整（多半是上次下载被截断），重新下载');
    fs.rmSync(zip, { force: true });
  }
  log('  · 下载 Gradle ' + GRADLE_VER + '（约 128 MB，阿里镜像）…');
  // shell:false —— zip 落在 %USERPROFILE%\.gradle\… ，用户名含空格时 shell:true 会把路径截断
  const r = spawnSync('curl', ['-L', '--retry', '3', '--retry-delay', '2', '--max-time', '900',
    '-o', zip, GRADLE_DIST_URL], { stdio: 'inherit', shell: false });
  if (r.status !== 0 || !isZipComplete(zip)) {
    fail('Gradle 发行包下载失败', [
      '手动下载后放到：' + dir,
      '  curl -L -o "' + zip + '" ' + GRADLE_DIST_URL,
      '校验：unzip -t 该文件，必须输出 No errors detected',
    ]);
  }
}

/* ════════════ Android 环境自检 ════════════ */
function javaMajor() {
  // shell:false 同样是为了避免 java 装在带空格路径时被截断
  const r = spawnSync('java', ['-version'], { encoding: 'utf8', shell: false });
  const txt = String(r.stderr || '') + String(r.stdout || '');
  const m = txt.match(/version "(\d+)(?:\.(\d+))?/);
  return m ? parseInt(m[1], 10) : 0;
}

function checkAndroidEnv() {
  const problems = [];

  // ① JDK
  const jm = javaMajor();
  if (!jm) problems.push('找不到 java（JAVA_HOME 未配或不在 PATH）');
  else if (jm < 17) problems.push(`JDK ${jm} 太低：Capacitor 6 需要 JDK 17+`);

  // ② Android SDK 平台与构建工具
  const sdk = process.env.ANDROID_HOME || process.env.ANDROID_SDK_ROOT || '';
  if (!sdk || !fs.existsSync(sdk)) {
    problems.push('ANDROID_HOME / ANDROID_SDK_ROOT 未指向有效 SDK 目录');
  } else {
    const hasPlatform = fs.existsSync(path.join(sdk, 'platforms', 'android-34'));
    const hasBt = fs.existsSync(path.join(sdk, 'build-tools', '34.0.0'));
    if (!hasPlatform || !hasBt) {
      const missing = [];
      if (!hasPlatform) missing.push('platforms;android-34');
      if (!hasBt) missing.push('build-tools;34.0.0');
      problems.push(`SDK 缺少：${missing.join('、')}\n    装法（注意必须用 --package_file，命令行直接带分号会被 cmd 吃掉）：\n`
        + `      printf '${missing.join('\\n')}\\n' > pkgs.txt\n`
        + `      sdkmanager.bat --package_file=pkgs.txt`);
    }
  }

  // ③ Gradle wrapper：必须存在（android/ 生成过）
  if (!fs.existsSync(wrapperProps())) {
    problems.push('android/ 未生成：先跑 npx cap add android');
  }

  if (problems.length) {
    fail('Android 构建环境不满足：', problems);
  }
  log('✓ 环境自检通过：JDK ' + jm + '，SDK ' + sdk);
  return jm;
}

/* ════════════ 三个目标 ════════════ */
/**
 * 补 Android 清单里的能力声明（幂等，每次构建前跑一遍）。
 *
 * 为什么必须自动补：`npx cap add android` 生成的清单**只有 INTERNET**，
 * 而课堂要用摄像头/麦克风（WebView 的 getUserMedia 前必须先有 manifest 权限）；
 * 源站是 http（内网调试）时还要显式开 usesCleartextTraffic —— Android 9+ 默认禁明文。
 * android/ 在 .gitignore 里、随时可能被 cap add 重建，所以不能靠"记得手工改"。
 */
function ensureAndroidManifest() {
  const p = path.join(ROOT, 'android', 'app', 'src', 'main', 'AndroidManifest.xml');
  if (!fs.existsSync(p)) { log('  · 清单未生成，跳过（先 npx cap add android）'); return; }
  let s = fs.readFileSync(p, 'utf8');
  const orig = s;

  // ① 权限：课堂音视频 + 网络
  const need = [
    'android.permission.CAMERA',
    'android.permission.RECORD_AUDIO',
    'android.permission.MODIFY_AUDIO_SETTINGS',
    'android.permission.INTERNET'
  ];
  const missing = need.filter((x) => s.indexOf('android:name="' + x + '"') < 0);
  if (missing.length) {
    const block = missing.map((x) => '    <uses-permission android:name="' + x + '" />').join('\n');
    s = s.replace('</manifest>', block + '\n</manifest>');
  }

  // ② 明文流量：只有源站是 http 才开（正式 https 源站保持关闭）
  let url = '';
  try {
    const cap = JSON.parse(fs.readFileSync(path.join(ROOT, 'capacitor.config.json'), 'utf8'));
    url = (cap.server && cap.server.url) || '';
  } catch (e) { /* 配置缺失时按 http 未启用处理 */ }
  const needCleartext = /^http:\/\//i.test(url);
  if (needCleartext && s.indexOf('usesCleartextTraffic') < 0) {
    s = s.replace(/<application(\s)/, '<application android:usesCleartextTraffic="true"$1');
  }

  if (s !== orig) {
    fs.writeFileSync(p, s, 'utf8');
    const parts = [];
    if (missing.length) parts.push('补权限 ' + missing.join('/'));
    if (needCleartext && orig.indexOf('usesCleartextTraffic') < 0) parts.push('开明文流量(源站 ' + url + ')');
    log('  · AndroidManifest：' + parts.join('，'));
  } else {
    log('  · AndroidManifest：已满足（权限/明文流量）');
  }
}

function buildAndroid() {
  const jm = checkAndroidEnv();
  log('\n[1/3] Gradle 兜底');
  const ver = ensureGradleWrapper(jm);
  if (Number(ver) === parseFloat(GRADLE_VER)) {
    ensureGradleDist();                    // 只有 wrapper 指向同一个 URL 时才预下载，否则 hash 目录对不上
    log('  · Gradle ' + GRADLE_VER + ' 已就绪');
  } else {
    log('  · wrapper 是 ' + ver + '（≥' + GRADLE_MIN_FOR_JDK21 + '），交给 gradlew 自行下载');
  }

  log('\n[2/3] 同步 www 到 android/');
  if (!CAP_CLI) fail('找不到 Capacitor CLI：classroom-app/node_modules/@capacitor/cli', ['先在 classroom-app 下 npm install（本机会因 npm 坏掉而失败，见文件末尾说明）']);
  run(process.execPath, [CAP_CLI, 'sync', 'android']);
  ensureAndroidManifest();

  log('\n[3/3] Gradle 构建（首次会下载 AGP 与 androidx 依赖，几分钟）');
  const gradle = path.join(ROOT, 'android', process.platform === 'win32' ? 'gradlew.bat' : 'gradlew');
  const task = isRelease ? 'assembleRelease' : 'assembleDebug';
  run(gradle, [task, '--no-daemon'], { cwd: path.join(ROOT, 'android') });

  const out = path.join(ROOT, 'android', 'app', 'build', 'outputs', 'apk',
    isRelease ? 'release' : 'debug');
  if (fs.existsSync(out)) {
    const apks = fs.readdirSync(out).filter((f) => f.endsWith('.apk'));
    log('\n✓ 产物：');
    for (const f of apks) {
      const p = path.join(out, f);
      log('  ' + p + '  (' + (fs.statSync(p).size / 1048576).toFixed(1) + ' MB)');
    }
    if (isRelease) {
      log('\n提示：release 包未签名时无法直接安装。签名做法见 doc-develop/08-电子课堂/ 下的打包指南。');
    } else {
      log('\n安装到已连接设备：adb install -r <上面的 apk>');
    }
  }

  // 收口到 deploy/docker/classroom/apk —— 与 www 同一落点，
  // 发布脚本 / Dockerfile 只认这里，避免再出现「产物散在多处、取到旧包」。
  require('./collect-deploy').collectApk({ variant: isRelease ? 'release' : 'debug' });

  // 再放一份到 deploy/deliver —— 对外分发的唯一筐，和桌面 zip / exe 并列，
  // 文件名带时间戳，保留历史版本（build-all.bat 不再自己拷）。
  const deliver = path.join(REPO, 'deploy', 'deliver');
  const srcDir = path.join(ROOT, 'android', 'app', 'build', 'outputs', 'apk',
    isRelease ? 'release' : 'debug');
  if (fs.existsSync(srcDir)) {
    fs.mkdirSync(deliver, { recursive: true });
    const tag = isRelease ? 'android-release' : 'android';
    for (const f of fs.readdirSync(srcDir).filter((x) => /\.apk$/i.test(x))) {
      const dst = path.join(deliver, 'eClassroom-1.0-' + tag + '-' + stamp() + '.apk');
      fs.copyFileSync(path.join(srcDir, f), dst);
      log('  → ' + dst + '  (' + (fs.statSync(dst).size / 1048576).toFixed(1) + ' MB)');
    }
  }
}

function buildIos() {
  if (!CAP_CLI) fail('找不到 Capacitor CLI：classroom-app/node_modules/@capacitor/cli');
  run(process.execPath, [CAP_CLI, 'sync', 'ios']);
  const project = path.join(ROOT, 'ios', 'App');
  if (process.platform !== 'darwin') {
    log('\n⚠ 已同步 www 到 iOS 工程，但**无法在本机构建**：iOS 编译/签名/上架只能在 macOS + Xcode 上完成。');
    log('  工程已就绪：' + project + '/App.xcworkspace');
    log('  到 Mac 上执行：');
    log('    cd classroom-app/ios/App && pod install');
    log('    open App.xcworkspace     # Xcode → Signing & Capabilities 选团队 → Run');
    log('  或者用 GitHub Actions 的 macos runner（见打包指南 §4.3）。');
    return;
  }
  log('\n工程已同步。用 Xcode 打开：' + path.join(project, 'App.xcworkspace'));
  log('命令行构建：xcodebuild -workspace App.xcworkspace -scheme App -configuration Release archive');
}

/**
 * 桌面端（Electron + electron-builder）
 * ────────────────────────────────────────────────────────────────
 * 直接调 electron-builder 的 CLI 入口，不经 npm run / npx（理由见 resolveBin）。
 *
 * 产物落点（2026-11-30 统一收口到 deploy/，与 www、APK 同一套模型）：
 *   deploy/.build/desktop/win-unpacked/   解包目录（中间物，可随时删）
 *   deploy/deliver/eClassroom-1.0-desktop-<时间戳>.zip   对外分发的绿色包
 */
function buildDesktop() {
  const d = path.join(ROOT, 'desktop');
  const outDir = path.join(REPO, 'deploy', '.build', 'desktop');
  const deliver = path.join(REPO, 'deploy', 'deliver');
  log('\n桌面端（Electron）：' + d);

  // ① 前置：www 产物 + config.json
  const www = path.join(ROOT, 'www');
  if (!fs.existsSync(path.join(www, 'index.html'))) {
    fail('desktop/www 未生成：先跑 node classroom-app/scripts/build.js', [
      'electron-builder 会把 ../www 打进 resources/www，缺了就是白屏',
    ]);
  }
  const cfgPath = path.join(d, 'config.json');
  if (!fs.existsSync(cfgPath)) fail('缺 desktop/config.json（内含 api/message/classroom 三个 upstream 地址）');

  // ② 依赖：electron-builder 必须已安装
  const eb = resolveBin(path.join(d, 'node_modules', 'electron-builder'), 'electron-builder');
  if (!eb) {
    fail('desktop/node_modules 缺 electron-builder', [
      'cd classroom-app/desktop && npm install',
    ]);
  }

  // ③ 目标平台：Windows 打 zip（build.win.target 里配的是 zip），mac/linux 跟随宿主
  const platArgs = process.platform === 'win32'
    ? ['--win', '--x64']
    : process.platform === 'darwin' ? ['--mac'] : ['--linux'];
  // 清空输出目录（删不掉会自动改名/换目录让路，见 prepare-outdir.cjs）
  const { prepareOutDir, listTrash } = require('./prepare-outdir.cjs');
  const prep = prepareOutDir(outDir, { log });
  const buildOut = prep.dir;
  // 显式再传一次 output：package.json 里已配 deploy/.build/desktop，
  // 这里传绝对路径，防止从别的 cwd 调用时相对路径解析到别处。
  run(process.execPath, [eb, ...platArgs, '--publish', 'never',
    '-c.directories.output=' + buildOut], { cwd: d });

  // ④ 校验产物：electron-builder 偶发「exit 0 但目录空」，必须自己点一遍
  const arts = fs.existsSync(buildOut)
    ? fs.readdirSync(buildOut).filter((f) => /\.(zip|exe|dmg|AppImage)$/i.test(f))
    : [];
  if (!arts.length) fail('electron-builder 返回成功但 ' + buildOut + ' 里没有安装包', ['看上面的日志里有没有 warnings/errors']);

  // ⑤ 分发包挪到 deploy/deliver（带时间戳，避免覆盖上一版），解包目录留在 .build
  fs.mkdirSync(deliver, { recursive: true });
  log('\n✓ 产物：');
  for (const f of arts) {
    const src = path.join(buildOut, f);
    const ext = path.extname(f);
    const dst = path.join(deliver, 'eClassroom-1.0-desktop-' + stamp() + ext);
    if (fs.existsSync(dst)) fs.rmSync(dst, { force: true });
    fs.renameSync(src, dst);
    log('  ' + dst + '  (' + (fs.statSync(dst).size / 1048576).toFixed(1) + ' MB)');
  }
  log('  （解包目录：' + path.join(buildOut, 'win-unpacked') + '）');

  // ⑥ www 与 config 是否真的进了 resources（打错包时最常见的两种错法）
  const res = path.join(buildOut, 'win-unpacked', 'resources');
  if (fs.existsSync(res)) {
    const okWww = fs.existsSync(path.join(res, 'www', 'index.html'));
    const okCfg = fs.existsSync(path.join(res, 'config.json'));
    log('\n  resources/www/index.html : ' + (okWww ? '✓' : '✗ 缺（extraResources 没生效）'));
    log('  resources/config.json    : ' + (okCfg ? '✓ 可改（挪出 app.asar 后生效）' : '✗ 缺'));
  }
  log('\n首次分发前：改 ' + path.join(buildOut, 'win-unpacked') + ' 下那份 resources/config.json 的 upstream 三个地址。');

  // ⑦ 遗留的 .trash-* 提醒（占空间但不影响构建）
  const trashDirs = listTrash(path.dirname(outDir));
  if (trashDirs.length) {
    log('\n  ⚠ ' + path.dirname(outDir) + ' 下有 ' + trashDirs.length + ' 个被占用而改名让路的旧目录：');
    trashDirs.forEach((t) => log('      ' + path.basename(t)));
    log('    关闭 eclassroom.exe 后可删除这些目录回收空间。');
  }
}

/** 与 pack-sfx / build-all 一致的时间戳：YYYYMMDD-HHmm；PKG_STAMP 由一键脚本统一注入 */
function stamp() {
  if (process.env.PKG_STAMP) return process.env.PKG_STAMP;
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return '' + d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate())
    + '-' + p(d.getHours()) + p(d.getMinutes());
}

/* ════════════ npm 事故说明（2026-11-30 已修复，记录防复发）════════════ */
// 症状：任意 npm 命令都报
//   TypeError: Class extends value undefined is not a constructor or null
//   at ...\npm\node_modules\fs-minipass\lib\index.js:136:4
// 根因：npm 11.6.2 的 fs-minipass 用 const { Minipass } = require('minipass')，
//       但嵌套目录里装的是 minipass@2.9.0（module.exports = Minipass，没有 .Minipass），
//       解构得到 undefined → class extends undefined。
// 已修（2026-11-30）：用另一个可用 npm 执行
//        npm install -g npm@11 --prefix "C:\Program Files\nodejs"
//   升级到 npm 11.21.3 后恢复正常，`npm run pack:win` 等命令可照常使用。
// 脚本仍坚持用 `node <cli>` 直调而非 npm：少一层进程与环境变量继承，报错更直接。

/* ════════════ 路由 ════════════ */
switch (target) {
  case 'android': buildAndroid(); break;
  case 'ios': buildIos(); break;
  case 'desktop': case 'win': case 'windows': buildDesktop(); break;
  default:
    log('用法：node scripts/build-native.cjs <android|ios|desktop> [--release]');
    process.exit(1);
}
