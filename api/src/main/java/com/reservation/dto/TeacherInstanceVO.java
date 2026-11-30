package com.reservation.dto;

import lombok.Data;

import java.io.Serializable;
import java.util.List;

/**
 * 教师「近 N 日课次」（2026-11-30 新增，供教师端「今日课程」以**课次为主轴**展示）。
 *
 * <h3>为什么需要它</h3>
 * 教师端「今日课程」原先只查 {@code appointment} 表，而 appointment 只在**有学员预约**时
 * 才生成（见 {@code CourseScheduleService#generateAppointmentsForBooking}）。于是
 * 「按重复规则排好的课、还没人约」这类课次在教师端完全看不到——教师连自己 12 月 2 日
 * 有课都不知道。本 VO 把数据源主次翻转：以排期展开出的课次为主轴，预约只是挂在课次
 * 上的属性（{@link #appointments}）。
 *
 * <h3>时间口径（两套并存，不要混用）</h3>
 * <ul>
 *   <li>{@link #startTime}：**排期时区墙钟**串，与 {@code ClassInstanceVO} 同口径，
 *       用于和「我的课堂」对齐、以及展示"排期本来写的是几点"；</li>
 *   <li>{@link #startUtc}：**UTC** 串，与 {@code appointment.appointment_datetime} 同空间。
 *       前端课堂入口按钮要按它判断「未开始 / 进行中 / 已结束」，因为那个判断只认 UTC。</li>
 * </ul>
 * 两者都由 {@code ScheduleGenerator.scheduleLocalToUtc} 这一个入口换算，别在外面自己算。
 */
@Data
public class TeacherInstanceVO implements Serializable {

    private static final long serialVersionUID = 1L;

    /** 所属排期 id（裸 id） */
    private String scheduleId;

    /** 课次序号，从 1 开始（与 appointment.class_index、ClassroomKey 同口径） */
    private Integer classIndex;

    /** 该排期展开出的课次总数 */
    private Integer classCount;

    /** 课次级课堂标识：第 1 课次 = 裸 scheduleId，第 2 课次起 = {@code scheduleId~classIndex} */
    private String classroomKey;

    private String courseId;

    private String courseName;

    private String teacherId;

    /** 上课开始时间（排期时区墙钟，yyyy-MM-dd HH:mm:ss） */
    private String startTime;

    /**
     * 排期时区（如 {@code America/Edmonton}）。
     *
     * <p>教师端「今日课程」与「我的课堂」必须显示同一个时刻 —— 「我的课堂」用的是
     * {@code ClassInstanceVO.startTime}（排期墙钟），所以这里也要把时区一并下发，
     * 让前端显示成「2026-12-02 20:00 (America/Edmonton)」而不是按浏览器时区换算出的
     * 另一天。2026-11-30 实测：Edmonton 12-02 20:00 折成 UTC 是 12-03 03:00，
     * 只给 UTC 会让教师以为"课在 12-3"。
     */
    private String timeZone;

    /** 上课开始时间（UTC，yyyy-MM-dd HH:mm:ss）—— 与 appointment_datetime 同空间，用于时间态判定 */
    private String startUtc;

    /** 单课时长（分钟） */
    private Integer durationMinutes;

    /** 时间态：upcoming 未开始 / ongoing 进行中 / finished 已结束 */
    private String state;

    /** 是否已结束（前端据此显示「回放」而不是「进入课堂」） */
    private Boolean past;

    /** 该课次是否已有预约（false = 待预约，教师端显示为「待预约」行） */
    private Boolean booked;

    /** 已预约人数 */
    private Integer bookedCount;

    /**
     * 预约明细。{@code booked=false} 时为空列表。
     *
     * <p>只带 id 与状态，不带学员姓名：姓名在库里是加密列的，解密走用户服务，
     * 前端本来就有 {@code getUserNameById} 且有缓存，重复解密只会多一份真相源。
     */
    private List<AppointmentBrief> appointments;

    /** 一条预约的最小信息（课次行内挂接用） */
    @Data
    public static class AppointmentBrief implements Serializable {

        private static final long serialVersionUID = 1L;

        /** appointment.id（int 主键） */
        private Integer appointmentId;

        private String bookingId;

        private String studentId;

        /** appointment.status（active / completed / frozen / cancelled…） */
        private String status;
    }
}
