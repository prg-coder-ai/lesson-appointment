# 智能客服 Agent · Java 版（Spring Boot，阶段 3 完成：LLM 意图增强 + 管理端运营 API）

> 与 `ai-agent/src`（Python 版）并行存在，实现同一套回调、Stream、LLM 意图与业务契约；
> **队列默认 Redis 7 Stream**（`agent:inbox` / `agent-workers` / `agent:retry` / `agent:dead_letter`），
> 仅本机 Redis <5.0 时可用 `AGENT_QUEUE_MODE=list` 临时回退。
> 业务事实唯一出口仍是现网 Java 只读问答 API（8081）；会话/绑定/工单仅连自有库 `agent_center`。
> 管理端运营 API 按需启用主库 `lesson_appointment` 私有连接池（默认 `AGENT_MAIN_DB_ENABLED=false`，不启动主库连接）。
>
> 代码说明见 [`../docs/Java版Agent阶段1核心闭环代码说明-20261228-0210-小伴.md`](../docs/Java版Agent阶段1核心闭环代码说明-20261228-0210-小伴.md)、[`../docs/Java版Agent阶段2-Redis7Stream迁移代码说明-20261228-0307-小伴.md`](../docs/Java版Agent阶段2-Redis7Stream迁移代码说明-20261228-0307-小伴.md)、[`../docs/Java版Agent阶段3-LLM意图增强代码说明-20261228-0420-小伴.md`](../docs/Java版Agent阶段3-LLM意图增强代码说明-20261228-0420-小伴.md) 与 [`../docs/Java版Agent阶段3余下工作-管理端运营API代码说明-20261228-0540-小伴.md`](../docs/Java版Agent阶段3余下工作-管理端运营API代码说明-20261228-0540-小伴.md)。

## 一、范围与映射

| Python（`ai-agent/src/app`） | Java（`src/main/java/com/reservation/agent`） |
| --- | --- |
| `main.py` | `controller/AgentCallbackController.java`（`/agent/wecom/callback`、`/callback`、`/health`） |
| `crypto.py` | `crypto/WecomCryptoService.java`（SHA1 验签、AES-256-CBC、32 字节 PKCS7） |
| `config.py` | `config/AgentProperties.java` + `resources/application.yml` |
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
export AGENT_DB_ENABLED=true          # agent_center 绑定/工单/留痕
```

> 本机实测：Git Bash 后台任务中须用 `export` 传递环境变量（inline `VAR=val` 未进入 Java 进程）。

## 六、构建与启动

```bash
mvn -f ai-agent/spring-boot/pom.xml test
mvn -f ai-agent/spring-boot/pom.xml package
java -Dfile.encoding=UTF-8 -jar ai-agent/spring-boot/target/agent-spring-boot-0.1.0-SNAPSHOT.jar
```

默认监听 8093（与 Python 版同端口，二选一启动）；nginx `location ^~ /agent/` 无需改动。启动后可用 `redis-cli -n 0 XINFO GROUPS agent:inbox` 验证消费组已建立。

## 七、验证

```bash
curl http://127.0.0.1:8093/health          # {"status":"ok"}
# 回调验证：GET /agent/wecom/callback（企微后台或自造加密 echostr）
# 幂等、限频、403/413/503 与 Python 版契约一致
```

`mvn test` 覆盖 41 项离线用例：企微加解密、HMAC 只读客户端、OpenAI 兼容 LLM 客户端（脱敏/报文/重试/JDK HttpClient）、LLM 意图校验与规则兜底、规则 NLU、Stream 命令与字段契约（Mockito 精确断言）、Worker 重试/死信/ACK/重投语义、Java↔Python 跨语言配置与系统提示词对齐，以及管理端 HS512 JWT、凭据 AES-GCM 兼容、租户隔离、2C 审核自动驳回/pending_audit 提交、11 端点与现网 WP3 契约对齐。

真机探针（8094，`AGENT_QUEUE_MODE=list`）：未配置 `ADMIN_JWT_SECRET` 时 `/agent/api/v1/agent/config`、`/tickets`、`/bindings/audit` 均返回 `code=401` fail-closed；注入密钥后无 token 返回 401、student 角色访问管理员端点返回 403、主库未启用时返回 503。
