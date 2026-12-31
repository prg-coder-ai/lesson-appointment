-- =====================================================================
-- WP1：智能客服 Agent 现网配置底座（lesson_appointment）
-- 对应设计：v1.1 第 3.1 节（企微→租户映射 / 3B 多应用 / 4D 可配置留存）
-- 执行方式：mysql -u <admin> -p lesson_appointment < 本文件（可重复执行）
--
-- 注意：sys_tenant_agent_config 的 tenant_id 是「业务归属列」而非隔离列，
--       必须在 MyBatisPlusConfig.IGNORE_TABLES 中排除租户插件，
--       业务层显式按 tenant_id 过滤（与 sys_tenant_eclassroom 同因）。
-- =====================================================================

CREATE TABLE IF NOT EXISTS `sys_tenant_agent_config` (
  `config_id`              bigint       NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  `tenant_id`              bigint       NOT NULL COMMENT '业务归属租户 ID（非隔离列，业务层显式过滤）',
  `channel_type`           varchar(20)  NOT NULL DEFAULT 'wecom_group' COMMENT '渠道类型：wecom_group / wecom_kf',
  `corp_id`                varchar(64)  NOT NULL COMMENT '企业微信 CorpID（回调明文 ToUserName）',
  `agent_id`               varchar(64)  NOT NULL COMMENT '应用 AgentID / 微信客服账号 ID',
  `token`                  varchar(128) NOT NULL COMMENT '回调 Token（加密存储，密钥按租户隔离）',
  `encoding_aes_key`       varchar(128) NOT NULL COMMENT '回调 EncodingAESKey（加密存储）',
  `secret`                 varchar(256) DEFAULT NULL COMMENT '应用 Secret（加密存储，出站/转人工通知；NULL=回退 CALLBACK_CHANNELS/SECRET）',
  `time_zone`              varchar(64)  NOT NULL DEFAULT 'Asia/Shanghai' COMMENT '租户时区，用于 NLU 时间与排期展示',
  `status`                 varchar(16)  NOT NULL DEFAULT 'active' COMMENT 'active / disabled',
  `enabled`                tinyint      NOT NULL DEFAULT '0' COMMENT '智能客服总开关，与 /api/v1/agent/config 同源',
  `message_retention_days` int          DEFAULT NULL COMMENT '消息原文留存天数覆盖值；NULL=跟随平台默认',
  `created_at`             datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `updated_at`             datetime     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (`config_id`),
  UNIQUE KEY `uk_corp_agent` (`corp_id`,`agent_id`),
  KEY `idx_tenant` (`tenant_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
  COMMENT='租户-企微应用映射（3B 多应用 / 4D 留存覆盖 / 回调凭据）';

-- 4D 平台默认留存天数：租户 message_retention_days 非 NULL 时覆盖本值；
-- 代码兜底 90 天。INSERT IGNORE 保证重复执行不覆盖运营已改值。
INSERT IGNORE INTO `sys_system_config`
  (`config_key`, `config_value`, `config_name`, `config_group`, `value_type`, `default_value`, `remark`, `editable`)
VALUES
  ('agent.message.retention.days', '90', '智能客服消息原文留存天数（默认）', 'general', 'int', '90',
   '4D：租户 sys_tenant_agent_config.message_retention_days 非空时覆盖本值；仅清理加密原文，摘要与审计不删', 1);
