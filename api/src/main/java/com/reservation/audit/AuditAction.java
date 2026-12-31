package com.reservation.audit;

/**
 * 审计操作类型枚举
 */
public enum AuditAction {
    // 用户相关
    USER_LOGIN("用户登录"),
    USER_LOGOUT("用户登出"),
    USER_REGISTER("用户注册"),
    USER_APPROVE("用户审核"),
    USER_FREEZE("用户冻结"),
    USER_UNFREEZE("用户解冻"),
    USER_DELETE("用户删除"),
    USER_RESET_PASSWORD("重置密码"),
    USER_CHANGE_PASSWORD("修改密码"),
    // 修改用户基本资料（姓名/手机号/邮箱/状态），不含账号
    USER_UPDATE("修改用户信息"),

    // 课程相关
    COURSE_CREATE("创建课程"),
    COURSE_UPDATE("修改课程"),
    COURSE_DELETE("删除课程"),
    COURSE_PUBLISH("发布课程"),
    TEMPLATE_CREATE("创建模板"),
    TEMPLATE_UPDATE("修改模板"),
    TEMPLATE_DELETE("删除模板"),

    // 排期相关
    SCHEDULE_CREATE("创建排期"),
    SCHEDULE_UPDATE("修改排期"),
    SCHEDULE_DELETE("删除排期"),
    SCHEDULE_ASSIGN("分配学生到排期"),

    // 预约相关
    BOOKING_CREATE("创建预约"),
    BOOKING_CONFIRM("确认预约"),
    BOOKING_CANCEL("取消预约"),
    BOOKING_DELETE("删除预约"),

    // 课时相关
    APPOINTMENT_NOTE("发送上课通知"),
    APPOINTMENT_COMPLETE("完成课时"),
    APPOINTMENT_DELETE("删除课时"),

    // 教师信息
    TEACHER_PROFESSIONAL_UPDATE("修改教师职业信息"),
    TEACHER_PROFILE_PUBLISH("发布教师主页"),
    TEACHER_PROFILE_ARCHIVE("归档教师主页"),

    // 系统管理
    ADMIN_FORCE_LOGOUT("强制踢出用户"),
    SYSTEM_CONFIG_UPDATE("修改系统配置"),

    // 退改规则（课程免责/部分退费/不退费时间点）
    REFUND_RULE_UPDATE("修改退改规则"),
    REFUND_RULE_DELETE("删除退改规则"),

    // 通知规则（上课通知的时间点配置）
    NOTIFY_RULE_UPDATE("修改通知规则"),
    NOTIFY_RULE_DELETE("删除通知规则"),

    // 课堂 App 安装包（系统配置 → 课堂 App 包管理）
    APP_PACKAGE_UPLOAD("上传课堂App安装包"),
    APP_PACKAGE_DOWNLOAD("下载课堂App安装包"),
    APP_PACKAGE_STATUS("课堂App安装包上下架"),
    // 2026-12-09：物理删除会抹掉包本体和记录，必须单独留一条审计，
    // 否则「谁传过带毒包」的证据链在删除那一刻断掉。删前由 @Audit 序列化参数留存。
    APP_PACKAGE_DELETE("删除课堂App安装包"),

    // 智能客服 Agent（WP3 管理端：渠道/开关/坐席/绑定审核，logParams=false 避免记录凭据与原文）
    AGENT_CHANNEL_SAVE("保存智能客服渠道配置"),
    AGENT_CONFIG_UPDATE("更新智能客服租户开关与留存配置"),
    AGENT_TICKET_TAKEOVER("坐席接管智能客服工单"),
    AGENT_TICKET_REPLY("坐席回复智能客服工单"),
    AGENT_TICKET_CLOSE("关闭智能客服工单"),
    AGENT_BINDING_AUDIT("审核家长子女绑定");

    private final String label;
    AuditAction(String label) { this.label = label; }
    public String getLabel() { return label; }
}
