# 家长答疑 AI Agent（lesson-appointment / ai-agent）

教培机构家长答疑智能助手：接入企业微信 / 微信客服，自动识别家长问题，查询教师课程排期数据库并答复；请假、调课、投诉、报名等场景自动转人工工单。

- 设计依据：[`docs/家长答疑AI-Agent方案设计.md`](docs/家长答疑AI-Agent方案设计.md)
- 系统设计：[`docs/系统设计说明书.md`](docs/系统设计说明书.md)
- 环境搭建：[`docs/组合A-Python开发环境安装指南.md`](docs/组合A-Python开发环境安装指南.md)
- 评测模板：[`docs/模型评测集模板.xlsx`](docs/模型评测集模板.xlsx)

## 一、目录结构

```
ai-agent/
├── README.md                     # 项目总览（本文件）
├── docs/                         # 设计与文档
│   ├── 家长答疑AI-Agent方案设计.md   # 总体方案：架构、数据模型、意图、安全合规、分期计划
│   ├── 系统设计说明书.md             # 模块级设计：职责、接口、流程、与代码映射
│   ├── 组合A-Python开发环境安装指南.md # 从零安装、回调联调、常见问题
│   └── 模型评测集模板.xlsx          # 模型评测用例、指标口径、自动汇总
└── src/                          # 程序骨架（Python + FastAPI）
    ├── app/
    │   ├── config.py             # 配置读取（环境变量 / .env）
    │   ├── models.py             # 领域结构：槽位、识别结果、排期记录、回复
    │   ├── crypto.py             # 企业微信签名校验与 AES 加解密
    │   ├── db.py                # 业务库只读 + Agent 自有库读写连接辅助
    │   ├── repository.py         # 业务库数据访问层（只读 SQL，未启用回退演示数据）
    │   ├── nlu.py                # 意图分类 + 槽位抽取（LLM 优先，规则引擎兜底）
    │   ├── llm.py                # 大模型适配层（OpenAI 兼容、脱敏、JSON 契约、异常兜底）
    │   ├── identity.py           # 微信身份 → 绑定子女（读取绑定表 + 演示兜底）
    │   ├── binding.py            # 绑定写入 / 解绑 / 冲突改绑（Agent 自有库）
    │   ├── tools.py              # 只读查询工具 + 转人工工单
    │   ├── handler.py            # 会话编排：识别 → 查询 → 模板回复 → 转人工
    │   └── main.py               # FastAPI 入口：回调、绑定接口、/health
    ├── tests/
    │   ├── test_smoke.py         # 冒烟测试
    │   ├── test_repository_db.py # 业务库数据层离线测试
    │   ├── test_identity.py      # 身份解析离线测试
    │   ├── test_binding.py       # 绑定服务流程离线测试
    │   └── test_nlu_llm.py       # 大模型路径与规则兜底离线测试
    ├── sql/schema_readonly.sql   # 业务库只读表结构/视图参考
    ├── sql/agent_schema.sql       # Agent 自有库 DDL（绑定/工单/日志）
    ├── .env.example              # 配置模板
    ├── requirements.txt
    └── .gitignore
```

## 二、快速开始

```powershell
cd src
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env   # 填入企业微信配置
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
pytest -q
```

- 接口文档：<http://127.0.0.1:8000/docs>
- 健康检查：<http://127.0.0.1:8000/health>

## 三、技术栈

| 层次 | 选型 |
|---|---|
| 后端框架 | Python 3.11–3.13 + FastAPI + Uvicorn |
| 消息接入 | 企业微信回调（签名校验 + AES 加解密） |
| 智能层 | 规则引擎意图/槽位抽取，大模型（OpenAI 兼容协议）可选增强 |
| 数据层 | 业务排期库只读账号 + 参数化 SQL；Agent 自有库承载绑定/工单/日志读写；未配置时回退演示数据 |
| 缓存/幂等 | Redis（可选，未启用时跳过） |
| 测试 | pytest + FastAPI TestClient |

## 四、核心能力边界

- 自动答复：教师课表、课程时间地点、子女已报课程安排（身份校验后）。
- 自动转人工：请假、调课、换班、投诉、报名咨询、未识别问题。
- 不做：在线缴费/签约、自动修改排期；Agent 对业务库只读，不回写。

## 五、后续路线

1. 数据层只读 SQL 已对齐现网 `lesson_appointment` 表结构；配置只读账号后置 `DB_ENABLED=true` 接入排期库。
2. 家长—学生 1:N 绑定：绑定表落 Agent 自有库，企业微信侧校验；绑定/解绑/冲突改绑接口已就位，待真实建库接线与回调身份透传。
3. 大模型适配层已就位（LLM 优先、规则兜底、词典校验与脱敏）；待接真实模型联调并按评测集校准。
4. 补齐企业微信发送消息 API 与人工工单后台。
5. 按评测集模板完成候选模型对比，分期上线（影子模式 → 辅助回复 → 自动答疑）。
