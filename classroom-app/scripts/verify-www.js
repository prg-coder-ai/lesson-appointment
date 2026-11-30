#!/usr/bin/env node
/**
 * 课堂 App · www 产物完整性自检（纯本地，不联网、不需要后端）
 * ==================================================================
 * 解决什么问题：build 跑完只打印一句「构建完成」，看不出产物到底齐不齐。
 * 88 这个数字是「当前」文件数，会随源码增减而变化 —— 所以不能把 88 写死，
 * 真正的判据是「和 MANIFEST 清单自洽 + 关键文件齐 + 页面引用全部落地 +
 * deploy 副本逐字节一致」。
 *
 * 五组判据：
 *   A 文件总数与 MANIFEST.fileCount 一致（清单没落伍）
 *   B 关键文件全在（自有页面 / 适配层 / 课堂页 / 注入标记）
 *   C 页面里引用的本地资源 100% 落地（缺 js 是历史上最常见的坑）
 *   D deploy/docker/classroom/www 与 classroom-app/www 内容完全一致
 *   E MANIFEST.builtAt 不早于 www 内最新文件 mtime（防止「清单是旧的、产物是新的」）
 *
 * 用法：
 *   node classroom-app/scripts/verify-www.js
 *   npm run verify:www          # 等价
 *   WANT_COUNT=88 node ...      # 额外断言精确文件数（CI 想卡死数量时用）
 *
 * 退出码：0 全过 / 1 有失败
 */
'use strict';

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const APP_DIR = path.resolve(__dirname, '..');
const ROOT = path.resolve(APP_DIR, '..');
const WWW = path.join(APP_DIR, 'www');
const DEPLOY_WWW = path.join(ROOT, 'deploy/docker/classroom/www');
const MANIFEST = path.join(ROOT, 'deploy/docker/classroom/MANIFEST.json');

const fails = [];
const fail = (m) => { fails.push(m); console.log('  ✗ ' + m); };
const ok = (m) => console.log('  ✓ ' + m);

/* ---------------- 工具 ---------------- */
function listFiles(dir) {
  const out = [];
  (function walk(abs, rel) {
    for (const e of fs.readdirSync(abs, { withFileTypes: true })) {
      const a = path.join(abs, e.name);
      const r = rel ? rel + '/' + e.name : e.name;
      if (e.isDirectory()) walk(a, r);
      else if (e.isFile()) out.push(r);
    }
  })(dir, '');
  return out.sort();
}
const md5 = (p) => crypto.createHash('md5').update(fs.readFileSync(p)).digest('hex');

/* ---------------- A：总数与清单一 ---------------- */
console.log('\n课堂 App www 产物完整性自检');
console.log('='.repeat(64));

if (!fs.existsSync(WWW)) {
  console.error(`  ✗ www 未生成：${WWW} 不存在\n    先跑：node classroom-app/scripts/build.js\n`);
  process.exit(1);
}
if (!fs.existsSync(MANIFEST)) {
  console.error(`  ✗ 缺 MANIFEST.json：${MANIFEST}\n    说明第 7 步收口没执行（或被 SKIP_DEPLOY_COLLECT=1 跳过）\n`);
  process.exit(1);
}

const manifest = JSON.parse(fs.readFileSync(MANIFEST, 'utf8'));
const files = listFiles(WWW);
const want = manifest.www && manifest.www.fileCount;

console.log('\nA 文件总数与 MANIFEST 自洽');
console.log(`  www 实际 ${files.length} 个文件 / 清单记录 ${want} 个`);
if (want !== files.length) {
  fail(`数量不一致：实际 ${files.length}，清单 ${want} —— 收口没跑或中途中断`);
} else {
  ok('数量一致');
}
const expectCount = process.env.WANT_COUNT ? Number(process.env.WANT_COUNT) : 0;
if (expectCount) {
  if (files.length === expectCount) ok(`符合 WANT_COUNT=${expectCount}`);
  else fail(`期望 ${expectCount} 个，实际 ${files.length} 个`);
}

/* ---------------- B：关键文件 ---------------- */
const OWN_PAGES = ['index.html', 'launch.html', 'my-classroom.html', 'verify.html', 'ops.html'];
const ADAPTERS = [
  'app-config.js', 'app-bridge.js', 'app-env.js', 'app-entry-guard.js',
  'app-permissions.js', 'app-unread.js', 'role-router.js', 'app.css',
];
const CLASSROOM = [
  'classroom.html', 'classroom-prep.html',
  'css/classroom.css',
  'js/classroom/classroom-main.js',
  'js/classroom/classroom-rtc.js',
];
const INJECTED = ['login.html', 'student.html', 'teacher.html', 'classroom.html', 'classroom-prep.html'];
const MARKER = '<!-- classroom-app-injected -->';

console.log('\nB 关键文件与注入标记');
let missing = 0;
for (const f of [...OWN_PAGES, ...ADAPTERS, ...CLASSROOM]) {
  if (fs.existsSync(path.join(WWW, f))) continue;
  fail(`缺 ${f}`); missing++;
}
if (!missing) ok(`自有页面 ${OWN_PAGES.length} + 适配层 ${ADAPTERS.length} + 课堂页 ${CLASSROOM.length} 全部在位`);

let badInject = 0;
for (const p of INJECTED) {
  const abs = path.join(WWW, p);
  if (!fs.existsSync(abs)) { fail(`缺页面 ${p}`); badInject++; continue; }
  if (fs.readFileSync(abs, 'utf8').indexOf(MARKER) < 0) {
    fail(`${p} 缺注入标记（第 5 步没跑到，桥接脚本不会加载）`); badInject++;
  }
}
if (!badInject) ok(`${INJECTED.length} 个页面注入标记齐全`);

/* ---------------- C：页面引用全部落地 ---------------- */
// 「文件数量齐」不等于「依赖齐」：页面里引用的 js/css 少一个，功能就静默半残。
// 分两类处理 ——
//   真缺：frontend 源码里有这个文件、但没同步进 www  → 收口/白名单漏了，必须失败
//   历史死链：frontend 自己也没有这个文件            → 老页面遗留，不是本次构建的问题，只提示
console.log('\nC 页面引用的本地资源全部落地');
const PAGES = files.filter((f) => f.endsWith('.html'));
let refTotal = 0;
const fileSet = new Set(files);
const refMiss = new Map(); // 缺失路径 -> 引用它的页面集合
for (const pg of PAGES) {
  const src = fs.readFileSync(path.join(WWW, pg), 'utf8');
  const re = /(?:src|href)="([^"]+)"/g;
  let m;
  while ((m = re.exec(src)) !== null) {
    const raw = m[1].trim();
    if (!raw || raw.startsWith('#')) continue;
    // 外链 / 协议 / data: 一律跳过
    if (/^(?:[a-z][a-z0-9+.-]*:)?\/\//i.test(raw) || /^[a-z][a-z0-9+.-]*:/i.test(raw)) continue;
    let clean = raw.replace(/^\.\//, '').replace(/^\/+/, '').split('?')[0].split('#')[0];
    // JS 拼接模板碎片（含空格/引号/加号）不是路径
    if (!clean || !/^[A-Za-z0-9_\-./%~]+$/.test(clean)) continue;
    refTotal++;
    if (fileSet.has(clean)) continue;
    if (!refMiss.has(clean)) refMiss.set(clean, new Set());
    refMiss.get(clean).add(pg);
  }
}
const FE = path.join(ROOT, 'frontend');
let refBad = 0;
const deadRefs = [];
for (const [f, pgs] of [...refMiss].sort()) {
  const inFrontend = fs.existsSync(path.join(FE, f));
  const who = [...pgs].join('、');
  if (inFrontend) { fail(`${f} 未同步进 www（${who} 引用，frontend 源文件存在）`); refBad++; }
  else deadRefs.push(`${f}（${who}）`);
}
if (!refBad) ok(`${PAGES.length} 个页面共 ${refTotal} 个本地引用全部落地`);
else console.log(`  （共 ${refTotal} 个引用，${refBad} 项真缺）`);
if (deadRefs.length) {
  console.log(`  ⚠ ${deadRefs.length} 项历史死链（frontend 侧同样没有，非本次构建引入，不计失败）：`);
  deadRefs.forEach((d) => console.log(`      ${d}`));
}

/* ---------------- D：deploy 副本一致 ---------------- */
console.log('\nD deploy 副本与源 www 逐字节一致');
if (!fs.existsSync(DEPLOY_WWW)) {
  fail('deploy/docker/classroom/www 不存在 —— 收口未执行');
} else {
  const depFiles = listFiles(DEPLOY_WWW);
  const diffList = [];
  if (depFiles.length !== files.length) diffList.push(`文件数不同（源 ${files.length} / 副本 ${depFiles.length}）`);
  const depSet = new Set(depFiles);
  const onlySrc = files.filter((f) => !depSet.has(f));
  const onlyDep = depFiles.filter((f) => !fileSet.has(f));
  if (onlySrc.length) diffList.push(`副本缺 ${onlySrc.length} 个：${onlySrc.slice(0, 5).join(', ')}${onlySrc.length > 5 ? ' …' : ''}`);
  if (onlyDep.length) diffList.push(`副本多 ${onlyDep.length} 个（prune 没清）：${onlyDep.slice(0, 5).join(', ')}${onlyDep.length > 5 ? ' …' : ''}`);
  if (!diffList.length) {
    let changed = 0;
    for (const f of files) {
      if (md5(path.join(WWW, f)) !== md5(path.join(DEPLOY_WWW, f))) { changed++; if (changed <= 5) diffList.push(`${f} 内容不同`); }
    }
    if (changed > 5) diffList.push(`…共 ${changed} 个文件内容不同`);
  }
  if (diffList.length) diffList.forEach(fail);
  else ok(`${files.length} 个文件逐字节一致`);
}

/* ---------------- E：清单新鲜度 ---------------- */
console.log('\nE MANIFEST 新鲜度');
const builtAt = Date.parse(manifest.www && manifest.www.builtAt);
if (!builtAt) {
  fail('MANIFEST.www.builtAt 缺失或不可解析');
} else {
  let newest = 0;
  let newestFile = '';
  for (const f of files) {
    const t = fs.statSync(path.join(WWW, f)).mtimeMs;
    if (t > newest) { newest = t; newestFile = f; }
  }
  // 允许 5 分钟时钟/写入抖动：清单必须不早于产物
  if (builtAt + 5 * 60 * 1000 < newest) {
    fail(`清单 builtAt=${new Date(builtAt).toISOString()} 早于最新产物 ${newestFile}（${new Date(newest).toISOString()}）—— 清单没更新`);
  } else {
    ok(`builtAt=${new Date(builtAt).toLocaleString('zh-CN', { hour12: false })}，晚于全部产物`);
  }
  console.log(`  模式 ${manifest.www.mode || '?'} / 环境 ${manifest.www.env || '?'} / 源站 ${manifest.www.frontendOrigin || '(同源)'}`);
  console.log(`  体积 ${(manifest.www.bytes / 1024 / 1024).toFixed(2)} MB`);
}

/* ---------------- 汇总 ---------------- */
console.log('\n' + '='.repeat(64));
if (!fails.length) {
  console.log(`✓ 全部通过：${files.length} 个文件齐全，${PAGES.length} 个页面引用全部落地，deploy 副本一致`);
  console.log('  运行时验证（需 8080 代理在跑）：npm run --prefix .. run check:app-www');
  console.log('  或在本目录：node ../doc-develop/90-tools/check-app-www.js\n');
  process.exit(0);
}
console.log(`✗ ${fails.length} 项未通过\n`);
process.exit(1);
