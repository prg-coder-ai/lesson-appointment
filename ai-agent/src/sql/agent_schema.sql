-- =====================================================================
-- Agent 自有库 DDL（读写）—— agent_center，物理隔离于 lesson_appointment
--
-- 对应设计：v1.1 第 4.2、5.2、6.2、8.1 节 + 1C/2C/4D 已确认结论
-- WP1 修正要点：
--   1. parent_binding.student_id 改 VARCHAR(36) UUID（对齐 user.user_id）
--   2. guardian_phone 改为与 CryptoUtil 一致的 <hmac>:<base64(AES-GCM)> 复合格式，
--      删除独立 phone_search_idx 列（不自建第二套索引语义）
--   3. 去三 nullable 字段联合唯一键，改普通索引 + 应用层幂等/冲突检测
--   4. verified 默认 0、bind_source 默认 pending_audit（2C 教务人工审核）
--   5. 新增 binding_audit / handoff_ticket / message_log / message_content / agent_session
--   6. message_content 独立存加密原文，支撑 4D 按租户逐条清理且不动摘要与审计
-- =====================================================================

-- 家长—学生绑定表（1:N：一个微信身份可绑多名子女）
-- 身份可信度来自企业微信回调验签；学生归属经 Java /api/v1/agent/verify/guardian 核对。
CREATE TABLE IF NOT EXISTS parent_binding (
    binding_id       BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
    tenant_id        BIGINT       NOT NULL DEFAULT 0 COMMENT '租户 ID（业务归属列）',
    external_userid  VARCHAR(64)  NULL COMMENT '企业微信外部联系人 ID',
    wx_openid        VARCHAR(64)  NULL COMMENT '公众号/小程序 openid',
    wx_unionid       VARCHAR(64)  NULL COMMENT '开放平台 unionid，匹配优先级最高',
    student_id       VARCHAR(36)  NOT NULL COMMENT '绑定子女 UUID → 业务库 user.user_id（role=student）',
    student_name     VARCHAR(50)  NOT NULL DEFAULT '' COMMENT '学生姓名快照（展示用，避免每次回查业务库）',
    guardian_phone   VARCHAR(255) NULL COMMENT '监护人手机号 <hmac>:<base64(AES-GCM)>，口径同 user.phone',
    verified         TINYINT      NOT NULL DEFAULT 0 COMMENT '0 待审核 / 1 已核对',
    bind_source      VARCHAR(20)  NOT NULL DEFAULT 'pending_audit'
                     COMMENT 'pending_audit 待教务审核 / admin_audit 教务审核通过 / wecom_contact 企微手机号快速验证（预留）',
    status           VARCHAR(16)  NOT NULL DEFAULT 'active' COMMENT 'active 生效 / unbound 已解绑',
    created_at       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    KEY idx_tenant_status (tenant_id, status, verified),
    KEY idx_external (external_userid),
    KEY idx_unionid (wx_unionid),
    KEY idx_openid (wx_openid),
    KEY idx_student (student_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='家长—学生绑定（2C 人工审核，应用层幂等与冲突检测）';

-- 匹配优先级：wx_unionid → external_userid → wx_openid；
-- 仅取 verified = 1、status = 'active' 的绑定。
-- 冲突口径：同一身份 + 同一学生幂等；学生已被其他身份生效绑定则报冲突进人工审核；
--          同一身份绑多名子女 1:N 允许。三字段均可空，故不使用联合唯一键。

-- 绑定审核与改绑留痕（2C，支撑质检与争议追溯）
CREATE TABLE IF NOT EXISTS binding_audit (
    audit_id         BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
    tenant_id        BIGINT       NOT NULL COMMENT '租户 ID',
    binding_id       BIGINT UNSIGNED NOT NULL COMMENT '关联 parent_binding.binding_id',
    student_id       VARCHAR(36)  NOT NULL COMMENT '学生 UUID',
    external_userid  VARCHAR(64)  NULL COMMENT '企微外部联系人 ID',
    action           VARCHAR(16)  NOT NULL COMMENT 'submit 提交 / approve 通过 / reject 驳回 / rebind 改绑 / unbind 解绑',
    reviewer         VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '审核人（管理端账号）',
    phone_match      TINYINT      NULL COMMENT '手机号核对结果：1 匹配 / 0 不匹配 / NULL 未核对',
    reason           VARCHAR(255) NOT NULL DEFAULT '' COMMENT '审核说明或驳回原因',
    created_at       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_tenant_binding (tenant_id, binding_id),
    KEY idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='家长—学生绑定审核留痕（2C）';

-- 转人工工单（替代 v1.0 内存 TICKETS；1C 双通道通知送达状态）
CREATE TABLE IF NOT EXISTS handoff_ticket (
    ticket_id            VARCHAR(64)  PRIMARY KEY COMMENT '工单号（对外可见）',
    tenant_id            BIGINT       NOT NULL COMMENT '租户 ID',
    external_userid      VARCHAR(64)  NULL COMMENT '企微外部联系人 ID',
    student_id           VARCHAR(36)  NULL COMMENT '关联学生 UUID（可空）',
    intent               VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '触发意图',
    reason               VARCHAR(255) NOT NULL DEFAULT '' COMMENT '转人工原因',
    context_json         TEXT         NULL COMMENT '会话脱敏上下文',
    status               VARCHAR(16)  NOT NULL DEFAULT 'pending' COMMENT 'pending 待处理 / processing 处理中 / closed 已关闭',
    assignee             VARCHAR(64)  NULL COMMENT '接管坐席',
    notify_wecom_status  VARCHAR(16)  NOT NULL DEFAULT 'pending' COMMENT '企微应用消息推送状态',
    notify_inbox_status  VARCHAR(16)  NOT NULL DEFAULT 'pending' COMMENT '消息中心 8090 站内留痕状态',
    created_at           DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    closed_at            DATETIME     NULL,
    KEY idx_tenant_status (tenant_id, status, created_at),
    KEY idx_external (external_userid)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='转人工工单（1C 双通道通知）';

-- 消息留痕：只存内容哈希与脱敏摘要，不存原文（4D 清理不删本表）
CREATE TABLE IF NOT EXISTS message_log (
    log_id          BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
    tenant_id       BIGINT       NOT NULL COMMENT '租户 ID',
    msg_id          VARCHAR(128) NOT NULL COMMENT '企微 MsgId 或出站消息 ID',
    channel         VARCHAR(20)  NOT NULL DEFAULT 'wecom_group' COMMENT 'wecom_group / wecom_kf',
    external_userid VARCHAR(64)  NULL COMMENT '企微外部联系人 ID',
    direction       VARCHAR(8)   NOT NULL COMMENT 'inbound / outbound',
    content_hash    CHAR(64)     NOT NULL COMMENT '原文 SHA-256 哈希（去重与质检）',
    intent          VARCHAR(64)  NULL COMMENT '识别意图',
    tool_called     VARCHAR(255) NULL COMMENT '调用的只读查询端点',
    reply_status    VARCHAR(16)  NOT NULL DEFAULT '' COMMENT 'auto / handoff / degraded / failed',
    latency_ms      INT          NULL COMMENT '处理耗时（毫秒）',
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_msg_direction (tenant_id, msg_id, direction),
    KEY idx_tenant_created (tenant_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='消息留痕（哈希与脱敏摘要，不删）';

-- 加密原文独立存储：按 4D 生效天数逐租户清理，仅删本表
CREATE TABLE IF NOT EXISTS message_content (
    content_id     BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
    tenant_id      BIGINT       NOT NULL COMMENT '租户 ID（清理任务按此逐租户扫描）',
    log_id         BIGINT UNSIGNED NOT NULL COMMENT '关联 message_log.log_id',
    content_cipher TEXT         NOT NULL COMMENT '原文 AES-GCM 密文',
    created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_tenant_created (tenant_id, created_at),
    KEY idx_log (log_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='消息原文加密存储（4D 到期清理，摘要与审计不删）';

-- 多轮澄清会话状态（Redis 为主，DB 作审计备份）
CREATE TABLE IF NOT EXISTS agent_session (
    session_key        VARCHAR(128) PRIMARY KEY COMMENT '会话键（tenant_id + external_userid）',
    tenant_id          BIGINT       NOT NULL COMMENT '租户 ID',
    slots_json         TEXT         NULL COMMENT '已抽取槽位',
    pending_candidates TEXT         NULL COMMENT '待消歧候选列表',
    clarify_count      INT          NOT NULL DEFAULT 0 COMMENT '澄清轮次，达 2 轮未收敛转人工',
    updated_at         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    KEY idx_tenant (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='多轮澄清会话状态（审计备份）';
