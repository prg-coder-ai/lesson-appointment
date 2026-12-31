package com.reservation.agent.dto;

import java.time.LocalDateTime;

/**
 * 智能客服 Agent 管理端出参/入参白名单 DTO（与现网 AgentAdminDTO 逐字段一致）。
 *
 * <p>绝不返回 {@code guardian_phone} 密文、{@code context_json} 消息原文、
 * {@code token} / {@code encoding_aes_key} 凭据明文或密文；
 * 渠道凭据只回传 {@code hasCredentials} 布尔。
 */
public final class AgentAdminDTO {

    private AgentAdminDTO() {
    }

    public record AgentConfigView(boolean enabled, String timeZone,
                                  Integer messageRetentionDays, int channelCount) {
    }

    public record ChannelSaveRequest(Long configId, Long tenantId, String channelType,
                                     String corpId, String agentId, String token,
                                     String encodingAesKey, String timeZone,
                                     String status, Boolean enabled, Integer messageRetentionDays,
                                     String secret) {
    }

    public record ChannelView(Long configId, Long tenantId, String channelType,
                              String corpId, String agentId, String timeZone,
                              String status, boolean enabled, Integer messageRetentionDays,
                              boolean hasCredentials, LocalDateTime createdAt,
                              boolean hasSecret) {
    }

    public record ConfigUpdateRequest(Long tenantId, Boolean enabled, String timeZone,
                                      Integer messageRetentionDays) {
    }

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

    /** 2C 家长提交绑定申请（身份仅来自已验签回调，verified 恒为 0，手机号须为 &lt;hmac&gt;:&lt;aes&gt; 复合密文）。 */
    public record BindingSubmitRequest(Long tenantId, String externalUserid,
                                       String openid, String unionid,
                                       String studentId, String studentName,
                                       String guardianPhone) {
    }
}
