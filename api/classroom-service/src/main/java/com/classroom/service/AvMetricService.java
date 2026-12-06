package com.classroom.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.core.toolkit.Wrappers;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.classroom.common.PageResult;
import com.classroom.dto.AvMetricBatchReq;
import com.classroom.entity.AvMetric;
import com.classroom.mapper.AvMetricMapper;
import org.springframework.stereotype.Service;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;

/**
 * 音视频性能采样落库与查询。
 *
 * <p>为什么写入端强制覆盖 observerId / tenantId：探针是浏览器代码，
 * 用户随手就能改自己发的 JSON。若不覆盖，管理员看到的"某用户很卡"
 * 可能是别人伪造的，排障结论会被带偏。
 */
@Service
public class AvMetricService {

    /** 单次上报上限：防止前端 bug 或恶意请求一次塞进几万条把库打满。 */
    private static final int MAX_BATCH = 500;

    private final AvMetricMapper mapper;

    public AvMetricService(AvMetricMapper mapper) {
        this.mapper = mapper;
    }

    public int saveBatch(Long tenantId, String scheduleId, String observerId, String role,
                         AvMetricBatchReq req) {
        if (tenantId == null || scheduleId == null || observerId == null || req == null) return 0;
        List<AvMetricBatchReq.Sample> samples = req.getSamples();
        if (samples == null || samples.isEmpty()) return 0;
        int n = Math.min(samples.size(), MAX_BATCH);

        String mode = req.getClockMode();
        if (mode == null || (!"proxy".equals(mode) && !"clock".equals(mode))) mode = "proxy";
        int interval = req.getIntervalMs() == null ? 5000 : Math.max(500, req.getIntervalMs());

        List<AvMetric> rows = new ArrayList<>(n);
        for (int i = 0; i < n; i++) {
            AvMetricBatchReq.Sample s = samples.get(i);
            if (s == null || s.getPeerId() == null || s.getPeerId().isEmpty()) continue;
            AvMetric m = new AvMetric();
            m.setTenantId(tenantId);
            m.setScheduleId(scheduleId);
            m.setObserverId(observerId);
            m.setPeerId(s.getPeerId());
            m.setRole(s.getRole() != null ? s.getRole() : role);
            m.setE2eEst(s.getE2eEst());
            m.setRtt(s.getRtt());
            m.setJitter(s.getJitter());
            m.setTarget(s.getTarget());
            m.setLoss(s.getLoss());
            m.setRepaired(s.getRepaired());
            m.setDiscarded(s.getDiscarded());
            m.setFps(s.getFps());
            m.setDecode(s.getDecode());
            m.setSyncProxy(s.getSyncProxy());
            m.setE2eReal(s.getE2eReal());
            m.setLipSync(s.getLipSync());
            m.setClockMode(mode);
            m.setIntervalMs(interval);
            m.setCreatedAt(LocalDateTime.now());
            rows.add(m);
        }
        if (rows.isEmpty()) return 0;
        // 用循环 insert 而非批量插件：项目里其它 Service 也是这个口径，
        // 单次最多 500 条，事务由 Controller 层不需要额外声明（单表写入无一致性风险）。
        for (AvMetric m : rows) mapper.insert(m);
        return rows.size();
    }

    public PageResult<AvMetric> page(Long tenantId, String scheduleId, String observerId,
                                     String peerId, LocalDateTime start, LocalDateTime end,
                                     Integer pageNum, Integer pageSize) {
        int pn = pageNum == null || pageNum < 1 ? 1 : pageNum;
        int ps = pageSize == null || pageSize < 1 ? 20 : Math.min(pageSize, 500);
        IPage<AvMetric> p = mapper.selectPage(new Page<>(pn, ps), Wrappers.<AvMetric>lambdaQuery()
                .eq(AvMetric::getTenantId, tenantId)
                .eq(scheduleId != null && !scheduleId.isEmpty(), AvMetric::getScheduleId, scheduleId)
                .eq(observerId != null && !observerId.isEmpty(), AvMetric::getObserverId, observerId)
                .eq(peerId != null && !peerId.isEmpty(), AvMetric::getPeerId, peerId)
                .ge(start != null, AvMetric::getCreatedAt, start)
                .le(end != null, AvMetric::getCreatedAt, end)
                .orderByDesc(AvMetric::getCreatedAt));
        return PageResult.of(p);
    }
}
