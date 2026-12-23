package com.reservation.agent;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.reservation.agent.AgentQueryDTO.*;
import com.reservation.common.AppointmentStatus;
import com.reservation.common.BookingStatus;
import com.reservation.common.ScheduleInstances;
import com.reservation.dto.ScheduleVO;
import com.reservation.entity.*;
import com.reservation.mapper.*;
import com.reservation.service.SysConfigService;
import com.reservation.utils.CryptoUtil;
import com.reservation.utils.TenantContext;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import javax.sql.DataSource;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.util.*;
import java.util.function.Supplier;
import java.util.stream.Collectors;

/**
 * 智能客服只读问答服务（WP2，四层只读的 L2/L3/L4 落点）。
 *
 * <p>只接受固定查询模板（6 个方法），不接收任意 SQL / 表名 / 列名；
 * 显式设置 {@link TenantContext} 且所有查询带 tenant_id；
 * user.name 由 {@link CryptoUtil} 服务级解密，周期排期复用
 * {@link ScheduleInstances#expand(CourseSchedule)} 与现网课次实例同源；
 * 出参严格走白名单 DTO，phone / email / password / refund_snapshot / end_time 均不外泄。
 */
@Service
public class AgentReadonlyService {

    private static final DateTimeFormatter DT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
    private static final ZoneId DEFAULT_ZONE = ZoneId.of("Asia/Shanghai");
    private static final List<String> INTENTS = List.of(
            "public_schedule", "student_schedule", "teacher_profile",
            "change_request", "complaint", "enroll_request", "bind_guardian", "handoff"
    );

    private final UserMapper userMapper;
    private final CourseMapper courseMapper;
    private final CourseScheduleMapper courseScheduleMapper;
    private final BookingMapper bookingMapper;
    private final AppointmentMapper appointmentMapper;
    private final TeacherProfessionalMapper teacherProfessionalMapper;
    private final TeacherPublishedProfileMapper teacherPublishedProfileMapper;
    private final CryptoUtil cryptoUtil;
    private final DataSource mainDataSource;
    private final SysConfigService sysConfigService;

    public AgentReadonlyService(UserMapper userMapper,
                                CourseMapper courseMapper,
                                CourseScheduleMapper courseScheduleMapper,
                                BookingMapper bookingMapper,
                                AppointmentMapper appointmentMapper,
                                TeacherProfessionalMapper teacherProfessionalMapper,
                                TeacherPublishedProfileMapper teacherPublishedProfileMapper,
                                CryptoUtil cryptoUtil,
                                DataSource mainDataSource,
                                SysConfigService sysConfigService) {
        this.userMapper = userMapper;
        this.courseMapper = courseMapper;
        this.courseScheduleMapper = courseScheduleMapper;
        this.bookingMapper = bookingMapper;
        this.appointmentMapper = appointmentMapper;
        this.teacherProfessionalMapper = teacherProfessionalMapper;
        this.teacherPublishedProfileMapper = teacherPublishedProfileMapper;
        this.cryptoUtil = cryptoUtil;
        this.mainDataSource = mainDataSource;
        this.sysConfigService = sysConfigService;
    }

    /** 7. 4D 留存配置：平台默认（sys_system_config）+ 租户覆盖（sys_tenant_agent_config）。
     *  Python 侧不直连业务库，清理任务经本只读端点取各租户生效天数。 */
    public RetentionConfigView queryRetentionConfig(QueryRequest req) {
        int platformDays = sysConfigService.getInt("agent.message.retention.days", 90);
        JdbcTemplate jdbc = new JdbcTemplate(mainDataSource);
        List<TenantRetention> tenants = jdbc.query(
                "SELECT tenant_id, message_retention_days FROM sys_tenant_agent_config "
                        + "WHERE message_retention_days IS NOT NULL",
                (rs, i) -> new TenantRetention(rs.getLong("tenant_id"), rs.getInt("message_retention_days")));
        return new RetentionConfigView(platformDays, tenants);
    }

    /** 1. 教师检索：姓名解密后匹配，支持"X老师"姓氏候选 */
    public List<TeacherItem> queryTeachers(QueryRequest req) {
        Long tenantId = req.getTenantId();
        return inTenant(tenantId, () -> {
            List<User> users = userMapper.selectList(new LambdaQueryWrapper<User>()
                    .eq(User::getTenantId, tenantId)
                    .eq(User::getRole, "teacher")
                    .eq(User::getStatus, "active")
                    .last("LIMIT 500"));
            Map<String, String> subjectMap = subjectMap(tenantId);
            String keyword = trimToNull(req.getName());
            List<TeacherItem> out = new ArrayList<>();
            for (User u : users) {
                String plain = cryptoUtil.decrypt(u.getName());
                if (keyword != null && !matchTeacherName(plain, keyword)) continue;
                String subject = subjectMap.get(u.getUserId());
                out.add(new TeacherItem(u.getUserId(), plain, subject, u.getStatus()));
                if (out.size() >= 200) break;
            }
            return out;
        });
    }

    /** 2. 公共排期：复用现网课次实例展开，按请求时区输出本地墙钟，不返回 end_time 重复结束日期 */
    public List<ScheduleRow> queryPublicSchedule(QueryRequest req) {
        Long tenantId = req.getTenantId();
        ZoneId targetZone = resolveZone(req.getTimeZone());
        LocalDateTime from = windowStart(req.getStart());
        LocalDateTime to = windowEnd(req.getEnd());
        return inTenant(tenantId, () -> {
            List<CourseSchedule> schedules = courseScheduleMapper.selectList(new LambdaQueryWrapper<CourseSchedule>()
                    .eq(CourseSchedule::getTenantId, tenantId)
                    .in(CourseSchedule::getStatus, "active", "overtime")
                    .last("LIMIT 500"));
            Map<String, String> courseNames = courseNameMap(tenantId);
            Map<String, String> courseTeachers = courseTeacherNameMap(tenantId);
            List<ScheduleRow> rows = new ArrayList<>();
            for (CourseSchedule cs : schedules) {
                ZoneId sourceZone = resolveZone(cs.getTimeZone());
                int duration = ScheduleInstances.durationMinutes(cs);
                for (ScheduleVO vo : ScheduleInstances.expand(cs)) {
                    LocalDateTime startAt = ScheduleInstances.localDateTime(vo);
                    LocalDateTime endAt = startAt.plusMinutes(duration);
                    LocalDateTime startLocal = convertZone(startAt, sourceZone, targetZone);
                    LocalDateTime endLocal = convertZone(endAt, sourceZone, targetZone);
                    if (!inWindow(startLocal, endLocal, from, to)) continue;
                    rows.add(new ScheduleRow(
                            startLocal.format(DT), endLocal.format(DT),
                            courseNames.get(cs.getCourseId()),
                            courseTeachers.get(cs.getCourseId()),
                            duration, cs.getName(), targetZone.getId()));
                    if (rows.size() >= 1000) return rows;
                }
            }
            rows.sort(Comparator.comparing(ScheduleRow::startLocal));
            return rows;
        });
    }

    /** 3. 学生个人安排：booking → appointment，占位状态过滤，UTC → 目标时区本地墙钟 */
    public List<StudentScheduleGroup> queryStudentSchedule(QueryRequest req) {
        Long tenantId = req.getTenantId();
        List<String> studentIds = req.getStudentIds();
        if (studentIds == null || studentIds.isEmpty()) return List.of();
        ZoneId targetZone = resolveZone(req.getTimeZone());
        LocalDateTime from = windowStart(req.getStart());
        LocalDateTime to = windowEnd(req.getEnd());
        return inTenant(tenantId, () -> {
            List<Booking> bookings = bookingMapper.selectList(new LambdaQueryWrapper<Booking>()
                    .eq(Booking::getTenantId, tenantId)
                    .in(Booking::getStudentId, studentIds)
                    .last("LIMIT 1000"));
            List<Booking> occupying = bookings.stream()
                    .filter(b -> BookingStatus.occupiesSeat(b.getStatus()))
                    .collect(Collectors.toList());
            if (occupying.isEmpty()) return List.of();

            Map<String, Booking> byBookingId = occupying.stream()
                    .collect(Collectors.toMap(Booking::getBookingId, b -> b, (a, b) -> a));
            List<Appointment> appointments = appointmentMapper.selectList(new LambdaQueryWrapper<Appointment>()
                    .eq(Appointment::getTenantId, tenantId)
                    .in(Appointment::getBookingId, byBookingId.keySet())
                    .last("LIMIT 5000"));
            Map<String, String> courseNames = scheduleCourseNameMap(tenantId);
            Map<String, Integer> durations = scheduleDurationMap(tenantId);
            Map<String, String> teacherNames = teacherNameMap(tenantId);
            Map<String, List<ScheduleRow>> grouped = new HashMap<>();

            for (Appointment ap : appointments) {
                if (!AppointmentStatus.occupiesTime(ap.getStatus())) continue;
                Booking b = byBookingId.get(ap.getBookingId());
                if (b == null || ap.getAppointmentDatetime() == null) continue;
                // appointment_datetime 一律存 UTC（见 Appointment 字段注释）
                LocalDateTime local = ap.getAppointmentDatetime().atZone(ZoneOffset.UTC)
                        .withZoneSameInstant(targetZone).toLocalDateTime();
                if (!inWindow(local, local, from, to)) continue;
                Integer duration = durations.get(b.getScheduleId());
                ScheduleRow row = new ScheduleRow(
                        local.format(DT),
                        duration == null ? null : local.plusMinutes(duration).format(DT),
                        courseNames.get(b.getScheduleId()),
                        teacherNames.get(b.getTeacherId()),
                        duration, null, targetZone.getId());
                grouped.computeIfAbsent(b.getStudentId(), k -> new ArrayList<>()).add(row);
            }
            for (List<ScheduleRow> rows : grouped.values()) {
                rows.sort(Comparator.comparing(ScheduleRow::startLocal));
            }
            Map<String, String> studentNames = studentNameMap(tenantId, studentIds);
            List<StudentScheduleGroup> out = new ArrayList<>();
            for (String sid : studentIds) {
                List<ScheduleRow> rows = grouped.get(sid);
                if (rows != null && !rows.isEmpty()) {
                    out.add(new StudentScheduleGroup(studentNames.get(sid), rows));
                }
            }
            return out;
        });
    }

    /** 4. 教师简介 */
    public TeacherProfile queryTeacherProfile(QueryRequest req) {
        Long tenantId = req.getTenantId();
        String teacherId = req.getTeacherId();
        if (teacherId == null || teacherId.isBlank()) return null;
        return inTenant(tenantId, () -> {
            User u = userMapper.selectOne(new LambdaQueryWrapper<User>()
                    .eq(User::getTenantId, tenantId)
                    .eq(User::getUserId, teacherId)
                    .eq(User::getRole, "teacher")
                    .eq(User::getStatus, "active")
                    .last("LIMIT 1"));
            if (u == null) return null;
            TeacherProfessional tp = teacherProfessionalMapper.selectOne(new LambdaQueryWrapper<TeacherProfessional>()
                    .eq(TeacherProfessional::getTenantId, tenantId)
                    .eq(TeacherProfessional::getTeacherId, teacherId)
                    .last("LIMIT 1"));
            TeacherPublishedProfile pub = teacherPublishedProfileMapper.selectOne(
                    new LambdaQueryWrapper<TeacherPublishedProfile>()
                            .eq(TeacherPublishedProfile::getTenantId, tenantId)
                            .eq(TeacherPublishedProfile::getTeacherId, teacherId)
                            .orderByDesc(TeacherPublishedProfile::getPublishedAt)
                            .last("LIMIT 1"));
            String bio = tp == null ? null : (trimToNull(tp.getBioText()) != null ? tp.getBioText() : tp.getBioUrl());
            String title = pub == null ? null : pub.getTitle();
            return new TeacherProfile(cryptoUtil.decrypt(u.getName()),
                    tp == null ? null : tp.getSubject(), title, bio);
        });
    }

    /** 5. 监护人手机号核对：只返回布尔，不输出明文/密文手机号 */
    public GuardianMatch verifyGuardian(QueryRequest req) {
        Long tenantId = req.getTenantId();
        String studentId = trimToNull(req.getStudentId());
        String hmac = resolvePhoneHmac(req);
        if (studentId == null || hmac == null) return new GuardianMatch(false);
        return inTenant(tenantId, () -> {
            User u = userMapper.selectOne(new LambdaQueryWrapper<User>()
                    .eq(User::getTenantId, tenantId)
                    .eq(User::getUserId, studentId)
                    .eq(User::getRole, "student")
                    .eq(User::getStatus, "active")
                    .last("LIMIT 1"));
            if (u == null) return new GuardianMatch(false);
            return new GuardianMatch(hmac.equals(CryptoUtil.extractIndex(u.getPhone())));
        });
    }

    /** 6. NLU 动态词典：供 Python 侧缓存，杜绝演示数据常量 */
    public AgentDict dict(QueryRequest req) {
        Long tenantId = req.getTenantId();
        return inTenant(tenantId, () -> {
            List<TeacherItem> teachers = queryTeachers(req);
            List<DictTeacher> dictTeachers = teachers.stream()
                    .map(t -> new DictTeacher(t.teacherId(), t.name(),
                            List.of(t.name(), surnameTitle(t.name()))))
                    .collect(Collectors.toList());
            List<Course> courses = courseMapper.selectList(new LambdaQueryWrapper<Course>()
                    .eq(Course::getTenantId, tenantId)
                    .eq(Course::getStatus, "active")
                    .last("LIMIT 500"));
            List<DictCourse> dictCourses = courses.stream()
                    .map(c -> new DictCourse(c.getCourseId(), c.getCourseName()))
                    .collect(Collectors.toList());
            return new AgentDict(dictTeachers, dictCourses, INTENTS);
        });
    }

    // ------------------------------------------------------------------ helpers

    private <T> T inTenant(Long tenantId, Supplier<T> action) {
        Long prev = TenantContext.getTenantId();
        TenantContext.setTenantId(tenantId);
        try {
            return action.get();
        } finally {
            if (prev == null) TenantContext.clear();
            else TenantContext.setTenantId(prev);
        }
    }

    private Map<String, String> subjectMap(Long tenantId) {
        List<TeacherProfessional> list = teacherProfessionalMapper.selectList(
                new LambdaQueryWrapper<TeacherProfessional>()
                        .eq(TeacherProfessional::getTenantId, tenantId)
                        .last("LIMIT 1000"));
        Map<String, String> map = new HashMap<>();
        for (TeacherProfessional tp : list) {
            if (tp.getTeacherId() != null && tp.getSubject() != null) {
                map.putIfAbsent(tp.getTeacherId(), tp.getSubject());
            }
        }
        return map;
    }

    /** course_id → 教师明文姓名（course_schedule 不带 teacher_id，须经 course 转） */
    private Map<String, String> courseTeacherNameMap(Long tenantId) {
        Map<String, String> teacherNames = teacherNameMap(tenantId);
        List<Course> courses = courseMapper.selectList(new LambdaQueryWrapper<Course>()
                .eq(Course::getTenantId, tenantId)
                .last("LIMIT 1000"));
        Map<String, String> map = new HashMap<>();
        for (Course c : courses) {
            if (c.getCourseId() != null) {
                map.putIfAbsent(c.getCourseId(), teacherNames.get(c.getTeacherId()));
            }
        }
        return map;
    }

    private Map<String, String> teacherNameMap(Long tenantId) {
        Map<String, String> map = new HashMap<>();
        for (TeacherItem t : queryTeachers(new QueryRequest() {{ setTenantId(tenantId); }})) {
            map.put(t.teacherId(), t.name());
        }
        return map;
    }

    private Map<String, String> courseNameMap(Long tenantId) {
        List<Course> list = courseMapper.selectList(new LambdaQueryWrapper<Course>()
                .eq(Course::getTenantId, tenantId)
                .last("LIMIT 1000"));
        Map<String, String> map = new HashMap<>();
        for (Course c : list) {
            if (c.getCourseId() != null) map.putIfAbsent(c.getCourseId(), c.getCourseName());
        }
        return map;
    }

    /** schedule_id → course_name（booking 只存 schedule_id，需经 course_schedule 转 course） */
    private Map<String, String> scheduleCourseNameMap(Long tenantId) {
        Map<String, String> courseNames = courseNameMap(tenantId);
        Map<String, String> map = new HashMap<>();
        for (CourseSchedule cs : scheduleList(tenantId)) {
            if (cs.getScheduleId() != null) {
                map.putIfAbsent(cs.getScheduleId(), courseNames.get(cs.getCourseId()));
            }
        }
        return map;
    }

    /** schedule_id → 单课时长（优先 class_duration，与 ScheduleInstances.durationMinutes 同口径） */
    private Map<String, Integer> scheduleDurationMap(Long tenantId) {
        Map<String, Integer> map = new HashMap<>();
        for (CourseSchedule cs : scheduleList(tenantId)) {
            if (cs.getScheduleId() != null) {
                map.putIfAbsent(cs.getScheduleId(), ScheduleInstances.durationMinutes(cs));
            }
        }
        return map;
    }

    private List<CourseSchedule> scheduleList(Long tenantId) {
        return courseScheduleMapper.selectList(new LambdaQueryWrapper<CourseSchedule>()
                .eq(CourseSchedule::getTenantId, tenantId)
                .last("LIMIT 1000"));
    }

    private Map<String, String> studentNameMap(Long tenantId, List<String> studentIds) {
        List<User> list = userMapper.selectList(new LambdaQueryWrapper<User>()
                .eq(User::getTenantId, tenantId)
                .in(User::getUserId, studentIds)
                .last("LIMIT 1000"));
        Map<String, String> map = new HashMap<>();
        for (User u : list) map.put(u.getUserId(), cryptoUtil.decrypt(u.getName()));
        return map;
    }

    private static boolean matchTeacherName(String plain, String keyword) {
        if (plain == null) return false;
        String k = keyword.trim();
        if (k.endsWith("老师") && k.length() >= 3) {
            String surname = k.substring(0, 1);
            return plain.startsWith(surname);
        }
        return plain.contains(k);
    }

    private static String surnameTitle(String name) {
        if (name == null || name.isBlank()) return "";
        return name.substring(0, 1) + "老师";
    }

    private String resolvePhoneHmac(QueryRequest req) {
        if (trimToNull(req.getPhoneHmac()) != null) return req.getPhoneHmac().trim();
        if (trimToNull(req.getPhone()) != null) return cryptoUtil.searchIndex(req.getPhone().trim());
        return null;
    }

    private static ZoneId resolveZone(String text) {
        if (text == null || text.isBlank()) return DEFAULT_ZONE;
        try {
            return ZoneId.of(text.trim());
        } catch (Exception ignore) {
            return DEFAULT_ZONE;
        }
    }

    private static LocalDateTime windowStart(String text) {
        if (trimToNull(text) == null) return LocalDateTime.of(2000, 1, 1, 0, 0);
        try {
            return text.trim().length() == 10
                    ? LocalDate.parse(text.trim()).atStartOfDay()
                    : LocalDateTime.parse(text.trim(), DT);
        } catch (DateTimeParseException ignore) {
            return LocalDateTime.of(2000, 1, 1, 0, 0);
        }
    }

    private static LocalDateTime windowEnd(String text) {
        if (trimToNull(text) == null) return LocalDateTime.of(2100, 1, 1, 0, 0);
        try {
            return text.trim().length() == 10
                    ? LocalDate.parse(text.trim()).atTime(23, 59, 59)
                    : LocalDateTime.parse(text.trim(), DT);
        } catch (DateTimeParseException ignore) {
            return LocalDateTime.of(2100, 1, 1, 0, 0);
        }
    }

    private static boolean inWindow(LocalDateTime start, LocalDateTime end, LocalDateTime from, LocalDateTime to) {
        return !start.isAfter(to) && !end.isBefore(from);
    }

    private static LocalDateTime convertZone(LocalDateTime localInSource, ZoneId source, ZoneId target) {
        if (source.equals(target)) return localInSource;
        return localInSource.atZone(source).withZoneSameInstant(target).toLocalDateTime();
    }

    private static String trimToNull(String s) {
        return s == null || s.trim().isEmpty() ? null : s.trim();
    }
}
