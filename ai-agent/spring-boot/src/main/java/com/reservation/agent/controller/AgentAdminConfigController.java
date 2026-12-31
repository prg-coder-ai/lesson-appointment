package com.reservation.agent.controller;

import com.reservation.agent.dto.AdminResult;
import com.reservation.agent.dto.AgentAdminDTO.AgentConfigView;
import com.reservation.agent.security.AdminJwtService;
import com.reservation.agent.security.AdminJwtService.AdminAuthException;
import com.reservation.agent.security.AdminJwtService.AdminPrincipal;
import com.reservation.agent.service.AgentConsoleService;
import com.reservation.agent.service.AgentConsoleService.AgentAdminException;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

/**
 * 智能客服显隐开关（与现网 GET /api/v1/agent/config 同契约，挂在 /agent/ 前缀直达 8093）。
 * 任何已登录角色均可读取，用于管理端「智能客服」菜单显隐，不进四处免登录白名单。
 */
@RestController
public class AgentAdminConfigController {

    private final AgentConsoleService service;
    private final AdminJwtService jwt;

    public AgentAdminConfigController(AgentConsoleService service, AdminJwtService jwt) {
        this.service = service;
        this.jwt = jwt;
    }

    @GetMapping("/agent/api/v1/agent/config")
    public AdminResult<AgentConfigView> config(
            @RequestHeader(value = "Authorization", required = false) String token) {
        try {
            AdminPrincipal principal = jwt.parse(token);
            return AdminResult.success(service.getConfig(principal.tenantId()), "ok");
        } catch (AdminAuthException e) {
            return AdminResult.fail(e.getCode(), e.getMessage());
        } catch (AgentAdminException e) {
            return AdminResult.fail(e.getCode(), e.getMessage());
        } catch (Exception e) {
            return AdminResult.fail(500, "查询智能客服配置失败");
        }
    }
}
