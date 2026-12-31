package com.reservation.agent.controller;

import com.reservation.agent.dto.AdminResult;
import com.reservation.agent.dto.AgentAdminDTO.*;
import com.reservation.agent.security.AdminJwtService;
import com.reservation.agent.security.AdminJwtService.AdminAuthException;
import com.reservation.agent.security.AdminJwtService.AdminPrincipal;
import com.reservation.agent.service.AgentConsoleService;
import com.reservation.agent.service.AgentConsoleService.AgentAdminException;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.function.Function;

/**
 * 智能客服 Agent 管理端坐席台 / 绑定审核 / 渠道配置端点（阶段 3 余下工作）。
 *
 * <p>完整对齐现网 {@code AgentConsoleController} 的 10 个管理员端点，路径挂在
 * {@code /agent/api/v1/agent/*}（沿用 nginx {@code location ^~ /agent/} 反代到 8093，
 * 不污染 /api/v1 的四处免登录白名单）。
 *
 * <p><b>权限两层</b>：{@code AdminJwtService.requireAdmin} 校验 HS512 access token 与
 * admin / platform_admin 角色；Service 内再做租户边界校验。写操作统一写
 * {@code audit_log}（logParams=false），不记录企微凭据与消息原文。
 */
@RestController
@RequestMapping("/agent/api/v1/agent")
public class AgentAdminConsoleController {

    private final AgentConsoleService service;
    private final AdminJwtService jwt;

    public AgentAdminConsoleController(AgentConsoleService service, AdminJwtService jwt) {
        this.service = service;
        this.jwt = jwt;
    }

    // ---------------- 渠道与开关（3B 多应用 / 4D 可配置留存）----------------

    @GetMapping("/channels")
    public AdminResult<List<ChannelView>> listChannels(
            @RequestHeader(value = "Authorization", required = false) String token,
            @RequestParam(value = "tenantId", required = false) Long tenantId) {
        return execute(token, p -> service.listChannels(p.tenantId(), p.isPlatformAdmin(), tenantId));
    }

    @PostMapping("/channels/save")
    public AdminResult<Boolean> saveChannel(
            @RequestHeader(value = "Authorization", required = false) String token,
            @RequestBody ChannelSaveRequest req) {
        return execute(token, p -> service.saveChannel(req, p));
    }

    @PostMapping("/config/update")
    public AdminResult<Boolean> updateConfig(
            @RequestHeader(value = "Authorization", required = false) String token,
            @RequestBody ConfigUpdateRequest req) {
        return execute(token, p -> service.updateConfig(req, p));
    }

    // ---------------- 会话观察 / 工单坐席 ----------------

    @GetMapping("/conversations")
    public AdminResult<List<ConversationView>> listConversations(
            @RequestHeader(value = "Authorization", required = false) String token,
            @RequestParam(value = "tenantId", required = false) Long tenantId,
            @RequestParam(value = "externalUserid", required = false) String externalUserid) {
        return execute(token, p -> service.listConversations(
                p.tenantId(), p.isPlatformAdmin(), tenantId, externalUserid));
    }

    @GetMapping("/tickets")
    public AdminResult<List<TicketView>> listTickets(
            @RequestHeader(value = "Authorization", required = false) String token,
            @RequestParam(value = "tenantId", required = false) Long tenantId,
            @RequestParam(value = "status", required = false) String status) {
        return execute(token, p -> service.listTickets(
                p.tenantId(), p.isPlatformAdmin(), tenantId, status));
    }

    @PostMapping("/tickets/{id}/takeover")
    public AdminResult<Boolean> takeoverTicket(
            @RequestHeader(value = "Authorization", required = false) String token,
            @PathVariable("id") String id,
            @RequestBody(required = false) TicketActionRequest req) {
        String assignee = req == null ? null : req.assignee();
        return execute(token, p -> service.takeoverTicket(id, assignee, p));
    }

    @PostMapping("/tickets/{id}/reply")
    public AdminResult<Boolean> replyTicket(
            @RequestHeader(value = "Authorization", required = false) String token,
            @PathVariable("id") String id,
            @RequestBody TicketActionRequest req) {
        String content = req == null ? null : req.content();
        return execute(token, p -> service.replyTicket(id, content, p));
    }

    @PostMapping("/tickets/{id}/close")
    public AdminResult<Boolean> closeTicket(
            @RequestHeader(value = "Authorization", required = false) String token,
            @PathVariable("id") String id) {
        return execute(token, p -> service.closeTicket(id, p));
    }

    // ---------------- 绑定审核（2C）----------------

    @GetMapping("/bindings")
    public AdminResult<List<BindingView>> listBindings(
            @RequestHeader(value = "Authorization", required = false) String token,
            @RequestParam(value = "tenantId", required = false) Long tenantId,
            @RequestParam(value = "status", required = false) String status) {
        return execute(token, p -> service.listBindings(
                p.tenantId(), p.isPlatformAdmin(), tenantId, status));
    }

    /** 2C 阶段 0 绑定申请登记（教务基于已验签企微身份录入，恒 pending_audit）。 */
    @PostMapping("/bindings/submit")
    public AdminResult<BindingView> submitBinding(
            @RequestHeader(value = "Authorization", required = false) String token,
            @RequestBody BindingSubmitRequest req) {
        return execute(token, p -> service.submitBinding(req, p));
    }

    @PostMapping("/bindings/audit")
    public AdminResult<BindingAuditResult> auditBinding(
            @RequestHeader(value = "Authorization", required = false) String token,
            @RequestBody BindingAuditRequest req) {
        return execute(token, p -> service.auditBinding(req, p));
    }

    private <T> AdminResult<T> execute(String token, Function<AdminPrincipal, T> action) {
        try {
            AdminPrincipal principal = jwt.requireAdmin(token);
            return AdminResult.success(action.apply(principal), "ok");
        } catch (AdminAuthException e) {
            return AdminResult.fail(e.getCode(), e.getMessage());
        } catch (AgentAdminException e) {
            return AdminResult.fail(e.getCode(), e.getMessage());
        } catch (Exception e) {
            return AdminResult.fail(500, "管理端操作失败");
        }
    }
}
