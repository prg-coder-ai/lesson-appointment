# 组合 A：Python 开发环境从零安装指南（Windows）

> 适用方案：教培家长答疑 AI Agent（企业微信 / 微信客服通道 + 排期库只读查询）。
> 组合构成：Windows 10/11 + PowerShell 7 + Python 3.12 + FastAPI/Uvicorn + VS Code + Redis（Docker 或 WSL2）+ Apifox + Git；大模型走云端 API，开发期用内网穿透暴露回调。
>
> 配套文档：《家长答疑AI-Agent方案设计.md》11.4 节。

---

## 0. 安装顺序与工具清单

### 0.1 建议安装顺序

```
Git → Python → VS Code + 插件 → 项目虚拟环境与依赖
→ Redis → Apifox → 内网穿透 → 企业微信后台配置 → 跑通最小 Demo
```

### 0.2 工具清单

| 软件 | 建议版本 | 用途 | 安装方式 |
|---|---|---|---|
| Git | 最新稳定版 | 代码版本管理 | 官方安装包 |
| Python | 3.12（兼容 3.11–3.13） | 后端运行时 | python.org 安装包 |
| VS Code | 最新稳定版 | 编辑器 | 官方安装包 |
| Redis | 7.x | 缓存、消息幂等、限流 | Docker / WSL2 / Windows 原生 |
| Apifox（或 Postman） | 最新版 | 接口调试、回调验证 | 官方安装包 |
| Docker Desktop（可选） | 最新版 | 容器化跑 Redis | 官方安装包（WSL2 后端） |
| 内网穿透工具 | ngrok / cpolar / frp | 开发期把本地服务暴露为公网 HTTPS | 官网下载 |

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
   - 行尾换行选默认 `Checkout Windows-style, commit Unix-style`。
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

### 4.1 目录结构

```
src/
├── app/
│   ├── __init__.py
│   ├── config.py       # 配置读取（环境变量 / .env）
│   ├── models.py        # 领域结构：槽位、识别结果、排期记录、回复
│   ├── crypto.py        # 企业微信签名校验与加解密
│   ├── repository.py   # 数据访问层（演示内存数据，可替换只读库）
│   ├── nlu.py          # 意图分类 + 实体抽取
│   ├── identity.py     # 外部联系人 → 家长 → 子女
│   ├── tools.py        # 只读查询工具 + 转人工工单
│   ├── handler.py      # 会话编排
│   └── main.py         # FastAPI 入口与回调接口
├── tests/
│   └── test_smoke.py
├── .env.example        # 本地配置模板（复制为 .env，不提交 Git）
├── .gitignore
├── requirements.txt
└── README.md
```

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
# 大模型 SDK（按选型选择，OpenAI 兼容协议通用）
openai>=1.30
```

### 4.4 安装依赖

```powershell
pip install -r requirements.txt
```

### 4.5 `.gitignore` 关键内容

```gitignore
.venv/
__pycache__/
*.pyc
.env
.idea/
.vscode/
```

---

## 5. 安装 Redis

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
| host | `127.0.0.1` | 本地开发 |
| port | `6379` | Redis 端口 |
| password | 空 | 本地可不设；生产环境必须设置 |
| db | `0` | 缓存/幂等库 |

---

## 6. 安装 API 调试工具（Apifox / Postman）

1. 下载安装 Apifox（或 Postman、Insomnia，任选其一）。
2. 新建项目与两个环境：
   - `本地`：`http://127.0.0.1:8000`；
   - `公网回调`：内网穿透分配的 HTTPS 地址（见第 7 节）。
3. 预留接口：
   - `GET /callback`：企业微信服务器回调验证；
   - `POST /callback`：接收家长消息。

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

3. 启动本地服务后，暴露 8000 端口：

```powershell
ngrok http 8000
```

4. 控制台会分配一个公网地址，例如：

```
https://xxxx-xx-xx-xx-xx.ngrok-free.app
```

5. 验证：浏览器访问 `https://<公网地址>/callback?...`，或在 Apifox 中请求该地址，确认能连通本地服务。

### 7.3 备选工具

| 工具 | 适用 |
|---|---|
| cpolar | 国内访问稳定，配置简单 |
| frp | 自有云服务器时自建穿透 |
| 云服务器直连 | 联调/生产环境，回调直接走公网 HTTPS |

> 注意：穿透地址每次重启可能变化；变更后需同步更新企业微信后台的回调 URL。

---

## 8. 企业微信后台配置

### 8.1 创建应用 / 开通客服

1. 登录[企业微信管理后台](https://work.weixin.qq.com/)。
2. 「应用管理」中创建自建应用；或在「客户联系 → 微信客服」中开通客服账号。
3. 记录以下信息，填入本地 `.env`：

| 配置项 | 说明 |
|---|---|
| `CORP_ID` | 企业 ID（管理后台「我的企业」页） |
| `AGENT_ID` | 应用 AgentId |
| `SECRET` | 应用 Secret（注意保密，不提交 Git） |

### 8.2 配置「接收消息」服务器

1. 进入应用详情 → 「接收消息」→ 设置 API 接收。
2. 填写：
   - **URL**：`https://<穿透地址>/callback`；
   - **Token**：自行随机生成（签名校验用）；
   - **EncodingAESKey**：随机生成或由后台辅助生成（43 位）。
3. 后台发起回调验证；本地 Demo 的 `GET /callback` 通过签名校验并解密 `echostr` 后原样返回，验证即通过。

### 8.3 可信 IP 白名单

- 在应用「企业可信 IP」中添加本机公网出口 IP（或联调服务器 IP）；
- 未加白名单时，调用企业微信发送消息接口会被拒绝。

### 8.4 客服入口

- 微信客服可生成客服链接 / 二维码，放入家长群公告；
- 家长点击进入后，消息通过回调进入本服务。

### 8.5 `.env` 示例

```env
# 企业微信
CORP_ID=wwxxxxxxxxxxxxxxxx
AGENT_ID=1000002
SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TOKEN=xxxxxxxxxxxxxxxx
ENCODING_AES_KEY=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx

# 服务
APP_HOST=0.0.0.0
APP_PORT=8000

# Redis
REDIS_HOST=127.0.0.1
REDIS_PORT=6379
REDIS_DB=0
REDIS_PASSWORD=

# 大模型（OpenAI 兼容协议，按实际厂商填写）
LLM_BASE_URL=https://api.example.com/v1
LLM_API_KEY=sk-xxxxxxxx
LLM_MODEL=your-model-name
```

---

## 9. 最小可运行 Demo

> 完整可运行工程骨架位于工程根目录 `src/`（含目录文件、依赖清单与冒烟测试），本节代码与之对应，可直接对照查阅。

### 9.1 `app/config.py`

```python
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    corp_id: str = ""
    agent_id: str = ""
    secret: str = ""
    token: str = ""
    encoding_aes_key: str = ""

    app_host: str = "0.0.0.0"
    app_port: int = 8000

    redis_host: str = "127.0.0.1"
    redis_port: int = 6379
    redis_db: int = 0
    redis_password: str = ""

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""


settings = Settings()
```

### 9.2 `app/crypto.py`

```python
import base64
import hashlib
import struct
from Crypto.Cipher import AES


def make_signature(token: str, timestamp: str, nonce: str, encrypt_msg: str) -> str:
    items = sorted([token, timestamp, nonce, encrypt_msg])
    return hashlib.sha1("".join(items).encode("utf-8")).hexdigest()


def decrypt(encoding_aes_key: str, encrypt_msg: str):
    """返回 (明文消息, 接收方ID)。"""
    key = base64.b64decode(encoding_aes_key + "=")
    cipher = AES.new(key, AES.MODE_CBC, iv=key[:16])
    plain = cipher.decrypt(base64.b64decode(encrypt_msg))
    plain = plain[: -plain[-1]]

    content = plain[16:]  # 去掉 16 字节随机串
    msg_len = struct.unpack("!I", content[:4])[0]
    msg = content[4 : 4 + msg_len].decode("utf-8")
    receive_id = content[4 + msg_len :].decode("utf-8")
    return msg, receive_id
```

### 9.3 `app/main.py`

```python
import xml.etree.ElementTree as ET

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import PlainTextResponse

from .crypto import make_signature, decrypt
from .settings import settings

app = FastAPI(title="家长答疑 Agent")


@app.get("/callback")
async def verify(msg_signature: str, timestamp: str, nonce: str, echostr: str):
    """企业微信回调验证：校验签名并解密 echostr，原样返回。"""
    signature = make_signature(settings.token, timestamp, nonce, echostr)
    if signature != msg_signature:
        raise HTTPException(status_code=403, detail="signature invalid")

    msg, _ = decrypt(settings.encoding_aes_key, echostr)
    return PlainTextResponse(msg)


@app.post("/callback")
async def receive(request: Request):
    """接收家长消息：校验 → 解密 → 幂等 → 进入 Agent 处理（占位）。"""
    body = await request.body()
    if not body:
        return PlainTextResponse("success")

    xml = ET.fromstring(body)
    encrypt_msg = xml.findtext("Encrypt", default="")
    msg_signature = request.query_params.get("msg_signature", "")
    timestamp = request.query_params.get("timestamp", "")
    nonce = request.query_params.get("nonce", "")

    signature = make_signature(settings.token, timestamp, nonce, encrypt_msg)
    if signature != msg_signature:
        raise HTTPException(status_code=403, detail="signature invalid")

    plain_text, receive_id = decrypt(settings.encoding_aes_key, encrypt_msg)

    # TODO: 1. 按 MsgId 做幂等；2. 身份解析 → 意图/实体 → 工具查询 → 回复
    # TODO: 3. 调大模型（OpenAI 兼容 SDK），生成澄清或话术
    # TODO: 4. 通过企业微信发送消息 API 回复家长

    return PlainTextResponse("success")
```

### 9.4 大模型接入占位（OpenAI 兼容协议）

```python
from openai import OpenAI
from .settings import settings

client = OpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key)


def chat_intent(user_message: str) -> str:
    resp = client.chat.completions.create(
        model=settings.llm_model,
        messages=[
            {"role": "system", "content": "你是教培机构答疑助手，按固定 JSON 输出意图和槽位。"},
            {"role": "user", "content": user_message},
        ],
        temperature=0,
    )
    return resp.choices[0].message.content or ""
```

### 9.5 本地启动

```powershell
# 确保已激活 .venv
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

启动后：

- 本地访问 `http://127.0.0.1:8000/docs` 查看接口文档；
- 确认 ngrok 穿透指向 8000 端口；
- 在企业微信后台完成回调验证。

---

## 10. 联调验证清单

| 序号 | 步骤 | 预期结果 |
|---|---|---|
| 1 | 启动 Redis，`redis-cli ping` | 返回 `PONG` |
| 2 | 启动 Uvicorn，访问 `/docs` | 接口文档正常打开 |
| 3 | 启动 ngrok，复制公网 HTTPS 地址 | 地址可在浏览器访问 |
| 4 | 企业微信后台填写回调 URL/Token/EncodingAESKey | 回调验证通过 |
| 5 | 家长发送一条测试消息 | 服务收到 POST，解密得到明文，返回 `success` |
| 6 | 校验消息幂等 | 重复消息不产生重复回复 |
| 7 | 调用大模型接口 | 返回结构化意图/槽位 |
| 8 | 发送回复到企业微信 | 家长侧收到消息（需可信 IP 已加白） |

---

## 11. 常见问题与排查

| 问题 | 原因 | 处理 |
|---|---|---|
| `python` / `pip` 找不到命令 | 未加入 PATH | 重装 Python 勾选 Add to PATH；或手动配置环境变量后重启终端 |
| 激活脚本被执行策略禁用 | PowerShell 默认限制脚本 | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| 端口 8000 被占用 | 其他程序占用 | 更换端口，或关闭占用程序；`--port 8010` |
| 回调验证失败 | 签名/加解密不一致 | 核对 Token、EncodingAESKey；按官方 Demo 校验签名与解密逻辑 |
| 后台提示接口不可达 | 穿透未启动 / 地址错误 | 确认 ngrok 运行、URL 端口正确、公网地址可访问 |
| 发消息接口被拒 | 可信 IP 未加白 | 把本机公网出口 IP 加入应用可信 IP 列表 |
| 中文乱码 | 编码非 UTF-8 | 终端与文件统一 UTF-8；复杂 JSON 落文件传参，不内联 |
| Redis 连接拒绝 | 容器/服务未启动或端口不对 | 检查 Redis 状态、host/port/密码与防火墙 |
| 回调超时 | 业务处理超过时限 | 回调接口先快速返回 `success`，查询与回复异步处理 |

---

## 12. 后续步骤

1. 对接排期数据库只读账号，实现按教师 / 课程 / 家长三类查询工具。
2. 接入身份绑定（外部联系人 → 手机号 → 子女 → 已报课程）。
3. 按《模型评测集模板》录入用例，对比候选大模型。
4. 按方案文档第 13 节分期推进：影子模式 → 辅助回复 → 自动答疑。
5. 联调稳定后，将服务部署到云服务器，替换内网穿透为正式 HTTPS 回调。
