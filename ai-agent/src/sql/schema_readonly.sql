-- =====================================================================
-- 排期库只读参考（T1）—— 对齐现网 MySQL `lesson_appointment`
--
-- 权威 DDL 来源：deploy/sql/schema/20261013-0400-lesson_appointment-schema.sql
-- （现网 mysqldump 导出，本文件仅摘录 Agent 读取涉及的表与字段，供映射对照）
--
-- 约束：
-- 1. Agent 使用只读账号连接，仅执行 SELECT；
-- 2. 条件值全部占位符传参，状态枚举为代码常量内联；
-- 3. 时间口径：
--    - course_schedule.start_time/end_time：排期本地墙钟，time_zone 列记录时区；
--    - appointment.appointment_datetime：UTC（见 patch 20261008-2130-appointment-utc）；
--    - 本地日期 ↔ UTC 的换算属会话上下文层职责，读取层不按 repeat 规则自行展开实例。
-- =====================================================================

-- 用户（学生 / 教师 / 管理员）
-- user: user_id, tenant_id, account, phone, email, role, name,
--       language_type, status(active/inactive/frozen), learn_goal, language_level
--   role: student / teacher / admin / platform_admin
--   教师姓名取 name，教授语言/科目取 language_type；学生姓名同样取 name。

-- 教师职业信息（1:1 user，role=teacher）
-- teacher_professional: teacher_professional_id, teacher_id, subject,
--   bio_text, bio_url, certificate_text, availability_rule,
--   min_booking_hours, weekly_available_hours, status(active/inactive/frozen)

-- 教师发布主页（对外简介卡片）
-- teacher_published_profile: published_profile_id, teacher_id, title,
--   status(draft/published/archived), field_config, static_html, published_at

-- 课程（教师课程表）
-- course: course_id, tenant_id, template_id, language_type, work_language,
--   class_duration(分钟), course_name, content, feature, teacher_id,
--   status(active/inactive/frozen)

-- 排期（周期规则 + 单条时间）
-- course_schedule: schedule_id, tenant_id, name, course_id,
--   language_type, work_language, class_duration, time_zone,
--   start_time, end_time, repeat_type(0不重复/1每天/2每周/3每月),
--   repeat_interval, repeat_days, available_sites,
--   status(pending/active/inactive/frozen/overtime)
-- 注意：本表无教室字段；教室/课堂在独立 classroom 库与 classroom-service。

-- 预订订单（学生 → 排期）
-- booking: booking_id, tenant_id, schedule_id, teacher_id, student_id,
--   status, create_time, update_time
-- 占用席位状态（BookingStatus.occupiesSeat）：
--   booking, booked, canceling, cancelling, rej-cancelling
-- 不占用：waiting, cancelled, canceled, rej-booking, frozen

-- 上课实例（预约生成的课次，UTC 时间）
-- appointment: id, tenant_id, booking_id, class_index,
--   appointment_datetime(UTC), last_datetime, status, refund_snapshot
-- 可见课次（AppointmentStatus.occupiesTime 口径取非取消/非终态）：
--   active, noted1, noted2, checked-in, completed
-- 终态/免扣：completed/absent/cancelled/canceled/t-cancelled/changed/frozen；
-- 取消待确认：cancelling/canceling/s-cancelling/t-cancelling。

-- 微信身份绑定（openid/unionid → user_id）
-- wx_userid: id, wx_openid, wx_unionid, user_id, tenant_id, bind_source

-- =====================================================================
-- Agent 读取查询映射（repository.py DB 分支）
-- =====================================================================

-- 1) 教师候选（按姓名）
-- SELECT u.user_id, u.name, u.language_type AS subject
-- FROM user u
-- WHERE u.role = 'teacher' AND u.status = 'active'
--   AND (u.name = :name OR u.name LIKE :like);

-- 2) 教师公开排期（course 与排期均 active）
-- SELECT cs.start_time, cs.end_time, c.course_name, u.name AS teacher_name, cs.status
-- FROM course_schedule cs
-- JOIN course c ON c.course_id = cs.course_id
-- JOIN user u ON u.user_id = c.teacher_id
-- WHERE c.teacher_id = :teacher_id AND c.status = 'active' AND cs.status = 'active'
--   AND cs.start_time >= :start AND cs.start_time < :end
-- ORDER BY cs.start_time;

-- 3) 课程排期（课程名包含匹配）
-- SELECT cs.start_time, cs.end_time, c.course_name, u.name AS teacher_name, cs.status
-- FROM course_schedule cs
-- JOIN course c ON c.course_id = cs.course_id
-- JOIN user u ON u.user_id = c.teacher_id
-- WHERE c.course_name LIKE :course_name AND c.status = 'active' AND cs.status = 'active'
--   AND cs.start_time >= :start AND cs.start_time < :end
-- ORDER BY cs.start_time;

-- 4) 子女已报课程实例（booking → appointment，UTC 时间）
-- SELECT st.name AS student_name, c.course_name, a.appointment_datetime,
--        u.name AS teacher_name, a.status, a.class_index
-- FROM booking b
-- JOIN appointment a ON a.booking_id = b.booking_id
-- JOIN course_schedule cs ON cs.schedule_id = b.schedule_id
-- JOIN course c ON c.course_id = cs.course_id
-- JOIN user u ON u.user_id = b.teacher_id
-- JOIN user st ON st.user_id = b.student_id
-- WHERE b.student_id = :student_id
--   AND b.status IN ('booking','booked','canceling','cancelling','rej-cancelling')
--   AND a.status IN ('active','noted1','noted2','checked-in','completed')
--   AND a.appointment_datetime >= :start AND a.appointment_datetime < :end
-- ORDER BY st.name, a.appointment_datetime;

-- 5) 教师公开简介
-- SELECT u.name, COALESCE(tp.subject, u.language_type) AS subject, pp.title
-- FROM user u
-- LEFT JOIN teacher_professional tp ON tp.teacher_id = u.user_id AND tp.status = 'active'
-- LEFT JOIN teacher_published_profile pp ON pp.teacher_id = u.user_id AND pp.status = 'published'
-- WHERE u.user_id = :teacher_id AND u.role = 'teacher';

-- =====================================================================
-- T2 家长—学生绑定表：落在 Agent 自有库（agent_center），不进业务排期库
--
-- 背景：现网 wx_userid 是「微信 → 系统账号」1:1 绑定；家长—子女是 1:N 关系，
-- 不能复用 wx_userid。绑定表 DDL、匹配优先级与冲突口径见 agent_schema.sql。
-- 业务库读取侧仅通过 booking.student_id 关联已绑定学生，不感知绑定表结构。
-- =====================================================================
