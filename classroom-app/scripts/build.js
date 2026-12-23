/**
 * 课堂独立 App · Web 产物构建脚本
 * ==================================================================
 * 流水线：
 *   1) sync.js        抽取课堂静态资源到 www/
 *   2) patch.js       �FRONTEND-PATCHES �active 补丁打到 www 副本（原前端不动�
 *   3) 渲染 app-config.js（三套地址 + 运行时配置）
 *   4) 复制适配层（app-bridge / app-entry-guard / role-router / app.css�
 *   5) 给页�<head> 注入脚本引用（幂等）
 *   6) 生成 capacitor.config.json（appId/appName/server.url�
 *   7) 收口�deploy/docker/classroom/www（与 deploy/docker/target 同一思路�
 *      产物只有一个落点，Dockerfile / 发布脚本 / 本地代理都从这里取）
 *
 * 用法：node classroom-app/scripts/build.js
 *       SKIP_DEPLOY_COLLECT=1 node classroom-app/scripts/build.js   # 只构建、不�deploy
 */
'use strict';

const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

const APP_DIR = path.resolve(__dirname, '..');
const WWW = path.join(APP_DIR, 'www');
const SRC = path.join(APP_DIR, 'src');
const CONFIG = require(path.join(APP_DIR, 'config', 'environments.js'));

function run(label, script, args) {
  console.log(label);
  execFileSync(process.execPath, [path.join(__dirname, script), ...(args || [])], { stdio: 'inherit' });
}

// ---- 1) 同步静态资�----
// SKIP_SYNC=1：www/ 已由外部同步好时跳过这一步�
// 沙箱�fs.rmSync(WWW) + 大批�copyFileSync 偶发被安全删除钩子中断，
// 允许跳过同步可以在不改动产物内容的前提下继续跑后面的补丁 / 配置 / 收口步骤�
if (!process.env.SKIP_SYNC) {
  run('[1/7] 同步前端资源...', 'sync.js');
} else {
  console.log('[1/7] 跳过同步（SKIP_SYNC=1），使用现有 www/');
}
if (!fs.existsSync(WWW)) {
  console.error('www/ 未生成，构建终止');
  process.exit(1);
}

// ---- 2) 应用前端补丁（只�www 副本�---
run('\n[2/7] 应用前端改动记录补丁...', 'patch.js');

// ---- 3) 生成 app-config.js ----
console.log('\n[3/7] 注入运行时配�..');
const tplPath = path.join(SRC, 'core', 'app-config.js');
let cfgTpl = fs.readFileSync(tplPath, 'utf8');
// local 模式前置校验：三套绝对地址缺一则终止，避免运行�API/WS 打到 capacitor://localhost
if (CONFIG.mode === 'local') {
  const missing = ['apiOrigin', 'classroomApiOrigin', 'classroomWsOrigin']
    .filter((k) => !CONFIG[k]);
  if (missing.length) {
    console.error('[local 模式] 缺少必需的环境变量：' + missing.join(', '));
    console.error('  请设�API_ORIGIN / CLASSROOM_API_ORIGIN / CLASSROOM_WS_ORIGIN 后重新构建�);
    console.error('  或改�server 模式（默认）。详�LOCAL-MODE.md�);
    process.exit(1);
  }
}
const runtimeConfig = {
  env: CONFIG.env,
  mode: CONFIG.mode || 'server',
  frontendOrigin: CONFIG.frontendOrigin || '',
  apiOrigin: CONFIG.apiOrigin || '',
  classroomApiOrigin: CONFIG.classroomApiOrigin || '',
  classroomWsOrigin: CONFIG.classroomWsOrigin || '',
  wsOrigin: CONFIG.classroomWsOrigin || '',
  classroomEmbed: CONFIG.classroomEmbed !== false,
  exitOnBack: CONFIG.exitOnBack !== false
};
const cfgJson = JSON.stringify(runtimeConfig, null, 2);
const cfgReplaced = cfgTpl.replace(/\/\* __APP_CONFIG__ \*\/[\s\S]*?\/\* __APP_CONFIG_END__ \*\//, cfgJson);
if (cfgReplaced === cfgTpl && !cfgTpl.includes('__APP_CONFIG_END__')) {
  console.error('app-config.js 占位符缺失，构建终止');
  process.exit(1);
}
fs.writeFileSync(path.join(WWW, 'app-config.js'), cfgReplaced, 'utf8');

// ---- 4) 复制适配层文�----
console.log('\n[4/7] 复制适配�..');
const copyMap = {
  'core/app-bridge.js': 'app-bridge.js',
  'core/app-entry-guard.js': 'app-entry-guard.js',
  'core/app-permissions.js': 'app-permissions.js',
  'core/app-capture-source.js': 'app-capture-source.js',
  'core/app-env.js': 'app-env.js',
  'core/app-unread.js': 'app-unread.js',
  'core/role-router.js': 'role-router.js',
  'core/verify.js': 'verify.js',
  'core/ops-lite.js': 'ops-lite.js',
  'styles/app.css': 'app.css'
};
Object.entries(copyMap).forEach(([from, to]) => {
  const src = path.join(SRC, from);
  if (!fs.existsSync(src)) {
    console.error('适配层文件缺�', src);
    process.exit(1);
  }
  fs.copyFileSync(src, path.join(WWW, to));
  console.log('  ' + to);
});

// ---- 5) 注入页面 ----
console.log('\n[5/7] 注入桥接�HTML...');
const MARKER = '<!-- classroom-app-injected -->';
const INJECT = MARKER + '\n'
  + '  <link rel="stylesheet" href="app.css">\n'
  + '  <script src="app-config.js"></script>\n'
  + '  <script src="app-bridge.js"></script>\n'
  + '  <script src="app-env.js"></script>\n'
  + '  <script src="app-unread.js"></script>\n'
  + '  <script src="role-router.js"></script>\n';

// 启动页用新工程自己的版本；课堂页�app-entry-guard �patch.js 单独注入�
const PAGES = ['login.html', 'student.html', 'teacher.html', 'classroom.html', 'classroom-prep.html'];

// 启动�+ 统一入口页覆盖（新工程自有页面，不参与注入，避免重复引用�
const OWN_PAGES = ['index.html', 'my-classroom.html', 'verify.html', 'ops.html',
  // 历史角色首页兜底：原前端多处跳转 admin.html / platform_admin.html�
  // 独立站没有这两个重后台页面，用自有重定向页统一落到 ops.html / teacher.html�
  'admin.html', 'platform_admin.html'];
OWN_PAGES.forEach((page) => {
  const src = path.join(SRC, 'pages', page);
  if (fs.existsSync(src)) {
    fs.copyFileSync(src, path.join(WWW, page));
    console.log(`  ${page}: 使用课堂 App 自有页面（已覆盖）`);
  }
});

PAGES.forEach((page) => {
  const p = path.join(WWW, page);
  if (!fs.existsSync(p)) { console.warn('  [跳过] 页面不存�', page); return; }
  let html = fs.readFileSync(p, 'utf8');
  if (html.indexOf(MARKER) >= 0) { console.log('  ' + page + ': 已注入，跳过'); return; }
  if (html.indexOf('</head>') < 0) { console.warn('  [跳过] 未找�</head>:', page); return; }
  html = html.replace('</head>', '  ' + INJECT + '  </head>');
  fs.writeFileSync(p, html, 'utf8');
  console.log('  ' + page + ': 已注�);
});

// ---- 6) 生成 capacitor.config.json ----
console.log('\n[6/7] 生成 Capacitor 配置...');
const capConfig = {
  appId: CONFIG.appId,
  appName: CONFIG.appName,
  webDir: CONFIG.webDir,
  ...(CONFIG.frontendOrigin ? {
    server: {
      url: CONFIG.frontendOrigin,
      androidScheme: 'https',
      // 源站�http（内网调试）时必须显式声明，否则 Android 9+ 拦明文流量，
      // 表现�WebView 白屏/网络错误，且日志里看不出原因�
      ...(/^http:\/\//i.test(CONFIG.frontendOrigin) ? { cleartext: true } : {})
    }
  } : {}),
  android: {
    allowMixedContent: false,
    webContentsDebuggingEnabled: CONFIG.webviewDebugging
  },
  ios: {
    contentInset: 'always',
    webContentsDebuggingEnabled: CONFIG.webviewDebugging
  },
  plugins: {
    Browser: { toolbarColor: '#1f6feb' },
    App: {}
  }
};
fs.writeFileSync(
  path.join(APP_DIR, 'capacitor.config.json'),
  JSON.stringify(capConfig, null, 2) + '\n',
  'utf8'
);

console.log('\n构建完成�);
console.log('  运行模式:', CONFIG.mode === 'local'
  ? 'local（本�www + 绝对 API/WS 基址�
  : 'server（加�' + CONFIG.frontendOrigin + '�);
console.log('  产物目录:', WWW);
console.log('\n后端地址三套（server 模式留空走同源代理）�);
console.log('  �apiOrigin         =', CONFIG.apiOrigin || '(同源)');
console.log('  �classroomApiOrigin =', CONFIG.classroomApiOrigin || '(同源)');
console.log('  �classroomWsOrigin  =', CONFIG.classroomWsOrigin || '(同源)');

// ---- 7) 收口�deploy/docker/classroom/www ----
// 与后�jar 统一�deploy/docker/target 同理：一处产物、多处消费，
// 避免「镜�发布脚本取到另一份旧 www」这类假故障�
console.log('\n[7/7] 收口产物�deploy/docker/classroom ...');
require('./collect-deploy').collectWww();
