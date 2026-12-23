# 前端改动记录（不动原前端程序�

> 配套方案：`doc-develop/08-电子课堂/课堂独立一码多端解决方�20261124.md`
> 机器可读事实源：`config/frontend-patches.js`
> 补丁应用器：`scripts/patch.js`

## 纪律

**�`frontend/` 目录一个字节都不改�* 所有需要的改动分两类处理：

| 类别 | mode | 处理方式 | 谁执�|
|---|---|---|---|
| 构建期自动补�| `rewrite` / `inject` | 只打�`classroom-app/www/` 的副�| `scripts/patch.js`（`npm run build` 自动调用�|
| 仅记录待上游 | `record-only` | 只在此登记，不改任何文件 | 上游开发者人工修�|

补丁锚点漂移（上游改了代码导致匹配不到）�*立即报错终止构建**，不会静默失效�

## 改动清单

### FP-001 · 课堂 role 只认登录�`P0` `active`

- **目标**：`js/classroom/classroom-main.js:87`（www 副本�
- **原文**：`role: this._getParam('role') || user.role,`
- **改为**：`role: user.role,`
- **原因**：原逻辑允许 `?role=admin` 覆盖登录态，攻击者可冒充管理员。后�`accessGuard` 兜底但前端不应给出越�UI�
- **验证**：补丁后 classroom-main.js 不再出现 `this._getParam('role') || user.role`�

### FP-002 · 课堂页注入入口守�`P0` `active`

- **目标**：`classroom.html` �`</head>` 前（www 副本�
- **注入**：`<script src="app-entry-guard.js"></script>`
- **原因**：原课堂页只�`guardClassroom()` 查租户开关，�token / 角色 / tCode 一致性校验。守卫脚本是新工程文件，此处只加一行引用�
- **验证**：www/classroom.html �`app-entry-guard.js` 引用�

### FP-007a/b · 课堂/课前页注�App 权限引导 `P1` `active`

- **目标**：`classroom.html`、`classroom-prep.html` �`</head>` 前（www 副本�
- **注入**：`<script src="app-permissions.js"></script>`
- **原因**：原 `media-devices.js` 权限提示是浏览器文案�点地址栏锁图标"），�App WebView 里不适用。注入的引导脚本包装 `getUserMedia` 捕获 `NotAllowedError` 弹系统设置提示，并在 iOS WebView 下给屏幕共享按钮打降级标记�
- **验证**：补丁后两个页面均含 `app-permissions.js` 引用；app.css �`.app-no-display-capture` 降级样式�

### FP-003 · 课堂端点登记�apiPaths.js `P1` `deferred`

- **目标**：`shared/apiPaths.js`�*仅记录，不改**�
- **原因**：`/classrooms/{sid}/start`、`/enter`、`monitorClassrooms`、`remoteEndClass` 目前�`api.js:1123/1136` 的字面量，端点守卫扫不到。涉�shared 跨端共享（小程序镜像 + bridge 白名单），需走四步同步�
- **动作**：上游修改后执行 `sync-miniprogram-shared �check-shared-sync �gen-shared-bridge �frontend/build.js`�

### FP-004 · 课堂双基址覆盖 `P0` `deferred`（新工程桥接层承担）

- **目标**：新工程 `src/core/app-bridge.js`�*不改原前�*�
- **原因**：现�`app-bridge.js` �patch �`ApiPaths.normalizeUrl`，未覆盖 `getClassroomApiBaseUrl` / `getClassroomWsBaseUrl`。local 模式下回环归一返回空串会打错地址�
- **动作**：在 classroom-app 桥接层覆盖这两个函数，见方案 §7.3�

### FP-005 · 引入能力表收口角�UI `P1` `deferred`

- **目标**：`classroom-controls.js` 等（**仅记录，不改**�
- **原因**：教�学生模块在每个课堂页�init，仅�CSS 隐藏，误触面大且包体浪费。涉及课堂本体结构，风险高，不在首期自动 patch�

### FP-006 · admin 管理动作前端 role 校验加固 `P1` `deferred`

- **目标**：`classroom-admin.js`�*仅记录，不改**�
- **原因**：`forceEnd` �`ctx.role !== 'admin'` 是纯前端判断可绕过。独�App 保留后端 `accessGuard` 作为最终边界即可�

### FP-008 · 轻运营端点已登记（无需新增 patch�`P2` `resolved`

- **目标**：无（端点已存在�`shared/apiPaths.js`，无需改原前端�
- **背景**：P2 轻运营三件套（巡�强结/发通知）所需端点均已�`shared/apiPaths.js` 登记�
  `CLASSROOM_ADMIN_CLASSROOMS:366`、`CLASSROOM_ADMIN_END:374`、`MSG_SEND:166`�
  `CLASSROOM_STATUS:340`、`CLASSROOM_MEMBERS:343`、`USER_BRIEFS:120`�
- **动作**：新工程 `src/core/ops-lite.js` 直接引用 `window.ApiPaths.ENDPOINTS` 常量�
  不新增字面量端点。仅 `api.js:1233-1238` �`monitorClassrooms` / `remoteEndClass`
  字面量仍未单独登记（�FP-003 同类，同路径登记名已存在，功能不受影响）�
- **边界**：只做三件套，未纳入 `ops.js` 的报�对账/审核/契约联调五个重后�tab�

### FP-009 · 管理员首页改走轻运营�+ 历史跳转兜底 `P2` `active`

- **目标**：新工程自有页面 / 路由�*不改原前�*�
- **变更**�
  - `src/core/role-router.js`：`admin` �`ROLE_TARGET` �`admin.html` 改为 `ops.html`�
  - `src/pages/my-classroom.html`：管理员卡片标题改为「课堂轻运营」，主按钮文案改为「进入轻运营台」，
    移除重复的「轻运营」副按钮；`platform_admin` 保持指向 `teacher.html`�
  - 新增 `src/pages/admin.html` �302 式即时跳转到 `ops.html`�
    新增 `src/pages/platform_admin.html` �跳转�`teacher.html`。两者均透传 query / hash�
  - `src/core/verify.js`：角色映射断言同步�`admin �ops.html`�
- **原因**：原前端 `api.js:239/409/758`、`classroom-main.js:24/27`、`feature-flags.js:182`、`promo.js:45`
  �8+ 处硬编码�`admin.html` / `platform_admin.html`，而独立站产物没有这两个页面，
  管理员登录后会直�404。逐个打文本补丁锚点脆弱，改用自有重定向页一次性兜底�
- **边界**：本站只提供巡课/强结/分发三件套；完整重后台仍在主�`admin.html`�
- **验证**：产物中 `admin.html` / `platform_admin.html` 不再�404，而是立即落到 `ops.html` / `teacher.html`�


### FP-011 · App 登录页只保留「登录系统�`P1` `active`�026-11-30�

- **目标**：`login.html`（www 副本�*注入 `<style>`，不�DOM**�
- **做法**：在 `</head>` 前注入一段带标记的样式：
  ```html
  <!-- FP-011:login-only -->
  <style id="app-login-only">
    .register-btn,.wechat-login-entry,.login-close,
    #show-register,#wechat-login-btn,#mobile-login-btn{display:none !important;}
  </style>
  ```
- **被隐藏的入口**�

  | 元素 | 文案 / 作用 | �App 里的问题 |
  |---|---|---|
  | `.register-btn` ×2 | 「还没有账号？点击注册」「先浏览师资 ›�| 注册落地�/ 营销页不�App 产物内，点进�404 或跳�App 语境 |
  | `.wechat-login-entry` ×2 | 「微信扫码登录」「扫码登录移动端�| 扫码登录是桌面网页场景，App 内没有扫码设�|
  | `.login-close` | 右上�`×` 关闭 | App 是统一入口壳，关闭后没有可返回的目�|

- **关键边界**�*不能隐藏 `.btn`** —�注册弹窗的「提交注册」与促销弹窗的「立即创建�
  同样�`.btn`，一起隐藏会把弹窗按钮打没。故只按 `.register-btn` / `.wechat-login-entry` 定位�
- **为什么注�CSS 而不是删元素**：`login.html` 的脚本里�
  `document.getElementById('wechat-login-btn').addEventListener(...)`�
  `document.getElementById('mobile-login-btn').addEventListener(...)`�
  元素被移除会�`Cannot read properties of null`；`display:none` 不影响绑定与取值的正常工作�
- **与网页版的差�*：只�`classroom-app/www/` 副本，`frontend/login.html` 一个字节不�—�
  网页版仍保留注册、师资浏览、扫码登录与关闭按钮（用�2026-11-30 明确要求两端有区别）�
- **验证**：`node scripts/patch.js --check` 通过；`www/login.html` �`id="app-login-only"`�
  登录表单区只�`#login-btn` 一个可见按钮；`git status frontend/` 为空�

## 审计

运行 `node classroom-app/scripts/patch.js --check` 可在不写文件的前提下校验所�active 补丁锚点是否仍有效。构建日志会打印每条补丁的应�跳过/失败状态�
