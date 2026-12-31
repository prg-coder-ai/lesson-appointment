package com.reservation.controller;

import com.reservation.agent.AgentAdminDTO.*;
import com.reservation.agent.AgentConsoleService;
import com.reservation.audit.Audit;
import com.reservation.audit.AuditAction;
import com.reservation.common.Result;
import com.reservation.utils.PermissionCheck;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.function.Supplier;

/**
 * 智能客服 Agent 管理端坐席台 / 绑定审核 / 渠道配置端点（WP3）。
 *
 * <p><b>权限两层</b>：{@code AuthzRules} 声明 {@code PLATFORM_OR_TENANT_ADMIN}，
 * 方法体再 {@code permissionCheck.checkAdmin(token)} 二次兜底；写操作统一
 * {@code @Audit(..., logParams = false)} 写审计（避免把企微凭据/消息原文写进审计表）。
 * 全部端点走 JWT，<b>不进</b>四处免登录白名单。
 *
 * <p>数据归属：租户管理员只能读写本租户；平台管理员可跨租户查看/维护。
 * 响应 DTO 为白名单字段，不返回手机号密文、消息原文与企微凭据。
 */
@RestController
@RequestMapping("/api/v1/agent")
public class AgentConsoleController {

    private final AgentConsoleService service;
    private final PermissionCheck permissionCheck;

    public AgentConsoleController(AgentConsoleService service, PermissionCheck permissionCheck) {
        this.service = service;
        this.permissionCheck = permissionCheck;
    }

    // ---------------- 渠道与开关（3B 多应用 / 4D 可配置留存）----------------

    @GetMapping("/channels")
    public Result<List<ChannelView>> listChannels(
            @RequestHeader("Authorization") String token,
            @RequestParam(value = "tenantId", required = false) Long tenantId) {
        return execute(token, () -> service.listChannels(
                currentTenant(token), isPlatformAdmin(token), tenantId));
    }

    @Audit(action = AuditAction.AGENT_CHANNEL_SAVE, resourceType = "sys_tenant_agent_config", logParams = false)
    @PostMapping("/channels/save")
    public Result<Boolean> saveChannel(@RequestHeader("Authorization") String token,
                                       @RequestBody ChannelSaveRequest req) {
        return execute(token, () -> service.saveChannel(req, currentTenant(token), isPlatformAdmin(token)));
    }

    @Audit(action = AuditAction.AGENT_CONFIG_UPDATE, resourceType = "sys_tenant_agent_config", logParams = false)
    @PostMapping("/config/update")
    public Result<Boolean> updateConfig(@RequestHeader("Authorization") String token,
                                        @RequestBody ConfigUpdateRequest req) {
        return execute(token, () -> service.updateConfig(req, currentTenant(token), isPlatformAdmin(token)));
    }

    // ---------------- 会话观察 / 工单坐席 ----------------

    @GetMapping("/conversations")
    public Result<List<ConversationView>> listConversations(
            @RequestHeader("Authorization") String token,
            @RequestParam(value = "tenantId", required = false) Long tenantId,
            @RequestParam(value = "externalUserid", required = false) String externalUserid) {
        return execute(token, () -> service.listConversations(
                currentTenant(token), isPlatformAdmin(token), tenantId, externalUserid));
    }

    @GetMapping("/tickets")
    public Result<List<TicketView>> listTickets(
            @RequestHeader("Authorization") String token,
            @RequestParam(value = "tenantId", required = false) Long tenantId,
            @RequestParam(value = "status", required = false) String status) {
        return execute(token, () -> service.listTickets(
                currentTenant(token), isPlatformAdmin(token), tenantId, status));
    }

    @Audit(action = AuditAction.AGENT_TICKET_TAKEOVER, resourceType = "handoff_ticket", resourceId = "id", logParams = false)
    @PostMapping("/tickets/{id}/takeover")
    public Result<Boolean> takeoverTicket(@RequestHeader("Authorization") String token,
                                          @PathVariable("id") String id,
                                          @RequestBody(required = false) TicketActionRequest req) {
        String assignee = req == null ? null : req.assignee();
        return execute(token, () -> service.takeoverTicket(id, assignee, currentTenant(token), isPlatformAdmin(token)));
    }

    @Audit(action = AuditAction.AGENT_TICKET_REPLY, resourceType = "handoff_ticket", resourceId = "id", logParams = false)
    @PostMapping("/tickets/{id}/reply")
    public Result<Boolean> replyTicket(@RequestHeader("Authorization") String token,
                                       @PathVariable("id") String id,
                                       @RequestBody TicketActionRequest req) {
        String content = req == null ? null : req.content();
        return execute(token, () -> service.replyTicket(id, content, currentTenant(token), isPlatformAdmin(token)));
    }

    @Audit(action = AuditAction.AGENT_TICKET_CLOSE, resourceType = "handoff_ticket", resourceId = "id", logParams = false)
    @PostMapping("/tickets/{id}/close")
    public Result<Boolean> closeTicket(@RequestHeader("Authorization") String token,
                                       @PathVariable("id") String id) {
        return execute(token, () -> service.closeTicket(id, currentTenant(token), isPlatformAdmin(token)));
    }

    // ---------------- 绑定审核（2C）----------------

    @GetMapping("/bindings")
    public Result<List<BindingView>> listBindings(
            @RequestHeader("Authorization") String token,
            @RequestParam(value = "tenantId", required = false) Long tenantId,
            @RequestParam(value = "status", required = false) String status) {
        return execute(token, () -> service.listBindings(
                currentTenant(token), isPlatformAdmin(token), tenantId, status));
    }

    @Audit(action = AuditAction.AGENT_BINDING_AUDIT, resourceType = "parent_binding", logParams = false)
    @PostMapping("/bindings/audit")
    public Result<BindingAuditResult> auditBinding(@RequestHeader("Authorization") String token,
                                                   @RequestBody BindingAuditRequest req) {
        return execute(token, () -> service.auditBinding(req, currentTenant(token),
                isPlatformAdmin(token), permissionCheck.getUserIdFromToken(token)));
    }

    // ------------------------------------------------------------------ helpers

    private <T> Result<T> execute(String token, Supplier<T> action) {
        permissionCheck.checkAdmin(token);
        try {
            return Result.success(action.get(), "ok");
        } catch (AgentConsoleService.AgentAdminException e) {
            return Result.fail(e.getCode(), e.getMessage());
        }
    }

    private Long currentTenant(String token) {
        return permissionCheck.getTenantIdFromToken(token);
    }

    private boolean isPlatformAdmin(String token) {
        return permissionCheck.isPlatformAdmin(token);
    }
}
