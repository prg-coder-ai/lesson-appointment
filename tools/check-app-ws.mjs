#!/usr/bin/env node
/**
 * 课堂 App · WebSocket 状态通道守卫（2026-11-30 新增）
 * ============================================================================
 * 为什么需要它：
 *   连接状态不来自 /api/v1，而来自 /ws/classrooms/{sid}/heartbeat →
 *   HeartbeatHandler → OnlineStateManager.refresh() → Redis 在线 key。
 *   三套 HTTP upstream 全部正确时，只要 WS 的 upgrade 路径没配，现象仍是
 *   「其它功能正常，只有连接状态不动」——2026-11-30 实测踩过。
 *
 *   这类退化完全静默：nginx -t 通过、HTTP 200、服务日志干净。
 *   现有 check:proxy 只守 dev-proxy 与 nginx 之间的 HTTP 分流一致性，
 *   不覆盖 App 侧的 env、WS 定义链、严格页回落语义，所以补这道守卫。
 *
 * 判据：
 *   A 定义链完整：environments.js → build.js → app-config.js → app-bridge.js → classroom-ws.js
 *   B dev-proxy 注册了 /ws/* 的 upgrade，且启动器默认带 classroomPort、缺配置会告警
 *   C 五份宿主机 nginx + 两份 docker 模板都有 /ws/classrooms/ 的 Upgrade 三件套
 *   D dev-proxy 的 APP_WWW_STRICT 与 nginx 严格页 location 一致（缺文件 404，不兜 frontend）
 *   E env 自洽：local 模式三套地址齐全；CLASSROOM_WS_ORIGIN 必须是 ws:// / wss://
 *
 * 用法：
 *   npm run check:app-ws
 *   SKIP_APP_WS=1 npm run check:app-ws     # 紧急跳过
 * 退出码：0 通过 / 1 有失败
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
let failed = 0;
const ok = (m) => console.log('  ✓ ' + m);
const bad = (m) => { failed++; console.log('  ✗ ' + m); };
const read = (rel) => {
  const p = path.join(ROOT, rel);
  return fs.existsSync(p) ? fs.readFileSync(p, 'utf8') : '';
};

if (process.env.SKIP_APP_WS === '1') {
  console.log('[app-ws] SKIP_APP_WS=1，跳过 WebSocket 状态通道守卫');
  process.exit(0);
}

console.log('\n课堂 App WebSocket 状态通道守卫\n' + '='.repeat(62));

/* ---- A 定义链 ---- */
console.log('\nA 配置定义链');
const CHAIN = [
  ['classroom-app/config/environments.js', /classroomWsOrigin:\s*process\.env\.CLASSROOM_WS_ORIGIN\s*\|\|\s*''/, 'env 注入点'],
  ['classroom-app/scripts/build.js', /classroomWsOrigin:\s*CONFIG\.classroomWsOrigin/, '写入 app-config.js'],
  ['classroom-app/scripts/build.js', /wsOrigin:\s*CONFIG\.classroomWsOrigin/, '同步 wsOrigin'],
  ['classroom-app/src/core/app-bridge.js', /global\.getClassroomWsBaseUrl\s*=\s*function/, '运行时覆盖函数'],
  ['frontend/js/public/classroom-ws.js', /getClassroomWsBaseUrl\(\)/, '消费端读取'],
  ['frontend/js/public/classroom-ws.js', /\/ws\/classrooms\//, '拼出 WS 路径'],
];
for (const [file, re, label] of CHAIN) {
  if (re.test(read(file))) ok(`${label}：${file}`);
  else bad(`${file} 缺少「${label}」——WS 地址可能在某一环丢失`);
}

/* ---- B dev-proxy ---- */
console.log('\nB 本地代理的 upgrade 与告警');
const proxy = read('doc-develop/90-tools/dev-proxy.js');
if (/server\.on\('upgrade'/.test(proxy) && /urlPath\.startsWith\('\/ws\/'\)/.test(proxy)) {
  ok('dev-proxy 注册 /ws/* upgrade');
} else {
  bad('dev-proxy 未注册 /ws/* upgrade —— 三条 WS 通道会被拒绝，在线状态不会更新');
}
if (/在线课堂\s*:\s*✗ 未启用/.test(proxy)) ok('未配置 classroomPort 时有明确告警');
else bad('未配置 classroomPort 时静默失效（2026-11-30 故障土壤）');

const local = read('doc-develop/90-tools/dev-frontend-local.js');
if (/CLASSROOM_PORT[\s\S]{0,120}'8092'/.test(local)) ok('dev-frontend-local.js 默认 classroomPort=8092');
else bad('dev-frontend-local.js 未默认启用课堂路由');

/* ---- C nginx 两侧 ---- */
console.log('\nC nginx WS 转发（5 份宿主机 + 2 份容器模板）');
const NGINX = [
  'deploy/nginx/booking.conf', 'deploy/nginx/booking-ip.conf',
  'deploy/nginx/booking-https.conf', 'deploy/nginx/booking-ip-https.conf',
  'deploy/nginx/booking-ip-dual.conf',
  'deploy/docker/frontend/nginx/default.conf.template',
  'deploy/docker/default.conf.template',
];
for (const f of NGINX) {
  const s = read(f);
  const miss = [];
  if (!/location\s+\^~\s+\/ws\/classrooms\//.test(s)) miss.push('/ws/classrooms/ location');
  if (!/proxy_set_header\s+Upgrade\s+\$http_upgrade/.test(s)) miss.push('Upgrade 头');
  if (!/proxy_set_header\s+Connection\s+"upgrade"/.test(s)) miss.push('Connection: upgrade');
  if (!/X-Forwarded-Proto/.test(s)) miss.push('X-Forwarded-Proto');
  if (miss.length) bad(`${f} 缺少 ${miss.join(' / ')}`);
  else ok(`${f} WS 三件套齐备`);
}

/* ---- D 严格页边界 ---- */
console.log('\nD 严格页边界（本地 dev-proxy 承接，生产 nginx 不承接）');
const STRICT = ['login.html', 'student.html', 'teacher.html', 'legal.html'];
if (!/APP_WWW_STRICT\s*=\s*new Set/.test(proxy)) bad('dev-proxy 缺少 APP_WWW_STRICT 定义');
else {
  const m = proxy.match(/APP_WWW_STRICT\s*=\s*new Set\(\[([^\]]*)\]\)/);
  const got = m ? m[1].match(/'[^']+'/g)?.map((x) => x.slice(1, -1)) : [];
  const missing = STRICT.filter((p) => !(got || []).includes(p));
  if (missing.length) bad(`dev-proxy 严格页漏项：${missing.join(', ')}`);
  else ok('dev-proxy 四页严格模式齐备（同源测试用 App 版）');
}
// 2026-11-30 回退：生产 nginx 不得承接这四页。
// 网页版访客从 / 经 index.html → /login.html，若被 App 版接管会丢掉注册/微信登录入口（FP-011）。
// App 版只由包内 www 与本地 dev-proxy 的同源入口提供。
for (const f of NGINX) {
  const s = read(f);
  if (/location\s+~\s+\^\/\(login\|student\|teacher\|legal\)\\\.html\$/.test(s)) {
    bad(`${f} 仍在 nginx 承接 login/student/teacher/legal —— 网页版会丢注册/微信登录入口`);
  }
}
ok('生产 nginx 不承接 App 严格页（网页版走 frontend 版）');

/* ---- E env 自洽 ---- */
console.log('\nE 构建期环境变量');
const api = process.env.API_ORIGIN || '';
const cls = process.env.CLASSROOM_API_ORIGIN || '';
const ws = process.env.CLASSROOM_WS_ORIGIN || '';
if (ws && !/^wss?:\/\//.test(ws)) bad(`CLASSROOM_WS_ORIGIN 必须是 ws:// 或 wss://，当前 ${ws}`);
if (api && !/^https?:\/\//.test(api)) bad(`API_ORIGIN 必须是 http(s)://，当前 ${api}`);
if (cls && !/^https?:\/\//.test(cls)) bad(`CLASSROOM_API_ORIGIN 必须是 http(s)://，当前 ${cls}`);
if ((process.env.APP_MODE || '').toLowerCase() === 'local') {
  if (!api || !cls || !ws) bad('APP_MODE=local 时 API_ORIGIN / CLASSROOM_API_ORIGIN / CLASSROOM_WS_ORIGIN 必须三套齐全');
  else ok('local 模式三套地址齐全');
} else if (!ws && !api && !cls) {
  ok('server 模式：三套地址留空，走同源代理（推荐）');
} else {
  ok('server 模式但显式覆盖了部分地址（允许，需自行保证同源/token 归属）');
}

console.log('\n' + '='.repeat(62));
if (failed) {
  console.log(`✗ ${failed} 项未通过 —— WS 状态通道可能静默失效\n`);
  process.exit(1);
}
console.log('✓ WS 状态通道定义链、代理、nginx 与 env 全部自洽\n');
process.exit(0);
