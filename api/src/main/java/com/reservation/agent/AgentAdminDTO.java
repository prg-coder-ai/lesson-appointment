package com.reservation.agent;

import java.time.LocalDateTime;
import java.util.List;

/**
 * 智能客服 Agent 管理端点 DTO（WP3，出参白名单）。
 *
 * <p>所有出参均为显式字段白名单：绝不返回 {@code guardian_phone} 密文、
 * {@code context_json} 原文、{@code token} / {@code encoding_aes_key} 凭据明文。
 */
public final class AgentAdminDTO {

    private AgentAdminDTO() {
    }

    // ---------------- 显隐配置（GET /api/v1/agent/config）----------------

    /** 与课堂 /api/v1/eclassroom/config 同范式：enabled 是前端菜单显隐唯一判据。 */
    public record AgentConfigView(boolean enabled, String timeZone,
                                  Integer messageRetentionDays, int channelCount) {
    }

    // ---------------- 渠道配置（3B 多应用）----------------

    public record ChannelSaveRequest(Long configId, Long tenantId, String channelType,
                                     String corpId, String agentId, String token,
                                     String encodingAesKey, String timeZone,
                                     String status, Boolean enabled, Integer messageRetentionDays) {
    }

    /** 凭据只回传「是否已配置」，不回传明文或密文。 */
    public record ChannelView(Long configId, Long tenantId, String channelType,
                              String corpId, String agentId, String timeZone,
                              String status, boolean enabled, Integer messageRetentionDays,
                              boolean hasCredentials, LocalDateTime createdAt) {
    }

    public record ConfigUpdateRequest(Long tenantId, Boolean enabled, String timeZone,
                                      Integer messageRetentionDays) {
    }

    // ---------------- 会话观察 / 坐席台 ----------------

    public record ConversationView(Long tenantId, String externalUserid, String channel,
                                   int msgCount, String lastIntent, String lastReplyStatus,
                                   LocalDateTime lastAt) {
    }

    public record TicketView(String ticketId, Long tenantId, String externalUserid,
                             String studentId, String intent, String reason, String status,
                             String assignee, String notifyWecomStatus,
                             String notifyInboxStatus, LocalDateTime createdAt,
                             LocalDateTime closedAt) {
    }

    public record TicketActionRequest(String assignee, String content) {
    }

    // ---------------- 绑定审核（2C）----------------

    /** 不出参 guardian_phone；审核时由服务端拿库内复合手机号做归属核对。 */
    public record BindingView(Long bindingId, Long tenantId, String externalUserid,
                              String wxOpenid, String wxUnionid, String studentId,
                              String studentName, boolean verified, String bindSource,
                              String status, LocalDateTime createdAt) {
    }

    public record BindingAuditRequest(Long bindingId, String action, Boolean phoneMatch,
                                      String studentId, String reason) {
    }

    public record BindingAuditResult(boolean approved, boolean phoneMatched, String message) {
    }
}
