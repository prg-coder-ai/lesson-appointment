# 智能客服 Agent · Java 版（Spring Boot，阶段 1 核心闭环）

> 与 `ai-agent/src`（Python 版）并行存在，实现同一套回调与业务契约；**Redis 3.0 兼容**（用 List + RPOPLPUSH 替代 Stream）。
> 业务事实唯一出口仍是现网 Java 只读问答 API（8081），本工程**不直连 `lesson_appointment`**，仅连自有库 `agent_center`。
>
> 代码说明见 [`../docs/Java版Agent阶段1核心闭环代码说明-20261228-0210-小伴.md`](../docs/Java版Agent阶段1核心闭环代码说明-20261228-0210-小伴.md)。

## 一、范围与映射

| Python（`ai-agent/src/app`） | Java（`src/main/java/com/reservation/agent`） |
| --- | --- |
| `main.py` | `controller/AgentCallbackController.java`（`/agent/wecom/callback`、`/callback`、`/health`） |
| `crypto.py` | `crypto/WecomCryptoService.java`（SHA1 验签、AES-256-CBC、32 字节 PKCS7） |
| `config.py` | `config/AgentProperties.java` + `resources/application.yml` |
| `redis_client.py` / `worker.py` | `queue/RedisQueueService.java` + `queue/AgentWorker.java`（Redis 3.0 List 队列） |
| `adapter/java_query.py` / `dict_cache.py` | `adapter/JavaReadonlyClient.java`（7 HMAC 端点）+ `adapter/DictCacheService.java` |
| `nlu.py` / `handler.py` / `tools.py` | `service/NluService.java` + `service/AgentPipelineService.java` |
| `channel/wecom.py` | `service/WecomOutboundService.java`（app/kf 出站 + 1C 双通道 + HS512 system JWT） |
| `core/content_store.py` / `db.py` / `identity.py` | `service/ContentStoreService.java`（4D AES-GCM）+ `AgentDbService.java` + `IdentityService.java` |

**阶段 1 不含**：LLM 意图增强（仅规则引擎 + 动态词典）、管理端运营 API（沿用现网 `api` 的 `AgentConsoleController`）、2C 绑定写接口、企微真实凭据。

## 二、依赖与配置

- JDK 17 + Maven 3.6.3+；Redis ≥3.0（本机 3.0.504 已实测通过）；现网 booking-api 8081 提供只读问答；可选消息中心 8090 与 MySQL `agent_center`。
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
```

> 本机实测：Git Bash 后台任务中须用 `export` 传递环境变量（inline `VAR=val` 未进入 Java 进程）。队列键额外支持 `AGENT_INBOX_LIST_KEY` / `AGENT_PROCESSING_LIST_KEY` / `AGENT_RETRY_LIST_KEY` / `AGENT_DEAD_LETTER_LIST_KEY` 覆盖。

## 三、构建与启动

```bash
mvn -f ai-agent/spring-boot/pom.xml test
mvn -f ai-agent/spring-boot/pom.xml package
java -Dfile.encoding=UTF-8 -jar ai-agent/spring-boot/target/agent-spring-boot-0.1.0-SNAPSHOT.jar
```

默认监听 8093（与 Python 版同端口，二选一启动）；nginx `location ^~ /agent/` 无需改动。

## 四、验证

```bash
curl http://127.0.0.1:8093/health          # {"status":"ok"}
# 回调验证：GET /agent/wecom/callback（企微后台或自造加密 echostr）
# 幂等、限频、403/413/503 与 Python 版契约一致
```

`mvn test` 覆盖 4 项离线用例：企微签名/32 字节 PKCS7 加解密、HMAC 只读客户端签名串与租户隔离、规则 NLU 与词典降级。
