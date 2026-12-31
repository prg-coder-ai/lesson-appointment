/**
 * 智能客服 Agent 领域层（2026-12-24，WP6）
 *
 * 把「工单状态、1C 双通道通知状态、回复状态、绑定来源、质检指标」这些两端
 * 都要用、写错又不报错的枚举与派生口径收成唯一权威源。
 * Web 经 gen-shared-bridge 挂 window.AgentDomain；小程序经 sync-miniprogram-shared
 * 逐字节镜像共用同一份实现。零 DOM、零运行时 API 依赖。
 *
 * 状态取值与 agent_center DDL 完全一致：
 *   handoff_ticket.status：pending / processing / closed
 *   handoff_ticket.notify_wecom_status / notify_inbox_status：pending / sent / skipped_config / failed
 *   message_log.reply_status：auto / handoff / degraded / failed
 *   parent_binding.bind_source：pending_audit / admin_audit / wecom_contact
 */

export const AGENT_TICKET_STATUS = {
  pending: '待处理',
  processing: '处理中',
  closed: '已关闭'
};

export const AGENT_NOTIFY_STATUS = {
  pending: '待推送',
  sent: '已送达',
  skipped_config: '未配置',
  failed: '推送失败'
};

export const AGENT_REPLY_STATUS = {
  auto: '自动答复',
  handoff: '已转人工',
  degraded: '降级转人工',
  failed: '发送失败'
};

export const AGENT_BIND_SOURCE = {
  pending_audit: '待教务审核',
  admin_audit: '教务审核通过',
  wecom_contact: '企微官方核验'
};

/** 查不到枚举时原样返回，避免界面出现 undefined 或覆盖后端新增状态 */
export function agentStatusText(map, value) {
  if (!value) return '-';
  return map[value] || String(value);
}

export function agentTicketStatusText(value) {
  return agentStatusText(AGENT_TICKET_STATUS, value);
}

export function agentNotifyStatusText(value) {
  return agentStatusText(AGENT_NOTIFY_STATUS, value);
}

export function agentReplyStatusText(value) {
  return agentStatusText(AGENT_REPLY_STATUS, value);
}

export function agentBindSourceText(value) {
  return agentStatusText(AGENT_BIND_SOURCE, value);
}

/**
 * 由管理端已有只读列表派生质检指标，不编造后端不存在的 metrics 端点。
 *
 * 口径：
 *   - conversationCount：会话观察列表条数（后端 LIMIT 100，界面须标注「当前页」）
 *   - ticketCount / pendingCount / processingCount / closedCount：工单列表按 status 聚合
 *   - wecomSentRate / inboxSentRate：非 pending 工单中两路已送达占比（分母为 0 时返回 null）
 *   - autoResolveRate：会话中 last_reply_status === 'auto' 的占比（当前页样本）
 *   - handoffRate：会话中 last_reply_status 为 handoff / degraded / failed 的占比
 *
 * 返回百分比数值并保留 1 位小数；样本不足时返回 null 由 UI 显示「-」，不伪装成 0%。
 */
export function agentQualityMetrics(conversations, tickets) {
  const convs = Array.isArray(conversations) ? conversations : [];
  const tks = Array.isArray(tickets) ? tickets : [];
  const countBy = (rows, field, value) => rows.filter((r) => r && r[field] === value).length;
  const rate = (num, den) => den > 0 ? Math.round((num * 1000) / den) / 10 : null;

  const pending = countBy(tks, 'status', 'pending');
  const processing = countBy(tks, 'status', 'processing');
  const closed = countBy(tks, 'status', 'closed');
  const notified = tks.filter((r) => r && r.notifyWecomStatus && r.notifyWecomStatus !== 'pending');
  const notifiedInbox = tks.filter((r) => r && r.notifyInboxStatus && r.notifyInboxStatus !== 'pending');
  const autoCount = countBy(convs, 'lastReplyStatus', 'auto');
  const handoffCount = convs.filter((r) => r && ['handoff', 'degraded', 'failed'].includes(r.lastReplyStatus)).length;

  return {
    conversationCount: convs.length,
    ticketCount: tks.length,
    pendingCount: pending,
    processingCount: processing,
    closedCount: closed,
    wecomSentRate: rate(countBy(notified, 'notifyWecomStatus', 'sent'), notified.length),
    inboxSentRate: rate(countBy(notifiedInbox, 'notifyInboxStatus', 'sent'), notifiedInbox.length),
    autoResolveRate: rate(autoCount, convs.length),
    handoffRate: rate(handoffCount, convs.length)
  };
}
