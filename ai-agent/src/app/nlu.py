"""意图识别与实体抽取：大模型仅做意图/槽位，规则兜底，事实一律经动态词典校验。

- 动态词典来自 Java /api/v1/agent/dict（Redis TTL 5 min，配置变更主动失效），
  代码内不保留任何演示教师/课程常量；
- LLM 输出经意图白名单、置信度、词典/日期校验；编造实体直接丢弃并回退规则；
- 词典降级（degraded=True）时，事实类意图返回 UNKNOWN，由 handler 转人工，绝不编造。
"""
import datetime
import re
from typing import List, Dict, Any, Optional

from .models import IntentResult, Slots, TimeRange
from .adapter import java_query, dict_cache
from . import llm
from .config import settings


# 意图常量（与 Java AgentReadonlyService.INTENTS 保持一致）
TEACHER_SCHEDULE = "teacher_schedule"
COURSE_SCHEDULE = "course_schedule"
MY_SCHEDULE = "my_schedule"
CHANGE_REQUEST = "change_request"
ENROLL_REQUEST = "enroll_request"
COMPLAINT = "complaint"
BIND_GUARDIAN = "bind_guardian"
CHITCHAT = "chitchat"
UNKNOWN = "unknown"

VALID_INTENTS = {
    TEACHER_SCHEDULE, COURSE_SCHEDULE, MY_SCHEDULE, CHANGE_REQUEST,
    ENROLL_REQUEST, COMPLAINT, BIND_GUARDIAN, CHITCHAT, UNKNOWN,
}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def classify(text: str, tenant_id: Optional[int] = None) -> IntentResult:
    """意图分类 + 槽位抽取；优先 LLM，失败/低置信/降级回退规则引擎。"""
    t = (text or "").strip()
    try:
        dictionary = dict_cache.get_dict(java_query.resolve_tenant_id(tenant_id))
    except java_query.JavaQueryError:
        dictionary = {"teachers": [], "courses": [], "intents": [], "degraded": True}

    llm_result = _classify_by_llm(t, dictionary)
    if llm_result is not None:
        return llm_result
    result = classify_by_rules(t, dictionary)
    if dictionary.get("degraded") and result.intent in (
        TEACHER_SCHEDULE, COURSE_SCHEDULE, MY_SCHEDULE
    ):
        return IntentResult(intent=UNKNOWN, confidence=0.0, slots=result.slots,
                            raw=t, source="degraded")
    return result


# ---------- 规则引擎兜底 ----------

def classify_by_rules(text: str, dictionary: Optional[Dict[str, Any]] = None) -> IntentResult:
    """规则引擎分类 + 槽位抽取；词典缺省时动态拉取。"""
    t = (text or "").strip()
    dictionary = dictionary or {"teachers": [], "courses": [], "intents": []}
    slots = Slots(time_range=_week_range(t))
    candidates = _extract_teachers(t, dictionary)
    course_name = _extract_course(t, dictionary)

    if any(k in t for k in ["拖堂", "投诉", "等太久", "太差", "生气", "不满"]):
        intent = COMPLAINT
    elif re.search(r"请假|调课|换班|停课|请.{0,3}假|休假", t):
        intent = CHANGE_REQUEST
    elif any(k in t for k in ["报名", "名额", "还能报", "试听"]):
        intent = ENROLL_REQUEST
    elif any(k in t for k in ["绑定孩子", "绑定子女", "绑定学生", "绑孩子", "关联孩子", "添加孩子"]) \
            or re.search(r"绑定.{0,4}(孩子|子女|学生|娃)", t):
        intent = BIND_GUARDIAN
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


def _extract_teachers(text: str, dictionary: Dict[str, Any]) -> List[Dict[str, Any]]:
    """提取教师候选：动态词典别名/全名匹配 + 姓氏「X 老师」兜底。"""
    candidates: List[Dict[str, Any]] = []
    teachers = dictionary.get("teachers") or []

    def _add(item: Dict[str, Any]) -> None:
        tid = item.get("id")
        if not tid or any(x["teacher_id"] == tid for x in candidates):
            return
        candidates.append({
            "teacher_id": str(tid),
            "name": str(item.get("name") or ""),
            "subject": "",
            "campus": "",
        })

    aliases: List[tuple] = []
    for item in teachers:
        for alias in item.get("aliases") or []:
            if alias:
                aliases.append((str(alias), item))
        if item.get("name"):
            aliases.append((str(item["name"]), item))
    # 长别名优先，避免短别名抢占
    for alias, item in sorted(aliases, key=lambda x: len(x[0]), reverse=True):
        if alias in text:
            _add(item)

    m = re.search(r"([一-龥])老师", text)
    if m:
        surname = m.group(1)
        for item in teachers:
            if str(item.get("name") or "").startswith(surname):
                _add(item)
    return candidates


def _extract_course(text: str, dictionary: Dict[str, Any]) -> Optional[str]:
    return _course_matches(text, dictionary)


# ---------- 大模型路径 ----------

def _classify_by_llm(text: str, dictionary: Dict[str, Any]) -> Optional[IntentResult]:
    """校验模型输出；任一不满足返回 None，交由规则引擎兜底。"""
    if not llm.is_enabled() or dictionary.get("degraded"):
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

    # 教师校验：仅接受动态词典内可匹配的名称；编造名丢弃
    teacher_name = slots_raw.get("teacher_name")
    if teacher_name:
        candidates = _extract_teachers(str(teacher_name), dictionary)
    if candidates:
        slots.teacher_name = candidates[0]["name"]
        if len(candidates) == 1:
            slots.teacher_id = candidates[0]["teacher_id"]
    else:
        slots.teacher_name = None

    # 课程校验：仅接受动态词典内可匹配的课程名
    course_name = _course_matches(str(slots_raw["course_name"]), dictionary) \
        if slots_raw.get("course_name") else None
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


def _course_matches(text: str, dictionary: Dict[str, Any]) -> Optional[str]:
    """课程名双向包含匹配，返回动态词典中的标准课程名；无匹配返回 None。"""
    if not text:
        return None
    for course in dictionary.get("courses") or []:
        name = str(course.get("name") or "")
        if name and (name in text or text in name):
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
