#!/usr/bin/env node
/**
 * 前端开发代理 —— 连接【本地 API】
 *
 * 拓扑（全本地，密钥域一致，可正常联调）：
 *   浏览器 -> http://localhost:8080（本代理）
 *              ├─ /api/v1/{message,sse,users/}                    -> 127.0.0.1:8090  本地 message-service
 *              ├─ /api/v1/{classrooms,uploads,files,recordings,    -> 127.0.0.1:8092  本地 classroom-service
 *              │          attendance,rtc,admin/{monitor,...}}
 *              ├─ /ws/classrooms/*（WebSocket 升级）                -> 127.0.0.1:8092  本地 classroom-service
 *              └─ 其余 /api/v1/*                                   -> 127.0.0.1:8081  本地 booking_api
 *
 * 课堂服务未启动也能用（只是课堂页报错），不影响其他页面。
 *
 * 前提：本机已启动两个后端（密钥同为源码 application.properties 里的 jwt.secret）：
 *   java -jar api/target/booking-api-*.jar                     --server.port=8081
 *   java -jar api/message-service/target/message-service-*.jar  --server.port=8090
 *         ^ jar 名带版本号且会变，这里一律用通配（壳会展开成真实文件）
 *         ^ 必须显式带 --server.port=8090：沙箱环境变量 SERVER__PORT 会被 Spring Boot
 *           宽松绑定映射成 server.port，覆盖 jar 内配置，导致绑到别的端口。
 *
 * 用法：
 *   node dev-frontend-local.js
 * 环境变量（均可覆盖）：
 *   FRONTEND_ROOT  静态根目录，默认 ../../frontend（源码）；设 DIST=1 则指向 ../../frontend/dist
 *   DEV_PORT       本地监听端口，默认 8080（须与前端 FRONTEND_ORIGIN 默认端口一致）
 *   API_HOST       默认 127.0.0.1
 *   BOOKING_PORT   默认 8081
 *   MSG_HOST       默认 127.0.0.1
 *   MSG_PORT       默认 8090
 *   CLASSROOM_PORT 默认 8092；设为 0 可关闭课堂路由（只联调预约/消息时用）
 *   DEV_TLS        默认 HTTPS（用 certs/dev.crt|dev.key）；设 0 才退回 HTTP。
 *                  ★ 默认 HTTPS 是因为局域网另一台电脑要用摄像头/麦克风：浏览器只在安全上下文
 *                    （https 或 localhost）里放行 getUserMedia，http://192.168.x.x 会被直接禁掉。
 *                  给 tests/ 里硬编码 http://localhost:8080 的脚本用：DEV_TLS=0。
 *                  缺证书时启动直接报错并打印生成命令（不静默退回 http）。
 *   APP_WWW        课堂 App 产物目录，默认 ../../classroom-app/www（**默认启用**）。
 *                  别名：--app-www[=路径]。设 0 / off 关闭，退回 frontend 原生页。
 *                  /launch.html 是 web 侧「进入课堂」的唯一落地页，只在 www 里，
 *                  关掉后所有入口 404 —— 除对照验证外不要关。
 *   NO_PROBE=1     跳过启动前连通性检查
 */
'use strict';
const path = require('path');
const { startProxy } = require('./dev-proxy');

const DIST = process.env.DIST === '1';
const ROOT = path.resolve(
  __dirname,
  process.env.FRONTEND_ROOT || (DIST ? '../../frontend/dist' : '../../frontend')
);

/**
 * 课堂 App 产物目录（同源同根部署的本地模拟）
 *
 * ★ 这里刻意**不解析** APP_WWW —— 统一由 dev-proxy.js 的 resolveAppWww 决定，
 *   默认 classroom-app/www，APP_WWW=0|off 关闭。
 *
 *   为什么不在这写：仓库有 3 个 startProxy 调用方（local / local-src / remote），
 *   默认值写三份必然漂移。2026-11-26 就吃过这个亏 —— 第一次只改了本文件的
 *   一份，而实际启动的是另一个脚本，现象是"代码改了、重启了、还是 404"。
 *   现在默认值只在引擎里写一次，三个入口自动一致。
 *
 * 为什么默认必须开：frontend 侧所有「进入课堂」入口都收敛到
 *   ClassroomLink.open({ target:'entry' })，产出相对地址 ./launch.html?scheduleId=…，
 *   而 launch.html 只存在于 classroom-app/www。不接管 → 四个入口同时 404。
 */
const LISTEN_PORT = parseInt(process.env.DEV_PORT || '8080', 10);
const API_HOST = process.env.API_HOST || '127.0.0.1';
const BOOKING_PORT = parseInt(process.env.BOOKING_PORT || '8081', 10);
const MSG_HOST = process.env.MSG_HOST || '127.0.0.1';
const MSG_PORT = parseInt(process.env.MSG_PORT || '8090', 10);
const CLASSROOM_PORT = parseInt(process.env.CLASSROOM_PORT || '8092', 10);
// 智能客服 Agent（Java 版 8093）：0 显式关闭 /agent/ 路由
const AGENT_PORT = parseInt(process.env.AGENT_PORT || '8093', 10);
// 2026-11-16 起默认走 HTTPS（局域网 RTC 的 getUserMedia 只在安全上下文放行）。
// 逃生口：DEV_TLS=0（或 false）退回 HTTP —— 供 tests/ 里硬编码 http://localhost:8080 的脚本用。
const DEV_TLS = process.env.DEV_TLS !== '0' && process.env.DEV_TLS !== 'false';

startProxy({
  label: '本地 API（booking :8081 + message-service :8090 + classroom :8092）',
  root: ROOT,
  listenPort: LISTEN_PORT,
  apiHost: API_HOST,
  bookingPort: BOOKING_PORT,
  msgHost: MSG_HOST,
  msgPort: MSG_PORT,
  // 0 表示显式关闭课堂路由（不传 classroomPort 时引擎行为与改造前一致）
  classroomPort: CLASSROOM_PORT > 0 ? CLASSROOM_PORT : undefined,
  // 0 表示显式关闭 Agent 路由（默认 8093，与 nginx location ^~ /agent/ 一致）
  agentPort: AGENT_PORT > 0 ? AGENT_PORT : undefined,
  // appWww 不传：由 dev-proxy 的 resolveAppWww 统一给默认值（见上方注释）
  tls: DEV_TLS,
  probe: process.env.NO_PROBE !== '1',
  onProbe({ okBooking, okMsg, okClassroom }) {
    if (!okBooking) {
      console.log('   ⚠ booking 未就绪，启动：');
      console.log('     java -jar api/target/booking-api-*.jar --server.port=8081');
    }
    if (!okMsg) {
      console.log('   ⚠ message-service 未就绪，启动：');
      console.log('     java -jar api/message-service/target/message-service-*.jar --server.port=8090');
    }
    if (okClassroom === false) {
      console.log('   ⚠ classroom-service 未就绪（课堂页会报错，其他页面不受影响），启动：');
      console.log('     java -jar api/classroom-service/target/classroom-service-*.jar --server.port=8092');
      console.log('     或用 IDE 跑 com.classroom.ClassroomServiceApplication');
      console.log('     前置：classroom 库 + Redis db2（没 Redis 课堂起不来，其它服务不受影响）');
    }
    if (!okBooking || !okMsg) {
      console.log('   提示：三端密钥同源（源码 application.properties 的 jwt.secret），可正常联调。');
    }
  },
}).catch((e) => {
  console.error('启动失败：' + e.message);
  process.exit(1);
});
