package com.reservation.controller;

import com.reservation.agent.AgentAdminDTO.AgentConfigView;
import com.reservation.agent.AgentConsoleService;
import com.reservation.common.Result;
import com.reservation.utils.PermissionCheck;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 智能客服 Agent 显隐开关（WP3，走 JWT + AuthzRules ALL_ROLES）。
 *
 * <p>与课堂 {@code GET /api/v1/eclassroom/config} 同范式：前端 {@code feature-flags.js}
 * 按本端点的 {@code enabled} 控制管理端「智能客服」菜单显隐；不进入四处免登录白名单。
 */
@RestController
@RequestMapping("/api/v1/agent")
public class AgentConfigController {

    private final AgentConsoleService service;
    private final PermissionCheck permissionCheck;

    public AgentConfigController(AgentConsoleService service, PermissionCheck permissionCheck) {
        this.service = service;
        this.permissionCheck = permissionCheck;
    }

    @GetMapping("/config")
    public Result<AgentConfigView> config(@RequestHeader("Authorization") String token) {
        permissionCheck.checkAnyLogin(token);
        Long tenantId = permissionCheck.getTenantIdFromToken(token);
        return Result.success(service.getConfig(tenantId), "ok");
    }
}
