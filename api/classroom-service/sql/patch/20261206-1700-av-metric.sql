-- 在线课堂音视频性能采样表（2026-12-06）
-- 背景：临时探针只存浏览器内存，租户管理员无法回看；本表按「观察者 × 远端」
--       存时序采样，供管理端列表与曲线查询。
-- 幂等：CREATE TABLE IF NOT EXISTS，重复执行安全。
-- 兼容：新建库无需跑本脚本（classroom-schema.sql 已含同表）。

CREATE TABLE IF NOT EXISTS `classroom_av_metric` (
  `metric_id`   BIGINT       NOT NULL AUTO_INCREMENT,
  `tenant_id`   BIGINT       NOT NULL COMMENT '租户隔离：classroom 库无 TenantLine 拦截器，由服务端从 AuthContext 写入',
  `schedule_id` VARCHAR(64)  NOT NULL,
  `observer_id` VARCHAR(64)  NOT NULL COMMENT '采样者；服务端覆盖客户端传值，防止冒用他人身份上报',
  `peer_id`     VARCHAR(64)  NOT NULL COMMENT '被测量的远端 uid',
  `role`        VARCHAR(20)  NULL,
  `e2e_est`     INT          NULL COMMENT '端到端估算 ms = RTT/2 + 抖动缓冲 + 解码；任一项缺失为 NULL，不拿 0 冒充',
  `rtt`         INT          NULL,
  `jitter`      INT          NULL COMMENT '平均抖动缓冲延迟 ms',
  `target`      INT          NULL COMMENT '目标抖动缓冲 ms',
  `loss`        INT          NULL COMMENT '丢包数',
  `repaired`    INT          NULL COMMENT '补包数',
  `discarded`   INT          NULL COMMENT '丢弃数',
  `fps`         INT          NULL,
  `decode`      INT          NULL COMMENT '解码耗时 ms',
  `sync_proxy`  INT          NULL COMMENT '音画到达时间差代理值 ms',
  `e2e_real`    INT          NULL COMMENT '精确层实测端到端 ms（clock 模式）',
  `lip_sync`    INT          NULL COMMENT '精确层唇音偏移 ms',
  `clock_mode`  VARCHAR(10)  NOT NULL DEFAULT 'proxy' COMMENT 'proxy/clock',
  `interval_ms` INT          NOT NULL DEFAULT 5000,
  `created_at`  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`metric_id`),
  KEY `idx_tenant_time` (`tenant_id`, `created_at`),
  KEY `idx_schedule_time` (`schedule_id`, `created_at`),
  KEY `idx_observer` (`observer_id`, `created_at`),
  KEY `idx_peer` (`peer_id`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='在线课堂音视频性能采样（租户管理员查看）';
