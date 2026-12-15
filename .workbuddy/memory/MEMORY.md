# 项目长期记忆（2026-12-15 整理去重；历史细节见 .workbuddy/memory/ 日志）

## 协作与输出
- 连续失败 2~3 次即问用户；先摆证据（反编译/XML/日志）再修；代码写完直接交付、跳过自测，但要编译验证；不可逆操作拒绝。
- 改动既有校验先摆事实+选项让用户拍板；用户库数据只诊断不清理（自测产物除外，测后清理）。
- 回复首行【YYYY-MM-DD HH:mm】，末尾 🔔🔔🔔；新交付文件名带 -YYYYMMDD-HHmm；代码改动原因写进源码注释。

## 守卫（core.hooksPath=tools/git-hooks；新克隆 npm run hooks:install）
- 19 道：shared-sync / authz / cascade / ddl-align / tz / global-collide / scheduler / actuator / tenant-xt / secret-env / result-contract / date-contract / status-contract / itest-sut / bridge-exports / endpoints / admin-self-lock / headers 等；`npm run check:<name>`，逃生 `SKIP_<大写>`。
- 反向测试 tests/check_*_guard.js 必须证真会红；禁 spawnSync（EBUSY）→ 同进程 import(url+'?t=rand')+process.exit；变异前断言真改动，按字节还原；结尾必须 process.exit(failed?1:0)。CRLF：mutate() 先 \r\n→\n，backup 存原 Buffer。
- 免登录白名单四处缺一即失效：SecurityConfig permitAll / JwtFilter.WHITELIST_PATHS / check-authz PERMIT_ALL / WebMvcConfig.EXCLUDE_PATTERNS。端点避开 /api/v1/message；新 /api/v1/user/* 须登记 AuthzRules。
- JwtFilter.WHITELIST_PATHS 区块注释禁 ASCII 右括号（check-actuator-guard 懒匹配）；check-headers 动态扫 Permissions-Policy、token 比对 self。

## 契约
- Result.code=int；fail() 白名单 {200,400,401,403,404,409,500,1001}；Advice 只映 400/404/409/500，其余 HTTP 200；真鉴权 401/403 走过滤器。
- JacksonConfig：LocalDateTime 序列 format(fmt)+"Z"；要裸串走 SQL DATE_FORMAT；分页 PageResult{rows,total}。
- 复合主键实体禁用 updateById，写 updateByKey(@Update 全字段)；跨库 JOIN 显式 COLLATE utf8mb4_general_ci。

## 前端
- 顶层标识符包 IIFE；inline onclick 与 window.* 禁同名；小程序 Page 方法键同理。
- 改 shared/apiPaths.js、shared/domain/*.js 后四步：sync-miniprogram-shared → check-shared-sync → gen-shared-bridge → frontend/build.js；window.*Domain 桥是手工白名单。
- 构建：`CODEBUDDY_SAFE_DELETE_ENABLED=0 node frontend/build.js`；勿手工定向重生。dist 是 terser 产物，核 grep 字符串字面量/DOM id 而非函数名；copyAssets 黑名单区分大小写、目录整段跳过。
- 请求 url 必须自带 /api/v1 前缀（axios 对 / 开头 url 忽略 baseURL）。
- 三服务：booking 8081 / message 8090 / classroom 8092；分流唯一事实 doc-develop/dev-proxy.js，API location 用 ^~。

## 账户/租户
- 只有 active 能登录；禁用只 frozen，禁用后补 /auth/kick；platform/default 仅登录标识，永不作经营租户（三处硬拦）。
- admin bootstrap 只数 role 不数 status；禁自我降级；取 IP 只用 ClientIpResolver.resolve。
- 密钥 env：AES_KEY / HMAC_KEY（旧 CRYPTO_AESKEY 无效、静默用公开默认值）；user.name 入库加密、IgnoreTenant 回显前解密。

## 业务要点
- 登录防刷 scoreOnly 只算分不写库，挑战校验与 guard 命中解耦；微信 Phase B 待做滑块 1002。
- 推广三表无 tenant_id；删测试产物按条 DELETE（租户6/promoter 0dc6977b 是用户手验产物，勿清）。
- 课堂：有效时长按 presence segment 合并（jitter 60s）；收尾唯一入口 closeAfterEnd、回执在事务提交后；多课次 eventId 带 -cN；「我的课堂」显隐只看 /api/v1/eclassroom/config enabled（sys_tenant_eclassroom，改库还要清前端缓存）；课时扣减口径待拍板。

## 排障
- 自签 HTTPS 音视频故障先查 Permissions-Policy（camera=() 文档级禁，含页面自身，与证书无关）；改仓库≠改服务器；nginx add_header 覆盖式继承。
- 云托管无 K8s 服务发现：服务间走控制台内网域名或公网域名；变量 proxy_pass 必须 resolver（nginx -t 查不出）；反代换上游必踩 CORS，用 proxy_set_header Origin ""。
- 编译：JDK21 在 C:\Program Files\Eclipse Adoptium\jdk-21.0.8.9-hotspot\bin；unset CLASSPATH + 直调 Maven launcher JAR；MySQL 客户端 D:\program\mysql84\bin\mysql.exe；临时脚本放仓库根、测完即删。
