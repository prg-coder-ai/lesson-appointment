# 项目长期记忆（2026-11-24 精简；详细历史见 .workbuddy/memory/2026-11-*.md）

## 协作
- 连续失败 2~3 次即问用户；先证据后修；写完直接交付、跳过自测但要编译验证；不可逆操作拒绝。
- 输出首行【YYYY-MM-DD HH:mm】，末尾 🔔🔔🔔。
- 改既有校验先摆事实+选项让用户拍板；用户库数据只诊断不清理。
- 智能客服 Agent 等分阶段任务：每阶段完成后须「添加代码说明 + 语法测试 + 提交 git」（用户 2026-12-24 约定）。

## 守卫 17 道（npm run check:<name>，逃生 SKIP_<大写>）
core.hooksPath=tools/git-hooks。shared-sync/authz/cascade/ddl-align/tz/global-collide/scheduler/actuator/tenant-xt/secret-env/result-contract/date-contract/status-contract/itest-sut/bridge-exports/endpoints/admin-self-lock/headers。
- 反向测试必须证真会红、结尾 process.exit(failed?1:0)；禁 spawnSync；CRLF 归一（core.autocrlf=true）再 includes，备份按字节还原。
- 免登录白名单四处缺一失效：SecurityConfig / JwtFilter.WHITELIST_PATHS / check-authz PERMIT_ALL / WebMvcConfig.EXCLUDE_PATTERNS。
- 端点避开 /api/v1/message；新 /api/v1/user/* 必须进 AuthzRules；check-authz 只扫 com/reservation/controller 单层目录，需声明角色的 Controller 必须放该包。

## 契约
Result.code=int；fail 白名单 {200,400,401,403,404,409,500,1001}；401/403 走过滤器层。分页=PageResult{rows,total}。LocalDateTime 序列 format(fmt)+"Z"。

## 前端铁律
- 顶层 IIFE；onclick 用 window.*；同文件禁同名函数。
- shared/apiPaths.js + shared/domain/*.js 四步同步：sync-miniprogram-shared → check-shared-sync → gen-shared-bridge → frontend/build.js。
- 请求必须自带 /api/v1（axios 对 / 开头 url 忽略 baseURL）。
- 构建用 CODEBUDDY_SAFE_DELETE_ENABLED=0 node frontend/build.js。
- 三服务反代：booking 8081 / message 8090 / classroom 8092；分流清单 doc-develop/90-tools/dev-proxy.js；API location 加 ^~。
- 密钥 env：AES_KEY / HMAC_KEY（不是 CRYPTO_AESKEY）。
- dist 是 terser 压缩产物，grep 字符串字面量/DOM id。
- Permissions-Policy：camera=() 空 allowlist 连页面自身都禁；自签 HTTPS 音视频异常先查它。nginx add_header 覆盖式继承。

## 账户/租户
- 仅 active 可登录；禁用=frozen + /auth/kick。
- 平台保留字 platform/default 永不作经营租户；isReservedTenantCode 在 resolveTenantByCode 之前拦。
- 客户端 IP 只用 ClientIpResolver.resolve；user.name 入库加密、服务级解密。
- 复合主键实体用显式 updateByKey。

## 课堂
- 有效时长=合并间隙≤60s 的 presence 段求和，min(总分,duration)。
- 收尾唯一入口 ClassroomClosingService.closeAfterEnd；回执事务提交后发；consumption_version +1。
- 课次复合键 sid / sid~N；eventId 带 -cN。
- 七扫描器 ClassroomScheduler（池8）；掉线以 Redis 在线 key 为准。
- 「我的课堂」显隐唯一判据 /api/v1/eclassroom/config enabled（sys_tenant_eclassroom）。
- 课时扣减待拍板。

## 一码多端（2026-11-24）
- 分支 student-crossplatform（从 auto_deploy 拉出）。2 笔待推：方案文档 bbb79ab0、P0 框架 a9b73292；P1 未提交。约定 P1 完成后一起推。
- classroom-app 独立工程：原 frontend 零改动；改动只记录（FRONTEND-PATCHES.md + config/frontend-patches.js），patch.js 构建期只打 www 副本。
- 三套地址：apiOrigin / classroomApiOrigin / classroomWsOrigin；server 模式全空，local 模式填绝对地址。
- 桥接必须双保险覆盖 eclassroomConfig 存储层 + 函数层（feature-flags.js 晚加载会反向盖掉函数覆盖）。
- 风险收口：classroom-main.js:87 URL role 覆盖登录态 → FP-001；课堂页无 guardEntryPage → FP-002；start/enter 端点未进 apiPaths（仍字面量）。
- 深链：classroom.html?scheduleId=<key>；课前 classroom-prep.html?scheduleId=&mode=student。
- 网页验证：`cd classroom-app && node scripts/serve.js 8098`，浏览器开 my-classroom.html / classroom.html；默认 prod server 模式的 frontendOrigin 是占位域名，本地验证需直接开具体页或改用 dev/local 模式。

## 智能客服 Agent（2026-12-24，分支 ai_agent）
- 决策：Python Agent + Java 只读问答 API；API+只读控制；Web 类比 classroom 并入 admin.html。1C 双通道提醒 / 2C 人工审核 / 3B 同租户多企微应用 / 4D 留存可配（平台默认 90 + 租户覆盖）。
- 文档：ai-agent/docs/ 下评审意见、方案 v1.1、推进计划（WP0~WP11）、各阶段代码说明。
- 进度：WP0 完成（建 `agent_center` 库 + `bot_readonly` 仅 SELECT 7 表 + `agent_app` 仅 agent_center DML；`AGENT_API_HMAC_KEY` 独立 secrets 不进 keys.env）；WP1 随 WP0 合并提交 0a5fec6b；WP2 提交 b21a1192（6 端点只读 API + 四处白名单）+ 2d67a13a（Redis SETNX 严格防重放）；WP3 提交 e0bba6c8（11 个 JWT 管理端点 + AuthzRules + 独立 agentJdbcTemplate，凭据走 AGENT_DB_PASSWORD）；WP4 提交 1b69bf1a（Python 去直连/动态词典/2C 绑定/工单落库，配置项兜底，pytest 38/38）；WP5 提交 ac7079a5（回调幂等/异步 Worker/企微出站/1C 双通道/4D 清理 + Java 第 7 端点 retention-config，pytest 53/53）；WP6 提交 01c725b2（agent-ops.html + admin.html 内嵌 + feature-flags 双保险 + 共享四步同步 + 6 份 booking*.conf XFO 白名单与 /agent/ 反代，21 道守卫全绿）；WP7 阶段 0 离线准出 Go（8 项硬指标固化 `test_wp7_contract.py`，pytest 61/61，308 Java 源文件 javac 0 错误，21 道守卫全绿）。企微凭据与坐席名单待真实渠道联调前提供。
- WP4 契约要点：Python 签名串 `timestamp\nnonce\nrawBody` 与 Java `AgentHmacVerifier` 逐字节对齐；`DEFAULT_TENANT_ID<=0` 拒绝查询；`AGENT_DB_ENABLED=false` 时身份返回空、工单不落库但标记 handoff。
- WP5 契约要点：回调 `/agent/wecom/callback`；企微 PKCS7 是 **32 字节**分组（非 AES 16）；`MsgId` 从解密明文 XML 取，Redis `SET NX EX 86400` 幂等，XADD 失败须 DEL 幂等键；Stream 不落渠道 secret；重试携带 `_cached_reply` 避免重复建单；1C 站内留痕走 8090 `/api/v1/messages/system` + HS512 system JWT（`MESSAGE_CENTER_JWT_SECRET` 独立注入），站内失败不阻断企微推送；4D 原文独立 `AGENT_CONTENT_ENCRYPT_KEY`（32B base64 AES-GCM），留存配置经 Java `/api/v1/agent/query/retention-config` 读取，配置不可用 fail-closed 跳过清理。
- WP6 契约要点：`check:proxy` 动态从 `frontend/*.html` 抽内嵌页，新增内嵌页必须同步 6 份 `booking*.conf` 的 XFO 放行正则（整套安全头重发 + `expires -1`）；`check-authz` 只扫 `com/reservation/controller` 单层；前端构建需 `frontend/node_modules`（terser/clean-css/html-minifier-terser），命令 `CODEBUDDY_SAFE_DELETE_ENABLED=0 node frontend/build.js`。
- WP7 编译口径：Maven 3.6.3 被 `api/.mvn/maven.config` 的 `# -----` 阻断；全量 javac 须用 pom 指定 jjwt 0.11.5（m2 只有 0.12.6 缺 `parserBuilder()`）+ `-processorpath` 仅指 Lombok 1.18.30 避开 sisu-index APT 干扰。

## 排障
- 工具链实测（2026-12-24）：JAVA_HOME=D:\c_programe\Java\jdk-17、Maven 3.6.3（D:\c_programe\apache-maven-3.6.3）；旧记 JDK21 与 D:\program\mysql84 路径已失效，MySQL 客户端在 D:\c_programe\mysql-8.0.23-winx64\bin\mysql.exe（root/123456）。
- 既有 `api/.mvn/maven.config` 的 `# -----` 注释行会使 Maven 3.6.3 报 `Unrecognized option: -----`，全量 mvn compile 受阻；可用 javac + 本地 rep jar 精确编译改动文件验证，勿擅自改既有配置。
- 云托管无 K8s DNS；服务间调用用内网域名或公网域名；变量 proxy_pass 必须 resolver。
- 前端上游走运行时 env（API_UPSTREAM/MSG_UPSTREAM），不进镜像。
- check:cascade / check:secret-env 历史遗留失败，用 SKIP_。
