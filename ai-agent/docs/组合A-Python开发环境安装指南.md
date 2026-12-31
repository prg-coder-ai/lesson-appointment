# 组合 A：Python 开发环境从零安装指南（Windows，WP4/WP5/WP7 现状）

> 适用方案：智能客服 Agent v1.1（企业微信群 / 个人微信提问 + 现网 Java 只读问答 API + 无法回答转人工双通道提醒）。
> 组合构成：Windows 10/11 + PowerShell 7 + Python 3.12 + FastAPI/Uvicorn + VS Code + Redis（Docker 或 WSL2）+ Apifox + Git；大模型走云端 API，开发期用内网穿透暴露回调。
>
> **架构口径（WP4 起）**：Python Agent **不直连 `lesson_appointment` 业务库**、**不持有 `AES_KEY` / `HMAC_KEY`**；只连自有库 `agent_center`（绑定/工单/留痕/会话），业务事实一律经 Java `/api/v1/agent/query/*`（独立 `AGENT_API_HMAC_KEY` 鉴权）获取；Redis 为强依赖（幂等、Stream、字典缓存、nonce）。
>
> 配套文档：《智能客服Agent设计方案-v1.1-20261223-2152-小伴.md》、《智能客服Agent推进计划-20261224-0003-小伴.md》、[`src/README.md`](../src/README.md) 与 [`src/.env.example`](../src/.env.example)。

---

## 0. 安装顺序与工具清单

### 0.1 建议安装顺序

```
Git → Python → VS Code + 插件 → 项目虚拟环境与依赖
→ Redis（必需）→ 现网 Java booking-api 8081 / 消息中心 8090 可达
→ Apifox → 内网穿透 → 企业微信后台配置 → 回调与 Worker 双进程跑通
```

> **无企业微信凭据时也能从零验证**：先按第 10 节跑 61 项全离线 pytest，不需要穿透、企微、Redis、Java 或 MySQL。

### 0.2 工具清单

| 软件 | 建议版本 | 用途 | 安装方式 |
|---|---|---|---|
| Git | 最新稳定版 | 代码版本管理 | 官方安装包 |
| Python | 3.12（兼容 3.11–3.13） | Agent 运行时 | python.org 安装包 |
| VS Code | 最新稳定版 | 编辑器 | 官方安装包 |
| Redis | 7.x | **强依赖**：`MsgId` 幂等、Stream 队列、字典缓存、HMAC nonce | Docker / WSL2 / Windows 原生 |
| Apifox（或 Postman） | 最新版 | 接口调试、回调验证 | 官方安装包 |
| Docker Desktop（可选） | 最新版 | 容器化跑 Redis | 官方安装包（WSL2 后端） |
| 内网穿透工具 | ngrok / cpolar / frp | 开发期把本地服务暴露为公网 HTTPS | 官网下载 |
| MySQL（仅自有库） | 8.4 | `agent_center` 绑定/工单/留痕/会话 | 本地或现网实例 |

**现网依赖（无须在本机重装，只需网络可达）**：Java booking-api `8081`（7 个 HMAC 只读端点 + `/api/v1/agent/config`）、消息中心 `8090`（1C 通道 B 站内留痕，best-effort）。

### 0.3 前置检查

打开 PowerShell 7（或 Windows Terminal），先确认系统环境；已安装的版本可跳过对应步骤。

```powershell
git --version
python --version
code --version
docker --version
redis-cli --version
```

---

## 1. 安装 Git

1. 前往 Git 官网下载 Windows 安装包（64-bit Git for Windows Setup）。
2. 安装时保持默认选项即可，注意：
   - 默认编辑器建议选 VS Code；
   - 终端路径默认「Git Bash 或 Windows 命令行」均可；
   - 行尾换行选默认 `Checkout Windows-style, commit Unix-style`（配合仓库 `core.autocrlf=true`）。
3. 安装完成后重启 PowerShell，验证：

```powershell
git --version
```

4. 配置身份（首次使用）：

```powershell
git config --global user.name "你的姓名"
git config --global user.email "你的邮箱"
```

---

## 2. 安装 Python 3.12

### 2.1 下载安装

1. 前往 [python.org/downloads](https://www.python.org/downloads/) 下载 Windows installer (64-bit)，版本选 3.12.x。
2. 运行安装包，**务必勾选**：
   - `Add python.exe to PATH`（加入环境变量）；
   - 建议勾选 `Disable path length limit`（解除路径长度限制）。
3. 点击 `Install Now` 完成安装。

### 2.2 验证安装

重启 PowerShell，执行：

```powershell
python --version
pip --version
```

应分别输出 Python 版本与 pip 版本号。若提示「找不到命令」，检查 PATH 是否配置，重新安装并勾选 Add to PATH。

### 2.3 升级 pip（可选但建议）

```powershell
python -m pip install --upgrade pip
```

### 2.4 虚拟环境说明

- 本指南使用 Python 内置 `venv`，无需额外安装；
- 也可使用 `uv`（更快的依赖管理工具），按官网说明安装后替代 venv 命令。

---

## 3. 安装 VS Code 与插件

### 3.1 安装 VS Code

1. 前往 [code.visualstudio.com](https://code.visualstudio.com/) 下载 Windows 安装包并安装。
2. 安装时建议勾选「添加到 PATH」「将代码操作添加到右键菜单」。

### 3.2 推荐插件

打开 VS Code → 扩展面板（`Ctrl+Shift+X`），搜索并安装：

| 插件 | 用途 |
|---|---|
| Python（Microsoft） | Python 语言支持、调试、运行 |
| Pylance | 类型检查与智能提示 |
| Git Graph / GitLens | 提交记录可视化 |
| Docker | 容器管理（如使用 Docker） |
| YAML / JSON | 配置文件语法支持 |

### 3.3 打开项目文件夹

工程代码位于 `D:\2026\lesson-appointment\ai-agent\src`，在 VS Code 中「文件 → 打开文件夹」选择该目录。

---

## 4. 初始化项目与虚拟环境

### 4.1 目录结构（WP4/WP5/WP7 真实结构）

```
src/
├── app/
│   ├── main.py                 # FastAPI 入口：/agent/wecom/callback（GET 验 echostr / POST 入队）、/health；保留 /callback 别名
│   ├── config.py               # 配置项读取（环境变量 / .env，含 3B CALLBACK_CHANNELS）
│   ├── crypto.py               # 企微恒定时间验签 + AES-256-CBC 解密（32 字节 PKCS7）
│   ├── redis_client.py         # Redis 连接池；幂等/Stream 强制依赖
│   ├── worker.py               # 异步 Worker：XREADGROUP 消费、3 次指数退避、死信、定时 4D 清理
│   ├── adapter/
│   │   ├── java_query.py       # 7 个 Java 只读端点 HMAC 签名客户端（显式 tenant_id）
│   │   └── dict_cache.py       # NLU 动态词典缓存（Redis TTL 300s + 本地 60s 兜底）
│   ├── channel/wecom.py        # 企微 access_token、app/kf 出站、1C 双通道提醒、system JWT
│   ├── core/
│   │   ├── session.py          # 多轮澄清状态（两轮上限）
│   │   └── content_store.py    # 4D 原文 AES-256-GCM 加密落库与留存清理
│   ├── db.py                   # 仅连 agent_center（绑定/工单/留痕/会话）
│   ├── models.py               # 领域结构：槽位、识别结果、排期记录、回复
│   ├── nlu.py / llm.py         # 动态词典规则引擎 + LLM 意图/槽位增强（temperature=0、脱敏）
│   ├── identity.py             # 已审核绑定 → 子女 UUID 列表
│   ├── binding.py              # 2C 绑定：UUID + <hmac>:<aes> 复合手机号，pending_audit 起步
│   ├── tools.py                # 只读查询工具 + handoff_ticket 工单落库 + message_log 哈希摘要
│   └── handler.py              # 会话编排：识别 → 查询 → 模板回复 → 转人工
├── tests/
│   ├── conftest.py             # 全局禁用 Redis，保证 pytest 完全离线
│   ├── test_wp5_pipeline.py    # 回调验签/解密/幂等/限频、Worker、1C、4D
│   ├── test_wp7_contract.py    # WP7 八项硬指标离线契约（含 Node DOM 桩验证菜单显隐）
│   └── test_*.py               # 绑定/身份/Java 适配器/NLU/冒烟/存储 离线用例
├── sql/agent_schema.sql        # 仅 agent_center DDL
├── .env.example                # 本地配置模板（复制为 .env，不提交 Git）
├── .gitignore
├── requirements.txt
└── README.md
```

> WP4 起已删除 `repository.py`、`sql/schema_readonly.sql` 与 `tests/test_repository_db.py`；代码中无演示教师/课程/家长数据，无业务库连接串。

### 4.2 创建虚拟环境

在项目根目录打开 PowerShell：

```powershell
python -m venv .venv
```

激活虚拟环境：

```powershell
# PowerShell
.venv\Scripts\Activate.ps1
```

> 若提示「脚本被禁用」，先执行一次（当前用户范围）：
>
> ```powershell
> Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
> ```
>
> 然后重新激活。激活成功后命令行前缀会显示 `(.venv)`。

### 4.3 依赖清单 `requirements.txt`

```txt
fastapi>=0.110
uvicorn[standard]>=0.29
pydantic>=2.6
pydantic-settings>=2.2
httpx>=0.27
redis>=5.0
pycryptodome>=3.20
python-multipart>=0.0.9
openai>=1.30
pymysql>=1.1.0
```

> `pymysql` 仅用于 `agent_center`；业务排期库不再由 Python 直连。

### 4.4 安装依赖

```powershell
pip install -r requirements.txt
```

离线单测额外需要 `pytest`（如虚拟环境中未自带）：

```powershell
pip install pytest
```

### 4.5 `.gitignore` 关键内容

```gitignore
.venv/
__pycache__/
*.pyc
.env
.idea/
.vscode/
*.log
```

---

## 5. 安装 Redis（强依赖）

### 方式一：Docker Desktop（推荐）

1. 前往 Docker Desktop 官网下载 Windows 安装包，安装时启用 WSL2 后端。
2. 启动 Docker Desktop，等待右下角状态变为 Running。
3. 拉取并启动 Redis 容器：

```powershell
docker run -d --name redis -p 6379:6379 redis:7
```

4. 验证连通：

```powershell
docker exec -it redis redis-cli ping
# 返回 PONG 即正常
```

### 方式二：WSL2 Ubuntu 原生安装

1. 启用 WSL2（管理员 PowerShell）：

```powershell
wsl --install
```

2. 进入 Ubuntu 后安装 Redis：

```bash
sudo apt update
sudo apt install redis-server -y
sudo service redis-server start
```

3. 验证：

```bash
redis-cli ping
```

### 方式三：Windows 原生（备选）

- 可使用 Memurai（Redis 兼容 Windows 版）或社区 Redis Windows 移植版；
- 生产环境不建议依赖 Windows 原生 Redis，优先 Docker 或 WSL2。

### 5.1 连接配置项

| 配置 | 默认值 | 说明 |
|---|---|---|
| `REDIS_ENABLED` | `true` | **不可关闭**；回调时 Redis 不可用返回 503 让企微重试，不允许回退内存 |
| `REDIS_HOST` | `127.0.0.1` | 本地开发 |
| `REDIS_PORT` | `6379` | Redis 端口 |
| `REDIS_PASSWORD` | 空 | 本地可不设；生产环境必须设置 |
| `REDIS_DB` | `0` | `MsgId` 幂等、Stream（`agent:inbox`/`agent:retry`/`agent:dead_letter`）、字典缓存、HMAC nonce |

> 仅运行离线 pytest 时，`tests/conftest.py` 会全局关闭 Redis，因此可不启动 Redis。

---

## 6. 安装 API 调试工具（Apifox / Postman）

1. 下载安装 Apifox（或 Postman、Insomnia，任选其一）。
2. 新建项目与两个环境：
   - `本地`：`http://127.0.0.1:8093`；
   - `公网回调`：内网穿透分配的 HTTPS 地址（见第 7 节）。
3. 预留接口：
   - `GET /agent/wecom/callback`：企业微信服务器回调验证（解密 `echostr` 返回明文）；
   - `POST /agent/wecom/callback`：接收家长消息（验签 → 解密 → `MsgId` 幂等 → `XADD agent:inbox` → 快速返回 `success`）；
   - `GET /health`：健康检查；
   - `/callback` 为兼容别名，指向同一处理函数。

---

## 7. 内网穿透：让回调公网可达

### 7.1 为什么需要

企业微信服务器需要主动访问你的回调 URL；`localhost` 无法被外部访问。开发期用内网穿透把本地端口映射为公网 HTTPS 地址；联调期建议直接部署到云服务器。

### 7.2 ngrok 步骤

1. 注册 ngrok 账号并下载 Windows 客户端。
2. 配置自动令牌：

```powershell
ngrok config add-authtoken <你的authtoken>
```

3. 启动本地服务后，暴露 8093 端口：

```powershell
ngrok http 8093
```

4. 控制台会分配一个公网地址，例如：

```
https://xxxx-xx-xx-xx-xx.ngrok-free.app
```

5. 验证：浏览器访问 `https://<公网地址>/health`，或在 Apifox 中请求该地址，确认能连通本地服务。

### 7.3 备选工具

| 工具 | 适用 |
|---|---|
| cpolar | 国内访问稳定，配置简单 |
| frp | 自有云服务器时自建穿透 |
| 云服务器直连 | 联调/生产环境，回调直接走公网 HTTPS |

> 注意：穿透地址每次重启可能变化；变更后需同步更新企业微信后台的回调 URL 与可信 IP 白名单。

---

## 8. 企业微信后台配置

### 8.1 创建应用 / 开通客服

1. 登录[企业微信管理后台](https://work.weixin.qq.com/)。
2. 「应用管理」中创建自建应用；或在「客户联系 → 微信客服」中开通客服账号。
3. 记录以下信息，填入本地 `.env`（**真实凭据尚未到位时全部保留配置项，不在代码中硬编码**）：

| 配置项 | 说明 |
|---|---|
| `CORP_ID` | 企业 ID（管理后台「我的企业」页） |
| `AGENT_ID` | 应用 AgentId |
| `SECRET` | 应用 Secret（注意保密，不提交 Git） |
| `TOKEN` | 回调签名校验 Token |
| `ENCODING_AES_KEY` | 43 位回调加解密密钥 |

> 3B 同租户多企微应用：用 `CALLBACK_CHANNELS` JSON 按 `<corp_id>:<agent_id>` 映射租户与凭据；生产由 `sys_tenant_agent_config` 下发。

### 8.2 配置「接收消息」服务器

1. 进入应用详情 → 「接收消息」→ 设置 API 接收。
2. 填写：
   - **URL**：`https://<穿透地址>/agent/wecom/callback`；
   - **Token**：与 `.env` 中 `TOKEN` 一致；
   - **EncodingAESKey**：随机生成或由后台辅助生成（43 位，base64 补 `=` 后为 32 字节）。
3. 后台发起回调验证；`GET /agent/wecom/callback` 通过恒定时间验签并解密 `echostr` 后原样返回明文，验证即通过。

### 8.3 可信 IP 白名单

- 在应用「企业可信 IP」中添加本机公网出口 IP（或联调服务器 IP）；
- 未加白名单时，调用企业微信发送消息接口会被拒绝。

### 8.4 客服入口

- 微信客服可生成客服链接 / 二维码，放入家长群公告；
- 家长点击进入后，消息通过回调进入本服务。

### 8.5 `.env` 关键配置

完整模板见 [`src/.env.example`](../src/.env.example)，以下为联调必需项（`.env` 不入库）：

```env
# 企业微信（离线联调可用自生成测试值；生产由 sys_tenant_agent_config 下发）
CORP_ID=wwxxxxxxxxxxxxxxxx
AGENT_ID=1000002
SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TOKEN=xxxxxxxxxxxxxxxx
ENCODING_AES_KEY=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
CALLBACK_CHANNELS=

# 内部服务鉴权（独立于现网 HMAC_KEY，须与 Java 侧 AGENT_API_HMAC_KEY 同值）
AGENT_API_HMAC_KEY=

# Java 只读问答 API（业务事实唯一出口）
JAVA_API_BASE_URL=http://127.0.0.1:8081
JAVA_API_KEY_ID=agent-core
JAVA_API_TIMEOUT=5.0
DEFAULT_TENANT_ID=1
TIME_ZONE=Asia/Shanghai

# 服务
APP_HOST=0.0.0.0
APP_PORT=8093

# Redis（强依赖）
REDIS_ENABLED=true
REDIS_HOST=127.0.0.1
REDIS_PORT=6379
REDIS_DB=0
REDIS_PASSWORD=

# 出站与 1C 提醒（凭据到位后填）
WECOM_SEND_MODE=app
WECOM_AGENT_USERIDS=
MESSAGE_CENTER_BASE_URL=http://127.0.0.1:8090
MESSAGE_CENTER_JWT_SECRET=
MESSAGE_CENTER_INBOX_USERIDS=

# 4D 原文加密（独立 32B base64 AES-GCM 密钥）
AGENT_CONTENT_ENCRYPT_KEY=

# Agent 自有库 agent_center（DDL 见 sql/agent_schema.sql）
AGENT_DB_ENABLED=false
AGENT_DB_HOST=127.0.0.1
AGENT_DB_PORT=3306
AGENT_DB_NAME=agent_center
AGENT_DB_USER=agent_app
AGENT_DB_PASSWORD=

# 大模型（OpenAI 兼容协议；留空则仅用规则引擎）
LLM_BASE_URL=
LLM_API_KEY=
LLM_MODEL=
```

> `DEFAULT_TENANT_ID` 必须为正整数；`<=0` 时拒绝查询并 fail-closed 转人工。各密钥生成命令见 `.env.example` 注释。

---

## 9. 启动服务与自造一条加密回调

> 真实源码就是唯一可运行实现，本节不复制简化版 Demo；对照 `app/crypto.py`、`app/main.py` 与 `tests/test_wp5_pipeline.py` 阅读。

### 9.1 启动双进程

```powershell
cd ai-agent/src
# 确保已激活 .venv 且已复制 .env
uvicorn app.main:app --host 0.0.0.0 --port 8093
```

另开一个 PowerShell 窗口（同样激活 `.venv`）：

```powershell
cd ai-agent/src
python -m app.worker
```

- 回调入口（8093）：只做验签/解密/幂等/`XADD agent:inbox`，<5s 返回 `success`；
- 异步 Worker（独立进程）：`XREADGROUP` 消费、业务编排、出站答复、3 次指数退避、死信、4D 定时清理。

启动后：

- 接口文档：<http://127.0.0.1:8093/docs>
- 健康检查：<http://127.0.0.1:8093/health>
- 确认 ngrok 穿透指向 8093 端口；
- 在企业微信后台完成回调验证。

### 9.2 无企微时自造一条加密回调

照 `tests/test_wp5_pipeline.py` 的最小做法：

1. `ENCODING_AES_KEY = base64.b64encode(os.urandom(32)).decode().rstrip("=")`，`TOKEN`、`CORP_ID` 任取并写入 `.env`。
2. 明文 XML 含 `<MsgId>` / `<FromUserName>` / `<Content>` / `<AgentID>`；`encrypt = crypto.encrypt(ENCODING_AES_KEY, plain_xml, CORP_ID)`（32 字节 PKCS7 分组）。
3. `sig = crypto.make_signature(TOKEN, timestamp, nonce, encrypt)`，POST 到 `/agent/wecom/callback?msg_signature=<sig>&timestamp=<ts>&nonce=<nonce>`，body 为 `<xml><Encrypt><![CDATA[{encrypt}]]></Encrypt></xml>`。
4. 观察 `agent:inbox` Stream 与 Worker 日志；重复发送同一 `MsgId` 不会产生重复回复（Redis `SET NX EX 86400` 幂等）。

---

## 10. 联调验证清单

### 10.1 离线门禁（无需企微 / Redis / Java / MySQL）

```powershell
cd ai-agent/src
python -m pytest -q tests
```

预期 **61 passed**（53 既有 + 8 项 WP7 硬指标契约）。`tests/conftest.py` 全局关闭 Redis，验签/解密用自生成密钥构造真实加密 XML，出站依赖由函数签名注入，Java 只读契约用内存桩断言。

### 10.2 真实环境联调（凭据到位后）

| 序号 | 步骤 | 预期结果 |
|---|---|---|
| 1 | 启动 Redis，`redis-cli ping` | 返回 `PONG` |
| 2 | 启动 Uvicorn 与 `python -m app.worker`，访问 `/health` | 返回健康状态；`/docs` 正常打开 |
| 3 | 启动 ngrok，复制公网 HTTPS 地址 | 地址可在浏览器访问 `/health` |
| 4 | 企业微信后台填写回调 URL `/agent/wecom/callback`、Token、EncodingAESKey | 回调验证通过 |
| 5 | 家长发送一条测试消息 | 服务收到 POST，解密得到明文，返回 `success`（<5s） |
| 6 | 校验消息幂等 | 重复 `MsgId` 不产生重复回复；`agent:inbox` 仅 1 条 |
| 7 | 验证 Java 只读 API 链路 | `AGENT_API_HMAC_KEY` 签名通过、`tenant_id` 强校验、Result.code=200 解包；`DEFAULT_TENANT_ID<=0` 拒查转人工 |
| 8 | 发送回复与转人工通知 | 家长侧收到消息（可信 IP 已加白）；坐席收到企微应用消息 + 8090 站内留痕 |

---

## 11. 常见问题与排查

| 问题 | 原因 | 处理 |
|---|---|---|
| `python` / `pip` 找不到命令 | 未加入 PATH | 重装 Python 勾选 Add to PATH；或手动配置环境变量后重启终端 |
| 激活脚本被执行策略禁用 | PowerShell 默认限制脚本 | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| 端口 8093 被占用 | 其他程序占用 | 更换端口，或关闭占用程序；同步改 ngrok 与 `.env` 的 `APP_PORT` |
| 回调验证失败 | 签名/加解密不一致 | 核对 `TOKEN` / `EncodingAESKey`（企微 PKCS7 是 **32 字节分组**）、`receive_id == corp_id`；确认时间戳偏差 ≤300s |
| 回调返回 503 | Redis 不可用 | 幂等/Stream 为强依赖，恢复后企微会自动重试；不允许关闭幂等 |
| 后台提示接口不可达 | 穿透未启动 / 地址错误 | 确认 ngrok 运行、URL 指向 8093 与 `/agent/wecom/callback` |
| 所有问题都转人工 | `DEFAULT_TENANT_ID<=0`、Java 只读 API 不可达、词典降级或两轮澄清未收敛 | fail-closed 设计；先查 `JAVA_API_BASE_URL` / `AGENT_API_HMAC_KEY` / Redis |
| 追问个人安排为空 | 2C 绑定未审核通过（`verified=0`） | 在管理端「智能客服 → 绑定审核」核对手机号 |
| 站内留痕未送达 | `MESSAGE_CENTER_JWT_SECRET` 或 `MESSAGE_CENTER_INBOX_USERIDS` 未配置 | 该项 best-effort，不阻断企微提醒 |
| 发消息接口被拒 | 可信 IP 未加白 | 把本机公网出口 IP 加入应用可信 IP 列表 |
| 中文乱码 | 编码非 UTF-8 | 终端与文件统一 UTF-8；回调 XML 解密后按 UTF-8 解析 |
| 回调超时 | 业务处理超过时限 | 回调接口只入队并快速返回 `success`，查询与回复由独立 Worker 异步处理 |

---

## 12. 后续步骤（对齐推进计划）

1. WP7 已离线准出 Go（8 项硬指标 + 21 道守卫全绿），详见 `ai-agent/docs/WP7-代码说明-20261224-0405-小伴.md`。
2. 真实企微主体凭据、教务坐席名单与运行期 secrets 到位后，进入 **WP8 影子模式**：只产出建议答复、不自动发送，抽样 ≥200 条、意图准确率 ≥85%、**事实错误 0** 后放量。
3. **WP9 辅助回复 + 绑定审核**：公共课表自动答，个人安排与转人工人工确认，2C 审核页签启用。
4. **WP10 自动答疑 + 质检看板**：全量放开，回调 P95 ≤5s、自动解决率 ≥60%、越权/密文泄露 = 0。
5. **WP11 扩展**：主动上课提醒、多语言（复用 `sys_term` 三级词表）、多校区策略、企微「手机号快速验证」切换。
