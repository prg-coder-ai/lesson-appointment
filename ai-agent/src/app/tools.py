"""Agent 工具层：只读排期查询 + 转人工工单。

所有工具不回写业务库；调课/请假/报名仅生成工单转人工。
"""
import datetime
import uuid
from typing import List, Dict, Any, Optional

from . import repository
from .models import IntentResult, ScheduleRow


# 工单内存表（生产环境写入工单库）
TICKETS: List[Dict[str, Any]] = []


def query_schedule(result: IntentResult, parent_id: Optional[str]) -> List[Dict[str, Any]]:
    """按意图查询排期，返回按子女分组的结构（个人安排）或单组课表。"""
    slots = result.slots
    start = slots.time_range.start if slots.time_range else None
    end = slots.time_range.end if slots.time_range else None

    if result.intent == "teacher_schedule" and slots.teacher_id:
        rows = repository.get_teacher_schedule(slots.teacher_id, start, end)
        return [{"child_name": slots.teacher_name or "教师", "rows": rows}]

    if result.intent == "course_schedule" and slots.course_name:
        rows = repository.get_course_schedule(slots.course_name, start, end)
        return [{"child_name": slots.course_name, "rows": rows}]

    return []


def query_my(children: List[Dict[str, str]], result: IntentResult) -> List[Dict[str, Any]]:
    """查询已绑定子女的个人课次；children 来自身份绑定层。"""
    slots = result.slots
    start = slots.time_range.start if slots.time_range else None
    end = slots.time_range.end if slots.time_range else None
    return repository.get_students_schedules(children, start, end)


def create_ticket(reason: str, context: Dict[str, Any]) -> str:
    """生成转人工工单，返回工单编号。"""
    ticket = {
        "ticket_id": "T" + uuid.uuid4().hex[:8],
        "reason": reason,
        "context": context,
        "status": "待处理",
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    TICKETS.append(ticket)
    return ticket["ticket_id"]
