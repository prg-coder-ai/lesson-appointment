"""领域数据结构：槽位、识别结果、回复工单。"""
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any


@dataclass
class TimeRange:
    start: str
    end: str


@dataclass
class Slots:
    teacher_name: Optional[str] = None
    teacher_id: Optional[str] = None
    course_name: Optional[str] = None
    campus: Optional[str] = None
    child_name: Optional[str] = None
    time_range: Optional[TimeRange] = None


@dataclass
class IntentResult:
    """NLU 输出：意图 + 槽位 + 候选（重名歧义时非空）。"""
    intent: str
    confidence: float
    slots: Slots
    candidates: List[Dict[str, Any]] = field(default_factory=list)
    raw: str = ""
    source: str = "rules"  # llm | rules，留痕便于评测与兜底分析


@dataclass
class ScheduleRow:
    """一条排期记录（course_schedule 排期或 appointment 上课实例）。"""
    start_time: str
    end_time: str
    course_name: str
    teacher_name: str
    room_name: str
    status: str
    note: str = ""


@dataclass
class BindingRecord:
    """家长—学生绑定记录（Agent 自有库 `parent_binding`）。"""
    binding_id: Optional[int]
    student_id: str
    student_name: str
    tenant_id: str = ""
    external_userid: Optional[str] = None
    wx_openid: Optional[str] = None
    wx_unionid: Optional[str] = None
    guardian_phone: Optional[str] = None
    phone_search_idx: Optional[str] = None
    verified: int = 1
    bind_source: str = "wecom_contact"
    status: str = "active"


@dataclass
class Reply:
    """Agent 回复。"""
    text: str
    handoff: bool = False
    ticket_id: Optional[str] = None
    rows: List[ScheduleRow] = field(default_factory=list)
