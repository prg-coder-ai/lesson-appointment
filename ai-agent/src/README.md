# 家长答疑 Agent 演示工程（组合 A：Python + FastAPI）

教培机构家长答疑 AI Agent 的最小可运行骨架：企业微信回调接入、身份解析、意图/实体识别、只读排期查询、转人工工单。

> 对应方案文档：《家长答疑AI-Agent方案设计.md》11.4 节；环境搭建见《组合A-Python开发环境安装指南.md》。

## 一、目录结构

```
src/
├── app/
│   ├── __init__.py
│   ├── config.py        # 配置读取（环境变量 / .env）
│   ├── models.py        # 领域结构：槽位、识别结果、排期记录、回复
│   ├── crypto.py        # 企业微信签名校验与 AES 加解密
│   ├── db.py            # 只读数据库连接与参数化查询辅助
│   ├── repository.py    # 数据访问层（DB 启用走只读 SQL，否则回退演示数据）
│   ├── nlu.py           # 意图分类 + 实体抽取（规则引擎，LLM 可选增强）
│   ├── identity.py     # 外部联系人 → 家长 → 子女
│   ├── tools.py         # 只读查询工具 + 转人工工单
│   ├── handler.py       # 会话编排：识别 → 查询 → 模板回复 → 转人工
│   └── main.py          # FastAPI 入口：/callback 回调、/health 健康检查
├── tests/
│   ├── __init__.py
│   ├── test_smoke.py    # 冒烟测试
│   └── test_repository_db.py  # 数据层离线测试（桩连接）
├── sql/
│   └── schema_readonly.sql  # 只读库表结构/视图参考
├── .env.example         # 配置模板（复制为 .env 填写）
├── requirements.txt
└── .gitignore
```

## 二、环境要求

- Windows 10/11（或 Linux/macOS）
- Python 3.11–3.13
- 可选：Redis（不启用时跳过消息幂等缓存）

## 三、安装与运行

### 1. 创建虚拟环境并安装依赖

```powershell
# 在 src 目录下
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

> PowerShell 若提示脚本被禁用：`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

### 2. 配置环境变量

```powershell
Copy-Item .env.example .env
```

编辑 `.env`，填入企业微信 `CORP_ID / AGENT_ID / SECRET / TOKEN / ENCODING_AES_KEY`。

### 3. 启动服务

```powershell
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

- 接口文档：<http://127.0.0.1:8000/docs>
- 健康检查：<http://127.0.0.1:8000/health>

### 4. 运行测试

```powershell
pytest -q
```

## 四、联调步骤（企业微信回调）

1. 开发期用内网穿透（ngrok / cpolar）把 8000 端口暴露为公网 HTTPS。
2. 企业微信管理后台 → 自建应用 → 接收消息，填写：
   - URL：`https://<穿透地址>/callback`
   - Token、EncodingAESKey：与 `.env` 一致。
3. 后台发起回调验证，`GET /callback` 校验签名并解密 `echostr` 后原样返回，验证通过。
4. 家长发送消息，`POST /callback` 接收解密后进入 `handler.handle()` 处理。
5. 应用可信 IP 中添加本机公网出口 IP，否则发送消息接口会被拒绝。

## 五、当前演示数据

| 教师 | 科目 | 校区 | 演示课程 |
|---|---|---|---|
| 张桂兰 | 围棋 | 中关村 | 少儿围棋提高班、围棋初级班 |
| 王芳 | 围棋 | 中关村 | 围棋初级班 |
| 王磊 | 书法 | 望京 | 硬笔书法班 |

家长映射：`wu_001` → 小明；`wu_002` → 小红。排期为演示固定日期；`DB_ENABLED=false` 时使用本演示数据兜底，接入真实排期库后可移除内存档案。

## 六、典型问答链路

| 家长提问 | 识别意图 | 处理 |
|---|---|---|
| 张老师这周有课吗？ | teacher_schedule | 查教师本周课表，模板回复 |
| 围棋提高班周几上？ | course_schedule | 查课程排期 |
| 我家孩子这周末上什么课？ | my_schedule | 身份校验后返回子女安排 |
| 王老师的课什么时候？ | teacher_schedule（重名） | 列出王芳/王磊候选，澄清选择 |
| 下周想请一次假 | change_request | 生成工单转人工 |
| 老师拖堂太久 | complaint | 安抚 + 高优先级工单 |
| 附近有什么好吃的 | unknown | 引导业务问题，必要时转人工 |

## 七、接入真实系统时的扩展点

1. **数据层**：只读账号 + 参数化 SQL 已对齐现网 `user/course/course_schedule/booking/appointment`（`db.py` / `repository.py`，参考 `sql/schema_readonly.sql`）；在 `.env` 置 `DB_ENABLED=true`、填入只读账号即可启用；本地↔UTC 换算待会话上下文层补齐。
2. **身份绑定**：`identity.py` 接入外部联系人手机号绑定与子女/报名关系校验。
3. **大模型增强**：在 `nlu.py` 中接入 OpenAI 兼容 SDK 做意图/槽位抽取；规则引擎作为兜底。
4. **消息发送**：`main.py` 中补齐企业微信发送消息 API 调用，回复 `reply.text`。
5. **工单后台**：`tools.py` 工单写入工单库，对接人工 Web 台排队与通知。
6. **评测**：按《模型评测集模板》录入用例，对比候选模型准确率、合法率与幻觉率。

## 八、常见问题

| 问题 | 处理 |
|---|---|
| 回调验证失败 | 核对 Token / EncodingAESKey；检查签名与解密逻辑是否按官方 Demo 实现 |
| 接口不可达 | 确认穿透运行、端口正确、公网地址可访问 |
| 发消息被拒 | 把本机公网出口 IP 加入应用可信 IP 列表 |
| 中文乱码 | 终端与文件统一 UTF-8；复杂 JSON 落文件传参，不内联 |
