【2026-12-28 07:40】

# Java 版 Agent：渠道表 `secret` 加密列（管理端可维护出站密钥）

> 依据：《Java版Agent阶段4-渠道热生效与代理前端切换代码说明-20261228-0645-小伴.md》第 6 节「已知边界」——
> `sys_tenant_agent_config` 此前只有 `token / encoding_aes_key` 两列加密凭据，多应用出站与 1C 转人工通知所需的
> `secret` 只能来自环境变量 `CALLBACK_CHANNELS` 或全局 `SECRET`，管理端无法按应用维护。  
> 分支：`ai_agent`

---

## 1. DDL：新增 `secret` 加密列

| 文件 | 变更 |
| --- | --- |
| `deploy/sql/patch/20261228-0730-agent-channel-secret.sql` | 新增幂等补丁：`information_schema.COLUMNS` 判存在后再 `ALTER TABLE sys_tenant_agent_config ADD COLUMN secret varchar(256) NULL COMMENT ... AFTER encoding_aes_key` |
| `deploy/sql/patch/20261224-0015-agent-base.sql` | 新环境基线同步补列（`secret varchar(256) DEFAULT NULL`），新库一次到位 |

```sql
-- 存量环境执行（幂等，可重复跑）
mysql -u <admin> -p lesson_appointment < deploy/sql/patch/20261228-0730-agent-channel-secret.sql
```

列可空：存量行保持 `NULL`，解析时回退环境变量，不强制回填；新值由管理端 `/channels/save` 经 AES-256-GCM 加密写入（与现网 `CryptoUtil` 的 `Base64(IV‖密文‖Tag)` 互通）。

## 2. 后端改动

| 文件 | 变更 |
| --- | --- |
| `dto/AgentAdminDTO.java` | `ChannelSaveRequest` 末尾追加 `String secret`；`ChannelView` 末尾追加 `boolean hasSecret`（**只增不改**：现网既有字段顺序原样保留，明密文均不出参） |
| `service/AgentConsoleService.java` | `listChannels` 查询 `secret` 列并输出 `hasSecret`；`saveChannel` 可选加密 `secret`，新增写列、编辑 `secret = COALESCE(?, secret)`（留空视为不改） |
| `service/ChannelRegistryService.java` | 主库/缓存查询补 `secret` 列；`decodeDbRow` 对非空 `secret` 解密，失败同 token 一样 fail-closed；`resolve` 主库 secret 非空优先，为空才回退 `CALLBACK_CHANNELS` → 全局 `SECRET` |

### 关键行为

1. **解析优先级**：主库 `secret` 密文非空且解密成功 → 直接使用（不再被环境变量覆盖）；`NULL`/空 → `CALLBACK_CHANNELS` 同名项 → 全局 `SECRET`。
2. **fail-closed**：主库行 `secret` 非空但 AES-GCM 解密失败（换密钥/脏数据）→ 该渠道整体不可用，回调 403，不回退其它租户配置。
3. **不泄露**：`ChannelView` 只回 `hasSecret` 布尔；Redis `agent:channel:*` 仍只缓存密文（含 `secret` 密文），日志与审计不落凭据明文。
4. **编辑语义**：`/channels/save` 编辑时 `secret` 留空或空白 → 保留库中原密文；填值 → 覆盖为新密文。`token / encoding_aes_key` 维持原语义（每次必填）。
5. **热生效**：保存后照旧 `evict` 新旧 `agent:channel:<corp_id>:<agent_id>`，下一回调/出站即用新 secret。

## 3. 管理端前端

| 文件 | 变更 |
| --- | --- |
| `frontend/agent-ops.html` | 渠道表单新增 `SECRET` 输入框（可选，加密存储不回显，留空=保持原值/回退环境变量） |
| `frontend/js/agent/ops.js` | 表单填入/清空联动；保存体新增 `secret: val('ao-ch-secret') || null`；列表新增「应用Secret」列（已配置 / 回退环境变量），列数 10 → 11 |

已走四步同步（`sync-miniprogram-shared` → `check:shared-sync` → `gen-shared-bridge` → `frontend/build.js`，142 文件）。

## 4. 测试

- `AgentAdminServiceBehaviorTest`：`saveChannel` 断言 `secret` 密文落库且可解密为明文；新增「编辑留空保留原 secret」用例，断言 SQL 参数为 `null`（由 `COALESCE` 保留原密文）。
- `ChannelRegistryServiceTest`：新增「主库 secret 解密后优先于环境变量/全局」「secret 密文损坏 fail-closed」「缓存只存密文不落明文 secret」用例；原 env/全局回退用例保留。
- `AgentAdminContractAlignmentTest`：跨工程 DTO 白名单改为「现网字段 + 末尾声明式扩展」，显式钉住 `ChannelSaveRequest.secret` 与 `ChannelView.hasSecret` 两个新增字段。

## 5. 验证结果

| 项 | 结果 |
| --- | --- |
| `mvn test` | **52/52 通过**（新增 3 项） |
| `mvn package` | 通过，可执行 jar 正常构建 |
| `pytest -q ai-agent/src/tests` | **61 passed**，无回归 |
| 前端四步同步 + 构建 | 通过（142 文件，`node --check ops.js` 通过） |
| 项目守卫 | 见提交说明（`check:app-www` 为既有 `classroom-launch` 环境项） |

## 6. 边界与后续

- Python 版 `ai-agent/src` 不读主库、仅用 `CALLBACK_CHANNELS`，本次未改；如 Python 版也需读该列，需另开「Python 直连主库渠道表」议题（当前架构约定 Python 不直连 `lesson_appointment`）。
- 清空已存 `secret` 回到环境变量回退：当前接口「留空=保留原值」，暂未提供显式清零；确需清零可由 DBA 置 `NULL` 或后续加 `clearSecret` 布尔参数。
- 应用 `secret` 不参与回调验签，只用于出站（`WecomOutboundService` 发消息 / 1C 转人工通知）；回调验签仍只用 `token / encoding_aes_key`。
