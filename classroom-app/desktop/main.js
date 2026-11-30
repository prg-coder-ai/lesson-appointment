/**
 * 云课堂桌面版主进程（Windows / macOS / Linux）
 * ==========================================================================
 * 为什么是 Electron 而不是 Capacitor：
 *   Capacitor 官方只有 iOS / Android 两个 target，**没有桌面**。Windows 桌面
 *   只能另选壳。备选 Tauri 体积更小，但要 Rust 工具链 + WebView2 运行时，
 *   且 WebSocket 代理需另写；本项目已有完整 www 静态包，Electron 是最短路径。
 *
 * 为什么开本地 HTTP server 而不是 loadFile：
 *   file:// 不是安全上下文 → navigator.mediaDevices 为 undefined → 课堂采不到
 *   摄像头/麦克风。http://127.0.0.1 是安全上下文，getUserMedia 正常。
 *   （详见 server.js 头部注释）
 *
 * 职责边界：本文件只管「找一个空闲端口 → 起 server → 开窗口 → 放行设备权限」，
 * 静态服务与 API/WS 分流全在 server.js，可用 node 单独验证。
 */
'use strict';
const electronApi = require('electron');

/**
 * 启动前置断言 —— 防的是一类很难自己看出来的失败：
 * 某些编辑器/IDE 内置终端会注入 `ELECTRON_RUN_AS_NODE=1`，此时 electron.exe
 * 会退化成纯 Node 运行，`require('electron')` 只返回一个路径字符串、没有 app 对象。
 * 原本的报错是 "Cannot read properties of undefined (reading 'whenReady')"，
 * 完全指不到真正原因，所以这里提前拦一道并说清怎么修。
 */
if (!electronApi || typeof electronApi.app === 'undefined') {
  console.error('');
  console.error('✗ 没有在 Electron 运行时里启动（require(\'electron\') 没拿到 app 对象）。');
  console.error('  最常见原因：环境变量 ELECTRON_RUN_AS_NODE=1 —— 它会让 electron.exe 退化成纯 Node。');
  console.error('  · Windows 临时清掉：      set ELECTRON_RUN_AS_NODE=  &&  npm start');
  console.error('  · PowerShell 临时清掉：   $env:ELECTRON_RUN_AS_NODE=\'\'; npm start');
  console.error('  · 确认用的是本地 electron：npx electron --version 应输出 v33.x（不是 v20.x）');
  console.error('');
  process.exit(1);
}

const { app, BrowserWindow, ipcMain, nativeImage, shell, session, dialog, desktopCapturer } = electronApi;
const fs = require('fs');
const os = require('os');
const path = require('path');
const { createAppServer, resolveBasePort, listenWithFallback } = require('./server');
const { badgeImage } = require('./badge-icon');

/**
 * 绿色版数据目录 —— 必须在 app ready 之前设置。
 *
 * 目标：登录态（localStorage/token）、缓存全部落在 exe 同级的 data/ 下，
 * 拷走文件夹 = 带走全部状态，删掉文件夹 = 不留痕。
 *
 * 只对「解压目录版」（zip / win-unpacked）接管，判断依据两条：
 *   ① exe 同级存在 resources/app.asar —— 说明是打好的包，不是开发态
 *   ② exe 不在系统临时目录 —— 排除 portable 单文件（它每次启动把 273MB
 *      解压到 %TEMP% 再运行，进程的 execPath 在 temp 里，数据放那里会被清掉）
 *
 * 实测记录（2026-11-26）：portable 版**拿不到** PORTABLE_EXECUTABLE_DIR，
 * 数据默认落到 %APPDATA%\classroom-desktop，绿色语义不成立。所以最终产物
 * 只保留 zip 目录版，portable 已从 win.target 移除。
 */
function pickGreenDataDir() {
  try {
    const exeDir = path.dirname(process.execPath);
    if (!fs.existsSync(path.join(exeDir, 'resources', 'app.asar'))) return '';   // 开发态
    const tmp = os.tmpdir().toLowerCase();
    if (exeDir.toLowerCase().startsWith(tmp)) return '';                          // portable 解压态
    return path.join(exeDir, 'data');
  } catch (e) {
    return '';
  }
}

const greenDataDir = pickGreenDataDir();
if (greenDataDir) {
  try {
    fs.mkdirSync(greenDataDir, { recursive: true });
    app.setPath('userData', greenDataDir);
    console.log('[classroom-desktop] 绿色版数据目录：' + greenDataDir);
  } catch (e) {
    console.warn('[classroom-desktop] 数据目录设置失败，回退默认：' + e.message);
  }
}

/* ══════════════════ 路径解析（开发态 / 打包后） ══════════════════ */
function configPath() {
  const dev = path.join(__dirname, 'config.json');
  if (fs.existsSync(dev)) return dev;                       // 开发：desktop/config.json
  return path.join(process.resourcesPath, 'config.json');   // 打包：<安装目录>/resources/config.json
}

/**
 * 读运行配置。
 *
 * ★ 打包版**故意**把 config.json 放在 asar 外面（package.json 的 extraResources）：
 *   地址改了只需替换 <安装目录>/resources/config.json 再重启，不用重新打包。
 *   2026-11-30 之前它被 files 打在 app.asar 里，结果是"文档说能改、实际改不到"。
 *   所以这里读不到时要说清楚该放哪，而不是抛一个 ENOENT 堆栈。
 */
function loadConfig() {
  const p = configPath();
  try {
    return JSON.parse(fs.readFileSync(p, 'utf8'));
  } catch (e) {
    const msg = [
      '读不到运行配置 config.json',
      '  实际查找：' + p,
      '  开发态应为：classroom-app/desktop/config.json',
      '  安装版应为：<安装目录>\\resources\\config.json（缺了就用 npm run pack:sfx 重打一次，它会随包带出）',
      '  原始错误：' + e.message
    ].join('\n');
    console.error('✗ ' + msg);
    try { dialog.showErrorBox('云课堂 · 启动失败', msg); } catch (_) { /* 无 GUI 时只留日志 */ }
    process.exit(1);
  }
}

function resolveWww() {
  const dev = path.resolve(__dirname, '../www');
  if (fs.existsSync(path.join(dev, 'launch.html'))) return dev;
  const packed = path.join(process.resourcesPath, 'www');   // extraResources 带进来的
  if (fs.existsSync(path.join(packed, 'launch.html'))) return packed;
  throw new Error('找不到 www（其中必须有 launch.html）。先执行：node ../scripts/build.js');
}

const CFG = loadConfig();

/* ══════════════════ 窗口 ══════════════════ */
let mainWindow = null;
let appServer = null;
let listenPort = 0;

/* ───────── 屏幕/窗口捕获（教学区域录制 + 独立屏幕共享）─────────
 * Electron 33 里 web 调 getDisplayMedia 必须主进程提供源，否则直接 reject
 * （Chromium 原生 picker 在 Electron 里默认不可用；useSystemPicker 仅 macOS 15+）。
 * 从历史版本 2026-11-24-23-15-29/main.js 移植。
 * pickedSourceId 为空时回落到第一个可用源，保证「点了就能用」。
 */
let pickedSourceId = null;
let pickedAudio = false;

async function listCaptureSources() {
  const sources = await desktopCapturer.getSources({
    types: ['window', 'screen'],
    thumbnailSize: { width: 240, height: 135 },
    fetchWindowIcons: false
  });
  const selfId = (mainWindow && !mainWindow.isDestroyed() && typeof mainWindow.getMediaSourceId === 'function')
    ? mainWindow.getMediaSourceId() : '';
  return sources
    .filter((s) => s.id !== selfId)
    .map((s) => ({ id: s.id, name: s.name || '(未命名窗口)' }));
}

function installDisplayMediaHandler() {
  session.defaultSession.setDisplayMediaRequestHandler(async (request, callback) => {
    try {
      const sources = await desktopCapturer.getSources({
        types: ['window', 'screen'],
        thumbnailSize: { width: 0, height: 0 }   // 只要 id/name，跳过缩略图开销
      });
      const selfId = (mainWindow && !mainWindow.isDestroyed() && typeof mainWindow.getMediaSourceId === 'function')
        ? mainWindow.getMediaSourceId() : '';
      const usable = sources.filter((s) => s.id !== selfId);
      let target = pickedSourceId ? usable.find((s) => s.id === pickedSourceId) : null;
      if (!target) target = usable[0];
      if (!target) { callback(null); return; }

      const grant = { video: target };
      // loopback 仅 Windows 支持；其他平台不强行给，系统声音由用户另开麦克风
      if (pickedAudio && process.platform === 'win32') grant.audio = 'loopback';
      pickedSourceId = null;  // 一次性选中，下次重新选
      callback(grant);
    } catch (e) {
      console.warn('[capture] 获取捕获源失败：' + (e && e.message || e));
      callback(null);
    }
  });
  console.log('[classroom-desktop] display-capture handler installed');
}

/* ───────── 监听端口 ─────────
 * reason 与实现都在 server.js 的 resolveBasePort / listenWithFallback 里
 * （放那里是为了能被 tools/check 或单测直接 require，可验证顺延分支）。
 * 一句话：origin 必须跨启动稳定，否则 localStorage 每次都是空的 ——
 * token 丢（每次要重登）+ eclassroomConfig 丢（课堂按钮首次渲染不出来）。
 */
const LISTEN_PORT_MAX_TRIES = 20;

/* ───────── 任务栏未读角标 ─────────
 * 页面（app-unread.js）算出未读数后经 preload → 这里，落到两处：
 *   · Windows / Linux：`win.setOverlayIcon()` —— 窗口图标右下角的小红点数字。
 *     `app.setBadgeCount()` 在 Windows 上**不支持**（仅 macOS / Linux Dock），
 *     所以必须走 overlay 这条路，这也是要自绘 PNG 的原因（见 badge-icon.js）。
 *   · macOS：`app.setBadgeCount()` 才是原生 Dock 角标，两个都调，各取所长。
 *
 * 容错：所有调用都包 try/catch —— 角标失败绝不能影响业务页面的任何功能，
 * 最坏情况就是「没有数字」，而不是白窗或崩溃。
 */
/* 捕获源选择：preload 暴露窄接口，页面在弹 picker 前先选好窗口/屏幕 */
ipcMain.handle('capture:list-sources', async () => {
  try { return { ok: true, sources: await listCaptureSources() }; }
  catch (e) { return { ok: false, error: String((e && e.message) || e) }; }
});
ipcMain.handle('capture:set-source', (_event, id, wantAudio) => {
  pickedSourceId = typeof id === 'string' && id ? id : null;
  pickedAudio = !!wantAudio;
  return { ok: true };
});

ipcMain.on('unread:set', (event, count) => {
  const n = Math.max(0, Math.min(9999, Math.floor(Number(count) || 0)));
  try {
    if (mainWindow && !mainWindow.isDestroyed()) {
      const img = n > 0 ? nativeImage.createFromBuffer(badgeImage(n)) : null;
      mainWindow.setOverlayIcon(img && !img.isEmpty() ? img : null, n > 0 ? n + ' 条未读消息' : '');
    }
  } catch (e) {
    console.warn('[classroom-desktop] 任务栏角标（overlay）设置失败：' + e.message);
  }
  try {
    app.setBadgeCount(n);       // macOS/Linux 生效；Windows 上是 no-op
  } catch (e) {
    /* Windows 下不支持，忽略 */
  }
});

function createWindow() {
  const w = CFG.window || {};
  mainWindow = new BrowserWindow({
    width: w.width || 1280,
    height: w.height || 800,
    minWidth: w.minWidth || 960,
    minHeight: w.minHeight || 640,
    title: CFG.appName || '云课堂',
    backgroundColor: '#f5f7fa',
    autoHideMenuBar: true,
    webPreferences: {
      // 纯前端静态包，不需要任何 Node 能力；三项全关是桌面壳的安全底线
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
      spellcheck: false,
      // 唯一的例外通道：只用于把未读消息数推到任务栏角标（见 preload.js）
      preload: path.join(__dirname, 'preload.js'),
    },
  });

  // 外链（回放、帮助页等）交系统浏览器，不在壳里开新窗口
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });

  mainWindow.loadURL('http://127.0.0.1:' + listenPort + '/' + (CFG.startPage || 'launch.html'));
  mainWindow.on('closed', () => { mainWindow = null; });

  if (process.env.CLASSROOM_DESKTOP_DEV === '1') {
    mainWindow.webContents.openDevTools({ mode: 'detach' });
  }
}

/* ══════════════════ 启动 ══════════════════ */
app.whenReady().then(async () => {
  // 摄像头 / 麦克风：Electron 默认不允许，必须显式放行，否则课堂无法开采集。
  // permission 传进来的是字符串（不是对象），这里直接按白名单判断。
  // display-capture 必须放行： Electron 的 getDisplayMedia 授权经
  // setDisplayMediaRequestHandler + permission handler 两道，少一个都会 reject。
  const ALLOW = ['media', 'mediaKeySystem', 'fullscreen', 'clipboard-read', 'clipboard-sanitized-write',
    'display-capture'];
  installDisplayMediaHandler();
  session.defaultSession.setPermissionRequestHandler((wc, permission, cb) => {
    cb(ALLOW.indexOf(permission) !== -1);
  });
  session.defaultSession.setPermissionCheckHandler((wc, permission) => {
    return ALLOW.indexOf(permission) !== -1;
  });

  try {
    const made = createAppServer({ wwwDir: resolveWww(), config: CFG });
    appServer = made.server;
    // 固定端口（冲突顺延），保证 origin 跨启动不变 → localStorage 保留登录态与课堂配置
    listenPort = await listenWithFallback(
      appServer, resolveBasePort(process.env, CFG), LISTEN_PORT_MAX_TRIES,
      (from, to) => console.warn('[classroom-desktop] 端口 ' + from + ' 被占用，顺延到 ' + to
        + '（换端口会重置本地存储，可能需要重新登录）')
    );
    console.log('[classroom-desktop] serving ' + made.wwwDir + ' on http://127.0.0.1:' + listenPort);
    createWindow();
  } catch (e) {
    dialog.showErrorBox('云课堂启动失败', String((e && e.message) || e));
    app.quit();
    return;
  }

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  if (appServer) { try { appServer.close(); } catch (e) { /* ignore */ } appServer = null; }
  if (process.platform !== 'darwin') app.quit();   // macOS 习惯：关窗不退出
});
