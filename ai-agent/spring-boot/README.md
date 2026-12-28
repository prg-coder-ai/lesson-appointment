# 智能客服 Agent · Java 版（Spring Boot，阶段 3 完成 + 3B 渠道热生效与代理/前端收口）

> 与 `ai-agent/src`（Python 版）并行存在，实现同一套回调、Stream、LLM 意图与业务契约；
> **队列默认 Redis 7 Stream**（`agent:inbox` / `agent-workers` / `agent:retry` / `agent:dead_letter`），
> 仅本机 Redis <5.0 时可用 `AGENT_QUEUE_MODE=list` 临时回退。
> 业务事实唯一出口仍是现网 Java 只读问答 API（8081）；会话/绑定/工单仅连自有库 `agent_center`。
> 管理端运营 API 按需启用主库 `lesson_appointment` 私有连接池（默认 `AGENT_MAIN_DB_ENABLED=false`，不启用则管理端点返回 503，回调与 Worker 不受影响）。
>
> 代码说明见 [`../docs/Java版Agent阶段1核心闭环代码说明-20261228-0210-小伴.md`](../docs/Java版Agent阶段1核心闭环代码说明-20261228-0210-小伴.md)、[`../docs/Java版Agent阶段2-Redis7Stream迁移代码说明-20261228-0307-小伴.md`](../docs/Java版Agent阶段2-Redis7Stream迁移代码说明-20261228-0307-小伴.md)、[`../docs/Java版Agent阶段3-LLM意图增强代码说明-20261228-0420-小伴.md`](../docs/Java版Agent阶段3-LLM意图增强代码说明-20261228-0420-小伴.md) 与 [`../docs/Java版Agent阶段3余下工作-管理端运营API代码说明-20261228-0540-小伴.md`](../docs/Java版Agent阶段3余下工作-管理端运营API代码说明-20261228-0540-小伴.md)。

## 一、范围与映射

| Python（`ai-agent/src/app`） | Java（`src/main/java/com/reservation/agent`） |
| --- | --- |
| `main.py` | `controller/AgentCallbackController.java`（`/agent/wecom/callback`、`/callback`、`/health`） |
| `crypto.py` | `crypto/WecomCryptoService.java`（SHA1 验签、AES-256-CBC、32 字节 PKCS7） |
| `config.py` | `config/AgentProperties.java` + `resources/application.yml` |
| `main.py` 渠道解析 / `CALLBACK_CHANNELS` | `service/ChannelRegistryService.java`（主库热生效 + Redis 密文缓存 + 环境变量回退） |
| `redis_client.py` / `worker.py` | `queue/QueueBackend.java` + `RedisStreamQueue.java`（默认）/ `RedisListQueue.java`（回退）+ `RedisQueueService.java` + `AgentWorker.java` |
| `adapter/java_query.py` / `dict_cache.py` | `adapter/JavaReadonlyClient.java`（7 HMAC 端点）+ `adapter/DictCacheService.java` |
| `llm.py` / `nlu.py` / `handler.py` / `tools.py` | `adapter/LlmClient.java` + `service/NluService.java` + `service/AgentPipelineService.java` |
| `channel/wecom.py` | `service/WecomOutboundService.java`（app/kf 出站 + 1C 双通道 + HS512 system JWT） |
| `core/content_store.py` / `db.py` / `identity.py` | `service/ContentStoreService.java`（4D AES-GCM）+ `AgentDbService.java` + `IdentityService.java` |

## 二、LLM 意图增强（阶段 3）

`LlmClient` 走 OpenAI 兼容 `/chat/completions`（JDK 17 HttpClient，零新增依赖），`NluService` 优先取 LLM 结果，经**意图白名单 + 置信度阈值 + 动态词典教师/课程校验 + 日期校验 + 意图-槽位一致性**后才采用；任何失败/编造实体一律回退规则引擎，词典降级时跳过 LLM 且事实类意图转人工。送模型前手机号脱敏用数字边界 `(?<!\d)1[3-9]\d{9}(?!\d)`（与 Python 版一致，兼容紧贴中文场景）。

未配置 `LLM_BASE_URL / LLM_API_KEY / LLM_MODEL` 时自动仅用规则引擎，不需要模型即可完整运行与测试。

**阶段 3 已完成**：LLM 意图增强 + 管理端运营 API（11 端点）+ 2C 绑定写接口；仍不含企微真实凭据与 WP8 影子模式。

## 三、管理端运营 API 与 2C 绑定写接口

与现网 `api` 的 `AgentConsoleController` / `AgentConfigController`（WP3）逐路径、逐 DTO 字段对齐，统一挂在 `/agent/api/v1/agent/*`（沿用 nginx `location ^~ /agent/` 反代到 8093，不污染 `/api/v1` 四处免登录白名单）：

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/agent/api/v1/agent/config` | `ALL_ROLES` | 菜单显隐唯一判据 |
| GET/POST | `/agent/api/v1/agent/channels`、`/channels/save` | 管理员 | 3B 多应用渠道配置，凭据 AES-GCM 加密落库，只回 `hasCredentials` |
| POST | `/agent/api/v1/agent/config/update` | 管理员 | 4D 开关/时区/留存天数，失效 `agent:dict:{tenantId}` |
| GET | `/agent/api/v1/agent/conversations`、`/tickets` | 管理员 | 脱敏会话观察与工单列表 |
| POST | `/agent/api/v1/agent/tickets/{id}/takeover\|reply\|close` | 管理员 | 坐席接管/回复留痕/关闭 |
| GET/POST | `/agent/api/v1/agent/bindings`、`/bindings/audit` | 管理员 | 2C 绑定列表与审核（approve/rebind 强制 `verifyGuardian` 手机号核对，不匹配自动驳回） |

2C 家长提交绑定由 `BindingSubmissionService.submit()` 实现（与 Python `binding.py:submit_binding` 同契约）：`verified=0`、`bind_source='pending_audit'`、拒绝明文手机号、同学生其他微信身份冲突报 409、写 `binding_audit` 留痕。

### 3B 渠道热生效（`ChannelRegistryService`）

回调渠道解析按以下顺序 fail-closed 执行，**管理端保存渠道后无需重启即时生效**：

1. **主库 `sys_tenant_agent_config`**（`status='active'`，严格按 `(corp_id, agent_id)` 匹配；`agent_id` 为空时取该 corp 首条）——`/channels/save` 写入后立即 `evict` `agent:channel:<corp_id>:<agent_id>`（含改 `corp_id/agent_id` 的旧键），Redis 缓存只存密文（TTL `CHANNEL_CACHE_TTL`，默认 300s）；
2. **`CALLBACK_CHANNELS`** 环境变量（离线联调/无主库；主库 `secret` 列为空时也回退到这里）；
3. **全局单应用** `CORP_ID / AGENT_ID / TOKEN / ENCODING_AES_KEY / SECRET`。

降级边界：主库未启用（`AGENT_MAIN_DB_ENABLED=false`）或查询异常 → 记录告警并回退环境变量；**主库命中但凭据 AES-GCM 解密失败 → 返回空让回调 403**，绝不回退到其它租户配置（防串租户）。出站 `secret` 与 1C 通知所属应用同样按 `(corp_id, agent_id)` 取渠道值，缺省再回退全局 `SECRET`。

**secret 加密列**（`deploy/sql/patch/20261228-0730-agent-channel-secret.sql`）：`sys_tenant_agent_config.secret` 与 `token/encoding_aes_key` 同法加密落库，管理端 `/channels/save` 可选填写（留空时新增为 `NULL`、编辑由 `COALESCE(?, secret)` 保留原密文），出参只回 `hasSecret` 布尔。解析优先级：主库 `secret` 密文非空且解密成功 → 使用它；为空才回退 `CALLBACK_CHANNELS` 同名项 → 全局 `SECRET`；**密文非空但解密失败与 token 一样 fail-closed（回调 403）**。

### 1C 坐席名单缺省：本租户全部管理员（`SeatDirectoryService`）

显式配置缺省时，1C 双通道提醒的坐席名单直接取**本租户全部管理员**：主库 `user` 表
`tenant_id = ? AND role = 'admin' AND status = 'active'`，按 `create_time, user_id` 排序，最多 200 人
（需 `AGENT_MAIN_DB_ENABLED=true`；冻结/待审核账号与平台管理员不计入）：

| 通道 | 显式配置（优先） | 缺省（显式均未配时） |
| --- | --- | --- |
| A 企微应用消息 | `WECOM_AGENT_USERIDS_BY_TENANT[tenantId]`（空串=显式停用）→ `WECOM_AGENT_USERIDS` | 本租户管理员的 `account`（约定与企微 userid 对齐；不一致时用显式配置覆盖） |
| B 8090 站内留痕 | `MESSAGE_CENTER_INBOX_USERIDS` | 本租户管理员的 `user_id` |

主库未启用、查询异常或本租户无可用管理员 → 名单为空 → 对应通道 `skipped_config`，不阻断建单与另一通道。

### 管理端前端与代理（已切换）

- `shared/apiPaths.js` 的 11 个 `AGENT_*` 已改为 `/agent/api/v1/agent/*`（管理端 `agent-ops.html` 经 nginx `location ^~ /agent/` 直达 8093），已走四步同步与前端构建；
- 6 份 `deploy/nginx/booking*.conf` 已有 `/agent/` 反代；本轮补齐 `deploy/docker/default.conf.template`（`AGENT_UPSTREAM`，默认 `http://127.0.0.1:8093`，`00-preflight.sh` / `resolver-entrypoint.sh` 同步渲染四上游、`verify.sh` 增 `/agent/api/v1/agent/config` 探针）与 `doc-develop/90-tools/dev-proxy.js`（`AGENT_PORT`，默认 8093，`0` 关闭；三个启动脚本已传参，`/agent-ops.html` 静态页不误入代理）。

鉴权与双库约束：
- `ADMIN_JWT_SECRET`：与现网 `JWT_SECRET` 同值（至少 64 字节，仅环境变量注入）；零依赖 HS512 验签，拒绝 `none`/HS256、过期与 refresh token；租户管理员锁定本租户，平台管理员可跨租户。
- `AGENT_MAIN_DB_ENABLED=true` + `AGENT_MAIN_DB_HOST/PORT/NAME/USER/PASSWORD`：主库 `lesson_appointment` 私有 Hikari 池（不注册第二个 `DataSource` Bean），仅访问 `sys_tenant_agent_config` 与写 `audit_log`（`logParams=false`）；未启用时相关端点返回 `503`，不影响回调与 Worker。
- `AGENT_CONTENT_ENCRYPT_KEY`：与现网 `AES_KEY` 同值，AES-256-GCM `Base64(IV||密文||Tag)` 格式与 `CryptoUtil.encrypt` 互通。
- `AGENT_DB_ENABLED=true`：管理端读写 `agent_center` 的绑定/工单/留痕表。

## 四、Stream 契约（与 Python 版逐字段一致）

| 项 | 值 / 命令 |
| --- | --- |
| 主队列 / 消费组 | `agent:inbox` / `agent-workers` |
| 入队 | `XADD agent:inbox {"payload": <json>}` |
| 建组（启动 fail-closed） | `XGROUP CREATE agent:inbox agent-workers 0-0 MKSTREAM`（BUSYGROUP 忽略） |
| 消费 | `XREADGROUP GROUP agent-workers worker-<i>-<hex> COUNT 1 BLOCK 2000 STREAMS agent:inbox >` |
| 确认 | `XACK agent:inbox agent-workers <entryId>`（成功/重试/死信一律 ACK 原记录） |
| 重试 | `XADD agent:retry {"payload": <delayed>}`，含 `_attempt` / `available_at` / `_cached_reply` |
| 重投 | `XRANGE agent:retry - + COUNT 20` → `XADD agent:inbox` → `XDEL agent:retry <id>` |
| 死信 | `XADD agent:dead_letter {"payload": <json>, "error": <前500字>}` |
| 幂等 / 限频 | `SET agent:msg:<sha256(MsgId)> 1 NX EX 86400` / `agent:rate:<tenant>:<user>` |

`AGENT_QUEUE_MODE=stream`（默认）在 Redis <5.0 上会因 `ERR unknown command 'XGROUP'` **拒绝启动**，不静默降级；本机 Redis 3.0.504 开发联调时才显式设置 `AGENT_QUEUE_MODE=list`（回退队列键为 `agent:inbox:list` 等，与 Python 版 Stream 不互通）。

## 五、依赖与配置

- JDK 17 + Maven 3.6.3+；**Redis ≥5.0（推荐 7.x，与 Python 版同实例 db=0）**；现网 booking-api 8081 提供只读问答；可选消息中心 8090 与 MySQL `agent_center`。
- 配置项与 `ai-agent/src/.env.example` 对齐，均在 `application.yml` 中通过 `${ENV:default}` 注入，关键项：

```bash
export CORP_ID=ww...
export AGENT_ID=1000002
export TOKEN=...
export ENCODING_AES_KEY=...       # 43 位
export DEFAULT_TENANT_ID=1        # 必须 >0
export AGENT_API_HMAC_KEY=...     # 与 Java 8081 同值，独立于现网 HMAC_KEY
export REDIS_HOST=127.0.0.1
export REDIS_PORT=6379
export REDIS_DB=0                 # Java 8081 用 db=2
export AGENT_QUEUE_MODE=stream    # 默认；Redis 3.0 本地调试改 list
# 如需覆盖键名：STREAM_KEY / STREAM_GROUP / RETRY_STREAM_KEY / DEAD_LETTER_STREAM_KEY
# 可选 LLM 意图增强（三项齐备才启用）：
export LLM_BASE_URL=https://api.example.com/v1
export LLM_API_KEY=sk-...
export LLM_MODEL=your-model-name
export LLM_TIMEOUT=8.0
export LLM_CONFIDENCE_THRESHOLD=0.6
# 管理端运营 API（按需启用，真实凭据仅走环境变量）：
export ADMIN_JWT_SECRET=...           # 与现网 JWT_SECRET 同值，至少 64 字节
export AGENT_MAIN_DB_ENABLED=true
export AGENT_MAIN_DB_HOST=127.0.0.1
export AGENT_MAIN_DB_PORT=3306
export AGENT_MAIN_DB_NAME=lesson_appointment
export AGENT_MAIN_DB_USER=...
export AGENT_MAIN_DB_PASSWORD=...
export AGENT_CONTENT_ENCRYPT_KEY=...  # 与现网 AES_KEY 同值，32 字节 Base64
export CHANNEL_CACHE_TTL=300          # 3B 渠道缓存秒数；管理端保存后主动失效
export AGENT_DB_ENABLED=true          # agent_center 绑定/工单/留痕
```

> 本机实测：Git Bash 后台任务中须用 `export` 传递环境变量（inline `VAR=val` 未进入 Java 进程）。

## 六、构建与启动

**四服务本地联调（推荐）**：一条命令拉起 frontend 8080 + api 8081 + message-service 8090 + 本 Agent 8093，自动对齐密钥、按 Redis 版本选队列并跑启动探针：

```bash
BUILD=1 bash deploy/local/run-stack.sh       # 缺 jar 自动打包；Windows Cmd: set BUILD=1 && deploy\local\run-stack.cmd
bash deploy/local/run-stack.sh status | stop
```

详见[本地开发启动指南](../../doc-develop/04-部署与运维/000%20本地开发启动指南-三服务与前端.md)与[代码说明](../docs/本地四服务一键启动脚本代码说明-20261228-0939-小伴.md)。

**单独启动本模块**：

```bash
mvn -f ai-agent/spring-boot/pom.xml test
mvn -f ai-agent/spring-boot/pom.xml package    # Windows 下先停 8093，避免 jar 被锁
java -Dfile.encoding=UTF-8 -jar ai-agent/spring-boot/target/agent-spring-boot-0.1.0-SNAPSHOT.jar
```

默认监听 8093（与 Python 版同端口，二选一启动）；nginx `location ^~ /agent/` 无需改动。启动后可用 `redis-cli -n 0 XINFO GROUPS agent:inbox` 验证消费组已建立（本机 Redis 3.x 用 `AGENT_QUEUE_MODE=list` 回退时无 Stream 消费组）。

## 七、验证

```bash
curl http://127.0.0.1:8093/health          # {"status":"ok"}
# 启动探针（离线、仅 curl；覆盖健康、未授权 fail-closed、回调 403、可选主库接通）
bash ai-agent/spring-boot/scripts/probe.sh http://127.0.0.1:8093
ADMIN_TOKEN=<管理员 JWT> bash ai-agent/spring-boot/scripts/probe.sh http://127.0.0.1:8093
# 回调验证：GET /agent/wecom/callback（企微后台或自造加密 echostr）
# 幂等、限频、403/413/503 与 Python 版契约一致
```

`mvn test` 覆盖 61 项离线用例：企微加解密、HMAC 只读客户端、OpenAI 兼容 LLM 客户端（脱敏/报文/重试/JDK HttpClient）、LLM 意图校验与规则兜底、规则 NLU、Stream 命令与字段契约（Mockito 精确断言）、Worker 重试/死信/ACK/重投语义、Java↔Python 跨语言配置与系统提示词对齐，管理端 HS512 JWT、凭据 AES-GCM 兼容、租户隔离、2C 审核自动驳回/pending_audit 提交、11 端点与现网 WP3 契约对齐，以及 3B 渠道热生效（主库解密+密文缓存、Redis 命中不查库、解密失败 fail-closed 不回退、主库异常回退环境变量、secret 合并、全局单应用兜底、evict 失效，以及渠道 `secret` 加密列（写入加密/留空保留原值/fail-closed 解密/优先级）。以及缺省坐席名单（本租户全部管理员映射 user_id/account、显式配置优先级与租户级空串停用）。

真机探针（8094，`AGENT_QUEUE_MODE=list`）：未配置 `ADMIN_JWT_SECRET` 时 `/agent/api/v1/agent/config`、`/tickets`、`/bindings/audit` 均返回 `code=401` fail-closed；注入密钥后无 token 返回 401、student 角色访问管理员端点返回 403、主库未启用时返回 503。
