package com.classroom.dto;

import lombok.Data;

import java.util.List;

/**
 * 课堂成员批量上报的性能采样。
 *
 * <p>为什么批量：30 人课堂 5s 一次采样就是每秒 6 条，逐条 POST 会产生
 * 6 倍的请求与鉴权开销；探针端攒够一个周期一次性提交。
 *
 * <p>observerId / tenantId 刻意不出现在请求里——服务端从 AuthContext 取，
 * 客户端自称"我是某某"写入别人的测量值属于伪造数据。
 */
@Data
public class AvMetricBatchReq {

    private String scheduleId;
    private Integer intervalMs;
    /** proxy / clock */
    private String clockMode;
    private List<Sample> samples;

    @Data
    public static class Sample {
        private String peerId;
        private String role;

        private Integer e2eEst;
        private Integer rtt;
        private Integer jitter;
        private Integer target;
        private Integer loss;
        private Integer repaired;
        private Integer discarded;
        private Integer fps;
        private Integer decode;
        private Integer syncProxy;
        private Integer e2eReal;
        private Integer lipSync;
    }
}
