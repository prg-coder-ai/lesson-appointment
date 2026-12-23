/**
 * classroom-app · 构建产物收口（统一落点 deploy/docker/classroom/）
 * ==================================================================
 * 为什么要有这个文件
 *   与后端 jar 的问题同源：同一套产物散在多处时，Dockerfile / 发布脚本 /
 *   本地代理各取一份，极易跑到不同版本（2026-11-30 就因为 deploy\jars 里是
 *   旧包，新端点一直 403）。所以课堂 App 的产物也只认一个落点：
 *
 *     deploy/docker/classroom/
 *     ├── www/            ← Web/壳产物（scripts/build.js 产出）
 *     ├── apk/            ← 原生 App 产物（scripts/build-native.cjs android 产出）
 *     └── MANIFEST.json   ← 产物清单：来源、构建时间、文件数、字节数
 *
 * 用法（一般由构建脚本自动调用，不手工跑）
 *   const { collectWww, collectApk } = require('./collect-deploy');
 *   collectWww();                       // build.js 第 7 步
 *   collectApk({ variant: 'debug' });   // build-native.cjs android 收尾
 *
 * 环境变量
 *   SKIP_DEPLOY_COLLECT=1   跳过收口（只想验证 www、不碰 deploy 时用）
 *
 * 设计取舍
 *   · 增量镜像而不是「删了重建」：只覆盖内容有变化的文件、只删源里已不存在的
 *     残留，避免每次都触发大批量删除（沙箱/杀软都会拦），也更快。
 *   · 拷贝失败**不静默**：文件被占用（比如本地代理正以 --app-www 指向本目录）
 *     时打印可执行的处置建议，并把进程退出码置 1 —— 旧产物冒充新产物是最贵的坑。
 */
'use strict';

const fs = require('fs');
const path = require('path');

const APP_DIR = path.resolve(__dirname, '..');
const WWW = path.join(APP_DIR, 'www');
const ANDROID_APK_ROOT = path.join(APP_DIR, 'android', 'app', 'build', 'outputs', 'apk');
const DEPLOY_DIR = path.resolve(APP_DIR, '..', 'deploy', 'docker', 'classroom');
const DEPLOY_WWW = path.join(DEPLOY_DIR, 'www');
const DEPLOY_APK = path.join(DEPLOY_DIR, 'apk');
const MANIFEST = path.join(DEPLOY_DIR, 'MANIFEST.json');

const SKIP = String(process.env.SKIP_DEPLOY_COLLECT || '').trim() === '1';

/* ── 小工具 ───────────────────────────────────────────── */

function human(bytes) {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1048576) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / 1048576).toFixed(1) + ' MB';
}

/** 递归列出目录下所有文件的相对路径（POSIX 分隔符，便于跨平台比较） */
function listFiles(root) {
  const out = [];
  (function walk(dir, rel) {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const abs = path.join(dir, entry.name);
      const r = rel ? rel + '/' + entry.name : entry.name;
      if (entry.isDirectory()) walk(abs, r);
      else if (entry.isFile()) out.push(r);
    }
  })(root, '');
  return out;
}

/** 同一文件判定：大小相同且 mtime 差 < 2s（FAT/网络盘的时间精度就这个量级） */
function sameFile(a, b) {
  try {
    const sa = fs.statSync(a);
    const sb = fs.statSync(b);
    return sa.size === sb.size && Math.abs(sa.mtimeMs - sb.mtimeMs) < 2000;
  } catch (e) {
    return false;
  }
}

/**
 * 把 src 镜像到 dest：覆盖有变化的、删除源里不存在的残留。
 * @returns {{copied:number, kept:number, removed:number, errors:string[], bytes:number}}
 */
function mirrorDir(src, dest) {
  const stat = { copied: 0, kept: 0, removed: 0, errors: [], bytes: 0 };
  if (!fs.existsSync(src)) {
    stat.errors.push('源目录不存在：' + src);
    return stat;
  }
  fs.mkdirSync(dest, { recursive: true });

  const srcFiles = listFiles(src);
  const keep = new Set(srcFiles);

  for (const rel of srcFiles) {
    const from = path.join(src, rel);
    const to = path.join(dest, rel);
    fs.mkdirSync(path.dirname(to), { recursive: true });
    stat.bytes += fs.statSync(from).size;
    if (sameFile(from, to)) {
      stat.kept++;
      continue;
    }
    try {
      fs.copyFileSync(from, to);
      stat.copied++;
    } catch (e) {
      stat.errors.push(rel + ' → ' + e.code + ' ' + e.message);
    }
  }

  // 清理残留：源里已删除的文件不能留在落点（否则镜像里会带上废弃页面/脚本）
  (function prune(dir, rel) {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const abs = path.join(dir, entry.name);
      const r = rel ? rel + '/' + entry.name : entry.name;
      if (entry.isDirectory()) {
        prune(abs, r);
        // 空目录一并清掉（prune 后可能变空）
        if (fs.readdirSync(abs).length === 0) fs.rmdirSync(abs);
      } else if (entry.isFile() && !keep.has(r)) {
        try {
          fs.rmSync(abs, { force: true });
          stat.removed++;
        } catch (e) {
          stat.errors.push('(残留) ' + r + ' → ' + e.code);
        }
      }
    }
  })(dest, '');

  return stat;
}

function readJsonSafe(p) {
  try {
    return JSON.parse(fs.readFileSync(p, 'utf8'));
  } catch (e) {
    return null;
  }
}

/** 运行时配置（mode/env）—— 记录进清单，避免"这份 www 是 local 还是 server 模式"说不清 */
function runtimeMode() {
  try {
    const cfg = require(path.join(APP_DIR, 'config', 'environments.js'));
    return { mode: cfg.mode || 'server', env: cfg.env || '', frontendOrigin: cfg.frontendOrigin || '' };
  } catch (e) {
    return { mode: 'unknown', env: '', frontendOrigin: '' };
  }
}

function writeManifest(patch) {
  const cur = readJsonSafe(MANIFEST) || {};
  const next = Object.assign(cur, patch, { updatedAt: new Date().toISOString() });
  fs.mkdirSync(DEPLOY_DIR, { recursive: true });
  fs.writeFileSync(MANIFEST, JSON.stringify(next, null, 2) + '\n', 'utf8');
}

function report(label, stat, target) {
  console.log('  ' + label + ' → ' + target);
  console.log('    copied ' + stat.copied + ' / kept ' + stat.kept + ' / removed ' + stat.removed
    + '  (' + human(stat.bytes) + ')');
  if (stat.errors.length) {
    console.error('\n  ⚠ 收口有 ' + stat.errors.length + ' 个文件失败：');
    stat.errors.slice(0, 8).forEach((e) => console.error('    · ' + e));
    if (stat.errors.length > 8) console.error('    · ...（其余 ' + (stat.errors.length - 8) + ' 条略）');
    console.error('    多半是落点正被占用（本地代理 --app-www 指到了该目录 / 杀软扫描 / 资源管理器打开着）。');
    console.error('    处置：停掉占用进程后重跑；临时绕过用 SKIP_DEPLOY_COLLECT=1。');
    console.error('    ★ 落点是旧产物时，Dockerfile / 发布脚本会静默打包旧版本 —— 所以本次按失败处理。');
    process.exitCode = 1;
  }
}

/* ── 对外：Web/壳产物 ─────────────────────────────────── */

function collectWww() {
  if (SKIP) { console.log('\n[collect] SKIP_DEPLOY_COLLECT=1，跳过 deploy 收口'); return null; }
  console.log('\n[collect] 收口 Web 产物 → deploy/docker/classroom/www');
  if (!fs.existsSync(WWW)) {
    console.error('  ✗ www 不存在，先跑 node scripts/build.js');
    process.exitCode = 1;
    return null;
  }
  const stat = mirrorDir(WWW, DEPLOY_WWW);
  report('www', stat, DEPLOY_WWW);
  if (!stat.errors.length) {
    writeManifest({
      www: Object.assign({
        source: path.relative(APP_DIR, WWW).replace(/\\/g, '/'),
        fileCount: fs.existsSync(DEPLOY_WWW) ? listFiles(DEPLOY_WWW).length : 0,
        bytes: stat.bytes,
        builtAt: new Date().toISOString()
      }, runtimeMode())
    });
  }
  return stat;
}

/* ── 对外：原生 App 产物 ──────────────────────────────── */

/**
 * 收集 APK。build-native.cjs 构建完成后调用。
 * @param {{variant?:'debug'|'release'}} [opts]
 */
function collectApk(opts) {
  if (SKIP) { console.log('\n[collect] SKIP_DEPLOY_COLLECT=1，跳过 deploy 收口'); return null; }
  const variant = (opts && opts.variant) || 'debug';
  const srcDir = path.join(ANDROID_APK_ROOT, variant);
  console.log('\n[collect] 收口 App 产物 → deploy/docker/classroom/apk');
  if (!fs.existsSync(srcDir)) {
    console.error('  ✗ 找不到 ' + srcDir + '，先跑 node scripts/build-native.cjs android');
    process.exitCode = 1;
    return null;
  }

  const apks = fs.readdirSync(srcDir).filter((f) => f.toLowerCase().endsWith('.apk'));
  if (!apks.length) {
    console.error('  ✗ ' + srcDir + ' 下没有 .apk');
    process.exitCode = 1;
    return null;
  }

  fs.mkdirSync(DEPLOY_APK, { recursive: true });
  const files = [];
  const errors = [];
  for (const name of apks) {
    const from = path.join(srcDir, name);
    const to = path.join(DEPLOY_APK, name);
    try {
      fs.copyFileSync(from, to);
      const st = fs.statSync(to);
      files.push({
        name,
        bytes: st.size,
        variant,
        builtAt: new Date(st.mtimeMs).toISOString(),
        source: path.relative(APP_DIR, from).replace(/\\/g, '/')
      });
      console.log('  ' + name + '  (' + human(st.size) + ')  →  ' + to);
    } catch (e) {
      errors.push(name + ' → ' + e.code + ' ' + e.message);
    }
  }

  // 同一变体的旧包（名字变了、或 release 覆盖 debug）不留在落点
  for (const f of fs.readdirSync(DEPLOY_APK)) {
    if (!f.toLowerCase().endsWith('.apk')) continue;
    if (!apks.includes(f)) {
      try {
        fs.rmSync(path.join(DEPLOY_APK, f), { force: true });
        console.log('  移除旧包 ' + f);
      } catch (e) { /* 被占用就留着，下次再说 */ }
    }
  }

  if (errors.length) {
    console.error('\n  ⚠ APK 收口失败：');
    errors.forEach((e) => console.error('    · ' + e));
    process.exitCode = 1;
    return null;
  }

  writeManifest({ android: { variant, files } });
  return { files };
}

module.exports = {
  DEPLOY_DIR,
  DEPLOY_WWW,
  DEPLOY_APK,
  MANIFEST,
  collectWww,
  collectApk
};

/* ── 直接运行时的极简 CLI（只想重新收口、不想重建时用）──────
 *   node scripts/collect-deploy.js            # www + apk(debug)，缺哪个报哪个
 *   node scripts/collect-deploy.js www        # 只收 www
 *   node scripts/collect-deploy.js apk        # 只收 apk
 *   node scripts/collect-deploy.js apk --release
 */
if (require.main === module) {
  const argv = process.argv.slice(2);
  const what = (argv[0] || 'all').toLowerCase();
  const release = argv.includes('--release');
  if (what === 'all' || what === 'www') collectWww();
  if (what === 'all' || what === 'apk') collectApk({ variant: release ? 'release' : 'debug' });
  if (!['all', 'www', 'apk'].includes(what)) {
    console.error('用法：node scripts/collect-deploy.js [all|www|apk] [--release]');
    process.exitCode = 1;
  }
}
