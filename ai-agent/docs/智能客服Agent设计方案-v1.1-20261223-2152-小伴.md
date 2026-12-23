【2026-12-23 21:52】

# 智能客服 Agent 设计方案（v1.1 完善版）

> 基线文档：《家长答疑AI-Agent方案设计.md》（v1.0，2026-12-19）、《智能客服Agent方案架构评审意见-20261223-2144-小伴.md》
> 编制：WorkBuddy（小伴）｜AI 软件架构师视角　｜　日期：2026-12-23
> 修订：2026-12-24 00:01 已并入 4 项待确认结论（1C / 2C / 3B / 4D 加配置），原第 13 节转为「已确认结论」
> 适用分支：`ai_agent`；现网基线：`api/`（Spring Boot 3.3.5 + Java 21 + MyBatis-Plus 3.5.7）、`frontend/`、`deploy/nginx/booking.conf`

---

## 0. 修订说明与已定决策

本版按已拍板的三项架构决策重写，取代 v1.0 中与之冲突的章节，并落地评审意见全部 P0/P1 修订；随后并入 4 项业务确认结论。

| 决策项 | 已定结论 | 本版落地位置 |
|---|---|---|
| 技术路线 | **Python Agent + 现网 Java 只读问答 API** | 第 2、3 节：FastAPI 负责渠道/会话/NLU/编排，Java `api` 服务负责租户/解密/展开/只读控制 |
| 数据出口 | **API 调用 + 只读控制** | 第 3 节：Agent 不再直连业务库，全部事实经 Java 只读问答 API；四层只读与租户防线 |
| Web 端 | **类似 classroom，并入现有管理端** | 第 7 节：`admin.html` 内嵌 `agent-ops.html`，`data-module="agent"` + `/api/v1/agent/config` 开关，复用登录态与构建体系 |
| Q1 坐席通知 | **1C：企微应用消息推送 + 消息中心站内留痕，两者都要** | 第 5.2、6.2、7.2 节 |
| Q2 绑定核验 | **2C：阶段 0 教务人工审核，预留企微手机号快速验证接口** | 第 4.2、7.2、8.1 节 |
| Q3 租户粒度 | **3B：一个租户可绑定多个企微应用/客服账号** | 第 3.1、7.2 节 |
| Q4 消息留存 | **4D：留存期限做成可配置（平台默认 + 租户覆盖，按机构合规设置）** | 第 3.1、7.2、8.2、9 节 |

**与 v1.0 的关键差异**：① 删除 `repository.py` 直连业务库与演示数据双模式；② 新增 Java 侧只读问答 API 契约与企微租户映射；③ 补齐 Web 管理端（坐席台/绑定审核/配置/质检）；④ 修正 `student_id` 类型、手机号核对、绑定鉴权、周期排期口径、回调幂等与出站闭环；⑤ 回调走独立 `/agent/` 前缀，不污染 `/api/v1` 四处免登录白名单。

---

## 1. 业务目标、范围与渠道边界

### 1.1 目标与非目标

| 目标 | 说明 |
|---|---|
| 自动答疑 | 家长/用户在企业微信群、企微客服中的提问，对照内部数据库答复，口径以库为准 |
| 口径统一 | 教师、课程、时间、课次状态全部由现网 Java 服务产出，Agent **不编造、不自行推算** |
| 身份可控 | 涉及个人子女安排先完成身份绑定与本租户归属核对，仅返回本人子女信息 |
| 平滑转人工 | 歧义、投诉、调课请假、无记录、低置信等场景建单并提醒人工接入 |
| 全程留痕 | 消息、查询、答复、工单、接管记录可追溯，便于质检与优化 |

**非目标**：不在线缴费/退款/正式签约；不修改排期业务库（Agent 对业务库只读）；不主动营销推送；不通过非官方 Hook 接入个人微信群。

### 1.2 渠道边界（沿用 v1.0 合规判断，补充产品口径）

| 渠道 | 结论 | 落地方式 |
|---|---|---|
| 企业微信客户群（客户群机器人/会话存档） | ✅ 主渠道 | 官方回调验签 + AES 解密，按 `corp_id + agent_id` 映射租户 |
| 微信客服（企业微信「微信客服」） | ✅ 推荐 | 官方回调/拉取消息 API，客户无需加企微好友即可咨询 |
| 个人微信群 | ❌ 不支持 | 无官方接口、Hook 有封号与合规风险；业务引导至企微客户群或微信客服入口 |

> 产品侧需向业务方明示：个人微信以「企微客服入口」替代，避免交付预期落差。

---

## 2. 总体架构

### 2.1 分层视图

```
┌──────────────────────────── 渠道层 ────────────────────────────┐
│ 企业微信客户群 / 微信客服  ──HTTPS 回调──►  /agent/wecom/callback │
│                          ◄──主动发送 API── 出站发送器            │
└───────────────────────────────┬─────────────────────────────────┘
                                │ 验签/解密/幂等/租户映射
┌─────────────────────────── Python Agent (8093) ─────────────────┐
│ channel/wecom.py    验签、AES 加解密、MsgId 幂等、出站发送        │
│ core/session.py     会话状态（Redis）、澄清轮次、转人工判定        │
│ core/nlu.py         LLM 意图/槽位 + 规则兜底（词典来自 Java API） │
│ core/tools.py       只读查询工具客户端 + 建单/通知工具            │
│ core/handler.py     编排：身份 → 识别 → 查询 → 模板回复 → 转人工  │
│ adapter/java_query.py   HMAC 签名调用 Java 只读问答 API           │
│ worker.py           Redis Stream 异步消费（回调 5s 内回 200）     │
│ store/              agent_center 自有库（绑定/工单/日志/配置）    │
└───────────────────────────────┬─────────────────────────────────┘
                                │ HMAC-SHA256 签名 + 显式 tenant_id
                                │ 只读查询模板（POST /api/v1/agent/query/*）
┌─────────────────────── 现网 Java api 服务 (8081) ───────────────┐
│ AgentQueryController    只读问答入口、查询模板白名单              │
│ AgentReadonlyService    TenantContext 租户隔离                    │
│                         CryptoUtil 服务级姓名解密                 │
│                         复用课次展开 / UTC↔本地时区换算           │
│                         出参字段白名单与脱敏                      │
│ AgentConfigController   /api/v1/agent/config（Web 端显隐）       │
│ AgentConsoleController  坐席台/绑定审核/质检（管理端 JWT）        │
└───────────────────────────────┬─────────────────────────────────┘
                                │ MySQL lesson_appointment（只读查询）
┌─────────────────────── Web 管理端（现有 admin.html）─────────────┐
│ 菜单 data-module="agent" → embedPageInCenter('agent-ops.html')   │
│ 页签：会话观察/坐席接管/工单 · 绑定审核 · 渠道与知识配置 · 质检   │
│ 显隐唯一判据：/api/v1/agent/config 的 enabled                    │
└──────────────────────────────────────────────────────────────────┘
```

### 2.2 关键原则

1. **事实单一出口**：Python 侧不持有业务库连接、不持有 `AES_KEY/HMAC_KEY`、不实现周期展开与 UTC 换算；凡涉及内部数据库事实，一律调用 Java 只读问答 API。
2. **租户前置**：回调验签后立即按 `corp_id + agent_id`（或 `微信客服 account_id`）映射 `tenant_id`，写入会话上下文；后续所有查询由 Java 侧强校验租户一致性。
3. **5 秒契约**：回调接口只做验签、解密、幂等、入队，立即返回企微要求的可接受响应；业务处理由 `worker.py` 异步完成，出站发送走企微 API。
4. **融入现网规范**：不另起一套鉴权/前端/反代体系；Web 端沿用 `admin.html` iframe 内嵌模式，端点沿用 `Result{code:int,message,data}` 契约。

---

## 3. 技术路线与数据出口（API 调用 + 只读控制）

### 3.1 企微 → 租户映射

新增平台级表 `sys_tenant_agent_config`（`tenant_id` 是业务归属列而非隔离列，参照 `sys_tenant_eclassroom` 在 `MyBatisPlusConfig.IGNORE_TABLES` 中排除插件，业务层显式过滤）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `config_id` | bigint PK | 主键 |
| `tenant_id` | bigint NOT NULL | 所属租户 |
| `channel_type` | varchar(20) | `wecom_group` / `wecom_kf` |
| `corp_id` | varchar(64) | 企业微信 CorpID（回调明文 `ToUserName`） |
| `agent_id` | varchar(64) | 应用 AgentID / 客服账号 ID，与 `corp_id` 联合唯一 |
| `token` / `encoding_aes_key` | varchar(128) | 回调加密参数（加密存储，密钥按租户隔离） |
| `status` | varchar(16) | `active` / `disabled` |
| `enabled` | tinyint | 该租户智能客服总开关，与 `/api/v1/agent/config` 同源 |
| `message_retention_days` | int NULL | **Q4 可配置留存天数**：NULL = 跟随平台默认；非 NULL = 本租户覆盖（如 30 / 90 / 180 天），管理端「渠道与知识配置」可按机构合规要求调整 |

**Q3 多应用粒度（3B）**：唯一键 `(corp_id, agent_id)` 支持一个租户绑定多个企微应用或微信客服账号；每个应用独立持有回调 token / EncodingAESKey / 时区，但共享同一租户的 `parent_binding`、`handoff_ticket` 与只读数据出口。管理端「渠道与知识配置」需开放多应用增删改与启停，配置变更写审计并主动失效 Redis 缓存。

**Q4 留存配置优先级（4D）**：租户 `sys_tenant_agent_config.message_retention_days` > 平台 `sys_system_config` 新增键 `agent.message.retention.days`（默认 90，可在现网「系统配置」菜单调整，参照 `SysConfigService.getInt(key, default)` 口径）> 代码兜底 90 天。清理任务按各租户生效值分别执行，不清空 `message_log` 摘要与工单审计记录。

> 回调 `verify_signature` / `decrypt` 所需的 token 与 EncodingAESKey 从缓存（Redis，TTL 5 min）按 `corp_id + agent_id` 拉取，避免硬编码全局单租户密钥。

### 3.2 内部服务鉴权

Agent → Java 只读问答 API 采用**独立内部服务身份 + HMAC-SHA256 请求签名**（与现网 `HmacVerifier` 处理 `classroom-service` 回调同一套路，但使用独立密钥 `AGENT_API_HMAC_KEY`，绝不复用 `crypto.hmac-key`）：

| 请求头 | 说明 |
|---|---|
| `X-Agent-Key` | 内部服务标识 `agent-core` |
| `X-Agent-Timestamp` | Unix 秒，Java 侧允许 ±300s 窗口 |
| `X-Agent-Nonce` | 一次性随机串，Redis `SETNX` 去重（TTL 300s）防重放 |
| `X-Agent-Signature` | `HMAC-SHA256(AGENT_API_HMAC_KEY, timestamp + "\n" + nonce + "\n" + rawBody)` Base64 |
| `X-Agent-Tenant-Id` | 验签后解析出的 `tenant_id`（Java 侧与 `TenantContext` 强校验） |

**四处白名单同步**：`/api/v1/agent/query/*` 走 HMAC 鉴权、不走 JWT，须与 `classroom-callback` 模式一致，在 `SecurityConfig` / `JwtAuthenticationFilter.WHITELIST_PREFIXES` / `WebMvcConfig.EXCLUDE_PATTERNS` / `tools/git-hooks/check-authz-declarative.js` 的 `PERMIT_ALL` **四处同时登记**，缺一即失效。而管理端 `/api/v1/agent/config` 等端点**不进白名单**，走正常 JWT + `AuthzRules`。

### 3.3 只读问答 API 契约

统一响应 `Result<T>`（`code:int`，白名单 `{200,400,401,403,404,405,409,500,1001,1002}`）；分页用 `PageResult{rows,total}`。所有端点为 `POST`（查询模板化，避免 GET 超长与参数歧义），请求体强制带 `tenant_id`。

| 端点 | 请求要点 | 响应要点（已解密/已脱敏） | 现网依据 |
|---|---|---|---|
| `/api/v1/agent/query/teachers` | `tenant_id, name`（姓名或"X老师"姓氏候选） | `teachers:[{teacher_id(UUID), name(明文), subject, status}]` | `user.role='teacher' AND status='active'`，`CryptoUtil.decrypt(name)` |
| `/api/v1/agent/query/public-schedule` | `tenant_id, teacher_id?/course_name?, start, end, time_zone` | `rows:[{start_local, end_local, course_name, teacher_name, class_duration, schedule_name, time_zone}]` | `course_schedule` + 课次展开服务；按 `time_zone` 输出本地墙钟；**不返回 `end_time` 原始重复结束日期** |
| `/api/v1/agent/query/student-schedule` | `tenant_id, student_ids:[UUID], start, end, time_zone` | `groups:[{student_name(明文), rows:[...]}]` | `booking → appointment`，状态口径 `BookingStatus.occupiesSeat` / `AppointmentStatus.occupiesTime`，`appointment_datetime` UTC→本地 |
| `/api/v1/agent/query/teacher-profile` | `tenant_id, teacher_id` | `{name(明文), subject, title, bio}` | `teacher_professional` / `teacher_published_profile` |
| `/api/v1/agent/verify/guardian` | `tenant_id, student_id, phone_hmac / phone` | `{matched: boolean}`（**只返布尔，不返明文/密文手机号**） | `UserMapper.selectByPhone` 的 `phone LIKE CONCAT(hmac, ':%')` 口径 |
| `/api/v1/agent/dict` | `tenant_id` | `{teachers:[{id,name,aliases}], courses:[{id,name}], intents:[...]}` | 供 Agent NLU 词典缓存（TTL 5 min + 变更主动失效） |

> 公共排期时间口径由 Java 侧统一负责：对 `repeat_type>0` 的排期使用现网课次实例展开（与 `GET /api/v1/schedule/class-instances/{scheduleId}` 同源）；单课时长取 `class_duration` 而非 `end_time - start_time`；状态除 `active` 外按现网可视化口径处理 `overtime` 等，杜绝 v1.0「10:00–12-31」类错误答复。

### 3.4 四层只读控制

| 层 | 措施 | 防线目标 |
|---|---|---|
| L1 数据源 | Java 查询服务使用**独立只读 MySQL 账号**（仅 `SELECT` 权限，且仅授权必需表）；不授予 Agent 任何 DB 账号 | 即使 API 被误用也无法写业务库 |
| L2 查询模板 | `AgentQueryService` 只接受固定查询模板枚举 + 参数化绑定；**禁止传入任意 SQL/表名/列名**；代码评审 + 守卫检查禁止 `Agent*` 包出现 UPDATE/INSERT/DELETE | 防止越权查询与注入 |
| L3 租户隔离 | `tenant_id` 来自验签后的租户映射，禁止调用方自由指定；Java 侧显式 `TenantContext.set(tenantId)` 并校验与 `X-Agent-Tenant-Id` 一致；`sys_tenant_agent_config` 在 `IGNORE_TABLES` 中排除插件 | 跨租户 0 命中 |
| L4 出参白名单 | DTO 显式字段白名单；`user.name` 服务级解密后仅输出答复所需明文；`phone/email/password/refund_snapshot` 永不返回；个人课次按已绑定 `student_ids` 过滤 | 无密文泄露、无隐私越界 |

---

## 4. 身份与家长—子女绑定

### 4.1 身份分层与匹配优先级

| 层 | 表 | 关系 | 说明 |
|---|---|---|---|
| 微信 → 系统账号 | 现网 `wx_userid`（`uk_wx_openid`、`uk_wx_unionid` 全局唯一） | 1:1 | 保持不动；`WxUseridService.findByIdentity` 的 unionid→openid 优先级不变 |
| 家长微信 → 多名子女 | Agent 自有库 `parent_binding` | 1:N | 承载企微 `external_userid` / `unionid` / `openid` 与 `student_id(UUID)` 的绑定 |

匹配优先级：`wx_unionid → external_userid → wx_openid`；仅取 `verified=1 AND status='active'`；冲突（同一学生已被其他微信身份生效绑定）不静默覆盖，报冲突进人工审核。

### 4.2 绑定建立与核验流程（修复 v1.0 空实现）

**Q2 阶段 0 人工审核流程（2C）**：先按教务人工审核落地，预留企微「手机号快速验证」组件适配点，待企业开通后切换，不阻断阶段 0。

```
企微回调/客服事件（已验签）
   │  external_userid / unionid / openid（平台下发，不可由前端伪造）
   ▼
家长发起「绑定孩子」→ 提交学生姓名 + 手机号（不自动置 verified）
   ▼
写入 parent_binding（verified=0, bind_source='pending_audit'）+ 生成绑定审核单
   │  已绑定状态下查询个人安排 → 仅提示「待审核/请先完成绑定」
   ▼
教务在 agent-ops.html「绑定审核」页签核对：
   │  调用 Java /api/v1/agent/verify/guardian（tenant_id + student_id + phone_hmac）
   │  仅当本租户内匹配到 role=student 的学生才通过
   ├─ 通过 → verified=1, bind_source='admin_audit'，写 binding_audit
   └─ 冲突/不通过 → 驳回并通知家长，写 binding_audit
   ▼
人工改绑/解绑：仅管理端 JWT + AuthzRules 授权 + 审计留痕
```

> **后续切换官方核验**：开通企微「手机号快速验证」后，仅需将核验入口从坐席审核改为回调中平台下发的手机号授权结果（同一 `/api/v1/agent/verify/guardian` 契约，`bind_source='wecom_contact'`），`parent_binding` 与查询链路零改动。

**DDL 修正**（`agent_center.parent_binding`）：

| v1.0 定义 | v1.1 修正 | 原因 |
|---|---|---|
| `student_id BIGINT NOT NULL` | `student_id VARCHAR(36) NOT NULL` | 现网 `user.user_id` 为 UUID（`DDL:913`） |
| `phone_search_idx VARCHAR(128) NULL` 独立列 | 改存与现网一致的复合格式 `guardian_phone = <hmac>:<base64(AES-GCM)>`，前缀检索 `LIKE CONCAT(hmac, ':%')` | 与 `CryptoUtil` / `UserMapper` 同口径；不自建第二套索引语义 |
| `UNIQUE KEY uk_identity_student (wx_unionid, external_userid, student_id)` | 改为普通索引 + 应用层幂等/冲突检测（NULL 字段组合唯一键不生效） | 三个字段均可空，原唯一键无法防重 |
| 绑定接口直接收 `external_userid / admin` | 删除公网绑定写接口；查询绑定仅限已验签身份或管理端 JWT | 消除伪造身份越权（评审 P0-4） |

---

## 5. 智能层：识别、工具与转人工闭环

### 5.1 NLU（LLM 优先 + 规则兜底，事实以 Java 字典为准）

- **词典来源**：`adapter/java_query.py` 定时拉取 `/api/v1/agent/dict` 并缓存于 Redis（TTL 5 min；管理端改配置时主动发消息清理）；代码内**不留演示教师/课程常量**。
- **LLM 职责**：只做意图分类与槽位抽取（固定 JSON 契约、temperature=0、超时 8s、2 次重试），送模型前脱敏（手机号、姓名、地址、证件号）；模型输出必须经字典/库校验，编造实体一律丢弃并回退规则。
- **规则兜底**：基于动态词典与别名表（管理端可配置），覆盖「X 老师」「下周」「我家孩子」等高频表达；时间解析统一按租户/群所在时区（群名含城市名 → `sys_tenant_agent_config.time_zone` 或从现网排期 `time_zone` 取）。
- **多轮澄清状态**：Redis 保存 `{session_key, slots, pending_candidates, clarify_count, last_intent, updated_at}`（TTL 15 min）；同名教师多候选、时间缺失时列候选让家长选择，槽位继承；**两轮澄清仍未收敛即转人工**。

### 5.2 工具与转人工判定（统一「无法回答 → 提醒人工」策略）

| 触发条件 | 处理 |
|---|---|
| 意图 `change_request / complaint / enroll_request` | 不写业务库，建工单 + 通知坐席 + 家长可见工单号 |
| 教师/课程多候选未消歧 | 列候选澄清；两轮失败建单 |
| 查询结果为空 | 按「未查询到安排，可回复『转人工』由老师确认」答复；连续两次空结果主动建单 |
| LLM 低置信 / 解析失败且规则未命中 / Java API 超时或异常 | 降级答复 + 建单 + 告警，**绝不编造事实** |
| 敏感词/投诉情绪/身份冲突/未绑定查个人安排 | 直接转人工或引导绑定 |

工单落 `agent_center.handoff_ticket`（不再是内存列表），创建后按 **Q1（1C）双通道提醒人工**：① Agent 出站器调用企微应用消息 API，实时推送给本租户绑定的教务坐席（不依赖坐席登录管理端）；② 同步经现网 `MessageNotifyService`（调用 message-service 8090，best-effort 落 `message_center` 站内信）写一条站内留痕，坐席在 `agent-ops.html` 实时排队可见。两路均以 `ticket_id` 关联，站内信失败不阻断企微推送、只记日志告警。家长侧收到「已登记（工单号 xxx），教务老师会联系您」。

---

## 6. 回调与消息闭环

### 6.1 入站（企微 → Agent）

1. `POST /agent/wecom/callback`：限制 body ≤ 1 MB；按 query 中的 `corp_id/agent_id`（或路由前缀）取租户配置。
2. `crypto.verify_signature` 用 `hmac.compare_digest` 恒定时间比较；校验 `timestamp` ±300s 防重放；`decrypt` 后校验 `receive_id == corp_id`、校验 PKCS7 填充与长度。
3. **从解密后的明文 XML 取 `MsgId`**（修复 v1.0 从加密外层取的错误）；Redis `SET msg:{MsgId} 1 NX EX 86400` 幂等；**Redis 不可用直接返回 503 让企微重试，不允许跳过幂等**。
4. 解析 `FromUserName / ToUserName / Content / CreateTime / MsgType`，构造标准化 `InboundMessage{tenant_id, external_userid, unionid?, openid?, msg_id, text, ...}` 写入 Redis Stream `agent:inbox`，立即返回 `"success"`（< 5s）。

### 6.2 异步处理与出站（Agent → 企微）

`worker.py`（多消费者）从 Stream 消费 → `core/handler.py` 编排 → 调用 Java 只读 API → 组装回复 → 调用企微「发送应用消息 / 发送消息（微信客服）」API 回复家长；若 `handoff=True` 同步写工单并触发 1C 双通道提醒（企微应用消息 + 消息中心站内留痕）。失败进入重试队列（3 次指数退避）与死信告警；全链路记录 `message_log`（只存内容哈希/脱敏摘要，原始消息加密留存天数按第 3.1 节 Q4 配置执行，到期清理任务按租户生效值逐租户扫描）。

---

## 7. Web 端：类似 classroom 并入现有管理端

### 7.1 集成方式（完全对齐 `classroom_monitor` 模式）

现网 `frontend/admin.html` 已有成熟范式：
- 菜单项 `<div class="menu-item" key="classroom_monitor" data-module="classroom">`；
- 事件分支 `window.embedPageInCenter(dynamicContentCenter, 'classroom-ops.html', null, '课堂监控'); return;`；
- `frontend/js/public/feature-flags.js` 按 `/api/v1/eclassroom/config` 的 `enabled` 控制 `data-module="classroom"` 显隐；
- nginx `booking.conf:122` 为内嵌页单独放行 `X-Frame-Options: SAMEORIGIN` 整套安全头。

Agent 照此落地：

| 位置 | 新增/修改 | 说明 |
|---|---|---|
| `frontend/admin.html` | 菜单新增 `<div class="menu-item" key="agent_console" data-module="agent">智能客服</div>`；`case "agent_console": window.embedPageInCenter(dynamicContentCenter, 'agent-ops.html', null, '智能客服'); return;` | 复用 `embedPageInCenter`，iframe 内嵌，不丢左侧菜单上下文 |
| `frontend/agent-ops.html` | 新增独立运营台，`embed=1` 隐藏自身 header，自带登录态与管理员鉴权 | 旧书签/深链直接访问仍是完整页面（同 `classroom-ops.html` 口径） |
| `frontend/js/agent/*.js` | 新增页签逻辑：会话观察/坐席接管、工单、绑定审核、渠道与知识配置、质检指标 | 顶层 IIFE；onclick 用 `window.*`；同文件禁同名函数 |
| `frontend/js/public/feature-flags.js` | 扩展 `data-module="agent"` 与 `agentConfig`（`STORAGE_KEY='agentConfig'`），沿用 `VERIFIED_KEY` 同标签页核对与「未核对先显示、核对后收敛」双保险 | 避免缓存脏导致菜单永久消失（feature-flags.js 既有教训） |
| `frontend/js/public/auth.js`、`api.js` | 登录响应写入 `agentConfig`；启动按需补拉 `/api/v1/agent/config` | 与 `eclassroomConfig` 同步 |
| `shared/apiPaths.js` + `shared/domain/*.js` | 新增 Agent 端点与状态枚举，四步同步（`sync-miniprogram-shared` → `check-shared-sync` → `gen-shared-bridge` → `frontend/build.js`） | 沿用项目前端铁律 |
| `deploy/nginx/booking.conf` | 内嵌页白名单正则扩充为 `^/(promo\|auditLog\|classroom-ops\|legal\|agent-ops)\.html$`；整套安全头重发 + `expires -1`；新增 `location ^~ /agent/ { proxy_pass http://127.0.0.1:8093; }` | `add_header` 覆盖式继承；API location 加 `^~` |

> `frontend/build.js` 自动扫描 `frontend/*.html` 与 `frontend/js/**/*.js`，新增页面与脚本自动进入 dist；构建命令：`CODEBUDDY_SAFE_DELETE_ENABLED=0 node frontend/build.js`。**不改动 `classroom-app/` 与现有家长端页面**。

### 7.2 Web 端功能页签

| 页签 | 功能 | 权限 |
|---|---|---|
| 会话观察 / 坐席接管 | 实时会话列表、问答与工具调用轨迹、人工接管/回复/关闭、SLA 计时 | 租户/平台管理员、教务坐席 |
| 工单与提醒 | 待处理/处理中/已关闭队列、来源意图、关联家长与子女、回复归档 | 同上 |
| 绑定审核（Q2） | 待审核/冲突改绑/解绑记录，点「核对手机号」调 `/api/v1/agent/verify/guardian` 后通过或驳回，写 `binding_audit` | 租户/平台管理员 |
| 渠道与知识配置（Q3/Q4） | 多企微应用/客服账号管理（`(corp_id, agent_id)` 级凭据、时区、启停）、坐席接收人配置、消息原文留存天数（按租户覆盖，空=跟随平台默认）、别名词典、意图与话术模板、开关灰度 | 租户/平台管理员 |
| 质检与指标 | 自动解决率、转人工率、事实错误抽查、越权拦截数、回调时延 P95、企微/站内双通道通知到达率 | 租户/平台管理员 |

> 留存天数配置项由平台端 `sys_system_config.agent.message.retention.days` 提供默认值（现网「系统配置」菜单维护），租户端在「渠道与知识配置」填写覆盖值；两者都在 UI 明确展示最终生效天数与下次清理时间。

### 7.3 后端管理端点与鉴权

| 端点 | 鉴权规则（`AuthzRules.java` 新增） | 说明 |
|---|---|---|
| `GET /api/v1/agent/config` | `ALL_ROLES` | 本租户 `{enabled, time_zone, ...}`，供菜单显隐（类比 `/api/v1/eclassroom/config`） |
| `GET /api/v1/agent/conversations`、`/tickets`、`/bindings` | `PLATFORM_OR_TENANT_ADMIN` | 坐席台只读，方法体 `permissionCheck` 二次兜底 |
| `POST /api/v1/agent/tickets/{id}/takeover`、`/reply`、`/close` | `PLATFORM_OR_TENANT_ADMIN` | 人工接管与回复，写审计 |
| `POST /api/v1/agent/bindings/audit` | `PLATFORM_OR_TENANT_ADMIN` | 人工审核通过/驳回、改绑、解绑，调 `verify/guardian` 并写 `binding_audit` |
| `POST /api/v1/agent/channels/save`、`/config/update` | `PLATFORM_OR_TENANT_ADMIN` | 多企微应用增删改启停、坐席接收人、留存天数覆盖、词典与话术配置；写审计并主动失效 Redis 缓存 |
| `POST /api/v1/agent/query/*` | **HMAC 白名单**（四处同步），不走 JWT | Agent 内部只读问答，详见 3.2 |

> 端点刻意避开 `/api/v1/message`（8090 消息中心）与 `/api/v1/classrooms/**`（8092 课堂服务）；所有 `/api/v1/agent/*` 角色层规则必须进 `AuthzRules`，否则 `check-authz` 守卫会红。

---

## 8. 数据库设计（Agent 自有库 + 现网配置表）

### 8.1 `agent_center`（Agent 自有库，读写，物理隔离于 `lesson_appointment`）

| 表 | 关键字段 | 说明 |
|---|---|---|
| `parent_binding`（修正） | `binding_id, tenant_id, external_userid, wx_openid, wx_unionid, student_id VARCHAR(36), student_name, guardian_phone(<hmac>:<aes>), verified, bind_source, status, created_at, updated_at` | 1:N 绑定；应用层幂等与冲突检测；`bind_source` 取 `pending_audit` / `admin_audit` / `wecom_contact`（预留官方组件）；不复用 `wx_userid` |
| `binding_audit`（新增，Q2） | `audit_id, tenant_id, binding_id, student_id, external_userid, action(提交/通过/驳回/改绑/解绑), reviewer, phone_match, reason, created_at` | 人工审核与改绑全留痕，支撑质检与争议追溯 |
| `handoff_ticket`（新增，落地 T5） | `ticket_id, tenant_id, external_userid, student_id, intent, reason, context_json, status(待处理/处理中/已关闭), assignee, notify_wecom_status, notify_inbox_status, created_at, closed_at` | 转人工工单，替代内存 `TICKETS`；记录 1C 双通道通知送达状态 |
| `message_log`（新增，落地 T6） | `log_id, tenant_id, msg_id, channel, external_userid, direction, content_hash, intent, tool_called, reply_status, latency_ms, created_at` | 全量留痕；原始敏感内容加密存储，留存天数按 Q4 配置执行 |
| `agent_session`（新增） | `session_key, tenant_id, slots_json, pending_candidates, clarify_count, updated_at` | 多轮澄清状态（亦可全放 Redis，DB 作审计备份） |

### 8.2 `lesson_appointment`（现网新增平台级配置表）

`sys_tenant_agent_config`：见 3.1；`tenant_id` 为业务归属列，在 `MyBatisPlusConfig.IGNORE_TABLES` 中显式排除租户插件（同 `sys_tenant_eclassroom`），业务层显式按 `tenant_id` 过滤，避免平台管理员视角被拼条件查空；唯一键 `(corp_id, agent_id)` 支撑 Q3 多应用。

`sys_system_config`：新增 `agent.message.retention.days`（`value_type=int`，`default_value=90`，`editable=1`，`config_group=general`），作为 Q4 平台默认留存天数；租户覆盖值存 `sys_tenant_agent_config.message_retention_days`，生效优先级见 3.1。

---

## 9. 安全与合规

| 项 | 措施 |
|---|---|
| 回调验签 | `hmac.compare_digest` 恒定时间比较；timestamp ±300s；receive_id 校验；PKCS7 与长度校验；body ≤ 1 MB |
| 幂等与限流 | 强制 Redis `MsgId` 幂等（不可用即 503）；按 `tenant_id + external_userid` 限频；异常高频告警 |
| 内部调用鉴权 | 独立 `AGENT_API_HMAC_KEY` + timestamp/nonce 防重放；不复用现网 `crypto.hmac-key`；不向 Agent 下发 `AES_KEY/HMAC_KEY` |
| 密钥管理 | 全部走环境变量（与现网 `AES_KEY`/`HMAC_KEY` 对齐），`.env` 不入库；配置中心/Docker secret 注入 |
| 隐私最小化 | 手机号/姓名送 LLM 前脱敏；`message_log` 存哈希；原文加密留存按 Q4 生效配置（租户覆盖 > 平台默认 > 90 天）到期自动清理，摘要与工单审计不随原文删除；敏感问题（缴费/投诉/身份冲突）直接转人工 |
| 越权防线 | 绑定写接口不接受前端伪造身份；个人课次按已绑定 `student_ids` + `tenant_id` 双过滤；管理端端点进 `AuthzRules` + 方法体二次校验 |
| 审计 | 绑定/解绑/改绑、坐席接管、配置变更全部留痕（操作人、租户、IP、时间） |

---

## 10. 部署、配置与工程规范

| 组件 | 端口/位置 | 配置与路由 |
|---|---|---|
| Python Agent（API + Worker） | `8093` | `AGENT_API_HMAC_KEY`、`REDIS_*`、`AGENT_DB_*`、`WECOM_CORP_ID`；nginx `location ^~ /agent/` |
| 现网 Java `api` 服务 | `8081` | 新增 `/api/v1/agent/query/*`（HMAC 白名单）、`/api/v1/agent/config` 与管理端点（JWT + `AuthzRules`） |
| 消息中心 / 课堂服务 | `8090` / `8092` | 保持不动；人工通知可复用现网消息能力 |
| Web 管理端 | `frontend/dist` | `admin.html` 内嵌 `agent-ops.html`；nginx 内嵌页白名单扩充 |
| Redis | 既有实例 | `MsgId` 幂等、会话状态、Stream 队列、字典缓存、HMAC nonce |
| MySQL `agent_center` | 既有实例新建库 | 执行 `ai-agent/src/sql/agent_schema.sql`（按 8.1 修正） |

**工程门禁**（沿用项目守卫体系）：
- 新增/修改 `/api/v1/agent/*` 后跑 `npm run check:authz`、`check:endpoints`、`check:admin-self-lock`、`check:headers`；四处免登录白名单同步；
- 前端改动跑 `CODEBUDDY_SAFE_DELETE_ENABLED=0 node frontend/build.js`（含 origin lint、共享术语镜像同步）；
- Agent 侧新增离线契约测试：跨租户 0 命中、`user.name` 非密文、`student_id` UUID、绑定鉴权、MsgId 幂等、周期排期展开与 Java `class-instances` 一致；
- 每次 Java 改动后跑 `bash build_smoke.sh compile`。

---

## 11. 分期实施与验收

| 阶段 | 内容 | 门禁/验收 |
|---|---|---|
| **阶段 0：基础与 P0 清零** | `sys_tenant_agent_config`、Java 只读问答 API、四处白名单、`agent_center` DDL 修正、回调幂等与出站闭环、Web 菜单与开关骨架 | 跨租户 0 命中；姓名无密文；UUID 绑定成功；伪造身份被拒；回调重复消息 0 重复回复；`/agent/config` 控制菜单显隐 |
| **阶段 1：影子模式** | 企微群/客服接入，只生成建议答复由人工对照，坐席台可观察 | 抽样 ≥200 条，意图准确率 ≥85%，**事实错误 0** |
| **阶段 2：辅助回复** | 公共课表自动答；个人安排与转人工人工确认；绑定审核上线 | 采纳率 ≥70%，无越权事件，转人工通知延迟 ≤10s |
| **阶段 3：自动答疑** | 全量放开 + 质检看板 | 回调 P95 ≤5s；自动解决率 ≥60%；「无法回答」转人工覆盖率 100%；身份越权/密文泄露 = 0 |
| **阶段 4：扩展** | 主动上课提醒、多语言（复用 `sys_term` 三级词表）、多校区策略 | 按业务排期 |

---

## 12. 变更清单（变更 / 调用方 / 验证）

| 变更 | 调用方 | 验证 |
|---|---|---|
| Java 新增 `AgentQueryController` + `AgentReadonlyService`（只读模板、租户、解密、课次展开） | `ai-agent/src/app/adapter/java_query.py` | 跨租户用例 0 命中；姓名明文；周期课时长与 `class-instances` 一致 |
| Java 新增 `AgentConfigController` / `AgentConsoleController` + `AuthzRules` 规则 | `frontend/agent-ops.html`、`admin.html`、`feature-flags.js` | `check:authz` 通过；菜单随 `enabled` 显隐且缓存脏可自愈 |
| 四处免登录白名单增加 `/api/v1/agent/query/*` | SecurityConfig / JwtFilter / WebMvcConfig / check-authz | `check:authz` 与离线冒烟全绿，管理端端点仍受 JWT 保护 |
| Python 删除 `repository.py` 直连业务库，改 `adapter/java_query.py`；`nlu.py` 词典改拉 `/api/v1/agent/dict` | `handler.py`、`tools.py` | 真库模式下教师/课程识别可用率 ≥90%，无演示数据残留 |
| Python `main.py` 回调拆分为验签/解密/幂等/入队 + `worker.py` 异步 + 企微出站 | 企微回调 | 重放/重复 MsgId 0 重复回复；回调响应 <5s；家长收到答复 |
| `parent_binding` 改 UUID、手机号复合格式、去除公网绑定写接口 | `binding.py`、`agent-ops.html` 绑定审核 | UUID 写入成功；手机号不匹配被拒；未授权接口 401/403 |
| `frontend/admin.html` + `agent-ops.html` + `feature-flags.js` + nginx 白名单/反代 | 管理端用户、nginx | iframe 正常显示无 X-Frame-Options 拒绝；`frontend/build.js` 通过 |
| 1C 双通道通知：Agent 企微应用消息 + `MessageNotifyService` 站内留痕，工单记送达状态 | 教务坐席、message-service(8090) | 建单后企微推送与站内信均到达；站内信失败不阻断推送且告警 |
| 2C 人工审核：`parent_binding` 初始 `verified=0`、审核单 + `binding_audit` + 管理端审核页签 | 教务管理员、家长 | 未审核不可查个人安排；核对通过后 `verified=1`；改绑/驳回留痕 |
| 3B 多应用配置：`sys_tenant_agent_config` 按 `(corp_id, agent_id)` 多应用管理 + 缓存失效 | 租户管理员 | 同租户两个应用各自回调验签通过、租户数据一致、互不影响 |
| 4D 可配置留存：`sys_system_config.agent.message.retention.days` + 租户覆盖列 + 到期清理任务 | 平台/租户管理员、清理定时任务 | 按租户生效天数清理原文；摘要与审计保留；改配置后下次清理生效 |

---

## 13. 已确认结论（2026-12-24 定稿）

| 编号 | 确认结论 | 落地位置与后续动作 |
|---|---|---|
| Q1 | **1C**：企微应用消息推送 + 消息中心站内留痕，两者都要 | 第 5.2、6.2、7.2、8.1、12 节；坐席接收人绑定在「渠道与知识配置」维护 |
| Q2 | **2C**：先按教务人工审核落地，后续再接企微「手机号快速验证」 | 第 4.2、7.2、8.1、12 节；官方组件开通后仅替换核验入口，`verify/guardian` 契约不变 |
| Q3 | **3B**：一个租户可绑定多个企微应用 / 客服账号 | 第 3.1、7.2、8.2、12 节；管理端开放多应用配置页 |
| Q4 | **4D（加配置）**：留存期限可配置，平台默认 + 租户覆盖 | 第 3.1、7.2、8.2、9、12 节；平台默认 90 天，租户可按自身合规要求覆盖 |

> 四项均已闭环，无剩余阻断决策；可直接进入阶段 0 实施。

---

🔔🔔🔔
