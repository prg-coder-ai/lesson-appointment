#!/usr/bin/env node
/**
 * 课堂 App WebSocket 状态通道守卫 —— 反向测试
 *
 * 守卫的价值全在「静默失效」上：HTTP 200、nginx -t 通过、服务日志干净，
 * 只有连接状态不动。所以必须证明真退化时它确实会红，合法形态不误报。
 *
 * 反向测试项：
 *   ① 基线通过
 *   ② dev-proxy 删掉 upgrade 注册 → 红（2026-11-30 故障原样）
 *   ③ nginx 删掉 Upgrade 头 → 红（容器/宿主机任一漏配）
 *   ④ environments.js 删掉 env 注入点 → 红（定义链断在第一环）
 *   ⑤ APP_WWW_STRICT 删掉 login.html → 红（回落会把 App 未部署伪装成未登录）
 *   ⑤b nginx 重新承接四页 → 红（2026-11-30 回退后新增：网页版会丢注册/微信登录）
 *   ⑥ APP_MODE=local 但只给 WS 地址 → 红（三套地址不齐）
 *   ⑦ SKIP_APP_WS=1 → 通过（紧急逃生口）
 *   ⑧ 还原后回到 exit 0，且四个被改文件逐字节还原
 *
 * ⚠️ 同进程 import 守卫并捕获 process.exit，不用 spawnSync（本机子进程 EBUSY 会假红）。
 * 运行：node tests/check_app_ws_guard.js
 */
'use strict';
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');

const ROOT = path.resolve(__dirname, '..');
const GUARD = path.join(ROOT, 'tools/check-app-ws.mjs');
const F = {
  proxy: path.join(ROOT, 'doc-develop/90-tools/dev-proxy.js'),
  nginx: path.join(ROOT, 'deploy/nginx/booking.conf'),
  env: path.join(ROOT, 'classroom-app/config/environments.js'),
};

const backup = new Map();
function save() {
  for (const p of Object.values(F)) backup.set(p, fs.readFileSync(p));
}
function restore() {
  for (const [p, b] of backup) fs.writeFileSync(p, b);
}
function mutate(p, from, to, label) {
  const s = fs.readFileSync(p, 'utf8');
  if (!s.includes(from)) throw new Error(`${label}: 未命中替换目标`);
  fs.writeFileSync(p, s.replace(from, to), 'utf8');
}

async function runGuard() {
  const origExit = process.exit;
  const origLog = console.log;
  const origErr = console.error;
  let code = null;
  const lines = [];
  console.log = (...a) => lines.push(a.join(' '));
  console.error = (...a) => lines.push(a.join(' '));
  process.exit = (c) => { code = c == null ? 0 : c; throw { __guardExit: true }; };
  try {
    await import(pathToFileURL(GUARD).href + '?t=' + Date.now() + Math.random());
  } catch (e) {
    if (!e || !e.__guardExit) {
      console.log = origLog; console.error = origErr; process.exit = origExit;
      throw e;
    }
  } finally {
    process.exit = origExit;
    console.log = origLog;
    console.error = origErr;
  }
  return { code, out: lines.join('\n') };
}

const results = [];
function record(name, got, want, out) {
  const pass = got === want;
  results.push({ name, pass, got, want, out });
  console.log((pass ? '  ✓ ' : '  ✗ ') + name + `  (exit ${got}, 期望 ${want})`);
  if (!pass) console.log('      ' + String(out).split('\n').slice(-8).join('\n      '));
}

(async () => {
  console.log('\nWebSocket 状态通道守卫 · 反向测试\n' + '='.repeat(62));
  save();
  try {
    record('① 基线通过', (await runGuard()).code, 0);

    mutate(F.proxy, "server.on('upgrade'", "server.__off__('upgrade'", 'upgrade 注册');
    let r = await runGuard();
    record('② dev-proxy 无 upgrade → 红', r.code, 1, r.out);
    restore();

    mutate(F.nginx, 'proxy_set_header Upgrade $http_upgrade;', 'proxy_set_header Upgrade   $http_connection;', 'nginx Upgrade 头');
    r = await runGuard();
    record('③ nginx 无 Upgrade 头 → 红', r.code, 1, r.out);
    restore();

    mutate(F.env, 'classroomWsOrigin: process.env.CLASSROOM_WS_ORIGIN', 'classroomWsOrigin: ENDPOINT_WS', 'env 注入点');
    r = await runGuard();
    record('④ 定义链断裂 → 红', r.code, 1, r.out);
    restore();

    mutate(F.proxy, "const APP_WWW_STRICT = new Set(['login.html'", "const APP_WWW_STRICT = new Set(['x.html'", '严格页 login');
    r = await runGuard();
    record('⑤ 严格页漏 login.html → 红', r.code, 1, r.out);
    restore();

    // 生产 nginx 不得重新承接这四页：网页版访客会看到 App 版登录页，丢掉注册入口
    mutate(F.nginx, '    location ^~ /js/classroom/ {',
      '    location ~ ^/(login|student|teacher|legal)\\.html$ {\n'
      + '        root /var/www/classroom-app;\n        try_files $uri =404;\n    }\n'
      + '    location ^~ /js/classroom/ {', 'nginx 严格页回归');
    r = await runGuard();
    record('⑤b nginx 重加严格页 → 红', r.code, 1, r.out);
    restore();

    const savedEnv = { APP_MODE: process.env.APP_MODE, WS: process.env.CLASSROOM_WS_ORIGIN,
      API: process.env.API_ORIGIN, CLS: process.env.CLASSROOM_API_ORIGIN };
    process.env.APP_MODE = 'local';
    process.env.CLASSROOM_WS_ORIGIN = 'wss://example.com';
    delete process.env.API_ORIGIN;
    delete process.env.CLASSROOM_API_ORIGIN;
    r = await runGuard();
    record('⑥ local 模式缺两套地址 → 红', r.code, 1, r.out);
    for (const [k, v] of [['APP_MODE', savedEnv.APP_MODE], ['CLASSROOM_WS_ORIGIN', savedEnv.WS],
      ['API_ORIGIN', savedEnv.API], ['CLASSROOM_API_ORIGIN', savedEnv.CLS]]) {
      if (v === undefined) delete process.env[k]; else process.env[k] = v;
    }

    const savedSkip = process.env.SKIP_APP_WS;
    process.env.SKIP_APP_WS = '1';
    r = await runGuard();
    record('⑦ SKIP_APP_WS=1 → 通过', r.code, 0, r.out);
    if (savedSkip === undefined) delete process.env.SKIP_APP_WS; else process.env.SKIP_APP_WS = savedSkip;

    r = await runGuard();
    record('⑧ 还原后基线通过', r.code, 0, r.out);

    const dirty = [...backup].filter(([p, b]) => !b.equals(fs.readFileSync(p))).map(([p]) => p);
    console.log('\n' + '='.repeat(62));
    if (dirty.length) {
      console.log('✗ 源码未逐字节还原：' + dirty.join(', '));
      process.exit(1);
    }
    console.log('✓ 源码逐字节还原');
    const bad = results.filter((x) => !x.pass);
    if (bad.length) {
      console.log(`✗ ${bad.length}/${results.length} 项未通过`);
      process.exit(1);
    }
    console.log(`✓ ${results.length}/${results.length} 项通过 —— 守卫真会红、合法形态不误报`);
    process.exit(0);
  } catch (e) {
    restore();
    console.error('测试异常：', e.message);
    process.exit(1);
  }
})();
