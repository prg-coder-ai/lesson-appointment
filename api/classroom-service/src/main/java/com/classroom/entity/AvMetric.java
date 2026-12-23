package com.classroom.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 在线课堂音视频性能采样（2026-12-06）。
 *
 * <p>一行 = 某个观察者（observerId）在某个时刻看到的某个远端（peerId）的质量。
 * 为什么按「观察者 × 远端」存而不是每人一条汇总：汇总只能看到"网络不好"，
 * 定位不到"是谁的流卡"——排障时真正要回答的是 A 看 B 卡还是 B 看 A 卡。
 *
 * <p>为什么显式存 tenantId：classroom 是独立库，没有主服务的 TenantLineInnerInterceptor，
 * 租户隔离只能靠服务端写入时从 AuthContext 取值、查询时按该值过滤。
 * 客户端传来的 tenantId/observerId 一律忽略，防止冒用他人身份写入。
 */
@Data
@TableName("classroom_av_metric")
public class AvMetric {

    @TableId(type = IdType.ASSIGN_ID)
    private Long metricId;

    private Long tenantId;
    private String scheduleId;
    private String observerId;
    private String peerId;
    private String role;

    /** 端到端估算 ms = RTT/2 + 抖动缓冲 + 解码。任一项缺失为 null，不拿 0 冒充。 */
    private Integer e2eEst;
    private Integer rtt;
    /** 平均抖动缓冲延迟 ms（浏览器唯一能真实拿到的"缓冲"代理值）。 */
    private Integer jitter;
    private Integer target;
    private Integer loss;
    private Integer repaired;
    private Integer discarded;
    private Integer fps;
    private Integer decode;
    /** 音画到达时间差代理值 ms。 */
    private Integer syncProxy;
    /** 精确层实测端到端 ms（clock 模式才有）。 */
    private Integer e2eReal;
    /** 精确层唇音偏移 ms（clock 模式才有）。 */
    private Integer lipSync;

    /** proxy / clock。 */
    private String clockMode;
    private Integer intervalMs;
    private LocalDateTime createdAt;
}
