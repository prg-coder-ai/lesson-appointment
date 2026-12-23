"""数据访问层（只读）。

双模式：
- `db_enabled=true`：查询排期库只读视图/表，全部参数化 SQL；
- `db_enabled=false`：回退内存演示数据，便于本地开发与测试。

函数签名两种模式保持一致，上层（tools/handler）无感知。
"""
from dataclasses import dataclass
from typing import List, Optional, Dict, Any

from . import db
from .config import settings
from .models import ScheduleRow


# ---------- 演示数据（db_enabled=false 时使用；接入真实库后可移除） ----------

@dataclass
class Teacher:
    teacher_id: int
    name: str
    subject: str
    campus: str
    title: str = ""


TEACHERS: List[Teacher] = [
    Teacher(101, "张桂兰", "围棋", "中关村", "围棋高级教练"),
    Teacher(102, "王芳", "围棋", "中关村", "围棋初级教练"),
    Teacher(103, "王磊", "书法", "望京", "书法主讲"),
]

TEACHER_ALIASES: Dict[str, int] = {
    "张老师": 101,
    "王芳": 102,
    "王磊": 103,
}

COURSES: Dict[str, Dict[str, str]] = {
    "C01": {"course_name": "少儿围棋提高班", "campus": "中关村"},
    "C02": {"course_name": "围棋初级班", "campus": "中关村"},
    "C03": {"course_name": "硬笔书法班", "campus": "望京"},
}

SLOTS: List[Dict[str, Any]] = [
    {"slot_id": 1, "course_id": "C02", "teacher_id": 101, "room": "201",
     "start_time": "2026-12-21 18:00", "end_time": "2026-12-21 19:30",
     "status": "正常", "note": ""},
    {"slot_id": 2, "course_id": "C03", "teacher_id": 103, "room": "205",
     "start_time": "2026-12-21 19:30", "end_time": "2026-12-21 21:00",
     "status": "正常", "note": ""},
    {"slot_id": 3, "course_id": "C01", "teacher_id": 101, "room": "302",
     "start_time": "2026-12-26 10:00", "end_time": "2026-12-26 11:30",
     "status": "正常", "note": ""},
    {"slot_id": 4, "course_id": "C02", "teacher_id": 102, "room": "201",
     "start_time": "2026-12-26 15:00", "end_time": "2026-12-26 16:30",
     "status": "正常", "note": ""},
    {"slot_id": 5, "course_id": "C03", "teacher_id": 103, "room": "205",
     "start_time": "2026-12-27 14:00", "end_time": "2026-12-27 15:30",
     "status": "停课", "note": "期中停课一周"},
]

PARENTS: Dict[str, Dict[str, Any]] = {
    "wu_001": {"parent_id": "p001", "children": [
        {"student_id": "s001", "name": "小明", "course_ids": ["C01"]},
    ]},
    "wu_002": {"parent_id": "p002", "children": [
        {"student_id": "s002", "name": "小红", "course_ids": ["C03"]},
    ]},
}


# ---------- 公共查询（按配置切换数据源） ----------

def find_teacher_candidates(name: str) -> List[Dict[str, Any]]:
    """按姓名/别名查找教师；返回候选列表（含重名场景）。"""
    if settings.db_enabled:
        return _db_find_teacher(name)
    return _demo_find_teacher(name)


def get_teacher_schedule(teacher_id: int, start: Optional[str], end: Optional[str]) -> List[ScheduleRow]:
    if settings.db_enabled:
        return _db_teacher_schedule(teacher_id, start, end)
    return _demo_teacher_schedule(teacher_id, start, end)


def get_course_schedule(course_name: str, start: Optional[str], end: Optional[str]) -> List[ScheduleRow]:
    if settings.db_enabled:
        return _db_course_schedule(course_name, start, end)
    return _demo_course_schedule(course_name, start, end)


def get_my_child_schedule(parent_id: str, start: Optional[str], end: Optional[str]) -> List[Dict[str, Any]]:
    """返回按子女分组的排期；外层带学生姓名。"""
    if settings.db_enabled:
        return _db_my_child_schedule(parent_id, start, end)
    return _demo_my_child_schedule(parent_id, start, end)


def get_teacher_profile(teacher_id: int) -> Optional[Dict[str, str]]:
    if settings.db_enabled:
        return _db_teacher_profile(teacher_id)
    return _demo_teacher_profile(teacher_id)


def get_students_schedules(
    children: List[Dict[str, str]],
    start: Optional[str],
    end: Optional[str],
) -> List[Dict[str, Any]]:
    """按已绑定学生列表查询各自课次，返回按子女分组的结构。

    `children` 来自身份绑定层：`[{student_id, name}]`；未绑定为空列表。
    """
    if not children:
        return []
    if settings.db_enabled:
        return _db_students_schedules(children, start, end)
    return _demo_students_schedules(children, start, end)


# ---------- 数据库只读查询（对齐现网 MySQL lesson_appointment schema） ----------

# 状态口径与 api 工程的 BookingStatus / AppointmentStatus 保持一致，
# 状态值为代码常量（非用户输入），直接内联进 IN 列表；用户输入一律走占位符。

# 占用席位的预订状态：候补(waiting)/已取消(cancelled,canceled)/被拒(rej-booking)/冻结(frozen) 不进可回复排期
_BOOKING_OCCUPYING = ("booking", "booked", "canceling", "cancelling", "rej-cancelling")

# 仍占用时间的课次状态：取消/改期/冻结/缺席/已完成终态之外的可见课次
_APPT_VISIBLE = ("active", "noted1", "noted2", "checked-in", "completed")


def _in_list(values: tuple) -> str:
    return ",".join(f"'{v}'" for v in values)


def _end_bound(end: Optional[str]) -> Optional[str]:
    """仅日期时补到当日 23:59:59，作为排他上界。"""
    if end and len(end) == 10:
        return end + " 23:59:59"
    return end


def _row_to_schedule(r: Dict[str, Any]) -> ScheduleRow:
    return ScheduleRow(
        start_time=str(r["start_time"]),
        end_time=str(r.get("end_time") or r["start_time"]),
        course_name=r["course_name"],
        teacher_name=r["teacher_name"],
        room_name=r.get("room_name") or "",
        status=str(r["status"]),
        note=r.get("note") or "",
    )


def _db_find_teacher(name: str) -> List[Dict[str, Any]]:
    """教师候选：user.role=teacher 且账号激活，按姓名精确/包含匹配。

    现网无独立别名表，别名（「张老师」等）由规则引擎在 NLU 层兜底。
    """
    sql = """
        SELECT u.user_id, u.name, u.language_type AS subject, u.account
        FROM user u
        WHERE u.role = 'teacher'
          AND u.status = 'active'
          AND (u.name = %(name)s OR u.name LIKE %(like)s)
        ORDER BY u.name
    """
    rows = db.query(sql, {"name": name, "like": f"%{name}%"})
    return [
        {"teacher_id": r["user_id"], "name": r["name"],
         "subject": r["subject"], "campus": ""}
        for r in rows
    ]


def _db_teacher_schedule(teacher_id: str, start: Optional[str], end: Optional[str]) -> List[ScheduleRow]:
    """教师公开排期：course 与 course_schedule 均为 active。

    时间字段 course_schedule.start_time/end_time 为排期本地墙钟（带 time_zone 列）；
    重复排期的实例由预约生成到 appointment 表，本查询不按 repeat 规则自行展开。
    """
    sql = """
        SELECT cs.start_time, cs.end_time, c.course_name, u.name AS teacher_name,
               cs.status, cs.name AS schedule_name
        FROM course_schedule cs
        JOIN course c ON c.course_id = cs.course_id
        JOIN user u ON u.user_id = c.teacher_id
        WHERE c.teacher_id = %(teacher_id)s
          AND c.status = 'active'
          AND cs.status = 'active'
          AND cs.start_time >= %(start)s
          AND cs.start_time < %(end)s
        ORDER BY cs.start_time
    """
    rows = db.query(sql, {"teacher_id": teacher_id, "start": start, "end": _end_bound(end)})
    return [_row_to_schedule(r) for r in rows]


def _db_course_schedule(course_name: str, start: Optional[str], end: Optional[str]) -> List[ScheduleRow]:
    sql = """
        SELECT cs.start_time, cs.end_time, c.course_name, u.name AS teacher_name,
               cs.status, cs.name AS schedule_name
        FROM course_schedule cs
        JOIN course c ON c.course_id = cs.course_id
        JOIN user u ON u.user_id = c.teacher_id
        WHERE c.course_name LIKE %(course_name)s
          AND c.status = 'active'
          AND cs.status = 'active'
          AND cs.start_time >= %(start)s
          AND cs.start_time < %(end)s
        ORDER BY cs.start_time
    """
    rows = db.query(sql, {"course_name": f"%{course_name}%", "start": start, "end": _end_bound(end)})
    return [_row_to_schedule(r) for r in rows]


def _db_my_child_schedule(parent_id: str, start: Optional[str], end: Optional[str]) -> List[Dict[str, Any]]:
    """子女已报课程的上课实例：booking → appointment。

    口径：
    - booking 状态占用席位（见 _BOOKING_OCCUPYING）；
    - appointment 状态仍占用时间（见 _APPT_VISIBLE）；
    - appointment.appointment_datetime 存 UTC（见 20261008-2130-appointment-utc 补丁），
      与本地时间范围的换算属会话上下文层职责，此处按存储口径过滤；
    - 现阶段 parent_id 即学生 user_id；微信 openid → 账号/子女关系绑定属 T2。
    """
    sql = f"""
        SELECT st.name AS student_name, c.course_name,
               a.appointment_datetime AS start_time,
               a.appointment_datetime AS end_time,
               u.name AS teacher_name, a.status, a.class_index
        FROM booking b
        JOIN appointment a ON a.booking_id = b.booking_id
        JOIN course_schedule cs ON cs.schedule_id = b.schedule_id
        JOIN course c ON c.course_id = cs.course_id
        JOIN user u ON u.user_id = b.teacher_id
        JOIN user st ON st.user_id = b.student_id
        WHERE b.student_id = %(student_id)s
          AND b.status IN ({_in_list(_BOOKING_OCCUPYING)})
          AND a.status IN ({_in_list(_APPT_VISIBLE)})
          AND a.appointment_datetime >= %(start)s
          AND a.appointment_datetime < %(end)s
        ORDER BY st.name, a.appointment_datetime
    """
    rows = db.query(sql, {"student_id": parent_id, "start": start, "end": _end_bound(end)})

    grouped: Dict[str, List[ScheduleRow]] = {}
    for r in rows:
        grouped.setdefault(r["student_name"], []).append(_row_to_schedule(r))
    return [{"child_name": name, "rows": rows} for name, rows in grouped.items()]


def _db_students_schedules(children: List[Dict[str, str]], start: Optional[str], end: Optional[str]) -> List[Dict[str, Any]]:
    ids = [c["student_id"] for c in children]
    placeholders = ", ".join(f"%(sid_{i})s" for i in range(len(ids)))
    params: Dict[str, Any] = {f"sid_{i}": sid for i, sid in enumerate(ids)}
    params.update({"start": start, "end": _end_bound(end)})
    sql = f"""
        SELECT st.name AS student_name, c.course_name,
               a.appointment_datetime AS start_time,
               a.appointment_datetime AS end_time,
               u.name AS teacher_name, a.status, a.class_index
        FROM booking b
        JOIN appointment a ON a.booking_id = b.booking_id
        JOIN course_schedule cs ON cs.schedule_id = b.schedule_id
        JOIN course c ON c.course_id = cs.course_id
        JOIN user u ON u.user_id = b.teacher_id
        JOIN user st ON st.user_id = b.student_id
        WHERE b.student_id IN ({placeholders})
          AND b.status IN ({_in_list(_BOOKING_OCCUPYING)})
          AND a.status IN ({_in_list(_APPT_VISIBLE)})
          AND a.appointment_datetime >= %(start)s
          AND a.appointment_datetime < %(end)s
        ORDER BY st.name, a.appointment_datetime
    """
    rows = db.query(sql, params)
    grouped: Dict[str, List[ScheduleRow]] = {}
    for r in rows:
        grouped.setdefault(r["student_name"], []).append(_row_to_schedule(r))
    return [{"child_name": name, "rows": rows} for name, rows in grouped.items()]


def _db_teacher_profile(teacher_id: str) -> Optional[Dict[str, str]]:
    """教师公开简介：职业信息 + 已发布主页；无校区字段，campus 留空。"""
    sql = """
        SELECT u.name,
               COALESCE(tp.subject, u.language_type) AS subject,
               pp.title,
               tp.bio_text, tp.certificate_text
        FROM user u
        LEFT JOIN teacher_professional tp
          ON tp.teacher_id = u.user_id AND tp.status = 'active'
        LEFT JOIN teacher_published_profile pp
          ON pp.teacher_id = u.user_id AND pp.status = 'published'
        WHERE u.user_id = %(teacher_id)s AND u.role = 'teacher'
    """
    rows = db.query(sql, {"teacher_id": teacher_id})
    if not rows:
        return None
    r = rows[0]
    return {"name": r["name"], "subject": r["subject"] or "",
            "title": r["title"] or "", "campus": ""}


# ---------- 演示数据查询（兜底） ----------

def _demo_to_row(slot: Dict[str, Any]) -> ScheduleRow:
    course = COURSES[slot["course_id"]]
    teacher = next(t for t in TEACHERS if t.teacher_id == slot["teacher_id"])
    return ScheduleRow(
        start_time=slot["start_time"],
        end_time=slot["end_time"],
        course_name=course["course_name"],
        teacher_name=teacher.name,
        room_name=slot["room"],
        status=slot["status"],
        note=slot["note"],
    )


def _demo_in_range(start_time: str, start: Optional[str], end: Optional[str]) -> bool:
    if not start or not end:
        return True
    return start <= start_time < end + " 23:59"


def _demo_find_teacher(name: str) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    for t in TEACHERS:
        if t.name == name or name in t.name:
            candidates.append({"teacher_id": t.teacher_id, "name": t.name,
                               "subject": t.subject, "campus": t.campus})
    if not candidates and name in TEACHER_ALIASES:
        t = next(x for x in TEACHERS if x.teacher_id == TEACHER_ALIASES[name])
        candidates.append({"teacher_id": t.teacher_id, "name": t.name,
                           "subject": t.subject, "campus": t.campus})
    return candidates


def _demo_teacher_schedule(teacher_id: int, start: Optional[str], end: Optional[str]) -> List[ScheduleRow]:
    rows = [s for s in SLOTS if s["teacher_id"] == teacher_id and _demo_in_range(s["start_time"], start, end)]
    return [_demo_to_row(s) for s in rows]


def _demo_course_schedule(course_name: str, start: Optional[str], end: Optional[str]) -> List[ScheduleRow]:
    course_ids = [cid for cid, c in COURSES.items() if course_name in c["course_name"]]
    rows = [s for s in SLOTS if s["course_id"] in course_ids and _demo_in_range(s["start_time"], start, end)]
    return [_demo_to_row(s) for s in rows]


def _demo_my_child_schedule(parent_id: str, start: Optional[str], end: Optional[str]) -> List[Dict[str, Any]]:
    parent = next((p for p in PARENTS.values() if p["parent_id"] == parent_id), None)
    if not parent:
        return []
    result: List[Dict[str, Any]] = []
    for child in parent["children"]:
        rows = [
            _demo_to_row(s) for s in SLOTS
            if s["course_id"] in child["course_ids"] and _demo_in_range(s["start_time"], start, end)
        ]
        result.append({"child_name": child["name"], "rows": rows})
    return result


def _demo_students_schedules(children: List[Dict[str, str]], start: Optional[str], end: Optional[str]) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for child in children:
        sid = child["student_id"]
        parent = next((p for p in PARENTS.values()
                        if any(c["student_id"] == sid for c in p["children"])), None)
        course_ids: List[str] = []
        if parent:
            demo_child = next((c for c in parent["children"] if c["student_id"] == sid), None)
            course_ids = demo_child["course_ids"] if demo_child else []
        rows = [
            _demo_to_row(s) for s in SLOTS
            if s["course_id"] in course_ids and _demo_in_range(s["start_time"], start, end)
        ]
        result.append({"child_name": child["name"], "rows": rows})
    return result


def _demo_teacher_profile(teacher_id: int) -> Optional[Dict[str, str]]:
    t = next((x for x in TEACHERS if x.teacher_id == teacher_id), None)
    if not t:
        return None
    return {"name": t.name, "subject": t.subject, "title": t.title, "campus": t.campus}
