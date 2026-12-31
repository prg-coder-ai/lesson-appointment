package com.reservation.agent;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.reservation.agent.AgentQueryDTO.*;
import com.reservation.common.Result;
import jakarta.servlet.http.HttpServletRequest;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * 智能客服 Agent 只读问答入口（WP2，HMAC 鉴权、不走 JWT）。
 *
 * <p>六个固定查询模板，全部 POST + 请求体带 tenant_id；四处免登录白名单同步登记：
 * SecurityConfig / JwtAuthenticationFilter / WebMvcConfig / check-authz PERMIT_ALL。
 * 管理端 {@code /api/v1/agent/config} 等端点不在此类，仍走 JWT + AuthzRules。
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/agent")
public class AgentQueryController {

    private final AgentHmacVerifier verifier;
    private final AgentReadonlyService readonlyService;
    private final ObjectMapper objectMapper;

    public AgentQueryController(AgentHmacVerifier verifier,
                                AgentReadonlyService readonlyService,
                                ObjectMapper objectMapper) {
        this.verifier = verifier;
        this.readonlyService = readonlyService;
        this.objectMapper = objectMapper;
    }

    @PostMapping("/query/teachers")
    public Result<List<TeacherItem>> queryTeachers(HttpServletRequest request, @RequestBody String rawBody) {
        return execute(request, rawBody, readonlyService::queryTeachers);
    }

    @PostMapping("/query/public-schedule")
    public Result<List<ScheduleRow>> queryPublicSchedule(HttpServletRequest request, @RequestBody String rawBody) {
        return execute(request, rawBody, readonlyService::queryPublicSchedule);
    }

    @PostMapping("/query/student-schedule")
    public Result<List<StudentScheduleGroup>> queryStudentSchedule(HttpServletRequest request, @RequestBody String rawBody) {
        return execute(request, rawBody, readonlyService::queryStudentSchedule);
    }

    @PostMapping("/query/teacher-profile")
    public Result<TeacherProfile> queryTeacherProfile(HttpServletRequest request, @RequestBody String rawBody) {
        return execute(request, rawBody, readonlyService::queryTeacherProfile);
    }

    @PostMapping("/verify/guardian")
    public Result<GuardianMatch> verifyGuardian(HttpServletRequest request, @RequestBody String rawBody) {
        return execute(request, rawBody, readonlyService::verifyGuardian);
    }

    @PostMapping("/dict")
    public Result<AgentDict> dict(HttpServletRequest request, @RequestBody String rawBody) {
        return execute(request, rawBody, readonlyService::dict);
    }

    @PostMapping("/query/retention-config")
    public Result<RetentionConfigView> queryRetentionConfig(HttpServletRequest request, @RequestBody String rawBody) {
        return execute(request, rawBody, readonlyService::queryRetentionConfig);
    }

    @FunctionalInterface
    private interface QueryAction<T> {
        T run(QueryRequest req);
    }

    private <T> Result<T> execute(HttpServletRequest request, String rawBody, QueryAction<T> action) {
        try {
            Long tenantId = verifier.verify(request, rawBody);
            QueryRequest req = objectMapper.readValue(rawBody, QueryRequest.class);
            if (req == null || req.getTenantId() == null || !tenantId.equals(req.getTenantId())) {
                log.warn("Agent 查询 tenant_id 与验签身份不一致: header={}, body={}", tenantId,
                        req == null ? null : req.getTenantId());
                return Result.fail(403, "tenant_id 与验签身份不一致");
            }
            return Result.success(action.run(req), "ok");
        } catch (AgentHmacVerifier.AgentAuthException e) {
            log.warn("Agent 内部鉴权失败: {}", e.getMessage());
            return Result.fail(403, e.getMessage());
        } catch (Exception e) {
            log.error("Agent 只读查询异常", e);
            return Result.fail(500, "查询失败");
        }
    }
}
