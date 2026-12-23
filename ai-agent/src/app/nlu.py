"""意图识别与实体抽取：大模型优先，规则引擎兜底。

- LLM 路径：`llm.extract_raw` 返回固定 JSON，经意图白名单、置信度、词典/库校验后采用；
- 兜底路径：规则引擎（关键词 + 词典/别名 + 时间词），模型不可用、解析失败、低置信或槽位不合法时启用；
- 事实不采信模型编造：教师/课程名必须能在词典或业务库匹配，时间必须为合法日期，否则丢弃槽位并兜底。
"""
import datetime
import re
from typing import List, Dict, Any, Optional

from .models import IntentResult, Slots, TimeRange
from . import repository, llm
from .config import settings


# 意图常量
TEACHER_SCHEDULE = "teacher_schedule"
COURSE_SCHEDULE = "course_schedule"
MY_SCHEDULE = "my_schedule"
CHANGE_REQUEST = "change_request"
ENROLL_REQUEST = "enroll_request"
COMPLAINT = "complaint"
CHITCHAT = "chitchat"
UNKNOWN = "unknown"

VALID_INTENTS = {
    TEACHER_SCHEDULE, COURSE_SCHEDULE, MY_SCHEDULE, CHANGE_REQUEST,
    ENROLL_REQUEST, COMPLAINT, CHITCHAT, UNKNOWN,
}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def classify(text: str) -> IntentResult:
    """意图分类 + 槽位抽取；优先 LLM，失败/低置信回退规则引擎。"""
    t = (text or "").strip()
    llm_result = _classify_by_llm(t)
    if llm_result is not None:
        return llm_result
    return classify_by_rules(t)


# ---------- 规则引擎兜底 ----------

def classify_by_rules(text: str) -> IntentResult:
    """规则引擎分类 + 槽位抽取。"""
    t = (text or "").strip()
    slots = Slots(time_range=_week_range(t))
    candidates = _extract_teachers(t)
    course_name = _extract_course(t)

    if any(k in t for k in ["拖堂", "投诉", "等太久", "太差", "生气", "不满"]):
        intent = COMPLAINT
    elif re.search(r"请假|调课|换班|停课|请.{0,3}假|休假", t):
        intent = CHANGE_REQUEST
    elif any(k in t for k in ["报名", "名额", "还能报", "试听"]):
        intent = ENROLL_REQUEST
    elif any(k in t for k in ["我家孩子", "我家", "孩子课表", "我家娃"]):
        intent = MY_SCHEDULE
    elif course_name:
        intent = COURSE_SCHEDULE
        slots.course_name = course_name
    elif candidates:
        intent = TEACHER_SCHEDULE
    elif any(k in t for k in ["在吗", "谢谢", "你好", "您好"]):
        intent = CHITCHAT
    else:
        intent = UNKNOWN

    if intent == TEACHER_SCHEDULE and len(candidates) == 1:
        slots.teacher_id = candidates[0]["teacher_id"]
        slots.teacher_name = candidates[0]["name"]
    elif intent == TEACHER_SCHEDULE:
        slots.teacher_name = candidates[0]["name"] if candidates else None

    confidence = 0.8 if intent != UNKNOWN else 0.4
    return IntentResult(intent=intent, confidence=confidence, slots=slots,
                        candidates=candidates, raw=t, source="rules")


def _week_range(text: str) -> TimeRange:
    """解析时间范围：缺省本周；出现「下周」则取下一周。"""
    today = datetime.date.today()
    monday = today - datetime.timedelta(days=today.weekday())
    if "下周" in text:
        monday += datetime.timedelta(days=7)
    end = monday + datetime.timedelta(days=6)
    return TimeRange(start=monday.isoformat(), end=end.isoformat())


def _extract_teachers(text: str) -> List[Dict[str, Any]]:
    """提取教师候选：别名/全名匹配 + 姓氏「X 老师」兜底。"""
    candidates: List[Dict[str, Any]] = []

    for alias, tid in repository.TEACHER_ALIASES.items():
        if alias in text:
            for c in repository.find_teacher_candidates(alias):
                if not any(x["teacher_id"] == c["teacher_id"] for x in candidates):
                    candidates.append(c)

    m = re.search(r"([一-龥])老师", text)
    if m:
        surname = m.group(1)
        for t in repository.TEACHERS:
            if t.name.startswith(surname) and not any(
                x["teacher_id"] == t.teacher_id for x in candidates
            ):
                candidates.append({"teacher_id": t.teacher_id, "name": t.name,
                                   "subject": t.subject, "campus": t.campus})
    return candidates


def _extract_course(text: str) -> Optional[str]:
    return _course_matches(text)


# ---------- 大模型路径 ----------

def _classify_by_llm(text: str) -> Optional[IntentResult]:
    """校验模型输出；任一不满足返回 None，交由规则引擎兜底。"""
    if not llm.is_enabled():
        return None

    raw = llm.extract_raw(text)
    if not isinstance(raw, dict):
        return None

    intent = raw.get("intent")
    if intent not in VALID_INTENTS:
        return None

    try:
        confidence = float(raw.get("confidence", 0.5))
    except (TypeError, ValueError):
        return None
    if not (0.0 <= confidence <= 1.0) or confidence < settings.llm_confidence_threshold:
        return None

    slots_raw = raw.get("slots")
    if not isinstance(slots_raw, dict):
        return None

    slots = Slots(time_range=_week_range(text))
    candidates: List[Dict[str, Any]] = []

    # 教师校验：仅接受词典/库内可匹配的名称；编造名丢弃
    teacher_name = slots_raw.get("teacher_name")
    if teacher_name:
        candidates = repository.find_teacher_candidates(str(teacher_name))
    if candidates:
        slots.teacher_name = candidates[0]["name"]
        if len(candidates) == 1:
            slots.teacher_id = candidates[0]["teacher_id"]
    else:
        slots.teacher_name = None

    # 课程校验：仅接受词典/库内可匹配的课程名
    course_name = _course_matches(str(slots_raw["course_name"])) if slots_raw.get("course_name") else None
    slots.course_name = course_name

    slots.campus = slots_raw.get("campus") or None
    slots.child_name = slots_raw.get("child_name") or None

    # 时间范围：模型给出合法日期才采用，否则用规则周范围
    tr = slots_raw.get("time_range")
    if isinstance(tr, dict) and _valid_date(tr.get("start")) and _valid_date(tr.get("end")):
        slots.time_range = TimeRange(start=str(tr["start"]), end=str(tr["end"]))

    # 意图—槽位一致性：依赖教师/课程的意图缺槽位时兜底规则
    if intent == TEACHER_SCHEDULE and not candidates:
        return None
    if intent == COURSE_SCHEDULE and not slots.course_name:
        return None

    return IntentResult(intent=intent, confidence=confidence, slots=slots,
                        candidates=candidates, raw=text, source="llm")


def _course_matches(text: str) -> Optional[str]:
    """课程名双向包含匹配，返回词典中的标准课程名；无匹配返回 None。"""
    if not text:
        return None
    for course in repository.COURSES.values():
        name = course["course_name"]
        if name in text or text in name:
            return name
    return None


def _valid_date(value: Any) -> bool:
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return False
    try:
        datetime.date.fromisoformat(value)
        return True
    except ValueError:
        return False
