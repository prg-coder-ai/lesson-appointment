-- =====================================================================
-- 智能客服 Agent：渠道表增加 secret 加密列（3B 多应用 / 出站与 1C 通知）
-- 库：lesson_appointment
-- 日期：2026-12-28
--
-- 为什么要加：`sys_tenant_agent_config` 此前只存回调凭据 token / encoding_aes_key，
--   多应用出站（主动发消息、转人工通知）所需的 Secret 只能来自环境变量
--   CALLBACK_CHANNELS 或全局 SECRET，管理端无法按应用维护。
--   新增 `secret` 列，与 token / encoding_aes_key 一样由管理端 `/channels/save`
--   经 AES-256-GCM 加密写入，出参只回 hasSecret 布尔，不回显明文或密文。
--
-- 存量环境执行本文件即可（幂等：ADD COLUMN 前先判存在）。
-- 新环境直接跑 20261224-0015-agent-base.sql（已含该列）。
-- =====================================================================

USE `lesson_appointment`;

SET @s := (SELECT COUNT(*) FROM information_schema.COLUMNS
           WHERE TABLE_SCHEMA = 'lesson_appointment' AND TABLE_NAME = 'sys_tenant_agent_config'
             AND COLUMN_NAME = 'secret');
SET @ddl := IF(@s = 0,
  'ALTER TABLE `sys_tenant_agent_config` ADD COLUMN `secret` varchar(256) DEFAULT NULL COMMENT ''应用 Secret（AES-GCM 加密存储，出站与转人工通知用；NULL=回退 CALLBACK_CHANNELS/SECRET）'' AFTER `encoding_aes_key`',
  'DO 0');
PREPARE st FROM @ddl; EXECUTE st; DEALLOCATE PREPARE st;
