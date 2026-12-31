# Java 版 Agent 阶段 2：Redis 7 Stream 迁移代码说明

- 时间：2026-12-28 03:07
- AI：小伴（Tencent Hunyuan Hy）
- 范围：`ai-agent/spring-boot/`（与 `ai-agent/src` Python 版 Stream 契约对齐）
- 前置：`Java版Agent阶段1核心闭环代码说明-20261228-0210-小伴.md`、`WP7-代码说明-20261224-0405-小伴.md`

## 1. 目标与背景

阶段 1 因本机 `6379` 为 Redis 3.0.504（不支持 `XGROUP/XADD`），临时以 List（`LPUSH/RPOPLPUSH/LREM`）替代 Stream。阶段 2 按用户要求**先做 Redis 7 Stream 迁移，与 Python 版对齐**：

1. 队列键名、消费组、消息字段、ACK/重试/死信/重投语义与 `ai-agent/src/app/worker.py`、`main.py` 完全一致；
2. 两版可共用同一 Redis 实例、同一 `db=0` 与同一队列，实现互通与灰度切换；
3. 保留 `AGENT_QUEUE_MODE=list` 作为本机 Redis <5.0 的显式回退，默认 `stream`，**不静默降级**。

## 2. 契约对照表

| 维度 | Python 版 | Java 版（阶段 2） |
| --- | --- | --- |
| 主 Stream / 消费组 | `agent:inbox` / `agent-workers` | `STREAM_KEY:agent:inbox`、`STREAM_GROUP:agent-workers` |
| 建组 | `XGROUP CREATE ... id="0" MKSTREAM`，忽略 BUSYGROUP | `createGroup(key, ReadOffset.from("0-0"), group)`（内部 MKSTREAM=true），沿 cause 链忽略 BUSYGROUP |
| 入队字段 | `{"payload": json}` | `Collections.singletonMap("payload", payload)` |
| 消费 | `XREADGROUP GROUP <group> <consumer> COUNT 1 BLOCK 2000 STREAMS <key> >` | `StreamReadOptions.empty().count(1).block(2s)` + `StreamOffset.create(key, ReadOffset.lastConsumed())` |
| 消费者名 | `worker-{i}-{uuid4().hex[:6]}` | `worker-{i}-{UUID.randomUUID().hex[:6]}` |
| ACK | `finally: XACK <key> <group> <entryId>` | `handleEntry()` 的 `finally: queue.ack(entry.id(), ...)` |
| 重试 Stream | `agent:retry`，字段 `{"payload": delayed}` | 同左，`_attempt` / `available_at` / `_cached_reply` 同源 |
| 重投 | `XRANGE agent:retry - + COUNT 20` → `XADD agent:inbox` → `XDEL agent:retry <id>` | `stream.range(..., Range.closed("-","+"), Limit.limit().count(20))` → `requeue` → `stream.delete(key, id)` |
| 死信 Stream | `agent:dead_letter`，字段 `{"payload", "error"[:500]}` | 同左 |
| 幂等 / 限频 | `agent:msg:<sha256(MsgId)>`（TTL 86400）、`agent:rate:<tid>:<user>` | 完全复用，未改动 |

## 3. 文件改动清单

| 文件 | 变更 |
| --- | --- |
| `queue/QueueBackend.java`（新增） | 队列后端接口 + `record Entry(String id, String payload)`；统一 `ensureReady/enqueue/take/ack/enqueueRetry/peekRetries/removeRetry/requeue/deadLetter` |
| `queue/RedisStreamQueue.java`（新增） | Spring Data Redis `StreamOperations<String,String,String>` 实现，精确落地上表全部命令；`hasBusyGroup()` 沿异常 cause 链识别 BUSYGROUP |
| `queue/RedisListQueue.java`（新增） | 阶段 1 List 实现抽取为回退后端，仅在 `AGENT_QUEUE_MODE=list` 启用 |
| `queue/RedisQueueService.java`（改写） | 保留幂等/限频门面职责，按 `queueMode` 选择后端并校验取值（非法值启动即抛 `IllegalArgumentException`） |
| `queue/AgentWorker.java`（改写） | 启动时 `queue.ensureReady()`（失败 fail-closed 拒绝启动）；消费者名对齐 Python；新增 `handleEntry(Entry)` 保证成功/重试/死信一律 ACK 原 Stream ID；`drainRetries` 改用 Entry.id 做 `XDEL` |
| `config/AgentProperties.java` | 新增 `queueMode`、`streamKey`、`streamGroup`、`retryStreamKey`、`deadLetterStreamKey` 及 10 个 getter/setter |
| `resources/application.yml` | 新增 `AGENT_QUEUE_MODE`、`STREAM_KEY`、`STREAM_GROUP`、`RETRY_STREAM_KEY`、`DEAD_LETTER_STREAM_KEY` 环境变量映射；List 键保留并标注仅回退生效 |
| `pom.xml` / `README.md` | 描述与启动文档更新为阶段 2 口径 |
| `src/test/.../RedisStreamQueueTest.java`（新增） | 6 项 Mockito 精确断言：默认键、XGROUP MKSTREAM/BUSYGROUP、XADD 字段、XREADGROUP 参数、XACK/retry/range/XDEL/dead_letter、queueMode 切换与校验 |
| `src/test/.../AgentWorkerStreamContractTest.java`（新增） | 3 项离线语义用例：成功 ACK、OutboundError 3 次重试携带 `_cached_reply` 后死信且每次 ACK、到期重投 |
| `src/test/.../StreamContractAlignmentTest.java`（新增） | 跨语言源码断言：Python `config.py`/`main.py`/`worker.py` 与 Java `application.yml` 的键名/消费组/字段/环境变量一致 |

## 4. 验证结果

| 项 | 结果 |
| --- | --- |
| `mvn -f ai-agent/spring-boot/pom.xml test` | **14/14 通过**（阶段 1 的 4 项 + 阶段 2 新增 10 项） |
| `mvn -f ai-agent/spring-boot/pom.xml package` | 成功，34MB 可执行 jar（已 gitignore） |
| Python 侧 `pytest -q ai-agent/src/tests` | **61 passed**，无回归 |
| 21 道项目守卫 | 全绿 |
| 默认 Stream 模式真机探针（本机 Redis 3.0.504，8094） | 按预期 **fail-closed**：`ERR unknown command 'XGROUP'` 导致 ApplicationRunner 失败、进程退出；无静默降级 |
| `AGENT_QUEUE_MODE=list` 回退探针（8094，Redis 3.0.504） | GET echostr 解密返回明文；同 `MsgId` 两次回调均 `success`（1053ms <5s）、幂等键 TTL=86400；Worker 消费后 inbox/processing/retry/dead_letter 均为 0 |

> **真机 Stream 验收边界**：本机无 Redis ≥5.0/Docker，无法真机跑 `XGROUP/XREADGROUP`；Stream 命令与字段已由 Mockito 精确断言 + 跨语言契约断言钉死。切换到 Redis 7 后执行 `redis-cli -n 0 XINFO GROUPS agent:inbox` 即可确认消费组建立，并用 Python 版与 Java 版互发/互消费一条消息做互通验收。

## 5. 启动方式

```bash
export CORP_ID=ww... AGENT_ID=1000002 TOKEN=... ENCODING_AES_KEY=...
export DEFAULT_TENANT_ID=1 AGENT_API_HMAC_KEY=...
export REDIS_HOST=127.0.0.1 REDIS_PORT=6379 REDIS_DB=0
export AGENT_QUEUE_MODE=stream      # 默认，可省略
java -Dfile.encoding=UTF-8 -jar ai-agent/spring-boot/target/agent-spring-boot-0.1.0-SNAPSHOT.jar
```

与 Python 版同为 8093 端口（二选一启动），nginx `location ^~ /agent/` 与企微回调 URL 无需改动。

## 6. 已知边界与后续

- `AGENT_QUEUE_MODE=list` 与 Python Stream 队列**不互通**，仅限本机老 Redis 单侧调试；生产必须 `stream`。
- 阶段 2 未包含 LLM 意图增强、管理端运营 API、企微真实凭据与 WP8 影子模式；按推进计划继续。
- Stream 长跑可后续补 `XADD ... MAXLEN ~` 与 PEL `XAUTOCLAIM`（当前与 Python 版保持一致，暂不引入）。
