-- =====================================================================
-- Agent 自有库 DDL（读写）—— 与业务排期库 lesson_appointment 物理隔离
--
-- 归属：本库存放 Agent 侧数据（家长—学生绑定、工单、消息日志等）；
-- 业务排期库保持只读，字段与状态枚举对照见 schema_readonly.sql。
-- 默认库名 agent_center（配置见 .env.example 的 AGENT_DB_*）。
-- =====================================================================

-- 家长—学生绑定表（1:N：一个微信身份可绑多名子女）
-- 身份可信度来自企业微信回调签名校验；学生归属经业务只读库手机号核对。
CREATE TABLE IF NOT EXISTS parent_binding (
    binding_id       BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
    tenant_id        BIGINT       NOT NULL DEFAULT 0 COMMENT '租户 ID（对齐业务库 tenant_id）',
    external_userid  VARCHAR(64)  NULL COMMENT '企业微信外部联系人 ID',
    wx_openid        VARCHAR(64)  NULL COMMENT '公众号/小程序 openid',
    wx_unionid       VARCHAR(64)  NULL COMMENT '开放平台 unionid，匹配优先级最高',
    student_id       BIGINT       NOT NULL COMMENT '绑定子女 → 业务库 user.user_id（role=student）',
    student_name     VARCHAR(50)  NOT NULL DEFAULT '' COMMENT '学生姓名快照（展示用，避免每次回查业务库）',
    guardian_phone   VARBINARY(255) NULL COMMENT '验证手机号（加密存储，口径同业务库 user.phone）',
    phone_search_idx VARCHAR(128)  NULL COMMENT '手机号 HMAC 搜索索引（口径同业务库 user 索引）',
    verified         TINYINT      NOT NULL DEFAULT 1 COMMENT '0 未验证 / 1 已验证',
    bind_source      VARCHAR(20)  NOT NULL DEFAULT 'wecom_contact'
                     COMMENT 'wecom_contact 企业微信侧校验 / admin_import 名册导入 / admin_manual 人工绑定',
    status           VARCHAR(16)  NOT NULL DEFAULT 'active' COMMENT 'active 生效 / unbound 已解绑',
    created_at       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_identity_student (wx_unionid, external_userid, student_id),
    KEY idx_external (external_userid),
    KEY idx_student (student_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='家长—学生绑定（Agent 自有库）';

-- 匹配优先级：wx_unionid → external_userid → wx_openid；
-- 仅取 verified = 1、status = 'active' 的绑定。
-- 冲突口径：
--   - 同一身份 + 同一学生：重复绑定幂等；
--   - 学生已被其他微信身份生效绑定：报冲突，人工解绑/改绑，不静默覆盖；
--   - 同一身份绑多名子女：1:N 允许。

-- ---------------------------------------------------------------------
-- 预留表（后续任务落地，当前仅占位）
-- ---------------------------------------------------------------------

-- T5 工单表 handoff_ticket：
--   ticket_id, external_userid, student_id, reason, context(JSON),
--   assignee, status(待处理/处理中/已关闭), created_at, closed_at

-- T6 消息日志表 message_log：
--   log_id, msg_id, channel, external_userid, direction, content_hash,
--   intent, tool_called, reply_status, latency_ms, created_at
