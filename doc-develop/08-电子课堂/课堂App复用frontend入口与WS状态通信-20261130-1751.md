# 课堂 App 复用 frontend 入口与 WS 状态通信分析

> 版本：2026-11-30 17:51 ｜ 范围：`classroom-app`、`doc-develop/90-tools/dev-proxy.js`、
> `deploy/docker/frontend/nginx/default.conf.template`、`api/classroom-service`
>
> 缘起：把 classroom-app 的三套 upstream 指向 frontend 的 IP:端口后，本地测试「其它功能正常，
> 只有连接状态无法更新」。本文记录根因、复用方案的收益与矛盾、可执行解法与诊断清单。
>
> 本文 §7 的五项加固已全部落地；**逐文件变更、调用方、验证数据与回退方法**见
> 《课堂App-WS状态通道加固变更说明-20261130-1915.md》（同目录）。

---

## 一、结论先行

1. **复用 frontend 入口作为本地联调方案是成立的**，收益真实：少一份分流清单、同源免 CORS、
   与网页版同链路、现场只暴露一个入口。
2. **但「三套 upstream 指向 frontend」只覆盖普通 HTTP**。连接状态来自 WebSocket 心跳，
   走的是另一条 upgrade 通道，不在那三套地址里——这就是「其它都好、只有状态不动」的根因。
3. **推荐解法：同源收敛**。让页面也由 frontend 入口提供，`classroomWsOrigin` 留空，
   WS 自动变成 `wss://<页面 origin>/ws/classrooms/...`，由 frontend 的 upgrade 转发到 8092。
4. **打包场景要分开看**：exe 的后端地址在 `resources/config.json`，改后不用重打；
   APK 的地址编在包里，必须在构建期用 `FRONTEND_ORIGIN` 或三套 `*_ORIGIN` 指定后重打。

---

## 二、证据链：连接状态到底怎么来的

| 环节 | 代码位置 | 事实 |
|---|---|---|
| 客户端建链 | `frontend/js/public/classroom-ws.js:22-39` | 三条通道 `heartbeat / signal / whiteboard`；URL = `wsOrigin() + '/ws/classrooms/' + sid`；`wsOrigin()` 优先取 `window.getClassroomWsBaseUrl()`，**取不到才退回 `wss://location.host`** |
| 握手鉴权 | `api/classroom-service/.../WebSocketConfig.java:41-52` | 三条 WS 都挂 `WsHandshakeAuthInterceptor`，校验 access_token + 课堂归属；`allowedOriginPatterns("*")`，不靠 Origin 做准入 |
| token 传递 | `frontend/js/public/classroom-ws.js:110-123` | 从 `localStorage.getItem('token')` **现取**，拼进 `?access_token=`；浏览器 WebSocket 不能自定义头 |
| 服务端刷新在线态 | `.../ws/HeartbeatHandler.java:61-80` | 建连 / 收心跳 → `onlineStateManager.refresh(scheduleId, userId)`；断开 → `setOffline()` |
| 真相源 | `.../scheduler/ClassroomScheduler.java:265-280` | 每 20s 扫描，按距最后心跳的 elapsed 判 ONLINE / IDLE / OFFLINE；**Redis 是「谁还在线」的唯一真相源** |

推论：**心跳 WS 建不起来 → Redis 在线 key 不刷新 → 连接状态冻结，超过 offline-timeout 后整堂课被判离场**。
而普通 API 走 `/api/v1/*`，与 WS 完全两条路，所以「其它功能正常」与「状态不动」可以同时成立。

---

## 三、复用 frontend 入口的价值与矛盾

### 3.1 价值

| 价值 | 依据 |
|---|---|
| 少一份分流清单 | `dev-proxy.js` 与 5 份 nginx 已有完整 `/api/v1/*` 前缀分流，且由 `npm run check:proxy` 守着一致性；App 再维护三套 upstream 就是第三份事实源 |
| 同源收益 | 页面、API、WS 同域后 JWT / 租户码 / cookie 不跨源；`config/environments.js:11` 明写 local 模式要后端 CORS 放行 `capacitor://localhost`，走同源入口可绕开 |
| 测的就是生产语义 | 本地 nginx/dev-proxy 分流与线上同源部署形态一致，`check:proxy`、`check:headers` 两道守卫顺带覆盖 App |
| 现场只暴露一个入口 | 局域网里手机、桌面端、APK 只记一个 IP:端口 |

### 3.2 矛盾

| # | 矛盾 | 证据 / 后果 |
|---|---|---|
| 1 | **连接状态是 WS，不是 HTTP** | dev-proxy 的 `server.on('upgrade')` **仅在 `classroomTarget` 存在时注册**；非 `/ws/` 直接 `socket.destroy()`。nginx 侧依赖 `location ^~ /ws/classrooms/` 的 `Upgrade/Connection "upgrade"`。任一缺失即 HTTP 全好、状态冻结 |
| 2 | 两个代理的 WS 语义不同 | dev-proxy 用 `net.connect` 手写升级请求后双向 pipe；nginx 用 `proxy_set_header`。「指向 frontend」涵盖两套实现，不能互相证明 |
| 3 | SSE 也是独立开关 | `/api/v1/sse` 在 nginx 里要 `Connection ''` + `proxy_buffering off`；dev-proxy 是裸 pipe |
| 4 | 自签 TLS 与 origin 存储 | frontend 默认 `DEV_TLS=1`；WS 是 `wss` 要先信证书。token 取 `localStorage`，**按 origin 隔离**，从 8098 换到 `<ip>:8080` 就取不到旧 token |
| 5 | 静态回落掩盖缺文件 | `dev-proxy.js:530` 的规则是「www 有则用、缺则回落 frontend」。此前 `verify-www` 抓出的 7 项真缺在同源回落下会变成「看起来正常」 |
| 6 | 自包含被破坏 | classroom-app 本是独立工程、独立产物；绑到 frontend 的 IP:端口后，桌面端/APK 离开这个入口就不可用。8080 dev-proxy 是开发态设施，不是生产入口 |
| 7 | 故障域变大 | 出问题要同时看 App + frontend 代理 + 三后端；`check:proxy` 只守 dev-proxy 与 nginx，不守 App 的 env 与 frontend 入口是否一致 |
| 8 | App 页面白名单原来只覆盖 6 页 | 原 `APP_WWW_PAGES` 不含 `login / student / teacher / legal` → FP-011 在同源入口下不生效。**2026-11-30 已修**：本地 dev-proxy 把这四页纳入承接并设为严格页（缺文件 404 不回落）；**生产 nginx 不承接**——网页版访客从 `/` 经 `index.html` 落到 `/login.html`，若命中 App 版会丢掉注册/微信登录入口（FP-011）。App 版只由包内 www 与本地 dev-proxy 同源入口提供 |

---

## 四、四种解法（按推荐度）

### 方案 1：同源收敛（推荐）

页面也由 frontend 入口提供，`classroomWsOrigin` 保持为空，WS 自动走同源。

```bash
# ① 三后端在跑：8081 / 8090 / 8092

# ② 起 frontend 本地入口（必须 local 版）
cd doc-develop/90-tools
start-frontend-local.cmd
#   dev-frontend-local.js 默认 CLASSROOM_PORT=8092、DEV_TLS=1（自签 HTTPS）
#   启动日志若出现「在线课堂 ... + /ws/* -> ...」说明 upgrade 已注册

# ③ 浏览器信任自签证书，打开 App 页面
#   https://<frontend-ip>:8080/launch.html
#   /my-classroom.html、/classroom.html、/classroom-prep.html、/verify.html 同理
```

WS 链路：`wss://<ip>:8080/ws/classrooms/{sid}/{channel}` → dev-proxy `upgrade` → 8092。

**四个硬条件**

1. 不能用 `dev-frontend.js` / remote 版：它们默认不传 `classroomPort`，upgrade 不注册，握手直接拒。
2. token 必须在**同一 origin** 重新登录获取；localStorage 按 origin 隔离。
3. 证书要被浏览器信任；远程访问别用 `DEV_TLS=0` 退回 http，否则 `getUserMedia` 会被安全上下文拦。
4. DevTools → Network → WS，`heartbeat / signal / whiteboard` 三条都应是 101。

### 方案 2：页面留在 8098，WS 走 8098 自己

只把 HTTP upstream 借给 frontend，WS 天然不受影响：

```bash
BOOKING_UPSTREAM=https://<ip>:8080 \
MESSAGE_UPSTREAM=https://<ip>:8080 \
CLASSROOM_UPSTREAM=https://<ip>:8080 \
node classroom-app/scripts/serve.js 8098
```

页面 origin 仍是 8098，`classroomWsOrigin` 空 → WS 走 `wss://localhost:8098` →
`serve.js` 自己的 classroom upstream（默认直连 8092）。这不算完整复用 frontend 的 WS 能力，
但验证「HTTP upstream 指过去」的影响很方便。

### 方案 3：页面与 WS 入口分离时，显式指定 classroomWsOrigin

```bash
APP_ENV=dev \
FRONTEND_ORIGIN=https://<ip>:8080 \
CLASSROOM_WS_ORIGIN=wss://<ip>:8080 \
node classroom-app/scripts/build.js
```

server 模式下 `CLASSROOM_WS_ORIGIN` 同样生效（`config/environments.js:43` 无条件读 env），
不必切 `APP_MODE=local`——切了反而要处理 CORS。注意此时 token 的 origin 归属，
以及测完要用默认参数重建 www，别把 `wss://192.168.x.x:8080` 打进交付包。

### 方案 4：打包后的地址设置

- **exe / zip**：改 `<安装目录>\resources\config.json` 的 `upstream.{api,message,classroom}`，
  三处指向同一套后端，重启生效，**不用重打**。若指向 frontend 8080，必须保证它是 local 版
  （有 `/ws/*` upgrade），否则重复本次故障。
- **APK**：地址编在包里，必须构建期指定：
  - 同源：`set FRONTEND_ORIGIN=https://<域名>` → `capacitor.config.json` 的 `server.url`
  - local：`APP_MODE=local` + `API_ORIGIN` / `CLASSROOM_API_ORIGIN` / `CLASSROOM_WS_ORIGIN` 三套齐全
  - 默认 `https://your-domain.com` 是占位符，不改就出包会白屏

---

## 五、诊断清单：按 WS 状态码定位

| 现象 | 最可能原因 | 处理 |
|---|---|---|
| WS 请求根本不出现 | `getClassroomWsBaseUrl()` 返回了错地址；或页面 origin 不对 | DevTools 看 WS URL，确认 host/port/协议 |
| 101 但状态仍不动 | 心跳帧没发 / Redis 不可用 | 看 `HeartbeatHandler` 日志与 `onlineStateManager.isAvailable()`；Redis 不可用时扫描器整轮跳过 |
| 403 | `access_token` 缺失或过期 | 检查 `localStorage.token` 是否属于当前 origin；WS 每次建链现取 token，HTTP 自动刷新不会更新到 WS |
| 404 / socket 直接断开 | 代理没注册 `/ws/` 路由 | 看 dev-proxy 启动日志有没有「在线课堂 ... + /ws/*」；nginx 检查 `location ^~ /ws/classrooms/` |
| 502 / ECONNREFUSED | 上游 8092 不通或协议错（wss 打到了 http 端口） | 核对 `CLASSROOM_UPSTREAM` 协议与端口，云托管用 https/wss |
| 握手成功但几秒后断开 | `X-Forwarded-Proto` 不对 / 代理把 Connection 头改写 | nginx 侧确认 `proxy_set_header X-Forwarded-Proto $lesson_fwd_proto` |
| HTTP 全好、只有在线状态不动 | **本次故障**：三套 HTTP upstream 指对，WS upgrade 没指对 | 回到方案 1 或方案 2 |

快速自检：

```bash
# 后端日志里应有心跳连接
grep -i "wsConnect\|HeartbeatHandler\|WS 握手被拒" <classroom-service 日志>

# dev-proxy 启动日志应打印课堂上游（没有就是没注册）
grep "在线课堂" <frontend 启动日志>
```

---

## 六、`classroomWsOrigin` 定义链

| 位置 | 角色 |
|---|---|
| **`classroom-app/config/environments.js:43`** | 权威定义：`process.env.CLASSROOM_WS_ORIGIN \|\| ''`，默认空 |
| `classroom-app/scripts/build.js:64-65` | 写入 `www/app-config.js` 的 `classroomWsOrigin` 与 `wsOrigin` |
| `classroom-app/www/app-config.js:20` | 构建产物，**不要手改**，下次 build 会覆盖 |
| `classroom-app/src/core/app-bridge.js:29-30,99` | 非空时覆盖 `window.getClassroomWsBaseUrl()`；空则不覆盖 |
| `frontend/js/public/classroom-ws.js:27-39` | 消费者：取到值就用它，取不到退回 `wss://location.host` |

**留空 = 同源自动 wss**，这是复用 frontend 入口最省事的前提。

---

## 七、五项代码加固（2026-11-30 17:57 全部落地）

1. **新增 `check:app-ws` 守卫**（`tools/check-app-ws.mjs`，已挂 pre-commit，`SKIP_APP_WS=1` 可跳过）：
   校验定义链（env → build → app-config → app-bridge → classroom-ws）、dev-proxy 的 `/ws/*` upgrade、
   五份宿主机 nginx + 两份容器模板的 WS 三件套、**dev-proxy 承接严格页 / 生产 nginx 不承接**、构建期 env 自洽。
   反向测试 `tests/check_app_ws_guard.js` 9/9 通过（含「删掉 upgrade 必须判红」与
   「nginx 重新承接四页必须判红」）。
2. **扩展 `APP_WWW_PAGES`**：`login.html`、`student.html`、`teacher.html`、`legal.html`
   纳入 App www 承接，**仅限本地 dev-proxy 的同源入口**（`APP_WWW_STRICT`：缺文件 404 不回落）。
   ⚠️ **生产 nginx 曾同步加了同一批严格页，19:19 已回退**：5 份宿主机 + 2 份容器模板
   全部删除 `location ~ ^/(login|student|teacher|legal)\.html$`。原因：网页版访客从 `/` 经
   `index.html` 跳到 `/login.html`，命中 App 版后 FP-011 会隐藏注册与微信登录入口——
   App 的登录页约束只应由包内 www 与本地 dev-proxy 提供，不能借用生产网页入口。
   守卫已改为反向校验：谁再把这四页加进 nginx 就判红。
3. **dev-proxy 启动告警**：未传 `classroomPort` 时打印「在线课堂 ✗ 未启用……/ws/* 三条通道全部拒绝」，
   不再静默；启动日志的「课堂 App」行也列出新承接的四页。
4. **`verify.html` 增加 WS 自检**：`src/core/verify.js` 新增 `checkWebSocket()`，
   探测 `heartbeat / signal / whiteboard` 三条路由（显示 HTTP 400/403/404/426 与推断原因），
   有真实 token 时再试握手并显示 101 / 403；角色演示用的假 token 不参与握手判定。
5. **区分静态回落**：dev-proxy 命中 appWww 回落时打 `[app-www] … 回落 frontend`，每个路径只打一次；
   严格页缺文件单独提示并 404，不再被同源回落悄悄掩盖。

---

## 八、验收清单

- [ ] frontend 入口启动日志出现 `+ /ws/* -> ...`
- [ ] DevTools 中 `heartbeat / signal / whiteboard` 三条 WS 均为 101
- [ ] 同一 origin 登录，`localStorage.token` 属于该 origin
- [ ] 进课堂后成员在线状态随心跳变化，离开后经 grace 窗口转 OFFLINE
- [ ] `npm run check:proxy` 通过
- [ ] 打包前 `npm run verify:www` 通过，且 MANIFEST 的源站/模式符合预期
- [ ] 打包后 exe 的 `resources/config.json` 三处 upstream 同域；APK 的
      `assets/public/app-config.js` 含预期地址

---

## 九、一句话收口

**复用 frontend 入口的正确姿势是「统一入口 + HTTP/WS/SSE 三条通道都验」，而不是
「三套 HTTP upstream 指过去就完事」；最稳的做法是让页面与 WS 同源，
把 `classroomWsOrigin` 留空交给 `wss://location.host`。**
