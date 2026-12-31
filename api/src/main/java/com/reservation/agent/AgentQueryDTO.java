package com.reservation.agent;

import lombok.Data;

import java.util.List;

/**
 * Agent 只读问答 API 的请求与出参白名单 DTO（WP2）。
 *
 * <p>请求体强制带 tenant_id；出参只暴露答复所需字段，phone / email / password /
 * refund_snapshot / end_time 原始重复结束日期一律不返回。
 */
public final class AgentQueryDTO {

    private AgentQueryDTO() {}

    @Data
    public static class QueryRequest {
        /** 必填：由验签后的租户映射解析，Java 侧与 X-Agent-Tenant-Id 强校验 */
        private Long tenantId;
        /** 教师姓名或"X老师"姓氏候选 */
        private String name;
        private String teacherId;
        private String courseName;
        /** student-schedule 必填：已绑定学生 UUID 列表 */
        private List<String> studentIds;
        /** verify/guardian 必填：学生 UUID */
        private String studentId;
        /** verify/guardian：手机号明文或 HMAC 前缀 */
        private String phone;
        private String phoneHmac;
        /** 查询窗口（本地墙钟 yyyy-MM-dd HH:mm:ss 或 yyyy-MM-dd） */
        private String start;
        private String end;
        /** 目标时区（IANA，如 Asia/Shanghai）；缺省 Asia/Shanghai */
        private String timeZone;
    }

    public record TeacherItem(String teacherId, String name, String subject, String status) {}

    public record ScheduleRow(String startLocal, String endLocal, String courseName,
                              String teacherName, Integer classDuration,
                              String scheduleName, String timeZone) {}

    public record StudentScheduleGroup(String studentName, List<ScheduleRow> rows) {}

    public record TeacherProfile(String name, String subject, String title, String bio) {}

    public record GuardianMatch(boolean matched) {}

    public record DictTeacher(String id, String name, List<String> aliases) {}

    public record DictCourse(String id, String name) {}

    public record AgentDict(List<DictTeacher> teachers, List<DictCourse> courses, List<String> intents) {}

    /** 4D 留存配置：平台默认 + 各租户覆盖值（不含任何凭据或业务明细） */
    public record TenantRetention(long tenantId, int days) {}

    public record RetentionConfigView(int platformDays, List<TenantRetention> tenants) {}
}
