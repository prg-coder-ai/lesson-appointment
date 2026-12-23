package com.classroom.controller;

import com.classroom.common.PageResult;
import com.classroom.common.Result;
import com.classroom.dto.AvMetricBatchReq;
import com.classroom.entity.AvMetric;
import com.classroom.security.AuthContext;
import com.classroom.service.AvMetricService;
import com.classroom.service.MembershipService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.LocalDateTime;
import java.time.format.DateTimeParseException;

/**
 * 在线课堂音视频性能采样（2026-12-06）。
 *
 * <p>上报端给课堂成员（零侵入代理层的测量值），查询端只给管理员。
 * 路径刻意贴齐既有反代前缀：上报走 {@code /api/v1/classrooms/av-metric/*}（复数），
 * 查询走 {@code /api/v1/admin/monitor/av-metric/*}。这样不用改 5 份 nginx 配置、
 * 本地 dev-proxy 与桌面端分流清单——曾有端点用单数 /classroom 前缀导致
 * 本地能跑、上线 404，这里刻意避开。
 */
@RestController
public class AvMetricController {

    private final AvMetricService service;
    private final MembershipService membershipService;

    public AvMetricController(AvMetricService service, MembershipService membershipService) {
        this.service = service;
        this.membershipService = membershipService;
    }

    /** 课堂成员批量上报：observerId / tenantId 由服务端强制覆盖，不接受客户端自称。 */
    @PostMapping("/api/v1/classrooms/av-metric/batch")
    public Result<Integer> batch(@RequestBody AvMetricBatchReq req) {
        String userId = AuthContext.currentUserId();
        if (userId == null) return Result.fail(401, "请先登录");
        if (req == null || req.getScheduleId() == null || req.getScheduleId().isEmpty()) {
            return Result.fail(400, "课次不能为空");
        }
        // 为什么不只查成员表：管理员进课堂旁听不一定是 member，但同样可能被要求做诊断；
        // 其余角色必须是该课成员，否则任何人猜到 scheduleId 就能往别人课堂灌数据。
        boolean inClass = membershipService.getOne(req.getScheduleId(), userId) != null;
        if (!inClass && !AuthContext.isManager()) {
            return Result.fail(403, "仅本课成员可上报性能数据");
        }
        String role = AuthContext.currentRole();
        int saved = service.saveBatch(AuthContext.currentTenantId(), req.getScheduleId(), userId, role, req);
        return Result.ok(saved);
    }

    /** 租户管理员分页查询；平台管理员可用 tenantId 参数跨租户，普通管理员只能看本租户。 */
    @GetMapping("/api/v1/admin/monitor/av-metric/page")
    public Result<PageResult<AvMetric>> page(
            @RequestParam(required = false) Long tenantId,
            @RequestParam(required = false) String scheduleId,
            @RequestParam(required = false) String observerId,
            @RequestParam(required = false) String peerId,
            @RequestParam(required = false) String start,
            @RequestParam(required = false) String end,
            @RequestParam(required = false) Integer pageNum,
            @RequestParam(required = false) Integer pageSize) {
        if (!AuthContext.isManager()) return Result.fail(403, "仅管理员可查看性能数据");
        LocalDateTime from = null, to = null;
        try {
            if (start != null && !start.isEmpty()) from = LocalDateTime.parse(start);
            if (end != null && !end.isEmpty()) to = LocalDateTime.parse(end);
        } catch (DateTimeParseException e) {
            return Result.fail(400, "时间格式须为 yyyy-MM-ddTHH:mm:ss");
        }
        return Result.ok(service.page(resolveTenant(tenantId), scheduleId, observerId, peerId,
                from, to, pageNum, pageSize));
    }

    private Long resolveTenant(Long requested) {
        if (AuthContext.isPlatformAdmin()) return requested;
        Long own = AuthContext.currentTenantId();
        return own == null ? -1L : own;
    }
}
