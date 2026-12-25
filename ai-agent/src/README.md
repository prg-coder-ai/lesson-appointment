# 智能客服 Agent 服务（Python + FastAPI，WP4/WP5 现状）

面向企业微信群 / 个人微信家长提问的智能客服：回调验签解密后异步入队，经 Java 只读问答 API 查询业务事实并答复；无法回答或涉及变更/投诉时转人工并双通道提醒教务坐席。

> **架构口径（WP4 起）**：Python Agent + 现网 Java 只读问答 API；API 调用 + 只读控制。
> Python **不直连 `lesson_appointment` 业务库**、**不持有 `AES_KEY` / `HMAC_KEY`**；只读写自有库 `agent_center`（绑定、工单、留痕、会话），业务事实一律经 Java `/api/v1/agent/query/*`（HMAC 鉴权）获取。
> Web 运营台类比 classroom 并入管理端 `frontend/admin.html`（`agent-ops.html`）。
>
> 设计依据见 `ai-agent/docs/智能客服Agent设计方案-v1.1-20261223-2152-小伴.md`、推进计划与 WP1~WP7 代码说明；环境契约见 [`.env.example`](.env.example)。

## 一、目录结构

```
src/
├── app/
│   ├── main.py                 # FastAPI 入口：/agent/wecom/callback（GET 验 echostr / POST 入队）、/health
│   ├── config.py               # 配置项读取（环境变量 / .env，含 3B 多应用 CALLBACK_CHANNELS）
│   ├── crypto.py               # 企微恒定时间验签 + AES-256-CBC 解密（32 字节 PKCS7）
│   ├── redis_client.py         # Redis 连接池；回调幂等与 Stream 强制依赖
│   ├── worker.py               # 异步 Worker：XREADGROUP 消费、3 次指数退避、死信、定时 4D 清理
│   ├── adapter/
│   │   ├── java_query.py       # 7 个 Java 只读端点 HMAC 签名客户端（显式 tenant_id、Result.code=200 解包）
│   │   └── dict_cache.py       # NLU 动态词典缓存（Redis TTL 300s + 本地 60s 兜底 + invalidate）
│   ├── channel/wecom.py        # 企微 access_token、app/kf 出站、1C 双通道提醒、system JWT
│   ├── core/
│   │   ├── session.py          # 多轮澄清状态（两轮上限）
│   │   └── content_store.py    # 4D 原文 AES-256-GCM 加密落库与留存清理
│   ├── db.py                   # 仅连 agent_center（绑定/工单/留痕/会话）
│   ├── models.py               # 领域结构：槽位、识别结果、排期记录、回复
│   ├── nlu.py / llm.py         # 动态词典规则引擎 + LLM 意图/槽位增强（temperature=0、脱敏）
│   ├── identity.py             # 已审核绑定 → 子女 UUID 列表（未审核/缺配置返回空）
│   ├── binding.py              # 2C 绑定：UUID + <hmac>:<aes> 复合手机号，pending_audit 起步
│   ├── tools.py                # 只读查询工具 + handoff_ticket 工单落库 + message_log 哈希摘要
│   └── handler.py              # 会话编排：识别 → 查询 → 模板回复 → 转人工
├── tests/
│   ├── conftest.py             # 全局禁用 Redis，保证 pytest 完全离线
│   ├── test_wp5_pipeline.py    # 回调验签/解密/幂等/限频、Worker、1C 双通道、4D 清理
│   ├── test_wp7_contract.py    # WP7 八项硬指标离线契约（含 Node DOM 桩验证菜单显隐）
│   └── test_*.py               # 绑定/身份/Java 适配器/NLU/冒烟/存储 离线用例
├── sql/agent_schema.sql        # 仅 agent_center DDL（parent_binding / binding_audit / handoff_ticket / message_log / message_content / agent_session）
├── .env.example                # 配置模板（真实凭据不入库）
├── requirements.txt
└── .gitignore
```

> WP4 已删除 `repository.py`、`sql/schema_readonly.sql` 与 `tests/test_repository_db.py`；代码中无演示教师/课程常量，无业务库连接串。

## 二、环境要求

| 项 | 要求 | 说明 |
| --- | --- | --- |
| Python | 3.11–3.13 | 依赖见 `requirements.txt` |
| Redis | **必需**（`SET NX EX` 幂等 + `XADD`/`XREADGROUP` Stream + 字典缓存 + nonce） | 回调时 Redis 不可用返回 503 让企微重试，不允许关闭幂等或回退内存 |
| MySQL | 仅 `agent_center` | `AGENT_DB_ENABLED=false` 时身份解析返回空、工单不落库但标记 handoff；启用需 `agent_app` 仅 `agent_center` DML 权限 |
| Java booking-api | 8081 | 提供 7 个 HMAC 只读端点与管理端 config，Python 侧需 `AGENT_API_HMAC_KEY` 与 `DEFAULT_TENANT_ID` |
| 消息中心 | 8090 | 1C 通道 B 站内留痕，best-effort；失败不阻断企微推送 |

## 三、安装与启动

```powershell
cd ai-agent/src
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env   # 填入真实凭据，.env 不入库
```

启动回调入口（默认 8093）与异步 Worker（**两个进程**）：

```powershell
uvicorn app.main:app --host 0.0.0.0 --port 8093
python -m app.worker
```

- 接口文档：<http://127.0.0.1:8093/docs>
- 健康检查：<http://127.0.0.1:8093/health>
- 回调路径：`/agent/wecom/callback`（保留 `/callback` 兼容别名）；nginx `location ^~ /agent/` → `127.0.0.1:8093`

## 四、无企业微信凭据时的测试（61 项全离线）

```powershell
cd ai-agent/src
python -m pytest -q tests
```

`tests/conftest.py` 全局 `settings.redis_enabled=False`，Redis / Java / MySQL / 企微 / LLM 均由内存桩或源码契约断言替代：

| 层 | 无企微时的替代方式 |
| --- | --- |
| 验签与解密 | 自生成随机 32B base64 `EncodingAESKey` + `TOKEN`，调 `crypto.encrypt()` / `make_signature()` 造真实格式加密 XML（32 字节 PKCS7） |
| 回调端点 | FastAPI `TestClient` + `FakeRedis`：验证 echostr、`MsgId` 幂等、限频、413、503、XADD 失败回滚幂等键、<5s 返回 |
| Worker / 1C / 4D | `worker.process_message(payload, send_reply=..., notify_handoff=...)` 注入出站函数；`wecom._send_app_message` / `notify_inbox` 可 monkeypatch |
| Java 只读契约 | 打桩 `adapter/java_query._post` 核验签名头与 `tenant_id`；Java 侧另跑 21 道守卫 + 全量 `javac` + MySQL 事务内探针 |
| 菜单显隐 | Node DOM 桩执行 `frontend/js/public/feature-flags.js`，验证 `enabled` 收敛 |

**仍需真实企微才能验证的边界**：企微后台回调域名连通性与真实报文字段、`qyapi.weixin.qq.com` 的 access_token / 应用消息 / 微信客服消息返回码与限频、真实教务坐席 userid 与 8090 站内信投递。凭据到位后进入 WP8 影子模式（只产出建议答复、不自动发送；准出：抽样 ≥200 条、意图准确率 ≥85%、事实错误 0）。

## 五、关键契约（WP4/WP5 冻结口径）

- **只读出口**：Java `AgentQueryController` 7 个 HMAC 端点（`teachers` / `public-schedule` / `student-schedule` / `teacher-profile` / `verify-guardian` / `dict` / `query/retention-config`），头 `X-Agent-Key/Timestamp/Nonce/Signature/Tenant-Id`，签名串 `timestamp\nnonce\nrawBody`，±300s，Redis `SET agent:hmac:nonce:<sha256(nonce)> NX EX 600`。Python 签名须逐字节对齐；`DEFAULT_TENANT_ID<=0` 拒绝查询并转人工。
- **回调闭环**：恒定时间验签 + ±300s + 32 字节 PKCS7 + `receive_id` 校验；`MsgId` 从解密明文 XML 取，Redis `SET NX EX 86400` 幂等；`XADD agent:inbox` 只传 `corp_id/agent_id` 定位渠道，不落渠道 secret；XADD 失败必须 DEL 幂等键；30 次回调最慢 <5s 返回 `success`。
- **3B 多应用**：`CALLBACK_CHANNELS` 按 `<corp_id>:<agent_id>` 映射租户与凭据；生产由 `sys_tenant_agent_config` 下发。
- **2C 绑定**：`parent_binding.student_id VARCHAR(36)` UUID + `guardian_phone <hmac>:<aes>`，`verified=0, bind_source='pending_audit'`；审核经 Java `/api/v1/agent/verify/guardian` 核对手机号后置 `admin_audit`。公网不暴露绑定写/查接口。
- **1C 双通道**：企微应用消息（`WECOM_AGENT_USERIDS` / `WECOM_AGENT_USERIDS_BY_TENANT`）+ 8090 `/api/v1/messages/system` HS512 system JWT 站内留痕（`MESSAGE_CENTER_JWT_SECRET` 独立注入），站内失败不阻断企微推送，缺配置返回 `skipped_config`。
- **4D 留存**：原文经独立 `AGENT_CONTENT_ENCRYPT_KEY`（32B base64 AES-GCM）加密存 `message_content`；生效天数优先级 租户 `message_retention_days` > 平台 `sys_system_config.agent.message.retention.days`（默认 90）> 90；配置不可用时 fail-closed 跳过清理，只删 `message_content`，保留 `message_log` 摘要与审计。

## 六、常见问题

| 问题 | 处理 |
| --- | --- |
| 回调验证失败 | 核对 `TOKEN` / `EncodingAESKey`（企微 PKCS7 是 32 字节分组）与 `receive_id`；确认时间戳偏差 ≤300s |
| 回调返回 503 | Redis 不可用（幂等/Stream 强制依赖），恢复后企微会自动重试；不允许关闭幂等 |
| 所有问题都转人工 | `DEFAULT_TENANT_ID<=0`、Java 只读 API 不可达、词典降级或两轮澄清未收敛均 fail-closed 转人工，先查 `JAVA_API_BASE_URL` / `AGENT_API_HMAC_KEY` / Redis |
| 追问个人安排为空 | 2C 绑定未审核通过（`verified=0`），需在管理端「智能客服 → 绑定审核」核对手机号 |
| 站内留痕未送达 | `MESSAGE_CENTER_JWT_SECRET` 或 `MESSAGE_CENTER_INBOX_USERIDS` 未配置；该项 best-effort，不阻断企微提醒 |
| 中文乱码 | 终端与文件统一 UTF-8；回调 XML 解密后按 UTF-8 解析 |
