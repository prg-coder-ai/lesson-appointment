# 智能客服 Agent（lesson-appointment / ai-agent）

企业微信 / 个人微信家长答疑智能助手：**Python Agent + 现网 Java 只读问答 API**。回调验签解密后异步入队，经 Java 只读端点查询教师、排期与绑定核验结果并答复；无法回答或涉及请假/调课/投诉/报名时转人工并双通道提醒教务坐席。Web 运营台类比 classroom 并入管理端 `frontend/admin.html`（`agent-ops.html`）。

- 服务运行与配置详见：[`src/README.md`](src/README.md)（WP4/WP5 现状口径）、[`src/.env.example`](src/.env.example)
- 设计方案：[`docs/智能客服Agent设计方案-v1.1-20261223-2152-小伴.md`](docs/智能客服Agent设计方案-v1.1-20261223-2152-小伴.md)
- 架构评审：[`docs/智能客服Agent方案架构评审意见-20261223-2144-小伴.md`](docs/智能客服Agent方案架构评审意见-20261223-2144-小伴.md)
- 推进计划：[`docs/智能客服Agent推进计划-20261224-0003-小伴.md`](docs/智能客服Agent推进计划-20261224-0003-小伴.md)
- 阶段代码说明与准出评审：`docs/WP1~WP7-代码说明-*.md`（WP7 = 阶段 0 离线准出 Go）

## 一、目录结构

```
ai-agent/
├── README.md                 # 项目总览（本文件，WP4/WP5 口径）
├── docs/                     # 评审、方案 v1.1、推进计划、WP1~WP7 代码说明、评测模板
└── src/
    ├── app/
    │   ├── main.py           # FastAPI 回调入口：/agent/wecom/callback、/health
    │   ├── crypto.py         # 企微恒定时间验签 + 32 字节 PKCS7 解密
    │   ├── redis_client.py   # Redis 强依赖（幂等 / Stream / 词典缓存 / nonce）
    │   ├── worker.py         # 异步 Worker：XREADGROUP、重试、死信、4D 清理
    │   ├── adapter/          # java_query.py（7 个 HMAC 只读端点）+ dict_cache.py
    │   ├── channel/wecom.py  # 企微出站 app/kf + 1C 双通道提醒 + system JWT
    │   ├── core/             # session.py（两轮澄清）+ content_store.py（4D 加密与清理）
    │   ├── db.py             # 仅连 agent_center，不直连业务库
    │   ├── binding.py / identity.py / tools.py / handler.py
    │   └── nlu.py / llm.py / models.py / config.py
    ├── tests/                # 61 项全离线 pytest（含 WP5 回调链、WP7 八项硬指标）
    ├── sql/agent_schema.sql  # 仅 agent_center DDL
    ├── .env.example          # 配置模板（真实凭据不入库）
    └── requirements.txt
```

> Python 侧不持有 `AES_KEY` / `HMAC_KEY`；业务库只读与 `user.name` 解密、周期排期展开、脱敏出参白名单全部由现网 Java 服务负责。WP4 已移除 `repository.py`、演示数据与公网绑定接口。

## 二、快速开始

```powershell
cd src
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env   # 填入真实凭据，Redis 必需
uvicorn app.main:app --host 0.0.0.0 --port 8093
python -m app.worker          # 另一个进程：消费 agent:inbox
```

无企微凭据时可直接跑离线契约测试（不连企微 / Redis / MySQL / LLM）：

```powershell
cd src
python -m pytest -q tests     # 61 passed
```

阶段 0 全量门禁（WP7 口径）：`pytest 61/61` + 全量 308 个 Java 源文件 `javac` 0 错误 + 前端构建 + 21 道守卫全绿；8 项硬指标见 [`docs/WP7-代码说明-20261224-0405-小伴.md`](docs/WP7-代码说明-20261224-0405-小伴.md)。

## 三、技术栈与能力边界

| 层次 | 选型 |
| --- | --- |
| 后端框架 | Python 3.11–3.13 + FastAPI + Uvicorn |
| 消息接入 | 企业微信回调（验签 + AES 加解密 + `MsgId` Redis 幂等 + Stream 异步） |
| 智能层 | 动态词典规则引擎 + LLM 意图/槽位增强（temperature=0、脱敏、两轮澄清上限） |
| 数据出口 | Java `AgentQueryController` 7 个 HMAC 只读端点；Python 仅 `agent_center` 读写 |
| 通知与留存 | 1C 企微应用消息 + 8090 站内留痕；4D 原文 AES-GCM 加密与可配留存清理 |

- **自动答复**：教师检索、公共排期、已审核绑定的子女个人安排。
- **自动转人工**：请假/调课/投诉/报名、两轮澄清未收敛、查询失败或词典降级；均落 `handoff_ticket` 并触发 1C 提醒。
- **不做**：在线缴费/签约、自动修改排期；Agent 对业务库严格只读。

## 四、后续路线

阶段 0（WP0~WP7）已完成离线准出 Go。待企微主体凭据（`corp_id/agent_id/Token/EncodingAESKey/回调域名/应用消息权限`）与教务坐席名单到位后进入灰度放量：WP8 影子模式（建议答复人工对照，抽样 ≥200 条、意图准确率 ≥85%、事实错误 0）→ WP9 辅助回复 + 绑定审核 → WP10 全量自动答疑 + 质检看板 → WP11 主动提醒 / 多语言 / 多校区。
